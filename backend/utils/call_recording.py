"""The recording that runs along with a live conversation
(docs/LIVE-CALL.md, "The recording that runs along").

Every press on Record starts the usual recording (routes/drafts,
streaming), and live is what it adds. While live goes on, that recording
only stores its sound, a chunk every 15 seconds (the chunk's
``store_only``): nothing of it is transcribed a second time. It is what is
left when live is not: the page was closed or crashed, live stopped
working, or the person asked Loore to only listen. Then it goes on as any
recording does, with the entry it belongs to (live_call.link_recording).

- An entry that Loore has answered has its own recording. What the running
  recording holds of it is let go of (``let_go``): its chunk rows stay, so
  that the chunks after it keep their numbers, without sound and without
  words.
- After the answer to Stop nothing of it is needed (``close``): the page
  sends the entry's own recording. If the page is gone before that, the
  running one becomes the entry's (tasks/call_recording).
"""
import logging
import os
import pathlib
import shutil
from datetime import datetime

from sqlalchemy.exc import IntegrityError

from backend.extensions import db
from backend.models import Draft, NodeTranscriptChunk
from backend.utils import audio_storage, recording_limits
from backend.utils.audio_storage import is_storage_id, storage_path

logger = logging.getLogger(__name__)

# NodeTranscriptChunk.error of a chunk that was let go of. Its status is
# "completed", so that a finalize does not wait for it; "failed" while it
# has not arrived yet (its upload is tried again): what it holds was
# answered all the same (routes/drafts keeps only its stream header).
LET_GO = "answered_live"

# INTRODUCED HEURISTIC: how long after the reply to Stop the page has to
# send the entry's own recording, before the running one is taken.
KEEP_AFTER_SECONDS = 5 * 60


# INTRODUCED HEURISTIC: the chunks one recording may have in all when a
# live conversation has let go of some: every pause cuts one, so there are
# more and shorter ones than in a plain recording. Those that hold sound
# are bounded as ever (recording_limits.MAX_STREAMING_CHUNKS).
MAX_CHUNKS = 4 * recording_limits.MAX_STREAMING_CHUNKS


def has_room(session_id, chunks):
    """Whether the recording may have *chunks* chunks in all, without
    those that were let go of."""
    most = recording_limits.MAX_STREAMING_CHUNKS
    if chunks <= most:
        return True
    if chunks > MAX_CHUNKS:
        return False
    gone = NodeTranscriptChunk.query.filter_by(
        session_id=session_id, error=LET_GO).count()
    return chunks - gone <= most


def not_let_go():
    """SQL: the chunks that still hold sound."""
    return db.or_(NodeTranscriptChunk.error.is_(None),
                  NodeTranscriptChunk.error != LET_GO)


def own_recording(session_id, user_id):
    """*user_id*'s running recording *session_id* (its Draft), or None."""
    if not isinstance(session_id, str) or not is_storage_id(session_id):
        return None
    return Draft.query.filter_by(
        session_id=session_id, user_id=user_id,
        streaming_status="recording").first()


def holds_sound(draft):
    return db.session.query(NodeTranscriptChunk.id).filter(
        NodeTranscriptChunk.session_id == draft.session_id,
        not_let_go()).first() is not None


def session_folder(draft):
    root = pathlib.Path(audio_storage.AUDIO_STORAGE_ROOT)
    return storage_path(root, "drafts", draft.user_id, draft.session_id)


def let_go(draft, before, parent_id=None):
    """The entries said before chunk *before* are answered and have their
    own recording: the running one keeps nothing of them, nor of a chunk
    that arrives late. What comes after belongs under *parent_id* (the
    answer), and began now: its entry is dated by it. Commits, then
    deletes the files."""
    for last in (False, True):
        try:
            return _let_go(draft, before, parent_id)
        except IntegrityError:
            # One of the missing chunks arrived at that moment.
            db.session.rollback()
            if last:
                raise


def _let_go(draft, before, parent_id):
    known = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == draft.session_id,
        NodeTranscriptChunk.chunk_index < before).all()
    for index in set(range(before)) - {c.chunk_index for c in known}:
        db.session.add(NodeTranscriptChunk(
            session_id=draft.session_id, chunk_index=index,
            status="failed", error=LET_GO))
    chunks = [c for c in known if c.status in ("stored", "failed")
              and c.error != LET_GO]
    for chunk in chunks:
        chunk.status = "completed"
        chunk.error = LET_GO
        chunk.completed_at = datetime.utcnow()
    if parent_id is not None:
        draft.parent_id = parent_id
    draft.created_at = datetime.utcnow()
    folder = session_folder(draft)
    names = [f"chunk_{c.chunk_index:04d}{ext}{enc}" for c in chunks
             for ext in (".webm", ".mp4") for enc in ("", ".enc")]
    db.session.commit()
    audio_storage.delete_files([folder / name for name in names])


def close(draft, reply_id=None, warning=None):
    """Stop was answered in the thread (*reply_id*), or refused there
    (*warning*): the recording is over and no page offers to go on with
    it. The caller commits."""
    NodeTranscriptChunk.query.filter_by(
        session_id=draft.session_id, status="stored").update(
        {"status": "completed"}, synchronize_session=False)
    draft.streaming_status = "completed"
    draft.llm_node_id = reply_id
    draft.streaming_warning = warning


def drop(draft):
    """The recording goes, with its sound. Commits."""
    folder = session_folder(draft)
    NodeTranscriptChunk.query.filter_by(session_id=draft.session_id).delete(
        synchronize_session=False)
    db.session.delete(draft)
    db.session.commit()
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def merged_sound(draft):
    """The sound the recording still holds as one file, or None:
    (path of a temporary file, its extension). The caller deletes it."""
    from backend.utils.encryption import decrypt_file_to_temp
    from backend.utils.webm_utils import concat_fragmented_media
    ext = (".mp4" if (draft.streaming_mime_type or "").startswith("audio/mp4")
           else ".webm")
    folder, temporary = session_folder(draft), []

    def readable(name):
        if (folder / f"{name}.enc").exists():
            temporary.append(decrypt_file_to_temp(str(folder / f"{name}.enc")))
            return temporary[-1]
        return str(folder / name) if (folder / name).exists() else None
    try:
        indexes = [i for (i,) in db.session.query(
            NodeTranscriptChunk.chunk_index).filter(
            NodeTranscriptChunk.session_id == draft.session_id, not_let_go())
            .order_by(NodeTranscriptChunk.chunk_index)]
        paths = [p for p in (readable(f"chunk_{i:04d}{ext}")
                             for i in indexes) if p]
        if not paths:
            return None
        # A recorder that was started again brings its own stream header
        # (#124); one conversation has one recorder, so one is enough.
        init = readable(f"init{ext}") if indexes[0] > 0 else None
        return concat_fragmented_media(
            paths, init_segment_path=init, output_suffix=ext), ext
    finally:
        for path in temporary:
            try:
                os.unlink(path)
            except OSError:
                pass
