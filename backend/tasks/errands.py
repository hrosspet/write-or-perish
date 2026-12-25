"""Errands (A.240; docs/ERRANDS.md): the work behind them.

``write_note`` asks the private half for the note while the person waits.
``go`` takes the errand one step further and queues the next: one request to
the provider, or looking the quoted sentences up, or Loore's own words. The
row says after every step where it stands, so a deploy or a killed worker
costs at most the request that was running: ``poll_errands`` finds what
nobody works on and sends it again. Before every request the permission and
the limits are asked anew."""
import json
import logging
import time
from datetime import datetime, timedelta
from uuid import uuid4

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import Errand, User
from backend.utils import errand_private, errand_quotes, errands, run_locks
from backend.utils import errand_text as et
from backend.utils import errand_pdf, errand_reread
from backend.utils import web_requests as wr
from backend.utils.error_privacy import describe_exception
from backend.utils.privacy import AI_ALLOWED

logger = logging.getLogger(__name__)

REQUEST_TYPE = "errand"
RUN_KEY = "loore:errands:run:{id}"
PLACE_KEY = "loore:errands:place:{n}"
# A killed worker's errand is free again after this many seconds; a living
# one renews its hold four times in between.
RUN_TTL = 120
RUN_BEAT_EVERY = 30
# The beat sends an errand again when nothing happened for this long and no
# worker holds it ...
PICK_UP_AFTER = timedelta(seconds=90)
# ... and ends it when nothing happened for this long: nobody waits for it
# any more, and what it knew of the pages may be out of date.
GIVE_UP_AFTER = timedelta(hours=12)
# How often the same request is sent: once more after a break.
TRIES = 2
# Writing up what was found takes a minute or two.
WRITING_MINUTES = 10
# OpenAI searches and writes in one request that can't be continued: cut at
# the errand's minutes it would lose everything, so it gets twice as many,
# within Celery's hard limit of an hour.
ONE_GO_MINUTES = 50
# How many more steps than it has shown a request without numbers is
# counted with: a model may begin several at once.
AHEAD = 3
# About how many tokens the instructions and a note have.
PROMPT_TOKENS = 1_500
# About how many searches and pages Anthropic runs before it pauses.
A_ROUND = 10
# A search or page is counted with at least this many tokens (measured: 4,400
# to 5,600 on average).
A_CALL = 5_000

WHY = {
    "searches": "The searches and pages one errand may use are used up.",
    "minutes": "The time for this errand is used up.",
    "money": "What one errand may cost is used up.",
    "too_dear": "Searching on could have cost more than one errand may.",
    "requests": "The number of steps for this errand is used up.",
    "broken": "The connection broke off.",
}


# The second reading may search as often as this, and open as many pages.
REREAD_CALLS = 2
# So often it goes on after a pause or a PDF; then the first result stands.
REREAD_ROUNDS = 5
REREAD_LINE = "Read its answer again against the pages"
REREAD_NOW = "Stop searching. Answer now, with the JSON and nothing else."
# In the prompt of the models that have the tool (utils/errand_pdf).
PDF_LINE = (" A PDF you open with read_pdf: it gives you the text, a long one "
            "in parts.")
# The seconds before what came back is encrypted once more.
SEAL_WAITS = (1, 3, 6)
# How the one who goes says that it stops by itself (errand_go.txt). Then a
# page too many before it is no reason to give the person.
ENOUGH = "I have what I need"


class _End(Exception):
    """This errand can't go on; ``code`` of errands.FAILURES."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _sealed(value):
    """``Errand.seal`` for what a request has brought, which is paid for:
    where the key service doesn't answer it is asked again."""
    for wait in SEAL_WAITS:
        try:
            return Errand.seal(value)
        except Exception as e:  # noqa: BLE001 - the last one is raised
            logger.warning("errand: couldn't be encrypted, once more: %s",
                           describe_exception(e))
            time.sleep(wait)
    return Errand.seal(value)


# ── The note ────────────────────────────────────────────────────────────

@celery.task(name="backend.tasks.errands.write_note")
def write_note(errand_id):
    with flask_app.app_context():
        run_note(errand_id)


def run_note(errand_id):
    _alone(errand_id, _write_note)


def _alone(errand_id, work, places=()):
    """Run *work* while this errand (and one of *places*) is nobody else's.
    True when it ran."""
    held = []
    try:
        mine = run_locks.RunLock(RUN_KEY.format(id=errand_id), uuid4().hex,
                                 RUN_TTL)
        if not mine.acquire():
            return False
        held.append(mine)
        if places:
            place = next((lock for lock in (
                run_locks.RunLock(key, uuid4().hex, RUN_TTL)
                for key in places) if lock.acquire()), None)
            if place is None:
                return False
            held.append(place)
        with run_locks.heartbeat(held[0], RUN_BEAT_EVERY), \
                run_locks.heartbeat(held[-1], RUN_BEAT_EVERY):
            errands.count_lost(errand_id)
            work(errand_id)
        return True
    finally:
        for lock in held:
            lock.release()


