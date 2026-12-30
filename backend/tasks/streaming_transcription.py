"""
Celery tasks for streaming audio transcription.

These tasks handle real-time transcription of audio chunks as they're
recorded, enabling the user to see transcript text appear in their
draft while still recording.

No task here checks the monthly spend cap (#341). A recording that has
started is transcribed to the end, even when the cap flips mid-recording
(the block flag is set out of band, ENFORCE_CAP_DELAY_SECONDS after any
cost row, including this module's own transcription rows). The cap blocks
starting a recording (the streaming init endpoints) and the LLM reply.

"The end" is bounded (utils/recording_limits): one recording is
transcribed up to MAX_TRANSCRIBED_SECONDS of audio; the audio past it is
stored and kept with the recording, not transcribed, and the recording's
text ends with a note saying so.
"""
from celery import Task
from celery.utils.log import get_task_logger
from openai import APITimeoutError, OpenAI
import math
import pathlib
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from backend.celery_app import celery, flask_app
from backend.models import Node, NodeTranscriptChunk, Draft, APICostLog
from backend.extensions import db
from backend.utils.audio_processing import (
    CHUNK_DURATION_SEC, compress_audio_if_needed, decode_timeout_seconds,
    decoded_audio_seconds, split_audio_for_transcription,
)
from backend.utils import (
    draft_forms, recording_finish, recording_limits, recording_pieces,
)
from backend.utils.call_recording import LET_GO
from backend.utils.audio_storage import (
    claim_and_queue_chunks, move_session_audio_to_node, storage_path,
)
from backend.utils.webm_utils import (
    audio_work_deadline, concat_fragmented_media,
)
from backend.utils.answer_recordings import is_answer
from backend.utils.api_keys import get_openai_chat_key
from backend.utils.encryption import decrypt_file_to_temp, encrypt_content
from backend.utils.cost import calculate_audio_cost_microdollars
from backend.utils.error_privacy import TRANSCRIPTION_FAILED_TEXT
from backend.utils.recording_ai_usage import (
    NOT_TRANSCRIBED_TEXT, is_not_transcribed_error, kept_from_ai,
    mark_chunks_not_transcribed, node_may_transcribe, not_transcribed_note,
)
from backend.utils.recording_device import SessionBusy
from backend.utils.recording_files import (
    audio_files, header_start, headers, joined_name, parts, piece_name,
)
from backend.utils.recording_finish import (
    QUEUED_AGAIN, Look, Wait, bounds,
)
from backend.utils import voice_timing

logger = get_task_logger(__name__)

# #187: a recording longer than Anthropic's 5-min cache TTL means any prior
# turn's prompt cache has lapsed *during* this recording (no LLM calls run
# while recording), so the prefix is cold at generation — warm it. Tied to
# the provider TTL; tune together.
PREWARM_ONGOING_MIN_SECONDS = 300

# How often finalize_draft_streaming checks whether the last chunks are
# transcribed. The voice reply can't start before that wait ends.
# INTRODUCED CONSTANT (#371): it was 2 s, which cost ~1 s per voice turn
# on average (measured 0.5-1.7 s); one status query per poll is cheap.
FINALIZE_POLL_SECS = 0.25
# INTRODUCED HEURISTIC (A.249): what is a moment away is waited for in
# place, up to this long, by the first run only: the text of a minute of
# speech is there by then (four minutes took 16 s, #371). After that each run
# of the finalize looks once, ends, and is queued again
# (recording_finish.next_look_in).
WAIT_IN_PLACE_SECS = 5
# INTRODUCED HEURISTIC: how long after a run that raised the next one starts
# (a database that restarts is back by then).
FINALIZE_RETRY_SECS = 10

# Toast text when a Voice recording finishes after the user hit the monthly
# spend cap (#341): the entry is saved, the reply is skipped.
VOICE_REPLY_SKIPPED_SPEND_CAP = (
    "Your recording is saved. Loore didn't reply because you've reached "
    "your monthly usage limit, which resets at the start of next month."
)
# The same for a ceiling only the first payment lifts (#438: the trial's,
# an alpha tester's free month's), which does not reset with the month.
VOICE_REPLY_SKIPPED_SPEND_CAP_UNTIL_PAYMENT = (
    "Your recording is saved. Loore didn't reply because you've reached "
    "your usage limit, which lifts with your first payment."
)
# The same when AI usage keeps the recording, or the thread it continues,
# away from AI (streaming init refuses such a recording; this covers a
# setting changed while it was recorded).
VOICE_REPLY_SKIPPED_AI_USAGE = (
    "Your recording is saved. Loore didn't reply because AI usage is set "
    "to None."
)


# The same for a first-letters free period's ceiling (COHORT_V1), which no
# payment lifts.
VOICE_REPLY_SKIPPED_SPEND_CAP_FREE_PERIOD = (
    "Your recording is saved. Loore didn't reply because you've reached "
    "the usage limit of your free period."
)


def voice_reply_skipped_spend_cap(user_id):
    """The capped recording's text for *user_id*'s kind of ceiling."""
    from backend.utils.spend import (
        cap_lifts_with_founder, cap_lifts_with_payment)
    if cap_lifts_with_payment(user_id):
        return VOICE_REPLY_SKIPPED_SPEND_CAP_UNTIL_PAYMENT
    if cap_lifts_with_founder(user_id):
        return VOICE_REPLY_SKIPPED_SPEND_CAP_FREE_PERIOD
    return VOICE_REPLY_SKIPPED_SPEND_CAP


def _ai_replies_allowed(user_id, parent_id=None):
    """The Beta's rules on (#438; payments on, or before the payment
    provider is live): whether the account gets AI replies. True while
    the rules are off, without a query. With *parent_id* (the node
    the turn is recorded under): also in the first reflection of an
    account whose free period has not started (#849); the reply itself
    is asked for again, with its limit, by create_llm_placeholder."""
    from backend.utils.subscriptions import (
        ai_replies_allowed, beta_rules_apply, in_first_reflection)
    if not beta_rules_apply():
        return True
    from backend.models import User
    user = db.session.get(User, user_id)
    return ai_replies_allowed(user) or in_first_reflection(user, parent_id)
# The same when the turn asked for a read-only model: the reply is not
# moved to another model (Peter, 2026-10-02), so there is none.
VOICE_REPLY_SKIPPED_READ_ONLY = (
    "Your recording is saved. Loore didn't reply because {model} is only "
    "for Read. Choose another model for replies."
)
# The same when no chunk of the recording produced text: the entry is kept
# with its audio, whether chunks failed or came back empty.
VOICE_REPLY_SKIPPED_NOT_TRANSCRIBED = (
    "Your recording is saved, but nothing could be transcribed. Loore "
    "didn't reply."
)
VOICE_REPLY_SKIPPED_NO_WORDS = (
    "Loore didn't hear any words in this recording. It's saved with its "
    "audio, without a reply."
)
# No chunk of the recording reached the server: there is no entry.
VOICE_REPLY_SKIPPED_NO_SOUND = (
    "Loore received no sound, so there was nothing to save."
)
# The same when a change the AI proposed in the thread waits for the
# user's approval (Peter, 2026-11-12): streaming init refuses such a
# recording; this covers one that started before the change was proposed
# (another device) or an interrupted recording continued later.
VOICE_REPLY_SKIPPED_APPROVAL = (
    "Your recording is saved. Loore didn't reply because a change to your "
    "data waits for your approval. Approve or reject it, then continue."
)


def _log_transcription_cost(user_id, seconds):
    """A cost row for *seconds* of audio sent to the provider (none for 0)."""
    if seconds <= 0:
        return
    db.session.add(APICostLog(
        user_id=user_id,
        model_id="gpt-4o-transcribe",
        request_type="transcription",
        audio_duration_seconds=seconds,
        cost_microdollars=calculate_audio_cost_microdollars(
            "gpt-4o-transcribe", seconds),
    ))


# INTRODUCED HEURISTIC: how much local audio work (merging, measuring and,
# when that fails, re-encoding) one run of a transcription task may do: 20
# minutes. The time spent waiting for the provider is not counted. Each
# ffmpeg call gets at most the time left as its timeout. A part the run does
# not reach in time is left for a follow-up run of the task, which starts
# with it; a part that cannot be done within a whole budget is kept without
# its text (recording_limits.UNREADABLE). A batch of 20 chunks is merged and
# measured in well under a second.
TASK_AUDIO_BUDGET_SECONDS = 20 * 60
# INTRODUCED HEURISTIC: re-encoding a recording's audio may take at most this
# long per chunk (twice its 15 s); it runs at hundreds of times real time.
REENCODE_SECONDS_PER_CHUNK = 2 * recording_limits.STREAMING_CHUNK_SECONDS

# A part left for a follow-up run (_LocalBudget ran out before it was done).
_LATER = "later"

# INTRODUCED HEURISTIC: follow-up runs one batch may have: 3. A batch holds at
# most BATCH_CHUNKS chunks, at most MAX_CHUNK_AUDIO_SECONDS each (40 minutes
# of audio at the bound, 5 minutes as the apps record); merging and
# measuring that takes seconds even on a slow worker (an hour of Chrome's
# Opus decodes in about 5 s on a laptop), and re-encoding it under a minute,
# so one run of TASK_AUDIO_BUDGET_SECONDS does it many times over. After the
# last follow-up, the parts still left are kept without their text
# (recording_limits.UNREADABLE).
MAX_FOLLOW_UP_RUNS = 3
# INTRODUCED HEURISTIC (A.249): the provider did not answer in time
# (recording_limits.request_timeout; its library asked three times). The parts
# without an answer are sent again after these pauses, in seconds, with no
# process waiting meanwhile; after the last one they are kept without their
# text. That takes 25 to 40 minutes; one process waited 30 for it before.
UNANSWERED_PAUSES = (60, 120, 240, 480)
# The most parts (sub-batches, one per resume) one batch is worked on in:
# its chunks (recording_limits.BATCH_CHUNKS), when every chunk began a
# resume. Parts past it go to the follow-up run.
MAX_PARTS_PER_BATCH = recording_limits.BATCH_CHUNKS


def _now():
    return time.monotonic()


class _LocalBudget:
    """TASK_AUDIO_BUDGET_SECONDS of local audio work for one task run."""

    def __init__(self, seconds=None):
        self.remaining = TASK_AUDIO_BUDGET_SECONDS if seconds is None \
            else seconds
        self.parts_done = 0         # parts this run worked on

    def left(self):
        return self.remaining

    def deadline(self):
        """The time.monotonic() value the budget runs out at, for code
        that takes a deadline (webm_utils.audio_work_deadline)."""
        return time.monotonic() + max(self.remaining, 0)

    @contextmanager
    def spending(self):
        start = _now()
        try:
            yield
        finally:
            self.remaining -= _now() - start

    def ran_out(self):
        return self.remaining <= 0

    def fresh(self):
        """No other part has used this run's budget yet."""
        return self.parts_done == 0


class _Plan:
    """What of a recording's audio goes to the provider (_plan_audio)."""

    def __init__(self, files=(), seconds=0.0, reason=None, folder=None):
        self.files = list(files)    # [(path, the name it is sent as)]
        self.seconds = seconds      # counted: the length bound, the cost
        self.reason = reason        # why nothing is sent (recording_limits,
        #                             or _LATER)
        self.folder = folder        # re-encoded pieces, removed by cleanup

    def cleanup(self):
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None


def _plan_audio(path, name, chunk_count, room, budget):
    """What of the audio at *path* (*chunk_count* chunks of a recording) is
    sent to the provider, and the seconds counted for it (the length bound
    and the cost record).

    Audio that decodes is sent as it is, counted at its decoded length. Its
    decode stops at MAX_CHUNK_AUDIO_SECONDS a chunk: a part that reaches it
    is not re-encoded or sent (recording_limits.INVALID). Audio that cannot
    be decoded is re-encoded on the server
    (utils/audio_processing.split_audio_for_transcription: decoded,
    re-timed from its samples, cut at MAX_CHUNK_AUDIO_SECONDS
    a chunk, in MP3 pieces); the pieces are sent, counted at their decoded
    length, at least STREAMING_CHUNK_SECONDS a chunk. Nothing is sent when
    the recording has had MAX_TRANSCRIBED_SECONDS transcribed (*room*: the
    seconds left of them; TOO_LONG; audio that begins before is sent whole),
    or when even the re-encode fails (UNREADABLE). The audio stays with the
    recording either way.

    The work comes out of *budget* (_LocalBudget): each ffmpeg call's
    timeout is at most the time left, the re-encode's at most
    REENCODE_SECONDS_PER_CHUNK a chunk. When the budget runs out first, the
    reason is _LATER: the caller leaves the part for a follow-up run, or,
    when no other part used this run's budget, keeps it as UNREADABLE."""
    floor = chunk_count * recording_limits.STREAMING_CHUNK_SECONDS
    most = chunk_count * recording_limits.MAX_CHUNK_AUDIO_SECONDS
    if budget.ran_out():
        return _Plan(seconds=floor, reason=_LATER)
    with budget.spending():
        seconds = decoded_audio_seconds(
            path, timeout_seconds=min(decode_timeout_seconds(path),
                                      budget.left()),
            logger=logger, stop_after=most)
    if seconds == math.inf:
        return _Plan(seconds=most, reason=recording_limits.INVALID)
    if seconds is not None:
        if room <= 0:
            return _Plan(seconds=seconds, reason=recording_limits.TOO_LONG)
        return _Plan(files=[(path, name)], seconds=seconds)
    if budget.ran_out():
        return _Plan(seconds=floor, reason=_LATER)
    if room <= 0:
        return _Plan(seconds=floor, reason=recording_limits.TOO_LONG)
    timeout = min(budget.left(), chunk_count * REENCODE_SECONDS_PER_CHUNK)
    with budget.spending():
        pieces, cut = split_audio_for_transcription(
            path, CHUNK_DURATION_SEC, most, timeout_seconds=timeout,
            logger=logger, deadline=time.monotonic() + timeout)
    plan = _Plan(files=[(piece, "audio.mp3") for piece, _ in pieces],
                 seconds=max(sum(s for _, s in pieces), floor),
                 folder=os.path.dirname(pieces[0][0]) if pieces else None)
    if not pieces:
        plan.reason = (_LATER if budget.ran_out()
                       else recording_limits.UNREADABLE)
    elif cut:
        plan.reason = recording_limits.INVALID
    if plan.reason:
        plan.cleanup()
        plan.files = []
    return plan


