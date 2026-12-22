"""Background node creation for large archive imports.

``import_twitter_archive`` streams the rows the analyze step stashed on
disk (see backend/utils/twitter_archive.py), creates nodes in committed
batches, and reports progress through the Celery task state so the
frontend can poll ``GET /api/import/status/<task_id>``.

Why a task: a 60k-tweet archive means tens of thousands of nodes, each
with its own KMS-wrapped DEK. That is minutes of work — far past what a
request should hold open, and it used to run inside the confirm request
with the whole tweet list in memory twice (request body + Python).

Progress meta always carries ``user_id``, and the confirm request records
the task's owner (utils/task_owner), so the status endpoint answers for
the user's own import only, a failed one included.
"""
import json
import time
from datetime import datetime, timezone

from sqlalchemy.exc import IntegrityError

from celery.utils.log import get_task_logger

from backend.celery_app import celery, flask_app
from backend.utils.heavy_slot import HeavyTask

logger = get_task_logger(__name__)

BATCH_SIZE = 500


@celery.task(bind=True, base=HeavyTask,
             name="backend.tasks.imports.import_twitter_archive")
def import_twitter_archive(self, user_id, token, options):
    """options: import_type, include_replies, privacy_level, ai_usage,
    on_deleted (already resolved by the confirm request)."""
    return import_twitter_archive_impl(
        lambda **meta: self.update_state(**meta), user_id, token, options,
        task_id=self.request.id)


def _held_import_key(user_id, token, task_id):
    """The account's import key the confirm took for this job
    (twitter_archive.IMPORT_LOCK_KEY), held by this run from now on with
    the running TTL; an unlocked stand-in for a job queued before the
    key existed (no task id)."""
    from backend.utils import run_locks
    from backend.utils import twitter_archive as ta
    lock = run_locks.RunLock(ta.import_lock_key(user_id),
                             ta.import_lock_token(task_id, token),
                             ta.IMPORT_RUNNING_TTL)
    if task_id:
        lock.adopt()
    return lock


def _beat(lock):
    """Refresh the job's key. Another confirm took it after it expired
    (the job waited past IMPORT_QUEUED_TTL): this job goes on without it."""
    from backend.utils import run_locks
    try:
        lock.beat()
    except run_locks.RunLockLost:
        logger.warning("Twitter import key was taken by another confirm")


def import_twitter_archive_impl(update_state, user_id, token, options,
                                task_id=None):
    """The task's work, with ``update_state`` passed in so it can run
    without a worker. The account's import key is refreshed from a thread
    while it runs and freed however it ends."""
    from backend.utils import run_locks
    from backend.utils import twitter_archive as ta
    with flask_app.app_context():
        lock = _held_import_key(user_id, token, task_id)
        try:
            with run_locks.heartbeat(lock, ta.IMPORT_BEAT_SECONDS):
                return _import_from_stash(update_state, user_id, token,
                                          options, lock)
        finally:
            lock.release()


def _import_from_stash(update_state, user_id, token, options, lock):
    from backend.extensions import db
    from backend.routes.import_data import (
        PROVENANCE_ARCHIVE_UPLOAD, PROVENANCE_IMPORT_CA,
        _ARCHIVE_EXPIRED_MESSAGE, _queued_privacy, create_twitter_nodes)
    from backend.utils import own_tweets
    from backend.utils import twitter_archive as ta
    from backend.utils.task_owner import UserFacingTaskError

    _beat(lock)
    path = ta.stash_path(user_id, token)
    if path is None or not path.exists():
        # Written for the user: /import/status returns it as it is.
        raise UserFacingTaskError(
            own_tweets.EXPIRED_MESSAGE
            if options.get("source") == own_tweets.STASH_SOURCE
            else _ARCHIVE_EXPIRED_MESSAGE)
    # How the tweets reached Loore, from the stash the server wrote: the
    # person's own upload, or their own tweets fetched from the Community
    # Archive (A.184).
    provenance = (PROVENANCE_IMPORT_CA
                  if ta.stash_source(path) == own_tweets.STASH_SOURCE
                  else PROVENANCE_ARCHIVE_UPLOAD)
    # Fetched tweets always bring their replies in (Peter, 2026-12-18),
    # whatever the options say (the confirm sets it too).
    include_replies = (provenance == PROVENANCE_IMPORT_CA
                       or bool(options.get("include_replies", False)))

    total = ta.stash_count(path)
    # How the read behind a fetched stash went (own_tweets.analyze); read
    # before the stash goes.
    read_info = (ta.stash_read(path) if provenance == PROVENANCE_IMPORT_CA
                 else None)
    from backend.tasks.profile_batch import mark_import_activity

    def progress(done):
        update_state(state="PROGRESS", meta={
            "user_id": user_id, "done": done, "total": total,
        })
        # A running import holds the profile build back (#598): at the
        # start and after every committed batch.
        mark_import_activity(user_id)
        _beat(lock)

    progress(0)
    privacy_level, private_note = _queued_privacy(options)
    try:
        result = create_twitter_nodes(
            user_id=user_id,
            rows=ta.stash_iter(path),
            total=total,
            import_type=options.get("import_type", "separate_nodes"),
            include_replies=include_replies,
            privacy_level=privacy_level,
            ai_usage=options.get("ai_usage", "none"),
            on_deleted=options.get("on_deleted"),
            provenance=provenance,
            batch_size=BATCH_SIZE,
            on_progress=progress,
        )
    except Exception:
        db.session.rollback()
        logger.exception("Twitter import failed for user %s", user_id)
        raise
    finally:
        ta.stash_delete(path)

    if read_info is not None:
        # The import finished: every tweet the read covered is an entry,
        # replies included. Recording it never fails the import.
        try:
            own_tweets.record_full_read(user_id, read_info)
        except Exception as e:  # noqa: BLE001
            db.session.rollback()
            logger.warning("Own tweets read for user %s not recorded: %s",
                           user_id, type(e).__name__)
    result["user_id"] = user_id
    if private_note:
        result["private_note"] = private_note
    return result


