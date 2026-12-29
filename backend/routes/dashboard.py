import logging
from datetime import datetime, timedelta, timezone
from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from sqlalchemy.exc import IntegrityError
from backend.models import User, UserProfile
from backend.extensions import db
from backend.utils.email import (
    is_valid_email, send_email_change_email, send_email_changed_notice,
    send_email_in_use_notice,
)
from backend.utils.magic_link import (
    email_change_expiry_seconds, generate_email_change_token,
    verify_email_change_token, hash_token,
)
from backend.utils.share_looks import user_fields as share_suggest_fields
from backend.utils.timefmt import iso_utc, is_valid_timezone
from backend.utils.privacy import (
    VALID_PRIVACY_LEVELS, VALID_AI_USAGE, shown_ai_usage,
)
from backend.routes.terms import CURRENT_TERMS_VERSION
from backend.utils.reserved_usernames import validate_username
from backend.utils.spend import spend_cap_payload, user_is_capped
from backend.utils.subscriptions import user_payload_fields
from backend.utils.public_status import beta_wording
from backend.utils.approval import (
    counts_as_approved as approval_counts_as_approved,
    user_payload_fields as approval_payload_fields)
from backend.utils.llm_nodes import effective_preferred_model, is_chat_model
from backend.utils.own_entries import has_own_entries
from backend.utils.own_tweets import offered_handle as own_tweets_offered_handle
from backend.utils.user_purge import deletion_status
from backend.utils.account_deletion import account_deletion_info
from backend.utils.glean import glean_user_fields
from backend.utils.introduction_jobs import introductions_user_fields
from backend.utils.circles import circles_user_fields
from backend.utils.year_page import user_fields as year_user_fields
from backend.utils.cohort import user_fields as cohort_user_fields
from backend.utils.fix_requests import user_fields as fix_request_fields
from backend.utils.free_period import user_fields as free_period_user_fields
from backend.utils.live_call import live_call_user_fields
from backend.utils.news_glean import news_glean_available
from backend.utils.own_home import user_fields as own_home_user_fields
from backend.utils.glean_sources import (
    parse_source as parse_glean_source, parse_ticked as parse_glean_ticked,
    user_fields as glean_source_fields)
from backend.utils.profile_providers import (
    both_providers_answer, both_providers_ask, profile_provider,
    search_kept_to_provider, set_both_providers)
from backend.utils.prefill_offer import (
    empty_notice, ensure_check, mark_empty_notice_seen,
    mark_prepared_notice_seen, offer_payload as prefill_offer_payload,
    on_yes as on_prefill_yes, prefill_refused, prepared_notice)

logger = logging.getLogger(__name__)
dashboard_bp = Blueprint("dashboard_bp", __name__)


def _terms_up_to_date(user):
    if user.accepted_terms_version != CURRENT_TERMS_VERSION:
        return False
    if user.deactivated_at and (
        not user.accepted_terms_at or user.deactivated_at > user.accepted_terms_at
    ):
        return False
    return True

def get_latest_profile(user):
    """Get the most recent profile for a user, or None if no profile exists."""
    # A large build's windows and groups are never shown: the previous
    # profile stays until the build's final merge (#545).
    from backend.utils.profile_edits import waiting_ids
    from backend.utils.profile_versions import current_profile_query
    profile = current_profile_query(user.id).first()
    if profile:
        return {
            "id": profile.id,
            "content": profile.get_content(),
            "generated_by": profile.generated_by,
            "tokens_used": profile.tokens_used,
            "created_at": iso_utc(profile.created_at),
            "source_tokens_used": profile.source_tokens_used,
            "source_origin_stats": profile.source_origin_stats,
            "source_data_cutoff": (
                iso_utc(profile.source_data_cutoff)
            ),
            "generation_type": profile.generation_type,
            # An edit of the user's is not in this text and waits to be
            # merged into it (#619): the page says so.
            "edits_waiting": bool(waiting_ids(user)),
            # Whether this profile has generated TTS audio — drives the
            # "regenerate audio?" edit prompt (#66), and the speaker plays
            # it whatever the AI usage.
            "has_tts": bool(profile.audio_tts_url),
            # No new speech where AI may not read the version (POST
            # /profile/<id>/tts refuses it: speech_allowed); the speaker is
            # off only when nothing is stored either.
            "ai_usage": shown_ai_usage(profile),  # #689
        }
    return None


