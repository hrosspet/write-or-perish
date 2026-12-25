"""What a subscription gives an account (#438), without calling Stripe.

Two questions, asked apart (Peter, 2026-12-14: "The free period dialog and
the 14 day counter must work for Beta independent of Stripe"):

* "Do the Beta's access rules apply?" (beta_rules_apply):
  FREE_PERIODS_ENABLED with COHORT_V1, or PAYMENTS_ENABLED. Who is let in,
  the plan a new account gets, the free period's dialog, its days and its
  ceiling, the first reflection's limits, the waiting list, the alpha
  testers' month and the alpha accounts' waiting list (A.225) and every
  rule below ask this.
* "Can a payment be taken now?" (payments_enabled): PAYMENTS_ENABLED
  alone, in production only with a live key (check_payments_config).
  Checkout, the billing portal, the payment provider's customers and
  webhooks, the hourly re-read of periods, referrals' credit and the
  admin's subscription lists ask this; and whether an ended alpha month
  is kept open (models.User.alpha_free_month_kept_open).

With both off, nothing here changes what an account can do. With the
rules on:

* an account gets AI replies when it is on a paid plan
  (User.on_paid_plan: a plan set by hand, alpha or pro, a trialing or
  active subscription, or an alpha tester's free month) or is an admin.
  Every other account
  ("free", or a subscription that ended) keeps writing, reading and
  export; create_llm_placeholder refuses its replies with
  SubscriptionRequired, which the routes answer as a 402 (or, where the
  writing was saved, as the ``subscription_required`` fields of a 2xx).
  Such an account starts no recording, dictation or upload (402 before
  anything is stored). One accepted while it had AI replies, whose
  access ends before it is finalized, transcribed or replied to (Peter,
  2026-11-13), is stored and transcribed to the end; only its reply is
  skipped, with the "recording" text, said aloud in Voice
  (utils/voice_refusals).
* Voice mode and profile updates follow User.on_paid_plan whatever the
  switch: a subscription that exists always counts, so turning payments
  off does not take what people paid for.
* the per-user spend cap of an account whose access comes from its
  subscription is the level's ceiling (subscription_spend_limit_usd).

A Stripe event never writes ``User.plan``: an account set by hand stays
as it is (utils/stripe_billing.apply_subscription).
"""
import re
from datetime import datetime, timedelta

from flask import current_app, has_app_context

from backend.models import SUBSCRIPTION_LEVELS
from backend.utils.timefmt import iso_utc

# The levels a user can choose; the discounted one needs a code.
OFFERED_LEVELS = ("standard", "supporter")


class SubscriptionRequired(Exception):
    """A reply asked for by an account that has no AI replies while
    payments are on. Raised by create_llm_placeholder before any write;
    the app answers it with subscription_required_response (402)."""

    def __init__(self, user=None):
        super().__init__("subscription_required")
        payload = subscription_required_payload(user)
        # "subscription_required", or, for an account whose free period
        # has not started (#849), "free_period_not_started".
        self.code = payload["error"]
        self.message = payload["message"]
        # Why, for a recording kept without its reply (access ended while
        # it was recorded): the text it carries, said aloud in Voice.
        self.reason = paused_reason(user)
        self.recording_message = paused_message(self.reason, "recording")


def _config(config=None):
    if config is not None:
        return config
    if has_app_context():
        return current_app.config
    return {}


def payments_enabled(config=None):
    """Whether a payment can be taken now (the module's docstring):
    PAYMENTS_ENABLED, which check_payments_config turns off in production
    without a live key."""
    return bool(_config(config).get("PAYMENTS_ENABLED"))


def beta_rules_apply(config=None):
    """Whether the Beta's access rules apply (the module's docstring):
    payments are on, or FREE_PERIODS_ENABLED is on with COHORT_V1 (the
    Beta before the payment provider is live). FREE_PERIODS_ENABLED
    without COHORT_V1 does nothing: there are no free periods then, and
    every new account would meet a subscription it cannot take
    (check_free_periods_config warns at start)."""
    cfg = _config(config)
    if cfg.get("PAYMENTS_ENABLED"):
        return True
    return bool(cfg.get("FREE_PERIODS_ENABLED")) and bool(
        cfg.get("COHORT_V1"))


def is_production(config=None):
    """Anything but development, testing and staging (FLASK_ENV)."""
    env = (_config(config).get("DEPLOY_ENV") or "production").lower()
    return env not in ("development", "testing", "staging")


def key_mode(key):
    """"live", "test" or None for a Stripe secret or restricted key."""
    if not key:
        return None
    if key.startswith(("sk_live_", "rk_live_")):
        return "live"
    if key.startswith(("sk_test_", "rk_test_")):
        return "test"
    return None


def check_payments_config(config):
    """At boot: in production, payments stay off unless the key is a live
    one (a sandbox key there would sell nothing real and take test events
    as real). Returns why they were turned off, or None."""
    if not config.get("PAYMENTS_ENABLED") or not is_production(config):
        return None
    if key_mode(config.get("STRIPE_SECRET_KEY")) == "live":
        return None
    config["PAYMENTS_ENABLED"] = False
    return ("PAYMENTS_ENABLED is set, but the Stripe key is not a live "
            "key; payments stay off in production.")


def check_free_periods_config(config):
    """At boot: FREE_PERIODS_ENABLED is on while COHORT_V1 is off, so it
    does nothing (beta_rules_apply). Returns the warning, or None."""
    if config.get("FREE_PERIODS_ENABLED") and not config.get("COHORT_V1") \
            and not config.get("PAYMENTS_ENABLED"):
        return ("FREE_PERIODS_ENABLED is set, but COHORT_V1 is off: there "
                "are no free periods, and the Beta's rules stay off.")
    return None


def refuse_without_paid_features(user, config=None):
    """For a route that starts an optional model call (new speech for a
    profile or a reference): the 402 to answer while payments are on and
    the account has no AI replies, else None."""
    if ai_replies_allowed(user, config):
        return None
    return subscription_required_response(user)