def _settled_reason(plan_reason, budget):
    """The reason a part is kept without its text, or _LATER when a
    follow-up run takes it: a part that ran out of a budget no other part
    used cannot be done in any run (UNREADABLE)."""
    if plan_reason == _LATER and budget.fresh():
        return recording_limits.UNREADABLE
    return plan_reason


def _queue_follow_up(session_id, chunk_indices, follow_up):
    """Follow-up run number *follow_up* of transcribe_chunk_batch, for the
    parts this run left (_LATER); its task id."""
    task = transcribe_chunk_batch.delay(session_id=session_id,
                                        chunk_indices=list(chunk_indices),
                                        follow_up=follow_up)
    return task.id


def _ask_again_later(session_id, chunk_indices, follow_up, unanswered):
    """Another run for parts the provider did not answer, after the pause
    number *unanswered* (UNANSWERED_PAUSES); its task id."""
    task = transcribe_chunk_batch.apply_async(
        kwargs={"session_id": session_id,
                "chunk_indices": list(chunk_indices),
                "follow_up": follow_up, "unanswered": unanswered + 1},
        countdown=UNANSWERED_PAUSES[unanswered])
    return task.id


def queue_batches(session_id, stored_chunks):
    """Queue *stored_chunks* (rows read as 'stored', in index order) for
    transcription in batches of at most recording_limits.BATCH_CHUNKS,
    each chunk claimed ('stored' to 'processing') before it is queued, as
    the chunk route and /transcribe-remaining do
    (utils/audio_storage.claim_and_queue_chunks): a chunk one of them
    queued meanwhile is not queued again. Commits. Returns the task ids."""
    return claim_and_queue_chunks(session_id, stored_chunks,
                                  transcribe_chunk_batch)


def _note_measured(chunk_records, seconds):
    """Chunks about to be sent, or kept without their text past two hours:
    the part's measured seconds on the first, 0 on the others
    (NodeTranscriptChunk.pending_seconds), committed at once, so a start
    meanwhile counts them as measured
    (utils/recording_limits.pending_audio_seconds, length_refusal)."""
    records = sorted((c for c in chunk_records if c is not None),
                     key=lambda c: c.chunk_index)
    for n, record in enumerate(records):
        record.pending_seconds = seconds if n == 0 else 0.0
    db.session.commit()


def _transcribe_files(client, files, seconds):
    """The provider's text for *files* ([(path, name)], *seconds* of audio in
    all), joined."""
    texts = []
    for path, name in files:
        with open(path, "rb") as audio_file:
            resp = client.audio.transcriptions.create(
                model="gpt-4o-transcribe",
                file=(name, audio_file),
                response_format="text",
                timeout=recording_limits.request_timeout(seconds)
            )
        if hasattr(resp, "text"):
            texts.append(resp.text)
        elif isinstance(resp, dict):
            texts.append(resp.get("text") or resp.get("transcript") or "")
        else:
            texts.append(str(resp))
    if len(texts) == 1:
        return texts[0]
    return "\n\n".join(t.strip() for t in texts if t and t.strip())


def _voice_approval_skip(user_id, parent_id):
    """VOICE_REPLY_SKIPPED_APPROVAL when a call of the user's waits in the
    thread the recording continues (tool_approvals.waiting_in_thread; not one
    that came after its start), else None."""
    if not user_id or not parent_id:
        return None
    from backend.utils.tool_approvals import waiting_in_thread
    if waiting_in_thread(user_id, Node.query.get(parent_id), going_on=True):
        return VOICE_REPLY_SKIPPED_APPROVAL
    return None


def _reads_only_thread(user_id, parent_id):
    """The turn answers in a shared thread where Loore reads only the
    thread (Circles): its request carries no prompt, so none is warmed."""
    from backend.utils.circles import reads_only_thread, reply_thread_entry
    return parent_id is not None and reads_only_thread(
        reply_thread_entry(db.session.get(Node, parent_id), user_id))


def _voice_reply_refusal(user_id, parent_id, draft):
    """Why a finished Voice recording gets no reply (an AIUsageRefused),
    or None: the rule streaming init applied when it started
    (llm_nodes.voice_turn_refusal), asked again now that it has ended."""
    from backend.models import User
    from backend.utils.llm_nodes import voice_turn_refusal
    user = User.query.get(user_id)
    if user is None:
        return None
    parent = Node.query.get(parent_id) if parent_id else None
    return voice_turn_refusal(user, parent,
                              _voice_entry_ai_usage(draft, parent, user))


def _voice_entry_ai_usage(draft, parent, user):
    """The ai_usage of the entry a finished Voice recording becomes: the
    recording's own, or when it continues a thread (*parent*) the thread's,
    looking through a read (#362), and never more open than one chosen for
    the recording (draft_settings.voice_turn_ai_usage)."""
    if parent is None:
        return draft.ai_usage or "none"
    from backend.utils.draft_settings import voice_turn_ai_usage
    from backend.utils.llm_nodes import reply_ai_usage
    return voice_turn_ai_usage(draft, reply_ai_usage(parent, user) or "none")


def _voice_thread_too_long(user_id, parent_id, model):
    """True when the thread a Voice recording continues is already too
    long for another reply (#648): the reply will be skipped, so no
    cache pre-warm is paid for it. A fresh thread never is."""
    if not parent_id:
        return False
    from backend.utils.thread_size import thread_length_refusal
    try:
        parent = Node.query.get(parent_id)
        return (parent is not None
                and thread_length_refusal(parent, user_id, model) is not None)
    except Exception:
        # Only the warm depends on it: the reply's own check still runs.
        db.session.rollback()
        logger.warning("Thread length check for the pre-warm failed",
                       exc_info=True)
        return False


def _find_thread_system_node(parent_id):
    """Walk up from *parent_id* to the thread's system node — the ancestor
    carrying the 'prompt' artifact (created at thread start). Returns the
    Node or None. Mirrors the node-chain walk + system-node lookup in
    generate_llm_response."""
    current = Node.query.get(parent_id)
    while current is not None:
        if current.deleted_at is None and current.has_artifact("prompt"):
            return current
        current = current.parent
    return None


class StreamingTranscriptionTask(Task):
    """Custom task class with error handling for chunk transcription."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        node_id = kwargs.get('node_id') or (args[0] if args else None)
        chunk_index = kwargs.get('chunk_index') or (args[1] if len(args) > 1 else None)

        if node_id is not None and chunk_index is not None:
            with flask_app.app_context():
                chunk = NodeTranscriptChunk.query.filter_by(
                    node_id=node_id,
                    chunk_index=chunk_index
                ).first()

                if chunk:
                    chunk.status = 'failed'
                    chunk.error = TRANSCRIPTION_FAILED_TEXT
                    chunk.completed_at = datetime.utcnow()
                    db.session.commit()
                    logger.error(f"Chunk transcription failed for node {node_id}, chunk {chunk_index}: {exc}")


@celery.task(base=StreamingTranscriptionTask, bind=True)
def transcribe_chunk(self, node_id: int, chunk_index: int, chunk_path: str):
    """
    Transcribe a single audio chunk.

    This task is designed to be fast and lightweight - it only transcribes
    a single 5-minute chunk, which should complete quickly without OOM issues.

    Args:
        node_id: Database ID of the node
        chunk_index: Zero-based index of the chunk
        chunk_path: Absolute path to the audio chunk file
    """
    logger.info(f"Starting chunk transcription for node {node_id}, chunk {chunk_index}")

    with flask_app.app_context():
        # Get the transcript chunk record
        chunk_record = NodeTranscriptChunk.query.filter_by(
            node_id=node_id,
            chunk_index=chunk_index
        ).first()

        if not chunk_record:
            raise ValueError(f"Chunk record not found for node {node_id}, chunk {chunk_index}")

        # No AI means no AI (#665): the entry may have been set to None
        # since the chunk was queued. Kept, not sent to the provider.
        node = Node.query.get(node_id)
        if node is not None and not node_may_transcribe(node):
            mark_chunks_not_transcribed([chunk_record])
            db.session.commit()
            logger.info(f"Node {node_id} chunk {chunk_index}: not "
                        f"transcribed, AI usage is None")
            return {'node_id': node_id, 'chunk_index': chunk_index,
                    'status': 'not_transcribed'}

        # Update status to processing
        chunk_record.status = 'processing'
        db.session.commit()

        try:
            # Get OpenAI API key (always use CHAT key for audio operations)
            api_key = get_openai_chat_key(flask_app.config)
            if not api_key:
                raise ValueError("OpenAI API key not configured (set OPENAI_API_KEY_CHAT or OPENAI_API_KEY)")

            client = OpenAI(api_key=api_key)
            file_path = pathlib.Path(chunk_path)

            # Check for encrypted version (.enc) if plain file doesn't exist
            temp_decrypted = None
            if not file_path.exists() and pathlib.Path(chunk_path + '.enc').exists():
                logger.info(f"Found encrypted chunk, decrypting: {chunk_path}.enc")
                temp_decrypted = decrypt_file_to_temp(chunk_path + '.enc')
                file_path = pathlib.Path(temp_decrypted)
            elif file_path.suffix == '.enc':
                # Path was passed with .enc extension directly
                logger.info(f"Decrypting encrypted chunk: {chunk_path}")
                temp_decrypted = decrypt_file_to_temp(chunk_path)
                file_path = pathlib.Path(temp_decrypted)
            elif not file_path.exists():
                raise FileNotFoundError(f"Audio chunk file not found: {chunk_path}")

            # Compress if needed (webm -> mp3 for better compatibility)
            processed_path = compress_audio_if_needed(file_path, logger)

            # What is sent and counted (the length bound, the cost):
            # utils/recording_limits, _plan_audio.
            budget = _LocalBudget()
            plan = _plan_audio(
                processed_path, processed_path.name, 1,
                recording_limits.MAX_TRANSCRIBED_SECONDS
                - recording_limits.transcribed_seconds(node_id=node_id),
                budget)
            chunk_duration_sec = plan.seconds

            try:
                if plan.reason:
                    # Kept without its text (utils/recording_limits).
                    recording_limits.mark_untranscribed(
                        [chunk_record], _settled_reason(plan.reason, budget))
                    db.session.commit()
                    logger.info(f"Node {node_id} chunk {chunk_index}: not "
                                f"transcribed ({plan.reason})")
                    return {'node_id': node_id, 'chunk_index': chunk_index,
                            'status': 'not_transcribed'}

                _note_measured([chunk_record], plan.seconds)
                # Transcribe the chunk
                transcript = _transcribe_files(client, plan.files,
                                               plan.seconds)

            finally:
                plan.cleanup()
                # Clean up compressed file if different from original
                if processed_path != file_path:
                    try:
                        os.unlink(processed_path)
                    except Exception as e:
                        logger.warning(f"Failed to delete compressed file: {e}")
                # Clean up temp decrypted file
                if temp_decrypted:
                    try:
                        os.unlink(temp_decrypted)
                    except Exception as e:
                        logger.warning(f"Failed to delete temp decrypted file: {e}")

            # Update chunk record with transcript
            chunk_record.set_text(transcript)
            chunk_record.status = 'completed'
            chunk_record.completed_at = datetime.utcnow()
            chunk_record.audio_seconds = chunk_duration_sec

            # Log transcription cost
            node = Node.query.get(node_id)
            if node and chunk_duration_sec > 0:
                transcription_cost = calculate_audio_cost_microdollars(
                    "gpt-4o-transcribe", chunk_duration_sec
                )
                cost_log = APICostLog(
                    user_id=node.user_id,
                    model_id="gpt-4o-transcribe",
                    request_type="transcription",
                    audio_duration_seconds=chunk_duration_sec,
                    cost_microdollars=transcription_cost,
                )
                db.session.add(cost_log)
            db.session.commit()

            # Update node's completed chunk count
            if node:
                completed_count = NodeTranscriptChunk.query.filter_by(
                    node_id=node_id,
                    status='completed'
                ).count()
                node.streaming_completed_chunks = completed_count
                db.session.commit()

            logger.info(
                f"Chunk transcription successful for node {node_id}, chunk {chunk_index}: "
                f"{len(transcript)} characters"
            )

            return {
                'node_id': node_id,
                'chunk_index': chunk_index,
                'status': 'completed',
                'transcript_length': len(transcript)
            }

        except Exception as e:
            logger.error(f"Chunk transcription error for node {node_id}, chunk {chunk_index}: {e}", exc_info=True)
            chunk_record.status = 'failed'
            chunk_record.error = TRANSCRIPTION_FAILED_TEXT
            chunk_record.completed_at = datetime.utcnow()
            db.session.commit()
            raise


class FinalizationTask(Task):
    """Custom task class with error handling for finalization."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        node_id = kwargs.get('node_id') or (args[0] if args else None)

        if node_id:
            with flask_app.app_context():
                node = Node.query.get(node_id)
                if node:
                    node.transcription_status = 'failed'
                    node.transcription_error = TRANSCRIPTION_FAILED_TEXT
                    node.transcription_completed_at = datetime.utcnow()
                    db.session.commit()
                    logger.error(f"Streaming finalization failed for node {node_id}: {exc}")


