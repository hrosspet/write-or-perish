"""ElevenLabs as the engine that makes speech (A.237): TTS_ENGINE=elevenlabs.

utils/elevenlabs_speech.py and tasks/tts.ElevenLabsSpeechEngine against a
fake ElevenLabs (httpx.MockTransport): no request leaves this machine.

Covered here: what a request carries and what it does not; the text as it
is sent; the sound's loudness and the quiet at its ends; the MP3 written;
which errors are tried again, which wait and which fail at once; the
checks; a part given up in a live call; the history deleted, also after a
job that was stopped in the middle; the look at the entry before a text is
sent again; costs,
rejected readings included; spending by provider; the key each engine
needs; the timing model.
"""
import json
import logging
import shutil
import sys
import time
import types
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest

from backend.tests.test_speech_engine_switch import (  # noqa: F401
    Config, _db, _node, _rows, _settings, alice, app, tts, RealAudioSegment)
from backend.utils import elevenlabs_speech as el

TEXT = "The river was louder than the gauge said, and you wrote that down."
RATE = el.SAMPLE_RATE
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                  reason="encoding needs ffmpeg")


def sound(seconds, db=-24.0, before=0.05, after=0.2):
    """A tone that comes and goes like syllables, at *db*, with quiet at
    both ends; 16-bit PCM."""
    t = np.arange(int(seconds * RATE)) / RATE
    wave = np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    wave *= 10 ** (db / 20) / np.sqrt((wave ** 2).mean())
    quiet = [np.zeros(int(s * RATE)) for s in (before, after)]
    out = np.concatenate([quiet[0], wave, quiet[1]])
    return (np.clip(out, -1, 1) * 32767).astype("<i2").tobytes()


SECONDS = el.expected_seconds(TEXT, el.CheckSettings())


class FakeElevenLabs:
    """Answers each speech request with the next of *answers*: bytes (the
    sound), an httpx.Response, or an exception to raise. The last answer
    repeats. A history item is deleted with *delete*(id, how many times
    it was asked for): a status or an exception."""

    def __init__(self, *answers, delete=lambda item, n: 200):
        self.answers = list(answers) or [sound(SECONDS)]
        self.delete = delete
        self.requests, self.asked, self.opened = [], [], 0

    @property
    def deleted(self):
        return [item for item, status in self.asked if status == 200]

    def __call__(self, request):
        if request.method == "DELETE":
            item = request.url.path.rsplit("/", 1)[1]
            assert request.url.path == f"/v1/history/{item}"
            status = self.delete(
                item, 1 + sum(1 for i, _ in self.asked if i == item))
            self.asked.append((item, status))
            if isinstance(status, Exception):
                raise status
            return httpx.Response(status, json={})
        if request.method == "GET":
            self.opened += 1
            return httpx.Response(401, json={})
        self.requests.append(request)
        n = len(self.requests)
        answer = (self.answers.pop(0) if len(self.answers) > 1
                  else self.answers[0])
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, httpx.Response):
            return answer
        chars = len(json.loads(request.content)["text"])
        return httpx.Response(200, headers={
            "content-type": "audio/pcm", "request-id": f"req{n}",
            "history-item-id": f"item{n}",
            "character-cost": str(int(chars / 2))}, content=answer)


def refusal(status, code, message="Text with private words"):
    return httpx.Response(status, json={"detail": {
        "type": "x", "code": code, "message": message, "status": code}})


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def speaker(server, **kw):
    clock = Clock()
    kw.setdefault("clock", clock)
    kw.setdefault("sleep", clock.sleep)
    s = el.Speaker("key-1", "eleven_v4_turbo", "voice1",
                   transport=httpx.MockTransport(server), **kw)
    s.test_clock = clock
    return s


@pytest.fixture(autouse=True)
def history(monkeypatch):
    """tasks/speech_history.py with its task as a plain function and its
    messages recorded (celery is a stand-in in the tests)."""
    import backend.tasks as tasks_pkg

    def task(*a, **k):
        def plain(f):
            f.apply_async = MagicMock()
            return f
        return plain
    celery_app = types.ModuleType("backend.celery_app")
    celery_app.celery = MagicMock(task=task)
    celery_app.flask_app = MagicMock(config={"ELEVENLABS_API_KEY": "key-1"})
    monkeypatch.setitem(sys.modules, "backend.celery_app", celery_app)
    monkeypatch.delitem(sys.modules, "backend.tasks.speech_history",
                        raising=False)
    import backend.tasks.speech_history as module
    monkeypatch.setitem(sys.modules, "backend.tasks.speech_history", module)
    monkeypatch.setattr(tasks_pkg, "speech_history", module, raising=False)
    monkeypatch.setattr(module, "logger", MagicMock())
    return module


