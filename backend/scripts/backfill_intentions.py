#!/usr/bin/env python3
"""
One-time backfill: generate each user's Intentions artifact from their archive,
using the `intentions_detection.txt` prompt.

Mirrors profile generation (the generate_user_profile task, removed in #346):
it builds the {user_export} via the same engaged-threads topology, runs the
prompt against an LLM, and saves the result as a NEW version of the user's
`intentions` UserArtifact — with the same metadata profile generation records:
  * model        -> UserArtifact.generated_by
  * LLM tokens   -> UserArtifact.tokens_used (input + output)
  * date         -> UserArtifact.created_at
plus an APICostLog row (request_type="intentions_backfill").

Two modes:
  * sync (default) — one synchronous completion per user, with the same
    prompt-too-long retry/shrink loop as profile generation. Our token
    estimate (chars/4) runs well under reality, so the first attempt usually
    overflows; the loop reads the provider's real token count from the
    rejection and shrinks proportionally until it fits.
  * --batch — one Batch API request PER USER (~50% cheaper, async, <=24h SLA).
    A batch request can't retry-shrink mid-flight, so sizing happens BEFORE
    submit against the provider's token count (LLMProvider.count_tokens:
    Anthropic's free/unbilled counting endpoint; a tiktoken estimate for
    OpenAI models): the built prompt is counted and — when it exceeds the
    context window — the export budget is shrunk by the real ratio and
    rebuilt until it fits. No billed sync probe. If a batch item still
    overflows anyway (count drift), it's reported (our DB estimate + the
    real count from the failure) for a sync re-run — never silently lost.

Non-destructive: each run creates a new artifact version; prior content stays
in the artifact's history.

The user's edit wins (#412): a user whose current intentions version they
wrote, restored or had updated in a conversation is skipped before anything
is sent, and a result that arrives after the user saved such a version is
not saved (its billed cost is logged). There is no override here; the admin
"Infer intentions" button asks for one.

Recovery: in --batch mode each retrieved result is saved immediately, so a
crash/timeout only leaves the not-yet-retrieved batches unsaved. Their ids
(with user ids) are printed up front and the provider keeps the results
(Anthropic ~29 days), so `--collect <batch_id ...>` fetches and saves them
later. Once a batch's result is saved (or it ended without one), the
batch is deleted at the provider: its files at OpenAI (#667), the batch
at Anthropic (#693); a failed save keeps it for `--collect`.

Privacy: any selected user who has globally opted out of AI usage
(default_ai_usage='none') is skipped entirely — their data is never sent to an
LLM (the gate runs before any export is built, in both modes).

Model per user: the one the intentions task picks for them
(tasks.intentions.model_for_user: the model their profile and other
background work run on, never another provider's), with the task's input
and output limits (token_limits). --model replaces it only for users whose
model is of the same provider; a user on the other provider is skipped, so
nobody's provider is switched. The {user_export?...} params (keep,
max_export_tokens) are read straight from the prompt, so it stays the single
source of truth.

Usage:
    python backend/scripts/backfill_intentions.py                  # just user 1 (operator), sync
    python backend/scripts/backfill_intentions.py 46 27 1 33 50 31 42 45
    python backend/scripts/backfill_intentions.py --batch 46 27 1 33 50 31 42 45   # ~50% cheaper
    python backend/scripts/backfill_intentions.py --model claude-opus-5.5 1 27   # skips users on OpenAI
    python backend/scripts/backfill_intentions.py --dry-run 1       # build export, skip LLM + save
    python backend/scripts/backfill_intentions.py --collect msgbatch_a msgbatch_b   # recover a crashed/timed-out --batch run
"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.app import create_app  # noqa: E402
from backend.extensions import db  # noqa: E402
from backend.models import User, UserArtifact, APICostLog  # noqa: E402
from backend.routes.export_data import build_user_export_content  # noqa: E402
from backend.utils.api_keys import get_api_keys_for_usage  # noqa: E402
from backend.utils.cost import calculate_llm_cost_microdollars  # noqa: E402
from backend.utils.privacy import AI_ALLOWED  # noqa: E402
from backend.utils.placeholders import (  # noqa: E402
    USER_EXPORT_PATTERN, parse_placeholder_params, parse_max_export_tokens,
)
from backend.utils.tokens import (  # noqa: E402
    approximate_token_count, reduce_export_tokens,
)
from backend.utils.llm_batch import (  # noqa: E402
    batch_submit, batch_check_and_collect, apply_batch_key_override,
)
from backend.llm_providers import (  # noqa: E402
    LLMProvider, PromptTooLongError, fit_by_count, is_empty_truncated,
    is_refused,
    EmptyTruncatedOutputError,
)
from backend.utils.refusal_backoff import REFUSED_REF  # noqa: E402
from backend.utils.intentions_versions import (  # noqa: E402
    KEPT_USER_EDIT_REF, changed_at, lock_current, protected_version,
)
from backend.utils.deleted_intentions import (  # noqa: E402
    dropped, note as deleted_note,
)
# Cheap DB token estimate (sum of the user's AI-readable node token_counts —
# no decryption, no export build), the same one the heartbeat/trigger checks
# use to gate work.
from backend.tasks.recent_context import (  # noqa: E402
    _count_total_eligible_tokens,
)

# The intentions task's model per user and its limits, so a backfill runs
# on what the task would.
from backend.tasks.intentions import model_for_user, token_limits  # noqa: E402

PROMPT_FILE = "intentions_detection.txt"
ARCHIVE_HEADING = "# The archive\n"
KIND = "intentions"
MAX_RETRIES = 3
# --batch mode: count -> shrink -> rebuild rounds before giving up on a user.
MAX_SIZING_ROUNDS = 4


def _resolve_model(app, user, override):
    """The model a run for this user goes to, or None (reason printed) to
    skip the user: their intentions model (model_for_user), or --model
    when it is of the same provider. A user's provider is never switched,
    not even by an operator's --model (Peter, 2026-10-02)."""
    try:
        model_id = model_for_user(user)
    except RuntimeError as e:
        print(f"  ! {e} Skipping.")
        return None
    if not override:
        return model_id
    supported = app.config["SUPPORTED_MODELS"]
    provider = supported[model_id]["provider"]
    if (supported.get(override) or {}).get("provider") != provider:
        print(f"  - user {user.id}: their model is {model_id} ({provider}); "
              f"--model {override} is another provider's — skipping")
        return None
    return override


