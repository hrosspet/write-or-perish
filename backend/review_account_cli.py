"""CLI: the review account a store's reviewer signs in to
(backend/utils/review_account.py). The only way the level "test" is set
or removed.

    flask review-account create --username U --email E
        a new account at the level "test": approved, External references
        on, Default AI usage None, everything private, terms not accepted
        (the reviewer accepts them, as anyone does). An existing account
        with that username or email becomes one only when it has no
        content, is not an admin, has no X login or X bookmarks
        connection, has no subscription or payment customer and is not
        being deleted.
    flask review-account set-code --username U
        a new sign-in code, printed once; only its hash is kept. Sign-ins
        made with an earlier code end.
    flask review-account clear-code --username U
        no code any more; every sign-in of the account ends.
    flask review-account remove --username U
        the level ends: the account is on the "free" plan and waits for
        approval like a new account, with no code and no sign-ins.
    flask review-account show --username U
        its level, whether a code is set and since when, its last review
        sign-in. Never the code.

No model call, no email and no outside request is made by any of them.
"""
from datetime import datetime

import click
from flask.cli import with_appcontext

from backend.utils import review_account


def _account(username):
    user = review_account.find_account((username or "").strip())
    if user is None:
        raise click.ClickException("No account has that username.")
    return user


def _review_account(username):
    user = _account(username)
    if not review_account.is_test_account(user):
        raise click.ClickException(
            f"{user.username} is not a review account.")
    return user


def _switch_note():
    from flask import current_app
    if not review_account.sign_in_enabled(current_app.config):
        click.echo("Note: the review sign-in is off on this server "
                   "(REVIEW_SIGNIN_ENABLED).")


@click.group("review-account")
def review_account_command():
    """The review account a store's reviewer signs in to."""


def _refusal_for_existing(user, username, email):
    """Why the existing account *user* may not become a review account,
    or None."""
    from backend.models import SUBSCRIPTION_GRANTING_STATUSES
    if user.is_admin:
        return "it is an admin account"
    if user.deleted_at is not None:
        return "it is being deleted"
    if user.username.lower() != username.lower():
        return "its username is another one"
    if user.email and user.email.lower() != email:
        return "its email is another one"
    if user.twitter_id:
        return "it signs in with X"
    from backend.models import ExternalAccount
    if ExternalAccount.query.filter_by(user_id=user.id).first() is not None:
        return "it has an X bookmarks connection"
    if (user.stripe_customer_id
            or user.subscription_status in SUBSCRIPTION_GRANTING_STATUSES):
        return "it has a subscription or a payment customer"
    if review_account.has_content(user):
        return "it has content"
    return None


@review_account_command.command("create")
@click.option("--username", required=True, help="The account's username.")
@click.option("--email", required=True,
              help="Its email address (it also signs in by email link).")
@with_appcontext
def create_command(username, email):
    """Make the review account (or turn an empty account into one)."""
    from backend.extensions import db
    from backend.models import User
    from backend.utils.email import is_valid_email
    from backend.utils.new_accounts import person_account
    from backend.utils.reserved_usernames import validate_username
    username = username.strip()
    email = email.strip().lower()
    if not is_valid_email(email):
        raise click.ClickException("That email address is not valid.")
    by_name = review_account.find_account(username)
    by_email = User.query.filter(db.func.lower(User.email) == email).first()
    if by_name is not None and by_email is not None \
            and by_name.id != by_email.id:
        raise click.ClickException(
            "That username and that email belong to two different accounts.")
    existing = by_name or by_email
    now = datetime.utcnow()
    if existing is None:
        error = validate_username(username)
        if error:
            raise click.ClickException(error)
        user = person_account(twitter_id=None, username=username,
                              email=email, approved=True)
        user.approved_at = now
        db.session.add(user)
    else:
        if review_account.is_test_account(existing):
            raise click.ClickException(
                f"{existing.username} is a review account already.")
        why = _refusal_for_existing(existing, username, email)
        if why:
            raise click.ClickException(
                f"{existing.username} can't become a review account: {why}.")
        user = existing
        user.email = email
        user.pending_email = None
        user.email_change_token_hash = None
        user.email_change_expires_at = None
        if not user.approved:
            user.approved = True
            user.approved_at = now
        # Whoever signed in to it before does not stay signed in.
        review_account.end_sign_ins(user)
    user.plan = review_account.TEST_PLAN
    user.default_ai_usage = "none"
    user.default_privacy_level = "private"
    user.public_sharing_enabled = False
    user.external_content_enabled = True
    # The reviewer accepts the terms as anyone does.
    user.accepted_terms_at = None
    user.accepted_terms_version = None
    user.review_code_hash = None
    user.review_code_set_at = None
    db.session.commit()
    click.echo(f"{user.username} (id {user.id}) is a review account: no "
               "AI, everything private, External references on, terms not "
               "accepted yet. Give it a code with set-code.")
    _switch_note()


@review_account_command.command("set-code")
@click.option("--username", required=True)
@with_appcontext
def set_code_command(username):
    """A new sign-in code, printed once. Earlier sign-ins end."""
    user = _review_account(username)
    code = review_account.set_code(user)
    click.echo(f"The review code for {user.username}, shown only now "
               "(Loore keeps only its hash):")
    click.echo(code)
    click.echo("Sign-ins made with an earlier code have ended.")
    _switch_note()


@review_account_command.command("clear-code")
@click.option("--username", required=True)
@with_appcontext
def clear_code_command(username):
    """No code any more; every sign-in of the account ends."""
    user = _review_account(username)
    review_account.clear_code(user)
    click.echo(f"{user.username} has no review code now, and its sign-ins "
               "have ended (browsers, apps and the clipper's tokens).")


@review_account_command.command("remove")
@click.option("--username", required=True)
@with_appcontext
def remove_command(username):
    """End the level: the account waits for approval on the free plan."""
    from backend.extensions import db
    user = _review_account(username)
    user.review_code_hash = None
    user.review_code_set_at = None
    review_account.end_sign_ins(user)
    user.plan = "free"
    user.approved = False
    db.session.commit()
    click.echo(f"{user.username} is no longer a review account. It is on "
               "the free plan and waits for approval like a new account "
               "(the admin's Activate lets it in); Default AI usage stays "
               "None until its owner changes it; it has no code and no "
               "sign-ins.")


@review_account_command.command("show")
@click.option("--username", required=True)
@with_appcontext
def show_command(username):
    """Its level, whether a code is set, its last review sign-in."""
    user = _account(username)

    def when(value):
        return value.strftime("%Y-%m-%d %H:%M UTC") if value else "never"

    click.echo(f"{user.username} (id {user.id})")
    click.echo(f"  level: {user.plan}"
               + (" (review account)"
                  if review_account.is_test_account(user) else ""))
    click.echo(f"  approved: {'yes' if user.approved else 'no'}")
    click.echo(f"  Default AI usage: {user.default_ai_usage}")
    click.echo("  code: " + (f"set {when(user.review_code_set_at)}"
                             if user.review_code_hash else "none"))
    click.echo(f"  last review sign-in: {when(user.review_signed_in_at)}")
    click.echo(f"  terms accepted: {when(user.accepted_terms_at)}")
    _switch_note()
