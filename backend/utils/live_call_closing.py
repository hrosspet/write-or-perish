"""The end of a live conversation (docs/LIVE-CALL.md, "Stop"): the closing
turn. After Stop the reflection is done for the person. Loore makes one more
turn: first its closing words, which are read aloud, then, in silence, the
housekeeping (notes, proposals, what it promised).

It is a reply like any other, in the task that writes every reply, with a
mark on its node (CLOSING_MARKER). What is its own:

- ``is_closing``: whether Stop brings it or the usual Voice reply;
- ``ClosingReply``, in the task. All of it is one node, however often the
  model calls tools: the words of its first text, and what the tools did.
  Its speech ends with the words, not with the tools. What the model writes
  after a tool is dropped, unless it is a proposal. When there is nothing to
  say and nothing was done, the node goes away;
- the place in the thread. The person may press Record while it is still
  being written. What they say then goes under it (``place_below``), and up
  to what it stood under if it goes away. A page that still names the node
  that is gone is understood (``remembered_place``).
"""
import json
import logging
import re
import time
from datetime import datetime

from backend.extensions import db
from backend.models import Draft, Node
from backend.utils import language_marks
from backend.utils.live_call import (
    PENDING_REPLY, RUNNING, CallState, _mark_removed, call_of_reply,
    last_said, lock_reply, place_of_gone, purge_removed, quiet_update,
    remember_place, reply_nodes, step_text,
)
from backend.utils.live_call_text import (
    ClosingGate, closing_text, says_nothing,
)
from backend.utils.llm_stream import ReplyStream

logger = logging.getLogger(__name__)

# The mark on the node of a closing turn (Node.tool_calls_meta; no page shows
# an entry whose name begins with "_"): {"call", "aloud"}.
CLOSING_MARKER = "_closing"
# Peter, 30 December 2026.
CLOSING_EFFORT = "medium"
# INTRODUCED HEURISTIC: how long the closing turn waits for the end of the
# answer that Stop has interrupted. The page asks for both at the same time.
ANSWER_ENDS_WITHIN = 5.0


def closing_effort(config, model_id):
    """CLOSING_EFFORT for a model that takes an effort, else None."""
    model = config["SUPPORTED_MODELS"].get(model_id) or {}
    return CLOSING_EFFORT if model.get("lowest_effort") else None


def new_mark(config, call_id):
    """The mark of a closing turn that is about to be made. *aloud*: its
    words are to be spoken (LIVE_CALL_END_ALOUD)."""
    return {"name": CLOSING_MARKER, "call": call_id,
            "aloud": bool(config.get("LIVE_CALL_END_ALOUD", True))}


def closing_mark(node):
    """The mark of *node*, or None when it is no closing turn. Read from the
    names beside the sealed record: most nodes are none, and nothing of those
    is decrypted."""
    if (node is None or node.node_type != "llm"
            or not node.tool_calls_meta_stored):
        return None
    from backend.utils.tool_meta import get_tool_meta_entry
    from backend.utils.tool_record import shown_exactly
    names = shown_exactly(node.tool_calls_meta_stored)
    if names is not None and not any(
            isinstance(m, dict) and m.get("name") == CLOSING_MARKER
            for m in names):
        return None
    return get_tool_meta_entry(node, CLOSING_MARKER)


def closing_fields(node):
    """What an app is told of the reply to Stop: {"closing", "aloud"}."""
    mark = closing_mark(node)
    if mark is None:
        return {"closing": False}
    return {"closing": True, "aloud": bool(mark.get("aloud"))}


def has_words(node):
    """Whether something is written in the closing turn's *node* already,
    also while its tools still run."""
    return (node.get_content() or "").strip() not in ("", PENDING_REPLY)


def words_so_far(node):
    """What is written in a closing turn's *node*, or None."""
    if has_words(node):
        return node.get_content()
    return node.get_streaming_content() or None


# ── Which reply Stop brings ──────────────────────────────────────────────

def _was_heard(node):
    """Whether the person heard something of the answer *node*."""
    return node.heard_chars != 0 and bool(step_text(node))


def is_closing(call, place):
    """Whether Stop in *call* brings the closing turn: Loore has answered in
    it, above *place* (the entry Stop has written, or where one would go),
    and the person heard something of it. Never when they asked Loore only
    to listen: then all of it is still unanswered."""
    if CallState(call).get("until_stop"):
        return False
    node = place
    while (node is not None and node.human_owner_id == call.user_id
            and node.created_at >= call.started):
        if (node.deleted_at is None and call_of_reply(node) == call.id
                and _was_heard(node)):
            return True
        node = db.session.get(Node, node.parent_id) if node.parent_id else None
    return False


