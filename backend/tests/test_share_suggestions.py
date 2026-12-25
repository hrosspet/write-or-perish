"""Share suggestions on the server (utils/share_looks.py, routes/
share_suggestions.py, the draft's second step in routes/share.py): what is
read and what is in a request, what ends a look, what is kept, and who can
do what with it. The model is a stand-in; what it is asked is looked at.
"""
import json
import re
from datetime import datetime, timedelta

import pytest

from backend.models import (
    APICostLog, Node, ShareDraft, ShareLook, ShareSuggestion, User,
)
from backend.tests.test_payments_gate import (  # noqa: F401 - fixture
    _client as _client_of, _db, real_app,
)
from backend.utils import share_finding as finding
from backend.utils import share_looks as looks

BOARD = ("One person writes the names on a board, and nobody sits down "
         "before their name is called.")
CAFE = ("Third Saturday of the café. Thomas let everybody in at once and "
        f"the queue was long. {BOARD}")
TOOLS = ("We lay the tools out the evening before. It takes twenty minutes. "
         "In the morning it took an hour, because everybody asked me where "
         "things are.")
TEXT = ("One person writes the names on a board, one after the other. "
        "Nobody sits down before their name is called. That ends the queue "
        "at the tables.\n\nLay the tools out the evening before. It takes "
        "twenty minutes, and in the morning it takes an hour.")


class Model:
    """Stands in for every model: finds one thing in each window, chooses
    it, writes TEXT about it, and finds nothing wrong with it."""

    def __init__(self):
        self.calls, self.during, self.text = [], None, TEXT
        self.nothing, self.answers = "", {}

    def __call__(self, model_id, messages, keys, **options):
        name = options["output_schema_name"]
        self.calls.append({"model": model_id, "name": name, "keys": keys,
                           "user": messages[1]["content"], **options})
        if self.during:
            self.during(name)
        answer = self.answers.get(name) or getattr(self, name)(
            messages[1]["content"])
        return {"content": answer if isinstance(answer, str)
                else json.dumps(answer), "input_tokens": 1000,
                "output_tokens": 100, "total_tokens": 1100}

    def sent(self, name=None):
        return "\n".join(c["user"] for c in self.calls
                         if name in (None, c["name"]))

    def share_things(self, sent):
        numbers = [int(n) for n in re.findall(r'<entry n="(\d+)"', sent)]
        return {"things": [{"what": "How a Saturday starts", "who": "A host",
                            "entries": numbers, "known_from": "done",
                            "use": 5}]}

    def share_choice(self, sent):
        return {"picks": [{"things": [1], "what": "How it starts",
                           "who": "A host", "helps": 5, "rare": 4, "own": 5,
                           "clean": 4, "close_to": ""}]}

    def share_text(self, sent):
        passage = BOARD if BOARD in sent else "tools out the evening before"
        return {"names": ["Thomas"] if "Thomas" in sent else [],
                "stays": [], "own": [], "nothing": self.nothing,
                "title": "" if self.nothing else "How a Saturday starts",
                "text": "" if self.nothing else self.text,
                "for_whom": "Somebody who starts one.", "why": "It is rare.",
                "used": [{"e": 1, "words": passage}]}

    def share_check(self, sent):
        text = sent.split("# The entries it was made from")[0]
        numbers = re.findall(r"^(\d+)\. \"", text, re.M)
        return {"names": [], "together": [], "checked": [
            {"n": int(n), "e": 1, "words": "", "shows": "nothing",
             "why": "fine", "instead": ""} for n in numbers]}


@pytest.fixture
def app(real_app):  # noqa: F811
    real_app.config.update(
        SHARE_V1=True, SHARE_SUGGEST_V1=True, SHARE_SUGGEST_FOR_ALL=True,
        SHARE_SUGGEST_USER_IDS=set(), PAYMENTS_ENABLED=False,
        ANTHROPIC_API_KEY="one-key", OPENAI_API_KEY="one-key",
        ANTHROPIC_API_KEY_CHAT="chat-key", OPENAI_API_KEY_CHAT="chat-key",
        ANTHROPIC_API_KEY_TRAIN="train-key", OPENAI_API_KEY_TRAIN="train-key")
    return real_app


@pytest.fixture
def model(monkeypatch):
    stand_in = Model()
    monkeypatch.setattr(looks, "_call_model", stand_in)
    return stand_in


@pytest.fixture
def queued(monkeypatch):
    """The ids of the looks that were queued."""
    ids = []
    import sys
    from types import SimpleNamespace
    monkeypatch.setitem(
        sys.modules, "backend.tasks.share_suggestions",
        SimpleNamespace(look=SimpleNamespace(delay=ids.append)))
    return ids


@pytest.fixture
def ines(app):
    user = User(username="ines", approved=True, default_ai_usage="chat",
                preferred_model="claude-opus-5.5",
                accepted_terms_at=datetime.utcnow(),
                accepted_terms_version="x")
    _db.session.add(user)
    _db.session.commit()
    return user


def _client(app, name):
    return _client_of(app, User.query.filter_by(username=name).one())


def entry(user, text=CAFE, days=10, **changes):
    node = Node(**{"user_id": user.id, "human_owner_id": user.id,
                   "node_type": "user", "privacy_level": "private",
                   "ai_usage": "chat", "token_count": len(text) // 4,
                   "created_at": datetime.utcnow() - timedelta(days=days),
                   **changes})
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def run(user, node_id=None, everything=False):
    now = datetime.utcnow()
    look = ShareLook(user_id=user.id, node_id=node_id, state="queued",
                     everything=everything, started_at=now, heartbeat_at=now)
    _db.session.add(look)
    _db.session.commit()
    try:
        looks.run_look(look.id)
    except looks.Gone:
        pass
    _db.session.expire_all()
    return _db.session.get(ShareLook, look.id)


