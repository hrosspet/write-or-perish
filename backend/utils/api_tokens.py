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
  references, so the check is made here, once, for every scope; a scope
  added later gets it too. A request made with the session is not
  checked: the web app offers its own ways to save a reference (the
  Import page's PDF card, for one) with the switch off.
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
KNOWN_SCOPES = (SCOPE_EXTERNAL_WRITE,)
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


def _bearer_from_request():
    header = request.headers.get("Authorization", "")
    if not header.lower().startswith("bearer "):
        return None
    token = header[7:].strip()
    return token or None


def resolve_api_token(plaintext, scope):
    """Return the active ApiToken row for ``plaintext`` with ``scope``,
    or None. Touches last_used_at at most every few minutes."""
    from backend.models import ApiToken
    if not plaintext or not plaintext.startswith(TOKEN_MARKER):
        return None
    row = ApiToken.query.filter_by(token_hash=hash_token(plaintext)).first()
    if row is None or row.revoked_at is not None or row.scope != scope:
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


def token_or_login_required(scope):
    """Decorator: authenticate via bearer token (with ``scope``) or the
    session. Sets ``g.api_user`` to the resolved user either way and
    ``g.api_token`` to the token row (None for session auth).

    A present-but-invalid bearer is a 401 even if a session exists: a
    client that sends a token means to be authenticated by it, and a
    silent fallback would hide a revoked token behind a logged-in tab.
    """
    def decorator(fn):
        # Marks the view, so a test can list every token-accepting route.
        fn.accepts_api_token = scope

        @wraps(fn)
        def wrapper(*args, **kwargs):
            bearer = _bearer_from_request()
            if bearer is not None:
                row = resolve_api_token(bearer, scope)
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
