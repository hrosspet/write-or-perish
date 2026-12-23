"""One request at a time (utils/introduction_requests.give_next): a person
who has a request to answer gets the next one afterwards, and only then its
two weeks begin. The people of test_introduction_requests, and two more who
want to meet Daniel."""
from datetime import timedelta

import pytest

from backend.models import Introduction, UserNotification
from backend.tests.test_introduction_requests import two  # noqa: F401
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _ann, _client, _db, _publish, app, model, queued, real_app,
)
from backend.utils import intention_matching as matching
from backend.utils import introduction_jobs as jobs
from backend.utils import introduction_requests as requests


class Asker:
    """Somebody else who was shown Daniel."""

    def __init__(self, two, name):  # noqa: F811
        self.app, self.user = two.app, _ann(two.app, name)
        self.share = _publish(self.user, f"{name} closes the shop for a week")
        piece, = matching.own(self.user)
        content = two.row.get_json("content")
        self.row = Introduction(
            user_id=self.user.id, other_user_id=two.daniel.id,
            search_id=two.row.search_id, own_share_id=self.share.id,
            other_share_id=two.hut.id, state="new")
        self.row.set_json("content", {**content, "rests_on": {
            "own": [[self.share.id, piece.digest]],
            "other": content["rests_on"]["other"]}})
        _db.session.add(self.row)
        _db.session.commit()
        self.url = f"{API}/{self.row.id}"
        res = _client(self.app, self.user).put(f"{API}/card", json={
            "name": name.title(), "about": "",
            "contact": f"{name}@shop.example"})
        assert res.status_code == 200, res.get_json()

    def call(self, method, path="", status=200):
        res = _client(self.app, self.user).open(self.url + path, method=method)
        assert res.status_code == status, res.get_json()
        return res.get_json()

    def reads(self):
        shown = {i["id"]: i for i in _client(self.app, self.user).get(
            API).get_json()["introductions"]}
        return shown[self.row.id]


@pytest.fixture
def vera(two):  # noqa: F811
    return Asker(two, "vera")


@pytest.fixture
def otto(two):  # noqa: F811
    return Asker(two, "otto")


def _with_daniel(two):  # noqa: F811
    """The people whose request Daniel can read on his page. He is told of
    no more than one."""
    page = two.page("daniel")["requests"]
    assert len([n for n in two.notices("daniel")
                if n["type"] == requests.REQUEST]) <= 1
    return [r["person"]["username"] for r in page]


def _days(row, days):
    for key in ("asked_at", "reached_at"):
        if getattr(row, key) is not None:
            setattr(row, key, getattr(row, key) - timedelta(days=days))
    _db.session.commit()


def test_the_second_waits_until_the_first_is_answered(two, vera):  # noqa: F811
    two.card("daniel", contact="daniel@hut.example")
    two.ask()
    vera.call("POST", "/ask")
    assert _with_daniel(two) == ["ines"]
    # Daniel's page of it doesn't exist yet, and neither does an answer.
    client = _client(two.app, two.daniel)
    assert client.get(vera.url).status_code == 404
    assert client.post(f"{vera.url}/answer",
                       json={"kind": "yes"}).status_code == 404
    assert "vera" not in "".join(jobs.iter_export_part(two.daniel))
    two.call("daniel", "POST", "/answer", kind="no")
    assert _with_daniel(two) == ["vera"]
    row = _db.session.get(Introduction, vera.row.id)
    assert row.reached_at > row.asked_at


def test_whoever_waits_reads_the_same_as_whoever_does_not(two, vera):  # noqa: F811,E501
    first = two.ask()
    second = vera.call("POST", "/ask")
    assert set(first["asked"]) == set(second["asked"]) == {
        "at", "contact", "ended_by_you"}
    assert first["state"] == second["state"] == "asked"
    assert first["taken_back"] is second["taken_back"] is False


