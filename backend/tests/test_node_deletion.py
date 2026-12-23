"""Tests for soft-delete + tombstones + cleanup task.

Covers the core behavior from the soft-delete plan without requiring
concurrent transactions (those need Postgres + threading patterns the
codebase doesn't currently exercise; the FK-vs-FOR-UPDATE locking is
verified by inspection / staging soak instead).

Patterned after test_search.py: sqlite in-memory, minimal Flask app,
ENCRYPTION_DISABLED.
"""
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

# ── Environment ──────────────────────────────────────────────────────────
os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

# ── Force-import real modules ────────────────────────────────────────────
for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import User, Node, NodeVersion  # noqa: E402
import backend.models as _real_backend_models  # noqa: E402


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True

    _db.init_app(app)

    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.nodes import nodes_bp
    app.register_blueprint(nodes_bp, url_prefix="/nodes")

    return app


@pytest.fixture
def app():
    # Same isolation pattern as test_search.py — only flask_login,
    # backend.routes.*, and backend.models are touched. The route handler
    # in nodes.py:delete_node passes `current_user.id` explicitly to
    # can_user_edit_node, so we don't need to reload backend.utils.privacy
    # (which would unbind references that other test files rely on).
    _affected = lambda k: (  # noqa: E731
        k == "flask_login"
        or k.startswith("backend.routes")
        or k == "backend.models"
    )
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}

    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]

    app = _make_app()
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


@pytest.fixture(autouse=True)
def _audio_root(tmp_path, monkeypatch):
    # The cleanup deletes a node's audio folders; keep it off the repo's
    # data/audio (test_deleted_node_audio.py covers the files).
    from backend.utils import audio_storage
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path)


@pytest.fixture
def alice(app):
    u = User(username="alice", twitter_id="alice-twitter-id")
    _db.session.add(u)
    _db.session.commit()
    return u


@pytest.fixture
def bob(app):
    u = User(username="bob", twitter_id="bob-twitter-id")
    _db.session.add(u)
    _db.session.commit()
    return u


def _login(app_client, user):
    with app_client.session_transaction() as session:
        session["_user_id"] = str(user.id)
        session["_fresh"] = True


def _make_node(user, parent=None, content="hello", node_type="user"):
    node = Node(
        user_id=user.id,
        human_owner_id=user.id,
        parent_id=parent.id if parent else None,
        node_type=node_type,
        privacy_level="private",
        ai_usage="none",
        token_count=1,
    )
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


# ── 1. Single node, no children ─────────────────────────────────────────

def test_soft_delete_no_children_sets_deleted_at(app, alice):
    n = _make_node(alice)
    client = app.test_client()
    _login(client, alice)
    resp = client.delete(f"/nodes/{n.id}")
    assert resp.status_code == 200
    assert resp.json["scheduled"] == 1
    assert resp.json["grace_days"] == 30
    refreshed = Node.query.get(n.id)
    assert refreshed.deleted_at is not None


# ── 2. Single node with children, no descendants ────────────────────────

def test_soft_delete_root_only_leaves_children_alive(app, alice):
    parent = _make_node(alice)
    child = _make_node(alice, parent=parent)
    client = app.test_client()
    _login(client, alice)
    resp = client.delete(f"/nodes/{parent.id}")
    assert resp.status_code == 200
    assert resp.json["scheduled"] == 1  # only the root
    assert Node.query.get(parent.id).deleted_at is not None
    assert Node.query.get(child.id).deleted_at is None  # still alive


# ── 3. Delete with descendants, mixed ownership ─────────────────────────

def test_delete_with_descendants_skips_other_users(app, alice, bob):
    a_root = _make_node(alice)
    a_mid = _make_node(alice, parent=a_root)
    b_reply = _make_node(bob, parent=a_mid)
    a_grand = _make_node(alice, parent=a_mid)
    client = app.test_client()
    _login(client, alice)
    resp = client.delete(
        f"/nodes/{a_root.id}?delete_descendants=true",
    )
    assert resp.status_code == 200
    # a_root + a_mid + a_grand = 3 owned nodes; b_reply preserved.
    assert resp.json["scheduled"] == 3
    assert Node.query.get(a_root.id).deleted_at is not None
    assert Node.query.get(a_mid.id).deleted_at is not None
    assert Node.query.get(a_grand.id).deleted_at is not None
    assert Node.query.get(b_reply.id).deleted_at is None  # preserved


# ── 3b. Walk past other-user nodes into nested user-owned descendants ──

def test_delete_descendants_walks_past_other_user_into_my_replies(app, alice, bob):
    """Chain Me → Other → Me: the deepest "Me" must also be soft-deleted.

    Earlier the walker `continue`d on other-user nodes, which both
    skipped the deleted_at assignment AND skipped the descendant
    enumeration — so the deepest "Me" silently stayed alive. The user
    promised "delete this node and all my replies" expects the entire
    user-owned subtree, not just up to the first foreign reply.
    """
    a_root = _make_node(alice)
    b_reply = _make_node(bob, parent=a_root)
    a_nested = _make_node(alice, parent=b_reply)
    client = app.test_client()
    _login(client, alice)
    resp = client.delete(
        f"/nodes/{a_root.id}?delete_descendants=true",
    )
    assert resp.status_code == 200
    # a_root + a_nested = 2 owned nodes; b_reply preserved.
    assert resp.json["scheduled"] == 2
    assert Node.query.get(a_root.id).deleted_at is not None
    assert Node.query.get(b_reply.id).deleted_at is None  # preserved
    assert Node.query.get(a_nested.id).deleted_at is not None  # also deleted


# ── 5. Reply blocked on soft-deleted parent ─────────────────────────────

def test_create_blocked_when_parent_soft_deleted(app, alice):
    parent = _make_node(alice)
    parent.deleted_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    resp = client.post(
        "/nodes/",
        json={"content": "child", "parent_id": parent.id},
    )
    assert resp.status_code == 410


# ── 6. Permission denied on others' nodes ───────────────────────────────

def test_delete_others_node_returns_403(app, alice, bob):
    n = _make_node(alice)
    client = app.test_client()
    _login(client, bob)
    resp = client.delete(f"/nodes/{n.id}")
    assert resp.status_code == 403
    # Should not have set deleted_at.
    assert Node.query.get(n.id).deleted_at is None


# ── 8. Pinned node clears pinned_at on delete ───────────────────────────

def test_delete_clears_pinned_at(app, alice):
    n = _make_node(alice)
    n.pinned_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    client.delete(f"/nodes/{n.id}")
    assert Node.query.get(n.id).pinned_at is None


# ── 14. Cleanup task wipes content after grace ──────────────────────────

def test_cleanup_wipes_content_for_tombstones(app, alice):
    parent = _make_node(alice, content="parent body")
    child = _make_node(alice, parent=parent, content="child body")
    # Add a NodeVersion so we can verify it gets deleted.
    nv = NodeVersion(node_id=parent.id, content="prior")
    _db.session.add(nv)
    # Soft-delete only the parent.
    parent.deleted_at = datetime.utcnow() - timedelta(days=31)
    _db.session.commit()
    # Run cleanup.
    from backend.tasks.node_cleanup import (
        _wipe_content_and_versions, _full_purge,
    )
    # Manually invoke the per-node logic (avoid Celery beat plumbing).
    refreshed = Node.query.get(parent.id)
    child_count = Node.query.filter_by(parent_id=parent.id).count()
    assert child_count == 1
    _wipe_content_and_versions(refreshed)
    _db.session.commit()
    refreshed = Node.query.get(parent.id)
    assert refreshed.content is None
    assert NodeVersion.query.filter_by(node_id=parent.id).count() == 0
    # Child still alive.
    assert Node.query.get(child.id).deleted_at is None


# ── 14b. Cleanup task purges leaf rows ──────────────────────────────────

def test_cleanup_purges_leaf_after_grace(app, alice):
    n = _make_node(alice)
    n.deleted_at = datetime.utcnow() - timedelta(days=31)
    _db.session.commit()
    nid = n.id
    from backend.tasks.node_cleanup import _full_purge
    refreshed = Node.query.get(nid)
    _full_purge(refreshed)
    _db.session.commit()
    assert Node.query.get(nid) is None


# ── 13. Tombstone privacy: viewer needs pre-deletion access ─────────────

def test_can_user_view_tombstone_requires_pre_deletion_access(app, alice, bob):
    # Alice creates a private node, soft-deletes it; bob (no access)
    # should not be able to view the tombstone (would leak metadata).
    n = _make_node(alice)
    n.deleted_at = datetime.utcnow()
    _db.session.commit()
    from backend.utils.privacy import (
        can_user_view_tombstone, _can_user_access_ignoring_deleted,
    )
    assert _can_user_access_ignoring_deleted(n, alice.id) is True
    assert _can_user_access_ignoring_deleted(n, bob.id) is False
    assert can_user_view_tombstone(n, alice.id) is True
    assert can_user_view_tombstone(n, bob.id) is False


