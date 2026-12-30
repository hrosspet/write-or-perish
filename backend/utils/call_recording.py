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
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from backend.extensions import db
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.utils import audio_storage, recording_pieces
from backend.utils.audio_storage import is_storage_id, storage_path
from backend.utils.recording_files import piece_name, remove_folder
from backend.utils.recording_limits import MOST_STREAMING_CHUNKS
from backend.utils.recording_pieces import STRETCH_STEP, stretch_of

logger = logging.getLogger(__name__)

# NodeTranscriptChunk.error of a chunk that was let go of. Its status is
# "completed", so that a finalize does not wait for it, also when it has not
# arrived yet: what it holds was answered all the same (routes/drafts keeps
# only its stream's header).
LET_GO = recording_pieces.ANSWERED

# Draft.streaming_warning of a recording whose Stop brought the closing turn
# (utils/live_call_closing), when that is left out or had nothing to say. No
# client gets it: they are told ``closing`` (stop_fields).
CLOSED_QUIETLY = "closed_quietly"

# INTRODUCED HEURISTIC: how long after the reply to Stop the page has to
# send the entry's own recording, before the running one is taken.
KEEP_AFTER_SECONDS = 5 * 60
# INTRODUCED HEURISTIC: how long a chunk of a page that is closed may still
# arrive.
FORGET_AFTER = timedelta(minutes=10)


def is_place(draft, number):
    """Whether *number* can be a chunk's in the recording *draft*: every
    pause cuts one, so there are more and shorter ones than in a plain
    recording (recording_limits.MOST_STREAMING_CHUNKS)."""
    memory = recording_pieces.ensure_memory(draft)
    return (0 <= number and stretch_of(number) < memory.stretches
            and number % STRETCH_STEP <= MOST_STREAMING_CHUNKS)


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


def forget_if_old(draft):
    """An interrupted recording that holds no sound, because all of it was
    answered or is in the thread: its row goes. Not at once, a last chunk
    may be on its way."""
    if datetime.utcnow() - draft.updated_at > FORGET_AFTER:
        # Not "answered": what a phone still sends may be said since.
        drop(draft, recording_pieces.EMPTY)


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
    # The numbers of the stretch the page records in (recording_pieces).
    begin = stretch_of(before) * STRETCH_STEP
    for index in set(range(begin, before)) - {c.chunk_index for c in known}:
        db.session.add(NodeTranscriptChunk(
            session_id=draft.session_id, chunk_index=index,
            status="completed", error=LET_GO))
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
    names = [piece_name(c.chunk_index, ext) + enc for c in chunks
             for ext in (".webm", ".mp4") for enc in ("", ".enc")]
    db.session.commit()
    audio_storage.delete_files([folder / name for name in names])


def close(draft, reply_id=None, warning=None, entry_id=None):
    """Stop was answered in the thread (*reply_id*), or refused there
    (*warning*): the recording is over and no page offers to go on with
    it, nor is a chunk that still comes kept as a recording of its own
    (recording_pieces.answered_live). The caller commits."""
    NodeTranscriptChunk.query.filter_by(
        session_id=draft.session_id, status="stored").update(
        {"status": "completed"}, synchronize_session=False)
    draft.streaming_status = "completed"
    draft.llm_node_id = reply_id
    draft.streaming_warning = warning
    recording_pieces.close(draft)
    recording_pieces.say_how_it_ended(draft, recording_pieces.ANSWERED)
    if entry_id is not None:
        recording_pieces.became_entry(draft, entry_id)


def end(draft, entry_id, answer, seconds=KEEP_AFTER_SECONDS):
    """``close`` for the *answer* a turn was given (``reply_id``, or the
    text of the refusal). In *seconds* the recording's sound becomes that
    of the entry (*entry_id*, or the one the recording belongs to), unless
    the page has sent the entry's own until then. Commits."""
    from backend.utils.live_call import linked_entry
    session_id, reply_id = draft.session_id, answer.get("reply_id")
    linked = linked_entry(session_id, draft.user_id)
    entry_id = entry_id or (linked[1] if linked else None)
    close(draft, reply_id, None if reply_id
          else CLOSED_QUIETLY if answer.get("closing") else str(
              answer.get("message") or answer.get("error")
              or "No reply was made."), entry_id)
    db.session.commit()
    _keep_later(session_id, entry_id, seconds)


