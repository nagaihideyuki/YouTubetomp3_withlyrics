"""The queue. One thread reads titles, another converts, and a failed track stops neither."""

from __future__ import annotations

import contextlib
import logging
import secrets
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from . import library, tagging
from .downloader import Cancelled, Downloader, Progress, TrackError, VideoInfo
from .errors import UserError
from .links import Link, ParsedLinks, parse_links
from .names import Names, clean_names, file_stem
from .settings import SettingsStore
from .tools import Toolbox

log = logging.getLogger(__name__)

_TEMP_PREFIX = "yt-to-mp3-"
_LEFTOVER_SECONDS = 3 * 24 * 3600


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
    folder: Path  # private temporary folder, deleted with the track
    status: Status = Status.QUEUED
    approved: bool = False  # the user pressed Convert while this track was listed
    reading: bool = False  # its title is being fetched right now
    removed: bool = False
    info: VideoInfo | None = None
    picture: Path | None = None  # the thumbnail, as a JPEG without black bars
    original: Names | None = None  # exactly as on YouTube
    cleaned: Names | None = None
    title: str = ""
    artist: str = ""
    edited: bool = False
    progress: Progress | None = None
    error: TrackError | None = None
    note: str = ""
    file: Path | None = None
    kbps: int | None = None
    size: int | None = None
    seconds: float | None = None
    # Held while the finished file is written or changed, so that an edit made during
    # conversion can't be lost. Always taken before the queue's lock, never after.
    file_lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def busy(self) -> bool:
        return self.reading or self.status in (Status.DOWNLOADING, Status.CONVERTING)


class UnknownTrack(LookupError):
    pass


def _remove_leftovers() -> None:
    """Delete temporary folders of earlier runs that were killed, for example by closing the terminal."""
    for folder in Path(tempfile.gettempdir()).glob(f"{_TEMP_PREFIX}*"):
        with contextlib.suppress(OSError):
            # Recent ones may belong to a copy of the app that is running on another port.
            if time.time() - folder.stat().st_mtime > _LEFTOVER_SECONDS:
                shutil.rmtree(folder)