@celery.task(bind=True,
             name="backend.tasks.imports.analyze_own_community_archive")
def analyze_own_community_archive(self, user_id):
    """The Import page's "Your tweets from the Community Archive": read the
    account's own tweets from the archive into a stash for the confirm
    dialog (utils/own_tweets.analyze). A network read, not a heavy job:
    the import that follows takes the heavy slot."""
    return analyze_own_community_archive_impl(
        lambda **meta: self.update_state(**meta), user_id,
        task_id=self.request.id)


def analyze_own_community_archive_impl(update_state, user_id, task_id=None):
    """The task's work, with ``update_state`` passed in so it runs without
    a worker. The account's fetch lock (own_tweets.LOCK_KEY) is held from
    the start, refreshed from a thread and freed however it ends. Progress
    meta carries ``user_id`` (the status route answers its owner only)
    and ``done``, the tweets read so far."""
    from backend.routes.external import CA_FETCH_BEAT_SECONDS
    from backend.utils import own_tweets, run_locks
    from backend.utils.task_owner import UserFacingTaskError
    with flask_app.app_context():
        lock = own_tweets.held_lock(user_id, task_id or "")
        try:
            try:
                lock.beat()
            except run_locks.RunLockLost:
                logger.warning("Own Community Archive fetch key was taken "
                               "by another fetch")

            def progress(read):
                update_state(state="PROGRESS", meta={
                    "user_id": user_id, "done": read, "total": None})

            progress(0)
            with run_locks.heartbeat(lock, CA_FETCH_BEAT_SECONDS):
                try:
                    result = own_tweets.analyze(user_id, on_page=progress)
                except own_tweets.OwnTweetsError as e:
                    # Written for the person: /import/status returns it.
                    raise UserFacingTaskError(str(e)) from e
        finally:
            lock.release()
    result["user_id"] = user_id
    return result


def snapshot_dir_for(config):
    """Where the Community Archive parquet snapshot lives: configured dir, or
    ``<data>/community-archive`` next to the audio/import stashes."""
    import pathlib
    configured = config.get("COMMUNITY_ARCHIVE_SNAPSHOT_DIR")
    if configured:
        return pathlib.Path(configured)
    from backend.utils.twitter_archive import STASH_ROOT
    return STASH_ROOT.parent / "community-archive"


@celery.task(base=HeavyTask,
             name="backend.tasks.imports.refresh_community_archive_snapshot")
def refresh_community_archive_snapshot(first_copy=False):
    """Beat sweep (every 30 min), and queued by every read before it
    renders (ca_feed.request_snapshot_refresh): keep the cached Community
    Archive export current, so a read started after the nightly export
    (~07:00 UTC) reads that day. A read never waits for the 900 MB
    download: it reads the cached export and the next read gets the new
    one. A refresh that finds another one downloading returns at once.
    The sweep maintains only a snapshot that exists, so staging does not
    download a gigabyte per deploy on its own. The first copy comes from
    the pre-fill import, the CLI, or *first_copy*: a read that found no
    export queues this with it (ca_feed.request_snapshot_refresh, #435
    review), so the first glean on a fresh machine starts the fetch.

    With COMMUNITY_ARCHIVE_API_KEY set and the export stale (or absent),
    it then caches the current day window from API v1 for Glean
    (ca_feed.refresh_v1_day_for_read, #688): once per window, the runs
    after that find it cached and send no request.

    When a new export is there, the pool of public people drops the facts
    whose post it no longer holds (introduction_jobs.after_new_export;
    nothing while INTRODUCTIONS_V1 is off)."""
    with flask_app.app_context():
        return refresh_community_archive_impl(
            snapshot_dir_for(flask_app.config), first_copy)


def refresh_community_archive_impl(snapshot_dir, first_copy=False):
    """The refresh task's work. Runs inside an app context; testable
    without Celery."""
    from backend.utils.ca_feed import (
        fetch_first_snapshot, refresh_snapshot_for_read,
        refresh_v1_day_for_read,
    )
    from backend.utils.community_archive import snapshot_export_id
    from backend.utils.introduction_jobs import after_new_export
    before = snapshot_export_id(snapshot_dir)
    if first_copy:
        export_id = fetch_first_snapshot(snapshot_dir, log=logger)
    else:
        export_id = refresh_snapshot_for_read(snapshot_dir, log=logger)
    v1_day = refresh_v1_day_for_read(snapshot_dir, log=logger)
    if snapshot_export_id(snapshot_dir) != before:
        after_new_export()
    return {"export_id": export_id, "api_v1_day": v1_day}