def only():
    return ShareSuggestion.query.one()


# ── Off, and whose it is ────────────────────────────────────────────────

ROUTES = [("get", ""), ("post", "/looks"), ("post", "/looks/1/stop"),
          ("get", "/looks/1"),
          ("get", "/put-away"), ("get", "/1"), ("put", "/1/text"),
          ("post", "/1/keep"), ("post", "/1/put-away"),
          ("post", "/1/bring-back")]


@pytest.mark.parametrize("off", [
    {"SHARE_SUGGEST_V1": False}, {"SHARE_V1": False},
    {"SHARE_SUGGEST_FOR_ALL": False}])
def test_nothing_is_there_while_it_is_off(app, ines, off, queued):
    app.config.update(off)
    client = _client(app, "ines")
    for method, path in ROUTES:
        got = getattr(client, method)(f"/api/share-suggestions{path}",
                                      json={} if method != "get" else None)
        assert got.status_code == 404, path
        assert got.get_json() == {"error": "Not found"}
    me = client.get("/api/dashboard/")
    assert me.get_json()["user"].get(
        "share_suggest_available") in (None, False)
    if "SHARE_SUGGEST_FOR_ALL" not in off:
        assert "share_suggest_available" not in me.get_data(as_text=True)
    # Private drafts need public sharing then, as before.
    assert client.get("/api/share").status_code == 404
    assert queued == []


def test_who_has_it(app, ines):
    app.config["SHARE_SUGGEST_FOR_ALL"] = False
    assert not looks.suggestions_available(ines)
    app.config["SHARE_SUGGEST_USER_IDS"] = {ines.id}
    assert looks.suggestions_available(ines)
    me = _client(app, "ines").get("/api/dashboard/").get_json()
    assert me["user"]["share_suggest_available"] is True


def test_a_suggestion_is_its_owners_alone(app, ines, model, queued):
    entry(ines)
    run(ines)
    other = User(username="other", approved=True, default_ai_usage="chat",
                 is_admin=True, accepted_terms_at=datetime.utcnow(),
                 accepted_terms_version="x")
    _db.session.add(other)
    _db.session.commit()
    s, look = only().id, ShareLook.query.one().id
    client = _client(app, "other")
    for method, path in [("get", f"/{s}"), ("put", f"/{s}/text"),
                         ("post", f"/{s}/keep"), ("post", f"/{s}/put-away"),
                         ("post", f"/{s}/bring-back"),
                         ("post", f"/looks/{look}/stop")]:
        got = getattr(client, method)(
            f"/api/share-suggestions{path}",
            **({} if method == "get" else {"json": {"text": "x"}}))
        assert got.status_code == 404, path
    assert client.get("/api/share-suggestions").get_json()[
        "suggestions"] == []


# ── What is read ────────────────────────────────────────────────────────

def test_only_the_persons_own_private_writing_is_read(app, ines, model):
    other = User(username="other", approved=True)
    _db.session.add(other)
    _db.session.commit()
    read = entry(ines)
    reply = entry(ines, "SECRET-REPLY", user_id=other.id, node_type="llm",
                  llm_model="claude-opus-5.5")
    answer = entry(ines, "MY-ANSWER to Loore", parent_id=reply.id)
    theirs = entry(ines, "SECRET-THEIRS", user_id=other.id,
                   human_owner_id=other.id)
    notes = entry(ines, "MY-NOTES from a file", origin="markdown",
                  provenance="archive_upload")
    left_out = [
        entry(ines, "SECRET-NONE", ai_usage="none"),
        entry(ines, "SECRET-PUBLIC", privacy_level="public"),
        entry(ines, "SECRET-CIRCLE", privacy_level="circles"),
        entry(ines, "SECRET-DELETED", deleted_at=datetime.utcnow()),
        entry(ines, "SECRET-PROMPT", prompt_key="voice"),
        entry(ines, "SECRET-TWEET", origin="twitter"),
        entry(ines, "SECRET-CHATGPT", origin="chatgpt"),
        entry(ines, "SECRET-PDF", origin="pdf"),
        entry(ines, "SECRET-PREFILL", provenance="prefill_ca"),
        entry(ines, "SECRET-IN-THEIR-THREAD", parent_id=theirs.id),
        entry(ines, "SECRET-OLD", days=400)]
    entry(ines, "Look at {quote:%d} and {quote_ext:9}." % left_out[0].id)
    assert looks.counts(ines.id, False) == (4, 1)
    assert looks.counts(ines.id, True)[0] == 5
    look = run(ines)
    assert look.state == "done", look.error
    assert (look.entries_total, look.entries_none) == (4, 1)
    assert "SECRET" not in model.sent()
    assert "{quote" not in model.sent()
    for text in (BOARD, "MY-ANSWER", "MY-NOTES"):
        assert text in model.sent("share_things")
    assert {read.id, answer.id, notes.id} < set(only().source_ids())
    model.calls.clear()
    run(ines, everything=True)
    assert "SECRET-OLD" in model.sent("share_things")


def test_tweets_of_a_prefill_stay_out_whatever_the_origins(
        app, ines, model, monkeypatch):
    monkeypatch.setattr(looks, "ORIGINS", ("twitter",))
    ines.prefill_consent = "no"
    _db.session.commit()
    entry(ines)
    entry(ines, "SECRET", origin="twitter", provenance="prefill_x")
    run(ines)
    assert "SECRET" not in model.sent()
    assert any("provenance" in str(c) and "NOT IN" in str(c)
               for c in looks.own_writing(ines.id))


