"""Limits on recording uploads and on transcription per recording.

Audio reaches the server in two ways:

- A streaming recording (dictation and Voice:
  ``/api/drafts/streaming/<session>/audio-chunk``; the older
  ``/api/nodes/<id>/audio-chunk``) arrives in chunks while it is recorded.
  Both apps cut a chunk every 15 s of audio.
- An audio file (``/api/nodes/upload/init|chunk|finalize``, or one request
  to ``POST /api/nodes/``) arrives whole or in 5 MB pieces, after an init
  that names its size and its piece count.

The lengths are Peter's (2026-11-21): one recording is turned into text up
to two hours (MAX_TRANSCRIBED_SECONDS) and takes audio up to four
(MAX_RECORDED_SECONDS), and an uploaded file is turned into text up to four
hours (MAX_UPLOAD_TRANSCRIBED_SECONDS); a long recording reaches them. Every
other number below is far above what the web and iPhone apps send, so a
real recording never meets one. Each is checked by the routes and tasks
themselves, for every account. What the apps send (measured 2026-11-13):

- iPhone: AAC at 64 kbps, 48 kHz mono (FMP4SegmentWriter), one chunk
  per 15 s: about 120 KB a chunk, 8 KB a second.
- Web: MediaRecorder at the browser's default, a 128 kbps target. Chrome
  recording speech: 234-242 KB per 15 s chunk of Opus in WebM; in MP4
  (AAC) it sometimes hands two slices over in one chunk, 486 KB. 16 KB a
  second.

A recording accepted at its start (where the monthly usage limit and the
count below are checked, #341) is stored and transcribed to its end
(Peter, 2026-11-13: "User's recorded message should be stored on Loore's
servers, possibly even transcribed (transcription is cheap). Just further
AI use should be blocked"). Once it holds audio it is never refused more
audio for quiet time or for the usage limit, whatever the gap; only these
limits apply:

- One recording is transcribed up to MAX_TRANSCRIBED_SECONDS of audio, as
  the server counts it (see the end of this note), the same measure the
  cost is recorded with; the batch in which it is reached is transcribed
  whole. The
  audio past it is still stored and kept with the recording; its chunks
  end ``failed`` with NOT_TRANSCRIBED_TEXT, so the finalize waits for them
  no longer, and the recording's text ends with a note
  (untranscribed_note).
- It takes MAX_RECORDED_SECONDS of audio (four hours; length_refusal),
  however short its chunks are: a page sent to the background, a pause and
  a resume cut some. An app that sends each chunk's digest is told so with
  the chunk that fills it, stops, sends the rest (CHUNKS_AFTER_FULL) and
  finalizes; what comes beyond that is kept as a recording of its own
  (utils/recording_pieces). An older app gets the refusal's words, stops,
  and finalizes with the chunks the server took.
- Its audio is refused past bounds no recording made in the apps reaches:
  a chunk over MAX_STREAMING_CHUNK_BYTES, or more than
  MAX_STREAMING_SESSION_BYTES in all. Audio accepted before stays.

An account holds at most MAX_OPEN_RECORDINGS open recordings that hold
audio (open_recordings); a new start beyond them is refused. A recording
is active through its start and the chunks it stores; its liveness stamp
(for the takeover between devices) plays no part in these limits. A
recording without audio does not count there: at most MAX_EMPTY_STARTS of
them are started within EMPTY_SESSION_EXPIRES_AFTER, and one older than
that is a new start when its first audio comes. A recording left untouched
for OPEN_COUNTS_FOR is treated as a new start too when it takes audio
again (audio_refusal): the paid set, as at an init, then the usage limit,
then the count. Its audio is kept
either way and can be saved. Each start takes the account's lock and
counts again inside it (lock_account), so two starts at once cannot both
pass. Recordings without audio older than EMPTY_SESSION_REMOVED_AFTER are
removed daily (tasks/recording_cleanup).

Every start (a recording's or an upload's init, and audio of a recording
that counts as a new start) asks for the usage limit with the audio the
account has stored or queued but not yet recorded as cost counted in
(pending_audio_seconds, usage_refusal), so new starts see the account's
usage before the transcription catches up. A start refused only because of
that audio is told to try again shortly (CATCHING_UP_TEXT), not that the
limit is reached; it clears as the transcription catches up. A recording
that holds audio is never refused for it. When the limit is reached, a
recording's first audio is taken without the limit asked only for the
account's most recently started recording, the one being spoken into.

An account has at most MAX_UPLOADS_IN_PROGRESS audio uploads waiting for
their transcript with activity within UPLOAD_COUNTS_FOR
(uploads_in_progress). An upload takes pieces as long as it had one within
UPLOAD_COUNTS_FOR. An upload accepted at its start is transcribed (as a
recording is, #341), up to MAX_UPLOAD_TRANSCRIBED_SECONDS (its audio is
cut there before it is sent).

Lengths for these bounds and for the transcription cost are counted from
the decoded audio (utils/audio_processing.decoded_audio_seconds), never
from the container's timestamps. Audio that cannot be decoded is
re-encoded on the server and the re-encoded audio is what is sent and
counted; audio that cannot be re-encoded either is not sent (UNREADABLE).
A recording's audio counts at least STREAMING_CHUNK_SECONDS a chunk.
"""
import os
from datetime import datetime, timedelta

import httpx
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

# Seconds of audio in one streaming chunk, in both apps.
STREAMING_CHUNK_SECONDS = 15

