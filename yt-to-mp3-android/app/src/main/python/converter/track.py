"""One song in the list, and how it is remembered when Android closes the app."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from .downloader import Progress, TrackError, VideoInfo
from .links import Link
from .lyrics import Kind, Lyrics
from .names import Names


class Status(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    CONVERTING = "converting"
    READY = "ready"
    FAILED = "failed"


@dataclass(eq=False)
class Track:
    id: str
    link: Link
    folder: Path  # holds its picture and lyrics, and the audio while it is being converted
    status: Status = Status.QUEUED
    approved: bool = False  # the user pressed Convert while this track was listed
    reading: bool = False  # its title is being fetched right now
    removed: bool = False
    info: VideoInfo | None = None  # expires after a few hours, so it isn't remembered
    has_cover: bool = False
    original: Names | None = None  # exactly as on YouTube
    cleaned: Names | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    year: int | None = None
    edited: bool = False
    progress: Progress | None = None
    error: TrackError | None = None
    note: str = ""
    file: Path | None = None
    kbps: int | None = None
    size: int | None = None
    seconds: float | None = None
    lyrics_kind: Kind | None = None  # None until the app has looked for lyrics, or the user has chosen some
    lyrics_note: str = ""
    found_lyrics: Lyrics | None = None  # what the user's last search found, whether they use it or not
    # Held while the finished file is written or changed, so that an edit made during
    # conversion can't be lost. Always taken before the queue's lock, never after.
    file_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def picture(self) -> Path:
        """The thumbnail, as a JPEG without black bars."""
        return self.folder / "picture.jpg"

    @property
    def lyrics_file(self) -> Path:
        """A copy of the lyrics in the MP3, or those the user has chosen for it."""
        return self.folder / "lyrics.lrc"

    @property
    def finished(self) -> bool:
        return self.status in (Status.READY, Status.FAILED)

    @property
    def busy(self) -> bool:
        return self.reading or self.status in (Status.DOWNLOADING, Status.CONVERTING)

    def to_json(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in _REMEMBERED} | {
            "video_id": self.link.video_id,
            "status": self.status if self.finished else Status.QUEUED,
            "original": self.original and [self.original.title, self.original.artist],
            "cleaned": self.cleaned and [self.cleaned.title, self.cleaned.artist],
            "error": self.error and [self.error.message, self.error.detail],
            "file": self.file and str(self.file),
            "lyrics": self.lyrics_kind,
            "lyrics_note": self.lyrics_note,
        }

    @classmethod
    def from_json(cls, saved: dict[str, Any], tracks_folder: Path) -> Track:
        return cls(
            link=Link(saved["video_id"], line=0),
            folder=tracks_folder / saved["id"],
            status=Status(saved["status"]),
            original=Names(*saved["original"]) if saved["original"] else None,
            cleaned=Names(*saved["cleaned"]) if saved["cleaned"] else None,
            error=TrackError(*saved["error"]) if saved["error"] else None,
            file=Path(saved["file"]) if saved["file"] else None,
            # Lists saved by version 1.1 and older don't have these two.
            lyrics_kind=Kind(saved["lyrics"]) if saved.get("lyrics") else None,
            lyrics_note=saved.get("lyrics_note", ""),
            **{name: saved[name] for name in _REMEMBERED},
        )


_REMEMBERED = (
    "id",
    "approved",
    "has_cover",
    "title",
    "artist",
    "album",
    "year",
    "edited",
    "note",
    "kbps",
    "size",
    "seconds",
)
