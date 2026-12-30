"""Asking other websites for the words of a song: the right one, in time, and without bothering them."""

import time

import pytest

from converter import websites
from converter.names import Names
from converter.websites import LyricsOvh, NetEase, WebsiteError

from .fake_youtube import lyrics

WORDS = "The first line of the song\nThe second line of the song"
ASIAN = "一行目の歌詞はここにあります\n二行目の歌詞はここにあります"
TIMED = "[00:00.00] 作词 : Writer\n[00:00.50] 作曲 : Composer\n" + "\n".join(
    f"[00:01.00]{line}" for line in WORDS.split("\n")
)


@pytest.fixture
def ovh(youtube) -> LyricsOvh:
    website = LyricsOvh("9.9")
    website.address = f"{youtube.url}/ovh"
    return website


@pytest.fixture
def netease(youtube) -> NetEase:
    website = NetEase("9.9")
    website.address = f"{youtube.url}/netease"
    return website


def requests(youtube) -> list[str]:
    return [path for _, _, path, _ in youtube.website_requests]


# --- lyrics.ovh -----------------------------------------------------------------------


def test_ovh(ovh, youtube):
    youtube.websites["ovh"] = [lyrics("Song", "Singer", plain=WORDS.replace("\n", "\r\n\r\n\r\n") + "7Embed")]
    found = ovh.find([Names("Song (Live) [feat. Guest]", "Singer & Friend")], 200)
    assert found.text == WORDS.replace("\n", "\n\n")
    assert found.note == "From lyrics.ovh. It doesn’t say which song it found, so check the words."
    assert requests(youtube) == ["v1/Singer/Song"]
    assert youtube.website_requests[0][3] == "YT-to-MP3/9.9 (personal Android app)"


def test_names_of_any_language_reach_ovh_unharmed(ovh, youtube):
    names = [("夜に駆ける", "ずっと真夜中でいいのに。"), ("Why? #1 50% + more", "AC/DC"), ("Группа крови", "Кино")]
    youtube.websites["ovh"] = [lyrics(title, artist, plain=WORDS + title) for title, artist in names]
    for title, artist in names[1:2]:
        assert title in ovh.find([Names(title, artist)], 200).text
    assert requests(youtube) == ["v1/AC%2FDC/Why%3F%20%231%2050%25%20%2B%20more"]
    for title, artist in (names[0], names[2]):
        youtube.websites["ovh"] = [lyrics(title, artist, plain=ASIAN)]
        assert ovh.find([Names(title, artist)], 200).text == ASIAN


def test_a_song_with_two_names_is_looked_for_with_both(ovh, youtube):
    youtube.websites["ovh"] = [lyrics("Kirari", "Fujii Kaze", plain=ASIAN)]
    assert ovh.find([Names("きらり(Kirari)", "藤井 風(Fujii Kaze)")], 200).text == ASIAN
    assert len(requests(youtube)) == 2
    youtube.website_requests.clear()
    assert ovh.find([Names(str(n), "Singer") for n in range(9)], 200) is None
    assert len(requests(youtube)) == 3  # not more, or one song would take too long


@pytest.mark.parametrize("answer", ["", "No lyrics found", "Instrumental", None])
def test_no_words_are_nothing(ovh, youtube, answer):
    youtube.websites["ovh"] = [{**lyrics("Song", "Singer"), "plainLyrics": answer}]
    assert ovh.find([Names("Song", "Singer")], 200) is None
    assert ovh.find([Names("Song", "")], 200) is None  # it needs both names


def test_latin_words_for_a_song_in_other_letters_are_the_wrong_ones(ovh, youtube):
    youtube.websites["ovh"] = [lyrics("Because Of You", "EZ", plain=WORDS)]
    assert ovh.find([Names("너 때문에 Because Of You", "EZ")], 200) is None
    assert ovh.find([Names("Because Of You", "EZ")], 200).text == WORDS


# --- NetEase --------------------------------------------------------------------------


def test_netease(netease, youtube):
    youtube.websites["netease"] = [
        lyrics("Song", "Somebody Else", "[00:01.00]Not these words, they are from another singer", seconds=200),
        lyrics("Song of Songs", "Singer", "[00:01.00]Not these words, they are from another song", seconds=200),
        lyrics("Song (Live)", "Singer", "[00:01.00]Not these words, the length differs more", seconds=300),
        lyrics("Song", "Singer, Guest", TIMED, seconds=203),
    ]
    found = netease.find([Names("Song", "Singer")], 200)
    assert (found.text, found.note) == (WORDS, "NetEase lists it as “Song” by Singer, Guest.")
    assert len(requests(youtube)) == 2


def test_a_version_without_words_is_passed_over(netease, youtube):
    youtube.websites["netease"] = [
        lyrics("Song", "Singer", "[00:00.00]纯音乐，请欣赏", seconds=200),
        lyrics("Song", "Singer", TIMED, seconds=210),
    ]
    assert netease.find([Names("Song", "Singer")], 200).text == WORDS


