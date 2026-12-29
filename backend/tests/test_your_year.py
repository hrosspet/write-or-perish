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
from backend.models import APICostLog, Node, YearReview
from backend.utils import year_entries as ye
from backend.utils import year_making as ym
from backend.utils import year_page as yp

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


def draft(**changes):
    """A writer's answer about ENTRIES (the None entry is not numbered:
    1 wish, 2 February, 3 April, 4 June, 5 October, 6 December)."""
    return {
        "wanted": [
            {"wish": q(1, WISH), "became": "open", "said": "No key yet.",
             "shown_by": [q(4, "Six people, two toasters.")]},
            {"wish": q(1, "I repair the kitchen radio."), "became": "open",
             "said": "In December you bought a part.",
             "shown_by": [q(6, "Bought a part for the kitchen radio.")]}],
        "unnoticed": [{"wish": q(1, WISH), "day": q(5, DAY),
                       "said": "On 10 October it ran before you came."}],
        "returning": {"name": "The kitchen radio", "times": [
            q(2, "The kitchen radio is still on the shelf."),
            q(3, "Had the kitchen radio on the table."),
            q(6, "Bought a part for the kitchen radio.")],
            "said": "It has the wrong part."},
        "question": {"text": "What shall the café be?", "rests_on": [4, 5]},
        **changes}


SAID = {"w1": "No key yet.", "w2": "In December you bought a part.",
        "n1": "On 10 October it ran before you came.",
        "r1": "It has the wrong part."}


def texts(question=(4, 5), **changes):
    said = {**SAID, **changes}
    return [{"id": k, "said": v} for k, v in said.items()] + [
        {"id": "q1", "said": "What shall the café be?",
         "rests_on": list(question), "quotes": False, "names": False,
         "tells": False}]


def verdict(**changes):
    return {"unnoticed": [{"id": "n1", "already_said": None, "true": True,
                           "matters": True, "keep": True, "why": "yes"}],
            "texts": texts(), **changes}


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

    def __call__(self, model_id, messages, api_keys, user_id):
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


def parts(page):
    return [(p["part"], p["id"]) for p in page["passages"]]


def everything(page):
    return json.dumps(page, ensure_ascii=False)


# ── The year ────────────────────────────────────────────────────────────

def test_a_year_is_made_of_quotes_that_stand_in_the_entries(
        app, ines, monkeypatch):
    model = Script(monkeypatch, draft(), verdict())
    row = make(app, ines)
    page = yp.shown(ines, row)
    assert parts(page) == [("wanted", "w1"), ("wanted", "w2"),
                           ("unnoticed", "n1"), ("returning", "r1")]
    pair = page["passages"][2]
    assert pair["lead"] == {"node_id": node_with(WISH).id, "words": WISH,
                            "date": "2026-01-03"}
    assert pair["shown"][0]["date"] == "2026-10-10"
    assert page["question"] == "What shall the café be?"
    assert not page["something_gone"]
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


def test_a_quote_that_is_not_there_goes_with_what_was_said(
        app, ines, monkeypatch):
    bad = draft()
    bad["wanted"][0]["shown_by"] = [q(4, "Ten people, two toasters.")]
    bad["unnoticed"][0]["day"] = q(5, "It was already running by itself.")
    bad["returning"]["times"][0] = q(2, "The kitchen radio is broken.")
    page = yp.shown(ines, made(app, ines, monkeypatch, bad))
    assert parts(page) == [("wanted", "w1"), ("wanted", "w2")]
    first = page["passages"][0]
    assert (first["said"], first["became"], first["shown"]) == (
        None, None, [])


def test_a_day_before_its_wish_is_no_find(app, ines, monkeypatch):
    bad = draft(unnoticed=[{"wish": q(5, DAY), "day": q(1, WISH),
                            "said": "No."}])
    page = yp.shown(ines, made(app, ines, monkeypatch, bad))
    assert "unnoticed" not in [p["part"] for p in page["passages"]]


@pytest.mark.parametrize("judged", [
    [], [{"id": "n1", "keep": False}],
    [{"id": "n1", "keep": True, "already_said": 5}],
    [{"id": "n1", "keep": True, "matters": False}],
    [{"id": "n1", "keep": "yes"}]])
