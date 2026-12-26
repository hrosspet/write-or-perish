"""Tests for Public Forum v1 (#228, SHARE_V1 family).

Covers: publish→public-node extraction (+ back-link), revoke/delete taking
the node down, the members feed (public roots only), the unauthenticated
thread endpoint (public subtree only, 404 parity for private/deleted),
public-reply enforcement on node creation, and the LLM ownership guard.

Mirrors test_textmode.py's mocking pattern (celery + LLM task module).
"""
import os
import sys
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())
sys.modules.setdefault("ffmpeg", MagicMock())

_mock_llm_task_module = MagicMock()
_mock_task_result = MagicMock()
_mock_task_result.id = "fake-task-id"
_mock_llm_task_module.generate_llm_response.delay.return_value = (
    _mock_task_result
)
# Installed in sys.modules by the app fixture, for that test only
# (module_stubs.stub_module).

import pytest  # noqa: E402
from flask import Flask, g  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login          # noqa: E402
from backend.extensions import db as _db         # noqa: E402
from backend.tests.module_stubs import stub_module  # noqa: E402
from backend.models import User, Node, ShareDraft  # noqa: E402
import backend.models as _real_backend_models    # noqa: E402


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["SHARE_V1"] = True
    app.config["DEFAULT_LLM_MODEL"] = "gpt-5"
    app.config["SUPPORTED_MODELS"] = {
        "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
    }

    _db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.share import share_bp
    from backend.routes.commons import commons_bp
    from backend.routes.nodes import nodes_bp
    from backend.routes.log import log_bp
    app.register_blueprint(share_bp, url_prefix="/api/share")
    app.register_blueprint(commons_bp, url_prefix="/api/commons")
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(log_bp, url_prefix="/api")
    return app


@pytest.fixture
def app(monkeypatch):
    # Through monkeypatch, so a test's own stub of the module
    # (monkeypatch.setitem) is undone first and the module before
    # this one comes back last.
    stub_module(monkeypatch, "backend.tasks.llm_completion",
                _mock_llm_task_module)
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
        author = User(username="author", default_ai_usage="chat",
                      public_sharing_enabled=True)
        visitor = User(username="visitor", default_ai_usage="chat",
                       public_sharing_enabled=True)
        _db.session.add_all([author, visitor])
        _db.session.commit()
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        del sys.modules[k]
    sys.modules.update(saved)


def _client_for(app, username):
    client = app.test_client()
    user = User.query.filter_by(username=username).first()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True
    return client


def _mk_share_draft(username="author", content="a public thought"):
    user = User.query.filter_by(username=username).first()
    share = ShareDraft(user_id=user.id, share_type="insight", status="draft")
    share.set_content(content)
    _db.session.add(share)
    _db.session.commit()
    return share


def _mk_node(username, content, parent=None, privacy="public",
             ai_usage="chat", node_type="user"):
    user = User.query.filter_by(username=username).first()
    node = Node(user_id=user.id, human_owner_id=user.id,
                parent_id=parent.id if parent else None,
                node_type=node_type, privacy_level=privacy,
                ai_usage=ai_usage)
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


# ── Publish → public node ────────────────────────────────────────────────

def test_publish_creates_public_root_node(app):
    client = _client_for(app, "author")
    share = _mk_share_draft()
    r = client.post(f"/api/share/{share.id}/publish")
    assert r.status_code == 200
    body = r.get_json()
    assert body["public_node_id"] is not None
    node = Node.query.get(body["public_node_id"])
    assert node.parent_id is None
    assert node.privacy_level == "public"
    assert node.get_content() == "a public thought"
    assert node.ai_usage == "chat"  # follows the author's default


def test_publish_backlinks_source_node(app):
    client = _client_for(app, "author")
    origin = _mk_node("author", "proposal origin", privacy="private")
    share = _mk_share_draft()
    share.source_node_id = origin.id
    _db.session.commit()
    r = client.post(f"/api/share/{share.id}/publish")
    assert r.status_code == 200
    assert Node.query.get(origin.id).linked_node_id == \
        r.get_json()["public_node_id"]


def test_revoke_soft_deletes_public_node(app):
    client = _client_for(app, "author")
    share = _mk_share_draft()
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    r = client.post(f"/api/share/{share.id}/revoke")
    assert r.status_code == 200
    # Pointer kept for identity-follows-content republish.
    assert r.get_json()["public_node_id"] == node_id
    assert Node.query.get(node_id).deleted_at is not None


