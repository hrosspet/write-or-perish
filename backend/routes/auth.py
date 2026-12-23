from datetime import datetime

from flask import Blueprint, redirect, url_for, flash, current_app, request, jsonify
from flask_login import login_user, logout_user, login_required, current_user
from sqlalchemy.exc import IntegrityError
from backend.models import User
from backend.extensions import db
from flask_dance.contrib.twitter import twitter
from backend.oauth import X_AUTHORIZED_SESSION_KEY, X_RETURN_SESSION_KEY
from backend.utils.destination import safe_destination
from flask import session
from backend.utils.magic_link import (
    generate_magic_link_token, verify_magic_link_token,
    hash_token, generate_unique_username,
)
from backend.utils import send_limits, sign_in_links
from backend.utils.email import (
    send_magic_link_email, send_x_connected_notice, is_valid_email)
from backend.utils.reserved_usernames import derive_available_username
from backend.utils import referrals
from backend.utils.new_accounts import person_account
import logging
from urllib.parse import urlparse, quote

logger = logging.getLogger(__name__)
auth_bp = Blueprint("auth_bp", __name__)


def _loaded_into_a_page():
    """True when the browser says this request loads something into a
    page (an image, a script, a fetch) rather than opening it: the
    Sec-Fetch-Dest header is there and is not "document". Signing in
    with a link and signing out happen only when the URL is opened.
    Clients that send no Sec-Fetch headers (the iPhone app, mail apps
    opening links first) are not affected."""
    dest = request.headers.get("Sec-Fetch-Dest")
    return dest is not None and dest != "document"


def _not_opened_as_a_page():
    return jsonify({"error": "Open this link in the browser."}), 403


def is_safe_redirect_url(target):
    """True when *target* is a page inside Loore that a sign-in (or a sign-
    out) may send the browser to: backend/utils/destination.py, the one
    check for every such path, with its twin on the web (#704)."""
    return safe_destination(target) is not None


def _confirm_email_flow_redirect(next_url):
    """Where to send a sign-in that would have to CREATE an account while
    the person is on their way to /confirm-email (#260), or None.

    The page behind the mailed confirmation link asks a signed-out visitor
    to sign in. The address in front of them is the one they are confirming,
    so typing it into the sign-in form is the natural mistake — and sign-in
    doubles as sign-up: it would create a second account that owns the
    address, and the account that asked could never bind it. Signing in on
    the way to a confirmation therefore never creates an account (by magic
    link or by X); an ordinary sign-up for the same address is untouched,
    so a pending change cannot be used to keep someone from signing up."""
    if (not next_url or not is_safe_redirect_url(next_url)
            or urlparse(next_url).path != "/confirm-email"):
        return None
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    return redirect(f"{frontend_url}/login?error=confirm_needs_account"
                    f"&returnUrl={quote(next_url, safe='')}")


def _drop_x_token():
    """Forget flask-dance's stored X token for this session, so the next
    "Sign in with X" goes through X again instead of reusing it."""
    twitter_bp = current_app.blueprints.get("twitter")
    if twitter_bp is not None:
        try:
            del twitter_bp.token
        except KeyError:
            pass


def _create_x_user(twitter_id, screen_name):
    """First X login for this X id: a fresh account.

    The X id is the only identity an X login carries. The handle is never
    used to find an existing account: magic-link usernames are the email's
    local part and X handles are freely re-registrable, so a handle match
    proves nothing, and linking on it let whoever held a handle log into
    someone else's account. Accounts created ahead of their owner's first
    login (admin whitelist, pre-fill) carry the X id from creation and are
    found by it. Attaching an X id to an account that signs in another way
    needs that account's owner signed in: Connect X (_connect_x below).

    The handle only seeds the username; a taken or reserved handle gets a
    derived one. Two callbacks for the same X id can race here: the loser's
    insert fails on the unique X id, so re-read and use the winner's row.
    """
    for _attempt in range(2):
        user = person_account(twitter_id=twitter_id,
                              twitter_handle=screen_name,
                              username=derive_available_username(screen_name))
        db.session.add(user)
        try:
            db.session.commit()
            return user
        except IntegrityError:
            db.session.rollback()
            existing = User.query.filter_by(twitter_id=twitter_id).first()
            if existing is not None:
                return existing
            # Lost a race on the derived username instead: derive again.
    raise RuntimeError(f"could not create an account for X id {twitter_id}")


# Session key for a Connect X round trip in progress (#311): the id of the
# account that asked. flask-dance sends every X authorization back to
# /auth/login, so this is how that route tells "attach X to the signed-in
# account" from "sign in with X".
X_CONNECT_SESSION_KEY = "x_connect"


def _account_redirect(outcome):
    """Back to the Account page's X row with the outcome of Connect X."""
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    return redirect(f"{frontend_url}/account?x_login={outcome}#x")