def test_a_find_stays_only_when_the_second_reader_keeps_it(
        app, ines, monkeypatch, judged):
    row = made(app, ines, monkeypatch, second=verdict(unnoticed=judged))
    assert "unnoticed" not in [
        p["part"] for p in yp.shown(ines, row)["passages"]]


def test_what_the_second_reader_does_not_answer_for_does_not_stay(
        app, ines, monkeypatch):
    """It checks that a passage says only what stands in its quotes."""
    some = [t for t in texts() if t["id"] in ("w2", "n1")]
    row = made(app, ines, monkeypatch, second=verdict(texts=some))
    page = yp.shown(ines, row)
    assert parts(page) == [("wanted", "w1"), ("wanted", "w2"),
                           ("unnoticed", "n1")]
    wish = page["passages"][0]
    assert wish["lead"]["words"] == WISH
    assert (wish["said"], wish["became"], wish["shown"]) == (
        None, None, [])
    assert page["question"] == "What do you want in 2027?"
    assert not page["something_gone"]


@pytest.mark.parametrize("name, stays", [
    ("The kitchen radio", True), ("kitchen radio", True),
    ("The broken kitchen radio", False), ("Thomas", False), ("", False)])
def test_what_came_back_is_called_as_the_person_calls_it(
        app, ines, monkeypatch, name, stays):
    named = draft()
    named["returning"]["name"] = name
    page = yp.shown(ines, made(app, ines, monkeypatch, named))
    assert ("returning" in [p["part"] for p in page["passages"]]) == stays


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


def test_two_mentions_are_no_return(app, ines, monkeypatch):
    few = draft()
    del few["returning"]["times"][0]
    page = yp.shown(ines, made(app, ines, monkeypatch, few))
    assert "returning" not in [p["part"] for p in page["passages"]]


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


def test_tweets_the_person_said_no_to_are_not_read(
        app, ines, monkeypatch):
    """Finding 2: neither read for a new year nor shown from an old one."""
    tweet = entry(ines, "2026-03-01T10:00", "My tweet about the café.",
                  origin="twitter", provenance="prefill_ca")
    assert tweet.id in {e.node_id for e in ye.collect(ines, 2026)}
    with_tweet = draft(wanted=[{
        "wish": q(3, "My tweet about the café."), "became": "open",
        "said": "Nothing after it.", "shown_by": []}],
        unnoticed=[], returning=None, question=None)
    row = made(app, ines, monkeypatch, with_tweet)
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
    page = yp.shown(ines, row)
    assert "unnoticed" not in [p["part"] for p in page["passages"]]
    assert DAY not in (row.get_content() or "")
    assert page["question"] == "What do you want in 2027?"


def test_an_entry_closed_before_a_repeated_request_is_not_in_it(
        app, ines, monkeypatch):
    def no_json(_text):
        close(DAY, "none")
        return "I cannot say."
    model = Script(monkeypatch, no_json, draft(
        unnoticed=[], question=None), verdict())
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


def test_a_long_year_looks_again_before_every_request(
        app, ines, monkeypatch):
    """Both readings of the small model: a wish closed after the first
    window is not in the list of the second reading, an entry closed
    after the first reading is in no window of the second."""
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 132)
    monkeypatch.setattr(ym, "WINDOW_TOKENS", 70)
    monkeypatch.setattr(ym, "SMALL_AT_ONCE", 1)
    asked = {"wishes": 0, "days": 0}

    def play(model_id, messages, api_keys, user_id):
        text = "\n".join(b["text"] for m in messages for b in m["content"])
        task = messages[1]["content"][1]["text"]
        requests.append((model_id, text, task))
        if '"wishes": [' in task:
            asked["wishes"] += 1
            if asked["wishes"] == 1:
                return reply({"wishes": [{
                    "entry": 1, "about": ["key", "radio"], "sentences": [
                        WISH, "I repair the kitchen radio."]}]})
            return reply({"wishes": []})
        if '"days": [' in task:
            asked["days"] += 1
            if asked["days"] == 1:
                close(DAY, "none")
                close(WISH, "deleted")
            return reply({"days": [{"entry": n} for n in range(1, 7)]})
        return reply(draft(wanted=[], unnoticed=[], question=None))

    def reply(answer):
        return {"content": json.dumps(answer), "input_tokens": 1,
                "output_tokens": 1}
    requests = []
    monkeypatch.setattr(ym, "_call_model", play)
    make(app, ines)
    assert asked["wishes"] > 1
    first_days = next(i for i, r in enumerate(requests)
                      if '"days": [' in r[2])
    assert WISH in requests[first_days][2]
    for _model, text, _task in requests[first_days + 1:]:
        assert WISH not in text and DAY not in text
    # Nothing was left to look for once the wishes were gone.
    assert asked["days"] == 1


