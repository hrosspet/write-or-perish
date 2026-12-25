"""Send pressed again after a lost answer (#1008), where the entry is read
by other people or belongs to something Loore started: Circles, a thread
about an introduction, a reply that offered an errand (docs/SEND-ONCE.md).

- The key finds only the person's own entries.
- The same words sent once to a circle and once kept to oneself are two
  entries, and so are the same words sent to two circles.
- An entry that a second press finds again is not shared, announced or
  listed a second time, and nothing its author changed since is undone.
- The second answer has nothing in it that the first one hadn't.
- Nothing is offered or started twice (an entry about an introduction:
  test_introduction_requests).
- Save on the edit form, pressed again: nothing its author changed since is
  set back. The second press then saves nothing and says so.

The people of test_circles_review, in the whole app; no model is called.
"""
import json

import pytest

from backend.models import NodeCircle, NodeReader, NodeVersion
from backend.tests.test_circles_review import (  # noqa: F401 (fixture)
    Draft, Node, UserNotification, _circle, _client, _db, _mock_llm,
    _user, app)
from backend.tests.test_circles_textmode_from_node import _private, _recorded

KEY = "4f1c2a90-press-one"
TEXT = "The train stood in the snow for an hour."


def _body(**changes):
    return {"content": TEXT, "privacy_level": "circles", "ai_usage": "chat",
            "send_key": KEY, **changes}


def _send(app, who="anna", url="/api/nodes/", **changes):  # noqa: F811
    res = _client(app, who).post(url, json=_body(**changes))
    assert res.status_code in (201, 202), res.get_json()
    return res.get_json()


def _reads(app, who, node_id):  # noqa: F811
    return _client(app, who).get(f"/api/nodes/{node_id}").status_code == 200


def _notes(who):
    return UserNotification.query.filter_by(
        user_id=_user(who).id, type="circle_share").count()


def _listed(app, who):  # noqa: F811
    data = _client(app, who).get("/api/circles/shared-with-me").get_json()
    return [e["id"] for p in data["people"] for e in p["entries"]]


def _put_audience(app, node_id, **audience):  # noqa: F811
    res = _client(app, "anna").put(
        f"/api/nodes/{node_id}/audience", json=audience)
    assert res.status_code == 200, res.get_json()


@pytest.fixture
def close(app):  # noqa: F811
    return _circle(app, "anna", "Close", ["ben", "chidi"])


# ── An entry shared with a circle ────────────────────────────────────────

def test_the_same_press_twice_shares_and_announces_once(app, close):  # noqa: F811
    first = _send(app, circle_ids=[close])
    again = _send(app, circle_ids=[close])
    assert again == first and first["audience_set"] is True
    assert Node.query.count() == 1
    for who in ("ben", "chidi"):
        assert _notes(who) == 1
        assert _listed(app, who) == [first["id"]]


def test_to_a_circle_and_to_oneself_are_two_entries(app, close):  # noqa: F811
    shared = _send(app, circle_ids=[close])["id"]
    own = _send(app, privacy_level="private")["id"]
    assert shared != own
    assert _reads(app, "ben", shared) and not _reads(app, "ben", own)
    # Each press finds its own again, in whichever order.
    assert _send(app, privacy_level="private")["id"] == own
    assert _send(app, circle_ids=[close])["id"] == shared
    assert Node.query.count() == 2
    assert _listed(app, "ben") == [shared] and _notes("ben") == 1


@pytest.mark.parametrize("other", [
    "another circle", "a person more", "the discussion above",
    "Loore reads only this thread"])
def test_another_choice_of_readers_is_an_entry_of_its_own(
        app, close, other):  # noqa: F811
    """The first answer was lost, and before the second press the person
    chose other readers: that choice is never hidden behind the first."""
    above = _private(app, "anna", "what came before")
    choice = {
        "another circle": {
            "circle_ids": [_circle(app, "anna", "Work", ["frank"])]},
        "a person more": {"circle_ids": [close],
                          "circle_usernames": ["frank"]},
        "the discussion above": {"circle_ids": [close], "share_path": True},
        "Loore reads only this thread": {
            "circle_ids": [close], "circle_reads_only_thread": True}}[other]
    first = _send(app, circle_ids=[close], parent_id=above)["id"]
    second = _send(app, parent_id=above, **choice)["id"]
    assert first != second
    if "frank" in json.dumps(choice) or other == "another circle":
        assert _reads(app, "frank", second)
        assert not _reads(app, "frank", first)
    assert _reads(app, "ben", above) == (other == "the discussion above")


