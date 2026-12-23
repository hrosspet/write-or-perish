"""Errands (A.240; docs/ERRANDS.md): the person hands Loore a piece of work
that belongs to an intention.

This module holds the errand itself: who may use it, what may be done with
it in which state, what the page is told, how what it brought back gets into
the session, and what goes when its entries go. The work is done by
tasks/errands; every text of it is made in utils/errand_text."""
import logging
import re
from datetime import datetime

from flask import current_app

from backend.extensions import db
from backend.models import Draft, Errand, Node, User, UserNotification
from backend.utils import errand_text as et
from backend.utils.hidden_rows import including_hidden_rows

logger = logging.getLogger(__name__)

# The heading a reply ends with when it offers an errand, and the entry it
# leaves in the reply's record (prompts/errand_offer.txt, utils/proposals).
OFFER_HEADING = "Errand"
OFFER_TOOL = "propose_errand"
OFFER_LABEL = "errand_pending"
# Node.provenance of the two entries, and the note on them for the apps.
RESULT_ENTRY, MEANING_ENTRY = "errand_result", "errand_meaning"
ENTRY_KINDS = (RESULT_ENTRY, MEANING_ENTRY)
ENTRY_NOTE = "_errand"
# What stands in the place of the first one in every text for a model that
# is made of many entries: the profile, the recent writing.
RESULT_LINE = "[What an errand brought back from the web. Left out here.]"
NOTIFICATION = "errand"

# The longest text that goes out, in characters. A note has a few hundred;
# this leaves room for a letter somebody wants looked at.
MAX_NOTE_CHARS = 8000
MAX_ANSWER_CHARS = 1000

# Why an errand (or its note) ended without a result, or why something was
# refused: what the page says. Never what the errand is about.
FAILURES = {
    "ai_off": "Your account is set to No AI, so Loore stopped.",
    "entry_off": "AI may no longer read this session, so Loore stopped.",
    "no_access": "Your account has no AI replies at the moment, so Loore "
                 "stopped.",
    "capped": "This month's AI usage is used up, so Loore stopped.",
    "provider": "The model's provider didn't answer, not at a second try "
                "either.",
    "declined": "The model's provider declined this text.",
    "unreadable": "The model's answer couldn't be read, not at a second try "
                  "either.",
    "late": "It took longer than Loore allows for one errand.",
    "too_long": "This session is too long for another AI reply. Ask for it "
                "in a new session.",
    "changed": "The session was being changed while Loore read it.",
    "interrupted": "Something went wrong on Loore's side.",
    "no_search": "The model of this session can't search the web.",
    "gone": "The session was deleted.",
    "off": "Errands are switched off at the moment, so Loore stopped.",
}


class Refused(Exception):
    """Something that can't be done with this errand now; ``code`` for the
    page, ``message`` in its words."""

    def __init__(self, code, message=None, status=409):
        self.code, self.status = code, status
        self.message = message or FAILURES[code]
        # What a reply's tool call says when it couldn't have the note
        # written (error_privacy.user_written_text).
        self.user_text = self.message
        super().__init__(code)


def enabled_for(user):
    """Whether *user* has errands: the setting is on, and they are an
    admin, on its list, or it is on for everyone."""
    config = current_app.config
    if user is None or not config.get("ERRANDS_V1"):
        return False
    return bool(getattr(user, "is_admin", False)
                or config.get("ERRANDS_FOR_ALL")
                or user.id in (config.get("ERRANDS_USER_IDS") or ()))


def offered_to(user):
    """Whether a reply may offer *user* an errand: they have errands, and
    AI replies outside a first reflection."""
    from backend.utils.privacy import account_allows_ai
    from backend.utils.subscriptions import ai_replies_allowed
    return (enabled_for(user) and account_allows_ai(user)
            and ai_replies_allowed(user))


