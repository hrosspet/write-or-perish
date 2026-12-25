"""Tests for user artifacts + agentic artifact/feedback tools (issue #158).

Covers: model versioning, latest_per_kind, REST routes (list/get/put/
versions), tool executor handlers (update_artifact, read_artifact,
apply_feedback), the feedback propose→confirm flow, tool_calls_meta content
redaction, status-note injection, and session pinning.

Patterned after test_tts_invalidation.py: sqlite in-memory, minimal
Flask app, ENCRYPTION_DISABLED.
"""
import json
import os
import sys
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

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    User, Node, NodeContextArtifact, UserArtifact, UserFeedback, UserTodo,
    Draft,
)

# ── Import the real llm_completion against stub glue ─────────────────────
# (same pattern as test_context_artifact_pinning.py: stub celery_app +
# llm_providers, drop any cached/mocked task module, import, restore.)
_GLUE = ("backend.celery_app", "backend.llm_providers",
         "backend.tasks.llm_completion")
_saved_glue = {k: sys.modules.get(k) for k in _GLUE}
sys.modules["backend.celery_app"] = MagicMock()
sys.modules["backend.llm_providers"] = MagicMock()
sys.modules.pop("backend.tasks.llm_completion", None)

from backend.tasks.llm_completion import (  # noqa: E402
    _execute_tool_calls, _scan_proposal_statuses, _mark_status_reported,
    _auto_create_drafts, _detect_feedback_proposal, _redact_tool_input,
    _retrieval_injection_text, RESERVED_ARTIFACT_KINDS,
    get_user_artifacts_context, get_user_ai_preferences_content,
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

    _db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.artifacts import artifacts_bp
    app.register_blueprint(artifacts_bp, url_prefix="/api/artifacts")
    from backend.routes.feedback import feedback_bp
    app.register_blueprint(feedback_bp, url_prefix="/api/feedback")
    from backend.routes.drafts import drafts_bp
    app.register_blueprint(drafts_bp, url_prefix="/api/drafts")
    return app


@pytest.fixture
def app():
    app = _make_app()
    with app.app_context():
        _db.create_all()
        user = User(username="tester")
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


def _mk_artifact(user_id, kind, content, title=None, description=None):
    artifact = UserArtifact(
        user_id=user_id, kind=kind,
        title=title or kind.title(), generated_by="test",
        description=description,
    )
    artifact.set_content(content)
    _db.session.add(artifact)
    _db.session.commit()
    return artifact


def _mk_todo(user_id, content, ai_usage="chat"):
    todo = UserTodo(user_id=user_id, generated_by="test", ai_usage=ai_usage)
    todo.set_content(content)
    _db.session.add(todo)
    _db.session.commit()
    return todo


# ── Model ────────────────────────────────────────────────────────────────

def test_latest_for_returns_newest_version(app):
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "memory", "v1")
        _mk_artifact(uid, "memory", "v2")
        latest = UserArtifact.latest_for(uid, "memory")
        assert latest.get_content() == "v2"


def test_latest_per_kind(app):
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "memory", "m1")
        _mk_artifact(uid, "memory", "m2")
        _mk_artifact(uid, "reading-list", "books", title="Reading List")
        latest = UserArtifact.latest_per_kind(uid)
        assert set(latest) == {"memory", "reading-list"}
        assert latest["memory"].get_content() == "m2"


# ── Routes ───────────────────────────────────────────────────────────────

def test_list_includes_empty_defaults(app, client):
    resp = client.get("/api/artifacts/")
    assert resp.status_code == 200
    kinds = {a["kind"] for a in resp.get_json()["artifacts"]}
    assert {"memory", "scratchpad", "intentions"} <= kinds


def test_put_creates_versions_and_get_returns_latest(app, client):
    r1 = client.put("/api/artifacts/memory", json={"content": "first"})
    assert r1.status_code == 200
    r2 = client.put("/api/artifacts/memory", json={"content": "second"})
    assert r2.get_json()["artifact"]["version_number"] == 2

    got = client.get("/api/artifacts/memory").get_json()["artifact"]
    assert got["content"] == "second"

    versions = client.get(
        "/api/artifacts/memory/versions").get_json()["versions"]
    assert len(versions) == 2
    assert versions[0]["version_number"] == 2


def test_put_custom_kind_with_title(app, client):
    resp = client.put("/api/artifacts/reading-list", json={
        "content": "- book", "title": "Reading List"})
    artifact = resp.get_json()["artifact"]
    assert artifact["kind"] == "reading-list"
    assert artifact["title"] == "Reading List"


def test_description_default_store_and_carry_forward(app, client):
    # Built-in default exposes its pre-filled description.
    items = client.get("/api/artifacts/").get_json()["artifacts"]
    memory = next(a for a in items if a["kind"] == "memory")
    assert memory["description"]  # non-empty default

    # Explicit description on a custom kind is stored and returned.
    r = client.put("/api/artifacts/reading-list", json={
        "content": "- book", "title": "Reading List",
        "description": "Books to read"})
    assert r.get_json()["artifact"]["description"] == "Books to read"

    # Omitting description on a later version carries it forward.
    client.put("/api/artifacts/reading-list", json={"content": "- book2"})
    got = client.get("/api/artifacts/reading-list").get_json()["artifact"]
    assert got["description"] == "Books to read"
    assert got["content"] == "- book2"


def test_put_rejects_bad_kind(app, client):
    assert client.put(
        "/api/artifacts/Bad Kind!", json={"content": "x"}
    ).status_code == 400


@pytest.mark.parametrize("kind", ["todo", "profile", "recent_context"])
def test_artifact_writes_refuse_reserved_kinds(app, client, kind):
    """No artifact route writes under a reserved name (#218): an artifact
    named 'todo' would be listed next to the real list in the agentic
    index, and read_artifact on 'todo' reads the list, never it. The
    refusal is a plain message, and nothing is saved."""
    uid = User.query.first().id
    r = client.put(f"/api/artifacts/{kind}",
                   json={"content": "x", "description": "d"})
    assert r.status_code == 400
    assert "can't be saved as an artifact" in r.get_json()["error"]
    assert UserArtifact.query.filter_by(user_id=uid, kind=kind).count() == 0
    # A row made before the guard (by hand here) can't be edited or
    # reverted either.
    old = _mk_artifact(uid, kind, "made before the guard")
    assert client.patch(f"/api/artifacts/{kind}",
                        json={"content": "y"}).status_code == 400
    assert client.post(
        f"/api/artifacts/{kind}/revert/{old.id}").status_code == 400
    assert UserArtifact.query.filter_by(user_id=uid, kind=kind).count() == 1


