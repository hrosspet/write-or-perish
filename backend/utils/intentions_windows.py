"""An account's intentions list, read in windows (A.157, #846; A.167).

One path makes an intentions list, for every caller: the admin's "Infer
intentions" on a user's row (routes/admin) and the letter screen's step 5
with its "Run steps 2-6" (utils/letter_drafts). The owner's request of
2026-12-08: the same algorithm as the profile, over the account's tweets
and private entries, keeping the person's own edits. Each run is one IntentionsRun
row (models.IntentionsRun): its work in ``details`` (ids, dates, counts,
model ids and sentences, never text).

1. **Windows.** The writing a profile build reads (the engaged scope,
   AI-readable rows only: tweets and private entries together) is cut
   into windows by the profile pipeline's own planner (tasks/
   profile_windows: ``next_window_budget``'s equal split at the chunk
   target, ``fit_window`` at the version model's cap with that model's
   token count, cut around the account's blocked ranges). The model that
   reads them is the profile's choice, made by the profile pipeline's own
   functions, not a copy of its rule (``models_for``):
   ``cross_provider_allowed`` and ``note_private_read``, then
   ``pass_models`` over the writing as a from-scratch build sees it:

   - an account Loore prepared in advance that no person has used
     (profile_providers.prepared_and_unused; Peter, 2026-12-14), every
     entry public (profile_providers.writing_is_public_only) or the
     person agreed to both providers: the cross-provider version model,
     GPT-6 Luna;
   - otherwise the provider of the account's own model only: that
     provider's version model (Haiku 5.5; GPT-6 Luna for an OpenAI
     account), or the account's own chat model when all the writing fits
     one window of it.

   Before every token count and every slice of windows sent, the profile
   pipeline's own check (profile_windows._Submission.may_reach, which
   reads the account again, ``reading_refused`` and ``provider_now``, and
   asks ``allowed_providers`` again for a provider other than the
   account's own) decides whether the request may go out; a provider the
   writing may not reach raises there. Before a slice goes out, a window
   holding an entry that may no longer be read since its render (deleted,
   marked AI usage None or made private, an entry its text quotes
   included: profile_windows.changed_windows) is rendered again without
   it (``_Pass.unchanged``). The windows are independent, so
   they go out together through the Batch API, in slices of
   PROFILE_BATCH_MAX_BYTES. Each window lists every intention it gives
   evidence for, with dates, counts and an ending only where the writing
   says it ended (backend/prompts/intentions_window.txt).
2. **One merge on the account's own model** (tasks/intentions
   .model_for_user: never another provider's), one request through the
   Batch API; for an unused prepared account, Peter's choice for such
   accounts, the profile's cross-provider merge model, Opus 5.5
   (PROFILE_MERGE_MODEL_CROSS_PROVIDER; ``_merge_model``). Its input:
   each window's list under its dates and counts,
   oldest first, with the person's own versions of their list each placed
   at the date it was saved (``own_lists``: the newest whole, an older
   one only for the lines no newer one of theirs changed, the profile's
   #421 rule), then the merge prompt. No entry goes into it.
3. **Saved** by tasks/intentions._save: a new version with the tokens the
   run cost. The earlier versions stay. A version the person saves while
   the merge is out is kept, and the run's list is not saved (its cost
   is logged; the run ends "kept"): the profile's ``base_moved`` drops its
   step the same way. Nothing is saved after "Delete all my content".

The prompts speak of a public archive of tweets. When every entry the
run reads is a pre-filled tweet (``tweets_only``), the evaluated files go
out byte for byte; otherwise the "_mixed" files, which differ from them
only in the sentences that describe the writing. A merge with lists of
the person's own gets one more paragraph (intentions_merge_own_lists.txt).

Who may start a run (``refusal``): an account that allows AI and did not
decline the tweet seed, not being deleted; a run from the letter screen
also needs the screen's own rule (letter_drafts.source_refusal). One run
per account at a time. Nobody waits for a run, so there is no
synchronous mode.

Phases, moved on by the beat (``poll``, tasks/intentions_windows, every
minute; the letter screen's beat moves its own drafts' runs too):

- "rendering": a background task plans and renders the windows and sends
  them. It renders for at most PROFILE_WINDOW_RENDER_SECONDS and queues
  itself again for the rest. The account's rule and the models are
  checked again before each part and each slice (``check_run``).
- "windows": once every window batch has ended, each window's cost is
  logged, the lists are checked, the rule is checked again, the merge
  model is resolved again (another provider's ends the run), the merge's
  input is counted against its limit and the merge is sent; the window
  batches are deleted then.
- "merge": entered before the merge's request goes out, so it is sent at
  most once; the beat collects it and saves the list.

While batches are out, each look of the beat reads the account again
(``refusal_now``): once its writing may no longer be read (AI usage None, a
deletion of it requested, the account being deleted), the run ends with
its sentence and what it has out is cancelled and kept until what ran is
costed (``collect_closing``). A batch Loore cancelled ends with requests
that never ran; that is logged as Loore's cancel, never as a provider
failure.

A window without a usable list (failed, declined, cut off, empty) fails
the run, with the cost of what ran logged. A window the provider's
content filter blocked is not read and the merge is told so. The run
fails after STEP_TIMEOUT, and what is still out is cancelled. Every
Anthropic batch is registered for deletion when it is sent
(anthropic_batch_deletion.INTENTIONS_RUN_SOURCE); an OpenAI batch's
files are deleted once it has been read, or when it is dropped.
"""
import hashlib
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.extensions import db

logger = logging.getLogger(__name__)

STEP = "intentions"
PATH = "windows"
KIND = "intentions"
WINDOW_PROMPT_FILE = "intentions_window.txt"
MERGE_PROMPT_FILE = "intentions_merge.txt"
# The same prompts for writing that is not tweets alone: only the
# sentences that describe the writing differ (A.167).
WINDOW_PROMPT_FILE_MIXED = "intentions_window_mixed.txt"
MERGE_PROMPT_FILE_MIXED = "intentions_merge_mixed.txt"
PROMPT_FILES = {
    "tweets": {"window": WINDOW_PROMPT_FILE, "merge": MERGE_PROMPT_FILE},
    "mixed": {"window": WINDOW_PROMPT_FILE_MIXED,
              "merge": MERGE_PROMPT_FILE_MIXED},
}
# The merge prompt's paragraph about the person's own lists, put before
# the line that starts with OWN_LISTS_BEFORE when the merge reads any.
OWN_LISTS_FILE = "intentions_merge_own_lists.txt"
OWN_LISTS_BEFORE = "Your job is to write the person's intentions"
# The cost row of a window; the merge's is the admin inference's own
# ("intentions_infer", tasks/intentions._save), so the Users tab shows
# the list's state as for any inference run.
WINDOW_REQUEST_TYPE = "intentions_window"

RUNNING = "running"
ENDED = ("done", "failed", "kept", "cancelled")

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# A run that has not ended this long after it started fails, and
# whatever it still has out is cancelled: the windows and the merge are
# two batch rounds of up to 24 hours each.
STEP_TIMEOUT = timedelta(hours=48)
# A rendering task Celery has no answer for this long is taken as lost
# (a Celery result is kept 24 hours; the letter screen's STEP_TIMEOUT).
TASK_TIMEOUT = timedelta(hours=25)
# How long the lock on one run is held at most: the rendering task's hard
# time limit (celery_app.TASK_TIME_LIMIT), and far more than one look by
# the beat takes.
LOCK_SECONDS = 3600
# The rate in a window's header: tweets a month, a month as 30.4 days
# (as the experiment's headers were written).
DAYS_A_MONTH = 30.4
# How many times the windows of a slice are rendered again because an
# entry in one of them changed after its render (``_Pass.unchanged``);
# past it the run fails with nothing of the slice sent. The bound the
# one-call path had (its ENTRY_RERENDERS, #864).
ENTRY_RERENDERS = 2

PUBLIC_KEYS = ("note", "error", "phase", "models")

# What the merge reads in place of a window that was not read.
NOT_READ = {
    "blocked": ("[This window was not read: the provider's content filter "
                "declined it, so it has no list. Its period gives no "
                "evidence either way.]"),
    "over_cap": ("[This window was not read: a single post in it is longer "
                 "than the model reads at once, so it has no list. Its "
                 "period gives no evidence either way.]"),
}
# What the merge reads for a list of the person's own that was empty.
EMPTY_OWN_LIST = "[This list of theirs was empty.]"

STARTED_NOTE = "Reading the writing into windows."
BUSY = ("An intentions run for this account is under way. Wait for it, "
        "or cancel it on the Users tab.")


class Refused(Exception):
    """The run can't start or go on: a sentence for the admin. ``code``
    says why for the route: "intentions_running" while another run is
    under way (``run``: that run), else "intentions_refused"."""

    def __init__(self, message, code="intentions_refused", run=None):
        super().__init__(message)
        self.code = code
        self.run = run


# ── Small helpers ───────────────────────────────────────────────────────

def _now():
    return datetime.utcnow()


def _iso(value):
    return value.isoformat() if value is not None else None


def _dt(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")
                                      ).replace(tzinfo=None)
    except ValueError:
        return None


def _day(value):
    value = _dt(value)
    return value.strftime("%Y-%m-%d") if value is not None else "the start"


def _usd(micro):
    return round((micro or 0) / 1e6, 2)


def _step(run):
    return dict(run.details or {}) if run is not None else {}


def _lock_key(run_id):
    return f"intentions-run:{run_id}"


def _fresh(run):
    """The run read again, its row locked until the commit, so what the
    task and the beat wrote meanwhile is not written back with an older
    copy. Returns its details."""
    db.session.refresh(run, ["details", "state", "finished_at"],
                       with_for_update=True)
    return _step(run)


def _put(run, **values):
    details = _step(run)
    details.update(values)
    run.details = details
    return details


def _settle(run, state, error=None, note=None):
    run.state = state
    run.finished_at = _now()
    values = {}
    if error is not None:
        values["error"] = error[:500]
    if note is not None:
        values["note"] = note[:500]
    return _put(run, **values)


def _keys():
    """The provider keys batch jobs use (the "chat" keys, with the batch
    key for OpenAI where one is set)."""
    from flask import current_app
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_batch import apply_batch_key_override
    return apply_batch_key_override(
        get_api_keys_for_usage(current_app.config, "chat"),
        current_app.config)


def _setting(key, default):
    from flask import current_app
    value = current_app.config.get(key)
    return default if value in (None, "") else value


def _supported():
    from flask import current_app
    return current_app.config.get("SUPPORTED_MODELS") or {}


def _provider(model_id):
    return (_supported().get(model_id) or {}).get("provider")


def _account(run):
    from backend.models import User
    return db.session.get(User, run.user_id) if run is not None else None


def _task_state(task_id):
    """(state, info) of a Celery task: PENDING, STARTED, RETRY, SUCCESS
    or FAILURE."""
    from backend.celery_app import celery
    result = celery.AsyncResult(task_id)
    return result.state, result.info


