"""Lyrics from websites: what isn't sung goes, everything else stays."""

import pytest

from converter.lrc import tidy, timed_lines
from converter.words import are_lyrics, clean_words, times_of


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        # As Genius has it, where its notices touch the text.
        (
            "42 ContributorsTranslationsFrançaisThe Song Lyrics[Verse]\nOne\nYou might also like[Chorus]\nTwo34Embed",
            "[Verse]\nOne\n[Chorus]\nTwo",
        ),
        ("1 ContributorThe Song Lyrics\nOne\nTwo\nEmbed", "One\nTwo"),
        (
            "5 ContributorsThe Song Lyrics“The Song” is a track.\nIt is from 2019.… Read More [Verse]\nOne",
            "[Verse]\nOne",
        ),
        (
            "One\nSee Singer LiveGet tickets as low as $56You might also like[Chorus]\nTwo1.2KEmbed",
            "One\n[Chorus]\nTwo",
        ),
        ("[Contributors]\nOne\n12 Contributors\nTwo\nYou might also like\nThree\nEmbed", "One\nTwo\nThree"),
        # From other websites.
        ("Paroles de la chanson The Song par Singer\r\nOne\r\nTwo", "One\nTwo"),
        ("One\nTwo\n******* This Lyrics is NOT for Commercial use *******", "One\nTwo"),
        ("One\nTwo\nhttps://www.example.com/song\nLyrics licensed & provided by LyricFind", "One\nTwo"),
        # Markup. Where it has line breaks, those of the text itself mean nothing.
        ("One<br>\nTwo<br/>\n<br />\n<i>Three</i>", "One\nTwo\n\nThree"),
        (
            "<div class='x'><p>One<br>Two</p>\n<p>Three</p></div><script>if (a < b) alert()</script>",
            "One\nTwo\n\nThree",
        ),
        ("One &amp; two &#x27;three&#39;&nbsp;four\nFive", "One & two 'three' four\nFive"),
        ("One&lt;br&gt;Two &lt;3", "One\nTwo <3"),
        # Gaps.
        ("\n\nOne  \n\n\n\n  Two\t three\n\n", "One\n\nTwo three"),
        ("\n\n".join("abcdefgh") + "\n\n\n\n" + "\n\n".join("ij"), "a\nb\nc\nd\ne\nf\ng\nh\n\ni\nj"),
        ("One\n\nTwo\n\nThree", "One\n\nTwo\n\nThree"),
        # Times, and what else LRC files have.
        ("[ti:The Song]\n[ar:Singer]\n[00:01.00]One\n[00:02.00]\n[00:03.00]Two", "One\n\nTwo"),
        ("One\n[00:02.00] Two\n[00:03]Three", "One\nTwo\nThree"),
        ("[00:01.00]One\n[00:02.00][00:04.00]Chorus\n[00:03.00]Two", "One\nChorus\nTwo\nChorus"),
        ("[00:01.00]<00:01.00>One <00:01.50>two", "One two"),
        # Who made the song, as Chinese services have it. But who sings a line stays.
        (
            "告白氣球 - 周傑倫 (Jay Chou)\n詞：方文山\n曲：周傑倫\n編曲：林邁可\n塞納河畔 左岸的咖啡",
            "塞納河畔 左岸的咖啡",
        ),
        (
            "[00:00.00] 作词 : A\n[00:01.00] 作曲 : B/C\n[00:02.00] 人声编辑：D\n[00:03.00] OP：E\n[00:04.00]一行",
            "一行",
        ),
        ("作词 : A\n作曲 : B\n\n男：一行\n女：二行\n合：三行", "男：一行\n女：二行\n合：三行"),
        ("하늘\n작사 : A\n작곡 : B\n한 줄", "한 줄"),
        ("[hash:81af]\n[sign:]\n[qq:]\n[total:212218]\n[kana:1く(16207,226)れ]\n[00:01.00]一行目", "一行目"),
        (
            "《天空之城》\n词    曲：A\n木 吉 他：B\n特邀鼓手：C\n爱情不过是生活的屁\n折磨着我",
            "爱情不过是生活的屁\n折磨着我",
        ),
        (
            "作词 : A\n配唱编写 : B\n如愿 (主题推广曲) - C\n曲版权管理方：D\nVocal Sampled & Edited by E\nOP/SP：F\n"
            "出品人/总策划：G\n录音师 Recording Engineer：H\nWurlitzer：I\n特别感谢：J\n你是 遥遥的路\n山野大雾里的灯",
            "你是 遥遥的路\n山野大雾里的灯",
        ),
        ("一行\n二行\n编鼓 : A\nMIDI编写/合成器/\n音效 : B\n童声合唱 : C", "一行\n二行"),
        (
            "One\nTwo\n\nRecorded at A Studios\nWritten by B & C\nVocals, Tubular Bells: D\nDrum Programming: E\n"
            "Voice Memo: F",
            "One\nTwo",
        ),
        ("Lyrics by A\nMusic & Arranged by B\nOne\nTwo", "One\nTwo"),
        ("One\nTwo\n\nWritten by: A, B\nLyrics and music by: C\n【未经著作权人许可 不得翻唱】", "One\nTwo"),
        ("「未经著作权人许可. 不得翻唱翻录或使用」\n专辑：A\nArtist: B\nOne\nTwo\n演奏 : C\n主唱：D", "One\nTwo"),
        ("Song Title：A\nComposers: B, C\nProducers: D\nOne\nTwo\n器乐 : E", "One\nTwo"),
        ("《控制》\n读《红楼梦》\n二行", "读《红楼梦》\n二行"),
        ('{"t":0,"c":[{"tx":"作词: "},{"tx":"A"}]}\n[00:01.00]One', "One"),
        ("[00:05.22]sha256:a681305ff19a71b95e63dab8752659afc5ba7aa9c67a19b4e35aec9c3d0898e1", ""),
    ],
)
def test_what_goes(text, cleaned):
    assert clean_words(text) == cleaned
    assert clean_words(cleaned) == cleaned == tidy(cleaned)  # so a player and the lyrics sheet see the same
    assert not timed_lines(cleaned)


