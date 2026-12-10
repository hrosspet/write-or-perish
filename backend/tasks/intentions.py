"""Admin "Infer intentions": generate the intentions artifact for a
pre-filled account from its PUBLIC tweets, via the Batch API (~50%
cheaper), using the public fork of the tested intentions_detection prompt.

Mirrors the --batch mode of backend/scripts/backfill_intentions.py. A batch
can't retry-shrink mid-flight, so sizing happens BEFORE submit, against the
provider's count: Anthropic's count_tokens endpoint is free, unbilled and
exact (on OpenAI it is a tiktoken estimate, LLMProvider.count_tokens), so
the built prompt is counted first and — when it exceeds the
context window — the export budget is shrunk by the real ratio (newest
kept, oldest cut) and rebuilt until it fits. No billed sync probe, no
"probe unexpectedly fit and got saved at full price" branch, no batch
round-trip burned on an overflow rejection. If the batch item still
overflows anyway (count drift), it is resubmitted once, calibrated from
the reported count — kept as a backstop.

Two ways to run (admin picks per click):
  * batch (default, ~50% cheaper, <=24h SLA) — sized, submitted, persisted,
    collected by the poller, as described below.
  * sync ("run now") — the same count-based sizing, then one synchronous
    completion at full price, saved before the task returns. For the case
    where the admin is mid-conversation with a fresh signup and wants the
    account ready in minutes, not hours. A pending batch for the same
    user can be CANCELLED (provider-side + job row marked "cancelled") and
    replaced by a sync run in one click.

Model: the user's own (model_for_user), the one their profile, digest and
recent-context jobs run on (default_model_for: their saved model while it
is offered for chat, else LLM_NAME), and priced at its provider's rates.
It was pinned to Opus 4.8 for every user, which moved OpenAI users to
Anthropic: a user's provider is never switched, not even as a fallback
(Peter, 2026-10-02). A run that would go to another provider than the
user's saved model's is refused instead. The whole archive is still read
in one call, so on OpenAI a large one crosses the 272k long-context price
tier (token_limits).

The submitted batch is PERSISTED as a ProfileBatchJob row whose item is
tagged kind="intentions", and collected by the same beat-driven
poll_profile_batches pass that drives profile chunks — so a worker restart
or deploy mid-flight loses nothing (the poller picks the batch up on the
next tick). Saving writes a NEW version of the "intentions" UserArtifact
plus an APICostLog row (request_type="intentions_infer").

The user's edit wins (#412): a run never replaces a version the user or a
conversation wrote (utils/intentions_versions), unless the admin confirmed
replacing that exact version in the dialog. The confirmation
(``confirmed``: the version's id and the digest of its stored text) is
checked when the run starts and again when its result is saved: a version
the user saves while a run is out, or an in-place edit of the confirmed
one, stays current, and the run's result is dropped (its billed cost is
logged).
"""
from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app

logger = get_task_logger(__name__)

# What a batch item without a "model_id" ran on: every run submitted while
# the model was pinned, before it followed the user's.
PINNED_MODEL_ID = "claude-opus-4.8"
PROMPT_FILE = "intentions_detection_public.txt"
KIND = "intentions"
# count -> shrink -> rebuild rounds before giving up. The shrink scales by
# the provider-reported ratio, so round 2 already lands under the limit;
# more rounds only run if the re-render measures unexpectedly hot.
MAX_SIZING_ROUNDS = 4


def model_for_user(user):
    """The model the user's intentions run on: the one their other
    background work runs on (default_model_for). Raises RuntimeError
    rather than return a model of another provider than the user's saved
    model's, which default_model_for can do when it falls back to
    LLM_NAME (a saved model no longer offered for chat, with no
    replacement on its own provider). Shared with
    backend/scripts/backfill_intentions.py."""
    from flask import current_app
    from backend.utils.llm_nodes import default_model_for
    supported = current_app.config["SUPPORTED_MODELS"]
    model_id = default_model_for(user)
    saved = getattr(user, "preferred_model", None)
    saved_provider = (supported.get(saved) or {}).get("provider")
    provider = (supported.get(model_id) or {}).get("provider")
    if saved_provider and provider != saved_provider:
        raise RuntimeError(
            f"user {user.id}: their saved model {saved} is no longer "
            f"offered, and their intentions don't run on another "
            f"provider's model ({model_id}).")
    return model_id


