"""Intentions: what the runs share, and the earlier one-call path's
collection.

Every new intentions list is made by one run that reads the account's
writing in windows and merges their lists with the person's own versions
(utils/intentions_windows.py, A.167): the admin's "Infer intentions" on a
user's row and the letter screen's step 5. This module keeps what those
runs share with backend/scripts/backfill_intentions.py:

- ``model_for_user``: the model an account's intentions are written with,
  never another provider's than the account's saved model (Peter,
  2026-10-02);
- ``token_limits``: the input limit and output cap of one request on it;
- ``_save``: a new version of the "intentions" artifact with the tokens
  it cost, and the cost row (request_type "intentions_infer"), unless the
  writing was deleted while the run was out or the person's own version
  moved (the user's edit wins);
- ``_add_cost_log``, ``_refuse_empty_truncated``.

Before A.167 the admin's button read the whole archive in one call
(batch, or synchronous at full price), submitted as a ProfileBatchJob
whose item is tagged kind="intentions" and collected by the profile
poller (tasks/profile_batch.poll_profile_batches). That path is gone;
its collection stays, so a batch submitted before the deploy is still
saved (``apply_intentions_item``), given up when it failed
(``handle_failed_intentions_item``: no resubmit any more), or cancelled
(``cancel_pending_intentions``, which cancels the account's runs too).
"""
from celery.utils.log import get_task_logger

logger = get_task_logger(__name__)

# What a batch item without a "model_id" ran on: every run submitted while
# the model was pinned, before it followed the user's.
PINNED_MODEL_ID = "claude-opus-4.8"
KIND = "intentions"
# ``_save``'s own_base when the caller is the earlier path, which checks
# the admin's confirmation instead (utils/intentions_versions.may_replace).
_CONFIRMATION = object()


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
    """(input limit, output cap) for one intentions request on *model_id*
    (the merge of a run, a backfill call).

    The output cap leaves room for thinking and the answer, as in the
    other background jobs (DEFAULT_MAX_OUTPUT_TOKENS within the model's
    own cap): Opus 5.5 always thinks and OpenAI counts reasoning against
    the cap, so a lower one can end a run before any text (#366).

    The input is the context window minus that cap, under the provider's
    input ceiling (max_input_tokens). It is not held under a long-context
    price tier the way the profile's chunks are (#259): the backfill reads
    the whole archive in one call, so that cap would read less of it."""
    from flask import current_app
    from backend.llm_providers import DEFAULT_MAX_OUTPUT_TOKENS, model_input_cap
    cfg = current_app.config["SUPPORTED_MODELS"][model_id]
    out = min(cfg.get("max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS),
              DEFAULT_MAX_OUTPUT_TOKENS)
    return model_input_cap(cfg, out, price_tier=False), out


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
        # (routes/admin._intentions_status_map).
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
          batch, confirmed=None, read_at=None, own_base=_CONFIRMATION):
    """A new version of the account's list, with its cost row. Nothing is
    saved (the cost row is) when "Delete all my content" hid the writing
    after ``read_at`` (#590), or when the person's own version moved:
    for a run (A.167), a version of theirs saved since the merge read
    them (``own_base``, utils/intentions_versions.own_moved); for a batch
    of the earlier path, one the admin did not confirm replacing
    (``confirmed``, may_replace). An inferred intention the person deleted
    is left out of it (utils/deleted_intentions.dropped)."""
    from backend.extensions import db
    from backend.models import UserArtifact
    from backend.utils.deleted_intentions import dropped
    from backend.utils.hidden_rows import corpus_changed
    from backend.utils.intentions_versions import (
        lock_current, may_replace, own_moved)
    # A save of the person's own (the Intentions page's buttons, its edit
    # form) takes the same lock: it is in before the check below, or it
    # sees this version.
    lock_current(user.id)
    if corpus_changed(user.id, read_at):
        # "Delete all my content" hid the writing these intentions were
        # read from (#590): the cost is logged, nothing saved.
        cost = _add_cost_log(user, model_id, input_tokens, output_tokens,
                             batch)
        db.session.commit()
        return {"version": None, "cost_usd": round(cost / 1e6, 4),
                "llm_tokens": total_tokens, "batch": batch, "model_id": model_id,
                "on_hold": True}
    kept = (not may_replace(user.id, confirmed)
            if own_base is _CONFIRMATION else own_moved(user, own_base))
    if kept:
        # The user's edit wins (#412): the person or a conversation saved
        # a version while the run was out. The cost is logged, nothing
        # saved.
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
    artifact.set_content(dropped(user, content))
    db.session.add(artifact)
    db.session.commit()
    version = UserArtifact.version_count(user.id, KIND)
    return {"version": version, "cost_usd": round(cost / 1e6, 4),
            "llm_tokens": total_tokens, "batch": batch, "model_id": model_id}


# ── The earlier one-call path's batches (submitted before A.167) ────────

def pending_intentions_jobs(user_id):
    """Pending ProfileBatchJob rows that carry ONLY this user's intentions
    item (the earlier path submitted one-user, one-item jobs, so a profile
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
    """The admin's cancel: every intentions run under way for the user
    (utils/intentions_windows.cancel_runs: their batches cancelled and
    dropped, the run "cancelled"), and every batch of the earlier path
    still pending: provider-side (best-effort), then the job row is
    marked "cancelled" so the poller skips it. Returns {"cancelled": n,
    "errors": [str]}."""
    from datetime import datetime
    from flask import current_app
    from backend.extensions import db
    from backend.utils import intentions_windows
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_batch import apply_batch_key_override
    runs = intentions_windows.cancel_runs(user_id)
    jobs = pending_intentions_jobs(user_id)
    if not jobs:
        return {"cancelled": runs, "errors": []}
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
    return {"cancelled": runs + len(jobs), "errors": errors}


def apply_intentions_item(user, item, result, read_at=None):
    """Called by poll_profile_batches for a collected kind="intentions"
    item (a batch of the earlier path). Saves the artifact at batch price.
    Idempotent enough for poll overlap: a second apply would add a
    version, so the poller marks the job collected in the same pass (like
    profile items). Saved and priced as the model the item ran on: an
    item submitted while the model was pinned carries none."""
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
    """Called by the poller when a kind="intentions" item of the earlier
    path ended without a result: it gives up (shown as "failed"). It is
    not sent again: the one-call path is gone, and Infer intentions starts
    a run read in windows instead (A.167)."""
    mark_intentions_item_gave_up(item, job)
    logger.warning("intentions user %s: a batch of the earlier one-call path "
                   "failed; given up (Infer intentions starts a new run)",
                   user.id)
