"""Personal API tokens (#232): bearer auth for first-party clients that
can't use the browser session, e.g. the Chrome clipper.

Design:
- Plaintext ``loore_<43 url-safe chars>``; only sha256 stored (same
  helper the magic-link flow uses).
- Scoped. A route declares the scope it needs; a token with another
  scope is refused. The clipper's scope, ``external:write``, can add
  saved references and replace one saved before with a fuller copy of
  the same page. It cannot read entries or the text of references; what
  it gets back is what the extension shows: whether the page was new,
  the username and the number of clipped pages.
- ``token_or_login_required`` accepts a valid bearer token OR a normal
  session, so the same route serves the extension and the web app.
- A token works only while its account has "External references" on
  (Account page, User.external_content_enabled). With them off, every
  request made with a token gets REFERENCES_OFF_MESSAGE (code
  REFERENCES_OFF_CODE) and nothing is stored. Every token scope saves
  references, so the check is made here, once, for every scope: the
  iPhone share sheet's ``reference:save`` too. A request made with the
  session is not checked: the web app offers its own ways to save a
  reference (the References page's PDF card and Save a link) with the
  switch off.

The iPhone's share sheet (A.171) has a scope of its own, ``reference:save``:
the app asks for such a token while it is signed in (``issue_share_token``,
routes/external.py) and keeps it in a Keychain group the share extension
can read. It is accepted by the two save routes only (``/clip`` and
``/save-link``), and nowhere else: not even the clipper's status check,
which tells the username. It belongs to the app's sign-in: it ends when
that sign-in signs out (the row keeps the hash of the sign-in's id,
``revoke_sign_in_share_tokens``; the app also ends its own), with Sign out
everywhere (``revoke_share_tokens``, called by utils/session_tokens
.rotate), after SHARE_TOKEN_LIFETIME, and when the account has more than
MAX_SHARE_TOKENS (the oldest goes). Like any token it is refused while
the account is not approved, deleted, or not let in, and while its
External references are off (403 ``external_references_off``; the share
sheet shows that sentence and keeps the token).
"""
import secrets
from datetime import datetime, timedelta
from functools import wraps

from flask import g, jsonify, request
from flask_login import current_user

from backend.extensions import db
from backend.utils.magic_link import hash_token

TOKEN_MARKER = "loore_"
SCOPE_EXTERNAL_WRITE = "external:write"
# The iPhone share sheet's token: saves a reference, nothing else (A.171).
SCOPE_SAVE_REFERENCE = "reference:save"
KNOWN_SCOPES = (SCOPE_EXTERNAL_WRITE, SCOPE_SAVE_REFERENCE)
SHARE_TOKEN_NAME = "iPhone share sheet"
# How long a share-sheet token works after it is made (heuristic, A.171):
# as long as the app's sign-in it comes from (REMEMBER_COOKIE_DURATION,
# 30 days). The app asks for one right after signing in, so both end
# together; the next sign-in brings a new one.
SHARE_TOKEN_LIFETIME = timedelta(days=30)
# Share-sheet tokens one account may hold at once (heuristic, A.171): one
# per iPhone signed in, with room for a phone that was erased or a sign-out
# that could not reach Loore. Making one more ends the oldest.
MAX_SHARE_TOKENS = 5
# last_used_at is a coarse "is this token still in use" signal for the
# token list; a write per request would be pure churn during a clipping
# session.
LAST_USED_WRITE_INTERVAL = timedelta(minutes=5)
# The answer to a request made with a token while the account has
# "External references" off. The code is the one the clipper's Connect
# routes give for the same setting; the extension shows its own copy of
# these words for it.
REFERENCES_OFF_CODE = "external_references_off"
REFERENCES_OFF_MESSAGE = (
    "External references are switched off in your Loore account. Turn "
    "them on in Account to save pages.")