def token_limits(model_id):
    """(input limit, output cap) for one intentions call on *model_id*.

    The output cap leaves room for thinking and the answer, as in the
    other background jobs (DEFAULT_MAX_OUTPUT_TOKENS within the model's
    own cap): Opus 5.5 always thinks and OpenAI counts reasoning against
    the cap, so a lower one can end a run before any text (#366).

    The input is the context window minus that cap, under the provider's
    input ceiling (max_input_tokens). It is not held under a long-context
    price tier the way the profile's chunks are (#259): intentions read
    the whole archive in one call, so that cap would read less of it."""
    from flask import current_app
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS, model_input_cap
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    out = min(cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
              DEFAULT_MAX_OUTPUT_TOKENS)
    return model_input_cap(cfg, out, price_tier=False), out


def _template_and_params():
    import os
    from backend.utils.placeholders import (
        USER_EXPORT_PATTERN, parse_placeholder_params, parse_max_export_tokens)
    # Relative to the backend package, not current_app.root_path — test
    # apps have a different root.
    prompts_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")
    with open(os.path.join(prompts_dir, PROMPT_FILE), encoding="utf-8") as f:
        template = f.read()
    m = USER_EXPORT_PATTERN.search(template)
    if not m:
        raise RuntimeError(f"{PROMPT_FILE} has no {{user_export}} placeholder")
    params = parse_placeholder_params(m.group(1) or "")
    return (template, parse_max_export_tokens(params.get("max_export_tokens")),
            params.get("keep") == "oldest")


def _build_messages(user, template, budget, chronological):
    """(messages, export text, estimated tokens, read) or None, where
    ``read`` is (the ids of every entry the export put into its text,
    quoted ones included; when it began rendering), in memory only, for
    the check before each send (``_unchanged``)."""
    from datetime import datetime
    from backend.routes.export_data import build_user_export_content
    from backend.tasks.profile_windows import rows_read
    from backend.utils.placeholders import USER_EXPORT_PATTERN
    from backend.utils.tokens import approximate_token_count
    rendered_at = datetime.utcnow()
    # The user's writing only: no system prompt, profile or todo list
    # (#550), the same as a profile build reads.
    result = build_user_export_content(
        user, max_tokens=budget, filter_ai_usage=True,
        chronological_order=chronological, include_strategy="engaged_threads",
        omit_artifacts=True, return_metadata=True)
    export = result["content"] if result else None
    if not export:
        return None
    prompt = USER_EXPORT_PATTERN.sub(lambda _m: export, template, count=1)
    messages = [{"role": "user", "content": [{"type": "text", "text": prompt}]}]
    return (messages, export, approximate_token_count(export),
            (rows_read(result), rendered_at))


# How many times a run renders the archive again because an entry in it
# changed after the render (``_unchanged``); past it the run stops with
# nothing sent. Introduced heuristic, as exports.CHUNK_RERENDERS.
ENTRY_RERENDERS = 2


def _unchanged(user, built, rebuild):
    """``built`` (``_build_messages``) when no entry its export put into
    its text changed since the render so that it may no longer be read
    (profile_windows.changed_windows: marked AI usage None, deleted or
    made private since, quoted entries included); else the archive
    rendered again by ``rebuild()``, at most ENTRY_RERENDERS times, then
    RuntimeError (nothing sent). Called before each token count, each
    submit and each synchronous call."""
    from backend.extensions import db
    from backend.tasks.profile_windows import changed_windows
    rerenders = 0
    while built is not None and changed_windows(user.id, [built[3]])[0]:
        if rerenders == ENTRY_RERENDERS:
            raise RuntimeError(
                f"user {user.id}: entries of the archive kept changing "
                f"while it was read. Nothing was sent.")
        rerenders += 1
        logger.info("intentions user %s: an entry changed after the "
                    "archive was rendered; rendering it again", user.id)
        # The commit expires what the session loaded, so the render reads
        # the entries as they are now (a quoted entry is loaded by id).
        db.session.commit()
        built = rebuild()
    return built


