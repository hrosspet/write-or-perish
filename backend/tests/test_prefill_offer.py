"""Filling a new account from the person's public tweets, asked only when
Loore knows it has them (A.202, backend/utils/prefill_offer.py).

Reuses test_prefill_bundles.py's servers (a lab, a bucket directory,
production apps) and helpers; no network and no model: the check and the
fetch are recorded by the fixture and run here inline. The Community
Archive side (the export, its API) is in test_prefill_offer_archive.py.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_prefill_bundles import (  # noqa: F401
    Node, User, _bundle, _login, _put_bundle, _entry, _run_until_done,
    _x_user, _yes, db, pb, pbl, world)
from backend.models import PrefillBundleLoad, PrefillOffer, UserProfile
from backend.tests.test_first_question_thread_prefill import (
    answer_the_first_question as _answer_the_first_question)
from backend.utils import community_archive as ca
from backend.utils import prefill_offer as po


def _me(client, user_id):
    _login(client, user_id)
    resp = client.get("/api/dashboard/", query_string={"profile": "0"})
    assert resp.status_code == 200
    return resp.get_json()["user"]


def _own_entry(user_id, text="A note I wrote myself."):
    node = Node(user_id=user_id, human_owner_id=user_id, node_type="user",
                privacy_level="private", ai_usage="chat")
    node.set_content(text)
    db.session.add(node)
    db.session.commit()
    return node.id


def _no_archive(monkeypatch):
    """The Community Archive can't be asked here (no export, no key), and
    asking it fails the test."""
    def asked(*a, **k):
        raise AssertionError("the archive was asked")
    monkeypatch.setattr(ca, "snapshot_holds_account", asked)
    monkeypatch.setattr(ca, "v1_holds_account", asked)
    monkeypatch.setattr(po, "archive_reachable", lambda: False)


# ── Real writing (A.202 point 5) ─────────────────────────────────────────

def test_real_writing_still_refuses_the_bundle_and_the_person_is_told(world, monkeypatch):
    """Writing the person brought to the account outside that thread
    keeps the protection: the Yes is refused, nothing is loaded. Where the
    Community Archive cannot be asked (no export, no key), the tweets
    alone do not come either: the who-am-I and the progress poll say why
    ("own_writing"), so the screens tell the person instead of saying
    nothing, and the question is not asked to such an account at all."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user = _x_user(approved=True)
        user_id = user.id
        _answer_the_first_question(user)
        _own_entry(user_id)
        assert pbl.own_writing_reason(user_id) == "own_writing"
        db.session.add(PrefillOffer(user_id=user_id, x_id="1001",
                                    status="bundle", bundle_profile=True,
                                    checked_at=datetime.utcnow()))
        db.session.commit()
        client = prod.test_client()
        me = _me(client, user_id)
        assert me["prefill_offer"] is None and me["prefill_refused"] is None
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "refused"
        assert Node.query.filter_by(human_owner_id=user_id,
                                    provenance="prefill_ca").count() == 0
        me = _me(client, user_id)
        assert me["prefill_refused"] == "own_writing"
        assert me["starting_point"] is None
        poll = client.get("/api/dashboard/starting-point").get_json()
        assert poll["prefill_refused"] == "own_writing"
        # A No: nothing to tell any more.
        _login(client, user_id)
        client.put("/api/dashboard/user", json={"prefill_consent": "no"})
        assert _me(client, user_id)["prefill_refused"] is None


# ── The tweets alone instead of a refused bundle ─────────────────────────
# Peter, 2026-12-15: "when a bundle is refused for own writing, fetch the
# tweets alone. It gives the person what they said yes to". The bundle's
# drafted profile and intentions are not loaded; the person's profile is
# rebuilt by the import hand-off as after any import. The fetch itself is
# in test_prefill_offer_archive.py.

def _archive_holds(monkeypatch, held=True):
    """The cached export answers for the X id; no key, no network."""
    monkeypatch.setattr(po, "archive_reachable", lambda: True)
    monkeypatch.setattr(ca, "v1_enabled", lambda: False)
    monkeypatch.setattr(ca, "snapshot_holds_account", lambda *a, **k: held)


