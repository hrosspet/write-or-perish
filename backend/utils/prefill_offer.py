"""Filling a new account from the person's public tweets, asked only when
Loore knows it has them (A.202; docs/PREFILL-BUNDLES.md).

Peter, 2026-12-14: "do we have the pipeline ready when an uninvited
person signs up via X, they opt in into the pre-fill, and they are in CA?
In that case we'd like their account to be prefilled with their tweets,
profile, and intentions if we have them"; "opting in to prefill shouldn't
let the users in until the prefill is done"; "prefilled bundle implies
profile (and possibly intentions?) - but we should be able to prefill just
their tweets from CA daily parquet even if we don't have a profile for
them".

**The check, before the question** (``ensure_check``, ``run_check``). At
an X sign-in (routes/auth), and at the next visit for an account that has
none (GET /api/dashboard), a background task finds out what exists for
the X id the sign-in proved, while the person accepts the terms and
starts:

1. a bundle the lab made (prefill_bundles: one small manifest read and
   one exclusion read in the bundle storage, when PREFILL_BUNDLES_ENABLED
   and PREFILL_BUNDLE_LOCATION are set): "bundle", with whether it holds
   a profile and intentions;
2. else the Community Archive: the cached daily export (one row of
   profiles.parquet, then one row of tweets.parquet; no network), and,
   when the export does not hold the account and COMMUNITY_ARCHIVE_API_KEY
   is set, one API request for one tweet: "tweets";
3. else "none". A lookup that fails is "failed", and a check that has not
   answered within CHECK_WAIT counts as "none" for the flow; both are
   tried again at a later visit (RECHECK_AFTER), and the Account page's
   select works whatever the check said.

It stores no tweet text and sends nothing to a model: only whether
material exists. An X id on the bundles' exclusion list (a deletion
request, a no, a protected account) is "none", and the archive is not
asked about it. For a bundle the archive is asked too
(``archive_source``): an account with writing of its own gets the
tweets alone from there.

**The question** (``offer_payload``, the who-am-I's ``prefill_offer``):
asked only when the check found material, the account allows AI and the
person has not answered. A bundle the load would refuse for the
account's own writing is asked as the tweets alone, when the archive
holds them (``tweets_alone``; Peter, 2026-12-15: "when a bundle is
refused for own writing, fetch the tweets alone"), else not asked.

**The Yes** (``on_yes``, from PUT /api/dashboard/user): a bundle loads as
it always did (prefill_bundle_load.maybe_start_self_load, its merge
included); tweets without a bundle, and the tweets alone instead of a
bundle the account's own writing refuses, are fetched by the existing
Community Archive pre-fill (tasks/imports._prefill_export_then_newer: the
daily export first, then the newer tweets through API v1 when the key is
set), as private entries with AI usage "chat". Tweets the account holds
already (an earlier pre-fill, the person's own X archive) are matched on
the tweet id and keep their settings. For the tweets alone the
bundle's drafted profile and intentions are not loaded and no bundle
merge runs. The profile follows the fetch as it follows any import of
older writing (import_data._profile_after_import): the Batch seed drafts
a first one when the writing reaches its first threshold, and an
existing profile is rebuilt by the import hand-off (revert_profile_for_
import, then the rebuild), which reads all the writing, the tweets
included; a profile the person edited is handled as for any import (the
rebuild merges their version back in, #183). Nothing is fetched or
loaded before a Yes. A no, AI usage None, and an
account deactivated, deleted or held as spam stop the fetch.

**The wait** (``starting_point``): the person's screen follows the load
or the fetch ("Preparing your starting point…") until it is done, or
WAIT_LIMIT has passed (then they go on and it continues in the
background). The fetch of tweets alone lets nobody in: the approval rules
stay as they are (a bundle load's own rule is unchanged).

**The empty account** (``empty_notice``): an account let in with no
entries at all is told once, on Home, that it is new and empty and where
to bring what the person has already written.
"""
import logging
import time
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from backend.extensions import db
from backend.models import PrefillBundleLoad, PrefillOffer, User

logger = logging.getLogger(__name__)

# ── Heuristics (A.202, flagged in the PR) ────────────────────────────────
# How long the flow waits for the check's answer on its small progress
# state ("Looking for your public tweets…"): the check starts at the X
# sign-in, so it has usually answered long before the person reaches the
# question; one that has not answered by then counts as nothing found.
CHECK_WAIT = timedelta(seconds=20)
# The time budget of the one Community Archive API request of a check,
# retries included (a request alone may take V1_TIMEOUT, 30 s).
CHECK_API_SECONDS = 10
# A check that failed, or that never answered (a lost task), is sent again
# at the person's next visit after this long.
RECHECK_AFTER = timedelta(hours=1)
# The longest the person waits for a load or a fetch of their tweets after
# their Yes: then they go on, with "Your starting point is still being
# prepared. It will appear when it is ready.", and it continues in the
# background. A bundle's own wait for its final merge (prefill_bundle_
# merge.MERGE_WAIT, 3 minutes) is unchanged inside it.
WAIT_LIMIT = timedelta(minutes=5)
# A Yes after the check found nothing sends a new check at most once in
# this long (the Account page's select, given again and again); between
# them the person is told at once that nothing was found.
YES_RECHECK_AFTER = timedelta(days=1)
# A fetch still "queued" or "running" this long after it started has
# lost its worker (the task's hard limit is one hour): it reads as failed,
# and a new Yes starts it again.
FILL_STALE = timedelta(hours=2)

