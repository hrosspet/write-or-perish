"""Connect the Chrome clipper with one press (A.175).

Before this, connecting the extension took three steps: turn on External
references under Account, create a token on the Import page (now on References), and paste it
into the extension's Options. Connect gives the extension the same kind
of token (scope ``external:write``: add a page, check the connection)
without copying anything:

1. The extension makes a random secret, the verifier, and keeps it. Its
   S256 hash (RFC 7636, as in the X sign-in) is the challenge.
2. It opens /clipper/connect in a tab and, with the loore.org host
   permission it already has, puts the challenge into that page.
3. The signed-in person reads what connecting does and presses the
   button. The page asks for a code (``issue_code``): one-time, bound to
   the challenge, valid for CODE_SECONDS. External references are turned
   on only when the button that says so is pressed.
4. The page hands the code to the extension's script in the same page
   (``window.postMessage`` to its own window, never a URL). The extension
   sends the code and the verifier to POST /api/external/clipper/exchange
   (``take_code``) and gets the token in that answer.

Why nobody else gets a token this way:
- The code is shown only to the page in the browser where the person
  pressed. A web page cannot read another site's page, and nothing puts
  the code in an address, the history or a log.
- The code alone is useless: the exchange also needs the verifier, which
  never leaves the extension that started. Its first use spends the code,
  right or wrong, and it expires after CODE_SECONDS.
- A link to /clipper/connect sent to someone carries no challenge (the
  extension puts it into the page; a challenge in the address is not
  read), so the page offers nothing to press. The page names the account
  that will be connected and says to close it when the person did not
  just press Connect in the extension.
- The page refuses to show its button inside a frame.
- Only the code's sha256 is stored, as for sign-in links and tokens.
"""
import base64
import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta

from backend.extensions import db
from backend.utils.magic_link import hash_token

# ── Heuristics (named here, flagged in the PR) ────────────────────────────
# How long a code works. The page hands it to the extension at once and
# the extension trades it within a second; two minutes leaves room for a
# slow connection, and a code taken from the page later than that is
# worth nothing.
CODE_SECONDS = 120
# Codes one account may ask for: 10 an hour. One person connects one
# browser, perhaps again after a failure or in a second browser.
CONNECT_LIMITS = ((3600, 10),)
# Exchanges one client (network address, an IPv6 /64) may try: 60 in 15
# minutes, 200 a day, the numbers a client gets for sign-in emails
# (send_limits.CLIENT_PER_15_MIN, CLIENT_PER_DAY) for the same reason: a
# workshop on one network connects its browsers together. A code has 256
# random bits, so guessing is hopeless at any rate; the limit only keeps a
# script from making the server do the work.
EXCHANGE_LIMITS = ((15 * 60, 60), (24 * 3600, 200))

# The name the token gets in the References page's token list.
TOKEN_NAME = "Chrome clipper, connected {date}"

# 32 random bytes in base64url without padding: the code, and an S256
# challenge.
_B64URL_43 = re.compile(r"^[A-Za-z0-9_-]{43}$")
# RFC 7636: a verifier is 43 to 128 unreserved characters.
_VERIFIER = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


def valid_challenge(value):
    return isinstance(value, str) and bool(_B64URL_43.match(value))


def valid_verifier(value):
    return isinstance(value, str) and bool(_VERIFIER.match(value))


def well_formed(code, verifier):
    """Whether a code and a verifier have the shape the extension sends."""
    return (isinstance(code, str) and bool(_B64URL_43.match(code))
            and valid_verifier(verifier))


def challenge_of(verifier):
    """The S256 challenge of *verifier*: base64url(sha256), no padding."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def token_name(now):
    """"Chrome clipper, connected Dec 10, 2026" (the server's date, UTC),
    month first as every date in words (Peter, 2026-12-14)."""
    return TOKEN_NAME.format(date=f"{now:%b} {now.day}, {now.year}")


def issue_code(user, challenge, now=None):
    """Store a new code for *user* bound to *challenge* and return its
    plaintext, which is never stored. Expired codes are deleted on the
    way. The caller commits."""
    from backend.models import ClipperConnectCode
    now = now or datetime.utcnow()
    ClipperConnectCode.query.filter(
        ClipperConnectCode.expires_at < now).delete(synchronize_session=False)
    code = secrets.token_urlsafe(32)
    db.session.add(ClipperConnectCode(
        user_id=user.id, code_hash=hash_token(code), challenge=challenge,
        created_at=now, expires_at=now + timedelta(seconds=CODE_SECONDS)))
    return code


def take_code(code, verifier, now=None):
    """Spend *code* and return its row when it was unused, has not
    expired and *verifier* hashes to its challenge; None otherwise.

    Any well-formed try spends the code, so a code read by someone without
    the verifier is gone after their first try. Only one of two requests
    racing with the same code can mark it used (one UPDATE ... WHERE
    used_at IS NULL)."""
    from backend.models import ClipperConnectCode
    if not well_formed(code, verifier):
        return None
    now = now or datetime.utcnow()
    row = ClipperConnectCode.query.filter_by(
        code_hash=hash_token(code)).first()
    if row is None:
        return None
    spent = ClipperConnectCode.query.filter(
        ClipperConnectCode.id == row.id,
        ClipperConnectCode.used_at.is_(None),
    ).update({ClipperConnectCode.used_at: now}, synchronize_session=False)
    db.session.commit()
    if spent != 1 or row.expires_at < now:
        return None
    if not hmac.compare_digest(challenge_of(verifier), row.challenge):
        return None
    return row
