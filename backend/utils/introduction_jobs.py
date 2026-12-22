"""Introductions on the server (INTRODUCTIONS_V1; docs/INTRODUCTIONS.md):
who may use them, the three background jobs, what is stored, and the page
the other person sees.

utils/introductions.py holds the requests and what is accepted from their
answers and knows no database; utils/public_people.py holds the pool.
This module joins them:

* The gate (``introductions_available``) and why an account that is
  inside it gets no AI step now (``refusal``).
* ``start_*`` / ``run_*``: the lines' draft, the search and the first
  message's draft. ``start_*`` runs in the web request, takes a row lock
  and queues the task (tasks/introductions.py); ``run_*`` is the task's
  work. A job without a sign of life for too long has lost its worker (a
  deploy kills it): it is shown as failed when it is next read, and can
  be started again.
* Every request runs on the account's own chat model
  (first_reflection.drafting_model: never another provider's) or on the
  small model of the same provider, with the key that does not train, and
  is logged on the account's costs (``Calls``).

What a request reads: only ``run_lines`` reads the profile and the
intentions, as a reply does (the AI-readable versions). The search and
the message read the lines and the other person's public posts.
"""
import logging
import random
import secrets
import threading
from datetime import datetime, timedelta

from flask import current_app

from backend.extensions import db
from backend.models import (
    APICostLog, Introduction, IntroductionLines, IntroductionSearch,
    PublicPerson, User,
)
from backend.utils import intention_matching as matching
from backend.utils import introductions as pipeline
from backend.utils import public_people as pool
from backend.utils.timefmt import iso_utc

log = logging.getLogger(__name__)

# ── INTRODUCED NUMBERS (heuristics, 2026-12-22) ─────────────────────────
# The lines' and the message's draft: one or two requests, done within a
# minute or two. Without a result this long after they were asked for,
# they have failed.
DRAFT_TIMEOUT = timedelta(minutes=15)
# A whole search takes several minutes. It gives a sign of life after
# every group of people read or written for; the longest step between two
# is the first: one request of the account's model and one of the small
# model, each with its retry.
SEARCH_TIMEOUT = timedelta(minutes=20)
# A search that waits for a free worker (the background queue also runs
# profile builds and imports).
SEARCH_QUEUED_TIMEOUT = timedelta(hours=2)
# The pipeline's caps are the size of the answer. A model that thinks or
# reasons first spends from the same cap (llm_providers.
# DEFAULT_MAX_OUTPUT_TOKENS, which stays the ceiling), so it gets room for
# that on top; the small model runs at its lowest effort.
THINKING_ROOM = 16_000
SMALL_THINKING_ROOM = 4_000
# Random bytes in a page's link: 24, which token_urlsafe writes as 32
# characters (192 bits).
TOKEN_BYTES = 24
MAX_TOKEN_CHARS = 64
MAX_MESSAGE_CHARS = 2000
MAX_NOTE_CHARS = 500
# The sender's name on a page.
MAX_NAME_CHARS = 80

# The small model of each provider. Another provider's is never used in
# its place.
SMALL_MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5.5"}

# The cost rows on the account.
COST_LINES = "introduction_lines"
COST_SEARCH = "introduction_search"
COST_MESSAGE = "introduction_message"

ACTIVE = ("queued", "reading", "writing", "choosing")
# The states a user can set. "left_out" is public_people.exclude's.
STATES = ("new", "written", "set_aside")
REASONS = ("not_me", "not_them", "know_them", "too_general")
ANSWERS = ("yes", "no", "leave_out")

# ── Sentences ───────────────────────────────────────────────────────────
AI_OFF = ("AI usage is off for this account, so Loore cannot look for "
          "people. You can turn it on in your account settings.")
NO_MODEL = ("Your model's provider is not available here now, and Loore "
            "never switches it for you. Please try again later.")
NOTHING_TO_READ = ("Loore has no profile or intentions of yours it may "
                   "read yet. You can write the lines yourself.")
LINES_FAILED = "The lines could not be written. Please try again."
SEARCH_FAILED = "The search did not finish. Please start it again."
MESSAGE_FAILED = "The message could not be written. Please try again."
PROVIDER_CHANGED = ("You changed the provider of your model meanwhile, so "
                    "Loore stopped here. Please start it again.")
NOT_AVAILABLE = "Introductions are not available for this account now."
NOT_QUEUED = "This could not be started. Please try again."
RUNNING = "A search is already running."
TOO_SOON = "The next search is not open yet."
NO_LINES = "There is no line to search with. Turn on or write at least one."
LINES_BEING_WRITTEN = "Your lines are still being written."
EMPTY_POOL = "There is nobody new to read right now."
OWN_PAGE = ("This is your own page. The answer is for the person you wrote "
            "to.")
ANSWERED = "This was answered already."
LEFT_OUT = ("This person asked to be left out of Loore's introductions, so "
            "no message or page can be made for them.")
POSTS_GONE = ("The posts this introduction rests on are no longer public, "
              "so it cannot be used any more.")
POSTS_UNCHECKED = ("Loore could not check now whether the posts are still "
                   "public. Please try again in a few minutes.")


