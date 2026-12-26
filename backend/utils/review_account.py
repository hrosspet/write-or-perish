"""The review account: the level "test" and its sign-in.

Peter, 2026-12-15: "We'd need to create a subscription level: test, that
has no AI usage and can't turn it on", and a review sign-in built into
Loore rather than a shared mailbox. A store's reviewer (the Chrome Web
Store now; Apple's and Google Play's later) signs in to one account that
is worth nothing and can cost nothing.

The level is ``User.plan == TEST_PLAN``. Only `flask review-account`
(backend/review_account_cli.py) sets or removes it: the admin's plan
editor offers only User.ALLOWED_PLANS and refuses to change a review
account's plan, a Stripe event never writes ``User.plan``
(utils/stripe_billing), and an admin can never hold it (the validators on
User.plan and User.is_admin refuse either order).

What the level does:

* The gate lets it in under every combination of PAYMENTS_ENABLED,
  FREE_PERIODS_ENABLED and COHORT_V1, without a subscription, a free
  period or a letter (subscriptions.access_state is "full", and
  refuse_not_let_in offers it nothing). The command makes it approved;
  the admin's Deactivate still stops it.
* No AI. ``privacy.account_allows_ai`` answers False for it, whatever
  ``default_ai_usage`` holds; every model, transcription, speech and
  embedding call already asks that function or its SQL form (a filter on
  ``default_ai_usage``), and the account keeps "none" there: the command
  stores it, the settings route refuses another value (settings_refusal)
  and every flush puts it back (_keep_closed). A second line:
  spend.user_is_capped holds it as capped once any cost is recorded for
  it (a ceiling of zero, review_account_spent).
* Because the way to sign in to it is known to strangers, it cannot
  change its username or email, connect X, delete itself or all its
  content, make anything public or shared, invite anyone, make an API
  token other than the clipper's (the clipper's one-click connect), send
  reports or ideas, subscribe, take a letter, fetch from the Community
  Archive, or import more than REVIEW_IMPORT_MAX_BYTES at once
  (REFUSED, IMPORT_ENDPOINTS, settings_refusal). Whatever it saves stays
  private: every flush sets privacy_level back to "private" on its rows
  and keeps its own defaults private (_keep_closed).
* It is left out of the admin's "New signup" email
  (approval.signup_notice_due).

Saving references (the clipper, Save a link, the share routes) works as
for anyone with External references on, which the command turns on.

The review sign-in (POST /auth/review-sign-in, routes/auth.py) takes the
account's username and the code `flask review-account set-code` printed
once. Only a salted slow hash of the code is stored (werkzeug's
generate_password_hash). Every failure gets one answer, and the hash
check runs against a dummy hash when there is nothing to check
(check_code). Attempts are counted per client (SIGN_IN_CLIENT_LIMITS),
in the counters utils/send_limits keeps. The route answers 404 while
REVIEW_SIGNIN_ENABLED is off.
"""
import logging
import secrets
from datetime import datetime

from flask import current_app, jsonify, redirect, request
from werkzeug.security import check_password_hash, generate_password_hash

log = logging.getLogger(__name__)

# The level's name in User.plan (User.TEST_PLAN).
TEST_PLAN = "test"

# ── Heuristics (named here, listed in the PR) ─────────────────────────────
# Random bytes in a review code: 24, which secrets.token_urlsafe writes as
# 32 characters (192 bits). It is copied from the store's notes, never
# typed from memory, so length costs nothing.
CODE_BYTES = 24
# Review sign-in attempts one client (an IPv4 address, or an IPv6 /64)
# may make: 10 in 15 minutes, 30 a day. A reviewer signs in once or twice
# per review, from one network; a second reviewer on the same network
# still has room. There is no limit per username: the code's 192 random
# bits are the protection, and a reviewer's sign-in never depends on what
# other clients did.
SIGN_IN_CLIENT_LIMITS = ((15 * 60, 10), (24 * 3600, 30))
# The largest request body an import route takes from a review account:
# 5 MB. A reviewer tries the clipper; a small export to try an import
# fits, a whole archive does not.
REVIEW_IMPORT_MAX_BYTES = 5 * 1024 * 1024
# The longest username and code the sign-in reads; longer input is cut
# here (a username is at most 64 characters, a code 32).
MAX_NAME_CHARS = 64
MAX_CODE_CHARS = 128