def refusal(errand, user):
    """The code of why no (further) request may be made for *errand* now,
    or None. Asked at every press and right before every request."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.llm_nodes import reply_refusal
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import refresh_user_cap, user_is_capped
    from backend.utils.subscriptions import ai_replies_allowed
    if user is None or account_on_hold(user.id):
        return "gone"
    if not enabled_for(user):
        return "off"
    node = _alive(errand.node_id)
    if node is None:
        return "gone"
    if not account_allows_ai(user):
        return "ai_off"
    if not ai_replies_allowed(user):
        return "no_access"
    if reply_refusal(node, user.id, "chat") is not None:
        return "entry_off"
    refresh_user_cap(user.id, current_app.config)
    if user_is_capped(user.id):
        return "capped"
    return None


def _alive(node_id):
    """The entry as it is now, or None when it is gone or deleted."""
    if node_id is None:
        return None
    node = db.session.get(Node, node_id, populate_existing=True)
    return node if node is not None and node.deleted_at is None else None


def _query(errand_id):
    # A query, not session.get: it leaves out a row that a waiting deletion
    # hides (utils/hidden_rows).
    return Errand.query.filter_by(id=errand_id)


def locked(errand_id, state="away"):
    """For the worker: the errand's row, locked to the end of the
    transaction, or None when it is gone or no longer in *state*."""
    errand = _query(errand_id).with_for_update().populate_existing(
        ).one_or_none()
    return errand if errand is not None and errand.state == state else None


def own(user, errand_id):
    """The person's errand, or None: also when the entry it belongs to was
    deleted."""
    errand = _query(errand_id).filter_by(user_id=user.id).one_or_none()
    if errand is None or _alive(errand.node_id) is None:
        return None
    return errand


# ── What the person does ────────────────────────────────────────────────

def dispatch(errand):
    """Hand the errand to a worker. One that isn't taken over is picked up
    by the beat (tasks/errands.poll_errands)."""
    from backend.tasks import errands as tasks
    task = tasks.write_note if errand.state == "writing" else tasks.go
    try:
        task.delay(errand.id)
    except Exception as e:  # noqa: BLE001 - the beat sends it again
        logger.warning("errand %s not queued yet (%s)", errand.id,
                       type(e).__name__)


def offer_in(text):
    """The sentence under the "### Errand" heading of a reply, or ""."""
    match = re.search(rf"^#{{2,4}}[ \t]*{OFFER_HEADING}[ \t]*$\s*(\S.*)$",
                      text or "", re.M | re.I)
    line = match.group(1).strip() if match else ""
    return "" if line.startswith("#") else line[:MAX_ANSWER_CHARS]


def offer_line(node):
    """The sentence of the offer in *node*, or ""."""
    return offer_in(node.get_content()) if node is not None else ""


def _model_for(errand, user):
    """The model a reply in this session would run on. An errand never
    leaves it for another one."""
    from backend.utils.llm_nodes import resolve_chat_model
    from backend.utils.web_requests import can_search
    model_id = resolve_chat_model(_alive(errand.node_id), user)[0]
    if not can_search(model_id):
        raise Refused("no_search")
    return model_id


def _check(errand, user):
    code = refusal(errand, user)
    if code is not None:
        raise Refused(code)
    errand.model_id = _model_for(errand, user)


def of_offer(node_id):
    """The errand made from the offer in *node_id*, or None."""
    return Errand.query.filter_by(
        offer_node_id=node_id, again_of=None).order_by(
        Errand.id.desc()).first()


def write(user, offer_node, said_in=None):
    """"Write the note": a new errand from the offer in *offer_node*, agreed
    in *said_in* (the reply that heard the yes; the offer's own unless
    given). A second press finds the first one's errand."""
    from backend.utils.node_deletion import lock_node
    from backend.utils.tool_meta import update_tool_meta
    offer_id, before = offer_node.id, of_offer(offer_node.id)
    if before is not None:
        return before
    errand = Errand(user_id=user.id, offer_node_id=offer_id,
                    node_id=(said_in or offer_node).id, state="writing")
    _check(errand, user)
    # Under the entry's lock from here on: of two presses one writes.
    offer_node = lock_node(offer_id)
    if offer_node is None or offer_node.deleted_at is not None:
        raise Refused("gone", status=404)
    before = of_offer(offer_id)
    if before is not None:
        return before
    db.session.add(errand)
    db.session.flush()
    _drop_pending(offer_id)
    update_tool_meta(offer_node, OFFER_TOOL, {
        "apply_status": "completed", "errand_id": errand.id})
    db.session.commit()
    dispatch(errand)
    return errand


