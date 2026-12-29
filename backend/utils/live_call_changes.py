"""What an answer of a live conversation changes, and when
(docs/LIVE-CALL.md, "Changes during the conversation").

An answer can be thrown away until its voice has begun, so the task that
writes it changes nothing. It keeps what the answer asks for (``keep``) and
puts the mark LATER into the answer's tool record. The page says when the
answer can't be thrown away any more (``stays``), and then a task of its own
carries it out (tasks/live_call_changes), beside the conversation:

- the proposal at the end of the answer becomes the living one of its kind,
  and takes the place of the one before (``settle``);
- a proposal they said yes to is applied, one they don't want is taken off;
- the texts Loore changes without asking (intentions, memory, the
  scratchpad, their own pages) are written by a second request. While that
  goes on their entries in the answer's record are RUNNING.

What is kept is the prompt the answer was made from and what the answer
asked for. It is in Redis under the call's data key for KEPT_SECONDS, as the
prompts of utils/prompt_cache are, and goes when it is taken up or when the
answer is thrown away. An answer whose changes were never carried out (it
was not heard, the page was closed, Redis lost them) still has its mark, and
the next answer is told.
"""
import json
import logging
import time
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import Draft, ExternalItem, Node, UserArtifact
from backend.utils.encryption import decrypt_content, encrypt_with_dek
from backend.utils.live_call import (
    REPLY_KEYS_SECONDS, _quietly, _s, lock_reply)
from backend.utils.proposals import (
    PROPOSAL_TOOLS, is_own_live_proposal, node_is_users)
from backend.utils.tool_record import entry_names

logger = logging.getLogger(__name__)

# ── Heuristics (named here, listed in the PR) ────────────────────────────
# How long an answer's changes wait to be told that it stays: longer than
# the longest answer is written and spoken.
KEPT_SECONDS = 15 * 60
# A change of a text that has been RUNNING for so long was interrupted (a
# server that was restarted): it counts as failed. Longer than its three
# tries can take.
RUNNING_STALE_AFTER = timedelta(minutes=5)
# How long the next answer waits for the last one's proposals to be on
# record (a tenth of a second, unless the worker is busy).
SETTLE_WAIT_SECONDS = 2.0

# The mark in a reply's tool record: its changes are not carried out yet.
LATER = "_later"
# The mark of an answer from which on all answers of the call get more
# effort (live_call_text.HARDER_ON).
MORE_EFFORT = "_effort"
RUNNING = "running"

INTERRUPTED_TEXT = "It was interrupted, and nothing was saved."

_TAGS = {"todo_pending": "todo-proposal",
         "github_issue_pending": "issue-proposal",
         "feedback_pending": "feedback-proposal",
         "share_pending": "share-proposal"}


# ── Kept until the answer stays ──────────────────────────────────────────

def _kept(reply_id):
    return f"loore:call:changes:{reply_id}"


def _staying(reply_id):
    return f"loore:call:stays:{reply_id}"


def keep(reply_id, work, dek):
    """Keep what the answer *reply_id* asks for (*work*, see
    CallReply.work). Carried out at once when the answer stays already."""
    sealed = encrypt_with_dek(json.dumps(work), dek)

    def write(r):
        r.set(_kept(reply_id), sealed, ex=KEPT_SECONDS)
        return bool(r.get(_staying(reply_id)))
    if _quietly("keeping an answer's changes", write):
        _start(reply_id, work["user"])


def stays(reply_id, user_id):
    """The person heard the answer *reply_id* of *user_id* begin and it
    can't be thrown away any more: what it asks for is carried out, now or
    as soon as it is written. Any number of times."""
    def mark(r):
        r.set(_staying(reply_id), "1", ex=REPLY_KEYS_SECONDS)
        return bool(r.get(_kept(reply_id)))
    if _quietly("marking an answer that stays", mark):
        _start(reply_id, user_id)


def _start(reply_id, user_id):
    """Once, whoever comes to it first."""
    if _quietly("starting an answer's changes", lambda r: r.set(
            f"loore:call:changing:{reply_id}", "1", nx=True,
            ex=REPLY_KEYS_SECONDS)):
        from backend.tasks.live_call_changes import carry_out
        carry_out.delay(reply_id, user_id)


