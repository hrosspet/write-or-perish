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
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text as sql
from sqlalchemy.exc import OperationalError

from backend.extensions import db
from backend.models import Node, YearReview
from backend.utils import year_entries as ye
from backend.utils.privacy import AIUsage

logger = logging.getLogger(__name__)

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# A run whose message was never picked up, or whose worker died without a
# word, is over after this long: the page offers to start again.
WAITING_FOR = timedelta(hours=2)
RUNNING_FOR = timedelta(minutes=70)   # above Celery's hard time limit
# A run still waiting after this long is given to the worker again: its
# message may have gone with a worker that was killed.
SENT_AGAIN_AFTER = timedelta(minutes=10)
# The longest version of a passage the person may write.
MAX_OWN_CHARS = 2_000
# An older look back offers a new one from this many entries it has not
# read on, or from this many tokens in two entries or more (as Loore counts
# them): one late entry alone does not.
NEW_ENTRIES, NEW_TOKENS = 10, 3_000
# How long a request waits for another change of the same person's years
# (each takes milliseconds), and for how long it prepares its own again
# when another one came first. A finished run tries longer: nobody waits
# for its answer, and what it saves cost many requests.
LOCK_WAIT_SECONDS = 5
TRY_FOR_SECONDS = 10
FINISH_TRY_FOR_SECONDS = 5 * 60

RUN_KEY = "loore:year:run:{user_id}"
RUN_TTL = 5 * 60
RUN_BEAT_EVERY = 60
SENT_KEY = "loore:year:sent:{row_id}"

# The states of a making that goes on.
UNDER_WAY = ("waiting", "running", "batched")
# Why a making in advance stopped when nobody could have had one: the
# provider refuses Loore's account, or takes no more batches. No try of this
# person's (year_ahead.TRIES), and never shown.
ACCOUNT = "account"
# The person closed the message of a failed making whose reading a next one
# can go on with (year_windows): the row stays, unseen.
CLOSED = "closed"