@celery.task(base=FinalizationTask, bind=True)
def finalize_streaming(self, node_id: int, session_id: str, total_chunks: int):
    """
    Finalize streaming transcription by assembling all chunks.

    Waits for all chunks to complete, then assembles them into the final
    node content. Also handles cleanup of temporary chunk files.

    Args:
        node_id: Database ID of the node
        session_id: Streaming session ID
        total_chunks: Total number of chunks expected
    """
    logger.info(f"Finalizing streaming transcription for node {node_id}, {total_chunks} chunks")

    with flask_app.app_context():
        node = Node.query.get(node_id)
        if not node:
            raise ValueError(f"Node {node_id} not found")

        # Wait for all chunks to complete (with timeout)
        import time
        max_wait_seconds = 600  # 10 minutes max wait
        poll_interval = 2  # seconds
        elapsed = 0

        while elapsed < max_wait_seconds:
            # Check chunk statuses
            chunks = NodeTranscriptChunk.query.filter_by(node_id=node_id).all()
            completed = [c for c in chunks if c.status == 'completed']
            failed = [c for c in chunks if c.status == 'failed']
            pending = [c for c in chunks if c.status in ['pending', 'processing']]

            logger.info(
                f"Node {node_id}: {len(completed)} completed, "
                f"{len(failed)} failed, {len(pending)} pending of {total_chunks}"
            )

            # All chunks processed (either completed or failed)
            if len(completed) + len(failed) >= total_chunks:
                break

            time.sleep(poll_interval)
            elapsed += poll_interval

            # Refresh the session to get updated data
            db.session.expire_all()

        # Get final chunk status
        chunks = NodeTranscriptChunk.query.filter_by(node_id=node_id).order_by(
            NodeTranscriptChunk.chunk_index
        ).all()

        completed_chunks = [c for c in chunks if c.status == 'completed']
        failed_chunks = [c for c in chunks if c.status == 'failed']

        # Assemble transcript from completed chunks
        transcripts = []
        for chunk in sorted(completed_chunks, key=lambda c: c.chunk_index):
            chunk_text = chunk.get_text()
            if chunk_text:
                transcripts.append(chunk_text)

        full_transcript = "\n\n".join(transcripts)

        # Chunks kept without their text because the entry was set to None
        # while it was recorded (#665): the note says so, and the audio is
        # kept with the entry below instead of being deleted.
        has_text = bool(full_transcript.strip())
        kept_note = not_transcribed_note(failed_chunks, has_text)
        keep_audio = any(is_not_transcribed_error(c.error)
                         for c in failed_chunks)
        if kept_note and not has_text:
            body = kept_note
        elif failed_chunks:
            failed_indices = [c.chunk_index for c in failed_chunks]
            note = (kept_note or
                    f"*Note: Chunks {failed_indices} failed to transcribe*")
            body = f"{note}\n\n{full_transcript}"
        else:
            body = full_transcript

        # Format final content - only add title for top-level nodes
        if node.parent_id is None:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            final_content = f"# {timestamp} Voice note\n\n{body}"
        else:
            final_content = body

        # Update node
        from backend.utils.tokens import approximate_token_count
        node.set_content(final_content)
        node.token_count = approximate_token_count(final_content)
        # Per-node cap: very long recordings (~2h+ of speech) can exceed
        # it; split into a serial chain (audio stays on this head node).
        from backend.utils.node_split import split_node_into_chain
        split_node_into_chain(node)
        if kept_note and not has_text:
            node.transcription_status = 'failed'
            node.transcription_error = NOT_TRANSCRIBED_TEXT
        else:
            node.transcription_status = 'completed'
        node.transcription_completed_at = datetime.utcnow()
        node.transcription_progress = 100
        db.session.commit()

        # Clean up streaming chunk files
        audio_storage_root = pathlib.Path(
            os.environ.get("AUDIO_STORAGE_PATH", "data/audio")
        ).resolve()
        chunk_dir = storage_path(
            audio_storage_root, "streaming", node.user_id, session_id)

        if keep_audio and chunk_dir.exists():
            # Where the entry's audio is played from (GET audio-chunks).
            from backend.utils.audio_storage import (
                move_draft_audio_to_node_dir,
            )
            move_draft_audio_to_node_dir(
                chunk_dir,
                storage_path(audio_storage_root, "nodes", node.user_id,
                             node.id),
                logger)
        elif chunk_dir.exists():
            try:
                shutil.rmtree(chunk_dir)
                logger.info(f"Cleaned up streaming chunks for session {session_id}")
            except Exception as e:
                logger.warning(f"Failed to clean up chunk directory: {e}")

        logger.info(
            f"Streaming transcription finalized for node {node_id}: "
            f"{len(completed_chunks)} chunks, {len(full_transcript)} characters"
        )

        return {
            'node_id': node_id,
            'status': 'completed',
            'completed_chunks': len(completed_chunks),
            'failed_chunks': len(failed_chunks),
            'transcript_length': len(full_transcript)
        }


# =============================================================================
# Draft-based Streaming Transcription Tasks
# =============================================================================

class DraftStreamingTranscriptionTask(Task):
    """Custom task class with error handling for draft chunk transcription."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        session_id = kwargs.get('session_id') or (args[0] if args else None)
        chunk_index = kwargs.get('chunk_index') or (args[1] if len(args) > 1 else None)

        if session_id is not None and chunk_index is not None:
            with flask_app.app_context():
                chunk = NodeTranscriptChunk.query.filter_by(
                    session_id=session_id,
                    chunk_index=chunk_index
                ).first()

                if chunk:
                    chunk.status = 'failed'
                    chunk.error = TRANSCRIPTION_FAILED_TEXT
                    chunk.completed_at = datetime.utcnow()
                    db.session.commit()
                    logger.error(f"Draft chunk transcription failed for session {session_id}, chunk {chunk_index}: {exc}")


@celery.task(base=DraftStreamingTranscriptionTask, bind=True)
def transcribe_draft_chunk(self, session_id: str, chunk_index: int, chunk_path: str):
    """
    Transcribe a single audio chunk for draft-based streaming.

    This task transcribes a chunk and immediately appends the text to the
    Draft's content, enabling real-time transcript updates.

    Args:
        session_id: UUID of the streaming session
        chunk_index: Zero-based index of the chunk
        chunk_path: Absolute path to the audio chunk file
    """
    logger.info(f"Starting draft chunk transcription for session {session_id}, chunk {chunk_index}")

    with flask_app.app_context():
        # Get the transcript chunk record
        chunk_record = NodeTranscriptChunk.query.filter_by(
            session_id=session_id,
            chunk_index=chunk_index
        ).first()

        if not chunk_record:
            raise ValueError(f"Chunk record not found for session {session_id}, chunk {chunk_index}")

        # As in transcribe_chunk_batch.
        draft = Draft.query.filter_by(session_id=session_id).first()
        kept = draft is not None and kept_from_ai(draft, [chunk_record])
        if kept:
            db.session.commit()
            return {'session_id': session_id, 'chunk_index': chunk_index,
                    'status': kept}

        # Update status to processing
        chunk_record.status = 'processing'
        db.session.commit()

        try:
            # Get OpenAI API key (always use CHAT key for audio operations)
            api_key = get_openai_chat_key(flask_app.config)
            if not api_key:
                raise ValueError("OpenAI API key not configured (set OPENAI_API_KEY_CHAT or OPENAI_API_KEY)")

            client = OpenAI(api_key=api_key)
            file_path = pathlib.Path(chunk_path)

            # Check for encrypted version (.enc) if plain file doesn't exist
            temp_decrypted = None
            if not file_path.exists() and pathlib.Path(chunk_path + '.enc').exists():
                logger.info(f"Found encrypted chunk, decrypting: {chunk_path}.enc")
                temp_decrypted = decrypt_file_to_temp(chunk_path + '.enc')
                file_path = pathlib.Path(temp_decrypted)
            elif file_path.suffix == '.enc':
                # Path was passed with .enc extension directly
                logger.info(f"Decrypting encrypted chunk: {chunk_path}")
                temp_decrypted = decrypt_file_to_temp(chunk_path)
                file_path = pathlib.Path(temp_decrypted)
            elif not file_path.exists():
                raise FileNotFoundError(f"Audio chunk file not found: {chunk_path}")

            # Compress if needed (webm -> mp3 for better compatibility)
            processed_path = compress_audio_if_needed(file_path, logger)

            # What is sent and counted (the length bound, the cost):
            # utils/recording_limits, _plan_audio.
            budget = _LocalBudget()
            plan = _plan_audio(
                processed_path, processed_path.name, 1,
                recording_limits.MAX_TRANSCRIBED_SECONDS
                - recording_limits.transcribed_seconds(session_id=session_id),
                budget)
            draft_chunk_duration_sec = plan.seconds

            try:
                if plan.reason:
                    # Kept without its text (utils/recording_limits).
                    recording_limits.mark_untranscribed(
                        [chunk_record], _settled_reason(plan.reason, budget))
                    db.session.commit()
                    return {'session_id': session_id,
                            'chunk_index': chunk_index,
                            'status': 'not_transcribed'}

                _note_measured([chunk_record], plan.seconds)
                # Transcribe the chunk
                transcript = _transcribe_files(client, plan.files,
                                               plan.seconds)

            finally:
                plan.cleanup()
                # Clean up compressed file if different from original
                if processed_path != file_path:
                    try:
                        os.unlink(processed_path)
                    except Exception as e:
                        logger.warning(f"Failed to delete compressed file: {e}")
                # Clean up temp decrypted file
                if temp_decrypted:
                    try:
                        os.unlink(temp_decrypted)
                    except Exception as e:
                        logger.warning(f"Failed to delete temp decrypted file: {e}")

            # Update chunk record with transcript
            chunk_record.set_text(transcript)
            chunk_record.status = 'completed'
            chunk_record.completed_at = datetime.utcnow()
            chunk_record.audio_seconds = draft_chunk_duration_sec

            # Log transcription cost
            draft = Draft.query.filter_by(session_id=session_id).first()
            if draft and draft_chunk_duration_sec > 0:
                transcription_cost = calculate_audio_cost_microdollars(
                    "gpt-4o-transcribe", draft_chunk_duration_sec
                )
                cost_log = APICostLog(
                    user_id=draft.user_id,
                    model_id="gpt-4o-transcribe",
                    request_type="transcription",
                    audio_duration_seconds=draft_chunk_duration_sec,
                    cost_microdollars=transcription_cost,
                )
                db.session.add(cost_log)
            db.session.commit()

            # Update draft content with the new chunk
            # We append to content in order, but need to handle out-of-order completion
            if not draft:
                draft = Draft.query.filter_by(session_id=session_id).first()
            if draft:
                # Get all completed chunks in order
                completed_chunks = NodeTranscriptChunk.query.filter_by(
                    session_id=session_id,
                    status='completed'
                ).order_by(NodeTranscriptChunk.chunk_index).all()

                # Reassemble content from all completed chunks
                transcripts = [c.get_text() for c in completed_chunks if c.get_text()]
                draft_forms.put_transcript(draft, "\n\n".join(transcripts))
                draft.streaming_completed_chunks = len(completed_chunks)
                db.session.commit()

            logger.info(
                f"Draft chunk transcription successful for session {session_id}, chunk {chunk_index}: "
                f"{len(transcript)} characters"
            )

            return {
                'session_id': session_id,
                'chunk_index': chunk_index,
                'status': 'completed',
                'transcript_length': len(transcript)
            }

        except Exception as e:
            logger.error(f"Draft chunk transcription error for session {session_id}, chunk {chunk_index}: {e}", exc_info=True)
            chunk_record.status = 'failed'
            chunk_record.error = TRANSCRIPTION_FAILED_TEXT
            chunk_record.completed_at = datetime.utcnow()
            db.session.commit()
            raise


def _still_to_do(draft, chunk_indices):
    """Those of a batch's chunks that it has to turn into text; not the ones
    another run of them has done. Where that run failed, this one tries
    again, and the finalize waits for it. Once the recording is closed its
    text says that they have no words, so they are left as they are: words
    that come now would stand nowhere."""
    batch = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == draft.session_id,
        NodeTranscriptChunk.chunk_index.in_(chunk_indices))
    failed = batch.filter(NodeTranscriptChunk.status == 'failed')
    done = 'completed',
    if failed.count():
        locked = recording_pieces.locked_draft(draft.id)
        if locked is None or locked.streaming_closed_at is not None:
            done = 'completed', 'failed'
        else:
            failed.update({NodeTranscriptChunk.status: 'processing'},
                          synchronize_session=False)
        db.session.commit()
    left_out = {row.chunk_index for row in batch.filter(
        NodeTranscriptChunk.status.in_(done))}
    return [i for i in chunk_indices if i not in left_out]


def _known_header(draft, number):
    """What was written down with the chunk that opened the stream chunk
    *number* belongs to (recording_pieces.header_for), or None."""
    memory = recording_pieces.memory_of(draft.user_id, draft.session_id)
    source = draft.session_id
    if (memory is not None and memory.recovered_from is not None
            and recording_pieces.stretch_of(number) < memory.own_from):
        source = memory.recovered_from
    return recording_pieces.header_for(draft.user_id, source, number)


def _header_written_down(draft, number, chunk_dir):
    """The header of the stream chunk *number* belongs to, from what was
    written down with the chunk that opened it, as a temp file; None when
    none was. Needed when that chunk lies in another recording: in the first
    one, or in a recording of its own."""
    known = _known_header(draft, number)
    if known is None:
        return None
    _start, content, ext = known
    path = chunk_dir / f"upload-{uuid.uuid4().hex}{ext}"
    path.write_bytes(content)
    if not ext.endswith('.enc'):
        return str(path)
    try:
        return decrypt_file_to_temp(str(path))
    finally:
        path.unlink(missing_ok=True)


def _copy_of(path):
    """A stored merged file as a temp file, decrypted."""
    if path.name.endswith('.enc'):
        return decrypt_file_to_temp(str(path))
    handle, copy = tempfile.mkstemp(suffix=path.suffix)
    os.close(handle)
    shutil.copyfile(path, copy)
    return copy


def _reassemble_content(session_id):
    """Put the text of all transcribed chunks into the draft, in their
    order. Batches of one recording may end at the same time: the text is
    written only if no other batch has finished since it was read, so the
    later one never leaves out the earlier one's words."""
    draft_id = db.session.query(Draft.id).filter_by(
        session_id=session_id).scalar()
    while draft_id is not None:
        rows = NodeTranscriptChunk.query.filter_by(
            session_id=session_id, status='completed').all()
        count = len(rows)
        # Decrypted and encrypted here: nothing that waits on the network
        # while the draft's row is locked (recording_device.lock_writer_key).
        content = encrypt_content(recording_pieces.text_of(rows))
        db.session.commit()
        try:
            draft = recording_pieces.locked_draft(draft_id)
        except SessionBusy:
            # The text is on the chunks; whoever completes the recording
            # puts it together from them.
            logger.warning(f"Session {session_id}: draft busy, its content "
                           "is written with the next batch")
            return
        if draft is None:
            db.session.rollback()
            return
        if NodeTranscriptChunk.query.filter_by(
                session_id=session_id, status='completed').count() == count:
            if draft.streaming_closed_at is None:
                draft_forms.put_transcript(draft, encrypted=content)
                draft.streaming_completed_chunks = count
            db.session.commit()
            return
        db.session.rollback()
        db.session.expire_all()


