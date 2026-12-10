"""The iPhone share sheet's token (A.171, backend/utils/api_tokens.py).

The app, signed in, asks for a token of scope ``reference:save`` (POST
/api/external/share-token) and keeps it where its share extension can
read it. The token saves a reference through the two save routes (/clip
with the page's text from Safari, /save-link with a link) and does
nothing else: every other route of the app answers it as it answers a
request with no sign-in at all; it cannot read what it saved, ask for
another token, or reach the clipper's status check, which tells the
username.

It ends: when the app signs out (DELETE /api/external/share-token), with
Sign out everywhere (and so a confirmed email change and a restore,
which replace the account's session token), after 30 days, and when the
account holds more than five (the oldest). It is refused while the
account is blocked or deleted, and answered 402 while it is not let in,
as a session is. Asking for tokens is limited per account and hour.

The real app (create_app), sqlite in memory; outside pages come from the
fake web of test_save_link (no test connects outside).
"""
import os
import sys
from datetime import datetime, timedelta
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
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, ApiToken, ExternalItem, ExternalItemEmbedding, Node,
    READ_PICK_SOURCE, User,
)
import backend.models as _real_backend_models  # noqa: E402
from backend.tests.fake_redis import install as install_fake_redis  # noqa: E402
from backend.tests.test_save_link import (  # noqa: E402,F401
    ARTICLE, Resp, fake_dns, web,
)
from backend.utils import api_tokens, session_tokens  # noqa: E402
from backend.utils.magic_link import hash_token  # noqa: E402

FRONTEND_URL = "https://loore.test"
SAVE_ROUTES = {("POST", "/api/external/clip"),
               ("POST", "/api/external/save-link")}
PAGE = "https://news.example/essay"


def _affected(k):
    return (k == "flask_login" or k.startswith("backend.routes")
            or k == "backend.models")


def _stubbed_backend_modules():
    return {k: v for k, v in sys.modules.items()
            if k.startswith("backend.") and isinstance(v, MagicMock)}


def _seed():
    # External references on: a token saves only while they are (A.177,
    # api_tokens.refuse_references_off; test_external_references_off has
    # the share-sheet token refused with them off).
    _db.session.add_all([
        User(username="alice", email="alice@example.com", approved=True,
             accepted_terms_version="x", external_content_enabled=True),
        User(username="bob", email="bob@example.com", approved=True,
             accepted_terms_version="x", external_content_enabled=True),
        User(username="root", email="root@example.com", approved=True,
             accepted_terms_version="x", is_admin=True,
             external_content_enabled=True),
    ])
    _db.session.commit()


@pytest.fixture
def app(monkeypatch):
    stubs = _stubbed_backend_modules()
    for k in stubs:
        del sys.modules[k]
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]
    import backend.config as _config
    monkeypatch.setattr(_config.Config, "SQLALCHEMY_DATABASE_URI",
                        "sqlite:///:memory:")
    from backend import create_app
    app = create_app()
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:", (
        "the real-app tests must never touch a real database")
    app.config["TESTING"] = True
    app.config["FRONTEND_URL"] = FRONTEND_URL
    app.config["DEPLOY_ENV"] = "testing"
    import backend.utils.public_cache as public_cache
    monkeypatch.setattr(public_cache, "invalidate_for_user", lambda user: None)
    with app.app_context():
        _db.create_all()
        _seed()
        yield app
        _db.session.remove()
        _db.drop_all()
    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod
    sys.modules.update(stubs)


def _user(name):
    _db.session.expire_all()
    return User.query.filter_by(username=name).first()


def _fresh(app):
    """A new client. Flask-Login's `g` cache from the last request goes."""
    from flask import g
    g.pop("_login_user", None)
    return app.test_client()


def _signed_in(app, name):
    """The app signed in as *name*, as after a sign-in link."""
    c = _fresh(app)
    with c.session_transaction() as sess:
        sess["_user_id"] = session_tokens.session_id(_user(name))
        sess["_fresh"] = True
    return c


def _call(c, method, path, **kw):
    from flask import g
    g.pop("_login_user", None)
    return getattr(c, method.lower())(path, **kw)


