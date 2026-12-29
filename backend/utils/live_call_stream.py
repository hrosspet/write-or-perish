"""A call's reply as the page follows it (GET /api/call/reply/<id>):
its text, the parts of its speech, and its end, as server-sent events.

The words and the sound are read from the database. The task that writes
the reply says "look again" through Redis at every change (live_call.wake:
a message without content), so an event leaves within a few milliseconds
of its commit; without a wake-up the stream looks once a second.
"""
import time

from backend.extensions import db
from backend.models import TTSChunk
from backend.utils import voice_timing
from backend.utils.encryption import decrypt_content
from backend.utils.live_call import (
    RUNNING, WakeUps, is_promised, outcome_of, place_after, reply_nodes,
    reply_text, step_text,
)

LONGEST_WAIT = 1.0
HEARTBEAT_SECONDS = 15
# The page opens the stream again where it ended (Last-Event-ID).
MAX_STREAM_SECONDS = 15 * 60
FAILED_TEXT = "Loore couldn't answer this time. Your entry is saved."
GONE_TEXT = "This reply is no longer there."


class ReplyView:
    """One stream's reading of a reply: ``look()`` gives the events that
    are new since the last look; ``over`` is True after the last one."""

    def __init__(self, reply_id, user_id, after=-1):
        self.reply_id = reply_id
        self.user_id = user_id
        self.over = False
        self._after = after
        self._text = ""
        self._promised = False

    def look(self):
        """New events, as (name, data, id or None)."""
        nodes = reply_nodes(self.reply_id, self.user_id)
        if not nodes:
            self.over = True
            outcome = outcome_of(self.reply_id, self.user_id)
            if outcome == "listening":
                return [("listening", {}, None)]
            if outcome == "until_stop":
                return [("listening", {"until_stop": True}, None)]
            return [("failed", {"error": GONE_TEXT, "gone": True}, None)]
        events = []
        text = reply_text([step_text(n) for n in nodes])
        if text and text != self._text:
            if not self._text:
                voice_timing.mark(self.reply_id, "text_sent")
                self._promised = is_promised(self.reply_id)
            self._text = text
            events.append(("text", {"text": text, **self._promise()}, None))
        for index, chunk in enumerate(self._parts(nodes)):
            if index <= self._after:
                continue
            self._after = index
            if index == 0:
                voice_timing.mark(self.reply_id, "part_sent")
            events.append(("part", {
                "index": index, "url": chunk.audio_url,
                "seconds": chunk.duration,
                "text": decrypt_content(chunk.spoken_text) or "",
            }, index))
        events += self._end(nodes, text)
        return events

    def _promise(self):
        """At Stop Loore prepares what this answer says it will
        (live_call_text.AT_STOP)."""
        return {"at_stop": True} if self._promised else {}

    @staticmethod
    def _parts(nodes):
        """The parts that can be played, in the order they are said. Steps
        are spoken one after the other, so a part never comes before one
        that was sent."""
        order = {n.id: i for i, n in enumerate(nodes)}
        chunks = TTSChunk.query.filter(
            TTSChunk.node_id.in_(list(order)),
            TTSChunk.status == "completed").all()
        return sorted(chunks, key=lambda c: (order[c.node_id], c.chunk_index))

    def _end(self, nodes, text):
        last = nodes[-1]
        if last.llm_task_status == "failed":
            self.over = True
            return [("failed", {"error": last.llm_task_error or FAILED_TEXT,
                                "parent_id": place_after(nodes)}, None)]
        if (last.llm_task_status in RUNNING
                or last.continuation_node_id is not None
                or any(n.tts_task_status in RUNNING for n in nodes)):
            return []
        self.over = True
        self._promised = is_promised(self.reply_id)
        return [("done", {
            "text": text, "parent_id": place_after(nodes),
            "speech": all(n.tts_task_status == "completed" for n in nodes),
            **self._promise(),
        }, None)]


def _message(name, data, event_id=None):
    from backend.routes.sse import format_sse_message
    message = format_sse_message(data, event=name)
    return message if event_id is None else f"id: {event_id}\n{message}"


def reply_events(app, reply_id, user_id, after=-1):
    """The stream's messages (a generator, run outside the request)."""
    wakeups = None
    view = ReplyView(reply_id, user_id, after)
    started = spoke = time.monotonic()
    try:
        with app.app_context():
            wakeups = WakeUps(reply_id)
        while True:
            with app.app_context():
                try:
                    events = view.look()
                finally:
                    db.session.rollback()
            for name, data, event_id in events:
                yield _message(name, data, event_id)
            now = time.monotonic()
            if view.over or now - started > MAX_STREAM_SECONDS:
                return
            if events:
                spoke = now
            elif now - spoke > HEARTBEAT_SECONDS:
                spoke = now
                yield ": still here\n\n"
            wakeups.wait(LONGEST_WAIT)
    finally:
        if wakeups is not None:
            wakeups.close()