def _serialize_current_user():
    """The signed-in user as the client holds it. GET /dashboard/ and
    PUT /dashboard/user both answer with this: the client replaces its
    whole user with either reply, so a field only one of them carried
    would vanish from the page after the other (the Account page lost
    its deletion state after any settings change)."""
    voice_mode_enabled = current_user.has_voice_mode
    spend_blocked = user_is_capped(current_user)
    cap = spend_cap_payload(current_user) if spend_blocked else {}
    return {
        "id": current_user.id,
        "username": current_user.username,
        "accepted_terms_at": iso_utc(current_user.accepted_terms_at),
        "terms_up_to_date": _terms_up_to_date(current_user),
        # `approved`; payments off, an account the gate let in by itself
        # while they were on reads as waiting (#697).
        "approved": approval_counts_as_approved(current_user),
        "email": current_user.email,
        "is_admin": current_user.is_admin,
        "plan": current_user.plan,
        "voice_mode_enabled": voice_mode_enabled,
        "craft_mode": current_user.craft_mode,
        "preferred_model": effective_preferred_model(current_user),
        "profile_generation_task_id": current_user.profile_generation_task_id,
        # Batch-pipeline builds set no task id (#258); the watcher starts
        # polling /export/profile-progress on either flag.
        "profile_batch_pending": bool(current_user.profile_batch_pending),
        # A pre-fill load's final merge still running after the person was
        # let in (#731): the watcher follows it as it follows a build, and
        # gives the usual notice when its version lands.
        "profile_merge_pending": _late_merge_pending(current_user.id),
        "default_privacy_level": current_user.default_privacy_level,
        "default_ai_usage": current_user.default_ai_usage,
        "twitter_login": bool(current_user.twitter_id),
        "twitter_handle": current_user.twitter_handle,
        # The X account Loore knows is the person's (an X sign-in, Connect
        # X or the X bookmarks connection; utils/own_tweets): the Import
        # page offers its tweets from the Community Archive, and References
        # asks before saving them as references. Null: no such account.
        "own_tweets_handle": own_tweets_offered_handle(current_user),
        "pending_email": current_user.pending_email,
        "pending_email_expired": _pending_email_expired(current_user),
        "prefill_consent": current_user.prefill_consent,
        "prefilled_handle": current_user.prefilled_handle,
        # False until the user has written an entry in Loore (imports
        # and LLM replies don't count): the homepage, Voice and Text
        # screens ask the welcome question until then (#391).
        "has_own_entries": has_own_entries(current_user.id),
        "timezone": current_user.timezone or "UTC",
        # Lets the client block cost actions (e.g. starting a long voice
        # recording) up front instead of after the fact (issue #85).
        "spend_blocked": spend_blocked,
        # The date (UTC) a capped user's limit lifts: the first of next
        # month, or later while a carry over a whole month's limit holds
        # the cap (#594). Null when not capped, and for a cap only the
        # first payment lifts (#438: the trial's, the free month's), which
        # alone adds spend_cap_lifts_with_payment: true (payments off: the
        # key never appears).
        "spend_cap_lifts_on": cap.get("lifts_on"),
        **({"spend_cap_lifts_with_payment": True}
           if cap.get("lifts_with_payment") else {}),
        # A first-letters free period's ceiling (COHORT_V1): no payment
        # lifts it; the sentence says whom to write to.
        **({"spend_cap_lifts_with_founder": True,
            "spend_cap_message": cap.get("message")}
           if cap.get("lifts_with_founder") else {}),
        # Public side (#228): enabled = deployed (env) AND the user's
        # own opt-in — every frontend surface keys off this. available
        # = deployed only; it decides whether Account shows the toggle.
        "share_v1_enabled": bool(
            current_app.config.get("SHARE_V1", False)
            and current_user.public_sharing_enabled),
        "share_v1_available": bool(
            current_app.config.get("SHARE_V1", False)),
        "public_sharing_enabled": bool(
            current_user.public_sharing_enabled),
        # Share suggestions (SHARE_SUGGEST_V1): whether the account has
        # them; no key while the switch is off.
        **share_suggest_fields(current_user),
        # Saved external references (#208/#329): available = the env
        # killswitch is on (decides whether Account shows the toggle);
        # enabled = the user's own opt-in. Own-archive search is on for
        # everyone under the same killswitch and has no toggle.
        "external_content_available": bool(
            current_app.config.get("SEMANTIC_SEARCH_AGENTIC", True)),
        "external_content_enabled": bool(
            current_user.external_content_enabled),
        # The clipper's Chrome Web Store page (CLIPPER_WEB_STORE_URL),
        # "" while it is not in the store: the References page's clipper
        # card links to it, or says it is not there yet.
        "clipper_web_store_url": current_app.config.get(
            "CLIPPER_WEB_STORE_URL") or "",
        # Glean (#435): available = inside the rollout gate (Account
        # shows the switch); enabled = the switch's effective value,
        # which every Glean card and button keys off.
        **glean_user_fields(current_user),
        # Introductions (INTRODUCTIONS_V1): whether the account has them;
        # no key while the switch is off.
        **introductions_user_fields(current_user),
        # Circles: every Circles screen and the Circles choice in the
        # pickers key off this (CIRCLES_V1 / CIRCLES_USER_IDS; no key while
        # both are off).
        **circles_user_fields(current_user),
        # The news glean (NEWS_GLEAN_V1): true where the switch is on, for
        # an admin, and with NEWS_GLEAN_FOR_ALL for every account inside
        # Glean's rollout gate (news_glean.source_granted).
        "news_glean_available": news_glean_available(current_user),
        # A live voice call with Loore (LIVE_CALL_V1, docs/LIVE-CALL.md;
        # no key while the switch is off).
        **live_call_user_fields(current_user),
        # Glean's sources (NEWS_GLEAN_V1): the enabled ones, the chosen
        # one and the Account page's tick boxes; none of it with the
        # experiment off (utils/glean_sources.py).
        **glean_source_fields(current_user),
        # Their own Home page (OWN_HOME_V1; no key while it is off):
        # whether Home shows it.
        **own_home_user_fields(current_user, current_app.config),
        # What the person asked for (FIX_REQUESTS_V1 only; no key while it
        # is off): whether the menu shows it.
        **fix_request_fields(current_user),
        # First letters (COHORT_V1 only; no key while it is off): the
        # person's own letter link and the profile banner's state.
        **cohort_user_fields(current_user),
        # The free period that starts per person (#849; COHORT_V1 only,
        # no key while it is off): null, or its state, days, start, end,
        # whether it ends soon, and the price the web dialog names.
        **free_period_user_fields(current_user),
        # Your year (YEAR_V1; no key while it is off): the menu's item, and
        # Home's line between 26 December and 15 January.
        **year_user_fields(current_user),
        # Both providers for background tasks (#599): the user's answer
        # (null: never answered), the provider a no keeps them to, and
        # where the client asks now (profile_providers.both_providers_ask).
        "profile_both_providers": both_providers_answer(current_user),
        "profile_both_providers_answered_at": iso_utc(
            current_user.profile_both_providers_answered_at),
        "profile_provider": profile_provider(current_user),
        "ask_both_providers": both_providers_ask(current_user),
        # Search by meaning is off for an account that keeps to a
        # provider other than the embedding model's: that provider's
        # id, else null.
        "search_kept_to_provider": search_kept_to_provider(current_user),
        # "Delete all my content" (#268): a scheduled deletion shows
        # its date and a way to cancel on every page.
        "data_deletion": deletion_status(current_user.id),
        # "Delete my account" (#269): the numbers the Account page
        # states, and why the account cannot be deleted, if it can't.
        "account_deletion": account_deletion_info(current_user),
        # A pre-fill bundle load into this account (#698), or the fetch of
        # the person's tweets from the Community Archive after their Yes
        # (A.202): "preparing" while it runs, so the screens say
        # "Preparing your starting point…" until it is ready (or
        # waited_out). Null when there is none.
        "starting_point": _starting_point(current_user),
        # Whether to ask "Your public tweets are in the Community Archive"
        # and with which words (A.202): null, {"state": "checking"} for a
        # few seconds while Loore looks, or {"state": "ask", "kind",
        # "profile", "intentions"}. Asked only when material was found.
        "prefill_offer": prefill_offer_payload(current_user),
        # A Yes that did not load the prepared material because the
        # account holds writing of its own: "own_writing", else null.
        "prefill_refused": prefill_refused(current_user),
        # Home tells an account with no entries, once, that it is new and
        # empty and where to import what the person already wrote.
        "empty_account_notice": empty_notice(current_user),
        # Home tells an account Loore prepared ahead of its owner, whose
        # owner got no letter, once, that Loore started it from their
        # public tweets and how to remove them (Peter, 2026-12-15): null,
        # or {"profile", "intentions"}, which pick the sentence.
        "prepared_account_notice": prepared_notice(current_user),
        # The Beta's wording (BETA_WORDING): the Welcome page says Beta
        # instead of alpha. The same for every account; pages shown
        # before sign-in read it from GET /api/public/status.
        "beta_wording": beta_wording(),
        # Payments (#438), only while the Beta's rules apply
        # (PAYMENTS_ENABLED, or FREE_PERIODS_ENABLED before the payment
        # provider is live): payments_enabled (the rules apply; the name
        # installed iPhone builds read), payments_open (a payment can be
        # taken now) and the subscription's state (level, status, dates,
        # whether AI replies are on). Off: no key at all.
        **user_payload_fields(current_user),
        # Payments on (#697): account_blocked, whether the admin blocked
        # it. Off: no key.
        **approval_payload_fields(current_user),
    }