# ── Public node tombstone is visible to all ─────────────────────────────

def test_public_node_tombstone_visible_to_all(app, alice, bob):
    n = _make_node(alice)
    n.privacy_level = "public"
    n.deleted_at = datetime.utcnow()
    _db.session.commit()
    from backend.utils.privacy import can_user_view_tombstone
    assert can_user_view_tombstone(n, alice.id) is True
    assert can_user_view_tombstone(n, bob.id) is True


# ── Soft-deleted nodes excluded from the Log ──────────────────────────────

def test_log_excludes_soft_deleted(app, alice):
    alive = _make_node(alice, content="alive")
    deleted = _make_node(alice, content="dead")
    deleted.deleted_at = datetime.utcnow()
    _db.session.commit()
    # The fixture's app only registers nodes_bp; add log_bp for this test.
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")
    client = app.test_client()
    _login(client, alice)
    resp = client.get("/api/log")
    assert resp.status_code == 200
    ids = [c["id"] for c in resp.json["nodes"]]
    assert alive.id in ids
    assert deleted.id not in ids


# ── 23. Direct URL to soft-deleted node returns 404 ────────────────────

def test_direct_url_to_soft_deleted_node_404s(app, alice):
    n = _make_node(alice)
    n.deleted_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    resp = client.get(f"/nodes/{n.id}")
    assert resp.status_code == 404


# ── Tombstone appears in ancestors when traversing through it ──────────

def test_tombstone_in_ancestor_breadcrumb(app, alice, bob):
    # Public node so bob has pre-deletion access via the breadcrumb walk
    # from his nested public reply.
    a_root = _make_node(alice)
    a_root.privacy_level = "public"
    b_reply = _make_node(bob, parent=a_root)
    b_reply.privacy_level = "public"
    a_root.deleted_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, bob)
    resp = client.get(f"/nodes/{b_reply.id}")
    assert resp.status_code == 200
    ancestors = resp.json["ancestors"]
    assert len(ancestors) == 1
    assert ancestors[0]["deleted"] is True
    assert ancestors[0]["id"] == a_root.id
    assert "content" not in ancestors[0]  # tombstone shell only


def test_tombstone_ancestor_hidden_without_pre_access(app, alice, bob):
    # Alice's node is private. Bob has no pre-deletion access. After
    # soft-delete, the ancestor must be omitted entirely from bob's
    # breadcrumb (not surfaced as a tombstone) — username/timestamp
    # would otherwise leak.
    a_root = _make_node(alice)  # private by default
    # Bob can post a reply only if alice's node is public OR shared. For
    # this test we manufacture the tree directly bypassing the API.
    b_reply = _make_node(bob, parent=a_root)
    b_reply.privacy_level = "public"
    a_root.deleted_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, bob)
    resp = client.get(f"/nodes/{b_reply.id}")
    assert resp.status_code == 200
    # Alice's tombstone must NOT appear: it was private pre-deletion, so
    # bob has no pre-deletion access. The ancestors list is empty.
    assert resp.json["ancestors"] == []


# ── 4. Cross-user descendant cascade across cleanup runs ────────────────

def test_cleanup_cascade_processes_tree_leaf_first(app, alice):
    """Leaf-first cascade: a parent's row stays as long as its (deleted)
    children's rows still exist. Once a child purges, the parent
    becomes eligible the next time the cleanup logic looks at it.

    Whether this happens within one run or across multiple runs
    depends on the order of the cleanup's candidate list (oldest
    deletion first) — both are correct behavior. The test verifies the
    invariant: a parent NEVER purges before all its children's rows
    are gone.
    """
    parent = _make_node(alice, content="parent")
    child = _make_node(alice, parent=parent, content="child")
    parent.deleted_at = datetime.utcnow() - timedelta(days=31)
    child.deleted_at = datetime.utcnow() - timedelta(days=31)
    _db.session.commit()
    pid, cid = parent.id, child.id

    from backend.tasks.node_cleanup import (
        _full_purge, _wipe_content_and_versions,
    )

    # Adversarial ordering: parent comes BEFORE child. Parent must NOT
    # purge in this iteration because the child's row still exists.
    p = Node.query.get(pid)
    cc = Node.query.filter_by(parent_id=p.id).count()
    assert cc == 1  # invariant precondition
    if cc == 0:
        _full_purge(p)
    elif p.content is not None:
        _wipe_content_and_versions(p)
    _db.session.commit()
    assert Node.query.get(pid) is not None  # parent kept
    assert Node.query.get(pid).content is None  # content wiped

    # Now process the child — purge.
    c = Node.query.get(cid)
    if Node.query.filter_by(parent_id=c.id).count() == 0:
        _full_purge(c)
    _db.session.commit()
    assert Node.query.get(cid) is None

    # Next pass touches the parent again. It now has zero children →
    # eligible for full purge.
    p = Node.query.get(pid)
    if Node.query.filter_by(parent_id=p.id).count() == 0:
        _full_purge(p)
    _db.session.commit()
    assert Node.query.get(pid) is None  # row gone after cascade


# ── 5b. LLM placeholder factory blocked on soft-deleted parent ─────────

def test_llm_placeholder_factory_blocked_on_soft_deleted_parent(app, alice):
    """The LLM placeholder factory at backend/utils/llm_nodes.py:67+
    uses with_for_update() on the parent and raises ParentDeletedError
    if the parent has deleted_at set. This is the second create-side
    code path that needs the Race A guard.
    """
    parent = _make_node(alice)
    parent.deleted_at = datetime.utcnow()
    _db.session.commit()

    from backend.utils.llm_nodes import create_llm_placeholder
    from backend.utils.node_deletion import ParentDeletedError

    raised = False
    try:
        create_llm_placeholder(
            parent.id, "claude-opus-4.6", alice.id, enqueue=False,
        )
    except ParentDeletedError:
        raised = True
    assert raised
    # No placeholder LLM child was created.
    assert Node.query.filter_by(parent_id=parent.id).count() == 0


# ── 17. Drafts referencing soft-deleted nodes ──────────────────────────

def test_drafts_filter_with_soft_deleted_targets(app, alice):
    """Plan §17:
    - Draft.node_id deleted: omit (return 404 from get_draft)
    - Draft.parent_id deleted: keep, null parent_id, surface warning
    """
    from backend.models import Draft
    from backend.routes.drafts import drafts_bp
    app.register_blueprint(drafts_bp, url_prefix="/drafts")
    client = app.test_client()
    _login(client, alice)

    # Setup: alive node, soft-deleted node, a draft against each as
    # parent_id, plus a draft against the deleted node as node_id.
    alive = _make_node(alice)
    dead = _make_node(alice)
    dead.deleted_at = datetime.utcnow()
    _db.session.commit()

    parent_draft = Draft(user_id=alice.id, parent_id=dead.id)
    parent_draft.set_content("draft body")
    _db.session.add(parent_draft)

    edit_draft = Draft(user_id=alice.id, node_id=dead.id)
    edit_draft.set_content("edit body")
    _db.session.add(edit_draft)
    _db.session.commit()

    # node_id branch: 404 (treat as gone).
    r = client.get(f"/drafts/?node_id={dead.id}")
    assert r.status_code == 404

    # parent_id branch: surface the saved content with parent_id null
    # and a warning flag.
    r = client.get(f"/drafts/?parent_id={dead.id}")
    assert r.status_code == 200
    assert r.json["parent_id"] is None
    assert r.json.get("parent_deleted") is True
    assert r.json["content"] == "draft body"


# ── 19. AI-rooted thread soft-deleted via human_owner_id ───────────────

def test_human_owner_can_delete_llm_rooted_thread(app, alice):
    """A system-prompt root may be owned by an LLM pseudo-user but have
    human_owner_id set to a real user. That user can soft-delete it
    via can_user_edit_node, even though they aren't the literal owner.
    """
    # Manufacture an "LLM" pseudo-user as the owner; alice is human_owner.
    llm_user = User(username="claude-test", twitter_id="llm-test")
    _db.session.add(llm_user)
    _db.session.commit()

    root = Node(
        user_id=llm_user.id, human_owner_id=alice.id,
        node_type="llm", llm_model="claude-test",
        privacy_level="private", ai_usage="none", token_count=1,
    )
    root.set_content("system prompt body")
    _db.session.add(root)
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    resp = client.delete(f"/nodes/{root.id}")
    assert resp.status_code == 200
    assert Node.query.get(root.id).deleted_at is not None


# ── 20, 21. Log display-swap rules with soft-deletion ──────────────────

