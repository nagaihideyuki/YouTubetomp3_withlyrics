import pytest

from converter.links import parse_links

A, B, C = "dQw4w9WgXcQ", "9bZkp7q19f0", "kJQP7kiw5Fk"


def ids(text: str, **kwargs) -> list[str]:
    return [link.video_id for link in parse_links(text, **kwargs).links]


def test_messy_list():
    parsed = parse_links(
        f"""

          https://www.youtube.com/watch?v={A}
        \t
        https://youtu.be/{B}?si=tracking
        not a link at all
        https://www.youtube.com/watch?v={A}&list=PL123&index=4
        https://vimeo.com/12345
        youtu.be/{A}

        https://www.youtube.com/playlist?list=PL123
        http://m.youtube.com/watch?v={C}&t=43s   \r
        https://www.youtube.com/watch?v=tooshort
        """
    )
    assert [link.video_id for link in parsed.links] == [A, B, C]
    assert [link.url for link in parsed.links][1] == f"https://www.youtube.com/watch?v={B}"
    assert [d.video_id for d in parsed.duplicates] == [A, A]
    assert [(r.line, r.reason) for r in parsed.rejected] == [
        (6, "Not a YouTube link"),
        (8, "Not a YouTube link"),
        (11, "Playlist link. Paste links to the individual videos"),
        (13, "The video ID is incomplete or mistyped"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        f"https://www.youtube.com/watch?v={A}",
        f"http://youtube.com/watch?v={A}",
        f"HTTPS://WWW.YOUTUBE.COM/watch?v={A}",
        f"www.youtube.com/watch?v={A}",
        f"youtube.com/watch?v={A}",
        f"//www.youtube.com/watch?v={A}",
        f"https://m.youtube.com/watch?app=desktop&v={A}",
        f"https://music.youtube.com/watch?v={A}&list=RDAMVM{A}",
        f"https://youtu.be/{A}",
        f"https://youtu.be/{A}?t=42",
        f"https://www.youtube.com/shorts/{A}",
        f"https://www.youtube.com/live/{A}?feature=share",
        f"https://www.youtube.com/embed/{A}",
        f"https://www.youtube-nocookie.com/embed/{A}?rel=0",
        f"https://www.youtube.com/v/{A}",
        f"https://www.youtube.com/watch?v={A}?si=glued",
        f"https://www.youtube.com/watch?list=PL1&amp;v={A}&amp;index=2",
        f"1. https://youtu.be/{A}",
        f"3) https://youtu.be/{A}",
        f"- https://youtu.be/{A}",
        f"<https://youtu.be/{A}>",
        f"[My song](https://youtu.be/{A})",
        f"My song: https://youtu.be/{A}.",
        f'"https://youtu.be/{A}"',
        f"https://www.google.com/url?q=https://www.youtube.com/watch?v={A}&sa=D",
    ],
)
def test_every_link_style(text):
    assert ids(text) == [A]


def test_several_links_on_one_line():
    assert ids(f"https://youtu.be/{A} https://youtu.be/{B}") == [A, B]
    assert ids(f"https://youtu.be/{A},https://youtu.be/{B}; youtu.be/{C}") == [A, B, C]
    # Pasted twice without pressing Enter in between.
    assert ids(f"https://www.youtube.com/watch?v={A}https://www.youtube.com/watch?v={B}") == [A, B]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("https://www.youtube.com/", "No video in this link"),
        ("https://youtu.be/", "No video in this link"),
        ("https://www.youtube.com/@RickAstleyYT", "Channel page, not a video"),
        ("https://www.youtube.com/channel/UCuAXFkgsw1L7xaCfnd5JJOw", "Channel page, not a video"),
        ("https://www.youtube.com/clip/Ugkx1234", "Clip link. Paste the link to the full video"),
        (f"https://www.youtube.com/watch?v={A}x", "The video ID is incomplete or mistyped"),
        # Exactly 11 characters long, like a video ID, but not one.
        ("https://www.youtube.com/embed/videoseries?list=PL1", "Playlist link. Paste links to the individual videos"),
        ("https://www.youtube.com/embed/live_stream?channel=UC1", "The video ID is incomplete or mistyped"),
        (f"https://notyoutube.com/watch?v={A}", "Not a YouTube link"),
        (f"https://youtube.com.evil.example/watch?v={A}", "Not a YouTube link"),
        (A, "Not a YouTube link"),
    ],
)
def test_rejected_with_a_reason(text, reason):
    parsed = parse_links(text)
    assert not parsed.links
    assert [r.reason for r in parsed.rejected] == [reason]


def test_skips_links_already_in_the_queue():
    parsed = parse_links(f"youtu.be/{A}\nyoutu.be/{B}", already_queued={A})
    assert [link.video_id for link in parsed.links] == [B]
    assert [d.video_id for d in parsed.duplicates] == [A]


def test_ids_are_case_sensitive():
    assert ids(f"youtu.be/{A}\nyoutu.be/{A.lower()}") == [A, A.lower()]


def test_empty_input():
    parsed = parse_links(" \n\n\t\n")
    assert not parsed.links and not parsed.rejected and not parsed.duplicates
