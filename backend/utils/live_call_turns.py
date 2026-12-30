"""What a live call writes (docs/LIVE-CALL.md): the person's entries, and
the start of the reply to one. Ordinary Voice entries in an ordinary
Voice thread: private, with the thread's AI usage, and a reply on the
thread's own model, under the checks every reply passes
(llm_nodes.create_llm_placeholder) and the ones Voice adds.

What was said is saved before anything else is asked: a refusal answers
with the entry it keeps.
"""
import logging
from datetime import datetime

from flask import current_app
from sqlalchemy import update

from backend.extensions import db
from backend.models import Node
from backend.utils import voice_timing
from backend.utils.live_call import (
    CALL_MARKER, alive_place, call_key, call_mark, call_of_reply, last_said,
    remember_words, remove_reply, replace_text, reply_nodes,
)
from backend.utils.live_call_closing import (
    has_tools, new_mark, place_below)

logger = logging.getLogger(__name__)

PROMPT_KEY = "voice"
# An entry whose words come from its recording, until they do.
WAITING_FOR_RECORDING = "[Voice note – transcription pending]"


# ── May this call go on? ─────────────────────────────────────────────────

def refusal(user, parent, model_id=None):
    """Why no reply may follow under *parent* (None: a new thread), as
    (body, status), or None: the checks of the start of a Voice recording,
    in their order, with their codes and texts (routes/drafts
    .init_streaming)."""
    from backend.utils.llm_nodes import (
        ai_usage_refused_response, read_only_model_refusal,
        read_only_model_response, voice_turn_model, voice_turn_refusal)
    from backend.utils.spend import spend_cap_response, user_is_capped
    from backend.utils.subscriptions import refuse_billed_call
    from backend.utils.thread_size import (
        thread_length_refusal, thread_too_long_response)
    from backend.utils.tool_approvals import (
        approval_pending_response, waiting_in_thread)
    if user_is_capped(user):
        return _answer(spend_cap_response(user))
    refused = refuse_billed_call(
        user, "reply", thread_id=parent.id if parent is not None else None)
    if refused is not None:
        return _answer(refused)
    refused = voice_turn_refusal(user, parent)
    if refused is not None:
        return _answer(ai_usage_refused_response(refused))
    model_id = model_id or voice_turn_model(parent, user)
    refused = read_only_model_refusal(model_id, parent, new_entry=True)
    if refused is not None:
        return _answer(read_only_model_response(refused))
    if parent is None:
        return None
    waiting = waiting_in_thread(user.id, parent)
    if waiting:
        return _answer(approval_pending_response(waiting))
    too_long = thread_length_refusal(parent, user.id, model_id, user=user)
    if too_long is not None:
        return _answer(thread_too_long_response(too_long))
    return None


def _answer(response):
    """(body, status) of a view's answer."""
    if isinstance(response, tuple):
        return response[0].get_json(), response[1]
    return response.get_json(), response.status_code


# ── Entries ──────────────────────────────────────────────────────────────

def call_entry(entry_id, call):
    """The person's own entry *entry_id* of this call, or None: what they
    said (never a prompt entry or a reply), written since the call began,
    not deleted."""
    if isinstance(entry_id, bool) or not isinstance(entry_id, int):
        return None
    node = db.session.get(Node, entry_id)
    if (node is None or node.node_type != "user"
            or node.user_id != call.user_id
            or node.human_owner_id != call.user_id
            or node.deleted_at is not None
            or node.get_prompt_key() is not None
            or node.created_at is None or node.created_at < call.started):
        return None
    return node


def new_root(call, user, ai_usage):
    """The first node of a new call's thread: the Voice prompt, dated at
    the call's start. The prompt cache warmed at the start was written for
    a node with exactly this date (llm_completion.prewarm_live_call): the
    date is the first thing in the text the model reads."""
    from backend.utils.session_helpers import create_agentic_root
    root = create_agentic_root(user.id, PROMPT_KEY, "private", ai_usage)
    db.session.flush()
    db.session.execute(
        update(Node).where(Node.id == root.id).values(
            created_at=call.started, updated_at=call.started)
        .execution_options(synchronize_session=False))
    db.session.expire(root)
    return root


