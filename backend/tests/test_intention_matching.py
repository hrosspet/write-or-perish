"""Taking part ("Look for people whose intentions meet mine",
utils/intention_matching.py): the switch, what stops while it is off, and
who is then not shown to others.

The real app and the stand-in model of test_introductions. The people are
made up.
"""
from datetime import datetime

import pytest

from backend.models import (
    APICostLog, ExternalAccount, Introduction, IntroductionSearch,
    Node, PublicPerson, User,
)
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _ann, _client, _db, _found, _intends, _pool, _publish,
    _write_profile, app, export, model, queued, real_app,
)
from backend.utils import intention_matching as matching
from backend.utils import introduction_jobs as jobs

ME = "/api/dashboard/user"


def _set(app, user, value):  # noqa: F811
    return _client(app, user).put(ME, json={"intention_matching": value})


def _payload(app, user):  # noqa: F811
    return _client(app, user).get("/api/dashboard/?profile=0").get_json()[
        "user"]


def _state(app, user):  # noqa: F811
    return _client(app, user).get(API).get_json()


# ── The switch ──────────────────────────────────────────────────────────

def test_off_until_the_person_turns_it_on(app):  # noqa: F811
    ann = User(username="new", approved=True, accepted_terms_version="x",
               plan="alpha", default_ai_usage="chat")
    _db.session.add(ann)
    _db.session.commit()
    app.config["INTRODUCTIONS_USER_IDS"] = {ann.id}
    assert ann.intention_matching_enabled is False
    assert _payload(app, ann)["intention_matching"] is False
    answer = _set(app, ann, True)
    assert answer.status_code == 200
    assert answer.get_json()["user"]["intention_matching"] is True
    assert matching.takes_part(ann)
    assert _set(app, ann, False).get_json()["user"][
        "intention_matching"] is False


@pytest.mark.parametrize("value", ["true", 1, None, {}])
def test_only_true_and_false(app, value):  # noqa: F811
    ann = _ann(app, intention_matching_enabled=False)
    assert _set(app, ann, value).status_code == 400
    assert ann.intention_matching_enabled is False


def test_only_where_introductions_is_available(app):  # noqa: F811
    ben = _ann(app, "ben", listed=False, intention_matching_enabled=False)
    assert "intention_matching" not in _payload(app, ben)
    assert _set(app, ben, True).status_code == 200    # as any unknown key
    assert ben.intention_matching_enabled is False
    ann = _ann(app)
    app.config["INTRODUCTIONS_V1"] = False
    payload = _payload(app, ann)
    assert "intention_matching" not in payload
    assert "introductions_available" not in payload


def test_with_ai_usage_off_it_cannot_be_turned_on(app):  # noqa: F811
    ann = _ann(app, default_ai_usage="none",
               intention_matching_enabled=False)
    answer = _set(app, ann, True)
    assert answer.status_code == 409
    assert answer.get_json() == {"error": matching.AI_OFF, "code": "ai_off"}
    assert ann.intention_matching_enabled is False
    # Turned on before AI usage went off: it reads as off.
    ben = _ann(app, "ben", default_ai_usage="none")
    assert _payload(app, ben)["intention_matching"] is False
    assert _set(app, ben, False).status_code == 200


# ── Nothing looks for people ────────────────────────────────────────────

def test_off_no_search_starts(app, model, queued):  # noqa: F811
    ann = _ann(app, intention_matching_enabled=False)
    _write_profile(ann)
    _pool()
    _intends(ann)
    answer = _client(app, ann).post(f"{API}/search")
    assert answer.status_code == 409
    assert answer.get_json()["code"] == "matching_off"
    state = _state(app, ann)
    assert state["can_search"] is False
    assert state["refusal"] == {"code": "matching_off",
                                "text": matching.OFF}
    assert queued == [] and model.calls == []


