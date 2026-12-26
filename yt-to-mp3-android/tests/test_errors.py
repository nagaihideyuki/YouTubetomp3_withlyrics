"""YouTube's own wording becomes a short sentence that says what to do."""

import pytest
from yt_dlp.utils import DownloadError

from converter.downloader import explain

UNAVAILABLE = "This video was removed or is unavailable."


@pytest.mark.parametrize(
    ("youtube_says", "app_says"),
    [
        ("Video unavailable. This video has been removed by the uploader", UNAVAILABLE),
        ("This video is unavailable", UNAVAILABLE),
        ("This video isn\u2019t available anymore", UNAVAILABLE),
        (
            "Video unavailable. This video is no longer available because the YouTube account "
            "associated with this video has been terminated.",
            UNAVAILABLE,
        ),
        ("Private video. Sign in if you've been granted access to this video", "This video is private."),
        ("Join this channel to get access to members-only content", "This video is for paying channel members only."),
        (
            "Video unavailable. This video is only available to Music Premium members",
            "This song is for YouTube Music Premium members only.",
        ),
        (
            "The uploader has not made this video available in your country",
            "This video isn’t available in your country.",
        ),
        ("Sign in to confirm your age. This video may be inappropriate for some users.", "Age-restricted. "),
        ("Sign in to confirm you\u2019re not a bot. Use --cookies-from-browser", "YouTube suspects a bot"),
        (
            "This content isn't available, try again later. The current session has been rate-limited by YouTube",
            "YouTube is limiting this connection.",
        ),
        ("Premieres in 3 hours", "This video hasn’t been released yet."),
        ("Unable to download webpage: <urlopen error [Errno 7] No address associated with hostname>", "Couldn’t reach"),
        ("Got error: ('Connection aborted.', OSError(103, 'Software caused connection abort'))", "Couldn’t reach"),
        ("Something YouTube has never said before", "Something YouTube has never said before"),
    ],
)
def test_explanations(youtube_says, app_says):
    error = explain(DownloadError(f"ERROR: [youtube] jNQXAC9IVRw: {youtube_says}"))
    assert error.message.startswith(app_says)
    assert error.detail == youtube_says  # the original stays readable under Details


def test_yt_dlp_boilerplate_is_removed():
    raw = (
        "ERROR: \r[download] Got error: HTTP Error 403: Forbidden; please report this issue on  "
        "https://github.com/yt-dlp/yt-dlp/issues?q= , filling out the appropriate issue template."
    )
    error = explain(DownloadError(raw))
    assert error.message.startswith("YouTube refused the download (error 403).")
    assert error.detail == "Got error: HTTP Error 403: Forbidden"
