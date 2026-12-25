"""Errands (A.240; docs/ERRANDS.md): the person hands Loore a piece of work
that belongs to an intention.

This module holds the errand itself: who may use it, what may be done with
it in which state, what the page is told, how what it brought back gets into
the session, and what goes when its entries go. The work is done by
tasks/errands; every text of it is made in utils/errand_text."""
import json
import logging
import re
from datetime import datetime, timedelta

from flask import current_app

from backend.extensions import db
from backend.models import (
    APICostLog, Draft, Errand, Node, User, UserNotification)
from backend.utils import errand_text as et
from backend.utils.hidden_rows import including_hidden_rows

logger = logging.getLogger(__name__)

# The heading a reply ends with when it offers an errand, and the entry it
# leaves in the reply's record (prompts/errand_offer.txt, utils/proposals).
OFFER_HEADING = "Errand"
OFFER_TOOL = "propose_errand"
YES_TOOL = "apply_errand"       # a yes said in the session (llm_completion)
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
# A text longer than so many times its limit is not even looked through.
RAW_TIMES = et.RAW_TIMES
# Longer than a task may run (an hour): whoever made this request is gone.
LOST_AFTER = timedelta(minutes=70)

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
    "broken": "The connection broke off.",
    "error": "The model's provider ended it with an error.",
    "no_search": "The model of this session can't search the web.",
    "gone": "The session was deleted.",
    "shared": "An errand reads the whole session, and here that can be "
              "other people's words from a shared thread. Ask for it in a "
              "session of your own without them.",
    "off": "Errands are switched off at the moment, so Loore stopped.",
}


# What a reply is told in such a session, after its prompt's guidance.
NOT_AMONG_OTHERS = (
    "[No errand can be offered or begun in this session, because other "
    "people's words from a shared thread would be read for it: write no "
    "\"### Errand\" section. If the user asks for one, say that it needs a "
    "session of their own without those words.]")


class Refused(Exception):
    """Something that can't be done with this errand now; ``code`` for the
    page, ``message`` in its words."""

    def __init__(self, code, message=None, status=409, **more):
        self.code, self.status, self.more = code, status, more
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


def shown_record(meta, user_id):
    """A reply's record (its list) for the person's own apps. While errands
    are off for them an old offer is plain text: without its entry no app
    puts buttons under it. Nor does anything lead to an errand's page,
    which isn't there then. Nothing stored changes."""
    def is_a(entry, name):
        return isinstance(entry, dict) and entry.get("name") == name
    if (not any(is_a(m, OFFER_TOOL) or is_a(m, YES_TOOL) for m in meta)
            or enabled_for(db.session.get(User, user_id))):
        return meta
    return [{k: v for k, v in m.items() if k != "errand_id"}
            if is_a(m, YES_TOOL) else m
            for m in meta if not is_a(m, OFFER_TOOL)]


def notice_link(notice, user):
    """Where a notice leads. What came back stands in the session and can
    be read there, also while errands are off; an errand's page isn't there
    then, so the notice of one that ended without a result has no link."""
    if (notice.type == NOTIFICATION and not enabled_for(user)
            and (notice.link or "").startswith("/errands/")):
        return None
    return notice.link


def refusal(errand, user, cap=True):
    """The code of why no (further) request may be made for *errand* now,
    or None. Asked at every press, right before every request and, without
    the month's allowance (*cap*), every two seconds while one runs."""
    from backend.utils.circles import among_others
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
    if among_others(node, user.id):
        # Circles: other people's words would be read for the note and for
        # Loore's own words at the end.
        return "shared"
    if not account_allows_ai(user):
        return "ai_off"
    if not ai_replies_allowed(user):
        return "no_access"
    if reply_refusal(node, user.id, "chat") is not None:
        return "entry_off"
    if not cap:
        return None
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


