"""Loading a pre-fill bundle into an account on this server (#698).

A bundle (backend/utils/prefill_bundles.py) is the lab's prepared material
for one Community Archive member: their public tweets and the profile
(and intentions, where built) drafted from them. Two ways start a load:

- the admin's "Make ready from prepared material" for a handle or an X id
  (``start_admin_load``): it fills the account with the bundle's X id, or
  opens one under the bundle's handle with that X id, so the person's X
  sign-in finds it. It does not let anyone in: the admin approves as for
  any account (and with payments on, #700's gate lets the person in at
  their first request);
- the person's Yes on "Start from your tweets" (``maybe_start_self_load``):
  only for a signed-in account whose X id an X sign-in proved. The request
  only records the Yes and queues a check; the background task looks for
  a bundle and loads it, so a Yes never waits on the storage. With no
  bundle nothing changes. When the load is done the person is let in
  (``let_in_when_ready``).

A bundle is only ever loaded into the account whose X id is the bundle's;
a handle or an email never matches one. A "no" to the tweet seed and AI
usage None are always refused. The admin's load also refuses an account
whose owner signed in or that has writing of its own, unless the admin
forces it; the person's own Yes refuses only the second (their writing
wins over a snapshot). A "no" given while a load runs stops it: what was
loaded stays and is linked (#662: a no keeps what was made), and a later
Yes continues where it stopped.

Payments on, an account the admin marked as spam and did not approve by
hand (approval.held_as_spam, #713) gets no load and no merge (#732): its
Yes is saved and kept as a check in "held" that reads nothing; a load
under way stops before its next part, and its merge before the model
call. The admin's "Make ready" refuses it, and the beat's runs stop as
any run does. Once the account is no longer held (the mark removed, or
Activate by hand), the person's next visit sends the held check or load
from where it was (``resume_after_hold``), and a final merge the hold
skipped is made then.

Nothing in a bundle is trusted beyond what a pre-fill makes. Each entry
is checked against an allow-list (``clean_entry``): a public post Loore
fetched, by the bundle's account, with no model fields; it is stored
private, with AI usage at most "chat" (never "train"; a lower value in
the bundle stays: a load never raises anything), and encrypted on write
like any private entry. The profile, recent contexts and intentions are
stored the same way; todos, other artifacts and versions a person saved
are refused.

The load runs as background tasks (backend/tasks/prefill_bundles.py), one
bundle part (MEMBER_LINES entries, one gzip member) per committed chunk,
read by its byte range, checked against its sha256, and never re-read: a
run continues at the next part. Its PrefillBundleLoad row holds the place
(entries done, links done) and the map of dumped id -> new id is in
PrefillBundleNodeMap, so a resumed run needs nothing in memory. A run
stops after RUN_SECONDS and sends the next; a run that dies is resumed by
the beat (``stalled_load_ids``) once its heartbeat is STALE_AFTER old.
Entries already in the account (same tweet key) are not written again,
and two loads into one account run one after the other.

The load changes nothing of the account that only a person's own action
sets (sign-in, terms, X handle, consent, settings, time zone), so an
account the admin made ready that nobody signs in to stays recognisable
as unclaimed and is deleted after 90 days like any pre-filled one (#685):
``prefilled_handle`` is set, ``prefilled_at`` is when this server loaded
it, and the entries' ``updated_at`` is when this server stored them.

Content is encrypted with this server's key, one data key per chunk, as
imports do (backend/utils/dump_rows.py). Nothing here decrypts content or
calls a model; the profile pipeline treats the loaded profile as current.
"""
import logging
import time
from datetime import datetime, timedelta
from uuid import uuid4

from sqlalchemy import func, or_, update
from sqlalchemy.exc import IntegrityError

from backend.extensions import db
from backend.models import (
    Node, PrefillBundleLoad, PrefillBundleNodeMap, User, UserArtifact,
    UserProfile, UserRecentContext,
)
from backend.utils import dump_rows
from backend.utils import prefill_bundles as pb

logger = logging.getLogger(__name__)

# ── Heuristics (#698, flagged in the PR) ─────────────────────────────────
# How long one task run works before it sends the next run and ends, so
# a large bundle is many short tasks the worker can interleave with
# others, not one that holds a worker for an hour.
RUN_SECONDS = 120
# A load whose run has sent no heartbeat for this long is resumed by the
# beat. A chunk takes seconds.
STALE_AFTER = timedelta(minutes=5)
# Runs in a row that ended without committing a chunk (killed, or an
# error) before the load is stopped as failed: two can be a deploy, a
# third is the load.
MAX_STALLED_RUNS = 3
# How long a failed run waits before the next try.
RETRY_COUNTDOWN_SECONDS = 60

ACTIVE = ("queued", "running")
# Payments on, an account the admin marked as spam and did not approve by
# hand (approval.held_as_spam, #713) gets no load and no merge (#732). A
# load the hold stopped, or a Yes given while it held, waits in HELD (its
# error HELD_AS_SPAM) and goes on from where it was at the person's next
# visit once the account is no longer held (``resume_after_hold``).
HELD = "held"
HELD_AS_SPAM = "held_as_spam"
# Outcomes that are a person's or an admin's choice, not a fault: logged
# as information, not as errors.
EXPECTED_STOPS = ("prefill_declined", "ai_opt_out", "excluded", "deleted",
                  "no_account", "blocked", HELD_AS_SPAM)

# What a person's own action makes (an edit, a revert): a bundle holds
# none of it (PERSON_VERSIONS of the unclaimed-account deletion, #685).
PERSON_MADE = ("user", "revert")
# What a load gives every entry, profile version, recent context and
# artifact, whatever the bundle says: a pre-fill's own values
# (tasks/imports._import_prefill_rows). Never public; AI usage at most
# "chat" (never "train"), and a lower value in the bundle stays lower:
# a load never raises anything.
LOADED_PRIVACY = "private"
LOADED_AI_USAGE = "chat"


def capped_ai_usage(value):
    """A bundle's AI usage, capped at what a pre-fill gives."""
    return "none" if value == "none" else LOADED_AI_USAGE


# Allow-lists: the only fields of a bundle that reach a row. Anything
# else is dropped; MUST_BE_EMPTY refuses the bundle when set.
ENTRY_FIELDS = ("id", "author_username", "owner_is_user", "parent_id",
                "continuation_node_id", "linked_node_id", "node_type",
                "content", "token_count", "source_key", "origin",
                "provenance", "created_at", "embedding")
MUST_BE_EMPTY = ("llm_model", "prompt", "prompt_key", "tool_calls_meta")
EMBEDDING_FIELDS = ("model", "content_hash", "vector", "node_updated_at")
PROFILE_FIELDS = ("id", "content", "generated_by", "tokens_used",
                  "created_at", "source_tokens_used", "source_data_cutoff",
                  "source_origin_stats", "generation_type",
                  "parent_profile_id", "merged_profile_id", "window_set",
                  "covers_start", "source_rendered_at")
RECENT_FIELDS = ("content", "generated_by", "tokens_used", "created_at",
                 "source_data_cutoff", "source_tokens_covered", "profile_id")
