"""Check for the programs yt-dlp depends on, and explain how to install missing ones."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date

import yt_dlp
from yt_dlp.globals import supported_js_runtimes

OLD_YTDLP_DAYS = 60
_RUNTIME_NAMES = {"deno": "Deno", "node": "Node.js", "bun": "Bun", "quickjs": "QuickJS", "quickjs-ng": "QuickJS-ng"}


@dataclass
class Tool:
    key: str
    name: str
    ok: bool
    version: str = ""
    problem: str = ""
    fixes: list[str] = field(default_factory=list)  # commands or short instructions


class Toolbox:
    """The result of the last check. Call check() again after installing something."""

    def __init__(self) -> None:
        self.tools: list[Tool] = []
        self.js_runtimes: dict[str, dict[str, str]] = {}
        self.check()

    @property
    def ready(self) -> bool:
        return all(tool.ok for tool in self.tools)

    def check(self) -> None:
        self.js_runtimes, js_tool = _check_js_runtime()
        ffmpeg, ffprobe = _check_ffmpeg(), _check_ffprobe()
        if not ffmpeg.ok:
            ffprobe.fixes = []  # the same command installs both
        self.tools = [ffmpeg, ffprobe, js_tool]

    @property
    def ytdlp_version(self) -> str:
        return yt_dlp.version.__version__

    @property
    def ytdlp_age_days(self) -> int:
        """yt-dlp versions are release dates, such as 2026.12.12."""
        try:
            year, month, day = (int(part) for part in self.ytdlp_version.split(".")[:3])
            return (date.today() - date(year, month, day)).days
        except ValueError:
            return 0

    @property
    def ytdlp_is_old(self) -> bool:
        return self.ytdlp_age_days > OLD_YTDLP_DAYS

    @property
    def ytdlp_update_command(self) -> str:
        return f'{_this_python()} -m pip install -U "yt-dlp[default]"'


def _check_ffmpeg() -> Tool:
    tool = Tool("ffmpeg", "ffmpeg", ok=False)
    output = _run("ffmpeg", "-version")
    if output is None:
        tool.problem = "Not found. It converts the audio to MP3."
        tool.fixes = _ffmpeg_install_commands()
        return tool
    tool.version = _first_version(output)
    if "libmp3lame" not in (_run("ffmpeg", "-hide_banner", "-encoders") or ""):
        tool.problem = "Found, but this build has no MP3 encoder (libmp3lame). Install a full build."
        tool.fixes = _ffmpeg_install_commands()
        return tool
    tool.ok = True
    return tool


def _check_ffprobe() -> Tool:
    tool = Tool("ffprobe", "ffprobe", ok=False)
    output = _run("ffprobe", "-version")
    if output is None:
        tool.problem = "Not found. It comes with ffmpeg, so installing ffmpeg adds it too."
        tool.fixes = _ffmpeg_install_commands()
        return tool
    tool.version = _first_version(output)
    tool.ok = True
    return tool


def _check_js_runtime() -> tuple[dict[str, dict[str, str]], Tool]:
    """yt-dlp needs a JavaScript runtime to unlock YouTube's audio links.

    yt-dlp itself does the detection, so the minimum versions always match the
    yt-dlp that is installed. By default yt-dlp only tries Deno, so every runtime
    found here must be passed to it explicitly.
    """
    usable: dict[str, dict[str, str]] = {}
    versions: list[str] = []
    outdated: list[str] = []
    for key, runtime_class in supported_js_runtimes.value.items():
        info = runtime_class().info
        if info is None:
            continue
        label = f"{_RUNTIME_NAMES.get(info.name, info.name)} {info.version}"
        if info.supported:
            usable[key] = {"path": info.path}
            versions.append(label)
        else:
            needed = ".".join(map(str, runtime_class.MIN_SUPPORTED_VERSION))
            outdated.append(f"{label} is too old, {needed} or newer is needed.")

    tool = Tool("js", "JavaScript runtime", ok=bool(usable))
    if usable:
        tool.version = versions[0]
    else:
        tool.problem = " ".join(outdated) or "No Deno or Node.js found. yt-dlp needs one to read YouTube."
        tool.fixes = [
            f"{_this_python()} -m pip install deno",
            "Or install Node.js 22 or newer from https://nodejs.org",
        ]
    return usable, tool


def _ffmpeg_install_commands() -> list[str]:
    if sys.platform == "win32":
        return ["winget install --id Gyan.FFmpeg -e"]
    if sys.platform == "darwin":
        return ["brew install ffmpeg"]
    for manager, command in {
        "apt": "sudo apt install ffmpeg",
        "dnf": "sudo dnf install ffmpeg",
        "pacman": "sudo pacman -S ffmpeg",
        "zypper": "sudo zypper install ffmpeg",
    }.items():
        if shutil.which(manager):
            return [command]
    return ["Install ffmpeg with your package manager, or from https://ffmpeg.org/download.html"]


def _this_python() -> str:
    """The Python running this app, so that a pip command lands in the right place."""
    if " " not in sys.executable:
        return sys.executable  # PowerShell would treat a quoted path as text, not a command
    return f'"{sys.executable}"'


def _run(program: str, *args: str) -> str | None:
    """Output of a program, or None if it is missing or broken."""
    path = shutil.which(program)
    if not path:
        return None
    try:
        done = subprocess.run([path, *args], capture_output=True, text=True, errors="replace", timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _first_version(output: str) -> str:
    match = re.search(r"version\s+n?(\S+)", output)
    if not match:
        return ""
    # "7.1.1-full_build-www.gyan.dev" is release 7.1.1. Nightly builds have no release
    # number and look like "N-130772-g8f210b5753-20261225" or "2026-12-01-git-0a1b2c".
    release = re.match(r"\d+(?:\.\d+)+", match[1])
    return release[0] if release else "-".join(match[1].split("-")[:3])