def _add_cost_log(user, model_id, input_tokens, output_tokens, batch,
                  refused=False, kept=False):
    from backend.extensions import db
    from backend.models import APICostLog
    from backend.utils.cost import calculate_llm_cost_microdollars
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    from backend.utils.refusal_backoff import REFUSED_REF
    cost = calculate_llm_cost_microdollars(
        model_id, input_tokens, output_tokens, batch=batch)
    db.session.add(APICostLog(
        user_id=user.id, model_id=model_id, request_type="intentions_infer",
        # A refused run's row is what the admin column reads as "failed",
        # a run dropped for the user's version as "kept"
        # (routes/admin._intentions_status_map), for batch and sync runs.
        request_ref=(REFUSED_REF if refused
                     else KEPT_USER_EDIT_REF if kept else None),
        input_tokens=input_tokens, output_tokens=output_tokens,
        cost_microdollars=cost))
    return cost


def _refuse_empty_truncated(user, model_id, response, batch):
    """Cut off at the output limit before any text (#368): write the cost
    row, save no artifact version (the previous one stays current) and
    raise EmptyTruncatedOutputError."""
    from backend.extensions import db
    from backend.llm_providers import (
        is_empty_truncated, is_refused, EmptyTruncatedOutputError)
    # A model refusal (#470), empty or partial, is refused like an empty
    # cut-off output: nothing saved, the previous version stays.
    refused = is_refused(response)
    if not (refused or is_empty_truncated(response)):
        return
    out_t = response.get("output_tokens", 0)
    _add_cost_log(user, model_id, response.get("input_tokens", 0), out_t,
                  batch, refused=True)
    db.session.commit()
    logger.warning("intentions user %s: %s (model %s, output_tokens=%s); "
                   "nothing saved", user.id,
                   "refused by the model" if refused
                   else "output cut off before any text",
                   model_id, out_t)
    raise EmptyTruncatedOutputError(
        f"intentions for user {user.id}", model_id, out_t, refused=refused)


def _save(user, model_id, content, input_tokens, output_tokens, total_tokens,
          batch, confirmed=None, read_at=None):
    from backend.extensions import db
    from backend.models import UserArtifact
    from backend.utils.hidden_rows import corpus_changed
    from backend.utils.intentions_versions import may_replace
    if corpus_changed(user.id, read_at):
        # "Delete all my content" hid the writing these intentions were
        # read from (#590): the cost is logged, nothing saved.
        cost = _add_cost_log(user, model_id, input_tokens, output_tokens,
                             batch)
        db.session.commit()
        return {"version": None, "cost_usd": round(cost / 1e6, 4),
                "llm_tokens": total_tokens, "batch": batch, "model_id": model_id,
                "on_hold": True}
    if not may_replace(user.id, confirmed):
        # The user's edit wins (#412): the user or a conversation saved a
        # version, or edited the confirmed one in place, that the admin
        # did not confirm replacing, here while the run was out. The cost
        # is logged, nothing saved.
        cost = _add_cost_log(user, model_id, input_tokens, output_tokens,
                             batch, kept=True)
        db.session.commit()
        logger.warning("intentions user %s: the user's version is current; "
                       "result not saved", user.id)
        return {"version": None, "cost_usd": round(cost / 1e6, 4),
                "llm_tokens": total_tokens, "batch": batch, "model_id": model_id,
                "kept_user_edit": True}
    cost = _add_cost_log(user, model_id, input_tokens, output_tokens, batch)
    artifact = UserArtifact(
        user_id=user.id, kind=KIND,
        title=UserArtifact.DEFAULT_KINDS.get(KIND, "Intentions"),
        generated_by=model_id, tokens_used=total_tokens,
        ai_usage=user.default_ai_usage)
    artifact.set_content(content)
    db.session.add(artifact)
    db.session.commit()
    version = UserArtifact.version_count(user.id, KIND)
    return {"version": version, "cost_usd": round(cost / 1e6, 4),
            "llm_tokens": total_tokens, "batch": batch, "model_id": model_id}