# Why a run stopped: the sentence the page shows.
FAILURES = {
    "ai_off": "AI usage is set to None for your account, so no model reads "
              "your entries. You can change it in Account.",
    "capped": "Your account has reached its usage limit, so Loore stopped. "
              "Nothing was saved.",
    "no_access": "Loore's replies are paused for your account, so it did "
                 "not read your year.",
    "no_model": "The model Loore answers you with is not available right now. "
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


# In place of "Nothing was saved." after a long year stopped on its way.
KEPT = ("What was read so far is kept for a few days, and a new start goes on "
        "from there.")

BUSY = ("Your year is busy saving another change, so this one was not "
        "saved. Try again in a moment.")


def enabled():
    from flask import current_app
    return bool(current_app.config.get("YEAR_V1", False))


# ── One change at a time ────────────────────────────────────────────────

# The first key of the two-key advisory lock: a fixed number naming "a
# person's years", distinct from those of utils/todo_lock (477001),
# utils/recording_limits (694001) and utils/llm_nodes (731001).
_LOCK_NAMESPACE = 974001
# PostgreSQL's SQLSTATE for "lock_timeout reached" (lock_not_available).
_LOCK_NOT_AVAILABLE = "55P03"


class YearBusy(Exception):
    """A change was not saved: another one of the same person's years did
    not make room in time. The session was rolled back."""


@contextmanager
def changing(user_id):
    """One change of a person's years at a time: the lock of utils/
    todo_lock, for years, with the commit that gives it back at the end of
    the block. The rule of recording_device.lock_writer_key holds in the
    block: rows are looked at and written, nothing else. What takes longer
    (the key service, Redis, sending a task) comes before it or after it;
    ``_change`` does that for the stored text.

    Every wait in the block, for the lock or for a row, ends after
    LOCK_WAIT_SECONDS with YearBusy. Other databases (SQLite in the tests)
    take no lock."""
    try:
        if db.session.get_bind().dialect.name == "postgresql":
            db.session.execute(
                sql("SELECT set_config('lock_timeout', :value, true)"),
                {"value": f"{int(LOCK_WAIT_SECONDS * 1000)}ms"})
            db.session.execute(
                sql("SELECT pg_advisory_xact_lock(:namespace, :user_id)"),
                {"namespace": _LOCK_NAMESPACE, "user_id": int(user_id)})
        yield
        db.session.commit()
    except OperationalError as e:
        db.session.rollback()
        if getattr(e.orig, "pgcode", None) != _LOCK_NOT_AVAILABLE:
            raise
        raise YearBusy() from e
    except BaseException:
        db.session.rollback()
        raise


def _change(user_id, prepare, finishing=False):
    """Write what *prepare* makes. It reads, opens and seals the stored
    text without a lock and returns the function that writes; that one runs
    in ``changing`` and answers False when what was read is no longer what
    is stored. Then it is prepared again. YearBusy when the time is over;
    in a request also when the lock was not free in time."""
    end = time.monotonic() + (
        FINISH_TRY_FOR_SECONDS if finishing else TRY_FOR_SECONDS)
    while True:
        write = prepare()
        try:
            with changing(user_id):
                if write() is not False:
                    return
        except YearBusy:
            if not finishing:
                raise
        if time.monotonic() > end:
            raise YearBusy()


# ── Rows ────────────────────────────────────────────────────────────────

def _rows(user_id, year):
    return YearReview.query.filter_by(user_id=user_id, year=year)


def _newest_done(user_id, year):
    return _rows(user_id, year).filter_by(state="done").order_by(
        YearReview.id.desc())


def latest_done(user_id, year):
    return _newest_done(user_id, year).first()


def newest(user_id, year):
    return _rows(user_id, year).filter(YearReview.state != "deleted"
                                       ).order_by(
        YearReview.id.desc()).first()


def finished(user_id, year):
    """The finished years, oldest first (their versions)."""
    return _rows(user_id, year).filter_by(state="done").order_by(
        YearReview.id).all()


def added_since(user, row):
    """How many entries of its year may be read now that were not there, or
    were closed to AI, when *row* was made: what a new version would read
    beside the old. 0 when that is too little to say so (NEW_ENTRIES,
    NEW_TOKENS). One made before the year was over is behind with the first
    later entry, once the year is over."""
    from backend.utils import year_entries as ye
    if row is None or not row.read_nodes:
        return 0
    there = set(json.loads(row.read_nodes))
    new = [n for i, n in ye.sizes(user, row.year).items() if i not in there]
    made_in = ye.now_local(user, row.started_at or row.created_at).year
    too_early = made_in <= row.year < ye.now_local(user).year
    enough = len(new) >= NEW_ENTRIES or (
        len(new) > 1 and sum(new) >= NEW_TOKENS)
    return len(new) if too_early or enough else 0


def delete(user_id, year):
    """Delete the year with all its versions, for good. An empty row says
    that it was deleted."""
    with changing(user_id):
        _rows(user_id, year).delete()
        db.session.add(YearReview(user_id=user_id, year=year,
                                  state="deleted"))


def refusal(user):
    """Why no (further) request may be made for *user* now: a key of
    FAILURES, or None."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import user_is_capped
    from backend.utils.subscriptions import ai_replies_allowed
    if account_on_hold(user.id):
        return "changed"
    if not account_allows_ai(user):
        return "ai_off"
    if not ai_replies_allowed(user):
        return "no_access"
    if user_is_capped(user):
        return "capped"
    return None


def failure_message(row):
    """What the page says of a failed making; None when nothing: Loore had
    begun it by itself, or the person closed the message."""
    if row.by_itself or row.error == CLOSED:
        return None
    text = FAILURES.get(row.error, FAILURES["stopped"])
    return text.replace("Nothing was saved.", KEPT) if row.work else text


def under_way(row):
    return row is not None and row.state in UNDER_WAY


def settle(row, now=None):
    """Mark a run that is over without having said so as stopped. While it
    waits, its age says so, since the press or since its last batch. Once
    it runs, its lock in Redis does (it holds it from its first moment, and
    beats); without Redis, its age since it began, which may be long after
    the press. One with a batch out is over when no batch is."""
    from backend.models import YearBatchJob
    from backend.utils import run_locks
    if not under_way(row):
        return row
    now = now or datetime.utcnow()
    since = row.started_at or row.created_at
    if row.state == "waiting":
        over = now - since > WAITING_FOR
    elif row.state == "batched":
        over = YearBatchJob.query.filter_by(
            review_id=row.id, status="pending").first() is None
    else:
        holder = run_locks.holder(RUN_KEY.format(user_id=row.user_id),
                                  unreachable="unknown")
        over = holder is None or (
            holder == "unknown"
            and now - since > RUNNING_FOR)
    if over:
        row_id, user_id, state = row.id, row.user_id, row.state
        try:
            with changing(user_id):
                changed = YearReview.query.filter_by(
                    id=row_id, state=state).update(
                        {"state": "failed", "error": "stopped"},
                        synchronize_session=False)
        except YearBusy:
            return row      # the next request looks again
        db.session.refresh(row)
        if changed:
            logger.warning("Year %s of user %s: the run was over without "
                           "an end; marked stopped", row_id, user_id)
    elif row.state == "waiting" and now - since > SENT_AGAIN_AFTER:
        _send_again(row.id)
    return row


def send(row_id):
    """Give a run to the background worker. Returns the task's id. Sent
    twice it is still made once: the second message finds the row past
    "waiting" (tasks/year.make)."""
    from backend.tasks.year import make_year
    return str(make_year.delay(row_id).id)[:64]


def _send_again(row_id):
    """At most once in SENT_AGAIN_AFTER, however often the page asks."""
    from backend.utils import run_locks
    from backend.utils.error_privacy import describe_exception
    turn = run_locks.RunLock(SENT_KEY.format(row_id=row_id), "sent",
                             SENT_AGAIN_AFTER.total_seconds())
    if not turn.acquire() or not turn.locked:
        return
    try:
        send(row_id)
        logger.info("Year %s still waits; sent again", row_id)
    except Exception as e:  # noqa: BLE001 - the next turn tries again
        logger.warning("Year %s not sent again: %s", row_id,
                       describe_exception(e))


def content_of(row):
    data = json.loads(row.get_content() or "{}")
    data.setdefault("passages", [])
    return data


def _sealed(data):
    """The columns that hold *data*. Asks the key service: never in
    ``changing``."""
    from backend.utils.encryption import encrypt_content
    return {"content": encrypt_content(json.dumps(data, ensure_ascii=False)),
            "quoted_nodes": json.dumps(sorted(_rests_on(data)))}


def _store(row, data):
    for name, value in _sealed(data).items():
        setattr(row, name, value)


def _as_stored(query):
    """The first row of *query* as the database holds it now."""
    return query.populate_existing().first()


def _still(row_id, content):
    """Whether *content* is what is stored in the row now."""
    return db.session.query(YearReview.id).filter_by(
        id=row_id, content=content).first() is not None


def _write(row_id, columns):
    YearReview.query.filter_by(id=row_id).update(
        columns, synchronize_session=False)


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
        self.whole = {n: ye.fingerprint(t) for n, t in self.text.items()}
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
        return stored["text"] if question_holds(stored, self.whole) \
            else None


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
    "something_gone", "left_out", "in_part", "unread"}. Passages taken out
    are among them, marked ``out``."""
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
        "unread": bool(data.get("unread")),
    }


