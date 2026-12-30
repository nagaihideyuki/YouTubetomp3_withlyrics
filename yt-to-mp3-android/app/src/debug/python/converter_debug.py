"""Only in the debug build: ask fake websites instead of YouTube and the others, or reach those through a proxy.

The fake ones are in tests/fake_youtube.py.
"""

from __future__ import annotations

import os
import urllib.request
from types import ModuleType
from typing import Any


def use_fake_youtube(app: Any, url: str) -> None:
    """Make this app ask the server at `url` about every video and all lyrics."""
    app.lrclib.address = url
    for name, website in app.websites.items():
        website.address = website.lyrics_address = f"{url}/{name}"
    create_real = app.downloader._ydl

    def create(yt_dlp: ModuleType, *args: Any, **options: Any) -> Any:
        ydl = create_real(yt_dlp, *args, **options)
        ydl.add_info_extractor(_extractor(yt_dlp, url))
        return ydl

    app.downloader._ydl = create


def use_proxy(url: str) -> None:
    os.environ["HTTPS_PROXY"] = url
    urllib.request.install_opener(None)  # it looks for a proxy only once


def _extractor(yt_dlp: ModuleType, url: str) -> Any:
    class YoutubeIE(yt_dlp.extractor.common.InfoExtractor):  # same name as the real one, so it takes its place
        IE_NAME = "youtube"
        _VALID_URL = r"https://www\.youtube\.com/watch\?v=(?P<id>[0-9A-Za-z_-]{11})$"

        def _real_extract(self, address: str) -> dict[str, Any]:
            video_id = self._match_id(address)
            answer = self._download_json(f"{url}/describe/{video_id}", video_id)
            if error := answer.get("error"):
                raise yt_dlp.utils.ExtractorError(error, expected=True, video_id=video_id)
            return answer["info"]

    return YoutubeIE()
