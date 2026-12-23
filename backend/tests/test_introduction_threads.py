"""Two people who both said yes meet in a thread of their own when both
have Circles (utils/introduction_requests, utils/thread_of_two): what they
are asked for, what the thread starts with, and what happens when one of
them leaves, changes something or deletes the account.

The people and the stand-in model of test_introduction_requests.
"""
import json
from datetime import datetime

import pytest

from backend.models import (
    CircleMute, Introduction, Node, NodeReader, ThreadOfTwo, User,
    UserNotification,
)
from backend.tests.test_introduction_requests import (  # noqa: F401
    CAFE, two,
)
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _ann, _client, _db, app, model, queued, real_app,
)
from backend.utils import intention_matching as matching
from backend.utils import introduction_jobs as jobs
from backend.utils import introduction_requests as requests


@pytest.fixture
def pair(app, two):  # noqa: F811
    app.config.update(CIRCLES_V1=True, CIRCLES_USER_IDS=set())
    yield two
    app.config.update(CIRCLES_V1=False)


def _met(pair):
    pair.call("ines", "POST", "/ask")
    return pair.call("daniel", "POST", "/answer", kind="yes")["theirs"]


def _entry(pair, who, node_id):
    return _client(pair.app, getattr(pair, who)).get(f"/api/nodes/{node_id}")


def _leave(pair, who, node_id):
    res = _client(pair.app, getattr(pair, who)).post(
        "/api/circles/leave", json={"entry_id": node_id})
    assert res.status_code == 200, res.get_json()


# ── What is asked for, and what a yes gives ─────────────────────────────

def test_nobody_is_asked_for_a_contact(pair):
    page = pair.page("ines")
    assert page["introductions"][0]["in_thread"] is True
    assert page["card"]["contact_used"] is False
    asked = pair.call("ines", "POST", "/ask")
    assert (asked["state"], asked["asked"]["contact"]) == ("asked", "")
    theirs = pair.call("daniel", "GET")["theirs"]
    assert theirs["in_thread"] is True and theirs["thread"] is None
    # Nothing is open before his yes.
    assert ThreadOfTwo.query.count() == 0


def test_a_yes_opens_a_thread_for_the_two(pair):
    pair.card("daniel", name="Daniel", contact="daniel@hut.example")
    pair.card("ines", name="Ines", contact="ines@cafe.example")
    met = _met(pair)
    node_id = met["thread"]["id"]
    assert met["state"] == "met" and node_id
    yours = pair.page("ines")["introductions"][0]
    assert yours["thread"] == {"id": node_id}
    # What each saved on the card earlier goes to nobody.
    everything = json.dumps([pair.page("ines")["introductions"],
                             pair.page("daniel")["requests"]])
    assert "example" not in everything
    row = _db.session.get(Introduction, pair.row.id)
    assert row.contact is None and row.other_contact is None

    text = _entry(pair, "ines", node_id).get_json()["content"]
    assert text == _entry(pair, "daniel", node_id).get_json()["content"]
    hers, his = text.split("## What @daniel read")
    assert "## What @ines read" in hers
    # Word for word what each of them read, with the other's name in it.
    for part, side, name in ((hers, yours, "Daniel"), (his, met, "Ines")):
        for key in ("title", "why", "together", "you_get", "they_get",
                    "weak"):
            assert side[key] in part, key
        assert f"What {name} would have: " in part
    assert "example" not in text
    pair.other = _ann(pair.app, "eva")
    assert _entry(pair, "other", node_id).status_code == 404


def test_the_notice_leads_to_the_thread(pair):
    pair.card("daniel", name="Daniel")
    node_id = _met(pair)["thread"]["id"]
    notice, = pair.notices("ines")
    assert (notice["title"], notice["link"]) == (
        "Daniel said yes", f"/node/{node_id}")
    # Not "only the two of you": the operator could decrypt it.
    assert "No other user can read it" in notice["body"]
    # Nothing about it is stored in plain text.
    stored = UserNotification.query.filter_by(user_id=pair.ines.id).one()
    assert stored.body is None and "Daniel" not in stored.title


def test_yes_twice_is_one_thread(pair):
    first = _met(pair)
    again = pair.call("daniel", "POST", "/answer", kind="yes")["theirs"]
    assert again["thread"] == first["thread"]
    assert ThreadOfTwo.query.count() == 1
    assert UserNotification.query.filter_by(user_id=pair.ines.id).count() == 1


def test_a_no_opens_nothing(pair):
    pair.call("ines", "POST", "/ask")
    pair.call("daniel", "POST", "/answer", kind="no")
    assert ThreadOfTwo.query.count() == 0
    # And becomes a yes while there is time.
    assert pair.call("daniel", "POST", "/answer", kind="yes")["theirs"][
        "thread"]["id"]