# unlicensed_input: a version written from X API posts keeps its mark
# (#689; dump_rows.mark accepts only that value). A mark only restricts.
ARTIFACT_FIELDS = ("kind", "title", "description", "content",
                   "generated_by", "tokens_used", "created_at",
                   "unlicensed_input")
# Artifact kinds a pre-fill drafts.
ARTIFACT_KINDS = ("intentions",)


class LostClaim(Exception):
    """Another run took the load over (this run's heartbeat went stale)."""


def _now():
    return datetime.utcnow()


def _dispatch(load_id, countdown=0):
    """Send a run of the load (a module hook: tests run it inline)."""
    from backend.tasks.prefill_bundles import load_prefill_bundle
    load_prefill_bundle.apply_async(args=(load_id,), countdown=countdown)


# ── What a bundle may hold ────────────────────────────────────────────────

def _not_prefill(what):
    return pb.BundleError("not_prefill", f"The bundle holds {what} no "
                                         "pre-fill makes.")


def clean_entry(nd, dump_username):
    """The fields of a dumped entry a load writes, from the allow-list,
    with the load's own privacy and AI usage; or BundleError. An entry is
    a public post Loore fetched (origin "twitter", a pre-fill provenance,
    a source key), written by the bundle's account, with no model fields:
    anything else would also make an account nobody claimed look used."""
    from backend.utils.privacy import PREFILL_PROVENANCES
    if any(nd.get(k) for k in MUST_BE_EMPTY):
        raise _not_prefill("a model's or a session's entry")
    if (nd.get("origin") != "twitter" or not nd.get("source_key")
            or nd.get("provenance") not in PREFILL_PROVENANCES
            or nd.get("node_type", "user") != "user"
            or nd.get("owner_is_user", True) is not True
            or not isinstance(nd.get("content", ""), str)):
        raise _not_prefill("an entry")
    if (nd.get("author_username") or dump_username) != dump_username:
        raise pb.BundleError("foreign_author",
                             "An entry in the bundle is by another account.")
    out = {k: nd[k] for k in ENTRY_FIELDS if k in nd}
    out["privacy_level"] = LOADED_PRIVACY
    out["ai_usage"] = capped_ai_usage(nd.get("ai_usage"))
    out["token_count"] = max(0, int(out.get("token_count") or 0))
    emb = out.get("embedding")
    if emb is not None:
        if not isinstance(emb, dict) or not emb.get("model") or not emb.get("vector"):
            raise _not_prefill("an embedding")
        out["embedding"] = {k: emb.get(k) for k in EMBEDDING_FIELDS}
    return out


def clean_header(header):
    """The header's profile versions, recent contexts and artifacts from
    their allow-lists, private and "chat"; or BundleError. Todos, artifact
    kinds no pre-fill drafts and versions a person saved are refused. The
    header's account fields are never read."""
    if header.get("todos"):
        raise _not_prefill("a todo list")

    def pick(row, fields):
        out = {k: row[k] for k in fields if k in row}
        if out.get("generated_by") in PERSON_MADE:
            raise _not_prefill("a version a person saved")
        out["privacy_level"] = LOADED_PRIVACY
        out["ai_usage"] = capped_ai_usage(row.get("ai_usage"))
        return out
    profiles = [pick(p, PROFILE_FIELDS) for p in header.get("profiles") or []]
    recents = [pick(r, RECENT_FIELDS) for r in header.get("recent_contexts") or []]
    artifacts = []
    for a in header.get("artifacts") or []:
        if a.get("kind") not in ARTIFACT_KINDS:
            raise _not_prefill("an artifact")
        artifacts.append(pick(a, ARTIFACT_FIELDS))
    return profiles, recents, artifacts


# ── Who may receive a bundle ──────────────────────────────────────────────

def account_signed_in(user):
    """Someone signed in to the account (or it predates the record, which
    counts the same: it may be an early signup)."""
    from backend.utils.activity import sign_in_status
    return sign_in_status(user) != "never"


def account_node_exists(user_id, *conditions):
    """Whether an entry the account wrote or owns meets ``conditions``.
    Counted per column, with no LIMIT, so Postgres reads the account's
    entries through that column's index. ``.first()`` over an OR of the
    two columns made it scan the whole node table instead: under a LIMIT
    it expects an early match among the many rows it estimates, so it
    picks a scan that can stop at the first one, and for an account with
    no match (the usual case) that scan reads every row. Metadata only."""
    return any(db.session.query(func.count(Node.id)).filter(
        column == user_id, *conditions).scalar()
        for column in (Node.user_id, Node.human_owner_id))


def own_writing_reason(user_id):
    """Why the account counts as holding writing of its own, or None:
    "own_writing" for an entry or upload no pre-fill brought in, or a
    profile version the person wrote; "unlabelled_tweets" for tweets
    with no provenance (pre-fills made before 2026-09-21 left it empty).
    Those cannot be told apart from an upload without guessing: PR
    #691's labelling settles them. Metadata only.

    Left out: a first letters' reflection made ahead, and the thread of
    the question Loore asks a person without an invitation first
    (signup_reflection.thread_node_ids, A.202), the person's answers in
    it included. Loore asked for that writing at sign-up; counting it
    refused every later Yes without a word."""
    from backend.utils.cohort import made_ahead_node_ids
    from backend.utils.privacy import PREFILL_PROVENANCES
    from backend.utils.signup_reflection import thread_node_ids
    own = (Node.deleted_at.is_(None), Node.node_type != "llm")
    # A first letters' reflection made ahead is Loore's, not theirs, and
    # so is the first question's thread.
    made_ahead = sorted(made_ahead_node_ids(user_id) | thread_node_ids(user_id))
    if made_ahead:
        own += (Node.id.notin_(made_ahead),)
    unlabelled = (Node.origin == "twitter") & Node.provenance.is_(None)
    # Spelled out, not ~unlabelled: NOT of a NULL comparison (no origin)
    # would drop the row.
    labelled_or_not_a_tweet = or_(Node.origin.is_(None),
                                  Node.origin != "twitter",
                                  Node.provenance.isnot(None))
    if account_node_exists(
            user_id, *own,
            func.coalesce(Node.provenance, "").notin_(PREFILL_PROVENANCES),
            labelled_or_not_a_tweet):
        return "own_writing"
    if db.session.query(UserProfile.id).filter(
            UserProfile.user_id == user_id,
            UserProfile.generated_by.in_(PERSON_MADE)).first() is not None:
        return "own_writing"
    if account_node_exists(user_id, *own, unlabelled):
        return "unlabelled_tweets"
    return None


REFUSAL_MESSAGES = {
    "signed_in": "Someone has signed in to this account. Load only with "
                 "the force option.",
    "own_writing": "The account has writing of its own. Load only with the "
                   "force option.",
    "unlabelled_tweets": "The account holds tweets without a provenance "
                         "label (pre-fills before 2026-09-21); label them "
                         "first (#691), or load with the force option.",
}


ACCOUNT_STOP_MESSAGES = {
    "no_account": "The account no longer exists.",
    "deleted": "The account is deleted or being deleted.",
    "blocked": "An admin deactivated the account.",
    HELD_AS_SPAM: "The account is marked as spam and held. Remove the "
                  "mark or activate the account first.",
}