def write_after_yes(user_id, node_chain, said_in):
    """The same after a yes in the session (the tool ``apply_errand``): the
    nearest offer above *said_in* that waits. Returns the errand's id, or
    None when none waits. Raises Refused as ``write`` does."""
    from backend.utils.proposals import find_own_pending_proposal
    draft, offer_node = find_own_pending_proposal(
        node_chain[-1] if node_chain else None, user_id, OFFER_LABEL)
    if draft is None:
        return None
    return write(db.session.get(User, user_id), offer_node, said_in).id


def set_aside(offer_node):
    """"Not now": the card goes, the sentence stays in the reply."""
    from backend.utils.tool_meta import update_tool_meta
    _drop_pending(offer_node.id)
    update_tool_meta(offer_node, OFFER_TOOL, {"apply_status": "dismissed"})
    db.session.commit()


def _drop_pending(node_id):
    Draft.query.filter_by(parent_id=node_id, label=OFFER_LABEL).delete()


def write_again(user, errand):
    """"Try again" after the note couldn't be written."""
    if errand.sent_at is not None:
        raise _wrong_state()
    _check(errand, user)
    errand = _hold(errand, "failed")
    errand.state, errand.error, errand.tries = "writing", None, 0
    _touch(errand)
    db.session.commit()
    dispatch(errand)


def answer(user, errand, answers):
    """The person's answers to Loore's questions; the note is written with
    them. An empty one means: go without it."""
    _check(errand, user)
    errand = _hold(errand, "questions")
    note = errand.read("note")
    texts = [str(a or "").strip()[:MAX_ANSWER_CHARS]
             for a in (answers if isinstance(answers, list) else [])]
    texts += [""] * len(note["questions"])
    note["questions"] = [{**q, "a": a} for q, a in
                         zip(note["questions"], texts)]
    errand.write("note", note)
    errand.state, errand.tries = "writing", 0
    _touch(errand)
    db.session.commit()
    dispatch(errand)


def edit(errand, text=None, hers=None):
    """What the person changed in the note, before it goes."""
    errand = _hold(errand, "note")
    note = errand.read("note")
    if text is not None:
        note["text"] = _note_text(text)
    if hers is not None:
        note["hers"] = str(hers).strip()[:MAX_ANSWER_CHARS]
    errand.write("note", note)
    db.session.commit()


def _note_text(text):
    text = str(text).replace("\r\n", "\n").strip()
    if len(text) > MAX_NOTE_CHARS:
        raise Refused("note_too_long", "This note is too long to send: it "
                      f"can have {MAX_NOTE_CHARS:,} characters.", 400)
    return text


def send(user, errand, text):
    """"Send it": exactly *text*, the one before the person's eyes, goes
    out."""
    text = _note_text(text or "")
    if not text:
        raise Refused("empty", "There is nothing in the note yet.", 400)
    _check(errand, user)
    errand = _hold(errand, "note")
    note = errand.read("note")
    note["text"] = note["sent"] = text
    errand.write("note", note)
    errand.state, errand.step = "away", "searching"
    errand.error, errand.tries, errand.requests = None, 0, 0
    errand.searches = errand.pages = errand.cost_microdollars = 0
    errand.trail = errand.work = errand.result = None
    errand.sent_at = datetime.utcnow()
    _touch(errand)
    db.session.commit()
    dispatch(errand)


def stop(errand):
    """"Stop": the worker sends nothing more, and a running request is cut
    off at its next sign of life. What it had looked at stays on the page.
    A note still being written is dropped."""
    if errand.state == "writing":
        remove(errand)
        return
    errand = _hold(errand, "away")
    if errand.step not in ("searching", "writing_up"):
        raise _wrong_state()
    errand.state, errand.step, errand.work = "stopped", None, None
    errand.finished_at = datetime.utcnow()
    db.session.commit()


