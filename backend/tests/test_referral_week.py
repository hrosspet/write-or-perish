"""Referrals under REFERRAL_REWARD "week" (the owner, 2026-12-13: the
reward is time, not money; only paying users get it): each paying side's
next payment moves one week later, once, and Loore records the moved
subscription as a paid period one week longer, never as a trial.

The harness is test_referrals.py's (the payments test app, Stripe replaced
by a stub). WeekGateway adds what Stripe does to a subscription whose
trial_end is set (Stripe's documentation, and the sandbox, 2026-11-12):
"trialing" at once, a new trial start, a period from the update to the
new trial end; metadata merged, a key set to "" deleted.
"""
import copy
import os
from datetime import datetime, timedelta

import pytest

from backend.extensions import db as _db
from backend.models import (
    APICostLog, Referral, TrialCard, User, UserNotification)
from backend.tests import test_referrals as tr
from backend.tests.test_payments import (
    NOW, _client, _event, _post_event, _user)
from backend.utils import referrals, spend, stripe_billing, trial_cards

DAY = 86400
WEEK = 7 * DAY
# The friend: a card trial of 14 days that ended 2 days ago with the
# first payment; the inviter: paying, in a period that began 10 days ago.
F_TRIAL = (NOW - 16 * DAY, NOW - 2 * DAY)
F_PERIOD = (NOW - 2 * DAY, NOW + 28 * DAY)
I_PERIOD = (NOW - 10 * DAY, NOW + 20 * DAY)


def _dt(ts):
    return stripe_billing._ts(ts)


def _sub(sub_id, customer, period, trial=None, status="active", **kw):
    sub = {
        "id": sub_id, "object": "subscription", "customer": customer,
        "status": status, "created": NOW - 40 * DAY, "latest_invoice": None,
        "cancel_at_period_end": False, "cancel_at": None,
        "trial_start": trial[0] if trial else None,
        "trial_end": trial[1] if trial else None,
        "metadata": {},
        "items": {"data": [{
            "current_period_start": period[0],
            "current_period_end": period[1],
            "price": {"id": "price_standard",
                      "lookup_key": stripe_billing.PRICE_LOOKUP_KEYS[
                          "standard"]},
        }]},
    }
    sub.update(kw)
    return sub


class WeekGateway(tr.ReferralGateway):
    def __init__(self):
        super().__init__()
        self.now = NOW
        self.refuse_update = False
        self.fail_update = 0        # this many updates raise (Stripe down)
        self.fail_after_update = 0  # made at Stripe, then the answer is lost

    def update_subscription(self, sub_id, params):
        self._call("update_subscription", sub_id, params)
        if self.refuse_update:
            raise tr.StripeRefused("refused")
        if self.fail_update:
            self.fail_update -= 1
            raise RuntimeError("stripe down")
        sub = self.subscriptions[sub_id]
        params = dict(params)
        meta = {**(sub.get("metadata") or {}), **params.pop("metadata", {})}
        sub["metadata"] = {k: v for k, v in meta.items() if v != ""}
        if "trial_end" in params:
            end = params.pop("trial_end")
            assert params.pop("proration_behavior") == "none"
            sub.update(status="trialing", trial_start=self.now, trial_end=end)
            sub["items"]["data"][0].update(current_period_start=self.now,
                                           current_period_end=end)
            # Stripe's example: a 0.00 invoice at the update, now the
            # subscription's latest.
            zero = {"id": self._id("in_zero"), "object": "invoice",
                    "subscription": sub_id, "amount_paid": 0, "total": 0,
                    "status": "paid", "payment_intent": None}
            self.invoices[zero["id"]] = zero
            sub["latest_invoice"] = zero["id"]
        sub.update(params)
        if self.fail_after_update:
            self.fail_after_update -= 1
            raise RuntimeError("connection reset after the write")
        return sub

    def renew(self, sub_id):
        """The week ends: Stripe charges and starts the next period; the
        trial fields stay as the week left them."""
        sub = self.subscriptions[sub_id]
        start = sub["items"]["data"][0]["current_period_end"]
        sub["status"] = "active"
        sub["items"]["data"][0].update(current_period_start=start,
                                       current_period_end=start + 30 * DAY)
        return sub

    def moves(self, sub_id):
        return [c for c in self.calls if c[0] == "update_subscription"
                and c[1] == sub_id and "trial_end" in c[2]]


@pytest.fixture
def gateway(monkeypatch):
    gw = WeekGateway()
    monkeypatch.setattr(stripe_billing, "get_gateway", lambda *a, **k: gw)
    stripe_billing._price_cache.clear()
    return gw


@pytest.fixture
def app(gateway):
    for app in tr._app(True):
        app.config["REFERRAL_REWARD"] = "week"
        yield app


@pytest.fixture
def app_credit(gateway):
    yield from tr._app(True)


def _setup(gateway, inviter_kw=None, inviter_sub=None, friend_sub=None):
    """A paying inviter and a friend whose first payment just went
    through; the Stripe side of both."""
    inviter, friend = tr._pair(
        inviter_kw={"subscription_ever_paid": True,
                    **(inviter_kw or {})})
    gateway.subscriptions["sub_i"] = inviter_sub or _sub(
        "sub_i", "cus_i", I_PERIOD)
    gateway.subscriptions["sub_f"] = friend_sub or _sub(
        "sub_f", "cus_f", F_PERIOD, trial=F_TRIAL)
    return inviter, friend


def _invoice(invoice_id="in_1", amount=3570):
    return {"id": invoice_id, "object": "invoice", "customer": "cus_f",
            "subscription": "sub_f", "amount_paid": amount, "total": amount,
            "currency": "usd", "status": "paid"}


def _pay(app, event_id="evt_1", invoice_id="in_1"):
    return _post_event(app, _event("invoice.paid", _invoice(invoice_id),
                                   event_id=event_id))


def _fresh(user_id):
    _db.session.expire_all()
    return _db.session.get(User, user_id)


# ── The setting ──────────────────────────────────────────────────────────

def test_the_default_is_credit():
    from backend.config import Config
    if os.environ.get("REFERRAL_REWARD"):
        pytest.skip("REFERRAL_REWARD is set in this environment")
    assert Config.REFERRAL_REWARD == "credit"
    assert referrals.reward_kind({}) == "credit"
    assert referrals.reward_kind({"REFERRAL_REWARD": " Week "}) == "week"
    assert referrals.reward_kind({"REFERRAL_REWARD": "weeks"}) == "credit"


def test_credit_moves_no_payment(app_credit, gateway):
    """Control: under "credit" the friend's first payment gives credit,
    as on the base, and no subscription is changed."""
    _setup(gateway)
    assert _pay(app_credit).status_code == 200
    assert sorted(t["customer"] for t in gateway.credits()) == [
        "cus_f", "cus_i"]
    assert gateway.moves("sub_i") == gateway.moves("sub_f") == []


# ── The week ─────────────────────────────────────────────────────────────

