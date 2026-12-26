"""Publishing one intention from the Intentions page (docs/INTRODUCTIONS.md,
"Published intentions").

What is published is a share like any other (models.ShareDraft with
share_type "intention", utils/share_publish): a piece on the person's
public page, listed on their Share page. Its text is what they approved in
the dialog and nothing else; it never follows the private entry. The share
keeps, encrypted, the entry's name and plain sentences as they were at that
moment, and whether it had notes (``intention_entry``). By them the page
finds the entry again and says whether it has changed since, and what of it
others don't read (``Piece.others_read``).

Entries have no ids and are rewritten by people, conversations and runs.
So a piece belongs to the entry that reads as it did then; else to the only
one with its name; else to the only one with its sentences. One that fits
none is listed apart, and can be taken down there. Nothing is changed by
this matching: it only says what the page shows next to what.
"""
import hashlib
from typing import NamedTuple

from backend.extensions import db
from backend.models import Node, ShareDraft
from backend.utils import intention_entries as entries
from backend.utils.timefmt import iso_utc

SHARE_TYPE = "intention"

# INTRODUCED NUMBER (heuristic, 2026-12-22): an entry is one to three
# sentences; the longest a person writes for others here.
MAX_TEXT_CHARS = 2000

SHARING_OFF = ("Public sharing is off for your account, so nothing of yours "
               "can be published. You can turn it on in Settings.")


def switched_on(config=None):
    """Whether Loore has public pages at all here (SHARE_V1)."""
    from flask import current_app
    config = config if config is not None else current_app.config
    return bool(config.get("SHARE_V1", False))


def refusal(user):
    """(code, sentence) when *user*'s settings forbid public content, else
    None."""
    from backend.utils import review_account
    if review_account.is_test_account(user):
        return review_account.REFUSED_CODE, review_account.sentence("public")
    if not user.public_sharing_enabled:
        return "public_sharing_off", SHARING_OFF
    return None


def _words(text):
    """*text* for comparing: line breaks and spaces don't count. The page
    shows an entry's lines as one paragraph."""
    return " ".join((text or "").split())


class Said(NamedTuple):
    """What a published intention said at one moment (Piece.said)."""
    share_id: int
    text: str
    digest: str


class Piece:
    """A published intention: its share, its public node, and what the
    entry said when the person approved it."""

    def __init__(self, share, node):
        self.share, self.node = share, node
        self.entry = share.get_intention_entry()

    @property
    def sentences(self):
        return self.entry["text"][len(self.entry["name"]):].strip()

    @property
    def text(self):
        """What others read now."""
        return self.node.get_content() or ""

    @property
    def digest(self):
        """Of ``text``: whether it still says what it said."""
        return hashlib.sha256(self.text.encode()).hexdigest()

    @property
    def edited(self):
        """Whether its text was changed on its own page after it was
        published: others read words of a later day, which is not kept."""
        return _words(self.text) != _words(self.share.get_content())

    def said(self):
        return Said(self.share.id, self.text, self.digest)

    def others_read(self, entry):
        """What others read, next to all the person's own page shows of
        *entry*: "all" of it; all but what was "added" since it was
        published; all but its "notes", some of which were there then; or
        "other" words. For a piece that was ``edited`` "added" would have
        no day it counts from."""
        public, now = _words(self.text), _words(entry.text)
        since = not self.entry.get("noted", True) and not self.edited
        if now == public:
            if not entry.has_notes:
                return "all"
            return "added" if since else "notes"
        if (since and _words(self.entry["text"]) == public
                and now.startswith(f"{public} ")):
            return "added"
        return "other"

    def json(self, user, entry=None):
        from backend.utils.slugs import permalink_for
        out = {
            "id": self.share.id,
            "text": self.text,
            # None while the person's public page is off.
            "url": (permalink_for(self.node)
                    if switched_on() and user.public_sharing_enabled
                    else None),
            "published_at": iso_utc(self.share.published_at),
        }
        if entry is not None:
            # Not when it reads now as others read it.
            out["changed"] = _words(entry.text) not in (
                _words(self.entry["text"]), _words(out["text"]))
            out["others_read"] = self.others_read(entry)
            # The day of the words others read, None when it isn't known.
            out["words_of"] = None if self.edited else out["published_at"]
        return out


def _linked(user_id):
    return ShareDraft.query.filter(
        ShareDraft.user_id == user_id,
        ShareDraft.intention_entry.isnot(None))