def remember_closing(state, reply_id, place_id):
    """Stop in the call of *state* has brought the closing turn *reply_id*
    (None: it was left out) under *place_id*. For a page that asks later
    (call_recording.stop_fields, saved_as)."""
    state.put(closing=reply_id or 0, closed_under=place_id or 0)


def remembered_closing(state):
    """What remember_closing noted: (reply id, place id), 0 for none; None
    when Stop brought no closing turn."""
    if state.get("closing") is None:
        return None
    return int(state.get("closing")), int(state.get("closed_under") or 0)


def has_tools(node_id, user_id):
    """Whether Loore can note something down, or prepare a change, in the
    thread of *node_id*: not in a first reflection, before or after the free
    period's start."""
    from backend.utils.session_helpers import chain_has_toolless_prompt
    from backend.utils.thread_tree import thread_root_of
    root_id = thread_root_of([node_id]).get(node_id) if node_id else None
    root = db.session.get(Node, root_id) if root_id else None
    return (root is None or root.human_owner_id != user_id
            or not chain_has_toolless_prompt([root]))


def _below(node):
    return Node.query.filter(
        Node.parent_id == node.id, Node.deleted_at.is_(None)).order_by(
        Node.id).all()


def closing_under(place, call):
    """The closing turn of *call* that stands directly under *place*, or
    None: a repeated Stop finds it."""
    for node in _below(place):
        mark = closing_mark(node)
        if mark is not None and mark.get("call") == call.id:
            return node
    return None


def is_leaf(place):
    """Whether nothing was written under *place* yet."""
    return not _below(place)


# ── What is said next stands below it ────────────────────────────────────

def below_closing(place, user_id):
    """The closing turn under *place*, also one that is still being written;
    *place* itself without one, or when it failed before it had a word. None
    for none."""
    if place is None:
        return None
    closing = next((n for n in reversed(_below(place))
                    if n.human_owner_id == user_id
                    and closing_mark(n) is not None), None)
    if closing is None:
        return place
    return last_said(reply_nodes(closing.id, user_id)) or place


def place_below(place, user_id):
    """Where the next entry goes when it would go under *place*: under the
    closing turn of the conversation that ended there. The row is locked, so
    that the closing turn moves the entry if it goes away. Commits
    nothing."""
    from backend.utils.node_deletion import lock_node
    tip = below_closing(place, user_id)
    if tip is None or tip.id == place.id:
        return place
    locked = lock_node(tip.id)
    if locked is not None and locked.deleted_at is None:
        return locked
    # It went away at that moment.
    return db.session.get(Node, place.id)


def remembered_place(node_id, user_id):
    """*node_id*, or the place that is meant by it: what a closing turn that
    had nothing to say stood under; the last step with words of an answer in
    a live conversation, which an app knows by its first step. As a request
    names it: anything that is no id comes back as it is."""
    try:
        known = int(node_id)
    except (TypeError, ValueError):
        return node_id
    if isinstance(node_id, bool) or not 0 < known < 2 ** 63:
        return node_id
    node = db.session.get(Node, known)
    if node is None:
        return place_of_gone(known, user_id) or node_id
    if (node.continuation_node_id is not None and node.deleted_at is None
            and node.human_owner_id == user_id
            and call_of_reply(node) is not None):
        said = last_said(reply_nodes(known, user_id))
        return said.id if said is not None else node_id
    return node_id


def without_unwritten(node_chain):
    """*node_chain* without a closing turn that has no words (yet): the model
    would read their placeholder as its own words. A new conversation may
    have begun under it."""
    return [node for node in node_chain
            if closing_mark(node) is None or has_words(node)]


# ── In the task that writes it ───────────────────────────────────────────

def _wait_for_answer(node):
    """Stop has interrupted an answer above *node* that is still being
    written, and the request that ends it may come after this one: wait until
    its text is there, so that the model reads what was said."""
    while node is not None and node.node_type != "llm":
        node = db.session.get(Node, node.parent_id) if node.parent_id else None
    if node is None or call_of_reply(node) is None:
        return
    deadline = time.monotonic() + ANSWER_ENDS_WITHIN
    while node.llm_task_status in RUNNING and time.monotonic() < deadline:
        db.session.rollback()
        time.sleep(0.2)
        db.session.refresh(node)


