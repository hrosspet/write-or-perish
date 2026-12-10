"""Tests for the nightly X bookmark refresh (#208).

Covers: revocation marking (dead refresh grant -> account parked, not
retried forever; transient errors re-raise), the revoked-account skip,
and the nightly fan-out (dispatches only connected, non-revoked accounts;
no-op without X_CLIENT_ID). Network + celery glue stubbed.
"""
import os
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
import requests  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    User, ExternalAccount, ExternalItem, APICostLog, UserNotification,
)


def _make_app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["X_CLIENT_ID"] = "client-id"
    _db.init_app(app)
    return app


# Import the REAL sync module against an identity-decorator celery stub
# and our test flask_app (mirrors test_retrieval_loop.py).
_app = _make_app()
_celery_stub = MagicMock()
_celery_stub.celery.task = lambda *a, **k: (lambda fn: fn)
_celery_stub.flask_app = _app


def _import_real_sync_module():
    import importlib
    glue = ("backend.celery_app", "backend.tasks.external_sync")
    saved = {k: sys.modules.get(k) for k in glue}
    sys.modules["backend.celery_app"] = _celery_stub
    sys.modules.pop("backend.tasks.external_sync", None)
    try:
        mod = importlib.import_module("backend.tasks.external_sync")
        if isinstance(mod, MagicMock):
            sys.modules.pop("backend.tasks.external_sync", None)
            mod = importlib.import_module("backend.tasks.external_sync")
        return mod
    finally:
        for _k, _v in saved.items():
            if _v is None:
                sys.modules.pop(_k, None)
            else:
                sys.modules[_k] = _v


_sync_mod = _import_real_sync_module()
assert not isinstance(_sync_mod, MagicMock)


class _FakeSelf:
    def update_state(self, *args, **kwargs):
        pass


@pytest.fixture
def app():
    saved_flask_app = _sync_mod.flask_app
    _sync_mod.flask_app = _app
    from datetime import datetime
    with _app.app_context():
        _db.create_all()
        # In use: an account nobody used for a month is paused (#647).
        user = User(username="tester", last_seen_at=datetime.utcnow())
        _db.session.add(user)
        _db.session.commit()
        yield _app
        _db.session.remove()
        _db.drop_all()
    _sync_mod.flask_app = saved_flask_app


def _mk_account(user_id, revoked=False, expired=True):
    from datetime import datetime, timedelta
    account = ExternalAccount(
        user_id=user_id, provider="twitter", external_user_id="42",
        handle="tester",
        # Expired token forces the refresh path when expired=True.
        token_expires_at=(datetime.utcnow() - timedelta(minutes=1)
                          if expired else
                          datetime.utcnow() + timedelta(hours=2)),
        revoked_at=(datetime.utcnow() if revoked else None),
    )
    account.set_tokens("access-token", "refresh-token")
    _db.session.add(account)
    _db.session.commit()
    return account


def _tz_at_hour(target_hour):
    """An IANA zone whose CURRENT local hour == target_hour, built from the
    fixed-offset Etc/GMT zones (POSIX-inverted signs: Etc/GMT+5 = UTC-5)."""
    from datetime import datetime
    x = (datetime.utcnow().hour - target_hour) % 24
    return f"Etc/GMT+{x}" if x <= 12 else f"Etc/GMT-{24 - x}"


def _http_error(status, error=None, description=None):
    """An HTTPError carrying X's OAuth2 error body. The sync tells a dead
    user grant from bad client credentials by that body, not by the
    status — see _grant_is_dead."""
    resp = MagicMock()
    resp.status_code = status
    body = {}
    if error:
        body["error"] = error
    if description:
        body["error_description"] = description
    resp.json.return_value = body
    err = requests.HTTPError(f"HTTP {status}")
    err.response = resp
    return err


# The two bodies X actually returns, probed live 2026-09-18 against
# api.twitter.com/2/oauth2/token with a bogus refresh token.
DEAD_TOKEN = ("invalid_request", "Value passed for the token was invalid.")
BAD_CLIENT = ("unauthorized_client", "Missing valid authorization header")


def test_dead_refresh_grant_marks_revoked(app, monkeypatch):
    uid = User.query.first().id
    account = _mk_account(uid)

    def dead_refresh(client_id, refresh_token, client_secret=None):
        raise _http_error(400, *DEAD_TOKEN)
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", dead_refresh)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["status"] == "revoked"
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None


def test_revocation_notifies_user_with_reconnect_link(app, monkeypatch):
    """A parked account must not fail silently: the user gets one targeted
    notification (deduped per unread) pointing at the X card under
    References (on the Import page until 2026-12-10)."""
    uid = User.query.first().id
    _mk_account(uid)

    def dead_refresh(client_id, refresh_token, client_secret=None):
        raise _http_error(401, *DEAD_TOKEN)  # reported at 401 as well
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", dead_refresh)

    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    notices = UserNotification.query.filter_by(
        user_id=uid, type="x_disconnected").all()
    assert len(notices) == 1
    assert notices[0].status == "unread"
    assert notices[0].link == "/references#x-bookmarks"
    assert "reconnect on the References page" in notices[0].body
    assert "@tester" in notices[0].body

    # A second failing run (revoked accounts are skipped, but a stale
    # dispatch could still land) must not stack a second notice.
    ExternalAccount.query.filter_by(user_id=uid).one().revoked_at = None
    _db.session.commit()
    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert UserNotification.query.filter_by(
        user_id=uid, type="x_disconnected").count() == 1


def test_transient_refresh_error_does_not_revoke(app, monkeypatch):
    uid = User.query.first().id
    account = _mk_account(uid)

    def flaky_refresh(client_id, refresh_token, client_secret=None):
        raise _http_error(429)
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", flaky_refresh)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is None


def test_bad_client_credentials_do_not_park_the_user(app, monkeypatch):
    """invalid_client is LOORE's problem, not the user's. Parking accounts
    for it disconnected every X user on a config bug and told them to
    reconnect, which could not help (#313) — it must raise instead, and
    leave the account connected for the next night."""
    uid = User.query.first().id
    account = _mk_account(uid)

    def bad_client(client_id, refresh_token, client_secret=None):
        raise _http_error(401, *BAD_CLIENT)
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", bad_client)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is None
    assert UserNotification.query.filter_by(
        user_id=uid, type="x_disconnected").count() == 0


def test_malformed_refresh_request_does_not_park_the_user(app, monkeypatch):
    """invalid_request is also X's generic "your request was malformed".
    Only the token-is-invalid description means the USER's grant is dead;
    a request we built wrong is ours, and parking everyone for it is the
    #313 shape all over again."""
    uid = User.query.first().id
    account = _mk_account(uid)

    def malformed(client_id, refresh_token, client_secret=None):
        raise _http_error(400, "invalid_request",
                          "Missing required parameter: refresh_token")
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", malformed)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is None


def test_unreadable_refresh_failure_does_not_park_the_user(app, monkeypatch):
    """A 400 with no OAuth body (an HTML error page from an edge, say) is
    not a statement about this user's grant — fail the sync, don't
    disconnect somebody on it."""
    uid = User.query.first().id
    account = _mk_account(uid)

    def html_error(client_id, refresh_token, client_secret=None):
        raise _http_error(400)
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", html_error)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is None
    assert UserNotification.query.filter_by(
        user_id=uid, type="x_disconnected").count() == 0