def _write_note(errand_id):
    errand = errands._query(errand_id).populate_existing().one_or_none()
    if errand is None or errand.state != "writing":
        return
    try:
        note = _asked_note(errand)
    except (_End, errand_private.NoAnswer) as e:
        db.session.rollback()
        errand = errands.locked(errand_id, "writing")
        if errand is not None:
            errand.state, errand.error = "failed", e.code
        db.session.commit()
        return
    sealed = _sealed(note)
    # Dropped or deleted meanwhile: nothing is kept.
    errand = errands.locked(errand_id, "writing")
    if errand is not None:
        errand.note = sealed
        errand.state = "questions" if _open(note) else "note"
        errand.error, errand.tries = None, 0
        errand.touched_at = datetime.utcnow()
    db.session.commit()


def _open(note):
    """Loore's questions that nobody has answered yet."""
    return [q for q in note.get("questions") or [] if "a" not in q]


def _asked_note(errand):
    from backend.utils.letter_drafts import intentions_text
    errand_id = errand.id
    user = db.session.get(User, errand.user_id)
    before = errand.read("note")
    asked = before.get("questions") or []
    offer = errands.offer_line(errands._alive(errand.offer_node_id))
    said = "" if not asked else "You asked, and the user answered:\n" + (
        "\n".join(f"- {q['q']}\n  {q['a'] or '(no answer)'}" for q in asked)
        + "\n")
    last = et.prompt("note", today=et.today(user), clock=et.clock(user),
                     offer=offer, asked=said)
    code = "unreadable"
    while True:
        _one_more_try(errand_id, "writing", code)
        try:
            answer = errand_private.ask(
                errand, user, last, errand_private.NOTE_REQUEST,
                may_go_on=lambda: _may_go_on(errand_id, "writing"),
                beside=errand_private.ANSWERS if asked else None)
        except errand_private.NoAnswer as e:
            if e.code != "provider":
                raise
            code = "provider"
            continue
        code = "unreadable"
        note = et.read_note(answer, intentions_text(user.id) or "")
        if note is not None and "questions" not in note:
            return {**note, "questions": asked}
        if note is not None and not asked:
            return {"questions": [{"q": q} for q in note["questions"]]}
        # Unreadable, or a second round of questions: once more.
        last += "\n\nWrite the note now, as JSON, without questions."


def _one_more_try(errand_id, state, code="provider", cost=None):
    """Count this request before it is sent, and write down what it will
    cost about (*cost*): one that never comes back (a killed worker) is
    counted too, and the third is not made; *code* says why the errand ends
    then. Returns the id of the cost row."""
    errand = errands.locked(errand_id, state)
    if errand is None:
        db.session.rollback()
        raise _End("gone")
    if errand.tries >= TRIES:
        db.session.rollback()
        raise _End(code)
    errand.tries += 1
    errand.touched_at = datetime.utcnow()
    log = None
    if cost is not None:
        log = errands.cost_row(errand, REQUEST_TYPE, cost)
        errand.cost_microdollars += cost["cost_microdollars"]
        db.session.flush()
    log_id = log.id if log is not None else None
    db.session.commit()
    return log_id


def _may_go_on(errand_id, state="away"):
    errand = errands._query(errand_id).populate_existing().one_or_none()
    if errand is None or errand.state != state:
        raise _End("gone")
    user = db.session.get(User, errand.user_id, populate_existing=True)
    code = errands.refusal(errand, user)
    if code is not None:
        raise _End(code)


# ── Going ───────────────────────────────────────────────────────────────

@celery.task(name="backend.tasks.errands.go")
def go(errand_id):
    with flask_app.app_context():
        run_step(errand_id)


def run_step(errand_id):
    """One step, and the next one queued."""
    places = [PLACE_KEY.format(n=n)
              for n in range(flask_app.config["ERRANDS_AT_ONCE"])]
    if not _alone(errand_id, _step, places):
        return
    errand = errands._query(errand_id).populate_existing().one_or_none()
    if errand is not None and errand.state == "away":
        errands.dispatch(errand)
    else:
        _send_next()


