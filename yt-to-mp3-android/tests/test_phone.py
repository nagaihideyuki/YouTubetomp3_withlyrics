"""What only matters on a phone: being closed at any moment, being offline, and the notification."""

import json
import os
import threading
import time

import pytest
from mutagen.id3 import ID3

from .fake_youtube import watch
from .test_pipeline import convert, edited_file, saved

NEVER_GONNA = "Rick Astley - Never Gonna Give You Up.mp3"


def restart(rig) -> None:
    """Android closed the app, and the user opens it again."""
    rig.close()
    rig.open()


# --- Closed by Android --------------------------------------------------------------


def test_the_list_survives(rig):
    convert(rig, "song0000001", "private0001", "nothumb0001")
    rig.queue.add(watch("song0000002"))
    rig.wait_until_read()
    rig.queue.edit(rig.track(3)["id"], "Mine", "Me")
    before = rig.queue.describe()

    restart(rig)
    after = rig.queue.describe()
    assert after == before
    assert [t["status"] for t in after] == ["ready", "failed", "ready", "queued"]
    assert [t["has_cover"] for t in after] == [True, False, False, True]

    # Nothing is looked up again until it's needed, so opening the app doesn't annoy YouTube.
    rig.youtube.lookups.clear()
    time.sleep(0.3)
    assert not rig.youtube.lookups
    assert saved(rig) == ["No Thumb - Song.mp3", NEVER_GONNA]


def test_finished_songs_can_still_be_edited(rig):
    convert(rig, "song0000001")
    restart(rig)
    rig.queue.edit(rig.track(0)["id"], "Better", "Someone Else")
    assert edited_file(rig) == ("Someone Else - Better.mp3", "Someone Else | Better | Better", 1)


def test_lyrics_survive_too(rig):
    rig.queue.add("\n".join([watch("song0000002"), watch("song0000004")]))
    rig.wait_until_read()
    rig.queue.save_lyrics(rig.track(0)["id"], "[00:01.00]Mine")
    convert(rig, "song0000001")
    before = [(t["lyrics"], t["lyrics_note"], rig.queue.lyrics(t["id"])) for t in rig.queue.describe()]
    restart(rig)
    after = [(t["lyrics"], t["lyrics_note"], rig.queue.lyrics(t["id"])) for t in rig.queue.describe()]
    assert after == before
    assert [kind for kind, _, _ in after] == ["manual", "lrclib", "lrclib"]


def test_a_list_from_version_1_1_still_works(rig):
    """It knows nothing of lyrics."""
    rig.call("settings", lyrics=False)
    convert(rig, "song0000001")
    rig.queue.add(watch("song0000002"))
    rig.wait_until_read()
    before = rig.queue.describe()
    rig.close()
    list_file = rig.private / "tracks" / "list.json"
    settings_file = rig.private / "settings.json"
    old_list = [
        {name: value for name, value in track.items() if not name.startswith("lyrics")}
        for track in json.loads(list_file.read_text())
    ]
    list_file.write_text(json.dumps(old_list))
    old_settings = {"folder": "YouTube", "kbps": 320, "clean_titles": True, "square_covers": False}
    settings_file.write_text(json.dumps(old_settings))

    rig.open()
    assert rig.queue.describe() == before
    current = rig.call("state")["result"]["settings"]
    assert (current["kbps"], current["square_covers"]) == (320, False)
    assert (current["lyrics"], current["auto_captions"]) == (True, False)

    # Lyrics can be added to a song that was converted before the update.
    track_id = rig.track(0)["id"]
    rig.call("save_lyrics", track_id=track_id, text=rig.call("find_lyrics", track_id=track_id)["result"]["text"])
    assert rig.track(0)["lyrics"] == "lrclib"
    assert ID3(rig.music / saved(rig)[0]).getall("SYLT")


def test_an_edited_album_track_stays_on_its_album(rig):
    convert(rig, "song0000003")
    restart(rig)
    rig.queue.edit(rig.track(0)["id"], "Sun", "The Beatles")
    assert edited_file(rig)[1] == "The Beatles | Sun | Abbey Road (Remastered)"


