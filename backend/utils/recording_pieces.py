"""Where each piece of a recording goes, so that none is lost (A.247).

A recording arrives in pieces (chunks) while it is recorded. Three ways
of losing one had the same cause: a piece that no longer had a place at
the server was refused, and the phone then deleted it.

- #769: two devices recorded into one recording under the same numbers;
  the second piece with a number was answered "already uploaded".
- #752: a recording that was only paused was taken by a form on another
  device and ended there; what was said after the pause was refused.
- #987: the recording was gone (sent, discarded, cleaned up) when a phone
  that had been offline sent the rest of it.

What holds now, whatever the order of events:

**Every piece has a place.** Its number says where. A device counts from
the first number of its *stretch*: 0 at the start, the next multiple of
STRETCH_STEP at each "Continue recording" (a claim, begin_stretch). So two
devices never share a number, the order of the numbers is the order in
which the stretches were begun, and a late piece of an earlier stretch
goes where it belongs, also after another device went on.

**"Already there" is said only of the same audio.** Each accepted piece is
written down with a digest of its bytes (models.StreamingPiece), in the
same transaction as its row. The same digest again is answered with what
is there; another digest under the same number is another piece.

**A piece without a place gets a recording of its own** (own_recording):
when the recording was finished, sent, discarded or cleaned up, is full, or
the number holds other audio. It is an ordinary interrupted recording: it
belongs to the same place, keeps the label and the stricter of the two
settings, and is offered where interrupted recordings are. Later pieces of
the same recording join it while it is open. When the first recording was
discarded, or is not remembered any more, nothing of the new one goes to a
model before the person takes it up (StreamingRecording.held).

**What is remembered** of a recording that ended is a row with its label,
place and settings and its pieces' numbers, digests and stream headers, no
sound and no words (models.StreamingRecording), for MEMORY_KEPT_FOR. It is
written when the draft is deleted, whichever route does it (install), and
goes with the account and with an entry that is deleted for good.

The numbers are read in one order everywhere: the transcript, the list of
interrupted recordings, the finalize and playback sort by them.
"""
import hashlib
from datetime import datetime, timedelta

from sqlalchemy import event, inspect, select, update

from backend.extensions import db

# INTRODUCED HEURISTIC: the first numbers of two stretches of a recording
# are this far apart. More pieces than one recording may ever hold
# (recording_limits.MOST_STREAMING_CHUNKS), and round, so that a number can
# be read: 20003 is the fourth piece after the second "Continue".
STRETCH_STEP = 10_000
# A number no app hands out (100,000 times "Continue" in one recording): the
# request is broken. Keeps every number inside a database integer.
MAX_NUMBER = 100_000 * STRETCH_STEP

# INTRODUCED HEURISTIC: how long a recording that ended is remembered. The
# longest wait Loore itself causes is a month (the monthly usage limit);
# two more weeks for the phone to be opened again. After it a late piece
# still gets a recording of its own, only without the first one's label,
# place and settings.
MEMORY_KEPT_FOR = timedelta(days=45)
# Recordings forgotten in one run of the daily clean-up.
FORGOTTEN_PER_RUN = 1000

# How a recording ended (StreamingRecording.ended_how).
SAVED = "saved"            # its text became an entry, or waits as a draft
DISCARDED = "discarded"    # the person discarded it
DELETED = "deleted"        # its draft was deleted (sent as typed text, or
#                            discarded in the form: not told apart)
EMPTY = "empty"            # it never got audio and was cleaned up
FORGOTTEN = "forgotten"    # not remembered (any more)

# Why a piece has no place in the recording it was sent for
# (StreamingRecording.recovered_because).
ENDED = "ended"
FULL = "full"
TAKEN = "taken"            # its number holds other audio

