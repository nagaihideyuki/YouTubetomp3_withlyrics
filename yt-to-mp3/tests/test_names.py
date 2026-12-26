import pytest

from app.names import clean_names, file_stem


@pytest.mark.parametrize(
    ("youtube_title", "channel", "title", "artist"),
    [
        # Things to strip
        ("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Rick Astley", "Never Gonna Give You Up", "Rick Astley"),
        ("Adele - Hello (Official Music Video)", "AdeleVEVO", "Hello", "Adele"),
        ("Artist - Song [Official Visualizer]", "Label", "Song", "Artist"),
        ("Artist - Song (Lyrics)", "7clouds", "Song", "Artist"),
        ("Artist - Song | Official Audio", "Label", "Song", "Artist"),
        ("Song Title Official Video HD", "Artist", "Song Title", "Artist"),
        ("Shakira - Waka Waka (Video Oficial)", "shakiraVEVO", "Waka Waka", "Shakira"),
        ("Artist - Song.mp3", "Label", "Song", "Artist"),
        # Things to keep
        ("The Beatles - Here Comes The Sun (2019 Mix)", "The Beatles", "Here Comes The Sun (2019 Mix)", "The Beatles"),
        ("The Beatles - Something (Remastered 2009)", "The Beatles", "Something (Remastered 2009)", "The Beatles"),
        ("Artist - Song (feat. Somebody)", "Label", "Song (feat. Somebody)", "Artist"),
        ("Artist - Song (Audio Club Remix)", "Label", "Song (Audio Club Remix)", "Artist"),
        ("Nirvana - Come As You Are (Official Live Video)", "NirvanaVEVO", "Come As You Are (Live)", "Nirvana"),
        ("Video Killed The Radio Star", "The Buggles", "Video Killed The Radio Star", "The Buggles"),
        ("India.Arie - Video (Official Video)", "IndiaArieVEVO", "Video", "India.Arie"),
        ("Full Moon", "Artist", "Full Moon", "Artist"),
        # Who is the artist?
        ("Living on a Prayer - Bon Jovi", "Bon Jovi", "Living on a Prayer", "Bon Jovi"),
        ("Wonderwall - Remastered", "Oasis", "Wonderwall - Remastered", "Oasis"),
        ("Here Comes The Sun - Remastered 2009", "The Beatles - Topic", "Here Comes The Sun - Remastered 2009", "The Beatles"),
        ("Lofi hip hop mix", "Chill Channel", "Lofi hip hop mix", "Chill Channel"),
        ("My Universe - Coldplay & BTS", "Coldplay", "My Universe", "Coldplay & BTS"),
        ("Old Town Road - Lil Nas X & Billy Ray Cyrus", "LilNasXVEVO", "Old Town Road", "Lil Nas X & Billy Ray Cyrus"),
        ("Halo - Beyoncé", "beyonceVEVO", "Halo", "Beyoncé"),
        ("Thunderstruck - AC/DC", "acdcVEVO", "Thunderstruck", "AC/DC"),
        # The channel is mentioned next to the song, but isn't the artist
        ("Khruangbin - Maria También (Live on KEXP)", "KEXP", "Maria También (Live on KEXP)", "Khruangbin"),
        ("Artist - Song | A COLORS SHOW", "COLORS", "Song | A COLORS SHOW", "Artist"),
        ("Calvin Harris - Came For (Official Video) ft. Rihanna", "RihannaVEVO", "Came For ft. Rihanna", "Calvin Harris"),
        ("LiSA - 炎 / THE FIRST TAKE", "THE FIRST TAKE", "炎 / THE FIRST TAKE", "LiSA"),
        # Japanese and Korean conventions
        ("YOASOBI「夜に駆ける」 Official Music Video", "Ayase / YOASOBI", "夜に駆ける", "YOASOBI"),
        ("【MV】米津玄師 - Lemon", "Kenshi Yonezu 米津玄師", "Lemon", "米津玄師"),
        ("夜に駆ける / YOASOBI", "YOASOBI", "夜に駆ける", "YOASOBI"),
        ("BLACKPINK - 'How You Like That' M/V", "BLACKPINK", "How You Like That", "BLACKPINK"),
        ("米津玄師  MV「Lemon」", "Kenshi Yonezu 米津玄師", "Lemon", "米津玄師"),
        ("怪獣の花唄 / Vaundy：MUSIC VIDEO", "Vaundy", "怪獣の花唄", "Vaundy"),
        ("back number - 「水平線」Music Video", "back number", "水平線", "back number"),
        ("優里『ドライフラワー』Official Music Video", "優里ちゃんねる", "ドライフラワー", "優里"),
        ("DAOKO × 米津玄師『打上花火』MUSIC VIDEO", "DAOKO", "打上花火", "DAOKO × 米津玄師"),
        ("MAN WITH A MISSION「Emotions」", "MAN WITH A MISSION", "Emotions", "MAN WITH A MISSION"),
        # Nothing left after cleaning: keep the original
        ("(Official Video)", "Channel", "(Official Video)", "Channel"),
    ],
)
def test_clean_names(youtube_title, channel, title, artist):
    names = clean_names(youtube_title, channel)
    assert (names.title, names.artist) == (title, artist)


def test_music_metadata_is_used_when_it_matches_the_video():
    names = clean_names("Get Lucky", "Daft Punk - Topic", "Get Lucky", ["Daft Punk", "Pharrell Williams"])
    assert (names.title, names.artist) == ("Get Lucky", "Daft Punk, Pharrell Williams")


def test_background_music_of_a_vlog_is_not_the_title():
    names = clean_names("My trip to Kyoto", "Some Vlogger", "Get Lucky", ["Daft Punk"])
    assert (names.title, names.artist) == ("My trip to Kyoto", "Some Vlogger")


@pytest.mark.parametrize(
    ("title", "artist", "stem"),
    [
        ("Back In Black", "AC/DC", "AC-DC - Back In Black"),
        ('What? "Yes" <No> * a|b\\c', "X", "X - What 'Yes' No a-b-c"),
        ("Part 1: The Start", "", "Part 1 - The Start"),
        ("...Baby One More Time", "", "Baby One More Time"),  # a leading dot would hide the file
        ("To be continued...", "X", "X - To be continued"),
        ("Song.mp3", "X", "X - Song"),
        ("Song.MP3 .mp3", "X", "X - Song"),
        ("Con", "", "_Con"),  # reserved on Windows
        ("nul.wav", "", "_nul"),
        ("???", "", "FALLBACK"),
        ("line\nbreak\x00\u202e", "", "linebreak"),
        ("が", "", "が"),  # two code points in, one out
    ],
)
def test_file_stem(title, artist, stem):
    assert file_stem(title, artist, fallback="FALLBACK") == stem


def test_long_japanese_names_fit_in_255_bytes():
    stem = file_stem("夜" * 100, "米津玄師", fallback="x")
    assert len(f"{stem} (99).mp3".encode()) <= 255
    assert stem.endswith("夜")  # not cut through the middle of a character
