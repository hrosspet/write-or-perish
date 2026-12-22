"""/api/alchemy (A.230, routes/alchemy): who reaches it, the page's data,
the walk, the person's own words, and the start of a meeting in Text. Runs
create_app() on sqlite in memory; the reply job is stubbed, so nothing
reaches a broker or a model."""
import importlib
import types

import pytest
from flask import g

import backend.tests.test_request_body_limits as _base
from backend.extensions import db as _db
from backend.models import (
    AlchemyPath, AlchemyStep, Node, NodeContextArtifact, User, UserArtifact,
)
from backend.tests.alchemy_garden import add_garden, met
from backend.utils import alchemy as al

real_app = _base.app


@pytest.fixture
def app(real_app):
    real_app.config.update(ALCHEMY_V1=True, ALCHEMY_FOR_ALL=False)
    _db.session.add_all([
        User(username=n, email=f"{n}@example.com", approved=True,
             plan="alpha") for n in ("ben", "cleo", "dora")])
    _db.session.commit()
    real_app.config["ALCHEMY_USER_IDS"] = {_id("ben"), _id("cleo")}
    return real_app


@pytest.fixture
def queued(monkeypatch):
    lc = importlib.import_module("backend.tasks.llm_completion")
    jobs = []

    class _Task:
        def delay(self, *a, **k):
            jobs.append(a)
            return types.SimpleNamespace(id=f"t{len(jobs)}")
        apply_async = delay

    monkeypatch.setattr(lc, "generate_llm_response", _Task())
    return jobs


def _id(name):
    return User.query.filter_by(username=name).one().id


def call(app, name, method, url, body=None):
    g.pop("_login_user", None)
    client = app.test_client()
    if name:
        with client.session_transaction() as sess:
            sess["_user_id"] = str(_id(name))
            sess["_fresh"] = True
    out = client.open("/api/alchemy" + url, method=method, json=body)
    _db.session.expire_all()
    return out


def _begin(app, name="ben"):
    out = call(app, name, "POST", "/paths", {"source_id": add_garden().id})
    assert out.status_code == 201, out.get_json()
    return out.get_json()["path"]


def _step(path_id, key="s001.1"):
    path = _db.session.get(AlchemyPath, path_id)
    passage = next(p for p in _passages(path) if p.key == key)
    step = met(path, passage)
    _db.session.commit()
    return step.id


def _passages(path):
    from backend.models import AlchemyPassage
    return AlchemyPassage.query.filter_by(source_id=path.source_id).all()


# ── Who reaches it ──────────────────────────────────────────────────────

def test_only_those_let_in_reach_it(app):
    assert call(app, "ben", "GET", "/").status_code == 200
    assert call(app, "dora", "GET", "/").status_code == 404
    assert call(app, None, "GET", "/").status_code == 401
    app.config["ALCHEMY_V1"] = False
    assert call(app, "ben", "GET", "/").status_code == 404
    # Every route has the same gate.
    rules = [r for r in app.url_map.iter_rules()
             if r.rule.startswith("/api/alchemy")]
    assert len(rules) >= 6
    for rule in rules:
        url = rule.rule.replace("/api/alchemy", "", 1)
        for name in ("path_id", "step_id", "source_id"):
            url = url.replace(f"<int:{name}>", "1")
        for method in rule.methods - {"HEAD", "OPTIONS"}:
            assert call(app, "ben", method, url, {}).status_code == 404


def test_nobody_reaches_another_persons_walk(app, queued):
    path = _begin(app)
    step = _step(path["id"])
    for method, url, body in (
            ("PATCH", f"/paths/{path['id']}", {"state": "ended"}),
            ("DELETE", f"/paths/{path['id']}", None),
            ("POST", f"/paths/{path['id']}/meet", {"content": "Hello"}),
            ("PATCH", f"/steps/{step}", {"my_words": "Mine now"})):
        assert call(app, "cleo", method, url, body).status_code == 404
    assert AlchemyPath.query.one().state == "active" and not queued
    assert call(app, "cleo", "GET", "/").get_json()["path"] is None


# ── The page and the walk ───────────────────────────────────────────────

