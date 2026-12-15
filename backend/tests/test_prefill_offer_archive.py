"""The Community Archive side of filling a new account from the person's
public tweets (A.202, backend/utils/prefill_offer.py): the check before
the question when there is no bundle (the cached daily export, then one
API request for one tweet), and the fetch after the Yes (the existing
pre-fill).

No test reaches the network or a model: the export is a small parquet
written here, every API v1 request goes to FakeV1, and a model call fails
the test. Every text is synthetic.
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_prefill_export_then_newer import (  # noqa: F401
    ACCOUNT, EXPORT_ID, TIMELINE, _db, _timeline, _timeline_requests,
    _tweet, _write_export, app, imports_mod, v1)
from backend.tests.test_community_archive_v1 import V1Error, page
from backend.models import Node, PrefillOffer, User
from backend.utils import prefill_offer as po


@pytest.fixture
def no_model(monkeypatch):
    import backend.llm_providers as lp

    def called(*a, **k):
        raise AssertionError("a model was called")
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(called))


@pytest.fixture
def hooks(monkeypatch):
    sent = {"checks": [], "fills": []}
    monkeypatch.setattr(po, "_dispatch_check", sent["checks"].append)
    monkeypatch.setattr(po, "_dispatch_fill",
                        lambda offer_id, countdown=0: sent["fills"].append(offer_id))
    return sent


def _person(consent=None, **kw):
    """An account an X sign-in made for X account ACCOUNT."""
    fields = dict(username="vee", twitter_id=str(ACCOUNT),
                  twitter_handle="vee", approved=True,
                  last_seen_at=datetime.utcnow(), prefill_consent=consent)
    fields.update(kw)
    u = User(**fields)
    _db.session.add(u)
    _db.session.commit()
    return u


def _offer(user, status="tweets", **kw):
    offer = PrefillOffer(user_id=user.id, x_id=str(ACCOUNT), status=status,
                         checked_at=datetime.utcnow(), **kw)
    _db.session.add(offer)
    _db.session.commit()
    return offer


# ── The check ────────────────────────────────────────────────────────────

def test_the_export_holding_the_account_is_enough(v1, no_model):
    """In the cached export: "tweets", from the export, with no request
    to the archive and no text kept."""
    _write_export(v1.snap, [(101, ACCOUNT, "first"), (102, ACCOUNT, "second")])
    assert po._look(str(ACCOUNT)) == ("tweets", "export", False, False, None)
    assert v1.requests == []


def test_not_in_the_export_one_request_for_one_tweet(v1, no_model):
    """The export does not hold the account (it came later): one API
    request, for one tweet, within the check's time budget."""
    _write_export(v1.snap, [])
    v1.routes[TIMELINE] = [page([_tweet(5)], "next")]
    assert po._look(str(ACCOUNT)) == ("tweets", "api", False, False, None)
    (request,) = v1.requests
    assert request["path"] == TIMELINE and request["params"]["limit"] == "1"
    assert request["timeout"] <= po.CHECK_API_SECONDS


def test_an_account_the_archive_does_not_have_is_none(v1, no_model):
    _write_export(v1.snap, [])
    v1.routes[TIMELINE] = [page([])]
    assert po._look(str(ACCOUNT))[0] == "none"
    v1.routes[TIMELINE] = [V1Error(404, "not_found")]
    assert po._look(str(ACCOUNT))[0] == "none"


def test_an_archive_that_fails_is_failed_and_not_asked_again_at_once(v1, no_model):
    _write_export(v1.snap, [])
    v1.routes[TIMELINE] = [V1Error(500, "internal")]
    status, _source, _p, _i, error = po._look(str(ACCOUNT))
    assert status == "failed" and error.startswith("api:")


def test_without_an_export_or_a_key_nothing_is_asked(v1, app, no_model):  # noqa: F811
    app.config["COMMUNITY_ARCHIVE_API_KEY"] = None
    assert po.archive_reachable() is False
    assert po._look(str(ACCOUNT))[0] == "none"
    assert v1.requests == []


