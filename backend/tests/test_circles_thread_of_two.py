"""A thread Loore opens for two people (utils/thread_of_two), through the
real routes: who reads it, what neither can do to it, leaving without a
word, a deleted account."""
from datetime import datetime

import pytest

from backend.tests.test_circles import (  # noqa: F401 (fixtures)
    _can_read, _circle, _client, _db, _no_redis, _reply, _share, _shared_ids,
    _user, app,
)
from backend.models import (
    CircleMute, Node, NodeReader, ThreadOfTwo, User, UserNotification)
from backend.utils import circles as cz
from backend.utils import thread_of_two as two

HERS, HIS = "TO-ANNA: he kept a place.", "TO-BEN: she opens one."


def _open(first="anna", second="ben", a=HERS, b=HIS):
    entry = two.open_thread_of_two(_user(first), _user(second), a, b)
    _db.session.commit()
    return entry.id


def _get(app, who, node_id):
    return _client(app, who).get(f"/api/nodes/{node_id}")


def test_both_read_both_texts_and_nobody_else_does(app):
    entry = _open()
    for who, other in (("anna", "ben"), ("ben", "anna")):
        data = _get(app, who, entry).get_json()
        assert HERS in data["content"] and HIS in data["content"]
        assert data["by_loore"] is True
        audience = data["audience"]
        assert audience["author"] is None and audience["by_loore"] is True
        assert audience["is_author"] is False
        assert audience["other"] == other
        assert sorted(audience["readers"]) == ["anna", "ben"]
        assert audience["reads_only_thread"] is True
    for who in ("chidi", "eve"):
        assert _get(app, who, entry).status_code == 404
    assert app.test_client().get(
        f"/api/nodes/{entry}").status_code in (401, 302, 404)
    # Nobody is told by this function.
    assert UserNotification.query.count() == 0


def test_one_text_when_both_read_the_same(app):
    entry = _open(a="THE SAME", b=" THE SAME ")
    text = _db.session.get(Node, entry).get_content()
    assert text.count("THE SAME") == 1 and "What @" not in text


def test_it_stands_under_the_other_persons_name(app):
    _share(app, owner="ben", names=["anna"], content="Ben's own entry")
    entry = _open()
    people = _client(app, "anna").get(
        "/api/circles/shared-with-me").get_json()["people"]
    assert [p["username"] for p in people] == ["ben"]
    by_id = {e["id"]: e for e in people[0]["entries"]}
    assert by_id[entry]["title"] == "@anna and @ben"
    assert by_id[entry]["preview"].startswith(
        "You both said yes to this introduction. Here is what each of you "
        "read before that. ")
    assert by_id[entry]["by_loore"] is True
    assert [e.get("by_loore") for i, e in by_id.items() if i != entry] == [
        None]
    people = _client(app, "ben").get(
        "/api/circles/shared-with-me").get_json()["people"]
    assert [p["username"] for p in people] == ["anna"]


def test_they_answer_each_other(app):
    entry = _open()
    r = _reply(app, "anna", entry, "Will you come on Saturday?")
    assert r.status_code == 201, r.get_json()
    first = r.get_json()["id"]
    assert _can_read(app, "ben", first) and not _can_read(app, "chidi", first)
    second = _reply(app, "ben", first, "Yes.").get_json()["id"]
    assert _can_read(app, "anna", second)
    assert not _can_read(app, "chidi", second)


def test_neither_can_change_it_or_let_anybody_in(app):
    entry = _open()
    mine = _reply(app, "anna", entry, "hello").get_json()["id"]
    chidis = _circle(app, "anna", "Others", ["chidi"])
    for who in ("anna", "ben"):
        c = _client(app, who)
        for body in ({}, {"privacy_level": "public"},
                     {"privacy_level": "private"},
                     {"privacy_level": "circles",
                      "circle_reads_only_thread": False,
                      "circle_usernames": ["chidi"]}):
            assert c.put(f"/api/nodes/{entry}", json={
                "content": "changed", **body}).status_code in (403, 404), body
        assert c.put(f"/api/nodes/{entry}/audience", json={
            "circle_usernames": ["chidi"]}).status_code in (403, 404)
        assert c.put(f"/api/nodes/{entry}/audience", json={
            "circle_reads_only_thread": False}).status_code in (403, 404)
        assert c.delete(f"/api/nodes/{entry}").status_code in (403, 404)
    # Nor by a node of their own in it.
    c = _client(app, "anna")
    r = c.put(f"/api/nodes/{mine}", json={
        "content": "hello", "privacy_level": "public"})
    assert r.status_code == 403, r.get_json()
    assert r.get_json()["error"] == two.THREAD_STAYS_PRIVATE
    r = _reply(app, "anna", entry, "for all", privacy="public")
    assert r.status_code in (400, 403)
    assert c.put(f"/api/nodes/{mine}", json={
        "content": "hello", "privacy_level": "circles", "circle_ids": [chidis],
        "circle_usernames": []}).status_code == 400
    assert not _can_read(app, "chidi", mine)
    node = _db.session.get(Node, entry)
    assert node.circle_loore_reads == cz.LOORE_READS_THREAD
    assert HERS in node.get_content()


