"""What Loore changed by itself, line by line, under the reply that
announces it (A.242, LOORE_CHANGES_V1): the lines as they stand in the page
now, and what the person does with one of them.

The routes run on a small test app; the later turn that is told of it runs
the real task body through test_artifact_write_replay's thread.
"""
import json
from datetime import datetime

import pytest
from flask import Flask, g

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app as task_app, _resp, _ScriptedProvider,
)
from backend.tests.test_artifact_write_replay import (
    TWO_DOGS, V2_ANSWER, _thread, _turn,
)
from backend.extensions import db as _db
from backend.models import Node, User, UserArtifact
from backend.utils import loore_changes
from backend.utils.loore_changes import _place_in, changes_between

PAGE = "# Endorsed\n\n- Saying no more often\n\n# Noticed\n- Cooks for all"
LINE = "  - 2026-12-28: Ola asked for the van again"
WRITTEN = PAGE.replace("often\n", "often\n" + LINE + "\n")


@pytest.fixture
def app():
    from flask_login import LoginManager
    from backend.routes.loore_changes import loore_changes_bp
    from backend.routes.nodes import nodes_bp
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="test",
        TESTING=True, LOORE_CHANGES_V1=True, DEFAULT_LLM_MODEL="gpt-5",
        SUPPORTED_MODELS={"gpt-5": {"provider": "openai",
                                    "api_model": "gpt-5"}})
    _db.init_app(app)
    LoginManager(app).user_loader(lambda i: _db.session.get(User, int(i)))
    app.register_blueprint(loore_changes_bp, url_prefix="/api/loore-changes")
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


def _client(app, user):
    g.pop("_login_user", None)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"], sess["_fresh"] = str(user.id), True
    return client


def _version(user, text, kind="intentions", by="gpt-5", **fields):
    row = UserArtifact(user_id=user.id, kind=kind, title=kind.title(),
                       generated_by=by, **fields)
    row.set_content(text)
    _db.session.add(row)
    _db.session.flush()
    return row


def _write(version, previous, **fields):
    return {"name": "update_artifact", "status": "success",
            "kind": version.kind, "artifact_id": version.id,
            "previous_artifact_id": previous.id if previous else None,
            "created": previous is None, **fields}


def _reply(ines, *writes, parent=None):
    bot = User.query.filter_by(username="gpt-5").first()
    reply = Node(user_id=bot.id, human_owner_id=ines.id, node_type="llm",
                 llm_model="gpt-5", llm_task_status="completed",
                 parent_id=parent.id if parent else None,
                 privacy_level="private", ai_usage="chat")
    reply.set_content("Adding a line to your intentions.")
    reply.tool_calls_meta = json.dumps(list(writes))
    _db.session.add(reply)
    _db.session.commit()
    return reply


@pytest.fixture
def ines(app):
    ines = User(username="ines", default_ai_usage="chat")
    _db.session.add_all([ines, User(username="gpt-5",
                                    twitter_id="llm-gpt-5")])
    _db.session.flush()
    return ines


@pytest.fixture
def reply(ines):
    v1 = _version(ines, PAGE, by="user")
    return _reply(ines, _write(_version(ines, WRITTEN), v1))


def _changes(app, user, reply):
    res = _client(app, user).get(f"/api/loore-changes/{reply.id}")
    assert res.status_code == 200, res.get_json()
    return res.get_json()["changes"]


def _act(app, user, reply, change, action, **body):
    return _client(app, user).post(
        f"/api/loore-changes/{reply.id}/{change['version_id']}"
        f"/{change['number']}", json={"action": action, **body})


def _page(user, kind="intentions"):
    _db.session.expire_all()
    return UserArtifact.latest_for(user.id, kind)


# ── The runs of changed lines ────────────────────────────────────────────

def test_a_new_line_is_one_change():
    [change] = changes_between(PAGE, WRITTEN)
    assert (change["type"], change["old"], change["new"]) == (
        "added", [], [LINE])