def test_the_check_runs_once_at_the_visit_and_finds_the_tweets(v1, hooks, no_model):
    _write_export(v1.snap, [(101, ACCOUNT, "first")])
    user = _person()
    po.ensure_check(user)
    assert len(hooks["checks"]) == 1
    po.ensure_check(user)
    assert len(hooks["checks"]) == 1
    assert po.run_check(hooks["checks"][0]) == "tweets"
    assert po.offer_payload(user) == {"state": "ask", "kind": "tweets",
                                      "profile": False, "intentions": False,
                                      "has_profile": False}
    # Nothing was fetched or stored.
    assert Node.query.count() == 0
    offer = PrefillOffer.query.one()
    assert (offer.status, offer.source, offer.fill_status) == (
        "tweets", "export", None)


# ── The Yes and the fetch ────────────────────────────────────────────────

def test_a_yes_fetches_the_tweets_as_private_entries(v1, hooks, imports_mod, no_model):
    """The Yes starts the fetch (not a bundle load); the fetch is the
    existing pre-fill: the export, then the newer tweets through the API,
    stored private with AI usage "chat" and the archive's provenance.
    The screen follows it; few tweets: no profile is promised."""
    _write_export(v1.snap, [(101, ACCOUNT, "first"), (102, ACCOUNT, "second")])
    v1.routes[TIMELINE] = [_timeline([103, 102])]
    user = _person(consent="yes")
    offer = _offer(user)
    po.on_yes(user)
    assert hooks["fills"] == [offer.id] and hooks["checks"] == []
    point = po.starting_point(user)
    assert (point["status"], point["kind"]) == ("preparing", "tweets")
    assert po.run_fill(offer.id) == "done"
    nodes = Node.query.filter_by(human_owner_id=user.id).all()
    assert sorted(n.get_content() for n in nodes) == [
        "first", "second", "thought 103"]
    assert {(n.privacy_level, n.ai_usage, n.provenance) for n in nodes} == {
        ("private", "chat", "prefill_ca")}
    offer = _db.session.get(PrefillOffer, offer.id)
    assert (offer.fill_status, offer.tweets_created) == ("done", 3)
    assert offer.profile_expected is False
    point = po.starting_point(_db.session.get(User, user.id))
    assert (point["status"], point["profile_later"]) == ("ready", False)
    # A second Yes fetches nothing again.
    po.on_yes(_db.session.get(User, user.id))
    assert hooks["fills"] == [offer.id]


def test_a_no_before_the_fetch_runs_reads_nothing(v1, hooks, imports_mod, no_model):
    _write_export(v1.snap, [(101, ACCOUNT, "first")])
    user = _person(consent="yes")
    offer = _offer(user)
    po.start_fill(user, offer)
    user.prefill_consent = "no"
    _db.session.commit()
    assert po.run_fill(offer.id) == "stopped"
    assert v1.requests == [] and Node.query.count() == 0
    assert _db.session.get(PrefillOffer, offer.id).fill_error == "prefill_declined"


@pytest.mark.parametrize("field, value, code", [
    ("default_ai_usage", "none", "ai_opt_out"),
    ("deactivated_at", datetime(2026, 12, 1), "blocked"),
])
def test_no_ai_or_a_deactivated_account_fetches_nothing(
        v1, hooks, imports_mod, no_model, field, value, code):
    _write_export(v1.snap, [(101, ACCOUNT, "first")])
    user = _person(consent="yes")
    offer = _offer(user)
    po.start_fill(user, offer)
    setattr(user, field, value)
    if field == "deactivated_at":
        user.approved = False
    _db.session.commit()
    assert po.run_fill(offer.id) == "stopped"
    assert _db.session.get(PrefillOffer, offer.id).fill_error == code
    assert v1.requests == [] and Node.query.count() == 0


def test_an_account_with_no_own_tweets_is_nothing_found(v1, hooks, imports_mod, no_model):
    """Retweets only: nothing to bring in. The person goes on, with
    nothing promised."""
    _write_export(v1.snap, [(101, ACCOUNT, "RT @x: their words")])
    v1.routes[TIMELINE] = [_timeline([101])]
    user = _person(consent="yes")
    offer = _offer(user)
    po.start_fill(user, offer)
    assert po.run_fill(offer.id) == "none"
    assert po.starting_point(_db.session.get(User, user.id)) is None