class ClosingStream(ReplyStream):
    """The listener of the model call that writes the closing words: they are
    shown and spoken while they are written, and nothing else is
    (live_call_text.ClosingGate). The voice has a gate of its own: its text
    says which language a passage is in (language_marks.tagged)."""

    def _new_gate(self):
        self._voice_gate, self._to_speak = ClosingGate(), ""
        self._begun = False
        return ClosingGate()

    def on_text(self, text):
        self._pass_on(*self._without_marks(text))

    def _pass_on(self, text, spoken, over=False):
        self._parts.append(text)
        shown = self._gate.feed(text, over)[0]
        if shown:
            self._begun = True
            self._writer_call("feed", shown)
        self._to_speak += self._voice_gate.feed(
            spoken if self._tell_language else text, over)[1]
        # Not before it is known that there is something to say.
        if self._begun and self._to_speak:
            self._speech_call("feed", self._to_speak)
            self._to_speak = ""

    def finish(self, cut=False):
        """The model call, or the text before its first tool call, is over."""
        self._pass_on(*(self._marks.close(cut) if self._marks is not None
                        else ("", "")), over=True)
        self._writer_call("flush")

    def on_tool_call(self, name):
        self.finish()
        if self.text.strip():
            self._speech_call("close")

    def cut_off(self, note=None):
        """The provider failed in the middle of the words: they stay as they
        are, nothing is said about it, and nothing is noted down."""
        return super().cut_off("")


# Where a proposal begins in a text (llm_completion._is_proposal).
_CARD_START = re.compile(r"^(?:###\s|:::share\b)", re.M | re.I)


