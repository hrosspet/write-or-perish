"""One way to speak (docs/LIVE-CALL.md): what Stop does with a live
conversation, the recording that runs along with it, and what goes on with
its entry when live is over before Stop."""
import sys
import types
from datetime import datetime, timedelta

import pytest

from backend.tests.test_live_call_routes import (  # noqa: F401 (fixtures)
    _client, _mine, _node, _prompt_root, _reply, _said, _start, _turn, _user,
    _written, alice, app, call_app, task_mod,
)
from backend.extensions import db as _db
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.utils import audio_storage, call_recording, live_call
from backend.utils.live_call_turns import call_of_reply, words_of_recording

SESSION = "a" * 16


@pytest.fixture
def later(call_app, monkeypatch, tmp_path):  # noqa: F811
    """What is queued to be done after Stop, and the folder of sounds."""
    from unittest.mock import MagicMock
    task = MagicMock()
    monkeypatch.setitem(sys.modules, "backend.tasks.call_recording",
                        types.SimpleNamespace(keep_call_recording=task))
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path)
    return task.apply_async


def _running(user, chunks=3, parent=None, session=SESSION):
    """A recording that runs along, with *chunks* of 15 seconds."""
    draft = Draft(user_id=user.id, session_id=session, label="Voice",
                  streaming_status="recording", ai_usage="chat",
                  parent_id=parent.id if parent else None,
                  streaming_mime_type="audio/webm")
    draft.set_content("")
    _db.session.add(draft)
    folder = call_recording.session_folder(draft)
    folder.mkdir(parents=True)
    for i in range(chunks):
        _db.session.add(NodeTranscriptChunk(
            session_id=session, chunk_index=i, status="stored"))
        (folder / f"chunk_{i:04d}.webm").write_bytes(b"sound %d" % i)
    _db.session.commit()
    return draft


def _task(task_mod):  # noqa: F811
    """How the last reply's task was queued: (args, kwargs)."""
    call = task_mod.generate_llm_response.apply_async.call_args.kwargs
    return call["args"], call["kwargs"]


