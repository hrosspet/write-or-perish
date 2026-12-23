"""Alpha accounts into the Beta (A.225; Peter, 2026-12-21: "pls make it
run without payments on and take a list of accounts for which it will
apply. also, possibly a separate command, should make all other alpha
accounts Beta, but on waiting list. Such that when I decide to invite
them, that will change them into the similar state to what an invitation
letter does to prospective users").

* `flask alpha-free-month` runs whenever the Beta's rules apply, and
  --ids names the accounts. A month that ends while no payment can be
  taken stays open, the rule of an invited person's free period; the day
  payments go on it runs SWITCH_GRACE_DAYS more.
* `flask alpha-to-waiting-list` moves the other alpha accounts someone
  used to "free" on the Beta's waiting list: they read, write, export and
  delete their own writing, and nothing billed runs for them.
* An invitation accepted later gives such an account the invitation's
  free period, as to a person invited from outside.

Built on the real app (test_free_period_gate.real_app) and, for the
invitations, on test_cohort's app with its stubs. In-memory SQLite; no
model call, no payment provider. The writing in these tests is made up.
"""
from datetime import datetime, timedelta

import pytest

from backend.extensions import db as _db
from backend.models import CohortInvitation, Node, User
from backend.tests.test_cohort import (  # noqa: F401 - fixtures
    _claim, _cohort, _invite, _stubs, app, fr_calls,
)
from backend.tests.test_cohort import _user as _named
from backend.tests.test_free_period_gate import (  # noqa: F401 - fixture
    _client, real_app,
)
from backend.tests.test_signup_free_period import TERMS
from backend.utils import alpha_waiting_list as wl
from backend.utils import free_period
from backend.utils import subscriptions as subs

RULES_NO_PAYMENTS = {"PAYMENTS_ENABLED": False, "FREE_PERIODS_ENABLED": True,
                     "COHORT_V1": True}
PAYMENTS_ON = {"PAYMENTS_ENABLED": True, "FREE_PERIODS_ENABLED": False,
               "COHORT_V1": True}
BOTH_OFF = {"PAYMENTS_ENABLED": False, "FREE_PERIODS_ENABLED": False}
WAITING = ("Loore is now in its Beta, and your account is on the waiting "
           "list. Your writing is saved: you can read it, export it or "
           "delete it. AI replies are paused until you are invited.")
OWN_WORDS = "A made-up entry about a garden and a ladder."


@pytest.fixture
def middle(real_app):  # noqa: F811
    """The Beta's start: the rules on, no payment possible."""
    real_app.config.update(RULES_NO_PAYMENTS)
    return real_app


@pytest.fixture
def no_stripe(monkeypatch):
    calls = []

    def refuse(*a, **k):
        calls.append(a)
        raise AssertionError("the payment provider was called")
    from backend.utils import stripe_billing
    monkeypatch.setattr(stripe_billing, "get_gateway", refuse)
    return calls


def _fresh(user):
    _db.session.expire_all()
    return _db.session.get(User, user.id)


def _used_alpha(name, x_id=None, **kw):
    """An approved account on "alpha" its owner used in the alpha."""
    now = datetime.utcnow()
    fields = dict(username=name, approved=True, plan="alpha",
                  approved_at=now - timedelta(days=200),
                  accepted_terms_version=TERMS, accepted_terms_at=now,
                  last_seen_at=now - timedelta(days=60),
                  created_at=now - timedelta(days=200))
    if x_id:
        fields.update(twitter_id=x_id, twitter_handle=name)
    fields.update(kw)
    user = User(**fields)
    _db.session.add(user)
    _db.session.commit()
    return user


def _prepared_alpha(name, x_id):
    """Made ahead of its owner while payments were off: nobody signed in."""
    user = User(username=name, approved=True, plan="alpha", twitter_id=x_id)
    _db.session.add(user)
    _db.session.commit()
    return user


def _own_entry(user, text=OWN_WORDS):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def _month(flask_app, *args):
    from backend.billing_cli import alpha_free_month_command
    return flask_app.test_cli_runner().invoke(alpha_free_month_command,
                                              list(args))


def _waitlist(flask_app, *args):
    from backend.billing_cli import alpha_to_waiting_list_command
    return flask_app.test_cli_runner().invoke(alpha_to_waiting_list_command,
                                              list(args))


def _day(n):
    return (datetime.utcnow() + timedelta(days=n)).strftime("%Y-%m-%d")


def _me(flask_app, user):
    r = _client(flask_app, user).get("/api/dashboard/?profile=0")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["user"]


def _ids(*users):
    return ",".join(str(u.id) for u in users)


# ── A. flask alpha-free-month ───────────────────────────────────────────

