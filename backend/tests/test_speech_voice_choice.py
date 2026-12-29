"""Loore's voice, chosen by each person (A.259), in everything that is
read: the list; whose voice reads; a change of the setting while a text is
read; what is stored already; a chosen voice Microsoft doesn't have; the
clips. The service is the stand-in of test_azure_speech: no request leaves
the machine. The routes are in test_voices_routes.
"""
import re
import sys
from unittest.mock import MagicMock

import pytest

from backend.tests.test_azure_speech import (  # noqa: F401
    CS, EN, HD, VOICE, _then, azure, needs_ffmpeg, switched_on)
from backend.tests.test_speech_engine_switch import (  # noqa: F401
    _db, _no_engine, _node, _rows, alice, app, tts)
from backend.tests.test_speech_parts import _set
from backend.models import ExternalItem, TTSChunk, User, UserProfile
from backend.utils import azure_speech as az
from backend.utils import speech_voices, text_language

NOVA = "en-US-Nova-DragonHDLatestNeural"        # the id; HD is her name
ADA = "en-GB-AdaMultilingualNeural"
LONG = "## The river\n" + EN * 3 + "\n\n## The café\n" + EN * 3


def _choose(user, voice_id):
    user.speech_voice = voice_id
    _db.session.commit()


def _user(name, voice_id=None):
    user = User(username=name, approved=True, plan="alpha",
                speech_voice=voice_id)
    _db.session.add(user)
    _db.session.commit()
    return user


def _voices(server):
    return [r.voice.get("name") for r in server.requests]


def _read(tts, app, node, asker=None):  # noqa: F811
    return tts.generate_tts_audio(
        MagicMock(), node.id, str(app.audio_root),
        asker.id if asker else None)


# ── The list ────────────────────────────────────────────────────────────

def test_every_listed_voice_can_read_whatever_loore_reads():
    voices = speech_voices.listed()
    assert len(voices) == 115
    assert len({v.id for v in voices}) == len({v.voice for v in voices}) == 115
    for v in voices:
        assert re.fullmatch(r"[A-Za-z0-9-]{8,64}", v.id), v
        assert az.is_voice(v.voice) and v.id == v.voice.replace(":", "-"), v
        assert all(az._says(v.voice, x) for x in text_language.LOCALES), v
        assert v.kind == ("hd" if az.is_hd(v.voice) else "standard"), v
        assert v.sex in ("woman", "man", None) and v.name and v.home, v
    assert [v.name for v in voices if v.sex is None] == ["Fable"]


def test_no_two_voices_have_the_same_name():
    """The page, the Account row and the phones show the name as it is."""
    names = [v.name for v in speech_voices.listed()]
    assert len(set(names)) == len(names)
    assert {"Ava", "Ava HD", "Ava HD 2"} <= set(names)
    for v in speech_voices.listed():
        assert (" HD" in v.name) == (v.kind == "hd"), v


def test_the_default_is_on_the_list(app):  # noqa: F811
    assert speech_voices.default_voice().name == "Seraphina"
    app.config["TTS_AZURE_VOICE"] = "cs-CZ-AntoninNeural"
    assert speech_voices.default_voice() is None


@pytest.mark.parametrize("value", [None, "", "Nova", HD, "xx", 7, ["a"]])
def test_only_an_id_of_the_list_is_a_choice(value):
    assert speech_voices.by_id(value) is None


# ── Whose voice ─────────────────────────────────────────────────────────

def test_the_voice_is_the_persons_only_with_this_engine(app, alice):  # noqa: F811,E501
    _choose(alice, NOVA)
    for engine in ("speech", "realtime"):
        app.config["TTS_ENGINE"] = engine
        assert speech_voices.reading_voice(alice.id) == ""
    app.config["TTS_ENGINE"] = "azure"
    assert speech_voices.reading_voice(alice.id) == HD
    assert speech_voices.reading_voice(None) == ""
    _choose(alice, "de-DE-GoneMultilingualNeural")
    assert speech_voices.reading_voice(alice.id) == ""


def test_the_other_engines_are_opened_and_marked_as_before(app, tts, alice):  # noqa: F811,E501
    before = tts.speech_settings(), tts.tts_chunk_digest("Some text.", False)
    _choose(alice, NOVA)
    assert tts.open_speech_engine("sk-test", alice.id).voice == "alloy"
    assert (tts.speech_settings(voice=HD),
            tts.tts_chunk_digest("Some text.", False, HD)) == before


@needs_ffmpeg
def test_a_reading_has_the_voice_of_whoever_asked_for_it(
        app, tts, alice, azure, switched_on):  # noqa: F811
    server = azure()
    switched_on(server)
    _choose(alice, ADA)
    ben, cleo = _user("ben", NOVA), _user("cleo")
    for asker in (None, alice, ben, cleo):
        assert _read(tts, app, _node(alice, EN), asker)["status"] == (
            "completed")
    assert _voices(server) == [ADA, ADA, HD, VOICE]
    # Each at the price of the voice that read it, for the one who asked.
    assert [(r.user_id, r.model_id) for r in _rows()] == [
        (alice.id, "azure-neural"), (alice.id, "azure-neural"),
        (ben.id, "azure-neural-hd"), (cleo.id, "azure-neural")]