def _stop_if_refused(user, read_at, model_id):
    """Raise RuntimeError when the run may no longer read and send the
    user's archive, read from the database now: a sizing renders the
    whole archive and counts it at the provider, up to MAX_SIZING_ROUNDS
    times, and a resubmit comes when the first batch ended. The account's
    writing must still be readable from ``read_at``
    (profile_windows.reading_refused: the account not gone, deleted or on
    hold, no "Delete all my content" requested since, AI usage not None),
    and its model must still be ``model_id``'s provider (a user's model
    is theirs). Called before each token count, each submit and each
    synchronous call."""
    from backend.tasks import profile_windows
    row = profile_windows._account_now(user.id)
    why = profile_windows.reading_refused(user, read_at, row=row)
    if why is None and (profile_windows.provider_now(user, row=row)
                        != profile_windows._provider_of(model_id)):
        why = "the account's model is now another provider's"
    if why is not None:
        raise RuntimeError(
            f"user {user.id}: {why}. Not sending their data to any LLM.")


def _submit(user, template, budget, chronological, keys, label, built=None,
            confirmed=None, read_at=None):
    """Build at `budget` (or reuse `built` from the sizing loop), submit a
    one-user batch, and PERSIST it as a ProfileBatchJob whose item is
    tagged kind="intentions" — the beat poller (poll_profile_batches)
    collects and saves it, so the flight survives worker restarts and
    deploys. The item carries the admin's confirmation, if any, for the
    check when the result is saved, and ``read_at``: when the export was
    read (the caller's, taken before ``_prepare`` read it; else now,
    before the build here), so a "Delete all my content" after it drops
    the result (#590, review of #630)."""
    from datetime import datetime
    from flask import current_app
    from backend.extensions import db
    from backend.models import ProfileBatchJob
    from backend.utils.llm_batch import batch_submit
    if read_at is None or built is None:
        read_at = datetime.utcnow()
    if built is None:
        built = _build_messages(user, template, budget, chronological)
    built = _unchanged(user, built, lambda: _build_messages(
        user, template, budget, chronological))
    if built is None:
        raise RuntimeError(f"user {user.id}: no AI-readable archive")
    messages, _, est, _read = built
    # The user's model, resolved as _prepare does: the first submit sends
    # the prompt _prepare sized for it, and a resubmit after a failure
    # runs on the user's model as it is now. The item keeps it, so the
    # result is saved and priced as what ran.
    model_id = model_for_user(user)
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    # One-shot (one request per user): no prompt cache write (#803).
    req = {"custom_id": f"int-u{user.id}", "model_id": model_id,
           "api_model": cfg["api_model"], "messages": messages,
           "max_tokens": token_limits(model_id)[1], "user_id": user.id,
           "one_shot": True}
    _stop_if_refused(user, read_at, model_id)
    batch_ids = batch_submit({cfg["provider"]: [req]}, keys, "intentions")
    if not batch_ids:
        raise RuntimeError(f"user {user.id}: batch submit failed (see logs)")
    provider_key, batch_id = next(iter(batch_ids.items()))
    item = {"custom_id": req["custom_id"], "user_id": user.id,
            "kind": "intentions", "model_id": model_id, "budget": budget,
            "resubmitted": label == "overflow-recalibrated",
            "read_at": read_at.isoformat()}
    if confirmed:
        item["confirmed"] = confirmed
    db.session.add(ProfileBatchJob(
        provider_key=provider_key, batch_id=batch_id, status="pending",
        items=[item], submitted_at=datetime.utcnow()))
    # Deleted at Anthropic once the job is no longer pending (#693).
    from backend.utils import anthropic_batch_deletion
    anthropic_batch_deletion.register(
        provider_key, batch_id, ProfileBatchJob.__tablename__)
    db.session.commit()
    logger.info("intentions user %s: submitted batch %s (%s export ~%s est tokens, budget=%s)",
                user.id, batch_id, label, est, budget)
    return {"provider_key": provider_key, "batch_id": batch_id, "item": item}