LIMIT_SCOPE = "review-sign-in"

# Where the review sign-in lands: References, where the Loore Clipper's
# clips arrive (Peter, 2026-12-17: after the review sign-in "navigate
# right to /references … So that the review of the chrome extension goes
# smoother"). The terms dialog opens over it as over any page. Every
# other sign-in keeps its own destination.
LANDING_PATH = "/references"

# ── Sentences (drafts; the session lead words them) ───────────────────────
REFUSED_CODE = "review_account"
_SENTENCES = {
    "ai_usage": ("This is a review account. It doesn't use AI, so its "
                 "Default AI usage stays None."),
    "identity": ("This is a review account. Its username and email can't "
                 "be changed."),
    "x": "This is a review account. It can't connect an X account.",
    "delete": ("This is a review account. It can't be deleted from here, "
               "and its content can't be deleted all at once."),
    "public": ("This is a review account. Everything in it stays "
               "private."),
    "invite": "This is a review account. It can't invite anyone.",
    "tokens": ("This is a review account. It can make no tokens of its "
               "own: connect the Loore Clipper from the extension "
               "instead."),
    "reports": ("This is a review account. It can't send reports or "
                "ideas from Loore."),
    "copies": ("This is a review account. It can't make a private copy of "
               "Loore."),
    "billing": "This is a review account. It can't subscribe.",
    "letter": "This is a review account. It can't take an invitation.",
    "free_period": "This is a review account. It has no free period.",
    "restore": ("This is a review account. Content removed from it can't "
                "be brought back from here."),
    "fetch": ("This is a review account. It can't fetch posts from the "
              "Community Archive."),
    "import": ("This is a review account. It imports files of up to "
               "{mb} MB at a time."),
}
SIGN_IN_FAILED = "That username and code don't match a review account."
SIGN_IN_WAIT = ("Too many attempts. Please wait a few minutes and try "
                "again.")
SIGN_IN_MISSING = "Enter the username and the code."


def is_test_account(user):
    """*user* is a review account (the level "test")."""
    return user is not None and getattr(user, "plan", None) == TEST_PLAN


