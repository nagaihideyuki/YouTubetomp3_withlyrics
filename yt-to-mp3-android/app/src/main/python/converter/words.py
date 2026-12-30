"""Turn what lyrics websites answer into plain lyrics: only what is sung, one line after the other.

Letters of any language stay as they are. What goes is markup, notices of the website and times.
"""

from __future__ import annotations

import html
import re

from .lrc import tidy, words_only

# --- Markup ------------------------------------------------------------------------

_HIDDEN = re.compile(r"<(script|style)\b.*?</\1\s*>|<!--.*?-->", re.I | re.S)
_LINE_END = re.compile(r"<br\b[^<>]*>", re.I)
_PARAGRAPH_END = re.compile(r"</(?:p|div)\s*>", re.I)
# Needs a letter after the bracket, so "I <3 you" stays.
_ANY_TAG = re.compile(r"</?[a-z][^<>]*>", re.I)
# Only with its semicolon. Otherwise "me &notes" would become "me ¬es".
_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-f]+|[a-z]\w*);", re.I)
_ESCAPED_TAG = re.compile(r"&lt;/?[a-z][^&]*&gt;", re.I)

# --- Notices -----------------------------------------------------------------------

# Genius has these in the middle of its text, without a space around them:
# "12 ContributorsTranslationsDeutschName of the Song Lyrics[Verse 1]" … "the last word34Embed"
_GENIUS_START = re.compile(
    r"\A\s*\d[\d.,]*K?\s*Contributors?(?:[^\n]{0,300}?\bLyrics)?(?:.{0,1500}?\bRead More)?\s*", re.S
)
_GENIUS_BETWEEN = re.compile(
    r"(?:\s*(?:See [^\n]{1,80}? Live\s*Get tickets as low as \$[\d.,]+"
    r"|You might also like(?=\s*$|\s*\[|\d*Embed|[A-Z])))+\n?",
    re.M,
)
_GENIUS_END = re.compile(r"(?:(?<=\S)|^)\d*(?:\.\d)?K?Embed\s*\Z", re.M)

_NOTICE = re.compile(
    r"""\[?\s*(?:\d[\d.,]*k?\s*)?contributors?\s*\]?
       |you\ might\ also\ like
       |paroles\ de\ la\ chanson\b.*
       |\W*this\ lyrics\ is\ not\ for\ commercial\ use\b.*
       |lyrics\ (?:licensed|powered|provided)\b.*\bby\b.*
       |submit\ corrections
       |(?:https?://|www\.)\S+
       |sha256:\w+  # somebody has put these into LRCLIB instead of lyrics
       |\{"t":.*\}""",
    re.I | re.X,
)
# "[ar:Singer]" and the like. "[Chorus]" belongs to the text.
_ABOUT_THE_FILE = re.compile(r"\[(?:al|ar|au|by|id|la|length|lr|offset|re|ti|tool|ve|#)\s*:.*\]", re.I)

# Who wrote and made the song: "作词：方文山", "Lyrics by: …". Chinese services have it above or below the words.
_CREDIT = re.compile(
    r"""(?:[作填]?[词詞]|[作谱譜编編]?曲|[制製]作人?|[监監][制製]|出品人?|[发發]行|推[广廣]|[统統][筹籌]|[策企][划劃]
       |[录錄]音[师師]?|混音[师師]?|母[带帶]\w*|和[声聲]\w*|吉他|[贝貝]斯|鼓|[键鍵][盘盤]|[钢鋼]琴|弦[乐樂]
       |[原翻演]唱|歌手|작사|작곡|편곡|OP|SP|ISRC|(?:music\ )?publisher
       |(?:lyric(?:s|ist)?|words|music|compos(?:er|ed)|arrang(?:er|ed)|produc(?:er|ed)|(?:song)?writ(?:ers?|ten))
        (?:\ (?:and|&)\ \w+)?(?:\ by)?
       )\s*[:：]""",
    re.I | re.X,
)

_LINE_TIME = re.compile(r"^[^\S\n]*\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]", re.M)
_WORD_TIME = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
_SEVERAL_TIMES = re.compile(_LINE_TIME.pattern + r"[^\S\n]*\[\d{1,3}:\d", re.M)

# What a website says instead of lyrics.
_NO_LYRICS = re.compile(
    r"\b(?:no lyrics|lyrics (?:are |is )?(?:not|un)\s?available|not have (?:the |any )?lyrics"
    r"|yet to be (?:released|transcribed)|(?:is|an) instrumental)\b"
    r"|paroles introuvables|纯音乐|純音樂|没有填词|沒有填詞|暂无歌词|暫無歌詞",
    re.I,
)
_SHORTEST_LYRICS = 20  # letters
_LONGEST_NOTICE = 200


def clean_words(text: str) -> str:
    """Plain lyrics from a website, without what doesn't belong to them."""
    text = tidy(_without_markup(text))
    text = _GENIUS_START.sub("", text)
    text = _GENIUS_END.sub("", _GENIUS_BETWEEN.sub("\n", text))
    lines = [" ".join(re.split(r"[^\S\u3000]+", line)).strip() for line in _without_times(text).splitlines()]
    lines = [line for line in lines if not (_NOTICE.fullmatch(line) or _ABOUT_THE_FILE.fullmatch(line))]
    start = _count_credits(lines)
    end = len(lines) - _count_credits(lines[start:][::-1])
    return _without_gaps(lines[start:end])


def are_lyrics(text: str) -> bool:
    """Whether it isn't just the notice that there are none."""
    if len(re.findall(r"[^\W\d_]", text)) < _SHORTEST_LYRICS:
        return False
    return len(text) > _LONGEST_NOTICE or not _NO_LYRICS.search(text)


def _without_markup(text: str) -> str:
    if _ESCAPED_TAG.search(text):
        text = _decoded(text)
    text = _HIDDEN.sub("", text)
    if _LINE_END.search(text) or _PARAGRAPH_END.search(text):
        # Then line ends in the text mean nothing. A browser shows them as spaces.
        text = re.sub(r"\s*\n\s*", " ", text)
        text = _PARAGRAPH_END.sub("\n\n", _LINE_END.sub("\n", text))
    return _decoded(_ANY_TAG.sub("", text))


def _decoded(text: str) -> str:
    return _ENTITY.sub(lambda entity: html.unescape(entity[0]), text)


def _without_times(text: str) -> str:
    """Times have no place in plain lyrics. A player would take them for synced ones."""
    if _SEVERAL_TIMES.search(text):  # a chorus that is written down once, but sung at each of these times
        return words_only(text)
    return _WORD_TIME.sub("", _LINE_TIME.sub("", text))


def _count_credits(lines: list[str]) -> int:
    """How many of the first lines say who made the song.

    A line like "男：" says who sings, so it only counts with a credit after it. The first line can also be the
    name of the song.
    """
    count = 0
    for number, line in enumerate(lines, 1):
        if _CREDIT.match(line):
            count = number
        elif line and number > 1 and not re.search("[:：]", line):
            break
    return count


def _without_gaps(lines: list[str]) -> str:
    """At most one empty line in a row, and only between verses."""
    text = re.sub(r"\n{3,}", "\n\n\n", "\n".join(lines).strip("\n"))
    count = sum(map(bool, lines))
    if count >= 8 and len(re.findall(r"[^\n]\n(?=[^\n])", text)) < 0.1 * count:
        # An empty line after every single line. Between verses there are more of them, or none are left.
        return re.sub(r"\n\n(?!\n)", "\n", text.replace("\n\n\n", "\0")).replace("\0", "\n\n")
    return text.replace("\n\n\n", "\n\n")
