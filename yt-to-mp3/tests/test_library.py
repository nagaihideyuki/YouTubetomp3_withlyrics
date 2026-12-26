import errno
from pathlib import Path

import pytest

from app import library
from app.errors import UserError
from app.settings import SettingsStore


def make(path: Path, content: bytes = b"audio") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def test_save_never_overwrites(tmp_path):
    music = tmp_path / "Music"
    make(music / "Song.mp3", b"mine")
    first = library.save(make(tmp_path / "a.mp3", b"one"), music, "Song")
    second = library.save(make(tmp_path / "b.mp3", b"two"), music, "Song")
    assert names(music) == ["Song (2).mp3", "Song (3).mp3", "Song.mp3"]
    assert (music / "Song.mp3").read_bytes() == b"mine"
    assert (first.read_bytes(), second.read_bytes()) == (b"one", b"two")


def test_save_to_another_drive(tmp_path, monkeypatch):
    real_replace = Path.replace

    def replace(self, target):
        if self.parent != Path(target).parent:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", replace)
    source = make(tmp_path / "temp" / "audio.mp3", b"one")
    saved = library.save(source, tmp_path / "Music", "Song")
    assert saved.read_bytes() == b"one"
    assert not source.exists()
    assert names(tmp_path / "Music") == ["Song.mp3"]


def test_failed_save_leaves_nothing_behind(tmp_path, monkeypatch):
    def fail(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(library, "_move", fail)
    with pytest.raises(OSError):
        library.save(make(tmp_path / "audio.mp3"), tmp_path / "Music", "Song")
    assert names(tmp_path / "Music") == []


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


def test_prepare_folder(tmp_path):
    assert library.prepare_folder(f'  "{tmp_path}/a/b"  ') == (tmp_path / "a/b").resolve()
    assert (tmp_path / "a/b").is_dir()
    file = make(tmp_path / "file")
    for bad, message in {"": "Enter a folder", "Music": "full path", str(file): "is a file"}.items():
        with pytest.raises(UserError, match=message):
            library.prepare_folder(bad)


def test_browse(tmp_path):
    for name in ("b", "A", ".hidden"):
        (tmp_path / name).mkdir()
    make(tmp_path / "song.mp3")
    listing = library.browse(str(tmp_path))
    assert [f["name"] for f in listing["folders"]] == ["A", "b"]
    assert listing["parent"] == str(tmp_path.parent)
    assert library.browse(str(tmp_path / "gone" / "deeper"))["path"] == str(tmp_path)


def test_settings_survive_a_restart(tmp_path):
    path = tmp_path / "data" / "settings.json"
    SettingsStore(path).update({"kbps": 320, "clean_titles": False, "output_dir": str(tmp_path / "音楽")})
    again = SettingsStore(path).current
    assert (again.kbps, again.clean_titles, again.output_dir) == (320, False, tmp_path / "音楽")


def test_unplugged_drive_keeps_the_setting(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"output_dir": "/nowhere/usb/Music", "kbps": 128}')
    current = SettingsStore(path).current
    assert (current.output_dir, current.kbps) == (Path("/nowhere/usb/Music"), 128)


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"kbps": 999, "output_dir": "/x"}'])
def test_damaged_settings_fall_back_to_defaults(tmp_path, content):
    path = tmp_path / "settings.json"
    path.write_text(content)
    assert SettingsStore(path).current.kbps == 192


def test_bad_settings_are_refused(tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    for bad in ({"kbps": 64}, {"unknown": 1}, {"output_dir": "relative"}):
        with pytest.raises(UserError):
            store.update(bad)
    assert store.current.kbps == 192