def test_the_todo_refusal_points_at_the_todo_page(app, client):
    r = client.put("/api/artifacts/todo", json={"content": "- [ ] a"})
    assert r.get_json()["error"] == (
        "Your todo list has its own page and can't be saved as an "
        "artifact. Edit it on the Todo page.")


def test_reserved_kinds_match_the_ai_guard(app):
    """The routes and update_artifact refuse the same names."""
    assert set(RESERVED_ARTIFACT_KINDS) == set(UserArtifact.RESERVED_KINDS)


def test_get_unknown_custom_kind_404(app, client):
    assert client.get("/api/artifacts/nope").status_code == 404


def test_version_ownership_enforced(app, client):
    with app.app_context():
        other = User(username="other")
        _db.session.add(other)
        _db.session.commit()
        foreign = _mk_artifact(other.id, "memory", "secret")
        foreign_id = foreign.id
    assert client.get(
        f"/api/artifacts/versions/{foreign_id}").status_code == 403


def test_patch_edits_own_unpinned_version_in_place(app, client):
    client.put("/api/artifacts/dev-map", json={"content": "- [ ] a"})
    r = client.patch("/api/artifacts/dev-map", json={"content": "- [x] a"})
    assert r.status_code == 200
    assert r.get_json()["artifact"]["version_number"] == 1
    got = client.get("/api/artifacts/dev-map").get_json()["artifact"]
    assert got["content"] == "- [x] a"


def test_patch_over_ai_version_creates_user_version(app, client):
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "dev-map", "- [ ] a", title="Dev Map",
                     description="Ideas")
    r = client.patch("/api/artifacts/dev-map", json={"content": "- [x] a"})
    art = r.get_json()["artifact"]
    assert art["version_number"] == 2
    assert art["generated_by"] == "user"
    assert art["title"] == "Dev Map"
    assert art["description"] == "Ideas"
    # The next click edits the new user version in place.
    r = client.patch("/api/artifacts/dev-map", json={"content": "- [ ] a"})
    assert r.get_json()["artifact"]["version_number"] == 2


def test_patch_over_pinned_version_creates_new_version(app, client):
    client.put("/api/artifacts/dev-map", json={"content": "- [ ] a"})
    with app.app_context():
        uid = User.query.first().id
        pinned = UserArtifact.latest_for(uid, "dev-map")
        node = Node(user_id=uid, node_type="user")
        node.set_content("session")
        _db.session.add(node)
        _db.session.flush()
        _db.session.add(NodeContextArtifact(
            node_id=node.id, artifact_type="user_artifact",
            artifact_id=pinned.id))
        _db.session.commit()
        pinned_id = pinned.id
    r = client.patch("/api/artifacts/dev-map", json={"content": "- [x] a"})
    assert r.get_json()["artifact"]["version_number"] == 2
    # The pinned version keeps the content the session saw.
    old = client.get(f"/api/artifacts/versions/{pinned_id}").get_json()
    assert old["artifact"]["content"] == "- [ ] a"


def test_patch_missing_artifact_404(app, client):
    assert client.patch(
        "/api/artifacts/nope", json={"content": "x"}).status_code == 404


# ── Tool executor ────────────────────────────────────────────────────────

def _run_tool(app, name, inp, uid):
    llm_node = MagicMock()
    llm_node.llm_model = "test-model"
    results = _execute_tool_calls(
        [{"name": name, "input": inp}], llm_node, [], uid)
    return results[0]


def test_update_artifact_tool_creates_and_versions(app):
    with app.app_context():
        uid = User.query.first().id
        r1 = _run_tool(app, "update_artifact",
                       {"kind": "memory", "updated_content": "fact A"}, uid)
        assert r1["status"] == "success"
        assert r1["created"] is True

        assert r1["version"] == 1
        assert r1["previous_version"] is None

        # A change to an existing artifact names the version it is based
        # on (#604).
        r2 = _run_tool(app, "update_artifact",
                       {"kind": "memory", "updated_content": "fact A+B",
                        "base_version": 1}, uid)
        assert r2["created"] is False
        assert (r2["version"], r2["previous_version"]) == (2, 1)
        assert UserArtifact.latest_for(uid, "memory").get_content() == "fact A+B"
        assert UserArtifact.query.filter_by(
            user_id=uid, kind="memory").count() == 2


def test_update_artifact_tool_rejects_bad_kind(app):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "update_artifact",
                      {"kind": "NOT OK", "updated_content": "x"}, uid)
        assert r["status"] == "error"


def test_update_artifact_tool_rejects_reserved_kinds(app):
    """update_artifact must refuse non-UserArtifact kinds (todo / profile /
    recent_context) so it can't create a shadow artifact that diverges from
    the real single-row model. ai_preferences is NOT reserved since Slice 5
    folded it into the artifact model (see the positive test below)."""
    with app.app_context():
        uid = User.query.first().id
        for kind in ("todo", "profile", "recent_context"):
            r = _run_tool(app, "update_artifact",
                          {"kind": kind, "updated_content": "x"}, uid)
            assert r["status"] == "error", kind
            # No shadow UserArtifact row was created.
            assert UserArtifact.query.filter_by(
                user_id=uid, kind=kind).count() == 0, kind
        # The todo error points the model at the proposal path.
        r = _run_tool(app, "update_artifact",
                      {"kind": "todo", "updated_content": "x"}, uid)
        assert "proposal" in r["error"].lower()


def test_update_artifact_writes_ai_preferences(app):
    """Slice 5: ai_preferences is a normal writable UserArtifact kind — the AI
    edits it via update_artifact (no dedicated update_ai_preferences tool)."""
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "update_artifact",
                      {"kind": "ai_preferences",
                       "updated_content": "Be concise. Don't bring up family."},
                      uid)
        assert r["status"] == "success"
        assert r["kind"] == "ai_preferences"
        assert UserArtifact.latest_for(uid, "ai_preferences").get_content() \
            == "Be concise. Don't bring up family."


def test_update_artifact_tool_fills_description(app):
    """The agentic update_artifact tool must set a description (it didn't
    before — AI writes left it null, which blanked the edit form and tripped
    the mandatory-description check). Built-in kind → built-in default;
    explicit value wins; an update with none carries the previous forward."""
    with app.app_context():
        uid = User.query.first().id
        # Built-in kind, no description given → built-in default.
        r = _run_tool(app, "update_artifact",
                      {"kind": "predictions",
                       "updated_content": "AGI by 2030."}, uid)
        assert r["status"] == "success"
        assert UserArtifact.latest_for(uid, "predictions").description == \
            UserArtifact.DEFAULT_DESCRIPTIONS["predictions"]

        # New custom kind with an explicit description.
        _run_tool(app, "update_artifact",
                  {"kind": "reading-list", "updated_content": "Dune",
                   "description": "Books to read"}, uid)
        assert UserArtifact.latest_for(uid, "reading-list").description == \
            "Books to read"
        # Update with no description carries the previous one forward.
        _run_tool(app, "update_artifact",
                  {"kind": "reading-list", "updated_content": "Dune; Piranesi"},
                  uid)
        assert UserArtifact.latest_for(uid, "reading-list").description == \
            "Books to read"


