"""Cover art: black bars around the picture go, dark artwork stays whole."""

import shutil
import subprocess
from pathlib import Path

import pytest

from app.tagging import clean_thumbnail, cover_art

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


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
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", drawing, "-frames:v", "1", str(thumbnail)], check=True)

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
