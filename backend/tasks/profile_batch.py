"""Poll-driven Batch API pipeline for profile generation (issue #173, Part A).

Profile chunks are sequential (chunk N's prompt embeds chunk N-1's output), so
a single user's rebuild can't be parallel-batched. Instead:

- ``seed_profile_batches`` (hourly) accumulates each batch-selected, eligible
  user's CURRENT step into one cohort batch and submits it (in several
  batches when the requests pass PROFILE_BATCH_MAX_BYTES).
- ``poll_profile_batches`` (~60s) collects finished batches, saves each result
  (advancing that user's chain via the same ``_save_profile`` the sync path
  uses), enqueues the next step (next chunk → integration → done), and submits
  the next cohort batch (in several batches when the next steps pass
  PROFILE_BATCH_MAX_BYTES).

State = ProfileBatchJob (the batch envelope + per-item metadata to route
results back) + the per-chunk UserProfile rows (the resume cursor) + the
User.profile_batch_pending / profile_batch_attempts guards. A crash between
ticks loses nothing: the poller re-checks pending jobs and the last saved
UserProfile is the cursor.

Gated by use_batch_for_user (canary allowlist OR global switch); non-selected
users stay on the synchronous path. See docs/design/profile-batch-processing.md
"""
from contextlib import contextmanager
from datetime import datetime, timedelta

from celery.utils.log import get_task_logger
from flask import current_app
from sqlalchemy import func, or_

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import User, UserProfile, Node, ProfileBatchJob
from backend.llm_providers import (
    DEFAULT_MAX_OUTPUT_TOKENS, model_input_cap, EmptyTruncatedOutputError)
from backend.utils.chunk_plan import (
    UPDATE_THRESHOLD_UNITS, next_window_budget, max_units_for_cap)
from backend.utils.api_keys import get_api_keys_for_usage
from backend.utils.encryption import key_service_unavailable
from backend.utils.error_privacy import describe_exception
from backend.utils.privacy import account_allows_ai
from backend.utils import refusal_backoff, soft_limit
from backend.utils.llm_batch import (
    BATCH_JOB_MAX_AGE, batch_submit, batch_check_and_collect,
    apply_batch_key_override, batch_ended, blocked_items,
    drop_openai_batch, list_batches)
from backend.utils import anthropic_batch_deletion
# Module reference, not `from ... import names`: exports imports
# celery_app, which imports this module to register its tasks. When a
# web request touches backend.tasks.exports FIRST (e.g. POST
# /export/update_profile on a fresh gunicorn worker), exports is only
# partially initialised at this point and a names-import raises
# ImportError; attribute access at call time is fine.
from backend.tasks import exports as _exports

from backend.utils.hidden_rows import (
    ReadBeforeDeletion, account_on_hold, corpus_changed, item_read_at,
)
logger = get_task_logger(__name__)

# Mirror maybe_trigger_incremental_profile_update's gates (exports.py);
# the volume threshold is UPDATE_THRESHOLD_UNITS (backend/utils/chunk_plan).
MIN_INACTIVITY = timedelta(minutes=30)
MIN_INTERVAL = timedelta(hours=1)

MAX_BATCH_ATTEMPTS = 3              # batch retries before sync last-resort
# A job still pending after this is failed and retried. Both providers end
# a batch themselves at 24 h and still return its finished (billed)
# results, so the stale rule waits for that plus polling slack instead of
# failing a just-expired batch before its results are read (#419).
BATCH_STALE_AFTER = BATCH_JOB_MAX_AGE

# Item kinds of a large build's window set (tasks/profile_windows, #545).
SET_ITEM_KINDS = ("window", "group", "final")


def use_batch_for_user(user, config):
    """A user takes the Batch path if the global switch is on, their id is
    in the canary allowlist (issue #173), or they are pinned to batch
    (User.profile_force_batch — admin pre-fills)."""
    return (bool(config.get("PROFILE_USE_BATCH"))
            or bool(getattr(user, "profile_force_batch", False))
            or user.id in config.get("PROFILE_BATCH_USER_IDS", set()))


# ── helpers ────────────────────────────────────────────────────────────

BATCH_LOCK_KEY = "loore:profile_batch:lock"
BATCH_LOCK_TTL = 30 * 60  # a poll/seed pass must finish well within this


@contextmanager
def batch_pipeline_lock():
    """Serialize seed/poll passes. On 2026-08-27 a 17-minute poll overlapped
    the next ~60s poll: both collected the same job, both built 'the next
    request' for the same users, and the cohort went out with duplicate
    custom_ids — which OpenAI rejects wholesale, and which re-seeded
    itself on every subsequent step (5 items per user, 5x the cost).

    Yields True when the lock was acquired (or Redis is unreachable — the
    pipeline must not stop because the lock store is down), False when
    another pass holds it (caller skips this cycle)."""
    client = None
    try:
        import redis
        client = redis.Redis.from_url(current_app.config.get(
            "CELERY_BROKER_URL", "redis://localhost:6379/0"),
            socket_connect_timeout=2)
        acquired = bool(client.set(BATCH_LOCK_KEY, "1", nx=True, ex=BATCH_LOCK_TTL))
    except Exception as e:  # no redis (tests, local) → run unlocked
        logger.warning(f"profile batch lock unavailable ({e}); running unlocked")
        client, acquired = None, True
    if not acquired:
        logger.info("profile batch pass skipped: another pass holds the lock")
        yield False
        return
    try:
        yield True
    finally:
        if client is not None:
            try:
                client.delete(BATCH_LOCK_KEY)
            except Exception:
                pass


def _spend_capped(user):
    """Whether the per-user monthly spend cap (backend/utils/spend.py) holds
    this user's next profile step back. The same rule as the synchronous
    task, which checks ``user_is_capped`` on entry: spend logged in
    APICostLog this month (all providers) at or over the user's limit
    blocks them until the month rolls over, and the admin is emailed once.

    One difference in timing: every cost row dispatches the check that sets
    the block 15 s later (ENFORCE_CAP_DELAY_SECONDS), but the poller builds
    the next step right after it saves this step's cost. So the check runs
    here first, and a user whose step just crossed the cap gets no next
    step. It runs whatever the global limit: enforce_user_spend_cap
    resolves the user's effective limit (their own limit from the admin
    Users tab wins), so a user with their own limit is stopped even while
    PER_USER_MONTHLY_LIMIT_USD is 0. For an uncapped user it returns before
    any query (the user is already loaded in the session)."""
    from backend.utils.spend import enforce_user_spend_cap, user_is_capped
    if user_is_capped(user):
        return True
    enforce_user_spend_cap(user.id, current_app.config)
    return user_is_capped(user)


def _hold_for_cap(user):
    """Remember that the spend cap holds back this user's batch profile
    work, so the hourly seeder resumes it when the cap lifts (next month,
    or when the admin raises the user's limit) even for an account its
    eligible cohort leaves out: a pre-filled account not yet activated,
    whose build started from an immediate seed."""
    if not user.profile_cap_held:
        user.profile_cap_held = True
        db.session.commit()


# ── an import's build waits for the imports to stop (#598) ────────────────
# Peter, 2026-11-05: an import only marks the account as needing a build;
# the build starts after the same 30-minute inactivity window as the other
# gates (MIN_INACTIVITY), so a second import shortly after the first is
# read by the same build instead of a wasted one.


def mark_import_activity(user_id):
    """Record import activity for the quiet period: an import finished, or
    a Twitter import committed a batch (a running one)."""
    User.query.filter_by(id=user_id).update(
        {"profile_import_quiet_from": datetime.utcnow()},
        synchronize_session=False)
    db.session.commit()


def import_settling(user, now=None):
    """Whether the user's imports have not been quiet for MIN_INACTIVITY:
    a ChatGPT or Claude import is running (its lock is fresh), or the last
    import finished, or an entry was written in Loore after it, less than
    MIN_INACTIVITY ago. Imported entries keep their own dates, so the
    newest entry alone does not show an import."""
    from backend.utils import conversation_stash
    try:
        if conversation_stash.running_job(user.id) is not None:
            return True
    except Exception:  # an unreadable lock is not a running import
        logger.exception(f"User {user.id}: import lock unreadable")
    since = user.profile_import_quiet_from
    if since is None:
        return False
    last_node = (Node.query.filter_by(user_id=user.id)
                 .order_by(Node.created_at.desc()).first())
    if last_node is not None and last_node.created_at > since:
        since = last_node.created_at
    return (now or datetime.utcnow()) - since < MIN_INACTIVITY


def seed_after_import(user):
    """The batch path's import hand-off: mark the import and seed once the
    quiet period has passed. A later import marks again and schedules its
    own seed; a seed that finds the imports still settling does nothing,
    and the hourly seeder (with the same gate) covers what it leaves."""
    mark_import_activity(user.id)
    seed_profile_batch_for_user.apply_async(
        (user.id,), {"ignore_backoff": True, "after_import": True},
        countdown=int(MIN_INACTIVITY.total_seconds()))


def _release_cap_hold(user):
    if user.profile_cap_held:
        user.profile_cap_held = False
        db.session.commit()


def _cap_held_users(exclude_ids):
    """Users whose batch profile work the cap held back, outside the hourly
    cohort: resumed the way the build started (an immediate seed passes
    them in without the eligibility query). A deactivated account stays
    paused (deactivation is the admin's pause switch); a never-activated
    one (a pre-fill waiting for its owner) is resumed."""
    return _held_users(User.profile_cap_held, exclude_ids)


