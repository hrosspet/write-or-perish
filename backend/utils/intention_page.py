"""What the Intentions page shows besides the document, and what its
buttons do (routes/intentions.py; docs/INTRODUCTIONS.md).

A button names its entry by ``Entry.key`` (utils/intention_entries), which
stands for the entry's exact text. Every change locks the current version
(intentions_versions.lock_current) and looks the key up in it. An entry
that is not there, or not as the page showed it, is refused
(``Changed``: another tab, a conversation, a run); a change anywhere else
in the document is kept and does not matter. What is saved is a new
version, the person's own, which no run replaces (utils/
intentions_versions).
"""
from datetime import datetime

from backend.extensions import db
from backend.models import DeletedIntention, UserArtifact
from backend.utils import deleted_intentions
from backend.utils import intention_entries as entries
from backend.utils import intention_publishing as publishing
from backend.utils.encryption import prefetch_deks
from backend.utils.intentions_versions import KIND, lock_current
from backend.utils.share_publish import NotClaimed


class Changed(Exception):
    """The entry is no longer what the page showed."""


class NotEndorsed(Exception):
    """Only an endorsed intention can be published."""


def _entry(version, key, kind=None):
    """The entry *key* of *version*, and of *kind*. Raises Changed."""
    found = entries.find(version.get_content() if version else "", key)
    if found is None or (kind and found.kind != kind):
        raise Changed()
    return found


def _save(user, previous, text, back=None):
    """A new version by the person, as their edit form saves one
    (routes/artifacts.update_artifact). *back*: the deleted intention that
    is in *text* again. The caller commits."""
    version = UserArtifact(
        user_id=user.id, kind=KIND,
        title=previous.title, description=previous.description,
        generated_by="user", tokens_used=0, ai_usage=user.default_ai_usage,
        # An edit keeps what the version it edits was written from (#689),
        # and an entry put back brings what it was written from.
        unlicensed_input=(previous.unlicensed_input
                          or (back.unlicensed_input if back else None)))
    version.set_content(text)
    db.session.add(version)
    return version


def endorse(user, key):
    """"This is mine": the inferred entry *key* moves to Endorsed."""
    version = lock_current(user.id)
    name = entries.normal_name(_entry(version, key, entries.INFERRED).name)
    deleted_intentions.theirs_again(
        _save(user, version, entries.endorse(version.get_content(), key)),
        lambda e: entries.normal_name(e.name) == name)
    db.session.commit()


def delete(user, key):
    """"Delete": the inferred entry *key* goes, and is remembered. Returns
    the remembered row, for an undo."""
    version = lock_current(user.id)
    _entry(version, key, entries.INFERRED)
    text, gone = entries.delete(version.get_content(), key)
    _save(user, version, text)
    row = DeletedIntention(
        user_id=user.id, ai_usage=version.ai_usage,
        unlicensed_input=version.unlicensed_input,
        created_at=datetime.utcnow())
    row.set_entry(gone)
    db.session.add(row)
    db.session.commit()
    return row


def restore(user, deleted_id):
    """Undo a delete. Raises Changed when there is nothing to undo any
    more (undone already, in another tab)."""
    version = lock_current(user.id)
    row = DeletedIntention.query.filter_by(
        id=deleted_id, user_id=user.id).with_for_update().first()
    if row is None:
        db.session.rollback()
        raise Changed()
    if version is None:
        version = UserArtifact(
            kind=KIND, title=UserArtifact.DEFAULT_KINDS[KIND],
            description=UserArtifact.DEFAULT_DESCRIPTIONS[KIND])
        before = ""
    else:
        before = version.get_content() or ""
    text = entries.restore(before, row.get_entry())
    if text != before:
        _save(user, version, text, back=row)
    db.session.delete(row)
    db.session.commit()


def publish(user, key, text):
    """Publish *text* for the endorsed entry *key*, or change what is
    public of it. Returns the answer that refuses the text, or None."""
    version = lock_current(user.id)
    entry = _entry(version, key)
    if entry.kind != entries.ENDORSED:
        db.session.rollback()
        raise NotEndorsed()
    try:
        nodes, refused = publishing.publish(user, version, entry, text)
    except NotClaimed:
        # Published from the Share page at this moment.
        raise Changed() from None
    if refused is not None:
        db.session.rollback()
        return refused
    db.session.commit()
    _drop_public_pages(nodes)
    return None


def keep(user, key, text):
    """"Leave it as it is": what is public of the endorsed entry *key*
    stays, and *text* is what the page showed as that. Raises Changed when
    it is not public any more, or another text is."""
    version = lock_current(user.id)
    entry = _entry(version, key, entries.ENDORSED)
    if not publishing.keep(user, version, entry, text):
        raise Changed()
    db.session.commit()


def take_back(user, share_id):
    """Take a published intention down. False when there is none."""
    node = publishing.take_back(user, share_id)
    if node is None:
        db.session.rollback()
        return False
    db.session.commit()
    _drop_public_pages([node])
    return True


def _drop_public_pages(nodes):
    from backend.utils.public_cache import invalidate_for_node
    for node in nodes:
        invalidate_for_node(node)


def overview(user):
    """(the current version or None, what the page shows besides it):

    * ``entries``: every entry of the document in its order, with its key,
      name and kind; an endorsed one with ``text``, what publishing it
      starts from, and ``published`` (null, or the piece).
    * ``published_apart``: the published pieces of no entry on the list.
    * ``publishing``: null where Loore has no public pages, else
      {"refusal": null | {"code", "text"}, "max_chars"}."""
    version = UserArtifact.latest_for(user.id, KIND)
    found = entries.parse(version.get_content() if version else "")
    on = publishing.switched_on()
    pieces = publishing.pieces(user.id)
    prefetch_deks([p.share.content for p in pieces])   # Piece.edited
    mine, apart = publishing.match(found, pieces)
    out = []
    for e in found:
        item = {"key": e.key, "name": e.name, "kind": e.kind}
        if e.kind == entries.ENDORSED:
            piece = mine.get(e.key)
            item["text"] = e.text
            item["published"] = piece.json(user, e) if piece else None
        out.append(item)
    why = publishing.refusal(user) if on else None
    return version, {
        "entries": out,
        "published_apart": [p.json(user) for p in apart],
        "publishing": {
            "refusal": {"code": why[0], "text": why[1]} if why else None,
            "max_chars": publishing.MAX_TEXT_CHARS} if on else None,
    }
