"""Taking part ("Look for people whose intentions meet mine",
utils/intention_matching.py): the switch, what stops while it is off, and
who is then not shown to others.

The real app and the stand-in model of test_introductions. The people are
made up.
"""
from datetime import datetime

import pytest

from backend.models import (
    ExternalAccount, Introduction, IntroductionSearch, PublicPerson, User,
)
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _ann, _client, _db, _found, _lines, _pool, _write_profile, app,
    export, model, queued, real_app,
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

def test_off_no_line_is_written_and_no_search_starts(
        app, model, queued):  # noqa: F811
    ann = _ann(app, intention_matching_enabled=False)
    _write_profile(ann)
    _pool()
    _lines(ann)
    for path in ("lines/draft", "search"):
        answer = _client(app, ann).post(f"{API}/{path}")
        assert answer.status_code == 409, path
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
    _lines(ann)
    search = jobs.start_search(ann)
    model.before["introduction_texts"] = lambda: (
        model.before.clear(), _set(app, ann, False))
    with pytest.raises(jobs.Gone):
        jobs.run_search(search.id)
    _db.session.expire_all()
    search = IntroductionSearch.query.one()
    assert (search.state, search.error) == ("failed", matching.OFF)
    assert search.lines is None and Introduction.query.count() == 0
    # It does not count as their search of the week.
    assert jobs.next_search_at(ann) is None


def test_off_before_the_job_starts(app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    _write_profile(ann)
    _pool()
    row = jobs.start_lines(ann)
    ann.intention_matching_enabled = False
    _db.session.commit()
    assert jobs.run_lines(row.id, row.started_at.isoformat()) == "failed"
    assert row.error == matching.OFF and model.calls == []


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
    user = _ann(app, f"them_{how}", listed=False, **fields)
    if how == "bookmarks":
        _db.session.add(ExternalAccount(
            user_id=user.id, provider="twitter",
            external_user_id=person.account_id, handle=person.handle))
        _db.session.commit()
    return user


@pytest.mark.parametrize("how", ["x", "handle", "bookmarks"])
def test_somebody_who_does_not_take_part_is_not_shown_to_others(
        app, model, queued, export, how):  # noqa: F811
    ann = _ann(app)
    people = _pool()
    person = people[2]
    them = _account_of(app, person, how, intention_matching_enabled=False)
    assert person.id not in {p.id for p in jobs.people_for(ann)}
    assert jobs.people_for(ann).count() == 4
    them.intention_matching_enabled = True
    _db.session.commit()
    assert jobs.people_for(ann).count() == 5
    them.default_ai_usage = "none"
    _db.session.commit()
    assert jobs.people_for(ann).count() == 4


def test_an_account_nobody_ever_used_hides_nobody(app):  # noqa: F811
    ann = _ann(app)
    person = _pool()[0]
    _account_of(app, person, "handle", last_seen_at=None,
                intention_matching_enabled=False,
                created_at=datetime(2026, 12, 1))
    assert jobs.people_for(ann).count() == 5


def test_others_no_longer_see_an_untouched_introduction_with_them(
        app, model, queued, export):  # noqa: F811
    ann = _ann(app)
    first, second, third = _found(app, ann, model, queued)
    _client(app, ann).patch(f"{API}/{second.id}", json={"state": "written"})
    ids = [first.public_person_id, second.public_person_id]
    for n, how in zip(ids, ("x", "handle")):
        _account_of(app, _db.session.get(PublicPerson, n), how,
                    intention_matching_enabled=False)
    # The one ann wrote to stays: what they began they can finish.
    assert [x["id"] for x in _state(app, ann)["introductions"]] == [
        second.id, third.id]
