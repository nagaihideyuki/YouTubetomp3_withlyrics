"""Asking other websites for the lyrics of a song: the right one, in time, and without bothering them."""

import time

import pytest

from converter import websites
from converter.names import Names
from converter.websites import KuGou, LyricsOvh, NetEase, Website, WebsiteError, Words

from .fake_youtube import lyrics

WORDS = "The first line of the song\nThe second line of the song"
ASIAN = "一行目の歌詞はここにあります\n二行目の歌詞はここにあります"
CREDITS = "[00:00.00] 作词 : Writer\n[00:00.50] 作曲 : Composer\n"
SAME_TIME = CREDITS + "\n".join(f"[00:01.00]{line}" for line in WORDS.split("\n"))  # which says nothing
LRC = "[00:12.30]The first line of the song\n[00:16.00]The second line of the song"
NO_TIMES = ", but has no times that fit this recording."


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


@pytest.fixture
def kugou(youtube) -> KuGou:
    website = KuGou("9.9")
    website.address = website.lyrics_address = f"{youtube.url}/kugou"
    return website


@pytest.fixture(params=["netease", "kugou"])
def service(request) -> Website:
    """Both music services do the same, only in other words."""
    return request.getfixturevalue(request.param)


def find(website: Website, title: str, artist: str, others: list[Names] | None = None) -> Words | None:
    return website.find([Names(title, artist)], 200, [] if others is None else others)


def requests(youtube) -> list[str]:
    return [path for _, _, path, _ in youtube.website_requests]


# --- lyrics.ovh -----------------------------------------------------------------------


def test_ovh(ovh, youtube):
    youtube.websites["ovh"] = [lyrics("Song", "Singer", plain=WORDS.replace("\n", "\r\n\r\n\r\n") + "7Embed")]
    found = find(ovh, "Song (Live) [feat. Guest]", "Singer & Friend")
    assert found.text == WORDS.replace("\n", "\n\n")
    assert found.note == "From lyrics.ovh. It doesn’t say which song it found, so check the words."
    assert requests(youtube) == ["v1/Singer/Song"]
    assert youtube.website_requests[0][3] == "YT-to-MP3/9.9 (personal Android app)"


@pytest.mark.parametrize(
    ("title", "artist", "path"),
    [
        ("Hoppípolla", "Sigur Rós", "v1/Sigur%20R%C3%B3s/Hopp%C3%ADpolla"),
        ("Phép Màu", "Đàn Cá Gỗ", "v1/%C4%90%C3%A0n%20C%C3%A1%20G%E1%BB%97/Ph%C3%A9p%20M%C3%A0u"),
        ("Why? #1 50% + more", "AC/DC", "v1/AC%2FDC/Why%3F%20%231%2050%25%20%2B%20more"),
    ],
)
def test_names_reach_ovh_unharmed(ovh, youtube, title, artist, path):
    youtube.websites["ovh"] = [lyrics(title, artist, plain=WORDS)]
    assert find(ovh, title, artist).text == WORDS
    assert requests(youtube) == [path]


def test_ovh_is_only_asked_for_names_that_it_can_compare(ovh, youtube):
    """For others it needs more than 5 seconds as well, only to find nothing."""
    youtube.websites["ovh"] = [lyrics("Kirari", "Fujii Kaze", plain=ASIAN)]
    assert find(ovh, "きらり(Kirari)", "藤井 風(Fujii Kaze)").text == ASIAN
    assert requests(youtube) == ["v1/Fujii%20Kaze/Kirari"]
    for title, artist in [("夜に駆ける", "YOASOBI"), ("Forest", "최유리"), ("Группа крови", "Кино"), ("…", "Singer")]:
        assert find(ovh, title, artist) is None
    assert len(requests(youtube)) == 1


def test_ovh_is_asked_only_once_for_a_song(ovh, youtube):
    """There is no time for a second question if it doesn't have the song."""
    assert ovh.find([Names("One reading", "Singer"), Names("Another reading", "Singer")], 200, []) is None
    assert requests(youtube) == ["v1/Singer/One%20reading"]


