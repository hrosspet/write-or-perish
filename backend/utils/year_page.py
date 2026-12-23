"""Your year as it is stored, shown and corrected (YEAR_V1, A.232;
docs/YOUR-YEAR.md). The making is utils/year_making, what is read
utils/year_entries.

``shown`` is the only way out of the stored text: for the page and for the
session started from it alike. It looks at every quoted entry as it is at
that moment, by the rule the making reads by (year_entries.may_be_read).
An entry deleted, closed to AI (AI usage None), withheld, or in which the
words no longer stand word for word takes its quote away and everything
that was said about it; the page then says that a passage is gone, and
why. The stored text is not changed by this: an entry opened to AI again
brings its passage back. When a deleted entry's text is wiped for good,
its quotes go from the stored text too (``forget_deleted``, every day).

A year and its session are never above AI usage Chat, whatever the entries
are set to: a year is made of all of them, so one that is not licensed for
training would be enough, and that can change after the year was made.
"""
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import Node, NodeVersion, User, YearReview
from backend.utils import year_entries as ye
from backend.utils.privacy import AIUsage

logger = logging.getLogger(__name__)

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# A run whose message was never picked up, or whose worker died without a
# word, is over after this long: the page offers to start again.
WAITING_FOR = timedelta(hours=2)
RUNNING_FOR = timedelta(minutes=70)   # above Celery's hard time limit
# The longest version of a passage the person may write.
MAX_OWN_CHARS = 2_000

RUN_KEY = "loore:year:run:{user_id}"
RUN_TTL = 5 * 60
RUN_BEAT_EVERY = 60

# Why a run stopped: the sentence the page shows.
FAILURES = {
    "ai_off": "AI usage is set to None for your account, so no model reads "
              "your entries. You can change it in Account.",
    "capped": "Your account has reached its usage limit, so Loore stopped. "
              "Nothing was saved.",
    "no_access": "Loore's replies are paused for your account, so it did "
                 "not read your year.",
    "no_model": "The model you chose for Loore is not available right now. "
                "Loore does not take another one in its place. Try again "
                "later, or choose a model in Account.",
    "model": "The model did not answer. Nothing was saved. Try again in a "
             "few minutes.",
    "declined": "The model declined to write about these entries. Nothing "
                "was saved. You can try again, or choose another model in "
                "Account.",
    "no_answer": "The model's answer could not be read. Nothing was saved. "
                 "Try again.",
    "nothing_found": "Loore read your entries and found nothing it could "
                     "show you in your own words.",
    "too_little": "There is too little here to look back at.",
    "changed": "Your entries were deleted while Loore was reading, so it "
               "stopped. Nothing was saved.",
    "stopped": "It stopped before it was done. Nothing was saved. Try "
               "again.",
}


def enabled():
    from flask import current_app
    return bool(current_app.config.get("YEAR_V1", False))


# ── Rows ────────────────────────────────────────────────────────────────

def _rows(user_id, year):
    return YearReview.query.filter_by(user_id=user_id, year=year)


def latest_done(user_id, year):
    return _rows(user_id, year).filter_by(state="done").order_by(
        YearReview.id.desc()).first()


def newest(user_id, year):
    return _rows(user_id, year).order_by(YearReview.id.desc()).first()


def finished(user_id, year):
    """The finished years, oldest first (their versions)."""
    return _rows(user_id, year).filter_by(state="done").order_by(
        YearReview.id).all()


def under_way(row):
    return row is not None and row.state in ("waiting", "running")


def settle(row, now=None):
    """Mark a run that is over without having said so as stopped. Its
    lock in Redis says whether it lives; without Redis, its age."""
    from backend.utils import run_locks
    if not under_way(row):
        return row
    age = (now or datetime.utcnow()) - row.created_at
    over = age > (RUNNING_FOR if row.state == "running" else WAITING_FOR)
    if row.state == "running" and not over and age > timedelta(
            seconds=2 * RUN_BEAT_EVERY):
        holder = run_locks.holder(RUN_KEY.format(user_id=row.user_id),
                                  unreachable="unknown")
        over = holder is None
    if over:
        changed = YearReview.query.filter(
            YearReview.id == row.id,
            YearReview.state.in_(("waiting", "running"))).update(
                {"state": "failed", "error": "stopped"},
                synchronize_session=False)
        db.session.commit()
        db.session.refresh(row)
        if changed:
            logger.warning("Year %s of user %s: the run was over without "
                           "an end; marked stopped", row.id, row.user_id)
    return row


