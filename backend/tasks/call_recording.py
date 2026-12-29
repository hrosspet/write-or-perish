"""The recording that ran along with a live conversation, after the answer
to Stop (utils/call_recording)."""
import os

from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import Draft, Node

logger = get_task_logger(__name__)


@celery.task(name="backend.tasks.call_recording.keep_call_recording")
def keep_call_recording(session_id, entry_id):
    """Queued with the answer to Stop, KEEP_AFTER_SECONDS later. The page
    has sent the entry's own recording by then, and with it the running one
    is gone; when the page was closed before that, the running one becomes
    the entry's sound. Nothing is transcribed: the entry has its words."""
    from backend.utils.call_recording import drop, merged_sound
    with flask_app.app_context():
        draft = Draft.query.filter_by(
            session_id=session_id, streaming_status="completed").first()
        if draft is None:
            return {"status": "gone"}
        entry = db.session.get(Node, entry_id) if entry_id else None
        kept = False
        if (entry is not None and entry.deleted_at is None
                and entry.user_id == draft.user_id
                and not entry.audio_original_url
                and not entry.streaming_transcription):
            try:
                kept = _keep(merged_sound(draft), entry)
            except Exception:  # noqa: BLE001 - the words are saved
                db.session.rollback()
                logger.exception("The recording of entry %s was not kept",
                                 entry_id)
                # Its files stay for whoever looks for them.
                return {"status": "failed"}
        drop(draft)
        return {"status": "kept" if kept else "dropped"}


def _keep(sound, entry):
    if sound is None:
        return False
    from werkzeug.datastructures import FileStorage
    from backend.routes.nodes import _save_audio_file
    from backend.utils.live_call import quiet_update
    path, ext = sound
    try:
        with open(path, "rb") as stream:
            url = _save_audio_file(
                FileStorage(stream=stream, filename=f"entry{ext}"),
                entry.user_id, entry.id, "original")
    finally:
        os.unlink(path)
    quiet_update(entry.id, audio_original_url=url,
                 audio_mime_type="audio/mp4" if ext == ".mp4"
                 else "audio/webm")
    db.session.commit()
    return True
