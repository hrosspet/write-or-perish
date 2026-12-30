"""When the text of a stopped recording can be put together (A.247).

After Stop the finalize task (tasks/streaming_transcription) asks here, at
each look, what the recording still waits for:

- chunks that are stored and not handed to a transcription task yet: the
  task queues them. At the first look what is here, so that its words are
  there soon; what comes late once all of it has come, because five minutes
  of audio make a better text than twenty pieces of it, each cut in the
  middle of a word. Chunks whose stretch's first one is late wait for it: it
  has the header without which they can't be read;
- chunks being turned into text: waited for however long it takes, as long
  as something moves (a chunk's status, or the run of the task that has it:
  one the provider did not answer hands over to the next). When nothing has
  moved for STUCK_AFTER, the worker that had them is gone (a restart loses
  its running task): they are queued again, at most QUEUED_AGAIN times, and
  then kept without their text;
- chunks the Stop announced that are nowhere at the server: waited for until
  MISSING_WAIT after the last chunk that came. An app that knows A.247 stops
  only once the server has every one.

What came from the devices before the last one is not waited for: a gap in
it is named in the text. Whatever comes after the recording was closed gets
a recording of its own (utils/recording_pieces).

The finalize task can be lost as well (A.249): its process is killed, or its
message goes with a worker's restart. So what the Stop asked for is kept with
the draft (asked), each run says that it lives (only_run), that it began and
that it ended (run_began, run_ended), and a look every minute
(tasks/streaming_transcription.finish_lost_recordings) sends another run
where there is none (next_run). A run that raises is followed by the next one
soon. Two at once do no harm: the second finds the first one's key, or the
recording finished, and ends. Nor do two messages, when the look sent one
while the other stood in a long queue: each says how many runs there had been
when it was sent, and one that comes after a later run ends without sending
its next.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.extensions import db
from backend.models import Draft, NodeTranscriptChunk
from backend.utils import run_locks
from backend.utils.recording_device import SessionBusy
from backend.utils.recording_pieces import (
    STRETCH_STEP, announced_end, locked_draft, memory_of, stretch_of, text_of,
)

# INTRODUCED HEURISTIC: nothing has moved for this long. A batch
# holds five minutes of audio and is done in under two, and a stopped
# recording's batches are first in the queue; three batches in a row that
# each need five minutes would still move something in between.
STUCK_AFTER = 15 * 60
QUEUED_AGAIN = 2
# INTRODUCED HEURISTIC, as it was: how long a Stop waits for a chunk that it
# announced and that has not come. A phone that has a connection sends its
# last chunks within seconds; one that has none finds them kept as a
# recording of its own.
MISSING_WAIT = 10 * 60

# INTRODUCED HEURISTICS (A.249).
# A run counts as alive this many seconds after its last sign of life; it
# gives one every RUN_BEAT seconds, whatever it is doing.
RUN_ALIVE_FOR = 90
RUN_BEAT = 20
# After this long without a run another one is sent. Longer than the seconds
# between two runs and than a wait in the queue usually is.
SENT_AGAIN_AFTER = timedelta(minutes=2)
# So many runs in a row that began and were killed, or raised: the recording
# is given back to the person, who finds it among the interrupted ones.
RUNS_LOST = 3
# Recordings one look sends again.
SENT_PER_LOOK = 100
# While a recording waits, the next run comes after a twentieth of the time
# it has waited so far, within these seconds: the looks are frequent while
# the text is about to come, and few when the service is away for hours.
LOOK_EVERY = (1, 5)


def bounds(draft, total_chunks=0):
    """(end, own_from) of a stopped recording: one past the last chunk that
    its Stop announced (*total_chunks*, what the Stop's request said, when
    the draft doesn't say it), and the first stretch that is its own."""
    end = announced_end(draft)
    memory = memory_of(draft.user_id, draft.session_id)
    return (total_chunks if end is None else end,
            memory.own_from if memory is not None else 0)


def announced_and_missing(draft, total_chunks=0):
    """Which of the chunks that the Stop of *draft* announced are nowhere at
    the server: their numbers, in order; none when all have come. The one
    answer to that question. The number of chunks can't say it: the numbers
    of a stretch begin at a multiple of STRETCH_STEP, so the end that a Stop
    announces is no count, and a chunk may have come late, or have gone into
    a recording of its own (it is not missing)."""
    end, own_from = bounds(draft, total_chunks)
    numbers = {number for (number,) in NodeTranscriptChunk.query
               .with_entities(NodeTranscriptChunk.chunk_index)
               .filter_by(session_id=draft.session_id)}
    return _not_there(draft.session_id, numbers, end, own_from)[0]


def text_left_behind(draft, chunks):
    """The text of a recording that a form takes over without a Stop, from
    its *chunks* (rows). As after a Stop, a note says when some of the audio
    has no text, or is not at the server: else its Recover would end with
    nothing in the form, or with a text that lacks a part and doesn't say
    so."""
    from backend.utils import recording_limits as limits
    from backend.utils.recording_ai_usage import not_transcribed_note
    text = text_of(chunks)
    failed = [c for c in chunks if c.status == "failed"]
    kept = [c for c in failed if limits.untranscribed_code(c.error)]
    other = [c for c in failed if c not in kept]
    numbers = {c.chunk_index for c in chunks}
    _end, own_from = bounds(draft)
    notes = [limits.untranscribed_note(kept, bool(text))]
    if other:
        notes.append(not_transcribed_note(other, bool(text))
                     or limits.NOTE_FAILED)
    if any(_not_there(draft.session_id, numbers, max(numbers) + 1,
                      own_from)):
        notes.append(limits.NOTE_MISSING)
    for note in notes:
        text = limits.with_note(text, note)
    return text


class Wait:
    """What the finalize task keeps from look to look, and hands to its next
    run: when it began, when something last moved, how often chunks were
    queued again."""

    def __init__(self, carried, now):
        carried = carried or {}
        self.since = carried.get("since", now)
        self.moved_at = carried.get("moved_at", now)
        self.counts = tuple(carried.get("counts") or ())
        self.runs = carried.get("runs", [])
        self.again = carried.get("again", 0)

    def carry(self):
        return {"since": self.since, "moved_at": self.moved_at,
                "counts": list(self.counts), "runs": self.runs,
                "again": self.again}

    def look(self, session_id, end, own_from, now):
        """Look at the recording's chunks. Returns a Look."""
        first = not self.counts
        found = Look(session_id, end, own_from)
        if (found.counts, found.runs) != (self.counts, self.runs):
            self.counts, self.runs = found.counts, found.runs
            self.moved_at = now
        found.stuck = bool(found.working
                           and now - self.moved_at >= STUCK_AFTER)
        came = max(found.last_came or 0, self.since)
        awaited = found.missing and now - came < MISSING_WAIT
        found.ready = found.stored
        if awaited and not first:
            found.ready = []
        elif awaited and found.missing[0] % STRETCH_STEP == 0:
            stretch = stretch_of(found.missing[0])
            found.ready = [n for n in found.stored
                           if stretch_of(n) != stretch]
        found.complete = not (found.stored or found.working or awaited)
        return found


class Look:
    """The recording's chunks at one moment."""

    def __init__(self, session_id, end, own_from):
        rows = NodeTranscriptChunk.query.with_entities(
            NodeTranscriptChunk.chunk_index, NodeTranscriptChunk.status,
            NodeTranscriptChunk.created_at, NodeTranscriptChunk.task_id,
        ).filter(NodeTranscriptChunk.session_id == session_id).all()
        by_status = {}
        for number, status, _came, _run in rows:
            by_status.setdefault(status, []).append(number)
        self.stored = sorted(by_status.get("stored", ()))
        self.working = sorted(by_status.get("pending", [])
                              + by_status.get("processing", []))
        self.counts = (len(by_status.get("completed", ())),
                       len(by_status.get("failed", ())),
                       len(self.stored), len(self.working))
        self.runs = sorted({run for number, _s, _c, run in rows
                            if run and number in self.working})
        self.last_came = max(
            (came.replace(tzinfo=timezone.utc).timestamp()
             for _n, _s, came, _r in rows if came is not None), default=None)
        numbers = {number for number, _s, _c, _r in rows}
        self.missing, self.gaps = _not_there(session_id, numbers, end,
                                             own_from)
        # Filled in by Wait.look: the stored ones to transcribe now, whether
        # the ones being transcribed are lost, and whether this is all.
        self.ready = []
        self.stuck = self.complete = False


# ── When the finalize task is lost ───────────────────────────────────────

def asked(draft, **job):
    """Keep what the Stop of *draft* asked for: the finalize task's
    ``label``, ``parent_id``, ``model``, ``client``, ``entry`` and
    ``gave_way``. The caller commits."""
    now = datetime.utcnow()
    draft.streaming_finish = {
        **job, "stopped_at": now.replace(tzinfo=timezone.utc).timestamp(),
        "runs": 0, "began": 0}
    draft.streaming_finish_at = now


def note(draft, **more):
    """Keep what a run found out for the ones after it, and that it lives.
    ``updated_at`` stays: this is no edit of the draft (as in
    streaming_session.stamp_session_alive). The caller commits."""
    Draft.query.filter(Draft.id == draft.id).update({
        Draft.streaming_finish: {**draft.streaming_finish, **more},
        Draft.streaming_finish_at: datetime.utcnow(),
        Draft.updated_at: Draft.updated_at,
    }, synchronize_session="fetch")


@contextmanager
def only_run(session_id):
    """One run at a time finishes a recording, and gives a sign of life
    every RUN_BEAT seconds. Yields False when another one is at it."""
    lock = run_locks.RunLock(_run_key(session_id), uuid4().hex, RUN_ALIVE_FOR)
    if not lock.acquire():
        yield False
        return
    try:
        with run_locks.heartbeat(lock, RUN_BEAT):
            yield True
    finally:
        lock.release()


def _run_key(session_id):
    return f"loore:finish_recording:{session_id}"


def run_began(draft, after):
    """A run that was sent after *after* others begins. False, and it ends:
    another one has come since, and goes on with the recording. Both are 0
    for a message, or a draft, from before this was counted. The caller
    commits."""
    finish = draft.streaming_finish
    if finish.get("runs", 0) != after:
        return False
    note(draft, runs=after + 1, began=finish["began"] + 1)
    return True


def run_ended(draft):
    """It looked, and sends the next run itself. Returns how many there have
    been."""
    note(draft, began=0)
    return draft.streaming_finish["runs"]


def next_look_in(waited):
    """After how many seconds the next run looks at a recording that has
    waited for *waited* seconds."""
    least, most = LOOK_EVERY
    return min(most, max(least, waited / 20))


def without_a_run():
    """The drafts (ids) of stopped recordings nobody finishes: no run for
    SENT_AGAIN_AFTER, and none that gives a sign of life. A recording that
    was stopped before this was kept is not among them."""
    rows = db.session.query(Draft.id, Draft.session_id).filter(
        Draft.streaming_status == "finalizing",
        Draft.streaming_finish_at < datetime.utcnow() - SENT_AGAIN_AFTER,
    ).order_by(Draft.streaming_finish_at).limit(SENT_PER_LOOK).all()
    return [draft_id for draft_id, session_id in rows
            if run_locks.holder(_run_key(session_id)) is None]


def next_run(draft_id):
    """What another finalize run of this recording is sent with, or None
    when there is nothing to send: it was finished meanwhile, or RUNS_LOST
    runs were lost and it is given back to the person. Commits."""
    try:
        draft = locked_draft(draft_id)
    except SessionBusy:
        return None
    if draft is None or draft.streaming_status != "finalizing":
        db.session.rollback()
        return None
    job = draft.streaming_finish
    if job["began"] >= RUNS_LOST:
        _give_back(draft)
        db.session.commit()
        return None
    note(draft)
    db.session.commit()
    return {
        "session_id": draft.session_id, "user_id": draft.user_id,
        "total_chunks": draft.streaming_total_chunks,
        **{name: job.get(name) for name in (
            "label", "parent_id", "model", "client", "entry")},
        "gave_way": bool(job.get("gave_way")),
        "carried": {
            "run": job.get("runs", 0),
            "wait": {"since": job["stopped_at"]},
            "timing": {"finalize_start": job["stopped_at"]},
            "cache_split_offset": job.get("cache_split_offset"),
            "prewarm_token": job.get("prewarm_token"),
        },
    }


def _give_back(draft):
    """The recording is an interrupted one again: the person can continue
    or discard it, or take its text into a form. Its row is locked; the
    caller commits."""
    # A new Voice thread may have been begun for it.
    draft.parent_id = draft.streaming_finish["parent_id"] or draft.parent_id
    draft.streaming_status = "recording"
    draft.streaming_closed_at = draft.streaming_end_index = None
    draft.streaming_heartbeat_at = draft.streaming_alive_until = None
    draft.streaming_finish = draft.streaming_finish_at = None
    NodeTranscriptChunk.query.filter(
        NodeTranscriptChunk.session_id == draft.session_id,
        NodeTranscriptChunk.status.in_(("pending", "processing")),
    ).update({NodeTranscriptChunk.status: "stored"},
             synchronize_session=False)


def _not_there(session_id, numbers, end, own_from):
    """(announced, gaps): the chunks of the last device's stretch that its
    Stop announced (*end*: one past its last) and that are nowhere at the
    server, and the ones missing between others in the stretches before it,
    from *own_from* on (what lies before is another recording's). A chunk
    that went into a recording of its own is not missing."""
    from backend.models import StreamingPiece
    last = stretch_of(end)
    wanted = [n for n in range(last * STRETCH_STEP, end)
              if n not in numbers] if last >= own_from else []
    gaps = []
    for stretch in range(own_from, last):
        first = stretch * STRETCH_STEP
        there = [n for n in numbers if stretch_of(n) == stretch]
        gaps += [n for n in range(first, max(there, default=first))
                 if n not in numbers]
    if wanted or gaps:
        elsewhere = {n for (n,) in StreamingPiece.query.with_entities(
            StreamingPiece.chunk_index).filter(
            StreamingPiece.session_id == session_id)}
        wanted = [n for n in wanted if n not in elsewhere]
        gaps = [n for n in gaps if n not in elsewhere]
    return wanted, gaps