def test_the_page_before_and_after_the_start(app):
    source = add_garden()
    page = call(app, "ben", "GET", "").get_json()
    assert page["path"] is None and page["paths"] == []
    assert page["sources"] == [{
        "id": source.id, "title": "Keeping a Small Garden",
        "author": "the keeper of plot nine",
        "url": "https://example.org/garden", "kind": "book",
        "status": "ready", "status_text": None,
        "warnings": "The keeper warns people with a bad back.",
        "warnings_url": None}]
    out = call(app, "ben", "POST", "/paths",
               {"source_id": source.id, "about_me": " My back hurts. "})
    assert out.status_code == 201
    page = call(app, "ben", "GET", "/").get_json()
    path = page["path"]
    assert path == out.get_json()["path"]
    assert path["state"] == "active" and path["note"] == ""
    assert [(x["name"], x["open"]) for x in path["locks"]] == [
        ("storm", False), ("ladder", False)]
    # Nothing of the lists, the levels and the pauses that are gone.
    assert set(page) == {"sources", "path", "paths"}
    assert set(path) == {
        "id", "source_id", "state", "started_at", "about_me", "note",
        "locks", "trying", "pairs", "meetings", "instructions_kind"}
    assert path["about_me"] == "My back hurts."
    assert path["trying"] == path["pairs"] == path["meetings"] == []
    assert path["instructions_kind"] == "my-instructions"
    assert page["paths"] == [{
        "id": path["id"], "source_id": source.id, "state": "active",
        "started_at": path["started_at"]}]


def test_what_the_person_wrote_and_the_note_can_be_changed(app):
    url = f"/paths/{_begin(app)['id']}"
    path = call(app, "ben", "PATCH", url, {
        "about_me": "A bad back.", "note": "Ask about the bench."}
        ).get_json()["path"]
    assert (path["about_me"], path["note"], path["state"]) == (
        "A bad back.", "Ask about the bench.", "active")
    path = call(app, "ben", "PATCH", url, {"note": ""}).get_json()["path"]
    assert (path["about_me"], path["note"]) == ("A bad back.", "")
    for bad in ({"note": "x" * 601}, {"about_me": "x" * 5001},
                {"note": 5}, {}):
        out = call(app, "ben", "PATCH", url, bad)
        assert out.status_code == 400 and out.get_json()["text"]
    assert AlchemyPath.query.one().about_me == "A bad back."


def test_the_note_names_the_passages_the_guide_keeps_keys_of(app):
    url = f"/paths/{_begin(app)['id']}"
    note = ("They liked sit on the bench (x001); next s001.1, not "
            "`s005.1`. Left out: x404, s001.10, my-x001 and x001.html.")
    path = AlchemyPath.query.one()
    al.leave_note(path, 7, note)
    _db.session.commit()
    read = ("They liked sit on the bench; next On water, not The storm "
            "watch. Left out: x404, s001.10, my-x001 and x001.html.")
    page = call(app, "ben", "GET", "/").get_json()["path"]
    assert page["note"] == read
    from backend.models import User
    export = "".join(al.iter_export(User.query.filter_by(
        username="ben").one()))
    assert read in export and "(x001)" not in export
    # Saved as it was, the guide keeps its keys; changed, it is theirs.
    call(app, "ben", "PATCH", url, {"note": read})
    path = AlchemyPath.query.one()
    assert (path.note, path.note_meeting_id) == (note, 7)
    call(app, "ben", "PATCH", url, {"note": read + " Yes."})
    path = AlchemyPath.query.one()
    assert (path.note, path.note_meeting_id) == (read + " Yes.", None)


def test_a_note_that_is_longer_with_names_can_be_changed(app):
    url = f"/paths/{_begin(app)['id']}"
    al.leave_note(AlchemyPath.query.one(), 7, "s002.1, " * 75)
    _db.session.commit()
    shown = call(app, "ben", "GET", "/").get_json()["path"]["note"]
    assert "s002.1" not in shown and len(shown) > al.NOTE_MAX + 1
    out = call(app, "ben", "PATCH", url, {"note": shown.strip()[:-1]})
    assert out.status_code == 200, out.get_json()