def _held_users(flag, exclude_ids):
    # Payments on (#438): an account whose subscription lapsed gets no
    # background model work, a held build included. A pre-fill for an
    # account that never had a subscription goes on: it is Loore's service
    # to them (Peter, 2026-11-12: "Prefill is a very different case"). Nor
    # an account held as spam (#713), as a blocked one is left out here.
    from backend.utils.approval import not_held_as_spam_clause
    from backend.utils.subscriptions import access_state
    return [u for u in User.query.filter(
        flag.is_(True),
        User.deleted_at.is_(None),
        or_(User.approved.is_(True), User.deactivated_at.is_(None)),
        *not_held_as_spam_clause(),
    ).all() if u.id not in exclude_ids and access_state(u) != "lapsed"]


# ── batch profile work waiting for a later pass (Peter, 2026-11-03) ─────
# The hourly seeder's cohort leaves out accounts not yet activated (the
# pre-filled Beta cohort), so profile work that waits for a later pass
# would wait there until activation: work a full queue sent back, a step
# or final waiting out a refusal backoff, a window stopped for a day
# after provider failures, a failed step re-seeded next cycle. As for
# the spend cap's hold: remember it, and the hourly seeder sends it again
# for such accounts too, after the same gates (backoff, stops, attempt
# limits), which this hold leaves exactly as they are.

def _hold_work(user_ids):
    """Remember that these users' batch profile work waits for a later
    pass (a full queue, a failed or refused step, a refused merge)."""
    changed = False
    for user_id in set(user_ids):
        u = User.query.get(user_id)
        if u is not None and not u.profile_work_held:
            u.profile_work_held = True
            changed = True
    if changed:
        db.session.commit()


def _release_work_hold(user, done=False):
    """Release the hold: ``done`` when the work went out; otherwise only
    when nothing waits for time to pass (``_work_waits``): a gate that is
    closed for the backoff hour or a window's provider stop is not
    "nothing left to do"."""
    if not user.profile_work_held:
        return
    if not done and _work_waits(user):
        return
    user.profile_work_held = False
    db.session.commit()


def _work_waits(user):
    """Whether the user's batch profile work waits for time to pass: the
    refusal backoff's hour after a first refused output, or a window of
    the user's set stopped for a day after provider failures. A refusal
    stop that only a new version lifts is not waiting: the build gave up
    (the admin column and Sentry show it), and the hold goes."""
    n, until, _stopped = refusal_backoff.profile_backoff_state(user.id)
    if n and until is not None and until > datetime.utcnow():
        return True
    # An import's date waits to be applied (#639): a later pass applies it
    # (after the work in flight, the imports' quiet period, a backoff, or a
    # re-tip that failed), also for an account outside the cohort.
    if user.profile_import_retip_from is not None:
        return True
    from backend.tasks import profile_windows
    return profile_windows.provider_stop_waits(user)


def _work_held_users(exclude_ids):
    """Users whose batch profile work waits for a later pass, outside the
    hourly cohort, by the cap hold's rule: not deleted, and approved or
    never deactivated (a deactivated account stays paused)."""
    return _held_users(User.profile_work_held, exclude_ids)


def _model_for(user):
    from backend.utils.llm_nodes import default_model_for
    return default_model_for(user)


def _provider_and_model(model_id):
    cfg = current_app.config["SUPPORTED_MODELS"].get(model_id)
    if not cfg:
        raise ValueError(f"Unsupported model: {model_id}")
    return cfg["provider"], cfg["api_model"]


def _provider_key(provider, api_model, endpoint=None):
    from backend.utils.llm_batch import openai_batch_key
    return ("anthropic" if provider == "anthropic"
            else openai_batch_key(api_model, endpoint))


def _latest_non_integration_profile(user_id):
    return (UserProfile.query.filter(
        UserProfile.user_id == user_id,
        UserProfile.generation_type != 'integration')
        .order_by(UserProfile.created_at.desc()).first())


def _new_token_count(user, cutoff):
    return _exports.new_units_since_cutoff(user, cutoff)


def _should_seed(user, ignore_backoff=False):
    """Whether the user has crossed the trigger gates right now. Mirrors
    maybe_trigger_incremental_profile_update (inactivity, interval, tokens)
    without dispatching.

    ignore_backoff: skip the refusal backoff (wait and stop) — only for a
    seed an import dispatches (the import is new input) or the admin
    "Build profile" button sends after the admin confirmed the override
    (voice review, 2026-10-01).

    A content-policy block's stop holds whatever ``ignore_backoff`` says:
    an import does not lift it, since the blocked writing would go out
    again with the new; the admin's confirmed Build profile lifts it
    first (refusal_backoff.lift_policy_block; Peter, 2026-11-04)."""
    if refusal_backoff.policy_block_for(
            user.id, refusal_backoff.PROFILE_REQUEST_TYPES):
        return False
    # The refusal backoff outranks every gate, the regen flag included: a
    # refused chunk leaves them all open, and a pinned (force-batch)
    # account is never stopped by MAX_BATCH_ATTEMPTS (#368). This also
    # holds the admin "Build profile" button, which seeds through here,
    # unless the admin confirmed the override (force).
    if not ignore_backoff and refusal_backoff.profile_in_backoff(user.id):
        return False
    # An import whose re-tip waited for the user's window work in flight
    # (#639) is applied first: the gates below then see the re-tipped set
    # (its unread range) or the rebuild flag. A re-tip that failed (rolled
    # back and recorded) keeps its date, and nothing is built over the set
    # it was to replace; the seeder goes on with the next user.
    if _exports.apply_waiting_import_date(user) == "error":
        return False
    # A pending full rebuild overrides the volume/interval gates: the
    # rebuild was explicitly requested (regen button, failure recovery,
    # repair script) and the gates measure "new tokens since cutoff" —
    # a cutoff the flag often exists to disavow.
    if user.profile_needs_full_regen:
        return True
    last_node = (Node.query.filter_by(user_id=user.id)
                 .order_by(Node.created_at.desc()).first())
    if last_node and (datetime.utcnow() - last_node.created_at) < MIN_INACTIVITY:
        return False
    # The base the next step builds on: the newest AI-readable version
    # (a version marked 'none' is skipped, #346).
    latest = _exports.profile_update_base(user.id)
    # An unfinished chain — data beyond the cutoff that is OLDER than the
    # version (a pre-fill or import still being folded in, a chunk lost to
    # a worker restart: 2026-08-27, MarvinKeilbach) — continues regardless
    # of the interval / volume gates, which measure organic growth. The
    # continue rule of docs/design/chunk-planner.md: it replaces the
    # pinned-account special case and never leaves a tail unread.
    if latest is not None and _exports.should_continue_chain(user, latest):
        return True
    # A large build's window set with a range still to read, a group or
    # its final due (tasks/profile_windows, #545).
    from backend.utils.profile_versions import WINDOW_TYPES
    if latest is not None and latest.generation_type in WINDOW_TYPES:
        from backend.tasks import profile_windows
        if profile_windows.set_work_due(user, latest):
            return True
    # A rebuilt chain that has still to merge the user's version (its merge
    # failed, or the run stopped before it) merges it now (#183).
    if latest is not None and _exports.pending_merge_version(user) is not None:
        return True
    # A finished chain whose integration was refused (or lost): the seeder
    # builds the integration alone (_seed_profile_batches passes
    # allow_chunk=False, #368).
    if _exports.integration_due(user, latest):
        return True
    if latest and (datetime.utcnow() - latest.created_at) < MIN_INTERVAL:
        return False
    if latest is None or _exports.profile_is_provisional(latest):
        # No profile, or a provisional one: the ladder (5k, 10k, 15k, 25k,
        # 50k, then T) decides, and the build is from scratch — the one
        # side effect of this gate is the regen flag, which the request
        # builder honours and clears once chunk 1 commits. The earlier
        # provisional versions stay as history, unchained.
        due, _total, _threshold = _exports.provisional_build_due(user, latest)
        if due:
            user.profile_needs_full_regen = True
            db.session.commit()
        return due
    # Null cutoff (a legacy version): nothing has been folded in yet, so
    # all eligible data counts as new — measure it instead of force-seeding
    # (mirrors maybe_trigger_incremental_profile_update). A first profile
    # written by hand covers no data and takes the ladder above.
    new_tokens = _new_token_count(user, latest.source_data_cutoff)
    return new_tokens >= UPDATE_THRESHOLD_UNITS