def _send_next():
    """The place is free: the errand that waits longest goes now, not when
    ``poll_errands`` finds it."""
    for errand in Errand.query.filter_by(
            state="away", work=None).order_by(Errand.sent_at).all():
        if not run_locks.holder(RUN_KEY.format(id=errand.id)):
            errands.dispatch(errand)
            return


def _step(errand_id):
    errand = errands._query(errand_id).populate_existing().one_or_none()
    if errand is None or errand.state != "away":
        return
    name = errand.step
    step = {"searching": _search, "writing_up": _write_up,
            "rereading": _read_again, "checking": _look_up,
            "meaning": _add_meaning}[name]
    try:
        try:
            _may_go_on(errand_id)
        except _End as e:
            # A result that is there comes back whatever happened since:
            # it is paid for, and looking its sentences up asks no model.
            if name != "checking" or e.code == "gone":
                raise
        step(errand_id)
    except _End as e:
        db.session.rollback()
        if e.code == "moved":
            return      # "Stop" in the second reading: the next step goes on
        if name == "rereading" and e.code != "gone":
            return _first_stands(errand_id, {
                "capped": "capped", "ai_off": "ai_off",
                "entry_off": "ai_off"}.get(e.code, "broken"))
        errand = errands.locked(errand_id)
        if e.code == "gone":
            _gone(errand)
        elif errand is None:
            db.session.rollback()
        elif errand.result_node_id is not None:
            # The result is in the session already; only Loore's own words
            # are missing.
            db.session.rollback()
            _say(errand_id, "")
        else:
            errands.finish(errand, "failed", e.code)
    except Exception as e:  # noqa: BLE001 - the result is there already
        if name != "rereading":
            raise
        db.session.rollback()
        logger.error("errand %s: the second reading failed: %s", errand_id,
                     describe_exception(e))
        _first_stands(errand_id, "broken")


def _gone(errand):
    """The person deleted the entry, the account, or what had come back
    already: no word about it. *errand* is locked, or None."""
    if errand is None:
        return db.session.rollback()
    back = errand.result_node_id is not None
    errand.state = "back" if back else "stopped"
    errand.error = None if back else "gone"
    errand.step, errand.work = None, None
    if not back:
        errand.result = None
    errand.finished_at = datetime.utcnow()
    db.session.commit()


def _config(name):
    return flask_app.config[name]


def _provider(model_id):
    return _config("SUPPORTED_MODELS")[model_id]["provider"]


def _save(errand_id, at=None, **columns):
    """Write *columns* into the errand's row, unless it was stopped or
    deleted meanwhile, or isn't at the step *at* any more. The row is locked
    for this write only: every text in *columns* was encrypted before
    (_sealed)."""
    errand = errands.locked(errand_id)
    if errand is None:
        raise _End("gone")
    if at and errand.step != at:
        raise _End("moved")
    for name, value in columns.items():
        setattr(errand, name, value)
    errand.touched_at = datetime.utcnow()
    db.session.commit()


def _work(errand):
    """The conversation with the provider, begun now if it wasn't yet. Its
    first message is the approved text and nothing else. ``trail``: the
    steps that are in it; ``size``: about how many tokens it has."""
    work = errand.read("work")
    if work:
        return work
    searches, pages = _allowed(errand.model_id)
    work = {"system": et.prompt(
        "go", today=et.today(), searches=searches, pages=pages,
        minutes=round(_config("ERRAND_MAX_MINUTES")),
        pdf=PDF_LINE if _provider(errand.model_id) == "anthropic" else ""),
        "turns": [{"by": "us", "text": errand.read("note")["sent"]}],
        "sources": {}, "why": "", "trail": [], "size": 0, "reads": 0,
        # The minutes count from here, not from a wait for a free place.
        "began": time.time()}
    _save(errand.id, work=_sealed(work))
    return work


def _used(trail):
    """(searches, pages) among the steps of *trail*."""
    kinds = [step["kind"] for step in trail]
    return kinds.count("search"), kinds.count("page")