def access_state(user, config=None):
    """Where the account stands: "full" while the Beta's rules are off,
    for an admin and for a plan set by hand (a free period that runs, or
    one kept open while no payment can be taken, counts as one); otherwise
    the subscription's ACCESS_STATES ("active", "lapsed", "none")."""
    if not beta_rules_apply(config) or user is None:
        return "full"
    if getattr(user, "is_admin", False) or user.plan_set_by_hand:
        return "full"
    # A review account is let in without a subscription, a free period or
    # a letter; it has no AI (utils/review_account).
    from backend.utils.review_account import is_test_account
    if is_test_account(user):
        return "full"
    state = user.subscription_access_state
    # An alpha account moved to the Beta's waiting list (A.225) holds its
    # own writing: it reads, writes and exports it as a lapsed account
    # does, with no AI. Not before the start of a free period an
    # invitation offered it: then it is held at its letter, as any
    # invited person (utils/alpha_waiting_list.reads_own_writing).
    if state == "none":
        from backend.utils.alpha_waiting_list import reads_own_writing
        if reads_own_writing(user):
            return "lapsed"
    return state


# State "none" (#438; Peter, 2026-11-12: "people shouldn't be let in until
# they have a subscription"): the only routes such an account reaches.
# Everything else under /api and /media answers no_subscription_response.
_OPEN_EXACT = {
    ("GET", "/api/dashboard"),            # who am I (no profile in it)
    # Its own settings, as a waitlisted account always could: the
    # subscribe page asks "Start from your tweets?" (#697). A Yes there
    # can start one thing: when the lab prepared material for the
    # person's X id and bundles are on (#698), a background load of it
    # (no model call) and then one final profile merge, a live model call
    # claimed once per account (utils/prefill_bundle_merge), which reads
    # no subscription state: it is made for an account without one too.
    ("PUT", "/api/dashboard/user"),
    # After that Yes, the card follows the load of the material Loore
    # prepared for the person's X account (#698): a status and counts,
    # no content.
    ("GET", "/api/dashboard/starting-point"),
    ("PATCH", "/api/dashboard/timezone"),
    ("POST", "/api/account/delete"),
    ("POST", "/api/account/delete/confirm"),
    ("POST", "/api/account/restore"),
    ("POST", "/api/account/restore/decline"),
    ("GET", "/api/account/restore"),
    # The account's own data, as one file (Peter, 2026-11-13, of an account
    # whose trial ended and whose first payment failed: "yes, Ben should
    # be able to export"). Built from what is stored, no model call; HEAD
    # is the web's check before the download, which builds nothing.
    ("GET", "/api/export/threads"),
    ("HEAD", "/api/export/threads"),
    # The public pricing page's numbers (routes/pricing): the same for
    # everyone, nothing of any account.
    ("GET", "/api/pricing"),
    # What a page shown before sign-in needs to know about this server
    # (routes/public_status: the Beta's wording): the same for everyone.
    ("GET", "/api/public/status"),
}
_OPEN_PREFIXES = ("/api/billing", "/api/terms", "/api/webhooks",
                  "/api/health", "/api/ready", "/api/live")

NO_SUBSCRIPTION_ERROR = "no_subscription"
NO_SUBSCRIPTION_MESSAGE = "This account has no active subscription yet."


def open_without_subscription(method, path):
    """Whether an account in state "none" may call *method* *path*."""
    path = path.rstrip("/") or "/"
    if not (path.startswith("/api") or path.startswith("/media")):
        return True   # sign-in, sign-out, the pages themselves
    if (method, path) in _OPEN_EXACT:
        return True
    # First letters (COHORT_V1 only): the letter page and the claim,
    # before the claim lets the account in for its free period.
    from backend.utils.cohort import open_without_subscription as cohort_open
    if cohort_open(method, path):
        return True
    from backend.utils.introduction_jobs import open_page
    if open_page(path):
        return True
    return any(path == p or path.startswith(p + "/") for p in _OPEN_PREFIXES)


def no_subscription_response():
    from flask import jsonify
    return jsonify({"error": NO_SUBSCRIPTION_ERROR,
                    "message": NO_SUBSCRIPTION_MESSAGE}), 402


def block_accounts_without_subscription():
    """The app's before_request (#438). Payments on: an approved account
    that never had a subscription (and whose plan was not set by hand) is
    not let in. It reaches only who-am-I, its subscription, the terms,
    deleting itself, the download of its data, and the calls that finish
    a recording it had under way (finishes_recording_in_progress); every
    other /api and /media route answers 402 {"error": "no_subscription"}
    before the view runs. No-op while the Beta's rules are off."""
    from flask_login import current_user
    if not current_user.is_authenticated:
        return None
    return refuse_not_let_in(current_user)


def refuse_not_let_in(user):
    """402 no_subscription when *user* (the session's, or the account an
    API token belongs to: utils/api_tokens) is not let in and this
    request is not one it may make; None otherwise. The same rule for
    every way a request is authenticated. The calls that finish a
    recording it had under way when it stopped being let in pass
    (finishes_recording_in_progress)."""
    if not beta_rules_apply():
        return None
    # The day payments go on: the periods that ran while no payment could
    # be taken get their days after the switch (once per process; before
    # anything of the gate reads a period).
    from backend.utils.free_period import settle_when_payments_open
    settle_when_payments_open()
    # A review account is let in as it is: no invitation's period, no
    # free period offered, nothing written to it (utils/review_account).
    from backend.utils.review_account import is_test_account
    if is_test_account(user):
        return None
    # An account that came in by its invitation while the rules were off
    # leaves "alpha", so its invitation's free period applies (review of
    # PR 916; no query for any other account).
    from backend.utils.cohort import leave_alpha_for_invitation
    leave_alpha_for_invitation(user)
    from flask import request
    if user is None or not getattr(user, "approved", False):
        return None
    # An approved account without a letter is offered the free period
    # that starts in the dialog, with no card, never the subscribe page
    # (Peter, 2026-12-11 and 2026-12-14; COHORT_V1 on, whatever
    # UNINVITED_FREE_PERIOD says: that switch only decides whether such
    # an account is let in at sign-up or waits for the admin first).
    from backend.utils.free_period import offer_to_uninvited
    offer_to_uninvited(user)
    if open_without_subscription(request.method, request.path):
        return None
    if access_state(user) != "none":
        return None
    # An account whose free period has not started (#849, D2): its letter
    # and its first reflection, within its limit, and nothing else; the
    # clients open the dialog that starts the period on this code.
    # Its recordings are the first reflection's: the gate finishes them
    # itself (their session calls are open, and their audio is taken while
    # the reflection's recorded time lasts), so finishes_recording_in_
    # progress is not asked.
    from backend.utils import free_period
    if free_period.before_start(user):
        return free_period.refuse_before_start(user, request)
    # Its period ended: the letter and the first reflection stay its own,
    # to read (utils/free_period.reads_reflection_after_end).
    if free_period.reads_reflection_after_end(user, request):
        return None
    if finishes_recording_in_progress(user, request):
        return None
    return no_subscription_response()


