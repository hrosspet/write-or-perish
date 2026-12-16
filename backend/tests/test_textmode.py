"""Tests for /api/textmode and source_mode propagation on /nodes/<id>/llm.

Covers:
- POST /textmode/start: success, validation (empty content, bad privacy),
  privacy_level + ai_usage honored, creates system/user/LLM nodes.
- POST /textmode/<conv_id>/message: requires parent_id, foreign auth,
  parent-not-descendant rejection, privacy inheritance from parent.
- GET  /textmode/from-node/<id>: foreign auth; deleted entries as
  placeholders.
- POST /nodes/<id>/llm: forwards source_mode to create_llm_placeholder.
"""

import os
import sys
from unittest.mock import MagicMock, patch

# ── Environment ──────────────────────────────────────────────────────────
os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

# Mock optional heavy deps
sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())
sys.modules.setdefault("ffmpeg", MagicMock())

# Pre-mock the LLM task module so create_llm_placeholder's lazy import
# picks up our mock instead of importing the full celery/ffmpeg chain.
_mock_llm_task_module = MagicMock()
_mock_task_result = MagicMock()
_mock_task_result.id = "fake-task-id"
_mock_llm_task_module.generate_llm_response.delay.return_value = (
    _mock_task_result
)
# Installed in sys.modules by the app fixture, for that test only
# (module_stubs.stub_module).

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login          # noqa: E402
from backend.extensions import db as _db         # noqa: E402
from backend.tests.module_stubs import stub_module  # noqa: E402
from backend.models import User, Node            # noqa: E402
import backend.models as _real_backend_models    # noqa: E402


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["DEFAULT_LLM_MODEL"] = "gpt-5"
    app.config["SUPPORTED_MODELS"] = {
        "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
        "gpt-5.1": {"provider": "openai", "api_model": "gpt-5.1"},
        "claude-opus-4.7": {
            "provider": "anthropic", "api_model": "claude-opus-4.7",
        },
        "deprecated-model": {
            "provider": "openai", "api_model": "deprecated-model",
            "deprecated": True,
        },
    }

    _db.init_app(app)

    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.textmode import textmode_bp
    from backend.routes.nodes import nodes_bp
    app.register_blueprint(textmode_bp, url_prefix="/api/textmode")
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")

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
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        if k not in saved:
            del sys.modules[k]
    for k, mod in saved.items():
        sys.modules[k] = mod


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


def _make_user(username, **kwargs):
    kwargs.setdefault("plan", "alpha")
    u = User(username=username, approved=True, **kwargs)
    _db.session.add(u)
    _db.session.flush()
    return u


def _make_node(user, parent_id=None, content="hello", node_type="user",
               privacy_level="private", ai_usage="chat", human_owner=None,
               llm_model=None):
    n = Node(
        user_id=user.id,
        human_owner_id=(human_owner or user).id,
        parent_id=parent_id,
        node_type=node_type,
        llm_model=llm_model,
        privacy_level=privacy_level,
        ai_usage=ai_usage,
    )
    n.set_content(content)
    _db.session.add(n)
    _db.session.flush()
    return n


# ── /textmode/start ──────────────────────────────────────────────────────

class TestTextmodeStart:
    def test_success_creates_system_user_llm_nodes(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "my first message", "model": "gpt-5"},
        )
        assert resp.status_code == 202
        data = resp.get_json()
        assert "conversation_id" in data
        assert "user_node_id" in data
        assert "llm_node_id" in data
        assert data["task_id"] == "fake-task-id"

        system = Node.query.get(data["conversation_id"])
        user_node = Node.query.get(data["user_node_id"])
        llm_node = Node.query.get(data["llm_node_id"])
        assert system.parent_id is None
        assert user_node.parent_id == system.id
        assert llm_node.parent_id == user_node.id
        assert llm_node.node_type == "llm"
        assert user_node.get_content() == "my first message"

    def test_rejects_empty_content(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post("/api/textmode/start", json={"content": "   "})
        assert resp.status_code == 400

        resp = client.post("/api/textmode/start", json={})
        assert resp.status_code == 400

    def test_rejects_invalid_privacy_level(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "hi", "privacy_level": "bogus"},
        )
        assert resp.status_code == 400
        assert "privacy" in resp.get_json()["error"].lower()

    def test_rejects_invalid_ai_usage(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "hi", "ai_usage": "pineapple"},
        )
        assert resp.status_code == 400
        assert "ai_usage" in resp.get_json()["error"].lower()

    def test_auto_generate_false_skips_llm_placeholder(self, app):
        """auto_generate=False creates the system + user nodes but no
        LLM placeholder — lets the caller attach the agentic prompt
        without committing to an immediate reply."""
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "think on this", "auto_generate": False},
        )
        assert resp.status_code == 202
        data = resp.get_json()
        assert "conversation_id" in data
        assert "user_node_id" in data
        # No LLM placeholder created, no task enqueued
        assert "llm_node_id" not in data
        assert "task_id" not in data
        # The user node exists but has no LLM child
        user_node = Node.query.get(data["user_node_id"])
        assert user_node is not None
        assert len(user_node.children) == 0

    def test_rejects_ai_usage_none(self, app):
        """Text mode is specifically for agentic conversations — ai_usage
        'none' contradicts the endpoint's purpose. Frontend should pick a
        different endpoint (/nodes/) in that case; this is defense-in-
        depth against misbehaving clients."""
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "hi", "ai_usage": "none"},
        )
        assert resp.status_code == 403
        assert resp.get_json()["code"] == "ai_usage_none"
        assert Node.query.count() == 0

    def test_honors_privacy_level_and_ai_usage(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={
                "content": "public thought",
                "privacy_level": "public",
                "ai_usage": "chat",
            },
        )
        assert resp.status_code == 202
        data = resp.get_json()
        system = Node.query.get(data["conversation_id"])
        user_node = Node.query.get(data["user_node_id"])
        # The prompt entry takes the account's default level (Private
        # here), not the entry's.
        assert system.privacy_level == "private"
        assert user_node.privacy_level == "public"
        assert user_node.ai_usage == "chat"

    def test_rejects_unauthenticated(self, app):
        client = app.test_client()
        resp = client.post("/api/textmode/start", json={"content": "hi"})
        assert resp.status_code == 401


