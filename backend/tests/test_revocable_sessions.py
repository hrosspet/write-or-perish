"""Sign-ins the account can end (A.153, backend/utils/session_tokens.py).

A sign-in carries "<id>.<token>" in the session and the remember cookie;
the user loader takes it only while the token is the account's. Sign-ins
from before carry the bare id: they keep working and are upgraded on
their next request, until ACCEPT_BARE_SESSION_IDS is turned off. Sign out
everywhere, a confirmed email change and restoring a deleted account
replace the token; signing out in one browser does not. API tokens are
not sign-ins and are untouched.

The real app (create_app), as deployed: its user loader is the one under
test. sqlite in memory; mail is captured below the senders. Flask-Login
caches the loaded user on `g`, which the fixture's app context keeps
between requests: every client below drops it first.
"""
import os
import re
import sys
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")
sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from flask_login.utils import decode_cookie, encode_cookie  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import ApiToken, User  # noqa: E402
import backend.models as _real_backend_models  # noqa: E402
from backend.utils import session_tokens, sign_in_links  # noqa: E402
from backend.utils.magic_link import hash_token  # noqa: E402

FRONTEND_URL = "https://loore.test"
REMEMBER = "remember_token"


def _affected(k):
    return (k == "flask_login" or k.startswith("backend.routes")
            or k == "backend.models")


def _swap_in_real_modules():
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]
    return saved


def _restore_modules(saved):
    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


def _seed():
    _db.session.add_all([
        User(username="alice", email="alice@example.com", approved=True),
        User(username="bob", email="bob@example.com", approved=True),
        User(username="xonly", twitter_id="123", approved=True),
        User(username="root", email="root@example.com", approved=True,
             is_admin=True),
    ])
    _db.session.commit()


@pytest.fixture
def app(monkeypatch):
    saved = _swap_in_real_modules()
    import backend.config as _config
    monkeypatch.setattr(_config.Config, "SQLALCHEMY_DATABASE_URI",
                        "sqlite:///:memory:")
    from backend import create_app
    app = create_app()
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:", (
        "the real-app tests must never touch a real database")
    app.config["TESTING"] = True
    app.config["FRONTEND_URL"] = FRONTEND_URL
    app.config["ACCEPT_BARE_SESSION_IDS"] = True
    import backend.utils.public_cache as public_cache
    monkeypatch.setattr(public_cache, "invalidate_for_user", lambda user: None)
    with app.app_context():
        _db.create_all()
        _seed()
        yield app
        _db.session.remove()
        _db.drop_all()
    _restore_modules(saved)


@pytest.fixture
def mails(monkeypatch):
    sent = []
    import backend.utils.email as email_mod
    monkeypatch.setattr(
        email_mod, "_deliver",
        lambda to, subject, text, html: sent.append(
            {"to": to, "subject": subject, "text": text}))
    return sent


def _user(name):
    _db.session.expire_all()
    return User.query.filter_by(username=name).first()


def _fresh(app):
    """A new browser. Flask-Login's `g` cache from the last request goes."""
    from flask import g
    g.pop("_login_user", None)
    return app.test_client()


def _with_session(app, value):
    """A browser whose session carries *value* as its sign-in."""
    c = _fresh(app)
    with c.session_transaction() as sess:
        sess["_user_id"] = value
        sess["_fresh"] = True
    return c


def _with_remember_cookie(app, value):
    """A browser that kept only the "stay signed in" cookie (the browser
    was closed, so its session cookie went)."""
    c = _fresh(app)
    c.set_cookie(REMEMBER, encode_cookie(value))
    return c


def _session_value(c):
    with c.session_transaction() as sess:
        return sess.get("_user_id")


def _remembered(c):
    cookie = c.get_cookie(REMEMBER)
    return decode_cookie(cookie.value) if cookie is not None else None


def _signed_in(c):
    """Whether *c* is signed in now: a sign-in-only route answers."""
    from flask import g
    g.pop("_login_user", None)
    return c.get("/api/account/data").status_code == 200