def test_delete_published_share_takes_node_down(app):
    client = _client_for(app, "author")
    share = _mk_share_draft()
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    assert client.delete(f"/api/share/{share.id}").status_code == 200
    assert Node.query.get(node_id).deleted_at is not None


def test_deleting_public_node_via_node_ui_revokes_share(app):
    """Deleting the public node directly (kebab menu) must reconcile the
    ShareDraft — deleting IS revoking."""
    client = _client_for(app, "author")
    share = _mk_share_draft()
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    r = client.delete(f"/api/nodes/{node_id}")
    assert r.status_code == 200
    _db.session.expire_all()
    reconciled = ShareDraft.query.get(share.id)
    assert reconciled.status == "revoked"
    assert reconciled.public_node_id == node_id  # kept for republish


def test_republish_unchanged_restores_same_node_and_discussion(app):
    """Identity follows content: unchanged republish undeletes the SAME
    node, so existing discussion reattaches."""
    client = _client_for(app, "author")
    share = _mk_share_draft()
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    reply = _mk_node("visitor", "a reply", parent=Node.query.get(node_id))
    client.post(f"/api/share/{share.id}/revoke")
    assert Node.query.get(node_id).deleted_at is not None

    r = client.post(f"/api/share/{share.id}/publish")
    assert r.status_code == 200
    assert r.get_json()["public_node_id"] == node_id  # same node
    assert Node.query.get(node_id).deleted_at is None  # restored

    anon = app.test_client()
    thread = anon.get(f"/api/commons/node/{node_id}").get_json()["thread"]
    assert [c["id"] for c in thread["children"]] == [reply.id]


def test_republish_edited_creates_new_node(app):
    """Edited content severs the old discussion — replies referred to the
    old text."""
    client = _client_for(app, "author")
    share = _mk_share_draft()
    old_node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    client.post(f"/api/share/{share.id}/revoke")
    r = client.patch(f"/api/share/{share.id}",
                     json={"content": "a public thought, sharpened"})
    assert r.status_code == 200

    r = client.post(f"/api/share/{share.id}/publish")
    new_node_id = r.get_json()["public_node_id"]
    assert new_node_id != old_node_id
    assert Node.query.get(old_node_id).deleted_at is not None  # stays down
    assert Node.query.get(new_node_id).get_content() == \
        "a public thought, sharpened"


def test_log_excludes_public_roots(app):
    """The Log is the private diary: public roots (extracted duplicates of
    their private origins) don't echo there."""
    client = _client_for(app, "author")
    _mk_node("author", "private root", privacy="private")
    _mk_node("author", "public root")
    r = client.get("/api/log?page=1&per_page=20")
    assert r.status_code == 200
    previews = [n["preview"] for n in r.get_json()["nodes"]]
    assert any("private root" in p for p in previews)
    assert not any("public root" in p for p in previews)


def test_direct_public_root_gets_slug_at_creation(app):
    client = _client_for(app, "author")
    r = client.post("/api/nodes/",
                    json={"content": "Straight to the commons",
                          "privacy_level": "public", "ai_usage": "chat"})
    assert r.status_code == 201
    node = Node.query.get(r.get_json()["id"])
    assert node.public_slug == "straight-to-the-commons"


def test_public_page_includes_direct_public_roots(app):
    """Public roots created outside the share pipeline (craft path) still
    appear on the author's public page — everything public has a home."""
    client = _client_for(app, "author")
    share = _mk_share_draft(content="via the pipeline")
    client.post(f"/api/share/{share.id}/publish")
    _mk_node("author", "direct public root")

    anon = app.test_client()
    body = anon.get("/api/share/public/author").get_json()["shares"]
    contents = [x["content"] for x in body]
    assert "via the pipeline" in contents
    assert "direct public root" in contents
    direct = next(x for x in body if x["content"] == "direct public root")
    assert direct["share_type"] is None


def test_public_page_caps_content_to_preview(app):
    """The public page shows Commons-style previews, not full nodes."""
    client = _client_for(app, "author")
    share = _mk_share_draft(content="x" * 2000)
    client.post(f"/api/share/{share.id}/publish")
    anon = app.test_client()
    item = anon.get("/api/share/public/author").get_json()["shares"][0]
    assert len(item["content"]) == 601  # 600 chars + ellipsis
    assert item["content"].endswith("…")