class PrefillRefused(RuntimeError):
    """The account may not be pre-filled: its owner said no to the tweet
    seed, or set AI usage to None (utils.privacy.prefill_refusal)."""


def _raise_if_prefill_refused(user):
    """Checked again when the task runs, not only by the admin route: the
    account setting or the consent can change while it is queued (#346)."""
    from backend.utils.privacy import prefill_refusal
    refusal = prefill_refusal(user)
    if refusal:
        raise PrefillRefused(refusal[1])


def prefill_community_archive_impl(user_id, handle, options, update_state=None,
                                   seed_now=True):
    """Fetch @handle's tweets from the Community Archive into the user's
    account (origin="twitter", private, AI-readable) and pin the user to
    the BATCH profile pipeline before the import's profile handoff runs,
    so a bootstrapped corpus never triggers a synchronous (full-price)
    build. Runs inside an app context; testable without Celery.

    The latest daily export first, then only the newer tweets through API
    v1 (_prefill_export_then_newer, #712). Needs COMMUNITY_ARCHIVE_API_KEY
    (#721): without it the account lookup fails with the message naming
    the key."""
    from backend.models import User
    from backend.utils import community_archive as ca

    started = time.monotonic()

    def state(stage, done, total):
        if update_state:
            update_state(state="PROGRESS", meta={
                "user_id": user_id, "stage": stage, "done": done,
                "total": total, "handle": handle,
            })

    user = User.query.get(user_id)
    if not user:
        raise RuntimeError(f"User {user_id} not found")
    try:
        _raise_if_prefill_refused(user)
    except PrefillRefused:
        # A no given while this pre-fill's follow-up run waited: what the
        # earlier run staged goes too (#712).
        _delete_prefill_stashes(user_id)
        raise
    from backend.utils.x_identity import resolve_x_id, XIdUnresolved
    try:
        # A background task, not a request: the archive's own timeout, not
        # the whitelist's request budget (a slow archive query is fine here).
        resolved = resolve_x_id(handle, x_lookup=False, timeout=ca.TIMEOUT)
    except XIdUnresolved as e:
        raise ca.CommunityArchiveError(e.message) from e
    # The one account record for this pre-fill. Its id passed the check
    # below and is the id the tweets are read for; nothing re-resolves the
    # handle after this (a stale snapshot can map it to a former holder).
    account = resolved.account
    _check_x_id_conflict(user, account["account_id"], account["username"])
    return _prefill_export_then_newer(user, account, options, state,
                                      seed_now, started)


class _CollectedTweets:
    """A pre-fill's archive rows as the importer's compact rows, each tweet
    once (by tweet id, whichever source brought it first). ``seen`` holds
    every tweet id taken, retweets and empty tweets included; ``retweets``
    counts the retweets compact_row dropped, like the native import."""

    def __init__(self):
        self.rows, self.seen, self.retweets = [], set(), 0

    def add(self, raw):
        from backend.utils import community_archive as ca
        from backend.utils import twitter_archive as ta
        tweet_id = str(raw["tweet_id"])
        if tweet_id in self.seen:
            return
        self.seen.add(tweet_id)
        row = ta.compact_row(ca.to_export_entry(raw)["tweet"])
        if row is None:
            self.retweets += 1
        else:
            self.rows.append(row)

    def reset(self):
        self.__init__()


def _archive_covered_tweet_ids(user_id):
    """The tweet ids the account already holds as entries (source key
    ``twitter:<id>``, soft-deleted ones included) that came from a read
    covering everything older than them: a Community Archive pre-fill
    (provenance prefill_ca, read to the timeline's end or down to an
    export) or the person's own archive upload (archive_upload). Only those
    may stop the newest-first read (#712: "everything older is in the
    export"). Entries from the X API pre-fill (prefill_x, only the newest
    ~3,200 posts of that day) and entries with no provenance are left out:
    a page of them would stop the read with the older history unread. The
    import still deduplicates them by tweet id. Scoped like the importer's
    dedup (_load_source_key_index): on the importing human."""
    from backend.extensions import db
    from backend.models import Node
    from backend.routes.import_data import (
        PROVENANCE_ARCHIVE_UPLOAD, PROVENANCE_PREFILL_CA)
    prefix = "twitter:"
    keys = db.session.query(Node.source_key).filter(
        Node.human_owner_id == user_id,
        Node.source_key.like(prefix + "%"),
        Node.provenance.in_((PROVENANCE_PREFILL_CA, PROVENANCE_ARCHIVE_UPLOAD)))
    return {key[len(prefix):] for (key,) in keys}


def _delete_prefill_stashes(user_id, account_id=None):
    """Delete the tweets a Community Archive pre-fill staged for this user
    (all of the user's stashes when the account is not known yet): a no to
    the tweet seed deletes them at once, also when it comes between two
    runs of one pre-fill."""
    import shutil
    from backend.utils.twitter_archive import STASH_ROOT
    root = STASH_ROOT.parent / "ca-prefill"
    if not root.is_dir():
        return
    if account_id is not None:
        shutil.rmtree(_prefill_stash_dir(user_id, account_id),
                      ignore_errors=True)
        return
    for stash in root.glob(f"{int(user_id)}-*"):
        shutil.rmtree(stash, ignore_errors=True)


