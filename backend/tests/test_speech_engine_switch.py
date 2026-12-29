"""The speech engine setting (#848): TTS_ENGINE picks the Speech API
engine (what ran until now, still the default) or the realtime engine.

Runs the real backend.tasks.tts on in-memory sqlite. The realtime engine
talks to a fake WebSocket server (test_realtime_speech.FakeServer) and a
fake transcription client; the Speech API engine's call
(synthesize_to_file) is faked. No request leaves this machine.

Covered here: which engine a job gets; the MP3 a realtime part becomes;
each reading's cost from its tokens, rejected readings and the edge
check's clips included, and that the month's spend counts them; stored
audio is served whatever the engine; a half-finished run retried after
the engine changed is made again whole; the clip keys; the boot check
of the settings; the timing model per engine.
"""
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

# The real pydub, imported before the tts module is loaded with a stub.
import backend.utils.audio_processing as audio_processing  # noqa: E402
from pydub import AudioSegment as RealAudioSegment  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.config import Config  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, ExternalItem, Node, TTSChunk, User, UserProfile)
from backend.tests.test_realtime_speech import (  # noqa: E402
    TEXT, FakeServer, good, quiet, reading_events, speech_pcm)
from backend.tests.test_storage_ids_and_route_scope import (  # noqa: E402
    _load_tts_tasks)
from backend.utils import realtime_speech as rs  # noqa: E402

SETTING_KEYS = [k for k in vars(Config)
                if k.startswith(("TTS_", "REALTIME_", "ELEVENLABS_",
                                 "AZURE_"))]


class FakeTranscriptions:
    """The transcription client's audio.transcriptions: answers each
    clip with FakeOpenAI.heard and records the calls."""

    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return FakeOpenAI.heard


class FakeOpenAI:
    last = None
    heard = TEXT

    def __init__(self, api_key=None, max_retries=None, **kw):
        self.api_key = api_key
        self.audio = SimpleNamespace(transcriptions=FakeTranscriptions())
        FakeOpenAI.last = self