def _build_next_profile_request(user, allow_chunk=True, chunk_num=1):
    """Build the request for the user's CURRENT step, or None if there's
    nothing to do. Mirrors the 'what's next' decision of
    _do_initial_generation / _do_incremental_update / _chunked_profile_loop /
    _do_integration, but produces a batch request instead of calling the LLM.

    allow_chunk=False skips straight to the integration decision: the
    poller passes it after a saved chunk when only data newer than that
    chunk's render remains (organic growth waits for the seeding gates).

    chunk_num is this step's ordinal within the run (1 from the seeder;
    the poller passes the applied chunk's number + 1). It is recorded in
    the item meta with the planned total so the progress endpoint can
    label the in-flight step without re-running the plan (#258). A run
    re-seeded after a failed step starts the count over.

    Returns {"provider", "request", "meta"} or None.
    """
    # Checked here, not only by the seeder: this builder also advances a
    # chain after each collected step, and the account setting may have
    # changed since the chain started (#346).
    if not account_allows_ai(user):
        logger.info(f"User {user.id}: opted out of AI usage; no profile step")
        return None
    # Likewise the spend cap: a step already submitted is collected and its
    # cost logged, but a user who reached the cap gets no next step. The
    # chain stays where it is and the seeder continues it once the cap
    # resets at the start of the next month (or the admin raises the limit).
    if _spend_capped(user):
        logger.warning(f"User {user.id}: spend-capped; no profile step")
        return None
    model_id = _model_for(user)
    provider, api_model = _provider_and_model(model_id)

    # A pending full rebuild starts from scratch — ignore the existing
    # chain, mirroring the sync endpoint's force_full_regen → prev_id=None.
    # The flag is cleared once the from-scratch chunk 1 commits
    # (_apply_result), so subsequent chunks chain normally.
    prev = (None if user.profile_needs_full_regen
            else _exports.profile_update_base(user.id))
    prev_id = prev.id if prev else None
    cutoff = prev.source_data_cutoff if prev else None
    cumulative = (prev.source_tokens_used or 0) if prev else 0

    # #183, option 2: a from-scratch build merges the user's versions the
    # current chain carries into the new chain, each at its date and the
    # oldest first (#421); a chain that has reached the next one's date
    # merges it before anything else, one merge per request. An older one
    # is merged without the lines a newer one changed, and not at all when
    # none of its own changes is left (#421, option (c)).
    if prev is None and _exports.plan_user_version_merge(
            user, _exports.profile_update_base(user.id)) is not None:
        db.session.commit()
    merge = _exports.next_user_merge(
        user, prev, lambda: (allow_chunk
                             and _exports.should_continue_chain(user, prev)))
    if merge is not None:
        return _merge_request(user, prev, merge, provider, api_model,
                              model_id, chunk_num)
    pending = _exports.pending_merge_version(user) if prev is not None \
        else None

    # The remainder after the cutoff, summed in the export window's own
    # scope, is planned into equal chunks (docs/design/chunk-planner.md):
    # the chunk COUNT is rounded, so a remainder of any size is covered
    # with no leftover tail, and the model's real-token cap only ever
    # raises the count. Nothing is deferred to "the next update cycle" —
    # a pre-filled corpus never gets one. The export reads the engaged
    # scope — own threads AND replies in other users' threads (#110) —
    # and from-scratch builds (cutoff=None) go through the same
    # incremental machinery.
    remaining = _exports.count_remaining_units(user.id, cutoff) if allow_chunk else 0
    if remaining > 0:
        from backend.tasks import profile_windows
        if profile_windows.meets_blocked(user.id, cutoff):
            # A chained chunk would hold a blocked range whole; only the
            # window path cuts around it (wants_window_build routes the
            # build there; with the window path switched off nothing is
            # built). Never sent.
            logger.warning(f"User {user.id}: the writing after {cutoff} "
                           f"meets a blocked range; no chained chunk")
            return None
        cfg = current_app.config["SUPPORTED_MODELS"].get(model_id) or {}
        input_cap = model_input_cap(cfg, DEFAULT_MAX_OUTPUT_TOKENS)
        rho = _exports.tokens_per_unit(user, model_id)
        k, size, budget = next_window_budget(
            remaining, max_units=max_units_for_cap(input_cap, rho))
        logger.info(
            f"User {user.id}: batch chunk plan — {remaining} units remain "
            f"after {cutoff}: {k} chunk(s) of {size:.0f}, window budget "
            f"{budget} (cap {input_cap} tokens at {rho:.2f} tokens/unit)")
        is_first_initial = prev is None

        def _prompt_for(chunk):
            if is_first_initial:
                gen_template = _exports._load_prompt(
                    "profile_generation.txt", user_id=user.id)
                return gen_template.replace(
                    "{user_export}", _exports.chunk_content_for_prompt(chunk))
            # A version the user wrote or edited carries the same author
            # note as in the sync loop (#183).
            return _exports.build_chunk_prompt(
                _exports.build_update_template(user.id),
                _exports.update_base_content(prev),
                cumulative, chunk, prev.source_origin_stats)

        # Pre-submit sizing (shared build_fitted_chunk): count the prompt
        # and shrink the window BEFORE submitting, instead of burning a
        # batch attempt on an overflow rejection. A window still over the
        # cap after the sizing rounds is submitted; the failed-item /
        # attempts machinery handles the overflow.
        rendered_at = datetime.utcnow()
        fitted = _exports.build_fitted_chunk(
            user, model_id, get_api_keys_for_usage(current_app.config, "chat"),
            input_cap, cutoff, budget, remaining, _prompt_for)
        if fitted is not None:
            chunk, prompt = fitted
            if not is_first_initial:
                generation_type = "update"
            elif k == 1:
                generation_type = "initial"   # the whole corpus in one chunk
            else:
                generation_type = "iterative"
            latest_ts = chunk["latest_node_created_at"]
            # NB: Anthropic requires custom_id to match ^[a-zA-Z0-9_-]{1,64}$ —
            # no colons. Underscore-delimited, parsed nowhere (routing is by
            # exact match against the stored items), so the format is free to
            # change.
            cid = f"profile_{user.id}_{prev_id or 0}_chunk"
            return {
                "provider": provider,
                # The rows the chunk was rendered from, in memory only: the
                # slice reads them again before it goes out
                # (_still_sendable).
                "node_ids": profile_windows.rows_read(chunk),
                "request": {
                    "custom_id": cid, "model_id": model_id,
                    "api_model": api_model,
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": prompt}]}],
                    "max_tokens": DEFAULT_MAX_OUTPUT_TOKENS,
                    # The next chunk's prompt carries this one's result:
                    # no shared prefix, no prompt cache write (#803).
                    "one_shot": True,
                },
                "meta": {
                    "custom_id": cid, "user_id": user.id, "kind": "chunk",
                    "prev_profile_id": prev_id,
                    "generation_type": generation_type,
                    "prev_cumulative": cumulative,
                    "origin_stats": _exports.merge_origin_stats(
                        prev.source_origin_stats if prev else None,
                        chunk.get("origin_stats")),
                    "source_data_cutoff": (
                        latest_ts.isoformat() if latest_ts else None),
                    # The chunk's first entry: where a blocked range
                    # starts if the provider blocks it.
                    "earliest": (chunk["earliest_node_created_at"].isoformat()
                                 if chunk.get("earliest_node_created_at")
                                 else None),
                    # When the window was rendered: the saved version's
                    # continue-rule boundary (data written after it is
                    # organic growth).
                    "rendered_at": rendered_at.isoformat(),
                    "model_id": model_id,
                    # Stored units of the window: advances the profile's
                    # cumulative figure and, against the provider-reported
                    # input_tokens, calibrates the user's tokens-per-unit
                    # ratio for the next cap check (_apply_result).
                    "chunk_units": chunk["unit_count"],
                    # Progress label only (GET /export/profile-progress):
                    # "Chunk n of ~N", N = chunks done before this one
                    # plus the plan for the remainder.
                    "chunk_num": chunk_num,
                    "chunk_total": chunk_num - 1 + k,
                },
            }

    # The run ends before the chain reached the date of the user's versions
    # it must merge (they are newer than all of the writing): the merges
    # are the run's last steps, oldest first, one per request (#183, #421).
    if pending is not None:
        merge = _exports.next_user_merge(user, prev, lambda: False)
        if merge is not None:
            return _merge_request(user, prev, merge, provider, api_model,
                                  model_id, chunk_num)

    # No (full-size) new data → integrate the chain if there are ≥2 versions
    # and we haven't already integrated this tip.
    if prev is not None:
        chain = _exports._collect_iterative_chain(prev.id)
        already = UserProfile.query.filter_by(
            user_id=user.id, generation_type="integration",
            parent_profile_id=prev.id).first()
        if _exports.needs_integration(chain) and not already:
            read_at = datetime.utcnow()
            messages, _chain = _exports.build_integration_messages(user.id, prev.id)
            if messages is not None:
                cid = f"profile_{user.id}_{prev.id}_integration"
                return {
                    "provider": provider,
                    "request": {
                        "custom_id": cid, "model_id": model_id,
                        "api_model": api_model, "messages": messages,
                        "max_tokens": DEFAULT_MAX_OUTPUT_TOKENS,
                        # Ends with the integration prompt: no later
                        # request starts with it (#803).
                        "one_shot": True,
                    },
                    "meta": {
                        "custom_id": cid, "user_id": user.id,
                        "kind": "integration", "prev_profile_id": prev.id,
                        "prev_source_tokens": prev.source_tokens_used,
                        "prev_origin_stats": prev.source_origin_stats,
                        "source_data_cutoff": (
                            prev.source_data_cutoff.isoformat()
                            if prev.source_data_cutoff else None),
                        "model_id": model_id,
                        # When it read the versions it merges: a content
                        # deletion after it drops the result (#590).
                        "read_at": read_at.isoformat(),
                    },
                }
    return None


def _merge_request(user, prev, version, provider, api_model, model_id,
                   chunk_num):
    """The batch request of a rebuild's merge step (#183): the rebuilt
    chain's version ``prev`` and the user's ``version``, merged with the
    integration prompt (exports.build_merge_messages). ``version`` is what
    the merge reads (exports.user_merge_input): an older round without the
    lines a newer one changed (#421); the meta keeps its id."""
    read_at = datetime.utcnow()
    messages = _exports.build_merge_messages(user.id, prev, version)
    cid = f"profile_{user.id}_{prev.id}_merge"
    return {
        "provider": provider,
        "request": {
            "custom_id": cid, "model_id": model_id,
            "api_model": api_model, "messages": messages,
            "max_tokens": DEFAULT_MAX_OUTPUT_TOKENS,
            # As an integration: no prompt cache write (#803).
            "one_shot": True,
        },
        "meta": {
            "custom_id": cid, "user_id": user.id, "kind": "merge",
            "prev_profile_id": prev.id, "merged_profile_id": version.id,
            "model_id": model_id,
            # The ordinal the next chunk gets; a merge is not a chunk.
            "chunk_num": chunk_num,
            # When it read the two versions (#590, as an integration).
            "read_at": read_at.isoformat(),
        },
    }


def _response_from_result(result):
    """A collected batch result in the shape _save_profile expects. Every
    counter the collector reported (cache reads/writes, batch flag) is
    kept so the profile_batch cost row is priced cache-aware (#286);
    only total_tokens is derived here."""
    inp = result.get("input_tokens", 0) or 0
    out = result.get("output_tokens", 0) or 0
    return {**result, "input_tokens": inp, "output_tokens": out,
            "total_tokens": inp + out}


