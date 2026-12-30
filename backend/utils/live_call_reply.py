"""A call's reply inside the task that writes every reply
(tasks/llm_completion.generate_llm_response, docs/LIVE-CALL.md): a call's
settings, its stop, and what is left to do when it ends.

A call's reply can end at any moment: the person speaks over it
(live_call.stop_reply), or goes on with their own words
(live_call.remove_reply). The route that does it changes the rows, under
their lock, and commits; then it leaves a sign in Redis. From then on the
rows are no longer the task's: it finds the sign within STOP_LOOK_SECONDS,
or, before it writes anything, the rows changed (``own``), raises
CallStopped and only cleans up after itself.
"""
import logging
import queue
import threading
import time
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import APICostLog, Node
from backend.utils.live_call import (
    CALL_MARKER, RUNNING, CallState, _mark_removed, _others_under, drop_speech,
    lock_reply, outcome_of, promise_change, purge_removed, set_outcome,
    stop_requested, wake,
)

logger = logging.getLogger(__name__)

# How often the task looks whether its reply is to stop.
STOP_LOOK_SECONDS = 0.05
# INTRODUCED HEURISTIC: the first part of the speech is cut at the first
# end of a sentence after this many characters (Voice: 80).
FIRST_PART_CHARS = 40
# Once this much is written and no sentence has ended with that many
# characters, the first part ends with a clause (_clause_boundary): a long
# first sentence costs time twice, until it is written and while it is
# made into speech. INTRODUCED CONSTANT (the coordinator's, 2026-12-22).
FIRST_CLAUSE_AFTER_CHARS = 60
# How often the text written so far is stored for the page (Voice: 0.5 s).
TEXT_WRITE_SECONDS = 0.15
# INTRODUCED HEURISTIC: what a stopped model call has written, when the
# provider had no time to say: this many tokens for each second since its
# first event, thinking included (Opus 5.5 writes 60 to 80 a second).
OUTPUT_TOKENS_PER_SECOND = 80
# After "[listening]" the call may end by itself for this long, so that its
# exact use is known; then it is cut.
PATIENCE_SECONDS = 1.0
# How long the end of the task waits for a stopped model call to end and
# write its cost row. It ends by itself also later.
LAST_WAIT_SECONDS = 3.0

# The model call runs in a thread of its own, so that a stop does not wait
# for the provider's next word. Tests set False: their in-memory database
# is invisible to a second thread.
MODEL_CALL_THREADED = True

CALL_MODE = "call"


class CallStopped(BaseException):
    """The reply is over before its end: ``stopped`` (or removed) by the
    person, or the model has nothing to say yet (``listening``) or until
    they press Stop (``until_stop``). Not an Exception, so that nothing that handles failures (a retry, the mark
    "failed", the note of a cut-off reply) takes it for one."""

    def __init__(self, reason="stopped"):
        super().__init__(reason)
        self.reason = reason


# The reasons of the model's own.
NOTHING_TO_SAY = ("listening", "until_stop")


class _Left(BaseException):
    """Ends a model call nobody waits for any more, in its thread."""


def call_tools(config):
    """The tools of a call: the ones that read. Taken from the list every
    reply gets, so a tool that is switched off is off in a call too. The
    warm-up sends the same list (the tools are the first thing in the
    provider's cache)."""
    from backend.tasks.llm_completion import (
        RETRIEVAL_TOOLS, gated_voice_tools)
    return [t for t in gated_voice_tools(config)
            if t.get("name") in RETRIEVAL_TOOLS]


def call_effort(config, model_id):
    """LIVE_CALL_EFFORT for a model that takes an effort, else None."""
    model = config["SUPPORTED_MODELS"].get(model_id) or {}
    if not model.get("lowest_effort"):
        return None
    return config.get("LIVE_CALL_EFFORT") or None


# ── What one model call used ─────────────────────────────────────────────