def _with_note(errand, states, make):
    """The errand's row, locked, in one of *states*, with the note that
    *make* made of the one before. The lock is held for a comparison and a
    write only: a note is read and encrypted by the key service before, and
    once more when somebody else changed it in between."""
    for _ in range(3):
        row = _query(errand.id).populate_existing().one_or_none()
        if row is None or row.state not in states:
            raise _wrong_state()
        before = row.note
        note = Errand.seal(make(row.read("note")))
        row = _hold(errand, *states)
        if row.note == before:
            row.note = note
            return row
        db.session.rollback()
    raise _wrong_state()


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
    """Whether the errand may go on now (Refused when not), and the model a
    reply in this session would run on. An errand never leaves it for
    another one."""
    from backend.utils.llm_nodes import resolve_chat_model
    from backend.utils.web_requests import can_search
    code = refusal(errand, user)
    if code is not None:
        raise Refused(code)
    model_id = resolve_chat_model(_alive(errand.node_id), user)[0]
    if not can_search(model_id):
        raise Refused("no_search")
    return model_id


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
    offer_id, before = offer_node.id, of_offer(offer_node.id)
    if before is not None:
        return before
    errand = Errand(user_id=user.id, offer_node_id=offer_id,
                    node_id=(said_in or offer_node).id, state="writing")
    errand.model_id = _model_for(errand, user)
    # Under the entry's lock from here on: of two presses one writes.
    offer_node = lock_node(offer_id)
    if offer_node is None or offer_node.deleted_at is not None:
        raise Refused("gone", status=404)
    before = of_offer(offer_id)
    if before is not None:
        return before
    db.session.add(errand)
    _drop_pending(offer_id)
    db.session.commit()
    _mark_offer(offer_id, apply_status="completed", errand_id=errand.id)
    dispatch(errand)
    return errand


def _mark_offer(offer_id, was=None, **updates):
    """Write into the offer's record what became of it, when the record
    says *was* (the errand's id) until now. No lock: the record is written
    only if it is still the one that was read. The entry keeps its time:
    nobody edited it, and the time stands in what a model reads of it."""
    from backend.utils import tool_record
    for _ in range(3):
        node = _alive(offer_id)
        before = node.tool_calls_meta_stored if node is not None else None
        if not before:
            return
        meta = json.loads(node.tool_calls_meta)
        entry = next((e for e in meta if e.get("name") == OFFER_TOOL), None)
        if entry is None or (was is not None
                             and entry.get("errand_id") != was):
            return
        entry.update(updates)
        done = Node.query.filter(
            Node.id == offer_id,
            Node.tool_calls_meta_stored == before).update({
                Node.tool_calls_meta_stored: tool_record.store(
                    json.dumps(meta), near=(node.content, before)),
                Node.updated_at: Node.updated_at},
            synchronize_session=False)
        db.session.commit()
        if done:
            return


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
    offer_id = offer_node.id
    _drop_pending(offer_id)
    db.session.commit()
    _mark_offer(offer_id, apply_status="dismissed")


def _drop_pending(node_id):
    Draft.query.filter_by(parent_id=node_id, label=OFFER_LABEL).delete()


def write_again(user, errand):
    """"Try again" after the note couldn't be written."""
    if errand.sent_at is not None:
        raise _wrong_state()
    model_id = _model_for(errand, user)
    errand = _hold(errand, "failed")
    errand.model_id = model_id
    errand.state, errand.error, errand.tries = "writing", None, 0
    _touch(errand)
    db.session.commit()
    dispatch(errand)


def answer(user, errand, answers):
    """The person's answers to Loore's questions; the note is written with
    them. An empty one means: go without it."""
    texts = [str(a or "").strip()
             for a in (answers if isinstance(answers, list) else [])]
    if any(len(text) > MAX_ANSWER_CHARS for text in texts):
        raise Refused("answer_too_long", (
            "Your answer is" if len(texts) == 1 else "One of your answers is")
            + f" too long: it can have {MAX_ANSWER_CHARS:,} characters.", 400)
    model_id = _model_for(errand, user)

    def answered(note):
        questions = note.get("questions") or []
        given = texts + [""] * len(questions)
        return {**note, "questions": [{**q, "a": a} for q, a in
                                      zip(questions, given)]}
    errand = _with_note(errand, ("questions",), answered)
    errand.state, errand.tries, errand.model_id = "writing", 0, model_id
    _touch(errand)
    db.session.commit()
    dispatch(errand)