def _by_link(app, email, next_url=None, c=None):
    """Open a working sign-in link for *email* in *c* (default: a new
    browser). Returns (client, response)."""
    token = sign_in_links.make_link_token(email, next_url)
    c = c or _fresh(app)
    from flask import g
    g.pop("_login_user", None)
    return c, c.get(f"/auth/magic-link/verify?token={token}")


def _signed_in_by_link(app, name):
    c, r = _by_link(app, _user(name).email)
    assert r.status_code == 302
    assert r.headers["Location"] == f"{FRONTEND_URL}/dashboard"
    return c


def _current(name):
    u = _user(name)
    return f"{u.id}.{u.session_token}"


def _sign_out_everywhere(c):
    from flask import g
    g.pop("_login_user", None)
    return c.post("/auth/sign-out-everywhere", json={})


# ── The form a sign-in carries ──────────────────────────────────────────

class TestTheForm:
    def test_a_new_account_gets_a_token_when_it_is_made(self, app):
        u = User(username="newcomer", email="new@example.com")
        _db.session.add(u)
        _db.session.commit()
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", u.session_token)
        assert u.session_token != _user("alice").session_token

    def test_a_sign_in_carries_the_id_and_the_token(self, app):
        c = _signed_in_by_link(app, "alice")
        assert _session_value(c) == _current("alice")
        assert _remembered(c) == _current("alice")
        assert _signed_in(c)

    def test_the_new_form_signs_in_from_the_session(self, app):
        assert _signed_in(_with_session(app, _current("alice")))

    def test_the_new_form_signs_in_from_the_remember_cookie(self, app):
        c = _with_remember_cookie(app, _current("alice"))
        assert _signed_in(c)
        assert _session_value(c) == _current("alice")

    @pytest.mark.parametrize("value", [
        "", "alice", "1.", ".abc", "1.short", "1.has a space in it here",
        "1.tok.en-with-a-dot-inside-it", "-1", "1e3", "²", "1 ",
        "1." + "a" * 200, None, True, 1.5,
    ])
    def test_values_of_another_shape_are_nobody(self, app, value):
        assert session_tokens.parse(value) is None

    def test_users_compare_by_id_and_comparing_writes_nothing(self, app):
        """UserMixin compares users by get_id(), which now carries the
        token and may make one: User compares ids, as before."""
        u = _user("alice")
        u.session_token = None
        _db.session.commit()
        stale = User(id=u.id, username="x")     # not in the session
        assert u == stale and not (u != stale)
        assert u != _user("bob")
        assert len({u, u}) == 1
        assert _user("alice").session_token is None

    def test_parse_reads_both_forms(self, app):
        assert session_tokens.parse("7") == (7, None)
        assert session_tokens.parse(7) == (7, None)
        token = "A" * 43
        assert session_tokens.parse(f"7.{token}") == (7, token)


# ── Refused ─────────────────────────────────────────────────────────────

class TestRefused:
    def test_a_tampered_token_is_refused(self, app):
        u = _user("alice")
        flipped = ("B" if u.session_token[-1] != "B" else "C")
        c = _with_session(app, f"{u.id}.{u.session_token[:-1]}{flipped}")
        assert not _signed_in(c)

    def test_another_accounts_token_is_refused(self, app):
        c = _with_session(app, f"{_user('alice').id}."
                               f"{_user('bob').session_token}")
        assert not _signed_in(c)

    def test_a_tampered_remember_cookie_is_refused(self, app):
        u = _user("alice")
        c = _fresh(app)
        good = encode_cookie(f"{u.id}.{u.session_token}")
        payload, digest = good.rsplit("|", 1)
        c.set_cookie(REMEMBER, f"{u.id}.{'A' * 43}|{digest}")
        assert not _signed_in(c)

    def test_an_account_without_a_token_refuses_the_new_form(self, app):
        """A row from before the change has no token until a sign-in
        makes one: no "<id>.<anything>" matches it."""
        u = _user("alice")
        u.session_token = None
        _db.session.commit()
        assert not _signed_in(_with_session(app, f"{u.id}.{'A' * 43}"))
        assert _user("alice").session_token is None

    def test_the_token_is_compared_in_constant_time(self, app, monkeypatch):
        import hmac
        calls = []
        real = hmac.compare_digest

        def spy(a, b):
            calls.append((a, b))
            return real(a, b)
        monkeypatch.setattr(session_tokens.hmac, "compare_digest", spy)
        u = _user("alice")
        assert _signed_in(_with_session(app, f"{u.id}.{u.session_token}"))
        assert (u.session_token.encode(), u.session_token.encode()) in calls
        calls.clear()
        assert not _signed_in(_with_session(app, f"{u.id}.{'A' * 43}"))
        # (hmac.compare_digest is the module's: the cookie signatures are
        # checked with it too.)
        assert (u.session_token.encode(), b"A" * 43) in calls