def account_stop(user):
    """Why nothing may be loaded into this account and no merge made for
    it, whatever else holds: "no_account", "deleted" (deleted, or its
    deletion or a purge of everything waits or runs: account_on_hold),
    "blocked" (an admin deactivated it: Deactivate sets deactivated_at
    and clears approved, Activate sets approved again and keeps
    deactivated_at, routes/admin.py) or HELD_AS_SPAM (payments on, the
    admin marked it as spam and did not approve it by hand:
    approval.held_as_spam, #713); else None. Checked at the Yes, at every
    run of a load before it reads storage and before each part, by the
    admin's "Make ready" before it reads storage for an account it knows,
    and by the merge before its model call."""
    from backend.utils.approval import held_as_spam
    from backend.utils.hidden_rows import account_on_hold
    if user is None:
        return "no_account"
    if user.deleted_at is not None or account_on_hold(user.id):
        return "deleted"
    if user.deactivated_at is not None and not user.approved:
        return "blocked"
    if held_as_spam(user):
        return HELD_AS_SPAM
    return None


def hard_refusal(user, x_id):
    """(code, message) when no bundle may be loaded into ``user`` at all,
    forced or not; else None. Checked when a load starts and at every
    run, since these can change while it runs."""
    from backend.utils.privacy import prefill_refusal
    stop = account_stop(user)
    if stop is not None:
        return stop, ACCOUNT_STOP_MESSAGES[stop]
    if str(user.twitter_id or "") != str(x_id):
        return ("x_id_mismatch",
                "The account's X id is not the bundle's X id.")
    return prefill_refusal(user)


def target_refusal(user, x_id, *, allow_signed_in, allow_own_writing):
    """hard_refusal, then the protections a forced admin load lifts."""
    refusal = hard_refusal(user, x_id)
    if refusal:
        return refusal
    if not allow_signed_in and account_signed_in(user):
        return "signed_in", REFUSAL_MESSAGES["signed_in"]
    if not allow_own_writing:
        reason = own_writing_reason(user.id)
        if reason:
            return reason, REFUSAL_MESSAGES[reason]
    return None


def let_in_when_ready(user):
    """The one place a bundle load lets a person in: after their own Yes,
    when the load is done (Peter, 2026-11-13: "lets them in when it is
    ready", no approval step). Never an account an admin blocked
    (deactivated_at) or marked as spam: those stay where the admin put
    them. Nothing else in this module sets ``approved``, ``approved_at``
    or ``plan``. Returns whether it let the account in; the caller
    commits.

    - Payments on (#697): #700's own ``approval.let_in``, as its gate does
      at a request, so its rules hold here too: the default "alpha" plan
      becomes "free" (the free period's step follows), and a deleted or
      system account is never let in. The gate has usually let the person
      in at their first request already; then this does nothing. With
      COHORT_V1 on and UNINVITED_FREE_PERIOD off, an account without a
      letter is not let in here either: it waits for the admin
      (free_period.waits_without_letter; Peter, 2026-12-14).
    - Payments off: ``approval.let_in`` approves nobody (everyone waits
      for the admin then), so the account is approved here as the admin's
      Activate approves it: one never approved, and one the gate let in
      while payments were on that waits again now (``waiting_again``)."""
    from backend.utils import approval
    if user.deactivated_at is not None or user.spam:
        return False
    if approval.approval_waived():
        if user.approved:
            return False
        # UNINVITED_FREE_PERIOD off (Peter, 2026-12-14): a person without
        # a letter waits for the admin, also when their material loads.
        from backend.utils.free_period import waits_without_letter
        if waits_without_letter(user):
            return False
        # The day's limit also holds for a person whose prepared material
        # loads (A.202): an account not prepared in advance is let in by
        # the request gate's own rule. One the admin prepared, as before.
        from backend.utils.trial_alerts import prepared_ahead
        if not prepared_ahead(user):
            return approval.let_in_at_gate(user, now=_now())
        return approval.let_in(user, now=_now())
    if user.approved and not approval.waiting_again(user):
        return False
    user.approved = True
    user.approved_at = _now()
    approval.approved_by_hand(user, by_admin=False)
    return True


# ── Starting a load ───────────────────────────────────────────────────────

def resolve_x_id(storage, query):
    """An X id from what the admin typed: digits are an X id, anything
    else a handle looked up in the bucket's handle index."""
    query = (query or "").strip().lstrip("@")
    if pb.valid_x_id(query):
        return query
    return pb.lookup_handle(storage, query)


def _latest_load(user_id, x_id=None, statuses=None):
    q = PrefillBundleLoad.query.filter(PrefillBundleLoad.user_id == user_id)
    if x_id is not None:
        q = q.filter(PrefillBundleLoad.x_id == str(x_id))
    if statuses is not None:
        q = q.filter(PrefillBundleLoad.status.in_(statuses))
    return q.order_by(PrefillBundleLoad.id.desc()).first()


def _fill_from_manifest(load, manifest):
    obj = manifest.get("object") or {}
    counts = manifest.get("counts") or {}
    load.handle = pb.clean_handle(manifest.get("handle"))
    load.bundle_sha256 = obj.get("sha256") or ""
    load.bundle_format = manifest.get("bundle_format")
    load.dump_format = manifest.get("dump_format")
    load.exported_at = pb.parse_time(manifest.get("exported_at"))
    load.newest_entry_at = pb.parse_time(manifest.get("newest_entry_at"))
    load.nodes_total = int(counts.get("nodes") or 0)
    load.members = obj.get("members")


def _new_account(x_id, handle):
    """An account for the bundle's X id under its handle (or a free
    variant of it), unapproved, as a whitelist opens one. Its owner's X
    sign-in finds it by the X id."""
    from backend.utils.new_accounts import person_account
    from backend.utils.reserved_usernames import (
        derive_available_username, validate_username)
    base = pb.clean_handle(handle) or f"x{x_id}"
    username = base if validate_username(base) is None else \
        derive_available_username(base)
    user = person_account(twitter_id=str(x_id), username=username,
                          approved=False)
    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        # A concurrent request (or the person's own X sign-in) made it.
        db.session.rollback()
        user = User.query.filter_by(twitter_id=str(x_id)).first()
        if user is None:
            raise
    return user


