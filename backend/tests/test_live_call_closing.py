"""The closing turn after Stop (docs/LIVE-CALL.md, "Stop",
utils/live_call_closing): which reply Stop brings, that a conversation begun
meanwhile stands below it, and the rules of its text. What the task does with
it: test_live_call_closing_task."""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_live_call_routes import (  # noqa: F401 (fixtures)
    _client, _node, _reply, _said, _start, _turn, _user, _written, alice, app,
    call_app, task_mod,
)
from backend.tests.test_live_call_stop import (  # noqa: F401 (fixture)
    SESSION, _running, _task, later,
)
from backend.extensions import db as _db
from backend.models import Draft, Node
from backend.utils import call_recording, live_call, live_call_closing
from backend.utils.live_call_closing import (
    below_closing, closing_fields, closing_mark)
from backend.utils.live_call_text import (
    ClosingGate, closing_text, end_note, says_nothing)

WORDS = "Then sleep on it tonight. The letter can wait until Friday."


def _answered(app, user, **more):  # noqa: F811
    """A call in which Loore has answered once: (call, entry, reply)."""
    started = _start(app, user)
    entry, reply = _said(app, user, started, "I wrote the letter.", **more)
    _written(reply, "How does it feel now?")
    return started, entry, reply


def _stop(app, user, started, text="", **more):  # noqa: F811
    response = _turn(app, user, started, text, final=True,
                     **{"key": "end", **more})
    return response.status_code, response.get_json()


# ── Which reply Stop brings ──────────────────────────────────────────────

