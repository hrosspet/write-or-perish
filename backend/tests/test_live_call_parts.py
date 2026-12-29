"""The pieces a live call is made of (docs/LIVE-CALL.md): the text rules,
the warm-up of the prompt cache, the providers' events, the realtime
engine's stop, and the shared data key."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.extensions import db as _db
from backend.models import APICostLog, Node, User
from backend.tests import test_realtime_speech as speech
from backend.tests.test_encrypt_file_atomically import kms  # noqa: F401
from backend.tests.test_provider_streaming import (  # noqa: F401
    MSGS, _anthropic_events, _event, _message, _oai_client, _oai_response,
    _Recorder, _streaming_client, providers,
)
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    _FakeSelf, _llm_task_mod, _mk_user, _resp, _ScriptedProvider, app,
)
from backend.utils import encryption, live_call_reply, live_call_turns
from backend.utils.language_marks import visible
from backend.utils.live_call import Call
from backend.utils.live_call_text import (
    HEARD_LINE, HEARD_LINE_AT_END, ListeningGate, call_note, heard_value,
    joined_words, new_words, with_heard_line, without_marker)
from backend.utils.markdown_cut import cut_markdown

TEXT = "One is here. Two follows it. Three ends."
# An answer of one sentence, as many are in a call.
ONE = ("That's a hard thing to see about yourself, and it probably told him "
       "more than you meant it to.")


# ── The text rules ───────────────────────────────────────────────────────

class TestHeard:
    @pytest.mark.parametrize("at, said, rest", [
        (22, "That's a hard thing to", "see about yourself, and it probably "
         "told him more than you meant it to."),
        (40, "That's a hard thing to see about yourself,",
         "and it probably told him more than you meant it to."),
        (60, "That's a hard thing to see about yourself, and it probably",
         "told him more than you meant it to."),
        (80, "That's a hard thing to see about yourself, and it probably told "
         "him more than you", "meant it to.")])
    def test_in_the_middle_of_a_sentence(self, at, said, rest):
        """The model reads the place that people see."""
        assert heard_value(ONE, at, cut=False) == at
        assert with_heard_line(ONE, at) == f"{said}\n{HEARD_LINE}\n{rest}"
        assert cut_markdown(ONE, at) == (said, rest)

    @pytest.mark.parametrize("marked, said, rest", [
        ("Read *about the ‖old bridge* now.",
         "Read *about the", "old bridge* now."),
        ("Read [the whole ‖story](https://a.b/c) now.",
         "Read [the whole", "story](https://a.b/c) now."),
        # No cut for people inside a code span: the same place here.
        ("Use `a code span‖ here` now.", "Use `a code span here`", "now."),
        ("- one two\n- three ‖four\n- five",
         "- one two\n- three", "four\n- five")])
    def test_in_marks_the_text_is_cut_as_it_is(self, marked, said, rest):
        at = marked.index("‖")
        assert with_heard_line(marked.replace("‖", ""), at) \
            == f"{said}\n{HEARD_LINE}\n{rest}"

    def test_the_line(self):
        assert with_heard_line(TEXT, 14) == (
            f"One is here.\n{HEARD_LINE}\nTwo follows it. Three ends.")
        assert with_heard_line(TEXT, 0) == f"{HEARD_LINE}\n{TEXT}"
        assert with_heard_line(TEXT, 40) == f"{TEXT}\n{HEARD_LINE_AT_END}"
        # Not interrupted, or nothing there.
        assert with_heard_line(TEXT, None) == TEXT
        assert with_heard_line("", 3) == ""

    @pytest.mark.parametrize("reply, said, rest", [
        ("You wrote: ‖<lang cs>Někde u mostu.</lang> What next?",
         "You wrote:", "<lang cs>Někde u mostu.</lang> What next?"),
        ("You wrote: <lang cs>Někde u mostu.</lang> ‖What next?",
         "You wrote: <lang cs>Někde u mostu.</lang>", "What next?"),
        ("You wrote: <lang cs>Někde ‖u mostu.</lang> What next?",
         "You wrote: <lang cs>Někde", "u mostu.</lang> What next?"),
        ("<lang cs>Řeka</lang> is a <lang de>Fluss</lang> or ‖a river.",
         "<lang cs>Řeka</lang> is a <lang de>Fluss</lang> or", "a river.")])
    def test_a_reply_with_language_marks(self, reply, said, rest):
        """The place counts the text people see; the model reads the marks."""
        stored = reply.replace("‖", "")
        at = visible(reply).index("‖")
        assert with_heard_line(stored, at) == f"{said}\n{HEARD_LINE}\n{rest}"
        assert cut_markdown(visible(stored), at) == (
            visible(reply).split("‖")[0].rstrip(), visible(reply).split("‖")[1])

    def test_the_same_bytes_every_time(self):
        assert len({with_heard_line(TEXT, 14) for _ in range(5)}) == 1

    def test_heard_to_its_end_is_not_interrupted(self):
        assert heard_value(TEXT, 40, cut=False) is None
        assert heard_value(TEXT, 38, cut=False) is None
        assert heard_value(TEXT, 14, cut=False) == 14
        # The place is an estimate: the last word may be missing, no more.
        assert heard_value(TEXT, TEXT.index("ends"), cut=False) is None
        assert heard_value(TEXT, 28, cut=False) == 28
        assert heard_value(ONE, ONE.index("to."), cut=False) is None
        assert heard_value(ONE, ONE.index("it to."), cut=False) == 88
        # Of one word nothing was heard, or all of it.
        assert heard_value("Yes.", 0, cut=False) == 0
        assert heard_value("Yes.", 4, cut=False) is None
        # It would have gone on: heard to where it was cut.
        assert heard_value(TEXT, 40, cut=True) == 40
        assert heard_value(TEXT, 999, cut=True) == 40


class TestGate:
    @pytest.mark.parametrize("text", [
        "[listening]", " \n[LISTENING] and more",
        "[2026-12-22 10:00 CET] [listening]"])
    def test_at_the_start(self, text):
        for size in (1, 3, len(text)):
            gate, passed = ListeningGate(), ""
            for i in range(0, len(text), size):
                passed += gate.feed(text[i:i + size])
            assert gate.listening and passed == gate.close() == ""

    @pytest.mark.parametrize("text, said", [
        ("Yes.", "Yes."), ("[list", "[list"), ("[listen up] Yes.",
                                               "[listen up] Yes."),
        ("Yes. [listening]", "Yes."), ("Yes. [listening] No.", "Yes. No."),
        ("See [1] and [li", "See [1] and [li"), ("a [b] c", "a [b] c")])
    def test_everything_else_passes(self, text, said):
        for size in (1, 2, 5, len(text)):
            gate, passed = ListeningGate(), ""
            for i in range(0, len(text), size):
                passed += gate.feed(text[i:i + size])
            assert " ".join((passed + gate.close()).split()) == said
            assert not gate.listening

    @pytest.mark.parametrize("text", [
        "[silent until stop]", "\n[Silent until STOP] I am here.",
        "[2026-12-29 10:00 CET] [silent until stop]"])
    def test_until_they_press_stop(self, text):
        for size in (1, 4, len(text)):
            gate, passed = ListeningGate(), ""
            for i in range(0, len(text), size):
                passed += gate.feed(text[i:i + size])
            assert passed == gate.close() == ""
            assert gate.until_stop and not gate.promised

    @pytest.mark.parametrize("text", [
        "[at stop] I'll prepare it when you press Stop.",
        "[At stop]\nI'll prepare it when you press Stop."])
    def test_a_promised_change_is_said_without_its_mark(self, text):
        for size in (1, 4, len(text)):
            gate, passed = ListeningGate(), ""
            for i in range(0, len(text), size):
                passed += gate.feed(text[i:i + size])
            assert (passed + gate.close()).strip() == (
                "I'll prepare it when you press Stop.")
            assert gate.promised
            assert not gate.listening and not gate.until_stop

    def test_later_in_an_answer_a_mark_is_only_left_out(self):
        gate = ListeningGate()
        said = gate.feed("Yes. [silent until stop] And [at stop] more.")
        assert " ".join((said + gate.close()).split()) == "Yes. And more."
        # A promise is one wherever it stands.
        assert gate.promised and not gate.until_stop
        assert without_marker("[at stop] Go on.") == "Go on."

    def test_without_marker(self):
        assert without_marker("Go on. [Listening]") == "Go on."
        assert without_marker("I am listening.") == "I am listening."


class TestJoinedWords:
    BEFORE = "I was at the river this morning. It was cold."

    @pytest.mark.parametrize("before, heard, text", [
        ("", "Hello.\n", "Hello."), ("Hello.", "", "Hello."),
        ("Hello.", "Hello.", "Hello."),
        # The whole again, longer, and heard a little differently.
        (BEFORE, "I was at the liver, this morning. It was cold. So low.",
         "I was at the liver, this morning. It was cold. So low."),
        # A first part cut off in a word.
        ("I was at the riv", "I was at the river this morning.",
         "I was at the river this morning."),
        # A sentence that the transcript left out, in the middle, at the
        # end, at the start.
        (BEFORE + " The water was so low.",
         "I was at the river this morning. The water was so low. Yes.",
         BEFORE + " The water was so low. Yes."),
        (BEFORE, "I was at the river this morning.", BEFORE),
        (BEFORE + " The water was so low.", "The water was so low. Yes.",
         BEFORE + " The water was so low. Yes."),
        # Other speech: after what was said before.
        (BEFORE, "The water was so low.", BEFORE + " The water was so low."),
        (BEFORE, "It was it was it was.", BEFORE + " It was it was it was."),
        ("Yes.", "No.", "Yes. No."),
    ])
    def test_nothing_said_before_disappears(self, before, heard, text):
        assert joined_words(before, heard) == text

    @pytest.mark.parametrize("before, heard, text", [
        # The last sentence was left out, and as much is new.
        (BEFORE + " The dog barked loudly.", BEFORE + " So I left early.",
         BEFORE + " The dog barked loudly. So I left early."),
        # The new sentence begins as the lost one.
        (BEFORE + " I went to the shop.", BEFORE + " I went to the doctor.",
         BEFORE + " I went to the shop. I went to the doctor."),
        (BEFORE + " I am tired. No.", BEFORE + " I don't know. Maybe.",
         BEFORE + " I am tired. No. I don't know. Maybe."),
        # One short word, at the start, in the middle, at the end.
        ("No. Yes. " + BEFORE, "No. " + BEFORE + " Low.",
         "No. Yes. " + BEFORE + " Low."),
        (BEFORE + " Yes. The water was so low.",
         BEFORE + " The water was so low.",
         BEFORE + " Yes. The water was so low."),
        (BEFORE + " No.", BEFORE + " Now we go.",
         BEFORE + " No. Now we go."),
        # Heard differently at the same place: once.
        (BEFORE + " And two more stones.",
         "I was at the liver this morning. It was cold. And 2 more stones. "
         "Yes.",
         "I was at the liver this morning. It was cold. And 2 more stones. "
         "Yes."),
    ])
    def test_a_lost_sentence_and_a_new_one(self, before, heard, text):
        assert joined_words(before, heard) == text

    def test_whatever_is_left_out(self):
        """Any sentences of the first are missing from the second, and any
        new ones follow: each is in the text, whole."""
        import random
        rng = random.Random(5)
        every = [
            "It was cold outside.", "The dog barked loudly.",
            "I was at the river this morning.", "No.", "Yes.", "Maybe.",
            "And then I went home.", "She said she would call me.",
            "I don't know what to do about it.", "The water was so low.",
            "It was a good day.", "It was a bad night.",
            "I went to the shop.", "I went to the doctor.",
            "My father is coming on Sunday.", "I am tired of it.",
            "He never says what he thinks.", "We talked about the money.",
            "We talked about the house and the garden.",
            "I think that I should sleep more.", "I think she is right."]
        for _ in range(1500):
            said = rng.sample(every, rng.randint(1, 9))
            first = said[:rng.randint(1, 6)]
            again = [s for s in first if rng.random() > 0.25]
            text = joined_words(" ".join(first),
                                " ".join(again + said[len(first):]))
            assert all(s in text for s in said), (first, again, said, text)

    @pytest.mark.parametrize("before, heard, new", [
        ("", "Hello.", "Hello."), ("Hello.", "", ""),
        (BEFORE, BEFORE, ""), (BEFORE, BEFORE + " So low.", "So low."),
        (BEFORE, "I was at the liver this morning. It was cold. So low.",
         "So low."),
        ("I was at the riv", "I was at the river this morning.",
         "this morning."),
        (BEFORE, "Something else.", "Something else."),
        ("a b " * 500 + "It was so.", "a b " * 500 + "It was so. Yes.",
         "Yes."),
    ])
    def test_only_what_is_new(self, before, heard, new):
        assert new_words(before, heard) == new

    def test_a_long_text_with_many_differences_at_once(self):
        import time
        old, new = [], []
        for n in range(1500):
            same = f"one{n} two{n} three{n} four{n} five{n}."
            old += [same, f"only{n} the{n} first{n} has{n}."]
            new += [same, f"and{n} this{n} the{n} second{n}."]
        started = time.process_time()
        text = joined_words(" ".join(old), " ".join(new))
        assert time.process_time() - started < 1.5
        assert all(s in text for s in old + new)

    @pytest.mark.parametrize("before, heard", [
        ("no " * 20000, "no, " * 25000),
        ("a b " * 10000, "b a " * 10000),
        # Pieces of a long text with nothing but repetition between.
        (" ".join(f"u{k} v{k} w{k} x{k} " + "a b b " * 130
                  for k in range(60)),
         " ".join(f"u{k} v{k} w{k} x{k} " + "b a a b " * 97
                  for k in range(60))),
    ])
    def test_two_long_repetitive_texts_at_once(self, before, heard):
        import time
        started = time.process_time()
        text = joined_words(before, heard)
        assert time.process_time() - started < 1.5
        assert len(text) >= max(len(before.strip()), len(heard.strip()))

    def test_a_long_text_heard_again(self):
        """Ten minutes, heard a little differently, one sentence left out
        and something new at the end."""
        import random
        rng = random.Random(3)
        old = [f"word{rng.randrange(700)}" for _ in range(1500)]
        new = [w if n % 23 else f"other{n}" for n, w in enumerate(old)]
        del new[700:710]
        text = joined_words(" ".join(old), " ".join(new + ["and", "more."]))
        words = text.split()
        assert len(words) == 1502 and words[-1] == "more."
        assert " ".join(old[700:710]) in text
        # Only what is new, after a long text: behind it.
        assert joined_words(" ".join(old), "And one more thing.") == (
            " ".join(old) + " And one more thing.")

    def test_the_end_of_a_long_text_again(self):
        old = "a b " * 500 + "and so it was that day"
        assert joined_words(old, "and so it was that day and after"
                            ) == old + " and after"


def test_the_note_is_in_brackets_and_never_changes():
    note = call_note()
    assert note.startswith("[Mode: Live conversation. ")
    assert note.endswith("]")
    assert "[listening]" in note and "[silent until stop]" in note
    assert "[at stop]" in note and call_note() is note
    # Where there are no tools, nothing is promised.
    without = call_note(tools=False)
    assert without is call_note(tools=False)
    assert "[at stop]" not in without and "press Stop, and get" in without
    assert "{" not in note + without


# ── The providers' events ────────────────────────────────────────────────

class _Watcher(_Recorder):
    def __init__(self, leave_at=None):
        super().__init__()
        self.kinds, self.leave_at = [], leave_at

    def on_event(self, event):
        self.kinds.append(event.type)
        if event.type == self.leave_at:
            raise live_call_reply._Left()


class TestEvents:
    def test_anthropic(self, providers, monkeypatch):  # noqa: F811
        monkeypatch.setattr(providers, "Anthropic", _streaming_client(
            [(_anthropic_events(["Hi"]), _message())], []))
        watcher = _Watcher()
        providers.LLMProvider._call_anthropic(
            "m", MSGS, "k", listener=watcher)
        assert watcher.kinds[0] == "content_block_delta"
        assert watcher.events == [("text", "Hi")]

    def test_openai(self, providers, monkeypatch):  # noqa: F811
        monkeypatch.setattr(providers, "OpenAI", _oai_client([[
            _event("response.created"),
            _event("response.output_text.delta", delta="Hi"),
            _event("response.completed", response=_oai_response())]], []))
        watcher = _Watcher()
        providers.LLMProvider._call_openai("m", MSGS, "k", listener=watcher)
        assert watcher.kinds == ["response.created",
                                 "response.output_text.delta",
                                 "response.completed"]

    @pytest.mark.parametrize("provider", ["Anthropic", "OpenAI"])
    def test_leaving_ends_the_call_without_a_retry(
            self, providers, monkeypatch, provider):  # noqa: F811
        calls = []
        if provider == "Anthropic":
            monkeypatch.setattr(providers, provider, _streaming_client(
                [(_anthropic_events(["Hi"]), _message())] * 2, calls))
            call, kind = (providers.LLMProvider._call_anthropic,
                          "content_block_delta")
        else:
            monkeypatch.setattr(providers, provider, _oai_client(
                [[_event("response.created")]] * 2, calls))
            call, kind = (providers.LLMProvider._call_openai,
                          "response.created")
        with pytest.raises(live_call_reply._Left):
            call("m", MSGS, "k", listener=_Watcher(leave_at=kind))
        assert len(calls) == 1


# ── The use of a call that was stopped ───────────────────────────────────

class TestUse:
    def test_openai_says_nothing_until_the_end(self, app):  # noqa: F811
        alice = _mk_user("alice", approved=True)
        _db.session.commit()
        usage = live_call_reply._Usage()
        assert usage.response(4000, alice.id, "gpt-5") is None   # not begun
        usage.note(_event("response.created"))
        usage.chars = 400
        got = usage.response(4000, alice.id, "gpt-5")
        assert got["input_tokens"] == 1000 and got["output_tokens"] >= 100
        # Better: as the person's last reply by this model went.
        _db.session.add(APICostLog(
            user_id=alice.id, model_id="gpt-5", request_type="conversation",
            prompt_chars=1000, input_tokens=300, cache_read_tokens=150,
            output_tokens=1, cost_microdollars=1))
        _db.session.commit()
        got = usage.response(4000, alice.id, "gpt-5")
        assert (got["input_tokens"], got["cached_tokens"]) == (1200, 600)


# ── The warm-up ──────────────────────────────────────────────────────────

@pytest.fixture
def warm(app, monkeypatch):  # noqa: F811
    """An account on an Anthropic model; what the warm-up sends."""
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY_CHAT", "ant")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY_TRAIN", "ant")
    monkeypatch.setitem(app.config, "LIVE_CALL_EFFORT", "low")
    monkeypatch.setitem(app.config, "SUPPORTED_MODELS", {
        **app.config["SUPPORTED_MODELS"],
        "claude-test": {"provider": "anthropic", "api_model": "claude-x",
                        "lowest_effort": "low"}})
    from backend.utils import llm_nodes
    monkeypatch.setattr(llm_nodes, "voice_turn_model",
                        lambda parent, user, sent=None: "claude-test")
    sent = []

    def _call_anthropic(api_model, messages, api_key, **kw):
        sent.append((messages, kw))
        return _resp("x")
    monkeypatch.setattr(_ScriptedProvider, "_call_anthropic",
                        staticmethod(_call_anthropic), raising=False)
    app.sent = sent
    return app


def _alice():
    alice = _mk_user("alice", approved=True, plan="alpha",
                     default_ai_usage="chat")
    _mk_user("claude-test", twitter_id="llm-claude-test")
    _db.session.commit()
    return alice


class _Redis(dict):
    def setex(self, key, ttl, value):
        self[key] = value


def test_the_first_turn_of_a_new_call_begins_with_the_warmed_bytes(
        warm, monkeypatch):
    """Also in an account whose prompt holds its last entries: their
    window names the moment it was written, so the first turn takes the
    text the warm-up made."""
    from backend.routes import export_data
    from backend.utils import prompt_cache
    renders = _Redis()
    monkeypatch.setattr(prompt_cache, "_client", lambda config: renders)

    class _Clock(datetime):
        ticks = 0

        @classmethod
        def utcnow(cls):
            cls.ticks += 1
            return datetime(2026, 12, 22, 9, 30) + timedelta(
                minutes=cls.ticks)
    monkeypatch.setattr(export_data, "datetime", _Clock)
    alice = _alice()
    earlier = Node(user_id=alice.id, human_owner_id=alice.id,
                   node_type="user", privacy_level="private",
                   ai_usage="chat", token_count=3,
                   created_at=datetime(2026, 12, 20))
    earlier.set_content("An earlier entry.")
    _db.session.add(earlier)
    _db.session.commit()
    call = Call("c", alice.id, datetime(2026, 12, 22, 9, 30, 5))
    result = _llm_task_mod.prewarm_live_call(
        alice.id, call.started.isoformat())
    assert result["status"] == "ok"
    # Nothing of the thread to come is left.
    assert Node.query.count() == 1
    assert [r.request_type for r in APICostLog.query] == ["cache_warm"]
    (messages, sent), = warm.sent
    assert sent["effort"] == "low" and sent["max_tokens"] == 1
    assert {t["name"] for t in sent["tools"]} <= _llm_task_mod.RETRIEVAL_TOOLS

    alice = _db.session.get(User, alice.id)
    entry = live_call_turns.new_entry(call, alice, "Hello there.", None)
    reply = Node(user_id=User.query.filter_by(
        username="claude-test").one().id, human_owner_id=alice.id,
        parent_id=entry.id, node_type="llm", llm_model="claude-test",
        llm_task_status="pending", privacy_level="private", ai_usage="chat")
    reply.set_content("...")
    _db.session.add(reply)
    _db.session.commit()
    calls = []

    def get_completion(model_id, messages, api_keys, **kw):
        calls.append((messages, kw))
        return _resp("Hello.")
    monkeypatch.setattr(_ScriptedProvider, "get_completion",
                        staticmethod(get_completion))
    monkeypatch.setattr(live_call_reply, "MODEL_CALL_THREADED", False)
    for name in ("_start_voice_tts_stream", "_dispatch_voice_tts"):
        monkeypatch.setattr(_llm_task_mod, name, lambda *a, **k: None)
    _llm_task_mod.generate_llm_response(
        _FakeSelf(), entry.id, reply.id, "claude-test", alice.id,
        source_mode="voice", call={"started": call.started.isoformat()})
    (turn, turn_kw), = calls
    assert "**Export Date:**" in messages[0]["content"][0]["text"]
    assert turn[0] == messages[0]
    # It is the thread's own from now on, for a reply after the call too.
    root = _db.session.get(Node, entry.parent_id)
    variant = _llm_task_mod._system_render_variant(root, alice.id)
    assert prompt_cache.get_cached_render(
        {}, root, variant).text == messages[0]["content"][0]["text"]
    assert (turn_kw["tools"], turn_kw["effort"]) == (
        sent["tools"], sent["effort"])


def test_a_thread_that_goes_on(warm):
    alice = _alice()
    call = Call("c", alice.id, datetime(2026, 12, 22, 9, 30, 5))
    entry = live_call_turns.new_entry(call, alice, "Hello there.", None)
    _db.session.commit()
    entry_id = entry.id
    _llm_task_mod.prewarm_live_call(
        alice.id, datetime.utcnow().isoformat(), entry_id)
    (messages, _), = warm.sent
    assert len(messages) == 1
    assert Node.query.count() == 2


def test_no_warm_where_ai_may_not_read(warm):
    alice = _alice()
    alice.default_ai_usage = "none"
    _db.session.commit()
    result = _llm_task_mod.prewarm_live_call(
        alice.id, datetime.utcnow().isoformat())
    assert result == {"status": "skipped", "reason": "ai_usage"}
    _db.session.rollback()
    assert not warm.sent and Node.query.count() == 0


def test_whose_first_node_takes_the_warmed_text(warm):
    """Only the call's own first node, as it was made, with the versions
    the warm-up rendered."""
    alice = _alice()
    call = Call("c", alice.id, datetime(2026, 12, 22, 9, 30, 5))
    entry = live_call_turns.new_entry(call, alice, "Hello there.", None)
    _db.session.commit()
    root = _db.session.get(Node, entry.parent_id)
    reply = live_call_reply.CallReply(
        warm, SimpleNamespace(id=1, content="x", tool_calls_meta=None),
        alice.id, "claude-test", {"started": call.started.isoformat()})
    key = reply.render_key(root)
    assert key.updated_at == call.started and "prompt=" in key.id
    assert key.id.startswith(f"call:{alice.id}:")
    # Another call's thread; a prompt that was edited since.
    reply.started = datetime(2026, 12, 22, 9, 31)
    assert reply.render_key(root) is None
    reply.started = call.started
    root.updated_at = datetime(2026, 12, 22, 9, 32)
    assert reply.render_key(root) is None


# ── The parts of the speech ──────────────────────────────────────────────

class TestSpeechAsReceived:
    @staticmethod
    def _client(body):
        """The Speech API's streamed answer."""
        class _Resp:
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def iter_bytes(self):
                yield body[:1000]
                yield body[1000:]
        client = SimpleNamespace()
        client.with_options = lambda **kw: client
        client.audio = SimpleNamespace(speech=SimpleNamespace(
            with_streaming_response=SimpleNamespace(
                create=lambda **kw: _Resp())))
        return client

    @pytest.fixture
    def mp3(self, tmp_path):
        from pydub import AudioSegment
        path = tmp_path / "a.mp3"
        AudioSegment.silent(2000, frame_rate=24000).export(
            str(path), format="mp3", bitrate="128k")
        return path.read_bytes()

    def test_known_before_it_is_decoded(self, tmp_path, mp3, monkeypatch):
        from backend.tasks import tts
        monkeypatch.setattr(tts, "_decode_mp3", None)
        part = tts.synthesize_to_file(
            self._client(mp3), "words", tmp_path / "p.mp3",
            stop=lambda: False)
        assert abs(len(part) - 2000) < 120
        assert (tmp_path / "p.mp3").read_bytes() == mp3
        assert abs(len(part.decoded()) - len(part)) < 120

    def test_the_parts_are_joined(self, tmp_path, mp3):
        from backend.tasks import tts
        from backend.utils.tts_stream import OpenAITTSAudio
        part = tts.SpeechAsReceived(mp3)
        OpenAITTSAudio.join([part, part.decoded()], tmp_path / "all.mp3")
        size = (tmp_path / "all.mp3").stat().st_size
        assert abs(size / tts.TTS_MP3_BYTES_PER_SEC - 4) < 0.3

    def test_an_answer_that_is_no_audio(self, tmp_path, monkeypatch):
        from backend.tasks import tts
        monkeypatch.setattr(tts, "TTS_SLOW_RETRIES", 0)
        with pytest.raises(tts.TTSCallFailed):
            tts.synthesize_to_file(
                self._client(b'{"error": "no"}' * 100), "words",
                tmp_path / "p.mp3", stop=lambda: False)

    def test_a_seam_inside_a_sentence_has_a_short_pause(self):
        """Silence, voice, silence: only silence goes, in whole frames."""
        import io
        from backend.tasks import tts
        from pydub import AudioSegment
        from pydub.generators import Sine
        quiet = AudioSegment.silent(duration=900, frame_rate=24000)
        voice = Sine(220).to_audio_segment(duration=1500).set_frame_rate(24000)
        out = io.BytesIO()
        (quiet + voice + quiet).set_channels(1).export(
            out, format="mp3", bitrate="128k",
            parameters=["-write_xing", "0", "-id3v2_version", "0"])
        part = tts.SpeechAsReceived(out.getvalue())
        if len(part.data) % tts.MP3_FRAME_BYTES:
            pytest.skip("this ffmpeg writes other frames")
        end = part.without_silence(end=True)
        assert 500 < len(part) - len(end) < 800
        assert part.data.startswith(end.data)
        both = part.without_silence(start=True, end=True)
        assert end.data.endswith(both.data)
        assert 600 < len(end) - len(both) < 900
        assert 1500 < len(both.decoded()) < 2100

    def test_what_is_not_made_of_such_frames_stays(self):
        from backend.tasks import tts
        part = tts.SpeechAsReceived(b"ID3 something else" * 100)
        assert part.without_silence(start=True, end=True) is part

    @pytest.mark.parametrize("all_silent", [True, False])
    def test_silence_that_cannot_be_told(self, monkeypatch, all_silent):
        import subprocess
        from backend.tasks import tts

        def run(*args, **kw):
            if all_silent:
                return SimpleNamespace(stdout=bytes(16000))
            raise subprocess.TimeoutExpired("ffmpeg", 3)
        monkeypatch.setattr(subprocess, "run", run)
        frame = b"\xff\xf3" + bytes(tts.MP3_FRAME_BYTES - 2)
        part = tts.SpeechAsReceived(frame * 50)
        assert part.without_silence(start=True, end=True).data == part.data

    def test_a_closing_silence(self, tmp_path, mp3):
        from backend.tasks import tts
        whole = tts.synthesize_to_file(
            self._client(mp3), "words", tmp_path / "p.mp3",
            section_end=True, stop=lambda: False)
        assert len(whole) > 2000