@pytest.fixture
def app(tmp_path):
    app = Flask(__name__)
    app.config.update({k: getattr(Config, k) for k in SETTING_KEYS})
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        SECRET_KEY="test-secret", TESTING=True, OPENAI_API_KEY="sk-test",
        AUDIO_PRICING=Config.AUDIO_PRICING,
        SUPPORTED_MODELS=Config.SUPPORTED_MODELS)
    _db.init_app(app)
    app.audio_root = tmp_path / "audio"
    app.audio_root.mkdir()
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def tts(app, monkeypatch):
    tts = _load_tts_tasks(app)
    monkeypatch.setattr(tts, "AudioSegment", RealAudioSegment)
    monkeypatch.setattr(tts, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(FakeOpenAI, "heard", TEXT)
    monkeypatch.setattr(tts, "encrypt_file", lambda p: p)
    return tts


@pytest.fixture
def alice(app):
    user = User(username="alice", approved=True, plan="alpha")
    _db.session.add(user)
    _db.session.commit()
    return user


def realtime(app, tts, server, user_id=None, request_type="tts"):
    app.config["TTS_ENGINE"] = "realtime"
    return tts.RealtimeSpeechEngine("sk-test", user_id, request_type,
                                    connect=server.connect,
                                    clock=server.clock)


def _rows(**kw):
    return APICostLog.query.filter_by(**kw).order_by(APICostLog.id).all()


# ── Which engine ────────────────────────────────────────────────────────

def test_the_default_is_the_speech_api_engine(app, tts):
    assert Config.TTS_ENGINE == "speech"
    engine = tts.open_speech_engine("sk-test")
    assert isinstance(engine, tts.SpeechAPIEngine)
    assert (engine.model, engine.voice) == ("gpt-4o-mini-tts", "alloy")
    assert tts.speech_settings() == ("speech", "gpt-4o-mini-tts", "alloy")


def test_the_setting_picks_the_realtime_engine_and_its_model(app, tts):
    app.config.update(TTS_ENGINE="realtime",
                      TTS_REALTIME_MODEL="gpt-realtime-2.1",
                      TTS_REALTIME_VOICE="marin")
    engine = tts.open_speech_engine("sk-test")
    assert isinstance(engine, tts.RealtimeSpeechEngine)
    assert (engine.model, engine.voice) == ("gpt-realtime-2.1", "marin")
    assert tts.speech_settings() == ("realtime", "gpt-realtime-2.1", "marin")
    engine.close()


def test_the_speech_api_engine_is_unchanged(app, tts, alice, tmp_path):
    """Billed per minute under gpt-4o-mini-tts, as before #848."""
    calls = []

    def fake(client, text, path, section_end=False, mark=None):
        calls.append((text, section_end))
        return RealAudioSegment.silent(duration=2000)

    tts.synthesize_to_file = fake
    engine = tts.open_speech_engine("sk-test", alice.id, "cohort_tts")
    engine.synthesize("Hello there.", tmp_path / "a.mp3", section_end=True)
    assert calls == [("Hello there.", True)]
    (row,) = _rows()
    assert (row.model_id, row.request_type, row.audio_duration_seconds) == (
        "gpt-4o-mini-tts", "cohort_tts", 2.0)
    assert row.cost_microdollars == round(2 / 60 * 0.015 * 1_000_000)


# ── A realtime part ─────────────────────────────────────────────────────

@pytest.mark.skipif(shutil.which("ffmpeg") is None or
                    shutil.which("ffprobe") is None,
                    reason="encoding needs ffmpeg")
@pytest.mark.parametrize("section_end", [False, True])
def test_a_realtime_part_is_a_128_kbps_mp3_as_long_as_the_reading(
        app, tts, tmp_path, section_end):
    server = FakeServer(reading_events(speech_pcm(7.0) + quiet(0.3), TEXT))
    engine = realtime(app, tts, server)
    path = tmp_path / "part.mp3"
    segment = engine.synthesize(TEXT, path, section_end=section_end)
    engine.close()

    expected = 7.3 + (0.9 if section_end else 0.0)
    assert len(segment) / 1000.0 == pytest.approx(expected, abs=0.02)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,bit_rate:stream=codec_name,sample_rate,channels",
         "-of", "json", str(path)], capture_output=True, text=True,
        check=True).stdout)
    stream = probe["streams"][0]
    assert (stream["codec_name"], stream["sample_rate"], stream["channels"]) == (
        "mp3", "24000", 1)
    assert float(probe["format"]["duration"]) == pytest.approx(expected, abs=0.15)
    assert int(probe["format"]["bit_rate"]) == pytest.approx(128000, rel=0.03)
    # The rest of the code counts 16,000 bytes a second of MP3.
    assert path.stat().st_size / expected == pytest.approx(
        tts.TTS_MP3_BYTES_PER_SEC, rel=0.05)


def test_the_loore_name_is_sent_as_lore(app, tts, tmp_path):
    text = "Welcome to Loore, the place for what you mean."
    sent = tts.spoken_text(text)
    FakeOpenAI.heard = sent
    server = FakeServer(reading_events(
        speech_pcm(rs.expected_seconds(sent, rs.CheckSettings())), sent))
    engine = realtime(app, tts, server)
    engine.synthesize(text, tmp_path / "p.mp3")
    (create,) = server.sent("response.create")
    assert create["response"]["input"][0]["content"][0]["text"] == sent


