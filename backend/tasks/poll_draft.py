"""LLM-drafted poll answers (#207 polling extension).

Runs only after the user's explicit opt-in 1 (draft_requested_at is their
consent timestamp). What the model may read is chosen by the admin PER
POLL and shown to the user before they opt in:

  * data_source='derived'       — profile + recent summary + intentions
  * data_source='recent_window' — the most recent raw writing that fits
                                  the model's context window (AI-readable
                                  nodes only)

Drafts ride the provider Batch API (~50% cheaper; they're async anyway):
`submit_poll_draft` fires on opt-in, `collect_poll_draft_batches` (beat,
every minute) saves finished drafts. Costs are attributed to the polls
SYSTEM account with request_ref="poll:<id>" — never to the answering
user. Drafts stay PRIVATE until the user separately opts in to send.

A draft runs on the person's own provider, or is not made
(llm_nodes.poll_draft_model; Peter, 2026-12-10): the poll's model only
for a person on its provider, else the person's own model; never another
provider's. The account is read again before its material is read, before
the request goes out and when the result is collected
(``_account_refuses``): a result is not saved when the account is gone,
deleted or on hold, its writing was deleted since it was read, its AI
usage is None, or its provider is no longer the one the request went to.
Such an answer, and one with no model to draft on, ends as 'draft_failed'
(the person can write it, or ask again).
"""
import logging
from datetime import datetime

from backend.celery_app import celery, flask_app
from backend.extensions import db
from backend.models import (
    PollResponse, PollDraftBatchJob, UserProfile, UserRecentContext,
    UserArtifact, APICostLog,
)
from backend.utils.api_keys import get_api_keys_for_usage
from backend.utils.privacy import AI_ALLOWED, account_allows_ai
from backend.utils.cost import llm_cost_log_fields
from backend.llm_providers import is_empty_truncated, is_refused
from backend.utils.llm_batch import (
    batch_submit, batch_check_and_collect, apply_batch_key_override,
    blocked_items,
)
from backend.utils import anthropic_batch_deletion
from backend.utils.tokens import approximate_token_count

logger = logging.getLogger(__name__)

MAX_DRAFT_TOKENS = 1000
# The providers llm_batch.batch_submit sends a batch to. A model of any
# other provider gets no draft.
BATCH_PROVIDERS = ("anthropic", "openai")
# Headroom for the system prompt, question and formatting when filling
# the context window with user data.
WINDOW_OVERHEAD_TOKENS = 2000

DRAFT_SYSTEM_PROMPT = """\
You are drafting an answer ON BEHALF OF a Loore user to a question the \
developer asked the community. You have access to the user's context \
below.

Rules:
- Write in first person, in the user's voice, grounded ONLY in what the \
context shows about their actual experience with Loore.
- Be honest and specific; concrete observations beat pleasantries.
- Keep it short: a few sentences to two short paragraphs.
- If the context doesn't contain enough to answer meaningfully, say so \
plainly (e.g. "I haven't used that part much yet") rather than inventing.
- The user will review and edit this draft before deciding whether to \
send it. Output ONLY the draft answer — no preamble, no headings.
"""


def _newest_readable(model, user_id, *criteria):
    """The newest row whose ai_usage is AI-readable. A newer row marked
    'none' is skipped and the one before it is used, the same rule as
    the profile update base and recent context (#346)."""
    return model.query.filter(
        model.user_id == user_id, model.ai_usage.in_(AI_ALLOWED), *criteria,
    ).order_by(model.created_at.desc(), model.id.desc()).first()


def _derived_context(user):
    """The newest AI-readable profile, recent context and intentions."""
    parts = []
    # The user's current profile, never a large build's window or group
    # (#545): one window's version covers one period only.
    from backend.utils.profile_versions import current_profile_query
    profile = current_profile_query(user.id).filter(
        UserProfile.ai_usage.in_(AI_ALLOWED)).first()
    if profile:
        parts.append("## User profile\n\n" + profile.get_content())
    recent = _newest_readable(UserRecentContext, user.id)
    if recent:
        parts.append("## Recent context\n\n" + recent.get_content())
    intentions = _newest_readable(
        UserArtifact, user.id, UserArtifact.kind == "intentions")
    if intentions:
        parts.append("## Intentions\n\n" + intentions.get_content())
    return "\n\n".join(parts)