def test_the_same_readers_in_another_order_are_the_same_press(
        app, close):  # noqa: F811
    work = _circle(app, "anna", "Work", ["frank"])
    first = _send(app, circle_ids=[close, work],
                  circle_usernames=["gina", "stan"])
    again = _send(app, circle_ids=[work, close],
                  circle_usernames=["@Stan", "gina"],
                  circle_reads_only_thread=False)
    assert again == first and Node.query.count() == 1


def test_what_was_changed_since_is_not_undone(app, close):  # noqa: F811
    """A second press can come late, from a form that still holds the
    text. Who reads the entry by then stays as it is."""
    first = _send(app, circle_ids=[close], circle_usernames=["frank"])
    node_id = first["id"]
    # Frank leaves, and is not named or told again.
    left = _client(app, "frank").post(
        "/api/circles/leave", json={"entry_id": node_id})
    assert left.status_code == 200, left.get_json()
    told = _notes("frank")
    assert _send(app, circle_ids=[close], circle_usernames=["frank"])[
        "id"] == node_id
    assert not _reads(app, "frank", node_id) and _notes("frank") == told
    # Anna takes the entry back.
    assert _client(app, "anna").put(f"/api/nodes/{node_id}", json={
        "content": TEXT, "privacy_level": "private"}).status_code == 200
    answer = _send(app, circle_ids=[close], circle_usernames=["frank"])
    assert (answer["id"], answer["privacy_level"]) == (node_id, "private")
    # The form has no second step to do, so it doesn't share it again.
    assert answer["audience_set"] is True
    assert not _reads(app, "ben", node_id)
    assert _listed(app, "ben") == []


# ── Shared in a second step ──────────────────────────────────────────────

def _start(app):  # noqa: F811
    return "/api/textmode/start", {}


def _recording(app):  # noqa: F811
    return _recorded("anna", None), {"agentic": True, "auto_generate": True}


@pytest.mark.parametrize("how", [_start, _recording])
def test_the_second_step_is_asked_for_until_it_is_done(
        app, close, how):  # noqa: F811
    """These routes take no audience: the form sends it afterwards. When
    the first answer was lost there was no second step yet, and the second
    press leads to it; when it was done, there is none."""
    url, more = how(app)
    count = Node.query.count()
    first = _send(app, url=url, **more)
    node_id = first["user_node_id"]
    made = Node.query.count()
    assert made > count and first["audience_set"] is False
    again = _send(app, url=url, **more)
    assert again == first and not _reads(app, "ben", node_id)

    _put_audience(app, node_id, circle_ids=[close])
    after = _send(app, url=url, **more)
    assert after == {**first, "audience_set": True}
    assert Node.query.count() == made
    assert _listed(app, "ben") == [node_id] and _notes("ben") == 1


@pytest.mark.parametrize("since", ["nothing", "taken back", "another circle"])
@pytest.mark.parametrize("how", [_start, _recording])
def test_two_forms_with_one_entry_share_it_once(
        app, close, how, since):  # noqa: F811
    """Send, the form closed and opened again, Send: both presses were
    answered before the entry was shared, so both forms send their choice.
    The second one changes nothing, whatever the author did meanwhile."""
    url, more = how(app)
    for _ in range(2):
        node_id = _send(app, url=url, **more)["user_node_id"]
    anna, step = _client(app, "anna"), f"/api/nodes/{node_id}/audience"
    first = anna.put(step, json={"circle_ids": [close], "if_unset": True})
    assert first.status_code == 200 and "already_set" not in first.get_json()
    if since == "taken back":
        entry = anna.put(f"/api/nodes/{node_id}", json={
            "content": TEXT, "privacy_level": "private", "ai_usage": "chat"})
        assert entry.status_code == 200, entry.get_json()
    elif since == "another circle":
        _put_audience(app, node_id, circle_ids=[
            _circle(app, "anna", "Work", ["frank"])])
    before = _everything()
    second = anna.put(step, json={"circle_ids": [close], "if_unset": True})
    assert second.status_code == 200
    assert second.get_json() == {"id": node_id, "already_set": True}
    assert _everything() == before
    assert _reads(app, "ben", node_id) == (since == "nothing")


