"""Other entries about the same, after one was taken back (A.243,
SPEAKS_OF_IT_V1; docs/TAKING-BACK.md).

Somebody deletes an entry, or sets it to AI usage None, and the matter still
stands in other entries of theirs. The vectors search by meaning already keeps
(NodeEmbedding) are compared in the short time before the sweep
(tasks/embeddings) removes the ones of what was taken back. Nothing is sent to
a model or a provider, nothing is stored, and no text or match is logged.

Rules:
* Only after the fact: a node that is neither deleted nor at None has no
  answer, so this is no search for similar entries.
* Only the person's own nodes that Loore may still read, never what goes along
  with the taking back, nor what stands below the entry: the dialog has just
  asked about that. Withheld tweets of a pre-fill stay out (#662).
* Silent where the vectors cannot be relied on: the account is at None or
  keeps its writing from the embedding model's provider, the entry is newer
  than the last sweep, an entry was edited since, no limit is set.
* The words stay "seem to be about the same": the comparison can be wrong, and
  that nothing is found never means that nothing is there, so it isn't said.
"""
import re
from collections import Counter

from flask import current_app
from sqlalchemy import func, or_

from backend.extensions import db
from backend.models import Node, NodeContextArtifact, NodeEmbedding
from backend.utils.embeddings import (
    EMBEDDING_MODEL, rank_embeddings, unpack_vector)
from backend.utils.encryption import prefetch_deks
from backend.utils.privacy import (
    AI_ALLOWED, account_allows_ai, withheld_prefill_clauses)
from backend.utils.profile_providers import kept_from_embeddings
from backend.utils.public_html import plain_excerpt
from backend.utils.quotes import (
    EXT_QUOTE_PLACEHOLDER_PATTERN, QUOTE_PLACEHOLDER_PATTERN)
from backend.utils.thread_tree import subtree_rows, subtree_walk
from backend.utils.timefmt import iso_utc

# How many are shown at most; more are named as "more than".
MAX_SHOWN = 20
# A whole thread can be taken back at once: at most this many of its entries,
# the longest first, are compared (one scan of the person's vectors each).
MAX_COMPARED = 8
# A passage: an entry up to this length is shown whole.
PASSAGE_CHARS = 280


def limit():
    """The similarity from which an entry counts, or None. It has no value
    until it is measured on real vectors, and nothing is found without it."""
    value = current_app.config.get("SPEAKS_OF_IT_LIMIT")
    return value if value and value > 0 else None


def enabled():
    return bool(current_app.config.get("SPEAKS_OF_IT_V1", False))


def worth_asking(user):
    """Whether the client should ask after a taking back (part of the answer
    to the DELETE or PUT; the key is absent while the switch is off)."""
    return (enabled() and limit() is not None and account_allows_ai(user)
            and not kept_from_embeddings(user))


def _own(user_id):
    return or_(Node.user_id == user_id, Node.human_owner_id == user_id)


def _is_writing():
    """Not a session's instructions."""
    prompts = db.session.query(NodeContextArtifact.node_id).filter(
        NodeContextArtifact.artifact_type == "prompt")
    return [Node.prompt_key.is_(None), ~Node.id.in_(prompts)]


def is_taken_back(node):
    return node.deleted_at is not None or node.ai_usage not in AI_ALLOWED


def _below(node, user_id):
    return [row.id for row in subtree_rows(node.id, user_id)]


def _went_along(node, below, user_id):
    """The query of the nodes taken back in the same step: those of one
    deletion carry one time; replies set to None along with their entry are
    the ones below it at None."""
    if node.deleted_at is not None:
        same_step = Node.deleted_at == node.deleted_at
    else:
        same_step = Node.id.in_(below) & Node.ai_usage.notin_(AI_ALLOWED)
    return Node.query.filter(
        or_(Node.id == node.id, same_step), _own(user_id), *_is_writing())