FOUND = ("bundle", "tweets")
FILL_ACTIVE = ("queued", "running")
# Where the Community Archive holds an X id's tweets (``source`` of
# "tweets", ``archive_source`` of a bundle).
ARCHIVE_SOURCES = ("export", "api")


def _now():
    return datetime.utcnow()


def _dispatch_check(offer_id):
    """Send the check (a module hook: tests run it inline)."""
    from backend.tasks.prefill_offer import check_prefill_material
    check_prefill_material.apply_async(args=(offer_id,))


def _dispatch_fill(offer_id, countdown=0):
    """Send the fetch of the person's tweets (a module hook)."""
    from backend.tasks.prefill_offer import fill_from_archive
    fill_from_archive.apply_async(args=(offer_id,), countdown=countdown)


def offer_of(user_id):
    if user_id is None:
        return None
    return PrefillOffer.query.filter_by(user_id=user_id).first()


def proven_x_id(user):
    """The X id an X sign-in proved for this account (twitter_handle is
    written only by an X sign-in or Connect X, routes/auth), or None."""
    from backend.utils.prefill_bundles import valid_x_id
    if user is None or not user.twitter_id or not user.twitter_handle:
        return None
    return str(user.twitter_id) if valid_x_id(user.twitter_id) else None


def _snapshot_dir():
    """Where the cached export lives: tasks/imports.snapshot_dir_for's
    rule (the configured folder, else ``<data>/community-archive``), read
    here without importing a tasks module into a web request."""
    import pathlib
    from flask import current_app
    configured = current_app.config.get("COMMUNITY_ARCHIVE_SNAPSHOT_DIR")
    if configured:
        return pathlib.Path(configured)
    from backend.utils.twitter_archive import STASH_ROOT
    return STASH_ROOT.parent / "community-archive"


def archive_reachable():
    """Whether the Community Archive can be asked here: a cached export,
    or the API key."""
    from backend.utils import community_archive as ca
    if ca.v1_enabled():
        return True
    try:
        return ca.snapshot_export_id(_snapshot_dir()) is not None
    except OSError:
        return False


def _can_check(user):
    from backend.utils.prefill_bundle_load import account_stop
    from backend.utils.prefill_bundles import bundles_enabled
    from backend.utils.privacy import account_allows_ai
    if proven_x_id(user) is None or not account_allows_ai(user):
        return False
    if account_stop(user) is not None:
        return False
    return bundles_enabled() or archive_reachable()


# ── The check ─────────────────────────────────────────────────────────────

def ensure_check(user, dispatch=None):
    """At an X sign-in and at each visit (GET /api/dashboard): for an
    account whose X id a sign-in proved and whose owner has not answered,
    start the check when there is none, or when the last one failed or
    was lost more than RECHECK_AFTER ago. After a Yes the check that is to
    start the fill (``fill_when_found``) is sent again the same way when
    it failed or was lost, so a wait never hangs on a check that will not
    answer. One indexed query for such an account, none for any other.
    Never raises."""
    try:
        if user is None or proven_x_id(user) is None:
            return None
        if user.prefill_consent is None:
            return _queue_check(user, dispatch or _dispatch_check)
        if user.prefill_consent == "yes":
            offer = offer_of(user.id)
            if offer is not None and offer.fill_when_found \
                    and offer.status in ("checking", "failed"):
                return _queue_check(user, dispatch or _dispatch_check)
        return None
    except Exception as e:  # noqa: BLE001 - a sign-in or a visit must not fail
        db.session.rollback()
        logger.error("Could not start the pre-fill check for user %s: %s",
                     getattr(user, "id", None), type(e).__name__)
        return None


