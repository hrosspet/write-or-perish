import json
from datetime import datetime
from flask_login import UserMixin
import logging
from sqlalchemy import and_, event, or_
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import validates
from backend.extensions import db
from backend.utils.encryption import (
    encrypt_content, decrypt_content, dek_of, encrypt_with_dek,
    is_encrypted, is_encryption_enabled)
from backend.utils import language_marks, tool_record
from backend.utils.review_account import TEST_PLAN as _REVIEW_LEVEL

logger = logging.getLogger(__name__)


def _default_plan():
    """A new account's plan: "alpha" as always, or "free" while the Beta's
    rules apply (PAYMENTS_ENABLED, #438, or FREE_PERIODS_ENABLED with
    COHORT_V1 before the payment provider is live:
    utils/subscriptions.beta_rules_apply), where a free period or a
    subscription gives what alpha gave. Read when the row is inserted; no
    app context (a bare script) keeps "alpha"."""
    try:
        from flask import current_app, has_app_context
        if has_app_context():
            from backend.utils.subscriptions import beta_rules_apply
            if beta_rules_apply(current_app.config):
                return "free"
    except Exception:  # noqa: BLE001 - never fail an insert over this
        pass
    return "alpha"


def _alpha_month_kept_open_now():
    """An alpha tester's ended free month is kept open now: the Beta's
    rules apply and no payment can be taken (User.alpha_free_month_kept_
    open). False outside an app context."""
    from flask import has_app_context
    if not has_app_context():
        return False
    from backend.utils.subscriptions import beta_rules_apply, payments_enabled
    return beta_rules_apply() and not payments_enabled()


def _new_session_token():
    """A new account's session token (utils/session_tokens)."""
    from backend.utils.session_tokens import new_token
    return new_token()


# Subscription levels (#438), their order in the Subscribe view. The
# discounted level is opened by a code and is never offered.
SUBSCRIPTION_LEVELS = ("standard", "supporter", "discounted")
# Subscription states a Stripe status maps to (utils/stripe_billing). The
# first three are live at Stripe (it renews or retries); only trialing and
# active give the paid feature set (Peter, 2026-11-12: a failed payment
# gives "zero days").
SUBSCRIPTION_STATUSES = ("none", "trialing", "active", "past_due", "ended")
SUBSCRIPTION_GRANTING_STATUSES = ("trialing", "active", "past_due")
# Where an account whose plan was not set by hand stands while payments
# are on (User.subscription_access_state; Peter, 2026-11-12):
#   "active": a trialing or active subscription: everything.
#   "lapsed": it had a subscription that ended, was cancelled, or failed a
#             payment after paying at least once: reading, writing, export,
#             Settings; no AI, no background jobs.
#   "none":   never had one (or its first payment failed): not let in; only
#             the subscribe page, signing out, the terms, deletion.
ACCESS_STATES = ("active", "lapsed", "none")


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    twitter_id = db.Column(db.String(64), unique=True, nullable=True)
    # The X handle seen at the last X sign-in or Connect X (#311), shown on
    # the Account page so the user can tell which X account is connected.
    # Display only: handles are re-registrable, so nothing may look an
    # account up by it. Null for X accounts that have not signed in since.
    twitter_handle = db.Column(db.String(64), nullable=True)
    # Set when the X login was attached by Connect X (#311), null when the
    # account came from X sign-up (or has no X). Public pages name the X
    # account (JSON-LD sameAs) only for X sign-ups, whose username came
    # from the handle anyway; connecting X to sign in publishes nothing.
    x_connected_at = db.Column(db.DateTime, nullable=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    accepted_terms_at = db.Column(db.DateTime, nullable=True)
    accepted_terms_version = db.Column(db.String(16), nullable=True)
    # Admin accounts only (#715): whether this admin wants the "New signup"
    # email. On by default, so existing admin accounts keep getting it.
    notify_new_signups = db.Column(
        db.Boolean, nullable=False, default=True,
        server_default=db.text("true"))
    # When the admin was told about this account's sign-up (#715): the
    # claim that keeps it to one email per account across a terms update
    # and a retried request. Null until then.
    signup_notice_sent_at = db.Column(db.DateTime, nullable=True)
    # NEW: Approval status for our alpha (whitelisting) and optional email.
    approved = db.Column(db.Boolean, default=False, nullable=False)
    email = db.Column(db.String(128), nullable=True, unique=True)
    magic_link_token_hash = db.Column(db.String(128), nullable=True)
    magic_link_expires_at = db.Column(db.DateTime, nullable=True)
    # An address the user asked to bind but has not yet confirmed from the
    # link sent to it (#260). Never a login identity until it moves into
    # `email` on confirmation. The link's token has its own hash/expiry
    # columns: sharing the sign-in link's pair let an unauthenticated
    # /auth/magic-link/send cancel a pending change, and a change request
    # kill an outstanding sign-in or 30-day welcome link.
    pending_email = db.Column(db.String(128), nullable=True)
    email_change_token_hash = db.Column(db.String(128), nullable=True)
    email_change_expires_at = db.Column(db.DateTime, nullable=True)
    deactivated_at = db.Column(db.DateTime, nullable=True)
    # Account deletion (#269). Set when the deletion is scheduled: from
    # then on the account is hidden (it cannot sign in, its public pages
    # answer 404, other members no longer see its public writing, no
    # background job runs for it) until the purge deletes the row at the
    # end of the grace period. Signing in before then offers a restore,
    # which clears it. Null for a live account.
    deleted_at = db.Column(db.DateTime, nullable=True)
    # The link that confirms an email user's deletion request (#269):
    # only its hash, like the sign-in and email-change links.
    account_deletion_token_hash = db.Column(db.String(128), nullable=True)
    account_deletion_expires_at = db.Column(db.DateTime, nullable=True)
    # What every sign-in of this account carries next to its id (A.153,
    # backend/utils/session_tokens.py): the session and the "stay signed
    # in" cookie hold "<id>.<this>". Replacing it ends all of them at once
    # (Sign out everywhere, a confirmed email change, a restore). New
    # accounts get one at creation; accounts from before the change have
    # none until their first sign-in needs one (made then).
    session_token = db.Column(db.String(64), nullable=True,
                              default=_new_session_token)
    # When every sign-in of the account was last ended (the token above
    # replaced). From then on a sign-in from before A.153, which carries
    # the bare id and no token, does not sign in either. Null: never.
    sessions_ended_at = db.Column(db.DateTime, nullable=True)

    # Relationship to text nodes (explicit foreign_keys needed because Node has
    # multiple FKs pointing to User: user_id and pinned_by)
    nodes = db.relationship("Node", backref="user", lazy=True, foreign_keys="Node.user_id")

    # --- Voice‑Mode fields ---
    # Whether the user is an administrator.  Voice‑mode features are currently limited
    # to admins only.  (The column is kept optional for backward‑compatibility with
    # databases created before this change.)
    is_admin = db.Column(db.Boolean, default=False, nullable=False)
    # Per-user opt-in to the public side (#228: Share/Commons/public page).
    # Ships dark: default OFF for everyone; the Account toggle is visible
    # wherever SHARE_V1 (env) is on, so early birds can enable it before
    # any announcement. The planned promotion path is the dev-update
    # channel (#207).
    public_sharing_enabled = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))

    # "Look for people whose intentions meet mine" (docs/INTRODUCTIONS.md,
    # "Taking part"): off for every account until the person turns it on.
    # Off, Loore neither searches for them nor shows them to others. Read
    # it through utils/intention_matching.takes_part, which also asks
    # whether AI usage is on.
    intention_matching_enabled = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))

    # Per-user opt-in to SAVED EXTERNAL REFERENCES in agentic search
    # (#208 quote-as-response): whether semantic_search also returns
    # imported tweets / bookmarks / clipped pages, the references guidance
    # paragraph, and the Chrome clipper. Own-archive search is on for
    # everyone (#329) and is not gated here. An Account toggle. The
    # column's default stays off: a new account starts with it on only
    # while EXTERNAL_REFERENCES_DEFAULT_ON (config) is on, set where the
    # account is made (utils/new_accounts.person_account), and the
    # accounts that existed then are switched on once by `flask
    # external-references-on`. SEMANTIC_SEARCH_AGENTIC (env) remains only
    # as an emergency killswitch, defaulting true.
    external_content_enabled = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # When the person last set External references themselves: the
    # Account switch (web or iPhone) or the clipper's "Turn on External
    # references and connect". Never written by a job, an admin or the
    # creation of an account. NULL: not since this column exists
    # (2026-12-11); before it nothing recorded the person's own choice.
    # `flask external-references-on` leaves an account with a time here
    # as the person set it.
    external_content_set_at = db.Column(db.DateTime, nullable=True)
    # When the Saved References Digest first left part of this account's
    # list out at its cap and said so to Sentry, once (Peter, 2026-11-24:
    # "I'd like to know when users start crossing that threshold");
    # cleared when a later digest's list fits whole again, so the next
    # crossing is reported again (tasks/external_digest). NULL: not
    # crossing, or never reported.
    digest_cut_reported_at = db.Column(db.DateTime, nullable=True)

    # The user's own Glean switch (#435, Account settings), on top of the
    # rollout gate (GLEAN_FOR_ALL / GLEAN_USER_IDS). NULL = the user has
    # not chosen: on for an account with Community Archive or X data
    # (arrived with it, or connected X later), off otherwise
    # (utils/glean.glean_default_on). True / False = their explicit
    # choice, which wins over the default.
    glean_enabled = db.Column(db.Boolean, nullable=True)
    # Glean's sources (NEWS_GLEAN_V1, experimental; utils/glean_sources):
    # which the user ticked on the Account page (a comma list of
    # "people", "news", "world_risks"; NULL = the defaults) and the one
    # the Glean button gleans (NULL = the first enabled one).
    glean_sources = db.Column(db.String(64), nullable=True)
    glean_source = db.Column(db.String(16), nullable=True)

    # Craft mode toggle — shows power-user features in the nav overflow menu
    craft_mode = db.Column(db.Boolean, default=False, nullable=False)

    # Preferred AI model for craft-mode operations
    preferred_model = db.Column(db.String(64), nullable=True)

    # Your year (YEAR_V1, A.232): when the person closed Home's line "Look
    # back on 2026" for good. NULL = never closed. The page stays in the
    # menu.
    year_line_closed_at = db.Column(db.DateTime, nullable=True)

    # The voice this person hears (A.259): an id from
    # utils/speech_voices.json. NULL = the server's default, also when that
    # changes later; an id no longer on the list reads in the default too.
    speech_voice = db.Column(db.String(64), nullable=True)

    # IANA timezone name (e.g. "Europe/Prague") captured from the browser via
    # Intl.DateTimeFormat().resolvedOptions().timeZone. Used to render absolute
    # local-time stamps in the LLM context (#130). Defaults to "UTC" when the
    # client hasn't reported one.
    timezone = db.Column(
        db.String(64), nullable=True, default="UTC", server_default="UTC"
    )

    # Subscription plan ("free", "alpha", "pro", etc.). Set by hand (the
    # admin's plan editor) or by the default above; never by a Stripe
    # event (#438): a subscription gives a "free" account the paid
    # feature set through the columns below (on_paid_plan).
    plan = db.Column(db.String(16), nullable=False, default=_default_plan)

    # --- Stripe subscription (#438) ---
    # Written only from Stripe (utils/stripe_billing.apply_subscription,
    # which re-reads the subscription from Stripe for every event), never
    # by hand. The Customer holds the buyer's details at Stripe; Loore
    # keeps the ids and the state, no payment details.
    stripe_customer_id = db.Column(db.String(255), nullable=True,
                                   unique=True)
    # How many times the admin cleared stripe_customer_id because Stripe
    # no longer had that customer (#718, `flask stripe-forget-customer`).
    # Part of the create-customer idempotency key: Stripe answers a key's
    # first request again for 24 hours, which would give back the deleted
    # customer. NULL: never cleared.
    stripe_customer_cleared_count = db.Column(db.Integer, nullable=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=True,
                                       index=True)
    # SUBSCRIPTION_LEVELS, from the subscription's price; NULL: none.
    subscription_level = db.Column(db.String(16), nullable=True)
    # SUBSCRIPTION_STATUSES.
    subscription_status = db.Column(
        db.String(16), nullable=False, default="none",
        server_default="none")
    # When the paid period (or the trial) ends, UTC: the next payment, or
    # the end of a subscription cancelled at period end.
    subscription_period_end = db.Column(db.DateTime, nullable=True)
    # When the subscription's current period began, UTC (Stripe's
    # current_period_start). The level's usage ceiling is counted over
    # this period (utils/spend.ceiling_period_start). NULL: not known
    # (no subscription event since the column exists), and the ceiling
    # is counted over the calendar month.
    subscription_period_start = db.Column(db.DateTime, nullable=True)
    subscription_trial_end = db.Column(db.DateTime, nullable=True)
    subscription_cancel_at_period_end = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # Set for good once a subscription of this account had a trial: the
    # next checkout has none.
    subscription_trial_used = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # The subscription that used the trial: another subscription that
    # still arrives with a trial is cancelled (stripe_billing).
    subscription_trial_sub_id = db.Column(db.String(255), nullable=True)
    subscription_trial_start = db.Column(db.DateTime, nullable=True)
    # The trial's own usage ceiling was reached (SUBSCRIPTION_TRIAL_SPEND_
    # LIMIT_USD over the whole trial): capped until the first payment,
    # also across a month boundary and past the trial's end
    # (utils/spend.user_is_capped).
    subscription_trial_capped = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # The account paid at least once: an invoice of its subscription was
    # paid with an amount above zero (not "active", which Stripe sets at
    # a trial's end before charging). Set for good: after a failed
    # payment or an end it decides "lapsed" over "none".
    subscription_ever_paid = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # Its owner cancelled one of the account's subscriptions (a trial
    # included). Set for good, so a later attempt to subscribe again that
    # never went through does not undo "lapsed".
    subscription_cancelled_by_owner = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # Why the current subscription ended (Stripe's
    # cancellation_details.reason: "cancellation_requested",
    # "payment_failed", "payment_disputed"); NULL while it runs.
    subscription_end_reason = db.Column(db.String(32), nullable=True)
    # Why the current subscription gives nothing although Stripe has it
    # live: "dispute" (a payment was disputed) or "refund" (its latest
    # payment was refunded in full). NULL: nothing withdrawn.
    subscription_revoked = db.Column(db.String(16), nullable=True)
    # When a trial of this account was cancelled because its card had
    # already started a trial on another account (#697, TrialCard). The
    # subscribe page then says so; a subscription without a trial is
    # possible. NULL: never.
    subscription_trial_card_refused_at = db.Column(db.DateTime,
                                                   nullable=True)

    # --- The alpha free month (#438; Peter, 2026-11-12: alpha testers are
    # "free for one month after the opening, then the discounted price") ---
    # When `flask alpha-free-month --apply` moved this account from the
    # hand-set "alpha" plan to "free" and gave it a free month. It marks an
    # alpha tester for good: the discounted price is theirs without a code,
    # and an ended free month leaves the account lapsed, never shut out.
    alpha_free_granted_at = db.Column(db.DateTime, nullable=True)
    # The free month, UTC: one start for every tester, the Beta release
    # date the owner gives the command (Peter, 2026-11-13: "at the beta
    # release date"), and its end ALPHA_FREE_MONTH_DAYS later, whether or
    # not the tester visits. Before the start the tester keeps the alpha
    # plan's access.
    alpha_free_start = db.Column(db.DateTime, nullable=True)
    alpha_free_until = db.Column(db.DateTime, nullable=True)
    # The month was given (or moved, or copied to a late account) while no
    # payment could be taken: the Beta's rules on without PAYMENTS_ENABLED
    # (A.225). The day payments go on, such a month that ended, or that
    # ends within free_period.SWITCH_GRACE_DAYS, runs until that many days
    # after the switch, and the mark is cleared, as an invited person's
    # free period started then (free_period.settle_when_payments_open).
    # NULL: given with payments on, or settled.
    alpha_free_unpaid = db.Column(db.Boolean, nullable=True)
    # When `flask alpha-to-waiting-list --apply` moved this account from
    # the hand-set "alpha" plan to "free" and put it on the Beta's waiting
    # list (A.225; Peter, 2026-12-21: "make all other alpha accounts Beta,
    # but on waiting list"). Kept for good, as alpha_free_granted_at is:
    # the account was used before the Beta. While nothing else lets it in
    # (no access of its own, no free period offered by an invitation) it
    # waits: it reads, writes, exports and deletes its own writing, with no
    # AI and no billed work (utils/alpha_waiting_list). NULL: never moved.
    alpha_waitlisted_at = db.Column(db.DateTime, nullable=True)

    # Per-user monthly spend hard cap (issue: free-alpha guardrail). Stores the
    # "YYYY-MM" (UTC) in which the user crossed PER_USER_MONTHLY_LIMIT_USD. While
    # this equals the current month the user is blocked from cost-incurring
    # actions; it auto-clears at month rollover (stored month no longer matches).
    spend_blocked_month = db.Column(db.String(7), nullable=True)

    # Per-user override for the monthly spend cap (USD). NULL means "use the
    # global PER_USER_MONTHLY_LIMIT_USD default"; a stored value (incl. 0 for
    # "uncapped") takes precedence. Admin-editable from the dashboard so a
    # single user can be granted more (or less) headroom without touching the
    # global env var. See backend/utils/spend.get_user_spend_limit_usd.
    monthly_spend_limit_usd = db.Column(db.Float, nullable=True)

    # The spend cap's carry (#594): what earlier months spent above the
    # user's limit, counted toward the month in spend_carry_month ("YYYY-MM",
    # UTC), in microdollars. Rolled forward one month at a time at the
    # rollover (backend/utils/spend.roll_spend_carry); NULL month = never
    # rolled, which starts the carry at 0. Cost records are never changed.
    spend_carry_microdollars = db.Column(
        db.BigInteger, nullable=False, default=0, server_default="0")
    spend_carry_month = db.Column(db.String(7), nullable=True)
    # A month ("YYYY-MM") in which the user had no limit at some time: its
    # spending carries nothing into the next month (a limit of 0 clears
    # the carry, also when a limit is set again later in the month).
    spend_carry_free_month = db.Column(db.String(7), nullable=True)

    # The ceiling of a paid period (utils/spend.ceiling_period_start), for
    # an account whose ceiling comes from its subscription. The start of
    # the period the account is blocked for: the block holds while it is
    # the current period's start and ends by itself with the period.
    spend_blocked_period_start = db.Column(db.DateTime, nullable=True)
    # What earlier periods spent above the ceiling, counted toward the
    # period that starts at spend_period_start (the #594 rule, per
    # period), in microdollars. NULL start: never counted per period.
    spend_period_start = db.Column(db.DateTime, nullable=True)
    spend_period_carry_microdollars = db.Column(
        db.BigInteger, nullable=False, default=0, server_default="0")
    # The ceiling (USD) the period at spend_period_start ran under: what
    # that period counted above it is carried, whatever the ceiling is
    # when the next period arrives (another level, time without access
    # in between). NULL: not recorded.
    spend_period_limit_usd = db.Column(db.Float, nullable=True)

    # Per-user defaults for new nodes (overridable per-node)
    default_privacy_level = db.Column(
        db.String(16), nullable=False, default="private",
        server_default="private"
    )
    default_ai_usage = db.Column(
        db.String(16), nullable=False, default="chat",
        server_default="chat"
    )

    # Concurrency guard: Celery task ID of in-flight profile generation
    profile_generation_task_id = db.Column(db.String(255), nullable=True)
    # When the profile generation task was dispatched (for staleness detection)
    profile_generation_task_dispatched_at = db.Column(db.DateTime, nullable=True)

    # Flag: next profile generation should be a full regen (not incremental)
    profile_needs_full_regen = db.Column(db.Boolean, nullable=False, default=False)
    # The newest version the user wrote that waits to be merged into the
    # profile in use (#183). A copy of the last id of that profile's
    # UserProfile.waiting_profile_ids, which is what the code reads (#619);
    # this column counts only while the profile in use was saved before that
    # list existed (utils/profile_edits.Versions.waiting). A plain id, not a
    # foreign key.
    profile_pending_merge_id = db.Column(db.Integer, nullable=True)

    # --- Profile-generation batch pipeline (issue #173, Part A) ---
    # True while a batch request for this user's profile is in flight
    # (one step at a time — chunks are sequential).
    profile_batch_pending = db.Column(
        db.Boolean, nullable=False, default=False, server_default="false")
    # Consecutive batch failures for the current step (bounds retries):
    # provider-side errors and results that raised while being applied.
    profile_batch_attempts = db.Column(
        db.Integer, nullable=False, default=0, server_default="0")
    # Why the seeder's last attempt to BUILD this user's next batch request
    # raised (exception text), cleared once a request builds. Distinct from
    # profile_batch_attempts, which counts provider-side failures of a
    # submitted step: a build failure never reaches the provider, so
    # without this the admin panel showed it as "waiting" (2026-09-15,
    # a mistyped LLM_NAME failed every seed for five days unseen).
    profile_seed_error = db.Column(db.String(255), nullable=True)
    # Pin this user to the Batch profile pipeline regardless of the global
    # switch / canary list. Set by admin pre-fills (Community Archive):
    # a bootstrapped corpus must never hit the synchronous (full-price) path.
    profile_force_batch = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # True while the per-user spend cap holds back this user's batch profile
    # work (a chain stopped after the step that crossed the cap, or a seed
    # skipped for it). The hourly seeder resumes it from the saved version
    # once the cap lifts, also for a pre-filled account not yet activated,
    # which its eligible cohort leaves out (backend/tasks/profile_batch.py).
    profile_cap_held = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # True while this user's batch profile work waits because the
    # provider's batch queue was full (a refused submit, or an OpenAI batch
    # failed on its enqueued-token limit). The hourly seeder sends it again,
    # also for a pre-filled account not yet activated, as for the cap hold.
    profile_work_held = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # When the user's last import finished (or a Twitter import last
    # committed a batch), while the profile build it leads to waits for
    # the imports to stop (#598): the batch seeder builds only after
    # MIN_INACTIVITY with no import and no new entry, and clears it then.
    profile_import_quiet_from = db.Column(db.DateTime, nullable=True)
    # The id of the open "Rebuild your profile?" question an import asked
    # after it set entries to None (#625); its signed token carries the id.
    # A yes clears it in the same UPDATE that checks it, so one question
    # starts at most one rebuild; a newer question replaces it.
    profile_rebuild_offer_id = db.Column(db.String(32), nullable=True)
    # The date of the oldest entry an import changed while the user's
    # profile window work was in the Batch queue or being rendered (#639).
    # A set in flight cannot take the import's re-tip (#625), so it waits
    # here and is applied once nothing of the user's is in flight
    # (tasks/exports.apply_waiting_import_date): the next advance, the
    # seeder's gate, or the synchronous check. Several imports keep the
    # oldest date. Only applying it clears it; a collected window never does.
    profile_import_retip_from = db.Column(db.DateTime, nullable=True)
    # The user agreed that their writing may reach both providers' models
    # for a large profile build (Peter, 2026-11-05). Set only by the user's
    # own answer to the question of #599 (the dialog, or Account), through
    # PUT /dashboard/user. False: a build reads private writing only with
    # models of the provider of the user's preferred model.
    profile_both_providers = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # When the user last answered that question (UTC). NULL: never
    # answered, which is "we don't know", not "no"; the flag above is then
    # false. The rules for asking read it
    # (utils/profile_providers.both_providers_ask).
    profile_both_providers_answered_at = db.Column(db.DateTime, nullable=True)
    # Set for good once a profile pass read writing of this user that is
    # not public-only (utils/profile_providers.note_private_read): their
    # profiles may hold private writing even after those entries are
    # purged, so the user's builds never count as public-only again.
    # Nothing clears it automatically.
    profile_private_read = db.Column(
        db.Boolean, nullable=False, default=False,
        server_default=db.text("false"))
    # Measured billed input tokens per stored content unit (Node.token_count)
    # on the user's last profile chunk, tagged with the tokenizer family it
    # was measured on (backend/tasks/exports.TOKENIZER_FAMILIES). The chunk
    # planner reads it only for the real-token cap check; chunk balance is
    # in units and never depends on it. Null until the first chunk lands;
    # a ratio without a family (or on another family) counts as unmeasured.
    profile_token_ratio = db.Column(db.Float, nullable=True)
    profile_token_ratio_family = db.Column(db.String(16), nullable=True)
    # Community Archive handle this account was pre-filled from (admin
    # cold-start bootstrap); null for organically-grown accounts.
    prefilled_handle = db.Column(db.String(64), nullable=True)
    # When the account was last made ready ahead of its owner, on this
    # server's clock (UTC): the admin's Community Archive and X API
    # pre-fills and scripts/load_user.py set it to now, every time, never
    # to a time carried in a bundle. The 90 days after which an account
    # nobody claimed is deleted count from it (#685), so preparing an
    # account again opens it again. NULL on accounts pre-filled before
    # the column existed (backend/utils/unclaimed_accounts.py falls back
    # to the creation and the first pre-filled entry).
    prefilled_at = db.Column(db.DateTime, nullable=True)
    # Opt-in answer to "seed your Loore from your public tweets?" asked on
    # /beta-thank-you (and once more on /welcome). "yes" | "no" | NULL.
    # NULL = never answered / dismissed: the question is deliberately
    # escapable, so "we don't know" is a real state distinct from "no".
    prefill_consent = db.Column(db.String(8), nullable=True)
    prefill_consent_at = db.Column(db.DateTime(timezone=True), nullable=True)
    # When Home first showed the notice that the account is new and empty
    # (A.202, utils/prefill_offer.empty_notice): it is shown once.
    empty_notice_seen_at = db.Column(db.DateTime, nullable=True)
    # "Fetch my tweets" (A.184): the last fetch of the person's own tweets
    # from the Community Archive that was read to a proven end (the
    # timeline's end, the cap, or a page already held whose older replies
    # are shown held) and whose import finished: {"x_id": the X account
    # read, "through": the newest tweet id read, "at": UTC ISO time}. The
    # import always includes replies, so every tweet of that X account up
    # to "through" is an entry, replies included, and a later fetch stops
    # at the first page all held at or below it, with or without a reply
    # (utils/own_tweets.read_own_tweets). Ignored for another X id;
    # cleared by a content purge. Ids only, no text.
    own_tweets_read = db.Column(db.JSON, nullable=True)
    # When Home first told an account prepared ahead of its owner, whose
    # owner got no letter, that Loore started it from their public tweets
    # (Peter, 2026-12-15; utils/prefill_offer.prepared_notice): it is
    # shown once.
    prepared_notice_seen_at = db.Column(db.DateTime, nullable=True)
    # The owner's first sign-in to an account prepared ahead of them
    # (prefilled_handle set, nobody signed in before: prepared_accounts.
    # is_prepared), recorded by every sign-in finisher since A.210
    # (prefill_offer.mark_prepared_claimed). Only such an account is owed
    # that notice: one its owner used before the column existed is never
    # marked, so it is never told.
    prepared_claimed_at = db.Column(db.DateTime, nullable=True)
    # An admin's "Keep" on a pre-filled account nobody has claimed (#685,
    # backend/utils/unclaimed_accounts.py): it is not deleted before this
    # time (UTC), e.g. when someone was promised more time. KEEP_FOREVER
    # there keeps it for good. NULL: the period from the day the account
    # was opened applies. Set by the admin's Keep (which may also clear
    # it) and by Activate & Welcome (the welcome link's 30 days; it never
    # moves an existing Keep earlier).
    unclaimed_keep_until = db.Column(db.DateTime, nullable=True)
    # Admin-flagged spam signup. Hidden from the admin Users table by
    # default (eye toggle). While payments are on, an account so marked
    # that the admin did not approve by hand is not active: never let in
    # by the approval gate, no background jobs (#713,
    # utils/approval.held_as_spam). It keeps its approved/plan state.
    spam = db.Column(db.Boolean, nullable=False, default=False,
                     server_default=db.text("false"))
    # When the account was (last) approved — the "since activation" origin
    # for the admin Activity tab. Null for accounts approved before the
    # column existed: fall back to accepted_terms_at, then created_at.
    approved_at = db.Column(db.DateTime, nullable=True)
    # When the approval gate let this account in by itself, while payments
    # were on (#697, utils/approval.let_in). Not set by the admin's own
    # approval or by a whitelist or pre-fill, and cleared when the admin
    # approves the account by hand. With payments off again, such an
    # account without the paid set waits for approval like a new one.
    let_in_at = db.Column(db.DateTime, nullable=True)
    # When the approval gate, while payments were on, did not let this new
    # account in because the day's number of new accounts not prepared in
    # advance was reached (utils/trial_alerts.held_at_gate): it waits for
    # the admin's approval, as every new account did before payments, also
    # after the day's count has fallen. Cleared when the account is
    # approved. NULL: never held that way.
    approval_hold_at = db.Column(db.DateTime, nullable=True)
    # When the admin last approved this account by hand (Activate, Activate
    # & Welcome, Activate in Cohorts: utils/approval.approved_by_hand).
    # Not set by a pre-fill's or a bundle load's approval, nor by the gate.
    # An account prepared in advance that the admin activated by hand is
    # let in at its owner's first sign-in; one the pre-fill alone approved
    # waits there while UNINVITED_FREE_PERIOD is off (Peter, 2026-12-14;
    # utils/free_period.hold_prepared_at_sign_in). NULL: never, or before
    # the column existed.
    approved_by_hand_at = db.Column(db.DateTime, nullable=True)
    # First letters (experiment, COHORT_V1): this account signed in with X
    # from the page of an invitation made for someone else, and waits for
    # the founder (utils/cohort.note_link_sign_in). The invitation's id (no
    # foreign key: an id that no longer resolves reads as none), when, and
    # whether its X handle is in the Community Archive (NULL: not known,
    # the lookup failed or was not made). NULL id: did not come that way.
    came_through_invitation_id = db.Column(db.Integer, nullable=True,
                                           index=True)
    came_through_at = db.Column(db.DateTime, nullable=True)
    came_through_in_archive = db.Column(db.Boolean, nullable=True)
    # The free period that starts when the person starts it (#849; Peter,
    # 2026-12-10; utils/free_period.py). Offered by a source, which gives
    # its length: "cohort" (a first-letters invitation accepted since
    # #849); the uninvited sign-up is meant as the next source. NULL
    # source: none offered (an invitation accepted before #849 keeps its
    # cohort's Free until, Cohort.free_until). One per account: a period
    # offered once is not offered again.
    free_period_source = db.Column(db.String(16), nullable=True)
    # Its length in days, from the source when it was offered; until the
    # start, a change of the cohort's length reaches it.
    free_period_days = db.Column(db.Integer, nullable=True)
    # When the person started it (the dialog's Start), and its end: the
    # start plus the days, stored so that SQL compares one column.
    free_period_started_at = db.Column(db.DateTime, nullable=True)
    free_period_ends_at = db.Column(db.DateTime, nullable=True)
    # Started while no payment could be taken (FREE_PERIODS_ENABLED with
    # PAYMENTS_ENABLED off; utils/free_period.start). The day payments go
    # on, such a period runs at least SWITCH_GRACE_DAYS after the switch,
    # and the mark is cleared (free_period.settle_when_payments_open).
    # NULL: started with payments on, or not started.
    free_period_started_unpaid = db.Column(db.Boolean, nullable=True)
    # Whether the account was approved when the admin blocked it (#697,
    # utils/approval.block), so Unblock restores exactly that. NULL: not
    # blocked by Block (an account deactivated before payments, or none).
    approved_before_block = db.Column(db.Boolean, nullable=True)
    # Last authenticated API request (throttled to one write per
    # ACTIVITY_TOUCH_INTERVAL) and its path, so "checked the profile and
    # left" is distinguishable from "never came". Not activity — a view
    # is a view; activity is writing / asking (see admin Activity).
    last_seen_at = db.Column(db.DateTime, nullable=True)
    last_seen_path = db.Column(db.String(128), nullable=True)

    # The review account (plan TEST_PLAN, backend/utils/review_account.py):
    # the salted slow hash of its review sign-in code (werkzeug's
    # generate_password_hash, never the code itself), when the code was
    # set, and the account's last review sign-in. Written only by `flask
    # review-account` and by the review sign-in. NULL: no code; never.
    review_code_hash = db.Column(db.String(255), nullable=True)
    review_code_set_at = db.Column(db.DateTime, nullable=True)
    review_signed_in_at = db.Column(db.DateTime, nullable=True)

    # Plans the admin's plan editor may set (single source of truth). The
    # review level TEST_PLAN is not among them: only `flask
    # review-account` sets or removes it.
    ALLOWED_PLANS = {"free", "alpha", "pro"}

    # The level of a review account (a store's reviewer signs in to it):
    # no AI, never public, nothing destructive (utils/review_account.py).
    TEST_PLAN = _REVIEW_LEVEL

    # Plans that grant Voice-Mode access (any non-free plan).
    VOICE_MODE_PLANS = {"alpha", "pro"}

    @validates("plan")
    def _review_level_never_admin(self, key, value):
        """The review level is never given to an admin."""
        if value == self.TEST_PLAN and self.is_admin:
            raise ValueError("An admin account can't be a review account.")
        return value

    @validates("is_admin")
    def _admin_never_review_level(self, key, value):
        """A review account is never made an admin."""
        if value and self.plan == self.TEST_PLAN:
            raise ValueError("A review account can't be an admin.")
        return value

    @property
    def plan_set_by_hand(self):
        """A plan that gives the paid feature set by itself (alpha, pro):
        a subscription neither adds to it nor takes from it (#438). An alpha
        tester whose free month is still to come keeps the alpha plan's
        access until it starts. An account bound to a live invitation of
        the first letters, while its cohort is free (COHORT_V1 only,
        utils/cohort.free_access), counts as set by hand too: let in with
        full access, AI included, without a card."""
        return ((self.plan or "free") in self.VOICE_MODE_PLANS
                or self.alpha_free_month_upcoming
                or self.cohort_free_access)

    @property
    def cohort_free_access(self):
        """Inside a first-letters free period (utils/cohort.free_access).
        Always False while COHORT_V1 is off, with no query."""
        from backend.utils.cohort import free_access
        return free_access(self)

    @property
    def subscription_grants_access(self):
        """A trialing or active subscription at a known level, never one
        withdrawn for a dispute or a full refund. A failed payment
        (past_due) gives nothing from the moment it is seen."""
        return (self.subscription_level in SUBSCRIPTION_LEVELS
                and not self.subscription_revoked
                and self.subscription_status in ("trialing", "active"))

    @property
    def is_alpha_tester(self):
        """Given the alpha free month (alpha_free_granted_at)."""
        return self.alpha_free_granted_at is not None

    @property
    def alpha_free_month_upcoming(self):
        """An alpha tester before the free month's start: nothing has
        changed for them yet (plan_set_by_hand)."""
        if self.alpha_free_granted_at is None or self.alpha_free_start is None:
            return False
        return datetime.utcnow() < self.alpha_free_start

    @property
    def alpha_free_month_active(self):
        """An alpha tester inside the free month (from its start to its
        end), or after its end while it is kept open
        (alpha_free_month_kept_open): it gives the paid feature set like a
        subscription."""
        if (self.alpha_free_granted_at is None
                or self.alpha_free_start is None
                or self.alpha_free_until is None):
            return False
        now = datetime.utcnow()
        if now < self.alpha_free_start:
            return False
        return now < self.alpha_free_until or _alpha_month_kept_open_now()

    @property
    def alpha_free_month_kept_open(self):
        """The free month ended while the Beta's rules apply and no payment
        can be taken (A.225): the account stays open, as while the month
        ran, until payments go on, the rule of an invited person's free
        period (utils/free_period.kept_open). Its ceiling keeps counting
        from the month's start. The day payments go on, a month given then
        runs SWITCH_GRACE_DAYS more (alpha_free_unpaid)."""
        if (self.alpha_free_granted_at is None
                or self.alpha_free_start is None
                or self.alpha_free_until is None):
            return False
        return (datetime.utcnow() >= self.alpha_free_until
                and _alpha_month_kept_open_now())

    @property
    def subscription_access_state(self):
        """ACCESS_STATES for an account whose plan was not set by hand."""
        if self.subscription_grants_access or self.alpha_free_month_active:
            return "active"
        if self.subscription_ever_paid:
            return "lapsed"
        # A subscription (a trial included) its owner cancelled: they had
        # one, and keep what they wrote. A first payment that failed:
        # never let in.
        if self.subscription_cancelled_by_owner:
            return "lapsed"
        # An alpha tester whose free month ended keeps reading, writing and
        # export: they used Loore before payments existed.
        if self.is_alpha_tester:
            return "lapsed"
        return "none"

    @property
    def on_paid_plan(self):
        """The paid feature set (Voice mode, profile and recent-context
        updates): a plan set by hand, a subscription that grants it, or an
        alpha tester's free month. Without either this is the plan check it
        replaces."""
        return (self.plan_set_by_hand or self.subscription_grants_access
                or self.alpha_free_month_active)

    @property
    def has_voice_mode(self):
        """Whether this user can access Voice-Mode features. Also an
        account whose free period has not started (#849): Voice is open in
        its first reflection, and the request gate keeps it there
        (utils/free_period.refuse_before_start)."""
        if self.is_admin:
            return True
        if self.on_paid_plan:
            return True
        from backend.utils.free_period import before_start
        return before_start(self)

    # Plans that may run {user_export} with no token budget (the full
    # archive on every reply). Others must cap it — see
    # backend/utils/placeholders.py check_user_export_plan.
    UNRESTRICTED_EXPORT_PLANS = {"pro"}

    @property
    def has_unrestricted_export(self):
        """Whether this user may run an uncapped {user_export}."""
        if self.is_admin:
            return True
        return (self.plan or "free") in self.UNRESTRICTED_EXPORT_PLANS

    @classmethod
    def subscription_grants_access_clause(cls):
        """subscription_grants_access in SQL."""
        return and_(
            cls.subscription_level.in_(list(SUBSCRIPTION_LEVELS)),
            cls.subscription_revoked.is_(None),
            cls.subscription_status.in_(["trialing", "active"]))

    @classmethod
    def alpha_free_month_clause(cls):
        """In SQL: an alpha tester whose free month has not ended, the
        month itself or the alpha access before it (both give the paid
        feature set); while the Beta's rules apply and no payment can be
        taken, also one whose month ended (alpha_free_month_kept_open)."""
        if _alpha_month_kept_open_now():
            return and_(cls.alpha_free_granted_at.isnot(None),
                        cls.alpha_free_start.isnot(None),
                        cls.alpha_free_until.isnot(None))
        return and_(cls.alpha_free_granted_at.isnot(None),
                    cls.alpha_free_until > datetime.utcnow())

    @classmethod
    def cohort_free_clause(cls):
        """In SQL: inside a first-letters free period (cohort_free_access).
        Always false while COHORT_V1 is off."""
        from backend.utils.cohort import free_access_user_ids
        return cls.id.in_(free_access_user_ids())

    @classmethod
    def paid_features_clause(cls):
        """In SQL: the account may start model calls (an admin, a plan set
        by hand, a subscription that gives access, an alpha tester's free
        month, or a first-letters free period)."""
        return or_(cls.is_admin.is_(True),
                   cls.plan.in_(list(cls.VOICE_MODE_PLANS)),
                   cls.subscription_grants_access_clause(),
                   cls.alpha_free_month_clause(),
                   cls.cohort_free_clause())

    def get_id(self):
        """What flask-login keeps in the session and the remember cookie:
        "<id>.<session_token>" (utils/session_tokens). An account without
        a token gets one here, which commits."""
        from backend.utils.session_tokens import session_id
        return session_id(self)

    # flask-login's UserMixin compares users by get_id(), which now carries
    # the session token and may write one: two users are the same account
    # when their ids are, as before A.153, and comparing writes nothing.
    __hash__ = object.__hash__

    def __eq__(self, other):
        if isinstance(other, UserMixin):
            return self.id == getattr(other, "id", None)
        return NotImplemented

    def __ne__(self, other):
        equal = self.__eq__(other)
        return equal if equal is NotImplemented else not equal

    @classmethod
    def profile_eligible_query(cls):
        """Users eligible for automatic profile / recent-context updates:
        approved, active accounts on a Voice-Mode plan, minus the synthetic
        ``llm-<model>`` placeholder accounts.

        Three non-obvious guards:

        * ``approved`` gates all access (login + terms) and is flipped to
          ``False`` by admin deactivation. Excluding non-approved users
          stops us spending LLM budget building profiles nobody can open —
          and makes deactivation an effective "pause this user" switch.

        * ``default_ai_usage`` must be AI-readable ('chat'/'train'). A user
          who set their global AI-usage to 'none' has opted out, so we must
          not auto-generate (or refresh) an AI-readable profile / recent
          context from their writing. Node-level ``filter_ai_usage`` already
          keeps opted-out *content* out of the input, but this stops the
          generation from running at all for opted-out accounts.

        * The synthetic LLM placeholder accounts are excluded by their
          canonical signal — they author ``node_type == "llm"`` nodes —
          NOT by a ``twitter_id`` prefix. The prefix is unreliable: the
          convention has drifted across vintages (bare ``"llm"``,
          ``"llm-<model>"``), so ``~twitter_id.like('llm-%')`` silently let
          older accounts (e.g. ``twitter_id='llm'``) through and treated them
          as real users — eligible for profile gen, which mis-attributed cost
          to a placeholder account. Node authorship catches every vintage and
          still KEEPS email / magic-link humans (``twitter_id`` NULL), who
          never author LLM nodes.

        * An account whose deletion (#269), or a purge of everything,
          waits or runs is left out (hidden_rows.account_on_hold_user_ids).
          A waiting "Delete all my content" does not leave it out: the
          account starts afresh, and what the user writes after the
          request gets its profile and summaries as a new account's would
          (#590). Builds that read the hidden content save nothing.

        * A deleted account in its grace period (#269) is left out: it
          is hidden, and nothing runs for it unless it is restored.

        * Payments on: an account held as spam (#713) is left out, as a
          blocked one is by ``approved``; it may still be approved, when
          the gate let it in before the admin marked it.

        Shared helper (not an inline filter) so the profile and
        recent-context tasks can't drift apart again.
        """
        from backend.utils.approval import not_held_as_spam_clause
        from backend.utils.hidden_rows import account_on_hold_user_ids
        from backend.utils.privacy import AI_ALLOWED
        llm_authors = db.session.query(Node.user_id).filter(
            Node.node_type == "llm", Node.user_id.isnot(None)
        ).distinct()
        purging = account_on_hold_user_ids()
        return cls.query.filter(
            cls.approved.is_(True),
            # on_paid_plan in SQL: a plan set by hand, a subscription that
            # grants the paid feature set (#438), an alpha tester's free
            # month, or a first-letters free period.
            or_(cls.plan.in_(list(cls.VOICE_MODE_PLANS)),
                cls.subscription_grants_access_clause(),
                cls.alpha_free_month_clause(),
                cls.cohort_free_clause()),
            cls.default_ai_usage.in_(list(AI_ALLOWED)),
            ~cls.id.in_(llm_authors),
            ~cls.id.in_(purging),
            cls.deleted_at.is_(None),
            *not_held_as_spam_clause(),
        )