def content_of(row):
    data = json.loads(row.get_content() or "{}")
    data.setdefault("passages", [])
    return data


def _store(row, data):
    row.set_content(json.dumps(data, ensure_ascii=False))
    row.quoted_nodes = json.dumps(sorted(_rests_on(data)))


def _rests_on(data):
    """The ids of all entries a stored year quotes or rests on."""
    ids = {q["node"] for p in data["passages"] for q in (
        [p["lead"]] if p.get("lead") else []) + p["shown"]}
    return ids | set((data.get("question") or {}).get("rests_on") or [])


# ── What may be shown now ───────────────────────────────────────────────

class _Entries:
    """The quoted entries as they are now, each decrypted once."""

    def __init__(self, user, node_ids):
        from backend.utils.encryption import decrypt_content, prefetch_deks
        zone = ye.zone_of(user)
        rows = ye.may_be_read(user).filter(
            Node.id.in_(sorted(node_ids))).with_entities(
                Node.id, Node.content, Node.created_at).all() \
            if node_ids else []
        prefetch_deks([r.content for r in rows])
        self.text = {r.id: ye.readable(decrypt_content(r.content))
                     for r in rows if r.content}
        self.when = {r.id: ye.local(r.created_at, zone) for r in rows}

    def quote(self, q):
        """The quote with its date, or None when its entry no longer
        gives it."""
        if q["node"] not in self.text:
            return None
        words = ye.locate(q["words"], self.text[q["node"]])
        if words is None:
            return None
        return {"node_id": q["node"], "words": words,
                "date": self.when[q["node"]].date().isoformat()}

    def question(self, stored):
        """The stored question while everything it rests on may be read
        and is unchanged; one that rests on nothing we can name is not
        shown."""
        from backend.utils.year_making import question_holds
        return stored["text"] if question_holds(stored, self.text) else None


def _entries_of(user, data):
    return _Entries(user, _rests_on(data))


def _shown_passage(p, entries):
    """(the passage as it may be shown, whether something of it is gone).
    None in place of the passage when nothing of it is left."""
    lead = entries.quote(p["lead"]) if p.get("lead") else None
    shown = [entries.quote(q) for q in p["shown"]]
    whole = (all(shown) and (lead is not None or not p.get("lead"))
             and not p.get("forgotten"))
    out = {"id": p["id"], "part": p["part"], "lead": lead,
           "shown": shown if whole else [],
           "name": p.get("name") if whole else None,
           "said": p.get("said") if whole else None,
           "became": p.get("became") if whole else None,
           "own": (p.get("own") or {}).get("text"),
           "out": bool(p.get("out")),
           # False: a quote is gone, and with it what rested on it.
           "whole": whole}
    if whole:
        return out, False
    # The person's own words about it are theirs: they stay, without the
    # quotes that are gone. So does a wish whose entry still says it.
    if out["own"] or (p["part"] == "wanted" and lead is not None):
        return out, True
    return None, True


def general_question(year):
    """The question for everybody: where there is none made from the
    person's entries, or no longer."""
    return f"What do you want in {year + 1}?"


def shown(user, row):
    """The year as it may be shown now: {"passages", "question",
    "something_gone", "left_out", "in_part"}. Passages taken out are among them,
    marked ``out``."""
    return _shown(user, row, content_of(row))


def _shown(user, row, data):
    entries = _entries_of(user, data)
    passages, gone = [], False
    for p in data["passages"]:
        now, lost = _shown_passage(p, entries)
        gone = gone or (lost and not p.get("out"))
        if now is not None:
            passages.append(now)
    return {
        "passages": passages,
        "question": (entries.question(data.get("question"))
                     or general_question(row.year)),
        "something_gone": gone,
        "left_out": bool(data.get("left_out")),
        "in_part": bool(data.get("in_part")),
    }


