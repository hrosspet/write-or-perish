"""Home tells an account Loore prepared ahead of its owner, whose owner got
no letter, once, that Loore started it from their public tweets and how to
remove them (Peter, 2026-12-15: "yes pls" to "one sentence shown once to
such a person, saying that Loore started their account from their public
tweets and that they can remove them on the Account page"; an invited
person "was already told in the invitation letter. And shouldn't be asked
either."). backend/utils/prefill_offer.prepared_notice.

Reuses test_prefill_bundles.py's servers (a lab, a bucket directory,
production apps); no network and no model: a model call is recorded by
the fixture and every test checks there was none.
"""
from datetime import datetime, timedelta

from backend.models import Cohort, CohortInvitation, UserArtifact, UserProfile
from backend.tests.test_prefill_bundles import (  # noqa: F401
    Node, User, _bundle, _login, _run_until_done, _start, _x_user, db, pb,
    pbl, world)
from backend.tests.test_first_question_thread_prefill import (
    answer_the_first_question)
from backend.tests.test_prefill_offer import _me, _no_archive, _own_entry
from backend.utils import prefill_offer as po
from backend.utils.prepared_accounts import leave_alpha_at_sign_in

BOTH = {"profile": True, "intentions": True}


def _first_sign_in(user):
    """The sign-in finishers' step before the sign-in is recorded
    (prepared_accounts.leave_alpha_at_sign_in), then the record."""
    leave_alpha_at_sign_in(user)
    user.last_seen_at = datetime.utcnow()
    user.twitter_handle = user.twitter_handle or user.username
    db.session.commit()


def _prepared(username="pia", twitter_id="2002", tweets=3, profile=True,
              intentions=True, claimed_now=True, **kw):
    """An account the admin's pre-fill made ready (its marks, its tweets,
    the profile and intentions drafted from them), whose owner has now
    signed in with X for the first time (``claimed_now``: after A.209
    shipped) and was let in."""
    fields = dict(username=username, twitter_id=twitter_id,
                  twitter_handle=None, prefilled_handle=username,
                  prefilled_at=datetime.utcnow() - timedelta(days=3),
                  approved=True, last_seen_at=None)
    fields.update(kw)
    user = _x_user(**fields)
    for i in range(tweets):
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", origin="twitter", provenance="prefill_ca",
                    source_key=f"twitter:{twitter_id}{i:03d}", token_count=5)
        node.set_content(f"tweet {i}")
        db.session.add(node)
    if profile:
        row = UserProfile(user_id=user.id, generated_by="gpt-6.1-sol",
                          generation_type="integration",
                          source_origin_stats={"twitter": {"nodes": tweets,
                                                           "tokens": 15}})
        row.set_content("a drafted profile")
        db.session.add(row)
    if intentions:
        row = UserArtifact(user_id=user.id, kind="intentions",
                           title="Intentions", generated_by="gpt-6.1-sol",
                           tokens_used=100)
        row.set_content("drafted intentions")
        db.session.add(row)
    db.session.commit()
    if claimed_now:
        _first_sign_in(user)
    return user.id


def _letter(code, **kw):
    """An invitation of the first letters (ids and times only)."""
    cohort = Cohort.query.first()
    if cohort is None:
        cohort = Cohort(name="Letters")
        db.session.add(cohort)
        db.session.flush()
    db.session.add(CohortInvitation(cohort_id=cohort.id, code=code, **kw))
    db.session.commit()