class UsernameHistory(db.Model):
    """A handle an account published under and then renamed away from
    (#253).

    Public permalinks are /@<username>/<slug>; slugs are immutable but the
    handle is user-editable, so a rename would break every shared and
    indexed URL. A row is written on rename — only when the account has
    public writing (a living public root, what /@<handle> renders): a
    handle with nothing published under it reserves nothing. The sharing
    toggle does not matter here: it can be paused around a rename, and
    the old URLs were out there all the same — the redirect just stays
    silent while sharing is off. The public pages, the permalink API and the public
    profile API resolve a former handle to its owner and redirect to the
    current one, but only where the target page renders: an account that
    went private since answers 404, like a handle nobody ever held, so
    the redirect never names a private account's new handle. A former
    handle stays reserved for as long as its row exists — every path that
    hands out a username (rename, signup, whitelist) refuses it to anyone
    but its owner, since another account claiming it would turn the
    redirect into an impersonation vector. Renaming back to a former
    handle removes its row (it is live again, not a redirect).
    """
    __tablename__ = "username_history"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False,
                        index=True)
    # Stored lowercased: handles are unique case-insensitively (see
    # validate_username) and every lookup is an equality on this column,
    # so the plain unique index serves it. One redirect per former
    # handle, whoever held it; the constraint is the backstop for two
    # submissions of the same rename racing past record_rename.
    old_username = db.Column(db.String(64), nullable=False, unique=True,
                             index=True)
    changed_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)

    user = db.relationship("User", backref=db.backref(
        "former_usernames", cascade="all, delete-orphan"))


class SignInLink(db.Model):
    """A sign-in link that was emailed: the sign-in email's link, or the
    welcome email's (backend/utils/sign_in_links.py).

    One row per link, so a new link for an address leaves the ones
    already sent working: each stays valid until it expires. Only hashes
    are kept: the token's (sha256, like the other emailed links) and the
    address's, keyed with the app's secret, so an address's links can be
    found without holding the address. The address the link signs in to
    travels in the signed token itself.
    """
    __tablename__ = "sign_in_link"

    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    address_hash = db.Column(db.String(64), nullable=False, index=True)
    # The account the link was sent for (the one holding the address
    # then); null when the address had none, until the link's first open
    # makes it. Not a foreign key: the address's links are withdrawn when
    # the account is deleted, and an id nobody holds matches no account.
    user_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)


class ProfileBatchJob(db.Model):
    """A submitted provider batch covering one profile-generation step for one
    or more users (issue #173, Part A).

    A single batch is heterogeneous — it can carry "chunk" items for users
    mid-rebuild and "integration" items for users who just finished — so the
    per-item metadata the poller needs to save each result lives in `items`
    (keyed by custom_id), not on the job. The poller retrieves `batch_id`,
    collects results, and routes each one back to its user via `items`.
    """
    __tablename__ = "profile_batch_job"

    id = db.Column(db.Integer, primary_key=True)
    # "anthropic" | "openai:<api_model>"
    provider_key = db.Column(db.String(64), nullable=False)
    batch_id = db.Column(db.String(255), nullable=False, index=True)
    # "pending" | "collected" | "failed"
    status = db.Column(db.String(16), nullable=False, default="pending")
    # List of per-item dicts, each:
    #   {custom_id, user_id, prev_profile_id, chunk_num, kind,
    #    source_data_cutoff (iso str|None), cumulative_source_tokens, model_id}
    items = db.Column(db.JSON, nullable=False, default=list)
    submitted_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    collected_at = db.Column(db.DateTime, nullable=True)


class ProfileBlockedRange(db.Model):
    """A stretch of a user's writing that the provider's content-policy
    filter blocked in a profile window (Peter, 2026-11-04: "skip the
    flagged windows, but finish their profile"). Every later window plan,
    in any set and however long after, cuts around it and skips exactly
    this range without a request (tasks/profile_windows
    .cut_around_blocked), entries imported into it later included. Only
    ``lift_blocked_ranges`` (a shell call) lets it be read again. Dates
    and the provider's code only, no content."""
    __tablename__ = "profile_blocked_range"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # The writing created after range_start (None: from the first
    # writing) up to range_end inclusive: the blocked window's start and
    # cutoff.
    range_start = db.Column(db.DateTime, nullable=True)
    range_end = db.Column(db.DateTime, nullable=False)
    code = db.Column(db.String(64), nullable=False)
    model_id = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    lifted_at = db.Column(db.DateTime, nullable=True)


class IntentionsRun(db.Model):
    """One run that makes an account's intentions list (A.167): its
    writing read in windows, then one merge with the person's own
    versions of the list (utils/intentions_windows.py). Started by the
    admin's "Infer intentions" on a user's row or by the letter screen's
    step 5 (``letter_draft_id``). ``details`` holds the run's work as
    ids, dates, counts, model ids and sentences, never text. Deleted with
    the account (user_purge._USER_TABLES)."""
    __tablename__ = "intentions_run"
    __table_args__ = (
        # One run under way per account, held by the database too: an
        # admin's click and the letter screen at the same moment start one
        # run, and the second start gets the run in flight.
        db.Index("uq_intentions_run_running_user", "user_id", unique=True,
                 postgresql_where=db.text("state = 'running'"),
                 sqlite_where=db.text("state = 'running'")),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # The letter draft whose step 5 started the run; None for the admin's
    # button. No foreign key: a deleted draft withdraws its run first.
    letter_draft_id = db.Column(db.Integer, nullable=True, index=True)
    # "running" | "done" | "failed" | "kept" (a list the person saved
    # while the run was out is kept, the run's is not saved) |
    # "cancelled".
    state = db.Column(db.String(16), nullable=False, default="running",
                      index=True)
    details = db.Column(db.JSON, nullable=True)
    started_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)
    # Set while batches of an ended run were cancelled and are still to be
    # collected for their cost rows (``details["closing"]``), then
    # deleted at the provider; the beat looks at these runs too.
    closing_since = db.Column(db.DateTime, nullable=True, index=True)


class Errand(db.Model):
    """A piece of work Loore does for a person (ERRANDS_V1, A.240;
    utils/errands.py, docs/ERRANDS.md): the note, who goes out with it, what
    came back.

    Every text is JSON, encrypted at rest and private always. ``note`` is
    the private half's: Loore's questions and the answers, the text the
    person edits, what was left out of it, and (``sent``) the text
    that went out, word for word. ``trail`` is what the one who goes said it
    was looking for, with its search words and pages. ``work`` is the
    conversation with the provider between two requests, deleted once the
    result is written. ``result`` is what came back, with what the code
    found when it looked each quoted sentence up.

    One row for each time a note goes out: "Send it again" adds a row that
    names the one before."""
    __tablename__ = "errand"

    # "writing" (the note is being written), "questions" (Loore has asked),
    # "note" (the person has it), "away" (sent), "back", "stopped" (by the
    # person), "failed" (``error`` says why).
    STATES = ("writing", "questions", "note", "away", "back", "stopped",
              "failed")
    # The ones a worker has something to do for.
    AT_WORK = ("writing", "away")

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # The entry where it was agreed: what came back goes under it, and the
    # errand goes with it (utils/errands.entries_gone, called wherever an
    # entry is removed for good; the database does the same for a row
    # deleted any other way).
    node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # The reply with the offer, where the card stands (the same one, unless
    # the yes was said in a later turn). Its words are not copied here.
    offer_node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="SET NULL"),
        nullable=True, index=True)
    # The errand this one repeats ("Send it again").
    again_of = db.Column(
        db.Integer, db.ForeignKey("errand.id", ondelete="SET NULL"),
        nullable=True, index=True)
    state = db.Column(db.String(16), nullable=False, default="writing",
                      index=True)
    # While away: "searching", "writing_up", "rereading", "checking" or
    # "meaning".
    step = db.Column(db.String(16), nullable=True)
    # A code of utils/errands.FAILURES, never text.
    error = db.Column(db.String(32), nullable=True)
    # The model of both halves, fixed at each press of the person.
    model_id = db.Column(db.String(64), nullable=True)
    note = db.Column(db.Text, nullable=True)
    trail = db.Column(db.Text, nullable=True)
    work = db.Column(db.Text, nullable=True)
    result = db.Column(db.Text, nullable=True)
    # The two entries in the thread. ``result`` and ``trail`` go with the
    # first one (entries_gone).
    result_node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="SET NULL"),
        nullable=True, index=True)
    meaning_node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="SET NULL"),
        nullable=True, index=True)
    # What it used, against the limits (config.ERRAND_MAX_*). ``tries``: how
    # often the request under way was sent.
    requests = db.Column(db.Integer, nullable=False, default=0)
    tries = db.Column(db.Integer, nullable=False, default=0)
    searches = db.Column(db.Integer, nullable=False, default=0)
    pages = db.Column(db.Integer, nullable=False, default=0)
    cost_microdollars = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    # The last sign of work: what the beat goes by.
    touched_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    sent_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    # "That's what I needed" was pressed.
    fine_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", backref="errands")

    def read(self, column):
        """The JSON in *column* ({} or [] when empty)."""
        stored = getattr(self, column)
        if not stored:
            return [] if column == "trail" else {}
        return json.loads(decrypt_content(stored))

    @staticmethod
    def seal(value):
        """*value* as a text column holds it: JSON, encrypted. This and
        ``read`` ask the key service, so both happen before the row is
        locked, never while it is."""
        return None if value is None else encrypt_content(
            json.dumps(value, ensure_ascii=False))