def _load_template(app):
    path = os.path.join(app.root_path, "prompts", PROMPT_FILE)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _eligible(app, user, model_id):
    """Privacy + model gate shared by both modes. Prints the skip reason and
    returns False when the user must not be processed. The privacy gate runs
    before any export is built, so an opted-out user's data is never read."""
    if user.default_ai_usage not in AI_ALLOWED:
        print(f"  - user {user.id}: default_ai_usage='{user.default_ai_usage}' "
              f"(opted out) — skipping, not sending data to any LLM")
        return False
    if model_id not in app.config["SUPPORTED_MODELS"]:
        print(f"  ! user {user.id}: unsupported model '{model_id}', skipping")
        return False
    kept = protected_version(user.id)
    if kept is not None:
        print(f"  - user {user.id}: their current intentions "
              f"({str(changed_at(kept))[:10]}) are a version they wrote, "
              f"restored or had updated in a conversation — skipping, the "
              f"user's edit wins")
        return False
    return True


def _prompt_export_params(template):
    """Read keep / max_export_tokens straight from the prompt's {user_export}."""
    m = USER_EXPORT_PATTERN.search(template)
    if not m:
        raise ValueError("prompt has no {user_export} placeholder")
    params = parse_placeholder_params(m.group(1) or "")
    return (parse_max_export_tokens(params.get("max_export_tokens")),
            params.get("keep") == "oldest")


def _build_messages(user, template, budget, chronological):
    """Build the export (engaged-threads, chat/train) at `budget` and
    substitute it into the prompt. Returns (messages, export, est_tokens) or
    None when the user has no AI-readable archive."""
    export = build_user_export_content(
        user, max_tokens=budget, filter_ai_usage=True,
        chronological_order=chronological, include_strategy="engaged_threads",
        omit_artifacts=True,  # as the intentions job reads it (#550)
    )
    if not export:
        return None
    # Lambda repl avoids re backreference processing of the export text.
    final_prompt = USER_EXPORT_PATTERN.sub(lambda _m: export, template, count=1)
    # What the person deleted, before the archive (Introductions).
    deleted = deleted_note(user)
    if deleted:
        at = template.index(ARCHIVE_HEADING)
        final_prompt = (
            f"{final_prompt[:at]}{deleted}\n\n{final_prompt[at:]}")
    messages = [{"role": "user",
                 "content": [{"type": "text", "text": final_prompt}]}]
    return messages, export, approximate_token_count(export)


