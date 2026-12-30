import os
from datetime import timedelta


def float_from_env(name, default):
    """A float setting that never stops the app at import: a missing,
    empty or non-numeric value falls back to *default* (with a warning)."""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        import logging
        logging.getLogger(__name__).warning(
            "%s=%r is not a number; using %s", name, raw, default)
        return default


def positive_float_from_env(name, default):
    """float_from_env for a setting that must be a finite number above
    zero: zero, a negative value or an infinite one also falls back to
    *default* (with a warning)."""
    value = float_from_env(name, default)
    import math
    if value > 0 and math.isfinite(value):
        return value
    import logging
    logging.getLogger(__name__).warning(
        "%s=%r is not a finite number above zero; using %s",
        name, value, default)
    return default


def stripe_key_from_env(name, sandbox_name, environ=None):
    """A Stripe key (#438): *name*, or in development and testing only
    (FLASK_ENV) the local sandbox key *sandbox_name*. Staging and
    production never fall back to it."""
    environ = os.environ if environ is None else environ
    deploy_env = (environ.get("FLASK_ENV") or "production").lower()
    value = environ.get(name)
    if not value and deploy_env in ("development", "testing"):
        value = environ.get(sandbox_name)
    return value or None


# What SECRET_KEY is when the environment has none. Development and the
# tests may run on it; production and staging do not start on it
# (validate_keys in backend/__init__.py).
PLACEHOLDER_SECRET_KEY = "this-should-be-changed"