def test_a_cut_off_conversion_starts_again_by_itself(rig):
    rig.youtube.bytes_per_second = 20_000
    rig.queue.add("\n".join([watch("song0000001"), watch("song0000002")]))
    rig.queue.start()
    rig.wait(lambda: (rig.track(0)["percent"] or 0) > 5)
    folder = rig.private / "tracks" / rig.track(0)["id"]
    rig.close()
    (folder / "audio.webm.part").write_text("half a song")

    rig.youtube.bytes_per_second = None
    rig.open()
    assert not (folder / "audio.webm.part").exists()
    assert rig.queue.describe_batch()["running"]
    rig.wait_until_done()
    assert saved(rig) == [NEVER_GONNA, "YOASOBI - 夜に駆ける.mp3"]


def test_leftover_folders_are_removed(rig):
    leftover = rig.private / "tracks" / "abc123"
    leftover.mkdir()
    restart(rig)
    assert not leftover.exists()


@pytest.mark.parametrize("damage", ["", "{", "[1]", "{}", '[{"id": "x"}]'])
def test_a_damaged_list_does_not_stop_the_app(rig, damage):
    rig.close()
    (rig.private / "tracks" / "list.json").write_text(damage)
    rig.open()
    assert rig.queue.describe() == []
    convert(rig, "song0000001")
    assert saved(rig) == [NEVER_GONNA]


# --- Offline ------------------------------------------------------------------------


def test_songs_wait_while_the_phone_is_offline(rig):
    rig.app.set_online(False)
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    time.sleep(0.3)
    assert rig.track(0)["status"] == "queued"
    assert rig.queue.describe_batch() | {"online": False, "running": True} == rig.queue.describe_batch()
    rig.app.set_online(True)
    rig.wait_until_done()
    assert saved(rig) == [NEVER_GONNA]


def test_losing_the_connection_halfway_is_not_a_failure(rig):
    rig.youtube.bytes_per_second = 20_000
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    rig.wait(lambda: (rig.track(0)["percent"] or 0) > 5)
    rig.app.set_online(False)
    rig.youtube.reachable = False
    rig.wait(lambda: rig.track(0)["status"] == "queued")
    assert rig.track(0)["error"] is None

    rig.youtube.bytes_per_second = None
    rig.youtube.reachable = True
    rig.app.set_online(True)
    rig.wait_until_done()
    assert saved(rig) == [NEVER_GONNA]


def test_a_song_fails_before_android_notices_that_the_connection_is_gone(rig):
    rig.youtube.reachable = False
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    time.sleep(0.5)
    rig.app.set_online(False)
    time.sleep(0.2)
    assert (rig.track(0)["status"], rig.track(0)["error"]) == ("queued", None)

    rig.youtube.reachable = True
    rig.app.set_online(True)
    rig.wait_until_done()
    assert saved(rig) == [NEVER_GONNA]


def test_an_unreachable_youtube_fails_with_a_reason(rig, monkeypatch):
    monkeypatch.setattr("converter.jobs._NOTICE_SECONDS", 0.2)
    rig.youtube.reachable = False
    convert(rig, "song0000001")
    assert rig.track(0)["error"] == "Couldn’t reach YouTube. Check your internet connection, then retry."


def test_opening_the_app_offline(rig):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    rig.queue.start()
    rig.close()
    rig.youtube.lookups.clear()
    rig.open(online=False)
    time.sleep(0.3)
    assert rig.track(0)["status"] in ("queued", "ready")
    assert not rig.youtube.lookups


def test_a_short_interruption_is_picked_up_where_it_broke_off(rig):
    rig.youtube.bytes_per_second = 20_000
    rig.queue.add(watch("song0000001"))
    rig.queue.start()
    rig.wait(lambda: (rig.track(0)["percent"] or 0) > 5)
    rig.youtube.break_once()
    rig.youtube.bytes_per_second = None
    rig.wait_until_done()
    assert saved(rig) == [NEVER_GONNA]
    assert rig.youtube.lookups["song0000001"] == 1


# --- Storage --------------------------------------------------------------------------


