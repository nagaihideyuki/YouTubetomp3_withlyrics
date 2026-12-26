"""Save and rename songs in the phone's Music folder.

Android lets an app create and change its own audio files there without asking for
permission, as long as their names end in .mp3 or another audio extension.
"""

from __future__ import annotations

import itertools
import re
import shutil
from pathlib import Path

from .errors import UserError


def save(mp3: Path, folder: Path, stem: str) -> Path:
    """Move a finished MP3 into the folder, as "stem (2).mp3" if the name is taken."""
    folder.mkdir(parents=True, exist_ok=True)
    target = _claim_name(folder, stem)
    try:
        shutil.copyfile(mp3, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    mp3.unlink(missing_ok=True)
    return target


def rename(current: Path, stem: str) -> Path:
    """Rename a saved MP3 after its title or artist changed."""
    if re.fullmatch(re.escape(stem) + r"(?: \(\d+\))?", current.stem):
        return current
    wanted = current.with_name(f"{stem}.mp3")
    if wanted.exists() and wanted.samefile(current):
        # Same name with different capitals. Android's shared storage ignores case.
        return current.rename(wanted)
    target = _claim_name(current.parent, stem)
    try:
        return current.replace(target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def _claim_name(folder: Path, stem: str) -> Path:
    """Create an empty file under the first free name.

    Creating it is what makes this safe: mode "x" fails if the file exists, so
    nothing can take the name between checking and saving.
    """
    for number in itertools.count(1):
        path = folder / (f"{stem}.mp3" if number == 1 else f"{stem} ({number}).mp3")
        try:
            path.open("x").close()
            return path
        except FileExistsError:
            continue
    raise AssertionError("unreachable")


def prepare_folder(music: Path, text: str) -> str:
    """Check a folder name inside Music, such as "YouTube" or "YouTube/Rock", and create it."""
    parts = [re.sub(r'[\x00-\x1f\\:*?"<>|]', "", part).strip(" .") for part in text.split("/")]
    parts = [part for part in parts if part]
    if parts and parts[0].casefold() == music.name.casefold():
        parts = parts[1:]  # typed as "Music/YouTube"
    name = "/".join(parts)
    try:
        (music / name).mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        raise UserError(f"{name} is a file, not a folder.") from None
    except OSError as error:
        raise UserError(f"Can’t create the folder {name}: {error.strerror or error}") from None
    return name
