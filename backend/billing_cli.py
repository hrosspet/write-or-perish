"""CLI for the Stripe catalog (#438; backend/utils/stripe_billing.py).

    flask stripe-sync-catalog     create or update, in the Stripe account the
                                  configured secret key belongs to, the
                                  product, the three monthly prices (by
                                  lookup key) and the customer-portal
                                  configuration. Safe to run again: what
                                  matches is left alone.
    flask alpha-free-month --start YYYY-MM-DD
                                  the alpha testers' free month from that
                                  day (00:00 UTC): shows the accounts and
                                  dates; --apply gives it, --change-date
                                  moves it, --undo takes it back.
    flask stripe-forget-customer --user ID
                                  one account's stored Stripe customer id,
                                  which Stripe no longer has (#718): shows
                                  the account, the id and what Stripe says
                                  of it; --apply clears it, so the next
                                  checkout makes a new customer.
    flask referral-week --referral ID --side inviter|friend
                                  a referral's free week (REFERRAL_REWARD
                                  "week") that Stripe refused: shows its
                                  state; --apply gives it again, under the
                                  same rules.

The amounts, currency, tax behaviour and tax code come from the settings
(SUBSCRIPTION_PRICE_CENTS_*, SUBSCRIPTION_CURRENCY,
SUBSCRIPTION_TAX_BEHAVIOR, STRIPE_PRODUCT_TAX_CODE). The command prints
ids and whether the key is a test or a live one, never the key.
"""
import click
from flask import current_app
from flask.cli import with_appcontext

from backend.utils import stripe_billing


def _mode(key):
    if key.startswith(("sk_live_", "rk_live_")):
        return "LIVE"
    if key.startswith(("sk_test_", "rk_test_")):
        return "test"
    return "unknown"


@click.command("stripe-sync-catalog")
@with_appcontext
def stripe_sync_catalog_command():
    """Create or update the Stripe product, prices and portal settings."""
    key = current_app.config.get("STRIPE_SECRET_KEY")
    if not key:
        raise click.ClickException(
            "No Stripe secret key: set STRIPE_SECRET_KEY.")
    click.echo(f"Stripe key: {_mode(key)} mode")
    result = stripe_billing.sync_catalog(
        stripe_billing.get_gateway(), log=click.echo)
    if result["changes"]:
        click.echo("Changed:")
        for line in result["changes"]:
            click.echo(f"  {line}")
    else:
        click.echo("Nothing to change.")
    # Stripe's API does not show what happens after the last failed retry
    # of a payment, so this can't be checked here.
    click.echo(
        "Check by hand in the Dashboard (Billing > Revenue recovery > "
        "Retries > Subscription status): 'If all retries for a payment "
        "fail' must be 'Cancel the subscription'.")


def _change_date_consequences(users, given, begin, now):
    """What --change-date does not change, one plain sentence each: it
    only rewrites the dates on the accounts, never anything at Stripe."""
    from backend.models import SUBSCRIPTION_GRANTING_STATUSES
    lines = []
    subscribed = [u for u in users
                  if u.subscription_status in SUBSCRIPTION_GRANTING_STATUSES]
    if subscribed:
        lines.append(f"{len(subscribed)} of them have a subscription "
                     "already:")
        for u in subscribed:
            when = (u.subscription_trial_end
                    if u.subscription_status == "trialing"
                    else u.subscription_period_end)
            day = f"{when:%Y-%m-%d}" if when else "unknown"
            lines.append(f"  {u.username}: Stripe charges them next on "
                         f"{day}")
        lines.append("Their first charge stays on that date: this command "
                     "changes nothing at Stripe.")
    if given is not None and given[0] <= now and begin > given[0]:
        lines.append("The model cost counted since the present start no "
                     "longer counts: the free month's count starts again "
                     "at the new start.")
    if given is not None and given[0] <= now < begin:
        lines.append("Until the new start, the testers return to the "
                     "alpha plan's access.")
    return lines