def generate_api_token():
    """Return (plaintext, prefix). Prefix identifies the token in lists."""
    plaintext = TOKEN_MARKER + secrets.token_urlsafe(32)
    return plaintext, plaintext[len(TOKEN_MARKER):len(TOKEN_MARKER) + 8]


def share_token_expired(row, now=None):
    """Whether a share-sheet token has outlived SHARE_TOKEN_LIFETIME. Other
    scopes do not expire. A row without a time counts as expired."""
    if row.scope != SCOPE_SAVE_REFERENCE:
        return False
    if row.created_at is None:
        return True
    return (now or datetime.utcnow()) - row.created_at >= SHARE_TOKEN_LIFETIME


def issue_share_token(user, sign_in_id=None):
    """A new share-sheet token for *user*: (plaintext, row). Only its hash
    is stored, and the hash of *sign_in_id*, the sign-in that asked for it
    (utils/session_tokens), whose sign-out ends it. When the account then
    holds more than MAX_SHARE_TOKENS that work, the oldest are revoked.
    Commits."""
    from backend.models import ApiToken
    plaintext, prefix = generate_api_token()
    now = datetime.utcnow()
    row = ApiToken(user_id=user.id, name=SHARE_TOKEN_NAME, prefix=prefix,
                   token_hash=hash_token(plaintext),
                   scope=SCOPE_SAVE_REFERENCE, created_at=now,
                   session_hash=hash_token(sign_in_id) if sign_in_id else None)
    db.session.add(row)
    db.session.flush()
    live = ApiToken.query.filter(
        ApiToken.user_id == user.id,
        ApiToken.scope == SCOPE_SAVE_REFERENCE,
        ApiToken.revoked_at.is_(None),
        ApiToken.created_at > now - SHARE_TOKEN_LIFETIME,
    ).order_by(ApiToken.created_at.desc(), ApiToken.id.desc()).all()
    for old in live[MAX_SHARE_TOKENS:]:
        old.revoked_at = now
    db.session.commit()
    return plaintext, row


def revoke_share_token(user, plaintext):
    """Revoke the share-sheet token *plaintext* when it is *user*'s. True
    when one was revoked now. Commits only then."""
    from backend.models import ApiToken
    if not isinstance(plaintext, str) or not plaintext.startswith(
            TOKEN_MARKER):
        return False
    row = ApiToken.query.filter_by(
        token_hash=hash_token(plaintext), user_id=user.id,
        scope=SCOPE_SAVE_REFERENCE).first()
    if row is None or row.revoked_at is not None:
        return False
    row.revoked_at = datetime.utcnow()
    db.session.commit()
    return True


def revoke_sign_in_share_tokens(user_id, sign_in_id):
    """This sign-in signs out (routes/auth._sign_out_this_browser), or its
    session signs in to another account (session_tokens.give_sign_in_id):
    every share-sheet token it asked for ends, also one made a moment
    before, whatever the app did with it. Other sign-ins' tokens (another
    iPhone) and the clipper's stay. *user_id* None: whichever account
    the sign-in was. Commits when one was revoked; returns how many."""
    from backend.models import ApiToken
    if not sign_in_id:
        return 0
    query = ApiToken.query.filter(
        ApiToken.scope == SCOPE_SAVE_REFERENCE,
        ApiToken.session_hash == hash_token(sign_in_id),
        ApiToken.revoked_at.is_(None),
    )
    if user_id is not None:
        query = query.filter(ApiToken.user_id == user_id)
    count = query.update({ApiToken.revoked_at: datetime.utcnow()},
                         synchronize_session=False)
    if count:
        db.session.commit()
    return count


def revoke_share_tokens(user_id):
    """Revoke every share-sheet token of the account: its sign-ins were
    ended (utils/session_tokens.rotate). The clipper's tokens stay. Leaves
    the commit to the caller's transaction."""
    from backend.models import ApiToken
    ApiToken.query.filter(
        ApiToken.user_id == user_id,
        ApiToken.scope == SCOPE_SAVE_REFERENCE,
        ApiToken.revoked_at.is_(None),
    ).update({ApiToken.revoked_at: datetime.utcnow()},
             synchronize_session=False)