# ── The first part ends with a clause ────────────────────────────────────

class TestFirstClause:
    @staticmethod
    def _chunks(text, clause_after=60, step=4):
        """What is cut while the text arrives, and the rest."""
        from backend.utils.tts_stream_text import ChunkPlanner
        planner = ChunkPlanner(40, clause_after)
        out = []
        for i in range(0, len(text), step):
            planner.add([("text", text[i:i + step])])
            chunk = planner.take(318, jit=True,
                                 min_chars=80 if planner.cut else 40)
            if chunk is not None:
                out.append(chunk)
        planner.close()
        while (chunk := planner.take(318)) is not None:
            out.append(chunk)
        return out

    @pytest.mark.parametrize("first, rest", [
        ("Just look at the crack under good light tonight,",
         "write down what you see, and then go to bed."),
        ("There are two things you keep coming back to this week:",
         "the letters and the student who stopped coming."),
        ("You said it again as if it were nothing at all —",
         "and I'm not sure that it is nothing to you."),
        ("Yes. If the voice says the owner won't forgive you,",
         "I'd ask whose voice that is, because it isn't hers."),
    ])
    def test_cut_at_a_clause(self, first, rest):
        chunks = self._chunks(f"{first} {rest}")
        assert [c.text for c in chunks] == [first, rest]
        assert [c.clause_end for c in chunks] == [True, False]
        # In Voice never.
        assert not any(c.clause_end for c in self._chunks(
            f"{first} {rest}", clause_after=None))

    def test_a_sentence_end_comes_first(self):
        text = ("That sounds like a long day in the workshop. "
                "Which of the letters is the oldest, and who wrote it?")
        chunks = self._chunks(text)
        assert chunks[0].text.endswith("workshop.")
        assert not chunks[0].clause_end

    @pytest.mark.parametrize("text", [
        # A number, a quotation, brackets, a capital, the same word again.
        "The measurements that you wrote down this morning were 12, 14 and "
        "19 of them in all",
        'What you told me on that evening was "I can do it alone, and I '
        'will do it alone" and then',
        "What you told me on that evening was “I can do it alone, and I "
        "will do it alone” and then",
        "The people you wrote about in the last weeks (your father, your "
        "friend and also the owner) are",
        "The people that you have written about in these weeks are Lin, "
        "Oskar and also your friend",
        "What you told me about that evening was no, no and once again no "
        "without any other word",
        # Too early, and none at all.
        "Well, the thing that you describe there is one that I have heard "
        "from you before today",
        "-" * 70 + ", and so on it goes for a while longer than this",
    ])
    def test_not_there(self, text):
        assert not any(c.clause_end for c in self._chunks(text + " end."))

    def test_only_the_first_part(self):
        text = ("Just look at the crack under good light tonight, write down "
                "what you see there and what you would want to check in "
                "daylight, and then go to bed, because that way tomorrow "
                "starts with a plan and not with the letters, which can wait")
        assert [c.clause_end for c in self._chunks(text)] == [True, False]


