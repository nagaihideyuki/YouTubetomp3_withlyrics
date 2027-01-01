"""Finding lyrics: the right song, in the right length, from the best source."""

import http.client
import json
import time

import pytest

from converter import lrclib
from converter.downloader import TrackError
from converter.lrclib import Lrclib, LrclibError
from converter.lyrics import Kind, LyricsFinder
from converter.names import Names
from converter.websites import KuGou, LyricsOvh, NetEase

from .fake_youtube import lyrics

TIMES = "[00:01.00]The first line\n[00:02.00]The second line"
ASIAN = "[00:01.00]一行目\n[00:02.00]二行目"
WORDS = "The first line of the song\nThe second line of the song"
SYNCED = "[00:01.00]The first line of the song\n[00:02.00]The second line of the song"


def timed(words: str) -> str:
    return f"[00:01.00]{words}\n[00:02.00]{words} again"


@pytest.fixture
def client(youtube) -> Lrclib:
    client = Lrclib("9.9")
    client.address = youtube.url
    return client


@pytest.fixture
def find(client, youtube):
    """Look for a song. LRCLIB has these versions of it."""

    def find(title, artist, seconds, *versions, captions=None, also_called=None, automatic=False):
        youtube.lyrics = list(versions)

        def get_captions(by_machine: bool) -> str:
            if captions is None:
                raise TrackError("YouTube refused")
            return captions[by_machine]

        names = [Names(title, artist), *([Names(*also_called)] if also_called else [])]
        websites = {Kind.NETEASE: NetEase("9.9"), Kind.KUGOU: KuGou("9.9"), Kind.OVH: LyricsOvh("9.9")}
        for kind, website in websites.items():
            website.address = website.lyrics_address = f"{youtube.url}/{kind}"
        return LyricsFinder(client, websites).find(names, seconds, get_captions, automatic)

    return find


def questions(youtube) -> list[str]:
    return [what for _, what, _, _ in youtube.lyrics_requests]


# --- Which version ------------------------------------------------------------------


def test_the_first_answer_is_enough(find, youtube):
    found = find("Song", "Singer", 200.4, lyrics("Song", "Singer", TIMES, seconds=201))
    assert (found.kind, found.text) == (Kind.LRCLIB, TIMES)
    assert found.note == "LRCLIB lists it as “Song” by Singer, 3:21."
    [(_, what, query, _)] = youtube.lyrics_requests
    assert (what, query) == ("get", {"track_name": "Song", "artist_name": "Singer", "duration": "200"})


def test_otherwise_the_closest_length_wins(find, youtube):
    found = find(
        "Song",
        "Singer",
        200,
        lyrics("Song", "Singer", timed("far"), seconds=205),
        lyrics("Song", "Singer", timed("close"), seconds=197),
        lyrics("Song", "Singer", plain=WORDS, seconds=200.5),
        lyrics("Song", "Singer", timed("other length"), seconds=206),
    )
    assert (found.kind, found.text) == (Kind.LRCLIB, timed("close"))
    assert found.note.endswith("This MP3 is 3 seconds longer, so check the timing.")
    assert questions(youtube) == ["get", "search"]


@pytest.mark.parametrize(("title", "artist"), [("Song (feat. Guest)", "Singer"), ("Song", "Singer & Guest")])
def test_exact_names_win_over_similar_ones(find, title, artist):
    found = find(
        "Song",
        "Singer",
        200,
        lyrics(title, artist, timed("with a guest"), seconds=203),
        lyrics("Song", "Singer", timed("alone"), seconds=204),
    )
    assert found.text == timed("alone")


@pytest.mark.parametrize(
    "version",
    [
        lyrics("Song", "Singer", TIMES, seconds=210),
        lyrics("Song (Live)", "Singer", TIMES, seconds=200),
        lyrics("Song", "Singer", TIMES + "\n[04:00.00]long after the end", seconds=200),
    ],
)
def test_times_that_cannot_fit_are_left_out(find, version):
    found = find("Song", "Singer", 200, version)
    assert (found.kind, found.text.splitlines()[:2]) == (Kind.PLAIN, ["The first line", "The second line"])
    assert "don’t fit this one (3:20)" in found.note


