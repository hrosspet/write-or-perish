"""The first cohort (experiment, COHORT_V1): the invitation page, the
invited person's steps, the founder's routes, and the rules they keep.

peter is an admin and the cohort's founder. mara's account is made by
her invitation (the admin whitelist's function, with the X lookup
stubbed); ben and chidi have X accounts already; eve has no X login.
Through the real routes: nobody but the author reads the interview or a
report that was not sent, "Send" is the Circles share and its take-back
closes it again, the circles Loore keeps, the free period, and what the
two drafts read. In-memory SQLite, ENCRYPTION_DISABLED, the reply task
and the model call stubbed: no model is ever called.
"""
import json
import os
import sys
from datetime import date, datetime, timedelta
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

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login          # noqa: E402
from backend.extensions import db as _db         # noqa: E402
from backend.models import (                     # noqa: E402
    APICostLog, Circle, CircleMember, Cohort, CohortInvitation, Node,
    NodeCircle, User, UserNotification,
)
import backend.models as _real_backend_models    # noqa: E402
import backend.utils.privacy  # noqa: E402,F401
from backend.utils import cohort as ch  # noqa: E402

# The draft task module, without booting the app through
# backend.celery_app (the test_updates pattern).
_saved_glue = sys.modules.get("backend.celery_app")
sys.modules["backend.celery_app"] = MagicMock()
sys.modules.pop("backend.tasks.cohort_report", None)
import backend.tasks.cohort_report as cohort_tasks  # noqa: E402
if _saved_glue is None:
    sys.modules.pop("backend.celery_app", None)
else:
    sys.modules["backend.celery_app"] = _saved_glue

INTERVIEW_WORDS = "MARA-INTERVIEW-WORDS"
NONE_WORDS = "MARA-NONE-WORDS"
ELSEWHERE_WORDS = "MARA-OTHER-THREAD"
LETTER = "Dear Mara, I read your thread on {user_profile} and on tools."
ABOUT = "Eight people who differ, and one call a week."
X_IDS = {"mara": "900", "ben": "901", "chidi": "902", "dana": "903"}
# Round 3: the letter's private part, the reflection's question, a draft
# with words to black out.
PRIVATE_WORDS = "MARA-PRIVATE-PART"
PRIVATE_LETTER = f"You keep coming back to boats. {PRIVATE_WORDS}."
QUESTION_WORDS = "MARA-QUESTION"
QUESTION = f"What would you build if nobody watched? {QUESTION_WORDS}"
SECRET = "MARA-SECRET-WORD"
REFLECTION_WORDS = "MARA-REFLECTION-WORDS"
OTHER = "OTHER-WORD-HOPE"
REDACTION_DRAFT = (
    "# My report for Peter\n\n## How it is landing on me\n\n"
    f"I sleep less since {SECRET} came up at work.\n\n"
    f"## What I hope and what I fear\n\nI hope for {OTHER}.\n")


def _make_app():
    from flask_login import LoginManager

    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["SHARE_V1"] = True
    app.config["FRONTEND_BUILD_DIR"] = None
    app.config["PUBLIC_BASE_URL"] = "https://loore.org"
    app.config["DEFAULT_LLM_MODEL"] = "gpt-5"
    app.config["FRONTEND_URL"] = "https://app.example"
    app.config["TWITTER_API_KEY"] = "fake"
    app.config["TWITTER_API_SECRET"] = "fake"
    app.config["SUPPORTED_MODELS"] = {
        "gpt-5": {"provider": "openai", "api_model": "gpt-5"},
        "claude-x": {"provider": "anthropic", "api_model": "claude-x"},
    }
    _db.init_app(app)
    login_manager = LoginManager(app)

    @app.before_request
    def _fresh_login():
        from flask import g
        g.pop("_login_user", None)

    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # The subscription gate, as the app installs it (#438).
    from backend.utils.subscriptions import block_accounts_without_subscription
    app.before_request(block_accounts_without_subscription)

    from backend.oauth import init_twitter_blueprint
    from backend.routes.admin import admin_bp
    from backend.routes.auth import auth_bp
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    init_twitter_blueprint(app)
    from backend.routes.circles import circles_bp
    from backend.routes.cohort import (
        cohort_admin_bp, cohort_bp, invitation_bp)
    from backend.routes.dashboard import dashboard_bp
    from backend.routes.nodes import nodes_bp
    from backend.routes.prompts import prompts_bp
    from backend.routes.search import search_bp
    from backend.routes.textmode import textmode_bp
    from backend.routes.updates import updates_bp
    from backend.routes.account_deletion import account_deletion_bp
    app.register_blueprint(account_deletion_bp, url_prefix="/api/account")
    app.register_blueprint(circles_bp, url_prefix="/api/circles")
    app.register_blueprint(invitation_bp, url_prefix="/api/invitation")
    app.register_blueprint(cohort_bp, url_prefix="/api/cohort")
    app.register_blueprint(cohort_admin_bp, url_prefix="/api/admin/cohorts")
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(prompts_bp, url_prefix="/api/prompts")
    app.register_blueprint(search_bp, url_prefix="/api")
    app.register_blueprint(textmode_bp, url_prefix="/api/textmode")
    app.register_blueprint(updates_bp, url_prefix="/api/updates")
    return app


@pytest.fixture
def app():
    _affected = lambda k: (  # noqa: E731
        k == "flask_login"
        or k.startswith("backend.routes")
        or k == "backend.models"
        or k == "backend.tasks.llm_completion"
        or k == "backend.tasks.cohort_report"
    )
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}

    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    sys.modules["backend.tasks.llm_completion"] = _mock_llm_task_module
    sys.modules["backend.tasks.cohort_report"] = cohort_tasks
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]

    app = _make_app()
    with app.app_context():
        _db.create_all()
        _db.session.add_all([
            User(username="peter", default_ai_usage="chat", approved=True,
                 is_admin=True, email="peter@example.com"),
            User(username="ben", twitter_id=X_IDS["ben"],
                 twitter_handle="ben", default_ai_usage="chat",
                 approved=True),
            User(username="chidi", twitter_id=X_IDS["chidi"],
                 twitter_handle="chidi", default_ai_usage="chat",
                 approved=True),
            User(username="eve", default_ai_usage="chat", approved=True,
                 email="eve@example.com"),
        ])
        _db.session.commit()
        app.config["CIRCLES_V1"] = False
        app.config["CIRCLES_USER_IDS"] = set()
        app.config["COHORT_V1"] = True
        # Invitations without a handle, as for trying it locally (W6 has
        # its own test with the setting off).
        app.config["COHORT_ALLOW_OPEN_INVITATIONS"] = True
        app.config["PAYMENTS_ENABLED"] = False
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        del sys.modules[k]
    sys.modules.update(saved)


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    """No Redis for the Circles name lookup; the X lookup answers from
    X_IDS; the draft tasks run inline; the model call is recorded."""
    from backend.utils import circles as cz
    from backend.utils import privacy
    from backend.utils import x_identity
    privacy._pointers_seen["at"] = 0.0
    monkeypatch.setattr(cz, "lookup_blocked", lambda uid: False)
    monkeypatch.setattr(cz, "record_lookup_miss", lambda uid, count=1: None)

    def resolve(handle, **kw):
        h = handle.lower()
        if h not in X_IDS:
            raise x_identity.XIdUnresolved("not-in-archive", "Not found.")
        return x_identity.ResolvedX(x_id=X_IDS[h], source="community-archive",
                                    username=handle, display_name=None)
    monkeypatch.setattr(x_identity, "resolve_x_id", resolve)

    calls = []

    def fake_call(model_id, system, text, max_tokens, user_id):
        calls.append({"model_id": model_id, "system": system, "text": text,
                      "max_tokens": max_tokens, "user_id": user_id})
        if "introduction" in system:
            return {"content": "I am Mara and I build boats.",
                    "input_tokens": 10, "output_tokens": 20}
        return {"content": "# My report for Peter\n\n## Where I am now\n\n"
                           "I said things.",
                "input_tokens": 100, "output_tokens": 50}
    monkeypatch.setattr(cohort_tasks, "_call", fake_call)
    from backend.utils import cost
    monkeypatch.setattr(cost, "llm_cost_log_fields",
                        lambda model_id, response, batch=None: {
                            "input_tokens": 1, "output_tokens": 1,
                            "cache_read_tokens": 0, "cache_write_tokens": 0,
                            "cost_microdollars": 5})

    class _Inline:
        def __init__(self, fn):
            self.fn = fn

        def delay(self, invitation_id, stamp=None):
            self.fn(invitation_id, stamp)
    monkeypatch.setattr(cohort_tasks, "draft_cohort_report",
                        _Inline(cohort_tasks.run_report_draft))
    monkeypatch.setattr(cohort_tasks, "draft_cohort_intro",
                        _Inline(cohort_tasks.run_intro_draft))
    return calls


# ── Helpers ─────────────────────────────────────────────────────────────

def _user(name):
    return User.query.filter_by(username=name).first()


def _client(app, name):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(_user(name).id)
        sess["_fresh"] = True
    return client


def _cohort(app, free_until=None):
    r = _client(app, "peter").post("/api/admin/cohorts", json={
        "name": "First Eight", "about": ABOUT, "founder_name": "Peter",
        "booking_url": "https://cal.example/peter",
        "call_url": "https://call.example/eight",
        "free_until": (free_until or date.today() + timedelta(days=42))
        .isoformat()})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["cohort"]["id"]


def _invite(app, cohort_id, handle="mara", letter=LETTER):
    body = {"letter": letter}
    if handle:
        body["x_handle"] = handle
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cohort_id}/invitations", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["link"].rsplit("/", 1)[1]


def _invite_r3(app, cohort_id, handle="mara", private=PRIVATE_LETTER,
               question=QUESTION):
    body = {"letter": LETTER, "x_handle": handle}
    if private is not None:
        body["letter_private"] = private
    if question is not None:
        body["first_question"] = question
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cohort_id}/invitations", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["link"].rsplit("/", 1)[1]


def _claim(app, who, code):
    return _client(app, who).post("/api/cohort/claim", json={"code": code})


def _inv(code):
    return CohortInvitation.query.filter_by(code=code).first()


def _start(app, who="mara", mode="text"):
    r = _client(app, who).post("/api/cohort/interview/start",
                               json={"mode": mode})
    assert r.status_code in (200, 202), r.get_json()
    return r.get_json()


def _answer(app, who, parent_id, text, ai_usage="chat"):
    r = _client(app, who).post("/api/nodes/", json={
        "content": text, "privacy_level": "private", "ai_usage": ai_usage,
        "parent_id": parent_id})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def _interviewed(app, cohort_id=None):
    """mara invited, claimed, and two turns into her interview: the
    opening, her answer, a reply, an answer marked None. Returns
    (code, root id, [node ids])."""
    cohort_id = cohort_id or _cohort(app)
    code = _invite(app, cohort_id)
    assert _claim(app, "mara", code).status_code == 200
    started = _start(app)
    root = started["interview_node_id"]
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.set_content("Hello Mara. What takes most of your attention?")
    opening.llm_task_status = "completed"
    _db.session.commit()
    a1 = _answer(app, "mara", opening.id, INTERVIEW_WORDS)
    reply = Node(user_id=opening.user_id, human_owner_id=_user("mara").id,
                 parent_id=a1, node_type="llm", llm_model="gpt-5",
                 llm_task_status="completed", privacy_level="private",
                 ai_usage="chat")
    reply.set_content("And what would you bring?")
    _db.session.add(reply)
    _db.session.commit()
    a2 = _answer(app, "mara", reply.id, NONE_WORDS, ai_usage="none")
    # Somewhere else entirely: her own other thread.
    _answer(app, "mara", None, ELSEWHERE_WORDS)
    return code, root, [opening.id, a1, reply.id, a2]


def _can_read(app, who, node_id):
    return _client(app, who).get(f"/api/nodes/{node_id}").status_code == 200


def _shared_ids(app, who):
    data = _client(app, who).get("/api/circles/shared-with-me").get_json()
    return [e["id"] for p in data["people"] for e in p["entries"]]


def _report(app):
    r = _client(app, "mara").post("/api/cohort/report/draft", json={})
    assert r.status_code in (200, 202), r.get_json()
    return _client(app, "mara").get("/api/cohort/report").get_json()["report"]


def _own_draft(app, code, text, who="mara"):
    """A report draft of *who*'s, as the draft task saves one (a private
    node of theirs, written by a model). Returns its id."""
    inv = _inv(code)
    user = _user(who)
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    node.set_content(text)
    _db.session.add(node)
    _db.session.flush()
    inv.report_node_id = node.id
    inv.report_written_by_model = True
    inv.report_task_status = ch.DONE
    inv.report_drafted_at = datetime.utcnow()
    _db.session.commit()
    return node.id


def _redaction(app, who="mara"):
    r = _client(app, who).get("/api/cohort/report/redaction")
    assert r.status_code == 200, r.get_json()
    return r.get_json()["redaction"]


def _redact(app, body, who="mara", status=200):
    body = {"version": _redaction(app, who)["version"], **body}
    r = _client(app, who).put("/api/cohort/report/redaction", json=body)
    assert r.status_code == status, r.get_json()
    return r.get_json()


def _send(app, who="mara"):
    return _client(app, who).post("/api/cohort/report/send", json={
        "version": _redaction(app, who)["version"]})


# ── The flag ────────────────────────────────────────────────────────────

def test_with_the_flag_off_every_route_is_404_and_nothing_changes(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    assert _claim(app, "mara", code).status_code == 200
    mara = _user("mara")
    app.config["COHORT_V1"] = False
    anon = app.test_client()
    assert anon.get(f"/api/invitation/{code}").status_code == 404
    assert anon.post(f"/api/invitation/{code}/decline").status_code == 404
    c = _client(app, "mara")
    for path in ("/api/cohort/me", "/api/cohort/page", "/api/cohort/report"):
        assert c.get(path).status_code == 404, path
    assert c.post("/api/cohort/claim", json={"code": code}).status_code == 404
    p = _client(app, "peter")
    assert p.get("/api/admin/cohorts").status_code == 404
    assert p.post("/api/admin/cohorts", json={"name": "x"}).status_code == 404
    # No hook: no Circles, no free access, no prompts, no payload key.
    from backend.utils.privacy import circles_enabled_for
    assert circles_enabled_for(mara.id) is False
    assert circles_enabled_for(_user("peter").id) is False
    mara.plan = "free"
    _db.session.commit()
    assert mara.plan_set_by_hand is False
    keys = [x["prompt_key"] for x in
            c.get("/api/prompts/").get_json()["prompts"]]
    assert not [k for k in keys if k.startswith("cohort_")]
    assert "cohort" not in c.get("/api/dashboard/").get_json()["user"]


# ── The page at the link ────────────────────────────────────────────────

def test_the_invitation_page_and_its_states(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    anon = app.test_client()
    assert anon.get("/api/invitation/nope").status_code == 404
    assert anon.get("/api/invitation/nope").get_json() == {"error": "Not found"}
    r = anon.get(f"/api/invitation/{code}")
    assert r.status_code == 200
    assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
    body = r.get_json()
    assert body["state"] == "open" and body["founder"] == "Peter"
    assert body["cohort"] == {"name": "First Eight", "about": ABOUT}
    assert body["letter"] == LETTER
    inv = _inv(code)
    first = inv.first_opened_at
    assert first is not None
    anon.get(f"/api/invitation/{code}")
    assert _inv(code).first_opened_at == first
    assert ch.invitation_state(inv) == "opened"

    # Once claimed, the letter is no longer served at the link.
    assert _claim(app, "mara", code).status_code == 200
    body = anon.get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "claimed" and "letter" not in body
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["letter"] == LETTER and me["state"] == "claimed"
    assert me["booking_url"] is None
    # Declining needs the account that accepted it now.
    assert anon.post(f"/api/invitation/{code}/decline").status_code == 403
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    assert anon.get(f"/api/invitation/{code}").get_json()["state"] == "declined"


def test_not_for_me_before_any_sign_in(app):
    cid = _cohort(app)
    code = _invite(app, cid, handle="chidi")
    anon = app.test_client()
    r = anon.post(f"/api/invitation/{code}/decline")
    assert r.status_code == 200 and r.get_json() == {"state": "declined"}
    assert ch.invitation_state(_inv(code)) == "declined"
    assert _claim(app, "chidi", code).status_code == 409


# ── Claiming ────────────────────────────────────────────────────────────

def test_the_invitation_makes_an_approved_account_for_the_handle(app):
    cid = _cohort(app)
    _invite(app, cid, handle="@Mara")
    mara = _user("mara")
    assert mara.twitter_id == X_IDS["mara"] and mara.approved is True
    inv = CohortInvitation.query.one()
    assert inv.x_handle == "mara" and inv.x_id == X_IDS["mara"]
    # The same handle twice in one group is refused; an existing account
    # is used as it is.
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "mara", "letter": "x"})
    assert r.status_code == 409
    _invite(app, cid, handle="ben")
    assert User.query.filter_by(username="ben").count() == 1
    # A handle nobody has: the whitelist's answer, nothing made.
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "nobody", "letter": "x"})
    assert r.status_code == 404 and "x_lookup_cost_usd" in r.get_json()
    assert CohortInvitation.query.count() == 2


