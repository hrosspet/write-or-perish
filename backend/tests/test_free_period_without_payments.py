"""The Beta's free period before the payment provider is live (Peter,
2026-12-14: "Beta doesn't require Stripe going live, if I'm gonna get
Stripe live within 14 days of the start of Beta." · "The free period
dialog and the 14 day counter must work for Beta independent of Stripe").

Two questions, asked apart (utils/subscriptions):

* "Do the Beta's access rules apply?" (beta_rules_apply):
  FREE_PERIODS_ENABLED with COHORT_V1, or PAYMENTS_ENABLED.
* "Can a payment be taken now?" (payments_enabled): PAYMENTS_ENABLED.

Three states: both off (today's production: nothing changes), the rules
on without payments (the Beta's start), payments on. In the middle state
an invited person and PR 883's people without a letter meet the same
rules as with payments on, nothing offers a way to pay, and a period that
ends keeps the account open. The day payments go on, a period started
without them runs at least SWITCH_GRACE_DAYS more.

Built on the real app, as test_free_period_gate.py.
"""
import socket
from datetime import datetime, timedelta

import pytest

from backend.extensions import db as _db
from backend.models import APICostLog, Cohort, CohortInvitation, Node, User
from backend.tests import test_free_period_gate as gate
from backend.tests import test_free_period_limit_rules as limit_rules
from backend.tests import test_signup_free_period as signup
from backend.tests.test_free_period_gate import (  # noqa: F401
    _client, _held, real_app,
)

TERMS = signup.TERMS

BOTH_OFF = {"PAYMENTS_ENABLED": False, "FREE_PERIODS_ENABLED": False}
RULES_NO_PAYMENTS = {"PAYMENTS_ENABLED": False, "FREE_PERIODS_ENABLED": True}
PAYMENTS_ON = {"PAYMENTS_ENABLED": True, "FREE_PERIODS_ENABLED": False}
STATES = {"both_off": BOTH_OFF, "rules_no_payments": RULES_NO_PAYMENTS,
          "payments_on": PAYMENTS_ON}
# (do the Beta's rules apply?, can a payment be taken now?)
ANSWERS = {"both_off": (False, False), "rules_no_payments": (True, False),
           "payments_on": (True, True)}


@pytest.fixture
def middle(real_app):  # noqa: F811
    """The Beta's start: the rules on, no payment possible."""
    real_app.config.update(RULES_NO_PAYMENTS)
    return real_app