def _request(errand_id, work, turns, system, *, minutes, writing=False,
             no_tools=False, since=None):
    """One request to the provider: counted and its cost written down
    before it goes, its steps shown while it runs, its cost corrected
    whatever became of it. *since*: from this step of the trail on only
    REREAD_CALLS searches and as many pages. Returns the answer; its steps
    are in *work* only when the caller keeps them (``_kept``). Raises _End
    when the errand can't go on."""
    errand = errands._query(errand_id).one()
    model_id, user_id, at = errand.model_id, errand.user_id, errand.step
    anthropic = _provider(model_id) == "anthropic"
    searches, pages = _allowed(model_id) if (
        anthropic or since is None) else (REREAD_CALLS, REREAD_CALLS)
    # The steps the conversation holds: those of a request that is lost (a
    # killed worker) went with it.
    trail = list(work["trail"])
    writes, ended_by = writing or not anthropic or since is not None, []

    def on_step(step, answer):
        trail.append({"kind": step.kind, "line": step.line[:300],
                      "words": step.words[:300], "url": step.url[:2000]})
        used, sealed = _used(trail), Errand.seal(trail)
        cost = wr.expected_fields(model_id, answer, AHEAD, writes)
        row = errands.locked(errand_id)
        if row is not None and row.step == at:
            row.trail = sealed
            row.searches, row.pages = used
            row.touched_at = datetime.utcnow()
        errands.estimate(errand_id, log_id, cost)
        db.session.commit()
        # While it writes up, a search is one too many. OpenAI counts the
        # searches and pages itself, together.
        if since is not None and anthropic:
            return max(_used(trail[since:])) > REREAD_CALLS
        return writing or (anthropic and (
            used[0] > searches or used[1] > pages))

    def should_stop():
        """Stopped or deleted by the person, or closed to AI."""
        try:
            row = errands._query(errand_id).with_entities(
                Errand.state, Errand.step, Errand.node_id,
                Errand.user_id).one_or_none()
            code = "gone" if row is None or row.state != "away" else (
                "moved" if row.step != at else
                errands.refusal(row, db.session.get(
                    User, row.user_id, populate_existing=True), cap=False))
            ended_by.append(code)
            return code is not None
        finally:
            db.session.rollback()   # no transaction stays open

    from backend.utils.api_keys import get_api_keys_for_usage
    # The chat key always: nothing of an errand is for training.
    keys = get_api_keys_for_usage(flask_app.config, "chat")
    size = work["size"]
    cost = wr.expected_fields(model_id, wr.Answer(
        ended="", usage={"cache_read_input_tokens": size},
        sent=max(500, wr.tokens_of([system, turns]) - size)),
        0 if writing else AHEAD, writes)
    _may_go_on(errand_id)
    log_id = _one_more_try(errand_id, "away", cost=cost)
    answer = wr.ask(
        model_id, system, turns, keys, user_id=user_id,
        searches=searches, pages=pages,
        page_tokens=_config("ERRAND_PAGE_TOKENS"), on_step=on_step,
        should_stop=should_stop, no_tools=no_tools,
        deadline=time.monotonic() + max(1, minutes) * 60)
    answer.trail = trail
    # Without the provider's numbers the estimate stands, by the steps it
    # took; what it never began to answer isn't paid.
    errands.settle(errand_id, log_id, (
        wr.cost_fields(model_id, answer) if answer.counted else
        wr.expected_fields(model_id, answer, 0 if writing else 1, writes)
        if answer.started else None))
    errands._query(errand_id).update(
        {Errand.requests: Errand.requests + 1}, synchronize_session=False)
    db.session.commit()
    code = {"declined": "declined", "refused": "declined",
            "account": "provider", "error": "error",
            "stopped": ended_by[-1] if ended_by else "gone"}.get(answer.ended)
    if code is not None:
        raise _End(code)
    return answer


def _kept(work, answer, blocks):
    """*answer* becomes part of the conversation, as *blocks*."""
    if blocks:
        work["turns"].append({"by": "model", "blocks": blocks})
    work["sources"].update(answer.sources)
    work["trail"] = answer.trail
    # What was sent for the first time and what it wrote; what was read
    # from the cache is in ``size`` already.
    usage = answer.usage
    new = sum(usage.get(name) or 0 for name in (
        "input_tokens", "cache_creation_input_tokens", "output_tokens"))
    work["size"] += new if answer.counted else (
        new + sum(answer.called.values()) * wr.CALL_TOKENS["anthropic"])


def _allowed(model_id):
    """(searches, pages) as the request may use them. For OpenAI, which
    does everything in one request, the money ceiling is in them."""
    searches, pages = (_config("ERRAND_MAX_SEARCHES"),
                       _config("ERRAND_MAX_PAGES"))
    if _provider(model_id) == "openai":
        calls, most = searches + pages, _config("ERRAND_MAX_USD") * 1_000_000
        while calls > 1 and wr.dearest(model_id, PROMPT_TOKENS, calls) > most:
            calls -= 1
        # Fewer calls: fewer of both, not only pages.
        pages = min(pages, round(calls * pages / (searches + pages)))
        searches = min(searches, max(1, calls - pages))
    return searches, pages


def _said(answer):
    return wr._said({"blocks": answer.blocks})


def _minutes_left(work):
    return _config("ERRAND_MAX_MINUTES") - (time.time() - work["began"]) / 60