# What the person is told where the piece was recorded, and (NOTES) beside
# the recording of its own in the lists.
MOVED_TEXTS = {
    ENDED: ("Part of this recording reached Loore after it had ended, so it "
            "is kept as a draft of its own: open Voice to continue or "
            "discard it."),
    DISCARDED: ("You discarded this recording elsewhere. This part hadn't "
                "reached Loore then, so it is kept as a draft: open Voice to "
                "continue or discard it."),
    FORGOTTEN: ("Part of an earlier recording has now reached Loore. It is "
                "kept as a draft of its own: open Voice to continue or "
                "discard it."),
    TAKEN: ("Part of this recording is kept as a draft of its own: open "
            "Voice to continue or discard it."),
    FULL: ("This recording has reached the longest Loore takes. What came "
           "after that is kept as a draft of its own: open Voice to continue "
           "or discard it."),
}
NOTES = {
    ENDED: "This part of a recording reached Loore after it had ended.",
    DISCARDED: ("You discarded this recording elsewhere. This part hadn't "
                "reached Loore then."),
    FORGOTTEN: "This part of an earlier recording reached Loore late.",
    FULL: ("This part came after a recording had reached the longest Loore "
           "takes."),
    TAKEN: "This is part of a recording that two devices made.",
}
CONTINUED_TEXT = (
    "This recording was continued in another tab or on another device, so "
    "recording stopped here. What you said here is part of it.")
ENDED_TEXT = (
    "This recording was ended in another tab or on another device, so "
    "recording stopped here.")

# What an answer calls the recording the app sends to (state_of); FULL and
# ENDED are the other two.
OPEN = "open"
CONTINUED = "continued_elsewhere"


def stretch_of(number):
    return number // STRETCH_STEP


def digest_of(stream):
    """The SHA-256 (hex) of an uploaded file, read in blocks; the stream is
    back at its start afterwards."""
    digest = hashlib.sha256()
    stream.seek(0)
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    stream.seek(0)
    return digest.hexdigest()


# ── What is remembered ──────────────────────────────────────────────────

def memory_of(user_id, session_id):
    """What is remembered of the account's recording, as it is now, or
    None."""
    from backend.models import StreamingRecording
    return StreamingRecording.query.populate_existing().filter_by(
        user_id=user_id, session_id=session_id).first()


def is_another_accounts(user_id, session_id):
    """Whether *session_id* is a recording of another account."""
    from backend.models import Draft, StreamingRecording
    return (db.session.query(StreamingRecording.id).filter(
                StreamingRecording.session_id == session_id,
                StreamingRecording.user_id != user_id).first() is not None
            or db.session.query(Draft.id).filter(
                Draft.session_id == session_id,
                Draft.user_id != user_id).first() is not None)


def new_memory(user_id, session_id, **fields):
    """The row a recording gets at its start. The caller commits."""
    from backend.models import StreamingRecording
    fields.setdefault("stretches", 1)
    fields.setdefault("own_from", 0)
    fields.setdefault("held", False)
    memory = StreamingRecording(user_id=user_id, session_id=session_id,
                                **fields)
    db.session.add(memory)
    return memory


def ensure_memory(draft):
    """The recording's row; made now for one that started before there were
    any. Its numbers so far count as one stretch (they were handed out one
    after another). The caller commits (IntegrityError: another request has
    just made it)."""
    memory = memory_of(draft.user_id, draft.session_id)
    if memory is None:
        highest = highest_number(draft.session_id)
        memory = new_memory(
            draft.user_id, draft.session_id,
            stretches=1 + (stretch_of(highest) if highest is not None else 0))
        db.session.flush()
    return memory


def forgotten_memory(user, session_id):
    """A recording the server knows nothing about (any more), whose app says
    this account recorded it: from here on treated as one that ended, private
    and with the account's own AI setting."""
    now = datetime.utcnow()
    return new_memory(
        user.id, session_id, ended_at=now, ended_how=FORGOTTEN,
        privacy_level="private",
        ai_usage=getattr(user, "default_ai_usage", None) or "none")