class Node(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # FK columns are NOT auto-indexed in PostgreSQL. Every children lookup
    # (node.children lazy load), ownership scope (user_id / human_owner_id)
    # and thread CTE seeks on these; without indexes each was a sequential
    # scan of the whole table — ~1,700 of them per profile chunk build on
    # a 150k-row table pegged both prod CPUs on 2026-08-27.
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False,
                        index=True)
    parent_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True,
                          index=True)
    human_owner_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                               nullable=True, index=True)
    linked_node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True,
                               index=True)
    node_type = db.Column(db.String(16), nullable=False, default="user")
    # Human-readable permalink slug for PUBLIC nodes (#228): the permalink
    # is /u/<owner username>/<public_slug>. Unique per human owner; null on
    # everything that was never published with a slug.
    public_slug = db.Column(db.String(80), nullable=True, index=True)
    # Model used to generate this node (only populated for node_type='llm')
    llm_model = db.Column(db.String(64), nullable=True)
    content = db.Column(db.Text, nullable=True)
    token_count = db.Column(db.Integer, nullable=False, default=0)
    # NEW: distributed_tokens will hold the portion of an LLM response allocated to this node's author.
    distributed_tokens = db.Column(db.Integer, nullable=False, default=0)

    # Privacy level: controls who can access this node
    # - private: Only the owner can read (default for new nodes)
    # - circles: Shared with the circles and people its author chose
    # - public: Visible to all users
    privacy_level = db.Column(db.String(16), nullable=False, default="private")

    # AI usage permission: controls how AI can use this node's content
    # - none: No AI usage allowed
    # - chat: AI can use for generating responses (not for training)
    # - train: AI can use for training data
    ai_usage = db.Column(db.String(16), nullable=False, default="none")

    # -------------------------- Voice‑Mode columns ---------------------------
    # If the user recorded audio while creating this node, the file is stored
    # locally (or on S3) and the URL/path is saved here.  Null when no original
    # recording exists.
    audio_original_url = db.Column(db.String, nullable=True)

    # When a TTS version of the node is generated (only if the user did not
    # record original audio), the resulting file URL/path is stored here.
    audio_tts_url = db.Column(db.String, nullable=True)

    # Duration (in seconds) of the original recording or generated TTS.  Filled
    # asynchronously; may be null initially.
    audio_duration_sec = db.Column(db.Float, nullable=True)

    # MIME type of the stored audio (e.g. "audio/webm;codecs=opus").
    audio_mime_type = db.Column(db.String, nullable=True)

    # -------------------------- Async Task Tracking columns ---------------------------
    # Transcription task tracking
    transcription_status = db.Column(db.String(20), nullable=True)  # pending, processing, completed, failed
    transcription_task_id = db.Column(db.String(255), nullable=True)
    transcription_error = db.Column(db.Text, nullable=True)
    transcription_progress = db.Column(db.Integer, default=0)  # 0-100%
    transcription_started_at = db.Column(db.DateTime, nullable=True)
    transcription_completed_at = db.Column(db.DateTime, nullable=True)
    # When an audio upload last received a piece (or was handed to
    # transcription): how long it counts among the account's uploads in
    # progress, and whether it still takes pieces
    # (utils/recording_limits.UPLOAD_COUNTS_FOR). NULL for entries
    # that are not uploads, and for uploads from before it was kept.
    upload_activity_at = db.Column(db.DateTime, nullable=True)
    # An audio upload's seconds, while it waits for its transcript: from its
    # size at its start, then as the transcription task measures it. It
    # counts toward the account's usage at a start
    # (utils/recording_limits.pending_audio_seconds). NULL for other entries.
    audio_pending_seconds = db.Column(db.Float, nullable=True)

    # LLM completion task tracking
    llm_task_id = db.Column(db.String(255), nullable=True)
    llm_task_status = db.Column(db.String(20), nullable=True)  # pending, processing, completed, failed
    llm_task_progress = db.Column(db.Integer, default=0)
    llm_task_error = db.Column(db.Text, nullable=True)
    # JSON list of user-facing warnings emitted during the task
    # (e.g. unrecognized {user_export} param keys). Surfaced to the
    # frontend via /nodes/<id>/llm-status and rendered as toasts by
    # useLlmTaskWarnings. Generic — any future task can append via
    # backend.utils.task_warnings.record_task_warning.
    llm_task_warnings = db.Column(db.Text, nullable=True)

    # TTS generation task tracking
    tts_task_id = db.Column(db.String(255), nullable=True)
    tts_task_status = db.Column(db.String(20), nullable=True)  # pending, processing, completed, failed
    tts_task_progress = db.Column(db.Integer, default=0)

    # Streaming transcription fields
    # Indicates this node is using streaming transcription mode
    streaming_transcription = db.Column(db.Boolean, default=False)
    # Total expected chunks (set when recording starts with known interval)
    streaming_total_chunks = db.Column(db.Integer, nullable=True)
    # Number of chunks that have completed transcription
    streaming_completed_chunks = db.Column(db.Integer, default=0)
    # Session ID for streaming upload (groups chunks together)
    streaming_session_id = db.Column(db.String(64), nullable=True)

    # Tool call metadata for LLM nodes (JSON list of tool call logs), as
    # stored (utils/tool_record): each entry's name and status as they
    # are, the whole list encrypted beside them. Rows written before that
    # hold the list itself. Code reads and writes ``tool_calls_meta``
    # below, which gives and takes the list as JSON text; SQL filters on
    # ``Node.tool_calls_meta`` match the stored names.
    tool_calls_meta_stored = db.Column("tool_calls_meta", db.Text,
                                       nullable=True)

    # The reply's text so far while an LLM node is being generated (#367),
    # for display only. `content` stays final-only, so embeddings, exports,
    # context building and the scrubs never see partial text. Encrypted
    # like `content` (one DEK per generation); written without bumping
    # updated_at; cleared in the same commit that sets the final content.
    streaming_content = db.Column(db.Text, nullable=True)
    # A live call (docs/LIVE-CALL.md): the person began to speak while this
    # reply was being said, after they had heard this many characters of
    # its text. The model reads one line at that place
    # (utils/live_call_text.with_heard_line); people see the rest of the
    # reply apart from what was said (utils/interrupted). None: not
    # interrupted.
    heard_chars = db.Column(db.Integer, nullable=True)

    # Session kind of an agentic thread root: the UserPrompt.prompt_key
    # ('voice' / 'textmode') the prompt was attached under. Stamped by
    # attach_context_artifacts and KEPT when a per-thread prompt edit
    # detaches the prompt reference (nodes.py detach_prompt). Agentic
    # detection (tools, proposal parsing, mode notes) reads this via
    # get_prompt_key() — before this column it read only the linked prompt,
    # so detaching silently turned the thread non-agentic and the model
    # wrote its tool calls as prose. None on ordinary nodes.
    prompt_key = db.Column(db.String(64), nullable=True)

    # Which home card started this thread, on its ROOT node only: "glean"
    # for a Voice / Text session started from the Glean card (#435), whose
    # every turn then offers the Glean button; "own_home" for one started
    # with a question of the person's own Home page (utils/own_home), whose
    # first message is that question; NULL for everything else
    # (the Reflect card, older threads), which offer "Glean for this
    # reflection" in the entry's menu instead (utils/glean.py).
    # On an entry said in a live conversation: which one ("call:" and the
    # beginning of its id, utils/live_call.call_mark).
    started_from = db.Column(db.String(16), nullable=True)

    # Within-turn retrieval chaining (#158): when a text-mode LLM node makes
    # a retrieval tool call, it is finalized as an interim node and a
    # continuation node is created to hold the answer. This self-FK links the
    # interim node to its continuation so callers can follow the chain to the
    # final answer within a single turn.
    continuation_node_id = db.Column(
        db.Integer, db.ForeignKey("node.id"), nullable=True,
        index=True
    )

    # Pin-to-profile: surfaces any node on the Profile page & Log
    pinned_at = db.Column(db.DateTime, nullable=True)
    pinned_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True)

    # Circles: the entry whose audience decides who reads this node. Only
    # read while privacy_level is "circles". An entry its author shared
    # points at itself (its audience is in NodeCircle / NodeReader); a
    # reply in a shared thread points at that entry, so the whole thread
    # has one audience. NULL = not shared with anyone: a "circles" node
    # without it behaves as private (old rows, old clients, #588).
    # Set only by the code that shares an entry (circles.set_audience,
    # the apply-to-replies cascade) and by the explicit reply paths:
    # circles.join_reply (a person's typed, recorded or uploaded reply
    # into the thread) and circles.join_ai_reply (an AI reply one of the
    # thread's people asked for under a node of the thread; it is set
    # there also on a reply its requester keeps private). Nothing else
    # that is created under a shared node joins its audience: a prompt
    # node (Voice, Text mode, Glean) and what is written below it, a
    # node type added later. They keep the level they were created with,
    # and a "circles" level without this pointer is private.
    # No foreign key on purpose: on a reply it is also the lasting
    # record of whose thread the node was written
    # into, and it must outlive the entry. A pointer whose entry is gone
    # reads as "someone else's, closed" (privacy.py, circles.py).
    audience_root_id = db.Column(db.Integer, nullable=True, index=True)
    # Circles, on a shared entry: what an AI reply asked for in its thread
    # may be written from. NULL: what the person who asks can read, with
    # the prompts of the thread filled from their own profile, memory and
    # the rest. "thread": this thread alone (circles.LOORE_READS_THREAD).
    circle_loore_reads = db.Column(db.String(16), nullable=True)
    # Circles, on an AI reply: what its request held, recorded when it was
    # made, as JSON (circles.record_written_with): kinds of documents, ids
    # of entries and names of tools, never their text. The share step tells
    # the reply's owner. NULL: not recorded.
    written_with = db.Column(db.Text, nullable=True)

    # Soft-delete: non-NULL means scheduled for cleanup after SOFT_DELETE_GRACE_DAYS.
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)

    # Stable per-message identity used to deduplicate imported data.
    # Scoped per importing human (see import_data.py). NULL for
    # natively-created nodes. Keys are short ("chatgpt:<uuid>") or a
    # sha256 hex digest, so they always fit String(255).
    source_key = db.Column(db.String(255), nullable=True, index=True)
    # Where the node came from. NULL = written in Loore (the default and
    # main source, never rendered). Imports stamp the platform:
    # "twitter" | "chatgpt" | "claude" | "markdown" | "docx" | "pdf". Deliberately
    # platform-only, NOT provenance (own export vs. Loore-fetched public
    # data): dedup runs on source_key and a re-import must match.
    origin = db.Column(db.String(16), nullable=True, index=True)
    # HOW an imported node reached Loore — the provenance that `origin`
    # deliberately leaves out. Recorded so the open decision on public-
    # sourced content (#295: should a public tweet be public on Loore?)
    # can be applied later without guessing which rows it covers:
    #   "archive_upload" — the user uploaded their own export (Twitter zip,
    #                      ChatGPT/Claude/markdown). May hold a protected
    #                      account's tweets, so NOT vouched public.
    #   "prefill_ca"     — Loore fetched it from the Community Archive:
    #                      public by construction.
    #   "prefill_x"      — Loore fetched it via the X API; the pre-fill
    #                      refuses protected accounts, so public at fetch.
    #   "import_ca"      — the person had Loore fetch their own tweets
    #                      from the Community Archive, by the X account
    #                      they proved is theirs (A.184). Public by
    #                      construction like prefill_ca, but the person's
    #                      own import: never withheld after a no to the
    #                      tweet seed, and counted as their own writing
    #                      wherever pre-filled tweets are not.
    #   "errand_result"  — what an errand brought back from the web (A.240),
    #   "errand_meaning" — and Loore's words about it: not imported, but
    #                      not written by the person either.
    # NULL = written in Loore, or imported before this column existed.
    # Never part of dedup: source_key alone decides a re-import match.
    provenance = db.Column(db.String(16), nullable=True)
    # One imported item saved as several entries (the chapters of a Word
    # or PDF document, the parts of a file or message above the per-entry
    # cap): every entry of it holds the same random token (uuid4 hex),
    # while source_key sits on its last entry only. A re-import finds the
    # item's other entries by it (#638). NULL for an item saved as one
    # entry, for anything written in Loore, and for items imported
    # before this column existed. Says nothing about the content.
    split_item = db.Column(db.String(32), nullable=True, index=True)
    # Which press of Send made this entry (utils/send_once, docs/SEND-ONCE.md):
    # a SHA-256 of the form's random key, the text and its settings, so that
    # Send pressed again after a lost answer finds the entry instead of
    # making a second one (#1008). The key itself is not stored. NULL for
    # every entry that no form with a key sent.
    send_key = db.Column(db.String(64), nullable=True)
    # On a model-written node: "x_api" when the call that wrote it carried
    # posts Loore fetched through the X API (or text a model wrote from
    # them), so the text may repeat them (#689). The node is Chat at most,
    # Train is never offered for it, and the training licence reads it as
    # Chat. NULL = nothing of the kind (every node written before #689,
    # and replies written from other people's saved writing, which may be
    # Train: Peter, 2026-09-29). utils/privacy.unlicensed_input reads it.
    unlicensed_input = db.Column(db.String(16), nullable=True)

    # DB-level backstop against concurrent imports racing past the
    # application dedup check. NULL source_key rows are exempt (both
    # PostgreSQL and SQLite treat NULLs as distinct in unique indexes).
    __table_args__ = (
        db.UniqueConstraint(
            "human_owner_id", "source_key",
            name="uq_node_human_owner_source_key",
        ),
        # One entry per press of Send (send_key above). Only the rows that
        # have a key are in it.
        db.Index("uq_node_human_owner_send_key", "human_owner_id",
                 "send_key", unique=True,
                 postgresql_where=db.text("send_key IS NOT NULL")),
        # The public listings (Commons feed, sitemap, a person's public
        # page) read the public nodes, newest first, and keep the tops of
        # threads (utils/public_threads). Public nodes are a small part
        # of the table: with this index those queries read only them.
        db.Index("ix_node_public_created_at", "created_at",
                 postgresql_where=db.text("privacy_level = 'public'")),
        # The public prompt roots (utils/public_threads
        # .public_prompt_roots): every public listing looks them up
        # first, by owner or all of them. A few rows, so the lookup reads
        # neither the account's nor all the public nodes.
        db.Index("ix_node_public_prompt_root", "human_owner_id",
                 postgresql_where=db.text(
                     "privacy_level = 'public' AND parent_id IS NULL "
                     "AND prompt_key IS NOT NULL")),
    )

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Self–referential relationships…
    children = db.relationship("Node", backref=db.backref("parent", remote_side=[id]),
                               lazy=True, foreign_keys=[parent_id])
    linked_children = db.relationship("Node", backref=db.backref("linked_parent", remote_side=[id]),
                                      lazy=True, foreign_keys=[linked_node_id])
    # ----- Artifact helpers ------------------------------------------------

    @property
    def is_system_prompt(self):
        """True when this node is an agentic session's system prompt: it
        links a UserPrompt version, or carries the prompt_key stamp left
        behind when a per-thread edit detached that link. Display code
        (Log cards, the mode badge, search exclusion) keys off
        this; use has_artifact("prompt") when the question is whether the
        content still resolves from a linked version."""
        return self.get_prompt_key() is not None

    def get_prompt_key(self):
        """The prompt key this node was started under, or None.

        The stamped column first (survives a detached reference); else the
        linked prompt's key, for roots attached before the column existed.
        """
        if self.prompt_key:
            return self.prompt_key
        prompt = self.get_artifact("prompt")
        return prompt.prompt_key if prompt is not None else None

    def get_artifact_row(self, artifact_type):
        """Return the NodeContextArtifact row for *artifact_type*, or None."""
        for a in self.context_artifacts:
            if a.artifact_type == artifact_type:
                return a
        return None

    def get_artifact_id(self, artifact_type):
        """Return the artifact PK for *artifact_type*, or None."""
        row = self.get_artifact_row(artifact_type)
        return row.artifact_id if row else None

    def has_artifact(self, artifact_type):
        return self.get_artifact_row(artifact_type) is not None

    def get_user_artifacts(self):
        """Load pinned UserArtifact instances ({kind: artifact}).

        Multiple "user_artifact" rows may exist per node (one per kind,
        pinned at session start — #191). A version the user deleted
        (#603) is left out: the session's instructions, exports and
        quote preambles no longer carry it.
        """
        result = {}
        for a in self.context_artifacts:
            if a.artifact_type != "user_artifact":
                continue
            row = UserArtifact.get_live(a.artifact_id)
            if row is not None:
                result[row.kind] = row
        return result

    def get_artifact(self, artifact_type):
        """Load and return the actual model instance for *artifact_type*."""
        row = self.get_artifact_row(artifact_type)
        if row is None:
            return None
        if artifact_type == "prompt":
            return UserPrompt.query.get(row.artifact_id)
        if artifact_type == "profile":
            return UserProfile.query.get(row.artifact_id)
        if artifact_type == "todo":
            return UserTodo.query.get(row.artifact_id)
        if artifact_type == "recent_context":
            return UserRecentContext.query.get(row.artifact_id)
        # ai_preferences is a UserArtifact now (#158 Slice 5), resolved via
        # get_user_artifacts() like other artifact kinds — not here.
        return None

    # ----- Content ---------------------------------------------------------

    def set_content(self, plaintext: str, dek=None):
        """Store content: plaintext for PUBLIC nodes, KMS-envelope
        encrypted otherwise (#257). Public content is public — encrypting
        it only adds a KMS call per write and per profile/context read.
        Set privacy_level BEFORE calling this (constructor kwarg or
        set_privacy_level).

        *dek*: a data key from encryption.new_dek() shared by a bulk
        writer (an import), so many nodes cost one KMS call instead of
        one each. Same ENC:v2 envelope; decrypt_content reads it.

        Public text that itself begins with ENC:v1:/ENC:v2: is encrypted
        too: reads decrypt by that prefix (public rows from before #257
        are still stored encrypted), so storing such text as it is would
        make it read as something else.

        Without *dek*, a node that holds a tool record takes the
        record's data key for its text (a reply's placeholder is written
        with its record; the reply task then writes the text), so a
        reply keeps one key and its text and record are read with one
        key-service call. The text is encrypted afresh either way."""
        if self.privacy_level == "public" and not is_encrypted(plaintext):
            self.content = plaintext
            return
        if dek is None:
            dek = self._tool_record_key()
        if dek is not None:
            self.content = encrypt_with_dek(plaintext, dek)
        else:
            self.content = encrypt_content(plaintext)

    def _tool_record_key(self):
        """The data key the node's tool record is stored under, or None."""
        from backend.utils.encryption import dek_of
        return dek_of(tool_record.sealed_part(self.tool_calls_meta_stored))

    def set_privacy_level(self, level: str, dek=None):
        """The one sanctioned way to change privacy_level: moves the
        stored content across the encryption boundary with it —
        leaving public encrypts, becoming public decrypts. *dek* as in
        set_content. Text that begins with ENC:v1:/ENC:v2: stays
        encrypted when it becomes public, as set_content stores it."""
        self.privacy_level = level
        if not self.content:
            return
        if level == "public":
            if is_encrypted(self.content):
                plaintext = decrypt_content(self.content)
                if not is_encrypted(plaintext):
                    self.content = plaintext
        elif not is_encrypted(self.content):
            if dek is None:
                dek = self._tool_record_key()   # as set_content
            self.content = (encrypt_with_dek(self.content, dek)
                            if dek is not None
                            else encrypt_content(self.content))

    def hold_content(self, text):
        """Keep *text* as this object's content for as long as the object
        lives (one task's session): get_content returns it from now on,
        also after a commit expires the row. Nothing is written. The
        completion task holds a prompt someone else shared with the
        requester at the text the requester agreed to, so a later edit of
        the prompt cannot reach the reply being built."""
        self._held_content = text

    def get_content(self) -> str:
        """The text as people see it: decrypted, without its language marks
        (utils/language_marks). Whatever stores a changed version of it
        starts from ``get_raw_content`` or uses ``language_marks.carried``,
        or the entry loses its marks."""
        return language_marks.visible(self.get_raw_content())

    def get_raw_content(self) -> str:
        """Get decrypted content, with its language marks: only for the edit
        window, the voice and the person's own download. A model gets
        ``get_content_for_model``. Resolves from linked UserPrompt if set."""
        held = getattr(self, "_held_content", None)
        if held is not None:
            return held
        # Artifact-based prompt resolution
        prompt_artifact = self.get_artifact_row("prompt")
        if prompt_artifact is not None:
            prompt = UserPrompt.query.get(prompt_artifact.artifact_id)
            return prompt.get_content() if prompt else ""
        if self.content is None:
            return ""
        return decrypt_content(self.content)

    def get_content_for_model(self) -> str:
        """The text for a model that reads the thread: as people see it, and
        which passages are in another language (language_marks.for_model).
        The same bytes every time (the prompt cache)."""
        return language_marks.for_model(self.get_raw_content())

    def get_streaming_content(self) -> str:
        """The reply's partial text while it is generated (#367), or ""."""
        if not self.streaming_content:
            return ""
        return decrypt_content(self.streaming_content)

    # ----- Tool record ------------------------------------------------------

    @hybrid_property
    def tool_calls_meta(self):
        """The reply's tool record as JSON text (a list of entries), or
        None. Read from the stored form (utils/tool_record); the result
        is kept on the instance while the stored value stays the same, so
        the many readers of one request decrypt it once."""
        stored = self.tool_calls_meta_stored
        if not stored:
            return stored
        cached = self.__dict__.get("_tool_record_read")
        if cached is not None and cached[0] == stored:
            return cached[1]
        text = tool_record.read(stored)
        self.__dict__["_tool_record_read"] = (stored, text)
        return text

    @tool_calls_meta.inplace.setter
    def _set_tool_calls_meta(self, value):
        """Store the tool record. Whatever the reply's privacy level: the
        full record is its owner's only (utils/tool_meta), so it is
        encrypted under a public reply too. The data key is the one the
        entry's text is stored under when there is one; then the
        record's own earlier key; else a new one. set_content takes the
        record's key in turn, so a reply's text and record stay under
        one key whichever is written first, and reading both is one
        key-service call (a public reply's record, and a reply whose
        text was written with a bulk writer's key after its record,
        have a key of their own)."""
        if not value:
            self.tool_calls_meta_stored = value
            self.__dict__.pop("_tool_record_read", None)
            return
        if self.tool_calls_meta_stored:
            try:
                if self.tool_calls_meta == value:
                    return   # unchanged: the row is not written again
            except Exception:  # noqa: BLE001 - unreadable: replaced below
                pass
        stored = tool_record.store(
            value, near=(self.content, self.tool_calls_meta_stored))
        self.tool_calls_meta_stored = stored
        self.__dict__["_tool_record_read"] = (stored, value)

    @tool_calls_meta.inplace.expression
    @classmethod
    def _tool_calls_meta_expression(cls):
        return cls.tool_calls_meta_stored

@event.listens_for(Node, "before_insert")
@event.listens_for(Node, "before_update")
def _enforce_node_content_encryption(mapper, connection, node):
    """Invariant: a non-public node never persists plaintext while
    encryption is on. Every sanctioned writer (set_content /
    set_privacy_level) already satisfies this; the hook is the backstop
    for a missed path (#256 was exactly that) — it heals the row and
    logs loudly so the offending writer gets fixed."""
    if (node.content and node.privacy_level != "public"
            and is_encryption_enabled() and not is_encrypted(node.content)):
        logger.warning(
            "Node %s (%s) reached persist with plaintext content — "
            "encrypting; fix the writer (use set_content/set_privacy_level)",
            node.id, node.privacy_level)
        node.content = encrypt_content(node.content)


class Circle(db.Model):
    """A named list of people, owned by one user. Only the owner sees the
    circle, its name and who is in it."""
    __tablename__ = "circle"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    name = db.Column(db.String(80), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)


class CircleMember(db.Model):
    """A person in a circle. ``entries_from`` is the "Only new entries"
    cut-off: NULL = the member reads everything shared with the circle;
    a time = only what was shared with it from then on."""
    __tablename__ = "circle_member"
    id = db.Column(db.Integer, primary_key=True)
    circle_id = db.Column(
        db.Integer, db.ForeignKey("circle.id", ondelete="CASCADE"),
        nullable=False, index=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    entries_from = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    __table_args__ = (
        db.UniqueConstraint("circle_id", "user_id",
                            name="uq_circle_member_circle_user"),
    )


class NodeCircle(db.Model):
    """An entry shared with a circle. Who that is, is read from the
    circle's members when someone opens the entry, so removing a person
    closes it to them at once. ``shared_at`` is compared with a member's
    ``entries_from``."""
    __tablename__ = "node_circle"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=False, index=True)
    circle_id = db.Column(
        db.Integer, db.ForeignKey("circle.id", ondelete="CASCADE"),
        nullable=False, index=True)
    shared_at = db.Column(db.DateTime, default=datetime.utcnow,
                          nullable=False)
    __table_args__ = (
        db.UniqueConstraint("node_id", "circle_id",
                            name="uq_node_circle_node_circle"),
    )


class NodeReader(db.Model):
    """A person named for one entry only (no circle is made)."""
    __tablename__ = "node_reader"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=False, index=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    # Only in a thread of two (utils/thread_of_two): the other person's
    # entries this one has had on the screen (ids, a JSON list), and True
    # when Home shows this one no line about new ones. Neither is ever
    # shown to the other person.
    seen_ids = db.Column(db.Text, nullable=True)
    no_line = db.Column(db.Boolean, nullable=True)
    __table_args__ = (
        db.UniqueConstraint("node_id", "user_id",
                            name="uq_node_reader_node_user"),
    )


class ThreadOfTwo(db.Model):
    """A shared entry Loore opened for two people
    (utils/thread_of_two): who they are, also after one of them left.
    ``node_id`` is NULL once both have left and the entry is purged: the
    two are not introduced to each other again. The row goes with either
    account."""
    __tablename__ = "thread_of_two"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="SET NULL"),
        nullable=True, unique=True)
    first_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    second_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)


class CircleMute(db.Model):
    """``user_id`` chose "Don't show <name>'s entries" for
    ``muted_user_id``: no notes about that person's shared entries, and
    the entries are closed to ``user_id`` while the row exists. Only
    ``user_id`` ever sees it."""
    __tablename__ = "circle_mute"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    muted_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    __table_args__ = (
        db.UniqueConstraint("user_id", "muted_user_id",
                            name="uq_circle_mute_user_muted"),
    )


class NodeContextArtifact(db.Model):
    """Generic join table linking nodes to versioned context artifacts.

    artifact_type is one of: "prompt", "profile", "todo"
    artifact_id references the PK in the corresponding table
    (UserPrompt, UserProfile, UserTodo).
    """
    __tablename__ = "node_context_artifact"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(
        db.Integer,
        db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    artifact_type = db.Column(db.String(32), nullable=False)
    artifact_id = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # The cascade is on the node's side (#786): deleting a node through
    # the ORM deletes its pins (one SELECT; no passive_deletes, so it also
    # holds where foreign keys are not enforced, e.g. sqlite tests), and
    # deleting a pin deletes nothing else. It used to sit on this side, so
    # an edit that dropped a placeholder (sync_context_artifacts deletes
    # the pin) deleted the entry: a 500 on Postgres, the entry gone on
    # sqlite. Bulk deletes of nodes bypass this; the foreign key's
    # ON DELETE CASCADE covers them where it is enforced (Postgres).
    node = db.relationship(
        "Node",
        backref=db.backref("context_artifacts",
                           cascade="all, delete-orphan"),
    )

    # artifact_id is part of the key because "user_artifact" is a multi-row
    # type (#158) — one pinned row per artifact kind on the same node. A
    # (node_id, artifact_type) unique constraint wrongly forbade that and
    # 500'd attach_context_artifacts whenever a user had 2+ artifact kinds.
    # Including artifact_id still prevents exact-duplicate pins while allowing
    # the per-kind rows (single-row types pin one artifact_id, so unaffected).
    __table_args__ = (
        db.UniqueConstraint(
            'node_id', 'artifact_type', 'artifact_id',
            name='uq_node_artifact_type_id',
        ),
    )


class Thread(db.Model):
    """Thread-level metadata, keyed by the thread's ROOT node (a thread is
    its root). Today that is the user-given name the Log card shows in
    place of the entry's own first-line title.

    Kept off the node table on purpose: a name belongs to the thread, not
    to a node, and a node column would carry it on every row while leaving
    "root only" to the routes. This table makes the ownership explicit and
    gives later thread metadata (tags, archive state, …) a home without
    widening the hot node table.

    A row exists only while the thread has a name — clearing the name
    deletes the row. The name is user-authored text, so it is KMS-envelope
    encrypted like content; the Log batches its DEK unwrap with the page's
    preview DEKs (one extra unwrap per NAMED thread on a Log page).
    """
    __tablename__ = "thread"
    root_node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Encrypted (see set_name / get_name). Plaintext length is capped by
    # the route (THREAD_NAME_MAX_LEN), not the column.
    name = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # ORM delete of the root removes the row (one SELECT per purged root
    # — no passive_deletes, so it also holds where FK enforcement is off,
    # e.g. sqlite tests); the DB cascade covers bulk deletes that bypass
    # the ORM (the user data purge deletes the rows explicitly as well).
    root = db.relationship(
        "Node",
        backref=db.backref(
            "thread", uselist=False, cascade="all, delete-orphan",
        ),
    )

    def set_name(self, plaintext: str):
        self.name = encrypt_content(plaintext)

    def get_name(self) -> str:
        return decrypt_content(self.name)


class NodeVersion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Which node this version belongs to
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=False,
                        index=True)
    # The prior content of the node
    content = db.Column(db.Text, nullable=False)
    timestamp = db.Column(db.DateTime, default=datetime.utcnow)

    # Optional backreference, if you need to access versions from a Node instance:
    node = db.relationship("Node", backref="versions")

    def set_content(self, plaintext: str):
        """Set content with encryption."""
        self.content = encrypt_content(plaintext)

    def get_content(self) -> str:
        """Get decrypted content, with its language marks."""
        return decrypt_content(self.content)

class Draft(db.Model):
    """
    Temporary storage for auto-saved drafts.
    Drafts are private - only visible to the user who created them.
    Deleted when the user saves or discards their work.

    Also used for streaming transcription sessions - audio chunks are
    uploaded and transcribed in real-time, with transcript text appended
    to the draft content as each chunk completes.
    """
    id = db.Column(db.Integer, primary_key=True)
    # The user who owns this draft
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    # If editing an existing node, store its ID; null for new node drafts
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True, index=True)
    # Parent node ID for new node creation drafts
    parent_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True, index=True)
    # The draft content
    content = db.Column(db.Text, nullable=False, default="")
    # Timestamps
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Streaming transcription fields
    session_id = db.Column(db.String(36), nullable=True, unique=True, index=True)  # UUID for streaming session
    streaming_status = db.Column(db.String(20), nullable=True)  # recording, finalizing, completed, failed
    streaming_total_chunks = db.Column(db.Integer, nullable=True)  # Total chunks expected (set on finalize)
    streaming_completed_chunks = db.Column(db.Integer, default=0)  # Chunks transcribed so far
    # Family-only audio MIME ('audio/webm' or 'audio/mp4') chosen by the
    # frontend MediaRecorder negotiation. Set on chunk 0 after the init
    # segment is successfully parsed; chunks 1+ are rejected if their mime
    # family disagrees. Default 'audio/webm' keeps in-flight pre-deploy
    # sessions on their existing path.
    streaming_mime_type = db.Column(db.String(64), nullable=True, default='audio/webm')
    # Workflow label: 'Reflect', 'Orient', etc. Set on init for recovery UI.
    label = db.Column(db.String(20), nullable=True)
    # The settings for when this draft becomes a node. A recording's: the ones
    # it was started with, or chosen since. A typed draft's (A.245): each only
    # once the person chose it by hand in the form, else NULL; read them
    # through utils/draft_settings.
    privacy_level = db.Column(db.String(20), nullable=True)
    ai_usage = db.Column(db.String(20), nullable=True)
    # A recording for whose text an AI usage was chosen since it began (A.245),
    # also the same one: the one it was started with, by which its audio is
    # turned into text (utils/recording_ai_usage). NULL: none was chosen, and
    # ``ai_usage`` is the one it was started with. A recording made for late
    # pieces (A.247) has it from its start: the one of the recording they
    # belong to.
    started_ai_usage = db.Column(db.String(20), nullable=True)

    # Server-side LLM generation: stores the LLM node ID when the finalize
    # task kicks off LLM + TTS server-side (lock-screen workflow).
    llm_node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True, index=True)

    # User-facing warning emitted during the streaming finalize task —
    # e.g. a misconfigured {user_export} placeholder rejected before LLM
    # dispatch. Surfaced via the SSE all_complete event and rendered as
    # a toast by the voice frontend. Generic; any abort-with-message
    # condition can use it.
    streaming_warning = db.Column(db.Text, nullable=True)

    # Last sign of life from the tab recording this session: chunk
    # uploads and the transcription SSE heartbeat stamp it; the tab's
    # release (on pagehide, unmount or cancel) clears it. A 'recording'
    # session stamped recently is live, and no other view may complete
    # or recover it (#320).
    # See backend/utils/streaming_session.py.
    streaming_heartbeat_at = db.Column(db.DateTime, nullable=True)

    # The device (or tab) that records this session (#388): its key is
    # set at init and by the claim of a device that continues the
    # session. Finalize, release and the transcription stream of another
    # device are refused; its pieces are taken, each into the stretch it
    # was recorded in (#769, utils/recording_pieces). NULL for a session
    # started by a client older than #388. See
    # backend/utils/recording_device.py.
    streaming_device_key = db.Column(db.String(64), nullable=True)

    # When the writer's last audio came (or it started or claimed the
    # recording). A recording that is only paused has other signs of life
    # but no audio: those count for ALIVE_WITHOUT_AUDIO after it, and
    # another device may take it over by hand once the audio is
    # LIVE_SESSION_WINDOW_SEC old (utils/streaming_session, #752). NULL for
    # a recording started before this was kept.
    streaming_audio_at = db.Column(db.DateTime, nullable=True)
    # The writer said it still holds the recording (paused, or sending):
    # live until then (POST /streaming/<id>/alive, #752).
    streaming_alive_until = db.Column(db.DateTime, nullable=True)
    # What the writer's Stop announced: one past the last piece of its
    # stretch (utils/recording_pieces); streaming_total_chunks is the
    # count of the whole recording's pieces. NULL until then, and for a
    # recording that ended without its writer's Stop.
    streaming_end_index = db.Column(db.Integer, nullable=True)
    # From here on the recording takes no more pieces: its text is put
    # together, or it was taken by a form or saved. What still comes gets a
    # recording of its own (utils/recording_pieces, #752, #987).
    streaming_closed_at = db.Column(db.DateTime, nullable=True)
    # What the writer's Stop asked for (label, thread, model, app), for the
    # task that finishes the recording, and how many of its runs began and
    # never ended; and when that task last showed itself. When it is lost,
    # another run follows (utils/recording_finish). NULL before the Stop.
    streaming_finish = db.Column(db.JSON, nullable=True)
    streaming_finish_at = db.Column(db.DateTime, nullable=True)

    # An edit draft (node_id): the entry's text the form was opened on, as
    # the form sends it with each autosave; encrypted like content. When it
    # is no longer the entry's text, the draft was written on an older
    # version (routes/drafts._older_than_entry): it is offered beside the
    # entry's current text instead of being loaded, so its Save can't put
    # the older text over a newer one. NULL for new-entry drafts and for
    # drafts saved by clients that don't send it.
    base_content = db.Column(db.Text, nullable=True)

    # The writing form that wrote this draft last (a random key of its own)
    # and the revision of its text then (A.246). No key: a client that
    # doesn't name its form wrote it, or was given it. No revision: no form
    # has written there since A.246, only a recording's transcription has.
    # See backend/utils/draft_forms.py.
    form_key = db.Column(db.String(64), nullable=True)
    form_revision = db.Column(db.Integer, nullable=True)

    # Relationships
    user = db.relationship("User", backref="drafts")
    node = db.relationship("Node", foreign_keys=[node_id])
    parent = db.relationship("Node", foreign_keys=[parent_id])

    def set_content(self, plaintext: str):
        """Set content with encryption."""
        self.content = encrypt_content(plaintext)

    def get_content(self) -> str:
        """Get decrypted content."""
        return decrypt_content(self.content)

    def set_base_content(self, plaintext):
        """The entry's text the edit draft was written on (None: unknown)."""
        self.base_content = (None if plaintext is None
                             else encrypt_content(plaintext))

    def get_base_content(self):
        """The entry's text the edit draft was written on, or None."""
        if self.base_content is None:
            return None
        return decrypt_content(self.base_content)


