from __future__ import annotations

import json
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from converter.app import App
from converter_debug import use_fake_youtube

from .fake_youtube import LYRICS, FakeYouTube


@pytest.fixture(scope="session")
def _shared_youtube(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeYouTube]:
    youtube = FakeYouTube(tmp_path_factory.mktemp("media"))
    yield youtube
    youtube.close()


@pytest.fixture(scope="session")
def programs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """This computer's ffmpeg in place of the phone's. The fake YouTube needs no JavaScript."""
    folder = tmp_path_factory.mktemp("programs")
    for program in ("ffmpeg", "ffprobe"):
        path = shutil.which(program)
        if not path:
            pytest.skip(f"needs {program}")
        (folder / program).symlink_to(path)
    (folder / "qjs").write_text("#!/bin/sh\necho QuickJS version 1\n")
    (folder / "qjs").chmod(0o755)
    return folder


class Rig(SimpleNamespace):
    """The whole Python side, minus the real YouTube, saving into a temporary folder."""

    def open(self, online: bool = True) -> None:
        """Start the app, as Android does. Can be called again after close()."""
        self.app = App("test", self.private, self.programs, self.phone_music, online, phone=self)
        use_fake_youtube(self.app, self.youtube.url)
        self.queue = self.app.queue

    def close(self) -> None:
        self.queue.close()

    def fileChanged(self, path: str) -> None:
        self.changed_files.append(Path(path).name)

    def call(self, action: str, **data: Any) -> Any:
        return json.loads(self.app.call(action, json.dumps(data)))

    def track(self, position: int) -> dict[str, Any]:
        return self.queue.describe()[position]

    def wait(self, condition: Callable[[], Any], seconds: float = 30) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, f"Timed out. Queue: {self.queue.describe()}"
            time.sleep(0.02)

    def wait_until_read(self) -> None:
        self.wait(lambda: all(t["has_names"] or t["status"] == "failed" for t in self.queue.describe()))

    def wait_until_done(self) -> None:
        self.wait(lambda: all(t["status"] in ("ready", "failed") for t in self.queue.describe()))


@pytest.fixture
def youtube(_shared_youtube: FakeYouTube, monkeypatch: pytest.MonkeyPatch) -> FakeYouTube:
    """The fake websites, as if nobody had used them yet."""
    _shared_youtube.lookups.clear()
    _shared_youtube.bytes_per_second = None
    _shared_youtube.reachable = True
    _shared_youtube.lyrics = list(LYRICS)
    _shared_youtube.lyrics_requests = []
    _shared_youtube.lyrics_refusal = None
    _shared_youtube.captions_refused = False
    _shared_youtube.websites = {"netease": [], "kugou": [], "ovh": []}
    _shared_youtube.website_requests = []
    _shared_youtube.website_trouble = {}
    monkeypatch.setattr("converter.lrclib._PAUSE_SECONDS", 0)
    monkeypatch.setattr("converter.websites._PAUSE_SECONDS", 0)
    return _shared_youtube


@pytest.fixture
def rig(youtube: FakeYouTube, programs: Path, tmp_path: Path) -> Iterator[Rig]:
    rig = Rig(
        youtube=youtube,
        programs=programs,
        private=tmp_path / "private",
        phone_music=tmp_path / "Music",
        music=tmp_path / "Music" / "YouTube",
        changed_files=[],
    )
    rig.private.mkdir()
    rig.phone_music.mkdir()
    rig.open()
    yield rig
    rig.close()