def _cost_ref(run):
    """The request_ref of the run's window cost rows: the letter draft's,
    as the letter screen's other rows, else the run's."""
    if run.letter_draft_id is not None:
        return f"letter_draft:{run.letter_draft_id}"
    return f"intentions_run:{run.id}"


# ── Runs ────────────────────────────────────────────────────────────────

def run_of(run_id):
    from backend.models import IntentionsRun
    return db.session.get(IntentionsRun, run_id) if run_id else None


def runs_under_way(user_id=None):
    """The runs under way, oldest first (of one account with
    ``user_id``)."""
    from backend.models import IntentionsRun
    q = IntentionsRun.query.filter(IntentionsRun.state == RUNNING)
    if user_id is not None:
        q = q.filter(IntentionsRun.user_id == user_id)
    return q.order_by(IntentionsRun.id).all()


def running_run(user_id):
    runs = runs_under_way(user_id)
    return runs[-1] if runs else None


def public_view(run):
    """A run as the screens show it: its state, times, phase, models,
    sentences and cost; never its ids or dates of the writing."""
    from backend.utils.timefmt import iso_utc
    if run is None:
        return None
    step = _step(run)
    out = {k: step[k] for k in PUBLIC_KEYS if k in step}
    out.update(id=run.id, state=run.state,
               started_at=iso_utc(run.started_at),
               finished_at=iso_utc(run.finished_at),
               source="letter" if run.letter_draft_id else "admin",
               cost_usd=round((step.get("cost_microdollars") or 0) / 1e6, 4))
    return out


# ── Who may be read ─────────────────────────────────────────────────────

DELETION = ("A deletion of this account's writing was requested, so "
            "nothing more of it is read or sent, and nothing is saved.")
ENTRIES_CHANGED = ("Entries in the windows were deleted or set not to be "
                   "read while the windows were read, and the windows "
                   "could not be read again without them; nothing more "
                   "was sent. Start the run again.")


def deletion_requested(user_id, read_at=None):
    """Whether a deletion of the account's writing waits or runs (any
    UserDataPurge still active: "Delete all my content", an admin's
    purge, the account's deletion), or the writing a run read at
    ``read_at`` was deleted since (hidden_rows.corpus_changed, also a
    deletion restored since). Metadata only."""
    from backend.utils.hidden_rows import corpus_changed
    from backend.utils.user_purge import active_job
    if active_job(user_id) is not None:
        return True
    return read_at is not None and corpus_changed(user_id, read_at)


def refusal(user, letter_draft_id=None, read_at=None):
    """Why a run may not read this account now, as a sentence, or None:
    the account is gone or being deleted, a deletion of its writing waits
    or runs ("Delete all my content", an admin's purge: any
    UserDataPurge still active), the writing it read at ``read_at`` was
    deleted since (hidden_rows.corpus_changed, also a deletion restored
    since), it does not allow AI, it declined the tweet seed
    (privacy.prefill_refusal), or, for a run of the letter screen, the
    screen's own rule refuses it (letter_drafts.source_refusal). Asked
    before a run starts, before each part, window and slice, before the
    merge and before the save, so nothing derived from the writing goes
    out after a deletion request."""
    from backend.utils.hidden_rows import account_on_hold
    from backend.utils.privacy import prefill_refusal
    if user is None:
        return "The account is gone."
    if user.deleted_at is not None or account_on_hold(user.id):
        return "The account is deleted or being deleted."
    if deletion_requested(user.id, read_at):
        return DELETION
    refused = prefill_refusal(user)
    if refused is not None:
        return refused[1]
    if letter_draft_id is not None:
        from backend.utils.letter_drafts import source_refusal
        refused = source_refusal(user)
        if refused is not None:
            return refused[1]
    return None


def refusal_now(run, user):
    """``refusal`` for a run under way, with the account read again from
    the database (another request may have changed it since this session
    loaded it) and the time the run began reading."""
    if user is not None:
        db.session.expire(user)
    return refusal(user, run.letter_draft_id,
                   read_at=_dt(_step(run).get("read_at")))


def tweets_only(user):
    """Whether every entry the run can read is a pre-filled tweet, its
    text unchanged, with no other account's entry above or below one of
    them (profile_providers.entries_public_only, without its rule about
    prompts, which the run does not read). Decides only the wording of the
    prompts, never the model."""
    from backend.utils.profile_providers import entries_public_only
    return entries_public_only(user, public_privacy=False, prompts=False)


# ── Models ──────────────────────────────────────────────────────────────

NO_MERGE_MODEL = ("The account's saved model is no longer offered, and its "
                  "intentions are not read on another provider's model.")
MODELS_CHANGED = ("The model that reads the account's windows changed while "
                  "they were read (the account's model, its answer about "
                  "both providers, or its writing changed). Start the run "
                  "again.")
WRITING_CHANGED = ("The account's writing is no longer tweets alone, so the "
                   "prompts this run started with no longer describe it. "
                   "Start the run again.")
WITHDRAWN = ("The account's writing may no longer reach the provider of "
             "the windows' model (its answer about both providers changed "
             "while the run went on); nothing more was sent. Start the run "
             "again.")


def no_window_model(model_id):
    return (f"{model_id}, the model that reads this account's windows, "
            f"can't be used here (no key for its provider, or the model is "
            f"not offered), so the run does not start; no other model reads "
            f"them.")


def no_unused_merge_model(model_id):
    return (f"{model_id}, the merge model of an account prepared in advance "
            f"that nobody has used (PROFILE_MERGE_MODEL_CROSS_PROVIDER), is "
            f"not offered here, so the run does not start; no other model "
            f"merges its lists.")


def _merge_model(user):
    """The model of the run's merge: the account's own (``model_for_user``,
    never another provider's than its saved model's); for an account Loore
    prepared in advance that no person has used
    (profile_providers.prepared_and_unused), Peter's choice for such
    accounts (2026-12-14), the profile's cross-provider merge model, Opus
    5.5 (PROFILE_MERGE_MODEL_CROSS_PROVIDER), as its profile merges take.
    Resolved again as the merge is sent (``merge_model_now``): after the
    account's first sign-in it is the account's own model, and a model of
    another provider than the run's merge began with ends the run
    (``_same_provider``). Raises Refused; nothing is replaced by another
    model."""
    from backend.tasks.intentions import model_for_user
    from backend.utils.profile_providers import prepared_and_unused
    if prepared_and_unused(user):
        model_id = _setting("PROFILE_MERGE_MODEL_CROSS_PROVIDER", None)
        if _provider(model_id) not in ("anthropic", "openai"):
            raise Refused(no_unused_merge_model(model_id))
        return model_id
    try:
        return model_for_user(user)
    except RuntimeError:
        raise Refused(NO_MERGE_MODEL)


def _model_ready(model_id):
    """Whether *model_id* can read here: offered, not deprecated, and a
    batch key of its provider set."""
    cfg = _supported().get(model_id) or {}
    provider = cfg.get("provider")
    return (provider in ("anthropic", "openai") and not cfg.get("deprecated")
            and bool(_keys().get(provider)))


def _writing_units(user):
    """The stored units of the account's AI-readable writing, as a
    from-scratch profile build counts what it has to read."""
    from backend.tasks import exports
    return exports.count_remaining_units(user.id, None)


def models_for(user, mark=False):
    """(the windows' Models, cross, the merge model) for this account,
    chosen by the profile pipeline's own functions: whether the writing
    may reach both providers (``cross_provider_allowed``), then
    ``pass_models`` for a from-scratch build over all of the writing (the
    profile's SetState with one range due from the start). ``mark``: also
    mark the account for good when its entries are not public-only
    (``note_private_read``, as every profile pass does; the caller
    commits).

    The merge model (``_merge_model``: the account's own, or Opus 5.5 for
    an unused prepared account) is resolved first: an account whose saved
    model is no longer offered is refused before anything else, so a
    fallback to another provider never reads its windows. Raises Refused
    with a sentence; nothing is replaced by another model."""
    from backend.tasks import profile_windows as pw
    merge = _merge_model(user)
    try:
        cross = pw.cross_provider_allowed(user)
        if mark and not user.profile_private_read:
            pw.note_private_read(user)
        units = _writing_units(user)
        state = pw.SetState(set_id=None, base=None, windows=[], entries=[],
                            inflight=[],
                            due=[(None, None, units)] if units > 0 else [])
        models = pw.pass_models(user, state, None, cross)
    except pw.ProfileModelError as e:
        raise Refused(f"No model may read this account's windows ({e}).")
    if _provider(merge) != models.provider and not models.cross:
        # Both come from the account's model; they never differ, and if
        # they did, nothing would go out. Where the writing may reach
        # both providers, the merge of an unused prepared account is
        # Peter's choice (``_merge_model``), whatever the default model's
        # provider.
        raise Refused(NO_MERGE_MODEL)
    if not _model_ready(models.version):
        raise Refused(no_window_model(models.version))
    return models, cross, merge


def _same_provider(step, now):
    """*now*, the merge model resolved again, while it is of the provider
    the run started with; else Refused: the window lists are never sent to
    the old provider's model, and the account's provider is never
    switched."""
    started = (step.get("models") or {}).get("merge")
    if _provider(now) != _provider(started):
        raise Refused(
            f"The account's model changed from {started} to {now}, another "
            f"provider's, while the windows were read; the merge was sent "
            f"to neither. Start the run again.")
    return now


def merge_model_now(user, step):
    """The merge model resolved again as the merge is sent: the account's
    model now (another of the same provider when the account's model
    changed), or Refused (``_same_provider``)."""
    return _same_provider(step, _merge_model(user))


def submission(user, models, cross, read_at=None):
    """The profile pipeline's check of what may go out for this account
    (profile_windows._Submission): the account read again from the
    database (``may_go_on``: its writing still readable from ``read_at``,
    when the run began reading, by ``reading_refused``, and its chat
    model still of the provider the run began with, ``provider_now``),
    and the providers its writing may reach, asked again
    (``allowed_providers``) before anything goes to a provider other than
    the account's own. Only its checks are used here; the windows are
    sent by ``_flush``."""
    from backend.tasks import profile_windows as pw
    providers = ({"anthropic", "openai"} if cross else {models.provider})
    recheck = ((lambda: pw.allowed_providers(user, models)) if cross
               else None)
    sub = pw._Submission(_keys(), providers, recheck, own=models.provider,
                         user=user)
    if read_at is not None:
        sub.read_at = read_at
    return sub


def may_send(sub, provider, user_id):
    """None while a request (or a token count) may go to *provider*, else
    the sentence that ends the run (WITHDRAWN when the check stopped the
    submission; the caller asks ``refusal`` for the account's own
    sentence). A provider the account's writing may not reach at all is
    the hard line: never sent."""
    from backend.tasks import profile_windows as pw
    try:
        if sub.may_reach(provider, user_id):
            return None
    except pw.ProfileModelError:
        return (f"The account's writing may not reach {provider}; nothing "
                f"was sent there.")
    return WITHDRAWN


# ── The prompts ─────────────────────────────────────────────────────────
# In git with the other prompts and not on the Prompts page (they are not
# in utils/prompts.PROMPT_DEFAULTS).