class UserProfile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    # Which user this profile belongs to
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    # The profile content (generated by LLM or written by user)
    content = db.Column(db.Text, nullable=False)
    # Who generated/wrote this profile: "user" or model ID like "gpt-5", "claude-sonnet-4.5"
    generated_by = db.Column(db.String(64), nullable=False)
    # Number of tokens used to generate this profile (0 if user-written)
    tokens_used = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Privacy level: controls who can access this profile
    # Default for profiles is 'private' (only owner can see)
    privacy_level = db.Column(db.String(16), nullable=False, default="private")

    # AI usage permission: controls how AI can use this profile's content
    # Default is 'chat' — profiles are AI-generated and need to be readable by AI
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")

    # Cumulative source data tokens the profile is based on
    source_tokens_used = db.Column(db.Integer, nullable=True, default=0)
    # Timestamp cursor: created_at of last included Node
    source_data_cutoff = db.Column(db.DateTime, nullable=True)
    # When the window this version covers was rendered. The continue rule
    # (backend/tasks/exports.should_continue_chain) treats unread data that
    # existed at that moment as an unfinished chain and data written after
    # it as organic growth, so writing during a version's own generation
    # never produces a stray small chunk. Null on versions saved before the
    # column existed (the rule falls back to created_at) and on integrations.
    source_rendered_at = db.Column(db.DateTime, nullable=True)
    # Cumulative {origin: {"nodes": n, "tokens": t}} over every chunk
    # that fed this profile (NULL origin keyed "loore"). Lets an update
    # tell the model the base was e.g. 100% public tweets while the new
    # data is the first Loore-native writing.
    source_origin_stats = db.Column(db.JSON, nullable=True)
    # Distinguishes initial, update, iterative, and user edits
    generation_type = db.Column(db.String(16), nullable=True, default="initial")
    # Links to previous profile version used as input (chain tracing)
    parent_profile_id = db.Column(
        db.Integer, db.ForeignKey("user_profile.id"), nullable=True
    )
    # On a merge step of a rebuild (#183) and a window set's final: the
    # version the user wrote that this version merged, the newest when it
    # merged several. A plain id, not a foreign key: it only points within
    # one user's rows.
    merged_profile_id = db.Column(db.Integer, nullable=True)
    # Every version of the user's this one merged, oldest first, also one
    # of which nothing was left to merge because newer ones changed its
    # lines again (#619; utils/profile_edits). A window set's final names
    # every one it stands for, those its base contains too. A later rebuild
    # finds the user's versions through it. Null where nothing was merged,
    # and on a merge saved before the list existed: that one read
    # ``merged_profile_id`` and the older rounds of edits it carries.
    merged_profile_ids = db.Column(db.JSON, nullable=True)
    # The versions of the user's this one does not contain and that are
    # still to be merged into the profile, oldest first, as of when it was
    # saved (#619; utils/profile_edits.note_waiting). Null on versions
    # saved before the list existed and on those that are never the
    # profile in use (a set's windows and groups, a version marked None).
    waiting_profile_ids = db.Column(db.JSON, nullable=True)
    # Independent versions of a large build (#545,
    # backend/tasks/profile_windows.py): the window set a "window",
    # "window_skip", "group" or final "integration" row belongs to. Every
    # row of one set carries the same id; a later update adds windows to
    # the user's current set.
    window_set = db.Column(db.String(32), nullable=True, index=True)
    # The exclusive start of the writing a window, skipped window or group
    # covers: the previous window's cutoff. None on the first window of a
    # set built from the start of the writing.
    covers_start = db.Column(db.DateTime, nullable=True)

    # --- Voice‑Mode fields ---
    audio_tts_url = db.Column(db.String, nullable=True)
    tts_task_id = db.Column(db.String(255), nullable=True)
    tts_task_status = db.Column(db.String(20), nullable=True)
    tts_task_progress = db.Column(db.Integer, default=0)
    # When the current speech run was started by the route
    # (utils/audio_storage.claim_tts_start, PROFILE_TTS_START_HELD_FOR).
    tts_requested_at = db.Column(db.DateTime, nullable=True)

    # Relationship back to user
    user = db.relationship("User", backref="profiles")
    parent_profile = db.relationship(
        "UserProfile", remote_side="UserProfile.id", uselist=False
    )

    def set_content(self, plaintext: str):
        """Set content with encryption."""
        self.content = encrypt_content(plaintext)

    def get_content(self) -> str:
        """Get decrypted content."""
        return decrypt_content(self.content)


class UserRecentContext(db.Model):
    """Auto-generated summary of recent user activity since last profile update.

    Sits between the long-term UserProfile (~monthly) and raw data,
    providing ~500-800 token summaries regenerated every ~10k new tokens.
    """
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    generated_by = db.Column(db.String(64), nullable=False)
    tokens_used = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Timestamp of newest Node included in this summary
    source_data_cutoff = db.Column(db.DateTime, nullable=True)
    # Cumulative tokens since last profile update covered by this summary
    source_tokens_covered = db.Column(db.Integer, nullable=True, default=0)
    # Which profile this supplements (null if no profile exists yet)
    profile_id = db.Column(
        db.Integer, db.ForeignKey("user_profile.id"), nullable=True
    )
    # AI-generated context summary — needs to be readable by AI
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")

    user = db.relationship("User", backref="recent_contexts")
    profile = db.relationship("UserProfile", backref="recent_contexts")

    def set_content(self, plaintext: str):
        """Set content with encryption."""
        self.content = encrypt_content(plaintext)

    def get_content(self) -> str:
        """Get decrypted content."""
        return decrypt_content(self.content)


class UserTodo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    generated_by = db.Column(db.String(64), nullable=False)
    tokens_used = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    privacy_level = db.Column(db.String(16), nullable=False, default="private")
    # Todo is used as AI context in Voice sessions — must be AI-readable
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")
    # As Node.unlicensed_input (#689): a merge written from a reply or a
    # list that carried such content, and every later version.
    unlicensed_input = db.Column(db.String(16), nullable=True)

    user = db.relationship("User", backref="todos")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content)


class ArtifactView(db.Model):
    """One row per artifact open in the UI (admin Activity monitoring —
    e.g. "did they check their intentions?"). Written by
    POST /api/artifacts/<kind>/viewed, pinged once per kind per page
    visit; never read by the product itself.

    The name of an artifact the user created is theirs: nobody else sees
    it, admins included (Peter, 2026-11-20). So a row keeps the name only
    for the kinds Loore defines (UserArtifact.SYSTEM_KINDS). A view of
    any other artifact is stored as ``kind=USER_CREATED`` with
    ``artifact_id``, which tells the artifacts apart without naming them.
    Rows written before 2026-11-20 can still hold such a name in
    ``kind`` (``artifact_id`` NULL) until ``flask artifact-names-cleanup
    --apply`` has run (utils/artifact_name_cleanup.py); the Activity tab
    never sends it (utils/activity.py)."""
    __tablename__ = "artifact_view"
    # Stored in ``kind`` for a view of an artifact the user created. Can't
    # be an artifact's name: names start with a letter or a digit
    # (routes/artifacts._KIND_RE, the AI's update_artifact the same).
    USER_CREATED = "_user_created"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    kind = db.Column(db.String(48), nullable=False)
    # For a view of an artifact the user created: the id of the artifact's
    # first live version (UserArtifact.first_live_id), the same for every
    # version, so it tells two artifacts apart without naming either.
    # NULL for the kinds Loore defines and for rows from before
    # 2026-11-20. No foreign key: the cleanup of a deleted artifact
    # deletes these rows with its versions (utils/artifact_deletion).
    # The clean-up of the rows from before 2026-11-20 also stores a
    # deleted version's id, and, for a name with no artifact left, a
    # negative number (no artifact's id) that only tells such names apart
    # (utils/artifact_name_cleanup.py).
    artifact_id = db.Column(db.Integer, nullable=True)
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)


class UserArtifact(db.Model):
    """Generic named user artifact (issue #158): "memory", "scratchpad",
    and user/LLM-created artifacts.

    Append-only versioning — each update inserts a
    new row; the latest row per (user_id, kind) is current. Content is
    encrypted at rest and included in data exports as a default Loore
    artifact.
    """
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    # Slug identifying the artifact across versions, e.g. "memory".
    kind = db.Column(db.String(48), nullable=False, index=True)
    # The title and the description are the user's words (or the AI's,
    # from the user's writing), so they are stored like the text:
    # encrypted, in title_enc / description_enc. Code reads and writes
    # ``title`` and ``description`` below. The two plain columns hold the
    # values of versions written before (title_enc NULL marks such a
    # row: a column, not a prefix inside the text, says which form a row
    # is in) and of every row while encryption is off; on an encrypted
    # row they are '' and NULL. Not usable in SQL filters or sorting.
    title_plain = db.Column("title", db.String(128), nullable=False)
    title_enc = db.Column(db.Text, nullable=True)
    # One-line summary of what this artifact is for / contains. Powers the
    # agentic artifacts index (so the AI can judge what to read) and the nav
    # dropdown subtitle. Carried forward across versions like title.
    description_plain = db.Column("description", db.String(255),
                                  nullable=True)
    description_enc = db.Column(db.Text, nullable=True)
    content = db.Column(db.Text, nullable=False)
    generated_by = db.Column(db.String(64), nullable=False)
    # LLM tokens a job spent on this version; 0 for the user's saves,
    # reverts and conversation updates. An intentions version with tokens
    # came from an inference run (utils/intentions_versions, #412).
    tokens_used = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # When the text was last edited in place (a checklist click or "+"
    # insert on the user's own version, routes/artifacts.patch_artifact);
    # None if it never was. The admin's "Replace their intentions?" dialog
    # shows it as the user's last change (#412).
    updated_at = db.Column(db.DateTime, nullable=True)
    privacy_level = db.Column(db.String(16), nullable=False, default="private")
    # Artifacts are LLM working memory — must be AI-readable to function.
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")
    # As Node.unlicensed_input (#689): a version the model wrote in a turn
    # that carried such content, and every later version of the kind.
    unlicensed_input = db.Column(db.String(16), nullable=True)
    # Soft delete (#603), as for nodes: the user's delete stamps every
    # version of the kind at once, and from then on no reader sees them
    # (read through live() / get_live() / latest_for()). The daily
    # cleanup deletes the rows after SOFT_DELETE_GRACE_DAYS
    # (backend/utils/artifact_deletion.py). A new artifact of the same
    # kind starts again at v1: version numbers count live rows only.
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)

    user = db.relationship("User", backref="artifacts")

    # Default artifacts every user has (created lazily on first write).
    # "predictions" is surfaced in the UI as an empty editable artifact, but
    # has no dedicated agentic-prompt wiring yet (no {user_predictions}
    # placeholder) — it behaves like any custom artifact until written.
    DEFAULT_KINDS = {
        "memory": "Memory",
        "scratchpad": "Scratchpad",
        "predictions": "Predictions",
        # AI interaction preferences folded into the artifact model (#158
        # Slice 5). Always-inline (its own {user_ai_preferences} placeholder),
        # so it's excluded from the agentic index — see ALWAYS_INLINE_KINDS.
        "ai_preferences": "AI Interaction Preferences",
        # Long-running aspirations the AI helps clarify and track (#150).
        # Always-inline (its own {user_intentions} placeholder), so it's
        # excluded from the agentic index — see ALWAYS_INLINE_KINDS.
        "intentions": "Intentions",
    }

    # Pre-filled one-line descriptions for the built-in kinds. Custom kinds
    # get their description from whoever creates them (the AI sets it when it
    # creates a new kind; the user can set it in the create modal).
    # "{name}" is substituted with the user's username when served/rendered.
    DEFAULT_DESCRIPTIONS = {
        "memory": "Durable facts about {name}, remembered across sessions.",
        "scratchpad": "Working notes for ongoing threads — where we left off, open questions.",
        "predictions": "Predictions you want to record and revisit over time.",
        "ai_preferences": "How {name} wants the AI to interact with them — tone, style, boundaries.",
        "intentions": "Long-running aspirations {name} wants to hold — the AI helps clarify and track them.",
    }

    # Kinds rendered INLINE in the agentic system prompt — each has its own
    # {user_<kind>} placeholder, so it's injected directly (not via the
    # artifacts index) and the UI must resolve it for display. Single source
    # of truth: the LLM context builder (ALWAYS_INLINE_KINDS) and the node
    # display serializer both read this, so adding an inline kind can't
    # silently desync one side (which once left {user_intentions} unrendered).
    INLINE_KINDS = ("memory", "scratchpad", "ai_preferences", "intentions")

    # Names of documents that are NOT UserArtifacts (their own models, or
    # system-generated), so no write may create an artifact under them: one
    # named "todo" would sit next to the real list in the agentic index,
    # and read_artifact on "todo" reads the list, never it (#218). The AI's
    # update_artifact refuses them (RESERVED_ARTIFACT_KINDS) and so do the
    # artifact routes.
    RESERVED_KINDS = ("todo", "profile", "recent_context", "own_home")

    # The person's own Home page (OWN_HOME_V1, utils/own_home.py): the
    # versions they kept, as versions of an artifact. It is a program,
    # not a document, and only Home shows it: latest_per_kind leaves it
    # out, so it is in no list of artifacts, no prompt's index and no
    # session's pins, and the AI's tools and the artifact routes refuse
    # it like the reserved names.
    HOME_PAGE_KIND = "own_home"

    # Kinds the user cannot delete (#603): the built-ins, which the list
    # would bring back empty at once, and the saved-references digest
    # (backend/tasks/external_digest.py DIGEST_KIND), which the nightly
    # job rebuilds. Only custom artifacts (made by the user or the AI)
    # can be deleted.
    UNDELETABLE_KINDS = frozenset(DEFAULT_KINDS) | {
        "external_digest", HOME_PAGE_KIND}

    # The names Loore defines: the built-ins, the reserved names of the
    # documents with their own models, and the saved-references digest
    # (backend/tasks/external_digest.py DIGEST_KIND). Every other name was
    # chosen by the user, or by the AI for them, and only the user sees
    # it (Peter, 2026-11-20): the admin Activity tab counts views of
    # those artifacts without naming them, and the last-seen path drops
    # the name (utils/activity.py). An allow-list, so a name missing here
    # is treated as the user's.
    SYSTEM_KINDS = (frozenset(DEFAULT_KINDS) | frozenset(RESERVED_KINDS)
                    | {"external_digest"})

    def _row_key(self):
        """The data key for this row's values, or None for a new one.

        The one a value of the row is already stored under: the text,
        the title and the description of a version share one key, so
        reading all three is one key-service call, as reading the text
        alone was. Else the key of the artifact's version before this
        one: the versions list shows every version's title without its
        text, and with one key down the history that is one call, not
        one per version."""
        from backend.utils.encryption import dek_of
        for stored in (self.content, self.title_enc, self.description_enc):
            key = dek_of(stored)
            if key is not None:
                return key
        return self._earlier_version_key()

    def _earlier_version_key(self):
        """The data key of the newest other live version of this
        artifact, or None (no such version, or the row does not say yet
        whose artifact it is: writers name the account and the kind
        first)."""
        from backend.utils.encryption import dek_of
        if self.user_id is None or not self.kind:
            return None
        cls = type(self)
        with db.session.no_autoflush:
            query = db.session.query(
                cls.content, cls.title_enc, cls.description_enc,
            ).filter(cls.user_id == self.user_id, cls.kind == self.kind,
                     cls.deleted_at.is_(None))
            if self.id is not None:
                query = query.filter(cls.id != self.id)
            earlier = query.order_by(
                cls.created_at.desc(), cls.id.desc()).first()
        for stored in earlier or ():
            key = dek_of(stored)
            if key is not None:
                return key
        return None

    def set_content(self, plaintext):
        key = self._row_key()
        self.content = (encrypt_with_dek(plaintext, key) if key is not None
                        else encrypt_content(plaintext))

    def get_content(self):
        return decrypt_content(self.content)

    def _sealed(self, value):
        """*value* (not None) encrypted under the row's key, or a new
        one. Always encrypts: a title is text and may look like a stored
        value. The empty string stays empty."""
        from backend.utils.encryption import new_dek
        return encrypt_with_dek(value, self._row_key() or new_dek())

    @property
    def title(self):
        if self.title_enc is not None:
            return decrypt_content(self.title_enc)
        return self.title_plain

    @title.setter
    def title(self, value):
        if value is None or not is_encryption_enabled():
            self.title_plain, self.title_enc = value, None
        else:
            self.title_enc, self.title_plain = self._sealed(value), ""

    @property
    def description(self):
        if self.description_enc is not None:
            return decrypt_content(self.description_enc)
        return self.description_plain

    @description.setter
    def description(self, value):
        if value is None or not is_encryption_enabled():
            self.description_plain, self.description_enc = value, None
        else:
            self.description_enc = self._sealed(value)
            self.description_plain = None

    @classmethod
    def is_deletable_kind(cls, kind):
        return kind not in cls.UNDELETABLE_KINDS

    @classmethod
    def live(cls):
        """Query of the versions that are not deleted (#603). Every
        reader of artifacts starts here, so a deleted artifact is gone
        everywhere from the moment of the delete."""
        return cls.query.filter(cls.deleted_at.is_(None))

    @classmethod
    def get_live(cls, artifact_id):
        """The version with *artifact_id*, or None when there is none or
        it was deleted (#603). For ids kept elsewhere: session pins
        (NodeContextArtifact) and the ids in tool_calls_meta."""
        if artifact_id is None:
            return None
        row = cls.query.get(artifact_id)
        if row is None or row.deleted_at is not None:
            return None
        return row

    @classmethod
    def latest_for(cls, user_id, kind):
        return cls.live().filter_by(user_id=user_id, kind=kind).order_by(
            cls.created_at.desc(), cls.id.desc()).first()

    @classmethod
    def version_count(cls, user_id, kind):
        """How many live versions the kind has: the latest one's number."""
        return cls.live().filter_by(user_id=user_id, kind=kind).count()

    @classmethod
    def first_live_id(cls, user_id, kind):
        """The id of the kind's first live version, or None when it has
        none. The same for every later version, so it stands for the
        artifact where its name must not (ArtifactView.artifact_id). An
        artifact deleted and made again under the same name gets a new
        one: it is a new artifact."""
        return (db.session.query(db.func.min(cls.id))
                .filter(cls.user_id == user_id, cls.kind == kind,
                        cls.deleted_at.is_(None))
                .scalar())

    @classmethod
    def latest_per_kind(cls, user_id):
        """Latest version of every artifact kind the user has, as a dict,
        without their own Home page (HOME_PAGE_KIND)."""
        rows = cls.live().filter_by(user_id=user_id).filter(
            cls.kind != cls.HOME_PAGE_KIND).order_by(
            cls.created_at.asc(), cls.id.asc()).all()
        latest = {}
        for row in rows:
            latest[row.kind] = row  # later rows overwrite earlier
        return latest


class YearReview(db.Model):
    """One making of a person's year (YEAR_V1, A.232; utils/year_page.py,
    docs/YOUR-YEAR.md): what they wanted, what happened that they may not
    have noticed and what kept coming back, each with their own sentences.

    Append-only like UserArtifact's versions: making the year again adds a
    row, the newest row in state "done" is the one shown, and the person's
    corrections go on into it. Only the corrections (and the session's
    node) are written into a finished row.

    Not an artifact: an artifact's text is read as it is stored, and here
    a quote has to be gone as soon as its entry is deleted, changed or set
    to None. ``content`` holds the entries' ids beside the words, and
    utils/year_page.shown() checks each against its entry at every
    display. Encrypted at rest; private always."""
    __tablename__ = "year_review"

    STATES = ("waiting", "running", "done", "failed")

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # The calendar year looked back at, in the person's time zone.
    year = db.Column(db.Integer, nullable=False)
    state = db.Column(db.String(16), nullable=False, default="waiting")
    # "reading", "writing" or "checking" while it runs: what the page says.
    step = db.Column(db.String(16), nullable=True)
    # Why a failed run stopped: a code of year_page.FAILURES, never text.
    error = db.Column(db.String(32), nullable=True)
    task_id = db.Column(db.String(64), nullable=True)
    model_id = db.Column(db.String(64), nullable=True)
    # JSON (utils/year_page), encrypted. NULL until the run is done.
    content = db.Column(db.Text, nullable=True)
    # The ids of the entries ``content`` quotes or rests on (a JSON list,
    # ids only): the daily cleanup finds by them, without opening any
    # year, the ones that quote an entry whose text is gone.
    quoted_nodes = db.Column(db.Text, nullable=True)
    # Always "chat", never "train": a year is made of all entries, and one
    # not licensed for training is enough.
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")
    # As Node.unlicensed_input (#689): made from posts fetched through the
    # X API, among others.
    unlicensed_input = db.Column(db.String(16), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)     # the press
    started_at = db.Column(db.DateTime, nullable=True)    # the work
    finished_at = db.Column(db.DateTime, nullable=True)
    # The root of the session started from this year, or NULL. No foreign
    # key: the thread can be deleted without the year.
    session_node_id = db.Column(db.Integer, nullable=True)

    user = db.relationship("User", backref="year_reviews")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content) if self.content else None


class OwnHome(db.Model):
    """A person's own Home page (OWN_HOME_V1, utils/own_home.py): whether
    Home shows it, what they agreed that it reads, and the small memory
    the page keeps for itself. The page's versions are UserArtifact rows
    of the kind ``own_home``. What the person typed on the page is here,
    encrypted, and never goes to a model."""
    __tablename__ = "own_home"
    id = db.Column(db.Integer, primary_key=True)
    # One row per person, the newest (own_home.row_of). Not a unique key:
    # a row hidden by a waiting "Delete all my content" would be in the
    # way of a new one (utils/hidden_rows).
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # False: Home is Loore's own, and the person's page waits.
    active = db.Column(db.Boolean, nullable=False, default=False)
    # What the person agreed that their page may read, space-separated
    # (own_home.READS).
    agreed_reads = db.Column(db.String(64), nullable=False, default="")
    # The page's own memory (loore.remember), a JSON object.
    memory = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow)

    def set_memory(self, plaintext):
        self.memory = (encrypt_content(plaintext)
                       if plaintext is not None else None)

    def get_memory(self):
        return (decrypt_content(self.memory)
                if self.memory is not None else None)


class OwnHomeProposal(db.Model):
    """A page the person asked for and has not kept yet: their wish, what
    Loore says about the page, and its code. The newest row is what they
    asked for last. The page they looked at before that, if they have not
    kept it, stays as a second row until a wish after it: an answer
    without a page changes nothing on it. Keeping or dropping deletes
    them. All text is encrypted."""
    __tablename__ = "own_home_proposal"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # writing -> ready | failed
    status = db.Column(db.String(16), nullable=False, default="writing")
    # The person's wish; for a repair, the wish the page was written for.
    wish = db.Column(db.Text, nullable=False)
    # The code the wish starts from (None: a page from nothing).
    base_code = db.Column(db.Text, nullable=True)
    # What Loore says to the person (empty: everything they asked for is
    # there), and the page. A ready proposal without code: nothing of the
    # wish can be done.
    says = db.Column(db.Text, nullable=True)
    code = db.Column(db.Text, nullable=True)
    # A failed one: a code of own_home.FAILURES.
    failure = db.Column(db.String(32), nullable=True)
    # A repair of a page that did not run: the kind of failure and the
    # line, never an error's text, which could hold the person's words.
    repair_of = db.Column(db.String(32), nullable=True)
    model_id = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    TEXTS = ("wish", "base_code", "says", "code")

    def put(self, **texts):
        """Set the encrypted texts by name."""
        for name, value in texts.items():
            assert name in self.TEXTS
            setattr(self, name,
                    encrypt_content(value) if value is not None else None)

    def text(self, name):
        assert name in self.TEXTS
        value = getattr(self, name)
        return decrypt_content(value) if value is not None else None


class UserFeedback(db.Model):
    """User feedback proposed by the AI (under a ### Feedback heading) and
    sent only after the user confirms — via the Send button
    (/api/feedback/submit) or the apply_feedback tool (#158). For batch
    triage by the creators."""
    __tablename__ = "user_feedback"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(32), nullable=False, default="general")
    source = db.Column(db.String(16), nullable=False, default="llm")
    status = db.Column(db.String(16), nullable=False, default="new")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship("User", backref="feedback_items")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content)


class ShareDraft(db.Model):
    """A shareable piece extracted from the user's writing (Feature 3 —
    Upload/Share, dark behind SHARE_V1).

    Two-stage consent, structurally enforced: a share is PROPOSED in
    conversation as a fenced :::share block (by the AI, or written by the
    user in their own node); confirming there (Save button or the
    apply_share tool) only creates this row as a private draft. Publication
    is a separate, deliberate action on the Share page — nothing is ever
    visible to anyone else until status is "published", and publishing is
    revocable. Content is encrypted at rest like all user content.
    """
    __tablename__ = "share_draft"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    # What kind of internal state this shares (FOUR-FEATURE-ECOSYSTEM 3.2):
    # need / offering / insight / exploration / intention / other.
    share_type = db.Column(db.String(16), nullable=False, default="other")
    # draft -> published -> revoked; dismissed = user discarded the draft.
    # "circles": given to people the author chose (utils/share_audience);
    # public_node_id is then the entry only they read.
    status = db.Column(db.String(16), nullable=False, default="draft",
                       index=True)
    # The LLM node whose proposal this draft came from (null for drafts the
    # user creates by hand on the Share page).
    source_node_id = db.Column(db.Integer, db.ForeignKey("node.id"),
                               nullable=True, index=True)
    # The standalone public root node created when this share is published
    # (#228). Publishing = extraction into the public forum; revoking
    # soft-deletes that node. Null while draft/revoked.
    public_node_id = db.Column(db.Integer, db.ForeignKey("node.id"),
                               nullable=True, index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow)
    published_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    # A piece published from an entry of the Intentions page
    # (utils/intention_publishing): encrypted JSON {"name", "text"}, the
    # entry's name and its plain sentences as they were when the person
    # last approved what is public. The page finds the entry by it and
    # sees whether the entry has changed since. NULL on every other share.
    intention_entry = db.Column(db.Text, nullable=True)
    # As Node.unlicensed_input (#689): the text comes from a model's
    # proposal, or from an intentions version, that was written from X API
    # posts. An edit keeps it, and publishing puts it on the public node.
    unlicensed_input = db.Column(db.String(16), nullable=True)
    # A text Loore made from entries (utils/share_looks.py): the AI usage
    # it may have at most when it leaves, "chat" as soon as one of them is
    # not licensed for training. Null: not made so.
    max_ai_usage = db.Column(db.String(16), nullable=True)

    user = db.relationship("User", backref="share_drafts")

    SHARE_TYPES = ("need", "offering", "insight", "exploration",
                   "intention", "other")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content)

    def set_intention_entry(self, entry):
        import json
        self.intention_entry = encrypt_content(
            json.dumps(entry, ensure_ascii=False))

    def get_intention_entry(self):
        import json
        return (json.loads(decrypt_content(self.intention_entry))
                if self.intention_entry else None)


class ShareLook(db.Model):
    """One look through a person's writing for something to give
    (SHARE_SUGGEST_V1, utils/share_looks.py): asked for on the Share page,
    or in the menu of one entry (``node_id``). Holds its state and
    numbers. What Loore says when it found nothing in one entry comes from
    that entry, so ``note`` is encrypted."""
    __tablename__ = "share_look"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # The one entry it reads, or null: the person's private writing. No
    # foreign key: the entry may be deleted.
    node_id = db.Column(db.Integer, nullable=True)
    # All of the writing, not only the last twelve months.
    everything = db.Column(db.Boolean, nullable=False, default=False)
    # queued, reading, choosing, writing; done, failed, stopped.
    state = db.Column(db.String(16), nullable=False, default="queued",
                      index=True)
    entries_total = db.Column(db.Integer, nullable=False, default=0)
    entries_read = db.Column(db.Integer, nullable=False, default=0)
    # Left alone because their AI usage is None.
    entries_none = db.Column(db.Integer, nullable=False, default=0)
    # The day of the oldest entry it read.
    read_from = db.Column(db.Date, nullable=True)
    texts_total = db.Column(db.Integer, nullable=False, default=0)
    texts_done = db.Column(db.Integer, nullable=False, default=0)
    found = db.Column(db.Integer, nullable=False, default=0)
    # Texts not shown: too little was left without what has to stay; it
    # could not be written or checked; an entry behind it is gone.
    withheld = db.Column(db.Integer, nullable=False, default=0)
    unread = db.Column(db.Integer, nullable=False, default=0)
    gone = db.Column(db.Integer, nullable=False, default=0)
    note = db.Column(db.Text, nullable=True)
    error = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    heartbeat_at = db.Column(db.DateTime, nullable=False,
                             default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    def set_note(self, plaintext):
        self.note = encrypt_content(plaintext) if plaintext else None

    def get_note(self):
        return decrypt_content(self.note) if self.note else None


class ShareSuggestion(db.Model):
    """Something Loore found in a person's writing that they could give
    (SHARE_SUGGEST_V1). Only its owner reads it. ``content`` is encrypted
    JSON: "piece" (Markdown, exactly what would leave), "title",
    "for_whom", "why", "own", and what the page shows beside it: "names",
    "used" and "stays", passages of the entries it was made from. When one
    of those is deleted or set to AI usage None, it goes too
    (share_looks.tidy). Once kept, the text is in the draft only."""
    __tablename__ = "share_suggestion"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    look_id = db.Column(
        db.Integer, db.ForeignKey("share_look.id", ondelete="CASCADE"),
        nullable=True, index=True)
    position = db.Column(db.Integer, nullable=False, default=1)
    # new; kept: it is the draft share_draft_id; put_away: refused, never
    # to be proposed again, nor anything close to it.
    state = db.Column(db.String(16), nullable=False, default="new",
                      index=True)
    share_draft_id = db.Column(
        db.Integer, db.ForeignKey("share_draft.id", ondelete="SET NULL"),
        nullable=True, index=True)
    content = db.Column(db.Text, nullable=False)
    # JSON list of the ids of all entries it was made from. Never shortened,
    # also when one is deleted: what may still be done with the text is
    # worked out from the whole list each time.
    sources = db.Column(db.Text, nullable=False, default="[]")
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    acted_at = db.Column(db.DateTime, nullable=True)

    def source_ids(self):
        import json
        return json.loads(self.sources or "[]")

    def set_content(self, data):
        import json
        self.content = encrypt_content(json.dumps(data, ensure_ascii=False))

    def get_content(self):
        import json
        return json.loads(decrypt_content(self.content))


class UserPrompt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    prompt_key = db.Column(db.String(64), nullable=False)
    title = db.Column(db.String(128), nullable=False)
    content = db.Column(db.Text, nullable=False)
    generated_by = db.Column(db.String(64), nullable=False, default="default")
    based_on_default_hash = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship("User", backref="prompts")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content)


