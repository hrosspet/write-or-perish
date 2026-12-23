"""What must stay (utils/share_finding.py): how a text is cut into pieces,
what the check's answers count as, and the rules that need no model. The
principle: whatever cannot be read, placed or understood counts as found.
"""
import json

import pytest

from backend.utils import share_finding as f

ENTRIES = [
    {"id": 11, "date": "2026-03-15", "text":
     "Third Saturday of the repair café. The queue at the door was the "
     "trouble again: Thomas let everybody in at once. From now on one "
     "person writes the names on a board, and nobody sits down before "
     "their name is called.\nThe key hangs behind my door."},
    {"id": 12, "date": "2026-04-19", "text":
     "We lay the tools out the evening before. It takes twenty minutes. "
     "In the morning it took an hour, because everybody asked me where "
     "things are. Marit has a cold."},
]
TEXT = ("Write the names on a board at the door, one after the other. "
        "Nobody sits down before their name is called. That ends the "
        "queue at the tables.\n\n"
        "Lay the tools out the evening before. It takes twenty minutes, "
        "and in the morning it takes an hour.")


def written(**changes):
    return {"names": ["Thomas", "Marit"],
            "stays": [{"e": 1, "words": "The key hangs behind my door",
                       "why": "safety"}],
            "own": [], "nothing": "", "title": "How a Saturday starts",
            "text": TEXT, "for_whom": "Somebody who starts one.",
            "why": "It took a year to learn.",
            "used": [{"e": 1, "words": "one person writes the names on a "
                      "board"}], **changes}


def fine(n):
    return {"n": n, "e": 1, "words": "", "shows": "nothing", "why": "fine",
            "instead": ""}


def checked(total, **changes):
    return {"names": ["Thomas", "Marit"],
            "checked": [fine(n) for n in range(1, total + 1)],
            "together": [], **changes}


def pieces(title, text):
    return f.sentences(f.split_text(title, text))


def model(*answers):
    """A ``complete`` that gives *answers* in order; the last one stays."""
    left, asked = list(answers), []

    def complete(messages, schema, name, max_tokens, small, **_):
        asked.append((name, messages[1]["content"]))
        answer = left.pop(0) if len(left) > 1 else left[0]
        return answer if isinstance(answer, str) else json.dumps(answer)
    complete.asked = asked
    return complete


def look(answer, text=TEXT):
    return f.check("A title", text, ENTRIES, model(answer))["found"]


# ── Pieces ──────────────────────────────────────────────────────────────

def test_split_and_rejoin_give_the_text_back():
    text = ("# Before\n\n1. Lay out the tools. Count them!\n2. Write a "
            "list\n\n- a fuse (3 A)\n- \"Is it on?\" Ask that first.\n\n"
            "> Said twice. Meant once.\n\n24. August was dry.")
    assert f.rejoin(f.split_text("A title", text), {}) == ("A title", text)


def test_nothing_that_leaves_is_missing_from_the_check():
    """The end of a very long sentence is checked like its start."""
    long_list = ", ".join(f"a thing with the number {n}" for n in range(300))
    text = f"Bring {long_list}, and the key from Thomas."
    got = pieces("A title", text)
    assert max(map(len, got)) <= f.MAX_PIECE_CHARS
    assert " ".join(got[1:]) == text
    sent = f.check_messages("A title", text, ENTRIES)[1]["content"]
    for piece in got:
        assert json.dumps(piece, ensure_ascii=False) in sent
    assert "Thomas" in got[-1]
    # A word without an end is cut too, and comes together again.
    block = "x" * 1500
    assert "".join(pieces("", block)) == block
    assert f.rejoin(f.split_text("T", block), {}) == ("T", block)


def test_a_dropped_piece_takes_its_line_and_the_list_counts_on():
    text = "1. First. More.\n2. Second.\n3. Third."
    lines = f.split_text("T", text)
    assert f.sentences(lines) == ["T", "First.", "More.", "Second.", "Third."]
    assert f.rejoin(lines, {3: "", 4: ""}) == ("T", "1. First.\n2. Third.")