def _prompt_path(name):
    from backend.utils.prompts import PROMPTS_DIR
    return os.path.join(PROMPTS_DIR, name)


def prompt_text(name):
    with open(_prompt_path(name), encoding="utf-8") as f:
        return f.read()


def _variant(step):
    return "tweets" if step.get("tweets_only") else "mixed"


def prompt_versions(variant):
    """{window, merge, own_lists}: the first 12 hex digits of each prompt
    file's SHA-256, so a run says which prompts it read with."""
    files = dict(PROMPT_FILES[variant], own_lists=OWN_LISTS_FILE)
    return {kind: hashlib.sha256(prompt_text(name).encode("utf-8"))
            .hexdigest()[:12] for kind, name in files.items()}


def merge_template(variant, own=False, deleted=False):
    """The merge prompt of the variant; before its job line
    (OWN_LISTS_BEFORE) the paragraph about the person's own lists, with
    ``own``, and the one about what they deleted, with ``deleted``."""
    from backend.utils.deleted_intentions import paragraph
    text = prompt_text(PROMPT_FILES[variant]["merge"])
    more = ([prompt_text(OWN_LISTS_FILE).strip()] if own else []) + (
        [paragraph()] if deleted else [])
    if not more:
        return text
    at = text.index(OWN_LISTS_BEFORE)
    return text[:at] + "".join(p + "\n\n" for p in more) + text[at:]


def window_prompt(template, chunk):
    """The window prompt over one rendered window: its first and last
    day, then the window's text as a profile window gets it
    (exports.chunk_content_for_prompt). The text goes in last, so nothing
    in an entry is read as a placeholder."""
    from backend.tasks import exports
    return (template
            .replace("{window_start}", _day(chunk.get(
                "earliest_node_created_at")))
            .replace("{window_end}", _day(chunk.get(
                "latest_node_created_at")))
            .replace("{user_export}", exports.chunk_content_for_prompt(chunk)))


def window_label(entry):
    """The lines above a window's list in the merge: its number, its span
    and, for a window that was read, its tweets and their monthly rate
    (the experiment's headers)."""
    n = entry.get("n")
    first = _dt(entry.get("first")) or _dt(entry.get("after"))
    last = _dt(entry.get("last")) or _dt(entry.get("cutoff"))
    span = f"- Covers the writing from {_day(first)} to {_day(last)}"
    posts = entry.get("posts")
    if posts and first is not None and last is not None:
        days = max((last - first).days, 1)
        span += (f": {posts:,} tweets over {days} days (about "
                 f"{posts / days * DAYS_A_MONTH:.0f} tweets a month)")
    return f"Window No. {n}\n{span}"


@dataclass
class OwnList:
    """A list of the person's own as the merge reads it: its text (an
    older one without the lines a newer one of theirs changed), when it
    was saved, and whether lines were left out."""
    text: str
    saved_at: datetime
    reduced: bool = False


def own_label(entry):
    lines = ["Their own list", f"- Saved on {_day(entry.saved_at)}"]
    if entry.reduced:
        lines.append("- Only the lines that no later list of theirs changed")
    return "\n".join(lines)


def own_lists(user):
    """The person's own versions of their list the merge reads, oldest
    first (utils/intentions_versions.is_own; none on an account nobody
    ever signed in to). Saves in a row, with no inference run between
    them, are one round, read as its last save: the profile's rounds
    (#421). The newest round is read whole; an older one only for the
    lines no newer round changed (utils/profile_edit_diff.older_edit,
    #421 option (c)), and not at all when none of its own
    changes is left. A version no model may read (its AI usage) is never
    read, nor counted as a round. Decrypts the rounds and the versions
    each edited, nothing else."""
    from backend.models import UserArtifact
    from backend.utils.intentions_versions import (
        changed_at, is_own, own_versions_possible)
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.profile_edit_diff import older_edit
    if not own_versions_possible(user):
        return []
    versions = UserArtifact.live().filter_by(
        user_id=user.id, kind=KIND).order_by(
        UserArtifact.created_at.asc(), UserArtifact.id.asc()).all()
    # (the version the round edited or None, the round's last save)
    rounds, base, last, before = [], None, None, None
    for v in versions:
        if is_own(v):
            if last is None:
                base = before
            last = v
        elif last is not None:
            rounds.append((base, last))
            last = None
        before = v
    if last is not None:
        rounds.append((base, last))
    rounds = [(b, v) for b, v in rounds if v.ai_usage in AI_ALLOWED]
    texts = {}

    def text(version):
        if version is None or version.ai_usage not in AI_ALLOWED:
            return ""
        if version.id not in texts:
            texts[version.id] = version.get_content() or ""
        return texts[version.id]

    out = []
    for i, (base, version) in enumerate(rounds):
        newer = [(text(b), text(v)) for b, v in rounds[i + 1:]]
        if not newer:
            out.append(OwnList(text(version), changed_at(version)))
            continue
        result = older_edit(text(base), text(version), newer)
        logger.info("Intentions of user %s: own list %s against %d newer: "
                    "%d of its %d changed lines left, %d lines left out",
                    user.id, version.id, len(newer), result.kept,
                    result.changes, result.removed)
        if result.text is None:
            continue
        out.append(OwnList(result.text, changed_at(version),
                           reduced=result.removed > 0))
    return out


def merge_messages(windows, lists, template, own=(), deleted=None):
    """The merge's input: one message per window, oldest first (its label,
    a blank line, its list, or what stands for a window not read), with
    each of the person's own lists (``own``, oldest first) after every
    window that ends by the day it was saved; then the intentions they
    deleted (``deleted``, deleted_intentions.message), if any; then the
    merge prompt with the number of windows and the writing's first and
    last day.
    ``lists``: {custom_id: the window's text}."""
    def ends(w):
        return _dt(w.get("last")) or _dt(w.get("cutoff"))

    places = [sum(1 for w in windows if ends(w) is not None
                  and ends(w) <= o.saved_at) for o in own]
    messages = []

    def add(text):
        messages.append({"role": "user", "content": [
            {"type": "text", "text": text}]})

    for i, w in enumerate(list(windows) + [None]):
        for o, place in zip(own, places):
            if place == i:
                add(f"{own_label(o)}\n\n{o.text.strip() or EMPTY_OWN_LIST}")
        if w is None:
            continue
        if w.get("skipped"):
            body = NOT_READ.get(w["skipped"], NOT_READ["blocked"])
        else:
            body = (lists.get(w.get("custom_id")) or "").strip()
        add(f"{window_label(w)}\n\n{body}")
    if deleted:
        add(deleted)
    start = _day(windows[0].get("first") or windows[0].get("after"))
    end = _day(windows[-1].get("last") or windows[-1].get("cutoff"))
    add(template.replace("{n_windows}", str(len(windows)))
        .replace("{archive_start}", start)
        .replace("{archive_end}", end))
    return messages


# ── Starting a run ──────────────────────────────────────────────────────

def _dispatch_render(run_id, part, countdown=None):
    from backend.tasks.intentions_windows import render_intentions_windows
    if countdown:
        return render_intentions_windows.apply_async(
            (run_id, part), countdown=countdown).id
    return render_intentions_windows.delay(run_id, part).id


def start_run(user, letter_draft_id=None):
    """A run for *user*: the account's rule (``refusal``), no other run
    under way, the models (``models_for``, which marks the account as the
    profile does), then the run row and the task that reads the windows.
    Returns the run. Raises Refused; while another run is under way, its
    code is "intentions_running" and it carries that run (also when two
    starts meet: the database holds one run under way per account,
    models.IntentionsRun's index). Commits."""
    from sqlalchemy.exc import IntegrityError
    from backend.models import IntentionsRun
    sentence = refusal(user, letter_draft_id)
    if sentence is not None:
        raise Refused(sentence)
    in_flight = running_run(user.id)
    if in_flight is not None:
        raise Refused(BUSY, code="intentions_running", run=in_flight)
    user_id = user.id
    models, cross, merge = models_for(user, mark=True)
    only_tweets = tweets_only(user)
    variant = "tweets" if only_tweets else "mixed"
    run = IntentionsRun(
        user_id=user.id, letter_draft_id=letter_draft_id, state=RUNNING,
        started_at=_now(), details={
            "path": PATH, "phase": "rendering", "part": 0, "cursor": None,
            "models": {"windows": models.version, "merge": merge},
            "provider": models.provider, "cross": cross,
            "tweets_only": only_tweets, "prompts": prompt_versions(variant),
            "windows": [], "batches": [], "merge": None,
            "cost_microdollars": 0, "tokens": 0, "note": STARTED_NOTE})
    db.session.add(run)
    try:
        db.session.commit()
    except IntegrityError:
        # Another start for the account committed first: its run is the
        # one in flight, and nothing of this one was sent.
        db.session.rollback()
        raise Refused(BUSY, code="intentions_running",
                      run=running_run(user_id))
    logger.info("User %s: intentions run %s started (windows on %s, merge "
                "on %s, %s writing)", user.id, run.id, models.version, merge,
                variant)
    try:
        task_id = _dispatch_render(run.id, 0)
    except Exception as e:  # noqa: BLE001 - the run says so
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        logger.exception("Intentions run %s: the task was not queued",
                         run.id)
        _fail(run, f"The task could not be queued ({type(e).__name__}). "
                   f"Start the run again.")
        return run
    _fresh(run)
    _put(run, task_id=task_id)
    db.session.commit()
    return run


def _is_run(run, phase=None, part=None):
    step = _step(run)
    return (run is not None and run.state == RUNNING
            and (phase is None or step.get("phase") == phase)
            and (part is None or step.get("part") == part))


# ── Ending a run ────────────────────────────────────────────────────────
# A run that ends with batches still out cancels them at the provider.
# Out of "close" (every ending but the ones below), a cancelled batch is
# kept (its files at OpenAI, the batch at Anthropic) until the beat has
# read what ran in it and written each result's cost row; then it is
# deleted at the provider (``collect_closing``). Out of "drop" (the
# account's purge, the 48-hour timeout), it is cancelled and deleted at
# once, without cost rows.

STOPPED = "The run was ended meanwhile (cancelled, or its draft deleted)."
PROVIDER_CHANGED = ("The account's model moved to another provider while "
                    "its windows were read; nothing more was sent. Start "
                    "the run again.")


def _out_pairs(step):
    """[(provider key, batch id)] still out on a run (or a letter step
    from before A.167): its windows' and its merge's."""
    out = [(b.get("key"), b.get("id")) for b in step.get("batches") or []
           if b.get("id")]
    merge = step.get("merge") or {}
    if merge.get("id"):
        out.append((merge.get("key"), merge["id"]))
    return out


def batches_of(step):
    """[(provider key, batch id)] of every batch a run has at the
    provider: out, and cancelled but not yet collected for its costs
    (``closing``)."""
    return _out_pairs(step) + [(c.get("key"), c.get("id"))
                               for c in step.get("closing") or []
                               if c.get("id")]


def _closing_entries(step):
    """The run's batches still out, as ``closing`` entries."""
    entries = [{"key": b.get("key"), "id": b.get("id"), "kind": "window"}
               for b in step.get("batches") or [] if b.get("id")]
    merge = step.get("merge") or {}
    if merge.get("id"):
        entries.append({"key": merge.get("key"), "id": merge["id"],
                        "kind": "merge"})
    return entries


