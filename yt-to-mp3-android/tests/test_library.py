import errno
import json
import shutil
from pathlib import Path

import pytest

from converter import library
from converter.errors import UserError
from converter.settings import SettingsStore


def make(path: Path, content: bytes = b"audio") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_save_never_overwrites(tmp_path):
    music = tmp_path / "Music" / "YouTube"
    make(music / "Song.mp3", b"mine")
    source = make(tmp_path / "a.mp3", b"one")
    first = library.save(source, music, "Song")
    second = library.save(make(tmp_path / "b.mp3", b"two"), music, "Song")
    assert names(music) == ["Song (2).mp3", "Song (3).mp3", "Song.mp3"]
    assert (music / "Song.mp3").read_bytes() == b"mine"
    assert (first.read_bytes(), second.read_bytes()) == (b"one", b"two")
    assert not source.exists()


def test_failed_save_leaves_nothing_behind(tmp_path, monkeypatch):
    def fail(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", fail)
    source = make(tmp_path / "audio.mp3")
    with pytest.raises(OSError):
        library.save(source, tmp_path / "Music", "Song")
    assert names(tmp_path / "Music") == []
    assert source.exists()


def test_rename(tmp_path):
    song = make(tmp_path / "Old.mp3")
    make(tmp_path / "Taken.mp3", b"other")
    assert library.rename(song, "Old") == song
    song = library.rename(song, "New")
    assert song.name == "New.mp3"
    song = library.rename(song, "Taken")
    assert song.name == "Taken (2).mp3"
    assert library.rename(song, "Taken") == song  # already has that name, only numbered
    assert (tmp_path / "Taken.mp3").read_bytes() == b"other"
    assert names(tmp_path) == ["Taken (2).mp3", "Taken.mp3"]


@pytest.mark.parametrize(
    ("typed", "folder"),
    [
        ("YouTube", "YouTube"),
        ("  Rock / Live  ", "Rock/Live"),
        ("Music/YouTube", "YouTube"),
        ("/music/Rock/", "Rock"),
        ("", ""),  # straight into Music
        ("Music", ""),
        ("../../secret", "secret"),
        ('AC/DC: "Best"?', "AC/DC Best"),
        ("音楽", "音楽"),
    ],
)
def test_prepare_folder(tmp_path, typed, folder):
    music = tmp_path / "Music"
    assert library.prepare_folder(music, typed) == folder
    assert (music / folder).is_dir()
    assert names(tmp_path) == ["Music"]


def test_folder_name_taken_by_a_file(tmp_path):
    make(tmp_path / "Music" / "song")
    with pytest.raises(UserError, match="song is a file"):
        library.prepare_folder(tmp_path / "Music", "song")


def test_settings_survive_a_restart(tmp_path):
    path = tmp_path / "settings.json"
    SettingsStore(path, tmp_path / "Music").update({"kbps": 320, "clean_titles": False, "folder": "音楽/ロック"})
    again = SettingsStore(path, tmp_path / "Music")
    assert (again.current.kbps, again.current.clean_titles, again.current.square_covers) == (320, False, True)
    assert (again.output_dir, again.output_name) == (tmp_path / "Music/音楽/ロック", "Music/音楽/ロック")


def test_default_folder(tmp_path):
    settings = SettingsStore(tmp_path / "settings.json", tmp_path / "Music")
    assert (settings.output_name, settings.current.kbps) == ("Music/YouTube", 192)


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"kbps": 999}', '{"unknown": 1}'])
def test_damaged_settings_fall_back_to_defaults(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert SettingsStore(path, tmp_path / "Music").current.kbps == 192


def test_bad_settings_are_refused(tmp_path):
    store = SettingsStore(tmp_path / "settings.json", tmp_path / "Music")
    for bad in ({"kbps": 64}, {"kbps": "192"}, {"unknown": 1}):
        with pytest.raises(UserError):
            store.update(bad)
    assert store.current.kbps == 192
    store.update({"kbps": 128})
    assert json.loads((tmp_path / "settings.json").read_text())["kbps"] == 128
