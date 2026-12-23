"""Errands (A.240; docs/ERRANDS.md): the work behind them.

``write_note`` asks the private half for the note while the person waits.
``go`` takes the errand one step further and queues the next: one request to
the provider, or looking the quoted sentences up, or Loore's own words. The
row says after every step where it stands, so a deploy or a killed worker
costs at most the request that was running: ``poll_errands`` finds what
nobody works on and sends it again. Before every request the permission and
the limits are asked anew."""
import logging
import time
from datetime import datetime, timedelta
from uuid import uuid4

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import APICostLog, Errand, User
from backend.utils import errand_private, errand_quotes, errands, run_locks
from backend.utils import errand_text as et
from backend.utils import web_requests as wr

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
# What one search or page adds to an OpenAI request, in tokens: for
# translating the money ceiling into a number of tool calls (documented as
# an estimate in docs/ERRANDS.md). In 16 test errands a page had 4,000 on
# average, a search 4,000 to 5,000.
TOKENS_PER_CALL = 6000

WHY = {
    "searches": "The searches and pages one errand may use are used up.",
    "minutes": "The time for this errand is used up.",
    "money": "What one errand may cost is used up.",
    "requests": "The number of steps for this errand is used up.",
    "broken": "The connection broke off.",
}


# How the one who goes says that it stops by itself (errand_go.txt). Then a
# page too many before it is no reason to give the person.
ENOUGH = "I have what I need"