@needs_ffmpeg
def test_profile_and_reference_are_read_in_it_too(
        app, tts, alice, azure, switched_on):  # noqa: F811
    server = azure()
    switched_on(server)
    _choose(alice, NOVA)
    profile = UserProfile(user_id=alice.id, generated_by="user",
                          tokens_used=0, ai_usage="chat")
    profile.set_content(EN)
    item = ExternalItem(user_id=alice.id, source="web_clip",
                        external_id="x", title="Vodočet",
                        url="https://example.org")
    item.set_content(CS)
    _db.session.add_all([profile, item])
    _db.session.commit()
    tts.generate_tts_audio_for_profile(
        MagicMock(), profile.id, str(app.audio_root), alice.id)
    tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root), alice.id)
    assert set(_voices(server)) == {HD}


@needs_ffmpeg
def test_a_chosen_voice_reads_every_language(
        app, tts, alice, azure, switched_on):  # noqa: F811
    """The server's voices for single languages belong to its default."""
    server = azure()
    switched_on(server, TTS_AZURE_VOICES="cs=cs-CZ-AntoninNeural")
    _read(tts, app, _node(alice, CS))
    _choose(alice, NOVA)
    _read(tts, app, _node(alice, CS))
    assert _voices(server) == ["cs-CZ-AntoninNeural", HD]


# ── The setting changes ─────────────────────────────────────────────────

@needs_ffmpeg
def test_a_reading_under_way_is_finished_in_its_voice(
        app, tts, alice, azure, switched_on, monkeypatch):  # noqa: F811
    server = azure()
    switched_on(server)
    _choose(alice, ADA)
    first, second = _node(alice, LONG).id, _node(alice, EN).id
    alice_id = alice.id
    _then(monkeypatch, lambda: _set(User, alice_id, speech_voice=NOVA))
    for node_id in (first, second):
        tts.generate_tts_audio(MagicMock(), node_id, str(app.audio_root),
                               alice_id)
    voices = _voices(server)
    assert len(voices) > 2 and set(voices[:-1]) == {ADA}
    assert voices[-1] == HD
    # Marked as what they are: a retry in her voice would keep them.
    rows = TTSChunk.query.filter_by(node_id=first).order_by(
        TTSChunk.chunk_index).all()
    specs = tts.section_aware_chunk_text(LONG)
    assert rows[-1].text_digest == tts.tts_chunk_digest(
        specs[-1][0], False, ADA)


@needs_ffmpeg
def test_a_voice_turn_under_way_is_finished_in_its_voice(
        app, tts, alice, azure, switched_on, monkeypatch, tmp_path):  # noqa: F811,E501
    """Also its later entries: a turn that uses a tool writes two."""
    from backend.utils.tts_stream import OpenAITTSAudio, VoiceTTSStream
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    server = azure()
    switched_on(server)
    _choose(alice, ADA)
    nodes = [_node(alice, EN), _node(alice, EN)]
    alice_id = alice.id
    _then(monkeypatch, lambda: _set(User, alice_id, speech_voice=NOVA))
    turn = VoiceTTSStream(app, alice.id, tmp_path, threaded=False,
                          audio=OpenAITTSAudio(None, alice.id))
    for node in nodes:
        speech = turn.open_node(node)
        speech.feed((EN + " ") * 8)
        speech.release()
    turn.finish()
    assert len(server.requests) > 2 and set(_voices(server)) == {ADA}
    row = TTSChunk.query.filter_by(node_id=nodes[1].id).first()
    assert row.text_digest is not None
    assert OpenAITTSAudio(None, alice.id).chosen_voice == HD


@needs_ffmpeg
def test_what_is_read_already_is_not_read_again(
        app, tts, alice, azure, switched_on):  # noqa: F811
    server = azure()
    switched_on(server)
    node = _node(alice, EN)
    url = _read(tts, app, node, alice)["tts_url"]
    _choose(alice, NOVA)
    tts.open_speech_engine = _no_engine
    assert _read(tts, app, node, alice)["tts_url"] == url
    assert _voices(server) == [VOICE]