def test_a_note_does_not_grow_with_every_save(app):
    url = f"/paths/{_begin(app)['id']}"
    al.leave_note(AlchemyPath.query.one(), 7, "s002.1, " * 75)
    _db.session.commit()
    for _ in range(8):
        shown = call(app, "ben", "GET", "/").get_json()["path"]["note"]
        keys = ("s002.1, " * len(shown))[:al.NOTE_SHOWN_MAX].strip()
        most = min(len(shown), al.NOTE_SHOWN_MAX)
        out = call(app, "ben", "PATCH", url, {"note": keys[:most]})
        assert out.status_code == 200, out.get_json()
        assert len(AlchemyPath.query.one().note) <= al.NOTE_SHOWN_MAX
    out = call(app, "ben", "PATCH", url,
               {"note": "a" * (al.NOTE_SHOWN_MAX + 1)})
    assert out.status_code == 400


def test_what_the_guide_set_aside_comes_back_on_the_page(app):
    path = _begin(app)
    walk = AlchemyPath.query.one()
    earlier = met(walk, _passages(walk)[0], 7).id
    step = _step(path["id"])
    passage = _db.session.get(AlchemyStep, step).passage
    row, left = al.set_aside(AlchemyPath.query.one(), passage)
    _db.session.commit()
    assert (row.id, left) == (step, True)
    page = call(app, "ben", "GET", "/").get_json()["path"]
    assert [p["state"] for p in page["pairs"]] == ["set_aside"]
    assert {s.id for s in AlchemyStep.query.filter_by(
        state="set_aside")} == {earlier, step}
    call(app, "ben", "PATCH", f"/steps/{step}", {"state": "met"})
    assert {s.state for s in AlchemyStep.query} == {"met"}


def test_two_books_at_once_and_an_ended_walk(app):
    first = _begin(app)
    second = call(app, "ben", "POST", "/paths", {
        "source_id": add_garden(slug="other").id}).get_json()["path"]
    assert second["instructions_kind"] == "my-instructions-other"
    page = call(app, "ben", "GET", "/").get_json()
    assert page["path"]["id"] == second["id"]
    assert [p["id"] for p in page["paths"]] == [second["id"], first["id"]]
    named = call(app, "ben", "GET", f"/?path={first['id']}").get_json()
    assert named["path"]["id"] == first["id"]
    for one in (first, second):
        call(app, "ben", "PATCH", f"/paths/{one['id']}", {"state": "ended"})
    page = call(app, "ben", "GET", "/").get_json()
    assert page["path"] is None
    assert {p["state"] for p in page["paths"]} == {"ended"}
    # Named, an ended walk is there: to look at, take up again or delete.
    named = call(app, "ben", "GET", f"/?path={first['id']}").get_json()
    assert named["path"]["state"] == "ended"
    out = call(app, "ben", "PATCH", f"/paths/{first['id']}",
               {"state": "active"}).get_json()
    assert out["path"]["state"] == "active"
    # Another person's walk is not named by its id.
    assert call(app, "cleo", "GET", f"/?path={first['id']}"
                ).get_json()["path"] is None


def test_refusals_carry_a_sentence(app):
    source = add_garden()
    url = "/paths"
    long = call(app, "ben", "POST", url, {
        "source_id": source.id, "about_me": "x" * 5001})
    assert long.status_code == 400 and " " in long.get_json()["text"]
    assert call(app, "ben", "POST", url,
                {"source_id": 999}).status_code == 404
    out = call(app, "ben", "POST", url, {"source_id": source.id})
    assert out.status_code == 201
    again = call(app, "ben", "POST", url, {"source_id": source.id})
    assert again.status_code == 409 and " " in again.get_json()["text"]


def test_ending_and_deleting(app):
    path = _begin(app)
    url = f"/paths/{path['id']}"
    assert call(app, "ben", "PATCH", url, {"state": "ended"}
                ).get_json()["path"]["state"] == "ended"
    assert call(app, "ben", "GET", "/").get_json()["path"] is None
    _step(path["id"])
    assert call(app, "ben", "DELETE", url).status_code == 204
    assert AlchemyPath.query.count() == AlchemyStep.query.count() == 0