@pytest.fixture
def engine(app, tts):  # noqa: F811
    def make(server, user_id=None, request_type="tts", **config):
        app.config.update(TTS_ENGINE="elevenlabs",
                          ELEVENLABS_API_KEY="key-1", **config)
        clock = Clock()
        return tts.ElevenLabsSpeechEngine(
            user_id, request_type, transport=httpx.MockTransport(server),
            clock=clock, sleep=clock.sleep)
    return make


# ── What is sent ────────────────────────────────────────────────────────

def test_a_request_carries_the_text_the_model_and_the_voice_only():
    server = FakeElevenLabs()
    speaker(server).speak(TEXT)
    (request,) = server.requests
    assert request.url.path == "/v1/text-to-speech/voice1/stream"
    assert dict(request.url.params) == {
        "output_format": "pcm_24000", "enable_logging": "false"}
    assert json.loads(request.content) == {
        "text": TEXT, "model_id": "eleven_v4_turbo"}
    assert request.headers["xi-api-key"] == "key-1"


@pytest.mark.parametrize("written, said", [
    ("The café (the one by the river) opens.",
     "The café, the one by the river, opens."),
    ("He left. (He came back.) Then it rained.",
     "He left. He came back. Then it rained."),
    ("It ends (at last).", "It ends, at last."),
    ("Two entry(s) here.", "Two entry(s) here."),
    ("[sighs] I know.", "sighs, I know."),
    ("**Bold**, *it*, _low_, snake_case, 2*3 and 5 * 4.",
     "Bold, it, low, snake_case, 2*3 and 5 * 4."),
    ("# Next steps\n\n- [ ] Call Marit\n* Sign\n2. Rest",
     "Next steps.\n\nCall Marit.\nSign.\n2. Rest."),
    ("| Day | Level |\n|---|---|\n| Monday | 212 cm |",
     "Day, Level.\nMonday, 212 cm."),
    ("> quoted\n\n---\n\nmore", "quoted\n\nmore"),
    ("Fine 🙂.", "Fine."),
    ("Ale (jak říkáš) ano.", "Ale, jak říkáš, ano."),
    ("-5 °C → 3 °C, 12 € and 50 %", "-5 °C → 3 °C, 12 € and 50 %"),
    ("a <name> here<br>next", "a name here\nnext"),
    ("🙂🙂", ""), ("---", ""), ("", ""),
])
def test_the_text_without_the_marks_of_its_formatting(written, said):
    assert el.plain_text(written) == said


def test_no_word_of_an_ordinary_text_is_lost():
    text = (Path(__file__).resolve().parents[2] / "docs/LOORE-ESSENCE.md"
            ).read_text(encoding="utf-8")
    from backend.utils.realtime_speech import words
    from backend.utils.spoken_links import speak_links
    spoken = speak_links(text)
    assert words(el.plain_text(spoken)) == words(spoken)


def test_a_part_with_nothing_to_say_asks_for_nothing():
    server = FakeElevenLabs()
    reading = speaker(server).speak("🙂")
    assert server.requests == [] and reading.seconds == pytest.approx(0.5)
    assert not any(reading.pcm)