def test_pinned_share_leads_the_public_page(app):
    """Pinning a share's public node features it at the top of the public
    page regardless of publish order."""
    from datetime import datetime
    client = _client_for(app, "author")
    older = _mk_share_draft(content="older piece")
    newer = _mk_share_draft(content="newer piece")
    older_node = client.post(
        f"/api/share/{older.id}/publish").get_json()["public_node_id"]
    client.post(f"/api/share/{newer.id}/publish")

    anon = app.test_client()
    contents = [x["content"] for x in anon.get(
        "/api/share/public/author").get_json()["shares"]]
    assert contents == ["newer piece", "older piece"]

    node = Node.query.get(older_node)
    node.pinned_at = datetime.utcnow()
    node.pinned_by = node.human_owner_id
    _db.session.commit()

    body = anon.get("/api/share/public/author").get_json()["shares"]
    assert [x["content"] for x in body] == ["older piece", "newer piece"]
    assert body[0]["pinned"] is True
    assert body[1]["pinned"] is False


def test_member_surfaces_require_user_opt_in(app):
    """Dark ship (#228): env flag on, user opt-in OFF → member surfaces
    404; the toggle state travels in the dashboard payload elsewhere."""
    dark = User(username="darkuser", default_ai_usage="chat")
    _db.session.add(dark)
    _db.session.commit()
    client = _client_for(app, "darkuser")
    assert client.get("/api/commons/feed").status_code == 404
    assert client.get("/api/share").status_code == 404
    # Anonymous surfaces stay env-gated only — published content remains
    # reachable regardless of any one viewer's toggle.
    author_client = _client_for(app, "author")
    share = _mk_share_draft(content="still public")
    author_client.post(f"/api/share/{share.id}/publish")
    anon = app.test_client()
    assert anon.get("/api/share/public/author").status_code == 200


def test_childless_tombstones_are_pruned_from_threads(app):
    """A deleted node with no living descendants disappears from the
    thread entirely; one anchoring a living reply stays as a tombstone."""
    author = _client_for(app, "author")
    root = _mk_node("author", "root piece")
    leaf = _mk_node("visitor", "soon deleted", parent=root)
    anchor = _mk_node("visitor", "also deleted", parent=root)
    keeper = _mk_node("author", "still alive", parent=anchor)
    from datetime import datetime
    leaf.deleted_at = datetime.utcnow()
    anchor.deleted_at = datetime.utcnow()
    _db.session.commit()

    detail = author.get(f"/api/nodes/{root.id}").get_json()
    kids = detail["children"]
    # The childless tombstone is gone; the anchoring one remains with its
    # living child inside.
    assert len(kids) == 1
    assert kids[0]["id"] == anchor.id
    assert kids[0].get("deleted") or "[Node deleted]" in str(kids[0])
    assert kids[0]["children"][0]["content"] == "still alive"
    assert detail["child_count"] == 1


# ── Permalinks (#228 slugs) ──────────────────────────────────────────────

def test_publish_assigns_readable_slug_and_permalink(app):
    from backend.utils.slugs import slugify
    assert slugify("Příliš žluťoučký kůň! #test") == "prilis-zlutoucky-kun-test"
    assert slugify("") == ""

    client = _client_for(app, "author")
    share = _mk_share_draft(content="Consent is the hard part of AI")
    body = client.post(f"/api/share/{share.id}/publish").get_json()
    assert body["permalink"] == "/@author/consent-is-the-hard-part-of-ai"
    node = Node.query.get(body["public_node_id"])
    assert node.public_slug == "consent-is-the-hard-part-of-ai"


def test_slug_dedupes_per_owner(app):
    client = _client_for(app, "author")
    s1 = _mk_share_draft(content="same words")
    s2 = _mk_share_draft(content="same words")
    p1 = client.post(f"/api/share/{s1.id}/publish").get_json()["permalink"]
    p2 = client.post(f"/api/share/{s2.id}/publish").get_json()["permalink"]
    assert p1 == "/@author/same-words"
    assert p2 == "/@author/same-words-2"