class NodeTranscriptChunk(db.Model):
    """
    Stores individual transcript chunks for streaming transcription.
    During streaming recording, each 5-minute audio chunk is transcribed
    independently and stored here. When recording is finalized, these
    chunks are assembled into the final node/draft content.

    Can be associated with either:
    - A session_id (for draft-based streaming, before node is created)
    - A node_id (legacy, or after draft is saved as node)
    """
    id = db.Column(db.Integer, primary_key=True)
    # Which node this chunk belongs to (nullable for draft-based streaming)
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True)
    # Session ID for draft-based streaming (links to Draft.session_id)
    session_id = db.Column(db.String(36), nullable=True, index=True)
    # The chunk's place in the recording. A recording's own numbers start at
    # 0; each device that continues it counts from the next multiple of
    # recording_pieces.STRETCH_STEP (#769), so the order of the numbers is
    # the order of the recording, and two devices never share one.
    chunk_index = db.Column(db.Integer, nullable=False)
    # Transcribed text for this chunk
    text = db.Column(db.Text, nullable=True)
    # Status of this chunk's transcription
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending, processing, completed, failed
    # Error message if transcription failed
    error = db.Column(db.Text, nullable=True)
    # Celery task ID for tracking
    task_id = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    # Seconds of audio its transcription covered (as measured; 15 s a chunk
    # when the length could not be read): on the row that carries a batch's
    # text, the batch's. Their sum is how much of the recording was
    # transcribed (utils/recording_limits.MAX_TRANSCRIBED_SECONDS). NULL for
    # rows transcribed before it was kept, and for the other rows of a batch.
    audio_seconds = db.Column(db.Float, nullable=True)
    # Seconds of audio of this chunk, once the transcription task has
    # measured it (the part's length on its first chunk, 0 on the others);
    # NULL before. Their sum is how long the recording is
    # (utils/recording_limits.length_refusal). While the chunk waits for its
    # transcript it counts toward the account's usage at a start
    # (utils/recording_limits.pending_audio_seconds).
    pending_seconds = db.Column(db.Float, nullable=True)

    # Relationship back to node
    node = db.relationship("Node", backref="transcript_chunks")

    # Unique constraint: one chunk per index per session OR per node
    __table_args__ = (
        db.UniqueConstraint('session_id', 'chunk_index', name='uq_session_chunk_index'),
        db.UniqueConstraint('node_id', 'chunk_index', name='uq_node_chunk_index'),
    )

    def set_text(self, plaintext: str):
        """Set text with encryption."""
        self.text = encrypt_content(plaintext)

    def get_text(self) -> str:
        """Get decrypted text."""
        return decrypt_content(self.text)


class StreamingRecording(db.Model):
    """What Loore remembers of a recording beside its draft (A.247,
    utils/recording_pieces): how many stretches were begun and, once it
    ended, what a piece that still comes needs to get a recording of its
    own: the label, the place and the settings. Nothing that was said.

    Written at the recording's start and kept for MEMORY_KEPT_FOR after its
    end and the last piece of it (recording_pieces.forget_ended, daily). Gone earlier with the
    account (utils/user_purge) and with an entry that is deleted for good
    (tasks/node_cleanup). The entry and the place are plain numbers, not
    foreign keys: a deleted entry never waits for this row."""
    __tablename__ = "streaming_recording"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    # The recording (Draft.session_id while it is there).
    session_id = db.Column(db.String(36), nullable=False)
    # Stretches begun so far: one at the start, one more at each claim.
    stretches = db.Column(db.Integer, nullable=False, default=1)
    # A recording of its own for pieces that had no place any more: the
    # recording they were sent for, why (recording_pieces.ENDED, ...), and
    # the first stretch recorded into this one itself (the ones before it
    # are the other recording's).
    recovered_from = db.Column(db.String(36), nullable=True, index=True)
    recovered_because = db.Column(db.String(20), nullable=True)
    own_from = db.Column(db.Integer, nullable=False, default=0)
    # When a form last asked for the text of what was left behind here
    # (transcribe-remaining): what comes while it waits becomes text at
    # once. NULL again once somebody goes on recording.
    text_asked_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Written when it ends.
    ended_at = db.Column(db.DateTime, nullable=True, index=True)
    ended_how = db.Column(db.String(20), nullable=True)
    # The entry it became, if any.
    node_id = db.Column(db.Integer, nullable=True, index=True)
    # Its last writer, and whether that one's own Stop ended it.
    device_key = db.Column(db.String(64), nullable=True)
    finished = db.Column(db.Boolean, nullable=True)
    parent_id = db.Column(db.Integer, nullable=True)
    # The next four as its draft had them (the same names).
    label = db.Column(db.String(20), nullable=True)
    privacy_level = db.Column(db.String(20), nullable=True)
    ai_usage = db.Column(db.String(20), nullable=True)
    started_ai_usage = db.Column(db.String(20), nullable=True)

    __table_args__ = (
        db.UniqueConstraint("user_id", "session_id",
                            name="uq_streaming_recording_session"),
    )


class StreamingPiece(db.Model):
    """One piece of audio the server has said yes to (A.247,
    utils/recording_pieces): the recording and the number it was sent for,
    a digest of its bytes, and the recording that holds it. "Already there"
    is said only of the same digest (#769). Kept and deleted with its
    StreamingRecording.

    *header*: for a piece that opens an audio stream, the stream's
    technical header (the init segment as stored, no sound), which every
    later piece of that stretch needs to be read. *header_ext*: its file
    ending, e.g. ".mp4.enc"."""
    __tablename__ = "streaming_piece"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    session_id = db.Column(db.String(36), nullable=False)
    chunk_index = db.Column(db.Integer, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    stored_in = db.Column(db.String(36), nullable=False)
    header = db.Column(db.LargeBinary, nullable=True)
    header_ext = db.Column(db.String(12), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("user_id", "session_id", "chunk_index", "sha256",
                            name="uq_streaming_piece"),
        db.Index("ix_streaming_piece_stored_in", "stored_in", "chunk_index"),
    )


class APICostLog(db.Model):
    __tablename__ = "api_cost_log"
    # Whether an account has ever had an X API pre-fill is asked on every
    # reply and pre-warm (utils/privacy.x_api_account, #689). Almost no
    # account has such a row, and without this partial index the lookup
    # would read all of the user's cost rows to find none; with it, it is
    # one probe of a tiny index (one entry per X API pre-fill).
    __table_args__ = (
        db.Index("ix_api_cost_log_x_prefill_user", "user_id",
                 postgresql_where=db.text("request_type = 'x_prefill'"),
                 sqlite_where=db.text("request_type = 'x_prefill'")),
        # The few rows of requests that run now (running_microdollars),
        # looked for every minute.
        db.Index("ix_api_cost_log_running", "created_at",
                 postgresql_where=db.text("running_microdollars IS NOT NULL"),
                 sqlite_where=db.text("running_microdollars IS NOT NULL")),
    )
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    model_id = db.Column(db.String(64), nullable=False)
    request_type = db.Column(db.String(32), nullable=False)
    input_tokens = db.Column(db.Integer, nullable=True)
    output_tokens = db.Column(db.Integer, nullable=True)
    # Prompt-cache breakdown (#187). The split of cached vs. fresh input that
    # input_tokens (the full prompt size) folds together — read = served from
    # cache (0.1x), write = written into cache this call (1.25x). 0 for
    # non-cached calls; lets us query cache hit-rate over time from the DB.
    cache_read_tokens = db.Column(db.Integer, nullable=True, default=0)
    cache_write_tokens = db.Column(db.Integer, nullable=True, default=0)
    # What specifically caused this cost, when request_type alone is too
    # coarse — e.g. "poll:3" for a poll-draft (#207). Null for legacy rows.
    # Conversation rows carry "node:<id>" of the LLM node the call wrote
    # (#348); the cache-diagnostics baseline is looked up by it.
    request_ref = db.Column(db.String(64), nullable=True, index=True)
    audio_duration_seconds = db.Column(db.Float, nullable=True)
    cost_microdollars = db.Column(db.Integer, nullable=False)
    # An errand's request that is still running (A.240): a careful estimate
    # of it, while cost_microdollars is 0, so that it counts towards nobody's
    # ceiling. NULL on every row whose cost is known (utils/errands.settle).
    running_microdollars = db.Column(db.Integer, nullable=True)
    # OpenAI Prompt Cache Diagnostics (#348), conversation calls only; all
    # NULL on Anthropic rows and on rows from before the feature.
    # provider_response_id: OpenAI's response id, the baseline the next
    #   call on this thread compares itself to.
    # cache_diag_type: cache_hit / cache_miss / comparison_response_not_found
    #   / unavailable; NULL = no baseline was sent.
    # cache_diag_reason: the first miss cause OpenAI classified (tools_changed,
    #   input_changed, ...), only on cache_miss.
    # cache_diag_reusable_tokens / cache_diag_missed_tokens: OpenAI's
    #   estimates of the baseline's reusable prefix and how much of it this
    #   call did not reuse. Billing stays on cache_read/write_tokens.
    # cache_diag_baseline: which call was the baseline — "tool_round" (the
    #   previous round of the same turn) or "prev_turn" (the last OpenAI
    #   call on this node's ancestor path).
    # cache_diag_gap_s: seconds since the baseline call; a miss after the
    #   30-min cache lifetime is expiry, not a prefix change.
    # system_prefix_hash: short sha256 of the system prompt text, on every
    #   conversation row. Two consecutive calls with different hashes mean
    #   the system prompt drifted; equal hashes point at the messages.
    provider_response_id = db.Column(db.String(128), nullable=True)
    cache_diag_type = db.Column(db.String(40), nullable=True)
    cache_diag_reason = db.Column(db.String(40), nullable=True)
    cache_diag_reusable_tokens = db.Column(db.Integer, nullable=True)
    cache_diag_missed_tokens = db.Column(db.Integer, nullable=True)
    cache_diag_baseline = db.Column(db.String(16), nullable=True)
    cache_diag_gap_s = db.Column(db.Integer, nullable=True)
    system_prefix_hash = db.Column(db.String(16), nullable=True)
    # Conversation calls (#648): characters of the prompt sent (the
    # messages' text and the tool definitions). With input_tokens it gives
    # the thread's tokens per character, which sizes the next reply's
    # prompt before it is sent (utils/thread_size). NULL on other rows and
    # on rows from before the column.
    prompt_chars = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    user = db.relationship("User", backref="api_cost_logs")


class SpendAlert(db.Model):
    """Dedupe record for API spend-limit alerts (issue #85).

    One row per (provider, month, threshold) that has already been
    alerted, so the hourly check never re-sends the same alert within
    a calendar month.
    """
    __tablename__ = "spend_alert"
    id = db.Column(db.Integer, primary_key=True)
    provider = db.Column(db.String(32), nullable=False)
    month = db.Column(db.String(7), nullable=False)  # "YYYY-MM" (UTC)
    threshold = db.Column(db.Float, nullable=False)  # fraction of limit, e.g. 0.8
    spend_usd = db.Column(db.Float, nullable=False)  # spend at alert time
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("provider", "month", "threshold",
                            name="uq_spend_alert_provider_month_threshold"),
    )


# ExternalItem.source of a tweet a Read picked that the user has not
# saved (#352). The row exists so the pick has somewhere to keep the
# user's read mark and verdict; it is not a reference, so the references
# list, the digest, the embedding sweep and reference search skip it.
# Saving the tweet (clip, bookmark sync, import) turns this row into a
# saved reference in place, so a tweet has one row and one set of marks.
READ_PICK_SOURCE = "read_pick"
# ExternalItem.source of a news article a news glean picked that the user
# has not saved (NEWS_GLEAN_V1, experimental). Like READ_PICK_SOURCE it is
# not a reference: it exists so the pick keeps the user's read mark and
# verdict. Its external_id is the sha256 of the article's canonical URL,
# the web clip's key, so clipping the article later turns this row into
# the saved web clip in place (routes/external.py).
NEWS_PICK_SOURCE = "news_pick"
# ExternalItem.source of an item of the Sentinel monitor a World risks
# glean picked that the user has not saved (NEWS_GLEAN_V1). Keyed like a
# news pick (the sha256 of the canonical URL); its content is Sentinel's
# summary (pick_meta says so).
WORLD_RISK_PICK_SOURCE = "world_risk_pick"
# Every source of a row a glean made and the user did not save: none of
# them is a saved reference (ExternalItem.saved()).
PICK_SOURCES = (READ_PICK_SOURCE, NEWS_PICK_SOURCE, WORLD_RISK_PICK_SOURCE)
# Sources whose external_id is a tweet id: the rows of one tweet are
# found across these.
TWEET_SOURCES = ("twitter_bookmark", "twitter_like", "community_archive",
                 READ_PICK_SOURCE)
# ExternalItem.source of a document the user uploaded as someone else's
# writing (a PDF saved as a Reference from the import confirm step). Its
# external_id is an HMAC-SHA256 hex of the extracted text, keyed with the
# app secret and the user; it has no URL, and its title and author are
# kept inside the encrypted content (backend/utils/document_reference),
# never in the title / author_handle columns.
SOURCE_DOCUMENT = "document"
# ExternalItem.source of an introduction its reader wants to think about in
# a private entry ("Think about it in Loore", INTRODUCTIONS_V1; utils/
# introduction_notes.py). Its external_id is the introduction's id; title
# and text are kept as a document's are, inside the encrypted content.
SOURCE_INTRODUCTION = "introduction"
# Every source of a row that is not one of the user's saved references
# (ExternalItem.saved()).
UNSAVED_SOURCES = PICK_SOURCES + (SOURCE_INTRODUCTION,)
# Sources that keep their title and author inside the encrypted content.
HEADED_SOURCES = (SOURCE_DOCUMENT, SOURCE_INTRODUCTION)
# Sources whose author_handle is a byline (a name, or a site), not an
# @handle.
BYLINE_SOURCES = ("web_clip", SOURCE_DOCUMENT, SOURCE_INTRODUCTION)


class ExternalItem(db.Model):
    """External content imported into Loore (#155 component 2 / Download).

    References the user consumes — Community Archive tweets, Twitter/X
    bookmarks — kept SEPARATE from authored Nodes so profile generation,
    exports, and the lore concept stay about the user's own words.
    Content is encrypted at rest like all user data.
    """
    __tablename__ = "external_item"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # 'community_archive' | 'twitter_bookmark' | 'web_clip' | 'read_pick'
    # | 'news_pick' | 'document' (READ_PICK_SOURCE: picked by a Read, not
    # saved by the user; NEWS_PICK_SOURCE: an article a news glean picked,
    # not saved; SOURCE_DOCUMENT: an uploaded PDF someone else wrote)
    source = db.Column(db.String(32), nullable=False)
    # Stable per-source identifier for dedupe: tweet id, for web clips
    # the sha256 hex of the canonical URL, for documents a keyed HMAC of
    # the extracted text (exactly 64 chars).
    external_id = db.Column(db.String(64), nullable=False)
    author_handle = db.Column(db.String(64), nullable=True)
    # The tweet author's display name (#435), when the Community Archive
    # has one: written when a Glean pick is saved (ca_feed.save_feed_picks)
    # and filled once for older picks (scripts/backfill_pick_author_names).
    # Public profile data, plaintext like the handle. NULL = unknown.
    author_name = db.Column(db.String(128), nullable=True)
    # Page/article title for web clips (tweets have none). Plaintext:
    # a title is what the list and the quote card show before the user
    # opens anything, and it carries no more than the stored URL does.
    title = db.Column(db.String(512), nullable=True)
    content = db.Column(db.Text, nullable=False)
    url = db.Column(db.String(512), nullable=True)
    posted_at = db.Column(db.DateTime, nullable=True)
    fetched_at = db.Column(db.DateTime, default=datetime.utcnow)
    # When this row became a saved reference of its current source: on
    # insert, or when a Read pick's row is saved (save_pick_row). Unlike
    # fetched_at, a re-clip that replaces the stored text does not move
    # it. The X bookmark sync reads it to tell bookmarks stored before
    # its last completed run from ones stored since (#310). NULL on rows
    # from before the column existed; readers fall back to fetched_at.
    saved_at = db.Column(db.DateTime, nullable=True, default=datetime.utcnow)
    # Surfacing history (quote-as-response). Tracked EAGERLY at emission
    # time — content is encrypted at rest, so "which items were quoted"
    # cannot be derived from node content after the fact. Served to the
    # LLM as visible metadata alongside search results (no hardcoded
    # cooldown rules — the model weighs repetition itself).
    surfaced_count = db.Column(db.Integer, nullable=False, default=0,
                               server_default="0")
    last_surfaced_at = db.Column(db.DateTime, nullable=True)
    # Set only by the user's own "Mark as read" — never by opening the
    # page (a skim is not a read) and never by the AI surfacing it (that
    # is surfaced_count above). Null = unread.
    read_at = db.Column(db.DateTime, nullable=True)
    # The user's verdict on Loore having surfaced this reference:
    # 'good' (good quote) | 'bad' (bad quote) | null. Set only
    # by the user, from the quote bubble or the reference page; shown to
    # the model as metadata on search previews so it makes more good
    # picks and fewer bad ones. Together with surfaced_count and read_at this is the
    # recommendation record: shown, read, hit or miss.
    feedback = db.Column(db.String(8), nullable=True)
    feedback_at = db.Column(db.DateTime, nullable=True)
    # Set when the user edits the title or text by hand. An edited
    # reference is the user's copy: a later re-clip or sync must not
    # replace its text, however much longer the fresh capture is.
    edited_at = db.Column(db.DateTime, nullable=True)
    # Does the SOURCE itself vouch that this text is public? Recorded at
    # write time because it cannot be recovered later (#295: a shared
    # plaintext reference tier would admit rows by this flag).
    #   True  — vouched public by source: a Community Archive tweet, an
    #           X bookmark whose author is not protected.
    #   False — assessed and not vouched: a web clip (the clipper saves
    #           whatever tab is active, private pages included).
    #   NULL  — unknown: rows from before this column, JSON-imported
    #           bookmarks, a clipped tweet without a visible lock, an
    #           author X did not return.
    # False and NULL are both treated as private. Unknown TWEETS are
    # resolved by the nightly verify_public_source_sweep against X's free
    # oEmbed endpoint (served = public, refused = protected or gone);
    # False says there is nothing to verify against.
    public_source = db.Column(db.Boolean, nullable=True)
    # When the sweep last asked X about this row — set on every attempt,
    # answered or not, so unanswered rows queue behind never-asked ones.
    public_source_checked_at = db.Column(db.DateTime, nullable=True)
    # Generated speech, the same shape as Node / UserProfile so the TTS
    # task, SSE stream and SpeakerIcon treat a reference as one more
    # entity. Nothing here is ever an original recording.
    audio_tts_url = db.Column(db.String, nullable=True)
    tts_task_id = db.Column(db.String(255), nullable=True)
    tts_task_status = db.Column(db.String(20), nullable=True)
    tts_task_progress = db.Column(db.Integer, default=0)
    # What a glean's pick of an article holds (NEWS_GLEAN_V1), as JSON
    # with no user content: {"read": "text" | "description" | "summary",
    # "reason": why only the description (a NewsItem text_status),
    # "chars": the length of what Loore read, "via": "sentinel",
    # "discussion_url": ...}. NULL for every other row, and cleared when
    # the user's own text replaces the content (a clip, an edit).
    pick_meta = db.Column(db.Text, nullable=True)

    user = db.relationship("User", backref="external_items")

    __table_args__ = (
        db.UniqueConstraint("user_id", "source", "external_id",
                            name="uq_external_item_user_source_ext"),
    )

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content)

    @property
    def is_saved(self):
        """A reference the user saved, as opposed to a Read pick or a news
        glean's pick they have not (PICK_SOURCES), or an introduction they
        think about in an entry."""
        return self.source not in UNSAVED_SOURCES

    @classmethod
    def saved(cls):
        """Filter clause for the user's saved references (#352): never a
        glean's unsaved pick, a tweet's or a news article's, and never an
        introduction (SOURCE_INTRODUCTION)."""
        return cls.source.notin_(UNSAVED_SOURCES)


class ExternalAccount(db.Model):
    """A connected external account (OAuth), e.g. X for bookmark sync.

    Tokens are encrypted at rest. One row per (user, provider).
    """
    __tablename__ = "external_account"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    provider = db.Column(db.String(32), nullable=False)  # 'twitter'
    external_user_id = db.Column(db.String(64), nullable=True)
    handle = db.Column(db.String(64), nullable=True)
    access_token = db.Column(db.Text, nullable=True)
    refresh_token = db.Column(db.Text, nullable=True)
    token_expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_synced_at = db.Column(db.DateTime, nullable=True)
    # Set when X rejects our tokens (user revoked the app, or the rotating
    # refresh-token family died). Nightly sync skips revoked accounts; the
    # import page shows a reconnect state; a successful reconnect clears it.
    revoked_at = db.Column(db.DateTime, nullable=True)
    # How many items the last successful sync created. The import page
    # reports THIS after a manual sync — diffing item counts around a
    # background task raced its per-page commits and under-reported.
    last_sync_created = db.Column(db.Integer, nullable=True)
    # True while a sync that has stored bookmarks has not run to its end
    # (a 429, a 5xx, a worker killed by a deploy); NULL otherwise. The
    # next sync then does not stop at the first known page, which would
    # leave the unread part missing for good (#310): it reads on until
    # a page holds only bookmarks saved at or before last_synced_at (or
    # to the end, when no sync has finished yet). Committed together
    # with the first stored page, so a killed worker leaves it set too.
    sync_incomplete = db.Column(db.Boolean, nullable=True)
    # When the nightly sync first skipped this account because its owner
    # had not used Loore for UNUSED_ACCOUNT_PAUSE_DAYS (#647); NULL while
    # the nightly sync runs. Once the owner is back, the hourly gate sends
    # one catch-up sync at once, whatever their local hour, and clears it.
    sync_paused_at = db.Column(db.DateTime, nullable=True)

    user = db.relationship("User", backref="external_accounts")

    __table_args__ = (
        db.UniqueConstraint("user_id", "provider",
                            name="uq_external_account_user_provider"),
    )

    def set_tokens(self, access_token, refresh_token=None):
        self.access_token = encrypt_content(access_token or "")
        if refresh_token is not None:
            self.refresh_token = encrypt_content(refresh_token)

    def get_access_token(self):
        return decrypt_content(self.access_token) if self.access_token else None

    def get_refresh_token(self):
        return decrypt_content(self.refresh_token) if self.refresh_token else None


class ApiToken(db.Model):
    """A personal API token for first-party clients that can't ride the
    browser session (the Chrome clipper, #232).

    Only the sha256 of the token is stored — the plaintext is shown once
    at creation, like a magic link. ``prefix`` is the first characters
    after the ``loore_`` marker so the user can tell tokens apart in the
    list. ``scope`` bounds what the token may do; today the only scope is
    ``external:write`` (add saved references), which deliberately cannot
    read a single node.
    """
    __tablename__ = "api_token"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    name = db.Column(db.String(64), nullable=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    prefix = db.Column(db.String(12), nullable=False)
    scope = db.Column(db.String(64), nullable=False,
                      default="external:write",
                      server_default="external:write")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    last_used_at = db.Column(db.DateTime, nullable=True)
    revoked_at = db.Column(db.DateTime, nullable=True)
    # Made by the clipper's Connect step (A.175), not on the token card.
    # Connecting again replaces only such a token; one the person created
    # and pasted is never revoked by it.
    made_by_connect = db.Column(db.Boolean, nullable=False, default=False,
                                server_default=db.text("false"))
    # The iPhone share sheet's tokens (scope reference:save, A.171): the
    # sha256 of the id of the sign-in that asked for it
    # (utils/session_tokens.SIGN_IN_ID_KEY), so signing out there ends it.
    # Null for the clipper's tokens.
    session_hash = db.Column(db.String(64), nullable=True)

    user = db.relationship("User", backref="api_tokens")

    @property
    def active(self):
        return self.revoked_at is None


class ClipperConnectCode(db.Model):
    """A one-time code of the Chrome clipper's Connect step (A.175,
    backend/utils/clipper_connect.py).

    The signed-in person presses Connect on /clipper/connect; the page gets
    the code and hands it to the extension's script in the same tab, and
    the extension trades it for an ordinary clipper token together with
    the secret whose S256 hash is ``challenge``. Only the code's sha256 is
    stored. A code works once, until ``expires_at``, and only with that
    secret; the first try uses it up, right or wrong.
    """
    __tablename__ = "clipper_connect_code"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    code_hash = db.Column(db.String(64), nullable=False, unique=True)
    challenge = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    used_at = db.Column(db.DateTime, nullable=True)


class ExternalItemEmbedding(db.Model):
    """Embedding for an ExternalItem (mirrors NodeEmbedding, #155)."""
    __tablename__ = "external_item_embedding"
    id = db.Column(db.Integer, primary_key=True)
    item_id = db.Column(
        db.Integer,
        db.ForeignKey("external_item.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True,
    )
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    model = db.Column(db.String(64), nullable=False)
    content_hash = db.Column(db.String(64), nullable=False)
    vector = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    item = db.relationship("ExternalItem", backref=db.backref(
        "embedding", uselist=False, cascade="all, delete-orphan"))


class NodeEmbedding(db.Model):
    """Vector embedding of a node's content for semantic search (#155).

    One row per node (latest content only — re-embedded when the node is
    edited; content_hash is the hash of the STORED content bytes, i.e. the
    encrypted blob for encrypted nodes, so the unchanged-check needs no
    KMS decrypt and no plaintext fingerprint is stored). Vectors are
    packed float32 (struct), so the models need no pgvector; where
    pgvector is turned on, a copy of each vector in the `vec` schema is
    ranked in SQL (backend/utils/pgvector.py, #331), otherwise similarity
    is a chunked cosine scan in Python. Only nodes with
    ai_usage in AI_ALLOWED are embedded (embedding sends content to
    OpenAI, so 'none' nodes are never submitted).
    """
    __tablename__ = "node_embedding"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(
        db.Integer,
        db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True,
    )
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    model = db.Column(db.String(64), nullable=False)
    content_hash = db.Column(db.String(64), nullable=False)
    vector = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    # Snapshot of Node.updated_at that this vector reflects. The sweep
    # compares it against Node.updated_at IN SQL to find stale rows, so
    # unchanged nodes are never loaded or decrypted (content is KMS
    # envelope-encrypted: one decrypt per node per sweep across the whole
    # corpus melted the 4GB prod VM and cost ~100 CZK/day in KMS calls).
    # NULL on legacy rows — the sweep falls back to created_at.
    node_updated_at = db.Column(db.DateTime, nullable=True)

    node = db.relationship("Node", backref=db.backref(
        "embedding", uselist=False, cascade="all, delete-orphan"))


class TTSChunk(db.Model):
    """
    Stores individual TTS audio chunk URLs for streaming TTS playback.
    When TTS is generated, each text chunk produces an audio file that
    can be played immediately while subsequent chunks are still generating.
    """
    id = db.Column(db.Integer, primary_key=True)
    # Which node or profile this TTS chunk belongs to (one must be set)
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"), nullable=True)
    profile_id = db.Column(db.Integer, db.ForeignKey("user_profile.id"), nullable=True)
    item_id = db.Column(db.Integer, db.ForeignKey("external_item.id"), nullable=True)
    # Zero-based index of the chunk
    chunk_index = db.Column(db.Integer, nullable=False)
    # Chapter metadata (#145): which markdown section this chunk belongs
    # to. section_title is None for content before the first heading.
    section_index = db.Column(db.Integer, nullable=True)
    section_title = db.Column(db.String(256), nullable=True)
    # URL to the audio chunk file
    audio_url = db.Column(db.String, nullable=True)
    # Duration of the audio chunk in seconds (from pydub/ffprobe)
    duration = db.Column(db.Float, nullable=True)
    # Status of this chunk's generation
    status = db.Column(db.String(20), nullable=False, default="pending")  # pending, processing, completed, failed
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime, nullable=True)
    # What the audio was made from (tasks/tts.tts_chunk_digest): a keyed
    # hash of the text, model, voice and chapter-end pause, so a retry
    # keeps the audio an earlier run already made for the same text and
    # makes only the rest (#526). Keyed with the app's secret, so it does
    # not stand for the text by itself. None: never reused.
    text_digest = db.Column(db.String(64), nullable=True)
    # A live call's part only (docs/LIVE-CALL.md): what is said in it, so
    # the page can show the sentence being spoken. Encrypted as the
    # reply's text is, under the same data key. None everywhere else.
    spoken_text = db.Column(db.Text, nullable=True)

    # Relationships
    node = db.relationship("Node", backref="tts_chunks")
    profile = db.relationship("UserProfile", backref="tts_chunks")
    item = db.relationship("ExternalItem", backref="tts_chunks")

    # Unique constraints: one chunk per index per node/profile
    __table_args__ = (
        db.UniqueConstraint('node_id', 'chunk_index', name='uq_node_tts_chunk_index'),
        db.UniqueConstraint('profile_id', 'chunk_index', name='uq_profile_tts_chunk_index'),
        db.UniqueConstraint('item_id', 'chunk_index', name='uq_item_tts_chunk_index'),
    )


class ChangelogReadState(db.Model):
    """Per-user read/skip state for a section of the user-facing changelog
    (#207). Sections live in backend/user_changelog.md (parsed by
    backend/utils/changelog.py); this table only stores state, keyed by the
    section's stable id. 'skipped' sections are still served as unread on
    the next open — skip means "show again later", read means "done".
    """
    __tablename__ = "changelog_read_state"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    section_id = db.Column(db.String(128), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="read")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow)

    user = db.relationship("User", backref="changelog_read_states")

    __table_args__ = (
        db.UniqueConstraint("user_id", "section_id",
                            name="uq_changelog_read_user_section"),
    )