# ── The person's own words ──────────────────────────────────────────────

def _document(name="ben"):
    row = UserArtifact.latest_for(_id(name), "my-instructions")
    return row.get_content() if row else None


def test_words_on_the_page_are_a_line_of_my_instructions(app):
    path = _begin(app)
    url = f"/steps/{_step(path['id'])}"
    out = call(app, "ben", "PATCH", url, {"my_words": " Slow\n is enough. "})
    assert out.get_json()["step"]["my_words"] == "Slow is enough."
    assert out.get_json()["step"]["state"] == "mine"
    assert _document().startswith(
        "- Slow is enough. ([On water](https://example.org/garden#s1), ")
    # Changed: the line is replaced, the earlier one is in the history.
    call(app, "ben", "PATCH", url, {"my_words": "Slowly."})
    assert _document().startswith("- Slowly. (") and "\n" not in _document()
    assert UserArtifact.query.count() == 2
    call(app, "ben", "PATCH", url, {"state": "set_aside"})
    assert AlchemyStep.query.one().state == "set_aside"
    call(app, "ben", "PATCH", url, {"state": "met"})
    assert AlchemyStep.query.one().state == "mine"
    call(app, "ben", "PATCH", url, {"my_words": ""})
    step = AlchemyStep.query.one()
    assert (step.state, step.my_words, _document()) == ("met", None, "")
    for bad in ({}, {"state": "trying"}, {"my_words": 7},
                {"my_words": "x" * 1001}, {"found_before": "yes"}):
        assert call(app, "ben", "PATCH", url, bad).status_code == 400


def test_i_already_do_this(app):
    path = _begin(app)
    url = f"/steps/{_step(path['id'], 'x001')}"
    out = call(app, "ben", "PATCH", url, {
        "my_words": "I sit there every morning.", "found_before": True})
    assert out.get_json()["step"] == {
        "step_id": int(url.split("/")[-1]), "state": "mine",
        "my_words": "I sit there every morning.", "found_before": True}
    pair = call(app, "ben", "GET", "/").get_json()["path"]["pairs"][0]
    assert pair["found_before"] is True
    assert pair["section_title"] == "sit on the bench"
    # It is what they do, not yet an instruction of theirs.
    assert _document() is None
    out = call(app, "ben", "PATCH", url, {"my_words": ""}).get_json()
    assert out["step"]["found_before"] is False


# ── A meeting in Text ───────────────────────────────────────────────────

def test_a_meeting_starts_a_private_thread_with_the_reply(app, queued):
    path = _begin(app)
    out = call(app, "ben", "POST", f"/paths/{path['id']}/meet",
               {"content": "I watered the beds."})
    assert out.status_code == 202
    ids = out.get_json()
    root, first, reply = (_db.session.get(Node, ids[k]) for k in (
        "thread_id", "node_id", "task_node_id"))
    assert root.get_prompt_key() == "alchemy" and root.parent_id is None
    assert (first.parent_id, reply.parent_id) == (root.id, first.id)
    assert {n.privacy_level for n in (root, first, reply)} == {"private"}
    assert first.get_content() == "I watered the beds."
    pin = NodeContextArtifact.query.filter_by(
        artifact_type=al.PIN_TYPE).one()
    assert (pin.node_id, pin.artifact_id) == (root.id, path["id"])
    assert len(queued) == 1 and reply.llm_task_status == "pending"
    meeting = call(app, "ben", "GET", "/").get_json()["path"]["meetings"]
    assert [(m["node_id"], m["title"]) for m in meeting] == [
        (first.id, "I watered the beds.")]


def test_a_person_without_ai_gets_the_usual_refusal(app, queued):
    path = _begin(app)
    User.query.filter_by(username="ben").one().default_ai_usage = "none"
    _db.session.commit()
    out = call(app, "ben", "POST", f"/paths/{path['id']}/meet",
               {"content": "Hello"})
    assert out.status_code == 403 and Node.query.count() == 0
