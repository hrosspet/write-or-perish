"""A thread that only two people can read, opened by Loore (Circles).

What an introduction needs once both have said yes: one shared entry that
belongs to neither of them, with the text both have read, and room for both
to answer. ``open_thread_of_two`` makes it; everything else is Circles as it
is (utils/circles, utils/privacy), with these differences:

* The entry is Loore's (the account ``loore-introductions``, which nobody
  can sign in to). Both people are its named readers with the same rights:
  neither can change the text, add a third person or make it public, and
  neither closes it for the other by what they do with their account's
  settings.
* Loore reads only this thread (circles.LOORE_READS_THREAD), for good.
* Leaving is the reader's "Leave" of Circles: no word to the other, whose
  thread says who reads it. When the second has left too, the entry is
  deleted.
* An account that is deleted takes the entry with it: closed to the other
  from the day it asks (as every entry of a deleted account is), wiped with
  the rest of its data. It holds what Loore wrote about that person, and
  their name. The other person's own replies stay theirs.

Home tells each of the two, in one line, when the other has written there
(``line_on_home``), until they open the thread; for an ordinary shared entry
nobody is told of replies.

The table ThreadOfTwo names the two for as long as both accounts exist, also
after both have left and the entry is purged (``forget_entry``): Loore
doesn't introduce them to each other again (``met_in_a_thread``). The
readers' rows alone would forget a person who left before deleting their
account.
"""
import json
import logging
from datetime import datetime

from backend.extensions import db
from backend.models import Node, NodeReader, ThreadOfTwo, User
from backend.utils.privacy import PrivacyLevel, forget_circle_access
from backend.utils.system_accounts import INTRODUCTIONS_USERNAME

logger = logging.getLogger(__name__)

THREAD_STAYS_PRIVATE = "This thread can't be made public."
# The account of one of the two keeps AI out. The sentence says it of the
# thread: the other person learns nothing of that account's setting, as
# everywhere (privacy.speech_refused_message).
ONE_KEEPS_AI_OUT = (
    "AI usage is set to None in this thread, so no AI can read it.")


class CannotOpen(ValueError):
    """No thread was opened, and why (for the log and the caller; no name
    and no text in it)."""


def introductions_user():
    """The account Loore's openings belong to, made when first needed: no
    way to sign in, like the other system accounts. Does not commit."""
    from sqlalchemy.exc import IntegrityError
    user = User.query.filter_by(username=INTRODUCTIONS_USERNAME).first()
    if user is not None:
        return user
    try:
        with db.session.begin_nested():
            user = User(username=INTRODUCTIONS_USERNAME, approved=False,
                        plan="free", default_ai_usage="none")
            db.session.add(user)
        return user
    except IntegrityError:
        return User.query.filter_by(username=INTRODUCTIONS_USERNAME).one()


def is_opening(node) -> bool:
    """*node* is an entry Loore opened a thread of two with. Attributes
    only for every other node."""
    if (node is None or node.audience_root_id is None
            or node.audience_root_id != node.id
            or node.circle_loore_reads is None):
        return False
    owner = db.session.get(User, node.user_id)
    return owner is not None and owner.username == INTRODUCTIONS_USERNAME


def both_ids(node_id):
    """The ids of the two people the opening *node_id* was made for, also
    one who has left; () for any other node."""
    row = ThreadOfTwo.query.filter_by(node_id=node_id).first()
    return (row.first_user_id, row.second_user_id) if row else ()


def others_of(node_ids, user_id):
    """{node id: the User the thread was opened with, for *user_id*} for
    the openings among *node_ids*; None for an account that is deleted or
    being deleted."""
    if not node_ids:
        return {}
    rows = ThreadOfTwo.query.filter(ThreadOfTwo.node_id.in_(node_ids)).all()
    other = {r.node_id: (r.second_user_id if r.first_user_id == user_id
                         else r.first_user_id) for r in rows}
    users = {u.id: u for u in User.query.filter(
        User.id.in_(set(other.values())), User.deleted_at.is_(None))}
    return {nid: users.get(uid) for nid, uid in other.items()}


def closed_by_deletion(node_ids):
    """Those of *node_ids* that are openings for a person whose account is
    being deleted: closed to both from the first day (privacy
    ._load_circle_sets), open again if that person comes back."""
    if not node_ids:
        return set()
    return {i for (i,) in db.session.query(ThreadOfTwo.node_id).join(
        User, db.or_(User.id == ThreadOfTwo.first_user_id,
                     User.id == ThreadOfTwo.second_user_id)).filter(
        ThreadOfTwo.node_id.in_(node_ids), User.deleted_at.isnot(None))}


# ── The line on Home ────────────────────────────────────────────────────

def _reads_as(entry_id, user_id):
    """The reader's row of *user_id* in the thread of two *entry_id*, or
    None: not one of the two, left, or no thread of two."""
    if user_id not in both_ids(entry_id):
        return None
    return NodeReader.query.filter_by(
        node_id=entry_id, user_id=user_id).first()