def _queue_check(user, dispatch, fill=False):
    """The account's check: made and sent when there is none (or its X id
    changed), sent again when it failed or was lost RECHECK_AFTER ago, or,
    with *fill* (a Yes), when it found nothing YES_RECHECK_AFTER ago or
    more. With *fill* the check starts the fill when it finds material."""
    offer = offer_of(user.id)
    x_id = proven_x_id(user)
    now = _now()
    if offer is None:
        if not _can_check(user):
            return None
        offer = PrefillOffer(user_id=user.id, x_id=x_id, status="checking",
                             checked_at=now, fill_when_found=fill)
        db.session.add(offer)
        try:
            db.session.commit()
        except IntegrityError:
            # Another request of the same person made it a moment ago.
            db.session.rollback()
            return offer_of(user.id)
        dispatch(offer.id)
        return offer
    age = now - (offer.checked_at or now)
    again = (offer.x_id != x_id
             or (offer.status in ("checking", "failed")
                 and age >= RECHECK_AFTER)
             or (fill and offer.status == "none"
                 and age >= YES_RECHECK_AFTER))
    if not again:
        if fill and offer.status in ("checking", "failed", "none") \
                and not offer.fill_when_found:
            db.session.execute(update(PrefillOffer).where(
                PrefillOffer.id == offer.id).values(fill_when_found=True))
            db.session.commit()
        return offer
    if not _can_check(user):
        return offer
    taken = db.session.execute(update(PrefillOffer).where(
        PrefillOffer.id == offer.id,
        PrefillOffer.checked_at == offer.checked_at,
    ).values(x_id=x_id, status="checking", source=None, error=None,
             archive_source=None,
             bundle_profile=False, bundle_intentions=False, checked_at=now,
             found_at=None, fill_when_found=fill or offer.fill_when_found
             )).rowcount
    db.session.commit()
    if taken:
        dispatch(offer.id)
    return db.session.get(PrefillOffer, offer.id)


def _look(x_id):
    """What exists for *x_id*: (status, source, profile, intentions,
    error). Reads whether material exists, nothing else."""
    from backend.utils import community_archive as ca
    from backend.utils import prefill_bundles as pb
    errors = []
    if pb.bundles_enabled():
        try:
            storage = pb.configured_storage()
            if pb.exclusion(storage, x_id) is not None:
                # They asked for deletion, said no, or went protected: the
                # archive is not asked about them either.
                return "none", None, False, False, "excluded"
            manifest = pb.read_manifest(storage, x_id)
            if manifest is not None and pb.manifest_problem(
                    manifest, x_id) is None:
                counts = manifest.get("counts") or {}
                return ("bundle", "bundle",
                        int(counts.get("profiles") or 0) > 0,
                        int(counts.get("intentions") or 0) > 0, None)
        except Exception as e:  # noqa: BLE001 - the archive may still answer
            errors.append(f"bundle:{type(e).__name__}")
    if not archive_reachable():
        return ("failed" if errors else "none"), None, False, False, (
            ";".join(errors)[:64] or None)
    answer, archive_errors = _ask_archive(x_id)
    if answer in ARCHIVE_SOURCES:
        return "tweets", answer, False, False, None
    errors += archive_errors
    # The API's no is an answer; without the key, the export's no is one
    # only when nothing else failed.
    if answer == "none" and (ca.v1_enabled() or not errors):
        return "none", None, False, False, None
    return "failed", None, False, False, ";".join(errors)[:64]


def _ask_archive(x_id):
    """Whether the Community Archive holds tweets of *x_id*, when it can be
    asked here (archive_reachable): ("export" | "api" | "none" | None,
    errors). The cached export first (no network), then, when it does not
    hold the account and the key is set, one API request for one tweet,
    within CHECK_API_SECONDS. None: a lookup failed and nothing answered."""
    from backend.utils import community_archive as ca
    errors = []
    in_export = None
    try:
        in_export = ca.snapshot_holds_account(x_id, _snapshot_dir())
    except Exception as e:  # noqa: BLE001 - the API may still answer
        errors.append(f"export:{type(e).__name__}")
    if in_export:
        return "export", errors
    if ca.v1_enabled():
        try:
            held = ca.v1_holds_account(x_id, timeout=CHECK_API_SECONDS)
            return ("api" if held else "none"), errors
        except Exception as e:  # noqa: BLE001 - counts as nothing for now
            errors.append(f"api:{type(e).__name__}")
            return None, errors
    return (None if errors else "none"), errors


def _archive_for_bundle(x_id):
    """For a bundle the check found: (archive_source, error). Whether the
    archive holds the X id's tweets too, so that an account whose own
    writing refuses the bundle can be offered the tweets alone. Asked for
    every bundle, not only an account that has writing now: a person who
    says "Not now" and writes may say Yes later on the Account page."""
    if not archive_reachable():
        return None, None
    answer, errors = _ask_archive(x_id)
    if answer is None:
        return None, ";".join(errors)[:64] or None
    return answer, None


