"""Check that the programs inside the app run on this phone."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_PROGRAMS = {
    # name: (what to run, what the user sees, what it's for)
    "ffmpeg": ("-version", "ffmpeg", "converts the audio to MP3"),
    "ffprobe": ("-version", "ffprobe", "checks the downloaded audio"),
    "qjs": ("--help", "QuickJS", "runs YouTube’s JavaScript, which yt-dlp needs"),
}


@dataclass(frozen=True)
class Tool:
    name: str
    version: str
    problem: str  # empty means it works


class Toolbox:
    """The result of the last check."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder  # the programs, under their usual names
        self.tools: list[Tool] = []
        self.check()

    @property
    def ready(self) -> bool:
        return not any(tool.problem for tool in self.tools)

    @property
    def js_engine(self) -> Path:
        return self.folder / "qjs"

    def check(self) -> None:
        self.tools = [self._check(program, *about) for program, about in _PROGRAMS.items()]

    def _check(self, program: str, option: str, name: str, purpose: str) -> Tool:
        try:
            result = subprocess.run([self.folder / program, option], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            return Tool(name, "", f"It {purpose}, but it doesn’t start on this phone: {error}")
        version = re.search(r"version (\S+)", result.stdout)
        if not version:
            return Tool(name, "", f"It {purpose}, but it stopped with error {result.returncode}: {result.stderr[:300]}")
        return Tool(name, version[1], "")


def link_programs(libraries: Path, folder: Path) -> None:
    """Give the programs their usual names and put them on the PATH.

    Android only lets an app run programs from its library folder, and only packs files
    named lib….so into it. That folder also moves with every update of the app.
    """
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for program in _PROGRAMS:
        (folder / program).symlink_to(libraries / f"lib{program}.so")
    os.environ["PATH"] = f"{folder}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
