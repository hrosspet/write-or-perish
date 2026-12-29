"""Your year (YEAR_V1, A.232; docs/YOUR-YEAR.md): what is read, what code
keeps of a model's answer, what the page and the session show, and above
all what happens when an entry is deleted, set to None, set to Chat or
withheld a moment before. The model is a script; create_app() on sqlite."""
import json
import re
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from flask import g

from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db, User)
from backend.models import (
    APICostLog, Node, NodeContextArtifact, YearReview)
from backend.utils import year_entries as ye
from backend.utils import year_making as ym
from backend.utils import year_page as yp
from backend.utils import year_text as yt

WISH = "The café gets a second key, and somebody who uses it."
DAY = "Came late. It was already running."
LUMP = "They found something in the scan."
ENTRIES = [
    ("2026-01-03T21:00", WISH + " I repair the kitchen radio."),
    ("2026-02-08T20:00", "Three lamps today. The kitchen radio is still "
                         "on the shelf."),
    ("2026-04-19T20:00", "Had the kitchen radio on the table."),
    ("2026-05-20T20:00", LUMP),
    ("2026-06-02T20:00", "Rain. Six people, two toasters."),
    ("2026-10-10T21:00", DAY + " Somebody had found the extension cord."),
    ("2026-12-08T20:00", "Bought a part for the kitchen radio. Wrong "
                         "value."),
]


def q(entry, words):
    return {"entry": entry, "words": words}


RADIO = "I repair the kitchen radio."
ASKED = "What shall the café be?"
NOBODYS = "What do you want in 2027?"


def draft(question=f"{ASKED} {{4, 5}}", **pieces):
    """A writer's answer about ENTRIES (the None entry is not numbered:
    1 wish, 2 February, 3 April, 4 June, 5 October, 6 December). *pieces*:
    others in place of p1 to p8."""
    p = {**PIECES, **pieces}
    return f"""{p['p1']} {p['p2']}

## The café

{p['p3']} {p['p4']}

{p['p5']}

## The radio

{p['p6']} {p['p7']}

## At the end

{p['p8']}

Question: {question}"""


PIECES = {
    "p1": "The café and a radio took up your free time. {2, 4}",
    "p2": f"In January you wrote: [[1|{WISH}]] {{1}}",
    "p3": "Six people came in June. {4}",
    "p4": f"On 10 October you were at the river. [[5|{DAY}]] {{5}}",
    "p5": "It runs without you now. {4, 5}",
    "p6": f"You had a plan for it: [[1|{RADIO}]] {{1}}",
    "p7": "In April it lay on your table. {3}",
    "p8": "The new part has the wrong value. {6}"}


def verdict(join=(), question=None, **pieces):
    """A second reading that finds all of it right, but for *pieces*."""
    return {"pieces": {str(n): pieces.get(f"p{n}", "ok")
                       for n in range(1, 9)}, "join": list(join),
            "question": {"text": ASKED, "rests_on": [4, 5],
                         "quotes": False, "names": False, "tells": False,
                         **(question or {})}}


@pytest.fixture
def app(real_app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(real_app.config, "YEAR_V1", True)
    monkeypatch.setitem(real_app.config, "ANTHROPIC_API_KEY_CHAT", "k-chat")
    monkeypatch.setitem(real_app.config, "ANTHROPIC_API_KEY_TRAIN",
                        "k-train")
    with real_app.app_context():
        yield real_app


@pytest.fixture
def ines(app):
    user = User(username="ines", twitter_id="t-ines", approved=True,
                plan="alpha", timezone="Europe/Berlin",
                default_ai_usage="train", preferred_model="claude-opus-5.5",
                accepted_terms_at=datetime.utcnow())
    _db.session.add(user)
    _db.session.commit()
    for at, text in ENTRIES:
        entry(user, at, text, "none" if text == LUMP else "train")
    return user


def entry(user, at, text, ai_usage="train", **columns):
    at = datetime.fromisoformat(at)
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage=ai_usage, created_at=at,
                updated_at=at, **columns)
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def wrote(user, tokens=4_000):
    """Give the entries of *user* a year of *tokens* tokens, as Loore
    counts them."""
    nodes = Node.query.filter_by(user_id=user.id).all()
    for node in nodes:
        node.token_count = tokens // len(nodes) + 1
    _db.session.commit()


def node_with(words):
    return next(n for n in Node.query.all()
                if words in (n.get_content() or ""))


class Script:
    """Plays the model: *answers* in order, each a dict or a function of
    the request's text that may also change the database first."""

    def __init__(self, monkeypatch, *answers):
        self.answers, self.requests, self.keys = list(answers), [], []
        self.models = []
        monkeypatch.setattr(ym, "_call_model", self)

    def __call__(self, model_id, messages, api_keys, user_id, **_options):
        text = "\n".join(b["text"] for m in messages for b in m["content"])
        self.requests.append(text)
        self.keys.append(api_keys["anthropic"])
        self.models.append(model_id)
        answer = self.answers.pop(0)
        if callable(answer):
            answer = answer(text)
        return {"content": answer if isinstance(answer, str)
                else json.dumps(answer), "input_tokens": 10,
                "output_tokens": 5}


def make(app, user, year=2026):
    """One making through the task, as the start button queues it."""
    from backend.tasks import year as task
    row = YearReview(user_id=user.id, year=year, state="running")
    _db.session.add(row)
    _db.session.commit()
    row_id = row.id
    try:
        task._run(row)
    except ym.YearFailed as e:
        task._stop(row_id, e.code)
    return _db.session.get(YearReview, row_id, populate_existing=True)


def made(app, user, monkeypatch, first=None, second=None):
    Script(monkeypatch, first or draft(), second or verdict())
    row = make(app, user)
    assert row.state == "done", row.error
    return row


def everything(page):
    return json.dumps(page, ensure_ascii=False)


def text_of(page):
    """The page's text as a person reads it."""
    return "\n\n".join(yp.plain_text(s) for s in page["sections"]
                       if not s["own"] and not s["out"])


# The ids of the sections of ``draft``: the heading of one goes with any of
# its pieces.
CAFE, RADIO_S, END_S = "s2", "s3", "s4"


def section(page, heading):
    """The section with this heading, or this id."""
    return next((s for s in page["sections"]
                 if heading in (s["heading"], s["id"])), None)


# ── The year ────────────────────────────────────────────────────────────

