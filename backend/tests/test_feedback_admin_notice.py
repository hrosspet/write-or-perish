"""One email to the admin per private feedback entry, without its text
(Peter, 2026-12-10). Both creation paths (the Send button's route and the
apply_feedback tool) queue a background task after the outermost commit;
the task counts and sends. A rollback, a failed send or a failed queue
changes nothing about the saved feedback. Uses the harness of
test_proposal_owner.py."""
import sys
import types

import pytest

from backend.extensions import db as _db
from backend.models import UserFeedback
from backend.tests.test_proposal_owner import (  # noqa: F401
    app, effects, _user, _msg, _reply, _pending, _client, _confirm_turn,
    _lc, TOOLS)

MARKER = "ZXQ-SECRET-MARKER-4417"
USERNAME = "uniqueuser_wxy"
EMAIL = "uniqueperson_wxy@example.org"


@pytest.fixture
def mails(monkeypatch):
    sent = []

    def fake_deliver(to_email, subject, text_body, html_body):
        sent.append((to_email, subject, text_body, html_body))
    import backend.utils.email as email_mod
    monkeypatch.setattr(email_mod, "_deliver", fake_deliver)
    return sent


@pytest.fixture
def queue(monkeypatch):
    """The task module replaced by a fake whose delay() only records the
    ids; drain() then runs what the worker would."""
    calls = []
    fake = types.SimpleNamespace(
        notify_new_feedback=types.SimpleNamespace(
            delay=lambda ids: calls.append(list(ids))))
    monkeypatch.setitem(sys.modules, "backend.tasks.feedback_notices", fake)

    def drain():
        from backend.utils.feedback_notice import notify_ids
        while calls:
            notify_ids(calls.pop(0))
    return types.SimpleNamespace(calls=calls, drain=drain)


def _proposal(user, category="praise"):
    text = (f"### Feedback\n{MARKER} the voice mode feels magical.\n"
            f"### Feedback category\n{category}")
    node = _reply(user, _msg(user), "feedback", content=text)
    _pending(user, node, "feedback")
    return node


def _person():
    return _user(USERNAME, email=EMAIL)


def _by_route(app, user, node):
    r = _client(app, user).post("/api/feedback/submit",
                                json={"llm_node_id": node.id})
    assert r.status_code == 200, r.get_json()


def _run_tool(user, node):
    chain, placeholder = _confirm_turn(user, node)
    res = _lc._execute_tool_calls(
        [{"name": TOOLS["feedback"], "input": {}}], placeholder, chain,
        user.id)[0]
    assert res["status"] == "success", res


def _assert_clean(mail):
    blob = " ".join(str(x) for x in mail)
    for secret in (MARKER, USERNAME, EMAIL, "voice mode"):
        assert secret not in blob


def test_route_queues_one_task_and_the_answer_sends_nothing(
        app, effects, mails, queue):
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    assert mails == []                    # the request never sent the mail
    assert len(queue.calls) == 1 and len(queue.calls[0]) == 1
    assert queue.calls[0] == [UserFeedback.query.one().id]   # ids only
    queue.drain()
    assert len(mails) == 1
    to, subject, text, html = mails[0]
    assert to == "signup@loore.org"
    assert subject == "New private feedback in Loore"
    assert "Category: praise" in text and "Waiting (new): 1" in text
    assert "/admin/feedback" in text and "UTC" in text
    _assert_clean(mails[0])


def test_tool_queues_only_when_committed(app, effects, mails, queue):
    alice = _person()
    _run_tool(alice, _proposal(alice))
    assert queue.calls == []              # flushed, not committed yet
    _db.session.commit()
    assert len(queue.calls) == 1
    queue.drain()
    assert len(mails) == 1
    assert "Category: praise" in mails[0][2]
    _assert_clean(mails[0])


def test_rollback_queues_nothing(app, effects, mails, queue):
    alice = _person()
    _run_tool(alice, _proposal(alice))
    _db.session.rollback()
    _db.session.commit()
    assert queue.calls == [] and UserFeedback.query.count() == 0


def _insert():
    row = UserFeedback(user_id=_person_id(), category="idea")
    row.set_content(MARKER)
    _db.session.add(row)
    _db.session.flush()
    return row


def _person_id():
    from backend.models import User
    u = User.query.filter_by(username=USERNAME).first() or _person()
    return u.id


def test_savepoint_release_queues_once_after_the_real_commit(
        app, effects, mails, queue):
    _person()
    sp = _db.session.begin_nested()
    _insert()
    sp.commit()                           # a savepoint release
    assert queue.calls == []
    _db.session.commit()
    assert len(queue.calls) == 1
    queue.drain()
    assert len(mails) == 1
    _assert_clean(mails[0])


def test_savepoint_rollback_keeps_the_outer_entry(app, effects, mails, queue):
    _person()
    _insert()                             # outer entry, not yet committed
    sp = _db.session.begin_nested()
    _insert()
    sp.rollback()                         # only the inner one is undone
    assert queue.calls == []
    _db.session.commit()
    assert len(queue.calls) == 1   # the undone id may ride along ...
    queue.drain()                  # ... the task skips ids with no row
    assert len(mails) == 1 and UserFeedback.query.count() == 1


def test_waiting_count_counts_only_new(app, effects, mails, queue):
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    row = UserFeedback.query.one()
    row.status = "done"
    _db.session.commit()
    _run_tool(alice, _proposal(alice, "idea"))
    _db.session.commit()
    queue.drain()                         # runs the first two entries' tasks
    _by_route(app, alice, _proposal(alice, "other"))
    queue.drain()
    assert len(mails) == 3
    assert "Waiting (new): 1" in mails[0][2]
    assert "Waiting (new): 1" in mails[1][2]
    assert "Waiting (new): 2" in mails[2][2]
    assert "Category: idea" in mails[1][2]
    _assert_clean(mails[2])


def test_failed_send_keeps_the_feedback(app, effects, queue, monkeypatch):
    import backend.utils.email as email_mod

    def boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(email_mod, "_deliver", boom)
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    queue.drain()                         # the task's send fails, logged
    assert UserFeedback.query.count() == 1


def test_failed_queue_keeps_the_feedback(app, effects, monkeypatch):
    def boom(ids):
        raise ConnectionError("broker down")
    fake = types.SimpleNamespace(
        notify_new_feedback=types.SimpleNamespace(delay=boom))
    monkeypatch.setitem(sys.modules, "backend.tasks.feedback_notices", fake)
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    assert UserFeedback.query.count() == 1


@pytest.mark.parametrize("app", ["file"], indirect=True)
def test_on_a_database_file_the_task_sees_the_committed_entry(
        app, effects, mails, queue):
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    _db.session.remove()                  # the worker's own session
    queue.drain()
    assert len(mails) == 1 and "Waiting (new): 1" in mails[0][2]
    _assert_clean(mails[0])