class TestGrant:
    def test_each_paying_side_pays_a_week_later(self, app, gateway):
        inviter, friend = _setup(gateway)
        r = _pay(app)
        assert r.status_code == 200, r.get_data(as_text=True)
        # At Stripe: the period's end plus 7 days, nothing charged or
        # credited (proration "none", asserted by the stub; no balance).
        for sub_id, period in (("sub_f", F_PERIOD), ("sub_i", I_PERIOD)):
            sub = gateway.subscriptions[sub_id]
            assert sub["trial_end"] == period[1] + WEEK
            assert len(gateway.moves(sub_id)) == 1
        assert gateway.credits() == []
        assert "create_customer" not in gateway.names()
        ref = tr._referral()
        assert (ref.friend_reward, ref.inviter_reward) == ("granted",
                                                           "granted")
        assert ref.friend_week_until == _dt(F_PERIOD[1] + WEEK)
        assert ref.inviter_week_until == _dt(I_PERIOD[1] + WEEK)
        assert ref.friend_credit_cents is None
        assert ref.inviter_credit_cents is None
        # In Loore: a paid period one week longer, never a trial.
        f, i = _fresh(friend.id), _fresh(inviter.id)
        assert f.subscription_status == i.subscription_status == "active"
        assert f.subscription_period_end == _dt(F_PERIOD[1] + WEEK)
        assert f.subscription_period_start == _dt(F_PERIOD[0])
        assert i.subscription_period_start == _dt(I_PERIOD[0])
        assert (f.subscription_trial_start, f.subscription_trial_end) == (
            _dt(F_TRIAL[0]), _dt(F_TRIAL[1]))
        assert i.subscription_trial_start is None
        assert i.subscription_trial_end is None
        assert i.subscription_trial_used is False

    def test_the_notices_say_the_new_date_and_no_amount(self, app, gateway):
        inviter, friend = _setup(gateway)
        _pay(app)
        notes = {n.user_id: n for n in UserNotification.query.all()}
        assert set(notes) == {inviter.id, friend.id}
        until = _dt(I_PERIOD[1] + WEEK)
        day = f"{until.day} {until.strftime('%B %Y')}"
        assert notes[inviter.id].title == "A free week, with thanks"
        assert notes[inviter.id].body == (
            "Thank you for inviting a friend to Loore. You get a free week: "
            f"your next payment moves one week later, to {day}.")
        assert notes[friend.id].body.startswith(
            "You joined Loore through an invitation, so you get a free "
            "week: your next payment moves one week later, to ")
        for n in notes.values():
            text = f"{n.title} {n.body}".lower()
            assert n.type == "referral_reward"
            assert "$" not in text and "credit" not in text
            assert "trial" not in text and "subscri" not in text
            assert "fred" not in text and "ines" not in text

    def test_a_retry_after_a_lost_answer_moves_nothing_again(
            self, app, gateway):
        """Stripe moved the friend's payment but the answer was lost: the
        event answers 503 and records nothing; the resent event finds the
        move by its mark."""
        inviter, friend = _setup(gateway)
        gateway.fail_after_update = 1
        assert _pay(app).status_code == 503
        assert tr._referral().rewarded_at is None
        assert _pay(app).status_code == 200
        assert gateway.subscriptions["sub_f"]["trial_end"] == \
            F_PERIOD[1] + WEEK
        assert len(gateway.moves("sub_f")) == 1
        assert len(gateway.moves("sub_i")) == 1
        assert _fresh(friend.id).subscription_period_end == \
            _dt(F_PERIOD[1] + WEEK)
        assert tr._referral().friend_week_until == _dt(F_PERIOD[1] + WEEK)

    def test_a_retry_after_stripe_failed_part_way(self, app, gateway):
        _setup(gateway)
        real = gateway.update_subscription

        def inviter_down(sub_id, params):
            if sub_id == "sub_i" and gateway.fail_update == 0 \
                    and not gateway.moves("sub_i"):
                gateway.fail_update = 1
            return real(sub_id, params)
        gateway.update_subscription = inviter_down
        assert _pay(app).status_code == 503
        assert _pay(app).status_code == 200
        assert len(gateway.moves("sub_f")) == 1
        assert gateway.subscriptions["sub_i"]["trial_end"] == \
            I_PERIOD[1] + WEEK
        assert tr._referral().inviter_reward == "granted"

    def test_replays_and_both_payment_events_give_it_once(self, app, gateway):
        _setup(gateway)
        _pay(app, event_id="evt_a")
        assert _pay(app, event_id="evt_a").get_json()["status"] == \
            "duplicate"
        _post_event(app, _event("invoice.payment_succeeded", _invoice(),
                                event_id="evt_b"))
        _pay(app, event_id="evt_c", invoice_id="in_2")   # a later payment
        assert len(gateway.moves("sub_f")) == len(gateway.moves("sub_i")) == 1
        assert gateway.subscriptions["sub_i"]["trial_end"] == \
            I_PERIOD[1] + WEEK
        assert UserNotification.query.count() == 2

    def test_two_weeks_in_one_period_add_up(self, app, gateway):
        """Two friends of one inviter pay in the same period: 14 days, one
        paid period from where it began."""
        inviter, _friend = _setup(gateway)
        second = _user("gil", stripe_customer_id="cus_g",
                       stripe_subscription_id="sub_g",
                       subscription_status="trialing",
                       subscription_level="standard")
        _db.session.add(Referral(inviter_id=inviter.id, friend_id=second.id))
        _db.session.commit()
        gateway.subscriptions["sub_g"] = _sub("sub_g", "cus_g", F_PERIOD,
                                              trial=F_TRIAL)
        _pay(app)
        _post_event(app, _event("invoice.paid", {
            **_invoice("in_g"), "customer": "cus_g", "subscription": "sub_g"},
            event_id="evt_g"))
        sub = gateway.subscriptions["sub_i"]
        assert sub["trial_end"] == I_PERIOD[1] + 2 * WEEK
        assert sub["metadata"][stripe_billing.FREE_WEEK_FROM_KEY] == \
            str(I_PERIOD[0])
        # The subscription's own trial (none) is kept from the first week,
        # not taken from the trial the first week made.
        assert sub["metadata"][stripe_billing.OWN_TRIAL_KEY] == "none"
        i = _fresh(inviter.id)
        assert i.subscription_status == "active"
        assert i.subscription_period_end == _dt(I_PERIOD[1] + 2 * WEEK)
        assert i.subscription_trial_start is None
        assert i.subscription_trial_end is None
        assert spend.ceiling_period_start(i) == _dt(I_PERIOD[0])
        # 50 × 44 / 30 = 73.333… → 73.34.
        assert i.subscription_period_base_end == _dt(I_PERIOD[1])
        assert spend.get_user_spend_limit_usd(i, app.config) == 73.34

    def test_a_change_of_level_waiting_is_recorded_failed(self, app, gateway):
        """A downgrade waits for the period end in a subscription schedule,
        whose phases set the dates: no move, "failed", for the command."""
        _setup(gateway, inviter_sub=_sub("sub_i", "cus_i", I_PERIOD,
                                         schedule="sub_sched_1"))
        assert _pay(app).status_code == 200
        assert gateway.moves("sub_i") == []
        assert tr._referral().inviter_reward == "failed"
        assert tr._referral().friend_reward == "granted"

    def test_a_refusal_does_not_hold_the_event(self, app, gateway):
        _setup(gateway)
        gateway.refuse_update = True
        assert _pay(app).status_code == 200
        ref = tr._referral()
        assert (ref.friend_reward, ref.inviter_reward) == ("failed", "failed")
        assert UserNotification.query.count() == 0


# ── The inviter's week goes to what the inviter has ──────────────────────

LEVEL = 50.0       # Standard's ceiling (config default)
TRIAL_LIMIT = 30.0  # the trial's and the free period's (config default)


def _notice_body(user_id):
    return [n.body for n in UserNotification.query.filter_by(
        user_id=user_id).all()]


def _day_of(ts):
    d = _dt(ts)
    return f"{d.day} {d.strftime('%B %Y')}"


