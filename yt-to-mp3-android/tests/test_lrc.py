import codecs

import pytest

from converter.errors import UserError
from converter.lrc import decode, stamp, tidy, timed_lines, words_only


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("[00:18.83]One\n[00:22.82] Two ", [(18_830, "One"), (22_820, "Two")]),
        ("[00:01.5]a\n[00:02.123]b\n[00:03]c\n[00:04:50]d", [(1500, "a"), (2123, "b"), (3000, "c"), (4500, "d")]),
        ("[100:00.00]Long mix", [(6_000_000, "Long mix")]),
        ("[ti:Title]\n[ar:Artist]\n[length: 03:20]\n\n[00:01.00]One\nno time", [(1000, "One")]),
        ("[00:05.00]\n[00:01.00]One", [(1000, "One"), (5000, "")]),  # in order, and empty lines count
        ("[00:43.10][01:25.60] Chorus\n[01:00.00]Verse", [(43_100, "Chorus"), (60_000, "Verse"), (85_600, "Chorus")]),
        ("[00:01.00]<00:01.00>Word <00:01.40>by <00:01.90>word", [(1000, "Word by word")]),
        ("[00:01.00][Chorus] (Ooh)", [(1000, "[Chorus] (Ooh)")]),
        ("[00:01.00]夜に駆ける\r\n[00:02.00]둘", [(1000, "夜に駆ける"), (2000, "둘")]),
        ("Only words\nin two lines", []),
        ("", []),
    ],
)
def test_timed_lines(text, lines):
    assert timed_lines(text) == lines


@pytest.mark.parametrize(
    ("milliseconds", "text"),
    [(0, "[00:00.00]"), (18_830, "[00:18.83]"), (59_996, "[01:00.00]"), (3_600_000, "[60:00.00]")],
)
def test_stamp(milliseconds, text):
    assert stamp(milliseconds) == text


def test_words_only():
    assert words_only("[ti:Title]\n[00:01.00]One\n[00:02.00]\n[00:03.00]Two\n[00:04.00]") == "One\n\nTwo"
    assert words_only("Already\nplain") == "Already\nplain"


def test_tidy_keeps_the_text_but_not_what_breaks_players():
    assert tidy("\ufeff[00:01.00]One\r\n[00:02.00]\x00Two\r\n\r\n") == "[00:01.00]One\n[00:02.00]Two"
    assert tidy("half a character: \ud83c.") == "half a character: ."  # couldn't be written as UTF-8


@pytest.mark.parametrize(
    ("text", "moved"),
    [
        ("[offset:+500]\n[00:00.20]a\n[00:02.00]b", "[00:00.00]a\n[00:01.50]b"),
        ("[ti:Song]\n[offset: -1500]\r\n\r\n[00:58.75][01:02]b", "[ti:Song]\n[01:00.25][01:03.50]b"),
        ("[00:01.00]<00:01.00>One <00:01.40>by one\n[OFFSET:-100]", "[00:01.10]<00:01.10>One <00:01.50>by one"),
        ("[offset:0]\n[00:01.00]a", "[00:01.00]a"),
        ("[offset:]\n[00:01.00]a", "[offset:]\n[00:01.00]a"),
    ],
)
def test_tidy_applies_an_offset(text, moved):
    assert tidy(text) == moved


SONG = "\n".join(f"[00:{second:02}.00]{{}}" for second in range(10, 20))
JAPANESE = SONG.format(*["沈むように溶けてゆく空に", "二人だけの夜が広がる"] * 5)
CHINESE = SONG.format(*["风到这里就是黏住过客", "雨到了这里缠成线"] * 5)
TAIWANESE = SONG.format(*["風到這裡就是黏住過客", "雨到了這裡纏成線"] * 5)
KOREAN = SONG.format(*["지금 하늘 구름 색은", "저 태양 빨간빛 네 볼 같아"] * 5)
FRENCH = SONG.format(*["Où est passé l’été ?", "Ça y est, déjà la forêt brûlée"] * 5)


@pytest.mark.parametrize(
    ("data", "text"),
    [
        (JAPANESE.encode(), JAPANESE),
        (codecs.BOM_UTF8 + JAPANESE.encode(), JAPANESE),
        (JAPANESE.encode("utf-16"), JAPANESE),
        (JAPANESE.encode("cp932"), JAPANESE),
        (CHINESE.encode("gb18030"), CHINESE),
        (TAIWANESE.encode("big5"), TAIWANESE),
        (KOREAN.encode("euc_kr"), KOREAN),
        (FRENCH.encode("cp1252"), FRENCH),
        (b"", ""),
    ],
)
def test_decode(data, text):
    assert decode(data) == text


def test_decode_refuses_what_is_not_text():
    with pytest.raises(UserError, match="isn’t a text file"):
        decode(b"ID3\x04\x00\x00\x00\x00\x0f\x76" + bytes(1000))