def test_the_tweets_reaching_the_first_build_promise_the_profile():
    assert po.profile_expected({"profile_batch_queued": True}) is True
    assert po.profile_expected({"profile_threshold_tokens": 5000,
                                "imported_tokens": 5000}) is True
    assert po.profile_expected({"profile_threshold_tokens": 5000,
                                "imported_tokens": 4999}) is False


def test_the_profile_promise_holds_until_the_profile_is_there(v1, hooks, no_model):
    from backend.models import UserProfile
    user = _person(consent="yes")
    _offer(user, fill_status="done", fill_started_at=datetime.utcnow(),
           profile_expected=True)
    assert po.starting_point(user)["profile_later"] is True
    profile = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                          tokens_used=1, privacy_level="private",
                          ai_usage="chat")
    profile.set_content("a profile")
    _db.session.add(profile)
    _db.session.commit()
    assert po.starting_point(user)["profile_later"] is False


def test_the_fetch_keeps_the_account_in_the_day_s_count(v1, hooks, imports_mod, no_model):
    """A person the gate let in says Yes and their tweets come in: the
    account is not marked as prepared in advance, so it still takes its
    place in the day's count of new accounts (utils/trial_alerts)."""
    from datetime import timedelta
    from backend.utils import trial_alerts
    _write_export(v1.snap, [(101, ACCOUNT, "first")])
    v1.routes[TIMELINE] = [_timeline([101])]
    now = datetime.utcnow()
    user = _person(consent="yes", let_in_at=now)
    since = now - timedelta(days=1)
    assert trial_alerts.outside_places_since(since) == 1
    offer = _offer(user)
    po.start_fill(user, offer)
    assert po.run_fill(offer.id) == "done"
    user = _db.session.get(User, user.id)
    assert Node.query.filter_by(human_owner_id=user.id).count() == 1
    assert user.prefilled_handle is None and user.prefilled_at is None
    assert trial_alerts.prepared_ahead(user) is False
    assert trial_alerts.outside_places_since(since) == 1


# ── A bundle the account's own writing refuses: the tweets alone ─────────
# Peter, 2026-12-15: "when a bundle is refused for own writing, fetch the
# tweets alone. It gives the person what they said yes to". The bundle's
# drafted profile and intentions are not loaded; the person's profile is
# rebuilt by the import hand-off as after any import of older writing.

@pytest.fixture
def no_bundle_path(monkeypatch):
    """Nothing of the bundle runs: no load is started or sent, and no
    final merge."""
    from backend.utils import prefill_bundle_load as pbl
    from backend.utils import prefill_bundle_merge as pbm

    def ran(*a, **k):
        raise AssertionError("the bundle path ran")
    monkeypatch.setattr(pbl, "maybe_start_self_load", ran)
    monkeypatch.setattr(pbl, "_dispatch", ran)
    monkeypatch.setattr(pbm, "_dispatch", ran)
    monkeypatch.setattr(pbm, "run_merge", ran)


def _own_entry(user, text="A note I wrote myself."):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node.id


def _profile(user, text="the person's own profile"):
    from backend.models import UserProfile
    profile = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                          tokens_used=1, privacy_level="private",
                          ai_usage="chat")
    profile.set_content(text)
    _db.session.add(profile)
    _db.session.commit()
    return profile.id


def _bundle_offer(user, archive_source="export"):
    return _offer(user, status="bundle", source="bundle", bundle_profile=True,
                  bundle_intentions=True, archive_source=archive_source)