def highest_number(session_id):
    from backend.models import NodeTranscriptChunk
    return db.session.query(
        db.func.max(NodeTranscriptChunk.chunk_index)
    ).filter(NodeTranscriptChunk.session_id == session_id).scalar()


def begin_stretch(draft):
    """The first number of the stretch a claim begins. Asked with the draft
    row locked, so no two claims get the same one; the caller commits."""
    memory = ensure_memory(draft)
    first = memory.stretches * STRETCH_STEP
    memory.stretches += 1
    memory.text_asked_at = None
    return first


def known_piece(user_id, session_id, number, digest):
    """The very same audio, accepted before for this recording and number
    (StreamingPiece), whatever became of the recording since; or None."""
    from backend.models import StreamingPiece
    return StreamingPiece.query.filter_by(
        user_id=user_id, session_id=session_id, chunk_index=number,
        sha256=digest).first()


def remember_piece(user_id, session_id, number, digest, stored_in,
                   header=None, known=None):
    """Write down an accepted piece. *header*: (bytes, file ending) of the
    stream it opens. In the transaction that stores its row. *known*: its
    line, when it is taken once more (its text could not be made,
    why_no_place). Without it a line that another request has just written
    makes the commit fail (IntegrityError): then that one holds the piece."""
    from backend.models import StreamingPiece
    if known is not None:
        known.stored_in = stored_in
        return
    content, ext = header or (None, None)
    db.session.add(StreamingPiece(
        user_id=user_id, session_id=session_id, chunk_index=number,
        sha256=digest, stored_in=stored_in, header=content, header_ext=ext))


def digests_written_down(session_id, number):
    """The digests of the audio stored in *session_id* under *number*. None
    for a piece stored before digests were kept."""
    from backend.models import StreamingPiece
    return {digest for (digest,) in db.session.query(
        StreamingPiece.sha256).filter_by(
        stored_in=session_id, chunk_index=number)}


# INTRODUCED HEURISTIC: a stream header larger than this is not kept. The
# apps' are 150 bytes to 2 KB; encryption adds a few hundred.
MAX_HEADER_BYTES = 64 * 1024


def header_for(user_id, session_id, number):
    """The header of the stream that piece *number* of *session_id* belongs
    to, as (its first piece's number, bytes, file ending): the nearest one
    at or before it in its stretch. None when none is remembered."""
    from backend.models import StreamingPiece
    first = stretch_of(number) * STRETCH_STEP
    row = StreamingPiece.query.filter(
        StreamingPiece.user_id == user_id,
        StreamingPiece.session_id == session_id,
        StreamingPiece.chunk_index >= first,
        StreamingPiece.chunk_index <= number,
        StreamingPiece.header.isnot(None),
    ).order_by(StreamingPiece.chunk_index.desc()).first()
    if row is None:
        return None
    return row.chunk_index, row.header, row.header_ext


# ── The place of a piece ────────────────────────────────────────────────

def locked_draft(draft_id):
    """The draft as it is now, its row locked until the transaction ends
    (recording_device.lock_writer_key, which may raise SessionBusy); None
    when it is gone. Every step that takes a piece in, begins a stretch or
    ends the recording asks here first, so none of them acts on what
    another has just changed."""
    from backend.models import Draft
    from backend.utils.recording_device import lock_writer_key
    lock_writer_key(draft_id)
    return Draft.query.populate_existing().filter(
        Draft.id == draft_id).first()


def is_open(draft):
    """Whether the recording still takes pieces."""
    return (draft is not None
            and draft.streaming_closed_at is None
            and draft.streaming_status in ("recording", "finalizing"))


def close(draft, now=None):
    """From here on *draft* takes no more pieces. With its row locked; the
    caller commits."""
    if draft.streaming_closed_at is None:
        draft.streaming_closed_at = now or datetime.utcnow()


def announced_end(draft):
    """One past the last piece the writer's Stop announced, or None. A
    recording finalized before this was kept: its count, which was the
    same."""
    if draft.streaming_status != "finalizing":
        return None
    if draft.streaming_end_index is not None:
        return draft.streaming_end_index
    return draft.streaming_total_chunks


