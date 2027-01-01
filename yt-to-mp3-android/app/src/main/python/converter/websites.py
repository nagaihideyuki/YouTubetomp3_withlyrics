"""Ask other websites for the lyrics of a song that LRCLIB doesn't have. None of them needs an account.

They must never hold up the queue. So each one gets a few seconds per song, and is left alone for a while if it
doesn't answer.
"""

from __future__ import annotations

import base64
import functools
import itertools
import json
import logging
import queue
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any

from .chinese import simplified
from .lrc import stamp
from .names import Names, essentials, is_asian, is_same_song, is_same_version
from .words import are_lyrics, clean_words, times_of

log = logging.getLogger(__name__)

_SECONDS_PER_SONG = 8  # for everything one website is asked about a song
_MOST_QUERIES = 3  # for one song
_MOST_VERSIONS = 2  # of a song whose words are looked at
_SAME_LENGTH = 1.5  # seconds of difference between copies of the same recording. Some are given without fractions

# For times, a recording may be this much longer or shorter. Compared with LRCLIB, they were then less than 2 seconds
# off for 168 of 183 songs. LRCLIB isn't always right either: of 93 songs that all three have, its times were the
# only ones to differ for 4, those of NetEase for 6, and those of KuGou for 4.
_LARGEST_DIFFERENCE = 2.5
# "Song (演唱会Live版)" is from a concert, "Song (现场)" was recorded live.
_LIVE_IN_CHINESE = re.compile("演唱会|晚会|音乐节|现场|(?<![a-z])live(?![a-z])", re.I)

_PAUSE_SECONDS = 0.3  # between two requests to the same website
_MOST_FAILURES = 2  # in a row
_BREAK_SECONDS = 300


class WebsiteError(Exception):
    """The website can't be asked right now. That says nothing about whether it has the song."""


@dataclass(frozen=True)
class Words:
    text: str
    note: str  # which song they are from, as far as the website says so
    synced: bool = False  # whether the text is LRC, with times that fit the recording


# Gets the answer to one question, a path and its query, or None if the website doesn't have it.
Ask = Callable[..., Any]


class Website:
    name: str
    address: str
    lyrics_address = ""  # if its lyrics are on another server than its songs
    has_times = False  # whether it has any lyrics with times

    def __init__(self, app_version: str) -> None:
        self._agent = f"YT-to-MP3/{app_version} (personal Android app)"
        self._one_at_a_time = threading.Lock()
        self._next_request = 0.0
        self._failures = 0
        self._break_ends = 0.0

    def find(self, guesses: list[Names], seconds: float, others: list[Names]) -> Words | None:
        """The lyrics of a recording of this length, or None if the website doesn't have it.

        guesses: what the song may be called, best one first. others: what has turned up so far, but is another
        song. The music services add what they find, because lyrics.ovh can't tell similar names apart.
        """
        queries = self._select(_queries(guesses), others)
        if not queries:
            return None
        with self._one_at_a_time:
            if time.monotonic() < self._break_ends:
                raise WebsiteError("left alone for a while, because it didn't answer")
            ask = functools.partial(self._ask, time.monotonic() + _SECONDS_PER_SONG)
            try:
                found = _in_time(lambda: self._find(ask, queries, seconds, others))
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

    def _select(self, queries: dict[Names, Names], others: list[Names]) -> dict[Names, Names]:
        """What is worth looking for here, and for how much of it there is time."""
        return dict(itertools.islice(queries.items(), _MOST_QUERIES))

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float, others: list[Names]) -> Words | None:
        """queries: what to look for, each with the full name of the song behind it."""
        raise NotImplementedError

    def _ask(self, time_is_up: float, path: str, address: str = "", **query: Any) -> Any:
        url = f"{address or self.address}{path}{'?' if query else ''}{urllib.parse.urlencode(query)}"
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


@dataclass(frozen=True)
class _Recording:
    """A song in the list of a music service."""

    names: Names
    seconds: float
    details: dict[str, Any]  # as the service has them


class _MusicService(Website):
    """A large music service from China that also has songs from elsewhere, and says which ones it has found.

    Most of its lyrics have times. They only count if they are for the same version, in the same length.
    """

    has_times = True

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float, others: list[Names]) -> Words | None:
        for query, song in queries.items():
            found = self._search(ask, f"{query.title} {query.artist}")
            versions, warning = [recording for recording in found if _is_same_in_chinese(recording.names, song)], ""
            if not versions and (versions := _with_artist_in_other_letters(found, song, seconds)):
                warning = " Only the title and length could be compared, so check the words."
            others += [recording.names for recording in found if recording not in versions]
            in_time = [recording for recording in versions if _is_in_time(recording, song, seconds)]
            versions.sort(key=lambda recording: (recording not in in_time, abs(recording.seconds - seconds)))
            for recording in versions[:_MOST_VERSIONS]:
                names = recording.names
                text = self._get_lyrics(ask, recording)
                words = _words_below_heading(text, names)
                if are_lyrics(words) and not _is_in_other_letters(words, song.title):
                    note = f"{self.name} lists it as “{names.title}” by {names.artist}"
                    if recording in in_time and (synced := _with_times(words, text, seconds)):
                        return Words(synced, f"{note}.{warning}", synced=True)
                    return Words(words, f"{note}, but has no times that fit this recording.{warning}")
        return None

    def _search(self, ask: Ask, words: str) -> list[_Recording]:
        raise NotImplementedError

    def _get_lyrics(self, ask: Ask, recording: _Recording) -> str:
        """As the service has them, or nothing."""
        raise NotImplementedError