class BatchTranscriptionTask(Task):
    """Custom task class with error handling for batch chunk transcription."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        session_id = kwargs.get('session_id') or (args[0] if args else None)
        chunk_indices = kwargs.get('chunk_indices') or (args[1] if len(args) > 1 else None)

        if session_id and chunk_indices:
            with flask_app.app_context():
                # A chunk another run already turned into text keeps it,
                # as in the task's own except block.
                NodeTranscriptChunk.query.filter(
                    NodeTranscriptChunk.session_id == session_id,
                    NodeTranscriptChunk.chunk_index.in_(chunk_indices),
                    NodeTranscriptChunk.status != 'completed',
                ).update({
                    'status': 'failed',
                    'error': TRANSCRIPTION_FAILED_TEXT,
                    'completed_at': datetime.utcnow()
                }, synchronize_session='fetch')
                db.session.commit()
                # Warning, not error: the task's except block already
                # reported this exception to Sentry at error level, so an
                # error here would raise a second Sentry issue for the same
                # incident. Failures that skip the except block (raised
                # before its try) still reach Sentry once via the Celery
                # integration's task-failure capture.
                logger.warning(
                    f"Batch transcription failed for session {session_id}, "
                    f"chunks {chunk_indices}: {exc}"
                )


@celery.task(base=BatchTranscriptionTask, bind=True)
def transcribe_chunk_batch(self, session_id: str, chunk_indices: list,
                           follow_up: int = 0, unanswered: int = 0):
    """
    Transcribe a batch of audio chunks by merging them and sending to
    OpenAI's gpt-4o-transcribe.

    *follow_up*: 0 for the batch's first run; a run whose local audio
    budget runs out leaves the parts it did not reach to run follow_up + 1,
    up to MAX_FOLLOW_UP_RUNS.
    *unanswered*: how often the provider did not answer before this run
    (UNANSWERED_PAUSES).

    Instead of transcribing each 15s chunk individually, this task:
    1. Decrypts all chunk files in the batch
    2. Merges MediaRecorder fragments into one valid file (WebM or fMP4) per
       part: chunks of one stream with nothing missing in between
       (utils/recording_files.parts)
    3. Sends merged audio to gpt-4o-transcribe
    4. Stores each part's transcript on its first chunk, so a chunk that
       comes later has its own place in the text (#769), and marks all
       chunks as completed
    5. Reassembles draft.content from all completed chunks
    6. Encrypts the merged audio and deletes individual chunk files

    A run whose chunks were queued twice (the finalize queues again what a
    restarted worker lost) leaves out the ones that are done (_still_to_do),
    and takes a part's merged file when the run before it got that far.
    """
    logger.info(
        f"Starting batch transcription for session {session_id}, "
        f"chunks {chunk_indices}"
    )

    with flask_app.app_context():
        audio_storage_root = pathlib.Path(
            os.environ.get("AUDIO_STORAGE_PATH", "data/audio")
        ).resolve()

        draft = Draft.query.filter_by(session_id=session_id).first()
        if not draft:
            # The session was discarded/cleaned up before this batch ran
            # (DELETE /streaming/<id>/discard). Nothing left to transcribe —
            # return quietly instead of raising, which would trip on_failure
            # and surface a spurious "Batch transcription failed" alert.
            logger.info(
                f"Draft not found for session {session_id} "
                f"(likely discarded); skipping batch transcription."
            )
            return {
                'session_id': session_id,
                'chunk_indices': chunk_indices,
                'status': 'draft_deleted',
            }

        chunk_indices = _still_to_do(draft, chunk_indices)
        if not chunk_indices:
            return {
                'session_id': session_id,
                'chunk_indices': [],
                'status': 'completed_before',
            }

        # Asked here, right before the provider call, whatever held when the
        # batch was queued: AI may not have the audio (#665), or the
        # recording waits for the person (its entry was set to None or
        # deleted, or the recording discarded, meanwhile).
        kept = kept_from_ai(draft, NodeTranscriptChunk.query.filter(
            NodeTranscriptChunk.session_id == session_id,
            NodeTranscriptChunk.chunk_index.in_(chunk_indices),
        ).all())
        if kept:
            db.session.commit()
            logger.info(f"Session {session_id}: chunks {chunk_indices} not "
                        f"transcribed: {kept}")
            return {
                'session_id': session_id,
                'chunk_indices': chunk_indices,
                'status': kept,
            }

        # Family-only mime drives the on-disk extension. Defensive None
        # handling in case a row was inserted before the default backfill;
        # falling back to .webm preserves the pre-MP4 behavior.
        ext = (
            ".mp4"
            if (draft.streaming_mime_type or "").startswith("audio/mp4")
            else ".webm"
        )

        chunk_dir = storage_path(
            audio_storage_root, "drafts", draft.user_id, draft.session_id)

        # Collect and decrypt chunk files (keyed by index — sub-batch
        # partitioning below needs per-chunk paths, #124)
        temp_files = []
        paths_by_idx = {}
        merged_by_subbatch = []  # [(sub_indices, merged_path)] (#124)
        # Seconds of audio sent to the provider: the cost record, also when
        # a later sub-batch fails.
        batch_duration_sec = 0.0
        cost_recorded = False
        user_id = draft.user_id

        try:
            # Merged before, by a run that was lost right after: the file
            # is whole and its chunks' files are gone.
            merged_before = {}
            for idx in sorted(chunk_indices):
                chunk_filename = piece_name(idx, ext)
                chunk_path = chunk_dir / chunk_filename
                enc_path = chunk_dir / f"{chunk_filename}.enc"

                if enc_path.exists():
                    temp_path = decrypt_file_to_temp(str(enc_path))
                    temp_files.append(temp_path)
                    paths_by_idx[idx] = temp_path
                elif chunk_path.exists():
                    paths_by_idx[idx] = str(chunk_path)
            without_file = [i for i in chunk_indices if i not in paths_by_idx]
            if without_file:
                asked = set(without_file)
                for audio in audio_files(chunk_dir):
                    covered = range(audio.first, audio.last + 1)
                    if audio.path.name.startswith("batch_") \
                            and asked.issuperset(covered):
                        merged_before[tuple(covered)] = audio.path
                        without_file = [i for i in without_file
                                        if i not in covered]
            if without_file:
                logger.warning(
                    f"Chunk files not found for session {session_id}, "
                    f"indexes {without_file}"
                )

            if not paths_by_idx and not merged_before:
                raise FileNotFoundError(
                    f"No chunk files found for session {session_id}, "
                    f"indices {chunk_indices}"
                )

            # Partition into parts (#124, #769): a resumed recording's
            # chunks come from a fresh MediaRecorder whose stream is not
            # byte-concat-compatible with the chunks before it. The
            # upload route persists `init.{N}{ext}` for every chunk N>0
            # that opens a new stream; those N are split points, as is a
            # chunk that hasn't come. Each part is merged + transcribed
            # independently and has a text of its own — instead of one
            # merged file with a second init mid-stream, which made ffmpeg
            # silently drop everything before it.
            streams = headers(chunk_dir, ext)
            sub_batches = sorted(
                parts(paths_by_idx, streams)
                + [list(covered) for covered in merged_before])
            if len(sub_batches) > 1:
                logger.info(
                    f"Session {session_id}: batch {min(chunk_indices)}-"
                    f"{max(chunk_indices)} has {len(sub_batches)} parts, "
                    f"starting at {[part[0] for part in sub_batches]}"
                )

            def _resolve_init(sub_indices):
                """Init segment for a part, or None.

                A part that begins with chunk 0 needs none (chunk 0
                self-carries the header). Any other takes its stream's: the
                nearest at or before it in the same stretch
                (recording_files.header_start), from the session's folder,
                else as it was written down with the chunk that opened the
                stream (recording_pieces.header_for)."""
                start = sub_indices[0]
                if start == 0:
                    return None
                opened_at = header_start(streams, start)
                if opened_at is not None:
                    path = str(streams[opened_at])
                    if path.endswith('.enc'):
                        path = decrypt_file_to_temp(path)
                        temp_files.append(path)
                    return path
                path = _header_written_down(draft, start, chunk_dir)
                if path is None:
                    logger.warning(
                        f"No init segment found for session {session_id} "
                        f"part starting at chunk {start}; "
                        "concat will likely fail"
                    )
                    return None
                temp_files.append(path)
                return path

            # Merge + transcribe each subsession independently (#124).
            # Binary-append the fragments and remux per sub-batch — see
            # concat_fragmented_media for the rationale. Same code path
            # handles both Matroska/WebM and fMP4.
            api_key = get_openai_chat_key(flask_app.config)
            if not api_key:
                raise ValueError("OpenAI API key not configured")
            client = OpenAI(api_key=api_key)

            # Each part's text and seconds, by its first chunk.
            part_texts = {}
            # Sub-batches whose merged file holds less audio than their
            # chunks: those chunks are kept (renamed, see below).
            short_subbatches = set()
            # Chunks kept without their text, by index: the reason
            # (utils/recording_limits; past the length one recording may
            # have transcribed, or audio that could not be read). Their
            # audio is merged and stored like the rest, only the provider
            # call is left out.
            untranscribed = {}
            # Chunks of the parts left for a follow-up run of this task
            # (TASK_AUDIO_BUDGET_SECONDS, UNANSWERED_PAUSES): kept as they
            # are, still waiting.
            later = []
            no_answer = False
            # Parts that could not be read because the chunk that opened
            # their stream, with its header, hasn't come.
            without_header = []
            budget = _LocalBudget()
            transcribed_before = recording_limits.transcribed_seconds(
                session_id=session_id)
            for part_number, sub_indices in enumerate(sub_batches):
                # This run's local budget is spent, or the batch has more
                # parts than one run works on: the part, and every part
                # after it, waits for the follow-up run.
                if (later or part_number >= MAX_PARTS_PER_BATCH
                        or (budget.ran_out() and not budget.fresh())):
                    later.extend(sub_indices)
                    continue
                merge_report = {}
                init_path = None
                before = merged_before.get(tuple(sub_indices))
                deadline_token = audio_work_deadline.set(budget.deadline())
                try:
                    with budget.spending():
                        if before is not None:
                            merged_path = _copy_of(before)
                        else:
                            init_path = _resolve_init(sub_indices)
                            merged_path = concat_fragmented_media(
                                [paths_by_idx[i] for i in sub_indices],
                                init_segment_path=init_path,
                                output_suffix=ext,
                                report=merge_report,
                            )
                except subprocess.TimeoutExpired:
                    reason = _settled_reason(
                        _LATER if budget.ran_out()
                        else recording_limits.UNREADABLE, budget)
                    budget.parts_done += 1
                    if reason == _LATER:
                        later.extend(sub_indices)
                    else:
                        untranscribed.update(
                            {idx: reason for idx in sub_indices})
                    continue
                except Exception:
                    if (before is not None or init_path is not None
                            or sub_indices[0] == 0):
                        raise
                    # The batch's other parts don't fail with it.
                    without_header.append(sub_indices)
                    budget.parts_done += 1
                    continue
                finally:
                    audio_work_deadline.reset(deadline_token)
                merged_by_subbatch.append((sub_indices, merged_path))
                if merge_report.get('holds_all_audio') is False:
                    short_subbatches.add(sub_indices[0])

                # Compress if needed (no-op for compressed WebM/MP4)
                merge_input_path = pathlib.Path(merged_path)
                processed_path = compress_audio_if_needed(
                    merge_input_path, logger)

                # What is sent to the provider and counted for the length
                # bound and the cost record (_plan_audio). The name carries
                # `ext`, so the API infers the format from it rather than
                # the tempfile's auto-generated suffix.
                plan = _plan_audio(
                    processed_path, f"audio{ext}", len(sub_indices),
                    recording_limits.MAX_TRANSCRIBED_SECONDS
                    - transcribed_before - batch_duration_sec, budget)
                reason = _settled_reason(plan.reason, budget)
                budget.parts_done += 1

                try:
                    if reason in (None, recording_limits.TOO_LONG):
                        _note_measured(
                            NodeTranscriptChunk.query.filter(
                                NodeTranscriptChunk.session_id == session_id,
                                NodeTranscriptChunk.chunk_index.in_(
                                    sub_indices),
                            ).all(), plan.seconds)
                    if reason is None:
                        batch_duration_sec += plan.seconds
                        try:
                            sub_text = _transcribe_files(
                                client, plan.files, plan.seconds)
                        except APITimeoutError:
                            # Counted once, when there is an answer.
                            batch_duration_sec -= plan.seconds
                            no_answer, reason = True, _LATER
                    if reason == _LATER:
                        # Its chunk files stay for the follow-up run.
                        later.extend(sub_indices)
                        merged_by_subbatch.pop()
                        try:
                            os.unlink(merged_path)
                        except OSError:
                            pass
                    elif reason:
                        untranscribed.update(
                            {idx: reason for idx in sub_indices})
                    else:
                        part_texts[sub_indices[0]] = (
                            (sub_text or "").strip(), plan.seconds)
                finally:
                    plan.cleanup()
                    if processed_path != merge_input_path:
                        try:
                            os.unlink(processed_path)
                        except Exception:
                            pass

            # After the last run, the parts still left are kept without
            # their text.
            given_up = []
            if no_answer and unanswered >= len(UNANSWERED_PAUSES):
                logger.error(
                    f"Session {session_id}: no answer from the provider for "
                    f"chunks {later} in {unanswered + 1} runs; kept without "
                    "their text")
                given_up, later, no_answer = later, [], False
            elif (later and not no_answer
                    and follow_up >= MAX_FOLLOW_UP_RUNS):
                logger.warning(
                    f"Session {session_id}: parts {later} not reached in "
                    f"{follow_up + 1} runs; kept without their text")
                untranscribed.update({idx: recording_limits.UNREADABLE
                                      for idx in later})
                later = []

            # Store each part's transcript in its first chunk; mark those
            # chunks as completed, and the ones kept without their text as
            # failed with the reason (the finalize then waits for them no
            # longer and notes them).
            unread = {idx for part in without_header for idx in part}
            for idx in chunk_indices:
                if idx in later or idx in unread:
                    continue
                chunk_record = NodeTranscriptChunk.query.filter_by(
                    session_id=session_id,
                    chunk_index=idx
                ).first()
                if chunk_record and idx in untranscribed:
                    recording_limits.mark_untranscribed(
                        [chunk_record], untranscribed[idx])
                elif chunk_record and (idx in given_up
                                       or idx in without_file):
                    # No answer, or its audio is gone from the disk.
                    chunk_record.status = 'failed'
                    chunk_record.error = TRANSCRIPTION_FAILED_TEXT
                    chunk_record.completed_at = datetime.utcnow()
                elif chunk_record:
                    if idx in part_texts:
                        text, seconds = part_texts[idx]
                        chunk_record.set_text(text)
                        chunk_record.audio_seconds = seconds
                    else:
                        # Other chunks in a part don't carry text —
                        # their audio is merged into the first chunk
                        chunk_record.set_text("")
                    chunk_record.status = 'completed'
                    chunk_record.completed_at = datetime.utcnow()

            # Log transcription cost
            _log_transcription_cost(user_id, batch_duration_sec)

            # Encrypt the merged audio and store as batch files — one
            # per subsession (#124); delete individual chunk .enc files
            # only for sub-batches whose merge succeeded.
            # IMPORTANT: do this BEFORE committing chunk status to DB,
            # because finalize_draft_streaming polls for completed chunks
            # and may move/delete the directory once all are done.
            from backend.utils.encryption import encrypt_file
            for sub_indices, sub_merged in merged_by_subbatch:
                if not (sub_merged and os.path.exists(sub_merged)):
                    continue
                if tuple(sub_indices) in merged_before:
                    continue    # there already; the copy goes below
                batch_dest = chunk_dir / joined_name(
                    min(sub_indices), max(sub_indices), ext)
                shutil.move(sub_merged, str(batch_dest))
                encrypt_file(str(batch_dest))

                # Delete individual encrypted chunk files in the sub-batch,
                # unless the merged file holds less audio than they do:
                # then they are kept as unmerged_chunk_*, which playback
                # does not list (list_streaming_audio_files), so the batch
                # file still plays and the audio can be recovered.
                keep = sub_indices[0] in short_subbatches
                if keep:
                    logger.error(
                        f"Session {session_id}: merged chunks "
                        f"{sub_indices} hold less audio than the chunks; "
                        "keeping the chunks as unmerged_chunk_*"
                    )
                for idx in sub_indices:
                    for chunk_name in [
                        f"{piece_name(idx, ext)}.enc",
                        piece_name(idx, ext),
                    ]:
                        p = chunk_dir / chunk_name
                        if p.exists():
                            try:
                                if keep:
                                    p.rename(chunk_dir / f"unmerged_{chunk_name}")
                                else:
                                    p.unlink()
                            except Exception as e:
                                logger.warning(
                                    f"Failed to remove {p}: {e}"
                                )

            # A header that came while this run was at work: a follow-up run
            # reads its part. Else the audio is kept without its text, until
            # the header comes (recording_pieces.header_has_come). Asked
            # last, so that little time passes before the commit.
            for part in without_header:
                if (follow_up < MAX_FOLLOW_UP_RUNS
                        and _known_header(draft, part[0]) is not None):
                    later.extend(part)
                    continue
                untranscribed.update({idx: recording_limits.UNREADABLE
                                      for idx in part})
                recording_limits.mark_untranscribed(
                    NodeTranscriptChunk.query.filter(
                        NodeTranscriptChunk.session_id == session_id,
                        NodeTranscriptChunk.chunk_index.in_(part)).all(),
                    recording_limits.UNREADABLE)

            db.session.commit()
            cost_recorded = True

            # The parts this run left: a follow-up run of the task takes
            # them (their chunks stay 'processing').
            if later:
                if no_answer:
                    logger.warning(
                        f"Session {session_id}: no answer from the provider "
                        f"for chunks {later}; asked again later")
                    follow_up_id = _ask_again_later(
                        session_id, later, follow_up, unanswered)
                else:
                    follow_up_id = _queue_follow_up(session_id, later,
                                                    follow_up + 1)
                NodeTranscriptChunk.query.filter(
                    NodeTranscriptChunk.session_id == session_id,
                    NodeTranscriptChunk.chunk_index.in_(later),
                ).update({NodeTranscriptChunk.task_id: follow_up_id},
                         synchronize_session=False)
                db.session.commit()

            _reassemble_content(session_id)

            characters = sum(len(text) for text, _s in part_texts.values())
            logger.info(
                f"Batch transcription successful for session {session_id}, "
                f"chunks {chunk_indices}: {characters} characters"
                + (f"; kept without text: {sorted(untranscribed)}"
                   if untranscribed else "")
                + (f"; left for a follow-up run: {later}" if later else "")
            )

            return {
                'session_id': session_id,
                'chunk_indices': chunk_indices,
                'status': 'completed',
                'transcript_length': characters,
                'not_transcribed': sorted(untranscribed),
                'later': later,
            }

        except Exception as e:
            # Reset the session first: if the failure happened during a
            # flush/commit (e.g. the draft or chunk rows were deleted by a
            # concurrent discard), the session is in a rollback-pending state
            # and any further query/commit would raise PendingRollbackError,
            # masking the real error.
            db.session.rollback()

            # The audio sent to the provider before the failure is recorded.
            if not cost_recorded and batch_duration_sec > 0:
                try:
                    _log_transcription_cost(user_id, batch_duration_sec)
                    db.session.commit()
                except Exception:
                    logger.warning("Could not record the transcription cost "
                                   f"of session {session_id}", exc_info=True)
                    db.session.rollback()

            # If the draft was deleted mid-batch (user discarded the session
            # while we were transcribing), there's nothing left to fail —
            # return quietly rather than raising, which would otherwise
            # surface a spurious "Batch transcription failed" Sentry alert.
            if Draft.query.filter_by(session_id=session_id).first() is None:
                logger.info(
                    f"Draft for session {session_id} was deleted during "
                    f"batch transcription (likely discarded); skipping. "
                    f"Underlying error: {e}"
                )
                return {
                    'session_id': session_id,
                    'chunk_indices': chunk_indices,
                    'status': 'draft_deleted',
                }

            logger.error(
                f"Batch transcription error for session {session_id}, "
                f"chunks {chunk_indices}: {e}",
                exc_info=True
            )
            # Mark all chunks in batch as failed (best-effort; rows may
            # already be gone if the session was discarded).
            try:
                for idx in chunk_indices:
                    chunk_record = NodeTranscriptChunk.query.filter_by(
                        session_id=session_id,
                        chunk_index=idx
                    ).first()
                    if chunk_record and chunk_record.status != 'completed':
                        chunk_record.status = 'failed'
                        chunk_record.error = TRANSCRIPTION_FAILED_TEXT
                        chunk_record.completed_at = datetime.utcnow()
                db.session.commit()
            except Exception as cleanup_err:
                logger.warning(
                    f"Failed to mark chunks failed for session "
                    f"{session_id}: {cleanup_err}"
                )
                db.session.rollback()
            raise

        finally:
            # Clean up temp decrypted files
            for tf in temp_files:
                try:
                    os.unlink(tf)
                except Exception:
                    pass
            # Clean up any merged files still around (one per
            # subsession, #124; moved away on success)
            for _, sub_merged in merged_by_subbatch:
                if sub_merged and os.path.exists(sub_merged):
                    try:
                        os.unlink(sub_merged)
                    except Exception:
                        pass


class DraftFinalizationTask(Task):
    """Custom task class with error handling for draft finalization."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails: another run follows, or the recording is
        given back to the person (recording_finish.next_run). If this fails
        too, finish_lost_recordings does it."""
        session_id = kwargs.get('session_id') or (args[0] if args else None)
        logger.error(f"Draft streaming finalization failed for session {session_id}: {exc}")

        if session_id:
            with flask_app.app_context():
                draft = Draft.query.filter_by(session_id=session_id).first()
                job = recording_finish.next_run(draft.id) if draft else None
                if job is not None:
                    finalize_draft_streaming.apply_async(
                        kwargs=job, countdown=FINALIZE_RETRY_SECS)


@celery.task(base=DraftFinalizationTask, bind=True)
def finalize_draft_streaming(self, session_id: str, total_chunks: int,
                             label: str = None, user_id: int = None,
                             parent_id: int = None, model: str = None,
                             client: str = None, entry: str = None,
                             gave_way: bool = False, carried: dict = None):
    """
    Finalize streaming transcription for a draft.

    Waits until every chunk is done (utils/recording_finish says for what
    and how long), closes the recording, so that what still comes gets a
    recording of its own (utils/recording_pieces), puts the text together
    from the chunks in their order, and marks the draft as completed. It
    waits by ending and being queued again: a run that has not seen the end
    queues the next one, and has no process until then.

    If user_id, parent_id, and model are provided and the label is a
    workflow type (Voice), server-side LLM + TTS generation is
    kicked off so the response is ready when the user returns to the app.

    Args:
        session_id: UUID of the streaming session
        total_chunks: Total number of chunks expected (what the draft says
               decides: recording_pieces.announced_end)
        label: Optional title label (e.g. "Voice").
               Defaults to "Voice note" when None.
        user_id: ID of the user (for server-side LLM chain)
        parent_id: Thread parent node ID (for server-side LLM chain)
        model: LLM model ID (for server-side LLM chain)
        client: 'ios' / 'web' — the app the finalize request came from
            (utils/client_platform), stamped on the reply placeholder.
        entry: "glean" when a fresh Voice session was started from the
            Glean card (#435): the new thread's root is stamped so every
            turn offers Glean (utils/glean.stamp_glean_entry).
        gave_way: the live conversation it ran along with was over before
            Stop, and the page has said that Loore answers after Stop: the
            usual reply, never the closing turn (utils/live_call_closing).
        carried: what the run before this one found out and did (None for
            the first): the wait's state, the pre-warmed prompt, the timing,
            and what Stop brings.
    """
    with flask_app.app_context(), \
            recording_finish.only_run(session_id) as only_run:
        if not only_run:
            logger.info(f"Session {session_id}: another run finishes it")
            return {'session_id': session_id, 'status': 'another_run'}
        return _finalize_run(self, session_id, total_chunks, label, user_id,
                             parent_id, model, client, entry, gave_way,
                             carried)


def _finalize_run(task, session_id, total_chunks, label, user_id, parent_id,
                  model, client, entry, gave_way, carried):
    """One run of finalize_draft_streaming, in its app context."""
    if carried is None:
        logger.info(f"Finalizing draft streaming for session {session_id}, {total_chunks} chunks")
    # #371: where a voice turn's wait goes; marked under the reply node
    # once it exists (_start_server_side_llm_chain).
    timing = (carried or {}).get("timing") or {"finalize_start": time.time()}

    draft = Draft.query.filter_by(session_id=session_id).first()
    if draft is None or draft.streaming_status != "finalizing":
        # Another run finished it (its text may be an entry by now), it was
        # discarded, or it is an interrupted recording again.
        return _finalize_without_draft(session_id)
    if draft.streaming_finish is None:
        # Stopped before this was kept.
        recording_finish.asked(draft, label=label, parent_id=parent_id,
                               model=model, client=client, entry=entry,
                               gave_way=gave_way)
    if not recording_finish.run_began(draft, (carried or {}).get("run", 0)):
        db.session.commit()
        logger.info(f"Session {session_id}: another run came before it")
        return {'session_id': session_id, 'status': 'another_run'}
    db.session.commit()
    # Read now: the draft may be discarded while the chunks transcribe.
    recording_started = draft.created_at
    from backend.utils.live_call_closing import has_tools, remembered_place
    parent_id = remembered_place(parent_id, user_id)
    # It ran along with a live conversation, and its entry is in the thread
    # already: the turn stays there.
    live = (_live_entry(session_id, user_id)
            if user_id and label == 'Voice' else None)
    if (live is None and user_id and label == 'Voice'
            and _stop_was_answered(draft)):
        return {'session_id': session_id, 'status': 'answered'}
    # What Stop of the live conversation brings. Found out once, by the first
    # run: *parent_id* is still the place the page names there, and what the
    # person has heard hangs on that.
    stop = (carried or {}).get("stop")
    if stop is None:
        # The closing turn, when Loore has answered in it and only its last
        # words had to come from the recording; the id of an answer they have
        # not heard; whether Loore said that it prepares a change at Stop.
        stop = ([*_stop_brings(live, parent_id),
                 _is_change_promised(live[0], parent_id)]
                if live is not None else [False, None, False])
        stop[0] = stop[0] and not gave_way
    closing, unheard, promised = stop
    if live is not None and live[1] is not None:
        parent_id = live[1].parent_id

    # #187: pre-warm the Anthropic prompt cache while the trailing
    # chunks transcribe. Fresh Voice threads only (for an ongoing
    # thread the prior turn's cache is usually still warm). The
    # system node is created early — here instead of in the chain
    # start — so the warm renders against real pinned artifacts and
    # the cached bytes (#192) are exactly what generation reuses.
    # A capped user gets no reply (_start_server_side_llm_chain skips
    # it), so warming the cache for it would be a paid write for nothing.
    # Nor for a recording that gets no reply because AI usage keeps it
    # (or its thread) away from AI: the warm would send it to a model.
    # Nor on a model that is not a chat model (read only, deprecated):
    # a chat turn never runs on it (a read-only one is refused, a
    # deprecated one replaced), so the transcript would go to a model
    # that writes no reply, possibly at another provider. A read never
    # uses the warm (it goes through the Batch API).
    from backend.utils.spend import user_is_capped
    from backend.utils.llm_nodes import is_chat_model
    from backend.utils.prompt_cache import new_prewarm_token
    cache_split_offset = (carried or {}).get("cache_split_offset")
    # The reply waits for the warm sent here to finish before its
    # first model call (prompt_cache.wait_for_prewarm); None = no warm
    # was sent, and the reply starts without waiting.
    prewarm_token = (carried or {}).get("prewarm_token")
    # Nor for the closing turn, which nobody waits for.
    if (carried is None and user_id and model and label == 'Voice'
            and not closing
            and is_chat_model(model)
            and not user_is_capped(user_id)
            and _ai_replies_allowed(user_id, parent_id)
            and _voice_reply_refusal(user_id, parent_id, draft) is None
            and _voice_approval_skip(user_id, parent_id) is None
            and not _reads_only_thread(user_id, parent_id)
            and not _voice_thread_too_long(user_id, parent_id, model)):
        try:
            model_cfg = flask_app.config["SUPPORTED_MODELS"].get(model)
            is_anthropic = bool(
                model_cfg and model_cfg["provider"] == "anthropic")
            from backend.tasks.llm_completion import (
                prewarm_anthropic_cache,
            )
            if is_anthropic and parent_id is None:
                # Fresh thread: warm [system][transcript-so-far] as two
                # blocks; generation reads both and prefills only the
                # trailing batch (the cache_split_offset two-block split).
                transcript_so_far = draft.get_content() or ""
                if len(transcript_so_far) >= 500:
                    parent_id = _create_system_node_early(
                        user_id, label.lower(), draft, entry=entry)
                    cache_split_offset = len(transcript_so_far)
                    prewarm_token = new_prewarm_token()
                    recording_finish.note(
                        draft, cache_split_offset=cache_split_offset,
                        prewarm_token=prewarm_token)
                    db.session.commit()
                    prewarm_anthropic_cache.delay(
                        parent_id, user_id, model, transcript_so_far,
                        (draft.created_at
                         or datetime.utcnow()).isoformat(),
                        done_token=prewarm_token,
                    )
            elif is_anthropic and parent_id is not None:
                # Ongoing thread + long recording: the prior turn's cache
                # has lapsed during this >5-min recording, so the prefix is
                # cold at generation. Warm the SYSTEM block only — the
                # prior conversation sits between system and the transcript
                # so the two-block transcript warm doesn't transfer (full
                # solution: #224). No cache_split_offset (no transcript
                # warm); generation reads system at 0.1x, prefills the rest.
                recording_secs = (
                    datetime.utcnow()
                    - (draft.created_at or datetime.utcnow())
                ).total_seconds()
                if recording_secs > PREWARM_ONGOING_MIN_SECONDS:
                    sys_node = _find_thread_system_node(parent_id)
                    if sys_node is not None:
                        prewarm_token = new_prewarm_token()
                        recording_finish.note(
                            draft, prewarm_token=prewarm_token)
                        db.session.commit()
                        prewarm_anthropic_cache.delay(
                            sys_node.id, user_id, model,
                            done_token=prewarm_token)
        except Exception:
            logger.warning(
                "Cache pre-warm setup failed; continuing without it",
                exc_info=True)
            cache_split_offset = None
            prewarm_token = None

    # Wait for the chunks: the ones still stored are queued when it is time
    # (< 20, so they didn't hit the batch threshold during recording, and
    # late ones), the ones being transcribed are waited for: the first run a
    # moment in place, then with one look in each run.
    wait = Wait((carried or {}).get("wait"), time.time())
    end, own_from = bounds(draft, total_chunks)
    draft_id = draft.id
    in_place_until = time.monotonic() + (
        WAIT_IN_PLACE_SECS if carried is None else 0)
    last_counts = wait.counts
    while True:
        if db.session.query(Draft.id).filter_by(
                id=draft_id, streaming_status="finalizing",
        ).first() is None:
            # Discarded, or saved as an entry.
            return _finalize_without_draft(session_id)
        look = wait.look(session_id, end, own_from, time.time())
        if look.counts != last_counts:
            last_counts = look.counts
            logger.info(
                f"Session {session_id}: %d completed, %d failed, %d "
                f"stored, %d in progress, {len(look.missing)} not here, "
                f"of {total_chunks}" % look.counts)
        if look.complete:
            outcome = _close_recording(draft_id, look.counts)
            if outcome == _CLOSED:
                break
            if outcome == _GONE:
                return _finalize_without_draft(session_id)
        elif look.ready:
            _transcribe_stored(session_id, look.ready)
        elif look.stuck:
            _queue_lost_again(session_id, wait)
            db.session.expire_all()
            continue    # the next look has them
        if time.monotonic() >= in_place_until:
            run = recording_finish.run_ended(draft)
            db.session.commit()
            task.apply_async(kwargs={
                "session_id": session_id, "total_chunks": total_chunks,
                "label": label, "user_id": user_id,
                "parent_id": parent_id, "model": model,
                "client": client, "entry": entry, "gave_way": gave_way,
                "carried": {
                    "run": run, "wait": wait.carry(), "timing": timing,
                    "stop": stop,
                    "cache_split_offset": cache_split_offset,
                    "prewarm_token": prewarm_token,
                },
            }, countdown=recording_finish.next_look_in(
                time.time() - wait.since))
            return {'session_id': session_id, 'status': 'waiting'}
        time.sleep(FINALIZE_POLL_SECS)

        # Refresh the session to get updated data
        db.session.expire_all()

    timing["transcribed"] = time.time()
    if look.missing or look.gaps:
        logger.warning(
            f"Session {session_id}: chunks {look.missing} never came"
            + (f", {look.gaps} missing before them" if look.gaps else ""))

    # The recording is closed, by this run (_close_recording): its
    # chunks stay as they are now.
    # Get final chunk status (without those of a live conversation, which
    # were answered there).
    chunks = [c for c in NodeTranscriptChunk.query.filter_by(
        session_id=session_id).order_by(NodeTranscriptChunk.chunk_index)
        if c.error != LET_GO]

    done_at = [c.completed_at for c in chunks if c.completed_at]
    if done_at:
        # When the last chunk was actually done (the loop polls).
        timing["last_chunk_done"] = max(done_at).replace(
            tzinfo=timezone.utc).timestamp()
    if recording_started:
        timing["recording_secs"] = round(
            timing["finalize_start"]
            - recording_started.replace(tzinfo=timezone.utc).timestamp(),
            1)
    timing["chunks"] = total_chunks

    completed_chunks = [c for c in chunks if c.status == 'completed']
    failed_chunks = [c for c in chunks if c.status == 'failed']

    # Final content assembly from completed chunks
    full_transcript = recording_pieces.text_of(completed_chunks)
    # Chunks kept without their text (a recording longer than the
    # limit; utils/recording_limits) did not fail: their audio is kept,
    # and a note at the end of the text says why.
    untranscribed = [c for c in failed_chunks
                     if recording_limits.untranscribed_code(c.error)]
    if untranscribed:
        failed_chunks = [c for c in failed_chunks
                         if c not in untranscribed]
    untranscribed_note = recording_limits.untranscribed_note(
        untranscribed, bool(full_transcript.strip()))

    # Title only standalone top-level voice notes. Voice-workflow turns
    # (label='Voice') are conversation messages, not journal notes — never
    # title them (also stops the title leaking onto the node via the
    # frontend POST /voice fallback when the server-side chain is skipped).
    title_label = label or "Voice note"
    # Chunks kept without their text because the entry may not be read
    # by AI (#665) get a note that says so, not "failed".
    failed_note = None
    if failed_chunks:
        failed_note = (
            not_transcribed_note(failed_chunks,
                                 bool(full_transcript.strip()))
            or recording_limits.NOTE_FAILED)
    # A part of the recording that is not at the server at all.
    missing_note = (recording_limits.NOTE_MISSING
                    if chunks and (look.missing or look.gaps) else None)
    if (draft.parent_id is None and label != 'Voice'
            and not is_answer(label)):
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if failed_chunks:
            final_content = (
                f"# {timestamp} {title_label}\n\n"
                f"{failed_note}\n\n"
                f"{full_transcript}"
            )
        else:
            final_content = f"# {timestamp} {title_label}\n\n{full_transcript}"
    else:
        if failed_chunks:
            final_content = (
                f"{failed_note}\n\n"
                f"{full_transcript}"
            )
        else:
            final_content = full_transcript

    # Refresh draft and update content (but don't mark completed yet
    # if we're about to start a server-side LLM chain — we need to set
    # llm_node_id in the same commit so the SSE all_complete event
    # includes it).
    if (user_id and model and label == 'Voice'
            and chunks and not full_transcript.strip()
            and not failed_chunks and not untranscribed):
        # Empty text from chunks that completed (#513): the entry says so.
        final_content = "*Note: No words were transcribed*"
    for note in (untranscribed_note, missing_note):
        final_content = recording_limits.with_note(final_content, note)
    if live is not None:
        # As it is now: what was said last may have become an entry since.
        live = _live_entry(session_id, user_id) or live
    # From here to the commit that ends the recording the draft's row is
    # locked, so no other run and no form makes an entry of it too.
    draft = recording_pieces.locked_draft(draft_id)
    if draft is None or draft.streaming_status != "finalizing":
        db.session.rollback()
        return _finalize_without_draft(session_id)
    draft.set_content(final_content)
    draft.streaming_completed_chunks = len(completed_chunks)

    should_chain = (user_id and model and full_transcript.strip()
                    and label == 'Voice')
    # #513: a Voice recording with no transcribed text gets no reply.
    # The web/iPhone fallback would otherwise send the failure note (or
    # nothing) to the model.
    no_text = (user_id and model and label == 'Voice'
               and not full_transcript.strip())
    also_say = None
    if no_text and live is not None:
        is_owed = promised or closing and has_tools(parent_id, user_id)
        if live[1] is not None:
            # Its entry has words already, written down live: they are
            # answered, with a note of what could not be.
            full_transcript = (final_content if failed_chunks
                               or untranscribed or missing_note else "")
            no_text, should_chain = False, True
            untranscribed_note = failed_note = missing_note = None
        elif is_owed and not chunks:
            # All of its sound that is here was answered before.
            _reply_without_a_recording(
                draft, live[0], parent_id, promised, closing,
                # (Beside a usual reply the page would not follow it.)
                VOICE_REPLY_SKIPPED_NO_SOUND
                if closing and (look.missing or look.gaps) else None)
            _remove_sound_folder(user_id, session_id)
            return {'session_id': session_id, 'status': 'completed'}
        elif is_owed:
            # Answered all the same: the promise is kept, and Loore notes
            # down what was said before.
            also_say = (
                None if promised
                else VOICE_REPLY_SKIPPED_NOT_TRANSCRIBED
                if failed_chunks or untranscribed
                else VOICE_REPLY_SKIPPED_NO_WORDS)
            full_transcript = final_content
            no_text, should_chain = False, True
            untranscribed_note = failed_note = missing_note = None

    if no_text and not chunks:
        # No audio was stored at all (started, then stopped at once):
        # nothing to keep, no entry, no reply. The draft goes with its
        # warning (SSE deletes the row) and its empty folder.
        draft.streaming_status = 'completed'
        draft.streaming_warning = VOICE_REPLY_SKIPPED_NO_SOUND
        db.session.commit()
        _remove_sound_folder(user_id, session_id)
    elif no_text:
        # Keep the recording (note + audio) as an entry, with no reply.
        # Chunks still pending when the wait ran out count as failed
        # (above), as do chunks past the length limit; empty text gets
        # its own note.
        if failed_chunks or untranscribed:
            skip_message = VOICE_REPLY_SKIPPED_NOT_TRANSCRIBED
        else:
            skip_message = VOICE_REPLY_SKIPPED_NO_WORDS
        try:
            _start_server_side_llm_chain(
                draft, session_id, final_content,
                user_id, parent_id, model, label,
                entry=entry,
                skip_message=skip_message,
            )
        except Exception as e:
            logger.error(
                f"Saving untranscribed recording failed for session "
                f"{session_id}: {e}", exc_info=True
            )
            _complete_without_entry(draft_id, final_content)
    elif should_chain:
        try:
            # Audio kept without its text, or never received: the
            # entry's notes say so (after the transcript, so a
            # pre-warmed prefix still holds).
            transcript = full_transcript
            for note in (untranscribed_note, failed_note, missing_note):
                transcript = recording_limits.with_note(transcript, note)
            _start_server_side_llm_chain(
                draft, session_id, transcript,
                user_id, parent_id, model, label,
                cache_split_offset=cache_split_offset,
                prewarm_token=prewarm_token,
                timing=timing,
                client=client,
                entry=entry,
                promised=promised,
                closing=closing,
                unheard=unheard,
                also_say=also_say,
            )
        except Exception as e:
            logger.error(
                f"Server-side LLM chain failed for session "
                f"{session_id}: {e}", exc_info=True
            )
            # Non-fatal: mark completed without llm_node_id;
            # frontend can still trigger LLM the old way
            _complete_without_entry(draft_id, final_content)
    else:
        draft.streaming_status = 'completed'
        db.session.commit()

    logger.info(
        f"Draft streaming finalized for session {session_id}: "
        f"{len(completed_chunks)} chunks, {len(full_transcript)} characters"
    )

    return {
        'session_id': session_id,
        'status': 'completed',
        'completed_chunks': len(completed_chunks),
        'failed_chunks': len(failed_chunks),
        'transcript_length': len(full_transcript)
    }


# What _close_recording found.
_CLOSED = "closed"
_NOT_YET = "not_yet"
_GONE = "draft_deleted"
# INTRODUCED HEURISTIC: how long a recording that a form is just saving as an
# entry (it closes it, routes/drafts._close_for_saving) is left alone. A save
# takes seconds and deletes the draft; one still there after this failed.
SAVE_TAKES = timedelta(minutes=2)


@celery.task
def finish_lost_recordings():
    """Beat (every minute): send another run of finalize_draft_streaming for
    each stopped recording whose run was lost (utils/recording_finish). One
    query when there is none."""
    sent = 0
    with flask_app.app_context():
        for draft_id in recording_finish.without_a_run():
            job = recording_finish.next_run(draft_id)
            if job is None:
                continue
            logger.warning(f"Session {job['session_id']}: nobody finishes "
                           "it, another run is sent")
            finalize_draft_streaming.delay(**job)
            sent += 1
    return {"sent": sent}


def _close_recording(draft_id, counts):
    """Close the recording, if its chunks are still the ones the caller
    looked at (*counts*, recording_finish.Look): one that came in between is
    waited for like the others. From here on it takes none. _CLOSED,
    _NOT_YET (look again), or _GONE."""
    try:
        draft = recording_pieces.locked_draft(draft_id)
    except SessionBusy:
        return _NOT_YET
    if draft is None:
        db.session.rollback()
        return _GONE
    # Closed, but not by a lost run of this task: a form is saving it.
    if (draft.streaming_closed_at is not None
            and "closed" not in draft.streaming_finish
            and datetime.utcnow() - draft.streaming_closed_at < SAVE_TAKES):
        db.session.rollback()
        return _NOT_YET
    now_there = Look(draft.session_id, 0, 0).counts
    if now_there != counts:
        db.session.rollback()
        return _NOT_YET
    recording_pieces.close(draft)
    recording_finish.note(draft, closed=True)
    db.session.commit()
    return _CLOSED


def _complete_without_entry(draft_id, content):
    """The entry could not be made: the draft keeps the recording, and the
    app that waits for it makes the entry itself."""
    db.session.rollback()
    draft = recording_pieces.locked_draft(draft_id)
    if draft is not None and draft.streaming_status == "finalizing":
        draft.set_content(content)
        draft.streaming_status = 'completed'
    db.session.commit()


def _finalize_without_draft(session_id):
    logger.info(f"Session {session_id}: nothing to finalize any more")
    return {'session_id': session_id, 'status': 'draft_deleted'}


def _transcribe_stored(session_id, numbers):
    """Queue the recording's stored chunks *numbers* (in batches of
    BATCH_CHUNKS); kept, not queued, when AI may not have them (#665)."""
    stored_chunks = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == session_id,
        NodeTranscriptChunk.status == 'stored',
        NodeTranscriptChunk.chunk_index.in_(numbers),
    ).order_by(NodeTranscriptChunk.chunk_index).all()
    draft = Draft.query.filter_by(session_id=session_id).first()
    if draft is None or not stored_chunks:
        return
    kept = kept_from_ai(draft, stored_chunks)
    if kept:
        logger.info(f"Session {session_id}: stored chunks {numbers} not "
                    f"transcribed: {kept}")
    else:
        logger.info(f"Session {session_id}: triggering transcription of "
                    f"remaining stored chunks: {numbers}")
        queue_batches(session_id, stored_chunks)
    db.session.commit()


def _queue_lost_again(session_id, wait):
    """The chunks being transcribed have not moved for STUCK_AFTER: the
    worker that had them is gone. They are queued again (the next look finds
    them stored), and after QUEUED_AGAIN times kept without their text."""
    lost = NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == session_id,
        NodeTranscriptChunk.status.in_(("pending", "processing")))
    if wait.again < QUEUED_AGAIN:
        wait.again += 1
        count = lost.update({NodeTranscriptChunk.status: "stored"},
                            synchronize_session=False)
        logger.warning(f"Session {session_id}: {count} chunks did not move, "
                       "queued again")
    else:
        count = lost.update({
            NodeTranscriptChunk.status: "failed",
            NodeTranscriptChunk.error: TRANSCRIPTION_FAILED_TEXT,
            NodeTranscriptChunk.completed_at: datetime.utcnow(),
        }, synchronize_session=False)
        logger.error(f"Session {session_id}: {count} chunks kept without "
                     "their text")
    db.session.commit()