def test_refresh_passes_the_client_secret(app, monkeypatch):
    """The refresh grant must carry the same client credentials as the
    code exchange — a confidential client that omits them gets 401."""
    uid = User.query.first().id
    _mk_account(uid)
    monkeypatch.setitem(app.config, "X_CLIENT_SECRET", "shh")
    seen = {}

    def ok_refresh(client_id, refresh_token, client_secret=None):
        seen["secret"] = client_secret
        return {"access_token": "fresh", "refresh_token": "rotated",
                "expires_in": 7200}
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", ok_refresh)

    def empty_pages(token, x_user_id, max_items=800):
        return
        yield  # pragma: no cover — makes this a generator
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", empty_pages)

    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert seen["secret"] == "shh"
    _db.session.expire_all()
    assert ExternalAccount.query.filter_by(
        user_id=uid).one().get_access_token() == "fresh"


def test_unpark_script_repairs_accounts_parked_by_the_bug(app):
    """The #313 repair clears revoked_at and answers the stale "X
    disconnected" notice — but only where a refresh token survived; an
    account without one genuinely has to reconnect."""
    import io
    from datetime import datetime
    from backend.scripts.unpark_x_accounts import _run
    uid = User.query.first().id
    account = _mk_account(uid, revoked=True)
    _db.session.add(UserNotification(
        user_id=uid, type="x_disconnected", title="X disconnected",
        link="/import#x-bookmarks"))
    _db.session.commit()

    assert _run(False, out=io.StringIO())["unparked"] == 1
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None

    result = _run(True, out=io.StringIO())
    assert result["unparked"] == 1 and result["notices_read"] == 1
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is None
    assert UserNotification.query.filter_by(
        user_id=uid, type="x_disconnected").one().status == "read"

    # Nothing left to refresh with: leave it parked.
    account = ExternalAccount.query.get(account.id)
    account.revoked_at = datetime.utcnow()
    account.refresh_token = None
    _db.session.commit()
    result = _run(True, out=io.StringIO())
    assert result["unparked"] == 0 and result["skipped"] == 1
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None

    # --user-id scopes the repair to named accounts.
    account = ExternalAccount.query.get(account.id)
    account.set_tokens("access-token", "refresh-token")
    _db.session.commit()
    assert _run(True, user_ids=[uid + 999], out=io.StringIO())["unparked"] == 0
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None
    assert _run(True, user_ids=[uid], out=io.StringIO())["unparked"] == 1


def test_fetch_401_marks_revoked(app, monkeypatch):
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)  # skip the refresh path

    def dead_fetch(token, x_user_id, max_items=800):
        raise _http_error(401)
        yield  # pragma: no cover — makes this a generator
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", dead_fetch)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["status"] == "revoked"
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None


def test_revoked_account_is_skipped(app):
    uid = User.query.first().id
    _mk_account(uid, revoked=True)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["status"] == "revoked"


def test_a_sync_queued_before_an_account_deletion_does_not_call_x(
        app, monkeypatch):
    """A deleted account in its 30 days (#269): the nightly gate skips it,
    and a sync already queued before the deletion stops before X."""
    from datetime import datetime
    uid = User.query.first().id
    _mk_account(uid, expired=False)
    User.query.get(uid).deleted_at = datetime.utcnow()
    _db.session.commit()

    def no_fetch(*a, **k):
        raise AssertionError("called X")
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", no_fetch)
    monkeypatch.setattr(_sync_mod, "x_refresh_access_token", no_fetch)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["status"] == "account_deleted"


def test_no_sync_while_the_account_is_on_hold(app, monkeypatch):
    """#269: while an account deletion waits (an admin's: the account
    is not hidden yet), neither the nightly fan-out nor a queued sync
    calls X."""
    from datetime import datetime
    from backend.models import UserDataPurge
    user = User.query.first()
    user.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    _mk_account(user.id)
    _db.session.add(UserDataPurge(user_id=user.id, source="admin",
                                  scope="all", delete_account=True,
                                  status="scheduled",
                                  scheduled_for=datetime.utcnow()))
    _db.session.commit()
    monkeypatch.setattr(_sync_mod.requests, "get", lambda *a, **k:
                        pytest.fail("called X"))
    monkeypatch.setattr(_sync_mod.requests, "post", lambda *a, **k:
                        pytest.fail("called X"))
    assert _sync_mod.sync_twitter_bookmarks(_FakeSelf(), user.id) == {
        "status": "on_hold"}
    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(args)
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)
    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0


def _delete_all_content(monkeypatch, tmp_path, user):
    """The user's "Delete all my content" (#590), with X's revoke
    endpoint and the storage stubbed."""
    from backend.utils import audio_storage, external_content, twitter_archive
    from backend.utils import user_purge
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path / "a")
    monkeypatch.setattr(twitter_archive, "STASH_ROOT", tmp_path / "i")
    revoked = []
    monkeypatch.setattr(external_content, "x_revoke_token",
                        lambda token, *a, **k: revoked.append(token))
    user_purge.schedule_purge(user, requested_by_id=user.id, source="self")
    return revoked


def test_a_content_deletion_ends_the_connection_so_no_sync_runs(
        app, monkeypatch, tmp_path):
    """#590: "Delete all my content" ends the X connection at once (with
    Loore's access revoked at X), so the nightly sync cannot bring back
    the bookmarks it hid: the fan-out dispatches nothing and a queued
    sync finds no connection."""
    user = User.query.first()
    user.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    _mk_account(user.id, expired=False)
    saved = ExternalItem(user_id=user.id, source="twitter_bookmark",
                         external_id="5", content="saved before")
    _db.session.add(saved)
    _db.session.commit()

    revoked = _delete_all_content(monkeypatch, tmp_path, user)

    assert revoked == ["access-token", "refresh-token"]
    assert ExternalAccount.query.filter_by(user_id=user.id).count() == 0
    monkeypatch.setattr(_sync_mod.requests, "get", lambda *a, **k:
                        pytest.fail("called X"))
    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(args)
    real = _sync_mod.sync_twitter_bookmarks
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)
    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", real)
    assert _sync_mod.sync_twitter_bookmarks(_FakeSelf(), user.id) == {
        "status": "not_connected"}
    assert ExternalItem.query.filter_by(user_id=user.id).count() == 0


def test_a_sync_running_at_the_request_stores_nothing_after_it(
        app, monkeypatch, tmp_path):
    """#590: the request lands while a sync reads a page from X. The page
    is not stored, so the bookmark the request hid stays hidden; the
    pages X returned are still costed."""
    from backend.utils import external_content as content
    from backend.utils.hidden_rows import including_hidden_rows
    user = User.query.first()
    _mk_account(user.id, expired=False)
    saved = ExternalItem(user_id=user.id, source="twitter_bookmark",
                         external_id="5", content="saved before")
    _db.session.add(saved)
    _db.session.commit()
    saved_id = saved.id
    _fake_x_bookmarks(monkeypatch, ["5", "6"])
    fake_get = content.requests.get
    asked = []

    def get_then_delete(*a, **k):
        resp = fake_get(*a, **k)
        if not asked:
            asked.append(True)
            _delete_all_content(monkeypatch, tmp_path,
                                User.query.get(user.id))
        return resp
    monkeypatch.setattr(content.requests, "get", get_then_delete)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), user.id)

    assert result["status"] == "content_deleted"
    assert result["created"] == 0
    assert ExternalItem.query.filter_by(user_id=user.id).count() == 0
    with including_hidden_rows():
        assert [i.id for i in ExternalItem.query.filter_by(
            user_id=user.id)] == [saved_id]
    cost = APICostLog.query.filter_by(user_id=user.id).one()
    assert cost.request_type == "x_bookmark_sync"
    assert cost.cost_microdollars > 0