def test_log_skips_deleted_first_child_of_system_prompt_root(app, alice):
    """§4a Case 1: when the thread root is a system prompt and the
    first child is soft-deleted, the Log card preview falls through to
    the next live child rather than rendering as [Node deleted].

    Implemented in log.py via filter(deleted_at IS NULL) on the
    first_child query.
    """
    from backend.models import (
        UserPrompt, NodeContextArtifact,
    )
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    # Build a system-prompt root + 2 children; soft-delete the first.
    prompt = UserPrompt(
        user_id=alice.id, prompt_key="default", title="t",
    )
    prompt.set_content("ignore me")
    _db.session.add(prompt)
    _db.session.commit()
    root = _make_node(alice)
    artifact = NodeContextArtifact(
        node_id=root.id, artifact_type="prompt", artifact_id=prompt.id,
    )
    _db.session.add(artifact)
    first = _make_node(alice, parent=root, content="first child")
    second = _make_node(alice, parent=root, content="second child body")
    first.deleted_at = datetime.utcnow()
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    r = client.get("/api/log")
    assert r.status_code == 200
    cards = [c for c in r.json["nodes"] if c["thread_root_id"] == root.id]
    assert len(cards) == 1
    # Falls through to second (alive) child, not the deleted first.
    assert cards[0]["id"] == second.id


def test_log_surfaces_thread_with_multi_level_partial_deletes(app, alice):
    """Successive partial deletes: R(deleted) → C(deleted) → G(alive).

    Each level was soft-deleted in a separate transaction (e.g. user
    deleted R "this only", then later deleted C "this only"). G is
    alive and accessible. Without walking the recursive CTE through
    tombstones, the alive_roots check would miss G (because C is
    excluded by the recursive arm's filter, the join from G onto C
    wouldn't fire, and G never enters the CTE result). The thread
    would disappear from Log even though the user has live content.
    """
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    r = _make_node(alice, content="root body")
    c = _make_node(alice, parent=r, content="child body")
    g = _make_node(alice, parent=c, content="grandchild alive")
    # First "this only" delete on R, then a separate one on C. Different
    # transactions in real life — same effect here: two deleted_at
    # timestamps, no descendants_walked propagation.
    r.deleted_at = datetime.utcnow()
    _db.session.commit()
    c.deleted_at = datetime.utcnow()
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    resp = client.get("/api/log")
    assert resp.status_code == 200
    cards = [card for card in resp.json["nodes"] if card["thread_root_id"] == r.id]
    # The thread MUST surface — G is alive and accessible. Without the
    # ignoring-deleted recursive arm, this would return 0 cards.
    assert len(cards) == 1, (
        f"Expected G's thread to surface via §4a Case 2 even with "
        f"two-level deletion; got {len(cards)} cards"
    )
    assert cards[0]["thread_root_id"] == r.id


def test_log_surfaces_deleted_root_with_alive_descendants(app, alice, bob):
    """§4a Case 2: a soft-deleted thread root whose subtree still has
    an alive accessible descendant must still surface in Log so the
    descendants are reachable.
    """
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    root = _make_node(alice, content="root body")
    # The root is private (a deleted public root stays out of the Log,
    # #516). bob's reply is public so accessible_nodes_filter passes.
    bob_reply = _make_node(bob, parent=root, content="bob reply")
    bob_reply.privacy_level = "public"
    root.deleted_at = datetime.utcnow()
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    r = client.get("/api/log")
    assert r.status_code == 200
    cards = [c for c in r.json["nodes"] if c["thread_root_id"] == root.id]
    # Root is deleted but its subtree has an alive reply → the thread
    # surfaces via §4a Case 2.
    assert len(cards) == 1
    # thread_root_id stays the actual (deleted) root so the kebab
    # targets it for further deletion; the card itself shows the alive
    # reply — and since that reply is Bob's, the card carries Bob's
    # name, not Alice's, over Bob's words.
    assert cards[0]["thread_root_id"] == root.id
    assert cards[0]["id"] == bob_reply.id
    assert cards[0]["preview"] == "bob reply"
    assert cards[0]["username"] == "bob"
    # Whether an entry is public is said of the user's own ones only (#990).
    assert "privacy_level" not in cards[0]


def test_log_hides_deleted_public_root_with_alive_public_reply(app, alice, bob):
    """#516: the Log lists private writing only. A deleted PUBLIC root
    stays out even when another user's public reply is still alive.
    """
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    root = _make_node(alice, content="root body")
    root.privacy_level = "public"
    bob_reply = _make_node(bob, parent=root, content="bob reply")
    bob_reply.privacy_level = "public"
    root.deleted_at = datetime.utcnow()
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    r = client.get("/api/log")
    assert r.status_code == 200
    assert [c for c in r.json["nodes"] if c["thread_root_id"] == root.id] == []
    assert [c for c in r.json["nodes"] if c["id"] == bob_reply.id] == []


def test_log_lists_deleted_public_root_with_own_private_reply(app, alice, bob):
    """A root published "this only" keeps the user's replies under it
    private. Deleting that public root alone leaves them reachable from
    the Log, and the card shows the user's own reply, not another
    user's newer public reply (#516 keeps that one out)."""
    from backend.routes.log import log_bp
    app.register_blueprint(log_bp, url_prefix="/api")

    root = _make_node(alice, content="root body")
    root.privacy_level = "public"
    own_reply = _make_node(alice, parent=root, content="my private reply")
    bob_reply = _make_node(bob, parent=root, content="bob reply")
    bob_reply.privacy_level = "public"
    root.deleted_at = datetime.utcnow()
    _db.session.commit()

    client = app.test_client()
    _login(client, alice)
    r = client.get("/api/log")
    assert r.status_code == 200
    cards = [c for c in r.json["nodes"] if c["thread_root_id"] == root.id]
    assert len(cards) == 1
    assert cards[0]["id"] == own_reply.id
    assert cards[0]["newest_node_id"] == own_reply.id
    assert cards[0]["preview"] == "my private reply"
    assert cards[0]["username"] == "alice"
    assert [c for c in r.json["nodes"] if c["id"] == bob_reply.id] == []

    # The user's own PUBLIC reply does not count: it is public writing.
    own_reply.privacy_level = "public"
    _db.session.commit()
    r = client.get("/api/log")
    assert [c for c in r.json["nodes"] if c["thread_root_id"] == root.id] == []


# ── 22. recent-context token counter excludes soft-deleted ─────────────

def test_recent_context_token_counter_excludes_deleted(app, alice):
    """Soft-deleted nodes' token_count must not contribute to the
    recent-context summarization threshold — otherwise a user who
    soft-deleted a 10k-token wall of text would keep tripping the
    "regenerate summary" trigger on static data.
    """
    alive = _make_node(alice, content="alive")
    alive.token_count = 100
    alive.ai_usage = "chat"
    deleted = _make_node(alice, content="dead")
    deleted.token_count = 100_000  # would dominate without the filter
    deleted.ai_usage = "chat"
    deleted.deleted_at = datetime.utcnow()
    _db.session.commit()

    from backend.tasks.recent_context import _count_total_eligible_tokens
    total = _count_total_eligible_tokens(alice.id)
    # Only the alive node contributes; the soft-deleted one is excluded
    # despite its huge token_count.
    assert total == 100


# ── §5a Export: tombstones in mixed threads ────────────────────────────

def test_export_includes_tombstones_in_mixed_thread(app, alice):
    """A thread with one alive + one soft-deleted node: export shows
    both, the deleted one as a `[Node deleted by author]` placeholder.
    """
    parent = _make_node(alice, content="parent body")
    child = _make_node(alice, parent=parent, content="child body")
    child.deleted_at = datetime.utcnow()
    _db.session.commit()

    from backend.routes.export_data import build_user_export_content
    content = build_user_export_content(alice, filter_ai_usage=False)
    assert content is not None
    assert "parent body" in content
    assert "[Node deleted by author]" in content
    # Child's actual content must NOT leak into the export.
    assert "child body" not in content


def test_export_skips_fully_deleted_thread(app, alice):
    """A thread where every node is soft-deleted: export excludes the
    entire tree (no rows).
    """
    parent = _make_node(alice, content="parent body")
    child = _make_node(alice, parent=parent, content="child body")
    parent.deleted_at = datetime.utcnow()
    child.deleted_at = datetime.utcnow()
    _db.session.commit()

    # Add an alive thread separately so build_user_export_content has
    # something to return — otherwise it returns None for "no nodes".
    other = _make_node(alice, content="other thread")

    from backend.routes.export_data import build_user_export_content
    content = build_user_export_content(alice, filter_ai_usage=False)
    assert content is not None
    assert "other thread" in content
    # Fully-deleted thread should be entirely absent.
    assert "parent body" not in content
    assert "child body" not in content
    # And no tombstone placeholder should leak through either — the
    # whole thread is gone.
    assert "[Node deleted by author]" not in content