# Which flag says the run's own collection costed a closing entry's kind.
COSTED = {"window": "windows_costed", "merge": "merge_costed"}


def drop_batches(step):
    """Cancel a run's batches that nobody will read (best effort; an item
    that ran before is billed) and see that they are deleted: an
    Anthropic batch is registered for the hourly sweep, which deletes it
    once it has ended; an OpenAI batch's files are deleted now (or once
    cancelled, by drop_openai_batch). Also the ones closing. Returns how
    many there were. The caller forgets them and commits."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    from backend.utils.llm_batch import (
        anthropic_batch_cancel_one, drop_openai_batch)
    batches = batches_of(step or {})
    if not batches:
        return 0
    keys = _keys()
    for key, batch_id in batches:
        if key == "anthropic":
            try:
                anthropic_batch_cancel_one(keys.get("anthropic"), batch_id)
            except Exception as e:  # noqa: BLE001 - an ended batch refuses
                soft_limit.reraise(e)
            abd.register("anthropic", batch_id, abd.PURGE_SOURCE)
        elif key:
            drop_openai_batch(keys.get("openai"), batch_id)
    return len(batches)


def _cancel_kept(pairs):
    """Cancel batches at the provider and keep them there until their
    results are read for the cost rows (``collect_closing``): an OpenAI
    batch's files stay, an Anthropic batch is registered for deletion
    under this run (needed while it is closing). Best effort: a batch that
    already ended refuses the cancel. The caller commits."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    from backend.utils.llm_batch import (
        anthropic_batch_cancel_one, openai_batch_cancel_one)
    if not pairs:
        return
    keys = _keys()
    for key, batch_id in pairs:
        try:
            if key == "anthropic":
                anthropic_batch_cancel_one(keys.get("anthropic"), batch_id)
            elif key:
                openai_batch_cancel_one(keys.get("openai"), batch_id,
                                        delete_files=False)
        except Exception as e:  # noqa: BLE001 - an ended batch refuses
            soft_limit.reraise(e)
        if key == "anthropic":
            abd.register("anthropic", batch_id, abd.INTENTIONS_RUN_SOURCE)


def _add_closing(run, entries):
    """``entries`` added to the run's closing batches (each once)."""
    step = _step(run)
    closing = list(step.get("closing") or [])
    known = {c.get("id") for c in closing}
    closing += [e for e in entries if e.get("id") not in known]
    _put(run, closing=closing)
    if closing and run.closing_since is None:
        run.closing_since = _now()


def _end_batches(run, step, out):
    """What a run ending does with the batches ``step`` has out: "close"
    (cancelled and kept for their cost rows), "drop" (cancelled and
    deleted, the closing ones too) or None (they ended and were read; the
    caller deletes them). Provider calls only; ``_settle_batches`` writes
    the run."""
    if out == "drop":
        drop_batches(step)
    elif out == "close":
        _cancel_kept(_out_pairs(step))


def _settle_batches(run, step, out):
    """The run's record after ``_end_batches``: nothing out any more."""
    _put(run, batches=[], merge=None)
    if out == "drop":
        _put(run, closing=[])
        run.closing_since = None
    elif out == "close":
        _add_closing(run, _closing_entries(step))


def _fail(run, sentence, out=None, state="failed"):
    """The run ends without a list: its sentence on the run, what it still
    has out ended as ``out`` says (``_end_batches``). A run that ended
    meanwhile (the admin's cancel, its draft deleted) keeps its own
    ending; what this caller saw out is closed all the same. Returns the
    state, or "stopped". Commits."""
    # The provider calls before the row is locked; only the run's lock
    # holder sends batches, and an ending elsewhere closes what it saw.
    db.session.refresh(run)
    step = _step(run)
    _end_batches(run, step, out)
    _fresh(run)
    _settle_batches(run, step, out)
    ended = run.state != RUNNING
    if not ended:
        _settle(run, state, error=sentence)
    db.session.commit()
    logger.info("Intentions run %s: %s (%s)", run.id,
                "stopped" if ended else state, sentence[:120])
    return "stopped" if ended else state


def withdraw(run, sentence="The run was withdrawn.", state="failed",
             out="close"):
    """A run nobody will finish (the admin's cancel, its letter draft
    deleted, its account purged): what it has out is ended as ``out``
    says (the purge drops; the others close, so what ran is costed), and,
    if it was under way, it ends with *sentence*. Returns how many
    batches there were. The caller commits."""
    step = _step(run)
    n = len(batches_of(step))
    _end_batches(run, step, out)
    _settle_batches(run, step, out)
    if run.state == RUNNING:
        _settle(run, state, error=sentence)
    return n


def cancel_runs(user_id):
    """The admin's cancel: every run under way for the account is
    withdrawn (``withdraw``: its batches cancelled and costed once they
    end, then deleted) and ends "cancelled". A part still rendering sees
    it before its next window and slice and stops. Returns how many
    runs. Commits."""
    runs = runs_under_way(user_id)
    for run in runs:
        _fresh(run)
        withdraw(run, "Cancelled on the Users tab.", state="cancelled")
        db.session.commit()
        logger.info("Intentions run %s: cancelled", run.id)
    return len(runs)


def cancel_for_deletion(run):
    """"Delete all my content" requested after this run read the writing
    (user_purge.cancel_batches_read_before): each batch the run has out
    is asked to cancel once, as the profile's jobs are
    (user_purge.cancel_job_once): it is marked first (CANCEL_MARK, in the
    run's record, under the run's row lock), and a batch already marked
    is not asked again; the provider cancel keeps the results
    (``keep_results``: an OpenAI batch's input file goes now, its output
    and error files stay), so what ran is still costed. The run is left
    under way: the beat's next look finds the deletion (``refusal``),
    ends it with its sentence and closes what it has out (costed, then
    deleted), and its collection counts a window that never ran as
    Loore's cancel, not as a provider failure. Returns how many batches
    the provider accepted to cancel. Commits."""
    from backend.utils.user_purge import (
        CANCEL_MARK, _cancel_provider_batch)
    step = _fresh(run)
    at = _iso(_now())
    asked = []
    batches = []
    for b in step.get("batches") or []:
        if b.get("id") and not b.get(CANCEL_MARK):
            asked.append((b.get("key"), b["id"]))
            b = dict(b, **{CANCEL_MARK: at})
        batches.append(b)
    merge = step.get("merge")
    if merge and merge.get("id") and not merge.get(CANCEL_MARK):
        asked.append((merge.get("key"), merge["id"]))
        merge = dict(merge, **{CANCEL_MARK: at})
    if not asked:
        db.session.rollback()
        return 0
    _put(run, batches=batches, merge=merge)
    db.session.commit()
    return sum(1 for key, batch_id in asked
               if key and _cancel_provider_batch(
                   key, batch_id, keep_results=True,
                   where="content deletion") is None)


def batch_count(run):
    """How many batches the run has at the provider."""
    return len(batches_of(_step(run)))


def batch_needed(batch_id):
    """Whether a run under way, or one closing, still has *batch_id* at
    the provider (the hourly sweep's question, anthropic_batch_deletion
    .still_needed). The runs whose details name the id are found by a
    text match on the JSON; ids and states only."""
    from sqlalchemy import Text, cast, or_
    from backend.models import IntentionsRun
    if not batch_id:
        return False
    for (details,) in db.session.query(IntentionsRun.details).filter(
            or_(IntentionsRun.state == RUNNING,
                IntentionsRun.closing_since.isnot(None)),
            cast(IntentionsRun.details, Text).like(f"%{batch_id}%")):
        if any(b == batch_id for _k, b in batches_of(details or {})):
            return True
    return False


def render_failed(run_id, error):
    """The rendering task raised: its run fails with the error's type, and
    what it sent is closed."""
    run = run_of(run_id)
    if run is None or not _is_run(run, "rendering"):
        return
    _fail(run, f"Reading the windows failed ({type(error).__name__}). "
               f"Start the run again.", out="close")


# ── Rendering and sending the windows (the task) ────────────────────────
# HEURISTIC: a part that finds the run's lock held (a beat's look takes a
# moment) is queued again after this many seconds instead of ending, so
# the beat does not take it for a task that ended without sending.
RENDER_RETRY_SECONDS = 30


def render(run_id, part):
    """The task's work: the windows from where the run stands, as many as
    the render budget allows, sent in slices; then the next part queued
    (once this one has let go of the run's lock), or the run moved to
    "windows". Returns a short status."""
    from backend.utils import run_locks
    run = run_of(run_id)
    if run is None or not _is_run(run, "rendering", part):
        return "stale"
    with run_locks.single_run(_lock_key(run_id), LOCK_SECONDS) as mine:
        if not mine:
            outcome = "requeued"
        else:
            _fresh(run)
            if not _is_run(run, "rendering", part):
                db.session.rollback()
                return "stale"
            db.session.rollback()
            outcome = _render(run, part)
    if outcome == "requeued":
        # The run is left as it is: the same part runs again shortly, and
        # the run follows that task.
        task_id = _dispatch_render(run_id, part,
                                   countdown=RENDER_RETRY_SECONDS)
        _fresh(run)
        if _is_run(run, "rendering", part):
            _put(run, task_id=task_id)
        db.session.commit()
    if outcome == "partial":
        task_id = _dispatch_render(run_id, part + 1)
        _fresh(run)
        if _is_run(run, "rendering", part + 1):
            _put(run, task_id=task_id)
        db.session.commit()
    return outcome


class _Slice:
    """The windows rendered since the last submission: the entries in
    order (sent or not), the requests to send, and for each request what
    its render read (``reads``: {custom_id: (the ids of every entry whose
    text the window carries, quoted ones included; when its render
    began)}, in memory only, for ``_Pass.unchanged``)."""

    def __init__(self, max_bytes):
        self.max_bytes = max_bytes
        self.clear()

    def clear(self):
        self.entries = []
        self.requests = []
        self.reads = {}
        self.size = 0

    def add(self, entry, request=None, read=None):
        self.entries.append(entry)
        if request is not None:
            self.requests.append(request)
            self.size += self._bytes(request)
            if read is not None:
                self.reads[request["custom_id"]] = read

    def replace(self, request, read):
        """A window's request rendered again (the same custom id)."""
        cid = request["custom_id"]
        for i, old in enumerate(self.requests):
            if old["custom_id"] == cid:
                self.size += self._bytes(request) - self._bytes(old)
                self.requests[i] = request
        self.reads[cid] = read

    @staticmethod
    def _bytes(request):
        import json
        return len(json.dumps(request, ensure_ascii=False).encode("utf-8"))

    @property
    def full(self):
        return self.size >= self.max_bytes