class TestCardTrial:
    """A card trial not paid yet: the trial ends one week later (the same
    call), stays a trial from its own start, and its ceiling grows in
    proportion: 30 × (14 + 7) / 14 = 45.00."""
    TRIAL = (NOW - 4 * DAY, NOW + 10 * DAY)

    def _setup(self, gateway):
        return _setup(gateway, inviter_kw={
            "subscription_status": "trialing",
            "subscription_ever_paid": False,
            "subscription_trial_used": True,
            "subscription_trial_sub_id": "sub_i",
            "subscription_trial_start": _dt(self.TRIAL[0]),
            "subscription_trial_end": _dt(self.TRIAL[1])},
            inviter_sub=_sub("sub_i", "cus_i", self.TRIAL,
                             status="trialing", trial=self.TRIAL))

    def test_the_trial_ends_one_week_later(self, app, gateway):
        inviter, _friend = self._setup(gateway)
        assert _pay(app).status_code == 200
        raw = gateway.subscriptions["sub_i"]
        assert raw["trial_end"] == self.TRIAL[1] + WEEK
        assert raw["trial_start"] == NOW   # what Stripe may do: a new start
        i = _fresh(inviter.id)
        assert i.subscription_status == "trialing"
        assert i.subscription_trial_start == _dt(self.TRIAL[0])
        assert i.subscription_trial_end == _dt(self.TRIAL[1] + WEEK)
        assert spend.trial_ceiling_start(i) == _dt(self.TRIAL[0])
        assert spend.trial_limit_usd(i, app.config) == 45.0
        assert tr._referral().inviter_reward == "granted"
        assert _notice_body(inviter.id) == [
            "Thank you for inviting a friend to Loore. You get a free week: "
            "your next payment moves one week later, to "
            f"{_day_of(self.TRIAL[1] + WEEK)}."]
        # A second week on the same trial: 30 × 28 / 14.
        second = _user("gil", stripe_customer_id="cus_g",
                       stripe_subscription_id="sub_g",
                       subscription_status="trialing",
                       subscription_level="standard")
        _db.session.add(Referral(inviter_id=inviter.id, friend_id=second.id))
        _db.session.commit()
        gateway.subscriptions["sub_g"] = _sub("sub_g", "cus_g", F_PERIOD,
                                              trial=F_TRIAL)
        _post_event(app, _event("invoice.paid", {
            **_invoice("in_g"), "customer": "cus_g",
            "subscription": "sub_g"}, event_id="evt_g"))
        i = _fresh(inviter.id)
        assert i.subscription_trial_end == _dt(self.TRIAL[1] + 2 * WEEK)
        assert i.subscription_trial_start == _dt(self.TRIAL[0])
        assert spend.trial_limit_usd(i, app.config) == 60.0

    def test_after_the_trial_the_first_period_counts_from_its_start(
            self, app, gateway):
        inviter, _friend = self._setup(gateway)
        _pay(app)
        sub = gateway.subscriptions["sub_i"]
        end = sub["trial_end"]
        sub["status"] = "active"
        sub["items"]["data"][0].update(current_period_start=end,
                                       current_period_end=end + 30 * DAY)
        _post_event(app, _event("customer.subscription.updated", sub,
                                event_id="evt_t"))
        i = _fresh(inviter.id)
        assert i.subscription_status == "active"
        assert i.subscription_trial_start == _dt(self.TRIAL[0])
        # The end before the week stays known after the trial (for the
        # time to the first payment and the first paid period).
        assert i.subscription_trial_base_end == _dt(self.TRIAL[1])
        assert spend.ceiling_period_start(i) == _dt(self.TRIAL[0])


class TestFreePeriod:
    """A free period of its own running (#849): one week longer, its
    ceiling in proportion (30 × 21 / 14 = 45.00), its end as the apps
    read it."""

    def _setup(self, app, gateway, started=NOW - 4 * DAY, days=14):
        from backend.models import Cohort, CohortInvitation
        app.config["COHORT_V1"] = True
        inviter, friend = _setup(gateway, inviter_kw={
            "stripe_customer_id": None, "stripe_subscription_id": None,
            "subscription_status": "none", "subscription_level": None,
            "subscription_ever_paid": False, "free_period_source": "cohort",
            "free_period_days": days, "free_period_started_at": _dt(started),
            "free_period_ends_at": _dt(started + days * DAY)})
        del gateway.subscriptions["sub_i"]
        founder = _user("founder", is_admin=True)
        cohort = Cohort(name="December", owner_user_id=founder.id,
                        free_days=14)
        _db.session.add(cohort)
        _db.session.flush()
        _db.session.add(CohortInvitation(
            cohort_id=cohort.id, code="c" * 32, x_handle="ines",
            user_id=inviter.id, claimed_at=_dt(started)))
        _db.session.commit()
        return inviter, friend

    def test_the_free_period_gets_one_week_longer(self, app, gateway):
        from backend.utils import free_period
        inviter, _friend = self._setup(app, gateway)
        state = _client(app, inviter).get("/api/referrals/invite").get_json()
        assert state["week_effect"] == "free_period"
        assert _pay(app).status_code == 200
        i = _fresh(inviter.id)
        ends = NOW + 10 * DAY + WEEK
        assert i.free_period_ends_at == _dt(ends)
        assert i.free_period_started_at == _dt(NOW - 4 * DAY)
        ref = tr._referral()
        assert (ref.inviter_reward, ref.inviter_week_until) == (
            "granted", _dt(ends))
        assert "update_subscription" not in [
            c[0] for c in gateway.calls if c[1:2] == ("sub_i",)]
        assert spend.trial_ceiling_start(i) == _dt(NOW - 4 * DAY)
        assert spend.trial_limit_usd(i, app.config) == 45.0
        out = free_period.payload(i)
        assert out["state"] == "running"
        assert out["ends_at"].startswith(_dt(ends).strftime("%Y-%m-%d"))
        assert out["ending_soon"] is False
        assert _notice_body(inviter.id) == [
            "Thank you for inviting a friend to Loore. You get a free week: "
            "your free period gets one week longer and now ends on "
            f"{_day_of(ends)}."]

    def test_the_ending_notice_follows_the_new_end(self, app, gateway):
        from backend.utils import free_period
        inviter, _friend = self._setup(app, gateway, started=NOW - 12 * DAY)
        assert free_period.payload(_fresh(inviter.id))["ending_soon"] is True
        _pay(app)
        assert free_period.payload(_fresh(inviter.id))["ending_soon"] is False


NOTHING_RUNNING = {
    "no subscription": ({"stripe_subscription_id": None,
                         "subscription_status": "none",
                         "subscription_level": None,
                         "subscription_ever_paid": False}, None),
    "subscription ended": ({"subscription_status": "ended"},
                           _sub("sub_i", "cus_i", I_PERIOD,
                                status="canceled")),
    "access set by hand": ({"plan": "alpha", "stripe_subscription_id": None,
                            "subscription_status": "none",
                            "subscription_ever_paid": False}, None),
    "cancelled": ({"subscription_cancel_at_period_end": True},
                  _sub("sub_i", "cus_i", I_PERIOD,
                       cancel_at_period_end=True, cancel_at=I_PERIOD[1])),
    "cancelled at Stripe, not yet here": (
        {}, _sub("sub_i", "cus_i", I_PERIOD, cancel_at_period_end=True,
                 cancel_at=I_PERIOD[1])),
    "failed payment": ({"subscription_status": "past_due"},
                       _sub("sub_i", "cus_i", I_PERIOD, status="past_due")),
}


ACCOUNT_EFFECT = {"cancelled": "cancelling",
                  "cancelled at Stripe, not yet here": "payment",
                  "failed payment": "payment_due"}
NOTICE_KIND = {"cancelled": "cancelling",
               "cancelled at Stripe, not yet here": "cancelling",
               "failed payment": "payment_due"}
KEPT_NOTICE = {
    "kept": "your week is kept and added when you subscribe.",
    "cancelling": "it is kept and added if you continue your subscription "
                  "or subscribe again.",
    "payment_due": "it is added once your current payment goes through.",
}


