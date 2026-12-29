import logging
import time
from datetime import datetime, timedelta
from functools import wraps
from flask import Blueprint, request, jsonify, abort, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from sqlalchemy.exc import IntegrityError
from backend.models import User, APICostLog
from backend.extensions import db
from backend.utils.timefmt import iso_utc
from sqlalchemy import func, or_
from backend.utils.magic_link import generate_magic_link_token, hash_token
from backend.utils.email import send_welcome_email, is_valid_email
from backend.utils.reserved_usernames import validate_username

logger = logging.getLogger(__name__)

admin_bp = Blueprint("admin_bp", __name__)

# Prompt caching went live on 2026-06-25: Anthropic caching plus the
# cache_read_tokens accounting merged at 13:56 UTC (#198, a54ce29) and
# OpenAI cached-input accounting at 14:52 UTC (#199, b87d37b), each
# auto-deployed to prod within minutes. Conversation turns logged before
# that have no served-from-cache tokens by construction, so counting them
# only drags every user's hit-rate down — the admin cache column starts
# here (15:00 UTC, when the second deploy had landed).
PROMPT_CACHE_SINCE = datetime(2026, 6, 25, 15, 0)

# Decorator to check that the current user is an admin. Keyed on the
# is_admin column (matching nodes.py/sse.py), NOT the username — usernames
# are renamable, and #91 made 'hrosspet' reserved, so a username-keyed check
# turns an admin rename into a permanent lockout.
def admin_required(func):
    @wraps(func)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or not getattr(current_user, "is_admin", False):
            abort(403)  # Forbidden if not admin
        return func(*args, **kwargs)
    return decorated_function

def _profile_status_map():
    """{user_id: {versions, last_generation_type, last_created_at, state}}
    in two grouped queries. state: "complete" when nothing is in flight and
    the chain is at rest — the latest version is an integration (the batch
    rebuild's final step), a root chunk (parent None: a single-chunk
    build, or a from-scratch rebuild that superseded older versions), a
    version the user wrote (every edit makes one, #183) or a single-chunk
    build's merge of the user's version (#183) — "generating"
    while a batch job is in flight / a rebuild is requested / a
    multi-version chain hasn't integrated yet."""
    from backend.models import UserProfile
    counts = dict(db.session.query(
        UserProfile.user_id, func.count(UserProfile.id)
    ).group_by(UserProfile.user_id).all())
    latest_ids = db.session.query(func.max(UserProfile.id)).group_by(
        UserProfile.user_id).subquery()
    latest = {p.user_id: p for p in UserProfile.query.filter(
        UserProfile.id.in_(latest_ids)).all()}
    from backend.tasks.exports import should_continue_chain, profile_is_provisional
    users_by_id = {u.id: u for u in User.query.all()}
    out = {}
    for user_id, n in counts.items():
        last = latest.get(user_id)
        u = users_by_id.get(user_id)
        in_flight = bool(u and (u.profile_batch_pending or u.profile_needs_full_regen))
        at_rest = last is not None and last.generation_type not in (
            "window", "window_skip", "window_update", "group") and (
            last.generation_type == "integration"
            or last.parent_profile_id is None
            # The user's own version is not a pipeline step: an edit would
            # show "generating" until the next update (#183).
            or last.generated_by == "user"
            # A single-chunk build that merged the user's version ends with
            # the merge (#183).
            or (bool(last.merged_profile_id)
                and last.generation_type == "initial"))
        # A chain whose latest version is a root chunk is at rest only
        # if nothing OLDER than that version remains beyond its cutoff:
        # such data is an unfinished chain (the continue rule the seeder
        # applies), and with nothing in flight it is a stuck rebuild
        # (e.g. its batch failed) that ✓ would otherwise hide.
        stuck = False
        if at_rest and last.generation_type != "integration" and u:
            stuck = should_continue_chain(u, last)
        # Nothing in flight and the account can't be seeded: the hourly
        # seeder only walks approved users (budget guard), so a pre-filled
        # Inactive account with a rebuild requested (regen flag) or a
        # chunk still to go (stuck) waits until activation — a different
        # thing from provider latency, and it must not look like it.
        # A recorded seed error takes precedence: the seeder DID reach the
        # account and could not build its request (Unsupported model, a
        # KMS or count-tokens failure) — not a wait on activation.
        seed_error = (u.profile_seed_error if u else None) or None
        waiting = bool(u and not u.approved and not u.profile_batch_pending
                       and not seed_error
                       and (u.profile_needs_full_regen or stuck))
        out[user_id] = {
            "versions": n,
            "last_generation_type": last.generation_type if last else None,
            "last_created_at": iso_utc(last.created_at) if last else None,
            "state": "generating" if (in_flight or not at_rest or stuck) else "complete",
            "incomplete": stuck and not waiting,
            # A first build from under a full chunk of data: rebuilt from
            # scratch, not updated, once the organic gate next trips.
            "provisional": profile_is_provisional(last),
            "waiting": "inactive" if waiting else None,
            "seed_error": seed_error,
            "batch_attempts": (u.profile_batch_attempts or 0) if u else 0,
        }
    return out


def _profile_backoff_map():
    """{user_id: {state, refusals, until}} for users whose profile job is
    held by the refusal backoff (#368, utils/refusal_backoff.py): "waiting"
    after one cut-off output in a row (until = when the next try is
    allowed), "stopped" after two, "blocked" (with ``code``) after a
    content-policy block. Users not held are left out. Two queries: the
    refused profile cost rows (rare) and each of their users' newest
    saved version; plus one per user with a policy block (rarer)."""
    from backend.models import UserProfile
    from backend.utils import refusal_backoff as rb
    blocked = {}
    for (uid,) in db.session.query(APICostLog.user_id).filter(
            APICostLog.request_type.in_(rb.PROFILE_REQUEST_TYPES),
            APICostLog.request_ref.like(
                rb.POLICY_BLOCK_REF_PREFIX + "%")).distinct().all():
        code = rb.policy_block_for(uid, rb.PROFILE_REQUEST_TYPES)
        if code:
            blocked[uid] = {"state": "blocked", "code": code,
                            "refusals": 0, "until": None}
    refused = db.session.query(APICostLog.user_id, APICostLog.created_at).filter(
        APICostLog.request_type.in_(rb.PROFILE_REQUEST_TYPES),
        APICostLog.request_ref == rb.REFUSED_REF).all()
    if not refused:
        return blocked
    uids = {uid for uid, _ in refused}
    last_saved = dict(db.session.query(
        UserProfile.user_id, func.max(UserProfile.created_at)).filter(
        UserProfile.user_id.in_(uids)).group_by(UserProfile.user_id).all())
    streaks = {}
    for uid, at in refused:
        since = last_saved.get(uid)
        if since is None or at > since:
            streaks.setdefault(uid, []).append(at)
    now = datetime.utcnow()
    out = {}
    for uid, times in streaks.items():
        n = len(times)
        if n >= rb.STOP_AFTER:
            out[uid] = {"state": "stopped", "refusals": n, "until": None}
            continue
        until = max(times) + rb.RETRY_WAIT
        if now < until:
            out[uid] = {"state": "waiting", "refusals": n,
                        "until": iso_utc(until)}
    out.update(blocked)
    return out


def _intentions_status_map():
    """{user_id: {state, versions, last_created_at}} for the Users-tab
    Profile column: "generating" while an intentions run is under way
    (IntentionsRun, A.167: ``run`` carries its phase and start) or a
    kind="intentions" batch of the earlier one-call path is pending
    (``batch``); "failed" when the latest run ended without a list (a run's
    failure, with its sentence as ``error``; a batch that gave up; an
    output refused or cut off before any text, its cost row marked
    refused, #368) and no artifact version postdates it; "kept" when the
    latest run's list was not saved because the person saved their own
    version while it was out (#412) and no version postdates that; else
    "complete" when at least one intentions artifact version exists. A run
    the admin cancelled changes nothing here."""
    from backend.models import IntentionsRun, ProfileBatchJob, UserArtifact
    from backend.utils import intentions_windows
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    from backend.utils.refusal_backoff import REFUSED_REF
    pending, ended = {}, {}

    def run_ended(uid, when, state, error=None):
        # The latest run that ended without saving a version decides.
        if when is not None and (uid not in ended or ended[uid][0] < when):
            ended[uid] = (when, state, error)

    runs = {}
    for run in IntentionsRun.query.filter(IntentionsRun.state.in_(
            ("running", "failed", "kept"))).order_by(IntentionsRun.id).all():
        if run.state == "running":
            runs[run.user_id] = intentions_windows.public_view(run)
        else:
            run_ended(run.user_id, run.finished_at, run.state,
                      (run.details or {}).get("error"))
    for job in ProfileBatchJob.query.order_by(ProfileBatchJob.submitted_at).all():
        for item in job.items:
            if item.get("kind") != "intentions":
                continue
            if job.status == "pending":
                pending[item["user_id"]] = {
                    "batch_id": job.batch_id,
                    "submitted_at": iso_utc(job.submitted_at),
                    "resubmitted": bool(item.get("resubmitted"))}
            elif item.get("gave_up"):
                run_ended(item["user_id"], job.submitted_at, "failed")
            elif item.get("kept_user_edit"):
                run_ended(item["user_id"],
                          job.collected_at or job.submitted_at, "kept")
    for uid, ref, when in db.session.query(
            APICostLog.user_id, APICostLog.request_ref,
            func.max(APICostLog.created_at)).filter(
            APICostLog.request_type == "intentions_infer",
            APICostLog.request_ref.in_((REFUSED_REF, KEPT_USER_EDIT_REF))
    ).group_by(APICostLog.user_id, APICostLog.request_ref).all():
        run_ended(uid, when, "failed" if ref == REFUSED_REF else "kept")
    rows = db.session.query(
        UserArtifact.user_id, func.count(UserArtifact.id),
        func.max(UserArtifact.created_at),
    ).filter(UserArtifact.kind == "intentions").group_by(
        UserArtifact.user_id).all()
    last_artifact = {uid: last for uid, _, last in rows}
    out = {uid: {"state": "complete", "versions": n,
                 "last_created_at": iso_utc(last)}
           for uid, n, last in rows}
    for uid, (when, state, error) in ended.items():
        newer = last_artifact.get(uid)
        if newer is None or newer < when:
            entry = out.setdefault(uid, {"versions": 0, "last_created_at": None})
            entry["state"] = state
            if error:
                entry["error"] = error
    for uid, flight in pending.items():
        entry = out.setdefault(uid, {"versions": 0, "last_created_at": None})
        entry["state"] = "generating"
        entry["batch"] = flight   # so the row can show how long it's been in flight
    for uid, view in runs.items():
        entry = out.setdefault(uid, {"versions": 0, "last_created_at": None})
        entry["state"] = "generating"
        entry.pop("error", None)
        entry["run"] = view
    return out