@pytest.mark.parametrize("how", [_start, _recording])
def test_one_of_ones_own_needs_no_second_step(app, how):  # noqa: F811
    url, more = how(app)
    assert _send(app, url=url, privacy_level="private", **{
        **more, "auto_generate": False})["audience_set"] is True


# ── A reply in a shared thread ───────────────────────────────────────────

def test_a_members_reply_is_there_once(app, close):  # noqa: F811
    entry = _send(app, circle_ids=[close])["id"]
    first = _send(app, "ben", parent_id=entry)
    again = _send(app, "ben", parent_id=entry)
    assert again == first
    # The same words and the same key as Anna's entry: Ben's own.
    assert first["id"] != entry and first["username"] == "ben"
    tree = _client(app, "chidi").get(f"/api/nodes/{entry}").get_json()
    assert [c["id"] for c in tree["children"]] == [first["id"]]


@pytest.mark.parametrize("how", ["in Text mode", "spoken"])
def test_a_reply_by_another_way_is_there_once(app, close, how):  # noqa: F811
    entry = _send(app, circle_ids=[close])["id"]
    # Under a reply of his own: Text mode goes on from one's own nodes.
    under = _send(app, "ben", parent_id=entry)["id"]
    url, more = {
        "in Text mode": lambda: (f"/api/textmode/from-node/{under}", {}),
        "spoken": lambda: (_recorded("ben", under), {
            "agentic": True, "auto_generate": True, "parent_id": under}),
    }[how]()
    first = _send(app, "ben", url, **more)
    again = _send(app, "ben", url, **more)
    assert {k: v for k, v in again.items() if k in first} == first
    # Text mode answers the last part's id as well the second time.
    assert set(again) - set(first) <= {"tip_id"}
    # It joined the thread with the first press: nothing is left to share,
    # and no automatic reply is made in a shared thread by either.
    assert first["audience_set"] is True
    assert first["llm_error_code"] == "auto_generate_off"
    assert Node.query.count() == 3
    tree = _client(app, "chidi").get(f"/api/nodes/{under}").get_json()
    assert [c["id"] for c in tree["children"]] == [first["user_node_id"]]


def test_after_the_thread_closed_the_answer_is_the_first_one(
        app, close):  # noqa: F811
    """Ben's reply is saved, its answer lost, and Anna takes the entry back
    before he presses again: he gets what the first answer said about his
    own reply, and nothing of the thread."""
    entry = _send(app, circle_ids=[close])["id"]
    first = _send(app, "ben", parent_id=entry, content="Ben's words")
    assert _client(app, "anna").put(f"/api/nodes/{entry}", json={
        "content": TEXT, "privacy_level": "private"}).status_code == 200
    assert not _reads(app, "ben", entry)
    again = _send(app, "ben", parent_id=entry, content="Ben's words")
    assert again == first
    assert TEXT not in json.dumps(again)
    # A new one is refused there, as before.
    assert _client(app, "ben").post("/api/nodes/", json=_body(
        parent_id=entry, content="more")).status_code == 404


def test_a_key_finds_nothing_of_the_threads_people(app, close):  # noqa: F811
    """Ben reads Anna's entry, its words and its place. With all that and
    even her key he gets an entry of his own, never hers."""
    mine = _circle(app, "ben", "Mine", ["anna"])
    entry = _send(app, circle_ids=[close])
    answer = _send(app, "ben", circle_ids=[mine])
    assert answer["id"] != entry["id"] and answer["username"] == "ben"
    # Her circle is nobody else's to share with.
    assert _client(app, "ben").post("/api/nodes/", json=_body(
        circle_ids=[close])).status_code >= 400
    assert Node.query.count() == 2
    # And the key is in nothing that a reader gets.
    seen = _client(app, "ben").get(f"/api/nodes/{entry['id']}").get_json()
    assert "send_key" not in json.dumps(seen)
    digest = _db.session.get(Node, entry["id"]).send_key
    assert digest and digest not in json.dumps(seen)