@pytest.mark.parametrize("case", sorted(NOTHING_RUNNING))
def test_with_nothing_running_the_week_is_kept(app, gateway, case):
    inviter_kw, inviter_sub = copy.deepcopy(NOTHING_RUNNING[case])
    inviter, friend = _setup(gateway, inviter_kw=inviter_kw,
                             inviter_sub=inviter_sub)
    if inviter_sub is None:
        del gateway.subscriptions["sub_i"]
    state = _client(app, inviter).get("/api/referrals/invite").get_json()
    # Account reads what Loore recorded; the event of a cancellation made
    # a moment ago has not arrived, the week still follows Stripe.
    assert state["week_effect"] == ACCOUNT_EFFECT.get(case, "kept")
    assert _pay(app).status_code == 200
    ref = tr._referral()
    assert (ref.inviter_reward, ref.inviter_week_until) == ("owed", None)
    assert ref.friend_reward == "granted"
    assert gateway.moves("sub_i") == []
    assert gateway.credits() == []
    assert _notice_body(inviter.id) == [
        "Thank you for inviting a friend to Loore. You get a free week: "
        + KEPT_NOTICE[NOTICE_KIND.get(case, "kept")]]
    # It opens nothing by itself.
    assert _fresh(inviter.id).subscription_status == \
        (inviter_kw.get("subscription_status") or "active")


@pytest.mark.parametrize("started,ends", [
    (NOW - 20 * DAY, NOW - 6 * DAY),     # its days ended
    (None, None),                        # never started
])
def test_a_free_period_not_running_keeps_the_week(app, gateway, started,
                                                  ends):
    inviter, _friend = TestFreePeriod()._setup(app, gateway)
    i = _fresh(inviter.id)
    i.free_period_started_at = _dt(started) if started else None
    i.free_period_ends_at = _dt(ends) if ends else None
    _db.session.commit()
    _pay(app)
    assert tr._referral().inviter_reward == "owed"
    i = _fresh(inviter.id)
    assert i.free_period_ends_at == (_dt(ends) if ends else None)


class TestKeptWeek:
    """Kept, then added to the first paid period of the next subscription
    (one week longer, its ceiling in proportion), once; two add up; gone
    with the account."""

    def _kept(self, app, gateway, friends=1):
        inviter, friend = _setup(gateway, inviter_kw={
            "stripe_subscription_id": "sub_old", "subscription_status":
            "ended", "subscription_ever_paid": True})
        gateway.subscriptions["sub_old"] = _sub("sub_old", "cus_i", I_PERIOD,
                                                status="canceled")
        _pay(app)
        for n in range(1, friends):
            other = _user(f"f{n}", stripe_customer_id=f"cus_{n}",
                          stripe_subscription_id=f"sub_{n}",
                          subscription_status="trialing",
                          subscription_level="standard")
            _db.session.add(Referral(inviter_id=inviter.id,
                                     friend_id=other.id))
            _db.session.commit()
            gateway.subscriptions[f"sub_{n}"] = _sub(
                f"sub_{n}", f"cus_{n}", F_PERIOD, trial=F_TRIAL)
            _post_event(app, _event("invoice.paid", {
                **_invoice(f"in_{n}"), "customer": f"cus_{n}",
                "subscription": f"sub_{n}"}, event_id=f"evt_k{n}"))
        assert Referral.query.filter_by(inviter_reward="owed").count() == \
            friends
        return inviter

    def _subscribes(self, app, gateway, event_id="evt_new"):
        period = (NOW, NOW + 30 * DAY)
        gateway.subscriptions.setdefault(
            "sub_new", _sub("sub_new", "cus_i", period))
        return _post_event(app, _event("invoice.paid", {
            "id": "in_new", "object": "invoice", "customer": "cus_i",
            "subscription": "sub_new", "amount_paid": 3570, "total": 3570,
            "currency": "usd", "status": "paid"}, event_id=event_id))

    def test_added_to_the_first_paid_period(self, app, gateway):
        inviter = self._kept(app, gateway)
        assert self._subscribes(app, gateway).status_code == 200
        raw = gateway.subscriptions["sub_new"]
        assert raw["trial_end"] == NOW + 37 * DAY
        i = _fresh(inviter.id)
        assert i.stripe_subscription_id == "sub_new"
        assert i.subscription_status == "active"
        assert i.subscription_period_start == _dt(NOW)
        assert i.subscription_period_end == _dt(NOW + 37 * DAY)
        # 50 × 37 / 30 = 61.666… → 61.67, for this period only.
        assert spend.get_user_spend_limit_usd(i, app.config) == 61.67
        ref = tr._referral()
        assert (ref.inviter_reward, ref.inviter_week_until) == (
            "granted", _dt(NOW + 37 * DAY))
        assert _notice_body(inviter.id)[-1] == (
            "Your free week from an invitation is added: your next payment "
            f"moves one week later, to {_day_of(NOW + 37 * DAY)}.")
        # A later payment adds nothing more.
        self._subscribes(app, gateway, event_id="evt_again")
        assert len(gateway.moves("sub_new")) == 1

    def test_two_kept_weeks_add_up(self, app, gateway):
        inviter = self._kept(app, gateway, friends=2)
        self._subscribes(app, gateway)
        i = _fresh(inviter.id)
        assert i.subscription_period_end == _dt(NOW + 44 * DAY)
        # 50 × 44 / 30 = 73.333… → 73.34.
        assert spend.get_user_spend_limit_usd(i, app.config) == 73.34
        assert Referral.query.filter_by(inviter_reward="owed").count() == 0

    def test_a_lost_answer_adds_it_once(self, app, gateway):
        self._kept(app, gateway)
        gateway.fail_after_update = 1
        assert self._subscribes(app, gateway).status_code == 503
        assert tr._referral().inviter_reward == "owed"
        assert self._subscribes(app, gateway).status_code == 200
        assert len(gateway.moves("sub_new")) == 1
        assert gateway.subscriptions["sub_new"]["trial_end"] == \
            NOW + 37 * DAY
        assert tr._referral().inviter_reward == "granted"

    def test_a_cancelled_new_subscription_keeps_it(self, app, gateway):
        self._kept(app, gateway)
        gateway.subscriptions["sub_new"] = _sub(
            "sub_new", "cus_i", (NOW, NOW + 30 * DAY),
            cancel_at_period_end=True, cancel_at=NOW + 30 * DAY)
        _post_event(app, _event("invoice.paid", {
            "id": "in_new", "object": "invoice", "customer": "cus_i",
            "subscription": "sub_new", "amount_paid": 3570, "total": 3570,
            "currency": "usd", "status": "paid"}, event_id="evt_c"))
        assert gateway.moves("sub_new") == []
        assert tr._referral().inviter_reward == "owed"

    def test_gone_with_the_account(self, app, gateway):
        from backend.utils import account_deletion
        inviter = self._kept(app, gateway)
        i = _fresh(inviter.id)
        i.stripe_customer_id = None
        i.stripe_subscription_id = None
        # What the content purge removes before (its notices).
        UserNotification.query.filter_by(user_id=inviter.id).delete()
        _db.session.commit()
        counts, _after = account_deletion.delete_identity(
            inviter.id, notify=False, reserve_handles=False)
        _db.session.commit()
        assert counts["referral.owed_week"] == 1
        ref = tr._referral()
        assert ref.inviter_id is None
        assert ref.inviter_reward == "skipped_deleted"


def test_a_friend_who_cancelled_at_once_gets_nothing(app, gateway):
    """The friend qualifies by the first payment, but a subscription
    cancelled at the period end has no next payment to move."""
    _setup(gateway, friend_sub=_sub("sub_f", "cus_f", F_PERIOD,
                                    trial=F_TRIAL, cancel_at_period_end=True,
                                    cancel_at=F_PERIOD[1]))
    assert _pay(app).status_code == 200
    ref = tr._referral()
    assert (ref.friend_reward, ref.inviter_reward) == (
        "skipped_not_paying", "granted")
    assert gateway.moves("sub_f") == []