# ── Sign-ins from before the change ─────────────────────────────────────

def _from_before(name):
    """An account as it is at the deploy: no token yet."""
    u = _user(name)
    u.session_token = None
    _db.session.commit()
    return u


class TestTheTransition:
    def test_a_bare_id_session_works_and_is_upgraded(self, app):
        u = _from_before("alice")
        c = _with_session(app, str(u.id))
        assert _signed_in(c)
        token = _user("alice").session_token
        assert token, "the first use made the account's token"
        assert _session_value(c) == f"{u.id}.{token}"
        # And the upgraded session goes on working.
        assert _signed_in(c)

    def test_a_bare_id_remember_cookie_works_and_is_issued_again(self, app):
        u = _from_before("alice")
        c = _with_remember_cookie(app, str(u.id))
        from flask import g
        g.pop("_login_user", None)
        r = c.get("/api/account/data")
        assert r.status_code == 200
        assert REMEMBER in "".join(r.headers.getlist("Set-Cookie"))
        current = _current("alice")
        assert _remembered(c) == current
        assert _session_value(c) == current
        # The browser closes (its session cookie goes); the new remember
        # cookie signs in on its own.
        c.delete_cookie("session")
        assert _signed_in(c)

    def test_both_cookies_from_before_are_both_upgraded(self, app):
        u = _from_before("alice")
        c = _with_session(app, str(u.id))
        c.set_cookie(REMEMBER, encode_cookie(str(u.id)))
        assert _signed_in(c)
        assert _session_value(c) == _current("alice")
        assert _remembered(c) == _current("alice")

    def test_a_current_sign_in_sets_no_cookie(self, app):
        c = _signed_in_by_link(app, "alice")
        from flask import g
        g.pop("_login_user", None)
        r = c.get("/api/account/data")
        assert r.status_code == 200
        assert not any(h.startswith(REMEMBER)
                       for h in r.headers.getlist("Set-Cookie"))

    def test_another_accounts_remember_cookie_is_left_alone(self, app):
        """Only a remember cookie of the signed-in account is issued
        again."""
        c = _with_session(app, _current("alice"))
        c.set_cookie(REMEMBER, encode_cookie(str(_user("bob").id)))
        assert _signed_in(c)
        assert _remembered(c) == str(_user("bob").id)

    def test_bare_ids_are_refused_once_switched_off(self, app):
        app.config["ACCEPT_BARE_SESSION_IDS"] = False
        u = _from_before("alice")
        assert not _signed_in(_with_session(app, str(u.id)))
        assert not _signed_in(_with_remember_cookie(app, str(u.id)))
        # The new form still works.
        c = _signed_in_by_link(app, "alice")
        assert _signed_in(c)

    def test_a_row_without_a_token_gets_one_at_sign_in(self, app):
        _from_before("alice")
        c = _signed_in_by_link(app, "alice")
        token = _user("alice").session_token
        assert token and _session_value(c) == f"{_user('alice').id}.{token}"

    def test_two_requests_at_once_agree_on_one_token(self, app):
        """ensure_token writes only where the token is still empty, then
        reads back: one that lost the race takes the winner's token."""
        u = _from_before("alice")
        assert u.session_token is None          # as this request read it
        User.query.filter_by(id=u.id).update(
            {"session_token": "W" * 43}, synchronize_session=False)
        # (the other request's write, committed in between)
        assert session_tokens.ensure_token(u) == "W" * 43
        assert _user("alice").session_token == "W" * 43