# Chunks transcribed together in one batch (20 × 15 s = 5 minutes): the
# chunk route queues a batch once this many are stored, and the finalize and
# transcribe-remaining queue a longer backlog as several batches. So a batch
# holds at most this many parts (a part per resume), the bound the task
# keeps (MAX_PARTS_PER_BATCH in tasks/streaming_transcription).
BATCH_CHUNKS = 20


def request_timeout(seconds):
    """How long the provider has to turn *seconds* of audio into text.

    INTRODUCED HEURISTIC (A.249): half a minute and a quarter of the audio's
    length, four times what it needs. Measured (#371): 16 s of audio in 2 s,
    40 s in 4 s, 84 s in 6 s, four minutes in 16 s. The provider's library
    waits ten minutes, and does that three times: half an hour of a process
    for a request nobody answers."""
    return httpx.Timeout(30 + seconds / 4, connect=5.0)


# The rate the byte limits allow for: 192 kbps, 1.5 times the web app's
# (Chrome's default MediaRecorder target is 128 kbps, measured at 16.2 KB a
# second with its container), in case a browser records at a higher default.
BOUND_BYTES_PER_SECOND = 192_000 // 8

# INTRODUCED HEURISTIC: the largest streaming chunk accepted. The largest
# chunk measured from the apps is 486 KB (Chrome, AAC in MP4, two slices in
# one chunk); 8 MB is 16 times that, and holds over 8 minutes of audio at the
# web's rate in case a browser holds slices back and hands them over at once.
MAX_STREAMING_CHUNK_BYTES = 8 * 1024 * 1024

# Peter's decision (2026-11-21, "make it 2"; it was six hours): the most
# audio of one recording that is turned into text, two hours. It bounds what
# one recording costs to transcribe. What begins before it is transcribed
# whole (a batch, five minutes): the apps' chunks are a little longer than
# 15 s, so a batch that had to fit in ended the text at 1:55. The audio past
# it is stored without its text, the apps say so once while recording, and
# the entry ends with a note. The apps also warn at 59 minutes (#127).
MAX_TRANSCRIBED_SECONDS = 2 * 60 * 60

# Peter's decision (2026-11-21, "make the limit 4 hours"; it was twelve):
# the audio one recording takes (recorded_seconds, length_refusal).
MAX_RECORDED_SECONDS = 2 * MAX_TRANSCRIBED_SECONDS

# INTRODUCED HEURISTIC: the most chunks one recording takes, however short:
# ten times the 960 of four hours at 15 s, and fewer than the 10000 numbers
# of a stretch (utils/recording_pieces). No recording made in the apps comes
# near it: over four hours, a chunk every 1.5 s.
MOST_STREAMING_CHUNKS = 10 * MAX_RECORDED_SECONDS // STREAMING_CHUNK_SECONDS

# INTRODUCED HEURISTIC: what a full recording still takes from an app that
# learns with each chunk's answer that it is full: a batch, five minutes. The
# app stops then, and what it has not sent yet belongs to the recording: the
# sentence being spoken, and the chunks cut while the answer was on its way.
# Without it every recording of four hours left a second one of some seconds.
CHUNKS_AFTER_FULL = BATCH_CHUNKS

# INTRODUCED HEURISTIC (derived): audio bytes one recording may store: four
# hours at BOUND_BYTES_PER_SECOND, about 346 MB. Peter
# (2026-11-21) found 1 GB too much and left the size open; it follows from
# the four hours rather than being a number of its own. Four hours from the
# web app are about 230 MB, from the iPhone about 115 MB.
MAX_STREAMING_SESSION_BYTES = MAX_RECORDED_SECONDS * BOUND_BYTES_PER_SECOND

# INTRODUCED HEURISTIC: the largest piece of an uploaded file accepted. Both
# apps send 5 MB pieces (utils/chunkedUpload.js, NodeFormModel), the last one
# smaller; 8 MB leaves room for a client with somewhat larger pieces.
MAX_UPLOAD_CHUNK_BYTES = 8 * 1024 * 1024

# INTRODUCED HEURISTIC: the most pieces an upload may announce: a file of the
# largest size (routes/nodes.MAX_AUDIO_BYTES, 200 MB) in 1 MB pieces. The apps
# announce 40 for a 200 MB file.
MAX_UPLOAD_CHUNKS = 200

# The words for a chunk past MAX_RECORDED_SECONDS (LONGEST_RECORDING_CODE,
# routes/drafts and the older node path): the apps stop there, show these
# words and finalize with the chunks taken. A chunk is counted as 15 s until
# it is measured, so "about" four hours.
LONGEST_RECORDING_TEXT = ("This recording has reached the longest Loore "
                          "takes, about four hours, and has stopped. "
                          "Everything before this is saved.")
LONGEST_RECORDING_CODE = "chunk_index_out_of_range"

# Room for the multipart form around a chunk (its fields and boundaries)
# when a request's Content-Length is checked before the form is read.
FORM_OVERHEAD_BYTES = 64 * 1024

# INTRODUCED HEURISTIC: open recordings (dictation and Voice) with audio one
# account may hold. Open: recording, with audio and active (its start or a
# chunk stored) within OPEN_COUNTS_FOR; or finalizing while its app still
# sends the chunks it announced. Saving, discarding or finishing a recording
# frees its place at once; a recording an app left behind (killed
# mid-recording) frees it after a day without activity, and stays offered
# for recovery. A Voice turn frees its place as soon as its last chunk is
# in. Six is room for one recording, a second device and a few interrupted
# recordings not recovered yet.
MAX_OPEN_RECORDINGS = 6
# INTRODUCED HEURISTIC: a recording with audio counts as open for a day
# after its last activity; one left untouched longer is treated as a new
# start when it takes audio again.
OPEN_COUNTS_FOR = timedelta(hours=24)