def test_kinds_of_change_and_blank_lines():
    runs = changes_between("a\nb\nc\nd\ne", "a\nB\nc\ne\n\nf")
    assert [r["type"] for r in runs] == ["replaced", "removed", "added"]
    assert changes_between("a\nb", "a\n\nb") == []
    assert [r["type"] for r in changes_between("", "a\nb")] == ["added"]


def test_a_new_page_is_one_change_without_its_title():
    [change] = changes_between("", "# Memory\n\n- one\n\n## More\n- two\n")
    assert change["new"] == ["- one", "", "## More", "- two"]
    assert _place_in(change, "# Memory\n\n- one\n\n## More\n- two\n",
                     "# Memory\n\n- one\n\n## More\n- two\n") == (2, 6)
    [change] = changes_between("", "# Memory")
    assert change["new"] == ["# Memory"]
    [change] = changes_between("", "## Plan\n- one")
    assert change["new"] == ["## Plan", "- one"]


def test_a_new_heading_goes_with_the_lines_under_it():
    old = "# Notes\n\n- one\n"
    new = "# Notes\n\n- one\n\n## Trips\n\n- two\n"
    [change] = changes_between(old, new)
    assert change["type"] == "added"
    assert [x for x in change["new"] if x] == ["## Trips", "- two"]
    first, end = _place_in(change, new, new)
    assert new.split("\n")[first:end] == change["new"]


@pytest.mark.parametrize("now, place", [
    (WRITTEN, (3, 4)),
    ("- a new first line\n" + WRITTEN, (4, 5)),
    (WRITTEN + "\n- and a last one", (3, 4)),
    (PAGE, None),
    (WRITTEN.replace("the van", "the car"), None),
    (LINE + "\n" + PAGE, None),                   # under no heading now
    (PAGE + "\n" + LINE, None),                   # under another one
    (WRITTEN + "\n" + LINE, (3, 4)),              # and once more elsewhere
    ("# Noticed\n- Cooks for all\n\n# Endorsed\n\n"
     "- Saying no more often\n" + LINE, (6, 7)),  # the parts changed places
    (WRITTEN.replace("# Endorsed", "# Mine"), None),
])
def test_where_a_line_stands_now(now, place):
    [change] = changes_between(PAGE, WRITTEN)
    assert _place_in(change, WRITTEN, now) == place


TWO_RESTS = ("# Intentions\n\n## Today\n- Write\n- Rest\n\n"
             "## This week\n- Rest\n- Walk")
ONE_REST = TWO_RESTS.replace("- Write\n- Rest", "- Write")


@pytest.mark.parametrize("old, written, now, place", [
    # Loore's line under Today, the person's own under This week.
    (ONE_REST, TWO_RESTS, TWO_RESTS + "\n- Swim", (4, 5)),
    (ONE_REST, TWO_RESTS, ONE_REST, None),
    (ONE_REST, TWO_RESTS, TWO_RESTS.replace("week\n- Rest", "week"),
     (4, 5)),
    # The person took Loore's out and wrote the same one elsewhere.
    ("## Today\n## Week\n- Walk", "## Today\n- Rest\n## Week\n- Walk",
     "## Today\n## Week\n- Rest\n- Walk", None),
    ("**Today**\n**Week**\n- Walk", "**Today**\n- Rest\n**Week**\n- Walk",
     "**Today**\n**Week**\n- Rest\n- Walk", None),
    ("- a\n- b\n- c\n- d", "- a\n- Rest\n- b\n- c\n- d",
     "- a\n- b\n- c\n- Rest\n- d", None),
    # Two in one list, one of them gone: which one can't be told.
    ("- Rest\n- a\n- b", "- Rest\n- a\n- Rest\n- b", "- a\n- Rest\n- b",
     None),
    # Two parts of one name, one of them gone.
    ("# A\n- a\n# A\n- b", "# A\n- a\n- Rest\n# A\n- b",
     "# A\n- a\n- Rest", None),
    # A removed line: back by hand, there or elsewhere; else its old place.
    ("- a\n- b\n- c", "- a\n- c", "- a\n- b\n- c", None),
    ("- a\n- b\n- c", "- a\n- c", "- a\n- c\n- b", None),
    ("- a\n- b\n- c", "- a\n- c", "- a\n- c\n- d", (1, 1)),
    ("- a\n- b\n- c", "- a\n- C", "- a\n- b\n- C", None),
    # A heading with its lines: not while the person's line stands under it.
    ("# A\n- a", "# A\n- a\n## T\n- t", "# A\n- a\n## T\n- t\n- mine",
     None),
    ("# A\n- a", "# A\n- a\n## T\n- t", "# A\n- a\n## T\n- t\n## U\n- u",
     (2, 4)),
    ("# A\n- a\n## T\n- t", "# A\n- a", "# A\n- a\n- mine", None),
])
def test_a_line_with_the_same_words_is_not_taken_for_loores(
        old, written, now, place):
    change = changes_between(old, written)[0]
    assert _place_in(change, written, now) == place