def _latest_export(snapshot_dir, handle, state):
    """The export a pre-fill reads first (#712): the archive's latest daily
    export, downloaded when the archive has published one newer than the
    cached copy (ca.ensure_snapshot; Glean's refresh normally has it
    already). When the archive cannot be asked, the cached copy; with none
    cached, None, and the API read covers the whole account."""
    from backend.utils import community_archive as ca
    from backend.utils.ca_feed import _describe_failure
    try:
        return ca.ensure_snapshot(
            snapshot_dir, on_progress=lambda name, done, total: state(
                f"downloading {name}", done >> 20,
                (total >> 20) if total else None))
    except Exception as e:  # noqa: BLE001 - the API read covers what it lacks
        cached = ca.snapshot_export_id(snapshot_dir)
        logger.warning(
            "Community Archive pre-fill (@%s): the latest export could not "
            "be fetched (%s); %s", handle, _describe_failure(e),
            f"reading the cached export {cached}" if cached
            else "reading the account through API v1 only")
        return cached


def _prefill_export_then_newer(user, account, options, state, seed_now,
                               started):
    """The pre-fill with an API key (#712, Peter 2026-11-20):

    1. The account's tweets from the latest daily export (_latest_export),
       scanned for this one account (ca.iter_tweets_parquet: a filtered
       scan, ``batch`` rows in memory at a time).
    2. The newer ones through API v1, newest first, until the first page
       on which every tweet is already known: in the export (retweets and
       empty tweets included, which never become entries) or an entry of
       this account from a Community Archive pre-fill or the person's own
       archive upload (_archive_covered_tweet_ids; not the X API pull's).
       Everything older is assumed to be in the export. An account the
       export does not hold is read whole. The read is staged on disk
       with its cursor, resumable as in #690. ``options["force_parquet"]``
       ("export only") skips this step.
    3. One import of both, deduplicated by tweet id. A tweet the account
       already holds stays that one entry with its provenance: one from
       the X API pull keeps prefill_x, its text and Chat at most.

    The owner's no to the tweet seed is asked again before the first
    request and after every page: it stops the read, sends no further
    request and deletes what was staged. New entries come from the
    Community Archive, so they carry its provenance (prefill_ca), as
    before."""
    import shutil
    from flask import current_app
    from backend.extensions import db
    from backend.routes.import_data import PROVENANCE_PREFILL_CA
    from backend.utils import community_archive as ca
    from backend.utils.ca_feed import _describe_failure

    account_id = str(account["account_id"])
    handle = account["username"]
    expected = account.get("num_tweets") or None
    export_only = bool(options.get("force_parquet"))
    collected = _CollectedTweets()

    snapshot_dir = snapshot_dir_for(current_app.config)
    export_id = _latest_export(snapshot_dir, handle, state)
    state("fetching", 0, expected)
    if export_id:
        try:
            with ca.snapshot_read_lock(snapshot_dir):
                for raw in ca.iter_tweets_parquet(
                        account_id, snapshot_dir,
                        on_page=lambda n: state("fetching", n, expected)):
                    collected.add(raw)
        except Exception as e:  # noqa: BLE001 - as if there were no export
            logger.warning(
                "Community Archive pre-fill (@%s): export %s could not be "
                "read (%s); reading the account through API v1 only",
                handle, export_id, _describe_failure(e))
            collected.reset()
            export_id = None
    from_export = len(collected.seen)

    stash, stage = None, None
    try:
        # A no given while the export was read sends no request.
        db.session.refresh(user)
        _raise_if_prefill_refused(user)
        if export_only and not from_export:
            raise ca.CommunityArchiveError(
                f"@{handle}: the Community Archive export {export_id} does "
                "not hold this account; without \"export only\" the "
                "pre-fill reads it through the API" if export_id else
                f"@{handle}: no Community Archive export is available for "
                "\"export only\"")
        if not export_only:
            stash = _prefill_stash_dir(user.id, account_id)
            # Known: the export's tweets for this account (collected.seen
            # holds exactly those until the staged rows are added below)
            # and the account's entries from a read that covered everything
            # older (_archive_covered_tweet_ids).
            in_account = _archive_covered_tweet_ids(user.id)

            def is_known(tweet_id):
                return tweet_id in collected.seen or tweet_id in in_account

            def on_page(fetched):
                state("fetching", from_export + fetched, expected)
                db.session.refresh(user)
                _raise_if_prefill_refused(user)

            stage = ca.stage_newer_tweets_v1(
                account_id, stash, is_known=is_known,
                run_seconds=max(0.0, PREFILL_V1_RUN_SECONDS
                                - (time.monotonic() - started)),
                on_page=on_page)
            if not stage["done"]:
                raise PrefillContinues(stage["fetched"], stage["requests"])
            for raw in ca.iter_staged_tweets(stash):
                collected.add(raw)
        result = _import_prefill_rows(
            user.id, handle, collected.rows, options, state, seed_now,
            no_rows_error=ca.CommunityArchiveError, x_id=account_id,
            provenance=PROVENANCE_PREFILL_CA)
    except PrefillRefused:
        # Also a stash an earlier run of this pre-fill left (a no given
        # while the follow-up run waited).
        _delete_prefill_stashes(user.id, account_id)
        raise
    requests = stage["requests"] if stage else 0
    result.update({
        "source": "export" if export_only else "export+api-v1",
        "export_id": export_id,
        # Tweets the export held for the account, and those only the API
        # had; retweets included (they are counted, never imported).
        "from_export": from_export,
        "from_api": len(collected.seen) - from_export,
        "api_fetched": stage["fetched"] if stage else 0,
        "api_requests": requests,
        "api_stop": stage["stopped"] if stage else None,
        "archived": len(collected.seen),
        "retweets_skipped": collected.retweets,
        "account_num_tweets": account.get("num_tweets") or 0,
    })
    logger.info(
        "Community Archive pre-fill for user %s (@%s): %d tweets from export "
        "%s, %d newer through API v1 in %d timeline requests (%s); %d "
        "entries created", user.id, handle, from_export, export_id or "none",
        result["from_api"], requests,
        "export only" if export_only else {
            ca.STOP_KNOWN_PAGE: "stopped at a page of known tweets",
            ca.STOP_END: "read to the end of the timeline",
        }.get(result["api_stop"], result["api_stop"]),
        result.get("created") or 0)
    if stash is not None:
        shutil.rmtree(stash, ignore_errors=True)
    return result


