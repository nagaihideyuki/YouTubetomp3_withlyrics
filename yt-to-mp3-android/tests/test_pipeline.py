"""Runs real downloads, conversions and tagging against the fake YouTube."""

import base64
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest
from mutagen.id3 import ID3, Encoding

from converter import library

from .fake_youtube import VIDEOS, lyrics, watch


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
        {watch("song0000001")}

        https://youtu.be/song0000002?si=abc
        {watch("private0001")}
        this is not a link
        {watch("song0000001")}&t=10
        {watch("removed0001")}
        {watch("song0000003")}
        {watch("broken00001")}
        {watch("forbidden01")}
        {watch("song0000004")}
        {watch("song0000005")}
        {watch("song0000006")}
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
        ("failed", "ffmpeg couldn’t convert this audio."),
        ("failed", "YouTube refused the download (error 403). Update yt-dlp in Settings, then retry."),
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
        assert ID3(mp3).version == (2, 4, 0)
        assert not any("WRONG" in str(frame) for frame in ID3(mp3).values())

    # The phone's music library was told about each of them.
    assert sorted(rig.changed_files) == saved(rig)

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
    rig.app.settings.update({"kbps": kbps})
    convert(rig, "song0000001")
    assert audio_stream(rig.music / saved(rig)[0])["bit_rate"] == f"{kbps}000"
    assert rig.track(0)["kbps"] == kbps


def test_full_frame_cover(rig, tmp_path):
    rig.app.settings.update({"square_covers": False})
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
    # The music library has to forget the old name and read the new file.
    assert set(rig.changed_files[1:]) == {"Rick Astley - Never Gonna Give You Up.mp3", "Someone Else - Better.mp3"}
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
    assert rig.call("settings", clean_titles=False) == {"result": None}
    assert rig.track(0)["title"] == VIDEOS["song0000001"].title
    assert rig.track(1)["title"] == "Mine"  # an edit is never replaced


# --- Lyrics -----------------------------------------------------------------------------

LRC = "[00:00.50]The first line\n[00:01.25]The second line"
JAPANESE = "[00:00.50]一行目の歌詞\n[00:01.25]二行目の歌詞"
MINE = "[00:00.10]My own line"


def lyrics_in(rig, position: int = 0) -> tuple[str, list[tuple[str, int]]]:
    """The two kinds of lyrics in a finished MP3, "" and [] if they are missing."""
    id3 = ID3(rig.music / rig.track(position)["file"])
    words, timed = id3.getall("USLT"), id3.getall("SYLT")
    return words[0].text if words else "", timed[0].text if timed else []


def test_every_song_gets_the_best_lyrics_there_are(rig):
    convert(rig, "song0000001", "song0000002", "song0000003", "song0000005", "song0000006", "nothumb0001")
    assert [(t["status"], t["lyrics"]) for t in rig.queue.describe()] == [
        ("ready", "lrclib"),
        ("ready", "lrclib"),
        ("ready", "plain"),
        ("ready", "youtube"),
        ("ready", "none"),
        ("ready", "none"),
    ]
    assert lyrics_in(rig, 0) == (LRC, [("The first line", 500), ("The second line", 1250)])
    assert lyrics_in(rig, 1) == (JAPANESE, [("一行目の歌詞", 500), ("二行目の歌詞", 1250)])
    assert lyrics_in(rig, 2) == ("Only the words\nwithout times", [])
    assert lyrics_in(rig, 3)[1] == [(f"written en line {n}", 400 * n) for n in range(1, 7)]
    assert lyrics_in(rig, 4) == lyrics_in(rig, 5) == ("", [])
    for position, track in enumerate(rig.queue.describe()):
        assert track["lyrics_note"]
        assert rig.call("lyrics", track_id=track["id"]) == {"result": lyrics_in(rig, position)[0]}
    # Everything else is still there.
    id3 = ID3(rig.music / "YOASOBI - 夜に駆ける.mp3")
    assert (id3["TIT2"].text, id3["TPE1"].text, len(id3.getall("APIC"))) == (["夜に駆ける"], ["YOASOBI"], 1)


