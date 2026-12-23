"""Share suggestions on the server (SHARE_SUGGEST_V1;
docs/SHARE-SUGGESTIONS.md): who may use them, what is read, the background
job, and what the pages show. utils/share_finding.py has the requests and
what is accepted from their answers.

* A look starts only when the person presses for it. It runs on their own
  chat model (first_reflection.drafting_model: never another provider's)
  or the small model of the same provider, always with the key that does
  not train, whatever their entries allow, and is logged on their costs.
* Read are the private entries they wrote themselves and that AI may read
  (``own_writing``). Right before every single request each entry in it is
  looked up again (``Calls``): one that was deleted, set to AI usage None,
  shared or changed since is in no request any more.
* What was found is encrypted and only its owner reads it. It goes when an
  entry it rests on goes (``tidy``), unless they kept it as a draft.
* The list of entries a suggestion was made from is never shortened. What
  may still be done with it is worked out from the whole list each time,
  so an entry that is gone is never taken for one that never was there.
* Nothing here publishes. "Keep as a draft" makes a ShareDraft; who gets
  it is a step of its own (routes/share.py, utils/share_audience.py).
"""
import hashlib
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy import exists, func, or_
from sqlalchemy.orm import aliased

from backend.extensions import db
from backend.models import (
    APICostLog, Node, NodeContextArtifact, ShareDraft, ShareLook,
    ShareSuggestion, User,
)
from backend.utils import share_finding as finding
from backend.utils.timefmt import iso_utc

log = logging.getLogger(__name__)

# ── INTRODUCED NUMBERS (heuristics, 2026-12-23) ─────────────────────────
# What a look reads unless the person asks for all of it.
RECENT = timedelta(days=365)
# The most it reads, newest first: ten requests of the small model.
LOOK_TOKENS = 400_000
# Without a sign of life for this long a look has lost its worker. The
# longest step between two is one text: writing and two checks, each with
# its retry.
LOOK_TIMEOUT = timedelta(minutes=20)
QUEUED_TIMEOUT = timedelta(hours=2)
# The caps of utils/share_finding are the size of the answer. A model that
# thinks first spends from the same cap, so it gets room for that.
THINKING_ROOM = 16_000
SMALL_THINKING_ROOM = 4_000
# Earlier suggestions that stand in a request, the newest of those put away
# and of the others. What was put away is compared with all of them.
MAX_BEFORE = 40
MAX_PIECE_CHARS = 20_000

# The small model of each provider. Another provider's is never used in
# its place.
SMALL_MODELS = {"openai": "gpt-6-luna", "anthropic": "claude-haiku-5.5"}
COST_TYPE = "share_suggestion"

# Written in Loore, or imported from the person's own notes. Not tweets
# (they are out already), not chats with other AIs, not PDFs (mostly other
# people's writing).
ORIGINS = ("markdown", "docx")

ACTIVE = ("queued", "reading", "choosing", "writing")

# ── Sentences ───────────────────────────────────────────────────────────
AI_OFF = ("AI usage is off for this account, so Loore cannot read your "
          "writing for this. You can turn it on in your account settings.")
NO_MODEL = ("Your model's provider is not available here now, and Loore "
            "never switches it for you. Please try again later.")
NOT_AVAILABLE = "This is not available for this account now."
NOT_QUEUED = "This could not be started. Please try again."
FAILED = "Loore did not finish. Please start it again."
PROVIDER_CHANGED = ("You changed the provider of your model meanwhile, so "
                    "Loore stopped here. Please start it again.")
RUNNING = "Loore is already looking. One look runs at a time."
NOTHING_TO_READ = ("There is no private entry of yours here that AI may "
                   "read.")
ENTRY_GONE = "This entry isn't here any more."
ENTRY_NONE = ("The AI usage of this entry is None, so Loore doesn't read "
              "it. You can change that in the entry's settings.")
ENTRY_NOT_PRIVATE = ("Loore looks only through entries nobody else reads. "
                     "This one is shared already.")
ENTRY_NOT_YOURS = ("Loore looks only through what you wrote yourself, here "
                   "or in notes you imported.")
ENTRY_PUT_AWAY = ("What Loore would propose from this entry is close to "
                  "something it proposed before.")
GONE = "This suggestion isn't here any more."
TOO_LONG = "This is too long to share as one text."
EMPTY = "There is no text."


class ShareLookError(Exception):
    """A refused request: a plain sentence, an HTTP status and a code."""

    def __init__(self, message, status=409, code="share_look_refused"):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


class Gone(Exception):
    """The look is no longer this job's (stopped, failed as stale, or
    hidden by a deletion): nothing more is sent or saved."""


def _now():
    return datetime.utcnow()


# ── Who may use it ──────────────────────────────────────────────────────

def suggestions_on(config=None):
    config = config if config is not None else current_app.config
    return bool(config.get("SHARE_SUGGEST_V1", False)
                and config.get("SHARE_V1", False))