def again(errand, missing):
    """"Send it again": a new note with the old text and what the person
    says was missing, to be read and sent like the first. One that waits
    unsent is written anew."""
    errand = _hold(errand, "back", "stopped", "failed")
    if errand.sent_at is None:
        raise _wrong_state()
    old = errand.read("note")
    waiting = Errand.query.filter_by(
        again_of=errand.id, state="note").first()
    new = waiting or Errand(
        user_id=errand.user_id, node_id=errand.node_id, again_of=errand.id,
        offer_node_id=errand.offer_node_id, model_id=errand.model_id,
        state="note")
    text = _note_text(et.with_missing(old.get("sent") or "",
                                      str(missing or "")))
    new.write("note", {
        "text": text, "hers": old.get("hers") or "",
        "left_out": old.get("left_out") or [],
        "intention": old.get("intention") or ""})
    db.session.add(new)
    db.session.commit()
    return new


def fine(errand):
    """The person pressed "That's what I needed"."""
    errand = _hold(errand, "back")
    errand.fine_at = errand.fine_at or datetime.utcnow()
    db.session.commit()


def remove(errand):
    """The errand's row with every text in it. What it brought back stays
    in the session: that is an entry, deleted like any other."""
    errand = _hold(errand, *(s for s in Errand.STATES if s != "away"))
    from backend.utils.tool_meta import get_tool_meta_entry, update_tool_meta
    offer = _alive(errand.offer_node_id)
    meta = get_tool_meta_entry(offer, OFFER_TOOL) if offer else None
    if meta and meta.get("errand_id") == errand.id:
        update_tool_meta(offer, OFFER_TOOL, {
            "apply_status": "dismissed", "errand_id": None})
    _line_read(errand)
    Errand.query.filter_by(again_of=errand.id).update({"again_of": None})
    db.session.delete(errand)
    db.session.commit()


def _hold(errand, *states):
    """The row locked, in one of *states*: of two presses at one moment the
    second finds that the errand has moved on."""
    row = _query(errand.id).with_for_update().populate_existing(
        ).one_or_none()
    if row is None or row.state not in states:
        db.session.rollback()
        raise _wrong_state()
    return row


def _wrong_state():
    return Refused("not_now", "This errand has moved on meanwhile.")


def _touch(errand):
    errand.touched_at = datetime.utcnow()


# ── What the page is told ───────────────────────────────────────────────

def view(errand):
    """The errand for the person it belongs to."""
    from backend.utils.timefmt import iso_utc
    note = errand.read("note")
    result = result_now(errand)
    provider = (current_app.config["SUPPORTED_MODELS"].get(errand.model_id)
                or {}).get("provider")
    following = Errand.query.filter_by(again_of=errand.id).order_by(
        Errand.id.desc()).first()
    return {
        "id": errand.id, "state": errand.state, "step": errand.step,
        "node_id": errand.node_id, "again_of": errand.again_of,
        "next_id": following.id if following else None,
        "intention": note.get("intention") or "",
        "questions": note.get("questions") or [],
        "text": note.get("text") or "", "hers": note.get("hers") or "",
        "left_out": note.get("left_out") or [],
        "sent": note.get("sent") or "",
        "provider": {"anthropic": "Anthropic", "openai": "OpenAI"}.get(
            provider),
        # Not begun: another errand holds the place.
        "waiting": (errand.state == "away" and errand.step == "searching"
                    and errand.work is None),
        "trail": [{**step, "url": et.address(step.get("url")),
                   "host": et.host(step["url"]) if step.get("url") else ""}
                  for step in errand.read("trail")],
        "result": result,
        "result_node_id": errand.result_node_id if result else None,
        "meaning": meaning_now(errand),
        "error": errand.error,
        "message": FAILURES.get(errand.error, FAILURES["interrupted"])
        if errand.error else None,
        "fine": errand.fine_at is not None,
        "sent_at": iso_utc(errand.sent_at),
        "finished_at": iso_utc(errand.finished_at),
    }


