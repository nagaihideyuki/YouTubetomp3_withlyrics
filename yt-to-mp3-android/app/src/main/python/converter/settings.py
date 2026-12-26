"""Settings that survive a restart."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from .errors import UserError
from .library import prepare_folder

log = logging.getLogger(__name__)

BITRATES = (128, 192, 320)


@dataclass(frozen=True)
class Settings:
    folder: str = "YouTube"  # inside the phone's Music folder
    kbps: int = 192
    clean_titles: bool = True
    square_covers: bool = True
    lyrics: bool = True
    auto_captions: bool = False  # use YouTube's automatic ones if there are no better lyrics


class SettingsStore:
    def __init__(self, path: Path, music: Path) -> None:
        self._path = path
        self._music = music
        self.current = self._load()

    @property
    def output_dir(self) -> Path:
        return self._music / self.current.folder

    @property
    def output_name(self) -> str:
        """The folder as the phone's file manager shows it, such as Music/YouTube."""
        return "/".join(filter(None, (self._music.name, self.current.folder)))

    def update(self, changes: dict[str, Any]) -> None:
        """Check and save changes. Raises UserError if something is wrong."""
        new = self._apply(self.current, changes)
        self._path.write_text(json.dumps(asdict(new), indent=2, ensure_ascii=False), encoding="utf-8")
        self.current = new

    def _load(self) -> Settings:
        try:
            return self._apply(Settings(), json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return Settings()
        except (UserError, OSError, ValueError, TypeError, AttributeError) as error:
            log.warning("Ignoring unreadable settings: %s", error)
            return Settings()

    def _apply(self, settings: Settings, changes: dict[str, Any]) -> Settings:
        checked: dict[str, Any] = {}
        for name, value in changes.items():
            if name == "folder":
                checked[name] = prepare_folder(self._music, str(value))
            elif name == "kbps":
                if value not in BITRATES:
                    raise UserError(f"Choose one of {', '.join(map(str, BITRATES))} kbps.")
                checked[name] = int(value)
            elif name in ("clean_titles", "square_covers", "lyrics", "auto_captions"):
                checked[name] = bool(value)
            else:
                raise UserError(f"Unknown setting: {name}")
        return replace(settings, **checked)
