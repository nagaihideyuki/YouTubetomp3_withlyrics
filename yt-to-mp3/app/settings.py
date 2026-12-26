"""Settings that survive a restart, kept in data/settings.json."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from .errors import UserError
from .library import prepare_folder

log = logging.getLogger(__name__)

BITRATES = (128, 192, 320)


@dataclass(frozen=True)
class Settings:
    output_dir: Path = field(default_factory=lambda: Path.home() / "Downloads" / "Music")
    kbps: int = 192
    clean_titles: bool = True
    square_covers: bool = True


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self.current = self._load()

    def update(self, changes: dict[str, Any]) -> Settings:
        """Check and save changes. Raises UserError if something is wrong."""
        new = _apply(self.current, changes)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        data = {**asdict(new), "output_dir": str(new.output_dir)}
        self._path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        self.current = new
        return new

    def _load(self) -> Settings:
        if not self._path.exists():
            return Settings()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            # The saved folder may be on a drive that isn't plugged in right now. Keep it
            # anyway: saving a track reports the problem, and the setting isn't lost.
            folder = Path(data.pop("output_dir"))
            return replace(_apply(Settings(), data), output_dir=folder)
        except (UserError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            log.warning("Ignoring unreadable settings in %s: %s", self._path, error)
            return Settings()


def _apply(settings: Settings, changes: dict[str, Any]) -> Settings:
    checked: dict[str, Any] = {}
    for name, value in changes.items():
        if name == "output_dir":
            checked[name] = prepare_folder(str(value))
        elif name == "kbps":
            if value not in BITRATES:
                raise UserError(f"Choose one of {', '.join(map(str, BITRATES))} kbps.")
            checked[name] = int(value)
        elif name in ("clean_titles", "square_covers"):
            checked[name] = bool(value)
        else:
            raise UserError(f"Unknown setting: {name}")
    return replace(settings, **checked)