def _bearer_from_request():
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None


def resolve_api_token(plaintext, scopes):
    """Return the active ApiToken row for ``plaintext`` whose scope is
    ``scopes`` (one scope, or a tuple of the scopes the route takes), or
    None. A share-sheet token past its lifetime is not active. Touches
    last_used_at at most every few minutes."""
    from backend.models import ApiToken
    if isinstance(scopes, str):
        scopes = (scopes,)
    if not plaintext or not plaintext.startswith(TOKEN_MARKER):
        return None
    row = ApiToken.query.filter_by(token_hash=hash_token(plaintext)).first()
    if (row is None or row.revoked_at is not None
            or row.scope not in scopes or share_token_expired(row)):
        return None
    # The session path enforces approval in a before_request hook that
    # only sees flask-login users; the bearer path must enforce it here.
    user = row.user
    # counts_as_approved: `approved`, except an account the gate let in by
    # itself while payments were on, once they are off again (#697).
    # No separate look at `deactivated_at` (#782): Deactivate and Block
    # clear `approved`, so a deactivated account is refused above, and
    # Activate leaves the time stored (the terms question reads it), so
    # it must not refuse an account that is approved again.
    from backend.utils.approval import counts_as_approved
    if (user is None or not counts_as_approved(user)
            or user.deleted_at is not None):   # a deleted account (#269)
        return None
    now = datetime.utcnow()
    if (row.last_used_at is None
            or now - row.last_used_at > LAST_USED_WRITE_INTERVAL):
        row.last_used_at = now
        db.session.commit()
    return row


def refuse_references_off(user):
    """The 403 for a request made with a token of an account whose
    "External references" are off, else None."""
    if user is not None and user.external_content_enabled:
        return None
    return jsonify({"code": REFERENCES_OFF_CODE,
                    "error": REFERENCES_OFF_MESSAGE}), 403


def token_or_login_required(*scopes):
    """Decorator: authenticate via a bearer token with one of ``scopes``
    or the session. Sets ``g.api_user`` to the resolved user either way
    and ``g.api_token`` to the token row (None for session auth).
    A token of another scope is a 401 before anything else, so the
    references-off answer below never tells a route that does not take
    the token whether the token is valid.

    A present-but-invalid bearer is a 401 even if a session exists: a
    client that sends a token means to be authenticated by it, and a
    silent fallback would hide a revoked token behind a logged-in tab.
    """
    if not scopes or any(s not in KNOWN_SCOPES for s in scopes):
        raise ValueError(f"unknown token scope in {scopes!r}")

    def decorator(fn):
        # Marks the view, so a test can list every token-accepting route
        # and the scopes it takes.
        fn.accepts_api_token = tuple(scopes)

        @wraps(fn)
        def wrapper(*args, **kwargs):
            bearer = _bearer_from_request()
            if bearer is not None:
                row = resolve_api_token(bearer, scopes)
                if row is None:
                    return jsonify({"error": "invalid_token"}), 401
                # The session's before_request gate (#438) sees only
                # flask-login users: the same access rule for the
                # token's account.
                from backend.utils.subscriptions import refuse_not_let_in
                refused = refuse_not_let_in(row.user)
                if refused is not None:
                    return refused
                # Every scope saves references: none while the account
                # has them off. Nothing below runs, so nothing is stored.
                refused = refuse_references_off(row.user)
                if refused is not None:
                    return refused
                g.api_user = row.user
                g.api_token = row
                return fn(*args, **kwargs)
            if current_user.is_authenticated:
                g.api_user = current_user
                g.api_token = None
                return fn(*args, **kwargs)
            return jsonify({"error": "Unauthorized"}), 401
        return wrapper
    return decorator