# ── The realtime engine ──────────────────────────────────────────────────

class TestRealtime:
    def test_a_reading_is_given_up_and_paid_once(self):
        server = speech.FakeServer(speech.good(), speech.good())
        speaker = speech.speaker(server)
        looks = []

        def stop():
            looks.append(1)
            return len(looks) > 4
        speaker.stop = stop
        with pytest.raises(speech.rs.RealtimeStopped):
            speaker.speak(speech.TEXT)
        (reading, accepted), = speaker.billed
        assert accepted is False and 0 < reading.seconds < 5
        assert len(server.sent("response.create")) == 1
        assert server.sent("response.cancel")
        assert server.connections[0].closed

    def test_connected_ahead(self):
        server = speech.FakeServer(speech.good())
        speaker = speech.speaker(server)
        speaker.stop = lambda: False
        speaker.open()
        assert len(server.connections) == 1
        assert speaker.speak(speech.TEXT).seconds > 5
        assert len(server.connections) == 1

    def test_a_silent_server_still_times_out(self):
        server = speech.FakeServer([])
        speaker = speech.speaker(server, attempts=1)
        clock = server.clock
        real = speech.FakeWS.recv

        def recv(self, timeout=None):
            clock.t += timeout
            return real(self, timeout)
        speaker.stop = lambda: False
        speech.FakeWS.recv = recv
        try:
            with pytest.raises(speech.rs.RealtimeSpeechFailed):
                speaker.speak(speech.TEXT)
        finally:
            speech.FakeWS.recv = real