@pytest.fixture
def no_outbound(monkeypatch):
    """Any call to the payment provider or any network connection fails
    the test (sqlite in memory needs none)."""
    calls = []

    def refuse(*a, **k):
        calls.append((a, k))
        raise AssertionError("an outbound call was attempted")
    from backend.utils import stripe_billing
    monkeypatch.setattr(stripe_billing, "get_gateway", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    return calls


def _me(app, user):
    r = _client(app, user).get("/api/dashboard/?profile=0")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["user"]


def _fresh(user):
    _db.session.expire_all()
    return _db.session.get(User, user.id)


def _free_account(name="fay", **kw):
    fields = dict(username=name, approved=True, plan="free",
                  accepted_terms_version=TERMS,
                  accepted_terms_at=datetime.utcnow(),
                  email=f"{name}@example.com")
    fields.update(kw)
    user = User(**fields)
    _db.session.add(user)
    _db.session.commit()
    return user


def _admin():
    admin = User(username="boss", approved=True, is_admin=True,
                 accepted_terms_version=TERMS,
                 accepted_terms_at=datetime.utcnow())
    _db.session.add(admin)
    _db.session.commit()
    return admin


# ── The two questions, in the three states ─────────────────────────────

@pytest.mark.parametrize("state", list(STATES))
def test_the_two_questions_in_each_state(real_app, state):  # noqa: F811
    from backend.utils.subscriptions import beta_rules_apply, payments_enabled
    real_app.config.update(STATES[state])
    assert (beta_rules_apply(), payments_enabled()) == ANSWERS[state]
    # FREE_PERIODS_ENABLED does nothing without COHORT_V1 (no free periods
    # then); payments on are the rules whatever COHORT_V1 says.
    real_app.config["COHORT_V1"] = False
    pay = ANSWERS[state][1]
    assert beta_rules_apply() is pay
    assert payments_enabled() is pay


@pytest.mark.parametrize("state", list(STATES))
def test_the_places_that_ask_whether_the_rules_apply(
        real_app, state, no_outbound):  # noqa: F811
    """Who is let in, the plan of a new account, the gate, AI replies, the
    period's ceiling, the waiting list, the cost line, the cap's sentence,
    the new-accounts email, the move off "alpha" and the pricing page
    follow the rules, whether or not a payment can be taken."""
    from backend.models import _default_plan
    from backend.utils import approval, free_period, prepared_accounts, spend
    from backend.utils import trial_alerts
    from backend.utils.subscriptions import access_state, ai_replies_allowed
    from backend.tasks.streaming_transcription import _ai_replies_allowed
    real_app.config.update(STATES[state])
    real_app.config["PER_USER_MONTHLY_LIMIT_USD"] = 0
    on, _pay = ANSWERS[state]
    assert _default_plan() == ("free" if on else "alpha")
    assert approval.approval_waived() is on
    assert free_period.periods_without_letter() is on
    real_app.config["UNINVITED_FREE_PERIOD"] = True
    assert free_period.open_sign_up() is on
    real_app.config["UNINVITED_FREE_PERIOD"] = False
    assert spend._per_user_cap_on(real_app.config) is on
    assert spend.spend_cap_message().startswith(
        spend.SPEND_CAP_MESSAGE_PAID if on else spend.SPEND_CAP_MESSAGE)
    assert (free_period.cost_line(14)
            != free_period.COST_LINE_WITHOUT_PAYMENTS) is on
    assert (trial_alerts.check_trials_started(
        real_app.config, send_email=lambda **k: None)["status"]
        != "disabled") is on
    # An account with no plan of its own and no period: shut out by the
    # rules (state "none"), let in as always without them.
    plain = _free_account("plain", let_in_at=None)
    plain.free_period_source = "cohort"   # no letter, so no offer holds
    _db.session.commit()
    assert (access_state(plain) == "none") is on
    assert ai_replies_allowed(plain) is (not on)
    assert _ai_replies_allowed(plain.id) is (not on)
    # A prepared "alpha" account nobody signed in to leaves "alpha".
    prep = User(username="prep", plan="alpha", approved=True,
                twitter_id="4242", twitter_handle="prep")
    _db.session.add(prep)
    _db.session.commit()
    assert prepared_accounts.leave_alpha(prep) is on
    # The public pricing page.
    from flask import g
    g.pop("_login_user", None)
    r = real_app.test_client().get("/api/pricing")
    assert r.status_code == (200 if on else 404)
    # The user payload's keys.
    me = _me(real_app, _free_account("keys", plan="pro"))
    assert ("payments_enabled" in me) is on
    assert no_outbound == []


@pytest.mark.parametrize("state", list(STATES))
def test_the_places_that_ask_whether_a_payment_can_be_taken(
        real_app, state, no_outbound):  # noqa: F811
    """Checkout, the billing portal, the subscription read, the admin's
    subscription and discount-code lists, the webhooks, referrals and the
    hourly re-read of periods follow payments alone. The alpha testers'
    month follows the Beta's rules since A.225 (Peter, 2026-12-21: "pls
    make it run without payments on")."""
    from backend.billing_cli import alpha_free_month_command
    from backend.utils import period_reread, referrals
    from backend.utils.subscriptions import public_prices
    real_app.config.update(STATES[state])
    real_app.config["STRIPE_WEBHOOK_SECRET"] = None
    on, pay = ANSWERS[state]
    assert referrals.referrals_enabled() is pay
    assert public_prices()["payments_open"] is pay
    user = _free_account("pat", plan="pro")
    c = _client(real_app, user)
    assert (c.get("/api/billing").status_code == 404) is (not pay)
    if not pay:
        # Without payments nothing reaches the payment provider.
        assert c.post("/api/billing/checkout",
                      json={"level": "standard"}).status_code == 404
        assert c.post("/api/billing/portal", json={}).status_code == 404
        assert c.post("/api/billing/sync", json={}).status_code == 404
        assert period_reread.reread_ended_periods(real_app.config) == {
            "status": "off"}
        out = real_app.test_cli_runner().invoke(
            alpha_free_month_command, ["--start", "2027-01-01"])
        if on:
            assert out.exit_code == 0, out.output
            assert "Payments are off: nothing offers a way to pay" in \
                out.output
        else:
            assert out.exit_code != 0
            assert "The Beta's rules are off" in out.output
    admin = _client(real_app, _admin())
    for path in ("/api/admin/subscriptions", "/api/admin/discount-codes",
                 "/api/admin/referrals"):
        assert (admin.get(path).status_code == 404) is (not pay), path
    from flask import g
    g.pop("_login_user", None)
    hook = real_app.test_client().post("/api/webhooks/stripe", data="{}")
    if not pay:
        assert hook.status_code == 404
    me = _me(real_app, user)
    if on:
        assert me["payments_open"] is pay
    else:
        assert "payments_open" not in me
    assert no_outbound == []


# ── Nothing changes while both are off ─────────────────────────────────

def test_with_both_off_nothing_changes(real_app):  # noqa: F811
    """Today's production: a new account is on "alpha", an invited
    account meets no dialog and is not held, the payload has no payment
    keys, and the pricing page is an address the app does not have."""
    from backend.utils import free_period
    from backend.utils.subscriptions import check_free_periods_config
    real_app.config.update(BOTH_OFF)
    assert check_free_periods_config(real_app.config) is None
    newcomer = User(username="newcomer", approved=False)
    _db.session.add(newcomer)
    _db.session.commit()
    assert newcomer.plan == "alpha"
    mara, _root, _opening = _held()
    assert not free_period.applies(mara)
    assert not free_period.before_start(mara)
    me = _me(real_app, mara)
    assert me["free_period"] is None
    assert "payments_enabled" not in me and "payments_open" not in me
    assert "subscription" not in me
    assert _client(real_app, mara).get("/api/updates").status_code == 200
    from flask import g
    g.pop("_login_user", None)
    assert real_app.test_client().get("/api/pricing").status_code == 404
    # The start answers that no period applies.
    r = _client(real_app, mara).post("/api/free-period/start", json={})
    assert r.status_code == 409
    assert r.get_json()["code"] == "free_period_none"


def test_free_periods_without_cohort_v1_do_nothing_and_warn(real_app):  # noqa: F811,E501
    from backend.models import _default_plan
    from backend.utils.subscriptions import (
        beta_rules_apply, check_free_periods_config)
    real_app.config.update(RULES_NO_PAYMENTS)
    real_app.config["COHORT_V1"] = False
    assert beta_rules_apply() is False
    assert _default_plan() == "alpha"
    assert "COHORT_V1" in check_free_periods_config(real_app.config)
    real_app.config["COHORT_V1"] = True
    assert check_free_periods_config(real_app.config) is None


# ── The invited person's whole path before payments ────────────────────

def _invitation_for_a_prepared_account():
    """The founder added an invitation for @mia: her account was prepared
    ahead (approved by hand, nobody has signed in), her first reflection
    made ahead in it. Made with no plan given: the default decides."""
    founder = User(username="founder", approved=True, is_admin=True,
                   accepted_terms_version=TERMS)
    _db.session.add(founder)
    _db.session.flush()
    mia = User(username="mia", approved=True, approved_at=datetime.utcnow(),
               approved_by_hand_at=datetime.utcnow(),
               twitter_id="5001", twitter_handle="mia",
               accepted_terms_version=TERMS,
               accepted_terms_at=datetime.utcnow())
    _db.session.add(mia)
    _db.session.flush()
    root = Node(user_id=mia.id, human_owner_id=mia.id, node_type="user",
                privacy_level="private", ai_usage="chat",
                prompt_key="cohort_first_reflection")
    root.set_content("the reflection's prompt")
    _db.session.add(root)
    _db.session.flush()
    opening = Node(user_id=founder.id, human_owner_id=mia.id,
                   parent_id=root.id, node_type="llm", llm_model="gpt-5",
                   llm_task_status="completed", privacy_level="private",
                   ai_usage="chat")
    opening.set_content("Welcome. Are you ready for the question?")
    _db.session.add(opening)
    cohort = Cohort(name="December", owner_user_id=founder.id, free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    inv = CohortInvitation(
        cohort_id=cohort.id, code="m" * 32, x_handle="mia", x_id="5001",
        account_prepared=True, reflection_node_id=root.id,
        reflection_reply_node_id=opening.id)
    _db.session.add(inv)
    _db.session.commit()
    return mia, inv, root, opening


def test_the_invited_persons_whole_path_before_payments(
        middle, monkeypatch, no_outbound):
    """The invitation, the start dialog, the 14 days from Start, the
    period's ceiling and the first reflection's limits, exactly as with
    payments on; nothing offers a way to pay."""
    from backend.utils import first_reflection as fr
    from backend.utils import free_period, spend
    from backend.utils.subscriptions import ai_replies_allowed
    # The thread was made ahead; nothing is made or spoken at acceptance.
    monkeypatch.setattr(fr, "prepare_on_accept", lambda *a, **k: None)
    monkeypatch.setattr(fr, "prepare_quietly", lambda *a, **k: None)
    mia, inv, root, opening = _invitation_for_a_prepared_account()
    assert mia.plan == "free"           # not "alpha": the rules apply
    from backend.utils.prepared_accounts import leave_alpha_at_sign_in
    leave_alpha_at_sign_in(_fresh(mia))   # her first sign-in holds nothing
    mia = _fresh(mia)
    assert mia.approved is True and mia.approval_hold_at is None
    c = _client(middle, mia)
    r = c.post("/api/cohort/claim", json={"code": inv.code})
    assert r.status_code == 200, r.get_json()
    me = _me(middle, mia)
    fp = me["free_period"]
    assert (fp["state"], fp["source"], fp["days"]) == ("not_started",
                                                       "cohort", 14)
    assert me["payments_enabled"] is True and me["payments_open"] is False
    assert me["subscription"]["trial_available"] is False
    # The start dialog: anything outside the letter and the reflection.
    r = _client(middle, mia).get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "free_period_not_started"
    # The first reflection's replies, within its limit; none elsewhere.
    mia = _fresh(mia)
    turn = signup._write(mia, opening.id, "I am ready.")
    assert ai_replies_allowed(mia) is False
    assert ai_replies_allowed(mia, parent_id=turn.id) is True
    assert free_period.turn_limit() == 5
    assert free_period.reflection_usage(mia).reached is False
    # No way to pay.
    assert _client(middle, mia).get("/api/billing").status_code == 404
    # Start: 14 days from now, everything opens.
    r = _client(middle, mia).post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    fp = r.get_json()["free_period"]
    assert fp["state"] == "running" and fp["kept_open"] is False
    mia = _fresh(mia)
    assert mia.free_period_ends_at - mia.free_period_started_at == \
        timedelta(days=14)
    assert mia.free_period_started_unpaid is True
    assert _client(middle, mia).get("/api/updates").status_code == 200
    # The period's ceiling: the trial's, from the start.
    assert spend.trial_limit_usd(mia, middle.config) == 30.0
    assert spend.trial_ceiling_start(mia) == mia.free_period_started_at
    assert no_outbound == []


# The rules of the first reflection before the start, the gate and PR
# 883's three kinds of people, as with payments on: the same tests, run in
# the middle state.
GATE_TESTS = [
    "test_every_other_route_answers_the_dialogs_code",
    "test_the_first_reflections_own_calls_are_open",
    "test_a_write_after_the_limit_answers_with_its_reason",
]
LIMIT_TESTS = [
    "test_the_limit_is_counted_per_account_not_per_thread",
    "test_new_entries_stay_private_before_the_start",
    "test_a_long_entry_gets_its_reply_under_its_last_part_only",
]
# (a) invited, (b) prepared without a letter, (c) neither: with
# UNINVITED_FREE_PERIOD off (the waiting list, then the dialog) and on
# (the no-card period at sign-up); by-hand activation leads to the dialog.
PR883_SWITCH_OFF = [
    "test_with_the_switch_off_an_approved_account_without_a_letter_gets_the_dialog",
    "test_switch_off_a_new_account_without_a_letter_waits_from_the_first",
    "test_switch_off_a_prepared_account_without_a_letter_waits_too",
    "test_switch_off_the_invited_person_is_unchanged",
    "test_a_link_for_someone_else_still_leads_to_the_waiting_list",
    "test_the_material_loading_lets_no_one_past_the_waiting_list",
]
PR883_SWITCH_ON = [
    "test_switch_on_both_kinds_without_a_letter_get_the_dialog",
    "test_switch_on_the_daily_number_holds_c_not_b_and_approval_offers",
    "test_the_first_request_offers_the_period_and_nothing_before_it",
    "test_start_runs_fourteen_days_with_no_card_trial_after",
    "test_who_is_not_offered_it",
]


@pytest.mark.parametrize("name", GATE_TESTS)
def test_the_gate_before_the_start_as_with_payments(middle, name):
    getattr(gate, name)(middle)


@pytest.mark.parametrize("name", LIMIT_TESTS)
def test_the_first_reflections_limits_as_with_payments(middle, name):
    getattr(limit_rules, name)(middle)


@pytest.mark.parametrize("name", PR883_SWITCH_OFF)
def test_people_without_a_letter_switch_off_as_with_payments(middle, name):
    assert not middle.config.get("UNINVITED_FREE_PERIOD")
    getattr(signup, name)(middle)


@pytest.mark.parametrize("name", PR883_SWITCH_ON)
def test_people_without_a_letter_switch_on_as_with_payments(middle, name):
    middle.config["UNINVITED_FREE_PERIOD"] = True
    getattr(signup, name)(middle)


def test_alpha_accounts_before_payments(middle):
    """An account from the alpha's waiting list (plan "alpha", never
    approved, no letter) waits, and the admin's Activate gives it the free
    period, not the alpha plan. An alpha tester who uses Loore keeps the
    "alpha" plan's own access: no dialog, nothing held."""
    wren = signup._new(username="wren", email="wren@x.com", plan="alpha")
    signup._held_on_the_waiting_list(middle, wren)
    wren = signup._activate(middle, wren)
    assert (wren.plan, wren.alpha_free_granted_at) == ("free", None)
    signup._offered_the_dialog(middle, wren)
    tester = _free_account("tester", plan="alpha", twitter_id="61")
    me = _me(middle, tester)
    assert me["free_period"] is None
    assert me["subscription"]["state"] == "set_by_hand"
    assert _client(middle, tester).get("/api/updates").status_code == 200
    assert _fresh(tester).plan == "alpha"


# ── The period's end while no payment can be taken ─────────────────────

def _started_period(app, user):
    r = _client(app, user).post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    return _fresh(user)


def _move(user, started_days_ago, ends_in_days):
    now = datetime.utcnow()
    user.free_period_started_at = now - timedelta(days=started_days_ago)
    user.free_period_ends_at = now + timedelta(days=ends_in_days)
    _db.session.commit()
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    return _fresh(user)


@pytest.mark.parametrize("who", ["invited", "uninvited"])
def test_the_last_days_and_the_end_keep_the_account_open(
        middle, who, no_outbound):
    from backend.utils import free_period, spend
    from backend.utils.cohort import free_access_user_ids
    from backend.utils.spend import user_is_capped
    if who == "invited":
        user, _root, _opening = _held()
    else:
        user = signup._sam()
        _me(middle, user)          # the offer, at the first request
    user = _started_period(middle, user)
    # The last three days: the ordinary "ending soon", not kept open yet.
    user = _move(user, 12, 2)
    fp = _me(middle, user)["free_period"]
    assert (fp["state"], fp["ending_soon"], fp["kept_open"]) == (
        "running", True, False)
    # After the end: still open, and the clients say why.
    user = _move(user, 15, -1)
    me = _me(middle, user)
    fp = me["free_period"]
    assert (fp["state"], fp["ending_soon"], fp["kept_open"]) == (
        "ended", False, True)
    assert me["payments_open"] is False
    assert me["subscription"]["state"] == "set_by_hand"
    assert free_period.kept_open(user)
    assert _client(middle, user).get("/api/updates").status_code == 200
    assert user.id in free_access_user_ids()
    # The ceiling keeps applying, counted from the start.
    assert spend.trial_ceiling_start(user) == user.free_period_started_at
    limit = spend.trial_limit_usd(user, middle.config)
    assert limit > 0
    _db.session.add(APICostLog(
        user_id=user.id, model_id="claude-opus-5.5",
        request_type="conversation", request_ref="node:1",
        cost_microdollars=int((limit + 1) * 1_000_000),
        input_tokens=1000, output_tokens=4000))
    _db.session.commit()
    assert spend.enforce_trial_cap(user, middle.config,
                                   send_email=lambda **k: None) is True
    assert user_is_capped(_fresh(user))
    assert no_outbound == []


# ── The day payments go on ─────────────────────────────────────────────

def _switch_on(app):
    """The restart with PAYMENTS_ENABLED and a live key."""
    app.config["PAYMENTS_ENABLED"] = True


def test_switch_day_an_ended_period_gets_three_days_then_ends(
        middle, no_outbound):
    from backend.utils import free_period
    mara, _root, _opening = _held()
    mara = _started_period(middle, mara)
    mara = _move(mara, 20, -6)
    assert free_period.kept_open(mara)
    _switch_on(middle)
    me = _me(middle, mara)
    mara = _fresh(mara)
    left = mara.free_period_ends_at - datetime.utcnow()
    assert timedelta(days=2, hours=23) < left <= timedelta(
        days=free_period.SWITCH_GRACE_DAYS)
    assert mara.free_period_started_unpaid is None
    fp = me["free_period"]
    assert (fp["state"], fp["ending_soon"], fp["kept_open"]) == (
        "running", True, False)
    assert me["payments_open"] is True
    assert _client(middle, mara).get("/api/updates").status_code == 200
    # Not charged, no card trial, no second period.
    assert mara.subscription_status in (None, "none")
    assert mara.subscription_trial_start is None
    assert mara.stripe_customer_id is None
    assert not free_period.free_run_used(mara)
    assert mara.free_period_source == "cohort"
    assert free_period.offer(mara, "signup", 14) is False
    r = _client(middle, mara).post("/api/free-period/start", json={})
    assert r.get_json()["started"] is False
    # Once: a later request moves nothing.
    ends = mara.free_period_ends_at
    _me(middle, mara)
    assert _fresh(mara).free_period_ends_at == ends
    # After the three days: the ordinary end, the subscribe page.
    mara = _move(mara, 23, -1)
    r = _client(middle, mara).get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "no_subscription"
    fp = _me(middle, mara)["free_period"]
    assert (fp["state"], fp["kept_open"]) == ("ended", False)
    assert no_outbound == []


def test_switch_day_a_running_period_just_continues(middle, no_outbound):
    from backend.utils import free_period
    long_one = signup._sam(username="long", email="long@x.com")
    _me(middle, long_one)
    long_one = _move(_started_period(middle, long_one), 2, 12)
    short_one = signup._sam(username="short", email="short@x.com")
    _me(middle, short_one)
    short_one = _move(_started_period(middle, short_one), 13, 1)
    long_end = long_one.free_period_ends_at
    _switch_on(middle)
    me = _me(middle, long_one)
    long_one, short_one = _fresh(long_one), _fresh(short_one)
    # Its own end, the ordinary texts.
    assert long_one.free_period_ends_at == long_end
    assert (me["free_period"]["state"], me["free_period"]["ending_soon"]) \
        == ("running", False)
    # One that would end within the three days runs to their end.
    left = short_one.free_period_ends_at - datetime.utcnow()
    assert left > timedelta(days=2, hours=23)
    assert free_period.state(short_one) == "running"
    assert no_outbound == []


def test_a_period_started_with_payments_on_is_never_moved(real_app):  # noqa: F811,E501
    from backend.utils import free_period
    mara, _root, _opening = _held()
    mara = _started_period(real_app, mara)
    assert mara.free_period_started_unpaid is None
    mara = _move(mara, 15, -1)
    assert free_period.settle_when_payments_open() == 0
    assert free_period.state(_fresh(mara)) == "ended"
    assert _client(real_app, mara).get("/api/updates").get_json()[
        "error"] == "no_subscription"


def test_the_switch_settles_again_after_a_time_without_payments(middle):
    """On, off, on again (a restart each time): the second opening gives
    the periods started in between their days too."""
    from backend.utils import free_period
    _switch_on(middle)
    assert free_period.settle_when_payments_open() == 0
    middle.config["PAYMENTS_ENABLED"] = False
    mara, _root, _opening = _held()
    mara = _move(_started_period(middle, mara), 20, -6)
    _switch_on(middle)
    _me(middle, mara)
    assert free_period.state(_fresh(mara)) == "running"


def test_the_period_goes_with_the_person_with_its_mark(middle):
    """A period carried to the prepared account (PR 883) keeps the mark,
    so the switch's days reach it there too."""
    from backend.utils.prepared_accounts import carry_free_period
    sam = signup._sam()
    _me(middle, sam)
    sam = _started_period(middle, sam)
    prepared = User(username="sam_x", approved=True, plan="free",
                    twitter_id="777")
    _db.session.add(prepared)
    _db.session.commit()
    assert carry_free_period(sam, prepared) is True
    assert prepared.free_period_started_unpaid is True


# ── The alpha testers' month ───────────────────────────────────────────

def test_the_alpha_month_never_counts_an_account_of_the_beta(middle):
    """flask alpha-free-month: an account that came in under the Beta's
    rules is never an alpha tester, before or after the switch, even on a
    hand-set "alpha"; a real alpha tester still is."""
    from backend.utils.subscriptions import (
        alpha_free_month_candidates, prepared_alpha_accounts)
    from backend.utils.activity import touch_last_seen
    tester = User(username="tester", approved=True, plan="alpha",
                  twitter_id="31", twitter_handle="tester")
    _db.session.add(tester)
    _db.session.commit()
    touch_last_seen(tester, None)
    _db.session.commit()
    beta = User(username="beta", approved=True, accepted_terms_version=TERMS,
                accepted_terms_at=datetime.utcnow(),
                email="beta@example.com")
    _db.session.add(beta)
    _db.session.commit()
    assert beta.plan == "free"
    _me(middle, beta)                    # offered the period
    beta = _started_period(middle, beta)
    # Even moved to "alpha" by hand later.
    handset = signup._sam(username="handset", email="h@x.com")
    _me(middle, handset)
    handset = _fresh(handset)
    assert handset.free_period_source == "signup"
    handset.plan = "alpha"
    _db.session.commit()
    names = {u.username for u in alpha_free_month_candidates()}
    assert names == {"tester"}
    assert "beta" not in {u.username for u in prepared_alpha_accounts()}
    _switch_on(middle)
    names = {u.username for u in alpha_free_month_candidates()}
    assert names == {"tester"}


# ── "alpha" accounts with an accepted invitation (review of PR 916) ────
# (a) came in by its invitation while the rules were off: its invitation's
# free period; (b) an alpha tester in use before its invitation: the
# alpha testers' month. Exactly one path, never both, never neither.

def _alpha_with_letter(kind):
    """An approved "alpha" account, used by its owner, bound to a live
    invitation that offered it the period (source "cohort"). *kind* "a":
    the founder prepared the account for the invitation
    (``account_prepared``); "b": the account was in use before it."""
    from backend.utils.activity import touch_last_seen
    now = datetime.utcnow()
    founder = User.query.filter_by(username="founder").first()
    if founder is None:
        founder = User(username="founder", approved=True, is_admin=True,
                       accepted_terms_version=TERMS)
        _db.session.add(founder)
        _db.session.flush()
    name = {"a": "ada", "b": "bea"}[kind]
    user = User(username=name, plan="alpha", approved=True,
                approved_at=now - timedelta(days=90),
                twitter_id=f"60{kind}", twitter_handle=name,
                accepted_terms_version=TERMS, accepted_terms_at=now,
                free_period_source="cohort", free_period_days=14,
                created_at=now - timedelta(days=(1 if kind == "a" else 200)))
    _db.session.add(user)
    cohort = Cohort(name=f"For {name}", owner_user_id=founder.id,
                    free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code=(name * 32)[:32], x_handle=name,
        x_id=f"60{kind}", user_id=user.id, claimed_at=now,
        account_prepared=(kind == "a"),
        created_at=now - timedelta(days=2)))
    _db.session.commit()
    touch_last_seen(user, None)
    _db.session.commit()
    return _fresh(user)


def _alpha_command(app, *args):
    from backend.billing_cli import alpha_free_month_command
    start = (datetime.utcnow() - timedelta(days=5)).strftime("%Y-%m-%d")
    return app.test_cli_runner().invoke(
        alpha_free_month_command, ["--start", start, *args])


@pytest.mark.parametrize("state", list(STATES))
def test_a_came_in_by_its_invitation_gets_its_free_period(
        real_app, state, no_outbound):  # noqa: F811
    from backend.utils.subscriptions import alpha_paths
    real_app.config.update(STATES[state])
    ada = _alpha_with_letter("a")
    me = _me(real_app, ada)
    on, pay = ANSWERS[state]
    if not on:
        # Both off: nothing changes, as today.
        assert _fresh(ada).plan == "alpha"
        assert me["free_period"] is None
        assert _client(real_app, ada).get("/api/updates").status_code == 200
        assert [u.username for u in alpha_paths()["invited"]] == ["ada"]
        return
    # The rules apply: at its next request it leaves "alpha", and the
    # start dialog of its invitation's period comes.
    ada = _fresh(ada)
    assert ada.plan == "free" and ada.alpha_free_granted_at is None
    fp = me["free_period"]
    assert (fp["state"], fp["source"], fp["days"]) == ("not_started",
                                                       "cohort", 14)
    r = _client(real_app, ada).get("/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "free_period_not_started"
    paths = alpha_paths()
    assert all(ada.id not in {u.id for u in paths[k]}
               for k in ("month", "prepared", "invited"))
    # The command runs with the Beta's rules on, payments or not (A.225),
    # and names it nowhere: it left "alpha" at its own request.
    out = _alpha_command(real_app)
    assert out.exit_code == 0, out.output
    assert "  ada" not in out.output
    assert no_outbound == []


def test_a_not_back_before_the_switch_is_moved_by_the_command(
        real_app, no_outbound):  # noqa: F811
    """Payments on, and the account has not come back since: the alpha
    command names it and moves it to "free" without the month; its next
    request gets the start dialog."""
    real_app.config.update(PAYMENTS_ON)
    ada = _alpha_with_letter("a")
    out = _alpha_command(real_app)
    assert out.exit_code == 0, out.output
    assert "1 account(s) that came in by their invitation" in out.output
    assert "  ada" in out.output
    assert _fresh(ada).plan == "alpha"      # not without --apply
    out = _alpha_command(real_app, "--apply")
    assert out.exit_code == 0, out.output
    ada = _fresh(ada)
    assert (ada.plan, ada.alpha_free_granted_at) == ("free", None)
    assert _me(real_app, ada)["free_period"]["state"] == "not_started"
    assert no_outbound == []


@pytest.mark.parametrize("state", list(STATES))
def test_b_an_alpha_tester_in_use_gets_the_month_not_a_period(
        real_app, state, no_outbound):  # noqa: F811
    from backend.utils import free_period
    from backend.utils.subscriptions import alpha_paths
    real_app.config.update(STATES[state])
    bea = _alpha_with_letter("b")
    # The alpha plan's own access until the month: no dialog, nothing held.
    me = _me(real_app, bea)
    assert me["free_period"] is None
    assert _client(real_app, bea).get("/api/updates").status_code == 200
    assert _fresh(bea).plan == "alpha"
    assert [u.username for u in alpha_paths()["month"]] == ["bea"]
    on, pay = ANSWERS[state]
    if not on:
        out = _alpha_command(real_app, "--apply")
        assert out.exit_code != 0
        assert "The Beta's rules are off" in out.output
        assert _fresh(bea).plan == "alpha"
        return
    out = _alpha_command(real_app, "--apply")
    assert out.exit_code == 0, out.output
    assert "1 account(s) on the alpha plan get it:\n  bea" in out.output
    bea = _fresh(bea)
    assert bea.plan == "free" and bea.alpha_free_granted_at is not None
    # During the month: its own access, no dialog.
    assert _me(real_app, bea)["free_period"] is None
    assert _client(real_app, bea).get("/api/updates").status_code == 200
    # After it: never the invitation's period too (one free run).
    bea.alpha_free_until = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    bea = _fresh(bea)
    assert free_period.free_run_used(bea)
    assert not free_period.applies(bea)
    r = _client(real_app, bea).post("/api/free-period/start", json={})
    # With payments on, the month is used; before they are on, it is
    # kept open (A.225), its own access, so no period applies at all.
    assert bea.alpha_free_month_kept_open is (not pay)
    assert r.get_json().get("code") == (
        "free_period_used" if pay else "free_period_none")
    assert _fresh(bea).free_period_started_at is None
    assert no_outbound == []


def test_the_command_names_every_alpha_account_it_leaves_out(
        real_app):  # noqa: F811
    """An account offered a period without an invitation whose "alpha" was
    set by hand is changed by nobody, and the command says so."""
    real_app.config.update(PAYMENTS_ON)
    sam = signup._sam(username="handset", email="h@x.com")
    _me(real_app, sam)
    sam = _fresh(sam)
    assert sam.free_period_source == "signup"
    sam.plan = "alpha"
    _db.session.commit()
    out = _alpha_command(real_app, "--apply")
    assert out.exit_code == 0, out.output
    assert ("1 account(s) on the alpha plan are left as they are (set their "
            "plan by hand):\n  handset: it came in under the Beta's rules "
            "without an invitation") in out.output
    assert _fresh(sam).plan == "alpha"


# ── Boot without a payment key ─────────────────────────────────────────

@pytest.fixture
def booted(monkeypatch, request):
    """create_app() as on the server at the Beta's start: FREE_PERIODS_
    ENABLED and COHORT_V1 on, payments off, no payment key or webhook
    secret at all, in production."""
    import backend.config as _config
    for name, value in {"FREE_PERIODS_ENABLED": True, "COHORT_V1": True,
                        "PAYMENTS_ENABLED": False, "STRIPE_SECRET_KEY": None,
                        "STRIPE_PUBLISHABLE_KEY": None,
                        "STRIPE_WEBHOOK_SECRET": None,
                        "DEPLOY_ENV": "production"}.items():
        monkeypatch.setattr(_config.Config, name, value, raising=False)
    app = request.getfixturevalue("real_app")
    # real_app turns payments on after the boot for its other users; the
    # boot itself ran with the settings above. Back to them.
    app.config.update({"PAYMENTS_ENABLED": False, "DEPLOY_ENV": "production",
                       "STRIPE_SECRET_KEY": None,
                       "STRIPE_WEBHOOK_SECRET": None})
    return app


def test_it_boots_without_a_payment_key_and_calls_no_provider(
        booted, no_outbound, monkeypatch):
    from backend.utils import first_reflection as fr
    from backend.utils.subscriptions import beta_rules_apply, payments_enabled
    monkeypatch.setattr(fr, "prepare_on_accept", lambda *a, **k: None)
    monkeypatch.setattr(fr, "prepare_quietly", lambda *a, **k: None)
    assert booted.config["FREE_PERIODS_ENABLED"] is True
    assert beta_rules_apply() is True and payments_enabled() is False
    mia, inv, _root, _opening = _invitation_for_a_prepared_account()
    assert mia.plan == "free"
    c = _client(booted, mia)
    assert c.post("/api/cohort/claim", json={"code": inv.code}
                  ).status_code == 200
    assert _client(booted, mia).post("/api/free-period/start", json={}
                                     ).status_code == 200
    c = _client(booted, mia)
    assert c.get("/api/updates").status_code == 200
    assert c.get("/api/billing").status_code == 404
    assert c.post("/api/billing/checkout", json={"level": "standard"}
                  ).status_code == 404
    assert c.post("/api/billing/portal", json={}).status_code == 404
    from flask import g
    g.pop("_login_user", None)
    anon = booted.test_client()
    assert anon.get("/api/pricing").status_code == 200
    assert anon.post("/api/webhooks/stripe", data="{}").status_code == 404
    mia = _move(_fresh(mia), 15, -1)
    assert _client(booted, mia).get("/api/updates").status_code == 200
    assert no_outbound == []
