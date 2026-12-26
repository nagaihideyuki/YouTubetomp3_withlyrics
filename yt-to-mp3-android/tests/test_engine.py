"""Replacing yt-dlp with a newer one while the app is running."""

import hashlib
import io
import json
import sys
import threading
import time
import urllib.error
import zipfile

import pytest

from converter import engine
from converter.engine import Engine


class FakePyPI:
    def __init__(self) -> None:
        self.pages: dict[str, bytes] = {}
        self.requests: list[str] = []

    def publish(self, version: str, code: str = "", python: str = ">=3.10", damaged: bool = False) -> None:
        self._add(
            "yt-dlp",
            version,
            {
                "yt_dlp/__init__.py": (
                    "from . import version\n"
                    f"class YoutubeDL:\n def __init__(self, _): {code or 'pass'}\n def close(self): pass\n"
                ),
                "yt_dlp/version.py": f"__version__ = '{'.'.join(part.zfill(2) for part in version.split('.'))}'\n",
            },
            python,
            ['yt-dlp-ejs==1.2.3; extra == "default"', 'mutagen; extra == "default"'],
            damaged,
        )
        self._add("yt-dlp-ejs", "1.2.3", {"yt_dlp_ejs/__init__.py": "version = '1.2.3'\n"}, python, [], False)

    def _add(self, package, version, files, python, needs, damaged) -> None:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as wheel:
            for name, text in files.items():
                wheel.writestr(name, text)
        file = f"{package.replace('-', '_')}-{version}-py3-none-any.whl"
        digest = hashlib.sha256(buffer.getvalue() + (b"!" if damaged else b"")).hexdigest()
        release = {
            "info": {"version": version, "requires_python": python, "requires_dist": needs},
            "urls": [
                {"filename": f"{package}-{version}.tar.gz", "url": "https://files/source", "digests": {"sha256": ""}},
                {"filename": file, "url": f"https://files/{file}", "digests": {"sha256": digest}},
            ],
        }
        for page in (package, f"{package}/{version}"):
            self.pages[f"https://pypi.org/pypi/{page}/json"] = json.dumps(release).encode()
        self.pages[f"https://files/{file}"] = buffer.getvalue()

    def fetch(self, url: str) -> bytes:
        self.requests.append(url)
        if url not in self.pages:
            raise urllib.error.URLError("offline")
        return self.pages[url]


@pytest.fixture
def pypi(monkeypatch):
    """A fake PyPI. Afterwards the real yt-dlp is back in place for the other tests."""
    pypi = FakePyPI()
    monkeypatch.setattr(engine, "_fetch", pypi.fetch)
    monkeypatch.setattr(sys, "path", sys.path[:])
    ours = {name: module for name, module in sys.modules.items() if name.partition(".")[0] in ("yt_dlp", "yt_dlp_ejs")}
    yield pypi
    engine._forget_modules()
    sys.modules.update(ours)


@pytest.fixture
def make_engine(tmp_path):
    return lambda: Engine(tmp_path / "yt-dlp", on_change=lambda: None)


def update(running: Engine, **options) -> str:
    running.update_in_background(**options)
    deadline = time.monotonic() + 10
    while running.describe()["checking"]:
        assert time.monotonic() < deadline
        time.sleep(0.01)
    return running.message


def test_starts_with_the_version_that_came_with_the_app(pypi, make_engine):
    running = make_engine()
    with running.use() as yt_dlp:
        assert running.version == yt_dlp.version.__version__
        assert hasattr(yt_dlp, "YoutubeDL") and "site-packages" in yt_dlp.__file__


def test_updates_and_stays_updated_after_a_restart(pypi, make_engine, tmp_path):
    pypi.publish("2098.4.1")
    running = make_engine()
    assert update(running) == "Updated to 2098.4.1."
    with running.use() as yt_dlp:
        assert yt_dlp.version.__version__ == running.version == "2098.04.01"
        import yt_dlp_ejs

        assert yt_dlp_ejs.version == "1.2.3"
    assert update(running) == "This is the newest version."

    again = make_engine()
    assert again.version == "2098.4.1"  # known before anything is loaded
    with again.use() as yt_dlp:
        assert yt_dlp.version.__version__ == "2098.04.01"

    pypi.publish("2099.12.1")
    assert update(again) == "Updated to 2099.12.1."
    assert [p.name for p in (tmp_path / "yt-dlp").iterdir() if p.is_dir()] == ["2099.12.1"]


def test_a_running_download_finishes_with_the_old_version(pypi, make_engine):
    pypi.publish("2098.4.1")
    running = make_engine()
    with running.use() as old:
        running.update_in_background()
        time.sleep(0.3)
        assert running.describe()["checking"]  # it waits
        assert old.version.__version__ != "2098.04.01"

        seen = []

        def next_track():
            with running.use() as yt_dlp:
                seen.append(yt_dlp.version.__version__)

        thread = threading.Thread(target=next_track)
        thread.start()
        time.sleep(0.1)
        assert not seen  # and so does the next track
    thread.join(timeout=5)
    assert seen == ["2098.04.01"]


def test_a_version_that_does_not_work_is_dropped(pypi, make_engine, tmp_path):
    pypi.publish("2098.4.1")
    running = make_engine()
    update(running)
    pypi.publish("2099.1.1", code="raise RuntimeError('broken')")
    assert update(running) == "Version 2099.1.1 doesn’t work in this app, so it keeps using 2098.04.01."
    with running.use() as yt_dlp:
        assert yt_dlp.version.__version__ == "2098.04.01"
    assert [p.name for p in (tmp_path / "yt-dlp").iterdir() if p.is_dir()] == ["2098.4.1"]

    pypi.requests.clear()
    assert update(running).startswith("Version 2099.1.1 doesn’t work")
    assert len(pypi.requests) == 1  # it isn't downloaded a second time


def test_a_damaged_download_is_refused(pypi, make_engine, tmp_path):
    pypi.publish("2098.4.1", damaged=True)
    running = make_engine()
    before = running.version
    assert update(running) == "The update failed. yt_dlp-2098.4.1-py3-none-any.whl arrived damaged."
    assert running.version == before
    assert not [p for p in (tmp_path / "yt-dlp").iterdir() if p.is_dir()]


def test_offline(pypi, make_engine):
    assert update(make_engine()) == "Couldn’t reach pypi.org. Is the phone online?"


def test_a_version_for_a_newer_python_is_left_alone(pypi, make_engine):
    pypi.publish("2098.4.1", python=">=3.99")
    assert update(make_engine()) == "Version 2098.4.1 needs a newer version of this app."


def test_opening_the_app_only_checks_twice_a_day(pypi, make_engine):
    pypi.publish("2098.4.1")
    update(make_engine(), only_if_due=True)
    pypi.requests.clear()
    update(make_engine(), only_if_due=True)
    assert not pypi.requests
    update(make_engine())  # the button always checks
    assert pypi.requests


def test_cut_off_and_outdated_downloads_are_removed(pypi, make_engine, tmp_path):
    for name in ("unfinished", "2020.1.1"):
        (tmp_path / "yt-dlp" / name).mkdir(parents=True)
    make_engine()
    assert not list((tmp_path / "yt-dlp").iterdir())


def test_the_slowest_step_is_kept_for_the_next_song(make_engine):
    """If a later yt-dlp moves this switch, every song takes many seconds longer to read on a phone."""
    with make_engine().use():
        assert sys.modules["yt_dlp.extractor.youtube.jsc._builtin.ejs"].EJSBaseJCP._ENABLE_PREPROCESSED_PLAYER_CACHE