@needs_ffmpeg
def test_a_reading_that_failed_starts_over_in_the_new_voice(
        app, tts, alice, azure, switched_on, monkeypatch):  # noqa: F811
    """One audio never mixes two voices; with the same voice the parts
    made before are kept."""
    monkeypatch.setattr(tts, "decrypt_file",
                        lambda p: open(p, "rb").read())
    server = azure()
    switched_on(server)
    for change, kept in ((None, 1), (NOVA, 0)):
        server.answers = [None, 400]
        _choose(alice, ADA)
        node = _node(alice, LONG)
        with pytest.raises(tts.TTSCallFailed):
            _read(tts, app, node, alice)
        parts = len(tts.section_aware_chunk_text(LONG))
        if change:
            _choose(alice, change)
        server.answers, server.requests = [None], []
        _read(tts, app, node, alice)
        assert _voices(server) == [HD if change else ADA] * (parts - kept)


# ── A voice that isn't there ────────────────────────────────────────────

@needs_ffmpeg
@pytest.mark.parametrize("status", [400, 403, 404])
def test_the_default_reads_when_microsoft_refuses_the_voice(
        app, tts, alice, azure, switched_on, monkeypatch, status):  # noqa: F811,E501
    told = []
    monkeypatch.setattr(tts.sentry_sdk, "capture_message",
                        lambda message, **kw: told.append(message))
    server = azure(status, None)
    switched_on(server)
    _choose(alice, NOVA)
    assert _read(tts, app, _node(alice, LONG), alice)["status"] == "completed"
    voices = _voices(server)
    # Asked once; the whole text is then read in one voice.
    assert voices[0] == HD and len(voices) > 2 and set(voices[1:]) == {VOICE}
    assert {r.model_id for r in _rows()} == {"azure-neural"}
    assert len(told) == 1 and HD in told[0] and "river" not in told[0]


@needs_ffmpeg
def test_a_text_that_is_refused_fails_as_before(
        app, tts, alice, azure, switched_on):  # noqa: F811
    """The default refuses it too, so the voice isn't the reason. The next
    text is asked for in the chosen voice again."""
    server = azure(400, 400, None)
    switched_on(server)
    _choose(alice, NOVA)
    engine = tts.open_speech_engine(None, alice.id)
    with pytest.raises(tts.TTSCallFailed):
        engine.synthesize(EN, app.audio_root / "p.mp3")
    assert not engine.voice_refused
    engine.speaker.speak(EN)
    engine.close()
    assert _voices(server) == [HD, VOICE, HD]


@pytest.mark.parametrize("answers", [(None, 400), (401,), (429,), (500,)])
def test_no_other_trouble_changes_the_voice(
        app, tts, alice, azure, switched_on, answers):  # noqa: F811
    """A voice that has read is there; a wrong key, a full or a broken
    service has nothing to do with it."""
    server = azure(*answers)
    switched_on(server)
    _choose(alice, NOVA)
    speaker = tts.open_speech_engine(None, alice.id).speaker
    with pytest.raises(az.AzureSpeechFailed):
        for _ in range(2):
            speaker.speak(EN)
    speaker.close()
    assert set(_voices(server)) == {HD}


def test_the_default_itself_has_nothing_to_fall_back_on(
        app, tts, alice, azure, switched_on):  # noqa: F811
    server = azure(400)
    switched_on(server)
    for voice_id in (None, VOICE):
        _choose(alice, voice_id)
        with pytest.raises(az.AzureSpeechFailed):
            tts.open_speech_engine(None, alice.id).speaker.speak(EN)
    assert _voices(server) == [VOICE, VOICE]


# ── The clips ───────────────────────────────────────────────────────────

@pytest.fixture
def clips(app, tts, azure, switched_on, monkeypatch, tmp_path):  # noqa: F811
    from backend.utils import announcement_audio
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", tts)
    monkeypatch.setenv("AUDIO_STORAGE_PATH", str(tmp_path / "clips"))
    announcement_audio.server = azure()
    switched_on(announcement_audio.server)
    yield announcement_audio
    del announcement_audio.server


@needs_ffmpeg
def test_a_clip_is_kept_for_each_voice(clips, alice):  # noqa: F811
    ben = _user("ben", NOVA)
    first = clips.ensure_clip("one", alice.id)
    other = clips.ensure_clip("one", ben.id)
    assert first.key != other.key and first.path != other.path
    assert _voices(clips.server) == [VOICE, HD]
    _choose(alice, NOVA)
    assert clips.ensure_clip("one", alice.id).key == other.key
    _choose(alice, None)
    assert clips.ensure_clip("one", alice.id).key == first.key
    assert len(clips.server.requests) == 2


@needs_ffmpeg
def test_without_a_clip_in_the_voice_the_default_one_is_said(clips, alice):  # noqa: F811,E501
    ben = _user("ben", NOVA)
    assert clips.ensure_clip("one", ben.id, make=False) is None
    default = clips.ensure_clip("one", alice.id)
    # AI usage None: nothing may be made.
    assert clips.ensure_clip("one", ben.id, make=False).key == default.key
    # It can't be made.
    clips.server.answers = [500]
    assert clips.ensure_clip("one", ben.id).key == default.key
    clips.server.answers = [None]
    assert clips.ensure_clip("one", ben.id).key != default.key
