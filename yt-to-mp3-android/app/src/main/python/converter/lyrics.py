"""Find the lyrics of a song: first on LRCLIB, then in the captions of the video, then on other websites.

If nobody has any with times, only the words are left: those from LRCLIB, or else from the other websites.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import StrEnum

from .downloader import TrackError
from .lrc import timed_lines
from .lrclib import Lrclib, LrclibError, Record
from .names import Names, essentials, is_asian, is_same_song, is_same_version, readings
from .websites import Website, WebsiteError
from .words import are_lyrics, clean_words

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
    NETEASE_SYNCED = "netease_synced"  # with times, from NetEase
    KUGOU_SYNCED = "kugou_synced"  # with times, from KuGou
    PLAIN = "plain"  # only the words, from LRCLIB
    NETEASE = "netease"  # only the words, from NetEase
    KUGOU = "kugou"  # only the words, from KuGou
    OVH = "ovh"  # only the words, from lyrics.ovh
    MANUAL = "manual"  # from the user
    NONE = "none"


_WITH_TIMES = {Kind.NETEASE: Kind.NETEASE_SYNCED, Kind.KUGOU: Kind.KUGOU_SYNCED}


@dataclass(frozen=True)
class Lyrics:
    kind: Kind
    text: str = ""
    note: str = ""  # where they are from, or why there are none


class LyricsFinder:
    def __init__(self, lrclib: Lrclib, websites: dict[Kind, Website]) -> None:
        """websites: where else to look, in this order. Each one with the kind of its lyrics that have no times."""
        self._lrclib = lrclib
        self._websites = websites

    def find(self, names: list[Names], seconds: float, get_captions: Callable[[bool], str], automatic: bool) -> Lyrics:
        """Lyrics for a recording of this length. If there are none, the note says why.

        names: what the song is called in the list and on YouTube. get_captions: returns the captions of the
        video as LRC, either those written by people (False) or YouTube's automatic ones (True).
        """
        versions: list[Record] = []  # of this song, in any length
        others: list[Names] = []  # what LRCLIB finds, but isn't this song
        best: Record | None = None
        silent: list[str] = []  # who didn't answer
        try:
            for name, found, not_it in self._ask_lrclib(names, seconds):
                versions += found
                others += not_it
                fitting = [v for v in found if _is_in_time(v, seconds) and is_same_version(v.title, name.title)]
                candidate = min(fitting, key=lambda version: _misfit(version, name, seconds), default=None)
                best = best or candidate
                if candidate and not _is_in_other_letters(candidate.synced, name.title):
                    best = candidate
                    break
        except LrclibError as error:
            log.warning("Couldn't ask LRCLIB for %s: %s", names[0], error)
            silent.append("LRCLIB")
        if best:
            return Lyrics(Kind.LRCLIB, best.synced, _describe(best, seconds))

        for by_machine in [False, True] if automatic else [False]:
            try:
                text = get_captions(by_machine)
            except TrackError as error:
                log.warning("Couldn't get the captions for %s: %s | %s", names[0], error.message, error.detail)
                silent.append("YouTube")
                break
            # YouTube sometimes takes a Japanese song for an English one. Then these are a translation.
            if text and not any(_is_in_other_letters(text, f"{name.title} {name.artist}") for name in names):
                source = "YouTube’s automatic captions, so expect mistakes" if by_machine else "the video’s captions"
                note = f"From {source}, because LRCLIB didn’t answer." if silent else f"From {source}."
                return Lyrics(Kind.YOUTUBE, text, note)

        if "instrumental" in names[0].title.casefold():
            return Lyrics(Kind.NONE, note="This is an instrumental version, going by its title.")
        words = _words_from_lrclib(versions, names[0], seconds)
        if not words and any(version.instrumental for version in versions):
            return Lyrics(Kind.NONE, note="LRCLIB lists this song as instrumental.")
        return self._ask_websites(names, seconds, others, silent, words)

    def look_again(self) -> None:
        """Ask everyone the next time, also the websites that didn't answer before."""
        for website in self._websites.values():
            website.end_break()

    def _ask_lrclib(self, names: list[Names], seconds: float) -> Iterator[tuple[Names, list[Record], list[Names]]]:
        """Versions of the song, from one request after the other for as long as the caller wants more.

        They come with the name that was looked for, and with other songs that LRCLIB found for it.
        """
        guesses = list(dict.fromkeys(reading for name in names for reading in readings(name)))
        asked: set[Names] = set()
        for name in guesses:
            for query in [name, *essentials(name)]:
                if query not in asked:
                    asked.add(query)
                    version = self._lrclib.get(query.title, query.artist, seconds)
                    yield name, [version] if version else [], []

        # LRCLIB may still have it with times: under a slightly different name, in another length, or because
        # the answer above was a version that only has the words.
        asked.clear()
        for name in guesses:
            for song in essentials(name):
                if song not in asked:
                    asked.add(song)
                    for query in (
                        {"track_name": song.title, "artist_name": song.artist},
                        {"q": f"{song.title} {song.artist}"},
                    ):
                        found = self._lrclib.search(**query)
                        same = _versions(found, name)
                        yield name, same, [Names(other.title, other.artist) for other in found if other not in same]

    def _ask_websites(
        self, names: list[Names], seconds: float, others: list[Names], silent: list[str], words: Lyrics | None
    ) -> Lyrics:
        """Lyrics with times from the first website that has them. Otherwise the words, if anybody has those.

        words: what LRCLIB has. If there is nothing at all, the note says who didn't answer.
        """
        # Where a title can be read in two ways, the second one is only offered with good reason.
        guesses = list(dict.fromkeys(guess for name in names for guess in reversed(readings(name))))
        for kind, website in self._websites.items():
            if words and not website.has_times:
                continue
            try:
                found = website.find(guesses, seconds, others)
            except WebsiteError as error:
                log.warning("Couldn't ask %s for %s: %s", website.name, names[0], error)
                silent.append(website.name)
                continue
            if found and found.synced:
                return Lyrics(_WITH_TIMES[kind], found.text, found.note)
            if found and not words:
                words = Lyrics(kind, found.text, found.note)
        if words:
            better = f" {_list(silent)}, which may have times for it, didn’t answer." if silent else ""
            return Lyrics(words.kind, words.text, words.note + better)

        if not silent:
            note = "The lyrics websites don’t have this song, and YouTube has no captions known to be in its language."
        elif len(silent) < 2 + len(self._websites):  # with LRCLIB and YouTube
            note = f"{_list(silent)} didn’t answer. The others don’t have this song. Tap Search to try again."
        else:
            note = f"{_list(silent)} didn’t answer. Tap Search to try again."
        return Lyrics(Kind.NONE, note=note)