# ── 16. Inline quote rendering distinguishes deleted vs inaccessible ────

def test_quote_resolver_deleted_vs_inaccessible(app, alice, bob):
    target = _make_node(alice, content="target body")
    # Public so bob has pre-deletion access.
    target.privacy_level = "public"
    _db.session.commit()
    target_id = target.id

    from backend.utils.quotes import get_quote_data, resolve_quotes

    # Alive: returns content.
    data = get_quote_data([target_id], bob.id)
    assert data[target_id]["content"] == "target body"

    # Soft-deleted with pre-access: returns deleted-True payload, no content.
    target.deleted_at = datetime.utcnow()
    _db.session.commit()
    data = get_quote_data([target_id], bob.id)
    assert data[target_id]["deleted"] is True
    assert data[target_id]["content"] is None

    # Resolver renders distinct strings.
    text = f"prefix {{quote:{target_id}}} suffix"
    rendered, _ = resolve_quotes(text, bob.id, for_llm=True)
    assert "deleted by author" in rendered

    # Privacy-blocked target: bob has no pre-access (private).
    target.privacy_level = "private"
    _db.session.commit()
    data = get_quote_data([target_id], bob.id)
    assert data[target_id] is None
    rendered, _ = resolve_quotes(text, bob.id, for_llm=True)
    assert "inaccessible" in rendered


def test_budgeted_export_preselects_before_loading(app, alice, monkeypatch):
    """A budgeted export ({user_recent_raw} on every reply) must window in
    SQL first and only touch the selected rows: loading every top-level
    node and running the per-thread alive check on each OOM-killed the
    worker on a 61k-node imported archive (2026-08-26)."""
    from backend.routes import export_data
    base = datetime(2026, 1, 1)
    for i in range(40):
        n = _make_node(alice, content=f"entry number {i:02d} " + "x" * 200)
        n.created_at = base + timedelta(days=i)
        n.token_count = 55  # the SQL window sums stored token_count
    _db.session.commit()

    calls = []
    real = export_data._thread_has_alive_node

    def counting(root_id):
        calls.append(root_id)
        return real(root_id)
    monkeypatch.setattr(export_data, "_thread_has_alive_node", counting)

    content = export_data.build_user_export_content(
        alice, max_tokens=400, filter_ai_usage=False)
    assert content is not None
    assert "entry number 39" in content          # newest first
    assert "entry number 00" not in content      # outside the window
    # No per-thread query at all: the window checks its own rows for an
    # alive one (#525), not each thread in the database.
    assert calls == []
    assert "**Total Threads:** 40" in content     # header still counts everything
    assert "Included Threads" in content


def test_cleanup_purge_clears_continuation_references(app, alice):
    """Deleting an agentic continuation turn leaves the interim node's
    continuation_node_id pointing at it (undelete restores the chain);
    the hard purge must clear that link or the FK blocks the DELETE."""
    interim = _make_node(alice, content="interim step")
    cont = _make_node(alice, parent=interim, content="follow-up turn")
    interim.continuation_node_id = cont.id
    cont.deleted_at = datetime.utcnow() - timedelta(days=31)
    _db.session.commit()
    cid = cont.id
    from backend.tasks.node_cleanup import _full_purge
    _full_purge(Node.query.get(cid))
    _db.session.commit()
    assert Node.query.get(cid) is None
    assert Node.query.get(interim.id).continuation_node_id is None


def test_full_purge_deletes_the_replys_reference_actions(app, alice):
    """What the reader did with a reply's recommendations (#352) points at
    the reply: the purge deletes those rows (not NULL — that would read as
    done outside any reply), or the FK blocks the DELETE every night."""
    from backend.models import ExternalItem, ReferenceAction
    reply = _make_node(alice, content="a reply that quoted a reference")
    reply.deleted_at = datetime.utcnow() - timedelta(days=31)
    item = ExternalItem(user_id=alice.id, source="twitter_bookmark",
                        external_id="111")
    item.set_content("a tweet")
    _db.session.add(item)
    _db.session.flush()
    _db.session.add(ReferenceAction(user_id=alice.id, item_id=item.id,
                                    node_id=reply.id, kind="verdict",
                                    value="good"))
    _db.session.add(ReferenceAction(user_id=alice.id, item_id=item.id,
                                    node_id=None, kind="read"))
    _db.session.commit()
    rid = reply.id
    from backend.tasks.node_cleanup import _full_purge
    _full_purge(Node.query.get(rid))
    _db.session.commit()
    assert Node.query.get(rid) is None
    assert [(a.kind, a.node_id) for a in ReferenceAction.query.all()] == [
        ("read", None)]


# ── 14c. The whole daily run, with Postgres' rules ──────────────────────
# Production runs on Postgres, these tests on sqlite, which differs in two
# ways the cleanup met: sqlite does not check foreign keys unless asked,
# and it has no server-side cursor for a streamed query to lose.

@pytest.fixture
def foreign_keys(app):
    """sqlite checks foreign keys from here on, as Postgres always does:
    a purge that leaves a row pointing at the node fails here too."""
    conn = _db.session.connection()
    conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    _db.session.commit()
    yield
    _db.session.rollback()
    _db.session.connection().exec_driver_sql("PRAGMA foreign_keys=OFF")
    _db.session.commit()


def _run_cleanup_recording_streams():
    """Run the daily cleanup; return its result and the statements it ran
    as a streamed query (yield_per / stream_results). On Postgres a
    streamed query reads through a server-side cursor, and the cleanup
    commits once per node, which closes that cursor: the next fetch
    raised "named cursor isn't valid anymore" (ProgrammingError), so
    every run with something to do stopped after its first 100 nodes,
    before the artifact purge and the audio sweep. sqlite streams
    nothing and never failed, so the test looks for the streams."""
    from sqlalchemy import event
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    streamed = []

    def record(conn, cursor, statement, params, context, executemany):
        if context.execution_options.get("stream_results"):
            streamed.append(statement.split("\n", 1)[0])

    event.listen(_db.engine, "before_cursor_execute", record)
    try:
        result = finalize_deleted_nodes()
    finally:
        event.remove(_db.engine, "before_cursor_execute", record)
    return result, streamed


def test_cleanup_run_finishes_past_the_first_batch(app, alice, foreign_keys):
    """More deleted nodes past the grace period than the old stream's
    first batch (100), a tombstone, and a deleted artifact pinned in a
    session: one run purges them all, then purges the artifact, and
    never streams a query across its commits."""
    from backend.models import NodeContextArtifact, UserArtifact
    old = datetime.utcnow() - timedelta(days=31)
    leaves = []
    for i in range(150):
        n = Node(user_id=alice.id, human_owner_id=alice.id,
                 node_type="user", privacy_level="private",
                 ai_usage="none", token_count=1)
        n.set_content(f"leaf {i}")
        n.deleted_at = old
        leaves.append(n)
    _db.session.add_all(leaves)
    _db.session.commit()
    parent = _make_node(alice, content="tombstone")
    _make_node(alice, parent=parent, content="alive reply")
    parent.deleted_at = old
    session_node = _make_node(alice, content="a session")
    artifact = UserArtifact(user_id=alice.id, kind="reading-list",
                            title="Reading list", generated_by="ai",
                            deleted_at=old)
    artifact.set_content("a list")
    _db.session.add(artifact)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(
        node_id=session_node.id, artifact_type="user_artifact",
        artifact_id=artifact.id))
    _db.session.commit()
    leaf_ids = [n.id for n in leaves]

    result, streamed = _run_cleanup_recording_streams()

    assert streamed == []
    assert (result["purged"], result["wiped"], result["errors"]) == (150, 1, 0)
    assert result["artifact_versions_purged"] == 1
    assert result["artifact_errors"] == 0
    assert result["orphan_sweep_failed"] is False
    assert Node.query.filter(Node.id.in_(leaf_ids)).count() == 0
    assert Node.query.get(parent.id).content is None
    assert UserArtifact.query.count() == 0
    assert NodeContextArtifact.query.filter_by(
        artifact_type="user_artifact").count() == 0


def test_cleanup_purges_nodes_a_share_points_at(app, alice, foreign_keys):
    """A share (#228) keeps pointers to the reply it was proposed in and,
    once revoked, to its soft-deleted public node. Both are foreign keys:
    the purge clears them, or Postgres refuses the DELETE every day and
    the nodes are never deleted. The share itself stays."""
    from backend.models import ShareDraft
    old = datetime.utcnow() - timedelta(days=31)
    reply = _make_node(alice, content="the proposal", node_type="llm")
    public = _make_node(alice, content="the published text")
    reply.deleted_at = old
    public.deleted_at = old
    share = ShareDraft(user_id=alice.id, status="revoked",
                       source_node_id=reply.id, public_node_id=public.id,
                       revoked_at=old)
    share.set_content("the published text")
    _db.session.add(share)
    _db.session.commit()
    rid, pid, sid = reply.id, public.id, share.id

    result, _ = _run_cleanup_recording_streams()

    assert (result["purged"], result["errors"]) == (2, 0)
    assert Node.query.get(rid) is None
    assert Node.query.get(pid) is None
    share = ShareDraft.query.get(sid)
    assert (share.source_node_id, share.public_node_id) == (None, None)


