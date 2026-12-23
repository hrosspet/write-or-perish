"""The Beta's wording (BETA_WORDING; Peter, 2026-11-24: "yes, this should
all change with the Beta launch").

GET /api/public/status tells a page shown before sign-in whether to say
Beta instead of Alpha: ``{"beta_wording": true|false}`` and nothing else,
the same for every caller (signed out, an account with access, one without,
a free period not started, one waiting for approval with payments on or
off, one the admin blocked), kept by the browser for a minute. The
signed-in user in GET /api/dashboard carries the same value.

Built on the real app (its before_request gates decide who reaches the
route), as test_public_pricing.py does.
"""
import os
from datetime import datetime, timedelta

import pytest

from backend.tests.test_free_period_gate import (  # noqa: F401
    _client, _db, _held, real_app,
)
from backend.models import User

URL = "/api/public/status"


@pytest.fixture
def app(real_app):  # noqa: F811
    real_app.config["BETA_WORDING"] = False
    return real_app


def _signed_out(app):
    from flask import g
    g.pop("_login_user", None)
    return app.test_client()


def _user(name, **kw):
    kw.setdefault("approved", True)
    u = User(username=name, accepted_terms_version="x",
             email=f"{name}@example.com", **kw)
    _db.session.add(u)
    _db.session.commit()
    return u


def test_the_setting_is_off_by_default():
    if "BETA_WORDING" in os.environ:
        pytest.skip("the environment sets BETA_WORDING")
    from backend.config import Config
    assert Config.BETA_WORDING is False


@pytest.mark.parametrize("on", [False, True])
def test_signed_out_it_answers_the_setting_and_nothing_else(app, on):
    app.config["BETA_WORDING"] = on
    r = _signed_out(app).get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": on}
    assert r.headers["Cache-Control"] == "private, max-age=60"


def test_payments_off_it_answers_too(app):
    # Today's server: no payments, no letters.
    app.config.update({"PAYMENTS_ENABLED": False, "COHORT_V1": False,
                       "BETA_WORDING": True})
    r = _signed_out(app).get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}


@pytest.mark.parametrize("on", [False, True])
def test_every_account_gets_the_signed_out_answer(app, on):
    app.config["BETA_WORDING"] = on
    signed_out = _signed_out(app).get(URL).get_data()
    accounts = [
        _user("subscriber", plan="free", subscription_status="active",
              subscription_level="supporter"),
        _user("tester", plan="alpha"),
        _user("admin-one", is_admin=True),
        _user("newcomer", plan="free"),
    ]
    for u in accounts:
        r = _client(app, u).get(URL)
        assert r.status_code == 200, u.username
        assert r.get_data() == signed_out, u.username


def test_an_account_without_access_reads_it(app):
    from backend.utils.subscriptions import access_state
    app.config["BETA_WORDING"] = True
    u = _user("newcomer", plan="free")
    assert access_state(u) == "none"
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 402
    r = c.get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}


def test_a_free_period_not_started_reads_it(app):
    from backend.utils import free_period
    app.config["BETA_WORDING"] = True
    mara, _root, _opening = _held()
    assert free_period.before_start(mara)
    c = _client(app, mara)
    refused = c.get("/api/updates")
    assert refused.status_code == 402
    assert refused.get_json()["error"] == "free_period_not_started"
    r = c.get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}


def test_an_account_waiting_for_approval_reads_it(app, monkeypatch):
    # Payments on: the day's number of new accounts not prepared in
    # advance was reached, and this one waits (approval.let_in_at_gate).
    monkeypatch.setattr("backend.utils.trial_alerts.held_at_gate",
                        lambda *a, **k: True)
    app.config["BETA_WORDING"] = True
    u = _user("late", approved=False, plan="free")
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 403
    r = c.get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}
    assert not _db.session.get(User, u.id).approved


def test_a_waitlisted_account_reads_it_with_payments_off(app):
    # Today's waiting list: payments off, the account not approved yet.
    app.config.update({"PAYMENTS_ENABLED": False, "BETA_WORDING": True})
    u = _user("waiting", approved=False, plan="free")
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 403
    r = c.get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}


@pytest.mark.parametrize("kw", [
    {"approved": False, "deactivated_at": datetime.utcnow()
     - timedelta(days=1)},
    {"approved": False, "spam": True},
])
def test_a_blocked_account_reads_it(app, kw):
    app.config["BETA_WORDING"] = True
    u = _user("held", plan="free", **kw)
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 403
    r = c.get(URL)
    assert r.status_code == 200
    assert r.get_json() == {"beta_wording": True}


def test_it_only_reads(app):
    rules = [r for r in app.url_map.iter_rules() if r.rule == URL]
    assert len(rules) == 1
    assert rules[0].methods - {"HEAD", "OPTIONS"} == {"GET"}
    c = _signed_out(app)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert c.open(URL, method=method).status_code == 405


def test_the_gate_helpers_name_only_this_read():
    from backend.utils.approval import open_while_blocked
    from backend.utils.public_status import is_public_status_request
    from backend.utils.subscriptions import open_without_subscription
    assert is_public_status_request("GET", URL)
    assert is_public_status_request("GET", URL + "/")
    assert not is_public_status_request("POST", URL)
    assert not is_public_status_request("GET", URL + "/x")
    assert not is_public_status_request("GET", "/api/public")
    assert not is_public_status_request("GET", "/api/public/status-x")
    assert open_without_subscription("GET", URL)
    assert not open_without_subscription("POST", URL)
    assert not open_without_subscription("GET", "/api/public/other")
    assert open_while_blocked("GET", URL)
    assert not open_while_blocked("POST", URL)


@pytest.mark.parametrize("on", [False, True])
def test_the_signed_in_user_carries_it(app, on):
    app.config["BETA_WORDING"] = on
    u = _user("reader", plan="alpha")
    r = _client(app, u).get("/api/dashboard/?profile=0")
    assert r.status_code == 200
    user = r.get_json()["user"]
    assert user["beta_wording"] is on


def test_the_dashboard_says_it_with_payments_off(app):
    app.config.update({"PAYMENTS_ENABLED": False, "BETA_WORDING": True})
    u = _user("reader", plan="alpha")
    user = _client(app, u).get("/api/dashboard/?profile=0").get_json()["user"]
    assert user["beta_wording"] is True
    assert "payments_enabled" not in user


def test_asking_it_does_not_count_as_where_the_person_was(app):
    # The pages ask it on opening; it does not replace the address the
    # admin's Activity tab shows.
    from backend.utils.activity import touch_last_seen
    u = _user("visitor", plan="alpha", last_seen_path="/api/log")
    assert touch_last_seen(u, URL, now=datetime.utcnow()) is True
    assert _db.session.get(User, u.id).last_seen_path == "/api/log"
