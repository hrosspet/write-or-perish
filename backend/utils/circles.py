"""Circles: entries shared with people their author chose.

A circle is a named list of people owned by one user (Circle,
CircleMember). An entry is shared with circles (NodeCircle) and/or with
people named for that entry only (NodeReader). Who reads a shared entry
is worked out from those rows every time it is opened
(privacy.CircleSets), so removing a person, deleting a
circle or taking the entry back closes it at once.

Replies written into a shared thread point at the shared entry
(Node.audience_root_id) and are read by exactly its audience: the author
and the readers. Only the entry's author changes the audience.

Nobody but the owner sees a circle or its name: a reader sees the people
who can read an entry, never which circle they are in.

This module holds what the routes share: the flag, the exact-name lookup,
the audience of an entry, setting and clearing it, the note a reader gets,
the per-reader mute of a sender and a reader leaving an audience. Ids,
usernames and timestamps only: nothing here decrypts content.
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_, select

from backend.extensions import db
from backend.models import (
    Circle, CircleMember, CircleMute, Node, NodeCircle, NodeReader,
    User, UserNotification,
)
from backend.utils.privacy import (
    PrivacyLevel, circles_enabled_for, forget_circle_access,
)

logger = logging.getLogger(__name__)

CIRCLES = PrivacyLevel.CIRCLES.value
NOTE_TYPE = "circle_share"

# ── Heuristics (named in the PR) ────────────────────────────────────────
# Limits against abuse and runaway lists, far above ordinary use.
MAX_CIRCLES_PER_USER = 50
MAX_MEMBERS_PER_CIRCLE = 150
MAX_ONE_OFF_NAMES = 20
MAX_CIRCLE_NAME_CHARS = 60
# Exact-name lookups that found nobody, per user per hour, before the
# lookup answers 429: enough for typos, too few to probe for names.
LOOKUP_MISSES_PER_HOUR = 20
LOOKUP_WINDOW_SECONDS = 3600
# New "shared an entry with you" notes one person's shares may write in
# SHARE_NOTES_WINDOW_HOURS, before a share that would write more answers
# 429 (nothing is saved). Ordinary use is a few entries a day to a few
# circles of up to MAX_MEMBERS_PER_CIRCLE people: 5 entries to 3 full
# circles write 2,250 notes. Twice that is still allowed; the notes of
# one person's shares are bounded per day instead of per request.
SHARE_NOTES_PER_WINDOW = 5000
SHARE_NOTES_WINDOW_HOURS = 24

NO_SUCH_NAME = "No one on Loore has that name"
LOOKUP_LIMIT = "Too many names that nobody has. Try again in an hour."
NO_READERS = ("No other user could read this entry yet. Choose a circle with "
              "people in it, or name a person.")
REPLY_AUDIENCE = ("Replies in a shared thread are read by the people the "
                  "entry is shared with.")
ONLY_AUTHOR = "Only the author of the entry can change who reads this thread."
ONLY_ME_BRANCH = ("This stays Only me: the node it answers is not read by "
                  "the people of this thread.")
SHARE_NOTES_LIMIT = ("You have shared with many people today. Nothing was "
                     "shared. Share this with fewer people, or try again "
                     "later.")


class AudienceError(Exception):
    """A sharing request that is refused, with the plain message the
    form shows. ``code`` lets a client tell the cases apart."""

    def __init__(self, message, code="circle_audience", status=400,
                 unknown=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.unknown = unknown or []

    def response(self):
        from flask import jsonify
        body = {"error": self.message, "code": self.code}
        if self.unknown:
            body["unknown"] = self.unknown
        return jsonify(body), self.status


def circles_enabled(user) -> bool:
    """Circles is on for this account. Never for a review account
    (utils/review_account: private, with nothing public): it sees no
    Circles screen, nobody finds it by name and nothing can be shared
    with it, so what people share never reaches a store's reviewer."""
    from backend.utils.review_account import is_test_account
    return (user is not None
            and circles_enabled_for(getattr(user, "id", None))
            and not is_test_account(user))


def circles_user_fields(user):
    """The current-user payload's flag: every Circles screen and the
    Circles choice in the pickers key off it. No key while Circles is off
    for everybody: the clients read a missing one as off."""
    from backend.utils.privacy import circles_on_anywhere
    if not circles_on_anywhere():
        return {}
    return {"circles_enabled": circles_enabled(user)}


# ── People ──────────────────────────────────────────────────────────────

def clean_name(raw):
    """A typed Loore name without the leading @ and surrounding space."""
    return (raw or "").strip().lstrip("@").strip()