# ── Render-set prefetch + slim PUT (perf, 2026-09-02) ───────────────────

def test_get_node_prefetches_deks_for_ancestors_and_subtree(app, alice, monkeypatch):
    """GET /nodes/<id> collects the whole render set (ancestor chain +
    full subtree, not siblings) and hands its ciphertexts to one batched
    DEK prefetch before serializing anything."""
    from backend.utils import encryption
    root = _make_node(alice, content="root")
    focal = _make_node(alice, parent=root, content="focal")
    sibling = _make_node(alice, parent=root, content="sibling")
    child = _make_node(alice, parent=focal, content="child")
    grandchild = _make_node(alice, parent=child, content="grandchild")
    seen = []
    monkeypatch.setattr(encryption, "prefetch_deks",
                        lambda texts: seen.append(list(texts)) or 0)

    client = app.test_client()
    _login(client, alice)
    resp = client.get(f"/nodes/{focal.id}")
    assert resp.status_code == 200
    assert len(seen) == 1
    assert set(seen[0]) == {"root", "focal", "child", "grandchild"}
    assert "sibling" not in seen[0]
    # The tree itself is unchanged, and the ancestor's child_count comes
    # from the batched count query (root has focal + sibling).
    assert [a["id"] for a in resp.json["ancestors"]] == [root.id]
    assert resp.json["ancestors"][0]["child_count"] == 2
    assert resp.json["child_count"] == 1
    assert resp.json["children"][0]["children"][0]["id"] == grandchild.id


def test_update_node_returns_own_fields_without_the_tree(app, alice):
    root = _make_node(alice, content="root")
    n = _make_node(alice, parent=root, content="before")
    _make_node(alice, parent=n, content="child")
    client = app.test_client()
    _login(client, alice)
    resp = client.put(f"/nodes/{n.id}", json={"content": "after"})
    assert resp.status_code == 200
    node = resp.json["node"]
    assert node["id"] == n.id
    assert node["content"] == "after"
    assert node["privacy_level"] == "private"
    assert node["parent_user_id"] == alice.id
    assert "children" not in node and "ancestors" not in node


# ── Deleting the last entry of a system-prompt session ─────────────────

def _prompt_session(alice):
    """A text/voice session: system-prompt root with the key stamped."""
    root = _make_node(alice, content="system prompt text")
    root.prompt_key = "default"
    _db.session.commit()
    return root


def _impact(client, node_id, with_descendants=False):
    r = client.get(
        f"/nodes/{node_id}/delete-impact",
        query_string={"delete_descendants": "true" if with_descendants else "false"},
    )
    assert r.status_code == 200, r.json
    return r.json["orphaned_system_prompt_id"]


def test_delete_impact_flags_last_entry_under_system_prompt(app, alice):
    root = _prompt_session(alice)
    only = _make_node(alice, parent=root, content="the only entry")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, only.id) == root.id
    assert _impact(client, only.id, with_descendants=True) == root.id


def test_delete_impact_none_when_other_entries_remain(app, alice):
    root = _prompt_session(alice)
    first = _make_node(alice, parent=root, content="first")
    _make_node(alice, parent=root, content="second")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, first.id) is None


def test_delete_impact_depends_on_descendants_choice(app, alice):
    """Entry with its own replies: "this only" keeps the replies alive
    (not orphaned), "with my replies" empties the session."""
    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="entry")
    llm = _make_node(alice, parent=entry, content="llm reply", node_type="llm")
    _make_node(alice, parent=llm, content="follow-up")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, entry.id) is None
    assert _impact(client, entry.id, with_descendants=True) == root.id


def test_delete_impact_counts_other_users_replies_alice_can_see(app, alice, bob):
    """Remaining content is what the Log would show: Bob's public reply
    survives the cascade and keeps the session; his private reply is
    invisible to Alice, so for her the session is empty and the dialog
    offers the prompt. The Log's fallback agrees (see the log test)."""
    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="entry")
    public_reply = _make_node(bob, parent=entry, content="bob's public reply")
    public_reply.privacy_level = "public"
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, entry.id, with_descendants=True) is None

    public_reply.privacy_level = "private"
    _db.session.commit()
    assert _impact(client, entry.id, with_descendants=True) == root.id


def test_dialog_and_log_agree_when_only_an_invisible_reply_survives(app, alice, bob):
    """Alice's session → her entry → Bob's private reply. The Log card
    can't show Bob's reply, so it previews the prompt; the delete
    dialog must then offer the prompt too, and the flagged DELETE must
    take it. Both sides walk the tree with the same viewer filter."""
    _ensure_log_bp(app)
    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="entry")
    bobs = _make_node(bob, parent=entry, content="bob's private reply")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, entry.id, with_descendants=True) == root.id

    r = client.delete(f"/nodes/{entry.id}", query_string={
        "delete_descendants": "true", "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200, r.json
    assert r.json["orphaned_prompt_deleted"] == root.id
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is not None
    assert Node.query.get(entry.id).deleted_at is not None
    # Bob's reply is his: it stays alive under the tombstones.
    assert Node.query.get(bobs.id).deleted_at is None
    # And the session is gone from Alice's Log (nothing she can see is
    # alive under the deleted root).
    assert root.id not in _log_cards(app, alice)


def test_delete_response_lists_pinned_nodes_the_cascade_took(app, alice, bob):
    """Bob's root → Alice's P1 (pinned) → Bob's B2 → Alice's P2 (pinned).
    Deleting P1 with descendants takes P2 too; each pinned node is a Log
    card, so the response names them for the client to drop."""
    root = _make_node(bob, content="bob's root")
    p1 = _make_node(alice, parent=root, content="alice pinned 1")
    b2 = _make_node(bob, parent=p1, content="bob's reply")
    p2 = _make_node(alice, parent=b2, content="alice pinned 2")
    unrelated = _make_node(alice, parent=root, content="alice elsewhere")
    for n in (p1, p2, unrelated):
        n.pinned_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{p1.id}", query_string={"delete_descendants": "true"})
    assert r.status_code == 200, r.json
    assert sorted(r.json["deleted_pinned_ids"]) == sorted([p1.id, p2.id])
    _db.session.expire_all()
    assert Node.query.get(p2.id).deleted_at is not None
    assert Node.query.get(b2.id).deleted_at is None
    assert Node.query.get(unrelated.id).deleted_at is None
    # A tombstone is not pinned: the cascade clears the pin on the
    # descendant it takes as it does on the target, or the pin outlives
    # the node wherever pinned rows are listed without a deleted_at
    # filter (GET /api/dashboard).
    assert Node.query.get(p1.id).pinned_at is None
    assert Node.query.get(p2.id).pinned_at is None
    assert Node.query.get(unrelated.id).pinned_at is not None


def test_delete_impact_ignores_already_deleted_siblings(app, alice):
    root = _prompt_session(alice)
    gone = _make_node(alice, parent=root, content="already deleted")
    gone.deleted_at = datetime.utcnow()
    _db.session.commit()
    last = _make_node(alice, parent=root, content="last alive")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, last.id) == root.id


def test_delete_impact_none_for_plain_threads_and_roots(app, alice):
    plain = _make_node(alice, content="plain root")
    reply = _make_node(alice, parent=plain, content="only reply")
    session_root = _prompt_session(alice)
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, reply.id) is None       # root is not a prompt
    assert _impact(client, session_root.id) is None  # deleting the root itself
    assert _impact(client, plain.id) is None


def test_delete_impact_resolves_legacy_prompt_link(app, alice):
    """Roots from before the prompt_key column: the prompt is only a
    NodeContextArtifact link."""
    from backend.models import UserPrompt, NodeContextArtifact
    prompt = UserPrompt(user_id=alice.id, prompt_key="default", title="t")
    prompt.set_content("prompt")
    _db.session.add(prompt)
    _db.session.commit()
    root = _make_node(alice, content="system prompt text")
    _db.session.add(NodeContextArtifact(
        node_id=root.id, artifact_type="prompt", artifact_id=prompt.id,
    ))
    _db.session.commit()
    only = _make_node(alice, parent=root, content="the only entry")
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, only.id) == root.id