def _recent_window_context(user, model_cfg):
    """Most recent AI-readable writing that fits the model's context
    window (minus draft output + prompt overhead)."""
    from backend.tasks.exports import build_user_export_content
    budget = (model_cfg.get("context_window", 200000)
              - MAX_DRAFT_TOKENS - WINDOW_OVERHEAD_TOKENS)
    # The user's writing only: no system prompt, profile or todo list
    # (#550).
    export = build_user_export_content(
        user, max_tokens=budget, filter_ai_usage=True,
        include_strategy="engaged_threads", omit_artifacts=True)
    if not export:
        return ""
    return "## The user's recent writing\n\n" + export


def draft_model_for(poll, user):
    """The model this poll's draft for *user* runs on, or None: no draft
    (llm_nodes.poll_draft_model, the person's own provider only)."""
    from backend.utils.llm_nodes import poll_draft_model
    return poll_draft_model(poll.model_id, user)


def _account_refuses(user, read_at, provider):
    """Why a draft that read the account's material at ``read_at`` for
    ``provider`` may not be sent, or its result saved, now; None when it
    may. The account as the database holds it now, as the other jobs that
    read a person's writing check it (profile_windows.reading_refused: the
    account gone, deleted or on hold, a "Delete all my content" requested
    since ``read_at``, AI usage None), and the provider of its chat model
    (profile_windows.provider_now) must still be ``provider``: a person's
    material goes only to the provider they chose."""
    from backend.tasks import profile_windows
    if user is None:
        return "the account is gone"
    row = profile_windows._account_now(user.id)
    why = profile_windows.reading_refused(user, read_at, row=row)
    if why is None:
        now = profile_windows.provider_now(user, row=row)
        if now != provider:
            why = f"the account's provider is now {now}, not {provider}"
    return why


def _build_request(resp, read_at=None):
    """Build the batch request dict for one PollResponse, or None when no
    draft is made: no context to draft from, no model of the person's own
    provider (``draft_model_for``), or the account refuses
    (``_account_refuses``, read before its material is). ``read_at``:
    when the material is read, taken by the caller before this call."""
    poll = resp.poll
    user = resp.user
    if not account_allows_ai(user):
        # Checked at submit too (routes/updates.py); re-checked here
        # because the setting can change in between (#346).
        logger.info("Poll draft for response %s skipped: user opted out "
                    "of AI usage", resp.id)
        return None
    model_id = draft_model_for(poll, user)
    if model_id is None:
        # Never the poll's model or another provider's in its place.
        logger.warning(
            "Poll draft for response %s not made: no model of the "
            "person's own provider for it (poll model %s)", resp.id,
            poll.model_id)
        return None
    model_cfg = flask_app.config["SUPPORTED_MODELS"].get(model_id)
    if model_cfg is None:
        raise ValueError(f"Unsupported model: {model_id}")
    if model_cfg["provider"] not in BATCH_PROVIDERS:
        logger.warning("Poll draft for response %s not made: no Batch API "
                       "path for provider %s", resp.id, model_cfg["provider"])
        return None
    why = _account_refuses(user, read_at or datetime.utcnow(),
                           model_cfg["provider"])
    if why is not None:
        logger.info("Poll draft for response %s not made: %s", resp.id, why)
        return None

    if poll.data_source == "recent_window":
        context = _recent_window_context(user, model_cfg)
    else:
        context = _derived_context(user)
    if not context.strip():
        return None

    messages = [
        {"role": "system", "content": DRAFT_SYSTEM_PROMPT},
        {"role": "user", "content": (
            f"{context}\n\n---\n\n"
            f"The developer asks:\n\n{poll.question}\n\n"
            f"Draft the user's answer."
        )},
    ]
    logger.info(
        "Poll draft request for response %s: poll %s, model %s, "
        "source %s, ~%s ctx tokens", resp.id, poll.id, model_id,
        poll.data_source, approximate_token_count(context))
    return {
        "custom_id": f"poll-draft-{resp.id}",
        "model_id": model_id,
        "api_model": model_cfg["api_model"],
        "messages": messages,
        "max_tokens": MAX_DRAFT_TOKENS,
        "provider": model_cfg["provider"],
        # The user the request is for: its OpenAI safety identifier.
        "user_id": resp.user_id,
        # Ends with this poll's question: no later request starts with
        # it, so no prompt cache write (#803).
        "one_shot": True,
    }


def _fail_response(resp):
    if resp is not None and resp.status == "drafting":
        resp.status = "draft_failed"
        db.session.commit()


def _hidden_for_deletion(response_id):
    """A waiting "Delete all my content" hid this answer (#268). Asked of
    the records, not of a lookup, so an answer already loaded in this
    session counts too."""
    from backend.models import UserDataPurgeHidden
    return db.session.query(UserDataPurgeHidden.id).filter(
        UserDataPurgeHidden.kind == "poll_response",
        UserDataPurgeHidden.row_id == response_id).first() is not None