def _alive_parent(parent, user_id):
    """*parent* with its row locked, so it is not deleted before the
    entry under it is written; a living node above it when it just was."""
    from backend.utils.node_deletion import lock_node
    while parent is not None:
        locked = lock_node(parent.id)
        if locked is not None and locked.deleted_at is None:
            return locked
        parent = alive_place(parent.id, user_id)[0]
    return None


def new_entry(call, user, text, parent, card=None):
    """Write *text* as an entry under *parent* (None: a new thread, started
    from the home page's *card*, "glean"), with a Voice prompt between them
    where the thread has none. Not committed. Returns the entry."""
    from backend.utils.llm_nodes import reply_ai_usage
    from backend.utils.node_split import split_node_into_chain
    from backend.utils.session_helpers import attach_agentic_prompt_under
    from backend.utils.tokens import approximate_token_count
    # The closing text of the conversation before this one stands above it.
    parent = place_below(_alive_parent(parent, user.id), user.id)
    if parent is None:
        from backend.utils.glean import stamp_glean_entry
        ai_usage = user.default_ai_usage or "none"
        parent = new_root(call, user, ai_usage)
        stamp_glean_entry(parent, user, card)
    else:
        ai_usage = reply_ai_usage(parent, user) or "none"
        parent = attach_agentic_prompt_under(
            parent, user.id, PROMPT_KEY, "private", ai_usage) or parent
    entry = Node(
        user_id=user.id, human_owner_id=user.id, parent_id=parent.id,
        node_type="user", privacy_level="private", ai_usage=ai_usage,
        started_from=call_mark(call),
        token_count=approximate_token_count(text))
    entry.set_content(text, dek=call_key(call))
    db.session.add(entry)
    db.session.flush()
    split_node_into_chain(entry)
    remember_words(entry.id, text)
    return entry


def _replaceable_reply(entry, call):
    """What is under *entry*, for going on with it: (True, the id of its
    reply or None) when that is nothing, or only the reply this call
    started; (False, None) when anything else is there."""
    below = Node.query.filter(
        Node.parent_id == entry.id, Node.deleted_at.is_(None)).all()
    if not below:
        return True, None
    if len(below) == 1 and call_of_reply(below[0]) == call.id:
        return True, below[0].id
    return False, None


def go_on_with(entry, call, user, text, recording=False):
    """The person went on with *entry*: its reply is stopped and removed
    (only one this call started, with nothing under it), and the entry
    holds *text*. Returns (entry, its earlier length). Where the entry
    can't be gone on with any more, *text* is a new entry beside it: what
    was said is never lost.

    Where words came from a recording, or will (*recording*), the page may
    not know all of them, or none: what the entry says stays. So does what
    the person has made of it in another window (live_call.words_now)."""
    from backend.utils.node_deletion import lock_node
    entry_id, parent_id = entry.id, entry.parent_id
    free, reply_id = _replaceable_reply(entry, call)
    if free and reply_id is not None:
        free = remove_reply(reply_id, user.id)
    if free:
        locked = lock_node(entry_id)
        if (locked is not None and locked.deleted_at is None
                and _replaceable_reply(locked, call) == (True, None)):
            from backend.utils.node_split import split_node_into_chain
            old = replace_text(
                locked, text, dek=call_key(call),
                join=recording or locked.transcription_status is not None)
            split_node_into_chain(locked)
            return locked, len(old)
        db.session.rollback()
    logger.warning("Live call: entry %s can't be gone on with; the words "
                   "are a new entry", entry_id)
    parent = (alive_place(parent_id, user.id)[0]
              if parent_id is not None else None)
    return new_entry(call, user, text, parent), 0


# ── The reply ────────────────────────────────────────────────────────────

