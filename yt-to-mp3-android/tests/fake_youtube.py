"""A stand-in for YouTube, so the real pipeline can be tested offline.

Only one step is faked: yt-dlp's "ask YouTube about this video". A small web server on this
computer answers that question and serves the audio, thumbnails and captions. Choosing the
format, downloading, converting, tagging and saving all run the real code. The same server
also stands in for LRCLIB and the other websites with lyrics. The debug build of the app can
use it too, see converter_debug.py.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import subprocess
import threading
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any


@dataclass
class Video:
    title: str
    channel: str
    error: str = ""  # YouTube's reason for refusing
    audio: str = "webm"  # "webm" (Opus), "m4a" (AAC) or "broken"
    thumbnail: str = "cover.webp"  # "cover.webp", "cover.jpg" or "" for none
    first_link_expires: bool = False  # the first audio link fails, the next one works
    always_forbidden: bool = False
    language: str = ""  # what YouTube hears. Then there are automatic captions too
    captions: tuple[str, ...] = ()  # the languages of those written by people
    more: dict[str, Any] = field(default_factory=dict)


VIDEOS = {
    "song0000001": Video("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Rick Astley"),
    "song0000002": Video(
        "YOASOBI「夜に駆ける」 Official Music Video", "Ayase / YOASOBI", audio="m4a", thumbnail="cover.jpg"
    ),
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
    "song0000005": Video('AC/DC: "Back?" In <Black> | T.N.T...', "AC/DC", language="en", captions=("de", "en")),
    "song0000006": Video("...Baby One More Time.mp3", "Britney Spears", language="en", captions=("de",)),
    "private0001": Video("", "", error="Private video. Sign in if you've been granted access to this video"),
    "removed0001": Video("", "", error="Video unavailable. This video has been removed by the uploader"),
    "agelimit001": Video("", "", error="Sign in to confirm your age. This video may be inappropriate for some users."),
    "livestream1": Video("Lofi radio 24/7", "Lofi", more={"live_status": "is_live"}),
    "expired0001": Video("Expired - Link", "Expired", first_link_expires=True),
    "forbidden01": Video("Forbidden - Link", "Forbidden", always_forbidden=True),
    "broken00001": Video("Broken - Audio", "Broken", audio="broken"),
    "nothumb0001": Video("No Thumb - Song", "No Thumb", thumbnail=""),
}


def lyrics(
    title: str, artist: str, synced: str = "", plain: str = "", seconds: float = 3, instrumental: bool = False
) -> dict[str, Any]:
    """One version of a song, as LRCLIB describes it."""
    return {
        "trackName": title,
        "artistName": artist,
        "albumName": "",
        "duration": float(seconds),
        "instrumental": instrumental,
        "plainLyrics": plain or None,
        "syncedLyrics": synced or None,
    }


LYRICS = [
    lyrics("Never Gonna Give You Up", "Rick Astley", "[00:00.50]The first line\n[00:01.25]The second line"),
    lyrics("夜に駆ける", "YOASOBI", "[00:00.50]一行目の歌詞\n[00:01.25]二行目の歌詞"),
    lyrics("Here Comes The Sun - Remastered 2009", "The Beatles", plain="Only the words\nwithout times"),
]


def watch(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


class FakeYouTube:
    def __init__(self, media: Path, videos: dict[str, Video] = VIDEOS, seconds: int = 3, port: int = 0) -> None:
        self.videos = videos
        self.lookups: Counter[str] = Counter()  # how often yt-dlp asked about each video
        self.bytes_per_second: float | None = None
        self.reachable = True  # False breaks off running downloads and answers nothing
        self._break_off = threading.Event()
        self.lyrics = list(LYRICS)
        self.lyrics_requests: list[tuple[float, str, dict[str, str], str]] = []  # when, what, about what, by whom
        self.lyrics_refusal: tuple[int, dict[str, str]] | None = None  # LRCLIB answers this instead: status, headers
        self.captions_refused = False
        # Which songs the others have.
        self.websites: dict[str, list[dict[str, Any]]] = {"netease": [], "kugou": [], "ovh": []}
        self.website_requests: list[tuple[float, str, str, str]] = []  # when, which one, what, by whom
        self.website_trouble: dict[str, str] = {}  # "refuses", "too much", "hangs", "drips" or "nonsense"
        self.seconds = seconds
        self._files = _make_media(media, seconds)
        self._server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def break_once(self) -> None:
        """Break off the running download. The next request works again."""
        self._break_off.set()

    def _describe(self, video_id: str, url: str) -> dict[str, Any]:
        """The answer about one video. `url` is this server, as seen by whoever asks."""
        self.lookups[video_id] += 1
        video = self.videos.get(video_id, Video("", "", error="Video unavailable"))
        if video.error:
            return {"error": video.error}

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
                self._format("low", f"{url}/{state}/low.webm", "webm", "opus", 48),
                self._format("best", f"{url}/{state}/{video.audio}", *best, 160),
                # Higher overall bitrate, but video. Audio-only must still win.
                self._format("video", f"{url}/{state}/m4a", "mp4", "mp4a.40.2", 96, vcodec="avc1", height=360),
            ],
            # Worst to best, as yt-dlp sorts them. Like on YouTube, the best one may not exist.
            "thumbnails": [
                *([{"url": f"{url}/ok/{video.thumbnail}", "preference": -1}] if video.thumbnail else []),
                {"url": f"{url}/missing/maxresdefault.webp", "preference": 0},
            ],
            "language": video.language or None,
            "subtitles": {language: self._captions(f"{url}/captions/written", language) for language in video.captions},
        }
        if video.language:
            # YouTube also offers to translate them. Only the original is of use.
            languages = {f"{video.language}-orig": video.language, video.language: video.language, "fr": "fr"}
            info["automatic_captions"] = {
                name: self._captions(f"{url}/captions/automatic", language) for name, language in languages.items()
            }
        return {"info": info | video.more}

    @staticmethod
    def _captions(address: str, language: str) -> list[dict[str, str]]:
        return [{"ext": ext, "url": f"{address}-{language}.{ext}"} for ext in ("vtt", "json3")]

    def _answer_about_lyrics(self, what: str, query: dict[str, str]) -> Any:
        """What LRCLIB would answer, or None for "not found"."""

        def plain(text: str) -> str:
            return " ".join(re.findall(r"\w+", text.casefold()))

        def is_wanted(version: dict[str, Any], word: str, *fields: str) -> bool:
            words = plain(query.get(word, "")).split()
            return all(w in plain(" ".join(version[field] for field in fields)).split() for w in words)

        if what == "get":
            title, artist = plain(query["track_name"]), plain(query["artist_name"])
            for version in self.lyrics:
                is_it = (plain(version["trackName"]), plain(version["artistName"])) == (title, artist)
                if is_it and abs(version["duration"] - float(query["duration"])) <= 2:
                    return version
            return None
        return [
            version
            for version in self.lyrics
            if is_wanted(version, "track_name", "trackName")
            and is_wanted(version, "artist_name", "artistName")
            and is_wanted(version, "q", "trackName", "artistName")
        ][:20]

    def _answer_as_ovh(self, path: str) -> Any:
        """What lyrics.ovh would answer, or None for "not found"."""
        artist, title = (urllib.parse.unquote(part).casefold() for part in path.removeprefix("v1/").split("/"))
        for song in self.websites["ovh"]:
            if (song["artistName"].casefold(), song["trackName"].casefold()) == (artist, title):
                return {"lyrics": song["plainLyrics"]}
        return None

    def _search_in(self, website: str, words: str) -> list[tuple[int, dict[str, Any]]]:
        """Its songs with any of these words in their title, and their numbers."""
        wanted = set(re.findall(r"\w+", words.casefold()))
        songs = enumerate(self.websites[website])
        return [(n, song) for n, song in songs if wanted & set(re.findall(r"\w+", song["trackName"].casefold()))]

    def _answer_as_netease(self, path: str) -> Any:
        what, _, words = path.partition("?")
        query = dict(urllib.parse.parse_qsl(words))
        if what == "api/song/lyric":
            song = self.websites["netease"][int(query["id"])]
            return {"lrc": {"version": 1, "lyric": song["syncedLyrics"] or ""}, "code": 200}
        found = [
            {
                "id": number,
                "name": song["trackName"],
                "artists": [{"name": name} for name in song["artistName"].split(", ")],
                "duration": 1000 * song["duration"],
            }
            for number, song in self._search_in("netease", query["s"])
        ]
        return {"result": {"songs": found, "songCount": len(found)} if found else {"songCount": 0}, "code": 200}

    def _answer_as_kugou(self, path: str) -> Any:
        """KuGou has three steps: the recordings of a song, the lyrics known for one of these, and one of those."""
        what, _, words = path.partition("?")
        query = dict(urllib.parse.parse_qsl(words, keep_blank_values=True))
        songs = self.websites["kugou"]
        if what == "api/v3/search/song":
            found = [
                {
                    "hash": str(number),
                    "songname": song["trackName"],
                    "singername": song["artistName"].replace(", ", "、"),
                    "duration": int(song["duration"]),
                }
                for number, song in self._search_in("kugou", query["keyword"])
            ]
            return {"status": 1, "errcode": 0, "data": {"info": found, "total": len(found)}, "error": ""}
        if what == "search":
            song = songs[int(query["hash"])]
            # "listed" is what KuGou calls these lyrics, if that isn't the name of the recording.
            title, artist = song.get("listed") or (song["trackName"], song["artistName"])
            lyrics = {"id": query["hash"], "accesskey": f"key {query['hash']}", "song": title, "singer": artist}
            return {"status": 200, "candidates": [lyrics] if song["syncedLyrics"] else []}
        if query["accesskey"] != f"key {query['id']}":
            return {"status": 403, "content": "", "info": "Bad Accesskey"}
        text = "\ufeff[ti:Something]\r\n[hash:12ab]\r\n" + songs[int(query["id"])]["syncedLyrics"]
        return {"status": "200", "content": base64.b64encode(text.encode()).decode(), "fmt": "lrc"}

    @staticmethod
    def _format(name: str, url: str, ext: str, acodec: str, abr: int, **more: Any) -> dict[str, Any]:
        return {"format_id": name, "url": url, "ext": ext, "acodec": acodec, "abr": abr, "vcodec": "none", **more}

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                state, _, name = self.path.strip("/").partition("/")
                if not fake.reachable:
                    self.close_connection = True
                elif state == "describe":
                    answer = fake._describe(name, f"http://{self.headers['Host']}")
                    self._send(json.dumps(answer).encode(), throttle=False)
                elif state == "api":
                    self._send_lyrics(name)
                elif state in fake.websites:
                    self._send_words(state, name)
                elif state == "captions" and not fake.captions_refused:
                    self._send(json.dumps(_make_captions(name)).encode(), throttle=False)
                elif state == "forbidden":
                    self.send_error(403)
                elif state == "missing" or name not in fake._files:
                    self.send_error(404)
                else:
                    self._send(fake._files[name].read_bytes(), throttle=not name.startswith("cover"))

            def _send_lyrics(self, address: str) -> None:
                what, _, words = address.partition("?")
                query = dict(urllib.parse.parse_qsl(words))
                fake.lyrics_requests.append((time.monotonic(), what, query, self.headers["User-Agent"]))
                status, headers = fake.lyrics_refusal or (200, {})
                answer = fake._answer_about_lyrics(what, query)
                if status == 200 and answer is not None:
                    self._send(json.dumps(answer).encode(), throttle=False)
                    return
                self.send_response(404 if status == 200 else status)
                for header, value in headers.items():
                    self.send_header(header, value)
                self.end_headers()

            def _send_words(self, website: str, path: str) -> None:
                fake.website_requests.append((time.monotonic(), website, path, self.headers["User-Agent"]))
                trouble = fake.website_trouble.get(website)
                if trouble in ("refuses", "too much"):
                    self.send_error(500 if trouble == "refuses" else 429)
                elif trouble == "nonsense":
                    self._send(b"<html>Please log in to this network</html>", throttle=False)
                elif trouble:
                    self._waste_time(drip=trouble == "drips")
                elif (answer := getattr(fake, f"_answer_as_{website}")(path)) is None:
                    self.send_error(404)
                else:
                    self._send(json.dumps(answer).encode(), throttle=False)

            def _waste_time(self, drip: bool) -> None:
                """Never finish the answer: say nothing at all, or a little again and again."""
                with contextlib.suppress(OSError):  # until the app has had enough
                    if drip:
                        self.send_response(200)
                        self.end_headers()
                    for _ in range(50):
                        time.sleep(0.1)
                        if drip:
                            self.wfile.write(b" ")

            def _send(self, body: bytes, throttle: bool) -> None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                chunk = 2048
                try:
                    for start in range(0, len(body), chunk):
                        if not fake.reachable or (throttle and fake._break_off.is_set()):
                            fake._break_off.clear()
                            return
                        self.wfile.write(body[start : start + chunk])
                        if throttle and fake.bytes_per_second:
                            time.sleep(chunk / fake.bytes_per_second)
                except OSError:
                    pass  # the download was cancelled

            def log_message(self, *args: Any) -> None:
                pass

        return Handler


def _make_captions(name: str) -> dict[str, Any]:
    """Six lines in YouTube's own format, for a name such as "written-en.json3"."""
    author, language = name.removesuffix(".json3").split("-")
    line = "行" if language == "ja" else "line"
    return {
        "events": [
            {
                "tStartMs": 400 * n,
                "dDurationMs": 400,
                "segs": [{"utf8": f"♪ {author} {language} {line} {n} ♪"}],
            }
            for n in range(1, 7)
        ]
    }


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