def take(reply_id):
    """What was kept, which is then gone; None when there is nothing."""
    def read(r):
        raw = _s(r.get(_kept(reply_id)))
        r.delete(_kept(reply_id))
        return raw
    raw = _quietly("taking an answer's changes", read)
    return json.loads(decrypt_content(raw)) if raw else None


def forget(reply_id):
    """The answer was thrown away."""
    _quietly("forgetting an answer's changes",
             lambda r: r.delete(_kept(reply_id)))


def is_staying(reply_id):
    return bool(_quietly("asking whether an answer stays",
                         lambda r: r.get(_staying(reply_id))))


# ── What the kept prompt holds ───────────────────────────────────────────
#
# A setting can change while the conversation goes on, and the prompt is sent
# again. So every row whose text it holds is noted when it is put in
# ({table: ids}), and all of them are asked for before each request
# (still_readable). One that is missing by then, for whatever reason, stops
# the request; none is ever taken off the list.

def pinned_rows(node_chain, user_id):
    """The documents that the person's own nodes of *node_chain* pin and a
    model may be given now. Taken before the prompt is made."""
    from backend.utils.context_artifacts import _ROW_MODELS
    rows = {}
    for node in node_chain:
        if node.deleted_at is not None or not node_is_users(node, user_id):
            continue
        for pin in node.context_artifacts:
            model = _ROW_MODELS.get(pin.artifact_type)
            if pin.artifact_type != "prompt" and model is not None:
                rows.setdefault(model.__tablename__, set()).add(
                    pin.artifact_id)
    return readable_rows(rows, user_id)


def merged_rows(*rows):
    """All of the {table: ids} *rows* in one."""
    merged = {}
    for held in rows:
        for table, ids in (held or {}).items():
            merged.setdefault(table, set()).update(ids)
    return {table: sorted(ids) for table, ids in merged.items() if ids}


def still_readable(rows, user_id):
    """Whether a model may (still) be given every one of *rows* in an answer
    to *user_id*: none deleted, taken from AI, or closed to them by its
    owner."""
    from backend.tasks.llm_completion import _turn_still_readable
    return (all_readable(rows, user_id)
            and _turn_still_readable(rows.get(Node.__tablename__) or ()))


def all_readable(rows, user_id):
    """Whether each of *rows* is among the readable ones."""
    return readable_rows(rows, user_id) == merged_rows(rows)


def readable_rows(rows, user_id):
    """Those of *rows* that are there, are theirs (an entry: open to them)
    and may be read by AI."""
    from backend.utils.context_artifacts import _ROW_MODELS
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.prompt_cache import _readable_entries
    models = {m.__tablename__: m
              for m in (*_ROW_MODELS.values(), ExternalItem)}
    found = {}
    for table, ids in rows.items():
        if table == Node.__tablename__:
            found[table] = _readable_entries(ids, user_id)
            continue
        model = models.get(table)
        if model is None:
            continue
        rule = [model.id.in_(list(ids)), model.user_id == user_id]
        # A saved reference has no setting of its own: the account's holds.
        if hasattr(model, "ai_usage"):
            rule.append(model.ai_usage.in_(AI_ALLOWED))
        if hasattr(model, "deleted_at"):
            rule.append(model.deleted_at.is_(None))
        found[table] = {
            i for (i,) in db.session.query(model.id).filter(*rule)}
    return merged_rows(found)


def may_go_out(work):
    """Whether everything in the kept prompt may still reach a model. Asked
    before every request that sends it again."""
    from backend.models import User
    from backend.tasks import llm_completion as task
    from backend.utils.privacy import account_allows_ai
    user_id = work["user"]
    db.session.rollback()
    return (account_allows_ai(db.session.get(
                User, user_id, populate_existing=True))
            and still_readable(work["rows"], user_id)
            and task._render_variant(user_id) == work["variant"])


def mark_of(calls, proposals):
    """The LATER entry for an answer that asks for *calls* and proposes
    *proposals* (labels), or None when it changes nothing."""
    if not calls and not proposals:
        return None
    return {"name": LATER, "tools": sorted({c["name"] for c in calls}),
            "kinds": kinds_of(calls), "proposals": list(proposals)}