def edit(errand, text=None, hers=None):
    """What the person changed in the note, before it goes."""
    changed = {}
    if text is not None:
        changed["text"] = _note_text(text)
    if hers is not None:
        if len(str(hers)) > et.MAX_TEXT_CHARS:
            raise Refused("hers_too_long", "What stays yours is too long: it "
                          f"can have {et.MAX_TEXT_CHARS:,} characters.", 400)
        changed["hers"] = et.seen_text(str(hers))

    def edited(note):
        # From here on nothing but the person writes it (``again``).
        same = all((note.get(k) or "") == v for k, v in changed.items())
        return {**note, **changed,
                "edited": bool(note.get("edited")) or not same}
    _with_note(errand, ("note",), edited)
    db.session.commit()


def _note_text(text):
    """What the person wrote as it is kept and sent: what they can see."""
    text = str(text)
    if len(text) <= RAW_TIMES * MAX_NOTE_CHARS:
        text = et.seen_text(text)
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
    model_id = _model_for(errand, user)
    errand = _with_note(errand, ("note",),
                        lambda note: {**note, "text": text, "sent": text})
    errand.model_id = model_id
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
    A note still being written is dropped. A result that is only being read
    a second time comes back as it is, without Loore's words on it: they
    would be another request."""
    if errand.state == "writing":
        remove(errand)
        return
    first = None
    if errand.step == "rereading":
        first = {
            "result": Errand.seal({**errand.read("result"),
                                   "once": "stopped"}),
            "trail": Errand.seal([step for step in errand.read("trail")
                                  if step["kind"] != "reread"])}
    errand = _hold(errand, "away")
    if errand.step == "rereading" and first is None:
        db.session.rollback()       # it got there in this moment
        return stop(errand)
    if errand.step == "rereading":
        for name, value in first.items():
            setattr(errand, name, value)
        errand.step, errand.work, errand.tries = "checking", None, 0
        _touch(errand)
        db.session.commit()
        return dispatch(errand)
    if errand.step not in ("searching", "writing_up"):
        raise _wrong_state()
    errand.state, errand.step, errand.work = "stopped", None, None
    errand.finished_at = datetime.utcnow()
    db.session.commit()


def again(errand, missing):
    """"Send it again": a new note with the old text and what the person
    says was missing, to be read and sent like the first. One that waits
    unsent is written anew, but never over what the person changed in it:
    then this is refused, and the page shows that one."""
    errand_id, old = errand.id, errand.read("note")
    note = Errand.seal({
        "text": _note_text(et.with_missing(old.get("sent") or "",
                                           str(missing or ""))),
        "hers": old.get("hers") or "", "left_out": old.get("left_out") or [],
        "intention": old.get("intention") or ""})

    def waiting():
        return Errand.query.filter_by(
            again_of=errand_id, state="note").populate_existing().first()
    for _ in range(3):
        new = waiting()
        before = new.note if new is not None else None
        if new is not None and new.read("note").get("edited"):
            raise Refused(
                "newer", "You have changed the new note already, so Loore "
                "left it as it is.", errand_id=new.id)
        # Under the old errand's lock: of two presses one makes the row.
        row = _hold(errand, "back", "stopped", "failed")
        if row.sent_at is None:
            raise _wrong_state()
        new = waiting()
        if (new.note if new is not None else None) == before:
            break
        db.session.rollback()
    else:
        raise _wrong_state()
    if new is None:
        new = Errand(
            user_id=row.user_id, node_id=row.node_id, again_of=row.id,
            offer_node_id=row.offer_node_id, model_id=row.model_id,
            state="note")
        db.session.add(new)
    new.note = note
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
    errand_id, offer_id = errand.id, errand.offer_node_id
    _line_read(errand)
    Errand.query.filter_by(again_of=errand_id).update({"again_of": None})
    db.session.delete(errand)
    db.session.commit()
    _mark_offer(offer_id, was=errand_id, apply_status="dismissed",
                errand_id=None)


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


# ── What a request costs ────────────────────────────────────────────────

def _ref(errand_id):
    return f"errand:{errand_id}"


def _running(fields):
    """*fields* of a request that runs: its cost is an estimate, kept
    beside the cost, where it counts towards nobody's ceiling."""
    return {**fields, "cost_microdollars": 0,
            "running_microdollars": fields["cost_microdollars"]}