@click.command("alpha-free-month")
@click.option("--start", "start_raw", metavar="YYYY-MM-DD",
              help="The first day of the free month, 00:00 UTC: the Beta "
                   "release date. Needed to give or move the month.")
@click.option("--apply", "apply_", is_flag=True,
              help="Make the change; without it, only show what it would "
                   "be.")
@click.option("--change-date", is_flag=True,
              help="Move the month of accounts that have it already to "
                   "--start.")
@click.option("--month-already-started", "started_ok", is_flag=True,
              help="With --change-date: go ahead although the present "
                   "month has started.")
@click.option("--undo", is_flag=True,
              help="Put alpha testers back on the alpha plan.")
@click.option("--user", "usernames", multiple=True,
              help="Only this username (repeatable).")
@with_appcontext
def alpha_free_month_command(start_raw, apply_, change_date, started_ok,
                             undo, usernames):
    """The alpha free month (#438): every approved account on the "alpha"
    plan moves to "free" with a free month from --start (00:00 UTC) for
    ALPHA_FREE_MONTH_DAYS days, the same dates for everyone, then the
    discounted price without a code. Until the start nothing changes for
    them. Shows what it would do unless --apply is given. --change-date
    moves the month of accounts that have it; --undo reverses it all."""
    from datetime import datetime

    from backend.utils.subscriptions import (
        alpha_testers, current_free_month,
        free_month_dates, grant_alpha_free_month, move_alpha_free_month,
        parse_start_date, payments_enabled, undo_alpha_free_month)
    if undo:
        # Works with payments off too: it is the way back after turning
        # them off.
        if not apply_:
            raise click.ClickException("--undo needs --apply as well.")
        n, skipped = undo_alpha_free_month(usernames or None)
        click.echo(f"{n} account(s) back on the alpha plan.")
        for name, why in skipped:
            click.echo(f"  left as it is: {name} ({why})")
        return
    # Asks whether a payment can be taken now, not whether the Beta's rules
    # apply: the month ends in the discounted price, which needs payments
    # (FREE_PERIODS_ENABLED alone is not enough). Its list never holds an
    # account that came in under the Beta's rules
    # (subscriptions.alpha_paths).
    if not payments_enabled():
        raise click.ClickException(
            "Payments are off: set PAYMENTS_ENABLED=true and restart "
            "first. The free month only means something while they are on.")
    given = current_free_month()
    if not start_raw and (change_date or given is None):
        raise click.ClickException(
            "--start YYYY-MM-DD is needed: the first day of the free month "
            "(the Beta release date), from 00:00 UTC.")
    try:
        start = parse_start_date(start_raw) if start_raw else given[0]
    except ValueError:
        raise click.ClickException(
            f"--start {start_raw!r} is not a date like 2026-12-01.")
    if usernames and change_date:
        raise click.ClickException(
            "--change-date moves every tester's month; it takes no --user.")
    if given is not None and not change_date and start != given[0]:
        raise click.ClickException(
            f"The free month was given from {given[0]:%Y-%m-%d}. To move "
            "it, use --change-date.")
    begin, end = free_month_dates(start)
    now = datetime.utcnow()
    fmt = "%Y-%m-%d %H:%M UTC"
    click.echo(f"Free month: from {begin.strftime(fmt)} to "
               f"{end.strftime(fmt)} "
               f"({current_app.config.get('ALPHA_FREE_MONTH_DAYS')} days).")
    if now < begin:
        click.echo("It has not started: until then these accounts keep the "
                   "alpha plan's access, as now.")
    elif now < end:
        left = (end - now).days
        click.echo(f"It started already: about {left} day(s) of it are "
                   "left.")
    else:
        click.echo("It has ended already: these accounts are lapsed at "
                   "once (reading, writing and export; no AI).")

    if change_date:
        users = alpha_testers(usernames or None)
        click.echo(f"{len(users)} alpha tester(s) get these dates instead "
                   "of their present ones:")
        for u in users:
            old = (f"{u.alpha_free_start:%Y-%m-%d} to "
                   f"{u.alpha_free_until:%Y-%m-%d}"
                   if u.alpha_free_start and u.alpha_free_until else "none")
            click.echo(f"  {u.username} (now {old})")
        started = given is not None and given[0] <= now
        for line in _change_date_consequences(users, given, begin, now):
            click.echo(line)
        if not apply_:
            click.echo("Nothing changed. Run again with --apply.")
            return
        if started and not started_ok:
            raise click.ClickException(
                f"The present month started on {given[0]:%Y-%m-%d}. Moving "
                "it now has the consequences above. Run again with "
                "--month-already-started to go ahead.")
        n = move_alpha_free_month(users, start)
        click.echo(f"Done: the free month of {n} account(s) moved.")
        return

    # Every account on "alpha" is on exactly one path (alpha_paths), and
    # every one the month leaves out is named with why.
    from backend.utils.subscriptions import alpha_paths
    paths = alpha_paths(usernames or None)
    users = paths["month"]
    click.echo(f"{len(users)} account(s) on the alpha plan get it:")
    for u in users:
        click.echo(f"  {u.username}")
    # Accounts prepared ahead of their owner that nobody has signed in to
    # are no alpha testers (#849, A.180): to the free plan, no month.
    prepared = paths["prepared"]
    click.echo(f"{len(prepared)} prepared account(s) nobody has signed in "
               "to move to the free plan without the month:")
    for u in prepared:
        click.echo(f"  {u.username}")
    # Accounts that came in by their invitation while the Beta's rules were
    # off: to the free plan, where their invitation's free period applies.
    invited = paths["invited"]
    click.echo(f"{len(invited)} account(s) that came in by their "
               "invitation move to the free plan for their invitation's "
               "free period, without the month:")
    for u in invited:
        click.echo(f"  {u.username}")
    left_out = paths["left_out"]
    if left_out:
        click.echo(f"{len(left_out)} account(s) on the alpha plan are left "
                   "as they are (set their plan by hand):")
        for u, why in left_out:
            click.echo(f"  {u.username}: {why}")
    already = alpha_testers(usernames or None)
    if already:
        click.echo(f"{len(already)} account(s) have this free month "
                   "already and are left as they are.")
    if not apply_:
        click.echo("Nothing changed. Run again with --apply.")
        return
    n = grant_alpha_free_month(users, start)
    from backend.extensions import db
    for u in prepared + invited:
        u.plan = "free"
    db.session.commit()
    click.echo(f"Done: {n} account(s) moved to the free plan with this "
               f"free month, {len(prepared)} prepared account(s) and "
               f"{len(invited)} invited account(s) to the free plan "
               "without it.")