def test_a_live_recording_gets_live_lyrics(find):
    studio = lyrics("Song", "Singer", timed("studio"), seconds=200)
    live = lyrics("Song (Live)", "Singer", timed("live"), seconds=203)
    assert find("Song (Live in Tokyo)", "Singer", 200, studio, live).text == timed("live")


def test_japanese_songs_get_japanese_lyrics(find):
    transcribed = lyrics("歌", "歌手", timed("ichigyoume"), seconds=200)
    original = lyrics("歌", "歌手", ASIAN, seconds=203)
    assert find("歌", "歌手", 200, transcribed, original).text == ASIAN
    assert find("歌", "歌手", 200, transcribed).text == timed("ichigyoume")


@pytest.mark.parametrize(
    ("title", "artist", "listed_title", "listed_artist"),
    [
        ("Song ft. Guest", "Singer", "Song", "Singer"),
        ("Song (Official Video) [4K]", "Singer", "Song", "Singer"),
        ("Singer - Song", "Singer", "Song", "Singer"),
        ("Song", "RickAstley", "Song", "Rick Astley"),
        ("BTS (방탄소년단) 'Song' Official MV", "HYBE LABELS", "Song", "BTS"),
        ("歌(Uta)", "歌手(Kashu)", "Uta", "Kashu"),
        ("歌(Uta)", "歌手(Kashu)", "歌", "歌手"),
        ("歌手 Kashu【歌 Uta】", "歌手 Kashu", "歌", "歌手"),
        ("【歌手】歌", "歌手", "歌", "歌手"),
        ("Singer", "Song", "Song", "Singer"),  # uploaded as "Song - Singer"
    ],
)
def test_names_on_youtube_and_on_lrclib_differ(find, title, artist, listed_title, listed_artist):
    asian = listed_title == "歌"
    found = find(title, artist, 200, lyrics(listed_title, listed_artist, ASIAN if asian else TIMES, seconds=200))
    assert found.kind == Kind.LRCLIB


@pytest.mark.parametrize(
    ("title", "artist"),
    [("Song", "Somebody Else"), ("Song 2", "Singer"), ("Songs", "Singer"), ("Song", "Karaoke Channel")],
)
def test_another_song_is_never_taken(find, title, artist):
    found = find("Song", "Singer", 200, lyrics(title, artist, TIMES, "One", seconds=200))
    assert (found.kind, found.text) == (Kind.NONE, "")
    assert "don’t have this song" in found.note


def test_the_users_names_come_first_and_youtubes_after(find):
    mine = lyrics("Mine", "Me", timed("mine"), seconds=200)
    theirs = lyrics("Theirs", "Them", timed("theirs"), seconds=200)
    assert find("Mine", "Me", 200, mine, theirs, also_called=("Theirs", "Them")).text == timed("mine")
    assert find("Typo", "Me", 200, mine, theirs, also_called=("Theirs", "Them")).text == timed("theirs")


def test_instrumental(find, youtube):
    found = find("Song", "Singer", 200, lyrics("Song", "Singer", seconds=200, instrumental=True))
    assert (found.kind, found.note) == (Kind.NONE, "LRCLIB lists this song as instrumental.")
    # An instrumental version of a song with words doesn't get them either.
    found = find("Song (Instrumental)", "Singer", 200, lyrics("Song", "Singer", TIMES, "One", seconds=200))
    assert (found.kind, found.note) == (Kind.NONE, "This is an instrumental version, going by its title.")
    assert youtube.website_requests == []  # the other websites would only have the words of another version


# --- Captions and plain words -----------------------------------------------------------


