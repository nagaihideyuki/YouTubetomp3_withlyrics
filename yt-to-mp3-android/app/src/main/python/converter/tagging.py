"""ID3 tags and cover art, written the way Android music players expect them."""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import APIC, ID3, SYLT, TALB, TDRC, TIT2, TPE1, TPE2, TYER, USLT, PictureType
from mutagen.mp3 import MP3

from .lrc import timed_lines

log = logging.getLogger(__name__)

_UTF8 = 3
_MILLISECONDS = 2  # what the times in SYLT count
_IS_LYRICS = 1  # and not, for example, the names of chords
_ANY_LANGUAGE = "XXX"


@dataclass(frozen=True)
class Tags:
    title: str
    artist: str
    album: str = ""  # empty means "not on an album", see _text_frames
    year: int | None = None


def write_tags(mp3: Path, tags: Tags, cover: bytes | None, lyrics: str) -> None:
    """Replace whatever tags ffmpeg copied over with exactly these."""
    id3 = ID3()
    _set_text(id3, tags)
    if tags.year:
        id3.add(TDRC(encoding=_UTF8, text=str(tags.year)))
    if cover:
        id3.add(APIC(encoding=0, mime="image/jpeg", type=PictureType.COVER_FRONT, desc="Cover", data=cover))
    _set_lyrics(id3, lyrics)
    _save(id3, mp3)


def update_names(mp3: Path, tags: Tags) -> None:
    """Change the title and artist of a finished file. The cover and the lyrics stay as they are."""
    id3 = ID3(mp3)
    _set_text(id3, tags)
    _save(id3, mp3)


def update_lyrics(mp3: Path, lyrics: str) -> None:
    """Change the lyrics of a finished file, or remove them if they are empty."""
    id3 = ID3(mp3)
    _set_lyrics(id3, lyrics)
    _save(id3, mp3)


def _set_text(id3: ID3, tags: Tags) -> None:
    id3.setall("TIT2", [TIT2(encoding=_UTF8, text=tags.title)])
    id3.setall("TPE1", [TPE1(encoding=_UTF8, text=tags.artist)] if tags.artist else [])
    # Android files a track with no album under its folder's name. Every track in the
    # folder then counts as one album, and many players show one cover for all of them.
    # So a track without an album becomes its own single. The album artist keeps two
    # songs with the same title apart.
    id3.setall("TALB", [TALB(encoding=_UTF8, text=tags.album or tags.title)])
    is_single = not tags.album and tags.artist
    id3.setall("TPE2", [TPE2(encoding=_UTF8, text=tags.artist)] if is_single else [])


def _set_lyrics(id3: ID3, lyrics: str) -> None:
    """Write them twice, because players differ in where they look.

    USLT is meant for plain words. But many players show LRC in it line by line, and some know nothing else.
    SYLT is meant for lyrics with times.
    """
    id3.delall("USLT")
    id3.delall("SYLT")
    if lyrics:
        id3.add(USLT(encoding=_UTF8, lang=_ANY_LANGUAGE, desc="", text=lyrics))
    if lines := timed_lines(lyrics):
        text = [(words, milliseconds) for milliseconds, words in lines]
        id3.add(SYLT(encoding=_UTF8, lang=_ANY_LANGUAGE, format=_MILLISECONDS, type=_IS_LYRICS, desc="", text=text))


def _save(id3: ID3, mp3: Path) -> None:
    # Version 2.4 is the first one that knows UTF-8. It renamed the year, but Android looks for the old name.
    id3.setall("TYER", [TYER(encoding=_UTF8, text=str(year)) for year in id3.getall("TDRC")])
    id3.save(mp3, v2_version=4, v1=0)


def seconds_long(mp3: Path) -> float:
    """Length of the audio. Raises an error if the file isn't a valid MP3."""
    return MP3(mp3).info.length


def clean_thumbnail(thumbnail: Path) -> Path | None:
    """Convert YouTube's thumbnail (usually WebP) to a JPEG without black bars, or None if that fails."""
    picture = thumbnail.with_name("picture.jpg")
    try:
        picture.write_bytes(_to_jpeg(thumbnail, *_remove_black_bars(thumbnail)))
        return picture
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("Couldn't convert the thumbnail %s: %s", thumbnail, getattr(error, "stderr", None) or error)
        return None


def cover_art(picture: Path, square: bool) -> bytes:
    """The JPEG to put into the MP3."""
    if square:
        try:
            return _to_jpeg(picture, "crop='min(iw,ih)':'min(iw,ih)'")
        except (OSError, subprocess.SubprocessError) as error:
            log.warning("Couldn't crop %s, so the cover isn't square: %s", picture, error)
    return picture.read_bytes()


def _remove_black_bars(thumbnail: Path) -> list[str]:
    """Return the ffmpeg filters for it. Many thumbnails have bars, because the older sizes are all 4:3."""
    # cropdetect ignores the first two frames, so show it the same picture a few times.
    detect = ["-vf", "loop=3:1,cropdetect=round=2", "-f", "null", "-"]
    report = _ffmpeg("-i", str(thumbnail), *detect, check=False).stderr.decode("utf-8", errors="replace")
    size = re.search(r"Video: .*?\b(\d{2,})x(\d{2,})\b", report)
    picture = re.search(r"\bcrop=(\d+):(\d+):(\d+):(\d+)", report)
    if not size or not picture:
        return []
    full_width, full_height = map(int, size.groups())
    width, height, left, top = map(int, picture.groups())
    if width < 0.3 * full_width or height < 0.5 * full_height:
        return []  # Too little left for a picture. More likely a dark image or text on black.

    # Bars come in pairs of the same size. Anything else is just a dark edge of the picture.
    # Cut 2 pixels more on each side, because the border between bar and picture is smudged.
    filters = []
    right, bottom = full_width - width - left, full_height - height - top
    if min(left, right) > 0.02 * full_width and abs(left - right) < 0.02 * full_width:
        filters.append(f"crop=w={width - 4}:x={left + 2}")
    if min(top, bottom) > 0.02 * full_height and abs(top - bottom) < 0.02 * full_height:
        filters.append(f"crop=h={height - 4}:y={top + 2}")
    return filters


def _to_jpeg(picture: Path, *filters: str) -> bytes:
    change = ["-vf", ",".join([*filters, "format=yuvj420p"]), "-frames:v", "1", "-q:v", "2"]
    return _ffmpeg("-v", "error", "-i", str(picture), *change, "-c:v", "mjpeg", "-f", "image2pipe", "-").stdout


def _ffmpeg(*args: str, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["ffmpeg", *args], capture_output=True, stdin=subprocess.DEVNULL, timeout=30, check=check)