def _prepare(user_id, confirmed=None, read_at=None):
    """Shared prelude of both run modes: eligibility guard, prompt
    template, the user's model, and count-based sizing against the
    provider's token count (see module docstring). Returns everything a
    submit or a sync call needs. ``read_at``: when the run began reading
    the archive; the account is read again after each build, before its
    token count (``_stop_if_refused``)."""
    from flask import current_app
    from backend.models import User
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.privacy import prefill_refusal
    from backend.llm_providers import fit_by_count

    user = User.query.get(user_id)
    if not user:
        raise RuntimeError(f"User {user_id} not found")
    from backend.utils.hidden_rows import account_on_hold
    if account_on_hold(user_id):
        raise RuntimeError("This user's account is being deleted.")
    refusal = prefill_refusal(user)
    if refusal:
        # Opted out of AI usage, or declined the tweet seed (#346).
        raise RuntimeError(
            f"user {user_id}: {refusal[1]} Not sending their data to any LLM.")
    from backend.utils.intentions_versions import may_replace
    if not may_replace(user_id, confirmed):
        # The admin route asks first (#412); this catches a version the
        # user saved after the click, before anything is billed.
        raise RuntimeError(
            "The user changed their intentions after you started this run. "
            "Their version is kept; nothing was sent.")
    template, cap, chronological = _template_and_params()
    config = current_app.config
    api_keys = get_api_keys_for_usage(config, "chat")
    model_id = model_for_user(user)

    from backend.tasks.recent_context import _count_total_eligible_tokens
    # The input must leave room for the response inside the context window.
    limit, max_output = token_limits(model_id)

    def build(b):
        def render():
            return _build_messages(user, template, b, chronological)
        built = _unchanged(user, render(), render)
        _stop_if_refused(user, read_at, model_id)
        return built

    built, budget, _real = fit_by_count(
        model_id, api_keys, limit, cap, build,
        corpus_tokens=_count_total_eligible_tokens(user.id),
        max_rounds=MAX_SIZING_ROUNDS,
        safety=config.get("RETRY_SAFETY_FACTOR", 0.99))
    if built is None:
        raise RuntimeError(f"user {user_id}: no AI-readable archive")
    return {"user": user, "template": template, "cap": cap,
            "chronological": chronological, "api_keys": api_keys,
            "model_id": model_id, "max_output": max_output,
            "built": built, "budget": budget}


def start_infer_intentions_impl(user_id, confirmed=None):
    """Size against the provider's exact token count and submit a batch.
    Returns ("batch", ref) with the persisted job's coordinates.
    ``confirmed``: the admin's confirmation to replace the user's version
    (utils/intentions_versions.confirmation, #412)."""
    from datetime import datetime
    from flask import current_app
    from backend.utils.llm_batch import apply_batch_key_override
    read_at = datetime.utcnow()   # before _prepare reads the export
    prep = _prepare(user_id, confirmed, read_at=read_at)
    batch_keys = apply_batch_key_override(prep["api_keys"], current_app.config)
    label = "full-cap" if prep["budget"] == prep["cap"] else "count-calibrated"
    return "batch", _submit(prep["user"], prep["template"], prep["budget"],
                            prep["chronological"], batch_keys, label,
                            built=prep["built"],
                            confirmed=confirmed, read_at=read_at)


# Sync mode: PromptTooLongError rebuild-and-retry rounds after the count-based
# sizing (backstop for count drift — same as backfill_intentions.py).
SYNC_MAX_RETRIES = 3