# ── A recording in progress when the account stops being let in ─────────
# Peter, 2026-11-13, on a subscription that ends during a recording: "User's
# recorded message should be stored on Loore's servers, possibly even
# transcribed (transcription is cheap). Just further AI use should be
# blocked." An account that falls into state "none" while it records (a
# trial whose first payment fails, say) keeps the calls of that recording
# only: its remaining chunks, its finalize, the settings chosen for its text
# (A.245), and the status and stream that report its transcript; for an
# upload, its chunks, its finalize and its transcription status. Nothing
# else opens: no new session or upload (every
# init is refused in this state, so each session or upload these calls
# name was started while the account was let in, or before payments were
# on), no claim of a session from another device, no reply (the account
# has no AI replies), nothing else to read. A session still recording takes
# its chunks whatever the gap since the last one (a pause, the app killed
# and opened again, a network gap: the audio recorded before and after it
# is kept); and none of it older than RECORDING_IN_PROGRESS_MAX_AGE
# (Draft.created_at, the upload's Node.created_at). The saved entry then
# waits in the account; a dictation's text waits as a draft, which the
# data download includes (routes/export_data.iter_drafts_part).

# INTRODUCED HEURISTIC: how long after it started a recording or upload may
# still be finished under this exception, and so what an account that is
# not let in can still have transcribed (one recording's audio). Three
# hours is far longer than recordings run in practice, but neither app
# limits a recording's length (the web's ~60-minute cliff is the open bug
# #127; the iPhone has none) and Draft.created_at counts pauses: a
# recording still running three hours after it started loses what is
# recorded after that (its chunks are refused; what came before is kept).
RECORDING_IN_PROGRESS_MAX_AGE = timedelta(hours=3)

_DRAFT_SESSION_CALL = re.compile(
    r"^/api/drafts/streaming/([^/]+)/"
    r"(audio-chunk|alive|finalize|release|settings|status)$")
_DRAFT_SESSION_STREAM = re.compile(
    r"^/api/sse/drafts/([^/]+)/transcription-stream$")
_UPLOAD_CALLS = ("/api/nodes/upload/chunk", "/api/nodes/upload/finalize")
_UPLOAD_STATUS = re.compile(r"^/api/nodes/(\d+)/transcription-status$")


def finishes_recording_in_progress(user, req, now=None):
    """Whether *req* (a Flask request) only finishes a recording or upload
    of *user* that was under way when it stopped being let in (the
    comment above). Asked by the gate for an account in state "none".
    Every id the request names is checked against the others and against
    the account: the session in the path is the account's; the thread a
    finalize names is the one the session started in; an upload's folder
    (upload_id) is the account's and was made by the init of the entry it
    names (node_id), and a chunk is one of those its init announced."""
    from backend.extensions import db
    from backend.models import Draft, Node
    now = now or datetime.utcnow()
    since = now - RECORDING_IN_PROGRESS_MAX_AGE
    path = req.path.rstrip("/")
    method = req.method

    call = _DRAFT_SESSION_CALL.match(path)
    stream = _DRAFT_SESSION_STREAM.match(path)
    if call or stream:
        session_id = (call or stream).group(1)
        action = call.group(2) if call else "stream"
        if method != ("GET" if action in ("status", "stream") else "POST"):
            return False
        draft = Draft.query.filter_by(session_id=session_id,
                                      user_id=user.id).first()
        if draft is None or draft.created_at is None \
                or draft.created_at < since:
            return False
        status = draft.streaming_status
        if action in ("audio-chunk", "alive", "release"):
            # Whatever the gap since its last sign of life: a long pause or
            # a relaunch must not lose the rest (the route still refuses a
            # device the session was taken over from).
            return status == "recording"
        if action == "finalize":
            # A Voice turn joins the thread its session started in; a
            # dictation's finalize names none (its entry is saved later,
            # under the session's own parent).
            named = _body(req).get("parent_id")
            return (status == "recording"
                    and (named in (None, "")
                         or _same_id(named, draft.parent_id)))
        return status in ("recording", "finalizing", "completed")

    if method == "POST" and path in _UPLOAD_CALLS:
        is_chunk = path.endswith("/chunk")
        values = req.form if is_chunk else _body(req)
        metadata = _upload_metadata(user, values.get("upload_id"))
        if metadata is None or not _same_id(values.get("node_id"),
                                            metadata.get("node_id")):
            return False
        node = _own_recent_upload_node(db, Node, user, metadata.get("node_id"),
                                       since)
        # Chunks and finalize: an upload whose init was accepted and whose
        # file is not assembled yet.
        if (node is None or node.audio_original_url is not None
                or node.transcription_status != "pending"):
            return False
        if is_chunk:
            try:
                index = int(values.get("chunk_index"))
                total = int(metadata.get("total_chunks"))
            except (TypeError, ValueError):
                return False
            return 0 <= index < total
        return True

    status_call = _UPLOAD_STATUS.match(path)
    if method == "GET" and status_call:
        node = _own_recent_upload_node(db, Node, user, status_call.group(1),
                                       since)
        return node is not None
    return False