def _limit_raised_usd(user, config, raised):
    """The one-time increase of the user's limit now, for a look back at a
    year that Loore made in advance (utils/spend.limit_raised_now); 0 for
    everybody without one (*raised*: the ids of those who had one)."""
    from backend.utils.spend import limit_raised_now
    if user.id not in raised:
        return 0
    return limit_raised_now(user, config) / 1_000_000


def _period_spend_fields(user, config):
    from backend.utils.spend import (
        ceiling_period_start, counted_spend_microdollars)
    start = ceiling_period_start(user)
    if start is None:
        return {"spend_period_start": None, "spend_period_usd": None}
    return {
        "spend_period_start": iso_utc(start),
        "spend_period_usd": counted_spend_microdollars(
            user, config) / 1_000_000,
    }


@admin_bp.route("/users", methods=["GET"])
@login_required
@admin_required
def list_users():
    from backend.utils.spend import (
        get_user_spend_limit_usd, month_start, rolled_spend_carry,
        user_is_capped, users_with_makings_in_advance,
    )
    from backend.utils.approval import (
        approval_waived, counts_as_approved, held_as_spam, is_blocked)
    from backend.utils.trial_alerts import waits_for_approval

    config = current_app.config
    waived = approval_waived(config)
    now = datetime.utcnow()
    users = User.query.order_by(User.created_at.desc()).all()
    profile_status = _profile_status_map()
    intentions_status = _intentions_status_map()
    profile_backoff = _profile_backoff_map()
    purge_jobs = _latest_purge_jobs()
    raised = users_with_makings_in_advance()

    # Aggregate total (all-time) spending per user in a single query
    spending_rows = db.session.query(
        APICostLog.user_id,
        func.sum(APICostLog.cost_microdollars).label("total_microdollars")
    ).group_by(APICostLog.user_id).all()
    spending_map = {row.user_id: row.total_microdollars for row in spending_rows}

    # Month-to-date spending per user (drives the cap UI), one extra query
    month_rows = db.session.query(
        APICostLog.user_id,
        func.sum(APICostLog.cost_microdollars).label("month_microdollars")
    ).filter(APICostLog.created_at >= month_start(now)).group_by(
        APICostLog.user_id).all()
    month_map = {row.user_id: row.month_microdollars for row in month_rows}

    # Prompt-cache hit-rate per user, over conversation turns (#187/#189).
    # Unified across providers: cache_read_tokens holds the input SERVED from
    # cache — Anthropic cache reads AND OpenAI cached_tokens — and input_tokens
    # is the full prompt size, so hit-rate = served / total prompt input works
    # for both (cache_write_tokens likewise unifies Anthropic cache creation
    # and the OpenAI write subset, #286, but hit-rate only needs reads). Scoped to
    # request_type='conversation' so embeddings/transcription/profile/warm
    # don't dilute the denominator, and to turns since PROMPT_CACHE_SINCE
    # so pre-caching history doesn't either. NULLs are ignored by SUM.
    cache_rows = db.session.query(
        APICostLog.user_id,
        func.sum(APICostLog.cache_read_tokens).label("served"),
        func.sum(APICostLog.input_tokens).label("prompt_input"),
    ).filter(
        APICostLog.request_type == "conversation",
        APICostLog.created_at >= PROMPT_CACHE_SINCE,
    ).group_by(APICostLog.user_id).all()
    cache_map = {
        row.user_id: (row.served or 0, row.prompt_input or 0)
        for row in cache_rows
    }

    user_list = []
    for user in users:
        total_microdollars = spending_map.get(user.id, 0) or 0
        month_microdollars = month_map.get(user.id, 0) or 0
        cache_served, prompt_input = cache_map.get(user.id, (0, 0))
        cache_hit_rate = (
            cache_served / prompt_input if prompt_input > 0 else None
        )
        user_list.append({
            "id": user.id,
            "twitter_id": user.twitter_id,
            "username": user.username,
            "created_at": iso_utc(user.created_at),
            "accepted_terms_at": iso_utc(user.accepted_terms_at),
            # `approved`; payments off, an account the gate let in by
            # itself while they were on reads as waiting (#697).
            "approved": counts_as_approved(user, config),
            # Payments on (#697): the admin blocked it (Inactive otherwise
            # only means it has not come back since payments went on), or
            # the spam mark holds it (#713: not let in at its next visit).
            # Or the gate holds it for approval because the day's number
            # of new accounts was reached (utils/trial_alerts).
            **({"blocked": is_blocked(user),
                "held_as_spam": held_as_spam(user, config),
                "waits_for_approval": (waits_for_approval(user)
                                       and not is_blocked(user))}
               if waived else {}),
            "email": user.email,
            "plan": user.plan,
            "deactivated_at": iso_utc(user.deactivated_at),
            # Account deleted and in its grace period (#269): hidden.
            "deleted_at": iso_utc(user.deleted_at),
            "total_spending_usd": total_microdollars / 1_000_000,
            "current_month_spending_usd": month_microdollars / 1_000_000,
            # Prompt-cache hit-rate over conversation turns since
            # PROMPT_CACHE_SINCE: null when the user has no conversation
            # prompt input in that window. Raw sums included so the UI can
            # show the breakdown on hover.
            "cache_hit_rate": cache_hit_rate,
            "cache_served_tokens": cache_served,
            "cache_input_tokens": prompt_input,
            # Effective cap (per-user override if set, else the global default),
            # pre-fills the editable input. `spend_limit_is_override` lets the UI
            # distinguish a custom value from the inherited default.
            "spend_limit_usd": get_user_spend_limit_usd(user, config),
            "spend_limit_is_override": user.monthly_spend_limit_usd is not None,
            # Once, on top of the limit, in the month or period it is
            # counted over now: what a look back made in advance cost.
            "spend_limit_raised_usd": _limit_raised_usd(user, config, raised),
            "spend_blocked": user_is_capped(user, now),
            # The overflow of earlier months counted this month (#594),
            # next to current_month_spending_usd, which stays the real
            # spend. Rolled from the stored carry without writing it (a
            # query per user only before the month's first roll).
            "spend_carried_usd": rolled_spend_carry(user, config, now) / 1_000_000,
            # An account whose ceiling is counted per paid period
            # (spend.ceiling_period_start): the period's start and what
            # counts against the ceiling in it; null for the others.
            **_period_spend_fields(user, config),
            "profile_batch_pending": bool(user.profile_batch_pending),
            "profile_force_batch": bool(user.profile_force_batch),
            "prefilled_handle": user.prefilled_handle,
            "prefill_consent": user.prefill_consent,
            "prefill_consent_at": iso_utc(user.prefill_consent_at),
            "spam": bool(user.spam),
            "intentions": intentions_status.get(user.id),
            # Held by the refusal backoff after cut-off outputs (#368):
            # {state: "waiting"|"stopped", refusals, until} or null. The
            # Build profile button asks before overriding it.
            "profile_backoff": profile_backoff.get(user.id),
            # Latest data purge (#268), scheduled, running, done or
            # failed; null when there was none.
            "data_purge": _purge_job_json(purge_jobs.get(user.id)),
            "profile": profile_status.get(user.id) or {
                "versions": 0,
                "last_generation_type": None,
                "last_created_at": None,
                "state": ("generating" if user.profile_batch_pending
                          or user.profile_needs_full_regen else "none"),
                # Rebuild requested, nothing in flight, account inactive →
                # the seeder won't touch it until activation (see
                # _profile_status_map). A seed error outranks that.
                "waiting": ("inactive" if (user.profile_needs_full_regen
                                           and not user.profile_batch_pending
                                           and not user.profile_seed_error
                                           and not user.approved) else None),
                "seed_error": user.profile_seed_error or None,
            },
        })
    return jsonify({
        "users": user_list,
        # Start of the cache hit-rate window, for the column's tooltip.
        "cache_since": iso_utc(PROMPT_CACHE_SINCE),
        "allowed_plans": sorted(User.ALLOWED_PLANS),
        "per_user_limit_default_usd": config.get(
            "PER_USER_MONTHLY_LIMIT_USD") or 0,
    }), 200