def test_the_newest_are_read_when_there_is_too_much(app, ines, model,
                                                    monkeypatch):
    monkeypatch.setattr(looks, "LOOK_TOKENS", 100)
    entry(ines, "OLD " * 60, days=30)
    entry(ines, CAFE, days=5)
    look = run(ines)
    assert look.entries_total == 1 and "OLD" not in model.sent()
    assert look.read_from == (datetime.utcnow() - timedelta(days=5)).date()


@pytest.mark.parametrize("usage", ["chat", "train"])
def test_never_the_training_key(app, ines, model, usage):
    entry(ines, ai_usage=usage)
    run(ines)
    assert [c["name"] for c in model.calls] == [
        "share_things", "share_choice", "share_text", "share_check"]
    assert {c["keys"]["anthropic"] for c in model.calls} == {"chat-key"}


@pytest.mark.parametrize("own,small", [
    ("claude-opus-5.5", "claude-haiku-5.5"), ("gpt-6.2-astra", "gpt-6-luna")])
def test_the_persons_own_provider(app, ines, model, own, small):
    ines.preferred_model = own
    _db.session.commit()
    entry(ines)
    run(ines)
    assert [c["model"] for c in model.calls] == [small, own, own, own]


def test_no_key_of_their_provider_no_look(app, ines, model, queued):
    app.config.update(ANTHROPIC_API_KEY=None, ANTHROPIC_API_KEY_CHAT=None)
    entry(ines)
    got = _client(app, "ines").post("/api/share-suggestions/looks", json={})
    assert got.status_code == 409 and got.get_json()["error"] == \
        looks.NO_MODEL
    assert run(ines).state == "failed" and model.calls == []


def test_the_small_model_reads_at_its_normal_effort(app, ines, model):
    """At the lowest effort the real one missed the entry that held half
    of a text four times of four, at its normal effort never in six; what
    it does not name, nobody reads again."""
    entry(ines)
    assert run(ines).found == 1
    read = model.calls[0]
    assert read["name"] == "share_things"
    assert read.get("effort") is None
    # Thinking is spent from the same cap as the answer.
    assert read["max_tokens"] >= finding.READ_TOKENS + 10_000


# ── Asked again before every request ────────────────────────────────────

@pytest.mark.parametrize("change", [
    {"ai_usage": "none"}, {"deleted_at": datetime(2026, 1, 1)},
    {"privacy_level": "public"}, {"content": "changed"}])
@pytest.mark.parametrize("after", ["share_things", "share_choice",
                                   "share_text", "share_check"])
def test_an_entry_that_changes_is_in_no_request_after_it(
        app, ines, model, change, after):
    node = entry(ines, "Only this one.", days=20)
    entry(ines)

    def during(name):
        if name == after and not any(
                c["name"] == after for c in model.calls[:-1]):
            with app.app_context():
                Node.query.filter_by(id=node.id).update(change)
                _db.session.commit()
    model.during = during
    look = run(ines)
    first = next(i for i, c in enumerate(model.calls) if c["name"] == after)
    assert "Only this one." in model.sent("share_things")
    for call in model.calls[first + 1:]:
        assert "Only this one." not in call["user"], call["name"]
    # What rests on it is not written, not checked and not stored.
    assert ShareSuggestion.query.count() == 0
    assert look.state == "done" and look.found == 0


@pytest.mark.parametrize("change", [
    {"default_ai_usage": "none"}, {"preferred_model": "gpt-6.2-astra"}])
def test_a_setting_that_changes_ends_the_look(app, ines, model, change):
    entry(ines)

    def during(name):
        if name == "share_choice":
            with app.app_context():
                User.query.filter_by(id=ines.id).update(change)
                _db.session.commit()
    model.during = during
    look = run(ines)
    assert [c["name"] for c in model.calls] == ["share_things",
                                                "share_choice"]
    assert look.state == "failed"
    assert look.error in (looks.AI_OFF, looks.PROVIDER_CHANGED)
    # What was spent is on the account all the same.
    assert APICostLog.query.filter_by(user_id=ines.id).count() == 2


def test_stop(app, ines, model):
    entry(ines)

    def during(name):
        if name == "share_things":
            with app.app_context():
                user = _db.session.get(User, ines.id)
                looks.stop_look(user, ShareLook.query.one().id)
    model.during = during
    look = run(ines)
    assert look.state == "stopped" and len(model.calls) == 1
    assert ShareSuggestion.query.count() == 0


@pytest.mark.parametrize("step,sent", [
    ("share_things", ["share_things"]),
    ("share_text", ["share_things", "share_choice", "share_text"])])
def test_the_limit_is_asked_before_every_request(
        app, ines, model, monkeypatch, step, sent):
    from backend.utils import spend
    entry(ines)
    reached = []
    monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: bool(reached))
    model.during = lambda name: reached.append(name) if name == step else None
    look = run(ines)
    assert [c["name"] for c in model.calls] == sent
    assert look.state == "failed"
    assert look.error == looks.refusal(ines)[1]
    assert ShareSuggestion.query.count() == 0


def test_what_a_request_cost_is_written_before_the_next(app, ines, model):
    entry(ines)
    seen = []
    model.during = lambda name: seen.append(APICostLog.query.count())
    run(ines)
    assert seen == [0, 1, 2, 3]
    assert {row.request_ref for row in APICostLog.query} == {
        f"share_look:{ShareLook.query.one().id}"}