def _written_by_the_other(entry_ids, user_id):
    """[(id, entry id, whose)] of what the other person has in these
    threads now, newest first: their entries, and answers of Loore's they
    shared."""
    from backend.utils.circles import CIRCLES
    owner = db.func.coalesce(Node.human_owner_id, Node.user_id)
    return db.session.query(Node.id, Node.audience_root_id, owner).filter(
        Node.audience_root_id.in_(entry_ids), Node.id.notin_(entry_ids),
        Node.privacy_level == CIRCLES, Node.deleted_at.is_(None),
        owner != user_id).order_by(Node.id.desc()).all()


def _seen(row):
    return set(json.loads(row.seen_ids or "[]"))


def line_on_home(user_id):
    """What Home says to *user_id* about their threads of two: the newest
    entry of another person they have not had on the screen, as
    {"entry_id", "node_id", "username"}, or None. One line, however many
    entries and threads there are; no count. Nothing for a thread whose
    line they turned off, that is closed to them, or with a person they
    hid."""
    from backend.utils.circles import muted_ids
    from backend.utils.privacy import can_user_access_node
    rows = {r.node_id: r for r in NodeReader.query.join(
        ThreadOfTwo, ThreadOfTwo.node_id == NodeReader.node_id).filter(
        NodeReader.user_id == user_id) if not r.no_line}
    if not rows:
        return None
    seen = {nid: _seen(r) for nid, r in rows.items()}
    hidden = muted_ids(user_id)
    for node_id, entry_id, writer_id in _written_by_the_other(
            list(rows), user_id):
        if node_id in seen[entry_id] or writer_id in hidden:
            continue
        writer = db.session.get(User, writer_id)
        if writer is not None and can_user_access_node(
                db.session.get(Node, node_id), user_id):
            return {"entry_id": entry_id, "node_id": node_id,
                    "username": writer.username}
    return None


def mark_shown(entry_id, user_id, shown_ids):
    """The thread's page says which entries (*shown_ids*) *user_id* has had
    on the screen: what the other wrote among them is no news on Home any
    more. An entry in another branch, which that page doesn't show, still
    is. False when *user_id* is no reader of a thread of two *entry_id*.
    The caller commits."""
    if _reads_as(entry_id, user_id) is None:
        return False
    # Two devices at the same moment: one after the other, each adds.
    row = NodeReader.query.filter_by(
        node_id=entry_id, user_id=user_id).with_for_update(
        ).populate_existing().first()
    if row is None:
        return False
    shown = {i for i, _, _ in _written_by_the_other(
        [entry_id], user_id)} & set(shown_ids)
    if shown - _seen(row):
        row.seen_ids = json.dumps(sorted(shown | _seen(row)))
    return True


def tells(entry_id, user_id):
    """Whether Home tells *user_id* when the other writes there; None for
    who is not a reader of a thread of two."""
    row = _reads_as(entry_id, user_id)
    return None if row is None else not row.no_line


def set_tells(entry_id, user_id, on):
    """The switch in the thread's banner. False when it isn't theirs to
    set. The caller commits."""
    row = _reads_as(entry_id, user_id)
    if row is None:
        return False
    row.no_line = not on
    return True


def _open_between(a_id, b_id):
    """The opening both still read, or None."""
    from backend.utils.circles import is_shared_entry, reader_ids
    rows = ThreadOfTwo.query.filter(db.or_(
        db.and_(ThreadOfTwo.first_user_id == a_id,
                ThreadOfTwo.second_user_id == b_id),
        db.and_(ThreadOfTwo.first_user_id == b_id,
                ThreadOfTwo.second_user_id == a_id))).order_by(
        ThreadOfTwo.id.desc())
    for row in rows:
        node = db.session.get(Node, row.node_id) if row.node_id else None
        if (node is not None and node.deleted_at is None
                and is_shared_entry(node)
                and reader_ids(node.id) == {a_id, b_id}):
            return node
    return None


def opening_text(first, second, first_text, second_text):
    """What stands at the top of the thread: both texts, each under the
    name of the person it was written for, so that neither has to wonder
    what the other was told; one text when both read the same."""
    same = first_text == second_text
    title = (f"# @{first.username} and @{second.username}\n\n"
             "You both said yes to this introduction. Here is what "
             f"{'you both' if same else 'each of you'} read before that. "
             "Under it you can write to each other. No other user can read "
             "any of it, and either of you can leave at any time.\n\n")
    if same:
        return f"{title}{first_text}"
    return (f"{title}"
            f"## What @{first.username} read\n\n{first_text}\n\n"
            f"## What @{second.username} read\n\n{second_text}")


