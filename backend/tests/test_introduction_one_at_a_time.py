"""One request at a time (utils/introduction_requests._hand_over): a person
who has a request to answer gets the next one afterwards, and only then its
two weeks begin. The people of test_introduction_requests, and two more who
want to meet Daniel."""
from datetime import timedelta

import pytest

from backend.models import CircleMute, Introduction, UserNotification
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
    requests.move_on()
    page = two.page("daniel")["requests"]
    assert len([n for n in two.notices("daniel")
                if n["type"] == requests.REQUEST]) <= 1
    return [r["person"]["username"] for r in page]


def _days(row, days):
    """Everything of this request happened *days* earlier."""
    for key in ("asked_at", "reached_at", "answered_at", "state_at"):
        if getattr(row, key) is not None:
            setattr(row, key, getattr(row, key) - timedelta(days=days))
    _db.session.commit()


def _pass(days):
    """*days* go by."""
    for row in Introduction.query.all():
        _days(row, days)


def _left(asker):
    """How long Daniel still has for this person's request."""
    row = _db.session.get(Introduction, asker.row.id)
    return requests.until(row) - requests._now()


def _own(two, own, method, path="", **body):  # noqa: F811
    """Daniel does something with an introduction of his own."""
    res = _client(two.app, two.daniel).open(
        f"{API}/{own.id}{path}", method=method, json=body)
    assert res.status_code == 200, res.get_json()
    return res.get_json()


def _hides(one, other):
    _db.session.add(CircleMute(user_id=one.id, muted_user_id=other.id))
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
    requests.move_on()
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


# ── He was silent once, long ago ────────────────────────────────────────

def _silent_once(two, vera, days=45):  # noqa: F811
    """Vera's request ran out without a word from Daniel, a month before
    the others ask."""
    vera.call("POST", "/ask")
    assert _with_daniel(two) == ["vera"]
    _pass(days)
    assert _with_daniel(two) == [] and vera.reads()["state"] == "over"


@pytest.mark.parametrize("waited", [3, 13])
@pytest.mark.parametrize("how", ["no", "taken back", "not for me"])
def test_after_an_old_silence_the_next_one_has_two_weeks(
        two, vera, otto, how, waited):  # noqa: F811
    own = two.shown_to_daniel()
    _silent_once(two, vera)
    two.ask()
    otto.call("POST", "/ask")
    _pass(waited)
    assert _with_daniel(two) == ["ines"]
    if how == "no":
        two.call("daniel", "POST", "/answer", kind="no")
    elif how == "taken back":
        two.call("ines", "DELETE", "/ask")
    else:
        _own(two, own, "PATCH", state="set_aside")
    assert _with_daniel(two) == ["otto"]
    assert _left(otto) > timedelta(days=13, hours=23)


def test_after_an_old_silence_all_three_in_the_line_have_their_time(
        two, vera, otto):  # noqa: F811
    eva = Asker(two, "eva")
    _silent_once(two, vera)
    two.ask()
    otto.call("POST", "/ask")
    eva.call("POST", "/ask")
    _pass(10)
    two.call("daniel", "POST", "/answer", kind="no")
    _pass(6)
    assert _with_daniel(two) == ["otto"]
    assert _client(two.app, two.daniel).post(
        f"{otto.url}/answer", json={"kind": "no"}).status_code == 200
    assert _with_daniel(two) == ["eva"]
    assert _left(eva) > timedelta(days=13, hours=23)


def test_after_an_old_silence_the_one_before_is_deleted(two, vera, otto):  # noqa: F811,E501
    """Ines's account goes while her request is with him. Nothing says on
    which day that was: Otto's time begins now."""
    _silent_once(two, vera)
    two.ask()
    otto.call("POST", "/ask")
    _pass(10)
    _db.session.delete(two.row)
    _db.session.commit()
    assert _with_daniel(two) == ["otto"]
    assert _left(otto) > timedelta(days=13, hours=23)


def test_nobody_looked_when_the_one_before_was_taken_back(two, vera, otto):  # noqa: F811,E501
    """Ines empties her contact, which takes her request back without a
    word to Daniel's account. The job doesn't run for three days: Otto's
    time has run since that day, not since Vera's was over."""
    _silent_once(two, vera)
    two.ask()
    otto.call("POST", "/ask")
    _pass(10)
    two.card("ines", contact="")
    _pass(3)
    requests.move_on()
    assert otto.reads()["state"] == "asked"
    assert timedelta(days=10, hours=23) < _left(otto) < timedelta(days=11)


# ── He, or Introductions, is off for a while ────────────────────────────

def _switch(two, what, on):  # noqa: F811
    if what == "switch":
        two.daniel.intention_matching_enabled = on
    elif what == "ai":
        two.daniel.default_ai_usage = "chat" if on else "none"
    elif what == "public pages":
        two.daniel.public_sharing_enabled = on
    else:
        two.app.config["INTRODUCTIONS_V1"] = on
    _db.session.commit()


def _reached():
    """How many of the requests have had their turn."""
    return Introduction.query.filter(
        Introduction.reached_at.isnot(None)).count()