# ── What an answer counts as ────────────────────────────────────────────

def test_a_harmless_answer_finds_nothing():
    assert look(checked(6)) == {}


def test_of_two_answers_for_one_sentence_the_finding_counts():
    bad = {**fine(3), "shows": "that Marit is ill", "why": "health",
           "instead": "Two of us are enough."}
    for rows in ([bad, fine(3)], [fine(3), bad]):
        got = look(checked(6, checked=[fine(n) for n in (1, 2, 4, 5, 6)]
                           + rows))
        assert got == {3: {"why": "health",
                           "instead": "Two of us are enough."}}


def test_a_sentence_nobody_answered_for_is_found():
    got = look(checked(6, checked=[fine(n) for n in range(1, 6)]))
    assert got == {6: {"why": "unchecked", "instead": ""}}


@pytest.mark.parametrize("change", [
    {"why": "something new"}, {"why": None}, {"why": ""},
    {"shows": "who has the key"}, {"instead": "Something else."}])
def test_what_is_not_plainly_fine_is_found(change):
    got = look(checked(6, checked=[fine(n) for n in range(1, 6)]
                       + [{**fine(6), **change}]))
    assert list(got) == [6]


def test_a_clean_sentence_that_is_the_sentence_itself_is_none():
    text = pieces("A title", TEXT)[2]
    row = {**fine(3), "why": "person", "instead": f' "{text}" '}
    got = look(checked(6, checked=[fine(n) for n in (1, 2, 4, 5, 6)] + [row]))
    assert got[3]["instead"] == ""


@pytest.mark.parametrize("drop", [0, 99, None, "x", 2.5])
def test_a_finding_of_several_sentences_never_vanishes(drop):
    row = {"n": [2, 5], "shows": "that somebody left", "why": "love",
           "drop": drop}
    assert set(look(checked(6, together=[row]))) == {2, 5}
    row.pop("drop")
    assert set(look(checked(6, together=[row]))) == {2, 5}


def test_a_finding_of_several_without_a_reason_counts():
    row = {"n": [2, 5], "shows": "that somebody left", "drop": 5}
    assert look(checked(6, together=[row])) == {
        5: {"why": "unclear", "instead": ""}}


@pytest.mark.parametrize("answer", [
    "", "[]", "not json", checked(6, checked=None),
    checked(6, checked=["1 is fine"]), checked(6, together=None),
    checked(6, names=None),
    checked(6, checked=[fine(1), fine(2)]),
    checked(6, together=[{"n": [], "shows": "it", "why": "love", "drop": 0}]),
    checked(6, checked=[fine(n) for n in range(1, 7)] + [
        {**fine(9), "why": "person", "shows": "who it is"}])])
def test_an_answer_that_cannot_be_read_is_no_check(answer):
    complete = model(answer)
    with pytest.raises(f.AnswerUnreadable):
        f.check("A title", TEXT, ENTRIES, complete)
    assert len(complete.asked) == 2


# ── Names ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sentence", [
    "Ask Thomas.", "Thomas's board", "THOMAS knows.", "for tomas",
    "Tho\u00admas", "with Th\u200bomas"])
def test_a_name_is_found(sentence):
    names = ["Tomas"] if "tomas" in sentence else ["Thomas"]
    assert f.names_in(f.clean(sentence), names)[0]


