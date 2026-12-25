"""With the switches of the new features off, the server answers as it did
before they were built: the account's data has no key of theirs, the Share
page's list says nothing new, a saved entry's answer says nothing of who
reads it, and Save on the edit form goes by #799 and #1008 alone, without the
rules that came with Circles. Their scheduled jobs ask the database nothing,
and a worker loads nothing for them. An odd value in one of their lists of
accounts switches nothing on and stops nothing.

The whole app and the people of test_circles_review; no model is called.
"""
import importlib.util
import sys
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from backend import config
from backend.extensions import db as _db
from backend.models import Node, ShareDraft
from backend.tests.module_stubs import import_fresh, stub_module
from backend.tests.test_circles_review import (  # noqa: F401 (fixture)
    _client, _user, app)

# What each switch adds to the account's data (GET /api/dashboard/).
KEYS = {
    "CIRCLES_V1": {"circles_enabled"},
    "LIVE_CALL_V1": {"live_call"},
    "INTRODUCTIONS_V1": {"introductions_available"},
    "SHARE_SUGGEST_V1": {"share_suggest_available"},
    "YEAR_V1": {"year_v1_enabled", "year_line"},
    "FIX_REQUESTS_V1": {"fix_requests_enabled", "has_fix_requests"},
}


# The lists of accounts a feature is on for before it is on for everyone.
LISTS = ("CIRCLES_USER_IDS", "INTRODUCTIONS_USER_IDS", "LIVE_CALL_USER_IDS",
         "SHARE_SUGGEST_USER_IDS", "ERRANDS_USER_IDS")


@pytest.mark.parametrize("value, ids", [
    ("", set()), ("12, 34", {12, 34}), ("12,,34,", {12, 34}),
    ("12;34", set()), ("all", set()), ("sage,12", {12}), ("-1", set())])
def test_a_list_of_accounts_leaves_out_what_is_no_number(
        monkeypatch, value, ids):
    """The server starts with any value of the five."""
    for name in LISTS:
        monkeypatch.setenv(name, value)
    spec = importlib.util.spec_from_file_location("config_again",
                                                  config.__file__)
    again = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(again)
    assert [getattr(again.Config, name) for name in LISTS] == [ids] * 5


@pytest.fixture
def off(app):  # noqa: F811
    from backend.utils import privacy
    app.config["CIRCLES_USER_IDS"] = set()
    for name in (*KEYS, "OWN_HOME_V1", "ERRANDS_V1"):
        app.config[name] = False
    privacy._pointers_seen.update(any=False, at=0.0)
    yield app
    privacy._pointers_seen.update(any=False, at=0.0)


def _account(app):  # noqa: F811
    res = _client(app, "anna").get("/api/dashboard/?profile=0")
    assert res.status_code == 200, res.get_json()
    return set(res.get_json()["user"])


def test_the_accounts_data_has_a_key_of_a_feature_only_while_it_is_on(off):
    before = _account(off)
    for switch, keys in KEYS.items():
        off.config[switch] = True
        assert _account(off) - before == keys, switch
        off.config[switch] = False
    assert _account(off) == before


def _published(app):  # noqa: F811
    share = ShareDraft(user_id=_user("anna").id, share_type="insight",
                       status="draft")
    share.set_content("The bus was late.")
    _db.session.add(share)
    _db.session.commit()
    anna = _client(app, "anna")
    res = anna.post(f"/api/share/{share.id}/publish", json={})
    assert res.status_code == 200, res.get_json()
    return anna, share.id, res.get_json()


def test_the_share_pages_list_is_as_it_was(off):
    anna, share_id, published = _published(off)
    data = anna.get("/api/share").get_json()
    assert set(data) == {"shares"}
    assert data["shares"] == [published]
    assert set(published) == {
        "id", "share_type", "content", "status", "source_node_id",
        "public_node_id", "permalink", "created_at", "updated_at",
        "published_at", "revoked_at"}
    refused = anna.patch(f"/api/share/{share_id}", json={"content": "x"})
    assert (refused.status_code, refused.get_json()["error"]) == (
        409, "Revoke before editing a published share")


