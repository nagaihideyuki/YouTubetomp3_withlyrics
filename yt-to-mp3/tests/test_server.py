from urllib.parse import quote

from .fake_youtube import watch


def state(rig) -> dict:
    return rig.http.get("/api/state").get_json()


def convert(rig, *video_ids: str) -> list[dict]:
    rig.http.post("/api/tracks", json={"text": "\n".join(map(watch, video_ids))})
    rig.http.post("/api/queue/start", json={})
    rig.wait_until_done()
    return state(rig)["tracks"]


def test_page_loads(rig):
    page = rig.http.get("/")
    assert page.status_code == 200 and b"<title>" in page.data
    assert "default-src 'self'" in page.headers["Content-Security-Policy"]


def test_add_reports_what_was_skipped(rig):
    text = f"{watch('song0000001')}\n{watch('song0000001')}\nhello"
    assert rig.http.post("/api/tracks", json={"text": text}).get_json() == {
        "added": 1,
        "duplicates": 1,
        "rejected": [{"line": 3, "text": "hello", "reason": "Not a YouTube link"}],
    }


def test_state_is_only_sent_when_something_changed(rig):
    version = state(rig)["version"]
    assert rig.http.get(f"/api/state?since={version}").status_code == 204
    rig.http.post("/api/tracks", json={"text": watch("song0000001")})
    assert rig.http.get(f"/api/state?since={version}").status_code == 200


def test_download_one_mp3(rig):
    [track] = convert(rig, "song0000002")
    response = rig.http.get(f"/api/tracks/{track['id']}/file")
    assert response.data == (rig.music / "YOASOBI - 夜に駆ける.mp3").read_bytes()
    assert response.mimetype == "audio/mpeg"
    disposition = response.headers["Content-Disposition"]
    assert disposition.startswith("attachment")
    assert quote("夜に駆ける.mp3") in disposition


def test_download_after_the_file_was_deleted(rig):
    [track] = convert(rig, "song0000001")
    (rig.music / track["file"]).unlink()
    response = rig.http.get(f"/api/tracks/{track['id']}/file")
    assert response.status_code == 404
    assert "no longer in the output folder" in response.get_json()["error"]
    edit = rig.http.patch(f"/api/tracks/{track['id']}", json={"title": "New", "artist": ""})
    assert edit.status_code == 400
    assert "no longer in" in edit.get_json()["error"]


def test_edit_retry_remove_clear(rig):
    song, private = convert(rig, "song0000001", "private0001")
    assert rig.http.patch(f"/api/tracks/{song['id']}", json={"title": "New", "artist": "Me"}).status_code == 200
    assert (rig.music / "Me - New.mp3").exists()
    assert rig.http.patch(f"/api/tracks/{song['id']}", json={"title": "  ", "artist": "Me"}).status_code == 400
    assert rig.http.post(f"/api/tracks/{private['id']}/retry", json={}).get_json() == {"retried": 1}
    assert rig.http.post(f"/api/tracks/{song['id']}/retry", json={}).get_json() == {"retried": 0}
    assert rig.http.delete(f"/api/tracks/{private['id']}").status_code == 200
    assert rig.http.delete(f"/api/tracks/{private['id']}").status_code == 404
    rig.http.post("/api/queue/clear", json={})
    assert state(rig)["tracks"] == []


def test_cover_preview(rig):
    rig.http.post("/api/tracks", json={"text": watch("song0000001")})
    rig.wait_until_read()
    [track] = state(rig)["tracks"]
    assert track["has_cover"]
    assert rig.http.get(f"/api/tracks/{track['id']}/cover").mimetype == "image/jpeg"


def test_settings_and_folders(rig, tmp_path):
    folder = tmp_path / "Phone sync"
    assert rig.http.patch("/api/settings", json={"output_dir": str(folder), "kbps": 320}).status_code == 200
    assert state(rig)["settings"]["output_dir"] == str(folder)
    assert folder.is_dir()
    refused = rig.http.patch("/api/settings", json={"kbps": 256})
    assert (refused.status_code, refused.get_json()["error"]) == (400, "Choose one of 128, 192, 320 kbps.")
    listing = rig.http.get("/api/folders", query_string={"path": str(tmp_path)}).get_json()
    assert "Phone sync" in [f["name"] for f in listing["folders"]]


def test_other_websites_cannot_use_the_app(rig):
    evil = {"Origin": "https://evil.example"}
    assert rig.http.post("/api/queue/clear", json={}, headers=evil).status_code == 403
    assert rig.http.post("/api/queue/clear", json={}, headers={"Origin": "null"}).status_code == 403
    assert rig.http.get("/api/state", headers={"Host": "evil.example"}).status_code == 403  # DNS rebinding
    assert rig.http.post("/api/queue/clear", json={}, headers={"Origin": "http://localhost"}).status_code == 200
    # A plain HTML form on another site can't send JSON.
    assert rig.http.post("/api/tracks", data={"text": watch("song0000001")}).status_code == 415