def _connect_x(user, twitter_id, screen_name):
    """Attach the X account that just authorized to ``user`` (#311).

    The same rules as a sign-in: the X id is the identity, the handle
    identifies nothing. An account keeps the X id it has, and an X id
    stays with the account that holds it. Pointing an X id at a second
    account would move that account's X sign-in away from its owner.
    A refused connect forgets the X token, so the next try asks X again
    (possibly for a different X account)."""
    from backend.utils.review_account import REFUSED_CODE, is_test_account
    if is_test_account(user):
        # A review account connects no X account (utils/review_account;
        # Connect X itself is refused to it before it starts).
        _drop_x_token()
        return _account_redirect(REFUSED_CODE)
    if user.twitter_id == twitter_id:
        user.twitter_handle = screen_name
        db.session.commit()
        return _account_redirect("linked")
    if user.twitter_id is not None:
        _drop_x_token()
        return _account_redirect("other_x")
    holder = User.query.filter_by(twitter_id=twitter_id).first()
    if holder is not None:
        # An account set up ahead of its owner (admin whitelist, pre-fill)
        # that nobody has signed in to: the owner is the person in front of
        # us (#714). The X id stays where it is, and so does this session's
        # X token, the proof; the person chooses whether to open that
        # account (utils/prepared_accounts).
        from backend.utils import prepared_accounts
        if prepared_accounts.is_prepared(holder):
            return redirect(prepared_accounts.offer(
                user, holder, twitter_id, screen_name))
        _drop_x_token()
        # One being deleted, or blocked by the admin: nothing to open now.
        from backend.utils.activity import sign_in_status
        placeholder = sign_in_status(holder) == "never"
        return _account_redirect("taken_placeholder" if placeholder else "taken")
    # Conditional write: a second connect for this account (another tab)
    # may have attached an X id since the read above.
    try:
        written = (User.query
                   .filter(User.id == user.id, User.twitter_id.is_(None))
                   .update({"twitter_id": twitter_id,
                            "twitter_handle": screen_name,
                            "x_connected_at": datetime.utcnow()},
                           synchronize_session=False))
        db.session.commit()
    except IntegrityError:
        # Another account took this X id between the check and the write.
        db.session.rollback()
        _drop_x_token()
        return _account_redirect("taken")
    db.session.refresh(user)
    if not written and user.twitter_id != twitter_id:
        _drop_x_token()
        return _account_redirect("other_x")
    logger.info("Connected X id %s to user %s", twitter_id, user.id)
    if written and user.email:
        # A new way into the account: tell its address, as an email change
        # tells the old one, in case the session was not the owner's.
        send_x_connected_notice(user.email, screen_name)
    return _account_redirect("linked")


# ── The prepared account Connect X found (#714) ──────────────────────────
# The question behind /prepared-account: open the account prepared for the
# X id this browser just proved, or stay. The work and its rules are in
# utils/prepared_accounts.py. Not under /api: an account without a
# subscription, or one still waiting for approval, reaches them too.

_OFFER_EXPIRED = ("This question has expired. Use Sign in with X again to "
                  "open the prepared account.")


@auth_bp.route("/prepared-account", methods=["GET"])
def prepared_account_question():
    from backend.utils import prepared_accounts
    found = prepared_accounts.current_offer()
    if found is None:
        return jsonify({"error": _OFFER_EXPIRED, "code": "expired"}), 410
    data, user, prepared = found
    return jsonify(prepared_accounts.describe(user, prepared, data["handle"]))


@auth_bp.route("/prepared-account/open", methods=["POST"])
def open_prepared_account():
    """Open the prepared account: sign in to it as Sign in with X would,
    deleting the email account on the way when the question said so.
    Body: {"delete_this_account": bool}, what the question showed.
    {"redirect": url}; 410 without the X proof, 409 when something changed,
    503 when a trial could not be ended at Stripe."""
    from backend.utils import prepared_accounts
    found = prepared_accounts.current_offer()
    if found is None:
        return jsonify({"error": _OFFER_EXPIRED, "code": "expired"}), 410
    data, user, prepared = found
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    try:
        result = prepared_accounts.open_prepared(
            user, prepared, twitter_id=data["twitter_id"],
            delete_this_account=body.get("delete_this_account") is True)
    except prepared_accounts.MoveRefused as e:
        if e.code == "not_prepared":
            prepared_accounts.forget()
        return jsonify({"error": e.message, "code": e.code}), 409
    except Exception as e:  # noqa: BLE001 - Stripe unreachable, mostly
        # Ending a trial comes first, so a failure there changed nothing;
        # a later one is rolled back, and a retry finds the trial ended.
        db.session.rollback()
        logger.error("Opening the prepared account %s for user %s failed: %s",
                     prepared.id, user.id, type(e).__name__)
        return jsonify({"error": "Could not open the prepared account now. "
                                 "Please try again in a moment.",
                        "code": "unavailable"}), 503
    prepared_accounts.drop_offer()
    logout_user()
    # Where the email account was going is not where this sign-in goes.
    session.pop('next_url', None)
    redirect_to = _finish_x_sign_in(
        prepared, False, session.pop(referrals.SESSION_KEY, None),
        data["handle"])
    if result["email_moved"]:
        # A new way into the prepared account: tell the address, as
        # Connect X does.
        send_x_connected_notice(result["email_moved"], data["handle"])
    return jsonify({"redirect": redirect_to})


@auth_bp.route("/prepared-account/stay", methods=["POST"])
def stay_in_this_account():
    """Stay in the email account: forget the offer and the X token, so the
    next Connect X asks X again."""
    from backend.utils import prepared_accounts
    prepared_accounts.forget()
    return jsonify({"ok": True})