# A pre-fill through API v1 (#688) pages for at most this long in one run,
# counted from the start of the run (the export step included, #712), then
# continues in a follow-up run of the same task from its stored cursor.
# Heuristic: 30 min of paging is ~1,800 requests at the key's 60 a minute
# (~360k tweets, the largest account in the archive), and leaves the import
# of the rows 25 min before the 55-min soft time limit.
PREFILL_V1_RUN_SECONDS = 30 * 60
# Follow-up runs one pre-fill may take; past them it fails with a message
# saying that running it again continues where it stopped. Heuristic: 8
# runs of 30 min hold any account read at one request every 2 s.
PREFILL_V1_MAX_CONTINUATIONS = 8
PREFILL_V1_CONTINUE_COUNTDOWN = 5  # seconds, as the chat import's resume
# A stash nobody resumed for this long is deleted by the next pre-fill.
PREFILL_STASH_MAX_AGE_SECONDS = 7 * 24 * 3600


class PrefillContinues(Exception):
    """The pre-fill's API v1 read used its run's time; the stash holds what
    it read and the next run continues from the cursor."""

    def __init__(self, fetched, requests=None):
        super().__init__(f"{fetched} tweets read so far; continuing")
        self.fetched = fetched
        self.requests = requests


def _continue_prefill(task, user_id, handle, stop):
    """Send the pre-fill's next run (raises celery's Retry), or, past
    PREFILL_V1_MAX_CONTINUATIONS, fail with what the admin can do."""
    from backend.utils.community_archive import CommunityArchiveError
    if task.request.retries >= PREFILL_V1_MAX_CONTINUATIONS:
        raise CommunityArchiveError(
            f"@{handle}: {stop.fetched} tweets read in "
            f"{PREFILL_V1_MAX_CONTINUATIONS + 1} runs and not finished; run "
            "the pre-fill again to continue where it stopped")
    logger.info("Community Archive pre-fill for user %s (@%s): %d tweets "
                "read in %s timeline requests; continuing in a new run",
                user_id, handle, stop.fetched,
                "?" if stop.requests is None else stop.requests)
    raise task.retry(countdown=PREFILL_V1_CONTINUE_COUNTDOWN)


def _prefill_stash_dir(user_id, account_id):
    """Where a pre-fill stages an account's tweets (public tweets, deleted
    once imported), next to the X API pre-fill's stash; stashes older than
    PREFILL_STASH_MAX_AGE_SECONDS are deleted on the way."""
    import shutil
    import time
    from backend.utils.twitter_archive import STASH_ROOT
    root = STASH_ROOT.parent / "ca-prefill"
    root.mkdir(parents=True, exist_ok=True)
    for old in root.iterdir():
        try:
            if time.time() - old.stat().st_mtime > PREFILL_STASH_MAX_AGE_SECONDS:
                shutil.rmtree(old, ignore_errors=True)
        except OSError:
            continue
    from backend.utils.community_archive import _v1_account_path
    return root / f"{int(user_id)}-{_v1_account_path(account_id)}"


class PrefillIdConflict(RuntimeError):
    """The handle's X account is not the account being filled: the account
    already signs in with a different X id, or another account already
    signs in with this one. Raised before anything is fetched or imported;
    the message is what the admin sees in the pre-fill status."""