def split_names(raw):
    """Names typed into the "for this entry only" field: a list, or one
    string separated by commas or spaces."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.replace(",", " ").split()
    names, seen = [], set()
    for item in raw:
        name = clean_name(item if isinstance(item, str) else "")
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names


def find_person(username, asking_user_id=None):
    """The account with exactly this Loore name (case ignored), or None.
    None also for anyone who cannot be shared with: the asker, AI and
    system accounts, accounts that are deleted, deactivated or not
    approved (approval.counts_as_approved: payments on, an account held as
    spam is not, #713), and accounts without Circles. The caller answers
    every None the same way, so the answer says nothing about which it
    was."""
    from backend.utils.approval import counts_as_approved
    from backend.utils.system_accounts import SYSTEM_USERNAMES
    name = clean_name(username)
    if not name or len(name) > 64:
        return None
    rows = User.query.filter(func.lower(User.username) == name.lower()).all()
    user = next((u for u in rows if u.username == name),
                rows[0] if len(rows) == 1 else None)
    if user is None or user.id == asking_user_id:
        return None
    if (user.username in SYSTEM_USERNAMES
            or (user.twitter_id or "").startswith("llm-")
            or user.deleted_at is not None
            or user.deactivated_at is not None
            or not counts_as_approved(user)
            or not circles_enabled(user)):
        return None
    return user


def _miss_key(user_id):
    return f"loore:circle-lookup-miss:{user_id}"


# The failed lookups counted in this process while Redis is unreachable:
# key -> (window ends, monotonic seconds; count). Per app, so every test
# app starts from zero.
_LOCAL_MISSES_KEY = "circle_lookup_misses"
_local_misses_lock = threading.Lock()


def _local_misses(key, add):
    """Add *add* to *key*'s count in this process and return the count
    in its window (Redis is not there)."""
    from flask import current_app
    now = time.monotonic()
    with _local_misses_lock:
        counts = current_app.extensions.setdefault(_LOCAL_MISSES_KEY, {})
        if len(counts) > 10000:
            for stale in [k for k, (until, _) in counts.items()
                          if until <= now]:
                del counts[stale]
        until, n = counts.get(key, (0.0, 0))
        if until <= now:
            if add <= 0:
                return 0
            until, n = now + LOOKUP_WINDOW_SECONDS, 0
        n += add
        counts[key] = (until, n)
        return n


def lookup_blocked(user_id) -> bool:
    """The user has used up the hour's failed name lookups. Without Redis
    each process counts on its own (logged), as the email limits do
    (send_limits): an outage neither lifts the limit nor stops sharing."""
    key = _miss_key(user_id)
    try:
        from backend.utils.run_locks import _client
        value = _client().get(key)
        count = int(value) if value is not None else 0
    except Exception as e:  # noqa: BLE001
        logger.warning("circle lookup limit read in this process (%s)",
                       type(e).__name__)
        count = _local_misses(key, 0)
    return count >= LOOKUP_MISSES_PER_HOUR


def record_lookup_miss(user_id, count=1):
    """Count *count* failed lookups for the user and return the hour's
    count after them. The caller answers which names are unknown only
    when it is within LOOKUP_MISSES_PER_HOUR. In Redis the count is one
    atomic step (SET NX EX, then INCRBY, in one transaction), so requests
    running at once never answer more misses together than the limit.
    Without Redis each process counts on its own."""
    key = _miss_key(user_id)
    try:
        from backend.utils.run_locks import _client
        pipe = _client().pipeline()
        pipe.set(key, 0, ex=LOOKUP_WINDOW_SECONDS, nx=True)
        pipe.incrby(key, count)
        return int(pipe.execute()[1])
    except Exception as e:  # noqa: BLE001
        logger.warning("circle lookup miss counted in this process (%s)",
                       type(e).__name__)
    return _local_misses(key, count)


def over_lookup_limit(total):
    """*total*, a count record_lookup_miss returned, is past the hour's
    limit (None: nothing was counted)."""
    return total is not None and total > LOOKUP_MISSES_PER_HOUR


def resolve_names(names, asking_user_id):
    """(users, unknown names) for typed Loore names. Counts nothing: the
    caller counts the unknown ones before it answers."""
    users, unknown = [], []
    for name in split_names(names):
        user = find_person(name, asking_user_id)
        if user is None:
            unknown.append(name)
        elif user.id not in {u.id for u in users}:
            users.append(user)
    return users, unknown


# ── Circles ─────────────────────────────────────────────────────────────

def own_circle(circle_id, user_id):
    """The user's own circle, or None (someone else's looks the same as
    one that does not exist)."""
    try:
        circle_id = int(circle_id)
    except (TypeError, ValueError):
        return None
    return Circle.query.filter_by(id=circle_id, user_id=user_id).first()


def circle_members(circle_ids):
    """{circle_id: [(CircleMember, User)]} ordered by name, in one query."""
    out = {cid: [] for cid in circle_ids}
    if not out:
        return out
    rows = (db.session.query(CircleMember, User)
            .join(User, User.id == CircleMember.user_id)
            .filter(CircleMember.circle_id.in_(list(out)),
                    User.deleted_at.is_(None))
            .order_by(func.lower(User.username)).all())
    for member, user in rows:
        out[member.circle_id].append((member, user))
    return out


def _alive_shared_entry():
    return (Node.privacy_level == CIRCLES, Node.deleted_at.is_(None),
            Node.audience_root_id == Node.id)


def shared_entry_counts(circle_ids):
    """{circle_id: number of entries now shared with it}."""
    if not circle_ids:
        return {}
    return dict(
        db.session.query(NodeCircle.circle_id, func.count(NodeCircle.id))
        .join(Node, Node.id == NodeCircle.node_id)
        .filter(NodeCircle.circle_id.in_(list(circle_ids)),
                *_alive_shared_entry())
        .group_by(NodeCircle.circle_id).all())


def delete_circle(circle):
    """Delete a circle: its members and its shares go with it. An entry
    shared only with this circle is then read by nobody but its author."""
    NodeCircle.query.filter_by(circle_id=circle.id).delete(
        synchronize_session=False)
    CircleMember.query.filter_by(circle_id=circle.id).delete(
        synchronize_session=False)
    db.session.delete(circle)
    forget_circle_access()


def holds_circles(user_id) -> bool:
    """Whether the account holds anything of Circles that would be lost
    with it: a circle it made, a place in someone else's circle, or a
    place among the people named for an entry. Asked before an email
    account is deleted on the move into the account prepared for its
    person (#714, utils/prepared_accounts.stays_reason): such an account
    stays. Exists checks on ids only."""
    checks = (
        db.session.query(Circle.id).filter(Circle.user_id == user_id),
        db.session.query(CircleMember.id).filter(
            CircleMember.user_id == user_id),
        db.session.query(NodeReader.id).filter(NodeReader.user_id == user_id),
    )
    return any(q.first() is not None for q in checks)


# ── The audience of an entry ────────────────────────────────────────────

def is_shared_entry(node) -> bool:
    """*node* is an entry its author shared (it holds the audience)."""
    return (node is not None and node.privacy_level == CIRCLES
            and node.audience_root_id is not None
            and node.audience_root_id == node.id)


def audience_set(entry) -> bool:
    """For the form that saved *entry*: whether it has nothing left to do
    about who reads it. False only for an entry that is for circles while
    nobody is chosen yet; the form then sends its choice in a second step
    (PUT /nodes/<id>/audience). An entry that Send, pressed again, found
    saved is not shared a second time, also when its author has changed
    since who reads it (docs/SEND-ONCE.md)."""
    return (entry.privacy_level != CIRCLES
            or entry.audience_root_id is not None)


def audience_set_fields(entry):
    """``audience_set`` for the answer to whoever saved *entry*. No key
    while Circles is off for everybody: then no form shares anything."""
    from backend.utils.privacy import circles_on_anywhere
    return ({"audience_set": audience_set(entry)}
            if circles_on_anywhere() else {})


def shared_entry_of(node):
    """The shared entry whose audience reads *node*, while it is shared
    (alive and still "circles"); None for anything else."""
    if (node is None or node.privacy_level != CIRCLES
            or node.audience_root_id is None):
        return None
    entry = (node if node.audience_root_id == node.id
             else db.session.get(Node, node.audience_root_id))
    if (entry is None or entry.deleted_at is not None
            or not is_shared_entry(entry)):
        return None
    return entry


def entry_owner_id(entry):
    return entry.human_owner_id or entry.user_id


def entry_open(entry) -> bool:
    """Circles is on for the owner of the shared entry *entry*; an entry
    Loore opened a thread of two with is open whenever Circles is on for
    its readers (CIRCLES_USER_IDS doesn't name Loore's own account)."""
    from backend.utils.thread_of_two import is_opening
    return circles_enabled_for(entry_owner_id(entry)) or is_opening(entry)


def reader_ids(entry_id):
    """Ids of the people who read the entry as its audience now: named
    for it, or members of a circle it is shared with (after their "Only
    new entries" cut-off). Not the author. Mutes are not applied: who
    hid whom is nobody else's to see."""
    named = select(NodeReader.user_id.label("uid")).where(
        NodeReader.node_id == entry_id)
    members = (
        select(CircleMember.user_id.label("uid"))
        .join(NodeCircle, NodeCircle.circle_id == CircleMember.circle_id)
        .where(NodeCircle.node_id == entry_id,
               or_(CircleMember.entries_from.is_(None),
                   NodeCircle.shared_at >= CircleMember.entries_from)))
    both = named.union(members).subquery()
    return {uid for (uid,) in db.session.execute(select(both.c.uid))}


def readers_of(entry):
    """The audience as accounts, ordered by name. Accounts that are
    deleted (or in their grace period) or without Circles read nothing
    and are not listed."""
    ids = reader_ids(entry.id) - {entry_owner_id(entry)}
    if not ids:
        return []
    users = (User.query.filter(User.id.in_(ids), User.deleted_at.is_(None))
             .order_by(func.lower(User.username)).all())
    return [u for u in users if circles_enabled(u)]


def audience_for_viewer(node, viewer_id):
    """What the banner, the icon's list and the reply dialog show for a
    shared node: the author and the readers by name. None when the node
    is not shared or the viewer is neither. For the author (of the entry
    itself) also the circles and names it is shared with, to seed the
    picker; nobody else gets a circle's id or name."""
    entry = shared_entry_of(node)
    if entry is None:
        return None
    owner_id = entry_owner_id(entry)
    readers = readers_of(entry)
    is_author = viewer_id == owner_id
    if not is_author and viewer_id not in {u.id for u in readers}:
        return None
    owner = db.session.get(User, owner_id)
    data = {
        "entry_id": entry.id,
        "author": owner.username if owner else None,
        "is_author": is_author,
        "readers": [u.username for u in readers],
        "is_entry": entry.id == node.id,
        # May a model read the entry (an AI reply in the thread)?
        "entry_ai_usage": entry.ai_usage,
        # "Loore reads only this thread": shown to everybody in it.
        "reads_only_thread": reads_only_thread(entry),
    }
    from backend.utils.thread_of_two import is_opening, others_of, tells
    if is_opening(entry):
        # Nobody's entry: Loore opened the thread for the viewer and
        # ``other`` (None once that account is deleted). ``tells``: Home
        # has a line for the viewer when the other writes.
        other = others_of([entry.id], viewer_id).get(entry.id)
        data.update(author=None, by_loore=True,
                    other=other.username if other else None,
                    tells=tells(entry.id, viewer_id))
    if is_author and entry.id == node.id:
        data["circle_ids"] = [cid for (cid,) in db.session.query(
            NodeCircle.circle_id).filter_by(node_id=entry.id)
            .order_by(NodeCircle.circle_id)]
        data["usernames"] = [name for (name,) in db.session.query(
            User.username).join(NodeReader, NodeReader.user_id == User.id)
            .filter(NodeReader.node_id == entry.id)
            .order_by(func.lower(User.username))]
    return data


def resolve_audience(user, circle_ids, usernames):
    """(circles, people) the user asked to share with. Raises
    AudienceError for a circle that is not theirs, a name nobody has, or
    too many names."""
    circles = []
    for cid in circle_ids or []:
        circle = own_circle(cid, user.id)
        if circle is None:
            raise AudienceError("That circle no longer exists.",
                                code="circle_not_found")
        if circle.id not in {c.id for c in circles}:
            circles.append(circle)
    names = split_names(usernames)
    if len(names) > MAX_ONE_OFF_NAMES:
        raise AudienceError(
            f"You can name up to {MAX_ONE_OFF_NAMES} people for one entry. "
            "For more, make a circle.", code="circle_too_many_names")
    if names and lookup_blocked(user.id):
        raise AudienceError(LOOKUP_LIMIT, code="circle_lookup_limit",
                            status=429)
    people, unknown = resolve_names(names, user.id)
    # The unknown names are counted before the answer names them: a
    # request whose names would pass the hour's limit is refused whole.
    if unknown and over_lookup_limit(
            record_lookup_miss(user.id, len(unknown))):
        raise AudienceError(LOOKUP_LIMIT, code="circle_lookup_limit",
                            status=429)
    if unknown:
        raise AudienceError(
            NO_SUCH_NAME + ": " + ", ".join("@" + n for n in unknown),
            code="circle_unknown_name", unknown=unknown)
    return circles, people


def preview_readers(circles, people, owner_id, entry=None):
    """Usernames of everyone who would read *entry* (None: a new entry)
    shared with *circles* and *people* now, ordered by name: exactly who
    reader_ids gives once it is saved. A circle the entry is already
    shared with keeps the time of that share (set_audience), so a member
    added to it since with "Only new entries" does not read the entry
    and is not named; a circle newly chosen is shared from now on."""
    ids = _audience_ids(circles, people, owner_id, entry=entry)
    if not ids:
        return []
    users = (User.query.filter(User.id.in_(ids), User.deleted_at.is_(None))
             .order_by(func.lower(User.username)).all())
    return [u.username for u in users if circles_enabled(u)]


def _audience_ids(circles, people, owner_id, entry=None):
    """The ids reader_ids gives for *entry* once it is saved shared with
    *circles* and *people* (preview_readers), without the owner."""
    ids = {u.id for u in people}
    if circles:
        cids = [c.id for c in circles]
        shared_at = {}
        if entry is not None and entry.id is not None:
            shared_at = dict(db.session.query(
                NodeCircle.circle_id, NodeCircle.shared_at).filter(
                NodeCircle.node_id == entry.id,
                NodeCircle.circle_id.in_(cids)))
        for cid, uid, entries_from in db.session.query(
                CircleMember.circle_id, CircleMember.user_id,
                CircleMember.entries_from).filter(
                CircleMember.circle_id.in_(cids)):
            since = shared_at.get(cid)
            if since is None or entries_from is None or since >= entries_from:
                ids.add(uid)
    ids.discard(owner_id)
    return ids


def parent_shared_entry(node):
    """The shared entry of the thread *node* was written into (its
    parent is in a shared thread), or None."""
    if node.parent_id is None:
        return None
    entry = shared_entry_of(db.session.get(Node, node.parent_id))
    # The discussion leading up to a shared entry may be shared with it
    # (share_thread_path): its parent then points at the entry itself,
    # which does not make the entry a reply in its own thread.
    if entry is not None and entry.id == node.id:
        return None
    return entry


# How far above an entry the discussion leading up to it is followed.
THREAD_PATH_HOPS = 500
# The most of the requester's archive a {user_export} in a prompt someone
# else shared reads, on every plan (Pro included): Peter, 2026-11-11,
# "100k ... should be fine given the explicit question & acknowledgement".
# A larger max_export_tokens in such a prompt is cut to it. INTRODUCED
# HEURISTIC.
OTHERS_PROMPT_EXPORT_TOKENS = 100_000
PATH_REPLY_IN_PROGRESS = (
    "An AI reply in the discussion above this entry is still being "
    "written. Share the discussion once it is done.")
# A node someone wrote into another person's shared thread is read by its
# people only while its writer reads the thread too.
THREAD_CLOSED = (
    "This thread is no longer shared with you, so what you wrote in it "
    "can't be changed or shared with its people. You can take it back to "
    "Only me.")
PROMPT_ALONE = (
    "A thread's prompt is shared together with the discussion below it. "
    "Share an entry of the thread and choose to share the discussion "
    "leading up to it.")


def thread_path(node, user_id):
    """The discussion leading up to *node*: the nodes above it that are
    *user_id*'s own (their entries, the thread's prompt, the AI replies
    they asked for), nearest first, up to the thread's start or the
    first node that is someone else's. Only the path, no side branch."""
    path = []
    current = node.parent if node is not None else None
    for _ in range(THREAD_PATH_HOPS):
        if (current is None
                or (current.human_owner_id or current.user_id) != user_id):
            break
        path.append(current)
        current = current.parent
    return path


def path_is_shared(node, path):
    """Every alive node of *path* is read by *node*'s audience."""
    alive = [n for n in path if n.deleted_at is None]
    return bool(alive) and is_shared_entry(node) and all(
        n.privacy_level == CIRCLES and n.audience_root_id == node.id
        for n in alive)


def share_thread_path(node, user, data):
    """``share_path`` of a sharing request for the user's own entry
    *node* ("Share also the discussion leading up to this node?";
    Peter, 2026-11-11). True: every node of the path from the thread's
    start down to *node* (the prompt the thread starts from included) is
    read by *node*'s audience: it points at *node*, like a reply below
    it. False: the path is taken back to Only me. Without the flag
    nothing above the entry changes: sharing an entry shares only it.
    A node of the path that is public stays public."""
    if "share_path" not in data or not is_shared_entry(node):
        return
    if not data.get("share_path"):
        release_thread_path(node)
        return
    from backend.utils.llm_nodes import reply_in_progress
    path = thread_path(node, user.id)
    # An AI reply is shared once it is written (Peter, 2026-11-12): the
    # discussion waits while one of its replies is still being written.
    if any(above.deleted_at is None and reply_in_progress(above)
           for above in path):
        raise AudienceError(PATH_REPLY_IN_PROGRESS, code="reply_in_progress",
                            status=409)
    for above in path:
        if above.deleted_at is not None:
            continue
        if above.privacy_level == PrivacyLevel.PUBLIC.value:
            continue
        if above.audience_root_id == above.id:
            clear_audience(above)
        if above.privacy_level != CIRCLES:
            above.set_privacy_level(CIRCLES)
        above.audience_root_id = node.id
    forget_circle_access()


def _back_to_author(node):
    """*node*, the author's own, is read by nobody but her again: Only
    me, no pointer (as before it was shared)."""
    if node.privacy_level == CIRCLES:
        node.set_privacy_level(PrivacyLevel.PRIVATE.value)
    node.audience_root_id = None


def release_thread_path(entry):
    """"Share also the discussion leading up to this node?" unticked:
    the discussion leading up to *entry* that was shared with it goes
    back to the entry's author alone. Each node of the path that points
    at *entry* becomes Only me and stops pointing at it, as before it
    was shared (deleted ones too). Nothing below *entry* changes."""
    if entry is None or entry.id is None:
        return
    released = False
    for above in thread_path(entry, entry_owner_id(entry)):
        if above.audience_root_id == entry.id:
            _back_to_author(above)
            released = True
    if released:
        forget_circle_access()


def release_deleted_entry(entry):
    """*entry*, a shared entry (or one that was shared), is deleted
    (node_deletion.soft_delete_node): every node of its author's that
    points at it (the discussion leading up to it when that was shared,
    her AI replies in the thread, her own replies) goes back to her
    alone, Only me with no pointer. They are her own writing: open to
    her and never closed or deleted with the entry, also after the
    entry's row is purged. Only what other people wrote changes nothing
    here: their AI replies go with the entry
    (node_cleanup.sweep_answers_of_deleted_entries), their typed
    replies stay theirs. One indexed query (audience_root_id)."""
    if entry is None or entry.id is None:
        return
    owner = entry_owner_id(entry)
    nodes = Node.query.filter(
        Node.audience_root_id == entry.id, Node.id != entry.id,
        func.coalesce(Node.human_owner_id, Node.user_id) == owner).all()
    for node in nodes:
        _back_to_author(node)
    if nodes:
        forget_circle_access()


# What each personal placeholder of a prompt reads, in the words the
# dialog before an AI reply uses ("Your AI reads your ...").
_PLACEHOLDER_NAMES = (
    ("{user_profile}", "profile"),
    ("{user_memory}", "memory"),
    ("{user_scratchpad}", "scratchpad"),
    ("{user_intentions}", "intentions"),
    ("{user_todo}", "to-do list"),
    ("{user_recent}", "summary of recent writing"),
    ("{user_recent_raw}", "recent writing, word for word"),
    ("{user_ai_preferences}", "AI preferences"),
    ("{user_artifacts_index}", "list of artifacts"),
    ("{user_export", "whole archive of writing"),
)
# Last in the list: "Your AI reads your profile, memory and anything
# else its tools look up (...) for this reply ...".
TOOLS_NAME = ("anything else its tools look up (your artifacts, to-do list "
              "and writing)")
# The same when the tools are all a prompt asks for (a public agentic
# prompt someone else wrote): "Your AI reads your artifacts, to-do list
# and writing through its tools for this reply ...".
TOOLS_ONLY_NAME = "artifacts, to-do list and writing through its tools"
AI_READS_MARKER = "_circle_ai_reads"
AI_READS_CHANGED_CODE = "circle_ai_reads_changed"
AI_READS_CHANGED = (
    "The prompt of this thread asks for more of your own data than you "
    "agreed to. Check what your AI would read, then ask again.")


def is_shared_prompt_for(node, user_id) -> bool:
    """*node* is a prompt someone else shared in a circle: in a reply
    *user_id* asks for in the thread, its personal placeholders are
    filled with *user_id*'s own data."""
    return (node.privacy_level == CIRCLES
            and node.audience_root_id is not None
            and (node.human_owner_id or node.user_id) != user_id
            and node.is_system_prompt)


def others_prompts(chain, user_id):
    """The prompt nodes of *chain* someone else wrote that act for
    *user_id* in a reply in a shared thread, however the user reads
    them:

    * a prompt shared with the user in a circle (is_shared_prompt_for):
      its personal placeholders are filled with the user's own data;
    * any agentic prompt someone else wrote, shared or public: its tools
      act on the user's account (their memory, their to-do list).

    Which of them need the user's agreement is decided from their text
    (agreement_prompts). *chain*: the nodes the reply is built from,
    root first, without the ones whose ai_usage keeps AI out
    (privacy.reply_context_nodes, then that filter). A deleted prompt
    acts in no way (privacy.acting_prompts, the rule the task's tools
    follow too)."""
    from backend.utils.privacy import acting_prompts
    from backend.utils.session_helpers import chain_has_agentic_prompt
    out = []
    for n in acting_prompts(chain, user_id, in_shared_thread=True):
        if (n.human_owner_id or n.user_id) == user_id:
            continue
        if is_shared_prompt_for(n, user_id) or chain_has_agentic_prompt([n]):
            out.append(n)
    return out


DEFAULT_CURRENT = "current"
DEFAULT_OLDER = "older"


def default_prompt_state(node, text):
    """Whether *node*, a prompt node, is one of Loore's own default
    prompts, unedited (Peter, 2026-11-12: "Default sys prompts are only
    referenced on the nodes - plus there needs to be a check of the
    version"): DEFAULT_CURRENT, DEFAULT_OLDER, or None (edited, or written
    from scratch). Loore's own text needs all of:

    (a) the node still links a prompt version (the "prompt" artifact): a
        per-thread edit detaches the link, and the node then holds its own
        text;
    (b) that version was seeded by the server from Loore's default file
        (``generated_by == "default"``); a version saved from the Prompts
        page ("user"), restored ("revert") or loaded from a dump without
        its hash is not;
    (c) the version check: the SHA-256 of *text*, the version's text as
        the reply uses it (the completion task holds it), equals the hash
        of the default file the version was made from
        (``based_on_default_hash``, computed by default_prompt_hash from
        the same text when the version was made);
    (d) the node's stamped prompt key, when it has one, is the version's
        (the key decides the tools).

    DEFAULT_CURRENT when that hash is also the current default file's for
    the version's key; DEFAULT_OLDER when the version came from an earlier
    default file (Peter, 2026-11-12: "show the dialog for older defaults,
    but warn the user that they are old"). Decided on the server only;
    nothing a client sends counts. *text* is the version's content, read
    once by the caller; this reads only the link and the version's
    metadata."""
    import hashlib
    from backend.models import NodeContextArtifact, UserPrompt
    from backend.utils.prompts import default_prompt_hash
    if node is None or node.id is None or not text:
        return None
    link = NodeContextArtifact.query.filter_by(
        node_id=node.id, artifact_type="prompt").first()
    if link is None:
        return None                                     # (a)
    version = db.session.get(UserPrompt, link.artifact_id)
    if version is None or version.generated_by != "default":
        return None                                     # (b)
    if not version.based_on_default_hash:
        return None                                     # (c)
    if node.prompt_key and node.prompt_key != version.prompt_key:
        return None                                     # (d)
    if hashlib.sha256(text.encode()).hexdigest() != (
            version.based_on_default_hash):
        return None                                     # (c)
    if version.based_on_default_hash == default_prompt_hash(
            version.prompt_key):
        return DEFAULT_CURRENT
    return DEFAULT_OLDER


def uses_personal_placeholder(text) -> bool:
    """*text* names a placeholder that reads the requester's own data
    (the ones the dialog names, _PLACEHOLDER_NAMES)."""
    return any(placeholder in (text or "")
               for placeholder, _ in _PLACEHOLDER_NAMES)


def needs_agreement(node, text, user_id) -> bool:
    """A prompt of others_prompts, with *text* (the text the reply is
    built from), needs *user_id*'s agreement before a reply in a shared
    thread: it is not Loore's current default unedited
    (default_prompt_state; Peter, 2026-11-12: "The dialog should be
    there if the sys prompt is edited, or created from scratch and is
    using any Loore placeholders"; an older default version asks too, in
    words of its own), and it fills the requester's data (a prompt
    shared with them that names a personal placeholder) or turns tools on
    (builder's addition: an edited agentic prompt acts on the requester's
    account through its tools, placeholders or not)."""
    from backend.utils.session_helpers import chain_has_agentic_prompt
    if default_prompt_state(node, text) == DEFAULT_CURRENT:
        return False
    if chain_has_agentic_prompt([node]):
        return True
    return is_shared_prompt_for(node, user_id) and uses_personal_placeholder(
        text)


def agreement_prompts(chain, user_id, texts=None):
    """The prompts of others_prompts that a reply for *user_id* in a
    shared thread may run only with *user_id*'s agreement
    (needs_agreement). *texts* (``{node id: text}``): the text each is
    judged by, the one the reply is built from (the completion task
    holds it); without it each node's current text."""
    texts = texts or {}
    out = []
    for n in others_prompts(chain, user_id):
        text = texts[n.id] if n.id in texts else (n.get_content() or "")
        if needs_agreement(n, text, user_id):
            out.append(n)
    return out


def prompts_key(texts):
    """The key of what a set of prompt nodes asks of a requester, from
    ``{node id: text}``: it changes when a prompt is added to the chain
    or its text changes (and with the text, its placeholders and whether
    it turns tools on). "" for no prompt. The caller passes the very text
    the reply is built from (the task holds it, Node.hold_content), so
    the text agreed to is the text sent."""
    import hashlib
    parts = sorted(
        f"{nid}:{hashlib.sha256((text or '').encode()).hexdigest()}"
        for nid, text in texts.items())
    if not parts:
        return ""
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:32]


def chain_for_reply(node, user_id):
    """The nodes an AI reply in a shared thread under *node* for
    *user_id* is built from, root first, without the ones AI may not
    read: the completion task's walk (privacy.reply_context_nodes)."""
    from backend.utils.privacy import AI_ALLOWED, reply_context_nodes
    return [n for n in reply_context_nodes(node, user_id,
                                           in_shared_thread=True)
            if n.ai_usage in AI_ALLOWED]


def others_in(chain, user_id) -> bool:
    """Whether *chain* holds another person's entry of a thread shared with
    people, for a turn of *user_id*."""
    return any(n.audience_root_id is not None
               and (n.human_owner_id or n.user_id) != user_id for n in chain)


def among_others(node, user_id) -> bool:
    """Whether *node* belongs to a thread shared with people: it stands in
    one, or what a reply under it for *user_id* is built from holds another
    person's entry of one. The second is also a person's own branch, which
    only they read, below somebody's reply in their thread: its entries
    point at no thread."""
    from backend.utils.privacy import pointers_may_exist, reply_context_nodes
    if node.audience_root_id is not None:
        return True
    return pointers_may_exist() and others_in(
        reply_context_nodes(node, user_id), user_id)


# ── "Loore reads only this thread" ──────────────────────────────────────
#
# A setting of the shared entry (Node.circle_loore_reads) for its whole
# thread, whoever asks. An AI reply there is written from the entry, what
# was shared with it and the entries below it on the way to the one that is
# answered. Nothing comes from anybody's profile, memory, other documents
# or other entries, no prompt of the thread fills anything, and there are
# no tools. What the asker wrote for themselves below the entry is read
# when they ask under it: a reply there can be shared only after that entry
# is (apply_requested_sharing), so it takes nothing out.
#
# Off for an ordinary share (Peter, 2026-11-11 and 2026-11-12: the reply
# reads what its requester reads, the prompts read their artifacts). On, and
# nobody can turn it off, in a thread Loore opened for two people
# (utils/thread_of_two).
LOORE_READS_THREAD = "thread"
# Glean reads its asker's profile and intentions against the day's tweets
# or articles, so it has no place here: refused, so that the line the
# thread shows ("Loore reads only this thread") holds without exceptions.
GLEAN_IN_THREAD_MESSAGE = (
    "Loore reads only this thread here, and Glean needs your profile and "
    "intentions. Start Glean from the Glean page or from an entry of your "
    "own.")


def reads_only_thread(entry) -> bool:
    """The shared entry *entry* has the setting."""
    return (entry is not None
            and entry.circle_loore_reads == LOORE_READS_THREAD)


def reply_reads_only_thread(llm_node) -> bool:
    """The AI reply *llm_node* is written from its thread alone: it was
    asked for so (its record, made with the node), or the thread has the
    setting now. A change in between only ever narrows what is read."""
    if llm_node.audience_root_id is None:
        return False
    if (written_with(llm_node) or {}).get("thread_only"):
        return True
    return reads_only_thread(db.session.get(Node, llm_node.audience_root_id))


def part_of_thread(node_id, entry_id):
    """The ids from *node_id* upward that are below the shared entry
    *entry_id*, or below the node of the discussion leading up to it where
    the branch of *node_id* begins. The entry itself is not among them.
    None when the two are not in one thread."""
    from backend.utils.thread_tree import ancestor_chain
    path = {r.id for r in ancestor_chain(entry_id, Node.id, Node.parent_id)}
    below = []
    for r in ancestor_chain(node_id, Node.id, Node.parent_id):
        if r.id in path:
            return frozenset(below)
        below.append(r.id)
    return None


def thread_only_chain(chain, entry_id):
    """The nodes of *chain* (root first) a reply that reads only the
    thread of the shared entry *entry_id* is written from: the entry and
    what is below it, and above it what was shared with it or is public.
    No prompt node of any kind, whoever put it there and whatever it says
    (Node.is_system_prompt): prompts name documents to fill in and turn
    tools on. [] when the node answered is below the entry and the entry
    is not in *chain*, or it is in another thread: with nothing to go by,
    nothing is read."""
    below = part_of_thread(chain[-1].id, entry_id) if chain else None
    if below is None:
        return []
    kept = [n for n in chain if n.id in below or n.id == entry_id
            or n.privacy_level == PrivacyLevel.PUBLIC.value
            or (n.privacy_level == CIRCLES
                and n.audience_root_id == entry_id)]
    return [n for n in kept if not n.is_system_prompt]


def taken_back_above(chain, entry_id, user_id):
    """The ids of the nodes of *chain* (thread_only_chain) that hang, in
    the thread below the shared entry, under an entry *user_id* may not
    read: its writer took it back. The request says so in its place, never
    what it was."""
    from backend.utils.privacy import can_user_see_node_or_placeholder
    if not chain:
        return frozenset()
    below = part_of_thread(chain[-1].id, entry_id) or frozenset()
    there, out = {n.id for n in chain}, set()
    for n in chain:
        above = n.parent if n.id in below else None
        while (above is not None and above.id in below
               and above.id not in there):
            if not (above.is_system_prompt
                    or can_user_see_node_or_placeholder(above, user_id)):
                out.add(n.id)
                break
            above = above.parent
    return frozenset(out)


# ── What an AI reply was written with ───────────────────────────────────

# The tools that read, by what the share step says they looked in.
_READING_TOOLS = {
    "semantic_search": "entries", "read_full": "entries",
    "read_artifact": "documents", "read_todo": "documents",
    "update_artifact": "documents",
}
# How the statement names what was filled in, where it is shorter than the
# name in the dialog (_PLACEHOLDER_NAMES).
_SHORT_NAMES = {
    "summary of recent writing": "recent writing",
    "recent writing, word for word": "recent writing",
    "list of artifacts": "list of documents",
    "whole archive of writing": "archive",
}
WRITTEN_WITH_UNKNOWN = "Loore has no record of what this was written with."
WRITTEN_WITH_THREAD = "Loore wrote this from this thread only."
WRITTEN_WITH_NOTHING_PRIVATE = (
    "Loore wrote this from entries that everybody here can read.")


def written_with(node):
    """The record of what *node*'s request held (Node.written_with), or
    None when there is none or it cannot be read."""
    if node is None or not node.written_with:
        return None
    try:
        record = json.loads(node.written_with)
    except (ValueError, TypeError):
        return None
    return record if isinstance(record, dict) else None


def record_written_with(node, *, thread_only=False, own=None, nodes=None,
                        tools=None):
    """Write what the request behind the AI reply *node* held: the names of
    the asker's documents that were filled in (*own*, _PLACEHOLDER_NAMES),
    the ids of the entries whose text it carried (*nodes*, quoted ones
    included), the reading tools the model used (*tools*), and whether it
    read the thread alone. *nodes* None: asked for, not made yet."""
    node.written_with = json.dumps({
        "thread_only": bool(thread_only), "own": list(own or ()),
        "nodes": sorted(nodes) if nodes is not None else None,
        "tools": sorted(tools or ()),
    })


def own_documents(texts, there):
    """The names (_PLACEHOLDER_NAMES) of what the placeholders in *texts*
    fill in. ``there(placeholder)``: whether the asker has such a document,
    so nothing is named that was empty."""
    return [name for placeholder, name in _PLACEHOLDER_NAMES
            if any(placeholder in (t or "") for t in texts)
            and there(placeholder)]


def _joined(parts):
    return (parts[0] if len(parts) == 1
            else ", ".join(parts[:-1]) + " and " + parts[-1])


def _not_read_by_all(node_ids, entry_id, user_id):
    """(own, others): how many of *node_ids* the people of the thread of
    *entry_id* cannot all read now, *user_id*'s own and other people's. An
    entry that is gone counts among the others'. Without *entry_id* (the
    reply is in no shared thread) only a public entry counts as read."""
    rows = {r.id: r for r in db.session.query(
        Node.id, Node.privacy_level, Node.audience_root_id, Node.user_id,
        Node.human_owner_id, Node.deleted_at).filter(Node.id.in_(node_ids))}
    own = others = 0
    for nid in node_ids:
        r = rows.get(nid)
        if r is not None and r.deleted_at is None and (
                r.privacy_level == PrivacyLevel.PUBLIC.value
                or (entry_id is not None and r.privacy_level == CIRCLES
                    and r.audience_root_id == entry_id)):
            continue
        if r is not None and (r.human_owner_id or r.user_id) == user_id:
            own += 1
        else:
            others += 1
    return own, others


def _all_in_thread(node_ids, entry_id):
    """Every one of *node_ids* stands in the thread of the shared entry
    *entry_id*: shared with it, or public in the discussion above it."""
    from backend.utils.thread_tree import ancestor_chain
    if entry_id is None:
        return False
    path = {r.id for r in ancestor_chain(entry_id, Node.id, Node.parent_id)}
    rows = db.session.query(Node.id, Node.audience_root_id).filter(
        Node.id.in_(node_ids)).all()
    return len(rows) == len(set(node_ids)) and all(
        r.audience_root_id == entry_id or r.id in path for r in rows)


def written_with_line(node):
    """One sentence for the owner of the AI reply *node*, shown where they
    share it: what Loore wrote it with that the people they share it with
    cannot read. Worked out from the record of the reply's own request; an
    entry shared or taken back since counts as it is now. A statement,
    nothing to confirm. None for a node that is no AI reply."""
    if node is None or node.node_type != "llm":
        return None
    record = written_with(node)
    if record is None or record.get("nodes") is None:
        return WRITTEN_WITH_UNKNOWN
    owner_id = node.human_owner_id or node.user_id
    own, others = _not_read_by_all(
        record["nodes"], node.audience_root_id, owner_id)
    if (record.get("thread_only") and not own and not others
            and _all_in_thread(record["nodes"], node.audience_root_id)):
        return WRITTEN_WITH_THREAD
    yours = list(dict.fromkeys(
        _SHORT_NAMES.get(n, n) for n in record.get("own") or ()))
    number = "one" if own == 1 else str(own)
    if own and yours:
        yours.append(f"{number} private "
                     + ("entry" if own == 1 else "entries"))
    looked = sorted({_READING_TOOLS[t] for t in record.get("tools") or ()
                     if t in _READING_TOOLS}, reverse=True)
    said = []
    if yours:
        said.append(f"Loore wrote this with your {_joined(yours)} in view.")
    elif own:
        said.append(f"Loore wrote this with {number} of your private entries "
                    "in view.")
    if others:
        what = ("an entry" if others == 1 else f"{others} entries")
        said.append(
            f"It also had {what} that not everybody here can read." if said
            else f"Loore wrote this with {what} in view that not everybody "
                 "here can read.")
    if looked:
        said.append(("It also" if said else "Loore")
                    + f" looked things up in your {_joined(looked)}.")
    return " ".join(said) or WRITTEN_WITH_NOTHING_PRIVATE


# ── Right before a request ──────────────────────────────────────────────

THREAD_CHANGED = (
    "Something in this thread was taken back, deleted or set to no AI a "
    "moment ago, so Loore didn't send it anywhere. You can ask again.")


def request_still_allowed(entry_id, user_id, node_ids) -> bool:
    """Asked right before each request of a reply goes out that carries
    entries of a shared thread, of the database and not of the session's
    copies: may the text of *node_ids* still go to a model for *user_id*?
    No, when one of them is gone, deleted or marked None, when its owner's
    account allows no AI or is being deleted, or when *user_id* no longer
    reads one of them. *entry_id*: the shared entry whose thread the reply
    is written in (None: one outside, which quotes such an entry); *user_id*
    must still read that thread. What cannot be placed counts as not
    allowed."""
    from backend.utils.privacy import (
        AI_ALLOWED, circle_sets, owners_without_ai)
    node_ids = {i for i in node_ids if i is not None}
    if not node_ids:
        return False
    rows = db.session.query(
        Node.id, Node.ai_usage, Node.deleted_at, Node.privacy_level,
        Node.audience_root_id, Node.user_id, Node.human_owner_id).filter(
        Node.id.in_(node_ids)).all()
    if len(rows) != len(node_ids):
        return False
    from backend.utils.thread_of_two import both_ids
    owners = {r.human_owner_id or r.user_id for r in rows} | {user_id}
    if entry_id is not None:
        owners.update(both_ids(entry_id))
    if owners_without_ai(owners) or db.session.query(User.id).filter(
            User.id.in_(owners), User.deleted_at.isnot(None)).first():
        return False
    forget_circle_access()
    sets = circle_sets(user_id)
    if entry_id is not None and entry_id not in sets.own_entries and (
            entry_id not in sets.readable):
        return False
    open_entries = sets.own_entries | sets.readable
    for r in rows:
        if r.deleted_at is not None or r.ai_usage not in AI_ALLOWED:
            return False
        if ((r.human_owner_id or r.user_id) != user_id
                and r.privacy_level != PrivacyLevel.PUBLIC.value
                and not (r.privacy_level == CIRCLES
                         and r.audience_root_id in open_entries)):
            return False
    return True


def ai_reply_reads(node, user_id):
    """``(names, key)`` of ai_reply_reads_info."""
    info = ai_reply_reads_info(node, user_id)
    return info["ai_reads"], info["ai_reads_key"]


def ai_reply_reads_info(node, user_id):
    """What an AI reply under *node* would read of *user_id*'s own data,
    for the dialog shown before it is generated in a shared thread:
    ``{"ai_reads": names, "ai_reads_key": key,
    "ai_reads_older_default": older}``.

    *names*: the personal placeholders of every prompt node in the chain
    the reply is built from that resolves for the user (their own
    prompt, or one shared with them in a circle), by plain name, and the
    tools when a prompt someone else wrote turns them on.

    *key*: prompts_key of agreement_prompts (the prompts someone ELSE
    wrote that fill the user's data or turn tools on and are not one of
    Loore's defaults unedited). The request for the reply carries the
    key the user saw; the route and the task work it out again and
    refuse when it differs, so a prompt edited after the dialog fills
    nothing the user did not agree to. "" when nothing needs agreeing to:
    only the user's own prompts fill anything (own data, own prompt), or
    every prompt someone else wrote that acts here is a Loore default
    unedited (Peter, 2026-11-12). The clients show the dialog only for a
    key.

    *older*: every prompt the key covers is an older version of Loore's
    own default (default_prompt_state): the dialog says the thread uses an
    older version of Loore's prompt (Peter, 2026-11-12: "show the dialog
    for older defaults, but warn the user that they are old"). False
    when any of them is edited or written from scratch, and with no key.

    The walk is the task's (chain_for_reply). Decrypts only prompt
    nodes, each once."""
    from backend.utils.privacy import acting_prompts
    from backend.utils.session_helpers import chain_has_agentic_prompt
    if reads_only_thread(reply_thread_entry(node, user_id)):
        # The thread alone: no prompt fills anything, nothing to agree to.
        return {"ai_reads": [], "ai_reads_key": "",
                "ai_reads_older_default": False}
    chain = chain_for_reply(node, user_id)
    texts = {}

    def text_of(n):
        if n.id not in texts:
            texts[n.id] = n.get_content() or ""
        return texts[n.id]

    found = []
    for n in acting_prompts(chain, user_id, in_shared_thread=True):
        mine = (n.human_owner_id or n.user_id) == user_id
        if not (mine or is_shared_prompt_for(n, user_id)):
            continue   # a public prompt of someone else's fills nothing
        text = text_of(n)
        for placeholder, name in _PLACEHOLDER_NAMES:
            if placeholder in text and name not in found:
                found.append(name)
    order = [name for _, name in _PLACEHOLDER_NAMES]
    names = sorted(found, key=order.index)
    others = others_prompts(chain, user_id)
    if others and chain_has_agentic_prompt(others):
        names.append(TOOLS_NAME if names else TOOLS_ONLY_NAME)
    theirs = agreement_prompts(
        chain, user_id, texts={n.id: text_of(n) for n in others})
    older = bool(theirs) and all(
        default_prompt_state(n, texts[n.id]) == DEFAULT_OLDER
        for n in theirs)
    return {"ai_reads": names,
            "ai_reads_key": prompts_key({n.id: texts[n.id] for n in theirs}),
            "ai_reads_older_default": older}


def ai_reads(node, user_id):
    return ai_reply_reads(node, user_id)[0]


class ThreadSource:
    """Where a node was written: the entry's id and the entry's owner,
    None when the entry no longer exists. A source nobody owns is
    nobody's to widen."""

    def __init__(self, entry_id, owner_id):
        self.entry_id = entry_id
        self.owner_id = owner_id

    def is_someone_elses(self, user_id) -> bool:
        return self.owner_id is None or self.owner_id != user_id


def thread_source(node):
    """The thread *node* was written into (a ThreadSource), whether or
    not its entry is shared now or still exists; None for a node that
    was not written into anyone's shared thread. A reply in a shared
    thread, typed or written by a model, keeps this for good
    (Node.audience_root_id is never cleared on it and has no foreign
    key, so it outlives the entry), and a node written under such a
    reply is found through its ancestors. The entry itself is not its
    own source.

    Who may widen a node is decided from this, not from what its direct
    parent is at the moment, and a record that no longer resolves stays
    a record: the node is then someone else's for everyone."""
    from backend.utils.thread_tree import ancestor_chain

    def of(entry_id):
        entry = db.session.get(Node, entry_id)
        return ThreadSource(
            entry_id, entry_owner_id(entry) if entry is not None else None)

    if node.audience_root_id is not None and node.audience_root_id != node.id:
        return of(node.audience_root_id)
    if node.id is None or node.parent_id is None:
        return None
    chain = ancestor_chain(
        node.id, Node.id, Node.parent_id, Node.audience_root_id)
    for row in chain[1:]:
        if row.audience_root_id is not None:
            return of(row.audience_root_id)
    return None


def clear_audience(node):
    """*node* stops being a shared entry (it was taken back to Only me,
    made public, or joined a thread). Replies that pointed at it keep
    pointing: with no shared entry behind them only their own authors
    and the entry's author read them."""
    if node.id is None:
        return
    NodeCircle.query.filter_by(node_id=node.id).delete(
        synchronize_session=False)
    NodeReader.query.filter_by(node_id=node.id).delete(
        synchronize_session=False)
    forget_circle_access()


def chosen_readers(entry_id):
    """Whom the author chose for the entry: the ids of its circles, and of
    the people named for it."""
    return (
        {cid for (cid,) in db.session.query(NodeCircle.circle_id)
         .filter_by(node_id=entry_id)},
        {uid for (uid,) in db.session.query(NodeReader.user_id)
         .filter_by(node_id=entry_id)})


def names_not_taken_off(node, usernames, usernames_from):
    """*usernames* without the people who were named on *node* when the
    form was filled with *usernames_from* and are no longer named on it:
    they left (or the author took them off in another form). A save from
    a form opened before that keeps them off; a name the form did not
    start with is named as asked, so the author adds a person who left
    again from a form opened afterwards. Without *usernames_from* (a new
    entry, a client that does not send it) *usernames* stand as asked."""
    started = {n.lower() for n in split_names(usernames_from)}
    if not started or node.id is None:
        return usernames
    named_now = {name.lower() for (name,) in db.session.query(User.username)
                 .join(NodeReader, NodeReader.user_id == User.id)
                 .filter(NodeReader.node_id == node.id)}
    gone = started - named_now
    return [n for n in split_names(usernames) if n.lower() not in gone]


def set_audience(node, user, circle_ids, usernames, now=None,
                 usernames_from=None):
    """Make *node* a shared entry read by *circle_ids* (the user's own
    circles) and *usernames* (for this entry only), replacing what it
    was shared with. A circle it was already shared with keeps the time
    of that share, which a member's "Only new entries" cut-off is
    compared with. People who can read it now and could not before get
    their note. *usernames_from*: the names the edit form started with
    (names_not_taken_off). Raises AudienceError; refuses an audience
    nobody is in. The caller commits. Returns the readers' usernames."""
    now = now or datetime.utcnow()
    if node.is_system_prompt:
        # A prompt is shared only as part of the whole discussion that
        # leads up to a shared entry (share_thread_path), never alone.
        raise AudienceError(PROMPT_ALONE, code="circle_prompt_node")
    usernames = names_not_taken_off(node, usernames, usernames_from)
    circles, people = resolve_audience(user, circle_ids, usernames)
    if not preview_readers(circles, people, user.id, entry=node):
        raise AudienceError(NO_READERS, code="circle_no_readers")

    was_shared = is_shared_entry(node)
    before = reader_ids(node.id) if was_shared else set()
    # Checked before anything is written: only the readers this save adds
    # get a note, so saving the same audience again is never refused.
    refuse_over_share_note_limit(
        user.id, len(_note_targets(
            node, _audience_ids(circles, people, user.id, entry=node)
            - before)))

    if node.privacy_level != CIRCLES:
        node.set_privacy_level(CIRCLES)
    node.audience_root_id = node.id

    have = {row.circle_id: row
            for row in NodeCircle.query.filter_by(node_id=node.id)}
    want = {c.id for c in circles}
    for cid, row in have.items():
        if cid not in want:
            db.session.delete(row)
    for cid in want - have.keys():
        db.session.add(NodeCircle(node_id=node.id, circle_id=cid,
                                  shared_at=now))
    named = {row.user_id: row
             for row in NodeReader.query.filter_by(node_id=node.id)}
    want_people = {u.id for u in people}
    for uid, row in named.items():
        if uid not in want_people:
            db.session.delete(row)
    for uid in want_people - named.keys():
        db.session.add(NodeReader(node_id=node.id, user_id=uid,
                                  created_at=now))
    db.session.flush()
    forget_circle_access()

    # A long entry is saved as a chain of parts: they are the entry, so
    # its readers read all of it.
    from backend.utils.node_split import split_chain_parts
    parts = split_chain_parts(node)
    for part in parts:
        join_thread_audience(part, node)
    # No AI reply joins the audience here: every AI reply is created
    # private and is shared only by its owner, once it is written (Peter,
    # 2026-11-12). An entry created "circles" gets no automatic reply
    # (llm_nodes.auto_generate_refusal), and the user's replies below an
    # older entry join only through "apply to my replies".

    after = reader_ids(node.id)
    note_shared(node, after - before)
    return [u.username for u in readers_of(node)]


def join_thread_audience(node, entry):
    """*node*, a reply in *entry*'s shared thread, is read by the
    thread's audience."""
    if node.privacy_level != CIRCLES:
        node.set_privacy_level(CIRCLES)
    if node.audience_root_id == node.id:
        clear_audience(node)
    node.audience_root_id = entry.id
    forget_circle_access()


def reply_thread_entry(parent, user_id):
    """The shared entry whose thread an AI reply under *parent* for
    *user_id* is written in, or None: *parent* is a node of a thread
    that is shared now (the entry itself, or a reply that points at it,
    whatever the reply's own level), *user_id* can read *parent*, and
    they read the thread as its author or as part of its audience."""
    from backend.utils.privacy import (
        can_user_access_node, in_audience, pointers_may_exist)
    if parent is None or not pointers_may_exist():
        return None
    pointer = parent.audience_root_id
    if pointer is None:
        # A member's own Only-me branch in someone else's shared thread:
        # what they wrote under their own Only-me node there carries no
        # pointer, and its thread is found through its ancestors
        # (thread_source). An AI reply asked for in that branch is a reply
        # in the thread like any other of theirs: Only me, and closed and
        # deleted with their access to the entry. The author's own
        # private branches stay as they are, except where Loore reads only
        # the thread: a reply asked for there could be shared later with
        # the entry it answers, so the setting has to hold for it.
        if (parent.privacy_level != PrivacyLevel.PRIVATE.value
                or (parent.human_owner_id or parent.user_id) != user_id):
            return None
        source = thread_source(parent)
        if source is None or source.entry_id is None:
            return None
        if not source.is_someone_elses(user_id) and not reads_only_thread(
                db.session.get(Node, source.entry_id)):
            return None
        pointer = source.entry_id
    entry = (parent if pointer == parent.id
             else db.session.get(Node, pointer))
    if (entry is None or entry.deleted_at is not None
            or not is_shared_entry(entry)):
        return None
    owner_id = entry_owner_id(entry)
    if not entry_open(entry):
        return None
    if user_id != owner_id and not in_audience(entry.id, user_id):
        return None
    if not can_user_access_node(parent, user_id):
        return None
    return entry


def join_ai_reply(node, entry):
    """*node*, a new AI reply in *entry*'s shared thread, joins the
    thread: its pointer is set for good (where it was written). Every AI
    reply is created "private" (Peter, 2026-11-12), so it is its
    requester's alone until they share it with the thread through Edit
    (apply_requested_sharing). A level other than private, which no
    caller passes now, would be "circles". Never public."""
    if node.privacy_level != PrivacyLevel.PRIVATE.value:
        if node.id is None:
            node.privacy_level = CIRCLES     # no content to move yet
        elif node.privacy_level != CIRCLES:
            node.set_privacy_level(CIRCLES)
    node.audience_root_id = entry.id
    forget_circle_access()


def leave_audience(node):
    """*node* is no longer "circles". An entry of the author's own stops
    being shared: its audience rows go, and the discussion leading up to
    it that was shared with it goes back to its author, as when that box
    is unticked: shared again later, the entry is shared alone, as its
    form says. Every other pointer stays: it is read for access only
    while the node is "circles", an entry's pointer at itself is how its
    author keeps reading the replies written into it, and a reply's
    pointer is the record of where it came from (thread_source)."""
    if node.audience_root_id is not None and node.audience_root_id == node.id:
        release_thread_path(node)
        clear_audience(node)
        node.circle_loore_reads = None
    forget_circle_access()


def thread_write_refusal(source, user):
    """Why *user* may not keep or put a node of theirs in the shared
    thread *source* (a ThreadSource of someone else's) where its people
    read it, as an AudienceError (403 ``circle_thread_closed``), or None.

    Its people read what is written there only while the entry is shared
    and the writer reads the thread as part of its audience (they were
    not removed, did not hide its author, and Circles is on for them).
    Otherwise the writer may take the node back to Only me but not change
    what the thread's people read. Nothing is refused while nobody but
    the writer reads the node: Circles off for the entry's author, or the
    entry gone for good (as before Circles)."""
    from backend.utils.privacy import in_audience
    entry = (db.session.get(Node, source.entry_id)
             if source is not None and source.entry_id is not None else None)
    if entry is None or not entry_open(entry):
        return None
    if (entry.deleted_at is None and is_shared_entry(entry)
            and circles_enabled(user) and in_audience(entry.id, user.id)):
        return None
    return AudienceError(THREAD_CLOSED, code="circle_thread_closed",
                         status=403)


def apply_requested_sharing(node, user, data, *, old_privacy=None,
                            creating=False):
    """The Circles part of saving a node whose privacy_level has already
    been validated and set from *data*: called by the create and edit
    routes after the node has an id. Raises AudienceError before
    anything of the audience is written. Does nothing while Circles is
    off for the user (a "circles" node then reads as private, as before
    the feature).

    * Not "circles" (any more): the node stops being shared. A reply in
      someone else's shared thread cannot be made public by its writer.
    * "circles" on a reply in a shared thread: it joins the thread's
      audience. A different audience for it is refused.
    * "circles" on anything else: the audience in *data* (``circle_ids``,
      ``circle_usernames``) replaces the entry's; with
      ``circle_usernames_from``, the names the edit form started with,
      a person taken off since is not named again (names_not_taken_off).
      Without one, an entry
      that is already shared keeps its audience; one that would newly
      become "circles" on an edit is refused; a new node is left without
      an audience (private) for the client to share in a second step.
    """
    wants = "circle_ids" in data or "circle_usernames" in data
    names_an_audience = wants and bool(
        data.get("circle_ids") or split_names(data.get("circle_usernames")))
    # What was written into someone else's thread (a reply, a reply to a
    # reply, an AI reply the user asked for) is read by that thread's
    # audience or
    # by its writer alone, whatever its parent is now and whether or not
    # Circles is on for the writer: never public, never another audience.
    from backend.utils.privacy import pointers_may_exist
    source = thread_source(node) if pointers_may_exist() else None
    if source is not None and source.is_someone_elses(user.id):
        if node.privacy_level == PrivacyLevel.PUBLIC.value:
            raise _thread_public_refusal(source.entry_id)
        if node.privacy_level != CIRCLES:
            leave_audience(node)
            return None
        refused = thread_write_refusal(source, user)
        if refused is not None:
            raise refused
        if names_an_audience:
            raise AudienceError(REPLY_AUDIENCE, code="circle_reply_audience")
        _refuse_prompt_alone(node, source.entry_id, old_privacy)
        # A node of the writer's own Only-me branch (under a node the
        # thread's people do not read) stays Only me: it joins the
        # audience only where its parent is read by it. A node that is
        # "circles" already keeps it through an edit of its text.
        if old_privacy != CIRCLES:
            parent = (db.session.get(Node, node.parent_id)
                      if node.parent_id is not None else None)
            in_thread = shared_entry_of(parent)
            if in_thread is None or in_thread.id != source.entry_id:
                raise AudienceError(ONLY_ME_BRANCH,
                                    code="circle_only_me_branch")
        # Back in its thread (when the thread is still there to point at).
        if source.entry_id and node.audience_root_id != node.id:
            node.audience_root_id = source.entry_id
        forget_circle_access()
        return None
    if node.privacy_level != CIRCLES:
        # Also with Circles off for the user: an entry taken back stops
        # being shared.
        if old_privacy == CIRCLES or node.audience_root_id is not None:
            leave_audience(node)
        return None
    if not circles_enabled(user):
        return None
    thread_entry = parent_shared_entry(node)
    if thread_entry is not None:
        if wants and (data.get("circle_ids")
                      or split_names(data.get("circle_usernames"))):
            raise AudienceError(REPLY_AUDIENCE, code="circle_reply_audience")
        _refuse_prompt_alone(node, thread_entry.id, old_privacy)
        join_thread_audience(node, thread_entry)
        return None
    if not wants:
        # A text-only edit keeps what the entry is shared with; a new
        # node waits for its second step. Becoming "circles" on an edit
        # needs an audience.
        if creating or old_privacy == CIRCLES:
            return None
        raise AudienceError(NO_READERS, code="circle_no_readers")
    if (node.human_owner_id or node.user_id) != user.id:
        raise AudienceError(ONLY_AUTHOR, code="circle_not_author", status=403)
    readers = set_audience(node, user, data.get("circle_ids"),
                           data.get("circle_usernames"),
                           usernames_from=data.get("circle_usernames_from"))
    if "circle_reads_only_thread" in data:
        # The tick "Loore reads only this thread". An app that doesn't
        # know it sends nothing and changes nothing.
        node.circle_loore_reads = (
            LOORE_READS_THREAD if data["circle_reads_only_thread"] else None)
    share_thread_path(node, user, data)
    return readers


def _refuse_prompt_alone(node, entry_id, old_privacy):
    """A prompt node joins a thread's audience only with the whole
    discussion leading up to a shared entry (share_thread_path), never on
    its own: not as a reply in the thread (a Voice or Text-mode session
    started under a shared node keeps its prompt to its starter), and not
    as a prompt below its author's own shared entry. A prompt the path
    share already put in this audience keeps it (an edit of its text)."""
    if not node.is_system_prompt:
        return
    if old_privacy == CIRCLES and node.audience_root_id == entry_id:
        return
    raise AudienceError(PROMPT_ALONE, code="circle_prompt_node")


def join_reply(node, parent, user_id) -> bool:
    """The explicit act that puts a person's new node in a shared
    thread's audience: called by the paths on which a person replies
    into the thread (typed, recorded, uploaded), before the node is
    saved. *node* is "circles" and *parent* is a node of a shared thread
    that *user_id* can read; otherwise nothing happens and the node
    keeps what it was created with. An AI reply joins through
    join_ai_reply (llm_nodes.create_llm_placeholder). No other code path
    makes a new node readable by a thread's audience."""
    from backend.utils.privacy import can_user_access_node
    if (node is None or parent is None or node.privacy_level != CIRCLES
            or node.audience_root_id is not None):
        return False
    entry = shared_entry_of(parent)
    if entry is None or not can_user_access_node(parent, user_id):
        return False
    node.audience_root_id = entry.id
    forget_circle_access()
    return True


def reply_requires_circles(parent, privacy_level, user_id) -> bool:
    """A reply under a shared node must itself be "circles" (it is then
    read by the thread's audience), the rule public threads have. Only
    for a parent *user_id* can read: for any other parent the route's
    own answer for a parent that does not exist stands."""
    from backend.utils.privacy import can_user_access_node
    return (privacy_level != CIRCLES and parent is not None
            and can_user_access_node(parent, user_id)
            and shared_entry_of(parent) is not None)


def circle_reply_required_response():
    from flask import jsonify
    return jsonify({"error": REPLY_AUDIENCE,
                    "code": "circle_reply_required"}), 400


THREAD_PUBLIC = "Only the author of the entry can make this thread public."


def _thread_public_refusal(entry_id):
    """Everyone, for a node in someone else's thread: refused."""
    from backend.utils.thread_of_two import THREAD_STAYS_PRIVATE, is_opening
    opening = entry_id is not None and is_opening(
        db.session.get(Node, entry_id))
    return AudienceError(THREAD_STAYS_PRIVATE if opening else THREAD_PUBLIC,
                         code="circle_thread_public", status=403)


def new_node_thread_refusal(parent, privacy_level, user):
    """The rule apply_requested_sharing holds a node written into someone
    else's shared thread to, for a node *user* is about to create under
    *parent* at *privacy_level*: an AudienceError, or None. Decided by the
    thread (the parent's own pointer, else its ancestors': thread_source),
    not by whether the parent itself is shared now, so a reply under the
    writer's own Only-me node in that thread is held to it too.

    * Everyone: refused (403 circle_thread_public). Only the entry's
      author makes their thread public.
    * Circles: refused where the thread's people would not read it: the
      thread is closed to the writer (thread_write_refusal, 403), or the
      parent is in the writer's own Only-me branch (400
      circle_only_me_branch).
    * Only me: allowed.

    Whether or not Circles is on for the writer, as in
    apply_requested_sharing."""
    from backend.utils.privacy import pointers_may_exist
    if parent is None or user is None or not pointers_may_exist():
        return None
    if (parent.audience_root_id is not None
            and parent.audience_root_id == parent.id):
        source = ThreadSource(parent.id, entry_owner_id(parent))
    else:
        source = thread_source(parent)
    if source is None or not source.is_someone_elses(user.id):
        return None
    if privacy_level == PrivacyLevel.PUBLIC.value:
        return _thread_public_refusal(source.entry_id)
    if privacy_level != CIRCLES:
        return None
    refused = thread_write_refusal(source, user)
    if refused is not None:
        return refused
    in_thread = shared_entry_of(parent)
    if in_thread is None or in_thread.id != source.entry_id:
        return AudienceError(ONLY_ME_BRANCH, code="circle_only_me_branch")
    return None


def new_reply_refusal(parent, privacy_level, user):
    """The one check every path that creates a node under *parent* runs
    before it writes anything (typed, uploaded, chunked upload, live
    transcription, a recording's session and its save): a response for
    the route to return, or None.

    * Under a node of a shared thread the user reads, the reply is
      "circles" (400 circle_reply_required), as a reply under a public
      node is public; only while Circles is on for the user.
    * In someone else's shared thread, wherever the parent sits in it,
      the thread rule (new_node_thread_refusal)."""
    if parent is None or user is None:
        return None
    if circles_enabled(user) and reply_requires_circles(
            parent, privacy_level, user.id):
        return circle_reply_required_response()
    refused = new_node_thread_refusal(parent, privacy_level, user)
    return refused.response() if refused is not None else None


# ── Notes and mutes ─────────────────────────────────────────────────────

def muted_ids(user_id):
    """Ids of the people whose entries *user_id* chose not to see."""
    return {uid for (uid,) in db.session.query(
        CircleMute.muted_user_id).filter_by(user_id=user_id)}


def _note_targets(entry, user_ids):
    """Those of *user_ids* note_shared writes a note to for *entry*: not
    its author, not a reader who hid the author, not one who already had
    a note about it."""
    owner_id = entry_owner_id(entry)
    user_ids = {u for u in user_ids if u != owner_id}
    if not user_ids:
        return set()
    hid = {uid for (uid,) in db.session.query(CircleMute.user_id).filter(
        CircleMute.muted_user_id == owner_id,
        CircleMute.user_id.in_(user_ids))}
    noted = set()
    if entry.id is not None:
        noted = {uid for (uid,) in db.session.query(
            UserNotification.user_id).filter(
            UserNotification.type == NOTE_TYPE,
            UserNotification.node_id == entry.id,
            UserNotification.user_id.in_(user_ids))}
    return user_ids - hid - noted


def refuse_over_share_note_limit(sender_id, new_notes):
    """Raise AudienceError (429) when *new_notes* more notes about
    *sender_id*'s shares would pass SHARE_NOTES_PER_WINDOW within the
    last SHARE_NOTES_WINDOW_HOURS. A save that adds no note is never
    refused."""
    if new_notes <= 0:
        return
    since = datetime.utcnow() - timedelta(hours=SHARE_NOTES_WINDOW_HOURS)
    written = UserNotification.query.filter(
        UserNotification.type == NOTE_TYPE,
        UserNotification.actor_user_id == sender_id,
        UserNotification.created_at >= since).count()
    if written + new_notes > SHARE_NOTES_PER_WINDOW:
        raise AudienceError(SHARE_NOTES_LIMIT, code="circle_share_limit",
                            status=429)


def note_shared(entry, user_ids):
    """One note per reader for a newly shared entry (never a second one
    for the same entry, never to a reader who hid the author, never to
    the author). Adds rows; the caller commits. System text only: the
    author's name is added when the note is shown."""
    owner_id = entry_owner_id(entry)
    added = 0
    for uid in sorted(_note_targets(entry, user_ids)):
        db.session.add(UserNotification(
            user_id=uid, type=NOTE_TYPE,
            title="An entry was shared with you.",
            body="You find it under Shared with you, whenever you want to.",
            link=f"/node/{entry.id}",
            node_id=entry.id, actor_user_id=owner_id))
        added += 1
    return added


def mute(user_id, sender):
    """"Don't show <name>'s entries": the sender's shared entries are
    closed to *user_id* and no note about them arrives, until undone.
    The notes already waiting go too. The sender is never told."""
    if CircleMute.query.filter_by(
            user_id=user_id, muted_user_id=sender.id).first() is None:
        db.session.add(CircleMute(user_id=user_id, muted_user_id=sender.id))
    UserNotification.query.filter_by(
        user_id=user_id, type=NOTE_TYPE, actor_user_id=sender.id,
        status="unread").update(
        {"status": "read", "read_at": datetime.utcnow()},
        synchronize_session=False)
    forget_circle_access()


def unmute(user_id, sender_id):
    CircleMute.query.filter_by(
        user_id=user_id, muted_user_id=sender_id).delete(
        synchronize_session=False)
    forget_circle_access()


# ── Leaving (Peter, 2026-11-23) ─────────────────────────────────────────
#
# A reader takes themselves out of an audience they were put in without
# being asked. Leaving deletes the rows that made them a reader, exactly
# the rows the author's own "Remove" or Edit deletes, so from then on
# they get the answers a removed reader gets (404 on the thread, nothing
# in Shared with you, no note shown), they are no longer named to the
# other readers, and the author's lists no longer show them (her circle's
# members, the entry's names). The author gets no note, as the reader
# gets none when removed; she can add them again (asking first is not
# part of this). Their own replies in the thread stay, as after removal.

class LeavePlan:
    """What leaving would delete for one reader and author: the reader
    rows (``named_ids``, NodeReader ids), the memberships
    (``member_ids``, CircleMember ids) and how many of the author's
    shared entries close to the reader with them (``closes``, the entry
    left included). How many circles that is stays the author's: only
    she sees her circles."""

    def __init__(self, named_ids, member_ids, closes):
        self.named_ids = named_ids
        self.member_ids = member_ids
        self.closes = closes

    def __bool__(self):
        return bool(self.named_ids or self.member_ids)


def _owned_by(author_id):
    return func.coalesce(Node.human_owner_id, Node.user_id) == author_id


def leave_plan(user_id, author_id, entry=None):
    """The LeavePlan for *user_id* leaving *author_id*'s audience.

    With *entry* (leaving from a shared entry's page): the user's name on
    that entry, and their place in each of the author's circles through
    which they read it (a membership whose "Only new entries" cut-off
    keeps the entry closed to them is not one). Other entries shared with
    those circles close too, which the dialog states.

    Without *entry* (leaving a person the user hid, whose entries they
    cannot open; the route offers it for those people only): every place
    in the author's circles and every entry of the author's that names
    the user.

    ``closes`` counts the author's live shared entries whose audience
    holds the user now and would not afterwards. Mutes play no part: a
    reader who hid the author is still in her audience until they leave.
    Ids only: nothing is decrypted."""
    members = (db.session.query(CircleMember.id, CircleMember.circle_id,
                                CircleMember.entries_from)
               .join(Circle, Circle.id == CircleMember.circle_id)
               .filter(CircleMember.user_id == user_id,
                       Circle.user_id == author_id).all())
    since = {cid: entries_from for _mid, cid, entries_from in members}
    alive = (*_alive_shared_entry(), _owned_by(author_id))
    named = {nid for (nid,) in db.session.query(NodeReader.node_id)
             .join(Node, Node.id == NodeReader.node_id)
             .filter(NodeReader.user_id == user_id, *alive)}
    shares = []
    if since:
        shares = (db.session.query(NodeCircle.node_id, NodeCircle.circle_id,
                                   NodeCircle.shared_at)
                  .join(Node, Node.id == NodeCircle.node_id)
                  .filter(NodeCircle.circle_id.in_(list(since)), *alive)
                  .all())

    def grants(circle_id, shared_at):
        cut = since[circle_id]
        return cut is None or shared_at >= cut

    if entry is not None:
        left = {cid for nid, cid, at in shares
                if nid == entry.id and grants(cid, at)}
        named_ids = [rid for (rid,) in db.session.query(NodeReader.id)
                     .filter_by(node_id=entry.id, user_id=user_id)]
        named_after = named - {entry.id}
    else:
        left = set(since)
        named_ids = [rid for (rid,) in db.session.query(NodeReader.id)
                     .join(Node, Node.id == NodeReader.node_id)
                     .filter(NodeReader.user_id == user_id,
                             _owned_by(author_id))]
        named_after = set()
    before = named | {nid for nid, cid, at in shares if grants(cid, at)}
    after = named_after | {nid for nid, cid, at in shares
                           if cid not in left and grants(cid, at)}
    member_ids = [mid for mid, cid, _ in members if cid in left]
    return LeavePlan(named_ids, member_ids, len(before - after))


def leave(plan):
    """Delete what *plan* names. The caller commits."""
    if plan.named_ids:
        NodeReader.query.filter(NodeReader.id.in_(plan.named_ids)).delete(
            synchronize_session=False)
    if plan.member_ids:
        CircleMember.query.filter(
            CircleMember.id.in_(plan.member_ids)).delete(
            synchronize_session=False)
    forget_circle_access()


def leavable_authors(user_id, author_ids):
    """Those of *author_ids* whose audience still holds *user_id* in some
    way leaving would end: a place in one of their circles, or their name
    on an entry of theirs. For the people the user hid, whose entries the
    user cannot open to leave from."""
    author_ids = list(author_ids)
    if not author_ids:
        return set()
    in_circle = {uid for (uid,) in db.session.query(Circle.user_id)
                 .join(CircleMember, CircleMember.circle_id == Circle.id)
                 .filter(CircleMember.user_id == user_id,
                         Circle.user_id.in_(author_ids))}
    owner = func.coalesce(Node.human_owner_id, Node.user_id)
    named = {uid for (uid,) in db.session.query(owner)
             .join(NodeReader, NodeReader.node_id == Node.id)
             .filter(NodeReader.user_id == user_id,
                     owner.in_(author_ids)).distinct()}
    return in_circle | named


# ── Deletion ────────────────────────────────────────────────────────────

def node_rows_filters(node_ids):
    """(model, condition) for the rows that hang off nodes: deleted with
    them by every purge."""
    return (
        (NodeCircle, NodeCircle.node_id.in_(node_ids)),
        (NodeReader, NodeReader.node_id.in_(node_ids)),
        (UserNotification, UserNotification.node_id.in_(node_ids)),
    )


def user_rows_filters(user_id, everything=True, before=None):
    """(model, condition, count key) for the rows of Circles that a purge
    of *user_id* deletes, in an order that respects the foreign keys.

    An account deletion (*everything*): all that belongs to or names the
    user: the shares and members of their circles, their memberships in
    other people's circles, the entries they were named for, the mutes
    by and of them, the notes about their entries, their circles.

    "Delete all my content" (not *everything*; Peter, 2026-11-11): only
    what is the user's own, made until the request (*before*; what the
    user makes afterwards stays, #590). The circles they made go, with
    their members and shares; the list of people they hid goes; the
    notes about their entries go with the entries. What other people
    keep about them stays: their place in other people's circles ("it's
    Anna's circle so Ben should stay in it"), the entries other people
    named them for, and other people's choice to hide them."""
    if everything:
        own_circles = select(Circle.id).where(Circle.user_id == user_id)
        return (
            (NodeCircle, NodeCircle.circle_id.in_(own_circles),
             "node_circle"),
            (CircleMember, or_(CircleMember.circle_id.in_(own_circles),
                               CircleMember.user_id == user_id),
             "circle_member"),
            (NodeReader, NodeReader.user_id == user_id, "node_reader"),
            (CircleMute, or_(CircleMute.user_id == user_id,
                             CircleMute.muted_user_id == user_id),
             "circle_mute"),
            (UserNotification, UserNotification.actor_user_id == user_id,
             "circle_note"),
            (Circle, Circle.user_id == user_id, "circle"),
        )

    def until(cond, column):
        return cond if before is None else and_(cond, column <= before)

    circles = until(Circle.user_id == user_id, Circle.created_at)
    own_circles = select(Circle.id).where(circles)
    return (
        (NodeCircle, NodeCircle.circle_id.in_(own_circles), "node_circle"),
        (CircleMember, CircleMember.circle_id.in_(own_circles),
         "circle_member"),
        (CircleMute, until(CircleMute.user_id == user_id,
                           CircleMute.created_at), "circle_mute"),
        (UserNotification,
         until(and_(UserNotification.actor_user_id == user_id,
                    UserNotification.type == NOTE_TYPE),
               UserNotification.created_at), "circle_note"),
        (Circle, circles, "circle"),
    )