def run_infer_intentions_sync_impl(user_id, progress=None,
                                   confirmed=None):
    """Size (same free count as batch mode), then ONE synchronous completion
    at full price, saved before returning. Returns the saved summary dict
    (version, cost_usd, llm_tokens, batch=False; version None and
    kept_user_edit when the user changed their version meanwhile).
    `progress(stage)` is an optional callback for the task's PROGRESS
    state. ``confirmed``: the admin's confirmation to replace the user's
    version (#412)."""
    from backend.llm_providers import LLMProvider, PromptTooLongError
    from backend.utils.tokens import reduce_export_tokens
    from datetime import datetime
    read_at = datetime.utcnow()
    prep = _prepare(user_id, confirmed, read_at=read_at)
    user, template, chronological = prep["user"], prep["template"], prep["chronological"]
    built, budget = prep["built"], prep["budget"]
    model_id = prep["model_id"]
    response = None
    for attempt in range(SYNC_MAX_RETRIES + 1):
        if built is None:
            built = _build_messages(user, template, budget, chronological)
        built = _unchanged(user, built, lambda: _build_messages(
            user, template, budget, chronological))
        if built is None:
            raise RuntimeError(f"user {user_id}: no AI-readable archive")
        messages, export, est, _read = built
        built = None  # a retry rebuilds at the reduced budget
        if progress:
            progress(f"calling {model_id} synchronously (~{est:,} export tokens"
                     f"{', retry ' + str(attempt) if attempt else ''})")
        logger.info("intentions user %s: sync attempt %s, export ~%s est tokens, budget=%s",
                    user.id, attempt + 1, est, budget)
        _stop_if_refused(user, read_at, model_id)
        try:
            # One-shot: no prompt cache write (#803).
            response = LLMProvider.get_completion(
                model_id, messages, prep["api_keys"], max_tokens=prep["max_output"],
                user_id=user.id, one_shot=True)
            break
        except PromptTooLongError as e:
            if attempt == SYNC_MAX_RETRIES:
                raise
            budget = reduce_export_tokens(budget, e.actual_tokens, e.max_tokens,
                                          export_content=export)
            logger.warning("intentions user %s: prompt too long (%s > %s); retry at budget=%s",
                           user.id, e.actual_tokens, e.max_tokens, budget)
    in_t = response.get("input_tokens", 0)
    out_t = response.get("output_tokens", 0)
    total = response.get("total_tokens") or (in_t + out_t)
    _refuse_empty_truncated(user, model_id, response, batch=False)
    saved = _save(user, model_id, response["content"], in_t, out_t, total,
                  batch=False, confirmed=confirmed, read_at=read_at)
    if saved["version"] is not None:
        logger.info("intentions user %s: saved v%s from sync run (%s llm tokens, $%.4f)",
                    user.id, saved["version"], saved["llm_tokens"], saved["cost_usd"])
    return saved


def pending_intentions_jobs(user_id):
    """Pending ProfileBatchJob rows that carry ONLY this user's intentions
    item (admin runs always submit one-user, one-item jobs, so a profile
    cohort job can never be caught by a cancel)."""
    from backend.models import ProfileBatchJob
    return [job for job in ProfileBatchJob.query.filter_by(status="pending").all()
            if job.items and all(i.get("kind") == KIND and i.get("user_id") == user_id
                                 for i in job.items)]


def _provider_cancel(provider_key, batch_id, keys):
    """Best-effort provider-side cancel. Returns an error string or None.
    Cancelling is advisory on both providers (already-started items may
    still finish and bill) — the job row is marked regardless, so the
    poller never collects it."""
    try:
        if provider_key == "anthropic":
            from anthropic import Anthropic
            Anthropic(api_key=keys.get("anthropic")).messages.batches.cancel(batch_id)
        elif provider_key.startswith("openai:"):
            # Nothing reads the batch again: its files go too (#667).
            from backend.utils.llm_batch import openai_batch_cancel_one
            openai_batch_cancel_one(keys.get("openai"), batch_id,
                                    delete_files=True)
        else:
            return f"unknown provider {provider_key}"
        return None
    except Exception as e:  # noqa: BLE001 — cancel must never block the admin
        # SDK errors carry a one-line .message; the str() form dumps the
        # whole response body, which is noise in the admin row.
        body = getattr(e, "body", None)
        msg = (body.get("error", {}).get("message") if isinstance(body, dict) else None) \
            or getattr(e, "message", None) or str(e)
        return f"{type(e).__name__}: {msg}"[:160]


