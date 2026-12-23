from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.utils.error_privacy import describe_exception
from backend.models import Node, User, UserProfile
from backend.extensions import db
from backend.utils.privacy import (
    AI_ALLOWED, cap_ai_usage, validate_ai_usage,
)
from backend.utils import archive_limits, docx_import, pdf_import
from backend.utils import run_locks
from backend.utils.pdf_extract_worker import MAX_CHAPTERS as MAX_PDF_CHAPTERS
from backend.utils.request_size import (
    IMPORT_CONFIRM_MAX_BODY_BYTES, UPLOAD_MAX_BODY_BYTES, body_limit,
)
from datetime import datetime, timedelta
import hashlib
import os
import re
import hmac
import sys
import zipfile
import zlib
import io
import tempfile
import json
import uuid

import_bp = Blueprint("import_bp", __name__)

DOCX_UNEXPECTED_ERROR = (
    "Something went wrong while reading this file. You can try again, or "
    "save the document again as .docx and upload that copy.")

# ── Limits on one notes zip (heuristics, listed in the PR) ────────────────
# Text of the .md files in one upload, unpacked: what analyze holds and
# sends back, and the confirm posts again and parses (each several times
# its size in memory on the server). A large vault of 10,000 notes
# of 3 KB is 30 MB, a daily journal kept for ten years about 10 MB: 64 MB
# leaves a 40 MB vault clear room. The confirm's body limit
# (IMPORT_CONFIRM_MAX_BODY_BYTES, 96 MB) takes this text with its JSON
# escaping, the Word text and the files' names and dates.
MAX_NOTES_TEXT_BYTES = 64 * 1024 * 1024
# Everything unpacked from one upload's members (.md text and the .docx
# files copied out to be read). The upload is at most 200 MB, and a .docx
# is already compressed, so a zip of Word documents unpacks to little
# more than its own size; 512 MB is over twice that.
MAX_UNPACKED_BYTES_PER_UPLOAD = 512 * 1024 * 1024
MSG_TOO_MANY_ENTRIES = (
    "This zip has more than {limit:,} files and folders, more than Loore "
    "reads at once. Split it into smaller zips and import them one after "
    "the other.")
MSG_DIRECTORY_TOO_LARGE = (
    "The list of files in this zip is larger than Loore reads ({limit} MB): "
    "its file names are very long. Split it into smaller zips and import "
    "them one after the other.")
MSG_TOO_MUCH_NOTES_TEXT = (
    "The notes in this zip hold more text than Loore imports at once "
    "({limit} MB). Split them into smaller zips and import them one after "
    "the other.")
MSG_TOO_MUCH_UNPACKED = (
    "This zip unpacks to more than Loore imports at once ({limit} MB). "
    "Split it into smaller zips and import them one after the other.")
MSG_UNSUPPORTED_COMPRESSION = (
    "this file is compressed in a way Loore can't read; zip it again with "
    "your system's standard zip tool")


class _UploadOverLimit(Exception):
    """The whole upload is past a limit; the message is shown as is."""


# One notes analyze of an account runs at a time (each holds up to
# MAX_NOTES_TEXT_BYTES of text): a run lock in Redis, refreshed before
# every file it reads; a request that stopped (its worker was restarted)
# frees the account NOTES_ANALYZE_LOCK_TTL after its last file. A file is
# read, or a Word document converted, in well under that.
NOTES_ANALYZE_LOCK_KEY = "loore:notes_analyze:{user_id}"
NOTES_ANALYZE_LOCK_TTL = 2 * 60


# ── The notes import's confirm (heuristics, listed in the PR) ─────────────
# Files one notes import takes (analyze lists at most this many, confirm
# imports at most this many). A large vault has a few thousand notes;
# each takes about 80 ms to store, so 20,000 is about half an hour.
MAX_IMPORT_FILES = 20_000
MSG_TOO_MANY_FILES = (
    "This import has more files than Loore imports at once ({limit:,}). "
    "Split them into smaller zips and import them one after the other.")
# One notes import (confirm) of an account runs at a time. Its key is
# refreshed before every file; a run that stops refreshing it (its worker
# was stopped) frees the account after this long.
FILE_IMPORT_LOCK_KEY = "loore:file_import:{user_id}"
FILE_IMPORT_LOCK_TTL = 10 * 60

# Analyzed formats that were saved as one entry per chapter until
# 2026-12-15 (_chapter_parts); since then every file is one entry
# (_file_parts). A re-import still recognises the old chapters.
CHAPTER_FORMATS = ("docx", "pdf")
# Each chapter of a document imported before then was dated this long
# after the one before it, which kept the chain in order.
CHAPTER_STEP = timedelta(seconds=1)
# The confirm step's answer to "Whose writing is this?" for a PDF.
WHOSE_WRITING = ("mine", "someone_else")

# Node.provenance values — HOW an imported node reached Loore (the column
# comment in models.py says what each one vouches for). `origin` names the
# platform; this names the path, which is what decides whether the text
# is known to be public (#295).
PROVENANCE_ARCHIVE_UPLOAD = "archive_upload"  # the user's own export
PROVENANCE_PREFILL_CA = "prefill_ca"          # Loore fetched, Community Archive
PROVENANCE_PREFILL_X = "prefill_x"            # Loore fetched, X API
# The person asked Loore to fetch their own tweets from the Community
# Archive, by the X account they proved is theirs (A.184, utils/own_tweets).
PROVENANCE_IMPORT_CA = "import_ca"
PROVENANCES = (PROVENANCE_ARCHIVE_UPLOAD, PROVENANCE_PREFILL_CA,
               PROVENANCE_PREFILL_X, PROVENANCE_IMPORT_CA)
# The imports a person starts with their own tweets: their own archive
# upload, and their own tweets fetched from the Community Archive. Each
# takes over a pre-fill's copy of a tweet it also holds (#662,
# _claim_prefilled_tweets): the person's own input wins over the pre-fill.
OWN_TWEET_IMPORT_PROVENANCES = (PROVENANCE_ARCHIVE_UPLOAD,
                                PROVENANCE_IMPORT_CA)


def approximate_token_count(text):
    """
    Approximate token count for a text string.
    Uses a simple heuristic: ~4 characters per token.
    """
    return len(text) // 4


def _generic_source_key(author, timestamp, content):
    """Stable fallback dedup key when no source-native id is available.

    NUL separators prevent boundary ambiguity between the fields.
    """
    raw = f"{author}\x00{timestamp}\x00{content}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_source_key_index(user_id):
    """
    Map source_key -> node id for this user's previously imported nodes,
    plus the set of keys whose node is currently soft-deleted.

    Loaded once per confirm request so dedup checks are dict lookups
    instead of one query per message. The node ids let partially-skipped
    threads chain new messages onto the existing copy of the previous
    message rather than orphaning them as new roots.

    Scoping is on ``human_owner_id`` (the importing human), NOT ``user_id``:
    imported assistant/LLM messages are stored under a synthetic LLM user
    (e.g. ``chatgpt`` / ``claude-web``) via ``user_id`` while the real
    importer is recorded in ``human_owner_id``. Scoping on the human owner
    therefore dedups both human and assistant turns per importing user, so
    two different users importing the same archive each keep their own copy.

    Returns:
        (key_index, deleted_keys) where key_index maps source_key ->
        node id and deleted_keys contains the keys of soft-deleted nodes.
    """
    rows = db.session.query(
        Node.source_key, Node.id, Node.deleted_at
    ).filter(
        Node.human_owner_id == user_id,
        Node.source_key.isnot(None),
    )
    key_index = {}
    deleted_keys = set()
    for source_key, node_id, deleted_at in rows:
        key_index[source_key] = node_id
        if deleted_at is not None:
            deleted_keys.add(source_key)
    return key_index, deleted_keys


def _claude_msg_key(msg):
    """Dedup key for one Claude confirm-payload message.

    Prefers the export's per-message uuid (rename-proof, bounded
    length); falls back to a content hash when it is missing.
    """
    msg_uuid = msg.get('uuid')
    if msg_uuid:
        return f"claude:{msg_uuid}"
    return _generic_source_key(
        msg.get('sender', 'human'), msg.get('created_at', ''),
        msg.get('text', ''),
    )


def _chatgpt_msg_key(msg):
    """Dedup key for one ChatGPT confirm-payload message.

    The mapping id alone identifies the message globally (rename-proof,
    bounded length); falls back to a content hash when it is missing.
    """
    mapping_id = msg.get('mapping_id')
    if mapping_id:
        return f"chatgpt:{mapping_id}"
    return _generic_source_key(
        msg.get('role', 'user'), msg.get('created_at', ''),
        msg.get('text', ''),
    )


def _add_imported_message_nodes(user_id, human_owner_id, parent_id,
                                node_type, llm_model, node_content,
                                privacy_level, ai_usage, source_key,
                                msg_created_at, origin,
                                provenance=PROVENANCE_ARCHIVE_UPLOAD,
                                dek=None, split_item=None):
    """Create the node(s) for one imported message, splitting content
    above NODE_CHAR_CAP into a serial parent→child chain.

    source_key lands on the chain TIP (last part): both the dedup index
    and the next message's parent resolve via source_key, so keeping it
    on the tip means re-imports skip the whole message and follow-ups
    chain after the full content — identical to a fresh import.

    *split_item*: the token every entry of a multi-entry item shares
    (Node.split_item; a document's chapters pass theirs). A message that
    splits here and has none gets a new one.

    Every caller today reads an export the user uploaded, hence the
    default provenance; a future Loore-fetched path must say what it is.

    *dek*: the import's shared data key (see Node.set_content), or None
    for one KMS call per node.

    Returns (tip_node, nodes_created_count).
    """
    if provenance not in PROVENANCES:
        raise ValueError(f"Unknown provenance {provenance!r}")
    # Content fetched through the X API is never at Train (#689).
    ai_usage = cap_ai_usage(ai_usage, provenance)
    from backend.utils.node_split import PART_STEP, split_text_at_cap
    segments = split_text_at_cap(node_content)
    if split_item is None and len(segments) > 1:
        split_item = uuid.uuid4().hex
    # Parts are PART_STEP apart, also for a message without a usable
    # timestamp: that is how split_chain_tip finds the last part.
    base = msg_created_at or datetime.utcnow()
    tip = None
    for j, seg in enumerate(segments):
        n = Node(
            user_id=user_id,
            human_owner_id=human_owner_id,
            parent_id=parent_id if tip is None else tip.id,
            node_type=node_type,
            llm_model=llm_model,
            token_count=approximate_token_count(seg),
            privacy_level=privacy_level,
            ai_usage=ai_usage,
            source_key=source_key if j == len(segments) - 1 else None,
            origin=origin,
            provenance=provenance,
            split_item=split_item,
        )
        # Never pass content= to Node(): that writes the raw column and
        # bypasses KMS envelope encryption (#256). set_content() is the
        # only sanctioned way to store text.
        n.set_content(seg, dek=dek)
        n.created_at = base + PART_STEP * j
        db.session.add(n)
        db.session.flush()
        tip = n
    return tip, len(segments)


def _deleted_match_response(keys, deleted_keys, on_deleted):
    """409 response when the import collides with soft-deleted nodes and
    the client hasn't said what to do about them.

    The frontend surfaces this as a restore-or-skip dialog and retries
    the confirm with ``on_deleted`` set: ``"skip"`` leaves the deleted
    nodes alone (they stay deleted and are not re-imported), ``"restore"``
    un-deletes them in place. Returns None when no dialog is needed.
    """
    if on_deleted in ('restore', 'skip'):
        return None
    matches = sum(1 for k in keys if k in deleted_keys)
    if not matches:
        return None
    return jsonify({
        "error": "deleted_content_matches",
        "deleted_matches": matches,
    }), 409


def _restore_node(node_id, content, privacy_level, ai_usage,
                  token_count=None, *, provenance, dek=None):
    """Un-delete a soft-deleted imported node in place.

    Refills content from the archive — this also recovers tombstones
    whose content was already wiped by the cleanup task — and keeps the
    node id, so existing child links stay intact. Privacy/AI-usage are
    set to this import's choices, like any other (re)imported node, and
    so is the provenance: the restored text is this import's copy (a
    re-upload after a CA pre-fill drops the public vouch, which errs on
    the private side; the reverse regains it). Required, as on
    create_twitter_nodes, so no importer can bring back a row nobody
    can classify. A copy fetched through the X API comes back at Chat at
    most (#689); the user's own upload restores an X API copy as theirs.
    """
    if provenance not in PROVENANCES:
        raise ValueError(f"Unknown provenance {provenance!r}")
    node = Node.query.get(node_id)
    # before set_content: decides encryption
    node.set_privacy_level(privacy_level, dek=dek)
    node.set_content(content, dek=dek)
    node.token_count = (
        token_count if token_count is not None
        else approximate_token_count(content)
    )
    node.ai_usage = cap_ai_usage(ai_usage, provenance)
    node.provenance = provenance
    node.deleted_at = None
    return node


class _ProfileChanges:
    """What an import changed in the writing the profile reads (#625).
    Peter, 2026-11-11: "only what's changed by the import should count
    towards the decision whether / how much of the profile should be
    rebuilt". That is: the entries it created or restored that AI may
    read, and the entries already in Loore whose AI usage it moved into
    what AI may read (None to Chat) or out of it (Chat to None). A
    privacy change, or one between Chat and Train, leaves the profile's
    input as it was, and an entry skipped as it is changes nothing.

    ``earliest`` is the oldest date among the changed entries (an entry
    without a date of its own is dated at the import, newer than any
    profile): the profile hand-off rebuilds from there on. ``added``
    counts entries that entered the profile's input, ``removed`` those
    that left it, ``tokens`` their units (for the log)."""

    def __init__(self, ai_usage):
        self.readable = ai_usage in AI_ALLOWED
        self.earliest = None
        self.tokens = 0
        self.added = 0
        self.removed = 0

    def _note(self, when, tokens):
        self.tokens += tokens or 0
        if when is not None and (self.earliest is None
                                 or when < self.earliest):
            self.earliest = when

    def entry_added(self, when, tokens):
        """An entry this import created or restored, with its AI usage."""
        if self.readable:
            self._note(when, tokens)
            self.added += 1

    def setting_changed(self, node):
        """Before ``node``, already in Loore, takes this import's AI
        usage: counted when that moves it into or out of what AI may
        read."""
        if (node.ai_usage in AI_ALLOWED) == self.readable:
            return
        self._note(node.created_at, node.token_count)
        if self.readable:
            self.added += 1
        else:
            self.removed += 1

    @classmethod
    def from_state(cls, state, ai_usage):
        """The changes a background conversation import recorded in its
        saved state. A state saved before #625 has the import's oldest
        message and its counts instead: read conservatively, as changes
        dated from that message."""
        changes = cls(ai_usage)
        if "profile_added" not in state:
            raw = state.get("earliest_ts")
            changes.earliest = datetime.fromisoformat(raw) if raw else None
            changes.tokens = state.get("imported_tokens", 0)
            n = (state.get("created", 0) + state.get("restored", 0)
                 + state.get("updated", 0))
            if changes.readable:
                changes.added = n
            else:
                changes.removed = state.get("updated", 0)
            return changes
        raw = state.get("profile_changed_from")
        changes.earliest = datetime.fromisoformat(raw) if raw else None
        changes.tokens = state.get("profile_changed_tokens", 0)
        changes.added = state.get("profile_added", 0)
        changes.removed = state.get("profile_removed", 0)
        return changes

    def to_state(self, state):
        state.update({
            "profile_changed_from": (self.earliest.isoformat()
                                     if self.earliest else None),
            "profile_changed_tokens": self.tokens,
            "profile_added": self.added,
            "profile_removed": self.removed,
        })


IMPORT_PRIVATE_ONLY = ("Imported entries are private. You can share or "
                       "publish the ones you choose afterwards.")


def _import_privacy(data):
    """(privacy_level, error_response) for an import request. Imports are
    always private (#677, Peter 2026-11-13): an entry is shared or
    published afterwards, one at a time, where every check runs. The field
    may be absent or "private" (older app builds send it); any other value
    (Public, Circles, unknown) is refused with a 400 before anything is
    written."""
    level = data.get('privacy_level', 'private')
    if level != 'private':
        return None, (jsonify({"error": IMPORT_PRIVATE_ONLY}), 400)
    return level, None


def _require_importable_privacy(privacy_level):
    """Backstop under the routes' 400: the functions that create the
    entries stop before writing anything for a level other than private."""
    if privacy_level != 'private':
        raise ValueError(IMPORT_PRIVATE_ONLY)


def _queued_privacy(options):
    """(privacy_level, note) for an import task. A job queued by code from
    before imports were always private may carry Public or Circles; it is
    imported as private and its result says so, so a queued job (and the
    upload behind it) is not lost. New requests never get this far: the
    routes answer them with a 400."""
    if options.get("privacy_level", "private") == "private":
        return "private", None
    return "private", IMPORT_PRIVATE_ONLY


def _requested_ai_usage(data):
    """The AI usage an import applies: the value the request names, else
    the account's AI usage setting, the default every new entry gets
    (#593). The import dialogs send the value they show, which starts at
    the account's setting; a request without one gets the same."""
    return data.get('ai_usage') or current_user.default_ai_usage or 'none'


def _invalid_settings(ai_usage):
    """A 400 response when an import request names an AI usage Loore does
    not know; else None. A re-import applies it to entries already in
    Loore, so it is not stored unchecked."""
    if not (isinstance(ai_usage, str) and validate_ai_usage(ai_usage)):
        return jsonify({"error": "Invalid ai_usage"}), 400
    return None


def _item_shape(parts):
    """The entries one imported item was saved as, worked out from its
    text: for each entry, its date's offset from the item's first entry
    and its token_count, as _import_file_nodes and
    _add_imported_message_nodes write them. A message or a file is one
    part; a Word or PDF document imported before 2026-12-15 one per
    chapter (_chapter_parts). Reads no stored content: the text is the
    one this import brought."""
    from backend.utils.node_split import PART_STEP, split_text_at_cap
    shape = []
    for k, part in enumerate(parts):
        for j, seg in enumerate(split_text_at_cap(part)):
            shape.append((CHAPTER_STEP * k + PART_STEP * j,
                          approximate_token_count(seg)))
    return shape


