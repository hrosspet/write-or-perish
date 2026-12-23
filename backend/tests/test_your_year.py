"""Your year (YEAR_V1, A.232; docs/YOUR-YEAR.md): what is read, what code
keeps of a model's answer, what the page and the session show, and above
all what happens when an entry is deleted, set to None, set to Chat or
withheld a moment before. The model is a script; create_app() on sqlite."""
import json
import re
from dataclasses import replace
from datetime import datetime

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
        "question": {"text": "What shall the café be?", "rests_on": [5]},
        **changes}


SAID = {"w1": "No key yet.", "w2": "In December you bought a part.",
        "n1": "On 10 October it ran before you came.",
        "r1": "It has the wrong part."}


def texts(question=(5,), **changes):
    said = {**SAID, **changes}
    return [{"id": k, "said": v} for k, v in said.items()] + [
        {"id": "q1", "said": "What shall the café be?",
         "rests_on": list(question), "quotes": False, "names": False}]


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
    row = made(app, ines, monkeypatch, second=verdict(texts=[]))
    page = yp.shown(ines, row)
    assert parts(page) == [("wanted", "w1"), ("wanted", "w2")]
    for wish in page["passages"]:
        assert wish["lead"]["words"]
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
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 60)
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
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 100)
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
    monkeypatch.setattr(ym, "DIRECT_TOKENS", 60)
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
    {"quotes": True}, {"names": True}, {"names": None}, {"quotes": "no"}])
def test_a_question_with_a_quote_or_a_name_is_dropped(
        app, ines, monkeypatch, says):
    judged = verdict()
    judged["texts"][-1].update(says)
    row = made(app, ines, monkeypatch, second=judged)
    assert yp.content_of(row)["question"] is None


@pytest.mark.parametrize("text, quotes", [
    ("What shall the café be?", False),
    ("On 10 October it was running without you. What's next?", False),
    ('You "came late". What is next?', True),
    ("You wrote ‘came late’. What is next?", True),
    ("Your sister's 'what for' stays open. What do you say?", True),
    ("The hall: somebody had found the extension cord. What now?", True)])
def test_code_looks_for_quotes_in_the_question(app, ines, text, quotes):
    assert ym._quotes_an_entry(text, ye.collect(ines, 2026)) is quotes


# ── The session opens with the question ─────────────────────────────────

GENERAL = "What do you want in 2027?"


def opened(app, ines, monkeypatch):
    """A year whose session has begun: (the row, its first message)."""
    row = made(app, ines, monkeypatch)
    first = yp.make_session(row, ines, "text")
    assert first.get_content() == "What shall the café be?"
    assert first.get_content() == yp.shown(ines, row)["question"]
    return row, first


def now_says(node):
    return _db.session.get(Node, node.id, populate_existing=True
                           ).get_content()


@pytest.mark.parametrize("how", ["deleted", "none", "edited"])
@pytest.mark.parametrize("who", ["daily", "thread", "session", "speech"])
def test_the_first_message_goes_with_its_entry(
        app, ines, client, monkeypatch, how, who):
    row, first = opened(app, ines, monkeypatch)
    first.audio_tts_url = "/media/speech.mp3"
    _db.session.commit()

    def look():
        if who == "daily":
            assert yp.forget_deleted()[1] == 0
        elif who == "thread":
            shown = client.get(f"/api/nodes/{first.id}").get_json()
            assert shown["content"] == now_says(first)
        elif who == "session":
            client.post(f"/api/year/reviews/{row.id}/session",
                        json={"mode": "text"})
        else:
            yp.settle_session(message_id=first.id)
    look()
    assert now_says(first) == "What shall the café be?"
    close(DAY, how)
    look()
    assert now_says(first) == GENERAL
    assert first.audio_tts_url is None
    assert fresh(row).opening_node_id is None
    from backend.models import NodeVersion
    assert NodeVersion.query.filter_by(node_id=first.id).count() == 0


def test_a_first_message_the_person_edited_stays(
        app, ines, client, monkeypatch):
    row, first = opened(app, ines, monkeypatch)
    assert client.put(f"/api/nodes/{first.id}", json={
        "content": "What shall the café be without me?"}).status_code == 200
    close(DAY, "none")
    assert yp.forget_deleted()[1] == 0
    assert now_says(first) == "What shall the café be without me?"


def test_the_first_message_is_general_once_the_year_is_deleted(
        app, ines, client, monkeypatch):
    _row, first = opened(app, ines, monkeypatch)
    assert client.delete("/api/year/2026").status_code == 200
    assert now_says(first) == GENERAL


def test_the_daily_look_opens_no_year_that_nothing_happened_to(
        app, ines, monkeypatch):
    opened(app, ines, monkeypatch)
    monkeypatch.setattr(yp, "content_of", None)
    assert yp.forget_deleted() == (0, 0)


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
    with pytest.raises(yp.NotLatest):
        yp.correct(ines, row.id, "n1", own="x")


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


# ── Routes, Home, the session ───────────────────────────────────────────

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


def test_off_means_404_and_no_field(app, ines, client, monkeypatch):
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    for verb, path in (("get", "/api/year"), ("get", "/api/year/2026"),
                       ("post", "/api/year/2026/start"),
                       ("delete", "/api/year/2026"),
                       ("put", "/api/year/line")):
        assert getattr(client, verb)(path, json={}).status_code == 404
    assert yp.user_fields(ines) == {}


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


@pytest.mark.parametrize("now, shows", [
    (datetime(2026, 12, 25, 12), False), (datetime(2026, 12, 26, 12), True),
    (datetime(2027, 1, 15, 12), True), (datetime(2027, 1, 16, 12), False)])
def test_homes_line_has_its_days(app, ines, now, shows):
    line = yp.user_fields(ines, now)["year_line"]
    assert line == ({"year": 2026, "made": False} if shows else None)


def test_a_closed_line_stays_closed(app, ines, client):
    client.put("/api/year/line", json={"closed": True})
    _db.session.refresh(ines)
    now = datetime(2027, 12, 27, 12)
    assert yp.user_fields(ines, now)["year_line"] is None
    client.put("/api/year/line", json={"closed": False})
    _db.session.refresh(ines)
    assert ines.year_line_closed_at is None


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
    assert yp.user_fields(user, datetime(2026, 12, 28, 12)
                          )["year_line"] is None


def test_the_year_can_be_deleted_and_the_entries_stay(
        app, ines, client, monkeypatch):
    made(app, ines, monkeypatch)
    before = Node.query.count()
    page = client.delete("/api/year/2026").get_json()
    assert page["review"] is None and YearReview.query.count() == 0
    assert Node.query.count() == before