class TestWhichReply:
    def test_words_after_an_answer(self, call_app, alice, task_mod):  # noqa
        started, _, reply = _answered(call_app, alice)
        status, body = _stop(call_app, alice, started, "Good. I'm glad.",
                             parent_id=reply.id)
        assert status == 200 and body["closing"] and body["aloud"]
        assert "tools" not in body
        closing = _db.session.get(Node, body["reply_id"])
        assert closing.parent_id == body["entry_id"]
        assert closing_mark(closing)["call"]
        # The page's request for its speech waits for the turn's own.
        assert closing.tts_task_status == "pending"
        args, kwargs = _task(task_mod)
        assert kwargs == {"source_mode": "voice", "closing": True}

    def test_a_first_reflection_has_no_tools(self, call_app, alice):  # noqa
        """The page doesn't say then that Loore notes something down."""
        started, entry, reply = _answered(call_app, alice)
        _db.session.get(
            Node, entry.parent_id).prompt_key = "cohort_first_reflection"
        _db.session.commit()
        _, body = _stop(call_app, alice, started, "Good. I'm glad.",
                        parent_id=reply.id)
        assert body["closing"] is True and body["tools"] is False
        closing = _db.session.get(Node, body["reply_id"])
        assert closing_fields(closing) == {
            "closing": True, "aloud": True, "tools": False}

    def test_nothing_new_was_said(self, call_app, alice, task_mod):  # noqa
        started, _, reply = _answered(call_app, alice)
        status, body = _stop(call_app, alice, started, parent_id=reply.id)
        assert status == 200 and body["closing"] and body["entry_id"] is None
        closing = _db.session.get(Node, body["reply_id"])
        assert closing.parent_id == reply.id
        assert _task(task_mod)[0][:2] == (reply.id, closing.id)

    def test_loore_has_not_answered_yet(self, call_app, alice, task_mod):  # noqa
        started = _start(call_app, alice)
        status, body = _stop(call_app, alice, started, "I wrote the letter.")
        assert status == 200 and body["closing"] is False
        assert _task(task_mod)[1] == {"source_mode": "voice"}

    @pytest.mark.parametrize("heard, closing", [(0, False), (9, True)])
    def test_an_answer_nobody_heard_is_none(
            self, call_app, alice, heard, closing):  # noqa: F811
        started, _, reply = _answered(call_app, alice)
        reply.heard_chars = heard
        _db.session.commit()
        _, body = _stop(call_app, alice, started, "Wait.",
                        parent_id=reply.id)
        assert body["closing"] is closing

    def test_an_answer_of_an_earlier_conversation_is_none(
            self, call_app, alice):  # noqa: F811
        started, entry, reply = _answered(call_app, alice)
        for node in (entry, reply):
            node.created_at = datetime.utcnow() - timedelta(minutes=5)
        _db.session.commit()
        again = _start(call_app, alice, reply)
        _, body = _stop(call_app, alice, again, "One more thing.")
        assert body["closing"] is False

    def test_they_asked_loore_only_to_listen(self, call_app, alice):  # noqa
        started, _, reply = _answered(call_app, alice)
        parsed = live_call.read_call(started["call_id"], alice.id)
        live_call.CallState.of(parsed.id).put(until_stop=1)
        _, body = _stop(call_app, alice, started, "All of it.",
                        parent_id=reply.id)
        assert body["closing"] is False

    def test_not_aloud(self, call_app, alice):  # noqa: F811
        call_app.config["LIVE_CALL_END_ALOUD"] = False
        started, _, reply = _answered(call_app, alice)
        _, body = _stop(call_app, alice, started, parent_id=reply.id)
        assert body["closing"] is True and body["aloud"] is False
        assert _db.session.get(
            Node, body["reply_id"]).tts_task_status is None

    @pytest.mark.parametrize("text", ["", "Good. I'm glad."])
    def test_the_same_request_again(
            self, call_app, alice, task_mod, text):  # noqa: F811
        started, _, reply = _answered(call_app, alice)
        first = _stop(call_app, alice, started, text, parent_id=reply.id)
        queued = task_mod.generate_llm_response.apply_async.call_count
        assert _stop(call_app, alice, started, text,
                     parent_id=reply.id) == first
        # Also when the server was stopped before it noted its answer.
        parsed = live_call.read_call(started["call_id"], alice.id)
        live_call.CallState(parsed).put(**{"a:end": ""})
        assert _stop(call_app, alice, started, text,
                     parent_id=reply.id) == first
        assert (task_mod.generate_llm_response.apply_async.call_count
                == queued)

    def test_written_under_elsewhere_meanwhile(self, call_app, alice):  # noqa
        started, _, reply = _answered(call_app, alice)
        _node(alice, reply, content="typed in another window")
        _db.session.commit()
        assert _stop(call_app, alice, started, parent_id=reply.id) == (
            200, {"entry_id": None, "reply_id": None, "closing": False})

    @pytest.mark.parametrize("text", ["", "Good. I'm glad."])
    def test_at_the_limit_it_is_left_out(
            self, call_app, alice, later, monkeypatch, text):  # noqa: F811
        from backend.utils import spend
        draft = _running(alice)
        started, _, reply = _answered(call_app, alice, session=SESSION)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        status, body = _stop(call_app, alice, started, text,
                             parent_id=reply.id, session=SESSION)
        assert status == 200 and body["closing"] is True
        assert body["reply_id"] is None
        assert body["code"] == "monthly_spend_limit_reached"
        assert (body["entry_id"] is not None) is bool(text)
        # A page that did not hear of it is told the same.
        assert draft.streaming_status == "completed"
        fields = call_recording.stop_fields(draft)
        assert fields["closing"] is True and "llm_node_id" not in fields

    @pytest.mark.parametrize("text", ["", "Good. I'm glad."])
    def test_a_promise_that_is_refused_is_told(
            self, call_app, alice, later, monkeypatch, text):  # noqa: F811
        """Loore has said that it prepares a change: they learn that it
        doesn't, as after any recording."""
        from backend.utils import spend
        draft = _running(alice)
        started, _, reply = _answered(call_app, alice, session=SESSION)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        status, body = _stop(call_app, alice, started, text, promised=True,
                             parent_id=reply.id, session=SESSION)
        assert status == 402 and body["closing"] is False
        assert body["error"] == "monthly_spend_limit_reached"
        assert body["message"] and body["reply_id"] is None
        assert (body["entry_id"] is not None) is bool(text)
        assert draft.streaming_warning == body["message"]
        assert "closing" not in call_recording.stop_fields(draft)

    def test_nothing_to_do_ends_the_recording(
            self, call_app, alice, later):  # noqa: F811
        draft = _running(alice)
        started = _start(call_app, alice)
        entry, reply = _said(call_app, alice, started, "Hello.",
                             session=SESSION)
        _written(reply, "Hello.")
        reply.heard_chars = 0
        _db.session.commit()
        _, body = _stop(call_app, alice, started, parent_id=reply.id,
                        session=SESSION)
        assert body["reply_id"] is None and body["closing"] is False
        assert draft.streaming_status == "completed"