def run_check(offer_id):
    """The check's task body. Returns its status."""
    offer = db.session.get(PrefillOffer, offer_id)
    if offer is None or offer.status != "checking":
        return offer.status if offer is not None else None
    started = offer.checked_at
    user = db.session.get(User, offer.user_id)
    if proven_x_id(user) != offer.x_id:
        status, source, profile, intentions, error = (
            "none", None, False, False, "x_id_changed")
    else:
        status, source, profile, intentions, error = _look(offer.x_id)
    archive = None
    if status == "bundle":
        archive, error = _archive_for_bundle(offer.x_id)
    # Only the check this run was sent for: a newer one keeps its own.
    db.session.execute(update(PrefillOffer).where(
        PrefillOffer.id == offer_id, PrefillOffer.checked_at == started,
        PrefillOffer.status == "checking",
    ).values(status=status, source=source, bundle_profile=profile,
             bundle_intentions=intentions, error=error,
             archive_source=archive, found_at=_now()))
    db.session.commit()
    (logger.warning if status == "failed" else logger.info)(
        "Pre-fill check for user %s: %s%s", offer.user_id, status,
        f" ({error})" if error else "")
    offer = db.session.get(PrefillOffer, offer_id)
    if offer.status in FOUND and offer.fill_when_found:
        user = db.session.get(User, offer.user_id)
        if user is not None and user.prefill_consent == "yes":
            start_fill(user, offer)
    return status


# ── The question ──────────────────────────────────────────────────────────

def offer_payload(user):
    """The who-am-I's ``prefill_offer``: None (nothing to ask: no X sign-in,
    answered, AI usage None, nothing found or not known in time), or
    {"state": "checking"} while the check runs within CHECK_WAIT, or
    {"state": "ask", "kind": "bundle" | "tweets", "profile": bool,
    "intentions": bool}: what a Yes brings in, which picks the question's
    words. For the tweets alone also "has_profile": the account has a
    profile already, which takes the tweets in when it is next updated."""
    from backend.utils.privacy import account_allows_ai
    if user is None or user.prefill_consent is not None:
        return None
    x_id = proven_x_id(user)
    if x_id is None or not account_allows_ai(user):
        return None
    offer = offer_of(user.id)
    if offer is None or offer.x_id != x_id:
        return None
    if offer.status in FOUND and _already_filled(user.id):
        # A prepared account its owner opens: nothing to fill. The Account
        # page's select still takes their answer.
        return None
    if offer.status == "checking":
        if _now() - (offer.checked_at or _now()) < CHECK_WAIT:
            return {"state": "checking"}
        return None
    if offer.status == "bundle":
        from backend.utils.prefill_bundle_load import own_writing_reason
        if own_writing_reason(user.id):
            # The bundle would be refused (the person's writing wins over
            # a snapshot): the tweets alone are asked about when the
            # archive is known to hold them, else nothing is asked (the
            # Account page says why after a Yes).
            if offer.archive_source in ARCHIVE_SOURCES:
                return _tweets_question(user)
            return None
        return {"state": "ask", "kind": "bundle",
                "profile": bool(offer.bundle_profile),
                "intentions": bool(offer.bundle_intentions)}
    if offer.status == "tweets":
        return _tweets_question(user)
    return None


def _tweets_question(user):
    """The question for the tweets alone. ``has_profile``: the account has
    a profile already; the tweets then reach it through the import
    hand-off's rebuild, which reads all the writing, not through a
    profile drafted from them alone."""
    from backend.models import UserProfile
    from backend.utils.profile_versions import current_profile_query
    has_profile = current_profile_query(user.id).with_entities(
        UserProfile.id).first() is not None
    return {"state": "ask", "kind": "tweets", "profile": False,
            "intentions": False, "has_profile": has_profile}


# ── The Yes and the fetch ─────────────────────────────────────────────────

def on_yes(user, dispatch_check=None):
    """After a Yes is saved (PUT /api/dashboard/user). What the check found
    is brought in (``start_fill``): tweets found without a bundle are
    fetched; a bundle loads, or, when the account's own writing refuses
    it, the tweets alone are fetched (``tweets_alone``). When the check has
    not found anything yet (none, failed, still running, or never made),
    the bundle path runs as it always did (maybe_start_self_load, which
    looks for a bundle in the background), and the check runs and starts
    the fetch if the archive has the tweets. Never raises: the Yes is
    saved either way."""
    try:
        from backend.utils.prefill_bundle_load import maybe_start_self_load
        offer = offer_of(user.id)
        x_id = proven_x_id(user)
        if (offer is not None and offer.x_id == x_id
                and offer.status in FOUND):
            return start_fill(user, offer)
        load = maybe_start_self_load(user)
        if x_id is not None and archive_reachable() and (
                offer is None or offer.x_id != x_id
                or offer.status not in FOUND):
            _queue_check(user, dispatch_check or _dispatch_check, fill=True)
        return load
    except Exception as e:  # noqa: BLE001 - the Yes must not fail
        db.session.rollback()
        logger.error("Could not start the pre-fill for user %s: %s",
                     getattr(user, "id", None), type(e).__name__)
        return None