class IntroductionError(Exception):
    """A refused request: a plain sentence, an HTTP status and a code."""

    def __init__(self, message, status=409, code="introductions_refused"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class Gone(Exception):
    """The job's row is no longer its own (failed as stale, replaced, or
    hidden by a deletion): nothing more is saved."""


def _now():
    return datetime.utcnow()


def after_new_export():
    """The archive's refresh brought in a new export: the pool forgets the
    posts that are gone, so that no search reads them. Nothing while the
    switch is off. Never raises: the refresh goes on, and every search
    looks up its own posts before it shows them."""
    if not introductions_on():
        return None
    try:
        gone = pool.refresh_pool()
    except Exception as e:  # noqa: BLE001 - the refresh goes on
        log.warning("Introductions: the pool was not checked against the "
                    "new export (%s)", type(e).__name__)
        db.session.rollback()
        return None
    log.info("Introductions: %s facts dropped with the new export", gone)
    return gone


# ── Who may use it ──────────────────────────────────────────────────────

def introductions_on(config=None):
    """The INTRODUCTIONS_V1 switch."""
    config = config if config is not None else current_app.config
    return bool(config.get("INTRODUCTIONS_V1", False))


PAGE_PREFIX = "/api/introductions/page/"


def open_page(path):
    """The page of the person written to is public: also for somebody who
    is signed in and waits for approval, has no subscription or has not
    started their free period (the app's gates ask this)."""
    return path.startswith(PAGE_PREFIX) and introductions_on()


def introductions_available(user, config=None):
    """Whether the feature exists for *user*: the switch is on and they
    are an admin, on the list, or it is on for everyone."""
    config = config if config is not None else current_app.config
    if user is None or not introductions_on(config):
        return False
    return bool(getattr(user, "is_admin", False) is True
                or config.get("INTRODUCTIONS_FOR_ALL", False)
                or user.id in (config.get("INTRODUCTIONS_USER_IDS") or ()))


def introductions_user_fields(user):
    """The current-user payload's field. No key at all while the switch
    is off."""
    if not introductions_on():
        return {}
    if not introductions_available(user):
        return {"introductions_available": False}
    # The switch at the top of the Intentions page, also in Settings.
    return {"introductions_available": True,
            "intention_matching": matching.takes_part(user)}


def own_model(user):
    """The model of the account (first_reflection.drafting_model: the
    saved one or its provider's, never another provider's)."""
    from backend.utils.first_reflection import (
        FirstMessageError, drafting_model)
    try:
        return drafting_model(user)
    except FirstMessageError:
        raise IntroductionError(NO_MODEL, 409, "no_model")


def small_model(model_id):
    """The small model of *model_id*'s provider, checked at every use:
    active, that provider's, and with a key here."""
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_nodes import is_active_model
    models = current_app.config["SUPPORTED_MODELS"]
    provider = models[model_id]["provider"]
    small = SMALL_MODELS.get(provider)
    keys = get_api_keys_for_usage(current_app.config, "chat")
    if (not small or not is_active_model(small)
            or models[small]["provider"] != provider
            or not keys.get(provider)):
        raise IntroductionError(NO_MODEL, 409, "no_model")
    return small


def refusal(user):
    """(code, sentence) when no AI step may run for *user* now, else
    None: AI usage off, no subscription (payments on), the spending limit
    reached, or no model of their provider."""
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import spend_cap_payload, user_is_capped
    from backend.utils.subscriptions import (
        ai_replies_allowed, subscription_required_message)
    if not account_allows_ai(user):
        return "ai_off", AI_OFF
    if not ai_replies_allowed(user):
        return "no_subscription", subscription_required_message(user, "ai")
    if user_is_capped(user):
        return "capped", spend_cap_payload(user)["message"]
    try:
        small_model(own_model(user))
    except IntroductionError as e:
        return e.code, e.message
    return None


def looking_refusal(user):
    """``refusal`` for the steps that look for people (the lines and the
    search): also when the person does not take part (intention_matching).
    The first message of an introduction they act on asks ``refusal``."""
    why = refusal(user)
    if why is None and not matching.takes_part(user):
        return matching.OFF_CODE, matching.OFF
    return why


def own_provider(user):
    """The provider of ``own_model``, or None: none is available here, or
    the feature is off."""
    if not introductions_on():
        return None
    try:
        return current_app.config["SUPPORTED_MODELS"][
            own_model(user)]["provider"]
    except IntroductionError:
        return None


def _still_allowed(user_id, looking, model_id):
    """The account and what its person can change while a job of theirs
    runs, read as it is now: AI usage, their model's provider, and with
    *looking* whether they take part. Raises IntroductionError. (The
    subscription and the spending limit are asked where a job starts, and
    before the costly part of a search.)"""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import account_allows_ai
    user = db.session.get(User, user_id, populate_existing=True)
    if (user is None or account_on_hold(user_id)
            or not introductions_available(user)):
        raise IntroductionError(NOT_AVAILABLE)
    if not account_allows_ai(user):
        raise IntroductionError(AI_OFF, 409, "ai_off")
    if looking and not matching.takes_part(user):
        raise IntroductionError(matching.OFF, 409, matching.OFF_CODE)
    if own_provider(user) != current_app.config["SUPPORTED_MODELS"][
            model_id]["provider"]:
        raise IntroductionError(PROVIDER_CHANGED)
    return user


def _allowed_to_store(user_id, looking, model_id):
    """``_still_allowed`` for a job that is about to save its result. The
    account's row stays locked until the commit, so that a change of
    these settings is either seen here or comes after the result. (With
    key_share: a row that is saved for the account checks that the
    account exists, which a full lock would make wait.)"""
    db.session.query(User.id).filter(User.id == user_id) \
        .with_for_update(key_share=True).first()
    return _still_allowed(user_id, looking, model_id)


# ── The requests ────────────────────────────────────────────────────────

def _call_model(model_id, messages, api_keys, **options):
    """One request (stubbed in tests)."""
    from backend.llm_providers import LLMProvider
    return LLMProvider.get_completion(model_id, messages, api_keys,
                                      one_shot=True, **options)


class Calls:
    """The pipeline's ``complete`` for one job of *user*. It runs in the
    pipeline's worker threads, each with an app context of its own: what a
    request cost is collected here, and the job's own thread writes it
    (``log_costs``).

    Right before every single request the database is asked whether the
    job may go on (``_ask``): *own_row* raises Gone when its row is no
    longer its own, and ``_still_allowed`` has the person's settings.
    Either ends the job: nothing more is sent, and nothing saved.

    A request that fails, is declined or is cut off reads as an answer
    that cannot be read (AnswerUnreadable): the pipeline then tries again
    or goes on without that group. After ``stop()`` no further request is
    sent."""

    def __init__(self, user, request_type, ref, own_row, looking=False):
        from backend.utils.api_keys import get_api_keys_for_usage
        self.app = current_app._get_current_object()
        self.user_id = user.id
        self.model = own_model(user)
        self.small = small_model(self.model)
        self.keys = get_api_keys_for_usage(current_app.config, "chat")
        self.effort = (current_app.config["SUPPORTED_MODELS"][self.small]
                       .get("lowest_effort"))
        self.request_type, self.ref = request_type, ref
        self.own_row, self.looking = own_row, looking
        self._lock, self._costs = threading.Lock(), []
        self._stopped = threading.Event()
        # Held while the database is used during the requests: the threads
        # take one connection between them, and not while the job's own
        # thread writes.
        self.database = threading.Lock()

    def stop(self):
        self._stopped.set()

    def _ask(self):
        with self.database, self.app.app_context():
            if self._stopped.is_set():
                raise pipeline.AnswerUnreadable("stopped")
            try:
                self.own_row()
                _still_allowed(self.user_id, self.looking, self.model)
            except Exception:
                # Also when the database cannot say.
                self.stop()
                raise

    def allowed_to_store(self):
        """Before the job locks its own row to save the result."""
        _allowed_to_store(self.user_id, self.looking, self.model)

    def __call__(self, messages, schema, name, max_tokens, small):
        from backend.utils import soft_limit
        from backend.utils.cost import llm_cost_log_fields
        self._ask()
        model_id = self.small if small else self.model
        options = {"output_schema": schema, "output_schema_name": name,
                   "user_id": self.user_id,
                   "max_tokens": max_tokens + (
                       SMALL_THINKING_ROOM if small else THINKING_ROOM)}
        if small and self.effort:
            options["effort"] = self.effort
        with self.app.app_context():
            try:
                resp = _call_model(model_id, messages, self.keys, **options)
            except Exception as e:  # noqa: BLE001 - the pipeline goes on
                soft_limit.reraise(e)
                log.warning("Introductions for user %s: a request failed "
                            "(%s)", self.user_id, type(e).__name__)
                raise pipeline.AnswerUnreadable("the request failed")
            fields = llm_cost_log_fields(model_id, resp)
        with self._lock:
            self._costs.append((model_id, fields))
        if resp.get("refused") or resp.get("truncated"):
            raise pipeline.AnswerUnreadable("declined or cut off")
        return resp.get("content")

    def log_costs(self):
        """Write the collected cost rows. Only in the job's own thread;
        commits."""
        with self._lock:
            costs, self._costs = self._costs, []
        for model_id, fields in costs:
            db.session.add(APICostLog(
                user_id=self.user_id, model_id=model_id,
                request_type=self.request_type, request_ref=self.ref,
                **fields))
        if costs:
            db.session.commit()


def _twice(ask):
    """*ask*() again when its one answer could not be read: a search has
    read everyone by the time it chooses."""
    try:
        return ask()
    except pipeline.AnswerUnreadable:
        return ask()


def _queued(name, *args):
    """Queue the task *name* of tasks/introductions.py. False when the
    queue cannot be reached."""
    try:
        from backend.tasks import introductions as tasks
        getattr(tasks, name).delay(*args)
        return True
    except Exception:  # noqa: BLE001 - the person is told
        log.exception("Introductions: %s was not queued", name)
        return False


def _lock_user(user):
    """One start at a time per account: the account's row, locked until
    the next commit. The commit here makes what is read after the lock
    fresh, not what this request read before it."""
    db.session.commit()
    db.session.query(User.id).filter(User.id == user.id) \
        .with_for_update().one()


def _refuse(user, looking=False):
    why = looking_refusal(user) if looking else refusal(user)
    if why is not None:
        raise IntroductionError(why[1], 402 if why[0] in (
            "no_subscription", "capped") else 409, why[0])


def _user_for_job(user_id, looking=False):
    """The account, right before a job reads anything or spends: the gate
    and every refusal again (``looking``: looking_refusal's). Raises
    IntroductionError."""
    from backend.utils.hidden_rows import account_on_hold
    user = db.session.get(User, user_id, populate_existing=True)
    if (user is None or account_on_hold(user_id)
            or not introductions_available(user)):
        raise IntroductionError(NOT_AVAILABLE)
    _refuse(user, looking)
    return user


# ── The lines ───────────────────────────────────────────────────────────

def lines_of(user_id):
    """The account's lines row, or None; a draft whose worker is gone is
    failed first."""
    row = IntroductionLines.query.filter_by(user_id=user_id).first()
    if (row is not None and row.state == "drafting"
            and _now() - (row.started_at or row.created_at) > DRAFT_TIMEOUT):
        row.state, row.error = "failed", LINES_FAILED
        db.session.commit()
    return row


def lines_json(row):
    if row is None:
        return {"state": "none", "error": None, "lines": []}
    return {"state": row.state, "error": row.error, "lines": row.get_lines()}


def _own_lines_row(user):
    """The row to write to, made when there is none. The caller holds the
    account's lock."""
    from backend.utils.hidden_rows import drop_hidden_introduction_lines
    row = lines_of(user.id)
    if row is None:
        drop_hidden_introduction_lines(user.id)
        row = IntroductionLines(user_id=user.id, state="ready")
        db.session.add(row)
    return row


def start_lines(user):
    """Ask for a draft of *user*'s lines, in the background. The lines
    they have stay until the new ones are there. A draft already under
    way is the answer to a second press."""
    _refuse(user, looking=True)
    lines_of(user.id)   # fails a lost draft, before the lock
    _lock_user(user)
    row = _own_lines_row(user)
    if row.state == "drafting":
        db.session.rollback()
        return lines_of(user.id)
    row.state, row.error, row.started_at = "drafting", None, _now()
    db.session.commit()
    if not _queued("draft_lines", row.id, row.started_at.isoformat()):
        row.state, row.error = "failed", NOT_QUEUED
        db.session.commit()
    return row


def save_lines(user, lines):
    """The person's own list. It wins over a draft still being written."""
    _lock_user(user)
    row = _own_lines_row(user)
    row.set_lines(lines)
    row.state, row.error, row.updated_at = "ready", None, _now()
    db.session.commit()
    return row


def _lines_run(row_id, run):
    """The row while it still waits for the draft asked for at *run*."""
    row = (IntroductionLines.query.filter_by(id=row_id)
           .populate_existing().with_for_update().first())
    if (row is None or row.state != "drafting" or row.started_at is None
            or row.started_at.isoformat() != run):
        db.session.rollback()
        raise Gone()
    return row


def fail_lines(row_id, run, sentence=LINES_FAILED):
    """Also after an error nobody foresaw (the task)."""
    try:
        row = _lines_run(row_id, run)
    except Gone:
        return
    row.state, row.error = "failed", sentence
    db.session.commit()


def run_lines(row_id, run):
    """The task's work: the one job that reads the profile and the
    intentions. Returns a short status."""
    from backend.utils import first_reflection as fr
    from backend.utils.hidden_rows import read_before_deletion
    user_id = _lines_run(row_id, run).user_id
    db.session.commit()
    read_at = _now()

    def ask():
        # The whole profile: only the person reads what comes of it. Read
        # for each request: either may be set to None between two.
        profile, intentions = fr._profile_text(user_id), \
            fr._intentions_text(user_id)
        if not profile.strip() and not intentions.strip():
            raise IntroductionError(NOTHING_TO_READ)
        db.session.commit()
        return pipeline.draft_lines(profile, intentions, calls)

    try:
        user = _user_for_job(user_id, looking=True)
        calls = Calls(user, COST_LINES, f"introduction_lines:{row_id}",
                      lambda: _lines_run(row_id, run), looking=True)
        try:
            lines = _twice(ask)
        finally:
            calls.log_costs()
        calls.allowed_to_store()
    except (IntroductionError, pipeline.AnswerUnreadable) as e:
        db.session.rollback()
        fail_lines(row_id, run, getattr(e, "message", LINES_FAILED))
        return "failed"
    row = _lines_run(row_id, run)
    if read_before_deletion(user_id, read_at):
        raise Gone()
    row.set_lines(lines)
    row.state, row.error, row.updated_at = "ready", None, _now()
    db.session.commit()
    return "done"


# ── The search ──────────────────────────────────────────────────────────

def _settle(search):
    """Fail *search* when its worker is gone. Returns it."""
    if search is not None and search.state in ACTIVE:
        limit = (SEARCH_QUEUED_TIMEOUT if search.state == "queued"
                 else SEARCH_TIMEOUT)
        if _now() - search.heartbeat_at > limit:
            _fail_search(search, SEARCH_FAILED)
    return search


def _fail_search(search, sentence):
    search.state, search.error = "failed", sentence[:500]
    search.finished_at = _now()
    search.set_lines(None)
    db.session.commit()


def latest_search(user_id):
    return _settle(IntroductionSearch.query.filter_by(user_id=user_id)
                   .order_by(IntroductionSearch.id.desc()).first())


def search_json(search):
    if search is None:
        return None
    return {
        "id": search.id, "state": search.state,
        "people_total": search.people_total,
        "people_read": search.people_read,
        "written_total": search.written_total, "written": search.written,
        "found": search.found, "error": search.error,
        "started_at": iso_utc(search.started_at),
        "finished_at": iso_utc(search.finished_at),
    }


def next_search_at(user):
    """When *user* may search again, or None: now. Counted from the start
    of the last search that ended with an answer; one that failed does
    not count, and one that found nobody does. No limit for admins."""
    days = current_app.config.get("INTRODUCTIONS_DAYS_BETWEEN", 7)
    if user.is_admin or not days:
        return None
    last = (IntroductionSearch.query.filter_by(user_id=user.id, state="done")
            .order_by(IntroductionSearch.started_at.desc()).first())
    if last is None:
        return None
    at = last.started_at + timedelta(days=days)
    return at if at > _now() else None


def people_for(user):
    """The query of the people a search of *user*'s reads: the pool
    without themselves, without anyone who was shown to them before, and
    without whoever has an account here and does not take part.
    Themselves: by the X account, and by the handle the account was
    pre-filled from, which is all Loore knows of whoever signs in by
    email."""
    from backend.utils.own_tweets import verified_x_account
    from backend.utils.referrals import normalise_handle
    shown = db.session.query(Introduction.public_person_id).filter(
        Introduction.user_id == user.id)
    query = pool.pool_query().filter(
        ~PublicPerson.id.in_([i for (i,) in shown]), db.not_(matching.away()))
    own = {str(user.twitter_id)} if user.twitter_id else set()
    account = verified_x_account(user)
    if account is not None:
        own.add(account["x_id"])
    if own:
        query = query.filter(db.not_(db.and_(
            PublicPerson.source == pool.SOURCE_COMMUNITY_ARCHIVE,
            PublicPerson.account_id.in_(own))))
    handle = normalise_handle(user.prefilled_handle)
    if handle:
        query = query.filter(db.func.lower(PublicPerson.handle) != handle)
    return query


def search_blocked(user, lines_row, search):
    """(code, sentence) while no search can start, else None. The
    refusals of ``refusal`` are asked apart."""
    if search is not None and search.state in ACTIVE:
        return "running", RUNNING
    if next_search_at(user) is not None:
        return "too_soon", TOO_SOON
    if lines_row is not None and lines_row.state == "drafting":
        return "lines_drafting", LINES_BEING_WRITTEN
    if not _lines_on(lines_row):
        return "no_lines", NO_LINES
    if people_for(user).count() == 0:
        return "empty_pool", EMPTY_POOL
    return None


def _lines_on(row):
    return [x for x in (row.get_lines() if row is not None else [])
            if x["on"]]


def start_search(user):
    """Start a search, in the background. IntroductionError when one runs
    or none can start now."""
    _refuse(user, looking=True)
    lines_of(user.id)   # fail a lost draft or search, before the lock
    latest_search(user.id)
    _lock_user(user)
    if not matching.takes_part(user):
        # Turned off meanwhile. From here to the commit it cannot be: the
        # switch is on the account's row, which is locked.
        db.session.rollback()
        raise IntroductionError(matching.OFF, 409, matching.OFF_CODE)
    row = lines_of(user.id)
    blocked = search_blocked(user, row, latest_search(user.id))
    if blocked is not None:
        raise IntroductionError(blocked[1], 409, blocked[0])
    now = _now()
    search = IntroductionSearch(
        user_id=user.id, state="queued", started_at=now, heartbeat_at=now,
        people_total=people_for(user).count())
    search.set_lines(_lines_on(row))
    db.session.add(search)
    db.session.commit()
    if not _queued("run_search", search.id):
        _fail_search(search, NOT_QUEUED)
    return search


def _search_run(search_id, states=ACTIVE):
    """The search while it is still this job's."""
    search = (IntroductionSearch.query.filter_by(id=search_id)
              .populate_existing().with_for_update().first())
    if search is None or search.state not in states:
        db.session.rollback()
        raise Gone()
    return search


def _check_export(people):
    """Look one post up before anything is spent: the search ends with
    looking up the posts of the chosen, and without that nothing of it
    can be shown."""
    try:
        pool.posts_held([people[0]["facts"][0]["tweet_id"]])
    except Exception as e:  # noqa: BLE001 - whatever is wrong with it
        log.warning("The archive's export cannot be read (%s)",
                    type(e).__name__)
        raise IntroductionError(POSTS_UNCHECKED)


def run_search(search_id, rng=None):
    """The task's work. The rows' progress is committed after every group
    of people. Returns a short status."""
    rng = rng or random.Random()
    search = _search_run(search_id, ("queued",))
    search.state, search.heartbeat_at = "reading", _now()
    user_id = search.user_id
    lines = search.get_lines()
    db.session.commit()
    calls = None

    def progress(**counts):
        """In the job's own thread: the costs so far, then the search's
        row, unless it is no longer this job's."""
        with calls.database:
            calls.log_costs()
            try:
                row = _search_run(search_id)
            except Gone:
                # The groups that wait for a thread are not sent any more.
                calls.stop()
                raise
            for name, value in counts.items():
                setattr(row, name, getattr(row, name) + value
                        if name in ("people_read", "written") else value)
            row.heartbeat_at = _now()
            db.session.commit()

    try:
        user = _user_for_job(user_id, looking=True)
        calls = Calls(user, COST_SEARCH, f"introduction_search:{search_id}",
                      lambda: _search_run(search_id), looking=True)
        people = [{"id": p.id, "facts": p.facts}
                  for p in people_for(user).order_by(PublicPerson.id)]
        if not people:
            raise IntroductionError(EMPTY_POOL)
        _check_export(people)
        # In a new order each time: among equal ones the first is taken.
        rng.shuffle(people)
        progress(people_total=len(people))
        found = pipeline.sweep(
            lines, people, calls,
            on_progress=lambda n: progress(people_read=n))
        chosen = pipeline.shortlist(found, rng)
        progress(state="writing", written_total=len(chosen))
        # The costly part is ahead: is it still allowed?
        _user_for_job(user_id, looking=True)
        db.session.commit()
        written = pipeline.write(
            lines, people, found, chosen, calls,
            on_progress=lambda n: progress(written=n))
        progress(state="choosing")
        picks = _twice(lambda: pipeline.choose(lines, written, calls))
        calls.log_costs()
        _store(search_id, lines, people, picks, calls)
        return "done"
    except Gone:
        calls.log_costs()
        raise
    except (IntroductionError, pipeline.AnswerUnreadable) as e:
        db.session.rollback()
        if calls is not None:
            calls.log_costs()
        fail_search(search_id, getattr(e, "message", SEARCH_FAILED))
        return "failed"
    except Exception:
        # The task says it failed; what was spent is logged all the same.
        db.session.rollback()
        if calls is not None:
            calls.stop()
            calls.log_costs()
        raise


def end_jobs(user, sentence, messages=True):
    """End what is under way for *user*: their search, the draft of their
    lines and, with *messages*, the drafts of their first messages. Each
    job finds its row no longer its own (``Gone``), sends nothing more
    and saves nothing. A search ended like this does not count as
    theirs. Commits."""
    search = latest_search(user.id)
    if search is not None and search.state in ACTIVE:
        fail_search(search.id, sentence)
    row = lines_of(user.id)
    if row is not None and row.state == "drafting":
        fail_lines(row.id, row.started_at.isoformat(), sentence)
    if messages:
        for i, at in db.session.query(
                Introduction.id, Introduction.message_started_at).filter_by(
                user_id=user.id, message_state="drafting").all():
            fail_message(i, at.isoformat(), sentence)


def fail_search(search_id, sentence=SEARCH_FAILED):
    """Also after an error nobody foresaw (the task)."""
    try:
        _fail_search(_search_run(search_id), sentence)
    except Gone:
        pass


def _store(search_id, lines, people, picks, calls):
    """The chosen introductions, each with the posts that are still
    public. One without any is left out, and so is one with a person who
    has stopped taking part while the search ran; nobody takes its place.
    A post counts only while the pool has its fact: a new export or an
    import during the search may have dropped it already, and then the
    lookup here does not ask about it. Raises IntroductionError when the
    user's own settings no longer allow the search."""
    chosen = {people[p["person"]]["id"] for p in picks}
    # Locked, so that a person who asks to be left out meanwhile
    # (public_people.exclude) finds these introductions too.
    rows = {r.id: r for r in pool.pool_query().filter(
        PublicPerson.id.in_(chosen)).order_by(PublicPerson.id)
        .populate_existing().with_for_update(key_share=True)
    } if chosen else {}
    current = {f["tweet_id"] for r in rows.values() for f in r.facts}
    gone, export_id = pool.drop_gone_facts(list(rows.values()))
    current -= gone
    # The lookup above takes a while: from here on it is quick.
    calls.allowed_to_store()
    search = _search_run(search_id)
    away = {i for (i,) in db.session.query(PublicPerson.id).filter(
        PublicPerson.id.in_(list(rows)), matching.away())}
    kept = 0
    for pick in picks:
        entry = people[pick["person"]]
        facts = [entry["facts"][n - 1] for n in pick["facts"]]
        posts = [{"tweet_id": f["tweet_id"], "text": f["quote"],
                  "date": f["date"]} for f in facts
                 if f["tweet_id"] in current]
        # A person left out while the search ran is not in the pool now.
        if not posts or entry["id"] not in rows or entry["id"] in away:
            continue
        kept += 1
        line = lines[pick["line"] - 1]
        introduction = Introduction(
            user_id=search.user_id, search_id=search.id,
            public_person_id=entry["id"], position=kept, state="new",
            posts_export_id=export_id)
        introduction.set_json("content", {
            **{k: pick[k] for k in pipeline.TEXT_FIELDS},
            "line": {"text": line["text"], "from": line["from"]},
            "posts": posts})
        db.session.add(introduction)
    search.state, search.found = "done", kept
    search.finished_at = search.heartbeat_at = _now()
    search.set_lines(None)
    db.session.commit()


# ── One introduction ────────────────────────────────────────────────────

def _left_out(row):
    """The person asked to be left out: nothing of the introduction may be
    used or shown, whatever is still in the row."""
    return row.state == "left_out" or row.content is None


def own_introduction(user, introduction_id, lock=False):
    """*user*'s introduction, to change it. IntroductionError when there
    is none, or when the person asked to be left out: nothing is left of
    it."""
    query = Introduction.query.filter_by(id=introduction_id,
                                         user_id=user.id)
    if lock:
        query = query.populate_existing().with_for_update(of=Introduction)
    row = query.first()
    if row is None:
        raise IntroductionError("Not found", 404, "not_found")
    if _left_out(row):
        raise IntroductionError(LEFT_OUT, 409, "left_out")
    return row


def _message_stale(row):
    return (row.message_state == "drafting"
            and _now() - (row.message_started_at or row.created_at)
            > DRAFT_TIMEOUT)


def settle_messages(user):
    """Fail the drafts of *user*'s whose worker is gone. One statement on
    the rows as they are now: the person may be asking to be left out."""
    if Introduction.query.filter(
            Introduction.user_id == user.id,
            Introduction.message_state == "drafting",
            db.func.coalesce(Introduction.message_started_at,
                             Introduction.created_at)
            < _now() - DRAFT_TIMEOUT).update(
                {"message_state": "failed", "message_error": MESSAGE_FAILED},
                synchronize_session=False):
        db.session.commit()


def _usable(row):
    """The introduction's texts while something may still be made from
    them: a post it rests on is still public. Looked up again only when the archive has a newer
    export than the last time. A post that is gone leaves the
    introduction; without any left it is removed, unless the user wrote
    to the person already. Raises IntroductionError. The caller holds the
    row's lock and commits."""
    content = row.get_json("content")
    try:
        export_id = pool.current_export_id()
        if export_id is not None and export_id != row.posts_export_id:
            held, export_id = pool.posts_held(
                [p["tweet_id"] for p in content["posts"]])
            if held is not None:
                posts = [p for p in content["posts"]
                         if p["tweet_id"] in held]
                if len(posts) < len(content["posts"]):
                    content["posts"] = posts
                    row.set_json("content", content)
                row.posts_export_id = export_id
    except Exception as e:  # noqa: BLE001 - not checked is not public
        log.warning("Introduction %s: its posts could not be looked up "
                    "(%s)", row.id, type(e).__name__)
        db.session.rollback()
        raise IntroductionError(POSTS_UNCHECKED, 503, "posts_unchecked")
    if not content["posts"]:
        if row.state == "written":
            take_page_down(row)
        else:
            db.session.delete(row)
        db.session.commit()
        raise IntroductionError(POSTS_GONE, 409, "posts_gone")
    return content


def set_state(row, state, reason=None, note=None):
    """The user's own mark on an introduction. The reason and the note
    belong to "set_aside". The caller commits."""
    row.state, row.state_at = state, _now()
    aside = state == "set_aside"
    row.reason = reason if aside else None
    row.set_text("note", note if aside else None)


def save_message(row, message, for_them):
    """The two texts, drafted or the user's own; the user's win over a
    draft still being written. The caller commits."""
    row.set_json("message", {"message": message, "for_them": for_them})
    row.message_state, row.message_error = "ready", None


def start_message(user, introduction_id):
    """Ask for a draft of the first message, in the background. A draft
    already under way is the answer to a second press."""
    _refuse(user)
    row = own_introduction(user, introduction_id, lock=True)
    if row.message_state == "drafting" and not _message_stale(row):
        db.session.rollback()
        return own_introduction(user, introduction_id)
    row.message_state, row.message_error = "drafting", None
    row.message_started_at = _now()
    db.session.commit()
    if not _queued("draft_message", row.id,
                   row.message_started_at.isoformat()):
        row.message_state, row.message_error = "failed", NOT_QUEUED
        db.session.commit()
    return row


def _message_run(introduction_id, run):
    row = (Introduction.query.filter_by(id=introduction_id)
           .populate_existing().with_for_update(of=Introduction).first())
    if (row is None or row.message_state != "drafting"
            or row.message_started_at is None
            or row.message_started_at.isoformat() != run):
        db.session.rollback()
        raise Gone()
    return row


def fail_message(introduction_id, run, sentence=MESSAGE_FAILED):
    """Also after an error nobody foresaw (the task)."""
    try:
        row = _message_run(introduction_id, run)
    except Gone:
        return
    row.message_state, row.message_error = "failed", sentence
    db.session.commit()


def run_message(introduction_id, run):
    """The task's work. It reads the introduction, the line and the other
    person's posts, nothing else of the user's. Returns a short status."""
    row = _message_run(introduction_id, run)
    user_id = row.user_id
    try:
        content = _usable(row)
        db.session.commit()
        user = _user_for_job(user_id)
        calls = Calls(user, COST_MESSAGE, f"introduction:{introduction_id}",
                      lambda: _message_run(introduction_id, run))
        db.session.commit()
        try:
            text = _twice(lambda: pipeline.draft_message(
                {k: content[k] for k in pipeline.TEXT_FIELDS},
                content["line"]["text"],
                [p["text"] for p in content["posts"]], calls))
        finally:
            calls.log_costs()
        calls.allowed_to_store()
    except (IntroductionError, pipeline.AnswerUnreadable) as e:
        db.session.rollback()
        fail_message(introduction_id, run,
                     getattr(e, "message", MESSAGE_FAILED))
        return "failed"
    row = _message_run(introduction_id, run)
    save_message(row, text["message"][:MAX_MESSAGE_CHARS],
                 text["for_them"][:MAX_MESSAGE_CHARS])
    db.session.commit()
    return "done"


# ── The page ────────────────────────────────────────────────────────────

def sender_of(user, name=None):
    """How the other person sees the user: the *name* they chose for the
    page, else their username; the username in any case; and their X
    handle when Loore knows it is theirs. The user sees them before they
    make a page."""
    from backend.utils.own_tweets import verified_x_account
    account = verified_x_account(user)
    return {"name": name or user.username, "username": user.username,
            "handle": account["handle"] if account else ""}


def post_json(post, handle):
    return {"text": post["text"], "date": post["date"],
            "url": f"https://x.com/{handle}/status/{post['tweet_id']}"}


def make_page(user, introduction_id, message, for_them, name=None):
    """Make the page, or put the new texts on it: the link stays the same
    while the page is up. What it shows is stored with it, as the user
    read it. Without a *name* the page keeps the one it has; a new page
    gets the username."""
    row = own_introduction(user, introduction_id, lock=True)
    content = _usable(row)
    name = name or _page_name(row)
    save_message(row, message, for_them)
    row.set_json("page", {
        "sender": sender_of(user, name), "title": content["title"],
        "message": message, "for_them": for_them,
        "posts": [post_json(p, row.person.handle)
                  for p in content["posts"]]})
    if row.page_made_at is None:
        row.page_token = secrets.token_urlsafe(TOKEN_BYTES)
        row.page_made_at = _now()
    db.session.commit()
    return row


def _page_name(row):
    """The sender's name on the page that is up, or None."""
    page = row.get_json("page")
    return page["sender"]["name"] if page else None


def take_page_down(row):
    """The link stops working, for good: a page made again gets another
    one. After "leave me out" it stays, for the confirmation."""
    row.page = row.page_made_at = None
    if row.answer != "leave_out":
        row.page_token = None


def page_by_token(token, lock=False):
    """The introduction behind a link that works, or None: an unknown or
    withdrawn token, a person who asked to be left out on another page,
    or a sender whose account is deleted, blocked or hidden."""
    from backend.utils.approval import counts_as_approved
    if not token or len(token) > MAX_TOKEN_CHARS:
        return None
    query = Introduction.query.filter_by(page_token=token)
    if lock:
        query = query.populate_existing().with_for_update(of=Introduction)
    row = query.first()
    if row is None or row.answer == "leave_out":
        return row
    if _left_out(row) or row.page is None:
        return None
    sender = db.session.get(User, row.user_id)
    if (sender is None or sender.deleted_at is not None
            or not counts_as_approved(sender)):
        return None
    return row


def owns_page(row, reader):
    """Whether *reader* (flask_login's current_user) made the page."""
    return bool(reader.is_authenticated and reader.id == row.user_id)


def page_json(row, reader):
    """What the person written to sees: nothing of the sender beyond what
    they put there and their username, as it was when they made or updated
    the page, and no id. The sender, who holds the link too, gets "own":
    the page shows itself to them without the answers."""
    own = {"own": True} if owns_page(row, reader) else {}
    if row.answer == "leave_out":
        return {"sender": {"name": "", "username": "", "handle": ""},
                "title": "",
                "message": "", "for_them": "", "posts": [],
                "answered": "leave_out", **own}
    return {**row.get_json("page"), "answered": row.answer, **own}


def answer_page(token, kind, note, reader):
    """The other person's answer, or None: no such page. Whoever holds the
    link can give it, except the user who made the page. It is given
    once; only "leave me out" may still follow a yes or a no. That takes
    effect at once (when in doubt a person is left out, not kept): they
    are out of the pool for good, every introduction with them goes, and
    which introduction's page asked for it is kept (public_people.
    exclude). An answer shows that the user wrote to them, whatever the
    introduction said until now."""
    row = page_by_token(token)
    if row is None:
        return None
    if owns_page(row, reader):
        raise IntroductionError(OWN_PAGE, 403, "own_page")
    # The person before the introduction, always in this order: they may
    # answer on two pages at once, and a search may be storing them. Why
    # key_share: public_people.exclude.
    PublicPerson.query.filter_by(
        id=row.public_person_id).with_for_update(key_share=True).one()
    row = page_by_token(token, lock=True)
    if row is None:
        return None
    if row.answer == kind and (kind == "leave_out" or (
            row.get_text("answer_note") == (note or ""))):
        return row   # the same answer, sent twice
    if row.answer is not None and (row.answer == "leave_out"
                                   or kind != "leave_out"):
        raise IntroductionError(ANSWERED, 409, "answered")
    row.answer, row.answered_at = kind, _now()
    row.set_text("answer_note", note if kind != "leave_out" else None)
    if row.state != "written":
        set_state(row, "written")
    if kind == "leave_out":
        pool.exclude(row.person, "asked_on_page", row.id)
    db.session.commit()
    return row


# ── What the page of the user's shows ───────────────────────────────────

def introduction_json(row):
    """An introduction as docs/INTRODUCTIONS.md gives it. After the person
    asked to be left out: that, and nothing about them."""
    from backend.utils.public_html import base_url
    if _left_out(row):
        return {"id": row.id, "search_id": row.search_id,
                "position": row.position, "state": "left_out",
                "created_at": iso_utc(row.created_at)}
    content = row.get_json("content")
    message = row.get_json("message") or {}
    handle = row.person.handle
    return {
        "id": row.id, "search_id": row.search_id, "position": row.position,
        "state": row.state, "created_at": iso_utc(row.created_at),
        **{k: content[k] for k in pipeline.TEXT_FIELDS},
        "line": content["line"],
        "person": {"handle": handle, "name": row.person.display_name or "",
                   "url": f"https://x.com/{handle}"},
        "posts": [post_json(p, handle) for p in content["posts"]],
        "message": {"state": row.message_state or "none",
                    "message": message.get("message", ""),
                    "for_them": message.get("for_them", ""),
                    "error": row.message_error},
        "page": ({"url": f"{base_url()}/introduction/{row.page_token}",
                  "made_at": iso_utc(row.page_made_at),
                  "name": _page_name(row)}
                 if row.page_made_at is not None else None),
        "answer": ({"kind": row.answer, "note": row.get_text("answer_note"),
                    "at": iso_utc(row.answered_at)}
                   if row.answer in ("yes", "no") else None),
    }


def overview(user):
    """GET /api/introductions."""
    from backend.utils.encryption import prefetch_deks
    lines_row = lines_of(user.id)
    search = latest_search(user.id)
    why = looking_refusal(user)
    blocked = search_blocked(user, lines_row, search)
    settle_messages(user)
    # The newest search first, each in the order the model gave.
    rows = (Introduction.query.filter_by(user_id=user.id)
            .order_by(Introduction.search_id.desc(), Introduction.position)
            .all())
    rows = matching.shown(user, rows)
    prefetch_deks([r.content for r in rows])
    last = search_json(search)
    if last is not None and last["state"] == "done":
        # What the page can show of it, not what was there on that day.
        last["found"] = sum(r.search_id == search.id for r in rows)
        if not last["found"] and not matching.takes_part(user):
            # Hidden while they don't take part: not "nobody was found".
            last = None
    return {
        "pool": {"people": pool.pool_query().count()},
        "lines": lines_json(lines_row),
        "search": last,
        "can_search": why is None and blocked is None,
        "next_search_at": iso_utc(next_search_at(user)),
        "refusal": {"code": why[0], "text": why[1]} if why else None,
        "introductions": [introduction_json(r) for r in rows],
        "sender": sender_of(user),
    }


# ── The data download ───────────────────────────────────────────────────

_ANSWER_WORDS = {"yes": "Yes", "no": "No"}
_STATE_WORDS = {"new": "New", "written": "Written to",
                "set_aside": "Not this one"}
_LEFT_OUT_PART = ("This person asked to be left out. What Loore kept about "
                  "them is deleted, your message to them included.")


def iter_export_part(user):
    """The download's "Introductions" part: the lines, then every
    introduction with the user's note, their message and the answer;
    nothing when there is none. Whatever the switch says: it is theirs."""
    lines_row = IntroductionLines.query.filter_by(user_id=user.id).first()
    lines = lines_row.get_lines() if lines_row is not None else []
    rows = (Introduction.query.filter_by(user_id=user.id)
            .order_by(Introduction.id).all())
    if not lines and not rows:
        return
    yield "# Introductions\n\n"
    if lines:
        yield "## Your lines\n\n" + "\n".join(
            f"- ({'after' if x['side'] == 'after' else 'has'}"
            f"{'' if x['on'] else ', left out'}) {x['text']}"
            for x in lines) + "\n\n---\n\n"
    for number, row in enumerate(rows, 1):
        if _left_out(row):
            yield (f"## Introduction {number}\n\n**Found:** "
                   f"{row.created_at:%Y-%m-%d %H:%M:%S UTC}\n\n"
                   f"{_LEFT_OUT_PART}\n\n---\n\n")
            continue
        content = row.get_json("content")
        message = row.get_json("message")
        note, answer_note = row.get_text("note"), row.get_text("answer_note")
        parts = [
            f"## Introduction {number}: {content['title']}",
            f"**Found:** {row.created_at:%Y-%m-%d %H:%M:%S UTC}\n"
            f"**With:** @{row.person.handle}\n"
            f"**State:** {_STATE_WORDS.get(row.state, row.state)}",
            f"Your line: {content['line']['text']}",
            f"You: {content['yours']}", f"They: {content['theirs']}",
            f"What could happen: {content['event']}",
            f"How to begin: {content['first']}",
            f"What you'd get: {content['gives_you']}",
            f"What they'd get: {content['gives_them']}",
            f"What may be wrong with this: {content['weak']}"]
        parts += [f"Their post of {p['date']}: {p['text']}"
                  for p in content["posts"]]
        if note:
            parts.append(f"Your note: {note}")
        if message:
            parts += [f"Your message:\n\n{message['message']}",
                      f"Your part for them:\n\n{message['for_them']}"]
        if row.answer in _ANSWER_WORDS:
            parts.append(f"Their answer: {_ANSWER_WORDS[row.answer]}"
                         + (f"\n\n{answer_note}" if answer_note else ""))
        yield "\n\n".join(parts) + "\n\n---\n\n"