def _body(req):
    body = req.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _same_id(raw, stored):
    """*raw* (from a request: an int, a digit string, or nothing) names the
    same id as *stored* (an int or None)."""
    if raw in (None, ""):
        return stored is None
    try:
        return stored is not None and int(raw) == int(stored)
    except (TypeError, ValueError):
        return False


def _upload_metadata(user, upload_id):
    """The metadata its init wrote for *user*'s chunked upload *upload_id*
    (routes/nodes.init_chunked_upload), or None: a malformed id, a folder
    outside the account's, or no such upload."""
    import json
    from backend.routes import nodes as nodes_routes
    if not isinstance(upload_id, str) \
            or not nodes_routes._UPLOAD_ID_RE.fullmatch(upload_id):
        return None
    own = (nodes_routes.AUDIO_STORAGE_ROOT / "chunks" / str(user.id)).resolve()
    folder = (own / upload_id).resolve()
    if folder.parent != own:
        return None
    try:
        metadata = json.loads((folder / "metadata.json").read_text())
    except (OSError, ValueError):
        return None
    return metadata if isinstance(metadata, dict) else None


def _own_recent_upload_node(db, node_model, user, node_id, since):
    """*user*'s audio entry *node_id*, made since *since*, or None."""
    try:
        node = db.session.get(node_model, int(node_id))
    except (TypeError, ValueError):
        return None
    if (node is None or node.user_id != user.id
            or node.created_at is None or node.created_at < since
            or node.transcription_status is None):
        return None
    return node


def ai_replies_allowed(user, config=None, parent_id=None, reply_id=None):
    """Whether *user* may get an AI reply. Always True while the Beta's
    rules are off, for admins, and on a paid plan (set by hand or
    subscribed; a free period that runs or is kept open counts).
    With *parent_id* (the node the reply answers; *reply_id*, the reply
    itself once it exists): also in the first reflection of an account
    whose free period has not started, within its limit (#849,
    utils/free_period.reply_allowed)."""
    if not beta_rules_apply(config):
        return True
    if user is None:
        return True
    if getattr(user, "is_admin", False):
        return True
    if user.on_paid_plan:
        return True
    if parent_id is not None:
        from backend.utils import free_period
        return (free_period.before_start(user)
                and free_period.reply_allowed(user, parent_id,
                                              reply_id=reply_id))
    return False


# What stops, per kind of refused call: (the clause after "so", the
# sentence without a subscription, what still works). Without the paid
# set an account makes no billed call at all (decided under Peter's "no
# AI replies and background jobs", 2026-11-12): replies, transcription,
# search by meaning, todo merges and poll drafts alike. The one exception
# is a recording accepted while it had the paid set: it is transcribed
# to the end (Peter, 2026-11-13: "User's recorded message should be
# stored on Loore's servers, possibly even transcribed").
_PAUSED = {
    "reply": ("Loore doesn't reply",
              "Loore doesn't reply on an account without a subscription.",
              "Your writing is saved."),
    "transcribe": ("Loore doesn't transcribe recordings",
                   "Loore doesn't transcribe recordings on an account "
                   "without a subscription.",
                   "Typing works as before."),
    "search": ("search by meaning is paused",
               "Search by meaning is paused on an account without a "
               "subscription.",
               "Search by words works as before."),
    "ai": ("Loore doesn't use AI for this",
           "Loore doesn't use AI on an account without a subscription.",
           "Your writing is saved."),
    "sync": ("Loore doesn't sync bookmarks from X",
             "Loore doesn't sync bookmarks from X on an account without a "
             "subscription.",
             "Your saved references stay."),
    # A recording accepted while the account had AI replies, whose access
    # ended before its reply (Peter, 2026-11-13): it is kept and
    # transcribed, only the reply is skipped. Said aloud in Voice
    # (utils/voice_refusals).
    "recording": ("Loore doesn't reply",
                  "Loore doesn't reply on an account without a "
                  "subscription.",
                  "Your recording is saved."),
}

# Why an account has no AI replies, as the texts name it: its
# subscription ended, its last payment failed, its free month (an alpha
# tester's) ended, or none of these.
PAUSED_REASONS = ("ended", "past_due", "free_month", "none")
_REASON_CLAUSES = {
    "ended": "Your subscription has ended",
    "past_due": "Your last payment didn't go through",
    "free_month": "Your free month has ended",
}


def paused_reason(user):
    """PAUSED_REASONS for *user* (None: "none")."""
    status = getattr(user, "subscription_status", None) if user else None
    if status in ("ended", "past_due"):
        return status
    if user is not None and getattr(user, "is_alpha_tester", False):
        return "free_month"
    return "none"


def paused_message(reason, kind="reply"):
    """The text for *reason* (PAUSED_REASONS) and *kind* (_PAUSED)."""
    so, alone, works = _PAUSED.get(kind, _PAUSED["reply"])
    clause = _REASON_CLAUSES.get(reason)
    if clause is None:
        return f"{alone} {works}"
    return f"{clause}, so {so}. {works}"


def subscription_required_message(user=None, kind="reply"):
    """Why the call is refused, for the web and the iPhone alike: it
    names the state, never where or how to pay (the iPhone app shows it
    as it is). The web adds its link to Settings. An account on the
    Beta's waiting list (A.225) gets its own text, whatever the call."""
    from backend.utils.alpha_waiting_list import (
        WAITING_LIST_MESSAGE, on_waiting_list)
    if user is not None and on_waiting_list(user):
        return WAITING_LIST_MESSAGE
    return paused_message(paused_reason(user), kind)


def subscription_required_payload(user=None, kind="reply"):
    # An account whose free period has not started (#849) hears what opens
    # the rest: the clients open the dialog on this code.
    from backend.utils import free_period
    if user is not None and free_period.before_start(user):
        return {"error": free_period.NOT_STARTED_CODE,
                "message": free_period.not_started_message(user)}
    return {
        "error": "subscription_required",
        "message": subscription_required_message(user, kind),
    }


