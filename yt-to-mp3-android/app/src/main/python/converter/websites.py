"""Ask other websites for the words of a song that LRCLIB doesn't have. None of them needs an account.

They must never hold up the queue. So each one gets a few seconds per song, and is left alone for a while if it
doesn't answer.
"""

from __future__ import annotations

import functools
import json
import logging
import queue
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .chinese import simplified
from .names import Names, essentials, is_same_song
from .words import are_lyrics, clean_words

log = logging.getLogger(__name__)

_SECONDS_PER_SONG = 8  # for everything one website is asked about a song
_MOST_QUERIES = 3  # for one song
_MOST_VERSIONS = 2  # of a song whose words are looked at
_PAUSE_SECONDS = 0.3  # between two requests to the same website
_MOST_FAILURES = 2  # in a row
_BREAK_SECONDS = 300


class WebsiteError(Exception):
    """The website can't be asked right now. That says nothing about whether it has the song."""


@dataclass(frozen=True)
class Words:
    text: str
    note: str  # which song they are from, as far as the website says so


# Gets the answer to one question, a path and its query, or None if the website doesn't have it.
Ask = Callable[..., Any]


class Website:
    name: str
    address: str

    def __init__(self, app_version: str) -> None:
        self._agent = f"YT-to-MP3/{app_version} (personal Android app)"
        self._one_at_a_time = threading.Lock()
        self._next_request = 0.0
        self._failures = 0
        self._break_ends = 0.0

    def find(self, guesses: list[Names], seconds: float) -> Words | None:
        """The words of a recording of this length, or None if the website doesn't have it.

        guesses: what the song may be called, best one first.
        """
        with self._one_at_a_time:
            if time.monotonic() < self._break_ends:
                raise WebsiteError("left alone for a while, because it didn't answer")
            ask = functools.partial(self._ask, time.monotonic() + _SECONDS_PER_SONG)
            try:
                found = _in_time(lambda: self._find(ask, _queries(guesses), seconds))
            except Exception as error:  # whatever is wrong with its answer, the next website may have the song
                self._failures += 1
                if self._failures >= _MOST_FAILURES or _is_too_much(error):
                    self._break_ends = time.monotonic() + _BREAK_SECONDS
                raise WebsiteError(f"{type(error).__name__}: {error}") from error
            self._failures = 0
            return found

    def end_break(self) -> None:
        """Ask it the next time, whether it has answered lately or not."""
        self._failures = 0
        self._break_ends = 0.0

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float) -> Words | None:
        """queries: what to look for, each with the full name of the song behind it."""
        raise NotImplementedError

    def _ask(self, time_is_up: float, path: str, **query: Any) -> Any:
        url = f"{self.address}{path}{'?' if query else ''}{urllib.parse.urlencode(query)}"
        time.sleep(max(0, self._next_request - time.monotonic()))
        request = urllib.request.Request(url, headers={"User-Agent": self._agent})
        seconds_left = time_is_up - time.monotonic()
        if seconds_left <= 0:
            raise TimeoutError
        try:
            with urllib.request.urlopen(request, timeout=seconds_left) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as error:
            if error.code in (400, 404):  # 400: it doesn't accept the question, such as a title without letters
                return None
            raise
        finally:
            self._next_request = time.monotonic() + _PAUSE_SECONDS


class LyricsOvh(Website):
    """A free service that asks several lyrics websites at once: https://github.com/NTag/lyrics.ovh

    It only compares the Latin letters and digits of a title. So it can't find most songs from Asia.
    """

    name = "lyrics.ovh"
    address = "https://api.lyrics.ovh"

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float) -> Words | None:
        for query, song in queries.items():
            artist, title = (urllib.parse.quote(name, safe="") for name in (query.artist, query.title))
            if artist and title and (answer := ask(f"/v1/{artist}/{title}")):
                text = clean_words(answer.get("lyrics") or "")
                if are_lyrics(text) and not _is_in_other_letters(text, song.title):
                    return Words(text, "From lyrics.ovh. It doesn’t say which song it found, so check the words.")
        return None


class NetEase(Website):
    """A large music service from China that also has songs from elsewhere.

    Most of its lyrics have times. They are left out, because here only the words are wanted.
    """

    name = "NetEase"
    address = "https://music.163.com"

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float) -> Words | None:
        def look(path: str, **query: Any) -> dict[str, Any]:
            answer = ask(path, **query) or {}
            if answer.get("code") != 200:  # it reports trouble inside of its answer
                raise WebsiteError(f"code {answer.get('code')}")
            return answer

        for query, song in queries.items():
            found = look("/api/search/get", s=f"{query.title} {query.artist}", type=1, limit=20)
            songs = (found.get("result") or {}).get("songs") or []
            versions = [version for version in songs if _is_same_in_chinese(_names(version), song)]
            versions.sort(key=lambda version: abs(version["duration"] / 1000 - seconds))
            for version in versions[:_MOST_VERSIONS]:
                answer = look("/api/song/lyric", id=version["id"], lv=1)
                text = clean_words((answer.get("lrc") or {}).get("lyric") or "")
                if are_lyrics(text) and not _is_in_other_letters(text, song.title):
                    names = _names(version)
                    return Words(text, f"NetEase lists it as “{names.title}” by {names.artist}.")
        return None


def _names(version: dict[str, Any]) -> Names:
    """What NetEase calls a song."""
    return Names(version["name"], ", ".join(artist["name"] for artist in version["artists"]))


def _is_same_in_chinese(found: Names, wanted: Names) -> bool:
    """Whether these are the same song. NetEase uses simplified characters, also for songs from Taiwan."""
    return is_same_song(*(Names(simplified(names.title), simplified(names.artist)) for names in (found, wanted)))


def _queries(guesses: list[Names]) -> dict[Names, Names]:
    """What to look for: only what identifies the song, in each language of its name."""
    queries: dict[Names, Names] = {}
    for guess in guesses:
        for query in essentials(guess):
            queries.setdefault(query, guess)
    return dict(list(queries.items())[:_MOST_QUERIES])


def _is_in_other_letters(text: str, title: str) -> bool:
    """Whether the title has letters of another script, and the text none.

    Then it is transcribed, translated, or from another song.
    """

    def has_other_letters(words: str) -> bool:
        return any(letter.isalpha() and not unicodedata.name(letter, "").startswith("LATIN") for letter in words)

    return has_other_letters(title) and not has_other_letters(text)


def _is_too_much(error: Exception) -> bool:
    return isinstance(error, urllib.error.HTTPError) and error.code == 429


def _in_time(work: Callable[[], Words | None]) -> Words | None:
    """The result of this work, or an error if it takes too long.

    A limit for the connection isn't enough. It doesn't count the time for looking up the address, and starts
    anew with each small part of an answer.
    """
    results: queue.SimpleQueue[Words | Exception | None] = queue.SimpleQueue()

    def run() -> None:
        try:
            results.put(work())
        except Exception as error:
            results.put(error)

    threading.Thread(target=run, daemon=True).start()
    try:
        result = results.get(timeout=_SECONDS_PER_SONG)
    except queue.Empty:
        raise TimeoutError(f"no answer within {_SECONDS_PER_SONG} seconds") from None
    if isinstance(result, Exception):
        raise result
    return result