def test_get_default_kind_null_description_serves_default(app, client):
    """A default-kind row with a null description (e.g. an older AI write)
    serves the built-in default, so the edit form prefills it rather than
    coming up blank."""
    with app.app_context():
        uid = User.query.first().id
        a = UserArtifact(user_id=uid, kind="predictions", title="Predictions",
                         generated_by="claude")  # no description
        a.set_content("AGI by 2030.")
        _db.session.add(a)
        _db.session.commit()
    res = client.get("/api/artifacts/predictions")
    assert res.status_code == 200
    assert res.get_json()["artifact"]["description"] == \
        UserArtifact.DEFAULT_DESCRIPTIONS["predictions"]


def test_read_artifact_tool_returns_ref_not_content(app):
    with app.app_context():
        uid = User.query.first().id
        artifact = _mk_artifact(uid, "reading-list", "secret-books")
        r = _run_tool(app, "read_artifact", {"kind": "reading-list"}, uid)
        assert r["status"] == "success"
        assert r["artifact_id"] == artifact.id
        # Content must never sit in tool meta (plaintext column)
        assert "secret-books" not in json.dumps(r)


def test_read_artifact_tool_unknown_kind(app):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "read_artifact", {"kind": "ghost"}, uid)
        assert r["status"] == "error"


# The todo list is read with read_artifact on kind 'todo' (#218); read_todo
# was its own tool before that and stays served for older threads.
_TODO_READS = [("read_artifact", {"kind": "todo"}),
               ("read_artifact", {"kind": " Todo "}),
               ("read_todo", {})]


@pytest.mark.parametrize("name, inp", _TODO_READS)
def test_todo_read_returns_ref_not_content(app, name, inp):
    with app.app_context():
        uid = User.query.first().id
        todo = _mk_todo(uid, "buy milk\nfinish slice 3")
        r = _run_tool(app, name, inp, uid)
        assert r["status"] == "success"
        assert r["name"] == name
        assert r["todo_id"] == todo.id
        assert r["kind"] == "todo"
        assert "artifact_id" not in r
        # Content must never sit in tool meta (plaintext column)
        assert "buy milk" not in json.dumps(r)


def test_todo_read_ignores_an_artifact_named_todo(app):
    """kind 'todo' is the todo list, never a UserArtifact of that name."""
    with app.app_context():
        uid = User.query.first().id
        todo = _mk_todo(uid, "the real list")
        _mk_artifact(uid, "todo", "a shadow artifact")
        r = _run_tool(app, "read_artifact", {"kind": "todo"}, uid)
        assert r["todo_id"] == todo.id
        assert "artifact_id" not in r


@pytest.mark.parametrize("name, inp", _TODO_READS)
def test_todo_read_no_todo(app, name, inp):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, name, inp, uid)
        assert r["status"] == "error"
        assert r["error"] == "The todo list is empty or unavailable."
        assert r["kind"] == "todo"


@pytest.mark.parametrize("name, inp", _TODO_READS)
def test_todo_read_ai_blocked(app, name, inp):
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "private tasks", ai_usage="none")
        r = _run_tool(app, name, inp, uid)
        assert r["status"] == "error"
        assert "todo_id" not in r


@pytest.mark.parametrize("entry", [
    {"name": "read_artifact", "kind": "todo"},
    # A result an older thread's read_todo call left in tool_calls_meta.
    {"name": "read_todo"},
])
def test_scan_statuses_delivers_todo_content(app, entry):
    """Cross-turn (voice/single-shot) todo delivery injects the content
    once, re-resolved from the row, then stops on the next scan."""
    with app.app_context():
        uid = User.query.first().id
        todo = _mk_todo(uid, "the actual tasks")
        node = _node_with_meta(uid, [
            {**entry, "status": "success", "todo_id": todo.id},
        ])
        notes, to_mark = _scan_proposal_statuses([node], uid)
        joined = "\n".join(notes)
        assert "the actual tasks" in joined
        assert "current todo list" in joined
        assert len(to_mark) == 1

        _mark_status_reported(to_mark)
        _db.session.commit()
        notes2, to_mark2 = _scan_proposal_statuses([node], uid)
        assert notes2 == []


# ── semantic_search retrieval tool (#155 → #196 loop) ────────────────────

def test_semantic_search_tool_returns_refs_and_reresolves(app, monkeypatch):
    """The tool stores only node ids + scores (no snippet content in meta);
    _retrieval_injection_text re-resolves the snippets from the nodes."""
    with app.app_context():
        uid = User.query.first().id
        n1 = Node(user_id=uid, node_type="llm", llm_model="m",
                  ai_usage="chat")
        n1.set_content("I keep thinking about leaving my job for a startup.")
        n2 = Node(user_id=uid, node_type="user", ai_usage="chat")
        n2.set_content("More reflections on a possible career change.")
        _db.session.add_all([n1, n2])
        _db.session.commit()
        n1_id, n2_id = n1.id, n2.id

        import backend.utils.api_keys as _ak
        import backend.utils.embeddings as _emb
        monkeypatch.setattr(_ak, "get_openai_chat_key", lambda cfg: "key")
        # The handler embeds the query once and shares the vector between
        # the node and external-reference corpora (#208).
        monkeypatch.setattr(
            _emb, "embed_texts", lambda texts, key, **kw: [[1.0, 0.0]])
        captured = {}

        def fake_retrieve(user_id, query, exclude, key, k=4,
                          min_score=0.35, **kw):
            captured.update(query=query, exclude=exclude)
            return [(n1_id, n1.created_at, "RAW_SNIPPET", 0.81),
                    (n2_id, n2.created_at, "RAW_SNIPPET", 0.62)]
        monkeypatch.setattr(_emb, "retrieve_relevant_snippets", fake_retrieve)

        r = _run_tool(app, "semantic_search",
                      {"query": "doubts about my career"}, uid)
        assert r["status"] == "success"
        assert r["query"] == "doubts about my career"
        assert [m["node_id"] for m in r["matches"]] == [n1_id, n2_id]
        assert r["matches"][0]["score"] == 0.81
        # The raw snippet text must NOT be persisted in tool meta.
        assert "RAW_SNIPPET" not in json.dumps(r)
        # Injection re-resolves the actual node content fresh.
        text = _retrieval_injection_text(r, uid)
        assert "leaving my job" in text
        assert "career change" in text


def test_semantic_search_tool_requires_query(app):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "semantic_search", {"query": "   "}, uid)
        assert r["status"] == "error"


