"""Which language a text is in (A.238, utils/text_language.py): what a
speech engine is told, found without sending the text anywhere.

Three answers matter: the right one; none, when the text does not say it;
and never a wrong one that sounds sure.
"""
import time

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