def _pop_connect_intent():
    """Whether this return from X is a Connect X round trip.

    It counts only for the account that started it and is still signed
    in. Any other intent is stale (abandoned at X, then signed out, or
    another account signed in since): it is dropped here, once, and the
    request is an ordinary X sign-in.

    No time limit. For the account that started it, a connect must never
    turn into a sign-in: that makes the duplicate account #311 is about,
    or moves the browser into whichever account holds the X id. And a
    limit would protect nothing: the callback must come from this
    session's own authorization at X (backend/oauth.py), so only the
    person in this browser can complete it, however long they take."""
    intent = session.pop(X_CONNECT_SESSION_KEY, None)
    if intent is None:
        return False
    if current_user.is_authenticated and intent.get("user_id") == current_user.id:
        return True
    logger.info("Dropped a stale Connect X intent")
    return False


def refuse_x_callback():
    """Response for an X callback this browser session did not start
    (backend/oauth.py checks the request token before flask-dance
    exchanges it). Nothing is stored and a pending Connect X is dropped."""
    if _pop_connect_intent():
        return _account_redirect("failed")
    return _back_to_sign_in("x_try_again")


def refuse_x_start():
    """Response for a Sign in with X or Connect X start over the
    per-client limit (backend/oauth.py, before anything is asked of X):
    Connect X goes back to the Account page ("wait"), a sign-in to the
    sign-in page ("x_wait"), still on the way to where it started; both
    pages say to wait a few minutes. An invite code waiting in the
    session stays."""
    if session.pop(X_CONNECT_SESSION_KEY, None) is not None:
        return _account_redirect("wait")
    return _back_to_sign_in("x_wait")


def _back_to_sign_in(error):
    """The sign-in page again, with *error* and the page this browser's
    X sign-in started on (#704), which waited in the session: the next try
    (with X or by email) still returns there."""
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    url = f"{frontend_url}/login?error={error}"
    next_url = session.pop('next_url', None)
    if is_safe_redirect_url(next_url):
        url += f"&returnUrl={quote(next_url, safe='')}"
    return redirect(url)


def _remember_destination(starting):
    """The X sign-in's destination (#704), kept in the session through the
    round trip to X. A request that names one (`next`, from the sign-in
    page) replaces what an earlier sign-in left; one that is not a page
    inside Loore is dropped. A sign-in *starting* without one forgets an
    earlier one, which an abandoned trip to X would otherwise hand to the
    next sign-in in this browser. X's callback names none, and must keep
    it."""
    if 'next' in request.args:
        next_url = request.args.get('next')
        if is_safe_redirect_url(next_url):
            session['next_url'] = next_url
            return
        session.pop('next_url', None)
    elif starting:
        session.pop('next_url', None)


@auth_bp.route("/x/connect")
def x_connect():
    """Start Connect X for the signed-in account (#311): the X login for
    someone who already has an account (magic-link signup). "Sign in with
    X" cannot do it: signed out, an unknown X id gets a new account.

    Not @login_required: the unauthorized handler sends a signed-out
    browser to /auth/login, which is an X sign-in and would create one."""
    if not current_user.is_authenticated:
        frontend_url = current_app.config.get("FRONTEND_URL", "")
        return redirect(f"{frontend_url}/login?returnUrl="
                        f"{quote('/account', safe='')}")
    session[X_CONNECT_SESSION_KEY] = {"user_id": current_user.id}
    # A token left from an earlier X sign-in in this browser would skip X
    # and connect whichever X account that was; ask X which one instead.
    # A question about a prepared account still waiting (#714) is asked
    # again when this round trip comes back.
    from backend.utils import prepared_accounts
    prepared_accounts.forget()
    _drop_x_token()
    return redirect(url_for("twitter.login"))


def _forget_prepared_question(connecting):
    """The question about a prepared account (#714) keeps X's token for
    that account only for its own answer. Any way through /auth/login but
    the Connect X return that asks it (a new sign-in starting, an old tab,
    a link) drops both first, so that token never signs anyone in; Connect
    X asks again from the start."""
    from backend.utils import prepared_accounts
    if not connecting and prepared_accounts.has_offer():
        prepared_accounts.forget()