def test_semantic_search_injection_skips_opted_out_node(app, monkeypatch):
    """A match whose node was opted out of AI access since the search is
    dropped at injection (privacy re-check)."""
    with app.app_context():
        uid = User.query.first().id
        node = Node(user_id=uid, node_type="user", ai_usage="none")
        node.set_content("private musings")
        _db.session.add(node)
        _db.session.commit()
        r = {"name": "semantic_search", "status": "success", "query": "x",
             "matches": [{"node_id": node.id, "score": 0.9}]}
        assert _retrieval_injection_text(r, uid) is None


# ── Feedback propose → confirm flow ──────────────────────────────────────

FEEDBACK_TEXT = (
    "### Feedback\nThe voice mode feels magical.\n### Feedback category\npraise"
)


def _mk_llm_node(uid, content, proposes=None):
    """An AI reply of *uid*'s; *proposes* names the propose_* entry the
    completion task writes on a proposal."""
    node = Node(user_id=uid, node_type="llm", llm_model="test-model")
    if proposes:
        node.tool_calls_meta = json.dumps(
            [{"name": proposes, "status": "success"}])
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


def test_detect_feedback_proposal():
    assert _detect_feedback_proposal("### Feedback\nlove it") is True
    assert _detect_feedback_proposal("no headings here") is False
    # Exact match only — incidental prose headings don't trigger.
    assert _detect_feedback_proposal("### Feedback I've heard\nblah") is False


def test_auto_create_drafts_creates_feedback_draft(app):
    with app.app_context():
        uid = User.query.first().id
        node = _mk_llm_node(uid, FEEDBACK_TEXT)
        results = _auto_create_drafts(FEEDBACK_TEXT, node, [node], uid)
        names = {r["name"]: r for r in results}
        assert "propose_feedback" in names
        assert names["propose_feedback"]["apply_status"] == "pending_approval"
        draft = Draft.query.filter_by(
            parent_id=node.id, label="feedback_pending").first()
        assert draft is not None


def test_apply_feedback_tool_submits(app):
    with app.app_context():
        uid = User.query.first().id
        origin = _mk_llm_node(uid, FEEDBACK_TEXT,
                              proposes="propose_feedback")
        draft = Draft(user_id=uid, parent_id=origin.id,
                      label="feedback_pending")
        draft.set_content("")
        _db.session.add(draft)
        _db.session.commit()

        results = _execute_tool_calls(
            [{"name": "apply_feedback", "input": {}}], origin, [origin], uid)
        r = results[0]
        assert r["status"] == "success"
        row = UserFeedback.query.get(r["feedback_id"])
        assert row.get_content() == "The voice mode feels magical."
        assert row.category == "praise"
        assert row.status == "new"
        # Draft consumed; origin meta marked completed.
        assert Draft.query.filter_by(id=draft.id).first() is None


# apply_todo_changes: the merge sends the todo list to a model, so it does
# not start where AI may not read the list (#396 review). The proposal stays
# pending and the model gets the message to pass on.

def _pending_todo_proposal(uid):
    proposal = Node(user_id=uid, node_type="llm", llm_model="test-model",
                    ai_usage="chat", tool_calls_meta=json.dumps(
                        [{"name": "propose_todo", "status": "success"}]))
    proposal.set_content("### New Tasks\n- buy milk")
    _db.session.add(proposal)
    _db.session.flush()
    draft = Draft(user_id=uid, parent_id=proposal.id, label="todo_pending")
    draft.set_content("")
    _db.session.add(draft)
    _db.session.commit()
    return proposal, draft


def _stub_merge_start(monkeypatch):
    import backend.routes.todo as todo_routes
    started = []
    monkeypatch.setattr(todo_routes, "_start_todo_merge",
                        lambda *a, **k: started.append(a) or "task-1")
    return todo_routes, started


def test_apply_todo_changes_refused_for_a_none_todo_list(app, monkeypatch):
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "- SECRET TASK", ai_usage="none")
        proposal, draft = _pending_todo_proposal(uid)
        todo_routes, started = _stub_merge_start(monkeypatch)

        r = _execute_tool_calls(
            [{"name": "apply_todo_changes", "input": {}}], proposal,
            [proposal], uid)[0]

        assert r["status"] == "error"
        assert r["error"] == todo_routes.TODO_MERGE_REFUSED_MESSAGE
        assert "SECRET" not in r["error"]
        assert started == []
        assert Draft.query.get(draft.id) is not None


def test_apply_todo_changes_starts_the_merge_for_a_chat_todo_list(
        app, monkeypatch):
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "- a task", ai_usage="chat")
        proposal, _ = _pending_todo_proposal(uid)
        _, started = _stub_merge_start(monkeypatch)

        r = _execute_tool_calls(
            [{"name": "apply_todo_changes", "input": {}}], proposal,
            [proposal], uid)[0]

        assert r["status"] == "success"
        assert r["apply_task_id"] == "task-1"
        assert len(started) == 1


def test_apply_todo_changes_when_another_request_started_the_merge(
        app, monkeypatch):
    """Two confirmations of one proposal start one merge (#434): the
    second start finds its draft already claimed."""
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "- a task", ai_usage="chat")
        proposal, _ = _pending_todo_proposal(uid)
        import backend.routes.todo as todo_routes
        monkeypatch.setattr(todo_routes, "_start_todo_merge",
                            lambda *a, **k: None)

        r = _execute_tool_calls(
            [{"name": "apply_todo_changes", "input": {}}], proposal,
            [proposal], uid)[0]

        assert r["status"] == "error"
        assert r["error"] == todo_routes.TODO_MERGE_RUNNING_MESSAGE
        assert "apply_task_id" not in r


def test_apply_feedback_without_pending_draft_errors(app):
    with app.app_context():
        uid = User.query.first().id
        origin = _mk_llm_node(uid, FEEDBACK_TEXT)
        results = _execute_tool_calls(
            [{"name": "apply_feedback", "input": {}}], origin, [origin], uid)
        assert results[0]["status"] == "error"
        assert UserFeedback.query.count() == 0


def test_feedback_submit_route(app, client):
    with app.app_context():
        uid = User.query.first().id
        origin = _mk_llm_node(uid, FEEDBACK_TEXT,
                              proposes="propose_feedback")
        draft = Draft(user_id=uid, parent_id=origin.id,
                      label="feedback_pending")
        draft.set_content("")
        _db.session.add(draft)
        _db.session.commit()
        origin_id = origin.id

    resp = client.post("/api/feedback/submit",
                       json={"llm_node_id": origin_id})
    assert resp.status_code == 200
    with app.app_context():
        row = UserFeedback.query.first()
        assert row.get_content() == "The voice mode feels magical."
        assert row.category == "praise"


