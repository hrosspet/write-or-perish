"""Intentions for a prepared account, read in windows (#846, A.157).

The letter screen's step 5, "Infer intentions" (utils/letter_drafts.py,
docs/experiments/FIRST-LETTERS.md, "The letter screen"). Peter's design,
2026-12-07:

1. **Windows on GPT-6 Luna.** The account's public posts are cut into
   windows by the profile pipeline's own planner (tasks/profile_windows:
   ``next_window_budget``'s equal split at the chunk target,
   ``fit_window`` at Luna's cap with Luna's tokens per unit, as a profile
   pass sizes Luna's windows; cut around the account's blocked ranges),
   and every window is read by GPT-6 Luna (``WINDOW_MODEL``), whatever
   the account's provider and also for an account loaded from the
   bucket: Peter's decision of 2026-12-07 ("same as what we evaluated"),
   for this step only. The windows read only the public posts of a
   prepared account nobody uses (``letter_drafts.source_refusal``), so
   this is the public-only route, not a switch of a person's provider;
   the profile pipeline's own choice (#687) is unchanged. Without Luna
   (no OpenAI key, the model not offered) the step is refused; no other
   model reads the windows. Each window lists every intention it gives
   evidence for, with the first and last date, the number of posts
   behind it and an ending only where a post says it ended
   (backend/prompts/intentions_window.txt). The windows are independent
   (nothing of one goes into another), so all of them go out at once,
   through the Batch API, in slices of PROFILE_BATCH_MAX_BYTES as a
   profile pass sends its windows.
2. **One merge on the account's frontier model, from the window results
   alone.** The model the admin's "Infer intentions" uses for the account
   (tasks/intentions.model_for_user: never another provider than the
   account's own), one request through the Batch API. Its input is the
   window lists, each under its dates and post count, and the merge
   prompt (backend/prompts/intentions_merge.txt); no post goes in. Each
   merged intention keeps a time stamp: the span of its evidence.
3. **Saved as the admin's "Infer intentions" saves** (tasks/intentions
   ._save): a new version of the "intentions" artifact with the tokens it
   cost, unless a version a person saved is current (the user's edit
   wins) or the writing was deleted while the run was out. The letter's
   input reads it unchanged (letter_drafts.intentions_text).

No rule depends on the number of windows.

The admin's "Infer intentions" on a user's page (one call over the whole
archive on the account's model) is unchanged; only this step uses the
windows.

State lives on the draft's step (``LetterDraft.steps["intentions"]``):
states, ids, dates, counts, model ids and sentences, never text. The
window lists are never stored in Loore: they stay at the provider until
the merge has been sent, and the beat reads them from there. Phases:

- "rendering": a background task (tasks/intentions_windows) plans and
  renders the windows and submits them. It renders for at most
  PROFILE_WINDOW_RENDER_SECONDS (the profile pass's budget) and queues
  itself again for the rest, from where it stopped. The privacy rule and
  the models are checked again before each part and before each slice is
  sent (``check_run``).
- "windows": the beat (letter_drafts.poll) waits until every window batch
  has ended, logs each window's cost on the account, checks the privacy
  rule again, resolves the merge model again (another provider's refuses
  the step), counts the merge's input against the merge model's limit
  and sends the merge; the window batches are deleted once it is sent.
- "merge": entered before the merge's request goes out, so it is sent at
  most once; the beat collects the merge, saves the list, logs its cost
  and deletes the batch.

A window without a usable list (failed, declined, cut off, empty) fails
the step, with the cost of what ran logged: the founder starts it again.
A window the provider's content filter blocked is not read and the merge
is told so, as a profile build skips such a window (Peter, 2026-11-04).
The step fails after STEP_TIMEOUT, and whatever is still out is
cancelled. Every Anthropic batch is registered for deletion when it is
sent (anthropic_batch_deletion.LETTER_INTENTIONS_SOURCE); an OpenAI
batch's files are deleted once it has been read, or when it is dropped.
"""
import hashlib
import logging
import os
import secrets
import time
from datetime import datetime, timedelta

from backend.extensions import db

logger = logging.getLogger(__name__)

STEP = "intentions"
PATH = "windows"
WINDOW_PROMPT_FILE = "intentions_window.txt"
MERGE_PROMPT_FILE = "intentions_merge.txt"
# The cost row of a window; the merge's is the admin inference's own
# ("intentions_infer", tasks/intentions._save), so the Users tab shows
# the list's state as for any inference run.
WINDOW_REQUEST_TYPE = "intentions_window"

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# A run that has not ended this long after its step started fails, and
# whatever it still has out is cancelled: the windows and the merge are
# two batch rounds of up to 24 hours each, as for the profile step
# (letter_drafts.PROFILE_STEP_TIMEOUT).
STEP_TIMEOUT = timedelta(hours=48)
# How long the lock on one draft's run is held at most: the rendering
# task's hard time limit (celery_app.TASK_TIME_LIMIT), and far more than
# one look by the beat takes.
LOCK_SECONDS = 3600
# The rate in a window's header: tweets a month, a month as 30.4 days
# (as the experiment's headers were written).
DAYS_A_MONTH = 30.4
# The model that reads every window, for every prepared account (Peter,
# 2026-12-07: "same as what we evaluated"; the experiment read its
# windows with it). Never replaced by another model.
WINDOW_MODEL = "gpt-6-luna"