@pytest.mark.parametrize(
    ("wanted", "other", "is_asked"),
    [
        (("Go", "Radiohead"), ("Go Slowly", "Radiohead"), False),  # it has really answered with this one
        (("One", "Coldplay"), ("ONE WORLD", "Coldplay"), False),  # and this one
        (("Call", "Skirt"), ("Call Me When You Get Home", "The Red Skirts"), False),  # and this one
        (("Hello Goodbye", "The Beatles"), ("Hello", "Beatles"), False),
        (("Talk", "Coldplay"), ("Walk", "Coldplay"), False),
        (("Déjà Vu", "Beyoncé"), ("Deja Vu Again", "Beyonce, Guest"), False),
        (("Go", "Radiohead"), ("Creep", "Radiohead"), True),
        (("Go", "Radiohead"), ("Go Slowly", "Somebody Else"), True),
        (("Call", "Skirt"), ("CALL", "スカート"), True),
        (("Go", "Radiohead"), ("夜に駆ける", "Radiohead"), True),
    ],
)
def test_ovh_takes_similar_names_for_the_same(ovh, youtube, wanted, other, is_asked):
    youtube.websites["ovh"] = [lyrics(*wanted, plain=WORDS)]
    found = find(ovh, *wanted, [Names("Something Else", "Entirely"), Names(*other)])
    assert (bool(found), bool(requests(youtube))) == (is_asked, is_asked)


@pytest.mark.parametrize("answer", ["", "No lyrics found", "Instrumental", None])
def test_no_words_are_nothing(ovh, youtube, answer):
    youtube.websites["ovh"] = [{**lyrics("Song", "Singer"), "plainLyrics": answer}]
    assert find(ovh, "Song", "Singer") is None
    assert find(ovh, "Song", "") is None  # it needs both names


def test_latin_words_for_a_song_in_other_letters_are_the_wrong_ones(ovh, youtube):
    youtube.websites["ovh"] = [lyrics("Because Of You", "EZ", plain=WORDS)]
    assert find(ovh, "너 때문에 Because Of You", "EZ") is None
    assert find(ovh, "Because Of You", "EZ").text == WORDS


# --- NetEase and KuGou ----------------------------------------------------------------


def test_a_music_service(service, youtube):
    youtube.websites = dict.fromkeys(
        youtube.websites,
        [
            lyrics("Song", "Somebody Else", "[00:01.00]Not these words, they are from another singer", seconds=200),
            lyrics("Song of Songs", "Singer", "[00:01.00]Not these words, they are from another song", seconds=200),
            lyrics("Song (Live)", "Singer", "[00:01.00]Not these words, the length differs more", seconds=300),
            lyrics("Song", "Singer, Guest", CREDITS + LRC, seconds=203),
        ],
    )
    others = [Names("Square Song", "Singer")]
    found = find(service, "Song", "Singer", others)
    assert found == Words(WORDS, f"{service.name} lists it as “Song” by Singer, Guest{NO_TIMES}")
    assert others == [
        Names("Square Song", "Singer"),
        Names("Song", "Somebody Else"),
        Names("Song of Songs", "Singer"),
    ]
    assert {agent for *_, agent in youtube.website_requests} == {"YT-to-MP3/9.9 (personal Android app)"}


def test_a_song_with_two_names_is_looked_for_with_both(service, youtube):
    song = lyrics("Kirari", "Fujii Kaze", f"[00:01.00]{ASIAN}", seconds=200)
    youtube.websites = dict.fromkeys(youtube.websites, [song])
    assert find(service, "きらり(Kirari)", "藤井 風(Fujii Kaze)").text == ASIAN
    youtube.website_requests.clear()
    assert service.find([Names(str(n), "Singer") for n in range(9)], 200, []) is None
    assert len(requests(youtube)) == 3  # not more, or one song would take too long


