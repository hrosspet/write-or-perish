"""Home says in one line that somebody waits for an answer to an
introduction (introduction_requests.line_on_home), from the day the
request reaches the person until it is answered or over.

The people are those of test_introduction_requests, and those who wait
behind each other of test_introduction_one_at_a_time.
"""
from datetime import timedelta

import pytest

from backend.models import Introduction
from backend.tests.test_introduction_one_at_a_time import (  # noqa: F401
    Asker, _pass, vera,
)
from backend.tests.test_introduction_requests import two  # noqa: F401
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    API, _client, _db, app, model, queued, real_app,
)
from backend.utils import introduction_requests as requests


def _line(two, who="daniel", **headers):  # noqa: F811
    res = _client(two.app, getattr(two, who)).get(
        f"{API}/line-on-home", headers=headers)
    assert res.status_code == 200, res.get_json()
    return res.get_json()["line"]


def _read(two):  # noqa: F811
    for notice in two.notices("daniel"):
        res = _client(two.app, two.daniel).post(
            f"/api/updates/notifications/{notice['id']}/read")
        assert res.status_code == 200


def test_from_the_request_to_the_answer(two):  # noqa: F811
    assert _line(two) is None
    two.card("ines", name="Ines Maria")
    two.ask()
    # The notice is there and doesn't name her; neither does the line.
    line = _line(two)
    assert line == {
        "people": 1, "id": two.row.id, "name": None,
        "until": two.call("daniel", "GET")["theirs"]["asked"]["until"]}
    _read(two)
    assert _line(two) == {**line, "name": "Ines Maria"}
    assert _line(two) == {**line, "name": "Ines Maria"}   # until it's answered
    # She is not told more than before.
    assert _line(two, "ines") is None
    two.call("daniel", "POST", "/answer", kind="no")
    assert _line(two) is None


@pytest.mark.parametrize("ends", ["yes", "taken back", "over", "changed",
                                  "paused"])
def test_it_goes_with_the_request(two, ends):  # noqa: F811
    two.ask()
    two.card("daniel", contact="daniel@hut.example")
    assert _line(two)["people"] == 1
    if ends == "yes":
        two.call("daniel", "POST", "/answer", kind="yes")
    elif ends == "taken back":
        two.call("ines", "DELETE", "/ask")
    elif ends == "over":
        _pass(13)
        assert _line(two)["people"] == 1
        _pass(1)
    elif ends == "changed":
        two.says("cafe", "Something else")
    else:
        two.daniel.intention_matching_enabled = False
        _db.session.commit()
    assert _line(two) is None


def test_who_waits_behind_another_is_not_counted(two, vera):  # noqa: F811
    two.ask()
    vera.call("POST", "/ask")
    assert _line(two)["id"] == two.row.id
    # Two at once: a request that could not be read for a while is back.
    Introduction.query.filter_by(id=vera.row.id).update(
        {"reached_at": requests._now() - timedelta(days=1)})
    _db.session.commit()
    assert _line(two) == {"people": 2}
    two.call("daniel", "POST", "/answer", kind="no")
    assert _line(two)["id"] == vera.row.id


@pytest.mark.parametrize("app_of", ["ios", "android"])
def test_the_phone_apps_get_none(two, app_of):  # noqa: F811
    """They have no page it could lead to."""
    two.ask()
    assert _line(two, **{"X-Loore-Client": app_of}) is None
    assert _line(two)["people"] == 1