# ── The inviter's week needs a payment worth the credit ──────────────────
# The threshold is referral_credit's amount: a quarter of Standard's 30.00
# USD before tax, 7.50 USD (750 cents), what the credit path caps the
# inviter's credit with.

def _pay_amount(app, amount, event_id="evt_1", currency="usd",
                invoice_id="in_1"):
    return _post_event(app, _event("invoice.paid", {
        **_invoice(invoice_id, amount=amount), "currency": currency},
        event_id=event_id))


def test_the_threshold_is_the_credit(app):
    assert referrals.referral_credit(app.config) == (750, "usd")


def test_a_first_invoice_of_zero_gives_no_one_anything(app, gateway):
    """Control (unchanged): a first invoice of 0.00 (a 100 % code) is not
    a payment: no week for either side, nothing recorded."""
    _setup(gateway)
    assert _pay_amount(app, 0).status_code == 200
    assert gateway.moves("sub_f") == gateway.moves("sub_i") == []
    assert tr._referral().rewarded_at is None


@pytest.mark.parametrize("amount,inviter", [
    (1, "skipped_low_payment"),
    (749, "skipped_low_payment"),
    (750, "granted"),
    (3570, "granted"),
])
def test_the_inviters_week_needs_the_credits_worth(
        app, gateway, amount, inviter):
    """Below 7.50 the inviter gets nothing (no move, no notice); the
    friend, who paid, gets its week whatever the amount, as its credit
    has no cap."""
    inviter_user, friend = _setup(gateway)
    assert _pay_amount(app, amount).status_code == 200
    ref = tr._referral()
    assert (ref.friend_reward, ref.inviter_reward) == ("granted", inviter)
    assert len(gateway.moves("sub_f")) == 1
    moved = inviter == "granted"
    assert len(gateway.moves("sub_i")) == (1 if moved else 0)
    noticed = {n.user_id for n in UserNotification.query.all()}
    assert noticed == ({friend.id, inviter_user.id} if moved
                       else {friend.id})


def test_another_currency_cannot_be_compared(app, gateway):
    _setup(gateway)
    _pay_amount(app, 3570, currency="eur")
    ref = tr._referral()
    assert (ref.friend_reward, ref.inviter_reward) == (
        "granted", "skipped_low_payment")


def test_a_side_skipped_for_a_low_payment_is_not_retried(app, gateway):
    """A resent event, a later payment above the threshold and the command
    all leave it as it is."""
    from backend.billing_cli import referral_week_command
    _setup(gateway)
    _pay_amount(app, 500, event_id="evt_a")
    _pay_amount(app, 500, event_id="evt_a")      # resent
    _pay_amount(app, 3570, event_id="evt_b", invoice_id="in_2")
    ref = tr._referral()
    assert ref.inviter_reward == "skipped_low_payment"
    assert gateway.moves("sub_i") == []
    out = app.test_cli_runner().invoke(referral_week_command, [
        "--referral", str(ref.id), "--side", "inviter", "--apply"])
    assert out.exit_code != 0
    assert gateway.moves("sub_i") == []


# ── Never a trial in Loore ───────────────────────────────────────────────

class TestNotATrial:
    def test_later_events_keep_it_a_paid_period(self, app, gateway):
        """customer.subscription.updated and trial_will_end about the moved
        subscription: active, its own trial, no notice."""
        inviter, _friend = _setup(gateway)
        _pay(app)
        raw = gateway.subscriptions["sub_i"]
        assert raw["status"] == "trialing"
        for n, etype in enumerate(("customer.subscription.updated",
                                   "customer.subscription.trial_will_end")):
            r = _post_event(app, _event(etype, raw, event_id=f"evt_s{n}"))
            assert r.status_code == 200
        i = _fresh(inviter.id)
        assert i.subscription_status == "active"
        assert i.subscription_trial_start is None
        assert i.subscription_trial_used is False
        assert UserNotification.query.filter_by(
            user_id=inviter.id).count() == 1
        state = _client(app, i).get(
            "/api/dashboard/?profile=0").get_json()["user"]["subscription"]
        assert state["status"] == "active"
        assert state["trial_end"] is None
        assert state["current_period_end"].startswith(
            _dt(I_PERIOD[1] + WEEK).strftime("%Y-%m-%d"))

    def test_no_second_trial_cancellation(self, app, gateway):
        """An account whose trial was used on an earlier subscription: the
        moved one is not cancelled and refunded as a second trial."""
        inviter, _friend = _setup(gateway, inviter_kw={
            "subscription_trial_used": True,
            "subscription_trial_sub_id": "sub_old"})
        _pay(app)
        _post_event(app, _event("customer.subscription.updated",
                                gateway.subscriptions["sub_i"],
                                event_id="evt_u"))
        assert "cancel_subscription" not in gateway.names()
        assert _fresh(inviter.id).subscription_status == "active"

    def test_no_trial_card_check(self, app, gateway):
        """A card that had a trial on another account: without the reading
        as paid, the moved subscription would be cancelled as a trial."""
        inviter, _friend = _setup(gateway)
        app.config["TRIAL_CARD_HASH_KEY"] = "k"
        other = _user("olga")
        _db.session.add(TrialCard(card_hash=trial_cards.card_hash("fp", {
            "TRIAL_CARD_HASH_KEY": "k"}), user_id=other.id,
            created_at=datetime.utcnow()))
        _db.session.commit()
        gateway.subscriptions["sub_i"]["default_payment_method"] = {
            "type": "card", "card": {"fingerprint": "fp"}}
        _pay(app)
        raw = gateway.subscriptions["sub_i"]
        assert trial_cards.trial_card_refused(gateway, _fresh(inviter.id),
                                              raw) is True   # the hazard
        _post_event(app, _event("customer.subscription.updated", raw,
                                event_id="evt_u"))
        assert "cancel_subscription" not in gateway.names()
        assert _fresh(inviter.id).subscription_status == "active"

    def test_a_trial_added_in_the_dashboard_stays_a_trial(self):
        sub = _sub("sub_x", "cus_x", (NOW, NOW + 9 * DAY), status="trialing",
                   trial=(NOW, NOW + 9 * DAY))
        assert stripe_billing.free_weeks_as_paid(sub) is sub
        # One added after a week ended: the keys name another end.
        sub["metadata"] = {stripe_billing.FREE_WEEK_UNTIL_KEY: str(NOW),
                           stripe_billing.OWN_TRIAL_KEY: "none"}
        assert stripe_billing.free_weeks_as_paid(sub)["status"] == "trialing"

    def test_the_reading_is_stable_and_copies(self):
        sub = _sub("sub_x", "cus_x", (NOW, NOW + 9 * DAY), status="trialing",
                   trial=(NOW, NOW + 9 * DAY))
        sub["metadata"] = {
            stripe_billing.FREE_WEEK_UNTIL_KEY: str(NOW + 9 * DAY),
            stripe_billing.FREE_WEEK_FROM_KEY: str(NOW - 23 * DAY),
            stripe_billing.OWN_TRIAL_KEY: f"{NOW - 40 * DAY}:"
                                          f"{NOW - 26 * DAY}"}
        seen = stripe_billing.free_weeks_as_paid(sub)
        assert seen["status"] == "active"
        assert (seen["trial_start"], seen["trial_end"]) == (
            NOW - 40 * DAY, NOW - 26 * DAY)
        assert seen["items"]["data"][0]["current_period_start"] == \
            NOW - 23 * DAY
        assert stripe_billing.free_weeks_as_paid(seen) == seen
        assert sub["status"] == "trialing"
        assert sub["items"]["data"][0]["current_period_start"] == NOW

    def test_the_period_reread_and_the_prepared_account_move(
            self, app, gateway):
        from backend.utils import period_reread, prepared_accounts
        inviter, _friend = _setup(gateway)
        _pay(app)
        raw = gateway.subscriptions["sub_i"]
        i = _fresh(inviter.id)
        i.subscription_ever_paid = False
        assert period_reread._payment_unrecorded(i, raw) is True
        # The database a moment behind (it still says trialing): the move
        # of a prepared account does not end the week as a trial.
        i.subscription_status = "trialing"
        with pytest.raises(prepared_accounts.MoveRefused):
            prepared_accounts._end_trial(i)
        assert "cancel_subscription" not in gateway.names()