def result_now(errand):
    """What came back, while the entry that shows it is there."""
    if errand.state != "back" or _alive(errand.result_node_id) is None:
        return None
    result = errand.read("result")
    if not result:
        return None
    return {**result, "findings": [
        {**f, "words": et.FOUND_WORDS[f.get("found", "")],
         "host": et.host(f["url"]) if f.get("url") else ""}
        for f in result.get("findings") or []]}


def meaning_now(errand):
    """Loore's own words on it, as they stand in the session now."""
    node = _alive(errand.meaning_node_id) if errand.state == "back" else None
    return node.get_content() if node is not None else ""


# ── Back in the session ─────────────────────────────────────────────────

def place(errand, user, text, kind):
    """Write one of the two entries into the session and return it, or None
    when the entry it goes under was deleted. The errand's row is locked by
    the caller; nothing is committed here."""
    import json
    from backend.utils.first_reflection import _model_account
    from backend.utils.node_deletion import lock_node
    from backend.utils.privacy import AIUsage, WEB_INPUT
    from backend.utils.tokens import approximate_token_count
    parent = lock_node(_under(errand, kind))
    if parent is None or parent.deleted_at is not None:
        return None
    node = Node(
        user_id=_model_account(errand.model_id).id, human_owner_id=user.id,
        parent_id=parent.id, node_type="llm", llm_model=errand.model_id,
        llm_task_status="completed", llm_task_progress=100,
        privacy_level="private", ai_usage=AIUsage.CHAT.value,
        # Words from the web: never on the training key (privacy.WEB_INPUT).
        unlicensed_input=WEB_INPUT, provenance=kind,
        token_count=approximate_token_count(text),
        tool_calls_meta=json.dumps([{
            "name": ENTRY_NOTE, "status": "success",
            "errand_id": errand.id,
            "part": "result" if kind == RESULT_ENTRY else "meaning"}]))
    node.set_content(text)
    db.session.add(node)
    db.session.flush()
    return node


def _under(errand, kind):
    """What the new entry stands under: Loore's words under the result, the
    result under the entry where the errand was agreed, and a repeated
    errand's under what the one before brought back."""
    if kind == MEANING_ENTRY:
        return errand.result_node_id
    before = _query(errand.again_of).one_or_none() if errand.again_of else None
    if before is not None:
        for node_id in (before.meaning_node_id, before.result_node_id):
            if _alive(node_id) is not None:
                return node_id
    # A yes heard in a turn of several steps: under its last one.
    node = _alive(errand.node_id)
    while node is not None and _alive(node.continuation_node_id) is not None:
        node = _alive(node.continuation_node_id)
    return node.id if node is not None else errand.node_id


def finish(errand, state, error=None):
    """The end of an errand that was away, with the line the person finds
    when they come back. Nothing in it says what the errand was about."""
    errand.state, errand.step, errand.error = state, None, error
    errand.work, errand.finished_at = None, datetime.utcnow()
    _touch(errand)
    # In the same commit: the page that sees the end marks the line as read.
    db.session.add(UserNotification(
        user_id=errand.user_id, type=NOTIFICATION, link=_link(errand),
        title=("Your errand is back" if state == "back"
               else "Your errand ended without a result")))
    db.session.commit()


def _link(errand):
    return (f"/node/{errand.result_node_id}"
            if errand.state == "back" and errand.result_node_id
            else f"/errands/{errand.id}")


def seen(errand):
    """The person has the end of this errand before them, on its page or
    under the entry: the line under "While you were away" has nothing more
    to say."""
    if errand.state in ("back", "failed") and _line_read(errand):
        db.session.commit()


def _line_read(errand):
    return UserNotification.query.filter_by(
        user_id=errand.user_id, type=NOTIFICATION, link=_link(errand),
        status="unread").update({"status": "read",
                                 "read_at": datetime.utcnow()})