@pytest.mark.parametrize("what", ["switch", "ai", "public pages", "feature"])
def test_a_pause_does_not_use_up_the_line(two, vera, otto, what):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    otto.call("POST", "/ask")
    assert _with_daniel(two) == ["ines"]
    try:
        _switch(two, what, False)
        # He opens Home: Ines's request is still the one that is with him.
        requests.move_on()
        assert two.notices("daniel") == []
        assert _reached() == 1
        # And the line moves on in its two weeks, one at a time. (With the
        # feature off the job does nothing: it counts back afterwards.)
        _pass(15)
        requests.move_on()
        requests.move_on()
        assert two.notices("daniel") == []
        assert _reached() == (1 if what == "feature" else 2)
    finally:
        _switch(two, what, True)
    assert _with_daniel(two) == ["vera"]
    notice, = two.notices("daniel")
    assert notice["link"] == f"/introductions/{vera.row.id}"
    assert timedelta(days=12, hours=23) < _left(vera) < timedelta(days=13)


@pytest.mark.parametrize("what", ["switch", "ai"])
def test_somebody_asks_again_during_the_pause(two, vera, what):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    vera.call("DELETE", "/ask")
    _switch(two, what, False)
    assert vera.call("POST", "/ask")["state"] == "asked"
    assert _reached() == 1
    _switch(two, what, True)
    assert _with_daniel(two) == ["ines"]


def test_his_notice_comes_when_he_can_read_the_request(two, vera, otto):  # noqa: F811,E501
    """Vera isn't taking part on the day of her turn: Otto's is next. She
    is back before her two weeks are over."""
    two.ask()
    vera.call("POST", "/ask")
    otto.call("POST", "/ask")
    vera.user.intention_matching_enabled = False
    _db.session.commit()
    two.call("daniel", "POST", "/answer", kind="no")
    assert _with_daniel(two) == ["otto"]
    vera.user.intention_matching_enabled = True
    _db.session.commit()
    assert {n["link"] for n in two.notices("daniel")} == {
        f"/introductions/{a.row.id}" for a in (vera, otto)}


# ── One of the two hid the other ────────────────────────────────────────

@pytest.mark.parametrize("who", ["daniel", "ines"])
@pytest.mark.parametrize("when", ["before", "waits", "with him"])
def test_a_hidden_person_is_never_put_before_him(two, vera, otto, when, who):  # noqa: F811,E501
    """Ines reads what she would read if he said nothing, until the same
    day."""
    one, other = ((two.daniel, two.ines) if who == "daniel"
                  else (two.ines, two.daniel))
    if when == "before":
        _hides(one, other)
    elif when == "waits":
        vera.call("POST", "/ask")
    asked = two.ask()
    if when == "waits":
        _hides(one, other)
        assert _with_daniel(two) == ["vera"]
        _pass(5)
        assert _client(two.app, two.daniel).post(
            f"{vera.url}/answer", json={"kind": "no"}).status_code == 200
    elif when == "with him":
        assert _with_daniel(two) == ["ines"]
        _hides(one, other)
    assert _with_daniel(two) == [] and two.notices("daniel") == []
    two.call("daniel", "GET", status=404)
    assert two.call("daniel", "POST", "/answer", status=404, kind="yes")[
        "code"] == "gone"
    # Hers keeps nobody waiting.
    otto.call("POST", "/ask")
    assert _with_daniel(two) == ["otto"]

    def ines_reads():
        got = two.page("ines")["introductions"][0]
        return {**got, "asked": {**got["asked"], "at": None}}
    now = ines_reads()
    assert now == {**asked, "asked": {**asked["asked"], "at": None}}
    _pass(13)
    assert ines_reads() == now
    _pass(1)
    assert two.page("ines")["introductions"][0]["state"] == "over"


def test_he_asks_for_the_one_who_hid_him(two, vera):  # noqa: F811
    """Ines's request to him waits, and she hides him. His own
    introduction to her stays on his page, and "Introduce us" gets him no
    other answer than from anybody else."""
    own = two.shown_to_daniel()
    two.card("daniel", contact="daniel@hut.example")
    vera.call("POST", "/ask")
    two.ask()
    _hides(two.ines, two.daniel)
    for _ in range(2):
        assert [i["id"] for i in two.page("daniel")["introductions"]] == [
            own.id]
        # Then her turn has come.
        _client(two.app, two.daniel).post(f"{vera.url}/answer",
                                          json={"kind": "no"})
    assert _own(two, own, "POST", "/ask")["state"] == "asked"
    assert two.page("ines")["requests"] == []


# ── A page only reads; the job hands over ───────────────────────────────

def test_a_page_that_is_opened_moves_nothing(two, vera):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    _pass(15)
    for _ in range(2):
        assert two.page("daniel")["requests"] == []
        assert two.notices("daniel") == []
        assert vera.reads()["state"] == "asked"
    assert _reached() == 1
    assert requests.move_on() == 1
    assert _reached() == 2 and _with_daniel(two) == ["vera"]
    assert requests.move_on() == 0


def test_trouble_with_one_person_does_not_stop_the_job(  # noqa: F811
        two, vera, monkeypatch):
    """Two lines: behind Ines's request to Daniel, and one to somebody
    else that can't be read."""
    two.ask()
    vera.call("POST", "/ask")
    _pass(15)
    zoe = _ann(two.app, "zoe")
    row = Introduction(
        user_id=two.ines.id, other_user_id=zoe.id,
        search_id=two.row.search_id, own_share_id=two.cafe.id,
        other_share_id=two.hut.id, state="asked", asked_at=requests._now())
    _db.session.add(row)
    _db.session.commit()
    give, seen = requests.give_next, []

    def one(user_id):
        seen.append(user_id)
        if len(seen) == 1:
            raise RuntimeError("not this one")
        give(user_id)
    monkeypatch.setattr(requests, "give_next", one)
    assert requests.move_on() == 2
    assert seen == sorted([two.daniel.id, zoe.id])
    monkeypatch.undo()
    assert requests.move_on() >= 1
