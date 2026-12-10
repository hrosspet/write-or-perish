"""The admin "Infer intentions" route since A.167: one run read in
windows, whose merge reads the person's own versions of their list, so a
version the user wrote, restored or had updated in a conversation is no
reason to ask any more (#412's dialog is gone). The route starts the run,
refuses a synchronous one and a second run, and cancels the one under way
first when asked. The Users-tab column shows a run under way, a run that
failed with its sentence, and a run whose list was not saved because the
person saved theirs meanwhile ("kept")."""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_prefill_consent import app, users, _login, _db  # noqa: F401
from backend.models import (
    APICostLog, IntentionsRun, ProfileBatchJob, UserArtifact)

SECRET = "my private intention text"


def _version(user, generated_by, tokens_used=0, created_at=None):
    a = UserArtifact(user_id=user.id, kind="intentions", title="Intentions",
                     generated_by=generated_by, tokens_used=tokens_used)
    if created_at:
        a.created_at = created_at
    a.set_content(SECRET)
    _db.session.add(a)
    _db.session.commit()
    return a


@pytest.fixture
def runs(monkeypatch):
    """The run's start (utils/intentions_windows.start_run) and the
    admin's cancel, recorded; nothing reads or sends anything."""
    import backend.tasks.intentions as it
    from backend.utils import intentions_windows as iw
    calls = {"started": [], "cancels": [], "refuse": None}

    def start_run(user, letter_draft_id=None):
        if calls["refuse"] is not None:
            raise calls["refuse"]
        run = IntentionsRun(user_id=user.id, state="running",
                            started_at=datetime.utcnow(),
                            details={"phase": "rendering", "models": {
                                "windows": "gpt-6-luna",
                                "merge": "claude-opus-5.5"}})
        _db.session.add(run)
        _db.session.commit()
        calls["started"].append(user.id)
        return run
    monkeypatch.setattr(iw, "start_run", start_run)
    monkeypatch.setattr(it, "cancel_pending_intentions", lambda uid: (
        calls["cancels"].append(uid) or {"cancelled": 1, "errors": []}))
    return calls


def _post(app, users, body):  # noqa: F811
    client = app.test_client()
    _login(client, users["admin"].id)
    return client.post(f"/api/admin/users/{users['tw'].id}/infer_intentions",
                       json=body)


@pytest.mark.parametrize("author", ["user", "revert", "claude-opus-5.5"])
def test_a_users_own_version_starts_the_run_without_asking(app, users, runs, author):  # noqa: F811
    _version(users["tw"], author)
    resp = _post(app, users, {})
    assert resp.status_code == 202, resp.get_json()
    body = resp.get_json()
    assert body["run"]["state"] == "running" and body["run_id"]
    assert runs["started"] == [users["tw"].id]
    assert runs["cancels"] == []
    assert SECRET not in resp.get_data(as_text=True)


def test_there_is_no_synchronous_run(app, users, runs):  # noqa: F811
    resp = _post(app, users, {"mode": "sync", "cancel_pending": True})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "intentions_no_sync"
    assert runs["started"] == [] and runs["cancels"] == []


def test_cancel_pending_cancels_the_run_under_way_first(app, users, runs):  # noqa: F811
    resp = _post(app, users, {"cancel_pending": True})
    assert resp.status_code == 202
    assert resp.get_json()["cancelled"] == 1
    assert runs["cancels"] == [users["tw"].id]
    assert runs["started"] == [users["tw"].id]


def test_a_run_that_cannot_start_says_why(app, users, runs):  # noqa: F811
    from backend.utils import intentions_windows as iw
    runs["refuse"] = iw.Refused(iw.BUSY, code="intentions_running")
    resp = _post(app, users, {})
    assert resp.status_code == 409
    assert resp.get_json() == {"error": iw.BUSY, "code": "intentions_running",
                               "cancelled": 0, "errors": []}


def test_the_column_shows_a_run_dropped_for_the_users_version(app, users):  # noqa: F811
    """A cost row marked kept, a batch of the earlier path marked kept:
    "kept". A newer version ends the state."""
    from backend.models import User
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    now = datetime.utcnow()
    kept, kept_item = users["tw"], users["mail"]
    for u in (kept, kept_item):
        _version(u, "user", created_at=now - timedelta(hours=2))
    _db.session.add(APICostLog(
        user_id=kept.id, model_id="m", request_type="intentions_infer",
        request_ref=KEPT_USER_EDIT_REF, input_tokens=1, output_tokens=1,
        cost_microdollars=1, created_at=now - timedelta(minutes=5)))
    _db.session.add(ProfileBatchJob(
        provider_key="anthropic", batch_id="b-k", status="collected",
        items=[{"custom_id": f"int-u{kept_item.id}", "user_id": kept_item.id,
                "kind": "intentions", "kept_user_edit": True}],
        submitted_at=now - timedelta(hours=3), collected_at=now - timedelta(minutes=5)))
    _db.session.commit()
    client = app.test_client()
    _login(client, users["admin"].id)

    def states():
        rows = client.get("/api/admin/users").get_json()["users"]
        return {r["username"]: (r["intentions"] or {}).get("state") for r in rows}
    assert states()[kept.username] == "kept"
    assert states()[kept_item.username] == "kept"
    _version(User.query.get(kept.id), "user")
    assert states()[kept.username] == "complete"


def test_the_column_follows_the_runs(app, users):  # noqa: F811
    """A run under way: "generating" with its phase and models; a run that
    failed: "failed" with its sentence; a run the admin cancelled changes
    nothing; a version saved after a failure ends it."""
    from backend.models import User
    now = datetime.utcnow()
    tw, mail = users["tw"], users["mail"]
    _version(tw, "claude-opus-5.5", tokens_used=10,
             created_at=now - timedelta(days=1))
    _db.session.add_all([
        IntentionsRun(user_id=tw.id, state="running",
                      started_at=now - timedelta(minutes=10),
                      details={"phase": "windows", "note": "3 windows sent.",
                               "models": {"windows": "claude-haiku-5.5",
                                          "merge": "claude-opus-5.5"},
                               "cost_microdollars": 0}),
        IntentionsRun(user_id=mail.id, state="failed",
                      started_at=now - timedelta(hours=3),
                      finished_at=now - timedelta(hours=2),
                      details={"error": "Missing window lists."}),
        IntentionsRun(user_id=mail.id, state="cancelled",
                      started_at=now - timedelta(hours=1),
                      finished_at=now - timedelta(minutes=30), details={}),
    ])
    _db.session.commit()
    client = app.test_client()
    _login(client, users["admin"].id)

    def column():
        rows = client.get("/api/admin/users").get_json()["users"]
        return {r["username"]: r["intentions"] or {} for r in rows}
    shown = column()
    assert shown[tw.username]["state"] == "generating"
    run = shown[tw.username]["run"]
    assert run["phase"] == "windows" and run["source"] == "admin"
    assert run["models"] == {"windows": "claude-haiku-5.5",
                             "merge": "claude-opus-5.5"}
    assert set(run) <= {"id", "state", "started_at", "finished_at", "note",
                        "error", "phase", "models", "source", "cost_usd"}
    assert shown[mail.username]["state"] == "failed"
    assert shown[mail.username]["error"] == "Missing window lists."
    _version(User.query.get(mail.id), "user")
    assert column()[mail.username]["state"] == "complete"