def test_claim_with_another_x_account_is_refused(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    r = _claim(app, "ben", code)
    assert r.status_code == 403
    assert r.get_json()["error"] == ("This invitation is for @mara. Sign in "
                                     "with that X account to accept it.")
    r = _claim(app, "eve", code)
    assert r.status_code == 403
    assert "Sign in with X as @mara" in r.get_json()["error"]
    r = _claim(app, "peter", code)
    assert r.status_code == 409   # the founder's own group
    assert _claim(app, "mara", code).status_code == 200
    assert _claim(app, "mara", code).status_code == 200   # idempotent
    assert _claim(app, "ben", code).status_code == 409
    assert _inv(code).user_id == _user("mara").id
    assert _client(app, "eve").post("/api/cohort/claim", json={
        "code": "nope"}).status_code == 404


def test_of_two_claims_at_once_one_binds(app):
    """The second claim loaded the invitation before the first bound it:
    the conditional update binds it once, and the second is told."""
    cid = _cohort(app)
    code = _invite(app, cid, handle=None)
    inv = _inv(code)
    from backend.routes import cohort as routes
    real = routes.ch.claim_refusal

    def first_wins(invitation, user):
        refused = real(invitation, user)
        if refused is None and user.username == "eve":
            CohortInvitation.query.filter_by(id=invitation.id).update(
                {CohortInvitation.user_id: _user("ben").id})
            _db.session.commit()
            # As loaded before ben's claim (a clean value, not an edit).
            from sqlalchemy.orm.attributes import set_committed_value
            set_committed_value(invitation, "user_id", None)
        return refused
    routes.ch.claim_refusal = first_wins
    try:
        r = _claim(app, "eve", code)
    finally:
        routes.ch.claim_refusal = real
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_taken"
    _db.session.expire_all()
    assert _db.session.get(CohortInvitation, inv.id).user_id == _user("ben").id


# ── Nobody but the author reads the interview or an unsent report ───────

def _founder_cannot_read(app, node_ids, secret):
    p = _client(app, "peter")
    for nid in node_ids:
        assert p.get(f"/api/nodes/{nid}").status_code in (403, 404), nid
        assert p.get(f"/api/textmode/from-node/{nid}").status_code in (
            403, 404), nid
        assert p.get(f"/api/nodes/{nid}/audience").status_code in (
            403, 404), nid
        assert p.post(f"/api/nodes/{nid}/llm", json={}).status_code in (
            403, 404), nid
        # The live stream of a reply being written (round 3 asks for it).
        r = p.get(f"/api/nodes/{nid}/llm-status")
        assert r.status_code in (403, 404), nid
        assert secret not in r.get_data(as_text=True)
    # Notifications.
    assert secret not in p.get("/api/updates").get_data(as_text=True)
    # Keyword search (an admin's tool) is his own archive only.
    r = p.get(f"/api/search?q={secret}")
    assert r.status_code == 200 and secret not in r.get_data(as_text=True)
    from backend.routes.export_data import build_user_export_content
    out = build_user_export_content(_user("peter"), filter_ai_usage=False)
    assert secret not in (out or "")
    assert not set(_shared_ids(app, "peter")) & set(node_ids)
    # The founder's routes: states and his letter, no node, no text.
    cid = Cohort.query.one().id
    data = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()
    dump = json.dumps(data)
    assert secret not in dump and "Where I am now" not in dump
    for row in data["invitations"]:
        assert not [k for k in row if "node" in k], row


def test_the_founder_never_reads_the_interview_or_an_unsent_report(app):
    _code, root, nodes = _interviewed(app)
    report = _report(app)
    assert report["task_status"] == "done"
    rid = report["node_id"]
    _founder_cannot_read(app, [root, rid] + nodes, INTERVIEW_WORDS)
    # The author reads all of it.
    for nid in [root, rid] + nodes:
        assert _can_read(app, "mara", nid), nid


def test_send_shares_exactly_the_report_once(app):
    """Round 3: Send shares a new node of hers, built on the server from
    her draft; the draft itself stays hers alone. Sending is one-off
    (Peter, 2026-12-01): nothing of the report changes and nothing is
    sent again afterwards."""
    _code, root, nodes = _interviewed(app)
    rid = _report(app)["node_id"]
    mara = _client(app, "mara")
    r = _send(app)
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["booking_url"] == "https://cal.example/peter"
    report = r.get_json()["report"]
    assert report["shared_with_founder"] is True
    sid = report["sent_node_id"]
    assert sid and sid != rid
    sent = _db.session.get(Node, sid)
    assert sent.privacy_level == "circles"
    assert (sent.user_id, sent.human_owner_id) == (_user("mara").id,) * 2
    assert _db.session.get(Node, rid).privacy_level == "private"
    from backend.utils.circles import reader_ids
    assert reader_ids(sid) == {_user("peter").id}
    assert _can_read(app, "peter", sid)
    assert not _can_read(app, "peter", rid)
    assert _shared_ids(app, "peter") == [sid]
    assert UserNotification.query.filter_by(
        user_id=_user("peter").id, node_id=sid).count() == 1
    for nid in [root] + nodes:
        assert not _can_read(app, "peter", nid), nid
    for who in ("ben", "chidi", "eve"):
        assert not _can_read(app, who, sid), who
    me = mara.get("/api/cohort/me").get_json()["invitation"]
    assert me["state"] == "report_sent"
    assert me["booking_url"] == "https://cal.example/peter"
    # One-off: no new draft, no change, no second send, no "send nothing";
    # there is no take-back route.
    for r in (mara.post("/api/cohort/report/draft", json={"regenerate": True}),
              mara.post("/api/cohort/report/draft", json={"blank": True}),
              _redact(app, {"add": [0, 2]}, status=409) and mara.put(
                  "/api/cohort/report/redaction",
                  json={"version": _redaction(app)["version"],
                        "free_text": "more"}),
              _send(app),
              mara.post("/api/cohort/report/skip")):
        assert r.status_code == 409, r.get_json()
        assert r.get_json()["code"] == "cohort_report_sent"
    assert mara.post("/api/cohort/report/take_back").status_code in (404, 405)
    assert Node.query.filter_by(id=sid).one().get_content() == sent.get_content()
    # The interview stays a private conversation of hers.
    assert _start(app)["created"] is False
    # Her ordinary controls over her own entries still work (Needs Peter):
    # the entry menu's Only me takes the founder's access away.
    r = mara.put(f"/api/nodes/{sid}", json={
        "content": sent.get_content(), "privacy_level": "private"})
    assert r.status_code == 200, r.get_json()
    assert not _can_read(app, "peter", sid)
    me = mara.get("/api/cohort/me").get_json()["invitation"]
    assert me["report"]["shared_with_founder"] is False
    assert _send(app).status_code == 409


def test_send_refuses_an_empty_report_and_send_nothing_shares_nothing(app):
    _interviewed(app)
    rid = _report(app)["node_id"]
    node = _db.session.get(Node, rid)
    node.set_content("   \n  ")
    _db.session.commit()
    r = _send(app)
    assert r.status_code == 400 and r.get_json()["code"] == "cohort_report_empty"
    assert _shared_ids(app, "peter") == []
    # The earlier round's "Send nothing" still answers (the page no longer
    # offers it) and shares nothing.
    r = _client(app, "mara").post("/api/cohort/report/skip")
    assert r.status_code == 200
    assert r.get_json()["booking_url"] == "https://cal.example/peter"
    node = _db.session.get(Node, rid)
    assert node.privacy_level == "private"
    assert not _can_read(app, "peter", rid)
    assert _shared_ids(app, "peter") == []
    assert ch.invitation_state(CohortInvitation.query.one()) == "report_skipped"


def test_a_report_written_by_hand_needs_no_model(app, _stubs):
    """An account set to No AI: no interview, no draft; the free section
    is the report, and Send works."""
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara = _user("mara")
    mara.default_ai_usage = "none"
    _db.session.commit()
    c = _client(app, "mara")
    # No AI means no AI: no interview, no draft, no reflection...
    r = c.post("/api/cohort/interview/start", json={"mode": "text"})
    assert r.status_code == 403 and r.get_json()["code"] == "ai_usage_none"
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 403 and r.get_json()["code"] == "ai_usage_none"
    # ...but her own words in the free section, and Send.
    r = c.post("/api/cohort/report/draft", json={"blank": True})
    assert r.status_code == 201
    report = r.get_json()["report"]
    assert report["written_by_loore"] is False and report["node_id"] is None
    assert report["task_status"] == "done"
    # Nothing written yet: nothing to send.
    assert _send(app).status_code == 400
    _redact(app, {"free_text": "MARA-OWN-WORDS for Peter."})
    r = _send(app)
    assert r.status_code == 200, r.get_json()
    sent = _db.session.get(Node, r.get_json()["report"]["sent_node_id"])
    assert sent.get_content() == "## Anything else\n\nMARA-OWN-WORDS for Peter."
    # Built from a No AI text: No AI too.
    assert sent.ai_usage == "none"
    assert _stubs == []


# ── The interview ───────────────────────────────────────────────────────

def test_the_interview_starts_private_with_its_prompt_and_an_opening(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    started = _start(app)
    assert started["created"] is True
    root = _db.session.get(Node, started["interview_node_id"])
    mara = _user("mara")
    assert root.get_prompt_key() == "cohort_interview"
    assert root.privacy_level == "private" and root.parent_id is None
    assert (root.user_id, root.human_owner_id) == (mara.id, mara.id)
    text = root.get_content()
    # The person's own agentic prompt, then the interview section filled.
    assert "{user_profile}" in text            # her own prompt's placeholder
    assert ABOUT in text and "invited by Peter" in text
    # The founder's letter never acts as a placeholder in her prompt.
    assert "Dear Mara, I read your thread on (user_profile)" in text
    assert "{invitation_letter}" not in text and "{cohort_about}" not in text
    # The way back to the report is named as the web app labels it: the
    # cohort's name, the link at the top of the page.
    assert "{cohort_name}" not in text
    assert 'go back with the "First Eight" link at the top of the page' in text
    opening = _db.session.get(Node, started["opening_node_id"])
    assert opening.parent_id == root.id and opening.node_type == "llm"
    assert opening.human_owner_id == mara.id
    assert started["open"]["text"] == (
        f"/node/{opening.id}?awaitLlm={opening.id}")
    assert started["open"]["voice"] == f"/voice?resume={opening.id}"
    inv = _inv(code)
    assert inv.interview_node_id == root.id
    assert ch.invitation_state(inv) == "interview_started"
    # Idempotent: the same thread, no second opening.
    again = _start(app)
    assert again["created"] is False
    assert again["interview_node_id"] == root.id
    assert Node.query.filter_by(parent_id=root.id).count() == 1
    # The thread is agentic (tools, mode notes) like Voice and Text mode.
    from backend.utils.session_helpers import chain_has_agentic_prompt
    assert chain_has_agentic_prompt([root])
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["interview"]["node_id"] == root.id
    assert me["interview"]["tip_node_id"] == opening.id


def test_the_prompts_are_listed_for_cohort_people_and_not_editable(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    keys = {x["prompt_key"]: x for x in _client(app, "mara").get(
        "/api/prompts/").get_json()["prompts"]}
    for key in ("cohort_interview", "cohort_report", "cohort_intro"):
        assert keys[key]["editable"] is False
        r = _client(app, "mara").put(f"/api/prompts/{key}",
                                     json={"content": "mine"})
        assert r.status_code == 403
    assert keys["textmode"]["editable"] is True
    ben_keys = [x["prompt_key"] for x in _client(app, "ben").get(
        "/api/prompts/").get_json()["prompts"]]
    assert "cohort_report" not in ben_keys


# ── The report task ─────────────────────────────────────────────────────

def test_the_report_reads_only_her_own_interview_and_no_ai_none(app, _stubs):
    _code, root, nodes = _interviewed(app)
    report = _report(app)
    assert report["task_status"] == "done"
    assert report["written_by_loore"] is True
    call = _stubs[-1]
    assert INTERVIEW_WORDS in call["text"]
    assert NONE_WORDS not in call["text"]          # marked None
    assert ELSEWHERE_WORDS not in call["text"]     # another thread
    assert "Interviewer:\nHello Mara" in call["text"]
    assert "addressed to Peter" in call["system"]
    # Room for a model's reasoning and the text (#366).
    assert call["max_tokens"] == ch.draft_output_cap("gpt-5")
    assert call["max_tokens"] >= 16000
    mara = _user("mara")
    assert call["user_id"] == mara.id
    assert call["model_id"] == "gpt-5"   # the thread's model, hers
    node = _db.session.get(Node, report["node_id"])
    assert (node.user_id, node.human_owner_id) == (mara.id, mara.id)
    assert node.privacy_level == "private" and node.node_type == "user"
    assert node.ai_usage == "chat" and node.parent_id is None
    cost = APICostLog.query.filter_by(request_type="cohort_report").one()
    assert cost.user_id == mara.id
    # Re-running replaces nothing; regenerate makes a new draft and keeps
    # the old one.
    c = _client(app, "mara")
    assert c.post("/api/cohort/report/draft", json={}).status_code == 200
    assert len(_stubs) == 1
    r = c.post("/api/cohort/report/draft", json={"regenerate": True})
    assert r.status_code == 202
    new_id = c.get("/api/cohort/report").get_json()["report"]["node_id"]
    assert new_id != node.id and _db.session.get(Node, node.id) is not None
    # Headings to write under herself, over the draft: no longer Loore's.
    r = c.post("/api/cohort/report/draft",
               json={"regenerate": True, "blank": True})
    assert r.status_code == 201
    assert r.get_json()["report"]["written_by_loore"] is False


def test_the_report_task_refuses_a_thread_that_is_not_hers(app, _stubs):
    _code, root, _nodes = _interviewed(app)
    inv = CohortInvitation.query.one()
    # A ben thread written under the interview prompt key: still not hers.
    other = Node(user_id=_user("ben").id, human_owner_id=_user("ben").id,
                 node_type="user", privacy_level="private", ai_usage="chat",
                 prompt_key="cohort_interview")
    other.set_content("ben's prompt")
    _db.session.add(other)
    _db.session.flush()
    child = Node(user_id=_user("ben").id, human_owner_id=_user("ben").id,
                 parent_id=other.id, node_type="user",
                 privacy_level="private", ai_usage="chat")
    child.set_content("BEN-SECRET")
    _db.session.add(child)
    inv.interview_node_id = other.id
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = datetime.utcnow()
    _db.session.commit()
    cohort_tasks.run_report_draft(inv.id)
    assert CohortInvitation.query.one().report_task_status == ch.NOTHING
    assert _stubs == []


def test_the_report_task_respects_an_account_set_to_none(app, _stubs):
    _interviewed(app)
    inv = CohortInvitation.query.one()
    mara = _user("mara")
    mara.default_ai_usage = "none"
    _db.session.commit()
    r = _client(app, "mara").post("/api/cohort/report/draft", json={})
    assert r.status_code == 403 and r.get_json()["code"] == "ai_usage_none"
    # Switched after the click: the task checks again and calls nothing.
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = datetime.utcnow()
    _db.session.commit()
    cohort_tasks.run_report_draft(inv.id)
    assert CohortInvitation.query.one().report_task_status == ch.FAILED
    assert _stubs == []


# ── Admitting, the circles Loore keeps, the group page ──────────────────

def _admitted_group(app):
    """mara, ben and chidi invited and claimed; mara and ben admitted."""
    cid = _cohort(app)
    codes = {}
    for who in ("mara", "ben", "chidi"):
        codes[who] = _invite(app, cid, handle=who)
        assert _claim(app, who, codes[who]).status_code == 200
    p = _client(app, "peter")
    for who in ("mara", "ben"):
        iid = _inv(codes[who]).id
        assert p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/call_done"
                      ).status_code == 200
        r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/admit")
        assert r.status_code == 200 and r.get_json()["invitation"][
            "state"] == "admitted"
    return cid, codes


def _group(cohort_id):
    """(the group's one circle, the usernames of everyone in it)."""
    circle = Circle.query.filter_by(cohort_id=cohort_id).one()
    return circle, sorted(u.username for u in User.query.join(
        CircleMember, CircleMember.user_id == User.id).filter(
        CircleMember.circle_id == circle.id))


def _share_with_group(app, who, cohort_id, text, usernames=None):
    body = {"content": text, "privacy_level": "circles", "ai_usage": "chat",
            "circle_ids": [_group(cohort_id)[0].id]}
    if usernames:
        body["circle_usernames"] = usernames
    r = _client(app, who).post("/api/nodes/", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


def test_admit_puts_members_in_the_founders_one_circle_and_close_removes(app):
    """One circle per cohort, the founder's (Peter, 2026-11-30), holding
    the admitted members and the founder himself; nobody else owns a
    circle of the group."""
    cid, codes = _admitted_group(app)
    circle, members = _group(cid)
    assert circle.user_id == _user("peter").id
    assert circle.name == "First Eight"
    assert members == ["ben", "mara", "peter"]
    assert Circle.query.filter_by(cohort_id=cid).count() == 1
    assert Circle.query.filter(Circle.user_id != _user("peter").id).count() == 0
    # A member reads also what the group shared before they joined.
    assert all(m.entries_from is None for m in CircleMember.query)
    # One circle per cohort, also in the schema.
    assert Circle.__table__.c.cohort_id.unique
    # A renamed group renames its circle.
    _client(app, "peter").put(f"/api/admin/cohorts/{cid}",
                              json={"name": "The Eight"})
    assert _group(cid)[0].name == "The Eight"

    iid = _inv(codes["ben"]).id
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/close")
    assert r.status_code == 200 and r.get_json()["invitation"][
        "state"] == "closed"
    assert _group(cid)[1] == ["mara", "peter"]
    from backend.utils.privacy import circles_enabled_for
    assert circles_enabled_for(_user("mara").id)
    assert not circles_enabled_for(_user("ben").id)


def test_a_member_shares_with_the_group_and_everyone_else_reads_it(app):
    """A member picks the group's circle in the share step; the founder
    and every other member read the entry, and nobody else. The founder
    shares with it the same way."""
    cid, _codes = _admitted_group(app)
    circle, _ = _group(cid)
    listed = {c["id"]: c for c in _client(app, "ben").get(
        "/api/circles").get_json()["circles"]}
    assert listed[circle.id]["name"] == "First Eight"
    assert listed[circle.id]["cohort"] == {"name": "First Eight",
                                           "slug": "first-eight"}
    assert [m["username"] for m in listed[circle.id]["members"]] == [
        "mara", "peter"]
    r = _client(app, "ben").post("/api/circles/audience-preview", json={
        "circle_ids": [circle.id]})
    assert r.status_code == 200 and r.get_json()["readers"] == [
        "mara", "peter"]
    nid = _share_with_group(app, "ben", cid, "BEN-FOR-THE-GROUP")
    for who in ("mara", "peter"):
        assert _can_read(app, who, nid), who
        assert nid in _shared_ids(app, who), who
    assert not _can_read(app, "chidi", nid)
    assert not _can_read(app, "eve", nid)
    audience = _client(app, "ben").get(f"/api/nodes/{nid}").get_json()[
        "audience"]
    assert audience["readers"] == ["mara", "peter"]
    assert audience["circle_ids"] == [circle.id]
    # The founder's own share: the members read it.
    pid = _share_with_group(app, "peter", cid, "PETER-FOR-THE-GROUP")
    for who in ("mara", "ben"):
        assert _can_read(app, who, pid), who
    assert not _can_read(app, "chidi", pid)
    # The founder lists his group's circle once, without himself.
    mine = [c for c in _client(app, "peter").get("/api/circles").get_json()[
        "circles"] if c["id"] == circle.id]
    assert [m["username"] for m in mine[0]["members"]] == ["ben", "mara"]


def test_only_the_groups_circle_can_be_shared_with_by_someone_not_its_owner(
        app):
    """Ordinary circles stay their owner's: a person in Mara's "Friends"
    can't share with it, list it or learn that it exists (the answer is
    the one for a circle that does not exist). Chidi, invited but not
    admitted, can't share with the group's circle."""
    cid, _codes = _admitted_group(app)
    group, _ = _group(cid)
    r = _client(app, "mara").post("/api/circles", json={"name": "Friends"})
    friends = r.get_json()["circle"]["id"]
    assert _client(app, "mara").post(
        f"/api/circles/{friends}/members",
        json={"username": "ben", "include_existing": True}).status_code == 201
    ben = _client(app, "ben")
    assert friends not in [c["id"] for c in ben.get("/api/circles").get_json()[
        "circles"]]
    missing = ben.post("/api/nodes/", json={
        "content": "to nowhere", "privacy_level": "circles",
        "ai_usage": "chat", "circle_ids": [987654]})
    for who, cid_ in (("ben", friends), ("chidi", group.id)):
        c = _client(app, who)
        r = c.post("/api/nodes/", json={
            "content": f"{who} tries", "privacy_level": "circles",
            "ai_usage": "chat", "circle_ids": [cid_]})
        assert r.status_code == missing.status_code, (who, r.get_json())
        assert r.get_json() == missing.get_json(), who
        r = c.post("/api/circles/audience-preview",
                   json={"circle_ids": [cid_]})
        assert r.status_code != 200, who
    # Eve has no Circles: what she marks "circles" stays hers alone.
    r = _client(app, "eve").post("/api/nodes/", json={
        "content": "eve tries", "privacy_level": "circles",
        "ai_usage": "chat", "circle_ids": [group.id]})
    assert NodeCircle.query.filter_by(node_id=r.get_json()["id"]).count() == 0
    assert not _can_read(app, "ben", r.get_json()["id"])
    # An existing entry of ben's can't be moved to Mara's circle either.
    nid = _answer(app, "ben", None, "ben's private words")
    r = ben.put(f"/api/nodes/{nid}/audience", json={"circle_ids": [friends]})
    assert r.status_code == 400
    assert r.get_json()["code"] == "circle_not_found"
    assert NodeCircle.query.filter_by(circle_id=friends).count() == 0
    # Nor renamed, emptied or deleted by him: it is not there for him.
    for r in (ben.put(f"/api/circles/{friends}", json={"name": "Mine"}),
              ben.delete(f"/api/circles/{friends}")):
        assert r.status_code == 404


def test_cohort_circles_cannot_be_changed_by_hand(app):
    cid, _codes = _admitted_group(app)
    circle, _ = _group(cid)
    for who in ("mara", "peter"):
        c = _client(app, who)
        for r in (c.put(f"/api/circles/{circle.id}", json={"name": "Mine"}),
                  c.delete(f"/api/circles/{circle.id}"),
                  c.post(f"/api/circles/{circle.id}/members",
                         json={"username": "chidi",
                               "include_existing": True}),
                  c.post(f"/api/circles/{circle.id}/members/preview",
                         json={"username": "chidi"}),
                  c.delete(f"/api/circles/{circle.id}/members",
                           json={"username": "ben"})):
            assert r.status_code == 409, (who, r.get_json())
            assert r.get_json()["code"] == "cohort_circle"
            assert ("Loore keeps this circle for First Eight"
                    in r.get_json()["error"])
    assert _group(cid)[1] == ["ben", "mara", "peter"]
    assert _group(cid)[0].name == "First Eight"


def test_old_per_member_circles_are_converted_into_one(app):
    """A local database from before 2026-11-30 holds one circle per
    member. The next sync keeps the founder's as the group's circle,
    moves each member's shares into it (with their times) and deletes
    the members' circles."""
    from sqlalchemy import text
    _db.session.execute(text("DROP INDEX IF EXISTS ix_circle_cohort_id"))
    _db.session.commit()
    cid, _codes = _admitted_group(app)
    group, _ = _group(cid)
    mara, ben = _user("mara"), _user("ben")
    old = Circle(user_id=mara.id, cohort_id=cid, name="First Eight")
    _db.session.add(old)
    _db.session.flush()
    for person in (ben, _user("peter")):
        _db.session.add(CircleMember(circle_id=old.id, user_id=person.id))
    entry = Node(user_id=mara.id, human_owner_id=mara.id,
                 node_type="user", privacy_level="circles", ai_usage="chat")
    entry.set_content("MARA-OLD-SHARE")
    _db.session.add(entry)
    _db.session.flush()
    entry.audience_root_id = entry.id
    then = datetime.utcnow() - timedelta(days=3)
    _db.session.add(NodeCircle(node_id=entry.id, circle_id=old.id,
                               shared_at=then))
    _db.session.commit()
    ch.sync_cohort_circles(_db.session.get(Cohort, cid))
    _db.session.commit()
    assert [c.id for c in Circle.query.filter_by(cohort_id=cid)] == [group.id]
    row = NodeCircle.query.filter_by(node_id=entry.id).one()
    assert row.circle_id == group.id and row.shared_at == then
    assert _can_read(app, "ben", entry.id)
    assert _can_read(app, "peter", entry.id)


def test_the_group_page_is_for_members_only(app):
    cid, codes = _admitted_group(app)
    assert _client(app, "chidi").get("/api/cohort/page").status_code == 403
    assert _client(app, "eve").get("/api/cohort/page").status_code == 403
    assert _client(app, "eve").get(
        "/api/cohort/page?cohort=first-eight").status_code == 403
    # Mara shares an entry with the group; Ben and Peter find it there.
    nid = _share_with_group(app, "mara", cid, "For the group: my week")
    for who in ("ben", "peter", "mara"):
        page = _client(app, who).get("/api/cohort/page").get_json()
        assert [e["node_id"] for e in page["entries"]] == [nid], who
        assert page["entries"][0]["title"] == "For the group: my week"
        assert page["entries"][0]["author_username"] == "mara"
        assert [m["username"] for m in page["members"]] == [
            "peter", "ben", "mara"]
        assert page["members"][0]["is_founder"] is True
    page = _client(app, "ben").get("/api/cohort/page").get_json()
    assert page["circle_id"] == _group(cid)[0].id
    assert _client(app, "peter").get("/api/cohort/page").get_json()[
        "circle_id"] == _group(cid)[0].id
    assert page["cohort"]["call_url"] == "https://call.example/eight"
    assert not _can_read(app, "chidi", nid)


def test_an_introduction_from_the_report_shared_with_the_group(app, _stubs):
    cid, codes = _admitted_group(app)
    mara = _client(app, "mara")
    # Before admission there is nothing to introduce from: no report yet.
    r = mara.post("/api/cohort/intro/draft")
    assert r.status_code == 409
    _own_draft(app, codes["mara"], "# My report\n\nMY-REPORT-TEXT")
    assert _send(app).status_code == 200
    r = mara.post("/api/cohort/intro/draft")
    assert r.status_code == 202, r.get_json()
    call = _stubs[-1]
    assert call["text"] == "# My report\n\nMY-REPORT-TEXT"
    assert "introduction" in call["system"]
    intro_id = mara.get("/api/cohort/intro").get_json()["intro"]["node_id"]
    assert _db.session.get(Node, intro_id).privacy_level == "private"
    assert not _can_read(app, "ben", intro_id)
    # Marked without sharing: refused. Shared in the same call: done.
    r = mara.post("/api/cohort/intro", json={"node_id": intro_id})
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_intro_not_shared"
    r = mara.post("/api/cohort/intro", json={"node_id": intro_id,
                                             "share": True})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["intro"]["shared_with_group"] is True
    assert _can_read(app, "ben", intro_id)
    assert _can_read(app, "peter", intro_id)
    assert not _can_read(app, "chidi", intro_id)
    page = _client(app, "ben").get("/api/cohort/page").get_json()
    intros = {m["username"]: m["intro_node_id"] for m in page["members"]}
    assert intros == {"peter": None, "ben": None, "mara": intro_id}
    # Someone else's entry can't be her introduction.
    ben_node = _answer(app, "ben", None, "ben's own")
    r = mara.post("/api/cohort/intro", json={"node_id": ben_node})
    assert r.status_code == 403
    # Not a member: no introduction.
    assert _client(app, "chidi").post("/api/cohort/intro/draft"
                                      ).status_code == 403


def test_a_member_admitted_later_reads_what_the_group_shared_before(app):
    """Mara is admitted on Monday and shares her introduction on Tuesday;
    Chidi is admitted on Thursday and reads it, on the group page too.
    Ordinary circles keep their default: a person their owner adds reads
    new entries only."""
    cid, codes = _admitted_group(app)
    r = _client(app, "mara").post("/api/nodes/", json={
        "content": "Hello, I am Mara", "privacy_level": "private",
        "ai_usage": "chat"})
    intro_id = r.get_json()["id"]
    r = _client(app, "mara").post("/api/cohort/intro", json={
        "node_id": intro_id, "share": True})
    assert r.status_code == 200, r.get_json()
    assert not _can_read(app, "chidi", intro_id)

    iid = _inv(codes["chidi"]).id
    p = _client(app, "peter")
    assert p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/call_done"
                  ).status_code == 200
    assert p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/admit"
                  ).status_code == 200
    assert _can_read(app, "chidi", intro_id)
    assert _group(cid)[1] == ["ben", "chidi", "mara", "peter"]
    page = _client(app, "chidi").get("/api/cohort/page").get_json()
    assert [e["node_id"] for e in page["entries"]] == [intro_id]
    intros = {m["username"]: m["intro_node_id"] for m in page["members"]}
    assert intros["mara"] == intro_id

    # An ordinary circle of Mara's: Ben, added by her, reads new entries
    # only, as before.
    own = _client(app, "mara").post("/api/circles", json={"name": "Friends"})
    assert own.status_code in (200, 201), own.get_json()
    friends = Circle.query.filter_by(user_id=_user("mara").id,
                                     name="Friends").one()
    r = _client(app, "mara").post(f"/api/circles/{friends.id}/members",
                                  json={"username": "ben",
                                        "include_existing": False})
    assert r.status_code in (200, 201), r.get_json()
    member = CircleMember.query.filter_by(circle_id=friends.id).one()
    assert member.entries_from is not None


def test_leaving_a_group_circle_is_refused_with_the_way_out(app):
    cid, _codes = _admitted_group(app)
    nid = _share_with_group(app, "mara", cid, "group words")
    pid = _share_with_group(app, "peter", cid, "founder's words")
    for entry in (nid, pid):
        for route in ("/api/circles/leave/preview", "/api/circles/leave"):
            r = _client(app, "ben").post(route, json={"entry_id": entry})
            assert r.status_code == 409, (route, r.get_json())
            assert r.get_json()["code"] == "cohort_circle"
            assert "tell Peter" in r.get_json()["error"]
        assert _can_read(app, "ben", entry)
    assert "ben" in _group(cid)[1]


# ── The free period ─────────────────────────────────────────────────────

def test_the_subscription_gate_lets_a_live_invitee_in_until_free_until(app):
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    mara.plan = "free"
    _db.session.commit()
    c = _client(app, "mara")

    def write():
        return c.post("/api/nodes/", json={"content": "hello",
                                           "privacy_level": "private",
                                           "ai_usage": "chat"})
    # Not claimed yet: not let in, but the claim and the page are open.
    assert write().status_code == 402
    assert c.get("/api/cohort/me").status_code == 200
    assert app.test_client().get(f"/api/invitation/{code}").status_code == 200

    def background():
        """The background jobs' view (profile updates, embeddings)."""
        eligible = {u.id for u in User.profile_eligible_query()}
        paid = {u.id for u in User.query.filter(User.paid_features_clause())}
        return mara.id in eligible, mara.id in paid
    assert background() == (False, False)
    assert _claim(app, "mara", code).status_code == 200
    assert write().status_code == 201
    assert background() == (True, True)
    dash = c.get("/api/dashboard/").get_json()["user"]
    assert dash["subscription"]["state"] == "set_by_hand"
    assert dash["subscription"]["cohort_free_until"] == (
        date.today() + timedelta(days=42)).isoformat()
    assert dash["cohort"]["role"] == "invited"
    assert dash["cohort"]["report_step_done"] is False
    # The free period ends.
    cohort = _db.session.get(Cohort, cid)
    cohort.free_until = date.today() - timedelta(days=1)
    _db.session.commit()
    assert write().status_code == 402
    assert background() == (False, False)
    cohort.free_until = date.today()
    _db.session.commit()
    assert write().status_code == 201
    # A closed invitation lets nobody in.
    _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    assert write().status_code == 402


# ── The founder's routes ────────────────────────────────────────────────

def test_founder_routes_are_his_own_and_states_follow_the_steps(app):
    cid = _cohort(app)
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    # Another admin does not see this group; a non-admin is refused.
    assert _client(app, "eve").get("/api/admin/cohorts").get_json()[
        "cohorts"] == []
    r = _client(app, "eve").get(f"/api/admin/cohorts/{cid}/invitations")
    assert r.status_code == 404 and r.get_json() == {"error": "Not found"}
    r = _client(app, "ben").get("/api/admin/cohorts")
    assert r.status_code == 403 and r.get_json() == {"error": "Forbidden"}
    p = _client(app, "peter")
    code = _invite(app, cid)
    iid = _inv(code).id
    # The letter changes only before the invitation is accepted.
    assert p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}",
                 json={"letter": "New letter"}).status_code == 200
    assert p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/admit"
                  ).status_code == 409
    _claim(app, "mara", code)
    assert p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}",
                 json={"letter": "Again"}).status_code == 409
    rows = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"]
    assert rows[0]["state"] == "claimed" and rows[0]["username"] == "mara"
    assert rows[0]["letter"] == "New letter"
    assert rows[0]["link"] == f"/invitation/{code}"
    # Fields: bad values are refused, the question records when it was set.
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "booking_url": "javascript:alert(1)"}).status_code == 400
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "free_until": "soon"}).status_code == 400
    r = p.put(f"/api/admin/cohorts/{cid}", json={
        "question": "What did you notice?",
        "next_call_at": "2026-12-03T18:00:00Z"})
    body = r.get_json()["cohort"]
    assert body["question_set_at"] is not None
    assert body["next_call_at"] == "2026-12-03T18:00:00Z"
    assert body["state_counts"] == {"claimed": 1}


