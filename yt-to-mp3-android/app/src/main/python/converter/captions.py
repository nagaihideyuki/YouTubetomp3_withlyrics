"""YouTube's captions as lyrics, for songs that LRCLIB doesn't have.

yt-dlp can convert captions to LRC too, but it needs ffmpeg's subtitle parts for that, which this app
leaves out. Doing it here also gets rid of what isn't sung, such as "[Music]" and "♪".
"""

from __future__ import annotations

import re
from typing import Any

from .lrc import stamp, tidy

# Fewer lines than that are a greeting or credits, not lyrics.
_FEWEST_LINES = 5
# After longer pauses an empty line follows, so that the last words don't stay on the screen.
_PAUSE_MILLISECONDS = 4000

_NOT_SUNG = re.compile(r"[♩♪♫♬🎵🎶\u200b]|\[[^\[\]]*\]|［[^［］]*］")


def own_captions(raw: dict[str, Any]) -> tuple[str, str]:
    """Where to get the captions in the language of the song: written by people, and automatic ones.

    Either is empty if there are none. Many videos only have translations, and those are no lyrics.
    """
    written = {language: tracks for language, tracks in (raw.get("subtitles") or {}).items() if language != "live_chat"}
    automatic = raw.get("automatic_captions") or {}
    heard = next((name.removesuffix("-orig") for name in automatic if name.endswith("-orig")), "")
    sung = raw.get("language") or heard
    if not sung and len(written) == 1:
        [sung] = written
    similar = [tracks for language, tracks in written.items() if sung and _base(language) == _base(sung)]
    by_people = written.get(sung) or next(iter(similar), [])
    return _address(by_people), _address(automatic.get(f"{heard}-orig") or [])


def to_lrc(captions: dict[str, Any]) -> str:
    """Convert captions in YouTube's own format, json3. Empty if they don't look like lyrics."""
    lines: list[tuple[int, str]] = []
    end = 0
    for event in captions.get("events") or []:
        words = "".join(part.get("utf8", "") for part in event.get("segs") or [])
        words = " ".join(_NOT_SUNG.sub(" ", words).split())
        start = event.get("tStartMs", 0)
        if not words:
            continue
        if lines and lines[-1][1] == words and start - lines[-1][0] < 1000:
            continue  # the same line drawn twice, for example as its shadow
        if lines and start - end > _PAUSE_MILLISECONDS:
            lines.append((end, ""))
        lines.append((start, words))
        end = start + event.get("dDurationMs", 0)
    if sum(bool(words) for _, words in lines) < _FEWEST_LINES:
        return ""
    return tidy("\n".join(f"{stamp(start)}{words}" for start, words in lines))


def _base(language: str) -> str:
    return language.split("-")[0]


def _address(tracks: list[dict[str, Any]]) -> str:
    return next((track["url"] for track in tracks if track.get("ext") == "json3"), "")