def _submit_poll_draft(response_id, task_id=None):
    """Core of submit (plain function so tests can call it without the
    Celery machinery)."""
    if _hidden_for_deletion(response_id):
        # Hidden by "Delete all my content" after the click (#268): no
        # draft is asked for; a restore makes the answer answerable.
        logger.info("Poll draft %s skipped: hidden for deletion",
                    response_id)
        return
    resp = PollResponse.query.get(response_id)
    if resp is None or resp.status != "drafting":
        logger.info("Poll draft %s skipped (gone or not drafting)",
                    response_id)
        return
    try:
        # Before the person's material is read: a "Delete all my content"
        # requested after it drops the draft (#590).
        read_at = datetime.utcnow()
        request = _build_request(resp, read_at)
        if request is None:
            # No draft — fail soft so the UI offers manual.
            _fail_response(resp)
            return
        provider = request.pop("provider")
        # The account read again after its material was read, just before
        # the request goes out.
        why = _account_refuses(resp.user, read_at, provider)
        if why is not None:
            logger.info("Poll draft for response %s not sent: %s",
                        resp.id, why)
            _fail_response(resp)
            return

        keys = apply_batch_key_override(
            get_api_keys_for_usage(flask_app.config, "chat"),
            flask_app.config)
        if not keys.get(provider):
            # No other provider's key or model in its place.
            logger.warning("Poll draft for response %s not sent: no %s "
                           "key", resp.id, provider)
            _fail_response(resp)
            return
        batch_ids = batch_submit({provider: [request]}, keys, "poll")
        if not batch_ids:
            raise RuntimeError("batch_submit returned no batch ids")

        for provider_key, batch_id in batch_ids.items():
            db.session.add(PollDraftBatchJob(
                provider_key=provider_key, batch_id=batch_id,
                items=[{
                    "custom_id": request["custom_id"],
                    "response_id": resp.id,
                    "poll_id": resp.poll_id,
                    "model_id": request["model_id"],
                    # Checked when the result is collected.
                    "provider": provider,
                    "read_at": read_at.isoformat(),
                }],
            ))
            # Deleted at Anthropic once the job is no longer pending
            # (#693).
            anthropic_batch_deletion.register(
                provider_key, batch_id, PollDraftBatchJob.__tablename__)
        resp.draft_task_id = task_id
        db.session.commit()
    except Exception:
        db.session.rollback()
        _fail_response(PollResponse.query.get(response_id))
        logger.exception(
            "Poll draft submit failed for response %s", response_id)


@celery.task(bind=True)
def submit_poll_draft(self, response_id: int):
    """Opt-in 1 fired: submit a single-item provider batch for this
    response. (Single-item batches still get the 50% batch discount.)"""
    with flask_app.app_context():
        _submit_poll_draft(response_id, task_id=self.request.id)


def _item_provider(item, provider=None):
    """The provider the item's request went to: the job's (``provider``,
    from its provider_key), else the item's own record, else its model's
    (llm_nodes.saved_model_provider)."""
    if provider:
        return provider
    if item.get("provider"):
        return item["provider"]
    from backend.utils.llm_nodes import saved_model_provider
    return saved_model_provider(item.get("model_id"))


def _save_draft_result(item, result, provider=None):
    """Save one collected batch result to its PollResponse and log the
    cost to the polls system account. ``provider``: where the request
    went (the job's provider_key); a result is saved only while the
    account allows it and its provider is still that one
    (``_account_refuses``)."""
    from backend.utils.hidden_rows import including_hidden_rows, item_read_at
    from backend.utils.system_accounts import get_poll_system_user

    # The provider billed every result it returned, also one whose answer
    # is no longer waiting for it, so the cost row comes first.
    # Cache-aware for either provider: the poll's model is admin-chosen and
    # may be an OpenAI one (#286).
    db.session.add(APICostLog(
        user_id=get_poll_system_user().id, model_id=item["model_id"],
        request_type="poll_draft",
        request_ref=f"poll:{item['poll_id']}",
        **llm_cost_log_fields(item["model_id"], result, batch=True),
    ))

    if _hidden_for_deletion(item["response_id"]):
        # "Delete all my content" hid the answer while its draft was in
        # the batch (#268): nothing is saved. A restore finds the answer
        # where the user can write it or ask for a draft again.
        with including_hidden_rows():
            hidden = PollResponse.query.get(item["response_id"])
            if hidden is not None and hidden.status == "drafting":
                hidden.status = "draft_failed"
        logger.info("Draft result for response %s dropped: hidden for "
                    "deletion", item["response_id"])
        return
    resp = PollResponse.query.get(item["response_id"])
    if resp is None or resp.status != "drafting":
        logger.info("Draft result for response %s dropped (status %s)",
                    item["response_id"],
                    resp.status if resp else "gone")
        return
    # The account read again: its AI usage, deletion and provider may have
    # changed while the batch ran. A result for an account that refuses
    # now is not saved; the answer can be written, or asked for again.
    why = _account_refuses(resp.user, item_read_at(item),
                           _item_provider(item, provider))
    if why is not None:
        logger.info("Draft result for response %s dropped: %s", resp.id,
                    why)
        _fail_response(resp)
        return

    refused = is_refused(result)
    if refused or is_empty_truncated(result):
        # Cut off before any text (#368), or refused by the model (#470;
        # empty or partial): no empty or apologetic draft; the response
        # fails like a missing item and the user writes their own.
        logger.warning(
            "Poll draft for response %s not saved: %s (model %s, "
            "output_tokens=%s); marking it failed", resp.id,
            "refused by the model" if refused else "cut off before any text",
            item["model_id"], result.get("output_tokens"))
        _fail_response(resp)
        return
    resp.set_content(result["content"].strip())
    resp.generated_by = item["model_id"]
    resp.status = "draft"
    logger.info("Saved poll draft for response %s (poll %s)",
                resp.id, item["poll_id"])