def _vectors(node, below, user):
    """The vectors of what was taken back: of the person's own entries, and
    of a reply of Loore's when it is the one they chose."""
    rows = (
        db.session.query(NodeEmbedding.vector)
        .join(Node, Node.id == NodeEmbedding.node_id)
        .filter(
            Node.id.in_(_went_along(node, below, user.id)
                        .with_entities(Node.id)),
            or_(Node.id == node.id, Node.user_id == user.id),
            NodeEmbedding.user_id == user.id,
            NodeEmbedding.model == EMBEDDING_MODEL)
        .order_by((Node.id == node.id).desc(),
                  func.coalesce(Node.token_count, 0).desc(), Node.id)
        .limit(MAX_COMPARED))
    return [unpack_vector(row.vector) for row in rows]


def _readable(user_id):
    """The conditions on a node Loore may read for this person."""
    return [_own(user_id), Node.deleted_at.is_(None),
            Node.ai_usage.in_(AI_ALLOWED), *_is_writing(),
            *withheld_prefill_clauses(user_id)]


def find(node, user):
    """{"ids": [...], "replies": how many of them are Loore's, "more": bool}
    of the person's entries and Loore's replies that seem to be about the
    same as *node*, the nearest first. The caller has checked that *node* is
    the person's and taken back."""
    nothing = {"ids": [], "replies": 0, "more": False}
    if not worth_asking(user):
        return nothing
    below = _below(node, user.id)
    vectors = _vectors(node, below, user)
    if not vectors:
        return nothing
    candidates = (
        db.session.query(NodeEmbedding.node_id, NodeEmbedding.vector)
        .join(Node, Node.id == NodeEmbedding.node_id)
        .filter(
            NodeEmbedding.user_id == user.id,
            NodeEmbedding.model == EMBEDDING_MODEL,
            # Edited since: the vector is of a text that may be gone.
            func.coalesce(NodeEmbedding.node_updated_at,
                          NodeEmbedding.created_at) >= func.coalesce(
                              Node.updated_at, Node.created_at),
            ~Node.id.in_([node.id, *below]),
            *_readable(user.id)))
    best = {}
    for vector in vectors:
        # Twice the number shown: a reply under a found entry is left out
        # below and must not take the place of another.
        for node_id, score in rank_embeddings(
                vector, candidates, NodeEmbedding, k=2 * MAX_SHOWN + 1,
                min_score=limit()):
            best[node_id] = max(score, best.get(node_id, score))
    rows = db.session.query(Node.id, Node.parent_id, Node.user_id).filter(
        Node.id.in_(best)).all() if best else []
    # A reply right under a found entry is not counted by itself: the
    # entry's own dialog takes it along.
    rows = [r for r in rows if r.user_id == user.id or r.parent_id not in best]
    rows.sort(key=lambda r: (-best[r.id], r.id))
    shown = rows[:MAX_SHOWN]
    return {
        "ids": [r.id for r in shown],
        "replies": sum(r.user_id != user.id for r in shown),
        "more": len(rows) > MAX_SHOWN,
    }


# ── The list ─────────────────────────────────────────────────────────────

_WORD = re.compile(r"[^\W\d_]{4,}|\d{2,}")
_SENTENCE_END = re.compile(r"(?<=[.!?…])\s+|\n+")
_QUOTE = re.compile(
    f"{QUOTE_PLACEHOLDER_PATTERN}|{EXT_QUOTE_PLACEHOLDER_PATTERN}")


_ENDING = re.compile(r"(?<=.{4})(?:es|en|s|e|n)$")


def _stems(text):
    """The words of *text* without a common ending and cut to six letters,
    so that "loan" and "loans", "Kredit" and "Kredite" meet."""
    return {_ENDING.sub("", word)[:6] for word in _WORD.findall(text.lower())}


def _plain(text):
    """*text* without its formatting and quotes, line by line."""
    lines = (plain_excerpt(line, limit=len(line) + 1)
             for line in _QUOTE.sub("", text or "").splitlines())
    return "\n".join(line for line in lines if line)