@admin_bp.route("/users/<int:user_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_user_status(user_id):
    """Activate / Deactivate. While payments are on (#697) the Users tab
    offers Block / Unblock instead (block_user below), and this only for
    an account never approved: Activate by hand, as before (an "alpha"
    account then gets the alpha testers' free month, convert_if_alpha).
    Payments off, an account the gate let in by itself while they were on
    reads as waiting (approval.waiting_again); payments on, one the gate
    let in that the admin then marked as spam reads as not approved
    (approval.held_as_spam, #713). Activate approves either by hand, and
    the spam mark stays."""
    from backend.utils.approval import (
        approval_waived, approved_by_hand, counts_as_approved, is_blocked,
        never_approved)
    user = User.query.get_or_404(user_id)
    # Never approved before this press: it never used Loore (with COHORT_V1
    # and payments on it is offered the free period, not the alpha
    # testers' month: subscriptions.convert_if_alpha).
    was_waiting = never_approved(user)
    if user.approved and not counts_as_approved(user):
        approved_by_hand(user)
        user.approved_at = datetime.utcnow()
        db.session.commit()
        return jsonify({"message": "User status updated",
                        "approved": True}), 200
    user.approved = not user.approved  # Toggle the approved flag
    if not user.approved:
        # Record deactivation time (terms acceptance fields are preserved for audit)
        user.deactivated_at = datetime.utcnow()
    else:
        user.approved_at = datetime.utcnow()
        approved_by_hand(user)
        # An "alpha" account let in after the alpha free month was given
        # gets the same month (#438), unless it was never approved
        # (was_waiting) while free periods exist.
        from backend.utils.subscriptions import convert_if_alpha
        convert_if_alpha(user, was_waiting=was_waiting)
    db.session.commit()
    body = {"message": "User status updated", "approved": user.approved}
    if approval_waived():
        body["blocked"] = is_blocked(user)
    return jsonify(body), 200


@admin_bp.route("/users/<int:user_id>/block", methods=["POST"])
@login_required
@admin_required
def block_user(user_id):
    """Payments on (#697): Block or Unblock any account. Body
    {"block": true|false}. Block works on an account never approved too,
    without Activate (which would give the alpha free month); Unblock puts
    the account back exactly as it was (utils/approval.block, unblock).
    Nothing of its subscription is cancelled. 404 while payments are
    off: the Users tab has Deactivate / Activate then."""
    from backend.utils.approval import (
        approval_waived, block, is_blocked, unblock)
    if not approval_waived():
        return jsonify({"error": "Not found"}), 404
    user = User.query.get_or_404(user_id)
    data = request.get_json(silent=True)
    want = data.get("block") if isinstance(data, dict) else None
    if not isinstance(want, bool):
        return jsonify({"error": "block must be true or false."}), 400
    if user.id == current_user.id and want:
        return jsonify({"error": "You can't block your own account."}), 400
    if want:
        block(user)
    else:
        unblock(user)
    db.session.commit()
    return jsonify({"blocked": is_blocked(user),
                    "approved": bool(user.approved)}), 200

@admin_bp.route("/activity", methods=["GET"])
@login_required
@admin_required
def activity():
    """Per-user activity since activation for the Activity tab —
    writes / asks / voice per day, last seen, retention flags — measured
    directly, not via spend. ?days= (default 14, max 60)."""
    from backend.utils.activity import activity_report
    days = min(max(request.args.get("days", 14, type=int), 7), 60)
    return jsonify(activity_report(days=days)), 200


def _approve_with_prefill(user):
    """Payments on (#697; Peter, 2026-11-13): starting a pre-fill counts
    as the approval, so the account is ready at its owner's first sign-in
    (at the trial step). Not an account the admin blocked. No welcome
    email: the outreach is the admin's own."""
    from backend.utils.approval import (
        approval_waived, approved_by_hand, let_in)
    if not approval_waived():
        return
    if let_in(user, automatic=False):
        db.session.commit()
    elif user.approved and user.let_in_at is not None:
        # Let in by the gate earlier: the admin's pre-fill is an approval
        # (not an Activate: approved_by_hand_at stays as it was).
        approved_by_hand(user, by_admin=False)
        db.session.commit()


def _prefill_refusal_response(user):
    """A 400 carrying a refusal ``code`` (the admin panel shows it as a
    warning dialog) when a pre-fill or intentions run must not run for
    this account (#346), else None."""
    from backend.utils.privacy import prefill_refusal
    refusal = prefill_refusal(user)
    if refusal is None:
        return None
    code, message = refusal
    return jsonify({"error": message, "code": code}), 400


@admin_bp.route("/users/<int:user_id>/build_profile", methods=["POST"])
@login_required
@admin_required
def build_profile(user_id):
    """Force a from-scratch BATCH profile build regardless of the token
    gate (a few-thousand-token corpus the admin wants profiled anyway).
    Sets the full-regen flag (which _should_seed honours unconditionally
    and which makes the first chunk build at any size), pins the user to
    the batch path, and seeds immediately. Idempotent while a job is in
    flight.

    The refusal backoff (#368) still holds the seed — after a cut-off
    output the build waits, after two it is stopped — unless the JSON body
    has ``"force": true``, which the admin sends after confirming the
    dialog the Users tab shows for a held user. A saved version then ends
    the stop. A content-policy block's stop (refusal_backoff.policy_block_for)
    is lifted by nothing else: only this confirmed override sends the
    blocked request again."""
    user = User.query.get_or_404(user_id)
    # Same refusal as pre-fill: this button usually follows one (#346).
    # Checked here only: the seeder it dispatches also serves the user's
    # own imports, which a declined tweet seed must not block.
    refusal = _prefill_refusal_response(user)
    if refusal:
        return refusal
    force = bool((request.get_json(silent=True) or {}).get("force"))
    body, status = queue_profile_build(user, force)
    return jsonify(body), status


def queue_profile_build(user, force=False):
    """Build profile's work (the route above, also the letter screen's
    "Update the profile", utils/letter_drafts): a from-scratch batch
    build, or nothing while a batch step is in flight. The caller checked
    prefill_refusal. Returns (body, status)."""
    if user.profile_batch_pending:
        return {"message": "A batch step is already in flight.", "queued": False}, 200
    user.profile_needs_full_regen = True
    user.profile_force_batch = True
    db.session.commit()
    from backend.tasks.profile_batch import seed_profile_batch_for_user
    if force:
        # The one action that sends a content-policy-blocked profile
        # request again (Peter, 2026-11-04): the admin confirmed it.
        from backend.utils import refusal_backoff
        refusal_backoff.lift_policy_block(
            user.id, "profile_batch", refusal_backoff.PROFILE_REQUEST_TYPES)
        seed_profile_batch_for_user.delay(user.id, ignore_backoff=True)
    else:
        seed_profile_batch_for_user.delay(user.id)
    return {"message": "Batch profile build queued.", "queued": True,
            "force": force}, 202


@admin_bp.route("/users/<int:user_id>/infer_intentions", methods=["POST"])
@login_required
@admin_required
def infer_intentions_route(user_id):
    """Make the account's intentions list as the profile is made (A.167,
    utils/intentions_windows): its writing, tweets and private entries,
    read in windows by the model the profile's rule chooses, then one
    merge on the account's own model with the person's own versions of
    the list at their dates. Through the Batch API; the beat moves the
    run on, and the Users tab's Profile column shows it.

    Nothing of the person's is replaced, so nothing is asked: their own
    versions go into the merge, and a version they save while the merge
    is out is kept (the run's list is then not saved).

    JSON body (optional): cancel_pending: true — cancel this user's run
    under way (and any batch of the earlier one-call path) first.
    Returns 202 {"run_id", "run", "cancelled", "errors"}; 400 with the
    refusal's code for an account set to no AI or that declined the tweet
    seed; 409 {"error", "code"} when the run can't start ("intentions_
    running" while another is under way, with that run as ``run``, else
    "intentions_refused")."""
    user = User.query.get_or_404(user_id)
    refusal = _prefill_refusal_response(user)
    if refusal:
        return refusal
    data = request.get_json(silent=True) or {}
    if (data.get("mode") or "batch") != "batch":
        return jsonify({
            "error": ("Intentions are read in windows through the Batch "
                      "API; there is no synchronous run."),
            "code": "intentions_no_sync"}), 400
    from backend.tasks.intentions import cancel_pending_intentions
    from backend.utils import intentions_windows
    cancelled = {"cancelled": 0, "errors": []}
    if data.get("cancel_pending"):
        cancelled = cancel_pending_intentions(user.id)
    try:
        run = intentions_windows.start_run(user)
    except intentions_windows.Refused as e:
        db.session.rollback()
        body = {"error": str(e), "code": e.code, **cancelled}
        if e.run is not None:
            # The run already in flight (also one the letter screen
            # started at the same moment).
            body["run"] = intentions_windows.public_view(e.run)
        return jsonify(body), 409
    return jsonify({"run_id": run.id,
                    "run": intentions_windows.public_view(run),
                    **cancelled}), 202


@admin_bp.route("/users/<int:user_id>/cancel_intentions", methods=["POST"])
@login_required
@admin_required
def cancel_intentions_route(user_id):
    """Cancel this user's intentions run under way (its batches cancelled
    at the provider, best-effort: items already being processed may still
    bill) and any batch of the earlier one-call path still pending, so
    nothing of them is collected. Returns {"cancelled": n, "errors": [..]}."""
    User.query.get_or_404(user_id)
    from backend.tasks.intentions import cancel_pending_intentions
    result = cancel_pending_intentions(user_id)
    if not result["cancelled"]:
        return jsonify({**result, "message": "No intentions run is under way."}), 200
    return jsonify(result), 200


def _purge_job_json(job):
    if job is None:
        return None
    return {
        "id": job.id,
        "status": job.status,
        "source": job.source,
        # "hidden": the user's own request, which hid the writing at once
        # and deletes what it hid; "all": everything of the user's.
        "scope": job.scope,
        "requested_at": iso_utc(job.requested_at),
        "scheduled_for": iso_utc(job.scheduled_for),
        "started_at": iso_utc(job.started_at),
        "finished_at": iso_utc(job.finished_at),
        "attempts": job.attempts or 0,
        "counts": job.counts,
        "error": job.error,
        # An account deletion (#269), not only a data purge.
        "delete_account": bool(job.delete_account),
        # An admin's request still waiting out its grace period: the
        # Users row offers Undo (Peter, 2026-10-13). The user's own
        # request is theirs to restore.
        "undoable": job.status == "scheduled" and job.source == "admin",
    }


def _latest_purge_jobs():
    """{user_id: latest non-cancelled purge job} for the Users table."""
    from backend.models import UserDataPurge
    latest = db.session.query(func.max(UserDataPurge.id)).filter(
        UserDataPurge.status != "cancelled").group_by(UserDataPurge.user_id)
    return {j.user_id: j for j in UserDataPurge.query.filter(
        UserDataPurge.id.in_(latest)).all()}


@admin_bp.route("/users/<int:user_id>/purge_data", methods=["GET"])
@login_required
@admin_required
def purge_data_status(user_id):
    """The user's latest purge job (status, counts, error)."""
    from backend.models import UserDataPurge
    job = UserDataPurge.query.filter_by(user_id=user_id).order_by(
        UserDataPurge.id.desc()).first()
    return jsonify({"job": _purge_job_json(job)}), 200


@admin_bp.route("/users/<int:user_id>/purge_data", methods=["POST"])
@login_required
@admin_required
def purge_data_route(user_id):
    """Delete all of a user's writing (#268): mistaken pre-fills, opt-outs,
    erasure requests. The account itself stays.

    It works exactly like the user's own "Delete all my content" (Peter,
    2026-10-13: "it should definitely work the same as user doing
    themselves"): everything is hidden at once, the user sees the
    "Writing deleted" status bar and can restore it, the admin can undo
    it (``undo_deletion``), and it is deleted for good after the same
    grace period (PURGE_GRACE_DAYS).

    ``?dry_run=1`` returns what the purge would delete, change and keep,
    per table, and changes nothing. Otherwise the body must carry
    ``{"confirm_username": "<the user's username>"}``; the job row
    records who asked. Counts only, never content. AI and system
    accounts are refused (409), and so is a second request while one
    waits or runs (409): the user's own request keeps its date."""
    from backend.utils import user_purge
    user = User.query.get_or_404(user_id)
    reason = user_purge.purge_refusal(user)
    if reason:
        return jsonify({"error": f"Refused ({reason}): AI and system "
                                 "accounts are never purged.",
                        "code": "purge_refused", "reason": reason}), 409

    if request.args.get("dry_run") in ("1", "true"):
        counts = user_purge.purge_user_content(user.id, dry_run=True)
        return jsonify({"dry_run": True, "username": user.username,
                        "counts": counts,
                        "grace_days": user_purge.PURGE_GRACE_DAYS,
                        "job": _purge_job_json(user_purge.active_job(user.id))}), 200

    data = request.get_json(silent=True) or {}
    if (data.get("confirm_username") or "").strip() != user.username:
        return jsonify({"error": "Type the username to confirm.",
                        "code": "confirm_mismatch"}), 400

    job, created = user_purge.schedule_purge(
        user, requested_by_id=current_user.id, source="admin")
    if not created and job.delete_account:
        # The account itself is being deleted (#269): bringing that job
        # forward would delete the account, not only its data.
        return jsonify({"error": "This account is scheduled for deletion. "
                                 "Use Delete account to delete it now.",
                        "code": "account_deletion_scheduled",
                        "job": _purge_job_json(job)}), 409
    if not created:
        if job.status == "running":
            return jsonify({"error": "A purge of this account is already "
                                     "running.", "code": "already_running",
                            "job": _purge_job_json(job)}), 409
        # A request is already waiting (the user's own or an admin's): its
        # writing is hidden and its date stays. A second request would
        # change nothing the admin can see now.
        who = "an admin" if job.source == "admin" else "the user"
        return jsonify({"error": f"The content was already deleted by {who}. "
                                 "It is deleted forever on "
                                 f"{job.scheduled_for:%Y-%m-%d}.",
                        "code": "already_scheduled",
                        "job": _purge_job_json(job)}), 409
    logger.warning("Admin %s deleted the content of user %s (job %s, "
                   "restorable until %s)", current_user.id, user.id, job.id,
                   job.scheduled_for)
    return jsonify({"job": _purge_job_json(job)}), 202


@admin_bp.route("/users/<int:user_id>/delete_account", methods=["POST"])
@login_required
@admin_required
def delete_account_route(user_id):
    """Delete an account (#269): its data (the #268 purge) and then the
    account itself. Opt-outs, erasure requests, mistaken whitelists and
    pre-fills.

    It works like the user's own account deletion (Peter, 2026-10-13:
    "it should definitely work the same as user doing themselves"): the
    account is hidden at once and deleted for good after the same grace
    period; signing in until then offers the user a restore, and the
    admin can undo it (``undo_deletion``). The account's address gets
    the same notice as after the user's own request.

    ``?dry_run=1`` returns the purge's counts, the identity layer's and
    the blast radius (public writing, replies in other people's threads),
    and changes nothing. Otherwise the body must carry
    ``{"confirm_username": "<the user's username>"}``. Counts only, never
    content. AI and system accounts (409), the last admin (409) and an
    account whose deletion already waits (409) are refused."""
    from backend.utils import account_deletion, user_purge
    user = User.query.get_or_404(user_id)
    if user.id == current_user.id:
        # An admin's own account goes through the Account page, with its
        # confirmation and grace period, like everyone's.
        return jsonify({"error": "Delete your own account on the Account "
                                 "page.", "code": "own_account"}), 409
    refusal = account_deletion.deletion_refusal(user)
    if refusal:
        code, message = refusal
        return jsonify({"error": message, "code": code}), 409

    if request.args.get("dry_run") in ("1", "true"):
        dry = account_deletion.count_account_data(user.id)
        return jsonify({"dry_run": True, "username": user.username,
                        "has_email": bool(user.email),
                        "grace_days": account_deletion.ACCOUNT_DELETION_GRACE_DAYS,
                        "job": _purge_job_json(user_purge.active_job(user.id)),
                        **dry}), 200

    data = request.get_json(silent=True) or {}
    if (data.get("confirm_username") or "").strip() != user.username:
        return jsonify({"error": "Type the username to confirm.",
                        "code": "confirm_mismatch"}), 400
    try:
        job = account_deletion.schedule_account_deletion(
            user, requested_by_id=current_user.id, source="admin")
    except account_deletion.AccountDeletionRefused as e:
        return jsonify({"error": e.message, "code": e.code,
                        "job": _purge_job_json(
                            user_purge.active_job(user.id))}), 409
    logger.warning("Admin %s deleted account %s (job %s, restorable until "
                   "%s)", current_user.id, user_id, job.id, job.scheduled_for)
    if user.email:
        from backend.utils.email import send_account_deletion_scheduled_email
        send_account_deletion_scheduled_email(
            user.email, user.username,
            account_deletion.format_day(job.scheduled_for), by_admin=True)
    return jsonify({"job": _purge_job_json(job)}), 202


@admin_bp.route("/users/<int:user_id>/undo_deletion", methods=["POST"])
@login_required
@admin_required
def undo_deletion_route(user_id):
    """Undo an admin's waiting "Purge data" or "Delete account" (Peter,
    2026-10-13): what it hid shows again, as after the user's own
    restore. Body: ``{"job_id": <the job the Users row showed>}``, so a
    stale page cannot undo another request. The user's own request is
    theirs to restore (409), and a job that has started can no longer be
    undone (409)."""
    from backend.utils import account_deletion, user_purge
    job = user_purge.active_job(user_id)
    data = request.get_json(silent=True) or {}
    if job is None or (data.get("job_id") is not None
                       and data.get("job_id") != job.id):
        return jsonify({"error": "There is nothing to undo. Reload the "
                                 "Users table.", "code": "not_scheduled"}), 404
    if job.status != "scheduled":
        return jsonify({"error": "The deletion has started and can no longer "
                                 "be undone.", "code": "already_running",
                        "job": _purge_job_json(job)}), 409
    if job.source != "admin":
        return jsonify({"error": "The user asked for this deletion. Only "
                                 "they can restore it.", "code": "users_own",
                        "job": _purge_job_json(job)}), 409
    if job.delete_account:
        done = account_deletion.undo_admin_deletion(job.id, current_user.id)
    else:
        done = user_purge.undo_admin_purge(job.id, current_user.id)
    if not done:
        db.session.expire_all()
        return jsonify({"error": "The deletion changed meanwhile (it started, "
                                 "or the user restored it). Reload the Users "
                                 "table.", "code": "changed",
                        "job": _purge_job_json(
                            user_purge.active_job(user_id))}), 409
    logger.warning("Admin %s undid deletion job %s of user %s",
                   current_user.id, job.id, user_id)
    latest = _latest_purge_jobs().get(user_id)
    return jsonify({"job": _purge_job_json(latest)}), 200


@admin_bp.route("/unclaimed_accounts", methods=["GET"])
@login_required
@admin_required
def unclaimed_accounts_report():
    """The pre-filled accounts nobody claimed (#685): which the nightly
    run deletes now (dry run: would delete), which wait for their date,
    which are excluded, with the opened and deletion dates. Accounts
    someone used, and those opened before the sign-in record, as counts.
    Changes nothing; metadata only."""
    from backend.utils import unclaimed_accounts as ua
    from backend.utils.activity import LAST_SEEN_SINCE
    assessments = ua.report()
    days = ua.period_days()
    listed = [ua.assessment_json(a, days) for a in assessments
              if a.status in ("due", "waiting", "kept")]
    before = [a.user_id for a in assessments if a.status == "before_record"]
    return jsonify({
        "deletion_enabled": ua.deletion_enabled(),
        "period_days": ua.period_days(),
        "max_per_run": ua.MAX_DELETIONS_PER_RUN,
        "record_since": iso_utc(LAST_SEEN_SINCE),
        "accounts": listed,
        "used_count": sum(1 for a in assessments if a.status == "used"),
        "before_record": {"count": len(before), "ids": before},
    }), 200


@admin_bp.route("/users/<int:user_id>/unclaimed_keep", methods=["PUT"])
@login_required
@admin_required
def unclaimed_keep(user_id):
    """The admin's Keep on a pre-filled account nobody claimed (#685), e.g.
    when someone was promised more time. Body: {"until": "YYYY-MM-DD"
    (kept to the end of that day, UTC) | "forever" | null (cleared: the
    period applies again)}."""
    from backend.utils import unclaimed_accounts as ua
    user = User.query.get_or_404(user_id)
    data = request.get_json(silent=True) or {}
    try:
        until = ua.parse_until(data.get("until"))
    except (ValueError, AttributeError):
        return jsonify({"error": 'Give a date (YYYY-MM-DD), "forever", or '
                                 'nothing to clear.'}), 400
    ua.set_keep(user, until)
    logger.warning("Admin %s set the unclaimed-account Keep of user %s to %s",
                   current_user.id, user.id,
                   "forever" if until == ua.KEEP_FOREVER else until)
    return jsonify({"account": ua.assessment_json(ua.assess(
        user, datetime.utcnow(), config=current_app.config,
        active_job_ids=ua.active_job_user_ids()))}), 200


@admin_bp.route("/unclaimed_accounts/keep", methods=["POST"])
@login_required
@admin_required
def unclaimed_keep_many():
    """The admin's Keep on several pre-filled accounts at once (#685: the
    owner prepares and invites people in waves). Body: {"until":
    "YYYY-MM-DD" | "forever" | null, and either "user_ids": [ids] or
    "scope": "due" | "upcoming" (every account due now, or due and
    waiting, in the report at this moment)}. Returns the ids changed."""
    from backend.utils import unclaimed_accounts as ua
    data = request.get_json(silent=True) or {}
    try:
        until = ua.parse_until(data.get("until"))
    except (ValueError, AttributeError):
        return jsonify({"error": 'Give a date (YYYY-MM-DD), "forever", or '
                                 'nothing to clear.'}), 400
    scope = data.get("scope")
    ids = data.get("user_ids")
    if scope is not None and scope not in ua.BULK_SCOPES:
        return jsonify({"error": "scope must be due or upcoming."}), 400
    if scope is None and (not isinstance(ids, list) or not all(
            isinstance(i, int) for i in ids)):
        return jsonify({"error": "Give user_ids (a list of ids) or a "
                                 "scope."}), 400
    changed = ua.keep_many(until=until, user_ids=ids, scope=scope)
    logger.warning("Admin %s set the unclaimed-account Keep of users %s to "
                   "%s", current_user.id, changed,
                   "forever" if until == ua.KEEP_FOREVER else until)
    return jsonify({"user_ids": changed}), 200


@admin_bp.route("/signup_email", methods=["GET"])
@login_required
@admin_required
def get_signup_email_setting():
    """This admin's "Email me about new signups" setting (#715)."""
    return jsonify({"enabled": bool(current_user.notify_new_signups)}), 200


@admin_bp.route("/signup_email", methods=["PUT"])
@login_required
@admin_required
def set_signup_email_setting():
    """Turn this admin's "Email me about new signups" on or off (#715).
    Takes effect from the next signup; nothing else changes."""
    enabled = (request.get_json(silent=True) or {}).get("enabled")
    if not isinstance(enabled, bool):
        return jsonify({"error": "enabled must be true or false."}), 400
    current_user.notify_new_signups = enabled
    db.session.commit()
    return jsonify({"enabled": enabled}), 200


@admin_bp.route("/users/<int:user_id>/toggle_spam", methods=["POST"])
@login_required
@admin_required
def toggle_user_spam(user_id):
    """Flip the admin spam flag. Marking spam hides the row behind the
    Users-table eye toggle. While payments are on it also holds an
    account the admin did not approve by hand: it is never let in by the
    gate, and one let in already is not active from now on
    (utils/approval.held_as_spam, #713). Unmarking approves nothing."""
    user = User.query.get_or_404(user_id)
    user.spam = not bool(user.spam)
    db.session.commit()
    return jsonify({"message": "Spam flag updated", "spam": user.spam}), 200


# The admin sets a sign-in address only on an account nobody has signed
# into (activity.sign_in_status "never": a whitelisted or pre-filled
# account before its owner's first sign-in, or a waitlist signup whose
# link never arrived). Whoever holds the address signs in to the account,
# and admins never read users' content (Peter, 2026-10-01), so an account
# someone has used, or one older than the sign-in record ("unknown"),
# changes its address only through its owner's own confirmed change in
# Account settings.
EMAIL_SET_REFUSED_MESSAGE = (
    "Someone has signed in to this account, or it is older than Loore's "
    "sign-in record, so only its owner can change its email address, in "
    "Account settings.")


@admin_bp.route("/users/<int:user_id>/update_email", methods=["PUT"])
@login_required
@admin_required
def update_user_email(user_id):
    """Set (or, with an empty string, clear) the email of an account
    nobody has signed into. The one path that binds an address without
    the owner confirming it (#260): the admin vouches for it, e.g. to fix
    a mistyped waitlist address or to add the address of a pre-filled
    account so Activate & Welcome can reach the person. 409 with
    EMAIL_SET_REFUSED_MESSAGE for any other account."""
    from backend.utils.activity import sign_in_status
    data = request.get_json()
    email = data.get("email")
    if not isinstance(email, str):
        return jsonify({"error": "Email is required."}), 400
    # Lowercased like every other path that writes an address: sign-in and
    # the change flow look addresses up lowercased. Nobody confirms this
    # one, so a typo is only caught here: same validator as everywhere.
    email = email.strip().lower()
    if email and not is_valid_email(email):
        return jsonify({"error": "That is not a valid email address."}), 400
    user = User.query.get_or_404(user_id)
    if sign_in_status(user) != "never":
        return jsonify({"error": EMAIL_SET_REFUSED_MESSAGE,
                        "code": "account_signed_in"}), 409
    user.email = email or None
    # A change the user left pending must not replace the admin's address
    # when its link is confirmed later.
    user.pending_email = None
    user.email_change_token_hash = None
    user.email_change_expires_at = None
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "That email already belongs to another account."}), 409
    # Ids only: no address in the logs.
    logger.warning("Admin %s set the email of user %s", current_user.id,
                   user_id)
    return jsonify({"message": "Email updated", "email": user.email}), 200