PUBLIC_KEYS = ("state", "started_at", "finished_at", "note", "error",
               "path", "phase", "models")

# What the merge reads in place of a window that was not read.
NOT_READ = {
    "blocked": ("[This window was not read: the provider's content filter "
                "declined it, so it has no list. Its period gives no "
                "evidence either way.]"),
    "over_cap": ("[This window was not read: a single post in it is longer "
                 "than the model reads at once, so it has no list. Its "
                 "period gives no evidence either way.]"),
}

STARTED_NOTE = "Reading the public posts into windows."


class Refused(Exception):
    """The run can't go ahead: a sentence for the founder."""


# ── Small helpers ───────────────────────────────────────────────────────

def _now():
    return datetime.utcnow()


def _iso(value):
    return value.isoformat() if value is not None else None


def _dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")
                                      ).replace(tzinfo=None)
    except ValueError:
        return None


def _day(value):
    value = _dt(value) if isinstance(value, str) else value
    return value.strftime("%Y-%m-%d") if value is not None else "the start"


def _usd(micro):
    return round((micro or 0) / 1e6, 2)


def _step(draft):
    return dict((draft.steps or {}).get(STEP) or {})


def is_windows_step(step):
    return (step or {}).get("path") == PATH


def running(draft):
    """Whether *draft*'s intentions step is a run of this path under
    way."""
    step = _step(draft)
    return is_windows_step(step) and step.get("state") == "running"


def public_step(step):
    """The step as the screen shows it: its state, times, sentences,
    phase and models; never the ids, the dates or the confirmation."""
    if not is_windows_step(step):
        return step
    out = {k: step[k] for k in PUBLIC_KEYS if k in step}
    out["cost_usd"] = round((step.get("cost_microdollars") or 0) / 1e6, 4)
    return out


def _lock_key(draft_id):
    return f"letter-intentions:{draft_id}"


def _fresh(draft):
    """The draft's steps read again, its row locked until the commit
    (letter_drafts.fresh_steps)."""
    from backend.utils import letter_drafts as ld
    ld.fresh_steps(draft)
    return _step(draft)


def _put(draft, **values):
    from backend.utils import letter_drafts as ld
    return ld._put_step(draft, STEP, **values)


def _keys():
    """The provider keys batch jobs use (the "chat" keys, with the batch
    key for OpenAI where one is set), as the admin's Infer intentions."""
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


# ── The prompts ─────────────────────────────────────────────────────────
# In git with the other prompts and not on the Prompts page (they are not
# in utils/prompts.PROMPT_DEFAULTS), as the public intentions prompt.

def _prompt_path(name):
    from backend.utils.prompts import PROMPTS_DIR
    return os.path.join(PROMPTS_DIR, name)


def prompt_text(name):
    with open(_prompt_path(name), encoding="utf-8") as f:
        return f.read()


def prompt_versions():
    """{window, merge}: the first 12 hex digits of each prompt file's
    SHA-256, so a run says which prompts it read with."""
    return {kind: hashlib.sha256(prompt_text(name).encode("utf-8"))
            .hexdigest()[:12]
            for kind, name in (("window", WINDOW_PROMPT_FILE),
                               ("merge", MERGE_PROMPT_FILE))}


def window_prompt(template, chunk):
    """The window prompt over one rendered window: its first and last
    day, then the window's text as a profile window gets it
    (exports.chunk_content_for_prompt). The text goes in last, so nothing
    in a post is read as a placeholder."""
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


def merge_messages(windows, lists, template):
    """The merge's input: one message per window, oldest first (its label,
    a blank line, its list, or what stands for a window not read), then
    the merge prompt with the number of windows and the archive's first
    and last day. ``lists``: {custom_id: the window's text}."""
    messages = []
    for w in windows:
        if w.get("skipped"):
            body = NOT_READ.get(w["skipped"], NOT_READ["blocked"])
        else:
            body = (lists.get(w.get("custom_id")) or "").strip()
        messages.append({"role": "user", "content": [
            {"type": "text", "text": f"{window_label(w)}\n\n{body}"}]})
    start = _day(windows[0].get("first") or windows[0].get("after"))
    end = _day(windows[-1].get("last") or windows[-1].get("cutoff"))
    prompt = (template.replace("{n_windows}", str(len(windows)))
              .replace("{archive_start}", start)
              .replace("{archive_end}", end))
    messages.append({"role": "user", "content": [
        {"type": "text", "text": prompt}]})
    return messages


# ── Models ──────────────────────────────────────────────────────────────

NO_MERGE_MODEL = ("The account's saved model is no longer offered, and its "
                  "intentions are not read on another provider's model.")
MODELS_CHANGED = ("The model that reads the account's windows changed while "
                  "they were read. Start the step again.")
