"""Which yt-dlp the app uses, and replacing it with a newer one.

YouTube changes often, and only a recent yt-dlp keeps up. The app comes with one version
and downloads newer ones from PyPI, yt-dlp's official source, into its own folder.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import importlib.metadata
import io
import json
import logging
import re
import shutil
import sys
import threading
import time
import urllib.request
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

log = logging.getLogger(__name__)

_PACKAGES = ("yt_dlp", "yt_dlp_ejs")
_CHECK_AGAIN_SECONDS = 12 * 3600


class Engine:
    def __init__(self, folder: Path, on_change: Callable[[], None]) -> None:
        self._folder = folder
        self._folder.mkdir(parents=True, exist_ok=True)
        self._state_file = folder / "state.json"
        self._on_change = on_change
        self._idle = threading.Condition()  # guards everything below
        self._users = 0
        self._replacing = False
        self._module: ModuleType | None = None
        self._active: Path | None = None  # None means the version that came with the app
        self._checking = False
        self.message = ""
        self._bundled = importlib.metadata.version("yt-dlp")
        for path in self._folder.iterdir():
            if path.is_dir() and not _is_newer(path.name, self._bundled):
                shutil.rmtree(path, ignore_errors=True)  # a cut-off download, or older than the app's own version
        self.version = next((folder.name for folder in self._downloaded()), self._bundled)

    # --- Using it -------------------------------------------------------------------

    @contextlib.contextmanager
    def use(self) -> Iterator[ModuleType]:
        """The yt_dlp module. It isn't replaced while anyone is using it."""
        with self._idle:
            self._idle.wait_for(lambda: not self._replacing)
            if self._module is None:
                self._load()
            self._users += 1
            module = self._module
        try:
            assert module is not None
            yield module
        finally:
            with self._idle:
                self._users -= 1
                self._idle.notify_all()

    def _load(self) -> None:
        """Import the newest version that works."""
        for folder in [*self._downloaded(), None]:
            _forget_modules()
            if folder:
                sys.path.insert(0, str(folder))
            importlib.invalidate_caches()
            try:
                module = importlib.import_module("yt_dlp")
                module.YoutubeDL({"quiet": True, "logger": log}).close()
            except Exception as error:
                if folder is None:
                    raise
                log.warning("yt-dlp %s doesn't work here, so it's removed: %r", folder.name, error)
                sys.path.remove(str(folder))
                self._remember(broken=folder.name)
                shutil.rmtree(folder, ignore_errors=True)
                continue
            _keep_prepared_players()
            self._module, self._active = module, folder
            self.version = module.version.__version__
            log.info("Using yt-dlp %s", self.version)
            return

    def _downloaded(self) -> list[Path]:
        """Versions newer than the one that came with the app, newest first."""
        newer = [f for f in self._folder.iterdir() if f.is_dir() and _is_newer(f.name, self._bundled)]
        return sorted(newer, key=lambda folder: _as_numbers(folder.name), reverse=True)

    # --- Updating it ----------------------------------------------------------------

    def describe(self) -> dict[str, Any]:
        return {"version": self.version, "checking": self._checking, "message": self.message}

    def update_in_background(self, only_if_due: bool = False) -> None:
        if only_if_due and time.time() - self._state().get("checked", 0) < _CHECK_AGAIN_SECONDS:
            return
        with self._idle:
            if self._checking:
                return
            self._checking = True
            self.message = ""
        threading.Thread(target=self._update, name="yt-dlp update", daemon=True).start()
        self._on_change()

    def _update(self) -> None:
        try:
            self.message = self._download_newest()
            self._remember(checked=time.time())
        except Exception as error:
            log.warning("Couldn't update yt-dlp: %r", error)
            offline = isinstance(error, OSError)
            self.message = "Couldn’t reach pypi.org. Is the phone online?" if offline else f"The update failed. {error}"
        finally:
            self._checking = False
            self._on_change()

    def _download_newest(self) -> str:
        release = _pypi("yt-dlp")
        newest = release["info"]["version"]
        if not _is_newer(newest, self.version):
            return "This is the newest version."
        if newest == self._state().get("broken"):
            return f"Version {newest} doesn’t work in this app, so it keeps using {self.version}."
        if not _supports_this_python(release["info"].get("requires_python") or ""):
            return f"Version {newest} needs a newer version of this app."

        # The scripts that solve YouTube's JavaScript puzzles come separately, in the version yt-dlp names.
        needs = " ".join(release["info"].get("requires_dist") or [])
        puzzles = re.search(r"\byt-dlp-ejs\s*==\s*([\w.]+)", needs)
        wheels = [_wheel(release)]
        if puzzles:
            wheels.append(_wheel(_pypi(f"yt-dlp-ejs/{puzzles[1]}")))

        unfinished = self._folder / "unfinished"
        shutil.rmtree(unfinished, ignore_errors=True)
        for wheel in wheels:
            wheel.extractall(unfinished)
        unfinished.rename(self._folder / newest)

        self._replace()
        if _is_newer(newest, self.version):
            return f"Version {newest} doesn’t work in this app, so it keeps using {self.version}."
        return f"Updated to {newest}."

    def _replace(self) -> None:
        """Switch to the new version once nothing is using the old one."""
        with self._idle:
            self._replacing = True
            try:
                self._idle.wait_for(lambda: self._users == 0)
                previous = self._active
                if previous:
                    sys.path.remove(str(previous))
                self._load()
                if previous and previous != self._active:
                    shutil.rmtree(previous, ignore_errors=True)
            finally:
                self._replacing = False
                self._idle.notify_all()

    def _state(self) -> dict[str, Any]:
        with contextlib.suppress(OSError, ValueError):
            return json.loads(self._state_file.read_text(encoding="utf-8"))
        return {}

    def _remember(self, **values: Any) -> None:
        self._state_file.write_text(json.dumps({**self._state(), **values}), encoding="utf-8")