@admin_bp.route("/users/<int:user_id>/update_plan", methods=["PUT"])
@login_required
@admin_required
def update_user_plan(user_id):
    data = request.get_json()
    plan = data.get("plan")
    if plan not in User.ALLOWED_PLANS:
        return jsonify({"error": f"Invalid plan. Allowed: {sorted(User.ALLOWED_PLANS)}"}), 400
    user = User.query.get_or_404(user_id)
    # The review level is set and removed only by `flask review-account`
    # (utils/review_account).
    if user.plan == User.TEST_PLAN:
        return jsonify({"error": "This is a review account. Its level is "
                                 "changed only with the flask "
                                 "review-account command."}), 409
    # The usage block follows the ceiling the new plan gives, as after a
    # limit edit.
    from backend.utils.spend import set_user_plan
    set_user_plan(user, plan, current_app.config)
    db.session.commit()
    return jsonify({"message": "Plan updated", "plan": user.plan}), 200

@admin_bp.route("/users/<int:user_id>/update_spend_limit", methods=["PUT"])
@login_required
@admin_required
def update_user_spend_limit(user_id):
    """Set a user's per-user monthly spend cap (USD) and immediately reconcile
    their block flag against current month-to-date spend: raising the limit
    above their spend unblocks them; lowering it at/below their spend blocks
    them. 0 = uncapped for this user, and clears the carry (#594): a month
    with no limit at some time carries nothing (set_user_spend_limit)."""
    from backend.utils.spend import set_user_spend_limit

    data = request.get_json() or {}
    raw = data.get("limit_usd")
    try:
        limit = float(raw)
    except (TypeError, ValueError):
        return jsonify({"error": "limit_usd must be a number."}), 400
    if limit < 0:
        return jsonify({"error": "limit_usd must be >= 0."}), 400

    user = User.query.get_or_404(user_id)
    state = set_user_spend_limit(user, limit, current_app.config)
    db.session.commit()
    return jsonify({
        "message": "Spend limit updated",
        "limit_usd": user.monthly_spend_limit_usd,
        "spend_blocked": state["blocked"],
        # What was spent, the part the limit was raised by included.
        "current_month_spending_usd": state["spend_usd"] + _limit_raised_usd(
            user, current_app.config, {user.id}),
        "spend_carried_usd": state["carried_usd"],
    }), 200