def test_captions_are_second_choice_and_plain_words_third(find):
    synced, plain = lyrics("Song", "Singer", TIMES, seconds=200), lyrics("Song", "Singer", plain=WORDS, seconds=200)
    written = ("[00:01.00]caption", "")
    assert find("Song", "Singer", 200, synced, captions=written).kind == Kind.LRCLIB
    assert find("Song", "Singer", 200, plain, captions=written).kind == Kind.YOUTUBE
    assert find("Song", "Singer", 200, plain, captions=("", "")).kind == Kind.PLAIN
    assert find("Song", "Singer", 200, plain, captions=None).kind == Kind.PLAIN  # YouTube refused
    assert find("Song", "Singer", 200, captions=("", "")).kind == Kind.NONE


def test_plain_words_from_lrclib_never_have_times(find):
    """Some of them do on LRCLIB. A player would scroll through the song by them, at the wrong speed."""
    plain = "The first one is missing\n[00:02.00]Two\n[00:03.00]Three"
    found = find("Song", "Singer", 200, lyrics("Song", "Singer", TIMES, plain, seconds=250))
    assert (found.kind, found.text) == (Kind.PLAIN, "The first one is missing\nTwo\nThree")


@pytest.mark.parametrize("plain", ["", "[Instrumental]", "No lyrics found", "sha256:a681305ff19a71b95e63dab8752659a"])
def test_what_is_no_lyrics_on_lrclib_either(find, youtube, plain):
    """Anyone can add to LRCLIB, so it also has notices and junk."""
    junk = lyrics("Song", "Singer", "[00:05.22]sha256:a681305ff19a71b95e63dab8752659afc5ba7aa9", plain, seconds=200)
    assert find("Song", "Singer", 200, junk).kind == Kind.NONE
    assert find("Song", "Singer", 200, junk, lyrics("Song", "Singer", TIMES, seconds=203)).kind == Kind.LRCLIB
    youtube.websites["ovh"] = [lyrics("Song", "Singer", plain=WORDS)]
    assert find("Song", "Singer", 200, junk).kind == Kind.OVH


# --- Other websites -------------------------------------------------------------------


def test_other_websites_are_the_last_choice(find, youtube):
    youtube.websites = {
        "netease": [lyrics("Song", "Singer", f"[00:01.00]{WORDS} from NetEase", seconds=200)],
        "kugou": [lyrics("Song", "Singer", f"[00:01.00]{WORDS} from KuGou", seconds=200)],
        "ovh": [lyrics("Song", "Singer", plain=WORDS + " from ovh")],
    }
    captions = ("[00:01.00]caption", "")
    assert find("Song", "Singer", 200, lyrics("Song", "Singer", TIMES, seconds=200)).kind == Kind.LRCLIB
    assert find("Song", "Singer", 200, captions=captions).kind == Kind.YOUTUBE
    assert youtube.website_requests == []

    for kind, source in [(Kind.NETEASE, "NetEase"), (Kind.KUGOU, "KuGou"), (Kind.OVH, "ovh")]:
        found = find("Song", "Singer", 200, captions=("", ""))
        assert (found.kind, found.text) == (kind, f"{WORDS} from {source}")
        youtube.websites[kind] = []
    assert find("Song", "Singer", 200, captions=("", "")).kind == Kind.NONE


@pytest.mark.parametrize(
    ("lrclib", "netease", "kugou", "kind"),
    [
        (WORDS, SYNCED, SYNCED, Kind.NETEASE_SYNCED),
        (WORDS, WORDS, SYNCED, Kind.KUGOU_SYNCED),
        (WORDS, WORDS, WORDS, Kind.PLAIN),
        ("", SYNCED, SYNCED, Kind.NETEASE_SYNCED),
        ("", WORDS, SYNCED, Kind.KUGOU_SYNCED),
        ("", "", SYNCED, Kind.KUGOU_SYNCED),
        ("", WORDS, WORDS, Kind.NETEASE),
        ("", "", WORDS, Kind.KUGOU),
    ],
)
def test_words_without_times_are_only_taken_if_nobody_has_times(find, youtube, lrclib, netease, kugou, kind):
    youtube.websites = {
        "netease": [lyrics("Song", "Singer", netease, seconds=200)],
        "kugou": [lyrics("Song", "Singer", kugou, seconds=200)],
        "ovh": [lyrics("Song", "Singer", plain=WORDS)],
    }
    found = find("Song", "Singer", 200, lyrics("Song", "Singer", plain=lrclib, seconds=200), captions=("", ""))
    assert (found.kind, found.text) == (kind, SYNCED if kind.endswith("synced") else WORDS)
    asked = list(dict.fromkeys(website for _, website, _, _ in youtube.website_requests))
    assert asked == (["netease"] if kind == Kind.NETEASE_SYNCED else ["netease", "kugou"])  # lyrics.ovh never has times


