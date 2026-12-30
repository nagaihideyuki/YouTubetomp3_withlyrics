"""Work out a track's title and artist, and a filename that is safe everywhere."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Names:
    title: str
    artist: str


# --- Cleaning up YouTube titles ---------------------------------------------------

# Words that describe the upload, not the song.
_NOISE = set(
    """official music video videos videoclip videoclipe clip audio lyric lyrics lyrical
    visualizer visualiser mv pv hd fhd uhd hq 2k 4k 8k 720p 1080p 1440p 2160p 60fps
    hi res high quality full with on screen
    oficial officiel officielle offizielles offizielle ufficiale vídeo clipe musikvideo
    letra letras paroles testo
    公式 歌詞 歌詞付き オフィシャル ミュージックビデオ 공식 뮤직비디오""".split()
)
# Noise only next to one of the words above: "(4K Remaster)" goes, "(2011 Remaster)" stays.
_NOISE_WHEN_PAIRED = {"remaster", "remastered", "restored", "upscaled", "upgrade", "enhanced", "version", "in", "ai"}
_OFFICIAL = {"official", "oficial", "officiel", "ufficiale", "公式"}
_MEDIA = {"video", "audio", "mv", "clip", "visualizer", "visualiser", "lyric", "lyrics", "vídeo"}

_BRACKETS = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|\{([^{}]*)\}|【([^【】]*)】|（([^（）]*)）|［([^［］]*)］")
_NOISE_WORD = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, _NOISE), key=len, reverse=True)) + r")\b", re.I)
_TRAILING_PHRASE = re.compile(
    r"""(?:\s*[-–—|｜/:：~•]+\s*|\s+|(?<=[」』】]))
        (?:official\s+(?:[\w/]+\s+){0,3}?(?:video|audio|mv|m/v|visuali[sz]er|clip)
          |(?:music|lyrics?)\s+video
          |music\s+clip
          |(?:v[ií]deo\s*)?clip(?:e)?\s+of+ici[ae]l
          |v[ií]deo\s+oficial
          |with\s+lyrics)\s*$""",
    re.I | re.X,
)
# Only in capitals, so an ordinary word at the end of a title is never touched.
_TRAILING_CAPS = re.compile(r"(?:\s*[-–—|/]+\s*|\s+)(?:M/V|MV|PV|HD|HQ|4K)\s*$")
_TRAILING_AFTER_BAR = re.compile(r"\s*(?:[|｜]|//)\s*(?:official|lyrics?|audio|video|visuali[sz]er)\s*$", re.I)

# Uploads are sometimes titled "Song.mp3", which would otherwise be saved as "Song.mp3.mp3".
_AUDIO_EXTENSION = re.compile(r"(?:\s*\.\s*(?:mp3|m4a|aac|wav|flac|ogg|opus|wma|webm|mp4|mkv))+\s*$", re.I)

_DASH = re.compile(r"\s+[-–—－_]\s+")
# "Song - Remastered 2009" is one title, not an artist and a title.
_VERSION_ONLY = re.compile(
    r"(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?|live|acoustic|instrumental|demo"
    r"|(?:radio|single|album|extended|original)\s+(?:edit|version|mix)",
    re.I,
)
_SLASH = re.compile(r"\s+[/／]\s+")
_JAPANESE_QUOTED = re.compile(r"^(.+?)\s*[「『](.+?)[」』]$")
# What follows these words belongs to the song: "Song (Live on KEXP)", "Song feat. Someone".
_GUESTS = re.compile(r"\s*[(\[（［【|｜/／]|\s+(?:feat|ft|featuring)\b", re.I)
_TOGETHER = re.compile(r"\s*[,&＆、×+]\s*|\s+(?:x|and|vs)\.?\s+(?![,&＆、×+])", re.I)
_FULLY_QUOTED = re.compile(r"""^(?:"([^"]+)"|'([^']+)'|“([^“”]+)”|‘([^‘’]+)’|「([^「」]+)」|『([^『』]+)』)$""")