class TestFinal:
    def test_is_the_usual_voice_reply(self, call_app, alice, task_mod):  # noqa
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Add milk to my list.",
                             final=True)
        assert call_of_reply(reply) is None
        # The page's request for its speech waits for the reply's own.
        assert reply.tts_task_status == "pending"
        args, kwargs = _task(task_mod)
        assert args[:2] == (entry.id, reply.id)
        assert kwargs == {"source_mode": "voice"}

    def test_replaces_the_answer_nobody_heard(self, call_app, alice):  # noqa
        call = _start(call_app, alice)
        entry, early = _said(call_app, alice, call, "I was at the")
        again, reply = _said(call_app, alice, call, "I was at the river.",
                             replaces=entry.id, final=True)
        assert again.id == entry.id
        assert again.get_content() == "I was at the river."
        assert _db.session.get(Node, early.id).deleted_at is not None
        assert reply.id != early.id and reply.deleted_at is None

    def test_goes_on_with_a_turn_still_on_its_way(self, call_app, alice):  # noqa
        """The page pressed Stop before it saw the turn's answer: it names
        the turn by its key."""
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I was at the", key="k1")
        again, reply = _said(call_app, alice, call, "I was at the river.",
                             after="k1", final=True)
        assert again.id == entry.id and call_of_reply(reply) is None
        # A turn that comes in later starts no reply beside it.
        late = _turn(call_app, alice, call, "I was at the river. And",
                     key="k2")
        assert late.get_json()["code"] == "call_over"

    def test_asked_twice_is_one_reply(self, call_app, alice):  # noqa: F811
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Good night.", final=True,
                         key="k1")
        _, again = _said(call_app, alice, call, "Good night.", final=True,
                         key="k1")
        assert again.id == reply.id

    def test_there_is_one_final_turn(self, call_app, alice, task_mod):  # noqa
        """A client that goes on sending final turns gets no more replies."""
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Good night.",
                             final=True, key="k1")
        started = task_mod.generate_llm_response.apply_async.call_count
        for more in ({"key": "k2"}, {}, {"key": "k3", "replaces": entry.id},
                     {"key": "k4", "after": "k1"},
                     {"key": "k5", "promised": True, "parent_id": reply.id}):
            refused = _turn(call_app, alice, call, "And one more.",
                            final=True, **more)
            assert refused.get_json()["code"] == "call_over", more
        assert _turn(call_app, alice, call, "Good night.", final=True,
                     key="k1").get_json()["reply_id"] == reply.id
        assert len(_mine(alice)) == 1
        assert (task_mod.generate_llm_response.apply_async.call_count
                == started)

    def test_a_recordings_words_start_no_reply_after_it(
            self, call_app, alice):  # noqa: F811
        """The live words were not usable: the entry's own recording comes,
        but Stop was answered meanwhile."""
        from backend.routes import call as routes
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "Good night.", key="k0")
        parsed = live_call.read_call(call["call_id"], alice.id)
        live_call.CallState(parsed).put(final="k1")
        entry.set_content("Good night, Loore.")
        entry.transcription_status = "completed"
        Node.query.filter_by(parent_id=entry.id).update(
            {"deleted_at": datetime.utcnow()})
        _db.session.commit()
        import time
        with call_app.test_request_context(
                "/", method="POST", data={"call_id": call["call_id"]}):
            from flask_login import login_user
            login_user(alice)
            body, status = routes._with_transcript(
                parsed, entry.id, time.monotonic() + 1)
        assert status == 200 and body.get_json()["reply_id"] is None

    def test_without_words_there_is_nothing(self, call_app, alice):  # noqa
        call = _start(call_app, alice)
        assert _turn(call_app, alice, call, " ", final=True
                     ).status_code == 400

    def test_a_promised_change_without_new_words(
            self, call_app, alice, task_mod):  # noqa: F811
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Add milk to my list.")
        _written(reply, "I'll prepare it when you press Stop.")
        response = _turn(call_app, alice, call, "", final=True, promised=True,
                         parent_id=reply.id, key="k1")
        body = response.get_json()
        assert response.status_code == 200 and body["entry_id"] is None
        change = _db.session.get(Node, body["reply_id"])
        assert change.parent_id == reply.id and call_of_reply(change) is None
        args, kwargs = _task(task_mod)
        assert args[:2] == (reply.id, change.id)
        assert kwargs == {"source_mode": "voice", "promised": True}
        again = _turn(call_app, alice, call, "", final=True, promised=True,
                      parent_id=reply.id, key="k1").get_json()
        assert again["reply_id"] == change.id

    def test_a_promise_under_another_accounts_node(
            self, call_app, alice):  # noqa: F811
        bob = _user("bob")
        theirs = _node(bob, privacy_level="public")
        _db.session.commit()
        call = _start(call_app, alice)
        assert _turn(call_app, alice, call, "", final=True, promised=True,
                     parent_id=theirs.id).status_code == 404

    def test_the_glean_card(self, call_app, alice, monkeypatch):  # noqa
        from backend.utils import glean
        monkeypatch.setattr(glean, "glean_enabled", lambda user: True)
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "What is new?",
                         entry="glean")
        assert _db.session.get(Node, entry.parent_id).started_from == "glean"
        assert entry.started_from.startswith(live_call.ENTRY_MARK)


class TestTheSecretIsUsedAgain:
    def test_no_second_one(self, call_app, alice):  # noqa: F811
        _start(call_app, alice)
        response = _client(call_app, alice).post(
            "/api/call/start", json={"have_secret": True})
        assert response.status_code == 200
        assert response.get_json()["transcription"] is None
        assert response.get_json()["call_id"]
        assert len(call_app.sent) == 1