def test_automatic_captions_if_wanted(rig):
    assert rig.call("settings", auto_captions=True) == {"result": None}
    convert(rig, "song0000006")
    assert rig.track(0)["lyrics"] == "youtube"
    assert lyrics_in(rig)[1][0] == ("automatic en line 1", 400)


def test_lyrics_can_be_switched_off(rig):
    assert rig.call("settings", lyrics=False) == {"result": None}
    convert(rig, "song0000001", "song0000005")
    assert [t["lyrics"] for t in rig.queue.describe()] == [None, None]
    assert lyrics_in(rig, 0) == lyrics_in(rig, 1) == ("", [])
    assert rig.youtube.lyrics_requests == []


@pytest.mark.parametrize("trouble", ["LRCLIB is down", "YouTube refuses the captions", "an unexpected error"])
def test_trouble_with_lyrics_never_stops_a_song(rig, monkeypatch, trouble):
    def crash(*args):
        raise ZeroDivisionError("a mistake in this app")

    if trouble == "LRCLIB is down":
        rig.youtube.lyrics_refusal = (500, {})
        rig.youtube.captions_refused = True
    elif trouble == "YouTube refuses the captions":
        rig.youtube.captions_refused = True
    else:
        monkeypatch.setattr("converter.lyrics.is_same_song", crash)
        monkeypatch.setattr("converter.lyrics.readings", crash)
    convert(rig, "song0000005", "song0000004")
    assert [t["status"] for t in rig.queue.describe()] == ["ready", "ready"]
    assert rig.track(0)["lyrics"] == "none"
    assert ID3(rig.music / rig.track(0)["file"]).getall("APIC")
    expected = {
        "LRCLIB is down": "LRCLIB and YouTube didn’t answer.",
        "YouTube refuses the captions": "YouTube didn’t answer. The others don’t have this song.",
        "an unexpected error": "Something unexpected went wrong. ZeroDivisionError",
    }
    assert rig.track(0)["lyrics_note"].startswith(expected[trouble])


WORDS = {
    "song0000001": "We have been no strangers\n\nYou know how it goes, my friend",
    "song0000002": "沈むように　溶けてゆくように\n二人だけの空が広がる夜に",
    "nothumb0001": "Она сказала: «До встречи, мой друг»\n너 때문에 많이도 울었어",
}


def test_words_from_other_websites(rig):
    rig.youtube.lyrics = [lyrics("Here Comes The Sun - Remastered 2009", "The Beatles", LRC)]
    rig.youtube.websites["ovh"] = [
        lyrics("Never Gonna Give You Up", "Rick Astley", plain=f"<i>{WORDS['song0000001']}</i>12Embed")
    ]
    timed = {
        song: "[ar:Singer]\n" + "\n".join(f"[00:0{n}.00]{line}" for n, line in enumerate(words.split("\n")))
        for song, words in WORDS.items()
    }
    # The times of these are for longer recordings.
    rig.youtube.websites["netease"] = [lyrics("夜に駆ける", "YOASOBI", timed["song0000002"], seconds=6)]
    rig.youtube.websites["kugou"] = [lyrics("Song", "No Thumb", timed["nothumb0001"], seconds=6)]
    convert(rig, "song0000001", "song0000002", "nothumb0001", "song0000003", "expired0001")
    assert [(t["status"], t["lyrics"]) for t in rig.queue.describe()] == [
        ("ready", "ovh"),
        ("ready", "netease"),
        ("ready", "kugou"),
        ("ready", "lrclib"),
        ("ready", "none"),
    ]
    for position, words in enumerate(WORDS.values()):
        file = rig.music / rig.track(position)["file"]
        [frame] = ID3(file).getall("USLT")
        assert (frame.text, frame.encoding) == (words, Encoding.UTF8)
        assert words.encode() in file.read_bytes()
        assert not ID3(file).getall("SYLT")  # so a player shows plain text, and doesn't scroll by itself
    assert lyrics_in(rig, 3) == (LRC, [("The first line", 500), ("The second line", 1250)])
    assert lyrics_in(rig, 4) == ("", [])

    # They are still known after a restart, and the user's own lyrics can take their place.
    rig.close()
    rig.open()
    assert [t["lyrics"] for t in rig.queue.describe()] == ["ovh", "netease", "kugou", "lrclib", "none"]
    track_id = rig.track(0)["id"]
    assert rig.call("lyrics", track_id=track_id) == {"result": WORDS["song0000001"]}
    rig.call("save_lyrics", track_id=track_id, text=LRC)
    assert (rig.track(0)["lyrics"], lyrics_in(rig)[1]) == (
        "manual",
        [("The first line", 500), ("The second line", 1250)],
    )