def clean_names(title: str, channel: str, track: str = "", artists: list[str] | None = None) -> Names:
    """Best guess at the real title and artist behind a YouTube title.

    "Rick Astley - Never Gonna Give You Up (Official Video)" becomes
    title "Never Gonna Give You Up", artist "Rick Astley".
    """
    # YouTube Music supplies proper names for many songs. Only trust them if they
    # match the video, because a vlog can list its background track the same way.
    if track and artists and track.casefold() in title.casefold():
        return Names(track.strip(), ", ".join(a.strip() for a in artists))

    is_topic_channel = channel.endswith(" - Topic")  # auto-generated: never puts the artist in the title
    channel = _clean_channel(channel)
    text = _strip_noise(title) or title.strip()

    if (match := _DASH.search(text)) and not is_topic_channel:
        left, right = text[: match.start()].strip(), text[match.end() :].strip()
        if left and right and (_is_by(left, channel) or not _VERSION_ONLY.fullmatch(right)):
            if _is_by(right, channel) and not _is_by(left, channel):
                left, right = right, left
            return Names(_unquote(right), left)

    if match := _SLASH.search(text):
        left, right = text[: match.start()].strip(), text[match.end() :].strip()
        if left and _is_by(right, channel):
            return Names(_unquote(left), right)
        if right and _is_by(left, channel):
            return Names(_unquote(right), left)

    if match := _JAPANESE_QUOTED.match(text):
        artist = _strip_noise(match[1])
        if _is_by(artist, channel):
            return Names(match[2].strip(), artist)

    return Names(_unquote(text), channel)


# --- Looking songs up ------------------------------------------------------------------

# "Song (Live)", "Song [feat. Someone]", "Song - Remastered 2009", "Song | A COLORS SHOW", "炎 / THE FIRST TAKE"
_ADDITION = re.compile(
    r"\s*(?:\([^()]*\)|\[[^\[\]]*\]|（[^（）]*）|【[^【】]*】|［[^［］]*］)\s*$"
    r"|\s+(?:feat|ft|featuring)\b.*$"
    rf"|\s+[-–—]\s+(?:{_VERSION_ONLY.pattern})\s*$"
    r"|\s*[|｜].*$"
    r"|\s+[/／]\s+.*$",
    re.I,
)
_GUESTS_ONLY = re.compile(r"\s*[(\[（［【]?\s*\b(?:feat|ft|featuring)\b.*$", re.I)
# These are sung anew or at another speed.
_ANOTHER_VERSION = re.compile(
    r"\b(?:live|acoustic|unplugged|orchestral|piano|demo|remix|cover|karaoke|instrumental|sped|slowed|nightcore"
    r"|first take|colors show|tiny desk)\b|ライブ|アコースティック|リミックス|カバー|カラオケ|라이브",
    re.I,
)
# "BTS (방탄소년단) 'Dynamite'", "周杰倫 Jay Chou【晴天 Sunny Day】"
_QUOTED_SONG = re.compile(r"""^(.+?)\s*(?:「(.+?)」|『(.+?)』|【(.+?)】|“(.+?)”|"(.+?)"|(?<=\s)['‘](.+?)['’](?!\w))""")
_LEADING_BRACKET = re.compile(
    r"^(?:【[^【】]*】|\[[^\[\]]*\]|「[^「」]*」|『[^『』]*』)\s*(?=\S)"
)  # "【Ado】うっせぇわ"
# "RickAstley", because the channel is called "RickAstleyVEVO"
_RUN_TOGETHER = re.compile(r"(?:[A-Z][a-z]+){2,}[A-Z]?")
_BETWEEN_PEOPLE = re.compile(
    rf"{_TOGETHER.pattern}|\s*[()\[\]（）【】［］|｜/／]\s*|\s+(?:feat|ft|featuring)\b\.?\s*", re.I
)
_ASIAN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")


def is_asian(text: str) -> bool:
    """Whether it has Japanese, Chinese or Korean letters."""
    return bool(_ASIAN.search(text))


def readings(names: Names) -> list[Names]:
    """What the song behind a title in the list may really be called, best guess first.

    Only for looking it up, never for its tags. So it can also try what is only sometimes right.
    """
    title = _strip_noise(names.title) or names.title
    if match := _DASH.search(title):
        left, right = title[: match.start()].strip(), title[match.end() :].strip()
        if right and _is_by(left, names.artist):
            title = right
        elif left and _is_by(right, names.artist):
            title = left
    guesses = [Names(_unquote(title), names.artist)]
    if match := _QUOTED_SONG.match(title):
        artist, *quoted = match.groups()
        guesses.append(Names(next(filter(None, quoted)).strip(), artist))
    elif match := _LEADING_BRACKET.match(title):
        guesses.append(Names(_unquote(title[match.end() :]), names.artist))
    return guesses