# ── Nothing is offered or started twice ──────────────────────────────────

def test_a_reply_that_offered_an_errand_offers_it_once(app):  # noqa: F811
    from backend.models import Errand
    asked = _mock_llm.generate_llm_response.delay
    asked.reset_mock()
    first = _send(app, url="/api/textmode/start", privacy_level="private")
    assert asked.call_count == 1
    # The reply is written meanwhile and ends with an offer
    # (tasks/llm_completion._apply_errand_offer).
    reply = _db.session.get(Node, first["llm_node_id"])
    reply.set_content("### Errand\n\nI could find out why trains stand.")
    reply.llm_task_status = "completed"
    reply.tool_calls_meta = json.dumps([{
        "name": "propose_errand", "status": "success",
        "apply_status": "pending_approval"}])
    offer = Draft(user_id=_user("anna").id, parent_id=reply.id,
                  label="errand_pending")
    offer.set_content("")
    _db.session.add(offer)
    _db.session.commit()

    again = _send(app, url="/api/textmode/start", privacy_level="private")

    assert again == first and asked.call_count == 1
    assert Draft.query.filter_by(label="errand_pending").count() == 1
    assert Errand.query.count() == 0


# ── Save on the edit form ────────────────────────────────────────────────

def _save(app, node_id, **changes):  # noqa: F811
    return _client(app, "anna").put(f"/api/nodes/{node_id}", json={
        "privacy_level": "circles", "ai_usage": "chat", **changes})


def _reply(app, parent, content):  # noqa: F811
    """Anna's own below her shared entry, which she then took back."""
    reply = _send(app, parent_id=parent, content=content)["id"]
    res = _save(app, reply, content=content, base_content=content,
                privacy_level="private")
    assert res.status_code == 200, res.get_json()
    assert not _reads(app, "ben", reply)
    return reply


def _everything():
    """Who and what reads each entry, and what was written about it."""
    _db.session.expire_all()
    return ([(n.id, n.privacy_level, n.ai_usage, n.audience_root_id,
              n.circle_loore_reads, n.get_content())
             for n in Node.query.order_by(Node.id)],
            sorted((r.node_id, r.circle_id) for r in NodeCircle.query),
            sorted((r.node_id, r.user_id) for r in NodeReader.query),
            NodeVersion.query.count(), UserNotification.query.count())


@pytest.fixture
def edited(app, close):  # noqa: F811
    """Anna's entry below one of hers and with a reply of hers below it.
    Her Save changed its text, shared the discussion above it and took the
    reply along. The answer was lost; the form still shows the old text."""
    above = _private(app, "anna", "ABOVE")
    entry = _send(app, parent_id=above, circle_ids=[close], content="Old.",
                  circle_usernames=["gina"])["id"]
    below = _reply(app, entry, "BELOW")
    press = dict(content="New.", base_content="Old.", circle_ids=[close],
                 circle_usernames=["gina"], circle_usernames_from=["gina"],
                 share_path=True, circle_reads_only_thread=False,
                 apply_to_descendants=True)

    def save(**changes):
        return _save(app, entry, **{**press, **changes})
    save.entry, save.above, save.below, save.close = entry, above, below, close
    assert save().status_code == 200
    assert _reads(app, "ben", above) and _reads(app, "ben", below)
    return save


def test_the_second_save_finds_everything_as_the_first_left_it(edited):
    before = _everything()
    again = edited()
    assert again.status_code == 200, again.get_json()
    assert _everything() == before


@pytest.mark.parametrize("since", [
    "the discussion above is taken back", "the reply below is taken back",
    "the reply below is public", "Loore reads only this thread", "a name is taken off",
    "another circle", "a person more", "the entry is taken back",
    "the entry is public", "no AI", "AI may train", "no AI for the reply",
    "a new reply"])