def suggestions_available(user, config=None):
    """Whether the feature exists for *user*: the switch is on and they
    are an admin, on the list, or it is on for everyone."""
    config = config if config is not None else current_app.config
    if user is None or not suggestions_on(config):
        return False
    return bool(getattr(user, "is_admin", False) is True
                or config.get("SHARE_SUGGEST_FOR_ALL", False)
                or user.id in (config.get("SHARE_SUGGEST_USER_IDS") or ()))


def user_fields(user):
    """The current-user payload's field; no key while the switch is off."""
    if not suggestions_on():
        return {}
    return {"share_suggest_available": suggestions_available(user)}


def own_model(user):
    from backend.utils.first_reflection import (
        FirstMessageError, drafting_model)
    try:
        return drafting_model(user)
    except FirstMessageError:
        raise ShareLookError(NO_MODEL, 409, "no_model")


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
        raise ShareLookError(NO_MODEL, 409, "no_model")
    return small


def refusal(user):
    """(code, sentence) when Loore may read nothing for *user* now, else
    None: AI usage off, no subscription, the spending limit reached, or no
    model of their provider."""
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
    except ShareLookError as e:
        return e.code, e.message
    return None


def _refuse(user):
    why = refusal(user)
    if why is not None:
        raise ShareLookError(why[1], 402 if why[0] in (
            "no_subscription", "capped") else 409, why[0])


