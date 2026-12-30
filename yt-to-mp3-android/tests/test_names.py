import pytest

from converter.names import Names, clean_names, essentials, file_stem, is_same_song, is_same_version, readings


@pytest.mark.parametrize(
    ("youtube_title", "channel", "title", "artist"),
    [
        # Things to strip
        (
            "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)",
            "Rick Astley",
            "Never Gonna Give You Up",
            "Rick Astley",
        ),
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
        (
            "Here Comes The Sun - Remastered 2009",
            "The Beatles - Topic",
            "Here Comes The Sun - Remastered 2009",
            "The Beatles",
        ),
        ("Lofi hip hop mix", "Chill Channel", "Lofi hip hop mix", "Chill Channel"),
        ("My Universe - Coldplay & BTS", "Coldplay", "My Universe", "Coldplay & BTS"),
        ("Old Town Road - Lil Nas X & Billy Ray Cyrus", "LilNasXVEVO", "Old Town Road", "Lil Nas X & Billy Ray Cyrus"),
        ("Halo - Beyoncé", "beyonceVEVO", "Halo", "Beyoncé"),
        ("Thunderstruck - AC/DC", "acdcVEVO", "Thunderstruck", "AC/DC"),
        # The channel is mentioned next to the song, but isn't the artist
        ("Khruangbin - Maria También (Live on KEXP)", "KEXP", "Maria También (Live on KEXP)", "Khruangbin"),
        ("Artist - Song | A COLORS SHOW", "COLORS", "Song | A COLORS SHOW", "Artist"),
        (
            "Calvin Harris - Came For (Official Video) ft. Rihanna",
            "RihannaVEVO",
            "Came For ft. Rihanna",
            "Calvin Harris",
        ),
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
        ("LiSA 『紅蓮華』 -MUSiC CLiP-", "LiSA Official YouTube", "紅蓮華", "LiSA"),
        ("周杰倫【晴天 Sunny Day】Official MV", "周杰倫 Jay Chou", "周杰倫【晴天 Sunny Day】", "周杰倫 Jay Chou"),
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


# --- Looking songs up ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "artist", "guesses"),
    [
        ("Hello", "Adele", ["Hello | Adele"]),
        ("Adele - Hello (Official Music Video)", "AdeleVEVO", ["Adele - Hello | AdeleVEVO"]),
        ("Adele - Hello (Official Music Video)", "Adele", ["Hello | Adele"]),
        ("Hello - Adele [Lyrics]", "Adele", ["Hello | Adele"]),
        ("BTS 'Dynamite' Official MV", "HYBE LABELS", ["BTS 'Dynamite' | HYBE LABELS", "Dynamite | BTS"]),
        ("周杰倫【晴天】", "周杰倫", ["周杰倫【晴天】 | 周杰倫", "晴天 | 周杰倫"]),
        ("【Ado】うっせぇわ", "Ado", ["【Ado】うっせぇわ | Ado", "うっせぇわ | Ado"]),
        ("Don't Stop Believin'", "Journey", ["Don't Stop Believin' | Journey"]),
        ("(Official Video)", "Channel", ["(Official Video) | Channel"]),
    ],
)
def test_readings(title, artist, guesses):
    assert [f"{names.title} | {names.artist}" for names in readings(Names(title, artist))] == guesses


@pytest.mark.parametrize(
    ("title", "artist", "songs"),
    [
        ("Levitating Featuring DaBaby", "Dua Lipa", ["Levitating | Dua Lipa"]),
        ("Song (feat. Guest) [Live]", "Singer feat. Guest", ["Song | Singer"]),
        ("Song - Remastered 2009", "Singer & Friend", ["Song | Singer"]),
        ("Song - Part Two", "Singer", ["Song - Part Two | Singer"]),
        ("Song | A COLORS SHOW", "Singer", ["Song | Singer"]),
        ("炎 / THE FIRST TAKE", "LiSA", ["炎 | LiSA"]),
        ("きらり(Kirari)", "藤井 風(Fujii Kaze)", ["きらり | 藤井 風", "Kirari | Fujii Kaze"]),
        ("Palette(팔레트) (Feat. G-DRAGON)", "IU(아이유)", ["팔레트 | 아이유", "Palette | IU"]),
        ("First Love", "宇多田ヒカル Hikaru Utada", ["First Love | 宇多田ヒカル", "First Love | Hikaru Utada"]),
        ("Never Gonna Give You Up", "RickAstley", ["RickAstley", "Rick Astley"]),
        ("Thunderstruck", "AC/DC feat. Guest", ["Thunderstruck | AC/DC"]),
        ("POP/STARS", "K/DA & Guest", ["POP/STARS | K/DA"]),
        ("怪獣の花唄", "Vaundy/Cory Wong", ["怪獣の花唄 | Vaundy"]),
        ("(I Can't Get No) Satisfaction", "The Rolling Stones", ["(I Can't Get No) Satisfaction | The Rolling Stones"]),
        ("(Live)", "", ["(Live) | "]),
    ],
)
def test_essentials(title, artist, songs):
    songs = [song if " | " in song else f"{title} | {song}" for song in songs]
    assert [f"{names.title} | {names.artist}" for names in essentials(Names(title, artist))] == songs


@pytest.mark.parametrize(
    ("found", "wanted", "same"),
    [
        (("Song (feat. Guest)", "Singer & Guest"), ("Song", "Singer"), True),
        (("Singer - Song", "Singer"), ("Song", "Singer"), True),
        (("Hey Ya", "OutKast"), ("Hey Ya!", "Outkast"), True),
        (("Hoppipolla", "Sigur Ros"), ("Hoppípolla", "Sigur Rós"), True),
        (("告白氣球", "周杰倫"), ("告白氣球 Love Confession", "周杰倫 Jay Chou"), True),
        (("Song", "Singer"), ("Singer", "Song"), True),  # uploaded as "Song - Singer"
        (("Uptown Funk", "Mark Ronson feat. Bruno Mars"), ("Uptown Funk", "Bruno Mars"), True),
        (("Lemon", "米津玄師"), ("Lemon", "Kenshi Yonezu 米津玄師"), True),
        (("Lemon", "Kenshi Yonezu (米津玄師)"), ("Lemon", "米津玄師"), True),
        (("Song", "Queen"), ("Song", "Queen Fans"), True),
        (("Song", "Queen Tribute Band"), ("Song", "Queen"), False),
        (("Song", "Another Singer"), ("Song", "Singer"), False),
        (("Another Song", "Singer"), ("Song", "Singer"), False),
        (("Song", "Singer"), ("Best of Singer: Song and more", "Mixes"), False),
        (("!!!", "Singer"), ("???", "Singer"), False),
    ],
)
def test_is_same_song(found, wanted, same):
    assert is_same_song(Names(*found), Names(*wanted)) is same


def test_is_same_version():
    assert is_same_version("Song (Live in Tokyo)", "Song - Live")
    assert is_same_version("Song (Remastered 2009)", "Song")
    assert not is_same_version("Song (Live)", "Song")
    assert not is_same_version("炎", "炎 / THE FIRST TAKE")
    assert not is_same_version("Song (Sped Up)", "Song (Slowed)")
    assert is_same_version("Alive", "Discovery")  # only whole words count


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
