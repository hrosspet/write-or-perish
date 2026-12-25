"""How long a text takes to say, whatever its script (#848), and what is
decided by it: how long a reading may last, how a text is cut into parts,
when a streamed part is cut.

READ holds how long texts were when read: by macOS voices (2026-12-23, at
the pace of the Realtime model's English) and, for the short ones, by
gpt-realtime-2.1-mini itself. The texts are invented. Before utils/
spoken_length.py a character counted the same in every script, and the
realtime engine gave up on every longer Chinese, Japanese or Korean text:
it stopped each reading as one that runs on. No request leaves this
machine.
"""
import time

import pytest

from backend.tests.test_realtime_speech import (
    FakeServer, reading_events, speaker, speech_pcm)
from backend.utils import audio_processing as ap
from backend.utils import realtime_speech as rs
from backend.utils import spoken_length as sl
from backend.utils.tts_stream_text import ChunkPlanner, SpeechSchedule

SETTINGS = rs.CheckSettings()

EN = ("You stood by the river again last night and heard the water rise. The "
      "gauge didn't show it until twenty to eleven. You wrote that nobody "
      "would believe you, and then you measured it, and you were right. What "
      "made you wait before you called your colleague? Perhaps it is worth "
      "writing down what you heard, before the numbers explain it away.")
ZH = ("昨天夜里你又站在河边，听见水在上涨。水位计直到十点四十分才显示出来。你写道，没有人会"
      "相信你，然后你去测量，结果你是对的。是什么让你等了那么久才给同事打电话？也许值得把你听到"
      "的写下来，趁数字还没有把它解释掉。")
JA = ("昨日の夜、あなたはまた川のそばに立って、水が増えていく音を聞きました。水位計がそれを示し"
      "たのは、十時四十分になってからでした。誰も信じてくれないだろうと書いたあと、あなたは自分"
      "で測り、そして正しかったのです。同僚に電話をする前に、どうして待ったのでしょうか。")
KO = ("어젯밤 당신은 다시 강가에 서서 물이 불어나는 소리를 들었습니다. 수위계는 열 시 사십 "
      "분이 되어서야 그것을 보여 주었습니다. 아무도 믿지 않을 거라고 썼지만, 직접 재어 보니 "
      "당신이 옳았습니다. 동료에게 전화하기 전에 왜 기다렸나요?")
TH = ("เมื่อคืนนี้คุณยืนอยู่ริมแม่น้ำอีกครั้งและได้ยินเสียงน้ำสูงขึ้น "
      "มาตรวัดน้ำเพิ่งแสดงให้เห็นตอนสี่ทุ่มสี่สิบนาที คุณเขียนว่าจะไม่มีใครเชื่อคุณ "
      "แล้วคุณก็ไปวัด และคุณเป็นฝ่ายถูก")
AR = ("وقفت الليلة الماضية مرة أخرى عند النهر وسمعت الماء يرتفع. لم يظهر "
      "المقياس ذلك إلا في الحادية عشرة إلا عشرين دقيقة. كتبت أن أحدا لن "
      "يصدقك، ثم قست، وكنت على حق.")
HE = ("אתמול בלילה עמדת שוב ליד הנהר ושמעת את המים עולים. מד המים הראה את "
      "זה רק בעשרים לאחת עשרה. כתבת שאף אחד לא יאמין לך, ואז מדדת, וצדקת.")
HI = ("कल रात आप फिर से नदी के किनारे खड़ी थीं और आपने पानी को बढ़ते हुए सुना। "
      "मापक ने यह रात के दस बजकर चालीस मिनट पर ही दिखाया। आपने लिखा कि कोई "
      "आप पर विश्वास नहीं करेगा, फिर आपने नापा, और आप सही थीं।")
MIXED = ("昨天我在Loore里写了三千字，the water was rising again，但是没有人注意到。"
         "My gauge showed 22:40，水位计也是。")
ITEMS = ("Key,Tea,Two lamps,The book,Tape,Call Lene,Milk,Fuses,Wenzel,Cups,"
         "Iron,Glue,Table,List,Door,Chairs,Soap,Cable,Radio,Plug").split(",")
ZH_ITEMS = "钥匙,茶,两盏灯,本子,胶带,给莲娜打电话,牛奶,保险丝,杯子,熨斗".split(",")
NUMBERS = "\n".join((
    "3.1.2026, 9:29, 1,234,567, 2,880,656.33",
    "14.9.2026, 22:42, 804, 1,876.00",
    "10.10.2026, 11:31, 38,412, 89,628.00",
    "2.12.2026, 7:27, 2,000,000, 4,666,666.67",
    "28.12.2026, 18:38, 90,317, 210,739.67",
    "31.12.2026, 23:43, 1,500, 3,500.00",
    "4.12.2026, 8:28, 803,111, 1,873,925.67",
    "12.12.2026, 10:30, 34,012, 79,361.33"))

