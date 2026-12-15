"""Tests for semantic search / embeddings (#155).

Covers: vector pack/unpack + cosine, top-k ranking, sweep candidate
selection (privacy + staleness), the /api/search/semantic endpoint
(ownership scoping, no-key 503), and the agentic retrieval helper.
OpenAI is never called — embed_texts is monkeypatched everywhere.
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

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    User, Node, NodeEmbedding, ExternalItem, ExternalItemEmbedding,
)
from backend.utils.embeddings import (  # noqa: E402
    content_hash, cosine_similarity, pack_vector, unpack_vector,
    top_k_similar, retrieve_relevant_snippets,
)

# Import the sweep candidate selector against stub glue
_GLUE = ("backend.celery_app", "backend.tasks.embeddings")
_saved_glue = {k: sys.modules.get(k) for k in _GLUE}
sys.modules["backend.celery_app"] = MagicMock()
sys.modules.pop("backend.tasks.embeddings", None)
from backend.tasks.embeddings import (  # noqa: E402
    _candidate_external_items, _candidate_nodes, _embedding_owner_id,
    sweep as _sweep,
)
for _k, _v in _saved_glue.items():
    if _v is None:
        sys.modules.pop(_k, None)
    else:
        sys.modules[_k] = _v


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["OPENAI_API_KEY_CHAT"] = "fake-key"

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
    app = _make_app()
    with app.app_context():
        _db.create_all()
        # With External references on: the sweep embeds their references.
        user = User(username="tester", external_content_enabled=True)
        _db.session.add(user)
        _db.session.commit()
        yield app
        _db.session.rollback()
        _db.drop_all()


@pytest.fixture
def client(app):
    client = app.test_client()
    user = User.query.first()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True
    return client


def _mk_node(uid, content, ai_usage="chat", node_type="text"):
    node = Node(user_id=uid, human_owner_id=uid, node_type=node_type,
                ai_usage=ai_usage)
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


def _mk_embedding(node, vector):
    emb = NodeEmbedding(
        node_id=node.id,
        user_id=node.human_owner_id or node.user_id,
        model="text-embedding-3-small",
        content_hash=content_hash(node.get_content()),
        vector=pack_vector(vector),
    )
    _db.session.add(emb)
    _db.session.commit()
    return emb


# ── Pure vector math ─────────────────────────────────────────────────────

def test_pack_unpack_roundtrip():
    values = [0.1, -0.5, 0.0, 2.5]
    out = list(unpack_vector(pack_vector(values)))
    assert out == pytest.approx(values, abs=1e-6)


def test_cosine_similarity():
    assert cosine_similarity([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine_similarity([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine_similarity([1, 0], [-1, 0]) == pytest.approx(-1.0)
    assert cosine_similarity([0, 0], [1, 0]) == 0.0


def test_top_k_similar_ranks_and_filters():
    rows = [
        (1, pack_vector([1.0, 0.0])),
        (2, pack_vector([0.9, 0.1])),
        (3, pack_vector([0.0, 1.0])),
    ]
    ranked = top_k_similar([1.0, 0.0], rows, k=2, min_score=0.5)
    assert [nid for nid, _ in ranked] == [1, 2]
    assert ranked[0][1] > ranked[1][1]


# ── Sweep candidate selection ────────────────────────────────────────────

def test_candidates_respect_privacy_and_staleness(app):
    with app.app_context():
        uid = User.query.first().id
        fresh = _mk_node(uid, "embed me")
        private = _mk_node(uid, "never send", ai_usage="none")
        stale = _mk_node(uid, "old content")
        _mk_embedding(stale, [1.0, 0.0])
        stale.set_content("edited content")  # hash now differs
        _db.session.commit()
        current = _mk_node(uid, "already embedded")
        _mk_embedding(current, [0.5, 0.5])

        out = _candidate_nodes(50)
        ids = {node.id for node, _, _, _ in out}
        assert fresh.id in ids       # missing embedding → candidate
        assert stale.id in ids       # hash mismatch → candidate
        assert private.id not in ids  # ai_usage none → never embedded
        assert current.id not in ids  # up to date → skipped


def test_candidates_skip_owners_whose_account_is_none(app):
    """#346: nothing new is embedded for an account set to 'none', even
    for nodes and references still marked 'chat'. AI replies follow their
    human owner's account, not the llm-<model> author's."""
    with app.app_context():
        allowed = User.query.first()
        opted_out = User(username="optedout", default_ai_usage="none",
                         external_content_enabled=True)
        llm = User(username="llm-x", twitter_id="llm-x",
                   default_ai_usage="none")
        _db.session.add_all([opted_out, llm])
        _db.session.commit()
        kept = _mk_node(allowed.id, "embed me")
        skipped = _mk_node(opted_out.id, "old chat node")
        reply = Node(user_id=llm.id, human_owner_id=allowed.id,
                     node_type="llm", ai_usage="chat")
        reply.set_content("an AI reply")
        _db.session.add(reply)
        refs = []
        for i, uid in enumerate((allowed.id, opted_out.id)):
            item = ExternalItem(user_id=uid, source="web_clip",
                                external_id=str(i) * 64)
            item.set_content("a clipped page")
            _db.session.add(item)
            refs.append(item)
        _db.session.commit()

        ids = {node.id for node, _, _, _ in _candidate_nodes(50)}
        assert kept.id in ids and reply.id in ids
        assert skipped.id not in ids
        ref_ids = {item.id for item, _ in _candidate_external_items(50)}
        assert ref_ids == {refs[0].id}


def test_candidates_skip_a_user_whose_account_is_on_hold(app):
    """#269: while an account deletion waits (or its purge runs), nothing
    new of the user's is embedded; after a restore it is again. A waiting
    "Delete all my content" does not stop the embedding of what is
    written after it (#590): the content it hid is left out by itself."""
    from datetime import datetime
    from backend.models import UserDataPurge
    with app.app_context():
        user = User.query.first()
        node = _mk_node(user.id, "written after the request")
        item = ExternalItem(user_id=user.id, source="web_clip",
                            external_id="f" * 64)
        item.set_content("a page")
        content = UserDataPurge(user_id=user.id, source="self",
                                scope="hidden", status="scheduled",
                                scheduled_for=datetime.utcnow())
        _db.session.add_all([item, content])
        _db.session.commit()
        assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id in {i.id for i, _ in _candidate_external_items(50)}
        content.status = "cancelled"
        job = UserDataPurge(user_id=user.id, source="self", scope="all",
                            delete_account=True, status="scheduled",
                            scheduled_for=datetime.utcnow())
        _db.session.add(job)
        _db.session.commit()
        assert node.id not in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id not in {i.id for i, _ in _candidate_external_items(50)}
        job.status = "cancelled"
        _db.session.commit()
        assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id in {i.id for i, _ in _candidate_external_items(50)}


def test_a_reference_saved_without_text_is_no_candidate(app):
    """Save a link keeps a page Loore could not read with no text. It has
    nothing to embed, and left in it would come back at the head of every
    sweep; once the person pastes its text it is embedded."""
    with app.app_context():
        user = User.query.first()
        empty = ExternalItem(user_id=user.id, source="web_clip",
                             external_id="e" * 64, title="A page")
        empty.set_content("")
        _db.session.add(empty)
        _db.session.commit()
        assert empty.id not in {i.id for i, _ in _candidate_external_items(50)}
        empty.set_content("The text the person pasted.")
        _db.session.commit()
        assert empty.id in {i.id for i, _ in _candidate_external_items(50)}


def test_candidates_skip_a_blocked_account_while_payments_are_on(app):
    """#697: nothing new is embedded for an account the admin blocked
    (deactivated) while payments are on, whatever its paid set; unblocked,
    it is again. Control: payments off, the query is what it was."""
    from datetime import datetime
    with app.app_context():
        user = User.query.first()
        user.plan = "alpha"   # the paid set, by hand
        user.approved = False
        user.deactivated_at = datetime.utcnow()
        node = _mk_node(user.id, "written before the block")
        item = ExternalItem(user_id=user.id, source="web_clip",
                            external_id="b" * 64)
        item.set_content("a page")
        _db.session.add(item)
        _db.session.commit()
        app.config["PAYMENTS_ENABLED"] = True
        try:
            assert node.id not in {n.id for n, _, _, _ in _candidate_nodes(50)}
            assert item.id not in {
                i.id for i, _ in _candidate_external_items(50)}
            user.approved = True   # unblocked
            _db.session.commit()
            assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
            user.approved = False
            _db.session.commit()
        finally:
            app.config["PAYMENTS_ENABLED"] = False
        assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id in {i.id for i, _ in _candidate_external_items(50)}


def test_candidates_skip_an_account_marked_as_spam_while_payments_are_on(
        app):
    """#713: nothing new is embedded for an account the gate let in that
    the admin then marked as spam while payments are on, whatever its paid
    set; approved by hand (Activate), it is again. Control: payments off,
    the query is what it was."""
    from datetime import datetime
    with app.app_context():
        user = User.query.first()
        user.plan = "alpha"   # the paid set, by hand
        user.approved = True
        user.let_in_at = datetime.utcnow()   # let in by the gate
        user.spam = True
        node = _mk_node(user.id, "written before the mark")
        item = ExternalItem(user_id=user.id, source="web_clip",
                            external_id="s" * 64)
        item.set_content("a page")
        _db.session.add(item)
        _db.session.commit()
        app.config["PAYMENTS_ENABLED"] = True
        try:
            assert node.id not in {n.id for n, _, _, _ in _candidate_nodes(50)}
            assert item.id not in {
                i.id for i, _ in _candidate_external_items(50)}
            user.let_in_at = None   # Activate: approved by hand
            _db.session.commit()
            assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
            user.let_in_at = datetime.utcnow()
            _db.session.commit()
        finally:
            app.config["PAYMENTS_ENABLED"] = False
        assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id in {i.id for i, _ in _candidate_external_items(50)}


def test_embedding_owner_is_human_not_llm_author(app):
    # AI-reply nodes are authored by the synthetic llm-<model> account but
    # owned by the human (human_owner_id). Embedding cost + the row must both
    # bill the human, never the placeholder account.
    with app.app_context():
        human = User.query.first()
        llm = User(username="llm-claude", twitter_id="llm-claude-opus-4.6")
        _db.session.add(llm)
        _db.session.commit()
        ai_node = Node(user_id=llm.id, human_owner_id=human.id,
                       node_type="llm", ai_usage="chat")
        own_node = Node(user_id=human.id, human_owner_id=human.id,
                        node_type="text", ai_usage="chat")
        assert _embedding_owner_id(ai_node) == human.id
        assert _embedding_owner_id(own_node) == human.id
        assert _embedding_owner_id(ai_node) != llm.id


# ── Two sweeps at once (2026-11-07) ──────────────────────────────────────

def test_a_row_another_sweep_wrote_meanwhile_does_not_fail_the_sweep(
        app, monkeypatch):
    """Two sweeps read the same newest nodes; the other one inserts the
    rows first. This sweep keeps the other's rows, inserts the rest, and
    finishes (it used to stop on the unique node_id)."""
    with app.app_context():
        uid = User.query.first().id
        first = _mk_node(uid, "first node")
        second = _mk_node(uid, "second node")
        item = ExternalItem(user_id=uid, source="web_clip",
                            external_id="e" * 64)
        item.set_content("a clipped page")
        _db.session.add(item)
        _db.session.commit()
        calls = []

        def embed(texts, key, **kw):
            calls.append(len(texts))
            if len(calls) == 1:
                # The other sweep, between this one's read and insert.
                _mk_embedding(first, [9.0, 9.0])
                _db.session.add(ExternalItemEmbedding(
                    item_id=item.id, user_id=uid, model="m",
                    content_hash="other", vector=pack_vector([9.0, 9.0])))
                _db.session.commit()
            return [[0.1, 0.2] for _ in texts]
        monkeypatch.setitem(_sweep.__globals__, "embed_texts", embed)
        out = _sweep(50)
        assert out["status"] == "ok"
        assert out["embedded"] == 1 and out["external_embedded"] == 0
        rows = {e.node_id: e for e in NodeEmbedding.query.all()}
        assert set(rows) == {first.id, second.id}
        assert list(unpack_vector(rows[first.id].vector)) == [9.0, 9.0]
        assert rows[second.id].content_hash == content_hash(second.content)
        assert ExternalItemEmbedding.query.one().content_hash == "other"


def test_a_second_sweep_skips_while_one_runs(app, monkeypatch):
    """The task holds the sweep lock (utils/run_locks): a sweep queued
    while another runs returns at once, and the next one runs."""
    import types
    import backend.tasks
    from backend.tests.fake_redis import install
    redis = install(monkeypatch)
    stub = types.SimpleNamespace(
        celery=types.SimpleNamespace(task=lambda *a, **k: (lambda f: f)),
        flask_app=app)
    monkeypatch.setitem(sys.modules, "backend.celery_app", stub)
    monkeypatch.delitem(sys.modules, "backend.tasks.embeddings",
                        raising=False)
    monkeypatch.setattr(backend.tasks, "embeddings",
                        getattr(backend.tasks, "embeddings", None),
                        raising=False)
    import backend.tasks.embeddings as tasks_embeddings
    ran = []
    monkeypatch.setattr(tasks_embeddings, "sweep",
                        lambda limit: ran.append(limit) or {"status": "ok"})
    from backend.utils import run_locks
    held = run_locks.RunLock(tasks_embeddings.SWEEP_LOCK_KEY, "other",
                             tasks_embeddings.SWEEP_LOCK_TTL)
    assert held.acquire()
    assert tasks_embeddings.sweep_embeddings(7) == {
        "status": "skipped", "reason": "running"}
    assert ran == []
    held.release()
    assert tasks_embeddings.sweep_embeddings(7) == {"status": "ok"}
    assert ran == [7]
    assert redis.get(tasks_embeddings.SWEEP_LOCK_KEY) is None


# ── Semantic endpoint ────────────────────────────────────────────────────

def _patch_query_embedding(monkeypatch, vector):
    import backend.routes.search as search_module  # noqa: F401
    import backend.utils.embeddings as emb_module
    monkeypatch.setattr(
        emb_module, "embed_texts",
        lambda texts, key, **kw: [vector for _ in texts])


def test_semantic_search_ranks_own_nodes(app, client, monkeypatch):
    with app.app_context():
        uid = User.query.first().id
        close = _mk_node(uid, "a note about gardening tomatoes")
        far = _mk_node(uid, "quarterly tax filing notes")
        _mk_embedding(close, [1.0, 0.0])
        _mk_embedding(far, [0.0, 1.0])
        close_id = close.id

    _patch_query_embedding(monkeypatch, [1.0, 0.05])
    resp = client.get("/api/search/semantic?q=growing vegetables")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["mode"] == "semantic"
    assert [r["id"] for r in body["results"]] == [close_id]
    assert body["results"][0]["score"] > 0.9


def test_semantic_search_excludes_other_users(app, client, monkeypatch):
    with app.app_context():
        other = User(username="other")
        _db.session.add(other)
        _db.session.commit()
        foreign = _mk_node(other.id, "someone else's note")
        _mk_embedding(foreign, [1.0, 0.0])

    _patch_query_embedding(monkeypatch, [1.0, 0.0])
    resp = client.get("/api/search/semantic?q=note")
    assert resp.status_code == 200
    assert resp.get_json()["results"] == []


def test_semantic_search_respects_date_range(app, client, monkeypatch):
    from datetime import datetime as dt
    with app.app_context():
        uid = User.query.first().id
        old = _mk_node(uid, "march reflections on gardens")
        new = _mk_node(uid, "april reflections on gardens")
        old.created_at = dt(2026, 3, 20)
        new.created_at = dt(2026, 4, 20)
        _db.session.commit()
        _mk_embedding(old, [1.0, 0.0])
        _mk_embedding(new, [0.95, 0.05])
        old_id, new_id = old.id, new.id

    _patch_query_embedding(monkeypatch, [1.0, 0.0])
    body = client.get(
        "/api/search/semantic?q=gardens&from=2026-04-16").get_json()
    ids = [r["id"] for r in body["results"]]
    assert new_id in ids
    assert old_id not in ids

    body = client.get(
        "/api/search/semantic?q=gardens&to=2026-04-01").get_json()
    ids = [r["id"] for r in body["results"]]
    assert old_id in ids
    assert new_id not in ids

    resp = client.get("/api/search/semantic?q=gardens&from=not-a-date")
    assert resp.status_code == 400


def _mk_reference(uid, content, vector, **kw):
    item = ExternalItem(user_id=uid, source=kw.pop("source", "web_clip"),
                        external_id=kw.pop("external_id", "x" * 64), **kw)
    item.set_content(content)
    _db.session.add(item)
    _db.session.commit()
    _db.session.add(ExternalItemEmbedding(
        item_id=item.id, user_id=uid, model="text-embedding-3-small",
        content_hash=content_hash(content), vector=pack_vector(vector)))
    _db.session.commit()
    return item


def test_semantic_search_external_scope_returns_only_references(
        app, client, monkeypatch):
    with app.app_context():
        uid = User.query.first().id
        node = _mk_node(uid, "my own note on tomatoes")
        _mk_embedding(node, [1.0, 0.0])
        ref = _mk_reference(uid, "a clipped guide to tomatoes", [0.9, 0.1],
                            title="Tomato guide", url="https://e.x/t")
        other = User(username="other")
        _db.session.add(other)
        _db.session.commit()
        _mk_reference(other.id, "someone else's clip", [1.0, 0.0],
                      external_id="y" * 64)
        node_id, ref_id = node.id, ref.id

    _patch_query_embedding(monkeypatch, [1.0, 0.0])
    body = client.get("/api/search/semantic?q=tomatoes&scope=external").get_json()
    assert body["scope"] == "external"
    assert [r["id"] for r in body["results"]] == [ref_id]
    assert body["results"][0]["kind"] == "external"
    assert body["results"][0]["title"] == "Tomato guide"

    # Default scope still merges the node in, ranked by score.
    body = client.get("/api/search/semantic?q=tomatoes").get_json()
    assert body["scope"] == "archive"
    assert [(r["id"], r.get("kind", "node")) for r in body["results"]] == [
        (node_id, "node"), (ref_id, "external")]


def test_references_off_the_sweep_embeds_none_of_the_accounts_references(
        app):
    """With "External references" off nothing of the account's references
    goes to the embedding model; its entries still do. Turned on again,
    the references without a vector are candidates again."""
    with app.app_context():
        user = User.query.first()
        user.external_content_enabled = False
        node = _mk_node(user.id, "an entry of mine")
        item = ExternalItem(user_id=user.id, source="web_clip",
                            external_id="o" * 64)
        item.set_content("a clipped page")
        _db.session.add(item)
        _db.session.commit()
        assert node.id in {n.id for n, _, _, _ in _candidate_nodes(50)}
        assert item.id not in {
            i.id for i, _ in _candidate_external_items(50)}
        user.external_content_enabled = True
        _db.session.commit()
        assert item.id in {i.id for i, _ in _candidate_external_items(50)}


def test_references_off_the_sweep_keeps_the_vectors_made_before(
        app, monkeypatch):
    """The sweep deletes no reference vector of an account with External
    references off, and sends none of its references."""
    with app.app_context():
        user = User.query.first()
        kept = _mk_reference(user.id, "indexed while on", [1.0, 0.0])
        user.external_content_enabled = False
        later = ExternalItem(user_id=user.id, source="web_clip",
                             external_id="l" * 64)
        later.set_content("saved while off")
        _db.session.add(later)
        _db.session.commit()
        sent = []

        def embed(texts, key, **kw):
            sent.append(list(texts))
            return [[0.0, 1.0] for _ in texts]
        monkeypatch.setitem(_sweep.__globals__, "embed_texts", embed)
        result = _sweep(50)
        assert result["status"] == "ok"
        assert result["external_embedded"] == 0
        assert sent == []
        rows = ExternalItemEmbedding.query.filter_by(user_id=user.id).all()
        assert [r.item_id for r in rows] == [kept.id]


def test_references_off_the_references_page_search_still_finds_them(
        app, client, monkeypatch):
    """The person's own search on the References page (scope=external)
    and the archive search are not changed by the switch: what has a
    vector is found with External references off as with them on."""
    with app.app_context():
        user = User.query.first()
        ref = _mk_reference(user.id, "a clipped guide to tomatoes",
                            [0.9, 0.1], title="Tomato guide",
                            url="https://e.x/t")
        user.external_content_enabled = False
        _db.session.commit()
        ref_id = ref.id

    _patch_query_embedding(monkeypatch, [1.0, 0.0])
    body = client.get(
        "/api/search/semantic?q=tomatoes&scope=external").get_json()
    assert [r["id"] for r in body["results"]] == [ref_id]
    body = client.get("/api/search/semantic?q=tomatoes").get_json()
    assert ref_id in [r["id"] for r in body["results"]
                      if r.get("kind") == "external"]


def test_semantic_search_requires_query(app, client):
    assert client.get("/api/search/semantic").status_code == 400


def test_semantic_search_503_without_key(app, client):
    app.config["OPENAI_API_KEY_CHAT"] = None
    resp = client.get("/api/search/semantic?q=x")
    assert resp.status_code == 503


# ── Agentic retrieval helper ─────────────────────────────────────────────

def test_retrieve_relevant_snippets_excludes_chain(app, monkeypatch):
    with app.app_context():
        uid = User.query.first().id
        in_chain = _mk_node(uid, "already in the conversation")
        archive = _mk_node(uid, "an older relevant entry " + "x" * 500)
        _mk_embedding(in_chain, [1.0, 0.0])
        _mk_embedding(archive, [0.95, 0.05])

        import backend.utils.embeddings as emb_module
        monkeypatch.setattr(
            emb_module, "embed_texts",
            lambda texts, key, **kw: [[1.0, 0.0] for _ in texts])

        results = retrieve_relevant_snippets(
            uid, "query", [in_chain.id], "fake-key",
            k=4, min_score=0.3, snippet_chars=100)
        assert [nid for nid, _, _, _ in results] == [archive.id]
        # Snippet is truncated with ellipsis
        assert results[0][2].endswith("…")
        assert len(results[0][2]) <= 101


# ── /search/neighbors (admin inspector — node's own embedding as query) ───

def test_neighbors_ranks_excluding_self(app, client):
    with app.app_context():
        uid = User.query.first().id
        focal = _mk_node(uid, "thinking about leaving my job")
        near = _mk_node(uid, "career change reflections")
        far = _mk_node(uid, "what to cook for dinner")
        _mk_embedding(focal, [1.0, 0.0, 0.0])
        _mk_embedding(near, [0.9, 0.1, 0.0])
        _mk_embedding(far, [0.0, 0.0, 1.0])
        focal_id, near_id = focal.id, near.id

    res = client.get(f"/api/search/neighbors?node_id={focal_id}")
    assert res.status_code == 200
    data = res.get_json()
    ids = [r["id"] for r in data["results"]]
    assert focal_id not in ids          # never returns itself
    assert ids[0] == near_id            # nearest first
    top = data["results"][0]
    assert {"username", "created_at", "score", "preview"} <= set(top)


def test_neighbors_unembedded_node_returns_empty(app, client):
    with app.app_context():
        uid = User.query.first().id
        nid = _mk_node(uid, "no embedding here").id
    res = client.get(f"/api/search/neighbors?node_id={nid}")
    assert res.status_code == 200
    assert res.get_json()["results"] == []


def test_neighbors_other_users_node_forbidden(app, client):
    with app.app_context():
        other = User(username="other")
        _db.session.add(other)
        _db.session.commit()
        nid = _mk_node(other.id, "someone else's node").id
    res = client.get(f"/api/search/neighbors?node_id={nid}")
    assert res.status_code == 403


# ── Chunked numpy scan (#330 review: bounded memory, same results) ──────

def _rand_rows(n, dim, seed=0):
    import random
    rnd = random.Random(seed)
    return [(i, pack_vector([rnd.uniform(-1, 1) for _ in range(dim)]))
            for i in range(1, n + 1)]


def test_top_k_similar_matches_reference_cosine_across_chunks(monkeypatch):
    """Scores and ordering equal the pure-Python cosine_similarity (the
    definition), and the running top-k across chunk boundaries equals a
    global sort — the best rows must survive being spread over chunks."""
    import backend.utils.embeddings as emb_module
    monkeypatch.setattr(emb_module, "EMBEDDING_SCAN_CHUNK", 7)
    rows = _rand_rows(50, 16)
    query = [0.3 * (i % 5) - 0.6 for i in range(16)]
    reference = sorted(
        ((nid, cosine_similarity(query, unpack_vector(blob)))
         for nid, blob in rows),
        key=lambda pair: pair[1], reverse=True)
    reference = [(nid, s) for nid, s in reference if s >= 0.1][:9]
    got = top_k_similar(query, iter(rows), k=9, min_score=0.1)  # generator
    assert [nid for nid, _ in got] == [nid for nid, _ in reference]
    for (_, a), (_, b) in zip(got, reference):
        assert a == pytest.approx(b, abs=1e-12)
    assert all(isinstance(s, float) for _, s in got)


def test_top_k_similar_ties_keep_row_order_and_k_zero():
    rows = [(1, pack_vector([1.0, 0.0])), (2, pack_vector([2.0, 0.0])),
            (3, pack_vector([0.5, 0.0]))]
    ranked = top_k_similar([1.0, 0.0], rows, k=2)
    assert [nid for nid, _ in ranked] == [1, 2]  # all tie at 1.0
    assert top_k_similar([1.0, 0.0], rows, k=0) == []
    assert top_k_similar([1.0, 0.0], [], k=3) == []


def test_top_k_similar_zero_vectors_score_zero():
    rows = [(1, pack_vector([0.0, 0.0])), (2, pack_vector([0.0, 1.0]))]
    ranked = dict(top_k_similar([0.0, 1.0], rows, k=5, min_score=-1.0))
    assert ranked[1] == 0.0
    assert ranked[2] == pytest.approx(1.0)
    # A zero query has no direction — nothing matches (old code: all 0.0).
    assert top_k_similar([0.0, 0.0], rows, k=5, min_score=-1.0) == []


def test_top_k_similar_skips_rows_of_another_dimension(caplog):
    """A row embedded under a different model must be missing, not scored
    as garbage against a truncated vector (old zip() behavior)."""
    rows = [
        (1, pack_vector([1.0, 0.0, 0.0])),   # wrong dim: 3 vs query's 2
        (2, pack_vector([0.9, 0.1])),
    ]
    with caplog.at_level("WARNING", logger="backend.utils.embeddings"):
        ranked = top_k_similar([1.0, 0.0], rows, k=5, min_score=0.0)
    assert [nid for nid, _ in ranked] == [2]
    assert "skipped 1 rows" in caplog.text


def test_top_k_similar_accepts_memoryview_blobs():
    # psycopg2 hands bytea back as memoryview, not bytes.
    rows = [(1, memoryview(pack_vector([1.0, 0.0]))),
            (2, memoryview(pack_vector([0.0, 1.0])))]
    assert [nid for nid, _ in top_k_similar([1.0, 0.0], rows, k=1)] == [1]


def test_retrieve_relevant_snippets_streams_more_rows_than_a_chunk(
        app, monkeypatch):
    """The DB path (yield_per) feeds the scan one chunk at a time and the
    best match still wins when it sits in the last, partial chunk."""
    import backend.utils.embeddings as emb_module
    monkeypatch.setattr(emb_module, "EMBEDDING_SCAN_CHUNK", 2)
    with app.app_context():
        uid = User.query.first().id
        nodes = []
        for i in range(5):
            n = _mk_node(uid, f"entry number {i}")
            _mk_embedding(n, [1.0, 0.1 * (5 - i)])
            nodes.append(n)
        best = _mk_node(uid, "the best match, in the tail chunk")
        _mk_embedding(best, [1.0, 0.0])
        results = retrieve_relevant_snippets(
            uid, "q", [], "fake-key", k=2, min_score=0.0,
            query_vector=[1.0, 0.0])
        assert [nid for nid, _, _, _ in results] == [best.id, nodes[4].id]


def test_semantic_results_escape_stored_markup(app, client, monkeypatch):
    """Semantic results have no snippet, so clients show `preview` — as
    markup on both. Stored text, including a clipped page someone else
    wrote, comes back escaped (#445). The marker is inert."""
    probe = '<i data-loore-probe="1">probe</i>'
    escaped = '&lt;i data-loore-probe=&quot;1&quot;&gt;probe&lt;/i&gt;'
    with app.app_context():
        uid = User.query.first().id
        node = _mk_node(uid, f"my note {probe} & more")
        _mk_embedding(node, [1.0, 0.0])
        _mk_reference(uid, f"clipped {probe}", [0.9, 0.1], title="<b>T</b>")

    _patch_query_embedding(monkeypatch, [1.0, 0.0])
    body = client.get("/api/search/semantic?q=note").get_json()
    node_r, ref_r = body["results"]
    assert node_r["preview"] == f"my note {escaped} &amp; more"
    assert ref_r["preview"] == f"clipped {escaped}"
    assert node_r["snippet"] is None and ref_r["snippet"] is None
    # The title is a plain-text field (rendered as text by both clients).
    assert ref_r["title"] == "<b>T</b>"


# ── An account set to None has no search (Peter, 2026-11-13, #684) ──────

# These tests change the user in the fixture's own app context, the one
# the client's requests run in: a nested app_context() has a session of
# its own, and the request would read the user it cached before.

def _record_query_embedding(monkeypatch, vector=(1.0, 0.0)):
    """embed_texts replaced by a recorder: the list of what was sent."""
    import backend.utils.embeddings as emb_module
    sent = []

    def fake(texts, key, **kw):
        sent.append(list(texts))
        return [list(vector) for _ in texts]
    monkeypatch.setattr(emb_module, "embed_texts", fake)
    return sent


@pytest.mark.parametrize("query", [
    "q=gardens", "q=gardens&scope=external", "q=gardens&include_external=0",
    "q=gardens&from=2026-01-01", ""])
def test_semantic_search_refused_for_an_account_set_to_none(
        app, client, monkeypatch, query):
    """The search words never reach the embedding model: the request is
    refused with the AI-usage answer before anything else, whatever it
    asks for (fails on main: 200, one embedding call)."""
    from backend.routes.search import SEARCH_REFUSED_MESSAGE
    user = User.query.first()
    node = _mk_node(user.id, "a note about gardens")
    _mk_embedding(node, [1.0, 0.0])
    _mk_reference(user.id, "a clipped garden guide", [1.0, 0.0])
    user.default_ai_usage = "none"
    _db.session.commit()
    sent = _record_query_embedding(monkeypatch)

    resp = client.get(f"/api/search/semantic?{query}")

    assert resp.status_code == 403
    assert resp.get_json() == {"error": SEARCH_REFUSED_MESSAGE,
                               "code": "ai_usage_none", "scope": "account"}
    assert sent == []


def test_semantic_search_works_for_chat_and_train_accounts(
        app, client, monkeypatch):
    """Control: an account set to Chat or Train searches as before, with
    one embedding call per search."""
    user = User.query.first()
    node = _mk_node(user.id, "a note about gardens")
    _mk_embedding(node, [1.0, 0.0])
    node_id = node.id
    sent = _record_query_embedding(monkeypatch)

    for setting in ("chat", "train"):
        user.default_ai_usage = setting
        _db.session.commit()
        resp = client.get("/api/search/semantic?q=gardens")
        assert resp.status_code == 200
        assert [r["id"] for r in resp.get_json()["results"]] == [node_id]
    assert sent == [["gardens"], ["gardens"]]


def test_an_entry_set_to_none_does_not_turn_search_off(
        app, client, monkeypatch):
    """Control: per-entry None on an account that allows AI keeps search
    on; that entry is never embedded, so it is never a result."""
    user = User.query.first()
    shown = _mk_node(user.id, "a note about gardens")
    _mk_embedding(shown, [1.0, 0.0])
    kept = _mk_node(user.id, "a private note about gardens",
                    ai_usage="none")
    assert kept.id not in {n.id for n, _, _, _ in _candidate_nodes(50)}
    shown_id = shown.id
    sent = _record_query_embedding(monkeypatch)

    resp = client.get("/api/search/semantic?q=gardens")

    assert resp.status_code == 200
    assert [r["id"] for r in resp.get_json()["results"]] == [shown_id]
    assert sent == [["gardens"]]


def test_keyword_search_is_unchanged_for_an_account_set_to_none(
        app, client, monkeypatch):
    """Control: the admins' keyword search makes no provider call and
    stays as it is."""
    user = User.query.first()
    user.default_ai_usage = "none"
    user.is_admin = True
    _mk_node(user.id, "a note about gardens")
    sent = _record_query_embedding(monkeypatch)

    resp = client.get("/api/search?q=gardens")

    assert resp.status_code == 200
    assert resp.get_json()["total"] == 1
    assert sent == []


# ── An account at its spend cap (the rule of its other billed calls) ─────

def test_semantic_search_refused_for_an_account_at_its_spend_cap(
        app, client, monkeypatch):
    """The query is not embedded: the spend cap's 402, as for the
    account's other AI use."""
    from backend.utils.spend import current_month
    user = User.query.first()
    user.spend_blocked_month = current_month()
    _db.session.commit()
    sent = _record_query_embedding(monkeypatch)

    for _ in range(3):
        resp = client.get("/api/search/semantic?q=gardens")
        assert resp.status_code == 402
        assert resp.get_json()["error"] == "monthly_spend_limit_reached"
    assert sent == []


def test_an_account_set_to_none_and_capped_gets_the_ai_usage_answer(
        app, client, monkeypatch):
    """Control: the AI-usage refusal still comes first."""
    from backend.utils.spend import current_month
    user = User.query.first()
    user.spend_blocked_month = current_month()
    user.default_ai_usage = "none"
    _db.session.commit()
    sent = _record_query_embedding(monkeypatch)

    resp = client.get("/api/search/semantic?q=gardens")

    assert resp.status_code == 403
    assert resp.get_json()["code"] == "ai_usage_none"
    assert sent == []
