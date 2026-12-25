"""Tests for account deletion (#269): backend/utils/account_deletion.py,
the self-service, restore and admin endpoints, and the hidden state
during the grace period.

Reuses the fixture world of test_user_purge.py (#268): alice has a row in
every table the purge touches, bob is the control. sqlite in-memory with
foreign keys ON, so deleting the user row while anything still points at
it fails here as it would on Postgres. Celery, provider batches and mail
delivery are stubbed; no model API is called.
"""
import re
import sys
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest
from flask import Flask

from backend.tests.test_user_purge import (  # noqa: F401 - fixtures
    T0, _add, _bob_snapshot, _client, _db, _node, _real_backend_models,
    _real_flask_login, stubs, world,
)
from backend.models import (
    ApiToken, CheckoutSession, DiscountCode, DiscountCodeAttempt,
    DiscountRedemption, Draft, Node, Poll, ReleasedUsername,
    ShareDraft, User, UserDataPurge, UsernameHistory,
)
from backend.utils import account_deletion as acc
from backend.utils import user_purge as up
from backend.utils.system_accounts import ERASED_SYSTEM_USERNAME

FRONTEND = "https://app.test"


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["FRONTEND_URL"] = FRONTEND
    app.config["SHARE_V1"] = True
    app.config["FRONTEND_BUILD_DIR"] = None
    app.config["PUBLIC_BASE_URL"] = "https://loore.org"
    _db.init_app(app)
    lm = LoginManager(app)
    # The production loader and 401 (backend/__init__.py uses the same
    # functions; every route here is under /api).
    lm.user_loader(acc.session_user)
    lm.unauthorized_handler(acc.unauthorized_answer)

    from backend.routes.account_data import account_data_bp
    from backend.routes.account_deletion import account_deletion_bp
    from backend.routes.admin import admin_bp
    from backend.routes.auth import auth_bp
    from backend.routes.commons import commons_bp
    from backend.routes.dashboard import dashboard_bp
    from backend.routes.log import log_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    from backend.routes.public_pages import public_pages_bp
    app.register_blueprint(log_bp, url_prefix="/api")
    app.register_blueprint(account_data_bp, url_prefix="/api/account")
    app.register_blueprint(account_deletion_bp, url_prefix="/api/account")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(commons_bp, url_prefix="/api/commons")
    app.register_blueprint(public_pages_bp)
    return app