def test_the_second_save_undoes_nothing_changed_since(
        app, edited, since):  # noqa: F811
    """Changed in another tab, or on the phone, whose form was current:
    also where the second press would take access away again."""
    now = dict(content="New.", base_content="New.",
               circle_ids=[edited.close], circle_usernames=["gina"],
               circle_usernames_from=["gina"])
    reply = dict(content="BELOW", base_content="BELOW")
    changed = {
        "the discussion above is taken back":
            lambda: _save(app, edited.entry, **now, share_path=False),
        "the reply below is taken back":
            lambda: _save(app, edited.below, **reply, privacy_level="private"),
        "the reply below is public":
            lambda: _save(app, edited.below, **reply, privacy_level="public"),
        "Loore reads only this thread":
            lambda: _save(app, edited.entry, **now,
                          circle_reads_only_thread=True),
        "a name is taken off":
            lambda: _save(app, edited.entry, **{**now, "circle_usernames": []}),
        "another circle":
            lambda: _save(app, edited.entry, **{**now, "circle_ids": [
                _circle(app, "anna", "Work", ["frank"])]}),
        "a person more":
            lambda: _save(app, edited.entry, **{
                **now, "circle_usernames": ["gina", "frank"]}),
        "the entry is taken back":
            lambda: _save(app, edited.entry, content="New.",
                          base_content="New.", privacy_level="private"),
        "the entry is public":
            lambda: _save(app, edited.entry, content="New.",
                          base_content="New.", privacy_level="public"),
        "no AI": lambda: _save(app, edited.entry, **now, ai_usage="none"),
        "AI may train":
            lambda: _save(app, edited.entry, **now, ai_usage="train"),
        "no AI for the reply":
            lambda: _save(app, edited.below, **reply, ai_usage="none"),
    }
    if since == "a new reply":
        _reply(app, edited.entry, "Later.")
    else:
        done = changed[since]()
        assert done.status_code == 200, done.get_json()
    before = _everything()
    again = edited()
    if since in ("a name is taken off", "no AI for the reply"):
        # The Save asks for nothing that would set these back: a name taken
        # off since isn't named again (names_not_taken_off), and the reply
        # gets the entry's AI usage only when that changes.
        assert again.status_code == 200, again.get_json()
    else:
        assert again.status_code == 409, again.get_json()
        assert again.get_json()["code"] == "content_changed"
    assert _everything() == before


@pytest.mark.parametrize("since", ["the entry is shared", "the reply is public"])
def test_an_entry_taken_back_by_a_save_stays_so_at_the_second_press(
        app, edited, since):  # noqa: F811
    back = dict(content="Mine.", base_content="New.", privacy_level="private",
                ai_usage="none", apply_to_descendants=True)
    assert _save(app, edited.entry, **back).status_code == 200
    before = _everything()
    assert _save(app, edited.entry, **back).status_code == 200
    assert _everything() == before
    assert not _reads(app, "ben", edited.entry)
    # Opened again since, in another tab: that isn't undone either.
    if since == "the entry is shared":
        opened = _save(app, edited.entry, content="Mine.",
                       base_content="Mine.", circle_ids=[edited.close],
                       circle_usernames=[])
    else:
        opened = _save(app, edited.below, content="BELOW",
                       base_content="BELOW", privacy_level="public",
                       ai_usage="none")
    assert opened.status_code == 200, opened.get_json()
    before = _everything()
    again = _save(app, edited.entry, **back)
    # The entry's own settings are as the Save wants them in the second
    # case, so it carries nothing to the replies.
    assert again.status_code == (
        409 if since == "the entry is shared" else 200), again.get_json()
    assert _everything() == before


@pytest.mark.parametrize("more", [
    {"share_path": True}, {"circle_reads_only_thread": False},
    {"apply_to_descendants": True}])
def test_a_form_opened_on_an_older_text_opens_nothing_further(
        app, close, more):  # noqa: F811
    """Its text wasn't touched and the entry has a newer one (#799): the
    Save may take access away, not give more of it."""
    above = _private(app, "anna", "ABOVE")
    entry = _send(app, parent_id=above, circle_ids=[close], content="Old.",
                  circle_reads_only_thread=True)["id"]
    _reply(app, entry, "BELOW")
    stale = dict(content="Old.", base_content="Old.", circle_ids=[close],
                 circle_usernames=[])
    assert _save(app, entry, content="Newer.", base_content="Old."
                 ).status_code == 200
    before = _everything()
    refused = _save(app, entry, **stale, **more)
    assert refused.status_code == 409, refused.get_json()
    assert _everything() == before
    assert _save(app, entry, **stale, ai_usage="none").status_code == 200
    assert _db.session.get(Node, entry).get_content() == "Newer."