def _issue(app, name="alice"):
    r = _call(_signed_in(app, name), "POST", "/api/external/share-token",
              json={})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _save_link(app, token, url=PAGE):
    return _call(_fresh(app), "POST", "/api/external/save-link",
                 headers=_bearer(token), json={"url": url})


def _clip(app, token, url="https://news.example/members-only"):
    return _call(_fresh(app), "POST", "/api/external/clip",
                 headers=_bearer(token),
                 json={"url": url, "title": "Members only",
                       "content": "The text the person saw, signed in."})


def _row(token):
    _db.session.expire_all()
    return ApiToken.query.filter_by(token_hash=hash_token(token)).first()


# ── Asking for one ──────────────────────────────────────────────────────

class TestIssue:
    def test_a_signed_in_app_gets_a_token_that_only_saves(self, app):
        before = datetime.utcnow()
        r = _call(_signed_in(app, "alice"), "POST",
                  "/api/external/share-token", json={})
        assert r.status_code == 201
        body = r.get_json()
        assert set(body) == {"token", "expires_at"}
        token = body["token"]
        assert token.startswith("loore_")
        row = _row(token)
        # Only the hash is kept.
        assert row.token_hash == hash_token(token) and token not in (
            row.token_hash, row.prefix, row.name)
        assert row.scope == api_tokens.SCOPE_SAVE_REFERENCE
        assert row.user_id == _user("alice").id
        assert row.name == "iPhone share sheet"
        # It lasts as long as an app sign-in.
        expires = datetime.fromisoformat(body["expires_at"].replace(
            "Z", "+00:00")).replace(tzinfo=None)
        assert timedelta(days=30) - timedelta(seconds=5) <= (
            expires - before) <= timedelta(days=30, seconds=5)

    def test_it_needs_a_session(self, app):
        r = _call(_fresh(app), "POST", "/api/external/share-token", json={})
        assert r.status_code == 401
        assert ApiToken.query.count() == 0

    def test_no_token_can_ask_for_another(self, app):
        token = _issue(app)
        clipper = _clipper_token("alice")
        for held in (token, clipper):
            r = _call(_fresh(app), "POST", "/api/external/share-token",
                      headers=_bearer(held), json={})
            assert r.status_code == 401
        assert ApiToken.query.count() == 2

    def test_it_needs_a_json_request(self, app):
        """A form another site could submit is not JSON."""
        r = _call(_signed_in(app, "alice"), "POST",
                  "/api/external/share-token", data={"x": "1"})
        assert r.status_code == 415
        assert ApiToken.query.count() == 0

    def test_an_account_waiting_for_approval_gets_none(self, app):
        u = _user("bob")
        u.approved = False
        _db.session.commit()
        r = _call(_signed_in(app, "bob"), "POST",
                  "/api/external/share-token", json={})
        assert r.status_code == 403
        assert ApiToken.query.count() == 0

    def test_the_external_content_switch_is_not_needed(self, app):
        """Asking for the token needs no switch. Saving with it does: with
        External references off every token is refused (A.177; the share
        sheet's case is in test_external_references_off)."""
        _user("alice").external_content_enabled = False
        _db.session.commit()
        assert _issue(app)

    def test_more_than_five_end_the_oldest(self, app):
        tokens = [_issue(app) for _ in range(6)]
        assert _row(tokens[0]).revoked_at is not None
        assert all(_row(t).revoked_at is None for t in tokens[1:])
        # Another account's tokens are not counted.
        bobs = _issue(app, "bob")
        assert _row(bobs).revoked_at is None
        assert all(_row(t).revoked_at is None for t in tokens[1:])

    def test_asking_is_limited_per_hour(self, app, monkeypatch):
        fake = install_fake_redis(monkeypatch)
        from backend.routes.external import SHARE_TOKENS_PER_HOUR
        for _ in range(SHARE_TOKENS_PER_HOUR):
            _issue(app)
        r = _call(_signed_in(app, "alice"), "POST",
                  "/api/external/share-token", json={})
        assert r.status_code == 429
        assert r.get_json()["code"] == "too_many_share_tokens"
        # Another account is not limited by it; an hour later it asks again.
        assert _issue(app, "bob")
        fake.advance(3601)
        assert _issue(app)

    def test_the_shipped_limits(self):
        """Named heuristics (A.171): a change here is a decision."""
        from backend.routes.external import SHARE_TOKENS_PER_HOUR
        assert api_tokens.SHARE_TOKEN_LIFETIME == timedelta(days=30)
        assert api_tokens.MAX_SHARE_TOKENS == 5
        assert SHARE_TOKENS_PER_HOUR == 10

    def test_the_clipper_card_lists_and_counts_only_clipper_tokens(self, app):
        u = _user("alice")
        u.external_content_enabled = True
        _db.session.commit()
        for _ in range(5):
            _issue(app)
        c = _signed_in(app, "alice")
        assert _call(c, "GET", "/api/external/tokens").get_json() == {
            "tokens": []}
        for _ in range(10):
            assert _call(c, "POST", "/api/external/tokens",
                         json={}).status_code == 201
        assert _call(c, "POST", "/api/external/tokens",
                     json={}).status_code == 400


