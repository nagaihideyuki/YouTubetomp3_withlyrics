"""Everything that touches yt-dlp: read a video's details, then turn it into an MP3."""

from __future__ import annotations

import copy
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadCancelled, YoutubeDLError

from .tools import Toolbox

log = logging.getLogger(__name__)

# YouTube's audio links expire after about 6 hours, so older details are read again.
_REUSE_SECONDS = 4 * 3600


class TrackError(Exception):
    """A failure to show the user. `detail` keeps yt-dlp's own wording."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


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
    raw: dict[str, Any] = field(default_factory=dict, repr=False)
    read_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class Progress:
    stage: str  # "downloading" or "converting"
    percent: float | None = None
    speed: float | None = None  # bytes per second
    eta: float | None = None  # seconds


class Downloader:
    def __init__(self, toolbox: Toolbox) -> None:
        self._toolbox = toolbox

    def read(self, url: str, folder: Path) -> VideoInfo:
        """Fetch the title, channel and thumbnail without downloading the audio."""
        try:
            with self._ydl(url, folder, skip_download=True, writethumbnail=True) as ydl:
                raw = ydl.sanitize_info(ydl.extract_info(url, download=True), remove_private_keys=True)
        except YoutubeDLError as error:
            raise explain(error) from error
        _refuse_live_streams(raw)

        return VideoInfo(
            title=raw.get("title") or raw["id"],
            channel=raw.get("channel") or raw.get("uploader") or "",
            seconds=raw.get("duration"),
            track=raw.get("track") or "",
            artists=raw.get("artists") or [],
            album=raw.get("album") or "",
            year=raw.get("release_year"),
            thumbnail=next(folder.glob("cover.*"), None),
            raw=raw,
        )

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

        def download_hook(event: dict[str, Any]) -> None:
            if is_cancelled():
                raise DownloadCancelled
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
            with self._ydl(url, folder, **options) as ydl:
                if reuse_info:
                    ydl.process_ie_result(copy.deepcopy(info.raw), download=True)
                else:
                    ydl.extract_info(url, download=True)

        # Reusing the details from read() saves YouTube a second round of requests.
        # If that link no longer works, ask for a new one before giving up.
        is_recent = time.time() - info.read_at < _REUSE_SECONDS
        for reuse_info in [True, False] if is_recent else [False]:
            try:
                download(reuse_info)
                break
            except DownloadCancelled:
                raise Cancelled from None
            except YoutubeDLError as error:
                if not reuse_info or "Postprocessing" in str(error):
                    raise explain(error) from error
                log.debug("The audio link for %s no longer works, asking for a new one: %s", url, explain(error).detail)

        mp3 = folder / "audio.mp3"
        if not mp3.is_file():
            raise TrackError("The conversion produced no MP3.", "yt-dlp finished without an error or a file.")
        return mp3

    def _ydl(self, url: str, folder: Path, **extra: Any) -> YoutubeDL:
        return YoutubeDL(
            {
                "format": "bestaudio/best",
                # Always %(ext)s, never a fixed ".mp3". yt-dlp fills in the real extension
                # before and after converting, which is what rules out "song.mp3.mp3".
                "outtmpl": {"default": "audio.%(ext)s", "thumbnail": "cover.%(ext)s"},
                "paths": {"home": str(folder)},
                "noplaylist": True,
                "js_runtimes": copy.deepcopy(self._toolbox.js_runtimes),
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
    """Sends yt-dlp's messages to the app's log file instead of the terminal."""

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
    (r"confirm your age|age-restricted", "Age-restricted. YouTube asks for a signed-in account, which this app doesn't use."),
    (r"not a bot|captcha", "YouTube suspects a bot on this connection. Wait an hour or two, or try another network."),
    (r"rate-limited|HTTP Error 429", "YouTube is limiting this connection. Wait about an hour, then press Retry Failed."),
    (r"available in your country|geo.?restrict", "This video isn't available in your country."),
    (r"Premieres in|will begin in|Premiere will begin", "This video hasn't been released yet."),
    (r"Music Premium members", "This song is for YouTube Music Premium members only."),
    (r"DRM", "This video is copy-protected (DRM)."),
    (
        r"removed by|been removed|been terminated|no longer available|Video unavailable"
        r"|(?:video|content) (?:is unavailable|is not available|isn['’]t available)",
        "This video was removed or is unavailable.",
    ),
    (
        r"HTTP Error 403",
        "YouTube refused the download (error 403). Restart the app to update yt-dlp, which usually fixes this.",
    ),
    (
        r"Requested format is not available|No video formats found|Unable to extract",
        "yt-dlp couldn't read this video. Restart the app to update yt-dlp, which usually fixes this.",
    ),
    (r"No space left on device|not enough space", "The disk is full."),
    (r"Postprocessing|audio conversion failed", "ffmpeg couldn't convert this audio."),
    (
        r"getaddrinfo|name resolution|Name or service not known|Failed to resolve|nodename nor servname"
        r"|unreachable|timed out|Connection (?:refused|reset|aborted)|proxy|SSL|bytes read|content too short",
        "Couldn't reach YouTube. Check your internet connection, then press Retry Failed.",
    ),
]


def explain(error: BaseException) -> TrackError:
    raw = str(error)
    detail = re.sub(r"^(?:ERROR:\s*)+", "", raw)
    detail = re.sub(r"^\[[\w:]+\]\s+(?:[0-9A-Za-z_-]{11}:\s+)?", "", detail)
    detail = re.sub(r"[;.]?\s*please report this issue on.*", "", detail, flags=re.I | re.S).strip()
    for pattern, message in _EXPLANATIONS:
        if re.search(pattern, raw, re.I):
            return TrackError(message, detail)
    return TrackError(detail or "Something went wrong.", detail)