def test_a_cost_that_could_not_be_written_is_written_later(
        app, ines, model, monkeypatch):
    entry(ines)
    real, tried = _db.session.commit, []

    def commit():
        if any(isinstance(x, APICostLog) for x in _db.session.new):
            tried.append(1)
            if len(tried) == 1:
                raise RuntimeError("no database")
        return real()
    monkeypatch.setattr(_db.session, "commit", commit)
    assert run(ines).state == "done"
    assert APICostLog.query.count() == len(model.calls) == 4


def test_a_text_that_cannot_be_checked_is_not_shown(app, ines, model):
    entry(ines)
    model.answers["share_check"] = "no answer"
    look = run(ines)
    assert (look.state, look.found, look.unread) == ("done", 0, 1)
    assert ShareSuggestion.query.count() == 0


def test_nothing_of_the_text_is_logged(app, ines, model, caplog):
    entry(ines)

    def during(name):
        raise RuntimeError(CAFE)
    model.during = during
    look = run(ines)
    assert look.state == "failed"
    assert "Thomas" not in caplog.text and "Thomas" not in look.error


# ── Starting ────────────────────────────────────────────────────────────

def test_the_page_asks_how_far_it_is(app, ines, model):
    entry(ines)
    look = run(ines)
    other = User(username="other", approved=True)
    _db.session.add(other)
    _db.session.commit()
    path = f"/api/share-suggestions/looks/{look.id}"
    got = _client(app, "ines").get(path).get_json()
    assert (got["state"], got["found"]) == ("done", 1)
    assert _client(app, "other").get(path).status_code == 404


def test_one_look_at_a_time(app, ines, queued):
    entry(ines)
    client = _client(app, "ines")
    first = client.post("/api/share-suggestions/looks", json={})
    assert first.status_code == 202 and queued == [first.get_json()["id"]]
    again = client.post("/api/share-suggestions/looks", json={})
    assert again.status_code == 409 and again.get_json()["error"] == \
        looks.RUNNING
    look = ShareLook.query.one()
    look.heartbeat_at = datetime.utcnow() - timedelta(hours=3)
    _db.session.commit()
    page = client.get("/api/share-suggestions").get_json()
    assert page["look"]["state"] == "failed"
    assert client.post("/api/share-suggestions/looks",
                       json={"everything": True}).status_code == 202


@pytest.mark.parametrize("changes,sentence", [
    ({"ai_usage": "none"}, looks.ENTRY_NONE),
    ({"privacy_level": "public"}, looks.ENTRY_NOT_PRIVATE),
    ({"origin": "twitter"}, looks.ENTRY_NOT_YOURS),
    ({"deleted_at": datetime(2026, 1, 1)}, looks.ENTRY_GONE)])
def test_why_one_entry_is_not_read(app, ines, queued, changes, sentence):
    node = entry(ines, **changes)
    got = _client(app, "ines").post("/api/share-suggestions/looks",
                                    json={"node_id": node.id})
    assert got.get_json()["error"] == sentence
    assert got.status_code in (404, 409) and queued == []


def test_nothing_to_read(app, ines, queued):
    got = _client(app, "ines").post("/api/share-suggestions/looks", json={})
    assert got.get_json()["error"] == looks.NOTHING_TO_READ


def test_one_entry(app, ines, model):
    entry(ines, "Another entry.")
    node = entry(ines)
    look = run(ines, node.id)
    assert [c["name"] for c in model.calls] == ["share_text", "share_check"]
    assert "Another entry." not in model.sent()
    assert look.found == 1 and only().source_ids() == [node.id]


def test_nothing_in_one_entry_says_why(app, ines, model):
    node = entry(ines)
    model.nothing = "It is about somebody else."
    look = run(ines, node.id)
    assert look.found == 0
    assert looks.look_json(look)["note"] == "It is about somebody else."


# ── What was found ──────────────────────────────────────────────────────

def test_the_page_of_a_suggestion(app, ines, model):
    node = entry(ines)
    entry(ines, TOOLS, days=5)
    run(ines)
    client = _client(app, "ines")
    page = client.get("/api/share-suggestions").get_json()
    card, = page["suggestions"]
    assert card["title"] == "How a Saturday starts"
    got = client.get(f"/api/share-suggestions/{card['id']}").get_json()
    assert got["piece"] == f"# How a Saturday starts\n\n{TEXT}"
    assert got["names"] == ["Thomas"]
    assert got["look_over"] == {"names": [], "maybe": [], "contact": False,
                                "marked": False}
    first = got["sources"][0]
    assert first["id"] == node.id and first["used"] is True
    assert "".join(s["text"] for s in first["segments"]) == CAFE
    assert {"text": "Thomas", "kind": "stays", "why": "person"} \
        in first["segments"]
    # The other entry too: "used" is looked up in the text, not taken from
    # the model's list.
    assert got["sources"][1]["used"] is True


def test_the_persons_edit_wins_and_a_name_in_it_is_said(app, ines, model):
    entry(ines)
    run(ines)
    client, s = _client(app, "ines"), only().id
    got = client.put(f"/api/share-suggestions/{s}/text",
                     json={"text": "# Mine\n\nThomas has a board."})
    got = got.get_json()
    assert got["title"] == "Mine"
    assert got["look_over"] == {"names": ["Thomas"], "maybe": [],
                                "contact": False, "marked": False}
    assert client.put(f"/api/share-suggestions/{s}/text",
                      json={"text": " "}).status_code == 400
    kept = client.post(f"/api/share-suggestions/{s}/keep").get_json()
    again = client.post(f"/api/share-suggestions/{s}/keep").get_json()
    assert kept == again
    draft = _db.session.get(ShareDraft, kept["share_draft_id"])
    assert draft.get_content() == "# Mine\n\nThomas has a board."
    assert (draft.status, draft.public_node_id) == ("draft", None)