# ── /textmode/start with an entry above the per-node cap ─────────────────

def _long_entry():
    """Three parts' worth of text, with line breaks to split on."""
    from backend.utils.node_split import NODE_CHAR_CAP
    line = "x" * 99 + "\n"
    return line * (NODE_CHAR_CAP * 5 // 2 // len(line))


def _chain(head):
    """*head* and the serial parts under it, in order."""
    nodes = [head]
    while True:
        kids = [c for c in nodes[-1].children if c.node_type == "user"]
        if not kids:
            return nodes
        assert len(kids) == 1
        nodes.append(kids[0])


class TestTextmodeStartLongEntry:
    """An agentic entry above the cap is split into a chain of parts
    under the textmode system node, and its one reply goes under the
    last part, so its context reads the whole entry. Before, the route
    refused it with a 422 and the web and iPhone forms sent it to the
    plain path instead, where it got no reply and no textmode prompt."""

    def test_splits_and_replies_under_last_part(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)
        content = _long_entry()

        # A fresh stub for this test: another test file may have put its
        # own in sys.modules after this module's was installed.
        task_mod = MagicMock()
        task_mod.generate_llm_response.delay.return_value.id = "t"
        with patch.dict(sys.modules,
                        {"backend.tasks.llm_completion": task_mod}):
            resp = client.post(
                "/api/textmode/start",
                json={"content": content, "model": "gpt-5"},
            )
        assert resp.status_code == 202
        data = resp.get_json()

        system = Node.query.get(data["conversation_id"])
        first = Node.query.get(data["user_node_id"])
        assert first.parent_id == system.id
        parts = _chain(first)
        assert len(parts) == 3
        assert "".join(p.get_content() for p in parts) == content
        assert data["tip_id"] == parts[-1].id

        # One reply, under the last part: every part is above it.
        llm_nodes = Node.query.filter_by(node_type="llm").all()
        assert [n.id for n in llm_nodes] == [data["llm_node_id"]]
        assert llm_nodes[0].parent_id == parts[-1].id
        from backend.utils.thread_tree import ancestor_chain
        above = [n.id for n in ancestor_chain(llm_nodes[0].id)]
        assert set(p.id for p in parts) | {system.id} <= set(above)
        task_mod.generate_llm_response.delay.assert_called_once()
        assert task_mod.generate_llm_response.delay.call_args.args[:2] == (
            parts[-1].id, llm_nodes[0].id)

    def test_auto_generate_off_splits_without_reply(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": _long_entry(), "auto_generate": False},
        )
        assert resp.status_code == 202
        data = resp.get_json()
        assert "llm_node_id" not in data
        parts = _chain(Node.query.get(data["user_node_id"]))
        assert len(parts) == 3
        assert data["tip_id"] == parts[-1].id
        assert Node.query.filter_by(node_type="llm").count() == 0

    def test_spend_capped_keeps_the_whole_entry(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        with patch("backend.utils.spend.user_is_capped", return_value=True):
            resp = client.post(
                "/api/textmode/start",
                json={"content": _long_entry(), "model": "gpt-5"},
            )
        assert resp.status_code == 202
        data = resp.get_json()
        assert data["spend_capped"] is True
        parts = _chain(Node.query.get(data["user_node_id"]))
        assert len(parts) == 3
        assert data["tip_id"] == parts[-1].id
        assert Node.query.filter_by(node_type="llm").count() == 0

    def test_short_entry_tip_is_the_entry(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "a short note", "model": "gpt-5"},
        )
        data = resp.get_json()
        assert data["tip_id"] == data["user_node_id"]


# ── /textmode/<conv_id>/message ──────────────────────────────────────────

class TestTextmodeAddMessage:
    def _start_conversation(self, client):
        resp = client.post(
            "/api/textmode/start",
            json={"content": "first", "model": "gpt-5"},
        )
        assert resp.status_code == 202
        return resp.get_json()

    def test_success_with_parent_id(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)
        conv = self._start_conversation(client)

        resp = client.post(
            f"/api/textmode/{conv['conversation_id']}/message",
            json={
                "content": "follow-up",
                "parent_id": conv["llm_node_id"],
                "model": "gpt-5",
            },
        )
        assert resp.status_code == 202
        data = resp.get_json()
        user_node = Node.query.get(data["user_node_id"])
        assert user_node.parent_id == conv["llm_node_id"]
        assert user_node.get_content() == "follow-up"

    def test_requires_parent_id(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)
        conv = self._start_conversation(client)

        resp = client.post(
            f"/api/textmode/{conv['conversation_id']}/message",
            json={"content": "no parent"},
        )
        assert resp.status_code == 400

    def test_foreign_conversation_is_forbidden(self, app):
        alice = _make_user("alice")
        bob = _make_user("bob")
        _db.session.commit()

        # Build alice's conversation chain directly in the DB so we don't
        # need to log alice in via the test client.
        alice_system = _make_node(alice, content="(system)")
        alice_user_msg = _make_node(alice, parent_id=alice_system.id,
                                    content="alice msg")
        _db.session.commit()

        bob_client = app.test_client()
        _login(bob_client, bob.id)
        resp = bob_client.post(
            f"/api/textmode/{alice_system.id}/message",
            json={
                "content": "sneaky",
                "parent_id": alice_user_msg.id,
            },
        )
        assert resp.status_code == 403

    def test_parent_id_not_in_conversation_rejected(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        # Start two independent conversations; parent_id from conv B
        # should not be accepted as a descendant of conv A.
        conv_a = self._start_conversation(client)
        conv_b = self._start_conversation(client)

        resp = client.post(
            f"/api/textmode/{conv_a['conversation_id']}/message",
            json={
                "content": "cross-convo",
                "parent_id": conv_b["llm_node_id"],
            },
        )
        assert resp.status_code == 400
        assert "conversation" in resp.get_json()["error"].lower()

    def test_privacy_inherits_from_parent(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "pub", "privacy_level": "public"},
        )
        conv = resp.get_json()

        # A public thread gets no automatic reply (Peter, 2026-11-12), so
        # the message goes under the entry itself.
        assert "llm_node_id" not in conv
        resp = client.post(
            f"/api/textmode/{conv['conversation_id']}/message",
            json={
                "content": "still public?",
                "parent_id": conv["user_node_id"],
            },
        )
        data = resp.get_json()
        assert Node.query.get(data["user_node_id"]).privacy_level == "public"
        assert data["llm_error_code"] == "auto_generate_off"


# ── /textmode/from-node/<id> ─────────────────────────────────────────────

class TestTextmodeFromNode:
    def test_foreign_node_forbidden(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        bob = _make_user("bob")
        _db.session.commit()

        alice_node = _make_node(alice, content="hers")
        _db.session.commit()

        _login(client, bob.id)
        resp = client.get(f"/api/textmode/from-node/{alice_node.id}")
        assert resp.status_code == 403

    def test_returns_chronological_chain(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        root = _make_node(alice, content="root")
        child = _make_node(alice, parent_id=root.id, content="child")
        grandchild = _make_node(
            alice, parent_id=child.id, content="grandchild",
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/textmode/from-node/{grandchild.id}")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["conversation_id"] == root.id
        contents = [m["content"] for m in data["messages"]]
        assert contents == ["child", "grandchild"]  # root excluded

    def test_another_members_deleted_reply_is_a_tombstone(self, app):
        """Bob's public reply in alice's thread, deleted by bob: alice's
        text-mode view of the thread shows it as deleted, as the thread
        view does, never with its text."""
        from datetime import datetime
        client = app.test_client()
        alice = _make_user("alice")
        bob = _make_user("bob")
        _db.session.commit()

        root = _make_node(alice, content="root", privacy_level="public")
        hers = _make_node(alice, parent_id=root.id, content="alice asks",
                          privacy_level="public")
        his = _make_node(bob, parent_id=hers.id, content="BOB DELETED WORDS",
                         privacy_level="public")
        latest = _make_node(alice, parent_id=his.id, content="alice again",
                            privacy_level="public")
        his.deleted_at = datetime.utcnow()
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/textmode/from-node/{latest.id}")
        assert resp.status_code == 200
        assert "BOB DELETED WORDS" not in resp.get_data(as_text=True)
        data = resp.get_json()
        assert data["conversation_id"] == root.id
        assert [m["id"] for m in data["messages"]] == [
            hers.id, his.id, latest.id]
        gone = data["messages"][1]
        assert gone["deleted"] is True
        assert gone["content"] is None
        assert gone["role"] == "user"
        assert [m["content"] for m in data["messages"][::2]] == [
            "alice asks", "alice again"]

    def test_own_deleted_entry_is_a_tombstone(self, app):
        """The thread view shows the owner's own deleted entry as deleted
        too; so does text mode, without its text or its AI metadata."""
        from datetime import datetime
        client = app.test_client()
        alice = _make_user("alice")
        llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
        _db.session.commit()

        root = _make_node(alice, content="root")
        first = _make_node(alice, parent_id=root.id, content="first")
        reply = _make_node(llm_user, parent_id=first.id,
                           content="DELETED AI WORDS", node_type="llm",
                           llm_model="gpt-5", human_owner=alice)
        reply.tool_calls_meta = '[{"name": "secret_tool"}]'
        latest = _make_node(alice, parent_id=reply.id, content="latest")
        reply.deleted_at = datetime.utcnow()
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/textmode/from-node/{latest.id}")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "DELETED AI WORDS" not in body
        assert "secret_tool" not in body
        gone = resp.get_json()["messages"][1]
        assert gone["id"] == reply.id
        assert gone["deleted"] is True
        assert gone["content"] is None
        assert gone["role"] == "assistant"

    def test_deleted_node_itself_is_not_found(self, app):
        """GET /api/nodes/<id> answers 404 for a deleted node, even to its
        owner; text mode does the same."""
        from datetime import datetime
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        root = _make_node(alice, content="root")
        gone = _make_node(alice, parent_id=root.id, content="DELETED WORDS")
        gone.deleted_at = datetime.utcnow()
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/textmode/from-node/{gone.id}")
        assert resp.status_code == 404
        assert "DELETED WORDS" not in resp.get_data(as_text=True)

    def test_a_deleted_accounts_reply_is_a_nameless_tombstone(self, app):
        """#269: bob's public reply in alice's thread, then bob deletes his
        account (grace period). Alice's text-mode view keeps the whole
        thread with bob's reply as a deleted placeholder without his name,
        as the thread view and an AI reply's context show it, and as it
        will after the purge; it does not end below his reply."""
        from datetime import datetime
        client = app.test_client()
        alice = _make_user("alice")
        bob = _make_user("bob")
        _db.session.commit()

        root = _make_node(alice, content="root", privacy_level="public")
        hers = _make_node(alice, parent_id=root.id, content="alice asks",
                          privacy_level="public")
        his = _make_node(bob, parent_id=hers.id, content="BOB HIDDEN WORDS",
                         privacy_level="public")
        latest = _make_node(alice, parent_id=his.id, content="alice again",
                            privacy_level="public")
        bob.deleted_at = datetime.utcnow()
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/textmode/from-node/{latest.id}")
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert "BOB HIDDEN WORDS" not in body
        data = resp.get_json()
        assert data["conversation_id"] == root.id
        assert [m["id"] for m in data["messages"]] == [
            hers.id, his.id, latest.id]
        gone = data["messages"][1]
        assert gone["deleted"] is True
        assert gone["content"] is None
        assert gone["username"] is None
        assert gone["role"] == "user"
        assert [m["content"] for m in data["messages"][::2]] == [
            "alice asks", "alice again"]


# ── GET /nodes/<id> ancestor serialization ──────────────────────────────

class TestNodeGetAncestorSerialization:
    def test_ancestors_include_ai_usage(self, app):
        """Issue #114: the frontend auto-generate guard checks
        ai_usage across [highlighted, ...ancestors]. Without ai_usage
        in the ancestor payload the guard sees undefined on every
        ancestor and disables auto-generate on every follow-up
        message."""
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        root = _make_node(alice, content="system", ai_usage="chat")
        user_node = _make_node(
            alice, parent_id=root.id, content="hi", ai_usage="chat",
        )
        llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
        llm_node = _make_node(
            llm_user, parent_id=user_node.id, content="hello back",
            node_type="llm", llm_model="gpt-5", human_owner=alice,
            ai_usage="chat",
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/nodes/{llm_node.id}")
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["ai_usage"] == "chat"
        assert len(data["ancestors"]) == 2
        for a in data["ancestors"]:
            assert a["ai_usage"] == "chat", (
                f"ancestor {a['id']} missing ai_usage: {a}"
            )


# ── POST /nodes/<id>/llm source_mode propagation ─────────────────────────

class TestNodesLlmSourceMode:
    def test_source_mode_forwarded_to_create_llm_placeholder(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        parent = _make_node(alice, content="parent")
        _db.session.commit()

        _login(client, alice.id)
        with patch(
            "backend.routes.nodes.create_llm_placeholder",
            wraps=None,
        ) as mock_create:
            # Return value must be (llm_node, task_id)
            llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
            llm_node = _make_node(llm_user, parent_id=parent.id,
                                  node_type="llm", llm_model="gpt-5")
            _db.session.commit()
            mock_create.return_value = (llm_node, "task-123")

            resp = client.post(
                f"/api/nodes/{parent.id}/llm",
                json={"model": "gpt-5", "source_mode": "textmode"},
            )
            assert resp.status_code == 202
            assert mock_create.called
            kwargs = mock_create.call_args.kwargs
            assert kwargs.get("source_mode") == "textmode"

    def test_source_mode_omitted_defaults_to_none(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        parent = _make_node(alice, content="parent")
        _db.session.commit()

        _login(client, alice.id)
        with patch(
            "backend.routes.nodes.create_llm_placeholder",
        ) as mock_create:
            llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
            llm_node = _make_node(llm_user, parent_id=parent.id,
                                  node_type="llm", llm_model="gpt-5")
            _db.session.commit()
            mock_create.return_value = (llm_node, "task-123")

            resp = client.post(
                f"/api/nodes/{parent.id}/llm",
                json={"model": "gpt-5"},
            )
            assert resp.status_code == 202
            kwargs = mock_create.call_args.kwargs
            assert kwargs.get("source_mode") is None

    def test_invalid_source_mode_rejected(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()
        parent = _make_node(alice, content="parent")
        _db.session.commit()

        _login(client, alice.id)
        resp = client.post(
            f"/api/nodes/{parent.id}/llm",
            json={"model": "gpt-5", "source_mode": "hack"},
        )
        assert resp.status_code == 400
        assert "source_mode" in resp.get_json()["error"].lower()


# ── Model selection priority ─────────────────────────────────────────────

class TestModelSelectionPriority:
    """Verifies the 3-tier priority for auto-generated LLM responses:
       1) closest ancestor LLM model, 2) user.preferred_model, 3) DEFAULT."""

    def test_start_no_model_no_preference_uses_default(self, app):
        client = app.test_client()
        alice = _make_user("alice")  # no preferred_model
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start", json={"content": "hi"},
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        assert llm_node.llm_model == "gpt-5"  # config DEFAULT_LLM_MODEL

    def test_start_no_model_uses_user_preferred_model(self, app):
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start", json={"content": "hi"},
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        assert llm_node.llm_model == "claude-opus-4.7"

    def test_start_explicit_model_overrides_preference(self, app):
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start",
            json={"content": "hi", "model": "gpt-5.1"},
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        assert llm_node.llm_model == "gpt-5.1"

    def test_start_skips_deprecated_preferred_model(self, app):
        client = app.test_client()
        alice = _make_user("alice", preferred_model="deprecated-model")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(
            "/api/textmode/start", json={"content": "hi"},
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        # The deprecated preference stands for its provider's default:
        # OpenAI's is LLM_NAME here (#487).
        assert llm_node.llm_model == "gpt-5"

    def test_message_inherits_model_from_ancestry(self, app):
        """Continuing a thread that already has an LLM response should
        re-use the ancestor's model, even when the user's preference now
        points elsewhere — priority #1 (ancestry) beats #2 (preference)."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="gpt-5.1")
        _db.session.commit()
        _login(client, alice.id)

        # Seed a conversation whose LLM response was generated by
        # claude-opus-4.7 (different from the user's current preference).
        start = client.post(
            "/api/textmode/start",
            json={"content": "first", "model": "claude-opus-4.7"},
        ).get_json()
        prior_llm = Node.query.get(start["llm_node_id"])
        assert prior_llm.llm_model == "claude-opus-4.7"

        resp = client.post(
            f"/api/textmode/{start['conversation_id']}/message",
            json={
                "content": "follow-up",
                "parent_id": start["llm_node_id"],
            },
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        assert llm_node.llm_model == "claude-opus-4.7"

    def test_message_falls_through_to_preference_without_ancestry_llm(self, app):
        """If the parent chain has no LLM response yet, the helper falls
        through to the user's account preference."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="gpt-5.1")
        _db.session.commit()
        _login(client, alice.id)

        start = client.post(
            "/api/textmode/start",
            json={"content": "first", "auto_generate": False},
        ).get_json()
        # No LLM node was created; parent chain has no llm_model.
        resp = client.post(
            f"/api/textmode/{start['conversation_id']}/message",
            json={
                "content": "follow-up",
                "parent_id": start["user_node_id"],
            },
        )
        assert resp.status_code == 202
        llm_node = Node.query.get(resp.get_json()["llm_node_id"])
        assert llm_node.llm_model == "gpt-5.1"

    def test_deprecated_closest_ancestor_keeps_its_provider(self, app):
        """If the closest LLM ancestor used a now-deprecated model, the
        walker must stop there — silently skipping past it to an older
        active ancestor would diverge from /suggested-model — and the
        thread stays with that model's provider (#487): never the
        account preference of another provider."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()

        # Chain: root -> active_llm(gpt-5.1) -> middle -> deprecated_llm
        # If the helper walked past the deprecated ancestor it would
        # surface gpt-5.1; the account preference (claude-opus-4.7) is
        # Anthropic's. It surfaces OpenAI's default (LLM_NAME here).
        root = _make_node(alice, content="root")
        older_llm_user = _make_user(
            "gpt-5.1", twitter_id="llm-gpt-5.1-deptest",
        )
        older_llm = _make_node(
            older_llm_user, parent_id=root.id, content="older",
            node_type="llm", llm_model="gpt-5.1", human_owner=alice,
        )
        middle = _make_node(alice, parent_id=older_llm.id, content="mid")
        dep_user = _make_user(
            "deprecated-model", twitter_id="llm-dep-ancestor",
        )
        dep_llm = _make_node(
            dep_user, parent_id=middle.id, content="dep",
            node_type="llm", llm_model="deprecated-model",
            human_owner=alice,
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.post(f"/api/nodes/{dep_llm.id}/llm", json={})
        assert resp.status_code == 202
        new_llm = Node.query.get(resp.get_json()["node_id"])
        assert new_llm.llm_model == "gpt-5"

    def test_deprecated_ancestor_takes_the_users_own_model_of_its_provider(
            self, app):
        """The account preference is that provider's: the thread goes on
        with it rather than the provider's default (#487)."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="gpt-5.1")
        _db.session.commit()
        root = _make_node(alice, content="root")
        dep_user = _make_user(
            "deprecated-model", twitter_id="llm-dep-own-model",
        )
        dep_llm = _make_node(
            dep_user, parent_id=root.id, content="dep",
            node_type="llm", llm_model="deprecated-model",
            human_owner=alice,
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.post(f"/api/nodes/{dep_llm.id}/llm", json={})
        assert resp.status_code == 202
        new_llm = Node.query.get(resp.get_json()["node_id"])
        assert new_llm.llm_model == "gpt-5.1"

    def test_nodes_llm_inherits_from_ancestry(self, app):
        """POST /nodes/<id>/llm with no explicit model walks ancestry."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="gpt-5.1")
        _db.session.commit()

        # Build chain: user_root -> llm(claude-opus-4.7) -> user_msg
        user_root = _make_node(alice, content="root")
        llm_user = _make_user("claude-opus-4.7",
                              twitter_id="llm-claude-opus-4.7")
        prior_llm = _make_node(
            llm_user, parent_id=user_root.id, content="prior reply",
            node_type="llm", llm_model="claude-opus-4.7",
            human_owner=alice,
        )
        user_msg = _make_node(
            alice, parent_id=prior_llm.id, content="follow up",
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.post(f"/api/nodes/{user_msg.id}/llm", json={})
        assert resp.status_code == 202
        new_llm = Node.query.get(resp.get_json()["node_id"])
        assert new_llm.llm_model == "claude-opus-4.7"


# ── /nodes/<id>/suggested-model and /default-model ─────────────────────────

class TestSuggestedModelEndpoint:
    """Display endpoints powering the frontend ModelSelector pre-selection.
    They must mirror pick_model_for_generation so UI and backend agree."""

    def test_default_model_uses_user_preference(self, app):
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.get("/api/nodes/default-model")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["suggested_model"] == "claude-opus-4.7"
        assert body["source"] == "user_preference"

    def test_default_model_falls_back_to_config_default(self, app):
        client = app.test_client()
        alice = _make_user("alice")  # no preference
        _db.session.commit()
        _login(client, alice.id)

        resp = client.get("/api/nodes/default-model")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["suggested_model"] == "gpt-5"
        assert body["source"] == "default"

    def test_suggested_model_deprecated_ancestor_keeps_its_provider(self, app):
        """Display endpoint must agree with pick_model_for_generation:
        deprecated closest ancestor → its provider's default (#487), as
        "predecessor" so the picker shows it."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()

        root = _make_node(alice, content="root")
        dep_user = _make_user(
            "deprecated-model", twitter_id="llm-dep-suggested",
        )
        dep_llm = _make_node(
            dep_user, parent_id=root.id, content="dep",
            node_type="llm", llm_model="deprecated-model",
            human_owner=alice,
        )
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/nodes/{dep_llm.id}/suggested-model")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["suggested_model"] == "gpt-5"
        assert body["source"] == "predecessor"

    def test_suggested_model_falls_through_to_user_preference(self, app):
        """Node has no LLM ancestor — fall through to preference."""
        client = app.test_client()
        alice = _make_user("alice", preferred_model="claude-opus-4.7")
        _db.session.commit()

        node = _make_node(alice, content="root")
        _db.session.commit()

        _login(client, alice.id)
        resp = client.get(f"/api/nodes/{node.id}/suggested-model")
        assert resp.status_code == 200
        body = resp.get_json()
        assert body["suggested_model"] == "claude-opus-4.7"
        assert body["source"] == "user_preference"


# ── Cycle guard on ancestor walks ────────────────────────────────────────

class TestTextmodeCycleGuard:
    def test_self_referential_parent_does_not_hang_message(self, app):
        """parent_id whose ancestor chain loops back on itself must return
        in finite time — visited-set + MAX_HOPS prevent infinite looping."""
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        # Legitimate conversation root
        system_node = _make_node(alice, content="(system)")
        _db.session.commit()

        # Create a second node and force a self-loop: node.parent_id = node.id
        loop_node = _make_node(alice, parent_id=system_node.id, content="loop")
        _db.session.commit()
        loop_node.parent_id = loop_node.id
        _db.session.commit()

        _login(client, alice.id)

        # add_message must walk from loop_node up to system_node, see the
        # cycle, and reject rather than hang.
        import signal

        def _timeout(signum, frame):
            raise TimeoutError("cycle guard did not return in finite time")

        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(5)
        try:
            resp = client.post(
                f"/api/textmode/{system_node.id}/message",
                json={"content": "x", "parent_id": loop_node.id},
            )
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)

        # Cycle means we never reach system_node → not-a-descendant 400.
        assert resp.status_code == 400

    def test_self_referential_parent_does_not_hang_from_node(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        _db.session.commit()

        loop_node = _make_node(alice, content="self-loop")
        _db.session.commit()
        loop_node.parent_id = loop_node.id
        _db.session.commit()

        _login(client, alice.id)

        import signal

        def _timeout(signum, frame):
            raise TimeoutError("from-node cycle guard hung")

        old_handler = signal.signal(signal.SIGALRM, _timeout)
        signal.alarm(5)
        try:
            resp = client.get(f"/api/textmode/from-node/{loop_node.id}")
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old_handler)

        # The walk terminates (single-node chain where the loop is caught
        # on the second iteration); the node is treated as its own root.
        assert resp.status_code == 200
        data = resp.get_json()
        assert data["conversation_id"] == loop_node.id


# ── _get_previous_source_mode ────────────────────────────────────────────

def _load_real_get_previous_source_mode():
    """Load the real _get_previous_source_mode function from
    backend/tasks/llm_completion.py without triggering the full Celery +
    llm-providers import chain. We extract the function source and exec
    it in a minimal namespace."""
    import ast
    import os as _os
    src_path = _os.path.join(
        _os.path.dirname(__file__), "..", "tasks", "llm_completion.py",
    )
    with open(src_path) as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if (isinstance(node, ast.FunctionDef)
                and node.name == "_get_previous_source_mode"):
            ns = {"json": __import__("json")}
            exec(compile(ast.Module(body=[node], type_ignores=[]),
                         src_path, "exec"), ns)
            return ns["_get_previous_source_mode"]
    raise RuntimeError("_get_previous_source_mode not found in source")


class TestGetPreviousSourceMode:
    def test_returns_none_when_no_llm_nodes(self, app):
        fn = _load_real_get_previous_source_mode()
        alice = _make_user("alice")
        _db.session.commit()
        chain = [
            _make_node(alice, content="root"),
            _make_node(alice, content="child"),
        ]
        assert fn(chain) is None

    def test_finds_most_recent_mode_marker(self, app):
        """_get_previous_source_mode should walk the chain in reverse and
        return the source_mode of the nearest LLM node that stored one."""
        import json as _json
        fn = _load_real_get_previous_source_mode()

        alice = _make_user("alice")
        llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
        _db.session.commit()

        root = _make_node(alice, content="root")
        older_llm = _make_node(
            llm_user, parent_id=root.id, content="older",
            node_type="llm", llm_model="gpt-5",
        )
        older_llm.tool_calls_meta = _json.dumps([
            {"name": "_mode", "source_mode": "voice"},
        ])
        user_msg = _make_node(
            alice, parent_id=older_llm.id, content="reply",
        )
        newer_llm = _make_node(
            llm_user, parent_id=user_msg.id, content="newer",
            node_type="llm", llm_model="gpt-5",
        )
        newer_llm.tool_calls_meta = _json.dumps([
            {"name": "_mode", "source_mode": "textmode"},
        ])
        _db.session.commit()

        chain = [root, older_llm, user_msg, newer_llm]
        assert fn(chain) == "textmode"
        # Truncate the chain to before newer_llm: should fall back to voice.
        assert fn(chain[:3]) == "voice"

    def test_ignores_llm_nodes_without_mode_marker(self, app):
        import json as _json
        fn = _load_real_get_previous_source_mode()

        alice = _make_user("alice")
        llm_user = _make_user("gpt-5", twitter_id="llm-gpt-5")
        _db.session.commit()

        root = _make_node(alice, content="root")
        llm_no_mode = _make_node(
            llm_user, parent_id=root.id, content="old, no marker",
            node_type="llm", llm_model="gpt-5",
        )
        llm_no_mode.tool_calls_meta = _json.dumps([
            {"name": "propose_todo", "status": "success"},
        ])
        _db.session.commit()

        assert fn([root, llm_no_mode]) is None


# ── {user_export} plan gate ─────────────────────────────────────────────

class TestUserExportPlanGate:
    """An uncapped {user_export} is refused for non-Pro users before any
    LLM node exists. The entry itself is always kept: /textmode/start
    answers 202 with `llm_error` instead of an LLM node (it used to 500
    and roll the entry back)."""

    UNCAPPED = "Who am I? {user_export}"
    CAPPED = "Who am I? {user_export?max_export_tokens=100000}"

    def _start(self, app, user, content):
        client = app.test_client()
        _db.session.commit()
        _login(client, user.id)
        return client.post(
            "/api/textmode/start",
            json={"content": content, "model": "gpt-5"},
        )

    def test_alpha_uncapped_keeps_entry_skips_reply(self, app):
        alice = _make_user("alice", plan="alpha")
        resp = self._start(app, alice, self.UNCAPPED)
        assert resp.status_code == 202
        data = resp.get_json()
        assert "llm_node_id" not in data
        assert "Pro" in data["llm_error"]
        assert "{user_export?max_export_tokens=100000}" in data["llm_error"]
        user_node = Node.query.get(data["user_node_id"])
        assert user_node is not None
        assert user_node.get_content() == self.UNCAPPED
        assert Node.query.filter_by(node_type="llm").count() == 0

    def test_free_uncapped_refused(self, app):
        bob = _make_user("bob", plan="free")
        data = self._start(app, bob, self.UNCAPPED).get_json()
        assert "llm_error" in data and "llm_node_id" not in data

    def test_alpha_capped_runs(self, app):
        alice = _make_user("alice", plan="alpha")
        data = self._start(app, alice, self.CAPPED).get_json()
        assert "llm_node_id" in data and "llm_error" not in data

    def test_pro_uncapped_runs(self, app):
        pat = _make_user("pat", plan="pro")
        data = self._start(app, pat, self.UNCAPPED).get_json()
        assert "llm_node_id" in data and "llm_error" not in data

    def test_admin_uncapped_runs(self, app):
        root = _make_user("root", plan="alpha", is_admin=True)
        data = self._start(app, root, self.UNCAPPED).get_json()
        assert "llm_node_id" in data and "llm_error" not in data

    def test_reply_route_answers_400_and_no_node(self, app):
        """/nodes/<id>/llm is the in-thread reply path; it already
        surfaces UserExportValidationError as 400 → toast."""
        alice = _make_user("alice", plan="alpha")
        entry = _make_node(alice, content=self.UNCAPPED)
        _db.session.commit()
        client = app.test_client()
        _login(client, alice.id)
        resp = client.post(f"/api/nodes/{entry.id}/llm", json={})
        assert resp.status_code == 400
        assert "Pro" in resp.get_json()["error"]
        assert Node.query.filter_by(node_type="llm").count() == 0


# ── POST /textmode/from-node/<id> ────────────────────────────────────────

def _prompt_node(user, prompt_key, parent_id=None):
    """A prompt node attached by reference, as the routes make them."""
    from backend.utils.context_artifacts import attach_context_artifacts
    from backend.utils.prompts import get_user_prompt_record
    n = _make_node(user, parent_id=parent_id, content="")
    attach_context_artifacts(
        n.id, user.id, prompt_record=get_user_prompt_record(user.id, prompt_key))
    return n


class TestTextmodeContinueFromNode:
    """POST /textmode/from-node: a Text-mode message under an existing node (the reply box under a
    read reply, #323): the textmode prompt is attached under the node
    when no agentic prompt sits above it, and the message hangs under
    that; inside an agentic thread the message hangs under the node."""

    def _read_reply(self, alice):
        gpt = _make_user("gpt-5")
        return _make_node(gpt, content="the read reply", node_type="llm",
                          llm_model="gpt-5", human_owner=alice)

    def test_attaches_the_text_prompt_under_a_node_without_one(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        reply = self._read_reply(alice)
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{reply.id}",
                           json={"content": "why that one?", "model": "gpt-5"})
        assert resp.status_code == 202
        data = resp.get_json()
        prompt = Node.query.get(data["prompt_node_id"])
        user_node = Node.query.get(data["user_node_id"])
        llm_node = Node.query.get(data["llm_node_id"])
        assert prompt.parent_id == reply.id
        assert prompt.get_prompt_key() == "textmode"
        assert user_node.parent_id == prompt.id
        assert user_node.get_content() == "why that one?"
        assert user_node.ai_usage == reply.ai_usage == "chat"
        assert llm_node.parent_id == user_node.id
        assert llm_node.node_type == "llm"
        assert data["task_id"] == "fake-task-id"

    def _read_thread(self, alice):
        """alice's own node (train) → read prompt → read reply, the read's
        nodes 'chat' as the read routes make them."""
        gpt = _make_user("gpt-5")
        root = _make_node(alice, content="mine", ai_usage="train")
        prompt = _prompt_node(alice, "read_thread", parent_id=root.id)
        read = _make_node(gpt, parent_id=prompt.id, content="picks",
                          node_type="llm", llm_model="gpt-5",
                          human_owner=alice)
        from backend.models import FeedRender
        _db.session.add(FeedRender(node_id=read.id))  # a finished read
        return read

    def test_under_a_read_the_message_takes_the_thread_not_the_read(self, app):
        # #362: the read reply is 'chat' for the tweets it quotes; the
        # user's message under it takes their node above the read. The
        # account is Chat, so Train can only come from the thread (an
        # account set to None gets no reply at all: Peter, 2026-12-14).
        client = app.test_client()
        alice = _make_user("alice", default_ai_usage="chat")
        read = self._read_thread(alice)
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{read.id}",
                           json={"content": "why #2?", "model": "gpt-5"})
        assert resp.status_code == 202, resp.get_json()
        data = resp.get_json()
        assert Node.query.get(data["prompt_node_id"]).ai_usage == "train"
        assert Node.query.get(data["user_node_id"]).ai_usage == "train"
        # The AI answer takes the thread's setting too (voice review
        # 2026-09-29); only the recommendation reply is 'chat'.
        assert Node.query.get(data["llm_node_id"]).ai_usage == "train"

    def test_a_message_under_the_chat_turn_still_takes_the_thread(self, app):
        # One level down (#362): the AI answer about the picks carries the
        # thread's 'train', and so does the next message under it and its
        # own answer. The account is Chat (see above).
        client = app.test_client()
        alice = _make_user("alice", default_ai_usage="chat")
        read = self._read_thread(alice)
        _db.session.commit()
        _login(client, alice.id)
        first = client.post(f"/api/textmode/from-node/{read.id}",
                            json={"content": "why #2?", "model": "gpt-5"})
        first = first.get_json()
        assert Node.query.get(first["llm_node_id"]).ai_usage == "train"

        resp = client.post(
            f"/api/textmode/{first['prompt_node_id']}/message",
            json={"content": "and #3?", "parent_id": first["llm_node_id"],
                  "model": "gpt-5"})
        assert resp.status_code == 202, resp.get_json()
        data = resp.get_json()
        assert Node.query.get(data["user_node_id"]).ai_usage == "train"
        assert Node.query.get(data["llm_node_id"]).ai_usage == "train"

    def test_the_forms_ai_usage_is_honoured(self, app):
        client = app.test_client()
        alice = _make_user("alice", default_ai_usage="train")
        read = self._read_thread(alice)
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{read.id}", json={
            "content": "keep this out", "ai_usage": "chat",
            "auto_generate": False})
        assert resp.status_code == 202, resp.get_json()
        assert Node.query.get(resp.get_json()["user_node_id"]).ai_usage == "chat"
        resp = client.post(f"/api/textmode/from-node/{read.id}", json={
            "content": "x", "ai_usage": "bogus", "auto_generate": False})
        assert resp.status_code == 400
        resp = client.post(f"/api/textmode/from-node/{read.id}", json={
            "content": "x", "ai_usage": "none", "auto_generate": False})
        assert resp.status_code == 403
        assert resp.get_json()["code"] == "ai_usage_none"

    def test_inside_an_agentic_thread_nothing_is_added(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        system = _prompt_node(alice, "textmode")
        entry = _make_node(alice, parent_id=system.id, content="hello")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{entry.id}",
                           json={"content": "and then", "model": "gpt-5"})
        assert resp.status_code == 202
        data = resp.get_json()
        assert data["prompt_node_id"] is None
        assert Node.query.get(data["user_node_id"]).parent_id == entry.id
        assert "llm_node_id" in data

    def test_auto_generate_off_creates_no_reply(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        reply = self._read_reply(alice)
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{reply.id}",
                           json={"content": "later", "auto_generate": False})
        assert resp.status_code == 202
        data = resp.get_json()
        assert "llm_node_id" not in data
        assert Node.query.get(data["user_node_id"]).parent_id == data["prompt_node_id"]

    def test_someone_elses_node_is_refused(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        bob = _make_user("bob")
        theirs = _make_node(bob, content="bob's")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{theirs.id}",
                           json={"content": "hi"})
        assert resp.status_code == 403
        assert Node.query.filter_by(parent_id=theirs.id).count() == 0

    def test_ai_usage_none_is_refused(self, app):
        client = app.test_client()
        alice = _make_user("alice")
        plain = _make_node(alice, content="no ai here", ai_usage="none")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{plain.id}",
                           json={"content": "hi"})
        assert resp.status_code == 403
        assert resp.get_json()["code"] == "ai_usage_none"
        assert Node.query.filter_by(parent_id=plain.id).count() == 0

    def test_a_none_node_above_refuses_the_reply(self, app):
        # The message's own setting is 'chat', but the reply would read
        # a 'none' entry above: refused before anything is written.
        client = app.test_client()
        alice = _make_user("alice")
        plain = _make_node(alice, content="no ai here", ai_usage="none")
        below = _make_node(alice, parent_id=plain.id, content="later",
                           ai_usage="chat")
        _db.session.commit()
        _login(client, alice.id)

        resp = client.post(f"/api/textmode/from-node/{below.id}",
                           json={"content": "hi", "ai_usage": "chat"})
        assert resp.status_code == 403
        assert resp.get_json()["code"] == "ai_usage_none"
        assert Node.query.filter_by(parent_id=below.id).count() == 0
        assert Node.query.filter_by(node_type="llm").count() == 0