def test_the_admin_row_says_when_the_account_is_scheduled_for_deletion(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    p = _client(app, "peter")
    rows = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"]
    assert rows[0]["account_deleted"] is False
    _user("mara").deleted_at = datetime.utcnow()
    _db.session.commit()
    rows = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"]
    assert rows[0]["account_deleted"] is True


def test_invitation_state_order():
    inv = CohortInvitation(code="x", cohort_id=1)
    assert ch.invitation_state(inv) == "invited"
    t = datetime(2026, 11, 1)
    for field, state in (("first_opened_at", "opened"),
                         ("claimed_at", "claimed"),
                         ("interview_started_at", "interview_started"),
                         ("report_drafted_at", "report_drafted"),
                         ("report_skipped_at", "report_skipped"),
                         ("report_sent_at", "report_sent"),
                         ("call_done_at", "call_done"),
                         ("admitted_at", "admitted"),
                         ("closed_at", "closed"),
                         ("declined_at", "declined")):
        t += timedelta(minutes=1)
        setattr(inv, field, t)
        assert ch.invitation_state(inv) == state, field


def test_a_deleted_account_leaves_the_invitation_without_it(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara_id = _user("mara").id
    from backend.utils.account_deletion import (
        delete_identity, references_to_user)
    assert references_to_user(mara_id) == {"cohort_invitation.user_id": 1}
    counts, _after = delete_identity(mara_id, notify=False,
                                     reserve_handles=False)
    _db.session.commit()
    assert counts["cohort_invitation.user_id"] == 1
    assert counts["cohort_invitation.closed"] == 1
    assert _db.session.get(User, mara_id) is None
    inv = _inv(code)
    assert inv.user_id is None and inv.claimed_at is not None
    assert inv.closed_at is not None
    # The link stays closed: no letter, and nobody accepts it again.
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "closed" and "letter" not in body
    assert _claim(app, "chidi", code).status_code == 409
    assert NodeCircle.query.count() == 0


# ── Every share passes the audience route's own gate ────────────────────

def test_share_entry_refuses_what_the_audience_route_refuses(app):
    """share_entry (the audience route's step, also Send and the
    introduction's share) checks the route's gate itself: an account
    without Circles shares nothing, and nothing is written."""
    from backend.routes.nodes import share_entry
    eve = _user("eve")
    nid = _answer(app, "eve", None, "eve's own words")
    with app.test_request_context():
        answer, status = share_entry(_db.session.get(Node, nid), eve, {
            "circle_ids": [], "circle_usernames": ["peter"]})
    assert status == 404
    _db.session.expire_all()
    assert _db.session.get(Node, nid).privacy_level == "private"
    assert answer.get_json() == {"error": "Node not found"}
    with app.test_request_context():
        assert share_entry(None, eve, {})[1] == 404


def test_an_introduction_cannot_share_an_ai_reply_from_anothers_thread(app):
    """mara's AI reply under ben's group entry is hers, but it is written
    in ben's thread: as an introduction it is never shared with her
    group, while the thread is open (the Circles reply rule) and after
    ben took the entry back (the audience route's 404, the same answer
    as for a node that does not exist)."""
    cid, _codes = _admitted_group(app)
    entry = _share_with_group(app, "ben", cid, "BEN-GROUP-ENTRY")
    r = _client(app, "mara").post("/api/nodes/", json={
        "content": "mara replies", "privacy_level": "circles",
        "ai_usage": "chat", "parent_id": entry})
    assert r.status_code == 201, r.get_json()
    reply = r.get_json()["id"]
    r = _client(app, "mara").post(f"/api/nodes/{reply}/llm", json={})
    assert r.status_code == 202, r.get_json()
    answer = _db.session.get(Node, r.get_json()["node_id"])
    answer.set_content("An answer written from ben's entry.")
    answer.llm_task_status = "completed"
    _db.session.commit()
    mara = _client(app, "mara")

    r = mara.post("/api/cohort/intro", json={"node_id": answer.id,
                                             "share": True})
    assert r.status_code == 400
    assert r.get_json()["code"] == "circle_reply_audience"

    entry_node = _db.session.get(Node, entry)
    assert _client(app, "ben").put(f"/api/nodes/{entry}", json={
        "content": entry_node.get_content(),
        "privacy_level": "private"}).status_code == 200
    r = mara.post("/api/cohort/intro", json={"node_id": answer.id,
                                             "share": True})
    assert r.status_code == 404
    assert r.get_json() == {"error": "Node not found"}
    _db.session.expire_all()
    answer = _db.session.get(Node, answer.id)
    assert answer.privacy_level == "private"
    assert NodeCircle.query.filter_by(node_id=answer.id).count() == 0
    assert CohortInvitation.query.filter_by(
        user_id=_user("mara").id).one().intro_node_id is None


# ── The review's findings (M1, M2, W2, W3, W5, W6) and its missing tests ─

def _delete_account(name):
    """The purge's Circles rows, then the account itself, as the account
    deletion runs them (#269)."""
    from backend.utils.account_deletion import delete_identity
    from backend.utils.circles import user_rows_filters
    uid = _user(name).id
    for model, cond, _key in user_rows_filters(uid, everything=True):
        model.query.filter(cond).delete(synchronize_session=False)
    _db.session.commit()
    delete_identity(uid, notify=False, reserve_handles=False)
    _db.session.commit()


def test_a_deleted_members_invitation_is_never_accepted_again(app):
    """M1: eve was admitted and deleted her account. Her link stays
    closed: no letter, chidi can't take her place in the group, and she
    has left every group circle."""
    cid = _cohort(app)
    code = _invite(app, cid, handle=None)
    assert _claim(app, "eve", code).status_code == 200
    ben_code = _invite(app, cid, handle="ben")
    assert _claim(app, "ben", ben_code).status_code == 200
    p = _client(app, "peter")
    for c in (code, ben_code):
        assert p.post(f"/api/admin/cohorts/{cid}/invitations/"
                      f"{_inv(c).id}/admit").status_code == 200
    assert _group(cid)[1] == ["ben", "eve", "peter"]
    _delete_account("eve")
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "closed" and "letter" not in body
    assert ch.invitation_state(_inv(code)) == "closed"
    assert _claim(app, "chidi", code).status_code == 409
    assert _client(app, "chidi").get("/api/cohort/page").status_code == 403
    assert _group(cid)[1] == ["ben", "peter"]


def test_an_invitation_accepted_once_is_claimed_without_its_account(app):
    """M1, the rule itself: claimed_at alone makes it claimed."""
    cid = _cohort(app)
    code = _invite(app, cid, handle=None)
    inv = _inv(code)
    inv.claimed_at = datetime.utcnow()
    _db.session.commit()
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "claimed" and "letter" not in body
    r = _claim(app, "chidi", code)
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_taken"
    assert _inv(code).user_id is None


def test_a_draft_whose_worker_died_can_be_asked_for_again(app, _stubs):
    """M2: a status left running past DRAFT_STALE_AFTER reads as failed,
    and writing the report by hand or a new draft works again."""
    _interviewed(app)
    inv = CohortInvitation.query.one()
    c = _client(app, "mara")
    # Still within the time: running, nothing new queued.
    inv.report_task_status = ch.PROCESSING
    inv.report_task_started_at = datetime.utcnow() - timedelta(minutes=1)
    _db.session.commit()
    r = c.post("/api/cohort/report/draft", json={"blank": True})
    assert r.status_code == 202
    assert r.get_json()["report"]["task_status"] == "processing"
    # The worker died long ago.
    inv = CohortInvitation.query.one()
    inv.report_task_started_at = (datetime.utcnow() - ch.DRAFT_STALE_AFTER
                                  - timedelta(minutes=1))
    _db.session.commit()
    assert c.get("/api/cohort/report").get_json()["report"][
        "task_status"] == "failed"
    r = c.post("/api/cohort/report/draft", json={"blank": True})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["report"]["task_status"] == "done"
    # The same for a model draft.
    inv = CohortInvitation.query.one()
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = datetime(2026, 1, 1)
    _db.session.commit()
    r = c.post("/api/cohort/report/draft", json={"regenerate": True})
    assert r.status_code == 202
    assert r.get_json()["report"]["task_status"] == "done"
    assert len(_stubs) == 1


def test_a_task_acts_only_for_the_draft_it_was_queued_for(app, _stubs):
    """M2: a task that comes after its draft was given up on, or after a
    new one was asked for, calls nothing and saves nothing; one whose
    model call fails ends at failed."""
    _interviewed(app)
    inv = CohortInvitation.query.one()
    now = datetime.utcnow()
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = now
    _db.session.commit()
    older = ch.stamp_of(now - timedelta(seconds=30))
    assert cohort_tasks.run_report_draft(inv.id, older) is None
    assert _stubs == []
    assert CohortInvitation.query.one().report_task_status == ch.PENDING
    # Stale with its own stamp: given up on, marked failed.
    inv = CohortInvitation.query.one()
    old = datetime.utcnow() - ch.DRAFT_STALE_AFTER - timedelta(minutes=1)
    inv.report_task_started_at = old
    _db.session.commit()
    assert cohort_tasks.run_report_draft(inv.id, ch.stamp_of(old)) is None
    assert _stubs == []
    assert CohortInvitation.query.one().report_task_status == ch.FAILED
    # The call itself fails: failed, no node.
    inv = CohortInvitation.query.one()
    fresh = datetime.utcnow()
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = fresh
    _db.session.commit()

    def boom(*a, **k):
        raise RuntimeError("provider down")
    real = cohort_tasks._call
    cohort_tasks._call = boom
    try:
        assert cohort_tasks.run_report_draft(inv.id,
                                             ch.stamp_of(fresh)) is None
    finally:
        cohort_tasks._call = real
    inv = CohortInvitation.query.one()
    assert inv.report_task_status == ch.FAILED and inv.report_node_id is None


def test_a_double_click_queues_one_draft(app, monkeypatch):
    """W2: another request queued the draft between this one's check and
    its own dispatch: one draft is queued, not two."""
    _interviewed(app)
    from backend.routes import cohort as routes
    queued = []

    class _Record:
        def delay(self, invitation_id, stamp=None):
            queued.append(stamp)
    monkeypatch.setattr(cohort_tasks, "draft_cohort_report", _Record())
    real = routes._billed_call_refusal

    def the_other_request_was_first(user):
        if not queued:
            inv = CohortInvitation.query.one()
            other = datetime.utcnow()
            CohortInvitation.query.filter_by(id=inv.id).update({
                CohortInvitation.report_task_status: ch.PENDING,
                CohortInvitation.report_task_started_at: other})
            _db.session.commit()
            queued.append(ch.stamp_of(other))
        return real(user)
    monkeypatch.setattr(routes, "_billed_call_refusal",
                        the_other_request_was_first)
    r = _client(app, "mara").post("/api/cohort/report/draft", json={})
    assert r.status_code == 202
    assert r.get_json()["report"]["task_status"] == "pending"
    assert len(queued) == 1


def test_a_mistaken_not_for_me_can_be_reopened_by_the_founder(app):
    """W3: "Not for me" stays one click; the founder can reopen an
    invitation declined before anyone accepted it."""
    cid = _cohort(app)
    code = _invite(app, cid, handle="chidi")
    iid = _inv(code).id
    anon = app.test_client()
    assert anon.post(f"/api/invitation/{code}/decline").status_code == 200
    p = _client(app, "peter")
    assert _client(app, "eve").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen"
    ).status_code == 403
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["invitation"]["declined_at"] is None
    body = anon.get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "open" and body["letter"] == LETTER
    assert _claim(app, "chidi", code).status_code == 200
    # Not declined, accepted once, or closed: nothing to reopen.
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_not_reopenable"
    assert _client(app, "chidi").post(
        f"/api/invitation/{code}/decline").status_code == 200
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 409


def test_an_invitee_who_pays_keeps_their_own_subscription(app):
    """W5: the free period counts as a plan set by hand only for an
    account with no subscription of its own."""
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    mara.plan = "free"
    mara.subscription_level = "standard"
    mara.subscription_status = "active"
    _db.session.commit()
    assert _claim(app, "mara", code).status_code == 200
    mara = _user("mara")
    assert mara.plan_set_by_hand is False
    assert mara.cohort_free_access is False
    sub = _client(app, "mara").get("/api/dashboard/").get_json()[
        "user"]["subscription"]
    assert sub["state"] == "active" and sub["cohort_free_until"] is None
    # Its level's ceiling still applies.
    app.config["SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD"] = 50.0
    from backend.utils.subscriptions import subscription_spend_limit_usd
    assert subscription_spend_limit_usd(mara) == 50.0
    # Without a subscription the free period applies, as before.
    mara.subscription_status = "ended"
    _db.session.commit()
    assert _user("mara").plan_set_by_hand is True


def test_an_invitation_needs_a_handle_unless_the_dev_setting_is_on(app):
    """W6: without a handle whoever opens the link first would accept it."""
    app.config["COHORT_ALLOW_OPEN_INVITATIONS"] = False
    cid = _cohort(app)
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations", json={"letter": "Hi"})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_handle_required"
    assert CohortInvitation.query.count() == 0
    _invite(app, cid, handle="mara")
    assert CohortInvitation.query.count() == 1


def test_declining_after_admission_leaves_the_group(app):
    cid, codes = _admitted_group(app)
    before = _share_with_group(app, "ben", cid, "BEN-BEFORE")
    assert _can_read(app, "mara", before)
    assert _client(app, "mara").post(
        f"/api/invitation/{codes['mara']}/decline").status_code == 200
    assert _group(cid)[1] == ["ben", "peter"]
    assert not _can_read(app, "mara", before)
    assert _can_read(app, "peter", before)
    assert _client(app, "mara").get("/api/cohort/page").status_code in (
        403, 404)


def test_a_closed_member_no_longer_opens_group_entries(app):
    cid, codes = _admitted_group(app)

    def share(text):
        return _share_with_group(app, "mara", cid, text)
    before = share("MARA-BEFORE")
    assert _can_read(app, "ben", before)
    iid = _inv(codes["ben"]).id
    assert _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/close"
    ).status_code == 200
    after = share("MARA-AFTER")
    for nid in (before, after):
        assert not _can_read(app, "ben", nid), nid
        assert _can_read(app, "peter", nid), nid
    assert _client(app, "ben").get("/api/cohort/page").status_code in (
        403, 404)
    # Circles is off for him with the invitation: nothing is shared with
    # him any more.
    assert _client(app, "ben").get(
        "/api/circles/shared-with-me").status_code == 404