@pytest.mark.parametrize("own,sentence", [
    ([], None), (["illness"], "This is about your own illness."),
    (["money"], "This is about your own money trouble."),
    (["love", "money"], "This is about your own love and your own money "
                        "trouble.")])
def test_a_text_about_the_persons_own_trouble_says_so(own, sentence):
    assert looks.own_sentence(own) == sentence


def test_the_entries_beside_it_follow_the_persons_change(app, ines, model):
    """What is underlined, what is said of a marked place, and a name that
    is also a word."""
    entry(ines, f"{CAFE} Frank has the key.")
    model.answers["share_text"] = {
        **model.share_text(CAFE), "names": ["Thomas", "Frank"],
        "stays": [{"e": 1, "words": "the queue was long", "why": "anger"}]}
    run(ines)
    client, s = _client(app, "ines"), only().id

    def beside(got):
        cut = got["sources"][0]["segments"]
        return ([x["text"] for x in cut if x["kind"] == "used"],
                [x["text"] for x in cut if x.get("in_text")],
                got["sources"][0]["used"], got["look_over"]["marked"])
    got = client.get(f"/api/share-suggestions/{s}").get_json()
    assert beside(got) == (
        ["One person writes the names on a board,",
         "nobody sits down before their name is called."], [], True, False)
    for text, expected in (
            ("Mine.", ([], [], False, False)),
            ("At noon the queue was long.",
             ([], ["the queue was long"], True, True))):
        got = client.put(f"/api/share-suggestions/{s}/text",
                         json={"text": text}).get_json()
        assert beside(got) == expected
        assert beside(client.get(
            f"/api/share-suggestions/{s}").get_json()) == expected
    got = client.put(f"/api/share-suggestions/{s}/text",
                     json={"text": "Frank can open it."}).get_json()
    assert got["look_over"]["names"] == []
    assert got["look_over"]["maybe"] == ["Frank"]


def test_what_was_put_away_stays_away_after_many_others(app, ines, model):
    entry(ines)
    other = entry(ines, TOOLS, days=300, ai_usage="none")
    run(ines)
    looks.move(ines, only().id, "put_away")
    other.ai_usage = "chat"
    for n in range(looks.MAX_BEFORE + 5):
        s = ShareSuggestion(user_id=ines.id, position=1, state="put_away",
                            sources=json.dumps([other.id]))
        s.set_content({"title": f"Number {n}.", "piece": "x", "used": [
            {"id": other.id, "words": "It takes twenty minutes."}]})
        _db.session.add(s)
    _db.session.commit()
    before = ShareSuggestion.query.count()
    model.calls.clear()
    assert run(ines).found == 0
    assert ShareSuggestion.query.count() == before
    # The request is told the newest ones.
    asked = model.sent("share_choice")
    assert asked.count("Number ") == looks.MAX_BEFORE
    assert f"Number {looks.MAX_BEFORE + 4}." in asked


def test_put_away_is_never_proposed_again(app, ines, model):
    node = entry(ines)
    run(ines)
    client, s = _client(app, "ines"), only().id
    assert client.post(
        f"/api/share-suggestions/{s}/put-away").status_code == 200
    page = client.get("/api/share-suggestions").get_json()
    assert page["suggestions"] == [] and page["has_put_away"] is True
    model.calls.clear()
    # The models propose it all the same: the rule keeps it away.
    look = run(ines)
    assert look.found == 0 and ShareSuggestion.query.count() == 1
    assert "How a Saturday starts" in model.sent("share_choice")
    look = run(ines, node.id)
    assert look.found == 0
    assert looks.look_json(look)["note"] == looks.ENTRY_PUT_AWAY
    assert "did not want these" in model.sent("share_text")
    client.post(f"/api/share-suggestions/{s}/bring-back")
    assert len(client.get("/api/share-suggestions").get_json()[
        "suggestions"]) == 1


@pytest.mark.parametrize("change", [
    {"ai_usage": "none"}, {"deleted_at": datetime(2026, 1, 1)}])
def test_what_rests_on_a_gone_entry_goes(app, ines, model, change):
    first, second = entry(ines), entry(ines, TOOLS, days=5)
    run(ines)
    s = only()
    data = s.get_content()
    data["used"] += [{"id": second.id, "words": "It takes twenty minutes."}]
    s.set_content(data)
    _db.session.commit()
    client = _client(app, "ines")
    client.post(f"/api/share-suggestions/{s.id}/put-away")
    Node.query.filter_by(id=first.id).update(change)
    _db.session.commit()
    assert client.get("/api/share-suggestions/put-away").get_json() == {
        "suggestions": []}
    # Only the places in what is left stay, against proposing it again.
    left = only()
    assert left.get_content() == {"gone": [first.id], "used": [
        {"id": second.id, "words": "It takes twenty minutes."}]}
    assert set(left.source_ids()) == {first.id, second.id}
    model.calls.clear()
    run(ines)
    assert "# Put away" not in model.sent("share_choice")
    ShareSuggestion.query.filter_by(state="put_away").delete()
    _db.session.commit()
    assert len(looks.found(ines.id)) == 1
    Node.query.filter_by(id=second.id).update(change)
    _db.session.commit()
    assert client.get(
        f"/api/share-suggestions/{only().id}").status_code == 404
    assert ShareSuggestion.query.count() == 0


def test_a_draft_stays_when_an_entry_goes(app, ines, model):
    node = entry(ines)
    run(ines)
    draft = looks.keep(ines, only().id)
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    got = looks.suggestion_json(ines, only().id)
    assert got["sources"] == [] and got["names"] == []
    assert got["sources_gone"] == 1
    assert got["piece"] == draft.get_content()