def published():
    """The query of every published intention others can still read: (share,
    public node). One whose node its author deleted or made private
    elsewhere is not one."""
    return (db.session.query(ShareDraft, Node)
            .join(Node, Node.id == ShareDraft.public_node_id)
            .filter(ShareDraft.intention_entry.isnot(None),
                    ShareDraft.status == "published",
                    Node.privacy_level == "public",
                    Node.deleted_at.is_(None))
            .order_by(ShareDraft.id))


def as_pieces(query):
    from backend.utils.encryption import prefetch_deks
    rows = query.all()
    prefetch_deks([s.intention_entry for s, _ in rows]
                  + [n.content for _, n in rows])
    return [Piece(share, node) for share, node in rows]


def pieces(user_id):
    """What *user_id* published from their Intentions page and others can
    still read, the oldest first."""
    return as_pieces(published().filter(ShareDraft.user_id == user_id))


def match(found, published):
    """({entry key: Piece}, the pieces of no entry). *found*: the list's
    entries (utils/intention_entries.parse)."""
    left = [e for e in found if e.kind == entries.ENDORSED]
    rest, out = list(published), {}

    def take(entry, piece):
        out[entry.key] = piece
        left.remove(entry)
        rest.remove(piece)

    for piece in list(rest):
        same = next((e for e in left if e.text == piece.entry["text"]), None)
        if same is not None:
            take(same, piece)
    for of_entry, of_piece in (
            (lambda e: entries.normal_name(e.name),
             lambda p: entries.normal_name(p.entry["name"])),
            (lambda e: e.sentences, lambda p: p.sentences)):
        for piece in list(rest):
            what = of_piece(piece)
            fits = [e for e in left if of_entry(e) == what]
            if what and len(fits) == 1 and sum(
                    of_piece(p) == what for p in rest) == 1:
                take(fits[0], piece)
    return out, rest


# ── Changes. The caller holds the list's lock and commits. ──────────────

def _said(entry):
    return {"name": entry.name, "text": entry.text,
            "noted": entry.has_notes}


def publish(user, version, entry, text):
    """Make *text* what others read of the endorsed *entry* of *version*.
    What is public of it already is replaced; the very same text only
    learns that the person looked at the entry as it is now. Returns (the
    nodes whose public pages changed, None), or (None, the answer that
    refuses the text)."""
    from backend.utils.privacy import unlicensed_input
    from backend.utils.share_publish import put_out, take_down
    piece = match(entries.parse(version.get_content()),
                  pieces(user.id))[0].get(entry.key)
    touched = []
    if piece is not None:
        share = piece.share
        if piece.text == text:
            share.set_intention_entry(_said(entry))
            return touched, None
        touched.append(piece.node)
        take_down(share)
    else:
        share = _taken_back(user.id, text) or ShareDraft(
            user_id=user.id, status="draft")
    share.share_type = SHARE_TYPE
    share.set_content(text)
    share.set_intention_entry(_said(entry))
    # What the list was written from goes with the text (share_publish
    # puts it on the public node). An edit does not take a mark away.
    share.unlicensed_input = (share.unlicensed_input
                              or unlicensed_input(version))
    db.session.add(share)
    db.session.flush()
    node, refused = put_out(share, user)
    if refused is not None:
        return None, refused
    return touched + [node], None


def keep(user, version, entry, text):
    """The person looked at the *entry* as it is now and leaves what is
    public of it. Nothing is published here: False when *text* is not what
    others read of the entry at this moment."""
    piece = match(entries.parse(version.get_content()),
                  pieces(user.id))[0].get(entry.key)
    if piece is None or piece.text != text:
        return False
    piece.share.set_intention_entry(_said(entry))
    return True


def _taken_back(user_id, text):
    """The share of this very text the person took back before: publishing
    it again brings the same piece back, with its replies."""
    for share in _linked(user_id).filter(
            ShareDraft.status == "revoked").order_by(ShareDraft.id.desc()):
        if share.get_content() == text:
            return share
    return None


def take_back(user, share_id):
    """The node whose public page goes, or None: no such piece."""
    from backend.utils.share_publish import take_down
    share = _linked(user.id).filter(
        ShareDraft.id == share_id, ShareDraft.status == "published"
    ).with_for_update().first()
    if share is None:
        return None
    take_down(share)
    return db.session.get(Node, share.public_node_id)