def _tweet_row(user_id, external_id, source="twitter_bookmark",
               public_source=None, checked_at=None):
    row = ExternalItem(user_id=user_id, source=source, external_id=external_id,
                       public_source=public_source,
                       public_source_checked_at=checked_at)
    row.set_content("t")
    _db.session.add(row)
    _db.session.commit()
    return row


def test_public_source_sweep_asks_x_once_per_tweet_and_stamps_every_copy(
        app, monkeypatch):
    """Unknown tweet rows are settled by X's oEmbed answer: one lookup per
    distinct tweet id, the verdict on every user's copy; decided rows and
    pages are never asked, and an archive row from before the column is
    vouched in one statement rather than asked (#295)."""
    uid = User.query.first().id
    other = User(username="other")
    _db.session.add(other)
    _db.session.commit()
    a1 = _tweet_row(uid, "100")
    a2 = _tweet_row(other.id, "100")  # the same tweet, saved by two people
    b = _tweet_row(uid, "200")
    decided = _tweet_row(uid, "300", public_source=True)
    archive = _tweet_row(uid, "400", source="community_archive")  # not an X source
    page = _tweet_row(uid, "abc", source="web_clip", public_source=False)
    asked = []
    verdicts = {"100": (True, 200), "200": (False, 403)}
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: asked.append(tid) or verdicts[tid])

    result = _sync_mod.run_public_source_sweep(pause=0)

    assert sorted(asked) == ["100", "200"]
    assert (result["lookups"], result["public"], result["refused"],
            result["stopped_on"]) == (2, 1, 1, None)
    assert result["archive_vouched"] == 1
    for row in (a1, a2, b, decided, archive, page):
        _db.session.refresh(row)
    assert (a1.public_source, a2.public_source, b.public_source) == (
        True, True, False)
    assert all(r.public_source_checked_at for r in (a1, a2, b))
    assert decided.public_source_checked_at is None
    assert archive.public_source is True and archive.public_source_checked_at is None
    assert page.public_source is False and page.public_source_checked_at is None


def test_public_source_sweep_leaves_a_copy_marked_not_public(app, monkeypatch):
    """A copy whose public_source is False keeps it when X answers for the
    same tweet: only unknown copies take the verdict."""
    uid = User.query.first().id
    other = User(username="other2")
    _db.session.add(other)
    _db.session.commit()
    unknown = _tweet_row(uid, "500")
    marked = _tweet_row(other.id, "500", public_source=False)
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: (True, 200))

    _sync_mod.run_public_source_sweep(pause=0)

    _db.session.refresh(unknown)
    _db.session.refresh(marked)
    assert unknown.public_source is True
    assert marked.public_source is False


def test_public_source_sweep_stops_on_a_throttle_and_queues_it_behind(
        app, monkeypatch):
    """Never-asked rows go first (newest save first). A 400-class answer
    other than 403/404 is skipped; a 429 (or 5xx, or no answer) ends the
    run with the attempt recorded, so the next night starts with the rows
    asked longest ago and the throttled one comes last."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    old = _tweet_row(uid, "1", checked_at=datetime.utcnow() - timedelta(days=1))
    fresh = _tweet_row(uid, "2")
    newer = _tweet_row(uid, "3")
    answers = {"3": (None, 400), "2": (None, 429), "1": (True, 200)}
    asked = []
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: asked.append(tid) or answers[tid])

    result = _sync_mod.run_public_source_sweep(pause=0)

    assert asked == ["3", "2"]  # 1 was asked yesterday: last in line
    assert result["stopped_on"] == 429 and result["unanswered"] == 2
    for row in (old, fresh, newer):
        _db.session.refresh(row)
    assert fresh.public_source is None and fresh.public_source_checked_at
    assert newer.public_source is None and newer.public_source_checked_at
    assert old.public_source is None  # not reached tonight

    answers.update({"3": (True, 200), "2": (True, 200)})
    asked.clear()
    _sync_mod.run_public_source_sweep(pause=0)
    assert asked == ["1", "3", "2"]
    for row in (old, fresh, newer):
        _db.session.refresh(row)
    assert (old.public_source, fresh.public_source, newer.public_source) == (
        True, True, True)


def test_public_source_sweep_respects_the_nightly_cap(app, monkeypatch):
    uid = User.query.first().id
    for i in range(5):
        _tweet_row(uid, str(i))
    asked = []
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: asked.append(tid) or (True, 200))
    result = _sync_mod.run_public_source_sweep(limit=2, pause=0)
    assert result["lookups"] == 2 and len(asked) == 2
    assert ExternalItem.query.filter_by(public_source=None).count() == 3


def test_public_source_sweep_cap_counts_tweets_not_copies(app, monkeypatch):
    """The nightly budget is lookups: three people saving the newest
    tweet cost one of it, not three, so the older tweet is still
    reached tonight."""
    uid = User.query.first().id
    other, third = User(username="other"), User(username="third")
    _db.session.add_all([other, third])
    _db.session.commit()
    _tweet_row(uid, "older")
    for user_id in (uid, other.id, third.id):
        _tweet_row(user_id, "newest")  # three copies, all saved later
    asked = []
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: asked.append(tid) or (True, 200))

    result = _sync_mod.run_public_source_sweep(limit=2, pause=0)

    assert asked == ["newest", "older"] and result["lookups"] == 2
    assert ExternalItem.query.filter_by(public_source=None).count() == 0


def test_public_source_sweep_keeps_each_verdict_as_it_lands(app, monkeypatch):
    """Verdicts are committed one by one: a run cut off mid-way (soft
    time limit, a deploy's SIGTERM) keeps what X already answered."""
    later = _tweet_row(uid := User.query.first().id, "1")  # saved first: asked second
    first = _tweet_row(uid, "2")  # saved last: newest, asked first

    def answer(tid):
        if tid == "2":
            return True, 200
        raise RuntimeError("cut off")  # stands in for SoftTimeLimitExceeded
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status", answer)

    with pytest.raises(RuntimeError):
        _sync_mod.run_public_source_sweep(pause=0)
    _db.session.rollback()
    for row in (first, later):
        _db.session.refresh(row)
    assert first.public_source is True and first.public_source_checked_at
    assert later.public_source is None and later.public_source_checked_at is None


def test_public_source_sweep_gate_runs_once_in_its_utc_hour(app, monkeypatch):
    """The beat entry is HOURLY (a daily interval starts over on every
    deploy, which deletes the beat schedule): the task runs the sweep
    only when the UTC clock is in PUBLIC_SOURCE_SWEEP_UTC_HOUR, and not
    again within PUBLIC_SOURCE_SWEEP_MIN_GAP of the last run."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    row = _tweet_row(uid, "1")
    asked = []
    monkeypatch.setattr(_sync_mod, "x_tweet_public_status",
                        lambda tid: asked.append(tid) or (True, 200))
    monkeypatch.setattr(_sync_mod.time, "sleep", lambda s: None)
    now_hour = datetime.utcnow().hour

    monkeypatch.setattr(_sync_mod, "PUBLIC_SOURCE_SWEEP_UTC_HOUR",
                        (now_hour + 12) % 24)
    assert _sync_mod.verify_public_source_sweep() == {"status": "not_due"}
    assert asked == []

    monkeypatch.setattr(_sync_mod, "PUBLIC_SOURCE_SWEEP_UTC_HOUR", now_hour)
    result = _sync_mod.verify_public_source_sweep()
    assert result["status"] == "ok" and asked == ["1"]

    # A second tick in the same hour (beat restarted mid-hour): no-op.
    _tweet_row(uid, "2")
    assert _sync_mod.verify_public_source_sweep() == {"status": "ran_recently"}
    assert asked == ["1"]

    # Tomorrow: the newest attempt is a night old, so it runs again.
    row.public_source_checked_at = datetime.utcnow() - timedelta(hours=23)
    _db.session.commit()
    assert _sync_mod.verify_public_source_sweep()["status"] == "ok"
    assert asked == ["1", "2"]


def test_nightly_fanout_dispatches_local_3am_connected_only(app, monkeypatch):
    """Only connected, non-revoked accounts whose user's LOCAL clock is in
    the 3am hour get dispatched; recently-synced accounts are skipped."""
    from datetime import datetime, timedelta
    night_tz = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    day_tz = _tz_at_hour((_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR + 12) % 24)

    night_user = User.query.first()
    night_user.timezone = night_tz
    _mk_account(night_user.id)

    seen = datetime.utcnow()
    day_user = User(username="daytime", timezone=day_tz, last_seen_at=seen)
    revoked_user = User(username="revoked", timezone=night_tz,
                        last_seen_at=seen)
    fresh_user = User(username="freshly-synced", timezone=night_tz,
                      last_seen_at=seen)
    no_account_user = User(username="never-connected", timezone=night_tz,
                           last_seen_at=seen)
    _db.session.add_all([day_user, revoked_user, fresh_user,
                         no_account_user])
    _db.session.commit()
    _mk_account(day_user.id)
    _mk_account(revoked_user.id, revoked=True)
    fresh = _mk_account(fresh_user.id)
    fresh.last_synced_at = datetime.utcnow() - timedelta(hours=2)
    _db.session.commit()

    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(
        (args[0], countdown))
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)

    result = _sync_mod.sync_all_twitter_bookmarks()
    assert result == {"status": "ok", "dispatched": 1}
    assert dispatched == [(night_user.id, 0)]


def test_nightly_fanout_unknown_timezone_falls_back_to_utc(app, monkeypatch):
    """A broken/unset timezone must not crash the gate — it evaluates as
    UTC and simply syncs in UTC's night."""
    from datetime import datetime
    uid = User.query.first().id
    User.query.get(uid).timezone = "Not/AZone"
    _mk_account(uid)
    _db.session.commit()

    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(
        args[0])
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)

    result = _sync_mod.sync_all_twitter_bookmarks()
    expected = (1 if datetime.utcnow().hour
                == _sync_mod.NIGHTLY_SYNC_LOCAL_HOUR else 0)
    assert result == {"status": "ok", "dispatched": expected}