def test_private_node_keeps_slug_but_advertises_no_permalink(app):
    """#263: flipping a published node to private keeps public_slug on the
    row (republishing restores the URL) but GET /api/nodes/<id> must stop
    emitting the permalink — the resolver is public-only, so NodeDetail
    would rewrite the owner's address bar to a 404. Public again → back."""
    client = _client_for(app, "author")
    share = _mk_share_draft(content="now you see it")
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]
    assert client.get(f"/api/nodes/{node_id}").get_json()["permalink"] == (
        "/@author/now-you-see-it")

    def share_card():
        cards = client.get("/api/share").get_json()["shares"]
        return next(c for c in cards if c["id"] == share.id)

    assert share_card()["permalink"] == "/@author/now-you-see-it"

    r = client.put(f"/api/nodes/{node_id}",
                   json={"content": "now you see it", "privacy_level": "private"})
    assert r.status_code == 200
    detail = client.get(f"/api/nodes/{node_id}").get_json()
    assert detail["privacy_level"] == "private"
    assert detail["permalink"] is None
    assert Node.query.get(node_id).public_slug == "now-you-see-it"
    # The Share page card reads the same gate: going private leaves the
    # ShareDraft `published`, and its card must not navigate to the 404.
    card = share_card()
    assert card["status"] == "published"
    assert card["permalink"] is None
    assert client.get(
        "/api/commons/permalink/author/now-you-see-it").status_code == 404

    client.put(f"/api/nodes/{node_id}",
               json={"content": "now you see it", "privacy_level": "public"})
    assert client.get(f"/api/nodes/{node_id}").get_json()["permalink"] == (
        "/@author/now-you-see-it")
    assert share_card()["permalink"] == "/@author/now-you-see-it"


def test_permalink_uses_human_owner_not_model_account(app):
    """Permalinks are keyed on the HUMAN owner: slug uniqueness and both
    resolvers match human_owner_id, so an LLM-authored public root (the
    slug backfill takes any public root) must be addressed as
    /@<human>/<slug>, not /@<model>/<slug> — the latter 404s."""
    llm_account = User(username="claude-opus-4.6")
    _db.session.add(llm_account)
    _db.session.commit()
    author = User.query.filter_by(username="author").first()
    llm = Node(user_id=llm_account.id, human_owner_id=author.id,
               node_type="llm", privacy_level="public", ai_usage="chat",
               public_slug="a-model-piece")
    llm.llm_model = "claude-opus-4.6"
    llm.set_content("a model piece")
    _db.session.add(llm)
    _db.session.commit()

    client = _client_for(app, "author")
    anon = app.test_client()
    expected = "/@author/a-model-piece"
    assert client.get(f"/api/nodes/{llm.id}").get_json()["permalink"] == expected
    page = anon.get("/api/share/public/author").get_json()["shares"]
    assert next(i for i in page if i["id"] == llm.id)["permalink"] == expected
    feed = client.get("/api/commons/feed").get_json()["items"]
    assert next(i for i in feed if i["id"] == llm.id)["permalink"] == expected
    # The advertised address actually resolves; the model-keyed one never did.
    r = anon.get("/api/commons/permalink/author/a-model-piece")
    assert r.status_code == 200 and r.get_json()["node_id"] == llm.id
    assert anon.get(
        "/api/commons/permalink/claude-opus-4.6/a-model-piece").status_code == 404


def test_permalink_resolver_and_404_parity(app):
    client = _client_for(app, "author")
    share = _mk_share_draft(content="findable piece")
    node_id = client.post(
        f"/api/share/{share.id}/publish").get_json()["public_node_id"]

    anon = app.test_client()
    r = anon.get("/api/commons/permalink/author/findable-piece")
    assert r.status_code == 200
    assert r.get_json()["node_id"] == node_id

    # Unknown slug / unknown user / revoked → identical 404s.
    assert anon.get(
        "/api/commons/permalink/author/nope").status_code == 404
    assert anon.get(
        "/api/commons/permalink/ghost/findable-piece").status_code == 404
    client.post(f"/api/share/{share.id}/revoke")
    assert anon.get(
        "/api/commons/permalink/author/findable-piece").status_code == 404


def test_unchanged_republish_keeps_slug(app):
    client = _client_for(app, "author")
    share = _mk_share_draft(content="stable address")
    client.post(f"/api/share/{share.id}/publish")
    client.post(f"/api/share/{share.id}/revoke")
    body = client.post(f"/api/share/{share.id}/publish").get_json()
    assert body["permalink"] == "/@author/stable-address"


# ── Feed ─────────────────────────────────────────────────────────────────