def _bundle_load_taken(user_id, checks=True):
    """A bundle load under way or done for the account: its material is
    the bundle's, never the archive's too. ``checks=False`` leaves out a
    load still checking whether it may load (stage "check"): for the
    tweets alone, the account's own writing refuses it."""
    from backend.utils.prefill_bundle_load import ACTIVE
    q = db.session.query(PrefillBundleLoad.id).filter(
        PrefillBundleLoad.user_id == user_id,
        PrefillBundleLoad.status.in_(ACTIVE + ("done",)))
    if not checks:
        q = q.filter(PrefillBundleLoad.stage != "check")
    return q.first() is not None


def tweets_alone(user, offer):
    """Whether a Yes brings in the person's tweets alone although Loore
    holds a bundle for their X id (Peter, 2026-12-15: "when a bundle is
    refused for own writing, fetch the tweets alone. It gives the person
    what they said yes to"): the bundle load would be refused for the
    account's own writing (their writing wins over a snapshot), and the
    Community Archive holds the tweets, or could not be asked at the
    check and can be now (the fetch then finds out). The bundle's drafted
    profile and intentions are not loaded and no bundle merge runs; the
    person's profile is rebuilt by the import hand-off, as after any
    import of older writing."""
    if offer is None or offer.status != "bundle" \
            or offer.archive_source == "none":
        return False
    if offer.archive_source is None and not archive_reachable():
        return False
    from backend.utils.prefill_bundle_load import own_writing_reason
    return own_writing_reason(user.id) is not None


def _already_filled(user_id):
    """The account holds what a Yes would bring in: a bundle load under way
    or done, or tweets a pre-fill brought in (an admin's, before its owner
    signed in). Metadata only, counted per column through its index."""
    from backend.utils.prefill_bundle_load import account_node_exists
    from backend.utils.privacy import PREFILL_PROVENANCES
    from backend.models import Node
    return _bundle_load_taken(user_id) or account_node_exists(
        user_id, Node.provenance.in_(PREFILL_PROVENANCES))


def _fill_lost(offer, now=None):
    return (offer.fill_status in FILL_ACTIVE and offer.fill_started_at
            is not None
            and (now or _now()) - offer.fill_started_at >= FILL_STALE)


def start_fill(user, offer, dispatch=None):
    """Bring in what the check found, after the person's Yes. A bundle:
    its load (maybe_start_self_load), unless the account's own writing
    refuses it (``tweets_alone``). Tweets, or the tweets alone: their
    fetch, once; a fetch under way or done is not started again (a lost
    one, or one stopped or failed, is)."""
    from backend.utils.prefill_bundle_load import maybe_start_self_load
    alone = tweets_alone(user, offer)
    if offer.status == "bundle" and not alone:
        return maybe_start_self_load(user)
    if offer.status not in FOUND or user.prefill_consent != "yes":
        return None
    if _bundle_load_taken(user.id, checks=not alone):
        return None
    if offer.fill_status == "done" or (
            offer.fill_status in FILL_ACTIVE and not _fill_lost(offer)):
        return offer
    now = _now()
    # Only from the state read above: two Yeses at once send one fetch.
    same = (PrefillOffer.fill_status.is_(None) if offer.fill_status is None
            else PrefillOffer.fill_status == offer.fill_status)
    taken = db.session.execute(update(PrefillOffer).where(
        PrefillOffer.id == offer.id, same,
    ).values(fill_status="queued", fill_error=None, fill_started_at=now,
             fill_finished_at=None)).rowcount
    db.session.commit()
    if taken:
        (dispatch or _dispatch_fill)(offer.id)
        logger.info("Pre-fill from the Community Archive queued for user %s%s",
                    user.id, " (the tweets alone: the account's own writing "
                    "refuses the bundle)" if alone else "")
    return db.session.get(PrefillOffer, offer.id)


def _fill_stop(user, offer):
    """Why the fetch must not run now (a code), or None."""
    from backend.utils.prefill_bundle_load import account_stop
    from backend.utils.privacy import prefill_refusal
    if user is None:
        return "no_account"
    stop = account_stop(user)
    if stop is not None:
        return stop
    refusal = prefill_refusal(user)
    if refusal:
        return refusal[0]
    if user.prefill_consent != "yes":
        return "no_answer"
    if proven_x_id(user) != offer.x_id:
        return "x_id_changed"
    # The tweets alone (a bundle the account's own writing refuses): a
    # load still at its check is refused by it and does not stop them.
    if _bundle_load_taken(user.id, checks=offer.status != "bundle"):
        return "bundle"
    # The exclusion list again, as a bundle load reads it after the Yes
    # (prefill_bundle_load._check_self_load): an X id excluded since the
    # check (a deletion request, a no, an account gone protected) is not
    # fetched from the archive either. A storage error goes up: the fetch
    # fails rather than run unchecked.
    from backend.utils import prefill_bundles as pb
    if pb.bundles_enabled() and pb.exclusion(
            pb.configured_storage(), offer.x_id) is not None:
        return "excluded"
    return None