def test_nightly_fanout_noop_without_client_id(app, monkeypatch):
    uid = User.query.first().id
    _mk_account(uid)
    _app.config["X_CLIENT_ID"] = None
    try:
        result = _sync_mod.sync_all_twitter_bookmarks()
    finally:
        _app.config["X_CLIENT_ID"] = "client-id"
    assert result == {"status": "not_configured"}


def test_payments_on_a_blocked_account_is_not_synced(app, monkeypatch):
    """#697: while payments are on, the nightly sync skips an account the
    admin blocked (deactivated), whatever its paid set. Control: payments
    off, it is synced as before."""
    from datetime import datetime
    user = User.query.first()
    user.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    user.plan = "alpha"   # the paid set, by hand
    user.approved = False
    user.deactivated_at = datetime.utcnow()
    _db.session.commit()
    _mk_account(user.id)
    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(args[0])
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)

    monkeypatch.setitem(_app.config, "PAYMENTS_ENABLED", True)
    assert _sync_mod.sync_all_twitter_bookmarks() == {
        "status": "ok", "dispatched": 0}
    monkeypatch.setitem(_app.config, "PAYMENTS_ENABLED", False)
    assert _sync_mod.sync_all_twitter_bookmarks() == {
        "status": "ok", "dispatched": 1}
    assert dispatched == [user.id]


def test_payments_on_an_account_marked_as_spam_is_not_synced(
        app, monkeypatch):
    """#713: while payments are on, the nightly sync skips an account the
    gate let in that the admin then marked as spam, whatever its paid
    set. Control: payments off, it is synced as before."""
    from datetime import datetime
    user = User.query.first()
    user.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    user.plan = "alpha"   # the paid set, by hand
    user.approved = True
    user.let_in_at = datetime.utcnow()   # let in by the gate, not by hand
    user.spam = True
    _db.session.commit()
    _mk_account(user.id)
    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(args[0])
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)

    monkeypatch.setitem(_app.config, "PAYMENTS_ENABLED", True)
    assert _sync_mod.sync_all_twitter_bookmarks() == {
        "status": "ok", "dispatched": 0}
    monkeypatch.setitem(_app.config, "PAYMENTS_ENABLED", False)
    assert _sync_mod.sync_all_twitter_bookmarks() == {
        "status": "ok", "dispatched": 1}
    assert dispatched == [user.id]


def test_successful_sync_logs_api_cost(app, monkeypatch):
    """X bills per returned POST, not per page (#271): one bookmark over
    two pages (the second empty) costs one post read, logged to
    APICostLog like any other provider call."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)

    def two_pages(token, x_user_id, max_items=800):
        yield [{"external_id": "n1", "content": "new one",
                "author_handle": "x", "url": None, "posted_at": None}], 1
        yield [], 0  # empty page -> early stop; costs nothing
        raise AssertionError("third page must never be fetched")
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", two_pages)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result == {"status": "ok", "created": 1, "skipped": 0,
                      "requests": 2, "posts_read": 1}
    log = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").one()
    assert log.cost_microdollars == 1 * _sync_mod.X_POST_READ_COST_MICRODOLLARS
    assert log.model_id == "x-api/bookmarks"
    assert log.request_ref == "posts:1/pages:2"


def test_sync_cost_is_per_post_not_per_page(app, monkeypatch):
    """A two-page sync returning N posts logs N * post-read price — the
    old flat per-request constant undercounted by ~the page size."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)

    def _item(i):
        return {"external_id": f"p{i}", "content": f"post {i}",
                "author_handle": "x", "url": None, "posted_at": None}

    def two_full_pages(token, x_user_id, max_items=800):
        yield [_item(i) for i in range(5)], 5
        yield [_item(i) for i in range(5, 8)], 3
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", two_full_pages)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["created"] == 8 and result["posts_read"] == 8
    log = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").one()
    assert log.cost_microdollars == 8 * _sync_mod.X_POST_READ_COST_MICRODOLLARS
    assert log.request_ref == "posts:8/pages:2"


def test_successful_sync_records_created_count(app, monkeypatch):
    """The import page reports the task's own count after a manual sync
    (diffing item counts around the running task under-reported)."""
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)

    def pages(token, x_user_id, max_items=800):
        yield [{"external_id": f"n{i}", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None} for i in range(3)], 3
        yield [{"external_id": "n0", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None}], 1  # known -> stop
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", pages)

    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).last_sync_created == 3