def whole_now(user, passages):
    """A test for corrections_note: whether every quote of a stored
    passage may be read. The entries are looked at when this is called;
    the making calls it as it puts a request together."""
    entries = _entries_of(user, {"passages": passages})
    return lambda p: not _shown_passage(p, entries)[1]


# ── In the download of the person's data ────────────────────────────────

EXPORT_INTRO = (
    "Loore's look back at a year, as its page shows it now: sentences from "
    "your own entries with their days, what Loore said about them, and where "
    "you corrected it, your words instead.")
# As YearPage.js says them.
EXPORT_PARTS = (("wanted", "What you wanted"),
                ("unnoticed", "What you may not have noticed"),
                ("returning", "What kept coming back"))
EXPORT_BECAME = {"happened": "It happened",
                 "changed": "It became something else",
                 "let_go": "You let it go", "open": "Still open"}


def iter_export_part(user):
    """The data download's part: every finished version of every year of
    *user*'s, oldest first, with what ``shown`` lets the page show at this
    moment; nothing when there is none. The setting makes no difference:
    what is stored is theirs. A making that failed or still runs has shown
    them nothing and is left out. The download only, never
    {user_export}."""
    rows = YearReview.query.filter_by(user_id=user.id, state="done").order_by(
        YearReview.year, YearReview.id).all()
    newest = {row.year: row.id for row in rows}
    for i, row in enumerate(rows):
        if i == 0:
            yield f"# Your year\n\n{EXPORT_INTRO}\n\n"
        yield _export_version(user, row, row.id == newest[row.year])


