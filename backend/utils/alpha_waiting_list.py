"""Alpha accounts on the Beta's waiting list (A.225).

Peter, 2026-12-21: "possibly a separate command, should make all other
alpha accounts Beta, but on waiting list. Such that when I decide to
invite them, that will change them into the similar state to what an
invitation letter does to prospective users".

`flask alpha-to-waiting-list` (backend/billing_cli.py) moves the alpha
accounts someone used (subscriptions.alpha_paths' ``month`` list, the
same accounts the alpha testers' month is for) that did not get the
month: from the hand-set "alpha" plan to "free", with the time of the move
on the account (User.alpha_waitlisted_at, kept for good).

Not the waiting list that exists. An account that waits for the admin's
approval (``approved`` False) reaches only who it is, the terms, its
address and deleting itself; one that is not let in
(subscriptions.refuse_not_let_in, state "none") only its data download
and deleting itself. These accounts hold people's own writing, so a moved
account stays approved and counts as "lapsed" (subscriptions.access_state,
reads_own_writing): it signs in, reads, writes, exports and deletes its
own writing, as an account whose subscription ended does. Nothing billed
runs for it: a "free" account without a subscription gets no AI replies,
no Voice mode, no profile updates, no digests, no Glean and no background
model work (User.on_paid_plan, User.paid_features_clause,
approval.background_work_allowed). It is never offered the free period of
a person without a letter (free_period.offer_to_uninvited): it waits for
an invitation.

On the waiting list (on_waiting_list): moved, the Beta's rules apply, not
being deleted, no access of its own (free_period.own_access: a plan set by
hand, an alpha month, a subscription that gives access, an admin) and no
free period offered by an invitation whose offer holds
(free_period.state). Its text, WAITING_LIST_MESSAGE, is the reason a
refused call gives (subscriptions.subscription_required_message) and its
subscription's row on the web and in both apps (subscriptions.
subscription_state ``waiting_list_message``). Nothing offers it a
checkout (routes/billing.start_checkout, the web's Account page) or a
referral invite (referrals.may_invite).

Invited later: the founder's invitation for its X handle
(routes/cohort.create_invitation, cohort.prepare_invited_account) finds
the account, and its acceptance offers the cohort's free period
(free_period.offer, the cohort's free_days, else SUBSCRIPTION_TRIAL_DAYS)
as to anyone: the account is on "free" with no free run used
(free_period.free_run_used), so nothing holds the offer back. Until the
start, the letter and the first reflection (and the data download and
deleting the account), as for every invited person; then everything for
the period's days. After an ended period with payments on, it is lapsed,
not shut out: it used Loore before the Beta, as an alpha tester whose
month ended is (User.subscription_access_state). An offer withdrawn (the
founder's Close, "Not for me") puts it back on the waiting list.

Ids, plans and times only: nothing here reads content.
"""
from datetime import datetime

from backend.extensions import db

# The lead's text (2026-12-21), shown as it is on the web and in both
# apps. It names no price and no place to buy.
WAITING_LIST_MESSAGE = (
    "Loore is now in its Beta, and your account is on the waiting list. "
    "Your writing is saved: you can read it, export it or delete it. AI "
    "replies are paused until you are invited.")


def moved(user):
    """The waiting-list command (or a late alpha account's arrival after
    it: subscriptions.convert_if_alpha) moved *user*."""
    return getattr(user, "alpha_waitlisted_at", None) is not None


def on_waiting_list(user, config=None):
    """*user* waits now (the module's docstring): moved, the Beta's rules
    apply, not being deleted, no access of its own, and no free period an
    invitation offered whose offer holds. No query unless moved."""
    if user is None or not moved(user):
        return False
    from backend.utils.subscriptions import beta_rules_apply
    if not beta_rules_apply(config):
        return False
    if getattr(user, "deleted_at", None) is not None:
        return False
    from backend.utils import free_period
    if free_period.own_access(user):
        return False
    return free_period.state(user) is None


def held_at_letter(user):
    """*user* was offered the free period of an invitation it accepted
    (one used before, so still on "alpha" while the rules were off) and
    has not started it: once moved it is not on the waiting list but held
    at its letter and first reflection until Start (free_period.
    before_start). The waiting-list command lists such accounts apart."""
    from backend.utils import free_period
    return free_period.state(user) == "not_started"


def reads_own_writing(user):
    """A moved account that would otherwise not be let in (subscriptions.
    access_state "none") reads, writes and exports its own writing as a
    lapsed one: on the waiting list, and after a free period an
    invitation gave it ended. Not between an invitation's acceptance and
    the start of its period: then it is held at its letter and first
    reflection, as every invited person (free_period.before_start)."""
    if not moved(user):
        return False
    from backend.utils import free_period
    return not free_period.before_start(user)


def given():
    """The waiting-list command has moved at least one account. One
    query; asked only when a late alpha account arrives
    (subscriptions.convert_if_alpha)."""
    from backend.models import User
    return db.session.query(User.id).filter(
        User.alpha_waitlisted_at.isnot(None)).first() is not None


def put_on(user, now=None):
    """Move *user* from "alpha" to "free" on the waiting list. Does not
    commit."""
    user.plan = "free"
    user.alpha_waitlisted_at = now or datetime.utcnow()


def move(users, now=None):
    """Put *users* on the waiting list (put_on). Commits. Returns how many
    moved."""
    now = now or datetime.utcnow()
    for user in users:
        put_on(user, now)
    db.session.commit()
    return len(users)


def moved_accounts(ids=None):
    """Accounts the command moved (*ids* narrows), by id."""
    from backend.models import User
    q = User.query.filter(User.alpha_waitlisted_at.isnot(None))
    if ids:
        q = q.filter(User.id.in_(list(ids)))
    return q.order_by(User.id).all()


def undo(ids=None, except_ids=()):
    """Put moved accounts (*ids* narrows; *except_ids* are left out) back
    on the hand-set "alpha" plan and forget the move. Left as they are:
    an account whose plan was changed since (an admin's choice), one
    offered a free period since (an invitation accepted), and one with a
    live subscription. Commits. Returns (how many changed, [(account, why
    skipped)])."""
    from backend.models import SUBSCRIPTION_GRANTING_STATUSES
    done, skipped = 0, []
    for user in moved_accounts(ids):
        if user.id in except_ids:
            continue
        if user.plan != "free":
            skipped.append((user, f"its plan is {user.plan} now"))
            continue
        if user.free_period_source:
            skipped.append((user, "it was offered a free period since "
                                  "(an invitation)"))
            continue
        if user.subscription_status in SUBSCRIPTION_GRANTING_STATUSES:
            skipped.append((user, "it has a live subscription"))
            continue
        user.plan = "alpha"
        user.alpha_waitlisted_at = None
        done += 1
    db.session.commit()
    return done, skipped