class TestTheRecordingThatRunsAlong:
    def test_belongs_to_the_newest_entry(self, call_app, alice, later):  # noqa
        _running(alice)
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "Hello.", session=SESSION)
        assert live_call.linked_entry(SESSION, alice.id)[1] == entry.id
        assert live_call.linked_entry(SESSION, alice.id + 1) is None

    def test_only_the_one_that_began_with_the_call(
            self, call_app, alice, later):  # noqa: F811
        """A recording made later is not said to be part of an earlier
        conversation, nor of a second one."""
        first = _running(alice)
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "Hello.", session=SESSION)
        other = "c" * 16
        _running(alice, session=other)
        _said(call_app, alice, call, "Hello again.", session=other,
              replaces=entry.id)
        assert live_call.linked_entry(other, alice.id) is None
        # Another call does not take the first one's recording.
        second = _start(call_app, alice)
        _said(call_app, alice, second, "Hello.", session=SESSION)
        assert live_call.linked_entry(SESSION, alice.id)[1] == entry.id
        # One that began minutes before or after its call has none.
        third = _start(call_app, alice)
        late = _running(alice, session="d" * 16)
        late.created_at = datetime.utcnow() + timedelta(minutes=5)
        _db.session.commit()
        _said(call_app, alice, third, "Hello.", session="d" * 16)
        assert live_call.linked_entry("d" * 16, alice.id) is None
        assert first.streaming_status == "recording"

    def test_what_was_answered_is_let_go_of(self, call_app, alice, later):  # noqa
        draft = _running(alice)
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Hello.", session=SESSION)
        _written(reply, "Hello, Alice.")
        response = _client(call_app, alice).post("/api/call/recording", json={
            "call_id": call["call_id"], "session": SESSION, "before": 2,
            "entry_id": entry.id, "parent_id": reply.id})
        assert response.get_json() == {"parent_id": reply.id}
        folder = call_recording.session_folder(draft)
        assert [f.name for f in folder.iterdir()] == ["chunk_0002.webm"]
        rows = NodeTranscriptChunk.query.order_by("chunk_index").all()
        assert [(r.status, r.error) for r in rows] == [
            ("completed", "answered_live")] * 2 + [("stored", None)]
        assert draft.parent_id == reply.id
        assert live_call.linked_entry(SESSION, alice.id)[1] is None

    def test_the_next_entry_keeps_it(self, call_app, alice, later):  # noqa
        """The next turn was sent before the last one's sound arrived."""
        _running(alice)
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Hello.", session=SESSION)
        _written(reply, "Hello.")
        after, _ = _said(call_app, alice, call, "And then", session=SESSION,
                         parent_id=reply.id)
        _client(call_app, alice).post("/api/call/recording", json={
            "call_id": call["call_id"], "session": SESSION, "before": 1,
            "entry_id": entry.id, "parent_id": reply.id})
        assert live_call.linked_entry(SESSION, alice.id)[1] == after.id

    def test_another_accounts_recording(self, call_app, alice, later):  # noqa
        bob = _user("bob")
        _db.session.commit()
        _running(bob)
        call = _start(call_app, alice)
        response = _client(call_app, alice).post("/api/call/recording", json={
            "call_id": call["call_id"], "session": SESSION, "before": 2,
            "entry_id": None, "parent_id": None})
        assert response.status_code == 404
        assert all(r.status == "stored" for r in NodeTranscriptChunk.query)

    def test_is_over_with_the_answer_to_stop(
            self, call_app, alice, later):  # noqa: F811
        draft = _running(alice)
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Good night.",
                             session=SESSION, final=True)
        assert draft.streaming_status == "completed"
        assert draft.llm_node_id == reply.id
        assert later.call_args.kwargs["args"] == (SESSION, entry.id)

    def test_leaving_with_words_unsent_leaves_it(
            self, call_app, alice, later):  # noqa: F811
        """The page is closed in the middle of a sentence: the recording has
        all of it, and the Voice page offers to go on with it."""
        draft = _running(alice)
        call = _start(call_app, alice)
        response = _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "I was at the", "seconds": 2,
            "session": SESSION})
        assert response.get_json() == {"entry_id": None, "recording": True}
        assert not _mine(alice) and draft.streaming_status == "recording"

    def test_leaving_before_any_sound_arrived(
            self, call_app, alice, later):  # noqa: F811
        _running(alice, chunks=0)
        call = _start(call_app, alice)
        entry_id = _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "I was at the", "seconds": 2,
            "session": SESSION}).get_json()["entry_id"]
        assert _db.session.get(Node, entry_id).get_content() == "I was at the"
        assert live_call.linked_entry(SESSION, alice.id)[1] == entry_id

    def test_leaving_when_all_is_said(self, call_app, alice, later):  # noqa
        draft = _running(alice)
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Hello.", session=SESSION)
        _written(reply, "Hello.")
        _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "", "session": SESSION})
        assert draft.streaming_status == "completed"
        assert draft.llm_node_id == reply.id
        assert later.call_args.kwargs["args"] == (SESSION, entry.id)

    def test_leaving_with_nothing_said_at_all(
            self, call_app, alice, later):  # noqa: F811
        _running(alice)
        call = _start(call_app, alice)
        _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "", "session": SESSION})
        assert not Draft.query.count() and not NodeTranscriptChunk.query.count()