def test_the_month_runs_without_payments_for_the_ids_named(
        middle, no_stripe):
    ana = _used_alpha("ana")
    bo = _used_alpha("bo")
    cy = _used_alpha("cy")
    admin = _used_alpha("root", is_admin=True)
    pro = _used_alpha("pat", plan="pro")
    prepared = _prepared_alpha("prep", "7001")
    named = (ana, bo, admin, pro, prepared)
    args = ("--start", _day(-1), "--ids", _ids(*named) + ",99999")
    dry = _month(middle, *args)
    assert dry.exit_code == 0, dry.output
    assert "Payments are off: nothing offers a way to pay" in dry.output
    assert "2 account(s) on the alpha plan get it:" in dry.output
    assert f"  {ana.id} ana" in dry.output and f"  {bo.id} bo" in dry.output
    assert "4 id(s) given are not on this list" in dry.output
    assert f"  {admin.id}: an admin account" in dry.output
    assert f"  {pro.id}: its plan is pro, not alpha" in dry.output
    assert f"  {prepared.id}: prepared ahead of its owner" in dry.output
    assert "  99999: no account has this id" in dry.output
    assert "Nothing changed" in dry.output
    assert all(_fresh(u).plan == "alpha" for u in (ana, bo, cy))
    out = _month(middle, *args, "--apply")
    assert out.exit_code == 0, out.output
    for u in (ana, bo):
        u = _fresh(u)
        assert u.plan == "free" and u.alpha_free_granted_at is not None
        assert u.alpha_free_unpaid is True
        assert subs.access_state(u) == "active"
        assert subs.ai_replies_allowed(u) and u.has_voice_mode
    # Not named, an admin, prepared: as they were.
    assert _fresh(cy).plan == "alpha" and _fresh(cy).alpha_free_granted_at \
        is None
    assert _fresh(admin).plan == "alpha"
    assert _fresh(admin).alpha_free_granted_at is None
    assert _fresh(prepared).plan == "alpha"
    assert _fresh(pro).plan == "pro"
    # What the tester sees: the month, and no way to pay.
    me = _me(middle, _fresh(ana))
    assert me["payments_open"] is False
    sub = me["subscription"]
    assert sub["alpha_tester"] and sub["free_month_active"]
    assert sub["free_month_kept_open"] is False
    assert sub["waiting_list"] is False
    c = _client(middle, _fresh(ana))
    assert c.get("/api/billing").status_code == 404
    assert c.post("/api/billing/checkout",
                  json={"level": "discounted"}).status_code == 404
    assert no_stripe == []


def test_the_options_are_checked(middle):
    ana = _used_alpha("ana")
    for args in (("--ids", "ana"), ("--ids", ","), ("--ids", "1;2"),
                 ("--ids", str(ana.id), "--user", "ana"),
                 ("--change-date", "--ids", str(ana.id))):
        out = _month(middle, "--start", _day(1), *args)
        assert out.exit_code != 0, args
    assert _fresh(ana).plan == "alpha"
    out = _waitlist(middle, "--except-ids", "x")
    assert out.exit_code != 0
    out = _waitlist(middle, "--undo")
    assert out.exit_code != 0 and "--apply" in out.output


def test_both_commands_refuse_without_a_beta_rule(real_app):  # noqa: F811
    real_app.config.update(BOTH_OFF)
    ana = _used_alpha("ana")
    out = _month(real_app, "--start", _day(1), "--ids", str(ana.id),
                 "--apply")
    assert out.exit_code != 0 and "The Beta's rules are off" in out.output
    out = _waitlist(real_app, "--apply")
    assert out.exit_code != 0 and "The Beta's rules are off" in out.output
    ana = _fresh(ana)
    assert ana.plan == "alpha"
    assert ana.alpha_free_granted_at is None and ana.alpha_waitlisted_at \
        is None


def test_with_payments_on_the_month_carries_no_mark(real_app):  # noqa: F811
    real_app.config.update(PAYMENTS_ON)
    ana = _used_alpha("ana")
    out = _month(real_app, "--start", _day(-1), "--ids", str(ana.id),
                 "--apply")
    assert out.exit_code == 0, out.output
    assert "Payments are on." in out.output
    ana = _fresh(ana)
    assert ana.alpha_free_granted_at is not None
    assert ana.alpha_free_unpaid is None