def test_the_time_begins_when_it_reaches_him(two, vera):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    _days(vera.row, 20)
    # Twenty days of waiting are none of the two weeks.
    assert vera.reads()["state"] == "asked"
    two.call("daniel", "POST", "/answer", kind="no")
    assert _with_daniel(two) == ["vera"]
    _days(vera.row, 13)
    assert _with_daniel(two) == ["vera"]
    _days(vera.row, 1)
    assert _with_daniel(two) == []
    assert vera.reads()["state"] == "over"


def test_he_never_comes_back_and_nobody_waits_for_ever(two, vera, otto):  # noqa: F811,E501
    two.ask()
    vera.call("POST", "/ask")
    otto.call("POST", "/ask")
    # Ines's time was over sixteen days ago, Vera's two days ago; Otto's
    # runs since then.
    _days(two.row, 30)
    _days(vera.row, 29)
    _days(otto.row, 28)
    assert otto.reads()["state"] == "asked"
    assert vera.reads()["state"] == "over"
    row = _db.session.get(Introduction, otto.row.id)
    assert (requests.until(row) - requests._now()).days == 11
    # It is there when he does come.
    assert _with_daniel(two) == ["otto"]


def test_taken_back_the_next_one_moves_up(two, vera, otto):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    otto.call("POST", "/ask")
    vera.call("DELETE", "/ask")
    assert _with_daniel(two) == ["ines"]
    two.call("ines", "DELETE", "/ask")
    assert _with_daniel(two) == ["otto"]
    # Asked again, both are behind the one that is with him now, and the
    # one who asked first is the first of them.
    vera.call("POST", "/ask")
    two.call("ines", "POST", "/ask")
    assert _with_daniel(two) == ["otto"]
    otto.call("DELETE", "/ask")
    assert _with_daniel(two) == ["ines"]


def test_one_that_can_not_be_read_any_more_holds_nobody_up(two, vera):  # noqa: F811,E501
    two.ask()
    vera.call("POST", "/ask")
    two.says("cafe", "Something else")
    assert _with_daniel(two) == ["vera"]


def test_not_for_me_moves_the_next_one_up(two, vera):  # noqa: F811
    """Daniel's own introduction to Ines: his "Not for me" is his answer.
    He undoes it while Vera's request is with him: Ines's waits."""
    own = two.shown_to_daniel()
    two.ask()
    vera.call("POST", "/ask")
    client = _client(two.app, two.daniel)
    for state, there in (("set_aside", ["vera"]), ("new", ["vera"])):
        res = client.patch(f"{API}/{own.id}", json={"state": state})
        assert res.status_code == 200, res.get_json()
        assert _with_daniel(two) == there
    vera.call("DELETE", "/ask")
    assert _with_daniel(two) == ["ines"]


def test_he_wants_to_meet_the_one_who_waits(two, vera):  # noqa: F811
    """Daniel's own search found Ines, whose request waits behind Vera's.
    His page shows her, and "Introduce us" brings hers to him."""
    own = two.shown_to_daniel()
    vera.call("POST", "/ask")
    two.ask()
    page = two.page("daniel")
    assert [i["id"] for i in page["introductions"]] == [own.id]
    two.card("daniel", contact="daniel@hut.example")
    res = _client(two.app, two.daniel).post(f"{API}/{own.id}/ask")
    assert res.status_code == 409
    assert res.get_json()["error"] == requests.ASKED_YOU
    assert sorted(r["person"]["username"] for r in two.page(
        "daniel")["requests"]) == ["ines", "vera"]


def test_his_account_goes_and_the_one_who_waits_is_told_in_time(two, vera):  # noqa: F811,E501
    two.ask()
    vera.call("POST", "/ask")
    requests.forget_account(two.daniel.id)
    _db.session.commit()
    assert vera.reads()["state"] == "asked"
    _days(_db.session.get(Introduction, vera.row.id), 14)
    assert vera.reads()["state"] == "over"
    assert UserNotification.query.filter_by(
        user_id=two.daniel.id).count() == 0