def test_no_introduction_from_a_report_set_to_no_ai(app, _stubs):
    cid, codes = _admitted_group(app)
    mara = _client(app, "mara")
    rid = _own_draft(app, codes["mara"], "# My report\n\nWords.")
    node = _db.session.get(Node, rid)
    node.ai_usage = "none"
    _db.session.commit()
    # Sent from a No AI draft: the report as sent is No AI too.
    assert _send(app).status_code == 200
    r = mara.post("/api/cohort/intro/draft")
    assert r.status_code == 403 and r.get_json()["code"] == "ai_usage_none"
    assert "report is set to No AI" in r.get_json()["error"]
    # Set to None after the click: the task reads the report's setting
    # again and calls nothing.
    inv = _inv(codes["mara"])
    inv.intro_task_status = ch.PENDING
    inv.intro_task_started_at = datetime.utcnow()
    _db.session.commit()
    cohort_tasks.run_intro_draft(inv.id)
    assert _inv(codes["mara"]).intro_task_status == ch.FAILED
    assert _stubs == []


# ── From the browser walk-through (2026-11-27) ──────────────────────────

def test_a_draft_cut_off_at_the_output_cap_is_failed_not_saved(app, _stubs,
                                                               monkeypatch):
    """The introduction once came back as "I teach drawing at a secondary
    school in" (the reasoning used the cap): never saved as done."""
    cid, codes = _admitted_group(app)
    mara = _client(app, "mara")
    _own_draft(app, codes["mara"], "# My report\n\nI teach drawing.")
    assert _send(app).status_code == 200
    cut = []

    def truncated(model_id, system, text, max_tokens, user_id):
        cut.append(max_tokens)
        return {"content": "I teach drawing at a secondary school in",
                "truncated": True, "input_tokens": 10, "output_tokens": 999}
    monkeypatch.setattr(cohort_tasks, "_call", truncated)
    nodes_before = Node.query.count()
    assert mara.post("/api/cohort/intro/draft").status_code == 202
    intro = mara.get("/api/cohort/intro").get_json()["intro"]
    assert intro == {"node_id": None, "task_status": "failed",
                     "shared_with_group": False}
    assert Node.query.count() == nodes_before
    assert cut and cut[0] == ch.draft_output_cap("gpt-5")
    # Asking again works, and a whole answer is saved.
    monkeypatch.setattr(cohort_tasks, "_call",
                        lambda *a, **k: {"content": "I teach drawing.",
                                         "input_tokens": 1,
                                         "output_tokens": 1})
    assert mara.post("/api/cohort/intro/draft").status_code == 202
    intro = mara.get("/api/cohort/intro").get_json()["intro"]
    assert intro["task_status"] == "done" and intro["node_id"]


def test_a_report_cut_off_at_the_output_cap_is_failed_not_saved(
        app, _stubs, monkeypatch):
    _interviewed(app)
    monkeypatch.setattr(
        cohort_tasks, "_call",
        lambda *a, **k: {"content": "# My report for Peter\n\n## Where I",
                         "truncated": True, "input_tokens": 1,
                         "output_tokens": 1})
    report = _report(app)
    assert report["task_status"] == "failed" and report["node_id"] is None


def test_an_interview_with_nothing_of_hers_has_nothing_to_draft(app, _stubs):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    started = _start(app)
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.set_content("Hello Mara. What takes most of your attention?")
    opening.llm_task_status = "completed"
    _db.session.commit()
    report = _report(app)
    assert report["task_status"] == "nothing_to_draft"
    assert report["nothing_reason"] == "empty"   # she said nothing
    assert _stubs == []                      # no call for "Nothing said."
    # Her only answer set to No AI: that is the reason, and it is named.
    _answer(app, "mara", opening.id, "Not for the model.", ai_usage="none")
    r = _client(app, "mara").post("/api/cohort/report/draft",
                                  json={"regenerate": True})
    assert r.status_code in (200, 202), r.get_json()
    report = _client(app, "mara").get("/api/cohort/report").get_json()["report"]
    assert report["task_status"] == "nothing_to_draft"
    assert report["nothing_reason"] == "no_ai"
    assert _stubs == []