def _on_unless_off(name):
    """A setting that is on unless the environment turns it off in so
    many words (false, 0, no, off; any case, spaces ignored). Unset,
    empty or any other value means on, so a typing mistake cannot
    switch a protection off."""
    value = (os.environ.get(name) or "").strip().lower()
    return value not in ("false", "0", "no", "off")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", PLACEHOLDER_SECRET_KEY)
    # Make sure your DATABASE_URL looks something like
    # "postgresql://username:password@localhost/writeorperish"
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "postgresql://localhost/writeorperish")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    # A database error's text leaves out the statement's parameters (what
    # was being saved), and so does SQLAlchemy's statement logging.
    # Postgres's own DETAIL line can still quote the row: see
    # backend/utils/error_privacy.py for how that is kept out of
    # responses, logs and Sentry.
    #
    # pool_pre_ping: a connection kept open is tested before it is used
    # again, and replaced when the database no longer answers on it. A
    # restart of the database closes every open connection; without the
    # test, each web and worker process failed its next request or task
    # once (the first query raised OperationalError) before reconnecting.
    SQLALCHEMY_ENGINE_OPTIONS = {"hide_parameters": True, "pool_pre_ping": True}

    # --- Unwrapped data keys kept in memory (utils/encryption) ---
    # Each process keeps the data keys it has unwrapped with the key
    # service, so that reading a value stored under the same key again
    # needs no second call (~80 ms each). Seconds; zero, a negative value
    # or one that is not a number means the default.
    # DEK_CACHE_IDLE_SECONDS: a key is forgotten this long after it was
    # last used (fetched from the key service, or read from the cache);
    # every use starts the time again. Peter, 2026-12-04: 60 minutes.
    DEK_CACHE_IDLE_SECONDS = positive_float_from_env(
        "DEK_CACHE_IDLE_SECONDS", 3600.0)
    # DEK_CACHE_MAX_AGE_SECONDS: a key is also forgotten this long after it
    # was fetched from the key service, however often it was used in
    # between, so a key read at least once an hour is still fetched again
    # once a day. INTRODUCED: 24 hours.
    DEK_CACHE_MAX_AGE_SECONDS = positive_float_from_env(
        "DEK_CACHE_MAX_AGE_SECONDS", 86400.0)

    # Twitter OAuth configuration
    TWITTER_API_KEY = os.environ.get("TWITTER_API_KEY")
    TWITTER_API_SECRET = os.environ.get("TWITTER_API_SECRET")
    
    # LLM API keys - separated by usage type for privacy
    # CHAT keys: used when content has ai_usage='chat' (responses only, no training)
    # TRAIN keys: used when content has ai_usage='train' (can be used for training)
    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY")
    OPENAI_API_KEY_CHAT = os.environ.get("OPENAI_API_KEY_CHAT")
    OPENAI_API_KEY_TRAIN = os.environ.get("OPENAI_API_KEY_TRAIN")
    OPENAI_API_KEY_BATCH = os.environ.get("OPENAI_API_KEY_BATCH")
    ANTHROPIC_API_KEY_CHAT = os.environ.get("ANTHROPIC_API_KEY_CHAT")
    ANTHROPIC_API_KEY_TRAIN = os.environ.get("ANTHROPIC_API_KEY_TRAIN")
    # Legacy single key — the documented fallback in
    # utils/api_keys.get_api_keys_for_usage was dead without it in Config
    # (local dev sets only the base key and hit "not configured").
    ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")

    # Default model (for backward compatibility and fallback). Must be an
    # active (non-deprecated) SUPPORTED_MODELS key: the app refuses to boot
    # otherwise (validate_default_model). Prod sets LLM_NAME explicitly.
    DEFAULT_LLM_MODEL = os.environ.get("LLM_NAME") or "claude-opus-4.6"

    # Each provider's default chat model (#487). A saved model that is no
    # longer offered for chat (a preference, a thread's model, the model
    # an old page sends; deprecated or since removed) is replaced with a
    # model of its own provider, never another provider's: "A user's
    # model is theirs" (LOORE-ESSENCE). The user's own model of that
    # provider comes first; else the provider's default. The provider
    # of DEFAULT_LLM_MODEL has LLM_NAME as its default, so its setting
    # here applies only while LLM_NAME is another provider's model. Each
    # must be an active chat model of its own provider (checked at boot,
    # validate_default_model).
    # OpenAI's is GPT-6.2 Astra since 2026-11-23 (Peter: "Astra 6.2 should
    # become the new OpenAI chat default"; it was GPT-6 Astra). Moving it
    # rewrites no saved value. GPT-6 Astra itself is retired since
    # 2026-11-24 (its entry's "replaced_by"): an account or a thread on it
    # gets GPT-6.2 Astra. A Voice turn runs on the account's model, as for
    # every account (#784).
    CHAT_MODEL_ANTHROPIC = (os.environ.get("CHAT_MODEL_ANTHROPIC")
                            or "claude-opus-5.5")
    CHAT_MODEL_OPENAI = (os.environ.get("CHAT_MODEL_OPENAI")
                         or "gpt-6.2-astra")

    # The model a read (routes/read.py) runs on when neither the request
    # nor an earlier read reply in the thread names one. Reads run only on
    # models flagged "read" in SUPPORTED_MODELS (#355).
    READ_DEFAULT_MODEL = "gpt-6-luna"

    # --- Glean (#435): the Community Archive read, for every user ---
    # Rollout gate, the PROFILE_USE_BATCH / PROFILE_BATCH_USER_IDS
    # pattern: admins always; everyone when GLEAN_FOR_ALL is on; else the
    # user ids in GLEAN_USER_IDS (comma-separated). Both default off, so
    # Glean ships dark. On top of the gate every user has their own
    # switch in Account settings (User.glean_enabled, utils/glean.py).
    GLEAN_FOR_ALL = os.environ.get(
        "GLEAN_FOR_ALL", "false").lower() in ("1", "true", "yes")
    GLEAN_USER_IDS = {
        int(x) for x in
        os.environ.get("GLEAN_USER_IDS", "").replace(" ", "").split(",")
        if x
    }
    # The read model a glean runs on by default for an account that did
    # not answer "keep to one provider" (an account that did gets
    # GLEAN_MODEL_<PROVIDER>_ONLY below), one setting per provider
    # of the user's chat model (llm_nodes.glean_provider). During Glean's
    # testing both default to GPT-5.6 Luna, also for Anthropic users: it
    # is the best model for Glean so far (Peter, 2026-10-14; Haiku 5.5 is
    # among the models still to be tested). The per-provider settings
    # stay, so each provider can get its own default again without a code
    # change. Each must be an active "read" model, of any provider
    # (checked at boot, validate_default_model). Who may pick which model
    # in the Glean picker: utils/glean.glean_choices (Peter, 2026-12-21:
    # an admin every read model, everyone else Luna or Haiku).
    GLEAN_MODEL_ANTHROPIC = (os.environ.get("GLEAN_MODEL_ANTHROPIC")
                             or "gpt-5.6-luna")
    GLEAN_MODEL_OPENAI = (os.environ.get("GLEAN_MODEL_OPENAI")
                          or "gpt-5.6-luna")
    # The default Glean model of an account that answered the
    # both-providers question with "keep to one" (Peter, 2026-12-21: "We
    # should make Haiku the Glean default model for users who want only
    # Ant"), one per provider it keeps to: Haiku 5.5 for Anthropic,
    # GPT-5.6 Luna for OpenAI. The two are also the choices of everyone
    # who is not an admin, such an account too, labelled "Haiku" and
    # "Luna" (utils/glean.glean_choices; Peter, 2026-12-21: "they should
    # still be able to select Luna - that's their own choice"). An account
    # that never answered, or answered "both", keeps GLEAN_MODEL_ANTHROPIC
    # / GLEAN_MODEL_OPENAI above as its default. Each must be an active
    # "read" model of its own provider (checked at boot,
    # validate_default_model).
    GLEAN_MODEL_ANTHROPIC_ONLY = (
        os.environ.get("GLEAN_MODEL_ANTHROPIC_ONLY") or "claude-haiku-5.5")
    GLEAN_MODEL_OPENAI_ONLY = (
        os.environ.get("GLEAN_MODEL_OPENAI_ONLY") or "gpt-5.6-luna")
    # News glean (experimental): a shared collector stores articles from
    # public RSS / Atom feeds (backend/news_feeds.py) and a "Glean news"
    # reads the last day of them against the user's profile and
    # intentions (utils/news_glean.py). Off by default: off, the beat job
    # fetches nothing, the routes answer 404 and no page shows it. On, it
    # is for admins only unless NEWS_GLEAN_FOR_ALL is on.
    NEWS_GLEAN_V1 = os.environ.get(
        "NEWS_GLEAN_V1", "false").lower() in ("1", "true", "yes")
    # Who gleans News and World risks while NEWS_GLEAN_V1 is on (Peter,
    # 2026-12-16: open to everyone when the Beta opens). Off: admins only,
    # as in the experiment. On: every account inside Glean's rollout gate
    # (GLEAN_FOR_ALL / GLEAN_USER_IDS), with every check a glean already
    # has (AI usage None, the spend ceiling and the subscription rules,
    # the account's Glean switch and its source switches, the Glean model
    # rule). Glean is then on by default for an account without X or
    # Community Archive data too (utils/glean.glean_default_on), with
    # every offered source ticked, People included. World risks has its
    # own switch, separate from News. Both default off, so a merge
    # changes nothing; the owner switches them on.
    NEWS_GLEAN_FOR_ALL = os.environ.get(
        "NEWS_GLEAN_FOR_ALL", "false").lower() in ("1", "true", "yes")
    WORLD_RISKS_FOR_ALL = os.environ.get(
        "WORLD_RISKS_FOR_ALL", "false").lower() in ("1", "true", "yes")
    # A live voice call with Loore (docs/LIVE-CALL.md, #153): the person
    # speaks, Loore answers aloud at a pause and stops when they speak
    # again. Off by default: off, every route under /api/call answers 404
    # and the user payload says nothing of it. On, it is for admins
    # and the user ids in LIVE_CALL_USER_IDS (comma-separated), and for
    # everyone when LIVE_CALL_FOR_ALL is on too (utils/live_call.py).
    LIVE_CALL_V1 = os.environ.get(
        "LIVE_CALL_V1", "false").lower() in ("1", "true", "yes")
    LIVE_CALL_FOR_ALL = os.environ.get(
        "LIVE_CALL_FOR_ALL", "false").lower() in ("1", "true", "yes")
    LIVE_CALL_USER_IDS = {
        int(x) for x in
        os.environ.get("LIVE_CALL_USER_IDS", "").replace(" ", "").split(",")
        if x.isdigit()
    }
    # The effort of a call's replies, on the person's own chat model
    # (Anthropic's output_config.effort, OpenAI's reasoning.effort): "low"
    # unless set; set to an empty value, a call sends none, as every other
    # reply.
    LIVE_CALL_EFFORT = os.environ.get("LIVE_CALL_EFFORT", "low").strip()
    # Whether Loore's closing words after Stop are read aloud
    # (utils/live_call_closing). The apps ask with every Stop (``aloud``).
    LIVE_CALL_END_ALOUD = os.environ.get(
        "LIVE_CALL_END_ALOUD", "true").lower() in ("1", "true", "yes")
    # The model that writes down the speech of a call while it is spoken
    # (OpenAI's realtime transcription; the browser connects with a
    # short-lived secret). It must have a price in AUDIO_PRICING.
    LIVE_CALL_TRANSCRIBE_MODEL = (
        os.environ.get("LIVE_CALL_TRANSCRIBE_MODEL")
        or "gpt-live-transcribe")
    # How a news glean reads (utils/news_glean.py): 2 (default) = a broad
    # first pass over the day's titles and descriptions, then a strict
    # second pass over the shortlist with each article's text; 1 = the one
    # strict pass over titles and descriptions. Kept selectable so the two
    # can be compared; any other value reads as 2.
    NEWS_GLEAN_STEPS = (
        1 if (os.environ.get("NEWS_GLEAN_STEPS") or "").strip() == "1" else 2)
    # The two-step read's first step: "score" (default; every article of
    # the day scored 1-10 in batches of NEWS_SCORE_BATCH, the best kept)
    # or "shortlist" (one call that answers with the numbers to keep).
    NEWS_GLEAN_STEP1 = (
        "shortlist" if (os.environ.get("NEWS_GLEAN_STEP1") or "").strip()
        == "shortlist" else "score")
    NEWS_SCORE_BATCH = max(1, int(float_from_env("NEWS_SCORE_BATCH", 25)))
    # A scoring call's output cap per article of its batch (plus a margin):
    # a reason that runs on cannot use the model's whole output allowance.
    NEWS_SCORE_TOKENS_PER_ARTICLE = max(
        20, int(float_from_env("NEWS_SCORE_TOKENS_PER_ARTICLE", 80)))
    # Room in a scoring call's cap for a model that thinks or reasons
    # before it answers (at its lowest effort, the model entry's
    # "lowest_effort"): thinking counts against the same cap.
    NEWS_SCORE_THINKING_TOKENS = max(
        0, int(float_from_env("NEWS_SCORE_THINKING_TOKENS", 4000)))
    # The World risks glean (NEWS_GLEAN_V1): the Sentinel monitor's site,
    # whose daily digest is fetched with the sign-in an admin stores with
    # `flask news-sentinel-login` (utils/sentinel.py). https only.
    SENTINEL_SITE = (os.environ.get("SENTINEL_SITE")
                     or "https://monitor.sentinel-team.org").rstrip("/")

    # --- Introductions (docs/INTRODUCTIONS.md) ---
    # The intention market's first side: at most three people from the
    # Community Archive whose life meets the user's (utils/
    # introductions.py). Dark, default off. Off: every /api/introductions
    # route answers 404, no task does anything and no payload names it.
    # On, it is for admins, for the user ids in INTRODUCTIONS_USER_IDS
    # (comma-separated) and, with INTRODUCTIONS_FOR_ALL, for everyone.
    INTRODUCTIONS_V1 = os.environ.get(
        "INTRODUCTIONS_V1", "false").lower() in ("1", "true", "yes")
    INTRODUCTIONS_FOR_ALL = os.environ.get(
        "INTRODUCTIONS_FOR_ALL", "false").lower() in ("1", "true", "yes")
    INTRODUCTIONS_USER_IDS = {
        int(x) for x in
        os.environ.get("INTRODUCTIONS_USER_IDS", "").replace(
            " ", "").split(",")
        if x.isdigit()
    }
    # Days from one finished search to the next (none for admins; 0: no
    # wait for anyone).
    INTRODUCTIONS_DAYS_BETWEEN = max(
        0.0, float_from_env("INTRODUCTIONS_DAYS_BETWEEN", 7.0))

    # --- API spend monitoring (issue #85) ---
    # Monthly Anthropic spend cap in USD. 0 (default) disables the check.
    ANTHROPIC_SPEND_LIMIT_USD = float(
        os.environ.get("ANTHROPIC_SPEND_LIMIT_USD", "0") or "0"
    )
    # Comma-separated fractions of the limit at which to alert.
    SPEND_ALERT_THRESHOLDS = os.environ.get(
        "SPEND_ALERT_THRESHOLDS", "0.5,0.8,0.95"
    )
    # Recipient for spend alerts (admin inbox also used for signup notices).
    SPEND_ALERT_EMAIL = os.environ.get("SPEND_ALERT_EMAIL", "signup@loore.org")

    # Model calls that fail for an account reason (spend limit, billing,
    # API key, unknown model; #369, #360) email SPEND_ALERT_EMAIL once per
    # cause per this many seconds (backend/utils/provider_alerts.py).
    # Default 6 h: a cause that stays broken is re-sent at most 4x a day.
    PROVIDER_ACCOUNT_ALERT_THROTTLE_SECONDS = int(
        os.environ.get("PROVIDER_ACCOUNT_ALERT_THROTTLE_SECONDS", "21600")
        or "21600"
    )

    # Disk-full alert (backend/utils/disk_alert.py): an hourly beat task
    # emails SPEND_ALERT_EMAIL when the filesystem holding the audio
    # storage root is at DISK_ALERT_PERCENT or more used (at most once per
    # 24 h; again at 95 %). Ships dark: set DISK_ALERT_ENABLED=true in prod.
    DISK_ALERT_ENABLED = os.environ.get(
        "DISK_ALERT_ENABLED", "false").lower() in ("1", "true", "yes")
    DISK_ALERT_PERCENT = float_from_env("DISK_ALERT_PERCENT", 90.0)

    # The daily check of the server's locked Python packages and the web
    # app's locked packages against the OSV advisory database
    # (backend/utils/dependency_check.py): emails
    # SPEND_ALERT_EMAIL when the findings change, and once a week while
    # any remain. On by default, but it works only on the production
    # deployment (FRONTEND_URL), so local development, the tests and
    # staging make no outside request. DEPENDENCY_CHECK_ENABLED=false
    # turns it off. (`or "true"`: compose passes an unset variable as an
    # empty string.)
    DEPENDENCY_CHECK_ENABLED = (
        os.environ.get("DEPENDENCY_CHECK_ENABLED") or "true"
    ).lower() in ("1", "true", "yes")

    # Pre-filled accounts nobody claimed (#685, backend/utils/
    # unclaimed_accounts.py). Decided by Peter (2026-11-13: "90 days makes
    # sense to remove it from prod Loore"): an account Loore opened and
    # pre-filled from a person's public posts, that nobody has signed in
    # to, is deleted with everything in it this many days after it was
    # opened. The privacy page states the same number.
    UNCLAIMED_ACCOUNT_DAYS = int(float_from_env("UNCLAIMED_ACCOUNT_DAYS", 90))
    # Off (the default), the nightly job is a dry run: it only reports what
    # it would delete (the admin's Users tab, `flask unclaimed-accounts`,
    # the worker log). The owner turns deletion on after reading the
    # first dry run.
    UNCLAIMED_ACCOUNT_DELETION_ENABLED = os.environ.get(
        "UNCLAIMED_ACCOUNT_DELETION_ENABLED", "false").lower() in (
        "1", "true", "yes")

    # Per-user monthly spend hard cap in USD, summed across ALL providers
    # (issue #85 follow-up; free-alpha guardrail). 0 (default) disables the
    # cap. When a user's month-to-date spend reaches this, they are
    # hard-blocked from new cost-incurring actions until the month rolls
    # over, and an alert goes to SPEND_ALERT_EMAIL. Ships dark; set in prod.
    PER_USER_MONTHLY_LIMIT_USD = float(
        os.environ.get("PER_USER_MONTHLY_LIMIT_USD", "0") or "0"
    )

    # --- Payments (#438): Stripe subscriptions, Managed Payments ---
    # The one switch. Off (default): no billing route answers, no
    # subscription text or control shows, and AI replies are not gated by
    # plan, exactly as before. On: new accounts start on the "free" plan
    # and get AI replies, Voice mode and profile updates from a trialing
    # or active subscription (backend/utils/subscriptions.py). Accounts
    # whose plan was set by hand (alpha, pro) are not affected by it.
    PAYMENTS_ENABLED = os.environ.get(
        "PAYMENTS_ENABLED", "false").lower() in ("1", "true", "yes")
    # The Beta's access rules before the payment provider is live (Peter,
    # 2026-12-14: "The free period dialog and the 14 day counter must work
    # for Beta independent of Stripe"). Two questions are asked apart
    # (backend/utils/subscriptions.py): "do the Beta's access rules
    # apply?" (beta_rules_apply: this switch with COHORT_V1, or
    # PAYMENTS_ENABLED) and "can a payment be taken now?"
    # (payments_enabled: PAYMENTS_ENABLED alone, in production only with a
    # live key). On with payments off: new accounts start on "free", the
    # invitation, the start dialog, the 14 days from Start, the period's
    # usage ceiling, the first reflection's limits and the waiting list
    # work as with payments on, and nothing offers a way to pay. A period
    # that ends while no payment can be taken keeps the account open
    # (utils/free_period.kept_open); the day payments go on, such a period
    # runs SWITCH_GRACE_DAYS more. Off by default; nothing changes while
    # both are off. Without COHORT_V1 it does nothing (there are no free
    # periods then), and the app logs a warning at start.
    FREE_PERIODS_ENABLED = os.environ.get(
        "FREE_PERIODS_ENABLED", "false").lower() in ("1", "true", "yes")
    # Where this runs: FLASK_ENV ("development", "testing", "staging"; any
    # other value or none at all counts as production).
    DEPLOY_ENV = (os.environ.get("FLASK_ENV") or "production").lower()
    # Stripe keys. The sandbox names are a fallback in development and
    # testing only; staging and production set the STRIPE_* names. In
    # production a test-mode key keeps payments off (create_app). The
    # publishable key is read for completeness: Stripe-hosted Checkout
    # needs no Stripe.js.
    STRIPE_SECRET_KEY = stripe_key_from_env(
        "STRIPE_SECRET_KEY", "STRIPE_SANDBOX_PRIVKEY")
    STRIPE_PUBLISHABLE_KEY = stripe_key_from_env(
        "STRIPE_PUBLISHABLE_KEY", "STRIPE_SANDBOX_PUBKEY")
    # Signing secret of the webhook endpoint (/api/webhooks/stripe). Unset:
    # the endpoint answers 404 while the switch is off, 503 while it is on.
    STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET") or None
    # The monthly prices, in cents of SUBSCRIPTION_CURRENCY. Set 2026-11-12,
    # when Standard was about 30 USD, Supporter an anchor and the discounted
    # level opened by a code; changed 2026-12-16 (Peter: "I'm deciding for
    # now: Standard, 30 dollars a month; Supporter, 60 dollars a month;
    # Reduced, 15 dollars a month; prices are without tax, that would come
    # on top."). `flask stripe-sync-catalog` writes them to Stripe; a
    # changed amount makes a new price there, and subscriptions already
    # running keep theirs.
    SUBSCRIPTION_PRICE_CENTS_STANDARD = int(
        os.environ.get("SUBSCRIPTION_PRICE_CENTS_STANDARD") or "3000")
    SUBSCRIPTION_PRICE_CENTS_SUPPORTER = int(
        os.environ.get("SUBSCRIPTION_PRICE_CENTS_SUPPORTER") or "6000")
    SUBSCRIPTION_PRICE_CENTS_DISCOUNTED = int(
        os.environ.get("SUBSCRIPTION_PRICE_CENTS_DISCOUNTED") or "1500")
    SUBSCRIPTION_CURRENCY = (
        os.environ.get("SUBSCRIPTION_CURRENCY") or "usd").lower()
    # "exclusive" (Peter, 2026-11-12: "tax should be on top of our
    # pricing"): the VAT or sales tax Stripe collects as merchant of record
    # is added at checkout. "inclusive" would put it inside the amounts.
    # Stripe cannot change a price's tax behaviour later; the sync makes a
    # new price instead.
    SUBSCRIPTION_TAX_BEHAVIOR = (
        os.environ.get("SUBSCRIPTION_TAX_BEHAVIOR") or "exclusive").lower()
    # Managed Payments sells only products with an eligible tax code:
    # AI as a Service, cloud based, personal use.
    STRIPE_PRODUCT_TAX_CODE = (
        os.environ.get("STRIPE_PRODUCT_TAX_CODE") or "txcd_10105001")
    # The free period's length in days (Peter, 2026-11-12: two weeks): an
    # invited person's when the cohort names none, and the period of a
    # person without a letter (utils/free_period.default_days). No longer
    # a card trial: no checkout carries trial days (Peter, 2026-12-14: "we
    # decided against card before the free period").
    SUBSCRIPTION_TRIAL_DAYS = int(
        os.environ.get("SUBSCRIPTION_TRIAL_DAYS") or "14")
    # Monthly model-cost ceiling of a subscribed account, in USD (Peter,
    # 2026-11-12): the per-user spend cap for an account whose access
    # comes from its subscription. An admin's per-user limit still wins;
    # accounts set by hand keep PER_USER_MONTHLY_LIMIT_USD. It is counted
    # over the subscription's paid period, not the calendar month
    # (utils/spend.ceiling_period_start); an admin's limit and
    # PER_USER_MONTHLY_LIMIT_USD are counted over the calendar month.
    # 2026-12-16 (Peter, on "I recommend setting Supporter's ceiling to
    # 50": "yes"): Supporter has the same ceiling as Standard, "same
    # functionality and limits".
    SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD = float_from_env(
        "SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD", 50.0)
    SUBSCRIPTION_SPEND_LIMIT_USD_SUPPORTER = float_from_env(
        "SUBSCRIPTION_SPEND_LIMIT_USD_SUPPORTER", 50.0)
    SUBSCRIPTION_SPEND_LIMIT_USD_DISCOUNTED = float_from_env(
        "SUBSCRIPTION_SPEND_LIMIT_USD_DISCOUNTED", 50.0)
    # Model cost a free period may use in all (an invited person's, and the
    # one without a letter unless SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD is
    # set), and a subscription still in a card trial started before
    # 2026-12-14, whatever the level: nothing has been paid yet. Counted
    # from the period's or trial's start, not per month. From
    # the first successful payment the level's ceiling applies, and the
    # first paid period counts from the trial's start, trial usage
    # included. 0: no separate trial ceiling. Peter, 2026-11-12: "let's go
    # with $30 for the free trial period, and if the user pays, extend
    # this to the subscription's cap" — a starting value, to be checked
    # with the prices before the switch is turned on.
    SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD = float_from_env(
        "SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD", 30.0)
    # Trials of accounts that were not prepared in advance, per 24 hours
    # (backend/utils/trial_alerts.py; Peter, 2026-11-23: "One -> email me.
    # A higher one -> hard stop, put them on a waiting list as it was in
    # Alpha"). HEURISTICS, both: 10 for the email is Peter's number
    # (2026-11-23); 20 for the waiting list was proposed to him with it.
    # More than the first: one email to the admin a day, nothing stopped.
    # From the second: a new such account waits for the admin's approval
    # instead of going on to the trial. 0 turns a level off. Only while
    # the Beta's rules apply (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED).
    OUTSIDE_TRIALS_EMAIL_PER_DAY = int(
        float_from_env("OUTSIDE_TRIALS_EMAIL_PER_DAY", 10))
    OUTSIDE_TRIALS_HOLD_PER_DAY = int(
        float_from_env("OUTSIDE_TRIALS_HOLD_PER_DAY", 20))
    # Wrong discount codes one account may try per hour before the code
    # field answers "try again later". 10: a typo or two is never
    # refused, guessing an 8-character code is out of reach.
    DISCOUNT_CODE_ATTEMPTS_PER_HOUR = int(
        os.environ.get("DISCOUNT_CODE_ATTEMPTS_PER_HOUR") or "10")
    # Limits on starting a checkout and on the return page's sync, per
    # account per hour (#697; utils/billing_limits). Each reaches Stripe.
    # INTRODUCED HEURISTIC: a person opens Checkout, goes back, picks the
    # other level, a few times in an hour: 10 starts leave room for that
    # (going back to the same level reuses the open session); the return
    # page syncs once per completed checkout, so 20 is generous.
    CHECKOUT_STARTS_PER_HOUR = int(
        os.environ.get("CHECKOUT_STARTS_PER_HOUR") or "10")
    BILLING_SYNCS_PER_HOUR = int(
        os.environ.get("BILLING_SYNCS_PER_HOUR") or "20")
    # INTRODUCED HEURISTIC: Stripe's billing page (the portal) opened per
    # account per hour; each press makes a session there. A person
    # changing a card or cancelling opens it a few times.
    BILLING_PORTALS_PER_HOUR = int(
        os.environ.get("BILLING_PORTALS_PER_HOUR") or "20")
    # One trial per card (#697, utils/trial_cards): the key of the card
    # fingerprint's hash. Unset: SECRET_KEY. Changing it (or SECRET_KEY
    # while it is unset) forgets every card that had a trial.
    TRIAL_CARD_HASH_KEY = os.environ.get("TRIAL_CARD_HASH_KEY") or None
    # Where the Subscribe view tells a user to ask for the lower price.
    SUBSCRIPTION_CONTACT_EMAIL = (
        os.environ.get("SUBSCRIPTION_CONTACT_EMAIL") or "info@loore.org")
    # The alpha free month (Peter, 2026-11-12: alpha testers are "free for
    # one month after the opening, then the discounted price"; "The number
    # of months may still change"). Days, counted from the start date given
    # to `flask alpha-free-month --apply --start` (the Beta release date).
    ALPHA_FREE_MONTH_DAYS = int(
        os.environ.get("ALPHA_FREE_MONTH_DAYS") or "30")
    # Referrals (#439): one personal invite a month per account; on the
    # friend's first payment both get a free week as Stripe customer
    # credit. On only while PAYMENTS_ENABLED is on; this switch turns
    # invites and new referrals off by itself (a free week already earned
    # is still given).
    REFERRALS_ENABLED = os.environ.get(
        "REFERRALS_ENABLED", "true").lower() in ("1", "true", "yes")
    # The free week's worth, as a share of the Standard level's monthly
    # price before tax (SUBSCRIPTION_PRICE_CENTS_STANDARD), so a price
    # change carries over. Peter, 2026-11-13: "the credit from referrals
    # should be one week, or 1/4th of the standard subscription. If the
    # inviter or the invitee have higher level of subscription, that
    # shouldn't change the amount they are credited". 0.25 of 30.00 USD is
    # 7.50 USD for each side; 7 days of 30 would be 7/30 (7.00 USD).
    REFERRAL_CREDIT_FRACTION = float_from_env(
        "REFERRAL_CREDIT_FRACTION", 0.25)
    # Days an invite stays usable once made (Peter, 2026-11-13: one
    # personal invite a month, "no keeping of invites"). An unused one then
    # expires and the address or handle in it is deleted.
    INVITE_EXPIRY_DAYS = int(os.environ.get("INVITE_EXPIRY_DAYS") or "30")

    # Long threads (#648; Peter, 2026-11-12): every AI reply sends the
    # whole thread above it. A reply whose prompt would be over
    # THREAD_PROMPT_TOKEN_LIMIT tokens is refused before any model call,
    # and from THREAD_PROMPT_NOTICE_FRACTION of it the reply form says the
    # thread is getting long (backend/utils/thread_size.py). 250k sits
    # below the 272k tier at which some models reprice the whole request
    # and above last month's 99th percentile (234k). 0 turns the limit
    # (and the notice) off.
    THREAD_PROMPT_TOKEN_LIMIT = int(
        float_from_env("THREAD_PROMPT_TOKEN_LIMIT", 250_000))
    THREAD_PROMPT_NOTICE_FRACTION = float_from_env(
        "THREAD_PROMPT_NOTICE_FRACTION", 0.9)

    # --- Profile-generation batch processing (issue #173, Part A) ---
    # A user takes the Batch API path if the global switch is on OR their id
    # is in the canary allowlist. Both default off → batch ships dark.
    PROFILE_USE_BATCH = os.environ.get(
        "PROFILE_USE_BATCH", "false").lower() in ("1", "true", "yes")
    PROFILE_BATCH_USER_IDS = {
        int(x) for x in
        os.environ.get("PROFILE_BATCH_USER_IDS", "").replace(" ", "").split(",")
        if x
    }
    # Kill-switch: pause ALL background profile/recent-context generation — the
    # sync check (check_pending_profile_updates), the batch seeder
    # (seed_profile_batches), and the recent-context check — while leaving the
    # batch poller (poll_profile_batches) running. So an in-flight batch can
    # finish on its own, but no NEW generation starts for anyone. Lets you
    # hand-seed one user and canary them in isolation (issue #173).
    PROFILE_UPDATES_PAUSED = os.environ.get(
        "PROFILE_UPDATES_PAUSED", "false").lower() in ("1", "true", "yes")

    # --- Independent profile versions for large builds (#545) ---
    # A build whose remainder plans into two or more chunks on the user's
    # chat model reads each window on its own (generation prompt plus the
    # events paragraph), all windows in one Batch submission, and a merge
    # model integrates the versions (backend/tasks/profile_windows.py,
    # docs/design/profile-batch-processing.md). Off: every build takes
    # the chained path, as before.
    PROFILE_INDEPENDENT_VERSIONS = (
        os.environ.get("PROFILE_INDEPENDENT_VERSIONS") or "true"
    ).lower() in ("1", "true", "yes")
    # The version and merge models, one pair per provider of the user's
    # chat model. Each must be an active model of THAT provider (checked
    # at boot, validate_default_model): a user's writing never reaches
    # another provider's model.
    PROFILE_VERSION_MODEL_ANTHROPIC = (
        os.environ.get("PROFILE_VERSION_MODEL_ANTHROPIC") or "claude-haiku-5.5")
    PROFILE_VERSION_MODEL_OPENAI = (
        os.environ.get("PROFILE_VERSION_MODEL_OPENAI") or "gpt-6-luna")
    PROFILE_MERGE_MODEL_ANTHROPIC = (
        os.environ.get("PROFILE_MERGE_MODEL_ANTHROPIC") or "claude-opus-5.5")
    PROFILE_MERGE_MODEL_OPENAI = (
        os.environ.get("PROFILE_MERGE_MODEL_OPENAI") or "gpt-6.1-sol")
    # The pair for a build whose writing may reach either provider: every
    # entry is public (a pre-fill from the Community Archive or the X API,
    # the lab), or the user agreed to both providers
    # (User.profile_both_providers). Peter, 2026-11-05: "luna for versions,
    # opus 5.5 for merges is preferred". Checked at boot as active models.
    PROFILE_VERSION_MODEL_CROSS_PROVIDER = (
        os.environ.get("PROFILE_VERSION_MODEL_CROSS_PROVIDER")
        or "gpt-6-luna")
    PROFILE_MERGE_MODEL_CROSS_PROVIDER = (
        os.environ.get("PROFILE_MERGE_MODEL_CROSS_PROVIDER")
        or "claude-opus-5.5")
    # A from-scratch build that fits ONE chunk on the user's chat model,
    # per provider of that chat model (Peter, 2026-11-03): on, it is read
    # as a window version with the events paragraph and then rewritten as
    # the profile with the single-version prompt
    # (profile_single_integration.txt), two Batch rounds; off, it is one
    # call on the chat model with the plain generation prompt, as before.
    # Both on (Peter, 2026-11-03: "yes, we should do the same for Ant").
    # The switch decides the path only; the models come from the rules of
    # 2026-11-05 (profile_windows.pass_models): the user's chat model for
    # both steps, or, when every entry is public or the user agreed to
    # both providers, the cross-provider pair above. Updates of a chained
    # profile are not affected.
    PROFILE_ONE_CHUNK_WINDOW_OPENAI = (
        os.environ.get("PROFILE_ONE_CHUNK_WINDOW_OPENAI") or "true"
    ).lower() in ("1", "true", "yes")
    PROFILE_ONE_CHUNK_WINDOW_ANTHROPIC = (
        os.environ.get("PROFILE_ONE_CHUNK_WINDOW_ANTHROPIC") or "true"
    ).lower() in ("1", "true", "yes")
    # Reasoning effort sent with an OpenAI merge request (a Responses
    # batch request's "reasoning.effort"). One of PROFILE_REASONING_EFFORTS
    # (checked at boot). "high" (2026-10-22): on identical input Sol kept
    # 27 of 41 core facts at high effort against 25 at its default.
    PROFILE_MERGE_REASONING_EFFORT_OPENAI = (
        os.environ.get("PROFILE_MERGE_REASONING_EFFORT_OPENAI")
        or "high").lower()
    # "flat" (default): one merge over every window while it fits the
    # merge model's input cap, else fixed groups of
    # PROFILE_MERGE_GROUP_SIZE, then the groups; "grouped": always the
    # groups above PROFILE_MERGE_GROUP_SIZE windows. Flat on 2026-10-22's
    # 149-version test: fewer errors, every template sub-heading kept.
    PROFILE_MERGE_STRUCTURE = (
        os.environ.get("PROFILE_MERGE_STRUCTURE") or "flat").lower()
    PROFILE_MERGE_GROUP_SIZE = int(
        os.environ.get("PROFILE_MERGE_GROUP_SIZE") or "30")
    # Submissions of one window before it is given up: a refused, cut-off
    # or invalid output is retried once unchanged, then skipped; a
    # provider failure (no result) is retried until the third, then the
    # window waits a day (refusal_backoff.UNBILLED_STOP_EXPIRY).
    PROFILE_VERSION_CONTENT_ATTEMPTS = int(
        os.environ.get("PROFILE_VERSION_CONTENT_ATTEMPTS") or "2")
    PROFILE_VERSION_PROVIDER_ATTEMPTS = int(
        os.environ.get("PROFILE_VERSION_PROVIDER_ATTEMPTS") or "3")
    # One submission's request bytes before it is split into another
    # batch (OpenAI's input file limit is 200 MB, Anthropic's 256 MB).
    # This many prompt bytes are held in the worker before each submit,
    # so it bounds the build's memory too: 15 MB (100 MB before
    # 2026-11-07, when a multi-million-unit build ran the server out of
    # memory). Same default as profile_windows.DEFAULT_BATCH_MAX_BYTES.
    # The hourly seeder (profile_batch._seed_profile_batches) and the
    # poller (_poll_profile_batches) send their pass's requests in slices
    # of this size too (profile_batch._RequestSlices).
    PROFILE_BATCH_MAX_BYTES = int(
        os.environ.get("PROFILE_BATCH_MAX_BYTES") or "15000000")
    # Rendering time one advance task spends before it submits what it
    # has and hands the rest to a new task (under the 3300 s soft limit).
    # 600 s (2400 before 2026-11-07); profile_windows.DEFAULT_RENDER_SECONDS.
    PROFILE_WINDOW_RENDER_SECONDS = int(
        os.environ.get("PROFILE_WINDOW_RENDER_SECONDS") or "600")

    # --- Saved References Digest (backend/tasks/external_digest.py) ---
    # The digest's model (Peter, 2026-11-24: "pls make Sol 6.2 default for
    # digests for users who either use OAI models or who allowed to use
    # both providers. For anthropic only users use Sonnet 5.5"; Haiku 5.5
    # and Luna are not used for it). DIGEST_MODEL_OPENAI for an account
    # whose own model (llm_nodes.default_model_for) is OpenAI's, and for
    # one that answered "both providers" (User.profile_both_providers);
    # DIGEST_MODEL_ANTHROPIC for an account on an Anthropic model that
    # answered "one provider" or never answered. Each must be an active
    # model of THAT provider (checked at boot, validate_digest_settings).
    # On a failure the digest never falls back to another provider or
    # model. Before 2026-11-24 the digest ran on the account's own chat
    # model.
    DIGEST_MODEL_ANTHROPIC = (
        os.environ.get("DIGEST_MODEL_ANTHROPIC") or "claude-sonnet-5.5")
    DIGEST_MODEL_OPENAI = (
        os.environ.get("DIGEST_MODEL_OPENAI") or "gpt-6.2-sol")
    # Heuristic: the most one digest request may hold, in o200k tokens
    # (OpenAI's tokenizer, counted on this machine), the whole request:
    # instructions, corpus header, message framing and the listed lines.
    # The saved list is listed newest-saved first until the next line
    # would pass it; the rest is left out and counted in the header.
    # Peter, 2026-11-24: "The cap should be based on OAI's price hike. Use
    # the same for Sonnet 5.5, even though there is no hike": GPT-6.2 Sol
    # bills the whole request at 2x input and 1.5x output above 272,000
    # input tokens, and the same list goes to Sonnet 5.5 (flat pricing,
    # a 1M window, 3.9 times the cap; on the owner's list Claude's
    # tokenizer made 1.44 tokens per o200k token). 258,400 = 272,000 less
    # a 5 % margin (the planner's CAP_MARGIN, utils/chunk_plan): the
    # tokens Sol bills can differ from tiktoken's count. Counted in
    # tokens, not characters: text dense in tokens crosses the step far
    # sooner (o200k tokens per 4 characters, synthetic lists, 2026-11-24:
    # English 0.93 to 1.17, Czech 1.43, Korean 1.98, Japanese 3.10).
    # Before 2026-11-24: 300,000 characters and 1,500 items.
    DIGEST_MAX_PROMPT_TOKENS = int(
        os.environ.get("DIGEST_MAX_PROMPT_TOKENS") or "258400")

    # --- Agentic semantic search (#155/#208/#329) ---
    # Manual Cmd+K semantic search is always on. Own-archive semantic_search
    # as a within-turn LLM tool (and the read_full / {quote:ID} pull it
    # drives) is on for EVERY user (#329); only the saved-references half
    # of that search is per-user (User.external_content_enabled — the
    # Account "External references" toggle; a new account starts with it
    # on while EXTERNAL_REFERENCES_DEFAULT_ON, below, is on). This env var is
    # the emergency KILL SWITCH only: set SEMANTIC_SEARCH_AGENTIC=false and
    # restart (it is read at boot) to drop both search tools and the
    # archive-search guidance for everyone. The #192 render-cache key
    # carries it, so already-cached system renders do not keep the
    # guidance for the rest of their TTL.
    SEMANTIC_SEARCH_AGENTIC = os.environ.get(
        "SEMANTIC_SEARCH_AGENTIC", "true").lower() in ("1", "true", "yes")

    # Every new account starts with "External references" on (Peter,
    # 2026-12-11: "I want everyone to be able to save references and make
    # them searchable"). Read where an account is made
    # (utils/new_accounts.person_account): sign-up by email or X, with an
    # invitation or without, and the accounts prepared ahead of their
    # owner (whitelist, pre-fill bundle, scripts/load_user.py). Off (the
    # default): a new account starts with it off, as before. It goes on
    # with the Beta's legal pages; the accounts that exist then are
    # switched on once with `flask external-references-on`. The switch
    # stays on the Account page, and off keeps its meaning.
    EXTERNAL_REFERENCES_DEFAULT_ON = os.environ.get(
        "EXTERNAL_REFERENCES_DEFAULT_ON", "false").lower() in (
        "1", "true", "yes")

    # The Chrome clipper's page in the Chrome Web Store (Peter,
    # 2026-12-14). Empty (the default): the References page's clipper card
    # says "The clipper is not in the Chrome Web Store yet." Set: the card
    # links "Install the clipper from the Chrome Web Store" to it. Sent to
    # the web in GET /api/dashboard (clipper_web_store_url). https only,
    # checked at boot (validate_clipper_settings).
    CLIPPER_WEB_STORE_URL = (os.environ.get("CLIPPER_WEB_STORE_URL")
                             or "").strip()

    # The Beta's wording (Peter, 2026-11-24, of the places that still say
    # Alpha: "yes, this should all change with the Beta launch"). On: the
    # landing, Why Loore and Vision pages' button says "Join the Beta",
    # the landing and Why Loore pages say in one line that Loore is in
    # Beta, a paid product with a free period to try it first, Why Loore
    # names who builds Loore and his X account, and the Welcome page (web
    # and iPhone) says Beta instead of alpha. Off (the default): every page
    # reads as before. Pages shown before sign-in read it from GET
    # /api/public/status, signed-in ones from the user in GET
    # /api/dashboard (`beta_wording`). It goes on, with a restart, on the
    # day the Beta opens.
    BETA_WORDING = os.environ.get(
        "BETA_WORDING", "false").lower() in ("1", "true", "yes")

    # --- Keyword search (GET /api/search with q; admins only) ---
    # Every entry has its own data key, and each key costs one key-service
    # call (~80 ms) to unwrap, so the search reads the caller's rows newest
    # first, a batch at a time, and stops at a full page, at the time
    # budget or at the end of the rows; the clients continue with the
    # answer's next_cursor ("Search further"). Nothing is stored between
    # requests (routes/search.py). INTRODUCED CONSTANTS (Peter said yes to
    # 500 / 20 / 20 s on 2026-12-04):
    # Rows read from the database per query. Memory only: one batch of
    # rows (with their encrypted text) is held at a time.
    KEYWORD_SEARCH_BATCH_ROWS = 500
    # Results per answer when the client does not say (per_page), and the
    # most it may ask for.
    KEYWORD_SEARCH_PAGE_SIZE = 20
    KEYWORD_SEARCH_MAX_PAGE_SIZE = 100
    # Seconds a request may scan, counted from its start. Checked between
    # batches and before each key group and row, so it is passed by at most
    # one key group's unwraps.
    KEYWORD_SEARCH_BUDGET_SECONDS = 20.0
    # Rows whose data keys are unwrapped together before their texts are
    # read (encryption.prefetch_deks, which keeps DEK_PREFETCH_CONCURRENCY
    # = 8 calls in flight; the search reuses it, so 8 is set there). The
    # first group of a request is one round of 8, so a key-service outage
    # costs one round of retries; then groups of this many, as the saved
    # references digest does (tasks/external_digest.KEY_GROUP_ROWS). At
    # ~80 ms a call a group of 64 is ~0.7 s, the most the budget can be
    # passed by while the key service answers normally.
    KEYWORD_SEARCH_KEY_GROUP_ROWS = 64
    # After each key group the request sleeps this long so the gevent
    # worker's other requests run (a 0 s sleep does not let the loop poll
    # sockets; measured for the export, routes/export_data
    # EXPORT_PAUSE_SECONDS).
    KEYWORD_SEARCH_PAUSE_SECONDS = 0.001

    # --- The public side of Loore (Share/Commons/public pages, #228) ---
    # Deployed by default; the DARKNESS is per-user (User.
    # public_sharing_enabled, default off — the Account toggle is the
    # easter-egg opt-in until the #207 announcement). This env var is the
    # emergency KILL SWITCH only: set SHARE_V1=false to remove the entire
    # public surface (routes, funnel, prompt guidance, tools, the Account
    # toggle itself) without a deploy.
    SHARE_V1 = os.environ.get(
        "SHARE_V1", "true").lower() in ("1", "true", "yes")

    # --- Share suggestions (docs/SHARE-SUGGESTIONS.md) ---
    # Loore looks through a person's private writing, when they ask, for
    # something that would help others, and shows exactly what would leave
    # (utils/share_looks.py). Dark, default off. Off: its routes answer
    # 404, its task does nothing and no payload names it. On, it is for
    # admins, for the user ids in SHARE_SUGGEST_USER_IDS (comma-separated)
    # and, with SHARE_SUGGEST_FOR_ALL, for everyone. Needs SHARE_V1.
    SHARE_SUGGEST_V1 = os.environ.get(
        "SHARE_SUGGEST_V1", "false").lower() in ("1", "true", "yes")
    SHARE_SUGGEST_FOR_ALL = os.environ.get(
        "SHARE_SUGGEST_FOR_ALL", "false").lower() in ("1", "true", "yes")
    SHARE_SUGGEST_USER_IDS = {
        int(x) for x in
        os.environ.get("SHARE_SUGGEST_USER_IDS", "").replace(
            " ", "").split(",")
        if x.isdigit()
    }

    # --- Circles: entries shared with people the author chose ---
    # Ships dark, the GLEAN_FOR_ALL / GLEAN_USER_IDS pattern: everyone
    # when CIRCLES_V1 is on, else the user ids in CIRCLES_USER_IDS
    # (comma-separated). Both default off. With the flag off for a user
    # they see no Circles screens, cannot be added to a circle, and read
    # nothing shared (a "circles" entry is private, as before the
    # feature), so switching both off closes every shared entry at once.
    CIRCLES_V1 = os.environ.get(
        "CIRCLES_V1", "false").lower() in ("1", "true", "yes")
    CIRCLES_USER_IDS = {
        int(x) for x in
        os.environ.get("CIRCLES_USER_IDS", "").replace(" ", "").split(",")
        if x.isdigit()
    }

    # --- Your year (A.232, docs/YOUR-YEAR.md) ---
    # Dark, default off. Off: every /api/year route answers 404, Home has
    # no line about it and the menu no item.
    YEAR_V1 = os.environ.get(
        "YEAR_V1", "false").lower() in ("1", "true", "yes")

    # --- A Home page of one's own (docs/OWN-HOME.md, A.234) ---
    # Dark, default off. Off: every /api/own-home route answers 404, the
    # user's data has no `own_home` key, and Home is Loore's for everyone
    # (kept pages stay stored and come back when it is switched on).
    OWN_HOME_V1 = os.environ.get(
        "OWN_HOME_V1", "false").lower() in ("1", "true", "yes")

    # --- Errands (A.240, docs/ERRANDS.md) ---
    # Dark, default off. Off: every /api/errands route answers 404, no reply
    # offers one, and nothing goes out. On: for admins, for the user ids in
    # ERRANDS_USER_IDS (comma-separated) and, with ERRANDS_FOR_ALL, for
    # everyone.
    ERRANDS_V1 = os.environ.get(
        "ERRANDS_V1", "false").lower() in ("1", "true", "yes")
    ERRANDS_FOR_ALL = os.environ.get(
        "ERRANDS_FOR_ALL", "false").lower() in ("1", "true", "yes")
    ERRANDS_USER_IDS = {
        int(uid) for uid in
        os.environ.get("ERRANDS_USER_IDS", "").replace(" ", "").split(",")
        if uid.isdigit()}
    # The limits of one errand. The one who goes is told the searches, pages
    # and minutes; at any limit it stops searching and writes up what it has.
    # Searches: a fact with its source takes one to five, a comparison about
    # ten. In 16 test errands they were seven to fifteen.
    ERRAND_MAX_SEARCHES = max(1, int(float_from_env(
        "ERRAND_MAX_SEARCHES", 15)))
    # Pages opened. In tests a model with twenty opened eighteen to twenty,
    # whatever its prompt said about needing fewer, so the number is held
    # here and not asked for. Compared blind, errands with a dozen were as
    # good as with twenty. A page that doesn't open counts (one in five).
    # Each page is read again by every later step of the same errand.
    ERRAND_MAX_PAGES = max(1, int(float_from_env("ERRAND_MAX_PAGES", 12)))
    # How much of one page is read, in tokens (Anthropic's parameter; OpenAI
    # has none): most pages are far below it, a long law needs it.
    ERRAND_PAGE_TOKENS = max(1000, int(float_from_env(
        "ERRAND_PAGE_TOKENS", 12000)))
    # Requests that search. Anthropic pauses after about ten steps and is
    # asked to go on: four are about forty steps, more than the searches and
    # pages above. OpenAI does everything in one.
    ERRAND_MAX_REQUESTS = max(1, int(float_from_env(
        "ERRAND_MAX_REQUESTS", 4)))
    # Minutes from the press of "Send it": the page says "some minutes, up
    # to half an hour".
    ERRAND_MAX_MINUTES = positive_float_from_env("ERRAND_MAX_MINUTES", 25)
    # The most one errand may cost, search fees and the second reading
    # included, in USD. Checked before every request against what was spent
    # plus an estimate of what follows, so only a request with unusually long
    # pages can pass it (docs/ERRANDS.md, "How the ceiling is held").
    ERRAND_MAX_USD = positive_float_from_env("ERRAND_MAX_USD", 3.0)
    # Whether the model reads its result once more against the pages before
    # it comes back (docs/ERRANDS.md, "The second reading"). Its cost is
    # inside the ceiling above.
    ERRAND_READ_AGAIN = os.environ.get(
        "ERRAND_READ_AGAIN", "true").strip().lower() in ("1", "true", "yes")
    # How many errands work at the same moment, for everybody together. An
    # errand holds one of the background worker's two places while a request
    # runs; the other stays free for profiles and imports.
    ERRANDS_AT_ONCE = max(1, int(float_from_env("ERRANDS_AT_ONCE", 1)))

    # --- First letters (experiment, docs/experiments/FIRST-LETTERS.md) ---
    # Dark, default off. Off: every /api/invitation, /api/cohort and
    # /api/admin/cohorts route answers 404 and no rule of the experiment
    # changes anything else.
    COHORT_V1 = os.environ.get(
        "COHORT_V1", "false").lower() in ("1", "true", "yes")

    # --- The review sign-in (backend/utils/review_account.py) ---
    # Default off. Off: POST /auth/review-sign-in answers 404 and the web
    # shows no /review-sign-in page. On: an account at the level "test"
    # (`flask review-account`) signs in with its username and the code the
    # command printed, for a store's reviewer, without a mailbox.
    REVIEW_SIGNIN_ENABLED = os.environ.get(
        "REVIEW_SIGNIN_ENABLED", "false").lower() in ("1", "true", "yes")
    # For trying it locally only: an invitation without an X handle, which
    # any signed-in account holding the link may accept (local accounts
    # sign in by email). Off, the founder's route requires a handle: such
    # a link would give free access to whoever opens it first.
    COHORT_ALLOW_OPEN_INVITATIONS = os.environ.get(
        "COHORT_ALLOW_OPEN_INVITATIONS", "false").lower() in (
        "1", "true", "yes")
    # The free period that starts per person, in a dialog (#849,
    # backend/utils/free_period.py; only while COHORT_V1 is on and the
    # Beta's rules apply: FREE_PERIODS_ENABLED or PAYMENTS_ENABLED). OPEN
    # QUESTIONS for Peter, built with these
    # defaults:
    # - whether the web dialog names Standard's price
    #   (SUBSCRIPTION_PRICE_CENTS_STANDARD). Default off (Peter,
    #   2026-12-13: only the pricing page names prices): the dialog says
    #   that Loore is a paid product, tells the person before the days end
    #   and offers a subscription when they end, and links to the pricing
    #   page. "true" names the price. The iPhone app never names one.
    FREE_PERIOD_DIALOG_SHOWS_PRICE = os.environ.get(
        "FREE_PERIOD_DIALOG_SHOWS_PRICE", "false").lower() in (
        "1", "true", "yes")
    # - the first reflection before the start: the person's turns counted
    #   from the reply that said the prepared question, and the minutes of
    #   their recordings in it in all. At either, Loore's reply closes the
    #   reflection and the thread stays readable.
    FIRST_REFLECTION_TURNS = int(
        os.environ.get("FIRST_REFLECTION_TURNS") or "5")
    FIRST_REFLECTION_AUDIO_MINUTES = int(
        os.environ.get("FIRST_REFLECTION_AUDIO_MINUTES") or "120")
    # Live conversation before the start, in all (utils/reflection_live).
    FIRST_REFLECTION_LIVE_MINUTES = int(
        os.environ.get("FIRST_REFLECTION_LIVE_MINUTES") or "20")
    # People without a letter (Peter, 2026-12-11: "The same rule for
    # everyone"; 2026-12-14: no card before the free period; backend/utils/
    # free_period.py D8, signup_reflection.py). With COHORT_V1 on and the
    # Beta's rules applying (FREE_PERIODS_ENABLED or PAYMENTS_ENABLED), an
    # approved account without a letter gets the
    # same dialog as an invited person, SUBSCRIPTION_TRIAL_DAYS with no
    # card, then the question Loore prepares for everyone inside the
    # period; no checkout carries trial days. This switch decides how such
    # a person gets in. On: let in at sign-up, the dialog right after the
    # terms (the waiting list only from OUTSIDE_TRIALS_HOLD_PER_DAY new
    # accounts a day). Off (the default): the waiting list from the first
    # sign-up, a prepared account without a letter too; the admin's
    # Activate lets them in to the same dialog.
    UNINVITED_FREE_PERIOD = os.environ.get(
        "UNINVITED_FREE_PERIOD", "false").lower() in ("1", "true", "yes")
    # HEURISTIC: the model-cost ceiling of their period, counted from its
    # start. Unset, 0 or negative: SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD, the
    # same for everyone (never "no ceiling"; a lower one for uninvited
    # people is not decided).
    SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD = float_from_env(
        "SIGNUP_FREE_PERIOD_SPEND_LIMIT_USD", 0.0)
    # HEURISTICS: the length cap of a first reflection before the start
    # (Peter, 2026-12-11; utils/free_period.caps_config): an invited
    # person's, since an uninvited person has none before the start. The
    # conversation (the person's writing and Loore's
    # replies; the prompt, profile, intentions and letter are not counted)
    # at most this many tokens: a write that would take it over is refused
    # as a turn after the limit is. A reply's visible text at most this
    # many, ended at a sentence. The model's room to think before it (the
    # reply call's output ceiling is the two together; today's 32,000).
    # Unset or not above 0: the defaults.
    FIRST_REFLECTION_CONVERSATION_TOKENS = int(
        float_from_env("FIRST_REFLECTION_CONVERSATION_TOKENS", 60_000))
    FIRST_REFLECTION_REPLY_TOKENS = int(
        float_from_env("FIRST_REFLECTION_REPLY_TOKENS", 4_000))
    FIRST_REFLECTION_THINKING_TOKENS = int(
        float_from_env("FIRST_REFLECTION_THINKING_TOKENS", 28_000))
    # Where the letter page's preview cards and their pictures live on the
    # server: previews.json and picture files, never in git (they hold
    # other people's names, posts and pictures), served per letter
    # (routes/letter_cards.py). Missing: the page shows no cards. (`or`
    # fallback: compose passes unset vars as empty.)
    LETTER_ASSETS_DIR = os.environ.get("LETTER_ASSETS_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "letter-assets")

    # --- Replies while they are written (#367) ---
    # STREAMING_REPLIES: an LLM reply's text shows on its node as it
    # arrives (Node.streaming_content + the llm-stream SSE). On by
    # default; the env var is the kill switch (read by the worker).
    STREAMING_REPLIES = os.environ.get(
        "STREAMING_REPLIES", "true").lower() in ("1", "true", "yes")
    # STREAMING_VOICE_TTS: voice mode speaks a reply while it is written
    # instead of after it is complete. Dark until a staging pass: off
    # unless set.
    STREAMING_VOICE_TTS = os.environ.get(
        "STREAMING_VOICE_TTS", "false").lower() in ("1", "true", "yes")

    # --- Which engine makes speech (#848) ---
    # OpenAI shuts off gpt-4o-mini-tts, and every model of
    # /v1/audio/speech, on 2027-01-06. TTS_ENGINE picks what makes all of
    # Loore's speech (replies, profiles, saved references, the streamed
    # voice reply, the announcement and refusal clips):
    #   speech   - /v1/audio/speech with gpt-4o-mini-tts, voice alloy
    #              (tasks/tts.py TTS_MODEL / TTS_VOICE): what ran until now
    #   realtime - the Realtime API with TTS_REALTIME_MODEL and
    #              TTS_REALTIME_VOICE, each reading checked
    #              (utils/realtime_speech.py)
    #   elevenlabs - ElevenLabs with TTS_ELEVENLABS_MODEL and
    #              TTS_ELEVENLABS_VOICE (utils/elevenlabs_speech.py, A.237)
    #   azure -    Microsoft's Azure Speech with TTS_AZURE_VOICE
    #              (utils/azure_speech.py, A.238)
    # The default stays "speech" until the owner switches production by
    # this setting (docs/RUNBOOKS.md). Speech is OpenAI's for everyone
    # with the first two; "elevenlabs" and "azure" send every text that is
    # read aloud to another company, so people have to be told first
    # (docs/SPEECH-ELEVENLABS.md, docs/SPEECH-AZURE.md). Checked at boot
    # (validate_tts_settings).
    TTS_ENGINE = (os.environ.get("TTS_ENGINE") or "speech").strip().lower()
    TTS_REALTIME_MODEL = (os.environ.get("TTS_REALTIME_MODEL")
                          or "gpt-realtime-2.1-mini").strip()
    # One of utils/realtime_speech.REALTIME_VOICES.
    TTS_REALTIME_VOICE = (os.environ.get("TTS_REALTIME_VOICE")
                          or "alloy").strip().lower()
    # --- TTS_ENGINE=elevenlabs (A.237, docs/SPEECH-ELEVENLABS.md) ---
    # The account's key. A secret: never logged. It needs the permission
    # to make speech and, to delete what is kept, the one to write the
    # speech history.
    ELEVENLABS_API_KEY = (
        os.environ.get("ELEVENLABS_API_KEY") or "").strip() or None
    # eleven_v4_turbo (0.6 to 1.5 s for a first sentence), eleven_v4 (the
    # fullest voice, 2 to 4 s, twice the price) or eleven_flash_v2_5 (0.3
    # s, plainer). Each reads every language with the same voice.
    TTS_ELEVENLABS_MODEL = (os.environ.get("TTS_ELEVENLABS_MODEL")
                            or "eleven_v4_turbo").strip()
    # The id of a voice of the account. The default is Brian, one of
    # ElevenLabs' own voices, which reads English, Czech and Slovak well.
    TTS_ELEVENLABS_VOICE = (os.environ.get("TTS_ELEVENLABS_VOICE")
                            or "nPczCjzI2devNBz1zQrb").strip()
    # Ask ElevenLabs not to keep the request (enable_logging=false), and
    # delete a job's items from the account's history when it is done.
    TTS_ELEVENLABS_NO_LOGGING = _on_unless_off("TTS_ELEVENLABS_NO_LOGGING")
    TTS_ELEVENLABS_DELETE_HISTORY = _on_unless_off(
        "TTS_ELEVENLABS_DELETE_HISTORY")
    # The price of 1,000 characters in dollars, when the plan's differs
    # from the published one (ELEVENLABS_SPEECH_PRICING). 0: the published.
    TTS_ELEVENLABS_USD_PER_1K_CHARS = float_from_env(
        "TTS_ELEVENLABS_USD_PER_1K_CHARS", 0.0)
    # --- TTS_ENGINE=azure (A.238, docs/SPEECH-AZURE.md) ---
    # A key of the Speech resource (a secret: never logged) and the region
    # the resource is in: the texts go there, and the key works nowhere
    # else.
    AZURE_SPEECH_KEY = (
        os.environ.get("AZURE_SPEECH_KEY") or "").strip() or None
    AZURE_SPEECH_REGION = (os.environ.get("AZURE_SPEECH_REGION")
                           or "germanywestcentral").strip().lower()
    # One voice for every language: Seraphina, chosen by the owner on
    # 2026-12-29 among all voices of the listening page. A standard voice,
    # or a released HD one ("en-US-Nova:DragonHDLatestNeural"), which costs
    # about half as much again.
    TTS_AZURE_VOICE = (os.environ.get("TTS_AZURE_VOICE")
                       or "de-DE-SeraphinaMultilingualNeural").strip()
    # Another voice for single languages, when the one above does not say
    # them well enough: "cs=cs-CZ-VlastaNeural, sk=sk-SK-ViktoriaNeural".
    TTS_AZURE_VOICES = (os.environ.get("TTS_AZURE_VOICES") or "").strip()
    # The price of a million characters in dollars, by a standard and by an
    # HD voice, when it differs from the published one
    # (AZURE_SPEECH_PRICING). 0: the published.
    TTS_AZURE_USD_PER_1M_CHARS = float_from_env(
        "TTS_AZURE_USD_PER_1M_CHARS", 0.0)
    TTS_AZURE_HD_USD_PER_1M_CHARS = float_from_env(
        "TTS_AZURE_HD_USD_PER_1M_CHARS", 0.0)
    # INTRODUCED HEURISTICS (#848), the realtime engine's checks of each
    # reading (utils/realtime_speech.py), set on 139 readings by
    # gpt-realtime-2.1-mini on 2026-12-09, the same readings they were
    # then measured on. The defaults equal utils/realtime_speech
    # .CheckSettings' (a test keeps them so).
    # - A part is made again when a check fails, at most this many more
    #   times; then it fails as a failed speech call does.
    TTS_READ_CHECK_RETRIES = int(float_from_env("TTS_READ_CHECK_RETRIES", 2))
    # - Own transcript against the text: difflib ratio of the words at
    #   least this (correct readings: 0.968 or more), and no run of this
    #   many words added, left out or replaced (correct readings: 3 at
    #   most). It cannot see words left out of the audio alone: the
    #   model's transcript then still has them.
    TTS_READ_CHECK_MIN_RATIO = float_from_env("TTS_READ_CHECK_MIN_RATIO", 0.9)
    TTS_READ_CHECK_MAX_RUN = int(float_from_env("TTS_READ_CHECK_MAX_RUN", 6))
    # - Duration: expected seconds = (speakable characters + 4 per digit)
    #   x 0.0665 (the median of 99 reply-shaped texts; they ranged
    #   0.0549-0.0873). A reading shorter than 0.6 x expected, or longer
    #   than the larger of 1.8 x expected and expected + 8 s (short texts
    #   and counted lists are read slowly), is made again; a reading
    #   that runs past that is stopped while it arrives. Characters are
    #   Latin letters: one of a script that takes longer to say counts
    #   for more (utils/spoken_length.py), and lists, round numbers and
    #   grouped numbers have their own allowance (duration_bounds).
    TTS_READ_CHECK_SECS_PER_CHAR = float_from_env(
        "TTS_READ_CHECK_SECS_PER_CHAR", 0.0665)
    TTS_READ_CHECK_MIN_FRACTION = float_from_env(
        "TTS_READ_CHECK_MIN_FRACTION", 0.6)
    TTS_READ_CHECK_MAX_MULTIPLE = float_from_env(
        "TTS_READ_CHECK_MAX_MULTIPLE", 1.8)
    TTS_READ_CHECK_FLOOR_SECS = float_from_env(
        "TTS_READ_CHECK_FLOOR_SECS", 8.0)
    # - Silence (100 ms windows at RMS 1,000 or less): quiet of 2.5 s or
    #   more before the end of a reading (correct readings: 1.9 s at
    #   most; words dropped in the middle: 3.2-3.9 s), or of 5 s or more
    #   anywhere (audio that went silent for the rest: 15.6-26.1 s).
    TTS_READ_CHECK_MAX_INNER_QUIET_SECS = float_from_env(
        "TTS_READ_CHECK_MAX_INNER_QUIET_SECS", 2.5)
    TTS_READ_CHECK_MAX_QUIET_SECS = float_from_env(
        "TTS_READ_CHECK_MAX_QUIET_SECS", 5.0)
    # - Edge check: the first and the last 6 s of each reading are
    #   transcribed (the transcription model the app uses, about $0.0012
    #   a part) and the first 8 words heard compared with the text's
    #   first words (the last 8 with its last): more than 2 words heard
    #   before the text begins (or after it ends), or fewer than 50 % of
    #   the heard words found in the text, and the part is made again.
    #   A reading that ends in 2.5 s or more of quiet also fails when the
    #   end clip did not hear more than 1 of the text's last words (the
    #   model dropped them; without the quiet the transcriber's own habit
    #   of leaving out final words would reject good readings).
    #   Texts under 4 words are not edge-checked. "false" turns it off.
    TTS_READ_CHECK_EDGE = _on_unless_off("TTS_READ_CHECK_EDGE")
    TTS_READ_CHECK_EDGE_SECS = float_from_env("TTS_READ_CHECK_EDGE_SECS", 6.0)
    TTS_READ_CHECK_EDGE_WORDS = int(float_from_env(
        "TTS_READ_CHECK_EDGE_WORDS", 8))
    TTS_READ_CHECK_EDGE_MAX_EXTRA = int(float_from_env(
        "TTS_READ_CHECK_EDGE_MAX_EXTRA", 2))
    TTS_READ_CHECK_EDGE_MIN_MATCH = float_from_env(
        "TTS_READ_CHECK_EDGE_MIN_MATCH", 0.5)
    TTS_READ_CHECK_EDGE_MIN_WORDS = int(float_from_env(
        "TTS_READ_CHECK_EDGE_MIN_WORDS", 4))
    TTS_READ_CHECK_EDGE_TAIL_QUIET_SECS = float_from_env(
        "TTS_READ_CHECK_EDGE_TAIL_QUIET_SECS", 2.5)
    TTS_READ_CHECK_EDGE_TAIL_MAX_SKIPPED = int(float_from_env(
        "TTS_READ_CHECK_EDGE_TAIL_MAX_SKIPPED", 1))

    # --- Voice reply waits for its cache pre-warm (#187) ---
    # A voice reply that had an Anthropic cache pre-warm sent for it waits
    # until the pre-warm reports that it finished, at most this many
    # seconds, before its first model call; past that it writes the cache
    # itself. Peter, 2026-10-09: 10 s, a bit over twice the longest
    # pre-warm call seen (4.4 s). 0 turns the wait off (read by the worker;
    # see utils/prompt_cache.wait_for_prewarm).
    PREWARM_WAIT_MAX_SECONDS = float(
        os.environ.get("PREWARM_WAIT_MAX_SECONDS") or "10")

    # --- Dev-update channel: changelog + notifications + polls (#207) ---
    # Intrinsically quiet (nothing shows unless something is unread), so it
    # deploys on. This env var is the emergency KILL SWITCH only: set
    # DEV_UPDATES_V1=false to make /api/updates serve nothing (the modal
    # never appears) without a deploy.
    DEV_UPDATES_V1 = os.environ.get(
        "DEV_UPDATES_V1", "true").lower() in ("1", "true", "yes")

    # Where the nightly parquet snapshot of the archive (downloaded once per
    # export, ~1 GB) is kept. Env vars reach containers as empty strings
    # when unset — guard.
    COMMUNITY_ARCHIVE_SNAPSHOT_DIR = (
        os.environ.get("COMMUNITY_ARCHIVE_SNAPSHOT_DIR") or None)
    # Where tiktoken keeps o200k_base (#717: a Glean's list is fitted with
    # counts made on the server). Unset: <data>/tiktoken, beside the
    # archive snapshot (utils/tokens.tiktoken_cache_dir); the first count
    # on a machine downloads the file there once (~3.6 MB).
    TIKTOKEN_CACHE_DIR = os.environ.get("TIKTOKEN_CACHE_DIR") or None
    # Personal key for the Community Archive API v1 (#688; created at
    # community-archive.org, settings, API keys). The pre-fill, the archive
    # lookups and Glean's last-day fetch use API v1 with it. Unset: each
    # says the key is missing (the old REST API is gone, #721). A secret:
    # never logged.
    COMMUNITY_ARCHIVE_API_KEY = (
        os.environ.get("COMMUNITY_ARCHIVE_API_KEY") or "").strip() or None

    # Pre-fill bundles from the lab (#698, docs/PREFILL-BUNDLES.md).
    # PREFILL_BUNDLE_LOCATION: where they are kept, "gs://<bucket>[/<prefix>]"
    # or a local directory; the lab's export script writes there and this
    # server reads. PREFILL_BUNDLES_ENABLED: loading them here (the admin's
    # "Make ready from prepared material" and a Yes on "Start from your
    # tweets"). Unset or off, nothing reads the storage and nothing loads.
    PREFILL_BUNDLE_LOCATION = (
        os.environ.get("PREFILL_BUNDLE_LOCATION") or "").strip()
    # PREFILL_BUNDLE_KEY_B64: a read-only key of the server's own for that
    # bucket, the base64 of a service-account key file on one line
    # (staging). Unset, a bucket is read with the machine's default
    # credentials. A secret: never logged; errors name the setting only.
    PREFILL_BUNDLE_KEY_B64 = (
        os.environ.get("PREFILL_BUNDLE_KEY_B64") or "").strip() or None
    PREFILL_BUNDLES_ENABLED = (
        os.environ.get("PREFILL_BUNDLES_ENABLED") or "false"
    ).lower() in ("1", "true", "yes")

    # Safety factor for prompt-too-long retries (0.99 = aim for 99% of the limit)
    RETRY_SAFETY_FACTOR = 0.99

    # Pricing version — bump and update date whenever prices change.
    # Sources:
    #   Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
    #   OpenAI:    https://developers.openai.com/api/docs/pricing
    PRICING_VERSION = "12"
    PRICING_UPDATED_AT = "2026-12-21"

    # Supported models configuration (single source of truth for all model metadata)
    #
    # Profile-chunk sizing keys (docs/design/chunk-planner.md):
    #   tokenizer_family  — which BPE the model bills with: "claude_old"
    #                       (Opus ≤ 4.6, Sonnet 4.6, Haiku 4.5), "claude_new"
    #                       (introduced with Opus 4.7: Opus 4.7/4.8/5/5.5, Sonnet
    #                       5/5.5, Haiku 5.5, Fable 5/5.1; 1.0–1.35× the old
    #                       family), "o200k"
    #                       (GPT-5.x; tiktoken o200k_base matches billing).
    #                       Chunk balance is in stored content units and does
    #                       not depend on the family; the family only selects
    #                       the prior for the real-token cap check and tags the
    #                       per-user measured ratio.
    #   max_input_tokens  — the provider's hard input ceiling when it sits
    #                       below the context window: OpenAI reserves its full
    #                       128k max output out of the window whatever is
    #                       requested, so a 1.05M window takes 922k of input.
    #   long_context_threshold — the pricing tier: a prompt (uncached input
    #                       + cache reads + cache writes) above it bills the
    #                       whole request at the long_context_input_ /
    #                       _output_multiplier (utils/cost.py). The profile
    #                       pipeline never plans a prompt across it (#259).
    #
    #   cache_diagnostics — OpenAI Prompt Cache Diagnostics (GPT-5.6 and later,
    #                       #348): conversation calls pass the previous call's
    #                       response id and record why the cache missed. Older
    #                       models must not get the option. The flag also
    #                       marks the models that take prompt_cache_options
    #                       at all: a one-shot request (a digest, a profile
    #                       build, ...) on them asks for no prompt cache and
    #                       pays no cache write (#803, utils/one_shot_cache).
    #   withdraws_tools   — Anthropic: the tools of a conversation can be taken
    #                       away at its end without losing its prompt cache
    #                       (llm_providers.TOOL_CHANGES_BETA; the models its
    #                       page names, read 2026-12-23). An errand's private
    #                       requests use it (A.240).
    #
    # Model picker keys (#355):
    #   deprecated — hidden from every picker and never inherited from a
    #                thread; old replies keep their label. A preference,
    #                a thread or a request still on it moves to a model
    #                of the same provider (#487): the user's own model of
    #                that provider, else CHAT_MODEL_<PROVIDER> /
    #                LLM_NAME. Deprecate a model rather than remove its
    #                entry: the entry is how its provider is known, and
    #                its prices price the replies that ran on it (cost
    #                rows of a batch collected after the deprecation).
    #   replaced_by — on a deprecated model: the newer model of the same
    #                provider and line that takes its place (GPT-6 Astra →
    #                GPT-6.2 Astra). It comes first, before the thread's
    #                and the user's own models: a preference, a thread, a
    #                request or a user's own earlier read on the retired
    #                model moves to it, while it is an active chat model
    #                (for a read: an active read model). A replacement
    #                retired in turn is followed to its own replacement.
    #                Checked at boot (validate_model_successors): it leads
    #                to an active model of the same provider. Without it
    #                the rule above applies. A server setting that names
    #                the retired model (LLM_NAME, CHAT_MODEL_*,
    #                GLEAN_MODEL_*, PROFILE_*_MODEL_*, DIGEST_MODEL_*)
    #                runs on the
    #                replacement, with one warning line at boot
    #                (replace_retired_settings); without a replacement it
    #                is refused at boot.
    #   featured   — in the picker's short list (with the selected model);
    #                the rest sit behind "More models…". Set by hand.
    #   read       — a read (Community Archive picks) may run on it; the
    #                Read button's picker lists only these.
    #   chat       — False keeps the model to reads: it is left out of
    #                the chat pickers (LLM Response, the Account default,
    #                admin polls) and refused as an account preference,
    #                as LLM_NAME and as a poll's model, and a reply that
    #                is not a read turn sent with it is refused with a 400
    #                (create_llm_placeholder, ReadOnlyModelRefused), never
    #                moved to another model. Absent means True.
    #                "Read only" = read: True + chat: False.
    # The picker's full list follows this dict's order: newest first
    # within each provider.
    SUPPORTED_MODELS = {
        "gpt-6.3-astra": {
            # ASSUMED o200k, as for gpt-6.2-astra: OpenAI names no
            # tokenizer. Only selects the cap-check prior until the user's
            # first chunk is measured.
            "tokenizer_family": "o200k",
            "provider": "openai",
            # The model page lists low, medium, high, xhigh and max.
            "lowest_effort": "low",
            "api_model": "gpt-6.3-astra",
            # OpenAI's diagnostics guide: "GPT-5.6 and later".
            "cache_diagnostics": True,
            # Model page (2026-12-21): 1.05M window, 922k max input, 128k
            # max output. Loore sends no effort on a live call.
            "max_input_tokens": 922000,
            "display_name": "GPT-6.3 Astra",
            # Added at Peter's request (2026-12-21: "add Astra 6.3 and
            # Opus 5.6 to the list of available models"); featured beside
            # GPT-6.2 Astra. An offer only: OpenAI's chat default
            # (CHAT_MODEL_OPENAI) stays GPT-6.2 Astra, which stays active,
            # and no saved choice moves.
            "featured": True,
            "context_window": 1050000,
            # Verified 2026-12-21 on the OpenAI pricing + model pages, the
            # same as gpt-6.2-astra: $8.00 / $40.00, cached input $0.40
            # (0.05x), 30-minute cache writes $10.00 (the default 1.25x;
            # Loore sets no 12-hour ttl); >272k input: $16.00 / $60.00,
            # cached $0.80, writes $20.00 (2x input and cache, 1.5x output
            # for the whole request); batch half.
            "input_price_per_mtok": 8.00,
            "output_price_per_mtok": 40.00,
            "cached_input_multiplier": 0.05,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-6.2-astra": {
            # ASSUMED o200k, as for gpt-6-sol: OpenAI names no tokenizer.
            # Only selects the cap-check prior until the user's first chunk
            # is measured.
            "tokenizer_family": "o200k",
            "provider": "openai",
            # The lowest effort it takes (OpenAI reasoning.effort,
            # Anthropic output_config.effort): the news glean's scoring
            # calls run at it (thinking counts against max_tokens).
            "lowest_effort": "low",
            "api_model": "gpt-6.2-astra",
            # OpenAI's diagnostics guide: "GPT-5.6 and later" (2026-11-23).
            "cache_diagnostics": True,
            # Model page (2026-11-23): 1.05M window, 922k max input, 128k
            # max output (above DEFAULT_MAX_OUTPUT_TOKENS, so no
            # max_output_tokens entry). Reasoning effort "none" is
            # rejected; Loore sends no effort on a live call.
            "max_input_tokens": 922000,
            "display_name": "GPT-6.2 Astra",
            # Added at Peter's request (2026-11-23: "we should add Astra
            # 6.2 to Loore"); featured. OpenAI's chat default
            # (CHAT_MODEL_OPENAI) since the same day, and GPT-6 Astra's
            # replacement since 2026-11-24.
            "featured": True,
            "context_window": 1050000,
            # Verified 2026-11-23 on the OpenAI pricing + model pages:
            # $8.00 / $40.00, cached input $0.40 (0.05x, where gpt-6-astra
            # is 0.1x), 30-minute cache writes $10.00 (the default 1.25x;
            # Loore sets no 12-hour ttl, which bills 2.5x); >272k input:
            # $16.00 / $60.00, cached $0.80, writes $20.00 (2x input and
            # cache, 1.5x output for the whole request); batch half.
            "input_price_per_mtok": 8.00,
            "output_price_per_mtok": 40.00,
            "cached_input_multiplier": 0.05,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-6.2-sol": {
            # ASSUMED o200k, as for gpt-6-sol: OpenAI names no tokenizer.
            "tokenizer_family": "o200k",
            "provider": "openai",
            "lowest_effort": "low",
            "api_model": "gpt-6.2-sol",
            # OpenAI's diagnostics guide: "GPT-5.6 and later" (2026-11-24).
            "cache_diagnostics": True,
            # Model page (2026-11-24): 1.05M window, 922k max input, 128k
            # max output; reasoning effort "none" is rejected (Loore sends
            # no effort on a live call).
            "max_input_tokens": 922000,
            "display_name": "GPT-6.2 Sol",
            # Added at Peter's request (2026-11-24: "we should also
            # deprecate Sol 6, and add Sol 6.2"), in GPT-6 Sol's place
            # and with its flags: chat and Read, not featured.
            "read": True,
            "context_window": 1050000,
            # Verified 2026-11-24 on the OpenAI pricing + model pages:
            # $2.00 / $10.00, cached input $0.10 (0.05x, where gpt-6-sol
            # is 0.1x), 30-minute cache writes $2.50 (the default 1.25x);
            # >272k input: $4.00 / $15.00, cached $0.20, writes $5.00 (2x
            # input and cache, 1.5x output for the whole request); batch
            # half. The same prices as gpt-6.1-sol.
            "input_price_per_mtok": 2.00,
            "output_price_per_mtok": 10.00,
            "cached_input_multiplier": 0.05,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-6.1-sol": {
            # ASSUMED o200k, as for gpt-6-sol.
            "tokenizer_family": "o200k",
            "provider": "openai",
            "lowest_effort": "low",
            "api_model": "gpt-6.1-sol",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-6.1 Sol",
            # Read only (Peter, 2026-10-02): "for Read (not for normal
            # chatting, though)".
            "read": True,
            "chat": False,
            "context_window": 1050000,
            # Verified 2026-10-02 on the OpenAI pricing + model pages:
            # $2.00 / $10.00, cached input $0.10 (0.05x, where gpt-6-sol
            # is 0.1x), cache writes $2.50 (the default 1.25x); >272k
            # input: 2x input and cache rates, 1.5x output for the whole
            # request; batch half.
            "input_price_per_mtok": 2.00,
            "output_price_per_mtok": 10.00,
            "cached_input_multiplier": 0.05,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-6-astra": {
            "provider": "openai",
            "api_model": "gpt-6-astra",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-6 Astra",
            "context_window": 1050000,
            # Verified 2026-09-03 on the OpenAI pricing page.
            "input_price_per_mtok": 10.00,
            "output_price_per_mtok": 50.00,
            # OpenAI auto-cache discount: GPT-6 Astra caches at 90% off
            "cached_input_multiplier": 0.10,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
            # ASSUMED same new-generation tokenizer as gpt-5.6-sol (~2
            # chars/token); not measured on GPT-6. The per-user observed
            # calibration (User.profile_token_ratio) corrects the residual
            # after the first chunk, so a wrong guess costs at most one
            # mis-sized chunk.
            "token_multiplier": 2.0,
            # Retired 2026-11-24 (Peter: "we should make Astra 6 deprecated,
            # this will shift user's preferred model to Astra 6.2"). OpenAI
            # still serves it; the entry stays for its replies' prices.
            "deprecated": True,
            "replaced_by": "gpt-6.2-astra",
        },
        "gpt-6-sol": {
            # ASSUMED o200k like GPT-5.x (also the provider default); not
            # measured on GPT-6. Only selects the cap-check prior until the
            # user's first chunk is measured.
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-6-sol",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-6 Sol",
            "read": True,
            "context_window": 1050000,
            # Verified 2026-09-23 on the OpenAI pricing + model pages:
            # $2.00 / $10.00, cached input $0.20 (0.1x), cache writes $2.50
            # (the default 1.25x); >272k input: $4.00 / $15.00, cached $0.40,
            # writes $5.00 (2x input and cache, 1.5x output); batch half.
            "input_price_per_mtok": 2.00,
            "output_price_per_mtok": 10.00,
            "cached_input_multiplier": 0.10,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
            # Retired 2026-11-24 (Peter: "we should also deprecate Sol 6,
            # and add Sol 6.2"). OpenAI still serves it; the entry stays for
            # its replies' prices.
            "deprecated": True,
            "replaced_by": "gpt-6.2-sol",
        },
        "gpt-6-luna": {
            # ASSUMED o200k, as for gpt-6-sol.
            "tokenizer_family": "o200k",
            "provider": "openai",
            "lowest_effort": "low",
            "api_model": "gpt-6-luna",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-6 Luna",
            "read": True,
            "context_window": 1050000,
            # Verified 2026-09-23 on the OpenAI pricing + model pages:
            # $0.10 / $0.50, cached input $0.01 (0.1x), cache writes $0.125
            # (the default 1.25x); >272k input: $0.20 / $0.75, cached $0.02,
            # writes $0.25 (2x input and cache, 1.5x output); batch half.
            "input_price_per_mtok": 0.10,
            "output_price_per_mtok": 0.50,
            "cached_input_multiplier": 0.10,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-5.6-sol": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "lowest_effort": "low",
            "api_model": "gpt-5.6-sol",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-5.6 Sol",
            "read": True,
            "context_window": 1050000,
            # Lowered 2026-08-25 (was 5.00 / 30.00); promotional pricing
            # runs at least through 2026-11-21.
            "input_price_per_mtok": 4.00,
            "output_price_per_mtok": 20.00,
            # OpenAI auto-cache discount: GPT-5.6 Sol caches at 90% off
            "cached_input_multiplier": 0.10,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-5.6-luna": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "lowest_effort": "low",
            "api_model": "gpt-5.6-luna",
            "cache_diagnostics": True,
            "max_input_tokens": 922000,
            "display_name": "GPT-5.6 Luna",
            "read": True,
            "context_window": 1050000,
            # Verified 2026-09-13 on the OpenAI pricing page: $0.20 / $1.20,
            # cached input $0.02, long context (>272k) $0.40 / $1.80, batch
            # half of each. No promotional note.
            "input_price_per_mtok": 0.20,
            "output_price_per_mtok": 1.20,
            "cached_input_multiplier": 0.10,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
        },
        "gpt-5.5": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-5.5",
            "max_input_tokens": 922000,
            "display_name": "GPT-5.5",
            "context_window": 1050000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 30.00,
            # OpenAI auto-cache discount (#189): GPT-5.5 caches at 75% off
            "cached_input_multiplier": 0.25,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
            "deprecated": True,
        },
        "gpt-5.4": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-5.4",
            "max_input_tokens": 922000,
            "display_name": "GPT-5.4",
            "context_window": 1050000,
            "input_price_per_mtok": 2.50,
            "output_price_per_mtok": 15.00,
            "long_context_threshold": 272000,
            "long_context_input_multiplier": 2.0,
            "long_context_output_multiplier": 1.5,
            "deprecated": True,
        },
        "gpt-5": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-5",
            "display_name": "GPT-5",
            "context_window": 128000,
            "input_price_per_mtok": 1.25,
            "output_price_per_mtok": 10.00,
            "deprecated": True,
        },
        "gpt-5.1": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-5.1",
            "display_name": "GPT-5.1",
            "context_window": 272000,
            "input_price_per_mtok": 1.25,
            "output_price_per_mtok": 10.00,
            "deprecated": True,
        },
        "gpt-5.2": {
            "tokenizer_family": "o200k",
            "provider": "openai",
            "api_model": "gpt-5.2",
            "display_name": "GPT-5.2",
            "context_window": 272000,
            "input_price_per_mtok": 1.75,
            "output_price_per_mtok": 14.00,
            "deprecated": True,
        },
        "claude-sonnet-5.5": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "lowest_effort": "low",
            "api_model": "claude-sonnet-5-5",
            "withdraws_tools": True,
            "display_name": "Sonnet 5.5",
            # Read only (Peter, 2026-10-02): "for Read (not for normal
            # chatting, though)".
            "read": True,
            "chat": False,
            "context_window": 1000000,
            # Verified 2026-10-02 on the Anthropic pricing page: $2 / $10,
            # 5m cache writes $2.50 (the standard 1.25x), batch 50%, flat
            # pricing across the 1M window.
            "input_price_per_mtok": 2.00,
            "output_price_per_mtok": 10.00,
            # Cache hits bill at 0.05x base input ($0.10/MTok), as on Opus
            # 5.5 (pricing page, 2026-10-08; was recorded as 0.1x).
            "cache_read_multiplier": 0.05,
        },
        "claude-haiku-5.5": {
            # The Anthropic pricing page: Claude 4.7 and later models use
            # the newer tokenizer (~30% more tokens than Haiku 4.5).
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "lowest_effort": "low",
            "api_model": "claude-haiku-5-5",
            "withdraws_tools": True,
            "display_name": "Haiku 5.5",
            # Read only (Peter, 2026-10-08): "yes pls, add it to the list
            # of models for Read. We will see how good it is - if it's
            # actually better than Luna, we can figure out how to get the
            # input below 100k toks."
            "read": True,
            "chat": False,
            # 1M context, 128K max output (above DEFAULT_MAX_OUTPUT_TOKENS,
            # so no max_output_tokens entry).
            "context_window": 1000000,
            # Verified 2026-10-08 on the Anthropic pricing page: prompts up
            # to 100,000 tokens $0.10 / $0.50, cache hits $0.01 (the
            # standard 0.1x), 5m writes $0.125 (1.25x); prompts over
            # 100,000 tokens $0.50 / $2.50, hits $0.05, writes $0.625 (5x
            # input, cache and output for the whole request); batch half
            # of each. A day of Community Archive tweets is ~270k tokens,
            # so every Read bills at the higher tier.
            "input_price_per_mtok": 0.10,
            "output_price_per_mtok": 0.50,
            "long_context_threshold": 100000,
            "long_context_input_multiplier": 5.0,
            "long_context_output_multiplier": 5.0,
        },
        "claude-sonnet-4.5": {
            "tokenizer_family": "claude_old",
            "provider": "anthropic",
            "api_model": "claude-sonnet-4-5-20250929",
            "display_name": "Sonnet 4.5",
            "context_window": 200000,
            "input_price_per_mtok": 3.00,
            "output_price_per_mtok": 15.00,
            "deprecated": True,
        },
        "claude-sonnet-4.6": {
            "tokenizer_family": "claude_old",
            "provider": "anthropic",
            "api_model": "claude-sonnet-4-6",
            "display_name": "Sonnet 4.6",
            "context_window": 1000000,
            "input_price_per_mtok": 3.00,
            "output_price_per_mtok": 15.00,
            "deprecated": True,
        },
        "claude-opus-5.6": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            # Effort: low, medium (the default), high, xhigh, max.
            "lowest_effort": "low",
            "api_model": "claude-opus-5-6",
            "withdraws_tools": True,
            "display_name": "Opus 5.6",
            # Added at Peter's request (2026-12-21, with GPT-6.3 Astra);
            # featured beside Opus 5.5. An offer only: Anthropic's chat
            # default (CHAT_MODEL_ANTHROPIC) and LLM_NAME stay as they
            # are, Opus 5.5 stays active, and no saved choice moves.
            # Requests are the same as Opus 5.5's (no thinking setting,
            # no forced tool choice, no sampling parameters, no thinking
            # blocks sent back).
            "featured": True,
            "context_window": 1000000,
            # Verified 2026-12-21 on the Anthropic model page, the same as
            # Opus 5.5: $4/$20, 5m cache writes $5 (the standard 1.25x),
            # cache hits $0.20 (0.05x), batch 50%, 128k max output.
            "input_price_per_mtok": 4.00,
            "output_price_per_mtok": 20.00,
            "cache_read_multiplier": 0.05,
        },
        "claude-opus-5.5": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "lowest_effort": "low",
            "api_model": "claude-opus-5-5",
            "withdraws_tools": True,
            "display_name": "Opus 5.5",
            "featured": True,
            "context_window": 1000000,
            # Verified 2026-09-22 on the Anthropic pricing page: $4/$20,
            # 5m cache writes $5 (the standard 1.25x), batch 50%, flat
            # pricing across the 1M window.
            "input_price_per_mtok": 4.00,
            "output_price_per_mtok": 20.00,
            # Cache hits on Opus 5.5 bill at 0.05x base input ($0.20/MTok),
            # not the standard 0.1x.
            "cache_read_multiplier": 0.05,
        },
        "claude-fable-5.1": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "lowest_effort": "low",
            "api_model": "claude-fable-5-1",
            "withdraws_tools": True,
            "display_name": "Fable 5.1",
            "context_window": 1000000,
            # Verified 2026-09-02 on the Anthropic pricing page.
            "input_price_per_mtok": 10.00,
            "output_price_per_mtok": 50.00,
            # Cache hits on Fable 5.1 bill at 0.025x base input ($0.25/MTok),
            # not the 0.1x every other Anthropic model uses.
            "cache_read_multiplier": 0.025,
        },
        "claude-fable-5.2": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "lowest_effort": "low",
            "api_model": "claude-fable-5-2",
            "withdraws_tools": True,
            "display_name": "Fable 5.2",
            "context_window": 1000000,
            # Verified 2026-11-10 on the Anthropic pricing page.
            "input_price_per_mtok": 8.00,
            "output_price_per_mtok": 40.00,
            # Cache hits on Fable 5.2 bill at 0.025x base input ($0.20/MTok),
            # not the 0.1x every other Anthropic model uses.
            "cache_read_multiplier": 0.025,
        },
        "claude-opus-5": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "api_model": "claude-opus-5",
            "withdraws_tools": True,
            "display_name": "Opus 5",
            "context_window": 1000000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 25.00,
            "deprecated": True,
        },
        "claude-opus-4.5": {
            "tokenizer_family": "claude_old",
            "provider": "anthropic",
            "api_model": "claude-opus-4-5-20251101",
            "display_name": "Opus 4.5",
            "context_window": 200000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 25.00,
            "deprecated": True,
        },
        "claude-opus-4.6": {
            "tokenizer_family": "claude_old",
            "provider": "anthropic",
            "api_model": "claude-opus-4-6",
            "display_name": "Opus 4.6",
            "featured": True,
            "context_window": 1000000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 25.00,
        },
        "claude-opus-4.8": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "api_model": "claude-opus-4-8",
            "withdraws_tools": True,
            "display_name": "Opus 4.8",
            "context_window": 1000000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 25.00,
            "deprecated": True,
        },
        "claude-opus-4.7": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "api_model": "claude-opus-4-7",
            "display_name": "Opus 4.7",
            "context_window": 1000000,
            "input_price_per_mtok": 5.00,
            "output_price_per_mtok": 25.00,
            "deprecated": True,
        },
        "claude-fable-5": {
            "tokenizer_family": "claude_new",
            "provider": "anthropic",
            "api_model": "claude-fable-5",
            "withdraws_tools": True,
            "display_name": "Fable 5",
            "context_window": 1000000,
            "input_price_per_mtok": 10.00,
            "output_price_per_mtok": 50.00,
            "deprecated": True,
        },
        "claude-opus-3": {
            "tokenizer_family": "claude_old",
            "provider": "anthropic",
            "api_model": "claude-3-opus-20240229",
            "display_name": "Opus 3",
            # Too old for Anthropic's search tool: no errands (A.240).
            "web_search": False,
            "context_window": 200000,
            "max_output_tokens": 4096,
            "input_price_per_mtok": 15.00,
            "output_price_per_mtok": 75.00,
        },
    }

    # Audio model pricing (per-minute approximations; APIs don't return token counts)
    # Version and date shared with PRICING_VERSION / PRICING_UPDATED_AT above.
    AUDIO_PRICING = {
        "gpt-4o-mini-tts": {"price_per_minute_usd": 0.015},
        "gpt-4o-transcribe": {"price_per_minute_usd": 0.006},
        # A live call's transcription, by the seconds of sound sent.
        "gpt-live-transcribe": {"price_per_minute_usd": 0.017},
    }

    # Speech by the Realtime API (#848, TTS_ENGINE=realtime), per 1M
    # tokens, from the model pages and the pricing page (2026-12-09).
    # These calls report their tokens (response.done's usage), so each
    # reading's cost is counted from them (utils/cost.py,
    # calculate_realtime_speech_cost_microdollars), not per minute. About
    # $0.025 per minute of audio on gpt-realtime-2.1-mini, measured.
    # TTS_REALTIME_MODEL must have a row here (checked at boot).
    REALTIME_SPEECH_PRICING = {
        "gpt-realtime-2.1-mini": {
            "text_input_per_mtok": 0.60,
            "cached_text_input_per_mtok": 0.06,
            "audio_input_per_mtok": 10.00,
            "cached_audio_input_per_mtok": 0.30,
            "text_output_per_mtok": 2.40,
            "audio_output_per_mtok": 20.00,
        },
        "gpt-realtime-2.1": {
            "text_input_per_mtok": 4.00,
            "cached_text_input_per_mtok": 0.40,
            "audio_input_per_mtok": 32.00,
            "cached_audio_input_per_mtok": 0.40,
            "text_output_per_mtok": 24.00,
            "audio_output_per_mtok": 64.00,
        },
    }

    # Speech by ElevenLabs (A.237, TTS_ENGINE=elevenlabs): dollars per
    # 1,000 characters through the API, the same on every plan, and the
    # credits a character costs (elevenlabs.io/pricing/api, 2026-12-23).
    # About $0.076 a minute of audio with v4, half of it with the others.
    # TTS_ELEVENLABS_MODEL must have a row here (checked at boot).
    ELEVENLABS_SPEECH_PRICING = {
        "eleven_v4": {"usd_per_1k_chars": 0.08, "credits_per_char": 1.0},
        "eleven_v4_turbo": {"usd_per_1k_chars": 0.04,
                            "credits_per_char": 0.5},
        "eleven_flash_v2_5": {"usd_per_1k_chars": 0.04,
                              "credits_per_char": 0.5},
    }

    # Speech by Azure (A.238, TTS_ENGINE=azure): dollars per million
    # characters for every standard voice ("S1 Neural Text To Speech
    # Characters") and for every HD one ("Neural HD"), Germany West Central,
    # Microsoft's price list prices.azure.com/api/retail/prices, 2026-12-14
    # and 2026-12-23; the price page
    # azure.microsoft.com/pricing/details/cognitive-services/speech-services
    # shows no figures. About $0.014 and $0.02 a minute of English. What
    # counts as a character: utils/azure_speech.ssml.
    AZURE_SPEECH_PRICING = {
        "azure-neural": {"usd_per_1m_chars": 15.0,
                         "own_price": "TTS_AZURE_USD_PER_1M_CHARS"},
        "azure-neural-hd": {"usd_per_1m_chars": 22.0,
                            "own_price": "TTS_AZURE_HD_USD_PER_1M_CHARS"},
    }

    # --- X (Twitter) API for bookmark sync (#155 / Download) ---
    # Pay-per-use tier; OAuth2 PKCE app. Unset = feature env-gated off.
    X_CLIENT_ID = os.environ.get("X_CLIENT_ID")
    X_CLIENT_SECRET = os.environ.get("X_CLIENT_SECRET")
    X_REDIRECT_URI = os.environ.get(
        "X_REDIRECT_URI",
        "https://loore.org/api/external/twitter/callback",
    )

    # Accounts nobody uses (#647; Peter, 2026-11-12: "I'd say a month?"):
    # after this many days without use, the nightly X bookmark sync and the
    # saved-references digest stop running for the account, and they catch
    # up once when its owner is back (backend/utils/activity.py,
    # in_use_user_ids). 0 turns the pause off.
    UNUSED_ACCOUNT_PAUSE_DAYS = float_from_env(
        "UNUSED_ACCOUNT_PAUSE_DAYS", 30.0)

    # Magic link email authentication (SMTP)
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "localhost")
    # `or "587"` (not just a get() default): docker compose injects UNSET
    # vars as empty strings, and int('') crashes the app on local dev.
    MAIL_PORT = int(os.environ.get("MAIL_PORT") or "587")
    MAIL_USE_TLS = _on_unless_off("MAIL_USE_TLS")
    # Check the relay's certificate and host name on STARTTLS. Turn off only
    # for a local relay with a self-signed certificate.
    MAIL_TLS_VERIFY = _on_unless_off("MAIL_TLS_VERIFY")
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", "login@loore.org")
    MAGIC_LINK_EXPIRY_SECONDS = int(os.environ.get("MAGIC_LINK_EXPIRY_SECONDS") or "900")
    # How long the link confirming a new sign-in email stays valid (#260).
    # Longer than a sign-in link on purpose: a sign-in link is a credential
    # by itself, this one only works inside a session of the account that
    # asked for the change, and a waitlisted signup who opens the mail an
    # hour later should not find it dead.
    EMAIL_CHANGE_EXPIRY_SECONDS = int(os.environ.get("EMAIL_CHANGE_EXPIRY_SECONDS") or "86400")
    # Per socket operation, for every mail the app sends. smtplib's default
    # is no timeout: a stalled relay held the request that sent the mail.
    MAIL_TIMEOUT_SECONDS = float(os.environ.get("MAIL_TIMEOUT_SECONDS") or "10")
    # Requests one client (network address) may make to each route that
    # emails a typed-in address (sign-in, email change): per 15 minutes and
    # per day. Unset: the defaults in backend/utils/send_limits.py.
    SEND_LIMIT_CLIENT_PER_15_MIN = int(
        os.environ.get("SEND_LIMIT_CLIENT_PER_15_MIN") or "0") or None
    SEND_LIMIT_CLIENT_PER_DAY = int(
        os.environ.get("SEND_LIMIT_CLIENT_PER_DAY") or "0") or None
    # Caps on sign-in emails per 24 hours: from one client (network
    # address), and from all clients together. Every sign-in email counts,
    # whatever the address; over a cap an address without an account gets
    # none (the asker gets the usual answer), while an account's email is
    # always sent. Sentry gets one event a day when the cap for all is
    # reached. INTRODUCED HEURISTICS: unset means 10 per client and 200 for
    # all (send_limits.EMAILS_PER_CLIENT_PER_DAY, EMAILS_PER_DAY, with the
    # reasons); raise them before a workshop on one network or a day that
    # may bring more sign-ups.
    SIGN_IN_EMAILS_PER_CLIENT_PER_DAY = int(
        os.environ.get("SIGN_IN_EMAILS_PER_CLIENT_PER_DAY") or "0") or None
    SIGN_IN_EMAILS_PER_DAY = int(
        os.environ.get("SIGN_IN_EMAILS_PER_DAY") or "0") or None

    FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:3000")

    # --- Server-rendered public pages (SEO/no-JS pass, #228 family) ---
    # Where the built SPA shell lives; Flask injects per-route metadata
    # and public article content into build/index.html. Missing dir (dev
    # containers, tests) falls back to a minimal skeleton shell.
    # (`or` fallback, not a get() default: compose passes unset vars
    # through as empty strings.)
    FRONTEND_BUILD_DIR = os.environ.get("FRONTEND_BUILD_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "frontend", "build")
    # Absolute origin used in canonical URLs, OG tags, sitemap and feeds.
    # Falls back to FRONTEND_URL (correct on prod/staging).
    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL") or None

    # Celery configuration for async task queue
    CELERY_BROKER_URL = os.environ.get('CELERY_BROKER_URL', 'redis://localhost:6379/0')
    CELERY_RESULT_BACKEND = os.environ.get('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
    # The interactive/background queue split (CELERY_SPLIT_QUEUES, #379)
    # is read in backend/celery_queues.py, not here: Docker Compose reads
    # it there without loading the app.

    # GitHub API for issue creation from Voice mode
    GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN")
    GITHUB_REPO = os.environ.get("GITHUB_REPO")
    # Shared secret for the inbound GitHub webhook (issue-close
    # notifications). Unset = endpoint disabled (returns 503).
    GITHUB_WEBHOOK_SECRET = os.environ.get("GITHUB_WEBHOOK_SECRET")

    # --- The person who asked tries the fix (docs/FIX-COPIES.md) ---
    # Default off: every /api/fix-requests route answers 404, nothing is
    # recorded and no page or menu item shows. On: an issue a person files
    # from Loore is noted as their request (its GitHub issue carries no
    # username; `flask fix-requests list` says whose it is), they hear when
    # a version is ready, try it in a private copy and say whether it works.
    FIX_REQUESTS_V1 = os.environ.get(
        "FIX_REQUESTS_V1", "false").lower() in ("1", "true", "yes")
    # The service that makes the copies (deploy/copies), reached from this
    # server only, and the secret they share. Unset: no copy can be made,
    # and no version can be offered.
    FIX_COPIES_URL = (os.environ.get("FIX_COPIES_URL") or "").rstrip("/")
    FIX_COPIES_SECRET = os.environ.get("FIX_COPIES_SECRET") or None
    # Which addresses the page around a copy may show in its frame, as a
    # Content-Security-Policy source ("https://*.copies.example").
    FIX_COPIES_FRAME_SRC = (
        os.environ.get("FIX_COPIES_FRAME_SRC") or "").strip()
    # Whether a person may bring their own entries into a copy. Off until
    # somebody who didn't build the copies has tested their walls
    # (docs/FIX-COPIES.md); a sample person and an empty Loore work without.
    FIX_COPIES_OWN_ENTRIES = os.environ.get(
        "FIX_COPIES_OWN_ENTRIES", "false").lower() in ("1", "true", "yes")

    # GCP Cloud KMS configuration for content encryption at rest
    # Format: projects/{project}/locations/{location}/keyRings/{keyring}/cryptoKeys/{key}
    GCP_KMS_KEY_NAME = os.environ.get("GCP_KMS_KEY_NAME")
    # "true" is the only thing that turns encryption off (local
    # development, staging, tests), with or without a key name above.
    # Without it the app starts only with the key name: see
    # encryption_choice() in backend/utils/encryption.py, which reads
    # the environment itself.
    ENCRYPTION_DISABLED = os.environ.get("ENCRYPTION_DISABLED", "false").lower() in ("true", "1", "yes")

    # Production Security Settings
    # Secure defaults to true; local dev sets SESSION_COOKIE_SECURE=false
    # (docker-compose.override.yml) so LAN devices (http://<desktop-ip>:3001,
    # e.g. a phone on the same wifi) can hold a session — browsers reject
    # Secure cookies on insecure non-localhost origins. `or "true"`: compose
    # injects unset vars as empty strings.
    SESSION_COOKIE_SECURE = (
        os.environ.get("SESSION_COOKIE_SECURE") or "true"
    ).lower() in ("true", "1", "yes")
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"  # Critical for session cookies to work
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_DURATION = timedelta(days=30)
    # Sign-ins from before A.153 carry the account id alone; they keep
    # working and get the "<id>.<token>" form on their next request
    # (backend/utils/session_tokens.py). Heuristic: turn this off
    # (ACCEPT_BARE_SESSION_IDS=false) once every remember cookie issued
    # before the deploy has expired, REMEMBER_COOKIE_DURATION (30 days)
    # after the deploy plus a week; suggested from 2027-01-15. A browser
    # or phone that made no request at all since the deploy is then
    # signed out once.
    ACCEPT_BARE_SESSION_IDS = (
        os.environ.get("ACCEPT_BARE_SESSION_IDS") or "true"
    ).lower() in ("true", "1", "yes")