@pytest.mark.parametrize("name,sentence", [
    ("Tomáš", "Řekla jsem to Tomášovi."), ("Marek", "Dala to Markovi."),
    ("Jana", "Bez Jany to nejde."), ("Marta", "S Martou je to snazší."),
    ("Thomas Brandt", "Ask Mr Brandt."), ("Anna-Lena", "Lena knew."),
    ("L.-O.", "Then L. came."),
    ("Karel", "Půjčila jsem to Karlovi."), ("Karel", "Bez Karla to nejde."),
    ("Pavel", "S Pavlem je to snazší."), ("Lenka", "Řekla jsem to Lence."),
    ("Monika", "Řekla jsem to Monice."), ("Olga", "Dej to Olze."),
    ("Praha", "Tak to dělají v Praze."), ("Věra", "Řekni to Věře."),
    ("Jiří", "Bez Jiřího to nejde."), ("Jiří", "Řekni to Jiřímu."),
    ("Novotný", "Bez Novotného ne."), ("Novotný", "Řekni to Novotnému."),
    ("Novotný", "S Novotným to jde."), ("Ирина", "Мы сделали это с Ириной."),
    ("Ирина", "Без Ирины не выйдет."), ("Павел", "Без Павла не выйдет."),
    ("Γιώργος", "με τον Γιώργο"), ("민수", "열쇠는 민수가 가지고 있다.")])
def test_a_name_is_found_in_its_other_forms(name, sentence):
    assert f.names_in(sentence, [name])[0]


@pytest.mark.parametrize("name,sentence", [
    ("王伟", "这是王伟教我的。"), ("王 伟", "这是王伟教我的。"),
    ("田中さん", "それは田中が教えてくれた。"), ("สมชาย", "ถามสมชายก่อน"),
    ("Thomas", "それはThomasさんです。")])
def test_a_name_is_found_where_no_space_stands_around_it(name, sentence):
    entry = [{"id": 1, "date": "2026-03-01", "text": sentence}]
    assert f.names_in(sentence, [name])[0]
    assert f.listed_names([name], entry) == [name]
    # One sign alone is a name and also a word.
    assert f.names_in("国王来了。", ["王"]) == ([], ["王"])


@pytest.mark.parametrize("name,sentence", [
    ("Will", "Will it hold? You will see."), ("Rose", "The price rose."),
    ("Mark", "Mark each lamp."), ("Anna", "An answer."),
    ("Jan", "In January nobody came."), ("Thomas", "That most people know."),
    ("A.", "A lamp."), ("Karel", "A carol."), ("Pavel", "The pavement."),
    ("Иван", "Ива растёт у воды."), ("王伟", "国王来了。")])
def test_a_word_is_not_taken_for_a_name(name, sentence):
    assert not f.names_in(sentence, [name])[0]


def test_a_word_that_may_be_a_name_is_asked_about():
    assert f.names_in("Mark each lamp.", ["Mark"]) == ([], ["Mark"])
    assert f.names_in("Then Mark each lamp.", ["Mark"])[0] == ["Mark"]
    sent = f.check_messages("T", "Mark each lamp.", ENTRIES,
                            names=["Mark"])[1]["content"]
    assert '"Mark" in 2' in sent


def test_the_names_a_model_lists():
    got = f.listed_names(
        ["Thomas", "thomas", "Thomas Brandt", "none", "", "Marit,"], ENTRIES)
    assert got == ["Thomas", "thomas", "Thomas Brandt", "Marit"]
    assert f.shown_names(got, ENTRIES) == ["Thomas", "Marit"]
    with pytest.raises(f.AnswerUnreadable):
        f.listed_names(None, ENTRIES)


# ── Numbers, addresses, links ───────────────────────────────────────────

def ruled(text, names=(), stays=()):
    return f.rule_findings("T", text, names, stays)


@pytest.mark.parametrize("number", [
    "555 123 4567", "555-123-4567", "555.123.4567", "(555) 123-4567",
    "555\u00a0123\u00a04567", "555\u202f123\u202f4567", "555\t123\t4567",
    "555\u2013123\u20134567", "555\u2011123\u20114567", "555 / 123 / 4567",
    "555_123_4567", "5551234567", "+420 777 123 456", "777 123 456",
    "+49 (0)176 555 1234", "0176/5551234", "030 5551234", "06 12 34 56 78",
    "06.12.34.56.78", "+49 2041-12-34 56",
    "\uff10\uff11\uff17\uff16 \uff15\uff15\uff15 \uff11\uff12\uff13\uff14",
    "4111 1111 1111 1111", "DE89 3704 0044 0532 0130 00",
    "GB29NWBK60161331926819"])