def why_no_place(draft, memory, piece):
    """Why *piece* can't go into *draft* (ENDED, FULL, TAKEN), or None when
    it can. A piece is what an upload carries: ``session_id`` (the recording
    it was recorded for, which may be another one than *draft*), ``number``,
    ``digest``, ``mime``, ``writer_key``, ``sent_digest``."""
    from backend.models import NodeTranscriptChunk
    from backend.utils.recording_limits import CHUNKS_AFTER_FULL, length_refusal
    if not is_open(draft):
        return ENDED
    number = piece.number
    end = announced_end(draft)
    if end is not None and number >= end:
        return ENDED    # not announced: the recording is finished without it
    if piece.session_id != draft.session_id:
        if stretch_of(number) >= memory.own_from:
            return TAKEN
    elif stretch_of(number) >= memory.stretches:
        return TAKEN
    row = NodeTranscriptChunk.query.populate_existing().filter_by(
        session_id=draft.session_id, chunk_index=number).first()
    if row is not None:
        # One whose text could not be made is taken again when it is sent
        # again, and makes a second try. Never other audio in its place.
        there = digests_written_down(draft.session_id, number)
        if row.status != "failed" or there - {piece.digest}:
            return TAKEN
    if (draft.streaming_mime_type
            and piece.mime != draft.streaming_mime_type
            and highest_number(draft.session_id) is not None):
        # Two audio formats can't be joined into one recording.
        return TAKEN
    more = CHUNKS_AFTER_FULL if piece.sent_digest else 0
    if row is None and length_refusal(draft, more_chunks=more) is not None:
        return FULL
    return None


def text_of(rows):
    """The text of a recording's chunk *rows* in the recording's order: the
    one place where it is put together."""
    texts = [row.get_text() for row in
             sorted(rows, key=lambda row: row.chunk_index)
             if row.status == "completed"]
    return "\n\n".join(text for text in texts if text)


def _strictest(order, *values):
    """The first of *order* among *values* (None: not known); the first of
    all when none is known."""
    known = [v for v in values if v in order]
    return min(known, key=order.index) if known else order[0]


def strictest_privacy(*values):
    return _strictest(("private", "circles", "public"), *values)


def strictest_ai_usage(*values):
    return _strictest(("none", "chat", "train"), *values)


def _entry_of(memory):
    """The entry the recording became, as it is now (one in the trash too),
    or None."""
    from backend.models import Node
    if memory is None or memory.node_id is None:
        return None
    return db.session.get(Node, memory.node_id)


def _place_still_there(user_id, parent_id):
    """*parent_id* when a new entry may still go under it, else None (top
    level)."""
    from backend.models import Node
    from backend.utils.privacy import can_user_access_node
    if parent_id is None:
        return None
    parent = db.session.get(Node, parent_id)
    if parent is None or not can_user_access_node(parent, user_id):
        return None
    return parent_id


def _ai_usage_of(source, entry):
    """The AI usage that holds for the recording now: the one of the entry
    it becomes (a Voice turn takes its thread's), and of the *entry* it
    became, the stricter of the two. *source*: its draft, or the memory of
    it."""
    from backend.utils.recording_ai_usage import draft_entry_ai_usage
    return strictest_ai_usage(draft_entry_ai_usage(source),
                              entry.ai_usage if entry else None)


def _settings_of(user, draft, memory):
    """What a recording of its own takes over from the first one, as it is
    now."""
    source = draft if draft is not None else memory
    entry = _entry_of(memory)
    ai_usage = _ai_usage_of(source, entry)
    return {
        "parent_id": _place_still_there(user.id, source.parent_id),
        # A recording no model may read is no Voice turn, whose text would
        # take the thread's setting.
        "label": source.label if ai_usage != "none" else None,
        "privacy_level": strictest_privacy(
            source.privacy_level, entry.privacy_level if entry else None),
        "ai_usage": ai_usage,
    }