# ── Ending sign-ins ─────────────────────────────────────────────────────

class TestSignOutEverywhere:
    def test_it_ends_every_session_and_remember_cookie(self, app):
        laptop = _signed_in_by_link(app, "alice")
        phone = _signed_in_by_link(app, "alice")
        remembered = _with_remember_cookie(app, _current("alice"))
        bob = _signed_in_by_link(app, "bob")
        before = _user("alice").session_token

        r = _sign_out_everywhere(laptop)
        assert r.status_code == 200
        assert r.get_json() == {"redirect": FRONTEND_URL}
        assert _user("alice").session_token != before
        assert not _signed_in(laptop)
        assert _session_value(laptop) is None
        assert laptop.get_cookie(REMEMBER) is None   # cleared
        assert not _signed_in(phone)
        assert not _signed_in(remembered)
        # Other accounts are not touched.
        assert _signed_in(bob)
        # Signing in again works, with the new token.
        again = _signed_in_by_link(app, "alice")
        assert _signed_in(again)
        assert _session_value(again) == _current("alice")

    def test_sign_ins_from_before_end_too(self, app):
        """Upgraded or not: a bare id carries no token, so once the
        account's sign-ins were ended, no bare id of it signs in."""
        u = _from_before("alice")
        upgraded = _with_session(app, str(u.id))
        assert _signed_in(upgraded)
        not_yet = _with_remember_cookie(app, str(u.id))   # never used since
        other = _signed_in_by_link(app, "alice")
        assert _sign_out_everywhere(other).status_code == 200
        assert _user("alice").sessions_ended_at is not None
        assert not _signed_in(upgraded)
        assert not _signed_in(not_yet)
        assert not _signed_in(_with_session(app, str(u.id)))
        # Other accounts' bare ids still sign in during the transition.
        assert _signed_in(_with_session(app, str(_user("bob").id)))

    def test_api_tokens_are_untouched(self, app):
        u = _user("alice")
        u.external_content_enabled = True
        plaintext = "loore_" + "t" * 43
        _db.session.add(ApiToken(user_id=u.id, name="Chrome clipper",
                                 token_hash=hash_token(plaintext),
                                 prefix="tttttttt"))
        _db.session.commit()
        c = _signed_in_by_link(app, "alice")
        assert _sign_out_everywhere(c).status_code == 200
        r = _fresh(app).get("/api/external/clip/status", headers={
            "Authorization": f"Bearer {plaintext}"})
        assert r.status_code == 200, r.get_json()
        assert r.get_json()["username"] == "alice"

    def test_it_needs_a_sign_in(self, app):
        before = _user("alice").session_token
        r = _sign_out_everywhere(_fresh(app))
        assert r.status_code == 401
        assert _user("alice").session_token == before

    def test_it_needs_a_json_request(self, app):
        """A form another site could submit is not JSON."""
        c = _signed_in_by_link(app, "alice")
        before = _user("alice").session_token
        from flask import g
        g.pop("_login_user", None)
        r = c.post("/auth/sign-out-everywhere", data={"x": "1"})
        assert r.status_code == 415
        assert _user("alice").session_token == before
        assert _signed_in(c)

    def test_signing_out_in_one_browser_stays_there(self, app):
        laptop = _signed_in_by_link(app, "alice")
        phone = _signed_in_by_link(app, "alice")
        before = _user("alice").session_token
        from flask import g
        g.pop("_login_user", None)
        assert laptop.get("/auth/logout").status_code == 302
        assert not _signed_in(laptop)
        assert _signed_in(phone)
        assert _user("alice").session_token == before


