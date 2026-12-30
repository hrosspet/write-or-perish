"""The closing turn of a live conversation in the task that writes every reply
(utils/live_call_closing.ClosingReply): its words come first and are spoken,
its tools run after them in silence, and it leaves nothing behind when there
is nothing to say. The harness of test_live_call_reply."""
import json
from unittest import mock

import pytest

from backend.tests.test_live_call_reply import (  # noqa: F401 (fixtures)
    _FakeSelf, _Provider, _ReplyRow, _build_chain, _fresh, _llm_task_mod,
    _resp, _texts, app, call, live, voice,
)
from backend.tests.test_live_streaming import _FakeAudio, _Tool, _chunks
from backend.extensions import db as _db
from backend.models import Draft, Node, UserArtifact
from backend.utils import language_marks, live_call, live_call_closing
from backend.utils.live_call_closing import CLOSING_MARKER, closing_mark
from backend.utils.live_call_text import end_note

WORDS = "Then sleep on it tonight. The letter can wait until Friday."


class _Unheard:
    """Where the task listens to nothing: after the closing words."""
    def __getattr__(self, name):
        return lambda *args: None


class _ProviderHere(_Provider):
    @classmethod
    def get_completion(cls, *args, listener=None, **kwargs):
        cls.listened.append(listener is not None)
        return super().get_completion(
            *args, listener=listener or _Unheard(), **kwargs)


@pytest.fixture(autouse=True)
def provider(call, monkeypatch):  # noqa: F811
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _ProviderHere)
    _Provider.listened = _ProviderHere.listened = []
    return _ProviderHere


def _closing(aloud=True):
    """A Voice thread with an entry and its closing turn's placeholder."""
    alice, _, entry, reply = _build_chain("voice")
    reply.tool_calls_meta = json.dumps(
        [{"name": CLOSING_MARKER, "call": "c", "aloud": aloud}])
    if aloud:
        reply.tts_task_status = "pending"
    _db.session.commit()
    return alice, entry, _ReplyRow(reply)


def _run(entry, reply, alice, **more):  # noqa: F811
    return _llm_task_mod.generate_llm_response(
        _FakeSelf(), entry.id, reply.id, "gpt-5", alice.id,
        source_mode="voice", closing=True, **more)


def _note_down(content="The letter is written.", **more):
    return {"id": "t1", "name": "update_artifact",
            "input": {"kind": "memory", "title": "Memory",
                      "updated_content": content, **more}}


READ = {"id": "t2", "name": "read_artifact", "input": {"kind": "todo"}}


def _memory():
    return [a.get_content() for a in UserArtifact.query.filter_by(
        kind="memory")]


def _spoken():
    return " ".join(text for text, _ in _FakeAudio.spoken).strip()


