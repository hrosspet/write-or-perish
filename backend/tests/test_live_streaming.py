"""Replies shown — and in voice, spoken — while they are written (#367).

Runs the real generate_llm_response on the test_retrieval_loop harness,
with a provider stand-in that feeds the listener before returning."""
import httpx
import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    _FakeSelf, _build_chain, _db, _fresh, _llm_task_mod, _resp, app,
    real_providers)
from backend.models import APICostLog, Draft, TTSChunk
from backend.utils import llm_stream, tts_stream
from backend.utils.llm_stream import CUT_OFF_NOTE

generate_llm_response = _llm_task_mod.generate_llm_response


class _Tool:
    def __init__(self, name):
        self.name = name


class _LiveProvider:
    """Each call replays a script: text pieces go to the listener, a _Tool
    announces a tool call, a callable runs mid-stream (to look at the
    database), an Exception is raised; then the response is returned."""
    scripts = []
    calls = 0

    @classmethod
    def reset(cls, scripts):
        cls.scripts = list(scripts)
        cls.calls = 0

    @classmethod
    def get_completion(cls, model_id, messages, api_keys, tools=None,
                       listener=None, **kwargs):
        cls.calls += 1
        pieces, response = cls.scripts.pop(0)
        for piece in pieces:
            if isinstance(piece, Exception):
                raise piece
            if isinstance(piece, _Tool):
                listener.on_tool_call(piece.name)
            elif callable(piece):
                piece(listener)
            else:
                listener.on_text(piece)
        response = dict(response)
        response["cache_comparison_sent"] = False
        return response


@pytest.fixture
def live(app, monkeypatch):  # noqa: F811 (the imported fixture)
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _LiveProvider)
    monkeypatch.setattr(llm_stream, "PARTIAL_WRITE_INTERVAL_SECS", 0)
    monkeypatch.setattr(_llm_task_mod, "CONTINUATION_RETRY_DELAYS", ())
    return app


def _run(user_node, llm_node, alice, mode="textmode"):
    return generate_llm_response(
        _FakeSelf(), user_node.id, llm_node.id, "gpt-5", alice.id,
        source_mode=mode)


def test_partial_text_is_on_the_node_while_it_streams(live):
    alice, _, user_node, llm_node = _build_chain("textmode")
    seen = {}

    def mark(_listener):
        seen["before"] = _fresh(llm_node.id).updated_at

    def look(_listener):
        node = _fresh(llm_node.id)
        seen["partial"] = node.get_streaming_content()
        seen["content"] = node.get_content()
        seen["updated_at"] = node.updated_at

    _LiveProvider.reset([(
        [mark, "[2026-09-28 10:00 UTC] Hello ", "wor", "ld. See {quo", look,
         "te:1} more."],
        _resp("[2026-09-28 10:00 UTC] Hello world. See {quote:1} more."),
    )])
    _run(user_node, llm_node, alice)

    # The display text: edge stamp dropped, half a marker held back.
    assert seen["partial"] == "Hello world. See "
    assert seen["content"] == "[LLM response generation pending...]"
    # Partial writes don't bump updated_at (the embedding sweep keys on it).
    assert seen["updated_at"] == seen["before"]
    node = _fresh(llm_node.id)
    assert node.streaming_content is None
    assert node.get_content() == "Hello world. See {quote:1} more."
    assert node.llm_task_status == "completed"


def test_a_restart_clears_the_partial_text(live):
    alice, _, user_node, llm_node = _build_chain("textmode")
    seen = {}

    def restart(listener):
        assert listener.on_restart() is True
        seen["after_restart"] = _fresh(llm_node.id).streaming_content

    _LiveProvider.reset([(["Half a thou", restart, "Full reply."],
                          _resp("Full reply."))])
    _run(user_node, llm_node, alice)
    assert seen["after_restart"] is None
    assert _fresh(llm_node.id).get_content() == "Full reply."


def test_failure_after_text_completes_as_cut_off(live):
    alice, _, user_node, llm_node = _build_chain("textmode")
    _LiveProvider.reset([(["Half a rep", httpx.RemoteProtocolError("peer")],
                          None)])
    _run(user_node, llm_node, alice)
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == "Half a rep" + CUT_OFF_NOTE
    assert node.streaming_content is None
    # The call never completed: no usage to log.
    assert APICostLog.query.filter_by(
        request_type="conversation").count() == 0