def _split_item_nodes(tip_ids, shapes=None):
    """Map every node of the imported items keyed on ``tip_ids`` to its
    item's tip (#638), taking only nodes certainly part of the item.
    Returns (item_of, partial): ``partial`` holds the tips of items whose
    entries before the keyed one could not be proven, so only the keyed
    one is taken.

    An entry or message above the per-entry cap is saved as a chain of
    parts (and a Word or PDF document imported before 2026-12-15 as one
    entry per chapter); the
    dedup key sits on the last entry only. Every entry of such an item
    holds the same split_item token, so the item is exactly the entries
    of the tip's owner with the tip's token.

    An item imported before the token existed is compared with a shape:
    the entries the re-imported text is saved as (_item_shape).
    ``shapes[tip id]`` lists the shapes the text may have been saved in,
    today's first (a Word or PDF document: one entry today, one per
    chapter before 2026-12-15); the first whose last entry has the keyed
    entry's token_count is the one compared, else the last (the oldest).
    Walking up from the keyed entry, every entry of that shape must be
    found: a parent that is alive, has no key and no token, the same
    author, owner, type and origin, is dated exactly the shape's step
    earlier, and has the shape's token_count (unless the user edited its
    text). If any step fails, no entry before the keyed one is taken. A
    tip without a shape, or whose shape is one entry, is taken alone.
    Reads no content."""
    from backend.models import NodeVersion
    cols = (Node.id, Node.parent_id, Node.source_key, Node.split_item,
            Node.user_id, Node.human_owner_id, Node.node_type, Node.origin,
            Node.created_at, Node.deleted_at, Node.token_count)
    layouts = shapes or {}
    shapes = {}

    def rows(column, values):
        values = list(values)
        found = {}
        for start in range(0, len(values), 1000):
            for r in db.session.query(*cols).filter(
                    column.in_(values[start:start + 1000])):
                found[r.id] = r
        return found

    def edited(ids):
        ids = list(ids)
        found = set()
        for start in range(0, len(ids), 1000):
            found.update(i for (i,) in db.session.query(
                NodeVersion.node_id).filter(
                    NodeVersion.node_id.in_(ids[start:start + 1000])))
        return found

    def proven_part(parent, cur, tip, i, was_edited):
        """``parent`` is entry i - 1 of the tip's shape, ``cur`` entry i."""
        shape = shapes[tip.id]
        return not (
            parent.deleted_at is not None or parent.source_key is not None
            or parent.split_item is not None
            or parent.created_at is None or cur.created_at is None
            or (parent.user_id, parent.human_owner_id, parent.node_type,
                parent.origin) != (tip.user_id, tip.human_owner_id,
                                   tip.node_type, tip.origin)
            or cur.created_at - parent.created_at
            != shape[i][0] - shape[i - 1][0]
            or (parent.token_count != shape[i - 1][1] and not was_edited))

    tips = rows(Node.id, {i for i in tip_ids if i is not None})
    for tip in tips.values():
        candidates = layouts.get(tip.id) or []
        if candidates:
            shapes[tip.id] = next(
                (s for s in candidates if s[-1][1] == tip.token_count),
                candidates[-1])
    item_of = {i: i for i in tips}
    by_token = {t.split_item: t for t in tips.values() if t.split_item}
    for r in rows(Node.split_item, by_token).values():
        tip = by_token[r.split_item]
        if r.human_owner_id == tip.human_owner_id:
            item_of.setdefault(r.id, tip.id)

    partial = set()
    # (tip, entry reached, its index in the shape, entries found so far)
    walking = [(t, t, len(shapes[t.id]) - 1, []) for t in tips.values()
               if not t.split_item and len(shapes.get(t.id) or ()) > 1]
    while walking:
        parents = rows(Node.id, {cur.parent_id for _, cur, _i, _f in walking
                                 if cur.parent_id is not None})
        was_edited = edited(parents)
        step = []
        for tip, cur, i, found in walking:
            parent = parents.get(cur.parent_id)
            if (parent is None or parent.id in item_of
                    or not proven_part(parent, cur, tip, i,
                                       parent.id in was_edited)):
                partial.add(tip.id)
            elif i == 1:
                for node_id in found + [parent.id]:
                    item_of[node_id] = tip.id
            else:
                step.append((tip, parent, i - 1, found + [parent.id]))
        walking = step
    return item_of, partial


def _x_api_skipped(node_ids, ai_usage):
    """How many of the already-imported entries *node_ids* an import at
    *ai_usage* left off Train because Loore fetched them through the X API
    (#689): 0 unless the import asked for Train. Counted after the import
    applied its settings, as the entries then are."""
    from backend.utils.privacy import X_API_PROVENANCES
    if ai_usage != "train":
        return 0
    ids = [i for i in node_ids if i is not None]
    return sum(
        Node.query.filter(Node.id.in_(ids[start:start + 1000]),
                          Node.provenance.in_(X_API_PROVENANCES)).count()
        for start in range(0, len(ids), 1000))


def _apply_settings_to_skipped(node_ids, ai_usage, changes=None,
                               shapes=None, partial=None):
    """Apply this import's AI usage to already-imported items.

    Re-importing an archive is also how users change their mind about the
    AI usage, so the entries a re-import matches adopt the value chosen
    for this import instead of being a pure no-op. ``node_ids`` are the
    matched (keyed) nodes; every alive entry of their items
    (_split_item_nodes, with ``shapes``) takes it, all chapters of a
    document and all parts of a long message (#638), also when the keyed
    node itself was deleted. Privacy is never touched (#677): imports are
    always private, so an entry the user shared or published by hand
    after importing is not changed by a re-import.
    Returns the number of items in which an entry actually changed;
    callers report it as ``updated`` and keep it disjoint from
    ``skipped``. Provenance is NOT touched: how a node first arrived is
    a fact, not a setting.

    An import at Train leaves the entries fetched through the X API at
    Chat at most (#689), also one stored at Train before that rule
    (``_x_api_skipped`` counts them for the result).

    ``changes`` (a _ProfileChanges) records the nodes whose new AI usage
    moves them into or out of what the profile reads (#625). ``partial``
    (a set) gets the items only partly updated.
    """
    from sqlalchemy import or_
    from backend.utils.privacy import X_API_PROVENANCES
    item_of, unproven = _split_item_nodes(node_ids, shapes)
    if partial is not None:
        partial.update(unproven)
    ids = list(item_of)
    updated_items = set()
    differs = [Node.ai_usage != ai_usage]
    if ai_usage == "train":
        differs.append(Node.provenance.in_(X_API_PROVENANCES))
    # Chunked so a huge archive doesn't produce an unbounded IN clause.
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        for node in Node.query.filter(
            Node.id.in_(chunk),
            Node.deleted_at.is_(None),
            or_(*differs),
        ).all():
            target = cap_ai_usage(ai_usage, node.provenance)
            if node.ai_usage == target:
                continue
            if changes is not None:
                changes.setting_changed(node)
            node.ai_usage = target
            updated_items.add(item_of[node.id])
        db.session.flush()
    return len(updated_items)


class _Matched:
    """The keyed entries an import matched, and applying its settings to
    their items (#638). ``skip`` and ``restore`` take a keyed node's id
    and, for a file or message, the parts of the re-imported text, from
    which an item imported before split_item existed is checked
    (_item_shape); ``older_parts``: the parts the same text was saved as
    by an older import (a document's chapters, _chapter_parts). ``apply``
    runs before the commit and returns ``updated``; ``partial`` keeps the
    items only partly updated."""

    def __init__(self):
        self.skipped = []
        self.restored = []
        self.shapes = {}
        self.partial = set()

    def _shape(self, node_id, parts, older_parts=None):
        if node_id is None or parts is None:
            return
        layouts = [_item_shape(parts)]
        if older_parts is not None:
            older = _item_shape(older_parts)
            if older != layouts[0]:
                layouts.append(older)
        if any(len(shape) > 1 for shape in layouts):
            self.shapes[node_id] = layouts

    def skip(self, node_id, parts=None, older_parts=None):
        self.skipped.append(node_id)
        self._shape(node_id, parts, older_parts)

    def restore(self, node_id, parts=None, older_parts=None):
        self.restored.append(node_id)
        self._shape(node_id, parts, older_parts)

    def apply(self, ai_usage, changes=None):
        kw = dict(changes=changes, shapes=self.shapes, partial=self.partial)
        updated = _apply_settings_to_skipped(self.skipped, ai_usage, **kw)
        # A restored item's other entries take the AI usage too; it is
        # counted as restored, not updated.
        _apply_settings_to_skipped(self.restored, ai_usage, **kw)
        self.skipped, self.restored, self.shapes = [], [], {}
        return updated

    def any(self):
        return bool(self.skipped or self.restored)


def _claim_prefilled_tweets(user_id, uploaded, changes,
                            provenance=PROVENANCE_ARCHIVE_UPLOAD):
    """The person's own archive upload holds tweets a pre-fill already
    brought in (#662): skipped as duplicates, they become the upload's
    (provenance archive_upload), since the person gave them to Loore
    themselves; the user's own input wins over the pre-fill's. The same
    holds for the person's own import from the Community Archive (A.184,
    *provenance* import_ca): they asked for their tweets as their writing,
    and its copy is the archive's text of a tweet of the X account they
    proved is theirs. After a
    no to the tweet seed this is what brings them back into what AI reads
    (utils/privacy.withheld_prefill_clauses), so each such tweet counts
    as an entry this import added when the import lets AI read it, and
    takes the import's settings without being counted again. On any other
    account nothing that is read changes: an upload needs a signed-in
    account, which is never public-only (utils/profile_providers).

    *uploaded*: ``{node_id: (text, token_count)}``, the upload's own copy
    of each skipped tweet. A claimed tweet takes that text, so what Loore
    keeps under the upload's provenance is the person's own words (#689:
    a pre-fill's copy may be the X API's, which never trains, and a tweet
    id alone proves nothing — ids are public). A tweet the person edited
    in Loore (an edit writes a NodeVersion) is not claimed: their edit
    wins, and it stays the pre-fill's.

    Returns the ids that were left out before (empty without a no)."""
    from backend.models import NodeVersion
    from backend.utils.encryption import new_dek
    from backend.utils.privacy import (
        PREFILL_PROVENANCES, withheld_prefill_clauses)
    if provenance not in OWN_TWEET_IMPORT_PROVENANCES:
        raise ValueError(f"Not an own import: {provenance!r}")
    withheld = bool(withheld_prefill_clauses(user_id))
    ids = [i for i in uploaded if i is not None]
    was_withheld = set()
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        edited = {node_id for (node_id,) in db.session.query(
            NodeVersion.node_id).filter(NodeVersion.node_id.in_(chunk))}
        dek = None
        for node in Node.query.filter(
                Node.id.in_(chunk),
                Node.provenance.in_(PREFILL_PROVENANCES)).all():
            if node.id in edited:
                continue
            text, token_count = uploaded[node.id]
            if node.privacy_level != "public" and dek is None:
                dek = new_dek()  # one KMS call per chunk; None when off
            node.set_content(text, dek=dek)
            node.token_count = (token_count if token_count is not None
                                else approximate_token_count(text))
            node.provenance = provenance
            if withheld:
                was_withheld.add(node.id)
                changes.entry_added(node.created_at, node.token_count)
        db.session.flush()
    return was_withheld


def _take_over_prefill_copies(user_id, archive_texts, ai_usage, changes):
    """The person's own Community Archive import (A.184) takes over the
    account's pre-fill copies of its tweets, all of them, not only those
    on the pages it read (the read stops where the account already holds
    everything older; Peter's coordinator, 2026-12-11, under the rule that
    the person's own input wins over the pre-fill's, #662).

    Which: own_tweets.taken_over of own_tweets.prefill_copies: alive,
    never edited (an edit wins, and the tweet stays the pre-fill's), and
    either read by this import (*archive_texts*: {source_key: (text,
    token_count)}, its own copy, which replaces the stored text) or from
    the Community Archive pre-fill, whose text is the archive's already.
    An X API copy it did not read keeps its pre-fill: its text is X's
    API's, which never trains (#689).

    Each becomes this import's (provenance import_ca) and takes its AI
    usage. That provenance says nothing about replies: a copy taken over
    without being read may come from a pre-fill made without them, so the
    next fetch's read does not count on it (own_tweets.read_own_tweets
    stops only at a held page with a held reply). After a no to the tweet seed it was left out of what AI reads
    (utils/privacy.withheld_prefill_clauses), so it counts as an entry
    this import added when the import lets AI read it; otherwise it counts
    only when its AI usage moves into or out of what AI reads (#625).

    Returns {node_id: whether its AI usage changed}."""
    from backend.utils.encryption import new_dek
    from backend.utils.own_tweets import prefill_copies, taken_over
    from backend.utils.privacy import (
        PREFILL_PROVENANCES, withheld_prefill_clauses)
    copies = prefill_copies(user_id)
    keys = taken_over(copies, set(archive_texts))
    key_of = {copies[key][0]: key for key in keys}
    withheld = bool(withheld_prefill_clauses(user_id))
    ids = sorted(key_of)
    result = {}
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        dek = None
        for node in Node.query.filter(
                Node.id.in_(chunk), Node.deleted_at.is_(None),
                Node.provenance.in_(PREFILL_PROVENANCES)).all():
            key = key_of[node.id]
            if key in archive_texts:
                text, token_count = archive_texts[key]
                if node.privacy_level != "public" and dek is None:
                    dek = new_dek()  # one KMS call per chunk; None when off
                node.set_content(text, dek=dek)
                node.token_count = token_count
            node.provenance = PROVENANCE_IMPORT_CA
            changed = node.ai_usage != ai_usage
            if withheld:
                changes.entry_added(node.created_at, node.token_count)
            elif changed:
                changes.setting_changed(node)
            node.ai_usage = ai_usage
            result[node.id] = changed
        db.session.flush()
    return result


def _release_deleted_docx_key(file_data, source_key, key_index,
                              deleted_keys, on_deleted):
    """Re-importing a deleted Word document or PDF with "restore" is a new
    import: the dedup key sits on the last node of its chain (its parts
    above the per-entry cap, or its chapters when it was imported before
    2026-12-15), so refilling that node would bring back only the last
    part or chapter. The
    deleted tip gives up the key and the document is imported again in
    full. Returns the old tip's id when its split_item token names the
    old copy's chapters (still alive ones take this import's settings,
    #638), else None: without the token they are not looked for, since
    nothing walks up from a tip whose key was given up."""
    if (file_data.get('source_format') in CHAPTER_FORMATS
            and on_deleted == 'restore' and source_key in deleted_keys):
        old = Node.query.get(key_index.pop(source_key))
        deleted_keys.discard(source_key)
        if old is not None:
            old.source_key = None
            db.session.flush()
            if old.split_item:
                return old.id
    return None


def _errors_summary(errors, max_names=3):
    """The skipped files of a zip as one clause per distinct message, so a
    zip of thirty PDFs says "upload each PDF on its own" once, not thirty
    times: "a.pdf, b.pdf, c.pdf and 27 more: PDFs inside a zip ..."."""
    by_message = {}
    for e in errors:
        by_message.setdefault(e['error'], []).append(e['name'])
    parts = []
    for message, names in by_message.items():
        shown = ", ".join(names[:max_names])
        if len(names) > max_names:
            shown += f" and {len(names) - max_names} more"
        parts.append(f"{shown}: {message}")
    return " ".join(parts)


def _docx_file_entry(filename, content, modified):
    """Analyze-step entry for a converted Word document. source_format
    names the entry's origin and lets a re-import recognise one saved as
    chapters before 2026-12-15 (_chapter_parts)."""
    return {
        "name": filename,
        "filename_without_ext": filename.rsplit('.', 1)[0],
        "content": content,
        "size": len(content.encode('utf-8')),
        "modified_at": modified.isoformat(),
        "token_count": approximate_token_count(content),
        "source_format": "docx",
    }


def _pdf_file_entry(filename, pdf):
    """Analyze-step entry for an extracted PDF. Own entries are dated by
    the PDF's modification date, else its creation date, else now; a
    Reference keeps the creation date (when the document was written),
    else the modification date. `reference` is what the confirm step
    saves when the user says it is someone else's writing."""
    from backend.utils import document_reference
    from backend.utils.node_split import NODE_CHAR_CAP
    content = pdf["markdown"]
    stem = filename.rsplit('.', 1)[0]
    own_date = pdf["modified"] or pdf["created"] or datetime.utcnow()
    doc_date = pdf["created"] or pdf["modified"]
    ref_title = pdf_import.reference_title(pdf["title"], stem)
    # The same room the save leaves for the text under title and author
    room = document_reference.body_room(ref_title, pdf["author"],
                                        NODE_CHAR_CAP)
    return {
        "name": filename,
        "filename_without_ext": stem,
        "content": content,
        "size": len(content.encode('utf-8')),
        "modified_at": own_date.isoformat(),
        "token_count": approximate_token_count(content),
        "source_format": "pdf",
        "pages": pdf["pages"],
        "chapters": pdf["chapters"],
        "reference": {
            "title": ref_title,
            "author": pdf["author"],
            "date": doc_date.isoformat() if doc_date else None,
            # A Reference holds one entry's worth of text, as a clip does
            "truncated": len(content.strip()) > room,
            "char_cap": room,
        },
    }


# ── A zip entry's time ─────────────────────────────────────────────────
# A zip entry's own time (ZipInfo.date_time) is the wall time of the
# machine that made the zip, with no zone; read as UTC it put a note made
# in Prague an hour late (the Beta walk, 2026-12-12). Two readings are
# clear: the extended timestamp field many zips carry (Info-ZIP's "UT",
# written by macOS and Info-ZIP's zip) holds the modification time in UTC;
# without it the wall time is read in the person's zone (the request's
# X-Timezone, which the web and the iPhone send on every request, else the
# account's stored zone). With neither, it is read as UTC, as before.
_EXTENDED_TIMESTAMP_ID = 0x5455