class NetEase(_MusicService):
    name = "NetEase"
    address = "https://music.163.com"

    def _search(self, ask: Ask, words: str) -> list[_Recording]:
        answer = _checked(ask("/api/search/get", s=words, type=1, limit=20), "code", 200)
        return [
            _Recording(
                _names(song["name"], [artist["name"] for artist in song["artists"]]), song["duration"] / 1000, song
            )
            for song in (answer.get("result") or {}).get("songs") or []
        ]

    def _get_lyrics(self, ask: Ask, recording: _Recording) -> str:
        answer = _checked(ask("/api/song/lyric", id=recording.details["id"], lv=1), "code", 200)
        return (answer.get("lrc") or {}).get("lyric") or ""


class KuGou(_MusicService):
    """It has many songs that NetEase lacks, and the other way round."""

    name = "KuGou"
    address = "https://mobileservice.kugou.com"
    lyrics_address = "https://lyrics.kugou.com"

    def _search(self, ask: Ask, words: str) -> list[_Recording]:
        answer = ask("/api/v3/search/song", format="json", keyword=words, page=1, pagesize=20, showtype=1)
        return [
            _Recording(_names(song["songname"], song["singername"].split("、")), song["duration"], song)
            for song in _checked(answer, "status", 1)["data"]["info"] or []
        ]

    def _get_lyrics(self, ask: Ask, recording: _Recording) -> str:
        ask_for = functools.partial(ask, address=self.lyrics_address, ver=1, client="pc")
        names, milliseconds = recording.names, 1000 * recording.details["duration"]
        keyword = f"{names.artist} - {names.title}"
        answer = ask_for("/search", man="yes", keyword=keyword, duration=milliseconds, hash=recording.details["hash"])
        for lyrics in _checked(answer, "status", 200)["candidates"]:
            # For a few recordings it has those of a completely different song. Artists are often only spelled
            # in another way here.
            if _is_same_in_chinese(Names(lyrics["song"], names.artist), names):
                answer = ask_for("/download", id=lyrics["id"], accesskey=lyrics["accesskey"], fmt="lrc", charset="utf8")
                return base64.b64decode(_checked(answer, "status", 200)["content"]).decode()
        return ""


class LyricsOvh(Website):
    """A free service that asks other lyrics websites: https://github.com/NTag/lyrics.ovh

    It compares only the Latin letters and digits of names. So it never finds a song whose title or artist has none.
    """

    name = "lyrics.ovh"
    address = "https://api.lyrics.ovh"

    def _select(self, queries: dict[Names, Names], others: list[Names]) -> dict[Names, Names]:
        for query, song in queries.items():
            if _latin_letters(query.title) and _latin_letters(query.artist):
                # Only this one. It takes more than 5 seconds to say that it doesn't have a song.
                return {} if any(_is_like(query, other) for other in others) else {query: song}
        return {}

    def _find(self, ask: Ask, queries: dict[Names, Names], seconds: float, others: list[Names]) -> Words | None:
        [(query, song)] = queries.items()
        path = "/".join(urllib.parse.quote(name, safe="") for name in (query.artist, query.title))
        text = clean_words((ask(f"/v1/{path}") or {}).get("lyrics") or "")
        if are_lyrics(text) and not _is_in_other_letters(text, song.title):
            return Words(text, "From lyrics.ovh. It doesn’t say which song it found, so check the words.")
        return None


def _checked(answer: dict[str, Any] | None, field: str, good: int) -> dict[str, Any]:
    """The answer, unless it says that something is wrong. The music services report trouble inside of it."""
    if not answer or str(answer.get(field)) != str(good):
        raise WebsiteError(f"{field} {(answer or {}).get(field)}")
    return answer


def _names(title: str, artists: list[str]) -> Names:
    return Names(title.strip(), ", ".join(artists))


def _is_same_in_chinese(found: Names, wanted: Names) -> bool:
    """Whether these are the same song. The services use simplified characters, also for songs from Taiwan."""
    return is_same_song(*(Names(simplified(names.title), simplified(names.artist)) for names in (found, wanted)))