def cost_row(errand, request_type, fields):
    """The cost row of a request that is about to go out, with an estimate
    in it (*fields*): nothing that may be paid is ever without a row.
    ``settle`` puts the cost in. The caller commits."""
    log = APICostLog(
        user_id=errand.user_id, model_id=errand.model_id,
        request_type=request_type, request_ref=_ref(errand.id),
        **_running(fields))
    db.session.add(log)
    return log


def estimate(errand_id, log_id, fields):
    """A better estimate for a request that still runs. The caller
    commits."""
    log = db.session.get(APICostLog, log_id)
    if log is not None:
        _book(errand_id, log, _running(fields))


def settle(errand_id, log_id, fields):
    """The request is over. *fields*: the provider's numbers, or the last
    estimate when it named none. None: nothing was paid, the row goes.
    *errand_id*: whose sum against the errand's own ceiling changes with it
    (None: nobody's). Commits, and only then looks whether the person has
    reached the ceiling of their account."""
    log = db.session.get(APICostLog, log_id)
    if log is None:         # gone with the account
        db.session.commit()
        return
    user_id, counted = log.user_id, log.cost_microdollars
    if log.running_microdollars is not None:
        # As every other row: written when the cost is known. One that ran
        # over the turn of a month belongs to the new one.
        log.created_at = datetime.utcnow()
    _book(errand_id, log, fields and {**fields, "running_microdollars": None})
    db.session.commit()
    now = fields["cost_microdollars"] if fields else 0
    from backend.utils.spend import recheck_user_cap
    recheck_user_cap(user_id, current_app.config, lowered=now < counted)


def _book(errand_id, log, fields):
    more = -(log.cost_microdollars + (log.running_microdollars or 0))
    if fields is None:
        db.session.delete(log)
    else:
        more += (fields["cost_microdollars"]
                 + (fields["running_microdollars"] or 0))
        for name, value in fields.items():
            setattr(log, name, value)
    if errand_id is not None:
        _query(errand_id).update(
            {Errand.cost_microdollars: Errand.cost_microdollars + more},
            synchronize_session=False)