@auth_bp.route("/login")
def login():
    # X sent the browser back here without a token: Cancel on X's page, or
    # an error (backend/oauth.py). A sign-in started from a page names
    # `next`; a return from X never does.
    returned = session.pop(X_RETURN_SESSION_KEY, None)
    # X's callback stored a token for this return (backend/oauth.py).
    from_x = session.pop(X_AUTHORIZED_SESSION_KEY, None)
    if 'next' in request.args:
        returned = from_x = None
    if not from_x:
        # Anything else starts a sign-in, and Sign in with X always starts
        # a fresh round trip to X: a token an earlier X sign-in in this
        # browser left in the session is dropped, never reused, and so is
        # an unanswered offer from an earlier sign-in. Before anything
        # reads twitter.authorized: flask-dance keeps a token it has loaded
        # for the rest of the request.
        _drop_x_token()
        _forget_unanswered_offers()
    # Where the sign-in started (#704), kept through the round trip to X.
    _remember_destination(starting=not returned and not twitter.authorized)

    connecting = _pop_connect_intent()
    _forget_prepared_question(connecting)
    # An invite code (#439) waits in the session through the round trip
    # to X (OAuth comes back to the browser that started it); it counts
    # when the X account that comes back is the one the invite names.
    invite = referrals.clean_code(request.args.get('invite'))
    if invite and not connecting:
        session[referrals.SESSION_KEY] = invite
    # First letters (COHORT_V1 only): a sign-in started from a letter's
    # page carries the invitation's code through the round trip, so that
    # an account that is not the invited one waits for the founder before
    # its first request could let it in (utils/cohort.note_link_sign_in).
    if not twitter.authorized and not returned and not connecting:
        from backend.utils.cohort import remember_link_code
        remember_link_code(request.args.get('cohort'))

    if not twitter.authorized:
        if connecting:
            # Connect X goes straight to X, never through here; arriving
            # here without a token means X sent the person back without one
            # (they cancelled). Starting over would open X's page again.
            return _account_redirect("cancelled")
        if returned:
            # Starting over would open X's page again (#704): back to the
            # sign-in page, still on the way to where it started.
            return _back_to_sign_in(
                "x_cancelled" if returned == "cancelled" else "x_failed")
        # If not authorized, start the OAuth flow.
        return redirect(url_for("twitter.login"))

    # Fetch Twitter info
    resp = twitter.get("account/verify_credentials.json")
    if not resp.ok:
        logger.error(f"Failed to fetch Twitter credentials. Status: {resp.status_code}")
        # The token is what failed (revoked on X, expired app auth): keep
        # it and every retry in this browser fails the same way until the
        # cookies are cleared, since twitter.authorized stays true.
        _drop_x_token()
        if connecting:
            return _account_redirect("failed")
        flash("Failed to fetch user info from Twitter.", "error")
        # Redirect to frontend instead of non-existent 'index' route
        return redirect(current_app.config.get('FRONTEND_URL', '/'))
    tw_info = resp.json()
    twitter_id = str(tw_info["id"])
    username = tw_info["screen_name"]
    if connecting:
        return _connect_x(current_user._get_current_object(), twitter_id, username)
    user = User.query.filter_by(twitter_id=twitter_id).first()
    new_account = user is None
    invite = session.pop(referrals.SESSION_KEY, None)
    if not user:
        refused = _confirm_email_flow_redirect(session.get('next_url'))
        if refused is not None:
            # Not the X account they meant, or an account that signs in by
            # email: forget this X token so the next try goes through X.
            session.pop('next_url', None)
            _drop_x_token()
            return refused
    if _counts_as_new(user):
        # An invite made for someone else (#439): ask first; no account
        # is made until they choose to go on without it.
        kind = referrals.invite_mismatch(invite, x_handle=username,
                                         x_id=twitter_id)
        if kind:
            return _ask_about_invite(kind, {
                "method": "x", "twitter_id": twitter_id,
                "username": username})
    if not user:
        user = _create_x_user(twitter_id, username)
    return redirect(_finish_x_sign_in(user, new_account, invite, username))


def _counts_as_new(user):
    """A sign-in that makes the account, or the first one into an account
    set up ahead of its owner (admin whitelist, pre-fill): the sign-ups an
    invite applies to."""
    if user is None:
        return True
    if user.deleted_at is not None:
        return False
    from backend.utils.activity import sign_in_status
    return sign_in_status(user) == "never"


# An invite followed, then a sign-in as someone it was not made for
# (#439; Peter, 2026-11-13: "They should know the invitation was for
# somebody else. They should still have the option to sign up without the
# invitation, thus also without reward"). The proven identity waits in
# this browser's session, for as long as a sign-in link lasts, until the
# person chooses: sign in differently (nothing was made) or continue
# without the invitation (the account is made then, with no inviter).
# Starting another sign-in in this browser forgets it, as signing in
# differently does.
INVITE_CHOICE_KEY = "invite_choice"


def _forget_held_choice():
    """Forget the sign-in held at the invite question; an X one's token
    goes with it. What was held, or None."""
    pending = session.pop(INVITE_CHOICE_KEY, None)
    if isinstance(pending, dict) and pending.get("method") == "x":
        _drop_x_token()
    return pending


def _forget_unanswered_offers():
    """A new sign-in starts in this browser: what an earlier sign-in here
    left waiting for an answer is forgotten. The question at the invite
    (as "Sign in differently" does), the offer to restore a deleted
    account, and the question about switching accounts; going Back to any
    of these pages finds nothing to answer."""
    from backend.utils.account_deletion import RESTORE_SESSION_KEY
    session.pop(RESTORE_SESSION_KEY, None)
    session.pop(SWITCH_SESSION_KEY, None)
    _forget_held_choice()


def _ask_about_invite(kind, pending):
    pending["next_url"] = session.pop('next_url', None)
    pending["at"] = datetime.utcnow().timestamp()
    session[INVITE_CHOICE_KEY] = pending
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    return redirect(f"{frontend_url}/invite-mismatch?for={kind}")


