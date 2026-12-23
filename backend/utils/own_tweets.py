"""Your own tweets from the Community Archive, as your entries (A.184).

Peter, 2026-12-11: the Import page offers "Your tweets from the Community
Archive" to accounts whose X handle Loore knows and brings them in as the
person's own entries, and a fetch of one's own handle on References
points there; "we need to explain the choice. Importing them as ones
entries makes them go into the user profile, etc. While as references it
only allows them to be searched and referenced".

Whose tweets. Loore reads the archive by an X account id the person
proved is theirs, never by a handle from a request:

- the id an X sign-in or Connect X proved: ``User.twitter_id`` together
  with ``User.twitter_handle``, which only those two write (routes/auth;
  a pre-fill stamps twitter_id on an account nobody has signed in to,
  never the handle; prefill_bundle_load reads the same pair as proof);
- else the id X's OAuth returned when the person connected their X
  bookmarks (``ExternalAccount``, provider "twitter").

The archive's API v1 reads an account's timeline by that id, so neither
a handle the person typed nor one re-registered by someone else can bring
another person's tweets in as their writing. The handle is only shown.

The read (``read_own_tweets``): newest first, V1_TWEET_PAGE_LIMIT tweets
a request, until the timeline ends, until a page on which every tweet
that would become an entry, original or reply, already is one from a
read that covered everything older (known_tweet_keys; #712's rule for the
pre-fill) and at least one of which is a reply, or until MAX_TWEETS
tweets are read. The tweets go to the X
archive import's stash, marked as from the archive
(twitter_archive.stash_rows), and the same confirm dialog and import job
bring them in, replies always included (Peter, 2026-12-18: as the
accounts Loore prepares from the archive), with provenance import_ca
(routes/import_data.PROVENANCE_IMPORT_CA).
"""
import http.client
import logging
import urllib.error

from backend.extensions import db

log = logging.getLogger(__name__)

# The stash's source (twitter_archive.stash_rows): the import job reads
# the entries' provenance from it.
STASH_SOURCE = "community_archive"

# ── Heuristics (named here, listed in the PR) ─────────────────────────────
# Tweets one fetch reads at most: the reference fetch's cap
# (routes/external.CA_FETCH_MAX_ITEMS), 50 requests of 200. An account
# with more gets its newest MAX_TWEETS, and the dialog says so and points
# to the X archive file, which has no such cap.
MAX_TWEETS = 10_000
# One fetch of an account is queued or running at a time: a run lock with
# the reference fetch's times (routes/external.CA_FETCH_QUEUED_TTL,
# CA_FETCH_RUNNING_TTL, CA_FETCH_BEAT_SECONDS), under its own key so the
# two never answer for each other's task. The fetches a day are counted
# with the reference fetch's (CA_FETCH_COUNT_KEY, CA_FETCHES_PER_DAY):
# both read the archive with Loore's one key.
LOCK_KEY = "loore:ca_own_import:{user_id}"

# Words the person reads (the status route returns them as they are).
NO_X_ACCOUNT_MESSAGE = (
    "Loore doesn't know your X account. Sign in with X, or connect X on "
    "your Account page, and try again.")
NOT_IN_ARCHIVE_MESSAGE = (
    "The Community Archive has no tweets of @{handle}. It holds only the "
    "tweets people have uploaded to it. To bring in your tweets, use "
    "Import Tweets with the archive file X lets you download.")
NO_OWN_TWEETS_MESSAGE = (
    "The Community Archive holds only retweets of @{handle}, so there is "
    "nothing of yours to import.")
UNAVAILABLE_MESSAGE = (
    "Loore can't read the Community Archive right now. Please try again "
    "later.")
EXPIRED_MESSAGE = (
    "These tweets are no longer waiting to be imported. Please fetch them "
    "again.")

# The errors of a read that did not get an answer: the archive is down or
# slow, or its key is not set (CommunityArchiveError, its subclasses).
_READ_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError,
                http.client.HTTPException, ValueError)


