"""The recording that ran along with a live conversation, when it is what
is left of it: the real Voice finalize puts its words into the entry they
were said in, and the task after Stop keeps its sound
(utils/call_recording, tasks/call_recording)."""
import importlib
import itertools
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from backend.tests import live_call_redis
from backend.tests.test_no_replies_for_none import (  # noqa: F401 (fixture)
    st, _node, _prompt_root, _user,
)
from backend.extensions import db as _db
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.utils import audio_storage, call_recording, live_call

SESSION = "b" * 16


@pytest.fixture
def alice(st, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path)
    live_call_redis.install(monkeypatch)
    st.flask_app.config["SECRET_KEY"] = "test-secret"
    user = _user()
    _db.session.commit()
    return user


def _entry(user, text, status="completed"):
    """What they said in a call, and the call's answer: (call, entry,
    reply, parent)."""
    call, _ = live_call.new_call(user.id)
    root = _prompt_root(user)
    entry = _node(user, root, content=text)
    entry.started_from = live_call.call_mark(call)
    entry.created_at = datetime.utcnow()
    reply = Node(user_id=user.id, human_owner_id=user.id, node_type="llm",
                 parent_id=entry.id, llm_model="gpt-5",
                 llm_task_status=status, privacy_level="private",
                 ai_usage="chat", tool_calls_meta=json.dumps(
                     [{"name": live_call.CALL_MARKER, "call": call.id}]))
    reply.set_content("How was it?")
    _db.session.add(reply)
    _db.session.commit()
    assert live_call.call_of_reply(reply) == call.id
    return call, entry, reply, root


def _rest(user, texts, parent=None, let_go=0):
    """The recording that runs along: one completed chunk for each of *texts*
    after *let_go* chunks that were answered."""
    draft = Draft(user_id=user.id, session_id=SESSION, label="Voice",
                  parent_id=parent.id if parent else None,
                  streaming_status="recording", ai_usage="chat",
                  streaming_mime_type="audio/webm")
    draft.set_content("")
    _db.session.add(draft)
    for i in range(let_go + len(texts)):
        chunk = NodeTranscriptChunk(
            session_id=SESSION, chunk_index=i, status="completed",
            error=call_recording.LET_GO if i < let_go else None,
            completed_at=datetime.utcnow())
        chunk.set_text("answered" if i < let_go else texts[i - let_go])
        _db.session.add(chunk)
    _db.session.commit()
    return draft, let_go + len(texts)


def _finalize(st, user, total, parent, status="completed",  # noqa: F811
              **more):
    Draft.query.filter_by(session_id=SESSION).update(
        {"streaming_status": "finalizing"})
    _db.session.commit()
    task = MagicMock()
    result = st.finalize_draft_streaming(
        task, SESSION, total, label="Voice", user_id=user.id,
        parent_id=parent.id if parent else None, model="gpt-5", **more)
    while result["status"] == "waiting":
        # The next run gets what this one hands over, as Celery does it.
        handed_over = json.loads(json.dumps(
            task.apply_async.call_args.kwargs["kwargs"]))
        _db.session.expire_all()
        result = st.finalize_draft_streaming(task, **handed_over)
    assert result["status"] == status, result
    _db.session.expire_all()
    return Draft.query.filter_by(session_id=SESSION).first()


def db_get(node_id):
    return _db.session.get(Node, node_id)


def _entries(user):
    return Node.query.filter_by(node_type="user", prompt_key=None,
                                deleted_at=None).all()


def test_more_words_go_into_the_entry(st, alice):  # noqa: F811
    call, entry, reply, root = _entry(alice, "I was at the river.",
                                      status="processing")
    _, total = _rest(alice, ["I was at the river. It was cold."])
    live_call.link_recording(SESSION, call, entry.id)
    draft = _finalize(st, alice, total, None)
    assert [n.id for n in _entries(alice)] == [entry.id]
    assert "It was cold." in entry.get_content()
    final = _db.session.get(Node, draft.llm_node_id)
    assert final.parent_id == entry.id and final.id != reply.id
    assert live_call.call_of_reply(final) is None
    assert final.tts_task_status == "pending"
    st._fake_llm.generate_llm_response.si.assert_called()