def passage(text, taken_back):
    """(passage, cut before, cut after): *text* whole when it is short, else
    the sentences that share the most words with the texts in *taken_back*;
    a word counts less the more sentences of *text* have it. The beginning
    when none is shared."""
    text = _plain(text)
    if len(text) <= PASSAGE_CHARS:
        return text, False, False
    sentences = [s for s in _SENTENCE_END.split(text) if s.strip()]
    stems = [_stems(s) for s in sentences]
    in_how_many = Counter(stem for found in stems for stem in found)
    wanted = set().union(*(_stems(t) for t in taken_back)) \
        if taken_back else set()
    worth = [sum(1 / in_how_many[stem] for stem in found & wanted)
             for found in stems]
    first = last = max(range(len(sentences)), key=lambda i: (worth[i], -i))
    length = len(sentences[first])
    while True:   # the better neighbour joins while there is room
        near = [i for i in (first - 1, last + 1) if 0 <= i < len(sentences)
                and length + 1 + len(sentences[i]) <= PASSAGE_CHARS]
        if not near:
            break
        pick = max(near, key=lambda i: (worth[i], i))
        length += 1 + len(sentences[pick])
        first, last = min(first, pick), max(last, pick)
    out = " ".join(s.strip() for s in sentences[first:last + 1])
    cut_after = last < len(sentences) - 1
    if len(out) > PASSAGE_CHARS:
        out, cut_after = out[:PASSAGE_CHARS].rsplit(" ", 1)[0], True
    return out, first > 0, cut_after


def look(node, user, ids):
    """The rows of the list for *ids*, in their order. Each is looked at
    again now: one that was deleted, set to None or taken from the account
    meanwhile is left out."""
    found = {n.id: n for n in Node.query.filter(
        Node.id.in_(ids), *_readable(user.id))}
    taken = _went_along(node, _below(node, user.id), user.id).filter(
        or_(Node.id == node.id, Node.user_id == user.id)).order_by(
            (Node.id == node.id).desc(),
            func.coalesce(Node.token_count, 0).desc(), Node.id).limit(
                MAX_COMPARED).all()
    prefetch_deks(n.content for n in [*found.values(), *taken])
    texts = [n.get_content() or "" for n in taken]
    # What stands below each, for the words of its dialogs.
    walk = subtree_walk(list(found), user.id)
    below = db.session.query(
        walk.c.root_id, walk.c.user_id, walk.c.human_owner_id).filter(
            walk.c.depth > 0, walk.c.deleted_at.is_(None)).all() \
        if found else []
    replies = {b.root_id for b in below}
    others = {b.root_id for b in below
              if user.id not in (b.user_id, b.human_owner_id)}
    rows = []
    for node_id in ids:
        row = found.get(node_id)
        if row is None:
            continue
        text, before, after = passage(row.get_content(), texts)
        rows.append({
            "id": row.id,
            "by_loore": row.user_id != user.id,
            "created_at": iso_utc(row.created_at),
            "privacy_level": row.privacy_level,
            "ai_usage": row.ai_usage,
            "passage": text, "cut_before": before, "cut_after": after,
            "has_replies": row.id in replies,
            "others_reply": row.id in others,
        })
    return rows


def pages_of(user):
    """Which of Loore's own pages this person has. They are kept without
    vectors, and shared words miss most of what is meant (measured), so
    whether they hold the matter is not claimed: the list links them."""
    from backend.models import UserArtifact, UserProfile, UserTodo
    kinds = {kind for (kind,) in db.session.query(UserArtifact.kind).filter(
        UserArtifact.user_id == user.id,
        UserArtifact.kind.in_(("memory", "intentions"))).distinct()}
    pages = [k for k in ("memory", "intentions") if k in kinds]
    for name, model in (("profile", UserProfile), ("todo", UserTodo)):
        if db.session.query(model.id).filter(
                model.user_id == user.id).first() is not None:
            pages.append(name)
    return pages
