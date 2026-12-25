"""When the text of a stopped recording can be put together (A.247).

After Stop the finalize task (tasks/streaming_transcription) asks here, at
each look, what the recording still waits for:

- chunks that are stored and not handed to a transcription task yet, a late
  one included: the task queues them;
- chunks being turned into text: waited for however long it takes, as long
  as something moves. When nothing has moved for STUCK_AFTER, the worker
  that had them is gone (a restart loses its running task): they are queued
  again, at most QUEUED_AGAIN times, and then kept without their text;
- chunks the Stop announced that are nowhere at the server: waited for until
  MISSING_WAIT after the last chunk that came. An app that knows A.247 stops
  only once the server has every one.

What came from the devices before the last one is not waited for: a gap in
it is named in the text. Whatever comes after the recording was closed gets
a recording of its own (utils/recording_pieces).
"""
from datetime import timezone

from backend.models import NodeTranscriptChunk
from backend.utils.recording_pieces import (
    STRETCH_STEP, announced_end, memory_of, stretch_of, text_of,
)

# INTRODUCED HEURISTIC: no chunk's status has changed for this long. A batch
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
        self.again = carried.get("again", 0)

    def carry(self):
        return {"since": self.since, "moved_at": self.moved_at,
                "counts": list(self.counts), "again": self.again}

    def look(self, session_id, end, own_from, now):
        """Look at the recording's chunks. Returns a Look."""
        found = Look(session_id, end, own_from)
        if found.counts != self.counts:
            self.counts, self.moved_at = found.counts, now
        found.stuck = bool(found.working
                           and now - self.moved_at >= STUCK_AFTER)
        came = max(found.last_came or 0, self.since)
        found.complete = not (found.stored or found.working) and (
            not found.missing or now - came >= MISSING_WAIT)
        return found


class Look:
    """The recording's chunks at one moment."""

    def __init__(self, session_id, end, own_from):
        rows = NodeTranscriptChunk.query.with_entities(
            NodeTranscriptChunk.chunk_index, NodeTranscriptChunk.status,
            NodeTranscriptChunk.created_at,
        ).filter(NodeTranscriptChunk.session_id == session_id).all()
        by_status = {}
        for number, status, _came in rows:
            by_status.setdefault(status, []).append(number)
        self.stored = sorted(by_status.get("stored", ()))
        self.working = sorted(by_status.get("pending", [])
                              + by_status.get("processing", []))
        self.counts = (len(by_status.get("completed", ())),
                       len(by_status.get("failed", ())),
                       len(self.stored), len(self.working))
        self.last_came = max(
            (came.replace(tzinfo=timezone.utc).timestamp()
             for _n, _s, came in rows if came is not None), default=None)
        numbers = {number for number, _s, _c in rows}
        self.missing, self.gaps = _not_there(session_id, numbers, end,
                                             own_from)
        self.stuck = self.complete = False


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