def _apply_result(user, item, result, submitted_at):
    """Save a collected batch result (advancing the user's chain) and return
    the next request, or None if the pipeline is complete. Idempotent: a step
    that already produced its profile is not saved twice.

    The duplicate check is scoped to rows created after this job was
    submitted: it must only catch THIS item being applied twice (poll
    races), not rows from earlier runs. A repeated from-scratch rebuild
    reproduces its predecessor's exact key tuple (parent=None, same
    deterministic chunk-1 cutoff), and matching those historic rows
    discarded every result and re-submitted chunk 1 forever."""
    response = _response_from_result(result)
    if not account_allows_ai(user):
        # Set to AI usage None while the step was in the batch: nothing of
        # it is saved (no 'none' version) and nothing more is built; its
        # cost is recorded. As the synchronous run and the window build's
        # collector drop such a result. A rebuild's pending merge stays,
        # so it runs once the account allows AI again.
        _exports._add_profile_cost_log(user, item["model_id"], response,
                                       batch=True)
        user.profile_batch_attempts = 0
        db.session.commit()
        logger.info(f"User {user.id}: batch {item.get('kind', 'chunk')} "
                    f"collected after AI usage was set to None; not saved")
        return None
    # A cut-off result (empty or partial) saves nothing and raises (#368):
    # the poller counts a failed attempt, and the re-seed — after the
    # refusal backoff in _should_seed — builds on the last good version
    # instead of an empty or incomplete chain tip.
    _exports.refuse_truncated_profile(
        user, item["model_id"], response,
        f"batch {item.get('kind', 'chunk')}", batch=True)
    cutoff = (datetime.fromisoformat(item["source_data_cutoff"])
              if item.get("source_data_cutoff") else None)

    if item["kind"] == "merge":
        return _apply_merge(user, item, response, submitted_at)

    if item["kind"] == "chunk":
        existing = UserProfile.query.filter_by(
            user_id=user.id, parent_profile_id=item["prev_profile_id"],
            source_data_cutoff=cutoff,
            generation_type=item["generation_type"]).filter(
            UserProfile.created_at >= submitted_at).first()
        if existing:
            # A duplicate of a step already applied (poll overlap / doubled
            # cohort). Advancing the chain from here would submit the SAME
            # next step twice — the duplicate-custom_id cascade. Stop.
            logger.info(f"User {user.id}: chunk already saved (idempotent) — "
                        f"duplicate item, not advancing")
            user.profile_batch_attempts = 0
            return None
        elif _exports.base_moved(user.id, item["prev_profile_id"]):
            # The user saved a version (an edit or a revert) while this
            # step was in the batch (#183). Saving the step would bury it:
            # the step never saw it, and the next one would build on the
            # step. Nothing is saved; the seeder's gates start the next
            # run from the newest version.
            _exports.discard_step_output(
                user, item["model_id"], response, "batch chunk", batch=True)
            user.profile_batch_attempts = 0
            return None
        else:
            if item["prev_profile_id"] is None:
                # A from-scratch first chunk: a version the user saved while
                # it was in the batch cleared the pending merge and is now
                # the update base; plan the merge of the newest version of
                # the user's again (#183).
                _exports.plan_user_version_merge(
                    user, _exports.profile_update_base(user.id))
            # Cumulative coverage in stored units. An item submitted before
            # the planner carries no unit count and accumulates the billed
            # input tokens it was built with (the legacy figure).
            units = item.get("chunk_units")
            cumulative = item["prev_cumulative"] + (
                units if units else response["input_tokens"])
            profile = _exports._save_profile(
                user, item["model_id"], response["content"], response,
                source_tokens_used=cumulative, source_data_cutoff=cutoff,
                generation_type=item["generation_type"],
                parent_profile_id=item["prev_profile_id"], batch=True,
                source_origin_stats=item.get("origin_stats"),
                # An item submitted before render times were recorded was
                # rendered right before its submission.
                source_rendered_at=(
                    datetime.fromisoformat(item["rendered_at"])
                    if item.get("rendered_at") else submitted_at),
                read_at=item_read_at(item))
            # mirror PR #181: a from-scratch full regen is no longer needed
            # once its first chunk is committed. Only a from-scratch chunk
            # (prev_profile_id None) satisfies the flag — a flag set while
            # an incremental chunk was already in flight must survive that
            # chunk so the next build honors it.
            if (user.profile_needs_full_regen
                    and item["prev_profile_id"] is None):
                user.profile_needs_full_regen = False
            logger.info(
                f"User {user.id}: saved batch chunk profile {profile.id}")
        if item.get("chunk_units"):
            observed = _exports.record_token_ratio(
                user, item["model_id"], item["chunk_units"],
                response.get("input_tokens"))
            if observed is not None:
                logger.info(f"User {user.id}: batch chunk calibration "
                            f"{observed} billed tokens per unit")
        user.profile_batch_attempts = 0
        # Next step: another chunk only over data that existed when this
        # chunk's window was rendered; growth since waits for the gates.
        return _build_next_profile_request(
            user, allow_chunk=_exports.should_continue_chain(user, profile),
            chunk_num=(item.get("chunk_num") or 0) + 1)

    # integration (parent_profile_id is the chain tip, unique per run,
    # but scope by submission time anyway for consistency)
    existing = UserProfile.query.filter_by(
        user_id=user.id, generation_type="integration",
        parent_profile_id=item["prev_profile_id"]).filter(
        UserProfile.created_at >= submitted_at).first()
    if not existing and _exports.base_moved(user.id, item["prev_profile_id"]):
        # As for a chunk: an integration saved over a newer version of the
        # user's would be the version the profile page shows, without it.
        _exports.discard_step_output(
            user, item["model_id"], response, "batch integration", batch=True)
        user.profile_batch_attempts = 0
        return None
    if not existing:
        _exports._save_profile(
            user, item["model_id"], response["content"], response,
            source_tokens_used=item.get("prev_source_tokens"),
            source_data_cutoff=cutoff, generation_type="integration",
            parent_profile_id=item["prev_profile_id"], batch=True,
            source_origin_stats=item.get("prev_origin_stats"),
            read_at=item_read_at(item))
        logger.info(f"User {user.id}: saved batch integration profile")
        # Integration = the batch rebuild finished for this user (#207).
        from backend.utils.notifications import notify_profile_ready
        notify_profile_ready(user.id)
    user.profile_batch_attempts = 0
    return None


def _apply_merge(user, item, response, submitted_at):
    """Save a collected merge step (#183) and return the next request:
    the rebuild goes on from the merge as from the version it merged."""
    base = UserProfile.query.get(item["prev_profile_id"])
    version = UserProfile.query.get(item["merged_profile_id"])
    existing = UserProfile.query.filter_by(
        user_id=user.id, parent_profile_id=item["prev_profile_id"],
        merged_profile_id=item["merged_profile_id"]).filter(
        UserProfile.created_at >= submitted_at).first()
    if existing:
        logger.info(f"User {user.id}: merge already saved (idempotent) — "
                    f"duplicate item, not advancing")
        user.profile_batch_attempts = 0
        return None
    if base is None or version is None or _exports.base_moved(user.id, base.id):
        # The user saved a version while the merge was in the batch: as for
        # a chunk, nothing is saved and the next run starts from it.
        _exports.discard_step_output(
            user, item["model_id"], response, "batch merge", batch=True)
        user.profile_batch_attempts = 0
        return None
    merged = _exports.save_merge(
        user, item["model_id"], response, base, version, batch=True,
        read_at=item_read_at(item))
    user.profile_batch_attempts = 0
    return _build_next_profile_request(
        user, allow_chunk=_exports.should_continue_chain(user, merged),
        chunk_num=item.get("chunk_num") or 1)


def _keep_first_step(b, seen_users, seen_ids):
    """Invariant: ONE in-flight step per user on the chained path. False
    for a duplicate custom_id (OpenAI rejects the whole batch) and for an
    extra step of a user already seen (they'd race each other on the
    chain): the first built is kept. A window set's items (meta "set",
    #545) are independent of each other: one user's windows, groups and
    final go out together. ``seen_users`` and ``seen_ids`` are the
    caller's, updated here: one submission's, or a whole pass's when it
    sends in slices (_RequestSlices)."""
    uid, cid = b["meta"]["user_id"], b["request"]["custom_id"]
    chained = "set" not in b["meta"]
    if cid in seen_ids or (chained and uid in seen_users):
        logger.warning(f"Dropping duplicate batch request {cid} for user {uid}")
        return False
    if chained:
        seen_users.add(uid)
    seen_ids.add(cid)
    return True