def test_an_ended_month_stays_open_until_payments_then_runs_three_days(
        middle, no_stripe):
    """The rule of an invited person's free period (free_period.kept_open,
    settle_when_payments_open): a tester is never paused with no way to
    subscribe."""
    ana = _used_alpha("ana")
    out = _month(middle, "--start", _day(-40), "--ids", str(ana.id),
                 "--apply")
    assert out.exit_code == 0, out.output
    assert "while payments are off these accounts stay open" in out.output
    ana = _fresh(ana)
    assert ana.alpha_free_until < datetime.utcnow()
    assert ana.alpha_free_month_kept_open and ana.alpha_free_month_active
    assert subs.access_state(ana) == "active"
    assert subs.ai_replies_allowed(ana) and ana.on_paid_plan
    assert ana.id in {u.id for u in User.query.filter(
        User.paid_features_clause()).all()}
    sub = _me(middle, ana)["subscription"]
    assert sub["free_month_kept_open"] is True
    assert sub["free_month_active"] is True
    assert sub["state"] == "active"
    # Payments go on: the first signed-in request settles it.
    middle.config.update(PAYMENTS_ON)
    middle.extensions.pop("loore_free_period_switch", None)
    _me(middle, ana)
    ana = _fresh(ana)
    assert ana.alpha_free_unpaid is None
    left = ana.alpha_free_until - datetime.utcnow()
    assert timedelta(days=2, hours=23) < left <= timedelta(
        days=free_period.SWITCH_GRACE_DAYS)
    assert not ana.alpha_free_month_kept_open
    assert subs.access_state(ana) == "active"
    # After those days: lapsed, as any tester whose month ended.
    ana.alpha_free_until = datetime.utcnow() - timedelta(minutes=1)
    _db.session.commit()
    ana = _fresh(ana)
    assert subs.access_state(ana) == "lapsed"
    assert not subs.ai_replies_allowed(ana)
    assert no_stripe == []


def test_a_month_that_runs_longer_keeps_its_end_at_the_switch(middle):
    ana = _used_alpha("ana")
    _month(middle, "--start", _day(-5), "--ids", str(ana.id), "--apply")
    until = _fresh(ana).alpha_free_until
    middle.config.update(PAYMENTS_ON)
    middle.extensions.pop("loore_free_period_switch", None)
    assert free_period.settle_when_payments_open() == 0
    ana = _fresh(ana)
    assert ana.alpha_free_until == until
    assert ana.alpha_free_unpaid is None


# ── B. flask alpha-to-waiting-list ──────────────────────────────────────

def test_the_waiting_list_command(middle):
    ana = _used_alpha("ana")                 # gets the month first
    bo = _used_alpha("bo")
    cy = _used_alpha("cy")
    dee = _used_alpha("dee")                 # left out by --except-ids
    admin = _used_alpha("root", is_admin=True)
    prepared = _prepared_alpha("prep", "7002")
    waiting_for_approval = _used_alpha("wait", approved=False)
    _month(middle, "--start", _day(1), "--ids", str(ana.id), "--apply")
    dry = _waitlist(middle, "--except-ids", str(dee.id))
    assert dry.exit_code == 0, dry.output
    assert "2 account(s) on the alpha plan go on the Beta's waiting list" \
        in dry.output
    assert f"  {bo.id} bo" in dry.output and f"  {cy.id} cy" in dry.output
    assert f"Left as they are (--except-ids): {dee.id}" in dry.output
    assert f"  {prepared.id} prep" in dry.output
    assert "Nothing changed" in dry.output
    assert _fresh(bo).plan == "alpha" and _fresh(bo).alpha_waitlisted_at \
        is None
    out = _waitlist(middle, "--except-ids", str(dee.id), "--apply")
    assert out.exit_code == 0, out.output
    for u in (bo, cy):
        u = _fresh(u)
        assert u.plan == "free" and u.alpha_waitlisted_at is not None
        assert wl.on_waiting_list(u)
        assert u.alpha_free_granted_at is None
    # Its own rule: to "free", not the waiting list.
    prepared = _fresh(prepared)
    assert prepared.plan == "free" and prepared.alpha_waitlisted_at is None
    # Never touched: the excepted, the admin, the tester, one waiting for
    # approval.
    assert _fresh(dee).plan == "alpha"
    assert _fresh(admin).plan == "alpha" and \
        _fresh(admin).alpha_waitlisted_at is None
    assert _fresh(ana).alpha_waitlisted_at is None
    assert _fresh(ana).alpha_free_granted_at is not None
    assert _fresh(waiting_for_approval).plan == "alpha"
    again = _waitlist(middle, "--apply", "--except-ids", str(dee.id))
    assert again.exit_code == 0, again.output
    assert "0 account(s) on the alpha plan go on" in again.output


def test_ids_narrow_it_and_name_the_rest(middle):
    bo = _used_alpha("bo")
    cy = _used_alpha("cy")
    admin = _used_alpha("root", is_admin=True)
    prepared = _prepared_alpha("prep", "7003")
    out = _waitlist(middle, "--ids", _ids(bo, admin, prepared), "--apply")
    assert out.exit_code == 0, out.output
    assert f"  {admin.id}: an admin account" in out.output
    assert f"  {prepared.id}: prepared ahead of its owner" in out.output
    assert _fresh(bo).alpha_waitlisted_at is not None
    assert _fresh(cy).plan == "alpha"
    # With --ids, the others are left alone, the prepared one too.
    assert _fresh(prepared).plan == "alpha"
    assert _fresh(admin).plan == "alpha"
    # The month command names it now.
    out = _month(middle, "--start", _day(1), "--ids", str(bo.id))
    assert f"  {bo.id}: it is on the Beta's waiting list already" in \
        out.output