# ── What is said next ────────────────────────────────────────────────────

def _closed(app, user, words=None, status="processing"):  # noqa: F811
    """A conversation that is over, and its closing turn: still being written
    without *words*."""
    started, entry, reply = _answered(app, user)
    _, body = _stop(app, user, started, parent_id=reply.id)
    closing = _db.session.get(Node, body["reply_id"])
    closing.llm_task_status = status
    if words:
        closing.set_content(words)
    # So that sqlite gives the closing turn's id to no other node.
    _node(_user("zed"))
    _db.session.commit()
    return reply, closing


def _closing_reply(node, user, app):  # noqa: F811
    return live_call_closing.ClosingReply(
        node, user.id, {"SUPPORTED_MODELS": {}}, "gpt-5", lambda text: False)


class TestTheNextConversation:
    @pytest.mark.parametrize("named", ["closing", "above"])
    def test_stands_below_it(self, call_app, alice, named):  # noqa: F811
        reply, closing = _closed(call_app, alice)
        node = closing if named == "closing" else reply
        started = _start(call_app, alice, node)
        assert started["parent_id"] == closing.id
        entry, _ = _said(call_app, alice, started, "One more thing.",
                         parent_id=node.id)
        assert entry.parent_id == closing.id

    @pytest.mark.parametrize("when", ["before", "after"])
    def test_moves_up_when_it_goes_away(
            self, call_app, alice, when):  # noqa: F811
        """[nothing to add]: before the first entry of the new conversation
        is written, or after it. The page names the node it knows."""
        reply, closing = _closed(call_app, alice)
        gone, above = closing.id, reply.id
        started = _start(call_app, alice, closing)
        said = {"parent_id": gone, "key": "n1"}
        if when == "before":
            _closing_reply(closing, alice, call_app).leave()
        entry, answer = _said(call_app, alice, started, "One more thing.",
                              **said)
        if when == "after":
            _closing_reply(closing, alice, call_app).leave()
        _db.session.expire_all()
        assert _db.session.get(Node, gone) is None
        assert _db.session.get(Node, entry.id).parent_id == above
        # Everything a page may still ask with that id.
        assert live_call.alive_place(gone, alice.id)[0].id == above
        assert _start(call_app, alice, type("N", (), {"id": gone}))[
            "parent_id"] == above
        assert live_call.alive_place(gone, alice.id + 1) == (None, False)

    def test_its_recording_goes_on_there(self, call_app, alice, later):  # noqa
        reply, closing = _closed(call_app, alice)
        draft = _running(alice, parent=closing)
        _closing_reply(closing, alice, call_app).leave()
        assert draft.parent_id == reply.id

    def test_a_closing_turn_that_failed(self, call_app, alice):  # noqa: F811
        reply, closing = _closed(call_app, alice)
        started = _start(call_app, alice, closing)
        entry, _ = _said(call_app, alice, started, "One more thing.",
                         parent_id=closing.id)
        assert not _closing_reply(closing, alice, call_app).failed(
            closing, None)
        assert _db.session.get(Node, entry.id).parent_id == reply.id
        closing.llm_task_status = "failed"
        _db.session.commit()
        assert below_closing(reply, alice.id).id == reply.id

    def test_a_card_waits_until_it_is_over(self, call_app, alice):  # noqa
        """A change of the closing turn that waits for approval refuses the
        next start, but nothing of a conversation that has begun."""
        reply, closing = _closed(call_app, alice, WORDS)
        started = _start(call_app, alice, closing)
        card = Draft(user_id=alice.id, parent_id=closing.id,
                     label="tool_pending")
        card.set_content("{}")
        _db.session.add(card)
        _db.session.commit()
        entry, answer = _said(call_app, alice, started, "One more thing.",
                              parent_id=closing.id)
        _written(answer, "Go on.")
        status, body = _stop(call_app, alice, started, "That was it.",
                             parent_id=answer.id)
        assert status == 200 and body["reply_id"] and body["closing"]
        refused = _client(call_app, alice).post(
            "/api/call/start", json={"node_id": answer.id})
        assert refused.status_code == 409
        assert refused.get_json()["code"] == "approval_pending"