def test_own_writing_gets_the_tweets_alone_instead_of_the_bundle(world, monkeypatch):
    """The check finds the bundle and asks the archive too; the account
    holds writing of its own, so the question is the tweets alone's, and
    the Yes sends their fetch and nothing of the bundle: no load, no
    profile or intentions, no merge, no model. Nobody is told about a
    refusal."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        _own_entry(user_id)
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "bundle"
        offer = PrefillOffer.query.one()
        assert (offer.status, offer.archive_source) == ("bundle", "export")
        assert _me(client, user_id)["prefill_offer"] == {
            "state": "ask", "kind": "tweets", "profile": False,
            "intentions": False, "has_profile": False}
        _login(client, user_id)
        me = _yes(client).get_json()["user"]
        assert world.fills == [offer.id]
        assert world.dispatched == [] and world.merges == []
        assert world.calls == []
        assert PrefillBundleLoad.query.count() == 0
        assert UserProfile.query.filter_by(user_id=user_id).count() == 0
        assert (me["starting_point"]["status"],
                me["starting_point"]["kind"]) == ("preparing", "tweets")
        assert me["prefill_refused"] is None


def _fetch_stand_in(monkeypatch, fetched):
    """The archive fetch run_fill calls, replaced: it stores one tweet as
    the pre-fill would (the real fetch is in test_prefill_offer_archive)
    and records the call."""
    from backend.tasks import imports as im

    def fetch(user, account, options, state, seed_now, started):
        fetched.append(account["account_id"])
        node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                    privacy_level="private", ai_usage="chat", origin="twitter",
                    provenance="prefill_ca", source_key="twitter:5")
        node.set_content("a fetched tweet")
        db.session.add(node)
        db.session.commit()
        return {"created": 1}
    monkeypatch.setattr(im, "_prefill_export_then_newer", fetch)


def _record_reads(monkeypatch):
    read = []
    storage_type = type(pb.configured_storage())
    for name in ("read_bytes", "read_range", "list"):
        real = getattr(storage_type, name)
        monkeypatch.setattr(storage_type, name,
                            lambda self, *a, _r=real, _n=name:
                            read.append((_n, a[0])) or _r(self, *a))
    return read


def test_the_tweets_alone_load_nothing_of_the_bundle(world, monkeypatch):
    """After the Yes and the fetch the account holds its own writing and
    the fetched tweets, and nothing of the bundle: none of its entries,
    not its drafted profile, recent context or intentions. Its object is
    never read; only its manifest (the check) and the exclusion list (the
    check and the fetch)."""
    from backend.models import UserArtifact, UserRecentContext
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    fetched = []
    _fetch_stand_in(monkeypatch, fetched)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        _own_entry(user_id)
        read = _record_reads(monkeypatch)
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "bundle"
        _login(client, user_id)
        _yes(client)
        (offer_id,) = world.fills
        assert po.run_fill(offer_id) == "done"
        assert fetched == ["1001"]
        assert sorted(n.get_content() for n in
                      Node.query.filter_by(human_owner_id=user_id)) == [
            "A note I wrote myself.", "a fetched tweet"]
        assert UserProfile.query.filter_by(user_id=user_id).count() == 0
        assert UserArtifact.query.filter_by(user_id=user_id).count() == 0
        assert UserRecentContext.query.filter_by(user_id=user_id).count() == 0
        assert PrefillBundleLoad.query.count() == 0
        assert world.dispatched == [] and world.merges == []
        assert world.calls == []
        assert sorted(set(read)) == [("read_bytes", "bundles/1001/manifest.json"),
                                     ("read_bytes", "excluded/1001.json")]


@pytest.mark.parametrize("x_id, handle, found", [
    ("1001", "alice", "bundle"),     # the tweets alone instead of a bundle
    ("3003", "bo", "tweets"),        # no bundle: the tweets
])
def test_an_x_id_excluded_after_the_check_is_not_fetched(world, monkeypatch,
                                                         x_id, handle, found):
    """Review of PR 927, finding 4: the exclusion list is read again when
    the Yes's fetch runs, as a bundle load reads it after the Yes. An X id
    put on it since the check (a deletion request, a no, an account gone
    protected) is not fetched from the archive: the fetch stops before it
    reads anything, and the person is not shown a wait."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    fetched = []
    _fetch_stand_in(monkeypatch, fetched)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(username=handle, twitter_id=x_id,
                          twitter_handle=handle, approved=True).id
        _own_entry(user_id)
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == found
        _login(client, user_id)
        _yes(client)
        (offer_id,) = world.fills
        pb.write_exclusion(world.storage, x_id, "deletion_request")
        assert po.run_fill(offer_id) == "stopped"
        offer = db.session.get(PrefillOffer, offer_id)
        assert (offer.fill_status, offer.fill_error) == ("stopped", "excluded")
        assert fetched == []
        assert Node.query.filter_by(human_owner_id=user_id,
                                    origin="twitter").count() == 0
        me = _me(client, user_id)
        assert me["starting_point"] is None
        assert world.dispatched == []