@pytest.mark.parametrize("state", ["rules_no_payments", "payments_on"])
def test_a_waiting_account_reads_exports_and_deletes_its_writing(
        real_app, state, no_stripe):  # noqa: F811
    from backend.utils.approval import background_work_allowed
    real_app.config.update(RULES_NO_PAYMENTS if state == "rules_no_payments"
                           else PAYMENTS_ON)
    bo = _used_alpha("bo", x_id="7101")
    entry = _own_entry(bo)
    out = _waitlist(real_app, "--apply")
    assert out.exit_code == 0, out.output
    bo = _fresh(bo)
    assert wl.on_waiting_list(bo)
    # Signs in and is told where it stands; no free period of its own.
    me = _me(real_app, bo)
    assert me["approved"] is True
    sub = me["subscription"]
    assert sub["state"] == "lapsed"
    assert sub["waiting_list"] is True
    assert sub["waiting_list_message"] == WAITING
    assert me.get("free_period") is None
    bo = _fresh(bo)
    assert bo.free_period_source is None
    # Reads its own writing.
    c = _client(real_app, bo)
    r = c.get(f"/api/nodes/{entry.id}")
    assert r.status_code == 200, r.get_json()
    assert OWN_WORDS in (r.get_json().get("content") or "")
    # Exports it.
    r = _client(real_app, bo).get("/api/export/threads")
    assert r.status_code == 200
    assert r.headers["Content-Disposition"].startswith("attachment")
    # No billed work, and the text says why.
    bo = _fresh(bo)
    assert not subs.ai_replies_allowed(bo)
    assert not bo.on_paid_plan and not bo.has_voice_mode
    assert not background_work_allowed(bo)
    assert bo.id not in {u.id for u in User.query.filter(
        User.paid_features_clause()).all()}
    assert bo.id not in {u.id for u in User.profile_eligible_query().all()}
    assert subs.subscription_required_message(bo) == WAITING
    assert subs.subscription_required_message(bo, "search") == WAITING
    with pytest.raises(subs.SubscriptionRequired) as e:
        subs.check_ai_replies(bo)
    assert e.value.message == WAITING
    # Deletes it (an X account: scheduled at once, with days to undo).
    r = _client(real_app, bo).post("/api/account/delete",
                                   json={"confirm": "bo"})
    assert r.status_code in (200, 202), r.get_json()
    assert _fresh(bo).deleted_at is not None
    assert no_stripe == []


def test_a_waiting_account_gets_no_checkout_and_no_invites(
        real_app, no_stripe):  # noqa: F811
    from backend.utils import referrals
    real_app.config.update(PAYMENTS_ON)
    bo = _used_alpha("bo")
    _waitlist(real_app, "--apply")
    bo = _fresh(bo)
    r = _client(real_app, bo).post("/api/billing/checkout",
                                   json={"level": "standard"})
    assert r.status_code == 409
    assert r.get_json() == {"error": "waiting_list", "message": WAITING}
    assert referrals.may_invite(bo) is False
    assert no_stripe == []


def test_undo_puts_them_back_on_alpha(middle):
    bo = _used_alpha("bo")
    cy = _used_alpha("cy")
    _waitlist(middle, "--apply")
    cy = _fresh(cy)
    cy.free_period_source = "cohort"      # an invitation accepted since
    cy.free_period_days = 14
    _db.session.commit()
    out = _waitlist(middle, "--undo", "--apply")
    assert out.exit_code == 0, out.output
    assert "1 account(s) back on the alpha plan." in out.output
    assert f"left as it is: {cy.id} cy (it was offered a free period" in \
        out.output
    bo = _fresh(bo)
    assert bo.plan == "alpha" and bo.alpha_waitlisted_at is None
    assert subs.access_state(bo) == "full"
    assert _fresh(cy).alpha_waitlisted_at is not None


def test_undo_leaves_the_excepted_ids(middle):
    bo = _used_alpha("bo")
    cy = _used_alpha("cy")
    _waitlist(middle, "--apply")
    out = _waitlist(middle, "--undo", "--apply", "--except-ids", str(cy.id))
    assert out.exit_code == 0, out.output
    assert "1 account(s) back on the alpha plan." in out.output
    assert _fresh(bo).plan == "alpha"
    cy = _fresh(cy)
    assert cy.plan == "free" and cy.alpha_waitlisted_at is not None