def _flush(run, sl, provider, keys, cursor=None, check=None):
    """Send the slice's requests in one Batch submission and record its
    entries on the run, the batch registered for deletion in the same
    commit. ``check``: called right before the requests go out; a sentence
    from it stops them (``check_run`` and the profile's provider check).
    Returns None, or a sentence when the check or the provider refused
    (the run then fails; the slice is not sent)."""
    from backend.utils.llm_batch import batch_submit
    if not sl.entries:
        return None
    batch = None
    if sl.requests:
        refused = check() if check is not None else None
        if refused:
            return refused
        submitted = batch_submit({provider: sl.requests}, keys,
                                 phase="intentions_windows")
        if len(submitted) != 1:
            return ("The provider did not take the windows (see the "
                    "server's log). Start the run again.")
        key, batch_id = next(iter(submitted.items()))
        batch = {"key": key, "id": batch_id}
        for entry in sl.entries:
            if entry.get("custom_id"):
                entry["key"], entry["batch"] = key, batch_id
    stopped = _record_slice(run, sl.entries, batch, cursor)
    sl.clear()
    return stopped


def _record_slice(run, entries, batch, cursor):
    """The slice's windows and its batch on the run (the batch registered
    for deletion in the same commit). Returns None, or STOPPED when the
    run ended while the slice went out (the admin's cancel, its draft
    deleted): the batch is not added to it but cancelled and closed, so
    what ran is costed and it is then deleted at the provider. A run
    deleted meanwhile (its account purged) has its batch dropped, and
    the error raised."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    try:
        step = _fresh(run)
    except Exception as e:  # noqa: BLE001 - the run was deleted meanwhile
        soft_limit.reraise(e)
        db.session.rollback()
        if batch is not None:
            # Nobody will read it: cancelled and dropped, not left behind.
            drop_batches({"batches": [batch]})
            db.session.commit()
        raise
    if run.state != RUNNING:
        if batch is not None:
            _cancel_kept([(batch["key"], batch["id"])])
            _add_closing(run, [dict(batch, kind="window")])
        db.session.commit()
        logger.info("Intentions run %s ended while a slice went out; its "
                    "batch is cancelled", run.id)
        return STOPPED
    values = {"windows": list(step.get("windows") or []) + entries}
    if batch is not None:
        values["batches"] = list(step.get("batches") or []) + [batch]
        abd.register(batch["key"], batch["id"], abd.INTENTIONS_RUN_SOURCE)
    if cursor is not None:
        values["cursor"] = _iso(cursor)
    _put(run, **values)
    db.session.commit()
    return None


def still_running(run):
    """Whether the run is still under way, read again from the database:
    the admin's cancel or a deleted draft ends it from another
    process."""
    db.session.refresh(run, ["state"])
    return run.state == RUNNING


def check_run(run, user):
    """The account's rule and the run's models, with the account read
    again from the database: (models, cross, merge) while the run may go
    on, else Refused with the sentence that ends it. The windows' model
    must be the run's own, the writing still tweets alone when the run
    started so; the merge model may change within its provider (it is
    resolved again when the merge is sent, ``merge_model_now``). Called
    before each part renders and again before each slice of windows is
    sent, as a profile pass checks again before each slice: a part renders
    for up to PROFILE_WINDOW_RENDER_SECONDS, and the account may change
    meanwhile."""
    if user is not None:
        # Its record as it is now, not as this part first read it.
        db.session.expire(user)
    step = _step(run)
    sentence = refusal(user, run.letter_draft_id,
                       read_at=_dt(step.get("read_at")))
    if sentence is not None:
        raise Refused(sentence)
    models, cross, merge = models_for(user)
    if models.version != (step.get("models") or {}).get("windows"):
        raise Refused(MODELS_CHANGED)
    if step.get("tweets_only") and not tweets_only(user):
        raise Refused(WRITING_CHANGED)
    return models, cross, _same_provider(step, merge)


def _render_ready(run, part):
    """The checks before a part renders (``check_run``), and for the first
    part the time the writing is read from. The account is marked as a
    profile pass marks it when its entries are not public-only. Returns
    (user, models, cross), or the outcome of a failure."""
    from backend.tasks import profile_windows as pw
    user = _account(run)
    if not still_running(run):
        return _fail(run, STOPPED)
    try:
        models, cross, _merge = check_run(run, user)
    except Refused as e:
        return _fail(run, str(e), out="close")
    if not user.profile_private_read:
        pw.note_private_read(user)
    _fresh(run)
    if part == 0:
        # When the writing was read: "Delete all my content" after it
        # drops the result (tasks/intentions._save, #590).
        _put(run, read_at=_iso(_now()))
    db.session.commit()
    return user, models, cross


class _Pass:
    """One part of a run's rendering, as a profile pass renders its
    windows (profile_windows._render_windows): the version model's cap and
    the account's tokens per unit size the windows, every window is cut
    from the pass's one read of the writing (_PassScope), and the
    profile's _Submission decides what may go out."""

    def __init__(self, run, user, models, cross, cursor):
        from backend.tasks import profile_windows as pw
        from backend.utils.chunk_plan import max_units_for_cap
        self.pw = pw
        self.run = run
        self.user, self.models = user, models
        self.cursor = cursor
        self.keys = _keys()
        self.provider, _api = pw._batch._provider_and_model(models.version)
        self.template = prompt_text(
            PROMPT_FILES[_variant(_step(run))]["window"])
        self.cap = pw._cap(models.version)
        self.rho = pw._exports.tokens_per_unit(user, models.version)
        self.max_units = max_units_for_cap(self.cap, self.rho)
        self.scope = pw._PassScope(user, [cursor])
        self.sub = submission(user, models, cross,
                              read_at=_dt(_step(run).get("read_at")))
        self.deadline = time.monotonic() + int(_setting(
            "PROFILE_WINDOW_RENDER_SECONDS", pw.DEFAULT_RENDER_SECONDS))
        self.slice = _Slice(int(_setting("PROFILE_BATCH_MAX_BYTES",
                                         pw.DEFAULT_BATCH_MAX_BYTES)))
        self.n = len(_step(run).get("windows") or [])
        self.rendered = 0
        # The sentence of a check that refused a token count inside
        # fit_window (``_may_count``).
        self.refused = None

    def blocked(self, start, end):
        """A range the provider's filter blocked for the profile: not sent
        again (profile_windows.cut_around_blocked); the merge is told."""
        if self.scope.units(start, end) > 0:
            self.n += 1
            self.slice.add({"n": self.n, "after": _iso(start),
                            "cutoff": _iso(end), "skipped": "blocked"})

    def may_send(self):
        """None while the run may send to the windows' provider, else the
        sentence that ends it; before each window's token count and in
        each slice's check. The run must still be under way (the admin's
        cancel or a deleted draft ends it from another process); the
        account's own provider, read again, must be the one the part
        started with (``_Submission.own`` is fixed for the part, so a
        switch is caught here, before anything more goes to the old one);
        then the profile's own check (``may_send``)."""
        from backend.tasks.intentions import model_for_user
        if not still_running(self.run):
            return STOPPED
        # A deletion request stops the run before anything more of the
        # writing goes out, a token count included.
        if deletion_requested(self.user.id,
                              _dt(_step(self.run).get("read_at"))):
            return DELETION
        db.session.expire(self.user, ["preferred_model"])
        try:
            own = _provider(model_for_user(self.user))
        except RuntimeError:
            return NO_MERGE_MODEL
        if own != self.sub.own:
            return PROVIDER_CHANGED
        return may_send(self.sub, self.provider, self.user.id)

    def _may_count(self):
        """fit_window's question before each token count of a window (a
        window over the cap is rendered smaller and counted again): the
        same check as before the window (``may_send``), its sentence kept
        in ``refused`` for the caller."""
        self.refused = self.may_send()
        return self.refused is None

    def _fit(self, cur, budget, end):
        """(fit_window's result, when its render began), the check asked
        before each token count."""
        rendered_at = _now()
        return self.pw.fit_window(
            self.user, self.models.version, self.keys, self.cap, cur,
            budget, end, lambda chunk: window_prompt(self.template, chunk),
            self.rho, scope=self.scope,
            may_count=self._may_count), rendered_at

    def _request(self, cid, prompt):
        request = self.pw._request(self.models, self.models.version, cid, [
            {"role": "user", "content": [{"type": "text", "text": prompt}]}])
        # Which Loore account the request is for (its safety identifier
        # at OpenAI), as for every batch request.
        request["user_id"] = self.user.id
        return request

    def window(self, cur, end):
        """The next window after ``cur``, sized by the planner and fitted
        to the cap, added to the slice. Returns where it ends, or None
        when nothing renders after ``cur`` or a check before a token
        count refused (``refused`` then holds its sentence)."""
        from backend.utils.chunk_plan import next_window_budget
        pw, models = self.pw, self.models
        _k, _size, budget = next_window_budget(
            self.scope.units(cur, end), max_units=self.max_units)
        fitted, rendered_at = self._fit(cur, budget, end)
        if fitted is None or self.refused:
            return None
        chunk, prompt, tokens, fits = fitted
        self.n += 1
        self.rendered += 1
        entry = {
            "n": self.n, "after": _iso(cur),
            "cutoff": _iso(chunk["latest_node_created_at"]),
            "first": _iso(chunk.get("earliest_node_created_at")),
            "last": _iso(chunk.get("latest_node_created_at")),
            "posts": chunk.get("node_count") or 0,
            "units": chunk.get("unit_count") or 0,
        }
        if not fits:
            # One entry larger than the model's cap: never cut, never sent
            # (as a profile window).
            entry["skipped"] = "over_cap"
            self.slice.add(entry)
            pw._report("Intentions window over the version model's cap",
                       user_id=self.user.id, run=self.run.id,
                       start=entry["after"], end=entry["cutoff"],
                       model=models.version, tokens=tokens, cap=self.cap)
        else:
            cid = f"intw-{self.run.id}-{self.n}"
            entry["custom_id"] = cid
            self.slice.add(entry, self._request(cid, prompt),
                           read=(pw.rows_read(chunk), rendered_at))
        return chunk["latest_node_created_at"]

    def unchanged(self):
        """Before a slice goes out: a window holding an entry that may no
        longer be read since its render began (profile_windows
        .changed_windows: deleted, marked AI usage None or made private
        since, an entry its text quotes included; one query for the
        slice) is rendered again over its own range, up to its cutoff,
        without that entry, and counted again (``_may_count`` before each
        count). At most ENTRY_RERENDERS times; then, or when a window
        holds nothing readable any more, the run fails and nothing of the
        slice is sent. Returns None, or the sentence that ends the run."""
        for attempt in range(ENTRY_RERENDERS + 1):
            cids = list(self.slice.reads)
            flags = self.pw.changed_windows(
                self.user.id, [self.slice.reads[c] for c in cids])
            changed = [c for c, flag in zip(cids, flags) if flag]
            if not changed:
                return None
            if attempt == ENTRY_RERENDERS:
                break
            logger.info("Intentions run %s: %d window(s) hold an entry that "
                        "changed after they were rendered; rendering them "
                        "again", self.run.id, len(changed))
            # The commit expires what the session loaded, so the render
            # reads the entries as they are now (as the one-call path did).
            db.session.commit()
            for cid in changed:
                sentence = self._rerender(cid)
                if sentence:
                    return sentence
        return ENTRIES_CHANGED

    def _rerender(self, cid):
        """The window ``cid`` rendered again over its own range (after its
        start, up to its cutoff, inclusive), its request and what it read
        replaced in the slice; its start and cutoff stay, so the windows
        still meet. Returns None, or the sentence that ends the run."""
        entry = next(e for e in self.slice.entries
                     if e.get("custom_id") == cid)
        after, cutoff = _dt(entry.get("after")), _dt(entry.get("cutoff"))
        # Read through the pass's scope, which reads the writing again
        # when the account's rows changed since its last read.
        if self.scope.units(after, cutoff) <= 0:
            return ENTRIES_CHANGED
        budget = max(self.max_units, int(entry.get("units") or 0), 1)
        fitted, rendered_at = self._fit(after, budget, cutoff)
        if self.refused:
            return self.refused
        if fitted is None or not fitted[3]:
            return ENTRIES_CHANGED
        chunk, prompt, _tokens, _fits = fitted
        entry.update(
            first=_iso(chunk.get("earliest_node_created_at")),
            last=_iso(chunk.get("latest_node_created_at")),
            posts=chunk.get("node_count") or 0,
            units=chunk.get("unit_count") or 0)
        self.slice.replace(self._request(cid, prompt),
                           (self.pw.rows_read(chunk), rendered_at))
        return None

    def check(self):
        """None while the run may go on, else the sentence that ends it,
        before each slice goes out: the run still under way, ``check_run``
        (the account's rule, a deletion request, the models), then
        ``may_send`` (the account's provider read again, the profile's
        provider check), then ``unchanged`` (no window sent with an entry
        that may no longer be read)."""
        if not still_running(self.run):
            return STOPPED
        try:
            check_run(self.run, self.user)
        except Refused as e:
            return str(e)
        return self.may_send() or self.unchanged()

    def flush(self, cursor=None):
        return _flush(self.run, self.slice, self.provider, self.keys,
                      cursor=cursor, check=self.check)