def test_delete_impact_403_for_others_nodes(app, alice, bob):
    root = _prompt_session(alice)
    only = _make_node(alice, parent=root, content="the only entry")
    client = app.test_client()
    _login(client, bob)
    r = client.get(f"/nodes/{only.id}/delete-impact")
    assert r.status_code == 403


def test_deleting_root_with_descendants_clears_the_orphaned_session(app, alice):
    """The dialog's "delete the prompt too" path: one DELETE on the root
    with descendants removes the prompt and the last entry together."""
    root = _prompt_session(alice)
    only = _make_node(alice, parent=root, content="the only entry")
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{root.id}", query_string={"delete_descendants": "true"})
    assert r.status_code == 200 and r.json["scheduled"] == 2
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is not None
    assert Node.query.get(only.id).deleted_at is not None


def test_delete_with_orphaned_prompt_flag_takes_the_prompt_too(app, alice):
    """The dialog's "delete the system prompt too" answer travels on the
    same DELETE as the entry, so one request tombstones both."""
    root = _prompt_session(alice)
    only = _make_node(alice, parent=root, content="the only entry")
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{only.id}", query_string={
        "delete_descendants": "false", "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200, r.json
    assert r.json["scheduled"] == 2
    assert r.json["orphaned_prompt_deleted"] == root.id
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is not None
    assert Node.query.get(only.id).deleted_at is not None


def _linked_prompt_session(alice):
    """A session whose instructions are a prompt version, with one entry."""
    from backend.models import NodeContextArtifact, UserPrompt
    prompt = UserPrompt(user_id=alice.id, prompt_key="textmode", title="t",
                        generated_by="user")
    prompt.set_content("prompt")
    _db.session.add(prompt)
    _db.session.flush()
    root = _make_node(alice, content="")
    root.prompt_key = "textmode"
    _db.session.add(NodeContextArtifact(
        node_id=root.id, artifact_type="prompt", artifact_id=prompt.id))
    _db.session.commit()
    return root, _make_node(alice, parent=root, content="the only entry")


def test_unasked_the_prompt_goes_while_it_is_a_prompt_version(app, alice):
    """A page that shows the instructions as one line doesn't ask about
    them: their text stays under Prompts (A.242)."""
    root, only = _linked_prompt_session(alice)
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{only.id}", query_string={
        "delete_orphaned_prompt": "unchanged"})
    assert r.status_code == 200, r.json
    assert r.json["orphaned_prompt_deleted"] == root.id


def test_unasked_a_prompt_changed_for_this_thread_is_not_taken(app, alice):
    """The page doesn't know of a change made in another tab, and the text
    exists in this entry alone: nothing is deleted until the user is
    asked. With another entry left there is nothing to ask."""
    root, only = _linked_prompt_session(alice)
    client = app.test_client()
    _login(client, alice)
    r = client.put(f"/nodes/{root.id}", json={
        "content": "My own words, only here", "detach_prompt": True})
    assert r.status_code == 200, r.json

    url, unasked = f"/nodes/{only.id}", {"delete_orphaned_prompt": "unchanged"}
    r = client.delete(url, query_string=unasked)
    assert (r.status_code, r.json["code"]) == (409, "instructions_changed")
    _db.session.expire_all()
    assert Node.query.get(only.id).deleted_at is None
    assert Node.query.get(root.id).deleted_at is None

    other = _make_node(alice, parent=root, content="another entry")
    r = client.delete(f"/nodes/{other.id}", query_string=unasked)
    assert r.status_code == 200 and r.json["orphaned_prompt_deleted"] is None

    # The answer to the question decides, as before.
    r = client.delete(url, query_string={"delete_orphaned_prompt": "true"})
    assert r.status_code == 200 and r.json["orphaned_prompt_deleted"] == root.id


def test_orphaned_prompt_that_was_pinned_is_listed_as_a_pinned_delete(app, alice):
    """`deleted_pinned_ids` tells the Log which pinned cards a delete
    took. A pinned prompt root that goes with its last entry is one of
    them, as a pinned node under the target is."""
    root = _prompt_session(alice)
    root.pinned_at = datetime.utcnow()
    only = _make_node(alice, parent=root, content="the only entry")
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{only.id}", query_string={
        "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200, r.json
    assert r.json["orphaned_prompt_deleted"] == root.id
    assert r.json["deleted_pinned_ids"] == [root.id]
    _db.session.expire_all()
    assert Node.query.get(root.id).pinned_at is None


def test_delete_with_orphaned_prompt_flag_keeps_the_prompt_when_content_remains(app, alice):
    """The flag is re-checked server-side: an entry that landed after the
    dialog's check (another device, the Voice chain) keeps the session."""
    root = _prompt_session(alice)
    first = _make_node(alice, parent=root, content="first")
    late = _make_node(alice, parent=root, content="arrived after the check")
    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{first.id}", query_string={
        "delete_descendants": "true", "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200, r.json
    assert r.json["scheduled"] == 1
    assert r.json["orphaned_prompt_deleted"] is None
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is None
    assert Node.query.get(late.id).deleted_at is None


def test_nothing_left_check_asks_for_one_alive_row(app, alice):
    """The re-check under the prompt root's lock is a yes/no question.
    It asks the database for one alive row (LIMIT 1) rather than
    fetching the session's whole subtree to look for one in Python while
    the lock is held."""
    from sqlalchemy import event

    root = _prompt_session(alice)
    first = _make_node(alice, parent=root, content="first")
    for i in range(5):
        _make_node(alice, parent=root, content=f"entry {i}")
    walks = []

    def on_execute(conn, cursor, statement, params, context, executemany):
        if "subtree_walk" in statement:
            walks.append(statement)

    client = app.test_client()
    _login(client, alice)
    event.listen(_db.engine, "before_cursor_execute", on_execute)
    try:
        r = client.delete(f"/nodes/{first.id}", query_string={
            "delete_orphaned_prompt": "true",
        })
    finally:
        event.remove(_db.engine, "before_cursor_execute", on_execute)
    assert r.status_code == 200 and r.json["orphaned_prompt_deleted"] is None
    assert len(walks) == 1, "the check is the request's only subtree walk"
    assert "LIMIT" in walks[0]


def test_orphaned_prompt_is_never_someone_elses_root(app, alice, bob):
    """Alice's reply is the last alive node in Bob's session: the prompt
    root is Bob's, so it is neither offered nor deleted."""
    root = _prompt_session(bob)
    entry = _make_node(bob, parent=root, content="bob's entry")
    reply = _make_node(alice, parent=entry, content="alice's reply")
    entry.deleted_at = datetime.utcnow()
    _db.session.commit()
    client = app.test_client()
    _login(client, alice)
    assert _impact(client, reply.id) is None
    r = client.delete(f"/nodes/{reply.id}", query_string={
        "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200 and r.json["orphaned_prompt_deleted"] is None
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is None


def _ensure_log_bp(app):
    """Register the Log blueprint — before the app's first request."""
    from backend.routes.log import log_bp
    if "log_bp" not in app.blueprints:
        app.register_blueprint(log_bp, url_prefix="/api")


def _log_cards(app, user):
    _ensure_log_bp(app)
    client = app.test_client()
    _login(client, user)
    r = client.get("/api/log")
    assert r.status_code == 200
    return {c["thread_root_id"]: c for c in r.json["nodes"]}


def test_log_prompt_session_falls_through_to_the_first_alive_descendant(app, alice):
    """Entries deleted "this node only" (or before the dialog offered the
    prompt too) leave the AI replies alive under tombstones. The card is
    then titled by the first alive descendant, not the prompt text."""
    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="entry")
    reply = _make_node(alice, parent=entry, content="the AI reply", node_type="llm")
    entry.deleted_at = datetime.utcnow()
    _db.session.commit()

    card = _log_cards(app, alice)[root.id]
    assert card["id"] == reply.id
    assert card["preview"] == "the AI reply"
    assert card["prompt_key"] == "default"

    # The reply count is the shown node's, not the root's (which has no
    # alive child at all).
    for i in range(3):
        _make_node(alice, parent=reply, content=f"follow-up {i}")
    card = _log_cards(app, alice)[root.id]
    assert card["child_count"] == 3

    # An alive direct child still wins over a deeper node, even one
    # created earlier.
    later_entry = _make_node(alice, parent=root, content="a later entry")
    card = _log_cards(app, alice)[root.id]
    assert card["id"] == later_entry.id


def test_log_entry_pinned_in_its_own_session_is_one_card(app, alice):
    """A session root whose display node is also a pinned row of the
    page must not yield two cards with the same id."""
    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="the entry")
    entry.pinned_at = datetime.utcnow()
    _db.session.commit()
    _ensure_log_bp(app)
    client = app.test_client()
    _login(client, alice)
    cards = client.get("/api/log").json["nodes"]
    assert [c["id"] for c in cards] == [entry.id]
    assert cards[0]["thread_root_id"] == root.id
    assert cards[0]["pinned_at"] is not None


