"""The chunks of a recording that runs along with a live conversation
(utils/call_recording): one that arrives after it was let go of holds
nothing any more, and the many short ones do not end a long conversation."""
import io

import pytest

from backend.tests.test_recording_limits import (  # noqa: F401 (fixtures)
    FIXTURES, FRAGMENT, _chunk, _session, alice, app, client, tasks,
)
from backend.extensions import db as _db
from backend.models import NodeTranscriptChunk
from backend.utils import call_recording
from backend.utils.recording_limits import MAX_STREAMING_CHUNKS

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
    assert _rows() == [(0, "failed", answered), (1, "completed", answered),
                       (2, "failed", answered)]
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


def test_answered_chunks_do_not_count_toward_its_length(  # noqa: F811
        client, running):
    draft, _ = running
    most = MAX_STREAMING_CHUNKS
    assert not call_recording.has_room(SESSION, most + 1)
    refused = _chunk(client, SESSION, most, FRAGMENT * 9)
    assert refused.get_json()["code"] == "chunk_index_out_of_range"
    call_recording.let_go(draft, 50)
    assert _chunk(client, SESSION, most, FRAGMENT * 9).status_code == 202
    assert call_recording.has_room(SESSION, most + 50)
    assert not call_recording.has_room(SESSION, most + 51)
    # However many: four times the chunks of the longest recording.
    call_recording.let_go(draft, call_recording.MAX_CHUNKS)
    assert not call_recording.has_room(SESSION, call_recording.MAX_CHUNKS + 1)
    assert client.post(f"/api/drafts/streaming/{SESSION}/finalize", json={
        "total_chunks": most + 50}).status_code == 202
