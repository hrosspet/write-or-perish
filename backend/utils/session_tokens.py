"""Sign-ins the account can end (A.153).

flask-login keeps who is signed in as what ``User.get_id`` returns: in the
session cookie (``_user_id``) and, for "stay signed in", in the remember
cookie (signed with SECRET_KEY). That was the account id alone, the same
value on every device for as long as the account existed, so nothing on
the server could end a sign-in before its cookie expired.

Now it is "<id>.<token>", the token being ``User.session_token`` (256
random bits per account). The user loader (``account_deletion
.session_user``) takes a sign-in only while its token is the account's
current one, compared in constant time. ``rotate`` replaces the token,
which ends every session and remember cookie of the account at once:

* Sign out everywhere (routes/auth.py);
* a confirmed email change (routes/dashboard.py): the browser that
  confirmed stays signed in;
* restoring a deleted account (utils/account_deletion.restore_account):
  the browser that restored it is signed in afresh.

Each of them also revokes the iPhone share sheet's tokens (A.171,
utils/api_tokens): they belong to the app's sign-in.

Signing out on one device ends only that device's sign-in: the token
stays.

Sign-ins from before the change carry the bare id. While
ACCEPT_BARE_SESSION_IDS is on (config.py) they keep working, and the
first request that carries one upgrades it: the session gets the new
value and the remember cookie is issued again with it
(``keep_cookies_current``). Nobody is signed out by the deploy. A bare
id carries no token to check, so once an account's sign-ins have been
ended (``User.sessions_ended_at``), bare ids of that account no longer
sign in.

Accounts get their token the first time a sign-in needs one
(``ensure_token``), with a conditional write, so two requests of the
same account at once agree on one token.

The token is kept as it is, not hashed: every sign-in of the account
carries it, so the server must be able to write it into a new one. The
cookies that carry it are signed with SECRET_KEY, so the token alone
signs nobody in.
"""
import hmac
import re
import secrets
from datetime import datetime

from flask import current_app, request, session
from flask_login import login_user
from flask_login.config import COOKIE_NAME
from flask_login.utils import decode_cookie

from backend.extensions import db

# Random bytes in a token (heuristic, A.153): 256 bits, 43 characters of
# URL-safe base64; far beyond guessing.
TOKEN_BYTES = 32

_ID = re.compile(r"[0-9]{1,18}")
_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,128}")


def new_token():
    return secrets.token_urlsafe(TOKEN_BYTES)


# ── One browser's (or the iPhone app's) own sign-in (A.171) ─────────────
# The account's token above is the same in every browser. What a single
# sign-in made for itself (the iPhone share sheet's tokens) is tied to a
# random id kept in that sign-in's session, with the account it belongs
# to: set when it signs in (``give_sign_in_id``, on flask-login's
# user_logged_in), or the first time it is needed by a sign-in from
# before. Signing out in that browser ends what is tied to it
# (routes/auth._sign_out_this_browser), and so does signing in to
# another account in the same session without signing out first.
SIGN_IN_ID_KEY = "_sign_in_id"
SIGN_IN_ACCOUNT_KEY = "_sign_in_account"


def give_sign_in_id(sender=None, user=None, **extra):
    """flask-login's user_logged_in: the new sign-in gets its id. A sign-in
    made again to the same account in the same session (as after Sign out
    everywhere's keep_this_browser) keeps it. A sign-in to another account
    in a session that still holds one (Sign in with X while signed in)
    ends what the earlier account's sign-in made for itself, and gets a
    new id."""
    account = getattr(user, "id", None)
    current = session.get(SIGN_IN_ID_KEY)
    if current and session.get(SIGN_IN_ACCOUNT_KEY) == account:
        return
    if current:
        from backend.utils.api_tokens import revoke_sign_in_share_tokens
        revoke_sign_in_share_tokens(session.get(SIGN_IN_ACCOUNT_KEY), current)
    session[SIGN_IN_ID_KEY] = new_token()
    session[SIGN_IN_ACCOUNT_KEY] = account