def test_account_failure_after_text_says_why_not_ask_again(
        live, real_providers):  # noqa: F811
    # Asking again won't get the rest of a reply cut off for an account
    # reason (#369): the note (also spoken in voice) gives the user's
    # message instead.
    alice, _, user_node, llm_node = _build_chain("textmode")
    err = real_providers.ProviderAccountError("Anthropic", "usage_cap", "m")
    _LiveProvider.reset([(["Half a rep", err], None)])
    _run(user_node, llm_node, alice)
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == (
        "Half a rep\n\n*(The reply was cut off here. AI replies are "
        "temporarily unavailable. This is a problem on Loore's side, not "
        "yours, and it has been reported.)*")


def test_non_provider_error_after_text_still_fails(live):
    # Only the model call failing leaves a cut-off reply; anything else
    # (a bug, the task's time limit) fails the node as before.
    alice, _, user_node, llm_node = _build_chain("textmode")
    _LiveProvider.reset([(["Half a rep", RuntimeError("bug")], None)])
    with pytest.raises(RuntimeError):
        _run(user_node, llm_node, alice)
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.streaming_content is None


def test_cut_off_todo_block_is_not_proposed(live):
    alice, _, user_node, llm_node = _build_chain("textmode")
    _LiveProvider.reset([(
        ["Updates:\n\n### New Tasks\n- write the int",
         httpx.RemoteProtocolError("peer")], None)])
    _run(user_node, llm_node, alice)
    assert _fresh(llm_node.id).llm_task_status == "completed"
    assert Draft.query.filter_by(label="todo_pending").count() == 0


def test_partial_text_failure_does_not_touch_the_reply(live, monkeypatch):
    # The listener is best-effort: a failed partial write (a KMS wrap,
    # the UPDATE) stops the live text, never the model call.
    def boom(self):
        raise RuntimeError("kms down")
    monkeypatch.setattr(llm_stream.PartialTextWriter, "flush", boom)
    alice, _, user_node, llm_node = _build_chain("textmode")
    _LiveProvider.reset([(["All of ", "the reply."],
                          _resp("All of the reply."))])
    _run(user_node, llm_node, alice)
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == "All of the reply."
    assert APICostLog.query.filter_by(
        request_type="conversation").count() == 1


def test_failure_before_any_text_still_fails(live):
    alice, _, user_node, llm_node = _build_chain("textmode")
    _LiveProvider.reset([([RuntimeError("overloaded")], None)])
    with pytest.raises(RuntimeError):
        _run(user_node, llm_node, alice)
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.streaming_content is None


def test_streaming_off_writes_no_partial_text(live, monkeypatch):
    live.config["STREAMING_REPLIES"] = False
    try:
        alice, _, user_node, llm_node = _build_chain("textmode")
        seen = {}
        _LiveProvider.reset([(
            [lambda listener: seen.setdefault("listener", listener)],
            _resp("Done."))])
        _run(user_node, llm_node, alice)
        assert seen["listener"] is None
    finally:
        live.config["STREAMING_REPLIES"] = True


# ── Voice: spoken while written ──────────────────────────────────────────

class _Segment:
    def __init__(self, text):
        self.text = text


class _FakeAudio:
    """The audio side of a voice turn (utils/tts_stream.OpenAITTSAudio):
    like the real one, it records each part's cost as it makes it (the
    speech engine does, #848), when it was given the turn's user."""
    spoken = []

    def __init__(self, api_key=None, user_id=None):
        self.user_id = user_id

    def synthesize(self, text, path, section_end, mark=None):
        _FakeAudio.spoken.append((text, section_end))
        if mark:
            mark("tts_first_byte")
        path.write_bytes(b"mp3")
        if mark:
            mark("tts_last_byte")
        segment = _Segment(text)
        if self.user_id is not None:
            from backend.tasks.tts import log_tts_cost
            log_tts_cost(self.user_id, self.duration(segment))
        return segment

    @staticmethod
    def duration(segment):
        return len(segment.text) * 0.062

    @staticmethod
    def join(segments, path):
        path.write_bytes(b"mp3" * len(segments))