def _reason(draft, memory, why):
    """*why* as the person is told it: how the first recording ended."""
    if why != ENDED or draft is not None:
        return why
    if memory.ended_how in (FORGOTTEN, EMPTY):
        return FORGOTTEN
    if memory.ended_how in (DISCARDED, None):
        # None: its draft went without a word (all content deleted).
        return DISCARDED
    return ENDED


def _is_held(draft, memory):
    """Whether what comes late of the first recording (*draft*, *memory*, as
    they are now) may go to no model before the person takes it up: they
    deleted the entry it became, or discarded it, or may have, or nobody
    knows what they chose for it."""
    if memory.node_id is not None:
        # Asked first: the draft of a Voice turn stays a while beside its
        # entry.
        entry = _entry_of(memory)
        return entry is None or entry.deleted_at is not None
    return draft is None and memory.ended_how in (
        DISCARDED, DELETED, FORGOTTEN, None)


def _taken_up(memory):
    """Whether the person went on with this recording of its own (a claim
    began a stretch in it): from then on it is a recording like any other,
    with its own settings."""
    return memory.stretches > memory.own_from


def _as_strict(own, settings):
    return (strictest_ai_usage(own.ai_usage, settings["ai_usage"])
            == own.ai_usage
            and strictest_privacy(own.privacy_level,
                                  settings["privacy_level"])
            == own.privacy_level)


def follow_first(user, own, own_memory):
    """A late piece is about to go into *own*, the recording of its own that
    an earlier one got. Until the person takes that up it follows the first
    recording: what they chose for it since (its entry set to None, made
    private, deleted; the recording discarded) holds for the whole of it.
    With *own*'s row locked, in the transaction that stores the piece, so
    before any of it can be queued. False when it can't follow any more
    (taken up, and used more openly than the piece may be): the piece needs
    another place."""
    first, memory = first_of(own_memory)
    if memory is None:
        return False    # forgotten in this moment: looked at again
    settings = _settings_of(user, first, memory)
    if _taken_up(own_memory):
        return _as_strict(own, settings)
    own.ai_usage = strictest_ai_usage(own.ai_usage, settings["ai_usage"])
    own.privacy_level = strictest_privacy(own.privacy_level,
                                          settings["privacy_level"])
    if own.ai_usage == "none":
        own.label = None
    if _is_held(first, memory):
        own_memory.held = True
    return True


def first_of(own_memory):
    """(draft, memory) of the recording that a recording of its own came
    from; each None when there is none (any more)."""
    from backend.models import Draft
    user_id, session_id = own_memory.user_id, own_memory.recovered_from
    return (Draft.query.populate_existing().filter_by(
                user_id=user_id, session_id=session_id).first(),
            memory_of(user_id, session_id))


def first_allows_ai(draft):
    """Whether the recording that *draft* came from still lets AI read it.
    Asked before audio goes out (recording_ai_usage.draft_may_transcribe),
    as long as nobody has taken *draft* up: its first recording's entry may
    have been set to None since the last piece came. True for any other
    recording."""
    memory = memory_of(draft.user_id, draft.session_id)
    if (memory is None or memory.recovered_from is None
            or _taken_up(memory)):
        return True
    first, first_memory = first_of(memory)
    source = first or first_memory
    return (source is None      # forgotten: what *draft* has holds
            or _ai_usage_of(source, _entry_of(first_memory)) != "none")


def open_own_recordings(user_id, session_id):
    """[(draft, memory)] of the open recordings made for pieces of
    *session_id* that had no place, oldest first."""
    from backend.models import Draft, StreamingRecording
    return db.session.query(Draft, StreamingRecording).join(
        StreamingRecording,
        db.and_(StreamingRecording.session_id == Draft.session_id,
                StreamingRecording.user_id == Draft.user_id),
    ).filter(
        Draft.user_id == user_id,
        StreamingRecording.recovered_from == session_id,
        Draft.streaming_status == "recording",
        Draft.streaming_closed_at.is_(None),
    ).order_by(Draft.id).all()