# ── Saving with it ──────────────────────────────────────────────────────

class TestSaving:
    def test_it_saves_a_link_and_reads_back_nothing(self, app, web):
        web.pages[PAGE] = Resp(200, ARTICLE)
        token = _issue(app)
        r = _save_link(app, token)
        assert r.status_code == 201, r.get_json()
        # What a token gets: no id, no stored title, no reference.
        assert r.get_json() == {"created": True, "source": "web_clip",
                                "truncated": False, "text_missing": False}
        item = ExternalItem.query.one()
        assert item.user_id == _user("alice").id
        assert item.title == "The essay's title"
        # Stored as the References page's field stores it: a page is
        # assessed, not vouched public; nothing reached a model.
        assert item.public_source is False
        assert ExternalItemEmbedding.query.count() == 0
        assert APICostLog.query.count() == 0
        assert _row(token).last_used_at is not None
        # Saving again answers as saved before.
        again = _save_link(app, token)
        assert again.status_code == 200
        assert again.get_json()["created"] is False

    def test_it_saves_the_page_safari_sends(self, app, web):
        token = _issue(app)
        r = _clip(app, token)
        assert r.status_code == 201, r.get_json()
        assert r.get_json() == {"created": True, "source": "web_clip",
                                "truncated": False}
        item = ExternalItem.query.one()
        assert item.get_content() == "The text the person saw, signed in."
        assert item.title == "Members only"
        assert item.public_source is False
        # Loore did not open the page itself.
        assert web.requests == []

    def test_it_cannot_read_what_it_saved(self, app, web):
        token = _issue(app)
        assert _clip(app, token).status_code == 201
        item = ExternalItem.query.one()
        for method, path in (("GET", "/api/external/items"),
                             ("GET", f"/api/external/items/{item.id}")):
            r = _call(_fresh(app), method, path, headers=_bearer(token))
            assert r.status_code == 401, path
            assert b"members-only" not in r.data

    def test_it_is_not_a_clipper_token(self, app):
        """The clipper's status check tells the username and counts: not
        for the share sheet."""
        token = _issue(app)
        r = _call(_fresh(app), "GET", "/api/external/clip/status",
                  headers=_bearer(token))
        assert r.status_code == 401
        assert r.get_json() == {"error": "invalid_token"}

    def test_the_save_routes_still_take_a_session_and_the_clipper(self, app):
        u = _user("alice")
        u.external_content_enabled = True
        _db.session.commit()
        clipper = _clipper_token("alice")
        r = _call(_fresh(app), "POST", "/api/external/clip",
                  headers=_bearer(clipper),
                  json={"url": "https://e.example/a", "content": "A."})
        assert r.status_code == 201
        r = _call(_signed_in(app, "alice"), "POST", "/api/external/clip",
                  json={"url": "https://e.example/b", "content": "B."})
        assert r.status_code == 201


def _clipper_token(name):
    plaintext, prefix = api_tokens.generate_api_token()
    _db.session.add(ApiToken(user_id=_user(name).id, name="Chrome clipper",
                             prefix=prefix, token_hash=hash_token(plaintext),
                             scope=api_tokens.SCOPE_EXTERNAL_WRITE))
    _db.session.commit()
    return plaintext


# ── Nothing else ────────────────────────────────────────────────────────