def test_feedback_submit_route_no_pending(app, client):
    with app.app_context():
        uid = User.query.first().id
        origin = _mk_llm_node(uid, FEEDBACK_TEXT)
        origin_id = origin.id
    resp = client.post("/api/feedback/submit",
                       json={"llm_node_id": origin_id})
    assert resp.status_code == 404


def test_composing_reply_under_proposal_does_not_clobber_draft(app, client):
    """Regression: confirming a proposal via TEXT must work. Composing a reply
    under the proposal node saves/deletes a composing draft sharing the same
    parent_id; that must not hijack or delete the feedback_pending proposal
    draft (which broke 'yes, send it' text confirmation — the button worked
    only because it never composes a reply)."""
    with app.app_context():
        uid = User.query.first().id
        proposal = _mk_llm_node(uid, FEEDBACK_TEXT,
                                proposes="propose_feedback")
        fb = Draft(user_id=uid, parent_id=proposal.id,
                   label="feedback_pending")
        fb.set_content("")
        _db.session.add(fb)
        _db.session.commit()
        proposal_id, fb_id = proposal.id, fb.id

    # 1) Composing a reply saves an input draft — a NEW row, not the proposal.
    r = client.post("/api/drafts/",
                    json={"parent_id": proposal_id, "content": "yes, send it"})
    assert r.status_code == 200
    assert r.get_json()["id"] != fb_id
    with app.app_context():
        fb_after = Draft.query.get(fb_id)
        assert fb_after is not None and fb_after.label == "feedback_pending"
        assert fb_after.get_content() == ""  # not overwritten by the reply

    # 2) Sending the reply deletes the input draft, not the proposal draft.
    d = client.delete(f"/api/drafts/?parent_id={proposal_id}")
    assert d.status_code == 200
    with app.app_context():
        assert Draft.query.get(fb_id) is not None

    # 3) apply_feedback (the text-confirm path) now finds the draft + submits.
    with app.app_context():
        uid = User.query.first().id
        proposal = Node.query.get(proposal_id)
        results = _execute_tool_calls(
            [{"name": "apply_feedback", "input": {}}],
            proposal, [proposal], uid)
        assert results[0]["status"] == "success"
        assert UserFeedback.query.count() == 1


# ── tool_calls_meta content redaction (privacy) ──────────────────────────

def test_redact_tool_input_strips_content():
    redacted = _redact_tool_input(
        {"kind": "memory", "updated_content": "secret notes",
         "content": "private", "title": "T"})
    assert redacted["updated_content"] == "[redacted]"
    assert redacted["content"] == "[redacted]"
    # Structural fields survive.
    assert redacted["kind"] == "memory"
    assert redacted["title"] == "T"


def test_update_artifact_does_not_persist_content_in_meta(app):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "update_artifact",
                      {"kind": "memory", "updated_content": "secret fact"},
                      uid)
        assert r["status"] == "success"
        # The plaintext-bound meta input must not carry the content.
        assert r["input"]["updated_content"] == "[redacted]"
        # But the encrypted row has the real content.
        assert UserArtifact.latest_for(
            uid, "memory").get_content() == "secret fact"


# ── Status notes ─────────────────────────────────────────────────────────

def _node_with_meta(uid, meta):
    node = Node(user_id=uid, node_type="llm")
    node.set_content("resp")
    node.tool_calls_meta = json.dumps(meta)
    _db.session.add(node)
    _db.session.commit()
    return node


def test_scan_statuses_reports_artifact_tools_once(app):
    with app.app_context():
        uid = User.query.first().id
        artifact = _mk_artifact(uid, "reading-list", "the actual books")
        node = _node_with_meta(uid, [
            {"name": "update_artifact", "status": "success",
             "kind": "memory", "created": False},
            {"name": "read_artifact", "status": "success",
             "kind": "reading-list", "artifact_id": artifact.id},
            {"name": "propose_feedback", "status": "success",
             "apply_status": "completed"},
        ])
        notes, to_mark = _scan_proposal_statuses([node], uid)
        joined = "\n".join(notes)
        assert "Artifact 'memory' was updated." in joined
        assert "the actual books" in joined  # read_artifact content delivery
        assert "feedback-proposal" in joined  # applied-successfully note
        assert len(to_mark) == 3

        _mark_status_reported(to_mark)
        _db.session.commit()
        notes2, to_mark2 = _scan_proposal_statuses([node], uid)
        assert notes2 == []
        assert to_mark2 == []


def test_scan_statuses_reports_artifact_failure(app):
    """A failed update_artifact that never got a same-turn result round
    (single-shot / budget-exhausted) must be reported, not swallowed —
    silence reads as success to the model."""
    with app.app_context():
        uid = User.query.first().id
        node = _node_with_meta(uid, [
            {"name": "update_artifact", "status": "error",
             "kind": "memory", "error": "Anchor text not found"},
        ])
        notes, to_mark = _scan_proposal_statuses([node], uid)
        assert notes == ["[update_artifact failed — Anchor text not found]"]
        assert len(to_mark) == 1

        _mark_status_reported(to_mark)
        _db.session.commit()
        notes2, _ = _scan_proposal_statuses([node], uid)
        assert notes2 == []


# ── A thread two people reply in ─────────────────────────────────────────

def _reply_for(owner, meta):
    """An LLM reply made for *owner*, as the task writes one: authored by
    the model's account, the human owner on human_owner_id."""
    llm = User.query.filter_by(username="model-account").first()
    if llm is None:
        llm = User(username="model-account")
        _db.session.add(llm)
        _db.session.commit()
    node = Node(user_id=llm.id, human_owner_id=owner.id, node_type="llm",
                llm_model="test-model")
    node.set_content("resp")
    node.tool_calls_meta = json.dumps(meta)
    _db.session.add(node)
    _db.session.commit()
    return node


def _second_user():
    bob = User(username="bob")
    _db.session.add(bob)
    _db.session.commit()
    return bob


def _apply_status(node):
    return json.loads(Node.query.get(node.id).tool_calls_meta)[0][
        "apply_status"]


def test_new_proposal_supersedes_only_the_replying_users_own(app):
    """A new todo proposal for bob replaces bob's pending one; alice's
    pending proposal in the same thread keeps its status."""
    with app.app_context():
        alice, bob = User.query.first(), _second_user()
        pending = [{"name": "propose_todo", "status": "success",
                    "apply_status": "pending_approval"}]
        alices = _reply_for(alice, pending)
        bobs_earlier = _reply_for(bob, pending)
        bobs_new = _reply_for(bob, [])

        results = _auto_create_drafts(
            "### New Tasks\n- call the bank", bobs_new,
            [alices, bobs_earlier, bobs_new], bob.id)
        _db.session.commit()
        _db.session.expire_all()

        assert [r["name"] for r in results] == ["propose_todo"]
        assert _apply_status(bobs_earlier) == "superseded"
        assert _apply_status(alices) == "pending_approval"