def test_posts_read_is_what_x_returned_not_what_normalized(app, monkeypatch):
    """X bills every post it returns, including ones normalization drops
    (no id/text), so the ledger counts the returned figure the fetcher
    reports alongside each page — not len(page)."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)

    def pages(token, x_user_id, max_items=800):
        # 3 returned, 1 normalizable
        yield [{"external_id": "n1", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None}], 3
        yield [], 0
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", pages)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["created"] == 1 and result["posts_read"] == 3
    log = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").one()
    assert log.cost_microdollars == 3 * _sync_mod.X_POST_READ_COST_MICRODOLLARS
    assert log.request_ref == "posts:3/pages:2"


def test_failed_sync_still_logs_pages_already_billed(app, monkeypatch):
    """A 429 (or 5xx) after some pages arrived re-raises for the next
    scheduled retry, but X already billed those pages: the cost row is
    written before the error propagates. The failing request returned
    nothing and costs nothing."""
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)

    def _item(i):
        return {"external_id": f"p{i}", "content": f"post {i}",
                "author_handle": "x", "url": None, "posted_at": None}

    def pages_then_429(token, x_user_id, max_items=800):
        yield [_item(i) for i in range(10)], 10
        yield [_item(i) for i in range(10, 30)], 20
        raise _http_error(429)
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", pages_then_429)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    log = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").one()
    assert log.cost_microdollars == 30 * _sync_mod.X_POST_READ_COST_MICRODOLLARS
    assert log.request_ref == "posts:30/pages:2"
    # The pages that arrived stay imported; the sync is not marked done.
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).last_synced_at is None
    assert ExternalAccount.query.get(account.id).revoked_at is None


def test_401_mid_sync_logs_cost_then_revokes(app, monkeypatch):
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)

    def page_then_401(token, x_user_id, max_items=800):
        yield [{"external_id": "n1", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None}], 7
        raise _http_error(401)
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", page_then_401)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["status"] == "revoked"
    log = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").one()
    assert log.request_ref == "posts:7/pages:1"
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).revoked_at is not None


def _fake_x_bookmarks(monkeypatch, ids, fail_on_request=None):
    """Serve *ids* (newest-bookmarked first) from a fake X endpoint that
    honors max_results and paginates by token; return the list of
    max_results asked per request. Drives the REAL fetcher.
    *fail_on_request* (0-based index into the calls) answers that request
    with a 429 instead of a page."""
    from backend.utils import external_content as content

    class _Resp:
        def __init__(self, payload, error=None):
            self._payload = payload
            self._error = error

        def raise_for_status(self):
            if self._error is not None:
                raise self._error

        def json(self):
            return self._payload

    calls = []

    def fake_get(url, params=None, headers=None, timeout=None):
        size = params["max_results"]
        calls.append(size)
        if len(calls) - 1 == fail_on_request:
            return _Resp({}, error=_http_error(429))
        start = int(params.get("pagination_token") or 0)
        chunk = ids[start:start + size]
        nxt = start + len(chunk)
        payload = {
            "data": [{"id": i, "author_id": "a", "text": f"t{i}"}
                     for i in chunk],
            "includes": {"users": [{"id": "a", "username": "u"}]},
            "meta": {"next_token": str(nxt)} if nxt < len(ids) else {},
        }
        return _Resp(payload)
    monkeypatch.setattr(content.requests, "get", fake_get)
    return calls


@pytest.mark.parametrize("n_new,expected_calls,expected_posts", [
    (0, [10], 10),
    (1, [10, 10], 20),
    (11, [10, 20, 20], 50),
    (31, [10, 20, 40, 40], 110),
])
def test_sync_freezes_page_growth_once_known_bookmarks_appear(
        app, monkeypatch, n_new, expected_calls, expected_posts):
    """The ceiling in external_content.py: N new bookmarks on top of an
    imported set cost at most N + 2·min(N + 10, 100) posts, because the
    sync stops doubling the page once a page reached known bookmarks
    (1 new = 20 posts, not 30; 11 new = 50, not 70). The account has
    finished a sync before: the early stop only applies then (#310)."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)
    account.last_synced_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    known = [f"k{i}" for i in range(200)]
    _sync_mod._upsert_items(uid, "twitter_bookmark", [
        {"external_id": k, "content": "t", "author_handle": "u",
         "url": None, "posted_at": None} for k in known])
    calls = _fake_x_bookmarks(
        monkeypatch, [f"n{i}" for i in range(n_new)] + known)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["created"] == n_new
    assert calls == expected_calls
    assert result["posts_read"] == expected_posts
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 200 + n_new


def test_interrupted_first_import_resumes_to_the_end(app, monkeypatch):
    """#310: a first import that 429s after two pages keeps those pages
    and is not marked done. The next sync must not stop at the imported
    head (the early stop assumes everything below a known page came in
    earlier, which is false here): it reads on, growing the page size as
    usual, until X has nothing more — and only then sets last_synced_at.
    After that, the ordinary early stop is back: a quiet night costs one
    small page."""
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)
    ids = [f"b{i}" for i in range(250)]

    calls = _fake_x_bookmarks(monkeypatch, ids, fail_on_request=2)
    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10, 20, 40]  # the third request is the 429
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 30
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).last_synced_at is None

    calls = _fake_x_bookmarks(monkeypatch, ids)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    # Re-reads the 30 known ones once, pages still double, reaches the end.
    assert calls == [10, 20, 40, 80, 100]
    assert result["created"] == 220 and result["skipped"] == 30
    assert result["posts_read"] == 250
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 250
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).last_synced_at is not None
    rows = APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").order_by(
        APICostLog.id).all()
    # One row per attempt, each counting what X returned in it.
    assert [r.request_ref for r in rows] == [
        "posts:30/pages:2", "posts:250/pages:5"]

    calls = _fake_x_bookmarks(monkeypatch, ids)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10] and result["created"] == 0


def _synced_account_with_old_bookmarks(uid, n_old, days_ago=60):
    """An account whose last sync finished *days_ago* days ago, with
    *n_old* bookmarks saved by that sync (saved_at a minute before it).
    Returns (account, last_synced_at, old_ids)."""
    from datetime import datetime, timedelta
    account = _mk_account(uid, expired=False)
    synced = datetime.utcnow() - timedelta(days=days_ago)
    account.last_synced_at = synced
    _db.session.commit()
    old = [f"k{i}" for i in range(n_old)]
    _sync_mod._upsert_items(uid, "twitter_bookmark", [
        {"external_id": k, "content": "t", "author_handle": "u",
         "url": None, "posted_at": None} for k in old])
    ExternalItem.query.filter_by(user_id=uid).update({
        "saved_at": synced - timedelta(minutes=1),
        "fetched_at": synced - timedelta(minutes=1)})
    _db.session.commit()
    return account, synced, old


def _cost_refs(uid):
    return [r.request_ref for r in APICostLog.query.filter_by(
        user_id=uid, request_type="x_bookmark_sync").order_by(
        APICostLog.id).all()]


def test_interrupted_nightly_sync_resumes_only_to_the_last_finished_one(
        app, monkeypatch):
    """Peter's voice review (2026-10-01): an account that has synced for
    months, 5 new bookmarks, and the nightly sync 429s on its second
    request. The resume must not read to the end (up to 800 posts, ~$4):
    it reads past the 5 bookmarks saved since the last finished sync and
    stops at the first page of bookmarks saved before it. 20 posts."""
    uid = User.query.first().id
    account, synced, old = _synced_account_with_old_bookmarks(uid, 600)
    ids = [f"n{i}" for i in range(5)] + old

    calls = _fake_x_bookmarks(monkeypatch, ids, fail_on_request=1)
    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10, 10]  # the second request is the 429
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_incomplete is True

    calls = _fake_x_bookmarks(monkeypatch, ids)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    # Page 1: the 5 saved since + 5 old (not all old, size frozen);
    # page 2: all old, stop.
    assert calls == [10, 10]
    assert result["requests"] == 2 and result["posts_read"] == 20
    assert result["created"] == 0
    _db.session.expire_all()
    account = ExternalAccount.query.get(account.id)
    assert account.sync_incomplete is None
    assert account.last_synced_at > synced
    assert _cost_refs(uid) == ["posts:10/pages:1", "posts:20/pages:2"]

    calls = _fake_x_bookmarks(monkeypatch, ids)
    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10]  # an ordinary quiet night again