def start_reply(call, user, entry, silent=False, marks=None, final=False,
                promised=False, then=None, closing=False):
    """Make the reply to *entry* (already committed) and start it.
    Returns (reply id, None), or (None, (body, status)) with the refusal.

    *final*: the person pressed Stop. The reply is the usual Voice reply
    (usual effort, every tool, proposals), written and spoken as the one
    after a recording is; the call has no say in it any more. *promised*:
    during the call Loore said it would prepare a change then; *entry* may
    be that answer, when nothing was said after it. *then*: what follows
    this answer, for its note (utils/reflection_live). *closing*: it is the
    closing turn (utils/live_call_closing)."""
    from backend.utils.llm_nodes import (
        AIUsageRefused, ReadOnlyModelRefused, TooManyReplies,
        ai_usage_refused_response, create_llm_placeholder,
        enqueue_reply_job, read_only_model_response, voice_turn_model,
        voice_turn_refusal)
    from backend.utils.node_deletion import ParentDeletedError
    from backend.utils.node_split import split_chain_tip
    from backend.utils.placeholders import UserExportValidationError
    from backend.utils.spend import SpendCapExceeded, spend_cap_response
    from backend.utils.subscriptions import SubscriptionRequired
    from backend.utils.thread_size import (
        ThreadTooLong, thread_too_long_response)
    from backend.utils.tool_approvals import (
        approval_pending_response, waiting_in_thread)
    from backend.utils.voice_refusals import recording_kept_code
    entry_id = entry.id
    tip = split_chain_tip(entry) or entry
    # The rest of the start's checks is create_llm_placeholder's.
    refused = voice_turn_refusal(user, tip)
    if refused is not None:
        return None, _answer(ai_usage_refused_response(refused))
    waiting = waiting_in_thread(user.id, tip, going_on=True)
    if waiting:
        return None, _answer(approval_pending_response(waiting))
    mark = (new_mark(current_app.config, call.id, has_tools(tip.id, user.id))
            if closing else None)
    try:
        reply, _ = create_llm_placeholder(
            tip.id, voice_turn_model(tip, user), user.id,
            ai_usage=tip.ai_usage, enqueue=False, source_mode="voice",
            meta=([mark] if closing
                  else None if final
                  else [{"name": CALL_MARKER, "call": call.id}]),
            dek=call_key(call))
    except SpendCapExceeded:
        refused = _answer(spend_cap_response(user))
    except SubscriptionRequired as e:
        refused = ({"error": "subscription_required",
                    "message": e.recording_message,
                    "code": recording_kept_code(e.reason)}, 402)
    except AIUsageRefused as e:
        refused = _answer(ai_usage_refused_response(e))
    except ReadOnlyModelRefused as e:
        refused = _answer(read_only_model_response(e))
    except ThreadTooLong as e:
        refused = _answer(thread_too_long_response(e))
    except TooManyReplies as e:
        refused = ({"error": e.recording_message, "code": e.code}, 429)
    except UserExportValidationError as e:
        refused = ({"error": str(e), "code": "invalid_placeholder"}, 400)
    except ParentDeletedError:
        refused = ({"error": "This entry was deleted.",
                    "code": "entry_deleted"}, 410)
    if refused is not None:
        db.session.rollback()
        logger.info("Live call: entry %s kept without a reply (%s)",
                    entry_id, refused[0].get("code"))
        return None, refused
    reply_id, model_id, tip_id = reply.id, reply.llm_model, tip.id
    if final and (not closing or mark["aloud"]):
        # As at a recording's end: POST /tts of the page then waits for the
        # speech this reply gets, and asks for no second one.
        reply.tts_task_status = "pending"
        db.session.commit()
    for stage, t in (marks or {}).items():
        voice_timing.mark(reply_id, stage, t=t)
    voice_timing.mark(reply_id, "turn_saved")
    if not final:
        voice_timing.remember_call_turn(user.id, reply_id)

    from backend.tasks.llm_completion import generate_llm_response
    how = {"source_mode": "voice"}
    if final:
        how.update({**({"promised": True} if promised else {}),
                    **({"closing": True} if closing else {})})
    else:
        how["call"] = {"started": call.started.isoformat(),
                       "silent": bool(silent),
                       **({"then": then} if then else {})}
    enqueue_reply_job(
        reply, lambda: generate_llm_response.apply_async(
            args=(tip_id, reply_id, model_id, user.id), kwargs=how),
        record_task_id=False)
    return reply_id, None


