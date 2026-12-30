"""Ask lrclib.net for lyrics. It is a free collection that needs no account.

What it offers, and what it expects of apps: https://lrclib.net/docs
"""

from __future__ import annotations

import http.client
import json
import logging
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from .lrc import tidy

log = logging.getLogger(__name__)

_PAUSE_SECONDS = 0.3  # between two requests. LRCLIB asks for 0.2 to 0.5
_TIMEOUT_SECONDS = 8
_LONGEST_WAIT_SECONDS = 15  # if LRCLIB wants a longer break, songs are saved without asking it


class LrclibError(Exception):
    """LRCLIB can't be asked right now. That says nothing about whether it has the song."""


@dataclass(frozen=True)
class Record:
    """One version of a song."""

    title: str
    artist: str
    seconds: float
    synced: str  # LRC, empty if it only has the words
    plain: str
    instrumental: bool


class Lrclib:
    def __init__(self, app_version: str) -> None:
        self.address = "https://lrclib.net"
        self._agent = f"YT-to-MP3/{app_version} (personal Android app)"
        self._one_at_a_time = threading.Lock()
        self._next_request = 0.0

    def get(self, title: str, artist: str, seconds: float) -> Record | None:
        """The version whose length differs by 2 seconds at most."""
        found = self._ask("get", track_name=title, artist_name=artist, duration=round(seconds))
        return _record(found) if isinstance(found, dict) else None

    def search(self, **words: str) -> list[Record]:
        """Up to 20 versions. `track_name` and `artist_name` look at one field, `q` looks at all of them."""
        found = self._ask("search", **words)
        return [_record(version) for version in found] if isinstance(found, list) else []

    def _ask(self, what: str, **query: Any) -> Any:
        """The answer, or None if LRCLIB doesn't have it."""
        url = f"{self.address}/api/{what}?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(url, headers={"User-Agent": self._agent})
        with self._one_at_a_time:
            for _ in range(2):
                self._wait()
                pause = _PAUSE_SECONDS
                try:
                    with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as reply:
                        return json.load(reply)
                except urllib.error.HTTPError as error:
                    if error.code in (400, 404):  # 400: it doesn't accept the question, such as an empty artist
                        return None
                    if error.code not in (429, 503):
                        raise LrclibError(f"HTTP {error.code}") from error
                    # Too many requests, and it says when to come back. Add a little by chance,
                    # so that many phones don't all return at the same moment.
                    pause = _seconds(error.headers.get("Retry-After")) * random.uniform(1, 1.3)
                    log.info("LRCLIB asks for a break of %.0f seconds", pause)
                except (OSError, http.client.HTTPException, ValueError) as error:
                    # No connection, no answer in time, only half of one, or no JSON.
                    raise LrclibError(str(error)) from error
                finally:
                    self._next_request = time.monotonic() + pause
            raise LrclibError("LRCLIB is busy")

    def _wait(self) -> None:
        pause = self._next_request - time.monotonic()
        if pause > _LONGEST_WAIT_SECONDS:
            raise LrclibError(f"LRCLIB wants no requests for another {pause:.0f} seconds")
        time.sleep(max(0, pause))


def _record(found: dict[str, Any]) -> Record:
    return Record(
        title=found.get("trackName") or "",
        artist=found.get("artistName") or "",
        seconds=float(found.get("duration") or 0),
        synced=tidy(found.get("syncedLyrics") or ""),
        plain=tidy(found.get("plainLyrics") or ""),
        instrumental=bool(found.get("instrumental")),
    )


def _seconds(retry_after: str | None) -> float:
    try:
        return max(1.0, float(retry_after or 1))
    except ValueError:
        return 60  # a date instead of a number