def _search(errand_id):
    errand = errands._query(errand_id).one()
    work = _work(errand)
    if _provider(errand.model_id) == "openai":
        return _in_one_go(errand, work)
    left = _minutes_left(work)
    given_up = errand.tries >= TRIES
    if left <= 0 or given_up:
        # Nobody answered twice. What was found before is written up.
        if given_up and len(work["turns"]) == 1:
            raise _End("provider")
        return _writing(errand_id, work, "broken" if given_up else "minutes")
    answer = _request(errand_id, work, work["turns"], work["system"],
                      minutes=left)
    blocks = (answer.blocks if answer.ended in ("paused", "called")
              else wr.without_loose_end(answer.blocks))
    if answer.ended == "broken" and not any(
            "_tool_result" in b.get("type", "") for b in blocks):
        return      # Nothing was found yet: the same request once more.
    _kept(work, answer, blocks)
    if answer.ended == "called":
        # Read here, before a limit is looked at: a call without its answer
        # can't stay in the conversation.
        before = len(work["trail"])
        _pdfs(errand_id, work, answer)
        if len(work["trail"]) > before:
            work["reads"] += 1      # not one that only asked in vain
    result = et.read_result(answer.text) if answer.ended == "done" else None
    if result is not None:
        return _keep_result(errand_id, result, "", work)
    why = _limit(errand_id, work, answer)
    if answer.ended in ("broken", "paused", "called") and why is None:
        if answer.ended == "broken":
            work["turns"].append({"by": "us", "text": "Go on from here."})
        return _save(errand_id, work=_sealed(work), tries=0)
    if answer.ended == "paused":
        # Something else follows now, not the rest of this turn.
        work["turns"][-1]["blocks"] = wr.without_loose_end(answer.blocks)
    _writing(errand_id, work, why)


def _pdfs(errand_id, work, answer, since=None):
    """Answer the model's calls of ``read_pdf``. A PDF is a page, in the
    trail, in the count and for the limit, when it is opened and not when it
    is asked for. *since* as in ``_request``."""
    errand = errands._query(errand_id).one()
    model_id, at = errand.model_id, errand.step
    room = _config("ERRAND_MAX_USD") * 1_000_000 - errand.cost_microdollars
    most = _allowed(model_id)[1] if since is None else REREAD_CALLS
    db.session.rollback()       # no transaction stays open meanwhile

    def show():
        sealed = _sealed(work["trail"])
        row = errands.locked(errand_id)
        if row is not None and row.step == at:
            row.trail, row.pages = sealed, _used(work["trail"])[1]
            row.touched_at = datetime.utcnow()
        db.session.commit()

    def opens(call):
        if _used(work["trail"][since or 0:])[1] >= most:
            answer.at_limit = True
            return None
        step = {"kind": "page", "line": call["line"][:300], "words": "",
                "url": call["url"][:2000]}
        work["trail"].append(step)
        show()
        return step

    results = []
    for call in answer.calls:
        _may_go_on(errand_id)
        db.session.rollback()
        results.append({"id": call["id"], "text": errand_pdf.answer(
            call, work, _config("ERRAND_PAGE_TOKENS"), may_open_scanned=(
                wr.new_tokens_cost(model_id, errand_pdf.SCANNED_TOKENS)
                < room), opens=lambda: opens(call))})
    show()      # with the numbers of the parts, known only now
    work["turns"].append({"by": "us", "results": results})


def _next_costs(model_id, work, calls, writes):
    """What the next request may cost: the conversation read from the
    cache once more, and *calls* searches and pages of the length they had
    in this errand, and a quarter more."""
    used = sum(_used(work["trail"]))
    brings = 1.25 * (work["size"] - PROMPT_TOKENS) / used if used else 0
    return wr.expected_fields(
        model_id, wr.Answer(ended="", usage={
            "cache_read_input_tokens": work["size"]}), calls, writes,
        brings=min(wr.CALL_TOKENS["anthropic"], max(
            A_CALL, round(brings))) if used else None)["cost_microdollars"]