def _finish_x_sign_in(user, new_account, invite, username):
    """The rest of an X sign-in, once the account exists: the URL to send
    the browser to."""
    if user.deleted_at is not None:
        # A deleted account in its grace period (#269): no sign-in; the
        # browser is asked whether to restore it.
        from backend.routes.account_deletion import offer_restore
        return offer_restore(user, session.pop('next_url', None))
    # Handles change on X; keep the one the Account page shows current
    # (an unchanged value writes nothing).
    user.twitter_handle = username
    db.session.commit()

    # Who invited this account (#439), before the sign-in is recorded: an
    # account set up ahead of its owner counts as new until then. Only an
    # invite made for this X account counts (its id; its handle when the
    # invite's lookup was down).
    referrals.redeem_invite(user, invite, new_account, x_handle=username,
                            x_id=user.twitter_id)
    # First letters: signed in from the page of an invitation made for
    # someone else, an account not let in yet waits for the founder.
    from backend.utils.cohort import LINK_SESSION_KEY, note_link_sign_in
    note_link_sign_in(user, session.pop(LINK_SESSION_KEY, None))
    # The first sign-in to an account prepared ahead of its owner while
    # payments were off, with payments on now: it leaves "alpha" before
    # its access is computed (#849, A.180; before the sign-in is recorded,
    # which ends "nobody has signed in").
    from backend.utils.prepared_accounts import leave_alpha_at_sign_in
    leave_alpha_at_sign_in(user)
    # Record the sign-in itself, before its session starts, not only the
    # app requests that follow: "has anyone ever signed into this account"
    # (a placeholder has not) must not depend on the app loading
    # afterwards, and a sign-in whose record cannot be written does not
    # start (activity.record_sign_in). Time only, no path: the Activity
    # tab's "where they last were" is an area of the app, and the app's
    # bootstrap calls would not overwrite "/auth/login" until the person
    # opened something.
    from backend.utils.activity import record_sign_in
    record_sign_in(user)
    login_user(user, remember=True)
    # What Loore has for this X account (a bundle, or tweets in the
    # Community Archive), looked up in the background now, so that it is
    # known before the person is asked whether to fill their account
    # (A.202). Only while they have not answered; never fails the sign-in.
    from backend.utils.prefill_offer import ensure_check
    ensure_check(user)
    flash("Logged in successfully!", "success")

    # Redirect to stored next_url if available, otherwise dashboard
    frontend_url = current_app.config.get('FRONTEND_URL')
    next_url = session.pop('next_url', None)
    if next_url and is_safe_redirect_url(next_url):
        return f"{frontend_url}{next_url}"
    return f"{frontend_url}/dashboard"


@auth_bp.route("/magic-link/send", methods=["POST"])
def magic_link_send():
    data = request.get_json() or {}
    email = (data.get("email") or "").strip().lower()
    next_url = data.get("next_url")
    # An invite code (#439) rides in the signed link. It counts only for
    # an invite made for this address, so it does whichever browser or
    # device opens the link. Nothing in the answer depends on it.
    invite = referrals.clean_code(data.get("invite"))

    if not is_valid_email(email):
        return jsonify({"error": "Please enter a valid email address."}), 400

    # A new sign-in starts in this browser: an unanswered offer from an
    # earlier sign-in here is forgotten.
    _forget_unanswered_offers()

    if next_url and not is_safe_redirect_url(next_url):
        next_url = None
    if not send_limits.client_may_ask("sign-in", request.remote_addr):
        # About this client only (utils/send_limits.py), never about the
        # address.
        logger.info("Sign-in email request over the client limit")
        return jsonify({"error": send_limits.WAIT_MESSAGE}), 429

    # The same answer, and the same work before it, for every address:
    # with an account or without, over a limit or a cap or not. Up to the
    # answer the route only looks the address up and counts it (the same
    # counters for every address, utils/sign_in_links.count_for_sending);
    # the link is stored and the email handed to the relay after the
    # answer has gone out (_send_after_answer), so that how long the
    # answer takes does not tell whether an email was sent.
    answer = _link_sent_answer()
    issued = None
    try:
        token = generate_magic_link_token(email, next_url, invite=invite)
        # A link of its own, for the account that holds the address now
        # (or none): the links already sent keep working until they expire
        # (utils/sign_in_links.py).
        user = User.query.filter_by(email=email).first()
        user_id = user.id if user else None
        issued = sign_in_links.count_for_sending(
            email, request.remote_addr, user is not None)
    except Exception:
        logger.exception("Error in magic link send")
        sign_in_links.give_back(issued)
        return answer
    if issued is None or not issued.send:
        # Over the address's limit, or (no account) over a cap on sign-in
        # emails: nothing is sent.
        logger.info("Sign-in email not sent: %s (%s)",
                    "the address's limit is reached" if issued is None
                    else "a cap on sign-in emails is reached",
                    f"user {user_id}" if user_id else "no account")
        return answer

    app = current_app._get_current_object()
    answer.call_on_close(
        lambda: _send_after_answer(app, issued, email, token, user_id))
    return answer


def _send_after_answer(app, issued, email, token, user_id):
    """Store the link of a counted sign-in email and hand the email to the
    relay, once the answer has gone out (the request's context has ended
    by then). A link whose email did not go out neither works nor counts
    (sign_in_links.give_back). Never raises."""
    with app.app_context():
        try:
            sign_in_links.store_link(
                issued, email, hash_token(token),
                app.config.get("MAGIC_LINK_EXPIRY_SECONDS", 900), user_id)
            # On the configured address, whichever host the request named
            # (nginx and the dev server send /auth/ there to this app).
            frontend_url = app.config.get("FRONTEND_URL", "").rstrip("/")
            send_magic_link_email(
                email, f"{frontend_url}/auth/magic-link/verify?token={token}",
                user_id=user_id)
        except Exception:
            logger.exception("Error in magic link send")
            sign_in_links.give_back(issued)


def _link_sent_answer():
    """The answer to every sign-in email request that is not refused for
    its client: an address with or without an account, a link sent or
    not (the address's limit, a cap, a failed send)."""
    return jsonify({
        "message": "If that email is associated with an account, "
                   "you'll receive a sign-in link shortly. "
                   "If you're new, a link has been sent to create your account."
    })