def test_each_reading_is_billed_from_its_tokens_rejected_ones_too(
        app, tts, alice, tmp_path):
    answer = reading_events(speech_pcm(0.6), "OK")
    server = FakeServer(answer, good())
    engine = realtime(app, tts, server, alice.id)
    engine.synthesize(TEXT, tmp_path / "p.mp3")

    readings = _rows(model_id="gpt-realtime-2.1-mini")
    assert [r.request_ref for r in readings] == ["speech:rejected", None]
    prices = Config.REALTIME_SPEECH_PRICING["gpt-realtime-2.1-mini"]
    for row in readings:
        audio_tokens = row.output_tokens - 60
        assert row.input_tokens == 120 and row.request_type == "tts"
        assert row.cost_microdollars == round(
            120 * prices["text_input_per_mtok"]
            + 60 * prices["text_output_per_mtok"]
            + audio_tokens * prices["audio_output_per_mtok"])
        assert row.audio_duration_seconds > 0
    # The kept reading was edge-checked as one clip of its whole audio.
    (check,) = _rows(model_id="gpt-4o-transcribe")
    assert (check.request_type, check.request_ref) == ("tts", "speech:check")
    assert check.audio_duration_seconds == pytest.approx(
        readings[1].audio_duration_seconds)
    assert check.cost_microdollars == round(
        check.audio_duration_seconds / 60 * 0.006 * 1_000_000)
    calls = FakeOpenAI.last.audio.transcriptions.calls
    assert [c["model"] for c in calls] == ["gpt-4o-transcribe"]
    assert calls[0]["file"][1][:4] == b"RIFF"

    # The month's spend, the per-user cap and the admin's totals all sum
    # cost_microdollars: every row is counted once, none is free.
    from backend.utils.spend import get_month_spend_microdollars
    total = sum(r.cost_microdollars for r in _rows())
    assert total > 0 and all(r.cost_microdollars > 0 for r in _rows())
    assert get_month_spend_microdollars(app.config, provider="openai") == total


def test_a_part_that_fails_every_attempt_fails_as_a_speech_call_does(
        app, tts, alice, tmp_path):
    answer = reading_events(speech_pcm(0.6), "OK")
    server = FakeServer(answer, answer, answer)
    engine = realtime(app, tts, server, alice.id)
    path = tmp_path / "p.mp3"
    with pytest.raises(tts.TTSCallFailed):
        engine.synthesize(TEXT, path)
    assert not path.exists()
    assert [r.request_ref for r in _rows()] == ["speech:rejected"] * 3


def test_a_reading_cut_short_is_billed_by_estimate(app, tts, alice, tmp_path):
    dropped = good()[:3] + [ConnectionResetError()]
    server = FakeServer(dropped, good())
    engine = realtime(app, tts, server, alice.id)
    engine.synthesize(TEXT, tmp_path / "p.mp3")
    first, kept = _rows(model_id="gpt-realtime-2.1-mini")
    assert first.request_ref == "speech:rejected:estimated"
    assert first.cost_microdollars > 0
    assert kept.request_ref is None


def test_without_a_user_nothing_is_written_but_costs_are_kept(
        app, tts, tmp_path):
    """The benchmark script's way: no cost row."""
    engine = realtime(app, tts, FakeServer(good()))
    engine.synthesize(TEXT, tmp_path / "p.mp3")
    assert _rows() == []
    assert [c[0] for c in engine.costs] == ["reading", "check"]


def test_the_edge_check_can_be_turned_off(app, tts, alice, tmp_path):
    app.config["TTS_READ_CHECK_EDGE"] = False
    engine = realtime(app, tts, FakeServer(good()), alice.id)
    engine.synthesize(TEXT, tmp_path / "p.mp3")
    assert _rows(model_id="gpt-4o-transcribe") == []


# ── Stored audio stays; a half-finished run is made again whole ────────

def _node(user, content=TEXT, **kw):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat", token_count=1, **kw)
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


def _no_engine(*a, **k):
    raise AssertionError("no speech may be made for stored audio")


@pytest.mark.parametrize("engine,model", [
    ("speech", None), ("realtime", "gpt-realtime-2.1-mini"),
    ("realtime", "gpt-realtime-2.1"), ("elevenlabs", None),
    ("azure", None)])