def test_interrupted_catch_up_sync_fills_the_gap(app, monkeypatch):
    """#310 review: an account that HAS synced before (reconnected, or
    unparked after #313) comes back with 300 new bookmarks above the 600
    it has. The catch-up sync 429s after storing 30 of them. Without the
    marker the next sync would read one known page and stop, and the 270
    between would never be imported. The resume reads past the 30, imports
    the 270 and stops one page into the bookmarks saved before the last
    finished sync: 450 posts, not the 800 a read to the end would cost."""
    uid = User.query.first().id
    account, synced, old = _synced_account_with_old_bookmarks(uid, 600)
    ids = [f"n{i}" for i in range(300)] + old

    _fake_x_bookmarks(monkeypatch, ids, fail_on_request=2)
    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.expire_all()
    account = ExternalAccount.query.get(account.id)
    assert account.sync_incomplete is True
    assert account.last_synced_at == synced
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 630

    calls = _fake_x_bookmarks(monkeypatch, ids)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    # Grows through the 300 new ones; the page with the first old ones
    # (250-349) freezes the size; the next one (350-449) is all old.
    assert calls == [10, 20, 40, 80, 100, 100, 100]
    assert result["posts_read"] == 450
    assert result["created"] == 270
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 900
    _db.session.expire_all()
    account = ExternalAccount.query.get(account.id)
    assert account.sync_incomplete is None
    assert account.last_synced_at > synced

    # Finished: the next quiet night is one small page again.
    calls = _fake_x_bookmarks(monkeypatch, ids)
    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10]


def test_repeated_failure_costs_only_what_came_since_the_last_finished_sync(
        app, monkeypatch):
    """A sync that fails at the same request every night must not re-read
    to the end each night. 60 bookmarks came since the last finished sync;
    the fourth request 429s every time. Each attempt reads the same 70
    posts (the 60, plus 10 old ones on the page that crosses into them),
    about $0.35, and the account keeps its marker and its old date."""
    uid = User.query.first().id
    account, synced, old = _synced_account_with_old_bookmarks(uid, 600)
    ids = [f"n{i}" for i in range(60)] + old

    for _ in range(3):
        calls = _fake_x_bookmarks(monkeypatch, ids, fail_on_request=3)
        with pytest.raises(requests.HTTPError):
            _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
        assert calls == [10, 20, 40, 40]
    assert _cost_refs(uid) == ["posts:70/pages:3"] * 3
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 660
    _db.session.expire_all()
    account = ExternalAccount.query.get(account.id)
    assert account.sync_incomplete is True
    assert account.last_synced_at == synced


@pytest.mark.parametrize("saved_at_set,fetched_at_recent", [
    (True, True),    # re-clipped since: fetched_at moved, saved_at did not
    (False, False),  # a row from before saved_at existed: fetched_at
])
def test_resume_reads_saved_at_and_falls_back_to_fetched_at(
        app, monkeypatch, saved_at_set, fetched_at_recent):
    """A re-clip that replaces a bookmark's text moves fetched_at (the
    digest reads it as a change) but not saved_at, so a re-clipped old
    bookmark still ends a resume. Rows saved before the column existed
    have no saved_at; fetched_at stands in for it."""
    from datetime import datetime
    uid = User.query.first().id
    account, synced, old = _synced_account_with_old_bookmarks(uid, 100)
    update = {}
    if not saved_at_set:
        update["saved_at"] = None
    if fetched_at_recent:
        update["fetched_at"] = datetime.utcnow()
    ExternalItem.query.filter_by(user_id=uid).update(update)
    account.sync_incomplete = True
    _db.session.commit()

    calls = _fake_x_bookmarks(monkeypatch, old)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10]
    assert result["posts_read"] == 10


def test_resume_reads_past_a_read_pick_saved_since(app, monkeypatch):
    """A tweet a Read picked weeks ago and the user bookmarked only now:
    its row is older than the last finished sync, but it became a saved
    bookmark in the interrupted sync, so saved_at moves then and the
    resume does not take it for an old bookmark."""
    from datetime import timedelta
    from backend.models import READ_PICK_SOURCE
    uid = User.query.first().id
    account, synced, old = _synced_account_with_old_bookmarks(uid, 100)
    for i in range(10):
        row = ExternalItem(
            user_id=uid, source=READ_PICK_SOURCE, external_id=f"p{i}",
            author_handle="u", fetched_at=synced - timedelta(days=5),
            saved_at=synced - timedelta(days=5))
        row.set_content("t")
        _db.session.add(row)
    _db.session.commit()
    ids = [f"p{i}" for i in range(10)] + [f"n{i}" for i in range(15)] + old

    _fake_x_bookmarks(monkeypatch, ids, fail_on_request=1)
    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)

    calls = _fake_x_bookmarks(monkeypatch, ids)
    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert result["created"] == 15
    # 10 picks saved since, 20 (15 new + 5 old), 20 all old: stop.
    assert calls == [10, 20, 20]


def test_killed_worker_leaves_the_marker_set(app, monkeypatch):
    """A deploy that kills the worker mid-sync raises SystemExit in the
    pool process (#312): no except block runs. The marker was committed
    with the first stored page, so the next sync still reads to the end."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)
    account.last_synced_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()

    def page_then_killed(token, x_user_id, max_items=800):
        yield [{"external_id": "n1", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None}], 1
        raise SystemExit(0)
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", page_then_killed)

    with pytest.raises(SystemExit):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    _db.session.rollback()
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_incomplete is True


def test_quiet_night_leaves_no_marker(app, monkeypatch):
    """A sync that reads one known page and stops has finished: the
    marker it set with that page is cleared with last_synced_at."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    account = _mk_account(uid, expired=False)
    account.last_synced_at = datetime.utcnow() - timedelta(days=1)
    _db.session.commit()
    known = [f"k{i}" for i in range(50)]
    _sync_mod._upsert_items(uid, "twitter_bookmark", [
        {"external_id": k, "content": "t", "author_handle": "u",
         "url": None, "posted_at": None} for k in known])
    calls = _fake_x_bookmarks(monkeypatch, known)

    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10]
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_incomplete is None