# (text, seconds of one voice reading it)
READ = {
    "English": (EN, 21.8), "Chinese": (ZH, 22.5), "Japanese": (JA, 24.2),
    "Korean": (KO, 23.6), "Thai": (TH, 17.5), "Arabic": (AR, 21.3),
    "Hebrew": (HE, 11.4), "Hindi": (HI, 14.6),
    "two scripts": (MIXED, 10.8),
}


@pytest.mark.parametrize("name", READ)
@pytest.mark.parametrize("times", [1, 4, 12])
def test_a_whole_reading_may_last_as_long_as_it_takes(name, times):
    text, seconds = READ[name]
    result = rs.duration_check(" ".join([text] * times), seconds * times,
                               SETTINGS)
    assert result.passed, result.describe()


@pytest.mark.parametrize("name, seconds", [
    ("昨天夜裡你又站在河邊，聽見水在上漲。水位計直到十點四十分才顯示出來。", 8.45),
    ("昨日の夜、あなたはまた川のそばに立って、水が増える音を聞きました。なぜ待ったのですか。", 7.6),
    ("어젯밤 당신은 다시 강가에 서서 물이 불어나는 소리를 들었습니다. 왜 기다렸나요?", 6.6),
    ("เมื่อคืนนี้คุณยืนอยู่ริมแม่น้ำอีกครั้งและได้ยินเสียงน้ำสูงขึ้น ทำไมคุณถึงรอ", 6.4),
    ("وقفت الليلة الماضية مرة أخرى عند النهر وسمعت الماء يرتفع. لماذا انتظرت؟", 6.55)],
    ids=["Chinese", "Japanese", "Korean", "Thai", "Arabic"])
def test_the_pace_of_the_model_itself_is_met(name, seconds):
    """gpt-realtime-2.1-mini, 2026-12-23: within a fifth of the estimate."""
    assert rs.expected_seconds(name, SETTINGS) == pytest.approx(
        seconds, rel=0.2)


# Thai and Arabic were read by slow voices: less than half of that is a
# fifth more than half of what the model needs.
@pytest.mark.parametrize("name", [n for n in READ
                                  if n not in ("Thai", "Arabic")])
def test_a_reading_that_breaks_off_or_runs_on_is_still_caught(name):
    text, seconds = READ[name]
    for part, passed in ((0.5, False), (1, True), (2, False)):
        result = rs.duration_check(" ".join([text] * 4), seconds * 4 * part,
                                   SETTINGS)
        assert result.passed is passed, (part, result.describe())


@pytest.mark.parametrize("text, seconds", [
    ("\n".join(f"- {i}" for i in ITEMS * 3), 59.0),
    ("\n".join(f"- {i}" for i in ITEMS * 3), 46.9),
    ("\n".join(f"{n}. {i}" for n, i in enumerate(ITEMS * 3, 1)), 99.8),
    ("\n".join(f"- {i}" for i in ZH_ITEMS * 4), 43.2),
    ("- Key\n- Tea\n- Two lamps\n- The book\n- Tape\n- Call Lene", 5.95),
    ("Why? Why not? Why now? Why you? " * 8, 56.0),
    (NUMBERS, 93.9), (NUMBERS, 64.9),
    ("1,000,000. 2,000,000. 30,000. 400,000. 5,000,000.", 5.0),
    ("2000000", 0.9),
    (", ".join(str(y) for y in range(1960, 2026, 3)), 35.0)],
    ids=["a list by the model's pace", "a list", "a numbered list",
         "a Chinese list", "the model's own", "very short sentences",
         "numbers in English", "numbers in Chinese", "round numbers",
         "one round number", "years"])
def test_lists_and_numbers_take_their_time(text, seconds):
    result = rs.duration_check(text, seconds, SETTINGS)
    assert result.passed, result.describe()


def test_a_list_that_runs_on_is_still_caught():
    text = "\n".join(f"- {i}" for i in ITEMS * 3)
    assert not rs.duration_check(text, 2 * 59.0, SETTINGS).passed
    assert not rs.duration_check(NUMBERS, 2 * 93.9, SETTINGS).passed