def whole_now(user, passages):
    """A test for corrections_note: whether every quote of a stored
    passage may be read. The entries are looked at when this is called;
    the making calls it as it puts a request together."""
    entries = _entries_of(user, {"passages": passages})
    return lambda p: not _shown_passage(p, entries)[1]


# ── The person's corrections ────────────────────────────────────────────

class NotLatest(Exception):
    """A correction to a version that is not the newest one."""


def correct(user, row_id, passage_id, own=..., out=...):
    """Write the person's version of a passage (``own``: a text, or None
    to have Loore's words back) or take it out / put it back (``out``).
    Returns the row, or None when there is no such passage of theirs."""
    row = YearReview.query.filter_by(
        id=row_id, user_id=user.id, state="done").with_for_update().first()
    if row is None:
        return None
    if latest_done(user.id, row.year).id != row.id:
        raise NotLatest()
    data = content_of(row)
    for p in data["passages"]:
        if p["id"] != passage_id:
            continue
        now = datetime.utcnow().isoformat()
        if own is not ...:
            p["own"] = {"text": own, "at": now} if own else None
        if out is not ...:
            p["out"] = now if out else None
        _store(row, data)
        db.session.commit()
        return row
    return None


# ── Saving a run ────────────────────────────────────────────────────────

def finish(row_id, user, data, read_at, **columns):
    """Save what a run made, with the corrections made meanwhile to the
    version before it (the person's edit wins). A run whose row was
    deleted or stopped meanwhile saves nothing."""
    from backend.utils import year_making as ym
    from backend.utils.hidden_rows import corpus_changed
    from backend.utils.privacy import account_allows_ai
    row = YearReview.query.filter_by(id=row_id).populate_existing(
        ).with_for_update().first()
    if row is None or row.state != "running":
        raise ym.YearFailed("stopped")
    if corpus_changed(user.id, read_at):
        raise ym.YearFailed("changed")
    if not account_allows_ai(user):
        raise ym.YearFailed("ai_off")
    before = _rows(user.id, row.year).filter_by(state="done").order_by(
        YearReview.id.desc()).with_for_update().first()
    if before is not None:
        data["passages"] = ym.assemble(
            [p for p in data["passages"]
             if not (p.get("own") or p.get("out"))],
            ym.corrected(content_of(before)["passages"]))
    _store(row, data)
    for name, value in columns.items():
        setattr(row, name, value)
    row.state, row.step, row.error = "done", None, None
    row.finished_at = datetime.utcnow()
    db.session.commit()


# ── Entries whose text is gone for good ─────────────────────────────────

def _text_there(ids):
    """Those of *ids* whose entry still has its text (also while deleted,
    in the days of grace)."""
    out, ids = set(), sorted(ids)
    for i in range(0, len(ids), 500):
        out |= {n for (n,) in Node.query.filter(
            Node.id.in_(ids[i:i + 500]), Node.content.isnot(None)
        ).with_entities(Node.id)}
    return out


def forget_deleted():
    """Take the quotes of entries whose text is gone for good out of the
    stored years, with what was said about them, and the question out of
    a session that opened with it (settle_opening). Runs every day (tasks/
    node_cleanup) and finds its work in what is stored, so a day it failed
    is made up for on the next. Only a year that needs it is opened. Each
    has its own commit; one that fails is logged by its id and does not
    hold up the others. Returns (changed, failed)."""
    from backend.utils.error_privacy import describe_exception
    changed = failed = 0
    rows = db.session.query(
        YearReview.id, YearReview.quoted_nodes, YearReview.opening_node_id,
        YearReview.user_id, YearReview.created_at).filter(
        YearReview.content.isnot(None)).order_by(YearReview.id).all()
    for row_id, quoted, opening, user_id, since in rows:
        try:
            ids = set(json.loads(quoted)) if quoted else None
            lost = ids is None or not ids <= _text_there(ids)
            if not lost and (opening is None
                             or _untouched(user_id, ids, since)):
                continue
            row = YearReview.query.filter_by(id=row_id).populate_existing(
                ).with_for_update().first()
            if row is not None:
                settled = settle_opening(row)
                if lost:
                    _forget_in(row)
                changed += lost or settled
            db.session.commit()
        except Exception as e:  # noqa: BLE001 - the next row, the next day
            db.session.rollback()
            failed += 1
            logger.error("Year %s: quotes of deleted entries not taken "
                         "out: %s", row_id, describe_exception(e))
    return changed, failed