def _keep_prepared_players() -> None:
    """Have yt-dlp keep the result of its slowest step in its cache folder.

    For every video, YouTube sets a puzzle whose solution hides in the script of its player. Preparing
    that script takes QuickJS many seconds on a phone, but the result is good for all videos until YouTube
    changes the script, every few days. yt-dlp can keep it, but leaves that off because it never tidies up.
    Downloader does that.
    """
    try:
        solver = importlib.import_module("yt_dlp.extractor.youtube.jsc._builtin.ejs").EJSBaseJCP
        if not solver._ENABLE_PREPROCESSED_PLAYER_CACHE:
            solver._ENABLE_PREPROCESSED_PLAYER_CACHE = True
    except (ImportError, AttributeError) as error:
        log.warning("yt-dlp's cache for prepared players has moved, so songs are read more slowly: %r", error)


def _forget_modules() -> None:
    for name in [name for name in sys.modules if name.partition(".")[0] in _PACKAGES]:
        del sys.modules[name]


def _as_numbers(version: str) -> tuple[int, ...]:
    """yt-dlp versions are dates. yt-dlp itself writes 2026.04.01, but PyPI writes 2026.4.1."""
    return tuple(int(part) for part in version.split(".") if part.isdigit())


def _is_newer(version: str, than: str) -> bool:
    return _as_numbers(version) > _as_numbers(than)


def _supports_this_python(requirement: str) -> bool:
    minimum = re.search(r">=\s*(\d+)\.(\d+)", requirement)
    return not minimum or sys.version_info[:2] >= (int(minimum[1]), int(minimum[2]))


def _pypi(package: str) -> dict[str, Any]:
    return json.loads(_fetch(f"https://pypi.org/pypi/{package}/json"))


def _wheel(release: dict[str, Any]) -> zipfile.ZipFile:
    file = next(f for f in release["urls"] if f["filename"].endswith("-none-any.whl"))
    data = _fetch(file["url"])
    if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
        raise ValueError(f"{file['filename']} arrived damaged.")
    return zipfile.ZipFile(io.BytesIO(data))


def _fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=30) as reply:
        return reply.read()
