"""A live conversation's answer read by Microsoft's voice (TTS_ENGINE=azure,
A.238, A.259, A.260; docs/LIVE-CALL.md): the real task that writes the
answer, the real speech of a turn and the real engine, against the stand-in
of the service (test_azure_speech.FakeAzure). No request leaves the machine.

What each part has for itself is in test_live_call_reply and
test_azure_speech; here is what they are together: the languages of the
passages, the voice the person chose, the costs, somebody who speaks while
Loore does, and a service that fails in the middle of an answer."""
import sys

import httpx
import pytest
from pydub import AudioSegment

from backend.models import APICostLog, TTSChunk, User
from backend.tests.test_azure_speech import (  # noqa: F401 (fixture)
    Config, VOICE, az, azure, needs_ffmpeg)
from backend.tests.test_live_call_reply import (  # noqa: F401 (fixtures)
    LONG, _Provider, _db, _files, _fresh, _nothing_left, _run, _stop, _turn,
    _resp, app, call, live, voice)
from backend.tests.test_live_streaming import _chunks
from backend.tests.test_speech_engine_switch import SETTING_KEYS
from backend.tests.test_storage_ids_and_route_scope import _load_tts_tasks
from backend.utils import live_call, tts_stream
from backend.utils.interrupted import interrupted_of
from backend.utils.tts_stream import OpenAITTSAudio

ADA = "en-GB-AdaMultilingualNeural"
MARKED = ("You wrote about the old bridge. It was <lang cs>řeka u starého "
          "mostu</lang>, and then you went home. "
          "What made you sure that it was time to go?")
SHOWN = ("You wrote about the old bridge. It was řeka u starého mostu, and "
         "then you went home. What made you sure that it was time to go?")
pytestmark = needs_ffmpeg


@pytest.fixture
def spoken(call, azure, monkeypatch):  # noqa: F811
    """make(*answers) -> the service that answers with them; the live
    conversation speaks through it."""
    tts = _load_tts_tasks(call)
    monkeypatch.setattr(tts, "AudioSegment", AudioSegment)
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setattr(tts_stream, "OpenAITTSAudio", OpenAITTSAudio)
    for key in SETTING_KEYS:
        monkeypatch.setitem(call.config, key, getattr(Config, key))
    monkeypatch.setitem(call.config, "TTS_ENGINE", "azure")
    monkeypatch.setitem(call.config, "AZURE_SPEECH_KEY", "key-1")
    monkeypatch.setattr(az, "BUSY_WAITS", (0.0, 0.0))
    real = httpx.Client

    def make(*answers, **kw):
        server = azure(*answers, **kw)
        monkeypatch.setattr(az.httpx, "Client", lambda **options: real(
            **{**options, "base_url": server.url}))
        return server
    return make


def _costs(**kw):
    return APICostLog.query.filter_by(request_type="tts", **kw).order_by(
        APICostLog.id).all()


def test_an_answer_is_read_in_its_languages(call, spoken):  # noqa: F811
    server = spoken()
    alice, entry, reply = _turn()
    _Provider.reset([([MARKED[:40], MARKED[40:75], MARKED[75:]],
                      _resp(MARKED))])
    _run(entry, reply, alice)
    node = _fresh(reply.id)
    assert node.tts_task_status == node.llm_task_status == "completed"
    assert node.get_content() == SHOWN and node.get_raw_content() == MARKED
    parts = _chunks(reply.id)
    # The page shows what is said, without a mark, and counts in it.
    assert " ".join(p.spoken_text for p in parts) == SHOWN
    passages = [p for request in server.requests for p in request.passages]
    assert [text for lang, text in passages if lang == "cs-CZ"] == [
        "řeka u starého mostu,"]
    assert {lang for lang, _text in passages} == {"en-US", "cs-CZ"}
    assert {r.voice.get("name") for r in server.requests} == {VOICE}
    # Each part is as long as the page is told, and all of it is kept.
    for part in parts:
        assert part.duration > 0.5
    assert node.audio_tts_url
    costs = _costs()
    assert len(costs) == len(server.requests) == len(parts)
    assert [(c.user_id, c.model_id, c.request_ref) for c in costs] == [
        (alice.id, "azure-neural", None)] * len(parts)
    assert [c.cost_microdollars for c in costs] == [
        r.billed * 15 for r in server.requests]