class TestTheRecordingGoesOn:
    """words_of_recording: what a finalized recording does with its entry."""
    def _entry(self, app, user, text):  # noqa: F811
        _running(user)
        call = _start(app, user)
        entry, reply = _said(app, user, call, text, session=SESSION)
        return entry, reply

    def test_everything_was_answered(self, call_app, alice, later):  # noqa
        entry, reply = self._entry(call_app, alice, "I was at the river.")
        _written(reply, "How was it?")
        assert words_of_recording(SESSION, "I was at the river.", alice) == (
            entry, reply.id)
        assert words_of_recording(SESSION, "", alice) == (entry, reply.id)

    def test_a_finished_answer_stays(self, call_app, alice, later):  # noqa
        """The page crashed as they went on after it."""
        entry, reply = self._entry(call_app, alice, "I was at the river.")
        _written(reply, "How was it?")
        new, answered = words_of_recording(
            SESSION, "I was at the river. It was cold.", alice)
        assert answered is None and new.parent_id == reply.id
        assert new.get_content() == "It was cold."
        assert _db.session.get(Node, reply.id).deleted_at is None

    def test_once(self, call_app, alice, later):  # noqa: F811
        """Its Stop is the call's: no live turn after it, and no second
        recording of it."""
        call = _start(call_app, alice)
        _running(alice)
        entry, _ = _said(call_app, alice, call, "Hello.", session=SESSION)
        assert live_call.take_rest(SESSION, alice.id)[1] == entry.id
        assert _turn(call_app, alice, call, "And").get_json()[
            "code"] == "call_over"
        assert _turn(call_app, alice, call, "And", final=True, key="k9"
                     ).get_json()["code"] == "call_over"
        assert live_call.take_rest(SESSION, alice.id)[1] == entry.id

    def test_none_after_the_answer_to_stop(
            self, call_app, alice, later):  # noqa: F811
        call = _start(call_app, alice)
        _running(alice)
        _said(call_app, alice, call, "Hello.", session=SESSION)
        # A client that keeps the recording for itself.
        _said(call_app, alice, call, "Good night.", final=True, key="k1")
        assert live_call.take_rest(SESSION, alice.id) is None

    def test_more_was_said(self, call_app, alice, later):  # noqa: F811
        entry, reply = self._entry(call_app, alice, "I was at the river.")
        again, answered = words_of_recording(
            SESSION, "I was at the river. It was cold.", alice)
        _db.session.commit()
        assert again.id == entry.id and answered is None
        assert "It was cold." in again.get_content()
        assert _db.session.get(Node, reply.id).deleted_at is not None

    def test_no_entry_yet(self, call_app, alice, later):  # noqa: F811
        assert words_of_recording("e" * 16, "Hello.", alice) is None
        entry, _ = self._entry(call_app, alice, "Hello.")
        entry.deleted_at = datetime.utcnow()
        _db.session.commit()
        assert words_of_recording(SESSION, "Hello.", alice) is None