def test_a_fetch_whose_exclusion_read_fails_fails(world, monkeypatch):
    """The exclusion list cannot be read when the fetch runs: the fetch
    fails (the person sees that it went wrong) instead of running
    unchecked."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    fetched = []
    _fetch_stand_in(monkeypatch, fetched)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        _own_entry(user_id)
        client = prod.test_client()
        _me(client, user_id)
        po.run_check(world.checks[0])
        _login(client, user_id)
        _yes(client)
        (offer_id,) = world.fills

        from backend.utils.bundle_storage import StorageError

        def broken(*a, **k):
            raise StorageError("unreachable")
        monkeypatch.setattr(pb, "exclusion", broken)
        assert po.run_fill(offer_id) == "failed"
        assert db.session.get(PrefillOffer, offer_id).fill_error == (
            "stop:StorageError")
        assert fetched == []
        assert _me(client, user_id)["starting_point"]["status"] == "failed"


@pytest.mark.parametrize("check_first", [False, True])
def test_a_yes_before_the_check_answered_gets_the_tweets_alone_too(
        world, monkeypatch, check_first):
    """The Account page's Yes while the check still runs: the bundle path
    starts as it always did and is refused for the own writing; the
    person is not told so while the check may still bring the tweets,
    and the check's answer sends their fetch, whichever ends first."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        _own_entry(user_id)
        client = prod.test_client()
        _me(client, user_id)               # the check is sent
        _login(client, user_id)
        _yes(client)
        (load_id,) = world.dispatched
        if check_first:
            assert po.run_check(world.checks[0]) == "bundle"
        assert _run_until_done(load_id) == "refused"
        if not check_first:
            me = _me(client, user_id)
            assert me["prefill_refused"] is None
            assert me["starting_point"]["status"] == "checking"
            assert po.run_check(world.checks[0]) == "bundle"
        offer = PrefillOffer.query.one()
        assert world.fills == [offer.id]
        me = _me(client, user_id)
        assert me["prefill_refused"] is None
        assert (me["starting_point"]["status"],
                me["starting_point"]["kind"]) == ("preparing", "tweets")
        assert world.merges == [] and world.calls == []
        assert Node.query.filter_by(human_owner_id=user_id,
                                    provenance="prefill_ca").count() == 0


def test_without_own_writing_the_bundle_loads_though_the_archive_has_the_tweets(
        world, monkeypatch):
    """Nothing changes for an account without writing of its own: the
    bundle is asked about and loads, and no fetch is sent."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "bundle"
        assert _me(client, user_id)["prefill_offer"]["kind"] == "bundle"
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "done"
        assert world.fills == []
        assert Node.query.filter_by(human_owner_id=user_id,
                                    provenance="prefill_ca").count() == 7
        assert UserProfile.query.filter_by(user_id=user_id).count() > 0


def test_own_writing_and_no_tweets_in_the_archive_keep_the_sentence(world, monkeypatch):
    """The archive is asked and does not hold the tweets: nothing is
    asked, and a Yes from the Account page is refused for the own writing
    and the person told so, as before; nothing is fetched."""
    _bundle(world, monkeypatch)
    _archive_holds(monkeypatch, held=False)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        _own_entry(user_id)
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "bundle"
        assert PrefillOffer.query.one().archive_source == "none"
        assert _me(client, user_id)["prefill_offer"] is None
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "refused"
        assert world.fills == []
        assert _me(client, user_id)["prefill_refused"] == "own_writing"


# ── The check before the question ────────────────────────────────────────

def test_the_check_finds_the_bundle_before_the_question(world, monkeypatch):
    """At the visit after an X sign-in the check is sent once, in the
    background; while it runs the who-am-I says "checking"; it reads the
    manifest and the exclusion list only, calls no model, loads nothing,
    and then the question is asked with what the bundle holds."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        me = _me(client, user_id)
        assert len(world.checks) == 1
        assert me["prefill_offer"] == {"state": "checking"}
        assert _me(client, user_id)["prefill_offer"] == {"state": "checking"}
        assert len(world.checks) == 1        # not sent twice
        read = []
        for name in ("read_bytes", "read_range", "list"):
            real = getattr(type(pb.configured_storage()), name)
            monkeypatch.setattr(type(pb.configured_storage()), name,
                                lambda self, *a, _r=real, _n=name:
                                read.append((_n, a[0])) or _r(self, *a))
        assert po.run_check(world.checks[0]) == "bundle"
        assert sorted(read) == [("read_bytes", "bundles/1001/manifest.json"),
                                ("read_bytes", "excluded/1001.json")]
        me = _me(client, user_id)
        assert me["prefill_offer"] == {"state": "ask", "kind": "bundle",
                                       "profile": True, "intentions": True}
        assert world.calls == [] and world.dispatched == []
        assert Node.query.filter_by(human_owner_id=user_id).count() == 0
        offer = PrefillOffer.query.one()
        assert (offer.status, offer.source) == ("bundle", "bundle")