def _export_version(user, row, is_newest):
    page = shown(user, row)
    made = row.finished_at or row.created_at
    blocks = [f"## {row.year}" + ("" if is_newest else ", an earlier version")
              + f"\n**Written:** {made:%Y-%m-%d %H:%M:%S UTC}"]
    if page["something_gone"]:
        blocks.append("Something that stood here is gone, because an entry "
                      "it quoted was deleted, changed or set to AI usage "
                      "None.")
    for part, title in EXPORT_PARTS:
        passages = [p for p in page["passages"]
                    if p["part"] == part and not p["out"]]
        if passages:
            blocks += [f"### {title}"] + [_export_passage(p)
                                          for p in passages]
    out = [p for p in page["passages"] if p["out"]]
    if out:
        blocks.append("### What you took out")
        blocks.append("\n".join("- " + (
            p["name"] or (p["lead"] or {}).get("words") or p["own"]
            or "A passage whose entry is gone") for p in out))
    if is_newest:
        blocks.append(f"### The question\n\n{page['question']}")
    return "\n\n".join(blocks) + "\n\n---\n\n"


def _export_passage(p):
    lines = [f"**{p['name']}**"] if p["name"] else []
    lines += [f"- {q['date']}: \"{q['words']}\"" for q in (
        [p["lead"]] if p["lead"] else []) + p["shown"]]
    if p["own"]:
        lines.append(f"In your words: {p['own']}")
    elif p["said"]:
        became = EXPORT_BECAME.get(p["became"])
        lines.append("Loore: " + (f"{became}. " if became else "")
                     + p["said"])
    return "\n".join(lines)


# ── The person's corrections ────────────────────────────────────────────

def correct(user, row_id, passage_id, own=..., out=...):
    """Write the person's version of a passage (``own``: a text, or None
    to have Loore's words back) or take it out / put it back (``out``).
    One written under a version while a newer one was being made is
    carried over into the newest too. Returns the row, or None when there
    is no such passage of theirs. YearBusy: it was not saved."""
    from backend.utils import year_making as ym
    mine = YearReview.query.filter_by(
        id=row_id, user_id=user.id, state="done")
    user_id, at = user.id, datetime.utcnow().isoformat()

    def prepare():
        row = _as_stored(mine)
        if row is None:
            raise LookupError
        year, was, data = row.year, row.content, content_of(row)
        p = next((p for p in data["passages"] if p["id"] == passage_id),
                 None)
        if p is None:
            raise LookupError
        if own is not ...:
            p["own"] = {"text": own, "at": at} if own else None
        if out is not ...:
            p["out"] = at if out else None
        changes = [(row_id, was, _sealed(data))]
        newest = _as_stored(_newest_done(user_id, year))
        if newest is None:      # the year was deleted this moment
            raise LookupError
        newest_id = newest.id
        if newest_id != row_id:
            was, data = newest.content, content_of(newest)
            data["passages"] = ym.carried_over(data["passages"], p)
            changes.append((newest_id, was, _sealed(data)))

        def write():
            last = latest_done(user_id, year)
            if last is None or last.id != newest_id or not all(
                    _still(n, was) for n, was, _now in changes):
                return False
            for n, _was, now in changes:
                _write(n, now)
        return write
    try:
        _change(user_id, prepare)
    except LookupError:
        return None
    return mine.first()