def _submit_requests(built, keys):
    """Group built requests by provider, submit one batch per provider/model,
    persist a ProfileBatchJob per returned batch id, and set guards.

    `built` items are not in flight until their batch id comes back; a failed
    submission clears the guard so the user is re-seeded next cycle. It also
    counts a batch attempt (MAX_BATCH_ATTEMPTS, then the synchronous
    full-price path), except when the provider refused the submit for an
    account reason (#369): a spend limit or a revoked key says nothing about
    the requests, and an outage spanning three hourly seeds would otherwise
    move every unpinned batch user to the full-price path for good."""
    seen_users, seen_ids = set(), set()
    built = [b for b in built if _keep_first_step(b, seen_users, seen_ids)]
    if not built:
        return 0
    # The users whose writing these requests read: a user whose entries
    # are not public-only is marked for good (utils/profile_providers).
    from backend.utils.profile_providers import note_private_read
    for uid in {b["meta"]["user_id"] for b in built}:
        note_private_read(db.session.get(User, uid))
    db.session.commit()
    requests_by_provider = {}
    for b in built:
        # The user the request is for: its OpenAI safety identifier.
        requests_by_provider.setdefault(b["provider"], []).append(
            dict(b["request"], user_id=b["meta"]["user_id"]))

    stopped = None
    try:
        batch_ids = batch_submit(requests_by_provider, keys, "profile")
    except soft_limit.SoftTimeLimitExceeded as e:
        # The task's soft time limit, during the submission: the batches
        # created before it are recorded below (their items are in
        # flight), the rest are not failures (no attempt, no "missing"
        # outcome) and their work is held for the next pass
        # (_hold_unsent), and then the task stops.
        stopped = e
        batch_ids = getattr(e, "submitted", None) or {}

    items_by_key = {}
    for b in built:
        key = _provider_key(b["provider"], b["request"]["api_model"],
                            b["request"].get("endpoint"))
        items_by_key.setdefault(key, []).append(b["meta"])

    # Provider keys refused for an account reason, and refused because the
    # provider's batch queue or rate limit is full (llm_batch
    # .SubmittedBatches; a plain dict from a stand-in has neither).
    account_refused = getattr(batch_ids, "account_refused", None) or set()
    queue_full = getattr(batch_ids, "queue_full", None) or set()
    now = datetime.utcnow()
    submitted = 0
    unsent = []      # items the soft limit kept from going out
    for provider_key, items in items_by_key.items():
        batch_id = batch_ids.get(provider_key)
        if not batch_id and stopped is not None:
            logger.warning(f"Batch submit for {provider_key} stopped by the "
                           f"task's soft time limit; {len(items)} item(s) "
                           f"not in flight")
            unsent += items
            continue
        if not batch_id:
            refused = provider_key in account_refused
            # A full provider queue (Peter, 2026-11-03: "as many accounts
            # in the queue as the provider allows"): the items wait for
            # the next seed or advance pass. No batch attempt (which would
            # move an unpinned user to the full-price path after
            # MAX_BATCH_ATTEMPTS), no refusal backoff, and no "missing"
            # outcome for a window set's items (which would stop a window
            # for a day after three).
            waiting = provider_key in queue_full
            if waiting and not _queue_holds_others(provider_key):
                # Nothing else of ours is queued there: the provider's
                # limit refuses this submission by itself. A failed
                # attempt, and an error event, as before the queue rule.
                waiting = False
                logger.error(
                    f"Batch submit for {provider_key} refused on the "
                    f"provider's queue limit with no other batch of ours "
                    f"queued: counted as a failed attempt")
            logger.warning(
                f"Batch submit failed for {provider_key}; "
                f"{len(items)} item(s) not in flight"
                + ("; refused for an account reason (reported), "
                   "not counted as a batch attempt" if refused else "")
                + ("; the provider's batch queue is full, they wait for "
                   "the next pass (no batch attempt counted)"
                   if waiting else ""))
            for item in items:
                u = User.query.get(item["user_id"])
                if u:
                    u.profile_batch_pending = False
                    if not (refused or waiting):
                        u.profile_batch_attempts = (
                            (u.profile_batch_attempts or 0) + 1)
            # A window set's items (#545) that never went out are recorded
            # as a failed job with outcome "missing": the set's attempt
            # history then counts the submission (three, then a day's
            # wait), so a refusal that lasts (a spend limit) does not have
            # the whole set rendered again every hour. Nothing to poll, and
            # no collected_at: it does not re-dispatch the advance at once.
            # Re-seeded next cycle: by the hourly seeder, also for an
            # account not yet activated (its cohort leaves those out).
            _hold_work(i["user_id"] for i in items
                       if i.get("kind") != "intentions")
            set_items = [dict(i, outcome="missing") for i in items
                         if i.get("kind") in SET_ITEM_KINDS]
            if set_items and not waiting:
                db.session.add(ProfileBatchJob(
                    provider_key=provider_key, batch_id="unsubmitted",
                    status="failed", items=set_items, submitted_at=now))
            db.session.commit()
            continue
        db.session.add(ProfileBatchJob(
            provider_key=provider_key, batch_id=batch_id, status="pending",
            items=items, submitted_at=now))
        # Deleted at Anthropic once the job is no longer pending (#693).
        anthropic_batch_deletion.register(
            provider_key, batch_id, ProfileBatchJob.__tablename__)
        for item in items:
            u = User.query.get(item["user_id"])
            if u:
                u.profile_batch_pending = True
                u.profile_cap_held = False
                u.profile_work_held = False
        db.session.commit()
        submitted += len(items)
        logger.info(f"Profile batch {batch_id} ({provider_key}): "
                    f"{len(items)} item(s) submitted")
    if stopped is not None:
        _hold_unsent(unsent)
        raise stopped
    return submitted


def _hold_unsent(items):
    """Items a soft time limit kept from going out: their users are not in
    flight for them (``profile_batch_pending`` stays only for a user some
    pending job carries), and their work is held for a later pass, as a
    failed submit's is but with no attempt counted, so the hourly seeder
    resumes it, also for an account outside its cohort (a pre-fill
    waiting for its owner)."""
    if not items:
        return
    carried = {item.get("user_id")
               for job in ProfileBatchJob.query.filter_by(status="pending")
               for item in job.items or []}
    for user_id in {i["user_id"] for i in items}:
        u = User.query.get(user_id)
        if u is not None and user_id not in carried:
            u.profile_batch_pending = False
    db.session.commit()
    _hold_work(i["user_id"] for i in items if i.get("kind") != "intentions")


def _still_sendable(built):
    """The requests of a slice that may still go out, each account read
    again just before the slice is sent: a request waits in the slice
    while the pass builds and collects for others, minutes in a large
    pass. Its account's writing must still be readable from the time the
    request read it (profile_windows.reading_refused: no deletion of it
    requested since, the account not deleted or on hold, AI usage not
    None), its chat model's provider must still be the request's (a
    user's model is theirs: their writing goes only to the provider they
    chose), and no row of a rendered chunk may have changed so that it
    may no longer be read (profile_windows.changed_windows: marked AI
    usage None, deleted or made private since the render; one query per
    account). The others are not sent; their work is held for a later
    pass (_hold_unsent), which builds it again under the account's rules
    as they are then."""
    from backend.tasks import profile_windows
    keep, dropped = [], []
    chunks = {}
    for b in built:
        if b.get("node_ids"):
            chunks.setdefault(b["meta"]["user_id"], []).append(b)
    changed = set()
    for user_id, reqs in chunks.items():
        flags = profile_windows.changed_windows(user_id, [
            (b["node_ids"], profile_windows._dt(b["meta"].get("rendered_at")))
            for b in reqs])
        changed.update(id(b) for b, c in zip(reqs, flags) if c)
    for b in built:
        meta = b["meta"]
        user = db.session.get(User, meta["user_id"])
        row = (profile_windows._account_now(user.id)
               if user is not None else None)
        why = profile_windows.reading_refused(user, item_read_at(meta),
                                              row=row)
        if why is None and "set" not in meta:
            now = profile_windows.provider_now(user, row=row)
            if now != b["provider"]:
                why = f"the account's provider is now {now}"
        if why is None and id(b) in changed:
            why = "a row of its chunk changed after it was rendered"
        if why is None:
            keep.append(b)
            continue
        dropped.append(b)
        logger.info(f"User {meta['user_id']}: profile step "
                    f"{meta.get('custom_id')} not sent: {why}")
    if dropped:
        _hold_unsent([b["meta"] for b in dropped])
    return keep


class _RequestSlices:
    """Built requests of one seeder or poller pass, sent in slices of
    PROFILE_BATCH_MAX_BYTES (15 MB), as a window build sends its windows
    (profile_windows._Submission): the pass holds the requests of one
    slice at a time, not those of every user it builds for.

    A request joins the slice being filled. When it would take the slice
    past the limit, the slice goes out first and the request starts the
    next one; a slice that reaches the limit goes out at once, so a
    request larger than the limit by itself goes out alone. Each slice is
    one _submit_requests call: its own batch per provider and model, its
    own ProfileBatchJob, and its own handling of a failed submission
    (users not in flight, an attempt counted unless the refusal was for
    an account reason or a full queue, the work held for the hourly
    seeder). The slices sent before a failed one stay in flight and the
    ones after it go out as usual. The one-step-per-user rule
    (_keep_first_step) spans the slices, as it spanned the one
    submission before. Just before a slice goes out, each request's
    account is read again (_still_sendable): a request whose account's
    writing may no longer be read, or whose account now has another
    provider's model, is not sent, and its work is held for a later pass.

    When a slice's submission raises (the task's soft time limit; the
    batches created before it are recorded and _submit_requests holds
    the rest of that slice), the pass sends nothing more: ``finish``
    holds what was built and not sent (_hold_unsent)."""

    def __init__(self, keys):
        from backend.tasks import profile_windows
        self.keys = keys
        self.max_bytes = int(profile_windows._setting(
            "PROFILE_BATCH_MAX_BYTES", profile_windows.DEFAULT_BATCH_MAX_BYTES))
        # The size measure a window build's slices use.
        self._bytes = profile_windows._request_bytes
        self.built, self.size = [], 0    # the slice being filled
        self.sent = 0                    # requests put in flight
        self.stopped = False             # a slice's submission raised
        self._users, self._ids = set(), set()

    def add(self, req):
        if not _keep_first_step(req, self._users, self._ids):
            return
        size = self._bytes(req["request"])
        if self.built and self.size + size > self.max_bytes:
            # The request is kept before the full slice goes out, so
            # ``finish`` holds it if that submission raises.
            full, self.built, self.size = self.built, [req], size
            self._submit(full)
        else:
            self.built.append(req)
            self.size += size
        if self.size >= self.max_bytes:
            self.send()

    def add_all(self, reqs):
        """Add ``reqs`` in order, taking each out of the caller's list as
        it is added: what a raised submission leaves there is unsent."""
        while reqs and not self.stopped:
            self.add(reqs.pop(0))

    def send(self):
        """Send the slice being filled (also an empty one: _submit_requests
        returns 0 for it, as the single submission did); returns the
        requests the pass has put in flight."""
        built, self.built, self.size = self.built, [], 0
        self._submit(built)
        return self.sent

    def _submit(self, built):
        built = _still_sendable(built)
        try:
            self.sent += _submit_requests(built, self.keys)
        except Exception:
            self.stopped = True
            raise

    def finish(self, rest=None):
        """The end of the pass: ``rest`` (built, not yet added; emptied
        here) joins the slices and the last slice goes out. After a
        slice's submission raised, nothing more goes out: the requests
        built and not sent are held for a later pass, with no attempt
        counted, as _submit_requests holds what the soft time limit kept
        from going out."""
        rest = rest if rest is not None else []
        try:
            self.add_all(rest)
            if not self.stopped:
                self.send()
        finally:
            if self.stopped:
                unsent = self.built + rest
                self.built, self.size = [], 0
                del rest[:]
                # A submission that raised for another reason than the
                # soft limit (which commits before it raises) may have
                # left the session failed.
                db.session.rollback()
                _hold_unsent([b["meta"] for b in unsent])
        return self.sent