class UserNotification(db.Model):
    """Targeted (single-user) in-app notification (#207): profile ready,
    briefing ready, fix-ready. The broadcast sibling is the changelog file —
    both are served through /api/updates with the same read/skip semantics.
    Bodies are system-generated template text, never user content.
    """
    __tablename__ = "user_notification"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # e.g. "profile_ready", "briefing_ready", "fix_ready"
    type = db.Column(db.String(32), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=True)
    # Optional in-app link target (e.g. "/profile")
    link = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(16), nullable=False, default="unread",
                       index=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    read_at = db.Column(db.DateTime, nullable=True)
    # Last time the user hit "skip for now" (stays unread)
    skipped_at = db.Column(db.DateTime, nullable=True)
    # A note about a shared entry (type "circle_share"): the entry and
    # the person who shared it. One note per entry per reader, whatever
    # its status. NULL on every other type.
    node_id = db.Column(
        db.Integer, db.ForeignKey("node.id", ondelete="CASCADE"),
        nullable=True, index=True)
    actor_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=True, index=True)

    user = db.relationship("User", backref="notifications",
                           foreign_keys=[user_id])


class Poll(db.Model):
    """A question the admin poses to users through the dev-update channel
    (#207 polling extension). Answering is entirely opt-in and two-phase —
    see PollResponse.

    The admin picks per poll which model drafts answers and what data it
    may read; both are shown to the user BEFORE opt-in 1 (informed
    consent). Draft costs are attributed to the polls system account, not
    the answering user — see backend/utils/system_accounts.py.
    """
    __tablename__ = "poll"
    id = db.Column(db.Integer, primary_key=True)
    question = db.Column(db.Text, nullable=False)
    # Model that drafts answers (chosen at creation; frozen per poll so
    # consent shown to early responders can't drift), for a person whose
    # own provider is its provider; anyone else's draft runs on their own
    # model, or is not made (llm_nodes.poll_draft_model).
    model_id = db.Column(db.String(64), nullable=True)
    # What the draft may read: 'derived' = profile + recent summary +
    # intentions; 'recent_window' = the most recent raw writing that fits
    # the model's context window.
    data_source = db.Column(db.String(16), nullable=False,
                            default="derived", server_default="derived")
    created_by = db.Column(db.Integer, db.ForeignKey("user.id"),
                           nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    closed_at = db.Column(db.DateTime, nullable=True)
    # Who gets the poll (#411): a list of user ids, or null/empty for
    # everyone (every poll made before this column, and the default).
    audience_user_ids = db.Column(db.JSON, nullable=True)

    creator = db.relationship("User", foreign_keys=[created_by])

    DATA_SOURCES = ("derived", "recent_window")

    @property
    def active(self):
        return self.closed_at is None

    def reaches(self, user_id):
        """True when the poll goes to this user: everyone, unless the
        admin named an audience."""
        return not self.audience_user_ids or user_id in self.audience_user_ids


class PollResponse(db.Model):
    """A user's answer to a Poll, with two-phase consent structurally
    enforced (#207):

    * Opt-in 1 (optional): the user asks the LLM to draft an answer from
      their archive (profile / recent context / intentions) —
      draft_requested_at is the consent timestamp; the draft is PRIVATE.
    * Opt-in 2 (required to share anything): the user explicitly sends the
      (reviewed/edited or hand-written) answer — sent_at is the consent
      timestamp. The admin endpoint serves ONLY status='sent' rows; drafts
      and declined rows are never visible to anyone but the user.

    status: drafting -> draft -> sent | declined ('draft_failed' when the
    LLM draft task errored; the user can retry or write manually).
    Content is encrypted at rest like all user content.
    """
    __tablename__ = "poll_response"
    id = db.Column(db.Integer, primary_key=True)
    poll_id = db.Column(db.Integer, db.ForeignKey("poll.id"),
                        nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    content = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(16), nullable=False, default="draft",
                       index=True)
    # Model id when the current content came from an LLM draft; null for
    # hand-written answers (cleared when the user edits).
    generated_by = db.Column(db.String(64), nullable=True)
    draft_task_id = db.Column(db.String(255), nullable=True)
    draft_requested_at = db.Column(db.DateTime, nullable=True)
    # How many drafts the user asked for on this answer (routes/updates
    # MAX_DRAFTS_PER_ANSWER).
    draft_count = db.Column(db.Integer, nullable=False, default=0,
                            server_default="0")
    sent_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow,
                           onupdate=datetime.utcnow)

    poll = db.relationship("Poll", backref="responses")
    user = db.relationship("User", backref="poll_responses")

    __table_args__ = (
        db.UniqueConstraint("poll_id", "user_id",
                            name="uq_poll_response_poll_user"),
    )

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext)

    def get_content(self):
        return decrypt_content(self.content) if self.content else ""


class PollDraftBatchJob(db.Model):
    """A submitted provider batch carrying poll-draft requests (#207).
    Drafts are async by construction, so they ride the Batch API (~50%
    cheaper). Mirrors ProfileBatchJob: per-item routing metadata lives in
    `items` (keyed by custom_id); the beat collector retrieves results and
    saves each draft to its PollResponse.
    """
    __tablename__ = "poll_draft_batch_job"

    id = db.Column(db.Integer, primary_key=True)
    # "anthropic" | "openai:<api_model>"
    provider_key = db.Column(db.String(64), nullable=False)
    batch_id = db.Column(db.String(255), nullable=False, index=True)
    # "pending" | "collected" | "failed"
    status = db.Column(db.String(16), nullable=False, default="pending")
    # List of per-item dicts: {custom_id, response_id, poll_id, model_id}
    items = db.Column(db.JSON, nullable=False, default=list)
    submitted_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    collected_at = db.Column(db.DateTime, nullable=True)


class FeedPick(db.Model):
    """One reference Loore put in front of the user in a reply: a tweet
    a Community Archive read named (kind 'read', PoC 2026-09-13), or a
    saved reference an agentic reply quoted (kind 'quote', #352). The
    reference itself is an ExternalItem, which carries the user's current
    read mark and verdict; this row records what the MODEL did — which
    model, its rank, for a read its relevance estimate and whether it
    recommended the tweet, and what it could know about the tweet when it
    chose — so recommendations can be judged against what the user did
    (ReferenceAction; see backend/utils/reference_log.py). Written for
    every pick and quote, whatever the user does with it afterwards. One
    row per (reply node, item)."""
    __tablename__ = "feed_pick"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"),
                        nullable=False, index=True)
    external_item_id = db.Column(db.Integer, db.ForeignKey("external_item.id"),
                                 nullable=False, index=True)
    # 'read' (a Read pick) | 'quote' (quoted by an agentic reply).
    kind = db.Column(db.String(8), nullable=False, default="read",
                     server_default="read")
    # 1 = best, in the model's order. For a quote, its position among
    # the references the reply quotes.
    rank = db.Column(db.Integer, nullable=False)
    # The model's estimate, 0-100: probability that reading it changes
    # what the user does this week. Null for rows no model scored (a
    # random control sample rendered through the same list).
    relevance = db.Column(db.Integer, nullable=True)
    recommended = db.Column(db.Boolean, nullable=False, default=False)
    # Who chose this tweet: the model id of the reply that named it, or
    # 'random' for a control sample. Kept on the row so a list merged from
    # several runs, or a sample, can still say which selector each tweet
    # came from without joining back through the node.
    picked_by = db.Column(db.String(64), nullable=True)
    # The model's one-line reason, encrypted like a reply (it paraphrases
    # the user's intentions).
    why = db.Column(db.Text, nullable=True)
    # When the model chose: the read's submit (FeedRender.created_at) or
    # the start of the turn that quoted. A batch collects hours after its
    # submit, so the row's created_at is not when the choice was made.
    decided_at = db.Column(db.DateTime, nullable=True)
    # What the model could know about the reference at decided_at: had
    # the user marked it read, and their verdict on it then. A row with
    # no prior verdict is "blind": verdicts the user gives later count
    # for it (reference_log). Null on rows from before these columns.
    prior_read = db.Column(db.Boolean, nullable=True)
    prior_verdict = db.Column(db.String(8), nullable=True)
    # A Read pick's other verdict (#502, Peter 2026-10-14): the user's
    # judgement of Loore's intro to the tweet (the paragraph above the
    # card, `why`), apart from the tweet's own verdict, which stays on
    # ExternalItem.feedback and in ReferenceAction. 'good' | 'bad' | None
    # (unrated). The value and when only: the intro is written by a model
    # that sees the user's profile and intentions, so no copy, hash or
    # excerpt of it goes with the verdict (Peter: "we shouldn't be
    # tracking the contents of the point"). Goes with the row: hidden by
    # a waiting "Delete all my content" and deleted by the purge.
    intro_verdict = db.Column(db.String(8), nullable=True)
    intro_verdict_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    node = db.relationship("Node", backref=db.backref(
        "feed_picks", cascade="all, delete-orphan"))
    item = db.relationship("ExternalItem", backref=db.backref(
        "feed_picks", cascade="all, delete-orphan"))

    __table_args__ = (
        db.UniqueConstraint("node_id", "external_item_id",
                            name="uq_feed_pick_node_item"),
    )

    def set_why(self, plaintext):
        self.why = encrypt_content(plaintext) if plaintext else None

    def get_why(self):
        return decrypt_content(self.why) if self.why else ""


class ReferenceAction(db.Model):
    """One thing the user did with a reference (#352): opened it (clicked
    through to the post), marked it read or unread, or gave a good/bad
    verdict (value; None = cleared). node_id is the reply it was done in
    (a Read reply, or an agentic reply quoting it), None when done
    outside any reply — the reference page, or a mark carried over from
    before this log existed.

    Facts only. Which actions count for which recommendation (a verdict
    given on one Read's pick counts for a parallel Read's pick of the
    same tweet) is decided when the log is read, in reference_log, so
    that rule can change without repairing stored data. The current
    state stays on ExternalItem (read_at, feedback) for the pages and the
    model."""
    __tablename__ = "reference_action"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    item_id = db.Column(
        db.Integer, db.ForeignKey("external_item.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # Deleted with the reply (node_cleanup._full_purge): NULL would mean
    # "outside any reply", which counts for other recommendations.
    node_id = db.Column(db.Integer,
                        db.ForeignKey("node.id", ondelete="CASCADE"),
                        nullable=True, index=True)
    # 'open' | 'read' | 'unread' | 'verdict'
    kind = db.Column(db.String(8), nullable=False)
    # A verdict's value: 'good' | 'bad' | None (cleared).
    value = db.Column(db.String(8), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    item = db.relationship("ExternalItem", backref=db.backref(
        "actions", cascade="all, delete-orphan"))


class FeedRender(db.Model):
    """What one Community Archive read actually sent the model (2026-09-19).

    The archive render numbers tweets 1..n and the model cites numbers, so
    a pick can only be resolved against the render it was made from. That
    render is not reproducible later: the snapshot refreshes nightly and
    the reader's seen set (read marks, bookmarks) grows between the submit
    and the batch collect. So the submit pins the list of tweet ids in
    render order here, and the collect looks the picked numbers up in it
    and fetches those few tweets by id. The window and counts are the
    reply page's record of what was read (the "which day was this?"
    question). One row per reply node, pick-less replies included; a
    rerun replaces it. It also records what the picks alone cannot: how
    many picks the collect dropped and when the owner opened the reply
    (backend/scripts/recommendation_report.py)."""
    __tablename__ = "feed_render"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"),
                        nullable=False, unique=True)
    export_id = db.Column(db.String(64), nullable=True)
    days = db.Column(db.Integer, nullable=False, default=1)
    scope = db.Column(db.String(16), nullable=False, default="all")
    # UTC bounds of the window the tweets were taken from.
    window_start = db.Column(db.DateTime, nullable=True)
    window_end = db.Column(db.DateTime, nullable=True)
    # A read of part of the window (#717: the newest tweets that fit the
    # prompt, or the next older ones after the thread's earlier reads):
    # when its oldest and newest tweet were posted (UTC). Null when the
    # read had the whole window (every read before #717).
    page_start = db.Column(db.DateTime, nullable=True)
    page_end = db.Column(db.DateTime, nullable=True)
    tweet_count = db.Column(db.Integer, nullable=False, default=0)
    account_count = db.Column(db.Integer, nullable=False, default=0)
    # Tweets in the window the reader had already marked read (any row
    # of the tweet, #352) and that therefore never reached the model.
    # (From #511 until #717 a read again on the same export kept the list
    # of the read before it; its rows count that list's exclusions.)
    excluded_count = db.Column(db.Integer, nullable=False, default=0)
    # Comma-joined tweet ids in render order: index i (0-based) is the
    # tweet the model saw as #i+1. ~100 KB for a day of the archive. The
    # next read in the thread leaves these out (#717,
    # ca_feed.gleaned_tweet_ids).
    tweet_ids = db.Column(db.Text, nullable=False, default="")
    # How many of the model's picks the collect could not show
    # (ca_feed.count_dropped_picks, on the batch collect and the admin's
    # live rerun alike; 2026-10-02): the tweet behind the number is no
    # longer in the archive snapshot, or the number is outside the render,
    # or (a live read again that kept the earlier list, #511 until #717)
    # the reader had read the tweet since that list was made. Each number once; a
    # number cited only in the verdict is no pick. With no FeedPick row on the reply, a positive count means
    # every pick was dropped, and 0 means the model picked nothing.
    # Replies collected before the column existed read 0 either way.
    dropped_picks = db.Column(db.Integer, nullable=False, default=0,
                              server_default="0")
    # When the reply's owner first fetched the finished reply: GET of the
    # reply node, or an llm-status poll that returned it to a thread page
    # left open while the batch ran and said it was visible (?visible=1;
    # a hidden tab's poll does not count) (ca_feed.mark_read_reply_opened).
    # Set once; another user or an admin opening the reply never sets it.
    # Null on replies nobody has opened since the column was added
    # (2026-10-02), whatever happened before.
    opened_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    node = db.relationship("Node", backref=db.backref(
        "feed_render", uselist=False, cascade="all, delete-orphan"))

    def set_tweet_ids(self, ids):
        self.tweet_ids = ",".join(str(i) for i in ids)

    def tweet_id_for(self, n):
        """The tweet id the model saw as #n, or None."""
        ids = self.tweet_ids.split(",") if self.tweet_ids else []
        if 1 <= n <= len(ids):
            return ids[n - 1] or None
        return None


class NewsItem(db.Model):
    """One news article from a public RSS or Atom feed (NEWS_GLEAN_V1,
    experimental; utils/news_feeds.py collects them). Shared by every
    user and stored in plaintext: it is what the feed published, the
    title and the feed's own short description, never the article page
    and never anything of a user's. A news glean lists the last day of
    these in its prompt (utils/news_glean.py). Kept NEWS_RETENTION_DAYS
    (utils/news_feeds.py), then deleted by the collector."""
    __tablename__ = "news_item"
    id = db.Column(db.Integer, primary_key=True)
    # The feed's key in backend/news_feeds.py, and its title as listed
    # there (the card's byline).
    feed_key = db.Column(db.String(64), nullable=False, index=True)
    feed_title = db.Column(db.String(128), nullable=False)
    # sha256 hex of the article's canonical URL (utils/web_clip): the
    # same key a clip of the article gets.
    external_id = db.Column(db.String(64), nullable=False, unique=True)
    # At most 512 characters, the width of ExternalItem.url, which a pick
    # copies (the collector skips an article with a longer one).
    url = db.Column(db.String(512), nullable=False)
    title = db.Column(db.String(512), nullable=False)
    # Lowercased words of the title: the cross-feed duplicate check.
    title_key = db.Column(db.String(512), nullable=False, index=True)
    # The feed's own description of the article, HTML stripped, cut to
    # NEWS_SUMMARY_CHARS.
    summary = db.Column(db.Text, nullable=True)
    author = db.Column(db.String(256), nullable=True)
    # UTC. The feed's date, or the fetch time when the feed gave none or
    # one in the future.
    published_at = db.Column(db.DateTime, nullable=False, index=True)
    fetched_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    lang = db.Column(db.String(8), nullable=True)
    # The article's own text, for the news glean's second step only (model
    # input; never copied into a user's row, never shown as a copy of the
    # article): read from its page by utils/news_text.py, or, for a source
    # whose feed carries the text (an abstract, a forum post), from the
    # feed. Public material, plaintext, cut to NEWS_TEXT_CHARS, deleted
    # with the row. NULL: no text (yet).
    text = db.Column(db.Text, nullable=True)
    # 'ok' (read from the page) | 'feed' (from the feed; the page is never
    # fetched) | 'too_short' | 'robots' | 'blocked_*' | 'http_<status>' |
    # 'not_html' | 'too_large' | 'timeout' | another short failure label.
    # NULL: not tried yet.
    text_status = db.Column(db.String(32), nullable=True)
    # When the page was last tried: one attempt per article per day.
    text_fetched_at = db.Column(db.DateTime, nullable=True)
    # The page dates the article more than a week before its feed date:
    # old news republished. Kept at its feed date (so it is neither deleted
    # early nor stored again as new) and left out of every list.
    old_news = db.Column(db.Boolean, nullable=True)


class NewsFeedState(db.Model):
    """What the collector keeps per feed between runs: the validators of
    a conditional GET (ETag, Last-Modified), and the last run's outcome
    for `flask news-fetch` and the logs."""
    __tablename__ = "news_feed_state"
    feed_key = db.Column(db.String(64), primary_key=True)
    etag = db.Column(db.String(256), nullable=True)
    last_modified = db.Column(db.String(64), nullable=True)
    last_fetched_at = db.Column(db.DateTime, nullable=True)
    last_ok_at = db.Column(db.DateTime, nullable=True)
    # When the current streak of failed runs began; cleared by a success.
    # Only the alert for a source that keeps failing reads it, and only
    # for a feed that never succeeded (else last_ok_at starts the streak).
    first_failed_at = db.Column(db.DateTime, nullable=True)
    # 'ok' | 'not_modified' | 'error'; the error is a short label
    # (exception type or HTTP status), never a response body.
    last_status = db.Column(db.String(16), nullable=True)
    last_error = db.Column(db.String(128), nullable=True)
    last_new_items = db.Column(db.Integer, nullable=True)


class NewsRender(db.Model):
    """What one news glean's reply was shown (NEWS_GLEAN_V1): the twin of
    FeedRender, which stays the tweets' record. The list numbers articles
    1..n and the model cites numbers, so the reply pins the NewsItem ids
    in list order here before the call; the collect resolves picks
    against it, and the next news glean in the thread leaves these out
    (utils/news_glean.gleaned_news_ids). One row per reply."""
    __tablename__ = "news_render"
    id = db.Column(db.Integer, primary_key=True)
    node_id = db.Column(db.Integer, db.ForeignKey("node.id"),
                        nullable=False, unique=True)
    # Which glean read the list: NULL = news (NewsItem ids), "world_risks"
    # = the Sentinel monitor's items (SentinelItem ids).
    source = db.Column(db.String(16), nullable=True)
    days = db.Column(db.Integer, nullable=False, default=1)
    # UTC bounds of the articles listed (oldest and newest published_at).
    window_start = db.Column(db.DateTime, nullable=True)
    window_end = db.Column(db.DateTime, nullable=True)
    item_count = db.Column(db.Integer, nullable=False, default=0)
    feed_count = db.Column(db.Integer, nullable=False, default=0)
    # Articles of the window left out because the user had been shown
    # them as picks already.
    excluded_count = db.Column(db.Integer, nullable=False, default=0)
    # Comma-joined NewsItem ids in list order: index i is the article the
    # model saw as #i+1.
    item_ids = db.Column(db.Text, nullable=False, default="")
    # Their external ids (canonical-URL hashes), same order: the record
    # outlives the NewsItem rows, which are deleted after two weeks.
    external_ids = db.Column(db.Text, nullable=False, default="")
    dropped_picks = db.Column(db.Integer, nullable=False, default=0,
                              server_default="0")
    # The two-step glean (NEWS_GLEAN_STEPS = 2): the steps it ran (1 or
    # 2), the first step's list (how many articles, and their external ids,
    # which the next news glean in the thread leaves out too), how many it
    # shortlisted, and how many of the shortlist the second step had the
    # article's text for, or only the description. NULL on a one-step
    # render's step-two fields.
    steps = db.Column(db.Integer, nullable=True)
    list_count = db.Column(db.Integer, nullable=True)
    listed_external_ids = db.Column(db.Text, nullable=True)
    shortlist_count = db.Column(db.Integer, nullable=True)
    text_count = db.Column(db.Integer, nullable=True)
    text_missing_count = db.Column(db.Integer, nullable=True)
    # How the first step chose: 'score' (each article scored 1-10, in
    # batches) or 'shortlist' (numbers only). Shortlisted articles step 2
    # could not fit (cut for the budget: they stay listable for the next
    # glean), the scoring batches that failed (their articles scored 0 and
    # stay listable too), and the scores themselves: NewsItem id -> {score,
    # reason}, the reason being the model's own few words on what in the
    # reader's profile, intentions or conversation the article could bear
    # on. Encrypted like a pick's why (it paraphrases the reader); no
    # article text.
    step1 = db.Column(db.String(16), nullable=True)
    cut_count = db.Column(db.Integer, nullable=True)
    failed_batches = db.Column(db.Integer, nullable=True)
    scores = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    node = db.relationship("Node", backref=db.backref(
        "news_render", uselist=False, cascade="all, delete-orphan"))

    def set_scores(self, scores):
        """*scores*: {NewsItem id: score or (score, reason)}, or None."""
        import json
        if not scores:
            self.scores = None
            return
        out = {}
        for item_id, value in scores.items():
            score, reason = (value if isinstance(value, tuple)
                             else (value, None))
            out[str(item_id)] = {"score": int(score), "reason": reason}
        self.scores = encrypt_content(json.dumps(out, sort_keys=True))

    def get_scores(self):
        """{NewsItem id (text): {"score", "reason"}}, or {}."""
        import json
        return json.loads(decrypt_content(self.scores)) if self.scores else {}

    def item_id_for(self, n):
        """The NewsItem id the model saw as #n, or None."""
        ids = self.item_ids.split(",") if self.item_ids else []
        if 1 <= n <= len(ids) and ids[n - 1]:
            return int(ids[n - 1])
        return None


class SentinelLogin(db.Model):
    """This Loore instance's sign-in to the Sentinel monitor (the World
    risks glean, NEWS_GLEAN_V1, experimental): an OAuth device
    authorization an admin approves on Sentinel's site (flask
    news-sentinel-login). One row per site. The bearer token is
    encrypted at rest and never logged or shown; a 401 from the site sets
    expired_at, and the fetch stops until the next sign-in."""
    __tablename__ = "sentinel_login"
    id = db.Column(db.Integer, primary_key=True)
    site = db.Column(db.String(255), nullable=False, unique=True)
    token = db.Column(db.Text, nullable=False)
    role = db.Column(db.String(32), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expired_at = db.Column(db.DateTime, nullable=True)
    last_fetch_at = db.Column(db.DateTime, nullable=True)
    last_fetch_status = db.Column(db.String(32), nullable=True)
    # {path: ETag} of the last answers, sent back as If-None-Match.
    etags = db.Column(db.Text, nullable=True)
    # The date (YYYY-MM-DD) of the newest digest fetched.
    latest_date = db.Column(db.String(10), nullable=True)

    def set_token(self, token):
        self.token = encrypt_content(token)

    def get_token(self):
        return decrypt_content(self.token)


class SentinelItem(db.Model):
    """One item of the Sentinel monitor's daily digest, shared by every
    user (the World risks glean, NEWS_GLEAN_V1): an item of the report or
    one Sentinel kept that day without putting it in the report. Their
    text (title, summary, reason) is third-party content and goes to a
    model only as data. Stored once per Sentinel item id."""
    __tablename__ = "sentinel_item"
    id = db.Column(db.Integer, primary_key=True)
    sentinel_id = db.Column(db.String(64), nullable=False, unique=True)
    # sha256 of the canonical URL (the web clip's key), of the discussion
    # URL when the item has no URL of its own.
    external_id = db.Column(db.String(64), nullable=False, index=True)
    kind = db.Column(db.String(32), nullable=True)
    source_name = db.Column(db.String(128), nullable=True)
    title = db.Column(db.String(512), nullable=False)
    url = db.Column(db.String(512), nullable=True)
    discussion_url = db.Column(db.String(512), nullable=True)
    published_at = db.Column(db.DateTime, nullable=True, index=True)
    summary = db.Column(db.Text, nullable=False, default="")
    importance = db.Column(db.Integer, nullable=True)
    reason = db.Column(db.Text, nullable=True)
    # The item's scopes, by Sentinel's readable names, as a JSON list.
    scopes = db.Column(db.Text, nullable=True)
    digest_date = db.Column(db.String(10), nullable=False, index=True)
    in_report = db.Column(db.Boolean, nullable=False, default=False)
    fetched_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow)


class ExternalDigestBatchJob(db.Model):
    """A submitted provider batch carrying nightly external-digest
    rebuilds — one request per user whose saved references changed.
    Nothing waits on a digest (it rebuilds at ~4am local), so it rides
    the Batch API (~50% cheaper). Mirrors PollDraftBatchJob: per-item
    routing metadata lives in `items` (keyed by custom_id); the beat
    collector retrieves results and saves each digest artifact.
    """
    __tablename__ = "external_digest_batch_job"

    id = db.Column(db.Integer, primary_key=True)
    # "anthropic" | "openai:<api_model>"
    provider_key = db.Column(db.String(64), nullable=False)
    batch_id = db.Column(db.String(255), nullable=False, index=True)
    # "pending" | "collected" | "abandoned" (never ended within the
    # collector's patience — the user reads as stale and is resubmitted)
    status = db.Column(db.String(16), nullable=False, default="pending")
    # List of per-item dicts: {custom_id, user_id, model_id, corpus_at
    # (ISO, the corpus state the prompt rendered), total_items}
    items = db.Column(db.JSON, nullable=False, default=list)
    submitted_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    collected_at = db.Column(db.DateTime, nullable=True)


class RecentContextBatchJob(db.Model):
    """A submitted provider batch carrying recent-context summaries (#380):
    one request per user whose writing crossed the regeneration threshold.
    Nobody waits on a recent context, so it rides the Batch API (~50%
    cheaper); until a batch is collected, prompts keep reading the user's
    previous summary. Mirrors ExternalDigestBatchJob: per-item routing
    metadata lives in `items` (keyed by custom_id); the beat collector
    retrieves results and saves each UserRecentContext.
    """
    __tablename__ = "recent_context_batch_job"

    id = db.Column(db.Integer, primary_key=True)
    # "anthropic" | "openai:<api_model>"
    provider_key = db.Column(db.String(64), nullable=False)
    batch_id = db.Column(db.String(255), nullable=False, index=True)
    # "pending" | "collected" | "abandoned" (never ended within the
    # collector's patience; its items count as failed)
    status = db.Column(db.String(16), nullable=False, default="pending")
    # List of per-item dicts: {custom_id, user_id, profile_id, model_id,
    # data_cutoff and source_data_cutoff (ISO or None: the window the
    # prompt rendered), source_tokens}, plus `outcome` once the job is
    # collected: "saved" | "refused" (cut off before any text; billed) |
    # "failed" (no usable result) | "skipped" (not saved: account opted
    # out or deleted, or a newer summary already covers the window).
    items = db.Column(db.JSON, nullable=False, default=list)
    submitted_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    # Indexed: the refusal backoff counts failed items in jobs collected
    # after the user's last saved summary (utils/refusal_backoff.py).
    collected_at = db.Column(db.DateTime, nullable=True, index=True)


class AnthropicBatchDeletion(db.Model):
    """An Anthropic Message Batch Loore created, kept until the batch is
    deleted at Anthropic once Loore no longer needs it (#693; the OpenAI
    twin, #667, deletes a batch's files).

    The row is written in the same commit as the record that owns the
    batch (the batch job row, or the Glean reply's "_batch" entry), so a
    crash between saving the results and deleting the batch leaves a row
    the hourly sweep finds (utils/anthropic_batch_deletion.py). Batch ids,
    ids and times only: nothing of a request or a result."""
    __tablename__ = "anthropic_batch_deletion"

    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.String(255), nullable=False, unique=True)
    # What owns the batch: a batch job table's name
    # ("profile_batch_job", ...), "read" (a Glean reply's one-item batch,
    # on node_id), or the code that queued an unowned batch for deletion
    # ("backfill_intentions", "purge").
    source = db.Column(db.String(32), nullable=False)
    # The reply node of a "read" batch. No foreign key: the node can be
    # deleted before its batch is.
    node_id = db.Column(db.Integer, nullable=True)
    # The key the batch was created under ("chat" | "train"): a batch
    # lives in its key's workspace.
    key_type = db.Column(db.String(16), nullable=False, default="chat")
    created_at = db.Column(
        db.DateTime, nullable=False, default=datetime.utcnow)
    # When the sweep last looked at the row: it takes the rows it looked
    # at longest ago first.
    checked_at = db.Column(db.DateTime, nullable=True)
    # When Loore asked Anthropic to cancel the batch (it was still
    # running when Loore no longer needed it).
    cancel_requested_at = db.Column(db.DateTime, nullable=True)
    # Failed delete calls, and the last one's error type.
    attempts = db.Column(db.Integer, nullable=False, default=0)
    last_error = db.Column(db.String(64), nullable=True)
    # When Anthropic confirmed the deletion (or answered 404).
    deleted_at = db.Column(db.DateTime, nullable=True, index=True)


class UserDataPurge(db.Model):
    """One request to delete all of a user's data (#268), and the record
    of what the purge did.

    A request to delete all of a user's writing, the user's own ("Delete
    all my content") or an admin's ("Purge data"; Peter, 2026-10-13: "it
    should definitely work the same as user doing themselves"), hides
    everything it will delete at once (``scope = "hidden"``; what it hid
    is recorded in ``UserDataPurgeHidden``) and waits out a grace period
    (``scheduled_for``) during which the user can restore it, and the
    admin can undo an admin's request; the purge then deletes what the
    request hid, and what the user writes after it stays. A job with
    ``scope = "all"`` deletes everything of the user's: an account
    deletion, or one created from a shell for an erasure that cannot
    wait (the app offers none). The beat task
    ``backend.tasks.user_purge.process_user_data_purges`` claims due jobs
    and jobs whose runner stopped sending heartbeats, so a purge resumes
    after a crash or a deploy; every step of the purge is idempotent.

    ``user_id`` and the requester carry no foreign key on purpose: the
    record must outlive the account when account deletion (#269) drops
    the user row. Nothing here is user content: ``counts`` holds row and
    file counts per table, ``error`` the exception class and message of
    a failed run (the purge never loads content, so none can be in it).

    status: scheduled -> running -> done; scheduled -> cancelled;
    running -> failed after PURGE_MAX_ATTEMPTS runs that did not finish.

    With ``delete_account`` (#269) the job deletes the account too: after
    the purge, the identity layer (backend/utils/account_deletion.py)
    removes the user row and everything that must not outlive it. A
    restore inside the grace period cancels the job.
    """
    __tablename__ = "user_data_purge"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, nullable=False, index=True)
    # "self" (the user's own request) | "admin" | "unclaimed" (a
    # pre-filled account nobody claimed within the period, #685: due at
    # once, no email, the handle not held back)
    source = db.Column(db.String(16), nullable=False)
    # What the purge deletes: "hidden" = what the request hid when it was
    # made (UserDataPurgeHidden), the user's own request or an admin's;
    # "all" = everything of the user's (an account deletion).
    scope = db.Column(db.String(16), nullable=False, default="all",
                      server_default="all")
    requested_by_id = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(16), nullable=False, default="scheduled",
                       index=True)
    # The latest request: the user's "Delete all my content" while a
    # content deletion waits adds to it and moves this and scheduled_for
    # (Peter, 2026-10-15; user_purge.extend_waiting_purge). A job that
    # read the user's content before it saves nothing from it (#590,
    # hidden_rows.read_before_deletion).
    requested_at = db.Column(db.DateTime, nullable=False,
                             default=datetime.utcnow)
    # The first request of a content deletion, which a second request
    # does not move: a restore drops the profile versions Loore built
    # since then (#590, user_purge.restore_profile_versions). Null on
    # jobs from before #590 (requested_at stands in).
    first_requested_at = db.Column(db.DateTime, nullable=True)
    # When the purge may start: the end of the grace period
    # (PURGE_GRACE_DAYS) after the latest request, for the user's own
    # request and an admin's alike.
    scheduled_for = db.Column(db.DateTime, nullable=False, index=True)
    cancelled_at = db.Column(db.DateTime, nullable=True)
    cancelled_by_id = db.Column(db.Integer, nullable=True)
    # When the first runner started.
    started_at = db.Column(db.DateTime, nullable=True)
    # When the runner of the current claim started; null while the claim
    # waits in the Celery queue (such a claim is not an attempt).
    runner_started_at = db.Column(db.DateTime, nullable=True)
    # Set at the claim, touched by the runner after every chunk; a running
    # job whose heartbeat is older than PURGE_STALE_AFTER is claimed again.
    heartbeat_at = db.Column(db.DateTime, nullable=True)
    # Since when the runner has been waiting for the user's in-flight
    # tasks to end before it deletes anything (null when not waiting).
    waiting_since = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    # Runs that started (one per claim, counted when its runner starts);
    # once PURGE_MAX_ATTEMPTS have started without finishing, the next
    # beat marks the job failed instead of claiming it again.
    attempts = db.Column(db.Integer, nullable=False, default=0,
                         server_default="0")
    # The claim token: the Celery task id of the runner that holds the
    # job. A runner whose token no longer matches stops.
    task_id = db.Column(db.String(64), nullable=True)
    counts = db.Column(db.JSON, nullable=True)
    error = db.Column(db.String(255), nullable=True)
    # Account deletion (#269): the purge is followed by the deletion of
    # the account itself.
    delete_account = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=db.text("false"))
    # The waiting "Delete all my content" (the user's or an admin's) that
    # an account deletion replaced: its source, requester, scope and dates
    # (JSON, ids and ISO dates only). An admin's Undo of the account
    # deletion puts that request back as it was, so the writing it hid
    # stays hidden (account_deletion.undo_admin_deletion). Null otherwise.
    replaced = db.Column(db.JSON, nullable=True)

    ACTIVE_STATUSES = ("scheduled", "running")