def reply_under(entry, call, final=False):
    """The id of the reply this call has already started to *entry*, or
    None. *final*: the reply to Stop, which has no mark of the call: any
    reply under *entry* that the call may not remove. A second one is
    never made."""
    from backend.utils.node_split import split_chain_tip
    tip = split_chain_tip(entry) or entry
    for node in Node.query.filter(Node.parent_id == tip.id,
                                  Node.node_type == "llm",
                                  Node.deleted_at.is_(None)):
        if (call_of_reply(node) is None if final
                else call_of_reply(node) == call.id):
            return node.id
    return None


def entry_of_recording(session_id, user_id):
    """Stop: the call that the recording *session_id* ran along with, and
    the entry it belongs to: (call, entry or None), or None for a recording
    without a call (live_call.take_rest)."""
    from backend.utils.live_call import take_rest
    linked = take_rest(session_id, user_id)
    if linked is None:
        return None
    return linked[0], call_entry(linked[1], linked[0])


def promised_change(call, node_id):
    """Whether one of Loore's answers in *call*, down to *node_id*, said that
    a change is prepared at Stop."""
    from backend.utils.live_call import is_promised
    node = db.session.get(Node, node_id) if node_id else None
    while (node is not None and node.human_owner_id == call.user_id
            and node.created_at >= call.started):
        if node.node_type == "llm" and is_promised(node.id):
            return True
        node = db.session.get(Node, node.parent_id) if node.parent_id else None
    return False


def words_of_recording(session_id, transcript, user):
    """The recording *session_id* ran along with a call and is what was
    left of it (the page was closed, live stopped working, or Loore was
    asked to only listen): *transcript* is everything said in its entry.
    That entry holds it now: (entry, None), not committed. (entry, reply
    id) when Loore had answered all of it already. None when the recording
    has no entry in the thread: it becomes one as every recording does."""
    from backend.utils.live_call_text import new_words
    call, entry = entry_of_recording(session_id, user.id) or (None, None)
    if entry is None:
        return None
    transcript = (transcript or "").strip()
    answered = reply_under(entry, call)
    if answered is not None:
        reply = db.session.get(Node, answered)
        # An answer that has looked something up has two nodes or more.
        last = last_said(reply_nodes(answered, user.id)) or reply
        new = transcript and new_words(
            entry.get_content() or "", transcript).strip()
        if reply.llm_task_status != "failed" and not new:
            return entry, answered
        if reply.llm_task_status == "completed":
            # Most likely heard: it stays, and they went on after it.
            return new_entry(call, user, new, last), None
    if not transcript and answered is None:
        return entry, None
    return go_on_with(entry, call, user,
                      transcript or entry.get_content() or "",
                      recording=True)[0], None


# ── An entry whose words come from its recording ─────────────────────────
# What was recorded is transcribed also when the account reached its limit
# meanwhile, as at the end of a recording (#341); so it is bounded another
# way: once for each turn (or the call's end) that said its live words
# were not usable, and the recordings of a call's entries together are
# never longer than the call has lasted. When the person went on, the
# entry's recording comes again, longer: it counts once, at its longest,
# and is transcribed again only while the account is not at its limit.

def expect_recording(state, entry_id):
    """The turn said the words come from the recording of *entry_id*."""
    state.put(**{f"rec:{entry_id}": "expected"})


def recording_expected(state, entry_id):
    """A turn said so, and that recording was not transcribed yet."""
    return state.get(f"rec:{entry_id}") == "expected"


def recorded_before(state, entry_id):
    """The seconds of the longest recording of *entry_id* that was
    transcribed; 0 for none."""
    return float(state.get(f"recsec:{entry_id}") or 0)


def take_recording(state, call, entry_id, seconds, now=None):
    """Whether the recording of *entry_id*, *seconds* long, may be
    transcribed; True once for each turn that said so."""
    if not recording_expected(state, entry_id):
        return False
    now = now or datetime.utcnow()
    known = recorded_before(state, entry_id)
    total = float(state.get("recorded") or 0) + max(0.0, seconds - known)
    if total > (now - call.started).total_seconds():
        logger.warning("Live call: the recording of entry %s is longer than "
                       "the call; not transcribed", entry_id)
        return False
    state.put(**{f"rec:{entry_id}": "taken",
                 f"recsec:{entry_id}": round(max(known, seconds), 3),
                 "recorded": round(total, 3)})
    return True