def test_a_late_alpha_account_joins_the_waiting_list(middle):
    """An alpha account that comes in later (unblocked, restored from a
    deletion) after the other alpha accounts went on the waiting list
    joins them, not the month the owner gave to the accounts he named."""
    from backend.utils.approval import block, unblock
    ana = _used_alpha("ana")
    bo = _used_alpha("bo")
    late = _used_alpha("late")
    block(_fresh(late))
    _db.session.commit()
    _month(middle, "--start", _day(1), "--ids", str(ana.id), "--apply")
    _waitlist(middle, "--apply")
    assert _fresh(bo).alpha_waitlisted_at is not None
    late = _fresh(late)
    late.approved_before_block = None     # deactivated before payments
    _db.session.commit()
    assert unblock(late)
    _db.session.commit()
    late = _fresh(late)
    assert late.plan == "free" and late.alpha_waitlisted_at is not None
    assert late.alpha_free_granted_at is None


def test_the_admins_activate_keeps_its_rule(real_app):  # noqa: F811
    """An account the admin's Activate lets in from the waiting for
    approval is no late alpha tester for the waiting list: with no letters
    (COHORT_V1 off) it gets the month, as before."""
    real_app.config.update({"PAYMENTS_ENABLED": True, "COHORT_V1": False,
                            "FREE_PERIODS_ENABLED": False})
    ana = _used_alpha("ana")
    _used_alpha("bo")
    _month(real_app, "--start", _day(1), "--ids", str(ana.id), "--apply")
    _waitlist(real_app, "--apply")
    late = User(username="late", plan="alpha", approved=False)
    _db.session.add(late)
    _db.session.commit()
    admin = _used_alpha("root", is_admin=True)
    r = _client(real_app, admin).post(f"/api/admin/users/{late.id}/toggle")
    assert r.status_code == 200, r.get_json()
    late = _fresh(late)
    assert late.approved and late.plan == "free"
    assert late.alpha_free_granted_at is not None
    assert late.alpha_waitlisted_at is None


def test_before_the_waiting_list_a_late_account_gets_the_month(middle):
    """Control: without the waiting-list command the month goes to a late
    alpha account as before."""
    from backend.utils.subscriptions import convert_if_alpha
    ana = _used_alpha("ana")
    _month(middle, "--start", _day(1), "--ids", str(ana.id), "--apply")
    late = _used_alpha("late")
    assert convert_if_alpha(late) is True
    assert late.alpha_free_granted_at is not None
    assert late.alpha_free_unpaid is True


# ── C. The invitation later ─────────────────────────────────────────────

def _rules_on(flask_app, payments=False):
    flask_app.config["FREE_PERIODS_ENABLED"] = True
    flask_app.config["PAYMENTS_ENABLED"] = payments


def _signed_in(name):
    """test_cohort's X account *name*, on "alpha", used by its owner."""
    user = _named(name)
    user.plan = "alpha"
    user.accepted_terms_at = datetime.utcnow()
    user.accepted_terms_version = TERMS
    user.last_seen_at = datetime.utcnow() - timedelta(days=30)
    _db.session.commit()
    return user


def _get(flask_app, name, path):
    from backend.tests.test_cohort import _client as _as
    return _as(flask_app, name).get(path)


@pytest.mark.parametrize("free_days", [21, None])
def test_an_invitation_gives_a_waiting_account_its_free_period(
        app, free_days):  # noqa: F811
    from backend.models import Cohort
    _rules_on(app)
    ben = _signed_in("ben")
    out = _waitlist(app, "--ids", str(ben.id), "--apply")
    assert out.exit_code == 0, out.output
    ben = _fresh(ben)
    assert wl.on_waiting_list(ben)
    assert _get(app, "ben", "/api/updates").status_code == 200   # lapsed
    cohort_id = _cohort(app)
    cohort = _db.session.get(Cohort, cohort_id)
    cohort.free_days = free_days
    _db.session.commit()
    code = _invite(app, cohort_id, handle="ben")
    inv = CohortInvitation.query.filter_by(code=code).one()
    assert inv.account_prepared is False      # someone used it
    assert inv.x_id == ben.twitter_id
    r = _claim(app, "ben", code)
    assert r.status_code == 200, r.get_json()
    ben = _fresh(ben)
    days = free_days or free_period.default_days()
    assert (ben.free_period_source, ben.free_period_days) == ("cohort", days)
    # Off the waiting list; held at its letter until it starts, as every
    # invited person.
    assert not wl.on_waiting_list(ben)
    assert free_period.before_start(ben)
    assert subs.access_state(ben) == "none"
    r = _get(app, "ben", "/api/updates")
    assert r.status_code == 402
    assert r.get_json()["error"] == "free_period_not_started"
    from backend.tests.test_cohort import _client as _as
    r = _as(app, "ben").post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    ben = _fresh(ben)
    assert ben.free_period_ends_at - ben.free_period_started_at == \
        timedelta(days=days)
    assert subs.ai_replies_allowed(ben) and ben.has_voice_mode
    assert _get(app, "ben", "/api/updates").status_code == 200
    # Its period ends with payments on: lapsed (reads its writing), not
    # shut out, as an alpha tester whose month ended.
    app.config["PAYMENTS_ENABLED"] = True
    ben.free_period_ends_at = datetime.utcnow() - timedelta(minutes=1)
    ben.free_period_started_unpaid = None
    _db.session.commit()
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    ben = _fresh(ben)
    assert subs.access_state(ben) == "lapsed"
    assert not subs.ai_replies_allowed(ben)
    assert not wl.on_waiting_list(ben)