def _live_entry(session_id, user_id):
    """live_call_turns.entry_of_recording: (call, entry or None) when the
    recording ran along with a live conversation, else None. Never in the
    way of a recording."""
    from backend.utils.live_call_turns import entry_of_recording
    try:
        return entry_of_recording(session_id, user_id)
    except Exception:  # noqa: BLE001 - then it is an entry of its own
        db.session.rollback()
        logger.exception("Session %s: its live entry was not found",
                         session_id)
        return None


def _is_change_promised(call, parent_id):
    """live_call_turns.promised_change, never in the way of a recording."""
    from backend.utils.live_call_turns import promised_change
    try:
        return promised_change(call, parent_id)
    except Exception:  # noqa: BLE001 - the thread says so too
        db.session.rollback()
        logger.exception("A promised change was not looked for")
        return False


def _stop_brings(live, parent_id):
    """What Stop brings when the recording of the conversation *live*
    (_live_entry) supplies its last words: (whether it is the closing turn,
    the id of an answer to its entry that the person has not heard).

    *parent_id*, the place the page names, tells what they heard: the last
    answer that has begun to sound there, or what was there before the first
    one. An answer that never reached them is no answer of Loore's yet: they
    get it now. Never in the way of a recording."""
    from backend.models import Node
    from backend.utils.live_call import last_said, reply_nodes
    from backend.utils.live_call_closing import is_closing
    from backend.utils.live_call_turns import reply_under
    call, entry = live
    try:
        place = db.session.get(Node, parent_id) if parent_id else None
        answer_id = reply_under(entry, call) if entry is not None else None
        answer = reply_nodes(answer_id, call.user_id) if answer_id else []
        if any(node.heard_chars for node in answer):
            place = last_said(answer) or answer[0]
        unheard = (answer_id if answer
                   and (place is None or place.id not in
                        [node.id for node in answer]) else None)
        return is_closing(call, place), unheard
    except Exception:  # noqa: BLE001 - then it is the usual reply
        db.session.rollback()
        logger.exception("Whether Stop closes was not found out")
        return False, None