@pytest.mark.parametrize(
    ("title", "artist", "listed", "is_it"),
    [
        ("晴れた日", "Shibata Satoko", [("晴れた日", "柴田聡子", 201)], True),
        ("晴れた日", "Shibata Satoko", [("晴れた日", "柴田聡子", 203)], False),  # another length
        ("晴れた日", "Shibata Satoko", [("晴れた日", "柴田聡子", 200), ("晴れた日", "柴田聡子", 201)], True),
        ("晴れた日", "Shibata Satoko", [("晴れた日", "柴田聡子", 200), ("晴れた日", "山田", 200)], False),  # which one?
        ("晴れた日", "Shibata Satoko", [("晴れた日", "柴田聡子", 200), ("晴れた日", "山田", 250)], True),
        ("晴れた日", "Shibata Satoko", [("晴れた日 (Inst.)", "柴田聡子", 200)], False),  # not the whole title
        ("晴れた日", "Shibata Satoko", [("晴れた日 雨の日", "柴田聡子", 200)], False),
        ("晴れた日", "Shibata Satoko", [("晴れた日", "Somebody Else", 200)], False),  # that name can be compared
        ("晴れた日", "Shibata Satoko", [("晴れた日", "山田 Yamada", 200)], False),
        ("晴れた日 - Sunny Day", "Shibata Satoko", [("Sunny Day", "柴田聡子", 200)], True),
        ("晴れ - Sunny", "Shibata Satoko", [("Sunny", "柴田聡子", 200)], False),  # many songs are called like this
        ("晴", "Shibata Satoko", [("晴", "柴田聡子", 200)], False),
        ("晴れた日", "柴田聡子", [("晴れた日", "Shibata Satoko", 200)], True),
        ("晴れた日", "柴田聡子", [("晴れた日", "しばたさとこ", 200)], False),  # both are Japanese
        ("晴れた日", "김광석", [("晴れた日", "金光石", 200)], True),
        ("晴れた日", "9와 숫자들 (9 and the Numbers)", [("晴れた日", "9和数字们", 200)], True),
    ],
)
def test_artists_in_other_letters_are_known_by_title_and_length(service, youtube, title, artist, listed, is_it):
    versions = [lyrics(*names, f"[00:01.00]{ASIAN}", seconds=seconds) for *names, seconds in listed]
    youtube.websites = dict.fromkeys(youtube.websites, versions)
    found = find(service, title, artist, others := [])
    if is_it:
        assert found.text == ASIAN
        assert found.note.endswith(
            f"by {listed[0][1]}{NO_TIMES} Only the title and length could be compared, so check the words."
        )
    else:
        assert found is None
        assert others == [Names(title, artist) for title, artist, _ in listed]


def test_a_name_that_can_be_compared_is_better_than_the_length(service, youtube):
    versions = [
        lyrics("晴れた日", "山田", "[00:01.00]これは別の歌です。これは別の歌です。", seconds=200),
        lyrics("晴れた日", "Singer", f"[00:01.00]{ASIAN}", seconds=260),
    ]
    youtube.websites = dict.fromkeys(youtube.websites, versions)
    found = find(service, "晴れた日", "Singer")
    assert (found.text, found.note) == (ASIAN, f"{service.name} lists it as “晴れた日” by Singer{NO_TIMES}")


@pytest.mark.parametrize(
    "nothing", ["", "[00:00.00]纯音乐，请欣赏", "[00:00.00]Song - Singer\n[00:01.00]作曲：Composer"]
)
def test_a_version_without_words_is_passed_over(service, youtube, nothing):
    empty = lyrics("Song", "Singer", nothing, seconds=200)
    youtube.websites = dict.fromkeys(youtube.websites, [empty])
    assert find(service, "Song", "Singer") is None
    youtube.websites = dict.fromkeys(youtube.websites, [empty, lyrics("Song", "Singer", LRC, seconds=210)])
    assert find(service, "Song", "Singer").text == WORDS


@pytest.mark.parametrize(
    ("heading", "stays"),
    [
        ("Song - Singer", False),
        ("Song－Singer", False),
        ("Singer - Song", False),
        ("Song - 歌手", False),  # one of the names is spelled differently
        ("Singer - Sonng", False),
        ("Song - Singer\nSong - 歌手\n[00:00.00]作曲：Composer", False),
        ("Song (Live) - Singer (歌手)", False),
        ("Song - it means the world", True),
        ("Song-song-song", True),
        ("Song", True),
    ],
)
def test_the_name_of_the_song_above_its_words(service, youtube, heading, stays):
    song = lyrics("Song", "Singer", f"[00:00.00]{heading}\n[00:01.00]{WORDS}", seconds=200)
    youtube.websites = dict.fromkeys(youtube.websites, [song])
    assert find(service, "Song", "Singer").text == (f"{heading}\n{WORDS}" if stays else WORDS)