def test_complete_audio_is_served_whatever_the_engine(
        app, tts, alice, engine, model):
    """Peter, 2026-12-08: old audio is not made again because the model
    changed. Nothing compares the stored model with the current one."""
    app.config["TTS_ENGINE"] = engine
    if model:
        app.config["TTS_REALTIME_MODEL"] = model
    tts.open_speech_engine = _no_engine
    tts.synthesize_to_file = _no_engine
    url = f"/media/user/{alice.id}/node/1/tts.mp3?v=7"
    node = _node(alice, audio_tts_url=url, tts_task_status="completed")
    result = tts.generate_tts_audio(MagicMock(), node.id,
                                    str(app.audio_root))
    assert result["tts_url"] == url and result["status"] == "completed"
    _db.session.expire_all()
    assert _db.session.get(Node, node.id).audio_tts_url == url

    profile = UserProfile(user_id=alice.id, generated_by="user",
                          tokens_used=0, ai_usage="chat",
                          audio_tts_url="/media/p/tts.mp3")
    profile.set_content("A profile.")
    item = ExternalItem(user_id=alice.id, source="web_clip",
                        external_id="x", title="T", url="https://e.org",
                        audio_tts_url="/media/i/tts.mp3")
    item.set_content("An item.")
    _db.session.add_all([profile, item])
    _db.session.commit()
    assert tts.generate_tts_audio_for_profile(
        MagicMock(), profile.id, str(app.audio_root))["tts_url"] == (
        "/media/p/tts.mp3")
    assert tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root))["tts_url"] == (
        "/media/i/tts.mp3")


class FakeEngine:
    """An engine that records the parts it makes; *fail_at* (from 1)
    fails that part."""

    def __init__(self, name, fail_at=None):
        self.name, self.fail_at, self.calls = name, fail_at, []

    def __call__(self, api_key, cost_user_id=None, request_type="tts",
                 config=None, voice=None):
        return self

    def synthesize(self, text, path, section_end=False, mark=None):
        self.calls.append(text)
        if len(self.calls) == self.fail_at:
            raise RuntimeError("TTSCallFailed")
        segment = RealAudioSegment.silent(duration=500, frame_rate=24000)
        segment.export(str(path), format="mp3")
        return segment

    def close(self):
        pass


LONG_TEXT = "## Alpha\n" + ("A sentence that pads the chapter out. " * 12) + (
    "\n## Beta\n" + "Another sentence for the second chapter. " * 90)


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="parts are real MP3s")
def test_a_half_finished_run_is_made_again_whole_after_the_engine_changed(
        app, tts, alice, monkeypatch):
    monkeypatch.setattr(tts, "decrypt_file",
                        lambda p: Path(p).read_bytes())
    node = _node(alice, LONG_TEXT)
    first = FakeEngine("speech", fail_at=3)
    tts.open_speech_engine = first
    with pytest.raises(RuntimeError):
        tts.generate_tts_audio(MagicMock(), node.id, str(app.audio_root))
    made = TTSChunk.query.filter_by(node_id=node.id, status="completed").count()
    assert made == 2

    # The engine changes before the retry (on the same engine the retry
    # would keep those 2 parts: test_tts_chunk_cost_resume.py).
    app.config["TTS_ENGINE"] = "realtime"
    retry = FakeEngine("realtime")
    tts.open_speech_engine = retry
    result = tts.generate_tts_audio(MagicMock(), node.id, str(app.audio_root))
    assert result["status"] == "completed"
    # Every part again, with the new engine: one audio, one voice.
    parts = [c for c, _t, _s in tts.section_aware_chunk_text(
        tts._node_spoken_text(LONG_TEXT))]
    assert retry.calls == parts
    rows = TTSChunk.query.filter_by(node_id=node.id).all()
    assert len(rows) == len(parts)
    assert all(r.status == "completed" for r in rows)


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="parts are real MP3s")
@pytest.mark.parametrize("what", [
    "entry set to None", "entry deleted", "account set to None",
    "entry gone", "profile set to None", "all content on hold"])