# ── The usage limit across the longer period ─────────────────────────────

class TestUsageLimit:
    def test_one_ceiling_over_the_longer_period(self, app, gateway):
        inviter, friend = _setup(gateway)
        app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
        _db.session.add(APICostLog(
            user_id=inviter.id, model_id="m", request_type="reply",
            input_tokens=0, output_tokens=0, cost_microdollars=5_000_000,
            created_at=_dt(I_PERIOD[0] + DAY)))
        _db.session.commit()
        _pay(app)
        i, f = _fresh(inviter.id), _fresh(friend.id)
        for user in (i, f):
            assert spend.under_trial_ceiling(user) is False
            assert spend.trial_limit_usd(user, app.config) == 0
        # The paid period from where it began, to the new date: the spend
        # before the week still counts, no second allowance.
        assert spend.ceiling_period_start(i) == _dt(I_PERIOD[0])
        assert spend.counted_spend_microdollars(i, app.config) >= 5_000_000
        # The friend's first paid period counts from the trial's start, as
        # before the week.
        assert spend.ceiling_period_start(f) == _dt(F_TRIAL[0])
        # Each period one week longer, its ceiling in proportion from the
        # actual dates: 50 × 37 / 30 = 61.666… → 61.67 (rounded up).
        for user in (i, f):
            assert spend.get_user_spend_limit_usd(user, app.config) == 61.67
            assert spend.get_user_spend_limit_usd(
                user, app.config, scaled=False) == LEVEL

    def test_the_lift_date_reads_the_moved_date_and_the_longer_ceiling(
            self, app, gateway):
        from backend.utils.spend import _add_months
        inviter, _friend = _setup(gateway)
        _pay(app)
        moved = _dt(I_PERIOD[1] + WEEK).date()
        cost = {"user_id": inviter.id, "model_id": "m",
                "request_type": "reply", "input_tokens": 0,
                "output_tokens": 0, "created_at": _dt(I_PERIOD[0] + DAY)}
        # 61.67 spent: blocked until the moved date.
        _db.session.add(APICostLog(cost_microdollars=61_670_000, **cost))
        _db.session.commit()
        i = _fresh(inviter.id)
        assert spend.spend_cap_lift_date(i, app.config) == moved
        # 50.00 more is a whole normal period's ceiling beyond it: one
        # period later (with the longer ceiling it would still be 0).
        _db.session.add(APICostLog(cost_microdollars=50_000_000, **cost))
        _db.session.commit()
        assert spend.spend_cap_lift_date(_fresh(inviter.id), app.config) == \
            _add_months(moved, 1)

    def test_the_next_period_starts_on_the_new_date(self, app, gateway):
        inviter, _friend = _setup(gateway)
        _pay(app)
        renewed = gateway.renew("sub_i")
        _post_event(app, _event("customer.subscription.updated", renewed,
                                event_id="evt_r"))
        i = _fresh(inviter.id)
        assert i.subscription_status == "active"
        assert i.subscription_period_start == _dt(I_PERIOD[1] + WEEK)
        assert i.subscription_period_end == _dt(I_PERIOD[1] + WEEK
                                                + 30 * DAY)
        assert i.subscription_trial_end is None
        assert spend.ceiling_period_start(i) == _dt(I_PERIOD[1] + WEEK)
        # The next period has the normal ceiling.
        assert i.subscription_period_base_end is None
        assert spend.get_user_spend_limit_usd(i, app.config) == LEVEL


# ── Marks ────────────────────────────────────────────────────────────────

def test_marks_of_weeks_over_and_recorded_are_dropped(app, gateway):
    inviter, _friend = _setup(gateway)
    old = Referral(inviter_id=inviter.id, friend_id=None,
                   inviter_reward="granted")
    open_ = Referral(inviter_id=inviter.id, friend_id=None,
                     inviter_reward=None)
    _db.session.add_all([old, open_])
    _db.session.commit()
    past = str(NOW - 30 * DAY)
    gateway.subscriptions["sub_i"]["metadata"] = {
        f"loore_free_week_{old.id}_inviter": past,
        f"loore_free_week_{open_.id}_inviter": past,
        "loore_user_id": "1"}
    _pay(app)
    meta = gateway.subscriptions["sub_i"]["metadata"]
    assert f"loore_free_week_{old.id}_inviter" not in meta
    assert f"loore_free_week_{open_.id}_inviter" in meta
    ref = Referral.query.filter_by(friend_id=_friend.id).one()
    assert meta[f"loore_free_week_{ref.id}_inviter"] == \
        str(I_PERIOD[1] + WEEK)
    assert meta["loore_user_id"] == "1"


# ── Account and admin ────────────────────────────────────────────────────

def test_the_invite_state_names_no_amount(app, gateway):
    inviter, friend = _setup(gateway)
    state = _client(app, inviter).get("/api/referrals/invite").get_json()
    assert state["reward"] == "week"
    assert state["credit"] is None
    assert state["week_effect"] == "payment"
    assert "pays" not in state
    trialing = _user("tia", stripe_subscription_id="sub_t",
                     subscription_status="trialing",
                     subscription_level="standard")
    state = _client(app, trialing).get("/api/referrals/invite").get_json()
    assert state["week_effect"] == "payment"
    nothing = _user("una")
    state = _client(app, nothing).get("/api/referrals/invite").get_json()
    assert state["week_effect"] == "kept"


def test_the_invite_state_under_credit_is_as_before(app_credit, gateway):
    inviter, _friend = _setup(gateway)
    state = _client(app_credit, inviter).get(
        "/api/referrals/invite").get_json()
    assert state["credit"] == {"cents": 750, "currency": "usd"}
    assert "reward" not in state and "pays" not in state


def test_the_admin_list(app, gateway):
    _setup(gateway)
    _pay(app)
    admin = _user("root", is_admin=True)
    data = _client(app, admin).get("/api/admin/referrals").get_json()
    assert data["reward"] == "week" and data["credit"] is None
    row = [r for r in data["referrals"] if r["friend"] == "fred"][0]
    assert row["inviter_reward"] == "granted"
    assert row["inviter_week_until"].startswith(
        _dt(I_PERIOD[1] + WEEK).strftime("%Y-%m-%d"))
    assert row["inviter_credit_cents"] is None


def test_the_command_gives_a_failed_week_again(app, gateway):
    from backend.billing_cli import referral_week_command
    inviter, _friend = _setup(gateway)
    gateway.refuse_update = True
    _pay(app)
    ref = tr._referral()
    assert ref.inviter_reward == "failed"
    runner = app.test_cli_runner()
    shown = runner.invoke(referral_week_command, [
        "--referral", str(ref.id), "--side", "inviter"])
    assert shown.exit_code == 0 and "failed" in shown.output
    assert gateway.subscriptions["sub_i"]["trial_end"] is None
    gateway.refuse_update = False
    done = runner.invoke(referral_week_command, [
        "--referral", str(ref.id), "--side", "inviter", "--apply"])
    assert done.exit_code == 0, done.output
    assert gateway.subscriptions["sub_i"]["trial_end"] == I_PERIOD[1] + WEEK
    assert tr._referral().inviter_reward == "granted"
    assert UserNotification.query.filter_by(user_id=inviter.id).count() == 1
    again = runner.invoke(referral_week_command, [
        "--referral", str(ref.id), "--side", "inviter", "--apply"])
    assert again.exit_code != 0
    # The refused call and the one that moved it; nothing after.
    assert len(gateway.moves("sub_i")) == 2
    assert gateway.subscriptions["sub_i"]["trial_end"] == I_PERIOD[1] + WEEK