def test_feed_lists_public_roots_only(app):
    client = _client_for(app, "visitor")
    pub = _mk_node("author", "public root")
    _mk_node("author", "private root", privacy="private")
    reply = _mk_node("visitor", "public reply", parent=pub)
    deleted = _mk_node("author", "deleted root")
    from datetime import datetime
    deleted.deleted_at = datetime.utcnow()
    _db.session.commit()

    r = client.get("/api/commons/feed")
    assert r.status_code == 200
    items = r.get_json()["items"]
    assert [i["id"] for i in items] == [pub.id]
    # The reply is the viewer's own, so it is not counted (A.241).
    assert items[0]["reply_count"] == 0
    assert reply.id not in [i["id"] for i in items]


# ── Public thread endpoint (the funnel) ──────────────────────────────────

def test_feed_count_leaves_out_the_viewers_own_replies(app):
    """A.241: your own reply under somebody's card is no response to you,
    nor is a model's reply you asked for and published."""
    root = _mk_node("author", "a card")
    _mk_node("visitor", "my reply", parent=root)
    mine_by_model = _mk_node("visitor", "a reply I asked for",
                             parent=root, node_type="llm")
    model = User(username="gpt-5")
    _db.session.add(model)
    _db.session.commit()
    mine_by_model.user_id = model.id
    old = _mk_node("visitor", "stored before owners were", parent=root)
    old.human_owner_id = None
    _db.session.commit()

    def count(username):
        # The test's app context spans requests: forget who was signed in.
        g.pop("_login_user", None)
        feed = _client_for(app, username).get("/api/commons/feed")
        return feed.get_json()["items"][0]["reply_count"]

    assert count("visitor") == 0
    assert count("author") == 3


def test_public_thread_serves_public_subtree_anonymously(app):
    pub = _mk_node("author", "root piece")
    _mk_node("visitor", "public reply", parent=pub)
    llm = _mk_node("visitor", "an AI response", parent=pub,
                   node_type="llm")
    llm.llm_model = "gpt-5"
    _mk_node("author", "private aside", parent=pub, privacy="private")
    _db.session.commit()

    anon = app.test_client()
    r = anon.get(f"/api/commons/node/{pub.id}")
    assert r.status_code == 200
    thread = r.get_json()["thread"]
    assert thread["id"] == pub.id
    contents = [c["content"] for c in thread["children"]]
    assert "public reply" in contents
    assert "an AI response" in contents
    assert "private aside" not in contents


def test_llm_nodes_attribute_to_human_owner(app):
    """The public thread shows 'model · via <human>' — the username field
    for LLM nodes must be the HUMAN owner, not the synthetic model
    account."""
    pub = _mk_node("author", "root piece")
    reply = _mk_node("visitor", "public reply", parent=pub)
    llm_account = User(username="claude-opus-4.6")
    _db.session.add(llm_account)
    _db.session.commit()
    visitor = User.query.filter_by(username="visitor").first()
    llm = Node(user_id=llm_account.id, human_owner_id=visitor.id,
               parent_id=reply.id, node_type="llm",
               privacy_level="public", ai_usage="chat")
    llm.llm_model = "claude-opus-4.6"
    llm.set_content("a response")
    _db.session.add(llm)
    _db.session.commit()

    anon = app.test_client()
    thread = anon.get(f"/api/commons/node/{pub.id}").get_json()["thread"]
    llm_ser = thread["children"][0]["children"][0]
    assert llm_ser["node_type"] == "llm"
    assert llm_ser["username"] == "visitor"  # the human, not the model


def test_public_thread_deep_link_resolves_to_root(app):
    pub = _mk_node("author", "root piece")
    reply = _mk_node("visitor", "public reply", parent=pub)
    anon = app.test_client()
    r = anon.get(f"/api/commons/node/{reply.id}")
    assert r.status_code == 200
    body = r.get_json()
    assert body["thread"]["id"] == pub.id
    assert body["focus_id"] == reply.id


def test_public_thread_404_parity(app):
    private = _mk_node("author", "secret", privacy="private")
    deleted = _mk_node("author", "gone")
    from datetime import datetime
    deleted.deleted_at = datetime.utcnow()
    _db.session.commit()
    anon = app.test_client()
    for nid in (private.id, deleted.id, 999999):
        assert anon.get(f"/api/commons/node/{nid}").status_code == 404


# ── Public-reply enforcement ─────────────────────────────────────────────