def test_a_closed_invitation_puts_it_back_on_the_waiting_list(
        app):  # noqa: F811
    _rules_on(app)
    ben = _signed_in("ben")
    _waitlist(app, "--ids", str(ben.id), "--apply")
    code = _invite(app, _cohort(app), handle="ben")
    assert _claim(app, "ben", code).status_code == 200
    inv = CohortInvitation.query.filter_by(code=code).one()
    inv.closed_at = datetime.utcnow()
    _db.session.commit()
    from backend.utils.cohort import forget_cohort_cache
    forget_cohort_cache()
    ben = _fresh(ben)
    assert wl.on_waiting_list(ben)
    assert subs.access_state(ben) == "lapsed"
    assert _get(app, "ben", "/api/updates").status_code == 200


def test_a_tester_with_the_month_gets_no_second_period(app):  # noqa: F811
    _rules_on(app)
    chidi = _signed_in("chidi")
    out = _month(app, "--start", _day(-1), "--ids", str(chidi.id),
                 "--apply")
    assert out.exit_code == 0, out.output
    code = _invite(app, _cohort(app), handle="chidi")
    assert _claim(app, "chidi", code).status_code == 200
    chidi = _fresh(chidi)
    # The month is its own access: no dialog, nothing held.
    assert not free_period.applies(chidi)
    assert _get(app, "chidi", "/api/updates").status_code == 200
    # After the month, with payments on: never the invitation's period too.
    app.config["PAYMENTS_ENABLED"] = True
    chidi.alpha_free_until = datetime.utcnow() - timedelta(days=1)
    chidi.alpha_free_unpaid = None
    _db.session.commit()
    chidi = _fresh(chidi)
    assert free_period.free_run_used(chidi)
    assert not free_period.applies(chidi)
    from backend.tests.test_cohort import _client as _as
    r = _as(app, "chidi").post("/api/free-period/start", json={})
    assert r.get_json().get("code") == "free_period_used"
    assert _fresh(chidi).free_period_started_at is None


# ── The changelog of an account that came in by an invitation ──────────
# Peter, 2026-12-21: an account let in by an invitation is not shown the
# announcements dated on or before the day it came in: the UTC date of
# its acceptance, CohortInvitation.claimed_at (utils/changelog.
# counts_from). An alpha tester given the month, and an account never
# invited, keep the day the account was made (dated before it: hidden).
# An account on the waiting list is shown none.

def _changelog(tmp_path, *days_ago):
    """A changelog with one section per entry of *days_ago* (0: today,
    -1: tomorrow), each with the id "d<n>"."""
    from datetime import date
    lines = ["# What's new", ""]
    for n in days_ago:
        day = (date.today() - timedelta(days=n)).isoformat()
        lines += [f"<!-- id: d{n} -->", f"## {day} — Made-up news {n}", "",
                  f"Made-up body {n}.", ""]
    path = tmp_path / "user_changelog.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)


def _unread(user, path):
    from backend.utils.changelog import unread_sections_for
    return [s["id"] for s in unread_sections_for(_fresh(user), [], path)]


def test_a_waiting_account_invited_later_counts_from_its_acceptance(
        app, tmp_path, monkeypatch):  # noqa: F811
    from backend.utils import changelog
    _rules_on(app)
    path = _changelog(tmp_path, 30, 1, 0, -1)
    ben = _signed_in("ben")
    ben.created_at = datetime.utcnow() - timedelta(days=300)
    _db.session.commit()
    # Before the move: the alpha account sees all of them (made long ago).
    assert _unread(ben, path) == ["d30", "d1", "d0", "d-1"]
    _waitlist(app, "--ids", str(ben.id), "--apply")
    # On the waiting list: none, the Beta's announcement included.
    assert _unread(ben, path) == []
    monkeypatch.setattr(changelog, "CHANGELOG_PATH", path)
    r = _get(app, "ben", "/api/updates")
    assert r.status_code == 200 and r.get_json()["changelog"] == []
    # Invited and accepted today: only what is dated after today.
    code = _invite(app, _cohort(app), handle="ben")
    assert _claim(app, "ben", code).status_code == 200
    assert _unread(ben, path) == ["d-1"]
    from backend.tests.test_cohort import _client as _as
    _as(app, "ben").post("/api/free-period/start", json={})
    r = _get(app, "ben", "/api/updates")
    assert r.status_code == 200, r.get_json()
    assert [s["id"] for s in r.get_json()["changelog"]] == ["d-1"]