def _extended_mtime(extra):
    """The modification time (naive UTC) an entry's extended timestamp
    field holds, or None."""
    import struct
    pos = 0
    while pos + 4 <= len(extra or b""):
        header_id, size = struct.unpack_from("<HH", extra, pos)
        data = extra[pos + 4:pos + 4 + size]
        pos += 4 + size
        if header_id != _EXTENDED_TIMESTAMP_ID or len(data) < 5:
            continue
        if not data[0] & 1:     # no modification time in it
            return None
        (seconds,) = struct.unpack_from("<i", data, 1)
        try:
            return datetime.utcfromtimestamp(seconds)
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _person_zone():
    """The person's IANA zone for this request: X-Timezone, else the
    account's, else None (or "UTC")."""
    from backend.utils.timefmt import is_valid_timezone
    for name in (request.headers.get("X-Timezone"),
                 getattr(current_user, "timezone", None)):
        if isinstance(name, str) and is_valid_timezone(name.strip()):
            return name.strip()
    return None


def _zip_entry_time(zip_info, zone):
    """*zip_info*'s time as naive UTC (the comment above)."""
    exact = _extended_mtime(zip_info.extra)
    if exact is not None:
        return exact
    wall = datetime(*zip_info.date_time)
    if not zone or zone == "UTC":
        return wall
    from datetime import timezone as _tz
    from zoneinfo import ZoneInfo
    return wall.replace(tzinfo=ZoneInfo(zone)).astimezone(
        _tz.utc).replace(tzinfo=None)


# One Markdown or text file on its own (the Beta walk, 2026-12-12: the
# button says "Import Markdown…" and refused a .md): imported as the same
# entry a zip holding only that file gives, within the same limit on notes
# text (MAX_NOTES_TEXT_BYTES).
SINGLE_TEXT_EXTENSIONS = ('.md', '.txt')
ACCEPTED_FILES_MESSAGE = "File must be a .zip, .md, .txt, .docx or .pdf file"
MSG_TOO_MUCH_TEXT_IN_FILE = (
    "This file holds more text than Loore imports at once ({limit} MB). "
    "Split it into smaller files and import them one after the other.")
MSG_NOT_UTF8 = "the file is not UTF-8 text"
# A file's time from the client (File.lastModified on the web, the file's
# modification date on the iPhone), in milliseconds since 1970 UTC: what a
# zip entry's time is for a file in a zip. Later than this ahead of now is
# taken as no time (the upload's own time is used).
LAST_MODIFIED_FUTURE_SLACK = timedelta(days=1)


def _client_file_time(raw, now=None):
    """The naive UTC time *raw* (``last_modified``, milliseconds since 1970
    UTC, as a string) names, or None when it names none Loore can use."""
    try:
        ms = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if ms <= 0:
        return None
    try:
        at = datetime.utcfromtimestamp(ms / 1000.0)
    except (OverflowError, OSError, ValueError):
        return None
    now = now or datetime.utcnow()
    if at > now + LAST_MODIFIED_FUTURE_SLACK:
        return None
    return at