def test_log_prompt_session_with_nothing_alive_shows_the_prompt(app, alice, monkeypatch):
    """A session whose root never got an entry (#187) or lost them all
    before this shipped still lists; its preview is read from the linked
    UserPrompt and that read joins the page's batched decrypt."""
    from backend.models import UserPrompt, NodeContextArtifact
    import backend.routes.log as log_module
    prompt = UserPrompt(user_id=alice.id, prompt_key="default", title="t")
    prompt.set_content("the prompt text")
    _db.session.add(prompt)
    _db.session.commit()
    root = _make_node(alice, content="")
    root.prompt_key = "default"
    _db.session.add(NodeContextArtifact(
        node_id=root.id, artifact_type="prompt", artifact_id=prompt.id,
    ))
    _db.session.commit()

    batches = []
    monkeypatch.setattr(log_module, "prefetch_deks", lambda cts: batches.append(list(cts)))
    card = _log_cards(app, alice)[root.id]
    assert card["id"] == root.id
    assert card["preview"] == "the prompt text"
    assert batches == [["the prompt text"]]


def test_locked_prompt_root_check_reads_the_row_again(app, alice):
    """Two tabs delete the last entry with "also delete the prompt". The
    second tab loaded the root before the first tab's commit; its check
    under the lock must see the root already deleted (and not tombstone
    it again, restarting the purge grace period)."""
    from sqlalchemy import update
    from backend.utils.node_deletion import prompt_root_of

    root = _prompt_session(alice)
    entry = _make_node(alice, parent=root, content="the only entry")
    # This session's copy of the root says it is alive...
    assert prompt_root_of(entry, alice.id) is root
    assert root.deleted_at is None
    # ...while the row in the database is deleted by the other tab (an
    # UPDATE that does not synchronize the session leaves the
    # identity-map copy untouched, exactly like another connection's
    # commit).
    _db.session.execute(
        update(Node).where(Node.id == root.id).values(deleted_at=datetime.utcnow()),
        execution_options={"synchronize_session": False},
    )
    assert root.deleted_at is None
    assert prompt_root_of(entry, alice.id, lock=True) is None


def test_deleting_the_prompt_too_drops_its_public_pages(app, alice, monkeypatch):
    """A public session's prompt root has cached public pages (its node
    page, the /@user page, the sitemap). Deleting a private entry with
    "also delete the system prompt" takes the root too, so those pages
    must be dropped from the cache — not only the entry's."""
    from backend.utils import public_cache

    root = _prompt_session(alice)
    root.privacy_level = "public"
    only = _make_node(alice, parent=root, content="the only entry")
    _db.session.commit()
    dropped = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: dropped.extend(paths))

    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{only.id}", query_string={
        "delete_orphaned_prompt": "true",
    })
    assert r.status_code == 200 and r.json["orphaned_prompt_deleted"] == root.id
    assert {f"/node/{root.id}", "/@alice", "/sitemap.xml"} <= set(dropped)


def test_cascade_drops_the_pages_of_public_descendants(app, alice, monkeypatch):
    """Deleting a private entry with its descendants takes a public reply
    under it: that reply's own page leaves the cache too."""
    from backend.utils import public_cache

    root = _make_node(alice, content="private root")
    public_reply = _make_node(alice, parent=root, content="public reply")
    public_reply.privacy_level = "public"
    _db.session.commit()
    dropped = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: dropped.extend(paths))

    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{root.id}", query_string={"delete_descendants": "true"})
    assert r.status_code == 200 and r.json["scheduled"] == 2
    assert {f"/node/{public_reply.id}", f"/node/{root.id}", "/@alice"} <= set(dropped)


def test_subtree_walk_ends_a_parent_cycle_at_its_first_repeat(app, alice):
    """Corrupt data with a parent cycle must end the downward walk at
    the first repeat, not after a depth cap's worth of rounds: a cap
    bounds rounds, not rows, so everything hanging off the cycle is
    re-walked on every round (100,000 × the hanging nodes for a two-node
    cycle — a Log page with such a pinned node took 23 s per 100 nodes
    under the cycle). No lowered limit here: the real walk, a pinned node
    on the cycle, nodes hanging off it, and the Log request itself."""
    from sqlalchemy import func
    from backend.utils import thread_tree

    p = _make_node(alice, content="p")
    q = _make_node(alice, parent=p, content="q")
    p.parent_id = q.id  # p → q → p (SQLite does not enforce the FK tree)
    p.pinned_at = datetime.utcnow()
    _db.session.commit()
    hanging = [_make_node(alice, parent=q, content=f"off the cycle {i}") for i in range(100)]

    # Every node once: p at depth 0, q, then the 100 under q. Counted
    # through a LIMIT: a walk that lost its cycle guard never ends, and
    # an unbounded count over it would hang the job until the CI timeout
    # where this fails at once with 1000 != 102 (SQLite and Postgres
    # both produce a recursive CTE's rows only as they are fetched).
    walk = thread_tree.subtree_walk([p.id], alice.id)
    walked = _db.session.query(walk.c.id).limit(1000).subquery()
    assert _db.session.query(func.count()).select_from(walked).scalar() == 2 + len(hanging)
    assert {r.id for r in thread_tree.subtree_rows(p.id, alice.id)} == {
        q.id, *(n.id for n in hanging),
    }

    # The pinned node's card comes from that same walk (its thread root
    # is never found — the chain up has no end — so the card is its own).
    card = _log_cards(app, alice)[p.id]
    assert card["id"] == p.id
    assert card["newest_node_id"] == hanging[-1].id


@pytest.mark.parametrize("failing", [
    "the public-ids query", "the root walk", "the cache drop",
])
def test_committed_delete_answers_200_when_the_cache_step_fails(
        app, alice, monkeypatch, caplog, failing):
    """The public-page invalidation runs after the commit. When it fails
    (a dropped connection, a statement timeout on a long id list) the
    node is already gone: the client must hear 200, not a 500 that keeps
    the card as if nothing had happened. The failure is logged and the
    session rolled back — on Postgres a failed statement aborts the
    transaction, so anything run on the session afterwards would fail
    too. Each part of the step fails in turn, the SQL ones inside the
    DBAPI call, where a statement timeout surfaces."""
    import sqlite3
    from sqlalchemy import event
    from backend.utils import public_cache

    root = _make_node(alice, content="public root")
    root.privacy_level = "public"
    _db.session.commit()

    failing_sql = {
        "the public-ids query": "public_slug IS NOT NULL",
        "the root walk": "thread_root_walk",
    }.get(failing)
    failed = []

    def do_execute(cursor, statement, parameters, context):
        if failing_sql and failing_sql in statement:
            failed.append(statement)
            raise sqlite3.OperationalError("canceling statement due to statement timeout")

    def drop_fails(*paths):
        failed.append(paths)
        raise RuntimeError("the cache drop failed")
    if failing_sql is None:
        monkeypatch.setattr(public_cache, "invalidate", drop_fails)

    client = app.test_client()
    _login(client, alice)
    event.listen(_db.engine, "do_execute", do_execute)
    try:
        with caplog.at_level("ERROR"):
            r = client.delete(f"/nodes/{root.id}")
    finally:
        event.remove(_db.engine, "do_execute", do_execute)
    assert len(failed) == 1, f"{failing} never ran, so nothing failed"
    assert r.status_code == 200, r.json
    assert r.json["scheduled"] == 1
    assert "could not be dropped from the cache" in caplog.text
    assert not _db.session().in_transaction()
    _db.session.expire_all()
    assert Node.query.get(root.id).deleted_at is not None


def _delete_and_record_cache_step(app, user, node_id, **query):
    """DELETE `node_id` as `user`. Returns the response and every SQL
    statement the request ran after its commit — its cache step — as
    (statement, parameters) pairs."""
    from sqlalchemy import event

    after_commit = None

    def on_commit(conn):
        nonlocal after_commit
        after_commit = []

    def on_execute(conn, cursor, statement, params, context, executemany):
        if after_commit is not None:
            after_commit.append((statement, params))

    client = app.test_client()
    _login(client, user)
    event.listen(_db.engine, "commit", on_commit)
    event.listen(_db.engine, "after_cursor_execute", on_execute)
    try:
        r = client.delete(f"/nodes/{node_id}", query_string=query)
    finally:
        event.remove(_db.engine, "commit", on_commit)
        event.remove(_db.engine, "after_cursor_execute", on_execute)
    assert after_commit is not None, "the request never committed"
    return r, after_commit