def _check_x_id_conflict(user, x_id, handle):
    """Stop a pre-fill whose X account contradicts the target account.

    Filling user A with @handle whose X id belongs to user B, or with a
    handle that is not the X account A signs in with, is a wrong-account
    pre-fill: it would import someone else's tweets, or build two accounts
    for one person. Neither is repaired by a warning in a log nobody reads,
    so the pre-fill fails here with a readable message instead. An account
    with no X id is fine (it may get this id, see _stamp_x_id)."""
    from backend.models import User
    x_id = str(x_id)
    if user.twitter_id is not None and user.twitter_id != x_id:
        raise PrefillIdConflict(
            f"@{handle} is X account {x_id}, but user {user.id} (@{user.username}) "
            f"signs in with X account {user.twitter_id}; pre-fill stopped before importing")
    holder = User.query.filter(User.twitter_id == x_id, User.id != user.id).first()
    if holder is not None:
        raise PrefillIdConflict(
            f"@{handle} (X id {x_id}) already signs in as user {holder.id} "
            f"(@{holder.username}); pre-fill into user {user.id} (@{user.username}) "
            "stopped before importing — that would make two accounts for one person")


def _holder_note(holder):
    """Who holds the X id this pre-fill wanted to attach, in words that
    say what happened: the owner signing in and getting a fresh account is
    one thing, a concurrent job stamping another placeholder is another,
    and an account from before sign-ins were recorded is neither for sure."""
    from backend.utils.activity import sign_in_status
    status = sign_in_status(holder)
    if status == "signed-in":
        return (f"the owner signed in with X during the pre-fill and got user {holder.id} "
                f"(@{holder.username}); X id not attached — two accounts for one person")
    if status == "never":
        return (f"another placeholder, user {holder.id} (@{holder.username}), got this X id "
                "meanwhile (a concurrent pre-fill or the backfill); X id not attached — two "
                "placeholders for one X account, keep one")
    created = f"{holder.created_at:%Y-%m-%d}" if holder.created_at else "?"
    return (f"user {holder.id} (@{holder.username}) already has this X id; it has no sign-in "
            f"on record but predates the record (created {created}), so it may be an early X "
            "signup — X id not attached; check with the person before deleting anything")


def _stamp_x_id(user, x_id):
    """Give a pre-filled account that has no login yet the X id of the
    handle it was filled from, so its owner's X login finds it by id (X
    logins never match on handle). Only an account with no login of its
    own gets it: attaching an X id to an account that signs in by email
    would hand that account to the handle's owner without the account's
    owner ever proving control of the X account, and an account that
    already has an X id is never re-keyed — the id that passed
    _check_x_id_conflict is the only one that may be attached, and only
    where there is none.

    The write is conditional (``WHERE twitter_id IS NULL``) and committed
    here, so a concurrent pre-fill or backfill that stamped the account
    after this task read it is not overwritten; anything set on ``user``
    before must already be committed. Returns the result fields:
    ``x_id``, ``x_id_stamped`` and, when not stamped, ``x_id_note``."""
    from sqlalchemy import update
    from backend.extensions import db
    from backend.models import User
    x_id = str(x_id)
    if user.twitter_id == x_id:
        return {"x_id": x_id, "x_id_stamped": False,
                "x_id_note": "account already signs in with this X account"}
    if user.twitter_id is not None:
        return {"x_id": x_id, "x_id_stamped": False,
                "x_id_note": (f"account signs in with X account {user.twitter_id}; "
                              "X id not changed")}
    if user.email is not None:
        return {"x_id": x_id, "x_id_stamped": False,
                "x_id_note": ("account signs in by email; X id not attached — the "
                              "owner can only add X by signing in with it (Connect X)")}
    # Re-checked here, not only up front: the owner may have signed in
    # with X while the tweets were being fetched.
    holder = User.query.filter(User.twitter_id == x_id, User.id != user.id).first()
    if holder is not None:
        return {"x_id": x_id, "x_id_stamped": False, "x_id_note": _holder_note(holder)}
    try:
        rows = db.session.execute(
            update(User).where(User.id == user.id, User.twitter_id.is_(None))
            .values(twitter_id=x_id)).rowcount
        db.session.commit()
    except IntegrityError:
        # Another row took the id between the check above and this write.
        db.session.rollback()
        holder = User.query.filter(User.twitter_id == x_id, User.id != user.id).first()
        note = (_holder_note(holder) if holder is not None
                else "another account took this X id meanwhile; X id not attached")
        return {"x_id": x_id, "x_id_stamped": False, "x_id_note": note}
    db.session.refresh(user)
    if rows == 0:
        # Stamped after this task read the account: not ours to change.
        if user.twitter_id == x_id:
            note = "X id attached meanwhile by another job (a concurrent pre-fill or the backfill)"
        else:
            note = f"another job attached X account {user.twitter_id} meanwhile; X id not changed"
        return {"x_id": x_id, "x_id_stamped": False, "x_id_note": note}
    return {"x_id": x_id, "x_id_stamped": True, "x_id_note": None}


