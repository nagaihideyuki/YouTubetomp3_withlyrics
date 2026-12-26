"""Find the lyrics of a song: first on LRCLIB, then in the captions of the video."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from .downloader import TrackError
from .lrc import timed_lines, words_only
from .lrclib import Lrclib, LrclibError, Record
from .names import Names, essentials, is_asian, is_same_song, is_same_version, readings

log = logging.getLogger(__name__)

# LRCLIB has many songs in several lengths: album, single, video. The more a version's length differs, the
# more likely it starts at another moment, which puts every line in the wrong place. Between versions of 18
# popular songs, up to 5 seconds of difference left four out of five in time (less than 2 seconds off).
# Beyond that it was hardly more than every second one.
_LARGEST_DIFFERENCE = 5

# A version with another title or artist, such as "Song (feat. Someone)", has to fit better by this many seconds.
_OTHER_NAME = 2


class Kind(StrEnum):
    LRCLIB = "lrclib"  # with times, from LRCLIB
    YOUTUBE = "youtube"  # with times, from the captions of the video
    PLAIN = "plain"  # only the words
    MANUAL = "manual"  # from the user
    NONE = "none"


@dataclass(frozen=True)
class Lyrics:
    kind: Kind
    text: str = ""
    note: str = ""  # where they are from, or why there are none


class LyricsFinder:
    def __init__(self, lrclib: Lrclib) -> None:
        self._lrclib = lrclib

    def find(self, names: list[Names], seconds: float, get_captions: Callable[[bool], str], automatic: bool) -> Lyrics:
        """Lyrics for a recording of this length. If there are none, the note says why.

        names: what the song is called in the list and on YouTube. get_captions: returns the captions of the
        video as LRC, either those written by people (False) or YouTube's automatic ones (True).
        """
        versions: list[Record] = []  # of this song, in any length
        best: Record | None = None
        lrclib_answered = youtube_answered = True
        try:
            for name, found in self._ask_lrclib(names, seconds):
                versions += found
                fitting = [v for v in found if _is_in_time(v, seconds) and is_same_version(v.title, name.title)]
                candidate = min(fitting, key=lambda version: _misfit(version, name, seconds), default=None)
                best = best or candidate
                if candidate and not _is_in_other_letters(candidate.synced, name.title):
                    best = candidate
                    break
        except LrclibError as error:
            log.warning("Couldn't ask LRCLIB for %s: %s", names[0], error)
            lrclib_answered = False
        if best:
            return Lyrics(Kind.LRCLIB, best.synced, _describe(best, seconds))

        for by_machine in [False, True] if automatic else [False]:
            try:
                text = get_captions(by_machine)
            except TrackError as error:
                log.warning("Couldn't get the captions for %s: %s | %s", names[0], error.message, error.detail)
                youtube_answered = False
                break
            # YouTube sometimes takes a Japanese song for an English one. Then these are a translation.
            if text and not any(_is_in_other_letters(text, f"{name.title} {name.artist}") for name in names):
                source = "YouTube’s automatic captions, so expect mistakes" if by_machine else "the video’s captions"
                note = f"From {source}." if lrclib_answered else f"From {source}, because LRCLIB didn’t answer."
                return Lyrics(Kind.YOUTUBE, text, note)

        why_none = _why_none(versions, lrclib_answered, youtube_answered)
        return _words_only(versions, names[0], seconds) or Lyrics(Kind.NONE, note=why_none)

    def _ask_lrclib(self, names: list[Names], seconds: float) -> Iterator[tuple[Names, list[Record]]]:
        """Versions of the song, from one request after the other for as long as the caller wants more.

        They come with the name that was looked for.
        """
        guesses = list(dict.fromkeys(reading for name in names for reading in readings(name)))
        asked: set[Names] = set()
        for name in guesses:
            for query in [name, *essentials(name)]:
                if query not in asked:
                    asked.add(query)
                    version = self._lrclib.get(query.title, query.artist, seconds)
                    yield name, [version] if version else []

        # LRCLIB may still have it with times: under a slightly different name, in another length, or because
        # the answer above was a version that only has the words.
        asked.clear()
        for name in guesses:
            for song in essentials(name):
                if song not in asked:
                    asked.add(song)
                    by_field = {"track_name": song.title, "artist_name": song.artist}
                    for words in (by_field, {"q": f"{song.title} {song.artist}"}):
                        found = self._lrclib.search(**words)
                        yield name, [v for v in found if is_same_song(Names(v.title, v.artist), name)]


def _words_only(versions: list[Record], name: Names, seconds: float) -> Lyrics | None:
    """The words are the same in every version, so they are better than nothing."""
    with_words = [version for version in versions if version.plain or version.synced]
    if not with_words or "instrumental" in name.title.casefold():
        return None
    best = min(with_words, key=lambda version: _misfit(version, name, seconds))
    if any(version.synced for version in versions):
        note = f"LRCLIB only has times for other versions of this song. They don’t fit this one ({_clock(seconds)})."
    else:
        note = "LRCLIB has the words of this song, but no times."
    return Lyrics(Kind.PLAIN, best.plain or words_only(best.synced), note)


def _is_in_time(version: Record, seconds: float) -> bool:
    lines = timed_lines(version.synced)
    if not lines or abs(version.seconds - seconds) > _LARGEST_DIFFERENCE:
        return False
    return lines[-1][0] <= 1000 * (seconds + _LARGEST_DIFFERENCE)  # some are listed with a wrong length


def _misfit(version: Record, name: Names, seconds: float) -> tuple[bool, float]:
    """How badly a version fits. The smallest one is the best."""
    others = [version.title.casefold() != name.title.casefold(), version.artist.casefold() != name.artist.casefold()]
    difference = abs(version.seconds - seconds) + _OTHER_NAME * sum(others)
    return _is_in_other_letters(version.synced or version.plain, name.title), difference


def _is_in_other_letters(lyrics: str, title: str) -> bool:
    """Whether the lyrics of a Japanese, Chinese or Korean song are in Latin letters: transcribed, or translated."""
    return is_asian(title) and not is_asian(lyrics)


def _describe(match: Record, seconds: float) -> str:
    note = f"LRCLIB lists it as “{match.title}” by {match.artist}, {_clock(match.seconds)}."
    difference = round(seconds - match.seconds)
    if abs(difference) > 2:
        longer = "longer" if difference > 0 else "shorter"
        note += f" This MP3 is {abs(difference)} seconds {longer}, so check the timing."
    return note


def _why_none(versions: list[Record], lrclib_answered: bool, youtube_answered: bool) -> str:
    if not lrclib_answered:
        return "LRCLIB didn’t answer. Tap Search to try again."
    if any(version.instrumental for version in versions):
        return "LRCLIB lists this song as instrumental."
    if not youtube_answered:
        return "LRCLIB doesn’t have this song, and loading the video’s captions failed. Tap Search to try again later."
    return "LRCLIB doesn’t have this song, and YouTube has no captions known to be in the song’s language."


def _clock(seconds: float) -> str:
    return f"{round(seconds) // 60}:{round(seconds) % 60:02}"