@admin_bp.route("/users/<int:user_id>/clear_spend_carry", methods=["POST"])
@login_required
@admin_required
def clear_user_spend_carry(user_id):
    """Forgive the overflow of earlier months counted this month (#594):
    the carry goes to 0 and the block follows this month's own spend.
    Cost records are not changed."""
    from backend.utils.spend import clear_spend_carry

    user = User.query.get_or_404(user_id)
    state = clear_spend_carry(user, current_app.config)
    db.session.commit()
    return jsonify({
        "message": "Carry cleared",
        "spend_blocked": state["blocked"],
        # What was spent, the part the limit was raised by included.
        "current_month_spending_usd": state["spend_usd"] + _limit_raised_usd(
            user, current_app.config, {user.id}),
        "spend_carried_usd": state["carried_usd"],
    }), 200

_UNRESOLVED_STATUS = {
    "not-in-archive": 404, "not-on-x": 404, "ambiguous": 409,
    "archive-error": 502, "x-error": 502,
}


class WhitelistRefused(Exception):
    """whitelist_x_handle could not prepare an account: ``body`` and
    ``status`` are the whitelist route's answer. ``holder``: the account
    that already holds the handle's X id, when that was the reason."""

    def __init__(self, body, status, holder=None):
        super().__init__(body.get("error"))
        self.body = body
        self.status = status
        self.holder = holder


def whitelist_x_handle(handle, x_lookup=False, payer_id=None,
                       existing_ok=False):
    """Create an account for an X handle ahead of its owner's first login
    (the whitelist route's work, also used by a first-letters invitation,
    utils/cohort.prepare_invited_account). Returns (user, resolved);
    raises WhitelistRefused. Commits the new account.

    The account carries the handle's numeric X id from creation, so the
    owner's X login finds it by id (X logins never match on handle — see
    auth.py). The id comes from ``resolve_x_id``: the Community Archive
    (free, exact username match), or one paid X API user read when
    *x_lookup* is set — which the admin panel only sends after the admin
    confirmed the spend in a dialog, per whitelist. That read is billed
    to the account it creates (*payer_id*, the admin's ledger, only when
    there is no account to bill).
    Created unapproved while payments are off: whitelisting starts the
    pre-fill workflow, not ends it — the account is pre-filled (and may be
    claimed by its owner meanwhile) before it is ready, and the admin
    approves it by hand once it is. While payments are on (#697),
    whitelisting counts as the approval: the account is ready at its
    owner's first sign-in, at the trial step.

    *existing_ok* (an invitation): a handle whose username is not
    available still has its X id resolved, so that an account that
    already holds that id is reported (WhitelistRefused.holder) rather
    than the username's error. The route keeps its order."""
    from backend.utils.x_identity import resolve_x_id, XIdUnresolved, log_user_read
    handle = (handle or "").strip().lstrip("@")
    if not handle:
        raise WhitelistRefused({"error": "Handle is required."}, 400)

    # Full username validation: format, length, reserved/protected names
    # (brand/founder/system), and case-insensitive uniqueness.
    error = validate_username(handle)
    if error and not existing_ok:
        raise WhitelistRefused({"error": error}, 400)

    try:
        # The paid read, if any, goes on the ledger of the account it finds
        # the id for (like that account's pre-fills) — which does not exist
        # yet, so the charge is deferred and billed below.
        resolved = resolve_x_id(handle, x_lookup=bool(x_lookup),
                                defer_cost=True)
    except XIdUnresolved as e:
        if e.paid_reads:
            log_user_read(payer_id, handle)  # no account to bill
        if error:
            raise WhitelistRefused({"error": error}, 400)
        body = {"error": e.message, "reason": e.reason}
        if e.reason in ("not-in-archive", "archive-error"):
            # The admin panel offers the paid X lookup in a dialog at this
            # point, with the price; the spend is decided per whitelist.
            from backend.utils import x_api
            body["x_lookup_cost_usd"] = x_api.COST_PER_USER_READ
        raise WhitelistRefused(body, _UNRESOLVED_STATUS[e.reason])

    holder = User.query.filter_by(twitter_id=resolved.x_id).first()
    if holder:
        if resolved.paid_reads:
            log_user_read(holder.id, handle)  # the read found their id
        raise WhitelistRefused({
            "error": f"That X account already has a Loore account: @{holder.username}.",
            "user_id": holder.id,
        }, 409, holder=holder)
    if error:
        if resolved.paid_reads:
            log_user_read(payer_id, handle)  # no account of ours to bill
        raise WhitelistRefused({"error": error}, 400)

    from backend.utils.new_accounts import person_account
    user = person_account(twitter_id=resolved.x_id, username=handle,
                          approved=False)
    from backend.utils.approval import let_in
    # Payments on (#697): approved now, no welcome email.
    let_in(user, automatic=False)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        # A concurrent whitelist (double submit) or signup took the handle
        # or the X id between the checks above and this insert.
        db.session.rollback()
        if resolved.paid_reads:
            log_user_read(payer_id, handle)  # no account of ours to bill
        raise WhitelistRefused({
            "error": "That handle or X account was just added by another request."}, 409)
    if resolved.paid_reads:
        log_user_read(user.id, handle)
    return user, resolved