def test_a_reading_stops_when_its_owner_says_so_meanwhile(
        app, tts, alice, what):
    """A long text takes minutes. What is decided meanwhile counts from
    the next part on: after the first part nothing more is sent."""
    from datetime import datetime
    from backend.models import UserDataPurgeHidden
    profile = "profile" in what
    if profile:
        row = UserProfile(user_id=alice.id, generated_by="user",
                          tokens_used=0, ai_usage="chat")
        row.set_content(LONG_TEXT)
        _db.session.add(row)
        _db.session.commit()
    else:
        row = _node(alice, LONG_TEXT)
    cls, row_id, user_id = type(row), row.id, alice.id

    class Meanwhile(FakeEngine):
        def synthesize(self, *a, **k):
            segment = super().synthesize(*a, **k)
            if what == "entry deleted":
                _db.session.get(cls, row_id).deleted_at = datetime.utcnow()
            elif what == "entry gone":
                TTSChunk.query.filter_by(node_id=row_id).delete()
                _db.session.execute(_db.delete(Node.__table__).where(
                    Node.__table__.c.id == row_id))
            elif what == "account set to None":
                _db.session.get(User, user_id).default_ai_usage = "none"
            elif what == "all content on hold":
                _db.session.add(UserDataPurgeHidden(
                    job_id=1, kind="node", row_id=row_id))
            else:
                _db.session.get(cls, row_id).ai_usage = "none"
            _db.session.commit()
            return segment

    engine = Meanwhile("speech")
    tts.open_speech_engine = engine
    job = (tts.generate_tts_audio_for_profile if profile
           else tts.generate_tts_audio)
    if what == "entry gone":
        # The part just made has no entry to belong to any more.
        with pytest.raises(Exception):
            job(MagicMock(), row_id, str(app.audio_root))
    else:
        assert job(MagicMock(), row_id, str(app.audio_root), user_id)[
            "status"] == "refused"
        _db.session.expire_all()
        kept = _db.session.get(cls, row_id)
        assert kept.tts_task_status == "failed"
        assert kept.audio_tts_url is None
    assert len(engine.calls) == 1


def test_the_speech_engine_digest_is_the_one_made_before_848(app, tts):
    """A run that stopped before the merge keeps its parts on retry."""
    old = hmac.new(b"test-secret", "\x00".join(
        ["tts-chunk", "gpt-4o-mini-tts", "alloy", "", "Some text."]).encode(),
        hashlib.sha256).hexdigest()
    assert tts.tts_chunk_digest("Some text.", False) == old
    app.config["TTS_ENGINE"] = "realtime"
    realtime_digest = tts.tts_chunk_digest("Some text.", False)
    assert realtime_digest != old
    app.config["TTS_REALTIME_VOICE"] = "marin"
    assert tts.tts_chunk_digest("Some text.", False) != realtime_digest
    app.config["TTS_REALTIME_VOICE"] = "alloy"
    app.config["TTS_REALTIME_MODEL"] = "gpt-realtime-2.1"
    assert tts.tts_chunk_digest("Some text.", False) != realtime_digest


# ── The clips, the streamed reply's audio side ─────────────────────────

def test_clip_keys_stay_on_the_speech_engine_and_change_on_realtime(
        app, tts, monkeypatch):
    import backend.tasks as tasks_pkg
    from backend.utils import announcement_audio as aa
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setattr(tasks_pkg, "tts", tts, raising=False)
    text = aa.ANNOUNCEMENT_TEXTS["one"]
    before = hashlib.sha256("\x00".join(
        [aa.ANNOUNCEMENT, "gpt-4o-mini-tts", "alloy", text]).encode()
    ).hexdigest()[:16]
    assert aa.clip_key("one") == before
    app.config["TTS_ENGINE"] = "realtime"
    assert aa.clip_key("one") != before


def test_clips_are_made_by_the_engine_and_billed_to_the_asker(
        app, tts, monkeypatch, tmp_path):
    import backend.tasks as tasks_pkg
    from backend.utils import announcement_audio as aa
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setattr(tasks_pkg, "tts", tts, raising=False)
    opened = []

    class Engine(FakeEngine):
        def __call__(self, api_key, cost_user_id=None, request_type="tts",
                     config=None, voice=None):
            opened.append((cost_user_id, request_type))
            return self

    tts.open_speech_engine = Engine("realtime")
    seconds = aa._synthesize("A clip.", tmp_path / "c.mp3", 42)
    assert opened == [(42, "tts")]
    assert seconds == pytest.approx(0.5)