class ReleasedUsername(db.Model):
    """A username freed by an account deletion (#269), kept from new
    accounts until ``reserved_until``: somebody else taking a deleted
    account's handle could pass for that person, and old links to
    /@<handle> would show the newcomer's pages. Covers the account's
    current handle and its former ones (#253). No foreign key and no
    other data: the account is gone, only the handle and the dates
    remain, and the row may be deleted once the reservation is over."""
    __tablename__ = "released_username"

    id = db.Column(db.Integer, primary_key=True)
    # Lowercased, like UsernameHistory: handles are unique
    # case-insensitively and every lookup is an equality on this column.
    username = db.Column(db.String(64), nullable=False, unique=True,
                         index=True)
    released_at = db.Column(db.DateTime, nullable=False,
                            default=datetime.utcnow)
    reserved_until = db.Column(db.DateTime, nullable=False)


class UserDataPurgeHidden(db.Model):
    """What one "Delete all my content" job hid, the user's own or an
    admin's "Purge data" (#268; Peter, 2026-10-09: everything is hidden at
    once, "Restore my content" brings back exactly that, and the purge
    deletes it after the grace period; 2026-10-13: the admin's works the
    same way). The user's request while the job waits adds what they
    wrote since under the same job (2026-10-15: one date, one restore).

    One row per hidden thing, written in the same transaction as the job:
    * ``kind`` = "node", ``row_id`` = a node of the user's that was live
      at the request; the request soft-deleted it (``deleted_at``) and a
      restore clears that again.
    * ``kind`` = "node_deleted": a node the user had deleted before the
      request. Purged with it, never restored.
    * ``kind`` = a per-user table (``HIDDEN_ROW_TABLES``), ``row_id`` =
      its row: hidden while this row exists (backend/utils/hidden_rows.py
      leaves it out of every ORM query).
    * ``kind`` = "file", ``path`` = a folder or file of the user's audio
      or import storage that existed at the request ("audio:<rel>" or
      "stash:<rel>"), so the purge deletes those and not what the user
      records afterwards.

    Deleted by a restore (the rows show again) and at the end of the
    purge (the rows are gone). Ids and paths only, never content.

    A job that waited when the short profile description was removed
    (#538) may still have a ``kind`` = "user_description" row. Nothing
    reads that kind any more: every reader asks for its own kinds, and
    the restore and the purge delete a job's rows whatever their kind."""
    __tablename__ = "user_data_purge_hidden"

    id = db.Column(db.Integer, primary_key=True)
    job_id = db.Column(db.Integer, db.ForeignKey("user_data_purge.id"),
                       nullable=False, index=True)
    kind = db.Column(db.String(48), nullable=False)
    row_id = db.Column(db.Integer, nullable=True)
    path = db.Column(db.String(512), nullable=True)

    __table_args__ = (
        db.Index("ix_user_data_purge_hidden_kind_row", "kind", "row_id"),
    )


class PrefillBundleLoad(db.Model):
    """One load of a pre-fill bundle from the lab into an account (#698,
    backend/utils/prefill_bundle_load.py; docs/PREFILL-BUNDLES.md).

    A bundle is the lab's prepared material for one Community Archive
    member, keyed by their X id: their public tweets and the profile (and
    intentions, where built) drafted from them. The load writes it into
    the account whose X id is the bundle's, in committed chunks, and
    records here where it got to, so a run that stops (a deploy, a crash)
    is continued by the next one from the same place.

    origin: "admin" (the admin's "Make ready from prepared material") or
    "self" (the person's Yes on "Start from your tweets").
    status: queued -> running -> done | failed | stopped (a "no" given
    while it ran: what was loaded stays, linked); "refused" records an
    automatic load that found a bundle but did not start (``error`` says
    why), so the admin sees it; "held" (``error`` "held_as_spam") is a
    load or a Yes's check the spam hold stopped (#732), sent again from
    where it was once the account is no longer held.
    stage: check (a Yes: is there a bundle?) -> header -> nodes -> links
    -> finish -> (merge ->) done.

    Nothing here is content: counts, the bundle's checksum and dates, the
    X id and the handle the bundle was made under, and ``error`` (a code
    or an exception class, never a message that could quote content).
    A loaded account is recognisable without this table too: the load
    sets ``User.prefilled_handle``, as every pre-fill does.
    """
    __tablename__ = "prefill_bundle_load"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    x_id = db.Column(db.String(64), nullable=False, index=True)
    # The handle the bundle was made under (the manifest's), for the admin.
    handle = db.Column(db.String(64), nullable=True)
    origin = db.Column(db.String(8), nullable=False)
    requested_by_id = db.Column(db.Integer, nullable=True)
    # The admin loaded over an owner's sign-in or own writing.
    forced = db.Column(db.Boolean, nullable=False, default=False,
                       server_default=db.text("false"))
    # Let the person in (approve the account) when the load is done.
    approve_when_done = db.Column(db.Boolean, nullable=False, default=False,
                                  server_default=db.text("false"))
    status = db.Column(db.String(16), nullable=False, default="queued")
    stage = db.Column(db.String(16), nullable=False, default="check")
    error = db.Column(db.String(255), nullable=True)
    # The bundle object's sha256 from its manifest, checked after every
    # download; the formats and dates the manifest gave.
    bundle_sha256 = db.Column(db.String(64), nullable=False)
    bundle_format = db.Column(db.Integer, nullable=True)
    dump_format = db.Column(db.Integer, nullable=True)
    exported_at = db.Column(db.DateTime, nullable=True)
    newest_entry_at = db.Column(db.DateTime, nullable=True)
    # The bundle's parts as the manifest gave them ([{offset, length,
    # lines, sha256}], the header first): a run reads the next part by its
    # byte range and checks its sha256.
    members = db.Column(db.JSON, nullable=True)
    # Progress: entries in the bundle, entries read by the first pass
    # (created or found already there) and by the link pass.
    nodes_total = db.Column(db.Integer, nullable=False, default=0)
    nodes_done = db.Column(db.Integer, nullable=False, default=0)
    links_done = db.Column(db.Integer, nullable=False, default=0)
    created_count = db.Column(db.Integer, nullable=False, default=0)
    skipped_count = db.Column(db.Integer, nullable=False, default=0)
    relinked_count = db.Column(db.Integer, nullable=False, default=0)
    profiles_count = db.Column(db.Integer, nullable=False, default=0)
    artifacts_count = db.Column(db.Integer, nullable=False, default=0)
    # The run that holds the load (claim token) and its last sign of life.
    run_token = db.Column(db.String(32), nullable=True)
    heartbeat_at = db.Column(db.DateTime, nullable=True)
    # Runs started since the last committed chunk: a run that is killed
    # again and again by the same chunk stops the load.
    stalled_runs = db.Column(db.Integer, nullable=False, default=0)
    # The final merge run again on production (Peter, 2026-11-13): when the
    # bundle's final profile was written by another model than this
    # account's merge model, one live call merges the loaded windows again
    # (backend/utils/prefill_bundle_merge.py). merge_wanted: the load asks
    # for it (the person's Yes; the admin's option, on by default).
    # merge_status: None (not asked) | due | running | retry | done |
    # skipped | superseded | failed; merge_error a code. The person waits
    # for it ("Preparing your starting point…") at most MERGE_WAIT from
    # merge_started_at; the attempts are bounded.
    merge_wanted = db.Column(db.Boolean, nullable=False, default=False,
                             server_default=db.text("false"))
    merge_status = db.Column(db.String(16), nullable=True)
    merge_attempts = db.Column(db.Integer, nullable=False, default=0)
    merge_started_at = db.Column(db.DateTime, nullable=True)
    merge_heartbeat_at = db.Column(db.DateTime, nullable=True)
    merge_model = db.Column(db.String(64), nullable=True)
    merge_error = db.Column(db.String(64), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)


class PrefillBundleNodeMap(db.Model):
    """Which entry a load created (or found) for each entry id of the
    bundle (#698): the link pass reads it to point replies and
    continuations at the new rows, and a resumed run reads it instead of
    holding the map in memory. Deleted when the load is done. Ids only;
    ``new_id`` is a plain id (the purge deletes nodes before these
    rows)."""
    __tablename__ = "prefill_bundle_node_map"

    load_id = db.Column(db.Integer, primary_key=True, autoincrement=False)
    old_id = db.Column(db.BigInteger, primary_key=True, autoincrement=False)
    new_id = db.Column(db.Integer, nullable=False)
    # False when the entry was already in the account (dedup on its key):
    # the link pass leaves such rows as they are.
    created = db.Column(db.Boolean, nullable=False, default=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)


class StripeEvent(db.Model):
    """A Stripe webhook event already applied (#438): its id is the key,
    so a redelivered event is answered without being applied again
    (routes/webhooks.stripe_webhook). Ids and the type only."""
    __tablename__ = "stripe_event"

    id = db.Column(db.String(255), primary_key=True)
    type = db.Column(db.String(128), nullable=False)
    received_at = db.Column(db.DateTime, nullable=False,
                            default=datetime.utcnow)


class DiscountCode(db.Model):
    """A code that opens the discounted price (#438; Peter, 2026-11-12:
    "opened by a code, no proof asked"). Loore's own, not a Stripe
    promotion code: redeemed in Loore, it makes the backend start the
    checkout with the discounted price. Created in the admin panel."""
    __tablename__ = "discount_code"

    id = db.Column(db.Integer, primary_key=True)
    # Stored upper-case without spaces (utils/discount_codes.normalize).
    code = db.Column(db.String(64), nullable=False, unique=True)
    # NULL: no limit. Counts checkouts in progress and completed ones.
    max_uses = db.Column(db.Integer, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    note = db.Column(db.String(255), nullable=True)
    active = db.Column(db.Boolean, nullable=False, default=True,
                       server_default=db.text("true"))
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                              nullable=True)


class DiscountRedemption(db.Model):
    """A use of a discount code: written once, when the subscription the
    code opened is created and kept (never when a checkout is opened), one
    row per subscription. "void" when that subscription was cancelled as
    a duplicate, which gives the use back. An account deletion keeps the
    row without the account, so a code's use count stays right."""
    __tablename__ = "discount_redemption"

    id = db.Column(db.Integer, primary_key=True)
    code_id = db.Column(db.Integer, db.ForeignKey("discount_code.id"),
                        nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=True, index=True)
    stripe_subscription_id = db.Column(db.String(255), nullable=False,
                                       unique=True)
    state = db.Column(db.String(16), nullable=False, default="redeemed")
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)


class CheckoutSession(db.Model):
    """A Stripe Checkout Session Loore opened (#438). An account has at
    most one "open" at a time: opening another expires the one before at
    Stripe, so only one can be completed. A session that carries a
    discount code is expired when the code's last use goes to someone
    else. Ids, the level and the code only."""
    __tablename__ = "checkout_session"

    id = db.Column(db.String(255), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    level = db.Column(db.String(16), nullable=False)
    code_id = db.Column(db.Integer, db.ForeignKey("discount_code.id"),
                        nullable=True, index=True)
    # "open", "complete" or "expired".
    state = db.Column(db.String(16), nullable=False, default="open")
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)


class Invite(db.Model):
    """A personal invite (#439; Peter, 2026-11-13: "one invite a month, no
    accumulation of invites"): made by an account for one named person,
    by X handle or email address. Its link records a referral for exactly
    one sign-up, that person's (utils/referrals). One a calendar month
    (UTC) per inviter, one open at a time; INVITE_EXPIRY_DAYS after it is
    made an unused one expires. An account deletion keeps the row without
    the deleted account."""
    __tablename__ = "invite"
    __table_args__ = (
        # One open invite per inviter, and one used invite per inviter and
        # month it was made in, held by the database too (utils/referrals
        # also takes a per-inviter lock and changes a state only while it
        # is open).
        db.Index("uq_invite_one_open_per_inviter", "inviter_id",
                 unique=True,
                 postgresql_where=db.text("state = 'open'"),
                 sqlite_where=db.text("state = 'open'")),
        db.Index("uq_invite_one_used_per_inviter_month", "inviter_id",
                 "month", unique=True,
                 postgresql_where=db.text("state = 'used'"),
                 sqlite_where=db.text("state = 'used'")),
    )

    id = db.Column(db.Integer, primary_key=True)
    inviter_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                           nullable=True, index=True)
    # Random (secrets.token_urlsafe), never derived from anything.
    code = db.Column(db.String(32), nullable=False, unique=True)
    # "x" (an X handle) or "email".
    kind = db.Column(db.String(8), nullable=False)
    # The handle (lower case, no "@") or the address (lower case), only
    # while the invite is open: personal data of someone who may never
    # sign up, so it is cleared when the invite is used, withdrawn or
    # expires. Matching is all it is for.
    target = db.Column(db.String(320), nullable=True)
    # For an X handle: the X account id it named when the invite was made
    # (a sign-in matches on it, so a handle taken over by someone else
    # does not match). NULL when it could not be looked up then (the
    # handle's text is matched instead). Cleared with the target.
    target_x_id = db.Column(db.String(32), nullable=True)
    # "YYYY-MM" (UTC): the month whose invite this is.
    month = db.Column(db.String(7), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)
    # "open", "used", "withdrawn" or "expired"; ended_at when it stopped
    # being open.
    state = db.Column(db.String(16), nullable=False, default="open",
                      index=True)
    ended_at = db.Column(db.DateTime, nullable=True)


class Referral(db.Model):
    """Who invited whom (#439), recorded at the friend's signup through
    the inviter's invite, and the free week each got on the friend's first
    payment (utils/referrals). One per friend: the first inviter is kept.
    An account deletion keeps the row without the deleted account."""
    __tablename__ = "referral"

    id = db.Column(db.Integer, primary_key=True)
    inviter_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                           nullable=True, index=True)
    friend_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                          nullable=True, unique=True)
    # The invite the friend signed up through (NULL for a referral made
    # through the reusable link that invites replaced).
    invite_id = db.Column(db.Integer, db.ForeignKey("invite.id"),
                          nullable=True, unique=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    # Set once, on the friend's first payment above zero.
    rewarded_at = db.Column(db.DateTime, nullable=True)
    reward_invoice_id = db.Column(db.String(255), nullable=True)
    # Per side: "granted", "failed" (Stripe refused; give it by hand),
    # "skipped_deleted", "skipped_no_account" or "skipped_self"; NULL
    # before the reward. The credit as Stripe made it.
    inviter_reward = db.Column(db.String(32), nullable=True)
    inviter_credit_cents = db.Column(db.Integer, nullable=True)
    inviter_credit_currency = db.Column(db.String(8), nullable=True)
    inviter_credit_txn = db.Column(db.String(255), nullable=True)
    friend_reward = db.Column(db.String(32), nullable=True)
    friend_credit_cents = db.Column(db.Integer, nullable=True)
    friend_credit_currency = db.Column(db.String(8), nullable=True)
    friend_credit_txn = db.Column(db.String(255), nullable=True)


class DiscountCodeAttempt(db.Model):
    """A code an account tried, for the code field's rate limit
    (DISCOUNT_CODE_ATTEMPTS_PER_HOUR). Only who and when, never the text
    tried."""
    __tablename__ = "discount_code_attempt"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow, index=True)
    ok = db.Column(db.Boolean, nullable=False, default=False)


class BillingRequest(db.Model):
    """A checkout started, a subscription synced or the billing page
    (Stripe's portal) opened by an account (#697), for the hourly limits
    on each (CHECKOUT_STARTS_PER_HOUR, BILLING_SYNCS_PER_HOUR,
    BILLING_PORTALS_PER_HOUR; utils/billing_limits), or a call to the paid
    X API it started (a bookmark sync by hand, an invite's handle lookup),
    for the daily limits on those. Only who, which and when."""
    __tablename__ = "billing_request"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # "checkout", "sync", "portal", "x_bookmark_sync" or "x_invite_lookup"
    # (at most 16 characters).
    kind = db.Column(db.String(16), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow, index=True)


class TrialCard(db.Model):
    """A card that started a free trial (#697): one trial per card as
    well as per account (utils/trial_cards). Only a keyed hash of the
    card's Stripe fingerprint (never the fingerprint, never card data)
    and when the trial started. An account deletion keeps the row without
    the account, as the anonymous mark that this card had its trial."""
    __tablename__ = "trial_card"

    id = db.Column(db.Integer, primary_key=True)
    card_hash = db.Column(db.String(64), nullable=False, unique=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)


class TrialAlert(db.Model):
    """A UTC day on which the admin was emailed about the trials of
    accounts not prepared in advance (utils/trial_alerts): one row per day
    and kind, so each email goes out at most once a day. ``kind``
    "trials": more trials started than the email's number (``trials`` is
    that count). ``kind`` "hold": the waiting list took effect, a new
    account was held for approval (``trials`` is the places taken then).
    Holds counts, nothing of any account.
    """
    __tablename__ = "trial_alert"
    __table_args__ = (
        db.UniqueConstraint("day", "kind", name="uq_trial_alert_day_kind"),
    )

    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.String(10), nullable=False)  # YYYY-MM-DD
    kind = db.Column(db.String(16), nullable=False, default="trials",
                     server_default="trials")
    trials = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)


class LetterDraft(db.Model):
    """First letters (COHORT_V1): the letter screen's work for one X handle
    in one cohort (utils/letter_drafts.py; docs/experiments/
    FIRST-LETTERS.md, "The letter screen"). The preparation steps' states
    (``steps``: ids, times, states and error sentences, never content),
    and the model's draft: its raw output, the parts parsed from it and
    the founder's edits, all three encrypted like the invitation's
    letter. The founder's edits win over a later parse or a newer output
    (``edited``). Deleted with the account (user_purge._USER_TABLES) and
    with its invitation (utils/letter_drafts)."""
    __tablename__ = "letter_draft"
    __table_args__ = (
        db.UniqueConstraint("cohort_id", "x_handle",
                            name="uq_letter_draft_cohort_handle"),
    )

    id = db.Column(db.Integer, primary_key=True)
    cohort_id = db.Column(db.Integer, db.ForeignKey("cohort.id"),
                          nullable=False, index=True)
    # Lowercased, without @; ``handle`` keeps the case the archive (or the
    # founder) spells it with, for the letter's first line.
    x_handle = db.Column(db.String(64), nullable=False)
    handle = db.Column(db.String(64), nullable=True)
    x_id = db.Column(db.String(64), nullable=True)
    # The prepared account the letter is made from (and the invited
    # person's account, once they accept): the cost rows go on it.
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=True, index=True)
    # The generation: "none" | "generating" | "ready" | "failed".
    state = db.Column(db.String(16), nullable=False, default="none")
    # {step: {state, started_at, finished_at, error, note, ids}} for find,
    # load, tweets, profile, intentions; metadata only.
    steps = db.Column(db.JSON, nullable=True)
    # "Run steps 2-6": {"steps": [...], "intentions": bool, "error"}.
    chain = db.Column(db.JSON, nullable=True)
    run_id = db.Column(db.String(32), nullable=True)
    prompt_version = db.Column(db.String(64), nullable=True)
    model_id = db.Column(db.String(64), nullable=True)
    batch_id = db.Column(db.String(255), nullable=True)
    custom_id = db.Column(db.String(64), nullable=True)
    requested_at = db.Column(db.DateTime, nullable=True)
    batch_submitted_at = db.Column(db.DateTime, nullable=True)
    generated_at = db.Column(db.DateTime, nullable=True)
    raw_output = db.Column(db.Text, nullable=True)
    parsed = db.Column(db.Text, nullable=True)
    edited = db.Column(db.Text, nullable=True)
    edited_at = db.Column(db.DateTime, nullable=True)
    # The text of the newest run that did not become the draft (refused,
    # empty, or arrived after the letter was submitted), encrypted; the
    # draft's own raw output stays as it was.
    unused_output = db.Column(db.Text, nullable=True)
    input_tokens = db.Column(db.Integer, nullable=True)
    output_tokens = db.Column(db.Integer, nullable=True)
    # The last run's cost and every run's, in microdollars.
    last_cost_microdollars = db.Column(db.Integer, nullable=True)
    cost_microdollars = db.Column(db.Integer, nullable=False, default=0)
    error = db.Column(db.String(500), nullable=True)
    invitation_id = db.Column(db.Integer,
                              db.ForeignKey("cohort_invitation.id"),
                              nullable=True, index=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=True)
    # The first message of the person's first reflection, drafted on the
    # screen (utils/first_reflection) or written by the founder, encrypted;
    # it goes to the invitation with Submit. When it last changed.
    first_message = db.Column(db.Text, nullable=True)
    first_message_at = db.Column(db.DateTime, nullable=True)

    def _set(self, field, plaintext):
        setattr(self, field, encrypt_content(plaintext) if plaintext else None)

    def _get(self, field):
        value = getattr(self, field)
        return decrypt_content(value) if value else ""

    def set_first_message(self, plaintext):
        self._set("first_message", plaintext)

    def get_first_message(self):
        return self._get("first_message")

    def set_raw_output(self, plaintext):
        self._set("raw_output", plaintext)

    def get_raw_output(self):
        return self._get("raw_output")

    def set_unused_output(self, plaintext):
        self._set("unused_output", plaintext)

    def get_unused_output(self):
        return self._get("unused_output")

    def set_parsed(self, data):
        import json
        self._set("parsed", json.dumps(data) if data is not None else None)

    def get_parsed(self):
        import json
        text = self._get("parsed")
        return json.loads(text) if text else None

    def set_edited(self, data):
        import json
        self._set("edited", json.dumps(data) if data is not None else None)

    def get_edited(self):
        import json
        text = self._get("edited")
        return json.loads(text) if text else None


class Cohort(db.Model):
    """First letters (experiment, COHORT_V1; docs/experiments/
    FIRST-LETTERS.md): a batch of invitations a founder sends in person,
    each a letter at a link. ``about`` is the founder's template for the
    opening of every new invitation's letter (``[handle]`` in it becomes
    the invitation's handle); each invitation keeps its own copy, which he
    edits (CohortInvitation.opening). Plaintext fields are the founder's
    own words and dates; no user content."""
    __tablename__ = "cohort"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    about = db.Column(db.Text, nullable=True)
    # The name the founder signs with on the letter page and in the
    # reflection's prompt; the owner's username when unset (accounts have
    # no display name).
    founder_name = db.Column(db.String(64), nullable=True)
    # Nullable only so that a deleted founder account leaves the row
    # (account_deletion.delete_identity).
    owner_user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                              nullable=True, index=True)
    # Last day (UTC) of the free period, for the invitations accepted
    # before #849 only (they keep it, Peter 2026-12-10); NULL: none.
    free_until = db.Column(db.Date, nullable=True)
    # The free period's length in days for every invitation accepted since
    # #849: it starts per person, when they start it (User.free_period_*,
    # utils/free_period.py). NULL: SUBSCRIPTION_TRIAL_DAYS.
    free_days = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)