def count_lost(errand_id=None):
    """The requests whose worker was killed: nobody will bring their
    numbers, so the estimate counts from now on. *errand_id*: those of this
    errand, which the caller holds alone; else all that began longer ago
    than a task may run."""
    lost = APICostLog.query.filter(
        APICostLog.running_microdollars.isnot(None),
        APICostLog.request_ref == _ref(errand_id) if errand_id is not None
        else APICostLog.created_at < datetime.utcnow() - LOST_AFTER)
    for log_id, cost in [(r.id, r.running_microdollars) for r in lost]:
        settle(None, log_id, {"cost_microdollars": cost})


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
        "trail": [{"kind": step["kind"], "line": step.get("line") or "",
                   "words": step.get("words") or "",
                   "url": et.address(step.get("url")),
                   "host": et.step_host(step)}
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
    remarks = et.remarks(result)
    result = {k: v for k, v in result.items() if k not in ("reread", "once")}
    return {**result, "remarks": remarks, "findings": [
        {**f, "words": et.FOUND_WORDS[f.get("found", "")],
         "host": et.host(f["url"]) if f.get("url") else ""}
        for f in result.get("findings") or []]}


def meaning_now(errand):
    """Loore's own words on it, as they stand in the session now."""
    node = _alive(errand.meaning_node_id) if errand.state == "back" else None
    return node.get_content() if node is not None else ""


# ── Back in the session ─────────────────────────────────────────────────

def entry_for(errand, text, kind):
    """One of the two entries for the session, encrypted and not yet in the
    database (``place`` puts it there)."""
    from backend.utils.first_reflection import _model_account
    from backend.utils.privacy import (
        AI_ALLOWED, AIUsage, WEB_INPUT, account_allows_ai)
    from backend.utils.tokens import approximate_token_count
    # Closed to AI since the errand left: so is what it brings back.
    under = db.session.get(Node, errand.node_id)
    open_to_ai = under is not None and (
        under.ai_usage in AI_ALLOWED
        and account_allows_ai(db.session.get(User, errand.user_id)))
    account_id = _model_account(errand.model_id).id
    db.session.commit()     # the model's account, when this made it
    node = Node(
        user_id=account_id, human_owner_id=errand.user_id,
        node_type="llm", llm_model=errand.model_id,
        llm_task_status="completed", llm_task_progress=100,
        privacy_level="private",
        ai_usage=(AIUsage.CHAT if open_to_ai else AIUsage.NONE).value,
        # Words from the web: never on the training key (privacy.WEB_INPUT).
        unlicensed_input=WEB_INPUT, provenance=kind,
        token_count=approximate_token_count(text),
        tool_calls_meta=json.dumps([{
            "name": ENTRY_NOTE, "status": "success",
            "errand_id": errand.id,
            "part": "result" if kind == RESULT_ENTRY else "meaning"}]))
    node.set_content(text)
    return node


def place(errand_id, node, kind):
    """Put *node* (from ``entry_for``) into the session. Returns the
    errand's row, locked, for the caller to write in and commit; None when
    the errand isn't away any more or the entry it goes under was deleted.
    Both rows are locked for these writes only."""
    from backend.utils.node_deletion import lock_node
    errand = _query(errand_id).one_or_none()
    parent = lock_node(_under(errand, kind)) if errand is not None else None
    errand = locked(errand_id) if parent is not None else None
    if errand is None or parent.deleted_at is not None:
        db.session.rollback()
        return None
    node.parent_id = parent.id
    db.session.add(node)
    db.session.flush()
    return errand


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
    if state != "back":
        errand.result = None    # nothing is kept that nobody is shown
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


def _reread_lines(reread):
    """What the second reading of a result changed (tasks/errands.
    _read_again): only the download shows it."""
    if not reread:
        return []
    lines = ["", "**When it read its answer again**", ""] + (
        [f"- {o}" for o in reread["objections"]]
        or ["Nothing had to change."
            if not (reread["before"] or reread["dropped"])
            else "It changed this:"])
    for name, words in (("answer", "The answer"), ("sure", "How sure it is"),
                        ("details", "The details"),
                        ("not_found", "What wasn't found"),
                        ("draft", "The draft"), ("next", "What is next")):
        if name in reread["before"]:
            old = reread["before"][name]
            old = "\n".join(old) if isinstance(old, list) else old
            lines += ["", f"{words}, before: {old or '(nothing)'}"]
    for finding in reread["dropped"]:
        lines += ["", "Taken out: " + " ".join(
            t for t in (finding["claim"], finding["url"]) if t)]
    return lines


def iter_export_part(user):
    """The download's "Errands" part: every note with what was left out of
    it, what was asked and answered, and what it looked for. What came back
    stands in the sessions, as entries."""
    # Not one whose entry was deleted: its page is gone too, and the row
    # goes with the entry when that is removed for good.
    there = Errand.query.filter_by(user_id=user.id).join(
        Node, Node.id == Errand.node_id).filter(Node.deleted_at.is_(None))
    for number, errand in enumerate(there.order_by(Errand.id).all(), 1):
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
        if errand.state == "back" and _alive(errand.result_node_id):
            lines += _reread_lines(errand.read("result").get("reread"))
        trail = errand.read("trail")
        if trail:
            lines += ["", "**What it looked for**", ""] + [
                "- " + ": ".join(t for t in (
                    step.get("line"), step.get("words") or (
                        (step.get("url") or "") + et.part_of(step)))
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