def own_recording(user, piece, draft, memory, why):
    """(draft, refusal): the recording of its own a *piece* without a place
    (*why*) goes into. The one an earlier piece of the same recording got,
    while it is open and takes this one; else a new one, which passes the
    checks of a start (recording_limits: the usage limit, the count of open
    recordings), so *refusal* may be a response instead: the app then keeps
    the audio and sends it again later. Under the account's lock, so two
    pieces at once make one recording. Commits."""
    from backend.models import Draft
    from backend.utils import recording_limits as limits
    from backend.utils.subscriptions import refuse_billed_call
    import uuid

    settings = _settings_of(user, draft, memory)

    def there():
        for own, own_memory in open_own_recordings(user.id,
                                                   piece.session_id):
            # One that nobody has taken up becomes as strict as this piece
            # has to be, when it is stored (follow_first).
            if (why_no_place(own, own_memory, piece) is None
                    and (not _taken_up(own_memory)
                         or _as_strict(own, settings))):
                return own
        return None

    own = there()
    if own is not None:
        return own, None
    refused = refuse_billed_call(user, "transcribe",
                                 thread_id=settings["parent_id"])
    if refused is None:
        refused = limits.recording_start_refusal(user.id, new=True,
                                                 usage=True)
    if refused is not None:
        return None, refused
    # Asked again under the lock: another piece may have made it meanwhile.
    own = there()
    if own is not None:
        db.session.commit()
        return own, None

    now = datetime.utcnow()
    stretches = max(memory.stretches, stretch_of(piece.number) + 1)
    own = Draft(
        user_id=user.id,
        session_id=str(uuid.uuid4()),
        streaming_status="recording",
        streaming_completed_chunks=0,
        streaming_mime_type=piece.mime,
        streaming_heartbeat_at=now,
        streaming_audio_at=now,
        streaming_device_key=piece.writer_key,
        **settings,
    )
    own.set_content("")
    db.session.add(own)
    new_memory(user.id, own.session_id, stretches=stretches,
               own_from=stretches, recovered_from=piece.session_id,
               recovered_because=_reason(draft, memory, why),
               held=_is_held(draft, memory))
    db.session.commit()
    return own, None


# ── A recording of its own, in the lists and at a model's door ──────────

def is_held(draft):
    """Whether *draft* waits for the person before anything of it goes to a
    model (StreamingRecording.held)."""
    memory = memory_of(draft.user_id, draft.session_id)
    return bool(memory is not None and memory.held)


def take_up(draft):
    """The person took the recording up (Continue, or its text asked for):
    it is an ordinary recording from here on. The caller commits."""
    memory = memory_of(draft.user_id, draft.session_id)
    if memory is not None and memory.held:
        memory.held = False


# INTRODUCED HEURISTIC: how long a form that asked for the text of a
# recording waits for it (the web's and the phones' forms give up after five
# minutes).
TEXT_AWAITED_FOR = timedelta(minutes=5)


def text_is_awaited(memory):
    """Whether a form waits for the text of the recording that was left
    behind: a piece that comes now is not kept until there are enough for a
    batch."""
    return (memory is not None and memory.text_asked_at is not None
            and memory.text_asked_at >= datetime.utcnow() - TEXT_AWAITED_FOR)


def held_clause():
    """SQL: the Draft is a held recording."""
    from backend.models import Draft, StreamingRecording
    return db.exists().where(db.and_(
        StreamingRecording.session_id == Draft.session_id,
        StreamingRecording.user_id == Draft.user_id,
        StreamingRecording.held.is_(True)))


def recovered_clause():
    """SQL: the Draft is a recording of its own for late pieces."""
    from backend.models import Draft, StreamingRecording
    return db.exists().where(db.and_(
        StreamingRecording.session_id == Draft.session_id,
        StreamingRecording.user_id == Draft.user_id,
        StreamingRecording.recovered_from.isnot(None)))


