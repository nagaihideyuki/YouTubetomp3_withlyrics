from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.downloader import Downloader
from app.jobs import Queue
from app.server import create_app
from app.settings import SettingsStore
from app.tools import Toolbox

from .fake_youtube import FakeYouTube


@pytest.fixture(scope="session")
def _shared_youtube(tmp_path_factory: pytest.TempPathFactory) -> Iterator[FakeYouTube]:
    youtube = FakeYouTube(tmp_path_factory.mktemp("media"))
    yield youtube
    youtube.close()


@pytest.fixture(scope="session")
def toolbox() -> Toolbox:
    toolbox = Toolbox()
    # The fake never runs JavaScript, so the pipeline tests don't need a runtime.
    missing = [tool.name for tool in toolbox.tools if not tool.ok and tool.key != "js"]
    if missing:
        pytest.skip(f"needs {', '.join(missing)}")
    for tool in toolbox.tools:
        tool.ok = True
    return toolbox


@pytest.fixture
def rig(_shared_youtube: FakeYouTube, toolbox: Toolbox, tmp_path: Path) -> Iterator[SimpleNamespace]:
    """The whole app, minus the real YouTube, saving into a temporary folder."""
    youtube = _shared_youtube
    youtube.lookups.clear()
    youtube.bytes_per_second = None

    downloader = Downloader(toolbox)
    youtube.install(downloader)
    settings = SettingsStore(tmp_path / "settings.json")
    music = tmp_path / "Music"
    settings.update({"output_dir": str(music)})
    queue = Queue(downloader, settings, toolbox)
    app = create_app(queue, settings, toolbox)

    def track(position: int) -> dict:
        return queue.describe()[position]

    def wait(condition, seconds: float = 30) -> None:
        deadline = time.monotonic() + seconds
        while not condition():
            assert time.monotonic() < deadline, f"Timed out. Queue: {queue.describe()}"
            time.sleep(0.02)

    def wait_until_read() -> None:
        wait(lambda: all(t["has_names"] or t["status"] == "failed" for t in queue.describe()))

    def wait_until_done() -> None:
        wait(lambda: all(t["status"] in ("ready", "failed") for t in queue.describe()))

    yield SimpleNamespace(
        youtube=youtube,
        toolbox=toolbox,
        downloader=downloader,
        queue=queue,
        settings=settings,
        music=music,
        http=app.test_client(),
        track=track,
        wait=wait,
        wait_until_read=wait_until_read,
        wait_until_done=wait_until_done,
    )
    queue.close()
