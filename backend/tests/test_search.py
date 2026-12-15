"""Tests for the search endpoint.

Follows the same pattern as test_log_dashboard_privacy.py:
ENCRYPTION_DISABLED=true, sqlite in-memory, minimal Flask app.
"""

import logging
import os
import sys
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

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

import pytest
from flask import Flask

# ── Force-import real modules ────────────────────────────────────────────
# Only evict specific mocks that test_quotes.py may have installed.
# Do NOT blanket-remove all backend.* mocks — other test files (e.g.
# test_voice_from_node.py) legitimately mock backend.tasks.* modules
# and removing those breaks their tests.
for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import User, Node, ExternalItem  # noqa: E402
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

    from backend.routes.search import search_bp
    app.register_blueprint(search_bp, url_prefix="/api")

    return app


@pytest.fixture
def app():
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


@pytest.fixture
def data(app):
    """Create users and nodes for search tests.

    Structure:
    - alice: human user
    - bob: human user
    - llm_bot: system user representing an LLM model
    - dec_node (alice, user) → llm_reply (llm_bot, llm) → llm_reply2 (llm_bot, llm)
    - jan_node (alice, user)
    - bob_node (bob, user) → bob_llm (llm_bot, llm)
    """
    # Keyword search is the admins' tool (Peter, 2026-11-13; refused for
    # anyone else: TestAdminsOnly). The tests of what it finds search as
    # admins, who also find only their own entries and references.
    alice = User(username="alice", approved=True, is_admin=True)
    bob = User(username="bob", approved=True, is_admin=True)
    llm_bot = User(username="claude-3-opus", approved=True)
    _db.session.add_all([alice, bob, llm_bot])
    _db.session.flush()

    # Alice's nodes: one in December, one in January
    dec_node = Node(
        user_id=alice.id, human_owner_id=alice.id,
        content="My December reflection on winter solstice",
        privacy_level="private", node_type="user",
        created_at=datetime(2025, 12, 15),
    )
    jan_node = Node(
        user_id=alice.id, human_owner_id=alice.id,
        content="January new year resolutions and plans",
        privacy_level="private", node_type="user",
        created_at=datetime(2026, 1, 10),
    )
    _db.session.add_all([dec_node, jan_node])
    _db.session.flush()

    # LLM reply to Alice's dec_node (owned by bot, parented to Alice's node)
    llm_reply = Node(
        user_id=llm_bot.id, human_owner_id=alice.id,
        parent_id=dec_node.id,
        content="LLM response about winter traditions",
        privacy_level="private", node_type="llm",
        llm_model="claude-3-opus",
        created_at=datetime(2025, 12, 20),
    )
    _db.session.add(llm_reply)
    _db.session.flush()

    # Second-level LLM reply (Human → LLM → LLM chain)
    llm_reply2 = Node(
        user_id=llm_bot.id, human_owner_id=alice.id,
        parent_id=llm_reply.id,
        content="Deeper LLM winter follow-up",
        privacy_level="private", node_type="llm",
        llm_model="claude-3-opus",
        created_at=datetime(2025, 12, 21),
    )

    # Bob's node (should never appear in Alice's search)
    bob_node = Node(
        user_id=bob.id, human_owner_id=bob.id,
        content="Bob's December winter thoughts",
        privacy_level="public", node_type="user",
        created_at=datetime(2025, 12, 18),
    )
    _db.session.add_all([llm_reply2, bob_node])
    _db.session.flush()

    # Bob's LLM reply (should not appear in Alice's search)
    bob_llm = Node(
        user_id=llm_bot.id, human_owner_id=bob.id,
        parent_id=bob_node.id,
        content="LLM response about Bob's winter",
        privacy_level="private", node_type="llm",
        llm_model="claude-3-opus",
        created_at=datetime(2025, 12, 19),
    )
    _db.session.add(bob_llm)
    _db.session.commit()

    return dict(
        alice_id=alice.id, bob_id=bob.id, llm_bot_id=llm_bot.id,
        dec_node_id=dec_node.id, jan_node_id=jan_node.id,
        llm_reply_id=llm_reply.id, llm_reply2_id=llm_reply2.id,
        bob_node_id=bob_node.id, bob_llm_id=bob_llm.id,
    )


def _login(client, user_id):
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user_id)
        sess["_fresh"] = True