def test_prose_has_the_limits_it_was_measured_with():
    """The limits were set on 139 English readings: nothing moves there."""
    chars = len(EN.replace(",", "").replace(".", "").replace("?", "")
                .replace("'", " "))
    assert rs.expected_seconds(EN, SETTINGS) == pytest.approx(
        chars * 0.0665)
    shortest, longest = rs.duration_bounds(EN * 3, SETTINGS)
    expected = rs.expected_seconds(EN * 3, SETTINGS)
    assert (shortest, longest) == (
        pytest.approx(expected * 0.6), pytest.approx(expected * 1.8))


def test_vowel_points_take_no_time():
    assert rs.speakable_chars("وَقَفَ") == rs.speakable_chars("وقف")
    assert rs.speakable_chars("שָׁלוֹם") == rs.speakable_chars("שלום")


# ── The other checks: words, where words are not divided ───────────────

def _read(text, transcript, seconds, heard):
    """What the engine makes of one reading: None, or the failed check."""
    server = FakeServer(reading_events(speech_pcm(seconds), transcript))
    s = speaker(server, transcribe=lambda wav: heard.pop(0), attempts=1,
                settings=rs.CheckSettings())
    try:
        assert s.speak(text).seconds == pytest.approx(seconds, abs=0.1)
    except rs.RealtimeSpeechFailed as e:
        return e.__cause__.check
    finally:
        s.close()


def test_a_long_chinese_text_is_read_to_its_end():
    text = ZH * 4
    assert _read(text, text, 90.0, [text[:26], text[-25:]]) is None


@pytest.mark.parametrize("text, other", [
    ("這個問題讓我們覺得很難過，後來你還是寫了下來。",
     "这个问题让我们觉得很难过，后来你还是写了下来。"),
    ("어젯밤 당신은 다시 강가에 서서 물이 불어나는 소리를 들었습니다.",
     "어젯밤 당신은 다시 강가에 서서 물이 불어 나는 소리를 들었 습니다"),
    ("你十点四十分才听见水在上涨，对吗？", "你10:40分才听见，水在上涨对吗"),
    ("今天你写了三千二百字，明天呢？", "今天你写了3200字。明天呢")],
    ids=["simplified for traditional", "other spaces", "a time", "a number"])
def test_another_way_to_write_the_same_words_is_no_fault(text, other):
    seconds = rs.expected_seconds(text, SETTINGS)
    assert _read(text, other, seconds, [other]) is None


@pytest.mark.parametrize("text, preamble, more", [
    (ZH, "好的，我来为你朗读一下这段文字：", "你想继续聊聊这件事吗？我可以帮你。"),
    (JA, "はい、それでは読み上げますね。", "ほかに読んでほしいものはありますか。"),
    (KO, "네, 지금부터 읽어 드리겠습니다. ", " 더 도와드릴 일이 있으면 말씀해 주세요."),
    (TH, "ได้ค่ะ ฉันจะอ่านให้ฟังนะคะ ", " มีอะไรให้ฉันช่วยอีกไหมคะ บอกฉันได้เสมอนะคะ")],
    ids=["Chinese", "Japanese", "Korean", "Thai"])
def test_words_of_the_models_own_are_heard(text, preamble, more):
    text = " ".join([text] * 2)     # long enough for two clips
    seconds = rs.expected_seconds(text, SETTINGS)
    start, end = text[:26], text[-26:]
    assert _read(text, text, seconds, [start, end]) is None
    assert _read(text, text, seconds, [preamble + start[:8], end]) == "edge"
    assert _read(text, text, seconds, [start, end[-8:] + more]) == "edge"
    assert _read(text, text + more, seconds, [start, end]) == "transcript"


def test_chinese_words_left_out_are_seen_in_the_transcript():
    left_out = ZH.replace("你写道，没有人会相信你，然后你去测量", "")
    assert not rs.transcript_check(ZH, left_out, SETTINGS).passed


def test_a_hindi_word_is_one_word():
    assert len(rs.words("हिन्दी में पानी")) == 3
    assert rs.words("Ťažšie café 3,200") == ["tazsie", "cafe", "#"]


def test_japanese_is_not_taken_for_a_chinese_script():
    units = rs.words("話を聞く国の気持ち")
    assert rs._in_one_script(units, list(units)) == (units, units)


# ── Cutting ─────────────────────────────────────────────────────────────

RATES = ap.SPEECH_RATES["realtime"]


@pytest.mark.parametrize("text", [ZH, JA, KO, TH, HI, MIXED], ids=[
    "Chinese", "Japanese", "Korean", "Thai", "Hindi", "two scripts"])