def _import_prefill_rows(user_id, handle, rows, options, state, seed_now,
                         no_rows_error=RuntimeError, x_id=None, *,
                         provenance):
    """Shared tail of every admin pre-fill: sort the compact rows, pin the
    user to the BATCH profile pipeline, create private twitter-origin nodes,
    and kick the batch seeder. ``handle`` is the canonical username the
    tweets came from (stored as ``prefilled_handle``); ``x_id`` its numeric
    X id, stamped on a login-less account so its owner's X login finds it
    (the result says whether it was, and why not). ``provenance`` names the
    source the caller fetched from (Node.provenance: prefill_ca / prefill_x)."""
    from backend.extensions import db
    from backend.models import User
    from backend.routes.import_data import create_twitter_nodes
    from backend.utils import twitter_archive as ta

    rows.sort(key=lambda r: ta._sort_key(r["created_at"]))
    total = len(rows)
    if total == 0:
        raise no_rows_error(f"@{handle}: no own tweets found")

    # Pin BEFORE create_twitter_nodes: its profile handoff consults
    # use_batch_for_user and must route to the seeder, not the sync task.
    user = User.query.get(user_id)
    # Asked again after the fetch, which can take minutes: a no given in
    # Settings meanwhile (#662) brings nothing in.
    db.session.refresh(user)
    _raise_if_prefill_refused(user)
    user.profile_force_batch = True
    if not options.get("self_requested"):
        user.prefilled_handle = handle
        # The account is (made) ready ahead of its owner now: the 90 days
        # after which it is deleted if nobody claims it count from here,
        # also when the admin pre-fills it again (#685). Not for the
        # person's own Yes (utils/prefill_offer.run_fill, A.202): they
        # made the account, so it is not prepared in advance, and it
        # stays in the day's count of new accounts (utils/trial_alerts).
        user.prefilled_at = datetime.utcnow()
    db.session.commit()
    x_id_result = _stamp_x_id(user, x_id) if x_id else {}

    state("importing", 0, total)
    try:
        result = create_twitter_nodes(
            user_id=user_id,
            rows=iter(rows),
            total=total,
            import_type="separate_nodes",
            include_replies=bool(options.get("include_replies", True)),
            privacy_level="private",
            ai_usage=options.get("ai_usage", "chat"),
            on_deleted=None,
            provenance=provenance,
            batch_size=BATCH_SIZE,
            on_progress=lambda done: state("importing", done, total),
            # Loore's own fetch: tweets already in the account (an earlier
            # pre-fill, the person's own X archive) are matched on the
            # tweet id and keep the settings they have.
            settings_to_matched=False,
        )
    except Exception:
        db.session.rollback()
        raise
    # Whether the seeder will build for this account is its own gate,
    # evaluated here for the admin's result line (the regen flag it sets
    # when due is the one the seed sets anyway). Reading the flag instead
    # raced the seed task the handoff dispatches and reported "below
    # threshold" for every pre-fill since the chunk planner (2026-09-04..15).
    from backend.tasks.profile_batch import (
        _should_seed, _latest_non_integration_profile,
        seed_profile_batch_for_user)
    from backend.utils.chunk_plan import next_build_threshold
    user = User.query.get(user_id)
    # An import skips the refusal backoff (#368, voice review 2026-10-01).
    queued = bool(user.profile_batch_pending
                  or _should_seed(user, ignore_backoff=True))
    if queued and seed_now and not user.profile_batch_pending:
        # Don't wait for the hourly seeder (which skips unapproved
        # accounts): submit this user's first chunk now. The handoff in
        # create_twitter_nodes seeds too, but only for Voice-Mode plans;
        # a second seed is harmless (pipeline lock + pending guard).
        seed_profile_batch_for_user.delay(user_id, ignore_backoff=True)
    latest = _latest_non_integration_profile(user_id)
    covered = (latest.source_tokens_used or 0) if latest else 0
    result.update({
        "user_id": user_id, "handle": handle, "total": total, "stage": "done",
        "profile_batch_queued": queued,
        **x_id_result,
        # The ladder step the account's total must reach for the next
        # from-scratch build (None once the account is past the ladder).
        "profile_threshold_tokens": next_build_threshold(covered),
        # Importer's approximate count over the rows offered (incl. any
        # deduped as already imported).
        "imported_tokens": sum(r.get("token_count") or 0 for r in rows),
    })
    return result