# ── Saving a run ────────────────────────────────────────────────────────

def finish(row_id, user, data, read_at, **columns):
    """Save what a run made, with the corrections made meanwhile to the
    version before it (the person's edit wins). A run whose row was
    deleted or stopped meanwhile saves nothing."""
    from backend.utils import year_making as ym
    from backend.utils.hidden_rows import corpus_changed
    from backend.utils.privacy import account_allows_ai
    user_id = user.id
    row = db.session.get(YearReview, row_id)
    if row is None:
        raise ym.YearFailed("stopped")
    year = row.year
    made = [p for p in data["passages"] if not (p.get("own") or p.get("out"))]
    told = ym.corrected(data["passages"])

    def prepare():
        before = _as_stored(_newest_done(user_id, year))
        before_id, was, now = before and before.id, None, data
        if before is not None:
            was, stored = before.content, content_of(before)["passages"]
            # The writer was told to leave these alone, and the person took
            # their correction back meanwhile: they stay as they were.
            back = [p for p in stored if not ym.corrected([p]) and any(
                ym.same_passage(p, k) for k in told)]
            now = {**data, "passages": ym.assemble(
                [dict(p) for p in made + back], ym.corrected(stored))}
        now = _sealed(now)

        def write():
            row = _as_stored(YearReview.query.filter_by(id=row_id))
            if row is None or row.state != "running":
                raise ym.YearFailed("stopped")
            if corpus_changed(user_id, read_at):
                raise ym.YearFailed("changed")
            if not account_allows_ai(user):
                raise ym.YearFailed("ai_off")
            last = latest_done(user_id, year)
            if (last and last.id) != before_id or (
                    before_id and not _still(before_id, was)):
                return False
            _write(row_id, {
                **now, **columns, "state": "done", "step": None,
                "error": None, "finished_at": datetime.utcnow()})
        return write
    _change(user_id, prepare, finishing=True)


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
    stored years, with what was said about them. Runs every day (tasks/
    node_cleanup) and finds its work in what is stored, so a day it failed
    is made up for on the next. Only a year that needs it is opened. Each
    has its own commit; one that fails is logged by its id and does not
    hold up the others. Returns (changed, failed)."""
    from backend.utils.error_privacy import describe_exception
    changed = failed = 0
    rows = db.session.query(
        YearReview.id, YearReview.user_id, YearReview.quoted_nodes).filter(
            YearReview.content.isnot(None)).order_by(YearReview.id).all()
    for row_id, user_id, quoted in rows:
        try:
            ids = set(json.loads(quoted)) if quoted else None
            if ids is not None and ids <= _text_there(ids):
                continue
            _change(user_id, lambda: _forgetting(row_id))
            changed += 1
        except Exception as e:  # noqa: BLE001 - the next row, the next day
            db.session.rollback()
            failed += 1
            logger.error("Year %s: quotes of deleted entries not taken "
                         "out: %s", row_id, describe_exception(e))
    return changed, failed


def _forgetting(row_id):
    """``_change``'s first half for ``forget_deleted``."""
    row = _as_stored(YearReview.query.filter_by(id=row_id))
    if row is None:     # deleted meanwhile
        return lambda: None
    was = row.content
    now = _sealed(_forgotten(content_of(row)))
    return lambda: _write(row_id, now) if _still(row_id, was) else False


def _forgotten(data):
    """*data* without the quotes of entries whose text is gone."""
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
    return data