def _with_artist_in_other_letters(found: list[_Recording], song: Names, seconds: float) -> list[_Recording]:
    """Recordings that must be this song, although their artist can't be compared: "Song Dongye" is 宋冬野.

    They have the same title and length. That isn't enough if several artists have such a recording, or if the title
    is just a word in Latin letters. It was right for 203 songs with known words, except for two versions in another
    language. They said so in their titles, so nothing may be added there.
    """

    def is_it(recording: _Recording) -> bool:
        title, scripts = recording.names.title, _scripts(recording.names.artist)
        return (
            abs(recording.seconds - seconds) <= _SAME_LENGTH
            and len(scripts) == 1
            and scripts.isdisjoint(_scripts(song.artist))
            and title == essentials(recording.names)[0].title  # nothing like "(国语版)"
            and (sum(map(is_asian, title)) > 1 or len(re.findall(r"[^\W_]+", title)) > 1)
            and _is_same_in_chinese(Names(title, song.artist), song)
        )

    versions = list(filter(is_it, found))
    return versions if len({simplified(recording.names.artist) for recording in versions}) == 1 else []


def _is_in_time(recording: _Recording, song: Names, seconds: float) -> bool:
    """Whether the times of its lyrics can be right for a recording of the song with this length."""

    def translated(title: str) -> str:
        return _LIVE_IN_CHINESE.sub(" live ", simplified(title)).replace("伴奏", " karaoke ")

    is_same = is_same_version(translated(recording.names.title), translated(song.title))
    return is_same and abs(recording.seconds - seconds) <= _LARGEST_DIFFERENCE


def _with_times(words: str, text: str, seconds: float) -> str:
    """The cleaned words of this text as LRC. Empty if they have no times there, or some that can't be right."""
    lines = times_of(words, text)
    times = [time for time, line in lines if line]
    if len(set(times)) < max(2, len(times) / 2) or times[-1] > 1000 * seconds:
        return ""
    return "\n".join(stamp(time) + line for time, line in lines)


def _words_below_heading(text: str, names: Names) -> str:
    """Cleaned lyrics without the line "Title - Artist" above them. There can be two of them, and credits below."""
    text = clean_words(text)
    while _is_heading(text.partition("\n")[0], names):
        text = clean_words(text.partition("\n")[2])
    return text


def _is_heading(line: str, names: Names) -> bool:
    for dash in re.finditer(r"(\s*)[-－–—](\s*)", line):
        left, right = line[: dash.start()], line[dash.end() :]
        if _is_same_in_chinese(Names(left, right), names):
            return True
        # One of the two is often spelled differently. But "Что такое осень — это небо" by ДДТ is sung.
        for one, other in [(left, right), (right, left)] if all(dash.groups()) else []:
            is_artist = _is_same_in_chinese(Names(names.title, one), names)
            is_title = _is_same_in_chinese(Names(one, names.artist), names)
            if is_artist or (is_title and _scripts(other).isdisjoint(_scripts(names.artist))):
                return True
    return False


def _queries(guesses: list[Names]) -> dict[Names, Names]:
    """What to look for: only what identifies the song, in each language of its name."""
    queries: dict[Names, Names] = {}
    for guess in guesses:
        for query in essentials(guess):
            queries.setdefault(query, guess)
    return queries


def _latin_letters(name: str) -> str:
    """What lyrics.ovh compares of a name: letters without their accents, and digits."""
    return re.sub(r"\(.*?\)|\[.*?\]|[^a-z0-9]", "", unicodedata.normalize("NFD", name).lower())


def _is_like(wanted: Names, other: Names) -> bool:
    """Whether lyrics.ovh takes the other song for the wanted one. For "Go" by Radiohead it has "Go Slowly"."""

    def is_like(one: str, two: str) -> bool:
        return bool(two) and (one in two or two in one or SequenceMatcher(None, one, two).ratio() >= 0.7)

    pairs = [(wanted.title, other.title), (wanted.artist, other.artist)]
    return all(is_like(_latin_letters(one), _latin_letters(two)) for one, two in pairs)


def _is_in_other_letters(text: str, title: str) -> bool:
    """Whether the text of a song from Asia, Russia and so on is only in Latin letters.

    Then it is transcribed, translated, or from another song.
    """
    return not _scripts(title) <= {"LATIN"} and _scripts(text) <= {"LATIN"}


def _scripts(text: str) -> set[str]:
    """The kinds of letters in it, such as LATIN or HANGUL. CJK stands for the Chinese and the Japanese ones."""
    letters = {x for x in unicodedata.normalize("NFKC", text) if unicodedata.category(x) in ("Lu", "Ll", "Lt", "Lo")}
    kinds = {unicodedata.name(letter, "").partition(" ")[0] for letter in letters}
    return {"CJK" if kind in ("HIRAGANA", "KATAKANA", "IDEOGRAPHIC") else kind for kind in kinds}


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