def test_lyrics_with_times_from_other_websites(rig):
    netease = "[00:00.50]沈むように　溶けてゆくように\n[00:01.00]\n[00:01.25]二人だけの空が広がる夜に"
    kugou = "[00:00.50]Она сказала: «До встречи, мой друг»\n[00:01.25]너 때문에 많이도 울었어"
    rig.youtube.lyrics = [lyrics("夜に駆ける", "YOASOBI", plain=WORDS["song0000002"])]  # they come before these
    rig.youtube.websites["netease"] = [lyrics("夜に駆ける", "YOASOBI", f"[00:00.00] 作词 : Ayase\n{netease}")]
    rig.youtube.websites["kugou"] = [lyrics("Song", "No Thumb", f"[00:00.00]Song - No Thumb\n{kugou}")]
    convert(rig, "song0000002", "nothumb0001")
    assert [(t["status"], t["lyrics"]) for t in rig.queue.describe()] == [
        ("ready", "netease_synced"),
        ("ready", "kugou_synced"),
    ]
    assert lyrics_in(rig, 0) == (
        netease,
        [("沈むように 溶けてゆくように", 500), ("", 1000), ("二人だけの空が広がる夜に", 1250)],
    )
    assert lyrics_in(rig, 1) == (
        kugou,
        [("Она сказала: «До встречи, мой друг»", 500), ("너 때문에 많이도 울었어", 1250)],
    )
    for position in range(2):
        id3 = ID3(rig.music / rig.track(position)["file"])
        [words], [timed] = id3.getall("USLT"), id3.getall("SYLT")
        assert (words.encoding, timed.encoding, timed.format, timed.type) == (Encoding.UTF8, Encoding.UTF8, 2, 1)
    rig.close()
    rig.open()
    assert [t["lyrics"] for t in rig.queue.describe()] == ["netease_synced", "kugou_synced"]
    # The search by hand finds the same.
    assert rig.call("find_lyrics", track_id=rig.track(0)["id"])["result"]["kind"] == "netease_synced"


@pytest.mark.parametrize("trouble", ["refuses", "too much", "hangs", "drips", "nonsense"])
def test_other_websites_never_hold_up_the_queue(rig, monkeypatch, trouble):
    monkeypatch.setattr("converter.websites._SECONDS_PER_SONG", 0.4)
    rig.youtube.lyrics = []
    rig.youtube.website_trouble = dict.fromkeys(rig.youtube.websites, trouble)
    seconds_lost = []
    look = rig.queue._look_for_lyrics

    def measure(*args):
        start = time.monotonic()
        found = look(*args)
        seconds_lost.append(time.monotonic() - start)
        return found

    monkeypatch.setattr(rig.queue, "_look_for_lyrics", measure)
    convert(rig, "song0000001", "song0000003", "song0000004", "nothumb0001")
    assert [(t["status"], t["lyrics"]) for t in rig.queue.describe()] == [("ready", "none")] * 4
    assert max(seconds_lost[:2]) < 1.7
    assert max(seconds_lost[2:]) < 0.35  # by now they are left alone
    assert rig.track(3)["lyrics_note"].startswith("NetEase, KuGou and lyrics.ovh didn’t answer.")

    # A search by hand asks them again, and so does the queue after the phone was offline.
    rig.youtube.website_trouble = {}
    rig.youtube.websites["ovh"] = [lyrics("Never Gonna Give You Up", "Rick Astley", plain=WORDS["song0000001"])]
    assert rig.call("find_lyrics", track_id=rig.track(0)["id"])["result"]["kind"] == "ovh"