# ── The routes ───────────────────────────────────────────────────────────

def test_off_there_is_nothing(app, ines, reply):
    app.config["LOORE_CHANGES_V1"] = False
    c = _client(app, ines)
    assert c.get(f"/api/loore-changes/{reply.id}").status_code == 404
    assert c.post(f"/api/loore-changes/{reply.id}/1/0",
                  json={"action": "take_out"}).status_code == 404
    assert "loore_changes" not in c.get(f"/api/nodes/{reply.id}").get_json()


def test_the_thread_names_the_replies_and_the_change_comes_on_its_own(
        app, ines, reply):
    entry = Node(user_id=ines.id, human_owner_id=ines.id, node_type="user",
                 parent_id=reply.id, privacy_level="private",
                 ai_usage="chat")
    entry.set_content("Thanks.")
    _db.session.add(entry)
    _db.session.commit()
    data = _client(app, ines).get(f"/api/nodes/{entry.id}").get_json()
    assert data["loore_changes"] == [reply.id]
    assert "the van" not in json.dumps(data)

    [change] = _changes(app, ines, reply)
    assert change["lines"] == [LINE] and change["old_lines"] == []
    assert (change["type"], change["state"]) == ("added", "stands")
    assert (change["kind"], change["title"]) == ("intentions", "Intentions")
    assert change["private"] is True


def test_only_the_replys_owner(app, ines, reply):
    reply.privacy_level = "public"
    other = User(username="otto", default_ai_usage="chat", is_admin=True)
    _db.session.add(other)
    _db.session.commit()
    c = _client(app, other)
    assert c.get(f"/api/nodes/{reply.id}").get_json()["loore_changes"] == []
    assert c.get(f"/api/loore-changes/{reply.id}").status_code == 404
    [change] = _changes(app, ines, reply)
    assert _act(app, other, reply, change, "take_out").status_code == 404
    assert _page(ines).get_content() == WRITTEN


def test_take_it_out_leaves_everything_else_and_can_be_undone(
        app, ines, reply):
    later = WRITTEN.replace("- Cooks for all", "- Cooks for all\n- Swims")
    _version(ines, later, by="user")
    _db.session.commit()
    [change] = _changes(app, ines, reply)
    res = _act(app, ines, reply, change, "take_out")
    assert res.status_code == 200, res.get_json()
    page = _page(ines)
    assert page.get_content() == PAGE + "\n- Swims"
    assert (page.generated_by, page.ai_usage) == ("user", "chat")
    [now] = res.get_json()["changes"]
    assert (now["state"], now["can_undo"]) == ("taken_out", True)

    # Pressed twice (another tab, a retry): nothing happens again.
    assert _act(app, ines, reply, change, "take_out").status_code == 409
    assert _page(ines).id == page.id

    [back] = _act(app, ines, reply, change, "undo").get_json()["changes"]
    assert back["state"] == "stands"
    assert _page(ines).get_content() == later


