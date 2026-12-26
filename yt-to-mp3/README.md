# YouTube to MP3

Paste a list of YouTube links and get tagged MP3s with cover art, saved straight into a folder. Everything runs on your own computer, without an account or API key.

## Install

| | Windows | macOS | Ubuntu, Debian |
|---|---|---|---|
| Python 3.11 or newer | `winget install --id Python.Python.3.13 -e` | `brew install python` | `sudo apt install python3 python3-venv` |
| ffmpeg, which includes ffprobe | `winget install --id Gyan.FFmpeg -e` | `brew install ffmpeg` | `sudo apt install ffmpeg` |

You also need Deno, or Node.js 22 or newer. yt-dlp uses it to read YouTube. If you have neither, the app shows a command that installs Deno just for itself.

## Start

- **Windows:** double-click `start.bat`. If Windows warns about an unknown publisher, choose Run, or More info and then Run anyway.
- **macOS and Linux:** open a terminal in this folder and run `sh start.sh`

The first start takes about a minute. Then the page opens at http://127.0.0.1:8765. If something is missing, the page says what it is and how to install it.

To stop the app, press Ctrl+C in its terminal window or close the window.

`--port 9000` uses another port, and `--no-browser` doesn't open the page.

## Use

1. **Paste links**, one per line. They join the numbered list right away. Repeated links are skipped, and lines that can't be used stay in the box with the reason.
2. **Check the titles and artists.** Click one to change it, before or after converting. "Use YouTube title" undoes the automatic clean-up for that track.
3. **Press Convert.** Each MP3 is saved in the "Save to" folder as soon as it's ready. If a track fails, it says why and the rest carries on.

The download buttons save another copy through your browser. You only need them if you want the files somewhere else as well.

## The files

- **Name:** `Artist - Title.mp3`, without characters that Windows or Android refuse. Existing files are never overwritten: a second one becomes `Artist - Title (2).mp3`.
- **Tags:** title, artist, album and cover, as ID3v2.3. If you change a title or artist later, the tags and the filename both follow.
- **Album:** taken from YouTube Music if it lists one. Otherwise each track becomes its own single. Without an album, Android would group the whole folder as one album and show the same cover for every track.
- **Cover:** the video's thumbnail, cropped to a square and without black bars. You can switch the cropping off.
- **Quality:** YouTube's own audio is roughly 130 to 160 kbps, so 320 makes bigger files, not better sound.

## If something goes wrong

| Problem | What to do |
|---|---|
| "Error 403" or "yt-dlp couldn't read this video" | Stop the app and start it again. Starting updates yt-dlp, and YouTube changes often enough to break old versions. |
| "YouTube suspects a bot" or "is limiting this connection" | Wait an hour or two, or use another network. Smaller batches help. |
| A tool is still listed as missing after you installed it | Close the terminal window and start the app again. |
| "Port 8765 is used by another program" | Start with `--port 8766`. |
| Something else | Open Details under the track, or read `data/app.log`. |

## Limits

- Tracks are converted one at a time.
- Playlist links, private or age-restricted videos and running live streams don't work.
- The list is empty again after you stop the app. Your settings and finished MP3s stay.
- YouTube's terms forbid downloading most videos, so stick to your own uploads and music you have permission to save.

## How it's built

| File | What it does |
|---|---|
| `run.py` | Checks the setup, starts the app, opens the page |
| `app/links.py` | Turns pasted text into unique video links |
| `app/downloader.py` | All yt-dlp options and error messages |
| `app/jobs.py` | The queue: one thread reads titles, another converts |
| `app/names.py` | Cleans up titles and makes safe filenames |
| `app/tagging.py` | ID3 tags and cover art |
| `app/library.py` | Saves and renames files, lists folders |
| `app/tools.py` | Looks for ffmpeg, ffprobe, Deno and Node.js |
| `app/server.py`, `app/static/` | The page and its API |

The tests run real downloads and conversions against a fake YouTube on your computer:

```
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest
```

On Windows, use `.venv\Scripts\python` instead of `.venv/bin/python`.