# ── One data key for a call ──────────────────────────────────────────────

def test_a_file_under_the_calls_key(kms, tmp_path):  # noqa: F811
    asked = []

    def wrap(dek):
        asked.append(1)
        return b"wrapped:" + dek
    kms.setattr(encryption, "_wrap_dek", wrap)
    pair = encryption.new_dek()
    text = encryption.encrypt_with_dek("words", pair)
    for n in range(3):
        path = tmp_path / f"part_{n}.mp3"
        path.write_bytes(b"sound %d" % n)
        out = encryption.encrypt_file(str(path), dek=pair)
        assert not path.exists()
        assert encryption.decrypt_file(out) == b"sound %d" % n
    assert len(asked) == 1
    # The worker takes the key from what the web server stored.
    assert encryption.dek_of(text) == pair


def test_the_reply_never_goes_without_a_key(kms, monkeypatch):  # noqa: F811
    """Encryption on, and the placeholder's key not to be had: a new one,
    never text stored as it is."""
    kms.setattr(encryption, "_wrap_dek", lambda dek: b"wrapped:" + dek)
    node = SimpleNamespace(id=1, content="plain", tool_calls_meta=None)
    fake_app = SimpleNamespace(config={"SUPPORTED_MODELS": {}})
    reply = live_call_reply.CallReply(
        fake_app, node, 1, "m", {"started": "2026-12-22T09:30:05"})
    assert reply.dek is not None
    assert encryption.is_encrypted(
        encryption.encrypt_with_dek("words", reply.dek))