def start_admin_load(query, admin_id, *, force=False, merge=True,
                     dispatch=None):
    """The admin's "Make ready from prepared material". Returns (load,
    None) or (None, (code, message)). Safe to repeat: a load under way
    is returned as it is, a failed or stopped one continues in a new load
    (entries already there are skipped), and a finished one of the same
    bundle is not loaded again. Storage errors are StorageError.

    ``merge`` (the admin's option, on by default): when the bundle's final
    profile was written by another model than this account's merge model,
    merge the loaded windows again once, live (prefill_bundle_merge)."""
    if not pb.bundles_enabled():
        return None, ("disabled", "Pre-fill bundles are switched off here.")
    storage = pb.configured_storage()
    x_id = resolve_x_id(storage, query)
    if not x_id:
        return None, ("no_bundle", "No prepared material under that handle.")
    user = User.query.filter_by(twitter_id=str(x_id)).first()
    # An account that may receive nothing (deactivated, deleted, held as
    # spam) is refused before the bundle's manifest is read.
    stop = account_stop(user) if user is not None else None
    if stop is not None:
        return None, (stop, ACCOUNT_STOP_MESSAGES[stop])
    manifest = pb.read_manifest(storage, x_id)
    problem = pb.manifest_problem(manifest, x_id)
    if problem:
        return None, (problem.code, problem.message)
    if pb.exclusion(storage, x_id) is not None:
        return None, ("excluded", "This X id is on the exclusion list.")
    if user is None:
        user = _new_account(x_id, manifest.get("handle"))
    refusal = target_refusal(user, x_id, allow_signed_in=force,
                             allow_own_writing=force)
    if refusal:
        return None, refusal
    active = _latest_load(user.id, x_id, ACTIVE)
    if active is not None:
        return active, None
    sha = (manifest.get("object") or {}).get("sha256")
    done = _latest_load(user.id, x_id, ("done",))
    if done is not None and done.bundle_sha256 == sha:
        return None, ("already_loaded",
                      "This bundle is already loaded into the account.")
    now = _now()
    load = PrefillBundleLoad(
        user_id=user.id, x_id=str(x_id), origin="admin",
        requested_by_id=admin_id, forced=bool(force), approve_when_done=False,
        merge_wanted=bool(merge),
        status="queued", stage="header", heartbeat_at=now, created_at=now)
    _fill_from_manifest(load, manifest)
    db.session.add(load)
    db.session.commit()
    logger.info("Pre-fill bundle load %s queued by admin %s for user %s",
                load.id, admin_id, user.id)
    (dispatch or _dispatch)(load.id)
    return load, None


def maybe_start_self_load(user, dispatch=None):
    """On a Yes to "Start from your tweets": queue a check for the
    person's bundle. No storage call here: the background task looks for
    the bundle, and finding none changes nothing. Returns the load (the
    check), the one already under way or done, or None. A failed,
    stopped or refused earlier load does not block a new Yes: the new
    load skips what is already there. Never raises: the Yes itself is
    saved either way.

    An account held as spam (#732) gets no load: its Yes is kept as a
    check in HELD, never sent, so nothing is read and no model is called.
    Once the account is no longer held, a Yes or the person's next visit
    (``resume_after_hold``) sends that check, or a load the hold stopped,
    from where it was."""
    try:
        if not pb.bundles_enabled():
            return None
        if user.prefill_consent != "yes":
            return None
        # A deactivated, deleted or held account can still send its Yes
        # (the approval gate lets the account update through): no load.
        stop = account_stop(user)
        if stop is not None and stop != HELD_AS_SPAM:
            return None
        # The X id an X sign-in proved: twitter_handle is written only by
        # an X sign-in or Connect X (routes/auth.py), never by an admin.
        if not (user.twitter_id and user.twitter_handle) \
                or not pb.valid_x_id(user.twitter_id):
            return None
        x_id = str(user.twitter_id)
        current = _latest_load(user.id, x_id, ACTIVE + ("done",))
        if current is not None:
            return current
        held = _held_self_load(user.id, x_id)
        if stop == HELD_AS_SPAM:
            return _keep_held_yes(user.id, x_id, held)
        if held is not None:
            return _resume_held(held, dispatch or _dispatch)
        now = _now()
        load = PrefillBundleLoad(
            user_id=user.id, x_id=x_id, origin="self", approve_when_done=True,
            merge_wanted=True,
            status="queued", stage="check", bundle_sha256="",
            heartbeat_at=now, created_at=now)
        db.session.add(load)
        db.session.commit()
        (dispatch or _dispatch)(load.id)
        return load
    except Exception as e:  # noqa: BLE001 - the Yes must not fail
        db.session.rollback()
        logger.error("Could not start a pre-fill bundle load for user %s: %s",
                     getattr(user, "id", None), type(e).__name__)
        return None


def _held_self_load(user_id, x_id):
    """The newest load of the person's own Yes the spam hold stopped."""
    return PrefillBundleLoad.query.filter(
        PrefillBundleLoad.user_id == user_id,
        PrefillBundleLoad.x_id == str(x_id),
        PrefillBundleLoad.origin == "self",
        PrefillBundleLoad.status == HELD,
    ).order_by(PrefillBundleLoad.id.desc()).first()


def _keep_held_yes(user_id, x_id, held):
    """A Yes while the account is held as spam: a check in HELD that is
    never sent, so nothing is read and no model is called until the
    account is no longer held. One per account and X id: none is added
    while ``held`` (one kept already) exists. Returns None: no load."""
    if held is not None:
        return None
    now = _now()
    db.session.add(PrefillBundleLoad(
        user_id=user_id, x_id=str(x_id), origin="self",
        approve_when_done=True, merge_wanted=True, status=HELD,
        stage="check", error=HELD_AS_SPAM, bundle_sha256="",
        heartbeat_at=now, created_at=now, finished_at=now))
    db.session.commit()
    logger.info("Pre-fill bundle check for user %s kept: the account is "
                "held as spam", user_id)


def _resume_held(load, dispatch):
    """Send a load the spam hold stopped (HELD) from where it was: its
    entries, links and place stay. A final merge the hold skipped is made
    when the load finishes, as for any load."""
    now = _now()
    taken = db.session.execute(update(PrefillBundleLoad).where(
        PrefillBundleLoad.id == load.id, PrefillBundleLoad.status == HELD,
    ).values(status="queued", error=None, run_token=None, heartbeat_at=now,
             stalled_runs=0, finished_at=None)).rowcount
    if taken:
        db.session.execute(update(PrefillBundleLoad).where(
            PrefillBundleLoad.id == load.id,
            PrefillBundleLoad.merge_status == "skipped",
            PrefillBundleLoad.merge_error == HELD_AS_SPAM,
        ).values(merge_status=None, merge_error=None))
    db.session.commit()
    if taken:
        logger.info("Pre-fill bundle load %s for user %s sent again: the "
                    "account is no longer held", load.id, load.user_id)
        dispatch(load.id)
    return db.session.get(PrefillBundleLoad, load.id)


def _requeue_held_merge(load_id):
    """A finished load whose final merge the spam hold skipped: the merge
    is due again (one attempt as any other, under the account's lock)."""
    from backend.utils import prefill_bundle_merge as pbm
    taken = db.session.execute(update(PrefillBundleLoad).where(
        PrefillBundleLoad.id == load_id,
        PrefillBundleLoad.merge_status == "skipped",
        PrefillBundleLoad.merge_error == HELD_AS_SPAM,
    ).values(merge_status="due", merge_error=None,
             merge_heartbeat_at=_now())).rowcount
    db.session.commit()
    if taken:
        logger.info("Pre-fill bundle load %s: final merge due again, the "
                    "account is no longer held", load_id)
        pbm._dispatch(load_id)