NO_WINDOW_MODEL = (f"GPT-6 Luna ({WINDOW_MODEL}), which reads this step's "
                   "windows, can't be used here (no OpenAI key, or the model "
                   "is not offered), so the step does not run; no other "
                   "model reads them.")


def _merge_model(user):
    from backend.tasks.intentions import model_for_user
    try:
        return model_for_user(user)
    except RuntimeError:
        raise Refused(NO_MERGE_MODEL)


def _window_model_ready():
    """Whether GPT-6 Luna can read the windows here: offered as an OpenAI
    model (not deprecated) and an OpenAI key for batch jobs set."""
    from flask import current_app
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(
        WINDOW_MODEL) or {}
    return (cfg.get("provider") == "openai" and not cfg.get("deprecated")
            and bool(_keys().get("openai")))


def models_for(user):
    """(the profile pipeline's Models, the merge model): the windows on
    GPT-6 Luna (``WINDOW_MODEL``, Peter's decision for this step, whatever
    the account's provider), and the merge on the model the admin's Infer
    intentions uses for the account. Raises Refused with a sentence when
    either can't be had: Luna is never replaced by another model, and the
    merge never goes to another provider than the account's own."""
    from backend.tasks import profile_windows as pw
    merge = _merge_model(user)
    if not _window_model_ready():
        raise Refused(NO_WINDOW_MODEL)
    # The profile pipeline's Models, as a profile pass's cross-provider
    # pair holds Luna: only ``version`` sizes and reads the windows here.
    return pw.Models(provider=_provider(merge), version=WINDOW_MODEL,
                     merge=merge, cross=True), merge


def _provider(model_id):
    from flask import current_app
    return ((current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id)
            or {}).get("provider")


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
            f"to neither. Start the step again.")
    return now


def merge_model_now(user, step):
    """The merge model resolved again as the merge is sent, as each render
    part resolves its models again: the model the admin's Infer intentions
    uses for the account now (another of the same provider when the
    account's model changed), or Refused (``_same_provider``)."""
    return _same_provider(step, _merge_model(user))


# ── Starting a run (letter_drafts.start_intentions) ─────────────────────

def _dispatch_render(draft_id, run_id, part):
    from backend.tasks.intentions_windows import render_intentions_windows
    return render_intentions_windows.delay(draft_id, run_id, part).id


def start(draft, user, confirmed=None):
    """Step 5 on this path: the step is set running with the run's models
    and the task that reads the windows is queued. ``confirmed``: the
    version the run may replace (utils/intentions_versions.confirmation),
    kept on the step for the save. A batch an earlier run left out is
    dropped first. Raises Refused. Commits."""
    models, merge = models_for(user)
    from backend.utils import letter_drafts as ld
    drop_batches(_step(draft))
    run_id = secrets.token_hex(8)
    ld._new_step(draft, STEP, "running", path=PATH, run_id=run_id,
                 phase="rendering", part=0, cursor=None,
                 confirmed=confirmed,
                 models={"windows": models.version, "merge": merge},
                 prompts=prompt_versions(), windows=[], batches=[],
                 merge=None, cost_microdollars=0, tokens=0,
                 note=STARTED_NOTE)
    db.session.commit()
    try:
        task_id = _dispatch_render(draft.id, run_id, 0)
    except Exception as e:  # noqa: BLE001 - the step says so
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        logger.exception("Letter draft %s: the intentions task was not "
                         "queued", draft.id)
        _fail(draft, f"The task could not be queued ({type(e).__name__}). "
                     f"Start the step again.")
        return run_id
    _fresh(draft)
    _put(draft, task_id=task_id)
    db.session.commit()
    return run_id


def _is_run(step, run_id, phase=None, part=None):
    return (is_windows_step(step) and step.get("state") == "running"
            and step.get("run_id") == run_id
            and (phase is None or step.get("phase") == phase)
            and (part is None or step.get("part") == part))


# ── Ending a run ────────────────────────────────────────────────────────

def _batches_out(step):
    """[(provider key, batch id)] of the run: its windows' and its
    merge's."""
    out = [(b.get("key"), b.get("id")) for b in step.get("batches") or []
           if b.get("id")]
    merge = step.get("merge") or {}
    if merge.get("id"):
        out.append((merge.get("key"), merge["id"]))
    return out


def drop_batches(step):
    """Cancel a run's batches that nobody will read (best effort; an item
    that ran before is billed) and see that they are deleted: an
    Anthropic batch is registered for the hourly sweep, which deletes it
    once it has ended; an OpenAI batch's files are deleted now (or once
    cancelled, by drop_openai_batch). Returns how many there were. The
    caller forgets them and commits."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    from backend.utils.llm_batch import (
        anthropic_batch_cancel_one, drop_openai_batch)
    batches = _batches_out(step or {})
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


def _fail(draft, sentence, drop=False):
    """The run ends without a list: its sentence on the step; with
    ``drop``, whatever it still has out is cancelled first. Commits."""
    from backend.utils import letter_drafts as ld
    if drop:
        # The provider calls before the row is locked; only this run's
        # lock holder changes its batches.
        drop_batches(_step(draft))
    _fresh(draft)
    _put(draft, batches=[], merge=None)
    ld._settle(draft, STEP, "failed", error=sentence)
    db.session.commit()
    logger.info("Letter draft %s: intentions failed (%s)", draft.id,
                sentence[:120])
    return "failed"


def withdraw(draft):
    """A draft deleted, or its account purged, while its run has batches
    out: they are cancelled and dropped (``drop_batches``), the step
    forgets them and, if it was running, fails. Returns how many batches
    there were. The caller commits."""
    from backend.utils import letter_drafts as ld
    step = _step(draft)
    if not is_windows_step(step):
        return 0
    n = drop_batches(step)
    if n or step.get("state") == "running":
        _put(draft, batches=[], merge=None)
        if step.get("state") == "running":
            ld._settle(draft, STEP, "failed", error="The run was withdrawn.")
    return n


def batch_count(draft):
    """How many batches the draft's run has out."""
    step = _step(draft)
    return len(_batches_out(step)) if is_windows_step(step) else 0