# ── The person's own download ───────────────────────────────────────────

_STATE_WORDS = {
    "writing": "the note is being written", "questions": "Loore has asked",
    "note": "not sent", "away": "on its way", "back": "back",
    "stopped": "stopped", "failed": "ended without a result"}


def iter_export_part(user):
    """The download's "Errands" part: every note with what was left out of
    it, what was asked and answered, and what it looked for. What came back
    stands in the sessions, as entries."""
    for number, errand in enumerate(Errand.query.filter_by(
            user_id=user.id).order_by(Errand.id).all(), 1):
        if number == 1:
            yield ("# Errands\n\nThe notes Loore wrote for your errands. What "
                   "came back stands in the threads above.\n\n")
        note = errand.read("note")
        lines = [f"## Errand {number}",
                 f"**Written:** {errand.created_at:%Y-%m-%d %H:%M:%S UTC}"]
        if errand.sent_at is not None:
            lines.append(f"**Sent:** {errand.sent_at:%Y-%m-%d %H:%M:%S UTC}")
        lines.append(f"**State:** {_STATE_WORDS[errand.state]}")
        if note.get("intention"):
            lines.append(f"**Intention:** {note['intention']}")
        for q in note.get("questions") or []:
            lines += ["", f"Loore asked: {q['q']}",
                      f"You answered: {q.get('a') or '(nothing)'}"]
        text = note.get("sent") or note.get("text")
        if text:
            lines += ["", "**The note**", "", text]
        if note.get("hers"):
            lines += ["", f"**What stays yours:** {note['hers']}"]
        if note.get("left_out"):
            lines += ["", "**What was left out of the note**", ""] + [
                f"- {item}" for item in note["left_out"]]
        trail = errand.read("trail")
        if trail:
            lines += ["", "**What it looked for**", ""] + [
                "- " + ": ".join(t for t in (
                    step.get("line"), step.get("words") or step.get("url"))
                    if t) for step in trail]
        yield "\n".join(lines) + "\n\n---\n\n"


# ── What goes when an entry goes ────────────────────────────────────────

def entries_gone(node_ids):
    """The entries *node_ids* lose their text for good now (the daily
    cleanup, the account purge). An errand goes with the entry where it was
    agreed: the note, the questions and answers, what was left out, the
    conversation with the provider and the result are one row. What it
    brought back goes with the entry that shows it. Returns how many
    errands were deleted. Nothing is decrypted; the caller commits."""
    ids = list(node_ids)
    if not ids:
        return 0
    with including_hidden_rows():
        # A repeat that stays doesn't point at a row that is gone. (The
        # foreign key does it too; SQLite only where it is switched on.)
        going = db.session.query(Errand.id).filter(Errand.node_id.in_(ids))
        Errand.query.filter(Errand.again_of.in_(going)).update(
            {Errand.again_of: None}, synchronize_session=False)
        gone = Errand.query.filter(Errand.node_id.in_(ids)).delete(
            synchronize_session=False)
        Errand.query.filter(Errand.result_node_id.in_(ids)).update(
            {Errand.result_node_id: None, Errand.result: None,
             Errand.trail: None, Errand.work: None},
            synchronize_session=False)
        for column in (Errand.meaning_node_id, Errand.offer_node_id):
            Errand.query.filter(column.in_(ids)).update(
                {column: None}, synchronize_session=False)
    return gone


def stop_all(user_id, rows=None, dry_run=False):
    """End the errands of an account whose data is being deleted (*rows*: a
    condition, when only some of them go): a worker
    asks for the state before each request and while a stream runs, so it
    sends nothing more. Returns how many were at work."""
    with including_hidden_rows():
        at_work = Errand.query.filter(Errand.user_id == user_id,
                                      Errand.state.in_(Errand.AT_WORK))
        if rows is not None:
            at_work = at_work.filter(rows)
        if dry_run:
            return at_work.count()
        return at_work.update(
            {Errand.state: "stopped", Errand.step: None, Errand.work: None},
            synchronize_session=False)