def test_a_bundle_with_a_profile_and_no_intentions_says_so(world, monkeypatch):
    _no_archive(monkeypatch)
    _put_bundle(world, [_entry(i) for i in range(3)])
    manifest = pb.read_manifest(world.storage, "1001")
    manifest["counts"] = {"nodes": 3, "profiles": 1, "intentions": 0}
    pb.write_manifest(world.storage, manifest)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        po.run_check(world.checks[0])
        assert _me(client, user_id)["prefill_offer"] == {
            "state": "ask", "kind": "bundle", "profile": True,
            "intentions": False}


def test_an_excluded_x_id_is_offered_nothing_and_the_archive_is_not_asked(
        world, monkeypatch):
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    monkeypatch.setattr(po, "archive_reachable", lambda: True)
    pb.write_exclusion(world.storage, "1001", "declined")
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "none"
        assert PrefillOffer.query.one().error == "excluded"
        assert _me(client, user_id)["prefill_offer"] is None


def test_a_check_that_does_not_answer_in_time_counts_as_nothing(world, monkeypatch):
    """The flow waits CHECK_WAIT for the answer; after that the question
    is not asked (the person goes on), and the check is sent again at a
    visit RECHECK_AFTER later. A late answer still offers it."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        start = datetime.utcnow()
        monkeypatch.setattr(po, "_now", lambda: start + po.CHECK_WAIT)
        assert _me(client, user_id)["prefill_offer"] is None
        assert len(world.checks) == 1
        monkeypatch.setattr(po, "_now", lambda: start + po.RECHECK_AFTER
                            + timedelta(seconds=1))
        _me(client, user_id)
        assert len(world.checks) == 2
        assert po.run_check(world.checks[-1]) == "bundle"
        assert _me(client, user_id)["prefill_offer"]["state"] == "ask"


def test_no_check_without_an_x_sign_in_an_open_question_or_ai(world, monkeypatch):
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        client = prod.test_client()
        unproven = _x_user(username="u1", twitter_handle=None).id
        answered = _x_user(username="u2", twitter_id="2002",
                           twitter_handle="u2", prefill_consent="no").id
        no_ai = _x_user(username="u3", twitter_id="2003", twitter_handle="u3",
                        default_ai_usage="none").id
        for user_id in (unproven, answered, no_ai):
            assert _me(client, user_id)["prefill_offer"] is None
        assert world.checks == [] and PrefillOffer.query.count() == 0


# ── The Yes and the wait ─────────────────────────────────────────────────

def test_the_wait_follows_the_load_and_ends_after_the_limit(world, monkeypatch):
    """After the Yes the screen follows the bundle's load ("checking",
    then "preparing", then "ready"); a load still under way WAIT_LIMIT
    after the Yes says waited_out, and the person goes on."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        po.run_check(world.checks[0])
        _login(client, user_id)
        point = _yes(client).get_json()["user"]["starting_point"]
        assert point["status"] == "checking" and point["kind"] == "bundle"
        assert point["waited_out"] is False
        load_id = world.dispatched[-1]
        assert pbl.run_load(load_id, max_chunks=1,
                            dispatch=lambda *a, **k: None) == "continuing"
        _login(client, user_id)
        poll = client.get("/api/dashboard/starting-point").get_json()
        assert poll["starting_point"]["status"] == "preparing"
        real_now = po._now
        later = datetime.utcnow() + po.WAIT_LIMIT
        monkeypatch.setattr(po, "_now", lambda: later)
        poll = client.get("/api/dashboard/starting-point").get_json()
        assert poll["starting_point"]["waited_out"] is True
        monkeypatch.setattr(po, "_now", real_now)
        assert _run_until_done(load_id) == "done"
        _login(client, user_id)
        poll = client.get("/api/dashboard/starting-point").get_json()
        assert poll["starting_point"]["status"] == "ready"
        assert poll["starting_point"]["waited_out"] is False