def test_a_correction_is_told_only_while_its_entries_may_be_read(
        app, ines, monkeypatch):
    """Finding 5: looked at when the request is put together, not when
    the run begins."""
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "n1", own="Wenzel had let them in.")
    model = Script(monkeypatch, draft(unnoticed=[]), verdict())
    make(app, ines)
    assert "Wenzel had let them in." in model.requests[0]

    def no_json(_text):
        close(DAY, "none")
        return "no"
    model = Script(monkeypatch, no_json, draft(
        unnoticed=[], question=None), verdict())
    row = make(app, ines)
    assert "Wenzel had let them in." in model.requests[0]
    assert "Wenzel had let them in." not in model.requests[1]
    # Theirs all the same: it stays on the page.
    own = [p for p in yp.shown(ines, row)["passages"] if p["own"]]
    assert own[0]["own"] == "Wenzel had let them in."
    assert own[0]["lead"] is None or own[0]["shown"] == []


def test_code_finds_what_the_small_model_overlooks(app, ines, monkeypatch):
    """A day whose sentence stands in the middle of an entry about
    something else reaches the writer although the small model named
    nothing: the words of the wish stand in it."""
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 220)
    entries = ye.collect(ines, 2026)
    day = next(e for e in entries if DAY in e.text)
    word = next(w for w in day.text.split() if len(w) > 5).strip(".,")
    model = Script(monkeypatch, {"wishes": [
        {"entry": 1, "sentences": [WISH], "about": [word, "x", 3]}]},
        {"days": []}, draft(), verdict())
    row = make(app, ines)
    assert yp.shown(ines, row)["in_part"] is True
    writer = model.requests[2]
    assert DAY in writer and WISH in writer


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
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 132)
    model = Script(monkeypatch, {"wishes": [
        {"entry": 1, "sentences": [WISH], "about": []}]},
                   {"days": [q(5, DAY)]}, draft(
                       wanted=[], unnoticed=[], returning=None,
                       question=None))
    make(app, ines)
    assert model.keys and set(model.keys) == {"k-chat"}