@pytest.mark.parametrize(
    "text",
    [
        "沈むように　溶けてゆくように\n二人だけの空「夜」",  # with the wide space
        "塞納河畔 左岸的咖啡\n我手一杯 品嚐你的美",
        "너 때문에\n많이도 울었어",
        "Тёплое место, но улицы ждут\nОтпечатков наших ног",
        "दिल है छोटा सा\nछोटी सी आशा",
        "กอดหมอน\u200bเข้านอน\nคนเดียว",  # with the invisible space that shows where a line may break
        "خانه\u200cی ما\nدور است",  # with the invisible sign that keeps two letters apart
        "Ōkami é çà ß ñ İı\nŞarkı",
        "👩\u200d🎤 🎶",
        "[Chorus]\nI <3 you\nme &notes\n5 < 6",
        "Jay：假装我们还在一块\naMEI：画面里不需要旁白",  # who sings
        "他说：我爱你\n我说：好\n今天",
        "Words can't describe it: you are\nthe music",
        "One\nShe said: Two",
        "All I embed\nis Embedded\nI want my Embed",
        "Contributors to my pain\nYou might also like it here\nInstrumental to me",
        "Written by the hands of time\nOne by one: gone\nTwo",
        "我鼓起勇气说：我爱你\n二行\n合唱：三行",
        "And: so it goes\nTwo\nChorus: three",
    ],
)
def test_what_stays(text):
    assert clean_words(text) == text


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        (
            "[00:00.00]作词：A\n[00:01.00]作曲：B\n[00:02.00]\n[00:03.00]One\n[00:04.00]\n[00:05.00]Two\n[00:06.00]\n"
            "[00:07.00]\n[00:08.00]录音：C",
            [(3000, "One"), (4000, ""), (5000, "Two"), (6000, "")],  # with the pause, and the end
        ),
        (
            "[00:01.00]One\n[00:02.00][00:04.00]Chorus\n[00:03.00]Two",
            [(1000, "One"), (2000, "Chorus"), (3000, "Two"), (4000, "Chorus")],
        ),
        (
            "[00:01.00]A\n[00:02.00]https://www.example.com\n[00:03.00]A\n[00:04.00]B",
            [(1000, "A"), (3000, "A"), (4000, "B")],
        ),
        (
            "[00:01.00]<00:01.00>One  <00:01.50>two\n[00:02.00]It&apos;s <i>three</i>",
            [(1000, "One two"), (2000, "It's three")],
        ),
        ("[00:01.00]一行　目\n[00:02.00]二行　目", [(1000, "一行　目"), (2000, "二行　目")]),  # with the wide space
        ("[offset:500]\n[00:01.00]One\n[00:02.00]Two", [(500, "One"), (1500, "Two")]),
        ("[00:01.00]One\nTwo", []),
        ("[00:03.00]One\n[00:02.00]Two", []),  # which of the two is wrong?
        ("One\nTwo", []),
        ("", []),
    ],
)
def test_cleaned_words_get_their_times_back(text, lines):
    assert times_of(clean_words(text), text) == lines


@pytest.mark.parametrize(
    "notice",
    [
        "",
        "[Instrumental]",
        "This song is an instrumental",
        "No lyrics found",
        "Unfortunately, we do not have the lyrics for this song yet.",
        "Lyrics for this song have yet to be released. Please check back once the song has been released.",
        "[00:00.00]纯音乐，请欣赏",
        "[00:00.000]此歌曲为没有填词的纯音乐，请您欣赏",
        "[00:00.000] 作曲 : Somebody with a very long name",
        "123 456\n789",
    ],
)
def test_notices_are_no_lyrics(notice):
    assert not are_lyrics(clean_words(notice))


def test_songs_with_few_words_are_lyrics():
    assert are_lyrics("Around the world\n" * 3)
    assert are_lyrics("夜に駆ける 沈むように溶けてゆくように 二人だけの空が広がる")
    assert are_lyrics("Nobody told me that this is an instrumental part of life\n" * 5)