def test_no_timedelta_drift():
    assert referrals.WEEK_SECONDS == timedelta(days=7).total_seconds()


# ── The review's corrections ─────────────────────────────────────────────

class TestUnpaidPeriod:
    """Nothing is moved while the current period's invoice is not paid:
    the week is kept and added once it is."""

    @pytest.mark.parametrize("status", ["open", "draft", "uncollectible"])
    def test_an_unpaid_invoice_keeps_the_week(self, app, gateway, status):
        inviter, _friend = _setup(gateway)
        gateway.subscriptions["sub_i"]["latest_invoice"] = "in_i"
        gateway.invoices["in_i"] = {"id": "in_i", "status": status,
                                    "amount_paid": 0, "total": 3570,
                                    "subscription": "sub_i"}
        assert _pay(app).status_code == 200
        assert gateway.moves("sub_i") == []
        assert tr._referral().inviter_reward == "owed"
        assert _notice_body(inviter.id) == [
            "Thank you for inviting a friend to Loore. You get a free week: "
            "it is added once your current payment goes through."]
        # The invoice is paid: the week is added to that period.
        gateway.invoices["in_i"].update(status="paid", amount_paid=3570)
        _post_event(app, _event("invoice.paid", {
            "id": "in_i", "object": "invoice", "customer": "cus_i",
            "subscription": "sub_i", "amount_paid": 3570, "total": 3570,
            "currency": "usd", "status": "paid"}, event_id="evt_i"))
        assert gateway.subscriptions["sub_i"]["trial_end"] == \
            I_PERIOD[1] + WEEK
        assert tr._referral().inviter_reward == "granted"

    def test_an_incomplete_subscription_keeps_the_week(self, app, gateway):
        _setup(gateway, inviter_sub=_sub("sub_i", "cus_i", I_PERIOD,
                                         status="incomplete"))
        _pay(app)
        assert gateway.moves("sub_i") == []
        assert tr._referral().inviter_reward == "owed"

    def test_the_first_payment_after_a_trial_not_through(self, app, gateway):
        """Active at Stripe at the trial's end, its first invoice not paid
        yet: kept; Account says it is added once the payment goes
        through."""
        inviter, _friend = _setup(gateway, inviter_kw={
            "subscription_ever_paid": False,
            "subscription_trial_start": _dt(NOW - 14 * DAY),
            "subscription_trial_end": _dt(NOW)},
            inviter_sub=_sub("sub_i", "cus_i", (NOW, NOW + 30 * DAY),
                             trial=(NOW - 14 * DAY, NOW),
                             latest_invoice="in_first"))
        gateway.invoices["in_first"] = {"id": "in_first", "status": "draft",
                                        "amount_paid": 0, "total": 3570}
        state = _client(app, inviter).get("/api/referrals/invite").get_json()
        assert state["week_effect"] == "payment_due"
        _pay(app)
        assert gateway.moves("sub_i") == []
        assert tr._referral().inviter_reward == "owed"


class TestRefundAfterAMove:
    """A full refund of the period's payment after a move is read as a
    refund of the current payment, as without a move: access ends and the
    subscription is cancelled, so nothing is charged on the moved date."""

    def _moved(self, app, gateway):
        inviter, friend = _setup(gateway, friend_sub=_sub(
            "sub_f", "cus_f", F_PERIOD, trial=F_TRIAL,
            latest_invoice="in_1"))
        gateway.invoices["in_1"] = {
            "id": "in_1", "object": "invoice", "status": "paid",
            "amount_paid": 3570, "total": 3570, "payment_intent": "pi_1",
            "subscription": "sub_f"}
        assert _pay(app).status_code == 200
        latest = gateway.subscriptions["sub_f"]["latest_invoice"]
        assert gateway.invoices[latest]["amount_paid"] == 0
        assert gateway.subscriptions["sub_f"]["metadata"][
            stripe_billing.FREE_WEEK_INVOICE_KEY] == "in_1"
        return friend

    def _refund(self, app, amount_refunded, event_id="evt_ref"):
        return _post_event(app, _event("charge.refunded", {
            "id": "ch_1", "object": "charge", "customer": "cus_f",
            "payment_intent": "pi_1", "amount": 3570,
            "amount_refunded": amount_refunded,
            "refunded": amount_refunded >= 3570}, event_id=event_id))

    def test_a_full_refund_ends_it(self, app, gateway):
        friend = self._moved(app, gateway)
        assert self._refund(app, 3570).status_code == 200
        f = _fresh(friend.id)
        assert f.subscription_revoked == "refund"
        assert ("cancel_subscription", "sub_f") in gateway.calls
        assert f.subscription_grants_access is False

    def test_a_partial_refund_changes_nothing(self, app, gateway):
        friend = self._moved(app, gateway)
        self._refund(app, 1000)
        assert _fresh(friend.id).subscription_revoked is None
        assert ("cancel_subscription", "sub_f") not in gateway.calls


class TestLevelDuringAMovedPeriod:
    """While Stripe holds a moved period as trialing, the portal offers no
    change of level and Account says when it can be made; a price changed
    anyway gives no higher ceiling until it is paid."""

    def test_the_portal_offers_no_change_of_level(self, app, gateway):
        inviter, _friend = _setup(gateway)
        _pay(app)
        r = _client(app, _fresh(inviter.id)).post("/api/billing/portal")
        assert r.status_code == 200, r.get_data(as_text=True)
        made = [c[1] for c in gateway.calls
                if c[0] == "create_portal_configuration"]
        assert len(made) == 1
        assert made[0]["features"]["subscription_update"] == {
            "enabled": False}
        assert made[0]["metadata"] == {
            stripe_billing.PORTAL_METADATA_KEY: "fixed_level"}
        session = [c[1] for c in gateway.calls
                   if c[0] == "create_portal_session"][-1]
        assert session["configuration"] == gateway.portal_configs[0]["id"]
        # Once made, it is found again.
        _client(app, _fresh(inviter.id)).post("/api/billing/portal")
        assert len([c for c in gateway.calls
                    if c[0] == "create_portal_configuration"]) == 1

    def test_outside_a_moved_period_the_usual_portal(self, app, gateway):
        inviter, _friend = _setup(gateway)
        gateway.portal_configs.append({
            "id": "bpc_main",
            "metadata": {stripe_billing.PORTAL_METADATA_KEY: "1"}})
        _client(app, _fresh(inviter.id)).post("/api/billing/portal")
        session = [c[1] for c in gateway.calls
                   if c[0] == "create_portal_session"][-1]
        assert session["configuration"] == "bpc_main"
        state = _client(app, _fresh(inviter.id)).get(
            "/api/dashboard/?profile=0").get_json()["user"]["subscription"]
        assert "level_change_after" not in state

    def test_account_says_when(self, app, gateway):
        inviter, _friend = _setup(gateway)
        _pay(app)
        state = _client(app, _fresh(inviter.id)).get(
            "/api/dashboard/?profile=0").get_json()["user"]["subscription"]
        assert state["level_change_after"].startswith(
            _dt(I_PERIOD[1] + WEEK).strftime("%Y-%m-%d"))

    def test_a_price_not_yet_paid_gives_no_higher_ceiling(self, app, gateway):
        inviter, _friend = _setup(gateway)
        _pay(app)
        sub = gateway.subscriptions["sub_i"]
        sub["items"]["data"][0]["price"] = {
            "id": "price_supporter",
            "lookup_key": stripe_billing.PRICE_LOOKUP_KEYS["supporter"]}
        _post_event(app, _event("customer.subscription.updated", sub,
                                event_id="evt_up"))
        i = _fresh(inviter.id)
        assert i.subscription_level == "standard"
        assert spend.get_user_spend_limit_usd(i, app.config) == 61.67
        # Paid at the moved date: the higher level from then.
        renewed = gateway.renew("sub_i")
        _post_event(app, _event("customer.subscription.updated", renewed,
                                event_id="evt_r2"))
        i = _fresh(inviter.id)
        assert i.subscription_level == "supporter"
        assert spend.get_user_spend_limit_usd(i, app.config) == 100.0