def batch_needed(batch_id):
    """Whether a draft's run under way still has *batch_id* out (the
    hourly sweep's question, anthropic_batch_deletion.still_needed). The
    drafts whose steps name the id are found by a text match on the JSON
    (no draft's steps are loaded otherwise); ids and states only."""
    from sqlalchemy import Text, cast
    from backend.models import LetterDraft
    if not batch_id:
        return False
    for (steps,) in db.session.query(LetterDraft.steps).filter(
            cast(LetterDraft.steps, Text).like(f"%{batch_id}%")):
        step = (steps or {}).get(STEP) or {}
        if (is_windows_step(step) and step.get("state") == "running"
                and any(b == batch_id for _k, b in _batches_out(step))):
            return True
    return False


def render_failed(draft_id, run_id, error):
    """The rendering task raised: its run fails with the error's type, and
    what it sent is dropped."""
    from backend.models import LetterDraft
    draft = db.session.get(LetterDraft, draft_id)
    if draft is None or not _is_run(_step(draft), run_id, "rendering"):
        return
    _fail(draft, f"Reading the windows failed ({type(error).__name__}). "
                 f"Start the step again.", drop=True)


# ── Rendering and sending the windows (the task) ────────────────────────

def render(draft_id, run_id, part):
    """The task's work: the windows from where the run stands, as many as
    the render budget allows, sent in slices; then the next part queued
    (once this one has let go of the run's lock), or the run moved to
    "windows". Returns a short status."""
    from backend.models import LetterDraft
    from backend.utils import run_locks
    draft = db.session.get(LetterDraft, draft_id)
    if draft is None or not _is_run(_step(draft), run_id, "rendering",
                                    part):
        return "stale"
    with run_locks.single_run(_lock_key(draft_id), LOCK_SECONDS) as mine:
        if not mine:
            return "running elsewhere"
        if not _is_run(_fresh(draft), run_id, "rendering", part):
            db.session.rollback()
            return "stale"
        db.session.rollback()
        outcome = _render(draft, run_id, part)
    if outcome == "partial":
        task_id = _dispatch_render(draft_id, run_id, part + 1)
        if _is_run(_fresh(draft), run_id, "rendering", part + 1):
            _put(draft, task_id=task_id)
        db.session.commit()
    return outcome


class _Slice:
    """The windows rendered since the last submission: the entries in
    order (sent or not) and the requests to send."""

    def __init__(self, max_bytes):
        self.entries = []
        self.requests = []
        self.size = 0
        self.max_bytes = max_bytes

    def add(self, entry, request=None):
        import json
        self.entries.append(entry)
        if request is not None:
            self.requests.append(request)
            self.size += len(json.dumps(request, ensure_ascii=False)
                             .encode("utf-8"))

    @property
    def full(self):
        return self.size >= self.max_bytes


def _flush(draft, sl, provider, keys, cursor=None, check=None):
    """Send the slice's requests in one Batch submission and record its
    entries on the step, the batch registered for deletion in the same
    commit. ``check``: called right before the requests go out; a
    sentence from it stops them (``check_run``). Returns None, or a
    sentence when the check or the provider refused (the run then fails;
    the slice is not sent)."""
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
                    "server's log). Start the step again.")
        key, batch_id = next(iter(submitted.items()))
        batch = {"key": key, "id": batch_id}
        for entry in sl.entries:
            if entry.get("custom_id"):
                entry["key"], entry["batch"] = key, batch_id
    _record_slice(draft, sl.entries, batch, cursor)
    sl.entries, sl.requests, sl.size = [], [], 0
    return None