def test_the_account_behind_it_is_nobodys_to_find_or_hide(app):
    entry = _open()
    cid = _circle(app, "anna", "Close friends")
    c = _client(app, "anna")
    name = two.INTRODUCTIONS_USERNAME
    assert c.post(f"/api/circles/{cid}/members/preview",
                  json={"username": name}).status_code == 404
    assert c.post("/api/circles/audience-preview",
                  json={"usernames": [name]}).status_code != 200
    assert c.post("/api/circles/mutes",
                  json={"username": name}).status_code == 404
    assert CircleMute.query.count() == 0
    assert _can_read(app, "anna", entry)


# ── Leaving ─────────────────────────────────────────────────────────────

def _leave(app, who, entry):
    c = _client(app, who)
    preview = c.post("/api/circles/leave/preview", json={"entry_id": entry})
    left = c.post("/api/circles/leave", json={"entry_id": entry})
    return preview, left


def test_leaving_says_nothing_to_the_other(app):
    entry = _open()
    hers = _reply(app, "anna", entry, "ANNA WROTE").get_json()["id"]
    preview, left = _leave(app, "anna", entry)
    assert preview.get_json() == {
        "author": None, "by_loore": True, "other": "ben", "closes": 1,
        "last": False}
    assert left.status_code == 200 and left.get_json()["left"] is True
    assert _get(app, "anna", entry).status_code == 404
    assert _shared_ids(app, "anna") == []
    # Ben still reads the thread, with what anna wrote, and sees by the
    # list of its readers that only he reads it.
    data = _get(app, "ben", entry).get_json()
    assert data["audience"]["readers"] == ["ben"]
    assert _can_read(app, "ben", hers)
    assert UserNotification.query.count() == 0
    # anna keeps her own words.
    assert _can_read(app, "anna", hers)


def test_the_second_to_leave_ends_it(app):
    entry = _open()
    _leave(app, "anna", entry)
    assert _db.session.get(Node, entry).deleted_at is None
    preview, _left = _leave(app, "ben", entry)
    assert preview.get_json()["last"] is True
    assert _db.session.get(Node, entry).deleted_at is not None
    assert NodeReader.query.filter_by(node_id=entry).count() == 0


def test_an_ordinary_entry_is_not_deleted_when_its_last_reader_leaves(app):
    shared = _share(app, names=["ben"])
    _leave(app, "ben", shared)
    assert _db.session.get(Node, shared).deleted_at is None


# ── Deleted accounts ────────────────────────────────────────────────────

def test_an_account_being_deleted_closes_the_thread_and_opens_it_again(app):
    entry = _open()
    his = _reply(app, "ben", entry, "BEN WROTE").get_json()["id"]
    anna = _user("anna")
    anna.deleted_at = datetime.utcnow()
    _db.session.commit()
    assert _get(app, "ben", entry).status_code == 404
    assert _shared_ids(app, "ben") == []
    assert _can_read(app, "ben", his)               # his own words
    _user("anna").deleted_at = None
    _db.session.commit()
    assert _can_read(app, "ben", entry)


@pytest.mark.parametrize("left_before", [False, True])
def test_a_purged_account_takes_the_opening_with_it(app, left_before):
    entry = _open()
    his = _reply(app, "ben", entry, "BEN WROTE").get_json()["id"]
    if left_before:
        _leave(app, "anna", entry)
    anna = _user("anna").id
    assert two.forget_person(anna) == 1
    _db.session.commit()
    node = _db.session.get(Node, entry)
    assert node.content is None and node.deleted_at is not None
    assert ThreadOfTwo.query.count() == 0
    assert NodeReader.query.filter_by(node_id=entry).count() == 0
    assert _get(app, "ben", entry).status_code == 404
    assert _can_read(app, "ben", his)
    assert two.forget_person(anna) == 0