def test_a_failed_reply_shows_on_me_and_start_asks_for_it_again(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    started = _start(app)
    root = started["interview_node_id"]
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.llm_task_status = "failed"
    opening.llm_task_error = "Loore couldn't write this reply. Try again."
    _db.session.commit()
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    interview = me["interview"]
    assert interview["tip_node_id"] == opening.id
    assert interview["tip_status"] == "failed"
    assert interview["tip_is_opening"] is True
    assert interview["tip_error"] == "Loore couldn't write this reply. Try again."
    # The generic failure text is not a reason: /cohort's sentence says it.
    from backend.utils.error_privacy import REPLY_FAILED_TEXT
    opening.llm_task_error = REPLY_FAILED_TEXT
    _db.session.commit()
    assert _client(app, "mara").get("/api/cohort/me").get_json()[
        "invitation"]["interview"]["tip_error"] is None
    opening.llm_task_error = "Loore couldn't write this reply. Try again."
    _db.session.commit()
    # Try again: a new opening under the root, opened where it is written.
    again = _start(app)
    new_id = again["opening_node_id"]
    assert new_id and new_id != opening.id
    new = _db.session.get(Node, new_id)
    assert new.parent_id == root and new.node_type == "llm"
    assert again["open"]["text"] == f"/node/{new_id}?awaitLlm={new_id}"
    interview = _client(app, "mara").get(
        "/api/cohort/me").get_json()["invitation"]["interview"]
    assert interview["tip_node_id"] == new_id
    assert interview["tip_error"] is None
    # A later reply that failed is asked for again under her message.
    new.llm_task_status = "completed"
    _db.session.commit()
    a1 = _answer(app, "mara", new.id, "My answer.")
    reply = Node(user_id=new.user_id, human_owner_id=_user("mara").id,
                 parent_id=a1, node_type="llm", llm_model="gpt-5",
                 llm_task_status="failed", privacy_level="private",
                 ai_usage="chat")
    reply.set_content("[LLM response generation pending...]")
    _db.session.add(reply)
    _db.session.commit()
    interview = _client(app, "mara").get(
        "/api/cohort/me").get_json()["invitation"]["interview"]
    assert interview["tip_is_opening"] is False
    assert interview["tip_status"] == "failed"
    again = _start(app)
    assert _db.session.get(Node, again["opening_node_id"]).parent_id == a1


def test_the_interview_prompt_mentions_a_profile_only_when_there_is_one(app):
    from backend.models import UserProfile
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    started = _start(app)
    text = _db.session.get(Node, started["interview_node_id"]).get_content()
    assert ch.PROFILE_NOTE_NO in text and ch.PROFILE_NOTE_YES not in text
    assert "{profile_note}" not in text
    # Round 3: the first question is about how the arrival of AI lands on
    # them, specific when they wrote about it in public, else plain.
    assert "### Your first question" in text
    assert "how the arrival of transformative AI is landing on them" in text
    assert "guess specific enough to be wrong" in text
    assert "If nothing they wrote about AI is there" in text
    assert "Do not steer toward catastrophe or toward optimism" in text
    assert "Do not save memories" not in text
    _db.session.add(UserProfile(user_id=_user("ben").id, content="Ben, a sailor.",
                                generated_by="gpt-5", ai_usage="chat"))
    _db.session.commit()
    assert ch.has_profile(_user("ben").id)
    assert not ch.has_profile(_user("mara").id)


def test_a_note_about_a_group_share_names_the_group(app):
    cid, _codes = _admitted_group(app)
    nid = _share_with_group(app, "mara", cid, "For the group")
    for who in ("ben", "peter"):
        notes = [n for n in _client(app, who).get("/api/updates").get_json()[
            "notifications"] if n.get("node_id") == nid]
        assert len(notes) == 1, who
        assert notes[0]["group"] == "First Eight"
        assert notes[0]["title"] == "@mara shared an entry with First Eight."
    assert ch.group_of_share(nid, _user("chidi").id) is None


def test_a_closed_members_group_entries_go_back_to_only_me(app):
    """After Close, what Ben shared with the group is read by nobody but
    him, and says so: Only me, not "circles" with no circle behind it.
    An entry also shared with someone else keeps that audience."""
    cid, codes = _admitted_group(app)
    only_group = _share_with_group(app, "ben", cid, "For the group only")
    also_chidi = _share_with_group(app, "ben", cid, "For the group and Chidi",
                                   usernames="chidi")
    mara_own = _share_with_group(app, "mara", cid, "MARA-STAYS")
    assert _can_read(app, "mara", only_group)
    iid = _inv(codes["ben"]).id
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/close")
    assert r.status_code == 200
    node = _db.session.get(Node, only_group)
    assert node.privacy_level == "private"
    assert not _can_read(app, "mara", only_group)
    assert not _can_read(app, "peter", only_group)
    kept = _db.session.get(Node, also_chidi)
    assert kept.privacy_level == "circles"
    assert not _can_read(app, "mara", also_chidi)
    assert NodeCircle.query.filter_by(node_id=also_chidi).count() == 0
    # The others' shares stay in the group's circle; Ben reads them no
    # more.
    assert _can_read(app, "peter", mara_own)
    assert not _can_read(app, "ben", mara_own)


# ── Someone else at the link (Peter, 2026-11-30) ────────────────────────

def _x(x_id, screen_name, authorized=True):
    x = MagicMock()
    x.authorized = authorized
    x.get.return_value = MagicMock(
        ok=True, json=lambda: {"id": x_id, "screen_name": screen_name})
    return x


def _x_sign_in(app, code, x_id, screen_name, next_url="/alpha-thank-you"):
    """Sign in with X from an invitation's page: the start carries the
    code, X's return makes or finds the account. Returns (client, the
    redirect)."""
    from unittest.mock import patch
    client = app.test_client()
    with patch("backend.routes.auth.twitter",
               _x(x_id, screen_name, authorized=False)):
        client.get(f"/auth/login?next={next_url}&cohort={code}")
    with patch("backend.routes.auth.twitter", _x(x_id, screen_name)):
        r = client.get("/auth/login")
    assert r.status_code == 302, r.data
    return client, r.headers["Location"]


@pytest.fixture
def notices(monkeypatch):
    """The notice task, recorded instead of queued; the archive answers
    from a table; the email is recorded."""
    queued, sent = [], []
    monkeypatch.setattr(cohort_tasks, "notify_came_through",
                        MagicMock(delay=lambda uid: queued.append(uid)))
    from backend.utils import community_archive, email
    archive = {"zed": "950"}

    def fetch(handle, timeout=None):
        assert timeout == ch.ARCHIVE_LOOKUP_SECONDS
        x_id = archive.get(handle.lower())
        return {"account_id": x_id, "username": handle} if x_id else None
    monkeypatch.setattr(community_archive, "fetch_account", fetch)
    monkeypatch.setattr(email, "send_admin_came_through_notice",
                        lambda **kw: sent.append(kw))
    return {"queued": queued, "sent": sent, "archive": archive}


def test_someone_else_signing_in_from_the_link_waits_and_peter_is_told(
        app, notices):
    """Payments on. Zed, whom the invitation is not for, signs in with X
    from Mara's link: his account is made and waits on the waiting list
    (not let in by the gate, so no trial of his own), it records the
    link it came through, and the founder's notice says his handle, the
    invitation, that he is in the Community Archive and has no profile.
    Nothing of the letter or of anyone's writing is in the notice."""
    from backend.utils import approval
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    client, location = _x_sign_in(app, code, "950", "zed")
    assert location.endswith("/alpha-thank-you")
    zed = User.query.filter_by(twitter_id="950").one()
    assert zed.came_through_invitation_id == _inv(code).id
    assert zed.came_through_at is not None
    assert not zed.approved and zed.approval_hold_at is not None
    # The gate does not let him in by himself: he waits for Peter.
    assert approval.let_in_at_gate(zed) is False
    assert not zed.approved
    assert notices["queued"] == [zed.id]

    assert ch.send_came_through_notice(zed.id) is True
    (notice,) = notices["sent"]
    assert notice == {"x_handle": "zed", "username": zed.username,
                      "cohort_name": "First Eight", "invited_handle": "mara",
                      "in_archive": True, "has_profile": False}
    assert _db.session.get(User, zed.id).came_through_in_archive is True
    assert LETTER not in json.dumps(notice)

    # His own payload says why he waits; the page knows he is not invited.
    me = client.get("/api/dashboard/").get_json()["user"]
    assert me["cohort_waitlist"] == {"cohort": "First Eight",
                                     "founder": "Peter"}
    body = client.get(f"/api/invitation/{code}").get_json()
    assert body["for"] == "mara"
    assert body["viewer"] == {"invited": False, "founder": False,
                              "let_in": False, "on_waitlist": True}

    # Peter's Admin -> Cohorts lists him, without the letter.
    data = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()
    (row,) = data["came_through"]
    assert row["username"] == zed.username and row["x_handle"] == "zed"
    assert row["invitation_for"] == "mara"
    assert row["status"] == "waiting" and row["in_archive"] is True
    assert row["has_profile"] is False and row["invited"] is False
    assert LETTER not in json.dumps(row)
    # Activate lets him in by hand; he no longer waits. Pressing it again
    # (a stale row) changes nothing: it is no toggle.
    activate = f"/api/admin/cohorts/{cid}/came_through/{zed.id}/activate"
    for _ in range(2):
        r = _client(app, "peter").post(activate)
        assert r.status_code == 200, r.get_json()
        assert r.get_json() == {"status": "let_in"}
        _db.session.expire_all()
        zed = _db.session.get(User, zed.id)
        assert zed.approved and zed.approval_hold_at is None
        assert zed.let_in_at is None
    assert ch.waitlist_fields(zed) is None
    (row,) = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["came_through"]
    assert row["status"] == "let_in"
    # Only for an account that came through this cohort's links.
    assert _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/came_through/{_user('ben').id}/activate"
    ).status_code == 404


def test_a_failed_archive_lookup_says_unknown_and_never_blocks_the_sign_in(
        app, notices, monkeypatch):
    from backend.utils import community_archive
    cid = _cohort(app)
    code = _invite(app, cid)

    def down(handle, timeout=None):
        raise community_archive.CommunityArchiveError("no key")
    monkeypatch.setattr(community_archive, "fetch_account", down)
    # The queue itself is down too: the sign-in still goes through.
    monkeypatch.setattr(cohort_tasks, "notify_came_through",
                        MagicMock(delay=MagicMock(
                            side_effect=ConnectionError("no broker"))))
    _client_, location = _x_sign_in(app, code, "951", "yan")
    assert location.endswith("/alpha-thank-you")
    yan = User.query.filter_by(twitter_id="951").one()
    assert yan.came_through_invitation_id == _inv(code).id
    assert ch.send_came_through_notice(yan.id) is True
    assert notices["sent"][0]["in_archive"] is None
    assert _db.session.get(User, yan.id).came_through_in_archive is None
    from backend.utils.email import _yes_no_unknown
    assert _yes_no_unknown(None) == "unknown"


def test_the_invited_person_signing_in_from_the_link_is_not_on_the_list(
        app, notices):
    cid = _cohort(app)
    code = _invite(app, cid)
    client, location = _x_sign_in(app, code, X_IDS["mara"], "mara",
                                  next_url="/cohort")
    assert location.endswith("/cohort")
    mara = _user("mara")
    assert mara.came_through_invitation_id is None and mara.approved
    assert notices["queued"] == []
    assert client.post("/api/cohort/claim", json={"code": code}
                       ).status_code == 200
    # Nor the founder, nor an account let in already, nor anyone with the
    # flag off.
    assert ch.came_through(_user("peter"), _inv(code)) is False
    assert ch.came_through(_user("ben"), _inv(code)) is False
    app.config["COHORT_V1"] = False
    _x_sign_in(app, code, "952", "xia")
    assert User.query.filter_by(
        twitter_id="952").one().came_through_invitation_id is None


def test_payments_off_someone_else_waits_as_in_the_alpha(app, notices):
    cid = _cohort(app)
    code = _invite(app, cid)
    _x_sign_in(app, code, "953", "wil")
    wil = User.query.filter_by(twitter_id="953").one()
    assert not wil.approved and wil.came_through_invitation_id is not None
    assert notices["queued"] == [wil.id]
    # One notice per account: a second visit adds nothing.
    _x_sign_in(app, code, "953", "wil")
    assert notices["queued"] == [wil.id]


def test_a_signed_in_account_that_is_not_invited_waits_at_once(app, notices):
    """Peter's follow-up (2026-11-30): signed in with an account that is
    not the invited one, the page itself puts it on the waiting list (no
    button to press), the letter is still there, Not for me is refused,
    and the founder's notice goes once per account: also when the link is
    opened again, or another invitation's link. An account let in already
    stays as it is."""
    cid = _cohort(app)
    code = _invite(app, cid)
    other = _invite(app, cid, handle="chidi")
    vic = User(username="vic", twitter_id="954", twitter_handle="vic",
               default_ai_usage="chat", approved=False)
    _db.session.add(vic)
    _db.session.commit()
    c = _client(app, "vic")
    # The GET reads only (security review): another page could make a
    # browser fetch it, so it marks nobody and sends no notice.
    for _ in range(2):
        body = c.get(f"/api/invitation/{code}").get_json()
    assert body["letter"] == LETTER and body["for"] == "mara"
    assert body["viewer"] == {"invited": False, "founder": False,
                              "let_in": False, "on_waitlist": False}
    assert _user("vic").came_through_invitation_id is None
    assert _user("vic").approval_hold_at is None
    assert notices["queued"] == []
    # The page's own POST on load, with a JSON body, marks the account.
    assert c.post(f"/api/invitation/{code}/waitlist",
                  data="{}").status_code == 400
    assert _user("vic").came_through_invitation_id is None
    r = c.post(f"/api/invitation/{code}/waitlist", json={})
    assert r.status_code == 200
    assert r.get_json()["viewer"] == {"invited": False, "founder": False,
                                      "let_in": False, "on_waitlist": True}
    vic = _user("vic")
    assert vic.came_through_invitation_id == _inv(code).id
    assert vic.approval_hold_at is not None
    assert notices["queued"] == [vic.id]
    for link in (code, code, other):
        r = c.post(f"/api/invitation/{link}/waitlist", json={})
        assert r.get_json()["viewer"]["on_waitlist"] is True
    assert notices["queued"] == [vic.id]
    assert app.test_client().post(f"/api/invitation/{code}/waitlist",
                                  json={}).status_code == 401
    assert _user("vic").came_through_invitation_id == _inv(code).id
    r = c.post(f"/api/invitation/{code}/decline")
    assert r.status_code == 403 and r.get_json()["code"] == "cohort_not_yours"
    assert _inv(code).declined_at is None
    # Ben is let in already: nothing changes for him.
    b = _client(app, "ben")
    assert b.post(f"/api/invitation/{code}/waitlist", json={}).get_json()[
        "viewer"] == {"invited": False, "founder": False, "let_in": True,
                      "on_waitlist": False}
    assert _user("ben").came_through_invitation_id is None
    assert b.post(f"/api/invitation/{code}/decline").status_code == 403
    # The founder: his group's invitation is not his to decline, and he is
    # put on no list.
    p = _client(app, "peter")
    assert p.post(f"/api/invitation/{code}/waitlist", json={}).get_json()[
        "viewer"]["founder"] is True
    assert _user("peter").came_through_invitation_id is None
    assert p.post(f"/api/invitation/{code}/decline").status_code == 403
    # Signed out nobody is asked who they are: the page can't tell, and
    # Not for me works as it always did before anyone accepted (the
    # founder's Reopen undoes a mistaken one).
    anon = app.test_client()
    assert anon.get(f"/api/invitation/{code}").get_json()["viewer"] is None
    assert notices["queued"] == [_user("vic").id]
    # Mara, the invited one, accepts.
    assert _claim(app, "mara", code).status_code == 200
    assert _user("mara").came_through_invitation_id is None
    # A closed or declined invitation puts nobody on the list.
    wes = User(username="wes", twitter_id="956", twitter_handle="wes",
               default_ai_usage="chat", approved=False)
    _db.session.add(wes)
    _db.session.commit()
    closed = _invite(app, cid, handle="dana")
    assert _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(closed).id}/close"
    ).status_code == 200
    r = _client(app, "wes").post(f"/api/invitation/{closed}/waitlist",
                                 json={})
    assert r.get_json()["viewer"]["on_waitlist"] is False
    assert _user("wes").came_through_invitation_id is None
    _x_sign_in(app, closed, "956", "wes")
    assert _user("wes").came_through_invitation_id is None
    assert notices["queued"] == [_user("vic").id]


def test_peter_invites_someone_who_came_through_the_link(app, notices):
    """"Invite to this cohort" for a row: the new invitation approves the
    account the person signed in with, and the row says so."""
    cid = _cohort(app)
    code = _invite(app, cid)
    _x_sign_in(app, code, X_IDS["dana"], "dana")
    dana = User.query.filter_by(twitter_id=X_IDS["dana"]).one()
    assert not dana.approved
    new_code = _invite(app, cid, handle="dana")
    _db.session.expire_all()
    dana = _db.session.get(User, dana.id)
    assert dana.approved
    (row,) = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["came_through"]
    assert row["invited"] is True and row["status"] == "let_in"
    assert _claim(app, "dana", new_code).status_code == 200


def test_a_blocked_account_that_came_through_is_never_let_in_from_the_list(
        app, notices):
    """Security review: a blocked account (or one held as spam) reads as
    blocked, not waiting, and Activate in the list refuses it instead of
    flipping it on; the account stays blocked."""
    from backend.utils import approval
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    _x_sign_in(app, code, "955", "uma")
    uma = User.query.filter_by(twitter_id="955").one()
    approval.block(uma)
    _db.session.commit()
    (row,) = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["came_through"]
    assert row["status"] == "blocked"
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/came_through/{uma.id}/activate")
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_account_blocked"
    _db.session.expire_all()
    uma = _db.session.get(User, uma.id)
    assert not uma.approved and approval.is_blocked(uma)
    # Held as spam (approved by the gate earlier, then marked): also
    # blocked here.
    uma.approved, uma.deactivated_at = True, None
    uma.let_in_at = datetime.utcnow()
    uma.spam = True
    _db.session.commit()
    assert ch.came_through_status(uma) == "blocked"
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/came_through/{uma.id}/activate")
    assert r.status_code == 409
    _db.session.expire_all()
    assert approval.held_as_spam(_db.session.get(User, uma.id))


# ── The free period is the trial (Peter, 2026-11-30) ────────────────────

def _spend(user_id, usd, at):
    _db.session.add(APICostLog(user_id=user_id, model_id="gpt-5",
                               request_type="chat", created_at=at,
                               cost_microdollars=int(usd * 1_000_000)))
    _db.session.commit()


def test_a_member_in_the_free_period_has_the_trials_ceiling_from_acceptance(
        app):
    """$30 in all (SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD), counted from the
    moment she accepted the invitation; the block names the free period
    and Peter, never a payment; an admin's own limit for her replaces
    it; it ends with the free period."""
    from backend.tasks import streaming_transcription as st
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara = _user("mara")
    accepted = _inv(code).claimed_at
    assert mara.plan_set_by_hand
    assert spend.trial_ceiling_start(mara) == accepted
    assert spend.trial_limit_usd(mara, app.config) == 30.0
    # Spend from before she accepted does not count.
    _spend(mara.id, 25, accepted - timedelta(days=2))
    _spend(mara.id, 20, accepted + timedelta(minutes=5))
    sent = []
    spend.enforce_user_spend_cap(mara.id, app.config,
                                 send_email=lambda **kw: sent.append(kw))
    _db.session.expire_all()
    mara = _user("mara")
    assert not spend.user_is_capped(mara)
    _spend(mara.id, 11, accepted + timedelta(minutes=9))
    spend.enforce_user_spend_cap(mara.id, app.config,
                                 send_email=lambda **kw: sent.append(kw))
    _db.session.expire_all()
    mara = _user("mara")
    assert spend.user_is_capped(mara)
    assert len(sent) == 1 and sent[0]["limit_usd"] == 30.0
    assert spend.cap_lifts_with_founder(mara)
    assert not spend.cap_lifts_with_payment(mara)
    with app.test_request_context():
        body = spend.spend_cap_payload(mara)
        fields = spend.spend_capped_fields(mara)
    assert body["lifts_with_founder"] is True
    assert "lifts_with_payment" not in body and body["lifts_on"] is None
    assert body["message"] == ("You've reached the usage limit of your free "
                               "period in First Eight. Write to Peter about "
                               "it.")
    assert "payment" not in body["message"]
    assert fields["spend_cap_lifts_with_founder"] is True
    assert fields["spend_cap_message"] == body["message"]
    assert st.voice_reply_skipped_spend_cap(mara.id) == \
        st.VOICE_REPLY_SKIPPED_SPEND_CAP_FREE_PERIOD
    # The 402 of a route says so too.
    r = _client(app, "mara").post("/api/cohort/interview/start",
                                  json={"mode": "text"})
    assert r.status_code == 402, r.get_json()
    assert r.get_json()["lifts_with_founder"] is True
    assert "Write to Peter" in r.get_json()["message"]
    user = _client(app, "mara").get("/api/dashboard/").get_json()["user"]
    assert user["spend_blocked"] is True
    assert user["spend_cap_lifts_with_founder"] is True
    assert "spend_cap_lifts_with_payment" not in user
    # An admin's own limit for her replaces the free period's ceiling.
    mara.monthly_spend_limit_usd = 100.0
    _db.session.commit()
    assert spend.trial_limit_usd(mara, app.config) == 0
    mara.monthly_spend_limit_usd = None
    _db.session.commit()
    # After the free period the ceiling is not hers any more (nor is
    # access, with payments on).
    cohort = _db.session.get(Cohort, cid)
    cohort.free_until = date.today() - timedelta(days=1)
    _db.session.commit()
    mara = _user("mara")
    assert spend.cohort_free_since(mara) is None
    assert not spend.under_trial_ceiling(mara)


def test_the_free_periods_ceiling_leaves_everyone_else_as_they_were(app):
    """Ben has no invitation: no cohort ceiling, whatever the flag. With
    COHORT_V1 off nobody has one."""
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    assert spend.cohort_free_since(_user("ben")) is None
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    assert spend.cohort_free_since(_user("mara")) is not None
    app.config["COHORT_V1"] = False
    ch.forget_cohort_cache()
    assert spend.cohort_free_since(_user("mara")) is None
    assert spend.trial_limit_usd(_user("mara"), app.config) == 0


def test_the_founders_delete_all_my_content_leaves_the_groups_circle(app):
    """It holds the members' shares: only the founder's own circles go
    (his shares go with his entries)."""
    from backend.utils.circles import user_rows_filters
    cid, _codes = _admitted_group(app)
    group, _ = _group(cid)
    own = Circle(user_id=_user("peter").id, name="Mine")
    _db.session.add(own)
    _db.session.commit()
    nid = _share_with_group(app, "mara", cid, "MARA-STAYS-SHARED")
    for model, cond, _key in user_rows_filters(_user("peter").id,
                                               everything=False):
        model.query.filter(cond).delete(synchronize_session=False)
    _db.session.commit()
    assert _db.session.get(Circle, group.id) is not None
    assert Circle.query.filter_by(name="Mine").count() == 0
    assert _can_read(app, "ben", nid) and _can_read(app, "peter", nid)