def test_scan_statuses_reads_only_the_replying_users_replies(app):
    """Bob's reply under alice's carries forward only bob's own pending
    results. Alice's retrieval waiting for her next turn stays hers and
    is not marked reported, so her next turn still gets it."""
    with app.app_context():
        alice, bob = User.query.first(), _second_user()
        todo = _mk_todo(alice.id, "alice's own tasks")
        alices = _reply_for(alice, [
            {"name": "read_todo", "status": "success", "todo_id": todo.id},
        ])
        bobs = _reply_for(bob, [
            {"name": "update_artifact", "status": "success",
             "kind": "memory", "created": False},
        ])

        notes, to_mark = _scan_proposal_statuses([alices, bobs], bob.id)
        assert notes == ["[Artifact 'memory' was updated.]"]
        assert [(n.id, name) for n, name in to_mark] == [
            (bobs.id, "update_artifact")]

        _mark_status_reported(to_mark)
        _db.session.commit()
        notes, _ = _scan_proposal_statuses([alices, bobs], alice.id)
        assert any("alice's own tasks" in n for n in notes)


# ── Pinning ──────────────────────────────────────────────────────────────

def test_attach_pins_artifacts_and_node_resolves_them(app):
    from backend.utils.context_artifacts import attach_context_artifacts
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "memory", "pinned-memory-v1")
        node = Node(user_id=uid, node_type="system")
        node.set_content("{user_memory}")
        _db.session.add(node)
        _db.session.flush()

        attach_context_artifacts(node.id, uid)
        _db.session.commit()

        pinned = node.get_user_artifacts()
        assert set(pinned) == {"memory"}
        assert pinned["memory"].get_content() == "pinned-memory-v1"

        # New version after pinning must not change the pinned snapshot
        _mk_artifact(uid, "memory", "newer")
        assert node.get_user_artifacts()["memory"].get_content() == \
            "pinned-memory-v1"


def test_attach_pins_multiple_artifact_kinds(app):
    # Regression: attach_context_artifacts pins one user_artifact row per
    # kind. A (node_id, artifact_type) unique constraint 500'd this whenever
    # a user had 2+ kinds; the key must include artifact_id.
    from backend.utils.context_artifacts import attach_context_artifacts
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "memory", "m")
        _mk_artifact(uid, "scratchpad", "s")
        _mk_artifact(uid, "reading-list", "books", title="Reading List")
        node = Node(user_id=uid, node_type="system")
        node.set_content("{user_artifacts_index}")
        _db.session.add(node)
        _db.session.flush()

        attach_context_artifacts(node.id, uid)
        _db.session.commit()  # must not raise IntegrityError

        assert set(node.get_user_artifacts()) == {
            "memory", "scratchpad", "reading-list"}


def test_inline_kinds_surface_in_node_display(app):
    # Regression (#202): every INLINE_KIND has a {user_<kind>} placeholder in
    # the agentic prompt, so each must surface in the node's context_artifacts
    # for the UI to render it. The display path used to special-case
    # ai_preferences only, leaving {user_intentions} (and memory/scratchpad)
    # pinned + sent to the LLM but shown unrendered in the system-prompt UI.
    from backend.utils.context_artifacts import attach_context_artifacts
    from backend.routes.nodes import _context_artifact_fields
    with app.app_context():
        uid = User.query.first().id
        for kind in UserArtifact.INLINE_KINDS:
            _mk_artifact(uid, kind, f"{kind}-body")
        node = Node(user_id=uid, node_type="system")
        node.set_content(
            "".join("{user_%s}" % k for k in UserArtifact.INLINE_KINDS))
        _db.session.add(node)
        _db.session.flush()
        attach_context_artifacts(node.id, uid)
        _db.session.commit()

        fields = _context_artifact_fields(node, uid)
        for kind in UserArtifact.INLINE_KINDS:
            assert kind in fields, f"{kind} missing from display fields"
            assert fields[kind]["content"] == f"{kind}-body"


def test_share_guidance_display_mirrors_llm_substitution(app):
    # The system-prompt view shows the exact {share_guidance} substitution
    # the model received (#226 follow-up): the proposing-shares text when
    # the owner has sharing enabled, "" otherwise — never the bare marker.
    from backend.models import UserPrompt
    from backend.routes.nodes import _context_artifact_fields
    from backend.utils.share_guidance import (
        INTRODUCTIONS_GUIDANCE_TEXT, SHARE_GUIDANCE_TEXT,
    )
    with app.app_context():
        user = User.query.first()
        prompt = UserPrompt(
            user_id=user.id, prompt_key="textmode", title="Text Mode",
            generated_by="default",
        )
        prompt.set_content("intro\n\n{share_guidance}\n\n## Proposal lifecycle")
        _db.session.add(prompt)
        _db.session.flush()
        node = Node(user_id=user.id, human_owner_id=user.id, node_type="user")
        _db.session.add(node)
        _db.session.flush()
        _db.session.add(NodeContextArtifact(
            node_id=node.id, artifact_type="prompt", artifact_id=prompt.id))
        _db.session.commit()

        app.config["SHARE_V1"] = True
        user.public_sharing_enabled = False
        fields = _context_artifact_fields(node, user.id)
        assert fields["share_guidance"]["content"] == ""

        user.public_sharing_enabled = True
        fields = _context_artifact_fields(node, user.id)
        assert fields["share_guidance"]["content"] == SHARE_GUIDANCE_TEXT

        # An account that has Introductions reads what Loore knows of it.
        app.config.update(INTRODUCTIONS_V1=True,
                          INTRODUCTIONS_USER_IDS={user.id})
        fields = _context_artifact_fields(node, user.id)
        assert fields["share_guidance"]["content"] == (
            SHARE_GUIDANCE_TEXT + "\n\n" + INTRODUCTIONS_GUIDANCE_TEXT)
        app.config["INTRODUCTIONS_V1"] = False

        # Killswitch off → same as user-disabled
        app.config["SHARE_V1"] = False
        fields = _context_artifact_fields(node, user.id)
        assert fields["share_guidance"]["content"] == ""