def test_both_press_introduce_us(pair):
    """Ines is first. Daniel's own introduction reads differently from the
    text of her request, so his press is no yes to it: he reads it, and
    says yes there."""
    back = pair.shown_to_daniel()
    pair.call("ines", "POST", "/ask")
    client = _client(pair.app, pair.daniel)
    res = client.post(f"{API}/{back.id}/ask")
    assert (res.status_code, res.get_json()["code"]) == (409, "asked_you")
    assert pair.call("daniel", "POST", "/answer", kind="yes")["theirs"][
        "thread"]["id"]
    assert client.post(f"{API}/{back.id}/ask").get_json()[
        "code"] == "answered"
    assert ThreadOfTwo.query.count() == 1


# ── With and without Circles ────────────────────────────────────────────

def test_who_met_by_contact_keeps_what_they_have(two):  # noqa: F811
    two.ask()
    two.card("daniel", contact="@daniel_hut on X")
    two.call("daniel", "POST", "/answer", kind="yes")
    two.app.config["CIRCLES_V1"] = True
    try:
        yours = two.page("ines")["introductions"][0]
        assert (yours["contact"], yours["thread"]) == (
            "@daniel_hut on X", None)
        theirs = two.page("daniel")["requests"][0]
        assert (theirs["contact"], theirs["thread"]) == (
            "ines@cafe.example", None)
        notice, = two.notices("ines")
        assert notice["link"] == f"/introductions/{two.row.id}"
    finally:
        two.app.config["CIRCLES_V1"] = False


def test_asked_before_circles_and_answered_with_it(two):  # noqa: F811
    """A thread, and her contact, which she gave for a yes, stays hers."""
    two.ask()
    two.app.config["CIRCLES_V1"] = True
    try:
        met = two.call("daniel", "POST", "/answer", kind="yes")["theirs"]
        assert met["thread"]["id"] and met["contact"] is None
        assert "cafe.example" not in json.dumps(two.page("daniel"))
    finally:
        two.app.config["CIRCLES_V1"] = False


def test_circles_switched_off_before_the_yes(pair):
    """The yes is refused in words, nothing is saved, and it works again
    with the switch."""
    pair.call("ines", "POST", "/ask")
    pair.app.config["CIRCLES_V1"] = False
    pair.card("daniel", contact="@daniel_hut on X")
    refused = pair.call("daniel", "POST", "/answer", status=409, kind="yes")
    assert refused["code"] == "no_thread"
    assert "isn't saved" in refused["error"]
    assert pair.page("daniel")["requests"][0]["state"] == "open"
    assert pair.page("ines")["introductions"][0]["state"] == "asked"
    pair.app.config["CIRCLES_V1"] = True
    assert pair.call("daniel", "POST", "/answer", kind="yes")["theirs"][
        "thread"]["id"]


def test_only_one_of_the_two_has_circles(two):  # noqa: F811
    two.app.config["CIRCLES_USER_IDS"] = {two.ines.id}
    try:
        page = two.page("ines")
        assert page["introductions"][0]["in_thread"] is False
        assert two.call("ines", "POST", "/ask", status=409)[
            "code"] == "contact_missing"
    finally:
        two.app.config["CIRCLES_USER_IDS"] = set()


def test_an_emptied_contact_takes_back_only_what_needs_it(pair):
    pair.card("ines", contact="ines@cafe.example")
    pair.call("ines", "POST", "/ask")
    pair.card("ines", contact="")
    assert pair.page("ines")["introductions"][0]["state"] == "asked"


# ── Afterwards ──────────────────────────────────────────────────────────

def test_one_leaves_and_then_the_other(pair):
    node_id = _met(pair)["thread"]["id"]
    _leave(pair, "daniel", node_id)
    # He has no way back to it; nothing tells her.
    assert pair.page("daniel")["requests"][0]["thread"] == {"id": None}
    assert pair.page("ines")["introductions"][0]["thread"] == {"id": node_id}
    assert [n["title"] for n in pair.notices("ines")] == ["daniel said yes"]
    _leave(pair, "ines", node_id)
    assert pair.page("ines")["introductions"][0]["thread"] == {"id": None}
    assert pair.notices("ines") == []
    assert _db.session.get(Node, node_id).deleted_at is not None
    # They have met: neither is shown the other again.
    assert matching.others(pair.ines) == matching.others(pair.daniel) == []


@pytest.mark.parametrize("left", [(), ("ines",), ("daniel",),
                                  ("daniel", "ines")])