def _save_intentions(user, model_id, content, input_tokens, output_tokens,
                     total_tokens, batch):
    """Save a new intentions artifact version + APICostLog, mirroring the
    metadata profile generation records. Returns (version, cost_microdollars,
    total_tokens); version is None when the user saved their own version
    while the call was out (#412), and nothing but the cost is saved.
    ai_usage follows the user's global default (like the profile); privacy
    stays "private" (the UserArtifact default)."""
    lock_current(user.id)
    kept = protected_version(user.id) is not None
    cost = calculate_llm_cost_microdollars(
        model_id, input_tokens, output_tokens, batch=batch)
    db.session.add(APICostLog(
        user_id=user.id, model_id=model_id, request_type="intentions_backfill",
        request_ref=KEPT_USER_EDIT_REF if kept else None,
        input_tokens=input_tokens, output_tokens=output_tokens,
        cost_microdollars=cost,
    ))
    if kept:
        db.session.commit()
        print(f"  - user {user.id}: the user saved their own intentions while "
              f"the call was out — result not saved (cost=${cost / 1e6:.4f})")
        return None, cost, total_tokens
    artifact = UserArtifact(
        user_id=user.id, kind=KIND,
        title=UserArtifact.DEFAULT_KINDS.get(KIND, "Intentions"),
        generated_by=model_id, tokens_used=total_tokens,
        ai_usage=user.default_ai_usage,
    )
    artifact.set_content(dropped(user, content))
    db.session.add(artifact)
    db.session.commit()
    version = UserArtifact.query.filter_by(user_id=user.id, kind=KIND).count()
    return version, cost, total_tokens


def _refuse_empty_truncated(user, model_id, response, batch):
    """The intentions task's guard (#368): a result cut off at the output
    limit before any text writes its cost row (the call was billed, marked
    refused), saves no artifact version and raises
    EmptyTruncatedOutputError, which the callers report as a failed user."""
    # A model refusal (#470), empty or partial, is refused the same way.
    refused = is_refused(response)
    if not (refused or is_empty_truncated(response)):
        return
    in_t = response.get("input_tokens", 0)
    out_t = response.get("output_tokens", 0)
    db.session.add(APICostLog(
        user_id=user.id, model_id=model_id, request_type="intentions_backfill",
        request_ref=REFUSED_REF, input_tokens=in_t, output_tokens=out_t,
        cost_microdollars=calculate_llm_cost_microdollars(
            model_id, in_t, out_t, batch=batch),
    ))
    db.session.commit()
    print(f"  ✗ user {user.id}: "
          + (f"refused by the model ({model_id})" if refused
             else "output cut off before any text")
          + f" (output_tokens={out_t}); nothing saved")
    raise EmptyTruncatedOutputError(
        f"intentions backfill for user {user.id}", model_id, out_t,
        refused=refused)


# ── Synchronous path (default) ─────────────────────────────────────────────