def test_the_announcement_of_the_day_it_came_in_is_hidden(
        app, tmp_path):  # noqa: F811
    """The Beta's announcement is dated the opening day: an account
    invited that same day does not see it, whatever the hour of either."""
    _rules_on(app)
    path = _changelog(tmp_path, 0)
    ben = _signed_in("ben")
    ben.created_at = datetime.utcnow() - timedelta(days=300)
    _db.session.commit()
    _waitlist(app, "--ids", str(ben.id), "--apply")
    code = _invite(app, _cohort(app), handle="ben")
    assert _claim(app, "ben", code).status_code == 200
    inv = CohortInvitation.query.filter_by(code=code).one()
    for hour, minute in ((0, 0), (23, 59)):
        inv.claimed_at = datetime.utcnow().replace(hour=hour, minute=minute)
        _db.session.commit()
        assert _unread(ben, path) == [], (hour, minute)
    # Moved two days ago and accepted the day before: the day's
    # announcement shows.
    inv.claimed_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    moved = _fresh(ben)
    moved.alpha_waitlisted_at = datetime.utcnow() - timedelta(days=2)
    _db.session.commit()
    assert _unread(ben, path) == ["d0"]


def test_a_prepared_account_counts_from_its_acceptance(
        app, tmp_path):  # noqa: F811
    """A prospective person's account prepared ahead (made the day it was
    prepared) that accepts its invitation later: nothing dated between
    the preparation and the acceptance, nor on that day."""
    _rules_on(app)
    path = _changelog(tmp_path, 20, 5, 3, 0)
    code = _invite(app, _cohort(app), handle="mara")
    inv = CohortInvitation.query.filter_by(code=code).one()
    assert inv.account_prepared is True
    mara = _named("mara")
    mara.created_at = datetime.utcnow() - timedelta(days=10)
    _db.session.commit()
    # Not accepted yet: it has never used Loore, so none.
    assert _unread(mara, path) == []
    assert _claim(app, "mara", code).status_code == 200
    assert _unread(mara, path) == []
    # Accepted five days ago: only what came after that day.
    inv = CohortInvitation.query.filter_by(code=code).one()
    inv.claimed_at = datetime.utcnow() - timedelta(days=5)
    _db.session.commit()
    assert _unread(mara, path) == ["d3", "d0"]


def test_an_alpha_tester_keeps_todays_rule(app, tmp_path):  # noqa: F811
    """Given the month, also after accepting an invitation: the Beta's
    announcement (dated after the account was made, today included) is
    theirs. An account never invited keeps today's rule too: hidden only
    what is dated before the day it was made."""
    _rules_on(app)
    path = _changelog(tmp_path, 30, 1, 0)
    chidi = _signed_in("chidi")
    chidi.created_at = datetime.utcnow() - timedelta(days=10)
    _db.session.commit()
    _month(app, "--start", _day(-1), "--ids", str(chidi.id), "--apply")
    code = _invite(app, _cohort(app), handle="chidi")
    assert _claim(app, "chidi", code).status_code == 200
    assert _unread(chidi, path) == ["d1", "d0"]
    # Never invited: from the day it was made, that day included.
    eve = _named("eve")
    eve.created_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    assert _unread(eve, path) == ["d1", "d0"]