def test_a_prepared_account_without_a_letter_is_told_once(world, monkeypatch):
    """The who-am-I says what Loore drafted (the sentence follows it)
    until Home has shown it (POST /api/dashboard/prepared-notice); then
    never again. Nothing is asked, loaded, fetched or called, and the
    empty-account notice is not shown beside it."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        both = _prepared()
        profile_only = _prepared(username="pro", twitter_id="2003",
                                 intentions=False)
        tweets_only = _prepared(username="twe", twitter_id="2004",
                                profile=False, intentions=False)
        no_ai = _prepared(username="nai", twitter_id="2005",
                          default_ai_usage="none")
        me = _me(client, both)
        assert me["prepared_account_notice"] == BOTH
        assert me["empty_account_notice"] is False
        assert me["prefill_offer"] is None
        assert _me(client, profile_only)["prepared_account_notice"] == {
            "profile": True, "intentions": False}
        assert _me(client, tweets_only)["prepared_account_notice"] == {
            "profile": False, "intentions": False}
        # AI usage None changes nothing the sentence says.
        assert _me(client, no_ai)["prepared_account_notice"] == BOTH
        _login(client, both)
        resp = client.post("/api/dashboard/prepared-notice")
        assert resp.status_code == 200
        assert resp.get_json()["user"]["prepared_account_notice"] is None
        assert _me(client, both)["prepared_account_notice"] is None
        seen = db.session.get(User, both).prepared_notice_seen_at
        assert seen is not None
        # Shown again on another device before it knew: the first time stays.
        _login(client, both)
        client.post("/api/dashboard/prepared-notice")
        assert db.session.get(User, both).prepared_notice_seen_at == seen
        user = db.session.get(User, both)
        assert user.prefill_consent is None
        assert world.calls == [] and world.dispatched == []
        assert world.fills == [] and world.merges == []
        assert Node.query.filter_by(human_owner_id=both,
                                    deleted_at=None).count() == 3


def test_an_account_the_admin_loaded_from_its_bundle_is_told(world, monkeypatch):
    """The real way in: the admin's "Make ready from prepared material",
    then the owner's X sign-in, without a letter. The bundle's profile and
    intentions are there, so the sentence names both."""
    _bundle(world, monkeypatch)
    _no_archive(monkeypatch)
    prod = world.prod()
    with prod.app_context():
        load, _ = _start("alice")
        assert _run_until_done(load.id) == "done"
        user = db.session.get(User, load.user_id)
        user.approved = True
        user.twitter_handle = "alice"
        _first_sign_in(user)
        assert db.session.get(User, load.user_id).prepared_claimed_at
        client = prod.test_client()
        assert _me(client, load.user_id)["prepared_account_notice"] == BOTH
        # The tweets question is not asked of it (PR 918).
        assert po.run_check(world.checks[-1]) == "bundle"
        me = _me(client, load.user_id)
        assert me["prefill_offer"] is None
        assert me["prepared_account_notice"] == BOTH
        assert world.calls == []


def test_who_is_not_told(world, monkeypatch):
    """Not an account a person filled by their own Yes (no marks), not one
    whose owner answered the tweets question either way, not one waiting
    to be let in, not one an admin deactivated, not one whose pre-filled
    tweets are all deleted ("Delete all my content" hides them at once)."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        own_yes = _prepared(username="own", twitter_id="3001",
                            prefilled_handle=None, prefilled_at=None)
        said_yes = _prepared(username="yes", twitter_id="3002",
                             prefill_consent="yes")
        said_no = _prepared(username="nop", twitter_id="3003",
                            prefill_consent="no")
        waiting = _prepared(username="wai", twitter_id="3004",
                            approved=False)
        blocked = _prepared(username="blk", twitter_id="3005",
                            approved=False, deactivated_at=datetime.utcnow())
        emptied = _prepared(username="emp", twitter_id="3006")
        Node.query.filter_by(human_owner_id=emptied).update(
            {"deleted_at": datetime.utcnow()})
        db.session.commit()
        for user_id in (own_yes, said_yes, said_no, waiting, blocked,
                        emptied):
            assert _me(client, user_id)["prepared_account_notice"] is None, \
                db.session.get(User, user_id).username
        assert world.calls == []


def test_an_account_its_owner_used_before_is_never_told(world, monkeypatch):
    """Review of PR 929: an account pre-filled months ago that its owner
    has used since (signed in before A.209 shipped, so never marked) is
    not told, with writing of its own or without; a later sign-in does
    not mark it either. On deploy day nobody is told."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        months = datetime.utcnow() - timedelta(days=90)
        used = _prepared(username="old", twitter_id="6001", claimed_now=False,
                         prefilled_at=months, approved_at=months,
                         accepted_terms_at=months,
                         last_seen_at=datetime.utcnow() - timedelta(days=1),
                         twitter_handle="old")
        for i in range(5):
            _own_entry(used, f"my own note {i}")
        quiet = _prepared(username="qui", twitter_id="6002", claimed_now=False,
                          last_seen_at=months, twitter_handle="qui")
        for user_id in (used, quiet):
            user = db.session.get(User, user_id)
            leave_alpha_at_sign_in(user)   # a sign-in today
            db.session.commit()
            assert db.session.get(User, user_id).prepared_claimed_at is None
            assert _me(client, user_id)["prepared_account_notice"] is None
        assert world.calls == []


def test_writing_of_their_own_ends_it_the_first_answer_does_not(world, monkeypatch):
    """A prepared account first signed in after the change is told; once
    the person writes an entry of their own it is not (the sentence about
    "Delete all my content" would take that writing too). The answer to
    the first question is Loore's thread and does not count, as for the
    bundle load's own-writing rule."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        answered = _prepared(username="ans", twitter_id="7001")
        answer_the_first_question(db.session.get(User, answered))
        assert _me(client, answered)["prepared_account_notice"] == BOTH
        wrote = _prepared(username="wro", twitter_id="7002")
        assert _me(client, wrote)["prepared_account_notice"] == BOTH
        _own_entry(wrote)
        assert _me(client, wrote)["prepared_account_notice"] is None
        # The mark is the first sign-in's: a second one keeps it.
        first = db.session.get(User, answered).prepared_claimed_at
        leave_alpha_at_sign_in(db.session.get(User, answered))
        assert db.session.get(User, answered).prepared_claimed_at == first