def subscription_required_response(user=None, kind="reply"):
    from flask import jsonify
    return jsonify(subscription_required_payload(user, kind)), 402


def in_first_reflection(user, thread_id):
    """*thread_id* (a node) is in the first reflection of *user*, whose
    free period has not started: its calls are billed there, within its
    limit (#849, utils/free_period)."""
    if thread_id in (None, ""):
        return False
    from backend.utils import free_period
    return free_period.in_first_reflection(user, thread_id)


def refuse_billed_call(user, kind="ai", config=None, thread_id=None):
    """402 subscription_required when *user* may make no billed call (no
    paid set while payments are on); None otherwise. With *thread_id*
    (the node the call is about): also None in the first reflection of an
    account whose free period has not started (#849)."""
    if ai_replies_allowed(user, config):
        return None
    if in_first_reflection(user, thread_id):
        return None
    return subscription_required_response(user, kind)


def subscription_required_fields(user, config=None, thread_id=None):
    """For a 2xx that saved the writing: the fields that say the reply
    was skipped and why, or None when the reply may go ahead (with
    *thread_id*, as refuse_billed_call)."""
    if ai_replies_allowed(user, config):
        return None
    if in_first_reflection(user, thread_id):
        return None
    return {"subscription_required": True,
            "subscription_message": subscription_required_message(user)}


def check_ai_replies(user, config=None, parent_id=None):
    """Raise SubscriptionRequired when *user* may not get an AI reply
    (under *parent_id*, when given: ai_replies_allowed)."""
    if not ai_replies_allowed(user, config, parent_id=parent_id):
        raise SubscriptionRequired(user)


def level_spend_limit_usd(level, config=None):
    cfg = _config(config)
    if level not in SUBSCRIPTION_LEVELS:
        return None
    value = cfg.get(f"SUBSCRIPTION_SPEND_LIMIT_USD_{level.upper()}")
    return None if value is None else float(value)


# Until an alpha tester's first paid invoice, the usage ceiling is this
# level's, whatever level they chose (Peter, 2026-11-13: "the standard
# limit"): during the free month, and between its end and the first charge.
ALPHA_UNPAID_CEILING_LEVEL = "standard"


def subscription_spend_limit_usd(user, config=None):
    """The monthly ceiling an account's subscription gives it, or None:
    for an account set by hand (its cap stays what it was) and for one
    whose subscription gives nothing. An alpha tester has the Standard
    level's ceiling until a first invoice is paid: during the month
    without a subscription, and with one started during the month (at any
    level) whose first payment has not gone through. The chosen level's
    ceiling applies from then."""
    if user is None or getattr(user, "plan_set_by_hand", True):
        return None
    alpha_unpaid = (getattr(user, "alpha_free_granted_at", None) is not None
                    and not getattr(user, "subscription_ever_paid", False))
    if getattr(user, "subscription_grants_access", False):
        if alpha_unpaid:
            return level_spend_limit_usd(ALPHA_UNPAID_CEILING_LEVEL, config)
        return level_spend_limit_usd(user.subscription_level, config)
    if getattr(user, "alpha_free_month_active", False):
        return level_spend_limit_usd(ALPHA_UNPAID_CEILING_LEVEL, config)
    return None


# ── The alpha free month (#438) ─────────────────────────────────────────
# Peter, 2026-11-12: alpha testers are "free for one month after the
# opening, then the discounted price"; 2026-11-13, on when the month
# starts: "at the beta release date I'll decide later". So it starts on
# one date for every tester, which the owner gives to
# `flask alpha-free-month --apply --start YYYY-MM-DD` (00:00 UTC that
# day), and ends ALPHA_FREE_MONTH_DAYS later, whether or not they visit.
# The command moves every approved account on the hand-set "alpha" plan
# to "free" and stores the dates on it. Before the start nothing changes
# for a tester: they keep the alpha plan's access (User.plan_set_by_hand).
# During the month they have everything without a card and may subscribe
# at any time, at the discounted price without a code; the first payment
# is due when the month ends. After it, without a subscription, the
# account is lapsed: reading, writing and export stay.
#
# Before the payment provider is live (A.225; Peter, 2026-12-21: "pls make
# it run without payments on and take a list of accounts for which it will
# apply"): the command runs whenever the Beta's rules apply, and --ids
# names the accounts. A month given then follows the rule of an invited
# person's free period (utils/free_period): nothing offers a way to pay,
# a month that ends while no payment can be taken stays open
# (User.alpha_free_month_kept_open), and the day payments go on it runs
# free_period.SWITCH_GRACE_DAYS more (User.alpha_free_unpaid,
# free_period.settle_when_payments_open).

# Stripe refuses a Checkout trial that ends less than 48 hours ahead (one
# hour of margin on top). A tester who subscribes in the month's last 49
# hours gets the rest of those hours free: the least Stripe allows for a
# trial; none at all after the end.
CHECKOUT_TRIAL_MIN = timedelta(hours=49)


def parse_start_date(raw):
    """The free month's start for "YYYY-MM-DD": 00:00 UTC that day, as a
    naive UTC datetime. Raises ValueError for anything else."""
    return datetime.strptime((raw or "").strip(), "%Y-%m-%d")


def free_month_dates(start, config=None):
    """(start, end) of the free month that starts at *start*."""
    cfg = _config(config)
    return start, start + timedelta(
        days=int(cfg.get("ALPHA_FREE_MONTH_DAYS") or 30))


def alpha_checkout_trial_end(user, config=None, now=None):
    """The trial a Checkout gives an alpha tester who subscribes during
    the free month: until the month ends (at least CHECKOUT_TRIAL_MIN
    ahead), so the first payment is due then. None once the month is
    over, or when the account used a trial already: a later subscription
    is charged at checkout. (Before the month starts a tester keeps the
    alpha plan's access, and Checkout refuses them as it refuses alpha.)"""
    if getattr(user, "subscription_trial_used", False):
        return None
    if not getattr(user, "alpha_free_month_active", False):
        return None
    now = now or datetime.utcnow()
    return max(user.alpha_free_until, now + CHECKOUT_TRIAL_MIN)


