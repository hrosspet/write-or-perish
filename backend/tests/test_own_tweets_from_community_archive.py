"""Your own tweets from the Community Archive, as your entries (A.184;
Peter, 2026-12-11).

- Who is offered the Import page's card: an account whose X id an X
  sign-in or Connect X proved (twitter_id with twitter_handle), or whose
  X bookmarks are connected; never a pre-fill's stamped id alone, never a
  handle typed anywhere. GET /api/dashboard/ names it (own_tweets_handle).
- The fetch takes the X account from the account, never from the request,
  and reads the archive's timeline by that X id.
- The read: newest first, stops at a page of tweets the account already
  holds from a covering read with a reply among them, at the timeline's
  end, or at MAX_TWEETS. The import always brings replies in (Peter,
  2026-12-18), and a held reply shows the older replies are held too.
- Duplicates: tweets the account holds as entries (its archive upload, a
  pre-fill, an earlier run) are counted as held and not imported again; a
  pre-filled copy becomes this import's (#662's rule for the person's own
  input), also after a no to the tweet seed.
- The confirm dialog's values reach the entries, through the X archive's
  confirm and job; provenance import_ca comes from the stash, never the
  request, and each confirm route takes only its own kind of stash.
- AI usage None: entries at None and no profile hand-off; the read sends
  nothing anywhere but the archive.
- The archive's failures: not in the archive, no answer, no key.

No test reaches the network: API v1 is FakeV1, Redis the fake one. The
tweets are synthetic.
"""
import sys
import types
import urllib.error
import urllib.request
from unittest.mock import MagicMock

import pytest

from backend.tests.test_twitter_import import (  # noqa: F401 (fixture)
    app, _make_user, _login, _db, ta, Node,
)
from backend.tests.test_community_archive_v1 import (  # noqa: F401
    FakeV1, V1Error, page, v1_tweet,
)
from backend.tests.fake_redis import install
from backend.models import ExternalAccount
from backend.utils import community_archive as ca
from backend.utils import own_tweets

X_ID = "4242"
HANDLE = "alice_x"
TIMELINE = f"/accounts/{X_ID}/tweets"


# ── helpers ──────────────────────────────────────────────────────────────

def _person(name="alice", x_id=X_ID, handle=HANDLE):
    user = _make_user(name)
    user.twitter_id = x_id
    user.twitter_handle = handle
    _db.session.commit()
    return user


def _tweet(i, text=None, reply_to=None):
    return v1_tweet(i, HANDLE, text if text is not None else f"thought {i}",
                    f"2026-11-{1 + i % 28:02d}T{i % 24:02d}:00:00.000Z",
                    X_ID, reply_to_tweet_id=reply_to)


def _timeline(*pages):
    """The account's timeline newest first: page n holds the given tweets
    (an int is a plain tweet); its cursor leads to page n + 1."""
    def answer(params):
        n = int((params.get("cursor") or "p0")[1:])
        return page([_tweet(i) if isinstance(i, int) else i
                     for i in pages[n]],
                    f"p{n + 1}" if n + 1 < len(pages) else None)
    return answer


def _held(user, ids, provenance, ai_usage="chat", deleted=False):
    """Entries the account already holds for these tweet ids."""
    from datetime import datetime
    for i in ids:
        n = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                 privacy_level="private", ai_usage=ai_usage,
                 source_key=f"twitter:{i}", origin="twitter",
                 provenance=provenance)
        n.set_content(f"held copy of {i}")
        if deleted:
            n.deleted_at = datetime.utcnow()
        _db.session.add(n)
    _db.session.commit()


@pytest.fixture
def v1(app, monkeypatch):  # noqa: F811
    fake = FakeV1()
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(ca, "_sleep", fake.sleeps.append)
    monkeypatch.setattr(ca, "_v1_not_before", 0.0)
    app.config["COMMUNITY_ARCHIVE_API_KEY"] = "cak_test_only"
    return fake


@pytest.fixture
def imports_mod(app, monkeypatch):  # noqa: F811
    from backend.tasks import imports
    monkeypatch.setattr(imports, "flask_app", app)
    return imports


@pytest.fixture
def redis(monkeypatch):
    return install(monkeypatch)


@pytest.fixture
def fetch_task(monkeypatch):
    """backend.tasks.imports as the routes see it: the fetch and the import
    tasks are recorded, nothing is queued."""
    mod = types.ModuleType("backend.tasks.imports")
    mod.analyze_own_community_archive = MagicMock()
    mod.import_twitter_archive = MagicMock()
    monkeypatch.setitem(sys.modules, "backend.tasks.imports", mod)
    return mod


def _analyze(imports_mod, user):
    return imports_mod.analyze_own_community_archive_impl(
        lambda **meta: None, user.id, task_id="t-fetch")


def _client(app, user):  # noqa: F811
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    _login(client, user.id)
    return client


def _import(imports_mod, user, token, **options):
    return imports_mod.import_twitter_archive_impl(
        lambda **meta: None, user.id, token,
        {"import_type": "separate_nodes", "include_replies": False,
         "privacy_level": "private", "ai_usage": "chat", "on_deleted": None,
         "source": own_tweets.STASH_SOURCE, **options})


def _entries(user):
    return {n.source_key: n for n in
            Node.query.filter_by(human_owner_id=user.id)}


# ── who is offered the card ──────────────────────────────────────────────

def test_an_x_sign_in_is_offered_its_handle(app):  # noqa: F811
    user = _person()
    assert own_tweets.verified_x_account(user) == {
        "x_id": X_ID, "handle": HANDLE, "via": "sign_in"}
    assert own_tweets.offered_handle(user) == HANDLE