@pytest.mark.parametrize("export, api, answer", [
    ([(101, ACCOUNT, "first")], None, "export"),
    ([], [page([_tweet(5)], "next")], "api"),
    ([], [page([])], "none"),
    ([], [V1Error(500, "internal")], None),
])
def test_the_check_asks_the_archive_about_a_bundle_too(
        v1, hooks, monkeypatch, no_model, export, api, answer):
    """A bundle found: the archive is asked as for no bundle (the cached
    export, then one request for one tweet), and only whether it holds
    the tweets is kept. Without writing of the person's own the question
    is the bundle's, as before."""
    _write_export(v1.snap, export)
    if api is not None:
        v1.routes[TIMELINE] = api
    monkeypatch.setattr(po, "_look", lambda x_id: (
        "bundle", "bundle", True, True, None))
    user = _person()
    po.ensure_check(user)
    assert po.run_check(hooks["checks"][0]) == "bundle"
    offer = PrefillOffer.query.one()
    assert (offer.status, offer.archive_source) == ("bundle", answer)
    assert (offer.error or "").startswith("api:") is (answer is None)
    if answer == "export":
        assert v1.requests == []
    else:   # one request for one tweet (a failing one retried in budget)
        assert v1.requests and {(r["path"], r["params"]["limit"])
                                for r in v1.requests} == {(TIMELINE, "1")}
    assert po.offer_payload(user) == {"state": "ask", "kind": "bundle",
                                      "profile": True, "intentions": True}
    assert Node.query.count() == 0 and hooks["fills"] == []


@pytest.mark.parametrize("archive, asked", [
    ("export", True), ("api", True), ("none", False), (None, False)])
def test_own_writing_is_asked_about_the_tweets_alone(v1, hooks, no_model,
                                                     archive, asked):
    """The account holds writing of its own, so the bundle would be
    refused: the question is the tweets alone's, when the archive is known
    to hold them; else nothing is asked, as before. ``has_profile`` picks
    the words: a profile the account has is updated, not drafted."""
    user = _person()
    _bundle_offer(user, archive)
    _own_entry(user)
    tweets = {"state": "ask", "kind": "tweets", "profile": False,
              "intentions": False, "has_profile": False}
    assert po.offer_payload(user) == (tweets if asked else None)
    _profile(user)
    assert po.offer_payload(user) == (
        dict(tweets, has_profile=True) if asked else None)


def test_a_yes_fetches_the_tweets_alone_and_nothing_of_the_bundle(
        v1, hooks, imports_mod, no_model, no_bundle_path):
    """The Yes starts the fetch of the tweets (the existing pre-fill: the
    export, then the newer ones through the API), stored private with AI
    usage "chat" and the archive's provenance. No bundle load, no bundle
    profile or intentions, no merge, no model; the person's writing stays.
    The profile follows the import hand-off: this one has no cutoff, so
    the fetch leaves its rows as they are and flags a rebuild from
    scratch (the hand-off on an edited profile with a cutoff is pinned
    below). Nobody is let in."""
    from backend.models import PrefillBundleLoad, UserArtifact
    from backend.utils.profile_versions import current_profile_query
    _write_export(v1.snap, [(101, ACCOUNT, "first"), (102, ACCOUNT, "second")])
    v1.routes[TIMELINE] = [_timeline([103, 102])]
    user = _person(consent="yes", approved=False)
    own = _own_entry(user)
    profile_id = _profile(user)
    offer = _bundle_offer(user)
    po.on_yes(user)
    assert hooks["fills"] == [offer.id] and hooks["checks"] == []
    assert po.prefill_refused(user) is None
    point = po.starting_point(user)
    assert (point["status"], point["kind"]) == ("preparing", "tweets")
    assert po.run_fill(offer.id) == "done"
    tweets = Node.query.filter_by(human_owner_id=user.id,
                                  origin="twitter").all()
    assert sorted(n.get_content() for n in tweets) == [
        "first", "second", "thought 103"]
    assert {(n.privacy_level, n.ai_usage, n.provenance) for n in tweets} == {
        ("private", "chat", "prefill_ca")}
    assert _db.session.get(Node, own).get_content() == "A note I wrote myself."
    assert PrefillBundleLoad.query.count() == 0
    assert UserArtifact.query.filter_by(user_id=user.id).count() == 0
    profiles = current_profile_query(user.id).all()
    assert [p.id for p in profiles] == [profile_id]
    assert profiles[0].get_content() == "the person's own profile"
    user = _db.session.get(User, user.id)
    assert user.on_paid_plan and user.profile_needs_full_regen is True
    assert user.approved is False
    point = po.starting_point(user)
    assert (point["status"], point["kind"], point["profile_later"]) == (
        "ready", "tweets", False)
    assert po.prefill_refused(user) is None
    # A second Yes fetches nothing again.
    po.on_yes(user)
    assert hooks["fills"] == [offer.id]


