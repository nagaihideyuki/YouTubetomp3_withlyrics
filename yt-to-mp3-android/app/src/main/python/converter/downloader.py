"""Everything that touches yt-dlp: read a video's details, then turn it into an MP3."""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from .captions import own_captions, to_lrc
from .engine import Engine

log = logging.getLogger(__name__)

# YouTube's links expire after about 6 hours, so older details are read again.
_REUSE_SECONDS = 4 * 3600

# YouTube uses a few variants of its player at the same time. Each takes about 5 MB.
_KEEP_PLAYERS = 3


class TrackError(Exception):
    """A failure to show the user. `detail` keeps yt-dlp's own wording."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class NoConnection(TrackError):
    def __init__(self, detail: str) -> None:
        super().__init__("Couldn’t reach YouTube. Check your internet connection, then retry.", detail)


class Cancelled(Exception):
    """The track was removed from the queue while it was being worked on."""


@dataclass
class VideoInfo:
    title: str
    channel: str
    seconds: float | None = None
    track: str = ""
    artists: list[str] = field(default_factory=list)
    album: str = ""
    year: int | None = None
    thumbnail: Path | None = None
    captions: tuple[str, str] = ("", "")  # links to them, see own_captions
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    read_at: float = field(default_factory=time.time)

    @property
    def is_recent(self) -> bool:
        return time.time() - self.read_at < _REUSE_SECONDS


@dataclass(frozen=True)
class Progress:
    stage: str  # "downloading" or "converting"
    percent: float | None = None
    speed: float | None = None  # bytes per second
    eta: float | None = None  # seconds


class Downloader:
    def __init__(self, engine: Engine, js_engine: Path, cache: Path) -> None:
        self._engine = engine
        self._js_engine = js_engine
        self._cache = cache

    def read(self, url: str, folder: Path) -> VideoInfo:
        """Fetch the title, channel and thumbnail without downloading the audio."""
        with self._engine.use() as yt_dlp:
            try:
                with self._ydl(yt_dlp, url, folder, skip_download=True, writethumbnail=True) as ydl:
                    raw = ydl.sanitize_info(ydl.extract_info(url, download=True), remove_private_keys=True)
            except yt_dlp.utils.YoutubeDLError as error:
                raise explain(error) from error
        self._tidy_cache()
        _refuse_live_streams(raw)
        captions = own_captions(raw)
        for links in ("subtitles", "automatic_captions"):  # translated into 150 languages, so the lists are long
            raw.pop(links, None)

        return VideoInfo(
            title=raw.get("title") or raw["id"],
            channel=raw.get("channel") or raw.get("uploader") or "",
            seconds=raw.get("duration"),
            track=raw.get("track") or "",
            artists=raw.get("artists") or [],
            album=raw.get("album") or "",
            year=raw.get("release_year"),
            thumbnail=next(folder.glob("cover.*"), None),
            captions=captions,
            raw=raw,
        )

    def captions(self, url: str, info: VideoInfo, folder: Path, automatic: bool) -> str:
        """The captions in the language of the song, as LRC. Empty if there are none."""
        address = info.captions[automatic]
        if not address:
            return ""
        with self._engine.use() as yt_dlp:
            try:
                with self._ydl(yt_dlp, url, folder) as ydl:
                    return to_lrc(json.loads(ydl.urlopen(address).read()))
            except (yt_dlp.utils.YoutubeDLError, ValueError) as error:
                raise explain(error) from error

    def fetch_mp3(
        self,
        url: str,
        info: VideoInfo,
        folder: Path,
        kbps: int,
        on_progress: Callable[[Progress], None],
        is_cancelled: Callable[[], bool],
    ) -> Path:
        """Download the best audio stream and convert it. Returns the MP3 in `folder`."""
        with self._engine.use() as yt_dlp:
            self._download(yt_dlp, url, info, folder, kbps, on_progress, is_cancelled)
        mp3 = folder / "audio.mp3"
        if not mp3.is_file():
            raise TrackError("The conversion produced no MP3.", "yt-dlp finished without an error or a file.")
        return mp3

    def _download(
        self,
        yt_dlp: ModuleType,
        url: str,
        info: VideoInfo,
        folder: Path,
        kbps: int,
        on_progress: Callable[[Progress], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        def download_hook(event: dict[str, Any]) -> None:
            if is_cancelled():
                raise yt_dlp.utils.DownloadCancelled
            if event["status"] == "downloading":
                total = event.get("total_bytes") or event.get("total_bytes_estimate")
                percent = min(100.0, 100 * event.get("downloaded_bytes", 0) / total) if total else None
                on_progress(Progress("downloading", percent, event.get("speed"), event.get("eta")))
            elif event["status"] == "finished":
                on_progress(Progress("converting"))

        options = {
            "progress_hooks": [download_hook],
            "postprocessors": [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(kbps)},
            ],
        }

        def download(reuse_info: bool) -> None:
            for leftover in folder.glob("audio.*"):
                leftover.unlink()
            with self._ydl(yt_dlp, url, folder, **options) as ydl:
                if reuse_info:
                    ydl.process_ie_result(copy.deepcopy(info.raw), download=True)
                else:
                    ydl.extract_info(url, download=True)

        # Reusing the details from read() saves YouTube a second round of requests.
        # If that link no longer works, ask for a new one before giving up.
        for reuse_info in [True, False] if info.is_recent else [False]:
            try:
                download(reuse_info)
                break
            except yt_dlp.utils.DownloadCancelled:
                raise Cancelled from None
            except yt_dlp.utils.YoutubeDLError as error:
                if not reuse_info or "Postprocessing" in str(error):
                    raise explain(error) from error
                log.debug("The audio link for %s no longer works, asking for a new one: %s", url, explain(error).detail)

    def _cache_folder(self) -> Path:
        """One per yt-dlp version. A new version may read YouTube differently, so it starts afresh."""
        return self._cache / self._engine.version

    def _tidy_cache(self) -> None:
        """Forget old versions and YouTube's old player scripts. See _keep_prepared_players in engine.py."""
        current = self._cache_folder()
        for folder in self._cache.glob("*"):
            if folder != current:
                shutil.rmtree(folder, ignore_errors=True)
        players = sorted(current.glob("*/player*"), key=lambda file: file.stat().st_mtime, reverse=True)
        for old in players[_KEEP_PLAYERS:]:
            old.unlink(missing_ok=True)

    def _ydl(self, yt_dlp: ModuleType, url: str, folder: Path, **extra: Any) -> Any:
        return yt_dlp.YoutubeDL(
            {
                "format": "bestaudio/best",
                # Always %(ext)s, never a fixed ".mp3". yt-dlp fills in the real extension
                # before and after converting, which is what rules out "song.mp3.mp3".
                "outtmpl": {"default": "audio.%(ext)s", "thumbnail": "cover.%(ext)s"},
                "paths": {"home": str(folder)},
                "noplaylist": True,
                "js_runtimes": {"quickjs": {"path": str(self._js_engine)}},
                "cachedir": str(self._cache_folder()),
                "retries": 5,
                "fragment_retries": 5,
                "socket_timeout": 20,
                "updatetime": False,
                "color": "never",
                "logger": _YtdlpLog(url),
                **extra,
            }
        )


