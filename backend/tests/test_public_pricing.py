"""The public pricing page's numbers (GET /api/pricing; Peter,
2026-12-11: "only the public pricing page is needed and the link on the
dialog").

The route answers everyone the same: signed out, an account with access,
an account without (no subscription yet, a free period not started), one
waiting for approval, one the admin blocked. It says the levels' monthly
amounts and currency from the server's settings, the free days and the
address to ask for a lower price, and nothing about any account. While
the Beta's rules are off (PAYMENTS_ENABLED and FREE_PERIODS_ENABLED both
off) it answers as an address the app does not have; the page before the
payment provider is live is tested in test_free_period_without_payments.py.

Built on the real app (its before_request gates decide who reaches the
route), as test_free_period_gate.py does.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_free_period_gate import (  # noqa: F401
    _client, _db, _held, real_app,
)
from backend.models import User

EXPECTED = {
    "currency": "usd",
    "levels": [{"level": "standard", "amount_cents": 3000},
               {"level": "supporter", "amount_cents": 6000}],
    "reduced_amount_cents": 1500,
    "free_days": 14,
    "contact_email": "info@loore.org",
    # The fixture has COHORT_V1 on: letters exist on this server.
    "letters": True,
    # UNINVITED_FREE_PERIOD off (the default): a person without a letter
    # joins the waiting list first.
    "open_sign_up": False,
    # The fixture has payments on: a payment can be taken.
    "payments_open": True,
}


@pytest.fixture
def app(real_app):  # noqa: F811
    # The settings' defaults (config.py), whatever the environment sets.
    real_app.config.update({
        "SUBSCRIPTION_PRICE_CENTS_STANDARD": 3000,
        "SUBSCRIPTION_PRICE_CENTS_SUPPORTER": 6000,
        "SUBSCRIPTION_PRICE_CENTS_DISCOUNTED": 1500,
        "SUBSCRIPTION_CURRENCY": "usd",
        "SUBSCRIPTION_TRIAL_DAYS": 14,
        "SUBSCRIPTION_CONTACT_EMAIL": "info@loore.org",
    })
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


def test_signed_out_it_answers_the_settings(app):
    r = _signed_out(app).get("/api/pricing")
    assert r.status_code == 200
    assert r.get_json() == EXPECTED


def test_the_numbers_follow_the_settings(app):
    app.config.update({
        "SUBSCRIPTION_PRICE_CENTS_STANDARD": 2500,
        "SUBSCRIPTION_PRICE_CENTS_SUPPORTER": 8000,
        "SUBSCRIPTION_PRICE_CENTS_DISCOUNTED": 1200,
        "SUBSCRIPTION_CURRENCY": "EUR",
        "SUBSCRIPTION_TRIAL_DAYS": 10,
        "SUBSCRIPTION_CONTACT_EMAIL": "prices@example.org",
    })
    body = _signed_out(app).get("/api/pricing").get_json()
    assert body == {
        "currency": "eur",
        "levels": [{"level": "standard", "amount_cents": 2500},
                   {"level": "supporter", "amount_cents": 8000}],
        "reduced_amount_cents": 1200,
        "free_days": 10,
        "contact_email": "prices@example.org",
        "letters": True,
        "open_sign_up": False,
        "payments_open": True,
    }


def test_the_kinds_of_free_days_follow_the_switches(app):
    """Peter, 2026-12-14: no card trial. Free days exist only with letters
    (COHORT_V1): without them the page has none to name (free_days 0).
    ``open_sign_up`` is UNINVITED_FREE_PERIOD with COHORT_V1 and payments
    on: a person without a letter is let in at sign-up; off, they join the
    waiting list first. The same free days either way."""
    from backend.utils.free_period import open_sign_up
    c = _signed_out(app)
    # Letters off on this server: no free days, nothing about letters.
    app.config["COHORT_V1"] = False
    body = c.get("/api/pricing").get_json()
    assert (body["letters"], body["open_sign_up"], body["free_days"]) == \
        (False, False, 0)
    app.config["UNINVITED_FREE_PERIOD"] = True
    assert c.get("/api/pricing").get_json()["open_sign_up"] is False
    # Letters on, the switch off: the waiting list.
    app.config["COHORT_V1"] = True
    app.config["UNINVITED_FREE_PERIOD"] = False
    assert open_sign_up(app.config) is False
    body = c.get("/api/pricing").get_json()
    assert (body["letters"], body["open_sign_up"], body["free_days"]) == \
        (True, False, 14)
    # The switch on: let in at sign-up.
    app.config["UNINVITED_FREE_PERIOD"] = True
    assert open_sign_up(app.config) is True
    body = c.get("/api/pricing").get_json()
    assert (body["letters"], body["open_sign_up"], body["free_days"]) == \
        (True, True, 14)
    # Payments off: never (and the route answers 404 then).
    app.config["PAYMENTS_ENABLED"] = False
    assert open_sign_up(app.config) is False


def test_the_reduced_price_is_a_key_of_its_own(app):
    # Shown on the pricing page (Peter, 2026-12-21), still opened only by a
    # code: not one of the offered levels.
    body = _signed_out(app).get("/api/pricing").get_json()
    assert body["reduced_amount_cents"] == 1500
    assert "discounted" not in [lv["level"] for lv in body["levels"]]


def test_with_payments_off_it_is_an_address_the_app_does_not_have(app):
    app.config["PAYMENTS_ENABLED"] = False
    c = _signed_out(app)
    off = c.get("/api/pricing")
    unknown = c.get("/api/no-such-address")
    assert off.status_code == unknown.status_code == 404
    assert off.get_data() == unknown.get_data()
    assert off.headers.get("Content-Type") == unknown.headers.get(
        "Content-Type")
    # Signed in, the same.
    u = _user("reader", plan="alpha")
    assert _client(app, u).get("/api/pricing").status_code == 404


def test_it_says_nothing_about_the_account_that_asks(app):
    """Every kind of account gets the signed-out answer, byte for byte,
    and nothing of its own in it."""
    signed_out = _signed_out(app).get("/api/pricing").get_data()
    accounts = [
        _user("subscriber", plan="free", subscription_status="active",
              subscription_level="supporter"),
        _user("tester", plan="alpha", alpha_free_granted_at=datetime.utcnow()),
        _user("admin-one", is_admin=True),
        _user("newcomer", plan="free"),
    ]
    for u in accounts:
        r = _client(app, u).get("/api/pricing")
        assert r.status_code == 200, u.username
        assert r.get_data() == signed_out, u.username
        text = r.get_data(as_text=True)
        assert u.username not in text
        assert u.email not in text


def test_an_account_without_access_reads_it(app):
    from backend.utils.subscriptions import access_state
    u = _user("newcomer", plan="free")
    assert access_state(u) == "none"
    c = _client(app, u)
    # The gate holds it elsewhere ...
    assert c.get("/api/updates").status_code == 402
    # ... and lets the prices through.
    r = c.get("/api/pricing")
    assert r.status_code == 200
    assert r.get_json() == EXPECTED


def test_a_free_period_not_started_reads_it(app):
    from backend.utils import free_period
    mara, _root, _opening = _held()
    assert free_period.before_start(mara)
    c = _client(app, mara)
    refused = c.get("/api/updates")
    assert refused.status_code == 402
    assert refused.get_json()["error"] == "free_period_not_started"
    r = c.get("/api/pricing")
    assert r.status_code == 200
    assert r.get_json() == EXPECTED


def test_an_account_waiting_for_approval_reads_it(app, monkeypatch):
    # The day's number of new accounts not prepared in advance was
    # reached: this one waits for the admin (approval.let_in_at_gate).
    monkeypatch.setattr("backend.utils.trial_alerts.held_at_gate",
                        lambda *a, **k: True)
    u = _user("late", approved=False, plan="free")
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 403
    r = c.get("/api/pricing")
    assert r.status_code == 200
    assert r.get_json() == EXPECTED
    assert not _db.session.get(User, u.id).approved


@pytest.mark.parametrize("kw", [
    {"approved": False, "deactivated_at": datetime.utcnow()
     - timedelta(days=1)},
    {"approved": False, "spam": True},
])
def test_a_blocked_account_reads_it(app, kw):
    u = _user("held", plan="free", **kw)
    c = _client(app, u)
    assert c.get("/api/updates").status_code == 403
    r = c.get("/api/pricing")
    assert r.status_code == 200
    assert r.get_json() == EXPECTED


def test_it_only_reads(app):
    rules = [r for r in app.url_map.iter_rules() if r.rule == "/api/pricing"]
    assert len(rules) == 1
    assert rules[0].methods - {"HEAD", "OPTIONS"} == {"GET"}
    c = _signed_out(app)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert c.open("/api/pricing", method=method).status_code == 405


def test_the_gate_helpers_name_only_this_read():
    from backend.utils.subscriptions import (
        is_pricing_request, open_without_subscription)
    assert is_pricing_request("GET", "/api/pricing")
    assert is_pricing_request("GET", "/api/pricing/")
    assert not is_pricing_request("POST", "/api/pricing")
    assert not is_pricing_request("GET", "/api/pricing/x")
    assert not is_pricing_request("GET", "/api/pricing-x")
    assert open_without_subscription("GET", "/api/pricing")
    assert not open_without_subscription("POST", "/api/pricing")
    assert not open_without_subscription("GET", "/api/pricing/x")


def test_supporter_has_the_same_default_ceiling_as_standard():
    # Peter, 2026-12-16: "I recommend setting Supporter's ceiling to 50":
    # "yes". Read in a fresh process, so no environment value is in play.
    import os
    import subprocess
    import sys
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("SUBSCRIPTION_SPEND_LIMIT_USD")}
    out = subprocess.run(
        [sys.executable, "-c",
         "from backend.config import Config as c;"
         "print(c.SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD,"
         " c.SUBSCRIPTION_SPEND_LIMIT_USD_SUPPORTER)"],
        env=env, capture_output=True, text=True, check=True,
        cwd=os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    ).stdout.split()
    assert out == ["50.0", "50.0"]
