"""The startup check, with a PATH that contains only what each test puts there."""

import sys
from pathlib import Path

import pytest

from app.tools import Toolbox, _first_version

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="uses shell scripts as stand-ins")

FFMPEG = 'case "$*" in *encoders*) echo " A..... libmp3lame";; *) echo "ffmpeg version 7.1.1-full";; esac'


@pytest.fixture
def path(tmp_path, monkeypatch):
    # yt-dlp also looks next to Python itself, where a real Deno may be installed.
    monkeypatch.setattr("sysconfig.get_path", lambda *_: str(tmp_path / "none"))
    monkeypatch.setenv("PATH", str(tmp_path))

    def install(name: str, script: str) -> None:
        program = Path(tmp_path / name)
        program.write_text(f"#!/bin/sh\n{script}\n")
        program.chmod(0o755)

    return install


def report(toolbox: Toolbox) -> dict[str, tuple[bool, str]]:
    return {tool.key: (tool.ok, tool.version if tool.ok else tool.problem) for tool in toolbox.tools}


def test_everything_missing(path):
    toolbox = Toolbox()
    assert not toolbox.ready
    assert [tool.ok for tool in toolbox.tools] == [False, False, False]
    assert all(tool.problem for tool in toolbox.tools)
    # One command installs both ffmpeg and ffprobe, so it's only shown once.
    assert [bool(tool.fixes) for tool in toolbox.tools] == [True, False, True]
    assert toolbox.js_runtimes == {}


def test_only_ffprobe_missing(path):
    path("ffmpeg", FFMPEG)
    ffmpeg, ffprobe, _ = Toolbox().tools
    assert ffmpeg.ok and not ffprobe.ok
    assert ffprobe.fixes


def test_installing_and_checking_again(path):
    toolbox = Toolbox()
    path("ffmpeg", FFMPEG)
    path("ffprobe", 'echo "ffprobe version 7.1.1"')
    path("node", "echo v24.1.0")
    assert not toolbox.ready
    toolbox.check()
    assert toolbox.ready
    assert report(toolbox) == {
        "ffmpeg": (True, "7.1.1"),
        "ffprobe": (True, "7.1.1"),
        "js": (True, "Node.js 24.1.0"),
    }
    # Without this, yt-dlp would ignore Node.js, because it only tries Deno by default.
    assert toolbox.js_runtimes == {"node": {"path": "node"}}


@pytest.mark.parametrize(
    ("printed", "shown"),
    [
        ("6.1.1-3ubuntu5", "6.1.1"),
        ("7.1.1-full_build-www.gyan.dev", "7.1.1"),
        ("n8.0", "8.0"),
        ("N-130772-g8f210b5753-20261225", "N-130772-g8f210b5753"),
        ("2026-12-01-git-0a1b2c-full_build", "2026-12-01"),
    ],
)
def test_ffmpeg_versions_are_shortened(printed, shown):
    assert _first_version(f"ffmpeg version {printed} Copyright (c) 2000-2026") == shown


def test_node_that_is_too_old_is_named(path):
    path("node", "echo v18.19.0")
    ok, problem = report(Toolbox())["js"]
    assert not ok
    assert problem.startswith("Node.js 18.19.0 is too old")


def test_ffmpeg_without_mp3_support(path):
    path("ffmpeg", 'echo "ffmpeg version 7.0"')
    ok, problem = report(Toolbox())["ffmpeg"]
    assert (ok, "no MP3 encoder" in problem) == (False, True)