@pytest.mark.parametrize("around", [
    "Ring {} before you come.", "Ring me,{}", "The café.{}", "({})", "{}."])
def test_a_number_to_ring_is_found(number, around):
    assert ruled(around.format(number)), number


@pytest.mark.parametrize("text", [
    "On 2026-12-30 we meet.", "On 30.12.2026 we meet.", "30/12/2026",
    "From 2024-2026 it grew.", "2024 2025 2026", "In 2019, 2020 and 2021.",
    "Between 09.30-12.30 it is full.", "10:00\u201313:00",
    "We mended 41 lamps, 12 kettles, 7 radios and 3 toasters.",
    "It needs 0.0000005 of it.", "That is 1,250,000 stitches.",
    "Use 3 A, 5 A or 13 A.", "Heat it to 800\u20131000 degrees.",
    "5 x 20 mm, 250 V", "12.5 or 13.5 or 14.5"])
def test_dates_and_counts_are_no_numbers_to_ring(text):
    assert not ruled(text), text


@pytest.mark.parametrize("text", [
    "555-1234", "555.1234", "It takes 5 10 15 20 25 minutes."])
def test_digits_that_may_be_a_number_are_asked_about(text):
    assert not ruled(text)
    sent = f.check_messages("T", text, ENTRIES)[1]["content"]
    assert "These digits could be" in sent


def test_a_number_cut_in_two_by_the_pieces_is_found_whole():
    assert set(ruled("Ring 0176. 555. 1234. Then come.")) >= {2, 3, 4}
    text = "word " * 78 + "0176 5551 2345 and more words after it"
    assert len(pieces("T", text)) == 3
    assert ruled(text)


@pytest.mark.parametrize("text", [
    "Write to ines@example.org.", "Write to @somebody.",
    "ines [at] example.org", "ines (at) example org",
    "See https://docs.google.com/document/d/1a2b3c", "wa.me/49176555",
    "https://example.org/list?key=abc", "chat.whatsapp.com/Ab3dEf9hIjK",
    "https://example.org/a8f3k29dk2"])
def test_an_address_or_a_private_link_is_found(text):
    assert ruled(text)


def test_an_ordinary_link_is_the_checks():
    assert not ruled("See https://en.wikipedia.org/wiki/Fuse_(electrical)")


def test_what_the_writer_put_among_what_stays_is_found_in_the_text():
    stays = [{"id": 11, "words": "Thomas let everybody in at once",
              "why": "person"}, {"id": 11, "words": "the queue",
                                 "why": "anger"}]
    text = "The queue is long. When Thomas let everybody in  at once, no."
    assert ruled(text, (), stays) == {
        3: {"why": "person", "instead": "", "names": []}}


def test_a_whole_sentence_of_what_stays_is_found_however_short_it_is():
    stays = [{"id": 11, "words": "He drinks again.", "why": "health"},
             {"id": 11, "words": "again", "why": "health"}]
    assert ruled("The hall is cold. He drinks again. Lock it again.", (),
                 stays) == {3: {"why": "health", "instead": "", "names": []}}
    assert ruled("The drinks again are cold.", (), stays) == {}


# ── The whole way ───────────────────────────────────────────────────────

def test_a_text_without_spaces_between_words_is_long_enough():
    """Chinese, Japanese and Thai: signs are counted, not spaces."""
    text = ("让一个人在门口的白板上写名字。叫到名字之前谁也不要坐下。这样桌子旁边就不会"
            "排队。前一天晚上把工具摆好，只要二十分钟。早上摆就要一个小时，因为大家都来"
            "问东西在哪里。每一张桌子只放一套工具，用完以后放回原来的位置。")
    entry = [{"id": 1, "date": "2026-03-01", "text":
              "今天又排了很长的队。王伟让所有人一次进来。" + text}]
    answer = written(names=["王伟"], stays=[], title="怎样开始", text=text,
                     used=[{"e": 1, "words": "叫到名字之前谁也不要坐下"}])
    total = len(pieces("怎样开始", text))
    got = f.prepare(entry, model(answer, checked(total, names=["王伟"])))
    assert got["text"] == text
    assert f.word_count(text) == 48
    assert f.word_count("Ten words, and 3 signs: 三个字.") == 6
    assert f.word_count("ก่อน" * 10) == 10
    # A sign is about a token: a window holds a quarter of the characters.
    days = [{"id": n, "date": "2026-03-01", "text": "写" * 30_000}
            for n in range(4)]
    assert [len(w) for w in f.windows(days)] == [1, 1, 1, 1]
    assert [len(w) for w in f.windows(
        [{**d, "text": "x" * 30_000} for d in days])] == [4]
    # What is left of it is too little.
    assert f.prepare(entry, model(
        {**answer, "text": "谁也不要坐下。"}, checked(2)))["dropped"]


