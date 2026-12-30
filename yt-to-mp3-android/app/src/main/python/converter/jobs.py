"""The queue. One thread reads titles, another converts, and a failed track stops neither."""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import shutil
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from . import library, lrc, tagging
from .downloader import Cancelled, Downloader, NoConnection, Progress, TrackError
from .errors import UserError
from .links import ParsedLinks, parse_links
from .lyrics import Kind, Lyrics, LyricsFinder
from .names import Names, clean_names, file_stem
from .settings import SettingsStore
from .tools import Toolbox
from .track import Status, Track

log = logging.getLogger(__name__)

# How long Android may take to notice that the connection is gone.
_NOTICE_SECONDS = 5


class UnknownTrack(UserError):
    pass


class Queue:
    def __init__(
        self,
        downloader: Downloader,
        lyrics_finder: LyricsFinder,
        settings: SettingsStore,
        toolbox: Toolbox,
        folder: Path,
        online: bool,
        on_file_changed: Callable[[Path], None],
    ) -> None:
        self._downloader = downloader
        self._lyrics_finder = lyrics_finder
        self._settings = settings
        self._toolbox = toolbox
        self._folder = folder
        self._list_file = folder / "list.json"
        self._on_file_changed = on_file_changed
        self._changed = threading.Condition()  # guards the tracks, wakes the workers
        self._closing = False
        self._online = online
        self._version = 0
        self._run_id = secrets.token_hex(4)
        self._tracks = self._load()
        # What the progress bar and the notification count: everything since the queue last stood still.
        self._batch = {track.id for track in self._tracks if track.approved and not track.finished}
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
                folder = self._folder / track_id
                folder.mkdir()
                self._tracks.append(Track(track_id, link, folder))
            self._touch()
            return parsed

    def start(self) -> int:
        """Convert everything that is waiting. Returns how many tracks that is."""
        with self._changed:
            waiting = [t for t in self._tracks if t.status is Status.QUEUED and not t.approved]
            self._add_to_batch(waiting)
            for track in self._tracks:
                if track.status in (Status.QUEUED, Status.FAILED):
                    # A failed track isn't restarted here, but Retry will then convert it.
                    track.approved = True
            self._touch()
            return len(waiting)

    def retry(self, track_id: str | None = None) -> int:
        """Retry one failed track, or all of them, starting with a fresh look at YouTube."""
        with self._changed:
            failed = [t for t in self._tracks if t.status is Status.FAILED and track_id in (None, t.id)]
            self._add_to_batch([track for track in failed if track.approved])
            for track in failed:
                track.status = Status.QUEUED
                track.info = track.error = track.progress = None
            self._touch()
            return len(failed)

    def edit(self, track_id: str, title: str, artist: str) -> None:
        """Change the names. If the MP3 is already saved, update its tags and filename too."""
        title, artist = " ".join(title.split()), " ".join(artist.split())
        if not title:
            raise UserError("The title can’t be empty.")
        track = self.find(track_id)
        with self._changed:
            track.title, track.artist, track.edited = title, artist, True
            self._touch()

        with track.file_lock:
            before = track.file
            if before is None:
                return  # The new names are used when the file is saved.
            with _changing(before):
                tagging.update_names(before, self._tags(track))
                file = library.rename(before, self._stem(track))
            with self._changed:
                track.file = file
                self._touch()
        for path in {before, file}:
            self._on_file_changed(path)

    def lyrics(self, track_id: str) -> str:
        return _read_lyrics(self.find(track_id))

    def find_lyrics(self, track_id: str) -> dict[str, str]:
        """Look for lyrics again, for example after correcting the title. This only shows them to the user."""
        track = self.find(track_id)
        self._lyrics_finder.look_again()
        track.found_lyrics = found = self._look_for_lyrics(track, track.seconds or 0)
        return {"kind": found.kind, "text": found.text, "note": found.note}

    def save_lyrics(self, track_id: str, text: str) -> None:
        """Use these lyrics, or none if the text is empty. If the MP3 is already saved, change it too."""
        track = self.find(track_id)
        text = lrc.tidy(text)
        if not text:
            lyrics = Lyrics(Kind.NONE, note="You chose no lyrics for this song.")
        elif track.found_lyrics and track.found_lyrics.text == text:
            lyrics = track.found_lyrics
        else:
            lyrics = Lyrics(Kind.MANUAL, text, "You added these lyrics.")

        with track.file_lock:
            if track.file:
                with _changing(track.file):
                    tagging.update_lyrics(track.file, text)
            self._keep_lyrics(track, lyrics)
        if track.file:
            self._on_file_changed(track.file)

    def remove(self, track_id: str) -> None:
        """Take a track off the list. A finished MP3 stays in the music folder."""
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
        raise UnknownTrack("That song is no longer in the list.")

    def suggest_names_again(self) -> None:
        """Apply a changed "clean up titles" setting to tracks nobody has edited."""
        with self._changed:
            for track in self._tracks:
                if not track.edited and track.status in (Status.QUEUED, Status.DOWNLOADING, Status.FAILED):
                    self._suggest_names(track)
            self._touch()

    def set_online(self, online: bool) -> None:
        """While the phone is offline, tracks wait instead of failing."""
        if online:
            self._lyrics_finder.look_again()  # it wasn't the websites' fault
        with self._changed:
            self._online = online
            self._notify()

    def refresh(self) -> None:
        """Tell the page and the workers that a setting or tool changed."""
        with self._changed:
            self._notify()

    def close(self) -> None:
        with self._changed:
            self._closing = True
            self._notify()
        for worker in self._workers:
            worker.join(timeout=5)

    # --- What the page and the notification show --------------------------------------

    @property
    def version(self) -> str:
        """Changes whenever anything on the page needs updating, also after a restart."""
        return f"{self._run_id}-{self._version}"

    def wait_for_change(self, since: str, seconds: float) -> str:
        """Return the version as soon as it's no longer `since`, or once the time is up."""
        with self._changed:
            self._changed.wait_for(lambda: self.version != since, seconds)
            return self.version

    def describe(self) -> list[dict[str, Any]]:
        with self._changed:
            return [self._describe(track) for track in self._tracks]

    def describe_batch(self) -> dict[str, Any]:
        with self._changed:
            batch = [track for track in self._tracks if track.id in self._batch]
            current = next((track for track in batch if track.busy and track.progress), None)
            done = sum(_share_done(track) for track in batch)
            return {
                "running": any(not track.finished for track in batch),
                "online": self._online,
                "total": len(batch),
                "ready": sum(track.status is Status.READY for track in batch),
                "failed": sum(track.status is Status.FAILED for track in batch),
                "percent": round(100 * done / len(batch)) if batch else 0,
                "now": current.title if current else "",
            }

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
            "path": track.file and str(track.file),
            "has_cover": track.has_cover,
            "lyrics": track.lyrics_kind,
            "lyrics_note": track.lyrics_note,
        }

    # --- Workers --------------------------------------------------------------------

    def _work(self, claim: Callable[[], Track | None], work: Callable[[Track], None]) -> None:
        while True:
            with self._changed:
                while not (self._closing or (track := self._ready_for_work() and claim())):
                    self._changed.wait()
                if self._closing:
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

    def _ready_for_work(self) -> bool:
        return self._online and self._toolbox.ready

    def _claim_to_read(self) -> Track | None:
        def needs_reading(track: Track) -> bool:
            # A remembered track has its names, so it's only read again right before converting.
            return track.status is Status.QUEUED and not track.info and (track.approved or not track.title)

        waiting = [track for track in self._tracks if needs_reading(track)]
        if not waiting:
            return None
        track = next((track for track in waiting if track.approved), waiting[0])
        track.reading = True
        return track

    def _claim_to_convert(self) -> Track | None:
        for track in self._tracks:
            if track.status is Status.QUEUED and track.approved and track.info:
                track.status = Status.DOWNLOADING
                return track
        return None

    def _read(self, track: Track) -> None:
        info = self._downloader.read(track.link.url, track.folder)
        has_cover = bool(info.thumbnail and tagging.clean_thumbnail(info.thumbnail))
        with self._changed:
            track.info = info
            track.has_cover = has_cover
            track.seconds, track.album, track.year = info.seconds, info.album, info.year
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
                self._notify()

        def is_cancelled() -> bool:
            return track.removed or self._closing

        mp3 = self._downloader.fetch_mp3(track.link.url, info, track.folder, settings.kbps, on_progress, is_cancelled)
        cover = tagging.cover_art(track.picture, settings.square_covers) if track.has_cover else None
        seconds = tagging.seconds_long(mp3)
        found = None
        if settings.lyrics and track.lyrics_kind is None:
            found = self._look_for_lyrics(track, seconds)

        with track.file_lock:
            if is_cancelled():
                raise Cancelled
            if track.lyrics_kind is not None:
                found = None  # The user has chosen some in the meantime.
            tagging.write_tags(mp3, self._tags(track), cover, found.text if found else _read_lyrics(track))
            try:
                file = library.save(mp3, self._settings.output_dir, self._stem(track))
            except OSError as error:
                reason = error.strerror or str(error)
                raise TrackError(f"Couldn’t save to {self._settings.output_name}: {reason}.", str(error)) from error
            if found:
                self._keep_lyrics(track, found)
            with self._changed:
                track.file = file
                track.kbps = settings.kbps
                track.size = file.stat().st_size
                track.seconds = seconds
                track.note = "" if cover else "Saved without cover art, because YouTube’s thumbnail didn’t load."
                track.progress = None
                track.status = Status.READY
        self._on_file_changed(file)
        log.info("Saved %s", file)

    def _look_for_lyrics(self, track: Track, seconds: float) -> Lyrics:
        """Never raises an error, because a song without lyrics is still a song."""
        info = track.info

        def get_captions(automatic: bool) -> str:
            nonlocal info
            if not info or not info.is_recent:
                info = self._downloader.read(track.link.url, track.folder)
            return self._downloader.captions(track.link.url, info, track.folder, automatic)

        with self._changed:
            names = [Names(track.title, track.artist), *filter(None, [track.cleaned])]
        try:
            return self._lyrics_finder.find(names, seconds, get_captions, self._settings.current.auto_captions)
        except Exception as error:
            log.exception("Couldn't look for the lyrics of %s", track.link.url)
            return Lyrics(Kind.NONE, note=f"Something unexpected went wrong. {type(error).__name__}: {error}")

    def _keep_lyrics(self, track: Track, lyrics: Lyrics) -> None:
        try:
            track.lyrics_file.write_text(lyrics.text, encoding="utf-8")
        except OSError as error:
            log.warning("Couldn't keep a copy of the lyrics: %s", error)
        with self._changed:
            track.lyrics_kind, track.lyrics_note = lyrics.kind, lyrics.note
            self._touch()

    def _fail(self, track: Track, error: TrackError) -> None:
        with self._changed:
            if isinstance(error, NoConnection):
                self._changed.wait_for(lambda: not self._online or track.removed or self._closing, _NOTICE_SECONDS)
            if track.removed:
                return
            track.progress = None
            if not self._online:
                track.status = Status.QUEUED  # Not its fault. It's tried again once the phone is online.
                return
            track.status = Status.FAILED
            track.error = error
        log.warning("Failed: %s | %s | %s", track.link.url, error.message, error.detail)

    # --- Remembering the list ---------------------------------------------------------

    def _load(self) -> list[Track]:
        self._folder.mkdir(parents=True, exist_ok=True)
        tracks: list[Track] = []
        try:
            saved = json.loads(self._list_file.read_text(encoding="utf-8"))
            tracks = [Track.from_json(track, self._folder) for track in saved]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError) as error:
            log.warning("Starting with an empty list, because the saved one is damaged: %r", error)

        # Tidy up after conversions that were cut off.
        listed = {track.folder for track in tracks}
        for folder in self._folder.iterdir():
            if folder.is_dir() and folder not in listed:
                shutil.rmtree(folder, ignore_errors=True)
        for track in tracks:
            track.folder.mkdir(exist_ok=True)
            for leftover in track.folder.glob("audio.*"):
                leftover.unlink()
            track.has_cover = track.picture.is_file()
        return tracks

    def _save_list(self) -> None:
        unfinished = self._list_file.with_suffix(".new")
        try:
            unfinished.write_text(json.dumps([track.to_json() for track in self._tracks]), encoding="utf-8")
            unfinished.replace(self._list_file)
        except OSError as error:
            log.warning("Couldn't remember the list: %s", error)

    # --- Helpers --------------------------------------------------------------------

    def _add_to_batch(self, tracks: list[Track]) -> None:
        if all(track.finished for track in self._tracks if track.id in self._batch):
            self._batch.clear()
        self._batch.update(track.id for track in tracks)

    def _suggest_names(self, track: Track) -> None:
        names = track.cleaned if self._settings.current.clean_titles else track.original
        if names:
            track.title, track.artist = names.title, names.artist

    def _tags(self, track: Track) -> tagging.Tags:
        with self._changed:
            return tagging.Tags(track.title, track.artist, track.album, track.year)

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
        self._save_list()
        self._notify()

    def _notify(self) -> None:
        self._version += 1
        self._changed.notify_all()


def _read_lyrics(track: Track) -> str:
    """Never raises an error. If the phone died while the app wrote the file, its end can be damaged."""
    try:
        return track.lyrics_file.read_text(encoding="utf-8", errors="ignore")
    except FileNotFoundError:
        return ""
    except OSError as error:
        log.warning("Couldn't read the lyrics of %s: %s", track.link.url, error)
        return ""


@contextlib.contextmanager
def _changing(mp3: Path) -> Iterator[None]:
    """Explains to the user what went wrong while a finished file was changed."""
    if not mp3.exists():
        raise UserError(f"{mp3.name} is no longer in {mp3.parent.name}, so it wasn’t changed.")
    try:
        yield
    except (OSError, MutagenError) as error:
        raise UserError(f"Couldn’t change {mp3.name}: {error}") from error


def _share_done(track: Track) -> float:
    """How far a track is, from 0 to 1. Converting is about the last tenth."""
    if track.finished:
        return 1
    if track.status is Status.CONVERTING:
        return 0.9
    return 0.009 * (track.progress.percent or 0) if track.progress else 0
