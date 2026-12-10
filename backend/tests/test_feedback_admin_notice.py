"""One email to the admin per private feedback entry, without its text
(Peter, 2026-12-10). Both creation paths (the Send button's route and the
apply_feedback tool) send after the commit; a rollback or a failed send
changes nothing about the saved feedback. Uses the harness of
test_proposal_owner.py."""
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


def test_route_sends_one_mail_after_commit(app, effects, mails):
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    assert len(mails) == 1
    to, subject, text, html = mails[0]
    assert to == "signup@loore.org"
    assert subject == "New private feedback in Loore"
    assert "Category: praise" in text and "Waiting (new): 1" in text
    assert "/admin/feedback" in text and "UTC" in text
    _assert_clean(mails[0])


def test_tool_sends_one_mail_only_when_committed(app, effects, mails):
    alice = _person()
    _run_tool(alice, _proposal(alice))
    assert mails == []                    # flushed, not committed yet
    _db.session.commit()
    assert len(mails) == 1
    assert "Category: praise" in mails[0][2]
    _assert_clean(mails[0])


def test_rollback_sends_nothing(app, effects, mails):
    alice = _person()
    _run_tool(alice, _proposal(alice))
    _db.session.rollback()
    _db.session.commit()
    assert mails == [] and UserFeedback.query.count() == 0


def test_waiting_count_counts_only_new(app, effects, mails):
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    row = UserFeedback.query.one()
    row.status = "done"
    _db.session.commit()
    _run_tool(alice, _proposal(alice, "idea"))
    _db.session.commit()
    _by_route(app, alice, _proposal(alice, "other"))
    assert len(mails) == 3
    assert "Waiting (new): 1" in mails[0][2]
    assert "Waiting (new): 1" in mails[1][2]
    assert "Waiting (new): 2" in mails[2][2]
    assert "Category: idea" in mails[1][2]


def test_failed_send_keeps_the_feedback(app, effects, monkeypatch):
    import backend.utils.email as email_mod

    def boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(email_mod, "_deliver", boom)
    alice = _person()
    _by_route(app, alice, _proposal(alice))
    assert UserFeedback.query.count() == 1