@admin_bp.route("/whitelist", methods=["POST"])
@login_required
@admin_required
def whitelist_user():
    """Create an account for an X handle ahead of its owner's first login
    (whitelist_x_handle). Body: {"handle", "x_lookup"?: bool}."""
    data = request.get_json() or {}
    try:
        user, resolved = whitelist_x_handle(
            data.get("handle"), x_lookup=data.get("x_lookup"),
            payer_id=current_user.id)
    except WhitelistRefused as e:
        return jsonify(e.body), e.status
    return jsonify({
        "message": "User whitelisted successfully.",
        "source": resolved.source,
        # Who the id belongs to, as the source spells it, so the admin can
        # see the match — not just an opaque number.
        "matched": {"username": resolved.username,
                    "display_name": resolved.display_name},
        "user": {
            "id": user.id,
            "username": user.username,
            "twitter_id": user.twitter_id,
            "approved": user.approved,
            "accepted_terms_at": user.accepted_terms_at,  # Will be null.
            "email": user.email
        }
    }), 201


def _welcome_destination():
    """Where the welcome email's link lands: /welcome, or the page inside
    Loore the admin named as `next_url` (#704; none by default). A value
    that is not such a page is dropped, as in every sign-in."""
    from backend.utils.destination import safe_destination
    body = request.get_json(silent=True) or {}
    named = body.get("next_url") if isinstance(body, dict) else None
    return safe_destination(named) or "/welcome"


@admin_bp.route("/users/<int:user_id>/activate_and_welcome", methods=["POST"])
@login_required
@admin_required
def activate_and_welcome(user_id):
    user = User.query.get_or_404(user_id)

    if not user.email:
        return jsonify({"error": "User has no email address. Add one first."}), 400

    # Generate magic link pointing to /welcome (30-day expiry)
    welcome_max_age = 30 * 24 * 3600  # 30 days in seconds
    landing = _welcome_destination()

    # Approve the user
    from backend.utils.approval import approved_by_hand, never_approved
    was_waiting = never_approved(user)
    user.approved = True
    user.approved_at = datetime.utcnow()
    # By hand (#697): not let in by the gate, not waiting for Unblock.
    approved_by_hand(user)
    # An "alpha" account let in after the alpha free month was given gets
    # the same month (#438), unless it was never approved (was_waiting)
    # while free periods exist: then the free period.
    from backend.utils.subscriptions import convert_if_alpha
    convert_if_alpha(user, was_waiting=was_waiting)
    # The invited person gets the link's 30 days to come, whatever else
    # happens to sign-in links meanwhile: a pre-filled account nobody has
    # claimed is not deleted before then (#685). Never moves a Keep the
    # admin set earlier.
    from backend.utils.unclaimed_accounts import keep_at_least
    keep_at_least(user, user.approved_at + timedelta(seconds=welcome_max_age))
    db.session.commit()
    try:
        token = generate_magic_link_token(
            user.email, next_url=landing, max_age=welcome_max_age
        )
        token_h = hash_token(token)

        # A link of its own, valid until used or expired: sign-in links
        # asked for the address later leave it working.
        from backend.utils.sign_in_links import record_link
        record_link(user.email, token_h, welcome_max_age, user.id)

        # On the configured address, as every sign-in link.
        frontend_url = current_app.config.get("FRONTEND_URL", "").rstrip("/")
        magic_link_url = f"{frontend_url}/auth/magic-link/verify?token={token}"

        send_welcome_email(user.email, magic_link_url, user_id=user.id)
    except Exception:
        logger.exception("Failed to send welcome email to user %s", user_id)
        return jsonify({
            "message": "User approved but welcome email failed to send.",
            "approved": True,
            "email_sent": False,
        }), 200

    return jsonify({
        "message": "User approved and welcome email sent.",
        "approved": True,
        "email_sent": True,
    }), 200


@admin_bp.route("/users/<int:user_id>/prefill", methods=["POST"])
@login_required
@admin_required
def prefill_from_community_archive(user_id):
    """Bootstrap a (typically whitelisted, not-yet-signed-in) account with its
    public tweets from the Community Archive, then queue a BATCH profile
    build. Body: {"handle": "...", "include_replies": bool,
    "force_parquet": bool}; handle defaults to the user's username.
    force_parquet reads the archive's latest export only: with an API key
    the pre-fill reads the export first and then the newer tweets through
    the API (#712), and force_parquet leaves out the API part. Returns
    {"task_id"} — poll /admin/prefill/status/<task_id>."""
    user = User.query.get_or_404(user_id)
    refusal = _prefill_refusal_response(user)
    if refusal:
        return refusal
    data = request.get_json() or {}
    handle = (data.get("handle") or user.username or "").strip().lstrip("@")
    if not handle:
        return jsonify({"error": "Handle is required."}), 400
    task = start_ca_prefill(
        user, handle, include_replies=bool(data.get("include_replies", True)),
        force_parquet=bool(data.get("force_parquet", False)))
    return jsonify({"task_id": task.id, "handle": handle}), 202


def start_ca_prefill(user, handle, include_replies=True, force_parquet=False):
    """Pre-fill from CA's work (the route above, also the letter screen's
    "Bring in the newest tweets", utils/letter_drafts): the approval a
    pre-fill counts as, then the task. The caller checked
    prefill_refusal. Returns the task's AsyncResult."""
    _approve_with_prefill(user)
    from backend.tasks.imports import prefill_community_archive
    return prefill_community_archive.delay(user.id, handle, {
        "include_replies": include_replies,
        "force_parquet": force_parquet,
    })


@admin_bp.route("/prefill/check", methods=["GET"])
@login_required
@admin_required
def prefill_check():
    """Archive coverage for ?handle= before paying for a pre-fill:
    exact archived count, retweets / replies / originals, est. tokens,
    ingestion path, which source the import would read, and how many of
    the tweets ?user_id= already has (re-runs dedup on twitter:<id>)."""
    from backend.models import Node
    from backend.utils import community_archive as ca
    from backend.tasks.imports import snapshot_dir_for
    handle = (request.args.get("handle") or "").strip().lstrip("@")
    if not handle:
        return jsonify({"error": "Handle is required."}), 400
    config = current_app.config
    try:
        summary = ca.coverage_summary(handle, snapshot_dir=snapshot_dir_for(config))
    except ca.CommunityArchiveError as e:
        # Written for the admin (e.g. two archive accounts share the
        # handle), like XApiError below
        return jsonify({"error": str(e)}), 502
    except Exception as e:  # network / provider errors → readable, not a 500
        current_app.logger.warning(
            "Community Archive check failed for @%s: %s",
            handle, describe_exception(e))
        return jsonify({"error": "Community Archive lookup failed "
                                 f"({type(e).__name__})."}), 502
    if summary is None:
        return jsonify({"error": f"@{handle} is not in the Community Archive."}), 404
    # The pre-fill reads the latest export first, then only the newer
    # tweets from API v1 (_prefill_export_then_newer, #712).
    summary["import_source"] = "export, then newer tweets via api-v1"
    # The first step of the provisional ladder: what a fresh account must
    # hold for the seeder to build anything at all.
    from backend.utils.chunk_plan import next_build_threshold
    summary["profile_threshold_tokens"] = next_build_threshold(0)
    user_id = request.args.get("user_id", type=int)
    if user_id:
        summary["already_imported"] = Node.query.filter(
            Node.human_owner_id == user_id, Node.origin == "twitter",
            Node.deleted_at.is_(None)).count()
    return jsonify(summary), 200