class TestLengthenedTrialAddsUsage:
    TRIAL = TestCardTrial.TRIAL

    def test_the_end_of_the_trial_to_its_first_payment(self, app, gateway):
        """Between the trial's end and its first payment the trial's
        ceiling stays the longer one."""
        inviter, _friend = TestCardTrial()._setup(gateway)
        _pay(app)
        sub = gateway.subscriptions["sub_i"]
        end = sub["trial_end"]
        sub["status"] = "active"
        sub["items"]["data"][0].update(current_period_start=end,
                                       current_period_end=end + 30 * DAY)
        _post_event(app, _event("customer.subscription.updated", sub,
                                event_id="evt_t"))
        i = _fresh(inviter.id)
        assert spend.under_trial_ceiling(i) is True
        assert spend.trial_limit_usd(i, app.config) == 45.0

    def test_the_first_paid_period_keeps_the_trials_extra(self, app,
                                                          gateway):
        """The trial's 30.00 grew to 45.00; the first paid period, which
        counts from the trial's start, has 50.00 + 15.00, so the extra is
        not taken from it. The period after has 50.00."""
        inviter, _friend = TestCardTrial()._setup(gateway)
        _pay(app)
        sub = gateway.subscriptions["sub_i"]
        end = sub["trial_end"]
        sub["status"] = "active"
        sub["items"]["data"][0].update(current_period_start=end,
                                       current_period_end=end + 30 * DAY)
        _post_event(app, _event("invoice.paid", {
            "id": "in_t", "object": "invoice", "customer": "cus_i",
            "subscription": "sub_i", "amount_paid": 3570, "total": 3570,
            "currency": "usd", "status": "paid"}, event_id="evt_tp"))
        i = _fresh(inviter.id)
        assert i.subscription_ever_paid is True
        assert spend.ceiling_period_start(i) == _dt(self.TRIAL[0])
        assert spend.get_user_spend_limit_usd(i, app.config) == 65.0
        renewed = gateway.renew("sub_i")
        _post_event(app, _event("customer.subscription.updated", renewed,
                                event_id="evt_n"))
        assert spend.get_user_spend_limit_usd(
            _fresh(inviter.id), app.config) == LEVEL

    def test_a_paid_week_in_the_first_period_keeps_the_trials_extra(
            self, app, gateway):
        """A second invite pays during the first paid period: the period's
        own week and the trial's extra both stay."""
        inviter, _friend = TestCardTrial()._setup(gateway)
        _pay(app)
        sub = gateway.subscriptions["sub_i"]
        end = sub["trial_end"]
        sub["status"] = "active"
        sub["items"]["data"][0].update(current_period_start=end,
                                       current_period_end=end + 30 * DAY)
        _post_event(app, _event("invoice.paid", {
            "id": "in_t", "object": "invoice", "customer": "cus_i",
            "subscription": "sub_i", "amount_paid": 3570, "total": 3570,
            "currency": "usd", "status": "paid"}, event_id="evt_tp"))
        second = _user("gil", stripe_customer_id="cus_g",
                       stripe_subscription_id="sub_g",
                       subscription_status="trialing",
                       subscription_level="standard")
        _db.session.add(Referral(inviter_id=inviter.id, friend_id=second.id))
        _db.session.commit()
        gateway.subscriptions["sub_g"] = _sub("sub_g", "cus_g", F_PERIOD,
                                              trial=F_TRIAL)
        _post_event(app, _event("invoice.paid", {
            **_invoice("in_g"), "customer": "cus_g",
            "subscription": "sub_g"}, event_id="evt_g"))
        i = _fresh(inviter.id)
        assert i.subscription_period_end == _dt(end + 37 * DAY)
        assert i.subscription_trial_start == _dt(self.TRIAL[0])
        # 50 × 37/30 → 61.67, plus the trial's 15.00.
        assert spend.get_user_spend_limit_usd(i, app.config) == 76.67


class TestAlphaMonthAndALateSubscription:
    """An alpha tester (#438) who subscribed two days before the free
    month's end: the trial's ceiling (Standard's, over the month and the
    trial) grows by 7 days of that 30-day stretch, not of the 3-day
    trial."""

    def test_the_week_is_seven_days_of_the_stretch(self, app, gateway):
        month = (NOW - 28 * DAY, NOW + 2 * DAY)
        trial = (NOW - DAY, NOW + 2 * DAY)
        inviter, _friend = _setup(gateway, inviter_kw={
            "plan": "free", "subscription_status": "trialing",
            "subscription_ever_paid": False,
            "subscription_trial_used": True,
            "subscription_trial_sub_id": "sub_i",
            "subscription_trial_start": _dt(trial[0]),
            "subscription_trial_end": _dt(trial[1]),
            "alpha_free_granted_at": _dt(month[0]),
            "alpha_free_start": _dt(month[0]),
            "alpha_free_until": _dt(month[1])},
            inviter_sub=_sub("sub_i", "cus_i", trial, status="trialing",
                             trial=trial))
        before = spend.trial_limit_usd(_fresh(inviter.id), app.config)
        assert before == LEVEL
        _pay(app)
        i = _fresh(inviter.id)
        assert i.subscription_trial_end == _dt(trial[1] + WEEK)
        # 50 × 37 / 30 = 61.67, not 50 × 10 / 3.
        assert spend.trial_limit_usd(i, app.config) == 61.67


@pytest.mark.parametrize("days", [3, 14, 28, 30, 31])
def test_one_week_never_adds_more_than_seven_days_worth(days):
    """For any period length: one week raises the ceiling by at most
    limit × 7 / days, rounded up one cent."""
    from types import SimpleNamespace
    from backend.utils import subscriptions as subs
    start = datetime(2027, 1, 1)
    base = start + timedelta(days=days)
    week = timedelta(days=7)
    for limit in (12.0, 30.0, 50.0, 100.0):
        most = limit * 7 / days + 0.01 + 1e-9
        paid = SimpleNamespace(subscription_period_start=start,
                               subscription_period_end=base + week,
                               subscription_period_base_end=base)
        trial = SimpleNamespace(subscription_trial_start=start,
                                subscription_trial_end=base + week,
                                subscription_trial_base_end=base,
                                alpha_free_granted_at=None)
        free = SimpleNamespace(free_period_started_at=start,
                               free_period_days=days,
                               free_period_ends_at=base + week)
        alpha = SimpleNamespace(
            subscription_trial_start=base - timedelta(days=1),
            subscription_trial_end=base + week,
            subscription_trial_base_end=base,
            alpha_free_granted_at=start, alpha_free_start=start)
        for scale in (subs.period_week_scale(paid),
                      subs.trial_week_scale(trial),
                      subs.free_period_week_scale(free),
                      subs.trial_week_scale(alpha)):
            assert subs.scaled_limit(limit, scale) - limit <= most