def _ask_stripe(user):
    """(gateway or None, stripe_billing.ForgetCheck), printed."""
    key = current_app.config.get("STRIPE_SECRET_KEY") or ""
    try:
        gateway = stripe_billing.get_gateway()
    except Exception as e:  # noqa: BLE001 - said, and --apply refuses
        gateway = None
        check = stripe_billing.ForgetCheck(None, error=type(e).__name__)
    else:
        check = stripe_billing.check_forget(gateway, user)
    said = {"deleted": "deleted",
            "missing": "no customer with this id",
            "exists": "the customer exists",
            None: f"could not be asked ({check.error})"}[check.customer]
    click.echo(f"  at Stripe ({_mode(key) if key else 'no'} key): {said}")
    sub = user.subscription_status or "none"
    if user.stripe_subscription_id:
        sub = f"{sub} ({user.stripe_subscription_id})"
    click.echo(f"  subscription recorded: {sub}")
    if check.subscription == "ended":
        click.echo(f"  at Stripe the subscription is {check.sub.get('status')}"
                   ": its cancellation never reached Loore. --apply records "
                   "it as ended, as that event would, then clears the id.")
    elif check.subscription == "unknown":
        click.echo("  Stripe has no such subscription: it is taken as ended "
                   "(as an account deletion takes one). --apply records it "
                   "as ended, as a cancellation event would, then clears "
                   "the id.")
    return gateway, check