def _record_slice(draft, entries, batch, cursor):
    """The slice's windows and its batch on the step (the batch
    registered for deletion in the same commit). A draft deleted while
    the slice went out has its batch dropped, and the error raised."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    try:
        step = _fresh(draft)
    except Exception as e:  # noqa: BLE001 - the draft was deleted meanwhile
        soft_limit.reraise(e)
        db.session.rollback()
        if batch is not None:
            # Nobody will read it: cancelled and dropped, not left behind.
            drop_batches({"batches": [batch]})
            db.session.commit()
        raise
    values = {"windows": list(step.get("windows") or []) + entries}
    if batch is not None:
        values["batches"] = list(step.get("batches") or []) + [batch]
        abd.register(batch["key"], batch["id"],
                     abd.LETTER_INTENTIONS_SOURCE)
    if cursor is not None:
        values["cursor"] = _iso(cursor)
    _put(draft, **values)
    db.session.commit()


def check_run(draft, user):
    """The privacy rule and the run's models, with the account read again
    from the database: (models, merge) while the run may go on, else
    Refused with the sentence that ends it. The windows' model must be the
    run's own; the merge model may change within its provider (it is
    resolved again when the merge is sent, ``merge_model_now``). Called
    before each part renders and again before each slice of windows is
    sent, as a profile pass checks again before each slice: a part renders
    for up to PROFILE_WINDOW_RENDER_SECONDS, and a person may sign in, or
    the account's model change, meanwhile."""
    from backend.utils import letter_drafts as ld
    if user is not None:
        # Its record as it is now, not as this part first read it.
        db.session.expire(user)
    refusal = ld.source_refusal(user)
    if refusal is not None:
        raise Refused(refusal[1])
    models, merge = models_for(user)
    step = _step(draft)
    if models.version != (step.get("models") or {}).get("windows"):
        raise Refused(MODELS_CHANGED)
    return models, _same_provider(step, merge)


def _render_ready(draft, part):
    """The checks before a part renders (``check_run``), and for the first
    part the time the writing is read from. Returns (user, models, merge),
    or the outcome of a failure."""
    from backend.utils import letter_drafts as ld
    user = ld.account_of(draft)
    try:
        models, merge = check_run(draft, user)
    except Refused as e:
        return _fail(draft, str(e), drop=True)
    if part == 0:
        _fresh(draft)
        # When the writing was read: "Delete all my content" after it
        # drops the result (tasks/intentions._save, #590).
        _put(draft, read_at=_iso(_now()))
        db.session.commit()
    return user, models, merge


class _Pass:
    """One part of a run's rendering, as a profile pass renders its
    windows (profile_windows._render_windows): the version model's cap and
    the account's tokens per unit size the windows, and every window is
    cut from the pass's one read of the writing (_PassScope)."""

    def __init__(self, draft, run_id, user, models, cursor):
        from backend.tasks import profile_windows as pw
        from backend.utils.chunk_plan import max_units_for_cap
        self.pw = pw
        self.draft, self.run_id = draft, run_id
        self.user, self.models = user, models
        self.cursor = cursor
        self.keys = _keys()
        self.provider, _api = pw._batch._provider_and_model(models.version)
        self.template = prompt_text(WINDOW_PROMPT_FILE)
        self.cap = pw._cap(models.version)
        self.rho = pw._exports.tokens_per_unit(user, models.version)
        self.max_units = max_units_for_cap(self.cap, self.rho)
        self.scope = pw._PassScope(user, [cursor])
        self.deadline = time.monotonic() + int(_setting(
            "PROFILE_WINDOW_RENDER_SECONDS", pw.DEFAULT_RENDER_SECONDS))
        self.slice = _Slice(int(_setting("PROFILE_BATCH_MAX_BYTES",
                                         pw.DEFAULT_BATCH_MAX_BYTES)))
        self.n = len(_step(draft).get("windows") or [])
        self.rendered = 0

    def blocked(self, start, end):
        """A range the provider's filter blocked for the profile: not sent
        again (profile_windows.cut_around_blocked); the merge is told."""
        if self.scope.units(start, end) > 0:
            self.n += 1
            self.slice.add({"n": self.n, "after": _iso(start),
                            "cutoff": _iso(end), "skipped": "blocked"})

    def window(self, cur, end):
        """The next window after ``cur``, sized by the planner and fitted
        to the cap, added to the slice. Returns where it ends, or None
        when nothing renders after ``cur``."""
        from backend.utils.chunk_plan import next_window_budget
        pw, models = self.pw, self.models
        _k, _size, budget = next_window_budget(
            self.scope.units(cur, end), max_units=self.max_units)
        fitted = pw.fit_window(
            self.user, models.version, self.keys, self.cap, cur, budget, end,
            lambda chunk: window_prompt(self.template, chunk), self.rho,
            scope=self.scope)
        if fitted is None:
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
            # One post larger than the model's cap: never cut, never sent
            # (as a profile window).
            entry["skipped"] = "over_cap"
            self.slice.add(entry)
            pw._report("Intentions window over the version model's cap",
                       user_id=self.user.id, draft=self.draft.id,
                       start=entry["after"], end=entry["cutoff"],
                       model=models.version, tokens=tokens, cap=self.cap)
        else:
            cid = f"intw-{self.draft.id}-{self.run_id}-{self.n}"
            entry["custom_id"] = cid
            request = pw._request(models, models.version, cid, [
                {"role": "user", "content": [{"type": "text",
                                              "text": prompt}]}])
            # Which Loore account the request is for (its safety
            # identifier at OpenAI), as for every batch request.
            request["user_id"] = self.user.id
            self.slice.add(entry, request)
        return chunk["latest_node_created_at"]

    def check(self):
        """None while the run may go on, else the sentence that ends it
        (``check_run``, before each slice goes out)."""
        try:
            check_run(self.draft, self.user)
        except Refused as e:
            return str(e)
        return None

    def flush(self, cursor=None):
        return _flush(self.draft, self.slice, self.provider, self.keys,
                      cursor=cursor, check=self.check)


