"""Turn messy pasted text into a clean list of unique YouTube video links."""

from __future__ import annotations

import html
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

# Any YouTube address inside a line, with or without https://. The lookbehind stops
# "notyoutube.com" from matching.
_YOUTUBE_URL = re.compile(
    r"""(?<![\w.-])
        (?:https?://|//)?
        (?:[\w-]+\.)*(?:youtube(?:-nocookie)?\.com|youtu\.be)
        (?![\w.-])
        [^\s<>"'`,;|]*""",
    re.IGNORECASE | re.VERBOSE,
)
# Two links pasted back to back with no line break between them.
_GLUED_URL = re.compile(r"(?<=\S)(?=https?://)", re.IGNORECASE)
_VIDEO_ID = re.compile(r"([0-9A-Za-z_-]{11})(?![0-9A-Za-z_-])")
_ID_IN_PATH = {"shorts", "live", "embed", "v", "e", "watch"}
# Embed pages that are not videos but happen to be 11 characters long, like an ID.
_NOT_IDS = {"videoseries", "live_stream"}


@dataclass(frozen=True)
class Link:
    video_id: str
    line: int

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


@dataclass(frozen=True)
class Rejected:
    line: int
    text: str
    reason: str


@dataclass
class ParsedLinks:
    links: list[Link] = field(default_factory=list)
    duplicates: list[Link] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)


def parse_links(text: str, already_queued: Collection[str] = ()) -> ParsedLinks:
    """Read links line by line, keeping their order.

    Two links are duplicates when they point to the same video, even if one is a
    youtu.be link and the other has a playlist or timestamp attached.
    """
    result = ParsedLinks()
    seen = set(already_queued)

    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = html.unescape(raw_line).strip()
        if not line:
            continue

        urls = _YOUTUBE_URL.findall(_GLUED_URL.sub(" ", line))
        if not urls:
            result.rejected.append(Rejected(number, line, "Not a YouTube link"))
            continue

        for url in urls:
            video_id, problem = _read_video_id(url)
            if problem:
                result.rejected.append(Rejected(number, url, problem))
                continue
            link = Link(video_id, number)
            if video_id in seen:
                result.duplicates.append(link)
            else:
                seen.add(video_id)
                result.links.append(link)

    return result


def _read_video_id(url: str) -> tuple[str, str]:
    """Return (video ID, "") or ("", why this is not a usable video link)."""
    parts = urlsplit(url if "//" in url else f"https://{url}")
    host = (parts.hostname or "").lower()
    path = [segment for segment in parts.path.split("/") if segment]
    query = parse_qs(parts.query)

    if host.endswith("youtu.be"):
        candidate = path[0] if path else ""
    elif "v" in query:
        candidate = query["v"][0]
    elif len(path) >= 2 and path[0].lower() in _ID_IN_PATH:
        candidate = path[1]
    else:
        candidate = ""

    match = _VIDEO_ID.match(candidate)
    if match and match[1] not in _NOT_IDS:
        return match[1], ""

    page = path[0].lower() if path else ""
    if page == "playlist" or "list" in query:
        return "", "Playlist link. Paste links to the individual videos"
    if page == "clip":
        return "", "Clip link. Paste the link to the full video"
    if page.startswith("@") or page in {"channel", "c", "user"}:
        return "", "Channel page, not a video"
    if candidate:
        return "", "The video ID is incomplete or mistyped"
    return "", "No video in this link"