# INTRODUCED HEURISTIC: how long a recording with no audio stored yet stays
# open. The apps send their first chunk within 15 s of recording (at once on
# a pause or Stop); fifteen minutes covers a start followed by a long time
# offline. After it, its first audio is checked as a new start.
EMPTY_SESSION_EXPIRES_AFTER = timedelta(minutes=15)
# INTRODUCED HEURISTIC: recordings without audio one account may start
# within EMPTY_SESSION_EXPIRES_AFTER. A start whose microphone fails, or a
# Voice screen opened and left, makes one; thirty in fifteen minutes is far
# past what a person does by hand.
MAX_EMPTY_STARTS = 30
# INTRODUCED HEURISTIC: a recording without audio older than this is removed
# by the daily clean-up: long past EMPTY_SESSION_EXPIRES_AFTER, and long
# enough for a phone that lost its connection before its first chunk got
# through to send it. At most EMPTY_SESSIONS_REMOVED_PER_RUN a run.
EMPTY_SESSION_REMOVED_AFTER = timedelta(days=7)
EMPTY_SESSIONS_REMOVED_PER_RUN = 500

# INTRODUCED HEURISTIC: audio uploads (chunked or in one request) and older
# node-path recordings of one account that may wait for their transcript at
# once. The apps upload one file per press; five leaves room for presses in
# quick succession and for an upload left behind.
MAX_UPLOADS_IN_PROGRESS = 5
# INTRODUCED HEURISTIC: an upload (or older node-path recording) takes
# pieces, and counts, while it had activity (its start, a piece, its
# finalize) within this time. A device that slept mid-upload continues
# where it stopped; after a day the upload ends (410) and the app shows the
# server's words. One the app reports as failed (/upload/cleanup) stops
# counting at once.
UPLOAD_COUNTS_FOR = timedelta(hours=24)

# INTRODUCED HEURISTIC: how long the finalize of an upload may spend measuring
# the file (utils/audio_processing.quick_audio_seconds). An hour of AAC or
# Opus decodes in 2-5 s on a laptop; a file it cannot measure in this time
# counts, until the transcription task measures it, the largest of what it
# decoded, what its container states, and its size at
# UNMEASURED_UPLOAD_BYTES_PER_SECOND (32 kbps, a low speech bitrate).
UPLOAD_MEASURE_SECONDS = 15
UNMEASURED_UPLOAD_BYTES_PER_SECOND = 32_000 // 8
# Audio stored or queued counts toward the usage at a start
# (pending_audio_seconds) for this long; a chunk or upload whose
# transcription died then stops counting.
PENDING_COUNTS_FOR = timedelta(hours=24)
# The model the transcription is recorded at (utils/cost prices it).
TRANSCRIPTION_MODEL = "gpt-4o-transcribe"

# Peter's decision (2026-11-21, "make it 4 hours"; it was eight): the most
# audio of one uploaded file that is turned into text, as decoded. A 200 MB
# file (the largest upload, which stays) at the iPhone's 64 kbps holds about
# 7 hours, so a file of the largest size can be longer. A longer file is
# transcribed to this length (the audio is cut there before it is sent, so
# the bound holds also when the length cannot be measured); the whole file
# stays with its entry, and its text ends with UPLOAD_NOTE_PART.
MAX_UPLOAD_TRANSCRIBED_SECONDS = 4 * 60 * 60

# At the count, when recovery offers some of the open recordings, and when
# it offers none (they are being recorded elsewhere or saved).
TOO_MANY_RECORDINGS_TEXT = (
    "You have several recordings that are not finished. Save, finish or "
    "discard one of them, then start a new one.")
RECORDINGS_IN_PROGRESS_TEXT = (
    "Several of your recordings are still being recorded or saved. Wait "
    "for one of them to finish, then start a new one.")
TOO_MANY_STARTS_TEXT = (
    "Many recordings were started without any audio in the last few "
    "minutes. Wait a few minutes, then start a new one.")
# A start refused only because of audio still waiting for its transcript
# (usage_refusal): 503 ``usage_catching_up``, not the usage limit's 402, so
# the apps do not show the account as capped.
CATCHING_UP_TEXT = ("Loore is still working through your earlier "
                    "recordings. Try again in a minute.")
CATCHING_UP_CODE = "usage_catching_up"
TOO_MANY_UPLOADS_TEXT = (
    "Other audio files of yours are still being uploaded or turned into "
    "text. Wait for one of them to finish, then upload this one.")
UPLOAD_EXPIRED_TEXT = ("This upload stopped arriving more than a day ago. "
                       "Please upload the file again.")
UPLOAD_FAILED_TEXT = "The upload did not finish. Please upload the file again."
UPLOAD_NOTE_PART = ("*Note: The file is longer than four hours, so the "
                    "rest of it was not turned into text. Its audio is "
                    "saved.*")
RECORDINGS_BUSY_TEXT = ("Loore is busy starting another recording of "
                        "yours. Try again in a moment.")