def everything_stored():
    """Every word the rows of this feature hold."""
    return json.dumps([s.get_content() for s in ShareSuggestion.query]
                      + [d.get_content() for d in ShareDraft.query]
                      + [x.get_note() for x in ShareLook.query])


GONE = [{"ai_usage": "none"}, {"deleted_at": datetime(2026, 1, 1)}]


@pytest.mark.parametrize("change", GONE)
def test_one_of_two_entries_gone_counts_for_the_whole(
        app, ines, model, change):
    """The entries are never forgotten one by one: what is left of a kept
    suggestion is not taken for one made from the other entry alone."""
    first = entry(ines, ai_usage="train")
    second = entry(ines, TOOLS, days=5, ai_usage="train")
    run(ines)
    s = only()
    assert set(s.source_ids()) == {first.id, second.id}
    draft = looks.keep(ines, s.id)
    assert draft.max_ai_usage == "train"
    Node.query.filter_by(id=first.id).update(change)
    _db.session.commit()
    looks.tidy(ines.id)
    looks.tidy(ines.id)     # it stays so, however often one looks
    assert set(only().source_ids()) == {first.id, second.id}
    assert draft.max_ai_usage == "chat"
    assert Node.query.filter_by(id=second.id).one().ai_usage == "train"
    # Its title and for whom are in no request, for a new look or of the
    # entry that is left.
    model.calls.clear()
    entry(ines, "Another evening, another list of tools to put out.")
    run(ines)
    run(ines, second.id)
    assert "Somebody who starts one." not in "".join(
        model.sent(name) for name in ("share_choice", "share_text"))
    # Also when the entry is back at Train later.
    Node.query.filter_by(id=first.id).update(
        {"ai_usage": "train", "deleted_at": None})
    _db.session.commit()
    assert looks.ai_usage_for(draft, "train") == "chat"


@pytest.mark.parametrize("change", GONE)
@pytest.mark.parametrize("entries_first", [True, False])
def test_draft_and_entries_deleted_leave_no_word(
        app, ines, model, change, entries_first):
    entry(ines), entry(ines, TOOLS, days=5)
    run(ines)
    draft = looks.keep(ines, only().id)
    client = _client(app, "ines")

    def entries_go():
        Node.query.filter_by(user_id=ines.id).update(change)
        _db.session.commit()

    def draft_goes():
        assert client.delete(f"/api/share/{draft.id}").status_code == 200

    steps = [entries_go, draft_goes]
    for step in steps if entries_first else steps[::-1]:
        step()
    client.get("/api/share-suggestions")
    assert ShareSuggestion.query.count() == ShareDraft.query.count() == 0
    assert everything_stored() == "[null]"


def test_a_deleted_draft_leaves_only_what_keeps_it_away(app, ines, model):
    node = entry(ines)
    run(ines)
    draft = looks.keep(ines, only().id)
    # Kept, the text is in the draft and nowhere else.
    assert "piece" not in only().get_content()
    client = _client(app, "ines")
    client.delete(f"/api/share/{draft.id}")
    left = only()
    assert left.get_content() == {
        "gone": [], "used": [{"id": node.id, "words": BOARD}]}
    page = client.get("/api/share-suggestions").get_json()
    assert (page["suggestions"], page["has_put_away"]) == ([], False)
    assert run(ines).found == 0 and ShareSuggestion.query.count() == 1


def test_what_loore_said_about_an_entry_goes_with_it(app, ines, model):
    from backend.tasks.node_cleanup import _forget_suggestions
    model.nothing = "It is all about the list."
    node = entry(ines)
    look = run(ines, node.id)
    assert look.get_note() == "It is all about the list."
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    _forget_suggestions()
    assert _db.session.get(ShareLook, look.id).note is None


# ── Who gets it ─────────────────────────────────────────────────────────

def kept(app, ines, model, **changes):
    entry(ines, **changes)
    run(ines)
    return looks.keep(ines, only().id)


def test_a_draft_without_public_sharing_is_private(app, ines, model):
    draft = kept(app, ines, model)
    client = _client(app, "ines")
    got = client.get("/api/share").get_json()
    assert [s["id"] for s in got["shares"]] == [draft.id]
    assert (got["can_publish"], got["can_give_to_people"]) == (False, False)
    assert got["shares"][0]["suggestion_id"] == only().id
    assert client.patch(f"/api/share/{draft.id}",
                        json={"content": "Mine."}).status_code == 200
    # Or on the suggestion's own page: the same text.
    assert client.put(f"/api/share-suggestions/{only().id}/text",
                      json={"text": "Mine too."}).status_code == 200
    _db.session.refresh(draft)
    assert draft.get_content() == "Mine too."
    assert client.post(f"/api/share/{draft.id}/publish").status_code == 404
    got = client.post(f"/api/share/{draft.id}/give",
                      json={"usernames": "other"})
    assert got.status_code == 409 and Node.query.filter(
        Node.privacy_level != "private").count() == 0
    assert client.delete(f"/api/share/{draft.id}").status_code == 200
    assert only().share_draft_id is None


@pytest.mark.parametrize("default,usage,later,published", [
    ("train", "train", "train", "train"), ("train", "chat", "chat", "chat"),
    ("train", "train", "chat", "chat"), ("none", "train", "train", "none"),
    ("chat", "train", "train", "chat")])