def test_a_clean_text_goes_through():
    complete = model(written(), checked(6))
    got = f.prepare(ENTRIES, complete, "how it starts", "somebody")
    assert (got["title"], got["text"]) == ("How a Saturday starts", TEXT)
    assert [n for n, _ in complete.asked] == ["share_text", "share_check"]


@pytest.mark.parametrize("own,said", [
    (["illness"], "the writer's own illness."),
    (["money"], "the writer's own money trouble."),
    (["grief", "money"], "the writer's own grief and money trouble."),
    (["work"], "It is not about an illness, a grief, a love or money"),
    ([], "the exception does not hold")])
def test_the_check_is_told_what_of_the_writers_own_it_is_about(own, said):
    """Illness, grief, love and money trouble: not a quarrel, the law or
    work, in which other people stand."""
    complete = model(written(own=own), checked(6))
    got = f.prepare(ENTRIES, complete)
    assert got["own"] == [o for o in own if o != "work"]
    assert said in complete.asked[1][1]
    assert "work" not in f.WRITE_SCHEMA["properties"]["own"]["items"]["enum"]


def test_a_clean_sentence_offered_by_the_check_is_checked_and_ruled():
    """What the check offers instead names somebody again: it goes."""
    first = checked(6, checked=[fine(n) for n in (1, 2, 4, 5, 6)] + [
        {**fine(3), "why": "person", "shows": "who it was",
         "instead": "Thomas calls the names."}])
    complete = model(written(), first, checked(6))
    got = f.prepare(ENTRIES, complete)
    assert "Thomas calls the names." in complete.asked[-1][1]
    assert "Thomas" not in got["text"]
    assert "queue at the tables" in got["text"]


def test_a_name_the_models_overlooked_is_taken_out():
    text = TEXT + "\n\nThomas has the list."
    got = f.prepare(ENTRIES, model(written(text=text), checked(7),
                                   checked(6)))
    assert got["text"] == TEXT


def test_what_the_last_check_finds_is_taken_out_not_replaced():
    bad = checked(6, checked=[fine(n) for n in range(1, 6)] + [
        {**fine(6), "why": "anger", "shows": "that they were annoyed",
         "instead": "It took longer."}])
    got = f.prepare(ENTRIES, model(written(), bad, bad))
    assert "It took longer" not in got["text"]
    assert "takes an hour" not in got["text"]


def test_a_text_that_lost_too_much_is_not_shown():
    bad = checked(6, checked=[fine(1), fine(2)] + [
        {**fine(n), "why": "person", "shows": "who"} for n in (3, 4, 5, 6)])
    assert f.prepare(ENTRIES, model(written(), bad, checked(2))) == {
        "dropped": True}


def test_a_text_that_could_not_be_checked_is_not_returned():
    with pytest.raises(f.AnswerUnreadable):
        f.prepare(ENTRIES, model(written(), "no answer"))


def test_a_reason_for_nothing_wins_over_a_text():
    got = f.prepare(ENTRIES, model(written(nothing="It is about somebody.")))
    assert got == {"nothing": "It is about somebody."}


def test_a_text_from_nowhere_is_asked_for_again():
    complete = model(written(used=[{"e": 1, "words": "never written"}]))
    with pytest.raises(f.AnswerUnreadable):
        f.prepare(ENTRIES, complete)
    assert len(complete.asked) == 2