class ClosingReply:
    """The closing turn in the task that writes it. *is_proposal*(text):
    whether the text holds a proposal the thread shows as a card."""

    def __init__(self, llm_node, user_id, config, model_id, is_proposal):
        self.node_id = llm_node.id
        self._user_id = user_id
        self._mark = closing_mark(llm_node) or new_mark(config, None)
        self._is_proposal = is_proposal
        self.effort = closing_effort(config, model_id)
        # The model has written its first text, or NOTHING_TO_ADD.
        self.is_said = False
        self.text = ""
        self._marked = ""       # the same as it is stored (language_marks)
        self.words = ""         # what of it is spoken
        self._tell_language = False
        # What the tools did, over all rounds.
        self.calls = []
        self.results = []
        # The versions of artifacts that are pinned to the node already.
        self.pinned = set()
        # What marks the node as written from texts with a licence of their
        # own (generate_llm_response), once that is known.
        self.mark_written_from = None

    @property
    def aloud(self):
        return bool(self._mark.get("aloud"))

    def begin(self, parent_node):
        _wait_for_answer(parent_node)

    def stream(self, node, canonicalize, speech, show, tell_language=False):
        """The listener of the next model call, None when nothing of it is
        to be shown or spoken."""
        self._tell_language = tell_language
        if self.is_said:
            return None
        return ClosingStream(node, canonicalize, speech=speech, show=show,
                             tell_language=tell_language)

    def take(self, text, over=False, raw=None):
        """The text of one model call: the first one is what is said; of a
        later one only a proposal is kept. *over*: none comes after it.
        *raw*: the text with its language marks."""
        said = closing_text(text)
        raw = text if raw is None else raw
        if self.is_said or says_nothing(text):
            self.is_said = True
            if self._is_proposal(said):
                card = said[_CARD_START.search(said).start():]
                self.text = f"{self.text}\n\n{card}".strip()
                self._marked = (f"{self._marked}\n\n"
                                f"{language_marks.carried(raw, card)}").strip()
        elif said:
            self.is_said = True
            self.text = said
            self._marked = language_marks.carried(raw, said)
            gate = ClosingGate()
            self.words = gate.feed(said, over=True)[1].strip()
        self.is_said = self.is_said or over

    def acted(self, tool_calls, results):
        self.calls += tool_calls
        self.results += results

    def _has_acted(self):
        """Whether it did something with a tool, or tried to: more than
        looking something up."""
        from backend.tasks.llm_completion import RETRIEVAL_TOOLS
        return any(r.get("name") not in RETRIEVAL_TOOLS for r in self.results)

    def is_empty(self):
        return not self.text and not self._has_acted()

    def content(self):
        """The text its node holds, with its language marks. Where only the
        tools did something, what that was, as in any reply; that is not
        spoken."""
        from backend.tasks.llm_completion import _interim_fallback_text
        return self._marked or _interim_fallback_text(self.calls)

    def keep_decisions(self, node):
        """The person may decide on a change that waits while the tools still
        run: what *node*'s record says of it then stays. Locks its row."""
        from backend.utils.node_deletion import lock_node
        if not any(r.get("pending_id") for r in self.results):
            return
        if lock_node(node.id) is None:
            return
        decided = {m["pending_id"]: m
                   for m in json.loads(node.tool_calls_meta or "[]")
                   if isinstance(m, dict) and m.get("pending_id")}
        self.results = [decided.get(r.get("pending_id"), r)
                        for r in self.results]

    def meta(self):
        """Its node's tool record."""
        aloud = self.aloud and (bool(self.words) or not self.is_said)
        return [{**self._mark, "aloud": aloud}] + self.results

    def finish_speech(self, node, dispatch):
        """At the end: whether the usual speech task has to speak it
        (*dispatch*: it wasn't spoken while it was written)."""
        if self.aloud and self.words:
            return dispatch
        node.tts_task_status = node.tts_task_id = None
        return False

    def store(self, node):
        """After a round of tools, with more to come: what there is so far.
        The page shows and plays it while the tools go on. Not committed."""
        from backend.utils.tokens import approximate_token_count
        self.keep_decisions(node)
        if self.mark_written_from is not None:
            self.mark_written_from(node)
        if self.is_said and self.text:
            node.set_content(self._marked)
            node.token_count = approximate_token_count(self.text)
        node.tool_calls_meta = json.dumps(self.meta())
        if self.is_said and not self.words:
            self.finish_speech(node, False)

    def speak(self, speech_turn, over=False):
        """Its words are written, and committed: their speech is complete
        with them, whatever the tools still do. *over*: none come any more."""
        speech = (speech_turn.node(self.node_id)
                  if speech_turn is not None else None)
        if speech is None:
            return
        if self.words:
            if not speech.fed_chars:
                speech.feed(self.words if not self._tell_language
                            else ClosingGate().feed(language_marks.tagged(
                                self._marked), over=True)[1].strip())
            speech.release()
        elif self.is_said or over:
            speech_turn.forget(self.node_id)

    def leave(self, speech_turn=None):
        """There is nothing to say, and nothing was done; or the turn is left
        out. Its node goes, and what the person has said since moves up to
        what it stood under. Commits."""
        if speech_turn is not None:
            speech_turn.forget(self.node_id)
        db.session.rollback()
        nodes = lock_reply(self.node_id, self._user_id)
        if not nodes:
            db.session.rollback()       # deleted by the person meanwhile
            return
        node, above = nodes[0], nodes[0].parent_id
        _mark_removed(node, datetime.utcnow())
        # Waits for an entry that is being written under it.
        db.session.flush()
        _move_below(node.id, above, self._user_id)
        # The recording of a conversation that goes on under it.
        Draft.query.filter_by(parent_id=node.id).update(
            {"parent_id": above}, synchronize_session=False)
        # One that was over with this reply stays over; its page may not
        # have heard of it yet (utils/call_recording.stop_fields).
        from backend.utils.call_recording import CLOSED_QUIETLY
        Draft.query.filter_by(llm_node_id=node.id).update(
            {"llm_node_id": None, "streaming_warning": CLOSED_QUIETLY},
            synchronize_session=False)
        remember_place(node.id, self._user_id, above)
        db.session.commit()
        purge_removed([node.id])
        logger.info("Live call: closing turn %s had nothing to say",
                    self.node_id)

    def failed(self, node, speech_turn):
        """Something went wrong. True when the turn is finished all the same:
        its words are said, or something was done; the rest is left out. If
        not, its node is to be marked as any failed reply is, and what the
        person has said since moves up. Commits."""
        db.session.rollback()
        db.session.refresh(node)
        if node.deleted_at is not None:
            return False
        if self.is_empty():
            node.streaming_content = None
            db.session.flush()
            _move_below(node.id, node.parent_id, self._user_id)
            db.session.commit()
            return False
        self.is_said = True
        self.store(node)
        self.finish_speech(node, False)
        node.set_content(self.content())
        node.streaming_content = None
        node.llm_task_status = "completed"
        node.llm_task_progress = 100
        db.session.commit()
        self.speak(speech_turn, over=True)
        return True


def _move_below(from_id, to_id, user_id):
    """What the person has written under *from_id* goes under *to_id*."""
    moved = [node_id for (node_id,) in db.session.query(Node.id).filter(
        Node.parent_id == from_id, Node.human_owner_id == user_id)]
    for node_id in moved:
        quiet_update(node_id, parent_id=to_id)
    return len(moved)
