"""Which language a text is in (A.238, utils/text_language.py): what a
speech engine is told, found without sending the text anywhere.

Three answers matter: the right one; none, when the text does not say it;
and never a wrong one that sounds sure.
"""
import itertools
import time
from pathlib import Path

import pytest

from backend.utils import text_language as tl

SAID = [
    ("en-US", "I hear you. What made it feel different this time?"),
    ("en-US", "Got it."),
    ("cs-CZ", "Ta procházka podél řeky po dešti zní, jako by ti dala prostor "
              "se pořádně nadechnout."),
    ("cs-CZ", "Jasně, rozumím."),
    ("cs-CZ", "Meeting byl fajn, ale projekt je pořád po deadlinu."),
    # Without its marks, as many people write in a hurry.
    ("cs-CZ", "Dnes jsem byla na vystave a vubec se mi to nelibilo, protoze "
              "prselo."),
    ("sk-SK", "Tá prechádzka popri rieke po daždi znie, akoby ti dala "
              "priestor poriadne sa nadýchnuť."),
    ("sk-SK", "Jasné, rozumiem."),
    ("de-DE", "Das klingt nach einem schweren Tag."),
    ("nl-NL", "Vandaag heb ik gewandeld en ik voel me beter."),
    ("fr-FR", "Qu'est-ce qui t'a aidé à dormir après cette journée ?"),
    ("es-ES", "Hoy salí a caminar y me sentí mejor."),
    ("pt-BR", "Hoje eu fui caminhar e me senti melhor."),
    ("it-IT", "Oggi ho fatto una passeggiata e mi sento meglio."),
    ("pl-PL", "Dzisiaj poszłam na spacer i czuję się lepiej."),
    ("hu-HU", "Ez nehéz napnak hangzik. Mi segített neked?"),
    ("sv-SE", "Det låter som en tung dag. Vad hjälpte dig?"),
    ("da-DK", "Det lyder som en hård dag. Hvad hjalp dig?"),
    ("nb-NO", "Det høres ut som en tung dag. Hva hjalp deg?"),
    ("fi-FI", "Se kuulostaa raskaalta päivältä. Mikä auttoi sinua?"),
    ("ru-RU", "Сегодня я гулял у реки, и мне стало легче."),
    ("uk-UA", "Сьогодні я гуляв біля річки, і мені стало легше."),
    ("ja-JP", "今日は川沿いを散歩して、少し楽になった。"),
    ("zh-CN", "今天我去河边散步，说了很多话。"),
    ("zh-TW", "今天我們去河邊散步，說了很多話。"),
    ("ko-KR", "오늘은 강가를 산책했어요."),
    ("el-GR", "Σήμερα περπάτησα δίπλα στο ποτάμι."),
    ("he-IL", "היום הלכתי ליד הנהר."),
    ("th-TH", "วันนี้ฉันเดินเล่นริมแม่น้ำ"),
    ("ar-EG", "اليوم مشيت بجانب النهر وشعرت أن كل شيء هادئ."),
    ("hi-IN", "आज मैं नदी के किनारे टहलने गया और अच्छा लगा।"),
    # Every word in it is Czech, Polish or Italian too.
    ("en-US", "I was in a car."),
    ("en-US", "I burnt a hole in my sleeve."),
    ("cs-CZ", "Mam se dobre, jen jsem unavena."),
    # Close to another language, and not to be taken for it.
    ("gl-ES", "Hoxe camiñei pola beira do río e pensei en moitas cousas. "
              "Agora síntome mellor ca onte."),
    ("ms-MY", "Hari ini saya berjalan di tepi sungai dan berfikir tentang "
              "banyak perkara, kerana saya rasa penat."),
    ("id-ID", "Hari ini saya berjalan di tepi sungai karena saya ingin "
              "sendiri. Aku merasa lebih baik."),
    ("af-ZA", "Ek het vandag langs die rivier geloop en ek voel nou beter."),
    ("ga-IE", "Shiúil mé cois na habhann inniu agus bhí mé ag smaoineamh ar "
              "go leor rudaí. Tá mé níos fearr anois."),
    ("fil-PH", "Ngayong umaga naglakad ako sa tabi ng ilog. Hindi ako "
               "nakatulog nang maayos dahil iniisip ko ang sinabi niya."),
    ("cy-GB", "Es i am dro ar hyd yr afon heddiw ac rwy'n teimlo'n well."),
    ("mn-MN", "Өнөөдөр би голын эрэг дээр алхаж, маш их зүйл бодсон. Одоо "
              "сэтгэл минь тайван байна."),
    ("kk-KZ", "Бүгін мен өзен жағасында жүріп, көп нәрсе туралы ойландым. "
              "Қазір өзімді жақсы сезінемін."),
    # A text in one language may hold words in another script.
    ("ja-JP", "Looreで書いたnoteを、もう一度ゆっくり読み返してみました。"),
    ("cs-CZ", "Učím se psát 川 a 山, ale pořád se mi to plete."),
]