def _keep_later(session_id, entry_id, seconds=0):
    """Never in the way: the words are saved, and the daily clean-up looks
    for what was left (``left_behind``)."""
    try:
        from backend.tasks.call_recording import keep_call_recording
        keep_call_recording.apply_async(
            args=(session_id, entry_id), countdown=seconds)
    except Exception as e:  # noqa: BLE001 - see above
        logger.warning("A live recording is not looked after (%s)",
                       type(e).__name__)


def end_with_stop(draft):
    """The recording is finalized though the page's own Stop was answered:
    the page did not hear of it. Nothing is written down a second time, and
    there is no second reply: that answer is the recording's. Whether it
    was so."""
    from backend.utils.live_call import linked_entry, stop_answer
    linked = linked_entry(draft.session_id, draft.user_id)
    answer = stop_answer(linked[0]) if linked else None
    if answer is None:
        return False
    end(draft, answer.get("entry_id"), answer)
    return True


def entry_has_sound(call, entry_id):
    """The entry has its own recording now: the running one, if it is over,
    was kept only for that."""
    from backend.utils.live_call import CallState, linked_entry
    session_id = CallState(call).get("session")
    linked = linked_entry(session_id, call.user_id) if session_id else None
    if linked is None or linked[1] != entry_id:
        return
    draft = Draft.query.filter_by(
        session_id=session_id, user_id=call.user_id,
        streaming_status="completed").first()
    if draft is not None and waits_for_sound(draft):
        drop(draft)


# INTRODUCED HEURISTIC: when the task after Stop never came (a worker that
# was stopped, a lost queue), the daily clean-up does its work: so long
# after it was due, and for at most so many a day.
LEFT_BEHIND_AFTER = timedelta(hours=1)
LEFT_BEHIND_PER_RUN = 200


def look_after_left_behind():
    """Queue the task after Stop again for the recordings it never came to;
    how many."""
    from backend.utils.live_call import linked_entry
    drafts = Draft.query.filter(
        Draft.streaming_status == "completed",
        db.or_(Draft.llm_node_id.isnot(None),
               Draft.streaming_warning.isnot(None)),
        Draft.updated_at < datetime.utcnow() - LEFT_BEHIND_AFTER,
        db.session.query(NodeTranscriptChunk.id).filter(
            NodeTranscriptChunk.session_id == Draft.session_id,
            NodeTranscriptChunk.node_id.is_(None)).exists()).order_by(
        Draft.updated_at).limit(LEFT_BEHIND_PER_RUN).all()
    found = 0
    for draft in drafts:
        linked = linked_entry(draft.session_id, draft.user_id)
        if linked is not None:
            _keep_later(draft.session_id, linked[1])
            found += 1
    return found


def drop(draft, how=recording_pieces.ANSWERED):
    """The recording goes, with its sound. Commits. *how*: what is
    remembered of it (recording_pieces.say_how_it_ended)."""
    folder = session_folder(draft)
    recording_pieces.say_how_it_ended(draft, how)
    NodeTranscriptChunk.query.filter_by(session_id=draft.session_id).delete(
        synchronize_session=False)
    db.session.delete(draft)
    db.session.commit()
    remove_folder(folder, logger)


def waits_for_sound(draft):
    """Whether the recording was over with Stop's answer in the thread
    (``close``): its row and its sound stay until the entry has its own
    recording (tasks/call_recording). One that was finalized has given its
    sound to the entry, and its chunks name it."""
    from backend.utils.live_call import linked_entry
    return linked_entry(draft.session_id, draft.user_id) is not None \
        and NodeTranscriptChunk.query.filter(
            NodeTranscriptChunk.session_id == draft.session_id,
            NodeTranscriptChunk.node_id.isnot(None)).first() is None


def refused_entry(draft):
    """The entry that Stop has saved without a reply (``close`` with a
    warning), for the page that did not hear of it; or None."""
    from backend.utils.live_call import linked_entry
    if draft.llm_node_id or not draft.streaming_warning \
            or not waits_for_sound(draft):
        return None
    linked = linked_entry(draft.session_id, draft.user_id)
    return linked[1] if linked is not None else None


