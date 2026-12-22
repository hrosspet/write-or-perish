"""Introductions on the server (INTRODUCTIONS_V1): the switch and who may
use it, the lines, the search, the message, the page of the person written
to, and what is stored (utils/introduction_jobs.py, routes/introductions.
py; the contract is docs/INTRODUCTIONS.md, "Server interface").

The real app (create_app, sqlite in memory) through test_payments_gate's
fixture, so the app-wide gates run as on a server. The model is a stand-in
at introduction_jobs._call_model that answers each request by its schema's
name and records what it was sent. The people and their posts are made up.
"""
import json
import re
from datetime import datetime, timedelta

import pytest

from backend.models import (
    APICostLog, Introduction, IntroductionLines, IntroductionSearch,
    PublicPerson, UserArtifact, UserProfile,
)
from backend.tests.test_payments_gate import (  # noqa: F401 - fixture
    _client, _db, _user, real_app,
)
from backend.utils import introduction_jobs as jobs
from backend.utils import introductions as pipeline
from backend.utils import public_people as pool

PROFILE = "PROFILE-SENTINEL a gardener who writes letters"
INTENTIONS = "INTENTIONS-SENTINEL open the garden to others"
API = "/api/introductions"
LINES = [{"side": "after", "text": "Open the garden; nobody comes in winter",
          "from": "Garden", "on": True},
         {"side": "has", "text": "Forty years of seed notes", "from": "",
          "on": True},
         {"side": "has", "text": "OFF-SENTINEL a spare room", "from": "",
          "on": False}]


class Model:
    """The stand-in for the provider. *answers* replaces the answer to a
    schema name: a dict, a string, an exception, or a list used up one by
    one; the last one stays."""

    def __init__(self):
        self.calls, self.answers, self.before = [], {}, {}

    def __call__(self, model_id, messages, api_keys, **options):
        name = options["output_schema_name"]
        text = "\n".join(m["content"] for m in messages)
        self.calls.append({"model": model_id, "name": name, "text": text,
                           "user": messages[-1]["content"], **options})
        if name in self.before:
            self.before[name]()
        answer = self.answers.get(name)
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            answer = getattr(self, name)(messages[-1]["content"])
        if not isinstance(answer, str):
            answer = json.dumps(answer)
        return {"content": answer, "total_tokens": 1000,
                "input_tokens": 900, "output_tokens": 100}

    def named(self, name):
        return [c for c in self.calls if c["name"] == name]

    @staticmethod
    def _people(text):
        return [int(n) for n in re.findall(r"^Person (\d+)$", text, re.M)]

    def introduction_lines(self, text):
        return {"lines": [{"side": "after", "text": "To open the garden",
                           "from": "Garden"},
                          {"side": "has", "text": "Seed notes", "from": ""}]}

    def introduction_counterparts(self, text):
        return {"counterparts": [{"line": 1, "life": "Someone with a cold "
                                  "hall", "then": "they fill it"}]}

    def introduction_sweep(self, text):
        return {"people": [{"p": n, "line": 1, "fact": 1, "counterpart": 1,
                            "idea": f"idea {n}", "pull": 5}
                           for n in self._people(text)]}

    def introduction_texts(self, text):
        return {"private": [], "introductions": [
            {"p": n, "line": 1, "facts": [1, 2],
             **{k: f"{k} {n}" for k in pipeline.TEXT_FIELDS}}
            for n in self._people(text)]}

    def introduction_choice(self, text):
        return {"scores": [{"i": i, "wanted": 3, "specific": 4, "surprising": 3,
                            "real": 3, "both": 3} for i in (1, 2, 3)],
                "picks": [1, 2, 3]}

    def introduction_message(self, text):
        return {"message": "Dear you", "for_them": "Your hall, my seeds"}


@pytest.fixture
def app(real_app, monkeypatch, tmp_path):  # noqa: F811
    real_app.config.update(
        INTRODUCTIONS_V1=True, INTRODUCTIONS_FOR_ALL=False,
        INTRODUCTIONS_USER_IDS=set(), INTRODUCTIONS_DAYS_BETWEEN=7.0,
        PAYMENTS_ENABLED=False, FRONTEND_URL="https://loore.example",
        PUBLIC_BASE_URL=None, ANTHROPIC_API_KEY="test-key",
        OPENAI_API_KEY="test-key", ANTHROPIC_API_KEY_CHAT=None,
        OPENAI_API_KEY_CHAT=None,
        COMMUNITY_ARCHIVE_SNAPSHOT_DIR=str(tmp_path / "no-export"))
    return real_app


@pytest.fixture
def model(monkeypatch):
    stand_in = Model()
    monkeypatch.setattr(jobs, "_call_model", stand_in)
    return stand_in


@pytest.fixture
def queued(monkeypatch):
    """What was queued: (task, arguments)."""
    sent = []

    def queue(name, *args):
        sent.append((name, args))
        return True
    monkeypatch.setattr(jobs, "_queued", queue)
    return sent


@pytest.fixture
def export(monkeypatch):
    """The server's copy of the archive's export: which posts it holds
    (None: all of them) and its id."""
    from backend.utils import community_archive as ca

    class Export:
        id, gone, lookups = "export-1", set(), 0

    def fetch(directory, ids):
        Export.lookups += 1
        return {i: {} for i in ids if i not in Export.gone}
    Export.gone, Export.lookups = set(), 0
    monkeypatch.setattr(ca, "snapshot_export_id", lambda d: Export.id)
    monkeypatch.setattr(ca, "fetch_tweets_by_id", fetch)
    return Export


def _ann(app, name="ann", listed=True, **kw):
    user = _user(name, **{"plan": "alpha", "default_ai_usage": "chat",
                          "preferred_model": "claude-opus-5.5",
                          "intention_matching_enabled": True, **kw})
    if listed:
        app.config["INTRODUCTIONS_USER_IDS"] = (
            app.config["INTRODUCTIONS_USER_IDS"] | {user.id})
    return user


def _stranger(app):
    """A browser without a session. (The fixture's app context outlives a
    request, and with it the user flask_login loaded.)"""
    from flask import g
    g.pop("_login_user", None)
    return app.test_client()


def _fact(person, n, **kw):
    return {"kind": "making", "text": f"fact {n} of {person}",
            "tweet_id": f"{person}{n:03d}", "date": "2026-05-0%d" % n,
            "quote": f"post {n} of {person}", **kw}


def _row(person, facts=4, **kw):
    if isinstance(facts, int):
        facts = [_fact(person, n) for n in range(1, facts + 1)]
    return {"account_id": str(person), "handle": f"someone{person}",
            "display_name": f"Someone {person}", "model": "m",
            "facts": facts, **kw}


def _pool(n=5):
    pool.import_rows([_row(1000 + i) for i in range(n)])
    return PublicPerson.query.order_by(PublicPerson.id).all()