@pytest.mark.parametrize("locale, text", SAID)
def test_a_sentence_shows_its_language(locale, text):
    assert tl.language_of(text) == locale


@pytest.mark.parametrize("text", [
    "", None, "   ", "OK.", "Ano.", "2026 – 12", "🙂🙂", "Loore", "Marit",
    # The same words in Czech and in Slovak.
    "Loore ti to uloží.",
    # Languages this list does not know: better none than a wrong one.
    "Gaur ibaian zehar ibili naiz eta hobeto sentitzen naiz orain.",
    "Hodiaŭ mi promenis apud la rivero kaj mi sentas min pli bone.",
    "आज मी नदीकाठी चाललो आणि मला बरे वाटले, पण ते सोपे नाही आहे.",
    "Sot në mëngjes eca pranë lumit. Nuk fjeta mirë mbrëmë sepse mendoja "
    "për atë që më tha motra ime. Mendoj se ajo ka të drejtë, por është e "
    "vështirë ta pranoj. Nesër do ta marr në telefon.",
    "Сёння я гуляла каля ракі і шмат думала пра тое, што адбылося. Мне "
    "стала лягчэй, але я яшчэ не ведаю, што рабіць.",
    "Бүгүн мен дарыянын жээгинде басып, көп нерселерди ойлондум. Көңүлүм "
    "тынчыды.",
    "Bu gün çayın kənarında gəzdim və çox şey haqqında düşündüm. İndi özümü "
    "daha yaxşı hiss edirəm.",
    "Í dag gekk ég meðfram ánni og hugsaði um margt. Mér líður betur núna "
    "en í gær.",
    "Leo nilitembea kando ya mto na nikafikiria mambo mengi. Sasa najisikia "
    "vizuri zaidi.",
    "Bugun men daryo bo'yida yurdim va ko'p narsalar haqida o'yladim. Hozir "
    "o'zimni yaxshi his qilyapman.",
    # Two languages' words in equal number.
    "Mam to.",
])
def test_a_text_that_does_not_say_it_gets_no_answer(text):
    assert tl.language_of(text) is None


@pytest.mark.parametrize("text", [
    "Sobre a casa e o jardim", "Saiba mais sobre o rio",   # Portuguese
    "Todo esto es para ti, sobre todo antes de dormir",    # Spanish
    "Dat was toe nou goed",                                # Dutch
    "Sebelum tidur, tak perlu lagi"])                      # Indonesian
def test_a_smaller_neighbour_does_not_win_with_shared_words(text):
    assert tl.language_of(text) not in ("gl-ES", "af-ZA", "ms-MY")


def test_names_do_not_change_the_language():
    names = "Vlasta Šimková and Jiří Dvořák at the café in Ústí"
    assert tl.language_of(f"I met {names}.") == "en-US"
    # Nothing but names: no answer, then the reply's language counts.
    assert tl.language_of("Björn, Åsa, Jörg, José") is None
    assert tl.language_of(
        f"I met {names}, and we talked about what the summer was like for "
        "them.") == "en-US"


def test_the_language_most_of_a_text_is_in_decides():
    czech = "Dnes jsem dlouho přemýšlela, proč mě ta věta tak zasáhla. "
    assert tl.language_of(czech * 3 + "She said: you can stop now.") == "cs-CZ"
    assert tl.language_of("She wrote about the river and the rain. " * 3
                          + czech) == "en-US"


@pytest.mark.parametrize("text", [
    "a" * 200_000, "a'" * 100_000, "ř" * 200_000, "川" * 200_000,
    "' " * 100_000, "आ" * 200_000, " " * 200_000])
