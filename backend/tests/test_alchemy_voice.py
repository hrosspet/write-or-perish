"""Alchemical Mode (A.230) by Voice: a recording that names a walk starts a
meeting of it, also when it was interrupted and finished later, and is an
ordinary Voice thread when that walk cannot meet now."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from flask import g

from backend.extensions import db as _db
from backend.models import AlchemyPath, Draft, Node, User
from backend.tests.alchemy_garden import add_garden
from backend.tests.test_alchemy_routes import (  # noqa: F401 (fixtures)
    _begin, _id, app, queued, real_app,
)
from backend.tests.test_no_replies_for_none import (  # noqa: F401 (fixture)
    _user, _voice_draft, st,
)
from backend.utils import alchemy as al

SPOKEN = "I sat on the bench this morning and left the beds alone."


def _send(app, name, method, url, body=None):  # noqa: F811
    g.pop("_login_user", None)   # Flask-Login keeps the last one
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"], sess["_fresh"] = str(_id(name)), True
    out = client.open("/api" + url, method=method, json=body)
    _db.session.expire_all()
    return out


def _prompt_of(node):
    """(the prompt of the thread *node* is in, the walk it belongs to)."""
    while node.parent_id is not None:
        node = _db.session.get(Node, node.parent_id)
    return node.get_prompt_key(), al.meeting_path([node], node.user_id)[1]


# ── The routes ──────────────────────────────────────────────────────────

def test_the_walk_is_kept_from_the_start_of_the_recording(
        app, queued, monkeypatch):  # noqa: F811
    path = _begin(app)
    began = _send(app, "ben", "POST", "/drafts/streaming/init", {
        "label": "Voice", "ai_usage": "chat", "alchemy": path["id"]})
    assert began.status_code == 201, began.get_json()
    draft = Draft.query.one()
    assert draft.alchemy_path_id == path["id"]
    # Finished later, by a client that names none: the walk holds.
    import backend.tasks.streaming_transcription as module
    monkeypatch.setattr(module, "finalize_draft_streaming", MagicMock(
        delay=MagicMock(return_value=SimpleNamespace(id="t"))))
    done = _send(app, "ben", "POST",
                 f"/drafts/streaming/{draft.session_id}/finalize",
                 {"total_chunks": 1, "label": "Voice"})
    assert done.status_code == 202, done.get_json()
    draft = Draft.query.one()
    assert (draft.alchemy_path_id, draft.streaming_status) == (
        path["id"], "finalizing")


@pytest.mark.parametrize("body, kept", [
    ({"label": "Voice"}, None),
    ({"label": "Voice", "alchemy": "1"}, None),
    ({"label": "Voice", "alchemy": 2 ** 40}, None),
    ({"alchemy": 1}, None),   # a dictation belongs to no thread
    ({"label": "Voice", "alchemy": 1}, 1),
])
def test_what_names_a_walk(app, body, kept):  # noqa: F811
    assert _begin(app)["id"] == 1
    out = _send(app, "ben", "POST", "/drafts/streaming/init",
                {"ai_usage": "chat", **body})
    assert out.status_code == 201, out.get_json()
    assert Draft.query.one().alchemy_path_id == kept


def test_nobody_records_into_another_persons_walk(app):  # noqa: F811
    path = _begin(app)
    out = _send(app, "cleo", "POST", "/drafts/streaming/init", {
        "label": "Voice", "ai_usage": "chat", "alchemy": path["id"]})
    assert out.status_code == 201
    assert Draft.query.one().alchemy_path_id is None


@pytest.mark.parametrize("named_by", ["body", "recording", None])
def test_a_voice_turn_without_the_server_side_chain(
        app, queued, named_by):  # noqa: F811
    path = _begin(app)
    session_id = str(uuid.uuid4())
    draft = Draft(user_id=_id("ben"), session_id=session_id, label="Voice",
                  streaming_status="completed", ai_usage="chat",
                  alchemy_path_id=path["id"] if named_by == "recording"
                  else None)
    draft.set_content(SPOKEN)
    _db.session.add(draft)
    _db.session.commit()
    out = _send(app, "ben", "POST", "/voice/", {
        "content": SPOKEN, "session_id": session_id, "ai_usage": "chat",
        **({"alchemy": path["id"]} if named_by == "body" else {})})
    assert out.status_code == 202, out.get_json()
    said = _db.session.get(Node, out.get_json()["user_node_id"])
    key, walk = _prompt_of(said)
    assert key == ("alchemy" if named_by else "voice")
    assert (walk.id if walk else None) == (path["id"] if named_by else None)


# ── The server-side chain ───────────────────────────────────────────────

@pytest.fixture
def walk(st):  # noqa: F811
    st.flask_app.config.update(ALCHEMY_V1=True, ALCHEMY_FOR_ALL=True)
    user = _user(default_ai_usage="chat")
    path = al.start_path(user, add_garden())
    _db.session.commit()
    return path


def _finalize(st, path_id, user_id, model="gpt-5", written=None):  # noqa: F811
    user = _db.session.get(User, user_id)
    draft = _voice_draft(user, "sess", "chat", text=SPOKEN)
    draft.alchemy_path_id = path_id
    if written:
        draft.set_content(written)
    _db.session.commit()
    out = st.finalize_draft_streaming(
        MagicMock(), "sess", 1, label="Voice", user_id=user_id,
        parent_id=None, model=model)
    assert out["status"] == "completed"
    _db.session.expire_all()
    draft = Draft.query.filter_by(session_id="sess").one()
    return _db.session.get(Node, draft.llm_node_id)


def test_the_recording_becomes_a_meeting(st, walk):  # noqa: F811
    path_id = walk.id
    reply = _finalize(st, path_id, walk.user_id)
    key, path = _prompt_of(reply)
    assert (key, path.id) == ("alchemy", path_id)
    said = _db.session.get(Node, reply.parent_id)
    assert said.get_content() == SPOKEN
    meetings = al.path_payload(path)["meetings"]
    assert [m["node_id"] for m in meetings] == [said.id]
    assert Node.query.count() == 3


def test_the_warm_is_sent_for_the_meeting(st, walk):  # noqa: F811
    reply = _finalize(st, walk.id, walk.user_id, model="claude-test",
                      written="so " * 300)
    warm = st._fake_llm.prewarm_anthropic_cache.delay.call_args.args
    entry = _db.session.get(Node, warm[0])
    assert entry.get_prompt_key() == "alchemy"
    # The same thread: one first entry, not two.
    said = _db.session.get(Node, reply.parent_id)
    assert said.parent_id == entry.id and Node.query.count() == 3


@pytest.mark.parametrize("why", ["ended", "gone", "closed"])
def test_a_walk_that_cannot_meet_loses_no_recording(
        st, walk, why):  # noqa: F811
    path_id, user_id = walk.id, walk.user_id
    if why == "ended":
        al.set_state(walk, "ended")
    elif why == "gone":
        al.delete_path(AlchemyPath.query.one())
    else:
        st.flask_app.config["ALCHEMY_V1"] = False
    _db.session.commit()
    reply = _finalize(st, path_id, user_id)
    assert _prompt_of(reply)[0] == "voice"
    assert _db.session.get(Node, reply.parent_id).get_content() == SPOKEN