def cancel_pending_intentions(user_id):
    """Cancel every in-flight intentions batch for the user: provider-side
    (best-effort), then the job row is marked "cancelled" so the poller
    skips it — no collect, no overflow-resubmit. Returns
    {"cancelled": n, "errors": [str]}."""
    from datetime import datetime
    from flask import current_app
    from backend.extensions import db
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_batch import apply_batch_key_override
    jobs = pending_intentions_jobs(user_id)
    if not jobs:
        return {"cancelled": 0, "errors": []}
    config = current_app.config
    keys = apply_batch_key_override(get_api_keys_for_usage(config, "chat"), config)
    errors = []
    for job in jobs:
        err = _provider_cancel(job.provider_key, job.batch_id, keys)
        if err:
            errors.append(f"{job.batch_id}: {err}")
            logger.warning("intentions user %s: provider cancel of %s failed (%s) — "
                           "marking the job cancelled anyway", user_id, job.batch_id, err)
        job.status = "cancelled"
        job.collected_at = datetime.utcnow()
        job.items = [{**i, "cancelled": True} for i in job.items]
        logger.info("intentions user %s: cancelled batch %s", user_id, job.batch_id)
    db.session.commit()
    return {"cancelled": len(jobs), "errors": errors}


def apply_intentions_item(user, item, result, read_at=None):
    """Called by poll_profile_batches for a collected kind="intentions"
    item. Saves the artifact at batch price. Idempotent enough for poll
    overlap: a second apply would add a version, so the poller marks the
    job collected in the same pass (like profile items). Saved and priced
    as the model the item ran on: an item submitted while the model was
    pinned carries none."""
    model_id = item.get("model_id") or PINNED_MODEL_ID
    _refuse_empty_truncated(user, model_id, result, batch=True)
    saved = _save(user, model_id, result["content"],
                  result.get("input_tokens", 0),
                  result.get("output_tokens", 0),
                  result.get("input_tokens", 0) + result.get("output_tokens", 0),
                  batch=True,
                  confirmed=item.get("confirmed"),
                  read_at=read_at)
    if saved["version"] is not None:
        logger.info("intentions user %s: saved v%s from batch (%s llm tokens, $%.4f)",
                    user.id, saved["version"], saved["llm_tokens"], saved["cost_usd"])
    return saved


def _calibrated_budget(user, prior_budget, actual_tokens, max_tokens):
    """Budget (in the export builder's DB chars/4 units) sized so the real
    prompt fits. The binding quantity is min(prior budget, the corpus's DB
    token sum) — scaling the raw budget is a no-op whenever the corpus is
    smaller than it (user 110, 2026-09-01: 1M -> 661k budget re-rendered
    the identical full export and overflowed again). Scale what was
    actually used by the provider-reported ratio."""
    from flask import current_app
    from backend.tasks.recent_context import _count_total_eligible_tokens
    safety = current_app.config.get("RETRY_SAFETY_FACTOR", 0.99)
    effective = min(prior_budget or max_tokens,
                    max(_count_total_eligible_tokens(user.id), 1))
    return max(int(effective * max_tokens / actual_tokens * safety), 10_000)


def _failed_item_tokens(provider_key, batch_id, custom_id, keys):
    """Best-effort: read the failed batch item's error and pull the real
    token counts out of it (Anthropic reports "N tokens > M maximum").
    Returns (actual, maximum) or (None, None). Never raises."""
    import re
    try:
        if provider_key == "anthropic":
            from anthropic import Anthropic
            client = Anthropic(api_key=keys.get("anthropic"))
            for entry in client.messages.batches.results(batch_id):
                if entry.custom_id != custom_id:
                    continue
                if entry.result.type == "succeeded":
                    return None, None
                err = getattr(entry.result, "error", None)
                msg = str(err) if err is not None else str(entry.result.type)
                mt = re.search(r"(\d+) tokens > (\d+) maximum", msg)
                if mt:
                    return int(mt.group(1)), int(mt.group(2))
    except Exception:  # noqa: BLE001 — calibration helper must never raise
        pass
    return None, None


def _mark_item(item, job, **flags):
    from backend.extensions import db
    job.items = [{**i, **flags} if i.get("custom_id") == item.get("custom_id")
                 else i for i in job.items]
    db.session.commit()


def mark_intentions_item_gave_up(item, job):
    """Persist a terminal failure of this item on its job so the admin
    column shows "failed" (otherwise the abandoned run is invisible — the
    job is marked collected and no new artifact version appears)."""
    _mark_item(item, job, gave_up=True)