@click.command("stripe-forget-customer")
@click.option("--user", "user_id", type=int, required=True,
              help="The account id (the Sentry error names it).")
@click.option("--apply", "apply_", is_flag=True,
              help="Clear the stored id; without it, only show what would "
                   "change.")
@with_appcontext
def stripe_forget_customer_command(user_id, apply_):
    """Clear the Stripe customer id stored on one account when Stripe no
    longer has that customer (#718: deleted in the Dashboard or by a test
    cleanup, or an id Stripe never had), so the account's next checkout
    makes a new one. Nothing is made at Stripe. Shows what it would do
    unless --apply is given.

    A live subscription still recorded (trialing, active or past due) is
    read from Stripe: one Stripe reports as ended, or does not know, is
    first recorded as ended, the way its cancellation event would. Refuses
    while Stripe still has the customer or reports the subscription as
    running, and when Stripe can't be asked."""
    from backend.extensions import db
    from backend.models import User
    user = db.session.get(User, user_id)
    if user is None:
        raise click.ClickException(f"No account {user_id}.")
    stored = user.stripe_customer_id
    click.echo(f"Account {user.id} ({user.username})")
    click.echo(f"  stored Stripe customer: {stored or 'none'}")
    if not stored:
        click.echo("Nothing to clear.")
        return
    gateway, check = _ask_stripe(user)
    refusal = stripe_billing.forget_refusal(user, check)
    if refusal:
        if apply_:
            raise click.ClickException(f"{refusal} Nothing changed.")
        click.echo(f"--apply would refuse: {refusal}")
        return
    if not apply_:
        click.echo("--apply clears the stored id; the account's next "
                   "checkout makes a new customer. Nothing changed. Run "
                   "again with --apply.")
        return
    try:
        ended = stripe_billing.forget_customer(gateway, user, stored, check)
    except stripe_billing.ForgetRefused as e:
        raise click.ClickException(f"{e} Nothing changed.")
    if ended:
        click.echo("The subscription is recorded as ended.")
    click.echo("Done: the stored id is cleared; the account's next checkout "
               "makes a new customer.")


@click.command("referral-week")
@click.option("--referral", "referral_id", type=int, required=True,
              help="The referral id (the error in the log names it).")
@click.option("--side", type=click.Choice(["inviter", "friend"]),
              required=True)
@click.option("--apply", "apply_", is_flag=True,
              help="Give the week; without it, only show the side's state.")
@with_appcontext
def referral_week_command(referral_id, side, apply_):
    """Give a referral's free week (REFERRAL_REWARD "week") that Stripe
    refused, once what refused it is resolved (a change of level that
    waited for the period end has happened, say). The same rules as at the
    friend's first payment: only to a side that pays now, once (a week
    already moved is found by its mark). Not a trial added in the
    Dashboard: without the marks this command writes, Loore takes that
    for a trial (its usage ceiling, and the rule that cancels a second
    trial)."""
    from backend.extensions import db
    from backend.models import Referral
    from backend.utils import referrals
    referral = db.session.get(Referral, referral_id)
    if referral is None:
        raise click.ClickException(f"No referral {referral_id}.")
    state = getattr(referral, f"{side}_reward")
    click.echo(f"Referral {referral.id}, {side} (account "
               f"{getattr(referral, f'{side}_id') or 'deleted'}): "
               f"{state or 'not rewarded yet'}")
    if state != "failed":
        raise click.ClickException("Only a week recorded as failed is given "
                                   "here. Nothing changed.")
    if not apply_:
        click.echo("Run again with --apply to give it. Nothing changed.")
        return
    given = referrals.give_week_again(stripe_billing.get_gateway(), referral,
                                      side)
    db.session.commit()
    if given is None:
        click.echo(f"Not given: {getattr(referral, f'{side}_reward')}.")
        return
    effect, until = given
    if until is None:
        click.echo("Done: nothing runs on the account now; the week is kept "
                   "for the first paid period of its next subscription.")
        return
    click.echo(f"Done ({effect}): the week runs to {until:%Y-%m-%d}.")
