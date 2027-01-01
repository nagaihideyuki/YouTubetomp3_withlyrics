"""Turn what lyrics websites answer into plain lyrics: only what is sung, one line after the other.

Letters of any language stay as they are. What goes is markup, notices of the website and times. Where the times
are wanted too, the finished lines can get them back.
"""

from __future__ import annotations

import html
import re

from .lrc import tidy, timed_lines, words_only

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
    r"(?:\s{0,9}(?:See [^\n]{1,80}? Live\s*Get tickets as low as \$[\d.,]+"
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
       |.*著作[权權]人.*  # "Not without permission of the copyright holder", above or between the words
       |《[^《》]*》  # the title of the song or of a part of it
       |(?:https?://|www\.)\S+
       |sha256:\w+  # somebody has put these into LRCLIB instead of lyrics
       |\{"t":.*\}""",
    re.I | re.X,
)
# "[ar:Singer]" and the like. "[Chorus]" belongs to the text.
_ABOUT_THE_FILE = re.compile(
    r"\[(?:al|ar|au|by|hash|id|kana|la|length|lr|offset|qq|re|sign|ti|tool|total|ve|#)\s*:.*\]", re.I
)

# Who wrote and made the song: "作词：方文山", "录音师 Recording Engineer：…". Chinese services have it above or
# below the words. "男：" and "Jay：" say who sings, and "合唱：" that they sing together. Those belong to the text.
_CREDIT_IN_ASIAN = re.compile(
    r"""[^:：]{0,60}(?:  # one of these words is enough
        (?:[词詞曲]|鼓)[人者手]?(?=[\s/／、:：])
       |[制製]作|[监監][制製唱]|出品|[发發]行|推[广廣]|宣[传傳]|[统統][筹籌]|[策企][划劃]|[录錄]音|混音|母[带帶]
       |和[声聲音]|童[声聲]|人[声聲]|配唱|[编編][写寫程辑輯]|[专專][辑輯]|吉他|[贝貝][斯司]|[键鍵][盘盤]|[钢鋼]琴|提琴|小[号號]
       |弦[乐樂]|[乐樂]器|器[乐樂]|演奏|打[击擊]|合成器|音[效频頻]|[设設][计計]|插[画畫]|封面|[厂廠]牌|公司|[经經][纪紀]|版[权權]
       |助理|[原翻演主]唱|歌手|感[谢謝]|[鸣鳴][谢謝]|작사|작곡|편곡
       )[^:：]{0,60}[:：]""",
    re.X,
)
_SPACED_OUT = re.compile(r"(?<=[\u3400-\u9fff])[^\S\n]+(?=[\u3400-\u9fff])")  # "编    曲：李志"

# "Lyrics by: …", "Background Vocals: …". Here the whole label must be made of such words.
_ENGLISH_ROLE = r"""(?:lyric(?:s|ists?)?|words|music|compos(?:ers?|ed)|arrang(?:ers?|ed|ements?)|produc(?:ers?|ed|tion)
    |(?:song)?writ(?:ers?|ten)|vocals?|guitars?|bass|drums?|percussion|piano|keyboards?|synthesizers?|strings|violin
    |cello|programm(?:ed|ing)|mix(?:ed|ing)?|master(?:ed|ing)|record(?:ed|ing)|engineer(?:s|ed)?|edit(?:ed|or|ing)
    |studio|publisher|songs?|title|artists?|album|OP|SP|ISRC)\b[\s/&,、.-]*"""
_ENGLISH_ROLES = (
    rf"(?:{_ENGLISH_ROLE}|(?:additional|and|assistant|backing|background|executive|lead)\b\s*)*{_ENGLISH_ROLE}"
)
_CREDIT_IN_ENGLISH = re.compile(rf"{_ENGLISH_ROLES}(?:by\s*)?[:：]", re.I | re.X)
# "Written by …" can also be sung. So a single one of these isn't enough.
_MAYBE_A_CREDIT = re.compile(rf"{_ENGLISH_ROLES}(?:by|at)\s", re.I | re.X)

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
    lines = [line for line in lines if not _is_notice(line)]
    start = _count_credits(lines)
    end = len(lines) - _count_credits(lines[start:][::-1])
    return _without_gaps(lines[start:end])


def times_of(words: str, text: str) -> list[tuple[int, str]]:
    """The cleaned words of this text, each line with its time in milliseconds. Empty if one of them has none.

    Lines without words are pauses.
    """
    lines = [(time, line) for time, line in timed_lines(tidy(_without_markup(text))) if not _is_notice(line)]
    sung = [number for number, (_, line) in enumerate(lines) if line]
    cleaned = [line for line in words.splitlines() if line]
    # Only the first and the last lines have been cut off, such as credits. So the others still follow each other.
    for start in range(len(sung) - len(cleaned) + 1):
        numbers = sung[start : start + len(cleaned)]
        if numbers and [lines[number][1] for number in numbers] == [" ".join(line.split()) for line in cleaned]:
            spelled = dict(zip(numbers, cleaned, strict=True))
            end = numbers[-1] + 1
            if end < len(lines) and not lines[end][1]:
                end += 1
            return [(lines[number][0], spelled.get(number, "")) for number in range(numbers[0], end)]
    return []


def are_lyrics(text: str) -> bool:
    """Whether it isn't just the notice that there are none."""
    if len(re.findall(r"[^\W\d_]", text)) < _SHORTEST_LYRICS:
        return False
    return len(text) > _LONGEST_NOTICE or not _NO_LYRICS.search(text)


def _is_notice(line: str) -> bool:
    return bool(_NOTICE.fullmatch(line) or _ABOUT_THE_FILE.fullmatch(line))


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

    Any single line can be between them, such as the name of the song. More than one is the beginning of the text.
    """
    count = certainty = others = 0
    for number, line in enumerate(lines, 1):
        is_credit = _CREDIT_IN_ASIAN.match(_SPACED_OUT.sub("", line)) or _CREDIT_IN_ENGLISH.match(line)
        if is_credit or _MAYBE_A_CREDIT.match(line):
            certainty += 2 if is_credit else 1
            count, others = number, 0
        elif line and not re.search("[:：]", line):
            others += 1
            if others > 1:
                break
    return count if certainty > 1 else 0


def _without_gaps(lines: list[str]) -> str:
    """At most one empty line in a row, and only between verses."""
    text = re.sub(r"\n{3,}", "\n\n\n", "\n".join(lines).strip("\n"))
    count = sum(map(bool, lines))
    if count >= 8 and len(re.findall(r"[^\n]\n(?=[^\n])", text)) < 0.1 * count:
        # An empty line after every single line. Between verses there are more of them, or none are left.
        return re.sub(r"\n\n(?!\n)", "\n", text.replace("\n\n\n", "\0")).replace("\0", "\n\n")
    return text.replace("\n\n\n", "\n\n")