def _notify_prefill_complete(user):
    """Email the admin when a PRE-FILLED account's INITIAL chain completes.

    Fires from the poller's chain-complete branch. Scoped to the first
    build: the chain that just ended must start at the user's oldest
    version (no profile predates its root). Later incremental/integration
    runs on the same account — and every organic account — stay silent.
    Never raises: a mail failure must not break the poll pass."""
    if not user.prefilled_handle:
        return
    try:
        tip = (UserProfile.query.filter_by(user_id=user.id)
               .order_by(UserProfile.id.desc()).first())
        if tip is None:
            return
        root, hops = tip, 0
        while root.parent_profile_id is not None and hops < 1000:
            parent = UserProfile.query.get(root.parent_profile_id)
            if parent is None:
                break
            root, hops = parent, hops + 1
        older = UserProfile.query.filter(
            UserProfile.user_id == user.id, UserProfile.id < root.id).count()
        if older:
            return  # not the first build → routine update, stay quiet
        versions = UserProfile.query.filter_by(user_id=user.id).count()
        from backend.utils.email import send_admin_prefill_complete_notification
        send_admin_prefill_complete_notification(
            user.username, user.prefilled_handle, versions,
            tip.source_tokens_used or 0, bool(user.approved))
    except Exception:
        logger.exception(f"User {user.id}: pre-fill-complete notification failed")


POLICY_BLOCK_NOTE = ("Stopped: the provider's content-policy filter "
                     "blocked the profile {kind} ({code}); runs again "
                     "only after Build profile with the override")


def _drop_read_before_deletion(user, item, result):
    """A collected item that read content the user deleted after it went
    out ("Delete all my content", #590), or that read during a deletion
    restored since, or whose account is being deleted: nothing is saved
    from it (hidden_rows.corpus_changed). A result the provider returned was
    billed (a cancel can land after the request ran), so its cost row is
    written on the user, as for any other call (Peter, 2026-10-22: such
    results are dropped, "but their cost is logged"). The profile flags
    are cleared as after a finished step, so the build of what the user
    writes from now on is not held behind it."""
    kind = item.get("kind")
    if result is not None:
        if kind == "intentions":
            from backend.tasks import intentions as intentions_mod
            intentions_mod._add_cost_log(
                user, item.get("model_id") or intentions_mod.PINNED_MODEL_ID,
                result.get("input_tokens", 0) or 0,
                result.get("output_tokens", 0) or 0, batch=True)
        else:
            _exports._add_profile_cost_log(
                user, item.get("model_id") or _model_for(user),
                _response_from_result(result), batch=True)
    if kind != "intentions":
        user.profile_batch_pending = False
    db.session.commit()
    logger.info(f"Batch result {item.get('custom_id')} ({kind}) for user "
                f"{user.id} dropped: it read content deleted after it went "
                f"out{'; cost logged' if result is not None else ''}")


def _stop_for_policy_block(user, item, code):
    """A profile step the provider's content-policy filter blocked: final
    (Peter, 2026-11-04). Not a batch attempt (attempts lead to the
    synchronous path, which would send it again); the block's cost row
    stops the job for this user (refusal_backoff.policy_block_for) and
    the admin Profile column says why."""
    user.profile_batch_pending = False
    user.profile_seed_error = POLICY_BLOCK_NOTE.format(
        kind=item.get("kind") or "step", code=code)[:255]
    db.session.commit()
    refusal_backoff.record_policy_block(
        user.id, "profile_batch", item.get("model_id"), code,
        f"profile batch {item.get('kind') or 'step'}")
    if item.get("kind") == "chunk" and item.get("source_data_cutoff"):
        # The chunk's writing is remembered as a blocked range: a later
        # build (after the admin's override, on the window path) skips it
        # (profile_windows.cut_around_blocked).
        from backend.tasks import profile_windows
        start, end = profile_windows.blocked_range_of(item)
        if not item.get("earliest") and item.get("prev_profile_id"):
            prev = db.session.get(UserProfile, item["prev_profile_id"])
            start = prev.source_data_cutoff if prev is not None else None
        profile_windows.record_blocked_range(
            user.id, start, end, code, item.get("model_id"))


def _fail_job(job, reason):
    # A window set's items (#545) become "missing" outcomes, which bound
    # their own retries; the set's advance then submits them again.
    set_items = [i for i in job.items or []
                 if i.get("kind") in SET_ITEM_KINDS]
    advance_users = set()
    if set_items:
        from backend.tasks import profile_windows
        try:
            advance_users = profile_windows.collect(job, set_items, {})
        except Exception as e:
            # The job is given up all the same: left pending it would be
            # failed again on every pass.
            soft_limit.reraise(e)
            db.session.rollback()
            logger.error(f"Profile batch {job.batch_id}: recording its "
                         f"window items failed: {describe_exception(e)}")
    job.status = "failed"
    job.collected_at = datetime.utcnow()
    for item in job.items:
        if item.get("kind") in SET_ITEM_KINDS:
            continue
        u = User.query.get(item["user_id"])
        if u:
            u.profile_batch_pending = False
            u.profile_batch_attempts = (u.profile_batch_attempts or 0) + 1
            if item.get("kind") != "intentions":
                u.profile_work_held = True   # re-seeded next cycle
    db.session.commit()
    logger.warning(f"Profile batch {job.batch_id} failed ({reason})")
    _advance_users(advance_users)


def _advance_users(user_ids):
    if not user_ids:
        return
    from backend.tasks import profile_windows
    for user_id in user_ids:
        try:
            profile_windows.dispatch_advance(User.query.get(user_id))
        except Exception as e:
            logger.error(f"Dispatching the profile window advance for user "
                         f"{user_id} failed: {type(e).__name__}")


def _queue_of(provider_key):
    """The provider queue a batch waits in: "anthropic", or the OpenAI
    model (its enqueued-token limit is per model, whatever the endpoint)."""
    key = provider_key or ""
    return key[:-len(":responses")] if key.endswith(":responses") else key


def _queue_holds_others(provider_key, exclude_job_id=None):
    """Whether another profile batch of ours is pending in the same
    provider queue. A queue-full refusal is waited out only then: with
    nothing else of ours queued, the batch is larger than the limit by
    itself (an OpenAI batch over the model's enqueued-token limit), and
    waiting would never end, so it counts as a failed attempt and shows,
    as before the queue-full rule (review of #596)."""
    queue = _queue_of(provider_key)
    return any(j.id != exclude_job_id and _queue_of(j.provider_key) == queue
               for j in ProfileBatchJob.query.filter_by(status="pending"))


def _clear_stuck_pending():
    """Clear profile_batch_pending for users no pending job carries and no
    live task holds (audit R7): a worker killed between a job's collection
    and the next step's submission left the flag set with nothing in
    flight, which the seeder, the admin "Build profile" button and the
    progress label all took for a step in flight, for good."""
    carried = {item.get("user_id")
               for job in ProfileBatchJob.query.filter_by(status="pending").all()
               for item in job.items or []}
    cleared = 0
    for u in User.query.filter(User.profile_batch_pending.is_(True)).all():
        if u.id in carried:
            continue
        if u.profile_generation_task_id and not _exports._is_task_stale(u):
            continue
        u.profile_batch_pending = False
        u.profile_generation_task_id = None
        u.profile_generation_task_dispatched_at = None
        cleared += 1
        logger.warning(f"User {u.id}: cleared a stuck profile_batch_pending "
                       f"(no pending job carries the user)")
    if cleared:
        db.session.commit()
    return cleared


# ── scheduled tasks ───────────────────────────────────────────────────

@celery.task
def seed_profile_batches():
    """Hourly: submit one cohort batch of current-step requests for
    batch-selected, eligible users not already in flight."""
    with flask_app.app_context():
        with batch_pipeline_lock() as ok:
            if ok:
                _seed_profile_batches()