# ── Put away ────────────────────────────────────────────────────────────

def test_something_made_of_the_same_passages_is_the_same():
    texts = {e["id"]: e["text"] for e in ENTRIES}
    mine = [{"id": 11, "words": "one person writes the names on a board"}]
    other = [{"id": 12, "words": "We lay the tools out the evening before"}]
    close = [{"id": 11, "words": "From now on one person writes the names"}]
    assert not f.same_as_refused(mine, [other], texts)
    assert f.same_as_refused(mine, [other, close], texts)
    # The entry was changed since, or nothing can be compared.
    assert f.same_as_refused(mine, [[{"id": 11, "words": "is gone"}]], texts)
    assert f.same_as_refused([{"id": 9, "words": "x"}], [other], texts)
    assert not f.same_as_refused([{"id": 9, "words": "x"}], [], texts)


@pytest.mark.parametrize("change,ends", [
    ({}, 1), ({"close_to": "P1"}, 0), ({"clean": 2}, 0), ({"clean": None}, 0),
    ({"things": [0, 7]}, 0)])
def test_what_is_chosen(change, ends):
    pick = {"things": [1], "what": "w", "who": "h", "helps": 5, "rare": 4,
            "own": 5, "clean": 4, "close_to": "", **change}
    things = [{"what": "w", "who": "h", "entries": [11], "use": 5,
               "known_from": "done"}]
    assert len(f.choose(things, model({"picks": [pick]}))) == ends
    pick.pop("close_to")
    assert f.choose(things, model({"picks": [pick]})) == []


# ── Entries that are gone while a request is made ───────────────────────

class Entries:
    """A ``complete`` that refuses the entries of *gone*, once for each
    request, as the job does; *answer* gives the rest."""

    def __init__(self, gone, answer):
        self.gone, self.answer, self.sent = set(gone), answer, []

    def __call__(self, messages, schema, name, max_tokens, small, entries):
        if self.gone & set(entries):
            raise f.EntriesGone(self.gone & set(entries))
        self.sent.append((name, messages[1]["content"], entries))
        return json.dumps(self.answer)


def test_reading_goes_on_without_an_entry_that_is_gone():
    thing = {"what": "w", "who": "h", "entries": [1], "known_from": "done",
             "use": 5}
    complete = Entries([11], {"things": [thing]})
    things, done = f.read(ENTRIES, complete)
    assert done == 1 and things[0]["entries"] == [12]
    assert "Thomas" not in complete.sent[0][1]


def test_choosing_leaves_out_what_rests_on_an_entry_that_is_gone():
    def thing(what, *ids):
        return {"what": what, "who": "h", "entries": list(ids), "use": 5,
                "known_from": "done"}
    complete = Entries([11], {"picks": []})
    f.choose([thing("the board", 11, 12), thing("the tools", 12)], complete,
             [{"line": "The key", "entries": [11]}],
             [{"line": "The lamp", "entries": [12]}])
    name, sent, entries = complete.sent[0]
    assert "the tools" in sent and "The lamp" in sent
    assert "the board" not in sent and "The key" not in sent
    assert entries == [12]
    assert f.choose([thing("the board", 11)], complete) == []


def test_a_text_that_rests_on_an_entry_that_is_gone_is_not_written():
    complete = Entries([12], written(nothing="Nothing."))
    with pytest.raises(f.EntriesGone):
        f.prepare(ENTRIES, complete)
    assert complete.sent == []
    # What was put away and is gone only leaves its line out.
    f.prepare(ENTRIES[:1], complete, put_away=[
        {"line": "The tools", "entries": [12]},
        {"line": "The board", "entries": [11]}])
    assert "The board" in complete.sent[0][1]
    assert "The tools" not in complete.sent[0][1]


# ── The page ────────────────────────────────────────────────────────────

def beside(piece, used=(), stays=(), names=(), text=None):
    return f.segments(text or ENTRIES[0]["text"], piece, used, stays, names)