@pytest.fixture
def voice(live, monkeypatch, tmp_path):
    monkeypatch.setenv("AUDIO_STORAGE_PATH", str(tmp_path))
    monkeypatch.setattr(tts_stream, "OpenAITTSAudio", _FakeAudio)
    monkeypatch.setattr(_llm_task_mod, "TTS_STREAM_THREADED", False)
    batch = []
    monkeypatch.setattr(_llm_task_mod, "_dispatch_voice_tts",
                        lambda node_id, user_id: batch.append(node_id))
    live.config["STREAMING_VOICE_TTS"] = True
    _FakeAudio.spoken = []
    yield batch
    live.config["STREAMING_VOICE_TTS"] = False


def _chunks(node_id):
    return TTSChunk.query.filter_by(node_id=node_id).order_by(
        TTSChunk.chunk_index).all()


def test_voice_turn_is_spoken_through_a_tool_round(voice):
    alice, _, user_node, llm_node = _build_chain("voice")
    seen = {}

    def look(_listener):
        seen["tts"] = _fresh(llm_node.id).tts_task_status

    answer = ("# Plan\nFirst do this. Then that.\n\n"
              "### Completed\n- old task\n### Note\nNice work.\n"
              "## Later\nThe rest.")
    _LiveProvider.reset([
        (["Let me check your list.", look, _Tool("read_artifact")],
         _resp("Let me check your list.", tool_calls=[{
             "id": "t1", "name": "read_artifact", "input": {"kind": "todo"}}])),
        ([answer[:9], answer[9:40], answer[40:]], _resp(answer)),
    ])
    _run(user_node, llm_node, alice, mode="voice")

    assert seen["tts"] == "processing"   # the browser can attach early
    assert voice == []                   # no batch TTS dispatched
    interim = _fresh(llm_node.id)
    answer_node = _fresh(interim.continuation_node_id)
    # The marker llm-status reports as tts_streaming.
    assert interim.tts_task_id == answer_node.tts_task_id == "voice-stream"
    for node in (interim, answer_node):
        assert node.tts_task_status == "completed"
        assert node.audio_tts_url and "?v=" in node.audio_tts_url
    assert [c.status for c in _chunks(interim.id)] == ["completed"]
    rows = _chunks(answer_node.id)
    assert [(r.section_title, r.section_index) for r in rows] == [
        ("Plan", 0), ("Later", 1)]
    texts = [t for t, _ in _FakeAudio.spoken]
    assert texts[0] == "Let me check your list."
    assert texts[1].startswith("Plan.\n\nFirst do this. Then that.")
    assert "Nice work." in texts[1] and "old task" not in texts[1]
    assert texts[2] == "Later.\n\nThe rest."
    # The chunk closing a chapter gets the chapter pause; the last doesn't.
    assert [end for _, end in _FakeAudio.spoken] == [False, True, False]


def test_voice_turn_marks_where_the_wait_goes(voice, monkeypatch):
    """#371: the LLM task and the TTS worker mark the first chunk's
    stages under the reply node, in order."""
    from backend.tests.test_voice_timing import FakeRedis
    from backend.utils import voice_timing
    fake = FakeRedis()
    monkeypatch.setattr(voice_timing, "_redis", lambda: fake)
    alice, _, user_node, llm_node = _build_chain("voice")
    _LiveProvider.reset([
        (["Good morning. ", "Here is the plan for today, with the "
          "three things that matter most first."],
         _resp("Good morning. Here is the plan for today, with the three "
               "things that matter most first.")),
    ])
    _run(user_node, llm_node, alice, mode="voice")

    rec = voice_timing.record(llm_node.id)
    order = ["llm_task_start", "llm_request", "first_text", "chunk_cut",
             "tts_first_byte", "tts_last_byte", "chunk_published"]
    marks = {k: v for k, v in rec["marks"].items() if k in order}
    assert sorted(marks, key=marks.get) == order
    # The 80th character arrived with the second piece of text.
    assert (rec["marks"]["first_text"] <= rec["marks"]["text_min_chunk"]
            <= rec["marks"]["chunk_cut"])
    assert rec["facts"]["model"] == "gpt-5"
    assert rec["facts"]["first_chunk_chars"] == str(
        len(_FakeAudio.spoken[0][0]))
    # Inline, the whole reply is fed before the worker cuts.
    assert rec["facts"]["chars_fed_at_cut"] == "87"
    assert rec["facts"]["feeds_at_cut"] == "2"
    assert {"b1", "b2", "c", "c1", "c2", "d", "e", "f"} <= set(rec["stages"])