def _render(run, part):
    from backend.tasks import profile_windows as pw
    ready = _render_ready(run, part)
    if isinstance(ready, str):
        return ready
    user, models, cross = ready
    p = _Pass(run, user, models, cross, _dt(_step(run).get("cursor")))
    for blocked, start, end in pw.cut_around_blocked(
            p.cursor, None, pw.blocked_ranges(user.id)):
        if blocked:
            p.blocked(start, end)
            continue
        outcome = _render_piece(p, part, start, end)
        if outcome:
            return outcome
    refused = p.flush()
    if refused:
        return _fail(run, refused, out="close")
    return _windows_sent(run, models)


def _render_piece(p, part, start, end):
    """The windows of one piece of the writing (start, end], oldest first.
    Returns None when the piece is done, else the outcome that ends this
    part: a refused submission, or the render budget used."""
    cur = start
    while p.scope.units(cur, end) > 0:
        if p.rendered and time.monotonic() > p.deadline:
            # More to read and the budget used (after at least one window
            # of this part, so every part moves the run on).
            return _continue(p, part, cur)
        refused = p.may_send()
        if not refused:
            cutoff = p.window(cur, end)
            # A check before one of the window's token counts refused.
            refused = p.refused
        if refused:
            if refused == WITHDRAWN:
                # The account's own sentence when its rule is what changed
                # (a person signed in, a yes withdrawn, AI usage None).
                refused = p.check() or refused
            return _fail(p.run, refused, out="close")
        if cutoff is None:
            break
        cur = cutoff
        if p.slice.full:
            refused = p.flush(cursor=cur)
            if refused:
                return _fail(p.run, refused, out="close")
        if end is not None and cur >= end:
            break
    return None


def _windows_sent(run, models):
    """Every window rendered and sent: the run waits for them. A run with
    none sent fails."""
    step = _fresh(run)
    if run.state != RUNNING:
        db.session.rollback()
        return "stopped"
    windows = step.get("windows") or []
    sent = [w for w in windows if w.get("custom_id")]
    if not sent:
        db.session.rollback()
        return _fail(run, (
            "There was nothing to read: the account has no writing a model "
            "may read." if not windows else
            "No window could be sent: each was blocked or too large."),
            out="close")
    not_read = len(windows) - len(sent)
    merge = (step.get("models") or {}).get("merge")
    note = (f"{len(sent)} window{'s' if len(sent) != 1 else ''} sent to "
            f"{models.version} through the Batch API; the merge on {merge} "
            f"follows when they are back.")
    if not_read:
        note += f" {not_read} not read (the provider's filter or size)."
    _put(run, phase="windows", note=note, cursor=None)
    db.session.commit()
    logger.info("Intentions run %s: %d windows sent (%d not read)", run.id,
                len(sent), not_read)
    return "sent"


def _continue(p, part, cursor):
    """The render budget is used: what was rendered is sent, and the run
    records where the next part starts (``render`` queues it)."""
    refused = p.flush(cursor=cursor)
    if refused:
        return _fail(p.run, refused, out="close")
    _fresh(p.run)
    if p.run.state != RUNNING:
        db.session.rollback()
        return "stopped"
    _put(p.run, part=part + 1, cursor=_iso(cursor))
    db.session.commit()
    logger.info("Intentions run %s: render budget used; part %d follows",
                p.run.id, part + 1)
    return "partial"


# ── The beat ────────────────────────────────────────────────────────────

def _timed_out(run):
    return run.started_at is not None and _now() - run.started_at \
        > STEP_TIMEOUT


def _runs_to_look_at():
    """The ids of the runs the beat looks at: under way, or closing."""
    from sqlalchemy import or_
    from backend.models import IntentionsRun
    return [i for (i,) in db.session.query(IntentionsRun.id).filter(or_(
        IntentionsRun.state == RUNNING,
        IntentionsRun.closing_since.isnot(None))).order_by(IntentionsRun.id)]


def poll():
    """The beat's pass (tasks/intentions_windows.poll_intentions_runs):
    each run under way is moved on (``advance``), and the cancelled
    batches of an ended run are collected for their costs and deleted
    (``collect_closing``). A run whose look fails is logged, and the pass
    goes on to the next one."""
    from backend.utils import soft_limit
    counts = {}
    for run_id in _runs_to_look_at():
        try:
            run = run_of(run_id)
            outcome = None
            if run is not None and run.state == RUNNING:
                outcome = advance(run)
            elif run is not None:
                outcome = collect_closing(run)
            if outcome:
                counts[outcome] = counts.get(outcome, 0) + 1
        except Exception as e:  # noqa: BLE001 - the next pass tries again
            soft_limit.reraise(e)
            try:
                db.session.rollback()
            except Exception as again:  # noqa: BLE001 - the next run
                soft_limit.reraise(again)
            logger.exception("Intentions run %s: look failed", run_id)
            counts["failed_looks"] = counts.get("failed_looks", 0) + 1
    return counts