@admin_bp.route("/prefill/x/check", methods=["GET"])
@login_required
@admin_required
def prefill_x_check():
    """What a paid X-API pull for ?handle= would get: the account's
    lifetime tweet_count, whether it's protected, how many posts the
    timeline endpoint can actually serve (min(3200, tweet_count), further
    bounded by ?max_tweets=), and the pay-per-use cost of that pull.
    Costs one user read (~$0.01) itself."""
    from backend.models import Node
    from backend.utils import x_api
    handle = (request.args.get("handle") or "").strip().lstrip("@")
    if not handle:
        return jsonify({"error": "Handle is required."}), 400
    config = current_app.config
    creds = (config.get("TWITTER_API_KEY"), config.get("TWITTER_API_SECRET"))
    try:
        account = x_api.lookup_user(handle, creds)
    except x_api.XApiError as e:
        return jsonify({"error": str(e)}), 502
    except Exception as e:
        current_app.logger.warning("X API check failed for @%s: %s",
                                   handle, describe_exception(e))
        return jsonify({"error": "X API lookup failed "
                                 f"({type(e).__name__})."}), 502
    # The lookup itself is billable: log it against the target user when
    # given, else the admin doing the check.
    user_id = request.args.get("user_id", type=int)
    from backend.models import APICostLog
    db.session.add(APICostLog(
        user_id=user_id or current_user.id, model_id="x-api/user-lookup",
        request_type="x_prefill_check", request_ref=f"@{handle}"[:64],
        input_tokens=0, output_tokens=0,
        cost_microdollars=x_api.cost_microdollars(0, user_reads=1)))
    db.session.commit()
    if account is None:
        return jsonify({"error": f"@{handle} is not on X (suspended, renamed, or never existed)."}), 404
    requested = request.args.get("max_tweets", type=int)
    fetchable = 0 if account["protected"] else x_api.fetchable(account["tweet_count"], requested)
    summary = {
        **account,
        "timeline_cap": x_api.TIMELINE_CAP,
        "fetchable": fetchable,
        "est_cost_usd": x_api.estimate_cost(fetchable),
        "profile_threshold_tokens": 10000,
    }
    if user_id:
        summary["already_imported"] = Node.query.filter(
            Node.human_owner_id == user_id, Node.origin == "twitter",
            Node.deleted_at.is_(None)).count()
    return jsonify(summary), 200


@admin_bp.route("/users/<int:user_id>/prefill-x", methods=["POST"])
@login_required
@admin_required
def prefill_from_x_api(user_id):
    """Paid pre-fill straight from the X API. Body: {"handle", "max_tweets",
    "include_replies"}; max_tweets is clamped to the timeline cap here and
    to the account's tweet_count in the task. Returns {"task_id"} — poll
    /admin/prefill/status/<task_id> (same shape as the CA pre-fill)."""
    from backend.utils import x_api
    user = User.query.get_or_404(user_id)
    refusal = _prefill_refusal_response(user)
    if refusal:
        return refusal
    data = request.get_json() or {}
    handle = (data.get("handle") or user.username or "").strip().lstrip("@")
    if not handle:
        return jsonify({"error": "Handle is required."}), 400
    try:
        raw = data.get("max_tweets")
        max_tweets = x_api.TIMELINE_CAP if raw in (None, "") else int(raw)
    except (TypeError, ValueError):
        return jsonify({"error": "max_tweets must be a number."}), 400
    max_tweets = x_api.fetchable(x_api.TIMELINE_CAP, max_tweets)
    if max_tweets <= 0:
        return jsonify({"error": "max_tweets must be positive."}), 400
    _approve_with_prefill(user)
    from backend.tasks.imports import prefill_x_api
    task = prefill_x_api.delay(user.id, handle, {
        "max_tweets": max_tweets,
        "include_replies": bool(data.get("include_replies", True)),
    })
    return jsonify({"task_id": task.id, "handle": handle, "max_tweets": max_tweets}), 202


@admin_bp.route("/prefill/status/<task_id>", methods=["GET"])
@login_required
@admin_required
def prefill_status(task_id):
    """Same shape as /import/status/<task_id> plus a ``stage``
    ("fetching" | "importing"); no owner check — the admin isn't the
    target user."""
    from backend.celery_app import celery
    task = celery.AsyncResult(task_id)
    info = task.info if isinstance(task.info, dict) else {}
    base = {"task_id": task_id, "done": 0, "total": None,
            "stage": info.get("stage"), "result": None, "error": None}
    if task.state == "PROGRESS":
        return jsonify({**base, "status": "running",
                        "done": info.get("done", 0),
                        "total": info.get("total")}), 200
    if task.state == "SUCCESS":
        return jsonify({**base, "status": "completed",
                        "done": info.get("total"), "total": info.get("total"),
                        "result": {k: v for k, v in info.items()
                                   if k != "user_id"}}), 200
    if task.state == "FAILURE":
        return jsonify({**base, "status": "failed",
                        "error": str(task.info) if task.info
                        else "Pre-fill failed"}), 200
    return jsonify({**base, "status": "queued"}), 200


@admin_bp.route("/spend", methods=["GET"])
@login_required
@admin_required
def spend_status():
    """Month-to-date API spend + limit status (issue #85)."""
    from backend.models import SpendAlert
    from backend.utils.spend import (
        get_month_spend_microdollars, parse_thresholds,
    )

    config = current_app.config
    now = datetime.utcnow()
    month = now.strftime("%Y-%m")

    total = get_month_spend_microdollars(config, now=now)
    anthropic = get_month_spend_microdollars(config, provider="anthropic", now=now)
    openai = get_month_spend_microdollars(config, provider="openai", now=now)

    limit_usd = config.get("ANTHROPIC_SPEND_LIMIT_USD") or 0
    alerts = SpendAlert.query.filter_by(month=month).order_by(
        SpendAlert.threshold).all()

    return jsonify({
        "month": month,
        "total_usd": total / 1_000_000,
        "anthropic_usd": anthropic / 1_000_000,
        "openai_usd": openai / 1_000_000,
        "limit_usd": limit_usd,
        "limit_fraction_used": (
            (anthropic / 1_000_000) / limit_usd if limit_usd > 0 else None
        ),
        "per_user_limit_usd": config.get("PER_USER_MONTHLY_LIMIT_USD") or 0,
        "users_blocked_this_month": User.query.filter_by(
            spend_blocked_month=month).count(),
        "thresholds": parse_thresholds(config.get("SPEND_ALERT_THRESHOLDS")),
        "alerts_fired": [
            {
                "threshold": a.threshold,
                "spend_usd": a.spend_usd,
                "at": iso_utc(a.created_at),
            }
            for a in alerts
        ],
    }), 200


@admin_bp.route("/feedback", methods=["GET"])
@login_required
@admin_required
def list_feedback():
    """List user feedback submitted via the LLM tool (issue #158)."""
    from backend.models import UserFeedback

    status = request.args.get("status")
    query = UserFeedback.query
    if status:
        query = query.filter_by(status=status)
    items = query.order_by(UserFeedback.created_at.desc()).limit(500).all()

    return jsonify({"feedback": [
        {
            "id": f.id,
            "user_id": f.user_id,
            "username": f.user.username if f.user else None,
            "content": f.get_content(),
            "category": f.category,
            "source": f.source,
            "status": f.status,
            "created_at": iso_utc(f.created_at),
        }
        for f in items
    ]}), 200


@admin_bp.route("/feedback/<int:feedback_id>", methods=["PUT"])
@login_required
@admin_required
def update_feedback_status(feedback_id):
    from backend.models import UserFeedback

    feedback = UserFeedback.query.get_or_404(feedback_id)
    status = (request.get_json() or {}).get("status")
    if status not in ("new", "reviewed", "done"):
        return jsonify({"error": "Invalid status"}), 400
    feedback.status = status
    db.session.commit()
    return jsonify({"id": feedback.id, "status": feedback.status}), 200


# ---------------------------------------------------------------------------
# Polls — the admin side of the dev-update channel (#207). The admin sees
# ONLY responses the user explicitly sent (opt-in 2); drafts, failures and
# declines stay private to the user (declined/pending appear as counts only).
# ---------------------------------------------------------------------------

@admin_bp.route("/polls", methods=["POST"])
@login_required
@admin_required
def create_poll():
    from backend.models import Poll

    data = request.get_json() or {}
    question = (data.get("question") or "").strip()
    if not question:
        return jsonify({"error": "Question is required."}), 400

    # Which model drafts answers, and what data it may read (#207). Both
    # are frozen at creation and shown to users before opt-in 1.
    model_id = data.get("model_id") or current_app.config.get(
        "DEFAULT_LLM_MODEL")
    supported = current_app.config.get("SUPPORTED_MODELS", {})
    if model_id not in supported:
        return jsonify({"error": f"Unsupported model: {model_id}"}), 400
    # A poll drafts answers the way a reply does: only a chat model, the
    # rule every chat picker and reply route applies (is_chat_model).
    from backend.utils.llm_nodes import is_chat_model
    if not is_chat_model(model_id):
        why = ("deprecated" if supported[model_id].get("deprecated")
               else "for Read only")
        return jsonify({"error": f"{model_id} is {why}"}), 400
    data_source = data.get("data_source") or "derived"
    if data_source not in Poll.DATA_SOURCES:
        return jsonify({"error": f"Invalid data_source. Allowed: "
                                 f"{list(Poll.DATA_SOURCES)}"}), 400

    # Optional audience (#411): usernames; empty or absent = everyone.
    audience, unknown = [], []
    usernames = data.get("audience_usernames") or []
    if not isinstance(usernames, list):
        return jsonify({"error": "audience_usernames must be a list."}), 400
    for name in usernames:
        name = str(name).strip().lstrip("@")
        if not name:
            continue
        user = User.query.filter_by(username=name).first()
        if user is None:
            unknown.append(name)
        elif user.id not in audience:
            audience.append(user.id)
    if usernames and not audience and not unknown:
        # A filled field with no usable name must not become "everyone".
        return jsonify({"error": "No usernames in the audience field."}), 400
    if unknown:
        return jsonify({"error": "No such user: " + ", ".join(unknown)}), 400

    poll = Poll(question=question, created_by=current_user.id,
                model_id=model_id, data_source=data_source,
                audience_user_ids=audience or None)
    db.session.add(poll)
    db.session.commit()
    return jsonify({"id": poll.id, "question": poll.question,
                    "model_id": poll.model_id,
                    "data_source": poll.data_source,
                    "audience_size": len(audience),
                    "created_at": iso_utc(poll.created_at)}), 201


@admin_bp.route("/polls", methods=["GET"])
@login_required
@admin_required
def list_polls():
    from backend.models import Poll, PollResponse

    counts = {}
    rows = db.session.query(
        PollResponse.poll_id, PollResponse.status,
        func.count(PollResponse.id)
    ).group_by(PollResponse.poll_id, PollResponse.status).all()
    for poll_id, status, n in rows:
        counts.setdefault(poll_id, {})[status] = n

    all_polls = Poll.query.order_by(Poll.created_at.desc()).all()
    audience_ids = {i for p in all_polls for i in (p.audience_user_ids or [])}
    names = dict(db.session.query(User.id, User.username).filter(
        User.id.in_(audience_ids)).all()) if audience_ids else {}

    return jsonify({
        # The app-wide default, so the create-poll selector can preselect
        # a CONCRETE model instead of an ambiguous "default" option.
        "default_model_id": current_app.config.get("DEFAULT_LLM_MODEL"),
        "polls": [
        {
            "id": p.id,
            "question": p.question,
            "model_id": p.model_id,
            "data_source": p.data_source,
            # Who it goes to (#411): usernames only, never content.
            "audience": ([names.get(i) for i in p.audience_user_ids]
                         if p.audience_user_ids else None),
            "created_at": iso_utc(p.created_at),
            "closed_at": iso_utc(p.closed_at),
            "sent_count": counts.get(p.id, {}).get("sent", 0),
            "declined_count": counts.get(p.id, {}).get("declined", 0),
        }
        for p in all_polls
    ]}), 200