def test_reply_under_public_node_must_be_public(app):
    client = _client_for(app, "visitor")
    pub = _mk_node("author", "root piece")
    r = client.post("/api/nodes/",
                    json={"content": "sneaky private reply",
                          "parent_id": pub.id,
                          "privacy_level": "private",
                          "ai_usage": "chat"})
    assert r.status_code == 400
    assert r.get_json()["code"] == "public_reply_required"

    r = client.post("/api/nodes/",
                    json={"content": "an honest public reply",
                          "parent_id": pub.id,
                          "privacy_level": "public",
                          "ai_usage": "chat"})
    assert r.status_code == 201


def test_reply_under_private_node_unrestricted(app):
    client = _client_for(app, "author")
    root = _mk_node("author", "private root", privacy="private")
    r = client.post("/api/nodes/",
                    json={"content": "private reply",
                          "parent_id": root.id,
                          "privacy_level": "private",
                          "ai_usage": "chat"})
    assert r.status_code == 201


# ── LLM ownership guard ──────────────────────────────────────────────────

def test_llm_generation_forbidden_on_foreign_nodes(app):
    client = _client_for(app, "visitor")
    pub = _mk_node("author", "root piece")
    r = client.post(f"/api/nodes/{pub.id}/llm", json={})
    assert r.status_code == 403


def test_llm_generation_allowed_on_own_public_reply(app):
    client = _client_for(app, "visitor")
    pub = _mk_node("author", "root piece")
    reply = _mk_node("visitor", "public reply", parent=pub)
    r = client.post(f"/api/nodes/{reply.id}/llm", json={})
    assert r.status_code == 202  # accepted — generation enqueued


# ── Log: batched display-node lookups + one DEK prefetch per page ────────

def test_log_prefetches_every_preview_and_batches_per_card_lookups(app, monkeypatch):
    """The Log decrypted one preview per card inside its loop (a cold
    worker paid ~80 ms of KMS latency per card, in sequence) and ran a
    query per card for first-child / newest-descendant / child count.
    Now: pick display nodes with batched queries, one prefetch, serialize."""
    from datetime import datetime
    from sqlalchemy import event
    from backend.models import NodeContextArtifact, UserPrompt
    from backend.routes import log as log_mod
    author = User.query.filter_by(username="author").first()

    plain = _mk_node("author", "plain root", privacy="private")
    _mk_node("author", "plain reply", parent=plain, privacy="private")
    # System-prompt root: the card previews its first alive child.
    sys_root = _mk_node("author", "system prompt text", privacy="private")
    prompt = UserPrompt(user_id=author.id, prompt_key="agentic", title="Agentic")
    prompt.set_content("system prompt text")
    _db.session.add(prompt)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(node=sys_root, artifact_type="prompt", artifact_id=prompt.id))
    _db.session.commit()
    first_child = _mk_node("author", "first child of prompt", parent=sys_root, privacy="private")
    _mk_node("author", "second child of prompt", parent=sys_root, privacy="private")
    _mk_node("author", "AI reply to the first child", parent=first_child, privacy="private")
    # Soft-deleted root with a live reply (§4a Case 2): previews the reply.
    gone = _mk_node("author", "deleted root", privacy="private")
    _mk_node("author", "live reply under deleted", parent=gone, privacy="private")
    gone.deleted_at = datetime(2026, 1, 1)
    _db.session.commit()

    seen = []
    monkeypatch.setattr(log_mod, "prefetch_deks", lambda texts: seen.append(sorted(texts)) or 0)
    per_card = []

    def after(conn, cursor, statement, params, context, executemany):
        if "IN (" in statement:
            return
        # A single-node lookup, or the lazy loads behind
        # Node.is_system_prompt (context_artifacts, then UserPrompt).
        if "FROM node " in statement and (
                "node.parent_id = " in statement or "node.id = " in statement):
            per_card.append(statement)
        elif "FROM node_context_artifact" in statement or "FROM user_prompt" in statement:
            per_card.append(statement)
    walks = []

    def count_walks(conn, cursor, statement, params, context, executemany):
        if "subtree_walk" in statement:
            walks.append(statement)
    event.listen(_db.engine, "after_cursor_execute", after)
    event.listen(_db.engine, "after_cursor_execute", count_walks)
    try:
        r = _client_for(app, "author").get("/api/log?page=1&per_page=20")
    finally:
        event.remove(_db.engine, "after_cursor_execute", after)
        event.remove(_db.engine, "after_cursor_execute", count_walks)
    assert r.status_code == 200
    # Newest-node and first-alive picks come from ONE recursive walk over
    # the page's subtrees, not one walk each.
    assert len(walks) == 1, walks
    cards = {c["thread_root_id"]: c for c in r.get_json()["nodes"]}
    assert cards[plain.id]["preview"] == "plain root" and cards[plain.id]["child_count"] == 1
    assert cards[sys_root.id]["preview"] == "first child of prompt"
    assert cards[sys_root.id]["prompt_key"] == "agentic"
    # The count is the displayed node's replies (the AI reply), not the
    # root's two entries.
    assert cards[sys_root.id]["child_count"] == 1
    assert cards[gone.id]["preview"] == "live reply under deleted"
    assert cards[gone.id]["id"] != gone.id and cards[gone.id]["child_count"] == 0
    # Exactly the three previews went to the prefetch, once, before serializing.
    assert seen == [sorted(["plain root", "first child of prompt", "live reply under deleted"])]
    assert per_card == [], per_card