def mark_intentions_item_unsaved(item, job):
    """A result that came back but could not be saved (the save raised):
    shown as "failed", and flagged so its batch stays at the provider
    while the provider keeps results (anthropic_batch_deletion
    .UNSAVED_RESULT), where `backfill_intentions.py --collect <batch id>`
    can still save it (#693 review)."""
    from backend.utils.anthropic_batch_deletion import UNSAVED_RESULT
    _mark_item(item, job, gave_up=True, **{UNSAVED_RESULT: True})


def handle_failed_intentions_item(user, item, job, keys):
    """Called by the poller when a kind="intentions" item ended without a
    result. One calibrated resubmit — a new persisted job — sized from the
    provider's real token count when the error carries it (Anthropic does),
    else a 70% shrink. A resubmitted item that fails again gives up."""
    if item.get("resubmitted"):
        mark_intentions_item_gave_up(item, job)
        logger.warning("intentions user %s: batch failed again after resubmit — giving up", user.id)
        return
    from backend.tasks.profile_windows import reading_refused
    from backend.utils.hidden_rows import item_read_at
    why = reading_refused(user, item_read_at(item))
    if why is not None:
        # The account read again before the archive is read and sent
        # again, hours after the first submit: set to AI usage None,
        # deleted or on hold meanwhile (a content deletion since the read
        # was dropped by the poller already).
        mark_intentions_item_gave_up(item, job)
        logger.info("intentions user %s: batch failed and %s; not "
                    "resubmitted", user.id, why)
        return
    from backend.utils.intentions_versions import may_replace
    if not may_replace(user.id, item.get("confirmed")):
        # The user saved a version while the batch was out (#412): a
        # resubmit's result would be dropped, so nothing is resubmitted.
        _mark_item(item, job, kept_user_edit=True)
        logger.warning("intentions user %s: batch failed and the user's version "
                       "is current — not resubmitted", user.id)
        return
    template, cap, chronological = _template_and_params()
    prior = item.get("budget") or cap
    actual, maximum = _failed_item_tokens(
        job.provider_key, job.batch_id, item["custom_id"], keys)
    if actual and maximum:
        calibrated = _calibrated_budget(user, prior, actual, maximum)
        label = f"real={actual} > max={maximum}"
    else:
        from backend.tasks.recent_context import _count_total_eligible_tokens
        effective = min(prior, max(_count_total_eligible_tokens(user.id), 1))
        calibrated = max(int(effective * 0.7), 10_000)
        label = "no token count in error — 70% shrink"
    logger.warning("intentions user %s: batch item failed (%s) — resubmitting once at budget=%s",
                   user.id, label, calibrated)
    try:
        _submit(user, template, calibrated, chronological, keys,
                "overflow-recalibrated",
                confirmed=item.get("confirmed"))
    except Exception:
        logger.exception("intentions user %s: resubmit failed", user.id)


@celery.task(bind=True, name="backend.tasks.intentions.infer_intentions")
def infer_intentions(self, user_id, mode="batch", confirmed=None):
    """mode="batch": sizes (via free exact count) and submits, then ends —
    collection is the beat poller's job, so nothing is lost to worker
    restarts; the admin row's persistent state lives in the Users-tab
    Profile column. mode="sync": sizes, calls the model synchronously,
    saves, and returns the saved summary (the admin row shows it).
    ``confirmed``: the admin's confirmation in the dialog to replace the
    user's version, {"version_id", "state"} (#412), else None."""
    with flask_app.app_context():
        try:
            if mode == "sync":
                def progress(stage):
                    self.update_state(state="PROGRESS", meta={
                        "user_id": user_id, "stage": stage,
                        "done": None, "total": None})
                progress("sizing the prompt")
                saved = run_infer_intentions_sync_impl(
                    user_id, progress=progress,
                    confirmed=confirmed)
                return {"user_id": user_id, "stage": "saved", "mode": "sync",
                        "total": None, **saved}
            self.update_state(state="PROGRESS", meta={
                "user_id": user_id, "stage": "sizing + submitting batch",
                "done": None, "total": None})
            _kind, payload = start_infer_intentions_impl(
                user_id, confirmed=confirmed)
        except Exception:
            logger.exception("Infer intentions (%s) failed for user %s", mode, user_id)
            raise
        return {"user_id": user_id, "stage": "batch submitted", "mode": "batch",
                "batch_id": payload["batch_id"], "total": None}