def backfill_user(app, user, template, model_id, dry_run=False):
    if not _eligible(app, user, model_id):
        return
    max_export_tokens, chronological = _prompt_export_params(template)
    api_keys = get_api_keys_for_usage(app.config, "chat")

    # Pre-size by token count: rebuilding the export after a reject costs
    # minutes on a big corpus. The PromptTooLongError retry loop below
    # stays as the backstop for count drift (tiktoken on OpenAI models).
    limit, max_output = token_limits(model_id)
    built, max_export_tokens, _real = fit_by_count(
        model_id, api_keys, limit, max_export_tokens,
        lambda b: _build_messages(user, template, b, chronological),
        corpus_tokens=_count_total_eligible_tokens(user.id),
        max_rounds=MAX_SIZING_ROUNDS)

    response = None
    for attempt in range(MAX_RETRIES + 1):
        if built is None:
            built = _build_messages(user, template, max_export_tokens,
                                    chronological)
        if built is None:
            print(f"  ! user {user.id}: no AI-readable archive, skipping")
            return
        messages, export, export_tokens = built
        built = None  # a retry rebuilds at the reduced budget
        print(f"  user {user.id}: model={model_id}, export ~{export_tokens} "
              f"tokens (attempt {attempt + 1}, budget={max_export_tokens})")
        if dry_run:
            print("    [dry-run] skipping LLM call + save")
            return
        try:
            # One-shot, as the intentions task: no prompt cache write (#803).
            response = LLMProvider.get_completion(
                model_id, messages, api_keys, max_tokens=max_output,
                user_id=user.id, one_shot=True)
            break
        except PromptTooLongError as e:
            if attempt == MAX_RETRIES:
                raise
            max_export_tokens = reduce_export_tokens(
                max_export_tokens, e.actual_tokens, e.max_tokens,
                export_content=export,
            )
            print(f"    prompt too long ({e.actual_tokens} > {e.max_tokens}); "
                  f"retry with budget={max_export_tokens}")

    _refuse_empty_truncated(user, model_id, response, batch=False)
    version, cost, total = _save_intentions(
        user, model_id, response["content"],
        response.get("input_tokens", 0), response.get("output_tokens", 0),
        response["total_tokens"], batch=False,
    )
    if version is not None:
        print(f"  ✓ user {user.id}: saved intentions v{version} "
              f"({len(response['content'])} chars, model={model_id}, "
              f"llm_tokens={total}, cost=${cost / 1e6:.4f})")


# ── Batch path (--batch, ~50% cheaper) ─────────────────────────────────────

def _failed_batch_tokens(provider_key, batch_id, custom_id, keys):
    """Best-effort: fetch a failed batch item's error and pull the real token
    count out of it. Returns (actual_tokens_or_None, error_summary_or_None).
    Anthropic only — OpenAI batch errors are reported without a parsed count.
    Must never raise (it's only used to enrich a failure report)."""
    try:
        if provider_key == "anthropic":
            from anthropic import Anthropic
            client = Anthropic(api_key=keys["anthropic"])
            for entry in client.messages.batches.results(batch_id):
                if entry.custom_id != custom_id:
                    continue
                if entry.result.type == "succeeded":
                    return None, None
                err = getattr(entry.result, "error", None)
                msg = str(err) if err is not None else str(entry.result.type)
                mt = re.search(r"(\d+) tokens > (\d+) maximum", msg)
                if mt:
                    return int(mt.group(1)), msg
                return None, msg
    except Exception as e:  # noqa: BLE001 — reporting helper must never raise
        return None, f"(could not read error: {type(e).__name__})"
    return None, None


def _submit_batch_for(app, user, template, model_id, budget, chronological,
                      batch_keys, db_tokens, pending, est_label, built=None):
    """Build the export at `budget` (or reuse `built` from the sizing loop),
    submit a one-user batch, and record it in `pending` (with db_tokens, for
    failure reporting)."""
    if built is None:
        built = _build_messages(user, template, budget, chronological)
    if built is None:
        print(f"  ! user {user.id}: no AI-readable archive, skipping")
        return
    messages, _, est = built
    cfg = app.config["SUPPORTED_MODELS"][model_id]
    req = {"custom_id": f"int-u{user.id}", "model_id": model_id,
           "api_model": cfg["api_model"], "messages": messages,
           "max_tokens": token_limits(model_id)[1], "user_id": user.id,
           "one_shot": True}
    batch_ids = batch_submit({cfg["provider"]: [req]}, batch_keys, "intentions")
    if not batch_ids:
        print(f"  ✗ user {user.id}: batch submit failed (see logs)")
        return
    provider_key, batch_id = next(iter(batch_ids.items()))
    pending[user.id] = {
        "user": user, "model_id": model_id, "custom_id": req["custom_id"],
        "provider_key": provider_key, "batch_id": batch_id,
        "db_tokens": db_tokens,
    }
    print(f"  user {user.id}: submitted batch {batch_id} ({provider_key}, "
          f"model={model_id}, {est_label} export ~{est} tokens, "
          f"db_est={db_tokens})")