def test_a_text_from_chat_entries_is_chat_at_most(
        app, ines, model, default, usage, later, published):
    draft = kept(app, ines, model, ai_usage=usage)
    ines.public_sharing_enabled, ines.default_ai_usage = True, default
    Node.query.filter_by(user_id=ines.id).update({"ai_usage": later})
    _db.session.commit()
    got = _client(app, "ines").post(f"/api/share/{draft.id}/publish")
    assert got.status_code == 200
    assert _db.session.get(
        Node, got.get_json()["public_node_id"]).ai_usage == published


@pytest.mark.parametrize("before,default,later,after", [
    ("train", "train", "chat", "chat"), ("train", "train", "none", "chat"),
    ("train", "train", "train", "train"), ("train", "none", "train", "none"),
    ("train", "chat", "train", "chat"), ("none", "train", "train", "none")])
def test_published_again_it_allows_no_more_than_its_entries(
        app, ines, model, before, default, later, after):
    draft = kept(app, ines, model, ai_usage="train")
    ines.public_sharing_enabled, ines.default_ai_usage = True, before
    _db.session.commit()
    client = _client(app, "ines")
    first = client.post(f"/api/share/{draft.id}/publish").get_json()
    client.post(f"/api/share/{draft.id}/revoke")
    ines.default_ai_usage = default
    Node.query.filter_by(user_id=ines.id, privacy_level="private").update(
        {"ai_usage": later})
    _db.session.commit()
    again = client.post(f"/api/share/{draft.id}/publish").get_json()
    assert again["public_node_id"] == first["public_node_id"]
    assert _db.session.get(
        Node, again["public_node_id"]).ai_usage == after


def test_what_is_out_follows_its_entries_down_never_up(app, ines, model):
    draft = kept(app, ines, model, ai_usage="train")
    ines.public_sharing_enabled, ines.default_ai_usage = True, "train"
    _db.session.commit()
    client = _client(app, "ines")
    source, = only().source_ids()
    out = client.post(f"/api/share/{draft.id}/publish").get_json()
    node = _db.session.get(Node, out["public_node_id"])
    assert (node.ai_usage, out["chat_only"]) == ("train", False)

    def share():
        return client.get("/api/share").get_json()["shares"][0]

    for usage in ("none", "train"):
        assert client.put(f"/api/nodes/{source}", json={
            "content": CAFE, "ai_usage": usage}).status_code == 200
        _db.session.refresh(node)
        # At once, not when somebody opens the page; and it stays so.
        assert (node.ai_usage, share()["chat_only"]) == ("chat", True)
    # What the person sets on the entry that is out is theirs.
    client.put(f"/api/nodes/{node.id}", json={
        "content": node.get_content(), "ai_usage": "train"})
    looks.tidy(ines.id)
    _db.session.refresh(node)
    assert (node.ai_usage, share()["chat_only"]) == ("train", False)


def test_a_share_loore_did_not_make_comes_back_as_it_was(app, ines):
    ines.public_sharing_enabled, ines.default_ai_usage = True, "train"
    _db.session.commit()
    client = _client(app, "ines")
    share = client.post("/api/share", json={"content": "Mine."}).get_json()
    client.post(f"/api/share/{share['id']}/publish")
    client.post(f"/api/share/{share['id']}/revoke")
    ines.default_ai_usage = "none"
    _db.session.commit()
    again = client.post(f"/api/share/{share['id']}/publish").get_json()
    assert _db.session.get(
        Node, again["public_node_id"]).ai_usage == "train"


def test_an_unknown_origin_is_chat_at_most(app, ines):
    assert looks.most_ai_usage(ines.id, []) == "chat"
    node = entry(ines, ai_usage="train")
    assert looks.most_ai_usage(ines.id, [node.id]) == "train"
    assert looks.most_ai_usage(ines.id, [node.id, 999]) == "chat"
    x = entry(ines, ai_usage="train", provenance="prefill_x")
    assert looks.most_ai_usage(ines.id, [node.id, x.id]) == "chat"


class Circles:
    """Stands in for utils/circles.py (its own branch)."""

    class AudienceError(Exception):
        def __init__(self, message, code, status, unknown):
            self.message, self.code = message, code
            self.status, self.unknown = status, unknown

    def __init__(self):
        self.on = True

    def circles_enabled(self, user):
        return self.on

    def set_audience(self, node, user, circle_ids, usernames):
        names = [n for n in (usernames or "").split() if n]
        if "nobody" in names:
            raise self.AudienceError("No such name.", "circle_unknown_name",
                                     400, ["nobody"])
        node.privacy_level = "circles"
        self.names = names

    def readers_of(self, node):
        return [User(username=n) for n in self.names]


def test_given_to_people_and_taken_back(app, ines, model, monkeypatch):
    from backend.utils import share_audience
    circles = Circles()
    monkeypatch.setattr(share_audience, "_circles", lambda: circles)
    draft = kept(app, ines, model)
    client = _client(app, "ines")
    refused = client.post(f"/api/share/{draft.id}/give",
                          json={"usernames": "nobody"})
    assert refused.status_code == 400
    assert refused.get_json()["unknown"] == ["nobody"]
    assert Node.query.filter_by(privacy_level="circles").count() == 0
    got = client.post(f"/api/share/{draft.id}/give",
                      json={"usernames": "karin leo"}).get_json()
    assert (got["status"], got["readers"]) == ("circles", ["karin", "leo"])
    node = Node.query.filter_by(privacy_level="circles").one()
    assert node.get_content() == draft.get_content()
    assert client.patch(f"/api/share/{draft.id}",
                        json={"content": "x"}).status_code == 409
    assert client.put(f"/api/share-suggestions/{only().id}/text",
                      json={"text": "x"}).status_code == 409
    for step in ("give", "publish"):
        ines.public_sharing_enabled = True
        _db.session.commit()
        assert client.post(f"/api/share/{draft.id}/{step}",
                           json={}).status_code == 409
    back = client.post(f"/api/share/{draft.id}/revoke").get_json()
    assert back["status"] == "revoked"
    assert _db.session.get(Node, node.id).deleted_at is not None
    # Published for everybody after that: another entry, not that one.
    out = client.post(f"/api/share/{draft.id}/publish").get_json()
    assert out["public_node_id"] != node.id
    assert _db.session.get(Node, node.id).deleted_at is not None