def sentence(reason):
    text = _SENTENCES[reason]
    if reason == "import":
        text = text.format(mb=REVIEW_IMPORT_MAX_BYTES // (1024 * 1024))
    return text


def refused_response(reason, status=403):
    return jsonify({"error": sentence(reason), "code": REFUSED_CODE,
                    "reason": reason}), status


# ── What a review account may not do ──────────────────────────────────────
# Flask endpoints refused to a review account, with the methods (None:
# every method) and the sentence. Asked before the view runs
# (refuse_review_account_actions, the app's before_request). The tests
# check that every endpoint named here exists, and that every route that
# writes is either here, in IMPORT_ENDPOINTS, or in the test's list of
# routes left open with the reason (test_review_account.ALLOWED): a new
# route fails that test until it is decided for a review account.
REFUSED = {
    # Its username and email (the username: settings_refusal).
    "dashboard_bp.request_email_change": (None, "identity"),
    "dashboard_bp.confirm_email_change": (None, "identity"),
    "dashboard_bp.remove_email": (None, "identity"),
    # X: Connect X, the bookmarks connection and its sync.
    "auth_bp.x_connect": (None, "x"),
    "dashboard_bp.disconnect_x": (None, "x"),
    "external_bp.twitter_connect": (None, "x"),
    "external_bp.twitter_callback": (None, "x"),
    "external_bp.twitter_sync": (None, "x"),
    # Deleting itself, or all its content.
    "account_deletion_bp.request_account_deletion": (None, "delete"),
    "account_deletion_bp.confirm_account_deletion": (None, "delete"),
    "account_data_bp.request_data_deletion": (None, "delete"),
    "cohort_invitation_bp.delete_account_at_once": (None, "delete"),
    # The admin's "Purge data" empties it between reviews: the next
    # reviewer does not bring the content back.
    "account_data_bp.restore_data": (None, "restore"),
    # Sharing: a share link, its changes, publishing, a proposal saved as
    # one. Listing, revoking and deleting shares stay open.
    "share.create_share": (None, "public"),
    "share.update_share": (None, "public"),
    "share.publish_share": (None, "public"),
    "share.save_proposal": (None, "public"),
    # A page for somebody outside Loore, and meeting another account
    # (introductions).
    "introductions_bp.make_page": (None, "public"),
    "introductions_bp.ask": (None, "public"),
    "introductions_bp.answer": (None, "public"),
    # One of its intentions, on its public page.
    "intentions_bp.publish": (None, "public"),
    "share.give_share": (None, "public"),
    # Loore's look for something to give reads a person's writing on their
    # costs; what it found becomes a share draft.
    "share_suggestions.start_look": (None, "public"),
    "share_suggestions.save_text": (None, "public"),
    "share_suggestions.keep": (None, "public"),
    # Your year is written by a model, and so is the session after it.
    "year.start": (None, "ai_usage"),
    "year.start_session": (None, "ai_usage"),
    # Inviting anyone.
    "referrals_bp.make_invite": (None, "invite"),
    # API tokens other than the clipper's one-click connect
    # (external_bp.clipper_connect and clipper_exchange stay open).
    "external_bp.create_token": (None, "tokens"),
    "external_bp.share_token": (("POST",), "tokens"),
    # Issues on GitHub, and feedback to the team.
    "github.create_issue": (None, "reports"),
    "feedback.submit": (None, "reports"),
    # A word on a fix goes to GitHub too, and a copy of Loore is a server
    # of its own. (It files no requests, so it has nothing to try; erasing
    # stays open.)
    "fix_requests_bp.answer": (None, "reports"),
    "fix_requests_bp.make_copy": (None, "copies"),
    "fix_requests_bp.copy_ticket": (None, "copies"),
    # Subscribing.
    "billing_bp.start_checkout": (None, "billing"),
    "billing_bp.open_portal": (None, "billing"),
    "billing_bp.sync": (None, "billing"),
    # First letters: a claim would give it a free period; its first
    # reflection is a letter's.
    "cohort_bp.claim": (None, "letter"),
    "cohort_bp.start_reflection": (None, "letter"),
    # A free period, and the uninvited sign-up's first reflection.
    "free_period_bp.start_free_period": (None, "free_period"),
    "free_period_bp.open_signup_reflection": (None, "free_period"),
    # Another account's posts, fetched into this one.
    "external_bp.fetch_community_archive_route": (None, "fetch"),
    # Its own tweets from the Community Archive (A.184): a fetch from the
    # archive too, and the confirm imports only what that fetch read.
    "import_bp.analyze_own_community_archive": (None, "fetch"),
    "import_bp.confirm_own_community_archive": (None, "fetch"),
    # A page of its own on Home, which a model writes (OWN_HOME_V1).
    "own_home.ask_for_page": (None, "ai_usage"),
}

# Import routes: a review account's request body may be at most
# REVIEW_IMPORT_MAX_BYTES, and must say its length.
IMPORT_ENDPOINTS = frozenset({
    "import_bp.analyze_import",
    "import_bp.confirm_import",
    "import_bp.analyze_twitter_import",
    "import_bp.confirm_twitter_import",
    "import_bp.analyze_claude_import",
    "import_bp.confirm_claude_import",
    "import_bp.analyze_chatgpt_import",
    "import_bp.confirm_chatgpt_import",
    "external_bp.import_bookmarks_json",
})


def refusal_for_request(req):
    """Why the request *req* is refused to a review account, or None."""
    entry = REFUSED.get(req.endpoint)
    if entry is not None:
        methods, reason = entry
        if methods is None or req.method in methods:
            return reason
    if req.endpoint in IMPORT_ENDPOINTS and req.method == "POST":
        size = req.content_length
        if size is None or size > REVIEW_IMPORT_MAX_BYTES:
            return "import"
    return None


def refuse_review_account_actions():
    """The app's before_request: a review account's request that REFUSED
    or the import size names gets the sentence (403), before the view
    runs. Connect X, a browser's page, goes back to the Account page.
    Nothing for any other account."""
    from flask_login import current_user
    if not current_user.is_authenticated or not is_test_account(
            current_user):
        return None
    reason = refusal_for_request(request)
    if reason is None:
        return None
    log.info("Review account %s refused: %s %s", current_user.id,
             request.method, request.endpoint)
    if not request.path.startswith("/api"):
        frontend_url = current_app.config.get("FRONTEND_URL", "")
        return redirect(f"{frontend_url}/account?x_login={REFUSED_CODE}#x")
    return refused_response(reason)


def settings_refusal(user, data):
    """For PUT /api/dashboard/user: the reason a review account may not
    save *data*, or None. A value equal to what the account holds is no
    change and passes (a client may send the whole form)."""
    if not is_test_account(user) or not isinstance(data, dict):
        return None
    name = data.get("username")
    if isinstance(name, str) and name.strip() \
            and name.strip() != user.username:
        return "identity"
    if data.get("public_sharing_enabled"):
        return "public"
    if "default_privacy_level" in data \
            and data["default_privacy_level"] != "private":
        return "public"
    if "default_ai_usage" in data and data["default_ai_usage"] != "none":
        return "ai_usage"
    return None


def review_account_spent(user):
    """The ceiling of zero (the second line): a review account counts as
    capped once any cost is recorded for it. One probe of the indexed
    user_id."""
    from backend.extensions import db
    from backend.models import APICostLog
    return db.session.query(APICostLog.id).filter(
        APICostLog.user_id == user.id).first() is not None


# ── Every flush: private, and no AI ───────────────────────────────────────

def _owner_id(obj):
    return getattr(obj, "human_owner_id", None) or getattr(
        obj, "user_id", None)


def _keep_closed(session, flush_context, instances):
    """Before every flush: a review account's rows that carry a
    privacy_level (entries, drafts, profile versions, the to-do list,
    artifacts) are private, whatever a route set; and the account itself
    keeps Default AI usage None, a private default and its public page
    off. The rows' owner is looked up only for a row that is not private
    (rare), from the session's identity map when it is there."""
    from backend.models import User
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, User):
            _close_account(obj)
            continue
        level = getattr(obj, "privacy_level", None)
        if isinstance(level, str) and level != "private":
            _close_row(session, obj, User)