def notes_for(user_id, session_ids):
    """{session_id: the sentence shown beside it} for the recordings of
    their own among *session_ids*."""
    from backend.models import StreamingRecording
    if not session_ids:
        return {}
    rows = db.session.query(
        StreamingRecording.session_id, StreamingRecording.recovered_because,
    ).filter(StreamingRecording.user_id == user_id,
             StreamingRecording.session_id.in_(list(session_ids)),
             StreamingRecording.recovered_from.isnot(None))
    return {session_id: NOTES.get(because, NOTES[ENDED])
            for session_id, because in rows}


# ── What an answer says ─────────────────────────────────────────────────

def ended_by_its_writer(draft, memory, device_key):
    """Whether the asking device itself pressed Stop for the recording: then
    its end is no news to it."""
    if device_key is None:
        return False
    if draft is not None:
        return (draft.streaming_end_index is not None
                and draft.streaming_device_key == device_key)
    return bool(memory is not None and memory.finished
                and memory.device_key == device_key)


def state_of(draft, device_key):
    """What the recording in the URL is for the asking device: OPEN,
    CONTINUED or ENDED."""
    from backend.utils.recording_device import is_taken_over
    if not is_open(draft):
        return ENDED
    return CONTINUED if is_taken_over(draft, device_key) else OPEN


def tell(draft, memory, device_key, moved=None):
    """(what an answer calls the recording, a sentence for the person or
    None). *draft*, *memory*: the recording the app sends to; *moved*: why
    its piece went into a recording of its own, or None.

    FULL: it takes no more, the app stops and finalizes it. The sentence is
    only ever for the person; an app reads the state."""
    from backend.utils.recording_limits import length_refusal, piece_message
    state = state_of(draft, device_key)
    full = (length_refusal(draft) if state == OPEN
            and draft.streaming_status == "recording" else None)
    if full is not None:
        state = FULL
    if moved is not None:
        return state, MOVED_TEXTS.get(moved, MOVED_TEXTS[ENDED])
    if state == FULL:
        return state, full[0]
    if state == OPEN:
        return state, piece_message(draft)
    if state == CONTINUED:
        return state, CONTINUED_TEXT
    if ended_by_its_writer(draft, memory, device_key):
        return state, None
    return state, ENDED_TEXT


def discarded_here(memory, device_key):
    """Whether the person discarded the ended recording on the asking
    device: what it still sends of it is not kept against their wish."""
    return bool(device_key is not None and memory is not None
                and memory.ended_how == DISCARDED
                and memory.device_key == device_key)


def moved_because(user_id, session_id, stored_in):
    """Why a piece sent for *session_id* lies in *stored_in*, or None when
    that is the same recording. A recording of its own that is forgotten
    meanwhile: ENDED."""
    if stored_in == session_id:
        return None
    memory = memory_of(user_id, stored_in)
    return (memory.recovered_because if memory is not None
            and memory.recovered_because else ENDED)


# ── The end of a recording ──────────────────────────────────────────────

def say_how_it_ended(draft, how, device_key=None):
    """Write down how *draft* ends, before it is deleted (the settings are
    added by install's listener). *device_key* for a discard: the device
    the person pressed it on, so that what that device still sends is not
    kept against their wish. The caller commits."""
    memory = ensure_memory(draft)
    memory.ended_how = how
    memory.device_key = device_key


def became_entry(draft, node_id):
    """The recording's audio moved to the entry *node_id*. The caller
    commits."""
    ensure_memory(draft).node_id = node_id