def test_the_import_hand_off_rebuilds_an_edited_profile_as_for_any_import(
        v1, hooks, imports_mod, no_model, no_bundle_path, monkeypatch):
    """Pinned as it is today (review of PR 927, finding 1; Peter's
    coordinator: the behaviour stays, the claims change). The fetch hands
    off like any import of older writing, as an upload of the person's
    own X archive does. On a plan that gets profile updates, a profile
    chain that covers writing after the oldest fetched tweet is re-tipped
    at once (exports.revert_profile_for_import): the current profile
    becomes a "revert" copy of the last machine version before that
    tweet, and the person's edit waits as the version the rebuild merges
    back in through the model (#183), when the Batch seed runs after
    the quiet period. No model is called by the fetch, and nothing of
    the bundle is used."""
    from backend.models import UserProfile
    from backend.tasks import profile_batch
    from backend.utils.prefill_bundle_load import own_writing_reason
    from backend.utils.profile_versions import coverage_of, current_profile_query
    seeds = []
    monkeypatch.setattr(profile_batch.seed_profile_batch_for_user, "delay",
                        lambda *a, **k: seeds.append(("now", a, k)))
    monkeypatch.setattr(profile_batch.seed_profile_batch_for_user,
                        "apply_async",
                        lambda *a, **k: seeds.append(("later", a, k)))
    # Tweets 101 and 102 are from 2026-11-01, 103 from 2026-11-20.
    _write_export(v1.snap, [(101, ACCOUNT, "first"), (102, ACCOUNT, "second")])
    v1.routes[TIMELINE] = [_timeline([103, 102])]
    user = _person(consent="yes", plan="alpha")
    assert user.on_paid_plan
    oct_, nov = datetime(2026, 10, 1), datetime(2026, 11, 10)
    first = UserProfile(user_id=user.id, generated_by="gpt-5.5", tokens_used=0,
                        generation_type="iterative", source_tokens_used=90_000,
                        source_data_cutoff=oct_, source_rendered_at=oct_,
                        created_at=oct_)
    first.set_content("OCTOBER, BY A MODEL")
    _db.session.add(first)
    _db.session.flush()
    second = UserProfile(user_id=user.id, generated_by="gpt-5.5",
                         tokens_used=0, generation_type="update",
                         source_tokens_used=180_000, source_data_cutoff=nov,
                         source_rendered_at=nov, parent_profile_id=first.id,
                         created_at=nov)
    second.set_content("NOVEMBER, BY A MODEL")
    _db.session.add(second)
    _db.session.commit()
    # The person's edit of the November version (routes/profile.py).
    edit = UserProfile(user_id=user.id, generated_by="user", tokens_used=0,
                       ai_usage="chat", parent_profile_id=second.id,
                       created_at=nov + timedelta(days=1),
                       **coverage_of(user, second))
    edit.set_content("NOVEMBER, CORRECTED BY ME")
    _db.session.add(edit)
    _db.session.commit()
    first_id, edit_id = first.id, edit.id
    assert own_writing_reason(user.id) == "own_writing"
    assert current_profile_query(user.id).first().id == edit_id
    offer = _bundle_offer(user)
    po.on_yes(user)
    assert po.run_fill(offer.id) == "done"

    user = _db.session.get(User, user.id)
    current = current_profile_query(user.id).first()
    # The current profile is now a copy of the October version, the last
    # one before the oldest fetched tweet; replies and the Profile page
    # read it until the rebuild.
    assert (current.generation_type, current.parent_profile_id,
            current.generated_by) == ("revert", first_id, "gpt-5.5")
    assert current.get_content() == "OCTOBER, BY A MODEL"
    # The edit is kept, and the rebuild merges it back in.
    assert _db.session.get(UserProfile, edit_id).get_content() == (
        "NOVEMBER, CORRECTED BY ME")
    assert user.profile_pending_merge_id == edit_id
    assert not user.profile_needs_full_regen
    assert UserProfile.query.filter_by(user_id=user.id).count() == 4
    # The account is pinned to the Batch path (as by every pre-fill), and
    # two seeds are sent: the import hand-off's after the 30-minute quiet
    # period, and the pre-fill's own at once.
    assert user.profile_force_batch is True
    assert seeds == [
        ("later", ((user.id,), {"ignore_backoff": True, "after_import": True}),
         {"countdown": 1800}),
        ("now", (user.id,), {"ignore_backoff": True}),
    ]