def _email_change_token(mails):
    mail = [m for m in mails
            if m["subject"] == "Confirm your email for Loore"][-1]
    return re.search(r"/confirm-email\?token=(\S+)", mail["text"]).group(1)


def _change_email(c, address, mails):
    from flask import g
    g.pop("_login_user", None)
    assert c.post("/api/dashboard/email",
                  json={"email": address}).status_code == 200
    g.pop("_login_user", None)
    return c.post("/api/dashboard/email/confirm",
                  json={"token": _email_change_token(mails)})


class TestEmailChange:
    def test_a_changed_address_ends_the_other_sign_ins(self, app, mails):
        here = _signed_in_by_link(app, "alice")
        elsewhere = _signed_in_by_link(app, "alice")
        remembered = _with_remember_cookie(app, _current("alice"))
        before = _user("alice").session_token
        r = _change_email(here, "alice@new.example", mails)
        assert r.status_code == 200, r.get_json()
        assert _user("alice").email == "alice@new.example"
        assert _user("alice").session_token != before
        # The browser that confirmed stays signed in, remembered anew.
        assert _session_value(here) == _current("alice")
        assert _remembered(here) == _current("alice")
        assert _signed_in(here)
        assert not _signed_in(elsewhere)
        assert not _signed_in(remembered)
        # A sign-in from before the change (bare id) ends as well.
        assert not _signed_in(_with_session(app, str(_user("alice").id)))

    def test_a_first_address_ends_nothing(self, app, mails):
        """An account that signed in with X only adds an address: no
        address stopped signing in, so its other sign-ins stay."""
        here = _with_session(app, _current("xonly"))
        elsewhere = _with_session(app, _current("xonly"))
        before = _user("xonly").session_token
        r = _change_email(here, "x@new.example", mails)
        assert r.status_code == 200, r.get_json()
        assert _user("xonly").session_token == before
        assert _signed_in(here) and _signed_in(elsewhere)

    def test_a_refused_change_ends_nothing(self, app, mails):
        """The address was taken meanwhile: nothing changed, so no
        sign-in ends."""
        here = _signed_in_by_link(app, "alice")
        elsewhere = _signed_in_by_link(app, "alice")
        before = _user("alice").session_token
        from flask import g
        g.pop("_login_user", None)
        assert here.post("/api/dashboard/email", json={
            "email": "taken@example.com"}).status_code == 200
        token = _email_change_token(mails)
        _db.session.add(User(username="taker", email="taken@example.com"))
        _db.session.commit()
        g.pop("_login_user", None)
        r = here.post("/api/dashboard/email/confirm", json={"token": token})
        assert r.status_code == 409
        assert _user("alice").session_token == before
        assert _signed_in(here) and _signed_in(elsewhere)


class TestRestore:
    def test_restoring_a_deleted_account_ends_its_old_sign_ins(self, app):
        from backend.utils.account_deletion import schedule_account_deletion
        old = _signed_in_by_link(app, "alice")
        before = _user("alice").session_token
        schedule_account_deletion(_user("alice"),
                                  requested_by_id=_user("alice").id,
                                  source="self")
        assert not _signed_in(old)
        c, r = _by_link(app, "alice@example.com")
        assert r.headers["Location"] == f"{FRONTEND_URL}/account-restore"
        from flask import g
        g.pop("_login_user", None)
        r = c.post("/api/account/restore")
        assert r.status_code == 200, r.get_json()
        assert _user("alice").session_token != before
        assert _signed_in(c)
        assert _session_value(c) == _current("alice")
        assert not _signed_in(old)
        assert not _signed_in(_with_session(app, str(_user("alice").id)))

    def test_the_admins_undo_puts_the_sign_ins_back(self, app):
        """An admin's Undo restores the account as it was: the deletion
        ended its sign-ins only while it lasted."""
        from backend.utils.account_deletion import (
            schedule_account_deletion, undo_admin_deletion)
        old = _signed_in_by_link(app, "alice")
        job = schedule_account_deletion(_user("alice"),
                                        requested_by_id=_user("root").id,
                                        source="admin")
        assert not _signed_in(old)
        assert undo_admin_deletion(job.id, _user("root").id) is True
        assert _signed_in(old)
        assert _user("alice").sessions_ended_at is None

    def test_a_deleted_accounts_ended_sign_in_learns_nothing(self, app):
        """The 401 tells a sign-in of a deleted account until when it can
        be restored (#777), only while that sign-in is the account's."""
        from backend.utils.account_deletion import schedule_account_deletion
        current = _signed_in_by_link(app, "alice")
        ended = _with_session(app, f"{_user('alice').id}.{'E' * 43}")
        schedule_account_deletion(_user("alice"),
                                  requested_by_id=_user("alice").id,
                                  source="self")
        from flask import g
        g.pop("_login_user", None)
        r = current.get("/api/account/data")
        assert r.status_code == 401
        assert r.get_json()["code"] == "account_deleted"
        assert r.get_json()["restorable"] is True
        g.pop("_login_user", None)
        r = ended.get("/api/account/data")
        assert r.status_code == 401
        assert r.get_json() == {"error": "Unauthorized"}