def test_the_persons_same_line_elsewhere_stays(app, ines):
    v1 = _version(ines, ONE_REST, by="user")
    reply = _reply(ines, _write(_version(ines, TWO_RESTS), v1))
    [change] = _changes(app, ines, reply)
    assert change["state"] == "stands"
    assert _act(app, ines, reply, change, "take_out").status_code == 200
    assert _page(ines).get_content() == ONE_REST
    assert _act(app, ines, reply, change, "take_out").status_code == 409
    assert _act(app, ines, reply, change, "change",
                text="- Nap").status_code == 409
    assert _page(ines).get_content() == ONE_REST


def test_taken_out_or_put_back_by_hand_is_not_offered(app, ines):
    v1 = _version(ines, ONE_REST, by="user")
    reply = _reply(ines, _write(_version(ines, TWO_RESTS), v1))
    m1 = _version(ines, "- a\n- b\n- c", kind="memory", by="user")
    other = _reply(ines, _write(_version(ines, "- a\n- c", kind="memory"),
                                m1))
    for text, kind in ((ONE_REST, "intentions"), ("- a\n- b\n- c", "memory")):
        _version(ines, text, kind=kind, by="user")
    _db.session.commit()
    for node, kind, text in ((reply, "intentions", ONE_REST),
                             (other, "memory", "- a\n- b\n- c")):
        [change] = _changes(app, ines, node)
        assert change["state"] == "gone"
        res = _act(app, ines, node, change, "take_out")
        assert res.status_code == 409
        assert res.get_json()["error"] == "Nothing was changed now."
        assert _page(ines, kind).get_content() == text


def test_put_back_twice_is_once(app, ines):
    v1 = _version(ines, "- a\n- b\n- c", by="user")
    reply = _reply(ines, _write(_version(ines, "- a\n- c"), v1))
    [change] = _changes(app, ines, reply)
    assert [_act(app, ines, reply, change, "take_out").status_code
            for _ in range(2)] == [200, 409]
    assert _page(ines).get_content() == "- a\n- b\n- c"


def test_what_another_request_has_done_is_read_under_the_lock(
        app, ines, reply, monkeypatch):
    """The second of two presses at once read the reply before the first
    was saved."""
    [change] = _changes(app, ines, reply)
    lock = loore_changes._locked_latest

    def after_the_other(user_id, kind):
        _db.session.execute(_db.text(
            "UPDATE node SET tool_calls_meta = :meta WHERE id = :id"),
            {"id": reply.id, "meta": json.dumps([{
                **json.loads(reply.tool_calls_meta)[0],
                "person": {"0": {"action": "taken_out",
                                 "artifact_id": 1, "from": 1}}}])})
        return lock(user_id, kind)

    monkeypatch.setattr(loore_changes, "_locked_latest", after_the_other)
    with pytest.raises(loore_changes.ChangedSince):
        loore_changes.act(reply, ines, change["version_id"], 0, "take_out")


def test_the_persons_own_edit_of_the_line_wins(app, ines, reply):
    [change] = _changes(app, ines, reply)
    mine = WRITTEN.replace("the van again", "the van, and I said no")
    _version(ines, mine, by="user")
    _db.session.commit()
    res = _act(app, ines, reply, change, "take_out")
    assert res.status_code == 409
    assert res.get_json()["code"] == "content_changed"
    assert [c["state"] for c in res.get_json()["changes"]] == ["gone"]
    assert _page(ines).get_content() == mine


def test_change_puts_the_persons_words_in_place(app, ines, reply):
    [change] = _changes(app, ines, reply)
    assert _act(app, ines, reply, change, "change",
                text="  ").status_code == 400
    words = "  - 2026-12-28: somebody asked for the van"
    [now] = _act(app, ines, reply, change, "change",
                 text=words).get_json()["changes"]
    assert (now["state"], now["lines"], now["can_undo"]) == (
        "changed", [words], True)
    assert _page(ines).get_content() == WRITTEN.replace(LINE, words)
    # After a tick in place there is something newer than what Undo knows.
    page = _page(ines)
    page.updated_at = datetime.utcnow()
    _db.session.commit()
    assert _changes(app, ines, reply)[0]["can_undo"] is False
    assert _act(app, ines, reply, change, "undo").status_code == 409