def test_the_voice_they_chose_answers(call, spoken):  # noqa: F811
    server = spoken()
    alice, entry, reply = _turn()
    alice.speech_voice = ADA
    _db.session.commit()

    def choose_another(_listener):
        """In another window, in the middle of the answer."""
        _db.session.get(User, alice.id).speech_voice = None
        _db.session.commit()
    _Provider.reset([([LONG[:50], choose_another, LONG[50:]], _resp(LONG))])
    _run(entry, reply, alice)
    assert _fresh(reply.id).tts_task_status == "completed"
    assert {r.voice.get("name") for r in server.requests} == {ADA}


def test_a_voice_microsoft_refuses_does_not_silence_the_answer(
        call, spoken):  # noqa: F811
    server = spoken(400, None)
    alice, entry, reply = _turn()
    alice.speech_voice = ADA
    _db.session.commit()
    _Provider.reset([([LONG], _resp(LONG))])
    _run(entry, reply, alice)
    node = _fresh(reply.id)
    assert node.tts_task_status == "completed" and node.audio_tts_url
    voices = [r.voice.get("name") for r in server.requests]
    assert voices[0] == ADA and set(voices[1:]) == {VOICE}
    assert " ".join(p.spoken_text for p in _chunks(reply.id)) == LONG


def test_they_speak_while_a_part_is_made(call, spoken):  # noqa: F811
    """The part is given up in the middle and paid, nothing of the sound is
    left, and the place they spoke at is counted in what is shown."""
    text = " ".join([MARKED] * 5)
    alice, entry, reply = _turn()
    heard = SHOWN.index("mostu") + len("mostu")
    server = spoken(then=lambda: live_call.stop_reply(
        reply.id, alice.id, heard))
    _Provider.reset([([text], _resp(text))])
    # The service's own thread asks for the stop, as the person's request
    # does: it needs the app.
    asked = server.then

    def in_the_app():
        with call.app_context():
            asked()
    server.then = in_the_app
    _run(entry, reply, alice)
    node = _fresh(reply.id)
    assert node.get_content() == " ".join([SHOWN] * 5)
    assert node.get_raw_content() == text
    assert node.heard_chars == heard and node.tts_task_status is None
    parts = interrupted_of(node, alice.id)
    assert parts["said"].endswith("It was řeka u starého mostu,")
    assert "<lang" not in parts["said"] + parts["rest"]
    assert TTSChunk.query.count() == 0 and _files(call) == []
    assert len(server.requests) == 1
    (cost,) = _costs()
    assert cost.request_ref == "speech:rejected"
    assert cost.cost_microdollars == server.requests[0].billed * 15


def test_the_service_fails_in_the_middle_of_an_answer(
        call, spoken):  # noqa: F811
    """What was made is there to be heard, the text is whole, and only what
    the service read is paid."""
    text = " ".join([LONG] * 6)
    server = spoken(None, 500)
    alice, entry, reply = _turn()
    _Provider.reset([([text], _resp(text))])
    _run(entry, reply, alice)
    node = _fresh(reply.id)
    assert node.get_content() == text
    assert node.llm_task_status == "completed"
    assert node.tts_task_status == "failed"
    done = [p for p in _chunks(reply.id) if p.status == "completed"]
    assert len(done) == 1 and done[0].audio_url
    assert text.startswith(done[0].spoken_text)
    assert len(server.requests) > 1
    (cost,) = _costs()
    assert cost.cost_microdollars == server.requests[0].billed * 15
