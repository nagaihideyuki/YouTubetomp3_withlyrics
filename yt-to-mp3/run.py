#!/usr/bin/env python3
"""Start the app with:  python run.py"""

import sys

if sys.version_info < (3, 11):
    sys.exit("This app needs Python 3.11 or newer, and this is Python %d.%d." % sys.version_info[:2])

import argparse
import http.client
import json
import logging
import logging.handlers
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"

try:
    import waitress

    from app.downloader import Downloader
    from app.jobs import Queue
    from app.library import display_path
    from app.server import APP_ID, create_app
    from app.settings import SettingsStore
    from app.tools import Toolbox
except ImportError as error:
    sys.exit(
        f"\nA Python package is missing ({error.name or error}).\n"
        "Install everything with this command, which needs an internet connection:\n\n"
        f'  "{sys.executable}" -m pip install -r "{HERE / "requirements.txt"}"\n'
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert YouTube links into tagged MP3 files.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="don't open the page automatically")
    options = parser.parse_args()
    url = f"http://127.0.0.1:{options.port}"

    sys.stdout.reconfigure(errors="replace")  # old Windows consoles can't print every folder name
    set_up_logging()

    occupant = who_is_on(options.port)
    if occupant == APP_ID:
        print(f"The app is already running at {url}")
        if not options.no_browser:
            webbrowser.open(url)
        return
    if occupant:
        sys.exit(f"Port {options.port} is used by another program. Try:  python run.py --port {options.port + 1}")

    toolbox = Toolbox()
    settings = SettingsStore(DATA / "settings.json")
    queue = Queue(Downloader(toolbox), settings, toolbox)
    server = waitress.create_server(create_app(queue, settings, toolbox), host="127.0.0.1", port=options.port)

    print_summary(toolbox, settings, url)
    if not options.no_browser:
        webbrowser.open(url)
    try:
        server.run()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nStopping.")
        server.close()
        queue.close()


def print_summary(toolbox: Toolbox, settings: SettingsStore, url: str) -> None:
    print("\nYouTube to MP3\n")
    for tool in toolbox.tools:
        print(f"  {tool.name:<19} {tool.version if tool.ok else 'MISSING: ' + tool.problem}")
        for fix in tool.fixes:
            print(f"  {'':<19}   {fix}")
    print(f"  {'yt-dlp':<19} {toolbox.ytdlp_version}")
    if toolbox.ytdlp_is_old:
        print(f"  {'':<19}   {toolbox.ytdlp_age_days} days old. If downloads fail, update it with:")
        print(f"  {'':<19}   {toolbox.ytdlp_update_command}")
    if not toolbox.ready:
        print("\nSetup isn't finished. Install what's missing, then press Check again on the page.")
    print(f"\nPage:       {url}")
    print(f"Saving to:  {display_path(settings.current.output_dir)}")
    print(f"Log file:   {DATA / 'app.log'}")
    print("Press Ctrl+C to stop.\n")


def set_up_logging() -> None:
    DATA.mkdir(exist_ok=True)
    file = logging.handlers.RotatingFileHandler(DATA / "app.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    file.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
    screen = logging.StreamHandler()
    screen.setLevel(logging.INFO)
    screen.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
    logging.basicConfig(level=logging.WARNING, handlers=[file, screen])
    logging.getLogger("app").setLevel(logging.DEBUG)
    logging.getLogger("waitress").setLevel(logging.ERROR)


def who_is_on(port: int) -> str:
    """Name of the app using this port, "unknown" for a stranger, "" if the port is free."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/api/ping")
        return json.loads(connection.getresponse().read()).get("app", "unknown")
    except (http.client.HTTPException, ValueError, AttributeError):
        return "unknown"
    except OSError:
        return ""
    finally:
        connection.close()


if __name__ == "__main__":
    main()