@pytest.mark.parametrize("similar", [("Square Song", "Singer"), ("Song", "Singer Kim")])
def test_songs_with_similar_names_are_not_taken_from_ovh(find, youtube, similar):
    """It answers with any song whose names contain the wanted ones, from LRCLIB or NetEase."""
    youtube.websites["ovh"] = [lyrics("Song", "Singer", plain=WORDS)]
    assert find("Song", "Singer", 200, captions=("", "")).kind == Kind.OVH
    other = lyrics(*similar, TIMES, WORDS, seconds=200)
    assert find("Song", "Singer", 200, other, captions=("", "")).kind == Kind.NONE
    for service in ("netease", "kugou"):
        youtube.websites[service] = [other]
        assert find("Song", "Singer", 200, captions=("", "")).kind == Kind.NONE
        youtube.websites[service] = [{**other, "artistName": "Somebody Else"}]
        assert find("Song", "Singer", 200, captions=("", "")).kind == Kind.OVH


def test_a_name_in_quotes_is_looked_for_first(find, youtube):
    find("BTS (방탄소년단) 'Song' Official MV", "HYBE LABELS", 200)
    assert [path for _, website, path, _ in youtube.website_requests if website == "ovh"] == ["v1/BTS/Song"]


@pytest.mark.parametrize(
    ("refusal", "captions", "trouble", "note"),
    [
        (
            None,
            ("", ""),
            [],
            "The lyrics websites don’t have this song, and YouTube has no captions known to be in its language.",
        ),
        (None, None, [], "YouTube didn’t answer. The others don’t have this song. Tap Search to try again."),
        (
            None,
            ("", ""),
            ["ovh", "netease", "kugou"],
            "NetEase, KuGou and lyrics.ovh didn’t answer. The others don’t have this song. Tap Search to try again.",
        ),
        (
            (500, {}),
            None,
            ["ovh", "netease", "kugou"],
            "LRCLIB, YouTube, NetEase, KuGou and lyrics.ovh didn’t answer. Tap Search to try again.",
        ),
    ],
)
def test_none_is_not_the_same_as_no_answer(find, youtube, refusal, captions, trouble, note):
    youtube.lyrics_refusal = refusal
    youtube.website_trouble = dict.fromkeys(trouble, "refuses")
    found = find("Song", "Singer", 200, captions=captions)
    assert (found.kind, found.note) == (Kind.NONE, note)


def test_the_note_says_if_there_may_be_better_ones(find, youtube):
    youtube.websites["ovh"] = [lyrics("Song", "Singer", plain=WORDS)]
    youtube.website_trouble["netease"] = "refuses"  # that is no reason to stop
    found = find("Song", "Singer", 200, captions=("", ""))
    assert found.kind == Kind.OVH
    assert found.note.endswith("so check the words. NetEase, which may have times for it, didn’t answer.")
    found = find("Song", "Singer", 200, lyrics("Song", "Singer", plain=WORDS, seconds=200), captions=("", ""))
    assert (found.kind, found.note) == (
        Kind.PLAIN,
        "LRCLIB has the words of this song, but no times. NetEase, which may have times for it, didn’t answer.",
    )
    youtube.lyrics_refusal = (500, {})
    found = find("Song", "Singer", 200, captions=("", ""))
    assert found.note.endswith("so check the words. LRCLIB and NetEase, which may have times for it, didn’t answer.")
    youtube.websites["kugou"] = [lyrics("Song", "Singer", SYNCED, seconds=200)]
    assert find("Song", "Singer", 200, captions=("", "")).note == "KuGou lists it as “Song” by Singer."