def _starting_point(user):
    from backend.utils.prefill_offer import starting_point
    return starting_point(user)


def _late_merge_pending(user_id):
    from backend.utils.prefill_bundle_merge import late_merge
    return late_merge(user_id) is not None


@dashboard_bp.route("/starting-point", methods=["GET"])
@login_required
def get_starting_point():
    """The state of the pre-fill bundle load into the signed-in account
    (#698), or of the fetch of the person's tweets (A.202), polled by
    "Preparing your starting point…": {"starting_point": null | {"status":
    "checking" | "preparing" | "ready" | "failed", "done", "total", "kind",
    "waited_out", "profile_later"}, "approved", "prefill_refused"}.
    Counts only."""
    # "approved" as GET /api/dashboard says it (#697: an account the gate
    # let in while payments were on waits again once they are off).
    return jsonify({"starting_point": _starting_point(current_user),
                    "approved": approval_counts_as_approved(current_user),
                    "prefill_refused": prefill_refused(current_user)}), 200


@dashboard_bp.route("/empty-notice", methods=["POST"])
@login_required
def empty_notice_seen():
    """Home showed "Your Loore is new and empty." (A.202): it is not shown
    again. Answers with the user."""
    mark_empty_notice_seen(current_user)
    return jsonify({"user": _serialize_current_user()}), 200


