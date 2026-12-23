"""
Celery tasks for asynchronous data export operations.
"""
import contextvars
from contextlib import contextmanager
from datetime import datetime, timedelta
from celery.utils.log import get_task_logger
import os

from backend.celery_app import celery, flask_app
from backend.models import User, UserProfile, APICostLog
from backend.extensions import db
from backend.llm_providers import (
    LLMProvider, PromptTooLongError, DEFAULT_MAX_OUTPUT_TOKENS,
    model_input_cap, is_empty_truncated, is_refused,
    EmptyTruncatedOutputError, policy_block_code)

from backend.utils.tokens import (
    approximate_token_count, reduce_export_tokens, format_date_metadata,
)
from backend.utils.api_keys import get_api_keys_for_usage
from backend.utils.cost import llm_cost_log_fields
from backend.utils.privacy import AI_ALLOWED, account_allows_ai
from backend.utils.profile_versions import continue_boundary
from backend.utils import refusal_backoff, soft_limit
from backend.utils.error_privacy import describe_exception
from backend.utils.refusal_backoff import REFUSED_REF
from backend.utils.heavy_slot import HeavyTask

logger = get_task_logger(__name__)

# Equal-chunk planner (design note 2026-09-03, docs/design/chunk-planner.md):
# every chunk is planned over the remainder in STORED content units
# (Node.token_count, chars/4 of the node's own text). The constants — the
# 90k target, the 80k organic-growth gate, the cap margin — live in one
# module and are re-exported here for the chunk loops and the batch builder.
from backend.utils.chunk_plan import (  # noqa: E402,F401
    CHUNK_TARGET_UNITS, UPDATE_THRESHOLD_UNITS, CAP_MARGIN,
    PROVISIONAL_THRESHOLDS, next_build_threshold,
    plan_chunks, next_window_budget, max_units_for_cap)

# Tokenizer families and the tokens-per-unit priors live in utils/tokens
# (the thread size check reads them too, #648, without importing this
# task module); re-exported here under their old names.
from backend.utils.tokens import (  # noqa: E402,F401
    TOKENIZER_FAMILIES, _FAMILY_BY_PROVIDER, TOKENS_PER_UNIT_PRIOR,
    TOKENS_PER_UNIT_MIN, TOKENS_PER_UNIT_MAX, tokenizer_family,
)


def content_class(user):
    """"tweets" when imported tweets carry the majority of the user's
    AI-readable units, else "threads" — picks the prior row. One SQL sum."""
    from sqlalchemy import case, func, or_
    from backend.models import Node
    from backend.utils.privacy import AI_ALLOWED, withheld_prefill_clauses
    tweets, total = db.session.query(
        func.coalesce(func.sum(case(
            (Node.origin == "twitter", Node.token_count), else_=0)), 0),
        func.coalesce(func.sum(Node.token_count), 0),
    ).filter(
        or_(Node.user_id == user.id, Node.human_owner_id == user.id),
        Node.ai_usage.in_(AI_ALLOWED),
        Node.deleted_at.is_(None),
        *withheld_prefill_clauses(user.id),
    ).one()
    return "tweets" if total and tweets * 2 > total else "threads"


def tokens_per_unit(user, model_id):
    """Billed input tokens per stored unit for this user on this model's
    tokenizer family: the measured figure when one exists for the family,
    else the content-class prior. Read only by the cap check."""
    family = tokenizer_family(model_id)
    measured = getattr(user, "profile_token_ratio", None)
    if measured and getattr(user, "profile_token_ratio_family", None) == family:
        return float(measured)
    return TOKENS_PER_UNIT_PRIOR[content_class(user)][family]


def record_token_ratio(user, model_id, chunk_units, actual_input_tokens):
    """Store billed input tokens per stored unit for the chunk just sent,
    tagged with the model's tokenizer family. The prompt's fixed parts
    (profile, template) are folded in rather than subtracted: the ratio
    sizes whole prompts, and folding them in over-estimates a larger next
    chunk and under-estimates a smaller one by at most those parts, which
    the cap margin covers. Returns the ratio, or None without a usable
    measurement."""
    units = float(chunk_units or 0)
    if units <= 0 or not actual_input_tokens:
        return None
    ratio = min(max(actual_input_tokens / units, TOKENS_PER_UNIT_MIN),
                TOKENS_PER_UNIT_MAX)
    user.profile_token_ratio = round(ratio, 3)
    user.profile_token_ratio_family = tokenizer_family(model_id)
    return user.profile_token_ratio


# Prepended to a user-written profile (generated_by == "user") whenever it's
# fed to the LLM — as the base for an incremental update or as the root of an
# integration chain — so the model treats it as the user's own words rather
# than a prior generated profile.
USER_WRITTEN_PROFILE_NOTE = (
    "[NOTE: The profile below was written by the user themselves, not "
    "AI-generated. Treat it as their own self-description - important, but "
    "also just another data point. Don't overindex on it.]"
)


def update_base_content(profile):
    """The previous profile as the update prompt's {existing_profile}
    shows it: a version the user wrote or edited (generated_by "user")
    with USER_WRITTEN_PROFILE_NOTE before it, a generated one as is. The
    sync loop and the batch builder both read the base through this, so
    the model is told the author on both paths (#183; Peter, 2026-10-20:
    the job should send the author of the profile version)."""
    content = profile.get_content()
    if profile.generated_by == "user":
        return f"{USER_WRITTEN_PROFILE_NOTE}\n\n{content}"
    return content


def _is_task_stale(user):
    """Check if the user's profile generation task is stale (lost or timed out).

    Returns True if the guard should be cleared, False if the task is
    legitimately running.
    """
    if not user.profile_generation_task_id:
        return False

    # A profile window advance whose heartbeat is fresh is running,
    # whatever the result backend says: a killed task's message delivered
    # again runs under the same id after its FAILURE was stored, and a
    # frozen run can pass the hour below. The guard is never stale while
    # the run lock lives (2026-11-07: a cleared guard started a second
    # run). A run that died stops beating and its lock expires.
    from backend.utils import run_locks
    if run_locks.holder(run_locks.profile_run_key(user.id)) is not None:
        return False

    from backend.celery_app import celery as _celery
    task = _celery.AsyncResult(user.profile_generation_task_id)

    if task.state in ('SUCCESS', 'FAILURE', 'REVOKED'):
        return True  # Finished — guard is stale

    dispatched_at = user.profile_generation_task_dispatched_at
    if not dispatched_at:
        return True  # No timestamp = legacy guard, treat as stale

    from datetime import datetime, timedelta
    age = datetime.utcnow() - dispatched_at

    if task.state == 'PENDING' and age > timedelta(minutes=15):
        return True  # PENDING for 15+ min = likely lost

    if task.state in ('STARTED', 'PROGRESS') and age > timedelta(hours=1):
        return True  # Running for 1+ hour = timed out

    return False


# Import from export_data module
def build_user_export_content(user, max_tokens=None, *, filter_ai_usage,
                              **kwargs):
    """Import the actual implementation from export_data routes.
    `filter_ai_usage` is required: see the real function's docstring."""
    from backend.routes.export_data import build_user_export_content as _build
    return _build(user, max_tokens, filter_ai_usage=filter_ai_usage, **kwargs)


def _estimate_source_tokens(user):
    """Stored token_count summed over the profile pipeline's anchor scope
    (own + addressed nodes, AI-readable, alive). Pure SQL — no node
    loading, no decryption — so it is safe for any corpus size."""
    from sqlalchemy import func, or_
    from backend.models import Node
    from backend.utils.privacy import withheld_prefill_clauses
    total = db.session.query(func.coalesce(func.sum(Node.token_count), 0)).filter(
        or_(Node.user_id == user.id, Node.human_owner_id == user.id),
        Node.ai_usage.in_(['chat', 'train']),
        Node.deleted_at.is_(None),
        *withheld_prefill_clauses(user.id),
    ).scalar()
    return int(total or 0)


def profile_is_provisional(profile):
    """A profile that covers less than one full chunk of data
    (``source_tokens_used`` below ``CHUNK_TARGET_UNITS``) is provisional —
    an early signup's or a small import's build — not a base worth
    patching: it is replaced from scratch each time the account's total
    data crosses the next step of the provisional ladder
    (``provisional_build_due``), the earlier versions staying as history,
    unchained.

    A version the user wrote follows the same schedule (voice review,
    2026-10-20, #183). An edit carries the coverage of the version it
    edited (utils/profile_versions.coverage_of), so it is provisional
    exactly when that version was. A first profile written by hand covers
    no data, so the account's next ladder step (5k units, then 10k, ...)
    is a from-scratch build, as for a generated provisional profile. A
    from-scratch build reads the writing only, no earlier version."""
    if profile is None:
        return False
    return (profile.source_tokens_used or 0) < CHUNK_TARGET_UNITS


def provisional_build_due(user, latest_profile):
    """Whether an account with no profile, or a provisional one, has
    crossed the next step of the provisional ladder (5k, 10k, 15k, 25k,
    50k, then T) with its total AI-readable units — the from-scratch build
    that replaces the current version is due. Both seeding gates apply it
    in place of the 80k incremental gate while the profile is provisional.
    Returns (due, total_units, threshold)."""
    covered = (latest_profile.source_tokens_used or 0) if latest_profile else 0
    threshold = next_build_threshold(covered)
    total = _estimate_source_tokens(user)
    return (threshold is not None and total >= threshold), total, threshold


def count_remaining_units(user_id, created_after=None, created_before=None):
    """Units still ahead of the chunk loop after ``created_after`` (and,
    for a window set's gap, before ``created_before``, exclusive), summed
    in the export window's own scope (backend.routes.export_data). Thin
    wrapper so the task modules and their tests reach it through this
    module."""
    from backend.routes.export_data import count_remaining_units as _count
    if created_before is None:
        return _count(user_id, created_after)
    return _count(user_id, created_after, created_before=created_before)


def should_continue_chain(user, latest_profile):
    """The continue rule (docs/design/chunk-planner.md): AI-readable data in
    the profile's scope that lies beyond the latest version's cutoff but
    already EXISTED when that version's window was rendered is an
    unfinished chain — a pre-fill or an import still being folded in, the
    rest of a multi-chunk update, a chunk lost to a worker restart — and
    the next chunk runs regardless of the interval and volume gates, which
    measure organic growth. Data written after the render is growth and
    waits for those gates.

    One rule, three call sites: the seeding gates (batch seeder, sync
    heartbeat), the step after every saved chunk in both pipelines (so
    writing during a chunk's generation ends the run at the planned
    chunks instead of adding a small one per cycle), and the admin
    "stuck" flag. It replaces the pinned-account special case and the
    minimum-chunk deferral.

    The boundary is ``source_rendered_at``. A version saved before that
    column existed cannot tell its leftover (the old sizing deferred a
    sub-minimum tail after most updates) from growth, so it does not
    continue on its own: the account's next gate-triggered update covers
    everything unread anyway. The exception is a pinned (pre-filled)
    account, which never grows organically and whose leftover would
    otherwise wait forever — it continues from the version's save time,
    as the old pinned special case did. Transitional: every version
    saved from now on carries a render time.
    """
    cutoff = getattr(latest_profile, "source_data_cutoff", None)
    if cutoff is None:
        return False
    # The render time, or the legacy fallback above. Shared with the
    # coverage an edit or a revert copies (utils/profile_versions).
    boundary = continue_boundary(user, latest_profile)
    if boundary is None:
        return False
    from sqlalchemy import or_
    from backend.models import Node
    from backend.utils.privacy import AI_ALLOWED, withheld_prefill_clauses
    return db.session.query(Node.id).filter(
        or_(Node.user_id == user.id, Node.human_owner_id == user.id),
        Node.ai_usage.in_(AI_ALLOWED),
        Node.deleted_at.is_(None),
        Node.created_at > cutoff,
        Node.created_at < boundary,
        *withheld_prefill_clauses(user.id),
    ).first() is not None


def integration_due(user, latest_profile):
    """Whether the run that saved ``latest_profile`` (the update base,
    ``profile_update_base``) ended before its integration: the base is a
    generated chunk ("iterative" or "update"), it is the newest
    non-integration version of any ai_usage, no integration was saved on
    top of it, its chain is finished (``should_continue_chain`` is false)
    and it has at least two AI-readable versions to merge. Every run that
    finishes its chunks integrates them (both pipelines), so this is a run
    whose integration was refused (#368) or lost to a restart. The next
    scheduled run then integrates alone (``update_user_profile`` with
    ``integrate_only``, or the batch builder with ``allow_chunk=False``).

    It cannot loop: a saved integration makes it false, and a refused one
    counts toward the refusal backoff (one retry, then stopped)."""
    if latest_profile is None or user.profile_needs_full_regen:
        return False
    if latest_profile.generated_by == "user" or \
            latest_profile.generation_type not in ("iterative", "update"):
        return False
    newest = UserProfile.query.with_entities(UserProfile.id).filter(
        UserProfile.user_id == user.id,
        UserProfile.generation_type != 'integration',
    ).order_by(UserProfile.created_at.desc()).first()
    if newest is None or newest[0] != latest_profile.id:
        return False
    if UserProfile.query.with_entities(UserProfile.id).filter_by(
            user_id=user.id, generation_type="integration",
            parent_profile_id=latest_profile.id).first() is not None:
        return False
    if should_continue_chain(user, latest_profile):
        return False
    chain = [p for p in _collect_iterative_chain(latest_profile.id)
             if p.ai_usage in AI_ALLOWED]
    return needs_integration(chain)


def needs_integration(chain):
    """Whether a chain has versions to integrate: at least two that are not
    a rebuild's merge step (#183). A single chunk merged with the user's
    version is the run's final version, as a single chunk is."""
    return sum(1 for p in chain if not p.merged_profile_id) >= 2


def _log_profile_failure(user_id, exc):
    """ProfileGenerationTask.on_failure's error line. It has no exc_info, so
    Sentry can't tell an account failure (#369) from the message alone:
    log_extra tags it with the cause's fingerprint, grouping it with the
    task failure."""
    from backend.utils.provider_alerts import log_extra
    logger.error(f"Profile generation failed for user {user_id}: {exc}",
                 extra=log_extra(exc))