def test_log_pages_do_not_repeat_or_skip_equal_timestamps(app):
    """Imports stamp many roots with the same second. Sorting only by
    that timestamp let LIMIT/OFFSET repeat a root on two pages and skip
    another; the id tiebreak makes the order total."""
    from datetime import datetime
    roots = [_mk_node("author", f"same second {i}", privacy="private") for i in range(5)]
    for r in roots:
        r.created_at = datetime(2026, 3, 1, 12, 0, 0)
    _db.session.commit()

    client = _client_for(app, "author")
    seen = []
    for page in (1, 2, 3):
        r = client.get(f"/api/log?page={page}&per_page=2")
        assert r.status_code == 200
        seen += [c["thread_root_id"] for c in r.get_json()["nodes"]]
    assert sorted(seen) == sorted(n.id for n in roots)
    assert seen == sorted(seen, reverse=True)


def test_log_pinned_reply_card_targets_the_real_thread_root(app):
    """A pinned reply is its own Log row, but rename and delete on its
    card must act on the thread root, not on the reply."""
    from datetime import datetime
    from backend.models import Thread
    root = _mk_node("author", "root entry", privacy="private")
    mid = _mk_node("author", "middle reply", parent=root, privacy="private")
    pinned = _mk_node("author", "pinned reply", parent=mid, privacy="circles")
    pinned.pinned_at = datetime(2026, 3, 2)
    row = Thread(root_node_id=root.id)
    row.set_name("Named thread")
    _db.session.add(row)
    _db.session.commit()

    r = _client_for(app, "author").get("/api/log?page=1&per_page=20")
    assert r.status_code == 200
    cards = {c["id"]: c for c in r.get_json()["nodes"]}
    assert cards[pinned.id]["thread_root_id"] == root.id
    assert cards[pinned.id]["thread_name"] == "Named thread"
    assert cards[root.id]["thread_root_id"] == root.id


def test_log_pinned_reply_in_someone_elses_thread_targets_the_reply(app):
    """A reply pinned in another user's thread: the card must not carry
    that user's (private) thread name, and rename/delete on it must act
    on the reply, where the pinning user has rights."""
    from datetime import datetime
    from backend.models import Thread
    root = _mk_node("visitor", "visitor's root", privacy="circles")
    pinned = _mk_node("author", "author's reply", parent=root, privacy="circles")
    pinned.pinned_at = datetime(2026, 3, 2)
    row = Thread(root_node_id=root.id)
    row.set_name("Visitor's private name")
    _db.session.add(row)
    _db.session.commit()

    client = _client_for(app, "author")
    r = client.get("/api/log?page=1&per_page=20")
    assert r.status_code == 200
    card = {c["id"]: c for c in r.get_json()["nodes"]}[pinned.id]
    assert card["thread_root_id"] == pinned.id
    assert card["thread_name"] is None

    r = client.delete(f"/api/nodes/{card['thread_root_id']}",
                      query_string={"delete_descendants": "true"})
    assert r.status_code == 200
    assert Node.query.get(pinned.id).deleted_at is not None
    assert Node.query.get(root.id).deleted_at is None