def test_the_streamed_reply_uses_the_engine_and_closes_it(app, tts,
                                                          monkeypatch):
    import backend.tasks as tasks_pkg
    from backend.utils import tts_stream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setattr(tasks_pkg, "tts", tts, raising=False)
    closed = []

    class Engine(FakeEngine):
        def close(self):
            closed.append(True)

    engine = Engine("realtime")
    seen = []
    tts.open_speech_engine = lambda key, user_id=None, request_type="tts": (
        seen.append(user_id) or engine)
    audio = tts_stream.OpenAITTSAudio("sk-test", 7)
    assert seen == [7]
    audio.close()
    assert closed == [True]


# ── Settings checked at boot ────────────────────────────────────────────

def _settings(**over):
    config = {k: getattr(Config, k) for k in SETTING_KEYS}
    config.update(over)
    return config


def test_the_default_settings_boot():
    from backend import validate_tts_settings
    validate_tts_settings(_settings())
    validate_tts_settings(_settings(TTS_ENGINE="realtime",
                                    TTS_REALTIME_MODEL="gpt-realtime-2.1",
                                    TTS_REALTIME_VOICE="cedar"))


@pytest.mark.parametrize("over,named", [
    ({"TTS_ENGINE": "realtme"}, "TTS_ENGINE"),
    ({"TTS_REALTIME_VOICE": "nova"}, "TTS_REALTIME_VOICE"),
    ({"TTS_REALTIME_MODEL": "gpt-realtime-9"}, "TTS_REALTIME_MODEL"),
    ({"TTS_READ_CHECK_RETRIES": -1}, "TTS_READ_CHECK_RETRIES"),
    # A.237: checked with every engine; the key once it is the engine.
    ({"TTS_ELEVENLABS_MODEL": "eleven_v3"}, "TTS_ELEVENLABS_MODEL"),
    ({"TTS_ELEVENLABS_VOICE": "Brian Two"}, "TTS_ELEVENLABS_VOICE"),
    ({"TTS_ELEVENLABS_VOICE": "../models"}, "TTS_ELEVENLABS_VOICE"),
    ({"TTS_ELEVENLABS_USD_PER_1K_CHARS": -1}, "USD_PER_1K_CHARS"),
    ({"TTS_ENGINE": "elevenlabs"}, "ELEVENLABS_API_KEY"),
    # A.238
    ({"TTS_AZURE_VOICE": "Ava"}, "TTS_AZURE_VOICE"),
    ({"TTS_AZURE_VOICE": "en-US-Ava:DragonHDV3Neural"}, "TTS_AZURE_VOICE"),
    ({"TTS_AZURE_VOICE": "en-US-AvaNeural'><x/>"}, "TTS_AZURE_VOICE"),
    ({"TTS_AZURE_VOICES": "cs-CZ-VlastaNeural"}, "TTS_AZURE_VOICES"),
    ({"TTS_AZURE_VOICES": "sk=cs-CZ-VlastaNeural"}, "TTS_AZURE_VOICES"),
    ({"AZURE_SPEECH_REGION": "example.org/"}, "AZURE_SPEECH_REGION"),
    ({"TTS_AZURE_USD_PER_1M_CHARS": -1}, "TTS_AZURE_USD_PER_1M_CHARS"),
    ({"TTS_AZURE_HD_USD_PER_1M_CHARS": -1}, "TTS_AZURE_HD_USD_PER_1M_CHARS"),
    ({"AZURE_SPEECH_PRICING": {"azure-neural": {
        "usd_per_1m_chars": 15.0, "own_price": "TTS_AZURE_USD_PER_1M_CHARS"}}},
     "azure-neural-hd"),
    ({"TTS_ENGINE": "azure"}, "AZURE_SPEECH_KEY"),
    ({"TTS_ENGINE": "azure", "AZURE_SPEECH_KEY": "a1\nb2"},
     "AZURE_SPEECH_KEY"),
    ({"TTS_ENGINE": "azure", "AZURE_SPEECH_KEY": "a1 # mine"},
     "AZURE_SPEECH_KEY"),
    ({"TTS_ENGINE": "elevenlabs", "ELEVENLABS_API_KEY": "sk_1\nsk_2"},
     "ELEVENLABS_API_KEY"),
    ({"TTS_ENGINE": "elevenlabs", "ELEVENLABS_API_KEY": "sk_1 # mine"},
     "ELEVENLABS_API_KEY"),
])
def test_a_wrong_setting_refuses_to_boot(over, named):
    from backend import validate_tts_settings
    with pytest.raises(RuntimeError) as e:
        validate_tts_settings(_settings(**over))
    assert named in str(e.value)