def _end_fill(offer_id, status, error=None, **values):
    db.session.execute(update(PrefillOffer).where(
        PrefillOffer.id == offer_id).values(
        fill_status=status, fill_error=(str(error)[:64] if error else None),
        fill_finished_at=_now(), **values))
    db.session.commit()


def profile_expected(result):
    """Whether the existing seed will draft the profile from what a
    pre-fill brought in: it queued the build, or the tweets reach the
    first build's threshold (the seed after an import waits for the
    account to be quiet, tasks/profile_batch)."""
    if result.get("profile_batch_queued"):
        return True
    threshold = result.get("profile_threshold_tokens")
    return bool(threshold) and (result.get("imported_tokens") or 0) >= threshold


def run_fill(offer_id, update_state=None):
    """The fetch's task body: the account's tweets from the Community
    Archive, through the existing pre-fill (the daily export, then the
    newer tweets through API v1 when the key is set; the export alone
    without it), as private entries with AI usage "chat"; the pre-fill
    queues the Batch profile seed as it does for any pre-fill. Returns the
    fill's status. tasks.imports.PrefillContinues goes up to the task (a
    read through the API that used its run's time continues in a new
    run)."""
    from backend.tasks import imports as im
    from backend.utils import community_archive as ca
    offer = db.session.get(PrefillOffer, offer_id)
    if offer is None or offer.fill_status not in FILL_ACTIVE:
        return offer.fill_status if offer is not None else None
    user = db.session.get(User, offer.user_id)
    try:
        stop = _fill_stop(user, offer)
    except Exception as e:  # noqa: BLE001 - problems show
        db.session.rollback()
        _end_fill(offer_id, "failed", f"stop:{type(e).__name__}")
        logger.error("Pre-fill from the Community Archive for user %s not "
                     "run: its checks failed (%s)", offer.user_id,
                     type(e).__name__)
        return "failed"
    if stop is not None:
        _end_fill(offer_id, "stopped", stop)
        logger.info("Pre-fill from the Community Archive for user %s not "
                    "run: %s", offer.user_id, stop)
        return "stopped"
    db.session.execute(update(PrefillOffer).where(
        PrefillOffer.id == offer_id).values(fill_status="running"))
    db.session.commit()
    account = {"account_id": offer.x_id,
               "username": user.twitter_handle or user.username,
               "num_tweets": None}
    options = {"include_replies": True,
               # Without the key, the daily export alone.
               "force_parquet": not ca.v1_enabled(),
               # The person's own request: the account is not marked as
               # prepared in advance (it stays in the day's count of new
               # accounts, utils/trial_alerts).
               "self_requested": True}

    def state(stage, done, total):
        if update_state:
            update_state(state="PROGRESS", meta={
                "user_id": offer.user_id, "stage": stage, "done": done,
                "total": total})
    try:
        result = im._prefill_export_then_newer(
            user, account, options, state, True, time.monotonic())
    except im.PrefillContinues:
        raise
    except im.PrefillRefused as e:
        _end_fill(offer_id, "stopped", "prefill_refused")
        logger.info("Pre-fill from the Community Archive for user %s "
                    "stopped: %s", offer.user_id, type(e).__name__)
        return "stopped"
    except ca.CommunityArchiveError:
        # The export did not hold the account after all, or it has no own
        # tweets (retweets only): nothing to bring in.
        _end_fill(offer_id, "none", "no_tweets")
        logger.info("Pre-fill from the Community Archive for user %s: no "
                    "own tweets", offer.user_id)
        return "none"
    except Exception as e:  # noqa: BLE001 - problems show
        db.session.rollback()
        _end_fill(offer_id, "failed", type(e).__name__)
        logger.error("Pre-fill from the Community Archive for user %s "
                     "failed: %s", offer.user_id, type(e).__name__)
        return "failed"
    _end_fill(offer_id, "done", tweets_created=int(result.get("created") or 0),
              profile_expected=profile_expected(result))
    return "done"


# ── What the person sees ──────────────────────────────────────────────────

def _waited_out(status, since, now):
    return (status in ("checking", "preparing") and since is not None
            and now - since >= WAIT_LIMIT)


def _fill_point(offer, user_id, now):
    status = {"queued": "preparing", "running": "preparing",
              "done": "ready", "failed": "failed"}.get(offer.fill_status)
    if _fill_lost(offer, now):
        status = "failed"
    if status is None:
        return None
    point = {"status": status, "done": None, "total": None, "kind": "tweets",
             "waited_out": _waited_out(status, offer.fill_started_at, now),
             "profile_later": False}
    if status == "ready" and offer.profile_expected:
        from backend.utils.profile_versions import current_profile_query
        point["profile_later"] = current_profile_query(
            user_id).first() is None
    return point