def _analyze_text_file(upload):
    """/import/analyze for one .md or .txt file: the entry a zip holding
    only that file gives (its name, text and size), dated by the time the
    client sends for it (``last_modified``) or, without one, now."""
    filename = upload.filename.replace('\\', '/').split('/')[-1]
    raw = upload.stream.read(MAX_NOTES_TEXT_BYTES + 1)
    if len(raw) > MAX_NOTES_TEXT_BYTES:
        return jsonify({"error": MSG_TOO_MUCH_TEXT_IN_FILE.format(
            limit=MAX_NOTES_TEXT_BYTES // (1024 * 1024))}), 400
    try:
        content = raw.decode('utf-8')
    except UnicodeDecodeError:
        return jsonify({"error": f"{filename}: {MSG_NOT_UTF8}"}), 400
    if not content.strip():
        return jsonify({"error": f"{filename}: the document has no text"}), 400
    modified = (_client_file_time(request.form.get('last_modified'))
                or datetime.utcnow())
    token_count = approximate_token_count(content)
    entry = {
        "name": filename,
        "filename_without_ext": (filename.rsplit('.', 1)[0]
                                 if '.' in filename else filename),
        "content": content,
        "size": len(raw),
        "modified_at": modified.isoformat(),
        "token_count": token_count,
    }
    return jsonify({
        "files": [entry], "total_files": 1, "total_tokens": token_count,
        "total_size": len(raw), "errors": [],
    }), 200


def _analyze_pdf(upload):
    """/import/analyze for a single .pdf upload."""
    try:
        pdf = pdf_import.extract_pdf(upload.stream)
    except pdf_import.PdfImportError as e:
        return jsonify({"error": str(e)}), 400
    except Exception:
        # Event reaches Sentry; only the exception type is logged
        current_app.logger.exception(
            "Unexpected error reading PDF: %s", describe_exception(sys.exc_info()[1]))
        return jsonify({"error": pdf_import.PDF_UNEXPECTED_ERROR}), 500
    entry = _pdf_file_entry(upload.filename, pdf)
    return jsonify({
        "files": [entry], "total_files": 1,
        "total_tokens": entry["token_count"],
        "total_size": entry["size"], "errors": [],
    }), 200


def _keyed_digest(purpose, *parts):
    """HMAC-SHA256 hex (64 chars) of `parts` for the current user, keyed
    with the app's SECRET_KEY: a stable dedup key for an uploaded
    document's text that does not stand for the text by itself."""
    secret = current_app.config.get("SECRET_KEY")
    if not secret:
        raise RuntimeError("SECRET_KEY is not set")
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    msg = "\x00".join([purpose, str(current_user.id), *map(str, parts)])
    return hmac.new(secret, msg.encode("utf-8"), hashlib.sha256).hexdigest()


def _save_pdf_reference(file_data):
    """Answer "someone else's": the PDF's text is saved as one Reference
    (an ExternalItem, like a page saved with the Chrome clipper), not as
    the user's entries, so it never feeds their profile. Mirrors clip():
    the text is capped at one entry's worth, it is encrypted at rest, a
    second save of the same text is a no-op, and a copy hidden by a
    waiting "Delete all my content" becomes the user's again. Unlike a
    clip, the title and author go inside the encrypted text
    (utils/document_reference), not into the plaintext columns. The
    periodic sweeps pick it up like any new reference (embedding,
    digest)."""
    from sqlalchemy.exc import IntegrityError
    from backend.models import ExternalItem, SOURCE_DOCUMENT
    from backend.utils import document_reference
    from backend.utils.hidden_rows import reclaim_external_items
    from backend.utils.node_split import NODE_CHAR_CAP

    content = file_data.get('content')
    if not isinstance(content, str) or not content.strip():
        return jsonify({"error": "This PDF has no text to save."}), 400
    content = content.strip()
    # Keyed by the whole extracted text, so the same PDF is one Reference
    external_id = _keyed_digest("pdf-reference", content)
    ref = file_data.get('reference')
    ref = ref if isinstance(ref, dict) else {}
    title = (str(ref.get('title') or '').strip()
             or str(file_data.get('filename_without_ext') or '').strip())
    author = ref.get('author')
    # The header and the text together hold one entry's worth
    room = document_reference.body_room(title, author, NODE_CHAR_CAP)
    truncated = len(content) > room
    if truncated:
        content = content[:room].rstrip()
    content = document_reference.compose(title, author, content)
    posted_at = pdf_import.parse_date(ref.get('date'))
    user_id = current_user.id

    reclaim_external_items(user_id, [external_id], sources=[SOURCE_DOCUMENT])

    def lookup():
        return ExternalItem.query.filter_by(
            user_id=user_id, source=SOURCE_DOCUMENT,
            external_id=external_id).first()

    def already_saved(existing):
        db.session.commit()  # keeps a reclaim from above
        return jsonify({
            "message": "Already saved as a reference",
            "saved_as": "reference", "reference_id": existing.id,
            "nodes_created": 0, "thread_count": 0,
            "profile_update_task_id": None,
            "created": 0, "skipped": 1, "restored": 0, "updated": 0,
            "truncated": False,
        }), 200

    existing = lookup()
    if existing is not None:
        return already_saved(existing)
    item = ExternalItem(
        user_id=user_id, source=SOURCE_DOCUMENT, external_id=external_id,
        # Title and author are in the encrypted text; the date is kept
        # as the reference's date, as for every other source
        author_handle=None, title=None, url=None, posted_at=posted_at,
        # An uploaded file may be private: assessed, not vouched public
        public_source=False,
    )
    item.set_content(content)
    db.session.add(item)
    try:
        db.session.commit()
    except IntegrityError:
        # A double press of Confirm saved it first
        db.session.rollback()
        existing = lookup()
        if existing is None:
            raise
        return already_saved(existing)
    return jsonify({
        "message": "Saved as a reference",
        "saved_as": "reference", "reference_id": item.id,
        "nodes_created": 0, "thread_count": 0,
        "profile_update_task_id": None,
        "created": 1, "skipped": 0, "restored": 0, "updated": 0,
        "truncated": truncated,
    }), 201


def _with_file_heading(parts, filename):
    """The filename heading on the first text unless it starts with an H1."""
    if not parts[0].lstrip().startswith('# '):
        parts[0] = f"# {filename}\n\n{parts[0]}"
    return parts


def _file_parts(file_data, filename, content):
    """Entry texts for one analyzed file: one file is one entry (Peter,
    2026-12-15: "one file = one node"), whatever its format, with its
    whole text in order; a Word document's headings and a PDF's
    bookmarked chapters stay headings inside it. Above the per-entry cap
    the entry is split by size like any other (split_text_at_cap, in
    _add_imported_message_nodes)."""
    return _with_file_heading([content], filename)


def _chapter_parts(file_data, filename, content):
    """The texts the same file was saved as before 2026-12-15: a Word
    document whose headings repeat, or a PDF with a usable outline, one
    text per chapter (never more than MAX_CHAPTERS for a PDF). Used only
    to recognise the entries of such an older import when the file is
    imported again (_Matched, _split_item_nodes)."""
    if file_data.get('source_format') in CHAPTER_FORMATS:
        parts = docx_import.split_chapters(content)
        if (file_data.get('source_format') == 'pdf'
                and len(parts) > MAX_PDF_CHAPTERS + 1):
            parts = [content]
    else:
        parts = [content]
    return _with_file_heading(parts, filename)


def _import_file_nodes(file_data, parts, parent_id, source_key, created_at,
                       privacy_level, ai_usage):
    """Create the node(s) for one analyzed file: a chain with one entry
    per part (today one part, _file_parts; each part itself splits above
    the per-node cap). The source_key lands on the last node, and every
    node of an item saved as several entries holds the same split_item
    token (#638). Returns (tip_node, nodes_created, first_node)."""
    source_format = file_data.get('source_format')
    origin = source_format if source_format in CHAPTER_FORMATS else "markdown"
    split_item = uuid.uuid4().hex if len(parts) > 1 else None
    tip = None
    created = 0
    for k, part in enumerate(parts):
        tip, n = _add_imported_message_nodes(
            user_id=current_user.id,
            human_owner_id=current_user.id,
            parent_id=parent_id if tip is None else tip.id,
            node_type="user",
            llm_model=None,
            node_content=part,
            privacy_level=privacy_level,
            ai_usage=ai_usage,
            source_key=source_key if k == len(parts) - 1 else None,
            msg_created_at=(created_at + CHAPTER_STEP * k
                            if created_at else None),
            origin=origin,
            split_item=split_item,
        )
        created += n
    # The chain's first entry, the one a link to the new entry opens
    # (flushed rows: the session's identity map answers these).
    first = tip
    for _ in range(created - 1):
        first = Node.query.get(first.parent_id)
    return tip, created, first


@import_bp.route("/import/analyze", methods=["POST"])
@body_limit(UPLOAD_MAX_BODY_BYTES)
@login_required
def analyze_import():
    """
    Analyze a zip file containing .md documents for import, or one .md,
    .txt, .docx or .pdf file.

    Expects:
        - multipart/form-data with 'zip_file' field (for a single .md or
          .txt file, optionally 'last_modified': its time in milliseconds
          since 1970 UTC)

    Returns:
        {
            "files": [
                {
                    "name": "document.md",
                    "filename_without_ext": "document",
                    "content": "file content",
                    "size": 1234,
                    "created_at": "2024-01-01T12:00:00",
                    "modified_at": "2024-01-02T12:00:00",
                    "token_count": 300
                },
                ...
            ],
            "total_files": 5,
            "total_tokens": 1500,
            "total_size": 6789
        }

    One analyze of an account at a time (NOTES_ANALYZE_LOCK_KEY): another
    meanwhile gets 409 "import_running".
    """
    lock = run_locks.RunLock(
        NOTES_ANALYZE_LOCK_KEY.format(user_id=current_user.id),
        uuid.uuid4().hex, NOTES_ANALYZE_LOCK_TTL)
    if not lock.acquire():
        return jsonify({"error": IMPORT_RUNNING_MESSAGE,
                        "code": "import_running"}), 409
    try:
        with run_locks.holding(lock):
            return _analyze_notes_upload()
    finally:
        lock.release()


def _beat_quietly():
    """Refresh the current request's run lock (run_locks.holding). One
    whose key another request took after it lapsed goes on without it."""
    try:
        run_locks.beat()
    except run_locks.RunLockLost:
        pass


def _analyze_notes_upload():
    """analyze_import's work, under the account's analyze key."""
    # Check if file is present
    if 'zip_file' not in request.files:
        return jsonify({"error": "No zip_file provided"}), 400

    zip_file = request.files['zip_file']

    if zip_file.filename == '':
        return jsonify({"error": "No file selected"}), 400

    filename_lower = zip_file.filename.lower()
    if filename_lower.endswith('.docm'):
        return jsonify({"error": f"{zip_file.filename}: macro-enabled Word "
                        "files (.docm) are not accepted; save it as .docx "
                        "and try again"}), 400
    if filename_lower.endswith('.doc'):
        return jsonify({"error": pdf_import.MSG_OLD_DOC}), 400

    # A PDF is extracted in a child process (see utils/pdf_import.py)
    if filename_lower.endswith('.pdf'):
        return _analyze_pdf(zip_file)

    # A single Word document is analyzed from the upload stream directly
    if filename_lower.endswith('.docx'):
        try:
            content, modified = docx_import.convert_docx(zip_file.stream)
        except docx_import.DocxImportError as e:
            return jsonify({"error": f"{zip_file.filename}: {e}"}), 400
        except Exception:
            # Event reaches Sentry; only the exception type is logged
            current_app.logger.exception(
                "Unexpected error converting .docx: %s",
                describe_exception(sys.exc_info()[1]))
            return jsonify({"error": DOCX_UNEXPECTED_ERROR}), 500
        if not content.strip():
            return jsonify({"error": f"{zip_file.filename}: the document has no text"}), 400
        entry = _docx_file_entry(
            zip_file.filename, content, modified or datetime.utcnow())
        return jsonify({
            "files": [entry], "total_files": 1,
            "total_tokens": entry["token_count"],
            "total_size": entry["size"], "errors": [],
        }), 200

    # One Markdown or text file: one document, as a zip holding only it.
    if filename_lower.endswith(SINGLE_TEXT_EXTENSIONS):
        return _analyze_text_file(zip_file)

    # Validate it's a zip file
    if not filename_lower.endswith('.zip'):
        return jsonify({"error": ACCEPTED_FILES_MESSAGE}), 400

    try:
        # Read zip file into memory
        zip_bytes = io.BytesIO(zip_file.read())

        files_data = []
        errors = []
        parse_budget = docx_import.ParseBudget()  # shared by all docx here
        total_tokens = 0
        total_size = 0
        # Bytes unpacked from the members so far, and of them .md text,
        # which may be at most MAX_NOTES_TEXT_BYTES.
        unpacked = 0
        notes_text = 0
        text_message = MSG_TOO_MUCH_NOTES_TEXT.format(
            limit=MAX_NOTES_TEXT_BYTES // (1024 * 1024))
        # The person's zone, for entry times without one of their own.
        zone = _person_zone()

        with archive_limits.open_zip(zip_bytes) as zip_ref:
            # Get list of all .md / .docx files in the zip (.docm, .doc
            # and .pdf are listed so that they are reported, not silently
            # ignored)
            md_files = [f for f in zip_ref.namelist()
                        if f.lower().endswith(('.md', '.docx', '.docm',
                                               '.doc', '.pdf'))
                        and not f.startswith('__MACOSX/')
                        and not f.split('/')[-1].startswith('~$')]

            if not md_files:
                return jsonify({"error": "No .md or .docx files found in the zip archive"}), 400
            if len(md_files) > MAX_IMPORT_FILES:
                return jsonify({"error": MSG_TOO_MANY_FILES.format(
                    limit=MAX_IMPORT_FILES)}), 400

            # The sizes the zip states, before anything is unpacked; each
            # member is held to its limit again while it is read.
            if sum(zip_ref.getinfo(f).file_size for f in md_files
                   if f.lower().endswith('.md')) > MAX_NOTES_TEXT_BYTES:
                raise _UploadOverLimit(text_message)

            for file_path in md_files:
                _beat_quietly()
                # Get file info
                zip_info = zip_ref.getinfo(file_path)

                # Skip directories
                if zip_info.is_dir():
                    continue

                # Extract just the filename from the path
                filename = file_path.split('/')[-1]
                filename_without_ext = filename.rsplit('.', 1)[0] if '.' in filename else filename

                # The entry's time, as naive UTC (_zip_entry_time)
                file_datetime = _zip_entry_time(zip_info, zone)

                if filename.lower().endswith('.doc'):
                    errors.append({"name": filename,
                                   "error": pdf_import.MSG_OLD_DOC})
                    continue
                if filename.lower().endswith('.pdf'):
                    errors.append({"name": filename,
                                   "error": pdf_import.MSG_PDF_IN_ZIP})
                    continue

                if not filename.lower().endswith('.md'):
                    try:
                        docx_import.check_extension(filename)
                        with tempfile.SpooledTemporaryFile(
                                max_size=docx_import.SPOOL_MAX_MEMORY_BYTES) as tmp:
                            try:
                                unpacked += archive_limits.copy_member(
                                    zip_ref, zip_info, tmp,
                                    MAX_UNPACKED_BYTES_PER_UPLOAD - unpacked)
                            except archive_limits.ArchiveTooLarge:
                                raise _UploadOverLimit(
                                    MSG_TOO_MUCH_UNPACKED.format(
                                        limit=MAX_UNPACKED_BYTES_PER_UPLOAD
                                        // (1024 * 1024)))
                            except archive_limits.UnsupportedMember:
                                raise docx_import.DocxImportError(
                                    MSG_UNSUPPORTED_COMPRESSION)
                            except (RuntimeError, zipfile.BadZipFile,
                                    zlib.error, NotImplementedError):
                                # encrypted, CRC/data error, unsupported
                                # compression; zipfile's messages name the
                                # member, so nothing is logged here
                                raise docx_import.DocxImportError(
                                    "the file is damaged or "
                                    "password-protected")
                            tmp.seek(0)
                            content, modified = docx_import.convert_docx(
                                tmp, parse_budget)
                    except docx_import.DocxImportError as e:
                        errors.append({"name": filename, "error": str(e)})
                        continue
                    except _UploadOverLimit:
                        raise
                    except Exception:
                        # type only: exception messages can contain names
                        current_app.logger.exception(
                            "Unexpected error converting .docx in zip: %s",
                            describe_exception(sys.exc_info()[1]))
                        errors.append({"name": filename,
                                       "error": DOCX_UNEXPECTED_ERROR})
                        continue
                    if not content.strip():
                        errors.append({"name": filename,
                                       "error": "the document has no text"})
                        continue
                    entry = _docx_file_entry(
                        filename, content, modified or file_datetime)
                    files_data.append(entry)
                    total_tokens += entry["token_count"]
                    total_size += entry["size"]
                    continue

                # Read file content, within what is left of the limits
                try:
                    raw = archive_limits.read_member(
                        zip_ref, zip_info,
                        min(MAX_NOTES_TEXT_BYTES - notes_text,
                            MAX_UNPACKED_BYTES_PER_UPLOAD - unpacked))
                except archive_limits.ArchiveTooLarge:
                    raise _UploadOverLimit(text_message)
                except archive_limits.UnsupportedMember:
                    errors.append({"name": filename,
                                   "error": MSG_UNSUPPORTED_COMPRESSION})
                    continue
                notes_text += len(raw)
                unpacked += len(raw)
                try:
                    content = raw.decode('utf-8')
                except UnicodeDecodeError:
                    # Skip files that can't be decoded as UTF-8
                    current_app.logger.warning("Skipping a zip entry: not valid UTF-8")
                    continue

                # Calculate tokens
                token_count = approximate_token_count(content)

                file_data = {
                    "name": filename,
                    "filename_without_ext": filename_without_ext,
                    "content": content,
                    "size": zip_info.file_size,
                    "modified_at": file_datetime.isoformat(),
                    "token_count": token_count
                }

                files_data.append(file_data)
                total_tokens += token_count
                total_size += zip_info.file_size

        if not files_data:
            if errors:
                return jsonify({"error": "No files could be imported. "
                                         + _errors_summary(errors)}), 400
            return jsonify({"error": "No valid .md or .docx files could be read from the zip archive"}), 400

        return jsonify({
            "files": files_data,
            "total_files": len(files_data),
            "total_tokens": total_tokens,
            "total_size": total_size,
            "errors": errors,
        }), 200

    except zipfile.BadZipFile:
        return jsonify({"error": "Invalid zip file"}), 400
    except archive_limits.ArchiveTooLarge as e:
        # Raised by open_zip only: the zip's list of files.
        if e.reason == archive_limits.DIRECTORY_TOO_LARGE:
            return jsonify({"error": MSG_DIRECTORY_TOO_LARGE.format(
                limit=archive_limits.MAX_ARCHIVE_ENTRIES
                * archive_limits.DIRECTORY_BYTES_PER_ENTRY
                // (1024 * 1024))}), 400
        return jsonify({"error": MSG_TOO_MANY_ENTRIES.format(
            limit=archive_limits.MAX_ARCHIVE_ENTRIES)}), 400
    except _UploadOverLimit as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        # Event reaches Sentry; only the exception type is logged
        current_app.logger.exception(
            "Error analyzing import: %s", describe_exception(e))
        return jsonify({"error": "Failed to analyze zip file"}), 500


@import_bp.route("/import/confirm", methods=["POST"])
@body_limit(IMPORT_CONFIRM_MAX_BODY_BYTES)
@login_required
def confirm_import():
    """
    Create nodes from analyzed import data.

    Request body:
        {
            "files": [
                {
                    "filename_without_ext": "document",
                    "content": "file content",
                    "modified_at": "2024-01-01T12:00:00"
                },
                ...
            ],
            "import_type": "single_thread" | "separate_nodes",
            "date_ordering": "modified" | "created",
            "privacy_level": "private",
            "ai_usage": "chat",  # default: the account's AI usage
            "whose_writing": "mine" | "someone_else"   (required for a PDF)
        }

    A PDF that is someone else's writing is saved as a Reference instead
    of entries (see _save_pdf_reference).

    Returns:
        {
            "message": "Import successful",
            "nodes_created": 5,
            "thread_count": 1 or 5
        }

    One notes import of an account at a time (FILE_IMPORT_LOCK_KEY), taken
    before the body is read: another meanwhile (a retry while the first
    still runs, which would create the same entries again) gets 409
    "import_running".
    """
    lock = run_locks.RunLock(
        FILE_IMPORT_LOCK_KEY.format(user_id=current_user.id),
        uuid.uuid4().hex, FILE_IMPORT_LOCK_TTL)
    if not lock.acquire():
        return jsonify({"error": IMPORT_RUNNING_MESSAGE,
                        "code": "import_running"}), 409
    try:
        with run_locks.holding(lock):
            return _confirm_notes_import()
    finally:
        lock.release()


def _confirm_notes_import():
    """confirm_import's work, under the account's import key."""
    data = request.get_json()

    if not data:
        return jsonify({"error": "No data provided"}), 400

    files = data.get('files', [])
    import_type = data.get('import_type', 'separate_nodes')
    date_ordering = data.get('date_ordering', 'modified')
    privacy_level, refusal = _import_privacy(data)
    if refusal:
        return refusal
    ai_usage = _requested_ai_usage(data)
    on_deleted = data.get('on_deleted')
    invalid = _invalid_settings(ai_usage)
    if invalid:
        return invalid

    if not files:
        return jsonify({"error": "No files provided"}), 400
    if isinstance(files, list) and len(files) > MAX_IMPORT_FILES:
        return jsonify({"error": MSG_TOO_MANY_FILES.format(
            limit=MAX_IMPORT_FILES)}), 400

    if import_type not in ['single_thread', 'separate_nodes']:
        return jsonify({"error": "Invalid import_type. Must be 'single_thread' or 'separate_nodes'"}), 400

    if date_ordering not in ['modified', 'created']:
        return jsonify({"error": "Invalid date_ordering. Must be 'modified' or 'created'"}), 400

    # A PDF may be someone else's writing; the user must say (no default:
    # a wrong guess would feed another author's text into their profile).
    if any(isinstance(f, dict) and f.get('source_format') == 'pdf'
           for f in files):
        whose_writing = data.get('whose_writing')
        if whose_writing not in WHOSE_WRITING:
            return jsonify({"error": "Choose whose writing this is: yours, "
                            "or someone else's."}), 400
        if whose_writing == 'someone_else':
            if len(files) != 1:
                return jsonify({"error": "Save one PDF at a time as a "
                                "reference."}), 400
            return _save_pdf_reference(files[0])

    try:
        # Sort files by the selected date ordering
        # For now, we only have modified_at from zip metadata, so we'll use that
        files_sorted = sorted(files, key=lambda f: f.get('modified_at', ''))

        nodes_created = 0
        nodes_skipped = 0
        nodes_restored = 0
        thread_count = 0
        matched = _Matched()  # keyed nodes skipped or restored (#638)
        changes = _ProfileChanges(ai_usage)
        key_index, deleted_keys = _load_source_key_index(current_user.id)
        # Each file's entry (new, restored or already in Loore): the
        # result's way to it when the import was one file
        entry_ids = []

        def _file_source_key(filename, content, source_format=None):
            """sha256 of (filename, content) for markdown-zip dedup; a
            PDF's key is keyed with the server secret and the user."""
            if source_format == 'pdf':
                return _keyed_digest("pdf-entry", filename, content)
            raw = f"{filename}\x00{content}"
            return hashlib.sha256(raw.encode("utf-8")).hexdigest()

        conflict = _deleted_match_response(
            (_file_source_key(f.get('filename_without_ext', 'Untitled'),
                              f.get('content', ''), f.get('source_format'))
             for f in files_sorted),
            deleted_keys, on_deleted,
        )
        if conflict:
            return conflict

        if import_type == 'single_thread':
            # Create a single thread with all files as sequential nodes
            parent_id = None

            for file_data in files_sorted:
                run_locks.beat()
                filename = file_data.get('filename_without_ext', 'Untitled')
                content = file_data.get('content', '')

                # One entry per file, with the filename as its H1 unless
                # the text starts with one
                parts = _file_parts(file_data, filename, content)
                node_content = parts[-1]  # the tip: what a restore refills

                source_key = _file_source_key(
                    filename, content, file_data.get('source_format'))
                matched.restore(_release_deleted_docx_key(
                    file_data, source_key, key_index, deleted_keys,
                    on_deleted))
                if source_key in key_index:
                    # Chain the next new file onto the existing copy so
                    # partially-skipped imports don't orphan new nodes.
                    if source_key in deleted_keys and on_deleted == 'restore':
                        restored = _restore_node(
                            key_index[source_key], node_content,
                            privacy_level, ai_usage,
                            provenance=PROVENANCE_ARCHIVE_UPLOAD)
                        changes.entry_added(restored.created_at,
                                            restored.token_count)
                        deleted_keys.discard(source_key)
                        nodes_restored += 1
                        matched.restore(
                            restored.id, parts,
                            _chapter_parts(file_data, filename, content))
                        entry_ids.append(restored.id)
                    else:
                        nodes_skipped += 1
                        matched.skip(
                            key_index[source_key], parts,
                            _chapter_parts(file_data, filename, content))
                        if source_key not in deleted_keys:
                            entry_ids.append(key_index[source_key])
                    parent_id = key_index[source_key]
                    continue

                # Parse original timestamp from zip metadata
                node_created_at = None
                raw_ts = file_data.get('modified_at', '')
                if raw_ts:
                    try:
                        node_created_at = datetime.fromisoformat(raw_ts)
                    except (ValueError, TypeError):
                        pass

                # Create node(s) — files above the per-node cap split
                # into a serial chain
                tip, created_count, first = _import_file_nodes(
                    file_data, parts, parent_id, source_key,
                    node_created_at, privacy_level, ai_usage)
                entry_ids.append(first.id)
                changes.entry_added(node_created_at,
                                    approximate_token_count(content))

                key_index[source_key] = tip.id
                parent_id = tip.id
                nodes_created += created_count

            thread_count = 1

        else:  # separate_nodes
            # Create separate top-level threads for each file
            threads_created = 0
            for file_data in files_sorted:
                run_locks.beat()
                filename = file_data.get('filename_without_ext', 'Untitled')
                content = file_data.get('content', '')

                # One entry per file, with the filename as its H1 unless
                # the text starts with one
                parts = _file_parts(file_data, filename, content)
                node_content = parts[-1]  # the tip: what a restore refills

                source_key = _file_source_key(
                    filename, content, file_data.get('source_format'))
                matched.restore(_release_deleted_docx_key(
                    file_data, source_key, key_index, deleted_keys,
                    on_deleted))
                if source_key in key_index:
                    if source_key in deleted_keys and on_deleted == 'restore':
                        restored = _restore_node(
                            key_index[source_key], node_content,
                            privacy_level, ai_usage,
                            provenance=PROVENANCE_ARCHIVE_UPLOAD)
                        changes.entry_added(restored.created_at,
                                            restored.token_count)
                        deleted_keys.discard(source_key)
                        nodes_restored += 1
                        matched.restore(
                            restored.id, parts,
                            _chapter_parts(file_data, filename, content))
                        entry_ids.append(restored.id)
                    else:
                        nodes_skipped += 1
                        matched.skip(
                            key_index[source_key], parts,
                            _chapter_parts(file_data, filename, content))
                        if source_key not in deleted_keys:
                            entry_ids.append(key_index[source_key])
                    continue
                key_index[source_key] = None  # id not needed: no chaining

                # Parse original timestamp from zip metadata
                node_created_at = None
                raw_ts = file_data.get('modified_at', '')
                if raw_ts:
                    try:
                        node_created_at = datetime.fromisoformat(raw_ts)
                    except (ValueError, TypeError):
                        pass

                # Create top-level node (parent_id=None); files above the
                # per-node cap split into a serial chain under the root
                _, created_count, first = _import_file_nodes(
                    file_data, parts, None, source_key,
                    node_created_at, privacy_level, ai_usage)
                entry_ids.append(first.id)
                changes.entry_added(node_created_at,
                                    approximate_token_count(content))

                nodes_created += created_count
                threads_created += 1

            thread_count = threads_created

        nodes_updated = matched.apply(ai_usage, changes=changes)
        nodes_skipped -= nodes_updated

        # Commit all nodes
        db.session.commit()

        profile_update_task_id, profile_waits, rebuild_question = (
            _profile_after_import(current_user.id, changes))

        return jsonify({
            "message": "Import successful",
            "nodes_created": nodes_created,
            "thread_count": thread_count,
            "profile_update_task_id": profile_update_task_id,
            "profile_waits_for_imports": profile_waits,
            "ask_profile_rebuild": rebuild_question,
            "ask_both_providers": _ask_both_providers(
                current_user.id, ai_usage, changes.added),
            "created": nodes_created,
            "skipped": nodes_skipped,
            "restored": nodes_restored,
            "updated": nodes_updated,
            "partly_updated": len(matched.partial),
            # One file: its entry, which the result opens
            "entry_id": (entry_ids[0] if len(files_sorted) == 1
                         and len(entry_ids) == 1 else None),
        }), 201

    except Exception as e:
        db.session.rollback()
        current_app.logger.exception(
            "Error confirming import: %s", describe_exception(e))
        return jsonify({"error": "Failed to import files"}), 500


@import_bp.route("/import/twitter/analyze", methods=["POST"])
@body_limit(UPLOAD_MAX_BODY_BYTES)
@login_required
def analyze_twitter_import():
    """
    Analyze a Twitter/X data export zip file.

    Expects multipart/form-data with a 'zip_file' field.

    The tweets themselves stay on the server: they are parsed once,
    streamed to a per-user stash file (backend/utils/twitter_archive.py)
    and referenced by ``import_token`` in the confirm step. Only counts
    go back to the browser, so the response size no longer scales with
    the archive.

    Returns:
        {
            "import_token": "...",
            "total_tweets": N, "original_count": N, "reply_count": N,
            "skipped_retweets": N,
            "total_tokens": N, "original_tokens": N, "total_size": N
        }
    """
    from backend.utils import twitter_archive as ta

    if 'zip_file' not in request.files:
        return jsonify({"error": "No zip_file provided"}), 400

    zip_file = request.files['zip_file']

    if zip_file.filename == '':
        return jsonify({"error": "No file selected"}), 400

    if not zip_file.filename.lower().endswith('.zip'):
        return jsonify({"error": "File must be a .zip file"}), 400

    try:
        token, path = ta.stash_new(current_user.id)
    except OSError as e:
        current_app.logger.exception(
            "Twitter import stash failed: %s", describe_exception(e))
        return jsonify({"error": "Could not store the archive for import"}), 500

    try:
        # The zip itself is small (a few MB); BytesIO gives ZipFile the
        # seekable handle werkzeug's spooled upload doesn't.
        summary = ta.analyze_archive_to_stash(
            io.BytesIO(zip_file.read()), path
        )
    except ta.TwitterArchiveError as e:
        ta.stash_delete(path)
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        ta.stash_delete(path)
        current_app.logger.exception(
            "Error analyzing Twitter import: %s", describe_exception(e))
        return jsonify({
            "error": "Failed to analyze Twitter export"
        }), 500

    summary["import_token"] = token
    # One analyzed archive waiting per account (a queued import's stays).
    ta.drop_other_stashes(current_user.id, keep=token)
    return jsonify(summary), 200


def _load_conversation_files(conv_files, source_label):
    """
    Parse the uploaded conversation file(s) into one list, in upload
    order. A sharded export arrives as one part per shard, each holding
    a JSON array.

    Returns (conversations, size_bytes); the analyze step logs the size
    with its counts. Raises UnicodeDecodeError / json.JSONDecodeError for
    the caller to report.
    """
    raw_conversations = []
    size_bytes = 0
    for conv_file in conv_files:
        conversations_bytes = conv_file.read()
        size_bytes += len(conversations_bytes)
        raw_conversations.extend(
            json.loads(conversations_bytes.decode('utf-8')))
    return raw_conversations, size_bytes


def _role_counts(source, conversations):
    """Messages and tokens (approximate_token_count, the unit of
    total_tokens) by who wrote them: the user, or the assistant (an
    `llm` node on import). Counts only, for the logs and the stash
    header (Peter, 2026-10-20: learn the real split from real imports)."""
    role_field = _CONVERSATION_SOURCES[source]["role_field"]
    counts = {"user_msgs": 0, "assistant_msgs": 0,
              "user_tokens": 0, "assistant_tokens": 0}
    for conv in conversations:
        for msg in conv.get('messages', []):
            who = ("assistant" if msg.get(role_field) == 'assistant'
                   else "user")
            counts[f"{who}_msgs"] += 1
            counts[f"{who}_tokens"] += msg.get(
                'token_count', approximate_token_count(msg.get('text', '')))
    return counts


def _log_analyzed_import(label, size_bytes, n_files, conversations, roles):
    """The analyze step's one log line: sizes and counts, never content
    or titles."""
    current_app.logger.info(
        "%s import: size_bytes=%d files=%d conversations=%d user_msgs=%d "
        "assistant_msgs=%d user_tokens=%d assistant_tokens=%d user_id=%s",
        label, size_bytes, n_files, len(conversations), roles["user_msgs"],
        roles["assistant_msgs"], roles["user_tokens"],
        roles["assistant_tokens"], getattr(current_user, 'id', None))


def _plural(n, one, many):
    return one if n == 1 else many


# Key names that may appear in a Sentry event. Anything else could be user
# content (a format keyed by title or id), so it is only counted.
_CHATGPT_KNOWN_KEYS = frozenset({
    'id', 'conversation_id', 'title', 'create_time', 'update_time',
    'current_node', 'mapping', 'conversation_template_id',
    'default_model_slug', 'is_archived', 'is_starred', 'is_do_not_remember',
    'is_read_only', 'is_study_mode', 'memory_scope', 'pinned_time',
    'plugin_ids', 'voice', 'gizmo_id', 'gizmo_type', 'moderation_results',
    'safe_urls', 'async_status', 'disabled_tool_ids', 'sugar_item_id',
    'chats', 'messages', 'members', 'name', 'items', 'conversations',
    'sections',
})


def _chatgpt_file_label(name):
    """Fixed label for an uploaded file name (client-controlled, so the
    raw name never goes to Sentry or the logs)."""
    if name == 'conversations.json':
        return 'conversations'
    if re.fullmatch(r'conversations-\d+\.json', name):
        return 'conversations-shard'
    if name == 'sectioned_conversations.json':
        return 'sectioned_conversations'
    if name == 'group_chats.json':
        return 'group_chats'
    return 'other'


def _chatgpt_key_summary(obj):
    """For a dict: its allowlisted key names plus a count of the others
    (never their text). For anything else: None."""
    if not isinstance(obj, dict):
        return None
    known = sorted(k for k in obj if k in _CHATGPT_KNOWN_KEYS)
    return {"keys": known, "unknown_key_count": len(obj) - len(known)}


def _report_unreadable_chatgpt_items(problems):
    """One Sentry warning per request for unreadable ChatGPT export
    items. Counts and key names only: never a value, title or id from
    the export. A fixed message and fingerprint group the events into
    one issue; a no-op when Sentry is not initialised."""
    try:
        import sentry_sdk
        with sentry_sdk.new_scope() as scope:
            scope.fingerprint = ["chatgpt-import-unreadable-items"]
            scope.set_context("chatgpt_import", {"files": problems})
            sentry_sdk.capture_message(
                "ChatGPT import: unreadable export items",
                level="warning")
    except Exception:  # reporting must not break the import
        current_app.logger.exception(
            "Sentry report of unreadable ChatGPT items failed")


def _load_chatgpt_parts(conv_files):
    """
    Parse the uploaded ChatGPT parts (told apart by basename) into
    ([(conversation, messages), ...], notices). A conversation whose
    linearization raises is counted as unreadable.

    - group_chats.json is not imported; its chats are counted for a notice.
    - Every other part: each dict item with a dict "mapping" is a
      conversation (so a conversation-shaped item in
      sectioned_conversations.json imports like the rest); any other item,
      or a top level that is not a list, is counted as unreadable.
    - Conversations repeated across parts are kept once (by "id", else
      "conversation_id"; first one wins).

    Also returns the uploaded size (the analyze step logs it). Logs
    counts only, never content. Raises UnicodeDecodeError /
    json.JSONDecodeError for the caller to report.
    """
    conversations = []  # (conversation, linearized messages) pairs
    seen_ids = set()
    unreadable = 0
    group_chats = 0
    size_bytes = 0
    problems = []
    for conv_file in conv_files:
        name = os.path.basename(conv_file.filename or '')
        label = _chatgpt_file_label(name)
        data = conv_file.read()
        size_bytes += len(data)
        parsed = json.loads(data.decode('utf-8'))

        if name == 'group_chats.json':
            chats = parsed.get('chats') if isinstance(parsed, dict) else None
            n = len(chats) if isinstance(chats, list) else 0
            group_chats += n
            if n or not isinstance(chats, list):
                current_app.logger.warning(
                    "ChatGPT import: file=%s group_chats=%d top_level=%s",
                    label, n, type(parsed).__name__)
            continue

        if not isinstance(parsed, list):
            unreadable += 1
            current_app.logger.warning(
                "ChatGPT import: file=%s top_level=%s unreadable=1",
                label, type(parsed).__name__)
            problems.append({
                "file": label, "top_level": type(parsed).__name__,
                "items": None, "unreadable": 1,
                "unreadable_types": {type(parsed).__name__: 1},
                "first_unreadable": _chatgpt_key_summary(parsed),
            })
            continue

        part_unreadable = 0
        first_unreadable = None
        unreadable_types = {}
        for item in parsed:
            if not (isinstance(item, dict)
                    and isinstance(item.get('mapping'), dict)):
                if part_unreadable == 0:
                    first_unreadable = _chatgpt_key_summary(item)
                tname = type(item).__name__
                unreadable_types[tname] = unreadable_types.get(tname, 0) + 1
                part_unreadable += 1
                continue
            conv_id = item.get('id') or item.get('conversation_id')
            if isinstance(conv_id, str):  # other types count as absent
                if conv_id in seen_ids:
                    continue
                seen_ids.add(conv_id)
            if not item['mapping']:
                continue
            try:
                messages = _linearize_chatgpt_messages(
                    item['mapping'], item.get('current_node'))
            except (TypeError, AttributeError, KeyError, ValueError) as e:
                # One malformed conversation must not fail the upload.
                # Type names only, never values.
                if part_unreadable == 0:
                    first_unreadable = {"error": type(e).__name__}
                tname = "conversation:" + type(e).__name__
                unreadable_types[tname] = unreadable_types.get(tname, 0) + 1
                part_unreadable += 1
                continue
            if messages:
                conversations.append((item, messages))
        unreadable += part_unreadable
        if part_unreadable:
            current_app.logger.warning(
                "ChatGPT import: file=%s items=%d unreadable=%d "
                "top_level=list", label, len(parsed), part_unreadable)
            problems.append({
                "file": label, "top_level": "list", "items": len(parsed),
                "unreadable": part_unreadable,
                "unreadable_types": unreadable_types,
                "first_unreadable": first_unreadable,
            })

    if problems:
        _report_unreadable_chatgpt_items(problems)

    notices = []
    if unreadable:
        notices.append(
            f"{unreadable} {_plural(unreadable, 'item', 'items')} in your "
            f"export {_plural(unreadable, 'is', 'are')} in a format Loore "
            f"can't read yet, so {_plural(unreadable, 'it', 'they')} "
            f"won't be imported.")
    if group_chats:
        notices.append(
            f"Group chats aren't imported yet ({group_chats} in your "
            f"export).")
    return conversations, notices, size_bytes


@import_bp.route("/import/claude/analyze", methods=["POST"])
@body_limit(UPLOAD_MAX_BODY_BYTES)
@login_required
def analyze_claude_import():
    """
    Analyze a Claude conversations.json file.

    The client extracts conversations.json from the Claude export zip
    in the browser and uploads only that file, so the full (potentially
    large) export never has to traverse the network.

    Expects:
        - multipart/form-data with 'conversations_file' field containing
          the conversations.json extracted from a Claude data export

    The analyzed conversations stay on the server, encrypted
    (utils/conversation_stash.py); the confirm step names them by
    ``import_token``. Each stashed conversation is
    {"name", "created_at", "messages": [{"text", "sender",
    "created_at", "uuid", "token_count"}], "message_count",
    "token_count"}.

    Returns:
        {
            "import_token": "...",
            "total_conversations": N,
            "total_messages": N,
            "total_tokens": N,
            "total_size": N
        }
    """
    if 'conversations_file' not in request.files:
        return jsonify({"error": "No conversations_file provided"}), 400

    conv_files = request.files.getlist('conversations_file')

    if any(f.filename == '' for f in conv_files):
        return jsonify({"error": "No file selected"}), 400

    try:
        raw_conversations, size_bytes = _load_conversation_files(
            conv_files, "Claude")

        conversations = []
        total_messages = 0
        total_tokens = 0
        total_size = 0

        for conv in raw_conversations:
            chat_messages = conv.get('chat_messages', [])
            messages = []

            for msg in chat_messages:
                text = (msg.get('text') or '').strip()
                if not text:
                    continue

                sender = msg.get('sender', 'human')
                created_at = msg.get('created_at', '')
                token_count = approximate_token_count(text)

                messages.append({
                    "text": text,
                    "sender": sender,
                    "created_at": created_at,
                    "token_count": token_count,
                    # Stable per-message id from the Claude export.
                    # Survives analyze->confirm so re-imports dedup on
                    # the original message identity (rename-proof).
                    "uuid": msg.get('uuid', ''),
                })

                total_tokens += token_count
                total_size += len(text.encode('utf-8'))

            if not messages:
                continue

            conv_token_count = sum(m['token_count'] for m in messages)

            conversations.append({
                "name": conv.get('name', ''),
                "created_at": conv.get('created_at', ''),
                "messages": messages,
                "message_count": len(messages),
                "token_count": conv_token_count
            })

            total_messages += len(messages)

        roles = _role_counts("claude", conversations)
        _log_analyzed_import("Claude", size_bytes, len(conv_files),
                             conversations, roles)
        if not conversations:
            return jsonify({
                "error": "No conversations with messages found in the "
                         "export."
            }), 400

        del raw_conversations  # the raw export; only the analysis is kept
        token = _stash_conversations(
            current_user.id, "claude", conversations, total_messages,
            roles=roles)

        return jsonify({
            "import_token": token,
            "total_conversations": len(conversations),
            "total_messages": total_messages,
            "total_tokens": total_tokens,
            "total_size": total_size
        }), 200

    except UnicodeDecodeError:
        return jsonify({
            "error": "conversations.json is not valid UTF-8 text"
        }), 400
    except json.JSONDecodeError:
        return jsonify({
            "error": "conversations.json is not valid JSON"
        }), 400
    except Exception as e:
        current_app.logger.exception(
            "Error analyzing Claude import: %s", describe_exception(e))
        return jsonify({
            "error": "Failed to analyze Claude export"
        }), 500


@import_bp.route("/import/claude/confirm", methods=["POST"])
@login_required
def confirm_claude_import():
    """Start importing an analyzed Claude export in the background.

    Request body:
        {
            "import_token": "...",            # from /import/claude/analyze
            "privacy_level": "private",
            "ai_usage": "chat",  # default: the account's AI usage
            "on_deleted": "restore" | "skip"  # after a 409
        }

    Returns 202 {"task_id": "...", "status": "queued", "total": N}; poll
    GET /import/status/<task_id>. See _confirm_conversation_import.
    """
    return _confirm_conversation_import("claude")


def _parse_tweet_ts(raw_ts):
    """Export timestamp -> naive UTC datetime, or None."""
    if not raw_ts:
        return None
    try:
        return datetime.strptime(
            raw_ts, "%a %b %d %H:%M:%S %z %Y"
        ).replace(tzinfo=None)
    except (ValueError, TypeError):
        return None


def create_twitter_nodes(user_id, rows, total, import_type, include_replies,
                         privacy_level, ai_usage, on_deleted, *, provenance,
                         batch_size=500, on_progress=None,
                         settings_to_matched=True):
    """Create nodes for analyzed tweets. Runs inside the Celery import
    task (backend/tasks/imports.py); ``rows`` is any iterable of compact
    tweet rows sorted by created_at (the analyze step sorts the stash).

    ``provenance`` (one of PROVENANCES) says how these tweets reached
    Loore — the user's own upload, or a Loore-side fetch from the
    Community Archive or the X API. Required, not defaulted: a caller
    that forgets it would leave rows nobody can later classify.

    Commits every ``batch_size`` created nodes so a 60k-tweet archive
    never holds one giant transaction, and reports ``done`` rows through
    ``on_progress`` after each batch. Dedup/restore/skip semantics are the
    same as the other importers (see _load_source_key_index).

    ``settings_to_matched=False`` (a pre-fill, Loore's own fetch): tweets
    the account already holds keep their settings. Re-importing is how a
    person changes their mind about AI usage (_apply_settings_to_skipped),
    but a fetch nobody chose settings for must not set a tweet the person
    marked None to Chat, nor one at Train to Chat.

    Returns the dict the frontend renders as the import result.
    """
    _require_importable_privacy(privacy_level)
    if import_type not in ('single_thread', 'separate_nodes'):
        raise ValueError("Invalid import_type")
    if provenance not in PROVENANCES:
        raise ValueError(f"Unknown provenance {provenance!r}")

    nodes_created = 0
    nodes_skipped = 0
    nodes_restored = 0
    nodes_empty = 0
    nodes_too_long = 0
    from backend.utils.node_split import NODE_CHAR_CAP
    matched = _Matched()  # tweets are never split: no parts
    key_index, deleted_keys = _load_source_key_index(user_id)
    parent_id = None
    changes = _ProfileChanges(ai_usage)
    since_commit = 0
    # One data key per committed batch: one KMS call per batch, not one
    # per tweet (None for a public import, which is stored as it is).
    data_key = _ChunkDataKey(privacy_level)
    done = 0
    # Tweets fetched through the X API are created and restored at Chat at
    # most (#689); kept_from_train counts the tweets this import created or
    # restored that asked for Train and stay off it, for the result.
    new_ai_usage = cap_ai_usage(ai_usage, provenance)
    kept_from_train = 0
    # {node_id: (text, token_count)} of the skipped tweets, from the
    # person's own upload: a pre-fill's copy it claims takes this text.
    uploaded_texts = {}
    skipped_alive_ids = []  # for the result's kept_from_train (#689)
    # The person's own Community Archive import (A.184): {source_key:
    # (text, token_count)} of every tweet it read (replies included: it
    # always imports them), for taking over the account's pre-fill copies.
    archive_texts = {}

    for tweet_data in rows:
        done += 1
        if provenance == PROVENANCE_IMPORT_CA:
            text = tweet_data.get('full_text', '') or ''
            if text.strip() and len(text) <= NODE_CHAR_CAP:
                archive_texts[_tweet_source_key(tweet_data)] = (
                    text, tweet_data.get(
                        'token_count', approximate_token_count(text)))
        if not include_replies and tweet_data.get('is_reply', False):
            continue

        content = tweet_data.get('full_text', '')
        if not content.strip():
            # A tweet with no text (a media-only post, whose text in the
            # export is empty) would become a blank node: nothing for the
            # profile to read, a blank card in the Log, and a row no
            # encryption pass can ever touch — set_content("") stores the
            # empty string as-is. 39 of these reached prod before this
            # guard, across 8 accounts (#317).
            nodes_empty += 1
            continue
        if len(content) > NODE_CHAR_CAP:
            # Above the per-entry cap every other writer splits at. No
            # post on X comes near it (a long post holds at most 25,000
            # characters), so this is not a tweet: left out, and
            # counted in the result.
            nodes_too_long += 1
            continue

        token_count = tweet_data.get(
            'token_count', approximate_token_count(content)
        )
        tweet_created_at = _parse_tweet_ts(tweet_data.get('created_at', ''))

        source_key = _tweet_source_key(tweet_data)
        if source_key in key_index:
            if source_key in deleted_keys and on_deleted == 'restore':
                restored = _restore_node(
                    key_index[source_key], content,
                    privacy_level, ai_usage, token_count,
                    provenance=provenance,
                )
                changes.entry_added(restored.created_at, token_count)
                deleted_keys.discard(source_key)
                nodes_restored += 1
                matched.restore(restored.id)
                if new_ai_usage != ai_usage:
                    kept_from_train += 1
            else:
                nodes_skipped += 1
                matched.skip(key_index[source_key])
                if source_key not in deleted_keys:
                    skipped_alive_ids.append(key_index[source_key])
                    if provenance == PROVENANCE_ARCHIVE_UPLOAD:
                        # The upload's own copy, for a claim (#689).
                        uploaded_texts[key_index[source_key]] = (
                            content, token_count)
            if import_type == 'single_thread':
                # Chain the next new tweet onto the existing copy so
                # partially-skipped imports don't orphan new nodes.
                parent_id = key_index[source_key]
            continue

        node = Node(
            user_id=user_id,
            human_owner_id=user_id,
            parent_id=parent_id if import_type == 'single_thread' else None,
            node_type="user",
            token_count=token_count,
            privacy_level=privacy_level,
            ai_usage=new_ai_usage,
            source_key=source_key,
            origin="twitter",
            provenance=provenance,
        )
        node.set_content(content, dek=data_key.get())
        if tweet_created_at:
            node.created_at = tweet_created_at
        db.session.add(node)
        changes.entry_added(tweet_created_at, token_count)
        if new_ai_usage != ai_usage:
            kept_from_train += 1

        if import_type == 'single_thread':
            db.session.flush()
            key_index[source_key] = node.id
            parent_id = node.id
        else:
            key_index[source_key] = None  # id not needed: no chaining

        nodes_created += 1
        since_commit += 1
        if since_commit >= batch_size:
            db.session.commit()
            since_commit = 0
            data_key.rotate()
            if on_progress:
                on_progress(done)

    withheld_claimed = set()
    if provenance == PROVENANCE_ARCHIVE_UPLOAD:
        withheld_claimed = _claim_prefilled_tweets(
            user_id, uploaded_texts, changes, provenance=provenance)
    claimed_updated = 0
    if withheld_claimed:
        # Counted as added by the claim (#662): they take this import's
        # AI usage without being counted again.
        matched.skipped = [i for i in matched.skipped
                           if i not in withheld_claimed]
        claimed_updated = _apply_settings_to_skipped(
            sorted(withheld_claimed), ai_usage)
    # The person's own Community Archive import takes over every pre-fill
    # copy of the account (A.184), not only the ones it read: they take
    # its AI usage here and are not applied again below. Those it skipped
    # are in nodes_skipped; the others were not counted yet.
    taken_updated_skipped = taken_updated_other = 0
    if provenance == PROVENANCE_IMPORT_CA:
        taken = _take_over_prefill_copies(
            user_id, archive_texts, ai_usage, changes)
        skipped_set = set(matched.skipped)
        matched.skipped = [i for i in matched.skipped if i not in taken]
        for node_id, changed in taken.items():
            if not changed:
                continue
            if node_id in skipped_set:
                taken_updated_skipped += 1
            else:
                taken_updated_other += 1
    matched_updated = (
        matched.apply(ai_usage, changes=changes) if settings_to_matched else 0)
    nodes_updated = (claimed_updated + matched_updated
                     + taken_updated_skipped + taken_updated_other)
    nodes_skipped -= claimed_updated + matched_updated + taken_updated_skipped
    db.session.commit()
    if on_progress:
        on_progress(total)

    thread_count = 1 if import_type == 'single_thread' else nodes_created

    profile_update_task_id, profile_waits, rebuild_question = (
        _profile_after_import(user_id, changes))

    return {
        "message": "Import successful",
        "nodes_created": nodes_created,
        "thread_count": thread_count,
        "profile_update_task_id": profile_update_task_id,
        "profile_waits_for_imports": profile_waits,
        "ask_profile_rebuild": rebuild_question,
        "ask_both_providers": _ask_both_providers(
            user_id, ai_usage, changes.added),
        "created": nodes_created,
        "skipped": nodes_skipped,
        "empty": nodes_empty,
        "too_long": nodes_too_long,
        "restored": nodes_restored,
        "updated": nodes_updated,
        # Tweets of this import fetched through the X API that stay at
        # Chat although the import asked for Train (#689): the result
        # screen says why.
        "kept_from_train": kept_from_train + _x_api_skipped(
            skipped_alive_ids, ai_usage),
    }


def _maybe_update_profile_after_import(user_id, earliest_ts, imported_tokens):
    """The hand-off for an account that gets profiles (a Voice Mode plan),
    by user id. Best-effort."""
    try:
        user_obj = User.query.get(user_id)
        if not user_obj or not user_obj.on_paid_plan:
            return None
        return _hand_off_profile_update_after_import(
            user_obj, earliest_ts, imported_tokens)
    except Exception as e:
        current_app.logger.warning(
            "Auto-trigger profile update failed: %s", describe_exception(e)
        )
    return None


def _profile_after_import(user_id, changes):
    """The profile's part of an import's result, from what the import
    changed in the writing the profile reads (``changes``, #625).

    - Entries entered it (created or restored for AI to read, or moved
      from None to Chat or Train): the hand-off, dated from the oldest of
      them, so the profile is rebuilt from that place in the user's whole
      history on and keeps what comes before it.
    - Entries only left it (Chat or Train to None): no rebuild on its own
      (Peter, 2026-11-11); the result asks the user whether to rebuild
      (``_profile_rebuild_question``).
    - Nothing changed (an archive imported again as it was): no profile
      work at all.

    One import has one AI usage, so its changes either all enter or all
    leave. Returns (profile_update_task_id, profile_waits_for_imports,
    ask_profile_rebuild)."""
    if changes.added:
        task_id = _maybe_update_profile_after_import(
            user_id, changes.earliest, changes.tokens)
        return task_id, _profile_waits_for_imports(user_id), None
    if changes.removed:
        return None, False, _profile_rebuild_question(user_id, changes)
    return None, False, None


# The rebuild question's answer is accepted for this long after the import
# (#625): a heuristic, long enough for a result left open in a tab or
# opened from a background import later, short enough that an old answer
# does not start a rebuild long after the user has moved on.
PROFILE_REBUILD_QUESTION_MAX_AGE = 7 * 24 * 3600
_PROFILE_REBUILD_SALT = "import-profile-rebuild"


def _rebuild_signer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def _profile_rebuild_question(user_id, changes):
    """The question an import asks after it set entries already in Loore
    to None (#625; Peter, 2026-11-11: "in that case we should ask the user
    whether to rebuild the profile, explaining that the import data are
    possibly included in their current profile (not necessarily ...)").

    Asked only where the answer can change something: the account gets
    profiles (a Voice Mode plan) and allows AI (no profile job runs for an
    account set to None), and the profile in use covers writing up to the
    oldest of those entries or later, so it may have read them. A profile
    that ends before them never read them, and a profile written by hand
    covers no writing.

    The question gets an id, stored on the user
    (``User.profile_rebuild_offer_id``): the answer is accepted once
    (``rebuild_profile_after_import``), and a newer import's question
    replaces an open one.

    Returns ``{"token", "entries"}`` (``token`` is what the answer sends
    back, signed: the user, the question's id, when it was asked and the
    oldest entry's date; ``entries`` how many entries left what AI reads),
    or None. Best-effort: None on any error."""
    try:
        import secrets
        from backend.utils.privacy import account_allows_ai
        from backend.utils.profile_versions import current_profile_query
        asked_at = datetime.utcnow()   # before the profile in use is read
        user = db.session.get(User, user_id)
        if (user is None or changes.earliest is None
                or not user.on_paid_plan
                or not account_allows_ai(user)):
            return None
        in_use = current_profile_query(user_id).filter(
            UserProfile.ai_usage.in_(AI_ALLOWED)).first()
        cutoff = in_use.source_data_cutoff if in_use is not None else None
        if cutoff is None or cutoff < changes.earliest:
            return None
        question_id = secrets.token_hex(16)
        user.profile_rebuild_offer_id = question_id
        db.session.commit()
        token = _rebuild_signer().dumps(
            {"u": user_id, "q": question_id, "at": asked_at.isoformat(),
             "from": changes.earliest.isoformat()},
            salt=_PROFILE_REBUILD_SALT)
        return {"token": token, "entries": changes.removed}
    except Exception as e:
        db.session.rollback()
        current_app.logger.warning(
            "Profile rebuild question after import failed: %s",
            describe_exception(e))
        return None


@import_bp.route("/import/profile-rebuild", methods=["POST"])
@login_required
def rebuild_profile_after_import():
    """The user's yes to an import's rebuild question (#625,
    ``_profile_rebuild_question``). Body: ``{"token": "..."}`` from the
    import's result. The profile is rebuilt as after any import that
    changed entries: from the oldest of the entries the import set to
    None, in the user's whole history, on; what comes before stays.

    A no sends nothing, and closing the result without an answer starts
    nothing and records nothing.

    One question starts at most one rebuild (review of #625: each rebuild
    is billed). The question's id is cleared in the same UPDATE that
    checks it, so an answer sent again, or twice at once, finds it gone;
    a newer import's question has replaced it too. The yes then starts
    nothing either when a profile update is already pending or running
    (a rebuild flagged, a batch in flight, a profile task running), or a
    profile version was saved after the question was asked: the profile
    has moved on since. These answers are 200 ``{"status": "skipped",
    "message"}``, the message saying that no rebuild was started.

    Returns 202 ``{"status": "rebuilding", "profile_update_task_id",
    "profile_waits_for_imports"}``, 200 skipped as above, 400 when the
    question has expired or is not this user's, 409 when the account no
    longer gets profile builds."""
    from itsdangerous import BadSignature
    from backend.utils.privacy import account_allows_ai
    data = request.get_json(silent=True) or {}
    token = data.get("token")
    expired = jsonify({"error": "This question has expired. Your profile "
                                "stays as it is."}), 400
    if not isinstance(token, str) or not token:
        return expired
    try:
        payload = _rebuild_signer().loads(
            token, salt=_PROFILE_REBUILD_SALT,
            max_age=PROFILE_REBUILD_QUESTION_MAX_AGE)
        earliest = datetime.fromisoformat(payload["from"])
        asked_at = datetime.fromisoformat(payload["at"])
        question_id = payload["q"]
    except (BadSignature, KeyError, TypeError, ValueError):
        return expired
    if payload.get("u") != current_user.id or not question_id:
        return expired
    user = db.session.get(User, current_user.id)
    if (not user.on_paid_plan
            or not account_allows_ai(user)):
        return jsonify({"error": "Your account doesn't build a profile "
                                 "right now, so there is nothing to "
                                 "rebuild."}), 409

    def skipped(message):
        return jsonify({"status": "skipped", "message": message}), 200

    claimed = User.query.filter(
        User.id == user.id,
        User.profile_rebuild_offer_id == question_id,
    ).update({"profile_rebuild_offer_id": None}, synchronize_session=False)
    if claimed != 1:
        db.session.rollback()
        return skipped("This question has been answered already, so no "
                       "rebuild was started.")
    db.session.refresh(user)
    if _profile_update_under_way(user):
        db.session.commit()
        return skipped("Your profile is being updated right now, so no "
                       "second rebuild was started.")
    if UserProfile.query.filter(
            UserProfile.user_id == user.id,
            UserProfile.created_at > asked_at).first() is not None:
        db.session.commit()
        return skipped("Your profile has changed since this import, so no "
                       "rebuild was started.")
    try:
        task_id = _hand_off_profile_update_after_import(user, earliest, 0)
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        current_app.logger.warning(
            "Profile rebuild after import failed: %s", describe_exception(e))
        return jsonify({"error": "Couldn't start the rebuild. Please try "
                                 "again."}), 500
    return jsonify({
        "status": "rebuilding",
        "profile_update_task_id": task_id,
        "profile_waits_for_imports": _profile_waits_for_imports(user.id),
    }), 202


def _profile_update_under_way(user):
    """Whether a profile update of ``user``'s is pending or running: a
    rebuild from scratch is flagged, profile work is in the Batch queue
    (the chained steps or a window set's items), or a profile task holds
    the user's guard. Metadata only."""
    if (user.profile_needs_full_regen or user.profile_batch_pending
            or user.profile_generation_task_id):
        return True
    from backend.tasks.profile_windows import inflight_items
    return bool(inflight_items(user.id))


def _hand_off_profile_update_after_import(user_obj, earliest_ts, imported_tokens):
    """After an import, invalidate only the profile versions the imported
    data touches and regenerate the chain from there to the end, on the
    pipeline the account is on. Shared by every importer (Twitter,
    ChatGPT, Claude, markdown), and by the yes to an import's rebuild
    question. ``earliest_ts`` is the date of the oldest entry the import
    changed in the writing the profile reads (``_ProfileChanges``, #625),
    not of the oldest entry in the archive: an import that changed
    nothing does not get here.

    - Data older than a version's cutoff invalidates that version
      (``revert_profile_for_import``): the latest still-valid version
      becomes the tip again and the chain continues from it now. Older
      than the whole chain: a from-scratch build now.
    - Otherwise (data newer than the tip, or no profile yet) nothing is
      invalidated; the import is new data like any other, and the
      account's seeding gate decides — the provisional ladder for a first
      or provisional profile, the 80k incremental gate for a full one.
    - While window work of the user's is in the Batch queue or being
      rendered (a first build included), the date waits on the user and
      is applied once that work is collected (#639,
      ``exports.import_retip_waits``): the set in flight never sees the
      import, so it is re-tipped from the date afterwards instead of
      rebuilt from scratch, and a first build's windows cannot leave the
      import unread.

    Batch users (all of prod with ``PROFILE_USE_BATCH``) are never sent to
    the synchronous full-price task, and their build does not start at
    once (#598, Peter 2026-11-05): the import is marked, and the seed runs
    once no import has run and no entry has been written for
    MIN_INACTIVITY (30 minutes), so imports made one after another are
    read by one build. Sync users dispatch it directly. Returns a task id
    or None.

    The refusal backoff (utils/refusal_backoff.py) does not apply here: a
    build the import triggers runs even if the profile job is waiting or
    stopped after cut-off outputs (#368). An import that triggers no build
    leaves the backoff as it is."""
    from backend.tasks.exports import (
        import_retip_waits, revert_profile_for_import,
        maybe_trigger_profile_update, maybe_trigger_incremental_profile_update)
    from backend.tasks.profile_batch import (
        use_batch_for_user, seed_after_import)

    tip = UserProfile.query.filter(
        UserProfile.user_id == user_obj.id,
        UserProfile.generation_type != 'integration'
    ).order_by(UserProfile.created_at.desc()).first()
    action = "none"
    # A first build in flight has no version yet, and its windows are
    # still read before the import (#639): the date waits for them too.
    if tip is not None or (earliest_ts is not None
                           and import_retip_waits(user_obj)):
        action, _version = revert_profile_for_import(user_obj.id, earliest_ts)
        db.session.commit()

    if use_batch_for_user(user_obj, current_app.config):
        current_app.logger.info(
            f"User {user_obj.id}: import ({imported_tokens} tokens) handed "
            f"to the batch profile pipeline ({action}); seeding once the "
            f"imports stop")
        # An import skips the refusal backoff (wait and stop): it is new
        # input, so a build it triggers runs (voice review, 2026-10-01).
        # The seed's own gates still decide whether it does.
        seed_after_import(user_obj)
        return None
    if action == "deferred":
        # The run in flight is collected first; the date is applied then.
        return None
    if action == "none":
        return maybe_trigger_incremental_profile_update(
            user_obj, ignore_backoff=True)
    return maybe_trigger_profile_update(
        user_obj.id, force_full_regen=(action == "full"))


def _ask_both_providers(user_id, ai_usage, added):
    """Whether the import's result asks the both-providers question (#599,
    profile_providers.ask_after_import): an import that added entries AI
    may read (created, restored, or moved from None: ``_ProfileChanges
    .added``, #625), for a user who never answered or said no at least 30
    days ago. Never a user who said yes."""
    from backend.utils.profile_providers import ask_after_import
    if not added:
        return False
    return ask_after_import(db.session.get(User, user_id), ai_usage, added)


def _profile_waits_for_imports(user_id):
    """Whether the import's result tells the user that their profile is
    built once their imports stop (#598): the batch hand-off marked this
    import, and the seeder's other gates would build. Evaluating them sets
    the regen flag for a due ladder build, as the seed would. An import
    whose date waits for the profile work in flight (#639) is built from
    once that work is in and the imports have stopped, so it says so too.
    Best-effort: False on any error."""
    from backend.tasks.profile_batch import _should_seed, use_batch_for_user
    try:
        user = db.session.get(User, user_id)
        if (user is None or user.profile_import_quiet_from is None
                or not user.on_paid_plan
                or not use_batch_for_user(user, current_app.config)):
            return False
        if user.profile_import_retip_from is not None:
            return True
        return bool(_should_seed(user, ignore_backoff=True))
    except Exception as e:
        db.session.rollback()
        current_app.logger.warning(
            "Profile wait check after import failed: %s",
            describe_exception(e))
        return False


def _tweet_source_key(tweet_data):
    """twitter:<id_str>; content hash when id_str is absent."""
    id_str = tweet_data.get('id_str', '')
    if id_str:
        return f"twitter:{id_str}"
    return _generic_source_key(
        "twitter",
        tweet_data.get('created_at', ''),
        tweet_data.get('full_text', ''),
    )


@import_bp.route("/import/twitter/confirm", methods=["POST"])
@login_required
def confirm_twitter_import():
    """
    Start creating nodes from an analyzed Twitter archive.

    Request body:
        {
            "import_token": "...",       # from /import/twitter/analyze
            "import_type": "single_thread" | "separate_nodes",
            "include_replies": true | false,
            "privacy_level": "private",
            "ai_usage": "chat",  # default: the account's AI usage
            "on_deleted": "restore" | "skip"   # after a 409
        }

    Node creation runs in a Celery task; poll
    GET /import/status/<task_id> for progress and the final result.

    One X archive import per account is queued or running at a time
    (twitter_archive.IMPORT_LOCK_KEY): a confirm of the same archive
    meanwhile answers with that job's id (202, "already_running"), one of
    another archive 409 "import_running".

    Returns 202 {"task_id": "...", "total": N}.
    """
    return _confirm_tweet_stash(source=None)


# The confirm's answer when the analyzed tweets are gone (the stash is
# swept after a day, or replaced by a newer analyze).
_ARCHIVE_EXPIRED_MESSAGE = (
    "Import data expired — please upload the archive again.")


def _confirm_tweet_stash(source):
    """The confirm of analyzed tweets: the person's own X archive upload
    (*source* None) or their own tweets fetched from the Community Archive
    (*source* own_tweets.STASH_SOURCE). A stash is confirmed only by the
    route of its own source; the job reads the entries' provenance from
    the stash itself (twitter_archive.stash_source).

    The fetched tweets always include replies (Peter, 2026-12-18): the
    body's ``include_replies`` is read for an upload only, so an app that
    still sends false for a fetch imports the replies all the same."""
    from backend.utils import own_tweets, run_locks
    from backend.utils import twitter_archive as ta

    data = request.get_json(silent=True)

    if not data or not isinstance(data, dict):
        return jsonify({"error": "No data provided"}), 400

    import_type = data.get('import_type', 'separate_nodes')
    include_replies = (source == own_tweets.STASH_SOURCE
                       or bool(data.get('include_replies', False)))
    privacy_level, refusal = _import_privacy(data)
    if refusal:
        return refusal
    ai_usage = _requested_ai_usage(data)
    on_deleted = data.get('on_deleted')
    invalid = _invalid_settings(ai_usage)
    if invalid:
        return invalid

    token = data.get('import_token')
    path = ta.stash_path(current_user.id,
                         token if isinstance(token, str) else None)
    if (path is None or not path.exists()
            or ta.stash_source(path) != source):
        return jsonify({"error": (
            own_tweets.EXPIRED_MESSAGE if source == own_tweets.STASH_SOURCE
            else _ARCHIVE_EXPIRED_MESSAGE)}), 400

    if import_type not in ['single_thread', 'separate_nodes']:
        return jsonify({
            "error": "Invalid import_type. "
                     "Must be 'single_thread' or 'separate_nodes'"
        }), 400

    running = ta.running_import(current_user.id)
    if running and ta.import_job_over(current_user.id, running):
        # Its job ended or was stopped without freeing the key (a deploy).
        ta.free_import_key(current_user.id, running)
        running = None
    if running:
        return _running_twitter_import_response(running, token, path)

    _, deleted_keys = _load_source_key_index(current_user.id)
    conflict = _deleted_match_response(
        (_tweet_source_key(t) for t in ta.stash_iter(path)
         if include_replies or not t.get('is_reply', False)),
        deleted_keys, on_deleted,
    )
    if conflict:
        return conflict

    from backend.utils.task_owner import record_task_owner
    task_id = str(uuid.uuid4())
    lock = run_locks.RunLock(ta.import_lock_key(current_user.id),
                             ta.import_lock_token(task_id, token),
                             ta.IMPORT_QUEUED_TTL)
    if not lock.acquire():  # another confirm got there first
        running = ta.running_import(current_user.id)
        if running:
            return _running_twitter_import_response(running, token, path)
        return jsonify({"error": IMPORT_RUNNING_MESSAGE,
                        "code": "import_running"}), 409
    options = {
        "import_type": import_type,
        "include_replies": include_replies,
        "privacy_level": privacy_level,
        "ai_usage": ai_usage,
        "on_deleted": on_deleted,
    }
    if source is not None:
        # The words of the job's own failures; the entries' provenance
        # comes from the stash.
        options["source"] = source
    try:
        _dispatch_twitter_import(current_user.id, token, task_id, options)
    except Exception as e:
        lock.release()
        current_app.logger.exception(
            "Could not queue the Twitter import: %s", describe_exception(e))
        return jsonify({
            "error": "Could not start the import. Please try again."
        }), 500
    # /import/status answers for this task id to this user only.
    record_task_owner(task_id, current_user.id, current_app.config)
    return jsonify({
        "task_id": task_id,
        "status": "queued",
        "total": ta.stash_count(path),
    }), 202


def _dispatch_twitter_import(user_id, token, task_id, options):
    """Queue the X archive import under *task_id*, the id its key names."""
    from backend.tasks.imports import import_twitter_archive
    import_twitter_archive.apply_async(
        args=(user_id, token, options), task_id=task_id)


def _running_twitter_import_response(running, token, path):
    """A confirm while this account's X archive import is queued or
    running: the same archive answers with that job's id (a second
    press, a retry after a lost connection); another is refused."""
    from backend.utils import twitter_archive as ta
    if running["token"] == token:
        return jsonify({
            "task_id": running["task_id"], "status": "running",
            "total": ta.stash_count(path), "already_running": True,
        }), 202
    return jsonify({
        "error": IMPORT_RUNNING_MESSAGE, "code": "import_running",
        "task_id": running["task_id"],
    }), 409


@import_bp.route("/import/community-archive/analyze", methods=["POST"])
@login_required
def analyze_own_community_archive():
    """Fetch the person's own tweets from the Community Archive for the
    import (A.184, utils/own_tweets): the step that the X archive's upload
    and analyze are for a file.

    Takes no input. The X account is the one Loore knows is the person's
    (own_tweets.verified_x_account), read from the account; nothing in the
    request names a handle or an id, so nobody can bring in someone else's
    tweets as their own writing.

    The fetch runs in the background; poll GET /import/status/<task_id>.
    Completed, its result is the confirm dialog's numbers, as
    /import/twitter/analyze answers, with "import_token", "handle",
    "new_count", "held_count", "in_loore_count", "prefill_count",
    "withheld_count", "stopped", "capped" and "max_tweets"
    (own_tweets.analyze); failed, its error is a sentence
    for the person. Confirm with POST /import/community-archive/confirm
    (the X archive confirm's body; replies are always imported).

    One fetch per account at a time: a second press while one is queued
    or running answers 202 with that fetch's task id ("already_running").
    Counted with the References page's fetches against
    CA_FETCHES_PER_DAY (429 "too_many_fetches"). 400 "no_x_account" when
    Loore knows no X account of the person's.

    Returns 202 {"task_id", "status": "queued", "handle"}."""
    from backend.routes.external import (
        CA_FETCH_BEAT_SECONDS, CA_FETCH_COUNT_KEY, CA_FETCH_QUEUED_TTL,
        CA_FETCH_RUNNING_TTL, CA_FETCHES_PER_DAY, CA_FETCHES_PER_DAY_MESSAGE)
    from backend.utils import own_tweets
    from backend.utils.task_owner import record_task_owner

    account = own_tweets.verified_x_account(current_user)
    if account is None:
        return jsonify({"error": own_tweets.NO_X_ACCOUNT_MESSAGE,
                        "code": "no_x_account"}), 400
    key = own_tweets.lock_key(current_user.id)
    held = run_locks.holder(key)
    if held and run_locks.job_over(key, held, CA_FETCH_RUNNING_TTL,
                                   3 * CA_FETCH_BEAT_SECONDS):
        # Its job ended or was stopped without freeing it (a deploy).
        run_locks.free_if_held_by(key, held)
        held = None
    if held:
        return jsonify({"task_id": held, "status": "running",
                        "handle": account["handle"],
                        "already_running": True}), 202
    started = run_locks.count(
        CA_FETCH_COUNT_KEY.format(user_id=current_user.id), 24 * 3600)
    if started is not None and started > CA_FETCHES_PER_DAY:
        return jsonify({"error": CA_FETCHES_PER_DAY_MESSAGE,
                        "code": "too_many_fetches"}), 429

    task_id = str(uuid.uuid4())
    lock = run_locks.RunLock(key, task_id, CA_FETCH_QUEUED_TTL)
    if not lock.acquire():  # another press got there first
        held = run_locks.holder(key)
        return jsonify({"task_id": held, "status": "running",
                        "handle": account["handle"],
                        "already_running": True}), 202
    try:
        from backend.tasks.imports import analyze_own_community_archive \
            as fetch_task
        fetch_task.apply_async(args=(current_user.id,), task_id=task_id)
    except Exception as e:
        lock.release()
        current_app.logger.exception(
            "Could not queue the own Community Archive fetch: %s",
            describe_exception(e))
        return jsonify({"error": "Could not start the fetch. Please try "
                                 "again."}), 500
    # /import/status answers for this task id to this user only.
    record_task_owner(task_id, current_user.id, current_app.config)
    return jsonify({"task_id": task_id, "status": "queued",
                    "handle": account["handle"]}), 202


@import_bp.route("/import/community-archive/confirm", methods=["POST"])
@login_required
def confirm_own_community_archive():
    """Import the tweets /import/community-archive/analyze fetched, as the
    person's own entries: the body, the checks, the job and its result are
    the X archive confirm's (/import/twitter/confirm), except that replies
    are always imported (``include_replies`` in the body is not read), and
    the entries get provenance import_ca. Only a stash that fetch wrote is
    taken."""
    from backend.utils import own_tweets
    return _confirm_tweet_stash(source=own_tweets.STASH_SOURCE)


@import_bp.route("/import/status/<task_id>", methods=["GET"])
@login_required
def import_status(task_id):
    """Progress of a background import task.

    {"status": "queued" | "running" | "completed" | "failed",
     "done": N, "total": N, "result": {...} | null, "error": str | null}

    Answers for the caller's own import only: the task's meta carries
    the owning user_id while it runs and once it succeeds, and the
    confirm request recorded the owner (utils/task_owner), which also
    covers a failure. Anyone else's task id reads as "queued" forever.
    A failure says only text written for the user, else "Import failed".
    """
    from backend.celery_app import celery
    from backend.utils.task_owner import failure_text, task_owned_by

    task = celery.AsyncResult(task_id)
    info = task.info if isinstance(task.info, dict) else {}
    mine = (info.get("user_id") == current_user.id
            or task_owned_by(task_id, current_user.id, current_app.config))
    if not mine:
        return jsonify({"task_id": task_id, "status": "queued",
                        "done": 0, "total": None, "result": None,
                        "error": None}), 200

    if task.state == "PROGRESS":
        return jsonify({"task_id": task_id, "status": "running",
                        "done": info.get("done", 0),
                        "total": info.get("total"),
                        "result": None, "error": None}), 200
    if task.state == "SUCCESS":
        return jsonify({"task_id": task_id, "status": "completed",
                        "done": info.get("total"), "total": info.get("total"),
                        "result": {k: v for k, v in info.items() if k != "user_id"},
                        "error": None}), 200
    if task.state == "FAILURE":
        return jsonify({"task_id": task_id, "status": "failed",
                        "done": 0, "total": None, "result": None,
                        "error": failure_text(task.info, "Import failed")}), 200
    return jsonify({"task_id": task_id, "status": "queued",
                    "done": 0, "total": None, "result": None,
                    "error": None}), 200


def _str_parent(entry):
    parent = entry.get('parent')
    return parent if isinstance(parent, str) and parent else None


def _chatgpt_thread_ids(mapping, current_node=None):
    """
    Node ids of a ChatGPT conversation's main thread, root first.

    The main thread is the path from the root to ``current_node``: the
    branch the user last saw in ChatGPT, which after an edited message
    or a regenerated reply is not the first child. Without a usable
    current_node, walk from the root following the first child.
    """
    # A non-string current_node or parent is treated as absent.
    if not isinstance(current_node, str):
        current_node = None
    if current_node in mapping:
        path = []
        visited = set()
        node_id = current_node
        while node_id in mapping and node_id not in visited:
            visited.add(node_id)
            path.append(node_id)
            parent = mapping[node_id].get('parent')
            node_id = parent if isinstance(parent, str) else None
        return path[::-1]

    # Find the root node (no parent)
    root_id = None
    for node_id, entry in mapping.items():
        if not _str_parent(entry):
            root_id = node_id
            break

    if not root_id:
        return []

    # Exports since Oct 2026 drop each node's 'children' list; derive
    # it from the parent pointers, in mapping order.
    derived_children = {}
    for node_id, entry in mapping.items():
        if _str_parent(entry):
            derived_children.setdefault(entry['parent'], []).append(node_id)

    path = []
    current = root_id
    visited = set()

    while current and current not in visited:
        visited.add(current)
        entry = mapping.get(current)
        if not entry:
            break
        path.append(current)
        children = entry.get('children')
        if children is None:
            children = derived_children.get(current, [])
        current = children[0] if children else None

    return path


def _chatgpt_part_text(part):
    """Text of one message part: string parts, and the transcript of a
    voice-mode turn (an "audio_transcription" dict part), as plain text.
    Other dict parts (images, audio pointers) give ''. To mark spoken
    turns, change the transcription return value here."""
    if isinstance(part, str):
        return part
    if (isinstance(part, dict)
            and part.get('content_type') == 'audio_transcription'
            and isinstance(part.get('text'), str)):
        return part['text']
    return ''


def _linearize_chatgpt_messages(mapping, current_node=None):
    """
    Walk the ChatGPT conversation graph along its main thread (see
    _chatgpt_thread_ids).
    Returns a list of message dicts with text, role, created_at, model.
    """
    messages = []

    for current in _chatgpt_thread_ids(mapping, current_node):
        entry = mapping[current]

        msg = entry.get('message')
        if msg:
            role = msg.get('author', {}).get('role', '')
            if role in ('user', 'assistant'):
                parts = msg.get('content', {}).get('parts', [])
                text = '\n'.join(
                    _chatgpt_part_text(p) for p in parts
                    if _chatgpt_part_text(p)
                ).strip()
                if text:
                    create_time = msg.get('create_time')
                    model = (
                        msg.get('metadata', {}).get(
                            'model_slug', ''
                        )
                    )

                    msg_created_at = None
                    if create_time:
                        try:
                            msg_created_at = datetime.utcfromtimestamp(
                                float(create_time)
                            ).isoformat()
                        except (ValueError, TypeError, OSError):
                            pass

                    messages.append({
                        "text": text,
                        "role": role,
                        "created_at": msg_created_at or '',
                        "model": model,
                        # Stable per-message id from the export graph.
                        # Survives analyze->confirm so re-imports dedup
                        # on the original ChatGPT message identity.
                        "mapping_id": current,
                    })

    return messages


@import_bp.route("/import/chatgpt/analyze", methods=["POST"])
@body_limit(UPLOAD_MAX_BODY_BYTES)
@login_required
def analyze_chatgpt_import():
    """
    Analyze a ChatGPT conversations.json file.

    The client extracts conversations.json from the ChatGPT export zip
    in the browser and uploads only that file, so the full (multi-GB)
    export with images/audio never has to traverse the network.

    Expects:
        - multipart/form-data with 'conversations_file' field containing
          the conversations.json extracted from a ChatGPT data export;
          exports since Oct 2026 split it into conversations-000.json,
          conversations-001.json, ..., sent as one part each

    The analyzed conversations stay on the server, encrypted
    (utils/conversation_stash.py); the confirm step names them by
    ``import_token``. Each stashed conversation is {"name",
    "created_at", "default_model", "messages": [{"text", "role",
    "created_at", "model", "mapping_id", "token_count"}],
    "message_count", "token_count"}.

    Returns:
        {
            "import_token": "...",
            "total_conversations": N,
            "total_messages": N,
            "total_tokens": N,
            "total_size": N,
            "notices": [...]
        }
    """
    if 'conversations_file' not in request.files:
        return jsonify({"error": "No conversations_file provided"}), 400

    conv_files = request.files.getlist('conversations_file')

    if any(f.filename == '' for f in conv_files):
        return jsonify({"error": "No file selected"}), 400

    try:
        raw_conversations, notices, size_bytes = _load_chatgpt_parts(
            conv_files)

        conversations = []
        total_messages = 0
        total_tokens = 0
        total_size = 0

        for conv, messages in raw_conversations:
            conv_token_count = 0
            for msg in messages:
                token_count = approximate_token_count(msg['text'])
                msg['token_count'] = token_count
                conv_token_count += token_count
                total_size += len(msg['text'].encode('utf-8'))

            conv_created_at = ''
            create_time = conv.get('create_time')
            if create_time:
                try:
                    conv_created_at = datetime.utcfromtimestamp(
                        float(create_time)
                    ).isoformat()
                except (ValueError, TypeError, OSError):
                    pass

            default_model = conv.get('default_model_slug', '')

            conversations.append({
                "name": conv.get('title', ''),
                "created_at": conv_created_at,
                "default_model": default_model,
                "messages": messages,
                "message_count": len(messages),
                "token_count": conv_token_count,
            })

            total_messages += len(messages)
            total_tokens += conv_token_count

        roles = _role_counts("chatgpt", conversations)
        _log_analyzed_import("ChatGPT", size_bytes, len(conv_files),
                             conversations, roles)
        if not conversations:
            error = "No conversations with messages found in the export."
            if notices:
                error = " ".join([error] + notices)
            return jsonify({"error": error, "notices": notices}), 400

        del raw_conversations  # the raw export; only the analysis is kept
        token = _stash_conversations(
            current_user.id, "chatgpt", conversations, total_messages,
            roles=roles)

        return jsonify({
            "import_token": token,
            "total_conversations": len(conversations),
            "total_messages": total_messages,
            "total_tokens": total_tokens,
            "total_size": total_size,
            "notices": notices,
        }), 200

    except UnicodeDecodeError:
        return jsonify({
            "error": "conversations.json is not valid UTF-8 text"
        }), 400
    except json.JSONDecodeError:
        return jsonify({
            "error": "conversations.json is not valid JSON"
        }), 400
    except Exception as e:
        current_app.logger.exception(
            "Error analyzing ChatGPT import: %s", describe_exception(e))
        return jsonify({
            "error": "Failed to analyze ChatGPT export"
        }), 500


@import_bp.route("/import/chatgpt/confirm", methods=["POST"])
@login_required
def confirm_chatgpt_import():
    """Start importing an analyzed ChatGPT export in the background.

    Request body:
        {
            "import_token": "...",            # from /import/chatgpt/analyze
            "privacy_level": "private",
            "ai_usage": "chat",  # default: the account's AI usage
            "on_deleted": "restore" | "skip"  # after a 409
        }

    Returns 202 {"task_id": "...", "status": "queued", "total": N}; poll
    GET /import/status/<task_id>. See _confirm_conversation_import.
    """
    return _confirm_conversation_import("chatgpt")


# ── ChatGPT / Claude: background import from the server-side stash ────────
#
# Analyze stashes the analyzed conversations (utils/conversation_stash.py)
# and returns a token; confirm checks the token and starts the Celery task
# backend.tasks.chat_imports.import_conversations, which runs
# run_conversation_import. The client polls /import/status/<task_id>, as
# for a Twitter import.

# HEURISTIC: messages per commit (same size as the Twitter import's
# chunks). Every message with text counts: a new node (each part of a
# split one), a skip, a restore. A commit happens at the first
# conversation boundary after this many, so a resumed run starts at a
# whole conversation, and a re-import that only skips or changes
# settings is checkpointed too. Each committed chunk gets a fresh data
# key: one KMS call per chunk.
CONVERSATION_BATCH_SIZE = 500
# HEURISTIC: the job reports progress at most this often (seconds).
CONVERSATION_PROGRESS_INTERVAL = 1.0

IMPORT_EXPIRED_MESSAGE = (
    "Import data expired — please upload the export again.")
IMPORT_OUTDATED_CLIENT_MESSAGE = (
    "This import needs the latest version of Loore. Reload the page (or "
    "update the app) and upload the export again.")
IMPORT_RUNNING_MESSAGE = (
    "Another import is still running. Wait until it finishes, then try "
    "again.")
IMPORT_SUPERSEDED_MESSAGE = (
    "This import was started again and continues there. Check your Log in "
    "a few minutes.")
IMPORT_STOPPED_MESSAGE = (
    "The import stopped several times before it could finish. Press "
    "Confirm Import again to continue where it stopped.")


def _parse_chatgpt_ts(raw_ts):
    return datetime.fromisoformat(raw_ts)


def _parse_claude_ts(raw_ts):
    return datetime.fromisoformat(
        raw_ts.replace('Z', '+00:00')).replace(tzinfo=None)


# What differs between the two chat importers; everything else is shared.
_CONVERSATION_SOURCES = {
    "chatgpt": {
        "llm_username": "chatgpt",
        "llm_twitter_id": "llm-chatgpt",
        "role_field": "role",
        "default_role": "user",
        "msg_key": _chatgpt_msg_key,
        "parse_ts": _parse_chatgpt_ts,
        "origin": "chatgpt",
        # The model slug of the reply, else the platform name.
        "llm_model": lambda msg: msg.get('model', '') or "chatgpt",
    },
    "claude": {
        "llm_username": "claude-web",
        "llm_twitter_id": "llm-claude-web",
        "role_field": "sender",
        "default_role": "human",
        "msg_key": _claude_msg_key,
        "parse_ts": _parse_claude_ts,
        "origin": "claude",
        "llm_model": lambda msg: "claude-web",
    },
}


def _stash_conversations(user_id, source, conversations, total_messages,
                         roles=None):
    """Sort analyzed conversations into import order (oldest first, as
    the confirm step always did) and stash them, with the per-role
    counts (_role_counts) in the header; returns the token."""
    from backend.utils import conversation_stash as cs
    conversations = sorted(conversations,
                           key=lambda c: c.get('created_at', ''))
    msg_key = _CONVERSATION_SOURCES[source]["msg_key"]
    keys = [msg_key(m) for conv in conversations
            for m in conv.get('messages', []) if m.get('text')]
    if roles is None:
        roles = _role_counts(source, conversations)
    return cs.write_stash(user_id, source, conversations, keys,
                          total_messages, roles=roles)


def _load_deleted_source_keys(user_id):
    """The source keys of this user's soft-deleted imported nodes (the
    deleted half of _load_source_key_index, for the confirm check)."""
    rows = db.session.query(Node.source_key).filter(
        Node.human_owner_id == user_id,
        Node.source_key.isnot(None),
        Node.deleted_at.isnot(None),
    )
    return {key for (key,) in rows}


def _dispatch_conversation_import(user_id, token, task_id, options):
    """Queue the import task under *task_id* (tests run it inline)."""
    from backend.tasks.chat_imports import import_conversations
    import_conversations.apply_async(
        args=(user_id, token, options), task_id=task_id)


def _running_import_response(lock, token, total):
    """A confirm while this user's conversation import runs: the same
    import answers with the running job's id (a second press, a retry
    after a lost connection); a different one is refused."""
    if lock.get("token") == token:
        return jsonify({
            "task_id": lock["task_id"], "status": "running",
            "total": total, "already_running": True,
        }), 202
    return jsonify({
        "error": IMPORT_RUNNING_MESSAGE, "code": "import_running",
        "task_id": lock["task_id"],
    }), 409


def _confirm_conversation_import(source):
    """Confirm for the ChatGPT and Claude importers.

    Checks the stash token, allows one running conversation import per
    user (a second confirm of the same import gets the running job's
    id), asks about previously deleted content (409, as before), then
    queues the job. Returns 202 {"task_id", "status", "total"}, where
    total counts messages.
    """
    import uuid
    from backend.utils import conversation_stash as cs
    from backend.utils.task_owner import record_task_owner

    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "No data provided"}), 400

    token = data.get('import_token')
    if not token:
        # A page or app from before the background import posts the
        # conversations themselves.
        return jsonify({"error": IMPORT_OUTDATED_CLIENT_MESSAGE}), 400

    privacy_level, refusal = _import_privacy(data)
    if refusal:
        return refusal
    ai_usage = _requested_ai_usage(data)
    on_deleted = data.get('on_deleted')
    invalid = _invalid_settings(ai_usage)
    if invalid:
        return invalid

    path = cs.stash_path(current_user.id, token)
    try:
        header = cs.read_header(path) if path and cs.is_fresh(path) else None
    except (OSError, cs.StashError):
        header = None
    if header is None or header.get("source") != source:
        return jsonify({"error": IMPORT_EXPIRED_MESSAGE}), 400
    total = header.get("messages", 0)

    running = cs.running_job(current_user.id)
    if running:
        return _running_import_response(running, token, total)

    try:
        conflict = _deleted_match_response(
            cs.read_keys(path), _load_deleted_source_keys(current_user.id),
            on_deleted,
        )
    except (OSError, cs.StashError):
        return jsonify({"error": IMPORT_EXPIRED_MESSAGE}), 400
    if conflict:
        return conflict

    task_id = str(uuid.uuid4())
    options = {
        "privacy_level": privacy_level,
        "ai_usage": ai_usage,
        "on_deleted": on_deleted,
    }
    acquired, holder = cs.acquire_lock(current_user.id, task_id, token,
                                       source, options)
    if not acquired:
        if holder:  # another confirm got there first
            return _running_import_response(holder, token, total)
        return jsonify({"error": IMPORT_RUNNING_MESSAGE}), 409
    try:
        _dispatch_conversation_import(current_user.id, token, task_id, options)
    except Exception as e:
        cs.release_lock(current_user.id, task_id)
        current_app.logger.exception(
            "Could not queue the %s import: %s", source, describe_exception(e))
        return jsonify({
            "error": "Could not start the import. Please try again."
        }), 500
    # /import/status answers for this task id to this user only.
    record_task_owner(task_id, current_user.id, current_app.config)
    return jsonify({"task_id": task_id, "status": "queued",
                    "total": total}), 202


class _ChunkDataKey:
    """One data key (encryption.new_dek) per committed chunk of nodes:
    one KMS call per chunk instead of one per node. Made on first use,
    so a public import, or a chunk of only skipped messages, makes
    none."""
    _UNSET = object()

    def __init__(self, privacy_level):
        self._public = privacy_level == "public"
        self._dek = self._UNSET

    def get(self):
        if self._public:
            return None
        if self._dek is self._UNSET:
            from backend.utils.encryption import new_dek
            self._dek = new_dek()  # None while encryption is off
        return self._dek

    def rotate(self):
        self._dek = self._UNSET


def _new_conversation_state(options):
    return {
        "options": options,
        "next_conv": 0,   # stash index of the next conversation to import
        "done": 0,        # messages processed (the progress count)
        "created": 0,
        "skipped": 0,     # includes the updated ones until the result
        "restored": 0,
        "updated": 0,
        "partly_updated": 0,  # items whose earlier entries kept theirs
        "thread_count": 0,
        # What the import changed in the writing the profile reads (#625,
        # _ProfileChanges.to_state).
        "profile_changed_from": None,
        "profile_changed_tokens": 0,
        "profile_added": 0,
        "profile_removed": 0,
    }


def _conversation_author(spec):
    """The synthetic account the assistant's messages of a chat import
    are stored under: found by its twitter_id ("llm-chatgpt", ...), which
    no person's account carries, never by username, which a person may
    hold. Made on the first import, under the source's username, or,
    when a person holds that name, under one with a "-", which the
    username rule gives to nobody."""
    llm_user = User.query.filter_by(twitter_id=spec["llm_twitter_id"]).first()
    if llm_user is None:
        username = spec["llm_username"]
        taken = User.query.filter(
            db.func.lower(User.username) == username.lower()).first()
        if taken is not None:
            username = f"{username}-import"
        llm_user = User(twitter_id=spec["llm_twitter_id"], username=username)
        db.session.add(llm_user)
        db.session.flush()
    return llm_user


def create_conversation_nodes(user_id, source, conversations, privacy_level,
                              ai_usage, on_deleted, *, state=None,
                              batch_size=CONVERSATION_BATCH_SIZE,
                              on_commit=None, on_progress=None,
                              progress_interval=CONVERSATION_PROGRESS_INTERVAL):
    """Create the nodes of analyzed ChatGPT or Claude conversations: each
    conversation one thread, its messages chained in order. Runs in the
    background job (run_conversation_import); ``conversations`` yields
    (stash index, conversation) in import order.

    The rules are the confirm step's from before the background import:
    dedup on the per-message source key (a re-import skips what exists
    and chains new messages onto the existing copy), restore or skip
    soft-deleted matches per ``on_deleted``, and give already-imported
    nodes this import's privacy/AI-usage settings (``updated``).

    Commits at the first conversation boundary after ``batch_size``
    processed messages (new nodes, skips, restores) and then calls
    ``on_commit(state)``: ``state`` holds the next
    conversation and the counts so far, so a run that stops later can
    be continued from it. Calls ``on_progress(messages_done)`` at most
    every ``progress_interval`` seconds. Returns the final state.
    """
    _require_importable_privacy(privacy_level)
    import time
    spec = _CONVERSATION_SOURCES[source]
    state = dict(state) if state else _new_conversation_state(None)
    changes = _ProfileChanges.from_state(state, ai_usage)

    key_index, deleted_keys = _load_source_key_index(user_id)

    llm_user = _conversation_author(spec)

    data_key = _ChunkDataKey(privacy_level)
    matched = _Matched()  # keyed nodes skipped or restored (#638)
    since_commit = 0
    last_progress = time.monotonic()

    def commit():
        state["updated"] += matched.apply(ai_usage, changes=changes)
        state["partly_updated"] = (state.get("partly_updated", 0)
                                   + len(matched.partial))
        matched.partial.clear()
        changes.to_state(state)
        db.session.commit()
        data_key.rotate()
        if on_commit:
            on_commit(state)

    for index, conv in conversations:
        messages = conv.get('messages', [])
        conv_name = conv.get('name', '')

        parent_id = None
        conv_started_new_thread = False

        for i, msg in enumerate(messages):
            text = msg.get('text', '')
            role = msg.get(spec["role_field"], spec["default_role"])

            if not text:
                continue

            # Prepend conversation name as H1 to first message
            if i == 0 and conv_name:
                node_content = f"# {conv_name}\n\n{text}"
            else:
                node_content = text

            is_assistant = role == 'assistant'

            source_key = spec["msg_key"](msg)
            if source_key in key_index:
                # Chain the next new message onto the existing copy
                # so overlap re-imports extend the original thread.
                if (source_key in deleted_keys
                        and on_deleted == 'restore'):
                    restored = _restore_node(
                        key_index[source_key], node_content,
                        privacy_level, ai_usage,
                        provenance=PROVENANCE_ARCHIVE_UPLOAD,
                        dek=data_key.get())
                    changes.entry_added(restored.created_at,
                                        restored.token_count)
                    deleted_keys.discard(source_key)
                    state["restored"] += 1
                    matched.restore(restored.id, [node_content])
                else:
                    state["skipped"] += 1
                    matched.skip(key_index[source_key], [node_content])
                parent_id = key_index[source_key]
                since_commit += 1  # a skip or restore is work to checkpoint
                continue

            # Parse original timestamp from the export
            msg_created_at = None
            raw_ts = msg.get('created_at', '')
            if raw_ts:
                try:
                    msg_created_at = spec["parse_ts"](raw_ts)
                except (ValueError, TypeError, AttributeError):
                    pass

            # A node created without a parent starts a new thread;
            # nodes chained onto an existing copy extend an old one.
            if parent_id is None:
                conv_started_new_thread = True

            tip, created_count = _add_imported_message_nodes(
                user_id=llm_user.id if is_assistant else user_id,
                human_owner_id=user_id,
                parent_id=parent_id,
                node_type="llm" if is_assistant else "user",
                llm_model=spec["llm_model"](msg) if is_assistant else None,
                node_content=node_content,
                privacy_level=privacy_level,
                ai_usage=ai_usage,
                source_key=source_key,
                msg_created_at=msg_created_at,
                origin=spec["origin"],
                dek=data_key.get(),
            )
            changes.entry_added(msg_created_at, approximate_token_count(text))

            key_index[source_key] = tip.id
            parent_id = tip.id
            state["created"] += created_count
            since_commit += created_count

        if conv_started_new_thread:
            state["thread_count"] += 1
        state["done"] += len(messages)
        state["next_conv"] = index + 1

        if since_commit >= batch_size:
            commit()
            since_commit = 0
        if on_progress and (time.monotonic() - last_progress
                            >= progress_interval):
            last_progress = time.monotonic()
            on_progress(state["done"])

    commit()
    if on_progress:
        on_progress(state["done"])
    return state


def run_conversation_import(user_id, token, task_id, options, *,
                            on_progress=None, resumable=(),
                            batch_size=CONVERSATION_BATCH_SIZE):
    """The background ChatGPT/Claude import job: import the stash named
    by *token* for *user_id* with the confirm's *options*
    (privacy_level, ai_usage, on_deleted). Celery runs it
    (backend/tasks/chat_imports.py); tests call it directly.

    Resumable: the job state (utils/conversation_stash) records the next
    conversation and the counts after every commit, so a later run of
    the same import (the task run again after a deploy or a time limit,
    or the user confirming again after a failure) continues where the
    last commit left off; dedup keys skip anything a run created after
    its last saved state. A run with other settings than the saved
    state starts from the first conversation: dedup skips what exists
    and gives it the new settings, as any re-import does.

    *on_progress(done, total)* reports messages. Exceptions in
    *resumable* leave the lock in place (the task runs again); any
    other releases it and keeps the stash for a resume. On success the
    profile hand-off runs once (same rules as the confirm step had),
    the stash is deleted, and the result is returned (and kept in the
    state, so a repeated run of a finished job returns it again).

    The whole run holds the import's run guard: a second run of the
    same import at the same time raises conversation_stash.RunInProgress
    before it reads or changes anything (the task turns it into Ignore).
    A heartbeat thread keeps the user's lock fresh while the run's
    process lives (conversation_stash.keep_alive); when the process dies
    the lock goes stale, and the resume beat sends the task again
    (backend/tasks/chat_imports.resume_stalled_imports).
    """
    from backend.utils import conversation_stash as cs

    with cs.run_guard(user_id, token), cs.keep_alive(user_id, task_id):
        return _run_conversation_import(
            user_id, token, task_id, options, on_progress=on_progress,
            resumable=resumable, batch_size=batch_size)


def _run_conversation_import(user_id, token, task_id, options, *,
                             on_progress, resumable, batch_size):
    """run_conversation_import, inside the run guard."""
    from backend.utils import conversation_stash as cs
    from backend.utils.task_owner import UserFacingTaskError

    state = cs.read_state(user_id, token)
    if state and state.get("finished"):
        # A run that died between finishing and releasing its lock left
        # the lock behind; this run (the task sent again) frees it.
        cs.release_lock(user_id, task_id)
        return dict(state["result"])

    path = cs.stash_path(user_id, token)
    if path is None or not path.exists():
        cs.release_lock(user_id, task_id)
        raise UserFacingTaskError(IMPORT_EXPIRED_MESSAGE)
    header = cs.read_header(path)
    source = header["source"]
    total = header.get("messages", 0)

    claim = cs.claim_lock(user_id, task_id, token, source, options)
    if claim == cs.SUPERSEDED:
        # This run waited in the queue until its lock went stale, and a
        # new confirm started the import again: that run does the work.
        raise UserFacingTaskError(IMPORT_SUPERSEDED_MESSAGE)
    if claim == cs.STOPPED:
        # Runs of this task died again and again without saving a
        # commit: stop instead of running it over and over. The stash
        # and the saved place stay for a new confirm.
        current_app.logger.warning(
            "Conversation import %s for user %s stopped: its runs died "
            "more than %d times without progress", task_id, user_id,
            cs.MAX_CRASH_RESUMES)
        raise UserFacingTaskError(IMPORT_STOPPED_MESSAGE)
    cs.touch(path)

    if not state or state.get("options") != options:
        earlier = state
        state = _new_conversation_state(options)
        earlier_usage = ((earlier or {}).get("options") or {}).get("ai_usage")
        if earlier and ((earlier_usage in AI_ALLOWED)
                        == (options.get("ai_usage", "none") in AI_ALLOWED)):
            # The entries an earlier run of this import changed are in
            # Loore and were never handed to the profile (#625): this run
            # skips them as they are now, so they count here. Only when
            # both runs are on the same side of None: otherwise this run
            # moves those entries across it and counts them itself (Chat
            # to None then asks; review of #637).
            _ProfileChanges.from_state(earlier, earlier_usage).to_state(state)

    def save(st):
        cs.write_state(user_id, token, dict(st, task_id=task_id))
        cs.touch(path)
        cs.heartbeat(user_id, task_id)
        # A saved commit is progress: only deaths without one count.
        cs.clear_crashes(user_id, task_id)

    def progress(done):
        cs.heartbeat(user_id, task_id)
        if on_progress:
            on_progress(done, total)

    progress(state["done"])
    privacy_level, private_note = _queued_privacy(options)
    try:
        state = create_conversation_nodes(
            user_id, source,
            cs.iter_conversations(path, start=state["next_conv"]),
            privacy_level,
            options.get("ai_usage", "none"),
            options.get("on_deleted"),
            state=state, batch_size=batch_size,
            on_commit=save, on_progress=progress,
        )
    except resumable:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        cs.release_lock(user_id, task_id)
        raise

    changes = _ProfileChanges.from_state(state, options.get("ai_usage", "none"))
    profile_update_task_id, profile_waits, rebuild_question = (
        _profile_after_import(user_id, changes))

    result = {
        "message": "Import successful",
        "nodes_created": state["created"],
        "thread_count": state["thread_count"],
        "profile_update_task_id": profile_update_task_id,
        "profile_waits_for_imports": profile_waits,
        "ask_profile_rebuild": rebuild_question,
        "ask_both_providers": _ask_both_providers(
            user_id, options.get("ai_usage", "none"), changes.added),
        "created": state["created"],
        "skipped": state["skipped"] - state["updated"],
        "restored": state["restored"],
        "updated": state["updated"],
        "partly_updated": state.get("partly_updated", 0),
        "total": total,
    }
    if private_note:
        result["private_note"] = private_note
    roles = header.get("roles") or {}
    current_app.logger.info(
        "%s import job done: user_msgs=%s assistant_msgs=%s user_tokens=%s "
        "assistant_tokens=%s created=%d skipped=%d restored=%d updated=%d "
        "user_id=%s", "ChatGPT" if source == "chatgpt" else "Claude",
        roles.get("user_msgs"), roles.get("assistant_msgs"),
        roles.get("user_tokens"), roles.get("assistant_tokens"),
        result["created"], result["skipped"], result["restored"],
        result["updated"], user_id)
    cs.write_state(user_id, token,
                   {"finished": True, "result": result, "task_id": task_id})
    cs.delete_stash(user_id, token)
    cs.release_lock(user_id, task_id)
    return dict(result)