def test_the_config_defaults_are_the_checks_defaults(app, tts):
    """One value per threshold: what production runs (config.py) is what
    the checks were calibrated and tested with (CheckSettings)."""
    from dataclasses import fields
    from backend.utils.realtime_speech import CheckSettings
    from_config = tts.realtime_check_settings(
        {k: getattr(Config, k) for k in SETTING_KEYS})
    defaults = CheckSettings()
    for f in fields(CheckSettings):
        assert getattr(from_config, f.name) == getattr(defaults, f.name), f.name


def test_both_realtime_models_have_a_price_row():
    prices = Config.REALTIME_SPEECH_PRICING
    assert prices["gpt-realtime-2.1-mini"]["audio_output_per_mtok"] == 20.00
    assert prices["gpt-realtime-2.1"]["audio_output_per_mtok"] == 64.00
    assert prices["gpt-realtime-2.1"]["text_input_per_mtok"] == 4.00


def test_cached_input_is_priced_as_cached(app):
    from backend.utils.cost import calculate_realtime_speech_cost_microdollars
    usage = {"input_token_details": {
        "text_tokens": 1000, "audio_tokens": 0,
        "cached_tokens_details": {"text_tokens": 400, "audio_tokens": 0}},
        "output_token_details": {"text_tokens": 300, "audio_tokens": 1200}}
    p = Config.REALTIME_SPEECH_PRICING["gpt-realtime-2.1-mini"]
    assert calculate_realtime_speech_cost_microdollars(
        "gpt-realtime-2.1-mini", usage) == round(
        600 * p["text_input_per_mtok"] + 400 * p["cached_text_input_per_mtok"]
        + 300 * p["text_output_per_mtok"]
        + 1200 * p["audio_output_per_mtok"])


def test_a_model_without_a_price_is_never_recorded_as_free(app):
    from backend.utils.cost import calculate_realtime_speech_cost_microdollars
    with pytest.raises(KeyError):
        calculate_realtime_speech_cost_microdollars("gpt-unknown", {})


# ── Timing per engine ───────────────────────────────────────────────────

def test_the_timing_model_follows_the_engine(app):
    from backend.utils.tts_stream_text import SpeechSchedule
    speech = audio_processing.speech_rates()
    assert speech.gen_chars_per_sec == 106.0
    assert speech.overhead_secs == 7.0
    app.config["TTS_ENGINE"] = "realtime"
    realtime_rates = audio_processing.speech_rates()
    assert realtime_rates == audio_processing.SPEECH_RATES["realtime"]
    text = "A sentence of some length to fill a reply. " * 60
    first_speech = audio_processing.section_aware_chunk_text(
        text, rates=speech)[0][0]
    first_realtime = audio_processing.section_aware_chunk_text(text)[0][0]
    assert len(first_speech) <= 318 and len(first_realtime) <= 324
    schedule = SpeechSchedule(realtime_rates)
    assert schedule.first_chunk_chars == 324
    assert schedule.overhead == realtime_rates.overhead_secs
    assert SpeechSchedule().first_chunk_chars == 318


def test_outside_an_app_the_speech_api_timing_applies():
    assert audio_processing.speech_rates() == (
        audio_processing.SPEECH_RATES["speech"])