class _End(Exception):
    """This errand can't go on; ``code`` of errands.FAILURES."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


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
            work(errand_id)
        return True
    finally:
        for lock in held:
            lock.release()


def _write_note(errand_id):
    errand = errands.locked(errand_id, "writing")
    if errand is None:
        db.session.rollback()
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
    # Dropped or deleted meanwhile: nothing is kept.
    errand = errands.locked(errand_id, "writing")
    if errand is not None:
        errand.write("note", note)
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
                may_go_on=lambda: _may_go_on(errand_id, "writing"))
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


def _one_more_try(errand_id, state, code="provider"):
    """Count this request before it is sent: one that never comes back (a
    killed worker) is counted too, and the third is not made; *code* says
    why the errand ends then."""
    errand = errands.locked(errand_id, state)
    if errand is None:
        db.session.rollback()
        raise _End("gone")
    if errand.tries >= TRIES:
        db.session.rollback()
        raise _End(code)
    errand.tries += 1
    errand.touched_at = datetime.utcnow()
    db.session.commit()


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
    step = {"searching": _search, "writing_up": _write_up,
            "checking": _look_up, "meaning": _add_meaning}[errand.step]
    try:
        _may_go_on(errand_id)
        step(errand_id)
    except _End as e:
        db.session.rollback()
        errand = errands.locked(errand_id)
        if errand is None:
            db.session.rollback()
        elif e.code == "gone":
            # The person deleted the entry or the account: no word about it.
            errand.state, errand.step, errand.work = "stopped", None, None
            errand.error, errand.finished_at = "gone", datetime.utcnow()
            db.session.commit()
        elif errand.result_node_id is not None:
            # The result is in the session already; only Loore's own words
            # are missing.
            errands.finish(errand, "back")
        else:
            errands.finish(errand, "failed", e.code)


def _config(name):
    return flask_app.config[name]


def _provider(model_id):
    return _config("SUPPORTED_MODELS")[model_id]["provider"]


def _work(errand):
    """The conversation with the provider, begun now if it wasn't yet. Its
    first message is the approved text and nothing else."""
    work = errand.read("work")
    if work:
        return work
    searches, pages = _allowed(errand.model_id)
    work = {"system": et.prompt(
        "go", today=et.today(), searches=searches, pages=pages,
        minutes=round(_config("ERRAND_MAX_MINUTES"))),
        "turns": [{"by": "us", "text": errand.read("note")["sent"]}],
        "sources": {}, "why": "",
        # The minutes count from here, not from a wait for a free place.
        "began": time.time()}
    row = errands.locked(errand.id)
    if row is None:
        raise _End("gone")
    row.write("work", work)
    row.touched_at = datetime.utcnow()
    db.session.commit()
    return work


def _request(errand_id, turns, system, *, minutes, writing=False,
             no_tools=False):
    """One request to the provider: counted before it goes, its steps shown
    while it runs, its cost written down whatever became of it. Returns the
    answer and the errand's row, locked; raises _End when the errand was
    stopped or deleted meanwhile."""
    errand = errands._query(errand_id).one()
    model_id, user_id = errand.model_id, errand.user_id
    searches, pages = _allowed(model_id)
    trail = errand.read("trail")
    counted = [errand.searches, errand.pages]

    def on_step(step):
        counted[step.kind == "page"] += 1
        trail.append({"kind": step.kind, "line": step.line[:300],
                      "words": step.words[:300], "url": step.url[:2000]})
        row = errands.locked(errand_id)
        if row is not None:
            row.write("trail", trail)
            row.searches, row.pages = counted
            row.touched_at = datetime.utcnow()
        db.session.commit()
        # While it writes up, a search is one too many. OpenAI counts the
        # searches and pages itself, together.
        return writing or (_provider(model_id) == "anthropic" and (
            counted[0] > searches or counted[1] > pages))

    def should_stop():
        try:
            state = errands._query(errand_id).with_entities(
                Errand.state).scalar()
            node_id = errands._query(errand_id).with_entities(
                Errand.node_id).scalar()
            return state != "away" or errands._alive(node_id) is None
        finally:
            db.session.rollback()   # no transaction stays open

    from backend.utils.api_keys import get_api_keys_for_usage
    # The chat key always: nothing of an errand is for training.
    keys = get_api_keys_for_usage(flask_app.config, "chat")
    _one_more_try(errand_id, "away")
    from backend.llm_providers import ProviderAccountError
    try:
        answer = wr.ask(
            model_id, system, turns, keys, user_id=user_id,
            searches=searches, pages=pages,
            page_tokens=_config("ERRAND_PAGE_TOKENS"), on_step=on_step,
            should_stop=should_stop, no_tools=no_tools,
            deadline=time.monotonic() + max(1, minutes) * 60)
    except wr.Declined:
        raise _End("declined") from None
    except ProviderAccountError:
        raise _End("provider") from None
    fields = wr.cost_fields(model_id, answer)
    if answer.started:
        db.session.add(APICostLog(
            user_id=user_id, model_id=model_id, request_type=REQUEST_TYPE,
            request_ref=f"errand:{errand_id}", **fields))
        db.session.commit()
    errand = errands.locked(errand_id)
    if errand is None:
        db.session.rollback()
        raise _End("gone")
    errand.requests += 1
    errand.cost_microdollars += fields["cost_microdollars"]
    errand.touched_at = datetime.utcnow()
    if answer.ended == "refused":
        raise _End("declined")
    if answer.ended == "stopped":
        # The state still says "away": the entry was deleted.
        raise _End("gone")
    return answer, errand, fields["cost_microdollars"]


def _allowed(model_id):
    """(searches, pages) as the request may use them. For OpenAI, which
    does everything in one request, the money ceiling is in them."""
    searches, pages = (_config("ERRAND_MAX_SEARCHES"),
                       _config("ERRAND_MAX_PAGES"))
    if _provider(model_id) == "openai":
        model = _config("SUPPORTED_MODELS")[model_id]
        price = model["input_price_per_mtok"]
        again = price * model.get("cached_input_multiplier", 1)
        spent, calls = 0, 0
        while calls < searches + pages:
            # What this call brings is written once (into the cache, a
            # quarter dearer), and all that came before is read again.
            spent += (TOKENS_PER_CALL * (1.25 * price + calls * again)
                      + wr.SEARCH_FEE_MICRODOLLARS)
            if spent > _config("ERRAND_MAX_USD") * 1_000_000 and calls:
                break
            calls += 1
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
        return _start_writing(errand_id, work,
                              "broken" if given_up else "minutes")
    answer, errand, cost = _request(errand_id, work["turns"], work["system"],
                                    minutes=left)
    work["sources"].update(answer.sources)
    if answer.ended == "broken":
        kept = wr.without_loose_end(answer.blocks)
        if not any("_tool_result" in b.get("type", "") for b in kept):
            # Nothing was found yet: the same request once more.
            db.session.commit()
            return
        work["turns"] += [{"by": "model", "blocks": kept},
                          {"by": "us", "text": "Go on from here."}]
    else:
        blocks = (answer.blocks if answer.ended == "paused"
                  else wr.without_loose_end(answer.blocks))
        if blocks:
            work["turns"].append({"by": "model", "blocks": blocks})
    errand.tries = 0
    result = et.read_result(answer.text) if answer.ended == "done" else None
    if result is not None:
        return _keep_result(errand, result, "")
    why = _limit(errand, answer, cost)
    if answer.ended in ("broken", "paused") and why is None:
        errand.write("work", work)
        db.session.commit()
        return
    if answer.ended == "paused":
        # Something else follows now, not the rest of this turn.
        work["turns"][-1]["blocks"] = wr.without_loose_end(answer.blocks)
    _writing(errand, work, why)
    db.session.commit()


def _limit(errand, answer, cost):
    """The limit that ends the search now, or None."""
    enough = answer.ended == "done" and ENOUGH in _said(answer)
    if answer.ended == "limit" or (answer.at_limit and not enough):
        return "searches"
    if answer.ended == "late":
        return "minutes"
    if errand.cost_microdollars + cost > _config("ERRAND_MAX_USD") * 1e6:
        return "money"
    if answer.ended in ("broken", "paused") and (
            errand.requests >= _config("ERRAND_MAX_REQUESTS")):
        return "requests"
    return None


def _start_writing(errand_id, work, why):
    errand = errands.locked(errand_id)
    if errand is None:
        raise _End("gone")
    _writing(errand, work, why)
    db.session.commit()


def _writing(errand, work, why):
    work["why"] = WHY.get(why, "")
    if len(work["turns"]) > 1 and work["turns"][-1]["by"] == "us":
        work["turns"].pop()     # "Go on from here."
    errand.write("work", work)
    errand.step, errand.tries = "writing_up", 0
    errand.touched_at = datetime.utcnow()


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
    answer, errand, _cost = _request(
        errand_id, turns, work["system"], minutes=WRITING_MINUTES,
        writing=True, no_tools=bool(work.get("no_tools")))
    if answer.ended == "broken":
        db.session.commit()
        return
    result = et.read_result(answer.text)
    if result is not None:
        return _keep_result(errand, result, work["why"])
    if work.get("no_tools"):
        raise _End("unreadable")
    work["no_tools"] = True
    errand.write("work", work)
    errand.tries = 0
    db.session.commit()


def _in_one_go(errand, work):
    """OpenAI: the searches and the result in one request, because what it
    read can't be sent along to a second one."""
    errand_id = errand.id
    if errand.tries >= TRIES:
        raise _End("provider")
    system = "\n\n".join((
        work["system"],
        "This is one single request: nobody will ask you for the result "
        "later. As soon as you have what you need, don't write the sentence "
        "\"I have what I need.\"; do what follows instead.",
        et.prompt("write", why="")))
    answer, errand, _cost = _request(
        errand_id, work["turns"], system,
        minutes=min(ONE_GO_MINUTES, 2 * _config("ERRAND_MAX_MINUTES")))
    work["sources"].update(answer.sources)
    if answer.ended == "broken":
        # Nothing of it can be carried on: the whole once more.
        errand.trail = None
        errand.searches = errand.pages = 0
        db.session.commit()
        return
    if answer.ended in ("late", "limit"):
        raise _End("late")
    why = WHY["searches"] if (
        answer.searches + answer.pages >= sum(_allowed(errand.model_id))
        ) else ""
    result = et.read_result(answer.text)
    if result is not None:
        return _keep_result(errand, result, why)
    said = _said(answer)
    if not said:
        raise _End("unreadable")
    # It said something else: asked for the data, without tools.
    work["turns"].append({"by": "model", "blocks": answer.blocks})
    work["no_tools"] = True
    _writing(errand, work, "searches" if why else "")
    db.session.commit()


