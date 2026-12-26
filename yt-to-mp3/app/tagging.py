"""ID3 tags and cover art, written the way Android music players expect them."""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TDRC, TIT2, TPE1, TPE2, PictureType
from mutagen.mp3 import MP3

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Tags:
    title: str
    artist: str
    album: str = ""  # empty means "not on an album", see _text_frames
    year: int | None = None


def write_tags(mp3: Path, tags: Tags, cover: bytes | None) -> None:
    """Replace whatever tags ffmpeg copied over with exactly these."""
    id3 = ID3()
    _set_text(id3, tags)
    if tags.year:
        id3.add(TDRC(encoding=3, text=str(tags.year)))
    if cover:
        id3.add(APIC(encoding=0, mime="image/jpeg", type=PictureType.COVER_FRONT, desc="Cover", data=cover))
    _save(id3, mp3)


def update_names(mp3: Path, tags: Tags) -> None:
    """Change the title and artist of a finished file. The cover stays as it is."""
    id3 = ID3(mp3)
    _set_text(id3, tags)
    _save(id3, mp3)


def _set_text(id3: ID3, tags: Tags) -> None:
    id3.setall("TIT2", [TIT2(encoding=3, text=tags.title)])
    id3.setall("TPE1", [TPE1(encoding=3, text=tags.artist)] if tags.artist else [])
    # Android files a track with no album under its folder's name. Every track in the
    # folder then counts as one album, and many players show one cover for all of them.
    # So a track without an album becomes its own single. The album artist keeps two
    # songs with the same title apart.
    id3.setall("TALB", [TALB(encoding=3, text=tags.album or tags.title)])
    is_single = not tags.album and tags.artist
    id3.setall("TPE2", [TPE2(encoding=3, text=tags.artist)] if is_single else [])


def _save(id3: ID3, mp3: Path) -> None:
    # ID3v2.3 is read by practically everything, including older players and Windows.
    id3.update_to_v23()
    id3.save(mp3, v2_version=3, v1=0)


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