def _limit(errand_id, work, answer):
    """The limit that ends the search now, or None. One that stopped by
    itself was ended by nothing else, except where a search or page too
    many was turned down."""
    if answer.ended == "limit" or (
            answer.at_limit and ENOUGH not in _said(answer)):
        return "searches"
    if answer.ended == "late":
        return "minutes"
    if answer.ended not in ("broken", "paused", "called"):
        return None
    errand = errands._query(errand_id).populate_existing().one()
    most = _config("ERRAND_MAX_USD") * 1_000_000
    if errand.cost_microdollars >= most:
        return "money"
    # What the second reading may cost is kept from the beginning: rather
    # the search ends earlier.
    used, allowed = _used(work["trail"]), _allowed(errand.model_id)
    further = _next_costs(errand.model_id, work, min(
        A_ROUND, max(0, sum(allowed) - sum(used))), False)
    if _config("ERRAND_READ_AGAIN"):
        further += _next_costs(errand.model_id, work, 2 * REREAD_CALLS, True)
    if errand.cost_microdollars + further > most:
        return "too_dear"
    # A request that only had PDFs read is none of these: the number of
    # pages holds them.
    if errand.requests - work["reads"] >= _config("ERRAND_MAX_REQUESTS"):
        return "requests"
    return None


def _writing(errand_id, work, why):
    """The search is over; what was found is written up next."""
    work["why"] = WHY.get(why, "")
    last = work["turns"][-1]
    if "results" in last:
        # A search it asked for beside a PDF hasn't run and won't.
        before = work["turns"][-2]
        before["blocks"] = wr.without_loose_end(
            before["blocks"], [r["id"] for r in last["results"]])
    elif len(work["turns"]) > 1 and last["by"] == "us":
        work["turns"].pop()     # "Go on from here."
    _save(errand_id, work=_sealed(work), step="writing_up", tries=0)


def _write_up(errand_id):
    """The last request: the result as data. The same tools stay named, so
    what was read stays in the provider's cache; if the model searches again
    or its answer can't be read, it is asked once more with the tools shut."""
    errand = errands._query(errand_id).one()
    work = _work(errand)
    if errand.tries >= TRIES:
        raise _End("provider")
    turns = work["turns"] + [
        {"by": "us", "text": et.prompt("write", why=work["why"])}]
    answer = _request(
        errand_id, work, turns, work["system"], minutes=WRITING_MINUTES,
        writing=True, no_tools=bool(work.get("no_tools")))
    if answer.ended == "broken":
        return      # once more
    result = et.read_result(answer.text)
    if result is not None:
        work["turns"] = turns
        _kept(work, answer, wr.without_loose_end(answer.blocks))
        return _keep_result(errand_id, result, work["why"], work)
    if work.get("no_tools"):
        raise _End("unreadable")
    work["no_tools"] = True
    _save(errand_id, work=_sealed(work), tries=0)


def _in_one_go(errand, work):
    """OpenAI: the searches and the result in one request, because what it
    read can't be sent along to a second one. For the same reason nothing
    of it can be carried on: one that had begun and broke off, or whose
    worker was killed, is never sent again by itself. That would be paid a
    second time, and that is for the person to decide ("Send it again")."""
    errand_id = errand.id
    if errand.cost_microdollars:
        raise _End("broken")
    if errand.tries >= TRIES:
        raise _End("provider")
    system = "\n\n".join((
        work["system"],
        "This is one single request: nobody will ask you for the result "
        "later. As soon as you have what you need, don't write the sentence "
        "\"I have what I need.\"; do what follows instead.",
        et.prompt("write", why="")))
    allowed = _allowed(errand.model_id)
    answer = _request(
        errand_id, work, work["turns"], system,
        minutes=min(ONE_GO_MINUTES, 2 * _config("ERRAND_MAX_MINUTES")))
    if answer.ended == "broken":
        if answer.started:
            raise _End("broken")
        return      # it never began: once more
    if answer.ended in ("late", "limit"):
        raise _End("late")
    why = "searches" if (
        answer.searches + answer.pages >= sum(allowed)) else ""
    _kept(work, answer, answer.blocks)
    result = et.read_result(answer.text)
    if result is not None:
        return _keep_result(errand_id, result, WHY.get(why, ""), work)
    if not _said(answer):
        raise _End("unreadable")
    # It said something else: asked for the data, without tools.
    work["no_tools"], work["size"] = True, 0
    _writing(errand_id, work, why)


def _keep_result(errand_id, result, why, work):
    """The result stands. The model reads it once more in the same
    conversation; that is deleted afterwards."""
    whole = {**result, "why": why}
    if not _config("ERRAND_READ_AGAIN"):
        return _to_look_up(errand_id, whole, work)
    if _provider(errands._query(errand_id).one().model_id) == "openai":
        # What it read can't be sent back: the note and the result.
        work = {**work, "size": 0, "turns": [work["turns"][0], {
            "by": "model", "blocks": [{"type": "text", "text": json.dumps(
                result, ensure_ascii=False)}]}]}
    _save(errand_id, result=_sealed(whole), step="rereading",
          work=_sealed(work), tries=0)