@auth_bp.route("/magic-link/verify")
def magic_link_verify():
    if _loaded_into_a_page():
        return _not_opened_as_a_page()
    frontend_url = current_app.config.get("FRONTEND_URL", "http://localhost:3000")
    token = request.args.get("token", "")

    payload = verify_magic_link_token(token)
    if not payload:
        return redirect(f"{frontend_url}/login?error=invalid_or_expired")

    email = payload.get("email")
    next_url = payload.get("next_url")
    if not email:
        return redirect(f"{frontend_url}/login?error=invalid_or_expired")

    token_h = hash_token(token)
    # The invite in the link (#439) counts only when it was made for this
    # address (utils/referrals.redeem_invite), in any browser.
    invite = payload.get("invite")

    # Valid until it expires, however often it is opened (mail apps open
    # links first), for the account it was sent for, unless withdrawn
    # (utils/sign_in_links.py).
    refused = sign_in_links.redeem(token_h, payload)
    if refused is not None:
        return redirect(f"{frontend_url}/login?error={refused}")
    user = User.query.filter_by(email=email).first()
    refused = _email_sign_in_refused(user, next_url)
    if refused is not None:
        return refused
    if (_another_account_signed_in(user)
            and (user is None or user.deleted_at is None)):
        # This browser is signed in to another account: ask first
        # (/switch-account), never switch by opening a link. A deleted
        # account's link leads to the restore question instead, which
        # asks by itself and signs in only when answered.
        return _ask_about_switch(token_h, payload)
    return _continue_email_sign_in(user, email, next_url, invite)


def _email_sign_in_refused(user, next_url):
    """The redirect when an email sign-in may not go on: it would make an
    account on the way to /confirm-email (#260). Else None."""
    if user is None:
        return _confirm_email_flow_redirect(next_url)
    return None


def _continue_email_sign_in(user, email, next_url, invite):
    """An email sign-in whose link checked out and that may go on
    (_email_sign_in_refused), from the account it signs in to (None: the
    address has none yet) on: the redirect to send the browser."""
    if user and user.deleted_at is not None:
        # A deleted account in its grace period (#269): no sign-in; the
        # browser is asked whether to restore it.
        from backend.routes.account_deletion import offer_restore
        return redirect(offer_restore(
            user, next_url if next_url and is_safe_redirect_url(next_url)
            else None))
    if _counts_as_new(user):
        # An invite made for someone else (#439): ask first; no account
        # is made until they choose to go on without it.
        kind = referrals.invite_mismatch(invite, email=email)
        if kind:
            session['next_url'] = next_url
            return _ask_about_invite(kind, {"method": "email",
                                            "email": email})
    return redirect(_finish_email_sign_in(user, email, next_url, invite))


def _finish_email_sign_in(user, email, next_url, invite):
    """The rest of an email sign-in: the account made if there is none,
    the invite recorded, the session started. The URL to go to."""
    frontend_url = current_app.config.get("FRONTEND_URL", "http://localhost:3000")
    new_account = user is None
    if user is None:
        # New user — create account
        username = generate_unique_username(email)
        user = person_account(
            twitter_id=None,
            username=username,
            email=email,
            approved=False,
        )
        db.session.add(user)
        db.session.commit()

    # Who invited this account (#439); approval is untouched.
    referrals.redeem_invite(user, invite, new_account, email=email)
    # A prepared account opened by email: as at the X sign-in (#849,
    # A.180), before the sign-in is recorded.
    from backend.utils.prepared_accounts import leave_alpha_at_sign_in
    leave_alpha_at_sign_in(user)
    _start_session(user)

    if next_url and is_safe_redirect_url(next_url):
        return f"{frontend_url}{next_url}"
    return f"{frontend_url}/dashboard"


def _start_session(user):
    """Start the session of an email or review sign-in: the sign-in is
    recorded first, as the X sign-in does: whether anyone ever signed in
    decides whether a pre-filled account is deleted after its period
    (#685) and which models build a prepared account's profile (Peter,
    2026-12-14), and must not depend on the app loading afterwards
    (activity.record_sign_in). Then flask-login's session and its "stay
    signed in" cookie, which carry the account's session token
    (utils/session_tokens)."""
    from backend.utils.activity import record_sign_in
    record_sign_in(user)
    login_user(user, remember=True)


# ── The review sign-in (utils/review_account) ────────────────────────────
# A store's reviewer signs in to the review account with its username and
# the code `flask review-account set-code` printed. 404 while
# REVIEW_SIGNIN_ENABLED is off. Every failure (no such username, an
# account that is not a review account or has no code, a wrong code) gets
# the same answer after the same hash check. A JSON POST: a form posted
# from another site is refused (415), and a script on another site cannot
# send JSON here (CORS allows only FRONTEND_URL).

@auth_bp.route("/review-sign-in", methods=["GET"])
def review_sign_in_status():
    """Whether the review sign-in page may show: 200 {} while the switch
    is on, 404 otherwise. Says nothing about any account."""
    from backend.utils import review_account
    if not review_account.sign_in_enabled():
        return jsonify({"error": "Not found"}), 404
    return jsonify({}), 200