def test_an_invited_person_is_not_told(world, monkeypatch):
    """A letter told them: an invitation bound to the account (any state),
    or one for its X account that is open, declined, or was opened before
    the founder closed it. An invitation the founder closed before anyone
    opened it told nobody: that person is told."""
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        now = datetime.utcnow()
        accepted = _prepared(username="acc", twitter_id="5001")
        _letter("a", x_handle="acc", x_id="5001", user_id=accepted,
                claimed_at=now, first_opened_at=now)
        bound_closed = _prepared(username="bcl", twitter_id="5002")
        _letter("b", x_handle="bcl", x_id="5002", user_id=bound_closed,
                claimed_at=now, closed_at=now)
        still_open = _prepared(username="opn", twitter_id="5003")
        _letter("c", x_handle="opn", x_id="5003")
        declined = _prepared(username="dec", twitter_id="5004")
        _letter("d", x_handle="dec", x_id="5004", first_opened_at=now,
                declined_at=now)
        by_handle = _prepared(username="han", twitter_id="5005")
        _letter("e", x_handle="han")
        read_then_closed = _prepared(username="rtc", twitter_id="5006")
        _letter("f", x_handle="rtc", x_id="5006", first_opened_at=now,
                closed_at=now)
        closed_unread = _prepared(username="clu", twitter_id="5007")
        _letter("g", x_handle="clu", x_id="5007", closed_at=now)
        for user_id in (accepted, bound_closed, still_open, declined,
                        by_handle, read_then_closed):
            assert _me(client, user_id)["prepared_account_notice"] is None, \
                db.session.get(User, user_id).username
        assert _me(client, closed_unread)["prepared_account_notice"] == BOTH


def test_delete_all_my_content_removes_what_the_sentence_names(world, monkeypatch):
    """The sentence says "Delete all my content" on the Account page
    removes the tweets: the request hides at once the pre-filled tweets,
    the profile, the recent context and the intentions (with everything
    else of the account's content), and the notice is no longer shown.
    The purge after the grace period deletes what was hidden
    (test_user_purge)."""
    from backend.models import UserRecentContext
    from backend.utils import user_purge
    from backend.utils.profile_versions import current_profile_query
    monkeypatch.setattr(user_purge, "_dispatch_batch_cancel",
                        lambda *a, **k: None)
    _no_archive(monkeypatch)
    prod = world.prod(enabled=False)
    with prod.app_context():
        client = prod.test_client()
        user_id = _prepared()
        rc = UserRecentContext(user_id=user_id, generated_by="gpt-6-luna")
        rc.set_content("a drafted recent context")
        db.session.add(rc)
        db.session.commit()
        assert _me(client, user_id)["prepared_account_notice"] == BOTH
        # What DELETE /api/account/data does for the person's own request.
        job, created = user_purge.schedule_purge(
            db.session.get(User, user_id), requested_by_id=user_id,
            source="self", extend_waiting=True)
        assert created and job.status == "scheduled"
        db.session.expire_all()
        assert Node.query.filter_by(human_owner_id=user_id,
                                    deleted_at=None).count() == 0
        assert current_profile_query(user_id).first() is None
        assert UserArtifact.latest_for(user_id, "intentions") is None
        assert UserRecentContext.query.filter_by(user_id=user_id).count() == 0
        assert _me(client, user_id)["prepared_account_notice"] is None
        assert world.calls == []