def test_the_year_and_its_session_are_never_at_train(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    assert ines.default_ai_usage == "train" and row.ai_usage == "chat"
    first = yp.make_session(row, ines, "text")
    assert first.ai_usage == "chat" and first.parent.ai_usage == "chat"


# ── The question (finding 4) ────────────────────────────────────────────

@pytest.mark.parametrize("rests_on", [
    [], None, [99], [5, 99], ["five"], "5"])
def test_a_question_that_rests_on_nothing_known_is_not_kept(
        app, ines, monkeypatch, rests_on):
    row = made(app, ines, monkeypatch, draft(
        question={"text": "What shall the café be?",
                  "rests_on": rests_on}))
    assert yp.content_of(row)["question"] is None
    assert yp.shown(ines, row)["question"] == "What do you want in 2027?"


@pytest.mark.parametrize("rests_on", [[], [99], None])
def test_a_stored_question_without_its_entries_is_not_shown(
        app, ines, monkeypatch, rests_on):
    row = made(app, ines, monkeypatch)
    data = yp.content_of(row)
    data["question"]["rests_on"] = rests_on
    yp._store(row, data)
    _db.session.commit()
    assert yp.shown(ines, row)["question"] == "What do you want in 2027?"
    assert ym.only_from(
        {"passages": [], "question": {"text": "x", "rests_on": rests_on}},
        ye.collect(ines, 2026))["question"] is None


def test_the_second_reader_adds_what_the_question_rests_on(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch, second=verdict(
        texts=texts(question=(1, 5))))
    close(WISH, "none")
    assert yp.shown(ines, row)["question"] == "What do you want in 2027?"


@pytest.mark.parametrize("says", [
    {"quotes": True}, {"names": True}, {"tells": True}, {"names": None},
    {"tells": "no"}])
def test_a_question_with_a_quote_a_name_or_an_event_is_dropped(
        app, ines, monkeypatch, says):
    judged = verdict()
    judged["texts"][-1].update(says)
    row = made(app, ines, monkeypatch, second=judged)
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
    assert ym.fit_to_stay({"text": text, "rests_on": ids[:2]}, 2026,
                          entries) is fits
    assert not ym.fit_to_stay({"text": text, "rests_on": ids[:1]}, 2026,
                              entries)


# ── The session opens with the question ─────────────────────────────────

def test_the_session_opens_with_the_question_word_for_word(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    first = yp.make_session(row, ines, "text")
    assert first.get_content() == "What shall the café be?"
    assert yp.shown(ines, row)["question"] == "What shall the café be?"
    # From here on it is a message like any other: the page's question
    # goes with its entry, the message stays.
    close(DAY, "deleted")
    assert yp.shown(ines, row)["question"] == "What do you want in 2027?"
    assert _db.session.get(Node, first.id, populate_existing=True
                           ).get_content() == "What shall the café be?"


@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
def test_the_press_looks_once_more(app, ines, client, monkeypatch, how):
    row = made(app, ines, monkeypatch)
    close(DAY, how)
    assert client.post(f"/api/year/reviews/{row.id}/session",
                       json={"mode": "text"}).status_code == 200
    opening = Node.query.filter_by(
        parent_id=fresh(row).session_node_id).one()
    assert opening.get_content() == "What do you want in 2027?"


# ── The page, looked at again ───────────────────────────────────────────

@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
def test_a_quote_goes_with_its_entry(app, ines, monkeypatch, how):
    row = made(app, ines, monkeypatch)
    close(DAY, how)
    page = yp.shown(ines, row)
    assert page["something_gone"]
    assert DAY not in everything(page)
    assert "it ran before you came" not in everything(page)
    assert page["question"] == "What do you want in 2027?"


def test_an_entry_opened_again_brings_its_passage_back(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    node = node_with(DAY)
    node.ai_usage = "none"
    _db.session.commit()
    assert DAY not in everything(yp.shown(ines, row))
    node.ai_usage = "chat"
    _db.session.commit()
    assert DAY in everything(yp.shown(ines, row))


def test_a_wish_stays_when_only_what_showed_it_is_gone(
        app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    close("Six people, two toasters.", "none")
    wish = yp.shown(ines, row)["passages"][0]
    assert wish["lead"]["words"] == WISH
    assert (wish["said"], wish["became"], wish["shown"]) == (
        None, None, [])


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
    assert "it ran before you came" not in row.get_content()
    assert yp.content_of(row)["question"] is None
    assert WISH in row.get_content()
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
    yp.correct(ines, row.id, "n1", own="Wenzel had let them in.")
    yp.correct(ines, row.id, "w2", out=True)
    again = made(app, ines, monkeypatch)
    page = yp.shown(ines, again)
    find = [p for p in page["passages"] if p["part"] == "unnoticed"]
    assert [p["own"] for p in find] == ["Wenzel had let them in."]
    radio = [p for p in page["passages"] if p["part"] == "wanted"
             and "radio" in p["lead"]["words"]]
    assert [p["out"] for p in radio] == [True]


def test_a_correction_made_while_it_was_written_again_wins(
        app, ines, monkeypatch):
    first = made(app, ines, monkeypatch)

    def reads(_text):
        yp.correct(ines, first.id, "n1", out=True)
        return verdict()
    Script(monkeypatch, draft(), reads)
    page = yp.shown(ines, make(app, ines))
    assert [p["out"] for p in page["passages"]
            if p["part"] == "unnoticed"] == [True]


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
    yp._store(row, {"passages": [], "question": None})
    _db.session.add(row)
    _db.session.commit()
    assert client.get(f"/api/year/2026?version={row.id}"
                      ).status_code == 404
    assert client.put(f"/api/year/reviews/{row.id}/passages/w1",
                      json={"out": True}).status_code == 404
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
    assert opening.get_content() == "What shall the café be?"


def test_the_note_of_a_turn_follows_the_page(app, ines, monkeypatch):
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "w2", out=True)
    root = yp.make_session(row, ines, "text").parent
    note = yp.session_note(ines, root)
    assert DAY in note.text
    assert "wrong part" in note.text
    assert "In December you bought a part." not in note.text
    assert node_with(DAY).id in note.node_ids and note.row.id == row.id
    close(DAY, "none")
    note = yp.session_note(ines, root)
    assert DAY not in note.text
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

def only_wish(**about):
    """A writer's answer with one wish and nothing else."""
    return draft(unnoticed=[], returning=None, question=None, wanted=[{
        "wish": q(1, WISH), "became": "open", "shown_by": [],
        "said": "No later entry mentions it.", **about}])


def of_wish(**says):
    return {"unnoticed": [], "texts": [{"id": "w1", **says}]}


def bare(p):
    return (p["said"], p["became"], p["shown"]) == (None, None, [])


@pytest.mark.parametrize("became", ["happened", "changed", "let_go"])
def test_an_outcome_needs_an_entry_that_shows_it(
        app, ines, monkeypatch, became):
    """2: from the writer, and from the second reader."""
    said = "The key was made in March."
    row = made(app, ines, monkeypatch, only_wish(became=became, said=said),
               of_wish(said=said, became=became))
    assert bare(yp.shown(ines, row)["passages"][0])
    row = made(app, ines, monkeypatch, only_wish(), of_wish(
        said="It was made.", became=became))
    assert bare(yp.shown(ines, row)["passages"][0])


def test_open_needs_none(app, ines, monkeypatch):
    row = made(app, ines, monkeypatch, only_wish(), of_wish(
        said="No later entry mentions it.", became="open"))
    p = yp.shown(ines, row)["passages"][0]
    assert (p["said"], p["became"]) == ("No later entry mentions it.",
                                        "open")


@pytest.mark.parametrize("said, fits", [
    ("In December you bought a part.", True),
    ("On 8 December you bought a part.", True),
    ("On December 8th you bought a part.", True),
    ("You bought a part, on the 3rd of January you wanted it.", True),
    ("On 9 December you bought a part.", False),
    ("In March you bought a part.", False),
    ("Since May it lies there.", False),
    ("You may march on.", True),
    ("V prosinci jsi koupila d\u00edl.", True)])
def test_a_date_that_is_said_is_the_date_of_a_quote(
        app, ines, monkeypatch, said, fits):
    row = made(app, ines, monkeypatch, only_wish(
        said=said, shown_by=[q(6, "Bought a part for the kitchen radio.")]),
        of_wish(said=said, became="open"))
    assert bare(yp.shown(ines, row)["passages"][0]) is not fits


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
    yp.correct(ines, second.id, "n1", out=True)
    yp.correct(ines, second.id, "w1", own="I have the key since May.")
    note = yp.session_note(ines, root)
    assert DAY not in note.text and "it ran before you came" not in note.text
    assert "I have the key since May." in note.text
    assert "No key yet." not in note.text
    assert note.row.id == second.id


def test_what_was_taken_out_stays_out_of_the_other_parts(
        app, ines, monkeypatch):
    """5: the same quote as what showed a wish, or as a time."""
    row = made(app, ines, monkeypatch)
    yp.correct(ines, row.id, "n1", out=True)
    said = "On 10 October it ran before you came."
    again = made(app, ines, monkeypatch, only_wish(
        became="happened", said=said, shown_by=[q(5, DAY)]),
        of_wish(said=said, became="happened"))
    page = yp.shown(ines, again)
    wish = page["passages"][0]
    assert wish["lead"]["words"] == WISH and bare(wish)
    assert [p["id"] for p in page["passages"] if not p["out"]] == ["w1"]


def test_an_empty_second_reading_saves_nothing(app, ines, monkeypatch):
    """6a: the only find is refused: the good version before stays."""
    good = made(app, ines, monkeypatch)
    Script(monkeypatch, draft(wanted=[], returning=None),
           verdict(unnoticed=[{"id": "n1", "keep": False}]))
    row = make(app, ines)
    assert (row.state, row.error) == ("failed", "nothing_found")
    assert yp.latest_done(ines.id, 2026).id == good.id


@pytest.mark.parametrize("unread", [
    {"result": "ok"}, {"texts": []}, {"texts": {"a": 1}},
    {"texts": [{"id": "w1", "said": "No key yet."}]},
    {"texts": [{"id": ["w1"]}, {"id": {}}]}])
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


def test_a_writers_answer_of_another_shape_is_asked_for_again(
        app, ines, monkeypatch):
    model = Script(monkeypatch, {"result": "ok"}, draft(), verdict())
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
    units = sum(e.tokens for e in ye.collect(ines, 2026))
    monkeypatch.setattr(ym, "DIRECT_TOKENS", units + 1)
    model = Script(monkeypatch, {"wishes": []}, draft(), verdict())
    make(app, ines)
    assert model.models[0] == "claude-haiku-5.5"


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
    assert yp.shown(ines, row)["question"] == "What shall the caf\u00e9 be?"
    # Also a change behind the part that was read is a change.
    node_with(DAY).set_content(DAY + " word" * 2000 + " no")
    _db.session.commit()
    assert yp.shown(ines, row)["question"] == "What do you want in 2027?"


def test_a_long_dash_becomes_a_comma():
    assert ym._said("It ran \u2014 without you.") == "It ran, without you."
    assert ym._said("It ran\u2014alone \u2013 once.") == "It ran, alone, once."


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


def test_wishes_of_the_whole_year_go_into_the_second_reading(
        app, ines, monkeypatch):
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 220)
    monkeypatch.setattr(ym, "MAX_WISHES", 8)
    many = [entry(ines, f"2026-{m:02d}-{d:02d}T10:00",
                  f"I want thing{m:02d}x{d:02d} this year.")
            for m in range(1, 13) for d in (11, 21)]
    numbers = {e.node_id: e.number for e in ye.collect(ines, 2026)}
    model = Script(monkeypatch, {"wishes": [
        {"entry": numbers[n.id], "sentences": [n.get_content()],
         "about": []} for n in many]}, {"days": []}, draft(), verdict())
    make(app, ines)
    named = {int(m) for m in re.findall(
        r"thing(\d+)x", model.requests[1].split("</entries>")[1])}
    assert 1 in named and max(named) >= 10


def test_a_correction_goes_on_into_a_newer_version(
        app, ines, client, monkeypatch):
    """1: written under a version while the next one was being made."""
    old = made(app, ines, monkeypatch)
    new = made(app, ines, monkeypatch, draft(wanted=[
        {"wish": q(1, "I repair the kitchen radio."), "became": "open",
         "said": "In December you bought a part.",
         "shown_by": [q(6, "Bought a part for the kitchen radio.")]},
        {"wish": q(1, WISH), "became": "open", "said": "No key yet.",
         "shown_by": []}]), verdict(texts=texts(
             w1=SAID["w2"], w2=SAID["w1"])))

    def newest():
        return {p["lead"]["words"]: p for p in yp.shown(
            ines, fresh(new))["passages"] if p["part"] == "wanted"}
    ids = {p["id"]: w for w, p in newest().items()}
    answer = client.put(f"/api/year/reviews/{old.id}/passages/w1",
                        json={"own": "I have the key since May."})
    assert answer.status_code == 200
    review = answer.get_json()["review"]
    assert (review["id"], review["latest"]) == (old.id, False)
    now = newest()
    assert now[WISH]["own"] == "I have the key since May."
    assert now["I repair the kitchen radio."]["own"] is None
    assert {p["id"]: w for w, p in now.items()} == ids
    client.put(f"/api/year/reviews/{old.id}/passages/w1", json={"own": ""})
    assert newest()[WISH]["own"] is None
    client.put(f"/api/year/reviews/{old.id}/passages/n1", json={"out": True})
    assert [p["out"] for p in yp.shown(ines, fresh(new))["passages"]
            if p["part"] == "unnoticed"] == [True]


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
    ask("put", f"reviews/{first.id}/passages/n1", own="Wenzel let them in.")
    ask("post", "2026/start", 202)
    second = yp.newest(ines.id, 2026)
    Script(monkeypatch, draft(), verdict())
    assert task.make(second.id) == "done"
    ask("put", f"reviews/{first.id}/passages/w2", out=True)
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

    def put(passage, **body):
        answer = client.put(
            f"/api/year/reviews/{row.id}/passages/{passage}", json=body)
        assert answer.status_code == 200
    in_between(monkeypatch, "_sealed", lambda: put("w2", out=True))
    put("n1", own="Wenzel had let them in.")
    said = {p["id"]: (p["own"], p["out"])
            for p in yp.shown(ines, fresh(row))["passages"]}
    assert said["n1"] == ("Wenzel had let them in.", False)
    assert said["w2"] == (None, True)


def test_a_correction_made_while_the_new_version_is_saved_is_in_it(
        app, ines, monkeypatch):
    first = made(app, ines, monkeypatch)
    in_between(monkeypatch, "_sealed", lambda: yp.correct(
        ines, first.id, "n1", out=True))
    again = made(app, ines, monkeypatch)
    assert [p["out"] for p in yp.shown(ines, again)["passages"]
            if p["part"] == "unnoticed"] == [True]


@pytest.mark.parametrize("change,back", [
    ({"out": True}, {"out": False}), ({"own": "Mine."}, {"own": ""})])
@pytest.mark.parametrize("words", [WISH, DAY, "Had the kitchen radio"])
def test_what_is_put_back_while_a_version_is_made_is_in_it(
        app, ines, monkeypatch, words, change, back):
    """A wish, a find and what came back: taken out or corrected before
    the run, and as it was again before its end."""
    def about(row):
        return [(p["part"], p["said"], p["own"], p["out"], p["shown"])
                for p in yp.shown(ines, fresh(row))["passages"]
                if words in everything(p)]
    first = made(app, ines, monkeypatch)
    before = about(first)
    ids = [p["id"] for p in yp.shown(ines, first)["passages"]
           if words in everything(p)]
    assert ids
    for passage in ids:
        yp.correct(ines, first.id, passage, **change)

    def reads(_text):
        for passage in ids:
            yp.correct(ines, first.id, passage, **back)
        return verdict()
    Script(monkeypatch, draft(), reads)
    again = make(app, ines)
    assert again.state == "done" and about(again) == before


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
        answer = client.put(f"/api/year/reviews/{old.id}/passages/n1",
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
            ("put", f"reviews/{row.id}/passages/n1", {"out": True}),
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
    client.put(f"/api/year/reviews/{second.id}/passages/n1",
               json={"own": "Wenzel had let them in."})
    client.put(f"/api/year/reviews/{second.id}/passages/w2",
               json={"out": True})
    # The setting off: what is stored is still theirs.
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    _head, years = download(client)
    old, new = years.split("## 2026")[1:]
    assert old.startswith(", an earlier version")
    assert SAID["n1"] in old
    assert f'- 2026-01-03: "{WISH}"' in new
    assert f"Loore: Still open. {SAID['w1']}" in new
    assert "**The kitchen radio**" in new and SAID["r1"] in new
    # Their own words in the place of Loore's.
    assert "In your words: Wenzel had let them in." in new
    assert SAID["n1"] not in new
    # What they took out is named as on the page, without what was said.
    assert "### What you took out\n\n- I repair the kitchen radio." in new
    assert SAID["w2"] not in new
    assert "What shall the café be?" in new and "What shall" not in old
    # It goes to the person, never to a model.
    assert "# Your year" not in build_user_export_content(
        ines, filter_ai_usage=False)


@pytest.mark.parametrize("how", ["none", "deleted", "edited"])
def test_a_quote_whose_entry_is_closed_is_not_in_the_download(
        app, ines, client, monkeypatch, how):
    row = made(app, ines, monkeypatch)
    client.put(f"/api/year/reviews/{row.id}/passages/w1",
               json={"own": "I have the key since May."})
    close(DAY, how)
    close("Rain. Six people", how)
    _head, years = download(client)
    assert "it was already running" not in years.lower()
    assert "Six people" not in years and SAID["n1"] not in years
    assert "Something that stood here is gone" in years
    assert "What shall the café be?" not in years
    # Their own words stay, as on the page.
    assert "In your words: I have the key since May." in years


def test_what_is_not_finished_or_was_deleted_is_not_in_the_download(
        app, ines, client, monkeypatch):
    from backend.utils import user_purge
    made(app, ines, monkeypatch)
    secret = {"passages": [{
        "id": "w1", "part": "wanted", "lead": None, "shown": [],
        "said": None, "became": None, "name": None,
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
    client.put(f"/api/year/reviews/{row.id}/passages/n1",
               json={"own": "Wenzel had let them in."})
    for node in Node.query.filter_by(user_id=ines.id):
        node.deleted_at = datetime(2026, 12, 20)
    _db.session.commit()
    head, years = download(client)
    assert head.startswith("No threads found")
    assert "In your words: Wenzel had let them in." in years
    assert WISH not in years