def _routes(app):
    """(method, rule, a URL for it) for every /api and /media route. The
    others are the pages and the sign-in steps, which read no bearer
    (/auth/sign-out-everywhere is in the representative list below)."""
    adapter = app.url_map.bind("localhost")
    out = []
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith(("/api", "/media")):
            continue
        values = {}
        for arg, conv in rule._converters.items():
            values[arg] = (999999 if type(conv).__name__ == "IntegerConverter"
                           else "nothing-here")
        for method in sorted(rule.methods - {"HEAD", "OPTIONS"}):
            out.append((method, rule.rule,
                        adapter.build(rule.endpoint, values, method=method)))
    return out


class TestNothingElse:
    def test_only_the_two_save_routes_take_it(self, app):
        taking = {(m, r.rule) for r in app.url_map.iter_rules()
                  for m in r.methods - {"HEAD", "OPTIONS"}
                  if api_tokens.SCOPE_SAVE_REFERENCE in (getattr(
                      app.view_functions[r.endpoint], "accepts_api_token",
                      None) or ())}
        assert taking == SAVE_ROUTES

    def test_a_bearer_never_signs_anyone_in(self, app):
        """Only token_or_login_required reads a bearer: flask-login has no
        loader that would turn one into a signed-in user."""
        manager = app.login_manager
        assert getattr(manager, "_request_callback", None) is None
        assert getattr(manager, "_header_callback", None) is None

    def test_every_other_route_answers_it_as_it_answers_nobody(self, app):
        """Each route of the app, called with the token and no sign-in,
        answers what it answers a request with no sign-in at all."""
        token = _issue(app)
        alice = _user("alice")
        node = Node(user_id=alice.id, content="Private words.")
        _db.session.add(node)
        _db.session.commit()
        differ = []
        for method, rule, url in _routes(app):
            if (method, rule) in SAVE_ROUTES:
                continue
            kw = {"json": {}} if method in ("POST", "PUT", "PATCH",
                                            "DELETE") else {}
            nobody = _call(_fresh(app), method, url, **kw)
            with_token = _call(_fresh(app), method, url,
                               headers=_bearer(token), **kw)
            if with_token.status_code != nobody.status_code:
                differ.append((method, rule, nobody.status_code,
                               with_token.status_code))
        assert differ == []
        assert _row(token).revoked_at is None   # and it still saves
        assert _clip(app, token).status_code == 201

    @pytest.mark.parametrize("method,path,body", [
        ("GET", "/api/dashboard/", None),                     # who am I
        ("GET", "/api/nodes/{node}", None),                    # an entry
        ("POST", "/api/nodes/", {"content": "Written by a token"}),
        ("POST", "/api/nodes/{node}/llm", {}),                 # a reply
        ("PUT", "/api/nodes/{node}", {"content": "Changed"}),
        ("DELETE", "/api/nodes/{node}", None),
        ("GET", "/api/external/items", None),                  # References
        ("GET", "/api/external/items/{item}", None),
        ("PUT", "/api/external/items/{item}", {"content": "Changed"}),
        ("DELETE", "/api/external/items/{item}", None),
        ("GET", "/api/external/clip/status", None),
        ("GET", "/api/external/tokens", None),
        ("POST", "/api/external/tokens", {}),
        ("POST", "/api/external/share-token", {}),
        ("DELETE", "/api/external/share-token", {"token": "{token}"}),
        ("GET", "/api/export/threads", None),                  # the export
        ("GET", "/api/search?q=words", None),
        ("GET", "/api/profile/versions", None),
        ("GET", "/api/admin/users", None),                     # admin
        ("POST", "/api/admin/users/{bob}/block", {}),
        ("POST", "/api/account/delete", {}),
        ("POST", "/auth/sign-out-everywhere", {}),
    ])
    def test_a_representative_route_refuses_it(self, app, method, path, body):
        token = _issue(app)
        alice = _user("alice")
        node = Node(user_id=alice.id, content="Private words.")
        item = ExternalItem(user_id=alice.id, source="web_clip",
                            external_id="x1", url="https://e.example/x1",
                            title="Saved")
        item.set_content("Saved words.")
        _db.session.add_all([node, item])
        _db.session.commit()
        values = {"node": node.id, "item": item.id, "bob": _user("bob").id,
                  "token": token}
        url = path.format(**values)
        kw = {"headers": _bearer(token)}
        if body is not None:
            kw["json"] = {k: (v.format(**values) if isinstance(v, str) else v)
                          for k, v in body.items()}
        counts = (Node.query.count(), ExternalItem.query.count(),
                  ApiToken.query.count())
        r = _call(_fresh(app), method, url, **kw)
        assert r.status_code == 401, (url, r.status_code, r.get_data())
        assert b"Private words" not in r.data and b"Saved words" not in r.data
        _db.session.expire_all()
        assert (Node.query.count(), ExternalItem.query.count(),
                ApiToken.query.count()) == counts
        assert _db.session.get(ExternalItem, item.id).get_content() == (
            "Saved words.")
        assert _row(token).revoked_at is None
        assert not _user("bob").deleted_at and _user("bob").approved
        assert _user("alice").deleted_at is None