def test_a_part_lasts_as_long_in_every_script(text):
    """4,096 letters are 4.5 minutes of sound; as many Chinese characters
    would be 16, longer than one answer of the engine lasts."""
    joined = " ".join([text] * 60)
    parts = [c for c, _t, _s in ap.section_aware_chunk_text(
        joined, rates=RATES)]
    assert "".join("".join(parts).split()) == "".join(joined.split())
    assert max(sl.spoken_length(p) for p in parts) <= ap.TTS_MAX_CHARS
    # The first part is as quick to make as an English one.
    assert 80 <= sl.spoken_length(parts[0]) <= 3.0 * RATES.gen_chars_per_sec


@pytest.mark.parametrize("text", [ZH, JA], ids=["Chinese", "Japanese"])
def test_a_text_without_spaces_is_cut_at_its_sentences(text):
    parts = [c for c, _t, _s in ap.section_aware_chunk_text(
        text * 30, rates=RATES)]
    assert len(parts) > 3
    assert all(p[-1] in "。？" for p in parts)


def test_a_closing_mark_stays_with_its_sentence():
    text = "他说：「水在上涨。」然后他走了。"
    assert ap._split_at_sentence(text, 9) == text.index("然")
    assert ap._split_at_sentence(text, 10) == text.index("然")


def test_the_first_part_keeps_its_closing_mark_too():
    """A first part that would be under 80 characters, as most Chinese
    ones, is cut by _split_at_word."""
    text = "他说：「水在上涨，水在上涨，真的。」然后他走了，走得很远很远很远。"
    end = text.index("」") + 1
    for room in range(end - 1, end + 5):
        assert ap._split_at_word(text, room) == end


@pytest.mark.parametrize("text", [
    "水。" + "。" * 9000 + "水" * 50, "好！" + "！" * 9000,
    ("水" * 60 + "。" + "」" * 6000) * 2 + "水",
    "a" * 4095 + "。」」" + "b" * 50],
    ids=["full stops", "exclamation marks", "brackets", "at the limit"])
def test_a_row_of_closing_marks_never_makes_a_part_too_long(text):
    """The Speech API refuses a part of more than 4,096 characters."""
    planner = ChunkPlanner()
    planner.add([("text", text)])
    planner.close()
    streamed = []
    while not planner.done:
        streamed.append(planner.take(ap.TTS_MAX_CHARS).text)
    for parts in (streamed, ap.chunk_text(text, ap.TTS_MAX_CHARS),
                  [c for c, _t, _s in ap.section_aware_chunk_text(
                      text, rates=RATES)]):
        assert max(len(p) for p in parts) <= ap.TTS_MAX_CHARS
        assert "".join(parts) == text


def test_a_sentence_too_long_is_cut_at_a_comma_not_at_a_far_space():
    text = "Loore 里" + "水" * 30 + "，" + "河" * 40
    assert ap._split_at_sentence(text, 50) == text.index("，") + 1
    assert ap._split_at_sentence("Loore 里" + "水" * 60, 50) == 50


def test_an_english_text_is_cut_as_before():
    text = EN + " " + EN
    assert sl.reach(text, 318) == 318 and sl.reach(text, 5000) == len(text)
    assert ap._split_at_sentence("no end of a sentence here at all", 12) == 11
    assert ap._split_at_word("no end of a sentence here", 12) == 12
    assert ap._split_at_word("no end of a sentence here", 11) == 10


def test_a_streamed_chinese_reply_begins_after_a_sentence_or_two():
    """The first part is cut when about 80 letters' worth is there: 22
    Chinese characters, not 80."""
    planner, schedule = ChunkPlanner(), SpeechSchedule(RATES)
    for n in range(0, len(ZH), 3):
        planner.add([("text", ZH[n:n + 3])])
        limit, jit, min_chars, _wake = schedule.next_cut(
            0.0, planner.pending_chars)
        chunk = planner.take(limit, jit, min_chars)
        if chunk is not None:
            break
    assert chunk.text == ZH[:ZH.index("你写道")]
    assert n < 45


def test_the_time_grows_with_the_text():
    started = time.perf_counter()
    ap.section_aware_chunk_text(ZH * 400, rates=RATES)
    ap.section_aware_chunk_text("水" * 40000, rates=RATES)
    rs.duration_bounds("1 000" * 8000, SETTINGS)
    rs.duration_bounds("。" * 40000, SETTINGS)
    rs.duration_bounds("\n" * 40000, SETTINGS)
    # A streamed row of full stops, looked at after every few characters.
    planner = ChunkPlanner()
    for _ in range(4000):
        planner.add([("text", "。。。")])
        planner.take(4096, jit=True, min_chars=80)
    assert time.perf_counter() - started < 5.0