def test_after_a_pause_without_connection_all_websites_are_asked_again(rig):
    rig.youtube.lyrics = []
    rig.youtube.website_trouble = {"ovh": "too much"}
    convert(rig, "song0000001")
    assert rig.track(0)["lyrics"] == "none"
    rig.youtube.website_trouble = {}
    rig.youtube.websites["ovh"] = [lyrics("Never Gonna Give You Up", "Rick Astley", plain=WORDS["song0000001"])]
    rig.app.set_online(False)
    rig.app.set_online(True)
    convert(rig, "song0000004")
    assert rig.track(1)["lyrics"] == "ovh"


def test_own_lyrics_before_converting(rig):
    rig.queue.add("\n".join([watch("song0000001"), watch("song0000004")]))
    rig.wait_until_read()
    first, second = (t["id"] for t in rig.queue.describe())
    assert rig.call("save_lyrics", track_id=first, text=f"\ufeff{MINE}\r\n") == {"result": None}
    assert rig.call("save_lyrics", track_id=second, text=" \n") == {"result": None}  # skip them
    assert [t["lyrics"] for t in rig.queue.describe()] == ["manual", "none"]
    rig.queue.start()
    rig.wait_until_done()
    assert lyrics_in(rig, 0) == (MINE, [("My own line", 100)])
    assert lyrics_in(rig, 1) == ("", [])
    assert [t["lyrics"] for t in rig.queue.describe()] == ["manual", "none"]
    assert rig.youtube.lyrics_requests == []


@pytest.mark.parametrize("damage", ["half a character", "a folder in its place"])
def test_a_damaged_copy_of_the_lyrics_never_stops_a_song(rig, damage):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    rig.queue.save_lyrics(rig.track(0)["id"], MINE)
    file = rig.queue.find(rig.track(0)["id"]).lyrics_file
    if damage == "half a character":
        file.write_bytes(file.read_bytes() + "夜".encode()[:-1])
    else:
        file.unlink()
        file.mkdir()
    rig.queue.start()
    rig.wait_until_done()
    assert rig.track(0)["status"] == "ready"
    assert lyrics_in(rig)[0] == (MINE if damage == "half a character" else "")


def test_own_lyrics_win_even_if_they_come_while_the_app_is_looking(rig, monkeypatch):
    real_answer = rig.youtube._answer_about_lyrics

    def answer_after_the_user_is_done(*args):
        rig.queue.save_lyrics(rig.track(0)["id"], MINE)
        return real_answer(*args)

    monkeypatch.setattr(rig.youtube, "_answer_about_lyrics", answer_after_the_user_is_done)
    convert(rig, "song0000001")
    assert (rig.track(0)["lyrics"], lyrics_in(rig)[0]) == ("manual", MINE)