def test_voice_reply_speaks_a_code_block_as_one_phrase(voice):
    """#646: a code block in a reply spoken while it is written is one
    short phrase, and a ``# comment`` in it starts no chapter, however
    the stream is cut."""
    from backend.utils.spoken_links import CODE_BLOCK_SPOKEN
    alice, _, user_node, llm_node = _build_chain("voice")
    answer = ("## Setup\nRead the file:\n\n```python\n# load it\n"
              "import json\n## parse\ndata = json.loads(raw)\n```\n\n"
              "Then use `data` below.\n\n## Done\nThat is all.")
    cuts = [5, 30, 41, 60, 75, 90, 120]
    pieces = [answer[a:b] for a, b in zip([0] + cuts, cuts + [len(answer)])]
    _LiveProvider.reset([(pieces, _resp(answer))])
    _run(user_node, llm_node, alice, mode="voice")

    texts = [t for t, _ in _FakeAudio.spoken]
    assert texts == [
        f"Setup.\n\nRead the file:\n\n{CODE_BLOCK_SPOKEN}\n\n"
        "Then use `data` below.",
        "Done.\n\nThat is all."]
    assert [(r.section_title, r.section_index)
            for r in _chunks(llm_node.id)] == [("Setup", 0), ("Done", 1)]


def test_textless_tool_round_speaks_its_fallback_line(voice):
    alice, _, user_node, llm_node = _build_chain("voice")
    _LiveProvider.reset([
        ([_Tool("read_artifact")], _resp("", tool_calls=[{
            "id": "t1", "name": "read_artifact", "input": {"kind": "todo"}}])),
        (["Here it is."], _resp("Here it is.")),
    ])
    _run(user_node, llm_node, alice, mode="voice")
    texts = [t for t, _ in _FakeAudio.spoken]
    assert texts == ["(looking that up…)", "Here it is."]