def open_thread_of_two(first, second, first_text, second_text):
    """Open the thread that only *first* and *second* (User) can read, and
    return its entry. *first_text* and *second_text*: what each of them
    read and agreed to; both read both from now on, so the page where they
    say yes has to say that.

    Called again for the same two while both still read it, it returns the
    thread that is open. Raises CannotOpen, before anything is written, for
    one person twice, an account that is deleted, not in Circles, a review
    or a system account, one that has the other hidden, an empty text, or a
    text that quotes an entry (only one of them could read it). The caller
    commits; nobody is told by this function."""
    from backend.utils.circles import (
        CIRCLES, LOORE_READS_THREAD, circles_enabled, muted_ids)
    from backend.utils.quotes import has_ext_quotes, has_quotes
    from backend.utils.system_accounts import SYSTEM_USERNAMES
    from backend.utils.tokens import approximate_token_count
    first_text = (first_text or "").strip()
    second_text = (second_text or "").strip()
    if first is None or second is None or first.id == second.id:
        raise CannotOpen("two different people are needed")
    if not first_text or not second_text:
        raise CannotOpen("a text is empty")
    if any(has_quotes(t) or has_ext_quotes(t)
           for t in (first_text, second_text)):
        raise CannotOpen("a text quotes an entry")
    # Both rows, in one order: two calls at once make one thread. (With
    # key_share, as row_locks.lock_accounts: a full lock would wait for
    # whoever is saving a row for one of the two.)
    people = {u.id: u for u in User.query.filter(
        User.id.in_([first.id, second.id])).order_by(
        User.id).with_for_update(key_share=True).populate_existing()}
    for person, other in ((first, second), (second, first)):
        now = people.get(person.id)
        if (now is None or now.deleted_at is not None
                or now.username in SYSTEM_USERNAMES
                or not circles_enabled(now)):
            raise CannotOpen("an account cannot read shared entries")
        if other.id in muted_ids(person.id):
            raise CannotOpen("one of the two has the other hidden")
    there = _open_between(first.id, second.id)
    if there is not None:
        return there

    text = opening_text(first, second, first_text, second_text)
    entry = Node(
        user_id=introductions_user().id, node_type="user",
        privacy_level=CIRCLES, ai_usage="chat",
        circle_loore_reads=LOORE_READS_THREAD,
        token_count=approximate_token_count(text))
    entry.set_content(text)
    db.session.add(entry)
    db.session.flush()
    entry.audience_root_id = entry.id
    db.session.add_all([
        NodeReader(node_id=entry.id, user_id=first.id),
        NodeReader(node_id=entry.id, user_id=second.id),
        ThreadOfTwo(node_id=entry.id, first_user_id=first.id,
                    second_user_id=second.id)])
    db.session.flush()
    forget_circle_access()
    logger.info("Opened thread of two %s", entry.id)
    return entry


def after_leaving(entry):
    """Somebody left *entry*: when nobody reads the opening any more, it
    is deleted (wiped and purged like any deleted entry). The caller
    commits."""
    from backend.utils.circles import reader_ids
    if is_opening(entry) and not reader_ids(entry.id):
        entry.deleted_at = datetime.utcnow()
        forget_circle_access()


def forget_entry(node_id):
    """The opening *node_id* is purged; that the two have met stays."""
    ThreadOfTwo.query.filter_by(node_id=node_id).update(
        {"node_id": None}, synchronize_session=False)


def met_in_a_thread(user_id):
    """The ids of the people Loore opened a thread of two with for
    *user_id*, whatever has become of it."""
    return {i for pair in db.session.query(
        ThreadOfTwo.first_user_id, ThreadOfTwo.second_user_id).filter(
        naming(user_id)) for i in pair} - {user_id}


def forget_person(user_id):
    """The account *user_id* is purged: the openings made for it are wiped
    now and closed to the other person too, and nothing names the account
    any more. Also one it left before. Returns how many. The caller
    commits."""
    rows = ThreadOfTwo.query.filter(naming(user_id)).all()
    for row in rows:
        node = db.session.get(Node, row.node_id) if row.node_id else None
        if node is not None:
            _wipe(node)
        db.session.delete(row)
    forget_circle_access()
    return len(rows)


def forget_unnamed():
    """The nightly clean-up: openings that no row names any more are wiped
    and closed as by ``forget_person``. An older version of Loore, running
    while this one is taken back, deletes an account without it: the database
    takes the row along, and what Loore wrote about that person would stay
    for the other one to read. Returns how many. The caller commits."""
    openings = Node.query.join(User, User.id == Node.user_id).filter(
        User.username == INTRODUCTIONS_USERNAME,
        Node.audience_root_id == Node.id, Node.deleted_at.is_(None),
        ~db.exists().where(ThreadOfTwo.node_id == Node.id)).all()
    for node in openings:
        _wipe(node)
    if openings:
        forget_circle_access()
    return len(openings)


def _wipe(node):
    """The opening *node* loses its text, and nobody reads it any more."""
    from backend.models import NodeEmbedding
    from backend.tasks.node_cleanup import _wipe_content_and_versions
    from backend.utils.circles import node_rows_filters
    _wipe_content_and_versions(node)
    node.set_privacy_level(PrivacyLevel.PRIVATE.value)
    node.deleted_at = node.deleted_at or datetime.utcnow()
    NodeEmbedding.query.filter_by(node_id=node.id).delete(
        synchronize_session=False)
    for model, cond in node_rows_filters([node.id]):
        model.query.filter(cond).delete(synchronize_session=False)


def naming(user_id):
    """The rows that name *user_id* (a condition)."""
    return db.or_(ThreadOfTwo.first_user_id == user_id,
                  ThreadOfTwo.second_user_id == user_id)