def resume_after_hold(user, dispatch=None):
    """The person's next visit (GET /api/dashboard, which both apps call
    on every start and after every sign-in) once their account is no
    longer held as spam (#732): the Yes they gave goes on without being
    asked again. Their newest load is a check or load the hold stopped
    (HELD): it is sent from where it was (``maybe_start_self_load``); or
    it is done and the hold skipped its final merge: the merge is due
    again. Nothing while the account is still held. One indexed query
    for an account with a Yes and an X id, none for any other. Never
    raises: the visit goes on either way."""
    try:
        if not pb.bundles_enabled() or user.prefill_consent != "yes" \
                or not user.twitter_id:
            return None
        newest = _latest_load(user.id)
        if newest is None:
            return None
        if newest.status == HELD and newest.origin == "self":
            return maybe_start_self_load(user, dispatch=dispatch)
        if newest.status == "done" and newest.merge_status == "skipped" \
                and newest.merge_error == HELD_AS_SPAM \
                and account_stop(user) is None:
            _requeue_held_merge(newest.id)
        return None
    except Exception as e:  # noqa: BLE001 - the visit must not fail
        db.session.rollback()
        logger.error("Could not resume a pre-fill bundle load for user %s: "
                     "%s", getattr(user, "id", None), type(e).__name__)
        return None


# ── What the person and the admin see ─────────────────────────────────────

def starting_point(user_id):
    """The state of the account's newest load, for the person's screen:
    None, or {"status": "checking" | "preparing" | "ready" | "failed",
    "done", "total"}. A refused or stopped load, one the spam hold
    stopped, or no bundle, changes nothing for the person. (The screens
    read utils/prefill_offer.starting_point, which adds a fetch of tweets
    from the Community Archive, A.202.)"""
    load = shown_load(user_id)
    return load_point(load) if load is not None else None


def shown_load(user_id):
    """The account's newest load the person's screen follows (not one
    refused, stopped or held by the spam hold), or None."""
    return PrefillBundleLoad.query.filter(
        PrefillBundleLoad.user_id == user_id,
        PrefillBundleLoad.status.notin_(("refused", "stopped", HELD)),
    ).order_by(PrefillBundleLoad.id.desc()).first()


def load_point(load):
    """starting_point's dict for *load*, or None."""
    if load.status in ACTIVE:
        status = "checking" if load.stage == "check" else "preparing"
    else:
        status = {"done": "ready", "failed": "failed"}.get(load.status)
    if status is None:
        return None
    return {"status": status, "done": load.nodes_done,
            "total": load.nodes_total}


def serialize_load(load, user=None):
    """The admin's view of a load: metadata and counts only."""
    from backend.utils.timefmt import iso_utc
    if user is None:
        user = db.session.get(User, load.user_id)
    return {
        "id": load.id, "user_id": load.user_id,
        "username": user.username if user else None,
        "approved": bool(user.approved) if user else None,
        "x_id": load.x_id, "handle": load.handle, "origin": load.origin,
        "forced": load.forced, "status": load.status, "stage": load.stage,
        "error": load.error,
        "nodes_total": load.nodes_total, "nodes_done": load.nodes_done,
        "links_done": load.links_done, "created": load.created_count,
        "skipped": load.skipped_count, "relinked": load.relinked_count,
        "profiles": load.profiles_count, "artifacts": load.artifacts_count,
        "merge_status": load.merge_status, "merge_model": load.merge_model,
        "merge_error": load.merge_error,
        "exported_at": iso_utc(load.exported_at),
        "newest_entry_at": iso_utc(load.newest_entry_at),
        "created_at": iso_utc(load.created_at),
        "started_at": iso_utc(load.started_at),
        "finished_at": iso_utc(load.finished_at),
    }


def check(query):
    """What "Make ready" would do for ``query`` (handle or X id), for the
    admin's Check button: the bundle's metadata, the account it would go
    into, and why it would be refused. Reads no content. Storage errors
    are StorageError."""
    from backend.utils.activity import sign_in_status
    if not pb.bundles_enabled():
        return {"error": "Pre-fill bundles are switched off here.",
                "code": "disabled"}
    storage = pb.configured_storage()
    x_id = resolve_x_id(storage, query)
    if not x_id:
        return {"error": "No prepared material under that handle.",
                "code": "no_bundle"}
    manifest = pb.read_manifest(storage, x_id)
    problem = pb.manifest_problem(manifest, x_id)
    out = {"x_id": x_id}
    if problem:
        out.update(error=problem.message, code=problem.code)
        return out
    out["bundle"] = {
        "handle": manifest.get("handle"),
        "exported_at": manifest.get("exported_at"),
        "oldest_entry_at": manifest.get("oldest_entry_at"),
        "newest_entry_at": manifest.get("newest_entry_at"),
        "counts": manifest.get("counts") or {},
        "profile_generated_by": manifest.get("profile_generated_by"),
        "final_generated_by": manifest.get("final_generated_by"),
        "intentions_generated_by": manifest.get("intentions_generated_by"),
        # True or False from the export; None for a bundle exported before
        # it said (the load reads the entries then, #689).
        "x_api_input": manifest.get("x_api_input"),
        "bytes": (manifest.get("object") or {}).get("bytes"),
    }
    excluded = pb.exclusion(storage, x_id)
    if excluded is not None:
        out.update(error="This X id is on the exclusion list.",
                   code="excluded", excluded_reason=excluded.get("reason"))
        return out
    user = User.query.filter_by(twitter_id=str(x_id)).first()
    if user is None:
        handle = pb.clean_handle(manifest.get("handle"))
        holder = (User.query.filter(func.lower(User.username) == handle.lower())
                  .first() if handle else None)
        out["account"] = {"exists": False, "username": handle,
                          "username_taken_by_user_id":
                              holder.id if holder else None}
        return out
    out["account"] = {
        "exists": True, "user_id": user.id, "username": user.username,
        "approved": bool(user.approved), "sign_in": sign_in_status(user),
        "own_writing": own_writing_reason(user.id),
        "prefill_consent": user.prefill_consent,
    }
    refusal = target_refusal(user, x_id, allow_signed_in=False,
                             allow_own_writing=False)
    if refusal:
        out["refusal"] = {"code": refusal[0], "message": refusal[1]}
        forced = target_refusal(user, x_id, allow_signed_in=True,
                                allow_own_writing=True)
        out["refusal"]["forceable"] = forced is None
    last = _latest_load(user.id, x_id)
    if last is not None:
        out["last_load"] = serialize_load(last, user)
    return out


# ── Running a load ────────────────────────────────────────────────────────

def _claim(load_id):
    """Take the load for this run, or None when another run holds it or
    an earlier load into the same account is still under way (two loads
    started at once, by a double click or the admin and the person's
    Yes, run one after the other; the second then finds the entries
    there and adds nothing twice)."""
    now = _now()
    user_id = db.session.query(PrefillBundleLoad.user_id).filter(
        PrefillBundleLoad.id == load_id).scalar()
    if user_id is None:
        return None
    earlier = db.session.query(PrefillBundleLoad.id).filter(
        PrefillBundleLoad.user_id == user_id,
        PrefillBundleLoad.id < load_id,
        PrefillBundleLoad.status.in_(ACTIVE)).first()
    if earlier is not None:
        return None
    token = uuid4().hex
    taken = db.session.execute(
        update(PrefillBundleLoad).where(
            PrefillBundleLoad.id == load_id,
            PrefillBundleLoad.status.in_(ACTIVE),
            or_(PrefillBundleLoad.run_token.is_(None),
                PrefillBundleLoad.heartbeat_at.is_(None),
                PrefillBundleLoad.heartbeat_at < now - STALE_AFTER),
        ).values(run_token=token, heartbeat_at=now, status="running",
                 stalled_runs=PrefillBundleLoad.stalled_runs + 1,
                 started_at=func.coalesce(PrefillBundleLoad.started_at, now))
    ).rowcount
    db.session.commit()
    return token if taken else None


