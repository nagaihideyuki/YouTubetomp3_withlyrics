import pytest

from converter.captions import own_captions, to_lrc


def tracks(name: str) -> list[dict[str, str]]:
    return [{"ext": "vtt", "url": f"{name}.vtt"}, {"ext": "json3", "url": name}]


@pytest.mark.parametrize(
    ("language", "written", "automatic", "expected"),
    [
        ("en", ["de-DE", "en", "ja"], ["en-orig", "en", "fr"], ("en", "en-orig")),
        ("en-US", ["de", "en-GB"], [], ("en-GB", "")),
        ("en", ["en-nP7-2PuUl7o"], [], ("en-nP7-2PuUl7o", "")),
        # Only translations. YouTube took this Japanese song for an Indonesian one.
        ("id", ["en", "ko", "zh-Hans"], ["id-orig", "id"], ("", "id-orig")),
        ("ja", ["en"], ["ja-orig"], ("", "ja-orig")),
        # YouTube didn't recognise the language.
        (None, ["en"], [], ("en", "")),
        (None, ["en", "ja"], [], ("", "")),
        (None, ["en", "ja"], ["ja-orig", "ja"], ("ja", "ja-orig")),
        (None, ["live_chat"], [], ("", "")),
        (None, [], [], ("", "")),
    ],
)
def test_only_the_language_of_the_song_counts(language, written, automatic, expected):
    raw = {
        "language": language,
        "subtitles": {name: tracks(name) for name in written},
        "automatic_captions": {name: tracks(name) for name in automatic},
    }
    assert own_captions(raw) == expected


def test_videos_without_any_captions():
    assert own_captions({}) == ("", "")
    assert own_captions({"subtitles": None, "automatic_captions": None, "language": "en"}) == ("", "")


def event(start: int, length: int, *words: str) -> dict:
    return {"tStartMs": start, "dDurationMs": length, "segs": [{"utf8": word} for word in words]}


def test_to_lrc():
    captions = {
        "events": [
            event(500, 9000, "[♪♪♪]"),
            event(18_640, 3240, "♪ The first line ♪"),
            event(22_640, 4000, "The second line\n", "in two parts"),
            event(22_700, 4000, "The second line\nin two parts"),  # its shadow
            {"tStartMs": 26_000, "dDurationMs": 5000, "id": 1},  # only describes a position on the screen
            event(26_640, 1000, "(ooh)"),
            event(40_000, 2000, "[MUSIC]"),
            event(50_000, 2000, "After a pause"),
            event(52_000, 2000, "  "),
            event(52_000, 2000, "The last line"),
        ]
    }
    assert to_lrc(captions).splitlines() == [
        "[00:18.64]The first line",
        "[00:22.64]The second line in two parts",
        "[00:26.64](ooh)",
        "[00:27.64]",
        "[00:50.00]After a pause",
        "[00:52.00]The last line",
    ]


def test_automatic_captions():
    """They come word by word, with line breaks as events of their own."""
    captions = {"events": [{"tStartMs": 0, "dDurationMs": 60_000, "id": 1, "wpWinPosId": 1}]}
    for number in range(6):
        words = [{"utf8": "words"}, {"utf8": " of", "tOffsetMs": 300}, {"utf8": f" line {number}", "tOffsetMs": 600}]
        captions["events"] += [
            {"tStartMs": 3000 * number, "dDurationMs": 5000, "segs": words},
            {"tStartMs": 3000 * number + 2000, "dDurationMs": 3000, "aAppend": 1, "segs": [{"utf8": "\n"}]},
        ]
    assert to_lrc(captions).splitlines() == [f"[00:{3 * number:02}.00]words of line {number}" for number in range(6)]


@pytest.mark.parametrize("captions", [{}, {"events": []}, {"events": [event(0, 1000, "Thanks for watching!")] * 3}])
def test_a_greeting_is_no_lyrics(captions):
    assert to_lrc(captions) == ""