def _dispatch_batch_user(app, user, template, model_id, cap_budget,
                         chronological, api_keys, batch_keys,
                         dry_run, pending):
    """Per-user batch dispatch: build at the prompt's cap, count the real
    tokens (free/exact on Anthropic, tiktoken estimate on OpenAI), and —
    when over the context limit — shrink the export budget by the real
    ratio (against min(budget, corpus DB sum), so the shrink actually
    bites when the corpus is smaller than the budget) and rebuild until it
    fits. A None count (endpoint down, tiktoken missing) submits at the
    cap and relies on the overflow report + sync re-run as backstop."""
    db_tokens = _count_total_eligible_tokens(user.id)
    limit, _max_output = token_limits(model_id)

    try:
        built, budget, real = fit_by_count(
            model_id, api_keys, limit, cap_budget,
            lambda b: _build_messages(user, template, b, chronological),
            corpus_tokens=db_tokens, max_rounds=MAX_SIZING_ROUNDS)
    except PromptTooLongError as e:
        print(f"  ✗ user {user.id}: still {e.actual_tokens} > {limit} tokens "
              f"after {MAX_SIZING_ROUNDS} sizing rounds — skipping, run sync")
        return
    if built is None:
        print(f"  ! user {user.id}: no AI-readable archive, skipping")
        return
    label = "full-cap" if budget == cap_budget else "count-calibrated"

    if dry_run:
        counted = "count unavailable" if real is None else f"counted {real}"
        print(f"  user {user.id}: db_est={db_tokens}, {counted} — [dry-run] "
              f"would batch at budget={budget} ({label})")
        return
    _submit_batch_for(app, user, template, model_id, budget,
                      chronological, batch_keys, db_tokens, pending,
                      est_label=label, built=built)


def run_batch(app, users, template, model_override, dry_run,
              poll_interval, max_wait):
    api_keys = get_api_keys_for_usage(app.config, "chat")
    batch_keys = apply_batch_key_override(api_keys, app.config)
    cap_budget, chronological = _prompt_export_params(template)

    pending = {}  # user_id -> {user, model_id, custom_id, provider_key, batch_id, db_tokens}
    for user in users:
        model_id = _resolve_model(app, user, model_override)
        if model_id is None or not _eligible(app, user, model_id):
            continue
        try:
            _dispatch_batch_user(app, user, template, model_id, cap_budget,
                                 chronological, api_keys,
                                 batch_keys, dry_run, pending)
        except Exception as e:  # noqa: BLE001 — isolate per-user failures
            db.session.rollback()
            print(f"  ✗ user {user.id}: FAILED — {type(e).__name__}: {e}")

    if dry_run:
        return
    if not pending:
        print("No batches pending (all selected users fit synchronously, were "
              "skipped, or failed).")
        return

    # Print the full batch-id list up front (before any polling) so it's never
    # lost — even if the script is killed mid-poll, the batches still complete
    # provider-side and can be collected later from these ids.
    print(f"Submitted {len(pending)} batch(es):")
    for uid, info in pending.items():
        print(f"    user {uid}: {info['batch_id']} ({info['provider_key']})")
    print(f"Polling every {poll_interval}s (up to {max_wait // 60} min)...")
    waited = 0
    while pending and waited < max_wait:
        time.sleep(poll_interval)
        waited += poll_interval
        for uid in list(pending):
            info = pending[uid]
            try:
                results, still, _ = batch_check_and_collect(
                    {info["provider_key"]: info["batch_id"]}, batch_keys)
            except Exception as e:  # noqa: BLE001
                print(f"  ! user {uid}: poll error ({type(e).__name__}: {e})")
                continue
            r = results.get(info["custom_id"])
            if r:
                try:
                    in_t, out_t = r["input_tokens"], r["output_tokens"]
                    _refuse_empty_truncated(
                        info["user"], info["model_id"], r, batch=True)
                    version, cost, total = _save_intentions(
                        info["user"], info["model_id"], r["content"],
                        in_t, out_t, in_t + out_t, batch=True)
                    if version is not None:
                        print(f"  ✓ user {uid}: saved intentions v{version} "
                              f"({len(r['content'])} chars, model={info['model_id']}, "
                              f"llm_tokens={total}, cost=${cost / 1e6:.4f}, batch 50%)")
                    # Saved (or dropped for the user's own version): the
                    # batch goes at the provider (#667, #693).
                    _delete_batch(results, batch_keys)
                except Exception as e:  # noqa: BLE001
                    db.session.rollback()
                    print(f"  ✗ user {uid}: save FAILED — {type(e).__name__}: {e}")
                pending.pop(uid)
            elif not still:
                # Batch ended but this request produced no result — most likely
                # an overflow the pre-submit count missed. Report our cheap DB
                # estimate plus the real count from the failure, if available.
                actual, errmsg = _failed_batch_tokens(
                    info["provider_key"], info["batch_id"],
                    info["custom_id"], batch_keys)
                real = f"real={actual}" if actual else "real=unavailable"
                tail = f" [{errmsg}]" if errmsg else ""
                print(f"  ✗ user {uid}: batch {info['batch_id']} produced no "
                      f"result (db_est={info['db_tokens']}, {real}) — "
                      f"re-run sync for this user{tail}")
                # Nothing left to read from it (#667, #693).
                _delete_batch(results, batch_keys)
                pending.pop(uid)
        if pending:
            print(f"  ... {len(pending)} still processing ({waited // 60}m elapsed)")

    if pending:
        print(f"Timed out after {max_wait // 60} min; {len(pending)} batch(es) "
              f"still processing (<=24h SLA — they'll finish). Batch IDs:")
        for uid, info in pending.items():
            print(f"  user {uid}: {info['batch_id']} ({info['provider_key']})")
        print("Raise --max-wait, or collect them later with --collect <ids>.")


