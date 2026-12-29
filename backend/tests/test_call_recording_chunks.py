"""The chunks of a recording that runs along with a live conversation
(utils/call_recording): one that arrives after it was let go of holds
nothing any more, and the many short ones do not end a long conversation."""
import io
from datetime import datetime, timedelta

import pytest

from backend.tests.test_recording_limits import (  # noqa: F401 (fixtures)
    FIXTURES, FRAGMENT, _chunk, _session, alice, app, client, tasks,
)
from backend.extensions import db as _db
from backend.models import Draft, NodeTranscriptChunk
from backend.utils import call_recording, recording_limits, recording_pieces

SESSION = "sess-1"


def _rows():
    _db.session.expire_all()
    return [(r.chunk_index, r.status, r.error) for r in
            NodeTranscriptChunk.query.order_by("chunk_index")]


def _files(folder):
    return sorted(f.name for f in folder.iterdir())


@pytest.fixture
def running(app, alice, monkeypatch):  # noqa: F811
    from backend.utils import audio_storage
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", app.media_root)
    draft, folder = _session(app, alice)
    return draft, folder


def test_a_chunk_that_arrives_late_holds_nothing(client, running):  # noqa
    draft, folder = running
    assert _chunk(client, SESSION, 1, FRAGMENT * 9).status_code == 202
    call_recording.let_go(draft, 3)
    answered = "answered_live"
    assert _rows() == [(0, "completed", answered), (1, "completed", answered),
                       (2, "completed", answered)]
    late = _chunk(client, SESSION, 2, FRAGMENT * 9)
    assert late.status_code == 200
    assert _rows()[2] == (2, "completed", answered)
    assert _files(folder) == [] and not call_recording.holds_sound(draft)
    # And what comes after is there.
    assert _chunk(client, SESSION, 3, FRAGMENT * 9).status_code == 202
    assert _rows()[3] == (3, "stored", None)
    assert _files(folder) == ["chunk_0003.webm"]


def test_the_stream_header_of_a_late_first_chunk_stays(  # noqa: F811
        client, running):
    """What comes after it could not be read without."""
    draft, folder = running
    draft.streaming_mime_type = "audio/mp4"
    _db.session.commit()
    call_recording.let_go(draft, 1)
    first = sorted(FIXTURES.glob("*.mp4"))[0].read_bytes()
    response = client.post(
        f"/api/drafts/streaming/{SESSION}/audio-chunk",
        data={"chunk": (io.BytesIO(first), "chunk_0.mp4"),
              "chunk_index": "0", "mime_type": "audio/mp4"},
        content_type="multipart/form-data")
    assert response.status_code == 200, response.get_json()
    assert _files(folder) == ["init.mp4"]


def test_the_status_says_nothing_failed(client, running):  # noqa: F811
    draft, _ = running
    call_recording.let_go(draft, 2)
    _chunk(client, SESSION, 2, FRAGMENT * 9)
    status = client.get(f"/api/drafts/streaming/{SESSION}/status").get_json()
    assert status["failed_chunks"] == 0 and status["completed_chunks"] == 2
    assert {c["error"] for c in status["chunks"]} == {None}


def test_answered_sound_does_not_count_toward_its_length(  # noqa: F811
        client, running, monkeypatch):
    """The longest recording is of sound that is still there: each answer
    begins it anew."""
    draft, _ = running
    monkeypatch.setattr(recording_limits, "MAX_RECORDED_SECONDS", 60)
    for index in range(1, 5):
        assert _chunk(client, SESSION, index, FRAGMENT * 9).status_code == 202
    draft.created_at = datetime.utcnow() - timedelta(minutes=2)
    _db.session.commit()
    refused = _chunk(client, SESSION, 5, FRAGMENT * 9)
    assert refused.get_json()["code"] == "chunk_index_out_of_range"
    call_recording.let_go(draft, 5)
    assert _chunk(client, SESSION, 5, FRAGMENT * 9).status_code == 202


def test_the_place_after_a_cut(client, running):  # noqa: F811
    """What can be let go of up to: a number of a stretch the recording has
    (recording_pieces)."""
    draft, _ = running
    most = recording_limits.MOST_STREAMING_CHUNKS
    assert call_recording.is_place(draft, 0)
    assert call_recording.is_place(draft, most)
    assert not call_recording.is_place(draft, most + 1)
    assert not call_recording.is_place(draft, -1)
    assert not call_recording.is_place(draft, recording_pieces.STRETCH_STEP)


@pytest.mark.parametrize("digest", [True, False])
def test_a_chunk_after_the_answered_stop_is_no_recording(  # noqa: F811
        client, running, digest):
    """Stop's answer has the words of it. The page sends what is still on
    its way, and is told that it is there: no recording is left to offer,
    neither while the entry waits for its sound nor after."""
    draft, folder = running
    assert _chunk(client, SESSION, 1, FRAGMENT * 9).status_code == 202
    call_recording.close(draft, reply_id=None, warning="No reply was made.")
    _db.session.commit()

    def late(index):
        data = {"chunk": (io.BytesIO(FRAGMENT * 9), f"chunk_{index}.webm"),
                "chunk_index": str(index), "mime_type": "audio/webm"}
        if digest:
            data["sha256"] = recording_pieces.digest_of(
                io.BytesIO(FRAGMENT * 9))
        return client.post(
            f"/api/drafts/streaming/{SESSION}/audio-chunk", data=data,
            content_type="multipart/form-data")

    def is_silent(response):
        """It did not end in another tab or on another device."""
        assert response.status_code == 200
        assert response.get_json()["recording"] == "ended"
        assert "message" not in response.get_json()
    is_silent(late(2))
    assert _rows() == [(1, "completed", None)]
    call_recording.drop(Draft.query.one())
    is_silent(late(3))
    assert Draft.query.count() == 0 and _rows() == []
    assert not folder.exists()