def test_paragraphs_stay_paragraphs(app, ines):
    v1 = _version(ines, "Para one.", by="user")
    v2 = _version(ines, "Para one.\n\nPara two.\n\nPara three.\n")
    reply = _reply(ines, _write(v2, v1))
    [change] = _changes(app, ines, reply)
    # As it stands in the page, without the blank lines around it.
    assert change["lines"] == ["Para two.", "", "Para three."]
    [now] = _act(app, ines, reply, change, "change",
                 text="Para 2.\n\nPara three.").get_json()["changes"]
    assert now["state"] == "changed"
    assert _page(ines).get_content() == \
        "Para one.\n\nPara 2.\n\nPara three.\n"
    _act(app, ines, reply, change, "undo")
    _act(app, ines, reply, change, "take_out")
    assert _page(ines).get_content() == "Para one."


@pytest.mark.parametrize("latest, account, expected", [
    ("train", "chat", "chat"), ("chat", "train", "chat"),
    ("none", "train", "none"), ("chat", "none", "none"),
    ("train", "train", "train"),
])
@pytest.mark.parametrize("old, new, action", [
    ("- a", "- a\n- b", "take_out"),       # Take it out
    ("- a", "- a\n- b", "change"),         # Change
    ("- a\n- b", "- a", "take_out"),       # Put it back
])
def test_the_lower_of_the_pages_and_the_accounts_ai_usage(
        app, ines, old, new, action, latest, account, expected):
    """And Undo: the version it saves is no higher either."""
    ines.default_ai_usage = account
    v1 = _version(ines, old, by="user", ai_usage="train")
    reply = _reply(ines, _write(_version(ines, new, ai_usage="train"), v1))
    _version(ines, new + "\n- mine", by="user", ai_usage=latest)
    _db.session.commit()
    [change] = _changes(app, ines, reply)
    assert _act(app, ines, reply, change, action,
                text="- B").status_code == 200
    assert _page(ines).ai_usage == expected
    assert _act(app, ines, reply, change, "undo").status_code == 200
    assert _page(ines).ai_usage == expected


def test_undo_after_the_account_went_from_train_to_chat(app, ines):
    ines.default_ai_usage = "train"
    v1 = _version(ines, "- a", by="user", ai_usage="train")
    reply = _reply(ines, _write(
        _version(ines, "- a\n- b", ai_usage="train"), v1))
    [change] = _changes(app, ines, reply)
    _act(app, ines, reply, change, "take_out")
    assert _page(ines).ai_usage == "train"
    ines.default_ai_usage = "chat"
    _db.session.commit()
    assert _act(app, ines, reply, change, "undo").status_code == 200
    assert _page(ines).ai_usage == "chat"


def test_lines_come_back_with_the_ai_usage_they_had(app, ines):
    v1 = _version(ines, "- a\n- b", by="user", ai_usage="none")
    reply = _reply(ines, _write(_version(ines, "- a"), v1))
    [change] = _changes(app, ines, reply)
    _act(app, ines, reply, change, "take_out")
    assert _page(ines).ai_usage == "none"


def test_replaced_and_removed_lines_come_back(app, ines):
    v1 = _version(ines, "- tea\n- no sugar\n- likes rain", kind="memory",
                  by="user")
    v2 = _version(ines, "- green tea\n- no sugar", kind="memory")
    reply = _reply(ines, _write(v2, v1))
    replaced, removed = _changes(app, ines, reply)
    assert (replaced["type"], replaced["old_lines"]) == (
        "replaced", ["- tea"])
    assert (removed["type"], removed["old_lines"]) == (
        "removed", ["- likes rain"])
    _act(app, ines, reply, removed, "take_out")
    assert _page(ines, "memory").get_content() == \
        "- green tea\n- no sugar\n- likes rain"
    _act(app, ines, reply, replaced, "take_out")
    assert _page(ines, "memory").get_content() == v1.get_content()
    states = [(c["state"], c.get("can_undo"))
              for c in _changes(app, ines, reply)]
    assert states == [("taken_out", True), ("taken_out", False)]