def test_lyrics_of_a_finished_song_can_be_changed_without_downloading_again(rig):
    convert(rig, "song0000001")
    track_id, file = rig.track(0)["id"], rig.track(0)["file"]
    sound = audio_stream(rig.music / file)
    rig.youtube.reachable = False
    rig.changed_files.clear()

    rig.call("save_lyrics", track_id=track_id, text=MINE)
    assert (rig.track(0)["lyrics"], lyrics_in(rig)) == ("manual", (MINE, [("My own line", 100)]))
    assert rig.changed_files == [file]  # so that players notice it
    assert audio_stream(rig.music / file) == sound

    rig.queue.edit(track_id, "Better", "Someone Else")
    assert edited_file(rig) == EDITED
    assert lyrics_in(rig)[0] == MINE

    rig.call("save_lyrics", track_id=track_id, text=f"[offset:-1500]\n{MINE}")  # all lines came too early
    assert lyrics_in(rig) == ("[00:01.60]My own line", [("My own line", 1600)])

    rig.call("save_lyrics", track_id=track_id, text="")
    assert (rig.track(0)["lyrics"], lyrics_in(rig)) == ("none", ("", []))
    assert rig.call("lyrics", track_id=track_id) == {"result": ""}


def test_searching_again_after_correcting_the_title(rig):
    rig.youtube.lyrics = [lyrics("Better", "Someone Else", LRC)]
    convert(rig, "song0000001")
    track_id = rig.track(0)["id"]
    assert rig.track(0)["lyrics"] == "none"
    rig.queue.edit(track_id, "Better", "Someone Else")

    found = rig.call("find_lyrics", track_id=track_id)["result"]
    assert (found["kind"], found["text"]) == ("lrclib", LRC)
    assert (rig.track(0)["lyrics"], lyrics_in(rig)[0]) == ("none", "")  # nothing changes before the user saves

    rig.call("save_lyrics", track_id=track_id, text=found["text"])
    assert (rig.track(0)["lyrics"], rig.track(0)["lyrics_note"]) == ("lrclib", found["note"])
    assert lyrics_in(rig)[0] == LRC
    rig.call("save_lyrics", track_id=track_id, text=LRC + "\n[00:02.00]One more")
    assert (rig.track(0)["lyrics"], rig.track(0)["lyrics_note"]) == ("manual", "You added these lyrics.")


def test_a_lyrics_file_from_the_phone(rig):
    data = base64.b64encode(JAPANESE.encode("cp932")).decode()
    assert rig.call("read_lyrics_file", data=data) == {"result": JAPANESE}
    data = base64.b64encode(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR").decode()
    assert "isn’t a text file" in rig.call("read_lyrics_file", data=data)["error"]


def test_changing_the_lyrics_of_a_deleted_song_says_so(rig):
    convert(rig, "song0000001")
    (rig.music / saved(rig)[0]).unlink()
    answer = rig.call("save_lyrics", track_id=rig.track(0)["id"], text=MINE)
    assert answer["error"].endswith("is no longer in YouTube, so it wasn’t changed.")
    assert rig.track(0)["lyrics"] == "lrclib"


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
    tracks = rig.private / "tracks"
    rig.wait(lambda: sum(folder.is_dir() for folder in tracks.iterdir()) == 1)  # cancelled tracks left nothing behind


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


# --- Trouble with the music folder ------------------------------------------------------


def test_unusable_folder_fails_clearly_and_can_be_retried(rig):
    rig.queue.add(watch("song0000001"))
    rig.wait_until_read()
    rig.music.write_text("a file where the folder should be")
    rig.queue.start()
    rig.wait_until_done()
    assert rig.track(0)["status"] == "failed"
    assert rig.track(0)["error"].startswith("Couldn’t save to Music/YouTube: ")

    rig.call("settings", folder="Other")
    rig.queue.retry()
    rig.wait_until_done()
    assert [p.name for p in (rig.phone_music / "Other").iterdir()] == ["Rick Astley - Never Gonna Give You Up.mp3"]


def test_editing_a_deleted_song_says_so(rig):
    convert(rig, "song0000001")
    (rig.music / saved(rig)[0]).unlink()
    answer = rig.call("edit", track_id=rig.track(0)["id"], title="Better", artist="")
    assert answer["error"].endswith("is no longer in YouTube, so it wasn’t changed.")
