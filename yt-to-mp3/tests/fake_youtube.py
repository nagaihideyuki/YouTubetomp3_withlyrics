"""A stand-in for YouTube, so the real pipeline can be tested offline.

Only one step is faked: yt-dlp's "ask YouTube about this video". It returns the videos
below, whose audio and thumbnails come from a small web server on this computer. Choosing
the format, downloading, converting, tagging and saving all run the real code.
"""

from __future__ import annotations

import subprocess
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from yt_dlp.extractor.common import InfoExtractor
from yt_dlp.utils import ExtractorError

from app.downloader import Downloader


@dataclass
class Video:
    title: str
    channel: str
    error: str = ""  # YouTube's reason for refusing
    audio: str = "webm"  # "webm" (Opus), "m4a" (AAC) or "broken"
    thumbnail: str = "webp"  # "webp", "jpg" or "" for none
    first_link_expires: bool = False  # the first audio link fails, the next one works
    always_forbidden: bool = False
    more: dict[str, Any] = field(default_factory=dict)


VIDEOS = {
    "song0000001": Video("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Rick Astley"),
    "song0000002": Video("YOASOBI「夜に駆ける」 Official Music Video", "Ayase / YOASOBI", audio="m4a", thumbnail="jpg"),
    "song0000003": Video(
        "Here Comes The Sun - Remastered 2009",
        "The Beatles - Topic",
        more={
            "track": "Here Comes The Sun - Remastered 2009",
            "artists": ["The Beatles"],
            "album": "Abbey Road (Remastered)",
            "release_year": 1969,
        },
    ),
    # Same cleaned-up name as the first one, but a different video.
    "song0000004": Video("Rick Astley - Never Gonna Give You Up (Lyrics)", "Rick Astley"),
    "song0000005": Video('AC/DC: "Back?" In <Black> | T.N.T...', "AC/DC"),
    "song0000006": Video("...Baby One More Time.mp3", "Britney Spears"),
    "private0001": Video("", "", error="Private video. Sign in if you've been granted access to this video"),
    "removed0001": Video("", "", error="Video unavailable. This video has been removed by the uploader"),
    "agelimit001": Video("", "", error="Sign in to confirm your age. This video may be inappropriate for some users."),
    "livestream1": Video("Lofi radio 24/7", "Lofi", more={"live_status": "is_live"}),
    "expired0001": Video("Expired - Link", "Expired", first_link_expires=True),
    "forbidden01": Video("Forbidden - Link", "Forbidden", always_forbidden=True),
    "broken00001": Video("Broken - Audio", "Broken", audio="broken"),
    "nothumb0001": Video("No Thumb - Song", "No Thumb", thumbnail=""),
}