# ── When it ends ────────────────────────────────────────────────────────

def _by_link(app, name):
    """The app signed in with a sign-in link, as a person signs in (the
    sign-in gets its own id then)."""
    from backend.utils import sign_in_links
    c = _fresh(app)
    token = sign_in_links.make_link_token(_user(name).email, None)
    r = _call(c, "GET", f"/auth/magic-link/verify?token={token}")
    assert r.status_code == 302, r.headers.get("Location")
    return c


def _cookies(c):
    """The sign-in cookies the client holds now."""
    held = {}
    for name in ("session", "remember_token"):
        cookie = c.get_cookie(name)
        if cookie is not None:
            held[name] = cookie.value
    assert "session" in held
    return held


def _with_cookies(app, cookies):
    c = _fresh(app)
    for name, value in cookies.items():
        c.set_cookie(name, value)
    return c


class TestSigningOutOnThePhone:
    """Signing out where the token was asked for ends it on the server, by
    itself: also a token the app never kept, also one made a moment before
    the sign-out was handled (the request to sign out left the phone before
    the token's answer arrived)."""

    def test_it_ends_every_token_this_sign_in_asked_for(self, app):
        phone = _by_link(app, "alice")
        kept = _call(phone, "POST", "/api/external/share-token",
                     json={}).get_json()["token"]
        never_kept = _call(phone, "POST", "/api/external/share-token",
                           json={}).get_json()["token"]
        other_phone = _by_link(app, "alice")
        others = _call(other_phone, "POST", "/api/external/share-token",
                       json={}).get_json()["token"]
        u = _user("alice")
        u.external_content_enabled = True
        _db.session.commit()
        clipper = _clipper_token("alice")

        assert _call(phone, "GET", "/auth/logout").status_code == 302
        assert _clip(app, kept).status_code == 401
        assert _clip(app, never_kept).status_code == 401
        # Another sign-in's token and the clipper's stay.
        assert _clip(app, others, url="https://e.example/o").status_code == 201
        r = _call(_fresh(app), "POST", "/api/external/clip",
                  headers=_bearer(clipper),
                  json={"url": "https://e.example/c", "content": "C."})
        assert r.status_code == 201

    def test_one_made_a_moment_before_the_sign_out_ends_too(self, app):
        phone = _by_link(app, "alice")
        # The sign-out leaves with the cookies the phone had before the
        # token's answer came back.
        before = _cookies(phone)
        token = _call(phone, "POST", "/api/external/share-token",
                      json={}).get_json()["token"]
        late = _with_cookies(app, before)
        assert _call(late, "GET", "/auth/logout").status_code == 302
        assert _clip(app, token).status_code == 401

    def test_a_sign_in_from_before_gets_its_id_with_its_first_token(self, app):
        """A sign-in made before A.171 has no id: the first token makes
        one, and the sign-out then ends that token."""
        phone = _signed_in(app, "alice")       # no sign-in link: no id yet
        with phone.session_transaction() as sess:
            assert session_tokens.SIGN_IN_ID_KEY not in sess
        token = _call(phone, "POST", "/api/external/share-token",
                      json={}).get_json()["token"]
        with phone.session_transaction() as sess:
            assert sess.get(session_tokens.SIGN_IN_ID_KEY)
        assert _row(token).session_hash == hash_token(
            _session_id_of(phone))
        assert _call(phone, "GET", "/auth/logout").status_code == 302
        assert _clip(app, token).status_code == 401

    def test_signing_out_in_a_browser_leaves_the_phone_alone(self, app):
        phone = _by_link(app, "alice")
        token = _call(phone, "POST", "/api/external/share-token",
                      json={}).get_json()["token"]
        laptop = _by_link(app, "alice")
        assert _call(laptop, "GET", "/auth/logout").status_code == 302
        assert _clip(app, token).status_code == 201

    def test_the_next_sign_in_gets_a_new_id(self, app):
        phone = _by_link(app, "alice")
        first = _session_id_of(phone)
        assert first
        _call(phone, "GET", "/auth/logout")
        from backend.utils import sign_in_links
        r = _call(phone, "GET", "/auth/magic-link/verify?token="
                  + sign_in_links.make_link_token(_user("alice").email, None))
        assert r.status_code == 302
        assert _session_id_of(phone) not in (None, first)


