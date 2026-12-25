"""Share routes (Feature 3 — Upload v1, dark behind SHARE_V1).

Consent model, structurally enforced:
- A share is proposed in conversation (fenced :::share blocks — by the AI,
  or written by the user in their own node). Confirming there (Save button /
  apply_share tool) only creates a PRIVATE draft.
- Publication happens exclusively here, on the Share page, as a second
  deliberate action — and is revocable at any time.
- The public endpoint serves ONLY published items, and only while the flag
  is on. Nothing else about the user is exposed.
- Private drafts also exist for whoever has share suggestions
  (SHARE_SUGGEST_V1) without public sharing: they can keep, edit and delete
  a draft and give it to people they choose (Circles), never publish it.
"""
from flask import Blueprint, jsonify, request, current_app
from flask_login import login_required, current_user
from backend.models import Draft, Node, ShareDraft
from backend.extensions import db
from backend.utils.share import (
    SHARE_PENDING_LABEL, may_save_shares_from, save_share_drafts_from_node,
    saved_positions, saved_state_updates,
)
from backend.utils.tool_meta import (
    get_tool_meta_entry, parse_share, update_tool_meta,
)
from backend.utils.timefmt import iso_utc
from backend.utils.request_size import LONG_TEXT_MAX_BODY_BYTES, body_limit
from backend.utils.slugs import permalink_for
from backend.utils.privacy import (
    AIUsage, PrivacyLevel, can_user_access_node)
from datetime import datetime

share_bp = Blueprint("share", __name__)

# With people: published for everybody, or given to people one chose.
OUT = ("published", "circles")
TAKE_BACK_FIRST = ("This is with people already. Take it back first, then "
                   "choose again who gets it.")
NOT_AS_SHOWN = ("The text on this page is not the one that is saved, so "
                "nothing left. Copy your change if you need it, then load "
                "the page again.")


def _share_enabled():
    return bool(current_app.config.get("SHARE_V1", False))


def _share_enabled_for_me():
    """Member surfaces need the env flag AND the user's own opt-in."""
    return _share_enabled() and bool(
        getattr(current_user, "public_sharing_enabled", False))


def _drafts_for_me():
    """The private side: whoever shares publicly, or has suggestions."""
    from backend.utils.share_looks import suggestions_available
    return _share_enabled_for_me() or suggestions_available(current_user)


def _permalink(share):
    """/@<username>/<slug> while the published node is public, else None.

    #263: PUT /nodes/<id> to private leaves the ShareDraft `published`, so
    the card must not advertise an address the resolver 404s on.
    """
    if not share.public_node_id:
        return None
    return permalink_for(Node.query.get(share.public_node_id))


# Who reads the entry a draft became, asked of the entry: the person can
# change that in its own form.
_READ_BY = {"public": "everybody", "circles": "people"}


def _who_reads(share):
    """For a share that is out: "read_by" (everybody, people, only_you, or
    gone: the entry is deleted), with the "readers" of a circle, and
    whether it is Chat because of the entries it was made from."""
    if share.status not in OUT:
        return {}
    from backend.utils.share_audience import readers
    from backend.utils.share_looks import chat_only
    node = (db.session.get(Node, share.public_node_id)
            if share.public_node_id else None)
    if node is None or node.deleted_at is not None:
        return {"read_by": "gone"}
    read_by = _READ_BY.get(node.privacy_level, "only_you")
    return {"read_by": read_by,
            "chat_only": chat_only(share, node, current_user),
            **({"readers": readers(node)} if read_by == "people" else {})}


def _serialize(share):
    return {
        "permalink": _permalink(share),
        "id": share.id,
        "content": share.get_content(),
        "share_type": share.share_type,
        "status": share.status,
        "source_node_id": share.source_node_id,
        "public_node_id": share.public_node_id,
        **_who_reads(share),
        "created_at": iso_utc(share.created_at),
        "updated_at": iso_utc(share.updated_at),
        "published_at": iso_utc(share.published_at),
        "revoked_at": iso_utc(share.revoked_at),
    }


def _get_own_share_or_404(share_id):
    share = ShareDraft.query.get(share_id)
    if not share or share.user_id != current_user.id:
        return None
    return share