def _untouched(user_id, ids, since):
    """Whether all of the entries may be read and none was edited after
    *since*, by their columns alone: nothing is decrypted for it."""
    user = db.session.get(User, user_id)
    return ye.may_be_read(user).filter(
        Node.id.in_(ids), Node.updated_at <= since).count() == len(ids)


def _forget_in(row):
    data = content_of(row)
    there = _text_there(_rests_on(data))
    kept = []
    for p in data["passages"]:
        lead = p["lead"] if p.get("lead") \
            and p["lead"]["node"] in there else None
        if (lead or not p.get("lead")) and all(
                q["node"] in there for q in p["shown"]):
            kept.append(p)
        elif p.get("own") or (p["part"] == "wanted" and lead):
            kept.append({**p, "lead": lead, "shown": [], "said": None,
                         "became": None, "name": None, "forgotten": True})
    data["passages"] = kept
    if not set((data.get("question") or {}).get("rests_on") or []) <= there:
        data["question"] = None
    _store(row, data)


# ── The session that goes on from the year ──────────────────────────────

SESSION_ENTRY = "year"

_BECAME_TEXT = {"happened": "it happened", "changed": "it became something "
                "else", "let_go": "they let it go", "open": "still open"}

SESSION_NOTE = """[Your year: this session goes on from Loore's look back at {year}, which the person has just read on their page. It holds, as the page shows it now:
{passages}
Your first message here is the question that stood under it.
{taken_out}What this session is for: the person finds out, in their own words, what they want in {next_year}. Listen to their answer first; ask one short question at a time, only while it helps them say it more plainly. Do not repeat the year to them, do not propose wishes of your own and do not improve theirs: a wish may stay small, practical or unfinished. When they have said what they want, read it back in their words, one line each, and ask whether you should put these into their Intentions. Only after they say yes, call update_artifact for "intentions": each one an entry of its own under "# Endorsed", named with the words they used, held since today, also when a wider intention it belongs to is there already. Only one that stands there in nearly the same words gets a dated note instead. Nothing that is there is removed or reworded. If they want none, that is a complete answer. What their AI preferences say about how you answer comes before all of this.]"""


def _date_text(iso):
    d = datetime.fromisoformat(iso)
    return f"{d.day} {d:%B}"


@dataclass
class SessionNote:
    """What a turn is told, and what it is made of: the turn's licence has
    to hear of both before it chooses the key."""
    text: str
    node_ids: list
    row: YearReview


def session_note(user, root):
    """The SessionNote of a reply in a session started from the year, or
    None: the year as it may be shown now. The person's own versions stand
    in place of Loore's words; what they took out, and what they wrote
    about entries that may no longer be read, is not repeated."""
    if root is None or root.started_from != SESSION_ENTRY \
            or root.user_id != user.id or not enabled():
        return None
    row = YearReview.query.filter_by(
        user_id=user.id, session_node_id=root.id, state="done").order_by(
            YearReview.id.desc()).first()
    if row is None:
        return None
    data = content_of(row)
    entries = _entries_of(user, data)
    lines, taken_out, node_ids = [], False, set()
    for stored in data["passages"]:
        p, _lost = _shown_passage(stored, entries)
        if p is None or (p["own"] and (
                not p["whole"] or stored.get("forgotten"))):
            continue
        if p["out"]:
            taken_out = True
            continue
        quotes = ([p["lead"]] if p["lead"] else []) + p["shown"]
        node_ids |= {q["node_id"] for q in quotes}
        said = (f"In the person's own words: {p['own']}" if p["own"]
                else p["said"] or "")
        became = _BECAME_TEXT.get(p["became"]) if not p["own"] else None
        head = {"wanted": "They wanted", "unnoticed": "Side by side",
                "returning": f"Kept coming back ({p['name']})"}[p["part"]]
        lines.append(f"- {head}: " + " / ".join(
            f"\"{q['words']}\" ({_date_text(q['date'])})" for q in quotes)
            + "." + (f" {became[0].upper()}{became[1:]}." if became else "")
            + (f" {said}" if said else ""))
    values = {
        "year": row.year, "next_year": row.year + 1,
        "passages": "\n".join(lines) or "- (nothing is left on it)",
        "taken_out": ("They took something out of it. Do not ask about "
                      "that.\n" if taken_out else "")}
    return SessionNote(text=SESSION_NOTE.format(**values),
                       node_ids=sorted(node_ids), row=row)