# ── Review of round 2 (M1-M3) ───────────────────────────────────────────

def test_with_the_flag_off_the_groups_circle_stays_as_it_was(app):
    """The experiment is switched off while Circles stays on: the group's
    circle still holds the members' shares, so nobody edits it by hand
    (the list still marks it), nobody shares anything new with it, and
    what was shared stays readable by the people it was shared with,
    nobody else."""
    cid, _codes = _admitted_group(app)
    group, _ = _group(cid)
    ben_entry = _share_with_group(app, "ben", cid, "BEN-ONLY-FOR-THE-GROUP")
    peter_entry = _share_with_group(app, "peter", cid, "PETER-FOR-THE-GROUP")
    app.config["COHORT_V1"] = False
    app.config["CIRCLES_V1"] = True
    ch.forget_cohort_cache()
    p = _client(app, "peter")
    listed = [c for c in p.get("/api/circles").get_json()["circles"]
              if c["id"] == group.id]
    assert listed[0]["cohort"] == {"name": "First Eight",
                                   "slug": "first-eight"}
    for r in (p.post(f"/api/circles/{group.id}/members",
                     json={"username": "chidi", "include_existing": True}),
              p.post(f"/api/circles/{group.id}/members/preview",
                     json={"username": "chidi"}),
              p.put(f"/api/circles/{group.id}", json={"name": "Friends"}),
              p.delete(f"/api/circles/{group.id}/members",
                       json={"username": "ben"}),
              p.delete(f"/api/circles/{group.id}")):
        assert r.status_code == 409, r.get_json()
        assert r.get_json()["code"] == "cohort_circle"
    assert _group(cid)[1] == ["ben", "mara", "peter"]
    assert _group(cid)[0].name == "First Eight"
    assert not _can_read(app, "chidi", ben_entry)
    # Nothing new is shared with it, by its owner or a member.
    for who in ("peter", "ben"):
        r = _client(app, who).post("/api/nodes/", json={
            "content": f"{who} new", "privacy_level": "circles",
            "ai_usage": "chat", "circle_ids": [group.id]})
        assert r.status_code == 400, (who, r.get_json())
        assert r.get_json()["code"] == "circle_not_found"
    r = p.post("/api/circles/audience-preview", json={"circle_ids": [group.id]})
    assert r.status_code == 400
    # An entry shared with it already keeps it through an edit.
    r = p.put(f"/api/nodes/{peter_entry}/audience",
              json={"circle_ids": [group.id]})
    assert r.status_code == 200, r.get_json()
    # What was shared stays readable by the group.
    assert _can_read(app, "mara", ben_entry)
    assert _can_read(app, "peter", ben_entry)
    assert _can_read(app, "ben", peter_entry)


def _capped_member(app, who="mara", handle="mara"):
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    cid = _cohort(app)
    code = _invite(app, cid, handle=handle)
    assert _claim(app, who, code).status_code == 200
    _spend(_user(who).id, 31, _inv(code).claimed_at + timedelta(minutes=5))
    spend.enforce_user_spend_cap(_user(who).id, app.config,
                                 send_email=lambda **kw: None)
    _db.session.expire_all()
    assert spend.user_is_capped(_user(who))
    return cid, code


def test_the_admins_limit_or_plan_lifts_the_free_periods_block_at_once(app):
    """"Write to Peter about it": Peter's limit in the Users tab replaces
    the free period's ceiling and lifts the block at once, without new
    spend; so does a plan set by hand."""
    from backend.utils import spend
    _capped_member(app)
    mara = _user("mara")
    r = _client(app, "peter").put(
        f"/api/admin/users/{mara.id}/update_spend_limit",
        json={"limit_usd": 500})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    mara = _user("mara")
    assert not mara.subscription_trial_capped
    assert not spend.user_is_capped(mara)
    r = _client(app, "mara").post("/api/cohort/interview/start",
                                  json={"mode": "text"})
    assert r.status_code == 202, r.get_json()


def test_a_plan_set_by_hand_lifts_the_free_periods_block(app):
    from backend.utils import spend
    _capped_member(app)
    mara = _user("mara")
    r = _client(app, "peter").put(f"/api/admin/users/{mara.id}/update_plan",
                                  json={"plan": "pro"})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert not spend.user_is_capped(_user("mara"))


def test_a_trial_block_lifts_at_once_with_the_admins_limit(app):
    """The same stored flag of an ordinary Stripe trial: an admin's limit
    replaces the trial's ceiling (trial_limit_usd), and now the block
    follows at once, as it does for the monthly block."""
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    chidi = _user("chidi")
    chidi.plan = "free"
    chidi.subscription_status = "trialing"
    chidi.subscription_level = "standard"
    chidi.subscription_trial_start = datetime.utcnow() - timedelta(days=3)
    chidi.subscription_trial_capped = True
    _db.session.commit()
    assert spend.user_is_capped(chidi)
    r = _client(app, "peter").put(
        f"/api/admin/users/{chidi.id}/update_spend_limit",
        json={"limit_usd": 100})
    assert r.status_code == 200
    _db.session.expire_all()
    assert not spend.user_is_capped(_user("chidi"))


def test_a_block_left_by_an_earlier_ceiling_does_not_stop_an_invitee(app):
    """An alpha tester whose free month's block was left set, with no
    subscription since, accepts an invitation: nothing spent since, so
    not blocked; the free period's own ceiling counts from now."""
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    ben = _user("ben")
    ben.plan = "free"
    ben.subscription_trial_capped = True
    ben.alpha_free_granted_at = datetime.utcnow() - timedelta(days=60)
    ben.alpha_free_start = datetime.utcnow() - timedelta(days=60)
    ben.alpha_free_until = datetime.utcnow() - timedelta(days=30)
    _db.session.commit()
    cid = _cohort(app)
    code = _invite(app, cid, handle="ben")
    assert _claim(app, "ben", code).status_code == 200
    _db.session.expire_all()
    ben = _user("ben")
    assert not ben.subscription_trial_capped
    assert not spend.user_is_capped(ben)
    assert spend.trial_ceiling_start(ben) == _inv(code).claimed_at
    r = _client(app, "ben").post("/api/cohort/interview/start",
                                 json={"mode": "text"})
    assert r.status_code == 202, r.get_json()


def test_an_invitee_whose_plan_was_set_by_hand_gets_no_free_period_ceiling(
        app):
    """Ben's plan is "pro", set by hand, with no subscription: no trial
    ceiling before the invitation, none after. Mara, invited the
    ordinary way, has the $30 from her acceptance."""
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    ben = _user("ben")
    ben.plan = "pro"
    _db.session.commit()
    assert spend.trial_limit_usd(ben, app.config) == 0
    cid = _cohort(app)
    ben_code = _invite(app, cid, handle="ben")
    mara_code = _invite(app, cid, handle="mara")
    assert _claim(app, "ben", ben_code).status_code == 200
    assert _claim(app, "mara", mara_code).status_code == 200
    _db.session.expire_all()
    ben, mara = _user("ben"), _user("mara")
    assert ben.plan_set_by_hand and mara.plan_set_by_hand
    assert spend.cohort_free_since(ben) is None
    assert spend.trial_limit_usd(ben, app.config) == 0
    assert spend.cohort_free_since(mara) == _inv(mara_code).claimed_at
    assert spend.trial_limit_usd(mara, app.config) == 30.0
    for who, code in (("ben", ben_code), ("mara", mara_code)):
        _spend(_user(who).id, 31,
               _inv(code).claimed_at + timedelta(minutes=1))
        spend.enforce_user_spend_cap(_user(who).id, app.config,
                                     send_email=lambda **kw: None)
    _db.session.expire_all()
    assert not spend.user_is_capped(_user("ben"))
    assert spend.user_is_capped(_user("mara"))
    # An "alpha" plan (every new account while payments are off) the
    # same way as "pro".
    ben = _user("ben")
    ben.plan = "alpha"
    _db.session.commit()
    assert spend.cohort_free_since(ben) is None


def test_free_until_edited_later_reconciles_the_members_block(app):
    """The founder moves Free until: the members' stored block follows
    the free period's ceiling at once."""
    from backend.utils import spend
    cid, _code = _capped_member(app)
    mara = _user("mara")
    mara.subscription_trial_capped = True
    _db.session.commit()
    _client(app, "peter").put(f"/api/admin/cohorts/{cid}", json={
        "free_until": (date.today() - timedelta(days=1)).isoformat()})
    _db.session.expire_all()
    assert not _user("mara").subscription_trial_capped
    assert not spend.under_trial_ceiling(_user("mara"))


# ── Round 3 (Peter's notes of 1 December) ───────────────────────────────


def test_r3_the_private_part_and_the_question_reach_only_her_after_claim(app):
    """Round 3: the private part of the letter and the stored question
    go only to the invited account once it has accepted the invitation:
    not at the link (signed out, as someone else, as the founder, as the
    invited account before it accepts), not to another account's
    routes, not to another admin. The founder wrote them, and his own
    admin form shows them."""
    cid = _cohort(app)
    code = _invite_r3(app, cid)
    anon = app.test_client()

    def leaks(response):
        text = response.get_data(as_text=True)
        return PRIVATE_WORDS in text or QUESTION_WORDS in text

    r = anon.get(f"/api/invitation/{code}")
    assert r.get_json()["has_private"] is True and not leaks(r)
    for who in ("ben", "peter", "mara", "eve"):
        c = _client(app, who)
        assert not leaks(c.get(f"/api/invitation/{code}")), who
        assert not leaks(c.get("/api/cohort/me")), who
        assert not leaks(c.get("/api/dashboard/")), who
    # Mara before she accepts: no invitation of hers yet.
    assert _client(app, "mara").get("/api/cohort/me").get_json()[
        "invitation"] is None
    # Another admin: the founder's routes are not hers.
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    r = _client(app, "eve").get(f"/api/admin/cohorts/{cid}/invitations")
    assert r.status_code == 404 and not leaks(r)
    assert not leaks(_client(app, "eve").get("/api/admin/cohorts"))
    # The founder's own form: he wrote them.
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["letter_private"] == PRIVATE_LETTER
    assert row["first_question"] == QUESTION

    assert _claim(app, "mara", code).status_code == 200
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["letter_private"] == PRIVATE_LETTER
    assert me["code"] == code
    # The question itself stays out of every page: only that there is one.
    assert me["has_question"] is True
    assert QUESTION_WORDS not in json.dumps(me)
    # After the claim, still nobody else.
    for who in ("ben", "peter", "eve"):
        c = _client(app, who)
        assert not leaks(c.get(f"/api/invitation/{code}")), who
        assert not leaks(c.get("/api/cohort/me")), who
    assert not leaks(anon.get(f"/api/invitation/{code}"))
    # The interview's prompt never holds the question; the reflection's
    # does (her own thread).
    started = _start(app)
    text = _db.session.get(Node, started["interview_node_id"]).get_content()
    assert QUESTION_WORDS not in text and PRIVATE_WORDS in text
    # The founder never reads either thread.
    started = _client(app, "mara").post(
        "/api/cohort/reflection/start", json={"mode": "text"}).get_json()
    root = started["reflection_node_id"]
    assert QUESTION_WORDS in _db.session.get(Node, root).get_content()
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.set_content(f"This is private. {QUESTION}")
    opening.llm_task_status = "completed"
    _db.session.commit()
    answer = _answer(app, "mara", opening.id, REFLECTION_WORDS)
    _founder_cannot_read(app, [root, opening.id, answer], REFLECTION_WORDS)


def test_r3_the_placeholder_says_nothing_about_the_private_parts_length(app):
    cid = _cohort(app)
    short = _invite_r3(app, cid, handle="mara", private="Short.")
    long_ = _invite_r3(app, cid, handle="ben", private="Long. " * 2000)
    anon = app.test_client()
    a = anon.get(f"/api/invitation/{short}").get_json()
    b = anon.get(f"/api/invitation/{long_}").get_json()
    for body in (a, b):
        body.pop("for")
    assert a == b
    assert a["has_private"] is True
    # Without a private part: only that there is none.
    none = _invite_r3(app, cid, handle="chidi", private=None)
    assert anon.get(f"/api/invitation/{none}").get_json()[
        "has_private"] is False


def test_r3_the_reflection_opens_with_her_question_word_for_word(app):
    cid = _cohort(app)
    code = _invite_r3(app, cid)
    _claim(app, "mara", code)
    c = _client(app, "mara")
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 202, r.get_json()
    started = r.get_json()
    root = _db.session.get(Node, started["reflection_node_id"])
    mara = _user("mara")
    assert root.get_prompt_key() == "cohort_first_reflection"
    assert root.privacy_level == "private" and root.parent_id is None
    assert (root.user_id, root.human_owner_id) == (mara.id, mara.id)
    text = root.get_content()
    # Her own agentic prompt, then the reflection section, the question
    # word for word in the first-message instruction.
    assert "{user_profile}" in text
    assert "## This session is a first reflection" in text
    instruction = ch.reflection_opening_instruction(
        _db.session.get(Cohort, cid), _inv(code))
    assert QUESTION in instruction
    assert "word for word" in instruction
    assert "prepared for them from their public tweets" in instruction
    assert instruction in text
    assert "{first_message}" not in text and "{first_question}" not in text
    assert PRIVATE_WORDS in text
    opening = _db.session.get(Node, started["opening_node_id"])
    assert opening.parent_id == root.id and opening.node_type == "llm"
    assert started["open"]["text"] == (
        f"/node/{opening.id}?awaitLlm={opening.id}")
    inv = _inv(code)
    assert inv.reflection_node_id == root.id
    assert inv.reflection_started_at is not None
    assert ch.invitation_state(inv) == "reflection_started"
    # The interview begun shows over it.
    _start(app)
    assert ch.invitation_state(_inv(code)) == "interview_started"
    # Idempotent.
    again = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert again.status_code == 200
    assert again.get_json()["created"] is False
    assert Node.query.filter_by(parent_id=root.id).count() == 1
    from backend.utils.session_helpers import chain_has_agentic_prompt
    assert chain_has_agentic_prompt([root])
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["node_id"] == root.id
    assert me["reflection"]["tip_node_id"] == opening.id
    # The founder sees that it began, never what it holds.
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["reflection_started_at"] is not None
    assert not [k for k in row if "node" in k]
    # The prompt is listed for her, read-only.
    keys = {x["prompt_key"]: x for x in c.get(
        "/api/prompts/").get_json()["prompts"]}
    assert keys["cohort_first_reflection"]["editable"] is False


def test_r3_without_a_question_the_reflection_asks_the_default(app):
    cid = _cohort(app)
    code = _invite_r3(app, cid, question=None)
    _claim(app, "mara", code)
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["has_question"] is False
    started = _client(app, "mara").post(
        "/api/cohort/reflection/start", json={"mode": "text"}).get_json()
    text = _db.session.get(Node, started["reflection_node_id"]).get_content()
    assert ("reflect on what brought them into this moment in time, and "
            "what their expectations from, or hopes for, Loore are") in text
    assert "prepared for them from their public tweets" not in text


def test_r3_redactions_are_validated_merged_and_kept_off_markers():
    text = "# My report for Peter\n\n## How it is\n\nI fear X. I hope Y.\n- a list item\n"
    #       0         1         2           3         4         5
    # Overlapping and touching ranges merge; a range never covers a line
    # break, and a line's markers stay (the heading stays a heading).
    body = text.index("I fear")
    ranges = ch.normalize_redactions(text, [[body, body + 4],
                                            [body + 2, body + 8],
                                            [body + 8, body + 10]])
    assert ranges == [(body, body + 10)]
    whole = ch.normalize_redactions(text, [[0, len(text)]])
    red = ch.redacted_text(text, whole)
    assert red.split("\n")[0] == "# " + "█" * len("My report for Peter")
    assert red.split("\n")[2] == "## " + "█" * len("How it is")
    assert red.split("\n")[5] == "- " + "█" * len("a list item")
    assert red.count("\n") == text.count("\n")
    assert "fear" not in red and "█ " not in red   # spaces barred too
    # Ranges that do not fit the draft are refused, not clipped.
    for bad in ([[0, len(text) + 1]], [[5, 5]], [[-1, 3]], [[3, 1]],
                [["0", "3"]], [[0, 1, 2]], [[True, 3]], "0-3",
                [[0, 1]] * (ch.MAX_REDACTIONS + 1)):
        try:
            ch.normalize_redactions(text, bad)
        except ch.CohortError as e:
            assert e.code == "cohort_redaction_invalid"
        else:
            raise AssertionError(bad)
    # Only markers or a line break: nothing to black out.
    assert ch.normalize_redactions(text, [[0, 2]]) == []
    assert ch.normalize_redactions(text, [[21, 23]]) == []
    # What a model may read for the introduction: the report as sent,
    # bars marked, the free section left out.
    import types
    sent_text, body_chars = ch.report_parts_to_send(
        text, [(body, body + 10)], "FREE-FOR-PETER")
    inv = types.SimpleNamespace(report_sent_node_id=None,
                                report_sent_body_chars=body_chars)
    model = ch.intro_source_text(inv, Node(content=sent_text))
    assert "I fear X." not in model and "[redacted]I hope Y." in model
    assert "FREE-FOR-PETER" not in model and "Anything else" not in model
    barred, chars = ch.report_parts_to_send(
        text, ch.normalize_redactions(text, [[0, len(text)]]), "")
    inv.report_sent_body_chars = chars
    assert ch.intro_source_text(inv, Node(content=barred)) == ""