def test_cache_step_after_a_cascade_asks_the_database_on_ids(app, alice, monkeypatch):
    """Which of the deleted nodes are public is answered in SQL, on ids:
    a cascade can take tens of thousands of nodes, and loading their
    rows (content included) to read two columns is the whole-subtree
    load that has run staging out of memory. Every statement after the
    commit is held to that, not only the id-list one: loading the nodes
    one at a time, or fetching every deleted id to pick the public ones
    in Python, fails here. Nothing deleted → the target alone is asked
    about (never an empty `IN ()`)."""
    from backend.utils import public_cache

    root = _make_node(alice, content="private root")
    replies = [_make_node(alice, parent=root, content=f"reply {i}") for i in range(3)]
    replies[1].privacy_level = "public"
    _db.session.commit()
    gone = {root.id, *(n.id for n in replies)}
    dropped = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: dropped.extend(paths))

    r, cache_step = _delete_and_record_cache_step(
        app, alice, root.id, delete_descendants="true")
    assert r.status_code == 200 and r.json["scheduled"] == 4
    # No statement of the step reads a node's content, by id list or
    # one node at a time.
    assert not [s for s, _ in cache_step if "node.content" in s]
    # The deleted ids go to the database once, and that statement keeps
    # the public ones in its WHERE: the private replies never reach
    # Python.
    with_the_ids = [s for s, params in cache_step if gone <= set(params)]
    assert len(with_the_ids) == 1
    where = with_the_ids[0].split("WHERE", 1)[1]
    assert "public_slug IS NOT NULL" in where and "privacy_level =" in where
    # The public reply's page and the root's pages go, and with them the
    # id URL of every node of the thread (an id-only walk down from the
    # root: each of those URLs serves the thread's page).
    assert {f"/node/{replies[1].id}", f"/node/{root.id}", "/@alice"} <= set(dropped)
    assert f"/node/{replies[0].id}" in dropped

    # A repeated DELETE tombstones nothing. The step still asks about
    # the target, whose pages may be cached yet, so the id list is never
    # empty; this target is private, which ends the step there.
    del dropped[:]
    r, cache_step = _delete_and_record_cache_step(app, alice, root.id)
    assert r.status_code == 200 and r.json["scheduled"] == 0
    assert len(cache_step) == 1
    statement, params = cache_step[0]
    assert root.id in params and "node.content" not in statement
    assert dropped == []


def test_repeated_delete_of_a_public_tombstone_still_drops_its_pages(
        app, alice, monkeypatch):
    """A DELETE on a node that is already a tombstone flags nothing, but
    its public pages can still be cached: the first request's cache step
    failed (it never raises, the client heard 200), or a render that
    began before the delete stored its page after the drop. The repeat
    (a second tab, a retry) drops them all the same."""
    from backend.utils import public_cache

    root = _make_node(alice, content="public root")
    root.privacy_level = "public"
    _db.session.commit()
    drops = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: drops.append(set(paths)))

    client = app.test_client()
    _login(client, alice)
    for scheduled in (1, 0):
        r = client.delete(f"/nodes/{root.id}")
        assert r.status_code == 200 and r.json["scheduled"] == scheduled
    assert len(drops) == 2
    for paths in drops:
        assert {f"/node/{root.id}", "/@alice", "/sitemap.xml"} <= paths


def test_cascade_from_a_public_tombstone_drops_the_targets_page_too(
        app, alice, monkeypatch):
    """The target was deleted "this node only" earlier; now the same
    DELETE comes with descendants. It tombstones the private reply only,
    and the public target's own page is dropped with it."""
    from backend.utils import public_cache

    root = _make_node(alice, content="alice's root")
    target = _make_node(alice, parent=root, content="public, already deleted")
    target.privacy_level = "public"
    target.deleted_at = datetime.utcnow()
    reply = _make_node(alice, parent=target, content="private reply")
    _db.session.commit()
    dropped = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: dropped.extend(paths))

    client = app.test_client()
    _login(client, alice)
    r = client.delete(f"/nodes/{target.id}", query_string={"delete_descendants": "true"})
    assert r.status_code == 200 and r.json["scheduled"] == 1
    assert f"/node/{target.id}" in dropped
    # The thread's other id URLs go too (an id-only walk down from the
    # root), the private reply's among them.
    assert f"/node/{reply.id}" in dropped


def test_cache_step_walks_up_the_thread_once_however_much_the_cascade_took(
        app, alice, monkeypatch):
    """Every node one delete takes lives in the target's thread, so the
    cache step finds the thread root with one walk up from the target. A
    walk from each deleted public node costs the sum of their depths:
    N(N+1)/2 rows for a public chain of N, which was 1.8 s after the
    commit at N = 4,000. What the step asks the database must not grow
    with the cascade: the same number of statements, and a root walk
    that starts from the same single node."""
    from backend.utils import public_cache

    dropped = []
    monkeypatch.setattr(public_cache, "invalidate", lambda *paths: dropped.extend(paths))

    def cache_step_of_a_public_chain(length):
        chain = [_make_node(alice, content="public root")]
        for i in range(length):
            chain.append(_make_node(alice, parent=chain[-1], content=f"reply {i}"))
        for n in chain:
            n.privacy_level = "public"
        _db.session.commit()
        page_paths = {f"/node/{n.id}" for n in chain}
        r, cache_step = _delete_and_record_cache_step(
            app, alice, chain[0].id, delete_descendants="true")
        assert r.status_code == 200 and r.json["scheduled"] == length + 1
        # Every public node's own page is dropped all the same.
        assert page_paths <= set(dropped)
        return cache_step

    short, long = cache_step_of_a_public_chain(3), cache_step_of_a_public_chain(30)
    assert len(short) == len(long)
    walks = [[params for s, params in step if "thread_root_walk" in s]
             for step in (short, long)]
    assert [len(w) for w in walks] == [1, 1]
    # One start id either way: the walk binds as many parameters for
    # the chain of 30 as for the chain of 3.
    assert len(walks[0][0]) == len(walks[1][0])


# ── A deleted reply's other text columns go with its content ────────────

_TOOL_META = (
    '[{"name": "semantic_search", "input": {"query": "walks by the river"},'
    ' "status": "success", "matches": []},'
    ' {"name": "update_artifact", "input": {"title": "River notes"}}]')


def _deleted_reply_with_follow_up(alice, days=31):
    root = _make_node(alice, content="question")
    reply = _make_node(alice, parent=root, content="answer", node_type="llm")
    reply.tool_calls_meta = _TOOL_META
    reply.streaming_content = "part of the answer"
    reply.llm_task_warnings = '["warning text"]'
    reply.llm_task_error = "error text"
    reply.transcription_error = "transcription note"
    follow_up = _make_node(alice, parent=reply, content="follow-up")
    reply.deleted_at = datetime.utcnow() - timedelta(days=days)
    _db.session.commit()
    return reply, follow_up


def _text_columns(node_id):
    _db.session.expire_all()
    row = _db.session.get(Node, node_id)
    return (row.content, row.tool_calls_meta, row.streaming_content,
            row.llm_task_warnings, row.llm_task_error,
            row.transcription_error)


def test_cleanup_clears_tool_record_and_notes_of_a_deleted_reply(app, alice):
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    reply, follow_up = _deleted_reply_with_follow_up(alice)

    finalize_deleted_nodes()

    assert _text_columns(reply.id) == (None,) * 6
    row = _db.session.get(Node, reply.id)
    assert row.deleted_at is not None          # the row stays as the anchor
    kept = _db.session.get(Node, follow_up.id)
    assert kept.deleted_at is None and kept.get_content() == "follow-up"


def test_cleanup_clears_a_reply_whose_content_went_on_an_earlier_run(
        app, alice):
    """A row whose content an earlier run cleared, with the tool record
    still set: the next run clears the rest, and a run after that has
    nothing to do with it."""
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    reply, _ = _deleted_reply_with_follow_up(alice)
    reply.content = None
    _db.session.commit()

    finalize_deleted_nodes()
    assert _text_columns(reply.id) == (None,) * 6

    assert finalize_deleted_nodes()["wiped"] == 0


def test_cleanup_keeps_everything_inside_the_grace_period(app, alice):
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    reply, _ = _deleted_reply_with_follow_up(alice, days=3)

    finalize_deleted_nodes()

    content, meta, streaming, warnings, error, note = _text_columns(reply.id)
    assert content is not None and meta == _TOOL_META
    assert (streaming, warnings, error, note) == (
        "part of the answer", '["warning text"]', "error text",
        "transcription note")


def test_cleanup_leaves_a_living_reply_alone(app, alice):
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    root = _make_node(alice, content="question")
    reply = _make_node(alice, parent=root, content="answer", node_type="llm")
    reply.tool_calls_meta = _TOOL_META
    _db.session.commit()

    finalize_deleted_nodes()

    assert _text_columns(reply.id)[1] == _TOOL_META