def advance(run):
    """The beat's look at one run: its timeout, then the phase's work.
    Provider calls happen here and in the task only, never in a page's
    request. One look at a time per run (a run lock). Returns a short
    status, or None when the run is not under way."""
    from backend.utils import run_locks
    if run is None or run.state != RUNNING:
        return None
    with run_locks.single_run(_lock_key(run.id), LOCK_SECONDS) as mine:
        if not mine:
            return "busy"
        step = _fresh(run)
        db.session.rollback()
        if run.state != RUNNING:
            return None
        if _timed_out(run):
            hours = int(STEP_TIMEOUT.total_seconds() // 3600)
            return _fail(run, (
                f"The run has not ended {hours} hours after it started; "
                f"what it still had out was cancelled. Start the run "
                f"again."), out="drop")
        phase = step.get("phase")
        if phase == "rendering":
            return _check_render(run, step)
        if phase == "windows":
            return _collect_windows(run, step)
        if phase == "merge":
            return _collect_merge(run, step)
        return None


def collect_closing(run):
    """The batches an ended run cancelled and kept (``closing``): once
    every one has ended at the provider, each result that ran is costed
    on the account (a window's as ``intentions_window``, the merge's as
    ``intentions_infer``, at the batch price; nothing of a result is kept)
    and the batches are deleted at the provider (an OpenAI batch's input,
    output and error files; an Anthropic batch). Batches that have not
    ended STEP_TIMEOUT after the run started closing are dropped without
    cost rows. Returns a short status. Commits."""
    from backend.models import APICostLog
    from backend.utils import run_locks, soft_limit
    from backend.utils.cost import llm_cost_log_fields
    with run_locks.single_run(_lock_key(run.id), LOCK_SECONDS) as mine:
        if not mine:
            return "busy"
        step = _fresh(run)
        # What the run's own collection costed already (a cancel just
        # after it) is neither read nor costed again; its collector deletes
        # it.
        closing = [c for c in step.get("closing") or []
                   if not step.get(COSTED.get(c.get("kind"), ""))]
        if not closing:
            _put(run, closing=[])
            run.closing_since = None
            db.session.commit()
            return None
        db.session.rollback()
        overdue = (run.closing_since is not None
                   and _now() - run.closing_since > STEP_TIMEOUT)
        keys = _keys()
        try:
            # Every closing batch was cancelled by Loore: requests that
            # never ran are expected (logged as Loore's cancel).
            read = _read_windows(closing, keys,
                                 cancelled={c.get("id") for c in closing})
        except Exception as e:  # noqa: BLE001 - the next look tries again
            soft_limit.reraise(e)
            logger.warning("Intentions run %s: closing batches not read "
                           "(%s)", run.id, type(e).__name__)
            read = None
        if read is None and not overdue:
            return "closing"
        if read is None:
            drop_batches({"closing": closing})
            _fresh(run)
            _put(run, closing=[])
            run.closing_since = None
            db.session.commit()
            logger.warning("Intentions run %s: closing batches did not end; "
                           "dropped without cost rows", run.id)
            return "closing dropped"
        results, _blocked, collected = read
        models = step.get("models") or {}
        total, tokens = 0, 0
        for cid, result in results.items():
            merge = str(cid).startswith("intm-")
            model_id = models.get("merge" if merge else "windows")
            if not model_id:
                continue
            fields = llm_cost_log_fields(model_id, result, batch=True)
            db.session.add(APICostLog(
                user_id=run.user_id, model_id=model_id,
                request_type=("intentions_infer" if merge
                              else WINDOW_REQUEST_TYPE),
                request_ref=None if merge else _cost_ref(run), **fields))
            total += fields["cost_microdollars"]
            tokens += fields["input_tokens"] + fields["output_tokens"]
        step = _fresh(run)
        _put(run, closing=[],
             cost_microdollars=(step.get("cost_microdollars") or 0) + total,
             tokens=(step.get("tokens") or 0) + tokens)
        run.closing_since = None
        db.session.commit()
        _delete_collected(collected, keys)
        logger.info("Intentions run %s: %d cancelled batch(es) costed (%d "
                    "results) and deleted", run.id, len(closing),
                    len(results))
        return "closed"


def _check_render(run, step):
    """The rendering task as Celery reports it: a failure the task could
    not record itself, a task that ended without moving the run on, or
    one that gave no answer for a day."""
    state, info = (_task_state(step["task_id"]) if step.get("task_id")
                   else ("PENDING", None))
    if state == "FAILURE":
        return _fail(run, f"Reading the windows failed ({info}). Start the "
                          f"run again.", out="close")
    if state == "SUCCESS":
        return _fail(run, "Reading the windows ended without sending them. "
                          "Start the run again.", out="close")
    if state == "PENDING" and run.started_at is not None \
            and _now() - run.started_at > TASK_TIMEOUT:
        return _fail(run, "The task gave no answer for a day.", out="close")
    return "rendering"


def _log_window_costs(run, step, results):
    """One cost row per window that came back, on the account, at the
    batch price; once per run (``windows_costed``). Commits."""
    from backend.models import APICostLog
    from backend.utils.cost import llm_cost_log_fields
    if step.get("windows_costed"):
        return
    model_id = step["models"]["windows"]
    total, tokens = 0, 0
    for w in step.get("windows") or []:
        result = results.get(w.get("custom_id"))
        if result is None:
            continue
        fields = llm_cost_log_fields(model_id, result, batch=True)
        db.session.add(APICostLog(
            user_id=run.user_id, model_id=model_id,
            request_type=WINDOW_REQUEST_TYPE, request_ref=_cost_ref(run),
            **fields))
        total += fields["cost_microdollars"]
        tokens += fields["input_tokens"] + fields["output_tokens"]
    step = _fresh(run)
    _put(run, windows_costed=True,
         cost_microdollars=(step.get("cost_microdollars") or 0) + total,
         tokens=(step.get("tokens") or 0) + tokens)
    db.session.commit()


def _window_problem(result):
    if result.get("refused"):
        return "the model declined it"
    if result.get("truncated"):
        return "its list was cut off at the output limit"
    if not (result.get("content") or "").strip():
        return "its list came back empty"
    return None


def _delete_collected(collected, keys):
    from backend.utils import anthropic_batch_deletion as abd
    for results in collected:
        abd.delete_collected_batches(results, keys,
                                     abd.INTENTIONS_RUN_SOURCE)


def _read_windows(batches, keys, cancelled=()):
    """(results, blocked, collected) of the run's window batches once all
    of them have ended (their status read first, so nothing is downloaded
    while any runs), else None. ``cancelled``: the ids of batches Loore
    asked to cancel, with those marked so (``cancel_for_deletion``): that
    such a batch ended with requests that never ran is expected, and is
    logged as Loore's cancel, not as a provider failure
    (llm_batch.batch_check_and_collect)."""
    from backend.utils.llm_batch import (
        batch_check_and_collect, batch_ended, blocked_items, retrieve_batch)
    from backend.utils.user_purge import CANCEL_MARK
    ours = set(cancelled) | {b.get("id") for b in batches
                             if b.get(CANCEL_MARK)}
    known = {}
    for b in batches:
        batch = retrieve_batch(b["key"], b["id"], keys)
        if not batch_ended(b["key"], batch):
            return None
        known[b["id"]] = batch
    results, blocked, collected = {}, {}, []
    for b in batches:
        found, pending, _durations = batch_check_and_collect(
            {b["key"]: b["id"]}, keys, known=known,
            cancelled={b["id"]} & ours)
        if pending:
            return None
        results.update(found)
        blocked.update(blocked_items(found))
        collected.append(found)
    return results, blocked, collected


def _check_lists(windows, results, blocked):
    """The windows with the ones the provider's filter blocked marked not
    read, and a sentence per window without a usable list."""
    windows = [dict(w) for w in windows]
    problems = []
    for w in windows:
        cid = w.get("custom_id")
        if w.get("skipped") or not cid:
            continue
        result = results.get(cid)
        if result is None and cid in blocked:
            w["skipped"] = "blocked"
            continue
        problem = ("it did not come back" if result is None
                   else _window_problem(result))
        if problem:
            problems.append(f"window {w['n']}: {problem}")
    return windows, problems


def _collect_windows(run, step):
    """Every window batch ended: their costs logged, their lists checked,
    the account's rule checked again, the merge's input counted and the
    merge sent; the window batches are deleted then. While any batch
    runs, the account is read again (``refusal_now``): once its writing
    may no longer be read, the run ends with its sentence and its batches
    are cancelled and kept until what ran is costed (as the profile's
    advance cancels the batches of an account it finds so,
    profile_windows.cancel_dropped_batches); else it waits."""
    from backend.utils.user_purge import CANCEL_MARK
    keys = _keys()
    batches = step.get("batches") or []
    read = _read_windows(batches, keys)
    if read is None:
        sentence = refusal_now(run, _account(run))
        if sentence is not None:
            return _fail(run, sentence, out="close")
        return "waiting"
    results, blocked, collected = read
    _log_window_costs(run, step, results)
    step = _fresh(run)
    windows, problems = _check_lists(step.get("windows") or [], results,
                                     blocked)
    _put(run, windows=windows)
    db.session.commit()
    step = dict(step, windows=windows)
    user = _account(run)
    # A deletion of the writing requested meanwhile (or the account's rule
    # changed): the merge, made of lists read from that writing, is not
    # sent.
    sentence = refusal(user, run.letter_draft_id,
                       read_at=_dt(step.get("read_at")))
    if sentence is not None:
        outcome = _fail(run, sentence)
    elif any(b.get(CANCEL_MARK) for b in batches):
        # Loore cancelled them for a deletion requested since (and taken
        # back meanwhile): a window that never ran is not a provider's
        # failure.
        outcome = _fail(run, DELETION)
    elif problems:
        outcome = _fail(run, "Missing window lists (" + "; ".join(problems)
                        + "). Start the run again.")
    elif all(w.get("skipped") for w in windows):
        outcome = _fail(run, "No window was read (the provider's filter "
                             "declined every one).")
    else:
        lists = {cid: r.get("content") or "" for cid, r in results.items()}
        # Raises when the run is gone or the merge could not be recorded
        # (a merge that went out is cancelled then); the window batches
        # are left to the hourly sweep, which deletes them once no run
        # under way names them.
        outcome = _send_merge(run, step, user, windows, lists, keys)
    # Sent or not, nothing reads the window batches again: the lists are
    # in the merge's request at the provider, or the run has failed.
    _delete_collected(collected, keys)
    return outcome


def _merge_tokens(model_id, messages, keys):
    """The merge input's tokens: the provider's count (Anthropic's is free
    and exact), else the local estimate."""
    from backend.llm_providers import LLMProvider
    from backend.utils import soft_limit
    from backend.utils.tokens import approximate_token_count
    try:
        counted = LLMProvider.count_tokens(model_id, messages, keys)
    except Exception as e:  # noqa: BLE001 - the estimate decides then
        soft_limit.reraise(e)
        counted = None
    if counted:
        return counted
    return sum(approximate_token_count(m["content"][0]["text"])
               for m in messages)


def _send_merge(run, step, user, windows, lists, keys):
    """The merge as one request through the Batch API on the merge model
    (resolved again now, ``merge_model_now``), with the person's own lists
    as they are now (``own_lists``; what they are is recorded,
    intentions_versions.own_base, for the save) and the inferred ones they
    deleted, after its input is counted against the model's limit (nothing
    is cut to make it fit).

    The merge goes to the account's own provider, which the profile's
    provider check allows always, or, for an unused prepared account, to
    the provider of Peter's merge model, which that check asks about
    again; any provider the writing may not reach raises there and
    nothing goes out. Sent at most once: the run moves to "merge" (the
    merge's custom id, no batch id yet) in a commit before the request
    goes out, so a later look never sends it again. The accepted batch is then recorded
    on the run and registered for deletion in one commit; when that fails
    (the run was deleted meanwhile, a database error), the batch is
    cancelled and dropped (``_drop_unrecorded``) and the error raised,
    and the next look fails the run (``_collect_merge``). Returns "merge
    sent" or the outcome of a failure."""
    from flask import current_app
    from backend.tasks import profile_windows as pw
    from backend.tasks.intentions import token_limits
    from backend.utils import soft_limit
    from backend.utils.deleted_intentions import message as deleted_message
    from backend.utils.intentions_versions import own_base
    from backend.utils.llm_batch import (
        RESPONSES_ENDPOINT, anthropic_batch_submit_one, openai_batch_key,
        openai_batch_submit_one)
    try:
        model_id = merge_model_now(user, step)
    except Refused as e:
        return _fail(run, str(e))
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id)
    if not cfg:
        return _fail(run, f"The merge model {model_id} is not offered here.")
    models = pw.Models(provider=step.get("provider") or _provider(model_id),
                       version=step["models"]["windows"], merge=model_id)
    sub = submission(user, models, bool(step.get("cross")),
                     read_at=_dt(step.get("read_at")))
    refused = _merge_refusal(run, step, user, sub, cfg["provider"])
    if refused:
        return _fail(run, refused)
    base = own_base(user)
    own = own_lists(user)
    deleted = deleted_message(user)
    messages = merge_messages(
        windows, lists,
        merge_template(_variant(step), bool(own), bool(deleted)), own,
        deleted)
    limit, max_tokens = token_limits(model_id)
    tokens = _merge_tokens(model_id, messages, keys)
    if tokens > limit:
        return _fail(run, (
            f"The window lists come to about {tokens:,} tokens, more than "
            f"the {limit:,} {model_id} reads with room for its answer. "
            f"Nothing was sent to it."))
    # The account read again just before the merge goes out: its own
    # lists were read and the input counted since the check above.
    refused = _merge_refusal(run, step, user, sub, cfg["provider"])
    if refused:
        return _fail(run, refused)
    run_id = run.id
    custom_id = f"intm-{run_id}"
    sending = {"custom_id": custom_id, "submitted_at": _iso(_now()),
               "input_tokens": tokens, "own_lists": len(own),
               "own_base": base}
    fresh = _fresh(run)
    if run.state != RUNNING:
        # Cancelled (or its draft deleted) while the windows were read:
        # nothing is sent.
        db.session.rollback()
        return "stopped"
    _put(run, phase="merge", merge=sending,
         models=dict(fresh.get("models") or {}, merge=model_id))
    db.session.commit()
    try:
        if cfg["provider"] == "anthropic":
            key = "anthropic"
            batch_id = anthropic_batch_submit_one(
                keys.get("anthropic"), custom_id, cfg["api_model"], messages,
                max_tokens)
        elif cfg["provider"] == "openai":
            key = openai_batch_key(cfg["api_model"], RESPONSES_ENDPOINT)
            batch_id = openai_batch_submit_one(
                keys.get("openai"), custom_id, cfg["api_model"], messages,
                max_tokens, user_id=user.id)
        else:
            return _fail(run, f"No batch path for {model_id}.")
    except Exception as e:  # noqa: BLE001 - a sentence for the admin
        soft_limit.reraise(e)
        logger.exception("Intentions run %s: the merge was not submitted",
                         run_id)
        return _fail(run, f"The merge request was refused "
                          f"({type(e).__name__}). Start the run again.")
    merge = dict(sending, key=key, id=batch_id)
    sent = sum(1 for w in step.get("windows") or [] if not w.get("skipped"))
    note = (f"{sent} window list{'s' if sent != 1 else ''} back "
            f"(${_usd(step.get('cost_microdollars'))}); the merge was sent to "
            f"{model_id}")
    note += (f" with {len(own)} list{'s' if len(own) != 1 else ''} of the "
             f"person's own." if own else ".")
    _record_merge(run, run_id, merge, note=note)
    logger.info("Intentions run %s: merge submitted (%s, %d own lists)",
                run_id, batch_id, len(own))
    return "merge sent"