def _progress(load_id, token, **values):
    """Record progress in the current transaction, only while this run
    still holds the load; the caller commits."""
    values.setdefault("heartbeat_at", _now())
    held = db.session.execute(
        update(PrefillBundleLoad).where(
            PrefillBundleLoad.id == load_id,
            PrefillBundleLoad.run_token == token,
        ).values(**values)).rowcount
    if not held:
        raise LostClaim()


def _release(load_id, token):
    _progress(load_id, token, run_token=None)
    db.session.commit()


def _fail(load_id, token, code, status="failed"):
    db.session.rollback()
    db.session.execute(
        update(PrefillBundleLoad).where(
            PrefillBundleLoad.id == load_id,
            or_(PrefillBundleLoad.run_token == token,
                PrefillBundleLoad.run_token.is_(None)),
        ).values(status=status, error=str(code)[:255], run_token=None,
                 finished_at=_now()))
    db.session.commit()
    # Problems show: the admin sees the load as failed, and a fault
    # reaches the error monitor. A person's or an admin's choice (a no,
    # an exclusion) is no fault. A code only, never content.
    (logger.info if code in EXPECTED_STOPS else logger.error)(
        "Pre-fill bundle load %s %s: %s", load_id, status, code)


def _check_self_load(load, token, storage):
    """A Yes's check: is there a bundle for the person's X id that may be
    loaded? No bundle: the check is removed and nothing changes. A bundle
    that may not be loaded: the check is kept as "refused" (once per
    bundle and reason) for the admin to see. Else the load goes on. An
    account deactivated, deleted or held since its Yes: the check is
    removed before anything is read from storage; one held as spam keeps
    its check in HELD, unread, for when it is no longer held (#732)."""
    user = db.session.get(User, load.user_id)
    stop = account_stop(user)
    if stop == HELD_AS_SPAM:
        _progress(load.id, token, status=HELD, error=HELD_AS_SPAM,
                  run_token=None, finished_at=_now())
        db.session.commit()
        logger.info("Pre-fill bundle check %s for user %s kept unread: the "
                    "account is held as spam", load.id, load.user_id)
        return HELD
    if stop is not None:
        db.session.delete(load)
        db.session.commit()
        logger.info("Pre-fill bundle check for user %s not run: %s",
                    load.user_id, stop)
        return "refused"
    manifest = pb.read_manifest(storage, load.x_id)
    if manifest is None:
        db.session.delete(load)
        db.session.commit()
        return "no_bundle"
    problem = pb.manifest_problem(manifest, load.x_id)
    code = problem.code if problem else None
    if code is None and pb.exclusion(storage, load.x_id) is not None:
        code = "excluded"
    if code is None:
        refusal = target_refusal(user, load.x_id, allow_signed_in=True,
                                 allow_own_writing=False)
        code = refusal[0] if refusal else None
    sha = (manifest.get("object") or {}).get("sha256") or ""
    if code is not None:
        seen = PrefillBundleLoad.query.filter(
            PrefillBundleLoad.id != load.id,
            PrefillBundleLoad.user_id == load.user_id,
            PrefillBundleLoad.status == "refused",
            PrefillBundleLoad.bundle_sha256 == sha,
            PrefillBundleLoad.error == code).first()
        if seen is not None:
            db.session.delete(load)
            db.session.commit()
        else:
            _fill_from_manifest(load, manifest)
            load.status, load.error, load.run_token = "refused", code, None
            load.finished_at = _now()
            db.session.commit()
        (logger.error if problem else logger.info)(
            "Pre-fill bundle for user %s not loaded on their Yes: %s",
            load.user_id, code)
        return "refused"
    _fill_from_manifest(load, manifest)
    db.session.flush()
    _progress(load.id, token, stage="header")
    db.session.commit()
    return None


def _load_header(load, user, header, token, x_api=False):
    """The account's fields and everything small, in one commit. Rows the
    account already has from an earlier load of the material (same time,
    model and type) are not written again.

    ``x_api``: the bundle's entries hold X API input (verify_bundle). With
    it, or the header's own flag, the account's X API record is written
    first, in this commit, before any profile, context or intentions
    version (#689): those then read as Chat at most however the load
    ends, a no or a failed part after the header included."""
    from backend.utils.intentions_versions import KIND as INTENTIONS, protected_version
    from backend.utils.trial_alerts import prepared_ahead
    profiles, recents, artifacts = clean_header(header)
    uid = user.id
    if x_api or dump_rows.header_holds_x_api_input(header):
        dump_rows.record_x_api_posts(uid, "prefill_bundle")
    # The person's own Yes into an account they made: not prepared in
    # advance, so the day's limit also holds for them (utils/trial_alerts;
    # A.202). An account the admin prepared keeps its marks, as before.
    marks = load.origin != "self" or prepared_ahead(user)
    handle = pb.clean_handle(load.handle)
    if marks and handle and not user.prefilled_handle:
        # The handle the tweets came from; the X id proved it is theirs.
        # It is also what makes an account nobody signed in to known to
        # the deletion of unclaimed pre-filled accounts (#685).
        user.prefilled_handle = handle
    if marks:
        # As every pre-fill and load_user.py (#685): the account is made
        # ready ahead of its owner now, on this server's clock, never a
        # time in the bundle; the 90 days of an account nobody claims
        # count from here, also when it is loaded again.
        user.prefilled_at = _now()
    # As load_user.py: the public-only rule (#589, #687) never counts a
    # loaded account as public. While nobody has used the account, its
    # builds take Peter's choice for prepared accounts anyway, Luna for
    # the windows and Opus for the merges (profile_providers.
    # prepared_and_unused, 2026-12-14); after the first sign-in the
    # person's own rules apply: their provider, unless they agree to both.
    user.profile_private_read = True
    # As every pre-fill: a bootstrapped corpus is built on the Batch path.
    user.profile_force_batch = True
    # Nothing else of the account changes: not its time zone, consent,
    # sign-in, X handle, approval, plan, settings or defaults. Each is a
    # sign that a person used the account, and an account nobody claimed
    # must stay recognisable as unclaimed (#685).

    have = {(p.created_at, p.generated_by, p.generation_type): p.id
            for p in UserProfile.query.with_entities(
                UserProfile.created_at, UserProfile.generated_by,
                UserProfile.generation_type, UserProfile.id).filter(
                UserProfile.user_id == uid)}
    profile_map, made = {}, []
    for pf in profiles:
        key = (dump_rows.dt(pf.get("created_at")),
               pf.get("generated_by") or "import",
               pf.get("generation_type") or "initial")
        if key[0] is not None and key in have:
            profile_map[pf.get("id")] = have[key]
            continue
        row = dump_rows.new_profile(pf, uid)
        db.session.add(row)
        db.session.flush()
        profile_map[pf.get("id")] = row.id
        made.append(pf)
    dump_rows.remap_profile_links(made, profile_map)

    def seen(model, *extra):
        return {tuple(r) for r in db.session.query(
            model.created_at, model.generated_by, *extra).filter(
            model.user_id == uid)}

    have_rc = seen(UserRecentContext)
    for rc in recents:
        if (dump_rows.dt(rc.get("created_at")), rc.get("generated_by") or "import") in have_rc:
            continue
        db.session.add(dump_rows.new_recent_context(
            rc, uid, profile_map.get(rc.get("profile_id"))))
    # The user's edit wins (#412): intentions the person wrote stay.
    kept_intentions = protected_version(uid)
    have_a = seen(UserArtifact, UserArtifact.kind)
    count = 0
    for a in artifacts:
        if a.get("kind") == INTENTIONS and kept_intentions is not None:
            continue
        key = (dump_rows.dt(a.get("created_at")),
               a.get("generated_by") or "import", a.get("kind"))
        if key in have_a:
            continue
        db.session.add(dump_rows.new_artifact(a, uid))
        count += 1
    _progress(load.id, token, stage="nodes", profiles_count=len(made),
              artifacts_count=count, stalled_runs=0)
    db.session.commit()