@dashboard_bp.route("/prepared-notice", methods=["POST"])
@login_required
def prepared_notice_seen():
    """Home showed "Loore started your account from your public tweets…"
    (Peter, 2026-12-15): it is not shown again. Answers with the user."""
    mark_prepared_notice_seen(current_user)
    return jsonify({"user": _serialize_current_user()}), 200


# The signed-in user's own dashboard: who they are, and their newest profile
# version. Both clients call it on every app load (web UserContext, iPhone
# AppState) and read only `user`: they send ?profile=0, which leaves out
# `latest_profile`, so an app load decrypts nothing. The Profile page calls
# without it and reads `latest_profile` (older iPhone builds call without it
# everywhere, so the profile stays the default). It lists no thread cards:
# no client showed them, and each card's preview was one decryption per call
# (#481). The Log (GET /api/log) lists the threads.
@dashboard_bp.route("/", methods=["GET"])
@login_required
def get_dashboard():
    # The person's visit after their account was held as spam (#732): a
    # pre-fill bundle load the hold stopped, or their Yes it kept, goes on
    # now, so the payload below already says "checking" or "preparing".
    # Nothing for an account with no Yes or no X id; never fails.
    from backend.utils.prefill_bundle_load import resume_after_hold
    resume_after_hold(current_user)
    # Before the person is asked whether to fill their account from their
    # tweets (A.202): what exists for their X id, looked up in the
    # background once (an account that signed in before this check
    # existed, a Connect X, a check that failed). Never fails.
    ensure_check(current_user)
    dashboard = {
        "user": _serialize_current_user(),
    }
    # Payments on (#438): an account not let in yet reads nothing, its
    # profile included.
    from backend.utils.subscriptions import access_state
    if request.args.get("profile") != "0" and \
            access_state(current_user) != "none":
        dashboard["latest_profile"] = get_latest_profile(current_user)
    return jsonify(dashboard), 200