def starting_point(user):
    """The state of what a Yes brings in, for the person's screen: None,
    or {"status": "checking" | "preparing" | "ready" | "failed", "done",
    "total", "kind": "bundle" | "tweets" | None, "waited_out",
    "profile_later"}. The newest of a bundle load and a fetch of tweets.
    ``waited_out``: the person has waited WAIT_LIMIT; they go on, and it
    continues. ``profile_later``: the tweets are in and the Batch seed
    drafts the profile, not there yet."""
    from backend.utils import prefill_bundle_load as pbl
    from backend.utils.prefill_bundles import bundles_enabled
    if user is None:
        return None
    now = _now()
    offer = offer_of(user.id)
    load = pbl.shown_load(user.id) if bundles_enabled() else None
    fill = _fill_point(offer, user.id, now) if offer is not None else None
    if fill is not None and (load is None or (
            offer.fill_started_at or now) >= load.created_at):
        return fill
    if load is not None:
        point = pbl.load_point(load)
        if point is not None:
            point.update(kind="bundle", profile_later=False,
                         waited_out=_waited_out(point["status"],
                                                load.created_at, now))
            return point
    if offer is not None and offer.status == "checking" \
            and offer.fill_when_found and user.prefill_consent == "yes":
        # The wait for this check ends too: the check is sent again at a
        # later visit (ensure_check) and fills when it finds material.
        return {"status": "checking", "done": None, "total": None,
                "kind": None, "profile_later": False,
                "waited_out": _waited_out("checking", offer.checked_at, now)}
    return None


def prefill_refused(user):
    """Why the person's Yes brought nothing in, when they must be told
    (problems show): "own_writing" (a bundle was found, but the account
    holds writing of its own, and the person's writing wins over a
    snapshot; the Community Archive does not hold the tweets, or cannot be
    asked here, so the tweets alone do not come either) or "nothing_found"
    (the check found neither a bundle nor the tweets in the Community
    Archive, or the archive had no own tweets); else None. Only while the
    answer is Yes and nothing was brought in."""
    from backend.utils.prefill_bundles import bundles_enabled
    if user is None or user.prefill_consent != "yes":
        return None
    offer = offer_of(user.id)
    if offer is not None and offer.x_id != proven_x_id(user):
        offer = None
    if bundles_enabled():
        newest = PrefillBundleLoad.query.filter(
            PrefillBundleLoad.user_id == user.id,
            PrefillBundleLoad.origin == "self",
        ).order_by(PrefillBundleLoad.id.desc()).first()
        if newest is not None and newest.status == "refused" \
                and newest.error in ("own_writing", "unlabelled_tweets") \
                and not _tweets_come_instead(user, offer):
            return "own_writing"
    if offer is None:
        return None
    if (offer.status == "none" and offer.error != "excluded") \
            or (offer.status == "failed" and offer.fill_when_found) \
            or offer.fill_status == "none":
        if offer.fill_status != "done" and not _bundle_load_taken(user.id):
            return "nothing_found"
    return None


def _tweets_come_instead(user, offer):
    """A bundle load the account's own writing refused, but the tweets
    alone come instead, or may: their fetch started (whatever its end, said
    by the fetch's own state), or the check a Yes sent is still running or
    has just found what starts the fetch (``tweets_alone``)."""
    if offer is None:
        return False
    if offer.fill_status is not None:
        return True
    return offer.fill_when_found and (
        offer.status == "checking" or tweets_alone(user, offer))


def empty_notice(user):
    """Whether Home tells the person, once, that their Loore is new and
    empty: the account is let in (approved, with access, its free period
    not waiting to start), holds no entries at all (none written, none
    imported), nothing is being brought in and nothing is to be asked
    first, and the notice was not shown before."""
    from backend.utils import free_period as fp
    from backend.utils.approval import counts_as_approved
    from backend.utils.profile_providers import has_entries
    from backend.utils.subscriptions import access_state
    if user is None or user.empty_notice_seen_at is not None:
        return False
    # First the one query that settles it for nearly every account.
    if has_entries(user.id):
        return False
    if not counts_as_approved(user) or access_state(user) == "none":
        return False
    if fp.state(user) == "not_started":
        return False
    if offer_payload(user) is not None:
        return False
    point = starting_point(user)
    if point is not None and point["status"] in ("checking", "preparing") \
            and not point.get("waited_out"):
        return False
    return True


def mark_empty_notice_seen(user):
    """Home showed the notice: it is not shown again. Commits."""
    if user.empty_notice_seen_at is None:
        user.empty_notice_seen_at = _now()
        db.session.commit()


# ── The prepared account without a letter (Peter, 15 December 2026) ───────