def _node_chunk(load, uid, storage, dump_username, token):
    """Pass 1: write the next part's entries. False when none are left.
    Every entry is cleaned (clean_entry) before the chunk writes
    anything."""
    from backend.utils.encryption import new_dek
    members = load.members or []
    index = pb.member_at(members, load.nodes_done)
    if index is None:
        _progress(load.id, token, stage="links", stalled_runs=0)
        db.session.commit()
        return False
    batch = [clean_entry(nd, dump_username)
             for nd in pb.read_member(storage, load.x_id, members[index])]
    # Already in the account (a load run again, or a pre-fill made here
    # before): matched on the tweet's key. Metadata only.
    keys = [nd["source_key"] for nd in batch]
    existing = dict(db.session.query(Node.source_key, Node.id).filter(
        Node.human_owner_id == uid, Node.source_key.in_(keys))) if keys else {}
    # An entry's updated_at is when it was stored here (the deletion of
    # unclaimed accounts, #685, counts from the first one), not when the
    # lab stored it.
    stored_at = _now()
    dek = None
    created = skipped = 0
    x_api = False
    for nd in batch:
        key = nd["source_key"]
        if key in existing:
            db.session.add(PrefillBundleNodeMap(
                load_id=load.id, old_id=nd["id"], new_id=existing[key],
                created=False, user_id=uid))
            skipped += 1
            continue
        if dek is None:
            dek = new_dek() or False   # False: encryption is off here
        x_api = x_api or dump_rows.holds_x_api_input(nd)
        node = dump_rows.new_node(nd, uid, uid, dek=dek or None)
        node.updated_at = stored_at
        db.session.add(node)
        db.session.flush()
        existing[key] = node.id
        db.session.add(PrefillBundleNodeMap(
            load_id=load.id, old_id=nd["id"], new_id=node.id, created=True,
            user_id=uid))
        if nd.get("embedding"):
            emb = dump_rows.new_embedding(nd["embedding"], node.id, uid)
            emb.node_updated_at = stored_at   # still matches the entry
            db.session.add(emb)
        created += 1
    if x_api:
        # Posts fetched through the X API (#689). The header step wrote
        # the record already (it read every part first); this holds for
        # a load whose header step ran before it did. Never a second row.
        dump_rows.record_x_api_posts(uid, "prefill_bundle")
    _progress(load.id, token, nodes_done=load.nodes_done + len(batch),
              created_count=load.created_count + created,
              skipped_count=load.skipped_count + skipped, stalled_runs=0)
    db.session.commit()
    db.session.expunge_all()
    return True


def _link_chunk(load, storage, token):
    """Pass 2: point the next part's entries at their parents and
    continuations, up to the entries pass 1 wrote (all of them, or as
    many as were loaded before a no). An entry this load wrote gets its
    links; one that was already there gets only links it lacks (a load
    a no stopped earlier left them unset). False when none are left."""
    members = load.members or []
    index = pb.member_at(members, load.links_done)
    if index is None or load.links_done >= load.nodes_done:
        _progress(load.id, token, stage="finish", stalled_runs=0)
        db.session.commit()
        return False
    batch = pb.read_member(storage, load.x_id, members[index])
    linked = [nd for nd in batch
              if any(nd.get(c) for c in dump_rows.LINK_COLUMNS)]
    relinked = 0
    if linked:
        wanted = {nd["id"] for nd in linked}
        wanted |= {nd[c] for nd in linked for c in dump_rows.LINK_COLUMNS
                   if nd.get(c)}
        mapped = {r.old_id: (r.new_id, r.created)
                  for r in PrefillBundleNodeMap.query.filter(
                      PrefillBundleNodeMap.load_id == load.id,
                      PrefillBundleNodeMap.old_id.in_(wanted))}
        kept = [mapped[nd["id"]][0] for nd in linked
                if nd["id"] in mapped and not mapped[nd["id"]][1]]
        current = {row[0]: row[1:] for row in db.session.query(
            Node.id, Node.parent_id, Node.continuation_node_id,
            Node.linked_node_id).filter(Node.id.in_(kept))} if kept else {}
        for nd in linked:
            own = mapped.get(nd["id"])
            if own is None:
                continue
            values = {c: mapped[nd[c]][0] for c in dump_rows.LINK_COLUMNS
                      if nd.get(c) in mapped}
            if not own[1]:
                have = dict(zip(dump_rows.LINK_COLUMNS, current.get(own[0], ())))
                values = {c: v for c, v in values.items() if have.get(c) is None}
            if values:
                # updated_at kept: the entry was stored, not edited (its
                # embedding stays current; #685 reads it as the store time).
                values["updated_at"] = Node.updated_at
                db.session.query(Node).filter(Node.id == own[0]).update(
                    values, synchronize_session=False)
                relinked += 1
    _progress(load.id, token, links_done=load.links_done + len(batch),
              relinked_count=load.relinked_count + relinked, stalled_runs=0)
    db.session.commit()
    db.session.expunge_all()
    return True


def _finish(load, token, dispatch):
    """Done, or stopped by a no. Only a done load of the person's own Yes
    lets them in. A load that asks for the final merge again (#698,
    prefill_bundle_merge) first waits for it, at most MERGE_WAIT: the load
    stays "running" in stage "merge", so the person still sees "Preparing
    your starting point…", and the profile they first read is the merged
    one."""
    from backend.utils import prefill_bundle_merge as pbm
    PrefillBundleNodeMap.query.filter_by(load_id=load.id).delete(
        synchronize_session=False)
    user = db.session.get(User, load.user_id)
    declined = load.error == "prefill_declined" or user.prefill_consent == "no"
    if not declined and load.merge_wanted and load.merge_status is None:
        now = _now()
        _progress(load.id, token, stage="merge", merge_status="due",
                  merge_started_at=now, merge_heartbeat_at=now,
                  run_token=None)
        db.session.commit()
        pbm._dispatch(load.id)
        dispatch(load.id, countdown=pbm.MERGE_POLL_SECONDS)
        return "merging"
    approved = False
    if load.approve_when_done and not declined:
        approved = let_in_when_ready(user)
    _progress(load.id, token, status="stopped" if declined else "done",
              stage="done", error="prefill_declined" if declined else None,
              run_token=None, finished_at=_now())
    db.session.commit()
    logger.info("Pre-fill bundle load %s %s for user %s: %s entries "
                "created, %s already there, %s relinked%s", load.id,
                "stopped by a no" if declined else "done", load.user_id,
                load.created_count, load.skipped_count, load.relinked_count,
                ", account let in" if approved else "")
    return "stopped" if declined else "done"