def test_artifacts_context_resolution_pinned_vs_latest(app):
    with app.app_context():
        uid = User.query.first().id
        v1 = _mk_artifact(uid, "memory", "mem-v1")
        _mk_artifact(uid, "scratchpad", "pad-v1")
        _mk_artifact(uid, "reading-list", "books", title="Reading List")

        node = Node(user_id=uid, node_type="system")
        node.set_content("{user_memory}")
        _db.session.add(node)
        _db.session.flush()
        _db.session.add(NodeContextArtifact(
            node_id=node.id, artifact_type="user_artifact",
            artifact_id=v1.id))
        _db.session.commit()

        # Pinned: only memory v1 (the node binding wins)
        # Each inline copy starts with its version (#604).
        memory, scratchpad, intentions, index = get_user_artifacts_context(
            uid, pinned_node=node)
        assert memory == (
            "[memory · v1, as of the start of this conversation]\nmem-v1")
        assert scratchpad == ""
        assert intentions == ""

        # Fallback (no pinned node): latest of everything
        memory, scratchpad, intentions, index = get_user_artifacts_context(uid)
        assert memory.endswith("]\nmem-v1")
        assert scratchpad == (
            "[scratchpad · v1, as of the start of this conversation]\n"
            "pad-v1")
        assert "reading-list" in index


def test_index_includes_description(app):
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "reading-list", "books", title="Reading List",
                     description="Books to read")
        _, _, _, index = get_user_artifacts_context(uid)
        assert "reading-list" in index
        assert "Books to read" in index


# ── Todo in the index (#158 Slice 3) ──────────────────────────────────────

def test_index_includes_todo_with_content(app):
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "task one\ntask two")
        _, _, _, index = get_user_artifacts_context(uid)
        first = index.split("\n")[0]
        assert first.startswith("- todo — the user's running task list (~")
        # One read verb for the whole index (#218): no tool named per line.
        assert "read_todo" not in index
        # No raw todo content leaks into the index line.
        assert "task one" not in index
        # A non-empty todo reports a token estimate, not "(empty)".
        assert first.endswith("tokens)")


def test_index_lists_empty_todo(app):
    """A user with no todo row still sees the surface listed as empty."""
    with app.app_context():
        uid = User.query.first().id
        _, _, _, index = get_user_artifacts_context(uid)
        assert "todo" in index
        assert "(empty)" in index


def test_index_omits_ai_blocked_todo(app):
    """A todo the user opted out of AI access is not listed at all."""
    with app.app_context():
        uid = User.query.first().id
        _mk_todo(uid, "private tasks", ai_usage="none")
        _, _, _, index = get_user_artifacts_context(uid)
        assert "- todo —" not in index
        assert "running task list" not in index


# ── AI preferences folded into the artifact model (#158 Slice 5) ───────────

def test_index_excludes_ai_preferences(app):
    """ai_preferences is always-inline (its own {user_ai_preferences} tag), so
    it must NOT appear in the artifacts index — even with content."""
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "ai_preferences", "be concise",
                     title="AI Interaction Preferences")
        _, _, _, index = get_user_artifacts_context(uid)
        assert "ai_preferences" not in index


def test_ai_preferences_content_reads_artifact_only(app):
    """get_user_ai_preferences_content reads the folded UserArtifact only
    (the legacy UserAIPreferences table was dropped in #219)."""
    with app.app_context():
        uid = User.query.first().id
        assert get_user_ai_preferences_content(uid) is None
        # The UserArtifact is the source of truth.
        _mk_artifact(uid, "ai_preferences", "folded prefs",
                     title="AI Interaction Preferences")
        assert get_user_ai_preferences_content(uid) == (
            "[ai_preferences · v1, as of the start of this conversation]\n"
            "folded prefs")


def test_intentions_ambient_not_in_index(app):
    """Intentions (#150) resolve via their own placeholder and stay out
    of the read_artifact index, like memory/scratchpad."""
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "intentions",
                     "## Write daily\n*held since 2026-06-10 — active*")
        memory, scratchpad, intentions, index = \
            get_user_artifacts_context(uid)
        assert "Write daily" in intentions
        assert "intentions" not in index


def test_update_artifact_tool_handles_intentions(app):
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "update_artifact", {
            "kind": "intentions",
            "updated_content": "## Morning pages\n*held since "
                               "2026-06-10 — active*\nWrite 3 pages.",
        }, uid)
        assert r["status"] == "success"
        latest = UserArtifact.latest_for(uid, "intentions")
        assert latest.title == "Intentions"
        assert "Morning pages" in latest.get_content()


# ── Revert route ─────────────────────────────────────────────────────────

def test_revert_creates_new_version_from_old(app, client):
    with app.app_context():
        uid = User.query.first().id
        old = _mk_artifact(uid, "memory", "v1 facts")
        _mk_artifact(uid, "memory", "v2 facts")
        old_id = old.id

    res = client.post(f"/api/artifacts/memory/revert/{old_id}")
    assert res.status_code == 200
    data = res.get_json()["artifact"]
    assert data["content"] == "v1 facts"
    assert data["generated_by"] == "revert"
    assert data["version_number"] == 3

    with app.app_context():
        uid = User.query.first().id
        latest = UserArtifact.latest_for(uid, "memory")
        assert latest.get_content() == "v1 facts"
        assert latest.generated_by == "revert"
        # Three versions total — revert appends, never rewrites history.
        assert UserArtifact.query.filter_by(
            user_id=uid, kind="memory").count() == 3


def test_revert_rejects_current_version(app, client):
    with app.app_context():
        uid = User.query.first().id
        _mk_artifact(uid, "memory", "v1")
        current = _mk_artifact(uid, "memory", "v2")
        current_id = current.id
    assert client.post(
        f"/api/artifacts/memory/revert/{current_id}").status_code == 400


def test_revert_enforces_ownership_and_kind(app, client):
    with app.app_context():
        other = User(username="other2")
        _db.session.add(other)
        _db.session.commit()
        foreign = _mk_artifact(other.id, "memory", "secret")
        foreign_id = foreign.id
        uid = User.query.first().id
        mine = _mk_artifact(uid, "scratchpad", "notes v1")
        _mk_artifact(uid, "scratchpad", "notes v2")
        mine_id = mine.id
    assert client.post(
        f"/api/artifacts/memory/revert/{foreign_id}").status_code == 403
    # Right row, wrong kind in the URL.
    assert client.post(
        f"/api/artifacts/memory/revert/{mine_id}").status_code == 400


# ── ai_usage follows the owner's default (#326) ─────────────────────────

@pytest.mark.parametrize("default", ["train", "chat", "none"])
def test_put_stamps_the_owners_default(app, client, default):
    """Every artifact writer stamps the owner's default_ai_usage, like
    the todo list and the profile — no longer a hardcoded 'chat'."""
    user = User.query.first()
    user.default_ai_usage = default
    _db.session.commit()
    r = client.put("/api/artifacts/memory", json={"content": "a fact"})
    assert r.status_code == 200
    assert r.get_json()["artifact"]["ai_usage"] == default
    assert UserArtifact.latest_for(user.id, "memory").ai_usage == default
    # A kind with no row yet shows what a first write would be stamped.
    listed = {a["kind"]: a for a in
              client.get("/api/artifacts/").get_json()["artifacts"]}
    assert listed["scratchpad"]["ai_usage"] == default