def had_letter(user):
    """Whether a letter of the first letters told the person that Loore
    prepared their account (Peter, 2026-12-15: "she was already told in
    the invitation letter"): an invitation bound to the account (accepted
    by it, in any state since: declined or closed afterwards included), or
    one for its X account (its X id, else the handle of its last X
    sign-in, as cohort.invitation_is_for matches it) that is still open,
    that the person declined ("Not for me" needs the invited X account
    signed in, so they read it), or that was opened before the founder
    closed it. Not a letter: an invitation the founder closed before
    anyone opened its link (first_opened_at, which the founder's own
    visits do not set). Ids, handles and times only."""
    from sqlalchemy import and_, or_
    from backend.models import CohortInvitation as Inv
    whose = [Inv.user_id == user.id]
    if user.twitter_id:
        whose.append(Inv.x_id == str(user.twitter_id))
    handle = (user.twitter_handle or "").strip().lower()
    if handle:
        whose.append(and_(Inv.x_id.is_(None), Inv.x_handle == handle))
    read_or_open = or_(Inv.user_id == user.id, Inv.closed_at.is_(None),
                       Inv.first_opened_at.isnot(None))
    return db.session.query(Inv.id).filter(
        or_(*whose), read_or_open).first() is not None


def prepared_notice(user):
    """The who-am-I's ``prepared_account_notice``: whether Home tells the
    person, once, that Loore started their account from their public
    tweets and that "Delete all my content" removes them (Peter,
    2026-12-15: "yes pls" to "one sentence shown once to such a person,
    saying that Loore started their account from their public tweets and
    that they can remove them on the Account page"). An invited person is
    neither told nor asked: "she was already told in the invitation
    letter. And shouldn't be asked either."

    None, or {"profile": bool, "intentions": bool}: what Loore drafted
    from the tweets is there now, which picks the sentence. Shown while
    all of these hold:

    - the account was prepared ahead of its owner (``prefilled_handle``:
      an admin's pre-fill, a bundle load or load_user.py set it; a
      person's own Yes does not, and "Delete all my content" clears it),
      and its owner first signed in to it after A.210 shipped, while it
      was still unclaimed (``prepared_claimed_at``, mark_prepared_claimed):
      an account its owner used before is never told ("started your
      account" would be false, and "Delete all my content" would take
      their own writing);
    - its owner has not answered the tweets question (prefill_consent);
    - it is let in as the empty-account notice requires (approved, with
      access, its free period not waiting to start), and not deleted,
      waiting for its deletion, deactivated or held as spam;
    - no letter told the person (``had_letter``);
    - it holds no writing of the person's own (prefill_bundle_load.
      own_writing_reason: an entry or upload no pre-fill brought in, a
      profile version they wrote, or tweets without a provenance label;
      the first question's thread and a letter's reflection made ahead
      left out), so the sentence about "Delete all my content" stays true
      when Home shows it days after the sign-in;
    - it holds a tweet a pre-fill brought in that is not deleted (so
      never together with the empty-account notice, which needs no
      entries at all);
    - Home has not shown it before (prepared_notice_seen_at).

    The tests on the user row come first: no query for an account that
    was not prepared. Metadata only; nothing is decrypted."""
    from backend.models import Node, UserArtifact
    from backend.utils import free_period as fp
    from backend.utils.approval import counts_as_approved
    from backend.utils.intentions_versions import KIND as INTENTIONS
    from backend.utils.prefill_bundle_load import (
        account_node_exists, account_stop, own_writing_reason)
    from backend.utils.privacy import PREFILL_PROVENANCES
    from backend.utils.profile_versions import current_profile_query
    from backend.utils.subscriptions import access_state
    if user is None or user.prepared_notice_seen_at is not None:
        return None
    if user.prepared_claimed_at is None or not user.prefilled_handle \
            or user.prefill_consent is not None:
        return None
    if not counts_as_approved(user) or access_state(user) == "none":
        return None
    if fp.state(user) == "not_started" or account_stop(user) is not None:
        return None
    if had_letter(user) or own_writing_reason(user.id) is not None:
        return None
    if not account_node_exists(
            user.id, Node.provenance.in_(PREFILL_PROVENANCES),
            Node.deleted_at.is_(None)):
        return None
    profile = current_profile_query(user.id).first() is not None
    intentions = UserArtifact.latest_for(user.id, INTENTIONS) is not None
    return {"profile": profile, "intentions": profile and intentions}


def mark_prepared_claimed(user):
    """At every sign-in finisher, before the sign-in is recorded
    (prepared_accounts.leave_alpha_at_sign_in): the owner's first sign-in
    to an account prepared ahead of them (``prefilled_handle`` set, and
    prepared_accounts.is_prepared: an X id, nobody signed in before, not
    deleted or blocked) is recorded in ``prepared_claimed_at``, which
    prepared_notice requires. Returns whether it recorded it; the caller
    commits."""
    from backend.utils.prepared_accounts import is_prepared
    if user is None or user.prepared_claimed_at is not None \
            or not user.prefilled_handle or not is_prepared(user):
        return False
    user.prepared_claimed_at = _now()
    return True


def mark_prepared_notice_seen(user):
    """Home showed the notice: it is not shown again. Commits."""
    if user.prepared_notice_seen_at is None:
        user.prepared_notice_seen_at = _now()
        db.session.commit()