def test_ai_usage_none_asks_nothing_and_a_yes_loads_nothing(world, monkeypatch):
    """No AI means no AI: the check is not made and the question not
    asked; a Yes from the Account page is refused as before (nothing is
    fetched or loaded, no model is called)."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True, default_ai_usage="none").id
        client = prod.test_client()
        assert _me(client, user_id)["prefill_offer"] is None
        _login(client, user_id)
        _yes(client)
        for load_id in list(world.dispatched):
            assert _run_until_done(load_id) in ("refused", "no_bundle")
        assert world.checks == [] and world.fills == []
        assert Node.query.filter_by(human_owner_id=user_id).count() == 0
        assert world.calls == []


# ── The empty account ────────────────────────────────────────────────────

def test_an_empty_account_is_told_once_on_home(world, monkeypatch):
    """Let in with no entries at all: the who-am-I says
    empty_account_notice until Home has shown it once (POST
    /api/dashboard/empty-notice). Never while the question is to be
    asked or the starting point is being prepared, never for an account
    with entries, never for one not let in."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        email_user = User(username="mail", email="m@example.invalid",
                          approved=True, last_seen_at=datetime.utcnow())
        waiting = User(username="wait", approved=False)
        writer = User(username="writer", approved=True)
        db.session.add_all([email_user, waiting, writer])
        db.session.commit()
        _own_entry(writer.id)
        assert _me(client, email_user.id)["empty_account_notice"] is True
        assert _me(client, waiting.id)["empty_account_notice"] is False
        assert _me(client, writer.id)["empty_account_notice"] is False
        _login(client, email_user.id)
        resp = client.post("/api/dashboard/empty-notice")
        assert resp.status_code == 200
        assert resp.get_json()["user"]["empty_account_notice"] is False
        assert _me(client, email_user.id)["empty_account_notice"] is False


def test_no_empty_notice_while_the_question_or_the_load_comes_first(world, monkeypatch):
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(approved=True).id
        client = prod.test_client()
        assert _me(client, user_id)["empty_account_notice"] is False  # checking
        po.run_check(world.checks[0])
        assert _me(client, user_id)["empty_account_notice"] is False  # ask
        _login(client, user_id)
        _yes(client)
        assert _me(client, user_id)["empty_account_notice"] is False  # loading
        assert _run_until_done(world.dispatched[-1]) == "done"
        assert _me(client, user_id)["empty_account_notice"] is False  # filled
        # "Not now" on an empty account: Home tells them once.
        other = _x_user(username="bo", twitter_id="3003", twitter_handle="bo",
                        approved=True).id
        _me(client, other)
        po.run_check(world.checks[-1])
        _login(client, other)
        client.put("/api/dashboard/user", json={"prefill_consent": "no"})
        assert _me(client, other)["empty_account_notice"] is True