def test_a_pre_fills_stamped_id_alone_is_not_offered(app):  # noqa: F811
    """A pre-fill stamps twitter_id on an account nobody signed in to;
    only an X sign-in or Connect X writes twitter_handle."""
    user = _make_user("prepared")
    user.twitter_id = X_ID
    user.prefilled_handle = HANDLE
    _db.session.commit()
    assert own_tweets.offered_handle(user) is None


def test_an_email_account_is_not_offered(app):  # noqa: F811
    user = _make_user("bob")
    user.email = "bob@example.com"
    _db.session.commit()
    assert own_tweets.offered_handle(user) is None


def test_a_non_numeric_x_id_is_not_offered(app):  # noqa: F811
    user = _person(x_id="llm-chatgpt")
    assert own_tweets.offered_handle(user) is None


def test_the_x_bookmarks_connection_is_offered(app):  # noqa: F811
    user = _make_user("carol")
    _db.session.add(ExternalAccount(user_id=user.id, provider="twitter",
                                    external_user_id="777", handle="carol_x"))
    _db.session.commit()
    assert own_tweets.verified_x_account(user) == {
        "x_id": "777", "handle": "carol_x", "via": "bookmarks"}


def test_the_sign_in_wins_over_the_bookmarks_connection(app):  # noqa: F811
    user = _person()
    _db.session.add(ExternalAccount(user_id=user.id, provider="twitter",
                                    external_user_id="777", handle="other"))
    _db.session.commit()
    assert own_tweets.verified_x_account(user)["x_id"] == X_ID


def test_the_dashboard_names_the_offered_handle(app):  # noqa: F811
    from backend.routes.dashboard import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    alice = _person()
    bob = _make_user("bob")
    _db.session.commit()
    body = _client(app, alice).get("/api/dashboard/").get_json()
    assert body["user"]["own_tweets_handle"] == HANDLE
    body = _client(app, bob).get("/api/dashboard/").get_json()
    assert body["user"]["own_tweets_handle"] is None


# ── the fetch route: the account, never the request ─────────────────────

def test_without_a_known_x_account_the_fetch_is_refused(
        app, fetch_task, redis):  # noqa: F811
    bob = _make_user("bob")
    _db.session.commit()
    resp = _client(app, bob).post("/api/import/community-archive/analyze",
                                  json={"username": HANDLE})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "no_x_account"
    assert resp.get_json()["error"] == own_tweets.NO_X_ACCOUNT_MESSAGE
    fetch_task.analyze_own_community_archive.apply_async.assert_not_called()


def test_a_handle_or_id_in_the_request_is_ignored(
        app, fetch_task, redis, v1, imports_mod):  # noqa: F811
    """Someone else's handle, X id and user id in the body change nothing:
    the job gets only the caller's user id, and reads the caller's own X
    id's timeline."""
    alice = _person()
    victim = _person("victim", x_id="999", handle="victim_x")
    resp = _client(app, alice).post(
        "/api/import/community-archive/analyze",
        json={"username": "victim_x", "handle": "victim_x", "x_id": "999",
              "user_id": victim.id, "max_items": 10})
    assert resp.status_code == 202
    assert resp.get_json()["handle"] == HANDLE
    call = fetch_task.analyze_own_community_archive.apply_async.call_args
    assert call.kwargs["args"] == (alice.id,)
    assert call.kwargs["task_id"] == resp.get_json()["task_id"]

    v1.routes[TIMELINE] = [_timeline([3, 2, 1])]
    v1.routes["/accounts/999/tweets"] = [AssertionError("someone else's")]
    result = _analyze(imports_mod, alice)
    assert {r["path"] for r in v1.requests} == {TIMELINE}
    assert result["handle"] == HANDLE
    assert result["total_tweets"] == 3


def test_a_second_press_follows_the_first_fetch(
        app, fetch_task, redis):  # noqa: F811
    alice = _person()
    client = _client(app, alice)
    first = client.post("/api/import/community-archive/analyze")
    second = client.post("/api/import/community-archive/analyze")
    assert first.status_code == 202 and second.status_code == 202
    assert second.get_json()["already_running"] is True
    assert second.get_json()["task_id"] == first.get_json()["task_id"]
    assert fetch_task.analyze_own_community_archive.apply_async.call_count == 1


def test_fetches_a_day_are_counted_with_the_references_fetches(
        app, fetch_task, redis):  # noqa: F811
    from backend.routes.external import (
        CA_FETCH_COUNT_KEY, CA_FETCHES_PER_DAY, CA_FETCHES_PER_DAY_MESSAGE)
    alice = _person()
    redis.set(CA_FETCH_COUNT_KEY.format(user_id=alice.id),
              CA_FETCHES_PER_DAY, ex=3600)
    resp = _client(app, alice).post("/api/import/community-archive/analyze")
    assert resp.status_code == 429
    assert resp.get_json() == {"error": CA_FETCHES_PER_DAY_MESSAGE,
                               "code": "too_many_fetches"}


def test_the_job_frees_the_fetch_for_the_next_press(
        app, fetch_task, redis, v1, imports_mod):  # noqa: F811
    alice = _person()
    client = _client(app, alice)
    task_id = client.post(
        "/api/import/community-archive/analyze").get_json()["task_id"]
    v1.routes[TIMELINE] = [_timeline([1])]
    imports_mod.analyze_own_community_archive_impl(
        lambda **meta: None, alice.id, task_id=task_id)
    assert redis.get(own_tweets.lock_key(alice.id)) is None
    again = client.post("/api/import/community-archive/analyze")
    assert again.get_json().get("already_running") is None
    assert fetch_task.analyze_own_community_archive.apply_async.call_count == 2