def _render(draft, run_id, part):
    from backend.tasks import profile_windows as pw
    ready = _render_ready(draft, part)
    if isinstance(ready, str):
        return ready
    user, models, merge = ready
    p = _Pass(draft, run_id, user, models, _dt(_step(draft).get("cursor")))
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
        return _fail(draft, refused, drop=True)
    return _windows_sent(draft, models, merge)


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
        cutoff = p.window(cur, end)
        if cutoff is None:
            break
        cur = cutoff
        if p.slice.full:
            refused = p.flush(cursor=cur)
            if refused:
                return _fail(p.draft, refused, drop=True)
        if end is not None and cur >= end:
            break
    return None


def _windows_sent(draft, models, merge):
    """Every window rendered and sent: the run waits for them. A run with
    none sent fails."""
    step = _fresh(draft)
    windows = step.get("windows") or []
    sent = [w for w in windows if w.get("custom_id")]
    if not sent:
        db.session.rollback()
        return _fail(draft, (
            "There was nothing to read: the account has no public posts a "
            "model may read." if not windows else
            "No window could be sent: each was blocked or too large."),
            drop=True)
    not_read = len(windows) - len(sent)
    note = (f"{len(sent)} window{'s' if len(sent) != 1 else ''} sent to "
            f"{models.version} through the Batch API; the merge on {merge} "
            f"follows when they are back.")
    if not_read:
        note += f" {not_read} not read (the provider's filter or size)."
    _put(draft, phase="windows", note=note, cursor=None)
    db.session.commit()
    logger.info("Letter draft %s: %d intentions windows sent (%d not read)",
                draft.id, len(sent), not_read)
    return "sent"


def _continue(p, part, cursor):
    """The render budget is used: what was rendered is sent, and the run
    records where the next part starts (``render`` queues it)."""
    refused = p.flush(cursor=cursor)
    if refused:
        return _fail(p.draft, refused, drop=True)
    _fresh(p.draft)
    _put(p.draft, part=part + 1, cursor=_iso(cursor))
    db.session.commit()
    logger.info("Letter draft %s: intentions render budget used; part %d "
                "follows", p.draft.id, part + 1)
    return "partial"


# ── The beat (letter_drafts.poll) ───────────────────────────────────────

def _timed_out(step):
    started = _dt(step.get("started_at"))
    return started is not None and _now() - started > STEP_TIMEOUT


