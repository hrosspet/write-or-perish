"""Home says in one line that somebody wrote in a thread of two, until the
thread is opened (utils/thread_of_two.line_on_home). Nowhere else: an
ordinary shared entry tells nobody of replies."""
from datetime import datetime

from backend.tests.test_circles import (  # noqa: F401 (fixtures)
    _client, _db, _no_redis, _reply, _share, _user, app,
)
from backend.tests.test_circles_thread_of_two import _get, _leave, _open
from backend.models import CircleMute, Node, NodeReader, UserNotification


def _line(app, who):
    r = _client(app, who).get("/api/circles/line-on-home")
    assert r.status_code == 200
    return r.get_json()["line"]


def _page(app, who, node_id):
    """The thread's page as the web and the iPhone open it: it reads the
    entry and says which entries it has drawn."""
    r = _get(app, who, node_id)
    assert r.status_code == 200
    page = r.get_json()
    ids, todo = [page["id"]], page["ancestors"] + page["children"]
    while todo:
        n = todo.pop()
        ids.append(n["id"])
        todo.extend(n.get("children") or [])
    if (page.get("audience") or {}).get("by_loore"):
        r = _client(app, who).post(
            f"/api/circles/threads/{page['audience']['entry_id']}/shown",
            json={"nodes": ids})
        assert r.status_code == 200, r.get_json()
    return page


def _write(app, who, parent, text="WORDS OF ONE OF THEM"):
    r = _reply(app, who, parent, text)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def test_one_line_until_the_thread_is_opened(app):
    entry = _open()
    assert _line(app, "anna") is None and _line(app, "ben") is None
    first = _write(app, "ben", entry)
    assert _line(app, "anna") == {
        "entry_id": entry, "node_id": first, "username": "ben"}
    # What one wrote oneself is no news.
    assert _line(app, "ben") is None
    # More of it is the same line, without a number, at the newest.
    second = _write(app, "ben", first)
    assert _line(app, "anna") == {
        "entry_id": entry, "node_id": second, "username": "ben"}
    # Looking at Home doesn't end it, opening the thread does, on any page.
    assert _line(app, "anna") is not None
    _page(app, "anna", entry)
    assert _line(app, "anna") is None
    # Again for what comes after that.
    third = _write(app, "ben", second)
    assert _line(app, "anna")["node_id"] == third
    # No note, no mail: nothing but the line.
    assert UserNotification.query.count() == 0


def test_a_message_the_page_does_not_show_stays_news(app):
    """Anna answers the first text while Ben writes under it: the page of
    her answer doesn't show his, so Home still says it."""
    entry = _open()
    asked = _write(app, "ben", entry)
    _page(app, "anna", asked)
    late = _write(app, "ben", asked)
    hers = _write(app, "anna", asked)
    _page(app, "anna", hers)
    assert _line(app, "anna")["node_id"] == late
    _page(app, "anna", late)
    assert _line(app, "anna") is None


def test_only_the_page_ends_the_line_not_a_form(app):
    """The Reply and Edit forms read an entry too. Anna has the page of
    Ben's text open, he writes under it, she presses Reply: his second text
    was on no screen, so Home still says it."""
    entry = _open()
    asked = _write(app, "ben", entry)
    _page(app, "anna", asked)
    late = _write(app, "ben", asked)
    assert _get(app, "anna", asked).status_code == 200    # the form
    hers = _write(app, "anna", asked)
    _page(app, "anna", hers)
    assert _line(app, "anna")["node_id"] == late


def test_a_message_below_one_taken_back_stays_news(app):
    """Under a text the other took back there is a new one of theirs: the
    entry's page doesn't draw it, its own page does."""
    entry = _open()
    first = _write(app, "ben", entry)
    hers = _write(app, "anna", first)
    late = _write(app, "ben", hers)
    assert _client(app, "ben").put(f"/api/nodes/{first}", json={
        "content": "WORDS", "privacy_level": "private"}).status_code == 200
    _page(app, "anna", entry)
    assert _line(app, "anna")["node_id"] == late
    _page(app, "anna", late)
    assert _line(app, "anna") is None


def test_what_the_page_says_counts_for_its_reader_alone(app):
    entry, other = _open(), _open("chidi", "dana")
    ordinary = _share(app, owner="anna", names=["ben"])
    his = _write(app, "ben", entry)
    theirs = _write(app, "dana", other)

    def say(who, node_id, nodes):
        return _client(app, who).post(
            f"/api/circles/threads/{node_id}/shown",
            json={"nodes": nodes}).status_code
    for who, node_id in (("chidi", entry), ("ben", ordinary),
                         ("anna", ordinary), ("anna", 99999),
                         ("anna", his)):
        assert say(who, node_id, [his]) == 404
    for wrong in (None, "1", [str(his)], [True], {}):
        assert say("anna", entry, wrong) == 400
    assert _line(app, "anna") is not None
    # Only entries of this thread are kept, and only the other's.
    hers = _write(app, "anna", his)
    assert say("anna", entry, [entry, hers, his, theirs, 99999]) == 200
    row = NodeReader.query.filter_by(
        node_id=entry, user_id=_user("anna").id).one()
    assert row.seen_ids == f"[{his}]"
    assert _line(app, "anna") is None
    assert _line(app, "ben")["node_id"] == hers
    assert _line(app, "chidi")["node_id"] == theirs