def _close_account(user):
    if not is_test_account(user):
        return
    if user.default_ai_usage != "none":
        user.default_ai_usage = "none"
    if user.default_privacy_level != "private":
        user.default_privacy_level = "private"
    if user.public_sharing_enabled:
        user.public_sharing_enabled = False


def _close_row(session, obj, user_model):
    owner_id = _owner_id(obj)
    if owner_id is None:
        return
    with session.no_autoflush:
        if not is_test_account(session.get(user_model, owner_id)):
            return
        # An entry's text crosses the encryption boundary with its
        # privacy (Node.set_privacy_level): it is encrypted again.
        if hasattr(obj, "set_privacy_level"):
            obj.set_privacy_level("private")
        else:
            obj.privacy_level = "private"


_installed = False


def install():
    """Called once from backend.models, after the models exist."""
    global _installed
    if _installed:
        return
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    event.listen(Session, "before_flush", _keep_closed)
    _installed = True


# ── The review sign-in ────────────────────────────────────────────────────

def sign_in_enabled(config=None):
    cfg = config if config is not None else current_app.config
    return bool(cfg.get("REVIEW_SIGNIN_ENABLED"))


def new_code():
    """A new review code (shown once by the command, never stored)."""
    return secrets.token_urlsafe(CODE_BYTES)