def _lines(user, lines=LINES):
    row = IntroductionLines(user_id=user.id, state="ready")
    row.set_lines(lines)
    _db.session.add(row)
    _db.session.commit()
    return row


def _found(app, user, model, queued, people=5):
    """A finished search of *user*'s with three introductions."""
    if not PublicPerson.query.count():
        _pool(people)
    if not IntroductionLines.query.filter_by(user_id=user.id).count():
        _lines(user)
    search = jobs.start_search(user)
    assert jobs.run_search(search.id) == "done"
    return Introduction.query.filter_by(search_id=search.id).order_by(
        Introduction.position).all()


def _write_profile(user):
    p = UserProfile(user_id=user.id, generated_by="user", tokens_used=0,
                    privacy_level="private", ai_usage="chat")
    p.set_content(PROFILE)
    a = UserArtifact(user_id=user.id, kind="intentions", title="Intentions",
                     generated_by="user", privacy_level="private",
                     ai_usage="chat")
    a.set_content(INTENTIONS)
    _db.session.add_all([p, a])
    _db.session.commit()
    return p, a


# ── The switch and the gate ─────────────────────────────────────────────

def _every_route():
    return [("GET", ""), ("POST", "/lines/draft"), ("PUT", "/lines"),
            ("POST", "/search"), ("PATCH", "/1"),
            ("POST", "/1/message/draft"), ("PUT", "/1/message"),
            ("POST", "/1/page"), ("DELETE", "/1/page")]


def test_off_nothing_answers_and_no_payload_has_it(app, model):
    app.config["INTRODUCTIONS_V1"] = False
    ann = _ann(app, is_admin=True)
    _lines(ann)
    client = _client(app, ann)
    for method, path in _every_route() + [
            ("GET", "/page/x"), ("POST", "/page/x/answer")]:
        assert client.open(API + path, method=method,
                           json={}).status_code == 404, (method, path)
    me = client.get("/api/dashboard/").get_json()
    assert "introductions" not in json.dumps(me)
    from backend.tasks import introductions as tasks
    search = IntroductionSearch(user_id=ann.id, state="queued")
    _db.session.add(search)
    _db.session.commit()
    assert tasks._run(jobs.run_search, jobs.fail_search, "search",
                      search.id) == "off"
    assert model.calls == []


def test_the_gate(app):
    ann, bea = _ann(app), _ann(app, "bea", listed=False)
    admin = _ann(app, "cleo", listed=False, is_admin=True)
    assert jobs.introductions_available(ann)
    assert jobs.introductions_available(admin)
    assert not jobs.introductions_available(bea)
    assert not jobs.introductions_available(None)
    client = _client(app, bea)
    for method, path in _every_route():
        assert client.open(API + path, method=method,
                           json={}).status_code == 404, (method, path)
    assert client.get("/api/dashboard/").get_json()["user"][
        "introductions_available"] is False
    app.config["INTRODUCTIONS_FOR_ALL"] = True
    client = _client(app, bea)
    assert client.get(API).status_code == 200
    assert client.get("/api/dashboard/").get_json()["user"][
        "introductions_available"] is True
    assert _stranger(app).get(API).status_code == 401


def test_the_settings_read_an_empty_environment(monkeypatch):
    import importlib
    import backend.config as config
    for name in ("INTRODUCTIONS_V1", "INTRODUCTIONS_FOR_ALL",
                 "INTRODUCTIONS_USER_IDS", "INTRODUCTIONS_DAYS_BETWEEN"):
        monkeypatch.setenv(name, "")
    fresh = importlib.util.module_from_spec(
        importlib.util.spec_from_file_location("config_again",
                                               config.__file__))
    fresh.__spec__.loader.exec_module(fresh)
    assert fresh.Config.INTRODUCTIONS_V1 is False
    assert fresh.Config.INTRODUCTIONS_FOR_ALL is False
    assert fresh.Config.INTRODUCTIONS_USER_IDS == set()
    assert fresh.Config.INTRODUCTIONS_DAYS_BETWEEN == 7.0


def test_the_first_page(app, queued):
    ann = _ann(app, twitter_id="1002", twitter_handle="ann_x")
    _pool(5)
    body = _client(app, ann).get(API).get_json()
    assert body == {
        "pool": {"people": 5},
        "lines": {"state": "none", "error": None, "lines": []},
        "search": None, "can_search": False, "next_search_at": None,
        "refusal": None, "introductions": [],
        "sender": {"name": "ann", "username": "ann", "handle": "ann_x"}}


# ── The model and the refusals ──────────────────────────────────────────

@pytest.mark.parametrize("own, small", [
    ("claude-opus-5.5", "claude-haiku-5.5"), ("gpt-6.3-astra", "gpt-6-luna")])
def test_the_small_model_is_the_same_providers(app, own, small):
    models = app.config["SUPPORTED_MODELS"]
    assert models[own]["provider"] == models[small]["provider"]
    ann = _ann(app, preferred_model=own)
    assert jobs.own_model(ann) == own
    assert jobs.small_model(own) == small


def test_never_another_provider(app, model, queued):
    app.config["ANTHROPIC_API_KEY"] = None
    ann = _ann(app)
    _pool(), _lines(ann)
    client = _client(app, ann)
    body = client.get(API).get_json()
    assert body["refusal"] == {"code": "no_model", "text": jobs.NO_MODEL}
    assert body["can_search"] is False
    for path in ("/lines/draft", "/search"):
        res = client.post(API + path)
        assert res.status_code == 409
        assert res.get_json()["code"] == "no_model"
    assert not queued and not model.calls


def test_ai_usage_off(app, model, queued):
    ann = _ann(app, default_ai_usage="none")
    _pool(), _lines(ann)
    client = _client(app, ann)
    assert client.get(API).get_json()["refusal"]["code"] == "ai_off"
    for path in ("/lines/draft", "/search"):
        res = client.post(API + path)
        assert res.status_code == 409
        assert res.get_json() == {"code": "ai_off", "error": jobs.AI_OFF}
    # Their own text is still theirs to write.
    assert client.put(API + "/lines", json={"lines": LINES}
                      ).status_code == 200
    assert not queued


def test_a_capped_account(app, monkeypatch, queued):
    from backend.utils import spend
    ann = _ann(app)
    _pool(), _lines(ann)
    monkeypatch.setattr(spend, "user_is_capped", lambda u, now=None: True)
    client = _client(app, ann)
    assert client.get(API).get_json()["refusal"]["code"] == "capped"
    res = client.post(API + "/search")
    assert res.status_code == 402 and res.get_json()["code"] == "capped"
    assert not queued


def test_ai_turned_off_while_the_job_waited(app, model, queued):
    ann = _ann(app)
    _pool(), _lines(ann)
    search = jobs.start_search(ann)
    ann.default_ai_usage = "none"
    _db.session.commit()
    assert jobs.run_search(search.id) == "failed"
    assert (search.state, search.error) == ("failed", jobs.AI_OFF)
    assert model.calls == []


