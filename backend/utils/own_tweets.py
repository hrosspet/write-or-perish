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
pre-fill), or until MAX_TWEETS tweets are read. The tweets go to the X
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
    """``{source_key: provenance}`` (``twitter:<id>``) of the account's
    entries that came from a read covering everything older than them: a
    Community Archive pre-fill, the person's own archive upload, or this
    import (soft-deleted ones included). A page of only these stops the
    read (#712's rule); a pre-fill through the X API reads only the newest
    ~3,200 posts, so its entries never stop it. The provenance tells
    whether that read surely included replies (this import's, see
    read_own_tweets). Scoped like the importer's dedup, on the importing
    human. Metadata only."""
    from backend.models import Node
    from backend.routes.import_data import (
        PROVENANCE_ARCHIVE_UPLOAD, PROVENANCE_IMPORT_CA,
        PROVENANCE_PREFILL_CA)
    rows = db.session.query(Node.source_key, Node.provenance).filter(
        Node.human_owner_id == user_id,
        Node.source_key.like("twitter:%"),
        Node.provenance.in_((PROVENANCE_PREFILL_CA, PROVENANCE_ARCHIVE_UPLOAD,
                             PROVENANCE_IMPORT_CA)))
    return {key: provenance for key, provenance in rows}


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


def read_own_tweets(x_id, known_keys, on_page=None, max_tweets=MAX_TWEETS):
    """Read the X account *x_id*'s tweets from the archive, newest first.

    Stops at the timeline's end ("end"); at the first page holding at
    least one tweet that would become an entry and on which every such
    tweet, original or reply, is in *known_keys* (known_tweet_keys:
    {source_key: provenance}) ("known_page"); or after *max_tweets*
    tweets ("cap", when more pages follow). The import always includes
    replies (Peter, 2026-12-18), so a page is judged by all it would
    import: after an import without replies (an archive upload with the
    box unticked, a pre-fill without them) a page with replies is not
    held, and the read goes on, once, to bring them in. Retweets and
    tweets without text never become entries and prove nothing.

    ``replies_complete`` (always true at the end of the timeline): false
    when the read stopped at a held page that had no replies, and not
    every tweet on it came from this import. Such a page cannot tell
    whether the read that brought its tweets in (an upload or a pre-fill,
    which may leave replies out) held the older replies, so they may be
    missing, and the dialog says so. This import's own entries came from
    reads that included replies. ``on_page(read)`` after each page.

    Returns {"rows": compact rows, each tweet once, "retweets": n,
    "read": tweets read, "requests": pages asked for, "stopped": reason,
    "replies_complete": bool}. Raises the archive's errors (no key, no
    answer) as they come."""
    from backend.routes.import_data import PROVENANCE_IMPORT_CA
    from backend.utils import community_archive as ca
    ca.require_key()
    limit = max(1, min(ca.V1_TWEET_PAGE_LIMIT, int(max_tweets)))
    # Pages of withdrawn tweets come back short or empty: twice the pages
    # the cap needs is the most one read asks for.
    max_requests = 2 * -(-int(max_tweets) // limit)
    rows, seen = [], set()
    retweets = read = requests = 0
    cursor = None
    replies_complete = False
    while True:
        page, cursor = ca.v1_account_tweets_page(
            x_id, cursor=cursor, order="desc", limit=limit)
        requests += 1
        # Tweets that would become entries, the replies among them, those
        # already held, and those held from this import.
        importable = replies = held = held_here = 0
        for raw in page:
            tweet_id = str(raw.get("tweet_id") or "")
            if not tweet_id or tweet_id in seen:
                continue
            seen.add(tweet_id)
            read += 1
            row = _compact(raw)
            if row is None:
                retweets += 1
                continue
            rows.append(row)
            if _importable(row):
                importable += 1
                replies += bool(row["is_reply"])
                provenance = known_keys.get(f"twitter:{row['id_str']}")
                if provenance is not None:
                    held += 1
                    held_here += provenance == PROVENANCE_IMPORT_CA
        if on_page:
            on_page(read)
        if not cursor:
            stopped, replies_complete = "end", True
            break
        if importable and held == importable:
            stopped = "known_page"
            # Held replies on the page show that the older ones are held
            # too; without any, only this import's entries show it.
            replies_complete = bool(replies) or held_here == held
            break
        if read >= max_tweets or requests >= max_requests:
            stopped = "cap"
            break
    return {"rows": rows, "retweets": retweets, "read": read,
            "requests": requests, "stopped": stopped,
            "replies_complete": replies_complete}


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
                               max_tweets=MAX_TWEETS)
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
    token, _path = ta.stash_rows(user_id, rows, source=STASH_SOURCE)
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
        # (older tweets are entries already) or "cap" (the newest
        # MAX_TWEETS only); the dialog says which, and when older replies
        # may be missing (replies_complete false, read_own_tweets).
        "stopped": read["stopped"],
        "replies_complete": read["replies_complete"],
        "capped": read["stopped"] == "cap",
        "max_tweets": MAX_TWEETS,
        # After a no to the tweet seed, the pre-fill copies this import
        # takes over are read by AI again (unless it is at None).
        "withheld_count": (summary["prefill_count"]
                           if withheld_prefill_clauses(user_id) else 0),
    })
    return summary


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