class CohortInvitation(db.Model):
    """One person's letter and invitation. States are timestamps
    (utils/cohort.invitation_state). The founder sees these and his own
    letter, never anything the person wrote. The letter's four parts are
    stored encrypted like node content: the opening, the part written for
    the person that anyone with the link reads, the private part only the
    account that accepted the invitation reads, and the question the
    private reflection opens with. The node id carries no foreign key on
    purpose: the person's "Delete all my content" deletes that node, and
    an id that no longer resolves reads as none."""
    __tablename__ = "cohort_invitation"
    id = db.Column(db.Integer, primary_key=True)
    cohort_id = db.Column(db.Integer, db.ForeignKey("cohort.id"),
                          nullable=False, index=True)
    code = db.Column(db.String(64), unique=True, nullable=False)
    # Stored lowercased, without @; NULL for an invitation any signed-in
    # account may accept with its code (local testing only).
    x_handle = db.Column(db.String(64), nullable=True)
    # The X account id the handle resolved to when the invitation was
    # made: compared at claim when known (a handle can change hands).
    x_id = db.Column(db.String(64), nullable=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=True, index=True)
    # The letter's opening, this invitation's own: filled from the
    # cohort's template when the invitation is made, then the founder's to
    # edit. NULL (empty): the page falls back to the cohort's template.
    opening = db.Column(db.Text, nullable=True)
    # The part written for this person, which anyone with the link reads.
    letter = db.Column(db.Text, nullable=True)
    # The private part (the closing included), read only by the account
    # that accepted the invitation (never at the link, never by anyone
    # else; the founder wrote it and sees it in his own admin form).
    letter_private = db.Column(db.Text, nullable=True)
    # The question the private reflection opens with, word for word;
    # NULL: the default (utils/cohort.REFLECTION_DEFAULT). Read only by
    # the model in that person's reflection thread.
    first_question = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    first_opened_at = db.Column(db.DateTime, nullable=True)
    claimed_at = db.Column(db.DateTime, nullable=True)
    declined_at = db.Column(db.DateTime, nullable=True)
    closed_at = db.Column(db.DateTime, nullable=True)
    # The first message of the private reflection (utils/first_reflection):
    # the founder's to read and edit until the invitation is accepted,
    # encrypted like the letter. NULL: none prepared; the message is then
    # written by the person's model when they open the reflection.
    first_message = db.Column(db.Text, nullable=True)
    # The private reflection: a thread of the person's own, never the
    # founder's to read. It is made in the person's account ahead of the
    # press, with the first message as an AI reply under the prompt
    # (reflection_reply_node_id; like reflection_node_id, no foreign key).
    reflection_node_id = db.Column(db.Integer, nullable=True)
    reflection_reply_node_id = db.Column(db.Integer, nullable=True)
    reflection_started_at = db.Column(db.DateTime, nullable=True)
    # The first reflection before the free period starts has a limit
    # (#849, utils/free_period.py): the AI reply that said the prepared
    # question, from which the person's turns count (found by comparing
    # the reply with the question in the person's own requests; no foreign
    # key, an id that no longer resolves reads as none), and when the
    # limit was reached (the reply that closes the reflection was asked
    # for). Ids and times only: the founder's funnel reads the time.
    reflection_question_node_id = db.Column(db.Integer, nullable=True)
    reflection_limit_at = db.Column(db.DateTime, nullable=True)
    # Whether nobody had signed in to the account when the founder added
    # the invitation (utils/prepared_accounts.is_prepared): an account
    # prepared ahead of its owner. At the acceptance, with payments on,
    # such an account still on the "alpha" plan it was made with moves to
    # "free", so the free period applies to it (#849, A.180). NULL: not
    # known (an invitation from before, or one without an account yet).
    account_prepared = db.Column(db.Boolean, nullable=True)
    # The first message that was compared with the question, matched or
    # not (so it is read once), and the nodes whose speech failed and was
    # asked for again before the start (once a node). Ids only.
    reflection_opening_checked_id = db.Column(db.Integer, nullable=True)
    reflection_speech_retried = db.Column(db.JSON, nullable=True)
    # The banner about the prepared profile is done with: the person
    # opened their profile page or dismissed it.
    profile_banner_done_at = db.Column(db.DateTime, nullable=True)
    __table_args__ = (
        db.UniqueConstraint("cohort_id", "x_handle",
                            name="uq_cohort_invitation_cohort_handle"),
    )

    def _set(self, field, plaintext):
        setattr(self, field, encrypt_content(plaintext) if plaintext else None)

    def _get(self, field):
        value = getattr(self, field)
        return decrypt_content(value) if value else ""

    def set_opening(self, plaintext):
        self._set("opening", plaintext)

    def get_opening(self):
        return self._get("opening")

    def set_letter(self, plaintext):
        self._set("letter", plaintext)

    def get_letter(self):
        return self._get("letter")

    def set_letter_private(self, plaintext):
        self._set("letter_private", plaintext)

    def get_letter_private(self):
        return self._get("letter_private")

    def set_first_question(self, plaintext):
        self._set("first_question", plaintext)

    def get_first_question(self):
        return self._get("first_question")

    def set_first_message(self, plaintext):
        self._set("first_message", plaintext)

    def get_first_message(self):
        return self._get("first_message")


class SignupReflection(db.Model):
    """The first question of a person who signed up uninvited (Peter,
    2026-12-11; utils/signup_reflection.py): after they start their free
    period, a thread of their own that opens with the question Loore
    prepares for everyone, made when they answer it, with no model call;
    or their dismissal of it. Ids and times only, no foreign keys to nodes
    (an id that no longer resolves reads as none); nothing anyone wrote."""
    __tablename__ = "signup_reflection"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, unique=True, index=True)
    # The thread's prompt node, and Loore's first message under it, which
    # is the prepared question.
    reflection_node_id = db.Column(db.Integer, nullable=True)
    reflection_question_node_id = db.Column(db.Integer, nullable=True,
                                            index=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    # The person chose not to answer it now: the page is not shown again.
    dismissed_at = db.Column(db.DateTime, nullable=True)


class PrefillOffer(db.Model):
    """What Loore found for a person who signed in with X, before it asks
    them whether to fill their account from their public tweets (A.202,
    backend/utils/prefill_offer.py; docs/PREFILL-BUNDLES.md), and the fill
    from the Community Archive that a Yes starts when there is no bundle,
    or when the account's own writing refuses the bundle.

    The check (``status``): "checking" while it runs, then "bundle" (the
    lab prepared material for the X id: tweets and a profile, perhaps
    intentions; ``bundle_profile`` / ``bundle_intentions``), "tweets" (no
    bundle, but the Community Archive holds tweets of the X id; ``source``
    "export" or "api"), "none", or "failed" (the lookup failed or ran out
    of time; ``error`` a code). It reads only whether material exists: a
    manifest, an exclusion, a row of the archive's export or one page of
    one tweet of its API, of which nothing is kept.

    ``archive_source``, for a bundle: whether the Community Archive holds
    the X id's tweets too ("export" or "api"), does not ("none"), or could
    not be asked (None; also a check made before this column). An account
    with writing of its own gets the tweets alone from there instead of
    the bundle (Peter, 2026-12-15).

    The fill (``fill_status``; case "tweets", and the tweets alone for a
    bundle refused for the account's own writing; a bundle is loaded by
    PrefillBundleLoad): None, "queued", "running", "done", "none" (the
    archive had no own tweets after all), "stopped" (a no, AI usage None,
    the account deactivated or deleted meanwhile) or "failed".
    ``profile_expected``: the tweets reach the first profile build's
    threshold, so the existing Batch seed drafts the profile.

    Ids, codes, counts and times only; nothing anyone wrote."""
    __tablename__ = "prefill_offer"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, unique=True, index=True)
    x_id = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="checking")
    source = db.Column(db.String(16), nullable=True)
    bundle_profile = db.Column(db.Boolean, nullable=False, default=False,
                               server_default=db.text("false"))
    bundle_intentions = db.Column(db.Boolean, nullable=False, default=False,
                                  server_default=db.text("false"))
    error = db.Column(db.String(64), nullable=True)
    archive_source = db.Column(db.String(16), nullable=True)
    checked_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    found_at = db.Column(db.DateTime, nullable=True)
    # A Yes given before the check answered (the Account page's select):
    # the check starts the fill when it finds material.
    fill_when_found = db.Column(db.Boolean, nullable=False, default=False,
                                server_default=db.text("false"))
    fill_status = db.Column(db.String(16), nullable=True)
    fill_error = db.Column(db.String(64), nullable=True)
    fill_started_at = db.Column(db.DateTime, nullable=True)
    fill_finished_at = db.Column(db.DateTime, nullable=True)
    tweets_created = db.Column(db.Integer, nullable=True)
    profile_expected = db.Column(db.Boolean, nullable=False, default=False,
                                 server_default=db.text("false"))


class FirstMessageDraft(db.Model):
    """One request for the first message of an invited person's first
    reflection, asked for by the founder ("Draft it" in Admin -> Cohorts
    and on the letter screen; utils/first_reflection). It runs on the
    invited person's own model, at their account's cost, in the background
    (tasks/first_reflection); the founder's page asks for it until it has
    ended. ``material`` (the letter and the question it was drafted from)
    and ``text`` are encrypted like the letter. A newer request for the
    same account in the same cohort replaces the older ones; the account's
    deletion and "Delete all my content" delete its rows
    (user_purge._USER_TABLES)."""
    __tablename__ = "first_message_draft"
    id = db.Column(db.Integer, primary_key=True)
    cohort_id = db.Column(db.Integer, db.ForeignKey("cohort.id"),
                          nullable=False, index=True)
    # The invited person's account: its model, its profile and intentions,
    # its cost.
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"),
                        nullable=False, index=True)
    # Where it was asked from (no foreign keys: either may be deleted).
    invitation_id = db.Column(db.Integer, nullable=True)
    letter_draft_id = db.Column(db.Integer, nullable=True)
    # "drafting", "done" or "failed".
    state = db.Column(db.String(16), nullable=False, default="drafting")
    model_id = db.Column(db.String(64), nullable=True)
    material = db.Column(db.Text, nullable=True)
    text = db.Column(db.Text, nullable=True)
    error = db.Column(db.String(500), nullable=True)
    cost_microdollars = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)

    def set_material(self, data):
        import json
        self.material = (encrypt_content(json.dumps(data))
                         if data is not None else None)

    def get_material(self):
        import json
        return json.loads(decrypt_content(self.material)) \
            if self.material else None

    def set_text(self, plaintext):
        self.text = encrypt_content(plaintext) if plaintext else None

    def get_text(self):
        return decrypt_content(self.text) if self.text else ""


class PublicPerson(db.Model):
    """One person of the pool introductions choose from (INTRODUCTIONS_V1;
    utils/public_people.py): 4 to 20 facts from their own public posts,
    each with the post it rests on. Public material, so not encrypted. No
    profile and no judgement of character.

    ``facts`` is NULL while there is nothing to use: the person is left
    out for good (``excluded_at``; the row stays so that no later import
    brings them back), or a newer build, or the archive, no longer holds
    enough of their facts."""
    __tablename__ = "public_person"
    __table_args__ = (
        db.UniqueConstraint("source", "account_id",
                            name="uq_public_person_source_account"),
    )

    id = db.Column(db.Integer, primary_key=True)
    # Where the posts are public: "community_archive" (X account ids).
    source = db.Column(db.String(32), nullable=False)
    account_id = db.Column(db.String(64), nullable=False)
    handle = db.Column(db.String(64), nullable=False, default="")
    display_name = db.Column(db.String(128), nullable=True)
    # [{"kind", "text", "tweet_id", "date", "quote"}]
    facts = db.Column(db.JSON(none_as_null=True), nullable=True)
    # The model that read the posts, and when.
    built_by = db.Column(db.String(64), nullable=True)
    built_at = db.Column(db.DateTime, nullable=True)
    excluded_at = db.Column(db.DateTime, nullable=True, index=True)
    # "asked_on_page" (somebody with the link of a page made for them), or
    # the build's reason ("under_18", "asks_to_be_left_alone").
    excluded_why = db.Column(db.String(32), nullable=True)
    # The introduction whose page it was: a plain number, not a foreign
    # key, so that the trace stays when the introduction goes.
    excluded_introduction_id = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)


class DeletedIntention(db.Model):
    """An inferred intention its person deleted on the Intentions page
    (utils/deleted_intentions.py): kept so that Loore does not infer it
    again, and so that the delete can be undone. Undoing deletes the row.

    ``entry`` is encrypted JSON: {"name", "first" (its first sentence),
    "block" (the entry as it stood in the document), "line" (where it
    began), "after" (a digest of the document without it)}."""
    __tablename__ = "deleted_intention"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    entry = db.Column(db.Text, nullable=False)
    # Those of the version it was deleted from (UserArtifact): what may
    # read the version may be told what is gone from it.
    ai_usage = db.Column(db.String(16), nullable=False, default="chat")
    unlicensed_input = db.Column(db.String(16), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)

    def set_entry(self, entry):
        import json
        self.entry = encrypt_content(json.dumps(entry, ensure_ascii=False))

    def get_entry(self):
        import json
        return json.loads(decrypt_content(self.entry))


class IntroductionCard(db.Model):
    """What a person lets others read of them in an introduction, besides
    the intentions they published (utils/introduction_requests.py). They
    write it themselves; nothing is filled in for them. ``card`` is
    encrypted JSON: {"name", "about" (a sentence about themselves),
    "contact" (seen by the other person only once both said yes)}."""
    __tablename__ = "introduction_card"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, unique=True, index=True)
    card = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=True)

    def set_card(self, card):
        import json
        self.card = encrypt_content(json.dumps(card, ensure_ascii=False))

    def get_card(self):
        import json
        return json.loads(decrypt_content(self.card)) if self.card else {}


class IntroductionSearch(db.Model):
    """One search (utils/introduction_jobs.py; tasks/introductions.py):
    counts and times only, which the page shows while it runs. What it
    compares, the published intentions, is read when it starts. The scores
    of the last step are not kept."""
    __tablename__ = "introduction_search"
    __table_args__ = (
        db.Index("ix_introduction_search_user_started", "user_id",
                 "started_at"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False)
    # "queued", "reading", "writing", "choosing", "done" or "failed".
    state = db.Column(db.String(16), nullable=False, default="queued")
    # How many of the user's published intentions it compares.
    intentions = db.Column(db.Integer, nullable=False, default=0)
    people_total = db.Column(db.Integer, nullable=False, default=0)
    people_read = db.Column(db.Integer, nullable=False, default=0)
    written_total = db.Column(db.Integer, nullable=False, default=0)
    written = db.Column(db.Integer, nullable=False, default=0)
    found = db.Column(db.Integer, nullable=False, default=0)
    error = db.Column(db.String(500), nullable=True)
    started_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)
    # The last sign of life of the task; a search without one for too
    # long has lost its worker (introduction_jobs.settle_stale).
    heartbeat_at = db.Column(db.DateTime, nullable=False,
                             default=datetime.utcnow)
    finished_at = db.Column(db.DateTime, nullable=True)


class Introduction(db.Model):
    """One person shown to one user, with what could happen between them
    (utils/introduction_jobs.py). Everything written about the two, the
    contacts, the note, the message, the page and the answer's note are
    encrypted, all under the data key of ``content``.

    The other person is one of two:

    * Somebody with a Loore account (``other_user_id``). They hear of it
      only after the user asked for the introduction (``asked_at``), and
      then see the same row written from their side (``content``'s
      "their_side"; utils/introduction_requests.py). Name, sentence and
      intention of both are read from their accounts each time, never
      copied here.
    * Somebody of the Community Archive who has none
      (``public_person_id``). Loore writes to none of them; the user may.
      Name and handle are read from ``public_person``. The page
      (``page_token``, ``page``) is what they see without an account; both
      are empty while there is none.

    After the person asked to be left out (public_people.exclude) an
    introduction the user wrote to them about stays as an empty row,
    state "left_out", so that the user is not left wondering: every text
    is erased. The one whose page asked keeps its token without a page:
    that link shows the confirmation and nothing else."""
    __tablename__ = "introduction"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # CASCADE: a search that stored its last rows while "Delete all my
    # content" was hiding it never keeps the purge from deleting it.
    search_id = db.Column(
        db.Integer, db.ForeignKey("introduction_search.id",
                                  ondelete="CASCADE"),
        nullable=False, index=True)
    # Exactly one of the two.
    public_person_id = db.Column(
        db.Integer, db.ForeignKey("public_person.id", ondelete="CASCADE"),
        nullable=True, index=True)
    other_user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=True, index=True)
    # The two published intentions the page shows (ShareDraft; all it was
    # written from: "rests_on" in ``content``). Plain numbers, not
    # foreign keys: a piece that is deleted is one nobody can read, which
    # is all that is asked of it.
    own_share_id = db.Column(db.Integer, nullable=False)
    other_share_id = db.Column(db.Integer, nullable=True)
    position = db.Column(db.Integer, nullable=False, default=1)
    # {"title", "why", "together", "you_get", "they_get", "weak"}, JSON,
    # where "{name}" stands for the other person; with an account also
    # "their_side", the same six for them; without one "guess" (what
    # Loore takes their intention to be) and "posts": [{"tweet_id",
    # "text", "date"}]. "rests_on": {"own", "other"}, each a list of
    # [share id, digest]: every published intention a model was given for
    # it (intention_matching.rests_on). NULL only when the person was left
    # out.
    content = db.Column(db.Text, nullable=True)
    # The archive export the posts were last looked up in.
    posts_export_id = db.Column(db.String(64), nullable=True)
    # "new", "asked" (the user asked Loore to introduce them, an account
    # only), "written" (the user wrote to them, the archive only),
    # "set_aside", why, and the user's note on it; or "left_out".
    state = db.Column(db.String(16), nullable=False, default="new")
    reason = db.Column(db.String(16), nullable=True)
    note = db.Column(db.Text, nullable=True)
    state_at = db.Column(db.DateTime, nullable=True)
    # The first message: NULL (none), "drafting", "ready" or "failed", and
    # {"message", "for_them"}, JSON.
    message_state = db.Column(db.String(16), nullable=True)
    message = db.Column(db.Text, nullable=True)
    message_error = db.Column(db.String(500), nullable=True)
    message_started_at = db.Column(db.DateTime, nullable=True)
    # The page: {"sender", "title", "message", "for_them", "posts"}, JSON,
    # as the user approved it, less the posts that are gone since.
    page_token = db.Column(db.String(64), nullable=True, unique=True,
                           index=True)
    page = db.Column(db.Text, nullable=True)
    page_made_at = db.Column(db.DateTime, nullable=True)
    # Asked: when for the first time (it stays when the user takes it back:
    # a pair has one period), and the contact the user gave for them. The
    # other person's answer is ``answer`` below, with the contact they
    # gave. A "no" is never told to the user (introduction_requests.
    # outcome). One without ``answered_at`` is the other person's "Not for
    # me" on their own introduction: they don't know that they were asked.
    asked_at = db.Column(db.DateTime, nullable=True)
    # When the request reached the other person. NULL while it waits: they
    # get one at a time (introduction_requests._hand_over).
    reached_at = db.Column(db.DateTime, nullable=True)
    contact = db.Column(db.Text, nullable=True)
    other_contact = db.Column(db.Text, nullable=True)
    # Where the two met after both said yes: the opening of their thread
    # (utils/thread_of_two), instead of contacts, when both have Circles.
    # A plain number like the two above: a thread that is deleted is one
    # nobody can read, which is all that is asked of it.
    thread_node_id = db.Column(db.Integer, nullable=True)
    # "yes", "no" or "leave_out" (from a page only), and what they wrote
    # with it on a page.
    answer = db.Column(db.String(16), nullable=True)
    answer_note = db.Column(db.Text, nullable=True)
    answered_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False,
                           default=datetime.utcnow)

    person = db.relationship("PublicPerson", lazy="joined")

    def _seal(self, plaintext):
        """Encrypted under this row's key, so that a list of introductions
        costs one key per row, not one per text."""
        if not plaintext:
            return None
        if self.content and is_encrypted(self.content):
            key = dek_of(self.content)
            if key is not None:
                return encrypt_with_dek(plaintext, key)
        return encrypt_content(plaintext)

    def set_json(self, field, data):
        import json
        setattr(self, field, self._seal(
            json.dumps(data, ensure_ascii=False)) if data else None)

    def get_json(self, field):
        import json
        value = getattr(self, field)
        return json.loads(decrypt_content(value)) if value else None

    def set_text(self, field, plaintext):
        setattr(self, field, self._seal(plaintext))

    def get_text(self, field):
        value = getattr(self, field)
        return decrypt_content(value) if value else ""


class FixRequest(db.Model):
    """What a person asked for: one issue they filed from Loore
    (FIX_REQUESTS_V1; docs/FIX-COPIES.md, utils/fix_requests). Written in
    the same commit that notes the issue on the reply that proposed it, so
    the account comes from the act of filing and never from a name.

    ``user_id`` is NULL for an issue filed before this table existed and
    put here by ``flask fix-requests import-old``: the account that filed
    it ties it to itself on its next visit, by its own reply's record
    (utils/fix_requests.tie_old).

    ``issue_number`` is the issue the work happens under. It differs from
    ``filed_issue_number`` when the same thing was asked for before
    (``same-as``): both people then follow one issue."""
    __tablename__ = "fix_request"
    # heard -> building -> ready -> accepted -> released -> live, or
    # declined. "Not yet" leads from ready back to building.
    STATES = ("heard", "building", "ready", "accepted", "released", "live",
              "declined")

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=True, index=True)
    issue_number = db.Column(db.Integer, nullable=False, index=True)
    filed_issue_number = db.Column(db.Integer, nullable=False, unique=True)
    # The issue's title as filed: public on GitHub from that moment.
    title = db.Column(db.Text, nullable=False)
    # The AI reply that proposed the issue. The words the person said are
    # read from the entry above it when they open the page, and never
    # copied here. No foreign key: the entry may be deleted before this.
    node_id = db.Column(db.Integer, nullable=True)
    # 'ios' or 'web': the app it was filed from (NULL when unknown), and
    # from the closing of the issue on the app the fix arrives in.
    platform = db.Column(db.String(8), nullable=True)
    state = db.Column(db.String(16), nullable=False, default="heard",
                      index=True)
    state_at = db.Column(db.DateTime, default=datetime.utcnow,
                         nullable=False)
    # The issue this request follows shows an account's name, whoever's:
    # then no sentence about the trial is written there.
    shows_name = db.Column(db.Boolean, nullable=False, default=False)
    # What happened to the issue on GitHub that doesn't say what becomes of
    # the request: 'duplicate' (closed as one), 'deleted' or 'moved'. The
    # person reads it, `list` shows it, and the next state clears it.
    on_github = db.Column(db.String(12), nullable=True)
    # Why it is not being built, in the builder's words for the person.
    reason = db.Column(db.Text, nullable=True)
    asked_at = db.Column(db.DateTime, default=datetime.utcnow,
                         nullable=False)

    user = db.relationship("User", backref="fix_requests")


class FixVersion(db.Model):
    """One version of a fix, offered to everybody who asked for it
    (``flask fix-requests offer``). The texts are written by the builder
    for the people who asked and hold nothing any of them wrote."""
    __tablename__ = "fix_version"
    id = db.Column(db.Integer, primary_key=True)
    issue_number = db.Column(db.Integer, nullable=False, index=True)
    number = db.Column(db.Integer, nullable=False)
    commit = db.Column(db.String(40), nullable=False)
    # The commit the second review passed. The offer is refused unless it
    # is the same one, and the service of the copies checks it again.
    reviewed_commit = db.Column(db.String(40), nullable=False)
    pull_number = db.Column(db.Integer, nullable=True)
    changed = db.Column(db.Text, nullable=False)
    look_at = db.Column(db.Text, nullable=False)
    # What the copy starts with for this fix ('empty', 'sample', 'own'),
    # chosen beforehand on the page, and one sentence why.
    suggested_seed = db.Column(db.String(8), nullable=False,
                               default="sample")
    suggested_why = db.Column(db.Text, nullable=True)
    # The page the copy opens at, for this fix.
    path = db.Column(db.String(255), nullable=False, default="/")
    # Whether the copy may use the microphone (the frame's permission).
    needs_microphone = db.Column(db.Boolean, nullable=False, default=False)
    # checking (the service builds it; nobody is told yet) -> offered, or
    # failed; withdrawn: the builder took it back.
    state = db.Column(db.String(16), nullable=False, default="checking")
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    offered_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (
        db.UniqueConstraint("issue_number", "number",
                            name="uq_fix_version_issue_number"),
    )


class FixAnswer(db.Model):
    """What a person said about a version: "works" or "not_yet", with
    their words (encrypted). They send it to the people who build Loore,
    who read it with ``flask fix-requests answers``. Nothing of it goes to
    GitHub but one fixed sentence (utils/fix_requests.PUBLIC_SENTENCES)."""
    __tablename__ = "fix_answer"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("fix_request.id", ondelete="CASCADE"),
        nullable=False, index=True)
    version_id = db.Column(
        db.Integer, db.ForeignKey("fix_version.id", ondelete="CASCADE"),
        nullable=False, index=True)
    answer = db.Column(db.String(16), nullable=False)
    content = db.Column(db.Text, nullable=True)
    # The fixed sentence on GitHub: pending, posting (one process writes
    # it now), posted, failed (GitHub refused it), unclear (GitHub didn't
    # say whether it took it), none (not to be written).
    public_state = db.Column(db.String(16), nullable=False,
                             default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)

    request = db.relationship("FixRequest", backref="answers")
    version = db.relationship("FixVersion")

    def set_content(self, plaintext):
        self.content = encrypt_content(plaintext) if plaintext else None

    def get_content(self):
        return decrypt_content(self.content) if self.content else ""


class FixCopy(db.Model):
    """A private copy of Loore a person tries a version in. The copy
    itself is made and removed by the service in deploy/copies; this row
    says whose it is. No content."""
    __tablename__ = "fix_copy"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False, index=True)
    request_id = db.Column(
        db.Integer, db.ForeignKey("fix_request.id", ondelete="CASCADE"),
        nullable=False, index=True)
    version_id = db.Column(
        db.Integer, db.ForeignKey("fix_version.id", ondelete="CASCADE"),
        nullable=False, index=True)
    seed = db.Column(db.String(8), nullable=False)
    # asking: the service hasn't answered yet. Then as it last said:
    # making, ready, failed, erasing, gone.
    state = db.Column(db.String(16), nullable=False, default="making")
    # Its name at the service, never used twice, not even after a copy is
    # gone or this database was made anew: the row's id and four random
    # characters.
    service_id = db.Column(db.String(20), nullable=True, unique=True)
    # What the person's account allowed when it was made: whether a model
    # answers in it, and whose. When the account no longer allows that, the
    # copy is erased and ``erased_because`` says why ("ai_off",
    # "provider"; see fix_requests.settle_copy). The person erased it:
    # "person". The service never said whether it made it: "unmade". Nobody
    # gets into a copy with one of these, erased already or not.
    ai = db.Column(db.Boolean, nullable=False, default=False)
    provider = db.Column(db.String(16), nullable=True)
    erased_because = db.Column(db.String(16), nullable=True)
    # What the copy's door refused the version, by kind: {"none": 1} is one
    # try to send words of an entry marked AI usage None. Numbers only, for
    # the one who builds.
    alarms = db.Column(db.JSON, nullable=True)
    # When the person first went in: they tried the version, and can say so
    # after the copy is gone.
    entered_at = db.Column(db.DateTime, nullable=True)
    until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow,
                           nullable=False)
    ended_at = db.Column(db.DateTime, nullable=True)

    request = db.relationship("FixRequest")
    version = db.relationship("FixVersion")

    __table_args__ = (
        # One copy a person, also when two tabs ask at the same moment.
        db.Index("uq_fix_copy_open", "user_id", unique=True,
                 postgresql_where=db.text("ended_at IS NULL"),
                 sqlite_where=db.text("ended_at IS NULL")),
    )


# The per-user tables whose rows a waiting "Delete all my content" hides
# (UserDataPurgeHidden): every ORM query leaves them out until a restore
# or the purge. Nodes are hidden by deleted_at instead, so a thread keeps
# its placeholders and other people's replies.
HIDDEN_ROW_TABLES = (
    UserProfile, UserRecentContext, UserTodo, UserArtifact, Draft,
    ShareDraft, ExternalItem, UserPrompt, PollResponse, FeedPick,
    ReferenceAction, UserFeedback, IntroductionCard, IntroductionSearch,
    Introduction, DeletedIntention, ShareLook, ShareSuggestion,
    YearReview, OwnHome, OwnHomeProposal, FixRequest, FixAnswer, Errand,
)

from backend.utils.hidden_rows import install as _install_hidden_rows  # noqa: E402

_install_hidden_rows()

from backend.utils.feedback_notice import install as _install_feedback_notice  # noqa: E402

_install_feedback_notice()

# What a recording leaves behind for a piece that comes after its end is
# written when its draft goes, whichever route deletes it (A.247).
from backend.utils.recording_pieces import install as _install_recording_pieces  # noqa: E402

_install_recording_pieces()

# A review account's rows stay private and its AI usage None, whatever a
# route sets (utils/review_account._keep_closed).
from backend.utils.review_account import install as _install_review_account  # noqa: E402

_install_review_account()


class LetterEvent(db.Model):
    """First letters' reading record (experiment, COHORT_V1;
    docs/experiments/FIRST-LETTERS.md, "The reading record";
    utils/letter_tracking): one thing that happened on an invitation's
    letter page or in its private reflection, for the cohort's founder.
    A time, a kind, who the reader was ("signed_out", "invited", "other";
    "founder" only for his Reopen) and a small detail of allow-listed
    fields. Never anything anyone
    wrote or said, never an IP address, a user agent, a user id or a node
    id. Goes with its invitation (ON DELETE CASCADE, and the relationship
    below for the ORM) and with the invited account
    (account_deletion.delete_identity)."""
    __tablename__ = "letter_event"
    id = db.Column(db.Integer, primary_key=True)
    invitation_id = db.Column(
        db.Integer, db.ForeignKey("cohort_invitation.id", ondelete="CASCADE"),
        nullable=False, index=True)
    # NULL for the reflection's signals, which keep no time (only the turn
    # they came before, in ``detail``).
    at = db.Column(db.DateTime, nullable=True)
    kind = db.Column(db.String(32), nullable=False)
    reader = db.Column(db.String(16), nullable=False)
    detail = db.Column(db.JSON, nullable=True)
    invitation = db.relationship(
        "CohortInvitation",
        backref=db.backref("letter_events", cascade="all, delete-orphan"))