def test_voice_failure_marks_the_open_node_tts_failed(voice):
    alice, _, user_node, llm_node = _build_chain("voice")
    _LiveProvider.reset([([RuntimeError("down")], None)])
    with pytest.raises(RuntimeError):
        _run(user_node, llm_node, alice, mode="voice")
    node = _fresh(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.tts_task_status == "failed"


def test_first_chunk_is_cut_at_the_first_sentences(live, tmp_path):
    """#371: with nothing queued the worker speaks the first sentences as
    soon as they make MIN_FIRST_CHUNK_CHARS, not a ~318-char chunk."""
    import time
    alice, _, user_node, llm_node = _build_chain("voice")
    node = _fresh(llm_node.id)
    node.tts_task_status = "processing"
    _db.session.commit()
    _FakeAudio.spoken = []
    turn = tts_stream.VoiceTTSStream(
        live, alice.id, tmp_path, audio=_FakeAudio(), threaded=True)
    speech = turn.open_node(node)
    sentence = "This sentence is about forty characters. "
    for _ in range(3):
        speech.feed(sentence)
    deadline = time.monotonic() + 5
    while not _FakeAudio.spoken and time.monotonic() < deadline:
        time.sleep(0.01)
    for _ in range(20):
        speech.feed(sentence)
    speech.release()
    turn.finish()
    texts = [t for t, _ in _FakeAudio.spoken]
    assert texts[0] == (sentence * 2).strip()
    assert " ".join(texts) == (sentence * 23).strip()


def test_worker_thread_speaks_as_text_arrives(live, tmp_path):
    """The real thread: chunks are cut while the text still streams,
    stay in order, and together speak the whole text."""
    alice, _, user_node, llm_node = _build_chain("voice")
    node = _fresh(llm_node.id)
    node.tts_task_status = "processing"
    _db.session.commit()
    _FakeAudio.spoken = []
    turn = tts_stream.VoiceTTSStream(
        live, alice.id, tmp_path, audio=_FakeAudio(), threaded=True)
    speech = turn.open_node(node)
    sentence = "This sentence is about forty characters. "
    for _ in range(60):
        speech.feed(sentence)
    speech.release()
    turn.finish()
    texts = [t for t, _ in _FakeAudio.spoken]
    assert len(texts) >= 2
    assert len(texts[0]) <= 318
    assert " ".join(texts) == (sentence * 60).strip()
    _db.session.expire_all()
    assert [r.chunk_index for r in _chunks(node.id)] == list(
        range(len(texts)))
    assert _fresh(node.id).tts_task_status == "completed"


def test_node_deleted_mid_turn_stops_its_tts_with_a_warning(
        live, tmp_path, caplog):
    """Deleting the node is the user's doing, not a failure to report."""
    import logging
    from datetime import datetime
    alice, _, user_node, llm_node = _build_chain("voice")
    node = _fresh(llm_node.id)
    node.tts_task_status = "processing"
    _db.session.commit()
    _FakeAudio.spoken = []
    turn = tts_stream.VoiceTTSStream(
        live, alice.id, tmp_path, audio=_FakeAudio(), threaded=False)
    speech = turn.open_node(node)
    speech.feed("A reply the user deleted while it was spoken. ")
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    speech.release()
    with caplog.at_level(logging.WARNING, logger=tts_stream.__name__):
        turn.finish()
    assert _FakeAudio.spoken == []
    records = [r for r in caplog.records if r.name == tts_stream.__name__]
    assert [r.levelno for r in records] == [logging.WARNING]
    assert "deleted mid-generation" in records[0].getMessage()
    assert _fresh(node.id).tts_task_status == "failed"


def test_voice_chunks_are_billed_as_they_are_made(voice):
    """#526: one cost row per chunk, on the turn's user, and each row
    records what its audio was made from, as the batch path does."""
    from backend.tasks.tts import tts_chunk_digest
    alice, _, user_node, llm_node = _build_chain("voice")
    answer = "# Plan\nFirst do this. Then that.\n\n## Later\nThe rest."
    _LiveProvider.reset([([answer], _resp(answer))])
    _run(user_node, llm_node, alice, mode="voice")

    rows = _chunks(llm_node.id)
    assert len(rows) == 2
    costs = APICostLog.query.filter_by(request_type="tts").order_by(
        APICostLog.id).all()
    assert [c.audio_duration_seconds for c in costs] == [
        r.duration for r in rows]
    assert {c.user_id for c in costs} == {alice.id}
    assert [r.text_digest for r in rows] == [
        tts_chunk_digest(text, end) for text, end in _FakeAudio.spoken]


@pytest.mark.parametrize("after_first", [
    "tts_fails", "node_deleted", "ai_usage_none", "account_none"])
def test_a_voice_chunk_stays_billed_when_the_node_never_finishes(
        live, tmp_path, after_first):
    """#526: the cost used to be logged when the node finished, so a
    later chunk's failure (whose rollback also took any pending row) or
    the node's deletion left the audio already made unrecorded."""
    from datetime import datetime
    alice, _, user_node, llm_node = _build_chain("voice")
    node = _fresh(llm_node.id)
    node.tts_task_status = "processing"
    _db.session.commit()

    class _Audio(_FakeAudio):
        def synthesize(self, text, path, section_end, mark=None):
            if _FakeAudio.spoken and after_first == "tts_fails":
                raise RuntimeError("every attempt failed")
            segment = super().synthesize(text, path, section_end, mark)
            if after_first == "node_deleted":
                _fresh(node.id).deleted_at = datetime.utcnow()
            elif after_first == "ai_usage_none":
                _fresh(node.id).ai_usage = "none"
            elif after_first == "account_none":
                _db.session.get(type(alice), alice.id).default_ai_usage = (
                    "none")
            _db.session.commit()
            return segment

    _FakeAudio.spoken = []
    turn = tts_stream.VoiceTTSStream(
        live, alice.id, tmp_path, audio=_Audio(user_id=alice.id),
        threaded=False)
    speech = turn.open_node(node)
    speech.feed("# Plan\nFirst do this. Then that.\n\n## Later\nThe rest.")
    speech.release()
    turn.finish()

    _db.session.expire_all()
    assert len(_FakeAudio.spoken) == 1
    first = _chunks(node.id)[0]
    assert first.status == "completed"
    (cost,) = APICostLog.query.filter_by(request_type="tts").all()
    assert cost.user_id == alice.id
    assert cost.audio_duration_seconds == first.duration
    assert _fresh(node.id).tts_task_status == "failed"