def _seed_profile_batches(users=None, ignore_backoff=False,
                          after_import=False):
    """Impl — runs inside an active app context (testable directly).
    ``users`` restricts the cohort (immediate seed for one user); the
    default is every profile-eligible user. ``ignore_backoff`` is for an
    import's seed and a confirmed admin override only (see _should_seed).

    The hourly pass and an import's deferred seed (``after_import``) build
    nothing for a user whose imports are still settling (#598,
    import_settling); an immediate seed the admin sends (Build profile,
    pre-fill) does not wait for them.

    The requests go out in slices of PROFILE_BATCH_MAX_BYTES
    (_RequestSlices), as a window build's do (profile_windows._Submission):
    a slice is submitted as soon as the next request would take it past
    that size, so the pass holds the prompts of one slice at a time, not
    those of every user it builds for. A pass below that size submits
    once, at its end."""
    from backend.tasks import profile_windows
    from backend.utils.spend import refresh_spend_carry, user_is_capped
    config = current_app.config
    if config.get("PROFILE_UPDATES_PAUSED"):
        logger.info("PROFILE_UPDATES_PAUSED — skipping batch seeder")
        return 0
    keys = apply_batch_key_override(
        get_api_keys_for_usage(config, 'chat'), config)
    slices = _RequestSlices(keys)
    # The hourly pass and an import's seed wait for the imports to stop.
    wait_for_imports = users is None or after_import
    if users is None:
        _clear_stuck_pending()
        users = User.profile_eligible_query().all()
        # Plus the builds the spend cap held back, which resume once it
        # lifts: a pre-filled account not yet activated is outside the
        # eligible cohort, and its build started from an immediate seed.
        users += _cap_held_users({u.id for u in users})
        # Plus the profile work waiting for a later pass (a full queue, a
        # refusal backoff, a stop), by the same rule (Peter, 2026-11-03).
        users += _work_held_users({u.id for u in users})
    for user in users:
        if user.profile_batch_pending:
            continue
        # The immediate seed passes users in directly: one whose account
        # is being deleted (#269) gets nothing built. A waiting "Delete
        # all my content" does not hold the account: its build reads
        # only what the user wrote since (#590).
        if account_on_hold(user.id):
            continue
        # profile_eligible_query already excludes opted-out accounts, but
        # the immediate seed (admin Build profile, pre-fill, import
        # hand-off) passes users in directly (#346).
        if not account_allows_ai(user):
            continue
        if not use_batch_for_user(user, config):
            continue
        if ((user.profile_batch_attempts or 0) >= MAX_BATCH_ATTEMPTS
                and not user.profile_force_batch):
            continue  # exhausted → synchronous last-resort handles it
        # (force-batch users keep retrying here every cycle instead:
        # they must never fall back to the full-price sync path)
        # An import's build waits until the imports stop (#598).
        imports_done = False
        if wait_for_imports:
            if import_settling(user):
                continue
            imports_done = user.profile_import_quiet_from is not None
        # The per-user monthly spend cap, checked as the synchronous task
        # checks it on entry. The builder below settles it too. At a new
        # month the carry is rolled first (#594): a build held at the cap
        # stays held while last month's overflow still fills the limit.
        refresh_spend_carry(user, config)
        if user_is_capped(user):
            _hold_for_cap(user)
            continue
        if imports_done:
            # The imports are quiet: the mark goes, and the gates below
            # decide with the import's override of the refusal backoff, as
            # an import's seed always had (voice review, 2026-10-01). The
            # deferred seed carries it too, but finds nothing to do when an
            # entry written after the import extended the wait.
            user.profile_import_quiet_from = None
            db.session.commit()
        if not _should_seed(user,
                            ignore_backoff=ignore_backoff or imports_done):
            _release_cap_hold(user)   # nothing (left) to resume
            _release_work_hold(user)
            continue
        try:
            # A build that plans into two or more chunks, or the next step
            # of a window set, goes to the window pipeline (#545); its
            # advance task renders outside this pass's lock.
            if profile_windows.wants_window_build(user):
                profile_windows.dispatch_advance(
                    user, wait_for_imports=wait_for_imports)
                continue
            # An integration retry builds only the integration, never a
            # chunk over organic growth since the chain's last render.
            req = _build_next_profile_request(
                user, allow_chunk=not _exports.integration_due(
                    user, _exports.profile_update_base(user.id)))
        except Exception as e:
            # The task's soft time limit (a token count lets it through,
            # utils/soft_limit) is not this user's build failure: the
            # pass stops.
            soft_limit.reraise(e)
            # Recorded on the row (admin Profile column) and logged at
            # ERROR so Sentry sees it: a build failure never reaches the
            # provider, so nothing else counts or reports it.
            db.session.rollback()  # the builder may have left the session failed
            user.profile_seed_error = f"{type(e).__name__}: {e}"[:255]
            db.session.commit()
            logger.error(
                f"Build batch request failed for user {user.id}: {e}")
            continue
        if user.profile_seed_error:
            user.profile_seed_error = None
            db.session.commit()
        if req:
            slices.add(req)   # a submitted step releases the hold
        elif user_is_capped(user):
            _hold_for_cap(user)   # the builder's own check blocked them
        else:
            _release_cap_hold(user)
            _release_work_hold(user)
    return slices.finish()


@celery.task(bind=True, max_retries=20, default_retry_delay=30)
def seed_profile_batch_for_user(self, user_id, ignore_backoff=False,
                                after_import=False):
    """Immediate seed for one user (admin pre-fill): same gates as the
    hourly seeder, without waiting for it. Returns the number actually
    put in flight (0 when the provider rejected the submit).

    Retries (every 30s, up to ~10 min) when the pipeline lock is held —
    the 60s poller and back-to-back pre-fills contend for it. It used to
    give up silently "for the hourly seeder", but that seeder skips
    unapproved accounts, so a pre-filled Inactive user whose immediate
    seed lost the lock never got a profile at all (2026-08-28, four
    accounts).

    ignore_backoff: the seed an import dispatches, or the admin "Build
    profile" button after the admin confirmed the override, skips the
    refusal backoff (_should_seed). Everything else respects it.

    after_import: the seed an import schedules (seed_after_import), which
    waits for the imports to stop like the hourly pass (#598)."""
    with flask_app.app_context():
        n = _seed_profile_batch_for_user_impl(user_id, ignore_backoff,
                                              after_import)
        if n is None:
            logger.info(f"User {user_id}: immediate seed deferred (pass in "
                        f"progress); retry {self.request.retries + 1}")
            raise self.retry()
        return n


def _seed_profile_batch_for_user_impl(user_id, ignore_backoff=False,
                                      after_import=False):
    """Impl — runs inside an active app context. None = lock held (caller
    retries); otherwise the number of requests put in flight."""
    user = User.query.get(user_id)
    if not user:
        return 0
    with batch_pipeline_lock() as ok:
        if not ok:
            return None
        n = _seed_profile_batches(users=[user], ignore_backoff=ignore_backoff,
                                  after_import=after_import)
    logger.info(f"User {user_id}: immediate batch seed → {n} request(s)")
    return n


@celery.task
def poll_profile_batches():
    """~Every 60s: collect finished batches, advance each user's chain, and
    submit the cohort's next step."""
    with flask_app.app_context():
        with batch_pipeline_lock() as ok:
            if ok:
                _poll_profile_batches()