def test_a_year_is_one_text_with_the_persons_own_words_in_it(
        app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    row = make(app, ines)
    page = yp.shown(ines, row)
    assert [(s["id"], s["kind"], s["heading"]) for s in page["sections"]] \
        == [("s1", "opening", None), ("s2", "topic", "The café"),
            ("s3", "topic", "The radio"), ("s4", "closing", "At the end")]
    assert page["sections"][1]["paragraphs"] == [
        [["Six people came in June."],
         ["On 10 October you were at the river. ",
          {"node_id": node_with(DAY).id, "words": DAY}]],
        [["It runs without you now."]]]
    assert yp.plain_text(page["sections"][0]) == (
        "The café and a radio took up your free time. In January you wrote: "
        f"“{WISH}”")
    # The marks are for Loore, not for the page.
    assert "{" not in text_of(page) and "[[" not in text_of(page)
    assert page["question"] == ASKED and not page["something_gone"]
    # One provider, its chat key, both requests on the person's model, and
    # their cost counted.
    assert model.models == ["claude-opus-5.5"] * 2
    assert {c.request_type for c in APICostLog.query.all()} == {
        "year_review"}


def test_the_second_request_begins_with_the_bytes_of_the_first(
        app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    a, b = (r[:r.index("</entries>")] for r in model.requests)
    assert a == b


def test_the_second_reader_sees_every_piece_with_its_number(
        app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    assert (f"## The café\n\n(3) {PIECES['p3']}\n(4) {PIECES['p4']}\n\n"
            f"(5) {PIECES['p5']}\n\n## The radio") in model.requests[1]
    assert "Wrong in" not in model.requests[1]
    assert f"Question: {ASKED}\n" in model.requests[1]


@pytest.mark.parametrize("bad, told", [
    ("You were late. [[5|It ran by itself.]] {5}",
     'the words "It ran by itself." do not stand like this'),
    ('You were late and wrote "It ran all by itself". {5}',
     'the words "It ran all by itself" do not stand like this'),
    ("You were late. {5, 40}", "there is no entry 40 among those"),
    ("You were late.", "it names no entry")])
def test_what_code_cannot_prove_is_told_and_goes_when_it_stays_wrong(
        app, ines, monkeypatch, bad, told):
    model = Script(monkeypatch, draft(p8=bad), verdict())
    page = yp.shown(ines, make(app, ines))
    assert f"Wrong in (8): {told}" in model.requests[1]
    assert section(page, "At the end") is None
    assert not page["something_gone"]
    # Put right by the second reader, it stays.
    page = yp.shown(ines, made(app, ines, monkeypatch, draft(p8=bad), verdict(
        p8=f"You were late. [[5|{DAY}]] {{5}}")))
    assert yp.plain_text(section(page, "At the end")) == (
        f"You were late. “{DAY}”")


def test_a_wrong_number_beside_the_right_words_is_put_right(
        app, ines, monkeypatch):
    page = yp.shown(ines, made(app, ines, monkeypatch, draft(
        p4=f"You were late. [[2|{DAY}]]")))
    assert section(page, "The café")["paragraphs"][0][1][1]["node_id"] == \
        node_with(DAY).id


def test_a_date_that_is_none_of_its_entries_is_told(app, ines, monkeypatch):
    """The second reader decides: "until August" can be right."""
    model = Script(monkeypatch, draft(
        p3="Six people came on 3 June, since May. {4}"), verdict())
    page = yp.shown(ines, make(app, ines))
    for date in ("3 June", "May"):
        assert (f"Look at the date in (3): {date} is the date of none"
                in model.requests[1])
    assert model.requests[1].count("Look at the date") == 2
    assert "on 3 June, since May" in text_of(page)


def test_the_second_reader_repairs_and_takes_out(app, ines, monkeypatch):
    long = "Six people came, " + "and one more, " * 20 + "in June. {4}"
    row = made(app, ines, monkeypatch, second=verdict(
        p1="The café took up your free time. {4}", p5="out", p3=long))
    said = text_of(yp.shown(ines, row))
    assert said.startswith("The café took up your free time.")
    assert "without you now" not in said
    # It repairs, it doesn't write: a much longer piece doesn't stay.
    assert "one more" not in said and "Six people" not in said


def test_what_the_second_reader_does_not_answer_for_does_not_stay(
        app, ines, monkeypatch):
    monkeypatch.setattr(yt, "MIN_ANSWERED", 0.5)
    some = verdict()
    del some["pieces"]["8"], some["question"]
    page = yp.shown(ines, made(app, ines, monkeypatch, second=some))
    assert section(page, "At the end") is None
    assert page["question"] == NOBODYS and not page["something_gone"]


def test_pieces_that_need_each_other_stay_or_go_together(
        app, ines, monkeypatch):
    """The second reader joined them."""
    row = made(app, ines, monkeypatch, second=verdict(join=[[3, 4]]))
    assert "Six people" in text_of(yp.shown(ines, row))
    close(DAY, "none")
    said = text_of(yp.shown(ines, row))
    assert "Six people" not in said and "10 October" not in said
    # And when one of them doesn't hold.
    row = made(app, ines, monkeypatch, draft(
        p4="Out. {2}"), verdict(join=[[3, 4]], p4="out"))
    assert "Six people" not in text_of(yp.shown(ines, row))


def test_an_entry_that_grew_is_cut_as_in_the_first_reading(
        app, ines, monkeypatch):
    monkeypatch.setattr(ye, "MAX_ENTRY_TOKENS", 200)
    entries = ye.collect(ines, 2026)
    node_with(DAY).set_content(DAY + " word" * 2000)
    _db.session.commit()
    now = ye.as_they_are_now(ines, entries)
    grown = next(e for e in now if DAY in e.text)
    assert grown.tokens <= 215 and grown.text.endswith(ye.CUT)
    assert {e.tokens for e in ye.collect(ines, 2026) if DAY in e.text} == {
        grown.tokens}


# ── What is read ────────────────────────────────────────────────────────

def test_an_entry_at_none_is_in_no_request(app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    assert len(model.requests) == 2
    assert not any(LUMP in r for r in model.requests)


def test_quoted_words_are_not_the_persons(app, ines):
    entry(ines, "2026-07-01T10:00",
          "> somebody else's sentence\nI agree.\n{quote:12}")
    text = ye.render_entries(ye.collect(ines, 2026))
    assert "somebody else" not in text and "{quote" not in text
    assert "I agree." in text


@pytest.mark.parametrize("quoted", [
    "--- Quoted from @tom (node #12, 3 May) ---\nThe hall is mine.\n"
    "--- End quote ---",
    '--- Saved reference "Halls" from T. (2026-05-03) · rated a good quote '
    "---\nThe hall is mine.\n--- End reference ---",
    '<quoted_node id="12" author="tom" created_at="x">\nThe hall is mine.\n'
    "</quoted_node>",
    # One inside another; the outer one goes on after it.
    "--- Quoted from @tom (node #12) ---\nBefore.\n--- Quoted from @eva "
    "(node #9) ---\nInner.\n--- End quote ---\nThe hall is mine.\n"
    "--- End quote ---",
    # Without its end: whose words follow can't be known.
    "I agree.\n--- Quoted from @tom (node #12) ---\nThe hall is mine."])
def test_quotes_an_export_wrote_out_are_not_the_persons(quoted):
    text = ye.readable(f"I agree.\n\n{quoted}")
    assert "I agree." in text and text.endswith("[quoted]")
    assert "hall" not in text and "tom" not in text


def test_the_persons_own_lines_with_dashes_stay():
    mine = ("--- Sunday ---\nI saw it.\n--- End quote ---\n"
            "Read [See node #12 in export] again.")
    assert ye.readable(mine) == mine.replace(
        "[See node #12 in export]", "[quoted]")


def test_what_a_session_starts_with_is_not_read(app, ines):
    """The prompt at the top of a session is stored as an entry of the
    person's: one is known by its key, one by the prompt it was made of."""
    before = {e.node_id for e in ye.collect(ines, 2026)}
    entry(ines, "2026-05-01T10:00", "Ask me about my day, one question at a "
          "time.", prompt_key="reflect")
    own = entry(ines, "2026-05-02T10:00", "My own prompt, as it was then.")
    _db.session.add(NodeContextArtifact(
        node_id=own.id, artifact_type="prompt", artifact_id=1))
    _db.session.commit()
    assert {e.node_id for e in ye.collect(ines, 2026)} == before


def test_a_request_says_what_time_it_speaks_of(app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    entries = ye.collect(ines, 2026)
    first, last = entries[0].when, entries[-1].when
    period = (f"from {first.day} {first:%B} to {last.day} {last:%B %Y}")
    assert f"The entries run {period}." in model.requests[0]
    assert all(f"own entries {period}, oldest" in r for r in model.requests)
    assert f"about {last:%B}, the last month" in model.requests[0]
    assert not any("time zone is not known" in r for r in model.requests)
    # Nobody told it: a day could be wrong, so none is named.
    ines.timezone = "UTC"
    _db.session.commit()
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    assert all("time zone is not known" in r for r in model.requests)


def test_tweets_the_person_said_no_to_are_not_read(
        app, ines, monkeypatch):
    """Finding 2: neither read for a new year nor shown from an old one."""
    tweet = entry(ines, "2026-03-01T10:00", "My tweet about the café.",
                  origin="twitter", provenance="prefill_ca")
    assert tweet.id in {e.node_id for e in ye.collect(ines, 2026)}
    row = made(app, ines, monkeypatch, draft(
        p7="In March: [[3|My tweet about the café.]] {3}"))
    assert "My tweet" in everything(yp.shown(ines, row))
    ines.prefill_consent = "no"
    _db.session.commit()
    assert tweet.id not in {e.node_id for e in ye.collect(ines, 2026)}
    page = yp.shown(ines, row)
    assert "My tweet" not in everything(page) and page["something_gone"]


# ── A moment before each request (finding 3 and 5) ──────────────────────

def close(words, how):
    node = node_with(words)
    if how == "deleted":
        node.deleted_at = datetime.utcnow()
    elif how == "none":
        node.ai_usage = "none"
    else:
        node.set_content("I wrote something else here.")
    _db.session.commit()


@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
def test_an_entry_closed_while_the_writer_wrote_is_not_sent_again(
        app, ines, monkeypatch, how):
    def writes(_text):
        close(DAY, how)
        return draft()
    model = Script(monkeypatch, writes, verdict())
    row = make(app, ines)
    assert DAY in model.requests[0]
    assert DAY not in model.requests[1]
    assert "already running" not in model.requests[1]
    assert "at the river" not in model.requests[1]
    page = yp.shown(ines, row)
    assert DAY not in (row.get_content() or "")
    assert "at the river" not in row.get_content()
    assert page["question"] == NOBODYS and page["something_gone"]
    # The heading above it could say it too.
    assert "## The café" not in model.requests[1]
    assert "## [...]" in model.requests[1]
    assert '"The café"' not in row.get_content()


def test_an_entry_edited_while_it_was_read_does_not_count_as_unchanged(
        app, ines, monkeypatch):
    """What was told from its earlier text is neither sent again nor
    stored: the fingerprint kept with a piece is the one of the text that
    was read, not the one of the moment of storing."""
    def edit():
        node_with(DAY).set_content(DAY + " I took the rest out.")
        _db.session.commit()

    def writes(_text):
        edit()
        return draft()
    model = Script(monkeypatch, writes, verdict())
    row = make(app, ines)
    told = "without you now"
    assert told not in model.requests[1] and told not in row.get_content()

    def reads(_text):
        node_with(DAY).set_content(DAY + " And once more.")
        _db.session.commit()
        return verdict()
    model = Script(monkeypatch, draft(), reads)
    row = make(app, ines)
    assert told in model.requests[1] and told not in row.get_content()
    # Its quote still stands in it, word for word.
    assert DAY in everything(yp.shown(ines, row))
    # Nothing changed since: what is stored is what the entries say.
    row = made(app, ines, monkeypatch)
    assert told in everything(yp.shown(ines, row))


def test_an_entry_closed_before_a_repeated_request_is_not_in_it(
        app, ines, monkeypatch):
    def no_json(_text):
        close(DAY, "none")
        return "I cannot say."
    model = Script(monkeypatch, no_json, draft(), verdict())
    make(app, ines)
    assert DAY in model.requests[0] and DAY not in model.requests[1]


def test_an_entry_closed_while_the_second_reader_read_is_not_saved(
        app, ines, monkeypatch):
    def reads(_text):
        close(DAY, "none")
        return verdict()
    Script(monkeypatch, draft(), reads)
    row = make(app, ines)
    assert row.state == "done" and DAY not in row.get_content()
    assert "at the river" not in row.get_content()


def test_a_correction_is_told_only_while_its_entries_may_be_read(
        app, ines, monkeypatch):
    """Finding 5: looked at when the request is put together, not when
    the run begins."""
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "s2", own="Wenzel had let them in.")
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    # The writer and the second reader are told.
    assert all("Wenzel had let them in." in r for r in model.requests)

    def no_text(_text):
        close(DAY, "none")
        return "no"
    model = Script(monkeypatch, no_text, draft(), verdict())
    row = make(app, ines)
    assert "Wenzel had let them in." in model.requests[0]
    assert "Wenzel had let them in." not in "".join(model.requests[1:])
    # Theirs all the same: it stays on the page.
    page = yp.shown(ines, row)
    assert section(page, CAFE)["own"] == "Wenzel had let them in."
    assert DAY not in everything(page)


def _entry(number, text):
    return ye.Entry(number=number, node_id=number, text=text, tokens=10,
                    when=datetime(2026, 1, 1))


def test_touching_and_spread():
    entries = [_entry(1, "The hall."), _entry(2, "In the halls, late."),
               _entry(3, "Shallow water."), _entry(4, "Kavárna běžela."),
               _entry(5, "V kavárně nikdo.")]

    def found(about):
        return sorted(e.number for e in ym.touching(entries, about))
    assert found({1: ["hall"]}) == [2]
    assert found({3: ["kavárna"]}) == [4, 5]
    assert found({1: [], 4: ["halls"]}) == [2]
    assert found({1: []}) == []
    # By turns, the rare word first: ten names on every page do not take
    # the place of the one hall.
    year = [_entry(1, "A wish.")] + [
        _entry(n, "In the hall." if n == 40 else "Marit rang.")
        for n in range(2, 80)]
    assert [e.number for e in ym.touching(
        year, {1: ["Marit", "hall"]})][0] == 40
    first = [e.number for e in ym.evenly(year)][:7]
    assert min(first) < 15 and max(first) > 65 and len(
        ym.evenly(year)) == len(year)


def test_of_a_match_only_the_sentences_around_it_are_carried():
    text = ("One. Two. Three. Four.\nInto the hall at 3.38 in waders. Six. "
            "Seven. Eight. Nine.")
    entry = ye.cut_around(_entry(5, text), re.compile("hall"))
    shown = entry.render().split("\n", 1)[1]
    assert "One." not in shown and "Nine." not in shown
    assert "Four.\nInto the hall at 3.38 in waders. Six." in shown
    assert shown.startswith("[...] ") and shown.endswith("[...]")
    # The entry was edited: what is shown is found in the new text.
    assert "hall" not in replace(entry, text="Nothing here.").render()


# ── The key and the licence (finding 1) ─────────────────────────────────

def test_every_request_of_the_making_goes_out_on_the_chat_key(
        app, ines, monkeypatch):
    """Also when every entry and the account are at Train."""
    model = Script(monkeypatch, draft(), verdict())
    make(app, ines)
    assert model.keys == ["k-chat", "k-chat"]


def test_the_year_and_its_session_are_never_at_train(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    assert ines.default_ai_usage == "train" and row.ai_usage == "chat"
    first = yp.make_session(row, ines, "text")
    assert first.ai_usage == "chat" and first.parent.ai_usage == "chat"


# ── The question (finding 4) ────────────────────────────────────────────

@pytest.mark.parametrize("numbers", ["", " {99}", " {5, 99}", " {five}"])
def test_a_question_that_rests_on_nothing_known_is_not_kept(
        app, ines, monkeypatch, numbers):
    row = made(app, ines, monkeypatch, draft(question=ASKED + numbers))
    assert yp.content_of(row)["question"] is None
    assert yp.shown(ines, row)["question"] == NOBODYS


@pytest.mark.parametrize("rests_on", [[], [99], None])
def test_a_stored_question_without_its_entries_is_not_shown(
        app, ines, monkeypatch, rests_on):
    row = made(app, ines, monkeypatch)
    data = yp.content_of(row)
    data["question"]["rests_on"] = rests_on
    yp._store(row, data)
    _db.session.commit()
    assert yp.shown(ines, row)["question"] == NOBODYS
    assert yt.only_from(
        {"sections": [], "question": {"text": "x", "rests_on": rests_on}},
        {e.number: e for e in ye.collect(ines, 2026)})["question"] is None


def test_the_second_reader_adds_what_the_question_rests_on(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch, second=verdict(
        question={"rests_on": [1, 5]}))
    close(WISH, "none")
    assert yp.shown(ines, row)["question"] == NOBODYS


@pytest.mark.parametrize("says", [
    {"quotes": True}, {"names": True}, {"tells": True}, {"names": None},
    {"tells": "no"}])
def test_a_question_with_a_quote_a_name_or_an_event_is_dropped(
        app, ines, monkeypatch, says):
    row = made(app, ines, monkeypatch, second=verdict(question=says))
    assert yp.content_of(row)["question"] is None


@pytest.mark.parametrize("text, fits", [
    ("What shall the café be in 2027?", True),
    ("What shall your sister's part in it be?", True),
    ("What shall the café be after 10 October?", False),
    ("You recorded 803 of them. What for?", False),
    ('You "came late". What is next?', False),
    ("You wrote ‘came late’. What is next?", False),
    ("Your sister's 'what for' stays open. What do you say?", False),
    ("The hall: somebody had found the extension cord. What now?", False)])
def test_code_looks_at_the_question_too(app, ines, text, fits):
    entries = ye.collect(ines, 2026)
    ids = [e.node_id for e in entries]
    assert yt.fit_to_stay({"text": text, "rests_on": ids[:2]}, 2026,
                          entries) is fits
    assert not yt.fit_to_stay({"text": text, "rests_on": ids[:1]}, 2026,
                              entries)


# ── The session opens with the question ─────────────────────────────────

def test_the_session_opens_with_the_question_word_for_word(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    first = yp.make_session(row, ines, "text")
    assert first.get_content() == ASKED
    assert yp.shown(ines, row)["question"] == ASKED
    # From here on it is a message like any other: the page's question
    # goes with its entry, the message stays.
    close(DAY, "deleted")
    assert yp.shown(ines, row)["question"] == NOBODYS
    assert _db.session.get(Node, first.id, populate_existing=True
                           ).get_content() == ASKED


@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
def test_the_press_looks_once_more(app, ines, client, monkeypatch, how):
    row = made(app, ines, monkeypatch)
    close(DAY, how)
    assert client.post(f"/api/year/reviews/{row.id}/session",
                       json={"mode": "text"}).status_code == 200
    opening = Node.query.filter_by(
        parent_id=fresh(row).session_node_id).one()
    assert opening.get_content() == NOBODYS


def preferences(user, text, ai_usage="chat"):
    from backend.models import UserArtifact
    row = UserArtifact(user_id=user.id, kind="ai_preferences", title="x",
                       generated_by="user", ai_usage=ai_usage)
    row.set_content(text)
    _db.session.add(row)
    _db.session.commit()


def test_whoever_asked_for_no_questions_gets_none(
        app, ines, client, monkeypatch):
    preferences(ines, "Never end with a question.")
    model = Script(monkeypatch, draft(question="none"), verdict())
    row = make(app, ines)
    assert "Never end with a question." in model.requests[0]
    assert yp.shown(ines, row)["question"] is None
    assert "### The question" not in download(client)[1]
    # The session begins with a sentence that asks nothing.
    first = yp.make_session(row, ines, "text")
    assert first.get_content() == (
        "This is about what you want in 2027. Begin wherever you like.")
    assert "not to end with questions" in yp.session_note(
        ines, first.parent).text


def test_whoever_asked_for_no_questions_in_an_entry_gets_none(
        app, ines, monkeypatch):
    entry(ines, "2026-08-11T21:58", "Can you leave out the question?")
    number = next(e.number for e in ye.collect(ines, 2026)
                  if "leave out" in e.text)
    row = made(app, ines, monkeypatch, draft(
        question=f"none {{{number}}}"))
    assert yp.shown(ines, row)["question"] is None


def test_only_their_word_leaves_the_question_out(app, ines, monkeypatch):
    """Not the writer's own idea, an entry nobody sees, nor preferences AI
    may not read."""
    for none in ("None.", "none {999}"):
        row = made(app, ines, monkeypatch, draft(question=none))
        assert yp.shown(ines, row)["question"] == NOBODYS
    preferences(ines, "Never end with a question.", "none")
    model = Script(monkeypatch, draft(question="none"), verdict())
    row = make(app, ines)
    assert "Never end" not in model.requests[0]
    assert yp.shown(ines, row)["question"] == NOBODYS


# ── The page, looked at again ───────────────────────────────────────────

@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
def test_whatever_was_written_from_an_entry_goes_with_it(
        app, ines, monkeypatch, how):
    """The whole piece, quoted or not, and never half a sentence; a mark
    stands in its place."""
    row = made(app, ines, monkeypatch)
    close(DAY, how)
    page = yp.shown(ines, row)
    assert page["something_gone"] and page["question"] == NOBODYS
    assert DAY not in everything(page)
    assert "at the river" not in everything(page)
    # Of the paragraph about June and October nothing is left either.
    assert section(page, CAFE)["paragraphs"] == [
        [["Six people came in June."], None]]
    assert yp.plain_text(section(page, CAFE)) == (
        "Six people came in June. [...]")
    # The heading can say the same; the others stay.
    assert [s["heading"] for s in page["sections"]] == [
        None, None, "The radio", "At the end"]
    # Not quoted, only told: April. Its section has the plan left.
    close("on the table", how)
    page = yp.shown(ines, row)
    assert "on your table" not in everything(page)
    assert section(page, RADIO_S)["paragraphs"][0][1] is None


def test_with_all_its_pieces_the_heading_goes(app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    close("Wrong value.", "none")
    page = yp.shown(ines, row)
    assert "At the end" not in everything(page) and page["something_gone"]


def test_a_changed_entry_keeps_its_quote_while_the_words_stand(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    node_with(DAY).set_content("A typo put right. " + DAY)
    _db.session.commit()
    page = yp.shown(ines, row)
    assert DAY in everything(page)
    # What was told from it without a quote goes: nobody looked again.
    assert "without you now" not in everything(page)


def test_a_whole_paragraph_that_is_gone_leaves_a_mark(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch, draft(p4="It rained. {4}"))
    left = "Six people came in June. It rained.\n\n[...]"
    close(DAY, "none")
    assert yp.plain_text(section(yp.shown(ines, row), CAFE)) == left
    # Also when the entry is purged later.
    purge(DAY)
    assert yp.forget_deleted() == (1, 0)
    assert yp.plain_text(section(yp.shown(ines, fresh(row)), CAFE)) == left
    assert '"The café"' not in fresh(row).get_content()


def test_an_entry_opened_again_brings_its_pieces_back(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    before = yp.shown(ines, row)
    node = node_with(DAY)
    node.ai_usage = "none"
    _db.session.commit()
    assert DAY not in everything(yp.shown(ines, row))
    node.ai_usage = "chat"
    _db.session.commit()
    assert yp.shown(ines, row) == before


def test_a_quote_opens_its_entry(app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    node = node_with(DAY)
    path = f"/api/year/reviews/{row.id}/entries/"
    assert client.get(f"{path}{node.id}").get_json() == {
        "node_id": node.id, "at": "2026-10-10T23:00",   # in Berlin
        "text": DAY + " Somebody had found the extension cord."}
    # Only what the text was written from, and only while it may be read.
    assert client.get(f"{path}{node_with(LUMP).id}").status_code == 404
    close(DAY, "none")
    assert client.get(f"{path}{node.id}").status_code == 404


def purge(words):
    node = node_with(words)
    node.deleted_at = datetime(2026, 11, 1)
    node.content = None
    _db.session.commit()


def fresh(row):
    return _db.session.get(YearReview, row.id, populate_existing=True)


def test_quotes_of_a_purged_entry_leave_the_stored_year(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    node_with(DAY).deleted_at = datetime(2026, 11, 1)
    _db.session.commit()
    assert yp.forget_deleted() == (0, 0)
    assert DAY in row.get_content()      # still in its days of grace
    node_with(DAY).content = None
    _db.session.commit()
    assert yp.forget_deleted() == (1, 0)
    row = fresh(row)
    assert DAY not in row.get_content()
    assert "at the river" not in row.get_content()
    assert "without you now" not in row.get_content()
    assert yp.content_of(row)["question"] is None
    assert WISH in row.get_content() and '"The radio"' in row.get_content()
    # The mark in its place stays.
    assert yp.plain_text(section(yp.shown(ines, row), CAFE)) == (
        "Six people came in June. [...]")
    assert '"The café"' not in row.get_content()
    # Done: the next day opens no year.
    monkeypatch.setattr(yp, "content_of", None)
    assert yp.forget_deleted() == (0, 0)


def test_a_day_that_failed_is_made_up_for_and_holds_up_nobody(
        app, ines, monkeypatch):
    """The work is found in what is stored: a year that could not be
    opened today is done tomorrow, and the others today."""
    first = made(app, ines, monkeypatch)
    second = made(app, ines, monkeypatch)
    purge(DAY)
    whole = yp.content_of

    def broken(row):
        if row.id == first.id:
            raise ValueError("cannot be opened")
        return whole(row)
    monkeypatch.setattr(yp, "content_of", broken)
    assert yp.forget_deleted() == (1, 1)
    assert DAY in fresh(first).get_content()
    assert DAY not in fresh(second).get_content()
    monkeypatch.setattr(yp, "content_of", whole)
    assert yp.forget_deleted() == (1, 0)
    assert DAY not in fresh(first).get_content()


def test_the_daily_cleanup_takes_them_out(app, ines, monkeypatch):
    """Through the cleanup's own run: it purges the deleted entry, then
    takes its quotes out."""
    from backend.tasks import node_cleanup
    row = made(app, ines, monkeypatch)
    node_with(DAY).deleted_at = datetime(2026, 1, 2)
    _db.session.commit()
    monkeypatch.setattr(node_cleanup, "_sweep_orphaned_audio",
                        lambda now: {"folders": 0, "files": 0,
                                     "failed": 0, "crashed": False})
    assert node_cleanup.finalize_deleted_nodes()["purged"] == 1
    assert DAY not in fresh(row).get_content()


# ── Corrections ─────────────────────────────────────────────────────────

def test_the_persons_version_stays_when_the_year_is_made_again(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "s2", own="Wenzel had let them in.")
    yp.correct(ines, row.id, "s3", out=True)
    # The new version has other headings, about the same entries.
    again = draft().replace("The café\n", "Saturdays\n").replace(
        "The radio\n", "The shelf\n")
    page = yp.shown(ines, made(app, ines, monkeypatch, again))
    assert [(s["id"], s["heading"], s["own"], s["out"])
            for s in page["sections"]] == [
        ("s1", None, None, False),
        ("s2", "The café", "Wenzel had let them in.", False),
        ("s3", "The radio", None, True),
        ("s4", "At the end", None, False)]


def test_a_section_without_its_like_keeps_its_place(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "s2", own="Wenzel had let them in.")
    yp.correct(ines, row.id, "s1", own="A year at the river.")
    other = """## The radio

It lay on your table in April. {3}

## At the end

The new part has the wrong value. {6}

Question: none"""
    page = yp.shown(ines, made(app, ines, monkeypatch, other, {
        "pieces": {"1": "ok", "2": "ok"}}))
    assert [(s["heading"], s["own"]) for s in page["sections"]] == [
        (None, "A year at the river."),
        ("The café", "Wenzel had let them in."),
        ("The radio", None), ("At the end", None)]


def test_a_correction_made_while_it_was_written_again_wins(
        app, ines, monkeypatch):
    first = made(app, ines, monkeypatch)

    def reads(_text):
        yp.correct(ines, first.id, "s2", out=True)
        return verdict()
    Script(monkeypatch, draft(), reads)
    page = yp.shown(ines, make(app, ines))
    assert section(page, "The café")["out"] is True


# ── When it stops ───────────────────────────────────────────────────────

def test_a_refusal_ends_the_run_and_no_other_model_is_asked(
        app, ines, monkeypatch):
    asked = []

    def refuses(model_id, *_a):
        asked.append(model_id)
        return {"content": "", "refused": True, "stop_reason": "refusal",
                "input_tokens": 1, "output_tokens": 0}
    monkeypatch.setattr(ym, "_call_model", refuses)
    import backend.llm_providers as providers
    monkeypatch.setattr(providers, "is_refused", lambda r: bool(
        r.get("refused")), raising=False)
    row = make(app, ines)
    assert (row.state, row.error, row.content) == ("failed", "declined",
                                                   None)
    assert set(asked) == {"claude-opus-5.5"}


def test_ai_turned_off_while_it_runs_stops_it(app, ines, monkeypatch):
    def writes(_text):
        ines.default_ai_usage = "none"
        _db.session.commit()
        return draft()
    model = Script(monkeypatch, writes, verdict())
    row = make(app, ines)
    assert (row.state, row.error) == ("failed", "ai_off")
    assert len(model.requests) == 1


def other_provider(ines, _row):
    ines.preferred_model = "gpt-6-sol"


def ai_off(ines, _row):
    ines.default_ai_usage = "none"


def year_deleted(_ines, row):
    _db.session.delete(row)


def marked_stopped(_ines, row):
    row.state = "failed"


def content_deletion(ines, _row):
    from backend.utils import hidden_rows
    hidden_rows.account_on_hold = lambda user_id: True


def account_gone(_ines, _row):
    from backend.utils import hidden_rows   # noqa: F401
    Node.query.delete()
    YearReview.query.delete()
    User.query.filter_by(username="ines").delete()


@pytest.mark.parametrize("when", ["writing", "checking"])
@pytest.mark.parametrize("change", [
    year_deleted, marked_stopped, ai_off, other_provider, content_deletion,
    account_gone])
def test_a_run_whose_ground_is_gone_sends_and_saves_nothing_more(
        app, ines, monkeypatch, change, when):
    """Finding 2 of the second round: looked at before every request, and
    once more before saving."""
    from backend.utils import hidden_rows
    monkeypatch.setattr(hidden_rows, "account_on_hold",
                        hidden_rows.account_on_hold)

    def during(answer):
        def play(_text):
            change(ines, YearReview.query.one())
            _db.session.commit()
            return answer
        return play
    first = during(draft()) if when == "writing" else draft()
    second = during(verdict()) if when == "checking" else verdict()
    model = Script(monkeypatch, first, second)
    row = make(app, ines)
    assert len(model.requests) == (1 if when == "writing" else 2)
    assert row is None or (row.state == "failed" and row.content is None)
    assert YearReview.query.filter_by(state="done").count() == 0


# ── Routes, What's new, the session ───────────────────────────────────────────

@pytest.fixture
def client(app, ines, monkeypatch):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"], sess["_fresh"] = str(ines.id), True

    class Asks:
        def __getattr__(self, verb):
            def ask(path, **kwargs):
                g.pop("_login_user", None)
                return getattr(c, verb)(path, **kwargs)
            return ask
    return Asks()


@pytest.fixture
def queue(monkeypatch):
    import types
    from backend.tasks import year as task
    queued = []
    monkeypatch.setattr(task, "make_year", types.SimpleNamespace(
        delay=lambda row_id: queued.append(row_id)
        or types.SimpleNamespace(id="t1")))
    return queued


def test_off_means_404(app, ines, client, monkeypatch):
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    for verb, path in (("get", "/api/year"), ("get", "/api/year/2026"),
                       ("post", "/api/year/2026/start"),
                       ("delete", "/api/year/2026")):
        assert getattr(client, verb)(path, json={}).status_code == 404


def test_nothing_starts_before_the_press(app, ines, client, queue):
    page = client.get("/api/year/2026").get_json()
    assert page["kind"] == "year" and page["review"] is None
    assert queue == [] and YearReview.query.count() == 0
    assert client.post("/api/year/2026/start").status_code == 202
    client.post("/api/year/2026/start")
    assert len(queue) == 1 and YearReview.query.count() == 1


def test_another_accounts_year_is_not_found(
        app, ines, client, monkeypatch):
    other = User(username="other", twitter_id="t-o", approved=True,
                 plan="alpha")
    _db.session.add(other)
    _db.session.commit()
    row = YearReview(user_id=other.id, year=2026, state="done")
    yp._store(row, {"sections": [], "question": None})
    _db.session.add(row)
    _db.session.commit()
    assert client.get(f"/api/year/2026?version={row.id}"
                      ).status_code == 404
    assert client.put(f"/api/year/reviews/{row.id}/sections/s1",
                      json={"out": True}).status_code == 404
    assert client.get(f"/api/year/reviews/{row.id}/entries/"
                      f"{node_with(DAY).id}").status_code == 404
    assert client.post(f"/api/year/reviews/{row.id}/session",
                       json={"mode": "text"}).status_code == 404
    assert client.get("/api/year/2026").get_json()["review"] is None


def test_the_session_opens_once_with_the_question(
        app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    first = client.post(f"/api/year/reviews/{row.id}/session",
                        json={"mode": "text"}).get_json()
    again = client.post(f"/api/year/reviews/{row.id}/session",
                        json={"mode": "text"}).get_json()
    assert first["open"]["text"] == again["open"]["text"]
    root = _db.session.get(Node, row.session_node_id)
    assert root.started_from == "year"
    opening = Node.query.filter_by(parent_id=root.id).one()
    assert opening.get_content() == ASKED


def test_the_note_of_a_turn_follows_the_page(app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "s3", out=True)
    root = yp.make_session(row, ines, "text").parent
    note = yp.session_note(ines, root)
    assert f"“{DAY}” (10 October)" in note.text
    assert "wrong value" in note.text and "## At the end" in note.text
    assert "on your table" not in note.text
    assert "They took something out of it." in note.text
    assert node_with(DAY).id in note.node_ids and note.row.id == row.id
    # Told only, not quoted: the licence hears of it too.
    assert node_with("Wrong value.").id in note.node_ids
    close(DAY, "none")
    note = yp.session_note(ines, root)
    assert DAY not in note.text and "at the river" not in note.text
    assert node_with(DAY).id not in note.node_ids


def test_somebody_elses_thread_gets_no_note(app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    root = yp.make_session(row, ines, "text").parent
    other = User(username="other", twitter_id="t-o", approved=True)
    _db.session.add(other)
    _db.session.commit()
    assert yp.session_note(other, root) is None


WEB = {"User-Agent": "Mozilla/5.0 (Macintosh)"}
IPHONE = {"User-Agent": "Loore/14 CFNetwork/1568 Darwin/24.0"}
ANDROID = {"User-Agent": "Loore/3 (Android)", "X-Loore-Client": "android"}


def whats_new(client, headers=WEB):
    return [s["id"] for s in client.get(
        "/api/updates", headers=headers).get_json()["changelog"]]


def test_whats_new_shows_the_year_once_it_is_ready(
        app, ines, client, monkeypatch):
    """The section that lies in the file from the start: for nobody without
    a finished look back on that year, for nobody while the setting is
    off, and until it is read."""
    assert "year-2026" not in whats_new(client)
    run_of(ines, state="running")
    run_of(ines, state="failed")
    run_of(ines, year=2025, state="done")
    assert "year-2026" not in whats_new(client)
    made(app, ines, monkeypatch)
    # Too little to speak of (year_ahead.FROM_TOKENS); the page has it.
    assert "year-2026" not in whats_new(client)
    assert client.get("/api/year/2026").get_json()["review"]
    wrote(ines)
    # Somebody who signed up after it was written is shown it too.
    assert "year-2026" in whats_new(client)
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    assert "year-2026" not in whats_new(client)
    monkeypatch.setitem(app.config, "YEAR_V1", True)
    client.post("/api/updates/changelog/year-2026/read")
    assert "year-2026" not in whats_new(client)


@pytest.mark.parametrize("headers", [IPHONE, ANDROID])
def test_the_phone_apps_are_not_led_to_a_page_they_dont_have(
        app, ines, client, monkeypatch, headers):
    made(app, ines, monkeypatch)
    wrote(ines)
    assert "year-2026" not in whats_new(client, headers)
    assert "year-2026" in whats_new(client)


def test_the_year_stands_among_the_artifacts(
        app, ines, client, monkeypatch):
    monkeypatch.setattr(ye, "current_year", lambda _user, now=None: 2026)

    def years():
        return client.get("/api/artifacts/").get_json().get("years")
    assert years() == [2026]        # there is something to look back at
    run_of(ines, year=2025, state="done")
    run_of(ines, year=2024, state="failed")
    assert years() == [2026, 2025]
    # A year that was made stays, also when its entries are gone.
    run_of(ines, state="done")
    Node.query.delete()
    _db.session.commit()
    assert years() == [2026, 2025]
    YearReview.query.delete()
    _db.session.commit()
    assert years() == []
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    assert years() is None


def test_the_page_names_the_model_that_wrote_the_year(
        app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    model = "Opus 5.5"
    assert client.get("/api/year/2026").get_json()["review"]["model"] == model
    ines.preferred_model = "claude-opus-5"
    _db.session.commit()
    assert client.get("/api/year/2026").get_json()["review"]["model"] == model
    row.model_id = "a-model-of-before"
    _db.session.commit()
    assert client.get("/api/year/2026").get_json()["review"][
        "model"] == "a-model-of-before"


def test_somebody_who_came_in_november_has_no_year(app):
    user = User(username="new", twitter_id="t-n", approved=True,
                plan="alpha", default_ai_usage="chat")
    _db.session.add(user)
    _db.session.commit()
    assert ye.span(user, 2026)["kind"] == "nothing"
    for day in range(1, 7):
        entry(user, f"2026-11-{day:02d}T10:00", "A day in November.",
              "chat")
    assert ye.span(user, 2026)["kind"] == "part"


def assert_deleted(user):
    """Nothing is left of the year but that it was deleted, so that Loore
    makes no other one by itself (utils/year_ahead)."""
    row = YearReview.query.filter_by(user_id=user.id).one()
    assert (row.year, row.state) == (2026, "deleted")
    assert (row.content, row.quoted_nodes, row.model_id) == (None,) * 3


def test_the_year_can_be_deleted_and_the_entries_stay(
        app, ines, client, monkeypatch):
    made(app, ines, monkeypatch)
    before = Node.query.count()
    page = client.delete("/api/year/2026").get_json()
    assert page["review"] is None and page["run"] is None
    assert_deleted(ines)
    assert Node.query.count() == before


def test_another_look_is_offered_for_what_is_new_only(
        app, ines, client, monkeypatch):
    """Entries that were not there, or closed to AI, when it was made."""
    row = made(app, ines, monkeypatch)
    row.started_at = datetime(2027, 1, 3)
    _db.session.commit()

    def added():
        return client.get("/api/year/2026").get_json()["added"]
    assert added() == 0
    node_with(LUMP).ai_usage = "chat"
    _db.session.commit()
    assert added() == 0                 # one alone does not count
    entry(ines, "2025-12-31T10:00", "Another year.", token_count=9_000)
    entry(ines, "2026-05-02T10:00", "One closed to AI.", "none",
          token_count=9_000)
    assert added() == 0
    late = entry(ines, "2026-03-02T10:00", "A post.", origin="twitter",
                 token_count=3_000)
    assert added() == 2                 # 3,000 tokens in two entries
    late.token_count = 5
    _db.session.commit()
    assert added() == 0
    for day in range(1, 9):
        entry(ines, f"2026-03-0{day}T12:00", "A post.", origin="twitter")
    assert added() == 10
    # An edit of one that was read, or its deletion, is nothing new.
    node_with(DAY).set_content("It was not running.")
    _db.session.commit()
    assert added() == 10
    # The new version has read them.
    made(app, ines, monkeypatch)
    assert added() == 0


def test_a_look_back_made_too_early_is_behind_with_the_next_entry(
        app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    row.started_at = datetime(2026, 12, 28)
    entry(ines, "2026-12-30T20:00", "The last evening.")

    def added(at):
        monkeypatch.setattr(ye, "now_local", lambda user, now=None: ye.local(
            now or datetime.fromisoformat(at), ye.zone_of(user)))
        return client.get("/api/year/2026").get_json()["added"]
    assert added("2026-12-31T12:00") == 0
    assert added("2027-01-01T12:00") == 1
    row.started_at = datetime(2027, 1, 1, 1)
    _db.session.commit()
    assert added("2027-01-02T12:00") == 0


# ── What the review of 23 December found ────────────────────────────────

@pytest.fixture
def redis(monkeypatch):
    from backend.tests import fake_redis
    return fake_redis.install(monkeypatch)


def run_of(user, year=2026, **columns):
    row = YearReview(user_id=user.id, year=year, **columns)
    _db.session.add(row)
    _db.session.commit()
    return row


def hold(redis, user, token):
    from backend.utils import run_locks
    lock = run_locks.RunLock(
        yp.RUN_KEY.format(user_id=user.id), token, yp.RUN_TTL)
    assert lock.acquire()
    return lock


def test_a_run_that_waited_long_goes_on(app, ines, client, redis):
    """3: its age counts from the work, and its lock says it lives."""
    pressed = datetime.utcnow() - timedelta(minutes=100)
    row = run_of(ines, state="running", step="reading", created_at=pressed,
                 started_at=datetime.utcnow())
    hold(redis, ines, f"year-{row.id}")
    page = client.get("/api/year/2026").get_json()
    assert page["run"]["state"] == "running"
    redis.advance(yp.RUN_TTL + 1)      # the worker died: no beat
    page = client.get("/api/year/2026").get_json()
    assert page["run"]["state"] == "failed"


def test_without_redis_the_age_counts_from_the_start(app, ines, client):
    now = datetime.utcnow()
    row = run_of(ines, state="running", started_at=now,
                 created_at=now - timedelta(minutes=100))
    assert client.get("/api/year/2026").get_json()["run"][
        "state"] == "running"
    row.started_at = now - timedelta(minutes=100)
    _db.session.commit()
    assert client.get("/api/year/2026").get_json()["run"][
        "state"] == "failed"


def test_an_older_session_gets_the_newest_year(app, ines, monkeypatch):
    """4: with what the person corrected and took out in it."""
    root = yp.make_session(made(app, ines, monkeypatch), ines,
                           "text").parent
    second = made(app, ines, monkeypatch)
    yp.correct(ines, second.id, "s3", out=True)
    yp.correct(ines, second.id, "s2", own="I have the key since May.")
    note = yp.session_note(ines, root)
    assert "on your table" not in note.text
    assert "In the person's own words: I have the key since May." in note.text
    assert DAY not in note.text and "Six people" not in note.text
    assert note.row.id == second.id


def test_what_was_taken_out_stays_out_of_the_other_sections(
        app, ines, monkeypatch):
    """5: the same words quoted in another place, or a part of them."""
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "s2", out=True)
    page = yp.shown(ines, made(app, ines, monkeypatch, draft(
        p7="In October: [[5|It was already running.]] {5}")))
    assert "already running" not in text_of(page)
    assert RADIO in text_of(page)
    assert [s["id"] for s in page["sections"] if s["out"]] == ["s2"]


def test_a_text_of_which_nothing_holds_is_not_saved(app, ines, monkeypatch):
    """6a: the good version before stays."""
    good = made(app, ines, monkeypatch)
    Script(monkeypatch, draft(), verdict(**{
        f"p{n}": "out" for n in range(3, 8)}))
    row = make(app, ines)
    assert (row.state, row.error) == ("failed", "nothing_found")
    assert yp.latest_done(ines.id, 2026).id == good.id


@pytest.mark.parametrize("unread", [
    {"result": "ok"}, {"pieces": []}, {"pieces": {"a": 1}},
    {"pieces": {"1": "ok", "2": "ok", "3": None}}, "It is all fine."])
def test_an_unread_second_reading_is_asked_for_again(
        app, ines, monkeypatch, unread):
    """6b: once; then the run ends and nothing is saved."""
    good = made(app, ines, monkeypatch)
    model = Script(monkeypatch, draft(), unread, verdict())
    assert make(app, ines).state == "done"
    assert len(model.requests) == 3
    newest = yp.latest_done(ines.id, 2026).id
    assert newest != good.id
    Script(monkeypatch, draft(), unread, unread)
    row = make(app, ines)
    assert (row.state, row.error) == ("failed", "no_answer")
    assert yp.latest_done(ines.id, 2026).id == newest


@pytest.mark.parametrize("other", [
    {"result": "ok"}, "", "I can't write about this.",
    "## A year\n\nIt was good.\n\nIt was long. {3}\n\nIt is over."])
def test_a_writers_answer_of_another_shape_is_asked_for_again(
        app, ines, monkeypatch, other):
    model = Script(monkeypatch, other, draft(), verdict())
    assert make(app, ines).state == "done" and len(model.requests) == 3


def test_a_new_run_waits_for_the_one_before(app, ines, redis, monkeypatch):
    """7a: a year deleted while it is made still holds the lock."""
    from backend.tasks import year as task
    old = hold(redis, ines, "year-999")
    row = run_of(ines, state="waiting")
    assert task.make(row.id) is None        # asked again in a while
    assert fresh(row).state == "waiting"
    old.release()
    Script(monkeypatch, draft(), verdict())
    assert task.make(row.id) == "done"
    assert fresh(row).state == "done" and fresh(row).started_at
    assert task.make(row.id) == "nothing to do"


def test_another_year_that_is_being_made_is_named(
        app, ines, client, queue):
    """7b."""
    for month in range(1, 8):
        entry(ines, f"2025-0{month}-03T10:00", "A day of that year.")
    assert client.post("/api/year/2025/start").status_code == 202
    answer = client.post("/api/year/2026/start")
    assert answer.status_code == 409 and len(queue) == 1
    assert "2025" in answer.get_json()["error"]


def files(user, days, origin="markdown"):
    out = []
    for i, day in enumerate(days):
        out.append(entry(user, f"{day}T10:{i:02d}", f"# Note {i}\n\nI want "
                         f"to learn to weld, number {i}.", origin=origin,
                         source_key=f"{origin}-{day}-{i}",
                         provenance="archive_upload"))
    return out


@pytest.mark.parametrize("origin", ["markdown", "docx", "pdf"])
def test_imported_documents_are_read(app, ines, client, origin):
    """8: what comes in through Import is the person's own."""
    nodes = files(ines, [f"2026-0{m}-11" for m in range(1, 9)], origin)
    assert {n.id for n in nodes} <= {
        e.node_id for e in ye.collect(ines, 2026)}
    assert client.get("/api/year/2026").get_json()["files_left_out"] == 0


def test_the_day_of_an_export_is_not_a_day_of_writing(app, ines, client):
    """8: many files with one day are left out, and the page says so."""
    nodes = files(ines, ["2026-12-20"] * 9)
    nodes[0].ai_usage = "none"
    typed = entry(ines, "2026-12-20T18:00", "Written that evening, here.")
    few = files(ines, ["2026-11-02"] * (ye.MANY_FILES_A_DAY - 1), "docx")
    # A document of many chapters is one file.
    chapters = [entry(ines, f"2026-09-14T10:00:{i:02d}", f"Chapter {i}.",
                      origin="docx", split_item="one",
                      source_key="d" if i == 11 else None)
                for i in range(12)]
    read = {e.node_id for e in ye.collect(ines, 2026)}
    assert not read & {n.id for n in nodes}
    assert read >= {n.id for n in [typed, *few, *chapters]}
    page = client.get("/api/year/2026").get_json()
    assert page["files_left_out"] == 8      # one is at None and not named
    assert ye.span(ines, 2026)["since"].month == 1


def test_nothing_but_an_export_is_no_year(app, client, ines):
    Node.query.delete()
    _db.session.commit()
    files(ines, ["2026-12-20"] * 12)
    page = client.get("/api/year/2026").get_json()
    assert (page["kind"], page["files_left_out"]) == ("nothing", 12)


def test_what_is_read_whole_is_counted_as_the_model_counts(
        app, ines, monkeypatch):
    """9: by the tokenizer of the chat model, tweets heavier."""
    from backend.utils.tokens import TOKENS_PER_UNIT_PRIOR as prior
    making = ym.Making(ines, 2026)
    e = _entry(1, "x")
    e.tokens = 1000
    assert making.size(e) == int(1000 * prior["threads"]["claude_new"])
    assert making.size(replace(e, origin="twitter")) == int(
        1000 * prior["tweets"]["claude_new"])
    making.chat = "gpt-6.2-astra"
    assert making.size(e) == int(1000 * prior["threads"]["o200k"])
    # A year over the line by that count, under it by Loore's estimate.
    wrote(ines, ym.DIRECT_TOKENS - 1_000)
    assert ym.is_long(ines, 2026, "claude-opus-5.5")


@pytest.mark.parametrize("model_id", ["claude-opus-5.5"])
def test_the_longest_year_read_whole_stays_within_its_cost(app, model_id):
    """9: the writer and the second reader, 7,000 tokens written each."""
    m = app.config["SUPPORTED_MODELS"][model_id]
    read = ym.DIRECT_TOKENS * m["input_price_per_mtok"] * (
        1.25 + m["cache_read_multiplier"])
    assert (read + 14_000 * m["output_price_per_mtok"]) / 1e6 < 1


def test_a_question_about_a_very_long_entry_is_shown(
        app, ines, monkeypatch):
    monkeypatch.setattr(ye, "MAX_ENTRY_TOKENS", 200)
    node_with(DAY).set_content(DAY + " word" * 2000)
    _db.session.commit()
    row = made(app, ines, monkeypatch)
    assert yp.shown(ines, row)["question"] == ASKED
    # Also a change behind the part that was read is a change.
    node_with(DAY).set_content(DAY + " word" * 2000 + " no")
    _db.session.commit()
    assert yp.shown(ines, row)["question"] == NOBODYS


def test_a_long_dash_becomes_a_comma():
    assert yt.tidy("It ran \u2014 without you.") == "It ran, without you."
    assert yt.tidy("It ran\u2014alone \u2013 once.") == "It ran, alone, once."


def test_the_model_is_called_chosen_only_when_it_was(app, ines, client):
    assert client.get("/api/year/2026").get_json()["model_chosen"] is True
    ines.preferred_model = None
    _db.session.commit()
    page = client.get("/api/year/2026").get_json()
    assert page["model"] and page["model_chosen"] is False


def test_the_message_of_a_failed_making_can_be_closed(
        app, ines, client, monkeypatch):
    good = made(app, ines, monkeypatch)
    run_of(ines, state="failed", error="capped")
    assert client.get("/api/year/2026").get_json()["run"]["message"]
    page = client.delete("/api/year/2026/failed").get_json()
    assert page["run"] is None and page["review"]["id"] == good.id
    assert client.get("/api/year/2026").get_json()["run"] is None


def test_a_correction_goes_on_into_a_newer_version(
        app, ines, client, monkeypatch):
    """1: written under a version while the next one was being made."""
    old = made(app, ines, monkeypatch)
    # The next one tells of the radio first.
    p = PIECES
    new = made(app, ines, monkeypatch, f"""{p['p1']} {p['p2']}

## The radio

{p['p6']} {p['p7']}

## The café

{p['p3']} {p['p4']} {p['p5']}

## At the end

{p['p8']}

Question: none""")

    def newest():
        return {s["heading"]: s for s in yp.shown(
            ines, fresh(new))["sections"]}
    ids = {s["id"]: h for h, s in newest().items()}
    assert ids["s2"] == "The radio"

    def put(section_id, **body):
        answer = client.put(f"/api/year/reviews/{old.id}/sections/"
                            f"{section_id}", json=body)
        assert answer.status_code == 200
        return answer.get_json()["review"]
    review = put("s2", own="I have the key since May.")
    assert (review["id"], review["latest"]) == (old.id, False)
    now = newest()
    assert now["The café"]["own"] == "I have the key since May."
    assert now["The radio"]["own"] is None
    assert {s["id"]: h for h, s in now.items()} == ids
    put("s2", own="")
    assert newest()["The café"]["own"] is None
    put("s3", out=True)
    assert newest()["The radio"]["out"] is True
    assert {s["id"]: h for h, s in newest().items()} == ids


# ── Presses at the same moment ──────────────────────────────────────────

@pytest.fixture
def nothing_waits(app, monkeypatch, queue):
    """Fails when the key service, Redis or the queue is asked while the
    transaction holds a row: between a write, or a read for update, and
    the commit. Returns what was asked at other moments."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    from backend import models
    from backend.tasks import year as task
    from backend.utils import encryption, run_locks
    holds, asked = [], []

    def read(state):
        if getattr(state.statement, "_for_update_arg", None) is not None:
            holds.append("a read for update")

    def wrote(_conn, _cursor, statement, *_):
        if statement.split(None, 1)[0] in ("INSERT", "UPDATE", "DELETE"):
            holds.append(statement[:60])

    def over(*_):
        holds.clear()

    def watched(name, call):
        def ask(*args, **kwargs):
            assert not holds, f"{name} is asked during: {holds}"
            asked.append(name)
            return call(*args, **kwargs)
        return ask
    listeners = [(Session, "do_orm_execute", read),
                 (_db.engine, "before_cursor_execute", wrote),
                 (Session, "after_commit", over),
                 (Session, "after_rollback", over)]
    for target, name, call in listeners:
        event.listen(target, name, call)
    for module in (models, encryption):
        for name in ("encrypt_content", "decrypt_content"):
            monkeypatch.setattr(module, name, watched(
                name, getattr(module, name)))
    monkeypatch.setattr(run_locks, "_client", watched(
        "Redis", run_locks._client))
    monkeypatch.setattr(task.make_year, "delay", watched(
        "the queue", task.make_year.delay))
    yield asked
    for target, name, call in listeners:
        event.remove(target, name, call)


def test_nothing_else_is_waited_for_while_a_row_is_held(
        app, ines, client, redis, monkeypatch, nothing_waits):
    """Every route and the whole making."""
    from backend.tasks import year as task

    def ask(verb, path, status=200, **body):
        answer = getattr(client, verb)(f"/api/year/{path}", json=body)
        assert answer.status_code == status, answer.get_json()
        _db.session.rollback()
        return answer.get_json()
    ask("post", "2026/start", 202)
    first = YearReview.query.one()
    Script(monkeypatch, draft(), verdict())
    assert task.make(first.id) == "done"
    ask("put", f"reviews/{first.id}/sections/s2", own="Wenzel let them in.")
    ask("post", "2026/start", 202)
    second = yp.newest(ines.id, 2026)
    Script(monkeypatch, draft(), verdict())
    assert task.make(second.id) == "done"
    ask("put", f"reviews/{first.id}/sections/s3", out=True)
    ask("post", f"reviews/{second.id}/session", mode="text")
    run_of(ines, state="running", started_at=datetime.utcnow())
    assert ask("get", "2026")["run"]["state"] == "failed"
    run_of(ines, state="running", started_at=datetime.utcnow())
    ask("post", "2026/start", 202)
    run_of(ines, state="failed", error="stopped")
    ask("delete", "2026/failed")
    purge(DAY)
    assert yp.forget_deleted() == (2, 0)
    ask("delete", "2026")
    assert {"encrypt_content", "decrypt_content", "Redis",
            "the queue"} == set(nothing_waits)


def in_between(monkeypatch, name, press):
    """*press* happens once, right after the first call of yp.*name*."""
    whole, pressed = getattr(yp, name), []

    def call(*args, **kwargs):
        result = whole(*args, **kwargs)
        if not pressed:
            pressed.append(True)
            press()
        return result
    monkeypatch.setattr(yp, name, call)


def test_two_presses_after_a_run_that_died_start_one(
        app, ines, client, queue, redis, monkeypatch):
    run_of(ines, state="running", started_at=datetime.utcnow())

    def press():
        answer = client.post("/api/year/2026/start")
        assert answer.status_code == 202
        assert answer.get_json()["run"]["state"] == "waiting"
    in_between(monkeypatch, "settle", press)
    press()
    assert len(queue) == 1
    assert [r.state for r in YearReview.query.order_by(YearReview.id)] == [
        "failed", "waiting"]


def test_two_corrections_at_the_same_moment_are_both_saved(
        app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)

    def put(section_id, **body):
        answer = client.put(
            f"/api/year/reviews/{row.id}/sections/{section_id}", json=body)
        assert answer.status_code == 200
    in_between(monkeypatch, "_sealed", lambda: put("s3", out=True))
    put("s2", own="Wenzel had let them in.")
    said = {s["id"]: (s["own"], s["out"])
            for s in yp.shown(ines, fresh(row))["sections"]}
    assert said["s2"] == ("Wenzel had let them in.", False)
    assert said["s3"] == (None, True)


def test_a_correction_made_while_the_new_version_is_saved_is_in_it(
        app, ines, monkeypatch):
    first = made(app, ines, monkeypatch)
    in_between(monkeypatch, "_sealed", lambda: yp.correct(
        ines, first.id, "s2", out=True))
    again = made(app, ines, monkeypatch)
    assert section(yp.shown(ines, again), "The café")["out"] is True


@pytest.mark.parametrize("change,back", [
    ({"out": True}, {"out": False}), ({"own": "Mine."}, {"own": ""})])
@pytest.mark.parametrize("section_id", ["s1", "s2", "s4"])
def test_what_is_put_back_while_a_version_is_made_is_in_it(
        app, ines, monkeypatch, section_id, change, back):
    """The opening, a topic and the end: taken out or corrected before the
    run, and as it was again before its end."""
    first = made(app, ines, monkeypatch)
    before = yp.shown(ines, first)["sections"]
    yp.correct(ines, first.id, section_id, **change)

    def reads(_text):
        yp.correct(ines, first.id, section_id, **back)
        return verdict()
    Script(monkeypatch, draft(), reads)
    again = make(app, ines)
    assert again.state == "done"
    assert yp.shown(ines, fresh(again))["sections"] == before


@pytest.mark.parametrize("moment", ["content_of", "_sealed", "shown"])
def test_a_press_that_meets_the_deletion_is_told_so(
        app, ines, client, monkeypatch, moment):
    """The year is deleted in another window at the same moment."""
    monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
    old = made(app, ines, monkeypatch)
    made(app, ines, monkeypatch)
    in_between(monkeypatch, moment, lambda: client.delete("/api/year/2026"))
    if moment == "shown":
        answer = client.post(f"/api/year/reviews/{old.id}/session",
                             json={"mode": "text"})
    else:
        answer = client.put(f"/api/year/reviews/{old.id}/sections/s2",
                            json={"out": True})
    assert answer.status_code == 404
    assert answer.get_json()["error"].startswith("This look back is no")
    assert_deleted(ines)


def test_two_presses_open_one_session(app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    opened = []

    def press():
        opened.append(client.post(f"/api/year/reviews/{row.id}/session",
                                  json={"mode": "text"}).get_json()["open"])
    in_between(monkeypatch, "shown", press)
    press()
    assert opened[0] == opened[1]
    assert Node.query.filter_by(started_from=yp.SESSION_ENTRY).count() == 1


def test_a_change_that_finds_no_room_is_refused_with_a_sentence(
        app, ines, client, redis, monkeypatch):
    from contextlib import contextmanager
    row = made(app, ines, monkeypatch)
    run_of(ines, state="running", started_at=datetime.utcnow())

    @contextmanager
    def full(_user_id):
        raise yp.YearBusy()
        yield
    monkeypatch.setattr(yp, "changing", full)
    for verb, path, body in (
            ("put", f"reviews/{row.id}/sections/s2", {"out": True}),
            ("post", f"reviews/{row.id}/session", {"mode": "text"}),
            ("post", "2026/start", {}), ("delete", "2026", {})):
        answer = getattr(client, verb)(f"/api/year/{path}", json=body)
        assert answer.status_code == 503
        assert answer.get_json() == {"error": yp.BUSY, "code": "year_busy"}
    # Reading the page needs no room.
    assert client.get("/api/year/2026").get_json()["review"]["id"] == row.id


def test_only_a_wait_that_ran_out_is_called_busy(app, ines):
    from sqlalchemy.exc import OperationalError

    def trouble(code):
        cause = Exception("x")
        cause.pgcode = code
        return OperationalError("SELECT 1", {}, cause)
    with pytest.raises(yp.YearBusy):
        with yp.changing(ines.id):
            raise trouble("55P03")
    with pytest.raises(OperationalError):
        with yp.changing(ines.id):
            raise trouble("57P01")


def test_a_run_that_waits_long_is_given_to_the_worker_again(
        app, ines, client, queue, redis, monkeypatch):
    now = datetime.utcnow()
    row = run_of(ines, state="waiting", created_at=now)

    def look():
        page = client.get("/api/year/2026").get_json()
        assert page["run"]["state"] == "waiting"
        return len(queue)
    assert look() == 0
    row.created_at = now - yp.SENT_AGAIN_AFTER - timedelta(seconds=5)
    _db.session.commit()
    assert look() == 1 and queue == [row.id]
    assert look() == 1
    redis.advance(yp.SENT_AGAIN_AFTER.total_seconds() + 1)
    assert look() == 2
    # Sent twice, made once: whoever comes second finds it taken.
    from backend.tasks import year as task
    from backend.utils import run_locks
    whole = run_locks.RunLock.acquire

    def taken(lock):
        run_locks.RunLock.acquire = whole
        YearReview.query.filter_by(id=row.id).update({"state": "running"})
        _db.session.commit()
        return whole(lock)
    monkeypatch.setattr(run_locks.RunLock, "acquire", taken)
    model = Script(monkeypatch)
    assert task.make(row.id) == "nothing to do"
    assert model.requests == [] and fresh(row).state == "running"


# ── In the download of their data ───────────────────────────────────────

def download(client):
    answer = client.get("/api/export/threads")
    assert answer.status_code == 200
    text = answer.get_data(as_text=True)
    assert text.endswith("*End of Export*") or \
        text.startswith("No threads found")
    head, _, years = text.partition("# Your year\n")
    return head, years


def test_the_download_has_every_version_as_its_page_shows_it(
        app, ines, client, monkeypatch):
    from backend.routes.export_data import build_user_export_content
    made(app, ines, monkeypatch)
    second = made(app, ines, monkeypatch)
    assert download(client)[1].count("## 2026") == 2
    client.put(f"/api/year/reviews/{second.id}/sections/s2",
               json={"own": "Wenzel had let them in."})
    client.put(f"/api/year/reviews/{second.id}/sections/s3",
               json={"out": True})
    # The setting off: what is stored is still theirs.
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    _head, years = download(client)
    old, new = re.split(r"^## 2026", years, flags=re.M)[1:]
    assert old.startswith(", an earlier version")
    assert (f"### The café\n\nSix people came in June. On 10 October you "
            f"were at the river. “{DAY}”\n\nIt runs without you now.\n\n"
            "### The radio") in old
    assert f"In January you wrote: “{WISH}”" in new
    # Their own words in the place of Loore's.
    assert "### The café\n\nIn your words: Wenzel had let them in." in new
    assert "Six people" not in new and DAY not in new
    # What they took out is named as on the page, without its text.
    assert "### What you took out\n\n- The radio" in new
    assert "on your table" not in new
    assert ASKED in new and ASKED not in old
    # It goes to the person, never to a model.
    assert "# Your year" not in build_user_export_content(
        ines, filter_ai_usage=False)


@pytest.mark.parametrize("how", ["none", "deleted", "edited"])
def test_a_quote_whose_entry_is_closed_is_not_in_the_download(
        app, ines, client, monkeypatch, how):
    row = made(app, ines, monkeypatch)
    client.put(f"/api/year/reviews/{row.id}/sections/s1",
               json={"own": "I have the key since May."})
    close(DAY, how)
    close("Rain. Six people", how)
    _head, years = download(client)
    assert "it was already running" not in years.lower()
    assert "Six people" not in years and "at the river" not in years
    assert "### The café" not in years      # nothing of it is left
    assert "Something that stood here is gone" in years
    assert ASKED not in years
    # Their own words stay, as on the page.
    assert "In your words: I have the key since May." in years


def test_what_is_not_finished_or_was_deleted_is_not_in_the_download(
        app, ines, client, monkeypatch):
    from backend.utils import user_purge
    made(app, ines, monkeypatch)
    secret = {"sections": [{
        "id": "s1", "kind": "opening", "heading": None, "paragraphs": [],
        "own": {"text": "HALF WRITTEN"}, "out": None}], "question": None}
    for state in ("waiting", "running", "failed"):
        row = run_of(ines, state=state)
        yp._store(row, secret)
    other = User(username="other", twitter_id="t-o", approved=True)
    _db.session.add(other)
    _db.session.commit()
    row = run_of(other, state="done")
    yp._store(row, secret)
    _db.session.commit()
    assert WISH in download(client)[1]
    assert "HALF WRITTEN" not in "".join(download(client))
    # "Delete all my content": hidden at once, before it is purged.
    user_purge.schedule_purge(ines, requested_by_id=ines.id, source="self")
    _db.session.expire_all()
    assert "".join(yp.iter_export_part(ines)) == ""
    user_purge.cancel_purge(ines.id, ines.id)
    _db.session.expire_all()
    assert WISH in "".join(yp.iter_export_part(ines))
    # The year alone: gone at once.
    assert client.delete("/api/year/2026").status_code == 200
    assert_deleted(ines)
    assert download(client)[1] == ""


def test_without_a_thread_left_the_download_still_has_the_year(
        app, ines, client, monkeypatch):
    row = made(app, ines, monkeypatch)
    client.put(f"/api/year/reviews/{row.id}/sections/s2",
               json={"own": "Wenzel had let them in."})
    for node in Node.query.filter_by(user_id=ines.id):
        node.deleted_at = datetime(2026, 12, 20)
    _db.session.commit()
    head, years = download(client)
    assert head.startswith("No threads found")
    assert "In your words: Wenzel had let them in." in years
    assert WISH not in years