def hash_code(code):
    return generate_password_hash(code)


_dummy_hash = None


def _dummy():
    """A hash of a random code nobody knows, made like a real one: the
    check against it takes the time a real check takes."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = generate_password_hash(new_code())
    return _dummy_hash


def may_sign_in(user):
    """*user* is an account the review sign-in may open: a review
    account with a code, not an admin, approved, not being deleted."""
    return (is_test_account(user) and not user.is_admin
            and bool(user.review_code_hash) and user.approved
            and user.deleted_at is None)


def find_account(username):
    """The account whose username is *username*, case-insensitively, or
    None."""
    from backend.extensions import db
    from backend.models import User
    if not username:
        return None
    return User.query.filter(
        db.func.lower(User.username) == username.lower()).first()


def check_code(user, code):
    """Whether *code* opens *user* (may_sign_in). The hash check runs in
    every case, against a dummy hash when there is no code to check, so
    that the answer takes the same time for every failure."""
    stored = user.review_code_hash if may_sign_in(user) else None
    matched = check_password_hash(stored or _dummy(), code or "")
    return bool(stored) and matched


def attempt_allowed(remote_addr):
    """Count this attempt for its client (every attempt counts, success
    or not); False when the client is over its limit."""
    from backend.utils import send_limits
    return send_limits.attempt_within(
        LIMIT_SCOPE, "client", send_limits.client_bucket(remote_addr),
        SIGN_IN_CLIENT_LIMITS)


# ── The command's work ────────────────────────────────────────────────────

def end_sign_ins(user):
    """End every sign-in of *user* (every browser and app session, and
    every API token, the clipper's included). Does not commit."""
    from backend.extensions import db
    from backend.models import ApiToken
    from backend.utils.session_tokens import rotate
    rotate(user, commit=False)
    db.session.query(ApiToken).filter(
        ApiToken.user_id == user.id, ApiToken.revoked_at.is_(None)).update(
        {ApiToken.revoked_at: datetime.utcnow()}, synchronize_session=False)


def set_code(user):
    """A new code for the review account *user*: its hash is stored, the
    sign-ins made with an earlier code end. Commits. Returns the code,
    which exists nowhere else."""
    from backend.extensions import db
    if not is_test_account(user):
        raise ValueError("not a review account")
    code = new_code()
    user.review_code_hash = hash_code(code)
    user.review_code_set_at = datetime.utcnow()
    end_sign_ins(user)
    db.session.commit()
    return code


def clear_code(user):
    """The review account *user* no longer signs in with a code, and its
    sign-ins end. Commits."""
    from backend.extensions import db
    user.review_code_hash = None
    user.review_code_set_at = None
    end_sign_ins(user)
    db.session.commit()


def has_content(user):
    """Whether *user* has anything of its own: entries (its own or replies
    written for it), drafts, profile versions, to-do lists, artifacts or
    saved references."""
    from sqlalchemy import or_
    from backend.extensions import db
    from backend.models import (
        Draft, ExternalItem, Node, UserArtifact, UserProfile, UserTodo)
    if db.session.query(Node.id).filter(or_(
            Node.user_id == user.id,
            Node.human_owner_id == user.id)).first() is not None:
        return True
    for model in (Draft, UserProfile, UserTodo, UserArtifact, ExternalItem):
        if db.session.query(model.id).filter(
                model.user_id == user.id).first() is not None:
            return True
    return False
