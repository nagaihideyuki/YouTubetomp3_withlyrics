"""Runs real downloads, conversions and tagging against the fake YouTube."""

import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest
from mutagen.id3 import ID3

from app import library
from app.jobs import Queue

from .fake_youtube import VIDEOS, watch


def probe(mp3: Path) -> dict:
    command = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(mp3)]
    return json.loads(subprocess.run(command, capture_output=True, check=True).stdout)


def audio_stream(mp3: Path) -> dict:
    return next(s for s in probe(mp3)["streams"] if s["codec_type"] == "audio")


def cover_size_and_corner(mp3: Path, tmp_path: Path) -> tuple[int, int, str]:
    """Size of the embedded cover, and the colour of its top left corner."""
    [picture] = ID3(mp3).getall("APIC")
    assert picture.mime == "image/jpeg" and picture.type == 3
    image = tmp_path / "cover.jpg"
    image.write_bytes(picture.data)
    stream = probe(image)["streams"][0]
    command = ["ffmpeg", "-v", "error", "-i", str(image), "-vf", "crop=8:8:0:0,scale=1:1", "-f", "rawvideo"]
    pixel = subprocess.run([*command, "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    return stream["width"], stream["height"], "red" if pixel[0] > pixel[2] else "blue"


def saved(rig) -> list[str]:
    return sorted(p.name for p in rig.music.iterdir()) if rig.music.exists() else []


def convert(rig, *video_ids: str) -> None:
    rig.queue.add("\n".join(map(watch, video_ids)))
    rig.queue.start()
    rig.wait_until_done()


def test_a_messy_batch_from_start_to_finish(rig, tmp_path):
    parsed = rig.queue.add(
        f"""
        {watch('song0000001')}

        https://youtu.be/song0000002?si=abc
        {watch('private0001')}
        this is not a link
        {watch('song0000001')}&t=10
        {watch('removed0001')}
        {watch('song0000003')}
        {watch('broken00001')}
        {watch('forbidden01')}
        {watch('song0000004')}
        {watch('song0000005')}
        {watch('song0000006')}
        """
    )
    assert (len(parsed.links), len(parsed.duplicates), len(parsed.rejected)) == (10, 1, 1)
    rig.queue.start()
    rig.wait_until_done()

    # The list keeps the pasted order, and each failure explains itself.
    assert [(t["status"], t["error"]) for t in rig.queue.describe()] == [
        ("ready", None),
        ("ready", None),
        ("failed", "This video is private."),
        ("failed", "This video was removed or is unavailable."),
        ("ready", None),
        ("failed", "ffmpeg couldn't convert this audio."),
        (
            "failed",
            "YouTube refused the download (error 403). Restart the app to update yt-dlp, which usually fixes this.",
        ),
        ("ready", None),
        ("ready", None),
        ("ready", None),
    ]

    # Standalone MP3s only: no .zip, no .mp3.mp3, no .part, .webm or cover files.
    assert saved(rig) == [
        "AC-DC - AC-DC - 'Back' In Black - T.N.T.mp3",
        "Britney Spears - ...Baby One More Time.mp3",
        "Rick Astley - Never Gonna Give You Up (2).mp3",
        "Rick Astley - Never Gonna Give You Up.mp3",
        "The Beatles - Here Comes The Sun - Remastered 2009.mp3",
        "YOASOBI - 夜に駆ける.mp3",
    ]
    for name in saved(rig):
        mp3 = rig.music / name
        stream = audio_stream(mp3)
        assert (stream["codec_name"], stream["bit_rate"]) == ("mp3", "192000")
        assert float(stream["duration"]) == pytest.approx(3, abs=0.2)
        assert cover_size_and_corner(mp3, tmp_path) == (720, 720, "red")
        assert ID3(mp3).version == (2, 3, 0)
        assert not any("WRONG" in str(frame) for frame in ID3(mp3).values())

    # One lookup per video. Only the refused download asked for a second link.
    assert rig.youtube.lookups.pop("forbidden01") == 2
    assert set(rig.youtube.lookups.values()) == {1}


def test_tags(rig):
    convert(rig, "song0000002", "song0000003")

    single = ID3(rig.music / "YOASOBI - 夜に駆ける.mp3")
    assert single["TIT2"].text == ["夜に駆ける"]
    assert single["TPE1"].text == ["YOASOBI"]
    # Without its own album, Android would group it with everything else in the folder.
    assert single["TALB"].text == ["夜に駆ける"]
    assert single["TPE2"].text == ["YOASOBI"]

    on_album = ID3(rig.music / "The Beatles - Here Comes The Sun - Remastered 2009.mp3")
    assert on_album["TALB"].text == ["Abbey Road (Remastered)"]
    assert str(on_album["TDRC"]) == "1969"
    assert "TPE2" not in on_album  # guests on one song must not split up a real album


@pytest.mark.parametrize("kbps", [128, 320])
def test_other_bitrates(rig, kbps):
    rig.settings.update({"kbps": kbps})
    convert(rig, "song0000001")
    assert audio_stream(rig.music / saved(rig)[0])["bit_rate"] == f"{kbps}000"
    assert rig.track(0)["kbps"] == kbps


def test_full_frame_cover(rig, tmp_path):
    rig.settings.update({"square_covers": False})
    convert(rig, "song0000001")
    assert cover_size_and_corner(rig.music / saved(rig)[0], tmp_path) == (1280, 720, "blue")


def test_missing_thumbnail_still_gives_an_mp3(rig):
    convert(rig, "nothumb0001")
    assert rig.track(0)["status"] == "ready"
    assert "without cover art" in rig.track(0)["note"]
    assert not ID3(rig.music / "No Thumb - Song.mp3").getall("APIC")


def test_expired_link_is_renewed(rig):
    convert(rig, "expired0001")
    assert rig.track(0)["status"] == "ready"
    assert rig.youtube.lookups["expired0001"] == 2


def test_live_streams_are_refused(rig):
    convert(rig, "livestream1")
    assert "still running" in rig.track(0)["error"]
    assert saved(rig) == []


def test_nothing_converts_before_the_user_says_so(rig):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    assert (rig.track(0)["status"], rig.track(0)["title"]) == ("queued", "Never Gonna Give You Up")
    assert saved(rig) == []


# --- Editing ------------------------------------------------------------------------


def edited_file(rig) -> tuple[str, str, int]:
    [name] = saved(rig)
    id3 = ID3(rig.music / name)
    return name, f"{id3['TPE1']} | {id3['TIT2']} | {id3['TALB']}", len(id3.getall("APIC"))


EDITED = ("Someone Else - Better.mp3", "Someone Else | Better | Better", 1)


def test_edit_before_converting(rig):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    rig.queue.edit(rig.track(0)["id"], "  Better ", "Someone  Else")
    rig.queue.start()
    rig.wait_until_done()
    assert edited_file(rig) == EDITED


def test_edit_while_downloading(rig):
    rig.youtube.bytes_per_second = 60_000
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    rig.wait(lambda: rig.track(0)["status"] == "downloading" and (rig.track(0)["percent"] or 0) > 5)
    rig.queue.edit(rig.track(0)["id"], "Better", "Someone Else")
    rig.wait_until_done()
    assert edited_file(rig) == EDITED


def test_edit_after_converting(rig):
    convert(rig, "song0000001")
    rig.queue.edit(rig.track(0)["id"], "Better", "Someone Else")
    assert edited_file(rig) == EDITED
    assert rig.track(0)["file"] == "Someone Else - Better.mp3"
    assert audio_stream(rig.music / "Someone Else - Better.mp3")["bit_rate"] == "192000"


def test_edit_at_the_worst_moment_is_not_lost(rig, monkeypatch):
    """The tags are written but the file isn't registered yet, so an edit could slip through."""
    real_save = library.save
    edits = []

    def save_while_the_user_edits(*args):
        edit = threading.Thread(target=rig.queue.edit, args=(rig.track(0)["id"], "Better", "Someone Else"))
        edit.start()
        edits.append(edit)
        time.sleep(0.2)
        return real_save(*args)

    monkeypatch.setattr(library, "save", save_while_the_user_edits)
    convert(rig, "song0000001")
    edits[0].join(timeout=5)
    assert edited_file(rig) == EDITED


def test_title_clean_up_can_be_switched_off(rig):
    rig.queue.add("\n".join([watch("song0000001"), watch("song0000002")]))
    rig.wait_until_read()
    rig.queue.edit(rig.track(1)["id"], "Mine", "Me")
    rig.settings.update({"clean_titles": False})
    rig.queue.suggest_names_again()
    assert rig.track(0)["title"] == VIDEOS["song0000001"].title
    assert rig.track(1)["title"] == "Mine"  # an edit is never replaced


# --- Retry, remove, clear -------------------------------------------------------------


def test_retry_failed(rig, monkeypatch):
    convert(rig, "song0000001", "private0001", "removed0001")
    monkeypatch.setitem(rig.youtube.videos, "private0001", VIDEOS["song0000002"])
    assert rig.queue.retry() == 2
    rig.wait_until_done()
    assert [t["status"] for t in rig.queue.describe()] == ["ready", "ready", "failed"]
    assert saved(rig) == ["Rick Astley - Never Gonna Give You Up.mp3", "YOASOBI - 夜に駆ける.mp3"]


def test_retry_before_converting_only_reads_the_title(rig, monkeypatch):
    rig.queue.add(watch("private0001"))
    rig.wait(lambda: rig.track(0)["status"] == "failed")
    monkeypatch.setitem(rig.youtube.videos, "private0001", VIDEOS["song0000002"])
    rig.queue.retry()
    rig.wait_until_read()
    assert (rig.track(0)["status"], rig.track(0)["title"]) == ("queued", "夜に駆ける")
    assert saved(rig) == []


def test_clear_stops_the_download_and_the_app_keeps_working(rig):
    rig.youtube.bytes_per_second = 20_000
    rig.queue.add("\n".join([watch("song0000001"), watch("song0000002"), watch("song0000003")]))
    rig.queue.start()
    rig.wait(lambda: (rig.track(0)["percent"] or 0) > 5)
    rig.queue.clear()
    assert rig.queue.describe() == []

    rig.youtube.bytes_per_second = None
    convert(rig, "song0000004")
    assert saved(rig) == ["Rick Astley - Never Gonna Give You Up.mp3"]
    rig.wait(lambda: len(list(rig.queue._temp.iterdir())) == 1)  # cancelled tracks left nothing behind


def test_clear_keeps_finished_mp3s(rig):
    convert(rig, "song0000001")
    rig.queue.clear()
    assert saved(rig) == ["Rick Astley - Never Gonna Give You Up.mp3"]


def test_remove_one_and_add_it_again(rig):
    rig.queue.add("\n".join([watch("song0000001"), watch("song0000002")]))
    rig.wait_until_read()
    rig.queue.remove(rig.track(0)["id"])
    assert [t["title"] for t in rig.queue.describe()] == ["夜に駆ける"]
    assert len(rig.queue.add(watch("song0000001")).links) == 1


# --- Trouble with the output folder ------------------------------------------------------


def test_unusable_output_folder_fails_clearly_and_can_be_retried(rig, tmp_path):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    rig.music.rmdir()
    rig.music.write_text("a file where the folder should be")
    rig.queue.start()
    rig.wait_until_done()
    assert rig.track(0)["status"] == "failed"
    assert rig.track(0)["error"].startswith(f"Couldn't save to {rig.music}")

    rig.settings.update({"output_dir": str(tmp_path / "Other")})
    rig.queue.retry()
    rig.wait_until_done()
    assert [p.name for p in (tmp_path / "Other").iterdir()] == ["Rick Astley - Never Gonna Give You Up.mp3"]


def test_closing_removes_temporary_files(rig):
    rig.youtube.bytes_per_second = 20_000
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    rig.wait(lambda: (rig.track(0)["percent"] or 0) > 5)
    rig.queue.close()
    assert not rig.queue._temp.exists()
    assert saved(rig) == []


def test_leftovers_of_a_closed_window_are_removed_later(rig, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    old, recent, unrelated = (tmp_path / name for name in ("yt-to-mp3-old", "yt-to-mp3-recent", "something-else"))
    for folder in (old, recent, unrelated):
        (folder / "track").mkdir(parents=True)
    a_week_ago = time.time() - 7 * 24 * 3600
    for folder in (old, unrelated):
        os.utime(folder, (a_week_ago, a_week_ago))

    Queue(rig.downloader, rig.settings, rig.toolbox).close()

    assert not old.exists()
    assert recent.exists() and unrelated.exists()