def _merge_refusal(run, step, user, sub, provider):
    """None while the merge may go to *provider*, else the sentence that
    ends the run; before its token count and again before its request.
    The account read again: its rule (``refusal_now``: AI usage None, a
    deletion requested, the account being deleted...), its model still
    of the provider the run started with (``merge_model_now``), then the
    profile's check (``may_send``: ``reading_refused``, ``provider_now``
    and the providers its writing may reach)."""
    sentence = refusal_now(run, user)
    if sentence is not None:
        return sentence
    try:
        merge_model_now(user, step)
    except Refused as e:
        return str(e)
    return may_send(sub, provider, user.id)


def _record_merge(run, run_id, merge, note):
    """The accepted merge batch on the run and registered for deletion,
    in one commit (the window batches forgotten: they are deleted next).
    When that fails, the batch is cancelled and dropped, and the error
    raised."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    try:
        _fresh(run)
        abd.register(merge["key"], merge["id"], abd.INTENTIONS_RUN_SOURCE)
        _put(run, batches=[], merge=merge, note=note)
        db.session.commit()
    except Exception as e:  # noqa: BLE001 - the run is gone, or the DB
        soft_limit.reraise(e)
        db.session.rollback()
        logger.warning("Intentions run %s: the merge %s could not be "
                       "recorded (%s); it is cancelled", run_id,
                       merge["id"], type(e).__name__)
        _drop_unrecorded(merge)
        raise


def _drop_unrecorded(merge):
    """A merge batch nobody will collect (its record was not saved):
    cancelled and dropped as ``drop_batches`` drops a run's batches. The
    cancel needs no database; should its registration for deletion fail
    too, the batch id is logged."""
    from backend.utils import soft_limit
    try:
        drop_batches({"merge": merge})
        db.session.commit()
    except Exception as e:  # noqa: BLE001 - logged with the batch id
        soft_limit.reraise(e)
        db.session.rollback()
        logger.error("Intentions merge batch %s (%s) was not registered for "
                     "deletion (%s); delete it by hand", merge.get("id"),
                     merge.get("key"), type(e).__name__)


def _delete_merge_batch(merge, keys):
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils.llm_batch import delete_openai_batch_files_by_id
    if merge.get("key") == "anthropic":
        abd.delete_now([merge["id"]], abd.INTENTIONS_RUN_SOURCE)
    elif merge.get("id"):
        delete_openai_batch_files_by_id(keys.get("openai"), merge["id"])


def _collect_merge(run, step):
    """The merge's batch: nothing while it runs, but the account read
    again (``refusal_now``: once its writing may no longer be read, the
    run ends and the merge is cancelled and kept until what ran is
    costed); a failure as a sentence (a merge Loore cancelled for a
    deletion, ``cancel_for_deletion``, is not the provider's failure);
    else the list saved (``_save_merge``) and the batch deleted."""
    from backend.utils.llm_batch import (
        BatchItemCancelled, BatchItemFailed, anthropic_batch_collect_one,
        openai_batch_collect_one)
    from backend.utils.user_purge import CANCEL_MARK
    merge = step.get("merge") or {}
    if not merge.get("id"):
        # The merge was being sent and its batch never recorded (the
        # record failed, and the batch was cancelled then, or the beat
        # was stopped mid-send): it is not sent again.
        return _fail(run, "The merge's batch was not recorded when it was "
                          "sent, so it cannot be collected (it was "
                          "cancelled where that was possible). Start the "
                          "run again.")
    keys = _keys()
    try:
        if merge.get("key") == "anthropic":
            _status, resp = anthropic_batch_collect_one(
                keys.get("anthropic"), merge["id"], merge["custom_id"])
        else:
            _status, resp = openai_batch_collect_one(
                keys.get("openai"), merge["id"], merge["custom_id"])
    except BatchItemFailed as e:
        sentence = None
        if isinstance(e, BatchItemCancelled):
            # Cancelled before it ran (not billed): by Loore, when the
            # merge is marked so or the account refuses now.
            sentence = refusal_now(run, _account(run)) or (
                DELETION if merge.get(CANCEL_MARK) else None)
        logger.warning("Intentions run %s: merge %s %s (%s)", run.id,
                       merge.get("id"),
                       "cancelled by Loore" if sentence else "failed",
                       type(e).__name__)
        _delete_merge_batch(merge, keys)
        return _fail(run, sentence or (
            "The merge did not come back from the provider (the batch "
            "item failed). Start the run again."))
    if resp is None:
        sentence = refusal_now(run, _account(run))
        if sentence is not None:
            return _fail(run, sentence, out="close")
        return "waiting"
    outcome = _save_merge(run, step, resp)
    _delete_merge_batch(merge, keys)
    return outcome


KEPT = ("The person saved their intentions while the merge was out, so "
        "their version stays current and this run's list was not saved "
        "(its cost is logged). Start the run again to merge their new "
        "version.")


def _save_merge(run, step, resp):
    """The merge's list saved (tasks/intentions._save: a new version, its
    cost row; nothing saved after "Delete all my content"), the account's
    rule checked once more first. A version of the person's saved since
    the merge read theirs is kept, and this list is not saved: the run
    ends "kept". A declined, cut-off or empty answer saves nothing; its
    cost is logged."""
    from backend.llm_providers import EmptyTruncatedOutputError
    from backend.tasks import intentions as it
    from backend.utils.cost import calculate_llm_cost_microdollars
    model_id = step["models"]["merge"]
    in_t = resp.get("input_tokens", 0) or 0
    out_t = resp.get("output_tokens", 0) or 0
    cost = calculate_llm_cost_microdollars(model_id, in_t, out_t, batch=True)
    total = (step.get("cost_microdollars") or 0) + cost
    _fresh(run)
    # Costed here, once: a cancel that closes the merge's batch does not
    # cost it again (``collect_closing``).
    _put(run, cost_microdollars=total, merge_costed=True,
         tokens=(step.get("tokens") or 0) + in_t + out_t)
    ended = run.state != RUNNING
    db.session.commit()
    user = _account(run)
    if user is None:
        return _fail(run, "The account is gone.")
    if ended:
        # Cancelled (or its draft deleted) while the merge was out: its
        # cost is logged, nothing is saved.
        it._add_cost_log(user, model_id, in_t, out_t, batch=True)
        db.session.commit()
        return "stopped"
    sentence = refusal(user, run.letter_draft_id,
                       read_at=_dt(step.get("read_at")))
    if sentence is not None:
        it._add_cost_log(user, model_id, in_t, out_t, batch=True)
        db.session.commit()
        return _fail(run, sentence)
    try:
        it._refuse_empty_truncated(user, model_id, resp, batch=True)
    except EmptyTruncatedOutputError as e:
        return _fail(run, "The merge model declined to write the list."
                     if e.refused else
                     "The merge was cut off before it wrote anything.")
    if not (resp.get("content") or "").strip():
        it._add_cost_log(user, model_id, in_t, out_t, batch=True,
                         refused=True)
        db.session.commit()
        return _fail(run, "The merge came back empty; nothing was saved.")
    saved = it._save(
        user, model_id, resp["content"], in_t, out_t,
        (step.get("tokens") or 0) + in_t + out_t, batch=True,
        read_at=_dt(step.get("read_at")),
        own_base=(step.get("merge") or {}).get("own_base"))
    if saved.get("on_hold"):
        return _fail(run, "The account's writing was deleted while the run "
                          "was out; nothing was saved.")
    if saved.get("kept_user_edit"):
        return _fail(run, KEPT, state="kept")
    sent = sum(1 for w in step.get("windows") or [] if not w.get("skipped"))
    note = (f"Saved as intentions version {saved['version']}: {sent} "
            f"window{'s' if sent != 1 else ''} on {step['models']['windows']}"
            f", merged by {model_id}, ${_usd(total)} in all.")
    if resp.get("truncated"):
        note += " The merge was cut off at its output limit; its end may be "\
                "missing."
    _fresh(run)
    _put(run, merge=None, batches=[], saved_version=saved["version"])
    _settle(run, "done", note=note)
    db.session.commit()
    logger.info("Intentions run %s: saved as version %s", run.id,
                saved["version"])
    return "saved"


# ── The letter screen's step (utils/letter_drafts) ──────────────────────

def is_windows_step(step):
    return (step or {}).get("path") == PATH


def run_of_step(step):
    """The run a letter draft's step names, or None (a step from before
    A.167 held its run itself)."""
    return run_of((step or {}).get("run")) if is_windows_step(step) else None


def legacy_step(step):
    """Whether a letter step is a run read in windows from before A.167,
    which kept its work on the draft."""
    return is_windows_step(step) and not (step or {}).get("run")


LEGACY = ("Loore was updated while this run was out, and runs now keep "
          "their work elsewhere; what it had out was cancelled. Start the "
          "step again.")


def public_step(step):
    """A letter draft's step as the screen shows it: the step's own
    state, times and sentences, with its run's phase, models, note,
    error and cost; never ids or the dates of the writing."""
    if not is_windows_step(step):
        return step
    out = {k: step[k] for k in ("state", "started_at", "finished_at",
                                "note", "error", "path") if k in step}
    run = run_of_step(step)
    if run is not None:
        view = public_view(run)
        for k in PUBLIC_KEYS + ("cost_usd",):
            if k in view:
                out[k] = view[k]
        if step.get("error"):
            out["error"] = step["error"]
    else:
        out["cost_usd"] = round((step.get("cost_microdollars") or 0)
                                / 1e6, 4)
    return out


def draft_running(draft):
    """The run under way that *draft*'s step names, or None."""
    step = dict((draft.steps or {}).get(STEP) or {})
    if step.get("state") != RUNNING:
        return None
    run = run_of_step(step)
    return run if run is not None and run.state == RUNNING else None


def withdraw_draft(draft):
    """A letter draft deleted, or its account purged: the run its step
    names, when the draft started it, is withdrawn (``withdraw``: its
    batches cancelled and costed, then deleted); a run the draft only
    joined (started on the Users tab) goes on. A step from before A.167
    has its own batches dropped. A step that was running fails. Returns
    how many batches there were. The caller commits."""
    from backend.utils import letter_drafts as ld
    step = dict((draft.steps or {}).get(STEP) or {})
    if not is_windows_step(step):
        return 0
    run = run_of_step(step)
    if run is not None:
        n = 0
        if run.letter_draft_id == draft.id:
            _fresh(run)
            n = withdraw(run)
    else:
        n = drop_batches(step)
        if n:
            ld._put_step(draft, STEP, batches=[], merge=None)
    if step.get("state") == RUNNING:
        ld._settle(draft, STEP, "failed", error="The run was withdrawn.")
    return n