def test_a_long_or_strange_text_takes_no_time(text):
    started = time.perf_counter()
    tl.language_of(text)
    assert time.perf_counter() - started < 1.0


# ── Passages in another language ────────────────────────────────────────

LOCALE = {"cs": "cs-CZ", "sk": "sk-SK", "en": "en-US", "de": "de-DE"}
INTRODUCED = {"cs": "Píšeš: „%s“", "sk": "Napísala si: „%s“",
              "en": "You wrote: “%s”", "de": "Du schreibst: „%s“"}


def _sentences():
    out, language = {}, None
    path = Path(__file__).parent / "fixtures" / "language_sentences.txt"
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            language = out.setdefault(line.strip("[]"), [])
        elif line and not line.startswith("#"):
            language.append(line)
    return out


SENTENCES = _sentences()


def _locales(text, locale, words):
    """The locales in which *words*, a part of *text*, are read."""
    pieces = tl.passages(text, locale)
    assert "".join(piece for piece, _its in pieces) == text
    assert all(a[1] != b[1] for a, b in itertools.pairwise(pieces))
    since = text.index(words)
    until, at, found = since + len(words), 0, set()
    for piece, its in pieces:
        if tl._LETTER_OR_DIGIT.search(
                piece[max(0, since - at):max(0, until - at)]):
            found.add(its)
        at += len(piece)
    return found


@pytest.mark.parametrize("language", sorted(LOCALE))
def test_a_sentence_is_never_given_a_wrong_language(language):
    """240 sentences, each in a text of its own language, and quoted and not
    quoted in the three others: its own language or, when it doesn't show
    it clearly, that of the text. Never a third one, but Czech for a Slovak
    one that could be both, and never another one for what stands around
    it."""
    own, right, all_of_them = LOCALE[language], 0, 0
    sentences = SENTENCES[language]
    assert len(sentences) == 60
    for n, sentence in enumerate(sentences):
        before, after = sentences[n - 1], sentences[n - 2]
        assert tl.passages(f"{before} {sentence} {after}", own) == [
            (f"{before} {sentence} {after}", own)]
        for other in sorted(set(LOCALE) - {language}):
            around = LOCALE[other]
            first, last = SENTENCES[other][n], SENTENCES[other][n - 1]
            quoted = INTRODUCED[other] % sentence
            for text in (f"{first} {quoted} {last}",
                         f"{first} {sentence} {last}",
                         f"{first}\n\n{sentence}\n\n{last}"):
                found = _locales(text, around, sentence)
                assert found in ({own}, {around}) or (
                    language == "sk" and found == {"cs-CZ"}), text
                right, all_of_them = right + (found == {own}), all_of_them + 1
                assert _locales(text, around, first) == {around}, text
                assert _locales(text, around, last) == {around}, text
            assert _locales(f"{first} {quoted} {last}", around,
                            quoted.split()[0]) == {around}
    assert right / all_of_them > (0.5 if language == "sk" else 0.7)


AROUND = {
    "en-US": "That sounds like a lot for one evening. %s What would you like "
             "to say to her now?",
    "cs-CZ": "To zní jako hodně na jeden večer. %s Co bys jí teď chtěla "
             "říct?",
    "sk-SK": "To znie ako veľa na jeden večer. %s Čo by si jej teraz chcela "
             "povedať?",
    "de-DE": "Das klingt nach viel für einen Abend. %s Was möchtest du ihr "
             "jetzt sagen?"}


@pytest.mark.parametrize("locale, sentence", [
    # Words that are frequent in another language too, and names.
    *(("en-US", one) for one in (
        "Take a deep breath.", "Take a break.", "Take a walk.",
        "Take a few minutes.", "I take a pill.", "The U.S. is far away.",
        "U.S. politics bore me.", "AI replies are temporarily unavailable.",
        "We met in Rio de Janeiro.", "War in Ukraine again.",
        "Growth through word of mouth.", "Most care is free.")),
    ("cs-CZ", "Je to stále nejrychlejší trasa."),
    ("cs-CZ", "Vždy jej najdu až večer."),
    ("sk-SK", "Vaše Apple Vision Pro je zamknuté."),
    ("sk-SK", "Bez neho a so mnou."),
    ("de-DE", "Alle anderen waren da."),
    ("de-DE", "Regen in 60 Min."),
])
def test_an_ordinary_sentence_stays_in_its_text(locale, sentence):
    text = AROUND[locale] % sentence
    assert tl.passages(text, locale) == [(text, locale)]