def _json_object():
    """The request's JSON body when it is an object, else {} — a body of
    "hello" or [1, 2] is valid JSON and has no .get()."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _pending_email_expired(user):
    """True when a pending change's link can no longer be confirmed, so the
    UI offers a new link instead of "open the one we sent"."""
    return bool(user.pending_email) and (
        user.email_change_expires_at is None
        or user.email_change_expires_at <= datetime.utcnow())


def _clear_pending_email(user):
    user.pending_email = None
    user.email_change_token_hash = None
    user.email_change_expires_at = None


def _email_state(user):
    return {
        "email": user.email,
        "pending_email": user.pending_email,
        "pending_email_expired": _pending_email_expired(user),
    }


@dashboard_bp.route("/email", methods=["POST"])
@login_required
def request_email_change():
    """Start an email change / add (#260): send a confirmation link to the
    NEW address. Nothing binds until that link is confirmed from inside
    this account (confirm_email_change below); until then the address sits
    in `pending_email` so the UI can say "check your inbox".

    An address that already signs in to ANOTHER account gets the same
    response and the same pending state, but no usable link: the mail that
    goes out tells the inbox's owner the address is in use. Answering "in
    use" here would let any logged-in user test which addresses have
    accounts, which /auth/magic-link/send takes care not to reveal."""
    raw = _json_object().get("email")
    new_email = raw.strip().lower() if isinstance(raw, str) else ""
    if not is_valid_email(new_email):
        return jsonify({"error": "Please enter a valid email address."}), 400
    if current_user.email and current_user.email.lower() == new_email:
        return jsonify({"error": "That is already your email address."}), 400
    taken = User.query.filter(db.func.lower(User.email) == new_email,
                              User.id != current_user.id).first() is not None
    # Limits (utils/send_limits.py). The account's and the client's say
    # nothing about the address; over the address's own, nothing is sent
    # and the answer is the one a sent link gets.
    from backend.utils import send_limits
    account = None
    if send_limits.client_may_ask("email-change", request.remote_addr):
        account = send_limits.claim_account("email-change", current_user.id)
    if account is None:
        logger.info("Email change request of user %s over the account or "
                    "client limit", current_user.id)
        return jsonify({"error": send_limits.WAIT_MESSAGE}), 429
    address = send_limits.claim_address("email-change", new_email)
    if address is None:
        # Nothing is sent, so the account's count is given back too.
        send_limits.release(account)
        logger.info("Email change link for user %s not sent: the address's "
                    "limit is reached", current_user.id)
        _pending_without_link(new_email)
        return _email_change_sent_answer(new_email)

    # Persist first, send second: a delivered link always has its hash on
    # the row. A failed send puts back whatever was pending before, so it
    # leaves no "pending" address the user never got a link for and keeps
    # an earlier link working.
    previous = (current_user.pending_email,
                current_user.email_change_token_hash,
                current_user.email_change_expires_at)
    lifetime = email_change_expiry_seconds()
    token = generate_email_change_token(current_user.id, new_email)
    current_user.pending_email = new_email
    current_user.email_change_token_hash = None if taken else hash_token(token)
    current_user.email_change_expires_at = (
        datetime.utcnow() + timedelta(seconds=lifetime))
    db.session.commit()
    try:
        if taken:
            send_email_in_use_notice(new_email)
        else:
            frontend_url = current_app.config.get("FRONTEND_URL", "").rstrip("/")
            send_email_change_email(
                new_email, f"{frontend_url}/confirm-email?token={token}",
                lifetime)
    except Exception:
        # Nothing went out: the counts are given back.
        send_limits.release(account, address)
        # Unless another request (a second tab) replaced ours while the
        # send ran: its link is out, and restoring over it would void it.
        ours = (new_email, None if taken else hash_token(token))
        if (current_user.pending_email,
                current_user.email_change_token_hash) == ours:
            (current_user.pending_email,
             current_user.email_change_token_hash,
             current_user.email_change_expires_at) = previous
            db.session.commit()
        return jsonify({"error": "Could not send the confirmation email. "
                                 "Please try again."}), 502
    return _email_change_sent_answer(new_email)


def _pending_without_link(new_email):
    """Over the address's limit: *new_email* is pending as a sent one would
    be, but no link went out. As for a taken address, the pending state
    has no usable link; a link already out for this address stays as it
    was."""
    if (current_user.pending_email == new_email
            and not _pending_email_expired(current_user)):
        return
    current_user.pending_email = new_email
    current_user.email_change_token_hash = None
    current_user.email_change_expires_at = datetime.utcnow() + timedelta(
        seconds=email_change_expiry_seconds())
    db.session.commit()


def _email_change_sent_answer(new_email):
    """The answer to an email change that is not refused for the account
    or its client: the address taken or not, the link sent or not (the
    address's limit)."""
    return jsonify({
        "message": f"Confirmation link sent to {new_email}. The address "
                   "becomes yours once you confirm it.",
        **_email_state(current_user),
    }), 200


_LINK_INVALID = ("That confirmation link is invalid or has expired. "
                 "Request a new one.")


@dashboard_bp.route("/email/confirm", methods=["POST"])
@login_required
def confirm_email_change():
    """Bind the pending address (#260). Body: {"token"} from the link mailed
    to the new address.

    The token only counts inside a session of the account that asked for
    the change, and opening it never signs anyone in. The link alone must
    not be enough: a mistyped address would hand the account to whoever
    received the mail, and a request for someone else's address would walk
    that person into the requester's account. A POST from the signed-in app
    rather than a GET on the link, so mail scanners and link previews that
    fetch the URL change nothing."""
    token = _json_object().get("token")
    payload = (verify_email_change_token(token)
               if isinstance(token, str) and token else None)
    if payload is None:
        return jsonify({"error": _LINK_INVALID,
                        "reason": "invalid_or_expired"}), 400
    if payload["user_id"] != current_user.id:
        return jsonify({
            "error": "This confirmation link was requested from a different "
                     "Loore account. Sign in to that account to use it.",
            "reason": "other_account"}), 403
    new_email = payload["email"]
    if (current_user.email or "").lower() == new_email:
        # A second click or a double submit: already done, say so again
        # rather than "invalid".
        return jsonify({"message": "Email confirmed.",
                        **_email_state(current_user)}), 200
    if (current_user.email_change_token_hash != hash_token(token)
            or (current_user.pending_email or "").lower() != new_email
            or _pending_email_expired(current_user)):
        # Superseded by a newer request, cancelled, or replaced by an admin.
        return jsonify({"error": _LINK_INVALID,
                        "reason": "invalid_or_expired"}), 400

    taken_error = jsonify({
        "error": "That email was claimed by another account before you "
                 "confirmed it.",
        "reason": "taken"})
    if User.query.filter(db.func.lower(User.email) == new_email,
                         User.id != current_user.id).first():
        _clear_pending_email(current_user)
        db.session.commit()
        return taken_error, 409
    user_id = current_user.id
    old_email = current_user.email
    current_user.email = new_email
    _clear_pending_email(current_user)
    # Sign-in links sent to either address were sent for another holder
    # (or none): they stop working (utils/sign_in_links.py).
    from backend.utils.sign_in_links import withdraw_links
    withdraw_links(old_email, new_email)
    # The address that signed in to the account until now no longer does:
    # every sign-in made with it, or anywhere else, ends with the change;
    # this browser, which confirmed it, signs in again below (A.153). An
    # address added to an account that had none replaces nothing.
    from backend.utils import session_tokens
    if old_email:
        session_tokens.rotate(current_user._get_current_object(),
                              commit=False)
    try:
        db.session.commit()
    except IntegrityError:
        # Another account took the address between the check and the
        # commit (two pending changes confirmed at once, or a magic-link
        # signup for it): the unique constraint decides.
        db.session.rollback()
        user = User.query.get(user_id)
        _clear_pending_email(user)
        db.session.commit()
        return taken_error, 409
    session_tokens.keep_this_browser(current_user._get_current_object())
    logger.info("User %s bound a confirmed email (had one before: %s)",
                user_id, bool(old_email))
    if old_email and old_email.lower() != new_email:
        send_email_changed_notice(old_email, new_email)
    return jsonify({"message": "Email confirmed.",
                    **_email_state(current_user)}), 200


@dashboard_bp.route("/email/pending", methods=["DELETE"])
@login_required
def cancel_email_change():
    """Cancel a pending change (#260). Its own route, and it never touches
    the bound email: with one DELETE deciding by server state, "Cancel" in
    a tab that still showed a change already confirmed elsewhere removed
    the account's real address."""
    _clear_pending_email(current_user)
    db.session.commit()
    return jsonify({"message": "Pending email change cancelled.",
                    **_email_state(current_user)}), 200


@dashboard_bp.route("/email", methods=["DELETE"])
@login_required
def remove_email():
    """Drop the account's email (#260). Only allowed when the account keeps
    another way in (Sign in with X) — otherwise it would lock the user
    out."""
    only_way_in = jsonify({"error": "This email is your only way to sign in. "
                                    "Add another address first."}), 400
    if not current_user.twitter_id:
        return only_way_in
    # Conditional on the X login still being there: a Disconnect X running
    # at the same time (another tab) must not leave neither.
    written = (User.query
               .filter(User.id == current_user.id, User.twitter_id.isnot(None))
               .update({"email": None, "pending_email": None,
                        "email_change_token_hash": None,
                        "email_change_expires_at": None},
                       synchronize_session=False))
    db.session.commit()
    db.session.refresh(current_user)
    if not written:
        return only_way_in
    return jsonify({"message": "Email removed.",
                    **_email_state(current_user)}), 200


def _end_bookmark_sync(user_id):
    """End the X bookmarks connection (user_purge.end_x_bookmark_sync,
    which "Delete all my content" uses too). Returns True when X confirmed
    every token."""
    from backend.utils.user_purge import end_x_bookmark_sync
    return end_x_bookmark_sync(user_id, during="Disconnect X")


@dashboard_bp.route("/x", methods=["DELETE"])
@login_required
def disconnect_x():
    """Drop the account's X login (#311), the counterpart of Connect X
    (/auth/x/connect). Only allowed when the account keeps another way in
    (its email), as remove_email above is the other way round. Nothing
    imported from X is touched; the X account can then be connected here
    again, or signed in with on its own, which makes a new account.

    Loore's access at X ends with it (#494; Peter, 2026-10-09: "I
    explicitly asked for revoke"). The X sign-in token this session holds
    is revoked at X, as at account deletion. With
    {"end_bookmark_sync": true} the X bookmarks connection ends too: its
    stored tokens are revoked at X and it is deleted, as in the purge.
    Without it the connection stays (the page asks which, and older
    clients send nothing). Best effort, as there: a call X refuses or
    that times out is logged without the token, and the disconnect goes
    ahead. ``x_access_removed`` says whether X confirmed that Loore has
    no access left, so the page can show the steps to remove Loore on X
    otherwise; ``bookmark_sync`` is "ended", "kept" or null (none)."""
    from backend.models import ExternalAccount
    from backend.utils.account_deletion import (
        revoke_x_sign_in, session_x_sign_in_token,
    )
    only_way_in = jsonify({"error": "X is your only way to sign in. "
                                    "Add an email first."}), 400
    if not current_user.email:
        return only_way_in
    data = request.get_json(silent=True)
    end_bookmarks = (isinstance(data, dict)
                     and data.get("end_bookmark_sync") is True)
    user_id = current_user.id
    # Read while the account still has its X id: the token must be that
    # X account's.
    sign_in_token = session_x_sign_in_token(current_user)
    # Conditional on the email still being there (see remove_email).
    written = (User.query
               .filter(User.id == user_id, User.email.isnot(None))
               .update({"twitter_id": None, "twitter_handle": None,
                        "x_connected_at": None},
                       synchronize_session=False))
    db.session.commit()
    db.session.refresh(current_user)
    if not written:
        return only_way_in
    removed = revoke_x_sign_in(user_id, sign_in_token, "Disconnect X")
    # The session's X token belongs to the account just disconnected.
    from backend.routes.auth import _drop_x_token
    _drop_x_token()
    bookmark_sync = None
    if ExternalAccount.query.filter_by(
            user_id=user_id, provider="twitter").first() is not None:
        if end_bookmarks:
            removed = _end_bookmark_sync(user_id) and removed
            bookmark_sync = "ended"
        else:
            removed = False     # the bookmark sync keeps its access
            bookmark_sync = "kept"
    logger.info("User %s disconnected X (X access removed: %s, bookmark "
                "sync: %s)", user_id, removed, bookmark_sync)
    return jsonify({"message": "X disconnected.", "twitter_login": False,
                    "twitter_handle": None, "x_access_removed": removed,
                    "bookmark_sync": bookmark_sync}), 200


# Updates the user's handle and settings. A `description` key (the short
# profile description, removed in #538; older app builds may still send
# it) is ignored.
@dashboard_bp.route("/user", methods=["PUT"])
@login_required
def update_user():
    data = request.get_json()
    # A review account keeps its username, a private default, no public
    # page and Default AI usage None (utils/review_account).
    from backend.utils.review_account import (
        refused_response, settings_refusal)
    refused = settings_refusal(current_user, data)
    if refused is not None:
        return refused_response(refused)
    new_username = data.get("username")
    # `email` is deliberately NOT accepted here any more (#260): binding an
    # address to a logged-in session without proving control of it would
    # let a hijacked session re-home the account. POST /dashboard/email
    # sends a verification link; the address binds when it is opened.
    if "email" in data:
        return jsonify({
            "error": "Email changes go through verification: use "
                     "POST /api/dashboard/email."}), 400

    renamed_from = None
    if new_username:
        new_username = new_username.strip()
        # Validates non-empty, length, allowed chars, reserved names,
        # case-insensitive uniqueness (excluding the current user's own row)
        # and other accounts' former handles (#253).
        error = validate_username(new_username, exclude_user_id=current_user.id)
        if error:
            return jsonify({"error": error}), 400
        if new_username != current_user.username:
            renamed_from = current_user.username
        current_user.username = new_username

    if "craft_mode" in data:
        current_user.craft_mode = bool(data["craft_mode"])

    sharing_flipped = False
    if "public_sharing_enabled" in data:
        new_sharing = bool(data["public_sharing_enabled"])
        sharing_flipped = (
            current_user.public_sharing_enabled != new_sharing)
        current_user.public_sharing_enabled = new_sharing

    if "external_content_enabled" in data:
        current_user.external_content_enabled = bool(
            data["external_content_enabled"])
        # The person's own choice, on record: `flask
        # external-references-on` never overrides it.
        current_user.external_content_set_at = datetime.utcnow()

    # The user's own Glean switch (#435): an explicit choice, which wins
    # over the default from their X / Community Archive data.
    if "glean_enabled" in data:
        current_user.glean_enabled = bool(data["glean_enabled"])

    # Glean's sources (NEWS_GLEAN_V1): the ticked ones (Account) and the
    # one the Glean button gleans (its menu). Stored for anyone; read only
    # where the experiment gives the user a choice.
    try:
        if "glean_sources" in data:
            current_user.glean_sources = parse_glean_ticked(
                data["glean_sources"], current_user)
        if "glean_source" in data:
            current_user.glean_source = parse_glean_source(
                data["glean_source"])
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    from backend.utils.introduction_jobs import (
        introductions_available, introductions_on, own_provider)
    provider_changed = False
    if "preferred_model" in data:
        model_id = data["preferred_model"]
        # The default model drives replies and background work: never a
        # deprecated or read-only one.
        if model_id and not is_chat_model(model_id):
            return jsonify({"error": f"Model not offered: {model_id}"}), 400
        provider = own_provider(current_user)
        current_user.preferred_model = model_id
        provider_changed = own_provider(current_user) != provider

    # Loore's voice (A.259): an id from GET /api/voices, or null for the
    # default. What is being read now is finished in its voice.
    if "speech_voice" in data:
        from backend.utils.speech_voices import by_id, choice_is_on
        voice_id = data["speech_voice"]
        if voice_id is not None and not (
                choice_is_on() and by_id(voice_id)):
            return jsonify({"error": "This voice is not offered."}), 400
        current_user.speech_voice = voice_id

    # The user's own answer to the both-providers question (#599), from
    # the dialog or the Account page. Strictly true or false: no admin
    # path sets it, and nothing else does.
    if "profile_both_providers" in data:
        val = data["profile_both_providers"]
        if not isinstance(val, bool):
            return jsonify({"error": "profile_both_providers must be "
                                     "true or false."}), 400
        set_both_providers(current_user, val)

    if "default_privacy_level" in data:
        val = data["default_privacy_level"]
        if val not in VALID_PRIVACY_LEVELS:
            return jsonify({"error": f"Invalid privacy level: {val}"}), 400
        current_user.default_privacy_level = val

    if "default_ai_usage" in data:
        val = data["default_ai_usage"]
        if val not in VALID_AI_USAGE:
            return jsonify({"error": f"Invalid AI usage value: {val}"}), 400
        current_user.default_ai_usage = val

    # "Look for people whose intentions meet mine" (Introductions), on the
    # Intentions page and in Settings. After the AI usage above, which it
    # needs.
    matching_saved = ("intention_matching" in data
                      and introductions_available(current_user))
    if matching_saved:
        from backend.utils import intention_matching
        val = data["intention_matching"]
        if not isinstance(val, bool):
            return jsonify({"error": "intention_matching must be true or "
                                     "false."}), 400
        refused = intention_matching.save(current_user, val)
        if refused is not None:
            db.session.rollback()
            return jsonify({"error": refused, "code": "ai_off"}), 409

    said_yes = False
    if "prefill_consent" in data:
        val = data["prefill_consent"]
        if val not in ("yes", "no"):
            return jsonify({"error": f"Invalid prefill_consent value: {val}"}), 400
        current_user.prefill_consent = val
        current_user.prefill_consent_at = datetime.now(timezone.utc)
        said_yes = val == "yes"

    if renamed_from:
        # #253: the old handle keeps resolving (a redirect to the new one)
        # and stays reserved, while the account has public writing to reach
        # that way. After every field check above, so a 400 further down
        # never leaves history behind.
        from backend.utils.username_history import record_rename
        record_rename(current_user, renamed_from, new_username)

    user_id = current_user.id  # read before a rollback expires it
    try:
        db.session.commit()
        # The opt-out must reach the open web immediately: drop every
        # cached public page this user's content appears on. A rename
        # drops the same set — those pages are cached under the old
        # handle and carry it in their bylines — and only once the new
        # name is committed, so a request landing in between can't
        # re-cache the old one.
        if sharing_flipped or renamed_from:
            from backend.utils.public_cache import invalidate_for_user
            invalidate_for_user(current_user, former_handle=renamed_from)
        if introductions_on() and (matching_saved or provider_changed
                                   or "default_ai_usage" in data):
            # What Introductions is doing for them ends when it is no
            # longer allowed: another provider, AI usage None, the switch.
            from backend.utils.intention_matching import after_save
            after_save(current_user, provider_changed)
        if "default_ai_usage" in data or "preferred_model" in data:
            # A private copy made with AI, or for another company's model,
            # does not outlive the setting (FIX_REQUESTS_V1).
            from backend.utils.fix_requests import settings_changed
            settings_changed(current_user)
        if said_yes:
            # A Yes loads the person's prepared material when the lab
            # made some for their X id (#698), or fetches their tweets
            # from the Community Archive when it has them and there is no
            # bundle (A.202); otherwise nothing changes. Never fails the
            # request: the answer is saved either way.
            on_prefill_yes(current_user)
        # Include voice mode feature flag and user plan in the response
        return jsonify({
            "message": "Profile updated successfully.",
            "user": _serialize_current_user(),
        }), 200
    except IntegrityError:
        # Two submissions of the same rename racing (username_history's
        # unique index) or two accounts racing for one handle (user's):
        # the first won; this one re-reads instead of echoing the SQL.
        db.session.rollback()
        return jsonify({"error": "Your profile changed in another request. "
                                 "Reload and try again."}), 409
    except Exception as e:
        db.session.rollback()
        # A database error's text can quote the values being saved: the
        # response and the log (and so Sentry) get the type only.
        logger.exception("Profile update failed for user %s: %s",
                         user_id, describe_exception(e))
        return jsonify({"error": "Failed to update profile."}), 500


# Persist the browser-reported IANA timezone (e.g. "Europe/Prague"), used to
# render absolute local-time stamps in the LLM context (#130). Called by the
# frontend on session start when the detected timezone differs from the stored
# one. Fire-and-forget: invalid values are rejected rather than clobbering the
# stored timezone.
@dashboard_bp.route("/timezone", methods=["PATCH"])
@login_required
def update_timezone():
    data = request.get_json(silent=True) or {}
    tz_name = data.get("timezone")
    if not is_valid_timezone(tz_name):
        return jsonify({"error": "Invalid timezone."}), 400
    user_id = current_user.id  # read before a rollback expires it
    current_user.timezone = tz_name
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception("Timezone update failed for user %s: %s",
                         user_id, describe_exception(e))
        return jsonify({"error": "Failed to update timezone."}), 500
    return jsonify({"timezone": current_user.timezone}), 200
