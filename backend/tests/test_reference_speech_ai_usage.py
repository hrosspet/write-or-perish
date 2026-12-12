"""Reading a saved reference aloud follows the account's AI usage.

A saved reference has no AI usage of its own, so the account's Default AI
usage decides whether its text goes to the speech model. The job checks
it when it runs (the setting can change after the job was queued), before
any speech client is made. The route's check is in
test_storage_ids_and_route_scope.py (TestSpeechFollowsAiUsage).

Runs the real backend.tasks.tts on in-memory sqlite with the fixtures of
test_speech_engine_switch.py. The speech client (tts.OpenAI) and its call
(tts.synthesize_to_file) are mocked: no request leaves this machine.
"""
import os
import shutil
from pathlib import Path
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest  # noqa: E402
from pydub import AudioSegment as RealAudioSegment  # noqa: E402

# The app and the tts module as the speech engine tests load them; that
# module also puts the real models in place before they are imported here.
from backend.tests.test_speech_engine_switch import app, tts  # noqa: E402,F401
from backend.extensions import db as _db  # noqa: E402
from backend.models import ExternalItem, User  # noqa: E402


@pytest.fixture
def speech(tts, monkeypatch):  # noqa: F811
    """The provider's client class and the speech call, both mocked. The
    call writes half a second of silence, as an answer would."""
    client_cls = MagicMock(name="OpenAI")
    calls = []

    def synthesize(client, text, path, section_end=False, mark=None):
        calls.append((client, text))
        segment = RealAudioSegment.silent(duration=500, frame_rate=24000)
        segment.export(str(path), format="mp3")
        return segment

    monkeypatch.setattr(tts, "OpenAI", client_cls)
    monkeypatch.setattr(tts, "synthesize_to_file", synthesize)
    return client_cls, calls


def _reference(account_ai_usage):
    user = User(username=f"u-{account_ai_usage}", approved=True,
                plan="alpha", default_ai_usage=account_ai_usage)
    _db.session.add(user)
    _db.session.commit()
    item = ExternalItem(user_id=user.id, source="web_clip",
                        external_id="clip-" + account_ai_usage,
                        title="A page", url="https://example.org/page")
    item.set_content("A saved page to read aloud.")
    _db.session.add(item)
    _db.session.commit()
    return user, item


def test_an_account_set_to_none_gets_no_speech_and_no_client(
        app, tts, speech):  # noqa: F811
    client_cls, calls = speech
    user, item = _reference("none")
    result = tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root),
        requesting_user_id=user.id)
    assert result == {"item_id": item.id, "status": "refused"}
    client_cls.assert_not_called()
    assert calls == []
    _db.session.refresh(item)
    assert item.tts_task_status == "failed"
    assert item.audio_tts_url is None


@pytest.mark.skipif(shutil.which("ffmpeg") is None,
                    reason="parts are real MP3s")
@pytest.mark.parametrize("account", ["chat", "train"])
def test_an_account_that_allows_ai_gets_speech(
        app, tts, speech, monkeypatch, account):  # noqa: F811
    client_cls, calls = speech
    monkeypatch.setattr(tts, "decrypt_file", lambda p: Path(p).read_bytes())
    user, item = _reference(account)
    result = tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root),
        requesting_user_id=user.id)
    assert result["status"] == "completed"
    client_cls.assert_called_once()
    assert calls and all(c is client_cls.return_value for c, _ in calls)
    assert "A saved page to read aloud." in calls[0][1]
    _db.session.refresh(item)
    assert item.audio_tts_url


def test_the_job_reads_the_setting_when_it_runs(app, tts, speech):  # noqa: F811
    """Queued while the account allowed AI, switched to None before the
    job ran: nothing is spoken."""
    client_cls, calls = speech
    user, item = _reference("chat")
    user.default_ai_usage = "none"
    _db.session.commit()
    result = tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root),
        requesting_user_id=user.id)
    assert result["status"] == "refused"
    client_cls.assert_not_called()
    assert calls == []


def test_speech_already_made_is_returned_for_an_account_set_to_none(
        app, tts, speech):  # noqa: F811
    client_cls, calls = speech
    user, item = _reference("none")
    item.audio_tts_url = "/media/i/tts.mp3"
    _db.session.commit()
    result = tts.generate_tts_audio_for_item(
        MagicMock(), item.id, str(app.audio_root),
        requesting_user_id=user.id)
    assert result["tts_url"] == "/media/i/tts.mp3"
    client_cls.assert_not_called()
    assert calls == []