def _still_allowed(user_id, model_id=None):
    """The account as it is now. Raises ShareLookError when no request of
    a look may be sent for it (any more)."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import account_allows_ai
    user = db.session.get(User, user_id, populate_existing=True)
    if (user is None or account_on_hold(user_id)
            or not suggestions_available(user)):
        raise ShareLookError(NOT_AVAILABLE)
    if not account_allows_ai(user):
        raise ShareLookError(AI_OFF, 409, "ai_off")
    models = current_app.config["SUPPORTED_MODELS"]
    if model_id is not None and (models[own_model(user)]["provider"]
                                 != models[model_id]["provider"]):
        raise ShareLookError(PROVIDER_CHANGED)
    return user


# ── What is read ────────────────────────────────────────────────────────

def _hers(user_id):
    """The clauses of a person's own writing, whatever its privacy and AI
    usage: entries they wrote in Loore or brought from their own notes, in
    their own sessions, that are not deleted. A pre-fill's tweets are none
    (by their origin, and by the person's no to them)."""
    from backend.utils.privacy import withheld_prefill_clauses
    above = aliased(Node)
    others = exists().where(
        above.id == Node.parent_id, above.user_id != user_id,
        func.coalesce(above.human_owner_id, 0) != user_id)
    prompt = exists().where(NodeContextArtifact.node_id == Node.id,
                            NodeContextArtifact.artifact_type == "prompt")
    return [
        Node.user_id == user_id,
        or_(Node.human_owner_id.is_(None), Node.human_owner_id == user_id),
        Node.node_type == "user", Node.deleted_at.is_(None),
        Node.prompt_key.is_(None), ~prompt, ~others,
        or_(Node.origin.is_(None), Node.origin.in_(ORIGINS)),
        or_(Node.provenance.is_(None), Node.provenance == "archive_upload"),
        *withheld_prefill_clauses(user_id),
    ]


def own_writing(user_id):
    """The clauses of what a look may read: ``_hers``, private, and open to
    AI by the entry's own setting."""
    from backend.utils.privacy import AI_ALLOWED
    return [*_hers(user_id), Node.privacy_level == "private",
            Node.ai_usage.in_(AI_ALLOWED)]


_MARKERS = re.compile(r"\{quote(?:_ext)?:\d+\}")


def entry_text(node):
    """The text of an entry as a request holds it: a quote of another
    entry, or of somebody else's writing, is only its marker here and is
    taken out."""
    return finding.clean(_MARKERS.sub("", node.get_content() or "")).strip()


def _mark(content):
    """What tells whether an entry changed: of the stored text, so that
    nothing has to be decrypted for it."""
    return hashlib.sha256((content or "").encode()).hexdigest()


def _scope(everything):
    return [] if everything else [Node.created_at >= _now() - RECENT]


def counts(user_id, everything):
    """(entries a look may read, private ones left alone because their AI
    usage is None)."""
    from backend.utils.privacy import AI_ALLOWED
    rows = db.session.query(Node.ai_usage, func.count(Node.id)).filter(
        *_scope(everything), *_hers(user_id),
        Node.privacy_level == "private", Node.content.isnot(None),
        Node.content != "").group_by(Node.ai_usage).all()
    return (sum(n for usage, n in rows if usage in AI_ALLOWED),
            sum(n for usage, n in rows if usage not in AI_ALLOWED))


def load(user_id, node_id=None, everything=False):
    """([{"id", "date", "text"}], oldest first; {id: _mark}) for one look,
    at most LOOK_TOKENS of the newest."""
    from backend.utils.encryption import prefetch_deks
    clauses = own_writing(user_id)
    clauses += [Node.id == node_id] if node_id else _scope(everything)
    newest = (Node.created_at.desc(), Node.id.desc())
    chosen, room = [], LOOK_TOKENS
    for i, tokens in db.session.query(Node.id, Node.token_count).filter(
            *clauses).order_by(*newest):
        if chosen and (tokens or 0) > room:
            break
        chosen.append(i)
        room -= tokens or 0
    entries, marks, room = [], {}, LOOK_TOKENS * 4
    for at in range(0, len(chosen), 200):
        nodes = Node.query.filter(
            Node.id.in_(chosen[at:at + 200]),
            *own_writing(user_id)).order_by(*newest).all()
        prefetch_deks([n.content for n in nodes if n.content])
        for n in nodes:
            text = entry_text(n)
            if not text:
                continue
            # The stored count can be too low: the text itself is the cap.
            if entries and finding.size(text) > room:
                return entries[::-1], marks
            room -= finding.size(text)
            entries.append({"id": n.id, "text": text,
                            "date": n.created_at.date().isoformat()})
            marks[n.id] = _mark(n.content)
    return entries[::-1], marks


def not_readable(user_id, ids, marks=None):
    """Which of *ids* a request may not hold now, asked of the database:
    no longer ``own_writing``, or (with *marks*) changed since."""
    ids = set(ids)
    if not ids:
        return set()
    fine = {i for i, content in db.session.query(
        Node.id, Node.content).filter(
        Node.id.in_(ids), *own_writing(user_id))
        if marks is None or marks.get(i) == _mark(content)}
    return ids - fine


def most_ai_usage(user_id, ids):
    """The AI usage a text made from the entries *ids* may have at most:
    "train" only when every one of them is licensed for training. No list,
    or an entry that is gone: "chat"."""
    from backend.utils.privacy import node_train_licence_clause
    ids = set(ids or ())
    if ids and db.session.query(func.count(Node.id)).filter(
            Node.id.in_(ids), Node.user_id == user_id,
            Node.deleted_at.is_(None),
            node_train_licence_clause(Node)).scalar() == len(ids):
        return "train"
    return "chat"


# ── The requests ────────────────────────────────────────────────────────

def _call_model(model_id, messages, api_keys, **options):
    """One request (stubbed in tests)."""
    from backend.llm_providers import LLMProvider
    return LLMProvider.get_completion(model_id, messages, api_keys,
                                      one_shot=True, **options)


class Calls:
    """share_finding's ``complete`` for one look. It runs in worker
    threads, each with an app context of its own.

    Right before every single request the database is asked: is the look
    still this job's, do the person's setting, subscription and spending
    limit still allow it, and may each entry in the request still be read.
    All but the last end the job; that raises EntriesGone and the request
    is made without them. Right after it, what it cost is written: the
    limit counts it before the next one.

    The key is always the one that does not train. A request that fails,
    is declined or is cut off is an answer that cannot be read."""

    def __init__(self, user, look_id, marks):
        from backend.utils.api_keys import get_api_keys_for_usage
        self.app = current_app._get_current_object()
        self.user_id, self.look_id = user.id, look_id
        self.marks = marks
        self.model = own_model(user)
        self.small = small_model(self.model)
        self.keys = get_api_keys_for_usage(current_app.config, "chat")
        self.effort = (current_app.config["SUPPORTED_MODELS"][self.small]
                       .get("lowest_effort"))
        self._lock, self._costs = threading.Lock(), []
        self._stopped = threading.Event()
        # Held while the database is used: the threads take one connection
        # between them, and not while the job's own thread writes.
        self.database = threading.Lock()

    def stop(self):
        self._stopped.set()

    def _ask(self, entries):
        with self.database, self.app.app_context():
            if self._stopped.is_set():
                raise Gone()
            try:
                _look_row(self.look_id)
                _refuse(_still_allowed(self.user_id, self.model))
                gone = not_readable(self.user_id, entries, self.marks)
            except Exception:
                # Also when the database cannot say.
                self.stop()
                raise
            finally:
                db.session.rollback()
        if gone:
            raise finding.EntriesGone(gone)

    def __call__(self, messages, schema, name, max_tokens, small, entries):
        from backend.utils import soft_limit
        from backend.utils.cost import llm_cost_log_fields
        if not entries:
            raise ValueError("a request without a list of its entries")
        self._ask(entries)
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
            except Exception as e:  # noqa: BLE001 - it is asked again
                soft_limit.reraise(e)
                log.warning("Share suggestions for user %s: a request "
                            "failed (%s)", self.user_id, type(e).__name__)
                raise finding.AnswerUnreadable("the request failed")
            fields = llm_cost_log_fields(model_id, resp)
        with self._lock:
            self._costs.append((model_id, fields))
        self.log_costs()
        if resp.get("refused") or resp.get("truncated"):
            raise finding.AnswerUnreadable("declined or cut off")
        return resp.get("content")

    def log_costs(self):
        """Write what was not written yet. What the database does not take
        now is tried again after the next request and at the end."""
        with self.database, self.app.app_context():
            with self._lock:
                costs, self._costs = self._costs, []
            try:
                for model_id, fields in costs:
                    db.session.add(APICostLog(
                        user_id=self.user_id, model_id=model_id,
                        request_type=COST_TYPE,
                        request_ref=f"share_look:{self.look_id}", **fields))
                if costs:
                    db.session.commit()
            except Exception as e:  # noqa: BLE001 - tried again
                db.session.rollback()
                with self._lock:
                    self._costs = costs + self._costs
                log.warning("Share suggestions for user %s: %s costs not "
                            "written yet (%s)", self.user_id, len(costs),
                            type(e).__name__)


# ── A look ──────────────────────────────────────────────────────────────

def _look_row(look_id, states=ACTIVE):
    """The look while it is still this job's, locked."""
    look = (ShareLook.query.filter_by(id=look_id)
            .populate_existing().with_for_update().first())
    if look is None or look.state not in states:
        db.session.rollback()
        raise Gone()
    return look


def _end(look, state, error=None):
    look.state, look.error = state, error[:500] if error else None
    look.finished_at = _now()
    db.session.commit()


def fail_look(look_id, sentence=FAILED):
    try:
        _end(_look_row(look_id), "failed", sentence)
    except Gone:
        pass


def latest_look(user_id):
    """The person's last look; one whose worker is gone is failed here."""
    look = (ShareLook.query.filter_by(user_id=user_id)
            .order_by(ShareLook.id.desc()).first())
    if look is not None and look.state in ACTIVE:
        limit = QUEUED_TIMEOUT if look.state == "queued" else LOOK_TIMEOUT
        if _now() - look.heartbeat_at > limit:
            _end(look, "failed", FAILED)
    return look


def own_look(user, look_id):
    """One look of the person's, a lost one failed first."""
    latest_look(user.id)
    look = ShareLook.query.filter_by(id=look_id, user_id=user.id).first()
    if look is None:
        raise ShareLookError(GONE, 404, "not_found")
    return look


def look_json(look):
    if look is None:
        return None
    return {
        "id": look.id, "state": look.state, "node_id": look.node_id,
        "everything": look.everything,
        "entries_total": look.entries_total,
        "entries_read": look.entries_read,
        "entries_none": look.entries_none,
        "read_from": look.read_from.isoformat() if look.read_from else None,
        "texts_total": look.texts_total, "texts_done": look.texts_done,
        "found": look.found, "withheld": look.withheld,
        "unread": look.unread, "gone": look.gone,
        "note": look.get_note(), "error": look.error,
        "started_at": iso_utc(look.started_at),
        "finished_at": iso_utc(look.finished_at),
    }


def _lock_user(user_id):
    """One start at a time per account. The commit makes what is read after
    the lock fresh."""
    db.session.commit()
    db.session.query(User.id).filter(User.id == user_id) \
        .with_for_update().one()


def entry_refusal(user_id, node_id):
    """(status, sentence) why a look may not read one entry, or None."""
    from backend.utils.privacy import AI_ALLOWED, can_user_access_node
    node = db.session.get(Node, node_id)
    if (node is None or node.deleted_at is not None
            or not can_user_access_node(node, user_id)):
        return 404, ENTRY_GONE
    if Node.query.filter(Node.id == node_id, *_hers(user_id)).first() is None:
        return 409, ENTRY_NOT_YOURS
    if node.privacy_level != "private":
        return 409, ENTRY_NOT_PRIVATE
    if node.ai_usage not in AI_ALLOWED:
        return 409, ENTRY_NONE
    return None


def start_look(user, node_id=None, everything=False):
    """Start a look, in the background. ShareLookError when none can."""
    _refuse(user)
    latest_look(user.id)    # fail a lost one, before the lock
    _lock_user(user.id)
    if node_id is not None:
        refused = entry_refusal(user.id, node_id)
        if refused is not None:
            db.session.rollback()
            raise ShareLookError(refused[1], refused[0], "entry_not_read")
    look = latest_look(user.id)
    if look is not None and look.state in ACTIVE:
        db.session.rollback()
        raise ShareLookError(RUNNING, 409, "running")
    if node_id is None and not counts(user.id, everything)[0]:
        db.session.rollback()
        raise ShareLookError(NOTHING_TO_READ, 409, "nothing_to_read")
    now = _now()
    look = ShareLook(user_id=user.id, node_id=node_id, state="queued",
                     everything=bool(everything) and node_id is None,
                     started_at=now, heartbeat_at=now)
    db.session.add(look)
    db.session.commit()
    try:
        from backend.tasks.share_suggestions import look as task
        task.delay(look.id)
    except Exception:  # noqa: BLE001 - the person is told
        log.exception("Share suggestions: look %s was not queued", look.id)
        _end(look, "failed", NOT_QUEUED)
    return look


def stop_look(user, look_id):
    """The person's "Stop": no further request is sent."""
    look = (ShareLook.query.filter_by(id=look_id, user_id=user.id)
            .populate_existing().with_for_update().first())
    if look is None:
        db.session.rollback()
        raise ShareLookError(GONE, 404, "not_found")
    if look.state in ACTIVE:
        _end(look, "stopped")
    db.session.commit()
    return look


def before(user_id):
    """All that was proposed before, newest first: (put away, others), each
    {"line", "entries", "used"}. One without a line left has only its
    passages."""
    from backend.utils.encryption import prefetch_deks
    out = ([], [])
    rows = ShareSuggestion.query.filter_by(user_id=user_id).order_by(
        ShareSuggestion.id.desc()).all()
    prefetch_deks([s.content for s in rows])
    for s in rows:
        data = s.get_content()
        out[0 if s.state == "put_away" else 1].append({
            "line": (f"{data['title']}: {data.get('for_whom') or ''}"
                     if data.get("title") else ""),
            "entries": s.source_ids(), "used": data.get("used") or []})
    return out


def _lines(rows, user_id):
    """Those that may stand in a request: every entry behind them may
    still be read; the newest MAX_BEFORE."""
    rows = [{"line": r["line"], "entries": r["entries"]} for r in rows
            if r["line"] and r["entries"]]
    gone = not_readable(user_id, {i for r in rows for i in r["entries"]})
    return finding.without(rows, gone)[:MAX_BEFORE]


def _marks_of(ids):
    return {i: _mark(content) for i, content in db.session.query(
        Node.id, Node.content).filter(Node.id.in_(ids))} if ids else {}


def run_look(look_id):
    """The task's work. Returns a short status."""
    look = _look_row(look_id, ("queued",))
    look.state, look.heartbeat_at = "reading", _now()
    user_id, node_id, everything = look.user_id, look.node_id, look.everything
    db.session.commit()
    calls = None

    def progress(**values):
        """In the job's own thread: the row, unless it is no longer this
        job's."""
        with calls.database:
            try:
                row = _look_row(look_id)
            except Gone:
                calls.stop()
                raise
            for name, value in values.items():
                setattr(row, name, value)
            row.heartbeat_at = _now()
            db.session.commit()

    try:
        user = _still_allowed(user_id)
        _refuse(user)
        tidy(user_id)
        entries, marks = load(user_id, node_id, everything)
        if not entries:
            refused = entry_refusal(user_id, node_id) if node_id else None
            raise ShareLookError(refused[1] if refused else NOTHING_TO_READ)
        put_away, shown = before(user_id)
        lines = _lines(put_away, user_id), _lines(shown, user_id)
        # The entries behind earlier suggestions are looked at again too.
        marks.update(_marks_of(
            {i for rows in lines for r in rows for i in r["entries"]}
            - set(marks)))
        calls = Calls(user, look_id, marks)
        progress(entries_total=len(entries),
                 entries_none=(0 if node_id
                               else counts(user_id, everything)[1]),
                 read_from=datetime.fromisoformat(entries[0]["date"]).date())
        if node_id:
            picks = [{"what": "", "who": "", "entries": [node_id]}]
            progress(entries_read=1)
        else:
            picks = _read_and_choose(calls, progress, entries, lines)
        progress(state="writing", texts_total=len(picks))
        _write_all(calls, progress, picks, entries,
                   lines[0] if node_id else (),
                   [r["used"] for r in [*put_away, *shown]])
        calls.log_costs()
        with calls.database:
            _end(_look_row(look_id), "done")
        return "done"
    except Gone:
        if calls is not None:
            calls.stop()
            calls.log_costs()
        raise
    except (ShareLookError, finding.AnswerUnreadable,
            finding.EntriesGone) as e:
        db.session.rollback()
        if calls is not None:
            calls.stop()
            calls.log_costs()
        fail_look(look_id, getattr(e, "message", FAILED))
        return "failed"
    except Exception:
        # The task says it failed; what was spent is logged all the same.
        db.session.rollback()
        if calls is not None:
            calls.stop()
            calls.log_costs()
        raise


def _read_and_choose(calls, progress, entries, lines):
    read = [0]

    def on_read(n):
        read[0] += n
        progress(entries_read=read[0])
    things, done = finding.read(entries, calls, on_read)
    progress(entries_read=done, state="choosing")
    return finding.choose(things, calls, *lines,
                          dates={e["id"]: e["date"] for e in entries})


def _write_all(calls, progress, picks, entries, put_away, earlier):
    """The texts, at the same time; each is stored when it is done."""
    if not picks:
        return
    texts = {e["id"]: e["text"] for e in entries}
    numbers = {"texts_done": 0, "found": 0, "withheld": 0, "unread": 0,
               "gone": 0}
    note = None

    def one(pick):
        sources = finding.source_entries(entries, pick["entries"])
        return sources, finding.prepare(
            sources, calls, pick["what"], pick["who"], put_away=put_away)

    with ThreadPoolExecutor(finding.MAX_PICKS) as pool:
        futures = [pool.submit(one, p) for p in picks]
        try:
            for future in as_completed(futures):
                try:
                    sources, result = future.result()
                except finding.AnswerUnreadable:
                    numbers["unread"] += 1
                except finding.EntriesGone:
                    numbers["gone"] += 1
                else:
                    if result.get("dropped"):
                        numbers["withheld"] += 1
                    elif "nothing" in result:
                        note = result["nothing"]
                    elif finding.same_as_refused(
                            result["used"], earlier, texts):
                        note = ENTRY_PUT_AWAY
                    elif _store(calls, sources, result, numbers["found"]):
                        numbers["found"] += 1
                        earlier = [*earlier, result["used"]]
                    else:
                        numbers["gone"] += 1
                numbers["texts_done"] += 1
                progress(**numbers)
        except BaseException:
            # What waits is not sent, and what runs sends nothing more.
            calls.stop()
            for f in futures:
                f.cancel()
            raise
    with calls.database:
        row = _look_row(calls.look_id)
        if note and row.node_id and not numbers["found"]:
            row.set_note(note)
        db.session.commit()


def _store(calls, sources, result, position):
    """Save one suggestion, unless an entry behind it is gone. True when it
    was saved."""
    with calls.database:
        row = _look_row(calls.look_id)
        ids = [e["id"] for e in sources]
        if not_readable(calls.user_id, ids, calls.marks):
            db.session.rollback()
            return False
        s = ShareSuggestion(user_id=calls.user_id, look_id=row.id,
                            position=position + 1, state="new",
                            sources=json.dumps(ids))
        s.set_content({
            "title": result["title"],
            "piece": f"# {result['title']}\n\n{result['text']}",
            **{k: result[k] for k in ("for_whom", "why", "own", "names",
                                      "used", "stays")}})
        db.session.add(s)
        db.session.commit()
        return True


# ── What was found ──────────────────────────────────────────────────────

def _live_sources(user_id, ids):
    """Which of *ids* a suggestion may still rest on: the person's, not
    deleted, and not at AI usage None. (Sharing the entry since, or
    changing it, takes nothing away.)"""
    from backend.utils.privacy import AI_ALLOWED
    if not ids:
        return set()
    return {i for (i,) in db.session.query(Node.id).filter(
        Node.id.in_(set(ids)), Node.user_id == user_id,
        Node.deleted_at.is_(None), Node.ai_usage.in_(AI_ALLOWED))}


def _reduced(s, data, live):
    """What of *data* may stay now that only the entries *live* are left of
    those it was made from: the places in them, against proposing it again,
    and for a draft what the page shows beside it."""
    out = {"used": [p for p in data.get("used") or [] if p["id"] in live]}
    if s.share_draft_id is not None:
        texts = [{"text": entry_text(n)} for n in Node.query.filter(
            Node.id.in_(live))] if live else []
        out = {**data, **out, "names": finding.shown_names(
            data.get("names") or [], texts),
            "stays": [p for p in data.get("stays") or []
                      if p["id"] in live]}
    return {**out, "gone": sorted(set(s.source_ids()) - live)}


def _lower(draft, user_id, ids):
    """Write down, when an entry a draft was made from is gone or is not
    licensed for training any more, that the draft is Chat at most; and so
    is the entry others read, when it is out. Once: what the person sets on
    that entry later is theirs."""
    if (draft is not None and draft.max_ai_usage == "train"
            and most_ai_usage(user_id, ids) != "train"):
        draft.max_ai_usage = "chat"
        out = (db.session.get(Node, draft.public_node_id)
               if draft.public_node_id else None)
        if out is not None and out.ai_usage == "train":
            out.ai_usage = "chat"
        return True
    return False


def entries_changed(user_id):
    """After the AI usage of an entry of theirs was changed: what was made
    from it follows at once (``tidy``). Never fails the change itself."""
    try:
        tidy(user_id)
    except Exception as e:  # noqa: BLE001 - the nightly cleanup does it
        db.session.rollback()
        log.warning("Share suggestions for user %s: not tidied after a "
                    "change (%s)", user_id, type(e).__name__)


def chat_only(share, out, user):
    """Whether the page says beside who reads it that the entry *out* is
    Chat because of the entries it was made from: when the person would
    expect Train."""
    return (share.max_ai_usage == "chat" and out is not None
            and out.ai_usage == "chat" and user.default_ai_usage == "train")


def tidy(user_id):
    """What rests on an entry that is gone (deleted, or AI usage None)
    goes. A suggestion: all of it. Of one put away, or whose draft was
    deleted, only the places in the entries that are left stay, so that it
    is not proposed again; when none is left, nothing. Of one kept as a
    draft, what the page showed beside the text from the entry that is
    gone. Commits when something changed."""
    rows = ShareSuggestion.query.filter_by(user_id=user_id).all()
    looked = ShareLook.query.filter(
        ShareLook.user_id == user_id, ShareLook.note.isnot(None)).all()
    live = _live_sources(user_id, {i for s in rows for i in s.source_ids()}
                         | {x.node_id for x in looked})
    changed = False
    for look in looked:     # what Loore said about one entry
        if look.node_id not in live:
            look.note, changed = None, True
    for s in rows:
        mine = set(s.source_ids())
        if s.share_draft_id is not None:
            changed |= _lower(db.session.get(ShareDraft, s.share_draft_id),
                              user_id, mine)
        if mine and mine <= live:
            continue
        if s.share_draft_id is None and (s.state == "new"
                                         or not mine & live):
            db.session.delete(s)
            changed = True
            continue
        data = s.get_content()
        if data.get("gone") != sorted(mine - live):
            s.set_content(_reduced(s, data, mine & live))
            changed = True
    if changed:
        db.session.commit()


def _own(user, suggestion_id, lock=False):
    """(the suggestion, its content, its text as it reads now)."""
    tidy(user.id)
    query = ShareSuggestion.query.filter_by(
        id=suggestion_id, user_id=user.id).populate_existing()
    s = (query.with_for_update() if lock else query).first()
    data = s.get_content() if s is not None else {}
    piece = _piece(s, data) if s is not None else None
    if not piece:
        db.session.rollback()
        raise ShareLookError(GONE, 404, "not_found")
    return s, data, piece


OWN_SENTENCES = {"illness": "your own illness", "grief": "your own grief",
                 "love": "your own love", "money": "your own money trouble"}


def own_sentence(own):
    """What the page says when a text is about the writer's own illness,
    grief, love or money trouble, or None."""
    said = [OWN_SENTENCES[o] for o in finding.OWN if o in (own or ())]
    return f"This is about {' and '.join(said)}." if said else None


def title_of(piece):
    line = next((x for x in piece.splitlines() if x.strip()), "")
    line = re.sub(r"^#+\s*", "", line.strip())
    return line if len(line) <= 140 else line[:139].rstrip() + "…"


def _piece(s, data):
    """The text as it reads now: once kept, the draft's (the suggestion
    has none of its own then). None when there is no text any more."""
    draft = (db.session.get(ShareDraft, s.share_draft_id)
             if s.share_draft_id else None)
    return draft.get_content() if draft is not None else data.get("piece")


def card_json(s, data, piece):
    return {"id": s.id, "state": s.state, "title": title_of(piece),
            "for_whom": data.get("for_whom"),
            "about_own": own_sentence(data.get("own")),
            "share_draft_id": s.share_draft_id, "look_id": s.look_id,
            "created_at": iso_utc(s.created_at)}


def found(user_id, state="new"):
    """The cards of the suggestions in *state*, the latest look first."""
    from backend.utils.encryption import prefetch_deks
    rows = ShareSuggestion.query.filter_by(
        user_id=user_id, state=state).order_by(
        ShareSuggestion.look_id.desc(), ShareSuggestion.position,
        ShareSuggestion.id).all()
    prefetch_deks([s.content for s in rows])
    out = []
    for s in rows:
        data = s.get_content()
        piece = _piece(s, data)
        if piece:
            out.append(card_json(s, data, piece))
    return out


def page_json(user):
    """What the Share page shows of this."""
    tidy(user.id)
    why = refusal(user)
    recent, everything = counts(user.id, False), counts(user.id, True)
    return {
        "refused": {"code": why[0], "message": why[1]} if why else None,
        "recent": {"entries": recent[0], "none": recent[1]},
        "all": {"entries": everything[0], "none": everything[1]},
        "look": look_json(latest_look(user.id)),
        "suggestions": found(user.id),
        "has_put_away": bool(found(user.id, "put_away")),
    }


def suggestion_json(user, suggestion_id):
    """One suggestion with the entries it was made from, cut into what is
    in the text, what stays, and what was left out."""
    s, data, piece = _own(user, suggestion_id)
    sources, names = _beside(user, s, data, piece)
    return {
        **card_json(s, data, piece), "piece": piece,
        # What Loore wrote, when the person changed it.
        "original": data.get("original"),
        "why": data.get("why"), "sources": sources,
        "sources_gone": len(s.source_ids()) - len(sources),
        "names": names, "look_over": look_over(piece, data),
    }


def _beside(user, s, data, piece):
    """(The entries *s* was made from beside *piece*, the text as it reads
    now; the names in them)."""
    ids = s.source_ids()
    live = _live_sources(user.id, ids)
    texts = {n.id: (n.created_at.date().isoformat(), entry_text(n))
             for n in (Node.query.filter(Node.id.in_(live)) if live else ())}
    sources = []
    for i in (i for i in ids if i in texts):
        date, text = texts[i]
        cut = finding.segments(
            text, piece, [p for p in data["used"] if p["id"] == i],
            [p for p in data["stays"] if p["id"] == i], data["names"])
        sources.append({
            "id": i, "date": date, "segments": cut,
            "used": any(x["kind"] == "used" or "parts" in x for x in cut)})
    return sources, finding.shown_names(
        data["names"], [{"text": t} for _, t in texts.values()])


def suggestion_of(user):
    """{share draft: the suggestion it was}, for the Share page's link to
    what it was made from."""
    if not suggestions_available(user):
        return {}
    return dict(db.session.query(
        ShareSuggestion.share_draft_id, ShareSuggestion.id).filter(
        ShareSuggestion.user_id == user.id,
        ShareSuggestion.share_draft_id.isnot(None)).all())


def look_over(piece, data):
    """What is found in the text as it reads now, without a model: names of
    the entries, words that may be one of them ("maybe"), a number, address
    or private link ("contact"), and words of a passage that is marked
    ("marked"). The page says it; it stops nobody."""
    names = data.get("names") or []
    got = finding.rule_findings("", piece, names)
    found = {n for f in got.values() for n in f["names"]}
    maybe = {n for x in finding.sentences(finding.split_text("", piece))
             for n in finding.names_in(x, names)[1]}
    return {"names": sorted(found), "maybe": sorted(maybe - found),
            "contact": any(not f["names"] for f in got.values()),
            "marked": finding.marked_in(piece, data.get("stays") or [])}


def save_piece(user, suggestion_id, piece):
    """The person's own edit of the text, which wins over Loore's."""
    piece = str(piece or "").strip()
    if not piece:
        raise ShareLookError(EMPTY, 400, "empty")
    if len(piece) > MAX_PIECE_CHARS:
        raise ShareLookError(TOO_LONG, 400, "too_long")
    s, data, now = _own(user, suggestion_id, lock=True)
    if s.share_draft_id is not None:
        from backend.routes.share import OUT, TAKE_BACK_FIRST
        draft = db.session.get(ShareDraft, s.share_draft_id,
                               with_for_update=True, populate_existing=True)
        if draft.status in OUT:
            db.session.rollback()
            raise ShareLookError(TAKE_BACK_FIRST, 409, "with_people")
        draft.set_content(piece)
    elif s.state != "new":
        db.session.rollback()
        raise ShareLookError(GONE, 409, "not_open")
    elif piece != now:
        data.setdefault("original", now)
        data["piece"] = piece
        s.set_content(data)
    db.session.commit()
    return {"look_over": look_over(piece, data), "title": title_of(piece),
            "sources": _beside(user, s, data, piece)[0]}


def keep(user, suggestion_id):
    """"Keep as a draft": a private ShareDraft with the text as it reads
    now. From then on the text is there and nowhere else. Pressed twice,
    the same draft."""
    s, data, piece = _own(user, suggestion_id, lock=True)
    if s.share_draft_id is not None:
        draft = db.session.get(ShareDraft, s.share_draft_id)
    else:
        draft = ShareDraft(
            user_id=user.id, share_type="offering", status="draft",
            max_ai_usage=most_ai_usage(user.id, s.source_ids()))
        draft.set_content(piece)
        db.session.add(draft)
        db.session.flush()
        s.share_draft_id = draft.id
        s.set_content({k: v for k, v in data.items()
                       if k not in ("piece", "original")})
        s.state, s.acted_at = "kept", _now()
    db.session.commit()
    return draft


def move(user, suggestion_id, state):
    """"Not this" (put_away: never proposed again, nor anything close to
    it) and bringing one back (new)."""
    s = _own(user, suggestion_id, lock=True)[0]
    if {s.state, state} == {"new", "put_away"}:
        s.state, s.acted_at = state, _now()
    db.session.commit()
    return s


def ai_usage_for(share, default, before=None):
    """The AI usage of the entry a draft becomes when it leaves: the
    person's default, but no more than every entry it was made from allows,
    now and since it was kept (what is lost is written down with it; the
    caller commits). *before*: what that entry had, when it is one that was
    out before; it only ever gets less."""
    from backend.utils.privacy import AIUsage, chat_at_most
    if share.max_ai_usage is None:
        return default if before is None else before    # not from a look
    s = ShareSuggestion.query.filter_by(share_draft_id=share.id).first()
    _lower(share, share.user_id, s.source_ids() if s is not None else ())
    if share.max_ai_usage != "train":
        default = chat_at_most(default)
    order = (AIUsage.NONE.value, AIUsage.CHAT.value, AIUsage.TRAIN.value)
    return min((u for u in (default, before) if u in order),
               key=order.index, default=order[0])


def forget_draft(share_id):
    """Before a ShareDraft is deleted: its text goes for good, so what the
    suggestion holds goes too. Only the places in the entries it was made
    from stay, so that it is not proposed again, and nothing when none of
    them is left. The caller commits."""
    for s in ShareSuggestion.query.filter_by(share_draft_id=share_id):
        s.share_draft_id, s.state = None, "put_away"
        live = _live_sources(s.user_id, s.source_ids())
        if live:
            s.set_content(_reduced(s, s.get_content(), live))
        else:
            db.session.delete(s)
    db.session.flush()


EXPORT_HEADING = "# What Loore suggested you could give"
EXPORT_STATES = {"new": "Not decided", "kept": "Kept as a draft",
                 "put_away": "Put away"}


def iter_export_part(user):
    """The download's part with the suggestions, oldest first; nothing
    when there is none."""
    first = True
    for s in ShareSuggestion.query.filter_by(user_id=user.id).order_by(
            ShareSuggestion.id):
        piece = _piece(s, s.get_content())
        if not piece:
            continue
        if first:
            yield f"{EXPORT_HEADING}\n\n"
            first = False
        yield (f"## {title_of(piece)}\n"
               f"**{EXPORT_STATES.get(s.state, s.state)}**, "
               f"{s.created_at.strftime('%Y-%m-%d')}\n\n"
               f"{piece}\n\n---\n\n")