def test_an_account_an_older_version_deleted_takes_the_opening_too(app):
    """While the release is taken back, the older version deletes an account
    without this module, and the database takes only the row."""
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    entry, other = _open(), _open("ben", "chidi")
    his = _reply(app, "ben", entry, "BEN WROTE").get_json()["id"]
    ThreadOfTwo.query.filter_by(node_id=entry).delete()
    _db.session.commit()
    assert _can_read(app, "ben", entry)
    finalize_deleted_nodes()
    node = _db.session.get(Node, entry)
    assert node.content is None and node.deleted_at is not None
    assert NodeReader.query.filter_by(node_id=entry).count() == 0
    assert _get(app, "ben", entry).status_code == 404
    assert _can_read(app, "ben", his) and _can_read(app, "ben", other)


# ── Opening it ──────────────────────────────────────────────────────────

def test_the_same_two_get_the_thread_that_is_open(app):
    entry = _open()
    assert _open("ben", "anna", HIS, HERS) == entry
    assert ThreadOfTwo.query.count() == 1
    assert _open("anna", "chidi") != entry
    # After one of them left, a new yes from both opens a new one.
    _leave(app, "anna", entry)
    again = _open()
    assert again != entry and _can_read(app, "anna", again)
    assert not _can_read(app, "anna", entry)


@pytest.mark.parametrize("case", [
    "same", "empty", "quote", "no_circles", "deleted", "hidden", "system"])
def test_nothing_is_opened_where_one_of_them_could_not_read_it(app, case):
    first, second, a = _user("anna"), _user("ben"), HERS
    if case == "same":
        second = first
    elif case == "empty":
        a = "  "
    elif case == "quote":
        a = "as you wrote {quote:12}"
    elif case == "no_circles":
        second = _user("eve")
    elif case == "deleted":
        second.deleted_at = datetime.utcnow()
    elif case == "hidden":
        _db.session.add(CircleMute(user_id=second.id, muted_user_id=first.id))
    elif case == "system":
        second = two.introductions_user()
    _db.session.commit()
    nodes = Node.query.count()
    with pytest.raises(two.CannotOpen):
        two.open_thread_of_two(first, second, a, HIS)
    _db.session.commit()
    assert Node.query.count() == nodes
    assert ThreadOfTwo.query.count() == 0


def test_the_account_is_made_once_and_the_callers_work_stays_its_own(app):
    """The function commits nothing: a caller that rolls back leaves no
    thread behind."""
    two.open_thread_of_two(_user("anna"), _user("ben"), HERS, HIS)
    _db.session.rollback()
    assert Node.query.count() == 0 and ThreadOfTwo.query.count() == 0
    _open()
    _open("anna", "chidi")
    assert User.query.filter_by(
        username=two.INTRODUCTIONS_USERNAME).count() == 1


def test_a_quote_of_an_entry_only_one_of_them_reads_is_refused(app):
    entry = _open()
    own = _client(app, "anna").post("/api/nodes/", json={
        "content": "only mine", "privacy_level": "private",
        "ai_usage": "chat"}).get_json()["id"]
    r = _reply(app, "anna", entry, "see {quote:%d}" % own)
    assert r.status_code == 409 and r.get_json()["code"] == "quotes_not_shared"
    # An entry anna shared with ben by name is readable by both.
    both = _share(app, names=["ben"])
    r = _reply(app, "anna", entry, "see {quote:%d}" % both)
    assert r.status_code == 201, r.get_json()


def test_it_can_be_read_aloud_unless_one_of_them_keeps_ai_out(app):
    from backend.utils.privacy import (
        SPEECH_REFUSED_MESSAGE, speech_allowed, speech_refused_message)
    entry = _db.session.get(Node, _open())
    assert speech_allowed(entry, _user("ben"))
    _user("anna").default_ai_usage = "none"
    _db.session.commit()
    assert not speech_allowed(entry, _user("ben"))
    assert speech_refused_message(entry, _user("ben")) == (
        SPEECH_REFUSED_MESSAGE)
