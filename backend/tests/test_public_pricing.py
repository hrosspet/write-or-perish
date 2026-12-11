"""The public pricing page's numbers (GET /api/pricing; Peter,
2026-12-11: "only the public pricing page is needed and the link on the
dialog").

The route answers everyone the same: signed out, an account with access,
an account without (no subscription yet, a free period not started), one
waiting for approval, one the admin blocked. It says the levels' monthly
amounts and currency from the server's settings, the free days and the
address to ask for a lower price, and nothing about any account. While
PAYMENTS_ENABLED is off it answers as an address the app does not have.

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
               {"level": "supporter", "amount_cents": 9900}],
    "free_days": 14,
    "contact_email": "info@loore.org",
    # The fixture has COHORT_V1 on: letters exist on this server.
    "letters": True,
    "uninvited_without_card": False,
}


@pytest.fixture
def app(real_app):  # noqa: F811
    # The settings' defaults (config.py), whatever the environment sets.
    real_app.config.update({
        "SUBSCRIPTION_PRICE_CENTS_STANDARD": 3000,
        "SUBSCRIPTION_PRICE_CENTS_SUPPORTER": 9900,
        "SUBSCRIPTION_PRICE_CENTS_DISCOUNTED": 1200,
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
        "SUBSCRIPTION_CURRENCY": "EUR",
        "SUBSCRIPTION_TRIAL_DAYS": 10,
        "SUBSCRIPTION_CONTACT_EMAIL": "prices@example.org",
    })
    body = _signed_out(app).get("/api/pricing").get_json()
    assert body == {
        "currency": "eur",
        "levels": [{"level": "standard", "amount_cents": 2500},
                   {"level": "supporter", "amount_cents": 8000}],
        "free_days": 10,
        "contact_email": "prices@example.org",
        "letters": True,
        "uninvited_without_card": False,
    }


def test_the_kinds_of_free_days_follow_the_switches(app, monkeypatch):
    # Letters off on this server: the page says nothing about them.
    app.config["COHORT_V1"] = False
    body = _signed_out(app).get("/api/pricing").get_json()
    assert body["letters"] is False
    assert body["uninvited_without_card"] is False
    # The uninvited sign-up's free period (#883) sets its hook.
    app.config["COHORT_V1"] = True
    monkeypatch.setattr(
        "backend.utils.free_period.uninvited_free_days_without_card",
        lambda config=None: True)
    body = _signed_out(app).get("/api/pricing").get_json()
    assert body["letters"] is True
    assert body["uninvited_without_card"] is True


def test_new_accounts_need_no_card_exactly_while_the_uninvited_offer_runs(app):
    """#883: the hook is the uninvited sign-up's offer's own condition:
    UNINVITED_FREE_PERIOD with COHORT_V1 and payments on, and its moment
    set and reached. GET /api/pricing says so in both states."""
    from datetime import datetime, timedelta
    from backend.utils.free_period import uninvited_free_days_without_card
    c = _signed_out(app)
    # The switch off (the default): the card trial's sentence.
    assert uninvited_free_days_without_card(app.config) is False
    assert c.get("/api/pricing").get_json()["uninvited_without_card"] is False
    # On, with its moment set and reached: no card.
    app.config["UNINVITED_FREE_PERIOD"] = True
    app.config["UNINVITED_FREE_PERIOD_SINCE"] = "2026-01-01T00:00:00Z"
    assert uninvited_free_days_without_card(app.config) is True
    body = c.get("/api/pricing").get_json()
    assert body["uninvited_without_card"] is True and body["letters"] is True
    # Each condition of the offer off: the card trial's sentence again.
    later = (datetime.utcnow() + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for key, value in (("UNINVITED_FREE_PERIOD_SINCE", ""),
                       ("UNINVITED_FREE_PERIOD_SINCE", "not a date"),
                       ("UNINVITED_FREE_PERIOD_SINCE", later),
                       ("COHORT_V1", False),
                       ("PAYMENTS_ENABLED", False),
                       ("UNINVITED_FREE_PERIOD", False)):
        saved = app.config[key]
        app.config[key] = value
        assert uninvited_free_days_without_card(app.config) is False, (key, value)
        if key != "PAYMENTS_ENABLED":
            assert c.get("/api/pricing").get_json()[
                "uninvited_without_card"] is False, (key, value)
        app.config[key] = saved
    # The offer itself agrees: an account let in now is offered the period
    # while the page says no card.
    from backend.extensions import db as _db
    from backend.models import User
    from backend.utils import free_period
    sam = User(username="sam", approved=True, accepted_terms_version="2.0",
               accepted_terms_at=datetime.utcnow(), plan="free",
               let_in_at=datetime.utcnow(), email="sam@example.com")
    _db.session.add(sam)
    _db.session.commit()
    assert free_period.offer_to_uninvited(sam) is True


def test_the_discounted_price_is_not_in_it(app):
    # Opened by a code and shown nowhere (Peter, 2026-11-12).
    r = _signed_out(app).get("/api/pricing")
    assert "discounted" not in r.get_data(as_text=True)
    assert "1200" not in r.get_data(as_text=True)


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