@pytest.mark.parametrize("its, sentence", [
    ("cs-CZ", "Sejdeme se 3. ledna ve 14 hodin u babičky, protože tam bude "
              "klid."),
    ("cs-CZ", "Tu zprávu musím napsat do 12. 5. 2026."),
    ("cs-CZ", "Měli jsme např. rozhovor o tom, co bude dál."),
    ("cs-CZ", "Bylo to v roce 2019. Potom jsem odešla."),
    ("sk-SK", "Stretneme sa 3. januára o 14. hodine u babky."),
    ("de-DE", "Wir treffen uns am 3. Mai bei meiner Mutter."),
    ("de-DE", "Das war im 19. Jahrhundert nicht anders als heute."),
    ("hu-HU", "Találkozunk január 3. napján a nagymamánál, mert ott csend "
              "van."),
    ("fi-FI", "Nähdään 3. tammikuuta mummon luona, koska siellä on "
              "hiljaista."),
    ("da-DK", "Vi ses den 3. januar hos min mor, fordi der er stille."),
])
def test_a_number_with_a_full_stop_tears_no_sentence(its, sentence):
    assert _locales(AROUND["en-US"] % sentence, "en-US", sentence) == {its}


@pytest.mark.parametrize("quotation", [
    "“%s”", "„%s“", "„%s”", "\"%s\"", "«%s»", "»%s«", "‘%s’", "‚%s‘", "'%s'",
    "“She said ‘%s’”"])
def test_every_kind_of_quotation_mark(quotation):
    words = "Babička říkávala, že spěch je špatný rádce."
    text = f"I still think about {quotation % words} when I walk by the river."
    pieces = tl.passages(text, "en-US")
    assert [its for _piece, its in pieces] == ["en-US", "cs-CZ", "en-US"]
    # With its marks.
    own = quotation if "She" not in quotation else "‘%s’”"
    assert pieces[1][0].strip() == own % words


@pytest.mark.parametrize("text, around", [
    # Undecided sentences take the language of a line that is all in it.
    ("Seděli jsme na schodech. Ano. Byla to hloupost, přiznávám.", "cs-CZ"),
    ("Seděli jsme na schodech. Byla to hloupost, přiznávám. Ano.", "cs-CZ"),
    # Not of a neighbour on one side only.
    ("Seděli jsme na schodech, jedli třešně. OK.", None),
])
def test_what_shows_no_language_has_the_one_around_it(text, around):
    last = "Ano." if "Ano." in text else "OK."
    whole = f"I found this in the book.\n{text}\nThat was all she wrote."
    assert _locales(whole, "en-US", last) == {around or "en-US"}


@pytest.mark.parametrize("text, locale", [
    # Written without kana, and a relative's words.
    ("「設定」を開いて、次に「音声認識」を選んでください。", "ja-JP"),
    ("Hvis ikke, kan det hende nødetatene sendes til feil sted ved "
     "nødanrop.", "nb-NO"),
    ("I like “Yesterday”, “Café Müller” and “Rock'n'Roll”.", "en-US"),
    ("It's the dogs' bowl, isn't it? 'Tis hers, and that's fine.", "en-US"),
    ("", "en-US"), ("“”", "en-US"), ("12:30: „15. 3.“", "cs-CZ"),
])
def test_what_is_no_other_language_stays(text, locale):
    assert all(its == locale for _piece, its in tl.passages(text, locale))
    assert "".join(piece for piece, _its in tl.passages(text, locale)) == text


@pytest.mark.parametrize("text, locale", [
    ("Možná je to přesně ten fresh start, o kterém mluvíš už od jara.",
     "cs-CZ"),
    ("You called it Někde u starého mostu, and it stayed with me.", "en-US"),
])
def test_foreign_words_in_a_sentence_have_the_sentences_language(text,
                                                                 locale):
    assert tl.passages(text, locale) == [(text, locale)]