# Heuristic, as utils/todo_lock: how long a start waits for another start of
# the same account to finish counting and inserting (well under a second).
LOCK_WAIT_SECONDS = 10
# The first key of the two-key advisory lock: a fixed number naming "an
# account's recordings and uploads", so it cannot collide with another
# advisory lock keyed on a user id (utils/todo_lock uses 477001).
_LOCK_NAMESPACE = 694001
# PostgreSQL's SQLSTATE for "lock_timeout reached" (lock_not_available).
_LOCK_NOT_AVAILABLE = "55P03"

# Why a chunk's audio is kept without its text: the code the transcription
# stream sends with the chunk (``chunk_error``), so the apps tell it apart
# from a failure. TOO_LONG: past MAX_TRANSCRIBED_SECONDS. UNREADABLE: the
# server could neither measure the audio nor re-encode it, so it was not
# sent. INVALID: its chunks decode to more than MAX_CHUNK_AUDIO_SECONDS each
# (the apps treat both as a failed chunk).
TOO_LONG = "recording_too_long"
UNREADABLE = "audio_unreadable"
INVALID = "chunk_invalid"

# INTRODUCED HEURISTIC: the most audio a chunk may decode to, on average over
# the chunks merged and sent together. Both apps cut a chunk every 15 s
# (useStreamingMediaRecorder's timeslice, FMP4SegmentWriter's segments); the
# longest measured is 30 s (Chrome handing two slices over at once). The
# decode stops just past this, so measuring a chunk takes a fraction of a
# second whatever it holds; a part that reaches it is not re-encoded or
# sent.
MAX_CHUNK_AUDIO_SECONDS = 2 * 60

# NodeTranscriptChunk.error of a chunk kept without its text.
NOT_TRANSCRIBED_TEXT = ("Saved as audio, not turned into text: the "
                        "recording is longer than two hours.")
NOT_READ_TEXT = ("Saved as audio, not turned into text: this part of the "
                 "recording could not be read.")
NOT_VALID_TEXT = ("Saved as audio, not turned into text: this part of the "
                  "recording is not valid audio.")
_ERROR_TEXTS = {TOO_LONG: NOT_TRANSCRIBED_TEXT, UNREADABLE: NOT_READ_TEXT,
                INVALID: NOT_VALID_TEXT}

# The note at the end of a recording's text: some of it was transcribed,
# none of it was; part of it could not be read.
NOTE_PART = ("*Note: The recording is longer than two hours, so the rest "
             "of it was not turned into text. Its audio is saved.*")
NOTE_ALL = ("*Note: The recording is longer than two hours, so it was not "
            "turned into text. Its audio is saved.*")
NOTE_UNREADABLE = ("*Note: Part of this recording could not be read, so it "
                   "was not turned into text. Its audio is saved.*")
NOTE_INVALID = ("*Note: Part of this recording is not valid audio, so it "
                "was not turned into text. Its audio is saved.*")
# Part of the recording has no text for another reason: it never came, so
# there is no audio either; or its transcription failed.
NOTE_MISSING = ("*Note: Part of this recording did not reach Loore, so its "
                "text is missing here.*")
NOTE_FAILED = ("*Note: Part of this recording could not be turned into text. "
               "Its audio is saved.*")


def body_too_large(max_bytes):
    """True when the request says its body is larger than a chunk of
    *max_bytes* in its form can be. Asked before the form is read; a
    request without a Content-Length is measured once it is stored."""
    from flask import request
    length = request.content_length
    return length is not None and length > max_bytes + FORM_OVERHEAD_BYTES