def test_a_yes_that_finds_nothing_says_so(world, monkeypatch):
    """A Yes from the Account page for an X id with no bundle and nothing
    in the archive: nothing is loaded, and the person is told
    ("nothing_found") instead of nothing happening."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        user_id = _x_user(username="bo", twitter_id="3003",
                          twitter_handle="bo", approved=True).id
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "none"
        _login(client, user_id)
        _yes(client)
        for load_id in list(world.dispatched):
            assert _run_until_done(load_id) == "no_bundle"
        me = _me(client, user_id)
        assert me["prefill_refused"] == "nothing_found"
        assert me["starting_point"] is None and world.fills == []


def test_a_prepared_account_already_filled_is_not_asked(world, monkeypatch):
    """The admin made the account ready from its bundle before its owner
    signed in: nothing to fill, so "Should Loore fill your account" is
    not asked (the Account page's select still takes an answer)."""
    from backend.tests.test_prefill_bundles import _start
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        assert _run_until_done(load.id) == "done"
        user = db.session.get(User, load.user_id)
        user.twitter_handle = "alice"
        db.session.commit()
        client = prod.test_client()
        _me(client, load.user_id)
        assert po.run_check(world.checks[-1]) == "bundle"
        assert _me(client, load.user_id)["prefill_offer"] is None


# ── The review's fixes ───────────────────────────────────────────────────

def _bo():
    return _x_user(username="bo", twitter_id="3003", twitter_handle="bo",
                   approved=True).id


def test_a_check_lost_after_a_yes_ends_the_wait_and_is_sent_again(world, monkeypatch):
    """A Yes on the Account page while the check runs, and the check's
    task is lost: the person waits at most WAIT_LIMIT (then waited_out,
    and they go on), and a visit RECHECK_AFTER later sends the check
    again."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    monkeypatch.setattr(po, "archive_reachable", lambda: True)
    prod = world.prod()
    with prod.app_context():
        user_id = _bo()
        client = prod.test_client()
        _me(client, user_id)
        assert len(world.checks) == 1            # sent, never answers
        _login(client, user_id)
        _yes(client)
        for load_id in list(world.dispatched):   # the bundle path: none
            assert _run_until_done(load_id) == "no_bundle"
        point = _me(client, user_id)["starting_point"]
        assert (point["status"], point["waited_out"]) == ("checking", False)
        real_now = po._now
        start = datetime.utcnow()
        monkeypatch.setattr(po, "_now", lambda: start + po.WAIT_LIMIT)
        point = _me(client, user_id)["starting_point"]
        assert (point["status"], point["waited_out"]) == ("checking", True)
        assert len(world.checks) == 1
        monkeypatch.setattr(po, "_now", lambda: start + po.RECHECK_AFTER
                            + timedelta(seconds=1))
        _me(client, user_id)
        assert len(world.checks) == 2            # sent again
        assert PrefillOffer.query.one().fill_when_found is True
        monkeypatch.setattr(po, "_now", real_now)


def test_a_yes_after_nothing_found_checks_again_at_most_once_a_day(world, monkeypatch):
    """Yes again and again after "nothing found": no new check until a day
    has passed, and meanwhile the person is told at once."""
    _bundle(world, monkeypatch)
    monkeypatch.setattr(po, "archive_reachable", lambda: True)
    monkeypatch.setattr(ca, "snapshot_holds_account", lambda *a, **k: False)
    monkeypatch.setattr(ca, "v1_enabled", lambda: False)
    prod = world.prod()
    with prod.app_context():
        user_id = _bo()
        client = prod.test_client()
        _me(client, user_id)
        assert po.run_check(world.checks[0]) == "none"
        for _ in range(3):
            _login(client, user_id)
            _yes(client)
            for load_id in list(world.dispatched):
                _run_until_done(load_id)
            del world.dispatched[:]
            assert _me(client, user_id)["prefill_refused"] == "nothing_found"
        assert len(world.checks) == 1
        later = datetime.utcnow() + po.YES_RECHECK_AFTER
        monkeypatch.setattr(po, "_now", lambda: later)
        _login(client, user_id)
        _yes(client)
        _login(client, user_id)
        _yes(client)
        assert len(world.checks) == 2


def _payments_on(app):
    app.config["PAYMENTS_ENABLED"] = True


def test_the_day_s_limit_holds_for_a_person_whose_material_loads(world, monkeypatch):
    """Payments on. A person who signed up on their own and waits under
    the day's limit: their bundle loads, and they still wait (the gate's
    rule, not a let-in of its own); the account is not marked prepared,
    so it stays in the count. One not held is let in by the same gate."""
    from backend.utils import trial_alerts
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        _payments_on(prod)
        held_id = _x_user(approval_hold_at=datetime.utcnow()).id
        client = prod.test_client()
        _login(client, held_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "done"
        held = db.session.get(User, held_id)
        assert held.approved is False and held.approval_hold_at is not None
        assert trial_alerts.prepared_ahead(held) is False
        assert Node.query.filter_by(human_owner_id=held_id,
                                    provenance="prefill_ca").count() == 7


def test_one_not_held_is_let_in_by_the_gate_and_counted(world, monkeypatch):
    from backend.utils import trial_alerts
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        _payments_on(prod)
        user_id = _x_user().id
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "done"
        user = db.session.get(User, user_id)
        assert user.approved is True and user.let_in_at is not None
        assert trial_alerts.outside_places_since(
            datetime.utcnow() - timedelta(days=1)) == 1


def test_an_account_the_admin_prepared_keeps_today_s_rule(world, monkeypatch):
    """Prepared in advance (the admin's pre-fill marks) and its owner's
    Yes: the load lets it in as before and keeps the marks."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        _payments_on(prod)
        user_id = _x_user(prefilled_handle="alice",
                          prefilled_at=datetime.utcnow()
                          - timedelta(days=3)).id
        client = prod.test_client()
        _login(client, user_id)
        _yes(client)
        assert _run_until_done(world.dispatched[-1]) == "done"
        user = db.session.get(User, user_id)
        assert user.approved is True
        assert user.prefilled_handle == "alice"