def test_who_met_is_not_found_again_without_the_introduction(pair, left):
    """Ines deletes all her content: the introduction goes, the thread
    stays, or somebody has left it, or both have and the entry is purged.
    They have met all the same."""
    from backend.models import IntroductionSearch
    from backend.tasks.node_cleanup import _full_purge
    node_id = _met(pair)["thread"]["id"]
    for who in left:
        _leave(pair, who, node_id)
    requests.forget_account(pair.ines.id)
    assert Introduction.query.filter_by(user_id=pair.ines.id).count() == 0
    IntroductionSearch.query.delete()
    _db.session.commit()
    if len(left) == 2:
        _full_purge(_db.session.get(Node, node_id))
        _db.session.commit()
        assert _db.session.get(Node, node_id) is None
    assert matching.others(pair.ines) == matching.others(pair.daniel) == []
    assert matching.others_count(pair.ines) == 0
    # A deleted account leaves nothing of it.
    from backend.utils.thread_of_two import forget_person
    assert forget_person(pair.daniel.id) == 1
    _db.session.commit()
    assert ThreadOfTwo.query.count() == 0


@pytest.mark.parametrize("change", ["revoked", "none"])
def test_an_intention_taken_back_after_the_yes(pair, change):
    """Both have read the introduction: the thread stays."""
    node_id = _met(pair)["thread"]["id"]
    if change == "revoked":
        pair.cafe.status = "revoked"
    else:
        _db.session.get(Node, pair.cafe.public_node_id).ai_usage = "none"
    _db.session.commit()
    for who in ("ines", "daniel"):
        assert _entry(pair, who, node_id).status_code == 200
    assert pair.page("daniel")["requests"][0]["thread"] == {"id": node_id}


@pytest.mark.parametrize("change", ["revoked", "none", "words"])
def test_an_intention_taken_back_before_the_yes(pair, change):
    pair.call("ines", "POST", "/ask")
    if change == "revoked":
        pair.cafe.status = "revoked"
    elif change == "none":
        _db.session.get(Node, pair.cafe.public_node_id).ai_usage = "none"
    else:
        pair.says("cafe", CAFE + " Or not.")
    _db.session.commit()
    assert pair.call("daniel", "POST", "/answer", status=404,
                     kind="yes")["code"] == "gone"
    assert ThreadOfTwo.query.count() == 0


def test_a_deleted_account(pair):
    """Closed to the other from the day it asks; the introduction with
    it."""
    node_id = _met(pair)["thread"]["id"]
    _db.session.get(User, pair.ines.id).deleted_at = datetime.utcnow()
    _db.session.commit()
    assert _entry(pair, "daniel", node_id).status_code == 404
    assert pair.page("daniel")["requests"] == []


def test_somebody_who_hid_the_other_is_not_found(pair):
    from backend.models import IntroductionSearch
    Introduction.query.delete()
    IntroductionSearch.query.delete()
    _db.session.commit()
    assert [u.id for u, _ in matching.others(pair.ines)] == [pair.daniel.id]
    _db.session.add(CircleMute(user_id=pair.daniel.id,
                               muted_user_id=pair.ines.id))
    _db.session.commit()
    assert matching.others(pair.ines) == matching.others(pair.daniel) == []


def test_hidden_after_the_request_no_thread_opens(pair):
    pair.call("ines", "POST", "/ask")
    _db.session.add(CircleMute(user_id=pair.ines.id,
                               muted_user_id=pair.daniel.id))
    _db.session.commit()
    refused = pair.call("daniel", "POST", "/answer", status=404, kind="yes")
    # Which of the two it was is not said, nor that somebody hid anybody.
    assert refused["code"] == "gone" and "hid" not in refused["error"]
    assert pair.page("daniel")["requests"] == []
    assert ThreadOfTwo.query.count() == 0


@pytest.mark.parametrize("name, shown", [
    ("# Ines [x](y) *z*", r"\# Ines \[x\](y) \*z\*"),
    ("{quote:1} Ines", "(quote:1) Ines")])
def test_a_name_in_the_thread_is_only_a_name(pair, name, shown):
    pair.card("ines", name=name)
    node_id = _met(pair)["thread"]["id"]
    assert f"What {shown} would have: " in _entry(
        pair, "daniel", node_id).get_json()["content"]


def test_a_reply_in_the_download_says_with_whom(pair):
    node_id = _met(pair)["thread"]["id"]
    client = _client(pair.app, pair.daniel)
    res = client.post("/api/nodes/", json={
        "content": "Saturday the ninth?", "parent_id": node_id,
        "privacy_level": "circles", "ai_usage": "chat"})
    assert res.status_code == 201, res.get_json()
    text = client.get("/api/export/threads").get_data(as_text=True)
    reply = text[:text.index("Saturday the ninth?")].rsplit("##", 1)[1]
    assert "in a thread with @ines" in reply
    assert "loore-introductions" not in text


def test_the_download_names_the_thread(pair):
    node_id = _met(pair)["thread"]["id"]
    for who in (pair.ines, pair.daniel):
        text = "".join(jobs.iter_export_part(who))
        assert f"/node/{node_id}" in text
        assert "contact" not in text.lower()
    _leave(pair, "daniel", node_id)
    assert f"/node/{node_id}" not in "".join(
        requests.iter_export_part(pair.daniel))
    assert NodeReader.query.filter_by(node_id=node_id).count() == 1