def test_r3_redaction_route_keeps_ranges_until_the_draft_changes(app):
    _code, _root, _nodes = _interviewed(app)
    rid = _report(app)["node_id"]
    text = _db.session.get(Node, rid).get_content()
    state = _redaction(app)
    assert state["text"] == text and state["ranges"] == []
    at = text.index("said")
    out = _redact(app, {"add": [at, at + 4]})["redaction"]
    assert out["ranges"] == [[at, at + 4]]
    assert out["version"] != state["version"]
    # Touching ranges merge; the whole list can be set (Restore).
    out = _redact(app, {"add": [at + 4, at + 5]})["redaction"]
    assert out["ranges"] == [[at, at + 5]]
    # A change made on another state is refused, with the state now.
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": state["version"], "add": [0, 2]})
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_report_changed"
    assert r.get_json()["redaction"]["ranges"] == [[at, at + 5]]
    # A range that does not fit is refused.
    _redact(app, {"add": [0, len(text) + 5]}, status=400)
    # Drafting again needs the confirm while redactions exist...
    c = _client(app, "mara")
    r = c.post("/api/cohort/report/draft", json={"regenerate": True})
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_redactions_exist"
    assert _redaction(app)["ranges"] == [[at, at + 5]]
    # ...and with it, the new draft comes without them.
    r = c.post("/api/cohort/report/draft",
               json={"regenerate": True, "discard_redactions": True,
                     "version": _redaction(app)["version"]})
    assert r.status_code == 202, r.get_json()
    state = _redaction(app)
    assert state["draft_node_id"] != rid and state["ranges"] == []
    # Redactions set, then the draft edited elsewhere: they no longer fit
    # it and go, and the page is told once.
    new_text = state["text"]
    _redact(app, {"add": [0, 5]})
    draft = _db.session.get(Node, state["draft_node_id"])
    r = c.put(f"/api/nodes/{draft.id}", json={
        "content": new_text + "\nMore.", "base_content": new_text})
    assert r.status_code == 200, r.get_json()
    state = _redaction(app)
    assert state["ranges"] == [] and state["cleared"] is True
    assert _redaction(app)["cleared"] is False
    # Restore everything.
    _redact(app, {"add": [2, 6]})
    assert _redact(app, {"ranges": []})["redaction"]["ranges"] == []


def test_r3_the_sent_report_is_barred_and_the_founder_never_gets_the_text(
        app):
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    # The heading line blacked out whole: still a heading.
    head = REDACTION_DRAFT.index("## How it is landing on me")
    _redact(app, {"add": [head, head + len("## How it is landing on me")]})
    _redact(app, {"free_text": "  FREE-WORDS, as I typed them.  "})
    free_id = _inv(_code).report_free_node_id
    r = _send(app)
    assert r.status_code == 200, r.get_json()
    sid = r.get_json()["report"]["sent_node_id"]
    sent = _db.session.get(Node, sid).get_content()
    bar = "█"
    expected = (REDACTION_DRAFT.replace(SECRET, bar * len(SECRET))
                .replace("## How it is landing on me",
                         "## " + bar * len("How it is landing on me"))
                .rstrip()
                + "\n\n## Anything else\n\n  FREE-WORDS, as I typed them.  ")
    assert sent == expected
    assert SECRET not in sent
    # The founder reads the sent node; the draft and the free section stay
    # hers alone, by every route he could try.
    assert _can_read(app, "peter", sid)
    peter = _client(app, "peter")
    assert SECRET not in peter.get(f"/api/nodes/{sid}").get_data(as_text=True)
    _founder_cannot_read(app, [rid, free_id], SECRET)
    for path in ("/api/circles/shared-with-me", "/api/updates",
                 f"/api/search?q={SECRET}", f"/api/nodes/{sid}/audience"):
        assert SECRET not in peter.get(path).get_data(as_text=True), path
    from backend.models import NodeVersion
    for v in NodeVersion.query.all():
        assert SECRET not in v.get_content()
    assert SECRET in _db.session.get(Node, rid).get_content()  # hers, kept


def test_r3_once_sent_the_redactions_and_free_section_are_frozen(app):
    """One-off (Peter, 2026-12-01): sent, the redactions and the free
    section are frozen, and the page has the sent text read-only."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)], "free_text": "FREE"})
    assert _send(app).status_code == 200
    inv = _inv(_code)
    frozen = (inv.report_redactions, inv.report_redaction_base,
              inv.report_free_node_id, inv.report_node_id)
    mara = _client(app, "mara")
    version = _redaction(app)["version"]
    for body in ({"version": version, "ranges": []},
                 {"version": version, "add": [0, 3]},
                 {"version": version, "free_text": "changed"}):
        r = mara.put("/api/cohort/report/redaction", json=body)
        assert r.status_code == 409 and r.get_json()["code"] == "cohort_report_sent"
    inv = _inv(_code)
    assert (inv.report_redactions, inv.report_redaction_base,
            inv.report_free_node_id, inv.report_node_id) == frozen
    assert _db.session.get(Node, inv.report_free_node_id).get_content() == "FREE"


def test_r3_delete_my_account_is_the_existing_scheduled_deletion(app):
    """"Delete my account and all my data" on the report page is the
    Account page's deletion: POST /api/account/delete, scheduled, with
    the grace period after which it is gone; the founder can no longer
    read what she sent."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    sid = _send(app).get_json()["report"]["sent_node_id"]
    assert _can_read(app, "peter", sid)
    mara_id = _user("mara").id
    r = _client(app, "mara").post("/api/account/delete",
                                  json={"confirm": "mara"})
    assert r.status_code == 202, r.get_json()
    from backend.utils.account_deletion import ACCOUNT_DELETION_GRACE_DAYS
    assert r.get_json()["status"] == "scheduled"
    assert r.get_json()["grace_days"] == ACCOUNT_DELETION_GRACE_DAYS == 30
    assert _db.session.get(User, mara_id).deleted_at is not None
    assert not _can_read(app, "peter", sid)


def test_r3_a_cohort_without_a_group_has_only_the_letter_and_reflection(app):
    cid = _cohort(app)
    p = _client(app, "peter")
    r = p.put(f"/api/admin/cohorts/{cid}", json={"offers_group": False})
    assert r.status_code == 200 and r.get_json()["cohort"][
        "offers_group"] is False
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "offers_group": "no"}).status_code == 400
    code = _invite_r3(app, cid)
    _claim(app, "mara", code)
    c = _client(app, "mara")
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["cohort"]["offers_group"] is False and me["booking_url"] is None
    user = c.get("/api/dashboard/").get_json()["user"]
    assert user["cohort"]["offers_group"] is False
    assert user["cohort"]["report_step_done"] is True
    for method, path in (("post", "/api/cohort/interview/start"),
                         ("post", "/api/cohort/report/draft"),
                         ("get", "/api/cohort/report/redaction"),
                         ("put", "/api/cohort/report/redaction"),
                         ("post", "/api/cohort/report/send"),
                         ("post", "/api/cohort/report/skip"),
                         ("post", "/api/cohort/intro/draft"),
                         ("get", "/api/cohort/intro")):
        r = getattr(c, method)(path, json={})
        assert r.status_code == 409, (path, r.get_json())
        assert r.get_json()["code"] == "cohort_no_group", path
    assert p.get("/api/cohort/page").get_json()["code"] == "cohort_no_group"
    iid = _inv(code).id
    for action in ("call_done", "admit"):
        r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/{action}")
        assert r.status_code == 409 and r.get_json()["code"] == "cohort_no_group"
    # The reflection is there, as for everyone.
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 202, r.get_json()


def test_r3_the_profile_banner_shows_after_a_first_session_until_seen(app):
    from backend.models import UserProfile
    cid = _cohort(app)
    code = _invite_r3(app, cid)
    _claim(app, "mara", code)
    c = _client(app, "mara")

    def fields():
        cohort = c.get("/api/dashboard/").get_json()["user"]["cohort"]
        return cohort["profile_seen"], cohort["profile_banner"]
    # No prepared profile: no banner, nothing to see.
    assert fields() == (True, False)
    _db.session.add(UserProfile(user_id=_user("mara").id,
                                content="Mara, a boat builder.",
                                generated_by="gpt-5", ai_usage="chat"))
    _db.session.commit()
    # Before her first reflection or interview: not yet.
    assert fields() == (False, False)
    c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert fields() == (False, True)
    # She opens her profile (or dismisses it): gone for good.
    r = c.post("/api/cohort/profile-seen")
    assert r.status_code == 200
    assert r.get_json() == {"profile_seen": True, "profile_banner": False}
    assert fields() == (True, False)
    _start(app)
    assert fields() == (True, False)
    # Accounts outside a cohort: no field at all.
    assert _client(app, "ben").get("/api/dashboard/").get_json()["user"][
        "cohort"] is None
    assert _client(app, "ben").post(
        "/api/cohort/profile-seen").status_code == 404


def test_r3_with_the_flag_off_the_new_routes_are_404(app):
    cid = _cohort(app)
    code = _invite_r3(app, cid)
    _claim(app, "mara", code)
    app.config["COHORT_V1"] = False
    c = _client(app, "mara")
    for method, path in (("post", "/api/cohort/reflection/start"),
                         ("get", "/api/cohort/report/redaction"),
                         ("put", "/api/cohort/report/redaction"),
                         ("post", "/api/cohort/profile-seen")):
        assert getattr(c, method)(path, json={}).status_code == 404, path
    assert app.test_client().get(f"/api/invitation/{code}").status_code == 404
    assert "cohort" not in c.get("/api/dashboard/").get_json()["user"]


def test_r3_the_founders_form_holds_the_three_parts_until_accepted(app):
    cid = _cohort(app)
    p = _client(app, "peter")
    r = p.put(f"/api/admin/cohorts/{cid}", json={
        "group_about": "Eight people, two calls."})
    assert r.get_json()["cohort"]["group_about"] == "Eight people, two calls."
    code = _invite_r3(app, cid)
    iid = _inv(code).id
    r = p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}", json={
        "letter_private": "Changed private part.", "first_question": ""})
    assert r.status_code == 200, r.get_json()
    row = r.get_json()["invitation"]
    assert row["letter"] == LETTER
    assert row["letter_private"] == "Changed private part."
    assert row["first_question"] is None
    r = p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}", json={
        "first_question": "Q" * 2001})
    assert r.status_code == 400
    _claim(app, "mara", code)
    r = p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}", json={
        "letter_private": "Too late."})
    assert r.status_code == 409
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["letter_private"] == "Changed private part."
    assert me["cohort"]["group_about"] == "Eight people, two calls."
    # The interview reads what the group is.
    text = _db.session.get(Node, _start(app)["interview_node_id"]
                           ).get_content()
    assert "Eight people, two calls." in text and "{group_about}" not in text


def test_r3_a_report_sent_in_an_earlier_round_still_reads_as_sent(app):
    """A local row from round 2: the draft itself was shared with the
    founder. It reads as sent, and nothing is sent again."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    from backend.routes.nodes import share_entry
    with app.test_request_context():
        share_entry(_db.session.get(Node, rid), _user("mara"), {
            "circle_ids": [], "circle_usernames": ["peter"]})
    inv = _inv(_code)
    inv.report_sent_at = datetime.utcnow()
    _db.session.commit()
    report = _client(app, "mara").get("/api/cohort/report").get_json()[
        "report"]
    assert report["shared_with_founder"] is True
    assert report["sent_node_id"] == rid
    assert _send(app).status_code == 409


def test_r3_the_introduction_reads_only_what_was_sent(app, _stubs):
    """Built from the report as sent, never the draft: also when the
    draft was edited later and its redactions no longer fit it."""
    cid, codes = _admitted_group(app)
    rid = _own_draft(app, codes["mara"], REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)],
                  "free_text": "FREE-FOR-PETER-ONLY"})
    assert _send(app).status_code == 200
    # Her draft edited elsewhere afterwards: its redactions no longer fit.
    draft = _db.session.get(Node, rid)
    r = _client(app, "mara").put(f"/api/nodes/{rid}", json={
        "content": REDACTION_DRAFT + "\nLater.",
        "base_content": draft.get_content()})
    assert r.status_code == 200
    assert ch.redactions_stale(_inv(codes["mara"]),
                               _db.session.get(Node, rid))
    r = _client(app, "mara").post("/api/cohort/intro/draft")
    assert r.status_code == 202, r.get_json()
    call = _stubs[-1]
    assert SECRET not in call["text"] and "[redacted]" in call["text"]
    assert "FREE-FOR-PETER-ONLY" not in call["text"]
    assert "Later." not in call["text"]
    assert OTHER in call["text"]
    assert "[redacted]" in call["system"]


def test_r3_stale_redactions_never_let_the_draft_out_unredacted(app):
    """Fail closed: redactions kept for another version of the draft stop
    Send, even with the version token of the state as it is now."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    draft = _db.session.get(Node, rid)
    assert _client(app, "mara").put(f"/api/nodes/{rid}", json={
        "content": REDACTION_DRAFT + "\nLater.",
        "base_content": draft.get_content()}).status_code == 200
    inv = _inv(_code)
    version = ch.redaction_version(inv, _db.session.get(Node, rid), None)
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": version})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_report_changed"
    assert _shared_ids(app, "peter") == []
    # While a new draft is being written, nothing is sent either.
    inv = _inv(_code)
    inv.report_redactions = None
    inv.report_task_status = ch.PENDING
    inv.report_task_started_at = datetime.utcnow()
    _db.session.commit()
    version = ch.redaction_version(inv, _db.session.get(Node, rid), None)
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": version})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_drafting"
    assert _shared_ids(app, "peter") == []


def test_r3_a_redaction_and_a_send_at_the_same_moment(app, monkeypatch):
    """Two requests on the same state at once: a redaction made in
    another window commits between Send's check and its write. Send is
    refused and nothing goes out; the redaction is kept."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    version = _redaction(app)["version"]
    at = REDACTION_DRAFT.index(SECRET)
    from backend.routes import cohort as routes
    real = routes.ch.redaction_token
    fired = []

    def other_window_first(rev, draft_version, free_version):
        value = real(rev, draft_version, free_version)
        if not fired:
            fired.append(True)
            r = _client(app, "mara").put("/api/cohort/report/redaction",
                                         json={"version": version,
                                               "add": [at, at + len(SECRET)]})
            assert r.status_code == 200, r.get_json()
        return value
    monkeypatch.setattr(routes.ch, "redaction_token", other_window_first)
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": version})
    monkeypatch.setattr(routes.ch, "redaction_token", real)
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_report_changed"
    assert r.get_json()["redaction"]["ranges"] == [[at, at + len(SECRET)]]
    assert _shared_ids(app, "peter") == []
    assert _inv(_code).report_sent_node_id is None
    # Sent on the state now, the word is a bar.
    r = _send(app)
    assert r.status_code == 200
    sent = _db.session.get(Node, r.get_json()["report"]["sent_node_id"])
    assert SECRET not in sent.get_content()


def test_r3_two_redaction_changes_at_the_same_moment(app, monkeypatch):
    """Of two changes made on the same state at once, one is kept and the
    other refused with the state now: neither is lost silently."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    version = _redaction(app)["version"]
    at = REDACTION_DRAFT.index(SECRET)
    other = REDACTION_DRAFT.index(OTHER)
    from backend.routes import cohort as routes
    real = routes.ch.claim_redaction_rev
    fired = []

    def other_window_first(inv, seen):
        if not fired:
            fired.append(True)
            CohortInvitation.query.filter_by(id=inv.id).update({
                CohortInvitation.report_redaction_rev: (seen or 0) + 1})
            _db.session.commit()
        return real(inv, seen)
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", other_window_first)
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": version, "add": [other, other + len(OTHER)]})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_report_changed"
    assert _redaction(app)["ranges"] == []
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", real)
    _redact(app, {"add": [at, at + len(SECRET)]})
    assert _redaction(app)["ranges"] == [[at, at + len(SECRET)]]


def test_r3_a_draft_replaced_since_the_page_loaded_is_never_sent(
        app, monkeypatch):
    """A new draft saved between the page's load and Send (with no
    redactions on the old one, the counter moves anyway), and a draft
    swapped between Send's first check and its claim: refused both
    times, nothing shared."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    seen = _redaction(app)["version"]
    # The draft task saves a new draft meanwhile.
    inv = _inv(_code)
    node = Node(user_id=_user("mara").id, human_owner_id=_user("mara").id,
                node_type="user", privacy_level="private", ai_usage="chat")
    node.set_content("# A new draft she has not read\n\nNEW-UNSEEN")
    _db.session.add(node)
    _db.session.flush()
    ch.replace_draft(inv, node.id)
    _db.session.commit()
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": seen})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_report_changed"
    assert _shared_ids(app, "peter") == []
    # Swapped between the check and the claim, without the counter.
    seen = _redaction(app)["version"]
    other = _own_draft(app, _code, "# Another\n\nSWAPPED-IN")
    _inv(_code).report_node_id = node.id
    _db.session.commit()
    from backend.routes import cohort as routes
    real = routes.ch.claim_redaction_rev

    def swap_first(inv, seen_rev):
        CohortInvitation.query.filter_by(id=inv.id).update(
            {CohortInvitation.report_node_id: other})
        _db.session.commit()
        return real(inv, seen_rev)
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", swap_first)
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": seen})
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", real)
    assert r.status_code == 409, r.get_json()
    assert _shared_ids(app, "peter") == []
    assert _inv(_code).report_sent_node_id is None


def test_r3_send_reads_redactions_strictly_or_refuses(app):
    """The send never falls back to "no redactions": a stored value that
    does not parse, that is empty, that no longer matches the draft, or
    that names another version of it stops Send."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    good = _inv(_code).report_redactions
    draft = _db.session.get(Node, rid)
    base = ch.draft_base(draft)
    for stored, stored_base in (("not json", base), ("[]", base),
                                ("[[0, 3, 4]]", base),
                                ('[["a", "b"]]', base),
                                # Over a line's markers: not as stored.
                                ("[[0, 3]]", base),
                                (good, f"{rid}:7"),
                                (None, f"{rid}:7")):
        inv = _inv(_code)
        inv.report_redactions = stored
        inv.report_redaction_base = stored_base
        _db.session.commit()
        version = ch.redaction_version(inv, draft, None)
        r = _client(app, "mara").post("/api/cohort/report/send",
                                      json={"version": version})
        assert r.status_code == 409, (stored, stored_base, r.get_json())
        assert r.get_json()["code"] == "cohort_report_changed"
        assert _shared_ids(app, "peter") == []
    # The strict reading itself.
    inv = _inv(_code)
    inv.report_redactions, inv.report_redaction_base = good, base
    _db.session.commit()
    ranges = ch.redactions_for_send(inv, draft, ch.draft_base(draft))
    assert ranges == [(at, at + len(SECRET))]
    # Ranges kept without the version they belong to, or a version kept
    # for another draft: refused even with nothing stored.
    for stored, stored_base in ((good, None), (None, f"{rid}:9")):
        inv.report_redactions, inv.report_redaction_base = stored, stored_base
        try:
            ch.redactions_for_send(inv, draft, ch.draft_base(draft))
        except ch.CohortError as e:
            assert e.code == "cohort_report_changed"
        else:
            raise AssertionError((stored, stored_base))
    inv.report_redactions, inv.report_redaction_base = good, base
    assert _send(app).status_code == 200