def _session_id_of(c):
    with c.session_transaction() as sess:
        return sess.get(session_tokens.SIGN_IN_ID_KEY)


def _sign_in_in_same_session(app, c, name):
    """*c*'s session signs in as *name* without signing out first, as Sign
    in with X does when another account is signed in: login_user in a
    request that carries *c*'s session, its new session handed back."""
    from flask import session as flask_session
    from flask_login import login_user
    cookie = c.get_cookie("session")
    with app.test_request_context(
            "/", headers={"Cookie": f"session={cookie.value}"}):
        login_user(_user(name), remember=False)
        response = app.response_class()
        app.session_interface.save_session(
            app, flask_session._get_current_object(), response)
    for header in response.headers.getlist("Set-Cookie"):
        key, _, value = header.split(";", 1)[0].partition("=")
        if key == "session":
            c.set_cookie("session", value)


class TestSignInToAnotherAccountInTheSameSession:
    def test_it_ends_the_first_accounts_tokens_of_that_sign_in(self, app):
        phone = _by_link(app, "alice")
        alices = _call(phone, "POST", "/api/external/share-token",
                       json={}).get_json()["token"]
        first = _session_id_of(phone)
        _sign_in_in_same_session(app, phone, "bob")
        assert _row(alices).revoked_at is not None
        second = _session_id_of(phone)
        assert second and second != first
        # Bob's own token of this sign-in ends at his sign-out.
        bobs = _call(phone, "POST", "/api/external/share-token",
                     json={}).get_json()["token"]
        assert _row(bobs).user_id == _user("bob").id
        assert _call(phone, "GET", "/auth/logout").status_code == 302
        assert _row(bobs).revoked_at is not None

    def test_signing_in_again_to_the_same_account_keeps_them(self, app):
        phone = _by_link(app, "alice")
        token = _call(phone, "POST", "/api/external/share-token",
                      json={}).get_json()["token"]
        first = _session_id_of(phone)
        _sign_in_in_same_session(app, phone, "alice")
        assert _session_id_of(phone) == first
        assert _row(token).revoked_at is None
        assert _clip(app, token).status_code == 201

    def test_a_sign_in_id_made_with_the_first_token_knows_its_account(
            self, app):
        """A sign-in from before A.171 gets its id with its first token;
        a later sign-in to another account in that session ends it too."""
        phone = _signed_in(app, "alice")
        token = _call(phone, "POST", "/api/external/share-token",
                      json={}).get_json()["token"]
        _sign_in_in_same_session(app, phone, "bob")
        assert _row(token).revoked_at is not None


# ── What a token's answer says ──────────────────────────────────────────