def test_an_answer_is_news_when_it_is_shared_not_before(app):
    entry = _open()
    asked = _write(app, "ben", entry)
    answer = Node(user_id=_user("ben").id, human_owner_id=_user("ben").id,
                  node_type="llm", parent_id=asked, privacy_level="private",
                  ai_usage="chat", audience_root_id=entry,
                  llm_task_status="completed")
    answer.set_content("LOORE SAID")
    _db.session.add(answer)
    _db.session.commit()
    answer_id = answer.id
    _write(app, "ben", asked)
    _page(app, "anna", asked)
    assert _line(app, "anna") is None
    r = _client(app, "ben").put(f"/api/nodes/{answer_id}", json={
        "content": "LOORE SAID", "privacy_level": "circles"})
    assert r.status_code == 200, r.get_json()
    assert _line(app, "anna")["node_id"] == answer_id


def test_a_change_is_no_news_and_a_deleted_entry_neither(app):
    entry = _open()
    his = _write(app, "ben", entry)
    _page(app, "anna", entry)
    r = _client(app, "ben").put(f"/api/nodes/{his}", json={
        "content": "OTHER WORDS"})
    assert r.status_code == 200
    assert _line(app, "anna") is None
    late = _write(app, "ben", his)
    assert _line(app, "anna") is not None
    assert _client(app, "ben").delete(
        f"/api/nodes/{late}").status_code == 200
    assert _line(app, "anna") is None


def test_it_can_be_turned_off_for_one_thread(app):
    entry, other = _open(), _open("anna", "chidi")
    assert _page(app, "anna", entry)["audience"]["tells"] is True
    url = f"/api/circles/threads/{entry}/tells"
    r = _client(app, "anna").put(url, json={"on": False})
    assert (r.status_code, r.get_json()) == (200, {"tells": False})
    _write(app, "ben", entry)
    assert _line(app, "anna") is None
    # Only this thread, and only for the one who turned it off.
    from_chidi = _write(app, "chidi", other)
    assert _line(app, "anna")["node_id"] == from_chidi
    assert _page(app, "ben", entry)["audience"]["tells"] is True
    # On again: what came in between is said.
    _page(app, "anna", other)
    _client(app, "anna").put(url, json={"on": True})
    assert _line(app, "anna")["username"] == "ben"


def test_the_switch_is_only_there_for_the_two(app):
    entry = _open()
    ordinary = _share(app, owner="anna", names=["ben"])
    for who, node_id in (("chidi", entry), ("ben", ordinary),
                         ("anna", ordinary), ("anna", 99999)):
        r = _client(app, who).put(
            f"/api/circles/threads/{node_id}/tells", json={"on": False})
        assert r.status_code == 404
    assert _client(app, "anna").put(
        f"/api/circles/threads/{entry}/tells", json={}).status_code == 400
    assert NodeReader.query.filter(
        NodeReader.no_line.isnot(None)).count() == 0


def test_an_ordinary_shared_entry_has_no_line(app):
    entry = _share(app, owner="anna", names=["ben"])
    _write(app, "ben", entry)
    assert _line(app, "anna") is None and _line(app, "ben") is None
    _page(app, "ben", entry)
    assert NodeReader.query.filter(
        NodeReader.seen_ids.isnot(None)).count() == 0


def test_no_line_for_a_thread_that_is_closed_or_a_person_hidden(app):
    entry = _open()
    _write(app, "ben", entry)
    _db.session.add(CircleMute(
        user_id=_user("anna").id, muted_user_id=_user("ben").id))
    _db.session.commit()
    assert _line(app, "anna") is None
    CircleMute.query.delete()
    _db.session.commit()
    assert _line(app, "anna") is not None
    _user("ben").deleted_at = datetime.utcnow()
    _db.session.commit()
    assert _line(app, "anna") is None
    _user("ben").deleted_at = None
    _db.session.commit()
    assert _line(app, "anna") is not None
    assert _leave(app, "anna", entry)[1].status_code == 200
    assert _line(app, "anna") is None


def test_nothing_while_circles_is_off(app):
    entry = _open()
    _write(app, "ben", entry)
    app.config["CIRCLES_V1"] = False
    app.config["CIRCLES_USER_IDS"] = ""
    assert _client(app, "anna").get(
        "/api/circles/line-on-home").status_code == 404