# ── the read ─────────────────────────────────────────────────────────────

def test_the_fetch_stashes_the_tweets_for_the_confirm_dialog(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    rt = _tweet(5, "RT @someone: not mine")
    reply = _tweet(4, "a reply", reply_to="77")
    v1.routes[TIMELINE] = [_timeline([rt, reply, 3], [2, 1])]
    progress = []
    result = imports_mod.analyze_own_community_archive_impl(
        lambda **meta: progress.append(meta), alice.id, task_id="t1")
    assert result["user_id"] == alice.id
    assert {k: result[k] for k in (
        "source", "handle", "total_tweets", "original_count", "reply_count",
        "skipped_retweets", "new_count", "capped", "max_tweets")} == {
        "source": "community_archive", "handle": HANDLE, "total_tweets": 4,
        "original_count": 3, "reply_count": 1, "skipped_retweets": 1,
        "new_count": 4, "capped": False,
        "max_tweets": own_tweets.MAX_TWEETS}
    # Kept for phone builds made before replies were always included,
    # which read these with Include replies off: the import brings the
    # replies in, so they are the counts with replies.
    assert (result["new_original_count"], result["held_original_count"],
            result["in_loore_original_count"]) == (
        result["new_count"], result["held_count"], result["in_loore_count"])
    assert "replies_complete" not in result
    path = ta.stash_path(alice.id, result["import_token"])
    assert ta.stash_source(path) == "community_archive"
    # Oldest first, as the X archive's stash.
    assert [r["id_str"] for r in ta.stash_iter(path)] == ["1", "2", "3", "4"]
    assert progress[-1]["meta"] == {"user_id": alice.id, "done": 5,
                                    "total": None}
    params = v1.requests[0]["params"]
    assert params["order"] == "desc" and params["limit"] == "200"


def _reply(i):
    return _tweet(i, f"a reply {i}", reply_to="999")


def test_the_read_stops_at_a_page_the_account_already_holds(
        app, v1, imports_mod):  # noqa: F811
    """Tweets 1-6 came from the person's archive upload, reply 5 with
    them: the second page holds only those, so the third is never asked
    for."""
    alice = _person()
    _held(alice, range(1, 7), "archive_upload")
    v1.routes[TIMELINE] = [_timeline([9, 8, 7], [6, _reply(5), 4], [3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert result["total_tweets"] == 6
    assert result["new_count"] == 3
    assert result["stopped"] == "known_page"
    # The dialog names "already in Loore" from this.
    assert result["held_count"] == 3
    assert result["reply_count"] == 1


def test_originals_alone_held_read_on_once_for_the_replies(
        app, v1, imports_mod):  # noqa: F811
    """Peter, 2026-12-18: the import always includes replies. An archive
    upload without replies holds the originals only: a page whose replies
    are not held does not stop the read, which goes on to the end and
    brings every reply in. The run after that stops on the first page."""
    alice = _person()
    _held(alice, [9, 8, 6, 5, 3, 2], "archive_upload")
    v1.routes[TIMELINE] = [_timeline(
        [_reply(10), 9, 8], [_reply(7), 6, 5], [_reply(4), 3, 2])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert result["stopped"] == "end"
    assert (result["new_count"], result["held_count"]) == (3, 6)
    imported = _import(imports_mod, alice, result["import_token"])
    assert imported["created"] == 3
    assert {"twitter:10", "twitter:7", "twitter:4"} <= set(_entries(alice))

    again = _analyze(imports_mod, alice)
    assert len(v1.requests) == 4
    assert (again["stopped"], again["new_count"]) == ("known_page", 0)


# The second review of #890: a held page without a reply proves nothing
# about replies, whatever brought its tweets in, so the read goes on.

def test_an_upload_without_replies_is_read_past_a_page_without_replies(
        app, v1, imports_mod):  # noqa: F811
    """The upload (Include replies off) holds tweets 1-8, the originals.
    The newest page has no replies: the read does not stop there, finds
    reply 20 on the next page and goes on to the end. After the import
    the next fetch stops at the page holding reply 20."""
    alice = _person()
    _held(alice, range(1, 9), "archive_upload")
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4, _reply(20)], [3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert (result["stopped"], result["new_count"]) == ("end", 1)
    _import(imports_mod, alice, result["import_token"])
    assert _entries(alice)["twitter:20"].get_content() == "a reply 20"

    # The read reached the end and was imported: recorded, so the next
    # fetch stops on the first page.
    again = _analyze(imports_mod, alice)
    assert len(v1.requests) == 4
    assert (again["stopped"], again["new_count"]) == ("known_page", 0)
    # Without the record, the held reply 20 stops it on the second page.
    _db.session.refresh(alice)  # the import job wrote it in its own session
    alice.own_tweets_read = None
    _db.session.commit()
    _analyze(imports_mod, alice)
    assert len(v1.requests) == 6


def test_an_upload_imported_again_with_replies_stops_at_its_first_reply(
        app, v1, imports_mod):  # noqa: F811
    """What the archive file's import with Include replies on leaves:
    reply 20 is held, so its page stops the read."""
    alice = _person()
    _held(alice, [*range(1, 9), 20], "archive_upload")
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4, _reply(20)], [3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert (result["stopped"], result["new_count"]) == ("known_page", 0)


def test_a_pre_fill_without_replies_first_and_second_fetch(
        app, v1, imports_mod):  # noqa: F811
    """A pre-fill made without replies holds tweets 1-8. The first fetch
    reads to the end and brings reply 20 in; its confirm takes over every
    pre-fill copy, also ones it did not read. The second fetch stops on the
    first page because the first was read to the end and imported (the
    account's record); without that record it does not count on the
    take-over and stops at the page with reply 20, which is held."""
    alice = _person()
    alice.prefilled_handle = HANDLE
    _db.session.commit()
    _held(alice, range(1, 9), "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4, _reply(20)], [3, 2, 1])]
    first = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert (first["stopped"], first["new_count"]) == ("end", 1)
    _import(imports_mod, alice, first["import_token"])
    entries = _entries(alice)
    assert {n.provenance for n in entries.values()} == {"import_ca"}
    assert "twitter:20" in entries

    second = _analyze(imports_mod, alice)
    assert len(v1.requests) == 4
    assert (second["stopped"], second["new_count"]) == ("known_page", 0)
    _db.session.refresh(alice)  # the import job wrote it in its own session
    alice.own_tweets_read = None
    _db.session.commit()
    third = _analyze(imports_mod, alice)
    assert len(v1.requests) == 6
    assert (third["stopped"], third["new_count"]) == ("known_page", 0)


def test_a_pre_fill_with_replies_stops_on_the_first_page(
        app, v1, imports_mod):  # noqa: F811
    """The usual prepared account: its pre-fill holds the replies, so the
    first page, with reply 8 held, stops the read."""
    alice = _person()
    alice.prefilled_handle = HANDLE
    _db.session.commit()
    _held(alice, range(1, 10), "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([9, _reply(8), 7], [6, 5], [4, 3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 1
    assert (result["stopped"], result["new_count"]) == ("known_page", 0)


def test_without_the_record_an_account_without_replies_is_read_to_the_end(
        app, v1, imports_mod):  # noqa: F811
    """Entries from before the record (or from another source): no page
    shows a held reply, so Loore cannot tell this account from one whose
    replies are missing, and reads it all (at most to the cap)."""
    alice = _person()
    _held(alice, range(1, 9), "import_ca")
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4], [3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert (result["stopped"], result["new_count"]) == ("end", 0)


# The account's record of a fetch read to a proven end and imported
# (User.own_tweets_read; the coordinator, after the second review).

def test_an_account_without_replies_is_read_to_the_end_once(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4], [3, 2, 1])]
    first = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert alice.own_tweets_read is None, "nothing before the import"
    _import(imports_mod, alice, first["import_token"])
    _db.session.refresh(alice)
    assert {k: alice.own_tweets_read[k] for k in ("x_id", "through")} == {
        "x_id": X_ID, "through": "8"}
    second = _analyze(imports_mod, alice)
    assert len(v1.requests) == 4
    assert (second["stopped"], second["new_count"]) == ("known_page", 0)


def test_the_record_follows_each_fetch_and_is_never_lowered(
        app, v1, imports_mod):  # noqa: F811
    """A new tweet: the next fetch reads to the first page below the
    record, imports it, and the record moves up to it."""
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([5, 4], [3, 2, 1])]
    _import(imports_mod, alice, _analyze(imports_mod, alice)["import_token"])
    v1.routes[TIMELINE] = [_timeline([6, 5], [4, 3], [2, 1])]
    second = _analyze(imports_mod, alice)
    assert (second["stopped"], second["new_count"]) == ("known_page", 1)
    _import(imports_mod, alice, second["import_token"])
    _db.session.refresh(alice)
    assert alice.own_tweets_read["through"] == "6"
    assert own_tweets.record_full_read(
        alice.id, {"x_id": X_ID, "through": "3", "complete": True})
    assert alice.own_tweets_read["through"] == "6"


def test_a_record_for_another_x_id_is_ignored(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    alice.own_tweets_read = {"x_id": "999", "through": "100"}
    _db.session.commit()
    _held(alice, range(1, 9), "import_ca")
    v1.routes[TIMELINE] = [_timeline([8, 7, 6], [5, 4], [3, 2, 1])]
    _analyze(imports_mod, alice)
    assert len(v1.requests) == 3


def test_no_record_after_a_read_that_failed(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    first_page = _timeline([8, 7, 6], [5, 4])
    v1.routes[TIMELINE] = [first_page, V1Error(500, "internal")]
    assert _failure(imports_mod, alice) == own_tweets.UNAVAILABLE_MESSAGE
    _db.session.refresh(alice)
    assert alice.own_tweets_read is None


def test_no_record_after_a_read_cut_short(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    """Pages of withdrawn tweets use up the requests before the cap of
    tweets: the read did not reach a proven point."""
    alice = _person()
    monkeypatch.setattr(own_tweets, "MAX_TWEETS", 4)
    v1.routes[TIMELINE] = [_timeline([9], [], [1])]
    summary = _analyze(imports_mod, alice)
    assert (len(v1.requests), summary["stopped"]) == (2, "cap")
    _import(imports_mod, alice, summary["import_token"])
    _db.session.refresh(alice)
    assert alice.own_tweets_read is None


def test_no_record_after_an_import_that_failed(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    from backend.routes import import_data

    def broken(*a, **kw):
        raise RuntimeError("the import broke")

    alice = _person()
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    token = _analyze(imports_mod, alice)["import_token"]
    monkeypatch.setattr(import_data, "create_twitter_nodes", broken)
    with pytest.raises(RuntimeError):
        _import(imports_mod, alice, token)
    _db.session.refresh(alice)
    assert alice.own_tweets_read is None


def test_a_held_page_with_an_unheld_reply_does_not_stop_the_read(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    _held(alice, [9, 8, 6, 5], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([9, _reply(7), 8], [6, 5])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert result["stopped"] == "end"
    assert result["new_count"] == 1


def test_a_stop_page_whose_replies_are_held_stops_the_read(
        app, v1, imports_mod):  # noqa: F811
    """A pre-fill holds replies too: its page proves the older replies."""
    alice = _person()
    _held(alice, [7, 6, 5, 4], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([9, 8], [7, _reply(6), 5], [4])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert result["stopped"] == "known_page"


def test_the_end_of_the_timeline(app, v1, imports_mod):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([2, _reply(1)])]
    result = _analyze(imports_mod, alice)
    assert result["stopped"] == "end"


def test_pages_of_retweets_do_not_stop_the_read(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    _held(alice, [1, 2], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline(
        [_tweet(9, "RT @a: x"), 8], [_tweet(7, "RT @b: y")], [2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 3
    assert result["new_count"] == 1


def test_an_x_api_pre_fill_does_not_stop_the_read(
        app, v1, imports_mod):  # noqa: F811
    """The X API pre-fill holds only the newest ~3,200 posts: a page of
    them says nothing about the older ones."""
    alice = _person()
    _held(alice, [3, 2], "prefill_x")
    v1.routes[TIMELINE] = [_timeline([3, 2], [1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert result["new_count"] == 1


def test_a_large_account_gets_its_newest_tweets_and_is_told(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    alice = _person()
    monkeypatch.setattr(own_tweets, "MAX_TWEETS", 4)
    v1.routes[TIMELINE] = [_timeline([9, 8, 7], [6, 5, 4], [3, 2, 1])]
    result = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert result["capped"] is True and result["max_tweets"] == 4
    assert result["total_tweets"] == 6


def test_the_cap_is_the_reference_fetchs():
    from backend.routes.external import CA_FETCH_MAX_ITEMS
    assert own_tweets.MAX_TWEETS == CA_FETCH_MAX_ITEMS == 10_000


# ── the archive's failures ───────────────────────────────────────────────

def _failure(imports_mod, user):
    from backend.utils.task_owner import UserFacingTaskError, failure_text
    with pytest.raises(UserFacingTaskError) as caught:
        _analyze(imports_mod, user)
    return failure_text(caught.value, "Import failed")


def test_an_account_not_in_the_archive_is_told_where_else_to_go(
        app, v1, imports_mod, redis):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [V1Error(404, "not_found")]
    text = _failure(imports_mod, alice)
    assert text == own_tweets.NOT_IN_ARCHIVE_MESSAGE.format(handle=HANDLE)
    assert "Import Tweets" in text
    assert redis.get(own_tweets.lock_key(alice.id)) is None


def test_only_retweets_is_said_so(app, v1, imports_mod):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([_tweet(1, "RT @a: b")])]
    assert _failure(imports_mod, alice) == \
        own_tweets.NO_OWN_TWEETS_MESSAGE.format(handle=HANDLE)


@pytest.mark.parametrize("answer", [
    V1Error(500, "internal"), urllib.error.URLError("refused"),
    TimeoutError("timed out")])
def test_an_archive_that_does_not_answer(
        app, v1, imports_mod, answer):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [answer]
    assert _failure(imports_mod, alice) == own_tweets.UNAVAILABLE_MESSAGE
    stash_dir = ta.STASH_ROOT / str(alice.id)
    assert not stash_dir.exists() or not list(stash_dir.glob("*.jsonl"))


def test_without_the_archive_key_nothing_is_asked(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    app.config["COMMUNITY_ARCHIVE_API_KEY"] = None
    assert _failure(imports_mod, alice) == own_tweets.UNAVAILABLE_MESSAGE
    assert v1.requests == []


def test_x_removed_before_the_job_ran(app, v1, imports_mod):  # noqa: F811
    alice = _person()
    alice.twitter_id = None
    alice.twitter_handle = None
    _db.session.commit()
    assert _failure(imports_mod, alice) == own_tweets.NO_X_ACCOUNT_MESSAGE
    assert v1.requests == []


# ── the stash's source ───────────────────────────────────────────────────

_ROW = {"id_str": "1", "full_text": "mine", "is_reply": False,
        "created_at": "Mon Aug 24 10:00:00 +0000 2026", "token_count": 1}


def test_a_stash_names_its_source_and_goes_with_it(app, redis):  # noqa: F811
    import os
    token, path = ta.stash_rows(7, [_ROW], source="community_archive")
    assert ta.stash_source(path) == "community_archive"
    upload = ta.stash_write(7, [_ROW])
    assert ta.stash_source(ta.stash_path(7, upload)) is None
    # A newer analyze drops the older stash with its source file.
    ta.drop_other_stashes(7, keep=upload)
    assert not path.exists()
    assert not os.path.exists(str(path) + ".source")
    # The sweep removes a source file left on its own.
    token, path = ta.stash_rows(7, [_ROW], source="community_archive")
    source_file = str(path) + ".source"
    os.utime(source_file, (0, 0))
    os.remove(path)
    ta.sweep_expired()
    assert not os.path.exists(source_file)


def test_a_stash_source_is_one_plain_word(app):  # noqa: F811
    with pytest.raises(ValueError):
        ta.stash_rows(7, [_ROW], source="../x")


# ── confirm: the X archive's, with its own kind of stash ─────────────────

def test_the_confirm_takes_only_a_stash_the_fetch_wrote(
        app, fetch_task, redis):  # noqa: F811
    from backend.routes.import_data import _ARCHIVE_EXPIRED_MESSAGE
    alice = _person()
    client = _client(app, alice)
    row = {"id_str": "1", "full_text": "mine", "is_reply": False,
           "created_at": "Mon Aug 24 10:00:00 +0000 2026", "token_count": 1}
    ca_token, _ = ta.stash_rows(alice.id, [row], source="community_archive")
    upload_token = ta.stash_write(alice.id, [row])
    body = {"privacy_level": "private", "ai_usage": "chat"}

    resp = client.post("/api/import/twitter/confirm",
                       json={"import_token": ca_token, **body})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == _ARCHIVE_EXPIRED_MESSAGE
    resp = client.post("/api/import/community-archive/confirm",
                       json={"import_token": upload_token, **body})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == own_tweets.EXPIRED_MESSAGE
    assert fetch_task.import_twitter_archive.apply_async.call_count == 0

    resp = client.post("/api/import/community-archive/confirm",
                       json={"import_token": ca_token, **body})
    assert resp.status_code == 202
    call = fetch_task.import_twitter_archive.apply_async.call_args
    assert call.kwargs["args"][2]["source"] == "community_archive"


def test_the_dialogs_values_reach_the_entries(
        app, fetch_task, redis, v1, imports_mod):  # noqa: F811
    """Include replies, a single thread and Train, as the dialog sends
    them: private entries of the person's, origin twitter, provenance
    import_ca, keyed by tweet id."""
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([_tweet(3, "a reply", reply_to="9"),
                                      2, 1])]
    token = _analyze(imports_mod, alice)["import_token"]
    resp = _client(app, alice).post(
        "/api/import/community-archive/confirm",
        json={"import_token": token, "import_type": "single_thread",
              "include_replies": True, "privacy_level": "private",
              "ai_usage": "train"})
    assert resp.status_code == 202
    options = fetch_task.import_twitter_archive.apply_async.call_args \
        .kwargs["args"][2]
    result = imports_mod.import_twitter_archive_impl(
        lambda **meta: None, alice.id, token, options)
    assert result["created"] == 3
    entries = _entries(alice)
    assert set(entries) == {"twitter:1", "twitter:2", "twitter:3"}
    assert {(n.provenance, n.ai_usage, n.privacy_level, n.origin,
             n.user_id) for n in entries.values()} == {
        ("import_ca", "train", "private", "twitter", alice.id)}
    # One thread, oldest first.
    assert entries["twitter:1"].parent_id is None
    assert entries["twitter:2"].parent_id == entries["twitter:1"].id
    assert entries["twitter:3"].parent_id == entries["twitter:2"].id
    assert entries["twitter:3"].get_content() == "a reply"
    # The stash and the file naming its source are gone.
    assert not list((ta.STASH_ROOT / str(alice.id)).iterdir())


def test_replies_come_in_even_when_the_options_say_no(
        app, v1, imports_mod):  # noqa: F811
    """A job whose options leave replies out (`_import` sends
    include_replies False) imports them all the same: the stash is a
    fetch's."""
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([_tweet(2, "a reply", reply_to="9"),
                                      1])]
    token = _analyze(imports_mod, alice)["import_token"]
    result = _import(imports_mod, alice, token)
    assert result["created"] == 2
    assert set(_entries(alice)) == {"twitter:1", "twitter:2"}


def test_the_confirm_reads_no_include_replies_for_a_fetch(
        app, fetch_task, redis):  # noqa: F811
    """An older app still sends include_replies false: the fetch's confirm
    queues the job with replies; the archive upload's confirm keeps the
    person's answer."""
    alice = _person()
    client = _client(app, alice)
    row = {"id_str": "1", "full_text": "mine", "is_reply": False,
           "created_at": "Mon Aug 24 10:00:00 +0000 2026", "token_count": 1}
    body = {"privacy_level": "private", "ai_usage": "chat",
            "include_replies": False}
    ca_token, _ = ta.stash_rows(alice.id, [row], source="community_archive")
    resp = client.post("/api/import/community-archive/confirm",
                       json={"import_token": ca_token, **body})
    assert resp.status_code == 202
    options = fetch_task.import_twitter_archive.apply_async.call_args \
        .kwargs["args"][2]
    assert options["include_replies"] is True
    # The upload's own lock key: free it for the next confirm.
    from backend.utils import run_locks
    run_locks.free_if_held_by(ta.import_lock_key(alice.id),
                              run_locks.holder(ta.import_lock_key(alice.id)))
    upload_token = ta.stash_write(alice.id, [row])
    resp = client.post("/api/import/twitter/confirm",
                       json={"import_token": upload_token, **body})
    assert resp.status_code == 202
    options = fetch_task.import_twitter_archive.apply_async.call_args \
        .kwargs["args"][2]
    assert options["include_replies"] is False


# ── duplicates ───────────────────────────────────────────────────────────

def test_tweets_from_the_archive_upload_are_not_imported_again(
        app, v1, imports_mod):  # noqa: F811
    alice = _person()
    _held(alice, [1, 2], "archive_upload")
    v1.routes[TIMELINE] = [_timeline([4, 3, 2, 1])]
    summary = _analyze(imports_mod, alice)
    assert summary["new_count"] == 2
    assert (summary["in_loore_count"], summary["prefill_count"]) == (2, 0)
    result = _import(imports_mod, alice, summary["import_token"])
    assert (result["created"], result["skipped"]) == (2, 2)
    entries = _entries(alice)
    assert len(entries) == 4
    # The upload's copies keep their provenance and text.
    assert entries["twitter:1"].provenance == "archive_upload"
    assert entries["twitter:1"].get_content() == "held copy of 1"


def test_a_second_run_finds_nothing_new(app, v1, imports_mod):  # noqa: F811
    alice = _person()
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    _import(imports_mod, alice, _analyze(imports_mod, alice)["import_token"])
    summary = _analyze(imports_mod, alice)
    assert summary["new_count"] == 0
    result = _import(imports_mod, alice, summary["import_token"])
    assert result["created"] == 0
    assert result["skipped"] == 2
    assert len(_entries(alice)) == 2


def test_a_pre_filled_account_sees_only_its_new_tweets(
        app, v1, imports_mod):  # noqa: F811
    """A Community Archive pre-fill brought in tweets 1-3; the person's
    own import adds 4 and 5, and takes the pre-fill's copies as its own
    (#662: the person's own input wins over the pre-fill's)."""
    alice = _person()
    alice.prefilled_handle = HANDLE
    _db.session.commit()
    _held(alice, [1, 2, 3], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([5, 4, 3], [2, 1])]
    summary = _analyze(imports_mod, alice)
    assert len(v1.requests) == 2
    assert summary["new_count"] == 2
    assert (summary["in_loore_count"], summary["prefill_count"],
            summary["withheld_count"]) == (3, 3, 0)
    result = _import(imports_mod, alice, summary["import_token"])
    assert result["created"] == 2
    entries = _entries(alice)
    assert {k: n.provenance for k, n in entries.items()} == {
        f"twitter:{i}": "import_ca" for i in range(1, 6)}
    # A claimed copy takes the archive's text, read for this account.
    assert entries["twitter:1"].get_content() == "thought 1"


def test_a_pre_filled_tweet_the_person_edited_keeps_the_edit(
        app, v1, imports_mod):  # noqa: F811
    from backend.models import NodeVersion
    alice = _person()
    _held(alice, [1], "prefill_ca")
    node = Node.query.filter_by(source_key="twitter:1").one()
    version = NodeVersion(node_id=node.id)
    version.set_content(node.get_content())
    _db.session.add(version)
    node.set_content("my edit")
    _db.session.commit()
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    _import(imports_mod, alice, _analyze(imports_mod, alice)["import_token"])
    node = Node.query.filter_by(source_key="twitter:1").one()
    assert (node.get_content(), node.provenance) == ("my edit", "prefill_ca")


def test_after_a_no_to_the_tweet_seed_the_import_brings_them_back(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    """A no keeps pre-filled tweets out of what AI reads; the person's own
    import of the same tweets brings them back, as their upload would, and
    counts them for the profile."""
    from backend.routes import import_data
    from backend.utils.privacy import withheld_prefill_clauses
    handed = []
    monkeypatch.setattr(import_data, "_maybe_update_profile_after_import",
                        lambda uid, earliest, tokens: handed.append(uid))
    alice = _person()
    alice.prefill_consent = "no"
    _db.session.commit()
    _held(alice, [1, 2], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    summary = _analyze(imports_mod, alice)
    assert summary["new_count"] == 0
    assert summary["withheld_count"] == 2
    result = _import(imports_mod, alice, summary["import_token"])
    assert result["created"] == 0
    readable = Node.query.filter(Node.human_owner_id == alice.id,
                                 *withheld_prefill_clauses(alice.id)).count()
    assert readable == 2
    assert handed == [alice.id]


def _pre_filled(user, n, provenance="prefill_ca"):
    """n pre-filled tweets with the archive's text, as a pre-fill makes."""
    for i in range(1, n + 1):
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", source_key=f"twitter:{i}",
                    origin="twitter", provenance=provenance)
        node.set_content(f"thought {i}")
        _db.session.add(node)
    _db.session.commit()


def test_every_pre_filled_tweet_is_taken_over_after_a_no(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    """The review's probe 1: 450 pre-filled tweets, nothing newer in the
    archive, and a no to the tweet seed. One page is read (it holds only
    tweets the pre-fill brought in), and still all 450 become this import's
    and are read by AI again; the dialog's numbers say so beforehand."""
    from backend.routes import import_data
    from backend.utils.privacy import withheld_prefill_clauses
    handed = []
    monkeypatch.setattr(import_data, "_maybe_update_profile_after_import",
                        lambda uid, earliest, tokens: handed.append(uid))
    alice = _person()
    alice.prefill_consent = "no"
    _db.session.commit()
    _pre_filled(alice, 450)
    # The pre-fill holds replies (450 is one), so the first page stops the
    # read.
    pages = [[_reply(450), *range(449, 250, -1)], list(range(250, 50, -1)),
             list(range(50, 0, -1))]
    v1.routes[TIMELINE] = [_timeline(*pages)]
    summary = _analyze(imports_mod, alice)
    assert len(v1.requests) == 1
    assert (summary["stopped"], summary["total_tweets"],
            summary["new_count"]) == ("known_page", 200, 0)
    assert (summary["in_loore_count"], summary["prefill_count"],
            summary["withheld_count"]) == (450, 450, 450)
    result = _import(imports_mod, alice, summary["import_token"])
    assert result["created"] == 0
    entries = _entries(alice)
    assert {n.provenance for n in entries.values()} == {"import_ca"}
    assert Node.query.filter(Node.human_owner_id == alice.id,
                             *withheld_prefill_clauses(alice.id)).count() == 450
    assert handed == [alice.id]


def test_a_pre_fill_taken_over_takes_the_dialogs_ai_usage(
        app, v1, imports_mod):  # noqa: F811
    """Also the copies the read did not reach: None chosen in the dialog
    leaves none of the pre-filled tweets at Chat."""
    alice = _person()
    _pre_filled(alice, 300)
    v1.routes[TIMELINE] = [_timeline([_reply(300), *range(299, 100, -1)],
                                     list(range(100, 0, -1)))]
    summary = _analyze(imports_mod, alice)
    assert len(v1.requests) == 1
    result = _import(imports_mod, alice, summary["import_token"],
                     ai_usage="none")
    assert {(n.provenance, n.ai_usage) for n in _entries(alice).values()} == {
        ("import_ca", "none")}
    # 200 were read (skipped as held), 100 were not; all 300 changed.
    assert (result["updated"], result["skipped"]) == (300, 0)


def test_an_x_api_copy_the_read_did_not_reach_stays_the_pre_fills(
        app, v1, imports_mod):  # noqa: F811
    """Its text is X's API's, which never trains (#689): it is not taken
    over, and the dialog's count leaves it out."""
    alice = _person()
    _held(alice, [3, 2], "prefill_ca")
    _held(alice, [1], "prefill_x")
    v1.routes[TIMELINE] = [_timeline([_reply(3), 2], [1])]
    summary = _analyze(imports_mod, alice)
    assert len(v1.requests) == 1
    assert (summary["prefill_count"], summary["in_loore_count"]) == (2, 2)
    _import(imports_mod, alice, summary["import_token"])
    entries = _entries(alice)
    assert entries["twitter:1"].provenance == "prefill_x"
    assert entries["twitter:1"].get_content() == "held copy of 1"
    assert entries["twitter:3"].provenance == "import_ca"


def test_a_pre_filled_reply_is_taken_over(
        app, v1, imports_mod):  # noqa: F811
    """A pre-filled reply is not imported anew; it becomes this import's,
    with the archive's text, and the dialog counts it."""
    alice = _person()
    _held(alice, [2], "prefill_ca")
    v1.routes[TIMELINE] = [_timeline([3, _reply(2), 1])]
    summary = _analyze(imports_mod, alice)
    assert (summary["in_loore_count"], summary["new_count"]) == (1, 2)
    _import(imports_mod, alice, summary["import_token"])
    reply = _entries(alice)["twitter:2"]
    assert (reply.provenance, reply.get_content()) == ("import_ca", "a reply 2")


def test_an_entry_set_to_none_by_hand_is_counted_before_it_changes(
        app, v1, imports_mod):  # noqa: F811
    """The review's example: a tweet the person set to None, fetched again
    for newer tweets and confirmed at Chat, takes Chat: the dialog's count
    includes it beforehand, the result counts it as updated."""
    alice = _person()
    _held(alice, [1], "import_ca", ai_usage="none")
    _held(alice, [2], "import_ca")
    v1.routes[TIMELINE] = [_timeline([3, 2, 1])]
    summary = _analyze(imports_mod, alice)
    assert (summary["new_count"], summary["in_loore_count"]) == (1, 2)
    result = _import(imports_mod, alice, summary["import_token"])
    assert (result["created"], result["updated"], result["skipped"]) == (1, 1, 1)
    assert _entries(alice)["twitter:1"].ai_usage == "chat"


def test_a_deleted_entry_asks_before_it_comes_back(
        app, fetch_task, redis, v1, imports_mod):  # noqa: F811
    alice = _person()
    _held(alice, [1], "import_ca", deleted=True)
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    token = _analyze(imports_mod, alice)["import_token"]
    resp = _client(app, alice).post(
        "/api/import/community-archive/confirm",
        json={"import_token": token, "privacy_level": "private",
              "ai_usage": "chat"})
    assert resp.status_code == 409
    assert resp.get_json() == {"error": "deleted_content_matches",
                               "deleted_matches": 1}


def test_a_saved_reference_of_the_same_tweet_stays(
        app, v1, imports_mod):  # noqa: F811
    """The same tweet may be both: the import adds the entry and leaves
    the reference saved on References as it is."""
    from backend.models import ExternalItem
    alice = _person()
    ref = ExternalItem(user_id=alice.id, source="community_archive",
                       external_id="1", author_handle=HANDLE)
    ref.set_content("thought 1")
    _db.session.add(ref)
    _db.session.commit()
    v1.routes[TIMELINE] = [_timeline([1])]
    result = _import(imports_mod, alice,
                     _analyze(imports_mod, alice)["import_token"])
    assert result["created"] == 1
    assert ExternalItem.query.filter_by(user_id=alice.id).count() == 1


# ── AI usage None ────────────────────────────────────────────────────────

def test_none_imports_and_hands_nothing_to_a_model(
        app, v1, imports_mod, monkeypatch):  # noqa: F811
    from backend.routes import import_data

    def no_profile(*a, **kw):
        raise AssertionError("no profile work for None")

    monkeypatch.setattr(import_data, "_maybe_update_profile_after_import",
                        no_profile)
    monkeypatch.setattr(import_data, "_hand_off_profile_update_after_import",
                        no_profile)
    alice = _person()
    alice.default_ai_usage = "none"
    _db.session.commit()
    v1.routes[TIMELINE] = [_timeline([2, 1])]
    summary = _analyze(imports_mod, alice)
    # The read went to the archive only (FakeV1 refuses any other host).
    assert {r["path"] for r in v1.requests} == {TIMELINE}
    result = _import(imports_mod, alice, summary["import_token"],
                     ai_usage="none")
    assert result["created"] == 2
    assert result["profile_update_task_id"] is None
    assert result["ask_both_providers"] is False
    assert {n.ai_usage for n in _entries(alice).values()} == {"none"}