def _remember_draft(mapper, connection, draft):
    """before_delete of a Draft: a recording's settings are kept for the
    pieces that still come. Reads the row itself, not the object, which may
    be expired inside the flush."""
    from backend.models import Draft, NodeTranscriptChunk, StreamingRecording
    drafts, table = Draft.__table__, StreamingRecording.__table__
    row = connection.execute(select(
        drafts.c.user_id, drafts.c.session_id, drafts.c.parent_id,
        drafts.c.label, drafts.c.privacy_level, drafts.c.ai_usage,
        drafts.c.streaming_status, drafts.c.streaming_device_key,
        drafts.c.streaming_end_index,
    ).where(drafts.c.id == inspect(draft).identity[0])).first()
    if row is None or row.session_id is None:
        return
    this = db.and_(table.c.user_id == row.user_id,
                   table.c.session_id == row.session_id)
    before = connection.execute(select(
        table.c.id, table.c.ended_how, table.c.node_id).where(this)).first()
    values = {
        "ended_at": datetime.utcnow(), "parent_id": row.parent_id,
        "label": row.label, "privacy_level": row.privacy_level,
        "ai_usage": row.ai_usage,
    }
    if before is None or before.ended_how is None:
        values["ended_how"] = (
            SAVED if before is not None and before.node_id is not None
            else EMPTY if row.streaming_status == "recording" else DELETED)
        values["device_key"] = row.streaming_device_key
        values["finished"] = row.streaming_end_index is not None
    if before is not None:
        connection.execute(update(table).where(this).values(**values))
        return
    chunks = NodeTranscriptChunk.__table__
    highest = connection.execute(select(
        db.func.max(chunks.c.chunk_index)
    ).where(chunks.c.session_id == row.session_id)).scalar()
    connection.execute(table.insert().values(
        user_id=row.user_id, session_id=row.session_id,
        stretches=1 + stretch_of(highest or 0), own_from=0, held=False,
        created_at=values["ended_at"], **values))


def install():
    """Called once, from models.py."""
    from backend.models import Draft
    event.listen(Draft, "before_delete", _remember_draft)


def forget_recordings(*conditions):
    """Delete what is remembered of the recordings that match, their pieces
    first. The caller commits. Returns how many recordings."""
    from backend.models import StreamingPiece, StreamingRecording
    rows = db.session.query(
        StreamingRecording.id, StreamingRecording.user_id,
        StreamingRecording.session_id).filter(*conditions).all()
    for _id, user_id, session_id in rows:
        StreamingPiece.query.filter_by(
            user_id=user_id, session_id=session_id,
        ).delete(synchronize_session=False)
    if rows:
        StreamingRecording.query.filter(
            StreamingRecording.id.in_([r.id for r in rows]),
        ).delete(synchronize_session=False)
    return len(rows)


def forget_entry(node_id):
    """An entry is deleted for good: what is remembered of its recording
    goes with it. The caller commits."""
    from backend.models import StreamingRecording
    return forget_recordings(StreamingRecording.node_id == node_id)


def forget_ended(now=None, limit=None):
    """The daily clean-up (tasks/recording_cleanup): forget the recordings
    that ended more than MEMORY_KEPT_FOR ago. One whose draft went in a bulk
    deletion, with no end written down, ends now. A recording whose draft is
    there is never forgotten, however old it is: its pieces may still come.
    Returns how many were forgotten."""
    from backend.models import Draft, StreamingRecording
    from backend.utils.hidden_rows import including_hidden_rows
    now = now or datetime.utcnow()
    limit = limit or FORGOTTEN_PER_RUN
    with including_hidden_rows():
        has_draft = db.exists().where(db.and_(
            Draft.session_id == StreamingRecording.session_id,
            Draft.user_id == StreamingRecording.user_id))
        StreamingRecording.query.filter(
            StreamingRecording.ended_at.is_(None), ~has_draft,
        ).update({StreamingRecording.ended_at: now},
                 synchronize_session=False)
        old = [i for (i,) in db.session.query(StreamingRecording.id).filter(
            StreamingRecording.ended_at < now - MEMORY_KEPT_FOR, ~has_draft,
        ).order_by(StreamingRecording.id).limit(limit)]
    forgotten = (forget_recordings(StreamingRecording.id.in_(old))
                 if old else 0)
    db.session.commit()
    return forgotten