def _remove_sound_folder(user_id, session_id):
    """The folder of a recording that holds no sound of its own."""
    shutil.rmtree(
        storage_path(pathlib.Path(os.environ.get(
            "AUDIO_STORAGE_PATH", "data/audio")).resolve(),
            "drafts", user_id, session_id),
        ignore_errors=True)


def _reply_without_a_recording(draft, call, parent_id, promised, closing,
                               also_say=None):
    """Stop went to the recording, and that holds nothing any more: the reply
    stands under Loore's last answer, as when the page's own Stop asks for
    it (routes/call). *also_say*: the draft's warning beside it."""
    from backend.models import Node, User
    from backend.utils.live_call_closing import below_closing
    from backend.utils.live_call_turns import start_reply
    place = below_closing(db.session.get(Node, parent_id), call.user_id)
    reply_id, refused = start_reply(
        call, db.session.get(User, call.user_id), place, final=True,
        promised=promised, closing=closing)
    if refused is not None and closing and not promised:
        _close_quietly(draft, place.id, also_say)
        return
    draft.llm_node_id = reply_id
    draft.streaming_status = 'completed'
    draft.streaming_warning = also_say if refused is None else str(
        refused[0].get("message") or refused[0].get("error"))
    db.session.commit()
    if closing and refused is None:
        _remember_closing(draft, reply_id, place.id)