def prefill_x_api_impl(user_id, handle, options, update_state=None, seed_now=True):
    """Pull @handle's most recent own posts straight from the X API (paid,
    ~$0.005/post; capped by the timeline endpoint at ~3,200) into the
    user's account, then hand off to the same batch-profile tail as the
    Community Archive pre-fill. ``options["max_tweets"]`` bounds the pull
    (clamped to min(cap, account's tweet_count))."""
    from flask import current_app
    from backend.models import User
    from backend.utils import twitter_archive as ta
    from backend.utils import x_api

    def state(stage, done, total):
        if update_state:
            update_state(state="PROGRESS", meta={
                "user_id": user_id, "stage": stage, "done": done,
                "total": total, "handle": handle,
            })

    user = User.query.get(user_id)
    if not user:
        raise RuntimeError(f"User {user_id} not found")
    _raise_if_prefill_refused(user)
    creds = (current_app.config.get("TWITTER_API_KEY"),
             current_app.config.get("TWITTER_API_SECRET"))
    from backend.utils.x_identity import resolve_x_id, XIdUnresolved
    try:
        # archive=False: the paid pull needs X's own record (tweet_count,
        # protected). The user read is billed to this account by the
        # resolver whether or not the pre-fill goes ahead.
        resolved = resolve_x_id(handle, x_lookup=True, archive=False,
                                cost_user_id=user_id, creds=creds,
                                timeout=x_api.TIMEOUT)  # a task, not a request
    except XIdUnresolved as e:
        raise x_api.XApiError(e.message) from e
    account = resolved.account
    # Before the paid pull: a wrong-account pre-fill must not cost more
    # than the lookup already did.
    _check_x_id_conflict(user, account["id"], account["username"])
    if account["protected"]:
        raise x_api.XApiError(f"@{account['username']} is protected — app-only auth can't read the timeline")
    expected = x_api.fetchable(account["tweet_count"], options.get("max_tweets"))
    if expected == 0:
        raise x_api.XApiError(f"@{account['username']}: nothing to fetch")
    state("fetching", 0, expected)

    # Keep an independent copy of every paid-for post as raw v2 JSON under
    # <data>/x-api/ (one file per pull), separate from the user's account
    # and its nodes — the fetch is billable and the account may be deleted.
    dump_path = x_api_dump_path(account["username"])
    rows, seen, retweets, fetch_error = [], set(), 0, None
    with open(dump_path, "w", encoding="utf-8") as dump:
        dump.write(json.dumps({
            "_meta": "loore x-api pre-fill", "fetched_at": datetime.now(timezone.utc).isoformat(),
            "account": account, "max_tweets": expected, "for_user_id": user_id,
        }) + "\n")
        try:
            for entry in x_api.iter_user_tweets(
                    account["id"], creds, max_tweets=expected,
                    on_page=lambda n: state("fetching", n, expected),
                    on_raw=lambda t, users: dump.write(json.dumps(
                        {**t, "_reply_to_username": users.get(t.get("in_reply_to_user_id"))}) + "\n")):
                tweet = entry["tweet"]
                if tweet["id_str"] in seen:
                    continue
                seen.add(tweet["id_str"])
                row = ta.compact_row(tweet)
                if row is None:
                    retweets += 1
                else:
                    rows.append(row)
        except x_api.XApiError as e:
            # Credits depleted (402), rate limit (429), transient 5xx…:
            # every post already returned has been billed, so keep it —
            # log the cost, import what we have, report the pull as
            # partial. Only a pull that got nothing is a hard failure.
            fetch_error = str(e)
            logger.warning("X API pre-fill for @%s stopped after %d posts: %s",
                           account["username"], len(seen), e)
    logger.info("X API pre-fill: %d posts for @%s saved to %s", len(seen), account["username"], dump_path)
    # Bill the pull to the target user's ledger (same table the admin
    # Spent columns and cost_report.py read): posts read. The user read
    # was logged by resolve_x_id (request_type x_id_lookup).
    from backend.extensions import db
    from backend.models import APICostLog
    db.session.add(APICostLog(
        user_id=user_id, model_id="x-api/timeline", request_type="x_prefill",
        request_ref=f"@{account['username']}"[:64], input_tokens=0, output_tokens=0,
        cost_microdollars=x_api.cost_microdollars(len(seen), user_reads=0)))
    db.session.commit()
    if fetch_error and not seen:
        raise x_api.XApiError(fetch_error)
    from backend.routes.import_data import PROVENANCE_PREFILL_X
    result = _import_prefill_rows(user_id, account["username"], rows, options,
                                  state, seed_now, no_rows_error=x_api.XApiError,
                                  x_id=account.get("id"),
                                  provenance=PROVENANCE_PREFILL_X)
    result.update({
        "source": "x-api",
        "fetched": len(seen), "retweets_skipped": retweets,
        "account_num_tweets": account.get("tweet_count") or 0,
        "est_cost_usd": x_api.estimate_cost(len(seen)),
        "dump_path": str(dump_path),
        "partial": bool(fetch_error), "fetch_error": fetch_error,
    })
    return result


def x_api_dump_path(handle):
    """``<data>/x-api/<handle>-<UTC stamp>.jsonl`` next to the audio/import
    stashes (AUDIO_STORAGE_PATH's parent — /home/.../write-or-perish/data
    on prod). Created on demand."""
    from backend.utils.twitter_archive import STASH_ROOT
    d = STASH_ROOT.parent / "x-api"
    d.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    return d / f"{handle}-{stamp}.jsonl"


@celery.task(bind=True, base=HeavyTask,
             name="backend.tasks.imports.prefill_community_archive",
             max_retries=PREFILL_V1_MAX_CONTINUATIONS)
def prefill_community_archive(self, user_id, handle, options):
    """Admin pre-fill (see prefill_community_archive_impl). A read through
    API v1 that used its run's time continues in a follow-up run of this
    task (same id, so the admin's status poll follows it; the heavy slot
    is free in between)."""
    with flask_app.app_context():
        try:
            return prefill_community_archive_impl(
                user_id, handle, options or {}, update_state=self.update_state)
        except PrefillContinues as e:
            return _continue_prefill(self, user_id, handle, e)
        except Exception:
            logger.exception("Community Archive pre-fill failed for user %s (@%s)",
                             user_id, handle)
            raise


@celery.task(bind=True, base=HeavyTask,
             name="backend.tasks.imports.prefill_x_api")
def prefill_x_api(self, user_id, handle, options):
    """Admin pre-fill via the X API (see prefill_x_api_impl)."""
    with flask_app.app_context():
        try:
            return prefill_x_api_impl(
                user_id, handle, options or {}, update_state=self.update_state)
        except Exception:
            logger.exception("X API pre-fill failed for user %s (@%s)", user_id, handle)
            raise