def sign_in_id(user=None):
    """This request's sign-in id; with *user*, the signed-in account, made
    now for a sign-in from before A.171 that has none. None otherwise."""
    value = session.get(SIGN_IN_ID_KEY)
    if not value and user is not None:
        value = session[SIGN_IN_ID_KEY] = new_token()
        session[SIGN_IN_ACCOUNT_KEY] = user.id
    return value or None


def drop_sign_in_id():
    session.pop(SIGN_IN_ID_KEY, None)
    session.pop(SIGN_IN_ACCOUNT_KEY, None)


def ensure_token(user):
    """The account's token, made now if it has none (written only where
    it is still empty, then read back: two requests at once get one
    token). Commits when it makes one."""
    if user.session_token:
        return user.session_token
    from backend.models import User
    User.query.filter(User.id == user.id, User.session_token.is_(None)).update(
        {User.session_token: new_token()}, synchronize_session=False)
    db.session.commit()
    db.session.expire(user, ["session_token"])
    return user.session_token


def session_id(user):
    """The value a sign-in of *user* carries: "<id>.<token>"."""
    return f"{user.id}.{ensure_token(user)}"


def parse(value):
    """(account id, token) from a session's or a remember cookie's value;
    token None for the bare id of a sign-in from before. None for
    anything else."""
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    head, dot, token = value.partition(".")
    if not _ID.fullmatch(head):
        return None
    if not dot:
        return int(head), None
    if not _TOKEN.fullmatch(token):
        return None
    return int(head), token


def bare_ids_accepted():
    return bool(current_app.config.get("ACCEPT_BARE_SESSION_IDS", True))


def token_matches(user, token):
    """Constant time, so the answer's timing says nothing about how much
    of a guess was right."""
    current = user.session_token
    if not current or not token:
        return False
    return hmac.compare_digest(current.encode(), token.encode())


def user_for(value):
    """The account a sign-in's value names, when it still signs in: its
    token is the account's. A bare id carries no token: it signs in while
    those are accepted and only until the account's sign-ins are first
    ended (``rotate``), so ending them ends the ones from before as well.
    None otherwise. Whether the account may sign in at all (deleted) is
    the loader's."""
    from backend.models import User
    parsed = parse(value)
    if parsed is None:
        return None
    user_id, token = parsed
    user = db.session.get(User, user_id)
    if user is None:
        return None
    if token is None:
        if bare_ids_accepted() and user.sessions_ended_at is None:
            return user
        return None
    return user if token_matches(user, token) else None


def keep_cookies_current(value, user):
    """After the loader took *value* for *user*, in a request: a session
    that carries a value from before (the bare id) gets the current one,
    and a remember cookie this browser holds for the account with another
    value than the current one is issued again (flask-login sets it after
    the request). Nothing is written when both are current."""
    current = session_id(user)
    if value != current and session.get("_user_id") == value:
        session["_user_id"] = current
    if session.get("_remember") == "clear":
        return   # this request signs out (logout_user)
    name = current_app.config.get("REMEMBER_COOKIE_NAME", COOKIE_NAME)
    cookie = request.cookies.get(name)
    if not cookie:
        return
    remembered = decode_cookie(cookie)
    if remembered is None or remembered == current:
        return
    parsed = parse(remembered)
    if parsed is not None and parsed[0] == user.id:
        session["_remember"] = "set"


def rotate(user, *, commit=True):
    """A new token for *user*: every session and remember cookie of the
    account stops working, this request's browser included, and those
    from before the change too (``sessions_ended_at``). The iPhone share
    sheet's tokens belong to the app's sign-in and end with it
    (utils/api_tokens, A.171); the Chrome clipper's tokens stay. ``commit``
    False leaves the write to the caller's transaction."""
    from backend.utils.api_tokens import revoke_share_tokens
    user.session_token = new_token()
    user.sessions_ended_at = datetime.utcnow()
    revoke_share_tokens(user.id)
    if commit:
        db.session.commit()


def keep_this_browser(user):
    """After ``rotate`` in this request: this browser stays signed in,
    with the new token, remembered as at any sign-in. Nothing when its
    sign-in is already the current one (no ``rotate`` happened)."""
    if session.get("_user_id") != session_id(user):
        login_user(user, remember=True)