class TestTheTask:
    def test_its_words_first_then_its_tools_in_silence(self, call):  # noqa
        alice, entry, reply = _closing()
        call.config["SUPPORTED_MODELS"]["gpt-5"]["lowest_effort"] = "low"
        seen = {}

        def look(_listener):
            node = _fresh(reply.id)
            seen.update(status=node.llm_task_status, text=node.get_content(),
                        streamed=node.get_streaming_content())
        _Provider.reset([
            ([WORDS[:9], WORDS[9:], _Tool("update_artifact")],
             _resp(WORDS, tool_calls=[_note_down()])),
            ([look, "I have noted the letter."],
             _resp("I have noted the letter."))])
        result = _run(entry, reply, alice)
        assert result["status"] == "completed"
        # While the tools ran its words were there, and it wasn't over.
        assert seen == {"status": "processing", "text": WORDS,
                        "streamed": WORDS}
        node = _fresh(reply.id)
        assert node.get_content() == WORDS
        assert node.llm_task_status == node.tts_task_status == "completed"
        assert node.audio_tts_url and node.streaming_content is None
        assert _spoken() == WORDS
        assert _memory() == ["The letter is written."]
        assert _Provider.listened == [True, False]
        # One node, and it shows what was done.
        assert node.continuation_node_id is None
        assert Node.query.filter_by(parent_id=reply.id).count() == 0
        names = [m["name"] for m in json.loads(node.tool_calls_meta)]
        assert names == [CLOSING_MARKER, "update_artifact", "_mode"]
        # Every tool, medium effort, and its note at the end.
        sent = _Provider.sent[0]
        assert sent["effort"] == _Provider.sent[1]["effort"] == "medium"
        assert "update_artifact" in {t["name"] for t in sent["tools"]}
        assert _texts(sent)[-1][0].endswith(end_note())
        assert "[Mode: Voice." not in json.dumps(sent["messages"])

    def test_nothing_after_the_tools_is_a_finished_reply(self, call):  # noqa
        alice, entry, reply = _closing()
        _Provider.reset([
            ([WORDS, _Tool("update_artifact")],
             _resp(WORDS, tool_calls=[_note_down()])),
            ([], _resp(""))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.llm_task_status == "completed"
        assert node.get_content() == WORDS

    @pytest.mark.parametrize("said", [
        ["[nothing to add]"], ["[noth", "ing to", " add]"], ["Nothing to add."],
        [""]])
    def test_nothing_to_say_and_nothing_done(self, call, said):  # noqa: F811
        alice, entry, reply = _closing()
        text = "".join(said)
        _Provider.reset([
            ([*said, _Tool("read_artifact")], _resp(text, tool_calls=[READ])),
            ([], _resp(""))])
        _run(entry, reply, alice)
        assert _fresh(reply.id) is None
        assert _chunks(reply.id) == [] and _spoken() == ""

    def test_nothing_to_say_but_something_done(self, call):  # noqa: F811
        alice, entry, reply = _closing()
        text = "[nothing to add]"
        _Provider.reset([
            ([text, _Tool("update_artifact")],
             _resp(text, tool_calls=[_note_down()])),
            (["Done."], _resp("Done."))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == "(updating your memory…)"
        assert node.llm_task_status == "completed"
        assert closing_mark(node)["aloud"] is False
        assert node.tts_task_status is None and _spoken() == ""

    def test_the_tools_came_first(self, call):  # noqa: F811
        """Against its note: then what it writes after them are its words."""
        alice, entry, reply = _closing()
        _Provider.reset([
            ([_Tool("update_artifact")],
             _resp("", tool_calls=[_note_down()])),
            ([WORDS], _resp(WORDS))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == WORDS and _spoken() == WORDS
        assert node.tts_task_status == "completed"

    @pytest.mark.parametrize("after_a_tool", [True, False])
    def test_a_proposal_is_kept_and_not_spoken(
            self, call, after_a_tool):  # noqa: F811
        alice, entry, reply = _closing()
        card = ("### New Tasks\n- Post the letter\n\n"
                "### Note\nIt has waited long enough.")
        if after_a_tool:
            _Provider.reset([
                ([WORDS, _Tool("read_artifact")],
                 _resp(WORDS, tool_calls=[READ])),
                (["I looked at your list.\n\n", card],
                 _resp(f"I looked at your list.\n\n{card}"))])
        else:
            _Provider.reset([([WORDS + "\n", "\n##", card[2:]],
                              _resp(f"{WORDS}\n\n{card}"))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == f"{WORDS}\n\n{card}"
        assert _spoken() == WORDS
        assert Draft.query.filter_by(
            parent_id=node.id, label="todo_pending").count() == 1

    def test_not_aloud(self, call):  # noqa: F811
        alice, entry, reply = _closing(aloud=False)
        _Provider.reset([([WORDS], _resp(WORDS))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == WORDS and _spoken() == ""
        assert node.tts_task_status is None and _chunks(reply.id) == []

    def test_it_breaks_after_its_words(self, call):  # noqa: F811
        alice, entry, reply = _closing()
        _Provider.reset([
            ([WORDS, _Tool("update_artifact")],
             _resp(WORDS, tool_calls=[_note_down()])),
            *[([ValueError("down")], None)] * 4])
        with mock.patch.object(_llm_task_mod, "CONTINUATION_RETRY_DELAYS",
                               ()):
            result = _run(entry, reply, alice)
        assert result["status"] == "completed"
        node = _fresh(reply.id)
        assert node.llm_task_status == "completed"
        assert node.get_content() == WORDS and _spoken() == WORDS

    def test_what_it_was_written_from_is_marked_with_its_words(
            self, call):  # noqa: F811
        """A post from X is in the thread. Its words may stand in the closing
        words, also when the rest of the turn fails."""
        from backend.tests.test_training_key_own_rows import _train_user
        from backend.tests.test_x_api_no_train_marks import TWEET, _x_tweet
        alice, entry, reply = _closing()
        _train_user(alice)
        entry.set_content("What about {quote:%d}?" % _x_tweet(alice).id)
        entry.ai_usage = reply.ai_usage = "train"
        _db.session.commit()
        words = f"You wrote: {TWEET}."
        seen = []

        def look(_listener):
            node = _fresh(reply.id)
            seen.append((node.unlicensed_input, node.ai_usage))
            raise ValueError("down")
        _Provider.reset([
            ([words, _Tool("update_artifact")],
             _resp(words, tool_calls=[_note_down()])),
            *[([look], None)] * 4])
        keys = {"OPENAI_API_KEY_TRAIN": "t", "OPENAI_API_KEY_CHAT": "c"}
        with mock.patch.object(_llm_task_mod, "CONTINUATION_RETRY_DELAYS",
                               ()), mock.patch.dict(call.config, keys):
            _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_content() == words
        assert seen[0] == (node.unlicensed_input, node.ai_usage) == (
            "x_api", "chat")

    @pytest.mark.parametrize("approve", [True, False])
    def test_a_change_decided_while_it_runs(
            self, call, monkeypatch, approve):  # noqa: F811
        from backend.utils import foreign_text, tool_approvals
        monkeypatch.setattr(foreign_text, "history_by_others",
                            lambda *a, **k: ["reference"])
        alice, entry, reply = _closing()

        def decide(_listener):
            draft = Draft.query.filter_by(
                parent_id=reply.id, label="tool_pending").one()
            assert tool_approvals.claim(draft.id, alice.id)
            tool_approvals.decide(
                _db.session.get(Draft, draft.id), alice.id, approve)
            _db.session.commit()
        _Provider.reset([
            ([WORDS, _Tool("update_artifact")],
             _resp(WORDS, tool_calls=[_note_down()])),
            ([decide], _resp("", tool_calls=[READ])),
            ([], _resp("Noted."))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        done = next(m for m in json.loads(node.tool_calls_meta)
                    if m["name"] == "update_artifact")
        assert done["approval"] == ("approved" if approve else "rejected")
        assert tool_approvals.waiting_in_reply(node) == 0
        assert _memory() == (["The letter is written."] if approve else [])

    def test_no_words_at_all(self, call):  # noqa: F811
        """What was done is shown, and no speech is made of it."""
        alice, entry, reply = _closing()
        _Provider.reset([
            ([_Tool("update_artifact")], _resp("", tool_calls=[_note_down()])),
            ([], _resp(""))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert closing_mark(node)["aloud"] is False
        assert node.tts_task_status is None and _spoken() == ""

    def test_it_fails_before_a_word(self, call):  # noqa: F811
        alice, entry, reply = _closing()
        _Provider.reset([([ValueError("down")], None)])
        with pytest.raises(ValueError):
            _run(entry, reply, alice)
        assert _fresh(reply.id).llm_task_status == "failed"

    def test_the_next_conversation_reads_its_words_only(self, call):  # noqa
        """While it is still being written its placeholder is no word of
        Loore's; then its words are there."""
        alice, entry, reply = _closing()
        for words in (None, WORDS):
            if words:
                reply.set_content(words)
            chain = live_call_closing.without_unwritten(
                [entry, reply.node])
            assert (reply.node in chain) is bool(words)

    def test_an_answer_that_stop_has_cut_short(self, call):  # noqa: F811
        """The model is told that nobody spoke: Stop was pressed."""
        alice, entry, answer = _cut_short()
        closing = _db.session.get(Node, answer["closing"])
        _Provider.reset([([WORDS], _resp(WORDS))])
        _run(_db.session.get(Node, answer["answer"]), closing, alice)
        text = json.dumps(_Provider.sent[0]["messages"])
        assert "You were stopped here." in text
        assert "They began to speak here" not in text


def _cut_short():
    from backend.utils.interrupted import mark_stopped
    alice, _, entry, answer = _build_chain("voice")
    answer.set_content("It was a long week. The garden can wait.")
    answer.llm_task_status = "completed"
    answer.heard_chars = 19
    mark_stopped(answer)
    closing = Node(user_id=answer.user_id, human_owner_id=alice.id,
                   parent_id=answer.id, node_type="llm", llm_model="gpt-5",
                   llm_task_status="pending", privacy_level="private",
                   ai_usage="chat", tool_calls_meta=json.dumps(
                       [{"name": CLOSING_MARKER, "aloud": True}]))
    closing.set_content(live_call.PENDING_REPLY)
    _db.session.add(closing)
    _db.session.commit()
    return alice, entry, {"answer": answer.id, "closing": closing.id}


MARKED = "Dann schlaf dr\u00fcber. <lang cs>Dobrou noc</lang>, bis Freitag."
SHOWN = "Dann schlaf dr\u00fcber. Dobrou noc, bis Freitag."


class _Voice:
    """The speech of a node: keeps what it is given."""
    def __init__(self):
        self.given = []

    def feed(self, text):
        self.given.append(text)

    def close(self):
        self.given.append(None)


class TestLanguageMarks:
    """The marks around a passage in another language (language_marks): never
    shown, told to the voice, and kept in the stored text."""

    @pytest.mark.parametrize("size", [1, 7, 1000])
    @pytest.mark.parametrize("told", [True, False])
    def test_the_voice_is_told_and_nobody_is_shown_one(
            self, call, size, told):  # noqa: F811
        _, _, reply = _closing()
        voice, shown = _Voice(), []  # noqa: F811
        stream = live_call_closing.ClosingStream(
            _fresh(reply.id), speech=voice, show=False, tell_language=told)
        stream._writer = mock.Mock(feed=shown.append)
        for i in range(0, len(MARKED), size):
            stream.on_text(MARKED[i:i + size])
        stream.on_tool_call("update_artifact")
        stream.finish()
        assert "".join(shown) == SHOWN
        assert voice.given.pop() is None
        said = "".join(voice.given)
        assert said == (language_marks.tagged(MARKED) if told else SHOWN)

    @pytest.mark.parametrize("told", [True, False])
    @pytest.mark.parametrize("text", [
        "<lang en>[nothing to add]</lang>", "[nothing <lang en>to add]</lang>"])
    def test_a_mark_around_nothing_to_say_is_not_spoken(
            self, call, text, told):  # noqa: F811
        _, _, reply = _closing()
        voice, shown = _Voice(), []  # noqa: F811
        stream = live_call_closing.ClosingStream(
            _fresh(reply.id), speech=voice, show=False, tell_language=told)
        stream._writer = mock.Mock(feed=shown.append)
        for letter in text:
            stream.on_text(letter)
        stream.finish()
        assert shown == voice.given == []

    def test_the_stored_text_keeps_them(self, call):  # noqa: F811
        alice, entry, reply = _closing()
        card = "### New Tasks\n- <lang cs>Poslat dopis</lang>"
        _Provider.reset([
            ([MARKED, _Tool("update_artifact")],
             _resp(MARKED, tool_calls=[_note_down()])),
            ([], _resp(f"Here it is.\n\n{card}"))])
        _run(entry, reply, alice)
        node = _fresh(reply.id)
        assert node.get_raw_content() == f"{MARKED}\n\n{card}"
        assert node.get_content() == (
            f"{SHOWN}\n\n### New Tasks\n- Poslat dopis")
        assert _spoken() == SHOWN

    def test_words_that_were_not_streamed_are_told_too(
            self, call):  # noqa: F811
        _, _, reply = _closing()
        closing = live_call_closing.ClosingReply(
            _fresh(reply.id), 1, call.config, "gpt-5", lambda text: False)
        closing.stream(_fresh(reply.id), None, None, False, tell_language=True)
        closing.take(SHOWN, raw=MARKED)
        speech = mock.Mock(fed_chars=0)
        closing.speak(mock.Mock(node=lambda node_id: speech))
        speech.feed.assert_called_once_with(language_marks.tagged(MARKED))