LONG = {
    "dots": "a" + "." * 4000 + "a",
    "dots and a space": "a" + "." * 4000 + " a",
    "two signs in turn": "a" + "?!" * 2000 + "a",
    "a sign that ends and one that doesn't": "a" + ".-" * 2000 + "a",
    "a line of dashes": "- " * 2000,
    "a table row": "| river | bridge | 12:30 " * 170,
    "a code block": "    x = f(a[0], \"b\").c('d')  # e.g. !!\n" * 110,
    "one line of code": "x=f(a[0],\"b\").c('d');" * 180,
    "short sentences": "a. " * 1300,
    "introductions": "a: " * 1300,
    **{f"{sign!r} again and again": sign * (4000 // len(sign)) for sign in (
        "“", "„", "'", "'a ", "a'", "‘a’a", "\"", ". ", "“a” ", "\n", "a.\n",
        "。", "。」", "»«", "ř “the ”")},
}


@pytest.mark.parametrize("what", sorted(LONG))
def test_no_text_takes_time(what):
    """A part of 4,000 signs. The time may grow with the text, not with its
    square or its cube."""
    def seconds():
        started = time.perf_counter()
        pieces = tl.passages(LONG[what], "en-US")
        tl.language_around_quotations(LONG[what])
        assert "".join(tl.sentences(LONG[what])) == LONG[what]
        took = time.perf_counter() - started
        assert "".join(piece for piece, _its in pieces) == LONG[what]
        return took
    seconds()   # The word lists are made once.
    assert min(seconds() for _ in range(3)) < 0.1


@pytest.mark.parametrize("text, most", [
    ("You said it was enough. Řeka byla hlasitější, než tvrdil vodočet, a "
     "ty sis to zapsala. Celý den pršelo.", "cs-CZ"),
    ("You said it was enough for you. And then it rained all day. Celý den "
     "pršelo.", "en-US"),
    # One word of it is enough where the two have no letter in common.
    ("今日は川沿いを散歩して、少し楽になった。 It was fine.", "ja-JP"),
    ("It was fine, and then we went home by the river. 雨だ。", "en-US"),
    ("Je to tak. Je to tak.", None), ("", None),
])
def test_the_language_of_most_of_a_text(text, most):
    assert tl.language_around_quotations(text) == most


@pytest.mark.parametrize("line, sentences", [
    ("One. Two! Three?", ["One. ", "Two! ", "Three?"]),
    ("Wait... what?! No.\n", ["Wait... what?! ", "No.\n"]),
    # Who writes no capital letters ends sentences before small ones.
    ("i left. it rained.", ["i left. ", "it rained."]),
    ("3. ledna 2026. Potom nic.", ["3. ledna 2026. ", "Potom nic."]),
    ("Am 12. 5. or on 5. Mai.", None),
    ("She wrote. “Ano” and left.", ["She wrote. ", "“Ano” and left."]),
    ("She said it.” Then she left.", ["She said it.” ", "Then she left."]),
    ("(It was late.) We left.", ["(It was late.) ", "We left."]),
    ("You wrote: it rained", ["You wrote: ", "it rained"]),
    ("**You wrote:** it rained", ["**You wrote:** it rained"]),
    ("At 12:30 we had 3.5 km to loore.org", None),
    ("雨だ。川へ行く。", ["雨だ。", "川へ行く。"]),
    ("「雨だ。」と言った。", ["「雨だ。」", "と言った。"]),
    ("a - b, c\n", None), ("", []),
])
def test_where_a_sentence_ends(line, sentences):
    assert [line[start:end] for start, end in tl._sentences(line)] == (
        [line] if sentences is None else sentences)


@pytest.mark.parametrize("text, sentences", [
    ("One. Two! Three?\n\nFour.", ["One. ", "Two! ", "Three?\n\n", "Four."]),
    # In doubt it is one: torn, it would be heard.
    ("On 5. Mai Dr. Smith met J. Novák. He left.",
     ["On 5. Mai Dr. Smith met J. Novák. ", "He left."]),
    ("It was... well, late. Three things: One. two", [
        "It was... well, late. ", "Three things: One. two"]),
    ("“No!” she said. “(Yes.) No.” And", [
        "“No!” she said. ", "“(Yes.) ", "No.” ", "And"]),
    ("雨だ。川へ行く。「雨だ。」と言った。", [
        "雨だ。", "川へ行く。", "「雨だ。」と言った。"]),
    # A line of signs belongs to what stands before it.
    ("— \nOne.\n***\nTwo.", ["— \nOne.\n***\n", "Two."]),
    ("", []), ("...", ["..."]),
])
def test_the_sentences_a_request_names(text, sentences):
    assert tl.sentences(text) == sentences