# ── Collect (recover a crashed/timed-out --batch run) ──────────────────────

def _provider_key_for_batch_id(batch_id):
    """Infer the batch_check_and_collect provider key from a batch id's prefix
    (Anthropic ids start with 'msgbatch_', OpenAI with 'batch_')."""
    if batch_id.startswith("msgbatch_"):
        return "anthropic"
    if batch_id.startswith("batch_"):
        return "openai:collect"  # only the 'openai:' prefix matters to the helper
    return None


def collect_batches(app, batch_ids, model_override):
    """Fetch already-submitted batches by id and save their results — recovers
    a --batch run that crashed or timed out before retrieving them. The user
    is read from each result's custom_id ('int-u<id>'); the model is re-resolved
    per user (model_for_user), or --model names the one the batches ran on
    (nothing is sent, so no provider check). Batches already saved before
    the crash are independent — re-collecting one just writes another
    version."""
    keys = apply_batch_key_override(
        get_api_keys_for_usage(app.config, "chat"), app.config)
    for batch_id in batch_ids:
        provider_key = _provider_key_for_batch_id(batch_id)
        if provider_key is None:
            print(f"  ! batch {batch_id}: unrecognized id format, skipping")
            continue
        try:
            results, still, _ = batch_check_and_collect(
                {provider_key: batch_id}, keys)
        except Exception as e:  # noqa: BLE001
            print(f"  ! batch {batch_id}: fetch error ({type(e).__name__}: {e})")
            continue
        if still:
            print(f"  - batch {batch_id}: still processing — try again later")
            continue
        if not results:
            print(f"  ✗ batch {batch_id}: ended with no usable results "
                  f"(every item errored?)")
            # Nothing left to read from it (#667, #693).
            _delete_batch(results, keys)
            continue
        # Whether every result that can be saved was: only then does the
        # batch go. A result skipped for a reason a later run can fix
        # (the model, a failed save) keeps it; one no run of this script
        # can save (an unknown custom_id, a user who no longer exists)
        # does not.
        saved_all = True
        for cid, r in results.items():
            m = re.match(r"int-u(\d+)$", cid)
            if not m:
                print(f"  ! batch {batch_id}: unrecognized custom_id '{cid}', "
                      f"skipping")
                continue
            uid = int(m.group(1))
            user = User.query.get(uid)
            if not user:
                print(f"  ! batch {batch_id}: user {uid} not found, skipping")
                continue
            try:
                model_id = model_override or model_for_user(user)
            except RuntimeError as e:
                # The re-run this asks for needs the batch.
                saved_all = False
                print(f"  ! batch {batch_id}: {e} Pass --model with the "
                      f"model the batch ran on.")
                continue
            try:
                in_t, out_t = r["input_tokens"], r["output_tokens"]
                _refuse_empty_truncated(user, model_id, r, batch=True)
                version, cost, total = _save_intentions(
                    user, model_id, r["content"], in_t, out_t,
                    in_t + out_t, batch=True)
                if version is not None:
                    print(f"  ✓ batch {batch_id} user {uid}: saved intentions "
                          f"v{version} ({len(r['content'])} chars, model={model_id}, "
                          f"llm_tokens={total}, cost=${cost / 1e6:.4f}, batch 50%)")
            except Exception as e:  # noqa: BLE001
                db.session.rollback()
                saved_all = False
                print(f"  ✗ batch {batch_id} user {uid}: save FAILED — "
                      f"{type(e).__name__}: {e}")
        if saved_all:
            # Every result saved: the batch goes at the provider (#667,
            # #693).
            _delete_batch(results, keys)
        else:
            print(f"  - batch {batch_id}: kept at the provider for another "
                  f"--collect")