class _YtdlpLog:
    """Sends yt-dlp's messages to the app's log file."""

    def __init__(self, url: str) -> None:
        self._url = url

    def debug(self, message: str) -> None:
        # yt-dlp also reports ordinary progress here, one line per update.
        if not message.startswith("[download] ") or "%" not in message:
            log.debug("%s", message)

    def info(self, message: str) -> None:
        log.debug("%s", message)

    def warning(self, message: str) -> None:
        log.debug("yt-dlp warning for %s: %s", self._url, message)

    def error(self, message: str) -> None:
        log.debug("yt-dlp error for %s: %s", self._url, message)


def _refuse_live_streams(raw: dict[str, Any]) -> None:
    status = raw.get("live_status")
    if status == "is_live":
        raise TrackError("This live stream is still running, so it has no end to convert up to.")
    if status == "post_live":
        raise TrackError("This live stream has only just ended. Try again once YouTube has processed it.")


# --- Turning yt-dlp errors into plain sentences -----------------------------------

# First match wins, so specific causes come before general ones.
_EXPLANATIONS = [
    (r"Private video|video is private", "This video is private."),
    (r"members-only|join this channel", "This video is for paying channel members only."),
    (
        r"confirm your age|age-restricted",
        "Age-restricted. YouTube asks for a signed-in account, which this app doesn’t use.",
    ),
    (r"not a bot|captcha", "YouTube suspects a bot on this connection. Wait an hour or two, or try another network."),
    (r"rate-limited|HTTP Error 429", "YouTube is limiting this connection. Wait about an hour, then retry."),
    (r"available in your country|geo.?restrict", "This video isn’t available in your country."),
    (r"Premieres in|will begin in|Premiere will begin", "This video hasn’t been released yet."),
    (r"Music Premium members", "This song is for YouTube Music Premium members only."),
    (r"DRM", "This video is copy-protected (DRM)."),
    (
        r"removed by|been removed|been terminated|no longer available|Video unavailable"
        r"|(?:video|content) (?:is unavailable|is not available|isn['’]t available)",
        "This video was removed or is unavailable.",
    ),
    (
        r"HTTP Error 403",
        "YouTube refused the download (error 403). Update yt-dlp in Settings, then retry.",
    ),
    (
        r"Requested format is not available|No video formats found|Unable to extract",
        "yt-dlp couldn’t read this video. Update yt-dlp in Settings, then retry.",
    ),
    (r"No space left on device|not enough space", "The phone’s storage is full."),
    (r"Postprocessing|audio conversion failed", "ffmpeg couldn’t convert this audio."),
]
# Android words some of these differently from other systems.
_CONNECTION_PROBLEMS = (
    r"getaddrinfo|name resolution|not known|Failed to resolve|No address associated|nor servname"
    r"|unreachable|No route to host|timed out|caused connection abort|Connection (?:refused|reset|aborted)"
    r"|closed connection|proxy|SSL|bytes read|content too short"
)


def explain(error: BaseException) -> TrackError:
    raw = str(error)
    detail = re.sub(r"^(?:ERROR:\s*)+", "", raw)
    detail = re.sub(r"^\[[\w:]+\]\s+(?:[0-9A-Za-z_-]{11}:\s+)?", "", detail)
    detail = re.sub(r"[;.]?\s*please report this issue on.*", "", detail, flags=re.I | re.S).strip()
    for pattern, message in _EXPLANATIONS:
        if re.search(pattern, raw, re.I):
            return TrackError(message, detail)
    if re.search(_CONNECTION_PROBLEMS, raw, re.I):
        return NoConnection(detail)
    return TrackError(detail or "Something went wrong.", detail)