def _to_look_up(errand_id, result, work, at=None):
    """Nothing is asked of the provider any more: the conversation goes, and
    the sentences are looked up next. Some pages turn Loore away and not
    the provider's opener; so the sentences that stand in the pages of the
    conversation are marked before it goes."""
    result["findings"] = errand_quotes.mark_given(
        result["findings"], errand_pdf.opened(work.get("turns") or ()))
    _save(errand_id, at, result=_sealed(result), step="checking",
          work=None, tries=0)


# ── The second reading ──────────────────────────────────────────────────

def _read_again(errand_id):
    """The model reads its own result once more, with the pages still in
    front of it, and says what has to change (errand_reread.txt). In the lab
    this caught first paragraphs that misled although every sentence under
    them was right. Whatever happens here, the first result isn't lost."""
    errand = errands._query(errand_id).one()
    work, model_id = _work(errand), errand.model_id
    spent, tries = errand.cost_microdollars, errand.tries
    # OpenAI reads everything anew, so it is asked once and no more.
    again = _provider(model_id) == "anthropic"
    if tries >= (TRIES if again else 1):
        return _first_stands(errand_id, "broken")
    begun, system = "reread" in work, work["system"]
    ask = "\n\n".join(filter(None, (
        et.prompt("reread"), errand_pdf.in_part(work["trail"]))))
    calls = 0 if begun and work["told"] else 2 * REREAD_CALLS - (
        sum(_used(work["trail"][work["reread"]:])) if begun else 0)
    if again:
        costs = _next_costs(model_id, work, max(0, calls), True)
    else:
        findings = errand.read("result")["findings"]
        # Counted before the pages are opened; no transaction meanwhile.
        _one_more_try(errand_id, "away")
        about, pages = errand_reread.pages(findings)
        system = "\n\n".join(filter(None, (system, about)))
        costs = wr.expected_fields(model_id, wr.Answer(
            ended="", sent=wr.tokens_of([system, work["turns"], pages, ask])),
            calls, True)["cost_microdollars"]
    if spent + costs > _config("ERRAND_MAX_USD") * 1_000_000:
        return _first_stands(errand_id, "money")
    # What to do never stands in one message with other people's text.
    asked = [{"by": "us", "text": ask}]
    if not begun:
        work["trail"].append({"kind": "reread", "line": REREAD_LINE,
                              "words": "", "url": ""})
        work["reread"], work["told"] = len(work["trail"]), False
        if again:
            work["turns"] += asked
        _save(errand_id, "rereading", work=_sealed(work),
              trail=_sealed(work["trail"]))
    answer = _request(
        errand_id, work, work["turns"] + ([] if again else [
            {"by": "us", "text": pages}] * bool(pages) + asked),
        system, minutes=WRITING_MINUTES, since=work["reread"])
    if answer.ended == "broken" and again:
        return      # once more
    if answer.ended in ("paused", "called"):
        work["rounds"] = work.get("rounds", 0) + 1
        if work["rounds"] > REREAD_ROUNDS:
            return _first_stands(errand_id, "broken")
        _kept(work, answer, answer.blocks)
        if answer.ended == "called":
            _pdfs(errand_id, work, answer, since=work["reread"])
        return _save(errand_id, "rereading", work=_sealed(work), tries=0)
    changes = et.read_changes(answer.text)
    if changes is not None:
        first = errands._query(errand_id).one().read("result")
        return _to_look_up(errand_id, et.merged(first, changes), work,
                           "rereading")
    if work["told"] or not again or answer.ended == "late":
        return _first_stands(errand_id, (
            "broken" if answer.ended in ("late", "broken") else "unreadable"))
    # One search or page too many, or no JSON: asked for it once more. The
    # tools stay as they were, or everything would be read anew.
    _kept(work, answer, wr.without_loose_end(answer.blocks))
    work["turns"].append({"by": "us", "text": REREAD_NOW})
    work["told"] = True
    _save(errand_id, "rereading", work=_sealed(work), tries=0)


def _first_stands(errand_id, why):
    """The result as it was written first, with the word that it was read
    only once (errand_text.ONCE)."""
    errand = errands._query(errand_id).one()
    try:
        _to_look_up(errand_id, {**errand.read("result"), "once": why},
                    errand.read("work"), "rereading")
    except _End:        # stopped or deleted in this moment
        db.session.rollback()


# ── Back ────────────────────────────────────────────────────────────────