def test_a_new_page_and_several_writes_of_one_reply(app, ines):
    m1 = _version(ines, "- keeps bees", kind="memory")
    s1 = _version(ines, "left off at the van", kind="scratchpad")
    m2 = _version(ines, "- keeps bees\n- two hives", kind="memory")
    reply = _reply(ines, _write(s1, None), _write(m1, None), _write(m2, m1))
    memory, notes = _changes(app, ines, reply)
    # One change per page, and the model's own notes after it.
    assert (memory["kind"], memory["lines"]) == (
        "memory", ["- keeps bees", "- two hives"])
    assert notes["kind"] == "scratchpad"
    _act(app, ines, reply, memory, "take_out")
    assert _page(ines, "memory").get_content() == ""


def test_what_is_not_shown(app, ines):
    v1 = _version(ines, "- a", kind="memory", by="user")
    v2 = _version(ines, "- a\n- b", kind="memory")
    digest = _version(ines, "topics", kind="external_digest")
    gone = _version(ines, "x", kind="trips", deleted_at=datetime.utcnow())
    reply = _reply(
        ines, _write(v2, v1, approval="approved"), _write(digest, None),
        _write(gone, None),
        {"name": "update_artifact", "status": "error", "error": "no"})
    assert _changes(app, ines, reply) == []
    reply.llm_task_status = "processing"
    _db.session.commit()
    assert _client(app, ines).get(
        f"/api/loore-changes/{reply.id}").status_code == 404


def test_a_reply_without_that_change(app, ines, reply):
    [change] = _changes(app, ines, reply)
    for wrong in ({"number": 7}, {"version_id": 999}):
        assert _act(app, ines, reply, {**change, **wrong},
                    "take_out").status_code == 404
    assert _act(app, ines, reply, change, "burn").status_code == 400


# ── Later turns are told ─────────────────────────────────────────────────

def _answers():
    return [block["content"] for m in _ScriptedProvider.calls[0]["raw"]
            for block in m["content"] if block.get("type") == "tool_result"]


def test_the_next_turn_is_told_and_then_reads_the_same_bytes(task_app):  # noqa: F811
    alice, system = _thread()
    interim, final = _turn(alice, system, "I got a second dog.", TWO_DOGS)
    assert interim.llm_task_status == "completed"
    task_app.config["LOORE_CHANGES_V1"] = True
    try:
        [change] = loore_changes.changes_of(interim, alice.id)
        assert (change["type"], change["lines"]) == (
            "replaced", ["- has two dogs"])
        loore_changes.act(interim, alice, change["version_id"],
                          change["number"], "take_out")
        _db.session.commit()
    finally:
        task_app.config.pop("LOORE_CHANGES_V1")
    _, second = _turn(alice, final, "Thanks.", [_resp("Sure.")])
    [answer] = _answers()
    assert answer.startswith(V2_ANSWER)
    assert ("The user then took these lines out:\n- has two dogs\n"
            "Leave it as the user wants it") in answer
    _turn(alice, second, "And now?", [_resp("Fine.")])
    assert _answers() == [answer]


def test_a_version_kept_away_from_ai_is_not_quoted(task_app):  # noqa: F811
    alice, system = _thread()
    interim, final = _turn(alice, system, "I got a second dog.", TWO_DOGS)
    [change] = loore_changes.changes_of(interim, alice.id)
    loore_changes.act(interim, alice, change["version_id"],
                      change["number"], "take_out")
    UserArtifact.get_live(change["version_id"]).ai_usage = "none"
    _db.session.commit()
    _turn(alice, final, "Thanks.", [_resp("Sure.")])
    [answer] = _answers()
    assert "The user then changed this page themselves." in answer
    assert "two dogs" not in answer