def _stop_was_answered(draft):
    """call_recording.end_with_stop, never in the way of a recording."""
    from backend.utils.call_recording import end_with_stop
    session_id = draft.session_id
    try:
        return end_with_stop(draft)
    except Exception:  # noqa: BLE001 - then it is written down
        db.session.rollback()
        logger.exception("Session %s: the answer to its Stop was not found",
                         session_id)
        return False


def _mark_of_live(session_id, user_id):
    """Node.started_from of an entry made from the rest of a live
    conversation: it was said in that one (utils/reflection_live)."""
    from backend.utils.live_call import call_mark
    live = _live_entry(session_id, user_id)
    return call_mark(live[0]) if live is not None else None


def _go_on_with_live_entry(session_id, transcript, user_id):
    """live_call_turns.words_of_recording, never in the way of what was
    recorded: a failure makes it an entry of its own."""
    from backend.models import User
    from backend.utils.live_call_turns import words_of_recording
    try:
        return words_of_recording(session_id, transcript,
                                  db.session.get(User, user_id))
    except Exception:  # noqa: BLE001 - see above
        db.session.rollback()
        logger.exception("Session %s: not joined with its live entry",
                         session_id)
        return None


def _stamp_glean_entry(system_node, user_id, entry):
    """A fresh Voice thread started from the Glean card (#435)."""
    if entry is None:
        return
    from backend.models import User
    from backend.utils.glean import stamp_glean_entry
    stamp_glean_entry(system_node, User.query.get(user_id), entry)


def _create_system_node_early(user_id, prompt_key, draft, entry=None):
    """Create the thread's system node at finalize START (#187) so the
    cache pre-warm renders against real pinned artifacts. Returns its id,
    which is also kept with the draft: a run that follows a lost one
    continues this thread.

    Mirrors the fresh-thread branch of _start_server_side_llm_chain,
    which then simply receives this node as parent_id.
    """
    from backend.models import Node
    from backend.utils.prompts import get_user_prompt_record
    from backend.utils.context_artifacts import attach_context_artifacts

    prompt_record = get_user_prompt_record(user_id, prompt_key)
    system_node = Node(
        user_id=user_id,
        human_owner_id=user_id,
        parent_id=None,
        node_type="user",
        privacy_level="private",
        ai_usage=draft.ai_usage or "none",
    )
    db.session.add(system_node)
    db.session.flush()
    attach_context_artifacts(
        system_node.id, user_id, prompt_record=prompt_record,
    )
    _stamp_glean_entry(system_node, user_id, entry)
    recording_finish.note(draft, parent_id=system_node.id)
    db.session.commit()
    return system_node.id


def _skip_voice_reply(draft, user_node, message):
    """End a Voice turn without a reply: the entry stays, with *message*
    recorded on it, and the draft is marked completed (audio + transcript
    are real and belong to the user) with no llm_node_id. The
    streaming_warning travels through SSE all_complete to the voice
    clients, which show it as a toast."""
    from backend.utils.task_warnings import record_task_warning
    record_task_warning(user_node, message)
    draft.streaming_status = 'completed'
    draft.streaming_warning = message
    db.session.commit()