def _look_up(errand_id, look=True):
    """Look every quoted sentence up in its page, then put the result into
    the session. If that can't be done (or not *look*), it comes with the
    word that its sentences aren't checked."""
    result = errands._query(errand_id).one().read("result")
    db.session.rollback()       # no transaction while pages are opened
    try:
        if look:
            result["findings"] = errand_quotes.look_up(result["findings"])
    except Exception as e:  # noqa: BLE001 - the result is paid for
        logger.error("errand %s: its pages weren't looked up: %s", errand_id,
                     describe_exception(e))
        look = False
    if not look:
        result["findings"] = errand_quotes.unchecked(result["findings"])
    sealed = _sealed(result)
    errand = errands._query(errand_id).one()
    placed = errand.result_node_id
    if placed is None:
        node = errands.entry_for(errand, et.result_entry(result),
                                 errands.RESULT_ENTRY)
        if errands.place(errand_id, node, errands.RESULT_ENTRY) is None:
            raise _End("gone")
        placed = node.id
    _save(errand_id, result=sealed, result_node_id=placed, step="meaning",
          tries=0)


def _add_meaning(errand_id):
    """Loore's own words about the result, from the half that knows the
    person. Without them the result stands alone: after "Stop" no model is
    asked for anything any more, whoever takes the errand up."""
    errand = errands._query(errand_id).one()
    user = db.session.get(User, errand.user_id)
    result, note = errand.read("result"), errand.read("note")
    if result.get("once") == "stopped":
        return _say(errand_id, "")
    result_node_id = errand.result_node_id

    def may_go_on():
        """The result is an entry of the person's by now: deleted or closed
        to AI, it goes to no model."""
        _may_go_on(errand_id)
        node = errands._alive(result_node_id)
        if node is None:
            raise _End("gone")
        if node.ai_usage not in AI_ALLOWED:
            raise _End("entry_off")
    may_go_on()
    last = et.prompt("meaning", today=et.today(user), note=note["sent"],
                     result=et.result_for_model(result), mark=et.mark())
    _one_more_try(errand_id, "away")
    try:
        answer = errand_private.ask(
            errand, user, last, errand_private.MEANING_REQUEST,
            may_go_on=may_go_on, beside=errand_private.WEB_RESULT)
    except errand_private.NoAnswer as e:
        if e.code == "provider":
            return      # once more, then the result stays alone
        raise _End(e.code) from None
    _say(errand_id, et.loores_words(answer))


def _say(errand_id, words):
    """The last step: *words* under the result, or the sentence that there
    are none, and only then the errand is back."""
    errand = errands._query(errand_id).populate_existing().one_or_none()
    if errand is not None and errand.meaning_node_id is None:
        node = errands.entry_for(errand, words or et.ALONE,
                                 errands.MEANING_ENTRY)
        errand = errands.place(errand_id, node, errands.MEANING_ENTRY)
        if errand is not None:
            errand.meaning_node_id = node.id
    else:
        errand = errands.locked(errand_id)
    if errand is None:
        return _gone(errands.locked(errand_id))
    errands.finish(errand, "back")


# ── What nobody works on ────────────────────────────────────────────────

@celery.task(name="backend.tasks.errands.poll_errands")
def poll_errands():
    with flask_app.app_context():
        errands.count_lost()
        if not flask_app.config.get("ERRANDS_V1"):
            return 0
        return pick_up()


def pick_up(now=None):
    """Send the errands again that have something to do and nobody at it: a
    worker was killed, or the queue lost them, or there was no free place."""
    now = now or datetime.utcnow()
    sent = 0
    for errand in Errand.query.filter(
            Errand.state.in_(Errand.AT_WORK),
            Errand.touched_at < now - PICK_UP_AFTER).order_by(
            Errand.touched_at).all():
        if run_locks.holder(RUN_KEY.format(id=errand.id)):
            continue
        if errand.touched_at < now - GIVE_UP_AFTER:
            errand_id = errand.id
            try:
                _give_up(errand_id, errand.state)
            except Exception as e:  # noqa: BLE001 - the others go on
                db.session.rollback()
                logger.error("errand %s can't be ended: %s", errand_id,
                             describe_exception(e))
            continue
        errands.dispatch(errand)
        sent += 1
    return sent


def _give_up(errand_id, state):
    errand = errands.locked(errand_id, state)
    if errand is None:
        db.session.rollback()
    elif state == "writing":
        errand.state, errand.error = "failed", "interrupted"
        db.session.commit()
    elif errand.result_node_id is not None:
        db.session.rollback()
        _say(errand_id, "")
    elif errand.step == "rereading":
        db.session.rollback()       # the first result is still good
        _first_stands(errand_id, "broken")
    elif errand.step == "checking":
        db.session.rollback()
        try:
            _look_up(errand_id, look=False)
        except _End:                # its entry was deleted
            _gone(errands.locked(errand_id))
    else:
        errands.finish(errand, "failed", "interrupted")