# ── The session that goes on from the year ──────────────────────────────

SESSION_ENTRY = "year"

_BECAME_TEXT = {"happened": "it happened", "changed": "it became something "
                "else", "let_go": "they let it go", "open": "still open"}

SESSION_NOTE = """[Your year: this session goes on from Loore's look back at {year}, which the person has just read on their page. It holds, as the page shows it now:
{passages}
Your first message here is the question that stood under it when this session began.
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
    None: the newest finished version of that year as it may be shown now,
    also when the session began from an earlier one. The person's own
    versions stand in place of Loore's words; what they took out, and what
    they wrote about entries that may no longer be read, is not
    repeated."""
    if root is None or root.started_from != SESSION_ENTRY \
            or root.user_id != user.id or not enabled():
        return None
    began = YearReview.query.filter_by(
        user_id=user.id, session_node_id=root.id, state="done").first()
    if began is None:
        return None
    row = latest_done(user.id, began.year)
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


def make_session(row, user, mode):
    """The session's thread: the prompt node every Voice / Text session
    starts with, marked as started here, and under it, as Loore's first
    message, the question as the page may show it now: word for word while
    the entries it rests on are there and unchanged, else the one for
    everybody. From then on it is a message like any other and stays; that
    is why it may tell nothing an entry alone could have told
    (year_making.fit_to_stay). At AI usage Chat, never Train: every turn
    of the session carries the year. No request is made here: Voice asks
    for the message's speech when it opens and finds none.

    Of two presses at one moment one makes the session. Returns the first
    message, or None when the year has a session by then."""
    from backend.utils import first_reflection as fr
    from backend.utils.prompts import get_user_prompt_record
    from backend.utils.session_helpers import create_agentic_root
    from backend.utils.tokens import approximate_token_count
    row_id, user_id, seen = row.id, user.id, row.session_node_id
    key = "voice" if mode == "voice" else "textmode"
    # The prompt, the question and its sealed text first.
    prompt = get_user_prompt_record(user_id, key)
    db.session.commit()
    row = db.session.get(YearReview, row_id)
    if row is None:     # deleted this moment
        return None
    prompt_text = prompt.get_content() or ""
    model_id = fr.reply_model(user)
    text = shown(user, row)["question"]
    reply = Node(human_owner_id=user_id, node_type="llm", llm_model=model_id,
                 llm_task_status="completed", llm_task_progress=100,
                 privacy_level="private", ai_usage=AIUsage.CHAT.value,
                 token_count=approximate_token_count(text))
    reply.set_content(text)
    with changing(user_id):
        now = _as_stored(YearReview.query.filter_by(
            id=row_id, user_id=user_id, state="done"))
        if now is None or now.session_node_id != seen:
            return None
        root = create_agentic_root(user_id, key, "private",
                                   AIUsage.CHAT.value,
                                   prompt=(prompt, prompt_text))
        root.started_from = SESSION_ENTRY
        reply.user_id = fr._model_account(model_id).id
        reply.parent_id = root.id
        db.session.add(reply)
        now.session_node_id = root.id
    return reply


# ── What's new and the row of artifacts ─────────────────────────────────

def is_ready(user_id, year):
    """Whether *user_id* has a finished look back on *year* to open: what
    the section in What's new needs (utils/changelog.needs_met)."""
    return enabled() and _newest_done(user_id, year).with_entities(
        YearReview.id).first() is not None


def years_in_artifacts(user):
    """The years with an entry in the row of artifacts ("Your 2026"),
    newest first: each with a finished look back, and the one the page
    opens at when there is something to look back at. None while YEAR_V1 is
    off."""
    if not enabled():
        return None
    years = {year for (year,) in db.session.query(YearReview.year).filter_by(
        user_id=user.id, state="done").distinct()}
    now = ye.current_year(user)
    if now not in years and ye.span(user, now)["kind"] != "nothing":
        years.add(now)
    return sorted(years, reverse=True)
