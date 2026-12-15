"""The Community Archive side of filling a new account from the person's
public tweets (A.202, backend/utils/prefill_offer.py): the check before
the question when there is no bundle (the cached daily export, then one
API request for one tweet), and the fetch after the Yes (the existing
pre-fill).

No test reaches the network or a model: the export is a small parquet
written here, every API v1 request goes to FakeV1, and a model call fails
the test. Every text is synthetic.
"""
from datetime import datetime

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
                                      "profile": False, "intentions": False}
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