def test_lyrics_with_times(service, youtube):
    text = (
        f"{CREDITS}[00:01.00]Song - Singer\n[00:10.123]The first line of the song\n[00:14.50]\n"
        "[00:20.5]The second\u3000line of the song\n[00:24.00]\n[00:25.00]\n[03:10.00]制作人：Producer"
    )
    youtube.websites = dict.fromkeys(youtube.websites, [lyrics("Song", "Singer", text, seconds=200)])
    found = find(service, "Song", "Singer")
    assert found.synced
    assert found.note == f"{service.name} lists it as “Song” by Singer."
    assert found.text.split("\n") == [
        "[00:10.12]The first line of the song",
        "[00:14.50]",  # a pause
        "[00:20.50]The second\u3000line of the song",
        "[00:24.00]",  # the end of the last line
    ]


@pytest.mark.parametrize(
    ("wanted", "listed", "seconds", "are_right"),
    [
        ("Song", "Song", 200.9, True),
        ("Song", "Song", 202.5, True),
        ("Song", "Song", 198, True),
        ("Song", "Song", 197, False),
        ("Song", "Song (Live)", 200, False),
        ("Song", "Song (2017演唱会Live版)", 200, False),
        ("Song", "Song (现场)", 200, False),
        ("Song", "Song (伴奏)", 200, False),
        ("Song (Live)", "Song", 200, False),
        ("Song (Live)", "Song (北京演唱会现场版)", 200, True),
        ("Alive", "Alive (Remastered 2009)", 200, True),
        ("Alive", "Alive (Live版)", 200, False),
    ],
)
def test_times_belong_to_one_recording(service, youtube, wanted, listed, seconds, are_right):
    youtube.websites = dict.fromkeys(youtube.websites, [lyrics(listed, "Singer", LRC, seconds=seconds)])
    found = find(service, wanted, "Singer")
    assert (found.synced, found.text) == (are_right, LRC if are_right else WORDS)
    assert found.note == f"{service.name} lists it as “{listed}” by Singer{'.' if are_right else NO_TIMES}"


def test_the_recording_with_the_right_times_comes_first(service, youtube):
    concert = lyrics("Song (Live)", "Singer", "[00:30.00]The song at the concert\n[00:40.00]and its end", seconds=200)
    versions = [concert, {**concert, "duration": 201.0}, lyrics("Song", "Singer", LRC, seconds=202)]
    youtube.websites = dict.fromkeys(youtube.websites, versions)
    assert (find(service, "Song", "Singer").synced, find(service, "Song", "Singer").text) == (True, LRC)
    found = find(service, "Song (Live)", "Singer")
    assert (found.synced, found.text) == (True, concert["syncedLyrics"])


@pytest.mark.parametrize(
    "text",
    [
        WORDS,
        SAME_TIME,
        LRC.replace("[00:16.00]", ""),  # one line has none
        LRC.replace("[00:16.00]", "[03:21.00]"),  # after the end of the song
        LRC.replace("[00:16.00]", "[00:02.00]"),  # before the line above it
    ],
)
def test_times_that_cannot_be_right_are_left_out(service, youtube, text):
    youtube.websites = dict.fromkeys(youtube.websites, [lyrics("Song", "Singer", text, seconds=200)])
    found = find(service, "Song", "Singer")
    assert found == Words(WORDS, f"{service.name} lists it as “Song” by Singer{NO_TIMES}")


def test_times_of_an_artist_in_other_letters(service, youtube):
    lrc = "[00:12.30]一行目の歌詞はここにあります\n[00:16.00]二行目の歌詞はここにあります"
    youtube.websites = dict.fromkeys(youtube.websites, [lyrics("晴れた日", "柴田聡子", lrc, seconds=200)])
    found = find(service, "晴れた日", "Shibata Satoko")
    assert (found.synced, found.text) == (True, lrc)
    assert found.note.endswith("by 柴田聡子. Only the title and length could be compared, so check the words.")


