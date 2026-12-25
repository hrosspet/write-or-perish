"""Making a share public and taking it down: the one way anything becomes
a public piece (#228). The Share page (routes/share.py) and the Intentions
page (utils/intention_publishing) both use it.

Neither function commits. After its commit the caller drops the cached
public pages of the node (utils/public_cache.invalidate_for_node).
"""
from datetime import datetime

from backend.extensions import db
from backend.models import Node, ShareDraft
from backend.utils.privacy import AIUsage, PrivacyLevel, unlicensed_input


class NotClaimed(Exception):
    """Another request published the share at the same moment."""


def _written_from(share, prior):
    """The mark the public node of *share* gets (Node.unlicensed_input):
    that of the draft, of the reply it was proposed in, or of the node it
    was public as before (*prior*). Drafts saved before the draft had a
    mark of its own are marked by the last two."""
    source = (db.session.get(Node, share.source_node_id)
              if share.source_node_id else None)
    return next((mark for mark in (
        unlicensed_input(row) for row in (share, source, prior)
        if row is not None) if mark), None)


def put_out(share, user):
    """Publish *share*, whose row the caller has locked and which is not
    published. Returns (its public node, None), or (None, the answer that
    refuses it). Raises NotClaimed."""
    content = share.get_content()
    # A public node quotes only public nodes (Peter, 2026-11-12): the
    # share stays a draft until the quoted entry is public.
    from backend.utils.publish_quotes import publish_refusal
    refusal = publish_refusal(content or "", user.id)
    if refusal is not None:
        return None, refusal

    # The publish is claimed before its node is made: one conditional
    # UPDATE in this transaction, so of two publishes only one makes a
    # public node (also where the row lock above is not taken).
    claimed = ShareDraft.query.filter(
        ShareDraft.id == share.id,
        ShareDraft.status.notin_(("published", "circles")),
    ).update({ShareDraft.status: "published"}, synchronize_session=False)
    if not claimed:
        raise NotClaimed()

    # Identity follows content: republishing UNCHANGED content restores the
    # same node (deleted_at cleared) so an existing discussion reattaches —
    # it still refers to exactly what people replied to. Edited content (or
    # a purged/wiped node) gets a NEW node and the old discussion stays
    # correctly severed.
    from backend.utils.share_looks import ai_usage_for
    public_node = None
    prior = (Node.query.get(share.public_node_id)
             if share.public_node_id else None)
    mark = _written_from(share, prior)
    if (prior is not None and prior.deleted_at is not None
            and prior.privacy_level == PrivacyLevel.PUBLIC.value
            and (prior.get_content() or "") == content):
        prior.deleted_at = None
        # The entries it was made from may allow less than then.
        prior.ai_usage = ai_usage_for(
            share, user.default_ai_usage, prior.ai_usage)
        public_node = prior

    if public_node is None:
        # Publishing = extraction into the public forum (#228): a standalone
        # public ROOT node (no system node — LLM calls on the thread assemble
        # context purely from the visible chain). ai_usage follows the user's
        # default so the author's AI preference travels with the content;
        # 'none' means other users can read but not include it in completions.
        ai_usage = user.default_ai_usage
        if ai_usage not in (AIUsage.CHAT.value, AIUsage.TRAIN.value,
                            AIUsage.NONE.value):
            ai_usage = AIUsage.CHAT.value
        # Made of entries by Loore: no more than those allow.
        ai_usage = ai_usage_for(share, ai_usage)
        from backend.utils.tokens import approximate_token_count
        from backend.utils.slugs import generate_unique_public_slug
        public_node = Node(
            user_id=user.id,
            human_owner_id=user.id,
            parent_id=None,
            node_type="user",
            privacy_level=PrivacyLevel.PUBLIC.value,
            ai_usage=ai_usage,
            token_count=approximate_token_count(content),
            public_slug=generate_unique_public_slug(user.id, content),
        )
        public_node.set_content(content)
        db.session.add(public_node)
        db.session.flush()

    # Text written from posts fetched through the X API is never licensed
    # for training, published or not (#689). A mark is never taken away.
    if mark:
        public_node.unlicensed_input = share.unlicensed_input = mark
    share.public_node_id = public_node.id
    # Back-link from the private proposal node to its public artifact.
    if share.source_node_id:
        origin = Node.query.get(share.source_node_id)
        if origin is not None and origin.linked_node_id is None:
            origin.linked_node_id = public_node.id

    share.status = "published"
    share.published_at = datetime.utcnow()
    share.revoked_at = None
    return public_node, None


def take_down(share):
    """Take a published *share* off the public page."""
    if share.public_node_id:
        from backend.utils.node_deletion import soft_delete_node
        # Your content comes down; public replies by others keep their own
        # nodes (they'll render under a tombstone, like any deleted node).
        # The pointer is KEPT: republishing unchanged content undeletes
        # this same node so the discussion reattaches (identity follows
        # content).
        soft_delete_node(share.public_node_id, share.user_id,
                         with_descendants=False)
    share.status = "revoked"
    share.revoked_at = datetime.utcnow()