def kinds_of(calls):
    """The kinds of text *calls* change, each once, in order."""
    return list(dict.fromkeys(kind_of(c) for c in calls if _is_written(c)))


def kind_of(call):
    value = (call.get("input") or {}).get("kind")
    return value.strip().lower() if isinstance(value, str) else ""


def _is_written(call):
    """Whether *call* changes a text, which a second request writes. One
    that names no such text (the todo list, a kind that can't be) is
    refused by the tool at once."""
    from backend.tasks.llm_completion import (
        RESERVED_ARTIFACT_KINDS, _ARTIFACT_KIND_RE)
    kind = kind_of(call)
    return (call.get("name") == "update_artifact"
            and bool(_ARTIFACT_KIND_RE.match(kind))
            and kind not in RESERVED_ARTIFACT_KINDS)


def proposals_in(text, user_id):
    """The labels of the proposals *text* holds."""
    from backend.tasks import llm_completion as task
    found = (("todo_pending", task._detect_todo_proposal(text)),
             ("github_issue_pending",
              task._detect_github_issue_proposal(text)),
             ("feedback_pending", task._detect_feedback_proposal(text)),
             ("share_pending", task._detect_share_proposal(text)
              and task._share_enabled_for_user(user_id)))
    return [label for label, there in found if there]


# ── The answer's tool record ─────────────────────────────────────────────