def _versions(found: list[Record], name: Names) -> list[Record]:
    """Those that are the song with this name."""
    return [song for song in found if is_same_song(Names(song.title, song.artist), name)]


def _words_from_lrclib(versions: list[Record], name: Names, seconds: float) -> Lyrics | None:
    """The words are the same in every version, so they are better than nothing."""
    # Some have times even where LRCLIB promises plain words. They belong to another version, so they go.
    texts = {version: clean_words(version.plain or version.synced) for version in versions}
    with_words = {version: words for version, words in texts.items() if are_lyrics(words)}
    if not with_words:
        return None
    best = min(with_words, key=lambda version: _misfit(version, name, seconds))
    if any(version.synced for version in versions):
        note = f"LRCLIB only has times for other versions of this song. They don’t fit this one ({_clock(seconds)})."
    else:
        note = "LRCLIB has the words of this song, but no times."
    return Lyrics(Kind.PLAIN, with_words[best], note)


def _is_in_time(version: Record, seconds: float) -> bool:
    lines = timed_lines(version.synced)
    if len(lines) < 2 or abs(version.seconds - seconds) > _LARGEST_DIFFERENCE:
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


def _list(names: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(names[:-1]), names[-1]]))


def _clock(seconds: float) -> str:
    return f"{round(seconds) // 60}:{round(seconds) % 60:02}"
