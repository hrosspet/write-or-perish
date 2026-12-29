"""GET /api/voices, a voice's sample, the setting "speech_voice" and `flask
voice-samples` (A.259). The samples are small files made here; the service
is the stand-in of test_azure_speech."""
import json
import sys

import pytest

from backend.tests.test_azure_speech import (  # noqa: F401
    HD, VOICE, azure, needs_ffmpeg)
from backend.tests.test_read_routes import (  # noqa: F401
    app, _login, _make_user, _db)
from backend.tests.test_speech_engine_switch import (
    Config, RealAudioSegment, SETTING_KEYS, _load_tts_tasks)
from backend.utils import speech_voices, voice_samples

NOVA = "en-US-Nova-DragonHDLatestNeural"
ADA = "en-GB-AdaMultilingualNeural"


@pytest.fixture
def server(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.routes.dashboard import dashboard_bp
    from backend.routes.voices import voices_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(voices_bp, url_prefix="/api/voices")
    for key in SETTING_KEYS:
        monkeypatch.setitem(app.config, key, getattr(Config, key))
    monkeypatch.setitem(app.config, "TTS_ENGINE", "azure")
    monkeypatch.setenv("AUDIO_STORAGE_PATH", str(tmp_path))
    return app


def _client(app, user):  # noqa: F811
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    if user is not None:
        _login(client, user.id)
    return client


def _samples(*ids):
    folder = voice_samples.folder()
    folder.mkdir(parents=True, exist_ok=True)
    for voice_id in ids:
        (folder / f"{voice_id}.mp3").write_bytes(b"ID3" + voice_id.encode())
        voice_samples._put_in_index(
            voice_id, {"seconds": 11.2, "volume": 0.9, "v": "abc"})


def _ana():
    user = _make_user("ana")
    _db.session.commit()
    return user


# ── GET /api/voices ─────────────────────────────────────────────────────

def test_the_offer(server):
    ana = _ana()
    _samples(VOICE, NOVA)
    client = _client(server, ana)
    offer = client.get("/api/voices").get_json()
    assert (offer["current"], offer["default"]) == (None, VOICE)
    assert offer["text"] == voice_samples.SAMPLE_TEXT
    assert offer["voices"] == [
        {"id": VOICE, "name": "Seraphina", "sex": "woman", "home": "German",
         "kind": "standard", "sample": f"/api/voices/{VOICE}.mp3?v=abc",
         "volume": 0.9, "seconds": 11.2},
        {"id": NOVA, "name": "Nova HD", "sex": "woman", "home": "US English",
         "kind": "hd", "sample": f"/api/voices/{NOVA}.mp3?v=abc",
         "volume": 0.9, "seconds": 11.2}]
    # No name of Microsoft's, no price.
    assert "Microsoft" not in json.dumps(offer) and HD not in json.dumps(offer)


def test_the_persons_own_voice_is_named_without_a_sample(server):
    ana = _ana()
    ana.speech_voice = ADA
    _db.session.commit()
    _samples(NOVA)
    offer = _client(server, ana).get("/api/voices").get_json()
    assert offer["current"] == ADA
    assert {v["id"]: v["sample"] is None for v in offer["voices"]} == {
        VOICE: True, ADA: True, NOVA: False}


def test_a_voice_that_was_taken_off_the_list(server):
    """The page tells by the id that isn't among the voices."""
    ana = _ana()
    ana.speech_voice = "de-DE-GoneMultilingualNeural"
    _db.session.commit()
    _samples(VOICE)
    offer = _client(server, ana).get("/api/voices").get_json()
    assert offer["current"] == "de-DE-GoneMultilingualNeural"
    assert [v["id"] for v in offer["voices"]] == [VOICE]


@pytest.mark.parametrize("why", ["speech", "realtime", "no samples",
                                 "another default"])
def test_no_choice_answers_404(server, monkeypatch, why):
    if why != "no samples":
        _samples(VOICE)
    if why == "another default":
        monkeypatch.setitem(server.config, "TTS_AZURE_VOICE",
                            "cs-CZ-AntoninNeural")
    elif why != "no samples":
        monkeypatch.setitem(server.config, "TTS_ENGINE", why)
    assert _client(server, _ana()).get("/api/voices").status_code == 404


def test_only_for_the_signed_in(server):
    _samples(VOICE)
    client = _client(server, None)
    for path in ("/api/voices", f"/api/voices/{VOICE}.mp3"):
        assert client.get(path).status_code in (302, 401)


def test_a_sample_is_a_stored_file(server):
    _samples(VOICE)
    (voice_samples.folder() / "secret.mp3").write_bytes(b"no voice")
    client = _client(server, _ana())
    r = client.get(f"/api/voices/{VOICE}.mp3?v=abc")
    assert r.data == b"ID3" + VOICE.encode() and r.mimetype == "audio/mpeg"
    assert "max-age=2592000" in r.headers["Cache-Control"]
    # The address of an earlier file is not kept.
    old = client.get(f"/api/voices/{VOICE}.mp3?v=old")
    assert "max-age=2592000" not in old.headers["Cache-Control"]
    for name in (ADA, "secret", "samples", "..%2Fsecret"):
        assert client.get(f"/api/voices/{name}.mp3").status_code == 404


# ── The setting ─────────────────────────────────────────────────────────

def test_the_choice_is_saved_and_taken_back(server):
    ana = _ana()
    client = _client(server, ana)
    for value in (NOVA, VOICE, None):
        r = client.put("/api/dashboard/user", json={"speech_voice": value})
        assert r.status_code == 200
        _db.session.refresh(ana)
        assert ana.speech_voice == value


@pytest.mark.parametrize("value", [
    HD, "Nova", "", "en-US-JennyMultilingualNeural", "cs-CZ-AntoninNeural",
    7, True, [NOVA], {"id": NOVA}])
def test_only_a_listed_voice_can_be_saved(server, value):
    ana = _ana()
    r = _client(server, ana).put("/api/dashboard/user",
                                 json={"speech_voice": value,
                                       "craft_mode": True})
    assert r.status_code == 400
    _db.session.rollback()
    _db.session.refresh(ana)
    assert ana.speech_voice is None and not ana.craft_mode


def test_another_engine_takes_no_choice_and_keeps_the_one_made(
        server, monkeypatch):
    ana = _ana()
    client = _client(server, ana)
    client.put("/api/dashboard/user", json={"speech_voice": NOVA})
    monkeypatch.setitem(server.config, "TTS_ENGINE", "realtime")
    r = client.put("/api/dashboard/user", json={"speech_voice": ADA})
    assert r.status_code == 400
    assert client.put("/api/dashboard/user",
                      json={"craft_mode": True}).status_code == 200
    _db.session.expire_all()
    assert _db.session.get(type(ana), ana.id).speech_voice == NOVA


# ── The samples ─────────────────────────────────────────────────────────

@pytest.fixture
def making(server, azure, monkeypatch):  # noqa: F811
    """The command, its requests led to the stand-in, three voices on the
    list."""
    import httpx
    from backend.utils import azure_speech as az
    from backend.voices_cli import voice_samples_command
    tts = _load_tts_tasks(server)
    monkeypatch.setattr(tts, "AudioSegment", RealAudioSegment)
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setitem(server.config, "AZURE_SPEECH_KEY", "key-1")
    monkeypatch.setattr(speech_voices, "listed", lambda: [
        speech_voices.by_id(i) for i in (ADA, NOVA, VOICE)])
    fake = azure()
    real = httpx.Client
    monkeypatch.setattr(az.httpx, "Client", lambda **kw: real(
        **{**kw, "base_url": fake.url}))
    server.cli.add_command(voice_samples_command)

    def run(*args):
        return server.test_cli_runner().invoke(
            args=["voice-samples", *args])
    run.fake = fake
    return run


def test_without_make_nothing_is_asked(making):
    result = making()
    assert result.exit_code == 0, result.output
    assert "3 voices, 3 without a sample. To make: 3" in result.output
    # 194 characters, two standard voices and one HD.
    assert len(voice_samples.SAMPLE_TEXT) == 194
    assert "0.01 USD" in result.output
    assert making.fake.requests == [] and voice_samples.index() == {}


@needs_ffmpeg
def test_the_missing_samples_are_made_once(making):
    assert making("--make").exit_code == 0
    asked = [r.voice.get("name") for r in making.fake.requests]
    assert asked == [VOICE, ADA, HD]            # the default first
    assert {r.text for r in making.fake.requests} == {
        voice_samples.SAMPLE_TEXT}
    index = voice_samples.index()
    assert set(index) == {VOICE, ADA, NOVA}
    assert all(s["volume"] == 1 and s["seconds"] > 5 and s["v"]
               for s in index.values())
    assert "To make: 0" in making("--make").output
    assert len(making.fake.requests) == 3
    assert making("--make", "--again", ADA).exit_code == 0
    assert len(making.fake.requests) == 4
    assert not list(voice_samples.folder().glob(".*"))


@needs_ffmpeg
def test_a_voice_that_is_gone_gets_no_sample_of_the_default(making):
    making.fake.answers = [None, 400, None]
    result = making("--make")
    assert result.exit_code == 1 and f"{ADA}: not made" in result.output
    assert set(voice_samples.index()) == {VOICE, NOVA}
    assert not voice_samples.path_of(speech_voices.by_id(ADA)).exists()


def test_the_command_needs_this_engine_and_known_voices(making, server,
                                                        monkeypatch):
    assert "Not on the list" in making("--again", "Nova").output
    monkeypatch.setitem(server.config, "TTS_ENGINE", "speech")
    assert "TTS_ENGINE is not azure" in making("--make").output
    assert making.fake.requests == []