def verified_x_account(user):
    """``{"x_id", "handle", "via"}`` for the X account Loore knows is
    *user*'s, or None. ``via`` is "sign_in" (X sign-in or Connect X) or
    "bookmarks" (the X bookmarks connection). Metadata only."""
    from backend.models import ExternalAccount
    from backend.utils.prefill_bundles import valid_x_id
    if user is None or not isinstance(getattr(user, "id", None), int):
        return None
    handle = _clean(user.twitter_handle)
    if handle and valid_x_id(user.twitter_id):
        return {"x_id": str(user.twitter_id), "handle": handle,
                "via": "sign_in"}
    account = ExternalAccount.query.filter_by(
        user_id=user.id, provider="twitter").first()
    if account is not None:
        handle = _clean(account.handle)
        if handle and valid_x_id(account.external_user_id):
            return {"x_id": str(account.external_user_id), "handle": handle,
                    "via": "bookmarks"}
    return None


def _clean(handle):
    """A stored handle without its "@", or None (not text, or empty)."""
    if not isinstance(handle, str):
        return None
    return handle.strip().lstrip("@") or None


def offered_handle(user):
    """The handle the Import page's card names, or None: no card."""
    account = verified_x_account(user)
    return account["handle"] if account else None


def known_tweet_keys(user_id):
    """The source keys (``twitter:<id>``) of the account's entries that
    came from a read covering everything older than them: a Community
    Archive pre-fill, the person's own archive upload, or this import
    (soft-deleted ones included). A page of only these, with a reply
    among them, stops the read (#712's rule, read_own_tweets); a pre-fill
    through the X API reads only the newest ~3,200 posts, so its entries
    never stop it. Scoped like the importer's dedup, on the importing
    human. Metadata only."""
    from backend.models import Node
    from backend.routes.import_data import (
        PROVENANCE_ARCHIVE_UPLOAD, PROVENANCE_IMPORT_CA,
        PROVENANCE_PREFILL_CA)
    rows = db.session.query(Node.source_key).filter(
        Node.human_owner_id == user_id,
        Node.source_key.like("twitter:%"),
        Node.provenance.in_((PROVENANCE_PREFILL_CA, PROVENANCE_ARCHIVE_UPLOAD,
                             PROVENANCE_IMPORT_CA)))
    return {key for (key,) in rows}