class TestTheAnswersKind:
    """A token's answer names the link's own kind."""

    def _held(self, name, source, external_id="1234567890123456789"):
        row = ExternalItem(user_id=_user(name).id, source=source,
                           external_id=external_id,
                           url=f"https://x.com/i/status/{external_id}")
        row.set_content("A post held already.")
        _db.session.add(row)
        _db.session.commit()
        return row

    def test_save_link(self, app, web):
        self._held("alice", "twitter_like")
        token = _issue(app)
        r = _save_link(app, token,
                       url="https://x.com/jane/status/1234567890123456789")
        assert r.status_code == 200, r.get_json()
        assert r.get_json()["source"] == "twitter_bookmark"
        # A session still gets the stored reference's.
        s = _call(_signed_in(app, "alice"), "POST",
                  "/api/external/save-link",
                  json={"url": "https://x.com/jane/status/1234567890123456789"})
        assert s.get_json()["source"] == "twitter_like"

    def test_clip(self, app):
        token = _issue(app)
        r = _clip(app, token, url="https://x.com/jane/status/42")
        assert r.status_code == 201
        assert r.get_json()["source"] == "twitter_bookmark"
        r = _clip(app, token, url="https://news.example/a")
        assert r.get_json()["source"] == "web_clip"


# ── Text supplied by the caller ─────────────────────────────────────────

class TestCallerText:
    """Text supplied by the caller is not marked as coming from a public
    source."""

    TWEET = "https://x.com/jane/status/77"

    def _row_for(self, source, public_source, text="Short."):
        row = ExternalItem(user_id=_user("alice").id, source=source,
                           external_id="77", public_source=public_source,
                           url="https://x.com/i/status/77")
        row.set_content(text)
        _db.session.add(row)
        _db.session.commit()
        return row

    def _clip_text(self, app, token, text):
        return _call(_fresh(app), "POST", "/api/external/clip",
                     headers=_bearer(token),
                     json={"url": self.TWEET, "content": text})

    def test_a_new_row(self, app):
        token = _issue(app)
        assert self._clip_text(app, token, "A post.").status_code == 201
        assert ExternalItem.query.one().public_source is False

    def test_a_longer_copy_written_over_a_row(self, app):
        row = self._row_for("twitter_bookmark", True)
        token = _issue(app)
        r = self._clip_text(app, token, "A much longer copy of the post.")
        assert r.status_code == 200 and r.get_json()["updated"] is True
        _db.session.expire_all()
        assert _db.session.get(ExternalItem, row.id).public_source is False

    def test_a_row_whose_text_stays(self, app):
        row = self._row_for("twitter_bookmark", True,
                            text="The full post, already longer.")
        token = _issue(app)
        r = self._clip_text(app, token, "Shorter.")
        assert r.status_code == 200 and r.get_json()["updated"] is False
        _db.session.expire_all()
        assert _db.session.get(ExternalItem, row.id).public_source is True

    def test_a_pick_saved_in_place(self, app):
        row = self._row_for(READ_PICK_SOURCE, True)
        token = _issue(app)
        r = self._clip_text(app, token, "A much longer copy of the post.")
        assert r.status_code == 201
        _db.session.expire_all()
        saved = _db.session.get(ExternalItem, row.id)
        assert saved.source == "twitter_bookmark"
        assert saved.public_source is False

    def test_the_session_and_the_clipper_too(self, app):
        c = _signed_in(app, "alice")
        r = _call(c, "POST", "/api/external/clip",
                  json={"url": self.TWEET, "content": "A post."})
        assert r.status_code == 201
        assert ExternalItem.query.one().public_source is False