def advance(draft):
    """The beat's look at one draft's run: its timeout, then the phase's
    work. Provider calls happen here and in the task only, never in a
    page's request. One look at a time per draft (a run lock). Returns a
    short status, or None when the draft has no run under way."""
    from backend.utils import run_locks
    if not running(draft):
        return None
    with run_locks.single_run(_lock_key(draft.id), LOCK_SECONDS) as mine:
        if not mine:
            return "busy"
        step = _fresh(draft)
        db.session.rollback()
        if not running(draft):
            return None
        if _timed_out(step):
            hours = int(STEP_TIMEOUT.total_seconds() // 3600)
            return _fail(draft, (
                f"The run has not ended {hours} hours after it started; "
                f"what it still had out was cancelled. Start the step "
                f"again."), drop=True)
        phase = step.get("phase")
        if phase == "rendering":
            return _check_render(draft, step)
        if phase == "windows":
            return _collect_windows(draft, step)
        if phase == "merge":
            return _collect_merge(draft, step)
        return None


def _check_render(draft, step):
    """The rendering task as Celery reports it: a failure the task could
    not record itself, a task that ended without moving the run on, or
    one that gave no answer for a day."""
    from backend.utils import letter_drafts as ld
    state, info = (ld._task_state(step["task_id"]) if step.get("task_id")
                   else ("PENDING", None))
    if state == "FAILURE":
        return _fail(draft, f"Reading the windows failed ({info}). Start the "
                            f"step again.", drop=True)
    if state == "SUCCESS":
        return _fail(draft, "Reading the windows ended without sending them. "
                            "Start the step again.", drop=True)
    if state == "PENDING" and ld._timed_out(step):
        return _fail(draft, "The task gave no answer for a day.", drop=True)
    return "rendering"


def _log_window_costs(draft, step, results):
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
        if draft.user_id is not None:
            db.session.add(APICostLog(
                user_id=draft.user_id, model_id=model_id,
                request_type=WINDOW_REQUEST_TYPE,
                request_ref=f"letter_draft:{draft.id}", **fields))
        total += fields["cost_microdollars"]
        tokens += fields["input_tokens"] + fields["output_tokens"]
    step = _fresh(draft)
    _put(draft, windows_costed=True,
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
                                     abd.LETTER_INTENTIONS_SOURCE)


def _read_windows(batches, keys):
    """(results, blocked, collected) of the run's window batches once all
    of them have ended (their status read first, so nothing is downloaded
    while any runs), else None."""
    from backend.utils.llm_batch import (
        batch_check_and_collect, batch_ended, blocked_items, retrieve_batch)
    known = {}
    for b in batches:
        batch = retrieve_batch(b["key"], b["id"], keys)
        if not batch_ended(b["key"], batch):
            return None
        known[b["id"]] = batch
    results, blocked, collected = {}, {}, []
    for b in batches:
        found, pending, _durations = batch_check_and_collect(
            {b["key"]: b["id"]}, keys, known=known)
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


def _collect_windows(draft, step):
    """Every window batch ended: their costs logged, their lists checked,
    the privacy rule checked again, the merge's input counted and the
    merge sent; the window batches are deleted then. Waits while any
    batch runs."""
    from backend.utils import letter_drafts as ld
    keys = _keys()
    read = _read_windows(step.get("batches") or [], keys)
    if read is None:
        return "waiting"
    results, blocked, collected = read
    _log_window_costs(draft, step, results)
    step = _fresh(draft)
    windows, problems = _check_lists(step.get("windows") or [], results,
                                     blocked)
    _put(draft, windows=windows)
    db.session.commit()
    step = dict(step, windows=windows)
    user = ld.account_of(draft)
    refusal = ld.source_refusal(user)
    if problems:
        outcome = _fail(draft, "Missing window lists (" + "; ".join(problems)
                        + "). Start the step again.")
    elif all(w.get("skipped") for w in windows):
        outcome = _fail(draft, "No window was read (the provider's filter "
                               "declined every one).")
    elif refusal is not None:
        outcome = _fail(draft, refusal[1])
    else:
        lists = {cid: r.get("content") or "" for cid, r in results.items()}
        # Raises when the draft is gone or the merge could not be recorded
        # (a merge that went out is cancelled then); the window batches
        # are left to the hourly sweep, which deletes them once no run
        # under way names them.
        outcome = _send_merge(draft, step, user, merge_messages(
            windows, lists, prompt_text(MERGE_PROMPT_FILE)), keys)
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


def _send_merge(draft, step, user, messages, keys):
    """The merge as one request through the Batch API on the merge model
    (resolved again now, ``merge_model_now``), after its input is counted
    against the model's limit (nothing is cut to make it fit).

    Sent at most once: the run moves to "merge" (the merge's custom id, no
    batch id yet) in a commit before the request goes out, so a later look
    never sends it again. The accepted batch is then recorded on the step
    and registered for deletion in one commit; when that fails (the draft
    was deleted meanwhile, a database error), the batch is cancelled and
    dropped (``_drop_unrecorded``) and the error raised, and the next look
    fails the step (``_collect_merge``). Returns "merge sent" or the
    outcome of a failure."""
    from flask import current_app
    from backend.tasks.intentions import token_limits
    from backend.utils import soft_limit
    from backend.utils.llm_batch import (
        RESPONSES_ENDPOINT, anthropic_batch_submit_one, openai_batch_key,
        openai_batch_submit_one)
    try:
        model_id = merge_model_now(user, step)
    except Refused as e:
        return _fail(draft, str(e))
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id)
    if not cfg:
        return _fail(draft, f"The merge model {model_id} is not offered here.")
    limit, max_tokens = token_limits(model_id)
    tokens = _merge_tokens(model_id, messages, keys)
    if tokens > limit:
        return _fail(draft, (
            f"The window lists come to about {tokens:,} tokens, more than "
            f"the {limit:,} {model_id} reads with room for its answer. "
            f"Nothing was sent to it."))
    draft_id = draft.id
    custom_id = f"intm-{draft_id}-{step['run_id']}"
    sending = {"custom_id": custom_id, "submitted_at": _iso(_now()),
               "input_tokens": tokens}
    fresh = _fresh(draft)
    _put(draft, phase="merge", merge=sending,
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
            return _fail(draft, f"No batch path for {model_id}.")
    except Exception as e:  # noqa: BLE001 - a sentence for the founder
        soft_limit.reraise(e)
        logger.exception("Letter draft %s: the intentions merge was not "
                         "submitted", draft_id)
        return _fail(draft, f"The merge request was refused "
                            f"({type(e).__name__}). Start the step again.")
    merge = dict(sending, key=key, id=batch_id)
    sent = sum(1 for w in step.get("windows") or [] if not w.get("skipped"))
    _record_merge(draft, draft_id, merge, note=(
        f"{sent} window list{'s' if sent != 1 else ''} back "
        f"(${_usd(step.get('cost_microdollars'))}); the merge was sent to "
        f"{model_id}."))
    logger.info("Letter draft %s: intentions merge submitted (%s)", draft_id,
                batch_id)
    return "merge sent"


def _record_merge(draft, draft_id, merge, note):
    """The accepted merge batch on the step and registered for deletion,
    in one commit (the window batches forgotten: they are deleted next).
    When that fails, the batch is cancelled and dropped, and the error
    raised."""
    from backend.utils import anthropic_batch_deletion as abd
    from backend.utils import soft_limit
    try:
        _fresh(draft)
        abd.register(merge["key"], merge["id"], abd.LETTER_INTENTIONS_SOURCE)
        _put(draft, batches=[], merge=merge, note=note)
        db.session.commit()
    except Exception as e:  # noqa: BLE001 - the draft is gone, or the DB
        soft_limit.reraise(e)
        db.session.rollback()
        logger.warning("Letter draft %s: the intentions merge %s could not "
                       "be recorded (%s); it is cancelled", draft_id,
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
        abd.delete_now([merge["id"]], abd.LETTER_INTENTIONS_SOURCE)
    elif merge.get("id"):
        delete_openai_batch_files_by_id(keys.get("openai"), merge["id"])


def _collect_merge(draft, step):
    """The merge's batch: nothing while it runs; a failure as a sentence;
    else the list saved (``_save_merge``) and the batch deleted."""
    from backend.utils.llm_batch import (
        BatchItemFailed, anthropic_batch_collect_one, openai_batch_collect_one)
    merge = step.get("merge") or {}
    if not merge.get("id"):
        # The merge was being sent and its batch never recorded (the
        # record failed, and the batch was cancelled then, or the beat
        # was stopped mid-send): it is not sent again.
        return _fail(draft, "The merge's batch was not recorded when it was "
                            "sent, so it cannot be collected (it was "
                            "cancelled where that was possible). Start the "
                            "step again.")
    keys = _keys()
    try:
        if merge.get("key") == "anthropic":
            _status, resp = anthropic_batch_collect_one(
                keys.get("anthropic"), merge["id"], merge["custom_id"])
        else:
            _status, resp = openai_batch_collect_one(
                keys.get("openai"), merge["id"], merge["custom_id"])
    except BatchItemFailed as e:
        logger.warning("Letter draft %s: intentions merge %s failed (%s)",
                       draft.id, merge.get("id"), type(e).__name__)
        _delete_merge_batch(merge, keys)
        return _fail(draft, "The merge did not come back from the provider "
                            "(the batch item failed). Start the step again.")
    if resp is None:
        return "waiting"
    outcome = _save_merge(draft, step, resp)
    _delete_merge_batch(merge, keys)
    return outcome


def _save_merge(draft, step, resp):
    """The merge's list saved as the admin's Infer intentions saves it
    (tasks/intentions._save: a new version, its cost row; the user's edit
    wins; nothing saved after "Delete all my content"), the privacy rule
    checked once more first. A declined, cut-off or empty answer saves
    nothing; its cost is logged."""
    from backend.llm_providers import EmptyTruncatedOutputError
    from backend.tasks import intentions as it
    from backend.utils import letter_drafts as ld
    from backend.utils.cost import calculate_llm_cost_microdollars
    model_id = step["models"]["merge"]
    in_t = resp.get("input_tokens", 0) or 0
    out_t = resp.get("output_tokens", 0) or 0
    cost = calculate_llm_cost_microdollars(model_id, in_t, out_t, batch=True)
    total = (step.get("cost_microdollars") or 0) + cost
    _fresh(draft)
    _put(draft, cost_microdollars=total,
         tokens=(step.get("tokens") or 0) + in_t + out_t)
    db.session.commit()
    user = ld.account_of(draft)
    if user is None:
        return _fail(draft, ld.NO_ACCOUNT)
    refusal = ld.source_refusal(user)
    if refusal is not None:
        it._add_cost_log(user, model_id, in_t, out_t, batch=True)
        db.session.commit()
        return _fail(draft, refusal[1])
    try:
        it._refuse_empty_truncated(user, model_id, resp, batch=True)
    except EmptyTruncatedOutputError as e:
        return _fail(draft, "The merge model declined to write the list."
                     if e.refused else
                     "The merge was cut off before it wrote anything.")
    if not (resp.get("content") or "").strip():
        it._add_cost_log(user, model_id, in_t, out_t, batch=True,
                         refused=True)
        db.session.commit()
        return _fail(draft, "The merge came back empty; nothing was saved.")
    saved = it._save(
        user, model_id, resp["content"], in_t, out_t,
        (step.get("tokens") or 0) + in_t + out_t, batch=True,
        confirmed=step.get("confirmed"), read_at=_dt(step.get("read_at")))
    if saved.get("on_hold"):
        return _fail(draft, "The account's writing was deleted while the run "
                            "was out; nothing was saved.")
    if saved.get("kept_user_edit"):
        return _fail(draft, "A version a person saved is current, so it was "
                            "kept and this run's list was not saved.")
    sent = sum(1 for w in step.get("windows") or [] if not w.get("skipped"))
    note = (f"Saved as intentions version {saved['version']}: {sent} "
            f"window{'s' if sent != 1 else ''} on {step['models']['windows']}"
            f", merged by {model_id}, ${_usd(total)} in all.")
    if resp.get("truncated"):
        note += " The merge was cut off at its output limit; its end may be "\
                "missing."
    _fresh(draft)
    _put(draft, merge=None, batches=[], note=note)
    ld._settle(draft, STEP, "done")
    db.session.commit()
    logger.info("Letter draft %s: intentions saved as version %s",
                draft.id, saved["version"])
    return "saved"
