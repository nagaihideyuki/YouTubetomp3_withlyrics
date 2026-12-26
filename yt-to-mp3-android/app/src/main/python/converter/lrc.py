"""LRC, the usual text format for timed lyrics: "[00:18.83]We're no strangers to love"."""

from __future__ import annotations

import codecs
import re

from charset_normalizer import from_bytes

from .errors import UserError

_TIME = r"(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?"
_STAMP = re.compile(rf"\[{_TIME}\]")
# Some files also time each word: "[00:12.00]<00:12.00>We're <00:12.40>no".
_WORD_STAMP = re.compile(rf"[<\[]{_TIME}[>\]]")
# Shifts all times, in milliseconds. A positive number makes the lyrics appear earlier.
_OFFSET = re.compile(r"^\s*\[offset:\s*([+-]?\d{1,7})\s*\]\s*", re.I | re.M)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\ufeff]")

# How lyrics files from Japan, China, Taiwan, Korea, the West and Russia were saved before UTF-8. Not cp949,
# the wider Korean one: it can read Japanese files too, as rare Korean letters.
_OLDER_ENCODINGS = ["cp932", "gb18030", "big5", "euc_kr", "cp1252", "cp1251"]


def timed_lines(text: str) -> list[tuple[int, str]]:
    """Each line with its time in milliseconds, in order. Empty if the lyrics have no times."""
    lines = []
    for line in text.splitlines():
        rest = line.strip()
        times = []
        while match := _STAMP.match(rest):  # a chorus can have several: "[00:43.10][01:25.60]Never gonna…"
            times.append(_milliseconds(match))
            rest = rest[match.end() :].lstrip()
        words = " ".join(_WORD_STAMP.sub("", rest).split())
        lines += [(time, words) for time in times]
    return sorted(lines, key=lambda line: line[0])


def words_only(text: str) -> str:
    """The lyrics without their times."""
    return "\n".join(words for _, words in timed_lines(text)).strip() if timed_lines(text) else text


def stamp(milliseconds: int) -> str:
    hundredths = round(milliseconds / 10)
    return f"[{hundredths // 6000:02}:{hundredths // 100 % 60:02}.{hundredths % 100:02}]"


def tidy(text: str) -> str:
    """The same lyrics, without what doesn't belong into a tag: Windows line ends and invisible characters.

    Not every player knows an offset either. So the times themselves are changed instead.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8", errors="ignore").decode("utf-8")
    text = _CONTROL.sub("", text)
    if match := _OFFSET.search(text):
        offset = int(match[1])

        def move(time: re.Match[str]) -> str:
            return time[0][0] + stamp(max(0, _milliseconds(time) - offset))[1:-1] + time[0][-1]

        text = _WORD_STAMP.sub(move, _OFFSET.sub("", text))
    return text.strip()


def _milliseconds(time: re.Match[str]) -> int:
    minutes, seconds, fraction = time.groups(default="0")
    return int(minutes) * 60_000 + int(seconds) * 1000 + int(fraction.ljust(3, "0"))


def decode(data: bytes) -> str:
    """The text of a lyrics file. Many older ones from Asia aren't in UTF-8."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return tidy(data.decode("utf-16", errors="replace"))
    if b"\0" in data:
        raise UserError("That isn’t a text file. Choose a .lrc or .txt file.")
    try:
        return tidy(data.decode("utf-8"))
    except UnicodeDecodeError:
        guess = from_bytes(data, cp_isolation=_OLDER_ENCODINGS).best()
        if not guess:
            raise UserError("Couldn’t read the text in that file. Save it as UTF-8 and try again.") from None
        return tidy(str(guess))
