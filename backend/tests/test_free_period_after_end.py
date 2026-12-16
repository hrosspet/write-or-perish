"""After the free period ends (#849, the Beta walk of 2026-12-12): the
dialog says "You can read your letter and your first reflection either
way".

An account whose period ended without a subscription is in the
subscription gate's state "none". Its letter stays open (the cohort's
routes) and its first reflection's thread stays readable
(utils/free_period.reads_reflection_after_end); writing a new turn, a
reply, new speech and every other call keep the gate's
``no_subscription``, so no model is called for the account.
"""
from datetime import datetime, timedelta

from backend.tests.test_free_period_gate import (  # noqa: F401 (fixture)
    _client, _held, _routes, real_app,
)
from backend.tests.test_payments_gate import (
    EXPECTED_OPEN as NO_SUBSCRIPTION_OPEN, OPEN_PREFIXES,
)
from backend.extensions import db as _db
from backend.models import Node

# The reads the thread page makes, each about a node of the thread.
READS = {
    ("GET", "/api/nodes/<int:node_id>"),
    ("GET", "/api/nodes/<int:node_id>/resolve-quotes"),
    ("GET", "/api/nodes/<int:node_id>/tts-chapters"),
    ("GET", "/api/nodes/<int:node_id>/llm-status"),
    ("GET", "/api/nodes/<int:node_id>/tts-status"),
    ("GET", "/api/nodes/<int:node_id>/transcription-status"),
    ("GET", "/api/nodes/<int:node_id>/audio"),
    ("GET", "/api/nodes/<int:node_id>/audio-chunks"),
    ("GET", "/api/nodes/<int:node_id>/audio-download"),
    ("GET", "/api/nodes/<int:node_id>/suggested-model"),
    ("GET", "/api/sse/nodes/<int:node_id>/tts-stream"),
    ("GET", "/api/sse/nodes/<int:node_id>/llm-stream"),
}
# The letter: the cohort's own routes, open without a subscription.
LETTER_PREFIXES = ("/api/cohort/", "/api/invitation/")


def _ended():
    mara, root, opening = _held()
    now = datetime.utcnow()
    mara.free_period_started_at = now - timedelta(days=15)
    mara.free_period_ends_at = now - timedelta(days=1)
    _db.session.commit()
    return mara, root, opening


def _refusal(app, user, method, url, **kw):
    """utils/subscriptions.refuse_not_let_in for one request, without its
    view: None (open) or the refusal's body."""
    from backend.utils.subscriptions import refuse_not_let_in
    with app.test_request_context(url, method=method, **kw):
        refused = refuse_not_let_in(user)
        return None if refused is None else refused[0].get_json()


def _always_open(method, rule):
    path = rule.rstrip("/")
    return ((method, rule) in NO_SUBSCRIPTION_OPEN
            or any(path == p or path.startswith(p + "/")
                   for p in OPEN_PREFIXES)
            or path.startswith(LETTER_PREFIXES)
            or (method, rule) in {("GET", "/api/free-period"),
                                  ("POST", "/api/free-period/start")})


def test_after_the_end_only_the_reflections_reads_open(real_app):
    from backend.utils import free_period
    mara, _root, opening = _ended()
    assert free_period.state(mara) == "ended"
    assert free_period.ended(mara) and not free_period.before_start(mara)
    adapter = real_app.url_map.bind("localhost")
    opened = set()
    for rule in real_app.url_map.iter_rules():
        if not (rule.rule.startswith("/api") or rule.rule.startswith("/media")):
            continue
        values = {arg: (opening.id if type(conv).__name__ == "IntegerConverter"
                        else "x") for arg, conv in rule._converters.items()}
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            if _always_open(method, rule.rule):
                continue
            url = adapter.build(rule.endpoint, values, method=method)
            body = _refusal(real_app, mara, method, url, json={})
            if body is None:
                opened.add((method, rule.rule))
            else:
                assert body["error"] == "no_subscription", (method, rule.rule)
    assert opened == READS


def test_the_thread_reads_and_the_letter_open_writes_stay_refused(real_app):
    mara, root, opening = _ended()
    uid = mara.id
    for method, path in [
            ("GET", f"/api/nodes/{root.id}"),
            ("GET", f"/api/nodes/{opening.id}"),
            ("GET", f"/api/nodes/{opening.id}/llm-status"),
            ("GET", f"/api/nodes/{opening.id}/resolve-quotes"),
            ("GET", f"/media/user/{uid}/node/{opening.id}/tts.mp3")]:
        assert _refusal(real_app, mara, method, path) is None, path
    # Outside the thread: the gate's answer, as for any other call.
    for method, path in [("GET", "/api/nodes/1"),
                         ("GET", f"/media/user/{uid}/node/1/tts.mp3")]:
        assert _refusal(real_app, mara, method, path)["error"] == \
            "no_subscription", path
    # A new turn (text or voice), a reply, new speech, an edit: refused.
    for method, path, body in [
            ("POST", "/api/nodes/", {"parent_id": opening.id, "content": "x"}),
            ("POST", f"/api/nodes/{opening.id}/llm", {}),
            ("POST", f"/api/nodes/{opening.id}/tts", {}),
            ("PUT", f"/api/nodes/{opening.id}",
             {"content": opening.get_content(), "ai_usage": "none"}),
            ("POST", "/api/drafts/streaming/init", {"parent_id": opening.id}),
            ("POST", "/api/voice/", {"parent_id": opening.id, "content": "x"}),
            ("POST", f"/api/voice/from-node/{opening.id}", {})]:
        assert _refusal(real_app, mara, method, path, json=body)[
            "error"] == "no_subscription", path

    # Through the app: the thread and the letter are read; a write in the
    # thread stores nothing and asks no model.
    c = _client(real_app, mara)
    r = c.get(f"/api/nodes/{opening.id}")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["id"] == opening.id
    r = c.get("/api/cohort/me")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["invitation"]["reflection"]["node_id"] == root.id
    count = Node.query.count()
    for path, body in [("/api/nodes/", {"parent_id": opening.id,
                                        "content": "one more turn"}),
                       (f"/api/nodes/{opening.id}/llm", {})]:
        r = c.post(path, json=body)
        assert r.status_code == 402, path
        assert r.get_json()["error"] == "no_subscription", path
    assert Node.query.count() == count


def test_the_reads_need_the_end_of_this_accounts_own_period(real_app):
    """A subscription after the end is the account's own access (nothing
    of this is asked); payments off, the gate holds nothing; a period
    still running is not "ended"."""
    from backend.utils import free_period
    mara, _root, opening = _ended()
    path = f"/api/nodes/{opening.id}"
    real_app.config["PAYMENTS_ENABLED"] = False
    assert not free_period.ended(mara)
    real_app.config["PAYMENTS_ENABLED"] = True
    mara.free_period_ends_at = datetime.utcnow() + timedelta(days=1)
    _db.session.commit()
    assert free_period.state(mara) == "running"
    assert not free_period.ended(mara)
    assert _refusal(real_app, mara, "GET", path) is None
