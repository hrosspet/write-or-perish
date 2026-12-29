"""Per-node content size cap and serial-chain splitting.

A single node larger than the profile chunk budget stalls chunked
profile generation: the chronological budget window admits it alone,
the quote resolver cannot fit it, and the export returns None — so the
resume cursor never advances past it (observed in prod: a ~900KB
financial-statements paste pinned a user's profile chain at one cutoff
for five weeks). The cap keeps every node comfortably below the
90k-token chunk budget (100k chars ≈ 25k tokens ≈ 1/3 of a chunk).

Splitting is lossless — segments concatenate back to the original
text — and boundaries fall on newlines unless a single line exceeds
the cap by itself. The cap counts the text people see; with its
language marks it may be twice as long. The marks stay with their
passages; one across a boundary is closed before it and opened again
after it (utils/language_marks). Split parts are
chained in series (each part the parent of the next) with strictly
increasing created_at, so context assembly reads them as one
continuous text and chunked exports can window between them.
"""

from datetime import timedelta

from backend.utils import language_marks

NODE_CHAR_CAP = 100_000
# The same with its language marks. HEURISTIC: a mark takes about 16
# characters, so there is room for one around every third word.
MARKED_CHAR_CAP = 2 * NODE_CHAR_CAP

# Each part of a split chain is created this long after the part before
# it (here and in imports). split_chain_tip tells a part from a reply by
# it: no reply is written 1 ms after the node it answers.
PART_STEP = timedelta(milliseconds=1)


def too_long(text):
    """Whether *text* is too long for one entry. Its marks are only read
    when its length allows it."""
    return (len(text) > MARKED_CHAR_CAP
            or len(language_marks.visible(text)) > NODE_CHAR_CAP)


def split_text_at_cap(text, cap=NODE_CHAR_CAP):
    """Split *text* into segments of <= cap chars at newline boundaries.

    Lossless: ``"".join(result) == text``, but for a language mark across a
    boundary and marks around nothing. The boundary newline stays at the end
    of the earlier segment. A single line longer than the cap is hard-cut at
    the cap.
    """
    if text is None or len(text) <= cap:
        return [text]
    return language_marks.in_parts(text, cap, most=2 * cap)


def split_node_into_chain(node, segments=None):
    """Trim *node* to the first segment and chain the remainder as new
    serial child nodes (each part the parent of the next).

    The original node keeps its id — and therefore its quotes,
    source_key, audio linkage, and artifacts. Pre-existing children of
    *node* are re-parented onto the last part, so replies continue after
    the full content. Each part's created_at is +1ms from the previous,
    keeping chronological windowing and the profile resume cursor
    strictly ordered.

    Returns the list of newly created part nodes (empty when no split
    is needed). The caller commits.
    """
    from backend.extensions import db
    from backend.models import Node
    from backend.utils.tokens import approximate_token_count

    if segments is None:
        stored = node.get_raw_content()
        segments = split_text_at_cap(stored)
        if len(segments) == 1 and segments[0] != stored:
            # Marks around nothing were most of it.
            node.set_content(segments[0])
            node.token_count = approximate_token_count(segments[0])
    if len(segments) <= 1:
        return []

    original_children = Node.query.filter(
        Node.parent_id == node.id).all()

    node.set_content(segments[0])
    node.token_count = approximate_token_count(segments[0])

    parts = []
    prev = node
    for i, seg in enumerate(segments[1:], start=1):
        part = Node(
            user_id=node.user_id,
            human_owner_id=node.human_owner_id,
            parent_id=prev.id,
            node_type=node.node_type,
            llm_model=node.llm_model,
            privacy_level=node.privacy_level,
            ai_usage=node.ai_usage,
            token_count=approximate_token_count(seg),
            # Circles: the parts of one entry or reply are read by the
            # same people as its first part.
            audience_root_id=node.audience_root_id,
        )
        part.set_content(seg)
        part.created_at = node.created_at + PART_STEP * i
        db.session.add(part)
        db.session.flush()
        parts.append(part)
        prev = part

    for child in original_children:
        child.parent_id = prev.id

    return parts


def split_chain_parts(node):
    """The parts that follow *node* in the split chain it begins or
    belongs to, in order; empty for an entry that wasn't split.

    A part is a live child by the same author, of the same type, created
    exactly PART_STEP after its parent. Reads ``children`` (prefetched on
    the thread view, one query per part elsewhere); no content is read.
    """
    parts = []
    current = node
    while current.created_at is not None:
        nxt = next(
            (c for c in current.children
             if c.deleted_at is None
             and c.user_id == current.user_id
             and c.node_type == current.node_type
             and c.created_at == current.created_at + PART_STEP),
            None)
        if nxt is None:
            break
        parts.append(nxt)
        current = nxt
    return parts


def split_chain_tip(node):
    """The last part of the split chain that *node* begins or belongs
    to, or *node* itself when no part follows it (split_chain_parts).

    A long entry is saved as a serial chain, and its reply belongs under
    the last part: the reply's context walks up from its parent, so only
    there does it read the whole entry.
    """
    parts = split_chain_parts(node)
    return parts[-1] if parts else node
