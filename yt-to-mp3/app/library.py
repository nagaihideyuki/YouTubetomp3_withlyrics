"""Files and folders: save tracks without overwriting, rename, browse, open."""

from __future__ import annotations

import errno
import itertools
import os
import re
import shutil
import string
import subprocess
import sys
from pathlib import Path

from .errors import UserError


def save(mp3: Path, folder: Path, stem: str) -> Path:
    """Move a finished MP3 into the folder, as "stem (2).mp3" if the name is taken."""
    folder.mkdir(parents=True, exist_ok=True)
    target = _claim_name(folder, stem)
    try:
        _move(mp3, target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    os.utime(target)  # Players that sort by date should list it as new.
    return target


def rename(current: Path, stem: str) -> Path:
    """Rename a saved MP3 after its title or artist changed."""
    if re.fullmatch(re.escape(stem) + r"(?: \(\d+\))?", current.stem):
        return current
    wanted = current.with_name(f"{stem}.mp3")
    if wanted.exists() and wanted.samefile(current):
        # Same file, different capitals, on a drive that ignores case.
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


def _move(source: Path, target: Path) -> None:
    try:
        source.replace(target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        # Another drive. Copy under a hidden name first, so that a player or sync app
        # never picks up half a file.
        partial = target.with_name(f".{target.stem}.part")
        try:
            shutil.copyfile(source, partial)
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        source.unlink()


def prepare_folder(text: str) -> Path:
    """Check a folder the user typed or picked, creating it if needed."""
    text = text.strip().strip('"').strip()
    if not text:
        raise UserError("Enter a folder.")
    folder = Path(text).expanduser()
    if not folder.is_absolute():
        raise UserError(f"Enter the full path, for example {Path.home() / 'Music'}")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".write-test-{os.getpid()}"
        probe.touch()
        probe.unlink()
    except FileExistsError:
        raise UserError(f"{folder} is a file, not a folder.") from None
    except OSError as error:
        raise UserError(f"Can't save to {folder}: {error.strerror or error}") from None
    return folder.resolve()


def browse(text: str) -> dict[str, object]:
    """List the folders inside a folder, for the folder picker."""
    if text == "" and sys.platform == "win32":
        return {"path": "", "parent": None, "folders": [{"name": d, "path": d} for d in _windows_drives()]}

    path = Path(text or "~").expanduser()
    # Start from the nearest folder that exists, so a deleted folder isn't a dead end.
    while not path.is_dir() and path != path.parent:
        path = path.parent
    path = path.resolve()

    folders = []
    try:
        for entry in os.scandir(path):
            try:
                if entry.is_dir() and not entry.name.startswith((".", "$")):
                    folders.append({"name": entry.name, "path": entry.path})
            except OSError:
                continue
    except PermissionError:
        raise UserError(f"You don't have permission to open {path}") from None
    folders.sort(key=lambda f: f["name"].casefold())

    at_top = path == path.parent
    parent = "" if at_top and sys.platform == "win32" else None if at_top else str(path.parent)
    return {"path": str(path), "parent": parent, "folders": folders}


def _windows_drives() -> list[str]:
    return [f"{letter}:\\" for letter in string.ascii_uppercase if os.path.exists(f"{letter}:\\")]


def open_in_file_manager(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(folder)
        return
    program = "open" if sys.platform == "darwin" else "xdg-open"
    if not shutil.which(program):
        raise UserError(f"No file manager found. The folder is {folder}")
    subprocess.Popen(
        [program, str(folder)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def display_path(path: Path) -> str:
    """Shorten the home folder to ~ for display."""
    try:
        return str(Path("~") / path.relative_to(Path.home()))
    except ValueError:
        return str(path)