def test_log_cursor_paging_survives_deletes_and_inserts_between_pages(app):
    """Pages continue from a cursor naming the last row seen, so a
    thread deleted (in another tab) or created after the first page
    neither skips nor repeats a thread on the next one."""
    from datetime import datetime
    roots = [_mk_node("author", f"root {i}", privacy="private") for i in range(5)]
    by_newest = [n.id for n in sorted(roots, key=lambda n: n.id, reverse=True)]
    client = _client_for(app, "author")

    first = client.get("/api/log?per_page=2").get_json()
    assert [c["thread_root_id"] for c in first["nodes"]] == by_newest[:2]
    assert first["has_more"] is True and first["next_cursor"]

    # Another tab deletes a thread of the first page and writes a new one.
    Node.query.get(by_newest[0]).deleted_at = datetime(2026, 4, 1)
    _db.session.commit()
    _mk_node("author", "written since", privacy="private")

    second = client.get(f"/api/log?per_page=2&cursor={first['next_cursor']}").get_json()
    assert [c["thread_root_id"] for c in second["nodes"]] == by_newest[2:4]
    third = client.get(f"/api/log?per_page=2&cursor={second['next_cursor']}").get_json()
    assert [c["thread_root_id"] for c in third["nodes"]] == by_newest[4:]
    assert third["has_more"] is False and third["next_cursor"] is None

    assert client.get("/api/log?cursor=garbage").status_code == 400


def test_log_rename_is_offered_only_for_the_users_own_thread_root(app):
    """A reply pinned in someone else's thread (circles or private root)
    targets itself, and only a root can be named — so the card says
    rename is unavailable instead of letting the kebab hit a 400."""
    from datetime import datetime
    own_root = _mk_node("author", "own root", privacy="private")
    own_pinned = _mk_node("author", "own pinned reply", parent=own_root, privacy="private")
    own_pinned.pinned_at = datetime(2026, 3, 3)
    foreign = {}
    for privacy in ("circles", "private"):
        root = _mk_node("visitor", f"visitor's {privacy} root", privacy=privacy)
        pinned = _mk_node("author", f"author's reply ({privacy})", parent=root, privacy=privacy)
        pinned.pinned_at = datetime(2026, 3, 2)
        foreign[privacy] = pinned
    _db.session.commit()

    client = _client_for(app, "author")
    cards = {c["id"]: c for c in client.get("/api/log?per_page=20").get_json()["nodes"]}
    assert cards[own_root.id]["can_rename"] is True
    assert cards[own_pinned.id]["can_rename"] is True
    assert cards[own_pinned.id]["thread_root_id"] == own_root.id
    for pinned in foreign.values():
        card = cards[pinned.id]
        assert card["can_rename"] is False
        assert card["thread_root_id"] == pinned.id and card["thread_name"] is None
        r = client.put(f"/api/nodes/{card['thread_root_id']}/thread-name",
                       json={"thread_name": "x"})
        assert r.status_code == 400


def test_public_cache_resolves_roots_for_a_user_in_one_walk(app):
    """invalidate_for_user used to run one recursive query per public
    node; now the roots of all of them come from one walk."""
    from sqlalchemy import event
    from backend.utils import public_cache
    author = User.query.filter_by(username="author").first()
    root = _mk_node("visitor", "visitor's root")
    for i in range(4):
        mid = _mk_node("visitor", f"mid {i}", parent=root)
        _mk_node("author", f"author's public reply {i}", parent=mid)
    walks = []

    def after(conn, cursor, statement, params, context, executemany):
        if "thread_root_walk" in statement:
            walks.append(statement)
    event.listen(_db.engine, "after_cursor_execute", after)
    try:
        roots = public_cache._roots_of(
            Node.query.filter(Node.user_id == author.id, Node.parent_id.isnot(None)).all()
        )
        public_cache.invalidate_for_user(author)
    finally:
        event.remove(_db.engine, "after_cursor_execute", after)
    assert {r.id for r in roots} == {root.id}
    assert len(walks) == 2  # one for _roots_of above, one inside invalidate_for_user


def test_thread_children_carry_llm_task_status(app):
    """A reply's task status reaches the page with the tree, so a failed
    reply is told from one that answers its parent (#416)."""
    author = _client_for(app, "author")
    root = _mk_node("author", "root piece")
    reply = _mk_node("author", "reply", parent=root)
    reply.node_type = "llm"
    reply.llm_task_status = "failed"
    _db.session.commit()

    detail = author.get(f"/api/nodes/{root.id}").get_json()
    assert [c["llm_task_status"] for c in detail["children"]] == ["failed"]


def test_focal_node_carries_transcription_status(app):
    """The page offers no reply to an audio upload still being
    transcribed (#416)."""
    author = _client_for(app, "author")
    root = _mk_node("author", "[Transcription pending]")
    root.transcription_status = "processing"
    _db.session.commit()

    detail = author.get(f"/api/nodes/{root.id}").get_json()
    assert detail["transcription_status"] == "processing"