def _drop_cancelled_draft(item):
    """A draft whose batch Loore cancelled before it ran (the answer was
    hidden by "Delete all my content", user_purge.cancel_job_once): not
    billed and no failure of the provider's. The answer, hidden or not,
    is marked draft_failed, so a restore finds it where the user can write
    it or ask for a draft again."""
    from backend.utils.hidden_rows import including_hidden_rows
    with including_hidden_rows():
        _fail_response(PollResponse.query.get(item["response_id"]))
    logger.info("Poll draft item %s never ran: the batch was cancelled by "
                "Loore", item["custom_id"])


def _collect_poll_draft_batches():
    """Core of collect (plain function so tests can call it without the
    Celery machinery)."""
    from backend.utils.user_purge import CANCEL_MARK, cancel_requested
    jobs = PollDraftBatchJob.query.filter_by(status="pending").all()
    if not jobs:
        return

    keys = apply_batch_key_override(
        get_api_keys_for_usage(flask_app.config, "chat"),
        flask_app.config)

    for job in jobs:
        # A batch Loore asked to cancel ends with requests that never ran:
        # expected, so not logged as an error.
        ours = ({"cancelled": {job.batch_id}} if cancel_requested(job)
                else {})
        try:
            results, still_pending, _ = batch_check_and_collect(
                {job.provider_key: job.batch_id}, keys, **ours)
        except Exception:
            logger.exception("Collect failed for poll batch %s",
                             job.batch_id)
            continue
        if still_pending:
            continue

        # Batch ended: every item either has a result or failed. A failed
        # draft is never sent again on its own (the user can ask again or
        # write it); a content-policy block is reported as well.
        blocked = blocked_items(results)
        for item in job.items:
            result = results.get(item["custom_id"])
            if item["custom_id"] in blocked:
                from backend.utils.refusal_backoff import report_policy_block
                resp = PollResponse.query.get(item["response_id"])
                report_policy_block(
                    resp.user_id if resp else None,
                    blocked[item["custom_id"]], item.get("model_id"),
                    "poll draft batch")
            if result:
                _save_draft_result(
                    item, result,
                    provider=job.provider_key.partition(":")[0])
            elif item.get(CANCEL_MARK):
                # Loore cancelled the batch before the draft ran: "Delete
                # all my content" hid the answer. As for a result dropped
                # for that reason (_save_draft_result), a restore finds the
                # answer where the user can write it or ask again.
                _drop_cancelled_draft(item)
            else:
                logger.warning(
                    "Poll draft item %s missing from batch %s",
                    item["custom_id"], job.batch_id)
                _fail_response(
                    PollResponse.query.get(item["response_id"]))
        job.status = "collected"
        job.collected_at = datetime.utcnow()
        db.session.commit()
        # Saved: the batch's files at OpenAI (#667) and the batch at
        # Anthropic (#693) can go.
        anthropic_batch_deletion.delete_collected_batches(
            results, keys, PollDraftBatchJob.__tablename__)


@celery.task
def collect_poll_draft_batches():
    """Beat task: retrieve finished poll-draft batches and save drafts.
    No-op when nothing is pending."""
    with flask_app.app_context():
        _collect_poll_draft_batches()


# Referenced by Poll model docs; kept here so route code has one import
# point for both entry points.
__all__ = ["submit_poll_draft", "collect_poll_draft_batches"]