def test_who_reads_it_is_asked_of_the_entry_not_of_the_draft(
        app, ines, model, monkeypatch):
    from backend.utils import share_audience
    circles = Circles()
    monkeypatch.setattr(share_audience, "_circles", lambda: circles)
    draft = kept(app, ines, model)
    client = _client(app, "ines")

    def now():
        got = client.get("/api/share").get_json()["shares"][0]
        return got["status"], got.get("read_by"), got.get("readers")

    assert now() == ("draft", None, None)
    client.post(f"/api/share/{draft.id}/give", json={"usernames": "karin"})
    assert now() == ("circles", "people", ["karin"])
    # In the entry's own form the person makes it public, then private.
    node = _db.session.get(Node, draft.public_node_id)
    for level, read_by in (("public", "everybody"), ("private", "only_you"),
                           ("circles", "people")):
        node.privacy_level = level
        _db.session.commit()
        assert now()[1:] == (read_by, ["karin"] if level == "circles"
                             else None)
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    assert now()[:2] == ("circles", "gone")


def test_nothing_is_given_while_it_is_off(app, ines, model, monkeypatch):
    from backend.utils import share_audience
    circles = Circles()
    monkeypatch.setattr(share_audience, "_circles", lambda: circles)
    draft = kept(app, ines, model)
    ines.public_sharing_enabled = True
    _db.session.commit()
    app.config["SHARE_SUGGEST_V1"] = False
    client = _client(app, "ines")
    assert client.post(f"/api/share/{draft.id}/give",
                       json={"usernames": "karin"}).status_code == 404
    assert Node.query.filter(Node.privacy_level != "private").count() == 0
    # What was given before it was switched off can be taken back.
    app.config["SHARE_SUGGEST_V1"] = True
    client.post(f"/api/share/{draft.id}/give", json={"usernames": "karin"})
    app.config["SHARE_SUGGEST_V1"] = False
    assert client.post(f"/api/share/{draft.id}/revoke").status_code == 200


@pytest.mark.parametrize("step", ["give", "publish"])
def test_only_the_text_the_page_shows_leaves(
        app, ines, model, monkeypatch, step):
    from backend.utils import share_audience
    circles = Circles()
    monkeypatch.setattr(share_audience, "_circles", lambda: circles)
    draft = kept(app, ines, model)
    ines.public_sharing_enabled = True
    _db.session.commit()
    client = _client(app, "ines")
    shown = draft.get_content()
    # Another window changed it, or the last change was not saved.
    client.patch(f"/api/share/{draft.id}", json={"content": "Mine."})
    for other in (shown, "", "Mine"):
        got = client.post(f"/api/share/{draft.id}/{step}",
                          json={"usernames": "karin", "text": other})
        assert got.status_code == 409
        assert got.get_json()["code"] == "text_changed"
        _db.session.refresh(draft)
        assert (draft.status, draft.public_node_id) == ("draft", None)
    assert Node.query.filter(Node.privacy_level != "private").count() == 0
    got = client.post(f"/api/share/{draft.id}/{step}",
                      json={"usernames": "karin", "text": "Mine.\n"})
    assert got.status_code == 200
    assert _db.session.get(
        Node, got.get_json()["public_node_id"]).get_content() == "Mine."


def test_a_quote_is_not_given(app, ines, model, monkeypatch):
    from backend.utils import share_audience
    monkeypatch.setattr(share_audience, "_circles", Circles)
    draft = kept(app, ines, model)
    draft.set_content("Read {quote:1}")
    _db.session.commit()
    got = _client(app, "ines").post(f"/api/share/{draft.id}/give",
                                    json={"usernames": "karin"})
    assert got.status_code == 409
    assert got.get_json()["error"] == share_audience.QUOTES


# ── What a person takes along, and what is deleted ──────────────────────

def test_the_download_has_the_suggestions(app, ines, model):
    from backend.routes.export_data import iter_user_export
    assert looks.EXPORT_HEADING not in "".join(iter_user_export(ines))
    entry(ines)
    run(ines)
    text = "".join(iter_user_export(ines))
    assert looks.EXPORT_HEADING in text and "Not decided" in text
    assert "That ends the queue" in text


def test_a_purge_deletes_all_of_it(app, ines, model):
    from backend.utils.user_purge import count_user_data, purge_user_content
    kept(app, ines, model)
    plan = count_user_data(ines.id)
    assert (plan["share_look"], plan["share_suggestion"],
            plan["share_draft"]) == (1, 1, 1)
    purge_user_content(ines.id)
    for table in (ShareLook, ShareSuggestion, ShareDraft):
        assert table.query.count() == 0


def test_the_nightly_cleanup_takes_what_rests_on_deleted_entries(
        app, ines, model):
    node = entry(ines)
    run(ines)
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    looks_before = ShareSuggestion.query.count()
    looks.tidy(ines.id)
    assert (looks_before, ShareSuggestion.query.count()) == (1, 0)


def test_the_schemas_are_strict():
    for schema in (finding.READ_SCHEMA, finding.CHOOSE_SCHEMA,
                   finding.WRITE_SCHEMA, finding.CHECK_SCHEMA):
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