@share_bp.route("", methods=["GET"])
@login_required
def list_shares():
    """List the current user's share drafts + published items."""
    if not _drafts_for_me():
        return jsonify({"error": "Not found"}), 404
    shares = ShareDraft.query.filter_by(user_id=current_user.id).order_by(
        ShareDraft.created_at.desc()).all()
    from backend.utils.share_audience import people_ready
    from backend.utils.share_looks import suggestion_of
    made_of = suggestion_of(current_user)
    return jsonify({"shares": [{**_serialize(s),
                                "suggestion_id": made_of.get(s.id)}
                               for s in shares],
                    # What "Who gets it?" can offer.
                    "can_give_to_people": people_ready(current_user),
                    "can_publish": _share_enabled_for_me()}), 200


@share_bp.route("", methods=["POST"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def create_share():
    """Manually create a share draft from the Share page."""
    if not _drafts_for_me():
        return jsonify({"error": "Not found"}), 404
    data = request.get_json() or {}
    content = (data.get("content") or "").strip()
    if not content:
        return jsonify({"error": "content is required"}), 400
    share_type = data.get("share_type") or "other"
    if share_type not in ShareDraft.SHARE_TYPES:
        share_type = "other"
    share = ShareDraft(user_id=current_user.id, share_type=share_type,
                       status="draft")
    share.set_content(content)
    db.session.add(share)
    db.session.commit()
    return jsonify(_serialize(share)), 201


@share_bp.route("/<int:share_id>", methods=["PATCH"])
@body_limit(LONG_TEXT_MAX_BODY_BYTES)
@login_required
def update_share(share_id):
    """Edit a draft's content/type. Published items must be revoked first —
    what is public is always exactly what the user last approved."""
    if not _drafts_for_me():
        return jsonify({"error": "Not found"}), 404
    share = _get_own_share_or_404(share_id)
    if not share:
        return jsonify({"error": "Not found"}), 404
    if share.status in OUT:
        return jsonify({
            "error": "Take it back before you change it."}), 409
    data = request.get_json() or {}
    content = data.get("content")
    if content is not None:
        content = content.strip()
        if not content:
            return jsonify({"error": "content cannot be empty"}), 400
        share.set_content(content)
    share_type = data.get("share_type")
    if share_type is not None:
        if share_type not in ShareDraft.SHARE_TYPES:
            return jsonify({"error": "invalid share_type"}), 400
        share.share_type = share_type
    db.session.commit()
    return jsonify(_serialize(share)), 200


@share_bp.route("/<int:share_id>", methods=["DELETE"])
@login_required
def delete_share(share_id):
    """Delete a share draft (any status — deleting a published item also
    removes it from the public page)."""
    if not _drafts_for_me():
        return jsonify({"error": "Not found"}), 404
    share = _get_own_share_or_404(share_id)
    if not share:
        return jsonify({"error": "Not found"}), 404
    public_node = (Node.query.get(share.public_node_id)
                   if share.public_node_id else None)
    if share.public_node_id:
        from backend.utils.node_deletion import soft_delete_node
        soft_delete_node(share.public_node_id, current_user.id,
                         with_descendants=False)
    from backend.utils.share_looks import forget_draft
    forget_draft(share.id)
    db.session.delete(share)
    db.session.commit()
    if public_node is not None:
        from backend.utils.public_cache import invalidate_for_node
        invalidate_for_node(public_node)
    return jsonify({"status": "deleted"}), 200


def _not_as_shown(share):
    """The refusal when the text the page shows is not the draft's text (a
    change that was not saved, another window): nothing leaves that the
    person did not see. None when it is the same, or the page sent none."""
    data = request.get_json(silent=True)
    shown = data.get("text") if isinstance(data, dict) else None
    if shown is None:
        return None
    if str(shown).strip() == (share.get_content() or "").strip():
        return None
    db.session.rollback()
    return jsonify({"error": NOT_AS_SHOWN, "code": "text_changed"}), 409


@share_bp.route("/<int:share_id>/publish", methods=["POST"])
@login_required
def publish_share(share_id):
    """The one action that makes a share visible to others."""
    if not _share_enabled_for_me():
        return jsonify({"error": "Not found"}), 404
    share = _get_own_share_or_404(share_id)
    if not share:
        return jsonify({"error": "Not found"}), 404
    # Read again with the row locked to the commit (PostgreSQL): a second
    # publish of the same share at the same moment waits here, then finds
    # it published.
    share = db.session.get(ShareDraft, share_id, with_for_update=True,
                           populate_existing=True)
    if share is None:
        # Deleted in the meantime (the user's own delete).
        return jsonify({"error": "Not found"}), 404
    if share.status == "published":
        return jsonify(_serialize(share)), 200
    if share.status == "circles":
        db.session.rollback()
        return jsonify({"error": TAKE_BACK_FIRST}), 409
    refusal = _not_as_shown(share)
    if refusal is not None:
        return refusal

    content = share.get_content()
    # A public node quotes only public nodes (Peter, 2026-11-12): the
    # share stays a draft until the quoted entry is public.
    from backend.utils.publish_quotes import publish_refusal
    refusal = publish_refusal(content or "", current_user.id)
    if refusal is not None:
        return refusal

    # The publish is claimed before its node is made: one conditional
    # UPDATE in this transaction, so of two publishes only one makes a
    # public node (also where the row lock above is not taken).
    claimed = ShareDraft.query.filter(
        ShareDraft.id == share.id, ShareDraft.status.notin_(OUT),
    ).update({ShareDraft.status: "published"}, synchronize_session=False)
    if not claimed:
        db.session.rollback()
        share = db.session.get(ShareDraft, share.id, populate_existing=True)
        if share is None:
            return jsonify({"error": "Not found"}), 404
        return jsonify(_serialize(share)), 200

    # Identity follows content: republishing UNCHANGED content restores the
    # same node (deleted_at cleared) so an existing discussion reattaches —
    # it still refers to exactly what people replied to. Edited content (or
    # a purged/wiped node) gets a NEW node and the old discussion stays
    # correctly severed.
    from backend.utils.share_looks import ai_usage_for
    public_node = None
    if share.public_node_id:
        prior = Node.query.get(share.public_node_id)
        if (prior is not None and prior.deleted_at is not None
                and prior.privacy_level == PrivacyLevel.PUBLIC.value
                and (prior.get_content() or "") == content):
            prior.deleted_at = None
            # The entries it was made from may allow less than then.
            prior.ai_usage = ai_usage_for(
                share, current_user.default_ai_usage, prior.ai_usage)
            public_node = prior

    if public_node is None:
        # Publishing = extraction into the public forum (#228): a standalone
        # public ROOT node (no system node — LLM calls on the thread assemble
        # context purely from the visible chain). ai_usage follows the user's
        # default so the author's AI preference travels with the content;
        # 'none' means other users can read but not include it in completions.
        ai_usage = current_user.default_ai_usage
        if ai_usage not in (AIUsage.CHAT.value, AIUsage.TRAIN.value,
                            AIUsage.NONE.value):
            ai_usage = AIUsage.CHAT.value
        # Made of entries by Loore: no more than those allow.
        ai_usage = ai_usage_for(share, ai_usage)
        from backend.utils.tokens import approximate_token_count
        from backend.utils.slugs import generate_unique_public_slug
        public_node = Node(
            user_id=current_user.id,
            human_owner_id=current_user.id,
            parent_id=None,
            node_type="user",
            privacy_level=PrivacyLevel.PUBLIC.value,
            ai_usage=ai_usage,
            token_count=approximate_token_count(content),
            public_slug=generate_unique_public_slug(
                current_user.id, content),
        )
        public_node.set_content(content)
        db.session.add(public_node)
        db.session.flush()

    share.public_node_id = public_node.id
    # Back-link from the private proposal node to its public artifact.
    if share.source_node_id:
        origin = Node.query.get(share.source_node_id)
        if origin is not None and origin.linked_node_id is None:
            origin.linked_node_id = public_node.id

    share.status = "published"
    share.published_at = datetime.utcnow()
    share.revoked_at = None
    db.session.commit()
    from backend.utils.public_cache import invalidate_for_node
    invalidate_for_node(public_node)
    return jsonify(_serialize(share)), 200


@share_bp.route("/<int:share_id>/give", methods=["POST"])
@login_required
def give_share(share_id):
    """The second step for people one chooses: ``circle_ids`` and
    ``usernames`` read it from now on, nobody else (Circles)."""
    from backend.utils import share_audience
    from backend.utils.share_looks import ai_usage_for, suggestions_available
    if not suggestions_available(current_user):
        return jsonify({"error": "Not found"}), 404
    # Locked to the commit: of two at the same moment one gives it.
    share = ShareDraft.query.filter_by(
        id=share_id, user_id=current_user.id).populate_existing() \
        .with_for_update().first()
    if share is None:
        return jsonify({"error": "Not found"}), 404
    if share.status in OUT:
        db.session.rollback()
        return jsonify({"error": TAKE_BACK_FIRST}), 409
    refusal = _not_as_shown(share)
    if refusal is not None:
        return refusal
    data = request.get_json(silent=True)
    data = data if isinstance(data, dict) else {}
    try:
        node = share_audience.give(
            current_user, share.get_content(),
            ai_usage_for(share, current_user.default_ai_usage),
            data.get("circle_ids"), data.get("usernames"))
    except share_audience.GiveRefused as e:
        db.session.rollback()
        return jsonify({"error": e.message, "code": e.code,
                        "unknown": e.unknown}), e.status
    share.public_node_id = node.id
    share.status, share.revoked_at = "circles", None
    share.published_at = datetime.utcnow()
    db.session.commit()
    return jsonify(_serialize(share)), 200


@share_bp.route("/<int:share_id>/revoke", methods=["POST"])
@login_required
def revoke_share(share_id):
    """Take a published share back off the public page, or back from the
    people it was given to."""
    if not _drafts_for_me():
        return jsonify({"error": "Not found"}), 404
    share = _get_own_share_or_404(share_id)
    if not share:
        return jsonify({"error": "Not found"}), 404
    if share.status not in OUT:
        return jsonify({"error": "Only published shares can be revoked"}), 409
    if share.public_node_id:
        from backend.utils.node_deletion import soft_delete_node
        # Your content comes down; public replies by others keep their own
        # nodes (they'll render under a tombstone, like any deleted node).
        # The pointer is KEPT: republishing unchanged content undeletes
        # this same node so the discussion reattaches (identity follows
        # content).
        soft_delete_node(share.public_node_id, current_user.id,
                         with_descendants=False)
    share.status = "revoked"
    share.revoked_at = datetime.utcnow()
    db.session.commit()
    if share.public_node_id:
        node = Node.query.get(share.public_node_id)
        if node is not None:
            from backend.utils.public_cache import invalidate_for_node
            invalidate_for_node(node)
    return jsonify(_serialize(share)), 200


@share_bp.route("/save-proposal", methods=["POST"])
@login_required
def save_proposal():
    """Save the share(s) written on a node as private drafts.

    Mirrors /feedback/submit: the share text lives in the visible node
    content (fenced :::share blocks); this confirms + persists it only when
    the user clicks Save (or the equivalent apply_share tool). The result is
    PRIVATE drafts — publication is a separate action on the Share page.

    The blocks saved are always the addressed node's own, read from its
    current text (an edit of the node wins), and only its owner may save
    them: the author of an entry, or the user an AI reply was written for
    (utils/share.may_save_shares_from). That is every node the pages show
    the Save button on: an AI's proposal, an entry the user typed,
    recorded or pasted, and an AI reply whose blocks have no pending
    proposal (the user wrote them in by an edit, a newer proposal replaced
    it, or the reply task left none). The click is the consent; no
    pending Draft is needed for it. The pending share_pending Draft the
    reply task leaves on its proposal gates the apply_share tool only,
    and goes here once every block of the node is saved.

    Each :::share block has its own Save button: pass ``share_index``
    (0-based, content order) to save just that block. Omitting it saves
    every not-yet-saved block. Saved positions accumulate in the node's
    propose_share tool meta (``saved_indexes``), and the pending Draft is
    only deleted once ALL blocks are saved — so the remaining buttons (and
    the apply_share voice confirm) keep working after a partial save."""
    if not _share_enabled_for_me():
        return jsonify({"error": "Not found"}), 404
    data = request.get_json() or {}
    node_id = data.get("node_id") or data.get("llm_node_id")

    if not node_id:
        return jsonify({"error": "node_id is required"}), 400

    share_index = data.get("share_index")
    if share_index is not None:
        try:
            share_index = int(share_index)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid share_index"}), 400

    node = Node.query.get(node_id)
    if (not node or not can_user_access_node(node, current_user.id)
            or not may_save_shares_from(node, current_user.id)):
        # Someone else's node gets the answer a node they cannot see gets.
        return jsonify({"error": "Node not found"}), 404

    # The AI's pending proposal on this node, when it is one.
    draft = Draft.query.filter_by(
        user_id=current_user.id, parent_id=node.id,
        label=SHARE_PENDING_LABEL,
    ).first()

    entry = get_tool_meta_entry(node, "propose_share")
    content = node.get_content() or ""
    already = saved_positions(
        entry, len(parse_share(content).get("shares") or []))
    if share_index is not None and share_index in already:
        return jsonify({"error": "Already saved"}), 400

    indexes = [share_index] if share_index is not None else None
    saved, total, err = save_share_drafts_from_node(
        node, current_user.id, indexes=indexes, skip=already,
        content=content)
    if err:
        return jsonify({"error": err}), 400

    saved_indexes = sorted(already | {i for i, _ in saved})
    all_saved = len(saved_indexes) >= total
    if draft and all_saved:
        db.session.delete(draft)
    new_ids = [s.id for _, s in saved]
    # The saved state is the owner's: an entry's saved-share state is
    # returned to its owner only (utils/share.saved_state_updates).
    update_tool_meta(node, "propose_share", saved_state_updates(node, entry, {
        "apply_status": "completed" if all_saved else "partial",
        "share_id": ((entry or {}).get("share_id")) or new_ids[0],
        "share_ids": (((entry or {}).get("share_ids")) or []) + new_ids,
        "saved_indexes": saved_indexes,
    }), append_if_missing=True)
    db.session.commit()

    return jsonify({
        "status": "completed" if all_saved else "partial",
        # `share` kept for older clients; `shares` carries the drafts
        # saved by THIS call, `saved_indexes` everything saved so far.
        "share": _serialize(saved[0][1]),
        "shares": [_serialize(s) for _, s in saved],
        "saved_indexes": saved_indexes,
        "total": total,
    }), 200


@share_bp.route("/public/<string:username>", methods=["GET"])
def public_shares(username):
    """Public page data: the user's PUBLISHED shares, nothing else.

    Deliberately unauthenticated — this is the one outward-facing surface of
    Upload v1. Serves only status == "published" (revoke/delete removes an
    item immediately) and 404s entirely while the flag is off."""
    if not _share_enabled():
        return jsonify({"error": "Not found"}), 404
    from backend.utils.username_history import resolve_public_handle
    # Opting out of public sharing takes the whole page down immediately —
    # indistinguishable from a user that doesn't exist. A former handle
    # (#253) resolves to its owner the same way, so in-app links to /@old
    # keep working like the server-rendered pages' 301s.
    user, moved = resolve_public_handle(username)
    if not user:
        return jsonify({"error": "Not found"}), 404
    # The user's living public thread tops (roots, and the public first
    # entry under a private prompt root) — shares are enriched with their
    # type/publish date; direct-created public roots (craft path) appear
    # too, so everything public has a home page (#228). One page of them
    # (?page=N, PUBLIC_LISTING_PAGE_SIZE), as the Commons feed pages:
    # pinned pieces lead (newest pin first), then publish date. A public
    # prompt root's card is its owner's first public entry under it
    # (utils/public_threads): its id, text and permalink (else the
    # root's); the pin and the date stay the root's.
    from backend.routes.commons import (
        PUBLIC_LISTING_PAGE_SIZE, listing_page, public_root_order)
    page = listing_page()
    size = PUBLIC_LISTING_PAGE_SIZE
    from backend.utils.public_threads import (
        card_entries, public_prompt_roots, thread_top_filter)
    roots = public_prompt_roots(user.id)
    nodes = Node.query.filter(
        thread_top_filter(roots.bare),
        Node.deleted_at.is_(None),
        Node.privacy_level == "public",
        (Node.human_owner_id == user.id) | (Node.user_id == user.id),
    ).order_by(*public_root_order()).offset((page - 1) * size).limit(
        size + 1).all()
    has_more = len(nodes) > size
    nodes = nodes[:size]
    if moved == "former" and not nodes:
        # A former handle only ever leads to a page that renders (the
        # server-rendered profile 404s without public roots): an empty
        # page under the new handle would confirm the rename for nothing.
        # Another case of the current handle answers like the handle.
        return jsonify({"error": "Not found"}), 404
    share_by_node = {
        s.public_node_id: s
        for s in ShareDraft.query.filter(
            ShareDraft.user_id == user.id,
            ShareDraft.status == "published",
            ShareDraft.public_node_id.in_([n.id for n in nodes]),
        ).all()
    } if nodes else {}
    cards = card_entries(nodes, roots)
    items = []
    for top in nodes:
        share = share_by_node.get(top.id)
        node = cards.get(top.id, top)
        content = (node.get_content() or "").strip()
        items.append({
            "id": node.id,
            # Preview-capped like the Commons feed — the full text lives in
            # the thread the card links to.
            "content": content[:600] + ("…" if len(content) > 600 else ""),
            "share_type": share.share_type if share else None,
            "public_node_id": node.id,
            "permalink": permalink_for(node) or permalink_for(top),
            "pinned": top.pinned_at is not None,
            "published_at": iso_utc(
                share.published_at if share and share.published_at
                else top.created_at),
        })
    body = {"username": user.username, "shares": items,
            "has_more": has_more, "page": page}
    if moved:
        # The SPA swaps the address bar to the canonical URL (#253).
        body["canonical"] = f"/@{user.username}"
    return jsonify(body), 200