def _stop_status(load_id, code):
    """How a BundleError ``code`` ends the load: (status, error). A no
    before anything was loaded stops it: nothing to show the person. The
    spam hold keeps it where it is until the account is no longer held
    (#732), except a load a no already cut short (it was linking what it
    had loaded): that one ends as the no ends it, stopped, and a later
    Yes loads the rest in a new load. Anything else is a failure the
    admin sees."""
    if code == "prefill_declined":
        return "stopped", code
    if code != HELD_AS_SPAM:
        return "failed", code
    db.session.rollback()
    declined = db.session.query(PrefillBundleLoad.error).filter(
        PrefillBundleLoad.id == load_id).scalar() == "prefill_declined"
    return ("stopped", "prefill_declined") if declined else (HELD, code)


def _stop_reason(load, user, storage):
    """Why the load must stop now (a code), or None. A no is not a stop
    here: _work links what was loaded first."""
    if load.stalled_runs > MAX_STALLED_RUNS:
        return "stalled"
    refusal = hard_refusal(user, load.x_id)
    if refusal and refusal[0] != "prefill_declined":
        return refusal[0]
    if pb.exclusion(storage, load.x_id) is not None:
        return "excluded"
    return None


def _work(load_id, token, storage, user, deadline, max_chunks):
    """The header, then parts of entries and of links, until the load
    reaches "finish" or the run's time (or part count) is up. Returns the
    stage reached. A no given meanwhile ends pass 1 where it is: the
    entries loaded so far are linked and stay (#662)."""
    load = db.session.get(PrefillBundleLoad, load_id)
    x_api = False
    if load.stage == "header":
        if user.prefill_consent == "no":
            raise pb.BundleError("prefill_declined", "The person said no.")
        # Every part checked before anything is written; each is checked
        # again when it is read, in case the object changes meanwhile.
        # The same read says whether any entry holds X API input (#689).
        x_api = pb.verify_bundle(storage, load.x_id, load.members,
                                 load.bundle_sha256)
    header = pb.read_member(storage, load.x_id, load.members[0])[0]
    dump_username = (header.get("user") or {}).get("username")
    if load.stage == "header":
        _load_header(load, user, header, token, x_api=x_api)
    steps = 0
    while time.monotonic() < deadline and (max_chunks is None or steps < max_chunks):
        load = db.session.get(PrefillBundleLoad, load_id)
        if load.stage in ("nodes", "links"):
            # Deactivated, deleted or held as spam meanwhile: stopped
            # before the next part is read, not at the next run (#732).
            stop = account_stop(db.session.get(User, load.user_id))
            if stop is not None:
                raise pb.BundleError(stop, stop)
        if load.stage == "nodes":
            consent = db.session.query(User.prefill_consent).filter(
                User.id == load.user_id).scalar()
            if consent == "no":
                _progress(load_id, token, stage="links",
                          error="prefill_declined")
                db.session.commit()
                continue
            _node_chunk(load, load.user_id, storage, dump_username, token)
        elif load.stage == "links":
            _link_chunk(load, storage, token)
        else:
            break
        steps += 1
    return db.session.get(PrefillBundleLoad, load_id).stage


def run_load(load_id, *, budget=RUN_SECONDS, dispatch=None, max_chunks=None):
    """One run of a load (the task's body). Works until the load is done
    or ``budget`` seconds have passed (or ``max_chunks`` parts, a tests
    hook), then sends the next run. Returns "done", "stopped",
    "continuing", "failed", "refused", "no_bundle", "held" (the account
    is held as spam: kept for later, #732), "retrying", "busy" (another
    run holds it), "lost" or "disabled"."""
    dispatch = dispatch or _dispatch
    if not pb.bundles_enabled():
        return "disabled"   # the beat resumes it once switched on again
    token = _claim(load_id)
    if token is None:
        return "busy"
    deadline = time.monotonic() + budget
    try:
        storage = pb.configured_storage()
        load = db.session.get(PrefillBundleLoad, load_id)
        if load.stage == "check":
            outcome = _check_self_load(load, token, storage)
            if outcome is not None:
                return outcome
            load = db.session.get(PrefillBundleLoad, load_id)
        user = db.session.get(User, load.user_id)
        reason = _stop_reason(load, user, storage)
        if reason:
            raise pb.BundleError(reason, reason)
        if load.stage == "merge":
            # Waiting for the final merge: done when it ended or the wait
            # is over (the merge then goes on in the background).
            from backend.utils import prefill_bundle_merge as pbm
            if pbm.merge_waiting_over(load):
                return _finish(load, token, dispatch)
            _progress(load_id, token, stalled_runs=0, run_token=None)
            db.session.commit()
            dispatch(load_id, countdown=pbm.MERGE_POLL_SECONDS)
            return "continuing"
        stage = _work(load_id, token, storage, user, deadline, max_chunks)
        if stage == "finish":
            return _finish(db.session.get(PrefillBundleLoad, load_id), token,
                           dispatch)
        _release(load_id, token)
        dispatch(load_id)
        return "continuing"
    except LostClaim:
        db.session.rollback()
        return "lost"
    except pb.BundleError as e:
        status, code = _stop_status(load_id, e.code)
        _fail(load_id, token, code, status=status)
        return status
    except Exception as e:  # noqa: BLE001 - storage errors included: retried
        db.session.rollback()
        logger.warning("Pre-fill bundle load %s: a run stopped (%s); "
                       "trying again", load_id, type(e).__name__)
        try:
            _release(load_id, token)
        except Exception:  # noqa: BLE001 - the beat resumes it when stale
            db.session.rollback()
            return "retrying"
        dispatch(load_id, countdown=RETRY_COUNTDOWN_SECONDS)
        return "retrying"


def stalled_load_ids():
    """Loads to send again (the beat): queued or running, with no
    heartbeat for STALE_AFTER. Their heartbeat is moved to now, so one
    waiting in the queue is not sent again on every beat."""
    if not pb.bundles_enabled():
        return []
    now = _now()
    ids = [i for (i,) in db.session.query(PrefillBundleLoad.id).filter(
        PrefillBundleLoad.status.in_(ACTIVE),
        or_(PrefillBundleLoad.heartbeat_at.is_(None),
            PrefillBundleLoad.heartbeat_at < now - STALE_AFTER))]
    if ids:
        db.session.query(PrefillBundleLoad).filter(
            PrefillBundleLoad.id.in_(ids)).update(
            {PrefillBundleLoad.heartbeat_at: now,
             PrefillBundleLoad.run_token: None},
            synchronize_session=False)
        db.session.commit()
    return ids