def alpha_paths(usernames=None, ids=None):
    """Every approved account on the hand-set "alpha" plan without the
    month (not an admin, not being deleted), on exactly one path, so that
    nobody keeps open-ended access silently and nobody loses an offer it
    was given (review of PR 916):

    * ``prepared``: prepared ahead of its owner and nobody has signed in
      to it (utils/prepared_accounts.is_prepared): to "free" without the
      month (#849, A.180);
    * ``invited``: it came in by its live invitation (utils/cohort.
      came_in_by_invitation: an account the founder prepared for it, or
      one made at the person's sign-in from the letter), on "alpha" only
      because it accepted while the Beta's rules were off: to "free",
      where its invitation's free period applies (the start dialog), not
      the month. The request gate makes the same move at its next request
      while the rules apply (cohort.leave_alpha_for_invitation);
    * ``month``: an alpha tester in use, also one that accepted an
      invitation after it was in use: the alpha testers' month, and its
      invitation gives no second period (the month is its free run,
      free_period.free_run_used);
    * ``left_out``: (account, why), changed by nobody, printed by the
      command for the admin to decide: one that started a free period
      already, and one that came in under the Beta's rules without an
      invitation (a "signup" period offered), whose "alpha" was set by
      hand later.

    *usernames* or *ids* (account ids) narrow the lists. Returns a dict of
    the four lists."""
    from backend.utils.cohort import came_in_by_invitation
    from backend.utils.prepared_accounts import is_prepared
    out = {"prepared": [], "invited": [], "month": [], "left_out": []}
    for u in _approved_alpha(usernames, ids):
        if is_prepared(u):
            out["prepared"].append(u)
        elif came_in_by_invitation(u):
            out["invited"].append(u)
        elif u.free_period_started_at is not None:
            out["left_out"].append((u, "it had a free period already; its "
                                       "\"alpha\" was set by hand after it"))
        elif u.free_period_source == "signup":
            out["left_out"].append((u, "it came in under the Beta's rules "
                                       "without an invitation; its "
                                       "\"alpha\" was set by hand"))
        else:
            out["month"].append(u)
    return out


def alpha_free_month_candidates(usernames=None):
    """Accounts the free month goes to (alpha_paths' ``month``): approved,
    not admins, on the hand-set "alpha" plan, not being deleted, not given
    it already, and used by someone before any invitation. Never an
    account that came in under the Beta's rules: a new account under the
    rules starts on "free" (models._default_plan), one that came in by an
    invitation while the rules were off gets its invitation's free period
    (``invited``), and one offered a period without an invitation is left
    out and printed (``left_out``). *usernames* narrows the list."""
    return alpha_paths(usernames)["month"]


def prepared_alpha_accounts(usernames=None):
    """The approved accounts on "alpha" prepared ahead of their owner that
    nobody has signed in to (utils/prepared_accounts.is_prepared): the
    alpha-month command moves them to "free" without the month (#849,
    A.180), so their owner's first sign-in is not full access for good."""
    return alpha_paths(usernames)["prepared"]


def invited_alpha_accounts(usernames=None):
    """alpha_paths' ``invited``: the command moves them to "free", where
    their invitation's free period applies."""
    return alpha_paths(usernames)["invited"]


def _approved_alpha(usernames=None, ids=None):
    from backend.models import User
    q = User.query.filter(User.approved.is_(True),
                          User.is_admin.isnot(True),
                          User.plan == "alpha",
                          User.deleted_at.is_(None),
                          User.alpha_free_granted_at.is_(None))
    if usernames:
        q = q.filter(User.username.in_(list(usernames)))
    if ids:
        q = q.filter(User.id.in_(list(ids)))
    return q.order_by(User.id).all()


def parse_ids(raw):
    """Account ids from "27,31, 33" (a comma list; spaces allowed), in the
    order given, each once. Raises ValueError for anything else, an empty
    list included."""
    ids = []
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit():
            raise ValueError(part)
        value = int(part)
        if value not in ids:
            ids.append(value)
    if not ids:
        raise ValueError(raw)
    return ids


def why_not_alpha_listed(user_id, paths, list_name="month"):
    """Why the account *user_id* is not on the alpha_paths list
    *list_name* (the alpha-month command's "month", or the same list for
    the waiting-list command): one plain clause, for the commands' --ids.
    *paths* is alpha_paths for those ids."""
    from backend.extensions import db
    from backend.models import User
    from backend.utils.approval import is_blocked
    user = db.session.get(User, user_id)
    if user is None:
        return "no account has this id"
    if user.is_admin:
        return "an admin account; the commands never change one"
    if user.deleted_at is not None:
        return "it is being deleted"
    if user.alpha_free_granted_at is not None:
        return "it has the alpha testers' month already"
    if getattr(user, "alpha_waitlisted_at", None) is not None:
        return ("it is on the Beta's waiting list already "
                "(flask alpha-to-waiting-list)")
    if user.plan != "alpha":
        return f"its plan is {user.plan}, not alpha"
    if is_blocked(user):
        return "it is blocked"
    if not user.approved:
        return "it is not approved: it waits for approval"
    for name, why in (("prepared", "prepared ahead of its owner and nobody "
                                   "has signed in to it: it leaves alpha "
                                   "for its own rule at the first sign-in"),
                      ("invited", "it came in by its invitation: its "
                                  "invitation's free period applies")):
        if name != list_name and user_id in {u.id for u in paths[name]}:
            return why
    for u, why in paths["left_out"]:
        if u.id == user_id:
            return why
    return "it is not on this list"


def current_free_month():
    """(start, end) of the free month the command gave, or None before it
    ran (or after a full --undo). Every tester has the same dates: the
    command refuses a second date (--change-date moves them all)."""
    from backend.models import User
    row = (User.query
           .filter(User.alpha_free_granted_at.isnot(None),
                   User.alpha_free_start.isnot(None),
                   User.alpha_free_until.isnot(None))
           .order_by(User.alpha_free_granted_at.desc(), User.id.desc())
           .first())
    return (row.alpha_free_start, row.alpha_free_until) if row else None