@pytest.mark.parametrize("texts", [["I was at the river."], [""]])
def test_nothing_new_is_no_second_reply(st, alice, texts):  # noqa: F811
    call, entry, reply, root = _entry(alice, "I was at the river.")
    _, total = _rest(alice, texts)
    live_call.link_recording(SESSION, call, entry.id)
    draft = _finalize(st, alice, total, root, gave_way=True)
    assert draft.llm_node_id == reply.id
    assert entry.get_content() == "I was at the river."
    st._fake_llm.generate_llm_response.si.assert_not_called()


def test_what_came_after_the_last_answer(st, alice):  # noqa: F811
    """Its entry is let go of: the words are a new one, of the same
    conversation."""
    call, entry, reply, root = _entry(alice, "I was at the river.")
    _, total = _rest(alice, ["And then I went home."], reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    draft = _finalize(st, alice, total, reply)
    new = Node.query.filter_by(parent_id=reply.id).one()
    assert new.get_content() == "And then I went home."
    assert new.started_from == entry.started_from
    assert _db.session.get(Node, draft.llm_node_id).parent_id == new.id


@pytest.mark.parametrize("gave_way", [False, True])
def test_nothing_recorded_after_the_last_answer(
        st, alice, gave_way):  # noqa: F811
    """There is nothing to answer. When live ran until Stop, Loore closes the
    conversation; else the page is told that there was no sound."""
    call, entry, reply, root = _entry(alice, "I was at the river.")
    _, total = _rest(alice, [], reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    draft = _finalize(st, alice, total, reply, gave_way=gave_way)
    assert [n.id for n in _entries(alice)] == [entry.id]
    if gave_way:
        assert draft.llm_node_id is None
        assert draft.streaming_warning == st.VOICE_REPLY_SKIPPED_NO_SOUND
    else:
        told = call_recording.stop_fields(draft)
        assert told["closing"] is True and told["user_node_id"] == reply.id
        assert db_get(told["llm_node_id"]).parent_id == reply.id
        assert draft.streaming_warning is None


@pytest.mark.parametrize("texts", [[""], ["", ""]])
def test_sound_without_a_word_after_the_last_answer_is_kept(
        st, alice, texts):  # noqa: F811
    """Stop never deletes a recording silently, however short: it is kept
    and said, as in any recording."""
    call, entry, reply, root = _entry(alice, "I was at the river.")
    _, total = _rest(alice, texts, reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    draft = _finalize(st, alice, total, reply)
    new = Node.query.filter_by(parent_id=reply.id).one()
    assert "No words were transcribed" in new.get_content()
    assert new.streaming_transcription
    assert draft.streaming_warning == st.VOICE_REPLY_SKIPPED_NO_WORDS


@pytest.mark.parametrize("texts", [[""], ["Thank you."]])
def test_a_promised_change_is_prepared(st, alice, texts):  # noqa: F811
    """Stop went to the recording, with or without a word since Loore said
    that it prepares the change then."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    live_call.promise_change(reply.id)
    _, total = _rest(alice, texts, reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    draft = _finalize(st, alice, total, reply)
    new = Node.query.filter_by(parent_id=reply.id).one()
    assert _db.session.get(Node, draft.llm_node_id).parent_id == new.id
    queued = st._fake_llm.generate_llm_response.si.call_args
    assert queued.kwargs["promised"] is True
    assert draft.streaming_warning is None


@pytest.mark.parametrize("gave_way", [False, True])
def test_a_promise_when_nothing_is_left_of_the_recording(
        st, alice, gave_way):  # noqa: F811
    """All of its sound was answered before: no entry is made of nothing."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    live_call.promise_change(reply.id)
    _, total = _rest(alice, [], reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    draft = _finalize(st, alice, total, reply, gave_way=gave_way)
    told = call_recording.stop_fields(draft)
    assert db_get(told["llm_node_id"]).parent_id == reply.id
    assert ("closing" in told) is not gave_way
    assert [n.id for n in _entries(alice)] == [entry.id]
    assert draft.streaming_warning is None
    queued = st._fake_llm.generate_llm_response.apply_async.call_args.kwargs
    assert queued["kwargs"]["promised"] is True


@pytest.mark.parametrize("texts", [["Add milk to my list."], [""]])
def test_a_promise_while_the_sound_is_still_the_entrys(
        st, alice, texts):  # noqa: F811
    """The line was gone before the server knew that the answer was heard.
    The change is prepared under that answer."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    live_call.promise_change(reply.id)
    _, total = _rest(alice, texts)
    live_call.link_recording(SESSION, call, entry.id)
    draft = _finalize(st, alice, total, reply)
    told = call_recording.stop_fields(draft)
    assert db_get(told["llm_node_id"]).parent_id == reply.id
    assert told["closing"] is True
    assert [n.id for n in _entries(alice)] == [entry.id]
    queued = st._fake_llm.generate_llm_response.si.call_args.kwargs
    assert queued["promised"] is True


@pytest.mark.parametrize("promise, gave_way", [
    (False, False), (True, False), (True, True)])
def test_the_last_piece_never_came(
        st, alice, monkeypatch, promise, gave_way):  # noqa: F811
    """The page has announced one more than is here. Loore closes, and it is
    said that no sound was received: nothing is lost without a word. A usual
    reply comes alone, because the page would not follow it."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    if promise:
        live_call.promise_change(reply.id)
    _, total = _rest(alice, [], reply, let_go=4)
    live_call.link_recording(SESSION, call, None)
    clock = MagicMock(wraps=time)
    clock.monotonic.side_effect = itertools.count(0, 200)
    clock.time.side_effect = itertools.count(time.time(), 200)
    clock.sleep = MagicMock()
    monkeypatch.setattr(st, "time", clock)
    draft = _finalize(st, alice, total + 1, reply, gave_way=gave_way)
    assert draft.llm_node_id is not None
    assert ("closing" in call_recording.stop_fields(draft)) is not gave_way
    assert draft.streaming_warning == (
        None if gave_way else st.VOICE_REPLY_SKIPPED_NO_SOUND)


def test_what_stop_brings_is_found_out_by_the_first_run(
        st, alice, monkeypatch):  # noqa: F811
    """A later run is told another place (the entry's), from which nobody can
    see any more what the person has heard."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    entry2, second = _next_answer(alice, call, reply, "Is it cold?",
                                  "It is, a little.")
    _, total = _rest(alice, ["Is it cold? And is it dry?"])
    live_call.link_recording(SESSION, call, entry2.id)
    asked = []
    brings = st._stop_brings
    monkeypatch.setattr(st, "_stop_brings", lambda live, parent_id: (
        asked.append(parent_id) or brings(live, parent_id)))
    clock = MagicMock(wraps=time)
    clock.monotonic.side_effect = itertools.count(0, 200)
    clock.time.side_effect = itertools.count(time.time(), 200)
    clock.sleep = MagicMock()
    monkeypatch.setattr(st, "time", clock)
    draft = _finalize(st, alice, total + 1, second)
    assert asked == [second.id]
    assert call_recording.stop_fields(draft)["closing"] is True


def _next_answer(alice, call, above, words, answer):
    """What they said after *above*, and the call's answer to it."""
    entry = _node(alice, above, content=words)
    entry.started_from = live_call.call_mark(call)
    entry.created_at = datetime.utcnow()
    reply = Node(user_id=alice.id, human_owner_id=alice.id, node_type="llm",
                 parent_id=entry.id, llm_model="gpt-5",
                 llm_task_status="completed", privacy_level="private",
                 ai_usage="chat", tool_calls_meta=json.dumps(
                     [{"name": live_call.CALL_MARKER, "call": call.id}]))
    reply.set_content(answer)
    _db.session.add(reply)
    _db.session.commit()
    return entry, reply


@pytest.mark.parametrize("gave_way", [False, True])
def test_a_promise_before_an_answer_that_nobody_heard(
        st, alice, gave_way):  # noqa: F811
    """The change is prepared all the same, and the model is told which
    answer they have not heard."""
    call, entry, reply, root = _entry(alice, "Add milk to my list.")
    live_call.promise_change(reply.id)
    second, unheard = _next_answer(
        alice, call, reply, "Is it cold?", "It is, a little.")
    _, total = _rest(alice, ["Is it cold?"])
    live_call.link_recording(SESSION, call, second.id)
    told = call_recording.stop_fields(
        _finalize(st, alice, total, reply, gave_way=gave_way))
    assert ("closing" in told) is not gave_way
    assert db_get(told["llm_node_id"]).parent_id == unheard.id
    assert db_get(unheard.id).heard_chars == 0
    queued = st._fake_llm.generate_llm_response.si.call_args.kwargs
    assert queued["promised"] is True


class TestAnAnswerInTwoSteps:
    """Loore's last answer has looked something up. The page knows it by its
    first step, "(looking that up…)": what follows stands under the answer
    itself, so that the model reads it."""

    def _looked_up(self, alice):
        call, entry, reply, root = _entry(alice, "What did I plan?")
        last = Node(
            user_id=alice.id, human_owner_id=alice.id, node_type="llm",
            parent_id=reply.id, llm_model="gpt-5",
            llm_task_status="completed", privacy_level="private",
            ai_usage="chat", tool_calls_meta=reply.tool_calls_meta)
        last.set_content("A walk by the river.")
        _db.session.add(last)
        _db.session.flush()
        reply.continuation_node_id = last.id
        _db.session.commit()
        return call, entry, reply, last

    @pytest.mark.parametrize("gave_way", [False, True])
    @pytest.mark.parametrize("text, is_linked", [
        ("Then I will.", False),
        ("What did I plan? Then I will do that on Sunday.", True)])
    def test_an_entry(
            self, st, alice, gave_way, text, is_linked):  # noqa: F811
        call, entry, reply, last = self._looked_up(alice)
        _, total = _rest(alice, [text], reply, let_go=0 if is_linked else 4)
        live_call.link_recording(
            SESSION, call, entry.id if is_linked else None)
        told = call_recording.stop_fields(
            _finalize(st, alice, total, reply, gave_way=gave_way))
        assert db_get(told["user_node_id"]).parent_id == last.id
        assert ("closing" in told) is not gave_way

    @pytest.mark.parametrize("texts", [["What did I plan?"], [""], []])
    def test_a_closing_turn(self, st, alice, texts):  # noqa: F811
        """Also one that has no entry of its own above it."""
        call, entry, reply, last = self._looked_up(alice)
        _, total = _rest(alice, texts, let_go=0 if texts else 2)
        live_call.link_recording(SESSION, call, entry.id if texts else None)
        told = call_recording.stop_fields(
            _finalize(st, alice, total, reply))
        assert told["closing"] is True
        assert db_get(told["llm_node_id"]).parent_id == last.id

    def test_a_recording_after_the_conversation(self, st, alice):  # noqa
        """Live was not to be had for it."""
        call, entry, reply, last = self._looked_up(alice)
        _, total = _rest(alice, ["One more thing."])
        told = call_recording.stop_fields(
            _finalize(st, alice, total, reply))
        assert db_get(told["user_node_id"]).parent_id == last.id


class TestTheClosingTurn:
    """Stop is the recording's, and Loore has answered in the conversation
    (utils/live_call_closing)."""

    @pytest.mark.parametrize("gave_way", [False, True])
    def test_only_when_live_ran_until_stop(
            self, st, alice, gave_way):  # noqa: F811
        """Its last words are missing: the recording writes them down, and
        the conversation is closed. When live gave way before, the page has
        said that Loore answers after Stop: it does."""
        call, entry, reply, root = _entry(alice, "I was at the river.")
        _, total = _rest(alice, ["And then I went home."], reply, let_go=4)
        live_call.link_recording(SESSION, call, None)
        draft = _finalize(st, alice, total, reply, gave_way=gave_way)
        new = Node.query.filter_by(parent_id=reply.id).one()
        final = db_get(draft.llm_node_id)
        assert final.parent_id == new.id
        queued = st._fake_llm.generate_llm_response.si.call_args.kwargs
        assert ("closing" in queued) is not gave_way
        said = call_recording.stop_fields(draft)
        assert said["llm_node_id"] == final.id
        assert (said.get("closing"), said.get("aloud")) == (
            (None, None) if gave_way else (True, True))
        assert final.tts_task_status == "pending"

    @pytest.mark.parametrize("texts", [["I was at the river."], [""]])
    def test_nothing_new_was_said(self, st, alice, texts):  # noqa: F811
        """It stands under the answer to all of it."""
        call, entry, reply, root = _entry(alice, "I was at the river.")
        _, total = _rest(alice, texts)
        live_call.link_recording(SESSION, call, entry.id)
        draft = _finalize(st, alice, total, reply)
        final = db_get(draft.llm_node_id)
        assert final.parent_id == reply.id
        told = call_recording.stop_fields(draft)
        assert told["closing"] is True
        assert [n.id for n in _entries(alice)] == [entry.id]
        # Also without the recording's row: the closing turn, not the answer.
        _db.session.delete(draft)
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == told
        assert told["llm_node_id"] == final.id

    @pytest.mark.parametrize("texts", [["I was at the river."], [""]])
    @pytest.mark.parametrize("heard", [None, 0])
    def test_an_answer_that_nobody_heard(
            self, st, alice, texts, heard):  # noqa: F811
        """The line was gone after the turn: the page never got the answer,
        and names the place above the entry. It gets that answer."""
        call, entry, reply, root = _entry(alice, "I was at the river.")
        reply.heard_chars = heard
        _, total = _rest(alice, texts)
        live_call.link_recording(SESSION, call, entry.id)
        draft = _finalize(st, alice, total, root)
        assert call_recording.stop_fields(draft) == {
            "llm_node_id": reply.id, "user_node_id": entry.id}
        assert not st._fake_llm.generate_llm_response.si.called
        _db.session.delete(draft)
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == {
            "llm_node_id": reply.id, "user_node_id": entry.id}

    @pytest.mark.parametrize("more", ["", " And then I went home."])
    def test_the_second_answer_was_not_heard(
            self, st, alice, more):  # noqa: F811
        """The first one was. Without new words the second one is what they
        wait for; with new words Loore closes the conversation, and knows
        both."""
        call, entry, reply, root = _entry(alice, "I had a free evening.")
        second, unheard = _next_answer(
            alice, call, reply, "I was at the river.", "How was it?")
        _, total = _rest(alice, ["I was at the river." + more])
        live_call.link_recording(SESSION, call, second.id)
        told = call_recording.stop_fields(_finalize(st, alice, total, reply))
        assert ("closing" in told) is bool(more)
        assert (told["llm_node_id"] == unheard.id) is not bool(more)

    def test_a_sound_without_a_word(self, st, alice):  # noqa: F811
        """It is kept and said, as ever; and the conversation is closed."""
        call, entry, reply, root = _entry(alice, "I was at the river.")
        _, total = _rest(alice, [""], reply, let_go=4)
        live_call.link_recording(SESSION, call, None)
        draft = _finalize(st, alice, total, reply)
        assert draft.streaming_warning == st.VOICE_REPLY_SKIPPED_NO_WORDS
        assert call_recording.stop_fields(draft)["closing"] is True
        assert db_get(draft.llm_node_id) is not None

    def test_it_is_left_out_without_a_word(
            self, st, alice, monkeypatch):  # noqa: F811
        """At the usage limit: the entry is saved, no refusal is said."""
        from backend.utils import spend
        call, entry, reply, root = _entry(alice, "I was at the river.")
        _, total = _rest(alice, ["And then I went home."], reply, let_go=4)
        live_call.link_recording(SESSION, call, None)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        draft = _finalize(st, alice, total, reply)
        new = Node.query.filter_by(parent_id=reply.id).one()
        assert call_recording.stop_fields(draft) == {
            "closing": True, "user_node_id": new.id}
        # Also without the recording's row.
        _db.session.delete(draft)
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == {
            "closing": True, "user_node_id": new.id}

    @pytest.mark.parametrize("texts, let_go", [
        (["And then I went home."], 4), ([""], 4), ([], 4),
        (["I was at the river."], 0)])
    def test_a_promise_that_is_refused_is_told(
            self, st, alice, monkeypatch, texts, let_go):  # noqa: F811
        from backend.utils import spend
        call, entry, reply, root = _entry(alice, "I was at the river.")
        live_call.promise_change(reply.id)
        _, total = _rest(alice, texts, reply, let_go=let_go)
        live_call.link_recording(SESSION, call, None if let_go else entry.id)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        draft = _finalize(st, alice, total, reply)
        assert "limit" in draft.streaming_warning
        assert "closing" not in call_recording.stop_fields(draft)
        assert draft.llm_node_id is None

    def test_one_that_had_nothing_to_say(self, st, alice):  # noqa: F811
        """It is gone before the page heard of it."""
        from backend.utils.live_call_closing import ClosingReply
        call, entry, reply, root = _entry(alice, "I was at the river.")
        _, total = _rest(alice, ["And then I went home."], reply, let_go=4)
        live_call.link_recording(SESSION, call, None)
        draft = _finalize(st, alice, total, reply)
        new = Node.query.filter_by(parent_id=reply.id).one()
        ClosingReply(db_get(draft.llm_node_id), alice.id,
                     st.flask_app.config, "gpt-5", bool).leave()
        draft = Draft.query.filter_by(session_id=SESSION).one()
        assert call_recording.stop_fields(draft) == {
            "closing": True, "user_node_id": new.id}

    def test_a_card_does_not_refuse_what_was_recorded(
            self, st, alice):  # noqa: F811
        """The closing turn of the conversation before proposed it while
        this one was recorded."""
        from backend.utils.live_call_closing import new_mark
        call, entry, reply, root = _entry(alice, "I was at the river.")
        reply.tool_calls_meta = json.dumps([new_mark({}, "before")])
        card = Draft(user_id=alice.id, parent_id=reply.id,
                     label="tool_pending")
        card.set_content("{}")
        _db.session.add(card)
        _, total = _rest(alice, ["One more thing."], reply)
        draft = _finalize(st, alice, total, reply)
        assert draft.llm_node_id is not None
        assert draft.streaming_warning is None


def test_the_page_finalizes_what_was_left_out(
        st, alice, monkeypatch):  # noqa: F811
    """The usage limit was reached at Stop, and the page did not hear of it:
    nothing is transcribed a second time."""
    queued = MagicMock()
    monkeypatch.setattr(st, "queue_batches", queued)
    call, entry, reply, root = _entry(alice, "I had a free evening.")
    last = _node(alice, reply, content="Good night.")
    last.started_from = live_call.call_mark(call)
    draft, total = _rest(alice, ["words"])
    NodeTranscriptChunk.query.update({"status": "stored"})
    live_call.link_recording(SESSION, call, last.id)
    state = live_call.CallState(call)
    state.put(final="k1", **{"e:k1": last.id})
    state.remember_answer("k1", {
        "entry_id": last.id, "reply_id": None, "closing": True,
        "code": "monthly_spend_limit_reached"}, 200)
    draft = _finalize(st, alice, total, reply, status="answered")
    assert call_recording.stop_fields(draft) == {
        "closing": True, "user_node_id": last.id}
    assert not queued.called


def test_the_page_finalizes_what_stop_has_answered(
        st, alice, monkeypatch):  # noqa: F811
    """It did not hear the answer: nothing is written down a second time,
    and the answer is the recording's."""
    queued = MagicMock()
    monkeypatch.setattr(st, "queue_batches", queued)
    call, entry, reply, root = _entry(alice, "Good night.")
    reply.tool_calls_meta = None
    draft, total = _rest(alice, ["words"])
    NodeTranscriptChunk.query.update({"status": "stored"})
    live_call.link_recording(SESSION, call, entry.id)
    state = live_call.CallState(call)
    state.put(final="k1")
    state.remember_answer(
        "k1", {"entry_id": entry.id, "reply_id": reply.id}, 200)
    draft = _finalize(st, alice, total, None, status="answered")
    assert draft.streaming_status == "completed"
    assert draft.llm_node_id == reply.id
    assert not queued.called
    assert [n.id for n in _entries(alice)] == [entry.id]
    assert entry.get_content() == "Good night."
    st._fake_llm.generate_llm_response.si.assert_not_called()


def test_a_recording_without_a_call_is_as_it_was(st, alice):  # noqa: F811
    _, total = _rest(alice, ["Hello."])
    draft = _finalize(st, alice, total, None)
    entry = _entries(alice)[-1]
    assert entry.get_content() == "Hello." and entry.started_from is None
    assert _db.session.get(Node, draft.llm_node_id).parent_id == entry.id


class TestTheTaskAfterStop:
    @pytest.fixture
    def task(self, st, alice, monkeypatch):  # noqa: F811
        monkeypatch.delitem(sys.modules, "backend.tasks.call_recording",
                            raising=False)
        module = importlib.import_module("backend.tasks.call_recording")
        module.flask_app = st.flask_app
        kept = []
        monkeypatch.setattr(module, "_keep", lambda sound, entry: (
            kept.append((sound, entry.id)), sound is not None)[1])
        monkeypatch.setattr(call_recording, "merged_sound",
                            lambda draft: ("/x.webm", ".webm"))
        module.kept = kept
        yield module
        sys.modules.pop("backend.tasks.call_recording", None)

    def _over(self, alice, entry):
        draft, _ = _rest(alice, ["words"])
        call_recording.close(draft)
        _db.session.commit()
        folder = call_recording.session_folder(draft)
        folder.mkdir(parents=True)
        (folder / "chunk_0000.webm").write_bytes(b"x")
        return folder

    def test_the_page_was_closed(self, task, alice):
        _, entry, _, _ = _entry(alice, "Hello.")
        folder = self._over(alice, entry)
        assert task.keep_call_recording(SESSION, entry.id) == {
            "status": "kept"}
        assert task.kept == [(("/x.webm", ".webm"), entry.id)]
        assert not folder.exists() and not Draft.query.count()
        assert not NodeTranscriptChunk.query.count()
        assert task.keep_call_recording(SESSION, entry.id) == {
            "status": "gone"}

    def test_the_page_sent_its_own(self, task, alice):
        _, entry, _, _ = _entry(alice, "Hello.")
        entry.audio_original_url = "/media/x.wav"
        self._over(alice, entry)
        assert task.keep_call_recording(SESSION, entry.id) == {
            "status": "dropped"}
        assert not task.kept and not Draft.query.count()

    def test_the_entry_was_deleted(self, task, alice):
        """Its sound goes with it."""
        _, entry, _, _ = _entry(alice, "Hello.")
        folder = self._over(alice, entry)
        entry.deleted_at = datetime.utcnow()
        _db.session.commit()
        assert task.keep_call_recording(SESSION, entry.id) == {
            "status": "dropped"}
        assert not task.kept and not folder.exists()
        assert not Draft.query.count()
        assert not NodeTranscriptChunk.query.count()

    def test_the_task_never_came(self, task, alice, monkeypatch):
        """The daily clean-up queues it again; not for a recording that is
        over since a moment, and none that belongs to no conversation."""
        call, entry, _, _ = _entry(alice, "Hello.")
        self._over(alice, entry)
        Draft.query.update({"streaming_warning": "No reply was made."})
        _db.session.commit()
        queued = MagicMock()
        monkeypatch.setattr(task.keep_call_recording, "apply_async", queued,
                            raising=False)

        def look(hours):
            Draft.query.update({"updated_at": datetime.utcnow() - timedelta(
                hours=hours)}, synchronize_session=False)
            _db.session.commit()
            return call_recording.look_after_left_behind()
        assert look(30) == 0
        # Only a recording that still runs is linked.
        Draft.query.update({"streaming_status": "recording"})
        _db.session.commit()
        live_call.link_recording(SESSION, call, entry.id)
        assert look(30) == 0
        Draft.query.update({"streaming_status": "completed"})
        assert look(0) == 0 and not queued.called
        assert look(30) == 1
        assert queued.call_args.kwargs["args"] == (SESSION, entry.id)

    def test_not_while_it_records(self, task, alice):
        _, entry, _, _ = _entry(alice, "Hello.")
        draft, _ = _rest(alice, ["words"])
        draft.streaming_status = "recording"
        _db.session.commit()
        assert task.keep_call_recording(SESSION, entry.id) == {
            "status": "gone"}
        assert Draft.query.count() == 1


class TestWhereItIsWhenItIsOver:
    """The stream that tells a page of its reply takes the recording's row
    away, also when it reached nobody."""

    def test_a_finalized_one(self, st, alice):  # noqa: F811
        call, entry, reply, _ = _entry(alice, "Hello.")
        draft, total = _rest(alice, ["More words."], reply, let_go=1)
        draft = _finalize(st, alice, total, reply)
        # Its sound went to the entry: nothing waits for it.
        assert not call_recording.waits_for_sound(draft)
        answer = db_get(draft.llm_node_id)
        _db.session.delete(draft)
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == {
            "user_node_id": answer.parent_id, "llm_node_id": answer.id}
        assert db_get(answer.parent_id).get_content() == "More words."
        assert call_recording.saved_as(SESSION, alice.id + 1) == {}

    def test_one_whose_words_the_conversation_sent(self, st, alice):  # noqa
        call, entry, reply, _ = _entry(alice, "Hello.")
        draft, _ = _rest(alice, ["Hello."])
        live_call.link_recording(SESSION, call, entry.id)
        call_recording.close(draft, reply.id)
        _db.session.commit()
        # Its row stays until the entry has a recording of its own.
        assert call_recording.waits_for_sound(draft)
        call_recording.drop(draft)
        assert call_recording.saved_as(SESSION, alice.id) == {
            "user_node_id": entry.id, "llm_node_id": reply.id}
        reply.deleted_at = datetime.utcnow()
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == {
            "user_node_id": entry.id}
        entry.deleted_at = datetime.utcnow()
        _db.session.commit()
        assert call_recording.saved_as(SESSION, alice.id) == {}

    def test_a_closed_page_whose_words_are_all_answered(
            self, st, alice):  # noqa: F811
        draft, _ = _rest(alice, [], let_go=2)
        kept = draft.id
        call_recording.forget_if_old(draft)
        assert _db.session.get(Draft, kept) is not None
        Draft.query.filter_by(id=kept).update({
            "updated_at": datetime.utcnow() - call_recording.FORGET_AFTER
            - timedelta(seconds=1)}, synchronize_session=False)
        _db.session.commit()
        call_recording.forget_if_old(_db.session.get(Draft, kept))
        assert _db.session.get(Draft, kept) is None
        assert NodeTranscriptChunk.query.count() == 0

    def test_a_recording_without_a_call(self, st, alice):  # noqa: F811
        draft, _ = _rest(alice, ["words"])
        assert not call_recording.waits_for_sound(draft)
        assert call_recording.saved_as(SESSION, alice.id) == {}


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="needs ffmpeg")
def test_the_sound_after_two_cuts_is_one_file(st, alice, tmp_path):  # noqa
    """Every cut starts the recorder again: chunks 1 and 2 are a stream of
    their own, and so is chunk 3. Chunk 0 was let go of."""
    from backend.utils.webm_utils import (
        extract_webm_init_segment, find_all_cluster_offsets)

    def recorded(seconds):
        path = tmp_path / f"{seconds}.webm"
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
             f"sine=duration={seconds}", "-c:a", "libopus",
             "-cluster_time_limit", "1000", str(path)], check=True)
        return path.read_bytes()

    draft, _ = _rest(alice, ["", "", ""], let_go=1)
    folder = call_recording.session_folder(draft)
    folder.mkdir(parents=True)
    first, second = recorded(4), recorded(2)
    (folder / "init.webm").write_bytes(extract_webm_init_segment(first))
    middle = find_all_cluster_offsets(first)[2]
    (folder / "chunk_0001.webm").write_bytes(first[:middle])
    (folder / "init.1.webm").write_bytes(extract_webm_init_segment(first))
    (folder / "chunk_0002.webm").write_bytes(first[middle:])
    (folder / "chunk_0003.webm").write_bytes(second)
    (folder / "init.3.webm").write_bytes(extract_webm_init_segment(second))
    path, ext = call_recording.merged_sound(draft)
    try:
        # Decoded: what is there to hear.
        sound = subprocess.run(
            ["ffmpeg", "-loglevel", "error", "-i", path, "-ar", "8000",
             "-ac", "1", "-f", "s16le", "-"], capture_output=True, check=True)
        assert ext == ".webm"
        assert len(sound.stdout) / 16000 == pytest.approx(6, abs=0.2)
    finally:
        os.unlink(path)