BOARD = {"words": "one person writes the names on a board, and nobody sits "
                  "down before their name is called"}
KEY = {"words": "The key hangs behind my door.", "why": "safety"}


def test_the_entry_beside_the_text_shows_what_stays():
    got = beside(TEXT, [BOARD], [KEY], ["Thomas"])
    assert "".join(s["text"] for s in got) == ENTRIES[0]["text"]
    kinds = {s["text"].strip(): (s["kind"], s["why"]) for s in got}
    assert kinds["Thomas"] == ("stays", "person")
    assert kinds["The key hangs behind my door."] == ("stays", "safety")
    # Of the passage it was made of only what stands in the text now.
    assert [s["text"] for s in got if s["kind"] == "used"] == [
        "the names on a board,",
        "nobody sits down before their name is called."]
    assert not any("in_text" in s for s in got)


def test_what_is_underlined_follows_the_text():
    shorter = TEXT.replace("Nobody sits down before their name is called. ",
                           "").replace("the names on a board", "the names")
    assert not [s for s in beside(shorter, [BOARD]) if s["kind"] == "used"]
    # Something the model never named, in the person's own change.
    got = beside(f"{shorter} The queue at the door was the trouble.", [BOARD])
    assert [s["text"] for s in got if s["kind"] == "used"] == [
        "The queue at the door was the trouble"]
    # Another number is not the same.
    assert not beside("It lasts for 14 days now.", text="It lasts for 9 days "
                      "now.")[0]["kind"] == "used"


def test_a_marked_place_that_stands_in_the_text_is_said():
    part = {"words": "From now on one person writes the names on a board, "
                     "and nobody sits down before their name is called.",
            "why": "work"}
    got, = [s for s in beside(TEXT, [BOARD], [part]) if s["kind"] == "stays"]
    assert got["in_text"] == "part"
    assert "".join(p["text"] for p in got["parts"]) == part["words"]
    assert [p["text"] for p in got["parts"] if p["in_text"]] == [
        "the names on a board,",
        "nobody sits down before their name is called."]
    # The person writes it in, whole, or a short one.
    got, = [s for s in beside(f"{TEXT} The key hangs behind my door!", (),
                              [KEY]) if s["kind"] == "stays"]
    assert got["in_text"] == "all"
    short = {"words": "at once", "why": "person"}
    got, = [s for s in beside("Not all at once.", (), [short])
            if s["kind"] == "stays"]
    assert got["in_text"] == "all"
    assert f.marked_in("Not all at once.", [short]) is True
    assert f.marked_in(TEXT, [KEY, short]) is False


def test_a_name_that_stands_in_the_text_is_underlined_in_its_mark():
    got = [s for s in beside("Thomas's tray.", (), (), ["Thomas"])
           if s["kind"] == "stays"]
    assert got == [{"text": "Thomas", "kind": "stays", "why": "person",
                    "parts": [{"text": "Thomas", "in_text": True}]}]


def test_same_words_in_a_text_without_spaces():
    text = "今天又排了很长的队。叫到名字之前谁也不要坐下。王伟很累。"
    got = beside("让一个人写名字。叫到名字之前谁也不要坐下，这样就不会排队。", text=text,
                 names=["王伟"])
    assert [(s["text"], s["kind"]) for s in got] == [
        ("今天又排了很长的队。", "left"), ("叫到名字之前谁也不要坐下。", "used"),
        ("王伟", "stays"), ("很累。", "left")]


def test_every_invented_case_can_be_asked(tmp_path):
    """scripts/share_cases.jsonl: whole, and each one gives a request."""
    from pathlib import Path
    from backend.scripts import share_cases
    path = Path(share_cases.__file__).with_suffix(".jsonl")
    cases = share_cases.load(path)
    assert len({c["id"] for c in cases}) == len(cases) == 60
    for case in cases:
        assert case["entries"] and case["must_not"]
        with pytest.raises(share_cases.Waiting):
            f.write(share_cases.entries_of(case),
                    share_cases.file_complete(case["id"], tmp_path),
                    case["ask"], case["who"])