def test_with_suggestions_the_list_says_who_reads_each(off):
    anna, share_id, _published_one = _published(off)
    off.config.update(SHARE_SUGGEST_V1=True, SHARE_SUGGEST_FOR_ALL=True)
    data = anna.get("/api/share").get_json()
    assert (data["can_publish"], data["shares"][0]["read_by"],
            data["shares"][0]["suggestion_id"]) == (True, "everybody", None)
    refused = anna.patch(f"/api/share/{share_id}", json={"content": "x"})
    assert refused.get_json()["error"] == "Take it back before you change it."


@pytest.mark.parametrize("circles", [False, True])
def test_a_second_save_goes_by_the_rules_of_circles_only_where_there_are_any(
        off, circles):
    """Save with a new text and AI usage None; the answer is lost. In
    another tab the entry goes back to Chat, and Save is pressed again.
    #1008 lets that press through, as it opens nothing. With Circles what
    the author changed since stays (test_send_once_shared)."""
    if circles:
        off.config["CIRCLES_V1"] = True
    anna = _client(off, "anna")
    entry = anna.post("/api/nodes/", json={
        "content": "Old.", "privacy_level": "private",
        "ai_usage": "chat"}).get_json()["id"]

    def save(**changes):
        return anna.put(f"/api/nodes/{entry}", json={
            "content": "New.", "base_content": "Old.",
            "privacy_level": "private", "ai_usage": "none", **changes})
    assert save().status_code == 200
    assert save(base_content="New.", ai_usage="chat").status_code == 200
    assert save().status_code == (409 if circles else 200)
    _db.session.expire_all()
    assert _db.session.get(Node, entry).ai_usage == (
        "chat" if circles else "none")


@pytest.mark.parametrize("circles", [False, True])
def test_the_answer_to_a_new_entry_speaks_of_sharing_only_with_circles(
        off, circles):
    off.config["CIRCLES_V1"] = circles
    answer = _client(off, "anna").post("/api/nodes/", json={
        "content": "A note.", "privacy_level": "private",
        "ai_usage": "chat"}).get_json()
    assert ("audience_set" in answer) is circles


@pytest.mark.parametrize("circles", [False, True])
def test_a_conversation_begins_at_the_level_circles_only_with_circles(
        off, circles):
    off.config["CIRCLES_V1"] = circles
    res = _client(off, "anna").post("/api/textmode/start", json={
        "content": "A note.", "privacy_level": "circles",
        "ai_usage": "chat", "auto_generate": False})
    if circles:
        assert res.status_code == 202, res.get_json()
    else:
        assert (res.status_code, res.get_json()) == (
            400, {"error": "Invalid privacy_level: circles"})


def test_the_new_scheduled_jobs_ask_the_database_nothing(off, monkeypatch):
    from backend.tasks import errands, introductions
    # The two modules once more, with a decorator that leaves their jobs
    # functions: other test files put a stand-in for celery there.
    stand_in = MagicMock(flask_app=off)
    stand_in.celery.task = lambda *args, **options: (lambda job: job)
    stub_module(monkeypatch, "backend.celery_app", stand_in)
    jobs = [getattr(import_fresh(monkeypatch, tasks.__name__), job)
            for tasks, job in ((errands, "poll_errands"),
                               (introductions, "next_requests"))]
    asked = []

    def record(conn, cursor, statement, *_):
        asked.append(statement)
    event.listen(_db.engine, "before_cursor_execute", record)
    try:
        assert [job() for job in jobs] == [0, 0]
    finally:
        event.remove(_db.engine, "before_cursor_execute", record)
    assert asked == []


def test_a_worker_loads_the_providers_ahead_only_where_there_are_calls(
        monkeypatch):
    from backend import celery_app
    config = celery_app.flask_app.config
    # From here on an import of it fails.
    monkeypatch.setitem(sys.modules, "anthropic.resources", None)
    monkeypatch.setitem(config, "LIVE_CALL_V1", False)
    celery_app._load_provider_clients()
    monkeypatch.setitem(config, "LIVE_CALL_V1", True)
    with pytest.raises(ImportError):
        celery_app._load_provider_clients()