@admin_bp.route("/polls/<int:poll_id>/responses", methods=["GET"])
@login_required
@admin_required
def list_poll_responses(poll_id):
    from backend.models import Poll, PollResponse

    poll = Poll.query.get_or_404(poll_id)
    responses = PollResponse.query.filter_by(
        poll_id=poll.id, status="sent").order_by(
        PollResponse.sent_at.asc()).all()
    return jsonify({
        "poll": {"id": poll.id, "question": poll.question},
        "responses": [
            {
                "id": r.id,
                "username": r.user.username if r.user else None,
                "content": r.get_content(),
                "llm_drafted": r.generated_by is not None,
                "sent_at": iso_utc(r.sent_at),
            }
            for r in responses
        ],
    }), 200


@admin_bp.route("/polls/<int:poll_id>/close", methods=["POST"])
@login_required
@admin_required
def close_poll(poll_id):
    from backend.models import Poll

    poll = Poll.query.get_or_404(poll_id)
    if poll.closed_at is None:
        poll.closed_at = datetime.utcnow()
        db.session.commit()
    return jsonify({"id": poll.id, "closed_at": iso_utc(poll.closed_at)}), 200


@admin_bp.route("/voice-timing", methods=["GET"])
@login_required
@admin_required
def voice_timing_all():
    """Where every user's voice-turn wait goes (#371): per-stage medians
    over all turns and per user, plus the turns themselves (timings,
    lengths and the model; no content). ?days= (1-7, default 7: records
    live 7 days) and ?limit= (turns, default 200)."""
    from backend.utils import voice_timing
    days = min(max(request.args.get("days", 7, type=int), 1), 7)
    limit = min(max(request.args.get("limit", 200, type=int), 1),
                voice_timing.ALL_TURNS)
    turns = voice_timing.recent_turns_all(time.time() - days * 86400,
                                          limit)
    names = dict(db.session.query(User.id, User.username).filter(
        User.id.in_({user_id for user_id, _ in turns})).all()) \
        if turns else {}
    records, by_user = [], {}
    for user_id, node_id in turns:
        rec = voice_timing.record(node_id)
        rec["user_id"] = user_id
        rec["username"] = names.get(user_id)
        records.append(rec)
        by_user.setdefault(user_id, []).append(rec)
    users = sorted(({
        "user_id": user_id,
        "username": names.get(user_id),
        "turns": len(recs),
        "median": voice_timing.medians(recs),
    } for user_id, recs in by_user.items()),
        key=lambda u: -u["turns"])
    return jsonify({
        "days": days,
        "stages": {name: f"{start} -> {end}" for name, start, end
                   in voice_timing.STAGES + voice_timing.TAP_STAGES},
        "median": voice_timing.medians(records),
        "users": users,
        "turns": records,
    }), 200


# ── Subscriptions and discount codes (#438) ─────────────────────────────
# 404 while PAYMENTS_ENABLED is off. The list shows the state Loore keeps
# (level, status, dates), never payment details: those stay at Stripe.

def _payments_off():
    from backend.utils.subscriptions import payments_enabled
    return not payments_enabled()


@admin_bp.route("/subscriptions", methods=["GET"])
@login_required
@admin_required
def list_subscriptions():
    if _payments_off():
        abort(404)
    users = User.query.filter(or_(
        User.stripe_customer_id.isnot(None),
        User.subscription_status != "none",
        User.alpha_free_granted_at.isnot(None))).order_by(User.id).all()
    rows = [{
        "user_id": u.id,
        "username": u.username,
        "plan": u.plan,
        "level": u.subscription_level,
        "status": u.subscription_status,
        "current_period_end": iso_utc(u.subscription_period_end),
        "trial_end": iso_utc(u.subscription_trial_end),
        "cancel_at_period_end": bool(u.subscription_cancel_at_period_end),
        "trial_used": bool(u.subscription_trial_used),
        # Live at Stripe but giving nothing: past its grace days, or
        # withdrawn ("dispute", "refund").
        "access": bool(u.subscription_grants_access),
        "revoked": u.subscription_revoked,
        # The alpha free month: given (an alpha tester), and its dates.
        "alpha_tester": bool(u.is_alpha_tester),
        "free_month_start": iso_utc(u.alpha_free_start),
        "free_month_until": iso_utc(u.alpha_free_until),
    } for u in users]
    return jsonify({"subscriptions": rows}), 200


def _code_row(code, now):
    from backend.utils.discount_codes import uses
    return {
        "id": code.id,
        "code": code.code,
        "max_uses": code.max_uses,
        "uses": uses(code),
        "expires_at": iso_utc(code.expires_at),
        # The last day the code works (it stops at the end of it, UTC).
        "expires_on": ((code.expires_at - timedelta(seconds=1)).strftime(
            "%Y-%m-%d") if code.expires_at else None),
        "note": code.note,
        "active": bool(code.active),
        "created_at": iso_utc(code.created_at),
    }


@admin_bp.route("/discount-codes", methods=["GET"])
@login_required
@admin_required
def list_discount_codes():
    from backend.models import DiscountCode
    if _payments_off():
        abort(404)
    now = datetime.utcnow()
    codes = DiscountCode.query.order_by(DiscountCode.id.desc()).all()
    return jsonify({"codes": [_code_row(c, now) for c in codes]}), 200


@admin_bp.route("/discount-codes", methods=["POST"])
@login_required
@admin_required
def create_discount_code():
    """Body: {code?, max_uses?, expires_at? ("YYYY-MM-DD", UTC, the code
    works until the end of that day), note?}. An empty code is generated."""
    from backend.utils.discount_codes import create_code
    if _payments_off():
        abort(404)
    data = request.get_json(silent=True) or {}
    max_uses = data.get("max_uses")
    expires_at = None
    try:
        max_uses = int(max_uses) if max_uses not in (None, "") else None
        raw = (data.get("expires_at") or "").strip()
        if raw:
            expires_at = datetime.strptime(raw[:10], "%Y-%m-%d") + \
                timedelta(days=1)
    except (TypeError, ValueError):
        return jsonify({"error": "Max uses is a number and the expiry a "
                                 "date (YYYY-MM-DD)."}), 400
    note = (data.get("note") or "").strip()[:255]
    try:
        code = create_code(code=(data.get("code") or "").strip() or None,
                           max_uses=max_uses, expires_at=expires_at,
                           note=note, created_by_id=current_user.id)
    except ValueError as e:
        db.session.rollback()
        return jsonify({"error": str(e)}), 400
    return jsonify({"code": _code_row(code, datetime.utcnow())}), 201


@admin_bp.route("/discount-codes/<int:code_id>", methods=["PATCH"])
@login_required
@admin_required
def update_discount_code(code_id):
    """Body: {active: bool}: switch a code off (or on again)."""
    from backend.models import DiscountCode
    if _payments_off():
        abort(404)
    code = DiscountCode.query.get_or_404(code_id)
    data = request.get_json(silent=True) or {}
    if "active" in data:
        code.active = bool(data["active"])
    db.session.commit()
    return jsonify({"code": _code_row(code, datetime.utcnow())}), 200


# ── Referrals (#439) ────────────────────────────────────────────────────
# Who invited whom, and the free week each side got. Admins only, 404
# while PAYMENTS_ENABLED is off. Names and dates; no payment details.

@admin_bp.route("/referrals", methods=["GET"])
@login_required
@admin_required
def list_referrals():
    """Every invite (#439) with its state, and what came of a used one;
    then the referrals made through the reusable link invites replaced.
    Who an invite was for is not listed: that is the inviter's, and it is
    deleted when the invite ends."""
    from backend.models import Invite, Referral
    if _payments_off():
        abort(404)
    referrals = Referral.query.order_by(Referral.id.desc()).all()
    by_invite = {r.invite_id: r for r in referrals if r.invite_id}
    invites = Invite.query.order_by(Invite.id.desc()).all()
    ids = {r.inviter_id for r in referrals} | {r.friend_id for r in referrals}
    ids |= {i.inviter_id for i in invites}
    ids.discard(None)
    users = {u.id: u for u in User.query.filter(User.id.in_(ids)).all()} \
        if ids else {}

    def name(user_id):
        user = users.get(user_id)
        return user.username if user else None

    def row(invite, r):
        friend = users.get(r.friend_id) if r else None
        out = {
            "id": f"i{invite.id}" if invite else f"r{r.id}",
            # None: the account was deleted since.
            "inviter": name(invite.inviter_id if invite else r.inviter_id),
            # "open", "used", "withdrawn", "expired"; None: a referral
            # through the reusable link.
            "invite_state": invite.state if invite else None,
            "invite_kind": invite.kind if invite else None,
            "created_at": iso_utc(invite.created_at if invite
                                  else r.created_at),
            "friend": name(r.friend_id) if r else None,
            "friend_approved": bool(friend.approved) if friend else None,
            "rewarded_at": iso_utc(r.rewarded_at) if r else None,
        }
        for key in ("inviter_reward", "inviter_credit_cents",
                    "inviter_credit_currency", "friend_reward",
                    "friend_credit_cents", "friend_credit_currency"):
            out[key] = getattr(r, key) if r else None
        return out

    rows = [row(i, by_invite.get(i.id)) for i in invites]
    rows += [row(None, r) for r in referrals if not r.invite_id]
    # What each side gets now (utils/referrals.referral_credit): the table
    # says it, and it is the amount to give by hand for a "failed" one.
    from backend.utils.referrals import referral_credit
    cents, currency = referral_credit()
    return jsonify({"referrals": rows,
                    "credit": {"cents": cents, "currency": currency}}), 200