class ProfileGenerationTask(HeavyTask):
    """Custom task class with error handling. A heavy job (#613,
    utils/heavy_slot): a build that plans into windows runs the window
    advance inside this task (window_hand_off), and an initial build reads
    the user's whole corpus."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        user_id = args[0] if args else None
        if user_id:
            _log_profile_failure(user_id, exc)


def _load_prompt(name, user_id=None):
    """Load a prompt template by name, checking user overrides first."""
    if user_id:
        from backend.utils.prompts import get_user_prompt
        # Derive prompt_key from filename (e.g. "profile_generation.txt" -> "profile_generation")
        prompt_key = name.rsplit('.', 1)[0] if '.' in name else name
        content = get_user_prompt(user_id, prompt_key)
        if content:
            return content
    path = os.path.join(flask_app.root_path, "prompts", name)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _call_llm_with_retries(self, model_id, prompt_text, user_id,
                            api_keys, progress_base=50,
                            status_label='Generating profile',
                            max_tokens=None, before_send=None):
    """Call LLM with retry logic for prompt-too-long errors.

    Before the first call, the prompt is counted (LLMProvider.count_tokens
    — free/exact on Anthropic, tiktoken estimate on OpenAI) and truncated
    to fit, so an oversized prompt is fixed up front instead of through
    reject round-trips. The truncation is the same proportional string cut
    the reject branch performs; that branch stays as the backstop for
    count drift.

    ``before_send``: called before each token count and each call (the
    prompt goes to the provider); it raises to stop (``check_run_account``).

    Returns (response_dict, profile_text, input_tokens, output_tokens).
    """
    from flask import current_app
    model_cfg = current_app.config.get(
        "SUPPORTED_MODELS", {}).get(model_id) or {}
    limit = model_input_cap(model_cfg, max_tokens)
    safety = current_app.config.get("RETRY_SAFETY_FACTOR", 0.99)
    for _ in range(3):
        if not model_cfg:
            break
        if before_send is not None:
            before_send()
        real = LLMProvider.count_tokens(
            model_id, [{"role": "user", "content": [
                {"type": "text", "text": prompt_text}]}], api_keys)
        if not isinstance(real, int) or real <= limit:
            break
        logger.info(
            f"Prompt for user {user_id} counted {real} > {limit} limit — "
            f"truncating before the first call")
        prompt_text = prompt_text[:int(len(prompt_text)
                                       * limit / real * safety)]

    max_export_tokens = None
    MAX_RETRIES = 3
    for attempt in range(MAX_RETRIES + 1):
        messages = [{"role": "user", "content": [
            {"type": "text", "text": prompt_text}
        ]}]

        self.update_state(state='PROGRESS', meta={
            'progress': progress_base + 10,
            'status': status_label
        })

        if before_send is not None:
            before_send()
        try:
            # One-shot: the next step's prompt carries this one's
            # result, so no request starts with this prompt (#803).
            response = LLMProvider.get_completion(model_id, messages,
                                                  api_keys,
                                                  max_tokens=max_tokens,
                                                  user_id=user_id,
                                                  one_shot=True)
            return response
        except PromptTooLongError as e:
            if attempt == MAX_RETRIES:
                raise
            max_export_tokens = reduce_export_tokens(
                max_export_tokens, e.actual_tokens, e.max_tokens,
                export_content=prompt_text
            )
            logger.warning(
                f"Prompt too long ({e.actual_tokens} > {e.max_tokens}), "
                f"retry {attempt + 2}/{MAX_RETRIES + 1}"
            )
            # Truncate the prompt text proportionally
            ratio = max_export_tokens / approximate_token_count(prompt_text)
            prompt_text = prompt_text[:int(len(prompt_text) * ratio)]


# When the synchronous profile run in this context started reading the
# user's writing (``profile_read_started``): every version it saves was
# built from what it read from then on (#590, _save_profile's check).
_profile_read_at = contextvars.ContextVar("profile_read_at", default=None)


@contextmanager
def profile_read_started():
    """A synchronous profile run reads from now on: the versions it saves
    are checked against a "Delete all my content" requested since."""
    token = _profile_read_at.set(datetime.utcnow())
    try:
        yield
    finally:
        _profile_read_at.reset(token)


# How many times a synchronous run renders a chunk again because an entry
# in it changed after its render (_chunked_profile_loop); past it the run
# ends unsent and the next scheduled run goes on. Introduced heuristic: a
# bound, so entries that keep changing cannot keep a run rendering.
CHUNK_RERENDERS = 2


class _ChunkChanged(Exception):
    """An entry of the chunk about to be counted or sent changed after its
    render so that it may no longer be read (_chunked_profile_loop)."""


class ProfileRunStopped(Exception):
    """The account, read again before a step of a synchronous profile run
    (``check_run_account``) or after its call returned
    (``_drop_if_refused_after_call``), stops the run: nothing more of it
    goes out. The versions saved before the stop stay; the next scheduled
    run (check_pending_profile_updates) plans from them under the
    account's rules as they are then. ``kind``: "account" (a deletion or
    AI usage None), "provider" (the account's model is now another
    provider's) or "entries" (a chunk's entries kept changing)."""

    def __init__(self, message, kind="account"):
        super().__init__(message)
        self.kind = kind


def stopped_result(user_id, exc):
    """The task's result for a run that stopped before its end: no
    success is shown for it (/export/profile-progress answers "stopped",
    routes/export_data._sync_task_outcome). ``reason``: the stop's kind
    (ProfileRunStopped.kind), "account" for a "Delete all my content"
    caught at a save (ReadBeforeDeletion), "base_moved" when the person
    saved a version meanwhile (ProfileBaseMoved)."""
    if isinstance(exc, ProfileRunStopped):
        reason = exc.kind
    elif isinstance(exc, ProfileBaseMoved):
        reason = "base_moved"
    else:
        reason = "account"
    return {"user_id": user_id, "profile_id": None, "status": "stopped",
            "reason": reason}


def check_run_account(user, model_id):
    """The synchronous run's account, read again from the database before
    each token count and each call of the run (a run renders, counts and
    calls chunk after chunk, minutes on a large corpus), as the window
    build reads it before each step (profile_windows._Submission
    .may_go_on). Raises ProfileRunStopped when its writing may no longer
    be read from the time the run began reading (``profile_read_started``;
    profile_windows.reading_refused: the account gone, deleted or on hold,
    a "Delete all my content" requested since, AI usage None), or when the
    account's chat model is now another provider's than the run's model:
    a user's model is theirs, so nothing more goes to the provider the run
    began with, and the next run is dispatched on the provider the person
    chose (maybe_trigger_profile_update reads default_model_for then). A
    run that began after "Delete all my content" reads only what the
    account wrote since, and goes on (#590)."""
    from backend.tasks import profile_windows
    row = profile_windows._account_now(user.id)
    why = profile_windows.reading_refused(user, _profile_read_at.get(),
                                          row=row)
    if why is None:
        own = profile_windows._provider_of(model_id)
        now = profile_windows.provider_now(user, row=row)
        if now != own:
            raise ProfileRunStopped(
                f"user {user.id}: the account's provider is now {now}, "
                f"not {own}", kind="provider")
    if why is not None:
        raise ProfileRunStopped(f"user {user.id}: {why}")


def _drop_if_refused_after_call(user, model_id, response, job):
    """After a step's call returned: when the account's writing may no
    longer be read (``check_run_account``'s first part: a deletion or AI
    usage None that landed while the call ran), nothing of the output is
    saved or sent on; its cost row is written (the call was billed) and
    the run stops, as the window build's collector drops such a result.
    A change of provider while the call ran keeps the output: the call
    went to the provider the person had chosen when it was sent (as a
    batch already sent stays, #599), and the next step's check stops the
    run."""
    from backend.tasks import profile_windows
    why = profile_windows.reading_refused(user, _profile_read_at.get())
    if why is None:
        return
    _add_profile_cost_log(user, model_id, response)
    db.session.commit()
    raise ProfileRunStopped(f"user {user.id}: {job} not saved: {why}")


def _save_profile(user, model_id, profile_text, response,
                   source_tokens_used, source_data_cutoff,
                   generation_type, parent_profile_id=None, batch=False,
                   source_origin_stats=None, source_rendered_at=None, merged_profile_id=None,
                   window_set=None, covers_start=None, date_line_start=None,
                   date_line_tokens=None, read_at=None):
    """Save a new UserProfile and log API cost. Returns the profile.

    read_at: when the step read its input (a batch item's render, a
    synchronous run's start, ``profile_read_started``). A version whose
    input was read before a "Delete all my content" is not saved: the
    cost is logged and ReadBeforeDeletion raised (#590). Unknown falls
    back to ``source_rendered_at``, then counts as before.

    batch=True records the Batch API discount in the cost log (issue #173).
    source_rendered_at: when the window this version covers was rendered
    (the continue rule's boundary between unfinished chain and growth).
    merged_profile_id: on a rebuild's merge step, the user's version it
    merged (#183).
    window_set / covers_start: a window set's row (#545). The stored text
    then starts with the window's own dates, "[Covers A to B (N tokens)]",
    A being ``date_line_start`` and N ``date_line_tokens`` (the window's
    own units, where source_tokens_used is cumulative)."""
    from backend.utils.privacy import PrivacyLevel
    from backend.utils.hidden_rows import (
        ReadBeforeDeletion, corpus_changed,
    )

    total_tokens = response["total_tokens"]

    _add_profile_cost_log(user, model_id, response, batch=batch)
    if read_at is None:
        read_at = _profile_read_at.get() or source_rendered_at
    if corpus_changed(user.id, read_at):
        # "Delete all my content" hid the content this version was built
        # from while it was being generated, or the version read during a
        # deletion that has been restored since (#590): the cost is
        # logged, the version is not saved. A restore makes the restored
        # profile the one in use, so a from-scratch step of the new
        # writing alone must not replace it (review of #630).
        db.session.commit()
        raise ReadBeforeDeletion(
            f"user {user.id}: read content deleted since")
    # A saved version ends a refusal streak (#368) and whatever error the
    # admin column showed for it.
    if user.profile_seed_error:
        user.profile_seed_error = None
    # A version read the user's writing: one that is not public-only marks
    # the user for good (utils/profile_providers).
    from backend.utils.profile_providers import note_private_read
    note_private_read(user)

    new_profile = UserProfile(
        user_id=user.id, generated_by=model_id,
        tokens_used=total_tokens,
        privacy_level=PrivacyLevel.PRIVATE,
        # ai_usage follows the user's global default; profile generation is
        # gated to 'chat'/'train' users in profile_eligible_query (#191).
        ai_usage=user.default_ai_usage,
        source_tokens_used=source_tokens_used,
        source_data_cutoff=source_data_cutoff,
        source_origin_stats=source_origin_stats,
        source_rendered_at=source_rendered_at,
        generation_type=generation_type,
        parent_profile_id=parent_profile_id,
        merged_profile_id=merged_profile_id,
        window_set=window_set,
        covers_start=covers_start,
    )
    new_profile.set_content(
        format_date_metadata(
            covers_start=date_line_start,
            covers_end=source_data_cutoff,
            tokens=(source_tokens_used if date_line_tokens is None
                    else date_line_tokens),
        ) + profile_text
    )
    db.session.add(new_profile)
    db.session.commit()
    return new_profile


def _add_profile_cost_log(user, model_id, response, batch=False,
                          refused=False):
    db.session.add(APICostLog(
        user_id=user.id, model_id=model_id,
        request_type="profile_batch" if batch else "profile",
        # A refused call is a consecutive failure for the backoff (#368).
        request_ref=REFUSED_REF if refused else None,
        **llm_cost_log_fields(model_id, response, batch=batch),
    ))


def refuse_truncated_profile(user, model_id, response, job, batch=False,
                             problem=None):
    """Guard before a profile version is saved from model output (#368).

    ``problem``: why the output is not a profile although the API flagged
    nothing (``profile_output_problem``, e.g. a refusal written as text);
    handled like a refusal. Passed by the window set's merges (#545)."""
    if problem and not (response.get("truncated") or is_refused(response)):
        response = dict(response, refused=True)
        logger.warning("Profile output for user %s (%s, model %s) is not a "
                       "profile: %s", user.id, job, model_id, problem)
    return _refuse_truncated_profile(user, model_id, response, job, batch)


def _refuse_truncated_profile(user, model_id, response, job, batch=False):
    """Guard before a profile version is saved from model output (#368).

    A version cut off at the output limit — empty, or stopped mid-document
    — would become the chain tip, the "previous profile" the next chunk
    or update builds on, and the profile would lose everything the cut-off
    left out. Instead: write the cost row (the call was billed, marked
    refused for the backoff), save no version, and raise
    EmptyTruncatedOutputError so the job fails. The last good version
    stays the tip, and the next run resumes from it once the backoff
    (utils/refusal_backoff.py) allows: one more try after an hour, then
    the job stops for this user."""
    refused = is_refused(response)
    if not (response.get("truncated") or refused):
        return
    # A model refusal (#470) is handled the same way: its text, empty or
    # partial, is never a profile.
    _add_profile_cost_log(user, model_id, response, batch=batch,
                          refused=True)
    db.session.commit()
    empty = is_empty_truncated(response)
    what = "refused by the model" if refused else "output cut off"
    n, until, stopped = refusal_backoff.profile_backoff_state(user.id)
    if stopped:
        # Second refusal in a row: no more automatic runs for this user.
        # Shown in the admin Profile column (seed_error); the next saved
        # version clears it.
        user.profile_seed_error = (
            f"Stopped: {what} {n} times in a row "
            f"({job}); runs again after an import, a saved version "
            f"or Build profile")[:255]
        db.session.commit()
        refusal_backoff.report_stop(
            user.id, f"profile {job}", n, model_id,
            "profile_batch" if batch else "profile",
            cause=(refusal_backoff.REFUSED_CAUSE if refused
                   else refusal_backoff.CUT_OFF_CAUSE))
    else:
        logger.warning(
            "Profile output not saved for user %s (%s, model %s, %s, "
            "empty=%s, output_tokens=%s): no version saved, the previous "
            "one stays; refusal %d, next try after %s", user.id, job,
            model_id, what, empty, response.get("output_tokens"), n, until)
    raise EmptyTruncatedOutputError(
        f"profile {job} for user {user.id}", model_id,
        response.get("output_tokens"), empty=empty, refused=refused)


class ProfileBaseMoved(Exception):
    """A version this run did not save became the update base while the
    run was working (``base_moved``). The run ends without saving the
    step; the next run starts from the newest version."""


def base_moved(user_id, base_id):
    """Whether a version newer than ``base_id``, the version a profile step
    builds on, is now the update base (``profile_update_base``): the user
    edited the profile (an edit is a new version, #183), reverted it from
    the history, or an import re-tipped the chain while the step ran.
    Saving the step would put a version that never saw that one on top of
    it, and the next update would build on the step, so the edit would be
    lost. A from-scratch step (``base_id`` None) reads no earlier version
    and is never stopped."""
    if base_id is None:
        return False
    current = profile_update_base(user_id)
    return current is None or current.id != base_id


def discard_step_output(user, model_id, response, job, batch=False):
    """The output of a step whose base moved (``base_moved``): the cost row
    is written, since the call was billed, and no version is saved."""
    _add_profile_cost_log(user, model_id, response, batch=batch)
    db.session.commit()
    logger.info(
        "User %s: a newer profile version was saved while the %s ran (an "
        "edit, a revert or an import); its output is not saved, and the "
        "next run starts from the newest version", user.id, job)


# ── #183: a rebuild merges the user's version at its date ────────────────
# Peter (voice review, 2026-10-20), option 2: when a chain is rebuilt from
# an earlier point — a from-scratch build (an import older than the chain,
# a ladder step, admin Build profile, a repair) or an import's re-tip —
# the user's version the old chain carried is merged into the new chain
# when the new chain reaches its date. One integration call merges the
# rebuilt version and the user's version (main's integration prompt, main's
# user note before the user's version), and the rebuild continues from the
# merge.
#
# #421: every version of the user's the old chain carried is merged, oldest
# first, each at its date, not only the newest. The pending merge
# (User.profile_pending_merge_id) stays the newest one; the older ones are
# read from its lineage (``user_versions_to_merge``). Peter (voice review,
# 2026-11-10), option (c): the newest is merged whole, an older one only
# for the lines no newer one changed, and not at all when none of its own
# changes is left (``user_merge_input``, utils/profile_edit_diff). The
# window path's final does the same (profile_windows.final_user_versions).

def carried_user_version(profile):
    """The newest version the user wrote that ``profile`` carries: the
    first found walking its lineage (the version, then its parents) that is
    a version the user wrote (generated_by "user") or a merge step, which
    stands for the user's version it merged (merged_profile_id). Only
    AI-readable versions count. None when the lineage has neither. Reads
    metadata only; nothing is decrypted."""
    seen = set()
    current = profile
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.ai_usage in AI_ALLOWED:
            if current.generated_by == "user":
                return current
            if current.merged_profile_id:
                merged = UserProfile.query.get(current.merged_profile_id)
                if (merged is not None and merged.user_id == current.user_id
                        and merged.ai_usage in AI_ALLOWED):
                    return merged
        if current.parent_profile_id is None:
            return None
        current = UserProfile.query.get(current.parent_profile_id)
    return None


_LINEAGE_COLUMNS = (
    UserProfile.id, UserProfile.user_id, UserProfile.parent_profile_id,
    UserProfile.generated_by, UserProfile.ai_usage,
    UserProfile.merged_profile_id)


def _lineage_row(profile_id):
    """A version's lineage columns (no content), or None."""
    return db.session.query(*_LINEAGE_COLUMNS).filter(
        UserProfile.id == profile_id).first()


def _lineage_rows(profile_id, seen):
    """The lineage of version ``profile_id`` (the version, then its
    parents) as lineage rows, newest first. Stops at a version in ``seen``,
    which collects the ids walked."""
    current = _lineage_row(profile_id) if profile_id else None
    while current is not None and current.id not in seen:
        seen.add(current.id)
        yield current
        if current.parent_profile_id is None:
            return
        current = _lineage_row(current.parent_profile_id)


def _merged_version_row(row):
    """The user's version a merge step ``row`` stands for, as a lineage
    row, when it is the same user's and AI-readable; else None."""
    if not row.merged_profile_id:
        return None
    merged = _lineage_row(row.merged_profile_id)
    if (merged is None or merged.user_id != row.user_id
            or merged.ai_usage not in AI_ALLOWED):
        return None
    return merged


def _users_by_writing(row):
    return row.generated_by == "user" and row.ai_usage in AI_ALLOWED


def _user_rounds(profile):
    """The rounds of the user's edits ``profile`` carries, oldest first:
    [(id, folded ids)]. A round is the version ``carried_user_versions``
    keeps; its folded ids are the versions a merge step merged that the
    round's own version replaced (an edit of the version the merge saved),
    whose changes the round's own diff does not show (#421 (c)). Saves of
    the user's in a row are not listed: the round's diff, measured from the
    version the first of them edited (``_round_base_id``), holds them."""
    found, ids = [], set()
    child = None
    for row in _lineage_rows(profile.id if profile else None, set()):
        if row.ai_usage in AI_ALLOWED:
            carried = (row if row.generated_by == "user"
                       else _merged_version_row(row))
            if carried is not None and carried.id not in ids:
                ids.add(carried.id)
                if child is None or not _users_by_writing(child):
                    found.append((carried.id, []))
                elif carried is not row and found:
                    found[-1][1].append(carried.id)
        child = row
    found.reverse()
    return found


def carried_user_versions(profile):
    """Every version the user wrote that ``profile`` carries, oldest first,
    the newest (``carried_user_version``) last: walking its lineage, each
    version the user wrote (generated_by "user") and each user's version a
    merge step merged (merged_profile_id). Only AI-readable versions count.

    A version the user replaced with the next version in the lineage, also
    one of theirs (saves with no model step in between: an edit of their
    own edit, or of the merge that merged it), is left out: the later save
    holds that text as the user left it (#421). Reads metadata only;
    nothing is decrypted. Returns ids."""
    return [vid for vid, _folded in _user_rounds(profile)]


def held_user_versions(base):
    """The ids of the versions the user wrote that ``base`` already holds:
    every one in its lineage, every one a merge step in it merged, and
    everything such a merged version holds in turn. A rebuilt chain at
    ``base`` merges none of them again. Metadata only."""
    held, seen = set(), set()
    stack = [base.id] if base is not None else []
    while stack:
        for row in _lineage_rows(stack.pop(), seen):
            if row.ai_usage not in AI_ALLOWED:
                continue
            if row.generated_by == "user":
                held.add(row.id)
                continue
            merged = _merged_version_row(row)
            if merged is not None:
                held.add(merged.id)
                stack.append(merged.id)
    return held


def user_versions_to_merge(pending, base):
    """The versions of the user's a rebuilt chain at ``base`` still has to
    merge, oldest first, for the pending merge ``pending`` (the newest
    version the old chain carried): ``carried_user_versions(pending)``
    without those ``base`` holds. ``base`` None (a from-scratch build
    before its first step) holds none. Returns versions."""
    held = held_user_versions(base)
    return [UserProfile.query.get(vid)
            for vid in carried_user_versions(pending) if vid not in held]


def _round_base_id(version_id):
    """The version a round of the user's saves edited: the first version
    in ``version_id``'s lineage, after it, that the user did not write
    (saves in a row are one round). None for a profile written by hand.
    Metadata only."""
    seen = set()
    row = _lineage_row(version_id) if version_id else None
    while row is not None and row.parent_profile_id and row.id not in seen:
        seen.add(row.id)
        row = _lineage_row(row.parent_profile_id)
        if row is not None and row.generated_by != "user":
            return row.id
    return None


def _diff_text(user_id, version_id, texts):
    """A version's text for #421 (c)'s line diff, read once per call
    (``texts``): "" for none, a missing version, another user's, or one no
    model may read. Only the older round's own text is ever sent."""
    if version_id not in texts:
        version = (db.session.get(UserProfile, version_id)
                   if version_id else None)
        readable = (version is not None and version.user_id == user_id
                    and version.ai_usage in AI_ALLOWED)
        texts[version_id] = (version.get_content() or "") if readable else ""
    return texts[version_id]


class ReducedUserVersion:
    """A version of the user's as an older round's merge reads it (#421
    (c)): the version, with ``content`` (its text without the lines a
    newer round of the user's changed) in place of its text. Everything
    else, the id and the dates the labels give included, is the version's."""

    def __init__(self, version, content):
        self._version = version
        self._content = content

    def get_content(self):
        return self._content

    def __getattr__(self, name):
        return getattr(self._version, name)


def user_merge_input(version, newest):
    """What a rebuild's merge reads for ``version``, one of the user's
    rounds of edits that ``newest`` carries (#421, Peter 2026-11-10: option
    (c)). ``newest`` itself is read whole. An older round is read without
    every line a newer round of the user's changed
    (utils/profile_edit_diff), a ReducedUserVersion, or as itself when no
    line was; None when none of its own changes is left: it is not merged.
    The newer rounds are those after it in ``newest``'s lineage, with the
    merged versions they replaced (``_user_rounds``). Decrypts the round,
    the newer ones and the versions each edited, never anything else."""
    if newest is None or version.id == newest.id:
        return version
    rounds = _user_rounds(newest)
    ids = [vid for vid, _folded in rounds]
    if version.id not in ids:
        return version
    newer = [vid for vid, folded in rounds[ids.index(version.id) + 1:]
             for vid in [vid] + folded]
    from backend.utils.profile_edit_diff import older_edit
    texts = {}
    uid = version.user_id
    result = older_edit(
        _diff_text(uid, _round_base_id(version.id), texts),
        _diff_text(uid, version.id, texts),
        [(_diff_text(uid, _round_base_id(vid), texts),
          _diff_text(uid, vid, texts)) for vid in newer])
    logger.info("User %s: the user's version %s against %d newer saves: "
                "%d of its %d changed lines left, %d lines left out (#421)",
                uid, version.id, len(newer), result.kept, result.changes,
                result.removed)
    if result.text is None:
        return None
    if result.removed == 0:
        return version
    return ReducedUserVersion(version, result.text)


def holds_version(profile, version_id):
    """Whether ``profile`` was written on version ``version_id``: it is in
    its lineage, or a merge step there merged it. Metadata only."""
    return any(version_id in (row.id, row.merged_profile_id)
               for row in _lineage_rows(profile.id, set()))


def pending_merge_version(user):
    """The newest version of the user's a rebuild or a re-tip in progress
    still has to merge (User.profile_pending_merge_id), or None. The older
    versions it carries are merged before it (``user_versions_to_merge``)."""
    version_id = getattr(user, "profile_pending_merge_id", None)
    if not isinstance(version_id, int) or not version_id:
        return None
    version = UserProfile.query.get(version_id)
    if (version is None or version.user_id != user.id
            or version.ai_usage not in AI_ALLOWED):
        return None
    return version


def plan_user_version_merge(user, old_base, new_base=None):
    """Record which versions of the user's the new chain must merge, when a
    chain is rebuilt from an earlier point: at the start of a from-scratch
    build (``new_base`` None) and when an import re-tips the chain at
    ``new_base``. They are the versions of the user's the old chain carried
    (``carried_user_versions(old_base)``); the newest is recorded, and the
    older ones are read from its lineage as the rebuild goes (#421).
    Nothing is recorded when the new chain already holds them all (a re-tip
    at the newest one or after it), and a merge already pending (an
    interrupted rebuild) is kept, unless the user saved a version after the
    pending one that does not hold it (#619): only one can be recorded, and
    the newest version the user saved wins. The caller commits."""
    carried = carried_user_version(old_base) if old_base is not None else None
    if carried is None:
        return None
    pending = pending_merge_version(user)
    if pending is not None and pending.created_at >= carried.created_at:
        return None
    to_merge = user_versions_to_merge(carried, new_base)
    if not to_merge:
        return None
    user.profile_pending_merge_id = carried.id
    logger.info("User %s: the rebuilt chain will merge the user's versions "
                "%s at %s", user.id, [v.id for v in to_merge],
                [merge_date(v) for v in to_merge])
    return carried


def settled_pending_merge(user, base):
    """The version of the user's to merge next on ``base``, or None: the
    oldest of ``user_versions_to_merge`` for the pending merge. A base that
    already holds every one of them (it was rebuilt on them, or the run
    that recorded them stopped before its first step) ends the pending
    merge without a call, so a version is never merged with itself. The
    caller commits."""
    pending = pending_merge_version(user) if base is not None else None
    if pending is None:
        return None
    to_merge = user_versions_to_merge(pending, base)
    if not to_merge:
        user.profile_pending_merge_id = None
        logger.info("User %s: version %s already holds the user's version "
                    "%s; no merge", user.id, base.id, pending.id)
        return None
    return to_merge[0]


def next_user_merge(user, base, more_to_read):
    """The merge step due on the rebuilt chain's version ``base`` (#183,
    #421), as what the merge reads (``user_merge_input``), or None. The
    user's rounds still to merge are taken oldest first; the first one not
    due (``merge_due``) ends the search. An older round with none of its
    own changes left is passed over without a call (Peter, 2026-11-10:
    option (c)); the pending version, the newest, is always merged.
    ``more_to_read``: a callable, asked only when a merge is pending,
    saying whether the run has older writing left to read. The caller
    commits (``settled_pending_merge``)."""
    if settled_pending_merge(user, base) is None:
        return None
    pending = pending_merge_version(user)
    more = more_to_read()
    for version in user_versions_to_merge(pending, base):
        if not merge_due(user, base, version, more):
            return None
        merged = user_merge_input(version, pending)
        if merged is not None:
            return merged
        logger.info("User %s: every change of the user's version %s was "
                    "changed again by a newer one; not merged (#421)",
                    user.id, version.id)
    return None


def merge_date(version):
    """The date the new chain merges the user's version at: the end of the
    writing it covers (its cutoff), or, for a profile written by hand that
    covers no writing, the time it was written."""
    return version.source_data_cutoff or version.created_at


def merge_due(user, base, version, more_to_read):
    """Whether the rebuilt chain, now at ``base``, merges ``version``: it
    has read the writing up to the version's date, or the run has nothing
    older left to read (``more_to_read`` False; the version is newer than
    all of the writing)."""
    if base is None or version is None:
        return False
    cutoff = base.source_data_cutoff
    if cutoff is not None and cutoff >= merge_date(version):
        return True
    return not more_to_read


def _merge_generation_type(base):
    """A merge is a step of the chain it joins: "iterative" in a
    from-scratch build, "update" after a re-tip, and "initial" after a
    single-chunk build, where it is the run's final version."""
    if base.generation_type in ("iterative", "update", "initial"):
        return base.generation_type
    return "update"


def build_merge_messages(user_id, base, version):
    """The merge call's messages: the rebuilt chain's version, then the
    user's version, with main's integration prompt and message format and
    main's user note before the user's version. Both are full profiles
    covering the writing from the start, so both spans start at "start"."""
    return _integration_messages(user_id, [base, version], cumulative=True)


def save_merge(user, model_id, response, base, version, batch=False,
               read_at=None):
    """Save the merge as the chain's next version: the rebuilt version is
    its parent and it carries that version's coverage, so the rebuild goes
    on from it as from the version it merged. The merge of the pending
    version, the newest of the user's versions to merge (#421), clears the
    pending merge, unless it was saved as 'none' (the account was switched
    while the call ran): such a version is never a base, so the merge runs
    again once the account allows AI."""
    merged = _save_profile(
        user, model_id, response["content"], response,
        source_tokens_used=base.source_tokens_used,
        source_data_cutoff=base.source_data_cutoff,
        generation_type=_merge_generation_type(base),
        parent_profile_id=base.id, batch=batch,
        source_origin_stats=base.source_origin_stats,
        source_rendered_at=base.source_rendered_at,
        merged_profile_id=version.id, read_at=read_at)
    if (user.profile_pending_merge_id == version.id
            and merged.ai_usage in AI_ALLOWED):
        user.profile_pending_merge_id = None
        db.session.commit()
    logger.info("User %s: merged the user's version %s into the rebuilt "
                "chain at version %s -> %s", user.id, version.id, base.id,
                merged.id)
    return merged


def _do_merge(self, user, model_id, base, version, api_keys):
    """The synchronous merge step. Returns (text, saved version)."""
    messages = build_merge_messages(user.id, base, version)
    if base_moved(user.id, base.id):
        raise ProfileBaseMoved(f"user {user.id}: merge")
    check_run_account(user, model_id)
    self.update_state(state='PROGRESS', meta={
        'progress': 85, 'status': 'Merging your own version'
    })
    # One-shot: ends with the integration prompt (#803).
    response = LLMProvider.get_completion(model_id, messages, api_keys,
                                          user_id=user.id, one_shot=True)
    _drop_if_refused_after_call(user, model_id, response, "merge")
    refuse_truncated_profile(user, model_id, response, "merge")
    _discard_if_base_moved(user, model_id, base.id, response, "merge")
    return response["content"], save_merge(
        user, model_id, response, base, version)


def _before_step(self, user, model_id, base_id, api_keys, job):
    """The sync loop's checks before a step builds on ``base_id``: raise
    ProfileBaseMoved when a newer version is the base, else run the merge
    step when one is due (``_merge_if_due``)."""
    if base_moved(user.id, base_id):
        raise ProfileBaseMoved(f"user {user.id}: {job}")
    return _merge_if_due(self, user, model_id, base_id, api_keys)


def _after_step_call(user, model_id, base_id, response, job):
    """After a chunk's call. A from-scratch first chunk (no base) plans the
    merge again: a version the user saved during the call cleared the
    pending merge in the route and is now the update base, so the newest
    version of the user's is the one the new chain merges (#183). A chunk
    with a base checks that it is still the base (``_discard_if_base_moved``)."""
    if base_id is None:
        plan_user_version_merge(user, profile_update_base(user.id))
        return
    _discard_if_base_moved(user, model_id, base_id, response, job)


def _discard_if_base_moved(user, model_id, base_id, response, job):
    """After a step's call: when the base moved meanwhile, log the cost,
    save nothing and raise ProfileBaseMoved."""
    if base_moved(user.id, base_id):
        discard_step_output(user, model_id, response, job)
        raise ProfileBaseMoved(f"user {user.id}: {job}")


def _merge_if_due(self, user, model_id, base_id, api_keys, run_ends=False):
    """The sync loop's merge step (#183), when a version of the user's is
    still to merge (the oldest first, #421) and due on the chain's version
    ``base_id`` (``merge_due``; always when the run ends). Returns (text,
    saved version), or None."""
    base = UserProfile.query.get(base_id) if base_id is not None else None
    version = next_user_merge(
        user, base, lambda: (not run_ends
                             and should_continue_chain(user, base)))
    if version is None:
        return None
    return _do_merge(self, user, model_id, base, version, api_keys)


def retip_profile_chain(user_id, version):
    """Make ``version`` the chain tip again by writing a "revert" copy of
    it, stamped with the present moment as its render time. Everything
    unread as of now — the range that later versions had covered, freshly
    imported data, organic writing since — then counts as the unfinished
    chain: the seeder / heartbeat continues from here and the planner
    covers it to the end in equal chunks. The superseded versions stay as
    history. Used by imports and by the repair script."""
    from backend.utils.privacy import PrivacyLevel
    copy = UserProfile(
        user_id=user_id,
        generated_by=version.generated_by,
        tokens_used=0,
        privacy_level=PrivacyLevel.PRIVATE,
        ai_usage=version.ai_usage,
        source_tokens_used=version.source_tokens_used,
        source_data_cutoff=version.source_data_cutoff,
        source_origin_stats=version.source_origin_stats,
        source_rendered_at=datetime.utcnow(),
        generation_type="revert",
        parent_profile_id=version.id,
    )
    copy.set_content(version.get_content())
    db.session.add(copy)
    db.session.flush()
    logger.info(
        "User %d: profile chain re-tipped at version %d (cutoff=%s)",
        user_id, version.id, version.source_data_cutoff)
    return copy


def _retip_lineage(tip):
    """The versions an import can re-tip at, tip first: the tip's parents
    with the chain's generation types, on through a version the user wrote
    (where ``_collect_iterative_chain`` stops) and through an integration
    the user edited or reverted to, down to the chunks it merged. An edit
    of an integration is a new version whose parent is the integration
    (#183); stopping there turned every import older than the edit's
    cutoff into a full rebuild. Integrations themselves are never a
    re-tip point."""
    lineage = []
    seen = set()
    current = tip
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.generation_type == "integration":
            child = lineage[-1] if lineage else None
            if child is None or not (child.generated_by == "user"
                                     or child.generation_type == "revert"):
                break
        elif current.generation_type in (
                "iterative", "update", "initial", "revert"):
            lineage.append(current)
        else:
            break
        if current.parent_profile_id is None:
            break
        current = UserProfile.query.get(current.parent_profile_id)
    return lineage


def revert_profile_for_import(user_id, earliest_imported_created_at,
                              own_run=None):
    """Invalidate only the profile versions an import touches.

    A version is invalid when its window would have held the imported
    data: its cutoff is at or later than the earliest imported timestamp
    (a window takes every node on its cutoff's own second and the next
    one starts strictly after it, so a node imported onto that second
    belongs to this version, not a later one). The latest version of the
    CURRENT chain whose cutoff is strictly before that timestamp is still
    valid and becomes the chain tip again (``retip_profile_chain``); the
    newer versions are superseded and the chain is regenerated from there
    to the end. When no version is valid — the import predates the
    chain's root, or no version carries a cutoff — the whole chain is
    invalidated and a from-scratch build is flagged.

    A large build's window set (#545) keeps its windows that end before
    the timestamp and reads the rest again (``_retip_window_set``; #625,
    Peter 2026-11-11: only the part of the user's history from the
    import's oldest change on is regenerated), also when the profile in
    use is a version the user saved on the set's final.

    While the user's window work is in the Batch queue or being rendered
    (``import_retip_waits``), nothing is invalidated yet (#639): the work
    in flight would land in the set it was built for and leave a re-tip
    made now behind, and a first build's window, once collected, would
    clear a rebuild flag set now. The date is kept on the user
    (``User.profile_import_retip_from``, the oldest of several imports')
    and applied once nothing is in flight (``apply_waiting_import_date``);
    a date kept that way is applied with this one, whichever is older.
    ``own_run``: the task id of the advance that applies it, whose own
    run does not count as work under way.

    Returns ``("full", None)`` (flag set), ``("revert", copy)``,
    ``("deferred", None)`` (the date waits) or ``("none", tip)`` when
    nothing is invalidated: no parseable timestamp, or the import is newer
    than the tip's cutoff.

    The user's row is locked for the rest of the caller's transaction
    (``_lock_user_row``): two hand-offs, or a hand-off and the applier,
    run one after the other, and the waiting date is read after the lock,
    so neither writes over the other's older date.
    """
    user = _lock_user_row(user_id)
    waiting = user.profile_import_retip_from if user is not None else None
    dates = [d for d in (earliest_imported_created_at, waiting)
             if d is not None]
    earliest_imported_created_at = min(dates) if dates else None
    if (earliest_imported_created_at is not None and user is not None
            and import_retip_waits(user, own_run)):
        if waiting != earliest_imported_created_at:
            user.profile_import_retip_from = earliest_imported_created_at
        logger.info(
            "User %d: import dated %s waits for the profile work in flight; "
            "the profile is re-tipped from it once that work is collected",
            user_id, earliest_imported_created_at)
        return "deferred", None
    if waiting is not None:
        user.profile_import_retip_from = None
    profiles = UserProfile.query.filter(
        UserProfile.user_id == user_id,
        UserProfile.generation_type != 'integration'
    ).order_by(UserProfile.created_at.desc()).all()

    def _flag_full():
        user = User.query.get(user_id)
        if user:
            user.profile_needs_full_regen = True
        return "full", None

    if not profiles:
        return _flag_full()
    tip = profiles[0]
    from backend.utils.profile_versions import (
        SET_INTERNAL_TYPES, window_set_tip)
    if tip.generation_type in SET_INTERNAL_TYPES:
        # A large build's window set (#545): an import newer than the
        # set's tip is new writing for its next window; an older one
        # re-tips the set before it (#625), or, where that is not
        # possible, rebuilds it from scratch.
        set_tip = window_set_tip(user_id, tip.window_set) or tip
        if earliest_imported_created_at is None or (
                set_tip.source_data_cutoff is not None
                and set_tip.source_data_cutoff < earliest_imported_created_at):
            return "none", set_tip
        return (_retip_window_set(user_id, tip.window_set,
                                  earliest_imported_created_at)
                or _flag_full())
    if earliest_imported_created_at is None:
        return "none", tip

    # Walk the CURRENT chain (tip -> root), not every version the account
    # ever had: provisional-ladder builds and older from-scratch rebuilds
    # stay in the table unchained, and re-tipping at one of those would
    # continue the chain from a base the pipeline already discarded.
    chain = _retip_lineage(tip)   # tip first
    valid = next(
        (p for p in chain
         if p.source_data_cutoff
         and p.source_data_cutoff < earliest_imported_created_at),
        None)
    if valid is None:
        # The chain may start on a window set's final (a version the user
        # saved on it, and the chained updates after it): the set is
        # re-tipped before the import instead (#625).
        set_id = _window_set_under(chain)
        return ((_retip_window_set(user_id, set_id,
                                   earliest_imported_created_at)
                 if set_id else None)
                or _flag_full())
    if valid.id == tip.id:
        return "none", valid
    logger.info(
        "User %d: import dated %s invalidates %d profile version(s) after "
        "version %d", user_id, earliest_imported_created_at,
        sum(1 for p in chain if p.created_at > valid.created_at), valid.id)
    old_base = profile_update_base(user_id)
    copy = retip_profile_chain(user_id, valid)
    # The regenerated chain merges the user's version the old chain carried
    # (an edit made after the re-tip point) at its date (#183, option 2).
    user = User.query.get(user_id)
    if user is not None:
        plan_user_version_merge(user, old_base, new_base=copy)
    return "revert", copy


def _window_set_under(lineage):
    """The window set (#545) whose final the oldest version of ``lineage``
    (``_retip_lineage``, tip first) was saved on: a version the user wrote
    on the set's final or reverted to it, with the chained updates after
    it. None when the lineage does not start on a set's final, or that set
    is not the user's newest one (a rebuild started a newer set since)."""
    from backend.utils.profile_versions import current_window_set
    if not lineage or not lineage[-1].parent_profile_id:
        return None
    parent = db.session.get(UserProfile, lineage[-1].parent_profile_id)
    if (parent is not None and parent.generation_type == "integration"
            and parent.window_set
            and parent.window_set == current_window_set(parent.user_id)):
        return parent.window_set
    return None


def _profile_run_active(user, own_run=None):
    """Whether a profile window run of ``user``'s other than ``own_run``
    is under way: an advance holds the user's run lock, or an advance has
    claimed the user's build (its guard, with ``profile_batch_pending``,
    which ``profile_windows._claim`` sets) and the guard is not stale. An
    advance renders its windows for minutes before anything is in the
    batch, into the set it chose when it started; a re-tip made meanwhile
    would be left behind by the windows it saves later (review of #637).
    The claim counts too when the run lock cannot be read (no Redis). A
    synchronous task's guard alone does not count: it chooses its base
    when it starts and stops at the next step when an import moves it
    (``base_moved``), and one that hands off to the window path claims
    the build first (#639)."""
    from backend.tasks import profile_windows as pw
    running = pw._running_run(user.id)
    if running is not None and running != own_run:
        return True
    guard = user.profile_generation_task_id
    return bool(guard and guard != own_run and user.profile_batch_pending
                and not _is_task_stale(user))


def import_retip_waits(user, own_run=None):
    """Whether an import's re-tip of ``user``'s profile waits (#639):
    window work of the user's is in the Batch queue, or a window run other
    than ``own_run`` is under way (``_profile_run_active``). Metadata
    only."""
    from backend.tasks import profile_windows as pw
    if pw.inflight_items(user.id):
        return True
    return _profile_run_active(user, own_run)


def apply_waiting_import_date(user, own_run=None):
    """Apply the import date that waited for the user's window work in
    flight (``User.profile_import_retip_from``, #639), once nothing is in
    flight: the profile is re-tipped from it as the import's hand-off
    would have done (``revert_profile_for_import``), so the windows that
    end before it are kept and the rest is read again. Called before the
    next build is chosen: by the advance before it picks its set
    (``own_run``: its task id), by the batch seeder's gate and by the
    synchronous check. With no profile version yet, or a rebuild from
    scratch flagged, there is nothing to invalidate: that build reads
    everything anyway.

    The user's row is locked from the check to the commit
    (``_lock_user_row``), so an import's hand-off running at the same time
    waits and then sees the re-tip. A re-tip that raises (a version that
    cannot be decrypted, say) is rolled back, so the date stays for the
    next pass; it is recorded in the admin Profile column
    (``profile_seed_error``) and logged as an error, and "error" is
    returned: callers that loop over users go on with the next one.

    Returns the action (``revert_profile_for_import``'s), "deferred" while
    the work is still in flight, "error", or None when no date waits.
    Commits."""
    if user is None or user.profile_import_retip_from is None:
        return None
    user_id = user.id
    try:
        user = _lock_user_row(user_id)
        if user is None or user.profile_import_retip_from is None:
            db.session.commit()          # another pass applied it
            return None
        if import_retip_waits(user, own_run):
            db.session.commit()          # releases the row
            return "deferred"
        retip = (not user.profile_needs_full_regen
                 and db.session.query(UserProfile.id).filter(
                     UserProfile.user_id == user_id,
                     UserProfile.generation_type != 'integration'
                 ).first() is not None)
        if retip:
            action, _version = revert_profile_for_import(
                user_id, None, own_run)
        else:
            user.profile_import_retip_from = None
            action = "none"
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        soft_limit.reraise(e)
        failure = describe_exception(e)
        user = db.session.get(User, user_id)
        if user is not None:
            user.profile_seed_error = (
                f"{RETIP_FAILED_NOTE}: {failure}")[:255]
            db.session.commit()
        logger.error(
            "User %d: the re-tip for an import date that waited for the "
            "profile work in flight failed (%s); the date stays and the "
            "next pass tries again", user_id, failure)
        return "error"
    logger.info("User %d: the import date that waited for the profile work "
                "in flight is applied: %s", user_id, action)
    return action


# The admin Profile column's note for a waiting import date whose re-tip
# raised (``apply_waiting_import_date``).
RETIP_FAILED_NOTE = "Re-tip after an import failed"


def _lock_user_row(user_id):
    """The user's row, read again and locked until the transaction ends
    (SELECT ... FOR UPDATE on Postgres; SQLite has no row locks and runs
    one writer at a time). Serializes an import's hand-off with another
    hand-off and with the applier of a waiting date (#639)."""
    return (db.session.query(User).filter(User.id == user_id)
            .populate_existing().with_for_update().one_or_none())


def _copy_set_row(row, set_id, created_at, parent_id):
    """A copy of the window set row ``row`` (a window or a group) in set
    ``set_id``. The stored text is copied as stored, encrypted when the
    row is: nothing is decrypted."""
    copy = UserProfile(
        user_id=row.user_id, generated_by=row.generated_by, tokens_used=0,
        privacy_level=row.privacy_level, ai_usage=row.ai_usage,
        source_tokens_used=row.source_tokens_used,
        source_data_cutoff=row.source_data_cutoff,
        source_origin_stats=row.source_origin_stats,
        source_rendered_at=row.source_rendered_at,
        generation_type=row.generation_type, parent_profile_id=parent_id,
        merged_profile_id=row.merged_profile_id, window_set=set_id,
        covers_start=row.covers_start, created_at=created_at)
    copy.content = row.content
    db.session.add(copy)
    return copy


def _retip_window_set(user_id, set_id, earliest):
    """Re-tip the window set ``set_id`` (#545) for an import whose oldest
    change is dated ``earliest`` (#625; Peter, 2026-11-11: "only the
    second part since the new conversation should be regenerated").

    The set's windows that end before that date hold none of the import
    and are kept: they are copied into a new set, with the groups that
    merge only them and are current, and the copy of the last one is
    stamped with the present moment as its render time (as
    ``retip_profile_chain`` stamps its copy). The writing after it, the
    import's and everything the later windows had read, is then the new
    set's unfinished range (the continue rule): new windows read it, and
    the new set's final merges them with the kept ones. Until that final
    is saved, the profile in use stays as it is; the old set stays as
    history. The versions of the user's the profile in use carries are
    merged by the new final at their dates (``plan_user_version_merge``,
    #183).

    No window ends before the date: the profile the set continues (its
    base) is re-tipped as a chain is, at its latest version that ends
    before the date, when the set has a final for that copy to replace.

    Returns ``("revert", copy)``, or None when the set is not re-tipped:
    the window path is off, or nothing before the date can be kept. The
    caller then flags a rebuild from scratch, as before. Never called while
    something of the user's set is in the batch or a window run of the
    user's is under way: the caller keeps the date until that work is
    collected (``import_retip_waits``, #639)."""
    from backend.tasks import profile_windows as pw
    from backend.utils.profile_versions import latest_set_final
    user = db.session.get(User, user_id)
    if user is None or not set_id or not pw.enabled():
        return None
    windows = pw.set_windows(user_id, set_id)
    kept = [w for w in windows if w.source_data_cutoff is not None
            and w.source_data_cutoff < earliest]
    in_use = pw._visible_profile(user_id)
    if not kept:
        base_id = windows[0].parent_profile_id if windows else None
        base = db.session.get(UserProfile, base_id) if base_id else None
        if base is None or latest_set_final(user_id, set_id) is None:
            return None
        valid = next((p for p in _retip_lineage(base)
                      if p.source_data_cutoff
                      and p.source_data_cutoff < earliest), None)
        if valid is None:
            return None
        copy = retip_profile_chain(user_id, valid)
        plan_user_version_merge(user, in_use, new_base=copy)
        return "revert", copy

    new_set = pw.new_set_id()
    now = datetime.utcnow()
    copies = [_copy_set_row(w, new_set, now, w.parent_profile_id)
              for w in kept]
    tip = copies[-1]
    tip.source_rendered_at = now
    db.session.flush()
    # A group is kept when its windows are all kept and it is newer than
    # each of them (a window built again after it makes it stale); newer
    # than their copies too, so the new set's merge plan reuses it.
    first = {w.covers_start: i for i, w in enumerate(kept)}
    last = {w.source_data_cutoff: i for i, w in enumerate(kept)}
    groups = {}
    for g in pw._set_rows(user_id, set_id, ("group",)):
        i, j = first.get(g.covers_start), last.get(g.source_data_cutoff)
        if (i is not None and j is not None and i < j
                and pw._group_matches(g, kept[i:j + 1])):
            groups[(i, j)] = g          # rows come oldest first
    for (_i, j), g in sorted(groups.items()):
        _copy_set_row(g, new_set, now + timedelta(microseconds=1),
                      copies[j].id)
    db.session.flush()
    plan_user_version_merge(user, in_use, new_base=tip)
    logger.info(
        "User %d: import dated %s re-tips profile set %s: %d of its %d "
        "windows and %d groups kept in set %s", user_id, earliest, set_id,
        len(kept), len(windows), len(groups), new_set)
    return "revert", tip


def window_hand_off(user, task_id, integrate_only=False):
    """The synchronous task's hand-off (#545): a build that plans into two
    or more chunks, or the next step of a large build's window set, runs
    as independent versions on the Batch API, inside this task and under
    its id, so there is one implementation also for accounts not on the
    batch path. Returns the task's result, or None to go on as before."""
    if integrate_only:
        return None
    from backend.tasks import profile_windows
    if not profile_windows.wants_window_build(user):
        if profile_windows.remainder_meets_blocked(user):
            # The window path is off, and the chunk loop would send a
            # blocked range whole: nothing is built.
            logger.warning("User %s: the writing to read meets a blocked "
                           "range and the window path is off; no profile "
                           "update", user.id)
            return {"user_id": user.id, "profile_id": None,
                    "status": "completed",
                    "message": "Skipped: the writing meets a blocked range"}
        return None
    return profile_windows.run_advance_inline(user, task_id)


@celery.task(base=ProfileGenerationTask, bind=True)
def update_user_profile(self, user_id: int, model_id: str,
                        previous_profile_id: int = None,
                        integrate_only: bool = False):
    """
    Unified profile generation / update task.

    If previous_profile_id is provided, performs an incremental update
    using only new data written after the previous profile's cutoff.
    Otherwise, performs initial generation (possibly iterative if the
    source data exceeds the context window budget).

    integrate_only: only the integration over the chain ending at
    previous_profile_id — the retry of a run whose integration was
    refused (``integration_due``, #368).
    """
    logger.info(
        f"Starting profile update for user {user_id}, model {model_id}, "
        f"prev_profile={previous_profile_id}"
    )

    with flask_app.app_context():
        # /export/profile-progress?task_id= answers for this task id to
        # this user only, whatever the outcome.
        from backend.utils.task_owner import record_task_owner
        record_task_owner(self.request.id, user_id, flask_app.config)

        user = User.query.get(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")

        from backend.utils.spend import user_is_capped
        if user_is_capped(user):
            logger.warning(
                "User %s is spend-capped; skipping profile update", user_id)
            return
        if not account_allows_ai(user):
            logger.info(
                "User %s has opted out of AI usage; skipping profile update",
                user_id)
            return
        from backend.utils.hidden_rows import (
            ReadBeforeDeletion, account_on_hold,
        )
        if account_on_hold(user_id):
            logger.info("User %s: account being deleted; skipping profile "
                        "update", user_id)
            return
        # Every version this run saves was built from what it reads from
        # now on: one saved after a "Delete all my content" requested
        # meanwhile is dropped (#590, _save_profile).
        with profile_read_started():
            handed_off = window_hand_off(user, self.request.id, integrate_only)
            if handed_off is not None:
                return handed_off
            previous_profile_id = ai_readable_base_id(user_id, previous_profile_id)

            # Set concurrency guard
            user.profile_generation_task_id = self.request.id
            user.profile_generation_task_dispatched_at = datetime.utcnow()
            db.session.commit()

            success = False
            try:
                if model_id not in flask_app.config["SUPPORTED_MODELS"]:
                    raise ValueError(f"Unsupported model: {model_id}")

                model_cfg = flask_app.config["SUPPORTED_MODELS"][model_id]
                context_window = model_cfg.get("context_window", 200000)
                max_output_tokens = min(
                    model_cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
                    DEFAULT_MAX_OUTPUT_TOKENS)
                api_keys = get_api_keys_for_usage(flask_app.config, 'chat')

                if integrate_only and previous_profile_id:
                    result = _do_integration(
                        self, user, model_id, previous_profile_id, api_keys
                    ) or {'user_id': user.id, 'profile_id': None,
                          'status': 'completed',
                          'message': 'Nothing to integrate'}
                elif previous_profile_id:
                    result = _do_incremental_update(
                        self, user, model_id, previous_profile_id,
                        context_window, max_output_tokens, api_keys
                    )
                else:
                    result = _do_initial_generation(
                        self, user, model_id, max_output_tokens, api_keys
                    )

                success = True
                if result and result.get('profile_id'):
                    from backend.utils.notifications import notify_profile_ready
                    notify_profile_ready(user_id)
                return result

            # A stop returns a "stopped" result, not None, so no success is
            # shown for it (stopped_result).
            except ReadBeforeDeletion as e:
                logger.info("User %s: content deleted during the profile "
                            "update; nothing saved from it", user_id)
                return stopped_result(user_id, e)
            except ProfileRunStopped as e:
                # The account read again before a step: nothing more of the
                # run went out. The versions saved before stay; the next
                # scheduled run plans from them under the account's rules
                # then (after a change of provider, on the new one).
                logger.info("Profile run stopped: %s", e)
                return stopped_result(user_id, e)
            except ProfileBaseMoved as e:
                # The versions saved before the step stay; the next scheduled
                # run builds on the newest version (#183).
                logger.info("User %s: profile run ended early: a newer version "
                            "was saved while it ran", user_id)
                return stopped_result(user_id, e)
            except Exception as e:
                code = policy_block_code(e)
                if code:
                    # Final (Peter, 2026-11-04): the block's cost row stops
                    # the hourly trigger for this user; already reported by
                    # the provider call.
                    db.session.rollback()
                    stopped = User.query.get(user_id)
                    if stopped:
                        stopped.profile_seed_error = (
                            f"Stopped: the provider's content-policy filter "
                            f"blocked the profile update ({code}); runs again "
                            f"only after Build profile with the override"
                        )[:255]
                    refusal_backoff.record_policy_block(
                        user_id, "profile", model_id, code, "profile update",
                        report=False)
                logger.error(
                    f"Profile update error for user {user_id}: {e}",
                    exc_info=True
                )
                raise
            finally:
                # Clear concurrency guard; only clear full-regen flag on success
                user = User.query.get(user_id)
                if user:
                    user.profile_generation_task_id = None
                    user.profile_generation_task_dispatched_at = None
                    if success:
                        user.profile_needs_full_regen = False
                    db.session.commit()


def _do_incremental_update(self, user, model_id, previous_profile_id,
                           context_window, max_output_tokens, api_keys):
    """Incremental update: always uses chunked processing."""
    self.update_state(state='PROGRESS', meta={
        'progress': 10, 'status': 'Loading previous profile'
    })

    prev_profile = UserProfile.query.get(previous_profile_id)
    if not prev_profile or prev_profile.user_id != user.id:
        raise ValueError(f"Previous profile {previous_profile_id} not found")

    cutoff = prev_profile.source_data_cutoff

    # Build update template
    update_template = build_update_template(user.id)

    # Check if there's any new data at all. A null cutoff (user-written or
    # legacy profile) has no baseline, so treat ALL eligible data as new and
    # let the chunk loop fold it into the existing profile — rather than
    # crashing on `Node.created_at > None` or discarding the profile via a
    # full regen.
    from backend.models import Node
    from backend.utils.privacy import withheld_prefill_clauses
    q = Node.query.filter(
        Node.user_id == user.id,
        Node.ai_usage.in_(['chat', 'train']),
        *withheld_prefill_clauses(user.id),
    )
    if cutoff is not None:
        q = q.filter(Node.created_at > cutoff)
    has_new_data = q.first() is not None

    # A merge still pending (#183) runs even with no new writing: the chunk
    # loop makes it its only step.
    if not has_new_data and pending_merge_version(user) is None:
        logger.info(f"No new data for user {user.id} since cutoff {cutoff}")
        return {
            'user_id': user.id,
            'profile_id': prev_profile.id,
            'status': 'completed',
            'total_tokens': 0,
            'message': 'No new data to update',
        }

    return _do_iterative_incremental_update(
        self, user, model_id, prev_profile, update_template,
        cutoff, api_keys, max_output_tokens=max_output_tokens
    )


def _do_iterative_incremental_update(self, user, model_id, prev_profile,
                                     update_template, cutoff, api_keys,
                                     max_output_tokens=None):
    """Incremental update with chunked processing."""
    logger.info(
        f"Starting iterative incremental update for user {user.id}, "
        f"cutoff={cutoff}"
    )

    # When the base is the user's own hand-written profile, tell the LLM so
    # (it's chunk 1's {existing_profile}; later chunks build on generated
    # output and need no note). The batch builder reads its base the same
    # way.
    base_content = update_base_content(prev_profile)

    current_profile_id, chunk_num, cumulative_source_tokens = \
        _chunked_profile_loop(
            self, user, model_id, update_template, api_keys,
            max_output_tokens=max_output_tokens,
            initial_profile_content=base_content,
            initial_profile_id=prev_profile.id,
            initial_source_tokens=prev_profile.source_tokens_used or 0,
            initial_cutoff=cutoff,
            initial_origin_stats=prev_profile.source_origin_stats,
            generation_type="update",
            status_prefix="Updating profile",
        )

    logger.info(
        f"Iterative incremental update for user {user.id}: "
        f"{chunk_num} chunks, profile {current_profile_id}"
    )

    result = {
        'user_id': user.id,
        'profile_id': current_profile_id,
        'status': 'completed',
        'total_tokens': cumulative_source_tokens,
        'chunks_processed': chunk_num,
    }

    # Run integration if we processed chunks and profile changed
    if chunk_num > 0 and prev_profile.id != current_profile_id:
        logger.info(
            f"User {user.id}: running integration after "
            f"{chunk_num} chunks"
        )
        integration_result = _do_integration(
            self, user, model_id, current_profile_id, api_keys
        )
        if integration_result:
            result = integration_result
    elif chunk_num == 0:
        logger.info(
            f"User {user.id}: no chunks processed — nothing renders "
            f"after the cutoff"
        )

    return result


def _do_initial_generation(self, user, model_id, max_output_tokens,
                           api_keys):
    """From-scratch generation: the whole corpus is the remainder and is
    planned into equal chunks like any other — one chunk (saved as
    "initial") when it rounds to one, a chain plus integration otherwise."""
    self.update_state(state='PROGRESS', meta={
        'progress': 10, 'status': 'Gathering writing samples'
    })
    # A SQL sum decides whether there is anything to do — never a render
    # of the whole corpus, which loads and decrypts every node (the 512 MB
    # staging worker was OOM-killed that way on a 61k-node import).
    if _estimate_source_tokens(user) == 0:
        raise ValueError("No writing found to analyze")
    # The user's version the current chain carries is merged into the new
    # chain at its date (#183, option 2).
    plan_user_version_merge(user, profile_update_base(user.id))
    db.session.commit()
    gen_template = _load_prompt("profile_generation.txt", user_id=user.id)
    return _iterative_generation(
        self, user, model_id, gen_template, max_output_tokens, api_keys)


def _collect_iterative_chain(last_profile_id):
    """Walk parent_profile_id backwards to collect the full iterative chain.

    Includes profiles with generation_type in ("iterative", "update",
    "initial") — "initial" for backwards compat with users whose last
    iterative profile was already re-typed by the old code.

    A version the user wrote (generated_by "user") is the chain's first
    version: an edit replaces the version it was made from (#183), so the
    walk stops there. The replaced version is never an integration input,
    and the user's version spans from "start", as its copied coverage does.

    Returns list in chronological order (oldest first).
    """
    chain = []
    seen = set()
    current_id = last_profile_id

    while current_id and current_id not in seen:
        seen.add(current_id)
        profile = UserProfile.query.get(current_id)
        if not profile:
            break
        if profile.generation_type not in (
            "iterative", "update", "initial", "revert"
        ):
            break
        chain.append(profile)
        if profile.generated_by == "user":
            break
        current_id = profile.parent_profile_id

    chain.reverse()  # chronological: oldest first
    return chain


def _calculate_months_span(start, end):
    """Whole months from ``start`` to ``end`` (datetimes), at least 1.
    The integration prompt's {N_MONTHS}: the period the merged versions'
    writing covers, from where the first version's window starts to the
    newest cutoff (#549). 1 when either end is unknown."""
    if not start or not end:
        return 1
    return max(1, round((end - start).days / 30.44))


def _fill_months(template, n_months):
    """Put ``n_months`` into {N_MONTHS}, as "1 month" rather than
    "1 months" (#549)."""
    if n_months == 1:
        template = template.replace("{N_MONTHS} months", "1 month")
    return template.replace("{N_MONTHS}", str(n_months))


def _first_writing_date(user_id, until):
    """When the user's AI-readable writing up to ``until`` begins: the
    start of a chain's first window, which no version stores. Reads
    created_at only; nothing is decrypted. None when there is none."""
    from sqlalchemy import func, or_
    from backend.models import Node
    from backend.utils.privacy import withheld_prefill_clauses
    query = db.session.query(func.min(Node.created_at)).filter(
        or_(Node.user_id == user_id, Node.human_owner_id == user_id),
        Node.ai_usage.in_(AI_ALLOWED),
        Node.deleted_at.is_(None),
        *withheld_prefill_clauses(user_id),
    )
    if until is not None:
        query = query.filter(Node.created_at <= until)
    return query.scalar()


# --- Shared prompt/message builders -------------------------------------
# Extracted so the synchronous chunk loop AND the batch request builder
# (backend/tasks/profile_batch.py) produce byte-identical prompts — single
# source of truth (issue #173, Part A).

# The headings that close the generation prompt: what to output, and the
# {user_export} input. "## OUTPUT FORMAT" near the top is not one of them.
_GENERATION_TAIL_HEADINGS = ("## OUTPUT", "## INPUT")


def profile_structure_instructions(gen_template):
    """The generation prompt as the update and integration prompts embed
    it: everything before its closing "## OUTPUT" / "## INPUT" sections,
    so the profile's section instructions (Surface, Shadow and Light Map)
    and the generation rules are kept and the empty {user_export} input is
    not (#544, #549). The cut is at the first line that is exactly one of
    those headings. A prompt of the user's own without them is embedded
    whole."""
    lines = gen_template.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.strip() in _GENERATION_TAIL_HEADINGS:
            return "".join(lines[:i]).rstrip()
    return gen_template


# ── Independent versions of a large build (#545) ─────────────────────────
# Peter's paragraph, exact text, as tested on 2026-10-21/22 (Luna and Haiku
# runs). It goes into the generation prompt of a window version only: a
# chained build that fits one chunk, an update and every merge never see
# it. A from-scratch build that fits one chunk gets it where its
# provider's PROFILE_ONE_CHUNK_WINDOW_* is on, as a one-window set.
EVENTS_IN_WINDOW_PARAGRAPH = (
    "After the Light Map, add a final section headed "
    "`### EVENTS IN THIS WINDOW`: a dated list of what happened and what "
    "changed in the writer's life during the period this writing covers "
    "(results, decisions, new projects or launches, and changes in "
    "relationships, work, health or where they live), oldest first, each "
    "with the date or month the writing gives. Include only what the "
    "writing states. About 300 tokens.")
EVENTS_HEADING = "EVENTS IN THIS WINDOW"

# What a merge sees for a window given up after its outputs failed
# (a "window_skip" row), under the window's own dates.
WINDOW_SKIPPED_TEXT = ("[No profile of this period: the model declined to "
                       "read this writing.]")

# The three sections every profile output has (profile_generation.txt).
PROFILE_MAP_HEADINGS = ("SURFACE MAP", "SHADOW MAP", "LIGHT MAP")


def window_generation_template(user_id):
    """The generation prompt a window version is built with: the user's
    generation prompt (their own, if they wrote one) with
    EVENTS_IN_WINDOW_PARAGRAPH and a blank line inserted at the start of
    the first line that is exactly "## INPUT", which is where the
    experiments put it (after the "## OUTPUT" instruction and its blank
    line). A prompt without that line gets it before the line holding
    {user_export}; a prompt with neither, at the end. Inserted here, not
    written into the file: a chained one-chunk build must not get it, the
    prompts page shows the file, and a user's own prompt gets it too."""
    template = _load_prompt("profile_generation.txt", user_id=user_id)
    inserted = EVENTS_IN_WINDOW_PARAGRAPH + "\n\n"
    lines = template.splitlines(keepends=True)
    for marker in (lambda line: line.strip() == "## INPUT",
                   lambda line: "{user_export}" in line):
        for i, line in enumerate(lines):
            if marker(line):
                return "".join(lines[:i]) + inserted + "".join(lines[i:])
    logger.info("User %s: generation prompt has no input line; the events "
                "paragraph goes at its end", user_id)
    return template.rstrip() + "\n\n" + EVENTS_IN_WINDOW_PARAGRAPH + "\n"


def profile_output_problem(text, template, events=False, final=False):
    """Why a model output is not a profile, or None. The reason names a
    missing part, never the output's text, so it can be logged.

    A profile has a heading line (one starting with "#") for each of the
    Surface, Shadow and Light Map that ``template`` asks for (a user's own
    prompt without them is not checked); the names are compared upper-case
    anywhere in the heading, so "### SECTION 2: SHADOW MAP" passes. With
    ``events`` (a window version) it also has exactly one heading holding
    "EVENTS IN THIS WINDOW". A model that declines in plain text, with no
    refusal flag (2 of 53 Haiku versions, 2026-10-22), fails this.

    With ``final`` (a window set's final merge, the user's profile) it has
    no such heading: the events belong in the maps. Opus 5.5 kept the
    version's events list as a fourth section in 2 of 2 single-version
    integrations on 2026-11-03; no many-version merge did."""
    headings = [line.upper() for line in (text or "").splitlines()
                if line.lstrip().startswith("#")]
    asked = (template or "").upper()
    for name in PROFILE_MAP_HEADINGS:
        if name in asked and not any(name in h for h in headings):
            return f"no {name} heading"
    n = sum(1 for h in headings if EVENTS_HEADING in h)
    if events and n != 1:
        return f"{n} {EVENTS_HEADING} headings"
    if final and n:
        return f"an {EVENTS_HEADING} heading in a final profile"
    return None


def build_update_template(user_id):
    """Assemble the incremental-update template: profile_update.txt with the
    generation prompt's structure instructions embedded
    (``profile_structure_instructions``)."""
    update_template = _load_prompt("profile_update.txt", user_id=user_id)
    gen_template = _load_prompt("profile_generation.txt", user_id=user_id)
    return update_template.replace(
        "{profile_generation_prompt}",
        profile_structure_instructions(gen_template)
    )


ORIGIN_LABELS = {
    "twitter": "public tweets (imported from Twitter/X)",
    "chatgpt": "ChatGPT conversations (imported)",
    "claude": "Claude conversations (imported)",
    "markdown": "markdown documents (imported)",
    "docx": "Word documents (imported)",
    "pdf": "PDF documents (imported)",
    "loore": "written in Loore",
}


def merge_origin_stats(prev_stats, chunk_stats):
    """Sum two {origin: {nodes, tokens}} dicts (either may be None)."""
    merged = {k: dict(v) for k, v in (prev_stats or {}).items()}
    for origin, s in (chunk_stats or {}).items():
        entry = merged.setdefault(origin, {"nodes": 0, "tokens": 0})
        entry["nodes"] += s.get("nodes", 0)
        entry["tokens"] += s.get("tokens", 0)
    return merged


def _format_origin_shares(stats):
    total = sum(s["tokens"] for s in stats.values()) or 1
    parts = []
    for origin, s in sorted(stats.items(), key=lambda kv: -kv[1]["tokens"]):
        label = ORIGIN_LABELS.get(origin, f"imported from {origin}")
        pct = round(s["tokens"] / total * 100)
        parts.append(f"{pct}% {label}, {s['nodes']:,} entries")
    return "; ".join(parts)


def _loore_only(stats):
    return not stats or set(stats) == {"loore"}


def source_mix_preamble(chunk, prev_stats=None):
    """Source-mix header for a profile-generation chunk.

    prev_stats: cumulative origin stats of the profile being updated
    (UserProfile.source_origin_stats), None for initial generation.

    Empty when the WHOLE history (base + chunk) is Loore-native — the
    default costs no tokens. Otherwise, initial generation gets
    "[Source mix: 94% public tweets (...), 3,100 entries; 6% written in
    Loore, 12 entries]"; an update gets both the base's mix and the new
    data's, so the model sees e.g. a 100%-tweets base receiving its
    first Loore-native writing instead of treating a public-tweets
    corpus as a private journal.
    """
    stats = (chunk or {}).get("origin_stats") or {}
    if _loore_only(stats) and _loore_only(prev_stats):
        return ""
    if not prev_stats:
        return "[Source mix: " + _format_origin_shares(stats) + "]\n\n"
    new_part = _format_origin_shares(stats) if stats else "none"
    return ("[Source mix — existing profile built from: "
            + _format_origin_shares(prev_stats)
            + ". New data below: " + new_part + "]\n\n")


def chunk_content_for_prompt(chunk, prev_stats=None):
    """The chunk's export text as fed to the profile prompts: source-mix
    preamble (when any content, base or new, is imported) + content."""
    return source_mix_preamble(chunk, prev_stats) + chunk["content"]


def build_chunk_prompt(update_template, current_profile_content,
                       cumulative_units, chunk, prev_origin_stats=None):
    """Build the per-chunk incremental-update prompt (the non-first-chunk
    branch of _chunked_profile_loop). The proportionality figures are in
    stored content units on BOTH sides — what the profile has covered so
    far and this window's own rows — so the stated share is not distorted
    by the tokenizer (past used to be billed tokens and new the rendered
    chars/4, which roughly halved every chunk's stated share)."""
    chunk_units = chunk["unit_count"]
    ratio_pct = round(
        chunk_units / max(cumulative_units + chunk_units, 1) * 100, 1)
    prompt = update_template.replace(
        "{existing_profile}", current_profile_content
    )
    prompt = prompt.replace(
        "{new_data}", chunk_content_for_prompt(chunk, prev_origin_stats))
    prompt = prompt.replace("{source_tokens_past}", str(cumulative_units))
    prompt = prompt.replace("{source_tokens_new}", str(chunk_units))
    prompt = prompt.replace("{ratio_percent}", str(ratio_pct))
    return prompt


def build_integration_messages(user_id, last_iterative_profile_id):
    """Build the integration message list — one user message per profile
    version in the chain, then the integration prompt. Returns
    (messages, chain), or (None, None) if there are < 2 versions to merge.
    Versions whose ai_usage is not AI-readable are left out (#346)."""
    chain = [p for p in _collect_iterative_chain(last_iterative_profile_id)
             if p.ai_usage in AI_ALLOWED]
    if len(chain) < 2:
        return None, None
    return _integration_messages(user_id, chain), chain


def _day(ts):
    return ts.strftime("%Y-%m-%d") if ts else "unknown"


def _written_by_user_on(profile):
    """When the user wrote ``profile``, a version they wrote: the day it
    was saved. An edit that changes the words is saved as a new version
    (routes/profile._save_edit_as_new_version), so this is the edit's
    date, not the date of the writing it covers (its cutoff is the edited
    version's). None for a generated version."""
    if profile is None or profile.generated_by != "user" \
            or profile.created_at is None:
        return None
    return _day(profile.created_at)


def _merged_version(profile):
    """The version the user wrote that a rebuild's merge step merged
    (``merged_profile_id``), or None. Metadata only."""
    if not profile.merged_profile_id:
        return None
    merged = db.session.get(UserProfile, profile.merged_profile_id)
    if merged is None or merged.user_id != profile.user_id:
        return None
    return merged


def _version_label(i, profile, chain, start, cumulative):
    """The lines above a version in the integration messages (#545).

    Every version covers all the writing from the first window's start
    (``start``, "the start" when unknown) to its cutoff. In a chain each
    version after the first is an update of the one before it, so its
    label also gives the writing it added: the previous version's cutoff
    to its own. A merge step of a rebuild (#183) adds no writing; it
    merges the version before it with a version the user wrote, dated by
    when the user wrote it. With ``cumulative`` (the merge call itself)
    the versions are full profiles side by side, not updates of each
    other, so only the coverage line is given. A version the user wrote
    also says when they wrote it: its cutoff is that of the version they
    edited, so the coverage alone would date their statement too early,
    and the integration prompt lets a later generated version override it
    only where writing after that day shows a fact changed."""
    cutoff = profile.source_data_cutoff
    since = _day(start) if start and cutoff and start <= cutoff \
        else "the start"
    lines = [f"Profile No. {i}",
             f"- Covers all the writing from {since} to {_day(cutoff)}"]
    if not cumulative:
        if i == 1:
            lines.append("- The first version")
        else:
            prev_cutoff = chain[i - 2].source_data_cutoff
            if profile.merged_profile_id and prev_cutoff == cutoff:
                written = _written_by_user_on(_merged_version(profile))
                on = f" on {written}" if written else ""
                lines.append(f"- Merges Profile No. {i - 1} with a version "
                             f"the user wrote{on}; adds no new writing")
            else:
                added_from = _day(prev_cutoff) if prev_cutoff else since
                lines.append(f"- Updates Profile No. {i - 1} with the "
                             f"writing from {added_from} to {_day(cutoff)}")
    written = _written_by_user_on(profile)
    if written:
        lines.append(f"- Written by the user on {written}")
    return lines


# The integration's output instruction, as the default
# profile_integration.txt ends. A user's own integration prompt without a
# "## OUTPUT" line gets it appended: the generation prompt's own output
# line, which such a prompt used to receive through the full embed, is
# cut off now (#549).
INTEGRATION_OUTPUT_SECTION = (
    "## OUTPUT\n"
    "Generate the unified profile now. No preamble, no meta-commentary. "
    "Begin directly with \"### SURFACE MAP\""
)


def _has_output_heading(template):
    return any(line.strip() == "## OUTPUT"
               for line in template.splitlines())


def _independent_label(i, profile, start):
    """The lines above an input of a window set's merge (#545). A window,
    a skipped window or a group covers only its own writing: "Covers the
    writing from A to B", A being where it starts (the start of the
    writing for the set's first window). Any other input (the set's base,
    a version the user wrote) is a full profile: "Covers all the writing
    from <start> to B". So is a chained update in the set
    ("window_update"), which also says which writing it added. A version
    the user wrote also says when."""
    from backend.utils.profile_versions import SET_INTERNAL_TYPES
    cutoff = profile.source_data_cutoff
    if profile.generation_type == "window_update":
        # A chained update in a window set (Peter, 2026-11-05): a profile
        # of all the writing to its cutoff, not one window among the
        # others, so its label says so and names the writing it added.
        since = _day(start) if start and cutoff and start <= cutoff \
            else "the start"
        lines = [f"Profile No. {i}",
                 f"- Covers all the writing from {since} to {_day(cutoff)}",
                 f"- Updates a profile of all the writing up to "
                 f"{_day(profile.covers_start)} with the writing from "
                 f"{_day(profile.covers_start)} to {_day(cutoff)}"]
    elif profile.generation_type in SET_INTERNAL_TYPES:
        since = _day(profile.covers_start or start)
        lines = [f"Profile No. {i}",
                 f"- Covers the writing from {since} to {_day(cutoff)}"]
    else:
        since = _day(start) if start and cutoff and start <= cutoff \
            else "the start"
        lines = [f"Profile No. {i}",
                 f"- Covers all the writing from {since} to {_day(cutoff)}"]
    written = _written_by_user_on(profile)
    if written:
        lines.append(f"- Written by the user on {written}")
    return lines


def _integration_messages(user_id, chain, cumulative=False,
                          independent=False):
    """The integration messages for ``chain`` (oldest first): one user
    message per version under its label (``_version_label``), then the
    integration prompt. A version the user wrote carries
    USER_WRITTEN_PROFILE_NOTE. With ``cumulative`` (a rebuild's merge
    step, #183) the versions are full profiles of the writing up to their
    cutoffs, not a chain of updates.

    The first window's start is the user's earliest AI-readable writing up
    to the first version's cutoff (the newest cutoff when the first
    version has none, as a profile written by hand before any build).
    {N_MONTHS} runs from it to the newest cutoff (#549); from the oldest
    cutoff when no such writing is found. A user's own integration prompt
    without a "## OUTPUT" line gets INTEGRATION_OUTPUT_SECTION appended.

    With ``independent`` (a window set's group or final merge, #545) the
    inputs are labelled by ``_independent_label``; the integration prompt
    is the same."""
    cutoffs = [p.source_data_cutoff for p in chain if p.source_data_cutoff]
    end = max(cutoffs) if cutoffs else None
    start = _first_writing_date(
        user_id, chain[0].source_data_cutoff or end)
    n_months = _calculate_months_span(
        start or (min(cutoffs) if cutoffs else None), end)
    integration_template = _load_prompt(
        "profile_integration.txt", user_id=user_id
    )
    gen_template = _load_prompt("profile_generation.txt", user_id=user_id)
    integration_prompt = _fill_months(integration_template, n_months)
    integration_prompt = integration_prompt.replace(
        "{profile_generation_prompt}",
        profile_structure_instructions(gen_template)
    )
    if not _has_output_heading(integration_template):
        integration_prompt = (integration_prompt.rstrip() + "\n\n"
                              + INTEGRATION_OUTPUT_SECTION)

    messages = []
    for i, profile in enumerate(chain, 1):
        content = profile.get_content()
        # The chain root can be the user's hand-written profile — flag it so
        # the integration treats it as the user's own words.
        if profile.generated_by == "user":
            content = f"{USER_WRITTEN_PROFILE_NOTE}\n\n{content}"
        label = "\n".join(
            _independent_label(i, profile, start) if independent
            else _version_label(i, profile, chain, start, cumulative))
        messages.append({
            "role": "user",
            "content": [{
                "type": "text",
                "text": f"{label}\n\n{content}"
            }]
        })
    messages.append({
        "role": "user",
        "content": [{"type": "text", "text": integration_prompt}]
    })
    return messages


# The integration of a window set that holds ONE window and nothing else
# (Peter, 2026-11-03): a from-scratch build that fits one chunk is read as
# one window version (events paragraph included), and a second call
# rewrites that version as the profile: the user's chat model, or Opus 5.5
# for public-only writing or a user who agreed to both providers
# (profile_windows.pass_models, 2026-11-05). The many-version prompt speaks of
# "a series of profile updates" of 80k-110k tokens each and of their
# trajectory, wording that leaked into 2 of 6 single-version finals, and it
# asks to keep the inputs' structure, which kept the events list as a
# fourth section (Opus, 2 of 2). Not on the prompts page and not a user's
# own: like the events paragraph, it only exists on this path.
SINGLE_INTEGRATION_PROMPT_FILE = "profile_single_integration.txt"


def single_integration_prompt(user_id):
    """The single-version integration prompt, with the user's generation
    prompt's structure instructions (``profile_structure_instructions``)
    embedded as the many-version prompt embeds them. Read from the prompts
    directory the registered prompts' defaults come from
    (utils/prompts.PROMPTS_DIR)."""
    from backend.utils.prompts import PROMPTS_DIR
    path = os.path.join(PROMPTS_DIR, SINGLE_INTEGRATION_PROMPT_FILE)
    with open(path, "r", encoding="utf-8") as f:
        template = f.read()
    gen_template = _load_prompt("profile_generation.txt", user_id=user_id)
    return template.replace(
        "{profile_generation_prompt}",
        profile_structure_instructions(gen_template))


def single_integration_messages(user_id, version):
    """The messages of a one-window set's final: the window version under
    its independent label (as ``_integration_messages`` with
    ``independent`` labels it), then ``single_integration_prompt``."""
    start = _first_writing_date(user_id, version.source_data_cutoff)
    label = "\n".join(_independent_label(1, version, start))
    return [
        {"role": "user", "content": [{
            "type": "text", "text": f"{label}\n\n{version.get_content()}"}]},
        {"role": "user", "content": [{
            "type": "text", "text": single_integration_prompt(user_id)}]},
    ]


def _do_integration(self, user, model_id, last_iterative_profile_id,
                    api_keys):
    """Integrate all iterative profile versions into a single unified profile.

    Collects the full iterative chain, sends each version as a separate
    user message, and asks the LLM to produce a unified profile.

    Returns a result dict like other generation functions, or None if
    integration is not needed (< 2 versions in chain).
    """
    messages, chain = build_integration_messages(
        user.id, last_iterative_profile_id
    )
    if messages is None:
        return None
    # An integration saved over the user's newer edit would become the
    # version the profile page shows, without the edit (#183).
    if base_moved(user.id, last_iterative_profile_id):
        raise ProfileBaseMoved(f"user {user.id}: integration")
    check_run_account(user, model_id)

    self.update_state(state='PROGRESS', meta={
        'progress': 90, 'status': 'Integrating profile versions'
    })

    # One-shot: ends with the integration prompt (#803).
    response = LLMProvider.get_completion(model_id, messages, api_keys,
                                          user_id=user.id, one_shot=True)
    _drop_if_refused_after_call(user, model_id, response, "integration")
    refuse_truncated_profile(user, model_id, response, "integration")
    _discard_if_base_moved(user, model_id, last_iterative_profile_id,
                           response, "integration")

    last_profile = chain[-1]
    new_profile = _save_profile(
        user, model_id, response["content"], response,
        source_tokens_used=last_profile.source_tokens_used,
        source_data_cutoff=last_profile.source_data_cutoff,
        generation_type="integration",
        parent_profile_id=last_profile.id,
        source_origin_stats=last_profile.source_origin_stats,
    )

    logger.info(
        f"Profile integration for user {user.id}: "
        f"{len(chain)} versions -> profile {new_profile.id}"
    )

    return {
        'user_id': user.id,
        'profile_id': new_profile.id,
        'status': 'completed',
        'total_tokens': response["total_tokens"],
        'profile_length': len(response["content"]),
        'versions_integrated': len(chain),
    }


def _messages_for(prompt_text):
    return [{"role": "user", "content": [{"type": "text", "text": prompt_text}]}]


def window_scope(user_id, created_after=None):
    """The metadata of the writing a profile pass's windows read after
    ``created_after`` (None: all of it), read once (WindowScope, #612),
    for ``render_profile_window(..., scope=)`` and its unit counts."""
    from backend.routes.export_data import WindowScope
    return WindowScope(user_id, filter_ai_usage=True, floor=created_after)


def render_profile_window(user, units, cutoff, until=None, scope=None):
    """The export a profile build reads: the window after ``cutoff`` at
    ``units`` stored units, oldest first, in the engaged scope, AI-readable
    rows only. It carries the user's writing and the replies in it, and
    no system prompt, profile version or todo list: no preamble, no
    reference lines, no system-prompt node (#550). Earlier profiles in the
    input were restated as facts of the new window. Every row the window
    selects is in the text, once and in order (``whole_window``, #552):
    the next window starts after this one's cursor, so a row left out
    here would never be read. One definition, so the sync loop, the batch
    builder and scripts/simulate_chunk_plan.py render the same bytes.

    ``until``: the window ends at this moment, inclusive (a window set's
    gap ends where the next window starts, #545), so a re-rendered window
    cannot spill into the one after it.

    ``scope``: the pass's ``window_scope`` (its floor at or before
    ``cutoff``): the same window, from the pass's one read of the
    metadata."""
    kwargs = {}
    if until is not None:
        kwargs["created_before"] = until + timedelta(microseconds=1)
    if scope is not None:
        kwargs["scope"] = scope
    return build_user_export_content(
        user, max_tokens=int(units), filter_ai_usage=True,
        created_after=cutoff, chronological_order=True,
        return_metadata=True, include_strategy="engaged_threads",
        omit_artifacts=True, whole_window=True, **kwargs)


def build_fitted_chunk(user, model_id, api_keys, input_cap, cutoff, budget,
                       remaining_units, prompt_fn, until=None,
                       before_count=None):
    """Render the next window at ``budget`` units and its prompt, count the
    prompt (free and exact on Anthropic, tiktoken on OpenAI) and, while it
    exceeds ``input_cap``, shrink the window by the measured ratio and
    rebuild — the real-count check of the design note, shared by the sync
    loop and the batch builder. Returns (chunk, prompt), or None when
    nothing renders after the cutoff. A window still over the cap after
    the sizing rounds is returned anyway: both callers keep a call-time
    backstop (the pre-call truncation in _call_llm_with_retries; the
    failed-item machinery in the batch poller). ``before_count``: called
    with the rendered chunk after each render, before its token count (the
    prompt goes to the provider); it raises to stop."""
    from flask import current_app
    from backend.llm_providers import fit_by_count

    def _build(units):
        chunk = (render_profile_window(user, units, cutoff, until=until)
                 if until is not None
                 else render_profile_window(user, units, cutoff))
        if not chunk or not chunk.get("content"):
            return None
        prompt = prompt_fn(chunk)
        if before_count is not None:
            before_count(chunk)
        return _messages_for(prompt), chunk, prompt

    built, _budget, _real = fit_by_count(
        model_id, api_keys, input_cap, budget, _build,
        corpus_tokens=remaining_units, max_rounds=3, min_budget=5000,
        safety=current_app.config.get("RETRY_SAFETY_FACTOR", 0.99),
        strict=False)
    if built is None:
        return None
    _messages, chunk, prompt = built
    return chunk, prompt


def _chunked_profile_loop(self, user, model_id, update_template,
                          api_keys, max_output_tokens=None,
                          initial_profile_content=None,
                          initial_profile_id=None,
                          initial_source_tokens=0,
                          initial_cutoff=None,
                          initial_origin_stats=None,
                          first_chunk_prompt_fn=None,
                          generation_type="iterative",
                          status_prefix="Generating profile"):
    """Shared chunked profile processing loop.

    Before every chunk the remainder after the current cutoff is summed in
    the window's own scope and planned into equal chunks
    (``next_window_budget``): the chunk COUNT is rounded, so a fixed corpus
    is always covered with no leftover tail, and the model's real-token
    cap only ever raises the count. The final window over-asks and takes
    everything. Nothing is deferred to "the next update cycle" — a
    pre-filled corpus never gets one.

    The account is read again before each token count and each call
    (``check_run_account``) and after each call (``_drop_if_refused_after
    _call``): after a deletion or AI usage None nothing more goes out and
    nothing more is saved, after a change of provider nothing more goes to
    the old one (ProfileRunStopped). A chunk holding an entry that changed
    after its render so that it may no longer be read
    (profile_windows.changed_windows) is rendered again, at most
    CHUNK_RERENDERS times in a run.

    Args:
        first_chunk_prompt_fn: Optional callable(chunk) -> prompt string
            for the first chunk (from-scratch generation). If None,
            update_template is used for all chunks.
        generation_type: Profile generation_type for saved profiles. A
            from-scratch build that plans into a single chunk is saved as
            "initial".
        status_prefix: Label prefix for progress updates.

    Returns:
        (current_profile_id, chunk_num, cumulative_units)
    """
    from flask import current_app
    from backend.tasks.profile_windows import changed_windows, rows_read
    model_cfg = current_app.config.get(
        "SUPPORTED_MODELS", {}).get(model_id) or {}
    input_cap = model_input_cap(model_cfg, max_output_tokens)

    current_profile_content = initial_profile_content
    current_profile_id = initial_profile_id
    cumulative_units = initial_source_tokens
    cumulative_origin_stats = initial_origin_stats
    current_cutoff = initial_cutoff
    chunk_num = 0
    saved = None   # the version saved by the previous iteration
    rerenders = 0  # chunks rendered again after an entry changed

    while True:
        # After a saved chunk, go on only over data that existed when its
        # window was rendered; anything written since is organic growth
        # and waits for the gates (the caller's gate decided the first
        # step). Otherwise a user writing during their own update would
        # add a small chunk per iteration until they stopped.
        if saved is not None and not should_continue_chain(user, saved):
            logger.info(
                f"User {user.id}: only data newer than the last window "
                f"remains — ending the run at {chunk_num} chunk(s)")
            break
        # The user saved a version (an edit or a revert) while the run was
        # working: the next step would build past it, so the run ends
        # (ProfileBaseMoved). A rebuilt chain that has reached the date of
        # the next version of the user's it must merge merges it now and
        # goes on from the merge (#183); versions due at the same step are
        # merged one after the other, oldest first (#421).
        merge = _before_step(self, user, model_id, current_profile_id,
                             api_keys, f"chunk {chunk_num + 1}")
        if merge is not None:
            current_profile_content, saved = merge
            current_profile_id = saved.id
            continue
        remaining = count_remaining_units(user.id, current_cutoff)
        if remaining <= 0:
            break
        progress = min(10 + (chunk_num + 1) * 15, 85)
        self.update_state(state='PROGRESS', meta={
            'progress': progress,
            'status': f'Processing chunk {chunk_num + 1}'
        })

        rho = tokens_per_unit(user, model_id)
        k, size, budget = next_window_budget(
            remaining, max_units=max_units_for_cap(input_cap, rho))
        logger.info(
            f"User {user.id}: chunk {chunk_num + 1} plan — {remaining} "
            f"units remain after {current_cutoff}: {k} chunk(s) of "
            f"{size:.0f}, window budget {budget} (cap {input_cap} tokens "
            f"at {rho:.2f} tokens/unit)")

        is_first_with_gen = bool(
            first_chunk_prompt_fn and current_profile_content is None)

        def _prompt_for(chunk):
            if is_first_with_gen:
                return first_chunk_prompt_fn(chunk)
            return build_chunk_prompt(
                update_template, current_profile_content,
                cumulative_units, chunk, cumulative_origin_stats)

        rendered_at = datetime.utcnow()

        def step_check(chunk):
            # Before each token count and each call of this chunk: the
            # account (check_run_account), then the chunk's entries.
            check_run_account(user, model_id)
            if changed_windows(user.id, [(rows_read(chunk),
                                          rendered_at)])[0]:
                raise _ChunkChanged()

        try:
            fitted = build_fitted_chunk(
                user, model_id, api_keys, input_cap, current_cutoff, budget,
                remaining, _prompt_for, before_count=step_check)
            if fitted is None:
                break
            chunk, prompt = fitted
            response = _call_llm_with_retries(
                self, model_id, prompt, user.id, api_keys,
                progress_base=progress,
                status_label=f'{status_prefix}: Chunk {chunk_num + 1}',
                max_tokens=max_output_tokens,
                before_send=lambda: step_check(chunk),
            )
        except _ChunkChanged:
            # An entry of the chunk was marked None, deleted or made
            # private after the render: the chunk is not sent; the next
            # pass of the loop plans and renders it again without it.
            rerenders += 1
            if rerenders > CHUNK_RERENDERS:
                logger.warning(
                    "User %s: entries of chunk %d kept changing after its "
                    "render; the run ends unsent, the next scheduled run "
                    "goes on", user.id, chunk_num + 1)
                raise ProfileRunStopped(
                    f"user {user.id}: chunk {chunk_num + 1} kept changing",
                    kind="entries")
            logger.info("User %s: an entry of chunk %d changed after its "
                        "render; rendering it again", user.id, chunk_num + 1)
            # The commit expires what the session loaded, so the render
            # reads the entries as they are now: a quoted entry is loaded
            # by id and judged from the loaded row. What is pending is what
            # the loop commits at its next step anyway.
            db.session.commit()
            continue
        chunk_num += 1
        chunk_units = chunk["unit_count"]
        latest_ts = chunk["latest_node_created_at"]
        # A deletion or AI usage None that landed while the call ran: the
        # output is not saved, its cost is (ProfileRunStopped).
        _drop_if_refused_after_call(user, model_id, response,
                                    f"chunk {chunk_num}")
        # A cut-off chunk (empty or partial) ends the run here, before it
        # can become the base of the next chunk; the chunks saved so far
        # stay (#368).
        refuse_truncated_profile(
            user, model_id, response, f"chunk {chunk_num}")
        # The same check after the call: a version saved while this chunk
        # was generated stays the newest, and the next run builds on it; a
        # from-scratch first chunk plans the merge of it instead.
        _after_step_call(user, model_id, current_profile_id, response,
                         f"chunk {chunk_num}")

        observed = record_token_ratio(
            user, model_id, chunk_units, response.get("input_tokens"))
        cumulative_units += chunk_units
        cumulative_origin_stats = merge_origin_stats(
            cumulative_origin_stats, chunk.get("origin_stats"))

        profile = _save_profile(
            user, model_id, response["content"], response,
            source_tokens_used=cumulative_units,
            source_data_cutoff=latest_ts,
            generation_type=("initial" if is_first_with_gen and k == 1
                             else generation_type),
            parent_profile_id=current_profile_id,
            source_origin_stats=cumulative_origin_stats,
            source_rendered_at=rendered_at,
        )

        current_profile_content = response["content"]
        current_profile_id = profile.id
        current_cutoff = latest_ts
        saved = profile

        # After the first committed chunk, a from-scratch full regen is no
        # longer needed: chunk 1 is the oldest data, so the chronological
        # rebuild is anchored, and a later timeout can resume incrementally
        # from this chunk instead of restarting from zero next heartbeat.
        # (No-op for incremental updates, where the flag is already False.)
        if chunk_num == 1 and user.profile_needs_full_regen:
            user.profile_needs_full_regen = False
            db.session.commit()
            logger.info(
                f"User {user.id}: cleared profile_needs_full_regen after "
                f"first chunk (profile {profile.id}) — any later timeout "
                f"resumes incrementally"
            )

        logger.info(
            f"User {user.id}: chunk {chunk_num} done — profile {profile.id}, "
            f"{chunk_units} units, {response.get('input_tokens')} billed "
            f"input tokens ({observed} tokens/unit), "
            f"cumulative={cumulative_units}"
        )

    # The run ends before the chain reached the date of the user's versions
    # it must merge (they are newer than all of the writing): the merges are
    # the run's last steps, oldest first (#183, #421).
    current_profile_id = _merge_the_rest(self, user, model_id,
                                         current_profile_id, api_keys)

    return current_profile_id, chunk_num, cumulative_units


def _merge_the_rest(self, user, model_id, base_id, api_keys):
    """At the end of a sync run: merge every version of the user's still to
    merge, oldest first, each on the previous merge. Returns the id of the
    run's last version."""
    while True:
        merge = _merge_if_due(self, user, model_id, base_id, api_keys,
                              run_ends=True)
        if merge is None:
            return base_id
        base_id = merge[1].id


def _iterative_generation(self, user, model_id, gen_template,
                          max_output_tokens, api_keys):
    """From-scratch profile build in planned chronological chunks: chunk 1
    takes the generation prompt, later chunks the update prompt, and a
    multi-chunk chain is integrated at the end."""
    logger.info(f"Starting profile build for user {user.id}")

    update_template = build_update_template(user.id)

    current_profile_id, chunk_num, cumulative_units = \
        _chunked_profile_loop(
            self, user, model_id, update_template, api_keys,
            max_output_tokens=max_output_tokens,
            first_chunk_prompt_fn=lambda chunk: gen_template.replace(
                "{user_export}", chunk_content_for_prompt(chunk)
            ),
            generation_type="iterative",
            status_prefix="Generating profile",
        )

    if current_profile_id is None:
        raise ValueError("No writing found to analyze")

    # Run integration over the iterative chain
    if chunk_num > 1:
        integration_result = _do_integration(
            self, user, model_id, current_profile_id, api_keys
        )
        if integration_result:
            return integration_result

    self.update_state(state='PROGRESS', meta={
        'progress': 95, 'status': 'Finalizing'
    })

    logger.info(
        f"Profile build for user {user.id}: "
        f"{chunk_num} chunks, profile {current_profile_id}"
    )

    return {
        'user_id': user.id,
        'profile_id': current_profile_id,
        'status': 'completed',
        'total_tokens': cumulative_units,
        'chunks_processed': chunk_num,
    }


def ai_readable_base_id(user_id, previous_profile_id):
    """The update base as the task receives it, re-checked when the task
    runs, since its ai_usage may have changed after dispatch (#346). A
    base that is no longer AI-readable is replaced by the newest version
    that is (profile_update_base). None (a from-scratch build) stays
    None."""
    if not previous_profile_id:
        return None
    base = UserProfile.query.get(previous_profile_id)
    if base is None or base.ai_usage in AI_ALLOWED:
        return previous_profile_id
    fallback = profile_update_base(user_id)
    logger.info(
        "Profile %s is not AI-readable; updating from profile %s instead",
        base.id, fallback.id if fallback else None)
    return fallback.id if fallback else None


def profile_update_base(user_id):
    """The newest AI-readable non-integration profile, which the next
    update builds on, or None when there is none (the next build starts
    from the writing).

    A version that is not AI-readable is skipped and never sent to a
    model: a profile written or edited by hand while the account was set
    to 'none', or a batch step collected after the account was switched.
    The chain continues from the version before it, with the normal
    update gates from that version's cutoff, instead of rebuilding the
    whole account. Integration drops such versions the same way (#346).

    A large build's window set (#545, tasks/profile_windows): the base is
    the set's tip, the window with the latest cutoff, whenever the newest
    version is one of its windows, and also when a version the user saved
    is newer than the windows but older than the set's final merge (it is
    merged inside the final) or the set has no final yet (the final will
    merge it). A version the user saves after the final is the base: the
    next update builds on it. A group is never a base.

    With PROFILE_INDEPENDENT_VERSIONS off, a set's windows and groups are
    skipped: the chained path continues from the newest set final when no
    version outside any set is newer than it (a user whose profile is a
    set keeps it and gets chained updates on it, instead of a from-scratch
    chained rebuild), else from that newer version."""
    from backend.utils.profile_versions import (
        SET_INTERNAL_TYPES, WINDOW_TYPES, current_window_set, latest_final,
        latest_set_final, window_set_tip)
    from flask import current_app
    windows_on = bool(current_app.config.get("PROFILE_INDEPENDENT_VERSIONS"))
    excluded = ("integration", "group") if windows_on else (
        ("integration",) + SET_INTERNAL_TYPES)
    newest = UserProfile.query.filter(
        UserProfile.user_id == user_id,
        UserProfile.generation_type.notin_(excluded),
        UserProfile.ai_usage.in_(AI_ALLOWED),
    ).order_by(UserProfile.created_at.desc()).first()
    if not windows_on:
        final = latest_final(user_id)
        if final is not None and (newest is None
                                  or final.created_at > newest.created_at):
            return final
        return newest
    if newest is None:
        return None
    if newest.generation_type in WINDOW_TYPES:
        return window_set_tip(user_id, newest.window_set) or newest
    set_id = current_window_set(user_id)
    if set_id is None:
        return newest
    final = latest_set_final(user_id, set_id)
    if final is not None and newest.created_at > final.created_at:
        return newest
    return window_set_tip(user_id, set_id) or newest


def maybe_trigger_profile_update(user_id, model_id=None,
                                  force_full_regen=False,
                                  integrate_only=False):
    """
    Check concurrency guard and dispatch update_user_profile if safe.
    Returns the task_id or None if skipped. integrate_only: run only the
    integration over the chain ending at the update base
    (``integration_due``).
    """
    user = User.query.get(user_id)
    if not user:
        return None
    if not account_allows_ai(user):
        logger.info(
            f"Skipping profile update for user {user_id}: opted out of AI usage")
        return None
    from backend.utils.hidden_rows import account_on_hold
    if account_on_hold(user_id):
        logger.info(f"Skipping profile update for user {user_id}: account "
                    "being deleted")
        return None
    # A content-policy block stops it for good, the import hand-off
    # included: the blocked writing would go out again (Peter, 2026-11-04).
    code = refusal_backoff.policy_block_for(
        user_id, refusal_backoff.PROFILE_REQUEST_TYPES)
    if code:
        logger.info(f"Skipping profile update for user {user_id}: the "
                    f"provider's content-policy filter blocked it ({code})")
        return None

    # Check concurrency guard
    if user.profile_generation_task_id:
        if not _is_task_stale(user):
            logger.info(
                f"Skipping profile update for user {user_id}: "
                f"task {user.profile_generation_task_id} in progress"
            )
            return None
        # Clear stale guard
        logger.info(
            f"Clearing stale profile task guard for user {user_id}: "
            f"task {user.profile_generation_task_id}"
        )
        user.profile_generation_task_id = None
        user.profile_generation_task_dispatched_at = None
        db.session.commit()

    if model_id is None:
        from backend.utils.llm_nodes import default_model_for
        model_id = default_model_for(user)

    latest_profile = profile_update_base(user_id)

    prev_id = None if force_full_regen else (
        latest_profile.id if latest_profile else None
    )

    if integrate_only:
        if prev_id is None:
            return None
        task = update_user_profile.delay(
            user_id, model_id, prev_id, integrate_only=True)
    else:
        task = update_user_profile.delay(user_id, model_id, prev_id)
    user.profile_generation_task_id = task.id
    user.profile_generation_task_dispatched_at = datetime.utcnow()
    db.session.commit()

    logger.info(
        f"Dispatched profile update task {task.id} for user {user_id}"
        f" (force_full_regen={force_full_regen},"
        f" integrate_only={integrate_only})"
    )
    return task.id


def new_units_since_cutoff(user, cutoff):
    """Units of new AI-readable, alive writing since a profile's cutoff:
    the volume the update gate compares with UPDATE_THRESHOLD_UNITS. One
    query for both gates (the batch seeder and the hourly check).

    Deleted nodes are left out: an update never reads their content (the
    export renders a tombstone). Writing created after the cutoff, as the
    window reads it: updated_at counted every imported node (its import
    time) as new, so the first entry after a large import triggered a tiny
    update and a re-integration (R11, #545). No cutoff (a legacy version
    saved before cutoffs were recorded, or a hand-written first profile,
    which the ladder decides for): all the user's data counts. After a no
    to the tweet seed, the tweets a pre-fill brought in are left out
    (#662, utils/privacy.withheld_prefill_clauses)."""
    from sqlalchemy import func, or_
    from backend.models import Node
    from backend.utils.privacy import withheld_prefill_clauses
    q = db.session.query(func.coalesce(func.sum(Node.token_count), 0)).filter(
        or_(Node.user_id == user.id, Node.human_owner_id == user.id),
        Node.ai_usage.in_(['chat', 'train']),
        Node.deleted_at.is_(None),
        *withheld_prefill_clauses(user.id),
    )
    if cutoff is not None:
        q = q.filter(Node.created_at > cutoff)
    return q.scalar()


def maybe_trigger_incremental_profile_update(user, ignore_backoff=False):
    """
    Check if enough new writing has accumulated to trigger an
    incremental profile update. Called periodically by Celery beat.

    ignore_backoff: skip the refusal backoff (wait and stop). Only the
    import hand-off passes it: new data is a new input, so a build the
    import triggers runs at once (voice review, 2026-10-01). The hourly
    check never does.
    """
    from datetime import datetime, timedelta
    from backend.models import Node

    if not account_allows_ai(user):
        return None

    # Only for paid plans (set by hand, or a subscription, #438)
    if not user.on_paid_plan:
        return None

    # Batch-selected users are driven by the batch pipeline
    # (backend/tasks/profile_batch.py), not the synchronous path — unless they
    # exhausted their batch retries, in which case sync is the last resort.
    # Local import avoids a circular import (profile_batch imports exports).
    from backend.tasks.profile_batch import (
        use_batch_for_user, MAX_BATCH_ATTEMPTS)
    if use_batch_for_user(user, flask_app.config) and (
            user.profile_force_batch
            or (user.profile_batch_attempts or 0) < MAX_BATCH_ATTEMPTS):
        # Pinned (pre-filled) accounts never take the sync last resort —
        # a persistent batch failure leaves them visibly "generating" in
        # the admin list rather than silently running at full price.
        return None

    # User must have been inactive for at least 30 minutes
    last_node = Node.query.filter_by(user_id=user.id) \
        .order_by(Node.created_at.desc()).first()
    MIN_INACTIVITY = timedelta(minutes=30)
    if last_node and (datetime.utcnow() - last_node.created_at) < MIN_INACTIVITY:
        return None

    # After a refused (cut-off) output the gates below stay open — nothing
    # was saved — so without this the same billed call repeats hourly (#368).
    if not ignore_backoff and refusal_backoff.profile_in_backoff(user.id):
        return None
    # A content-policy block stops it for good, an import's trigger
    # included: the blocked writing would go out again (Peter, 2026-11-04).
    if refusal_backoff.policy_block_for(
            user.id, refusal_backoff.PROFILE_REQUEST_TYPES):
        return None
    # An import whose re-tip waited for window work in flight (#639) is
    # applied now, and its build starts as the import's hand-off starts it.
    waited = apply_waiting_import_date(user)
    if waited == "error":
        return None          # the date stays; recorded, tried again later
    if waited in ("full", "revert"):
        return maybe_trigger_profile_update(
            user.id, force_full_regen=(waited == "full"))

    latest_profile = profile_update_base(user.id)

    MIN_INTERVAL = timedelta(hours=1)

    if latest_profile:
        # An unfinished chain — data beyond the cutoff that is OLDER than
        # the version (an import still being folded in, a chunk lost to a
        # restart) — continues regardless of the interval / volume gates.
        if should_continue_chain(user, latest_profile):
            logger.info(
                f"User {user.id}: continuing an unfinished profile chain")
            return maybe_trigger_profile_update(
                user.id, force_full_regen=user.profile_needs_full_regen)
        # A rebuilt chain that has still to merge the user's version (its
        # merge failed, or the run stopped before it) merges it now (#183).
        if pending_merge_version(user) is not None:
            logger.info(
                f"User {user.id}: merging the user's version into the "
                f"rebuilt chain")
            return maybe_trigger_profile_update(
                user.id, force_full_regen=user.profile_needs_full_regen)
        # A finished chain whose integration was refused (or lost): run the
        # integration alone (#368).
        if integration_due(user, latest_profile):
            logger.info(
                f"User {user.id}: chain {latest_profile.id} has no "
                f"integration; integrating it")
            return maybe_trigger_profile_update(
                user.id, integrate_only=True)
        # Check minimum interval
        if (datetime.utcnow() - latest_profile.created_at) < MIN_INTERVAL:
            return None

    # No profile, or a provisional one: the ladder decides, and every
    # build is from scratch (the earlier provisional versions stay as
    # history, unchained).
    if latest_profile is None or profile_is_provisional(latest_profile):
        due, total, threshold = provisional_build_due(user, latest_profile)
        if not due:
            logger.debug(
                f"User {user.id}: {total} units, next provisional build at "
                f"{threshold}")
            return None
        logger.info(
            f"User {user.id}: {total} units >= {threshold} — "
            f"{'first' if latest_profile is None else 'next provisional'} "
            f"build from scratch")
        # As the batch seeder does: if the build stops before its first
        # chunk is saved, the next run is from scratch again (chunk 1
        # clears the flag), not an update on the provisional base.
        user.profile_needs_full_regen = True
        db.session.commit()
        return maybe_trigger_profile_update(user.id, force_full_regen=True)

    if latest_profile:
        new_tokens = new_units_since_cutoff(
            user, latest_profile.source_data_cutoff)

    if new_tokens >= UPDATE_THRESHOLD_UNITS:
        logger.info(
            f"User {user.id}: triggering profile update — "
            f"{new_tokens} units >= {UPDATE_THRESHOLD_UNITS} threshold"
        )
        return maybe_trigger_profile_update(
            user.id, force_full_regen=user.profile_needs_full_regen
        )

    logger.debug(
        f"User {user.id}: skipping profile update — "
        f"{new_tokens} units < {UPDATE_THRESHOLD_UNITS} threshold"
    )
    return None


@celery.task
def check_pending_profile_updates():
    """Periodic task: check all eligible users for pending profile updates."""
    with flask_app.app_context():
        if flask_app.config.get("PROFILE_UPDATES_PAUSED"):
            logger.info(
                "PROFILE_UPDATES_PAUSED — skipping sync profile-update check")
            return
        # Voice-Mode users minus the llm-<model> placeholder accounts.
        # Shared helper keeps NULL-twitter_id (email signup) users in —
        # a bare NOT LIKE drops them (NULL NOT LIKE = NULL). See
        # User.profile_eligible_query.
        users = User.profile_eligible_query().all()
        for user in users:
            try:
                maybe_trigger_incremental_profile_update(user)
            except Exception as e:
                # The next user starts from a clean session (#639).
                db.session.rollback()
                logger.warning(
                    f"Profile update check failed for user {user.id}: {e}"
                )


@celery.task(bind=True)
def export_user_threads(self, user_id: int):
    """
    Asynchronously export user's threads to formatted text.

    Args:
        user_id: Database ID of the user

    Returns:
        dict: Export result with formatted text
    """
    logger.info(f"Starting thread export task for user {user_id}")

    with flask_app.app_context():
        user = User.query.get(user_id)
        if not user:
            raise ValueError(f"User {user_id} not found")

        try:
            self.update_state(state='PROGRESS', meta={'progress': 20, 'status': 'Building export'})

            # The user's own download: rows marked 'none' are included.
            export_content = build_user_export_content(
                user, filter_ai_usage=False)

            if not export_content:
                raise ValueError("No threads found to export")

            logger.info(f"Thread export successful for user {user_id}: {len(export_content)} characters")

            return {
                'user_id': user_id,
                'status': 'completed',
                'export_length': len(export_content),
                'content': export_content
            }

        except Exception as e:
            logger.error(f"Thread export error for user {user_id}: {e}", exc_info=True)
            raise