def test_turning_it_off_ends_the_search_that_runs(
        app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    _pool()
    _intends(ann)
    search = jobs.start_search(ann)
    model.before["introduction_texts"] = lambda: (
        model.before.clear(), _set(app, ann, False))
    with pytest.raises(jobs.Gone):
        jobs.run_search(search.id)
    _db.session.expire_all()
    search = IntroductionSearch.query.one()
    assert (search.state, search.error) == ("failed", matching.OFF)
    assert Introduction.query.count() == 0
    # It does not count as their search of the week.
    assert jobs.next_search_at(ann) is None


def test_off_before_the_job_starts(app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    _pool()
    _intends(ann)
    search = jobs.start_search(ann)
    ann.intention_matching_enabled = False
    _db.session.commit()
    assert jobs.run_search(search.id) == "failed"
    assert search.error == matching.OFF and model.calls == []


# ── A change while a job runs ───────────────────────────────────────────

STEPS = ["introduction_counterparts", "introduction_sweep",
         "introduction_texts", "introduction_choice"]


def _in_settings(app, user, values):  # noqa: F811
    assert _client(app, user).put(ME, json=values).status_code == 200


def _behind_it(app, user, values):  # noqa: F811
    """The same change without anything that ends the job for it."""
    names = {"intention_matching": "intention_matching_enabled"}
    user_id = user.id
    with app.app_context():
        User.query.filter_by(id=user_id).update(
            {names.get(k, k): v for k, v in values.items()})
        _db.session.commit()


def _ended(run):
    """Whether the job stopped itself, or found itself ended."""
    try:
        return run() == "failed"
    except jobs.Gone:
        return True


CHANGES = [({"default_ai_usage": "none"}, jobs.AI_OFF),
           ({"intention_matching": False}, matching.OFF),
           ({"preferred_model": "gpt-6.3-astra"}, jobs.PROVIDER_CHANGED)]


@pytest.mark.parametrize("readable", [True, False])
@pytest.mark.parametrize("change", [_in_settings, _behind_it])
@pytest.mark.parametrize("values, sentence", CHANGES)
@pytest.mark.parametrize("step", STEPS)
def test_a_search_ends_with_the_request_that_is_out(
        app, model, queued, export, monkeypatch, step,  # noqa: F811
        values, sentence, change, readable):
    """AI usage None, the switch off, or another provider, during any
    request of a search: no request follows, not a second try, not
    another group and not the next step; and nothing is stored."""
    monkeypatch.setattr(jobs.pipeline, "SWEEP_GROUP", 2)
    monkeypatch.setattr(jobs.pipeline, "WRITE_GROUP", 2)
    monkeypatch.setattr(jobs.pipeline, "SWEEP_POOL", 1)
    ann = _ann(app)
    _pool(6)
    _intends(ann)
    search_id = jobs.start_search(ann).id
    model.before[step] = lambda: (model.before.clear(),
                                  change(app, ann, values))
    if not readable:
        model.answers[step] = "no JSON"
    assert _ended(lambda: jobs.run_search(search_id))
    assert [c["name"] for c in model.calls].count(step) == 1
    assert model.calls[-1]["name"] == step
    _db.session.expire_all()
    search = IntroductionSearch.query.one()
    assert (search.state, search.error) == ("failed", sentence)
    assert Introduction.query.count() == 0
    # What was asked before is on the account; the week is not used up.
    assert APICostLog.query.count() == len(model.calls)
    assert jobs.next_search_at(ann) is None


def test_ai_usage_none_while_the_posts_are_looked_up(
        app, model, queued, export, monkeypatch):  # noqa: F811
    """After the last request, before the result is stored."""
    from backend.utils import public_people
    ann = _ann(app)
    _pool()
    _intends(ann)
    search = jobs.start_search(ann)
    held = public_people.posts_held

    def slow(ids):
        if model.named("introduction_choice"):
            _behind_it(app, ann, {"default_ai_usage": "none"})
        return held(ids)
    monkeypatch.setattr(public_people, "posts_held", slow)
    assert jobs.run_search(search.id) == "failed"
    assert search.error == jobs.AI_OFF and Introduction.query.count() == 0


def test_another_model_of_the_same_provider_does_not_end_it(
        app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    _pool()
    _intends(ann)
    search = jobs.start_search(ann)
    model.before["introduction_sweep"] = lambda: (
        model.before.clear(),
        _in_settings(app, ann, {"preferred_model": "claude-sonnet-5.5"}))
    assert jobs.run_search(search.id) == "done"


@pytest.mark.parametrize("readable", [True, False])
@pytest.mark.parametrize("change", [_in_settings, _behind_it])
@pytest.mark.parametrize("values, sentence", CHANGES)
def test_the_first_message_ends_too(
        app, model, queued, export, values, sentence,  # noqa: F811
        change, readable):
    """Except with the switch off: what they began they can finish."""
    ann = _ann(app)
    row = _found(app, ann, model, queued)[0]
    _client(app, ann).patch(f"{API}/{row.id}", json={"state": "written"})
    row = jobs.start_message(ann, row.id)
    model.calls.clear()
    model.before["introduction_message"] = lambda: (
        model.before.clear(), change(app, ann, values))
    model.answers["introduction_message"] = [
        None if readable else "{}", None]
    run = row.message_started_at.isoformat()
    if "intention_matching" in values:
        assert jobs.run_message(row.id, run) == "done"
        assert row.message_state == "ready"
        return
    assert _ended(lambda: jobs.run_message(row.id, run))
    _db.session.expire_all()
    assert len(model.calls) == 1
    assert (row.message_state, row.message_error, row.message) == (
        "failed", sentence, None)


# ── What is shown ───────────────────────────────────────────────────────

def test_off_only_introductions_somebody_acted_on_are_shown(
        app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    fresh, written, begun = _found(app, ann, model, queued)
    client = _client(app, ann)
    client.patch(f"{API}/{written.id}", json={"state": "written"})
    client.put(f"{API}/{begun.id}/message",
               json={"message": "Dear you", "for_them": ""})
    _set(app, ann, False)
    assert [x["id"] for x in _state(app, ann)["introductions"]] == [
        written.id, begun.id]
    # What they began can be finished, a drafted message included.
    assert _client(app, ann).post(
        f"{API}/{begun.id}/message/draft").status_code == 202
    # Kept, not deleted: on again, it is there again.
    _set(app, ann, True)
    assert len(_state(app, ann)["introductions"]) == 3


def _account_of(app, person, how, **kw):  # noqa: F811
    """A Loore account of *person*'s, known to be theirs by *how*."""
    fields = {"last_seen_at": datetime.utcnow(), **kw}
    if how == "x":
        fields["twitter_id"] = person.account_id
    elif how == "handle":
        fields["prefilled_handle"] = "@" + person.handle.upper()
    user = _ann(app, f"them_{how}", **{"listed": False, **fields})
    if how == "bookmarks":
        _db.session.add(ExternalAccount(
            user_id=user.id, provider="twitter",
            external_user_id=person.account_id, handle=person.handle))
        _db.session.commit()
    return user


@pytest.mark.parametrize("how", ["x", "handle", "bookmarks"])
@pytest.mark.parametrize("takes_part", [True, False])
def test_who_is_on_loore_is_not_compared_by_their_posts(
        app, model, queued, export, how, takes_part):  # noqa: F811
    """Only by what they publish there, and only if they take part."""
    ann = _ann(app)
    person = _pool()[2]
    them = _account_of(app, person, how, listed=True,
                       intention_matching_enabled=takes_part)
    assert person.id not in {p.id for p in jobs.archive_for(ann)}
    assert jobs.people_count(ann) == (0, 4)
    _publish(them, "Heat a cold hall")
    assert jobs.people_count(ann) == (int(takes_part), 4)
    assert [p["intentions"] for p in jobs.people_for(ann)
            if "user_id" in p] == [["Heat a cold hall"]] * takes_part


def test_an_account_nobody_ever_used_hides_nobody(app):  # noqa: F811
    ann = _ann(app)
    person = _pool()[0]
    _account_of(app, person, "handle", last_seen_at=None,
                accepted_terms_at=None, created_at=datetime(2026, 12, 1))
    assert jobs.archive_for(ann).count() == 5


@pytest.mark.parametrize("change", [
    {"intention_matching_enabled": False}, {"default_ai_usage": "none"},
    {"public_sharing_enabled": False}, {"approved": False},
    {"deleted_at": datetime(2026, 12, 1)}, {"plan": "test"}, "unlisted",
    "node", "taken back", "deleted", "ai usage"])
def test_who_is_compared(app, change):  # noqa: F811
    """Somebody who takes part and published one, both at this moment."""
    ann, ben = _ann(app), _ann(app, "ben")
    share = _publish(ben, "Heat a cold hall")
    node = _db.session.get(Node, share.public_node_id)
    assert [(u.username, [p.text for p in pieces])
            for u, pieces in matching.others(ann)] == [
        ("ben", ["Heat a cold hall"])]
    assert matching.others(ben) == []
    if change == "unlisted":
        app.config["INTRODUCTIONS_USER_IDS"] = {ann.id}
    elif change == "node":
        node.privacy_level = "private"
    elif change == "taken back":
        share.status = "revoked"
    elif change == "deleted":
        node.deleted_at = datetime.utcnow()
    elif change == "ai usage":
        node.ai_usage = "none"
    else:
        for key, value in change.items():
            setattr(ben, key, value)
    _db.session.commit()
    assert matching.others(ann) == [] and matching.others_count(ann) == 0


def test_sharing_off_for_the_server(app):  # noqa: F811
    ann, ben = _ann(app), _ann(app, "ben")
    _publish(ben, "Heat a cold hall"), _publish(ann, "Open the garden")
    app.config["SHARE_V1"] = False
    assert matching.own(ann) == [] and matching.others(ann) == []
    assert matching.others_count(ann) == 0


def test_somebody_of_the_archive_who_came_to_loore(
        app, model, queued, export):  # noqa: F811
    """An untouched introduction with them is gone: they are not somebody
    who is not on Loore now."""
    ann = _ann(app)
    first, second, third = _found(app, ann, model, queued)
    _client(app, ann).patch(f"{API}/{second.id}", json={"state": "written"})
    ids = [first.public_person_id, second.public_person_id]
    for n, how in zip(ids, ("x", "handle")):
        _account_of(app, _db.session.get(PublicPerson, n), how)
    # The one ann wrote to stays: what they began they can finish.
    state = _state(app, ann)
    assert [x["id"] for x in state["introductions"]] == [
        second.id, third.id]
    assert state["search"]["found"] == 2
    assert _client(app, ann).get(f"{API}/{first.id}").status_code == 404


@pytest.mark.parametrize("step", ["introduction_sweep", "introduction_choice"])
def test_who_stops_taking_part_during_the_search_is_not_in_its_result(
        app, model, queued, export, step):  # noqa: F811
    """Nobody takes their place, and the number is of those who can be
    shown. After the first step nothing of theirs is sent any more."""
    ann = _ann(app)
    _intends(ann)
    them = [_ann(app, name) for name in ("ben", "cleo", "dora")]
    for user in them:
        _publish(user, f"Heat the hall of {user.username}")
    search = jobs.start_search(ann)
    assert search.people_total == 3

    def off():
        model.before.clear()
        _behind_it(app, them[0], {"intention_matching": False})
        _behind_it(app, them[1], {"default_ai_usage": "none"})
    model.before[step] = off
    assert jobs.run_search(search.id) == "done"
    assert [r.other_user_id for r in Introduction.query] == [them[2].id]
    state = _state(app, ann)
    assert len(state["introductions"]) == state["search"]["found"] == 1
    if step == "introduction_sweep":
        for call in model.calls[2:]:
            assert "hall of ben" not in call["text"], call["name"]
            assert "hall of cleo" not in call["text"], call["name"]


@pytest.mark.parametrize("step", ["introduction_sweep", "introduction_choice"])
def test_an_own_intention_changed_during_the_search_ends_it(
        app, model, queued, export, step):  # noqa: F811
    """Whatever it finds is written with the earlier words in mind. It
    does not count as the search of the week."""
    ann, ben = _ann(app), _ann(app, "ben")
    pieces = _intends(ann)
    _publish(ben, "Heat the hall of ben")

    def change():
        model.before.clear()
        _db.session.get(Node, pieces[0].public_node_id).set_content("Else")
        _db.session.commit()
    model.before[step] = change
    search = jobs.start_search(ann)
    assert jobs.run_search(search.id) == "failed"
    assert Introduction.query.count() == 0
    if step == "introduction_sweep":
        assert model.named("introduction_texts") == []
    state = _state(app, ann)
    assert "You changed or took back" in state["search"]["error"]
    assert state["can_search"] is True


def test_the_last_search_while_the_switch_is_off(
        app, model, queued, export):  # noqa: F811
    """Its untouched introductions are hidden, and the page does not say
    that nobody was found."""
    ann = _ann(app)
    first = _found(app, ann, model, queued)[0]
    _set(app, ann, False)
    state = _state(app, ann)
    assert state["search"] is None and state["introductions"] == []
    _set(app, ann, True)
    assert _state(app, ann)["search"]["found"] == 3
    _client(app, ann).patch(f"{API}/{first.id}", json={"state": "written"})
    _set(app, ann, False)
    assert _state(app, ann)["search"]["found"] == 1