def _delete_batch(results, keys):
    """Delete an ended batch whose results are saved: its files at OpenAI
    (#667), the batch at Anthropic (#693, retried by the hourly sweep if
    the call fails). Never raises."""
    from backend.utils import anthropic_batch_deletion
    try:
        anthropic_batch_deletion.delete_collected_batches(
            results, keys, anthropic_batch_deletion.SCRIPT_SOURCE)
    except Exception as e:  # noqa: BLE001 - the results are saved
        print(f"  ! deleting the batch failed ({type(e).__name__})")


def main():
    ap = argparse.ArgumentParser(
        description="One-time backfill of users' Intentions artifacts.")
    ap.add_argument("user_ids", nargs="*", type=int,
                    help="User IDs to backfill (default: 1, the operator).")
    ap.add_argument("--model", default=None,
                    help="Run on this model instead of each user's "
                         "intentions model, for the users whose model is "
                         "of the same provider (the others are skipped). "
                         "With --collect: the model the batches ran on.")
    ap.add_argument("--batch", action="store_true",
                    help="Submit via the Batch API (~50%% cheaper, async): one "
                         "batch per user, sized by a free provider token "
                         "count before submit.")
    ap.add_argument("--poll-interval", type=int, default=30,
                    help="Seconds between batch status polls (--batch).")
    ap.add_argument("--max-wait", type=int, default=3600,
                    help="Max seconds to poll before printing batch IDs and "
                         "exiting (--batch).")
    ap.add_argument("--collect", nargs="+", metavar="BATCH_ID", default=None,
                    help="Recover a crashed/timed-out --batch run: fetch these "
                         "batch ids and save their results (user read from each "
                         "result's custom_id). Ignores user_ids/other flags "
                         "except --model.")
    ap.add_argument("--dry-run", action="store_true",
                    help="Build the export and stop before the LLM call + save.")
    args = ap.parse_args()

    app = create_app()
    with app.app_context():
        if args.collect:
            print(f"Collecting {len(args.collect)} batch(es)...")
            collect_batches(app, args.collect, args.model)
            return

        user_ids = args.user_ids or [1]
        template = _load_template(app)
        mode = "batch (~50%)" if args.batch else "sync"
        print(f"Backfilling intentions ({mode}) for users: {user_ids}"
              + (" [DRY RUN]" if args.dry_run else ""))
        users = []
        for uid in user_ids:
            user = User.query.get(uid)
            if not user:
                print(f"  ! user {uid} not found, skipping")
                continue
            users.append(user)

        if args.batch:
            run_batch(app, users, template, args.model, args.dry_run,
                      args.poll_interval, args.max_wait)
        else:
            for user in users:
                model_id = _resolve_model(app, user, args.model)
                if model_id is None:
                    continue
                try:
                    backfill_user(app, user, template, model_id,
                                  dry_run=args.dry_run)
                except Exception as e:  # noqa: BLE001 — isolate per-user failures
                    db.session.rollback()
                    print(f"  ✗ user {user.id}: FAILED — {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