class Queue:
    def __init__(self, downloader: Downloader, settings: SettingsStore, toolbox: Toolbox) -> None:
        self._downloader = downloader
        self._settings = settings
        self._toolbox = toolbox
        self._tracks: list[Track] = []
        self._changed = threading.Condition()  # guards the tracks, wakes the workers
        self._closing = False
        self._version = 0
        self._run_id = secrets.token_hex(4)
        _remove_leftovers()
        self._temp = Path(tempfile.mkdtemp(prefix=_TEMP_PREFIX))
        self._workers = [
            threading.Thread(target=self._work, args=(self._claim_to_read, self._read), daemon=True),
            threading.Thread(target=self._work, args=(self._claim_to_convert, self._convert), daemon=True),
        ]
        for worker in self._workers:
            worker.start()

    # --- What the user can do -----------------------------------------------------

    def add(self, text: str) -> ParsedLinks:
        with self._changed:
            parsed = parse_links(text, {track.link.video_id for track in self._tracks})
            for link in parsed.links:
                track_id = secrets.token_hex(6)
                folder = self._temp / track_id
                folder.mkdir()
                self._tracks.append(Track(track_id, link, folder))
            self._touch()
            return parsed

    def start(self) -> int:
        """Convert everything that is waiting. Returns how many tracks that is."""
        with self._changed:
            started = 0
            for track in self._tracks:
                if track.status is Status.QUEUED and not track.approved:
                    started += 1
                if track.status in (Status.QUEUED, Status.FAILED):
                    # A failed track isn't restarted here, but Retry will then convert it.
                    track.approved = True
            self._touch()
            return started

    def retry(self, track_id: str | None = None) -> int:
        """Retry one failed track, or all of them, starting with a fresh look at YouTube."""
        with self._changed:
            failed = [t for t in self._tracks if t.status is Status.FAILED and track_id in (None, t.id)]
            for track in failed:
                track.status = Status.QUEUED
                track.info = track.error = track.progress = None
            self._touch()
            return len(failed)

    def edit(self, track_id: str, title: str, artist: str) -> None:
        """Change the names. If the MP3 is already saved, update its tags and filename too."""
        title, artist = " ".join(title.split()), " ".join(artist.split())
        if not title:
            raise UserError("The title can't be empty.")
        track = self.find(track_id)
        with self._changed:
            track.title, track.artist, track.edited = title, artist, True
            self._touch()

        with track.file_lock:
            if track.file is None:
                return  # The new names are used when the file is saved.
            if not track.file.exists():
                raise UserError(f"{track.file.name} is no longer in {track.file.parent}, so it wasn't changed.")
            try:
                tagging.update_names(track.file, self._tags(track))
                file = library.rename(track.file, self._stem(track))
            except (OSError, MutagenError) as error:
                raise UserError(f"Couldn't change {track.file.name}: {error}") from error
            with self._changed:
                track.file = file
                self._touch()

    def remove(self, track_id: str) -> None:
        """Take a track off the list. A finished MP3 stays in the output folder."""
        with self._changed:
            self._drop([self.find(track_id)])

    def clear(self) -> None:
        with self._changed:
            self._drop(self._tracks)

    def find(self, track_id: str) -> Track:
        with self._changed:
            for track in self._tracks:
                if track.id == track_id:
                    return track
        raise UnknownTrack(track_id)

    def suggest_names_again(self) -> None:
        """Apply a changed "clean up titles" setting to tracks nobody has edited."""
        with self._changed:
            for track in self._tracks:
                if not track.edited and track.status in (Status.QUEUED, Status.DOWNLOADING, Status.FAILED):
                    self._suggest_names(track)
            self._touch()

    def refresh(self) -> None:
        """Tell the page and the workers that a setting or tool changed."""
        with self._changed:
            self._touch()

    def close(self) -> None:
        with self._changed:
            self._closing = True
            self._touch()
        for worker in self._workers:
            worker.join(timeout=5)
        shutil.rmtree(self._temp, ignore_errors=True)

    # --- What the page shows ------------------------------------------------------

    @property
    def version(self) -> str:
        """Changes whenever anything on the page needs updating, also after a restart."""
        return f"{self._run_id}-{self._version}"

    def describe(self) -> list[dict[str, Any]]:
        with self._changed:
            return [self._describe(track) for track in self._tracks]

    @staticmethod
    def _describe(track: Track) -> dict[str, Any]:
        def names(value: Names | None) -> dict[str, str] | None:
            return {"title": value.title, "artist": value.artist} if value else None

        progress = track.progress or Progress("")
        return {
            "id": track.id,
            "url": track.link.url,
            "status": track.status,
            "approved": track.approved,
            "has_names": bool(track.title),
            "title": track.title,
            "artist": track.artist,
            "original": names(track.original),
            "cleaned": names(track.cleaned),
            "percent": progress.percent,
            "speed": progress.speed,
            "eta": progress.eta,
            "error": track.error and track.error.message,
            "detail": track.error and track.error.detail,
            "note": track.note,
            "seconds": track.seconds,
            "kbps": track.kbps,
            "size": track.size,
            "file": track.file and track.file.name,
            "has_cover": track.picture is not None,
        }

    # --- Workers --------------------------------------------------------------------

    def _work(self, claim: Callable[[], Track | None], work: Callable[[Track], None]) -> None:
        while True:
            with self._changed:
                while (track := claim()) is None and not self._closing:
                    self._changed.wait()
                if track is None or self._closing:
                    return
                self._touch()
            try:
                work(track)
            except Cancelled:
                pass
            except TrackError as error:
                self._fail(track, error)
            except Exception as error:
                log.exception("Unexpected error with %s", track.link.url)
                self._fail(track, TrackError("Something unexpected went wrong.", f"{type(error).__name__}: {error}"))
            finally:
                with self._changed:
                    track.reading = False
                    if track.removed:
                        shutil.rmtree(track.folder, ignore_errors=True)
                    self._touch()

    def _claim_to_read(self) -> Track | None:
        waiting = [t for t in self._tracks if t.status is Status.QUEUED and t.info is None and not t.reading]
        if not waiting or not self._toolbox.ready:
            return None
        track = next((t for t in waiting if t.approved), waiting[0])
        track.reading = True
        return track

    def _claim_to_convert(self) -> Track | None:
        if not self._toolbox.ready:
            return None
        for track in self._tracks:
            if track.status is Status.QUEUED and track.approved and track.info:
                track.status = Status.DOWNLOADING
                return track
        return None

    def _read(self, track: Track) -> None:
        info = self._downloader.read(track.link.url, track.folder)
        picture = info.thumbnail and tagging.clean_thumbnail(info.thumbnail)
        with self._changed:
            track.info = info
            track.picture = picture
            track.seconds = info.seconds
            track.original = Names(info.title, info.channel)
            track.cleaned = clean_names(info.title, info.channel, info.track, info.artists)
            if not track.edited:
                self._suggest_names(track)

    def _convert(self, track: Track) -> None:
        settings = self._settings.current
        info = track.info
        assert info is not None

        def on_progress(progress: Progress) -> None:
            with self._changed:
                track.progress = progress
                track.status = Status(progress.stage)
                self._version += 1

        def is_cancelled() -> bool:
            return track.removed or self._closing

        mp3 = self._downloader.fetch_mp3(
            track.link.url, info, track.folder, settings.kbps, on_progress, is_cancelled
        )
        cover = tagging.cover_art(track.picture, settings.square_covers) if track.picture else None
        seconds = tagging.seconds_long(mp3)

        with track.file_lock:
            if is_cancelled():
                raise Cancelled
            tagging.write_tags(mp3, self._tags(track), cover)
            try:
                file = library.save(mp3, settings.output_dir, self._stem(track))
            except OSError as error:
                reason = error.strerror or str(error)
                raise TrackError(f"Couldn't save to {settings.output_dir}: {reason}", str(error)) from error
            with self._changed:
                track.file = file
                track.kbps = settings.kbps
                track.size = file.stat().st_size
                track.seconds = seconds
                track.note = "" if cover else "Saved without cover art, because YouTube's thumbnail didn't load."
                track.progress = None
                track.status = Status.READY
        log.info("Saved %s", file)

    def _fail(self, track: Track, error: TrackError) -> None:
        with self._changed:
            if track.removed:
                return
            track.status = Status.FAILED
            track.error = error
            track.progress = None
        log.warning("Failed: %s | %s | %s", track.link.url, error.message, error.detail)

    # --- Helpers --------------------------------------------------------------------

    def _suggest_names(self, track: Track) -> None:
        names = track.cleaned if self._settings.current.clean_titles else track.original
        if names:
            track.title, track.artist = names.title, names.artist

    def _tags(self, track: Track) -> tagging.Tags:
        with self._changed:
            info = track.info
            return tagging.Tags(track.title, track.artist, info.album if info else "", info.year if info else None)

    def _stem(self, track: Track) -> str:
        with self._changed:
            return file_stem(track.title, track.artist, fallback=track.link.video_id)

    def _drop(self, tracks: list[Track]) -> None:
        dropped = list(tracks)
        self._tracks = [track for track in self._tracks if track not in dropped]
        for track in dropped:
            track.removed = True
            if not track.busy:  # otherwise its worker tidies up when it stops
                shutil.rmtree(track.folder, ignore_errors=True)
        self._touch()

    def _touch(self) -> None:
        self._version += 1
        self._changed.notify_all()