def essentials(names: Names) -> list[Names]:
    """Only what identifies a song: no guests, no version, no second artist.

    Names in two languages, like "きらり(Kirari)" by "藤井 風(Fujii Kaze)", are usually listed in one of them, so
    those give two answers.
    """
    titles = _languages(_without_additions(names.title))
    artists = [_main_artist(artist) or names.artist for artist in _languages(_GUESTS_ONLY.sub("", names.artist))]
    if _RUN_TOGETHER.fullmatch(artists[0]):
        artists.append(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", artists[0]))
    count = max(len(titles), len(artists))
    return list(dict.fromkeys(Names(titles[n % len(titles)], artists[n % len(artists)]) for n in range(count)))


def is_same_song(found: Names, wanted: Names) -> bool:
    """Whether these are the same song by the same artist, in whatever version."""
    # Some are listed as "Artist - Title", and some as "Title - From the film".
    titles = {spelling for part in [found.title, *_DASH.split(found.title)] for spelling in _spellings(part)}

    def is_match(title: str, artist: str) -> bool:
        # "Queen" isn't "Queen Tribute Band". But a channel called "Queen Fans" may well have songs by Queen.
        is_by_them = _people(found.artist) & _people(artist) or _is_by(found.artist, artist)
        return bool(is_by_them and titles & _spellings(title))

    # Channels for lyrics often name their videos "Title - Artist", so both may be swapped.
    return is_match(wanted.title, wanted.artist) or is_match(wanted.artist, wanted.title)


def is_same_version(one: str, other: str) -> bool:
    """Whether two titles of a song mean the same recording, as far as they say so. A live version has other times."""

    def version(title: str) -> set[str]:
        return {word.casefold() for word in _ANOTHER_VERSION.findall(title)}

    return version(one) == version(other)


def _without_additions(title: str) -> str:
    """ "Song (Live) [feat. Someone]" is "Song". But "きらり(Kirari)" stays, as that is its name in another language."""
    title = title.strip()
    while match := _ADDITION.search(title):
        shorter, addition = title[: match.start()].strip(), match[0]
        is_other_name = is_asian(shorter) != is_asian(addition) and not (
            _GUESTS_ONLY.search(addition) or _ANOTHER_VERSION.search(addition) or addition.strip()[0] in "|｜/／-–—"
        )
        if not shorter or is_other_name:
            break
        title = shorter
    return _unquote(title)


def _main_artist(artist: str) -> str:
    """ "Vaundy / Cory Wong" is "Vaundy". But "AC/DC" and "K/DA" are whole names."""
    if not re.match(r"[a-z]{1,2}/[a-z]", artist, re.I):
        artist = _GUESTS.split(artist, maxsplit=1)[0]
    return _TOGETHER.split(artist, maxsplit=1)[0].strip()


def _languages(name: str) -> list[str]:
    """A name in two languages, such as "周杰倫 Jay Chou" or "きらり(Kirari)", in each of them."""
    words = re.sub(r"[()\[\]（）【】［］]", " ", name).split()
    asian = " ".join(word for word in words if is_asian(word))
    other = " ".join(word for word in words if not is_asian(word))
    return [asian, other] if asian and re.search(r"\w", other) else [name]


def _spellings(title: str) -> set[str]:
    title = _without_additions(title)
    return {_letters(title), *map(_letters, _languages(title))}


def _people(artist: str) -> set[str]:
    """Everyone behind a name like "DAOKO × 米津玄師 (Kenshi Yonezu)", including guests."""
    names = [artist, *_languages(artist), *_BETWEEN_PEOPLE.split(artist)]
    return {_letters(name) for name in names if name.strip()}


def _letters(text: str) -> str:
    return _plain(text).replace(" ", "") or text.strip()


# --- The steps of cleaning up ---------------------------------------------------------


def _strip_noise(title: str) -> str:
    text = _tidy(_BRACKETS.sub(_clean_bracket, title))
    while True:
        shorter = text
        for pattern in (_AUDIO_EXTENSION, _TRAILING_PHRASE, _TRAILING_CAPS, _TRAILING_AFTER_BAR):
            shorter = pattern.sub("", shorter)
        shorter = _tidy(shorter)
        if shorter == text or not shorter:
            return text
        text = shorter


def _clean_bracket(match: re.Match[str]) -> str:
    whole = match[0]
    inside = next(group for group in match.groups() if group is not None)
    words = re.findall(r"\w+", inside.casefold().replace("m/v", "mv"))
    if not words:
        return " "
    rest = [word for word in words if word not in _NOISE]
    if not rest:
        return " "
    if len(rest) < len(words) and set(rest) <= _NOISE_WHEN_PAIRED:
        return " "
    if _OFFICIAL & set(words) and _MEDIA & set(words):
        # "(Official Live Video)" still says something useful: "(Live)".
        kept = _NOISE_WORD.sub("", inside)
        return f"{whole[0]}{_tidy(kept)}{whole[-1]}"
    return whole


def _clean_channel(channel: str) -> str:
    name = channel.strip()
    name = re.sub(r"\s+-\s+Topic$", "", name)
    name = re.sub(r"(?<=\w)\s*VEVO$", "", name)
    name = re.sub(r"\s+Official(?:\s+(?:Channel|YouTube(?:\s+Channel)?|Music))?$", "", name, flags=re.I)
    name = re.sub(r"\s*(?:公式|(?:公式)?(?:チャンネル|ちゃんねる))$", "", name)
    return name.strip() or channel.strip()


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().strip("-–—|/:•,").strip()


def _unquote(text: str) -> str:
    match = _FULLY_QUOTED.match(text)
    return next(group for group in match.groups() if group).strip() if match else text


def _is_by(name: str, channel: str) -> bool:
    """Whether a name is the channel's own artist, alone or together with others.

    "RickAstley" and "Rick Astley & Friends" are Rick Astley. A song that only
    mentions the channel, like "Maria (Live on KEXP)" on KEXP, isn't by it.
    """
    own = _plain(channel)
    main = _GUESTS.split(name, maxsplit=1)[0]
    for person in map(_plain, [name, main, *_TOGETHER.split(main)]):
        if person and person.replace(" ", "") == own.replace(" ", ""):
            return True
        if len(person) >= 4 and f" {person} " in f" {own} ":  # "米津玄師" on "Kenshi Yonezu 米津玄師"
            return True
    return False


def _plain(name: str) -> str:
    """Only the words, for comparing: "The Beyoncé & JAY-Z" becomes "beyonce and jay z"."""
    name = unicodedata.normalize("NFKD", name.replace("&", " and ").casefold())
    name = "".join(character for character in name if not unicodedata.combining(character))
    return " ".join(re.findall(r"[^\W_]+", name)).removeprefix("the ")


# --- Filenames --------------------------------------------------------------------

# ext4 and Android allow 255 bytes per name. Japanese text uses 3 bytes a character,
# so the limit is in bytes. The margin leaves room for " (12).mp3".
_MAX_STEM_BYTES = 180
_INVISIBLE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10))}


def file_stem(title: str, artist: str, fallback: str) -> str:
    """Build "Artist - Title" with nothing Windows, macOS, Linux or Android rejects."""
    text = f"{artist} - {title}" if artist.strip() else title
    text = unicodedata.normalize("NFC", text)
    text = _INVISIBLE.sub("", text)
    text = re.sub(r"\s*:\s+", " - ", text)
    text = re.sub(r"[\\/|:]", "-", text)
    text = text.replace('"', "'")
    text = re.sub(r"[<>?*]", "", text)
    text = re.sub(r"\s+", " ", text)
    text = _AUDIO_EXTENSION.sub("", text)
    text = text.encode("utf-8")[:_MAX_STEM_BYTES].decode("utf-8", errors="ignore")
    # A leading dot hides the file on Android and Linux, and Windows drops trailing dots.
    text = text.strip(" .")
    if not re.search(r"\w", text):
        return fallback
    if text.split(".")[0].strip().upper() in _WINDOWS_RESERVED:
        return f"_{text}"
    return text