def _keep_result(errand, result, why):
    """The result stands: the conversation with the provider is deleted."""
    errand.write("result", {**result, "why": why})
    errand.step, errand.work, errand.tries = "checking", None, 0
    errand.touched_at = datetime.utcnow()
    db.session.commit()


# ── Back ────────────────────────────────────────────────────────────────

def _look_up(errand_id):
    """Look every quoted sentence up in its page, then put the result into
    the session."""
    result = errands._query(errand_id).one().read("result")
    db.session.rollback()       # no transaction while pages are opened
    result["findings"] = errand_quotes.look_up(result["findings"])
    errand = errands.locked(errand_id)
    if errand is None:
        raise _End("gone")
    errand.write("result", result)
    if errand.result_node_id is None:
        user = db.session.get(User, errand.user_id)
        node = errands.place(errand, user, et.result_entry(result),
                             errands.RESULT_ENTRY)
        if node is None:
            raise _End("gone")
        errand.result_node_id = node.id
    errand.step, errand.tries = "meaning", 0
    errand.touched_at = datetime.utcnow()
    db.session.commit()


def _add_meaning(errand_id):
    """Loore's own words about the result, from the half that knows the
    person. Without them the result stands alone."""
    errand = errands._query(errand_id).one()
    user = db.session.get(User, errand.user_id)
    result, note = errand.read("result"), errand.read("note")
    if errands._alive(errand.result_node_id) is None:
        raise _End("gone")
    last = et.prompt("meaning", today=et.today(user), note=note["sent"],
                     result=et.result_for_model(result))
    _one_more_try(errand_id, "away")
    try:
        answer = errand_private.ask(
            errand, user, last, errand_private.MEANING_REQUEST,
            may_go_on=lambda: _may_go_on(errand_id), web_input=True)
    except errand_private.NoAnswer as e:
        if e.code == "provider":
            return      # once more, then the result stays alone
        raise _End(e.code) from None
    words = et.loores_words(answer)
    errand = errands.locked(errand_id)
    if errand is None:
        raise _End("gone")
    if words and errand.meaning_node_id is None:
        node = errands.place(errand, user, words, errands.MEANING_ENTRY)
        errand.meaning_node_id = node.id if node is not None else None
    errands.finish(errand, "back")


# ── What nobody works on ────────────────────────────────────────────────

@celery.task(name="backend.tasks.errands.poll_errands")
def poll_errands():
    with flask_app.app_context():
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
            _give_up(errand.id, errand.state)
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
        errands.finish(errand, "back")
    else:
        errands.finish(errand, "failed", "interrupted")