class TestSearch:

    def test_no_params_returns_400(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search")
        assert resp.status_code == 400

    def test_keyword_search_finds_match(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=solstice")
        assert resp.status_code == 200
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["dec_node_id"]
        assert "<mark>" in resp.json["results"][0]["snippet"]

    def test_keyword_search_case_insensitive(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=DECEMBER")
        assert resp.status_code == 200
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["dec_node_id"]

    def test_only_returns_accessible_nodes(self, app, data):
        """Alice sees her own nodes + LLM replies in her threads, not Bob's."""
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=winter")
        ids = [r["id"] for r in resp.json["results"]]
        assert data["bob_node_id"] not in ids
        assert data["bob_llm_id"] not in ids
        # Alice has: dec_node, llm_reply, llm_reply2 (all contain "winter")
        assert data["dec_node_id"] in ids
        assert data["llm_reply_id"] in ids
        assert data["llm_reply2_id"] in ids

    def test_date_range_filter(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?from=2025-12-01&to=2025-12-31")
        assert resp.status_code == 200
        ids = [r["id"] for r in resp.json["results"]]
        assert data["dec_node_id"] in ids
        assert data["llm_reply_id"] in ids
        assert data["llm_reply2_id"] in ids
        assert data["jan_node_id"] not in ids

    def test_keyword_plus_date_range(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=winter&from=2025-12-01&to=2025-12-16")
        assert resp.status_code == 200
        # Only dec_node (Dec 15) matches; llm_node is Dec 20
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["dec_node_id"]

    def test_node_type_filter(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=winter&node_type=llm")
        assert resp.status_code == 200
        assert resp.json["total"] == 2  # llm_reply + llm_reply2
        for r in resp.json["results"]:
            assert r["node_type"] == "llm"

    def test_pagination(self, app, data):
        """Keyword search pages by cursor: each answer continues from the
        last one's next_cursor; `total` is the answer's own results (no
        count of all matches) and `has_more` is "not exhausted"."""
        client = app.test_client()
        _login(client, data["alice_id"])
        # 3 "winter" matches, newest first: llm_reply2, llm_reply, dec_node
        resp = client.get("/api/search?q=winter&per_page=1")
        assert resp.status_code == 200
        assert [r["id"] for r in resp.json["results"]] == [
            data["llm_reply2_id"]]
        assert resp.json["total"] == 1
        assert resp.json["has_more"] is True
        assert resp.json["exhausted"] is False

        seen = [data["llm_reply2_id"]]
        cursor = resp.json["next_cursor"]
        while cursor:
            resp = client.get("/api/search", query_string={
                "q": "winter", "per_page": 1, "cursor": cursor})
            assert resp.status_code == 200
            seen += [r["id"] for r in resp.json["results"]]
            cursor = resp.json["next_cursor"]
        assert seen == [data["llm_reply2_id"], data["llm_reply_id"],
                        data["dec_node_id"]]
        assert resp.json["has_more"] is False
        assert resp.json["exhausted"] is True

        # An older client's page 3 (no cursor): an empty, final page.
        resp = client.get("/api/search?q=winter&per_page=1&page=3")
        assert resp.json["results"] == []
        assert resp.json["has_more"] is False

    def test_response_shape(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=solstice")
        body = resp.json
        assert "results" in body
        assert "page" in body
        assert "per_page" in body
        assert "total" in body
        assert "has_more" in body
        assert body["search_type"] == "keyword"
        assert body["exhausted"] is True
        assert body["next_cursor"] is None
        # The oldest entry the scan covered: dec_node, Dec 15.
        assert body["searched_back_to"] == "2025-12-15T00:00:00Z"
        assert "unreadable" not in body

        r = body["results"][0]
        for key in ["id", "preview", "snippet", "node_type",
                     "created_at", "username", "child_count",
                     "parent_id", "score"]:
            assert key in r

    def test_date_only_search(self, app, data):
        """Date range without keyword should return all nodes in range."""
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?from=2026-01-01&to=2026-01-31")
        assert resp.status_code == 200
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["jan_node_id"]
        # No keyword, so snippet should be None
        assert resp.json["results"][0]["snippet"] is None

    def test_llm_reply_in_own_thread_appears(self, app, data):
        """LLM nodes in user's thread should be searchable."""
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=traditions")
        assert resp.status_code == 200
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["llm_reply_id"]

    def test_deep_llm_chain_appears(self, app, data):
        """Human → LLM → LLM chain: second-level LLM is searchable."""
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=follow-up")
        assert resp.status_code == 200
        assert resp.json["total"] == 1
        assert resp.json["results"][0]["id"] == data["llm_reply2_id"]

    def test_other_users_llm_replies_hidden(self, app, data):
        """Bob's LLM replies should not appear in Alice's search."""
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=Bob's winter")
        ids = [r["id"] for r in resp.json["results"]]
        assert data["bob_llm_id"] not in ids
        assert data["bob_node_id"] not in ids


class TestAdminsOnly:
    """Keyword search decrypts every entry of the caller on each request,
    so only admins have it (Peter, 2026-11-13: "keyword search is costly
    because of KMS, and is allowed only for admins"). Anyone else is
    refused before an entry or reference is read; the clients offer them
    search by meaning only. Fails on main: 200 with their own results."""

    @pytest.fixture
    def carol(self, app, data):
        carol = User(username="carol", approved=True)
        _db.session.add(carol)
        _db.session.flush()
        node = Node(user_id=carol.id, human_owner_id=carol.id,
                    content="Carol's winter notes", privacy_level="private",
                    node_type="user", created_at=datetime(2025, 12, 10))
        item = ExternalItem(user_id=carol.id, source="web_clip",
                            external_id="c" * 64, title="Winter",
                            fetched_at=datetime(2026, 1, 3))
        item.set_content("a winter page")
        _db.session.add_all([node, item])
        _db.session.commit()
        return carol.id

    @pytest.fixture
    def reads(self, monkeypatch):
        """Every entry and reference whose text the request reads."""
        seen = []
        for model in (Node, ExternalItem):
            real = model.get_content

            def record(row, _real=real):
                seen.append(row)
                return _real(row)
            monkeypatch.setattr(model, "get_content", record)
        return seen

    @pytest.mark.parametrize("query", [
        "q=winter", "q=winter&scope=external", "from=2025-12-01",
        "scope=external&to=2026-02-01", "q=winter&page=2", "",
        "q=winter&cursor=2026-01-01T00:00:00|9",
        "q=winter&scope=external&cursor=null|9"])
    def test_refused_for_anyone_but_an_admin(self, app, carol, reads, query):
        client = app.test_client()
        _login(client, carol)
        resp = client.get(f"/api/search?{query}")
        assert resp.status_code == 403
        assert resp.json == {"error": "Keyword search is only for admins."}
        assert reads == []

    def test_an_admin_set_to_none_keeps_it(self, app, data, reads):
        """Control: admins are unchanged, also with AI usage None (no AI
        is involved in keyword search)."""
        alice = User.query.get(data["alice_id"])
        alice.default_ai_usage = "none"
        _db.session.commit()
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=solstice")
        assert resp.status_code == 200
        assert [r["id"] for r in resp.json["results"]] == [data["dec_node_id"]]
        assert reads


class TestExternalScope:
    """scope=external: keyword search over saved references, not nodes."""

    @pytest.fixture
    def refs(self, app, data):
        clip = ExternalItem(
            user_id=data["alice_id"], source="web_clip", external_id="a" * 64,
            title="Winter gardening guide", url="https://example.com/g",
            fetched_at=datetime(2026, 1, 10),
        )
        clip.set_content("How to keep tomatoes alive through the cold.")
        tweet = ExternalItem(
            user_id=data["alice_id"], source="twitter_bookmark",
            external_id="123", author_handle="gardener",
            posted_at=datetime(2025, 12, 5), fetched_at=datetime(2026, 1, 12),
        )
        tweet.set_content("Solstice thoughts: štědrá zima")
        bobs = ExternalItem(
            user_id=data["bob_id"], source="web_clip", external_id="b" * 64,
            title="Bob's solstice page", fetched_at=datetime(2026, 1, 11),
        )
        bobs.set_content("solstice solstice solstice")
        _db.session.add_all([clip, tweet, bobs])
        _db.session.commit()
        return dict(clip_id=clip.id, tweet_id=tweet.id, bobs_id=bobs.id)

    def test_matches_references_not_nodes(self, app, data, refs):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=solstice&scope=external")
        assert resp.status_code == 200
        assert resp.json["scope"] == "external"
        # The archive has a "solstice" node; only the reference comes back.
        assert [r["id"] for r in resp.json["results"]] == [refs["tweet_id"]]
        r = resp.json["results"][0]
        assert r["kind"] == "external"
        assert r["source"] == "twitter_bookmark"
        assert r["author_handle"] == "gardener"
        assert "<mark>" in r["snippet"]

    def test_title_matches_and_diacritics_fold(self, app, data, refs):
        client = app.test_client()
        _login(client, data["alice_id"])
        # "gardening" appears only in the clip's title.
        resp = client.get("/api/search?q=gardening&scope=external")
        assert [r["id"] for r in resp.json["results"]] == [refs["clip_id"]]
        assert resp.json["results"][0]["title"] == "Winter gardening guide"
        resp = client.get("/api/search?q=stedra&scope=external")
        assert [r["id"] for r in resp.json["results"]] == [refs["tweet_id"]]

    def test_other_users_references_hidden(self, app, data, refs):
        client = app.test_client()
        _login(client, data["bob_id"])
        resp = client.get("/api/search?q=solstice&scope=external")
        assert [r["id"] for r in resp.json["results"]] == [refs["bobs_id"]]

    def test_date_range_uses_posted_then_saved(self, app, data, refs):
        client = app.test_client()
        _login(client, data["alice_id"])
        # Tweet posted 2025-12-05 (saved 2026-01-12); clip saved 2026-01-10.
        resp = client.get("/api/search?scope=external&from=2026-01-01")
        assert [r["id"] for r in resp.json["results"]] == [refs["clip_id"]]
        resp = client.get("/api/search?scope=external&to=2025-12-31")
        assert [r["id"] for r in resp.json["results"]] == [refs["tweet_id"]]
        assert resp.json["results"][0]["created_at"].startswith("2025-12-05")

    def test_archive_scope_unchanged(self, app, data, refs):
        client = app.test_client()
        _login(client, data["alice_id"])
        resp = client.get("/api/search?q=solstice")
        assert [r["id"] for r in resp.json["results"]] == [data["dec_node_id"]]


# A harmless marker: an inert element whose only purpose is to show
# whether markup in stored text reaches the response as markup.
PROBE = '<i data-loore-probe="1">probe</i>'
PROBE_ESCAPED = '&lt;i data-loore-probe=&quot;1&quot;&gt;probe&lt;/i&gt;'


class TestResultsAreEscaped:
    """Search results show stored text as text.

    Both clients render `snippet` and `preview` as markup (the web as
    HTML, iOS by parsing the <mark> runs), so every character of stored
    text is escaped and the only tags are the <mark>s added around
    matches after escaping. Tweets and clipped pages carry text an
    outside party wrote; it must never reach the page as HTML.
    """

    def _node(self, user_id, content, created_at=datetime(2026, 2, 1)):
        node = Node(user_id=user_id, human_owner_id=user_id,
                    content=content, privacy_level="private",
                    node_type="user", created_at=created_at)
        _db.session.add(node)
        _db.session.commit()
        return node.id

    def _get(self, app, user_id, url):
        client = app.test_client()
        _login(client, user_id)
        resp = client.get(url)
        assert resp.status_code == 200
        return resp.json["results"]

    def test_keyword_snippet_and_preview_escape_markup(self, app, data):
        self._node(data["alice_id"], f"Notes {PROBE} on equinox & tides")
        [r] = self._get(app, data["alice_id"], "/api/search?q=equinox")
        assert "<i" not in r["snippet"]
        assert r["snippet"] == (
            f"Notes {PROBE_ESCAPED} on <mark>equinox</mark> &amp; tides")
        assert r["preview"] == f"Notes {PROBE_ESCAPED} on equinox &amp; tides"

    def test_preview_escaped_without_keyword(self, app, data):
        self._node(data["alice_id"], f"{PROBE} dated only",
                   created_at=datetime(2026, 3, 3))
        [r] = self._get(app, data["alice_id"],
                        "/api/search?from=2026-03-01&to=2026-03-31")
        assert r["snippet"] is None
        assert r["preview"] == f"{PROBE_ESCAPED} dated only"

    def test_reference_snippet_and_preview_escaped(self, app, data):
        clip = ExternalItem(
            user_id=data["alice_id"], source="web_clip", external_id="c" * 64,
            title="A clipped page", fetched_at=datetime(2026, 1, 10))
        clip.set_content(f"Clipped text {PROBE} about equinox")
        _db.session.add(clip)
        _db.session.commit()
        [r] = self._get(app, data["alice_id"],
                        "/api/search?q=equinox&scope=external")
        assert r["snippet"] == (
            f"Clipped text {PROBE_ESCAPED} about <mark>equinox</mark>")
        assert r["preview"] == f"Clipped text {PROBE_ESCAPED} about equinox"
        # Title-only match: the snippet is the opening text, escaped.
        [r] = self._get(app, data["alice_id"],
                        "/api/search?q=clipped%20page&scope=external")
        assert r["snippet"] == f"Clipped text {PROBE_ESCAPED} about equinox"

    def test_term_inside_html_like_string(self, app, data):
        self._node(data["alice_id"], '<span title="equinox">x</span>')
        [r] = self._get(app, data["alice_id"], "/api/search?q=equinox")
        assert r["snippet"] == (
            '&lt;span title=&quot;<mark>equinox</mark>&quot;&gt;'
            'x&lt;/span&gt;')

    def test_query_that_looks_like_markup(self, app, data):
        self._node(data["alice_id"], "if a <b> c then d")
        [r] = self._get(app, data["alice_id"], "/api/search?q=%3Cb%3E")
        assert r["snippet"] == "if a <mark>&lt;b&gt;</mark> c then d"

    def test_highlight_added_after_escaping(self, app, data):
        # Literal entity text in a note: the match on "amp" is inside the
        # stored "&amp;", so escaping must come first and the mark must
        # wrap the stored characters, not the escaped ones.
        self._node(data["alice_id"], "fish &amp; chips")
        [r] = self._get(app, data["alice_id"], "/api/search?q=amp")
        assert r["snippet"] == "fish &amp;<mark>amp</mark>; chips"

    def test_unicode_diacritics_and_emoji(self, app, data):
        self._node(data["alice_id"], "Štědrá večer 🎄 <štědrá> den")
        [r] = self._get(app, data["alice_id"], "/api/search?q=stedra")
        assert r["snippet"] == (
            "<mark>Štědrá</mark> večer 🎄 &lt;<mark>štědrá</mark>&gt; den")


class TestSnippetHelper:
    """`_snippet` on its own: windows and truncation stay escaped."""

    def test_window_cut_never_splits_an_entity(self, app):
        from backend.routes.search import _snippet
        text = "&" * 100 + " equinox " + "<" * 100
        out = _snippet(text, "equinox", context_chars=10)
        assert out == ("..." + "&amp;" * 9 + " <mark>equinox</mark> "
                       + "&lt;" * 9 + "...")

    def test_no_match_returns_escaped_opening(self, app):
        from backend.routes.search import _snippet
        text = "a" * 199 + "<b>"
        assert _snippet(text, "zzz") == "a" * 199 + "&lt;..."

    def test_keyword_of_only_combining_marks_returns(self, app):
        # Folds to "": used to loop forever appending empty <mark>s.
        from backend.routes.search import _snippet
        assert _snippet("café <b>", "́") == "café &lt;b&gt;"


# ── The keyword scan: batches, cursor, time budget ──────────────────────
#
# Keyword search reads the caller's rows newest first, a batch at a time,
# unwraps each key group's data keys with the batched helper, and stops at
# a full page, at the time budget or at the end of the rows; the answer's
# next_cursor continues it. These tests count what was decrypted (Node /
# ExternalItem.get_content), what the key service was asked and the SQL
# statements, so "nothing past the stopping point" is checked directly.

T0 = datetime(2026, 2, 1)


def _admin(name):
    user = User(username=name, approved=True, is_admin=True)
    _db.session.add(user)
    _db.session.commit()
    return user


def _entries(user, texts, dates=None):
    """Entries of *user*, the i-th written at T0 + i hours (the last is
    the newest) unless *dates* gives each its own (None: no date).
    Returns their ids."""
    nodes = [Node(user_id=user.id, human_owner_id=user.id, content=text,
                  privacy_level="private", node_type="user",
                  created_at=T0 + timedelta(hours=i))
             for i, text in enumerate(texts)]
    _db.session.add_all(nodes)
    _db.session.commit()
    ids = [n.id for n in nodes]
    if dates is not None:
        # An UPDATE, so a None is stored as NULL (the column has a default).
        for node_id, when in zip(ids, dates):
            _db.session.execute(
                Node.__table__.update().where(Node.__table__.c.id == node_id)
                .values(created_at=when))
        _db.session.commit()
        _db.session.expire_all()
    return ids


def _scan_order(ids, dates):
    """*ids* in the scan's order: newest first, undated last, then id."""
    return [i for _, i in sorted(
        zip(dates, ids),
        key=lambda p: (p[0] is None, -(p[0] or T0).timestamp(), -p[1]))]


def _client(app, user):
    # The requests share the fixture's app context, where Flask-Login
    # keeps the last request's user (g._login_user): drop it.
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    _login(client, user.id)
    return client


def _get(client, **params):
    resp = client.get("/api/search", query_string=params)
    assert resp.status_code == 200, resp.json
    return resp.json


@pytest.fixture
def decrypted(monkeypatch):
    """Ids of the entries whose text a request decrypts, in order."""
    seen = []
    real = Node.get_content

    def record(node):
        seen.append(node.id)
        return real(node)
    monkeypatch.setattr(Node, "get_content", record)
    return seen


class TestKeywordScan:

    def test_a_full_page_stops_the_scan(self, app, decrypted):
        """The page fills from the newest rows; no older row is
        decrypted, and the cursor names the last one read."""
        dora = _admin("dora")
        ids = _entries(dora, [f"needle {i}" for i in range(30)])
        app.config["KEYWORD_SEARCH_BATCH_ROWS"] = 10
        newest = ids[::-1]
        body = _get(_client(app, dora), q="needle", per_page=3)
        assert [r["id"] for r in body["results"]] == newest[:3]
        assert decrypted == newest[:3]
        assert body["total"] == 3
        assert body["exhausted"] is False
        assert body["has_more"] is True
        third = T0 + timedelta(hours=27)
        assert body["next_cursor"] == f"{third.isoformat()}|{newest[2]}"
        assert body["searched_back_to"] == third.isoformat() + "Z"

    def test_default_page_is_twenty(self, app, decrypted):
        dora = _admin("dora")
        _entries(dora, [f"needle {i}" for i in range(25)])
        body = _get(_client(app, dora), q="needle")
        assert len(body["results"]) == 20
        assert len(decrypted) == 20
        assert body["per_page"] == 20

    def test_cursor_walk_with_shared_dates_and_no_dates(self, app, decrypted):
        """Following next_cursor covers every match once, in order: rows
        that share a date (an import) and rows without a date (after all
        dated rows, by id) included; every row is decrypted once."""
        dora = _admin("dora")
        h = timedelta(hours=1)
        dates = [T0, T0, T0 + h, T0, None, T0 + 2 * h, None, T0 - h,
                 T0 + h, None, T0, T0 - h]
        texts = ["needle", "hay", "needle", "needle", "needle", "needle",
                 "hay", "needle", "needle", "needle", "needle", "hay"]
        ids = _entries(dora, texts, dates=dates)
        order = _scan_order(ids, dates)
        matching = [i for i in order if texts[ids.index(i)] == "needle"]
        app.config["KEYWORD_SEARCH_BATCH_ROWS"] = 3

        client = _client(app, dora)
        found, back_to, cursor = [], [], None
        for _ in range(20):
            params = {"q": "needle", "per_page": 2}
            if cursor:
                params["cursor"] = cursor
            body = _get(client, **params)
            found += [r["id"] for r in body["results"]]
            back_to.append(body["searched_back_to"])
            cursor = body["next_cursor"]
            assert body["has_more"] is (cursor is not None)
            if body["exhausted"]:
                assert cursor is None
                break
        assert found == matching
        assert decrypted == order
        # Undated rows come last; while the scan is among them it has
        # reached back to the oldest dated row.
        assert order[-3:] == sorted(
            [i for i, d in zip(ids, dates) if d is None], reverse=True)
        assert back_to == sorted(back_to, reverse=True)
        assert back_to[-1] == (T0 - h).isoformat() + "Z"

    def test_the_cursor_keeps_microseconds(self, app, decrypted):
        """Rows a microsecond apart (writes stamped by utcnow) and rows
        sharing one are each read once."""
        dora = _admin("dora")
        us = timedelta(microseconds=1)
        dates = [T0 + us, T0 + 2 * us, T0 + us, T0 + 3 * us, T0]
        ids = _entries(dora, ["needle"] * 5, dates=dates)
        client = _client(app, dora)
        found, cursor = [], None
        for _ in range(10):
            params = {"q": "needle", "per_page": 1}
            if cursor:
                params["cursor"] = cursor
            body = _get(client, **params)
            found += [r["id"] for r in body["results"]]
            cursor = body["next_cursor"]
            if body["exhausted"]:
                break
        assert found == _scan_order(ids, dates)
        assert decrypted == found

    def test_the_time_budget_stops_a_slow_scan(self, app, monkeypatch):
        """Each decrypt takes a second of a fake clock; the budget is
        checked row by row inside the batch, so the scan stops after the
        row that used it up and answers with what it found and a cursor.
        The next request has a budget of its own and goes on from there."""
        import backend.routes.search as search
        dora = _admin("dora")
        texts = ["needle" if i % 4 == 0 else "hay" for i in range(30)]
        ids = _entries(dora, texts)
        newest = ids[::-1]
        now = [100.0]
        monkeypatch.setattr(search, "_clock", lambda: now[0])
        read = []
        real = Node.get_content

        def slow(node):
            now[0] += 1.0
            read.append(node.id)
            return real(node)
        monkeypatch.setattr(Node, "get_content", slow)
        app.config["KEYWORD_SEARCH_BUDGET_SECONDS"] = 5
        client = _client(app, dora)

        body = _get(client, q="needle")
        assert read == newest[:5]
        expected = [i for i in newest[:5] if texts[ids.index(i)] == "needle"]
        assert expected and [r["id"] for r in body["results"]] == expected
        assert body["exhausted"] is False
        assert body["next_cursor"].endswith(f"|{newest[4]}")
        assert body["searched_back_to"] == (
            T0 + timedelta(hours=25)).isoformat() + "Z"

        body = _get(client, q="needle", cursor=body["next_cursor"])
        assert read == newest[:10]
        assert body["next_cursor"].endswith(f"|{newest[9]}")

    def test_a_scan_with_no_match_before_the_budget_is_not_no_results(
            self, app, monkeypatch):
        import backend.routes.search as search
        dora = _admin("dora")
        _entries(dora, ["hay"] * 12)
        now = [0.0]
        monkeypatch.setattr(search, "_clock", lambda: now[0])
        real = Node.get_content

        def slow(node):
            now[0] += 3.0
            return real(node)
        monkeypatch.setattr(Node, "get_content", slow)
        app.config["KEYWORD_SEARCH_BUDGET_SECONDS"] = 5
        body = _get(_client(app, dora), q="needle")
        assert body["results"] == []
        assert body["exhausted"] is False
        assert body["next_cursor"]
        assert body["searched_back_to"]

    def test_an_exhausted_scan(self, app, decrypted):
        dora = _admin("dora")
        ids = _entries(dora, ["needle one", "hay", "needle two"])
        body = _get(_client(app, dora), q="needle")
        assert [r["id"] for r in body["results"]] == [ids[2], ids[0]]
        assert body["exhausted"] is True
        assert body["has_more"] is False
        assert body["next_cursor"] is None
        assert body["searched_back_to"] == T0.isoformat() + "Z"
        assert sorted(decrypted) == sorted(ids)

    def test_a_cursor_at_the_end_answers_exhausted(self, app):
        dora = _admin("dora")
        _entries(dora, ["needle"] * 4)
        app.config["KEYWORD_SEARCH_BATCH_ROWS"] = 4
        client = _client(app, dora)
        body = _get(client, q="needle", per_page=4)
        # A full batch: whether more rows follow is not known yet.
        assert len(body["results"]) == 4 and body["exhausted"] is False
        body = _get(client, q="needle", per_page=4,
                    cursor=body["next_cursor"])
        assert body["results"] == [] and body["exhausted"] is True
        assert body["next_cursor"] is None
        # Back to the oldest row, which the previous answer covered.
        assert body["searched_back_to"] == T0.isoformat() + "Z"

    def test_an_unreadable_row_is_skipped_and_counted(
            self, app, monkeypatch, caplog):
        dora = _admin("dora")
        ids = _entries(dora, ["needle a", "needle b", "needle c"])
        bad = ids[1]
        real = Node.get_content

        def flaky(node):
            if node.id == bad:
                raise ValueError("stored value does not decrypt")
            return real(node)
        monkeypatch.setattr(Node, "get_content", flaky)
        with caplog.at_level(logging.WARNING, logger="backend.routes.search"):
            body = _get(_client(app, dora), q="needle")
        assert [r["id"] for r in body["results"]] == [ids[2], ids[0]]
        assert body["unreadable"] == 1
        assert body["exhausted"] is True
        logged = [r.getMessage() for r in caplog.records
                  if r.name == "backend.routes.search"]
        assert logged == [f"Keyword search skipped an unreadable entry "
                          f"{bad} (ValueError)"]

    def test_a_key_service_outage_ends_the_search(self, app, monkeypatch):
        dora = _admin("dora")
        _entries(dora, ["needle"] * 5)
        tried = []

        def down(node):
            tried.append(node.id)
            raise ConnectionResetError("connection reset")
        monkeypatch.setattr(Node, "get_content", down)
        resp = _client(app, dora).get("/api/search?q=needle")
        assert resp.status_code == 503
        assert resp.json == {"error": (
            "Search could not read your entries just now. "
            "Try again in a minute.")}
        assert len(tried) == 1

    def test_an_old_clients_page_two_is_empty(self, app, decrypted):
        dora = _admin("dora")
        _entries(dora, ["needle"] * 30)
        body = _get(_client(app, dora), q="needle", page=2)
        assert body["results"] == []
        assert body["has_more"] is False
        assert body["total"] == 0
        assert decrypted == []

    def test_a_cursor_never_reaches_another_persons_rows(self, app, decrypted):
        """Another person's rows lie between the caller's in date order,
        and a cursor names one of them: every answer holds the caller's
        rows only, and no row of the other person is decrypted."""
        dora = _admin("dora")
        erin = _admin("erin")
        h = timedelta(hours=1)
        mine = _entries(dora, ["needle"] * 4,
                        dates=[T0, T0 + 2 * h, T0 + 4 * h, T0 + 6 * h])
        theirs = _entries(erin, ["needle"] * 4,
                          dates=[T0 + h, T0 + 3 * h, T0 + 5 * h, T0 + 7 * h])
        app.config["KEYWORD_SEARCH_BATCH_ROWS"] = 2
        client = _client(app, dora)

        found, cursor = [], None
        for _ in range(10):
            params = {"q": "needle", "per_page": 1}
            if cursor:
                params["cursor"] = cursor
            body = _get(client, **params)
            found += [r["id"] for r in body["results"]]
            cursor = body["next_cursor"]
            if body["exhausted"]:
                break
        assert found == mine[::-1]

        # A cursor that names the other person's row only narrows the
        # caller's own scan.
        crafted = f"{(T0 + 5 * h).isoformat()}|{theirs[2]}"
        body = _get(client, q="needle", per_page=10, cursor=crafted)
        assert [r["id"] for r in body["results"]] == [mine[2], mine[1], mine[0]]
        assert not set(decrypted) & set(theirs)

    def test_an_invalid_cursor_is_refused(self, app, decrypted):
        dora = _admin("dora")
        _entries(dora, ["needle"])
        client = _client(app, dora)
        for bad in ("nonsense", "2026-13-01T00:00:00|4", "null|x",
                    "2026-02-01T00:00:00+20:00|5",
                    "2026-02-01T00:00:00+00:00|5"):
            resp = client.get("/api/search", query_string={
                "q": "needle", "cursor": bad})
            assert resp.status_code == 400
            assert resp.json == {"error": "Invalid cursor"}
        assert decrypted == []

    def test_filters_apply_before_anything_is_decrypted(
            self, app, data, decrypted):
        client = app.test_client()
        _login(client, data["alice_id"])
        body = _get(client, q="winter", **{"from": "2025-12-01",
                                           "to": "2025-12-16"})
        assert [r["id"] for r in body["results"]] == [data["dec_node_id"]]
        assert decrypted == [data["dec_node_id"]]
        del decrypted[:]
        _get(client, q="winter", node_type="llm")
        assert decrypted == [data["llm_reply2_id"], data["llm_reply_id"]]

    def test_only_the_callers_rows_are_read(self, app, data, decrypted):
        client = app.test_client()
        _login(client, data["alice_id"])
        _get(client, q="winter")
        assert decrypted
        assert data["bob_node_id"] not in decrypted
        assert data["bob_llm_id"] not in decrypted

    def test_statements_do_not_grow_with_the_rows_read(self, app):
        """No per-row query: the prompt-link check that get_content()
        makes is loaded with each batch, and the results' reply counts in
        one query. Ten rows and forty rows (one batch each) cost the same
        statements."""
        from sqlalchemy import event

        def statements(user):
            seen = []

            def record(conn, cursor, statement, *args):
                seen.append(statement)
            event.listen(_db.engine, "before_cursor_execute", record)
            try:
                body = _get(_client(app, user), q="needle", per_page=100)
            finally:
                event.remove(_db.engine, "before_cursor_execute", record)
            return body, seen

        dora, erin = _admin("dora"), _admin("erin")
        _entries(dora, ["needle"] * 10)
        _entries(erin, ["needle"] * 40)
        small, few = statements(dora)
        large, many = statements(erin)
        assert (len(small["results"]), len(large["results"])) == (10, 40)
        assert len(few) == len(many)
        # The batch's prompt links: one query for the batch.
        assert sum(s.lstrip().startswith("SELECT node_context_artifact.")
                   for s in many) == 1, many

    def test_child_counts_match_the_replies(self, app, data):
        client = app.test_client()
        _login(client, data["alice_id"])
        body = _get(client, q="winter")
        counts = {r["id"]: r["child_count"] for r in body["results"]}
        assert counts == {data["llm_reply2_id"]: 0, data["llm_reply_id"]: 1,
                          data["dec_node_id"]: 1}


@pytest.fixture
def key_service(monkeypatch, request):
    """Encryption on, the key service a local stand-in that records the
    thread of each unwrap call; the key cache empty."""
    from backend.utils import encryption
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME",
                       "projects/t/locations/l/keyRings/r/cryptoKeys/k")
    monkeypatch.setattr(encryption, "_wrap_dek",
                        lambda dek: b"wrapped:" + dek)
    calls = []

    def decrypt(request):
        calls.append(threading.current_thread().name)
        return SimpleNamespace(
            plaintext=request["ciphertext"][len(b"wrapped:"):])
    monkeypatch.setattr(encryption, "_kms_decrypt", decrypt)
    # The cache's containers are the data-key cache's own (PR 845): it is
    # emptied through its helper, before the test and after it.
    encryption._clear_dek_cache()
    request.addfinalizer(encryption._clear_dek_cache)

    def cold():
        encryption._clear_dek_cache()
        calls.clear()
    return SimpleNamespace(calls=calls, cold=cold, module=encryption)


class TestKeywordScanUnwrapsKeysTogether:

    def _encrypted_entries(self, user, texts):
        nodes = []
        for i, text in enumerate(texts):
            node = Node(user_id=user.id, human_owner_id=user.id,
                        privacy_level="private", node_type="user",
                        created_at=T0 + timedelta(hours=i))
            node.set_content(text)   # a data key of its own
            nodes.append(node)
        _db.session.add_all(nodes)
        _db.session.commit()
        return nodes

    def test_every_key_through_the_batched_helper_once(
            self, app, key_service):
        dora = _admin("dora")
        texts = [f"entry {i}" + (" needle" if i % 3 == 0 else "")
                 for i in range(40)]
        nodes = self._encrypted_entries(dora, texts)
        wrapped = {key_service.module.wrapped_dek_of(n.content)
                   for n in nodes}
        assert len(wrapped) == 40 and None not in wrapped
        key_service.cold()

        body = _get(_client(app, dora), q="needle", per_page=100)
        assert len(body["results"]) == 14 and body["exhausted"] is True
        assert len(key_service.calls) == 40
        assert all(name.startswith("dek-unwrap")
                   for name in key_service.calls)

        # The keys are cached now: the same search asks for none.
        key_service.calls.clear()
        _get(_client(app, dora), q="needle", per_page=100)
        assert key_service.calls == []

    def test_a_full_page_unwraps_one_round_ahead_at_most(
            self, app, key_service):
        """The first key group of a request is one round of the pool (8):
        a page that fills within it unwraps no more keys than that."""
        dora = _admin("dora")
        texts = [f"entry {i}" + (" needle" if i % 3 == 0 else "")
                 for i in range(40)]
        self._encrypted_entries(dora, texts)
        key_service.cold()
        body = _get(_client(app, dora), q="needle", per_page=2)
        assert len(body["results"]) == 2
        assert len(key_service.calls) == (
            key_service.module.DEK_PREFETCH_CONCURRENCY)


class TestReferencesKeywordScan:
    """scope=external: the same scan over saved references, newest saved
    first (saved_at, else fetched_at)."""

    def _refs(self, user, texts, saved):
        items = []
        for i, (text, when) in enumerate(zip(texts, saved)):
            item = ExternalItem(user_id=user.id, source="web_clip",
                                external_id=f"{user.id}-{i}".ljust(64, "x"),
                                title=f"Page {i}", fetched_at=T0,
                                saved_at=when)
            item.set_content(text)
            items.append(item)
        _db.session.add_all(items)
        _db.session.commit()
        return [i.id for i in items]

    def test_cursor_walk_in_saved_order(self, app, monkeypatch):
        dora = _admin("dora")
        h = timedelta(hours=1)
        saved = [T0 + 3 * h, T0 + h, T0 + 5 * h, T0 + h, T0 + 2 * h,
                 T0 + 4 * h, T0]
        texts = ["needle", "needle", "hay", "needle", "needle", "needle",
                 "needle"]
        ids = self._refs(dora, texts, saved)
        order = _scan_order(ids, saved)
        matching = [i for i in order if texts[ids.index(i)] == "needle"]
        read = []
        real = ExternalItem.get_content
        monkeypatch.setattr(ExternalItem, "get_content",
                            lambda item: read.append(item.id) or real(item))
        app.config["KEYWORD_SEARCH_BATCH_ROWS"] = 2
        client = _client(app, dora)
        found, cursor = [], None
        for _ in range(20):
            params = {"q": "needle", "per_page": 2, "scope": "external"}
            if cursor:
                params["cursor"] = cursor
            body = _get(client, **params)
            assert body["scope"] == "external"
            assert all(r["kind"] == "external" for r in body["results"])
            found += [r["id"] for r in body["results"]]
            cursor = body["next_cursor"]
            if body["exhausted"]:
                break
        assert found == matching
        assert read == order
        assert body["searched_back_to"] == T0.isoformat() + "Z"

    def test_old_clients_page_two_and_a_title_match(self, app):
        dora = _admin("dora")
        ids = self._refs(dora, ["text"], [T0])
        client = _client(app, dora)
        body = _get(client, q="page 0", scope="external")
        assert [r["id"] for r in body["results"]] == ids
        body = _get(client, q="page 0", scope="external", page=2)
        assert body["results"] == [] and body["has_more"] is False