def settle_opening(row):
    """Put the general question in the place of the one the session of
    *row* opened with, once an entry it rests on was deleted, edited or
    closed to AI. The speech made of it goes too, and no earlier version is
    kept. A first message the person edited is theirs and stays. Called
    every day, and before the session is shown, spoken or sent to a model.
    Returns whether the question is gone; the caller commits."""
    if row.opening_node_id is None:
        return False
    question = content_of(row).get("question")
    if question and _entries_of(db.session.get(User, row.user_id), {
            "passages": [], "question": question}).question(question):
        return False
    forget_opening(row)
    return True


def forget_opening(row):
    """The second half of settle_opening, whatever became of the entries:
    also for a year that is deleted, after which nobody could tell what
    its question rested on."""
    from backend.utils.audio_storage import clear_tts_artifacts
    from backend.utils.tokens import approximate_token_count
    node_id, row.opening_node_id = row.opening_node_id, None
    node = Node.query.filter_by(id=node_id).with_for_update().first() \
        if node_id is not None else None
    if node is None or node.content is None or NodeVersion.query.filter_by(
            node_id=node.id).first() is not None:
        return
    text = general_question(row.year)
    node.set_content(text)
    node.token_count = approximate_token_count(text)
    clear_tts_artifacts(node)


def settle_session(root=None, message_id=None):
    """settle_opening for whoever is about to show, speak or send a
    thread: by its *root*, or by the id of one message. Commits when the
    question is gone."""
    if message_id is not None:
        rows = YearReview.query.filter_by(opening_node_id=message_id)
    elif root is not None and root.started_from == SESSION_ENTRY:
        rows = YearReview.query.filter(
            YearReview.session_node_id == root.id,
            YearReview.opening_node_id.isnot(None))
    else:
        return
    if any([settle_opening(row) for row in rows.all()]):
        db.session.commit()


def make_session(row, user, mode):
    """The session's thread: the prompt node every Voice / Text session
    starts with, marked as started here, and under it, as Loore's first
    message, the question the page shows now, word for word. At AI usage
    Chat, never Train: every turn of it carries the year. No request is
    made here: Voice asks for the message's speech when it opens and finds
    none. Commits."""
    from backend.utils import first_reflection as fr
    from backend.utils.session_helpers import create_agentic_root
    from backend.utils.tokens import approximate_token_count
    root = create_agentic_root(
        user.id, "voice" if mode == "voice" else "textmode", "private",
        AIUsage.CHAT.value)
    root.started_from = SESSION_ENTRY
    model_id = fr.reply_model(user)
    text = shown(user, row)["question"]
    reply = Node(user_id=fr._model_account(model_id).id, parent_id=root.id,
                 human_owner_id=user.id, node_type="llm", llm_model=model_id,
                 llm_task_status="completed", llm_task_progress=100,
                 privacy_level="private", ai_usage=AIUsage.CHAT.value,
                 token_count=approximate_token_count(text))
    reply.set_content(text)
    db.session.add(reply)
    db.session.flush()
    row.session_node_id = root.id
    row.opening_node_id = \
        reply.id if text != general_question(row.year) else None
    db.session.commit()
    return reply


# ── Home and the menu ───────────────────────────────────────────────────

def user_fields(user, now=None):
    """The current-user payload's fields; no key while YEAR_V1 is off.
    ``year_line``: what Home's line is about, only from 26 December to 15
    January, only for somebody who has a year, never once it was closed
    ({"year", "made"}), else null."""
    from backend.utils.privacy import account_allows_ai
    if not enabled():
        return {}
    year, line = ye.line_window(user, now), None
    if year and user.year_line_closed_at is None and account_allows_ai(user):
        made = latest_done(user.id, year) is not None
        if made or ye.span(user, year)["kind"] == "year":
            line = {"year": year, "made": made}
    return {"year_v1_enabled": True, "year_line": line}