def test_first_import_reads_past_bookmarks_saved_another_way(
        app, monkeypatch):
    """Tweets clipped with the extension or imported from JSON share the
    twitter_bookmark source. Before any sync has finished they say
    nothing about what the sync already covered, so they must not end a
    first import either."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)
    ids = [f"b{i}" for i in range(40)]
    _sync_mod._upsert_items(uid, "twitter_bookmark", [
        {"external_id": i, "content": "t", "author_handle": "u",
         "url": None, "posted_at": None} for i in ids[:10]])
    calls = _fake_x_bookmarks(monkeypatch, ids)

    result = _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert calls == [10, 20, 40]
    assert result["created"] == 30 and result["skipped"] == 10
    assert ExternalItem.query.filter_by(
        user_id=uid, source="twitter_bookmark").count() == 40


def test_failed_sync_whose_cost_row_cannot_be_written_raises_the_original(
        app, monkeypatch):
    """When the database is what broke, writing the cost row fails too;
    that must not replace the sync's own error (the one the retry logic
    keys on) — it is logged and the original propagates."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)

    def page_then_429(token, x_user_id, max_items=800):
        yield [{"external_id": "n1", "content": "t", "author_handle": "x",
                "url": None, "posted_at": None}], 1
        raise _http_error(429)
    monkeypatch.setattr(_sync_mod, "x_fetch_bookmark_pages", page_then_429)

    def broken_cost_log(**kwargs):
        raise RuntimeError("database gone")
    monkeypatch.setattr(_sync_mod, "APICostLog", broken_cost_log)

    with pytest.raises(requests.HTTPError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)


# ── One sync per X connection at a time (#390) ───────────────────────────

class _FakeLock:
    """redis-py Lock semantics the sync lock relies on."""

    def __init__(self, held, name):
        self.held, self.name, self.token = held, name, object()

    def acquire(self, blocking=True):
        if self.name in self.held:
            return False
        self.held[self.name] = self.token
        return True

    def release(self):
        if self.held.get(self.name) is not self.token:
            raise RuntimeError("lock not owned")
        del self.held[self.name]


class _FakeLockRedis:
    def __init__(self):
        self.held = {}
        self.timeouts = {}

    def lock(self, name, timeout=None):
        self.timeouts[name] = timeout
        return _FakeLock(self.held, name)


@pytest.fixture
def fake_lock(monkeypatch):
    fake = _FakeLockRedis()
    monkeypatch.setattr(_sync_mod, "_lock_redis", lambda: fake)
    return fake


def test_a_second_sync_skips_while_one_runs(app, fake_lock, monkeypatch):
    uid = User.query.first().id
    seen = []

    def during_first(user_id, max_items):
        # A second sync starts while the first holds the lock.
        seen.append(_sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid))
        return {"status": "ok"}
    monkeypatch.setattr(_sync_mod, "_sync_twitter_bookmarks", during_first)

    assert _sync_mod.sync_twitter_bookmarks(
        _FakeSelf(), uid) == {"status": "ok"}
    assert seen == [{"status": "already_running"}]
    assert fake_lock.held == {}   # released afterwards


def test_the_lock_is_released_when_the_sync_raises(
        app, fake_lock, monkeypatch):
    uid = User.query.first().id

    def boom(user_id, max_items):
        raise RuntimeError("worker error")
    monkeypatch.setattr(_sync_mod, "_sync_twitter_bookmarks", boom)

    with pytest.raises(RuntimeError):
        _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert fake_lock.held == {}


def test_the_lock_is_per_user_and_outlives_the_hard_time_limit(
        app, fake_lock, monkeypatch):
    uid = User.query.first().id
    fake_lock.held[f"{_sync_mod.BOOKMARK_SYNC_LOCK_PREFIX}{uid + 1}"] = 1
    monkeypatch.setattr(_sync_mod, "_sync_twitter_bookmarks",
                        lambda user_id, max_items: {"status": "ok"})

    # Another user's running sync does not block this user's.
    assert _sync_mod.sync_twitter_bookmarks(
        _FakeSelf(), uid) == {"status": "ok"}
    key = f"{_sync_mod.BOOKMARK_SYNC_LOCK_PREFIX}{uid}"
    assert fake_lock.timeouts[key] > 3600   # celery_app task_time_limit


def test_the_sync_runs_unlocked_when_redis_is_down(app, monkeypatch):
    uid = User.query.first().id

    def down():
        raise ConnectionError("no redis")
    monkeypatch.setattr(_sync_mod, "_lock_redis", down)
    monkeypatch.setattr(_sync_mod, "_sync_twitter_bookmarks",
                        lambda user_id, max_items: {"status": "ok"})
    assert _sync_mod.sync_twitter_bookmarks(
        _FakeSelf(), uid) == {"status": "ok"}


def test_a_disconnect_mid_sync_still_releases_the_lock(
        app, fake_lock, monkeypatch):
    """#494's Disconnect X can delete the account row while a sync runs;
    the lock is keyed by user, so the release does not depend on the row."""
    uid = User.query.first().id
    _mk_account(uid, expired=False)

    def delete_row_then_finish(user_id, max_items):
        ExternalAccount.query.filter_by(user_id=uid).delete()
        _db.session.commit()
        return {"status": "ok"}
    monkeypatch.setattr(_sync_mod, "_sync_twitter_bookmarks",
                        delete_row_then_finish)

    _sync_mod.sync_twitter_bookmarks(_FakeSelf(), uid)
    assert fake_lock.held == {}


# ── Accounts nobody uses (#647) ─────────────────────────────────────────
# Peter, 2026-11-12: background work pauses after a month without use
# (UNUSED_ACCOUNT_PAUSE_DAYS, 30 days) and catches up once when the owner
# is back.

def _record_dispatches(monkeypatch):
    dispatched = []
    fake_task = MagicMock()
    fake_task.apply_async = lambda args, countdown: dispatched.append(
        args[0])
    monkeypatch.setattr(_sync_mod, "sync_twitter_bookmarks", fake_task)
    return dispatched


def test_nightly_sync_pauses_an_account_nobody_used_for_a_month(
        app, monkeypatch):
    """At their local 3am: the owner seen 29 days ago is synced; the
    owner last seen 31 days ago, and a pre-filled account nobody has
    signed into, are not, and the pause is recorded on the account."""
    from datetime import datetime, timedelta
    night_tz = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    now = datetime.utcnow()
    recent = User.query.first()
    recent.timezone = night_tz
    recent.last_seen_at = now - timedelta(days=29)
    away = User(username="away", timezone=night_tz,
                last_seen_at=now - timedelta(days=31))
    never = User(username="prefilled", timezone=night_tz,
                 prefilled_handle="prefilled")
    _db.session.add_all([away, never])
    _db.session.commit()
    _mk_account(recent.id)
    away_account = _mk_account(away.id)
    never_account = _mk_account(never.id)
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks() == {
        "status": "ok", "dispatched": 1}
    assert dispatched == [recent.id]
    _db.session.expire_all()
    assert ExternalAccount.query.get(away_account.id).sync_paused_at
    assert ExternalAccount.query.get(never_account.id).sync_paused_at
    assert ExternalAccount.query.filter_by(
        user_id=recent.id).one().sync_paused_at is None


def test_a_paused_account_stays_paused_while_its_owner_is_away(
        app, monkeypatch):
    """Later nights send nothing and keep the time the pause began."""
    from datetime import datetime, timedelta
    user = User.query.first()
    user.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    user.last_seen_at = datetime.utcnow() - timedelta(days=45)
    account = _mk_account(user.id)
    began = datetime.utcnow() - timedelta(days=15)
    account.sync_paused_at = began
    account.last_synced_at = began - timedelta(days=1)
    _db.session.commit()
    dispatched = _record_dispatches(monkeypatch)

    for _ in range(2):
        assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0
    assert dispatched == []
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_paused_at == began