def _poll_profile_batches():
    """Impl — runs inside an active app context (testable directly).

    The next steps go out in slices of PROFILE_BATCH_MAX_BYTES
    (_RequestSlices), as the seeder's requests do: a job's next steps
    join the slices once the job is handled (collected, failed or left
    pending, and committed), and a slice goes out as soon as the next
    step would take it past that size. So the pass holds one slice and
    the next steps of the job being handled, not those of every job it
    collects. A slice is never sent while a job is being handled: the
    job's row is still pending then, and _submit_requests reads the
    pending jobs (_queue_holds_others, _hold_unsent). Whatever ends the
    pass, what is built goes out at its end, as before; after a slice's
    submission raised (the soft time limit), nothing more goes out, the
    rest is held for a later pass, and the jobs not reached wait for the
    next poll."""
    from backend.utils import user_purge
    from backend.utils.spend import user_is_capped
    config = current_app.config
    keys = apply_batch_key_override(
        get_api_keys_for_usage(config, 'chat'), config)
    slices = _RequestSlices(keys)
    next_built = []   # the next steps of the job being handled
    jobs = ProfileBatchJob.query.filter_by(status="pending").all()
    now = datetime.utcnow()
    live = [j for j in jobs if now - j.submitted_at <= BATCH_STALE_AFTER]
    # Every pending job's status from the providers' list endpoints, many
    # per call (Peter, 2026-11-03: "I just don't want to spam them with
    # querying for results thousands of times per minute"); a job the
    # listing does not show is polled on its own, as before.
    listed = list_batches(
        [(j.provider_key, j.batch_id) for j in live], keys,
        oldest=min((j.submitted_at for j in live), default=None)) \
        if live else {}
    try:
        for job in jobs:
            # The job before this one is handled: its next steps join the
            # slices, and a full slice goes out.
            slices.add_all(next_built)
            try:
                if datetime.utcnow() - job.submitted_at > BATCH_STALE_AFTER:
                    _fail_job(job, "stale")
                    # Given up: nothing reads the batch again, so it is cancelled
                    # if it still runs and its files go (#667).
                    if (job.provider_key or "").startswith("openai:"):
                        drop_openai_batch(keys.get("openai"), job.batch_id)
                    continue
                batch = listed.get(job.batch_id)
                # A batch Loore asked to cancel ends with requests that
                # never ran: expected, so not logged as an error.
                ours = ({"cancelled": {job.batch_id}}
                        if user_purge.cancel_requested(job) else {})
                try:
                    if batch is None:
                        results, still_pending, _ = batch_check_and_collect(
                            {job.provider_key: job.batch_id}, keys, **ours)
                    elif not batch_ended(job.provider_key, batch):
                        continue  # not ended yet, and no call made for it
                    else:
                        results, still_pending, _ = batch_check_and_collect(
                            {job.provider_key: job.batch_id}, keys,
                            known={job.batch_id: batch}, **ours)
                except Exception as e:
                    logger.warning(f"Poll failed for batch {job.batch_id}: {e}")
                    # Unreadable, not merely unfinished: the age check above
                    # fails it once it is older than BATCH_STALE_AFTER.
                    continue
                if job.provider_key in still_pending:
                    continue  # not ended yet
                # The batch failed only because the provider's queue was full
                # (OpenAI's enqueued-token limit): its items wait for the next
                # pass, with no attempt counted (Peter, 2026-11-03).
                queue_full = job.provider_key in (
                    getattr(results, "queue_full", None) or ())
                if queue_full and not _queue_holds_others(job.provider_key, job.id):
                    # Nothing else of ours is queued for that model: the batch is
                    # over the enqueued-token limit by itself and would fail on
                    # every pass. Its items fail as before the queue rule (an
                    # attempt counted; a window stops after three), and it shows.
                    queue_full = False
                    logger.error(
                        f"Profile batch {job.batch_id} ({job.provider_key}) failed "
                        f"on the enqueued-token limit with no other batch of ours "
                        f"queued: the batch is larger than the limit; its items "
                        f"count as failed")
                # An admin "Cancel batch" may have landed while the provider call
                # above was in flight: re-read the row, and never collect (or
                # overflow-resubmit) a job that is no longer pending. Nothing
                # reads its ended batch again, so its files go (#667).
                db.session.refresh(job)
                if job.status != "pending":
                    anthropic_batch_deletion.delete_collected_batches(
                        results, keys, ProfileBatchJob.__tablename__)
                    continue

                set_items = []
                dropped_set_ids = set()
                blocked = blocked_items(results)
                for item in job.items:
                    user = User.query.get(item["user_id"])
                    if not user:
                        continue
                    if corpus_changed(user.id, item_read_at(item)):
                        # The request read content the user then deleted ("Delete
                        # all my content", #590), or read during a deletion she
                        # has restored since (the restored profile is the one in
                        # use), or the account is being deleted: nothing is saved
                        # from it, and a billed result gets its cost row (Peter,
                        # 2026-10-22).
                        _drop_read_before_deletion(user, item,
                                                   results.get(item["custom_id"]))
                        if item.get("kind") in SET_ITEM_KINDS:
                            dropped_set_ids.add(item["custom_id"])
                        continue
                    if item.get("kind") in SET_ITEM_KINDS:
                        # A window set's item (#545): collected below, together.
                        set_items.append(item)
                        continue
                    result = results.get(item["custom_id"])
                    if item.get("kind") == "intentions":
                        # Admin "Infer intentions" rides the same job table/poller
                        # but never touches the profile pending/attempt flags.
                        from backend.tasks import intentions as intentions_mod
                        try:
                            if item["custom_id"] in blocked:
                                # A content-policy block is final: no resubmit.
                                intentions_mod.mark_intentions_item_gave_up(item, job)
                                # The model the item ran on (#585); an item
                                # from before carries none.
                                refusal_backoff.report_policy_block(
                                    user.id, blocked[item["custom_id"]],
                                    item.get("model_id")
                                    or intentions_mod.PINNED_MODEL_ID,
                                    "intentions batch")
                            elif result is None:
                                intentions_mod.handle_failed_intentions_item(user, item, job, keys)
                            else:
                                intentions_mod.apply_intentions_item(
                                    user, item, result,
                                    read_at=item_read_at(item))
                        except EmptyTruncatedOutputError as e:
                            # Refused (cut off before any text, #368): the cost row
                            # is written and nothing saved. Shown as "failed" in the
                            # admin column, not as the older version "complete".
                            db.session.rollback()
                            intentions_mod.mark_intentions_item_gave_up(item, job)
                            logger.warning(f"Intentions result refused for user "
                                           f"{user.id}: {e}")
                        except Exception as e:
                            logger.error(f"Apply intentions result failed for user "
                                         f"{user.id}: {e}", exc_info=True)
                            if result is not None:
                                # A paid result that was not saved: shown as
                                # failed, and its batch is kept while the provider
                                # keeps results, for `backfill_intentions.py
                                # --collect <batch id>` (#693 review).
                                db.session.rollback()
                                intentions_mod.mark_intentions_item_unsaved(
                                    item, job)
                        continue
                    if item["custom_id"] in blocked:
                        _stop_for_policy_block(user, item, blocked[item["custom_id"]])
                        continue
                    if result is None and queue_full:
                        # Nothing ran: the next seed pass builds the step again
                        # (the hold brings in an account not yet activated). No
                        # batch attempt, so no full-price fallback.
                        user.profile_batch_pending = False
                        user.profile_work_held = True
                        db.session.commit()
                        continue
                    if result is None:
                        if item["custom_id"] in getattr(
                                results, "transient_failures", ()) or item.get(
                                user_purge.CANCEL_MARK):
                            # (Also a step Loore cancelled before it ran.)
                            # The provider was down or overloaded, or the account
                            # could not pay: not billed, and nothing wrong with
                            # the request. Not an attempt, as an account-refused
                            # submit is not (#406): an outage spanning three
                            # hourly seeds would otherwise move the user to the
                            # full-price path for good. The seeder resends it;
                            # the hold brings in an account not yet activated.
                            user.profile_batch_pending = False
                            user.profile_work_held = True
                            db.session.commit()
                            logger.warning(
                                f"Batch item failed for user {user.id} "
                                f"({item['custom_id']}) for a provider or account "
                                f"reason; not counted as an attempt")
                            continue
                        user.profile_batch_attempts = (
                            user.profile_batch_attempts or 0) + 1
                        user.profile_batch_pending = False
                        user.profile_work_held = True   # re-seeded next cycle
                        db.session.commit()
                        logger.warning(
                            f"Batch item failed for user {user.id} "
                            f"({item['custom_id']}); attempt "
                            f"{user.profile_batch_attempts}")
                        continue
                    try:
                        nxt = _apply_result(user, item, result, job.submitted_at)
                    except ReadBeforeDeletion:
                        # Deleted between the check above and the save (#590): the
                        # cost row is written, nothing saved, no attempt counted.
                        user.profile_batch_pending = False
                        db.session.commit()
                        continue
                    except Exception as e:
                        logger.error(
                            f"Apply batch result failed for user {user.id}: {e}",
                            exc_info=True)
                        # Counts as a failed attempt like a provider-side error:
                        # the step produced nothing, retries stay bounded, and
                        # the progress endpoint reports the chain as failed.
                        # Re-seeded after the refusal backoff, also for an account
                        # not yet activated.
                        user.profile_batch_attempts = (
                            user.profile_batch_attempts or 0) + 1
                        user.profile_batch_pending = False
                        user.profile_work_held = True
                        db.session.commit()
                        continue
                    if nxt:
                        # Stays pending; submitted once this job is handled.
                        next_built.append(nxt)
                    else:
                        user.profile_batch_pending = False
                        if (item.get("kind") in ("chunk", "merge")
                                and user_is_capped(user)):
                            # Stopped by the spend cap, not finished: no
                            # "pre-fill complete" email for a chain that resumes
                            # when the cap lifts (the hold marks it for the
                            # hourly seeder, also for a not-yet-activated account).
                            # A rebuild's merge step (#183) goes on to the next
                            # step as a chunk does.
                            user.profile_cap_held = True
                            logger.warning(f"User {user.id}: profile chain stopped "
                                           f"at the spend cap after this step")
                        else:
                            _notify_prefill_complete(user)
                    db.session.commit()

                advance_users = set()
                if set_items:
                    from backend.tasks import profile_windows
                    advance_users = profile_windows.collect(
                        job, set_items, results, queue_full=queue_full)
                if dropped_set_ids:
                    # The window pipeline's attempt history reads the outcomes.
                    job.items = [dict(i, outcome="dropped")
                                 if i.get("custom_id") in dropped_set_ids else i
                                 for i in job.items or []]
                if queue_full:
                    logger.warning(
                        f"Profile batch {job.batch_id} ({job.provider_key}) failed "
                        f"on the provider's full queue: {len(job.items or [])} "
                        f"item(s) wait for the next pass, no attempt counted")
                job.status = "failed" if queue_full else "collected"
                job.collected_at = datetime.utcnow()
                db.session.commit()
                if anthropic_batch_deletion.holds_unsaved_result(job.items):
                    # A result a save failed on stays at the provider for a
                    # --collect; the sweep deletes the batch once the provider no
                    # longer keeps results.
                    logger.warning(f"Profile batch {job.batch_id} kept at the "
                                   f"provider: it holds a result that was not "
                                   f"saved")
                else:
                    # Saved: the batch's files at OpenAI (#667) and the batch at
                    # Anthropic (#693) can go.
                    anthropic_batch_deletion.delete_collected_batches(
                        results, keys, ProfileBatchJob.__tablename__)
                if queue_full and set_items:
                    # Nothing of these window sets is in flight any more (unless a
                    # user has another job pending): clear the flag as the chained
                    # branch does, so "Build profile" and an import's seed are not
                    # held, and the hourly R7 clean-up has nothing to report.
                    from backend.tasks import profile_windows
                    for user_id in {i["user_id"] for i in set_items}:
                        u = User.query.get(user_id)
                        if u is not None:
                            u.profile_batch_pending = bool(
                                profile_windows.inflight_items(user_id))
                            u.profile_work_held = True
                    db.session.commit()
                _advance_users(advance_users)
            except Exception as e:
                # One job's handling (one account's rows, an answer that
                # does not parse) must not stop the pass for every job
                # after it, nor the chained steps of the jobs before it.
                # A key-service outage ends the pass as before: every
                # later job would wait out the same retries.
                soft_limit.reraise(e)
                db.session.rollback()
                if key_service_unavailable(e):
                    raise
                logger.error(f"Profile batch {job.batch_id}: handling it "
                             f"failed: {describe_exception(e)}")
    finally:
        slices.finish(next_built)