def test_r3_a_draft_or_free_section_deleted_since_the_page_loaded(app):
    """Deleted between the page's load and Send: refused, nothing shared;
    the page's state is put right (the deleted node forgotten)."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    _redact(app, {"free_text": "FREE-WORDS"})
    seen = _redaction(app)["version"]
    free_id = _inv(_code).report_free_node_id
    _db.session.get(Node, free_id).deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": seen})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_report_changed"
    assert r.get_json()["redaction"]["free_text"] == ""
    assert _shared_ids(app, "peter") == []
    assert _inv(_code).report_free_node_id is None
    # The draft deleted: the same.
    seen = _redaction(app)["version"]
    _db.session.get(Node, rid).deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": seen})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["redaction"]["text"] is None
    assert _shared_ids(app, "peter") == []
    assert _inv(_code).report_sent_node_id is None
    # Another account's node named as the draft is never read either.
    ben_node = _answer(app, "ben", None, "BEN-OWN-WORDS")
    inv = _inv(_code)
    inv.report_node_id = ben_node
    _db.session.commit()
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": _redaction(app)["version"]})
    assert "BEN-OWN-WORDS" not in r.get_data(as_text=True)
    assert _shared_ids(app, "peter") == []


def test_r3_a_redaction_racing_a_new_draft_is_refused(app, monkeypatch):
    """The draft task saves a new draft while a redaction is on its way:
    after the page loaded (the counter moved), or between the request's
    check and its claim. Refused both times, nothing kept on the wrong
    draft."""
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    seen = _redaction(app)["version"]
    at = REDACTION_DRAFT.index(SECRET)
    inv = _inv(_code)
    newer = _own_draft(app, _code, "# Newer draft\n\nNEWER-TEXT")
    inv = _inv(_code)
    ch.replace_draft(inv, newer)
    _db.session.commit()
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": seen, "add": [at, at + len(SECRET)]})
    assert r.status_code == 409, r.get_json()
    assert _inv(_code).report_redactions is None
    # Between the check and the claim.
    seen = _redaction(app)["version"]
    newest = _own_draft(app, _code, "# Newest draft\n\nNEWEST-TEXT")
    inv = _inv(_code)
    inv.report_node_id = newer
    _db.session.commit()
    from backend.routes import cohort as routes
    real = routes.ch.claim_redaction_rev

    def the_task_first(inv, seen_rev):
        CohortInvitation.query.filter_by(id=inv.id).update(
            {CohortInvitation.report_node_id: newest})
        _db.session.commit()
        return real(inv, seen_rev)
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", the_task_first)
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": seen, "add": [0, 5]})
    monkeypatch.setattr(routes.ch, "claim_redaction_rev", real)
    assert r.status_code == 409, r.get_json()
    assert _inv(_code).report_redactions is None


def test_r3_draft_again_needs_the_pages_state(app):
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    mara = _client(app, "mara")
    # Drafting again over redactions needs the page's state too.
    r = mara.post("/api/cohort/report/draft", json={
        "regenerate": True, "discard_redactions": True, "version": "0.x.-"})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_report_changed"
    assert _redaction(app)["ranges"] == [[at, at + len(SECRET)]]
    r = mara.post("/api/cohort/report/draft", json={
        "regenerate": True, "discard_redactions": True,
        "version": _redaction(app)["version"]})
    assert r.status_code == 202, r.get_json()
    assert _redaction(app)["ranges"] == []


def test_r3_only_me_from_the_entry_menu_always_works(app):
    """Narrowing access is never refused: there is no take-back of the
    cohort's own, and the person's ordinary edit to Only me works whatever
    became of the draft or the free section."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    _redact(app, {"free_text": "FREE"})
    sid = _send(app).get_json()["report"]["sent_node_id"]
    inv = _inv(_code)
    _db.session.get(Node, rid).deleted_at = datetime.utcnow()
    _db.session.get(Node, inv.report_free_node_id).deleted_at = (
        datetime.utcnow())
    inv.report_redaction_base = "999:9"
    _db.session.commit()
    sent = _db.session.get(Node, sid)
    r = _client(app, "mara").put(f"/api/nodes/{sid}", json={
        "content": sent.get_content(), "privacy_level": "private"})
    assert r.status_code == 200, r.get_json()
    assert not _can_read(app, "peter", sid)


def test_r3_the_introduction_is_dropped_when_the_report_is_set_to_only_me_meanwhile(
        app, monkeypatch):
    """The model is called with no lock held; the person sets the sent
    report to Only me (her entry menu) while it writes: the result is not
    saved."""
    cid, codes = _admitted_group(app)
    _own_draft(app, codes["mara"], "# My report\n\nMY-REPORT-TEXT")
    sid = _send(app).get_json()["report"]["sent_node_id"]

    def only_me_meanwhile(model_id, system, text, max_tokens, user_id):
        sent = _db.session.get(Node, sid)
        r = _client(app, "mara").put(f"/api/nodes/{sid}", json={
            "content": sent.get_content(), "privacy_level": "private"})
        assert r.status_code == 200
        return {"content": "I am Mara.", "input_tokens": 1,
                "output_tokens": 1}
    monkeypatch.setattr(cohort_tasks, "_call", only_me_meanwhile)
    nodes_before = Node.query.count()
    assert _client(app, "mara").post("/api/cohort/intro/draft"
                                     ).status_code == 202
    intro = _client(app, "mara").get("/api/cohort/intro").get_json()["intro"]
    assert intro["node_id"] is None and intro["task_status"] == "failed"
    assert Node.query.count() == nodes_before
    r = _client(app, "mara").post("/api/cohort/intro/draft")
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_no_report"


def test_r3_the_redaction_counter_only_grows(app):
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    inv = _inv(_code)
    inv.report_redaction_rev = 3
    _db.session.commit()
    # Another request moved it to 7; this one read 3.
    CohortInvitation.query.filter_by(id=inv.id).update(
        {CohortInvitation.report_redaction_rev: 7})
    _db.session.commit()
    from sqlalchemy.orm.attributes import set_committed_value
    set_committed_value(inv, "report_redaction_rev", 3)
    ch.bump_redaction_rev(inv)
    _db.session.commit()
    assert inv.report_redaction_rev == 8
    # The page's repair on load takes the lock and moves it on, never back.
    inv.report_redactions = "[[0,1]]"
    inv.report_redaction_base = "999:0"
    _db.session.commit()
    state = _redaction(app)
    assert state["cleared"] is True and state["ranges"] == []
    assert _inv(_code).report_redaction_rev == 9


def test_r3_what_is_stored_for_the_founder_is_redacted_already(app):
    """Peter's requirement, checked on the stored rows themselves (no read
    route in between): the entry the founder reads holds the bars in its
    stored text and has no version rows; the draft keeps her words, hers
    alone."""
    from backend.models import NodeVersion
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    for word in (SECRET, OTHER):
        at = REDACTION_DRAFT.index(word)
        _redact(app, {"add": [at, at + len(word)]})
    sid = _send(app).get_json()["report"]["sent_node_id"]

    def stored(node_id):
        return _db.session.query(Node.content).filter(
            Node.id == node_id).scalar()
    text = stored(sid)
    assert SECRET not in text and OTHER not in text and "█" in text
    assert NodeVersion.query.filter_by(node_id=sid).count() == 0
    assert _shared_ids(app, "peter") == [sid]
    assert SECRET in stored(rid) and OTHER in stored(rid)
    assert _db.session.get(Node, rid).privacy_level == "private"


def test_r3_the_draft_the_free_section_and_the_sent_report_are_stored_encrypted(
        app, monkeypatch, request):
    """With encryption on (a stand-in key service), the draft, the free
    section and the report as sent are stored as ciphertext: no plain
    copy in their rows."""
    import types
    from backend.utils import encryption

    class _Keys:
        def encrypt(self, request):
            return types.SimpleNamespace(ciphertext=b"w:" + request["plaintext"])

        def decrypt(self, request):
            return types.SimpleNamespace(plaintext=request["ciphertext"][2:])
    keys = _Keys()
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME",
                       "projects/t/locations/l/keyRings/r/cryptoKeys/k")
    monkeypatch.setattr(encryption, "_kms_encrypt", keys.encrypt)
    monkeypatch.setattr(encryption, "_kms_decrypt", keys.decrypt)

    def forget_keys():
        encryption._dek_cache.clear()
        del encryption._dek_cache_order[:]
    forget_keys()
    # The keys this test makes stay in this test, whatever happens in it.
    request.addfinalizer(forget_keys)
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)],
                  "free_text": "FREE-WORDS-STORED"})
    sid = _send(app).get_json()["report"]["sent_node_id"]
    free_id = _inv(_code).report_free_node_id

    def raw(node_id):
        return _db.session.query(Node.content).filter(
            Node.id == node_id).scalar()
    for node_id, plain in ((rid, SECRET), (rid, OTHER),
                           (free_id, "FREE-WORDS-STORED"), (sid, OTHER)):
        assert raw(node_id).startswith("ENC:"), node_id
        assert plain not in raw(node_id), node_id
    sent = _db.session.get(Node, sid).get_content()
    assert SECRET not in sent and "█" * len(SECRET) in sent
    assert "FREE-WORDS-STORED" in sent


def test_r3_redacting_everything_sends_only_bars(app):
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    _redact(app, {"ranges": [[0, len(REDACTION_DRAFT)]]})
    r = _send(app)
    assert r.status_code == 200, r.get_json()
    sent = _db.session.get(Node, r.get_json()["report"]["sent_node_id"]
                           ).get_content()
    assert set(sent) <= {"█", "\n", "#", " "}


def test_r3_redactions_dropped_by_an_edit_elsewhere_are_said_to_be_dropped(app):
    """Review, must fix: Mara blacks out a word, fixes a typo in the
    draft from her Log, and presses Send in the report tab still open.
    The refusal says the draft changed and that her bars went
    (``cleared``), from Send and from a change alike."""
    _code, _root, _nodes = _interviewed(app)
    rid = _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    seen = _redaction(app)["version"]
    draft = _db.session.get(Node, rid)
    fixed = REDACTION_DRAFT.replace("I sleep", "I sleeep")
    assert _client(app, "mara").put(f"/api/nodes/{rid}", json={
        "content": fixed, "base_content": draft.get_content()}).status_code == 200
    r = _client(app, "mara").post("/api/cohort/report/send",
                                  json={"version": seen})
    assert r.status_code == 409, r.get_json()
    body = r.get_json()
    assert body["code"] == "cohort_report_changed"
    assert body["error"] == ch.DRAFT_CHANGED
    assert body["redaction"]["cleared"] is True
    assert body["redaction"]["ranges"] == []
    assert _shared_ids(app, "peter") == []
    # The same through a change of the page's.
    _redact(app, {"add": [at, at + len(SECRET)]})
    seen = _redaction(app)["version"]
    draft = _db.session.get(Node, rid)
    assert _client(app, "mara").put(f"/api/nodes/{rid}", json={
        "content": fixed + "\nMore.", "base_content": draft.get_content()}
    ).status_code == 200
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": seen, "free_text": "x"})
    assert r.status_code == 409
    assert r.get_json()["error"] == ch.DRAFT_CHANGED
    assert r.get_json()["redaction"]["cleared"] is True
    # Without redactions to drop, the plain sentence.
    r = _client(app, "mara").put("/api/cohort/report/redaction", json={
        "version": "0.x.-", "free_text": "x"})
    assert r.get_json()["error"] == ch.REPORT_CHANGED
    assert r.get_json()["redaction"]["cleared"] is False


def test_r3_a_sent_reports_text_cant_be_changed_but_its_audience_can_be_narrowed(app):
    _code, _root, _nodes = _interviewed(app)
    _own_draft(app, _code, REDACTION_DRAFT)
    at = REDACTION_DRAFT.index(SECRET)
    _redact(app, {"add": [at, at + len(SECRET)]})
    sid = _send(app).get_json()["report"]["sent_node_id"]
    sent = _db.session.get(Node, sid)
    text = sent.get_content()
    mara = _client(app, "mara")
    r = mara.put(f"/api/nodes/{sid}", json={
        "content": text.replace("█" * len(SECRET), SECRET),
        "base_content": text})
    assert r.status_code == 409
    assert r.get_json() == {"error": "A sent report can't be changed.",
                            "code": "cohort_report_sent"}
    assert SECRET not in _client(app, "peter").get(
        f"/api/nodes/{sid}").get_data(as_text=True)
    # Narrowing stays hers: Only me with the text as it is, then delete.
    r = mara.put(f"/api/nodes/{sid}", json={
        "content": text, "privacy_level": "private"})
    assert r.status_code == 200, r.get_json()
    assert not _can_read(app, "peter", sid)
    # Her other entries are untouched by this.
    other = _answer(app, "mara", None, "an entry")
    assert mara.put(f"/api/nodes/{other}", json={
        "content": "an entry, changed"}).status_code == 200
    # With the flag off, edits are as before the experiment.
    app.config["COHORT_V1"] = False
    assert mara.put(f"/api/nodes/{sid}", json={
        "content": "changed with the flag off"}).status_code == 200
    app.config["COHORT_V1"] = True
    assert mara.delete(f"/api/nodes/{sid}").status_code == 200


def test_r3_a_shared_discussion_never_carries_the_cohort_prompt(app):
    """Review: "Share also the discussion" from the reflection carried the
    thread's prompt, which holds the private part of the letter and the
    question. The prompt stays hers; her words and Loore's replies go."""
    cid = _cohort(app)
    code = _invite_r3(app, cid)
    assert _claim(app, "mara", code).status_code == 200
    assert _claim(app, "ben", _invite(app, cid, handle="ben")).status_code == 200
    started = _client(app, "mara").post(
        "/api/cohort/reflection/start", json={"mode": "text"}).get_json()
    root = started["reflection_node_id"]
    opening = _db.session.get(Node, started["opening_node_id"])
    opening.set_content("This is private. What would you build?")
    opening.llm_task_status = "completed"
    _db.session.commit()
    a = _answer(app, "mara", opening.id, "MARA-SHARED-ANSWER")
    r = _client(app, "mara").put(f"/api/nodes/{a}/audience", json={
        "circle_ids": [], "circle_usernames": ["ben"], "share_path": True})
    assert r.status_code == 200, r.get_json()
    ben = _client(app, "ben")
    assert _can_read(app, "ben", a) and _can_read(app, "ben", opening.id)
    assert not _can_read(app, "ben", root)
    for nid in (a, opening.id):
        body = ben.get(f"/api/nodes/{nid}").get_data(as_text=True)
        assert PRIVATE_WORDS not in body and QUESTION_WORDS not in body, nid
    assert _db.session.get(Node, root).privacy_level == "private"
    # The interview's prompt likewise.
    iv = _start(app)
    iopen = _db.session.get(Node, iv["opening_node_id"])
    iopen.set_content("Hello.")
    iopen.llm_task_status = "completed"
    _db.session.commit()
    b = _answer(app, "mara", iopen.id, "interview answer")
    assert _client(app, "mara").put(f"/api/nodes/{b}/audience", json={
        "circle_ids": [], "circle_usernames": ["ben"],
        "share_path": True}).status_code == 200
    assert not _can_read(app, "ben", iv["interview_node_id"])
    assert PRIVATE_WORDS not in ben.get(f"/api/nodes/{b}").get_data(as_text=True)


def test_r3_the_introduction_never_reads_the_free_section(app, _stubs):
    """Review: the cut at the last "## Anything else" heading misplaced
    it when the free text held such a line. The length of the redacted
    draft is kept at Send and the introduction reads only that."""
    cid, codes = _admitted_group(app)
    _own_draft(app, codes["mara"], "# My report\n\nMY-REPORT-TEXT\n")
    _redact(app, {"free_text": "FOR-PETER-ONLY: x.\n\n## Anything else\n\nand more"})
    assert _send(app).status_code == 200
    inv = _inv(codes["mara"])
    assert inv.report_sent_body_chars == len("# My report\n\nMY-REPORT-TEXT")
    assert _client(app, "mara").post("/api/cohort/intro/draft").status_code == 202
    call = _stubs[-1]
    assert call["text"] == "# My report\n\nMY-REPORT-TEXT"
    assert "FOR-PETER-ONLY" not in call["text"] and "and more" not in call["text"]


def test_r3_a_question_with_braces_is_asked_word_for_word(app):
    cid = _cohort(app)
    code = _invite_r3(app, cid, question="What does {home} mean to you now?")
    _claim(app, "mara", code)
    started = _client(app, "mara").post(
        "/api/cohort/reflection/start", json={"mode": "text"}).get_json()
    text = _db.session.get(Node, started["reflection_node_id"]).get_content()
    assert "What does {home} mean to you now?" in text
    # A token the prompt layer would act on stays inert, nested and
    # unbalanced forms included, and the reply's filling expands nothing.
    from backend.utils import placeholders as ph
    for raw in ("{user_export?max_export_tokens=1&{}",
                "{user_export?max_export_tokens=1&{user_x}}"):
        code2 = _invite_r3(app, cid, handle="ben" if "{}" in raw else "chidi",
                           question=raw)
        who = "ben" if "{}" in raw else "chidi"
        _claim(app, who, code2)
        started = _client(app, who).post(
            "/api/cohort/reflection/start", json={"mode": "text"}).get_json()
        prompt = _db.session.get(Node, started["reflection_node_id"]).get_content()
        assert not ph.USER_EXPORT_PATTERN.search(prompt), raw
        filled = ph.fill_placeholders(prompt, {"{user_profile}": "PROFILE"},
                                      patterns=((ph.USER_EXPORT_PATTERN,
                                                 lambda _m: "SECRET-EXPORT"),))
        assert "SECRET-EXPORT" not in filled, raw
        assert raw in prompt.replace(ph.WORD_JOINER, ""), raw


def test_r3_a_number_opening_a_line_may_be_blacked_out_unless_it_numbers_a_list():
    text = "1985. The year my father left.\nHe never came back.\n\n1. one\n2. two\n"
    whole = ch.normalize_redactions(text, [[0, len(text)]])
    red = ch.redacted_text(text, whole)
    lines = red.split("\n")
    assert lines[0] == "█" * len("1985. The year my father left.")
    assert lines[3] == "1. \u2588\u2588\u2588" and lines[4] == "2. \u2588\u2588\u2588"
    # Items of a list separated by a blank line are still a list.
    spaced = "1. one\n\n2. two"
    assert ch.redacted_text(spaced, ch.normalize_redactions(
        spaced, [[0, len(spaced)]])) == "1. ███\n\n2. ███"