@pytest.mark.parametrize(
    ("wanted", "listed"),
    [
        (Names("告白氣球 (官方MV)", "周杰倫 Jay Chou"), ("告白气球", "周杰伦")),
        (Names("我還年輕 我還年輕", "老王樂隊"), ("我还年轻 我还年轻", "老王乐队")),
        (Names("夜に駆ける", "YOASOBI"), ("夜に駆ける", "YOASOBI")),
        (Names("飛燕", "米津玄師"), ("飛燕", "米津玄師")),
    ],
)
def test_netease_writes_chinese_in_its_own_way(netease, youtube, monkeypatch, wanted, listed):
    song = {"id": 0, "name": listed[0], "artists": [{"name": listed[1]}], "duration": 200000}
    other = {**song, "id": 1, "name": "告白之夜"}
    answers = {
        "search": {"result": {"songs": [other, song]}, "code": 200},
        "song": {"lrc": {"lyric": ASIAN}, "code": 200},
    }
    monkeypatch.setattr(youtube, "_answer_as_netease", lambda path: answers[path.split("/")[1]])
    found = netease.find([wanted], 200)
    assert (found.text, found.note) == (ASIAN, "NetEase lists it as “{}” by {}.".format(*listed))
    assert netease.find([Names("告白", "周杰倫")], 200) is None


def test_netease_has_nothing(netease, youtube):
    assert netease.find([Names("Song", "Singer")], 200) is None
    youtube.websites["netease"] = [lyrics("Song", "Singer", "", seconds=200)]
    assert netease.find([Names("Song", "Singer")], 200) is None


def test_netease_reports_trouble_inside_of_its_answer(netease, youtube, monkeypatch):
    monkeypatch.setattr(youtube, "_answer_as_netease", lambda path: {"code": -460, "msg": "Cheating"})
    with pytest.raises(WebsiteError, match="-460"):
        netease.find([Names("Song", "Singer")], 200)


# --- Trouble --------------------------------------------------------------------------


@pytest.mark.parametrize("trouble", ["refuses", "too much", "hangs", "drips", "nonsense"])
def test_trouble_is_over_soon(ovh, youtube, monkeypatch, trouble):
    monkeypatch.setattr(websites, "_SECONDS_PER_SONG", 0.5)
    youtube.website_trouble["ovh"] = trouble
    start = time.monotonic()
    with pytest.raises(WebsiteError):
        ovh.find([Names("Song", "Singer")], 200)
    assert time.monotonic() - start < 0.8


def test_a_search_that_took_too_long_asks_nothing_more(youtube, monkeypatch):
    class Slow(LyricsOvh):
        def _find(self, *args):
            time.sleep(0.3)  # such as for looking up the address
            return super()._find(*args)

    monkeypatch.setattr(websites, "_SECONDS_PER_SONG", 0.2)
    website = Slow("9.9")
    website.address = f"{youtube.url}/ovh"
    for _ in range(2):  # the second one starts while the first one is still busy
        with pytest.raises(WebsiteError, match="0.2 seconds"):
            website.find([Names("Song", "Singer")], 200)
    time.sleep(0.3)
    assert youtube.website_requests == []


def test_nobody_there(ovh):
    ovh.address = "http://127.0.0.1:9"
    with pytest.raises(WebsiteError):
        ovh.find([Names("Song", "Singer")], 200)


def test_a_website_that_fails_twice_is_left_alone_for_a_while(ovh, youtube, monkeypatch):
    def is_asked() -> bool:
        before = len(youtube.website_requests)
        with pytest.raises(WebsiteError):
            ovh.find([Names("Song", "Singer")], 200)
        return len(youtube.website_requests) > before

    youtube.website_trouble["ovh"] = "refuses"
    assert [is_asked() for _ in range(4)] == [True, True, False, False]
    ovh.end_break()
    assert [is_asked() for _ in range(3)] == [True, True, False]

    # After the break it gets one more chance. If it uses that, all is well again.
    now = time.monotonic()
    monkeypatch.setattr(websites.time, "monotonic", lambda: now + 301)
    assert [is_asked() for _ in range(2)] == [True, False]
    monkeypatch.setattr(websites.time, "monotonic", lambda: now + 602)
    youtube.website_trouble.clear()
    assert ovh.find([Names("Song", "Singer")], 200) is None
    youtube.website_trouble["ovh"] = "refuses"
    assert [is_asked() for _ in range(3)] == [True, True, False]


def test_too_many_requests_mean_a_break_at_once(ovh, youtube):
    youtube.website_trouble["ovh"] = "too much"
    for _ in range(2):
        with pytest.raises(WebsiteError):
            ovh.find([Names("Song", "Singer")], 200)
    assert len(youtube.website_requests) == 1


def test_requests_keep_a_pause(netease, youtube, monkeypatch):
    monkeypatch.setattr(websites, "_PAUSE_SECONDS", 0.3)
    youtube.websites["netease"] = [lyrics("Song", "Singer", TIMED, seconds=200)]
    for _ in range(2):
        netease.find([Names("Song", "Singer")], 200)
    times = [when for when, *_ in youtube.website_requests]
    assert len(times) == 4
    assert min(after - before for before, after in zip(times, times[1:], strict=False)) >= 0.29