def stored_bytes(folder, leave_out=()):
    """Bytes of the files in *folder*: a recording's or an upload's audio
    so far. Files an upload is still writing (``upload-*``) and the names
    in *leave_out* (the copy a re-sent chunk replaces) are not counted."""
    total = 0
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return 0
    for entry in entries:
        if entry.name.startswith("upload-") or entry.name in leave_out:
            continue
        try:
            if entry.is_file(follow_symlinks=False):
                total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def int_in_range(value, low, high):
    """*value* as an int when it is one (not a bool, not a float) with
    low <= value <= high, else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def recorded(session_id):
    """(seconds of audio, chunks) a recording holds: the seconds as the
    transcription task measured them (NodeTranscriptChunk.pending_seconds),
    STREAMING_CHUNK_SECONDS for a chunk it has not measured."""
    from backend.extensions import db
    from backend.models import NodeTranscriptChunk
    seconds, chunks = db.session.query(
        db.func.sum(db.func.coalesce(NodeTranscriptChunk.pending_seconds,
                                     float(STREAMING_CHUNK_SECONDS))),
        db.func.count(NodeTranscriptChunk.id),
    ).filter(NodeTranscriptChunk.session_id == session_id).one()
    return float(seconds or 0), chunks


def length_refusal(draft, now=None, more_chunks=0):
    """None while the recording *draft* is not full, else (words, code): it
    holds MAX_RECORDED_SECONDS (or MOST_STREAMING_CHUNKS), or as much as
    *more_chunks* besides. Asked once for each new chunk, with the draft's
    row locked.

    A recording holds no more audio than time has passed since it began, so
    one whose short chunks still wait to be measured is not ended early.
    (One made of a phone's late chunks is younger than its audio; there
    MAX_STREAMING_SESSION_BYTES is the bound.)"""
    seconds, chunks = recorded(draft.session_id)
    age = (now or datetime.utcnow()) - draft.created_at
    if (min(seconds, age.total_seconds())
            < MAX_RECORDED_SECONDS + more_chunks * STREAMING_CHUNK_SECONDS
            and chunks < MOST_STREAMING_CHUNKS + more_chunks):
        return None
    return LONGEST_RECORDING_TEXT, LONGEST_RECORDING_CODE


def piece_message(draft):
    """A sentence for the person with the answer to a chunk that was stored
    in *draft*, or None: what they should know of the recording's length
    while it goes on. Nothing yet."""
    return None


def _since(now, delta):
    return (now or datetime.utcnow()) - delta


def _has_audio():
    from backend.extensions import db
    from backend.models import Draft, NodeTranscriptChunk
    return db.exists().where(
        NodeTranscriptChunk.session_id == Draft.session_id)


def _active_since(since):
    """A recording started or stored a chunk since *since*. Its liveness
    stamp (``streaming_heartbeat_at``, renewed by its transcription stream)
    is for the takeover between devices and plays no part here; a claim
    runs audio_refusal itself."""
    from backend.extensions import db
    from backend.models import Draft, NodeTranscriptChunk
    recent_chunk = db.exists().where(db.and_(
        NodeTranscriptChunk.session_id == Draft.session_id,
        NodeTranscriptChunk.created_at >= since))
    return db.or_(Draft.created_at >= since, recent_chunk)


def _open_query(user_id, now=None, exclude_draft_id=None):
    """The account's open recordings (MAX_OPEN_RECORDINGS): recording with
    audio and active within OPEN_COUNTS_FOR; finalizing with fewer chunks
    stored than it announced, active within OPEN_COUNTS_FOR. Recordings
    without audio are not counted (MAX_EMPTY_STARTS)."""
    from backend.extensions import db
    from backend.models import Draft, NodeTranscriptChunk
    now = now or datetime.utcnow()
    stored = (db.select(db.func.count(NodeTranscriptChunk.id))
              .where(NodeTranscriptChunk.session_id == Draft.session_id)
              .scalar_subquery())
    active = _active_since(_since(now, OPEN_COUNTS_FOR))
    query = Draft.query.filter(Draft.user_id == user_id,
                               Draft.session_id.isnot(None))
    if exclude_draft_id is not None:
        query = query.filter(Draft.id != exclude_draft_id)
    return query.filter(db.or_(
        db.and_(Draft.streaming_status == "recording", _has_audio(), active),
        db.and_(Draft.streaming_status == "finalizing",
                Draft.streaming_total_chunks.isnot(None),
                stored < Draft.streaming_total_chunks, active),
    ))


def open_recordings(user_id, now=None, exclude_draft_id=None):
    """How many open recordings the account holds (_open_query)."""
    return _open_query(user_id, now, exclude_draft_id).count()


def empty_starts(user_id, now=None):
    """Recordings without audio the account started within
    EMPTY_SESSION_EXPIRES_AFTER (MAX_EMPTY_STARTS)."""
    from backend.models import Draft
    return Draft.query.filter(
        Draft.user_id == user_id,
        Draft.session_id.isnot(None),
        Draft.streaming_status == "recording",
        ~_has_audio(),
        Draft.created_at >= _since(now, EMPTY_SESSION_EXPIRES_AFTER),
    ).count()


def _activity():
    from backend.extensions import db
    from backend.models import Node
    return db.func.coalesce(Node.upload_activity_at, Node.created_at)


def uploads_in_progress(user_id, now=None):
    """The account's audio entries waiting for their transcript
    (MAX_UPLOADS_IN_PROGRESS), deleted ones left out, with activity (start,
    a piece, the finalize) within UPLOAD_COUNTS_FOR."""
    from backend.models import Node
    return Node.query.filter(
        Node.user_id == user_id,
        Node.deleted_at.is_(None),
        Node.transcription_status.in_(("pending", "processing")),
        _activity() >= _since(now, UPLOAD_COUNTS_FOR),
    ).count()


def upload_expired(node, now=None):
    """True for an upload (or older node-path recording) not yet handed to
    transcription that has had no activity for UPLOAD_COUNTS_FOR: it no
    longer counts, and takes no more pieces."""
    last = node.upload_activity_at or node.created_at
    return (node.audio_original_url is None and last is not None
            and last < _since(now, UPLOAD_COUNTS_FOR))


def touch_upload(node_id, now=None):
    """An upload received a piece: renew it (UPLOAD_COUNTS_FOR). A Core
    UPDATE that keeps ``updated_at``: a piece is not an edit."""
    from backend.models import Node
    Node.query.filter(Node.id == node_id).update(
        {Node.upload_activity_at: now or datetime.utcnow(),
         Node.updated_at: Node.updated_at},
        synchronize_session=False)


def remove_empty_recordings(now=None, limit=None, root=None):
    """The daily clean-up (tasks/recording_cleanup): delete up to *limit*
    (EMPTY_SESSIONS_REMOVED_PER_RUN) recording rows that never received
    audio and started more than EMPTY_SESSION_REMOVED_AFTER ago, with their
    empty session folders. A start whose microphone failed, or a Voice
    screen opened and left, makes one.

    Never touches a recording that holds audio: a row with a chunk row, a
    session folder that holds a file, or text in the draft is left alone,
    asked again with the row locked, so a first chunk that arrives in the
    same moment is either stored before (and the recording stays) or finds
    it gone and gets a recording of its own (utils/recording_pieces). A
    first chunk that comes later does too. The draft's text is compared as
    stored (an empty draft is stored empty), so nothing is decrypted.
    Returns how many were removed."""
    import pathlib
    from backend.extensions import db
    from backend.models import Draft
    from backend.utils import recording_pieces
    from backend.utils.audio_storage import AUDIO_STORAGE_ROOT, storage_path
    from backend.utils.recording_device import SessionBusy
    now = now or datetime.utcnow()
    limit = limit or EMPTY_SESSIONS_REMOVED_PER_RUN
    root = AUDIO_STORAGE_ROOT if root is None else pathlib.Path(root)
    empty = db.and_(
        Draft.session_id.isnot(None),
        Draft.streaming_status == "recording",
        ~_has_audio(),
        db.or_(Draft.content.is_(None), Draft.content == ""),
        Draft.created_at < now - EMPTY_SESSION_REMOVED_AFTER,
    )
    candidates = [i for (i,) in db.session.query(Draft.id).filter(
        empty).order_by(Draft.id).limit(limit)]
    removed = 0
    for draft_id in candidates:
        try:
            recording_pieces.locked_draft(draft_id)
        except SessionBusy:
            continue
        draft = Draft.query.filter(Draft.id == draft_id, empty).first()
        try:
            if draft is None or not _remove_empty_folder(storage_path(
                    root, "drafts", draft.user_id, draft.session_id)):
                db.session.rollback()
                continue
        except (ValueError, OSError):
            db.session.rollback()
            continue
        db.session.delete(draft)
        db.session.commit()
        removed += 1
    return removed


def _remove_empty_folder(folder):
    """Remove a session's folder; False when it is a link or holds a
    file."""
    if folder.is_symlink():
        return False
    if folder.exists():
        if any(folder.iterdir()):
            return False
        folder.rmdir()
    return True


class RecordingsBusy(Exception):
    """The account's lock was not free within LOCK_WAIT_SECONDS. The
    session was rolled back."""


def lock_account(user_id):
    """Take the account's recordings-and-uploads lock for the rest of the
    current transaction (a PostgreSQL advisory lock keyed on the user, as
    utils/todo_lock): the commit or rollback releases it, also when a
    worker dies. Between it and the commit the caller only counts, inserts
    or stamps, and commits: nothing that waits on the network. Other
    databases (SQLite in the tests) take no lock; the count inside still
    runs. Raises RecordingsBusy after LOCK_WAIT_SECONDS."""
    from backend.extensions import db
    if db.session.get_bind().dialect.name != "postgresql":
        return
    set_lock_timeout = text("SELECT set_config('lock_timeout', :value, true)")
    previous = db.session.execute(
        text("SELECT current_setting('lock_timeout')")).scalar()
    try:
        db.session.execute(set_lock_timeout,
                           {"value": f"{int(LOCK_WAIT_SECONDS * 1000)}ms"})
        db.session.execute(
            text("SELECT pg_advisory_xact_lock(:namespace, :user_id)"),
            {"namespace": _LOCK_NAMESPACE, "user_id": int(user_id)})
    except OperationalError as e:
        if getattr(e.orig, "pgcode", None) != _LOCK_NOT_AVAILABLE:
            raise
        db.session.rollback()
        raise RecordingsBusy() from e
    db.session.execute(set_lock_timeout, {"value": previous})


def _refused(text_, code, status):
    """A refusal: the transaction is rolled back (nothing of the request
    is kept, and the account's lock goes), then the answer."""
    from flask import jsonify
    from backend.extensions import db
    db.session.rollback()
    return jsonify({"error": text_, "code": code}), status


def finalized_upload_seconds(file_path):
    """An uploaded file's seconds once it is handed to transcription, until
    the transcription task measures it: measured within
    UPLOAD_MEASURE_SECONDS (utils/audio_processing.quick_audio_seconds), at
    most MAX_UPLOAD_TRANSCRIBED_SECONDS."""
    from backend.utils.audio_processing import quick_audio_seconds
    return quick_audio_seconds(file_path, UPLOAD_MEASURE_SECONDS,
                               MAX_UPLOAD_TRANSCRIBED_SECONDS,
                               UNMEASURED_UPLOAD_BYTES_PER_SECOND)


# Chunk statuses that wait for their transcript (and their cost row).
_WAITING_CHUNK = ("stored", "pending", "processing")


def pending_audio_seconds(user_id, now=None):
    """Seconds of the account's audio stored or queued for transcription
    and not yet recorded as cost:

    - chunks of its recordings that wait for their transcript: as the
      transcription task measured them (pending_seconds), or, before,
      STREAMING_CHUNK_SECONDS each, the apps' chunk length;
    - its uploads handed to transcription that wait for their transcript
      (audio_pending_seconds: measured at the finalize, then by the task);
      an upload not finalized counts nothing.

    A chunk or an upload leaves the sum in the commit that writes its cost
    row or keeps it without its text (its status changes then), so nothing
    is counted twice. Rows older than PENDING_COUNTS_FOR are left out."""
    from backend.extensions import db
    from backend.models import Draft, Node, NodeTranscriptChunk
    since = _since(now, PENDING_COUNTS_FOR)
    per_chunk = db.func.coalesce(NodeTranscriptChunk.pending_seconds,
                                 float(STREAMING_CHUNK_SECONDS))
    waiting = db.and_(NodeTranscriptChunk.status.in_(_WAITING_CHUNK),
                      NodeTranscriptChunk.created_at >= since)
    recordings = db.session.query(db.func.sum(per_chunk)).join(
        Draft, Draft.session_id == NodeTranscriptChunk.session_id,
    ).filter(Draft.user_id == user_id, waiting).scalar()
    older_path = db.session.query(db.func.sum(per_chunk)).join(
        Node, Node.id == NodeTranscriptChunk.node_id,
    ).filter(Node.user_id == user_id,
             NodeTranscriptChunk.session_id.is_(None), waiting).scalar()
    uploads = db.session.query(
        db.func.sum(db.func.coalesce(Node.audio_pending_seconds, 0.0)),
    ).filter(
        Node.user_id == user_id,
        Node.deleted_at.is_(None),
        Node.transcription_status.in_(("pending", "processing")),
        _activity() >= since,
    ).scalar()
    return float(recordings or 0) + float(older_path or 0) \
        + float(uploads or 0)


def _usage_ceilings(user, config):
    """The usage ceilings on *user* at a start, each as (what counts
    against it, the ceiling, whether only the first payment lifts it), in
    microdollars:

    - the monthly limit (utils/spend.get_user_spend_limit_usd), against
      the carry and this month's spend, or the paid period's
      (spend.counted_spend_microdollars);
    - the trial's or an alpha tester's free month's ceiling
      (spend.trial_limit_usd), against the spend since its start
      (spend.trial_ceiling_start), as spend.enforce_trial_cap counts it.

    A ceiling of 0 is none."""
    from backend.utils import spend
    ceilings = []
    limit = spend._usd_to_microdollars(
        spend.get_user_spend_limit_usd(user, config))
    if limit > 0:
        ceilings.append((spend.counted_spend_microdollars(user, config),
                         limit, False))
    trial = spend._usd_to_microdollars(spend.trial_limit_usd(user, config))
    since = spend.trial_ceiling_start(user)
    if trial > 0 and since is not None:
        ceilings.append((spend.user_spend_since_microdollars(user.id, since),
                         trial, True))
    return ceilings


def usage_refusal(user_id):
    """The usage limit at a start: the 402 (utils/spend) when the account
    is capped, or when what is recorded as cost reaches one of its
    ceilings (_usage_ceilings: the monthly limit, and the trial's or the
    free month's); 503 ``usage_catching_up`` (CATCHING_UP_TEXT) when only
    the audio it has stored or queued but not yet recorded as cost
    (pending_audio_seconds, at the transcription price) takes it to one of
    them, which clears as the transcription catches up. None otherwise,
    and for an account without a ceiling. Asked at every start; never for
    audio of a recording that holds audio."""
    from flask import current_app, jsonify
    from backend.extensions import db
    from backend.models import User
    from backend.utils import spend
    from backend.utils.cost import calculate_audio_cost_microdollars
    user = db.session.get(User, user_id)
    if user is None:
        return None
    response = None
    ceilings = []
    if spend.user_is_capped(user):
        response = spend.spend_cap_response(user)
    else:
        ceilings = _usage_ceilings(user, current_app.config)
        for used, limit, until_payment in ceilings:
            if used >= limit:
                # The cost alone reaches it, before the out-of-band check
                # sets the account's flag: the 402 that check will mean.
                response = (jsonify(spend.trial_cap_payload(user)), 402) \
                    if until_payment else spend.spend_cap_response(user)
                break
    if response is not None:
        db.session.rollback()
        return response
    if not ceilings:
        return None
    pending = calculate_audio_cost_microdollars(
        TRANSCRIPTION_MODEL, pending_audio_seconds(user_id))
    if all(used + pending < limit for used, limit, _ in ceilings):
        return None
    response = _refused(CATCHING_UP_TEXT, CATCHING_UP_CODE, 503)
    response[0].headers["Retry-After"] = "60"
    return response


def recording_start_refusal(user_id, exclude_draft_id=None, new=False,
                            usage=False):
    """Take the account's lock and count: 429 ``too_many_recordings`` when
    the account already holds MAX_OPEN_RECORDINGS open recordings (the
    recording *exclude_draft_id* not counted), worded by what recovery
    offers; for a *new* recording (an init, without audio yet) also 429
    ``too_many_starts`` past MAX_EMPTY_STARTS. With *usage* (a start), the
    usage limit first (usage_refusal, 402). Else None, the lock held until
    the caller commits."""
    from backend.utils.streaming_session import not_live_clause
    try:
        lock_account(user_id)
    except RecordingsBusy:
        return _refused(RECORDINGS_BUSY_TEXT, "recordings_busy", 503)
    if usage:
        refused = usage_refusal(user_id)
        if refused is not None:
            return refused
    open_ = _open_query(user_id, exclude_draft_id=exclude_draft_id)
    if open_.count() >= MAX_OPEN_RECORDINGS:
        from backend.models import Draft
        offered = open_.filter(Draft.streaming_status == "recording",
                               not_live_clause()).count()
        return _refused(TOO_MANY_RECORDINGS_TEXT if offered
                        else RECORDINGS_IN_PROGRESS_TEXT,
                        "too_many_recordings", 429)
    if new and empty_starts(user_id) >= MAX_EMPTY_STARTS:
        return _refused(TOO_MANY_STARTS_TEXT, "too_many_starts", 429)
    return None


def upload_start_refusal(user_id):
    """Take the account's lock and count: the usage limit (usage_refusal,
    402), then 429 ``too_many_uploads`` past MAX_UPLOADS_IN_PROGRESS; else
    None, the lock held until the caller commits."""
    try:
        lock_account(user_id)
    except RecordingsBusy:
        return _refused(RECORDINGS_BUSY_TEXT, "recordings_busy", 503)
    refused = usage_refusal(user_id)
    if refused is not None:
        return refused
    if uploads_in_progress(user_id) >= MAX_UPLOADS_IN_PROGRESS:
        return _refused(TOO_MANY_UPLOADS_TEXT, "too_many_uploads", 429)
    return None


def too_many_uploads_response(user_id):
    """The quick check before an upload's file is stored: 429
    ``too_many_uploads`` past MAX_UPLOADS_IN_PROGRESS, else None. The
    locked count right before the entry is inserted decides
    (upload_start_refusal)."""
    if uploads_in_progress(user_id) < MAX_UPLOADS_IN_PROGRESS:
        return None
    from flask import jsonify
    return jsonify({"error": TOO_MANY_UPLOADS_TEXT,
                    "code": "too_many_uploads"}), 429


def audio_refusal(draft, now=None):
    """The answer for audio for *draft* (a chunk, a claim), or None when it
    may take it.

    - A recording that holds audio is never refused for quiet time or the
      usage limit (#341) while it had activity within OPEN_COUNTS_FOR. One
      left untouched longer is a new start when it takes audio again: the
      usage limit (402), then the count. Its stored audio stays and can be
      saved either way.
    - A recording without audio is open for EMPTY_SESSION_EXPIRES_AFTER
      from its start (also once its app released it): its first audio must
      fit under the count of open recordings (MAX_OPEN_RECORDINGS). The
      usage limit was asked at its start; it is asked again unless this is
      the account's most recently started recording, the one being spoken
      into. After that time its first audio is a new start: the usage
      limit (402), then the count.
    A new start (the two cases above that ask the usage limit
    unconditionally) also needs what a recording's init needs: an account
    that may make a billed call (402 ``subscription_required``,
    utils/subscriptions.refuse_billed_call). A recording under way, or an
    empty one within its EMPTY_SESSION_EXPIRES_AFTER, is not asked: it was
    accepted at its start and is transcribed to its end.
    Under the account's lock when a check runs (held until the caller
    commits)."""
    from backend.extensions import db
    from backend.models import Draft, NodeTranscriptChunk, User
    from backend.utils.subscriptions import refuse_billed_call
    now = now or datetime.utcnow()
    has_audio = db.session.query(NodeTranscriptChunk.id).filter(
        NodeTranscriptChunk.session_id == draft.session_id).first() is not None
    if has_audio:
        active = Draft.query.filter(
            Draft.id == draft.id,
            _active_since(_since(now, OPEN_COUNTS_FOR))).count()
        if active:
            return None
    elif (draft.created_at
            and draft.created_at >= _since(now, EMPTY_SESSION_EXPIRES_AFTER)):
        return recording_start_refusal(
            draft.user_id, exclude_draft_id=draft.id,
            usage=not _newest_recording(draft))
    refused = refuse_billed_call(db.session.get(User, draft.user_id),
                                 "transcribe", thread_id=draft.parent_id)
    if refused is not None:
        return refused
    return recording_start_refusal(draft.user_id, exclude_draft_id=draft.id,
                                   usage=True)


def _newest_recording(draft):
    """True when *draft* is the account's most recently started recording."""
    from backend.models import Draft
    newest = Draft.query.filter(
        Draft.user_id == draft.user_id, Draft.session_id.isnot(None),
    ).order_by(Draft.created_at.desc(), Draft.id.desc()).first()
    return newest is not None and newest.id == draft.id


def transcribed_seconds(session_id=None, node_id=None):
    """Seconds of a recording's audio already turned into text (the sum of
    NodeTranscriptChunk.audio_seconds), by its session or, for the older
    node path, its node."""
    from sqlalchemy import func
    from backend.extensions import db
    from backend.models import NodeTranscriptChunk
    q = db.session.query(
        func.coalesce(func.sum(NodeTranscriptChunk.audio_seconds), 0.0))
    if session_id is not None:
        q = q.filter(NodeTranscriptChunk.session_id == session_id)
    else:
        q = q.filter(NodeTranscriptChunk.node_id == node_id)
    return float(q.scalar() or 0.0)


def mark_untranscribed(chunks, reason=TOO_LONG):
    """Keep chunk rows' audio without their text: status ``failed`` (the
    finalize waits for them no longer) with the text for *reason*
    (NOT_TRANSCRIBED_TEXT, NOT_READ_TEXT) as the error. Their audio files
    stay where they are. The caller commits."""
    now = datetime.utcnow()
    for chunk in chunks:
        if chunk is None or chunk.status == "completed":
            continue
        chunk.status = "failed"
        chunk.error = _ERROR_TEXTS[reason]
        chunk.completed_at = now


def untranscribed_code(error):
    """TOO_LONG or UNREADABLE for a chunk with this error kept without its
    text, None for any other error."""
    for code, text_ in _ERROR_TEXTS.items():
        if error == text_:
            return code
    return None


def untranscribed_note(chunks, has_text):
    """The note for a recording with *chunks* kept without their text
    (nothing when there are none). *has_text*: some of it was
    transcribed."""
    codes = {untranscribed_code(chunk.error) for chunk in chunks}
    notes = []
    if TOO_LONG in codes:
        notes.append(NOTE_PART if has_text else NOTE_ALL)
    if UNREADABLE in codes:
        notes.append(NOTE_UNREADABLE)
    if INVALID in codes:
        notes.append(NOTE_INVALID)
    return "\n\n".join(notes)


def with_note(content, note):
    """*content* with *note* after it (the note alone for no content);
    *content* unchanged when there is no note."""
    if not note:
        return content
    content = (content or "").rstrip()
    return f"{content}\n\n{note}" if content else note