# ── A sign-in link opened while another account is signed in ────────────

def _switch_question(c):
    from flask import g
    g.pop("_login_user", None)
    return c.get("/auth/magic-link/switch")


def _switch(c, **kw):
    from flask import g
    g.pop("_login_user", None)
    if not kw:
        kw = {"json": {}}
    return c.post("/auth/magic-link/switch", **kw)


def _account(c):
    """Which account *c* is signed in to now (username), or None."""
    from flask import g
    g.pop("_login_user", None)
    if c.get("/api/account/data").status_code != 200:
        return None
    user = session_tokens.user_for(_session_value(c))
    return user.username if user else None


class TestALinkWhileAnotherAccountIsSignedIn:
    def test_signed_out_the_link_signs_in_as_always(self, app):
        c, r = _by_link(app, "alice@example.com")
        assert r.headers["Location"] == f"{FRONTEND_URL}/dashboard"
        assert _account(c) == "alice"

    def test_the_same_account_signs_in_as_always(self, app):
        c = _signed_in_by_link(app, "alice")
        _, r = _by_link(app, "alice@example.com", "/node/5", c=c)
        assert r.headers["Location"] == f"{FRONTEND_URL}/node/5"
        assert _account(c) == "alice"

    def test_another_account_is_asked_first(self, app):
        c = _signed_in_by_link(app, "bob")
        _, r = _by_link(app, "alice@example.com", c=c)
        assert r.status_code == 302
        assert r.headers["Location"] == f"{FRONTEND_URL}/switch-account"
        assert _account(c) == "bob", "opening the link switched nothing"
        q = _switch_question(c)
        assert q.status_code == 200
        # The address the link carries, and who is signed in here; nothing
        # about the account behind the address.
        assert q.get_json() == {"signed_in_as": "bob",
                                "email": "alice@example.com"}

    def test_signing_in_instead_switches_and_keeps_the_destination(self, app):
        c = _signed_in_by_link(app, "bob")
        bob_elsewhere = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", "/node/5#reply-2", c=c)
        r = _switch(c)
        assert r.status_code == 200, r.get_json()
        assert r.get_json() == {"redirect": f"{FRONTEND_URL}/node/5#reply-2"}
        assert _account(c) == "alice"
        assert _remembered(c) == _current("alice")
        # Bob's other sign-ins are his: only this browser left his account.
        assert _account(bob_elsewhere) == "bob"
        # Answered once.
        assert _switch_question(c).status_code == 410

    def test_a_destination_outside_loore_is_dropped(self, app):
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", "//evil.example", c=c)
        r = _switch(c)
        assert r.get_json() == {"redirect": f"{FRONTEND_URL}/dashboard"}

    def test_staying_forgets_the_link(self, app):
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        from flask import g
        g.pop("_login_user", None)
        assert c.post("/auth/magic-link/switch/cancel",
                      json={}).get_json() == {"ok": True}
        assert _account(c) == "bob"
        assert _switch(c).status_code == 410
        assert _account(c) == "bob"

    def test_the_answer_must_be_json(self, app):
        """An HTML form (another site's) cannot send JSON."""
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        r = _switch(c, data={"x": "1"})
        assert r.status_code == 415
        assert _account(c) == "bob"

    def test_a_browser_that_did_not_open_the_link_finds_nothing(self, app):
        """The question lives in the session of the browser that opened
        the link: a request without it (a cross-site POST carries no
        SameSite=Lax cookie) has nothing to confirm."""
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        stranger = _signed_in_by_link(app, "root")
        assert _switch(stranger).status_code == 410
        assert _account(stranger) == "root"
        assert _switch(_fresh(app)).status_code == 410

    def test_the_question_expires_with_the_link_time(self, app):
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        with c.session_transaction() as sess:
            held = dict(sess["sign_in_switch"])
            held["at"] -= app.config["MAGIC_LINK_EXPIRY_SECONDS"] + 1
            sess["sign_in_switch"] = held
        assert _switch_question(c).status_code == 410
        assert _switch(c).status_code == 410
        assert _account(c) == "bob"

    def test_a_link_withdrawn_meanwhile_does_not_sign_in(self, app):
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        sign_in_links.withdraw_links("alice@example.com")
        _db.session.commit()
        r = _switch(c)
        assert r.status_code == 410
        assert "no longer works" in r.get_json()["error"]
        assert _account(c) == "bob", "still signed in where they were"

    def test_a_new_address_is_asked_about_too(self, app):
        c = _signed_in_by_link(app, "bob")
        _, r = _by_link(app, "newcomer@example.com", c=c)
        assert r.headers["Location"] == f"{FRONTEND_URL}/switch-account"
        assert User.query.filter_by(
            email="newcomer@example.com").first() is None
        r = _switch(c)
        assert r.status_code == 200, r.get_json()
        made = User.query.filter_by(email="newcomer@example.com").first()
        assert made is not None
        assert session_tokens.parse(_session_value(c))[0] == made.id
        # The address's link became the new account's (sign_in_links).
        from backend.models import SignInLink
        from backend.utils.send_limits import address_key
        links = SignInLink.query.filter_by(
            address_hash=address_key("newcomer@example.com")).all()
        assert links and {link.user_id for link in links} == {made.id}

    def test_a_refused_sign_in_is_refused_before_any_question(self, app):
        """A link that would make an account on the way to /confirm-email
        is refused as before (#260), with no question, and the browser
        stays signed in."""
        c = _signed_in_by_link(app, "bob")
        _, r = _by_link(app, "newcomer@example.com", "/confirm-email?token=x",
                        c=c)
        assert r.headers["Location"].startswith(
            f"{FRONTEND_URL}/login?error=confirm_needs_account")
        assert _switch_question(c).status_code == 410
        assert _account(c) == "bob"

    def test_a_deleted_accounts_link_goes_to_its_restore_question(self, app):
        """The restore question asks by itself and signs in only when
        answered, also with another account signed in here (#269)."""
        from backend.utils.account_deletion import schedule_account_deletion
        schedule_account_deletion(_user("alice"),
                                  requested_by_id=_user("alice").id,
                                  source="self")
        c = _signed_in_by_link(app, "bob")
        _, r = _by_link(app, "alice@example.com", c=c)
        assert r.headers["Location"] == f"{FRONTEND_URL}/account-restore"
        assert _account(c) == "bob"

    def test_a_new_sign_in_starting_forgets_the_question(self, app):
        c = _signed_in_by_link(app, "bob")
        _by_link(app, "alice@example.com", c=c)
        from flask import g
        g.pop("_login_user", None)
        assert c.post("/auth/magic-link/send",
                      json={"email": "bob@example.com"}).status_code == 200
        assert _switch_question(c).status_code == 410