def _compact(raw):
    """The importer's compact row for an archive row, or None for a
    retweet or a row without an id or a date."""
    from backend.utils import community_archive as ca
    from backend.utils import twitter_archive as ta
    if not raw.get("tweet_id") or not raw.get("created_at"):
        return None
    try:
        return ta.compact_row(ca.to_export_entry(raw)["tweet"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _importable(row):
    """Whether the import would make an entry of *row* (create_twitter_nodes
    leaves out tweets without text and text above the per-entry cap)."""
    from backend.utils.node_split import NODE_CHAR_CAP
    text = row.get("full_text") or ""
    return bool(text.strip()) and len(text) <= NODE_CHAR_CAP


def _tweet_number(row):
    """A compact row's tweet id as a number, or None."""
    try:
        return int(row["id_str"])
    except (KeyError, TypeError, ValueError):
        return None


def read_own_tweets(x_id, known_keys, on_page=None, max_tweets=MAX_TWEETS,
                    read_through=None):
    """Read the X account *x_id*'s tweets from the archive, newest first.

    Stops at the timeline's end ("end"); at the first page on which every
    tweet that would become an entry, original or reply, is in
    *known_keys* (known_tweet_keys) and at least one of them is a reply,
    or every one of them is at or below *read_through* ("known_page"); or
    after *max_tweets* tweets ("cap", when more pages follow). Retweets
    and tweets without text never become entries and prove nothing.

    *read_through*: the newest tweet id of an earlier fetch of this X
    account that was read to a proven end and imported (the account's
    ``own_tweets_read``, record_full_read), or None. Every tweet up to it
    is an entry, replies included, so a page all held below it needs no
    reply to prove it: an account with no replies at all is read to the
    end once, then stops at its first held page.

    Why a reply (Peter, 2026-12-18: the import always includes replies):
    a held page tells that the read which brought its tweets in covered
    everything older, but not whether that read included replies (an
    archive upload with the box unticked, a pre-fill made without them
    did not). A held reply on the page shows that it did, so the older
    replies are held too. Without one the read goes on: after an import
    without replies it reads back once to the start (or the cap) and
    brings the replies in, and the next fetch stops at the first page
    with a reply. An account with no replies at all is read to the end
    (or the cap) on every fetch: Loore cannot tell it from one whose
    replies are missing (a known limit, in the PR). No provenance is
    trusted for this, so copies a confirm took over without reading them
    prove nothing. ``on_page(read)`` after each page.

    Returns {"rows": compact rows, each tweet once, "retweets": n,
    "read": tweets read, "requests": pages asked for, "stopped": reason,
    "newest": the newest tweet id read (int) or None, "complete": whether
    the read ended at a proven point (false only when the request limit
    cut it short, on pages of withdrawn tweets)}. Raises the archive's
    errors (no key, no answer) as they come."""
    from backend.utils import community_archive as ca
    ca.require_key()
    limit = max(1, min(ca.V1_TWEET_PAGE_LIMIT, int(max_tweets)))
    # Pages of withdrawn tweets come back short or empty: twice the pages
    # the cap needs is the most one read asks for.
    max_requests = 2 * -(-int(max_tweets) // limit)
    rows, seen = [], set()
    state = {"retweets": 0, "read": 0, "newest": None}
    requests = 0
    cursor = None
    while True:
        page, cursor = ca.v1_account_tweets_page(
            x_id, cursor=cursor, order="desc", limit=limit)
        requests += 1
        importable, held, held_replies, above = _tally_page(
            page, seen, rows, state, known_keys, read_through)
        if on_page:
            on_page(state["read"])
        if not cursor:
            stopped = "end"
            break
        if importable and held == importable and (held_replies or not above):
            stopped = "known_page"
            break
        if state["read"] >= max_tweets or requests >= max_requests:
            stopped = "cap"
            break
    return {"rows": rows, "retweets": state["retweets"], "read": state["read"],
            "requests": requests, "stopped": stopped,
            "newest": state["newest"],
            "complete": stopped != "cap" or state["read"] >= max_tweets}


def _tally_page(page, seen, rows, state, known_keys, read_through):
    """Take one page of the read: each new tweet into *seen* and *state*
    (tweets read, retweets, the newest id), each of the person's own into
    *rows*. Returns, of the tweets that would become entries: how many,
    how many are held, the held replies among them, and how many are
    above *read_through* (all, without one)."""
    importable = held = held_replies = above = 0
    for raw in page:
        tweet_id = str(raw.get("tweet_id") or "")
        if not tweet_id or tweet_id in seen:
            continue
        seen.add(tweet_id)
        state["read"] += 1
        row = _compact(raw)
        if row is None:
            state["retweets"] += 1
            continue
        rows.append(row)
        number = _tweet_number(row)
        if number is not None:
            state["newest"] = max(state["newest"] or number, number)
        if not _importable(row):
            continue
        importable += 1
        above += (read_through is None or number is None
                  or number > read_through)
        if f"twitter:{row['id_str']}" in known_keys:
            held += 1
            held_replies += bool(row["is_reply"])
    return importable, held, held_replies, above


def prefill_copies(user_id):
    """``{source_key: (node_id, provenance)}`` of the account's tweets a
    pre-fill brought in that this import takes over (A.184): alive, keyed
    by tweet id, with a pre-fill's provenance, and never edited (an edit
    writes a NodeVersion: the person's edit wins and the tweet stays the
    pre-fill's). Metadata only."""
    from sqlalchemy import exists
    from backend.models import Node, NodeVersion
    from backend.utils.privacy import PREFILL_PROVENANCES
    rows = db.session.query(Node.source_key, Node.id, Node.provenance).filter(
        Node.human_owner_id == user_id,
        Node.deleted_at.is_(None),
        Node.source_key.like("twitter:%"),
        Node.provenance.in_(PREFILL_PROVENANCES),
        ~exists().where(NodeVersion.node_id == Node.id))
    return {key: (node_id, provenance) for key, node_id, provenance in rows}


def taken_over(copies, archive_keys):
    """The keys of *copies* (prefill_copies) an import that read
    *archive_keys* takes over: each one it read, with the archive's text,
    and every Community Archive pre-fill copy, whose text is the
    archive's already. A copy from the X API pre-fill it did not read
    keeps the X API's text, which never trains (#689), so it stays the
    pre-fill's."""
    from backend.routes.import_data import PROVENANCE_PREFILL_CA
    return {key for key, (_node_id, provenance) in copies.items()
            if key in archive_keys or provenance == PROVENANCE_PREFILL_CA}


def summarize(rows, retweets, key_index, deleted_keys=(), copies=None):
    """The confirm dialog's numbers, as the X archive's analyze gives them,
    and what the confirm will do. It always imports replies (Peter,
    2026-12-18), so every count includes them:

    - ``new_count``: tweets that become new entries, not yet among the
      account's entries (``key_index``: _load_source_key_index's map, so
      alive and deleted ones both count as held). Tweets without text are
      never new: the import leaves them out.
    - ``in_loore_count``: entries already in Loore that become part of
      this import and take its AI usage: the alive ones among the tweets
      read (a re-import applies its settings to them, #593), and the
      pre-fill copies it takes over (``taken_over``, also ones it did not
      read).
    - ``prefill_count``: those pre-fill copies.
    - ``held_count``: of the tweets read, those already alive entries
      (not new, not deleted). The dialog names them as the reason tweets
      read are not imported now.

    *deleted_keys*: keys whose entry is deleted (the confirm asks about
    them first). *copies*: prefill_copies of the account."""
    copies = copies or {}
    summary = {"total_tweets": 0, "original_count": 0, "reply_count": 0,
               "skipped_retweets": retweets, "total_tokens": 0,
               "original_tokens": 0, "total_size": 0, "new_count": 0}
    read_keys, held = set(), set()
    for row in rows:
        summary["total_tweets"] += 1
        summary["total_tokens"] += row["token_count"]
        summary["total_size"] += len(row["full_text"].encode("utf-8"))
        reply = row["is_reply"]
        if reply:
            summary["reply_count"] += 1
        else:
            summary["original_count"] += 1
            summary["original_tokens"] += row["token_count"]
        if not _importable(row):
            continue
        key = f"twitter:{row['id_str']}"
        read_keys.add(key)
        if key not in key_index:
            summary["new_count"] += 1
        elif key not in deleted_keys:
            held.add(key)
    taken = taken_over(copies, read_keys)
    summary.update({
        "in_loore_count": len(held | taken),
        "held_count": len(held),
        "prefill_count": len(taken),
    })
    return summary


class OwnTweetsError(Exception):
    """A fetch that ended with a sentence for the person."""


def analyze(user_id, on_page=None):
    """The fetch the Import page's card starts: read the account's own
    tweets from the archive into a stash and return the confirm dialog's
    numbers with its ``import_token``. The X account is read from the
    account again here (the person may have removed X since the press).
    Raises OwnTweetsError with the sentence to show."""
    from backend.models import User
    from backend.routes.import_data import _load_source_key_index
    from backend.utils import community_archive as ca
    from backend.utils import twitter_archive as ta

    user = db.session.get(User, user_id)
    account = verified_x_account(user)
    if account is None:
        raise OwnTweetsError(NO_X_ACCOUNT_MESSAGE)
    handle = account["handle"]
    known = known_tweet_keys(user_id)
    try:
        read = read_own_tweets(account["x_id"], known, on_page=on_page,
                               max_tweets=MAX_TWEETS,
                               read_through=_read_through(user, account))
    except (ca.CommunityArchiveError,) + _READ_ERRORS as e:
        from backend.utils.error_privacy import describe_exception
        log.warning("Own tweets from the Community Archive for user %s: %s",
                    user_id, describe_exception(e))
        raise OwnTweetsError(UNAVAILABLE_MESSAGE) from e
    if not read["read"]:
        raise OwnTweetsError(NOT_IN_ARCHIVE_MESSAGE.format(handle=handle))
    if not read["rows"]:
        raise OwnTweetsError(NO_OWN_TWEETS_MESSAGE.format(handle=handle))
    rows = sorted(read["rows"], key=lambda r: ta._sort_key(r["created_at"]))
    key_index, deleted_keys = _load_source_key_index(user_id)
    summary = summarize(rows, read["retweets"], key_index, deleted_keys,
                        prefill_copies(user_id))
    # How the read went, for the import job: written to the account only
    # once the import has finished (record_full_read).
    token, _path = ta.stash_rows(user_id, rows, source=STASH_SOURCE, read={
        "x_id": account["x_id"],
        "through": str(read["newest"]) if read["newest"] is not None else None,
        "complete": read["complete"],
    })
    # One analyzed archive waiting per account, as after an X archive.
    ta.drop_other_stashes(user_id, keep=token)
    log.info("Own tweets from the Community Archive for user %s: %d read in "
             "%d requests (%s), %d new, %d pre-filled taken over", user_id,
             read["read"], read["requests"], read["stopped"],
             summary["new_count"], summary["prefill_count"])
    from backend.utils.privacy import withheld_prefill_clauses
    summary.update({
        "import_token": token,
        "source": STASH_SOURCE,
        "handle": handle,
        # How the read ended: "end" (the whole timeline), "known_page"
        # (older tweets, replies included, are entries already) or "cap"
        # (the newest MAX_TWEETS only); the dialog says which.
        "stopped": read["stopped"],
        "capped": read["stopped"] == "cap",
        "max_tweets": MAX_TWEETS,
        # After a no to the tweet seed, the pre-fill copies this import
        # takes over are read by AI again (unless it is at None).
        "withheld_count": (summary["prefill_count"]
                           if withheld_prefill_clauses(user_id) else 0),
        # Kept for phone builds made before replies were always included:
        # they read these with their Include replies off. The import
        # brings replies in all the same, so the true counts of what it
        # does are the ones with replies.
        "new_original_count": summary["new_count"],
        "held_original_count": summary["held_count"],
        "in_loore_original_count": summary["in_loore_count"],
    })
    return summary


def _read_through(user, account):
    """The newest tweet id of *user*'s last fetch of this X account that
    was read to a proven end and imported (``User.own_tweets_read``), or
    None: none recorded, or recorded for another X id."""
    record = user.own_tweets_read
    if not isinstance(record, dict) or record.get("x_id") != account["x_id"]:
        return None
    try:
        return int(record["through"])
    except (KeyError, TypeError, ValueError):
        return None


def record_full_read(user_id, read):
    """After the import of a fetch finished: when its read ended at a
    proven point (*read*: the stash's read file, twitter_archive.stash_read),
    every tweet of that X account up to its newest is now an entry,
    replies included. Record it on the account (``User.own_tweets_read``)
    so a later fetch can stop at a held page below it with or without a
    reply. Never lowered for the same X id. Returns whether it recorded."""
    from datetime import datetime
    from backend.models import User
    if not isinstance(read, dict) or read.get("complete") is not True:
        return False
    try:
        through = int(read.get("through"))
    except (TypeError, ValueError):
        return False
    x_id = read.get("x_id")
    user = db.session.get(User, user_id)
    if user is None or not isinstance(x_id, str):
        return False
    earlier = _read_through(user, {"x_id": x_id})
    if earlier is not None:
        through = max(through, earlier)
    user.own_tweets_read = {"x_id": x_id, "through": str(through),
                            "at": datetime.utcnow().isoformat()}
    db.session.commit()
    return True


# ── The fetch's run lock (as routes/external's reference fetch) ───────────

def lock_key(user_id):
    return LOCK_KEY.format(user_id=int(user_id))


def held_lock(user_id, task_id):
    """The account's fetch lock as the job *task_id* holds it (its value
    is the task id), with the running TTL from its start on."""
    from backend.routes.external import CA_FETCH_RUNNING_TTL
    from backend.utils import run_locks
    lock = run_locks.RunLock(lock_key(user_id), str(task_id),
                             CA_FETCH_RUNNING_TTL)
    lock.adopt()
    return lock
