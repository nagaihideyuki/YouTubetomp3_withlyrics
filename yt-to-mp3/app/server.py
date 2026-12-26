"""The web page and its API. Only reachable from this computer."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from flask import Flask, Response, abort, jsonify, request, send_file

from . import library
from .errors import UserError
from .jobs import Queue, UnknownTrack
from .settings import BITRATES, SettingsStore
from .tools import Toolbox

APP_ID = "yt-to-mp3"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def create_app(queue: Queue, settings: SettingsStore, toolbox: Toolbox) -> Flask:
    app = Flask(__name__)

    # --- Safety -------------------------------------------------------------------

    @app.before_request
    def refuse_other_websites() -> None:
        """Any website open in the browser can send requests to localhost. Refuse those."""
        if urlsplit(f"//{request.host}").hostname not in _LOCAL_HOSTS:
            abort(403)
        origin = request.headers.get("Origin")
        if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.host:
            abort(403)

    @app.after_request
    def restrict_page(response: Response) -> Response:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.errorhandler(UserError)
    def show_user_error(error: UserError) -> tuple[Response, int]:
        return jsonify(error=str(error)), 400

    @app.errorhandler(UnknownTrack)
    def show_unknown_track(_: UnknownTrack) -> tuple[Response, int]:
        return jsonify(error="That track is no longer in the queue."), 404

    # --- Page and state -------------------------------------------------------------

    @app.get("/")
    def page() -> Response:
        return app.send_static_file("index.html")

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"app": APP_ID}

    @app.get("/api/state")
    def state() -> Any:
        version = queue.version  # before reading the rest, so no change can be missed
        if request.args.get("since") == version:
            return "", 204
        current = settings.current
        return {
            "version": version,
            "tracks": queue.describe(),
            "settings": {
                "output_dir": str(current.output_dir),
                "output_dir_short": library.display_path(current.output_dir),
                "kbps": current.kbps,
                "bitrates": BITRATES,
                "clean_titles": current.clean_titles,
                "square_covers": current.square_covers,
            },
            "tools": {
                "ready": toolbox.ready,
                "checks": [
                    {
                        "name": tool.name,
                        "ok": tool.ok,
                        "version": tool.version,
                        "problem": tool.problem,
                        "fixes": tool.fixes,
                    }
                    for tool in toolbox.tools
                ],
                "ytdlp_version": toolbox.ytdlp_version,
                "ytdlp_old_days": toolbox.ytdlp_age_days if toolbox.ytdlp_is_old else None,
                "ytdlp_update": toolbox.ytdlp_update_command,
            },
        }

    @app.post("/api/tools/check")
    def check_tools() -> dict[str, bool]:
        toolbox.check()
        queue.refresh()
        return {"ready": toolbox.ready}

    # --- Queue --------------------------------------------------------------------

    @app.post("/api/tracks")
    def add_tracks() -> dict[str, Any]:
        parsed = queue.add(str(request.get_json().get("text", "")))
        return {
            "added": len(parsed.links),
            "duplicates": len(parsed.duplicates),
            "rejected": [{"line": r.line, "text": r.text, "reason": r.reason} for r in parsed.rejected],
        }

    @app.post("/api/queue/start")
    def start() -> dict[str, int]:
        return {"started": queue.start()}

    @app.post("/api/queue/retry")
    def retry_all() -> dict[str, int]:
        return {"retried": queue.retry()}

    @app.post("/api/queue/clear")
    def clear() -> dict[str, bool]:
        queue.clear()
        return {"ok": True}

    @app.post("/api/tracks/<track_id>/retry")
    def retry_one(track_id: str) -> dict[str, int]:
        return {"retried": queue.retry(queue.find(track_id).id)}

    @app.patch("/api/tracks/<track_id>")
    def edit(track_id: str) -> dict[str, bool]:
        names = request.get_json()
        queue.edit(track_id, str(names.get("title", "")), str(names.get("artist", "")))
        return {"ok": True}

    @app.delete("/api/tracks/<track_id>")
    def remove(track_id: str) -> dict[str, bool]:
        queue.remove(track_id)
        return {"ok": True}

    @app.get("/api/tracks/<track_id>/file")
    def download(track_id: str) -> Any:
        file = queue.find(track_id).file
        if file is None or not file.is_file():
            return jsonify(error="This MP3 is no longer in the output folder. It may have been moved or deleted."), 404
        return send_file(file, mimetype="audio/mpeg", as_attachment=True, download_name=file.name)

    @app.get("/api/tracks/<track_id>/cover")
    def cover(track_id: str) -> Any:
        picture = queue.find(track_id).picture
        if picture is None or not picture.is_file():
            abort(404)
        return send_file(picture, max_age=3600)

    # --- Settings and folders -------------------------------------------------------

    @app.patch("/api/settings")
    def change_settings() -> dict[str, bool]:
        changes = request.get_json()
        settings.update(changes)
        if "clean_titles" in changes:
            queue.suggest_names_again()
        queue.refresh()
        return {"ok": True}

    @app.get("/api/folders")
    def folders() -> dict[str, object]:
        return library.browse(request.args.get("path", ""))

    @app.post("/api/folder/open")
    def open_folder() -> dict[str, bool]:
        folder: Path = settings.current.output_dir
        try:
            library.open_in_file_manager(folder)
        except OSError as error:
            raise UserError(f"Couldn't open {folder}: {error.strerror or error}") from error
        return {"ok": True}

    return app