def _entries(node):
    try:
        meta = json.loads(node.tool_calls_meta or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    return [e for e in meta if isinstance(e, dict)] if isinstance(
        meta, list) else []


def is_running(entry):
    return entry.get("status") == RUNNING and not _is_stale(entry)


def _is_stale(entry):
    try:
        began = datetime.fromisoformat(entry.get("began"))
    except (TypeError, ValueError):
        return True
    return datetime.utcnow() - began > RUNNING_STALE_AFTER


def as_it_is(entry):
    """*entry*, or, when it says RUNNING and was interrupted, what became
    of it: a failure."""
    if entry.get("status") != RUNNING or is_running(entry):
        return entry
    return {**entry, "status": "error", "error": INTERRUPTED_TEXT}


def record(node_id, kind, result):
    """The change of *kind* that the answer *node_id* started has ended as
    *result*, its entry in the tool record (None: there was nothing to
    change, and no entry stays). Not committed. Success needs no word any
    more; anything else is told with the next answer. False when the answer
    is gone."""
    from backend.utils.node_deletion import lock_node
    node = lock_node(node_id)
    if node is None or node.deleted_at is not None:
        return False
    ended = [] if result is None else [
        {**result, "kind": kind,
         "status_reported": result.get("status") == "success"}]
    meta = []
    for entry in _entries(node):
        if (entry.get("name") == "update_artifact"
                and entry.get("status") == RUNNING
                and entry.get("kind") == kind):
            meta += ended
        else:
            meta.append(entry)
    node.tool_calls_meta = json.dumps(meta)
    return True


# ── The part that needs no model ─────────────────────────────────────────

def asked_from_now_on(node_chain, user_id, since):
    """Whether they asked for more effort "from now on" in this call, which
    began at *since*."""
    return any(
        node.node_type == "llm" and node_is_users(node, user_id)
        and node.created_at >= since and MORE_EFFORT in entry_names(node)
        for node in node_chain)


def settle(work):
    """Put the answer's proposals and its yes on record, and its changes of
    texts as RUNNING. Commits. Returns whether that is done: not when the
    answer was thrown away meanwhile, or the next one was told already that
    nothing came of it (the mark LATER is gone, or was reported)."""
    from backend.tasks import llm_completion as task
    from backend.utils.tool_approvals import ApprovalHold
    user_id = work["user"]
    nodes = lock_reply(work["reply"], user_id)
    node = next((n for n in nodes if n.id == work["node"]), None)
    marked = work["calls"] or work["proposals"]
    if node is None or marked and not any(
            e.get("name") == LATER and not e.get("status_reported")
            for e in _entries(node)):
        db.session.rollback()
        return False
    db.session.commit()
    chain = load_chain(work["chain"])
    results = [
        # What failed was not told yet: this is not the answer's own turn.
        {**result, "status_reported": result.get("status") == "success",
         "afterwards": True}
        for result in task._execute_tool_calls(
            [c for c in work["calls"] if not _is_written(c)],
            node, chain, user_id, client=work.get("client"),
            hold=ApprovalHold(work["hold"], turn_node_id=work["reply"]))]
    if work["take_off"]:
        drop_proposals(chain, user_id)
    if work["proposals"]:
        results += task._auto_create_drafts(
            node.get_content() or "", node, chain, user_id)
    began = datetime.utcnow().isoformat()
    results += [
        {"name": "update_artifact", "kind": kind, "input": {"kind": kind},
         "status": RUNNING, "began": began} for kind in kinds_of(
            work["calls"])]
    mark_reported(work["reported"])
    from backend.utils.node_deletion import lock_node
    node = lock_node(node.id)
    if node is None or node.deleted_at is not None:
        db.session.rollback()
        return False
    node.tool_calls_meta = json.dumps(
        [e for e in _entries(node) if e.get("name") != LATER] + results)
    db.session.commit()
    return True


def load_chain(node_ids):
    """The nodes *node_ids*, in that order, without those that are gone."""
    found = {n.id: n for n in Node.query.filter(Node.id.in_(node_ids))}
    return [found[i] for i in node_ids if i in found]


def drop_proposals(chain, user_id):
    """They don't want what is proposed: no proposal waits any more."""
    from backend.tasks.llm_completion import _supersede_old_proposals
    Draft.query.filter(
        Draft.user_id == user_id, Draft.label.in_(PROPOSAL_TOOLS),
        Draft.parent_id.in_([n.id for n in chain])).delete(
        synchronize_session=False)
    for tool in PROPOSAL_TOOLS.values():
        _supersede_old_proposals(chain, tool, None, user_id)


def mark_reported(places):
    """The answer told the person of *places* ([node id, entry name]), or
    needed no word about them: no later answer is told again."""
    from backend.utils.node_deletion import lock_node
    for node_id, name in places:
        node = lock_node(node_id)
        if node is None:
            continue
        meta = _entries(node)
        for entry in meta:
            if entry.get("name") == name and not is_running(entry):
                entry["status_reported"] = True
        node.tool_calls_meta = json.dumps(meta)


# ── What the next answer is told ─────────────────────────────────────────

NOTES_HEAD = (
    "[What your changes have come to. They see it on their screen: don't "
    "mention what is under way or went well. If something failed, tell them "
    "in this answer, in one sentence, and find out with them how to go on.]")


def wait_until_settled(node_chain):
    """The last answer's proposals and its yes are being put on record:
    wait for that, a moment, so that this answer knows of them."""
    last = next((n for n in reversed(node_chain) if n.node_type == "llm"),
                None)
    if (last is None or LATER not in entry_names(last)
            or not is_staying(first_step(last).id)):
        return
    until = time.monotonic() + SETTLE_WAIT_SECONDS
    while LATER in entry_names(last) and time.monotonic() < until:
        db.session.rollback()
        time.sleep(0.05)
        db.session.refresh(last)


def first_step(node):
    """The node an answer began with (its id is the answer's)."""
    while (node.parent is not None
           and node.parent.continuation_node_id == node.id):
        node = node.parent
    return node


def pending_notes(node_chain, user_id):
    """One line for each living proposal, for an answer in a live
    conversation."""
    drafts = Draft.query.filter(
        Draft.user_id == user_id, Draft.label.in_(PROPOSAL_TOOLS),
        Draft.parent_id.in_([n.id for n in node_chain])).all()
    by_id = {n.id: n for n in node_chain}
    return [f"[{_TAGS[d.label]}:{d.parent_id}: on their screen, not applied.]"
            for d in sorted(drafts, key=lambda d: d.id)
            if is_own_live_proposal(by_id.get(d.parent_id), user_id, d.label)]


def later_note(node, entry):
    """The line for the answer *node* with the mark LATER, and whether it
    is said only once: its changes are being put on record, or they never
    were carried out."""
    if (is_staying(first_step(node).id)
            and datetime.utcnow() - node.created_at < RUNNING_STALE_AFTER):
        return f"[Being done: {_named(entry)}.]", False
    return ("[Not done, because they did not hear the answer that said so, "
            f"or it was interrupted: {_named(entry)}. Do it again if it is "
            "still wanted.]"), True


def _named(entry):
    """What an answer with the mark LATER was to change."""
    what = [f"update_artifact '{k}'" for k in entry.get("kinds") or ()]
    what += [t for t in entry.get("tools") or () if t != "update_artifact"]
    what += [f"the {_TAGS[p].replace('-', ' ')}"
             for p in entry.get("proposals") or () if p in _TAGS]
    return ", ".join(what)


# ── What the page shows ──────────────────────────────────────────────────

def _what(kind, user_id):
    """The text of *kind* as a person is told of it."""
    known = {"intentions": "your intentions", "memory": "memory",
             "scratchpad": "the scratchpad",
             "ai_preferences": "your AI preferences"}
    if kind in known:
        return known[kind]
    row = UserArtifact.latest_for(user_id, kind)
    title = row.title if row is not None else None
    return f"“{title or kind.replace('-', ' ').capitalize()}”"


def _line(entry, user_id):
    """{"kind", "state", "text"} of one change of a text, or None when
    there is nothing to show of it."""
    entry = as_it_is(entry)
    status, kind = entry.get("status"), entry.get("kind") or ""
    if status == "success" or entry.get("status_reported"):
        return None
    what = _what(kind, user_id)
    first = what[:1].upper() + what[1:]
    if status == RUNNING:
        state, text = "writing", f"Updating {what}…"
    elif status == "pending_approval":
        state, text = "waiting", f"{first}: a change waits for your approval"
    else:
        state, text = "failed", f"{first} couldn't be updated"
    return {"kind": kind, "state": state, "text": text}


def on_screen(node, user_id, since):
    """What the page of a conversation that goes on from *node* shows of its
    changes: ``{"proposals": [{node_id, content, tool_calls_meta, kinds}],
    "changes": [{kind, state, text}], "busy"}``. Proposals: the living ones
    of the thread, those being applied, and those applied *since* (the call
    began). ``busy``: something is under way, so ask again soon."""
    from backend.utils.thread_tree import ancestor_chain
    from backend.utils.tool_meta import tool_calls_meta_for
    proposals, changes, busy = [], [], False
    chain = ancestor_chain(
        node.id, Node.parent_id, Node.node_type, Node.deleted_at,
        Node.human_owner_id, Node.user_id, Node.created_at,
        Node.continuation_node_id, Node.tool_calls_meta_stored)
    for node in chain:
        # The names stand beside the sealed record: only what is shown is
        # decrypted.
        names = (entry_names(node) if node.node_type == "llm"
                 and node_is_users(node, user_id)
                 and node.deleted_at is None else set())
        if LATER in names and not busy:
            busy = (datetime.utcnow() - node.created_at < RUNNING_STALE_AFTER
                    and is_staying(first_step(node).id))
        if "update_artifact" in names and node.created_at >= since:
            lines = [_line(e, user_id) for e in reversed(_entries(node))
                     if e.get("name") == "update_artifact"]
            changes += [line for line in lines if line]
        if names & set(PROPOSAL_TOOLS.values()):
            kinds, runs = _shown_kinds(node, since)
            busy = busy or runs
            if kinds:
                proposals.append({
                    "node_id": node.id, "content": node.get_content() or "",
                    "tool_calls_meta": tool_calls_meta_for(node, user_id),
                    "kinds": kinds})
    # The newest line of each text.
    changes = list({c["kind"]: c for c in reversed(changes)}.values())
    return {"proposals": proposals[::-1], "changes": changes,
            "busy": busy or any(c["state"] == "writing" for c in changes)}


def _shown_kinds(node, since):
    kinds, runs = [], False
    for entry in _entries(node):
        name, status = entry.get("name"), entry.get("apply_status")
        if name not in PROPOSAL_TOOLS.values():
            continue
        if (status in ("pending_approval", "partial", "started", "failed")
                or status == "completed" and node.created_at >= since):
            kinds.append(name)
            runs = runs or status == "started"
    return kinds, runs