@pytest.mark.parametrize("default, thread, expected", [
    ("train", "train", "train"),
    ("train", "chat", "chat"),    # a Chat thread's content stays chat
    ("chat", "train", "chat"),
    ("chat", "chat", "chat"),
    # A 'none' default in a thread set to Chat: the memory must stay
    # readable next turn, so not 'none'.
    ("none", "chat", "chat"),
])
def test_update_artifact_tool_stamps_train_only_in_a_train_thread_of_a_train_owner(
        app, default, thread, expected):
    """The model writes the artifact from this conversation: 'train' only
    when the owner's default and the thread's own setting both are (#326
    review)."""
    with app.app_context():
        user = User.query.first()
        user.default_ai_usage = default
        node = Node(user_id=user.id, node_type="user", ai_usage=thread)
        node.set_content("tell me something")
        _db.session.add(node)
        _db.session.commit()
        llm_node = MagicMock()
        llm_node.llm_model = "test-model"
        r = _execute_tool_calls(
            [{"name": "update_artifact",
              "input": {"kind": "memory", "updated_content": "fact"}}],
            llm_node, [node], user.id)[0]
        assert r["status"] == "success"
        assert UserArtifact.latest_for(user.id, "memory").ai_usage == expected


def test_switching_the_account_to_train_changes_no_existing_artifact(
        app, client):
    """Decision 3 (Peter, 2026-10-01): a switch to Train restamps nothing
    (the Account handler only sets default_ai_usage). A version written
    afterwards takes the new setting; a revert copies the version it
    reproduces."""
    user = User.query.first()
    user.default_ai_usage = "chat"
    _db.session.commit()
    assert client.put("/api/artifacts/memory",
                      json={"content": "old"}).status_code == 200
    old = UserArtifact.latest_for(user.id, "memory")
    old_id = old.id
    assert old.ai_usage == "chat"

    user.default_ai_usage = "train"             # PUT /api/dashboard/user
    _db.session.commit()
    assert UserArtifact.query.get(old_id).ai_usage == "chat"

    assert client.put("/api/artifacts/memory",
                      json={"content": "new"}).status_code == 200
    new = UserArtifact.latest_for(user.id, "memory")
    assert new.id != old_id and new.ai_usage == "train"
    assert UserArtifact.query.get(old_id).ai_usage == "chat"

    assert client.post(
        f"/api/artifacts/memory/revert/{old_id}").status_code in (200, 201)
    assert UserArtifact.latest_for(user.id, "memory").ai_usage == "chat"


def test_tool_failure_stores_a_fixed_text_not_the_exception(app, monkeypatch):
    """The result lands in tool_calls_meta (shown under "Actions taken")
    and goes back to the model: no exception text in it."""
    from backend.utils.error_privacy import TOOL_FAILED_TEXT

    def boom(*a, **k):
        raise RuntimeError("Error code: 429 - typed-by-the-user")
    monkeypatch.setattr(UserArtifact, "latest_for", boom)
    with app.app_context():
        uid = User.query.first().id
        r = _run_tool(app, "update_artifact",
                      {"kind": "memory", "updated_content": "x"}, uid)
    assert r["status"] == "error"
    assert r["error"] == TOOL_FAILED_TEXT


# ── "Show changes" on an artifact write (#604) ──────────────────────────

def _changes(client, version_id, **query):
    qs = "&".join(f"{k}={v}" for k, v in query.items())
    return client.get(f"/api/artifacts/versions/{version_id}/changes"
                      + (f"?{qs}" if qs else ""))


def test_changes_diff_the_write_against_its_stored_previous(app, client):
    uid = User.query.first().id
    v1 = _mk_artifact(uid, "memory", "## Facts\n- has a dog\n- in Prague")
    v2 = _mk_artifact(uid, "memory", "## Facts\n- has two dogs\n- in Prague")

    r = _changes(client, v2.id, **{"from": v1.id})
    assert r.status_code == 200
    data = r.get_json()
    assert (data["kind"], data["title"]) == ("memory", "Memory")
    assert (data["version_number"], data["previous_version_number"]) == (2, 1)
    assert data["lines"] == [
        {"type": "same", "text": "## Facts"},
        {"type": "del", "text": "- has a dog"},
        {"type": "add", "text": "- has two dogs"},
        {"type": "same", "text": "- in Prague"},
    ]
    # Without ?from: the version just before it.
    assert _changes(client, v2.id).get_json() == data


def test_changes_of_a_creation_are_its_whole_text(app, client):
    uid = User.query.first().id
    v1 = _mk_artifact(uid, "reading-list", "1. Dune\n2. Solaris")
    data = _changes(client, v1.id).get_json()
    assert (data["version_number"], data["previous_version_number"]) == (
        1, None)
    assert data["lines"] == [{"type": "add", "text": "1. Dune"},
                             {"type": "add", "text": "2. Solaris"}]


def test_changes_are_the_owners_only_with_no_admin_path(app, client):
    me = User.query.first()
    me.is_admin = True
    other = User(username="other")
    _db.session.add(other)
    _db.session.commit()
    theirs_v1 = _mk_artifact(other.id, "memory", "THEIR OLD TEXT")
    theirs_v2 = _mk_artifact(other.id, "memory", "THEIR NEW TEXT")
    mine = _mk_artifact(me.id, "memory", "my text")
    my_list = _mk_artifact(me.id, "reading-list", "1. Dune")

    for r in (_changes(client, theirs_v2.id),
              _changes(client, theirs_v2.id, **{"from": theirs_v1.id}),
              _changes(client, mine.id, **{"from": theirs_v1.id}),
              _changes(client, mine.id, **{"from": my_list.id}),
              _changes(client, mine.id, **{"from": mine.id}),
              _changes(client, 999999)):
        assert r.status_code == 404
        assert b"THEIR" not in r.data


def test_changes_of_a_deleted_artifact_are_not_served(app, client):
    """#603: a deleted artifact's versions are not diffed, from either
    side; a new one of that kind starts at v1 with nothing before it."""
    from backend.utils.artifact_deletion import soft_delete_artifact
    uid = User.query.first().id
    v1 = _mk_artifact(uid, "plans", "OLD PLAN")
    v2 = _mk_artifact(uid, "plans", "NEWER PLAN")
    soft_delete_artifact(uid, "plans")
    _db.session.commit()
    again = _mk_artifact(uid, "plans", "a new list")

    for r in (_changes(client, v2.id), _changes(client, v2.id, **{"from": v1.id}),
              _changes(client, again.id, **{"from": v2.id})):
        assert r.status_code == 404
        assert b"PLAN" not in r.data
    data = _changes(client, again.id).get_json()
    assert (data["version_number"], data["previous_version_number"]) == (1, None)
    assert data["lines"] == [{"type": "add", "text": "a new list"}]