@pytest.fixture
def app():
    affected = lambda k: (  # noqa: E731
        k == "flask_login" or k.startswith("backend.routes")
        or k == "backend.models")
    saved = {k: sys.modules[k] for k in list(sys.modules) if affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[k]

    app = _make_app()
    with app.app_context():
        with _db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        _db.create_all()
        yield app
        _db.session.remove()
        with _db.engine.connect() as conn:
            conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        _db.drop_all()

    for k in [k for k in list(sys.modules) if affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


@pytest.fixture
def mail(monkeypatch):
    """Every mail sent: (to, subject, text)."""
    import backend.utils.email as email
    sent = []
    monkeypatch.setattr(email, "_deliver", lambda to, subject, text, html:
                        sent.append((to, subject, text)))
    return sent


def _dispatcher(monkeypatch, stubs):
    mod = MagicMock()
    mod.dispatch = lambda job_id, token: stubs.dispatched.append((job_id, token))
    monkeypatch.setitem(sys.modules, "backend.tasks.user_purge", mod)


def _schedule(user, **kw):
    kw.setdefault("requested_by_id", user.id)
    kw.setdefault("source", "self")
    return acc.schedule_account_deletion(user, **kw)


def _run_due(job, at):
    """Let the beat claim the job at *at* and run it."""
    tokens = []
    up.dispatch_due_jobs(lambda j, t: tokens.append(t), now=at)
    assert tokens, "the due job was not claimed"
    return up.run_purge_job(job.id, tokens[-1])


def _user_columns():
    """(table, column) for every column that names an account: foreign
    keys into user, and the requester columns kept without one."""
    out = []
    for table in _db.metadata.sorted_tables:
        if table.name == "user":
            continue
        for col in table.columns:
            if any(fk.column.table.name == "user" for fk in col.foreign_keys):
                out.append((table, col))
    return out


# ── Asking ──────────────────────────────────────────────────────────────

def test_an_email_account_confirms_from_the_link_in_its_own_session(
        app, world, stubs, mail):
    a = world.alice
    c = _client(app, a)
    r = c.post("/api/account/delete", json={"confirm": "bob"})
    assert r.status_code == 400 and r.get_json()["code"] == "confirm_mismatch"
    assert c.post("/api/account/delete").status_code == 400

    r = c.post("/api/account/delete", json={"confirm": "Alice"})
    assert r.status_code == 202 and r.get_json()["status"] == "confirm_email"
    # Nothing happens before the link is used.
    assert _db.session.get(User, a.id).deleted_at is None
    assert UserDataPurge.query.count() == 0
    to, subject, text = mail[-1]
    assert to == "alice@example.com"
    assert subject == "Confirm the deletion of your Loore account"
    link = re.search(r"(https://app\.test/confirm-account-deletion\?token=\S+)",
                     text).group(1)
    token = link.split("token=", 1)[1]

    # Another account's session cannot use it; nor can a wrong token.
    r = _client(app, world.bob).post("/api/account/delete/confirm",
                                     json={"token": token})
    assert r.status_code == 403 and r.get_json()["reason"] == "other_account"
    r = c.post("/api/account/delete/confirm", json={"token": token + "x"})
    assert r.status_code in (400, 403)
    assert UserDataPurge.query.count() == 0

    other_session = _client(app, a)
    r = c.post("/api/account/delete/confirm", json={"token": token})
    assert r.status_code == 202 and r.get_json()["status"] == "scheduled"
    job = UserDataPurge.query.one()
    assert job.delete_account and job.source == "self"
    assert job.status == "scheduled"
    due = job.scheduled_for - datetime.utcnow()
    assert timedelta(days=29, hours=23) < due <= timedelta(days=30)
    assert _db.session.get(User, a.id).deleted_at is not None
    # Signed out here and in every other session.
    assert c.get("/api/account/data").status_code == 401
    assert other_session.get("/api/account/data").status_code == 401
    assert mail[-1][1] == "Your Loore account is deleted"
    assert "sign in to Loore and choose Restore" in mail[-1][2]
    assert "deleted forever" in mail[-1][2] and "hidden" not in mail[-1][2]


def test_an_expired_link_confirms_nothing(app, world, stubs, mail):
    a = world.alice
    c = _client(app, a)
    c.post("/api/account/delete", json={"confirm": "alice"})
    token = mail[-1][2].split("token=", 1)[1].split()[0]
    user = _db.session.get(User, a.id)
    user.account_deletion_expires_at = datetime.utcnow() - timedelta(seconds=1)
    _db.session.commit()
    r = c.post("/api/account/delete/confirm", json={"token": token})
    assert r.status_code == 400
    assert UserDataPurge.query.count() == 0


def test_an_account_without_email_is_scheduled_at_once(app, world, stubs, mail):
    a = world.alice
    a.email = None
    _db.session.commit()
    c = _client(app, a)
    r = c.post("/api/account/delete", json={"confirm": "alice"})
    assert r.status_code == 202 and r.get_json()["status"] == "scheduled"
    assert UserDataPurge.query.one().delete_account
    assert c.get("/api/account/data").status_code == 401
    assert mail == []


# ── "Sign in with X" revoked at the request (Peter, 2026-10-09) ─────────

X_SIGN_IN = {"oauth_token": "1001-sign-in-7c1d", "oauth_token_secret":
             "sign-in-secret-4b2a", "user_id": "1001",
             "screen_name": "alicebirds"}


def _with_x_sign_in(app):
    """The real flask-dance blueprint, which keeps the X sign-in token
    in the browser's session (as in production)."""
    app.config["TWITTER_API_KEY"] = "consumer-key"
    app.config["TWITTER_API_SECRET"] = "consumer-secret"
    from backend.oauth import init_twitter_blueprint
    init_twitter_blueprint(app)


def _x_client(app, user, token=X_SIGN_IN):
    c = _client(app, user)
    if token is not None:
        with c.session_transaction() as s:
            s["twitter_oauth_token"] = dict(token)
    return c


class _XInvalidate:
    """X's OAuth 1.0a invalidate endpoint behind requests.post; any other
    call fails the test."""

    def __init__(self, monkeypatch, outcome="ok"):
        import requests
        from backend.utils import external_content as ext
        self.calls = []

        def post(url, **kw):
            assert url == ext.X_INVALIDATE_SIGN_IN_URL, url
            auth = kw["auth"].client
            self.calls.append((auth.client_key, auth.resource_owner_key,
                               auth.resource_owner_secret, kw["timeout"]))
            if outcome == "timeout":
                raise requests.Timeout("read timed out")
            r = MagicMock()
            if outcome in ("error", "invalid"):
                code = 503 if outcome == "error" else 401
                r.raise_for_status.side_effect = requests.HTTPError(
                    f"{code} Error", response=MagicMock(status_code=code))
            return r
        monkeypatch.setattr(ext.requests, "post", post)


def _deletion_log(caplog):
    return [(r.levelname, r.getMessage()) for r in caplog.records
            if r.name == acc.logger.name and "X sign-in" in r.getMessage()]


def test_the_x_sign_in_is_revoked_at_the_request_and_a_restore_still_works(
        app, world, stubs, monkeypatch, caplog):
    _with_x_sign_in(app)
    x = _XInvalidate(monkeypatch)
    caplog.set_level("INFO", logger=acc.logger.name)
    a = world.alice
    a.email = None
    _db.session.commit()
    c = _x_client(app, a)
    r = c.post("/api/account/delete", json={"confirm": "alice"})
    assert r.status_code == 202 and r.get_json()["status"] == "scheduled"
    assert x.calls == [("consumer-key", X_SIGN_IN["oauth_token"],
                        X_SIGN_IN["oauth_token_secret"],
                        up.X_REVOKE_TIMEOUT_SECONDS)]
    with c.session_transaction() as s:
        assert "twitter_oauth_token" not in s     # dropped
    assert not any(X_SIGN_IN["oauth_token"] in m or
                   X_SIGN_IN["oauth_token_secret"] in m
                   for _, m in _deletion_log(caplog))

    # Signing in with X again goes through X (a new authorization), not
    # through the revoked token...
    r = c.get("/auth/login")
    assert r.status_code == 302 and r.headers["Location"].endswith("/auth/twitter")
    # ...and X's new token leads to the restore question, as before.
    import backend.routes.auth as auth
    fake = MagicMock()
    fake.authorized = True
    fake.get.return_value = MagicMock(
        ok=True, json=lambda: {"id": 1001, "screen_name": "alicebirds"})
    monkeypatch.setattr(auth, "twitter", fake)
    r = c.get("/auth/login")
    assert r.headers["Location"] == f"{FRONTEND}/account-restore"
    r = c.post("/api/account/restore")
    assert r.status_code == 200 and r.get_json()["status"] == "restored"
    assert _db.session.get(User, a.id).deleted_at is None


def test_an_email_account_revokes_when_it_confirms_not_when_it_asks(
        app, world, stubs, mail, monkeypatch):
    _with_x_sign_in(app)
    x = _XInvalidate(monkeypatch)
    c = _x_client(app, world.alice)
    assert c.post("/api/account/delete",
                  json={"confirm": "alice"}).status_code == 202
    assert x.calls == []                          # only a link was sent
    token = re.search(r"token=(\S+)", mail[-1][2]).group(1)
    r = c.post("/api/account/delete/confirm", json={"token": token})
    assert r.status_code == 202 and len(x.calls) == 1


@pytest.mark.parametrize("outcome,level", [
    ("error", "ERROR"), ("timeout", "ERROR"), ("invalid", "WARNING")])
def test_a_failed_x_sign_in_revoke_never_stops_the_deletion(
        app, world, stubs, monkeypatch, caplog, outcome, level):
    _with_x_sign_in(app)
    x = _XInvalidate(monkeypatch, outcome)
    a = world.alice
    a.email = None
    _db.session.commit()
    c = _x_client(app, a)
    r = c.post("/api/account/delete", json={"confirm": "alice"})
    assert r.status_code == 202 and len(x.calls) == 1
    assert _db.session.get(User, a.id).deleted_at is not None
    with c.session_transaction() as s:
        assert "twitter_oauth_token" not in s
    log = _deletion_log(caplog)
    assert [lvl for lvl, _ in log] == [level]
    assert "X did not revoke" in log[0][1]
    assert X_SIGN_IN["oauth_token"] not in log[0][1]
    assert X_SIGN_IN["oauth_token_secret"] not in log[0][1]


@pytest.mark.parametrize("token", [
    None,                                            # e.g. an email sign-in
    dict(X_SIGN_IN, user_id="2002"),                 # another X account's
    dict(X_SIGN_IN, expires_at=time.time() - 60),    # expired
], ids=["none", "other_x_account", "expired"])
def test_no_x_call_without_this_accounts_live_sign_in_token(
        app, world, stubs, monkeypatch, token):
    _with_x_sign_in(app)
    x = _XInvalidate(monkeypatch)
    a = world.alice
    a.email = None
    _db.session.commit()
    c = _x_client(app, a, token)
    r = c.post("/api/account/delete", json={"confirm": "alice"})
    assert r.status_code == 202 and x.calls == []
    with c.session_transaction() as s:
        assert "twitter_oauth_token" not in s


def test_the_dialog_knows_whether_the_x_sign_in_can_be_revoked(app, world):
    _with_x_sign_in(app)
    from flask import session
    a = world.alice
    with app.test_request_context():
        info = acc.account_deletion_info(a)
        assert info["x_sign_in"] is True
        assert info["x_sign_in_revocable"] is False   # note only
        session["twitter_oauth_token"] = dict(X_SIGN_IN)
        assert acc.account_deletion_info(a)["x_sign_in_revocable"] is True
        session["twitter_oauth_token"] = dict(X_SIGN_IN, user_id="2002")
        assert acc.account_deletion_info(a)["x_sign_in_revocable"] is False
    a.twitter_id = None
    _db.session.commit()
    with app.test_request_context():
        info = acc.account_deletion_info(a)
        assert info["x_sign_in"] is False and not info["x_sign_in_revocable"]


def test_an_admin_deletion_never_touches_the_admins_x_sign_in(
        app, world, stubs, monkeypatch, mail):
    _with_x_sign_in(app)
    x = _XInvalidate(monkeypatch)
    admin = world.admin
    admin.twitter_id = "3003"
    _db.session.commit()
    c = _x_client(app, admin, dict(X_SIGN_IN, user_id="3003"))
    r = c.post(f"/api/admin/users/{world.alice.id}/delete_account",
               json={"confirm_username": "alice"})
    assert r.status_code in (200, 202), r.get_json()
    assert _db.session.get(User, world.alice.id) is None or \
        _db.session.get(User, world.alice.id).deleted_at is not None
    assert x.calls == []
    with c.session_transaction() as s:
        assert "twitter_oauth_token" in s


# ── Hidden at once ──────────────────────────────────────────────────────

def test_the_account_is_hidden_at_once(app, world, stubs):
    from backend.utils.api_tokens import TOKEN_MARKER
    from backend.utils import api_tokens
    from backend.utils.magic_link import hash_token
    from backend.utils.privacy import accessible_nodes_filter, can_user_access_node
    from backend.utils.serialization import serialize_node_status
    from backend.utils.username_history import resolve_public_handle

    a, b = world.alice, world.bob
    a.public_sharing_enabled = b.public_sharing_enabled = True
    a.magic_link_token_hash = "pending-link"
    a.magic_link_expires_at = datetime.utcnow() + timedelta(minutes=5)
    plain = TOKEN_MARKER + "secret"
    _add(ApiToken(user_id=a.id, name="clip", token_hash=hash_token(plain),
                  prefix="s"))
    _db.session.commit()
    A1 = _db.session.get(Node, world.ids["A1"])
    B1 = _db.session.get(Node, world.ids["B1"])
    assert api_tokens.resolve_api_token(plain, "external:write") is not None
    assert can_user_access_node(A1, b.id)
    assert resolve_public_handle("alice")[0] is not None
    assert a.id in {u.id for u in User.profile_eligible_query()}

    _schedule(a)
    _db.session.expire_all()
    A1 = _db.session.get(Node, world.ids["A1"])
    B1 = _db.session.get(Node, world.ids["B1"])
    user = _db.session.get(User, a.id)
    assert acc.session_user(a.id) is None
    assert user.magic_link_token_hash is None
    assert api_tokens.resolve_api_token(plain, "external:write") is None
    assert a.id not in {u.id for u in User.profile_eligible_query()}
    assert resolve_public_handle("alice") == (None, False)
    # Bob sees her public entry as deleted, without her name, and his own
    # reply below it as before.
    assert not can_user_access_node(A1, b.id)
    status = serialize_node_status(A1, b.id)
    assert status["deleted"] is True and status["username"] is None
    assert can_user_access_node(B1, b.id)
    visible = {n.id for n in Node.query.filter(
        accessible_nodes_filter(Node, b.id))}
    assert world.ids["A1"] not in visible and world.ids["B1"] in visible
    # Nothing was deleted yet.
    assert Node.query.filter_by(user_id=a.id).count() == 7


def test_other_members_logs_do_not_show_a_hidden_accounts_reply(
        app, world, stubs):
    """Bob deleted the root of his thread; his Log card falls back to the
    newest node still alive under it, which was alice's public reply.
    Once alice's account is hidden, that reply counts as deleted there
    too: neither her words nor her name appear in bob's Log."""
    a7 = _db.session.get(Node, world.ids["A7"])
    a7.privacy_level = "public"
    a7.set_content("alice hidden words")
    b3 = _db.session.get(Node, world.ids["B3"])
    # Private root: the Log lists a deleted root with live replies only
    # when it is private (#516).
    b3.privacy_level = "private"
    b3.deleted_at = datetime.utcnow()
    _db.session.commit()
    c = _client(app, world.bob)

    def cards():
        return c.get("/api/log").get_json()["nodes"]
    assert any(n["preview"].startswith("alice hidden words")
               and n["username"] == "alice" for n in cards())
    _schedule(world.alice)
    for n in cards():
        assert "alice hidden words" not in (n["preview"] or "")
        assert n["username"] != "alice"


def test_nobody_can_build_on_a_hidden_accounts_entry_or_read_it_into_ai(
        app, world, stubs):
    """Bob's public reply B1 sits under alice's public entry A1. While her
    account is hidden, A1 cannot be replied to or linked (404, like a
    node bob cannot see), and an AI reply for bob under B1 does not
    read it: A1 stays in the chain as a deleted placeholder, as after
    the purge, and its text is never sent."""
    from backend.tests.test_context_artifact_pinning import _load_node_chain
    from backend.utils.node_deletion import assert_parent_alive
    from backend.utils.privacy import (
        can_user_see_node_or_tombstone, shown_as_deleted)
    b = world.bob
    A1 = _db.session.get(Node, world.ids["A1"])
    B1 = _db.session.get(Node, world.ids["B1"])
    assert can_user_see_node_or_tombstone(A1, b.id)
    assert assert_parent_alive(A1.id, b.id) is None
    assert [n.id for n in _load_node_chain(B1, b.id)] == [A1.id, B1.id]

    _schedule(world.alice)
    _db.session.expire_all()
    A1 = _db.session.get(Node, world.ids["A1"])
    B1 = _db.session.get(Node, world.ids["B1"])
    assert not can_user_see_node_or_tombstone(A1, b.id)
    resp, status = assert_parent_alive(A1.id, b.id)
    assert status == 404
    assert [n.id for n in _load_node_chain(B1, b.id)] == [A1.id, B1.id]
    assert shown_as_deleted(A1, b.id) and not shown_as_deleted(B1, b.id)
    # Nobody builds an AI reply on A1 itself either.
    with pytest.raises(ValueError):
        _load_node_chain(A1, b.id)


def test_a_gone_authors_placeholders_carry_no_name(app, world, stubs):
    """In the grace period and after the deletion alike, other people see
    the account's entries as deleted placeholders with no name (neither
    hers nor loore-erased), in threads and in quotes, and its replies
    do not count."""
    from backend.utils.quotes import get_quote_data
    from backend.utils.serialization import serialize_node_status
    from backend.utils.thread_tree import alive_child_counts
    b = world.bob
    a1 = world.ids["A1"]
    assert alive_child_counts([a1])[a1] == 3      # A2 (hers), B1, LB
    job = _schedule(world.alice)

    def check():
        _db.session.expire_all()
        node = _db.session.get(Node, a1)
        status = serialize_node_status(node, b.id)
        assert status["deleted"] is True and status["deleted_at"]
        assert status["username"] is None
        quote = get_quote_data([a1], b.id)[a1]
        assert quote["deleted"] is True
        assert quote["username"] is None and quote["user_id"] is None
    check()
    assert alive_child_counts([a1])[a1] == 2      # B1, LB
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    check()


def _reply_under_alices_public_reply(world):
    """Bob's public root B3, alice's public reply A7, bob's reply BX."""
    A7 = _db.session.get(Node, world.ids["A7"])
    A7.privacy_level = "public"
    A7.set_content("alice's words in bob's thread")
    BX = _node(world.bob, A7, owner=world.bob.id, privacy="public",
               text="bob answers her")
    _db.session.commit()
    return BX.id


def test_an_ai_reply_below_a_hidden_accounts_reply_keeps_the_thread(
        app, world, stubs):
    """The context of bob's AI reply under BX is [B3, A7, BX] before the
    request, in the grace period (A7 as a deleted placeholder) and after
    the purge (A7 a tombstone): the same thread every time."""
    from backend.tests.test_context_artifact_pinning import _load_node_chain
    from backend.utils.llm_nodes import _Chain
    from backend.utils.privacy import shown_as_deleted
    b = world.bob
    bx = _reply_under_alices_public_reply(world)
    expected = [world.ids["B3"], world.ids["A7"], bx]

    def chain():
        _db.session.expire_all()
        return _load_node_chain(_db.session.get(Node, bx), b.id)

    assert [n.id for n in chain()] == expected
    job = _schedule(world.alice)
    nodes = chain()
    assert [n.id for n in nodes] == expected
    assert [shown_as_deleted(n, b.id) for n in nodes] == [False, True, False]
    # The reply check walks the same chain: past A7 to bob's root, whose
    # ai_usage then decides, as after the purge.
    B3 = _db.session.get(Node, world.ids["B3"])
    B3.ai_usage = "none"
    _db.session.commit()
    assert _Chain(_db.session.get(Node, bx)).unreadable(b.id).id == B3.id
    B3.ai_usage = "chat"
    _db.session.commit()

    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    nodes = chain()
    assert [n.id for n in nodes] == expected
    assert [shown_as_deleted(n, b.id) for n in nodes] == [False, True, False]


def test_exports_show_a_hidden_accounts_reply_without_a_name(
        app, world, stubs):
    """Bob's own export (the download, the background export and his
    recent-context input) shows alice's reply in his thread as a deleted
    placeholder without a name, in the grace period and after the purge,
    with and without a token budget."""
    from backend.routes.export_data import build_user_export_content
    b = world.bob
    _reply_under_alices_public_reply(world)

    def exports():
        _db.session.expire_all()
        bob = _db.session.get(User, b.id)
        return [build_user_export_content(bob, filter_ai_usage=False),
                build_user_export_content(bob, filter_ai_usage=True),
                build_user_export_content(bob, max_tokens=50_000,
                                          filter_ai_usage=True),
                build_user_export_content(
                    bob, filter_ai_usage=True,
                    created_after=datetime(2000, 1, 1))]

    for text in exports():
        assert "User (alice)" in text and "alice's words" in text
    job = _schedule(world.alice)

    def check():
        for text in exports():
            assert "alice" not in text
            assert ERASED_SYSTEM_USERNAME not in text
            assert "[Node deleted by author]" in text
            assert "bob answers her" in text
    check()
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    check()


def test_node_json_does_not_name_a_hidden_parents_author_by_id(
        app, world, stubs):
    """parent_user_id under a hidden account's placeholder is None: on
    the focal node, its ancestors and the children below the
    placeholder, in the grace period and after the purge."""
    from backend.routes.nodes import nodes_bp
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    a_id, b = world.alice.id, world.bob
    bx = _reply_under_alices_public_reply(world)
    c = _client(app, b)

    def ids_named():
        r = c.get(f"/api/nodes/{bx}")
        assert r.status_code == 200
        focal = r.get_json()
        r = c.get(f"/api/nodes/{world.ids['B3']}")
        assert r.status_code == 200
        a7 = next(ch for ch in r.get_json()["children"]
                  if ch["id"] == world.ids["A7"])
        below = [ch["parent_user_id"] for ch in a7["children"]]
        return ([focal["parent_user_id"]]
                + [x.get("parent_user_id") for x in focal["ancestors"]]
                + [x.get("user_id") for x in focal["ancestors"]]
                + below)

    assert a_id in ids_named()
    job = _schedule(world.alice)
    assert a_id not in ids_named()
    assert ids_named()[0] is None
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    erased = User.query.filter_by(username=ERASED_SYSTEM_USERNAME).one()
    named = ids_named()
    assert a_id not in named and erased.id not in named


def test_old_ai_replies_without_an_owner_are_hidden_with_the_account(
        app, world, stubs):
    """An AI reply stored before replies had a human owner counts as the
    user's when its nearest ancestor that is not an AI reply is theirs
    (the purge's rule). The request gives such replies their owner, so
    they are hidden with the account; a restore leaves the owner as it
    is. Replies whose chain leads to another person's entry, or to no
    entry at all, get no owner."""
    from backend.tests.test_context_artifact_pinning import _load_node_chain
    from backend.utils.privacy import (
        accessible_nodes_filter, can_user_access_node, shown_as_deleted)
    a, b, llm = world.alice, world.bob, world.llm
    for k in ("A1", "A2", "L2"):
        _db.session.get(Node, world.ids[k]).privacy_level = "public"
    L2 = _db.session.get(Node, world.ids["L2"])
    BL = _node(b, L2, owner=b.id, privacy="public")
    # An AI reply under an AI reply, and one with no entry above it.
    L4 = _node(llm, L2, owner=None, node_type="llm", privacy="public")
    orphan = _node(llm, None, owner=None, node_type="llm", privacy="public")
    _db.session.commit()
    ids = {"L2": L2.id, "L4": L4.id, "L3": world.ids["L3"],
           "orphan": orphan.id, "BL": BL.id}
    assert can_user_access_node(_db.session.get(Node, ids["L2"]), b.id)

    _schedule(a)
    _db.session.expire_all()

    def owner(k):
        return _db.session.get(Node, ids[k]).human_owner_id
    assert owner("L2") == owner("L4") == a.id
    assert owner("L3") is None          # under bob's entry
    assert owner("orphan") is None      # no entry above it
    L2 = _db.session.get(Node, ids["L2"])
    assert not can_user_access_node(L2, b.id)
    visible = {n.id for n in Node.query.filter(
        accessible_nodes_filter(Node, b.id))}
    assert ids["L2"] not in visible and ids["L4"] not in visible
    assert ids["BL"] in visible
    nodes = _load_node_chain(_db.session.get(Node, ids["BL"]), b.id)
    assert [n.id for n in nodes] == [
        world.ids["A1"], world.ids["A2"], ids["L2"], ids["BL"]]
    assert [shown_as_deleted(n, b.id) for n in nodes] == [
        True, True, True, False]

    assert acc.restore_account(_db.session.get(User, a.id))
    _db.session.expire_all()
    assert owner("L2") == owner("L4") == a.id
    assert owner("L3") is None and owner("orphan") is None
    assert can_user_access_node(_db.session.get(Node, ids["L2"]), b.id)


def test_an_admin_deletes_their_own_account_on_the_account_page(
        app, world, stubs, monkeypatch):
    _dispatcher(monkeypatch, stubs)
    _add(User(username="second", approved=True, is_admin=True))
    _db.session.commit()
    c = _client(app, world.admin)
    for url in (f"/api/admin/users/{world.admin.id}/delete_account?dry_run=1",
                f"/api/admin/users/{world.admin.id}/delete_account"):
        r = c.post(url, json={"confirm_username": "admin"})
        assert r.status_code == 409 and r.get_json()["code"] == "own_account"
    assert UserDataPurge.query.count() == 0
    assert _db.session.get(User, world.admin.id).deleted_at is None


def test_the_data_cancel_does_not_undo_an_account_deletion(app, world, stubs):
    job = _schedule(world.alice)
    assert up.cancel_purge(world.alice.id, world.alice.id) is False
    assert _db.session.get(UserDataPurge, job.id).status == "scheduled"


def _thread_ids(c, node_id):
    def ids(n):
        return [n["id"]] + [i for ch in n["children"] for i in ids(ch)]
    return ids(c.get(f"/api/commons/node/{node_id}").get_json()["thread"])


def test_public_pages_answer_404_from_the_request_to_the_end(app, world, stubs):
    a, b = world.alice, world.bob
    a.public_sharing_enabled = b.public_sharing_enabled = True
    # Her public reply in bob's public thread.
    _db.session.get(Node, world.ids["A7"]).privacy_level = "public"
    _db.session.commit()
    c = app.test_client()
    assert c.get("/@alice/birds").status_code == 200
    assert c.get("/@alice").status_code == 200
    assert "/@alice/birds" in c.get("/sitemap.xml").get_data(as_text=True)
    assert c.get("/api/commons/permalink/alice/birds").status_code == 200
    assert world.ids["A7"] in _thread_ids(c, world.ids["B3"])

    job = _schedule(a)
    assert world.ids["A7"] not in _thread_ids(c, world.ids["B3"])
    for url in ("/@alice/birds", "/@alice", "/@alice/feed.xml",
                f"/node/{world.ids['A1']}", "/api/commons/permalink/alice/birds",
                f"/api/commons/node/{world.ids['A1']}"):
        assert c.get(url).status_code == 404, url
    assert "/@alice" not in c.get("/sitemap.xml").get_data(as_text=True)
    # Bob's public reply still renders on its own.
    assert c.get(f"/api/commons/node/{world.ids['B1']}").status_code == 200

    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    for url in ("/@alice/birds", "/@alice", "/@alice/feed.xml",
                f"/node/{world.ids['A1']}", "/api/commons/permalink/alice/birds",
                f"/api/commons/node/{world.ids['A1']}"):
        assert c.get(url).status_code in (404, 410), url
    assert c.get("/sitemap.xml").status_code == 200
    assert c.get(f"/api/commons/node/{world.ids['B1']}").status_code == 200


# ── Restore ─────────────────────────────────────────────────────────────

def _sign_in_by_link(c, mail):
    from flask import g
    g.pop("_login_user", None)   # the fixture's app context keeps it
    assert c.post("/auth/magic-link/send", buffered=True,
                  json={"email": "alice@example.com"}).status_code == 200
    token = re.search(r"token=(\S+)", mail[-1][2]).group(1)
    return c.get(f"/auth/magic-link/verify?token={token}")


def test_signing_in_during_the_grace_period_offers_a_restore(
        app, world, stubs, mail):
    a = world.alice
    job = _schedule(a)
    c = app.test_client()
    r = _sign_in_by_link(c, mail)
    assert r.status_code == 302
    assert r.headers["Location"] == f"{FRONTEND}/account-restore"
    # Not signed in: only the question is open.
    assert c.get("/api/account/data").status_code == 401
    r = c.get("/api/account/restore")
    assert r.status_code == 200
    offer = r.get_json()
    assert offer["username"] == "alice" and offer["restorable"] is True
    assert offer["delete_on"]
    # The iPhone's unsent audio is kept under the account id (#777).
    assert offer["user_id"] == a.id

    r = c.post("/api/account/restore")
    assert r.status_code == 200 and r.get_json()["status"] == "restored"
    assert c.get("/api/account/data").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(User, a.id).deleted_at is None
    assert _db.session.get(UserDataPurge, job.id).status == "cancelled"
    assert up.dispatch_due_jobs(lambda j, t: pytest.fail("restored"),
                                now=datetime.utcnow() + timedelta(days=40)) == []


def test_signing_in_with_x_offers_a_restore(app, world, stubs, monkeypatch):
    import backend.routes.auth as auth
    fake = MagicMock()
    fake.authorized = True
    fake.get.return_value = MagicMock(
        ok=True, json=lambda: {"id": 1001, "screen_name": "alicebirds"})
    monkeypatch.setattr(auth, "twitter", fake)
    _schedule(world.alice)
    c = app.test_client()
    r = c.get("/auth/login")
    assert r.status_code == 302
    assert r.headers["Location"] == f"{FRONTEND}/account-restore"
    assert c.get("/api/account/data").status_code == 401
    offer = c.get("/api/account/restore").get_json()
    assert offer["username"] == "alice"
    # No "Delete all my writing" was waiting: no writing comes back.
    assert offer["writing_comes_back"] is False


def test_keeping_it_deleted_drops_the_offer(app, world, stubs, mail):
    _schedule(world.alice)
    c = app.test_client()
    _sign_in_by_link(c, mail)
    assert c.post("/api/account/restore/decline").status_code == 200
    assert c.get("/api/account/restore").status_code == 404
    assert c.post("/api/account/restore").status_code == 404
    assert _db.session.get(User, world.alice.id).deleted_at is not None


def test_the_offer_is_short_lived(app, world, stubs, mail):
    _schedule(world.alice)
    c = app.test_client()
    _sign_in_by_link(c, mail)
    with c.session_transaction() as s:
        offer = dict(s[acc.RESTORE_SESSION_KEY])
        offer["at"] = time.time() - acc.RESTORE_OFFER_SECONDS - 1
        s[acc.RESTORE_SESSION_KEY] = offer
    assert c.get("/api/account/restore").status_code == 404


def test_no_restore_once_the_deletion_has_started(app, world, stubs, mail):
    job = _schedule(world.alice)
    c = app.test_client()
    _sign_in_by_link(c, mail)
    assert up.claim_job(job.id, "runner", now=job.scheduled_for)
    assert c.get("/api/account/restore").get_json()["restorable"] is False
    r = c.post("/api/account/restore")
    assert r.status_code == 409 and r.get_json()["code"] == "already_started"
    assert _db.session.get(User, world.alice.id).deleted_at is not None
    assert c.get("/api/account/data").status_code == 401


# ── What a deleted account's sign-in is told (#777) ─────────────────────
# The iPhone keeps audio it has not sent under the account it was recorded
# under; the 401 says until when the account can be restored.

def _get(c, path):
    """A request from client *c* alone (flask-login caches the user on
    the fixture's shared ``g``)."""
    from flask import g
    g.pop("_login_user", None)
    return c.get(path)


def test_a_deleted_accounts_sign_in_says_until_when_it_can_be_restored(
        app, world, stubs, mail):
    from flask_login.utils import encode_cookie
    from backend.utils.timefmt import iso_utc
    a = world.alice
    phone = _client(app, a)
    # A phone whose session ended keeps only the remember cookie.
    remembered = app.test_client()
    remembered.set_cookie("remember_token", encode_cookie(str(a.id)))
    assert _get(phone, "/api/account/data").status_code == 200
    assert _get(remembered, "/api/account/data").status_code == 200

    job = _schedule(a)
    for c in (phone, remembered):
        r = _get(c, "/api/account/data")
        assert r.status_code == 401
        assert r.get_json() == {
            "error": "Unauthorized", "code": "account_deleted",
            "user_id": a.id, "delete_on": iso_utc(job.scheduled_for),
            "restorable": True}
    # A request without a sign-in, and a forged remember cookie, get the
    # plain answer; another account's sign-in still works.
    assert _get(app.test_client(), "/api/account/data").get_json() == {
        "error": "Unauthorized"}
    forged = app.test_client()
    forged.set_cookie("remember_token", f"{a.id}|0000")
    assert _get(forged, "/api/account/data").get_json() == {
        "error": "Unauthorized"}
    assert _get(_client(app, world.bob), "/api/account/data").status_code == 200

    # Once the deletion has started, it can no longer be undone.
    assert up.claim_job(job.id, "runner", now=job.scheduled_for)
    body = _get(phone, "/api/account/data").get_json()
    assert body["restorable"] is False
    assert body["delete_on"] == iso_utc(job.scheduled_for)


def test_a_restored_accounts_old_sign_in_stays_ended(app, world, stubs, mail):
    """A restore signs in only the browser that restored the account
    (A.153): a sign-in from before the deletion gets the plain 401, and the
    phone signs in again (its unsent audio waits for that, #763)."""
    a = world.alice
    phone = _client(app, a)
    _schedule(a)
    assert _get(phone, "/api/account/data").get_json()["restorable"] is True
    assert acc.restore_account(_db.session.get(User, a.id))
    assert _get(phone, "/api/account/data").get_json() == {
        "error": "Unauthorized"}


def test_the_sign_in_of_an_account_deleted_for_good_says_so(
        app, world, stubs, mail):
    a = world.alice
    a_id = a.id
    phone = _client(app, a)
    job = _schedule(a)
    assert _run_due(job, datetime.utcnow() + timedelta(days=30, minutes=1)) \
        == "done"
    _db.session.expire_all()
    assert _db.session.get(User, a_id) is None
    r = _get(phone, "/api/account/data")
    assert r.status_code == 401
    assert r.get_json() == {
        "error": "Unauthorized", "code": "account_deleted",
        "user_id": a_id, "delete_on": None, "restorable": False}


# Starting a sign-in forgets an unanswered offer from an earlier one: Back
# to the restore page after another sign-in began finds nothing to restore.

def _x_answers(monkeypatch, x_id=1001, handle="alicebirds"):
    """X's HTTP answers for a round trip through flask-dance's real
    views: one authorization, by the X account *x_id*."""
    import json
    import requests

    def fetch_token(self, url, **kw):
        token = ({"oauth_token": "REQ-1", "oauth_token_secret": "rs",
                  "oauth_callback_confirmed": "true"}
                 if "request_token" in url
                 else {"oauth_token": "ACCESS-1", "oauth_token_secret": "as"})
        self._populate_attributes(token)
        return token

    def send(self, prep, **kw):
        resp = requests.Response()
        resp.status_code = 200
        resp._content = json.dumps({"id": x_id, "screen_name": handle}).encode()
        return resp

    monkeypatch.setattr(
        "requests_oauthlib.OAuth1Session._fetch_token", fetch_token)
    monkeypatch.setattr("requests.sessions.Session.send", send)


def _offer(c, mail, monkeypatch, by):
    """Alice, her account deleted, signs in: the restore offer, unanswered."""
    if by == "email":
        r = _sign_in_by_link(c, mail)
    else:
        _x_answers(monkeypatch)
        start = c.get("/auth/login?next=%2Fnode%2F5")
        assert start.headers["Location"].endswith("/auth/twitter")
        c.get("/auth/twitter")
        back = c.get("/auth/twitter/authorized?oauth_token=REQ-1&oauth_verifier=V")
        assert back.headers["Location"].endswith("/auth/login")
        r = c.get("/auth/login")
    assert r.headers["Location"] == f"{FRONTEND}/account-restore"
    assert c.get("/api/account/restore").status_code == 200


@pytest.mark.parametrize("by", ["email", "x"])
@pytest.mark.parametrize("start", ["x", "x without a page", "email"])
def test_a_new_sign_in_forgets_an_unanswered_restore_offer(
        app, world, stubs, mail, monkeypatch, by, start):
    _with_x_sign_in(app)
    _schedule(world.alice)
    c = app.test_client()
    _offer(c, mail, monkeypatch, by)
    if start == "email":
        assert c.post("/auth/magic-link/send", buffered=True,
                      json={"email": "bob@example.com"}).status_code == 200
    else:
        r = c.get("/auth/login?next=%2Fnode%2F6" if start == "x"
                  else "/auth/login")
        assert r.headers["Location"].endswith("/auth/twitter")
    # Back to the restore page: nothing to restore, nothing signed in.
    assert c.get("/api/account/restore").status_code == 404
    assert c.post("/api/account/restore").status_code == 404
    assert _db.session.get(User, world.alice.id).deleted_at is not None
    assert c.get("/api/account/data").status_code == 401


@pytest.mark.parametrize("by", ["email", "x"])
def test_control_restore_right_after_the_offer(
        app, world, stubs, mail, monkeypatch, by):
    """Control: with no new sign-in in between, Restore restores the
    account and signs in to it, on the way to the page the sign-in
    started on."""
    _with_x_sign_in(app)
    _schedule(world.alice)
    c = app.test_client()
    _offer(c, mail, monkeypatch, by)
    r = c.post("/api/account/restore")
    assert r.status_code == 200 and r.get_json()["status"] == "restored"
    assert r.get_json()["next"] == ("/node/5" if by == "x" else "/")
    assert c.get("/api/account/data").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(User, world.alice.id).deleted_at is None


# ── The purge and the identity layer ────────────────────────────────────

def test_a_stripe_customer_without_a_key_does_not_hold_the_deletion(
        app, world, stubs, mail, monkeypatch):
    # Payments (#438): with no Stripe key on the server, waiting for
    # Stripe would never end. The deletion finishes and its counts say
    # the customer is left at Stripe (the log names it for an admin).
    a = world.alice
    a_id = a.id
    a.stripe_customer_id = "cus_hers"
    a.stripe_subscription_id = "sub_hers_live"
    a.subscription_status = "active"
    a.subscription_level = "standard"
    _db.session.commit()
    monkeypatch.setitem(app.config, "STRIPE_SECRET_KEY", None)
    job = _schedule(a)
    assert _run_due(job, datetime.utcnow() + timedelta(days=30, minutes=1)) \
        == "done"
    _db.session.expire_all()
    assert _db.session.get(User, a_id) is None
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "done"
    assert job.counts["stripe_not_removed_no_key"] == 1

def test_after_the_grace_period_nothing_of_the_account_is_left(
        app, world, stubs, mail):
    a, b = world.alice, world.bob
    a_id = a.id
    _add(UsernameHistory(user_id=a_id, old_username="alice_old"))
    w_poll = _add(Poll(question="Hers?", created_by=a_id))
    # Payments (#438): a code she made, its use by her (the count stays),
    # a code she tried and a checkout she opened.
    code = _add(DiscountCode(code="HERS-1", created_by_id=a_id))
    _add(DiscountRedemption(code_id=code.id, user_id=a_id,
                            stripe_subscription_id="sub_hers"))
    _add(DiscountCodeAttempt(user_id=a_id, ok=False))
    _add(CheckoutSession(id="cs_hers", user_id=a_id, level="standard"))
    # One trial per card (#697): her trial card's mark.
    from backend.models import BillingRequest, TrialCard
    _add(TrialCard(card_hash="h" * 64, user_id=a_id))
    # The counts behind the checkout limit (#697): deleted with her.
    _add(BillingRequest(user_id=a_id, kind="checkout"))
    # A Connect code of the Chrome clipper (A.175): deleted with her.
    from backend.models import ClipperConnectCode
    _add(ClipperConnectCode(user_id=a_id, code_hash="c" * 64,
                            challenge="d" * 43,
                            expires_at=datetime.utcnow() + timedelta(minutes=2)))
    B3 = _db.session.get(Node, world.ids["B3"])
    B3.pinned_by, B3.pinned_at = a_id, T0
    _db.session.commit()
    job = _schedule(a)
    now = datetime.utcnow()

    # Nothing during the grace period.
    assert up.dispatch_due_jobs(lambda j, t: pytest.fail("early"),
                                now=now + timedelta(days=29)) == []
    assert Node.query.filter_by(user_id=a_id).count() == 7

    assert _run_due(job, now + timedelta(days=30, minutes=1)) == "done"
    _db.session.expire_all()
    assert _db.session.get(User, a_id) is None
    # Verified by counting: no column anywhere names her any more.
    for table, col in _user_columns():
        n = _db.session.query(_db.func.count()).select_from(table).filter(
            col == a_id).scalar()
        assert n == 0, f"{table.name}.{col.name}"
    assert acc.references_to_user(a_id) == {}
    for model in (up.ProfileBatchJob, up.PollDraftBatchJob,
                  up.ExternalDigestBatchJob, up.RecentContextBatchJob):
        for j in model.query:
            assert all(i.get("user_id") != a_id for i in j.items or []), model
    # The job row stays, with ids and counts only.
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "done" and job.user_id == a_id
    # The code's use is still counted, without her.
    red = DiscountRedemption.query.filter_by(
        stripe_subscription_id="sub_hers").one()
    assert red.user_id is None and red.state == "redeemed"
    assert _db.session.get(CheckoutSession, "cs_hers") is None
    # The card's mark stays, without her: the card has had its trial.
    mark = TrialCard.query.filter_by(card_hash="h" * 64).one()
    assert mark.user_id is None and mark.created_at is not None
    assert job.counts["user"] == 1 and job.counts["node"] == 6
    assert all(isinstance(v, int) for v in job.counts.values())

    # Her tombstones stay for bob's replies, without her.
    erased = User.query.filter_by(username=ERASED_SYSTEM_USERNAME).one()
    for k in ("A1", "A4", "A5"):
        n = _db.session.get(Node, world.ids[k])
        assert (n.user_id, n.human_owner_id) == (erased.id, erased.id), k
        assert n.content is None and n.deleted_at is not None
    assert _db.session.get(Node, world.ids["B1"]).parent_id == world.ids["A1"]
    assert _db.session.get(Node, world.ids["B2"]).parent_id == world.ids["A5"]
    # Other rows that named her lose only that column.
    B3 = _db.session.get(Node, world.ids["B3"])
    assert B3.pinned_by is None and B3.pinned_at == T0
    assert _db.session.get(Poll, w_poll.id).created_by is None
    assert UsernameHistory.query.count() == 0

    # Her handles are kept from new accounts.
    from backend.utils.reserved_usernames import (
        derive_available_username, validate_username)
    assert validate_username("alice") == "That username is reserved."
    assert validate_username("ALICE_OLD") == "That username is reserved."
    assert derive_available_username("alice") == "alice2"
    row = ReleasedUsername.query.filter_by(username="alice").one()
    assert row.reserved_until - row.released_at == timedelta(
        days=acc.USERNAME_RESERVE_DAYS)
    # The confirmation goes to the address she had.
    assert mail[-1][:2] == ("alice@example.com",
                            "Your Loore account is deleted forever")
    assert "Copies in our backups are erased within 30 days." in mail[-1][2]
    assert b.username == "bob"


def test_other_users_data_is_untouched(app, world, stubs):
    before = _bob_snapshot(world)
    job = _schedule(world.alice)
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    after = _bob_snapshot(world)
    # The same columns as the data purge clears (#268), and nothing else.
    for row in before["nodes"]:
        if row["id"] == world.ids["B4"]:
            row["linked_node_id"] = None
            row["continuation_node_id"] = None
    for row in before["drafts"]:
        if row["id"] == world.DB1.id:
            row["parent_id"] = None
            row["privacy_level"] = None  # chosen for that thread (A.245)
    for row in before["shares"]:
        if row["id"] == world.SB.id:
            row["source_node_id"] = None
    assert after == before
    assert _db.session.get(Draft, world.DB1.id).updated_at == T0
    assert _db.session.get(ShareDraft, world.SB.id).updated_at == T0
    for f in world.files_bob:
        assert f.exists(), f
    for f in world.files_alice:
        assert not f.exists(), f


def test_the_deletion_never_decrypts(app, world, stubs, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("the deletion decrypted content")
    import backend.utils.encryption as enc
    monkeypatch.setattr(enc, "decrypt_content", boom)
    monkeypatch.setattr(_real_backend_models, "decrypt_content", boom)
    acc.count_account_data(world.alice.id)
    job = _schedule(world.alice)
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    assert _db.session.get(User, world.alice.id) is None


def test_a_leftover_reference_fails_the_run_and_keeps_the_account(
        app, world, stubs, monkeypatch):
    """If anything still points at the account after the identity layer,
    the run fails (retried, then marked failed) and the user row stays."""
    real = acc.references_to_user
    monkeypatch.setattr(acc, "references_to_user",
                        lambda uid: {"some_table.user_id": 1})
    job = _schedule(world.alice)
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "error"
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "running" and job.error.startswith("PurgeIncomplete")
    assert _db.session.get(User, world.alice.id) is not None
    monkeypatch.setattr(acc, "references_to_user", real)
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "done"
    assert _db.session.get(User, world.alice.id) is None


def test_a_waiting_writing_deletion_becomes_the_account_deletion(
        app, world, stubs):
    a = world.alice
    data_job, _ = up.schedule_purge(a, requested_by_id=a.id, source="self",
                                    at=datetime.utcnow() + timedelta(days=3))
    job = _schedule(a)
    assert job.id == data_job.id and UserDataPurge.query.count() == 1
    assert job.delete_account
    # The account's deletion takes everything, not only what the writing
    # request hid (#268 rework).
    assert job.scope == "all"
    assert up.scope_of(job).everything
    assert job.scheduled_for > datetime.utcnow() + timedelta(days=29)
    # Restoring cancels both, and the writing the first request hid
    # comes back (Peter, 2026-10-09: restore undoes the soft deletion).
    from backend.models import UserDataPurgeHidden, UserProfile
    assert UserProfile.query.filter_by(user_id=a.id).count() == 0
    assert acc.restore_offer(_db.session.get(User, a.id))[
        "writing_comes_back"] is True
    assert acc.restore_account(_db.session.get(User, a.id))
    assert _db.session.get(UserDataPurge, job.id).status == "cancelled"
    assert UserDataPurgeHidden.query.count() == 0
    assert UserProfile.query.filter_by(user_id=a.id).count() == 2
    assert _db.session.get(Node, world.ids["A2"]).deleted_at is None


def _two_batches(world, monkeypatch):
    """Alice deletes her writing, writes an entry and a todo list, and
    deletes all her writing again ten days later (Peter, 2026-10-15: one
    job, one date). Returns (job, the entry's id, the todo's id)."""
    from backend.models import UserTodo
    a = world.alice
    t1 = datetime.utcnow() + timedelta(minutes=1)
    monkeypatch.setattr(up, "_now", lambda: t1)
    job, _ = up.schedule_purge(a, requested_by_id=a.id, source="self")
    n = _node(a, owner=a.id, text="written since")
    todo = _add(UserTodo(user_id=a.id, content="since", generated_by="user"))
    _db.session.commit()
    t2 = t1 + timedelta(days=10)
    monkeypatch.setattr(up, "_now", lambda: t2)
    again, extended = up.schedule_purge(a, requested_by_id=a.id,
                                        source="self", extend_waiting=True)
    assert extended and again.id == job.id
    assert again.requested_at == t2
    assert _db.session.get(Node, n.id).deleted_at == t2
    monkeypatch.setattr(up, "_now", datetime.utcnow)
    return again, n.id, todo.id


def test_an_account_deletion_takes_over_both_batches_and_restores_both(
        app, world, stubs, monkeypatch):
    from backend.models import UserDataPurgeHidden, UserProfile, UserTodo
    a = world.alice
    data_job, since_node, since_todo = _two_batches(world, monkeypatch)
    hidden = UserDataPurgeHidden.query.filter_by(job_id=data_job.id).count()
    asked, due = data_job.requested_at, data_job.scheduled_for

    job = _schedule(a)
    assert job.id == data_job.id and job.delete_account
    assert UserDataPurge.query.count() == 1
    # What it replaced is the one waiting request, with its new dates.
    assert job.replaced["requested_at"] == asked.isoformat()
    assert job.replaced["scheduled_for"] == due.isoformat()
    assert UserDataPurgeHidden.query.filter_by(job_id=job.id).count() == hidden
    assert acc.restore_offer(_db.session.get(User, a.id))[
        "writing_comes_back"] is True

    # Restoring the account brings back both batches.
    assert acc.restore_account(_db.session.get(User, a.id))
    _db.session.expire_all()
    assert _db.session.get(UserDataPurge, job.id).status == "cancelled"
    assert UserDataPurgeHidden.query.count() == 0
    assert _db.session.get(Node, world.ids["A2"]).deleted_at is None
    assert _db.session.get(Node, since_node).deleted_at is None
    assert UserProfile.query.filter_by(user_id=a.id).count() == 2
    assert _db.session.get(UserTodo, since_todo) is not None


def test_the_admins_undo_of_a_takeover_keeps_both_batches_hidden(
        app, world, stubs, monkeypatch, mail):
    """The admin deletes the account after her second request, then
    presses Undo: her writing deletion comes back with both batches still
    hidden and hers to restore; she restores both."""
    from backend.models import UserDataPurgeHidden, UserTodo
    _dispatcher(monkeypatch, stubs)
    a = world.alice
    data_job, since_node, since_todo = _two_batches(world, monkeypatch)
    hidden = UserDataPurgeHidden.query.filter_by(job_id=data_job.id).count()
    asked = data_job.requested_at

    job = _admin_delete(app, world)
    assert job.id == data_job.id
    r = _client(app, world.admin).post(
        f"/api/admin/users/{a.id}/undo_deletion", json={"job_id": job.id})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    job = _db.session.get(UserDataPurge, data_job.id)
    assert job.status == "scheduled" and not job.delete_account
    assert job.scope == "hidden" and job.source == "self"
    assert job.requested_at == asked
    assert UserDataPurgeHidden.query.filter_by(job_id=job.id).count() == hidden
    assert _db.session.get(Node, since_node).deleted_at is not None
    assert UserTodo.query.filter_by(user_id=a.id).count() == 0

    assert up.cancel_purge(a.id, a.id)
    _db.session.expire_all()
    assert _db.session.get(Node, since_node).deleted_at is None
    assert _db.session.get(Node, world.ids["A2"]).deleted_at is None
    assert _db.session.get(UserTodo, since_todo) is not None
    assert UserDataPurgeHidden.query.count() == 0


def test_an_undo_after_the_writing_deletions_old_date_keeps_it_restorable(
        app, world, stubs, monkeypatch, mail):
    """Her "Delete all my writing" is due 31 Oct; the admin deletes the
    account on 30 Oct (due 29 Nov) and presses Undo on 5 Nov. The writing
    deletion comes back due 29 Nov, the date she was told last: still
    restorable after the Undo, and purged only after that date."""
    from backend.models import Node, UserDataPurgeHidden, UserProfile
    _dispatcher(monkeypatch, stubs)
    a = world.alice
    oct30 = datetime(2026, 10, 30, 12, 0)
    monkeypatch.setattr(up, "_now", lambda: oct30 - timedelta(days=29))
    data_job, _ = up.schedule_purge(a, requested_by_id=a.id, source="self")
    assert data_job.scheduled_for == datetime(2026, 10, 31, 12, 0)
    monkeypatch.setattr(acc, "_now", lambda: oct30)
    job = _admin_delete(app, world)
    nov29 = oct30 + timedelta(days=acc.ACCOUNT_DELETION_GRACE_DAYS)
    assert job.scheduled_for == nov29

    # 5 Nov: the admin undoes the account deletion.
    r = _client(app, world.admin).post(
        f"/api/admin/users/{a.id}/undo_deletion", json={"job_id": job.id})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    job = _db.session.get(UserDataPurge, data_job.id)
    assert job.status == "scheduled" and not job.delete_account
    assert job.scheduled_for == nov29
    # The beat on 5 Nov (and on any day before 29 Nov) does not take it.
    nov5 = datetime(2026, 11, 5, 12, 0)
    for day in (nov5, nov29 - timedelta(minutes=1)):
        assert up.dispatch_due_jobs(lambda j, t: pytest.fail("too early"),
                                    now=day) == []
    # Still restorable: the writing is hidden, nothing is deleted.
    assert up.deletion_status(a.id)["restorable"] is True
    assert UserProfile.query.filter_by(user_id=a.id).count() == 0
    hidden = UserDataPurgeHidden.query.filter_by(job_id=job.id).count()
    assert hidden > 0
    a2_id = world.ids["A2"]
    assert _db.session.get(Node, a2_id).deleted_at is not None

    # After 29 Nov the purge runs and deletes what it hid.
    tokens = []
    assert up.dispatch_due_jobs(lambda j, t: tokens.append(t),
                                now=nov29 + timedelta(minutes=1)) == [job.id]
    assert up.run_purge_job(job.id, tokens[0]) == "done"
    _db.session.expire_all()
    assert _db.session.get(Node, a2_id) is None
    assert _db.session.get(User, a.id).deleted_at is None


def test_released_handles_are_forgotten_after_the_reservation(app, world):
    now = datetime.utcnow()
    _add(ReleasedUsername(username="gone", released_at=now - timedelta(days=400),
                          reserved_until=now - timedelta(days=35)))
    _add(ReleasedUsername(username="recent", released_at=now,
                          reserved_until=now + timedelta(days=300)))
    _db.session.commit()
    from backend.utils.reserved_usernames import validate_username
    assert validate_username("gone") is None
    assert validate_username("recent") == "That username is reserved."
    assert acc.release_expired_usernames() == 1
    assert [r.username for r in ReleasedUsername.query] == ["recent"]


# ── Refusals ────────────────────────────────────────────────────────────

def test_the_last_admin_cannot_be_deleted(app, world, stubs, monkeypatch):
    _dispatcher(monkeypatch, stubs)
    admin = world.admin
    c = _client(app, admin)
    r = c.post("/api/account/delete", json={"confirm": "admin"})
    assert r.status_code == 409 and r.get_json()["code"] == "last_admin"
    assert _db.session.get(User, admin.id).deleted_at is None

    second = _add(User(username="second", approved=True, is_admin=True))
    _db.session.commit()
    # With another live admin it works...
    r = c.post("/api/account/delete", json={"confirm": "admin"})
    assert r.status_code == 202
    # ...and then the other one is the last.
    c2 = _client(app, second)
    r = c2.post("/api/account/delete", json={"confirm": "second"})
    assert r.status_code == 409 and r.get_json()["code"] == "last_admin"
    assert acc.deletion_refusal(_db.session.get(User, second.id))[0] == "last_admin"
    # The admin endpoint never acts on the caller's own account.
    r = c2.post(f"/api/admin/users/{second.id}/delete_account",
                json={"confirm_username": "second"})
    assert r.status_code == 409 and r.get_json()["code"] == "own_account"


def test_the_last_admin_check_reads_the_admins_under_the_lock(
        app, world, stubs, monkeypatch):
    """Two admins deleting at the same moment: the second request reads
    the other admins after it holds the row locks, so it sees the first
    one's deletion and is refused, and nothing of its own changes."""
    second = _add(User(username="second", approved=True, is_admin=True))
    _db.session.commit()
    real_active_job = acc.active_job

    def the_other_admin_was_deleted_meanwhile(user_id):
        # What the request finds once it holds the locks: the other
        # admin's deletion committed while it waited.
        _db.session.get(User, second.id).deleted_at = datetime.utcnow()
        _db.session.flush()
        return real_active_job(user_id)
    monkeypatch.setattr(acc, "active_job",
                        the_other_admin_was_deleted_meanwhile)
    with pytest.raises(acc.AccountDeletionRefused) as refused:
        _schedule(world.admin)
    assert refused.value.code == "last_admin"
    _db.session.expire_all()
    assert _db.session.get(User, world.admin.id).deleted_at is None
    assert UserDataPurge.query.count() == 0


def _admin_delete(app, world, user=None):
    user = user or world.alice
    r = _client(app, world.admin).post(
        f"/api/admin/users/{user.id}/delete_account",
        json={"confirm_username": user.username})
    assert r.status_code == 202, r.get_json()
    return _db.session.get(UserDataPurge, r.get_json()["job"]["id"])


def test_an_admins_deletion_is_restored_by_signing_in(
        app, world, stubs, monkeypatch, mail):
    """Peter, 2026-10-13: the admin's deletion works the same as the
    user's own. The account is hidden at once, due after the grace
    period, the address gets the same notice, and signing in offers the
    restore."""
    _dispatcher(monkeypatch, stubs)
    job = _admin_delete(app, world)
    assert job.status == "scheduled" and job.source == "admin"
    assert job.delete_account and job.replaced is None
    assert job.scheduled_for > datetime.utcnow() + timedelta(
        days=acc.ACCOUNT_DELETION_GRACE_DAYS - 1)
    assert stubs.dispatched == []
    assert _db.session.get(User, world.alice.id).deleted_at is not None
    to, subject, text = mail[-1]
    assert to == "alice@example.com"
    assert subject == "Your Loore account is deleted"
    assert "sign in to Loore and choose Restore" in text
    assert "A Loore admin deleted this account." in text

    c = app.test_client()
    _sign_in_by_link(c, mail)
    assert c.get("/api/account/restore").get_json()["restorable"] is True
    r = c.post("/api/account/restore")
    assert r.status_code == 200 and r.get_json()["status"] == "restored"
    _db.session.expire_all()
    assert _db.session.get(User, world.alice.id).deleted_at is None
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "cancelled" and job.cancelled_by_id == world.alice.id
    assert up.dispatch_due_jobs(lambda j, t: pytest.fail("restored"),
                                now=datetime.utcnow() + timedelta(days=40)) == []


def test_the_admins_undo_restores_the_account(
        app, world, stubs, monkeypatch, mail):
    _dispatcher(monkeypatch, stubs)
    job = _admin_delete(app, world)
    admin = _client(app, world.admin)
    r = admin.post(f"/api/admin/users/{world.alice.id}/undo_deletion",
                   json={"job_id": job.id})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["job"] is None
    _db.session.expire_all()
    assert _db.session.get(User, world.alice.id).deleted_at is None
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "cancelled"
    assert job.cancelled_by_id == world.admin.id
    # She signs in as usual again.
    c = app.test_client()
    r = _sign_in_by_link(c, mail)
    assert r.headers["Location"] != f"{FRONTEND}/account-restore"
    assert c.get("/api/account/data").status_code == 200


def test_the_admin_cannot_undo_her_own_account_deletion(app, world, stubs):
    job = _schedule(world.alice)
    r = _client(app, world.admin).post(
        f"/api/admin/users/{world.alice.id}/undo_deletion",
        json={"job_id": job.id})
    assert r.status_code == 409 and r.get_json()["code"] == "users_own"
    assert acc.undo_admin_deletion(job.id, world.admin.id) is False
    _db.session.expire_all()
    assert _db.session.get(User, world.alice.id).deleted_at is not None
    assert _db.session.get(UserDataPurge, job.id).status == "scheduled"


def test_no_undo_once_the_admins_deletion_has_started(
        app, world, stubs, monkeypatch, mail):
    _dispatcher(monkeypatch, stubs)
    job = _admin_delete(app, world)
    tokens = []
    up.dispatch_due_jobs(lambda j, t: tokens.append(t),
                         now=job.scheduled_for + timedelta(minutes=1))
    assert tokens
    r = _client(app, world.admin).post(
        f"/api/admin/users/{world.alice.id}/undo_deletion",
        json={"job_id": job.id})
    assert r.status_code == 409 and r.get_json()["code"] == "already_running"
    c = app.test_client()
    _sign_in_by_link(c, mail)
    assert c.get("/api/account/restore").get_json()["restorable"] is False
    assert up.run_purge_job(job.id, tokens[-1]) == "done"
    assert _db.session.get(User, world.alice.id) is None


@pytest.mark.parametrize("writing_source", ["self", "admin"])
def test_the_admins_undo_puts_back_the_writing_deletion_it_replaced(
        app, world, stubs, monkeypatch, mail, writing_source):
    """An admin's account deletion that replaced a waiting "Delete all my
    writing" is undone into that request as it was: the account is live,
    the writing stays hidden with its own date, and her own request stays
    hers to restore (the admin's stays undoable)."""
    from backend.models import UserDataPurgeHidden, UserProfile
    _dispatcher(monkeypatch, stubs)
    a = world.alice
    requester = a.id if writing_source == "self" else world.admin.id
    data_job, _ = up.schedule_purge(a, requested_by_id=requester,
                                    source=writing_source,
                                    at=datetime.utcnow() + timedelta(days=3))
    due, asked = data_job.scheduled_for, data_job.requested_at
    hidden = UserDataPurgeHidden.query.count()
    assert hidden > 0

    job = _admin_delete(app, world)
    assert job.id == data_job.id and job.delete_account
    assert job.source == "admin" and job.scope == "all"
    assert job.replaced["source"] == writing_source
    account_due = job.scheduled_for

    r = _client(app, world.admin).post(
        f"/api/admin/users/{a.id}/undo_deletion", json={"job_id": job.id})
    assert r.status_code == 200, r.get_json()
    row = r.get_json()["job"]
    assert row["id"] == job.id and row["delete_account"] is False
    assert row["undoable"] is (writing_source == "admin")
    _db.session.expire_all()
    assert _db.session.get(User, a.id).deleted_at is None
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "scheduled" and not job.delete_account
    assert job.scope == "hidden" and job.source == writing_source
    assert job.requested_by_id == requester
    # Never earlier than the account deletion's date, which she was told
    # last (her own was in 3 days).
    assert job.scheduled_for == account_due > due
    assert job.requested_at == asked
    assert job.replaced is None
    # The writing is still hidden, with its records.
    assert UserDataPurgeHidden.query.count() == hidden
    assert UserProfile.query.filter_by(user_id=a.id).count() == 0
    assert up.deletion_status(a.id)["restorable"] is True
    # She restores it herself, as before the account deletion.
    assert up.cancel_purge(a.id, a.id)
    assert UserProfile.query.filter_by(user_id=a.id).count() == 2


def test_the_last_admin_is_also_checked_when_the_deletion_runs(
        app, world, stubs):
    second = _add(User(username="second", approved=True, is_admin=True))
    _db.session.commit()
    job = _schedule(second)
    admin = _db.session.get(User, world.admin.id)
    admin.deleted_at = datetime.utcnow()     # meanwhile hidden as well
    _db.session.commit()
    assert _run_due(job, datetime.utcnow() + timedelta(days=31)) == "refused"
    assert _db.session.get(User, second.id) is not None
    assert _db.session.get(UserDataPurge, job.id).status == "failed"


def test_ai_and_system_accounts_are_refused(app, world, stubs):
    from backend.utils.system_accounts import get_erased_system_user
    erased = get_erased_system_user()
    c = _client(app, world.admin)
    for target in (world.llm, erased):
        for url in (f"/api/admin/users/{target.id}/delete_account?dry_run=1",
                    f"/api/admin/users/{target.id}/delete_account"):
            r = c.post(url, json={"confirm_username": target.username})
            assert r.status_code == 409 and r.get_json()["code"] == "refused"
        with pytest.raises(acc.AccountDeletionRefused):
            _schedule(target)
    assert UserDataPurge.query.count() == 0
    assert _db.session.get(User, world.llm.id).deleted_at is None


# ── Admin ───────────────────────────────────────────────────────────────

def test_admin_dry_run_shows_counts_only_then_deletes_after_the_grace(
        app, world, stubs, monkeypatch, mail):
    _dispatcher(monkeypatch, stubs)
    a_id = world.alice.id
    assert _client(app, world.bob).post(
        f"/api/admin/users/{a_id}/delete_account?dry_run=1").status_code == 403

    c = _client(app, world.admin)
    r = c.post(f"/api/admin/users/{a_id}/delete_account?dry_run=1")
    assert r.status_code == 200
    body = r.get_json()
    assert body["counts"]["node"] == 6 and body["counts"]["node_tombstoned"] == 3
    assert body["identity"] == {
        "user": 1, "username_history": 0, "api_token": 1,
        "changelog_read_state": 1, "node.pinned_by": 0, "poll.created_by": 0,
        "node_reattributed": 3}
    # Her public entry A1; her replies to bob's entries B3 and B2.
    assert body["blast_radius"] == {"public_nodes": 1, "replies_to_others": 2}
    text = r.get_data(as_text=True)
    for words in ("old root", "bob clip", "draft 2"):
        assert words not in text
    assert UserDataPurge.query.count() == 0
    assert _db.session.get(User, a_id).deleted_at is None

    r = c.post(f"/api/admin/users/{a_id}/delete_account",
               json={"confirm_username": "alic"})
    assert r.status_code == 400
    r = c.post(f"/api/admin/users/{a_id}/delete_account",
               json={"confirm_username": "alice"})
    assert r.status_code == 202
    job = UserDataPurge.query.one()
    assert job.delete_account and job.source == "admin"
    assert job.requested_by_id == world.admin.id
    assert job.scheduled_for > datetime.utcnow() + timedelta(
        days=acc.ACCOUNT_DELETION_GRACE_DAYS - 1)
    assert _db.session.get(User, a_id).deleted_at is not None
    assert stubs.dispatched == []
    r = c.get(f"/api/admin/users/{a_id}/purge_data")
    assert r.get_json()["job"]["undoable"] is True
    assert up.dispatch_due_jobs(lambda j, t: pytest.fail("too early"),
                                now=job.scheduled_for
                                - timedelta(minutes=1)) == []
    assert _run_due(job, job.scheduled_for + timedelta(minutes=1)) == "done"
    assert _db.session.get(User, a_id) is None
    r = c.get(f"/api/admin/users/{a_id}/purge_data")
    assert r.get_json()["job"]["delete_account"] is True
    assert r.get_json()["job"]["status"] == "done"


def test_admin_purge_data_does_not_bring_an_account_deletion_forward(
        app, world, stubs, monkeypatch):
    _dispatcher(monkeypatch, stubs)
    job = _schedule(world.alice)
    due = job.scheduled_for
    c = _client(app, world.admin)
    r = c.post(f"/api/admin/users/{world.alice.id}/purge_data",
               json={"confirm_username": "alice"})
    assert r.status_code == 409
    assert r.get_json()["code"] == "account_deletion_scheduled"
    job = _db.session.get(UserDataPurge, job.id)
    assert job.status == "scheduled" and job.scheduled_for == due
    assert stubs.dispatched == []


def test_admin_delete_leaves_the_users_own_deletion_as_it_is(
        app, world, stubs, monkeypatch):
    """The user's own account deletion already waits: the admin's request
    changes nothing (no earlier or later date, still hers to restore)."""
    _dispatcher(monkeypatch, stubs)
    job = _schedule(world.alice)
    due = job.scheduled_for
    c = _client(app, world.admin)
    r = c.post(f"/api/admin/users/{world.alice.id}/delete_account",
               json={"confirm_username": "alice"})
    assert r.status_code == 409
    assert r.get_json()["code"] == "already_scheduled"
    assert r.get_json()["job"]["id"] == job.id
    job = _db.session.get(UserDataPurge, job.id)
    assert UserDataPurge.query.count() == 1
    assert job.source == "self" and job.requested_by_id == world.alice.id
    assert job.status == "scheduled" and job.scheduled_for == due
    assert stubs.dispatched == []


def test_the_settings_reply_carries_the_same_user_as_the_dashboard(app, world):
    """The Account page replaces its user with the PUT reply; a reply
    without the deletion state hid the email confirmation, the X note and
    the writing-deletion date until the page was reloaded."""
    c = _client(app, world.alice)
    got = c.get("/api/dashboard/").get_json()["user"]
    r = c.put("/api/dashboard/user", json={"default_ai_usage": "chat"})
    assert r.status_code == 200
    put = r.get_json()["user"]
    assert "account_deletion" in put and "data_deletion" in put
    assert put["account_deletion"] == got["account_deletion"]
    assert put["data_deletion"] == got["data_deletion"]
    assert put["default_ai_usage"] == "chat"
    assert set(put) == set(got)


def test_the_emails_write_the_day_month_first():
    # Dates in words are month first everywhere (Peter, 2026-12-14).
    assert acc.format_day(datetime(2026, 11, 5, 9, 30)) == "November 5, 2026"
    assert acc.format_day(None) == ""