@pytest.mark.parametrize(
    ("listed", "is_it"),
    [
        (("June - Barcarole", "Somebody Else"), False),  # KuGou really has this one with other songs
        (("Song", "The Singer Band"), True),
        (("Song (Live)", "歌手"), True),
    ],
)
def test_kugou_has_lyrics_of_other_songs(kugou, youtube, listed, is_it):
    youtube.websites["kugou"] = [{**lyrics("Song", "Singer", SAME_TIME, seconds=200), "listed": listed}]
    found = find(kugou, "Song", "Singer")
    assert (found and found.text) == (WORDS if is_it else None)


@pytest.mark.parametrize(
    ("wanted", "listed"),
    [
        (("告白氣球 (官方MV)", "周杰倫 Jay Chou"), ("告白气球", "周杰伦")),
        (("我還年輕 我還年輕", "老王樂隊"), ("我还年轻 我还年轻", "老王乐队")),
        (("夜に駆ける", "YOASOBI"), ("夜に駆ける", "YOASOBI")),
        (("飛燕", "米津玄師"), ("飛燕", "米津玄師")),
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
    found = find(netease, *wanted)
    assert (found.text, found.note) == (ASIAN, "NetEase lists it as “{}” by {}".format(*listed) + NO_TIMES)
    assert find(netease, "告白", "周杰倫") is None


def test_music_services_report_trouble_inside_of_their_answers(service, youtube, monkeypatch):
    assert find(service, "Song", "Singer") is None  # that is no trouble
    for name in ("netease", "kugou"):
        monkeypatch.setattr(youtube, f"_answer_as_{name}", lambda path: {"code": -460, "status": 0, "data": {}})
    with pytest.raises(WebsiteError, match=r"code -460|status 0"):
        find(service, "Song", "Singer")


# --- Trouble --------------------------------------------------------------------------


@pytest.mark.parametrize("trouble", ["refuses", "too much", "hangs", "drips", "nonsense"])
def test_trouble_is_over_soon(ovh, youtube, monkeypatch, trouble):
    monkeypatch.setattr(websites, "_SECONDS_PER_SONG", 0.5)
    youtube.website_trouble["ovh"] = trouble
    start = time.monotonic()
    with pytest.raises(WebsiteError):
        find(ovh, "Song", "Singer")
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
            find(website, "Song", "Singer")
    time.sleep(0.3)
    assert youtube.website_requests == []


def test_nobody_there(ovh):
    ovh.address = "http://127.0.0.1:9"
    with pytest.raises(WebsiteError):
        find(ovh, "Song", "Singer")


def test_a_website_that_fails_twice_is_left_alone_for_a_while(ovh, youtube, monkeypatch):
    def is_asked() -> bool:
        before = len(youtube.website_requests)
        with pytest.raises(WebsiteError):
            find(ovh, "Song", "Singer")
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
    assert find(ovh, "Song", "Singer") is None
    youtube.website_trouble["ovh"] = "refuses"
    assert [is_asked() for _ in range(3)] == [True, True, False]


def test_a_song_that_a_website_is_not_asked_for_says_nothing_about_it(ovh, youtube):
    youtube.website_trouble["ovh"] = "refuses"
    for _ in range(2):
        with pytest.raises(WebsiteError):
            find(ovh, "Song", "Singer")
        assert find(ovh, "夜に駆ける", "YOASOBI") is None  # no reason to ask it again soon, and no failure either
    with pytest.raises(WebsiteError, match="left alone"):
        find(ovh, "Song", "Singer")
    assert len(requests(youtube)) == 2


def test_too_many_requests_mean_a_break_at_once(ovh, youtube):
    youtube.website_trouble["ovh"] = "too much"
    for _ in range(2):
        with pytest.raises(WebsiteError):
            find(ovh, "Song", "Singer")
    assert len(youtube.website_requests) == 1


def test_requests_keep_a_pause(netease, youtube, monkeypatch):
    monkeypatch.setattr(websites, "_PAUSE_SECONDS", 0.3)
    youtube.websites["netease"] = [lyrics("Song", "Singer", LRC, seconds=200)]
    for _ in range(2):
        find(netease, "Song", "Singer")
    times = [when for when, *_ in youtube.website_requests]
    assert len(times) == 4
    assert min(after - before for before, after in zip(times, times[1:], strict=False)) >= 0.29