def test_automatic_captions_only_if_wanted(find):
    captions = ("", "[00:01.00]heard by a machine")
    assert find("Song", "Singer", 200, captions=captions).kind == Kind.NONE
    found = find("Song", "Singer", 200, captions=captions, automatic=True)
    assert (found.kind, found.text) == (Kind.YOUTUBE, captions[True])
    assert "expect mistakes" in found.note
    assert find("Song", "Singer", 200, captions=("[00:01.00]written", "x"), automatic=True).text == "[00:01.00]written"


def test_a_translation_is_no_lyrics(find):
    assert find("Lemon", "米津玄師", 200, captions=("[00:01.00]In English", "")).kind == Kind.NONE
    assert find("Lemon", "米津玄師", 200, captions=("[00:01.00]日本語", "")).kind == Kind.YOUTUBE


# --- Asking LRCLIB -------------------------------------------------------------------


def test_requests_say_who_asks_and_keep_a_pause(find, youtube, monkeypatch):
    monkeypatch.setattr(lrclib, "_PAUSE_SECONDS", 0.3)
    for _ in range(2):
        find("Song", "Singer", 200)
    times, _, _, agents = zip(*youtube.lyrics_requests, strict=True)
    assert len(times) == 6
    assert min(after - before for before, after in zip(times, times[1:], strict=False)) >= 0.29
    assert set(agents) == {"YT-to-MP3/9.9 (personal Android app)"}


@pytest.mark.parametrize("refusal", [(500, {}), (429, {"Retry-After": "120"}), (503, {"Retry-After": "soon"})])
def test_lrclib_is_out_of_order(find, youtube, refusal):
    youtube.lyrics_refusal = refusal
    found = find("Song", "Singer", 200, lyrics("Song", "Singer", TIMES, seconds=200))
    assert (found.kind, found.note[:33]) == (Kind.NONE, "LRCLIB and YouTube didn’t answer.")
    found = find("Song", "Singer", 200, captions=("[00:01.00]caption", ""))
    assert (found.kind, found.note) == (Kind.YOUTUBE, "From the video’s captions, because LRCLIB didn’t answer.")


def test_a_long_break_is_respected(client, youtube):
    youtube.lyrics_refusal = (429, {"Retry-After": "120"})
    for _ in range(3):
        with pytest.raises(LrclibError):
            client.get("Song", "Singer", 200)
    assert len(youtube.lyrics_requests) == 1


def test_a_short_break_is_waited_out(client, youtube, monkeypatch):
    youtube.lyrics = [lyrics("Song", "Singer", TIMES, seconds=200)]
    youtube.lyrics_refusal = (429, {"Retry-After": "1"})

    def sleep(seconds: float) -> None:
        if seconds:
            assert 0.9 < seconds < 1.4
            youtube.lyrics_refusal = None
            real_sleep(seconds)

    real_sleep = time.sleep
    monkeypatch.setattr(lrclib.time, "sleep", sleep)
    assert client.get("Song", "Singer", 200).synced == TIMES
    [first, second] = youtube.lyrics_requests
    assert second[0] - first[0] >= 1


def test_nonsense_and_silence_are_errors_too(client, youtube, monkeypatch):
    monkeypatch.setattr(lrclib, "_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(youtube, "_answer_about_lyrics", lambda *_: "not what was asked for")
    assert client.get("Song", "Singer", 200) is None
    monkeypatch.setattr(json, "load", lambda _: json.loads("<html>"))
    with pytest.raises(LrclibError):
        client.get("Song", "Singer", 200)
    monkeypatch.setattr(json, "load", lambda _: (_ for _ in ()).throw(http.client.IncompleteRead(b"[")))
    with pytest.raises(LrclibError):
        client.get("Song", "Singer", 200)
    monkeypatch.undo()
    client.address = "http://127.0.0.1:9"
    with pytest.raises(LrclibError):
        client.get("Song", "Singer", 200)
