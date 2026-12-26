"""Lyrics in the tags, and cover art without black bars."""

import shutil
import subprocess
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TYER

from converter.tagging import Tags, clean_thumbnail, cover_art, update_lyrics, update_names, write_tags

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")

LRC = "[ti:夜に駆ける]\n[00:01.50]沈むように\n[00:03.00]\n[00:04.25]Où est l’été? 하늘 🎵"


@pytest.fixture
def mp3(tmp_path) -> Path:
    path = tmp_path / "song.mp3"
    sound = ("-f", "lavfi", "-i", "sine=duration=1", "-c:a", "libmp3lame")
    subprocess.run(["ffmpeg", "-v", "error", *sound, str(path)], check=True)
    return path


def lyrics_in(mp3: Path) -> tuple[list[str], list[list[tuple[str, int]]]]:
    id3 = ID3(mp3)
    return [frame.text for frame in id3.getall("USLT")], [frame.text for frame in id3.getall("SYLT")]


# --- Lyrics ---------------------------------------------------------------------------


def test_lyrics_with_times_are_written_twice(mp3):
    write_tags(mp3, Tags("夜に駆ける", "YOASOBI"), None, LRC)
    id3 = ID3(mp3)
    assert id3.version == (2, 4, 0)

    [words] = id3.getall("USLT")
    assert (words.text, words.encoding, words.lang, words.desc) == (LRC, 3, "XXX", "")  # 3 is UTF-8

    [timed] = id3.getall("SYLT")
    assert timed.text == [("沈むように", 1500), ("", 3000), ("Où est l’été? 하늘 🎵", 4250)]
    assert (timed.encoding, timed.lang, timed.desc) == (3, "XXX", "")
    assert (timed.format, timed.type) == (2, 1)  # milliseconds, lyrics

    assert LRC.encode() in mp3.read_bytes()


def test_plain_words_only_fit_into_one_of_them(mp3):
    write_tags(mp3, Tags("Song", "Singer"), None, "Only words")
    assert lyrics_in(mp3) == (["Only words"], [])


def test_lyrics_of_a_finished_file_can_be_changed_and_removed(mp3):
    write_tags(mp3, Tags("Song", "Singer", year=1999), b"\xff\xd8\xff", LRC)
    update_names(mp3, Tags("Other", "Singer"))
    assert lyrics_in(mp3)[0] == [LRC]

    update_lyrics(mp3, "[00:02.00]New")
    assert lyrics_in(mp3) == (["[00:02.00]New"], [[("New", 2000)]])
    update_lyrics(mp3, "")
    assert lyrics_in(mp3) == ([], [])

    id3 = ID3(mp3)
    assert (id3["TIT2"].text, str(id3["TDRC"]), len(id3.getall("APIC"))) == (["Other"], "1999", 1)


def test_files_from_older_versions_of_the_app(mp3):
    """They have ID3v2.3 tags in UTF-16."""
    old = ID3()
    old.add(TIT2(encoding=1, text="夜に駆ける"))
    old.add(TYER(encoding=0, text="1969"))
    old.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="Cover", data=b"\xff\xd8\xff"))
    old.save(mp3, v2_version=3)
    update_lyrics(mp3, LRC)
    new = ID3(mp3, translate=False)
    assert (new.version, new["TIT2"].text, len(new.getall("APIC"))) == ((2, 4, 0), ["夜に駆ける"], 1)
    assert (str(new["TDRC"]), str(new["TYER"])) == ("1969", "1969")  # Android only looks at the second one
    assert new.getall("USLT")[0].text == LRC


# --- Cover art --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("picture", "frame", "square", "full"),
    [
        ((1280, 720), (1280, 720), (720, 720), (1280, 720)),
        ((640, 360), (640, 480), (356, 356), (640, 356)),  # widescreen in an old 4:3 thumbnail
        ((1280, 536), (1280, 720), (532, 532), (1280, 532)),  # cinema format
        ((404, 720), (1280, 720), (400, 400), (400, 720)),  # vertical video
        ((500, 500), (1280, 720), (496, 496), (496, 496)),  # album cover on black
        ((480, 360), (480, 360), (360, 360), (480, 360)),  # really 4:3
        ((500, 100), (1280, 720), (720, 720), (1280, 720)),  # a line of text on black
        ((2, 2), (1280, 720), (720, 720), (1280, 720)),  # practically all black
    ],
)
def test_black_bars(tmp_path, picture, frame, square, full):
    thumbnail = tmp_path / "thumbnail.webp"
    drawing = "color=0x8899aa:s={}x{},pad={}:{}:(ow-iw)/2:(oh-ih)/2:black".format(*picture, *frame)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", drawing, "-frames:v", "1", str(thumbnail)], check=True
    )

    def size(image: Path) -> tuple[int, ...]:
        assert image.read_bytes().startswith(b"\xff\xd8\xff")  # JPEG
        command = ["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(image)]
        return tuple(map(int, subprocess.run(command, capture_output=True, text=True, check=True).stdout.split(",")))

    picture = clean_thumbnail(thumbnail)
    assert size(picture) == full
    cover = tmp_path / "cover.jpg"
    cover.write_bytes(cover_art(picture, square=True))
    assert size(cover) == square
    assert cover_art(picture, square=False) == picture.read_bytes()


def test_broken_thumbnail_means_no_cover(tmp_path):
    broken = tmp_path / "broken.webp"
    broken.write_bytes(b"not an image")
    assert clean_thumbnail(broken) is None


def test_failed_crop_keeps_the_whole_picture(tmp_path):
    picture = tmp_path / "picture.jpg"
    picture.write_bytes(b"ffmpeg can't read this")
    assert cover_art(picture, square=True) == b"ffmpeg can't read this"