def test_only_the_newest_player_scripts_are_kept(rig):
    cache = rig.private / "yt-dlp-cache"
    (cache / "2020.01.01" / "challenge-solver").mkdir(parents=True)
    folder = cache / rig.app.engine.version / "challenge-solver"
    folder.mkdir(parents=True)
    for age in range(5):
        file = folder / f"player,3A{age}.json"
        file.write_text("{}")
        os.utime(file, (time.time() - age, time.time() - age))
    (folder / "lib.json").write_text("{}")
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    assert sorted(file.name for file in folder.iterdir()) == ["lib.json", *(f"player,3A{age}.json" for age in range(3))]
    assert [folder.name for folder in cache.iterdir()] == [rig.app.engine.version]


# --- The notification and the page -----------------------------------------------------


def test_a_batch_is_everything_since_the_queue_stood_still(rig):
    convert(rig, "song0000001", "private0001")
    batch = rig.queue.describe_batch()
    assert batch == {
        "running": False, "online": True, "total": 2, "ready": 1, "failed": 1, "percent": 100, "now": "",
    }  # fmt: skip

    rig.youtube.bytes_per_second = 30_000
    rig.queue.add("\n".join([watch("song0000002"), watch("song0000003")]))
    rig.queue.start()
    rig.wait(lambda: rig.queue.describe_batch()["now"])
    batch = rig.queue.describe_batch()
    assert (batch["running"], batch["total"], batch["ready"], batch["now"]) == (True, 2, 0, "夜に駆ける")
    assert batch["percent"] < 50
    rig.youtube.bytes_per_second = None
    rig.wait_until_done()
    assert rig.queue.describe_batch()["ready"] == 2


def test_state_answers_as_soon_as_something_changes(rig):
    first = rig.call("state")["result"]
    assert first["tracks"] == []
    assert first["settings"]["folder_shown"] == "Music/YouTube"
    assert [tool["name"] for tool in first["tools"]] == ["ffmpeg", "ffprobe", "QuickJS"]
    assert not any(tool["problem"] for tool in first["tools"])

    threading.Timer(0.3, rig.queue.add, [watch("song0000001")]).start()
    began = time.monotonic()
    second = rig.call("state", since=first["version"])["result"]
    assert 0.2 < time.monotonic() - began < 5
    assert len(second["tracks"]) == 1


def test_state_answers_after_a_while_even_if_nothing_changes(rig, monkeypatch):
    monkeypatch.setattr("converter.app._LONGEST_WAIT_SECONDS", 0.1)
    version = rig.call("state")["result"]["version"]
    assert rig.call("state", since=version) == {"result": {"version": version}}


def test_actions(rig):
    answer = rig.call("add", text=f"{watch('song0000001')}\nhttps://youtu.be/song0000001\nhello")
    assert answer == {
        "result": {
            "added": 1,
            "duplicates": 1,
            "waiting": 1,
            "rejected": [{"text": "hello", "reason": "Not a YouTube link"}],
        }
    }
    rig.wait_until_read()
    track_id = rig.track(0)["id"]
    assert rig.call("edit", track_id=track_id, title=" ", artist="") == {"error": "The title can’t be empty."}
    assert rig.call("start") == {"result": 1}
    rig.wait_until_done()
    assert rig.call("remove", track_id=track_id) == {"result": None}
    assert rig.call("remove", track_id=track_id) == {"error": "That song is no longer in the list."}
    assert rig.call("clear") == {"result": None}
    assert rig.call("settings", kbps=1)["error"].startswith("Choose one of")
    assert "unexpected" in rig.call("nonsense")["error"]


def test_a_program_that_does_not_start_stops_the_queue_and_says_why(rig):
    working = (rig.programs / "ffprobe").readlink()
    (rig.programs / "ffprobe").unlink()
    try:
        rig.call("check_tools")
        rig.queue.add(watch("song0000001"))
        problem = rig.call("state")["result"]["tools"][1]["problem"]
        assert "doesn’t start on this phone" in problem
        time.sleep(0.2)
        assert not rig.track(0)["has_names"]
    finally:
        (rig.programs / "ffprobe").symlink_to(working)
    rig.call("check_tools")
    rig.wait_until_read()


def test_the_android_side_gets_the_batch_as_json(rig):
    batch = json.loads(rig.app.batch("", 0))
    assert batch["version"] == rig.queue.version and batch["running"] is False