class TestEnding:
    def test_the_app_signing_out_ends_its_own(self, app):
        token = _issue(app)
        other = _issue(app)
        c = _signed_in(app, "alice")
        r = _call(c, "DELETE", "/api/external/share-token",
                  json={"token": token})
        assert r.status_code == 200 and r.get_json() == {"revoked": True}
        assert _clip(app, token).status_code == 401
        assert _clip(app, token).get_json() == {"error": "invalid_token"}
        # Only that one: the other iPhone's still saves.
        assert _clip(app, other, url="https://e.example/2").status_code == 201
        # Again: nothing to end.
        r = _call(c, "DELETE", "/api/external/share-token",
                  json={"token": token})
        assert r.get_json() == {"revoked": False}

    def test_ending_needs_the_account_and_the_scope(self, app):
        bobs = _issue(app, "bob")
        clipper = _clipper_token("alice")
        c = _signed_in(app, "alice")
        for held in (bobs, clipper, "loore_unknown", None, 7):
            r = _call(c, "DELETE", "/api/external/share-token",
                      json={"token": held})
            assert r.get_json() == {"revoked": False}, held
        assert _row(bobs).revoked_at is None
        assert _row(clipper).revoked_at is None
        assert _call(_fresh(app), "DELETE", "/api/external/share-token",
                     json={"token": bobs}).status_code == 401

    def test_sign_out_everywhere_ends_them_and_keeps_the_clipper(self, app):
        token = _issue(app)
        clipper = _clipper_token("alice")
        bobs = _issue(app, "bob")
        c = _signed_in(app, "alice")
        assert _call(c, "POST", "/auth/sign-out-everywhere",
                     json={}).status_code == 200
        assert _clip(app, token).status_code == 401
        assert _row(token).revoked_at is not None
        r = _call(_fresh(app), "POST", "/api/external/clip",
                  headers=_bearer(clipper),
                  json={"url": "https://e.example/c", "content": "C."})
        assert r.status_code == 201
        assert _clip(app, bobs).status_code == 201
        # Signed in again, the app gets a new one that saves.
        fresh = _issue(app)
        assert _clip(app, fresh, url="https://e.example/d").status_code == 201

    def test_every_end_of_the_sign_ins_ends_them(self, app):
        """A confirmed email change and a restore end the sign-ins through
        session_tokens.rotate, as Sign out everywhere does."""
        token = _issue(app)
        session_tokens.rotate(_user("alice"))
        assert _clip(app, token).status_code == 401

    def test_rotate_without_commit_leaves_it_to_the_caller(self, app):
        token = _issue(app)
        session_tokens.rotate(_user("alice"), commit=False)
        _db.session.rollback()
        assert _row(token).revoked_at is None
        session_tokens.rotate(_user("alice"), commit=False)
        _db.session.commit()
        assert _row(token).revoked_at is not None

    def test_it_ends_after_thirty_days(self, app):
        token = _issue(app)
        row = _row(token)
        row.created_at = datetime.utcnow() - timedelta(days=30, minutes=1)
        _db.session.commit()
        assert _clip(app, token).status_code == 401
        row.created_at = datetime.utcnow() - timedelta(days=29, hours=23)
        _db.session.commit()
        assert _clip(app, token).status_code == 201

    def test_the_clippers_tokens_do_not_expire(self, app):
        u = _user("alice")
        u.external_content_enabled = True
        _db.session.commit()
        clipper = _clipper_token("alice")
        row = _row(clipper)
        row.created_at = datetime.utcnow() - timedelta(days=400)
        _db.session.commit()
        r = _call(_fresh(app), "GET", "/api/external/clip/status",
                  headers=_bearer(clipper))
        assert r.status_code == 200

    def test_a_blocked_account_is_refused(self, app):
        token = _issue(app)
        u = _user("alice")
        u.approved = False
        _db.session.commit()
        assert _clip(app, token).status_code == 401
        u.approved = True
        _db.session.commit()
        assert _clip(app, token).status_code == 201

    def test_a_deleted_account_is_refused(self, app):
        token = _issue(app)
        u = _user("alice")
        u.deleted_at = datetime.utcnow()
        _db.session.commit()
        assert _clip(app, token).status_code == 401
        assert ExternalItem.query.count() == 0

    def test_an_account_not_let_in_is_answered_as_its_session(self, app):
        """Payments on, no subscription: the save routes answer 402, with
        the token as with the session (utils/subscriptions)."""
        app.config["PAYMENTS_ENABLED"] = True
        try:
            _db.session.add(User(username="carol", approved=True,
                                 accepted_terms_version="x"))
            _db.session.commit()
            token, _row_ = api_tokens.issue_share_token(_user("carol"))
            r = _clip(app, token)
            assert r.status_code == 402, r.get_json()
            assert r.get_json()["error"] == "no_subscription"
            r = _save_link(app, token)
            assert r.status_code == 402, r.get_json()
            s = _call(_signed_in(app, "carol"), "POST", "/api/external/clip",
                      json={"url": "https://e.example/s", "content": "S."})
            assert s.status_code == 402
            # Nor can such an account ask for one.
            r = _call(_signed_in(app, "carol"), "POST",
                      "/api/external/share-token", json={})
            assert r.status_code == 402
        finally:
            app.config["PAYMENTS_ENABLED"] = False
        assert ExternalItem.query.count() == 0