def stop_fields(draft):
    """What the page of the finished recording *draft* is told of the reply
    to its Stop: ``llm_node_id``, ``user_node_id``, and ``closing`` and
    ``aloud`` when it is the closing turn (utils/live_call_closing); then
    there may be no ``llm_node_id``, when that was left out or had nothing to
    say."""
    from backend.utils.live_call_closing import closing_fields
    from backend.utils.streaming_session import draft_user_node_id
    if draft.streaming_warning == CLOSED_QUIETLY:
        return {"closing": True, **_closed_under(
            draft.session_id, draft.user_id,
            refused_entry(draft) or _entry_of_chunks(draft))}
    if not draft.llm_node_id:
        return {}
    said = closing_fields(db.session.get(Node, draft.llm_node_id))
    entry_id = draft_user_node_id(draft)
    return {"llm_node_id": draft.llm_node_id,
            **({"user_node_id": entry_id} if entry_id else {}),
            **(said if said["closing"] else {})}


def _closed_under(session_id, user_id, entry_id=None):
    """{"user_node_id"}: what the closing turn stands under, or would: the
    entry with the last words, or Loore's answer when nothing new was said
    after it. *entry_id*: the entry of the recording, where that is not
    known any more."""
    from backend.utils.live_call import CallState, linked_entry
    from backend.utils.live_call_closing import remembered_closing
    linked = linked_entry(session_id, user_id)
    closed = remembered_closing(CallState(linked[0])) if linked else None
    place_id = closed[1] if closed and closed[1] else entry_id
    place = db.session.get(Node, place_id) if place_id else None
    return ({"user_node_id": place.id}
            if place is not None and place.human_owner_id == user_id
            and place.deleted_at is None else {})


def _entry_of_chunks(draft):
    chunk = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == draft.session_id,
        NodeTranscriptChunk.node_id.isnot(None)).first()
    return chunk.node_id if chunk is not None else None


def saved_as(session_id, user_id):
    """Where a recording is that is over and has no row any more: the ids
    of its entry and of Loore's answer to it, as far as there are any. A
    page that was offline when they were made asks for them. ``closing``:
    Stop brought the closing turn, and there may be none left."""
    from backend.utils.live_call import CallState, linked_entry, stop_answer
    from backend.utils.live_call_closing import (
        closing_fields, remembered_closing)
    chunk = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == session_id,
        NodeTranscriptChunk.node_id.isnot(None)).first()
    linked = linked_entry(session_id, user_id)
    closed = remembered_closing(CallState(linked[0])) if linked else None
    entry_id = chunk.node_id if chunk else linked[1] if linked else None
    if closed is not None:
        reply = db.session.get(Node, closed[0])
        return {
            "closing": True, **_closed_under(session_id, user_id, entry_id),
            **({"llm_node_id": reply.id, **closing_fields(reply)}
               if reply is not None and reply.deleted_at is None else {})}
    if linked is not None and entry_id is None:
        # A promised change, with nothing new said: its answer stands alone.
        reply_id = (stop_answer(linked[0]) or {}).get("reply_id")
        reply = db.session.get(Node, reply_id) if reply_id else None
        return ({"llm_node_id": reply.id}
                if reply is not None and reply.deleted_at is None else {})
    entry = db.session.get(Node, entry_id) if entry_id else None
    if entry is None or entry.user_id != user_id \
            or entry.deleted_at is not None:
        return {}
    reply = Node.query.filter_by(
        parent_id=entry.id, node_type="llm", human_owner_id=user_id,
        deleted_at=None).order_by(Node.id.desc()).first()
    return {"user_node_id": entry.id,
            **({"llm_node_id": reply.id} if reply else {})}


def merged_sound(draft):
    """The sound the recording still holds as one file, or None:
    (path of a temporary file, its extension). The caller deletes it."""
    from backend.utils.encryption import decrypt_file_to_temp
    from backend.utils.webm_utils import (
        concat_audio_files, concat_fragmented_media)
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
        # A recorder that was started again brings its own stream header
        # (#124), and every cut starts it again: a stream each.
        streams = []
        for i in indexes:
            path = readable(piece_name(i, ext))
            if path is None:
                continue
            own = readable(f"init.{i}{ext}") if i > 0 else None
            if own or not streams:
                streams.append(
                    (own or (readable(f"init{ext}") if i > 0 else None), []))
            streams[-1][1].append(path)
        if not streams:
            return None
        parts = []
        for init, paths in streams:
            parts.append(concat_fragmented_media(
                paths, init_segment_path=init, output_suffix=ext))
            temporary.append(parts[-1])
        if len(parts) == 1:
            temporary.remove(parts[0])
            return parts[0], ext
        return concat_audio_files(
            parts, output_suffix=ext,
            reencode_codec="aac" if ext == ".mp4" else None), ext
    finally:
        for path in temporary:
            try:
                os.unlink(path)
            except OSError:
                pass