def watch(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


class FakeYouTube:
    def __init__(self, media: Path, videos: dict[str, Video] = VIDEOS, seconds: int = 3) -> None:
        self.videos = videos
        self.lookups: Counter[str] = Counter()  # how often yt-dlp asked about each video
        self.bytes_per_second: float | None = None
        self.seconds = seconds
        self._files = _make_media(media, seconds)
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def install(self, downloader: Downloader) -> None:
        """Make this downloader's yt-dlp ask the fake instead of YouTube."""
        create_real = downloader._ydl

        def create(*args: Any, **options: Any) -> Any:
            ydl = create_real(*args, **options)
            ydl.add_info_extractor(self._extractor())
            return ydl

        downloader._ydl = create  # type: ignore[method-assign]

    def _extractor(self) -> InfoExtractor:
        fake = self

        class YoutubeIE(InfoExtractor):  # same name as the real one, so it takes its place
            IE_NAME = "youtube"
            _VALID_URL = r"https://www\.youtube\.com/watch\?v=(?P<id>[0-9A-Za-z_-]{11})$"

            def _real_extract(self, url: str) -> dict[str, Any]:
                video_id = self._match_id(url)
                fake.lookups[video_id] += 1
                return fake._describe(video_id)

        return YoutubeIE()

    def _describe(self, video_id: str) -> dict[str, Any]:
        video = self.videos.get(video_id)
        if video is None:
            raise ExtractorError("Video unavailable", expected=True, video_id=video_id)
        if video.error:
            raise ExtractorError(video.error, expected=True, video_id=video_id)

        forbidden = video.always_forbidden or (video.first_link_expires and self.lookups[video_id] == 1)
        state = "forbidden" if forbidden else "ok"
        best = {"webm": ("webm", "opus"), "m4a": ("m4a", "mp4a.40.2"), "broken": ("webm", "opus")}[video.audio]
        info = {
            "id": video_id,
            "title": video.title,
            "channel": video.channel,
            "uploader": video.channel,
            "duration": self.seconds,
            "live_status": "not_live",
            "webpage_url": watch(video_id),
            "formats": [
                self._format("low", f"{self.url}/{state}/low.webm", "webm", "opus", 48),
                self._format("best", f"{self.url}/{state}/{video.audio}", *best, 160),
                # Higher overall bitrate, but video. Audio-only must still win.
                self._format("video", f"{self.url}/{state}/m4a", "mp4", "mp4a.40.2", 96, vcodec="avc1", height=360),
            ],
            # Worst to best, as yt-dlp sorts them. Like on YouTube, the best one may not exist.
            "thumbnails": [
                *([{"url": f"{self.url}/ok/cover.{video.thumbnail}", "preference": -1}] if video.thumbnail else []),
                {"url": f"{self.url}/missing/maxresdefault.webp", "preference": 0},
            ],
        }
        return {**info, **video.more}

    @staticmethod
    def _format(name: str, url: str, ext: str, acodec: str, abr: int, **more: Any) -> dict[str, Any]:
        return {"format_id": name, "url": url, "ext": ext, "acodec": acodec, "abr": abr, "vcodec": "none", **more}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                state, _, name = self.path.strip("/").partition("/")
                if state == "forbidden":
                    self.send_error(403)
                elif state == "missing" or name not in fake._files:
                    self.send_error(404)
                else:
                    self._send(fake._files[name].read_bytes(), throttle=not name.startswith("cover"))

            def _send(self, body: bytes, throttle: bool) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                chunk = 2048
                try:
                    for start in range(0, len(body), chunk):
                        self.wfile.write(body[start : start + chunk])
                        if throttle and fake.bytes_per_second:
                            time.sleep(chunk / fake.bytes_per_second)
                except OSError:
                    pass  # the download was cancelled

            def log_message(self, *args: Any) -> None:
                pass

        return Handler


def _make_media(folder: Path, seconds: int) -> dict[str, Path]:
    """Create short sound files and 16:9 thumbnails with a red square in the middle."""

    def ffmpeg(*args: str) -> None:
        subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)

    tone = ("-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-ac", "2")
    # Real downloads carry their own tags. The app must replace these, not keep them.
    junk = ("-metadata", "title=WRONG", "-metadata", "artist=WRONG", "-metadata", "comment=WRONG")
    ffmpeg(*tone, *junk, "-c:a", "libopus", "-b:a", "160k", str(folder / "best.webm"))
    ffmpeg(*tone, *junk, "-c:a", "libopus", "-b:a", "32k", str(folder / "low.webm"))
    ffmpeg(*tone, *junk, "-c:a", "aac", "-b:a", "160k", str(folder / "best.m4a"))
    (folder / "broken").write_bytes(b"this is not audio" * 500)
    picture = ("-f", "lavfi", "-i", "color=blue:s=1280x720,drawbox=x=280:y=0:w=720:h=720:color=red:t=fill")
    for ext in ("webp", "jpg"):
        ffmpeg(*picture, "-frames:v", "1", str(folder / f"cover.{ext}"))
    return {
        "webm": folder / "best.webm",
        "m4a": folder / "best.m4a",
        "low.webm": folder / "low.webm",
        "broken": folder / "broken",
        "cover.webp": folder / "cover.webp",
        "cover.jpg": folder / "cover.jpg",
    }
