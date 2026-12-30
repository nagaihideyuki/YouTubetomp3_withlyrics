"""What the Android side talks to. The page calls actions by name, with JSON in and out."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from . import lrc
from .downloader import Downloader
from .engine import Engine
from .errors import UserError
from .jobs import Queue
from .lrclib import Lrclib
from .lyrics import Kind, LyricsFinder
from .settings import BITRATES, SettingsStore
from .tools import Toolbox, link_programs
from .websites import KuGou, LyricsOvh, NetEase, Website

log = logging.getLogger(__name__)

_LONGEST_WAIT_SECONDS = 20


class Phone(Protocol):
    def fileChanged(self, path: str) -> None:
        """Have the phone's music library look at this file again."""


def start(version: str, files: str, libraries: str, music: str, online: bool, phone: Phone) -> App:
    """Called once by the Android side.

    version: this app's own. files: its private folder. libraries: where Android unpacked the programs.
    music: the phone's Music folder. online: whether the phone is, right now.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    private = Path(files)
    programs = private / "bin"
    link_programs(Path(libraries), programs)
    return App(version, private, programs, Path(music), online, phone)


class App:
    def __init__(self, version: str, private: Path, programs: Path, music: Path, online: bool, phone: Phone) -> None:
        self.settings = SettingsStore(private / "settings.json", music)
        self.toolbox = Toolbox(programs)
        self.engine = Engine(private / "yt-dlp", on_change=lambda: self.queue.refresh())
        self.downloader = Downloader(self.engine, self.toolbox.js_engine, cache=private / "yt-dlp-cache")
        self.lrclib = Lrclib(version)
        self.websites: dict[Kind, Website] = {
            Kind.NETEASE: NetEase(version),
            Kind.KUGOU: KuGou(version),
            Kind.OVH: LyricsOvh(version),
        }
        self.queue = Queue(
            self.downloader,
            LyricsFinder(self.lrclib, self.websites),
            self.settings,
            self.toolbox,
            folder=private / "tracks",
            online=online,
            on_file_changed=lambda path: phone.fileChanged(str(path)),
        )
        self._actions: dict[str, Callable[..., Any]] = {
            "state": self._state,
            "add": self._add,
            "start": self.queue.start,
            "retry": self.queue.retry,
            "edit": self.queue.edit,
            "remove": self.queue.remove,
            "clear": self.queue.clear,
            "lyrics": self.queue.lyrics,
            "find_lyrics": self.queue.find_lyrics,
            "save_lyrics": self.queue.save_lyrics,
            "read_lyrics_file": self._read_lyrics_file,
            "settings": self._change_settings,
            "check_tools": self._check_tools,
            "update_ytdlp": self.engine.update_in_background,
        }

    # --- For the page ---------------------------------------------------------------

    def call(self, action: str, data: str) -> str:
        """Run one action. Answers {"result": …} or {"error": "what to tell the user"}."""
        try:
            return json.dumps({"result": self._actions[action](**json.loads(data))})
        except UserError as error:
            return json.dumps({"error": str(error)})
        except Exception as error:
            log.exception("%s failed", action)
            return json.dumps({"error": f"Something unexpected went wrong. {type(error).__name__}: {error}"})

    def _state(self, since: str = "") -> dict[str, Any]:
        """Everything the page shows, as soon as it differs from the version the page has."""
        version = self.queue.wait_for_change(since, _LONGEST_WAIT_SECONDS)
        if version == since:
            return {"version": version}
        current = self.settings.current
        return {
            "version": version,
            "tracks": self.queue.describe(),
            "batch": self.queue.describe_batch(),
            "settings": {
                "folder": current.folder,
                "folder_shown": self.settings.output_name,
                "kbps": current.kbps,
                "bitrates": BITRATES,
                "clean_titles": current.clean_titles,
                "square_covers": current.square_covers,
                "lyrics": current.lyrics,
                "auto_captions": current.auto_captions,
            },
            "tools": [
                {"name": tool.name, "version": tool.version, "problem": tool.problem} for tool in self.toolbox.tools
            ],
            "ytdlp": self.engine.describe(),
        }

    def _add(self, text: str) -> dict[str, Any]:
        parsed = self.queue.add(text)
        return {
            "added": len(parsed.links),
            "duplicates": len(parsed.duplicates),
            "waiting": sum(track["status"] == "queued" and not track["approved"] for track in self.queue.describe()),
            "rejected": [{"text": r.text, "reason": r.reason} for r in parsed.rejected],
        }

    def _change_settings(self, **changes: Any) -> None:
        self.settings.update(changes)
        if "clean_titles" in changes:
            self.queue.suggest_names_again()
        self.queue.refresh()

    def _read_lyrics_file(self, data: str) -> str:
        """The text of a file on the phone. The page sends it as Base64."""
        return lrc.decode(base64.b64decode(data))

    def _check_tools(self) -> None:
        self.toolbox.check()
        self.queue.refresh()

    # --- For the Android side -------------------------------------------------------

    def batch(self, since: str, seconds: float) -> str:
        """What the notification shows, as soon as it changes or after a few seconds."""
        version = self.queue.wait_for_change(since, seconds)
        return json.dumps({"version": version, **self.queue.describe_batch()})

    def set_online(self, online: bool) -> None:
        self.queue.set_online(online)

    def opened(self) -> None:
        """The user opened the app: a good moment to look for a newer yt-dlp."""
        self.engine.update_in_background(only_if_due=True)
