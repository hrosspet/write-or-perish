"""One row per tweet for a Read pick and the saved reference (#352).

A tweet a Read picks gets an ExternalItem so the pick has somewhere to
keep the user's read mark and verdict. When the user has not saved the
tweet, that row's source is READ_PICK_SOURCE and it is not a reference
(the references list, digest, embedding sweep and reference search skip
it). When the user then saves the tweet — the clipper, the X bookmark
sync, the JSON bookmark import, the Community Archive import — the
pick's row becomes the saved reference in place, instead of a second
row with marks of its own. And a pick of a tweet the user already saved
reuses that row. So one tweet has one row and one set of marks.
"""
from datetime import datetime

from backend.extensions import db


def find_tweet_row(user_id, tweet_id):
    """The user's row for *tweet_id* in any tweet source: a saved one
    first (the oldest, when an older import left two), else the Read
    pick's. None when the tweet has no row."""
    from backend.models import ExternalItem, TWEET_SOURCES
    # A row "Delete all my content" hid stays hidden here (#268): only the
    # user's own save or import makes it theirs again, never a Read. No
    # Read runs while the writing is on hold (save_feed_picks).
    rows = (ExternalItem.query
            .filter(ExternalItem.user_id == user_id,
                    ExternalItem.source.in_(TWEET_SOURCES),
                    ExternalItem.external_id == str(tweet_id))
            .order_by(ExternalItem.id.asc()).all())
    saved = [r for r in rows if r.is_saved]
    if saved:
        return saved[0]
    return rows[0] if rows else None


def pick_rows_by_tweet(user_id):
    """{tweet_id: row} of the user's Read picks they have not saved — the
    rows a save turns into references. A small set (up to 20 per read)."""
    from backend.models import ExternalItem, READ_PICK_SOURCE
    return {r.external_id: r for r in ExternalItem.query.filter_by(
        user_id=user_id, source=READ_PICK_SOURCE).all()}


def save_pick_row(item, source):
    """Make the Read pick's row *item* a saved reference of *source*.
    fetched_at moves, because the saved corpus changed: the nightly
    digest sees a newer item and rebuilds, and the embedding sweep, which
    skips picks, embeds it. saved_at moves too: the row is a saved
    reference from now on, which the X bookmark sync's resume reads
    (#310)."""
    item.source = source
    item.fetched_at = item.saved_at = datetime.utcnow()
    db.session.add(item)
    return item


def stand_in_title(item):
    """Whether *item*'s title stands in for the one of a reference Save a
    link kept without its text: its address, or for a tweet "Tweet by
    @handle". A save or sync that brings the text replaces it."""
    from backend.models import TWEET_SOURCES
    title = item.title or ""
    return bool(title) and (
        title == item.url
        or (item.source in TWEET_SOURCES and title.startswith("Tweet by @")))


def fill_empty_row(row, item):
    """Fill a saved reference that has no text (a link Save a link kept
    when Loore could not read it) from an import or sync *item* that has
    text: the text, the author and date where missing, and the title in
    place of a stand-in. A row with text is left as it is. Returns True
    when it filled the row."""
    from backend.models import TWEET_SOURCES
    content = item.get("content") or ""
    if not content.strip() or (row.get_content() or "").strip():
        return False
    row.set_content(content)
    row.fetched_at = datetime.utcnow()
    if item.get("author_handle") and not row.author_handle:
        row.author_handle = item["author_handle"]
    if item.get("posted_at") and not row.posted_at:
        row.posted_at = item["posted_at"]
    if stand_in_title(row):
        row.title = item.get("title") or (
            None if row.source in TWEET_SOURCES else row.title)
    if item.get("public_source") is False:
        row.public_source = False
    elif row.public_source is None and item.get("public_source"):
        row.public_source = True
    return True
