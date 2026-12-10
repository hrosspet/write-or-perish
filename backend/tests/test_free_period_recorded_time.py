"""The free period that starts per person (#849): the first reflection's
recorded time before the start is measured from the recording sessions,
through the real Voice finalize (tasks/streaming_transcription), and a
turn's reply before the start runs on the thread's own model."""
from datetime import datetime
from unittest.mock import MagicMock

import pytest

from backend.tests.test_no_replies_for_none import (  # noqa: F401 (fixture)
    st, _reply,
)
from backend.extensions import db as _db
from backend.models import (
    Cohort, CohortInvitation, Draft, Node, NodeTranscriptChunk, User,
)


def _reflection(st):  # noqa: F811
    """mara, held before her start: a live invitation she accepted, its
    first reflection (the prompt node and Loore's first message)."""
    st.flask_app.config.update(PAYMENTS_ENABLED=True, COHORT_V1=True,
                               FIRST_REFLECTION_AUDIO_MINUTES=1)
    founder = User(username="founder", approved=True, is_admin=True)
    mara = User(username="mara", twitter_id="mara-tw", approved=True,
                plan="free", default_ai_usage="chat",
                free_period_source="cohort", free_period_days=14)
    _db.session.add_all([founder, mara])
    _db.session.flush()
    root = Node(user_id=mara.id, human_owner_id=mara.id, node_type="user",
                privacy_level="private", ai_usage="chat",
                prompt_key="cohort_first_reflection")
    root.set_content("the reflection's prompt")
    _db.session.add(root)
    _db.session.flush()
    opening = _reply(root, mara, content="Are you ready for the question?")
    cohort = Cohort(name="December", owner_user_id=founder.id, free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="c" * 32, x_handle="mara", user_id=mara.id,
        claimed_at=datetime.utcnow(), reflection_node_id=root.id,
        reflection_reply_node_id=opening.id,
        reflection_started_at=datetime.utcnow()))
    _db.session.commit()
    return mara, root, opening


def _recording(user, sid, parent, chunks, seconds, status="completed"):
    draft = Draft(user_id=user.id, session_id=sid, parent_id=parent.id,
                  label="Voice", streaming_status="finalizing",
                  ai_usage="chat", streaming_mime_type="audio/webm")
    draft.set_content("")
    _db.session.add(draft)
    for i in range(chunks):
        chunk = NodeTranscriptChunk(session_id=sid, chunk_index=i,
                                    status=status, audio_seconds=seconds,
                                    completed_at=datetime.utcnow())
        chunk.set_text(f"part {i}")
        _db.session.add(chunk)
    _db.session.commit()
    return draft


def test_recorded_time_is_measured_from_records_that_stay(st):  # noqa: F811
    """The transcription's cost rows (written as each part is sent) and
    the audio still waiting for its transcript: a real Voice finalize
    changes neither, and nothing the person can remove (the draft, the
    chunk rows) lowers it."""
    from backend.models import APICostLog
    from backend.utils import free_period
    mara, root, opening = _reflection(st)
    _recording(mara, "sess-one", opening, chunks=3, seconds=14.0)
    # The batch task's cost row for the three chunks (measured 42 s).
    _db.session.add(APICostLog(
        user_id=mara.id, model_id="gpt-4o-transcribe",
        request_type="transcription", audio_duration_seconds=42.0,
        cost_microdollars=1))
    _db.session.commit()
    assert free_period.reflection_usage(mara).audio_seconds == 42.0
    result = st.finalize_draft_streaming(
        MagicMock(), "sess-one", 3, label="Voice", user_id=mara.id,
        parent_id=opening.id, model="gpt-5")
    assert result["status"] == "completed", result
    turn = Node.query.filter_by(parent_id=opening.id,
                                node_type="user").one()
    # The turn carries no length of its own.
    assert turn.audio_duration_sec is None
    usage = free_period.reflection_usage(_db.session.get(User, mara.id))
    assert usage.audio_seconds == 42.0 and not usage.reached
    # Its reply was asked for (the turn is within the limit).
    st._fake_llm.generate_llm_response.si.assert_called()
    # The lingering draft and the chunk rows going changes nothing.
    Draft.query.filter_by(session_id="sess-one").delete()
    NodeTranscriptChunk.query.filter_by(node_id=turn.id).delete()
    _db.session.commit()
    usage = free_period.reflection_usage(_db.session.get(User, mara.id))
    assert usage.audio_seconds == 42.0
    # A second recording, still waiting for its transcript (15 s a
    # chunk), takes the reflection past its minute.
    _recording(mara, "sess-two", opening, chunks=2, seconds=None,
               status="stored")
    usage = free_period.reflection_usage(_db.session.get(User, mara.id))
    assert usage.audio_seconds == 72.0 and usage.reached


def test_a_reply_before_the_start_runs_on_the_threads_model(st):  # noqa: F811
    from backend.utils.llm_nodes import create_llm_placeholder
    from backend.utils.subscriptions import SubscriptionRequired
    st.flask_app.config["SUPPORTED_MODELS"]["claude-test"] = {
        "provider": "anthropic", "api_model": "c"}
    mara, root, opening = _reflection(st)
    turn = Node(user_id=mara.id, human_owner_id=mara.id,
                parent_id=opening.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    turn.set_content("ready")
    _db.session.add(turn)
    _db.session.commit()
    with pytest.raises(SubscriptionRequired) as refused:
        create_llm_placeholder(turn.id, "claude-test", mara.id,
                               enqueue=False)
    assert refused.value.code == "free_period_not_started"
    node, _task = create_llm_placeholder(turn.id, "gpt-5", mara.id,
                                         enqueue=False)
    assert node.llm_model == "gpt-5"