def convert_if_alpha(user, config=None, now=None, was_waiting=False):
    """Once the free month has been given, an account that comes in on
    the "alpha" plan later (approved after a wait, or restored from a
    deletion it was waiting on when the command ran) gets the same month,
    with the same dates, as the command would have given it. Does not
    commit: the caller's change and this go together. Returns True when
    it converted the account.

    *was_waiting*: the admin's Activate let in an account that was never
    approved (utils/approval.never_approved, asked before the approval),
    so it never used Loore. With COHORT_V1 on and the Beta's rules
    applying it is no alpha tester (Peter, 2026-12-14: whoever the admin lets in from the waiting
    list gets the free period without a card): it leaves "alpha" for
    "free" without the month, as the gate's let_in does, and is offered
    the free period (utils/free_period.offer_to_uninvited; its letter's
    rule if it has one). This replaces the month of #438 for that case
    only; an account approved before (an alpha tester, one deactivated
    and activated again) keeps its rule. Asks whether the Beta's rules
    apply (the month itself exists only once the alpha-month command gave
    it).

    Once the waiting-list command moved the other alpha accounts (A.225;
    Peter, 2026-12-21: "make all other alpha accounts Beta, but on waiting
    list"), the month went to the accounts the owner named, and such a late
    account (unblocked, restored from a deletion, found by an invitation
    for its X handle) joins the waiting list instead, as the command
    would have put it (utils/alpha_waiting_list.put_on). Not one the
    admin's Activate lets in from the waiting for approval
    (*was_waiting*): that keeps its rule above."""
    if user is None or not beta_rules_apply(config):
        return False
    if (user.plan != "alpha" or not user.approved or user.is_admin
            or user.deleted_at is not None
            or user.alpha_free_granted_at is not None):
        return False
    # An account prepared ahead of its owner that nobody has signed in to
    # is no alpha tester: it leaves "alpha" without the month (#849,
    # A.180; utils/prepared_accounts.leave_alpha).
    from backend.utils.prepared_accounts import leave_alpha
    if leave_alpha(user, config):
        return False
    if was_waiting:
        from backend.utils.free_period import periods_without_letter
        if periods_without_letter(config):
            user.plan = "free"
            return False
    from backend.utils import alpha_waiting_list
    if not was_waiting and alpha_waiting_list.given():
        alpha_waiting_list.put_on(user, now)
        return False
    month = current_free_month()
    if month is None:
        return False
    user.plan = "free"
    user.alpha_free_granted_at = now or datetime.utcnow()
    user.alpha_free_start, user.alpha_free_until = month
    user.alpha_free_unpaid = month_unpaid_mark(config)
    return True


def alpha_testers(usernames=None, ids=None):
    """Accounts given the free month already (*usernames* or *ids*
    narrow)."""
    from backend.models import User
    q = User.query.filter(User.alpha_free_granted_at.isnot(None))
    if usernames:
        q = q.filter(User.username.in_(list(usernames)))
    if ids:
        q = q.filter(User.id.in_(list(ids)))
    return q.order_by(User.id).all()


def month_unpaid_mark(config=None):
    """User.alpha_free_unpaid for a month given, moved or copied now: True
    while no payment can be taken, so the day payments go on it gets the
    switch's days (free_period.settle_when_payments_open); None with
    payments on."""
    return None if payments_enabled(config) else True


def grant_alpha_free_month(users, start, config=None, now=None):
    """Move *users* from "alpha" to "free" with the free month from
    *start* (naive UTC). Commits. Returns how many changed."""
    from backend.extensions import db
    now = now or datetime.utcnow()
    begin, end = free_month_dates(start, config)
    unpaid = month_unpaid_mark(config)
    for user in users:
        user.plan = "free"
        user.alpha_free_granted_at = now
        user.alpha_free_start = begin
        user.alpha_free_until = end
        user.alpha_free_unpaid = unpaid
    db.session.commit()
    return len(users)


def move_alpha_free_month(users, start, config=None):
    """Give *users* (every alpha tester) the free month from *start*
    instead. Their plan and anything they subscribed stay as they are.
    Commits. Returns how many changed."""
    from backend.extensions import db
    begin, end = free_month_dates(start, config)
    unpaid = month_unpaid_mark(config)
    for user in users:
        user.alpha_free_start = begin
        user.alpha_free_until = end
        if unpaid:
            user.alpha_free_unpaid = True
    db.session.commit()
    return len(users)


def undo_alpha_free_month(usernames=None, ids=None):
    """Put alpha testers back on the hand-set "alpha" plan and forget
    their free month. Left as they are: an account whose plan was changed
    since (an admin's choice), and one with a live subscription (it would
    keep being charged for what "alpha" gives free; cancel it first).
    Commits. Returns (how many changed, [(username, why skipped)])."""
    from backend.extensions import db
    from backend.models import SUBSCRIPTION_GRANTING_STATUSES
    done, skipped = 0, []
    for user in alpha_testers(usernames, ids):
        if user.plan != "free":
            skipped.append((user.username, f"its plan is {user.plan} now"))
            continue
        if user.subscription_status in SUBSCRIPTION_GRANTING_STATUSES:
            skipped.append((user.username, "it has a live subscription"))
            continue
        user.plan = "alpha"
        user.alpha_free_granted_at = None
        user.alpha_free_start = None
        user.alpha_free_until = None
        user.alpha_free_unpaid = None
        done += 1
    db.session.commit()
    return done, skipped


def checkout_levels(user):
    """The levels the account may choose without a code: an alpha tester
    has the discounted one too, first."""
    if getattr(user, "is_alpha_tester", False):
        return ("discounted",) + OFFERED_LEVELS
    return OFFERED_LEVELS


def level_price_cents(level, config=None):
    cfg = _config(config)
    return int(cfg.get(f"SUBSCRIPTION_PRICE_CENTS_{level.upper()}") or 0)