@pytest.mark.parametrize("provenance, ai_usage, reason", [
    ("archive_upload", "none", "own_writing"),
    ("archive_upload", "train", "own_writing"),
    (None, "chat", "unlabelled_tweets"),
])
def test_the_tweets_alone_add_no_duplicates_and_keep_the_settings(
        v1, hooks, imports_mod, no_model, no_bundle_path, provenance,
        ai_usage, reason):
    """The account holds the person's own X archive (or tweets an old
    pre-fill left without a provenance): that is why the bundle is
    refused. The fetch matches tweets on their id, so each tweet stays one
    entry; the ones already there keep their provenance and AI usage (a
    fetch never sets a tweet marked None to Chat, nor one at Train to
    Chat), and only the newer one comes in."""
    from backend.routes.import_data import create_twitter_nodes
    from backend.utils.prefill_bundle_load import own_writing_reason
    _write_export(v1.snap, [(101, ACCOUNT, "first"), (102, ACCOUNT, "second")])
    v1.routes[TIMELINE] = [_timeline([103, 102])]
    user = _person(consent="yes")
    rows = [{"id_str": str(i), "full_text": text, "is_reply": False,
             "created_at": "Sun Nov 01 10:00:00 +0000 2026", "token_count": 2}
            for i, text in ((101, "first"), (102, "second"))]
    if provenance:
        create_twitter_nodes(user.id, iter(rows), 2, "separate_nodes", True,
                             "private", ai_usage, None, provenance=provenance)
    else:
        for row in rows:
            node = Node(user_id=user.id, human_owner_id=user.id,
                        node_type="user", privacy_level="private",
                        ai_usage=ai_usage, origin="twitter",
                        source_key=f"twitter:{row['id_str']}")
            node.set_content(row["full_text"])
            _db.session.add(node)
        _db.session.commit()
    assert own_writing_reason(user.id) == reason
    offer = _bundle_offer(user)
    po.on_yes(user)
    assert hooks["fills"] == [offer.id]
    assert po.run_fill(offer.id) == "done"
    nodes = {n.source_key: n for n in
             Node.query.filter_by(human_owner_id=user.id).all()}
    assert Node.query.filter_by(human_owner_id=user.id).count() == 3
    assert sorted(nodes) == ["twitter:101", "twitter:102", "twitter:103"]
    for key in ("twitter:101", "twitter:102"):
        assert (nodes[key].provenance, nodes[key].ai_usage) == (
            provenance, ai_usage)
    assert (nodes["twitter:103"].provenance, nodes["twitter:103"].ai_usage) \
        == ("prefill_ca", "chat")
    assert _db.session.get(PrefillOffer, offer.id).tweets_created == 1


def test_without_own_writing_the_bundle_loads_as_before(v1, hooks, monkeypatch,
                                                        no_model):
    """The archive holding the tweets changes nothing for an account
    without writing of its own: the Yes starts the bundle's load (its
    profile, intentions and merge), not the fetch."""
    from backend.utils import prefill_bundle_load as pbl
    started = []
    monkeypatch.setattr(pbl, "maybe_start_self_load",
                        lambda u, dispatch=None: started.append(u.id) or "load")
    user = _person(consent="yes")
    _bundle_offer(user)
    assert po.on_yes(user) == "load"
    assert started == [user.id] and hooks["fills"] == []