def test_a_returning_owner_gets_one_catch_up_sync_of_the_whole_pause(
        app, monkeypatch):
    """The owner opens Loore at midday after six weeks away. Within the
    hour, not at their next 3am, one sync is sent, and it reads every
    bookmark saved during the pause; the next hourly runs send nothing
    more (the nightly sync then waits out its 20 h gap)."""
    from datetime import datetime, timedelta
    uid = User.query.first().id
    user = User.query.get(uid)
    user.timezone = _tz_at_hour((_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR + 9) % 24)
    user.last_seen_at = datetime.utcnow() - timedelta(minutes=2)
    account, synced, old = _synced_account_with_old_bookmarks(
        uid, 200, days_ago=42)
    account.sync_paused_at = synced + timedelta(days=12)
    _db.session.commit()
    real_sync = _sync_mod.sync_twitter_bookmarks
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 1
    assert dispatched == [uid]
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_paused_at is None

    # The catch-up itself: 150 bookmarks saved while nobody used Loore.
    _fake_x_bookmarks(monkeypatch, [f"p{i}" for i in range(150)] + old)
    result = real_sync(_FakeSelf(), uid)
    assert result["status"] == "ok" and result["created"] == 150

    dispatched = _record_dispatches(monkeypatch)
    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0
    assert dispatched == []


def test_a_sync_now_since_the_pause_leaves_nothing_to_catch_up(
        app, monkeypatch):
    """The owner came back and pressed "Sync now" on the Import page
    before the hourly run: that sync finished after the pause began, so
    the hourly run only lifts the pause."""
    from datetime import datetime, timedelta
    user = User.query.first()
    user.timezone = _tz_at_hour((_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR + 9) % 24)
    user.last_seen_at = datetime.utcnow() - timedelta(minutes=5)
    account = _mk_account(user.id)
    account.sync_paused_at = datetime.utcnow() - timedelta(days=20)
    account.last_synced_at = datetime.utcnow() - timedelta(minutes=3)
    _db.session.commit()
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0
    assert dispatched == []
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_paused_at is None


def test_a_clip_is_use_and_the_pause_setting_can_turn_it_off(
        app, monkeypatch):
    """A page clipped with the Chrome clipper last week keeps the nightly
    sync running for an owner who has not opened the app for two months.
    UNUSED_ACCOUNT_PAUSE_DAYS = 0 turns the pause off."""
    from datetime import datetime, timedelta
    from backend.models import ApiToken
    night_tz = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    clipper = User.query.first()
    clipper.timezone = night_tz
    clipper.last_seen_at = datetime.utcnow() - timedelta(days=60)
    away = User(username="away", timezone=night_tz,
                last_seen_at=datetime.utcnow() - timedelta(days=60))
    _db.session.add(away)
    _db.session.add(ApiToken(
        user_id=clipper.id, name="clipper", token_hash="h" * 64,
        prefix="abcdefgh",
        last_used_at=datetime.utcnow() - timedelta(days=7)))
    _db.session.commit()
    _mk_account(clipper.id)
    _mk_account(away.id)
    dispatched = _record_dispatches(monkeypatch)

    _sync_mod.sync_all_twitter_bookmarks()
    assert dispatched == [clipper.id]

    ExternalAccount.query.update({"sync_paused_at": None,
                                  "last_synced_at": None})
    _db.session.commit()
    dispatched = _record_dispatches(monkeypatch)
    _app.config["UNUSED_ACCOUNT_PAUSE_DAYS"] = 0
    try:
        _sync_mod.sync_all_twitter_bookmarks()
    finally:
        _app.config.pop("UNUSED_ACCOUNT_PAUSE_DAYS")
    assert sorted(dispatched) == sorted([clipper.id, away.id])


# ── Payments on: the paid check before #659's rules (PR #680) ───────────
# The payments train merged #649's "no background job for an account
# without the paid set" with #659's per-account _sync_due (nightly, pause,
# catch-up) by hand: the paid check runs first, for every account, then
# _sync_due. So an account without the paid set gets neither the nightly
# sync nor a catch-up, and its pause stays as it is.

@pytest.fixture
def payments_on():
    _app.config["PAYMENTS_ENABLED"] = True
    yield
    _app.config.pop("PAYMENTS_ENABLED", None)


def _subscriber(user, paid):
    """*user* on "free" with a subscription that is active (the paid set)
    or ended (lapsed: let in, without the paid set)."""
    user.plan = "free"
    user.subscription_level = "standard"
    user.subscription_status = "active" if paid else "ended"
    user.subscription_ever_paid = True
    _db.session.commit()
    return user


def test_payments_on_the_nightly_sync_needs_the_paid_set(
        app, payments_on, monkeypatch):
    """At their local 3am, both in use: the subscriber is synced, the
    lapsed account is not, and no pause is recorded for it. Guards the
    merged ``if not ai_replies_allowed(account.user): continue`` (merged
    the other way, #659's gate alone, the lapsed account is synced)."""
    from datetime import datetime
    night_tz = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    paid = _subscriber(User.query.first(), paid=True)
    paid.timezone = night_tz
    lapsed = _subscriber(User(username="lapsed", timezone=night_tz,
                              last_seen_at=datetime.utcnow()), paid=False)
    _db.session.add(lapsed)
    _db.session.commit()
    _mk_account(paid.id)
    lapsed_account = _mk_account(lapsed.id)
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 1
    assert dispatched == [paid.id]
    _db.session.expire_all()
    assert ExternalAccount.query.get(lapsed_account.id).sync_paused_at is None


def test_payments_on_no_catch_up_without_the_paid_set_the_pause_waits(
        app, payments_on, monkeypatch):
    """Both owners are back after a pause, at midday their time: the
    subscriber gets #659's catch-up and the pause is lifted; the lapsed
    account gets none, and its pause is kept as it was. Guards the order
    of the merge: the paid check before _sync_due (after it, _sync_due
    would already have lifted the lapsed account's pause)."""
    from datetime import datetime, timedelta
    day_tz = _tz_at_hour((_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR + 9) % 24)
    began = datetime.utcnow() - timedelta(days=20)
    owners = []
    for name, paid in (("paid", True), ("lapsed", False)):
        user = _subscriber(User(username=name, timezone=day_tz,
                                last_seen_at=datetime.utcnow()), paid=paid)
        _db.session.add(user)
        _db.session.commit()
        account = _mk_account(user.id)
        account.sync_paused_at = began
        account.last_synced_at = began - timedelta(days=1)
        _db.session.commit()
        owners.append((user, account))
    (paid, paid_account), (lapsed, lapsed_account) = owners
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 1
    assert dispatched == [paid.id]
    _db.session.expire_all()
    assert ExternalAccount.query.get(paid_account.id).sync_paused_at is None
    assert ExternalAccount.query.get(lapsed_account.id).sync_paused_at == \
        began

    # The subscription comes back: the next hourly run catches up.
    _subscriber(_db.session.get(User, lapsed.id), paid=True)
    dispatched = _record_dispatches(monkeypatch)
    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 1
    assert dispatched == [lapsed.id]


def test_payments_on_a_subscriber_nobody_uses_is_paused(
        app, payments_on, monkeypatch):
    """Control: #659's pause for a subscriber away for 40 days."""
    from datetime import datetime, timedelta
    away = _subscriber(User.query.first(), paid=True)
    away.timezone = _tz_at_hour(_sync_mod.NIGHTLY_SYNC_LOCAL_HOUR)
    away.last_seen_at = datetime.utcnow() - timedelta(days=40)
    _db.session.commit()
    account = _mk_account(away.id)
    dispatched = _record_dispatches(monkeypatch)

    assert _sync_mod.sync_all_twitter_bookmarks()["dispatched"] == 0
    assert dispatched == []
    _db.session.expire_all()
    assert ExternalAccount.query.get(account.id).sync_paused_at is not None