@auth_bp.route("/review-sign-in", methods=["POST"])
def review_sign_in():
    """Body {"username", "code"}. On success the session starts as for an
    email sign-in (_start_session) and the answer is {"redirect": url}:
    References (review_account.LANDING_PATH), where the reviewer of the
    Chrome clipper sees what it saved. 401 for every failure, 429 over a
    limit, 400 for an empty field."""
    from backend.utils import review_account, send_limits
    if not review_account.sign_in_enabled():
        return jsonify({"error": "Not found"}), 404
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    username = data.get("username")
    code = data.get("code")
    username = (username.strip()[:review_account.MAX_NAME_CHARS]
                if isinstance(username, str) else "")
    code = (code.strip()[:review_account.MAX_CODE_CHARS]
            if isinstance(code, str) else "")
    client = send_limits.client_bucket(request.remote_addr)
    if not username or not code:
        return jsonify({"error": review_account.SIGN_IN_MISSING}), 400
    if not review_account.attempt_allowed(request.remote_addr):
        logger.info("Review sign-in over the limit from %s", client)
        return jsonify({"error": review_account.SIGN_IN_WAIT}), 429
    user = review_account.find_account(username)
    if not review_account.check_code(user, code):
        logger.info("Review sign-in refused from %s (%s)", client,
                    f"user {user.id}" if user is not None else "no account")
        return jsonify({"error": review_account.SIGN_IN_FAILED}), 401
    # This browser may be signed in to another account: that sign-in ends
    # first, as Sign in with the link does after its question.
    if current_user.is_authenticated and current_user.id != user.id:
        _sign_out_this_browser()
    _forget_unanswered_offers()
    user.review_signed_in_at = datetime.utcnow()
    _start_session(user)
    logger.info("Review sign-in of user %s from %s", user.id, client)
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    return jsonify(
        {"redirect": f"{frontend_url}{review_account.LANDING_PATH}"}), 200


# ── A sign-in link opened in a browser signed in to another account ──────
# (A.153). Opening the link does not switch accounts: the sign-in waits in
# this browser's session, as the invite question's does, until the person
# answers on /switch-account ("You are signed in as A. Sign in with
# b@example.com instead?"). The same account, or a browser signed in to
# nobody, goes on as before, with no question: mail apps and scanners open
# links first, and the common sign-in must not get a step.
#
# The page shows the address the link is for, which is written in the link
# itself, and nothing about the account behind it. Its answer is a JSON
# POST from the page, so a request from another site carries no session
# (SameSite=Lax) and finds nothing to confirm. The hold lasts as long as a
# sign-in link (MAGIC_LINK_EXPIRY_SECONDS), and the link is checked again
# when the person answers.
SWITCH_SESSION_KEY = "sign_in_switch"

_SWITCH_EXPIRED = ("This sign-in has expired. Open the link from your "
                   "email again.")


def _another_account_signed_in(user):
    """This browser is signed in, to an account other than *user* (the
    account the link signs in to; None: the link would make one)."""
    return current_user.is_authenticated and (
        user is None or user.id != current_user.id)


def _ask_about_switch(token_h, payload):
    session[SWITCH_SESSION_KEY] = {
        "token_hash": token_h, "payload": payload,
        "at": datetime.utcnow().timestamp()}
    frontend_url = current_app.config.get("FRONTEND_URL", "")
    return redirect(f"{frontend_url}/switch-account")


def _held_switch():
    """The sign-in waiting for the person's answer, or None (none, or held
    longer than a sign-in link lasts: then forgotten)."""
    held = session.get(SWITCH_SESSION_KEY)
    max_age = current_app.config.get("MAGIC_LINK_EXPIRY_SECONDS", 900)
    if (isinstance(held, dict) and isinstance(held.get("payload"), dict)
            and isinstance(held.get("token_hash"), str)
            and datetime.utcnow().timestamp() - float(held.get("at") or 0)
            <= max_age):
        return held
    session.pop(SWITCH_SESSION_KEY, None)
    return None


@auth_bp.route("/magic-link/switch", methods=["GET"])
def magic_link_switch_question():
    """What /switch-account asks: the account this browser is signed in to
    (its username, null when it signed out since) and the address the
    link is for. 410 when nothing waits."""
    held = _held_switch()
    if held is None:
        return jsonify({"error": _SWITCH_EXPIRED, "code": "expired"}), 410
    return jsonify({
        "signed_in_as": (current_user.username
                         if current_user.is_authenticated else None),
        "email": held["payload"].get("email"),
    })


@auth_bp.route("/magic-link/switch", methods=["POST"])
def magic_link_switch_confirm():
    """Sign in with the link instead: this browser's sign-in ends, then
    the link signs in as it does in a browser signed in to nobody (a
    deleted account is offered its restore, an invite made for someone
    else is asked about). {"redirect": url}; 410 when nothing waits or
    the link stopped working meanwhile (this browser stays signed in)."""
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    held = _held_switch()
    session.pop(SWITCH_SESSION_KEY, None)
    if held is None:
        return jsonify({"error": _SWITCH_EXPIRED, "code": "expired"}), 410
    payload = held["payload"]
    email = payload.get("email")
    refused = sign_in_links.redeem(held["token_hash"], payload)
    if refused is not None or not email:
        return jsonify({"error": "This sign-in link no longer works. Ask "
                                 "for a new one.",
                        "code": refused or "invalid_or_expired"}), 410
    user = User.query.filter_by(email=email).first()
    next_url = payload.get("next_url")
    response = _email_sign_in_refused(user, next_url)
    if response is None:
        if current_user.is_authenticated:
            _sign_out_this_browser()
        response = _continue_email_sign_in(
            user, email, next_url, payload.get("invite"))
    return jsonify({"redirect": response.headers["Location"]})