def test_a_new_person_without_an_invitation_sees_no_earlier_announcement(
        app, tmp_path, monkeypatch):  # noqa: F811
    """Peter, 2026-12-22, after signing up on the Beta's opening day: "New
    users shouldn't be shown this". Not before the terms (A.226), not
    before the start, and after it only what is dated after that day,
    however long ago the account was made and waited for the approval."""
    from backend.tests.test_cohort import _client as _as
    from backend.utils import changelog
    _rules_on(app)
    path = _changelog(tmp_path, 30, 1, 0, -1)
    monkeypatch.setattr(changelog, "CHANGELOG_PATH", path)
    for days_ago in (0, 60):
        eve = _named("eve")
        eve.plan = "free"
        eve.approved = True
        eve.created_at = datetime.utcnow() - timedelta(days=days_ago)
        eve.accepted_terms_at = eve.accepted_terms_version = None
        eve.free_period_source = eve.free_period_days = None
        eve.free_period_started_at = eve.free_period_ends_at = None
        _db.session.commit()
        r = _get(app, "eve", "/api/updates")
        assert (r.get_json() or {}).get("changelog", []) == []
        assert _unread(eve, path) == []
        eve = _fresh(eve)
        eve.accepted_terms_at = datetime.utcnow()
        eve.accepted_terms_version = TERMS
        _db.session.commit()
        _get(app, "eve", "/api/dashboard")
        assert _fresh(eve).free_period_source == "signup"
        assert _unread(eve, path) == []
        r = _as(app, "eve").post("/api/free-period/start", json={})
        assert r.status_code == 200, r.get_json()
        r = _get(app, "eve", "/api/updates")
        assert [s["id"] for s in r.get_json()["changelog"]] == ["d-1"]
    # Started two days ago: what came since.
    eve = _fresh(eve)
    eve.free_period_started_at = datetime.utcnow() - timedelta(days=2)
    _db.session.commit()
    assert _unread(eve, path) == ["d1", "d0", "d-1"]


# ── Review of PR 961 ────────────────────────────────────────────────────

def test_a_sign_up_waiting_for_approval_invited_later_is_no_alpha_account(
        app):  # noqa: F811
    """After the waiting-list command ran, an invitation for the X handle
    of a sign-up that was only waiting for approval (made on "alpha"
    before the rules, never used) approves it as Activate does: on
    "free", not on the waiting list, no month; held at its letter."""
    _rules_on(app)
    ben = _signed_in("ben")
    out = _waitlist(app, "--ids", str(ben.id), "--apply")
    assert out.exit_code == 0, out.output
    # She signed up with X and accepted the terms, then waited.
    dana = User(username="dana", twitter_id="903", twitter_handle="dana",
                plan="alpha", approved=False,
                accepted_terms_at=datetime.utcnow() - timedelta(days=40),
                accepted_terms_version=TERMS,
                last_seen_at=datetime.utcnow() - timedelta(days=40))
    _db.session.add(dana)
    _db.session.commit()
    code = _invite(app, _cohort(app), handle="dana")
    dana = _fresh(dana)
    assert dana.approved and dana.plan == "free"
    assert dana.alpha_waitlisted_at is None
    assert dana.alpha_free_granted_at is None
    assert not wl.on_waiting_list(dana)
    assert _claim(app, "dana", code).status_code == 200
    dana = _fresh(dana)
    assert free_period.before_start(dana)
    assert subs.access_state(dana) == "none"


def test_an_account_held_at_its_letter_is_listed_apart(middle):
    """A used alpha account that accepted an invitation while the rules
    were off is moved as before, but listed apart: it gets its
    invitation's period and is held at its letter, not on the waiting
    list."""
    from backend.tests.test_free_period_without_payments import (
        _alpha_with_letter)
    bo = _used_alpha("bo")
    bea = _alpha_with_letter("b")
    dry = _waitlist(middle)
    assert dry.exit_code == 0, dry.output
    assert (f"1 account(s) on the alpha plan go on the Beta's waiting "
            f"list (plan free; reading, writing, export and deletion "
            f"stay; no AI until invited):\n  {bo.id} bo\n") in dry.output
    assert ("1 account(s) on the alpha plan that accepted an invitation "
            "earlier") in dry.output
    assert f"  {bea.id} bea" in dry.output
    out = _waitlist(middle, "--apply")
    assert out.exit_code == 0, out.output
    assert "Done: 1 account(s) on the Beta's waiting list, 1 held at their " \
        "letter" in out.output
    bea = _fresh(bea)
    # What happens to it is unchanged: moved, held at its letter.
    assert bea.plan == "free" and bea.alpha_waitlisted_at is not None
    assert not wl.on_waiting_list(bea) and free_period.before_start(bea)
    assert wl.on_waiting_list(_fresh(bo))


def test_a_waiting_account_let_in_by_hand_sees_no_backlog(
        middle, tmp_path):
    """Let in by setting its plan by hand, not by an invitation: nothing
    dated on or before the day it was moved."""
    path = _changelog(tmp_path, 30, 0, -1)
    bo = _used_alpha("bo", created_at=datetime.utcnow() - timedelta(days=300))
    _waitlist(middle, "--apply")
    assert _unread(bo, path) == []
    bo = _fresh(bo)
    bo.plan = "alpha"
    _db.session.commit()
    bo = _fresh(bo)
    assert not wl.on_waiting_list(bo)
    assert subs.access_state(bo) == "full"
    assert _unread(bo, path) == ["d-1"]
    # Moved yesterday: today's announcement shows.
    bo.alpha_waitlisted_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    assert _unread(bo, path) == ["d0", "d-1"]