# ── The rules of its text ────────────────────────────────────────────────

class TestItsText:
    def test_the_note(self):
        whole, without = end_note(), end_note(tools=False)
        assert "housekeeping" in whole and "[nothing to add]" in whole
        assert whole.index("closing words") < whole.index("housekeeping")
        for word in ("housekeeping", "tool", "memory", "promised"):
            assert word not in without
        assert "[nothing to add]" not in end_note(silent=False)

    @pytest.mark.parametrize("text, kept", [
        ("[nothing to add]", ""), ("[Nothing to add].", ""),
        ("Nothing to add.", ""), ("[listening]", ""),
        ("There is nothing to add to that.",
         "There is nothing to add to that."),
        ("Sleep well. [nothing to add]", "Sleep well."),
        ("Sleep well. [listening]", "Sleep well."),
        # The provider failed in the middle of it.
        ("Sleep well.\n\n[noth", "Sleep well."),
        ("Sleep well [as you said]", "Sleep well [as you said]")])
    def test_the_mark_is_never_kept(self, text, kept):
        assert closing_text(text) == kept
        if not kept and "listening" not in text:
            assert says_nothing(text)

    @pytest.mark.parametrize("size", [1, 3, 200])
    @pytest.mark.parametrize("text, shown, spoken", [
        (WORDS, WORDS, WORDS),
        ("[nothing to add]\n\nI'll note it.", "", ""),
        ("[at stop] Sleep well.", "Sleep well.", "Sleep well."),
        ("Nothing to add but thanks.",) * 3,
        ("Nothing to add.\n", "", ""),
        ("Sleep well.\n\n### New Tasks\n- milk\n\nBye.",
         "Sleep well.\n\n### New Tasks\n- milk\n\nBye.", "Sleep well."),
        ("Sleep well.\n:::share\nx\n:::", "Sleep well.\n:::share\nx\n:::",
         "Sleep well."),
        ("One.\n#2 is fine.",) * 3,
        ("Sleep well. [nothing to add]", "Sleep well.", "Sleep well."),
        ("Sleep well.\n\n[ Nothing to add ].", "Sleep well.", "Sleep well."),
        ("Sleep [listening] well.", "Sleep well.", "Sleep well."),
        ("Sleep well.\n\n[noth", "Sleep well.", "Sleep well."),
        ("Sleep [a lot] well [now",) * 3,
        ("[2026-12-30 18:00 UTC] Sleep well.", "Sleep well.", "Sleep well.")])
    def test_what_is_shown_and_spoken(self, text, shown, spoken, size):
        gate = ClosingGate()
        parts = [gate.feed(text[i:i + size])
                 for i in range(0, len(text), size)]
        parts.append(gate.feed("", over=True))
        assert "".join(p[0] for p in parts).strip() == shown
        assert "".join(p[1] for p in parts).strip() == spoken