def _hostile_lines(n):
    return {
        "a table's rule that is none": "|" + "-" * n + "x",
        "dashes": "-" * n + "x",
        "dashes and spaces": "- " * (n // 2) + "x",
        "many cells": "|-" * (n // 2) + "x",
        "cells with colons": "|:--:" * (n // 5) + "x",
        "spaces": "a" + " " * n + "b",
        "spaces of another kind": "a" + "\u00a0" * n + "b",
        "brackets": "a " + "() " * (n // 3) + "b",
        "opening brackets": "[ " * (n // 2) + "b",
        "stars": "*" * n + "x", "low lines": "_" * n + "x",
        "tags": "<a " * (n // 3), "breaks": "<br" + " " * n,
        "a heading": "# a" + " " * n + "b", "empty lines": "a" + "\n" * n,
        "one word": "a" * n, "full stops": ". " * (n // 2),
        "escapes": "\\" * n + "x"}


@pytest.mark.parametrize("what", sorted(_hostile_lines(0)))
def test_the_time_grows_with_the_text(what):
    """One line of a reply can't hold a worker: 5,000 characters of the
    worst kind each pattern knows take a few hundredths of a second (with
    a nested repeat, 34 dashes took 1.7 s and every further one twice as
    long). The cut into parts, which reads the same lines, included."""
    from backend.utils.audio_processing import SPEECH_RATES
    from backend.utils.audio_processing import section_aware_chunk_text
    line = _hostile_lines(5000)[what]
    started = time.perf_counter()
    el.plain_text(line)
    section_aware_chunk_text(line, rates=SPEECH_RATES["speech"])
    # Far above what it takes, far below what a square would.
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("line, rule", [
    ("|---|:--:|--:|", True), ("---|---", True), ("|-|-|", True),
    ("| --- | --- |", True), ("|" + "-" * 5000 + "|", True),
    ("* * *", True), ("___", True), ("--", False), ("- x", False),
    ("| - x | - |", False), ("||", False), ("|" + "-" * 5000 + "x", False),
    ("---|x", False), ("", False)])
def test_a_line_of_a_table_or_a_rule_is_told_from_words(line, rule):
    assert el._is_rule(line) is rule


def test_a_heading_is_cut_as_before():
    from backend.utils.audio_processing import split_sections
    assert split_sections("# One  \ntext\n##\tTwo words \n\nmore") == [
        ("One", "text"), ("Two words", "more")]


# ── What is deleted ─────────────────────────────────────────────────────

def _three_parts(server, **kw):
    s = speaker(server, **kw)
    for _ in range(3):
        s.speak(TEXT)
    return s


def test_a_job_deletes_what_it_left_in_the_history():
    server = FakeElevenLabs()
    s = _three_parts(server)
    assert s.forget() == []
    assert server.deleted == ["item1", "item2", "item3"]
    assert s.forget() == [] and len(server.asked) == 3


@pytest.mark.parametrize("trouble", [
    429, 500, 503, httpx.ReadTimeout("t"), httpx.ConnectError("c")])
def test_one_failure_costs_no_other_item_its_turn(trouble):
    server = FakeElevenLabs(
        delete=lambda item, n: trouble if (item, n) == ("item1", 1) else 200)
    s = _three_parts(server)
    assert s.forget() == []
    assert server.deleted == ["item2", "item3", "item1"]
    assert s.test_clock.slept == [1.0]


def test_what_still_fails_is_handed_back():
    server = FakeElevenLabs(
        delete=lambda item, n: 503 if item != "item2" else 200)
    s = _three_parts(server)
    assert s.forget() == ["item1", "item3"]
    assert server.deleted == ["item2"] and len(server.asked) == 5


def test_an_item_that_is_gone_is_done():
    server = FakeElevenLabs(delete=lambda item, n: 404)
    assert _three_parts(server).forget() == []


def test_a_dead_service_holds_the_job_ten_seconds_at_most():
    clock = Clock()

    def slow(item, n):
        clock.now += 5
        return httpx.ReadTimeout("t")
    s = speaker(FakeElevenLabs(delete=slow), clock=clock, sleep=clock.sleep)
    s._history = [f"item{i}" for i in range(30)]
    assert sorted(s.forget()) == sorted(f"item{i}" for i in range(30))
    assert clock.now <= 15


@pytest.mark.parametrize("status", [401, 403])
def test_a_key_that_may_not_delete_stops_at_once(status):
    server = FakeElevenLabs(delete=lambda item, n: status)
    with pytest.raises(el.MayNotDelete) as e:
        _three_parts(server).forget()
    assert e.value.left == ["item1", "item2", "item3"]
    assert len(server.asked) == 1


@needs_ffmpeg
def test_what_a_job_could_not_delete_goes_to_the_task(engine, history,
                                                      tmp_path):
    server = FakeElevenLabs(delete=lambda item, n: 503)
    e = engine(server)
    e.synthesize(TEXT, tmp_path / "p.mp3")
    e.close()
    history.delete_speech_history.apply_async.assert_called_with(
        args=[["item1"]], countdown=60)
    assert e.speaker._http.is_closed


@needs_ffmpeg
def test_a_job_that_is_stopped_in_the_middle_has_named_its_items(
        engine, history, tmp_path):
    """A worker that is killed deletes nothing itself. The task has each id
    from the moment ElevenLabs names it, before the sound is there."""
    task = history.delete_speech_history.apply_async

    class Killed(BaseException):
        pass

    class Sound(httpx.SyncByteStream):
        def __iter__(self):
            yield sound(1.0)
            raise Killed()
    server = FakeElevenLabs(sound(SECONDS), httpx.Response(
        200, headers={"content-type": "audio/pcm",
                      "history-item-id": "item2"}, stream=Sound()))
    e = engine(server)
    e.synthesize(TEXT, tmp_path / "1.mp3")
    with pytest.raises(Killed):
        e.synthesize(TEXT, tmp_path / "2.mp3")
    # No close(): nothing was deleted, and both ids are with the task.
    assert server.asked == []
    assert [c.kwargs for c in task.call_args_list] == [
        {"args": [["item1"]], "countdown": 900},
        {"args": [["item2"]], "countdown": 900}]
    from backend.tasks.tts import TTS_CUTOFF_SECS
    assert history.NOTED_AFTER > TTS_CUTOFF_SECS


@needs_ffmpeg
def test_a_reading_does_not_fail_over_a_note(engine, history, tmp_path):
    history.delete_speech_history.apply_async.side_effect = OSError("redis")
    server = FakeElevenLabs()
    e = engine(server)
    e.synthesize(TEXT, tmp_path / "p.mp3")
    assert "item1" in history.logger.warning.call_args.args
    e.close()
    assert server.deleted == ["item1"]


@needs_ffmpeg
def test_deleting_can_be_turned_off(engine, history, tmp_path):
    server = FakeElevenLabs()
    e = engine(server, TTS_ELEVENLABS_DELETE_HISTORY=False)
    e.synthesize(TEXT, tmp_path / "p.mp3")
    e.close()
    assert server.asked == []
    history.delete_speech_history.apply_async.assert_not_called()


def test_a_job_never_fails_over_the_history(history):
    history.delete_speech_history.apply_async.side_effect = OSError("redis")
    history.forget_now_or_later(lambda: ["item7"])
    (call,) = history.logger.error.call_args_list
    assert "item7" in call.args


def test_the_missing_permission_is_an_error_once(history):
    def refuse():
        raise el.MayNotDelete(401, ["item1", "item2"])
    history.forget_now_or_later(refuse)
    history.forget_now_or_later(refuse)
    (first,) = history.logger.error.call_args_list
    assert "speech_history_write" in first.args[0]
    assert "item1, item2" in first.args
    assert history.logger.warning.call_count == 1
    history.delete_speech_history.apply_async.assert_not_called()


class Again(Exception):
    pass


def _run_task(history, monkeypatch, server, items, retries=0):
    monkeypatch.setattr(el, "history_client", lambda key: httpx.Client(
        base_url=el.DEFAULT_URL, transport=httpx.MockTransport(server)))
    monkeypatch.setattr(el.time, "sleep", lambda s: None)
    task = MagicMock()
    task.request.retries = retries
    task.retry.side_effect = Again()
    try:
        return history.delete_speech_history(task, items), task
    except Again:
        return "again", task


def test_the_task_tries_again_with_what_is_left(history, monkeypatch):
    server = FakeElevenLabs(
        delete=lambda item, n: 503 if item == "b" else 200)
    result, task = _run_task(history, monkeypatch, server, ["a", "b", "c"])
    assert result == "again" and server.deleted == ["a", "c"]
    task.retry.assert_called_once_with(args=[["b"]], countdown=300)
    assert _run_task(history, monkeypatch, FakeElevenLabs(), ["b"])[0] == {
        "left": 0}


def test_the_task_tries_for_a_day_and_then_names_what_stays(
        history, monkeypatch):
    waits = [history.RETRY_AFTER[min(n, len(history.RETRY_AFTER) - 1)]
             for n in range(history.MAX_RETRIES + 1)]
    assert 22 * 3600 < sum(waits) < 26 * 3600
    from backend.celery_queues import TASK_QUEUES
    assert "backend.tasks.speech_history.delete_speech_history" in TASK_QUEUES
    result, task = _run_task(
        history, monkeypatch, FakeElevenLabs(delete=lambda item, n: 503),
        ["a"], retries=history.MAX_RETRIES)
    assert result == {"left": 1}
    assert "a" in history.logger.error.call_args.args
    task.retry.assert_not_called()


# ── The sound ───────────────────────────────────────────────────────────

def _levels(pcm):
    x = np.frombuffer(pcm, "<i2") / 32768
    step = RATE // 100
    levels = np.abs(x[:len(x) // step * step]).reshape(-1, step).max(axis=1)
    on = np.nonzero(levels > 0.01)[0]
    return x, on[0] / 100, (len(levels) - 1 - on[-1]) / 100


@pytest.mark.parametrize("db, before, after", [
    (-24.0, 0.05, 0.2), (-17.0, 0.6, 1.4), (-22.0, 0.0, 0.0)])
def test_every_part_gets_the_same_loudness_and_the_same_quiet(
        db, before, after):
    pcm = el.finish(sound(4.0, db, before, after))
    x, start, end = _levels(pcm)
    assert start == pytest.approx(0.1, abs=0.021)
    assert end == pytest.approx(0.4, abs=0.021)
    assert el._voiced_db(x) == pytest.approx(el.LOUDNESS_DB, abs=0.3)
    assert np.abs(x).max() <= el.CEILING + 1e-3


def test_a_loud_place_is_turned_down_not_cut_off():
    """A part that is quiet but for one peak: the gain would push the peak
    over the top."""
    x = np.frombuffer(sound(3.0, -26.0), "<i2").astype(float) / 32768
    peak = np.sin(2 * np.pi * 300 * np.arange(RATE // 20) / RATE) * 0.9
    x[RATE:RATE + len(peak)] += peak
    y = np.frombuffer(el.finish((x * 32767).astype("<i2").tobytes()),
                      "<i2") / 32768
    assert np.abs(y).max() <= el.CEILING + 1e-3
    # Not flat at the top: fewer samples at the ceiling than a cut leaves.
    assert (np.abs(y) > el.CEILING * 0.999).sum() < 40


def test_near_silence_is_not_blown_up():
    x = np.frombuffer(el.finish(sound(2.0, -60.0)), "<i2") / 32768
    assert 20 * np.log10(np.abs(x).max()) < -60 + el.MAX_GAIN_DB + 12
    silence = b"\0" * RATE
    assert el.finish(silence) == silence


@needs_ffmpeg
@pytest.mark.parametrize("section_end", [False, True])
def test_the_file_is_the_mp3_the_speech_api_sends(engine, tmp_path,
                                                  section_end):
    path = tmp_path / "part.mp3"
    e = engine(FakeElevenLabs())
    segment = e.synthesize(TEXT, path, section_end=section_end)
    seconds = SECONDS + 0.5 + (0.9 if section_end else 0)
    assert len(segment) / 1000 == pytest.approx(seconds, abs=0.03)
    data = path.read_bytes()
    # Whole frames of 384 bytes (24 ms) and nothing else.
    assert len(data) % 384 == 0
    assert all(data[i:i + 2] in (b"\xff\xf3", b"\xff\xf2")
               for i in range(0, len(data), 384))
    assert len(data) / 16000 == pytest.approx(seconds, abs=0.1)
    decoded = RealAudioSegment.from_file(str(path), format="mp3")
    assert (decoded.frame_rate, decoded.channels) == (RATE, 1)


# ── Errors ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("trouble", [
    refusal(500, "internal"), refusal(503, "x"),
    httpx.ReadTimeout("t"), httpx.ConnectError("c"),
    httpx.RemoteProtocolError("closed"),
    httpx.Response(200, headers={"content-type": "application/json"},
                   json={"message": "no"}),
    httpx.Response(200, headers={"content-type": "audio/pcm"}, content=b""),
    sound(0.4), sound(SECONDS * 6 + 12), b"\0" * int(SECONDS * RATE) * 2])
def test_a_broken_answer_is_asked_for_again(trouble):
    server = FakeElevenLabs(trouble, sound(SECONDS))
    seen = []
    reading = speaker(server, on_request=lambda r, ok: seen.append(ok)
                      ).speak(TEXT)
    assert len(server.requests) == 2 and seen[-1] is True
    assert reading.seconds == pytest.approx(SECONDS + 0.5, abs=0.05)


def test_after_three_broken_answers_the_part_fails():
    server = FakeElevenLabs(refusal(500, "internal"))
    with pytest.raises(el.ElevenLabsSpeechFailed) as e:
        speaker(server).speak(TEXT)
    assert len(server.requests) == 3
    assert "internal (HTTP 500)" in str(e.value)


@pytest.mark.parametrize("status, code", [
    (401, "invalid_api_key"), (401, "quota_exceeded"),
    (402, "insufficient_credits"), (403, "subscription_required"),
    (404, "voice_not_found"), (400, "text_too_long")])
def test_what_asking_again_cannot_help_fails_at_once(status, code):
    server = FakeElevenLabs(refusal(status, code))
    with pytest.raises(el.ElevenLabsSpeechFailed) as e:
        speaker(server).speak(TEXT)
    assert len(server.requests) == 1
    assert code in str(e.value)


def test_too_many_at_once_waits_and_is_not_an_attempt():
    busy = refusal(429, "concurrent_limit_exceeded")
    server = FakeElevenLabs(busy, busy, busy, refusal(500, "x"),
                            sound(SECONDS))
    s = speaker(server)
    s.speak(TEXT)
    assert len(server.requests) == 5
    assert sum(s.test_clock.slept) == pytest.approx(0.5 + 1 + 2)


def test_busy_for_good_fails_after_the_waits():
    server = FakeElevenLabs(refusal(429, "system_busy"))
    s = speaker(server)
    with pytest.raises(el.ElevenLabsSpeechFailed) as e:
        s.speak(TEXT)
    assert "system_busy" in str(e.value)
    # The five waits, then the three attempts of any part.
    assert len(server.requests) == len(el.BUSY_WAITS) + 3
    assert sum(s.test_clock.slept) == pytest.approx(sum(el.BUSY_WAITS))


def test_no_text_in_an_error_or_a_log(caplog):
    server = FakeElevenLabs(refusal(500, "internal", TEXT))
    with caplog.at_level(logging.DEBUG, logger=el.__name__):
        with pytest.raises(el.ElevenLabsSpeechFailed) as e:
            speaker(server).speak(TEXT)
    chain, error = "", e.value
    while error is not None:
        chain, error = chain + repr(error), error.__cause__
    assert "river" not in chain + caplog.text


def test_a_slow_answer_is_cancelled():
    clock = Clock()

    class Slow(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(100):
                clock.now += 5
                yield sound(1.0)
    server = FakeElevenLabs(
        httpx.Response(200, headers={"content-type": "audio/pcm"},
                       stream=Slow()), sound(SECONDS))
    s = speaker(server, clock=clock, sleep=clock.sleep)
    s.speak(TEXT)
    assert len(server.requests) == 2 and clock.now == 30


def test_a_long_text_in_signs_is_not_taken_for_a_runaway():
    """Chinese takes three to four times the seconds a letter takes."""
    text = "今天晚上你又站在河边，听见水在涨。" * 8
    shortest, longest = el.length_bounds(text)
    assert shortest < len(text) * 0.25 < longest


# ── What is decided while a text waits to be sent again ─────────────────

class Meanwhile(FakeElevenLabs):
    """While it answers the first request, *then*() happens."""

    def __init__(self, then, *answers):
        super().__init__(*answers)
        self.then = then

    def __call__(self, request):
        answer = super().__call__(request)
        if request.method == "POST" and len(self.requests) == 1:
            self.then()
        return answer


def _set(row_class, row_id, **values):
    """Changed as another process changes it: the job's session still
    holds the old values."""
    table = row_class.__table__
    _db.session.execute(
        table.update().where(table.c.id == row_id).values(**values))


def _over_http(monkeypatch, server):
    real = httpx.Client
    monkeypatch.setattr(el.httpx, "Client", lambda **kw: real(
        **{**kw, "transport": httpx.MockTransport(server)}))
    monkeypatch.setattr(el, "BUSY_WAITS", (0.0, 0.0))


AGAIN = {"busy": lambda: refusal(429, "system_busy"),
         "broken": lambda: refusal(500, "internal"),
         "a reading thrown away": lambda: sound(0.4)}


@needs_ffmpeg
@pytest.mark.parametrize("answer", sorted(AGAIN))
@pytest.mark.parametrize("decided", ["entry None", "account None", "deleted"])
def test_a_text_is_not_sent_again_after_its_owner_said_no(
        app, tts, alice, monkeypatch, answer, decided):  # noqa: F811
    node_id, user_id = _node(alice, TEXT).id, alice.id

    def decide():
        from datetime import datetime
        if decided == "entry None":
            _set(tts.Node, node_id, ai_usage="none")
        elif decided == "deleted":
            _set(tts.Node, node_id, deleted_at=datetime.utcnow())
        else:
            _set(type(alice), user_id, default_ai_usage="none")
    app.config.update(TTS_ENGINE="elevenlabs", ELEVENLABS_API_KEY="key-1")
    server = Meanwhile(decide, AGAIN[answer](), sound(SECONDS))
    _over_http(monkeypatch, server)
    result = tts.generate_tts_audio(MagicMock(), node_id,
                                    str(app.audio_root), user_id)
    assert result["status"] == "refused"
    assert len(server.requests) == 1
    _db.session.expire_all()
    node = _db.session.get(tts.Node, node_id)
    assert (node.tts_task_status, node.audio_tts_url) == ("failed", None)


@needs_ffmpeg
def test_a_voice_reply_is_not_sent_again_after_its_owner_said_no(
        app, tts, alice, monkeypatch, tmp_path):  # noqa: F811
    from backend.utils.tts_stream import OpenAITTSAudio, VoiceTTSStream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    node = _node(alice, TEXT)
    node_id = node.id

    def decide():
        _set(tts.Node, node_id, ai_usage="none")
    app.config.update(TTS_ENGINE="elevenlabs", ELEVENLABS_API_KEY="key-1")
    server = Meanwhile(decide, refusal(429, "system_busy"), sound(SECONDS))
    _over_http(monkeypatch, server)
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=OpenAITTSAudio("key-1", alice.id))
    speech = turn.open_node(node)
    speech.feed(TEXT)
    speech.release()
    turn.finish()
    assert len(server.requests) == 1
    assert _db.session.get(tts.Node, node_id).tts_task_status == "failed"


@needs_ffmpeg
def test_a_reading_that_has_begun_is_finished_at_the_spending_limit(
        app, tts, alice, monkeypatch):  # noqa: F811
    """As with OpenAI's engines: the limit counts when a job starts. No
    voice stops in the middle of a sentence."""
    from datetime import datetime
    from backend.utils.spend import user_is_capped
    node_id = _node(alice, f"## One\n{TEXT}\n\n## Two\n{TEXT}").id
    next_id, user_id = _node(alice, TEXT).id, alice.id

    def decide():
        _set(type(alice), user_id,
             spend_blocked_month=datetime.utcnow().strftime("%Y-%m"))
    app.config.update(TTS_ENGINE="elevenlabs", ELEVENLABS_API_KEY="key-1")
    server = Meanwhile(decide, refusal(429, "system_busy"), sound(SECONDS))
    _over_http(monkeypatch, server)

    def sent():
        return [r for r in server.requests if r.method == "POST"]
    result = tts.generate_tts_audio(MagicMock(), node_id,
                                    str(app.audio_root), user_id)
    _db.session.expire_all()    # the job had a session of its own
    assert result["status"] == "completed" and user_is_capped(user_id)
    assert len(sent()) == 3 and len(_rows()) == 2
    # The next job is not started.
    tts.generate_tts_audio(MagicMock(), next_id, str(app.audio_root), user_id)
    assert _db.session.get(tts.Node, next_id).tts_task_status == "failed"
    assert len(sent()) == 3


# ── A live call ─────────────────────────────────────────────────────────

def test_a_part_is_given_up_when_the_person_speaks(engine, alice,  # noqa: F811
                                                   tmp_path):
    asked = []
    e = engine(FakeElevenLabs(sound(SECONDS)), alice.id)
    e.stop = lambda: asked.append(1) or len(asked) > 1
    path = tmp_path / "part.mp3"
    with pytest.raises(el.SpeechGivenUp):
        e.synthesize(TEXT, path)
    assert not path.exists()
    # The whole request is charged, whatever was received of it.
    (row,) = _rows()
    assert row.request_ref == "speech:rejected"
    assert row.cost_microdollars == round(33 * 80)


def test_the_connection_is_opened_ahead_at_no_cost(engine):
    server = FakeElevenLabs()
    e = engine(server)
    e.open()
    assert server.opened == 1 and server.requests == [] and e.costs == []


# ── Costs ───────────────────────────────────────────────────────────────

@needs_ffmpeg
def test_every_reading_is_paid_by_its_characters(engine, alice,  # noqa: F811
                                                 tmp_path):
    e = engine(FakeElevenLabs(sound(0.4), sound(SECONDS)), alice.id,
               "cohort_tts")
    e.synthesize(TEXT, tmp_path / "p.mp3")
    thrown, kept = _rows()
    assert [r.request_ref for r in (thrown, kept)] == ["speech:rejected", None]
    for row in (thrown, kept):
        assert (row.model_id, row.request_type) == (
            "eleven_v4_turbo", "cohort_tts")
        # 33 credits at half a credit a character, $0.04 per 1,000.
        assert row.cost_microdollars == round(66 * 40)
    assert kept.audio_duration_seconds == pytest.approx(SECONDS + 0.5,
                                                        abs=0.05)
    from backend.utils.spend import get_month_spend_microdollars as spend
    from flask import current_app
    total = sum(r.cost_microdollars for r in _rows())
    assert spend(current_app.config) == total
    assert spend(current_app.config, provider="elevenlabs") == total
    assert spend(current_app.config, provider="openai") == 0


def test_the_price_follows_the_model_and_the_plan(app):  # noqa: F811
    from backend.utils.cost import (
        calculate_elevenlabs_speech_cost_microdollars as cost)
    assert cost("eleven_v4", 1000) == 80_000
    assert cost("eleven_v4_turbo", 1000) == 40_000
    assert cost("eleven_flash_v2_5", 1000, credits=500) == 40_000
    app.config["TTS_ELEVENLABS_USD_PER_1K_CHARS"] = 0.05
    assert cost("eleven_v4", 1000) == 50_000
    with pytest.raises(KeyError):
        cost("eleven_unknown", 10)


# ── The engine in the app ───────────────────────────────────────────────

def test_the_setting_picks_the_engine_its_model_and_voice(app, tts):  # noqa: F811
    app.config.update(TTS_ENGINE="elevenlabs", ELEVENLABS_API_KEY="key-1",
                      TTS_ELEVENLABS_MODEL="eleven_v4",
                      TTS_ELEVENLABS_VOICE="abc123")
    e = tts.open_speech_engine("sk-openai")
    assert isinstance(e, tts.ElevenLabsSpeechEngine)
    assert tts.speech_settings() == ("elevenlabs", "eleven_v4", "abc123")
    digest = tts.tts_chunk_digest("Some text.", False)
    app.config["TTS_ELEVENLABS_VOICE"] = "abc124"
    assert tts.tts_chunk_digest("Some text.", False) != digest
    e.close()


def test_off_by_default_and_the_settings_boot():
    from backend import validate_tts_settings
    assert Config.TTS_ENGINE == "speech"
    validate_tts_settings(_settings())
    validate_tts_settings(_settings(TTS_ENGINE="elevenlabs",
                                    ELEVENLABS_API_KEY="key-1"))
    assert set(el.MODELS) == set(Config.ELEVENLABS_SPEECH_PRICING)
    from backend.utils.audio_processing import TTS_MAX_CHARS
    assert all(limit >= 2 * TTS_MAX_CHARS for limit in el.MODELS.values())


def test_each_engine_asks_for_its_own_key():
    from backend.utils.api_keys import get_speech_key
    keys = {"OPENAI_API_KEY": "sk", "ELEVENLABS_API_KEY": "el"}
    assert get_speech_key(keys) == "sk"
    assert get_speech_key({**keys, "TTS_ENGINE": "realtime"}) == "sk"
    assert get_speech_key({**keys, "TTS_ENGINE": "elevenlabs"}) == "el"
    assert not get_speech_key({"OPENAI_API_KEY": "sk",
                               "TTS_ENGINE": "elevenlabs"})


def test_the_slow_model_gets_smaller_parts(app):  # noqa: F811
    from backend.utils.audio_processing import (
        section_aware_chunk_text, speech_rates)
    text = "A sentence of some length to fill a reply. " * 60
    first = {}
    app.config["TTS_ENGINE"] = "elevenlabs"
    for model in el.MODELS:
        app.config["TTS_ELEVENLABS_MODEL"] = model
        assert speech_rates("elevenlabs") == speech_rates()
        first[model] = len(section_aware_chunk_text(text)[0][0])
    assert first["eleven_v4"] <= 165 < first["eleven_v4_turbo"] <= 318
    app.config["TTS_ENGINE"] = "speech"
    assert speech_rates().gen_chars_per_sec == 106.0


@needs_ffmpeg
def test_an_entry_is_read_from_its_chapters_to_the_joined_file(
        app, tts, alice, monkeypatch):  # noqa: F811
    """The whole task with the engine: parts, chapters, the joined file."""
    class Server(FakeElevenLabs):
        def __call__(self, request):
            if request.method == "POST":
                text = json.loads(request.content)["text"]
                self.answers = [sound(
                    el.expected_seconds(text, el.CheckSettings()))]
            return super().__call__(request)
    server = Server()
    app.config.update(TTS_ENGINE="elevenlabs", ELEVENLABS_API_KEY="key-1",
                      OPENAI_API_KEY=None)
    real = httpx.Client

    def client(**kw):
        return real(**{**kw, "transport": httpx.MockTransport(server)})
    monkeypatch.setattr(el.httpx, "Client", client)
    node = _node(alice, "## The river\n" + "It was loud at the bridge. " * 12
                 + "\n## The café\n" + "The hall opens in February. " * 12)
    result = tts.generate_tts_audio(MagicMock(), node.id, str(app.audio_root))
    assert result["status"] == "completed"
    chunks = tts.TTSChunk.query.filter_by(node_id=node.id).order_by(
        tts.TTSChunk.chunk_index).all()
    assert {c.section_title for c in chunks} == {"The river", "The café"}
    whole = RealAudioSegment.from_file(
        str(app.audio_root / f"user/{alice.id}/node/{node.id}/tts.mp3"))
    assert len(whole) / 1000 == pytest.approx(
        sum(c.duration for c in chunks), abs=0.1)
    # The job's items are deleted when it is done.
    assert len(server.deleted) == len(server.requests) == len(chunks)
    assert len(_rows(model_id="eleven_v4_turbo")) == len(chunks)


@pytest.mark.parametrize("text, said", [
    ("2**10 is 1024", "2**10 is 1024"),
    ("It was **2** of 3", "It was 2 of 3"),
    ("**10 October** was high water", "10 October was high water"),
    ("***all*** of it", "all of it"),
])
def test_two_stars_between_digits_are_a_power(text, said):
    assert el.plain_text(text) == said