def _close_quietly(draft, place_id, also_say=None):
    """The closing turn of a live conversation is left out (the usage limit,
    a change that waits for approval): the person is done, and the entry is
    saved. The page is told only that (call_recording.stop_fields)."""
    from backend.utils.call_recording import CLOSED_QUIETLY
    draft.streaming_status = 'completed'
    draft.streaming_warning = also_say or CLOSED_QUIETLY
    db.session.commit()
    _remember_closing(draft, None, place_id)


def _remember_closing(draft, reply_id, place_id):
    from backend.utils.live_call import CallState, linked_entry
    from backend.utils.live_call_closing import remember_closing
    linked = linked_entry(draft.session_id, draft.user_id)
    if linked is not None:
        remember_closing(CallState(linked[0]), reply_id, place_id)


def _start_server_side_llm_chain(draft, session_id, transcript,
                                 user_id, parent_id, model, label,
                                 cache_split_offset=None, timing=None,
                                 client=None, prewarm_token=None,
                                 entry=None, skip_message=None,
                                 promised=False, closing=False,
                                 unheard=None, also_say=None):
    """
    Create nodes and kick off LLM + TTS generation server-side.

    Mirrors the logic in voice.py POST handler:
    1. If no parent_id → create system node (with workflow prompt)
    2. Create user node with transcript
    3. Create LLM placeholder node (enqueue=False), stamped with the
       *client* the finalize request came from
    4. In the same commit move the streaming audio to the user node
       (without deleting draft) and set draft.llm_node_id AND
       draft.streaming_status='completed': the SSE all_complete event
       includes llm_node_id, and a run that is lost here leaves either
       nothing or everything
    5. Enqueue generate_llm_response — it dispatches TTS per node at each
       node's own finalization (interim steps included), so interim audio
       is playable while the continuation call is still generating.
       *prewarm_token* names the cache pre-warm finalize sent; the reply
       waits for it before its first model call (#187).

    A recording that gets no reply because AI usage keeps it, or the
    thread it continues, away from AI (_voice_reply_refusal) is saved as
    an entry like any other (under the thread, or on its own without a
    system prompt) and the draft carries a warning instead of a reply:
    no recording is lost, and nothing is sent to a model.

    *closing*: the reply is the closing turn of a live conversation
    (utils/live_call_closing). Where a reply would be refused it is left out
    without a word, unless a change was promised. *unheard*: the id of the answer that the person has not
    heard: when nothing more was said, it is the reply, unless Loore has
    *promised* a change before: then that is prepared. *also_say*: the
    draft's warning beside the reply (the recording held no words).
    """
    from backend.models import Node, User
    from backend.utils.live_call_closing import (
        has_tools, new_mark, place_below, remembered_place)
    from backend.utils.prompts import get_user_prompt_record
    from backend.utils.llm_nodes import (
        AIUsageRefused, ReadOnlyModelRefused, TooManyReplies,
        create_llm_placeholder, enqueue_reply_job,
    )
    from backend.utils.context_artifacts import attach_context_artifacts
    from backend.tasks.llm_completion import generate_llm_response

    prompt_key = label.lower()  # 'voice'
    refused = _voice_reply_refusal(user_id, parent_id, draft)
    # A waiting change answers after the plan (#438): an account without
    # AI replies is told that first, by create_llm_placeholder below.
    if (refused is None and not skip_message
            and _ai_replies_allowed(user_id, parent_id)):
        skip_message = _voice_approval_skip(user_id, parent_id)
    if refused is None and skip_message:
        # No reply for another reason (#513: nothing was transcribed); the
        # recording is saved on its own, like a refused one.
        refused = skip_message

    # What was left of a live conversation goes on with the entry it was
    # said in.
    live_entry = _go_on_with_live_entry(session_id, transcript, user_id)
    answer = (db.session.get(Node, live_entry[1])
              if live_entry is not None and live_entry[1] else None)
    if answer is not None and not promised and (
            answer.id == unheard or not (
                closing and has_tools(answer.id, user_id))):
        # Nothing was said that Loore has not answered: that answer.
        move_session_audio_to_node(draft, live_entry[0], logger, root=(
            pathlib.Path(os.environ.get(
                "AUDIO_STORAGE_PATH", "data/audio")).resolve()))
        live_entry[0].streaming_transcription = True
        draft.llm_node_id = live_entry[1]
        draft.streaming_status = 'completed'
        db.session.commit()
        return

    # Under the closing turn of a live conversation that ended there.
    place = (place_below(Node.query.get(remembered_place(parent_id, user_id)),
                         user_id)
             if live_entry is None and parent_id else None)
    ai_usage = (
        live_entry[0].ai_usage or "none" if live_entry is not None
        else _voice_entry_ai_usage(draft, place, User.query.get(user_id)))
    if live_entry is not None:
        user_parent_id = live_entry[0].parent_id
    elif parent_id:
        user_parent_id = place.id if place is not None else parent_id
    elif refused is not None:
        # No reply will come, so no Voice prompt either: an entry of its own.
        user_parent_id = None
    else:
        # New thread — create system node with workflow prompt
        prompt_record = get_user_prompt_record(user_id, prompt_key)
        system_node = Node(
            user_id=user_id,
            human_owner_id=user_id,
            parent_id=None,
            node_type="user",
            privacy_level="private",
            ai_usage=ai_usage,

        )
        db.session.add(system_node)
        db.session.flush()
        attach_context_artifacts(
            system_node.id, user_id, prompt_record=prompt_record,
        )
        _stamp_glean_entry(system_node, user_id, entry)
        user_parent_id = system_node.id

    # User node with transcript
    from backend.utils.tokens import approximate_token_count
    if live_entry is not None:
        user_node = live_entry[0]
    else:
        user_node = Node(
            user_id=user_id,
            human_owner_id=user_id,
            parent_id=user_parent_id,
            node_type="user",
            privacy_level="private",
            ai_usage=ai_usage,
            started_from=_mark_of_live(session_id, user_id),
            token_count=approximate_token_count(transcript),
        )
        user_node.set_content(transcript)
        # #187: stamp the voice node at recording START (constant for the
        # whole recording) so the message time-prefix is byte-identical
        # between the finalize pre-warm and the generation.
        if draft.created_at:
            user_node.created_at = draft.created_at
        db.session.add(user_node)
        db.session.flush()

    # Per-node cap: split very long transcripts into a serial chain.
    # Audio and transcript-chunk rows stay on this head node; the LLM
    # reply chains after the tip so its context walk sees the full
    # transcript above it.
    from backend.utils.node_split import split_chain_tip, split_node_into_chain
    _split_parts = split_node_into_chain(user_node)
    tip_node = (_split_parts[-1] if _split_parts
                else split_chain_tip(user_node) if live_entry is not None
                else user_node)
    if answer is not None:
        # Nothing new was said: the closing turn stands under that answer.
        from backend.utils.live_call import (
            last_said, reply_nodes, stop_reply)
        if answer.id == unheard:
            # What Loore has promised before comes now, and this answer was
            # not heard: the model is told so, and the thread shows it.
            tip_node = db.session.get(
                Node, stop_reply(answer.id, user_id, 0, ended=True))
        else:
            tip_node = last_said(reply_nodes(answer.id, user_id)) or answer

    def move_audio():
        # Move streaming audio and transcript-chunk rows to the user node.
        # Unlike attach_streaming_audio_to_node this does NOT delete the
        # draft (we still need it for the SSE all_complete event). Right
        # before the commit: moved files don't come back with a rollback.
        audio_storage_root = pathlib.Path(
            os.environ.get("AUDIO_STORAGE_PATH", "data/audio")
        ).resolve()
        move_session_audio_to_node(
            draft, user_node, logger, root=audio_storage_root)
        user_node.streaming_transcription = True

    if refused is not None:
        logger.info(
            "Voice recording saved without a reply: AI usage keeps it away "
            "from AI (session_id=%s user_id=%s node=%s)",
            session_id, user_id, user_node.id)
        move_audio()
        if closing and not promised:
            _close_quietly(draft, tip_node.id, also_say)
            return
        _skip_voice_reply(
            draft, user_node,
            skip_message or VOICE_REPLY_SKIPPED_AI_USAGE)
        return

    # LLM placeholder (don't enqueue yet — we'll chain it).
    # If the transcript contains a misconfigured {user_export}
    # placeholder, abort BEFORE creating the LLM node and before any
    # LLM/TTS dispatch. The user_node already exists (the audio is
    # real and the user wants it kept); record a warning on it so the
    # voice frontend can surface a toast.
    # ParentDeletedError handled the same way: if user_node got
    # soft-deleted between voice-record finalization and now, abort
    # cleanly without an orphan LLM placeholder.
    # SpendCapExceeded the same way (#341): the recording is transcribed
    # in full even when the monthly cap flipped during it; only the reply
    # is skipped. Without this the generic handler in the caller committed
    # the nodes with no warning, and the voice frontend's fallback POST
    # then tried to save the same transcript again.
    # AIUsageRefused the same way: AI usage changed after the check above.
    # ReadOnlyModelRefused the same way: the client sent a read-only model
    # (an app whose picker does not filter on "chat"); the recording is
    # kept and the reply is not moved to another model.
    # SubscriptionRequired the same way (#438): payments are on and the
    # account's access ended while this recording was made (streaming
    # init refuses an account without it); the recording is kept with its
    # transcript, and its text names the reason, which the Voice screen
    # says aloud (voice_refusals.SUBSCRIPTION_CODES). Raised before
    # ThreadTooLong (create_llm_placeholder checks the plan first).
    # ThreadTooLong the same way (#648): the thread grew past the limit
    # with this recording; it is kept, and the Voice screen says aloud why
    # no reply follows (the warning's code, thread_size.skipped_reply_code).
    # TooManyReplies the same way: the account's replies in progress are
    # at their bound; the recording is kept and its text says why.
    from backend.utils.placeholders import UserExportValidationError
    from backend.utils.node_deletion import ParentDeletedError
    from backend.utils.spend import SpendCapExceeded
    from backend.utils.subscriptions import SubscriptionRequired
    from backend.utils.thread_size import (
        ThreadTooLong,
    )
    mark = new_mark(flask_app.config, None) if closing else None

    def end_recording(llm_node):
        # Mark TTS as pending now so the frontend's POST /tts endpoint
        # detects the in-progress server-side flow and skips duplicate
        # enqueue (generate_llm_response dispatches the actual TTS task
        # when this node finalizes).
        if mark is None or mark["aloud"]:
            llm_node.tts_task_status = 'pending'
        draft.streaming_warning = also_say
        draft.llm_node_id = llm_node.id
        draft.streaming_status = 'completed'
        move_audio()

    try:
        llm_node, _ = create_llm_placeholder(
            tip_node.id, model, user_id, enqueue=False,
            ai_usage=ai_usage, client=client, before_commit=end_recording,
            meta=[mark] if closing else None,
        )
    except (UserExportValidationError, ParentDeletedError,
            SpendCapExceeded, AIUsageRefused, ReadOnlyModelRefused,
            SubscriptionRequired, ThreadTooLong, TooManyReplies) as e:
        if isinstance(e, SpendCapExceeded):
            message = voice_reply_skipped_spend_cap(user_id)
        elif isinstance(e, SubscriptionRequired):
            message = e.recording_message
        elif isinstance(e, AIUsageRefused):
            message = VOICE_REPLY_SKIPPED_AI_USAGE
        elif isinstance(e, ReadOnlyModelRefused):
            message = VOICE_REPLY_SKIPPED_READ_ONLY.format(model=e.model_name)
        elif isinstance(e, (ThreadTooLong, TooManyReplies)):
            message = e.recording_message
        else:
            message = str(e)
        logger.warning(
            "Voice transcription aborted LLM dispatch: %s "
            "(session_id=%s user_id=%s)",
            message, session_id, user_id,
        )
        move_audio()
        if closing and not promised:
            _close_quietly(draft, tip_node.id, also_say)
        else:
            _skip_voice_reply(draft, user_node, message)
        return

    if closing:
        _remember_closing(draft, llm_node.id, tip_node.id)

    if timing:
        # #371: the finalize task's marks, under the reply node.
        facts = {k: timing[k] for k in ("recording_secs", "chunks")
                 if k in timing}
        for stage in ("finalize_start", "last_chunk_done", "transcribed"):
            if stage in timing:
                voice_timing.mark(llm_node.id, stage, t=timing[stage],
                                  **(facts if stage == "transcribed" else {}))
        voice_timing.mark(llm_node.id, "llm_enqueued")

    # LLM generation; TTS is dispatched inside the task at each node's own
    # finalization (source_mode='voice'), interim steps included.
    # The placeholder may have switched the model (a read runs on a read
    # model, a deprecated one is replaced): run what the node says. A
    # reply on another model than the warmed one can't read the warm, so
    # it doesn't wait for it.
    if llm_node.llm_model != model:
        prewarm_token = None
    # A job that can't be queued fails the reply at once (#385): the Voice
    # screen then plays the error sound instead of waiting on "Thinking…".
    task_id = enqueue_reply_job(
        llm_node, lambda: generate_llm_response.si(
            tip_node.id, llm_node.id, llm_node.llm_model, user_id,
            source_mode='voice',
            cache_split_offset=cache_split_offset,
            prewarm_token=prewarm_token,
            **({"promised": True} if promised else {}),
            **({"closing": True} if closing else {}),
        ).apply_async(),
        record_task_id=False)

    if task_id is not None:
        logger.info(
            f"Server-side LLM chain started for session {session_id}: "
            f"user_node={user_node.id}, llm_node={llm_node.id}, model={model}"
        )