class _Usage:
    """What a model call has used so far, read from its events: Anthropic
    says the input at the start (message_start) and the output at the end
    (message_delta); OpenAI says everything at the end."""

    def __init__(self):
        self.started = None
        self.input = None
        self.output = 0
        self.chars = 0

    def note(self, event):
        if self.started is None:
            self.started = time.monotonic()
        kind = getattr(event, "type", None)
        if kind == "message_start":
            usage = getattr(event.message, "usage", None)
            if usage is not None:
                self.input = {k: getattr(usage, k, 0) or 0 for k in (
                    "input_tokens", "cache_read_input_tokens",
                    "cache_creation_input_tokens")}
        elif kind == "message_delta":
            usage = getattr(event, "usage", None)
            self.output = getattr(usage, "output_tokens", 0) or 0

    def response(self, prompt_chars, user_id, model_id):
        """The use so far as a response dict (utils/cost), or None when
        the provider had not begun."""
        if self.started is None:
            return None
        output = self.output or max(
            round((time.monotonic() - self.started)
                  * OUTPUT_TOKENS_PER_SECOND), self.chars // 4, 1)
        return {**(self.input or _estimated_input(
            prompt_chars, user_id, model_id)), "output_tokens": output}


def _estimated_input(prompt_chars, user_id, model_id):
    """The input of a stopped call whose provider only tells it at the
    end: the characters sent, at the tokens for each character and the
    cached share of the person's last reply by this model within an hour
    (else a token for 4 characters, nothing cached)."""
    last = (APICostLog.query.filter(
        APICostLog.user_id == user_id, APICostLog.model_id == model_id,
        APICostLog.request_type == "conversation",
        APICostLog.prompt_chars > 0, APICostLog.input_tokens > 0,
        APICostLog.created_at > datetime.utcnow() - timedelta(hours=1))
        .order_by(APICostLog.id.desc()).first())
    if last is None:
        return {"input_tokens": (prompt_chars or 0) // 4}
    tokens = round((prompt_chars or 0) * last.input_tokens
                   / last.prompt_chars)
    return {"input_tokens": tokens, "cached_tokens": round(
        tokens * (last.cache_read_tokens or 0) / last.input_tokens)}


class _ModelCall:
    """One model call in its own thread. Its listener's events come to the
    task's thread through ``events``; whoever is last pays: the task when
    it takes the result, else this thread."""

    def __init__(self, app, call, charge):
        self.events = queue.SimpleQueue()
        self.usage = _Usage()
        self._charge = charge
        self._lock = threading.Lock()
        self._left_at = None
        self._patience = 0
        self._result = None
        self._ended = False
        self.thread = threading.Thread(
            target=self._run, args=(app, call), daemon=True,
            name="live-call-model")

    # ── in the call's thread ────────────────────────────────────────────
    def on_event(self, event):
        self.usage.note(event)
        if (self._left_at is not None
                and time.monotonic() - self._left_at >= self._patience):
            raise _Left()

    def on_text(self, text):
        self.usage.chars += len(text)
        self.events.put(("text", text))

    def on_tool_call(self, name):
        self.events.put(("tool", name))

    def on_restart(self):
        answer = queue.SimpleQueue()
        self.events.put(("restart", answer))
        while True:
            if self._left_at is not None:
                raise _Left()
            try:
                return answer.get(timeout=STOP_LOOK_SECONDS)
            except queue.Empty:
                continue

    def _run(self, app, call):
        with app.app_context():
            try:
                self._end("done", call(self))
            except _Left:
                self._end("left", None)
            except BaseException as e:  # noqa: BLE001 - raised in the task
                self._end("error", e)
            finally:
                db.session.remove()

    def _end(self, kind, value):
        with self._lock:
            self._ended = True
            self._result = value if kind == "done" else None
            left = self._left_at is not None
        if left:
            if kind != "error":
                self._charge(self._result, self.usage)
        else:
            self.events.put((kind, value))

    # ── in the task's thread ────────────────────────────────────────────
    def leave(self, patience=0):
        """Nobody waits for the result any more: the call ends at its next
        event (after *patience* seconds), and is charged."""
        with self._lock:
            if self._left_at is not None:
                return
            self._patience = patience
            self._left_at = time.monotonic()
            unpaid = self._ended and self._result is not None
        if unpaid:
            self._charge(self._result, self.usage)


class _Inline:
    """The same in the task's own thread (tests)."""

    def __init__(self, take, check):
        self.usage = _Usage()
        self._take = take
        self._check = check

    def on_event(self, event):
        self.usage.note(event)

    def on_text(self, text):
        if self.usage.started is None:
            self.usage.started = time.monotonic()
        self.usage.chars += len(text)
        self._check()
        self._take("text", text)

    def on_tool_call(self, name):
        self._take("tool", name)

    def on_restart(self):
        return self._take("restart", None)


# ── The reply ────────────────────────────────────────────────────────────

# The engines whose first part may end inside a sentence. "speech": the
# silence at that seam is shortened (tasks/tts.SpeechAsReceived). "azure":
# its parts always have 0.5 s between them (utils/speech_parts.finish).
# Measured on five first sentences of real answers, 2026-12-29: read as a
# whole the voice pauses 0.1 to 0.8 s at that place, 0.4 in the middle, and
# the pitch of the two parts there is within 2 semitones of the whole's.
# The first sound of a long sentence comes about a second sooner.
SPLIT_SENTENCE_ENGINES = ("speech", "azure")


def first_clause_after(app):
    """FIRST_CLAUSE_AFTER_CHARS with the engines whose seam was measured,
    None with another one."""
    engine = app.config.get("TTS_ENGINE") or "speech"
    return (FIRST_CLAUSE_AFTER_CHARS if engine in SPLIT_SENTENCE_ENGINES
            else None)


class CallReply:
    """A call's reply in the task that writes it. *settings*: the task's
    ``call`` argument, ``{"started": iso, "silent": bool}``, and "then":
    what follows this answer (utils/reflection_live)."""

    def __init__(self, app, llm_node, user_id, model_id, settings):
        from backend.utils.encryption import dek_of, new_dek
        from backend.utils.tool_meta import get_tool_meta_entry
        self._app = app
        self.reply_id = llm_node.id
        self.user_id = user_id
        self.model_id = model_id
        self.started = datetime.fromisoformat(settings["started"])
        self.silent = bool(settings.get("silent"))
        self.then = settings.get("then")
        self.effort = call_effort(app.config, model_id)
        # The call's data key, from the row the web server made.
        self.dek = dek_of(llm_node.content) or new_dek()
        self.first_part_chars = FIRST_PART_CHARS
        self.first_clause_after = first_clause_after(app)
        self.text_write_seconds = TEXT_WRITE_SECONDS
        # Set before each model call, for the cost of one that is stopped.
        self.prompt_chars = None
        # The result of a model call that ended by itself, until its usual
        # cost row is written. A reply that is stopped before that is
        # charged by clean_up.
        self.unpaid = None
        # The reply's nodes this task writes, in order.
        self.steps = [llm_node.id]
        self._marker = get_tool_meta_entry(llm_node, CALL_MARKER)
        self._removed = []
        self._stopped = False
        # Whether the thread's prompt has any tools (the first reflection's
        # has none). Set by the task, before the model is asked.
        self.tools = True
        self._promised = False
        self._looked = 0.0
        self._calls = []

    # ── may it go on? ───────────────────────────────────────────────────
    def is_stopped(self):
        """Whether the reply is to stop; asks Redis at most every
        STOP_LOOK_SECONDS. Also asked by the speech thread."""
        if self._stopped:
            return True
        now = time.monotonic()
        if now - self._looked < STOP_LOOK_SECONDS:
            return False
        self._looked = now
        if stop_requested(self.reply_id):
            self._stopped = True
        return self._stopped

    def check(self):
        if self.is_stopped():
            raise CallStopped()

    def own(self, node):
        """Before anything is written to *node*: lock its row and see that
        it is still this task's. The caller commits soon."""
        from backend.utils.node_deletion import lock_node
        locked = lock_node(node.id)
        if (locked is None or locked.deleted_at is not None
                or locked.llm_task_status != "processing"):
            db.session.rollback()
            self._stopped = True
            raise CallStopped()

    def lost(self, node_id):
        """Whether *node_id* is no longer this task's to mark (asked when
        something failed: a failure of a reply that was stopped meanwhile
        is none)."""
        try:
            db.session.rollback()
            node = db.session.get(Node, node_id, populate_existing=True)
            return (node is None or node.deleted_at is not None
                    or node.llm_task_status not in RUNNING)
        except Exception:  # noqa: BLE001 - then it is marked failed
            db.session.rollback()
            return False

    def begin(self):
        """Take the reply up. False when it was stopped or removed before
        the task came to it."""
        from backend.utils.node_deletion import lock_node
        node = lock_node(self.reply_id)
        if (node is None or node.deleted_at is not None
                or node.llm_task_status not in RUNNING):
            db.session.rollback()
            self._stopped = True
            return False
        node.llm_task_status = "processing"
        node.llm_task_progress = 10
        db.session.commit()
        return True

    def wake(self):
        """Tell the page's stream that something was committed."""
        wake(self.reply_id)

    def promise(self):
        """The answer says that Loore prepares a change at Stop. Known
        before its first word reaches the page. Without tools there is no
        change to prepare: the mark is only left out."""
        if self.tools and not self._promised:
            self._promised = True
            promise_change(self.reply_id)

    def sleep(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self.check()
            time.sleep(STOP_LOOK_SECONDS)

    # ── what the model reads ────────────────────────────────────────────
    def first_entry(self, node_chain):
        """The first entry of this call in *node_chain*: the call's note
        goes in front of it, on every turn at the same place."""
        for node in node_chain:
            if (node.node_type == "user" and node.llm_model is None
                    and node.created_at is not None
                    and node.created_at >= self.started
                    and node.get_prompt_key() is None):
                return node.id
        return None

    def render_key(self, root):
        """Where the warm-up at the call's start left the text of *root*,
        when it is this call's own first node, unchanged since; else
        None."""
        from backend.utils.prompt_cache import call_render_key
        if not (root.created_at == root.updated_at == self.started):
            return None
        return call_render_key(self.user_id, self.started,
                               root.context_artifacts)

    def note(self, user_tz):
        """The call's note, dated at the call's start: the same bytes on
        every turn of the call."""
        from datetime import timezone
        from backend.utils.live_call_text import call_note
        from backend.utils.timefmt import local_stamp
        stamp = local_stamp(self.started.replace(tzinfo=timezone.utc),
                            user_tz)
        return {"role": "user", "content": [
            {"type": "text", "text": f"{stamp} {call_note(self.tools)}"}]}

    def tool_meta(self, node, entries):
        """*entries* for *node*'s tool record, with the mark of the call
        on the reply's first node."""
        mark = [self._marker] if (
            self._marker and node.id == self.reply_id) else []
        return mark + list(entries or [])

    # ── the model call ──────────────────────────────────────────────────
    def model_call(self, call, reply):
        """``call(listener)``, its text and tool calls passed on to
        *reply* (a ReplyStream) in this thread. A stop ends it within
        STOP_LOOK_SECONDS (CallStopped); what it used until then is
        charged."""
        def take(kind, value):
            if kind == "text":
                reply.on_text(value)
            elif kind == "tool":
                reply.on_tool_call(value)
            elif kind == "restart":
                return reply.on_restart()
            return None

        if not MODEL_CALL_THREADED:
            listener = _Inline(take, self.check)
            try:
                self.check()
                result = call(listener)
            except CallStopped:
                db.session.rollback()
                self._charge(None, listener.usage)
                raise
            self.unpaid = result
            reply.finish()
            return result

        self.check()
        running = _ModelCall(self._app, call, self._charge)
        self._calls.append(running)
        running.thread.start()
        patience = 0
        try:
            while True:
                self.check()
                try:
                    kind, value = running.events.get(
                        timeout=STOP_LOOK_SECONDS)
                except queue.Empty:
                    continue
                if kind == "done":
                    # From here the task pays: its usual cost row, or
                    # clean_up when the reply is stopped before that.
                    running = None
                    self.unpaid = value
                    reply.finish()
                    return value
                if kind == "error":
                    running = None
                    raise value
                answer = take(kind, value)
                if kind == "restart":
                    value.put(answer)
        except CallStopped as stop:
            patience = (PATIENCE_SECONDS if stop.reason in NOTHING_TO_SAY
                        else 0)
            raise
        finally:
            if running is not None:
                db.session.rollback()
                running.leave(patience)

    def _charge(self, response, usage):
        """The cost row of a model call that was stopped. Commits."""
        from backend.utils.cost import llm_cost_log_fields
        try:
            response = response or usage.response(
                self.prompt_chars, self.user_id, self.model_id)
            if response is None:
                return
            db.session.add(APICostLog(
                user_id=self.user_id, model_id=self.model_id,
                request_type="conversation",
                **llm_cost_log_fields(self.model_id, response)))
            db.session.commit()
        except Exception:  # noqa: BLE001 - never in the way of the call
            db.session.rollback()
            logger.exception("Live call: the cost of a stopped reply (%s) "
                             "was not recorded", self.reply_id)

    # ── its end ─────────────────────────────────────────────────────────
    def stopped(self, stop, speech_turn):
        """The reply ended early: the task's result. The rest is done once
        the speech has stopped (``clean_up``)."""
        db.session.rollback()
        if stop.reason in NOTHING_TO_SAY:
            self._nothing_said(speech_turn, stop.reason)
        logger.info("Live call: reply %s ended early (%s)", self.reply_id,
                    stop.reason)
        return {"llm_node_id": self.reply_id, "status": "cancelled",
                "reason": stop.reason}

    def _nothing_said(self, speech_turn, reason):
        """The model waits for more, or until Stop: the node that would
        hold the answer goes. It is the whole reply, or, after a step that
        looked something up, only what would have come after it."""
        nodes = lock_reply(self.reply_id, self.user_id)
        last = nodes[-1] if nodes else None
        if (last is None or last.id != self.steps[-1]
                or last.llm_task_status != "processing"):
            db.session.rollback()       # stopped by the person meanwhile
            return
        if speech_turn is not None:
            speech_turn.forget(last.id)
        if _others_under([last]):
            # Written under in another window: it stays, without words.
            last.llm_task_status = "cancelled"
            last.streaming_content = None
            db.session.commit()
            self.wake()
            return
        _mark_removed(last, datetime.utcnow())
        self._removed.append(last.id)
        if len(nodes) > 1:
            nodes[-2].continuation_node_id = None
        else:
            set_outcome(self.reply_id, self.user_id, reason)
        if reason == "until_stop" and self._marker:
            # Stop then brings the usual reply to all of it.
            CallState.of(self._marker["call"]).put(until_stop=1)
        db.session.commit()
        self.wake()

    def clean_up(self):
        """The task's last act, after the speech thread has stopped or was
        told to: removed nodes go, with their sound; an interrupted reply
        whose sound was not finished keeps none of it."""
        if self.unpaid is not None:
            db.session.rollback()
            self._charge(self.unpaid, None)
            self.unpaid = None
        try:
            db.session.rollback()
            db.session.expire_all()
            gone = outcome_of(self.reply_id, self.user_id) is not None
            for node_id in self.steps:
                node = db.session.get(Node, node_id)
                if node is None:
                    continue
                if node.deleted_at is not None:
                    # Removed by the call; not one the person deleted,
                    # which waits in the bin as any other.
                    if node_id not in self._removed and (
                            gone or outcome_of(node_id, self.user_id)):
                        self._removed.append(node_id)
                elif self.is_stopped() and node.tts_task_status in RUNNING:
                    drop_speech(node_id)
            db.session.rollback()
            purge_removed(sorted(self._removed))
        except Exception:  # noqa: BLE001 - the reply itself is saved
            db.session.rollback()
            logger.exception("Live call: cleaning up after reply %s failed",
                             self.reply_id)
        self.wake()
        for running in self._calls:
            running.thread.join(LAST_WAIT_SECONDS)