# ── The lines ───────────────────────────────────────────────────────────

def test_the_lines_are_drafted_from_the_profile_and_the_intentions(
        app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    client = _client(app, ann)
    res = client.post(API + "/lines/draft")
    assert res.status_code == 202
    assert res.get_json() == {"state": "drafting", "error": None,
                              "lines": []}
    # A second press is the same draft.
    assert client.post(API + "/lines/draft").status_code == 202
    (name, args), = queued
    assert name == "draft_lines"
    assert jobs.run_lines(*args) == "done"
    call, = model.calls
    assert call["model"] == "claude-opus-5.5"
    assert PROFILE in call["text"] and INTENTIONS in call["text"]
    body = client.get(API).get_json()
    assert body["lines"] == {"state": "ready", "error": None, "lines": [
        {"side": "after", "text": "To open the garden", "from": "Garden",
         "on": True},
        {"side": "has", "text": "Seed notes", "from": "", "on": True}]}
    cost = APICostLog.query.one()
    assert (cost.user_id, cost.request_type, cost.model_id) == (
        ann.id, "introduction_lines", "claude-opus-5.5")


def test_versions_the_ai_may_not_read_are_left_out(app, model, queued):
    ann = _ann(app)
    profile, intentions = _write_profile(ann)
    profile.ai_usage = "none"
    _db.session.commit()
    jobs.start_lines(ann)
    assert jobs.run_lines(*queued[0][1]) == "done"
    assert PROFILE not in model.calls[0]["text"]
    intentions.ai_usage = "none"
    _db.session.commit()
    jobs.start_lines(ann)
    assert jobs.run_lines(*queued[1][1]) == "failed"
    row = IntroductionLines.query.one()
    assert (row.state, row.error) == ("failed", jobs.NOTHING_TO_READ)
    assert len(row.get_lines()) == 2 and len(model.calls) == 1


def test_an_unreadable_draft_is_tried_twice(app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    model.answers["introduction_lines"] = ["no JSON", None]
    jobs.start_lines(ann)
    assert jobs.run_lines(*queued[0][1]) == "done"
    assert len(model.calls) == 2 and APICostLog.query.count() == 2
    model.answers["introduction_lines"] = RuntimeError("the provider")
    jobs.start_lines(ann)
    assert jobs.run_lines(*queued[1][1]) == "failed"
    row = IntroductionLines.query.one()
    assert (row.state, row.error) == ("failed", jobs.LINES_FAILED)


def test_own_lines_win_over_a_draft(app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    client = _client(app, ann)
    client.post(API + "/lines/draft")
    res = client.put(API + "/lines", json={"lines": LINES + [
        {"side": "has", "text": "   "}]})
    assert res.status_code == 200
    assert res.get_json() == {"state": "ready", "error": None,
                              "lines": LINES}
    with pytest.raises(jobs.Gone):
        jobs.run_lines(*queued[0][1])
    assert client.get(API).get_json()["lines"]["lines"] == LINES


@pytest.mark.parametrize("body", [
    {}, {"lines": "x"}, {"lines": ["x"]}, {"lines": [{"side": "after"}]},
    {"lines": [{"side": "other", "text": "x"}]},
    {"lines": [{"side": "has", "text": "x" * 401}]},
    {"lines": [{"side": "has", "text": "x"}] * 17}, None])
def test_lines_that_are_refused(app, body):
    res = _client(app, _ann(app)).put(API + "/lines", json=body)
    assert res.status_code == 400
    assert res.get_json()["code"] == "invalid" and res.get_json()["error"]
    assert IntroductionLines.query.count() == 0


# ── The search ──────────────────────────────────────────────────────────

def test_a_search_from_start_to_end(app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    _pool(30), _lines(ann)
    client = _client(app, ann)
    assert client.get(API).get_json()["can_search"] is True
    res = client.post(API + "/search")
    assert res.status_code == 202
    search = res.get_json()
    assert search["state"] == "queued" and search["people_total"] == 30
    assert set(search) == {
        "id", "state", "people_total", "people_read", "written_total",
        "written", "found", "error", "started_at", "finished_at"}
    assert queued == [("run_search", (search["id"],))]
    again = client.post(API + "/search")
    assert again.status_code == 409 and again.get_json()["code"] == "running"

    assert jobs.run_search(search["id"]) == "done"
    body = client.get(API).get_json()
    assert body["search"]["state"] == "done"
    assert (body["search"]["people_read"], body["search"]["written_total"],
            body["search"]["written"], body["search"]["found"]) == (
                30, 24, 24, 3)
    assert body["search"]["finished_at"].endswith("Z")
    assert [i["position"] for i in body["introductions"]] == [1, 2, 3]
    first = body["introductions"][0]
    assert set(first) == {
        "id", "search_id", "position", "state", "created_at", "title",
        "yours", "theirs", "event", "first", "gives_you", "gives_them",
        "weak", "line", "person", "posts", "message", "page", "answer"}
    assert first["state"] == "new"
    assert first["line"] == {"text": LINES[0]["text"], "from": "Garden"}
    handle = first["person"]["handle"]
    number = handle.replace("someone", "")
    assert first["person"] == {"handle": handle, "name": f"Someone {number}",
                               "url": f"https://x.com/{handle}"}
    assert first["posts"][0] == {
        "text": f"post 1 of {number}", "date": "2026-05-01",
        "url": f"https://x.com/{handle}/status/{number}001"}
    assert first["message"] == {"state": "none", "message": "",
                                "for_them": "", "error": None}
    assert first["page"] is None and first["answer"] is None
    # Which request ran on which model, and the costs of all of them.
    by_name = {c["name"]: c["model"] for c in model.calls}
    assert by_name == {"introduction_counterparts": "claude-opus-5.5",
                       "introduction_sweep": "claude-haiku-5.5",
                       "introduction_texts": "claude-opus-5.5",
                       "introduction_choice": "claude-opus-5.5"}
    assert APICostLog.query.count() == len(model.calls) == 1 + 2 + 4 + 1
    assert {(c.user_id, c.request_type) for c in APICostLog.query} == {
        (ann.id, "introduction_search")}


def test_only_the_lines_that_are_on_leave(app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    _found(app, ann, model, queued)
    assert {c["name"] for c in model.calls} >= {
        "introduction_sweep", "introduction_texts", "introduction_choice"}
    for call in model.calls:
        assert LINES[0]["text"] in call["text"], call["name"]
        for secret in ("PROFILE-SENTINEL", "INTENTIONS-SENTINEL",
                       "OFF-SENTINEL"):
            assert secret not in call["text"], call["name"]
        # Nor who the people are.
        assert "someone1" not in call["text"], call["name"]


def test_progress_is_committed_as_the_groups_finish(app, model, queued):
    ann = _ann(app)
    _pool(30), _lines(ann)
    search_id = jobs.start_search(ann).id
    seen = []

    def look():
        row = _db.session.get(IntroductionSearch, search_id,
                              populate_existing=True)
        seen.append((row.state, row.people_read, row.written_total,
                     row.written, APICostLog.query.count()))
        _db.session.commit()
    # The two requests made in the job's own thread, before and after.
    model.before["introduction_choice"] = look
    model.before["introduction_counterparts"] = look
    assert jobs.run_search(search_id) == "done"
    assert seen == [("reading", 0, 0, 0, 0), ("choosing", 30, 24, 24, 7)]


def test_the_search_goes_on_without_counterparts(app, model, queued):
    ann = _ann(app)
    model.answers["introduction_counterparts"] = "not JSON"
    assert len(_found(app, ann, model, queued)) == 3
    assert len(model.named("introduction_counterparts")) == 2
    assert "# Counterparts" not in model.named(
        "introduction_sweep")[0]["user"]


def test_an_introduction_on_a_private_fact_is_dropped(app, model, queued):
    ann = _ann(app)

    def texts(text):
        answer = Model.introduction_texts(model, text)
        answer["private"] = [{"p": 1, "fact": 2}, {"p": 2, "fact": 4}]
        return answer
    model.introduction_texts = texts
    model.introduction_choice = lambda text: {
        "scores": [], "picks": [1, 2, 3, 4, 5]}
    found = _found(app, ann, model, queued, people=4)
    # Person 1 rested on their private fact, person 2 not on theirs.
    assert sorted(r.get_json("content")["title"] for r in found) == [
        "title 2", "title 3", "title 4"]
    # The model judges the posts themselves.
    assert "Post: post 1 of" in model.named("introduction_texts")[0]["user"]


def test_the_digging_is_tried_twice(app, model, queued):
    model.answers["introduction_texts"] = ["not JSON", None]
    assert len(_found(app, _ann(app), model, queued)) == 3
    assert len(model.named("introduction_texts")) == 2


def test_the_scores_are_not_stored(app, model, queued):
    row = _found(app, _ann(app), model, queued)[0]
    assert set(row.get_json("content")) == set(pipeline.TEXT_FIELDS) | {
        "line", "posts"}


def test_nobody_is_a_result(app, model, queued):
    ann = _ann(app)
    model.answers["introduction_choice"] = {"scores": [], "picks": []}
    assert _found(app, ann, model, queued) == []
    body = _client(app, ann).get(API).get_json()
    assert (body["search"]["state"], body["search"]["found"]) == ("done", 0)
    assert body["next_search_at"] and body["can_search"] is False


def test_one_search_a_week(app, model, queued):
    ann = _ann(app)
    _found(app, ann, model, queued, people=9)
    client = _client(app, ann)
    res = client.post(API + "/search")
    assert res.status_code == 409 and res.get_json()["code"] == "too_soon"
    search = IntroductionSearch.query.one()
    due = search.started_at + timedelta(days=7)
    assert client.get(API).get_json()["next_search_at"] == (
        due.isoformat() + "Z")
    search.started_at -= timedelta(days=7, minutes=1)
    _db.session.commit()
    body = client.get(API).get_json()
    assert body["next_search_at"] is None and body["can_search"] is True
    # Those who were shown are not read again.
    second = client.post(API + "/search").get_json()
    assert second["people_total"] == 6
    assert jobs.run_search(second["id"]) == "done"
    everyone = [r.public_person_id for r in Introduction.query]
    assert len(everyone) == len(set(everyone)) == 6
    # The newest search comes first.
    body = client.get(API).get_json()
    assert [i["search_id"] for i in body["introductions"]] == [
        second["id"]] * 3 + [search.id] * 3


def test_an_admin_may_search_again(app, model, queued):
    admin = _ann(app, is_admin=True, listed=False)
    _found(app, admin, model, queued, people=9)
    body = _client(app, admin).get(API).get_json()
    assert body["next_search_at"] is None and body["can_search"] is True


def test_nobody_to_read_and_nothing_to_search_with(app, queued):
    ann = _ann(app, twitter_id="1000")
    client = _client(app, ann)
    assert client.post(API + "/search").get_json()["code"] == "no_lines"
    row = _lines(ann, [LINES[2]])
    assert client.post(API + "/search").get_json()["code"] == "no_lines"
    row.set_lines(LINES)
    _db.session.commit()
    assert client.post(API + "/search").get_json()["code"] == "empty_pool"
    # The user's own account is in the pool, and is never read for them.
    _pool(1)
    assert jobs.people_for(ann).count() == 0
    assert client.post(API + "/search").get_json()["code"] == "empty_pool"
    row.state, row.started_at = "drafting", datetime.utcnow()
    _db.session.commit()
    assert client.post(API + "/search").get_json()[
        "code"] == "lines_drafting"
    assert not queued


def test_a_failed_search_does_not_use_the_week_up(app, model, queued):
    ann = _ann(app)
    _pool(), _lines(ann)
    model.answers["introduction_sweep"] = "not JSON"
    search = jobs.start_search(ann)
    assert jobs.run_search(search.id) == "failed"
    assert (search.state, search.error, search.lines) == (
        "failed", jobs.SEARCH_FAILED, None)
    # What it cost is on the account all the same.
    assert APICostLog.query.count() == 3
    assert _client(app, ann).get(API).get_json()["can_search"] is True


def test_the_choice_is_asked_for_twice(app, model, queued):
    model.answers["introduction_choice"] = [
        RuntimeError("busy"), {"scores": [], "picks": [1]}]
    assert len(_found(app, _ann(app), model, queued)) == 1


def test_an_unforeseen_error_shows_a_failed_search(app, model, queued,
                                                   monkeypatch):
    from backend.tasks import introductions as tasks
    ann = _ann(app)
    _pool(), _lines(ann)
    search = jobs.start_search(ann)
    monkeypatch.setattr(jobs, "_store",
                        lambda *a: (_ for _ in ()).throw(KeyError("bug")))
    monkeypatch.setattr(tasks, "flask_app", app)
    with pytest.raises(KeyError):
        tasks._run(jobs.run_search, jobs.fail_search, "search", search.id)
    _db.session.expire_all()
    assert (search.state, search.error) == ("failed", jobs.SEARCH_FAILED)
    assert APICostLog.query.count() == len(model.calls)


def test_a_search_whose_worker_is_gone(app, model, queued):
    ann = _ann(app)
    _pool(), _lines(ann)
    search = jobs.start_search(ann)
    client = _client(app, ann)
    # Several minutes of work between two signs of life are fine.
    search.state = "reading"
    search.heartbeat_at = datetime.utcnow() - timedelta(minutes=12)
    _db.session.commit()
    assert client.get(API).get_json()["search"]["state"] == "reading"
    assert client.post(API + "/search").status_code == 409
    search.heartbeat_at -= timedelta(minutes=12)
    _db.session.commit()
    body = client.get(API).get_json()
    assert body["search"]["state"] == "failed"
    assert body["search"]["error"] == jobs.SEARCH_FAILED
    assert body["can_search"] is True and body["next_search_at"] is None
    # A new one starts, and the old worker, should it live, saves nothing.
    assert client.post(API + "/search").status_code == 202
    with pytest.raises(jobs.Gone):
        jobs.run_search(search.id)
    assert model.calls == []


def test_a_search_failed_meanwhile_stops(app, model, queued):
    ann = _ann(app)
    _pool(30), _lines(ann)
    search_id = jobs.start_search(ann).id

    def fail():
        jobs.fail_search(search_id)
    model.before["introduction_counterparts"] = fail
    with pytest.raises(jobs.Gone):
        jobs.run_search(search_id)
    assert not model.named("introduction_texts")
    assert Introduction.query.count() == 0


def test_a_waiting_search_has_longer(app, queued):
    ann = _ann(app)
    _pool(), _lines(ann)
    search = jobs.start_search(ann)
    search.heartbeat_at -= timedelta(minutes=60)
    _db.session.commit()
    assert jobs.latest_search(ann.id).state == "queued"
    search.heartbeat_at -= timedelta(minutes=61)
    _db.session.commit()
    assert jobs.latest_search(ann.id).state == "failed"


def test_a_job_is_run_once(app, model, queued):
    ann = _ann(app)
    _found(app, ann, model, queued)
    made = len(model.calls)
    with pytest.raises(jobs.Gone):
        jobs.run_search(IntroductionSearch.query.one().id)
    assert len(model.calls) == made


def test_a_queue_that_cannot_be_reached(app, monkeypatch):
    from backend.tasks import introductions as tasks

    class Broken:
        @staticmethod
        def delay(*args):
            raise OSError("no broker")
    monkeypatch.setattr(tasks, "run_search", Broken)
    ann = _ann(app)
    _pool(), _lines(ann)
    res = _client(app, ann).post(API + "/search")
    assert res.get_json()["state"] == "failed"
    assert res.get_json()["error"] == jobs.NOT_QUEUED


# ── The posts ───────────────────────────────────────────────────────────

def test_a_post_that_is_gone_is_not_used(app, model, queued, export):
    ann = _ann(app)
    people = _pool(3)
    _lines(ann)
    a, b, c = [p.account_id for p in people]
    # One of the first's two posts, both of the second's.
    export.gone = {f"{a}001", f"{b}001", f"{b}002"}
    search = jobs.start_search(ann)
    assert jobs.run_search(search.id) == "done"
    shown = {r.person.account_id: [p["text"] for p in
                                   r.get_json("content")["posts"]]
             for r in Introduction.query}
    assert shown == {a: [f"post 2 of {a}"],
                     c: [f"post 1 of {c}", f"post 2 of {c}"]}
    # Nobody took the second one's place; the count says two.
    assert _db.session.get(IntroductionSearch, search.id).found == 2
    # The pool forgot the facts too: under four, the person is out.
    assert [p.account_id for p in pool.pool_query()] == [c]


def test_the_posts_are_looked_up_again_only_in_a_newer_export(
        app, model, queued, export):
    ann = _ann(app)
    rows = _found(app, ann, model, queued)
    client = _client(app, ann)
    export.lookups = 0
    first, second = rows[0], rows[1]
    texts = {"message": "Dear you", "for_them": "A part"}
    assert client.post(f"{API}/{first.id}/page", json=texts
                       ).status_code == 200
    assert export.lookups == 0
    number = first.person.account_id
    export.id, export.gone = "export-2", {f"{number}001"}
    body = client.post(f"{API}/{first.id}/page", json=texts).get_json()
    assert export.lookups == 1
    assert [p["text"] for p in body["posts"]] == [f"post 2 of {number}"]
    token = first.page_token
    assert [p["text"] for p in _stranger(app).get(
        f"{API}/page/{token}").get_json()["posts"]] == [f"post 2 of {number}"]
    # All posts of the second are gone: it goes with them.
    number = second.person.account_id
    export.gone = {f"{number}001", f"{number}002"}
    res = _client(app, ann).post(f"{API}/{second.id}/page", json=texts)
    assert res.status_code == 409 and res.get_json()["code"] == "posts_gone"
    assert _db.session.get(Introduction, second.id) is None


def _during_the_choice(app, model, meanwhile):
    """A search of one person (five facts; the introduction rests on the
    first two), with *meanwhile* called while the model chooses. Returns
    the posts of what was stored, by person."""
    ann = _ann(app)
    pool.import_rows([_row(1, facts=5), _row(2, facts=5)])
    _lines(ann)
    search = jobs.start_search(ann)
    model.before["introduction_choice"] = meanwhile
    assert jobs.run_search(search.id) == "done"
    return {r.person.account_id: [p["tweet_id"] for p in
                                  r.get_json("content")["posts"]]
            for r in Introduction.query}


def test_a_new_export_arrives_during_a_search(app, model, queued, export):
    """The refresh has dropped the fact already: the lookup at the end
    has nothing to say about its post."""
    def refreshed():
        export.id, export.gone = "export-2", {"1001"}
        jobs.after_new_export()
        assert len(PublicPerson.query.filter_by(
            account_id="1").one().facts) == 4
    assert _during_the_choice(app, model, refreshed) == {
        "1": ["1002"], "2": ["2001", "2002"]}


def test_an_import_during_a_search_drops_facts(app, model, queued):
    """Also on a server without a copy of the export. Both posts of the
    first person's introduction are gone: it is not stored."""
    def imported():
        pool.import_rows([
            _row(1, facts=[_fact(1, n) for n in (3, 4, 5, 6)]),
            _row(2, facts=[_fact(2, n) for n in (2, 3, 4, 5)])])
    assert _during_the_choice(app, model, imported) == {"2": ["2002"]}


def test_an_export_that_cannot_be_read_stops_a_search_at_the_start(
        app, model, queued, export, monkeypatch):
    from backend.utils import community_archive as ca
    ann = _ann(app)
    _pool(3), _lines(ann)
    asked = []

    def broken(directory, ids):
        asked.append(list(ids))
        raise OSError("the file is damaged")
    monkeypatch.setattr(ca, "fetch_tweets_by_id", broken)
    search = jobs.start_search(ann)
    assert jobs.run_search(search.id) == "failed"
    search = _db.session.get(IntroductionSearch, search.id)
    assert (search.state, search.error) == ("failed", jobs.POSTS_UNCHECKED)
    # One post was asked for, and the model nothing.
    assert [len(ids) for ids in asked] == [1]
    assert model.calls == [] and APICostLog.query.count() == 0


def test_posts_that_cannot_be_looked_up(app, model, queued, export,
                                        monkeypatch):
    from backend.utils import community_archive as ca
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    export.id = "export-2"

    def broken(directory, ids):
        raise OSError("the file is being replaced")
    monkeypatch.setattr(ca, "fetch_tweets_by_id", broken)
    res = _client(app, ann).post(f"{API}/{row.id}/page",
                                 json={"message": "Dear you"})
    assert res.status_code == 503
    assert res.get_json()["code"] == "posts_unchecked"
    assert _db.session.get(Introduction, row.id).page_token is None


# ── One introduction ────────────────────────────────────────────────────

def test_the_users_own_mark(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    client = _client(app, ann)
    url = f"{API}/{row.id}"
    res = client.patch(url, json={"state": "set_aside", "reason": "know_them",
                                  "note": " We met "})
    assert res.status_code == 200 and res.get_json()["state"] == "set_aside"
    assert (row.reason, row.get_text("note")) == ("know_them", "We met")
    assert client.patch(url, json={"state": "set_aside", "reason": None}
                        ).status_code == 200
    assert row.reason is None and row.get_text("note") == ""
    assert client.patch(url, json={"state": "new"}).get_json()[
        "state"] == "new"
    for bad in ({"state": "gone"}, {"state": "set_aside", "reason": "x"},
                {"state": "set_aside", "note": "x" * 501}, None):
        assert client.patch(url, json=bad).status_code == 400
    bea = _ann(app, "bea")
    other = _client(app, bea)
    for method, path in _every_route()[4:]:
        assert other.open(API + path.replace("/1", f"/{row.id}", 1),
                          method=method, json={"message": "x"}
                          ).status_code == 404, path


def test_the_messages_draft(app, model, queued):
    ann = _ann(app)
    _write_profile(ann)
    row = _found(app, ann, model, queued)[0]
    model.calls.clear(), queued.clear()
    client = _client(app, ann)
    url = f"{API}/{row.id}/message"
    assert client.post(url + "/draft").status_code == 202
    assert client.post(url + "/draft").get_json()["message"][
        "state"] == "drafting"
    (name, args), = queued
    assert name == "draft_message" and jobs.run_message(*args) == "done"
    call, = model.calls
    assert call["model"] == "claude-opus-5.5"
    number = row.person.account_id
    assert f"post 1 of {number}" in call["text"]
    assert "SENTINEL" not in call["text"]
    shown = client.get(API).get_json()["introductions"][0]["message"]
    assert shown == {"state": "ready", "message": "Dear you",
                     "for_them": "Your hall, my seeds", "error": None}
    # The person's own text, also over a draft being written.
    client.post(url + "/draft")
    res = client.put(url, json={"message": "Mine", "for_them": ""})
    assert res.get_json()["message"] == {
        "state": "ready", "message": "Mine", "for_them": "", "error": None}
    with pytest.raises(jobs.Gone):
        jobs.run_message(*queued[1][1])
    for bad in ({"message": 5}, {"message": "x" * 2001},
                {"for_them": "x" * 2001}, None):
        assert client.put(url, json=bad).status_code == 400
    # A draft whose worker is gone.
    client.post(url + "/draft")
    row.message_started_at -= timedelta(minutes=16)
    _db.session.commit()
    shown = client.get(API).get_json()["introductions"][0]["message"]
    assert (shown["state"], shown["message"], shown["error"]) == (
        "failed", "Mine", jobs.MESSAGE_FAILED)
    assert client.post(url + "/draft").status_code == 202


# ── The page ────────────────────────────────────────────────────────────

def _page(app, user, row, **texts):
    res = _client(app, user).post(f"{API}/{row.id}/page", json={
        "message": "Dear you", "for_them": "Your hall", **texts})
    assert res.status_code == 200, res.get_json()
    url = res.get_json()["page"]["url"]
    assert url.startswith("https://loore.example/introduction/")
    return url.rsplit("/", 1)[1]


def test_the_page(app, model, queued):
    ann = _ann(app, twitter_id="77", twitter_handle="ann_x")
    row = _found(app, ann, model, queued)[0]
    token = _page(app, ann, row)
    assert len(token) == 32  # 24 random bytes
    res = _stranger(app).get(f"{API}/page/{token}")
    assert res.status_code == 200
    assert res.headers["Cache-Control"] == "private, no-store"
    assert "noindex" in res.headers["X-Robots-Tag"]
    number = row.person.account_id
    assert res.get_json() == {
        "sender": {"name": "ann", "username": "ann", "handle": "ann_x"},
        "title": row.get_json("content")["title"], "message": "Dear you",
        "for_them": "Your hall", "answered": None,
        "posts": [{"text": f"post {n} of {number}",
                   "date": f"2026-05-0{n}",
                   "url": f"https://x.com/someone{number}/status/"
                          f"{number}00{n}"} for n in (1, 2)]}
    # New texts, the same link.
    assert _page(app, ann, row, message="Dear you again") == token
    assert _stranger(app).get(f"{API}/page/{token}").get_json()[
        "message"] == "Dear you again"
    client = _client(app, ann)
    assert client.post(f"{API}/{row.id}/page", json={"message": " "}
                       ).status_code == 400
    res = client.delete(f"{API}/{row.id}/page")
    assert res.status_code == 200 and res.get_json()["page"] is None
    gone = _stranger(app).get(f"{API}/page/{token}")
    assert gone.status_code == 404
    assert gone.headers["Cache-Control"] == "private, no-store"
    assert _stranger(app).post(f"{API}/page/{token}/answer", json={
        "kind": "yes"}).status_code == 404
    # A page made again gets another link.
    assert _page(app, ann, row) != token


def test_the_name_on_the_page(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]

    def named(token, username="ann"):
        shown = next(i for i in _client(app, ann).get(API).get_json()[
            "introductions"] if i["id"] == row.id)["page"]["name"]
        # The account's name is there whatever the chosen one is.
        assert _stranger(app).get(f"{API}/page/{token}").get_json()[
            "sender"] == {"name": shown, "username": username, "handle": ""}
        return shown
    token = _page(app, ann, row)
    assert named(token) == "ann"
    assert _page(app, ann, row, name="  Ann of the garden ") == token
    assert named(token) == "Ann of the garden"
    # New texts without a name keep the one the page has.
    _page(app, ann, row, message="Dear you again")
    assert named(token) == "Ann of the garden"
    client = _client(app, ann)
    for bad in ("", "  ", "x" * 81, "Ann\nof", "Ann\u2028of", 5,
                # Hidden characters: a turned direction, a zero width.
                "Ann\u202eof", "An\u200bn", "Ann\ud800",
                # Posing as Loore, as an address, as somebody's account.
                "Loore", "The LOORE team", "\uff2coore", "@someone",
                "Ann \uff20someone", "https://ann.example", "WWW.ann.example",
                "\ufb03" * 40):
        res = client.post(f"{API}/{row.id}/page", json={
            "message": "Dear you", "name": bad})
        assert res.status_code == 400, repr(bad)
        assert res.get_json()["code"] == "invalid"
    assert named(token) == "Ann of the garden"
    assert _client(app, ann).post(f"{API}/{row.id}/page", json={
        "message": "Dear you", "name": "\uff21nn Lo O\u2019Re"}
    ).get_json()["page"]["name"] == "Ann Lo O\u2019Re"
    # A page shows what the user read when they made it. The account's
    # new name comes with their next update; before that they see it.
    ann.username = "ann2"
    _db.session.commit()
    assert named(token) == "Ann Lo O\u2019Re"
    assert _client(app, ann).get(API).get_json()["sender"][
        "username"] == "ann2"
    _page(app, ann, row)
    assert named(token, "ann2") == "Ann Lo O\u2019Re"
    ann.username = "ann"
    _db.session.commit()
    # A page made again starts from the username.
    _client(app, ann).delete(f"{API}/{row.id}/page")
    assert named(_page(app, ann, row)) == "ann"
    assert named(_page(app, ann, row, name="x" * 80)) == "x" * 80


def test_the_page_is_the_same_for_whoever_holds_the_link(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    token = _page(app, ann, row)
    plain = _stranger(app).get(f"{API}/page/{token}")
    waiting = _ann(app, "dora", listed=False)
    waiting.approved = False
    _db.session.commit()
    res = _client(app, waiting).get(f"{API}/page/{token}")
    assert res.status_code == 200
    assert res.get_json() == plain.get_json()
    # Only the user who made it is told that it is theirs.
    assert _client(app, ann).get(f"{API}/page/{token}").get_json() == {
        **plain.get_json(), "own": True}
    assert "Set-Cookie" not in plain.headers
    # Which page somebody read is not recorded.
    _db.session.expire_all()
    assert token not in (waiting.last_seen_path or "")
    assert token not in (ann.last_seen_path or "")


def test_the_page_of_an_account_that_is_gone(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    token = _page(app, ann, row)
    ann.approved = False
    _db.session.commit()
    assert _stranger(app).get(f"{API}/page/{token}").status_code == 404
    ann.approved, ann.deleted_at = True, datetime.utcnow()
    _db.session.commit()
    assert _stranger(app).get(f"{API}/page/{token}").status_code == 404
    assert _stranger(app).get(f"{API}/page/{'x' * 65}").status_code == 404


def test_the_answer(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    token = _page(app, ann, row)
    url = f"{API}/page/{token}/answer"
    client = _stranger(app)
    for bad in ({}, {"kind": "maybe"}, None,
                {"kind": "yes", "note": "x" * 501}):
        assert client.post(url, json=bad).status_code == 400
    res = client.post(url, json={"kind": "yes", "note": "Come by "})
    assert res.status_code == 200 and res.get_json()["answered"] == "yes"
    shown = _client(app, ann).get(API).get_json()["introductions"][0]
    assert shown["state"] == "written"
    assert (shown["answer"]["kind"], shown["answer"]["note"]) == (
        "yes", "Come by")
    assert shown["answer"]["at"].endswith("Z")
    client = _stranger(app)
    # Given once: the same answer sent twice is one, another is refused,
    # and only "leave me out" may still follow.
    assert client.post(url, json={"kind": "yes", "note": "Come by"}
                       ).status_code == 200
    for other in ({"kind": "no"}, {"kind": "yes", "note": "Or not"}):
        res = client.post(url, json=other)
        assert res.status_code == 409
        assert res.get_json() == {"code": "answered", "error": jobs.ANSWERED}
    assert (row.answer, row.get_text("answer_note")) == ("yes", "Come by")
    assert client.post(url, json={"kind": "leave_out"}).status_code == 200
    assert client.post(url, json={"kind": "leave_out"}).status_code == 200
    assert client.post(url, json={"kind": "no"}).status_code == 409
    assert row.answer == "leave_out" and row.get_text("answer_note") == ""


def test_the_user_cannot_answer_their_own_page(app, model, queued):
    """They hold the link too: no answer in the other person's name, and
    nobody left out of the pool by the user who wrote to them."""
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    token = _page(app, ann, row)
    client = _client(app, ann)
    for kind in jobs.ANSWERS:
        res = client.post(f"{API}/page/{token}/answer", json={"kind": kind})
        assert res.status_code == 403
        assert res.get_json() == {"code": "own_page", "error": (
            "This is your own page. The answer is for the person you wrote "
            "to.")}
    assert row.answer is None and row.state == "new"
    assert row.person.excluded_at is None
    # Another user of Loore may be that person.
    bea = _client(app, _ann(app, "bea", listed=False))
    assert bea.post(f"{API}/page/{token}/answer", json={"kind": "yes"}
                    ).status_code == 200


def test_a_wrong_leave_out_can_be_undone(app, model, queued):
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    person, token = row.person, _page(app, ann, row)
    _stranger(app).post(f"{API}/page/{token}/answer",
                        json={"kind": "leave_out"})
    assert (person.excluded_why, person.excluded_introduction_id) == (
        "asked_on_page", row.id)
    run = app.test_cli_runner().invoke
    listed = run(args=["introductions-pool", "left-out"]).output
    assert listed.endswith(f"  @{person.handle}  asked_on_page  "
                           f"introduction {row.id}\n")
    assert run(args=["introductions-pool", "include", "nobody"]
               ).exit_code != 0
    done = run(args=["introductions-pool", "include",
                     "@" + person.handle.upper()])
    assert done.exit_code == 0, done.output
    _db.session.expire_all()
    assert person.excluded_at is None and person.excluded_why is None
    assert person.excluded_introduction_id is None
    # Their facts come with the next import; until then nobody reads them.
    assert person.facts is None
    assert pool.import_rows([_row(int(person.account_id))])["updated"] == 1
    # What was emptied stays so, the confirmation too, and the user is not
    # shown the same person again.
    assert row.state == "left_out"
    assert _stranger(app).get(f"{API}/page/{token}").get_json()[
        "answered"] == "leave_out"
    assert person.id in [p.id for p in pool.pool_query()]
    assert person.id not in [p.id for p in jobs.people_for(ann)]


def test_answers_have_a_limit(app, model, queued, monkeypatch):
    from backend.routes import introductions as routes
    monkeypatch.setattr(routes, "ANSWER_LIMITS", ((900, 2),))
    ann = _ann(app)
    token = _page(app, ann, _found(app, ann, model, queued)[0])
    url = f"{API}/page/{token}/answer"
    codes = [_stranger(app).post(url, json={"kind": "no"}).status_code
             for _ in range(3)]
    assert codes == [200, 200, 429]


def test_leave_me_out(app, model, queued):
    """One person asks: they are gone for every user, for good."""
    ann, bea, cleo = _ann(app), _ann(app, "bea"), _ann(app, "cleo")
    people = _pool(3)
    rows = {u.username: _found(app, u, model, queued)
            for u in (ann, bea, cleo)}
    person = rows["ann"][0].person
    mine = {name: next(r for r in found if r.public_person_id == person.id)
            for name, found in rows.items()}
    token = _page(app, ann, mine["ann"])
    others = _page(app, bea, mine["bea"])
    jobs.set_state(mine["bea"], "written")
    _db.session.commit()
    ids = {name: r.id for name, r in mine.items()}

    res = _stranger(app).post(f"{API}/page/{token}/answer", json={
        "kind": "leave_out", "note": "never again"})
    blank = {"sender": {"name": "", "username": "", "handle": ""},
             "title": "",
             "message": "", "for_them": "", "posts": [],
             "answered": "leave_out"}
    assert res.status_code == 200 and res.get_json() == blank
    # The link they hold still shows the confirmation, and only that.
    assert _stranger(app).get(f"{API}/page/{token}").get_json() == blank
    again = _stranger(app).post(f"{API}/page/{token}/answer",
                                json={"kind": "yes"})
    assert again.status_code == 409
    _db.session.expire_all()
    # Out of the pool, facts deleted; a later import brings nothing back.
    person = _db.session.get(PublicPerson, person.id)
    assert person.excluded_at and person.facts is None
    assert person.excluded_why == "asked_on_page"
    assert person.excluded_introduction_id == ids["ann"]
    counts = pool.import_rows([_row(int(person.account_id))])
    assert counts["excluded"] == 1 and person.facts is None
    assert pool.pool_query().count() == len(people) - 1
    assert person.display_name is None
    # Cleo had not written: gone. Ann and Bea had: they are told, and
    # nothing about the person is left, in the rows or in the answers.
    assert _db.session.get(Introduction, ids["cleo"]) is None
    assert _stranger(app).get(f"{API}/page/{others}").status_code == 404
    for user in (ann, bea):
        row = _db.session.get(Introduction, ids[user.username])
        assert {c.name for c in Introduction.__table__.columns
                if getattr(row, c.name) is not None} - {
                    "answer", "answered_at", "page_token"} == {
            "id", "user_id", "search_id", "public_person_id", "position",
            "state", "state_at", "created_at"}
        client = _client(app, user)
        body = client.get(API).get_json()
        shown = next(i for i in body["introductions"] if i["id"] == row.id)
        assert shown == {
            "id": row.id, "search_id": row.search_id,
            "position": row.position, "state": "left_out",
            "created_at": row.created_at.isoformat() + "Z"}
        assert person.handle not in json.dumps(body)
        # Every route that would change it refuses.
        for method, path in _every_route()[4:]:
            res = client.open(API + path.replace("/1", f"/{row.id}", 1),
                              method=method, json={"message": "Please",
                                                   "state": "new"})
            assert res.status_code == 409, path
            assert res.get_json() == {"code": "left_out",
                                      "error": jobs.LEFT_OUT}
        assert person.id not in [p.id for p in jobs.people_for(user)]


@pytest.mark.parametrize("state, content", [
    ("left_out", "kept"), ("new", None), ("written", None)])
def test_a_row_that_was_not_emptied_whole(app, model, queued, state, content):
    """Whatever two transactions left of an introduction with somebody who
    asked to be left out: the user's page works, the link does not."""
    ann = _ann(app)
    rows = _found(app, ann, model, queued)
    row, number = rows[0], rows[0].id
    token = _page(app, ann, row)
    row.state = state
    if content is None:
        row.content = None
    _db.session.commit()
    res = _client(app, ann).get(API)
    assert res.status_code == 200
    assert next(i for i in res.get_json()["introductions"]
                if i["id"] == number) == {
        "id": number, "search_id": row.search_id, "position": 1,
        "state": "left_out", "created_at": row.created_at.isoformat() + "Z"}
    assert "asked to be left out" in "".join(jobs.iter_export_part(ann))
    for method, path in _every_route()[4:]:
        assert _client(app, ann).open(
            API + path.replace("/1", f"/{number}", 1), method=method,
            json={"message": "Please"}).status_code == 409, path
    assert _stranger(app).get(f"{API}/page/{token}").status_code == 404
    for kind in ("yes", "leave_out"):
        assert _stranger(app).post(f"{API}/page/{token}/answer", json={
            "kind": kind}).status_code == 404


def test_the_user_is_not_shown_to_themselves(app):
    """By the X account, and by the handle the account was pre-filled
    from: whoever signs in by email has only that."""
    people = _pool(3)
    ann = _ann(app, prefilled_handle="@SomeOne1000")
    bea = _ann(app, "bea", twitter_id="1001", twitter_handle="other")
    assert [p.id for p in jobs.people_for(ann)] == [
        p.id for p in people[1:]]
    assert [p.id for p in jobs.people_for(bea)] == [people[0].id,
                                                    people[2].id]


def test_left_out_while_a_search_runs(app, model, queued):
    ann = _ann(app)
    _pool(3), _lines(ann)
    search = jobs.start_search(ann)

    def leave():
        pool.exclude(PublicPerson.query.filter_by(account_id="1001").one(),
                     "asked")
        _db.session.commit()
    model.before["introduction_choice"] = leave
    assert jobs.run_search(search.id) == "done"
    assert sorted(r.person.account_id for r in Introduction.query) == [
        "1000", "1002"]


def test_an_error_report_never_has_the_token():
    from backend import _drop_query_strings
    from backend.utils.error_privacy import scrub_text
    assert scrub_text("Exception on /api/introductions/page/abc_1-x/answer "
                      "[POST]") == ("Exception on /api/introductions/page/"
                                    ":token/answer [POST]")
    event = {"request": {"url": f"https://loore.example{API}/page/abc_1-x",
                         "headers": {"Referer": "https://loore.example/"
                                                "introduction/abc_1-x?a=1"}}}
    _drop_query_strings(event)
    assert "abc_1-x" not in json.dumps(event)
    assert scrub_text("/api/introductions/7/page") == (
        "/api/introductions/7/page")


def test_the_page_in_the_web_app(app, tmp_path):
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_text("<html><head><title>Loore</title>"
                                      "</head><body></body></html>")
    app.config["FRONTEND_BUILD_DIR"] = str(build)
    res = _stranger(app).get("/introduction/abc_DEF-123")
    assert res.status_code == 200 and b"<title>Loore</title>" in res.data
    assert res.headers["Cache-Control"] == "private, no-store"
    assert "noindex" in res.headers["X-Robots-Tag"]


def test_nginx_sends_the_page_to_the_app():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for name in ("nginx.txt", "nginx-staging.txt"):
        pattern = re.search(r'location ~ "(\^/\(\?:@.*?)" \{',
                            (root / "configs" / name).read_text()).group(1)
        for path in ("/introduction/abc_DEF-123", "/invitation/abc"):
            assert re.search(pattern, path), (name, path)
        for path in ("/introductions", "/introduction/", "/introduction/a/b"):
            assert not re.search(pattern, path), (name, path)