@auth_bp.route("/magic-link/switch/cancel", methods=["POST"])
def magic_link_switch_cancel():
    """Stay in the account this browser is signed in to: the waiting
    sign-in is forgotten."""
    session.pop(SWITCH_SESSION_KEY, None)
    return jsonify({"ok": True})


@auth_bp.route("/invite-choice/continue", methods=["POST"])
def invite_choice_continue():
    """Go on without the invitation (#439): finish the sign-in that was
    held, with no inviter; the invite stays open for the person it names.
    410 when there is nothing held, or it waited longer than a sign-in
    link lasts. {"redirect": url}. 404 while referrals are off."""
    if not referrals.referrals_enabled():
        return jsonify({"error": "Not found"}), 404
    pending = session.pop(INVITE_CHOICE_KEY, None)
    max_age = current_app.config.get("MAGIC_LINK_EXPIRY_SECONDS", 900)
    if (not isinstance(pending, dict)
            or datetime.utcnow().timestamp() - (pending.get("at") or 0)
            > max_age):
        if isinstance(pending, dict) and pending.get("method") == "x":
            _drop_x_token()
        return jsonify({"error": "This sign-in has expired. Please sign "
                                 "in again."}), 410
    next_url = pending.get("next_url")
    if pending.get("method") == "email":
        email = pending.get("email")
        user = User.query.filter_by(email=email).first()
        if user is not None and user.deleted_at is not None:
            from backend.routes.account_deletion import offer_restore
            return jsonify({"redirect": offer_restore(
                user, next_url if is_safe_redirect_url(next_url) else None)})
        redirect_to = _finish_email_sign_in(user, email, next_url, None)
        if user is None:
            # The account is made now, not when the link was opened: the
            # address's links sent before it existed become its own, so the
            # same link signs in again until it expires (sign_in_links).
            sign_in_links.bind_new_account(email)
        return jsonify({"redirect": redirect_to})
    twitter_id = pending.get("twitter_id")
    username = pending.get("username")
    user = User.query.filter_by(twitter_id=twitter_id).first()
    new_account = user is None
    if user is None:
        user = _create_x_user(twitter_id, username)
    session['next_url'] = next_url
    return jsonify({"redirect": _finish_x_sign_in(
        user, new_account, None, username)})


@auth_bp.route("/invite-choice/cancel", methods=["POST"])
def invite_choice_cancel():
    """Sign in differently (#439): forget the held sign-in. No account was
    made; the X sign-in's token is dropped so the next one asks X which
    account. The invite code stays in the browser for the right one. 404
    while referrals are off."""
    if not referrals.referrals_enabled():
        return jsonify({"error": "Not found"}), 404
    pending = _forget_held_choice()
    # The page the sign-in started on goes back with the answer, so the
    # next sign-in still returns to it (#704).
    held = pending.get("next_url") if isinstance(pending, dict) else None
    return jsonify({"ok": True,
                    "next_url": held if is_safe_redirect_url(held) else None})


def _sign_out_this_browser():
    """End this browser's sign-in, and what it kept for the account: the
    iPhone share sheet's tokens this sign-in asked for end too (A.171),
    also one made a moment before, whatever the app did with it."""
    from backend.utils import api_tokens, session_tokens
    if current_user.is_authenticated:
        api_tokens.revoke_sign_in_share_tokens(
            current_user.id, session_tokens.sign_in_id())
    session_tokens.drop_sign_in_id()
    logout_user()
    # Drop flask-dance's stored X token as well. Left in the session, the
    # next "Sign in with X" in this browser skipped X and went straight
    # back into the account that just signed out (shared devices).
    _drop_x_token()
    session.pop(X_CONNECT_SESSION_KEY, None)
    from backend.utils.prepared_accounts import drop_offer
    drop_offer()   # the X token went just above


@auth_bp.route("/logout")
@login_required
def logout():
    """Sign out in this browser only: the account's other sign-ins (another
    browser, the iPhone app) stay. Sign out everywhere ends them all."""
    if _loaded_into_a_page():
        return _not_opened_as_a_page()
    _sign_out_this_browser()
    flash("Logged out successfully", "success")
    frontend_url = current_app.config.get("FRONTEND_URL")
    # "Sign out and use the other account" on /confirm-email comes back to
    # the confirmation, which then asks for the right sign-in.
    next_url = request.args.get("next")
    if next_url and is_safe_redirect_url(next_url):
        return redirect(f"{frontend_url}{next_url}")
    return redirect(frontend_url)


@auth_bp.route("/sign-out-everywhere", methods=["POST"])
def sign_out_everywhere():
    """End every sign-in of the account (A.153): every browser, the iPhone
    app, and this browser too. The account's session token is replaced
    (utils/session_tokens), so every session and "stay signed in" cookie
    that carries the old one stops working at its next request; the
    iPhone share sheet's tokens, part of the app's sign-in, are revoked
    with it (A.171). The Chrome clipper's tokens are separate and stay.
    {"redirect": url}.

    A JSON POST from the Account page, as every action there; a signed-out
    request gets a 401, not flask-login's redirect to an X sign-in."""
    if not current_user.is_authenticated:
        return jsonify({"error": "Unauthorized"}), 401
    if not request.is_json:
        return jsonify({"error": "Expected a JSON request."}), 415
    from backend.utils import session_tokens
    user = current_user._get_current_object()
    session_tokens.rotate(user)
    _sign_out_this_browser()
    logger.info("User %s signed out everywhere", user.id)
    return jsonify({"redirect": current_app.config.get("FRONTEND_URL") or "/"})