# The public pricing page (/pricing on the web; Peter, 2026-12-11: "only
# the public pricing page is needed and the link on the dialog"). Its one
# route answers everyone, signed out or in, approved or not, with or
# without access: the app's gates let it through (open_without_
# subscription above, create_app's block_unapproved_users).
PRICING_PATH = "/api/pricing"


def is_pricing_request(method, path):
    return method == "GET" and (path.rstrip("/") or "/") == PRICING_PATH


def public_prices(config=None):
    """What the public pricing page shows: the levels anyone may choose
    without a code, their monthly amounts before tax and their currency,
    the free days and the address to ask for a lower price. And which
    kinds of free days this server gives, so the page says only what is
    true here: ``letters`` (COHORT_V1: the free period, with no card, for
    an invited person and, once let in, for a person without a letter)
    and ``open_sign_up`` (UNINVITED_FREE_PERIOD: a person without a letter
    is let in at sign-up and gets the free days then; off, they join the
    waiting list first; utils/free_period.open_sign_up).
    ``payments_open``: whether a payment can be taken now
    (payments_enabled): before the payment provider is live the page says
    that subscriptions are not open yet instead of where to pay.
    ``free_days``: the free period's default length
    (SUBSCRIPTION_TRIAL_DAYS) while there are free periods (COHORT_V1),
    else 0: no checkout carries trial days (Peter, 2026-12-14), so a
    server without letters gives no free days.
    The same answer for everyone: nothing of any account. ``levels`` are
    the two offered levels. The reduced (discounted) price is shown on the
    pricing page (Peter, 2026-12-21), as the separate key
    ``reduced_amount_cents``; it is still opened only by a code."""
    from backend.utils.free_period import open_sign_up
    cfg = _config(config)
    letters = bool(cfg.get("COHORT_V1"))
    return {
        "currency": (cfg.get("SUBSCRIPTION_CURRENCY") or "usd").lower(),
        "levels": [{"level": level,
                    "amount_cents": level_price_cents(level, cfg)}
                   for level in OFFERED_LEVELS],
        "reduced_amount_cents": level_price_cents("discounted", cfg),
        "free_days": (int(cfg.get("SUBSCRIPTION_TRIAL_DAYS") or 0)
                      if letters else 0),
        "contact_email": cfg.get("SUBSCRIPTION_CONTACT_EMAIL"),
        "letters": letters,
        "open_sign_up": bool(open_sign_up(cfg)),
        "payments_open": payments_enabled(cfg),
    }


def subscription_state(user, config=None):
    """The account's subscription as the clients show it (web Settings,
    iPhone Settings). Ids and payment details stay on the server."""
    cfg = _config(config)
    state = access_state(user, cfg)
    alpha = bool(user.is_alpha_tester)
    from backend.utils.alpha_waiting_list import (
        WAITING_LIST_MESSAGE, on_waiting_list)
    waiting = on_waiting_list(user, cfg)
    return {
        # "set_by_hand" (also admins), "active", "lapsed", "none".
        "state": "set_by_hand" if state == "full" else state,
        "level": user.subscription_level,
        "status": user.subscription_status or "none",
        "current_period_end": iso_utc(user.subscription_period_end),
        "trial_end": iso_utc(user.subscription_trial_end),
        "cancel_at_period_end": bool(user.subscription_cancel_at_period_end),
        # No checkout carries trial days (Peter, 2026-12-14: "we decided
        # against card before the free period"; stripe_billing.
        # checkout_session_params): always False, kept for clients that
        # read it (the web and older iPhone builds show "The first N days
        # are free" only when it is True).
        "trial_available": False,
        "trial_days": int(cfg.get("SUBSCRIPTION_TRIAL_DAYS") or 0),
        # A trial was cancelled because its card had one on another
        # account (#697): the page says so, and that a subscription
        # without a trial is possible.
        "trial_card_refused": bool(user.subscription_trial_card_refused_at),
        # The alpha free month: whether this is an alpha tester, when the
        # month starts and ends (one date for every tester), whether it is
        # still to come (the alpha plan's access until then) or runs.
        "alpha_tester": alpha,
        "free_month_upcoming": bool(user.alpha_free_month_upcoming),
        "free_month_active": bool(user.alpha_free_month_active),
        "free_month_start": iso_utc(user.alpha_free_start) if alpha else None,
        "free_month_until": iso_utc(user.alpha_free_until) if alpha else None,
        # The month ended while no payment can be taken: the account stays
        # open until payments go on (A.225; ``free_month_active`` is true
        # then too, so older clients show nothing paused).
        "free_month_kept_open": bool(user.alpha_free_month_kept_open),
        # On the Beta's waiting list (A.225): the clients show
        # ``waiting_list_message`` where the subscription's state is, and
        # nothing to choose or buy.
        "waiting_list": waiting,
        "waiting_list_message": WAITING_LIST_MESSAGE if waiting else None,
        "plan_set_by_hand": bool(user.plan_set_by_hand),
        "ai_replies": ai_replies_allowed(user, cfg),
        # Live at Stripe (it renews) but giving nothing: a failed payment
        # past its grace days, or withdrawn after a dispute or a refund.
        "access": bool(user.subscription_grants_access),
        "has_customer": bool(user.stripe_customer_id),
    }


def user_payload_fields(user, config=None):
    """Extra fields of the signed-in user while the Beta's rules apply;
    none while they are off, so the payload is exactly what it was.

    ``payments_enabled`` keeps its name, which installed iPhone builds
    read: it says that the Beta's rules apply (the subscription's state,
    the gate, the subscribe screen). ``payments_open`` says whether a
    payment can be taken now: false before the payment provider is live,
    and then no client offers a way to pay."""
    if not beta_rules_apply(config):
        return {}
    from backend.utils.referrals import referrals_enabled
    return {
        "payments_enabled": True,
        "payments_open": payments_enabled(config),
        "subscription": subscription_state(user, config),
        # The invite link on the Account page (#439).
        "referrals_enabled": referrals_enabled(config),
    }
