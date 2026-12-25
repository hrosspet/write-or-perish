"""First letters (experiment, COHORT_V1): the letter page, the invited
person's own routes, the founder's routes, the letter page's preview
cards, and the rules they keep.

peter is an admin and the founder. mara's account is made by her
invitation (the admin whitelist's function, with the X lookup stubbed);
ben and chidi have X accounts already; eve has no X login. Through the
real routes: the private part reaches only the account that accepted the
invitation, the opening is the invitation's own (filled from the
cohort's template), someone else at a link waits on the waiting list,
the free period, and the private reflection nobody but its author reads.
In-memory SQLite, ENCRYPTION_DISABLED, the reply task stubbed: no model
is ever called.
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
    APICostLog, Cohort, CohortInvitation, FirstMessageDraft, Node, User,
    UserPrompt,
)
import backend.models as _real_backend_models    # noqa: E402
from backend.utils import cohort as ch  # noqa: E402

# The notice task module, without booting the app through
# backend.celery_app (the test_updates pattern).
_saved_glue = sys.modules.get("backend.celery_app")
sys.modules["backend.celery_app"] = MagicMock()
sys.modules.pop("backend.tasks.cohort_notices", None)
import backend.tasks.cohort_notices as cohort_tasks  # noqa: E402
if _saved_glue is None:
    sys.modules.pop("backend.celery_app", None)
else:
    sys.modules["backend.celery_app"] = _saved_glue

TEMPLATE = "Dear @[handle],\n\nI build Loore. [handle], read on."
LETTER = "I read your thread on {user_profile} and on tools."
X_IDS = {"mara": "900", "ben": "901", "chidi": "902", "dana": "903"}
PRIVATE_WORDS = "MARA-PRIVATE-PART"
PRIVATE_LETTER = f"You keep coming back to boats. {PRIVATE_WORDS}."
QUESTION_WORDS = "MARA-QUESTION"
QUESTION = f"What would you build if nobody watched? {QUESTION_WORDS}"
REFLECTION_WORDS = "MARA-REFLECTION-WORDS"
FIRST_MESSAGE = f"Welcome, Mara. No other user can read this. {QUESTION}"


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
    # The first message's requests are stubbed (fr_calls); the key only
    # says the provider is there.
    app.config["OPENAI_API_KEY"] = "sk-test"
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
        from backend.tests.session_ids import load_by_id
        return load_by_id(User.query.get, user_id)

    # The subscription gate, as the app installs it (#438).
    from backend.utils.subscriptions import block_accounts_without_subscription
    app.before_request(block_accounts_without_subscription)

    from backend.oauth import init_twitter_blueprint
    from backend.routes.admin import admin_bp
    from backend.routes.auth import auth_bp
    app.register_blueprint(auth_bp, url_prefix="/auth")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    init_twitter_blueprint(app)
    from backend.routes.cohort import (
        cohort_admin_bp, cohort_bp, invitation_bp)
    from backend.routes.letter_cards import letter_cards_bp
    from backend.routes.dashboard import dashboard_bp
    from backend.routes.nodes import nodes_bp
    from backend.routes.prompts import prompts_bp
    from backend.routes.search import search_bp
    from backend.routes.textmode import textmode_bp
    from backend.routes.updates import updates_bp
    app.register_blueprint(invitation_bp, url_prefix="/api/invitation")
    app.register_blueprint(cohort_bp, url_prefix="/api/cohort")
    app.register_blueprint(cohort_admin_bp, url_prefix="/api/admin/cohorts")
    app.register_blueprint(letter_cards_bp, url_prefix="/api/invitation")
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(prompts_bp, url_prefix="/api/prompts")
    app.register_blueprint(search_bp, url_prefix="/api")
    app.register_blueprint(textmode_bp, url_prefix="/api/textmode")
    app.register_blueprint(updates_bp, url_prefix="/api/updates")
    # The Account page's deletion (the fallback of the delete button under
    # a declined invitation) and saving references.
    from backend.routes.account_deletion import account_deletion_bp
    from backend.routes.external import external_bp
    app.register_blueprint(account_deletion_bp, url_prefix="/api/account")
    app.register_blueprint(external_bp, url_prefix="/api/external")
    # The free period that starts per person (#849).
    from backend.routes.free_period import free_period_bp
    app.register_blueprint(free_period_bp, url_prefix="/api/free-period")
    return app


@pytest.fixture
def app(tmp_path):
    _affected = lambda k: (  # noqa: E731
        k == "flask_login"
        or k.startswith("backend.routes")
        or k == "backend.models"
        or k == "backend.tasks.llm_completion"
        or k == "backend.tasks.cohort_notices"
    )
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}

    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    sys.modules["backend.tasks.llm_completion"] = _mock_llm_task_module
    sys.modules["backend.tasks.cohort_notices"] = cohort_tasks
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
        app.config["COHORT_V1"] = True
        # Invitations without a handle, as for trying it locally (the
        # rule has its own test with the setting off).
        app.config["COHORT_ALLOW_OPEN_INVITATIONS"] = True
        app.config["PAYMENTS_ENABLED"] = False
        app.config["LETTER_ASSETS_DIR"] = str(tmp_path / "letter-assets")
        yield app
        _db.session.remove()
        _db.drop_all()

    for k in [k for k in list(sys.modules) if _affected(k)]:
        del sys.modules[k]
    sys.modules.update(saved)


@pytest.fixture(autouse=True)
def _stubs(monkeypatch):
    """The X lookup answers from X_IDS; the notice task is recorded
    instead of queued."""
    from backend.utils import x_identity

    def resolve(handle, **kw):
        h = handle.lower()
        if h not in X_IDS:
            raise x_identity.XIdUnresolved("not-in-archive", "Not found.")
        return x_identity.ResolvedX(x_id=X_IDS[h], source="community-archive",
                                    username=handle, display_name=None)
    monkeypatch.setattr(x_identity, "resolve_x_id", resolve)
    queued = []
    monkeypatch.setattr(cohort_tasks, "notify_came_through",
                        MagicMock(delay=lambda uid: queued.append(uid)))
    return queued


class _Calls:
    """What the first reflection queued and asked (utils/first_reflection):
    speech runs, drafting requests, openings written at the press, and the
    model requests, answered with *answer*."""

    def __init__(self):
        self.tts, self.jobs, self.openings, self.model = [], [], [], []
        self.answer = "Welcome. This is yours alone. " + QUESTION


@pytest.fixture(autouse=True)
def fr_calls(monkeypatch):
    from backend.utils import first_reflection as fr
    calls = _Calls()

    def tts(node_id, user_id):
        calls.tts.append((node_id, user_id))
        return f"tts-{len(calls.tts)}"

    def model(model_id, messages, api_keys, user_id):
        calls.model.append({"model_id": model_id, "messages": messages,
                            "user_id": user_id})
        return {"content": calls.answer, "input_tokens": 1000,
                "output_tokens": 50, "total_tokens": 1050,
                "truncated": False}
    monkeypatch.setattr(fr, "_dispatch_tts", tts)
    monkeypatch.setattr(fr, "_dispatch_job", calls.jobs.append)
    monkeypatch.setattr(fr, "_dispatch_opening",
                        lambda iid, nid: calls.openings.append((iid, nid)))
    monkeypatch.setattr(fr, "_call_model", model)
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


def _cohort(app, free_until=None, about=TEMPLATE):
    r = _client(app, "peter").post("/api/admin/cohorts", json={
        "name": "December letters", "about": about, "founder_name": "Peter",
        "free_until": (free_until or date.today() + timedelta(days=14))
        .isoformat()})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["cohort"]["id"]


def _invite(app, cohort_id, handle="mara", letter=LETTER,
            private=PRIVATE_LETTER, question=QUESTION,
            first_message=FIRST_MESSAGE, **extra):
    body = {"letter": letter, **extra}
    if handle:
        body["x_handle"] = handle
    if private is not None:
        body["letter_private"] = private
    if question is not None:
        body["first_question"] = question
    # Every invitation needs a first message. ``first_message=None`` gives
    # a row without one, as rows from before that rule are: made with one,
    # then its thread removed and the text emptied, so the person's model
    # writes the opening at the press (first_reflection.run_opening).
    body["first_message"] = (FIRST_MESSAGE if first_message is None
                             else first_message)
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cohort_id}/invitations", json=body)
    assert r.status_code == 201, r.get_json()
    code = r.get_json()["link"].rsplit("/", 1)[1]
    if first_message is None:
        from backend.utils import first_reflection as _fr
        inv = CohortInvitation.query.filter_by(code=code).first()
        _fr.remove_thread(inv)
        inv.set_first_message(None)
        _db.session.commit()
    return code


def _claim(app, who, code):
    return _client(app, who).post("/api/cohort/claim", json={"code": code})


def _claim_by_date(app, who, code):
    """Accept as before #849: the account is offered no period of its own,
    so its cohort's Free until applies (D7)."""
    r = _claim(app, who, code)
    if r.status_code == 200:
        user = _user(who)
        user.free_period_source = None
        user.free_period_days = None
        _db.session.commit()
        ch.forget_cohort_cache()
        if user.id is not None:
            from backend.utils.spend import reconcile_trial_cap
            reconcile_trial_cap(user, app.config)
            _db.session.commit()
    return r


def _inv(code):
    return CohortInvitation.query.filter_by(code=code).first()


def _reflect(app, who="mara", mode="text"):
    r = _client(app, who).post("/api/cohort/reflection/start",
                               json={"mode": mode})
    assert r.status_code in (200, 202), r.get_json()
    return r.get_json()


def _answer(app, who, parent_id, text, ai_usage="chat"):
    r = _client(app, who).post("/api/nodes/", json={
        "content": text, "privacy_level": "private", "ai_usage": ai_usage,
        "parent_id": parent_id})
    assert r.status_code == 201, r.get_json()
    return r.get_json()["id"]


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
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/delete-account",
        json={"confirm": "mara"}).status_code == 404
    assert anon.get(f"/api/invitation/{code}/previews").status_code == 404
    assert anon.get(
        f"/api/invitation/{code}/assets/a.png").status_code == 404
    c = _client(app, "mara")
    for method, path in (("get", "/api/cohort/me"),
                         ("post", "/api/cohort/claim"),
                         ("post", "/api/cohort/reflection/start"),
                         ("post", "/api/cohort/profile-seen")):
        assert getattr(c, method)(path, json={"code": code}
                                  ).status_code == 404, path
    p = _client(app, "peter")
    assert p.get("/api/admin/cohorts").status_code == 404
    assert p.post("/api/admin/cohorts", json={"name": "x"}).status_code == 404
    # No hook: no free access, no prompt, no payload key.
    mara.plan = "free"
    _db.session.commit()
    assert mara.plan_set_by_hand is False
    keys = [x["prompt_key"] for x in
            c.get("/api/prompts/").get_json()["prompts"]]
    assert not [k for k in keys if k.startswith("cohort_")]
    assert "cohort" not in c.get("/api/dashboard/").get_json()["user"]


# ── The page at the link ────────────────────────────────────────────────

def test_the_letter_page_and_its_states(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    anon = app.test_client()
    assert anon.get("/api/invitation/nope").status_code == 404
    assert anon.get("/api/invitation/nope").get_json() == {"error": "Not found"}
    r = anon.get(f"/api/invitation/{code}")
    assert r.status_code == 200
    assert r.headers["X-Robots-Tag"] == "noindex, nofollow"
    assert r.headers["Cache-Control"] == "private, no-store"
    body = r.get_json()
    assert body["state"] == "open" and body["founder"] == "Peter"
    assert body["cohort"] == {"name": "December letters"}
    assert body["opening"] == "Dear @mara,\n\nI build Loore. mara, read on."
    assert body["letter"] == LETTER and body["for"] == "mara"
    assert body["has_private"] is True and body["viewer"] is None
    # The template itself is not served: only this invitation's opening.
    assert "[handle]" not in r.get_data(as_text=True)
    inv = _inv(code)
    first = inv.first_opened_at
    assert first is not None
    anon.get(f"/api/invitation/{code}")
    assert _inv(code).first_opened_at == first
    assert ch.invitation_state(inv) == "opened"

    # Once claimed, the letter is no longer served at the link.
    assert _claim(app, "mara", code).status_code == 200
    body = anon.get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "claimed"
    assert "letter" not in body and "opening" not in body
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["letter"] == LETTER and me["state"] == "claimed"
    assert me["opening"].startswith("Dear @mara,")
    # Declining needs the account that accepted it now.
    assert anon.post(f"/api/invitation/{code}/decline").status_code == 401
    assert _client(app, "ben").post(
        f"/api/invitation/{code}/decline").status_code == 403
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    assert anon.get(f"/api/invitation/{code}").get_json()["state"] == "declined"


def test_not_for_me_needs_the_invited_account_signed_in(app):
    """Peter, 2026-12-04: signed out, anyone holding the link could
    decline someone else's invitation. Only the invited account, signed
    in with X, declines it (before or after accepting it)."""
    cid = _cohort(app)
    code = _invite(app, cid, handle="chidi")
    anon = app.test_client()
    r = anon.post(f"/api/invitation/{code}/decline")
    assert r.status_code == 401
    assert r.get_json()["code"] == "cohort_sign_in_first"
    assert _inv(code).declined_at is None
    assert anon.get(f"/api/invitation/{code}").get_json()["state"] == "open"
    r = _client(app, "chidi").post(f"/api/invitation/{code}/decline")
    # chidi's account holds nothing of his own and has no email address:
    # the page's delete button deletes it at once.
    assert r.status_code == 200 and r.get_json() == {
        "state": "declined", "delete_at_once": True}
    assert ch.invitation_state(_inv(code)) == "declined"
    assert _claim(app, "chidi", code).status_code == 409


# ── The opening: the invitation's own, from the cohort's template ───────

def test_the_opening_is_filled_from_the_template_with_the_handle_as_typed(app):
    cid = _cohort(app)
    code = _invite(app, cid, handle="@Mara")
    inv = _inv(code)
    # Stored lowercased for matching; the opening keeps it as typed.
    assert inv.x_handle == "mara"
    assert inv.get_opening() == "Dear @Mara,\n\nI build Loore. Mara, read on."
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["opening"] == inv.get_opening()
    # An opening given with the invitation is used as it is.
    other = _invite(app, cid, handle="ben", opening="Dear Ben Example,")
    assert _inv(other).get_opening() == "Dear Ben Example,"
    # Without a handle (local testing) the token stays for him to edit.
    open_code = _invite(app, cid, handle=None)
    assert "[handle]" in _inv(open_code).get_opening()


def test_the_founder_edits_every_part_until_the_invitation_is_accepted(app):
    """The founder changes "@mara" to her name and edits the rest; a
    later change to the template changes no invitation made already; an
    emptied opening reads as the template again."""
    cid = _cohort(app)
    code = _invite(app, cid)
    iid = _inv(code).id
    p = _client(app, "peter")
    url = f"/api/admin/cohorts/{cid}/invitations/{iid}"
    r = p.put(url, json={"opening": "Dear Mara Example,\n\nA small edit.",
                         "letter_private": "Changed private part.",
                         "first_question": "Another question?"})
    assert r.status_code == 200, r.get_json()
    row = r.get_json()["invitation"]
    assert row["opening"] == "Dear Mara Example,\n\nA small edit."
    assert row["letter"] == LETTER
    assert row["letter_private"] == "Changed private part."
    assert row["first_question"] == "Another question?"
    # The question can't be emptied: every invitation has one.
    r = p.put(url, json={"first_question": ""})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_question_required"
    assert p.put(url, json={"first_question": "Q" * 2001}).status_code == 400
    # The template changes; this invitation keeps its own opening.
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "about": "Hello [handle], a new template."}).status_code == 200
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["opening"] == "Dear Mara Example,\n\nA small edit."
    # Emptied, the opening falls back to the template, filled.
    r = p.put(url, json={"opening": ""})
    assert r.get_json()["invitation"]["opening"] == (
        "Hello mara, a new template.")
    assert _inv(code).opening is None
    # A letter with no text left in any part is refused.
    assert p.put(f"/api/admin/cohorts/{cid}", json={"about": ""}
                 ).status_code == 200
    r = p.put(url, json={"letter": "", "letter_private": ""})
    assert r.status_code == 400
    assert _inv(code).get_letter() == LETTER
    # Accepted: the letter stays as she read it.
    assert p.put(url, json={"opening": "Dear Mara,"}).status_code == 200
    _claim(app, "mara", code)
    r = p.put(url, json={"letter_private": "Too late."})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_claimed"
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["opening"] == "Dear Mara,"
    assert me["letter_private"] == "Changed private part."


def test_every_part_of_the_letter_is_stored_encrypted(app, monkeypatch,
                                                      request):
    """With encryption on (a stand-in key service), the opening, the part
    for the person, the private part and the question are ciphertext in
    their row, and read back as written."""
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
        encryption._clear_dek_cache()
    forget_keys()
    request.addfinalizer(forget_keys)
    cid = _cohort(app)
    code = _invite(app, cid)
    row = _db.session.query(
        CohortInvitation.opening, CohortInvitation.letter,
        CohortInvitation.letter_private, CohortInvitation.first_question
    ).filter(CohortInvitation.code == code).one()
    for raw, plain in zip(row, ("Dear @mara", "thread on", PRIVATE_WORDS,
                                QUESTION_WORDS)):
        assert raw.startswith("ENC:") and plain not in raw, plain
    inv = _inv(code)
    assert inv.get_opening().startswith("Dear @mara,")
    assert inv.get_letter() == LETTER
    assert inv.get_letter_private() == PRIVATE_LETTER
    assert inv.get_first_question() == QUESTION


# ── Claiming ────────────────────────────────────────────────────────────

def test_the_invitation_makes_an_approved_account_for_the_handle(app):
    cid = _cohort(app)
    _invite(app, cid, handle="@Mara")
    mara = _user("mara")
    assert mara.twitter_id == X_IDS["mara"] and mara.approved is True
    inv = CohortInvitation.query.one()
    assert inv.x_handle == "mara" and inv.x_id == X_IDS["mara"]
    # The same handle twice in one cohort is refused; an existing account
    # is used as it is.
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "mara", "letter": "x",
                                         "first_question": QUESTION,
                                         "first_message": FIRST_MESSAGE})
    assert r.status_code == 409
    # An invitation needs the question and the first message of the
    # reflection.
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "ben", "letter": "x",
                                         "first_message": FIRST_MESSAGE})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_question_required"
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "ben", "letter": "x",
                                         "first_question": QUESTION})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_first_message_required"
    assert CohortInvitation.query.count() == 1
    _invite(app, cid, handle="ben")
    assert User.query.filter_by(username="ben").count() == 1
    # A handle nobody has: the whitelist's answer, nothing made.
    r = _client(app, "peter").post(f"/api/admin/cohorts/{cid}/invitations",
                                   json={"x_handle": "nobody", "letter": "x",
                                         "first_question": QUESTION,
                                         "first_message": FIRST_MESSAGE})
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
    assert r.status_code == 409   # the founder's own invitation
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


def test_an_invitation_accepted_once_is_claimed_without_its_account(app):
    """claimed_at alone makes it claimed."""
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


def test_an_invitation_needs_a_handle_unless_the_dev_setting_is_on(app):
    """Without a handle whoever opens the link first would accept it."""
    app.config["COHORT_ALLOW_OPEN_INVITATIONS"] = False
    cid = _cohort(app)
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations", json={"letter": "Hi"})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_handle_required"
    assert CohortInvitation.query.count() == 0
    _invite(app, cid, handle="mara")
    assert CohortInvitation.query.count() == 1


# ── The private part and the question ───────────────────────────────────

def _founder_cannot_read(app, node_ids, secret):
    p = _client(app, "peter")
    for nid in node_ids:
        assert p.get(f"/api/nodes/{nid}").status_code in (403, 404), nid
        assert p.get(f"/api/textmode/from-node/{nid}").status_code in (
            403, 404), nid
        assert p.post(f"/api/nodes/{nid}/llm", json={}).status_code in (
            403, 404), nid
        r = p.get(f"/api/nodes/{nid}/llm-status")
        assert r.status_code in (403, 404), nid
        assert secret not in r.get_data(as_text=True)
    assert secret not in p.get("/api/updates").get_data(as_text=True)
    r = p.get(f"/api/search?q={secret}")
    assert r.status_code == 200 and secret not in r.get_data(as_text=True)
    from backend.routes.export_data import build_user_export_content
    out = build_user_export_content(_user("peter"), filter_ai_usage=False)
    assert secret not in (out or "")
    # The founder's routes: states and his letter, no node, no text.
    cid = Cohort.query.one().id
    data = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()
    assert secret not in json.dumps(data)
    for row in data["invitations"]:
        assert not [k for k in row if "node" in k], row


def test_the_private_part_and_the_question_reach_only_her_after_claim(app):
    """The private part of the letter and the stored question go only to
    the invited account once it has accepted the invitation: not at the
    link (signed out, as someone else, as the founder, as the invited
    account before it accepts), not to another account's routes, not to
    another admin. The founder wrote them, and his own admin form shows
    them."""
    cid = _cohort(app)
    code = _invite(app, cid)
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
    assert _client(app, "mara").get("/api/cohort/me").get_json()[
        "invitation"] is None
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    r = _client(app, "eve").get(f"/api/admin/cohorts/{cid}/invitations")
    assert r.status_code == 404 and not leaks(r)
    assert not leaks(_client(app, "eve").get("/api/admin/cohorts"))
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
    for who in ("ben", "peter", "eve"):
        c = _client(app, who)
        assert not leaks(c.get(f"/api/invitation/{code}")), who
        assert not leaks(c.get("/api/cohort/me")), who
    assert not leaks(anon.get(f"/api/invitation/{code}"))
    # The founder never reads the reflection: the thread made ahead in her
    # account holds the private part (its prompt) and the question (the
    # first message), and once she accepted, his line says nothing of it.
    started = _reflect(app)
    root = started["reflection_node_id"]
    assert PRIVATE_WORDS in _db.session.get(Node, root).get_content()
    opening = _db.session.get(Node, _inv(code).reflection_reply_node_id)
    assert QUESTION_WORDS in opening.get_content()
    answer = _answer(app, "mara", opening.id, REFLECTION_WORDS)
    _founder_cannot_read(app, [root, opening.id, answer], REFLECTION_WORDS)
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["first_message"] is None and row["first_message_audio"] is None


def test_the_placeholder_says_nothing_about_the_private_parts_length(app):
    cid = _cohort(app, about="The same opening for everyone.")
    short = _invite(app, cid, handle="mara", private="Short.")
    long_ = _invite(app, cid, handle="ben", private="Long. " * 2000)
    anon = app.test_client()
    a = anon.get(f"/api/invitation/{short}").get_json()
    b = anon.get(f"/api/invitation/{long_}").get_json()
    for body in (a, b):
        body.pop("for")
    assert a == b
    assert a["has_private"] is True
    none = _invite(app, cid, handle="chidi", private=None)
    assert anon.get(f"/api/invitation/{none}").get_json()[
        "has_private"] is False


# ── The private reflection ──────────────────────────────────────────────

def _thread(code):
    inv = _inv(code)
    return (_db.session.get(Node, inv.reflection_node_id)
            if inv.reflection_node_id else None,
            _db.session.get(Node, inv.reflection_reply_node_id)
            if inv.reflection_reply_node_id else None)


def test_the_thread_is_made_in_her_account_when_the_invitation_is_made(
        app, fr_calls):
    """Peter, 2026-12-07: the prompt node of its own (no tools) and under
    it the first message as an AI reply, with its speech asked for at
    once, in the account the invitation made; no model request."""
    cid = _cohort(app)
    code = _invite(app, cid)
    root, reply = _thread(code)
    mara = _user("mara")
    assert root.get_prompt_key() == "cohort_first_reflection"
    assert root.privacy_level == "private" and root.parent_id is None
    assert (root.user_id, root.human_owner_id) == (mara.id, mara.id)
    text = root.get_content()
    # A prompt of its own, not her agentic one, the letter written for
    # her in it (braces made plain); profile and intentions for the
    # prompt layer; no instruction for the first message; the question,
    # which the model says once she is ready for it.
    assert text.startswith("Loore is a place where a person reflects")
    assert "{user_profile}" in text and "{user_intentions}" in text
    assert "I read your thread on (user_profile)" in text
    assert PRIVATE_WORDS in text
    assert "Write the first message" not in text
    assert QUESTION in text and "{first_question}" not in text
    assert "your next message is that question, word for word" in text
    assert "{founder_name}" not in text and "Peter" in text
    version = UserPrompt.query.filter_by(
        user_id=mara.id, prompt_key="cohort_first_reflection").one()
    assert version.generated_by == "cohort"
    # The first message, written, on the model her replies run on.
    assert reply.parent_id == root.id and reply.node_type == "llm"
    assert reply.get_content() == FIRST_MESSAGE
    assert reply.llm_task_status == "completed"
    assert reply.llm_model == "gpt-5" and reply.human_owner_id == mara.id
    assert reply.privacy_level == "private"
    assert fr_calls.tts == [(reply.id, mara.id)]
    assert reply.tts_task_status == "pending"
    assert fr_calls.model == []
    from backend.utils.session_helpers import (
        SESSION_PROMPT_KEYS, ancestors_have_prompt,
        attach_agentic_prompt_under, chain_has_agentic_prompt,
        chain_has_toolless_prompt)
    # No tools on any turn, and Voice / Text keep its prompt.
    assert not chain_has_agentic_prompt([root, reply])
    assert chain_has_toolless_prompt([root, reply])
    assert ancestors_have_prompt(reply, mara.id, SESSION_PROMPT_KEYS)
    assert attach_agentic_prompt_under(reply, mara.id, "textmode",
                                       "private", "chat") is None
    # The founder's line: his first message and its speech.
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["first_message"] == FIRST_MESSAGE
    assert row["first_message_audio"] == "making"
    assert not [k for k in row if "node" in k]
    # The first message is stored encrypted like the letter.
    assert _inv(code).get_first_message() == FIRST_MESSAGE


def test_the_press_opens_the_thread_with_no_request(app, fr_calls, monkeypatch):
    """Reflect in text / by voice: the thread made ahead opens at once,
    Voice plays the first message, Text shows it; no model request, no
    speech request. The first press marks the reflection begun."""
    cid = _cohort(app)
    code = _invite(app, cid)
    root, reply = _thread(code)
    _claim(app, "mara", code)
    c = _client(app, "mara")
    me = c.get("/api/cohort/me").get_json()["invitation"]
    # Made ahead, not begun: the letter page says "Reflect".
    assert me["reflection"]["node_id"] is None
    assert me["reflection"]["started_at"] is None
    assert ch.invitation_state(_inv(code)) == "claimed"
    tts_before = list(fr_calls.tts)
    r = c.post("/api/cohort/reflection/start", json={"mode": "voice"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["created"] is True
    assert body["reflection_node_id"] == root.id
    assert body["open"] == {
        "voice": f"/voice?resume={reply.id}&parent={reply.id}",
        "text": f"/node/{reply.id}"}
    assert fr_calls.model == [] and fr_calls.tts == tts_before
    assert fr_calls.openings == []
    _mock_llm_task_module.generate_llm_response.delay.assert_not_called()
    inv = _inv(code)
    assert inv.reflection_started_at is not None
    assert ch.invitation_state(inv) == "reflection_started"
    assert Node.query.filter_by(parent_id=root.id).count() == 1
    again = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert again.status_code == 200
    assert again.get_json()["created"] is False
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["node_id"] == root.id
    assert me["reflection"]["tip_node_id"] == reply.id
    assert me["reflection"]["tip_is_opening"] is True
    # Continue plays the first message again until she answers.
    assert me["reflection"]["open"]["voice"] == (
        f"/voice?resume={reply.id}&parent={reply.id}")
    answer = _answer(app, "mara", reply.id, "My answer.")
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["tip_node_id"] == answer
    assert me["reflection"]["open"]["voice"] == f"/voice?parent={answer}"
    # Loore's reply to it (the question, say): she comes back later and
    # Voice plays that reply again, the record button beside it; a reply
    # still being written is waited for.
    asked = Node(user_id=reply.user_id, parent_id=answer,
                 human_owner_id=_user("mara").id, node_type="llm",
                 llm_model=reply.llm_model, llm_task_status="processing",
                 privacy_level="private", ai_usage="chat")
    asked.set_content("")
    _db.session.add(asked)
    _db.session.commit()
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["open"] == {
        "text": f"/node/{asked.id}?awaitLlm={asked.id}",
        "voice": f"/voice?resume={asked.id}&parent={asked.id}"}
    asked.llm_task_status = "completed"
    asked.set_content("What would you build?")
    _db.session.commit()
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["open"] == {
        "text": f"/node/{asked.id}",
        "voice": f"/voice?resume={asked.id}&parent={asked.id}"}
    # A glean's reply is never read aloud: Voice opens at the record
    # button under it.
    monkeypatch.setattr("backend.utils.ca_feed.is_read_reply",
                        lambda node: node.id == asked.id)
    me = c.get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["open"]["voice"] == f"/voice?parent={asked.id}"
    # The founder sees that it began, never what it holds.
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["reflection_started_at"] is not None
    assert row["state"] == "reflection_started"
    assert not [k for k in row if "node" in k]


def test_without_a_first_message_her_own_model_writes_it_at_the_press(
        app, fr_calls):
    """No first message stored: nothing is made ahead, and at the press
    the person's own model writes it into the reply the pages wait for,
    on her account, with the drafting instruction (the question word for
    word, or the default)."""
    from backend.utils import first_reflection as fr
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    assert _thread(code) == (None, None)
    del fr_calls.tts[:]     # the helper's own invitation had one
    _claim(app, "mara", code)
    assert fr_calls.tts == []
    assert _thread(code) == (None, None)
    started = _reflect(app)
    assert started["created"] is True
    root = _db.session.get(Node, started["reflection_node_id"])
    opening = _db.session.get(Node, started["opening_node_id"])
    assert opening.parent_id == root.id and opening.llm_task_status == "pending"
    assert started["open"]["text"] == (
        f"/node/{opening.id}?awaitLlm={opening.id}")
    assert started["open"]["voice"] == (
        f"/voice?resume={opening.id}&parent={opening.id}")
    inv = _inv(code)
    assert fr_calls.openings == [(inv.id, opening.id)]
    _mock_llm_task_module.generate_llm_response.delay.assert_not_called()
    assert fr.run_opening(inv.id, opening.id) == "done"
    opening = _db.session.get(Node, opening.id)
    assert opening.llm_task_status == "completed"
    assert opening.get_content() == fr_calls.answer
    sent = fr_calls.model[-1]
    assert sent["model_id"] == "gpt-5" and sent["user_id"] == _user("mara").id
    system, instruction = sent["messages"]
    assert system["role"] == "system" and PRIVATE_WORDS in system["content"]
    assert "{user_profile}" not in system["content"]
    assert instruction["content"].startswith(
        "Write the first message of this conversation.")
    # The first message asks whether she is ready; the question is in the
    # prompt, not in the instruction.
    assert QUESTION_WORDS not in instruction["content"]
    assert QUESTION in system["content"]
    assert "asking whether they are ready" in instruction["content"]
    assert "(the word is \"tweets\")" in instruction["content"]
    cost = APICostLog.query.filter_by(request_type="cohort_first_message").one()
    assert cost.user_id == _user("mara").id
    # Without a question: the same, without the sentence about tweets.
    assert ("asking whether they are ready"
            in fr.drafting_instruction("Peter", ""))
    assert "public tweets" not in fr.drafting_instruction("Peter", "")


def test_the_opening_written_at_the_press_reads_her_edited_prompt(
        app, fr_calls):
    """The first message her model writes at the press has the thread's
    prompt as its system prompt: her edit when she made one (Peter,
    2026-12-18: the user's edit wins), not the founder's text."""
    from backend.utils import first_reflection as fr
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    _claim(app, "mara", code)
    r = _client(app, "mara").put(
        "/api/prompts/cohort_first_reflection",
        json={"content": "Her own words. {user_profile}"})
    assert r.status_code == 200, r.get_json()
    started = _reflect(app)
    root = _db.session.get(Node, started["reflection_node_id"])
    assert root.get_content() == "Her own words. {user_profile}"
    assert fr.run_opening(_inv(code).id, started["opening_node_id"]) == "done"
    system, _instruction = fr_calls.model[-1]["messages"]
    assert system["content"].startswith("Her own words.")
    assert PRIVATE_WORDS not in system["content"]
    assert "{user_profile}" not in system["content"]


def test_no_opening_is_drafted_from_a_prompt_kept_away_from_ai(
        app, fr_calls):
    """Nothing marked AI usage None reaches a model: the opening written at
    the press reads the thread's prompt node right before the request,
    and when she set it (or the reply) to None since the press, or the
    prompt node is gone, the reply fails and no request is sent, with no
    other prompt in its place."""
    from backend.utils import first_reflection as fr
    from backend.utils.llm_nodes import REPLY_REFUSED_MESSAGE
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    _claim(app, "mara", code)
    started = _reflect(app)
    root = _db.session.get(Node, started["reflection_node_id"])
    iid, oid = _inv(code).id, started["opening_node_id"]
    r = _client(app, "mara").put(f"/api/nodes/{root.id}", json={
        "content": root.get_content(), "privacy_level": "private",
        "ai_usage": "none"})
    assert r.status_code == 200, r.get_json()
    assert fr.run_opening(iid, oid) == "refused"
    assert fr_calls.model == []
    opening = _db.session.get(Node, oid)
    assert opening.llm_task_status == "failed"
    assert opening.llm_task_error == REPLY_REFUSED_MESSAGE
    # The reply itself kept away from AI: the same.
    root = _db.session.get(Node, root.id)
    root.ai_usage = "chat"
    opening.ai_usage = "none"
    opening.llm_task_status = "pending"
    _db.session.commit()
    assert fr.run_opening(iid, oid) == "refused"
    assert fr_calls.model == []
    # The prompt node gone: nothing is sent either.
    opening = _db.session.get(Node, oid)
    opening.ai_usage = "chat"
    opening.llm_task_status = "pending"
    _db.session.get(Node, root.id).deleted_at = datetime.utcnow()
    _db.session.commit()
    assert fr.run_opening(iid, oid) == "gone"
    assert fr_calls.model == []
    assert _db.session.get(Node, oid).llm_task_status == "failed"


def test_a_failed_opening_is_asked_for_again(app, fr_calls):
    """The letter page's Try again: a first message that did not come is
    written again under the same prompt; GET /me says why."""
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    _claim(app, "mara", code)
    started = _reflect(app)
    root = started["reflection_node_id"]
    failed = _db.session.get(Node, started["opening_node_id"])
    failed.llm_task_status = "failed"
    failed.llm_task_error = "The model's provider did not answer."
    _db.session.commit()
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["reflection"]["tip_status"] == "failed"
    assert me["reflection"]["tip_is_opening"] is True
    assert me["reflection"]["tip_error"] == "The model's provider did not answer."
    again = _reflect(app)
    assert again["created"] is False and again["opening_node_id"] is not None
    assert again["opening_node_id"] != failed.id
    assert _db.session.get(Node, again["opening_node_id"]).parent_id == root
    assert fr_calls.openings[-1][1] == again["opening_node_id"]


def test_the_reflection_needs_ai_and_a_live_invitation(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    c = _client(app, "mara")
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 404 and r.get_json()["code"] == "cohort_none"
    _claim(app, "mara", code)
    assert c.post("/api/cohort/reflection/start",
                  json={"mode": "video"}).status_code == 400
    mara = _user("mara")
    mara.default_ai_usage = "none"
    _db.session.commit()
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 403 and r.get_json()["code"] == "ai_usage_none"
    mara = _user("mara")
    mara.default_ai_usage = "chat"
    _db.session.commit()
    _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    r = c.post("/api/cohort/reflection/start", json={"mode": "text"})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_not_open"


def test_who_can_read_the_reflection_is_said_as_the_privacy_policy_says_it():
    """No other user can read it, and the founder doesn't: never that
    nobody, or the founder, could (the Privacy Policy: the server
    decrypts, and the rule that nobody reads rests on trust)."""
    from backend.utils import first_reflection as fr
    prompt = ch.reflection_prompt_text("Peter", "A letter.", "")
    assert ("It is theirs: no other user can read it, and Peter doesn't "
            "read it.") in prompt
    assert ("They are encrypted, but not end to end: Loore's server "
            "decrypts them") in prompt
    assert "the rule is that nobody reads users' content" in prompt
    for question in (QUESTION, ""):
        assert ("(no other user can read it, and Peter doesn't read it)"
                in fr.drafting_instruction("Peter", question))
    for text in (prompt, fr.drafting_instruction("Peter", QUESTION)):
        assert "cannot read it" not in text
        assert "nobody else can read" not in text


def test_a_question_with_braces_is_asked_word_for_word(app, fr_calls):
    """The drafting request asks the question as written; the first
    message in the thread keeps its braces, every token the prompt layer
    would act on made inert, so the reply's filling expands nothing."""
    from backend.utils import first_reflection as fr
    from backend.utils import placeholders as ph
    # The question is in the prompt with its braces made plain, so the
    # prompt layer expands nothing in it; never in the instruction.
    assert "{home}" not in fr.drafting_instruction(
        "Peter", "What does {home} mean to you now?")
    assert "What does (home) mean to you now?" in ch.reflection_prompt_text(
        "Peter", "A letter.", "What does {home} mean to you now?")
    assert ch.DEFAULT_FIRST_QUESTION in ch.reflection_prompt_text(
        "Peter", "A letter.", "  ")
    cid = _cohort(app)
    for who, raw in (("mara", "{user_export?max_export_tokens=1&{}"),
                     ("ben", "{user_export?max_export_tokens=1&{user_x}}")):
        code = _invite(app, cid, handle=who, question=raw,
                       first_message=f"Welcome. {raw}")
        _root, reply = _thread(code)
        text = reply.get_content()
        assert not ph.USER_EXPORT_PATTERN.search(text), raw
        filled = ph.fill_placeholders(text, {"{user_profile}": "PROFILE"},
                                      patterns=((ph.USER_EXPORT_PATTERN,
                                                 lambda _m: "SECRET-EXPORT"),))
        assert "SECRET-EXPORT" not in filled, raw
        assert raw in text.replace(ph.WORD_JOINER, ""), raw
        # The founder's own text stays as he wrote it.
        assert _inv(code).get_first_message() == f"Welcome. {raw}"


def test_not_for_me_removes_the_thread_unless_she_wrote_in_it(app, fr_calls):
    """Peter, 2026-12-07: "Not for me" deletes the prompt node, the reply
    and the speech for good while the thread holds nothing of hers; Reopen
    makes them again; after she answered, nothing of hers goes."""
    cid = _cohort(app)
    code = _invite(app, cid)
    root, reply = _thread(code)
    root_id, reply_id = root.id, reply.id
    mara = _user("mara")
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(Node, root_id) is None
    assert _db.session.get(Node, reply_id) is None
    assert UserPrompt.query.filter_by(
        user_id=mara.id, prompt_key="cohort_first_reflection").count() == 0
    assert _thread(code) == (None, None)
    iid = _inv(code).id
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 200
    root, reply = _thread(code)
    assert root is not None and reply.get_content() == FIRST_MESSAGE
    assert fr_calls.tts[-1] == (reply.id, mara.id)
    # She accepts, opens it and answers; then Not for me keeps it all.
    _claim(app, "mara", code)
    _reflect(app)
    answer = _answer(app, "mara", reply.id, REFLECTION_WORDS)
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    _db.session.expire_all()
    assert _db.session.get(Node, root.id) is not None
    assert _db.session.get(Node, reply.id) is not None
    assert _db.session.get(Node, answer) is not None


def test_an_edit_before_acceptance_makes_the_thread_again(app, fr_calls):
    """The founder edits the first message or the letter: the reply's
    text and speech are made again; an edit of the question alone changes
    no thread; an emptied first message removes it; after acceptance
    nothing is editable."""
    cid = _cohort(app)
    code = _invite(app, cid)
    iid = _inv(code).id
    url = f"/api/admin/cohorts/{cid}/invitations/{iid}"
    p = _client(app, "peter")
    _root, first = _thread(code)
    r = p.put(url, json={"first_question": "Another question?"})
    assert r.status_code == 200
    assert _thread(code)[1].id == first.id
    tts = len(fr_calls.tts)
    r = p.put(url, json={"first_message": "Hello again. Another question?"})
    assert r.status_code == 200
    root, reply = _thread(code)
    # (sqlite may give the new rows the old ids)
    assert reply.get_content() == "Hello again. Another question?"
    assert len(fr_calls.tts) == tts + 1 and fr_calls.tts[-1][0] == reply.id
    assert r.get_json()["invitation"]["first_message"] == (
        "Hello again. Another question?")
    assert Node.query.filter_by(node_type="llm").count() == 1
    r = p.put(url, json={"letter": "A new letter for you."})
    new_root, _reply = _thread(code)
    assert "A new letter for you." in new_root.get_content()
    assert UserPrompt.query.filter_by(
        prompt_key="cohort_first_reflection").count() == 1
    # It can't be emptied: every invitation has one.
    r = p.put(url, json={"first_message": "  "})
    assert r.status_code == 400
    assert r.get_json()["code"] == "cohort_first_message_required"
    assert _thread(code)[1] is not None
    assert p.put(url, json={"first_message": "Back."}).status_code == 200
    assert _thread(code)[1].get_content() == "Back."
    assert p.put(url, json={"first_message": "x" * 4001}).status_code == 400
    _claim(app, "mara", code)
    r = p.put(url, json={"first_message": "Too late."})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_claimed"


def test_close_before_acceptance_removes_the_thread(app, fr_calls):
    cid = _cohort(app)
    code = _invite(app, cid)
    root, reply = _thread(code)
    ids = (root.id, reply.id)
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    assert r.status_code == 200
    _db.session.expire_all()
    assert [_db.session.get(Node, i) for i in ids] == [None, None]
    # After acceptance, Close leaves her thread as it is.
    code = _invite(app, cid, handle="chidi")
    _claim(app, "chidi", code)
    root, reply = _thread(code)
    _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    _db.session.expire_all()
    assert _db.session.get(Node, root.id) is not None


def test_without_an_account_at_submit_the_thread_is_made_at_acceptance(
        app, fr_calls):
    """An invitation with no account to make the thread in (no handle,
    local testing): it is made when an account accepts it, its speech
    asked for then, not at the press."""
    cid = _cohort(app)
    code = _invite(app, cid, handle=None)
    assert _thread(code) == (None, None) and fr_calls.tts == []
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["first_message"] == FIRST_MESSAGE
    assert row["first_message_audio"] is None
    assert _claim(app, "eve", code).status_code == 200
    root, reply = _thread(code)
    eve = _user("eve")
    assert root.user_id == eve.id and reply.human_owner_id == eve.id
    assert fr_calls.tts == [(reply.id, eve.id)]


def test_the_founders_line_says_when_the_audio_is_missing(app, fr_calls):
    cid = _cohort(app)
    code = _invite(app, cid)
    iid = _inv(code).id
    p = _client(app, "peter")
    _root, reply = _thread(code)

    def audio():
        return p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
            "invitations"][0]["first_message_audio"]
    assert audio() == "making"
    reply.tts_task_status = "failed"
    _db.session.commit()
    assert audio() == "missing"
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}"
               "/first-message/audio")
    assert r.status_code == 200
    assert r.get_json()["invitation"]["first_message_audio"] == "making"
    assert len(fr_calls.tts) == 2 and fr_calls.tts[-1][0] == reply.id
    reply = _db.session.get(Node, reply.id)
    reply.audio_tts_url = "/media/user/1/node/2/tts.mp3"
    _db.session.commit()
    assert audio() == "ready"
    # A press with the speech missing still opens the thread: Voice asks
    # for it then (POST /nodes/<id>/tts), nothing is asked here.
    reply.audio_tts_url = None
    reply.tts_task_status = "failed"
    _db.session.commit()
    tts = len(fr_calls.tts)
    _claim(app, "mara", code)
    assert len(fr_calls.tts) == tts + 1   # asked for again at acceptance
    started = _reflect(app, mode="voice")
    assert started["open"]["voice"].startswith(f"/voice?resume={reply.id}")
    assert len(fr_calls.tts) == tts + 1
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}"
               "/first-message/audio")
    assert r.status_code == 409


def test_draft_it_runs_on_her_model_for_an_account_nobody_uses(
        app, fr_calls):
    """The founder's "Draft it": one request on the invited person's own
    model, at her account's cost, with the thread's prompt (her profile
    and intentions filled in) and the drafting instruction; only for an
    account nobody uses; the founder reads the result."""
    from backend.models import UserArtifact, UserProfile
    from backend.utils import first_reflection as fr
    app.config["OPENAI_API_KEY"] = "sk-test"
    cid = _cohort(app)
    p = _client(app, "peter")
    url = f"/api/admin/cohorts/{cid}/first-message"
    # Before the invitation there is no account for her handle.
    r = p.post(url, json={"x_handle": "mara", "letter": "Hi"})
    assert r.status_code == 409
    assert r.get_json()["code"] == "first_message_no_account"
    code = _invite(app, cid, first_message=None)
    mara = _user("mara")
    _db.session.add(UserProfile(
        user_id=mara.id, generated_by="gpt-5", ai_usage="chat",
        content="### SURFACE MAP\nPROFILE-OF-MARA\n\n### SHADOW MAP\nHERS"))
    intentions = UserArtifact(user_id=mara.id, kind="intentions",
                              title="Intentions", generated_by="gpt-5",
                              ai_usage="chat")
    intentions.set_content("INTENTIONS-OF-MARA")
    _db.session.add(intentions)
    _db.session.commit()
    iid = _inv(code).id
    r = p.post(url, json={"invitation_id": iid,
                          "first_question": "What now?"})
    assert r.status_code == 202, r.get_json()
    job = r.get_json()["job"]
    assert job["state"] == "drafting" and job["model"] == "gpt-5"
    assert fr_calls.jobs == [job["id"]]
    assert fr.run_job(job["id"]) == "done"
    r = p.get(f"{url}/{job['id']}")
    assert r.status_code == 200
    done = r.get_json()["job"]
    assert done["state"] == "done" and done["text"] == fr_calls.answer
    sent = fr_calls.model[-1]
    system, instruction = sent["messages"]
    assert "PROFILE-OF-MARA" in system["content"]
    assert "INTENTIONS-OF-MARA" in system["content"]
    assert PRIVATE_WORDS in system["content"]
    assert "What now?" in system["content"]
    assert "What now?" not in instruction["content"]
    cost = APICostLog.query.filter_by(request_type="cohort_first_message").one()
    assert cost.user_id == mara.id
    # Nothing is saved on the invitation until he saves the field.
    assert _inv(code).first_message is None
    # Another admin's cohort, or another cohort's request: 404.
    assert p.get(f"/api/admin/cohorts/{cid}/first-message/999").status_code == 404
    # Someone uses ben's account: nothing reads it.
    code_b = _invite(app, cid, handle="ben", first_message=None)
    r = p.post(url, json={"invitation_id": _inv(code_b).id})
    assert r.status_code == 409 and r.get_json()["code"] == "first_message_used"
    # No AI, and another provider's model with no key here: refused.
    mara.default_ai_usage = "none"
    _db.session.commit()
    r = p.post(url, json={"invitation_id": iid})
    assert r.status_code == 409
    mara.default_ai_usage = "chat"
    mara.preferred_model = "claude-x"
    _db.session.commit()
    r = p.post(url, json={"invitation_id": iid})
    assert r.status_code == 409
    assert r.get_json()["code"] == "first_message_no_model"
    # The thread made ahead is not a sign of a person.
    mara.preferred_model = None
    _db.session.commit()
    assert p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}",
                 json={"first_message": "Hello."}).status_code == 200
    assert _thread(code)[1] is not None
    assert p.post(url, json={"invitation_id": iid}).status_code == 202
    assert FirstMessageDraft.query.count() == 1   # the newer replaces it
    # Accepted: no more drafting.
    _claim(app, "mara", code)
    r = p.post(url, json={"invitation_id": iid})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_claimed"


PROMPT_URL = "/api/prompts/cohort_first_reflection"
TEMPLATE_TOKENS = ("{founder_name}", "{invitation_letter}",
                   "{first_question}", "{free_period_cost}")


def test_the_reflection_prompt_is_hers_to_edit_on_the_prompts_page(app):
    """Peter, 2026-12-18: the first reflection's prompt is edited like any
    other prompt. She sees and edits her own filled prompt (her letter and
    her question in it, never the template's placeholders); the founder
    reads the template and cannot change it; nobody else has it."""
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara = _client(app, "mara")
    root = _thread(code)[0]
    made = root.get_content()
    # Loore's text: not counted as her writing.
    from backend.utils import free_period
    assert not free_period.prompt_is_theirs(root.id)
    keys = {x["prompt_key"]: x for x in mara.get(
        "/api/prompts/").get_json()["prompts"]}
    assert keys["cohort_first_reflection"]["editable"] is True
    assert keys["textmode"]["editable"] is True
    shown = mara.get(PROMPT_URL).get_json()["prompt"]
    assert shown["content"] == made and shown["editable"] is True
    assert QUESTION in made and PRIVATE_WORDS in made
    assert not [t for t in TEMPLATE_TOKENS if t in made]
    # Her default (v0, "Revert to default") is her own prompt, not the
    # template.
    default = mara.get(f"{PROMPT_URL}/default").get_json()["prompt"]
    assert default["content"] == made
    versions = mara.get(f"{PROMPT_URL}/versions").get_json()["versions"]
    assert [v["version_number"] for v in versions] == [1, 0]

    # Her edit: a version of her own. The thread made before it keeps its
    # prompt, as a thread under any other prompt does.
    r = mara.put(PROMPT_URL, json={"content": "Mine. {user_profile}"})
    assert r.status_code == 200, r.get_json()
    mine = r.get_json()["prompt"]
    assert mine["generated_by"] == "user" and mine["version_number"] == 2
    assert mine["default_updated"] is False
    _db.session.expire_all()
    assert _thread(code)[0].get_content() == made
    assert mara.get(PROMPT_URL).get_json()["prompt"]["content"] == (
        "Mine. {user_profile}")

    # Back to her default: Loore's text again, filled for her.
    r = mara.post(f"{PROMPT_URL}/revert-to-default")
    assert r.status_code == 200, r.get_json()
    back = r.get_json()["prompt"]
    assert back["content"] == made and back["generated_by"] == "cohort"
    assert back["version_number"] == 3 and back["default_updated"] is False
    # And to her own edit, from the history.
    r = mara.post(f"{PROMPT_URL}/revert/{mine['id']}")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["prompt"]["content"] == "Mine. {user_profile}"
    assert r.get_json()["prompt"]["generated_by"] == "revert"

    # The founder reads the template and changes nothing.
    peter = _client(app, "peter")
    founder = {x["prompt_key"]: x for x in peter.get(
        "/api/prompts/").get_json()["prompts"]}
    assert founder["cohort_first_reflection"]["editable"] is False
    template = peter.get(PROMPT_URL).get_json()["prompt"]["content"]
    assert "{first_question}" in template and QUESTION_WORDS not in template
    assert "{first_question}" in peter.get(
        f"{PROMPT_URL}/default").get_json()["prompt"]["content"]
    for call in (lambda c: c.put(PROMPT_URL, json={"content": "his"}),
                 lambda c: c.post(f"{PROMPT_URL}/revert-to-default"),
                 lambda c: c.post(f"{PROMPT_URL}/acknowledge-default")):
        assert call(peter).status_code == 403
        assert call(_client(app, "ben")).status_code == 403
    ben_keys = [x["prompt_key"] for x in _client(app, "ben").get(
        "/api/prompts/").get_json()["prompts"]]
    assert "cohort_first_reflection" not in ben_keys
    # Nobody but her has a version of it.
    assert {p.user_id for p in UserPrompt.query.filter_by(
        prompt_key="cohort_first_reflection")} == {_user("mara").id}


def test_her_default_before_any_version_is_her_own_prompt(app):
    """Without any version of hers (no thread made yet, or all of them
    gone), the Prompts page shows her prompt as Loore makes it now, never
    the template."""
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    UserPrompt.query.filter_by(user_id=_user("mara").id).delete()
    _db.session.commit()
    mara = _client(app, "mara")
    row = {x["prompt_key"]: x for x in mara.get(
        "/api/prompts/").get_json()["prompts"]}["cohort_first_reflection"]
    assert row["version_number"] == 0 and row["editable"] is True
    shown = mara.get(PROMPT_URL).get_json()["prompt"]
    assert shown["id"] is None and QUESTION in shown["content"]
    assert not [t for t in TEMPLATE_TOKENS if t in shown["content"]]


def test_a_thread_made_after_her_edit_starts_from_it(app, fr_calls):
    """A reflection thread made after her edit on the Prompts page (here:
    she deleted the one made ahead and opened her reflection again) is
    made under her version; Loore's version of the old thread goes with
    it, hers stays."""
    from datetime import datetime as _dt
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara = _client(app, "mara")
    old_root, old_reply = _thread(code)
    r = mara.put(PROMPT_URL, json={"content": "My own. {user_profile}"})
    assert r.status_code == 200
    mine_id = r.get_json()["prompt"]["id"]
    old_root.deleted_at = _dt.utcnow()
    old_reply.deleted_at = _dt.utcnow()
    _db.session.commit()
    started = _reflect(app)
    root = _db.session.get(Node, started["reflection_node_id"])
    # A new prompt node (the old one was removed for good; SQLite may give
    # its id again).
    assert root.deleted_at is None
    assert root.get_content() == "My own. {user_profile}"
    assert root.get_artifact_id("prompt") == mine_id
    assert root.get_prompt_key() == "cohort_first_reflection"
    # Her text: its size is kept and counts as her writing does.
    from backend.utils import free_period
    from backend.utils.tokens import approximate_token_count
    assert root.token_count == approximate_token_count(
        "My own. {user_profile}") > 0
    assert free_period.prompt_is_theirs(root.id)
    # The first message made ahead is the thread's opening again.
    assert _db.session.get(Node, started["opening_node_id"]).get_content() \
        == FIRST_MESSAGE
    writers = sorted(p.generated_by for p in UserPrompt.query.filter_by(
        user_id=_user("mara").id))
    assert writers == ["user"]


def test_her_edit_wins_over_the_founders_text(app, fr_calls):
    """Peter's rule: the user's edit wins. The founder cannot change the
    letter or the question once she accepted (as before); a thread made
    from the invitation again after her edit is made under her version,
    whatever the founder's text says by then."""
    from backend.utils import first_reflection as fr
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    r = _client(app, "mara").put(PROMPT_URL, json={"content": "Hers."})
    assert r.status_code == 200
    iid = _inv(code).id
    r = _client(app, "peter").put(
        f"/api/admin/cohorts/{cid}/invitations/{iid}",
        json={"first_question": "Another question?"})
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_claimed"
    # Were the question changed all the same, the thread made again (it
    # holds nothing of hers yet) starts from her edit.
    inv = _inv(code)
    inv.set_first_question("Another question?")
    _db.session.commit()
    assert fr.rebuild_thread(inv, speak=False) is not None
    root = _thread(code)[0]
    assert root.get_content() == "Hers."
    assert "Another question?" not in root.get_content()


def test_an_edit_from_before_she_accepted_is_not_used(app):
    """A version of hers from before this invitation was accepted (an
    earlier invitation's, made for another letter) is not what a thread
    made for this one starts from; nor is Loore's newest version."""
    cid = _cohort(app)
    code = _invite(app, cid)
    inv = _inv(code)
    mara = _user("mara")
    old = UserPrompt(user_id=mara.id, prompt_key="cohort_first_reflection",
                     title="First reflection", generated_by="user")
    old.set_content("From another letter.")
    _db.session.add(old)
    _db.session.commit()
    assert ch.own_reflection_prompt(mara.id, inv) is None   # not accepted
    _claim(app, "mara", code)
    inv = _inv(code)
    assert ch.own_reflection_prompt(mara.id, inv) is None   # older
    r = _client(app, "mara").put(PROMPT_URL, json={"content": "Now."})
    assert r.status_code == 200
    assert ch.own_reflection_prompt(mara.id, inv).get_content() == "Now."
    assert ch.own_reflection_prompt(_user("ben").id, inv) is None
    r = _client(app, "mara").post(f"{PROMPT_URL}/revert-to-default")
    assert r.status_code == 200
    assert ch.own_reflection_prompt(mara.id, inv) is None   # Loore's


def test_her_prompt_is_edited_in_the_thread_for_that_thread(app):
    """The other way to change it: in the thread, for that thread only
    (nodes.py detach_prompt). The thread stays her first reflection; her
    Prompts page is unchanged."""
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    _reflect(app)
    root = _thread(code)[0]
    made = root.get_content()
    mara = _client(app, "mara")
    r = mara.put(f"/api/nodes/{root.id}", json={
        "content": "Only here. {user_profile}", "privacy_level": "private",
        "ai_usage": "chat", "detach_prompt": True})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    root = _thread(code)[0]
    assert root.get_content() == "Only here. {user_profile}"
    assert not root.has_artifact("prompt")
    assert ch.reflection_root(_inv(code), _user("mara").id).id == root.id
    node = mara.get(f"/api/nodes/{root.id}").get_json()
    assert node["prompt_key"] == "cohort_first_reflection"
    assert node["is_system_prompt"] is True
    assert mara.get(PROMPT_URL).get_json()["prompt"]["content"] == made
    # The reflection opens where it was, the thread is not made again.
    again = _reflect(app)
    assert again["reflection_node_id"] == root.id


def test_the_profile_banner_shows_after_the_first_reflection_until_seen(app):
    from backend.models import UserProfile
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    c = _client(app, "mara")

    def fields():
        cohort = c.get("/api/dashboard/").get_json()["user"]["cohort"]
        return cohort["profile_seen"], cohort["profile_banner"]
    assert fields() == (True, False)
    _db.session.add(UserProfile(user_id=_user("mara").id,
                                content="Mara, a boat builder.",
                                generated_by="gpt-5", ai_usage="chat"))
    _db.session.commit()
    assert fields() == (False, False)
    _reflect(app)
    assert fields() == (False, True)
    r = c.post("/api/cohort/profile-seen")
    assert r.status_code == 200
    assert r.get_json() == {"profile_seen": True, "profile_banner": False}
    assert fields() == (True, False)
    user = c.get("/api/dashboard/").get_json()["user"]
    assert user["cohort"] == {"role": "invited", "code": code,
                              "profile_seen": True, "profile_banner": False}
    assert "cohort_waitlist" not in user
    # Accounts outside an invitation: null.
    assert _client(app, "ben").get("/api/dashboard/").get_json()["user"][
        "cohort"] is None
    assert _client(app, "ben").post(
        "/api/cohort/profile-seen").status_code == 404
    # The founder: nothing of his own here (his are in Admin).
    founder = _client(app, "peter").get("/api/dashboard/").get_json()["user"]
    assert founder["cohort"] is None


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
    # Not claimed yet: not let in, but the claim, the page and its cards
    # are open.
    assert write().status_code == 402
    assert c.get("/api/cohort/me").status_code == 200
    assert c.get(f"/api/invitation/{code}").status_code == 200
    assert c.get(f"/api/invitation/{code}/previews").status_code == 200
    assert c.post("/api/cohort/reflection/start",
                  json={"mode": "text"}).status_code == 402

    def background():
        """The background jobs' view (profile updates, embeddings)."""
        eligible = {u.id for u in User.profile_eligible_query()}
        paid = {u.id for u in User.query.filter(User.paid_features_clause())}
        return mara.id in eligible, mara.id in paid
    assert background() == (False, False)
    assert _claim_by_date(app, "mara", code).status_code == 200
    assert write().status_code == 201
    assert background() == (True, True)
    dash = c.get("/api/dashboard/").get_json()["user"]
    assert dash["subscription"]["state"] == "set_by_hand"
    assert "cohort_free_until" not in dash["subscription"]
    assert dash["cohort"]["role"] == "invited"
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


def test_an_invitee_who_pays_keeps_their_own_subscription(app):
    """The free period counts as a plan set by hand only for an account
    with no subscription of its own."""
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    mara.plan = "free"
    mara.subscription_level = "standard"
    mara.subscription_status = "active"
    _db.session.commit()
    assert _claim_by_date(app, "mara", code).status_code == 200
    mara = _user("mara")
    assert mara.plan_set_by_hand is False
    assert mara.cohort_free_access is False
    sub = _client(app, "mara").get("/api/dashboard/").get_json()[
        "user"]["subscription"]
    assert sub["state"] == "active"
    app.config["SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD"] = 50.0
    from backend.utils.subscriptions import subscription_spend_limit_usd
    assert subscription_spend_limit_usd(mara) == 50.0
    mara.subscription_status = "ended"
    _db.session.commit()
    assert _user("mara").plan_set_by_hand is True


def _spend(user_id, usd, at):
    _db.session.add(APICostLog(user_id=user_id, model_id="gpt-5",
                               request_type="chat", created_at=at,
                               cost_microdollars=int(usd * 1_000_000)))
    _db.session.commit()


def test_the_free_period_has_the_trials_ceiling_from_acceptance(app):
    """$30 in all (SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD), counted from the
    moment she accepted the invitation; the block names the founder,
    never a payment; an admin's own limit for her replaces it; it ends
    with the free period."""
    from backend.tasks import streaming_transcription as st
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    cid = _cohort(app)
    # No first message made ahead: the press asks the model (gated).
    code = _invite(app, cid, first_message=None)
    _claim_by_date(app, "mara", code)
    mara = _user("mara")
    accepted = _inv(code).claimed_at
    assert mara.plan_set_by_hand
    assert spend.trial_ceiling_start(mara) == accepted
    assert spend.trial_limit_usd(mara, app.config) == 30.0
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
                               "period. Write to Peter about it.")
    assert fields["spend_cap_lifts_with_founder"] is True
    assert fields["spend_cap_message"] == body["message"]
    assert st.voice_reply_skipped_spend_cap(mara.id) == \
        st.VOICE_REPLY_SKIPPED_SPEND_CAP_FREE_PERIOD
    r = _client(app, "mara").post("/api/cohort/reflection/start",
                                  json={"mode": "text"})
    assert r.status_code == 402, r.get_json()
    assert r.get_json()["lifts_with_founder"] is True
    assert "Write to Peter" in r.get_json()["message"]
    user = _client(app, "mara").get("/api/dashboard/").get_json()["user"]
    assert user["spend_blocked"] is True
    assert user["spend_cap_lifts_with_founder"] is True
    assert "spend_cap_lifts_with_payment" not in user
    mara.monthly_spend_limit_usd = 100.0
    _db.session.commit()
    assert spend.trial_limit_usd(mara, app.config) == 0
    mara.monthly_spend_limit_usd = None
    _db.session.commit()
    cohort = _db.session.get(Cohort, cid)
    cohort.free_until = date.today() - timedelta(days=1)
    _db.session.commit()
    mara = _user("mara")
    assert spend.cohort_free_since(mara) is None
    assert not spend.under_trial_ceiling(mara)


def test_the_free_periods_ceiling_leaves_everyone_else_as_they_were(app):
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    assert spend.cohort_free_since(_user("ben")) is None
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim_by_date(app, "mara", code)
    assert spend.cohort_free_since(_user("mara")) is not None
    app.config["COHORT_V1"] = False
    ch.forget_cohort_cache()
    assert spend.cohort_free_since(_user("mara")) is None
    assert spend.trial_limit_usd(_user("mara"), app.config) == 0


def _capped_invitee(app, who="mara", handle="mara"):
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    cid = _cohort(app)
    code = _invite(app, cid, handle=handle, first_message=None)
    assert _claim_by_date(app, who, code).status_code == 200
    _spend(_user(who).id, 31, _inv(code).claimed_at + timedelta(minutes=5))
    spend.enforce_user_spend_cap(_user(who).id, app.config,
                                 send_email=lambda **kw: None)
    _db.session.expire_all()
    assert spend.user_is_capped(_user(who))
    return cid, code


def test_the_admins_limit_or_plan_lifts_the_free_periods_block_at_once(app):
    from backend.utils import spend
    _capped_invitee(app)
    mara = _user("mara")
    r = _client(app, "peter").put(
        f"/api/admin/users/{mara.id}/update_spend_limit",
        json={"limit_usd": 500})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    mara = _user("mara")
    assert not mara.subscription_trial_capped
    assert not spend.user_is_capped(mara)
    assert _client(app, "mara").post("/api/cohort/reflection/start",
                                     json={"mode": "text"}).status_code == 202


def test_a_plan_set_by_hand_lifts_the_free_periods_block(app):
    from backend.utils import spend
    _capped_invitee(app)
    mara = _user("mara")
    r = _client(app, "peter").put(f"/api/admin/users/{mara.id}/update_plan",
                                  json={"plan": "pro"})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert not spend.user_is_capped(_user("mara"))


def test_a_trial_block_lifts_at_once_with_the_admins_limit(app):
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
    code = _invite(app, cid, handle="ben", first_message=None)
    assert _claim_by_date(app, "ben", code).status_code == 200
    _db.session.expire_all()
    ben = _user("ben")
    assert not ben.subscription_trial_capped
    assert not spend.user_is_capped(ben)
    assert spend.trial_ceiling_start(ben) == _inv(code).claimed_at
    assert _client(app, "ben").post("/api/cohort/reflection/start",
                                    json={"mode": "text"}).status_code == 202


def test_an_invitee_whose_plan_was_set_by_hand_gets_no_free_period_ceiling(
        app):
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
    assert _claim_by_date(app, "ben", ben_code).status_code == 200
    assert _claim_by_date(app, "mara", mara_code).status_code == 200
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
    ben = _user("ben")
    ben.plan = "alpha"
    _db.session.commit()
    assert spend.cohort_free_since(ben) is None


def test_free_until_edited_later_reconciles_the_invitees_block(app):
    from backend.utils import spend
    cid, _code = _capped_invitee(app)
    mara = _user("mara")
    mara.subscription_trial_capped = True
    _db.session.commit()
    _client(app, "peter").put(f"/api/admin/cohorts/{cid}", json={
        "free_until": (date.today() - timedelta(days=1)).isoformat()})
    _db.session.expire_all()
    assert not _user("mara").subscription_trial_capped
    assert not spend.under_trial_ceiling(_user("mara"))


# ── The founder's routes ────────────────────────────────────────────────

def test_founder_routes_are_his_own_and_states_follow_the_steps(app):
    cid = _cohort(app)
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    # Another admin does not see this cohort; a non-admin is refused.
    assert _client(app, "eve").get("/api/admin/cohorts").get_json()[
        "cohorts"] == []
    r = _client(app, "eve").get(f"/api/admin/cohorts/{cid}/invitations")
    assert r.status_code == 404 and r.get_json() == {"error": "Not found"}
    r = _client(app, "ben").get("/api/admin/cohorts")
    assert r.status_code == 403 and r.get_json() == {"error": "Forbidden"}
    p = _client(app, "peter")
    code = _invite(app, cid)
    iid = _inv(code).id
    assert p.put(f"/api/admin/cohorts/{cid}/invitations/{iid}",
                 json={"letter": "New letter"}).status_code == 200
    _claim(app, "mara", code)
    rows = p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"]
    assert rows[0]["state"] == "claimed" and rows[0]["username"] == "mara"
    assert rows[0]["letter"] == "New letter"
    assert rows[0]["link"] == f"/invitation/{code}"
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "free_until": "soon"}).status_code == 400
    assert p.put(f"/api/admin/cohorts/{cid}", json={
        "name": ""}).status_code == 400
    body = p.get(f"/api/admin/cohorts/{cid}").get_json()["cohort"]
    assert body["state_counts"] == {"claimed": 1}
    assert body["about"] == TEMPLATE
    lst = p.get("/api/admin/cohorts").get_json()
    assert lst["free_days"] == 14 and len(lst["cohorts"]) == 1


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
                         ("reflection_started_at", "reflection_started"),
                         ("closed_at", "closed"),
                         ("declined_at", "declined")):
        t += timedelta(minutes=1)
        setattr(inv, field, t)
        assert ch.invitation_state(inv) == state, field


def test_a_mistaken_not_for_me_can_be_reopened_by_the_founder(app):
    cid = _cohort(app)
    code = _invite(app, cid, handle="chidi")
    iid = _inv(code).id
    anon = app.test_client()
    assert _client(app, "chidi").post(
        f"/api/invitation/{code}/decline").status_code == 200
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
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_not_reopenable"


def test_close_ends_the_link_and_the_free_period(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    iid = _inv(code).id
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/close")
    assert r.status_code == 200
    assert r.get_json()["invitation"]["state"] == "closed"
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "closed" and "letter" not in body
    assert _claim(app, "mara", code).status_code == 409


def test_a_deleted_account_leaves_the_invitation_without_it(
        app, monkeypatch):
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    mara_id = _user("mara").id
    ids = [n.id for n in _thread(code)]
    # The thread made ahead is the account's own content: its purge (the
    # first step of a deletion) takes it, with the drafting requests.
    _db.session.add(FirstMessageDraft(cohort_id=cid, user_id=mara_id,
                                      state="done"))
    _db.session.commit()
    from backend.utils import user_purge
    monkeypatch.setattr(user_purge, "stop_in_flight",
                        lambda *a, **k: MagicMock(counts={}))
    counts = user_purge.purge_user_content(mara_id)
    _db.session.commit()
    _db.session.expire_all()
    assert [_db.session.get(Node, i) for i in ids] == [None, None]
    assert FirstMessageDraft.query.count() == 0
    # The first message and its question go at the purge already.
    assert counts["cohort_invitation.first_message"] == 1
    assert (_inv(code).first_message, _inv(code).first_question) == (
        None, None)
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
    # The letter written for the person goes with the account; the
    # handle and the times stay.
    assert (inv.opening, inv.letter, inv.letter_private,
            inv.first_question, inv.first_message) == (
        None, None, None, None, None)
    assert inv.reflection_node_id is None
    assert inv.reflection_reply_node_id is None
    assert inv.x_handle
    body = app.test_client().get(f"/api/invitation/{code}").get_json()
    assert body["state"] == "closed" and "letter" not in body
    assert _claim(app, "chidi", code).status_code == 409


def test_delete_all_my_content_removes_the_first_message_everywhere(
        app, monkeypatch, tmp_path):
    """Peter, 2026-12-07: the first message and its audio hold the
    person's information. "Delete all my content" removes the thread made
    ahead (the prompt node, the reply, the audio file) and empties the
    copy of the first message on the invitation and the question it asks;
    the rest of the founder's letter stays."""
    from backend.utils import audio_storage, user_purge
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT", tmp_path)
    monkeypatch.setattr(user_purge, "stop_in_flight",
                        lambda *a, **k: MagicMock(counts={}))
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    _reflect(app)
    # Her own versions of the reflection's prompt (Peter, 2026-12-18) go
    # with the rest: a save on the Prompts page and a revert.
    c = _client(app, "mara")
    saved = c.put(PROMPT_URL, json={"content": "Mine."}).get_json()["prompt"]
    assert c.post(f"{PROMPT_URL}/revert/{saved['id']}").status_code == 200
    assert UserPrompt.query.filter_by(user_id=_user("mara").id).count() == 3
    root, reply = _thread(code)
    ids = [root.id, reply.id]
    audio = tmp_path / "user" / str(reply.user_id) / "node" / str(reply.id)
    audio.mkdir(parents=True)
    (audio / "tts.mp3").write_bytes(b"ENC:speech")
    reply.audio_tts_url = f"/media/user/{reply.user_id}/node/{reply.id}/tts.mp3"
    _db.session.commit()
    mara = _user("mara")
    job, _ = user_purge.schedule_purge(mara, requested_by_id=mara.id,
                                       source="self")
    # Hidden at once, as all her writing; deleted at the purge.
    assert _db.session.get(Node, root.id).deleted_at is not None
    counts = user_purge.purge_user_content(
        mara.id, scope=user_purge.scope_of(job))
    _db.session.commit()
    _db.session.expire_all()
    assert [_db.session.get(Node, i) for i in ids] == [None, None]
    assert not (audio / "tts.mp3").exists()
    assert UserPrompt.query.filter_by(user_id=mara.id).count() == 0
    inv = _inv(code)
    assert inv.first_message is None and inv.first_question is None
    assert inv.reflection_node_id is None
    assert inv.reflection_reply_node_id is None
    assert counts["cohort_invitation.first_message"] == 1
    assert inv.get_letter() == LETTER
    assert inv.get_letter_private() == PRIVATE_LETTER


def test_a_thread_made_ahead_is_no_sign_of_use_for_unclaimed_accounts(
        app, fr_calls):
    """An invitation's thread made ahead is Loore's, not a sign that
    someone used the pre-filled account: the unclaimed accounts' 90 days
    still apply to an invitation nobody answered. Her own answer is."""
    from backend.utils.unclaimed_accounts import person_signals
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    assert _thread(code)[1] is not None
    assert person_signals(mara) == []
    _claim(app, "mara", code)
    _reflect(app)
    _answer(app, "mara", _thread(code)[1].id, "Mine.")
    assert "an entry of their own" in person_signals(_user("mara"))


def test_after_acceptance_no_founder_route_answers_the_first_message(
        app, fr_calls):
    """Review fix: the "Draft it" request and the letter screen's copy
    answer the first message only until the invitation is accepted; at
    acceptance the founder's copies nothing needs go."""
    from backend.models import LetterDraft
    from backend.utils import first_reflection as fr
    from backend.utils import letter_drafts as ld
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    inv = _inv(code)
    p = _client(app, "peter")
    r = p.post(f"/api/admin/cohorts/{cid}/first-message",
               json={"invitation_id": inv.id})
    job_id = r.get_json()["job"]["id"]
    assert fr.run_job(job_id) == "done"
    assert p.get(f"/api/admin/cohorts/{cid}/first-message/{job_id}"
                 ).get_json()["job"]["text"] == fr_calls.answer
    p.put(f"/api/admin/cohorts/{cid}/invitations/{inv.id}",
          json={"first_message": fr_calls.answer})
    mara = _user("mara")
    draft = LetterDraft(cohort_id=cid, x_handle="mara", user_id=mara.id,
                        invitation_id=inv.id)
    draft.set_raw_output("LETTER RAW")
    draft.set_first_message(fr_calls.answer)
    _db.session.add(draft)
    _db.session.commit()
    assert _claim(app, "mara", code).status_code == 200
    r = p.get(f"/api/admin/cohorts/{cid}/first-message/{job_id}")
    assert r.status_code == 404 or r.get_json()["job"]["text"] is None
    assert FirstMessageDraft.query.count() == 0
    body = ld.draft_json(_db.session.get(LetterDraft, draft.id))
    assert body["review"]["first_message"] == ""
    assert fr_calls.answer not in json.dumps(body)
    assert _db.session.get(LetterDraft, draft.id).first_message is None
    # A request that ends after the acceptance keeps nothing, and one
    # left from before is answered without its text.
    late = FirstMessageDraft(cohort_id=cid, user_id=mara.id,
                             state="drafting", model_id="gpt-5",
                             created_at=datetime.utcnow())
    late.set_material(fr.material_of(_inv(code)))
    _db.session.add(late)
    _db.session.commit()
    late_id = late.id
    assert fr.run_job(late_id) == "accepted"
    assert _db.session.get(FirstMessageDraft, late_id) is None
    left = FirstMessageDraft(cohort_id=cid, user_id=mara.id, state="done",
                             created_at=datetime.utcnow())
    left.set_text(fr_calls.answer)
    _db.session.add(left)
    _db.session.commit()
    r = p.get(f"/api/admin/cohorts/{cid}/first-message/{left.id}")
    assert r.get_json()["job"]["text"] is None
    assert fr_calls.answer not in r.get_data(as_text=True)


def test_a_thread_made_ahead_is_not_the_accounts_own_writing(app, fr_calls):
    """Review fix: the bundle load's own-writing rule, the public-only
    rule of profile builds (and the private mark a pass sets), the
    backfill's mark, prepared accounts' writing and the bundle export's
    check all leave the thread made ahead out."""
    from backend.utils.prefill_bundle_load import own_writing_reason
    from backend.utils.prepared_accounts import holds_writing
    from backend.utils.profile_providers import (
        entries_public_only, needs_private_mark, note_private_read,
        writing_is_public_only)
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    mara = _user("mara")
    tweet = Node(user_id=mara.id, human_owner_id=mara.id, node_type="user",
                 origin="twitter", provenance="prefill_ca", source_key="t1",
                 privacy_level="private", ai_usage="chat")
    tweet.set_content("a public tweet")
    _db.session.add(tweet)
    _db.session.commit()
    before = (own_writing_reason(mara.id), writing_is_public_only(mara),
              entries_public_only(mara), needs_private_mark(mara))
    r = _client(app, "peter").put(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}",
        json={"first_message": FIRST_MESSAGE})
    assert r.status_code == 200 and _thread(code)[1] is not None
    mara = _user("mara")
    after = (own_writing_reason(mara.id), writing_is_public_only(mara),
             entries_public_only(mara), needs_private_mark(mara))
    assert before == (None, True, True, False)
    assert after == before
    note_private_read(mara)
    assert not mara.profile_private_read
    # Only the thread: no writing of a person's.
    tweet = _db.session.get(Node, tweet.id)
    _db.session.delete(tweet)
    _db.session.commit()
    assert holds_writing(mara.id) is False
    from backend.scripts.prefill_bundles import holds_other_material
    assert holds_other_material(mara.id) is False
    # Her own answer, once she opened it, is hers.
    _claim(app, "mara", code)
    _reflect(app)
    _answer(app, "mara", _thread(code)[1].id, "Mine.")
    assert own_writing_reason(mara.id) == "own_writing"
    assert holds_writing(mara.id) is True


def test_draft_it_leaves_the_shadow_map_out(app, fr_calls):
    """Review fix (Peter's rule for the letter draft, which the founder
    reads): the "Draft it" request gets the profile without its SHADOW MAP
    part, and refuses a profile whose parts can't be told apart; the
    thread's prompt and the first message written at her press keep the
    whole profile."""
    from backend.models import UserProfile
    from backend.utils import first_reflection as fr
    cid = _cohort(app)
    code = _invite(app, cid, first_message=None)
    mara = _user("mara")
    _db.session.add(UserProfile(
        user_id=mara.id, generated_by="gpt-5", ai_usage="chat",
        content=("### SURFACE MAP\nSURFACE-OF-MARA\n\n### SHADOW MAP\n"
                 "SHADOW-OF-MARA\n\n### LIGHT MAP\nLIGHT-OF-MARA")))
    _db.session.commit()
    p = _client(app, "peter")
    url = f"/api/admin/cohorts/{cid}/first-message"
    r = p.post(url, json={"invitation_id": _inv(code).id})
    assert r.status_code == 202, r.get_json()
    assert fr.run_job(r.get_json()["job"]["id"]) == "done"
    system = fr_calls.model[-1]["messages"][0]["content"]
    assert "SURFACE-OF-MARA" in system and "LIGHT-OF-MARA" in system
    assert "SHADOW-OF-MARA" not in system
    # Written at her press, in her own thread: the whole profile.
    _claim(app, "mara", code)
    started = _reflect(app)
    assert fr.run_opening(_inv(code).id, started["opening_node_id"]) == "done"
    assert "SHADOW-OF-MARA" in fr_calls.model[-1]["messages"][0]["content"]
    # A profile without the heading is never sent whole for the founder.
    code_c = _invite(app, cid, handle="chidi", first_message=None)
    chidi = _user("chidi")
    chidi.twitter_handle = None   # an account nobody used, for this test
    _db.session.add(UserProfile(user_id=chidi.id, generated_by="gpt-5",
                                ai_usage="chat", content="One flat profile."))
    _db.session.commit()
    from unittest import mock
    with mock.patch("backend.utils.letter_drafts.source_refusal",
                    return_value=None):
        r = p.post(url, json={"invitation_id": _inv(code_c).id})
    assert r.status_code == 409
    assert r.get_json()["code"] == "first_message_profile"


def test_speech_that_exists_plays_whatever_the_cap(app, fr_calls,
                                                    monkeypatch):
    """Review fix: POST /nodes/<id>/tts answers speech that exists, or is
    being made, for an account at its spend cap; only a new run is
    refused (402)."""
    from backend.utils import spend
    cid = _cohort(app)
    code = _invite(app, cid)
    _claim(app, "mara", code)
    _root, reply = _thread(code)
    reply.audio_tts_url = "/media/user/1/node/2/tts.mp3"
    _db.session.commit()
    monkeypatch.setattr(spend, "user_is_capped", lambda user: True)
    c = _client(app, "mara")
    r = c.post(f"/api/nodes/{reply.id}/tts")
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["tts_url"] == "/media/user/1/node/2/tts.mp3"
    reply = _db.session.get(Node, reply.id)
    reply.audio_tts_url = None
    reply.tts_task_status = "processing"
    _db.session.commit()
    assert c.post(f"/api/nodes/{reply.id}/tts").status_code == 202
    reply = _db.session.get(Node, reply.id)
    reply.tts_task_status = "failed"
    _db.session.commit()
    assert c.post(f"/api/nodes/{reply.id}/tts").status_code == 402


def test_speech_stuck_on_its_way_is_asked_for_again(app, fr_calls):
    """Review fix: speech pending or being made with no change for
    AUDIO_STALE_AFTER (its task died without saying so) shows as stalled
    with "Make the audio again", is asked for again at acceptance, and at
    the press, which opens the text whatever happens to it."""
    from backend.utils import first_reflection as fr
    cid = _cohort(app)
    code = _invite(app, cid)
    iid = _inv(code).id
    p = _client(app, "peter")
    _root, reply = _thread(code)

    def stall():
        r = _db.session.get(Node, reply.id)
        r.tts_task_status = "processing"
        r.updated_at = datetime.utcnow() - fr.AUDIO_STALE_AFTER \
            - timedelta(minutes=1)
        _db.session.commit()

    def audio():
        return p.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
            "invitations"][0]["first_message_audio"]
    assert audio() == "making"
    stall()
    assert audio() == "stalled"
    tts = len(fr_calls.tts)
    r = p.post(f"/api/admin/cohorts/{cid}/invitations/{iid}"
               "/first-message/audio")
    assert r.get_json()["invitation"]["first_message_audio"] == "making"
    assert len(fr_calls.tts) == tts + 1
    stall()
    _claim(app, "mara", code)
    assert len(fr_calls.tts) == tts + 2
    stall()
    started = _reflect(app, mode="voice")
    assert started["open"]["text"] == f"/node/{reply.id}"
    assert len(fr_calls.tts) == tts + 3
    assert _db.session.get(Node, reply.id).tts_task_status == "pending"


def test_a_deleted_founder_leaves_the_cohort_without_an_owner(app):
    cid = _cohort(app)
    _invite(app, cid)
    peter = _user("peter")
    from backend.utils.account_deletion import (
        delete_identity, references_to_user)
    assert references_to_user(peter.id) == {"cohort.owner_user_id": 1}
    # The last admin may not be deleted: another admin first.
    eve = _user("eve")
    eve.is_admin = True
    _db.session.commit()
    counts, _after = delete_identity(peter.id, notify=False,
                                     reserve_handles=False)
    _db.session.commit()
    assert counts["cohort.owner_user_id"] == 1
    assert _db.session.get(Cohort, cid).owner_user_id is None


# ── Someone else at an invitation's link ────────────────────────────────

def _x(x_id, screen_name, authorized=True):
    x = MagicMock()
    x.authorized = authorized
    x.get.return_value = MagicMock(
        ok=True, json=lambda: {"id": x_id, "screen_name": screen_name})
    return x


def _x_sign_in(app, code, x_id, screen_name, next_url=None):
    """Sign in with X from a letter's page: the start carries the code,
    X's return makes or finds the account. Returns (client, the
    redirect)."""
    from unittest.mock import patch
    next_url = next_url or f"/invitation/{code}"
    client = app.test_client()
    with patch("backend.routes.auth.twitter",
               _x(x_id, screen_name, authorized=False)):
        client.get(f"/auth/login?next={next_url}&cohort={code}")
    with patch("backend.routes.auth.twitter", _x(x_id, screen_name)):
        r = client.get("/auth/login")
    assert r.status_code == 302, r.data
    return client, r.headers["Location"]


@pytest.fixture
def notices(monkeypatch, _stubs):
    """The archive answers from a table; the email is recorded."""
    sent = []
    from backend.utils import community_archive, email
    archive = {"zed": "950"}

    def fetch(handle, timeout=None):
        assert timeout == ch.ARCHIVE_LOOKUP_SECONDS
        x_id = archive.get(handle.lower())
        return {"account_id": x_id, "username": handle} if x_id else None
    monkeypatch.setattr(community_archive, "fetch_account", fetch)
    monkeypatch.setattr(email, "send_admin_came_through_notice",
                        lambda **kw: sent.append(kw))
    return {"queued": _stubs, "sent": sent, "archive": archive}


def test_someone_else_signing_in_from_the_link_waits_and_the_founder_is_told(
        app, notices):
    """Payments on. Zed, whom the invitation is not for, signs in with X
    from Mara's link: his account is made and waits on the waiting list
    (not let in by the gate, so no trial of his own), it records the
    link it came through, and the founder's notice says his handle, the
    invitation, that he is in the Community Archive and has no profile.
    Nothing of the letter is in the notice."""
    from backend.utils import approval
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    client, location = _x_sign_in(app, code, "950", "zed")
    assert location.endswith(f"/invitation/{code}")
    zed = User.query.filter_by(twitter_id="950").one()
    assert zed.came_through_invitation_id == _inv(code).id
    assert zed.came_through_at is not None
    assert not zed.approved and zed.approval_hold_at is not None
    assert approval.let_in_at_gate(zed) is False
    assert not zed.approved
    assert notices["queued"] == [zed.id]

    assert ch.send_came_through_notice(zed.id) is True
    (notice,) = notices["sent"]
    assert notice == {"x_handle": "zed", "username": zed.username,
                      "cohort_name": "December letters",
                      "invited_handle": "mara",
                      "in_archive": True, "has_profile": False}
    assert _db.session.get(User, zed.id).came_through_in_archive is True
    assert LETTER not in json.dumps(notice)

    body = client.get(f"/api/invitation/{code}").get_json()
    assert body["for"] == "mara"
    assert body["viewer"] == {"invited": False, "founder": False,
                              "let_in": False, "on_waitlist": True,
                              "delete_at_once": False}

    data = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()
    (row,) = data["came_through"]
    assert row["username"] == zed.username and row["x_handle"] == "zed"
    assert row["invitation_for"] == "mara"
    assert row["status"] == "waiting" and row["in_archive"] is True
    assert row["has_profile"] is False and row["invited"] is False
    assert LETTER not in json.dumps(row)
    activate = f"/api/admin/cohorts/{cid}/came_through/{zed.id}/activate"
    for _ in range(2):
        r = _client(app, "peter").post(activate)
        assert r.status_code == 200, r.get_json()
        assert r.get_json() == {"status": "let_in"}
        _db.session.expire_all()
        zed = _db.session.get(User, zed.id)
        assert zed.approved and zed.approval_hold_at is None
        assert zed.let_in_at is None
    (row,) = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["came_through"]
    assert row["status"] == "let_in"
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
    monkeypatch.setattr(cohort_tasks, "notify_came_through",
                        MagicMock(delay=MagicMock(
                            side_effect=ConnectionError("no broker"))))
    _client_, location = _x_sign_in(app, code, "951", "yan")
    assert location.endswith(f"/invitation/{code}")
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
    client, location = _x_sign_in(app, code, X_IDS["mara"], "mara")
    assert location.endswith(f"/invitation/{code}")
    mara = _user("mara")
    assert mara.came_through_invitation_id is None and mara.approved
    assert notices["queued"] == []
    assert client.post("/api/cohort/claim", json={"code": code}
                       ).status_code == 200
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
    _x_sign_in(app, code, "953", "wil")
    assert notices["queued"] == [wil.id]


def test_a_signed_in_account_that_is_not_invited_waits_at_once(app, notices):
    """Signed in with an account that is not the invited one, the page
    itself puts it on the waiting list (no button to press), Not for me
    is refused, and the founder's notice goes once per account."""
    cid = _cohort(app)
    code = _invite(app, cid)
    other = _invite(app, cid, handle="chidi")
    vic = User(username="vic", twitter_id="954", twitter_handle="vic",
               default_ai_usage="chat", approved=False)
    _db.session.add(vic)
    _db.session.commit()
    c = _client(app, "vic")
    # The GET reads only: another page could make a browser fetch it.
    for _ in range(2):
        body = c.get(f"/api/invitation/{code}").get_json()
    assert body["letter"] == LETTER and body["for"] == "mara"
    assert body["viewer"] == {"invited": False, "founder": False,
                              "let_in": False, "on_waitlist": False,
                              "delete_at_once": False}
    assert _user("vic").came_through_invitation_id is None
    assert notices["queued"] == []
    # The page's own POST on load, with a JSON body, marks the account.
    assert c.post(f"/api/invitation/{code}/waitlist",
                  data="{}").status_code == 400
    r = c.post(f"/api/invitation/{code}/waitlist", json={})
    assert r.status_code == 200
    assert r.get_json()["viewer"]["on_waitlist"] is True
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
    r = c.post(f"/api/invitation/{code}/decline")
    assert r.status_code == 403 and r.get_json()["code"] == "cohort_not_yours"
    b = _client(app, "ben")
    assert b.post(f"/api/invitation/{code}/waitlist", json={}).get_json()[
        "viewer"] == {"invited": False, "founder": False, "let_in": True,
                      "on_waitlist": False, "delete_at_once": False}
    assert _user("ben").came_through_invitation_id is None
    p = _client(app, "peter")
    assert p.post(f"/api/invitation/{code}/waitlist", json={}).get_json()[
        "viewer"]["founder"] is True
    assert p.post(f"/api/invitation/{code}/decline").status_code == 403
    assert _claim(app, "mara", code).status_code == 200
    # A closed invitation puts nobody on the list.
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
    _x_sign_in(app, closed, "956", "wes")
    assert _user("wes").came_through_invitation_id is None
    assert notices["queued"] == [_user("vic").id]


def test_the_founder_invites_someone_who_came_through_the_link(app, notices):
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


# ── Deleting the account under a declined invitation ───────────────────
#
# Peter, 2026-12-08: the delete button under "This invitation was
# declined." deletes the account right away (after a warning that this
# can't be undone) when it holds nothing of the person's own; an account
# with their own writing gets the standard 30-day deletion.

@pytest.fixture
def purge_dispatch(monkeypatch, tmp_path):
    """The purge runner's dispatch, recorded instead of queued; the purge's
    folders under tmp_path; nothing in flight to stop."""
    from backend.utils import audio_storage, twitter_archive, user_purge
    sent = []
    mod = MagicMock()
    mod.dispatch = lambda job_id, token: sent.append((job_id, token))
    monkeypatch.setitem(sys.modules, "backend.tasks.user_purge", mod)
    monkeypatch.setattr(audio_storage, "AUDIO_STORAGE_ROOT",
                        str(tmp_path / "audio"))
    monkeypatch.setattr(twitter_archive, "STASH_ROOT",
                        str(tmp_path / "stash" / "imports"))
    monkeypatch.setattr(user_purge, "stop_in_flight",
                        lambda *a, **k: MagicMock(counts={}, must_wait=False))
    return sent


def _prepared_material(user):
    """What Loore prepares from public tweets: a tweet, a profile and the
    intentions, all made by a model."""
    from backend.models import UserArtifact, UserProfile
    tweet = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                 origin="twitter", provenance="prefill_ca", source_key="t1",
                 privacy_level="private", ai_usage="chat")
    tweet.set_content("a public tweet")
    profile = UserProfile(user_id=user.id, generated_by="claude-opus-5.5",
                          generation_type="integration", tokens_used=10)
    profile.set_content("A prepared profile.")
    intentions = UserArtifact(user_id=user.id, kind="intentions",
                              title="Intentions",
                              generated_by="claude-opus-5.5", tokens_used=5)
    intentions.set_content("Prepared intentions.")
    _db.session.add_all([tweet, profile, intentions])
    _db.session.commit()
    return tweet.id


def _delete_at_once(client, code, confirm="mara", **kw):
    kw.setdefault("json", {"confirm": confirm})
    return client.post(f"/api/invitation/{code}/delete-account", **kw)


def test_an_account_holding_only_prepared_material_is_deleted_at_once(
        app, purge_dispatch):
    from backend.models import ReleasedUsername, UserDataPurge
    from backend.utils import user_purge
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    mara_id = mara.id
    tweet_id = _prepared_material(mara)
    assert _thread(code)[1] is not None
    c = _client(app, "mara")
    r = c.post(f"/api/invitation/{code}/decline")
    assert r.get_json() == {"state": "declined", "delete_at_once": True}
    viewer = c.get(f"/api/invitation/{code}").get_json()["viewer"]
    assert viewer["invited"] is True and viewer["delete_at_once"] is True

    r = _delete_at_once(c, code)
    assert r.status_code == 202, r.get_json()
    assert r.get_json() == {"status": "deleting"}
    assert r.headers["Cache-Control"] == "private, no-store"
    _db.session.expire_all()
    job = UserDataPurge.query.one()
    assert job.user_id == mara_id and job.delete_account
    assert job.source == "self" and job.scope == "all"
    assert job.scheduled_for <= datetime.utcnow()
    # Started at once: claimed and handed to the runner.
    assert job.status == "running"
    assert purge_dispatch == [(job.id, job.task_id)]
    # Hidden from this moment, and this session has ended.
    assert _db.session.get(User, mara_id).deleted_at is not None
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"] is None
    # Nothing can restore it.
    from backend.utils.account_deletion import restore_account, restore_offer
    assert restore_offer(_user("mara"))["restorable"] is False
    assert restore_account(_user("mara")) is False

    # The runner: the account and everything in it go, as after the
    # standard deletion's grace period.
    assert user_purge.run_purge_job(job.id, job.task_id) == "done"
    _db.session.expire_all()
    assert _db.session.get(User, mara_id) is None
    assert _db.session.get(Node, tweet_id) is None
    assert ReleasedUsername.query.filter_by(username="mara").count() == 1
    inv = _inv(code)
    assert inv.declined_at is not None and inv.user_id is None
    assert (inv.opening, inv.letter, inv.letter_private, inv.first_message,
            inv.first_question) == (None, None, None, None, None)
    assert inv.x_handle == "mara"


@pytest.mark.parametrize("own", [
    "reflection_answer", "draft", "email", "subscription", "checkout",
    "invite_sent"])
def test_an_account_with_something_of_its_own_gets_the_standard_deletion(
        app, purge_dispatch, own):
    """Peter, 2026-12-08: at once only if the account holds nothing of the
    person's own. Anything of theirs, an email address (its deletion is
    confirmed from an emailed link) or a payment: 409, and the page offers
    the Account page's deletion with its days. Checked at the press."""
    from backend.models import (
        CheckoutSession, Draft, Invite, UserDataPurge)
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    _prepared_material(mara)
    c = _client(app, "mara")
    if own == "reflection_answer":
        _claim(app, "mara", code)
        _reflect(app)
        _answer(app, "mara", _thread(code)[1].id, REFLECTION_WORDS)
    assert c.post(f"/api/invitation/{code}/decline").status_code == 200
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"][
        "delete_at_once"] is (own != "reflection_answer")
    mara = _user("mara")
    if own == "draft":
        _db.session.add(Draft(user_id=mara.id, content="", node_id=None))
    elif own == "email":
        mara.email = "mara@example.com"
    elif own == "subscription":
        mara.stripe_customer_id = "cus_test"
        mara.stripe_subscription_id = "sub_test"
        mara.subscription_level = "standard"
        mara.subscription_status = "active"
    elif own == "checkout":
        _db.session.add(CheckoutSession(id="cs_test", user_id=mara.id,
                                        level="standard", state="expired"))
    elif own == "invite_sent":
        _db.session.add(Invite(inviter_id=mara.id, code="inv-code-1",
                               kind="x", target="someone", month="2026-12",
                               expires_at=datetime.utcnow() + timedelta(days=7)))
    _db.session.commit()
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"][
        "delete_at_once"] is False
    r = _delete_at_once(c, code)
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["code"] == "cohort_delete_not_at_once"
    assert UserDataPurge.query.count() == 0 and purge_dispatch == []
    assert _user("mara").deleted_at is None
    # Still signed in: the page goes on to the standard deletion.
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"] is not None


def test_the_delete_at_once_route_acts_only_for_the_invited_account(
        app, purge_dispatch):
    from backend.models import UserDataPurge
    cid = _cohort(app)
    code = _invite(app, cid)
    anon = app.test_client()
    c = _client(app, "mara")
    # Not declined.
    r = _delete_at_once(c, code)
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_not_declined"
    assert c.post(f"/api/invitation/{code}/decline").status_code == 200
    # Signed out.
    assert _delete_at_once(anon, code).status_code == 401
    # Someone else (an account that would itself qualify) at her link.
    r = _delete_at_once(_client(app, "ben"), code, confirm="ben")
    assert r.status_code == 403 and r.get_json()["code"] == "cohort_not_yours"
    # Her username typed wrong, or not at all.
    for body in ({"confirm": "ben"}, {"confirm": ""}, {}, ["mara"]):
        r = _delete_at_once(c, code, json=body)
        assert r.status_code == 400, body
        assert r.get_json()["code"] == "confirm_mismatch"
    # Not a JSON body (as a form on another site would send it).
    r = _delete_at_once(c, code, json=None, data={"confirm": "mara"})
    assert r.status_code == 400
    # An unknown code.
    assert _delete_at_once(c, "nope").status_code == 404
    # An invitation without a handle (local testing) counts only for the
    # account that accepted it, not for anyone at its link.
    open_code = _invite(app, cid, handle=None)
    b = _client(app, "ben")
    assert b.post(f"/api/invitation/{open_code}/decline").status_code == 200
    assert b.get(f"/api/invitation/{open_code}").get_json()["viewer"][
        "delete_at_once"] is False
    r = _delete_at_once(b, open_code, confirm="ben")
    assert r.status_code == 403
    assert UserDataPurge.query.count() == 0 and purge_dispatch == []
    for name in ("mara", "ben"):
        assert _user(name).deleted_at is None


def test_the_last_admin_is_not_deleted_at_once(app, purge_dispatch):
    from backend.models import UserDataPurge
    cid = _cohort(app)
    code = _invite(app, cid)
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").status_code == 200
    peter, mara = _user("peter"), _user("mara")
    peter.is_admin = False
    mara.is_admin = True
    _db.session.commit()
    r = _delete_at_once(c, code)
    assert r.status_code == 409 and r.get_json()["code"] == "last_admin"
    assert UserDataPurge.query.count() == 0 and purge_dispatch == []
    assert _user("mara").deleted_at is None
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"] is not None


def test_a_deletion_not_started_at_once_is_started_by_the_next_beat(
        app, purge_dispatch, monkeypatch):
    """The runner could not be sent: the account is hidden and signed out
    all the same, the deletion counts as started (nothing restores it),
    and the next beat claims the job at once."""
    from backend.models import UserDataPurge
    from backend.utils import user_purge
    from backend.utils.account_deletion import restore_offer

    def broken(job_id, token):
        raise ConnectionError("broker down")
    sys.modules["backend.tasks.user_purge"].dispatch = broken
    cid = _cohort(app)
    code = _invite(app, cid)
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").status_code == 200
    r = _delete_at_once(c, code)
    assert r.status_code == 202
    _db.session.expire_all()
    job = UserDataPurge.query.one()
    assert job.status == "running" and job.heartbeat_at is None
    mara = _user("mara")
    assert mara.deleted_at is not None
    assert restore_offer(mara)["restorable"] is False
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"] is None
    tokens = []
    assert user_purge.dispatch_due_jobs(
        lambda j, t: tokens.append(t)) == [job.id]
    assert user_purge.run_purge_job(job.id, tokens[0]) == "done"
    _db.session.expire_all()
    assert _user("mara") is None


def test_every_column_naming_an_account_is_classified():
    """Each foreign key into user is the person's own, told apart by a
    rule, prepared, or a record (cohort.ACCOUNT_COLUMNS): a table added
    later with such a column fails here until it is classified."""
    user_table = User.__table__
    columns = {f"{t.name}.{fk.parent.name}"
               for t in _db.metadata.sorted_tables if t is not user_table
               for fk in t.foreign_keys if fk.column.table is user_table}
    assert set(ch.ACCOUNT_COLUMNS) == columns
    assert set(ch.ACCOUNT_COLUMNS.values()) == {
        ch.OWN, ch.RULE, ch.PREPARED, ch.RECORD}
    # What "Delete all my content" hides is the person's content: none of
    # it is a record (hidden rows count too, holds_own_things).
    from backend.models import HIDDEN_ROW_TABLES
    for model in HIDDEN_ROW_TABLES:
        kind = ch.ACCOUNT_COLUMNS[f"{model.__tablename__}.user_id"]
        assert kind in (ch.OWN, ch.RULE, ch.PREPARED), model.__tablename__


def _everything_preparing_writes(user, cid):
    """The rows preparing an account writes, beyond _prepared_material:
    a bundle load and its entry map, an entry's embedding, the recent
    context and a prompt copy a profile build makes, a range the provider
    blocked, the founder's letter draft and first-message request, the
    costs; and what a sign-in and a look around leave: a view of the
    profile, the updates read, a notification."""
    from backend.models import (
        ArtifactView, ChangelogReadState, LetterDraft, NodeEmbedding,
        PrefillBundleLoad, PrefillBundleNodeMap, ProfileBlockedRange,
        UserNotification, UserRecentContext)
    tweet_id = _prepared_material(user)
    prompt = UserPrompt(user_id=user.id, prompt_key="profile",
                        title="Profile", generated_by="default")
    prompt.set_content("the default prompt")
    recent = UserRecentContext(user_id=user.id, generated_by="claude-opus-5.5",
                               content="")
    recent.set_content("recent")
    load = PrefillBundleLoad(user_id=user.id, x_id=X_IDS["mara"],
                             origin="ca", bundle_sha256="0" * 64)
    _db.session.add(load)
    _db.session.flush()
    _db.session.add_all([
        prompt, recent,
        PrefillBundleNodeMap(load_id=load.id, old_id=1, new_id=tweet_id,
                             user_id=user.id),
        NodeEmbedding(node_id=tweet_id, user_id=user.id, model="e",
                      content_hash="h", vector=b"\x00"),
        ProfileBlockedRange(user_id=user.id, range_end=datetime.utcnow(),
                            code="blocked"),
        LetterDraft(cohort_id=cid, x_handle="mara", user_id=user.id),
        FirstMessageDraft(cohort_id=cid, user_id=user.id, state="done"),
        APICostLog(user_id=user.id, model_id="gpt-5",
                   request_type="profile_batch", cost_microdollars=10),
        APICostLog(user_id=user.id, model_id="gpt-5",
                   request_type="cohort_tts", cost_microdollars=10),
        ArtifactView(user_id=user.id, kind="profile"),
        ChangelogReadState(user_id=user.id, section_id="2026-12"),
        UserNotification(user_id=user.id, type="note", title="Hello"),
    ])
    _db.session.commit()


def test_a_freshly_prepared_declined_account_is_still_deleted_at_once(
        app, purge_dispatch):
    """Nothing that preparing the account writes, nor a look around after
    the sign-in, counts as the person's own."""
    from backend.models import UserDataPurge
    cid = _cohort(app)
    code = _invite(app, cid)
    _everything_preparing_writes(_user("mara"), cid)
    assert _thread(code)[1] is not None
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").get_json()[
        "delete_at_once"] is True
    mara = _user("mara")
    assert ch.own_rows(mara.id, first=False) == []
    assert ch.holds_own_things(mara) is False
    assert _delete_at_once(c, code).status_code == 202
    assert UserDataPurge.query.one().delete_account


def _saved_reference(app, how, mara, monkeypatch):
    """A saved reference made the way *how* names, through the route or
    the task that makes it, with nothing else."""
    from backend.models import ExternalItem, SOURCE_DOCUMENT
    if how == "pdf_reference":
        # As /api/import/confirm's _save_pdf_reference stores a PDF
        # imported as someone else's writing: a reference, no entry.
        item = ExternalItem(user_id=mara.id, source=SOURCE_DOCUMENT,
                            external_id="pdf-1", public_source=False)
        item.set_content("A paper by someone else.")
        _db.session.add(item)
        _db.session.commit()
        return
    if how == "clip":
        r = _client(app, "mara").post("/api/external/clip", json={
            "url": "https://example.org/a-page", "content": "A page."})
        assert r.status_code == 201, r.get_json()
        return
    # The bookmarks upload and the Community Archive fetch write through
    # tasks/external_sync, which imports the Celery app.
    # Both come back when the test ends (module_stubs).
    from backend.tests.module_stubs import forget_module, stub_module
    stub_module(monkeypatch, "backend.celery_app", MagicMock())
    forget_module(monkeypatch, "backend.tasks.external_sync")
    if how == "bookmarks_upload":
        r = _client(app, "mara").post(
            "/api/external/bookmarks/import",
            json=[{"id": "77", "text": "a bookmarked post",
                   "author": "someone"}])
        assert r.status_code == 200 and r.get_json()["created"] == 1
    else:
        # The fetch's task stores what the archive answered.
        from backend.tasks import external_sync
        created, _ = external_sync._upsert_items(
            mara.id, external_sync.SOURCE_COMMUNITY_ARCHIVE,
            [{"external_id": "88", "content": "an archived post",
              "author_handle": "someone"}])
        assert created == 1


@pytest.mark.parametrize("how", [
    "pdf_reference", "clip", "bookmarks_upload", "community_archive_fetch"])
def test_a_saved_reference_is_the_persons_own(app, purge_dispatch,
                                              monkeypatch, how):
    from backend.models import ExternalItem, UserDataPurge
    cid = _cohort(app)
    code = _invite(app, cid)
    _prepared_material(_user("mara"))
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").get_json()[
        "delete_at_once"] is True
    _saved_reference(app, how, _user("mara"), monkeypatch)
    assert ExternalItem.query.filter_by(user_id=_user("mara").id).count() == 1
    # The reference is the only row of hers the rule sees.
    assert ch.own_rows(_user("mara").id, first=False) == [
        "external_item.user_id"]
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"][
        "delete_at_once"] is False
    r = _delete_at_once(c, code)
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_delete_not_at_once"
    assert UserDataPurge.query.count() == 0 and purge_dispatch == []


def test_a_read_mark_is_the_persons_own(app, purge_dispatch):
    """A read mark (or an open, or a verdict) on a reference: the
    person's own, as the reference is."""
    from backend.models import ExternalItem, ReferenceAction
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    _prepared_material(mara)
    item = ExternalItem(user_id=mara.id, source="read_pick",
                        external_id="99")
    item.set_content("a gleaned post")
    _db.session.add(item)
    _db.session.commit()
    c = _client(app, "mara")
    r = c.post(f"/api/external/items/{item.id}/read", json={})
    assert r.status_code == 200
    assert ReferenceAction.query.filter_by(user_id=mara.id).count() == 1
    assert ch.own_rows(mara.id, first=False) == [
        "external_item.user_id", "reference_action.user_id"]
    assert c.post(f"/api/invitation/{code}/decline").get_json()[
        "delete_at_once"] is False
    assert _delete_at_once(c, code).status_code == 409


def test_after_delete_all_my_content_the_standard_deletion_takes_it_over(
        app, purge_dispatch):
    """A waiting "Delete all my content" hides her draft and her own
    intentions version, and can still be undone for 30 days. The hidden
    rows still count as hers, the waiting job alone also refuses the
    deletion at once, and the Account page's deletion (the page's
    fallback) takes the job over with its days, as it does anywhere."""
    from backend.models import Draft, UserArtifact, UserDataPurge
    from backend.utils import user_purge
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    _prepared_material(mara)
    own = UserArtifact(user_id=mara.id, kind="intentions", title="Mine",
                       generated_by="user", tokens_used=0)
    own.set_content("intentions she wrote")
    _db.session.add_all([own, Draft(user_id=mara.id, content="")])
    _db.session.commit()
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").get_json()[
        "delete_at_once"] is False
    mara = _user("mara")
    content_job, created = user_purge.schedule_purge(
        mara, requested_by_id=mara.id, source="self")
    assert created and not content_job.delete_account
    content_job_id, due = content_job.id, content_job.scheduled_for
    # Hidden from every ordinary query, still counted here.
    assert Draft.query.filter_by(user_id=mara.id).count() == 0
    assert ch.holds_own_things(_user("mara")) is True
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"][
        "delete_at_once"] is False
    r = _delete_at_once(c, code)
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_delete_not_at_once"
    _db.session.expire_all()
    job = UserDataPurge.query.one()
    assert (job.id, job.status, job.delete_account, job.scheduled_for) == (
        content_job_id, "scheduled", False, due)
    assert _user("mara").deleted_at is None and purge_dispatch == []
    # The fallback: the Account page's deletion, with its days.
    r = c.post("/api/account/delete", json={"confirm": "mara"})
    assert r.status_code == 202 and r.get_json()["status"] == "scheduled"
    _db.session.expire_all()
    job = UserDataPurge.query.one()
    assert job.id == content_job_id and job.delete_account
    assert job.replaced is not None and job.status == "scheduled"
    assert job.scheduled_for > datetime.utcnow() + timedelta(days=29)
    assert purge_dispatch == []


def test_a_waiting_content_deletion_alone_refuses_the_deletion_at_once(
        app, purge_dispatch):
    from backend.utils import user_purge
    cid = _cohort(app)
    code = _invite(app, cid)
    _prepared_material(_user("mara"))
    c = _client(app, "mara")
    assert c.post(f"/api/invitation/{code}/decline").status_code == 200
    mara = _user("mara")
    user_purge.schedule_purge(mara, requested_by_id=mara.id, source="self")
    assert ch.holds_own_things(_user("mara")) is False
    assert c.get(f"/api/invitation/{code}").get_json()["viewer"][
        "delete_at_once"] is False
    assert _delete_at_once(c, code).get_json()["code"] == (
        "cohort_delete_not_at_once")


# ── Reopen after acceptance, and the founder's own visits ───────────────

def test_a_not_for_me_after_acceptance_can_be_reopened_as_it_was(app):
    """The founder's Reopen also undoes a "Not for me" given by the account
    that had accepted the invitation: it is accepted again by that same
    account, the free period and its ceiling as they were."""
    from backend.utils import spend
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    assert _claim_by_date(app, "mara", code).status_code == 200
    _reflect(app)
    claimed_at = _inv(code).claimed_at
    mara = _user("mara")
    mara.plan = "free"
    _db.session.commit()
    assert _user("mara").plan_set_by_hand
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    ch.forget_cohort_cache()
    assert not _user("mara").plan_set_by_hand
    iid = _inv(code).id
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 200, r.get_json()
    row = r.get_json()["invitation"]
    assert row["declined_at"] is None and row["username"] == "mara"
    assert row["state"] == "reflection_started"
    inv = _inv(code)
    assert inv.user_id == _user("mara").id and inv.claimed_at == claimed_at
    ch.forget_cohort_cache()
    assert _user("mara").plan_set_by_hand
    assert spend.trial_ceiling_start(_user("mara")) == claimed_at
    me = _client(app, "mara").get("/api/cohort/me").get_json()["invitation"]
    assert me["letter_private"] == PRIVATE_LETTER and me["state"] != "declined"
    # Accepted by an account being deleted since: not reopened.
    assert _client(app, "mara").post(
        f"/api/invitation/{code}/decline").status_code == 200
    _user("mara").deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{iid}/reopen")
    assert r.status_code == 409
    assert r.get_json()["code"] == "cohort_not_reopenable"


def test_the_founder_opening_his_own_link_does_not_mark_it_opened(app):
    cid = _cohort(app)
    code = _invite(app, cid)
    r = _client(app, "peter").get(f"/api/invitation/{code}")
    assert r.status_code == 200 and r.get_json()["state"] == "open"
    assert _inv(code).first_opened_at is None
    row = _client(app, "peter").get(
        f"/api/admin/cohorts/{cid}/invitations").get_json()["invitations"][0]
    assert row["state"] == "invited"
    app.test_client().get(f"/api/invitation/{code}")
    assert _inv(code).first_opened_at is not None


def test_the_founder_goes_through_an_invitation_made_for_himself(app):
    """Made for his own X account, the invitation treats him as the
    invited person: he accepts it and his opening is recorded. Another
    person's invitation still refuses him."""
    peter = _user("peter")
    peter.twitter_id, peter.twitter_handle = X_IDS["dana"], "dana"
    _db.session.commit()
    cid = _cohort(app)
    own = _invite(app, cid, handle="dana")
    r = _client(app, "peter").get(f"/api/invitation/{own}")
    assert r.get_json()["viewer"]["founder"] is False
    assert r.get_json()["viewer"]["invited"] is True
    assert _inv(own).first_opened_at is not None
    assert _claim(app, "peter", own).status_code == 200
    assert _inv(own).user_id == _user("peter").id
    other = _invite(app, cid, handle="mara")
    r = _claim(app, "peter", other)
    assert r.status_code == 409 and r.get_json()["code"] == "cohort_owner"
    assert _client(app, "peter").get(
        f"/api/invitation/{other}").get_json()["viewer"]["founder"] is True


# ── The letter page's preview cards (server data, per letter) ───────────

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00"
       b"\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89")
_WRITES = []


def _assets(app, table=None, files=()):
    root = app.config["LETTER_ASSETS_DIR"]
    os.makedirs(root, exist_ok=True)
    if table is not None:
        path = os.path.join(root, "previews.json")
        with open(path, "w", encoding="utf-8") as f:
            f.write(table if isinstance(table, str) else json.dumps(table))
        # A new mtime for every write, however fast the test runs.
        _WRITES.append(path)
        stamp = 1_000_000 + len(_WRITES)
        os.utime(path, (stamp, stamp))
    for name, data in files:
        with open(os.path.join(root, name), "wb") as f:
            f.write(data)
    return root


# Made-up cards: one for a link in the opening (a testimonial), one for a
# link in the part written for mara, one for a link only in her private
# part, one for a link in ben's letter only, and notes.
OPENING_LINK = "https://x.com/someone/status/1"
MARA_LINK = "https://twitter.com/Mara/status/2?s=20"
PRIVATE_LINK = "https://x.com/mara/status/3"
BEN_LINK = "https://x.com/ben/status/4"
TABLE = {
    "links": {
        "x.com/someone/status/1": {
            "site": "X", "kind": "post", "handle": "someone",
            "name": "Some One", "text": "A post.", "date": "Jan 1, 2026",
            "avatar": "avatar-someone.png", "image": "../secret.png",
            "quoted": {"name": "Other", "handle": "other",
                       "text": "Quoted.", "avatar": "avatar-other.jpg"},
            "script": "<b>dropped</b>", "number": 3,
        },
        "x.com/mara/status/2": {"site": "X", "kind": "post",
                                "handle": "mara", "text": "MARA-PUBLIC-POST",
                                "avatar": "avatar-mara.png"},
        "x.com/mara/status/3": {"site": "X", "kind": "post",
                                "handle": "mara", "text": "MARA-PRIVATE-POST",
                                "avatar": "avatar-mara-private.png"},
        "x.com/ben/status/4": {"site": "X", "kind": "post", "handle": "ben",
                               "text": "BEN-POST", "avatar": "avatar-ben.png"},
        "x.com/broken": "not an entry",
    },
    "notes": {
        "feeds": {"kind": "note", "text": "like:", "items": [
            {"text": "an archive", "href": "https://archive.example"},
            {"text": "a bad link", "href": "javascript:alert(1)"},
            {"before": "no", "after": "text"},
        ]},
        "secret": {"kind": "note", "text": "MARA-PRIVATE-NOTE"},
        "other-letter": {"kind": "note", "text": "BEN-NOTE"},
    },
}
PICTURES = [(n, PNG) for n in ("avatar-someone.png", "avatar-mara.png",
                               "avatar-mara-private.png", "avatar-ben.png")]
PICTURES.append(("avatar-other.jpg", b"\xff\xd8\xff"))


def _letters(app):
    """mara's letter (a testimonial in the opening, her public post and a
    note in the part for her, her private post and a note in the private
    part) and ben's (his own post and note)."""
    cid = _cohort(app, about=(
        "Dear @[handle].\n\nWhat people say:\n\n"
        f'- "It knows me." ([Some One]({OPENING_LINK}))\n'
        '- "Seen." (someone else)'))
    mara = _invite(app, cid, letter=(
        f"You wrote [this]({MARA_LINK}). Read [your feeds](#note-feeds)."),
        private=f"And [that one]({PRIVATE_LINK}), [a word](#note-secret).")
    ben = _invite(app, cid, handle="ben", letter=(
        f"You wrote <{BEN_LINK}>. A [note](#note-other-letter)."),
        private=None)
    _assets(app, TABLE, PICTURES)
    return cid, mara, ben


def test_a_letter_gets_only_the_cards_of_its_own_open_part(app):
    _cid, mara, ben = _letters(app)
    anon = app.test_client()
    r = anon.get(f"/api/invitation/{mara}/previews")
    assert r.status_code == 200
    assert r.headers["Cache-Control"] == "private, no-store"
    body = r.get_json()
    assert sorted(body["links"]) == ["x.com/mara/status/2",
                                     "x.com/someone/status/1"]
    assert sorted(body["notes"]) == ["feeds"]
    text = r.get_data(as_text=True)
    # Nothing of her private part, nothing of ben's letter.
    for word in ("MARA-PRIVATE-POST", "MARA-PRIVATE-NOTE", "BEN-POST",
                 "BEN-NOTE", "avatar-ben", "avatar-mara-private"):
        assert word not in text, word
    entry = body["links"]["x.com/someone/status/1"]
    assert entry["avatar"] == (
        f"/api/invitation/{mara}/assets/avatar-someone.png")
    assert "image" not in entry   # not one plain file name
    assert entry["quoted"]["avatar"] == (
        f"/api/invitation/{mara}/assets/avatar-other.jpg")
    assert "script" not in entry and "number" not in entry
    assert body["notes"]["feeds"]["items"] == [
        {"text": "an archive", "href": "https://archive.example"},
        {"text": "a bad link"}]
    # Ben's own letter: his cards and the opening's.
    body = anon.get(f"/api/invitation/{ben}/previews").get_json()
    assert sorted(body["links"]) == ["x.com/ben/status/4",
                                     "x.com/someone/status/1"]
    assert sorted(body["notes"]) == ["other-letter"]
    # Someone else signed in, the founder, mara before she accepts: the
    # same open part only.
    for who in ("ben", "peter", "mara"):
        text = _client(app, who).get(
            f"/api/invitation/{mara}/previews").get_data(as_text=True)
        assert "MARA-PRIVATE" not in text, who
    # An unknown code, as anywhere else.
    r = anon.get("/api/invitation/nope/previews")
    assert r.status_code == 404 and r.get_json() == {"error": "Not found"}


def test_the_private_parts_cards_only_for_the_account_that_accepted(app):
    _cid, mara, _ben = _letters(app)
    assert _claim(app, "mara", mara).status_code == 200
    c = _client(app, "mara")
    body = c.get(f"/api/invitation/{mara}/previews").get_json()
    assert sorted(body["links"]) == ["x.com/mara/status/2",
                                     "x.com/mara/status/3",
                                     "x.com/someone/status/1"]
    assert sorted(body["notes"]) == ["feeds", "secret"]
    assert c.get(f"/api/invitation/{mara}/assets/avatar-mara-private.png"
                 ).status_code == 200
    # Accepted: the letter is no longer at the link, nor its cards.
    for client in (app.test_client(), _client(app, "ben"),
                   _client(app, "peter")):
        assert client.get(f"/api/invitation/{mara}/previews").get_json() == {
            "links": {}, "notes": {}}
        assert client.get(f"/api/invitation/{mara}/assets/avatar-mara.png"
                          ).status_code == 404


def test_no_picture_by_guessing_its_name(app):
    _cid, mara, ben = _letters(app)
    anon = app.test_client()
    r = anon.get(f"/api/invitation/{mara}/assets/avatar-mara.png")
    assert r.status_code == 200 and r.data == PNG
    assert r.mimetype == "image/png"
    assert "private" in r.headers["Cache-Control"]
    assert "max-age=3600" in r.headers["Cache-Control"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    # A picture of the private part, of another letter, or of no card.
    for name in ("avatar-mara-private.png", "avatar-ben.png",
                 "previews.json", "secret.png", "missing.png"):
        assert anon.get(f"/api/invitation/{mara}/assets/{name}"
                        ).status_code == 404, name
    assert anon.get(f"/api/invitation/{ben}/assets/avatar-ben.png"
                    ).status_code == 200
    assert anon.get("/api/invitation/nope/assets/avatar-mara.png"
                    ).status_code == 404
    # The old routes for the whole table and any picture are gone.
    assert anon.get("/api/letter-assets/previews").status_code == 404
    assert anon.get(
        "/api/letter-assets/pictures/avatar-mara.png").status_code == 404


def test_a_missing_broken_or_oversized_table_shows_no_cards(app, monkeypatch):
    cid = _cohort(app, about=f"See [this]({OPENING_LINK}).")
    code = _invite(app, cid)
    anon = app.test_client()
    url = f"/api/invitation/{code}/previews"
    assert anon.get(url).get_json() == {"links": {}, "notes": {}}
    _assets(app, TABLE)
    assert list(anon.get(url).get_json()["links"]) == [
        "x.com/someone/status/1"]
    # A changed file is read again.
    _assets(app, {"links": {}, "notes": {}})
    assert anon.get(url).get_json() == {"links": {}, "notes": {}}
    for broken in ("{not json", "[" * 100_000 + "]" * 100_000):
        _assets(app, broken)
        r = anon.get(url)
        assert r.status_code == 200, broken[:10]
        assert r.get_json() == {"links": {}, "notes": {}}
    from backend.utils import letter_assets
    monkeypatch.setattr(letter_assets, "MAX_PREVIEWS_BYTES", 10)
    _assets(app, TABLE)
    assert anon.get(url).get_json() == {"links": {}, "notes": {}}


def test_picture_files_are_checked_strictly(app, tmp_path):
    root = _assets(app, files=[("avatar-someone.png", PNG)])
    (tmp_path / "outside.png").write_bytes(PNG)
    os.symlink(str(tmp_path / "outside.png"), os.path.join(root, "link.png"))
    os.makedirs(os.path.join(root, "sub"))
    with open(os.path.join(root, "sub", "in-sub.png"), "wb") as f:
        f.write(PNG)
    from backend.utils.letter_assets import picture_path, preview_key
    assert picture_path(app.config, "avatar-someone.png")
    for bad in ("../outside.png", "/etc/passwd", "sub/in-sub.png", "",
                None, "x.png\x00.txt", "link.png", ".hidden.png", "a..png",
                "notes.txt"):
        assert picture_path(app.config, bad) is None, bad
    # The same keys as the web app's previewKey.
    assert preview_key("https://www.twitter.com/SomeOne/") == "x.com/someone"
    assert preview_key("https://mobile.x.com/A/status/1?s=2#x") == (
        "x.com/a/status/1")
    assert preview_key("https://example.com/Path/") == "example.com/Path"
    assert preview_key("javascript:alert(1)") is None


# ── The free period that starts per person (#849) ───────────────────────
#
# Peter, 2026-12-10 (D1-D7 in utils/free_period.py): a length, started by
# the person in a dialog; until then only the letter and the first
# reflection, with a limit; the old cohort date for invitations accepted
# before. The URL map's walk is tests/test_free_period_gate.py.

READY_MESSAGE = ("Welcome, Mara. No other user can read this. A question was "
                 "prepared for you. Are you ready for it?")


def _not_started(app, first_message=READY_MESSAGE, **kw):
    """mara accepted her invitation with payments on: offered her period,
    not started."""
    app.config["PAYMENTS_ENABLED"] = True
    # Standard's price, which the dialog names only when asked to.
    app.config.setdefault("SUBSCRIPTION_PRICE_CENTS_STANDARD", 3000)
    cid = _cohort(app, **kw)
    code = _invite(app, cid, first_message=first_message)
    mara = _user("mara")
    mara.plan = "free"   # what the whitelist gives while payments are on
    _db.session.commit()
    assert _claim(app, "mara", code).status_code == 200
    return cid, code


def _fp(app, who="mara"):
    return _client(app, who).get("/api/dashboard/").get_json()[
        "user"]["free_period"]


def _start(app, who="mara"):
    return _client(app, who).post("/api/free-period/start", json={})


def _write(app, who="mara", parent_id=None):
    return _client(app, who).post("/api/nodes/", json={
        "content": "a note", "privacy_level": "private", "ai_usage": "chat",
        "parent_id": parent_id})


def _ai_reply(parent_id, text, status="completed", who="mara"):
    """A reply of Loore's as the reply task leaves it (the task is
    stubbed here)."""
    from backend.utils import first_reflection as _fr
    reply = Node(user_id=_fr._model_account("gpt-5").id, parent_id=parent_id,
                 human_owner_id=_user(who).id, node_type="llm",
                 llm_model="gpt-5", llm_task_status=status,
                 privacy_level="private", ai_usage="chat")
    reply.set_content(text)
    _db.session.add(reply)
    _db.session.commit()
    return reply.id


def _background(who="mara"):
    uid = _user(who).id
    eligible = {u.id for u in User.profile_eligible_query()}
    paid = {u.id for u in User.query.filter(User.paid_features_clause())}
    return uid in eligible, uid in paid


def test_acceptance_offers_a_period_that_has_not_started(app):
    _cid, code = _not_started(app)
    mara = _user("mara")
    assert (mara.free_period_source, mara.free_period_days) == ("cohort", 14)
    assert mara.free_period_started_at is None
    assert mara.plan_set_by_hand is False
    assert mara.has_voice_mode is True   # Voice in the first reflection
    letter = {"letter": f"/invitation/{code}", "reflection": None}
    # The default names no price (Peter, 2026-12-13).
    assert _fp(app) == {"state": "not_started", "days": 14,
                        "started_at": None, "ends_at": None,
                        "ending_soon": False,
                        # Ended while no payment can be taken (A.201).
                        "kept_open": False,
                        "price": None,
                        "source": "cohort",
                        "paths": letter}
    # Once the reflection is opened, its thread at its tip.
    opened = _reflect(app)
    assert _fp(app)["paths"]["reflection"] == \
        f"/node/{opened['opening_node_id']}"
    # Nothing runs for her in the background before the start.
    assert _background() == (False, False)
    # The other answer is one switch away.
    app.config["FREE_PERIOD_DIALOG_SHOWS_PRICE"] = True
    assert _fp(app)["price"] == {"cents": 3000, "currency": "usd"}
    # Everyone else: no period.
    assert _client(app, "ben").get("/api/dashboard/").get_json()[
        "user"]["free_period"] is None


def test_the_cohorts_length_is_the_persons(app):
    cid, code = _not_started(app)
    r = _client(app, "peter").put(f"/api/admin/cohorts/{cid}",
                                  json={"free_days": 21})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["cohort"]["free_days"] == 21
    # Not started yet: the new length reaches her.
    assert _fp(app)["days"] == 21
    assert _start(app).status_code == 200
    # A period running keeps its length.
    _client(app, "peter").put(f"/api/admin/cohorts/{cid}",
                              json={"free_days": 7})
    mara = _user("mara")
    assert mara.free_period_days == 21
    assert mara.free_period_ends_at - mara.free_period_started_at == \
        timedelta(days=21)
    for bad in (0, 366, "x", True, 1.5, "14 days"):
        r = _client(app, "peter").put(f"/api/admin/cohorts/{cid}",
                                      json={"free_days": bad})
        assert r.status_code == 400, bad
    # A new cohort starts at the trial's days.
    r = _client(app, "peter").post("/api/admin/cohorts",
                                   json={"name": "January"})
    assert r.get_json()["cohort"]["free_days"] == 14


def test_before_the_start_only_the_letter_and_the_first_reflection_open(app):
    _cid, code = _not_started(app)
    c = _client(app, "mara")

    def refused(r, reason=None):
        assert r.status_code == 402, r.get_json()
        body = r.get_json()
        assert body["error"] == "free_period_not_started", body
        assert body.get("reason") == reason
        return True

    # Outside: refused with the dialog's code (never "no_subscription").
    assert refused(_write(app))
    assert refused(c.get("/api/updates"))
    assert refused(c.get("/api/prompts/"))
    # What stays open: who am I, the letter, the free period's routes.
    assert c.get("/api/dashboard/").status_code == 200
    assert c.get("/api/cohort/me").status_code == 200
    assert c.get(f"/api/invitation/{code}").status_code == 200
    assert c.get("/api/free-period").status_code == 200
    # The first reflection, by text: open, its reply asked for.
    opened = _reflect(app)
    root = opened["reflection_node_id"]
    tip = opened["opening_node_id"]
    assert c.get(f"/api/nodes/{tip}").status_code == 200
    r = _write(app, parent_id=tip)
    assert r.status_code == 201, r.get_json()
    write = r.get_json()["id"]
    r = c.post(f"/api/nodes/{write}/llm", json={"source_mode": "textmode"})
    assert r.status_code in (200, 202), r.get_json()
    # A second live reply under the same write is not asked for (the app
    # answers SubscriptionRequired with its code).
    from backend.utils.subscriptions import SubscriptionRequired
    with pytest.raises(SubscriptionRequired) as raised:
        c.post(f"/api/nodes/{write}/llm", json={"source_mode": "textmode"})
    assert raised.value.code == "free_period_not_started"
    # Another thread of hers is outside.
    other = Node(user_id=_user("mara").id, human_owner_id=_user("mara").id,
                 node_type="user", privacy_level="private", ai_usage="chat")
    other.set_content("elsewhere")
    _db.session.add(other)
    _db.session.commit()
    assert refused(c.get(f"/api/nodes/{other.id}"))
    assert refused(_write(app, parent_id=other.id))
    # Voice opens for the first reflection.
    assert _client(app, "mara").post(
        "/api/cohort/reflection/start", json={"mode": "voice"}
    ).status_code == 200
    assert c.get(f"/api/nodes/{root}").status_code == 200


def test_start_is_once_and_opens_the_rest(app):
    _not_started(app)
    c = _client(app, "mara")
    assert c.post("/api/free-period/start", data="x").status_code == 400
    r = _start(app)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["started"] is True
    fp = body["free_period"]
    assert fp["state"] == "running" and fp["days"] == 14
    mara = _user("mara")
    started = mara.free_period_started_at
    assert mara.free_period_ends_at == started + timedelta(days=14)
    again = _start(app).get_json()
    assert again["started"] is False
    assert _user("mara").free_period_started_at == started
    assert _write(app).status_code == 201
    assert _background() == (True, True)
    assert _user("mara").plan_set_by_hand is True
    assert _fp(app)["state"] == "running"


def test_start_is_refused_where_no_period_applies(app):
    # No invitation.
    app.config["PAYMENTS_ENABLED"] = True
    r = _start(app, "eve")
    assert r.status_code == 409 and r.get_json()["code"] == "free_period_none"
    # Payments off: nothing here changes what an account can do.
    _not_started(app)
    app.config["PAYMENTS_ENABLED"] = False
    assert _fp(app) is None
    assert _write(app).status_code == 201
    assert _start(app).get_json()["code"] == "free_period_none"
    # The flag off: the routes are not there.
    app.config["COHORT_V1"] = False
    assert _start(app).status_code == 404
    assert "free_period" not in _client(app, "mara").get(
        "/api/dashboard/").get_json()["user"]


def test_an_account_with_access_of_its_own_is_never_held(app):
    _, code = _not_started(app)
    mara = _user("mara")
    mara.plan = "alpha"   # what an invited account has with payments off
    # An alpha tester in use before the letter (review of PR 916): the
    # alpha plan is its own access, and the alpha testers' month comes
    # later; never held.
    _inv(code).account_prepared = False
    _db.session.commit()
    assert _fp(app) is None
    assert _write(app).status_code == 201
    assert _user("mara").plan == "alpha"
    # One that came in by its letter while the rules were off: its
    # letter's free period, at its next request (the start dialog).
    _inv(code).account_prepared = True
    _db.session.commit()
    assert _fp(app)["state"] == "not_started"
    assert _user("mara").plan == "free"
    mara = _user("mara")
    mara.plan = "alpha"
    _inv(code).account_prepared = False
    _db.session.commit()
    mara = _user("mara")
    mara.plan = "free"
    mara.subscription_level = "standard"
    mara.subscription_status = "active"
    _db.session.commit()
    assert _fp(app) is None
    assert _write(app).status_code == 201


def test_the_period_ends_with_the_subscribe_gate_and_no_second_trial(app):
    _not_started(app)
    _start(app)
    mara = _user("mara")
    mara.free_period_started_at -= timedelta(days=15)
    mara.free_period_ends_at = datetime.utcnow() - timedelta(minutes=1)
    _db.session.commit()
    ch.forget_cohort_cache()
    r = _write(app)
    assert r.status_code == 402 and r.get_json()["error"] == "no_subscription"
    user = _client(app, "mara").get("/api/dashboard/").get_json()["user"]
    assert user["free_period"]["state"] == "ended"
    assert user["subscription"]["state"] == "none"
    # The free period was the trial (Peter, 2026-11-30): none on top.
    assert user["subscription"]["trial_available"] is False
    from backend.utils.stripe_billing import checkout_session_params
    app.config["SUBSCRIPTION_TRIAL_DAYS"] = 14
    params = checkout_session_params(_user("mara"), "standard", "price_x",
                                     app.config)
    assert "trial_period_days" not in params["subscription_data"]
    r = _start(app)
    assert r.status_code == 409 and r.get_json()["code"] == "free_period_ended"
    assert _background() == (False, False)


def test_close_ends_the_free_period_started_or_not(app):
    cid, code = _not_started(app)
    _start(app)
    assert _write(app).status_code == 201
    _client(app, "peter").post(
        f"/api/admin/cohorts/{cid}/invitations/{_inv(code).id}/close")
    r = _write(app)
    assert r.status_code == 402 and r.get_json()["error"] == "no_subscription"
    assert _fp(app) is None
    assert _background() == (False, False)


def test_the_ceiling_counts_from_the_start(app):
    from backend.utils import spend
    app.config["SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD"] = 30.0
    _not_started(app)
    mara = _user("mara")
    assert spend.cohort_free_since(mara) is None
    assert not spend.under_trial_ceiling(mara)
    # The first reflection's cost before the start does not count.
    _spend(mara.id, 25, datetime.utcnow() - timedelta(minutes=5))
    _start(app)
    mara = _user("mara")
    assert spend.trial_ceiling_start(mara) == mara.free_period_started_at
    assert spend.trial_limit_usd(mara, app.config) == 30.0
    spend.enforce_user_spend_cap(mara.id, app.config,
                                 send_email=lambda **kw: None)
    _db.session.expire_all()
    assert not spend.user_is_capped(_user("mara"))
    _spend(mara.id, 31, datetime.utcnow() + timedelta(seconds=1))
    spend.enforce_user_spend_cap(mara.id, app.config,
                                 send_email=lambda **kw: None)
    _db.session.expire_all()
    assert spend.user_is_capped(_user("mara"))
    assert spend.cap_lifts_with_founder(_user("mara"))


def test_invitations_accepted_before_keep_their_cohorts_date(app):
    """D7: an account offered no period of its own (accepted before #849)
    is let in by its cohort's Free until, as before; no dialog."""
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid)
    mara = _user("mara")
    mara.plan = "free"
    _db.session.commit()
    assert _claim_by_date(app, "mara", code).status_code == 200
    assert _fp(app) is None
    assert _write(app).status_code == 201
    assert _background() == (True, True)
    r = _client(app, "peter").get(f"/api/admin/cohorts/{cid}/invitations")
    row = r.get_json()["invitations"][0]
    assert row["free_period"]["state"] == "by_date"
    cohort = _db.session.get(Cohort, cid)
    cohort.free_until = date.today() - timedelta(days=1)
    _db.session.commit()
    ch.forget_cohort_cache()
    assert _write(app).get_json()["error"] == "no_subscription"


# The first reflection's limit (D4, O2).

def _reflection_at_question(app, first_message=READY_MESSAGE):
    """mara opened her first reflection, said she is ready, and Loore's
    reply said the question. Returns (root id, the question reply)."""
    _not_started(app, first_message=first_message)
    opened = _reflect(app)
    yes = _write(app, parent_id=opened["opening_node_id"]).get_json()["id"]
    return opened["reflection_node_id"], _ai_reply(yes, QUESTION)


def _turns(app, parent, n):
    """n turns of mara's, each answered."""
    for _ in range(n):
        r = _write(app, parent_id=parent)
        assert r.status_code == 201, r.get_json()
        parent = _ai_reply(r.get_json()["id"], "An answer.")
    return parent


def test_the_limit_defaults_are_five_turns_and_two_recorded_hours(app):
    from backend.utils import free_period as fp
    from backend.config import Config
    assert Config.FIRST_REFLECTION_TURNS == 5
    assert Config.FIRST_REFLECTION_AUDIO_MINUTES == 120
    # The fallbacks, when the config holds nothing.
    saved = {k: app.config.pop(k, None) for k in (
        "FIRST_REFLECTION_TURNS", "FIRST_REFLECTION_AUDIO_MINUTES")}
    try:
        assert fp.turn_limit() == 5
        assert fp.audio_limit_seconds() == 120 * 60
    finally:
        for k, v in saved.items():
            if v is not None:
                app.config[k] = v


def test_turns_count_after_the_first_write(app):
    from backend.utils import free_period as fp
    _root, asked = _reflection_at_question(app)
    mara = _user("mara")
    usage = fp.reflection_usage(mara)
    # Her "yes" to "are you ready?" does not count.
    assert (usage.turns, usage.reached) == (0, False)
    tip = _turns(app, asked, fp.turn_limit() - 1)
    assert fp.reflection_usage(_user("mara")).turns_left == 1
    # The last turn's reply is asked for and closes the reflection.
    r = _write(app, parent_id=tip)
    assert r.status_code == 201
    last = r.get_json()["id"]
    r = _client(app, "mara").post(f"/api/nodes/{last}/llm",
                                  json={"source_mode": "textmode"})
    assert r.status_code in (200, 202), r.get_json()
    inv = CohortInvitation.query.first()
    assert inv.reflection_limit_at is not None
    closing = _ai_reply(last, "Thank you. The rest opens with your free "
                              "period.")
    # A turn past the limit is refused, with the limit's reason; the thread
    # stays readable.
    r = _write(app, parent_id=closing)
    assert r.status_code == 402
    assert r.get_json() == {"error": "free_period_not_started",
                            "reason": "first_reflection_limit",
                            "message": fp.LIMIT_MESSAGE}
    c = _client(app, "mara")
    assert c.get(f"/api/nodes/{closing}").status_code == 200
    body = c.get("/api/free-period").get_json()
    assert body["reflection"]["usage"]["limit_reached"] is True
    assert body["reflection"]["open"]["text"] == f"/node/{closing}"
    # Started: the reflection goes on, without a limit.
    _start(app)
    assert _write(app, parent_id=closing).status_code == 201
    assert c.get("/api/free-period").get_json()["reflection"][
        "usage"] is None


def test_an_opening_that_asked_the_question_counts_from_the_first_turn(app):
    from backend.utils import free_period as fp
    # FIRST_MESSAGE ends with the question itself (rows from before the
    # "are you ready" rule).
    _not_started(app, first_message=FIRST_MESSAGE)
    opened = _reflect(app)
    _turns(app, opened["opening_node_id"], 1)
    assert fp.reflection_usage(_user("mara")).turns == 1


def test_a_late_question_never_lowers_the_count(app):
    """The person talks before the question comes: those turns count
    (the count only grows)."""
    from backend.utils import free_period as fp
    _not_started(app)
    opened = _reflect(app)
    tip = _turns(app, opened["opening_node_id"], 3)
    assert fp.reflection_usage(_user("mara")).turns == 2
    late = _ai_reply(_db.session.get(Node, tip).parent_id, QUESTION)
    assert fp.reflection_usage(_user("mara")).turns == 2
    _turns(app, late, 1)
    assert fp.reflection_usage(_user("mara")).turns == 3


def test_a_long_entry_in_parts_is_one_turn(app):
    """Before the start, one write in the first reflection is at most the
    node cap (100,000 characters, what the apps send in one entry): a
    longer one is refused, not saved as a chain of parts. A chain of parts
    there (utils/node_split) still counts as one turn, and its reply goes
    under its last part as for any turn."""
    from datetime import datetime as _dt
    from backend.utils import free_period as fp
    from backend.utils.node_split import NODE_CHAR_CAP, PART_STEP
    _root, asked = _reflection_at_question(app)
    r = _client(app, "mara").post("/api/nodes/", json={
        "content": "word " * (NODE_CHAR_CAP // 5 * 2 + 10),
        "privacy_level": "private", "ai_usage": "chat", "parent_id": asked})
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["code"] == "first_reflection_entry_too_long"
    mara = _user("mara")
    start, parent = _dt.utcnow(), asked
    for i in range(3):
        part = Node(user_id=mara.id, human_owner_id=mara.id,
                    parent_id=parent, node_type="user",
                    privacy_level="private", ai_usage="chat",
                    created_at=start + i * PART_STEP)
        part.set_content("word " * 100)
        _db.session.add(part)
        _db.session.commit()
        parent = part.id
    usage = fp.reflection_usage(_user("mara"))
    assert usage.turns == 1
    tip = max(n.id for n in Node.query.filter(
        Node.node_type == "user", Node.id > asked))
    assert fp.reply_allowed(_user("mara"), tip)


def test_without_the_question_every_turn_after_the_first_counts(app):
    from backend.utils import free_period as fp
    _not_started(app)
    opened = _reflect(app)
    _turns(app, opened["opening_node_id"], 3)
    assert fp.reflection_usage(_user("mara")).turns == 2


def test_recorded_minutes_reach_the_limit(app):
    from backend.utils import free_period as fp
    _root, asked = _reflection_at_question(app)

    def recorded(node_id, seconds):
        # The transcription's cost rows, as the transcription task writes
        # them (the real finalize: test_free_period_recorded_time.py).
        for s in seconds:
            _db.session.add(APICostLog(
                user_id=_user("mara").id, model_id="gpt-4o-transcribe",
                request_type="transcription", audio_duration_seconds=s,
                cost_microdollars=1))
        _db.session.commit()
    r = _write(app, parent_id=asked)
    node = _db.session.get(Node, r.get_json()["id"])
    limit = fp.audio_limit_seconds()
    recorded(node.id, [limit - 60.0])
    assert not fp.reflection_usage(_user("mara")).reached
    reply = _ai_reply(node.id, "An answer.")
    node2 = _db.session.get(Node, _write(app, parent_id=reply).get_json()[
        "id"])
    recorded(node2.id, [61.0])
    usage = fp.reflection_usage(_user("mara"))
    assert usage.turns == 2 and usage.reached
    reply2 = _ai_reply(node2.id, "Closing.")
    r = _write(app, parent_id=reply2)
    assert r.status_code == 402
    assert r.get_json()["reason"] == "first_reflection_limit"
    app.config["FIRST_REFLECTION_AUDIO_MINUTES"] = limit // 60 + 60
    assert _write(app, parent_id=reply2).status_code == 201


def test_the_model_is_told_the_limit_and_when_to_close(app):
    from backend.utils import free_period as fp
    _root, asked = _reflection_at_question(app)
    mara = _user("mara")
    # Before any counted turn: nothing.
    assert fp.reflection_note(mara.id, asked) is None
    tip = asked
    notes = []
    limit = fp.turn_limit()
    for _ in range(limit):
        w = _write(app, parent_id=tip).get_json()["id"]
        notes.append(fp.reflection_note(mara.id, w))
        tip = _ai_reply(w, "An answer.")
    assert notes[0] == fp.LIMIT_NOTE_TURNS.format(left=limit - 1)
    assert notes[limit - 3] == fp.LIMIT_NOTE_TURNS.format(left=2)
    assert notes[limit - 2] == fp.LIMIT_NOTE_ONE
    assert notes[limit - 1] == fp.LIMIT_NOTE_LAST
    assert "close the reflection" in notes[-1]
    assert "free period" in notes[-1]
    # Outside the reflection, or once started: no note.
    assert fp.reflection_note(_user("ben").id, tip) is None
    _start(app)
    assert fp.reflection_note(mara.id, tip) is None


def test_says_question_matches_the_words_not_the_punctuation():
    from backend.utils.free_period import says_question
    q = "What would you build if nobody watched?"
    assert says_question("What would you build, if nobody watched", q)
    assert says_question("So: what would you build if nobody watched?", q)
    assert not says_question("Are you ready for the question?", q)
    assert not says_question("", q)
    assert not says_question("short", "short")


def test_the_founder_sees_each_persons_period_and_the_funnel(app):
    cid, code = _not_started(app)
    c = _client(app, "peter")
    row = c.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"][0]
    assert row["free_period"] == {"state": "not_started", "days": 14,
                                  "started_at": None, "ends_at": None}
    funnel = c.get(f"/api/admin/cohorts/{cid}").get_json()["cohort"]["funnel"]
    assert funnel == {"invitations": 1, "opened": 1, "signed_in": 1,
                      "reflection_started": 0, "reflection_finished": 0,
                      "free_period_started": 0}
    _reflect(app)
    _start(app)
    row = c.get(f"/api/admin/cohorts/{cid}/invitations").get_json()[
        "invitations"][0]
    assert row["free_period"]["state"] == "running"
    assert row["free_period"]["ends_at"]
    funnel = c.get(f"/api/admin/cohorts/{cid}").get_json()["cohort"]["funnel"]
    assert funnel["reflection_started"] == 1
    assert funnel["free_period_started"] == 1
    # Times and counts only: nothing of the reflection.
    assert set(row["free_period"]) == {"state", "days", "started_at",
                                       "ends_at"}


def test_replies_before_the_start_are_limited_to_the_persons_own_turns(app):
    """Before the start a reply is asked for only under the reflection's
    root or one of the person's own writes in it, one live reply under
    each, and none under a write made once the limit was reached."""
    from backend.utils import free_period as fp
    from backend.utils.subscriptions import ai_replies_allowed
    _root, asked = _reflection_at_question(app)
    opened = CohortInvitation.query.first()
    root, opening = opened.reflection_node_id, opened.reflection_reply_node_id
    mara = _user("mara")

    def allowed(parent, reply_id=None):
        return ai_replies_allowed(_user("mara"), parent_id=parent,
                                  reply_id=reply_id)
    # Under Loore's own replies (the opening, the question, a closing):
    # never, whatever else waits for a reply.
    w = _write(app, parent_id=asked).get_json()["id"]
    for target in (opening, asked):
        assert not allowed(target), target
    # Under the root: only while it holds no live reply (the first message
    # is there).
    assert not allowed(root)
    # Under her own write: once; a failed one may be asked for again.
    assert allowed(w)
    failed = _ai_reply(w, "", status="failed")
    assert allowed(w)
    live = _ai_reply(w, "An answer.")
    assert not allowed(w)
    # Its own run (the task's check) does not count itself.
    assert allowed(w, reply_id=live)
    assert failed
    # Not in her thread, or not hers: never.
    assert not allowed(999999)
    ben = _user("ben")
    ben.plan = "free"
    _db.session.commit()
    assert not ai_replies_allowed(_user("ben"), parent_id=w)
    # The limit: the turns up to it, then a write made after it (as a
    # recording under way when it was reached would leave) gets no reply.
    limit = fp.turn_limit()
    tip = _turns(app, live, limit - 1)
    usage = fp.reflection_usage(_user("mara"))
    assert usage.turns == limit and usage.reached
    late = Node(user_id=mara.id, human_owner_id=mara.id, parent_id=tip,
                node_type="user", privacy_level="private", ai_usage="chat")
    late.set_content("after the limit")
    _db.session.add(late)
    _db.session.commit()
    assert not allowed(late.id)
    # The last turn's own reply (it closes the reflection) was allowed
    # before it existed.
    last_turn = _db.session.get(Node, tip).parent_id
    assert allowed(last_turn, reply_id=tip)


def test_one_free_run_per_account(app):
    """An account that had a subscription's trial (or an alpha tester's
    month, or a payment) is not offered free days to start, and an
    account that started its free days gets no card trial after them."""
    from backend.utils import free_period as fp
    for used in ({"subscription_trial_used": True},
                 {"subscription_trial_start": datetime.utcnow()},
                 {"subscription_ever_paid": True},
                 {"alpha_free_granted_at": datetime.utcnow()}):
        _db.session.rollback()
        mara = _user("mara")
        if mara is None:
            _not_started(app)
            mara = _user("mara")
        for key in ("subscription_trial_used", "subscription_trial_start",
                    "subscription_ever_paid", "alpha_free_granted_at"):
            setattr(mara, key, False if key.endswith(("_used", "_paid"))
                    else None)
        for key, value in used.items():
            setattr(mara, key, value)
        _db.session.commit()
        ch.forget_cohort_cache()
        r = _start(app)
        assert r.status_code == 409, used
        assert r.get_json()["code"] == "free_period_used", used
        assert not fp.start(_user("mara"))
        assert _fp(app) is None, used
        assert _user("mara").free_period_started_at is None
    # The other way round: free days started, then no card trial.
    mara = _user("mara")
    for key in ("subscription_trial_used", "subscription_ever_paid"):
        setattr(mara, key, False)
    mara.subscription_trial_start = None
    mara.alpha_free_granted_at = None
    _db.session.commit()
    ch.forget_cohort_cache()
    assert _start(app).status_code == 200
    from backend.utils.stripe_billing import checkout_session_params
    app.config["SUBSCRIPTION_TRIAL_DAYS"] = 14
    params = checkout_session_params(_user("mara"), "standard", "price_x",
                                     app.config)
    assert "trial_period_days" not in params["subscription_data"]
    assert "trial_end" not in params["subscription_data"]


def test_the_reflections_prompt_says_what_the_period_costs(app):
    """The prompt's line on cost, filled when the thread is made: with
    payments on, the period the person starts, its days and the price the
    dialog names (O1); off, the line as it was (no price goes live
    before the Beta)."""
    from backend.utils import free_period as fp
    app.config["SUBSCRIPTION_PRICE_CENTS_STANDARD"] = 3000
    app.config["PAYMENTS_ENABLED"] = False
    off = ch.reflection_prompt_text("Peter", LETTER, QUESTION)
    assert fp.COST_LINE_WITHOUT_PAYMENTS in off
    assert "$" not in off and "{free_period_cost}" not in off
    app.config["PAYMENTS_ENABLED"] = True
    on = ch.reflection_prompt_text("Peter", LETTER, QUESTION, free_days=21)
    assert "starts their free period" in on and "21 days" in on
    # The default names no price (Peter, 2026-12-13).
    assert "$" not in on
    assert "when they end, it offers a subscription" in on
    app.config["FREE_PERIOD_DIALOG_SHOWS_PRICE"] = True
    priced = ch.reflection_prompt_text("Peter", LETTER, QUESTION)
    assert "$30 a month plus tax where it applies" in priced
    app.config["FREE_PERIOD_DIALOG_SHOWS_PRICE"] = False
    plain = ch.reflection_prompt_text("Peter", LETTER, QUESTION)
    assert "$" not in plain and "14 days" in plain
    assert "tells them the price" not in plain


# ── A prepared account on "alpha" gets the free period (#849, A.180) ────
#
# An account prepared while payments were off was made on the "alpha"
# plan (models._default_plan). Invited and accepted after payments are on,
# it would have access of its own and no free period. When the founder
# adds the invitation, Loore records whether nobody had signed in to the
# account yet (prepared_accounts.is_prepared); at the acceptance, with
# payments on, such an account still on "alpha" (no alpha month, not an
# admin) moves to "free" before its free period is offered. The alpha
# testers' month is not given to it either.

def _prepared(app, name="dana", plan="alpha", approved=True):
    """An account prepared ahead of its owner (a pre-fill while payments
    were off): on *plan*, never signed in to; approved or still waiting
    for the admin's approval."""
    user = User(username=name, twitter_id=X_IDS[name], twitter_handle=name,
                approved=approved, plan=plan, default_ai_usage="chat")
    _db.session.add(user)
    _db.session.commit()
    return user


def _alpha_month_running():
    """The alpha testers' month has been given (another account has it)."""
    now = datetime.utcnow()
    tester = User(username="tester", approved=True, plan="free",
                  alpha_free_granted_at=now,
                  alpha_free_start=now - timedelta(days=1),
                  alpha_free_until=now + timedelta(days=29))
    _db.session.add(tester)
    _db.session.commit()
    return tester


@pytest.mark.parametrize("approved", [True, False])
def test_a_prepared_alpha_account_gets_the_dialog_and_the_days(app, approved):
    dana = _prepared(app, approved=approved)
    app.config["PAYMENTS_ENABLED"] = True
    app.config.setdefault("SUBSCRIPTION_PRICE_CENTS_STANDARD", 3000)
    _alpha_month_running()
    cid = _cohort(app)
    code = _invite(app, cid, handle="dana")
    inv = _inv(code)
    assert inv.account_prepared is True
    # Not swept into the alpha testers' month at the invitation: it leaves
    # "alpha" there, with payments on.
    dana = _user("dana")
    assert dana.alpha_free_granted_at is None and dana.plan == "free"
    assert _claim(app, "dana", code).status_code == 200
    dana = _user("dana")
    assert dana.plan == "free"
    fp = _client(app, "dana").get("/api/dashboard/").get_json()[
        "user"]["free_period"]
    assert fp["state"] == "not_started" and fp["days"] == 14
    # The gate holds it until the start; then it is in.
    r = _client(app, "dana").post("/api/nodes/", json={
        "content": "x", "privacy_level": "private", "ai_usage": "chat"})
    assert r.get_json()["error"] == "free_period_not_started"
    assert _client(app, "dana").post("/api/free-period/start",
                                     json={}).status_code == 200
    r = _client(app, "dana").post("/api/nodes/", json={
        "content": "x", "privacy_level": "private", "ai_usage": "chat"})
    assert r.status_code == 201


def test_an_account_someone_used_keeps_its_plan(app):
    ben = _user("ben")   # signed in before: a last-seen on record
    ben.last_seen_at = datetime.utcnow()
    ben.plan = "alpha"
    _db.session.commit()
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid, handle="ben")
    assert _inv(code).account_prepared is False
    assert _claim(app, "ben", code).status_code == 200
    ben = _user("ben")
    assert ben.plan == "alpha"
    assert _client(app, "ben").get("/api/dashboard/").get_json()[
        "user"]["free_period"] is None


def test_with_payments_off_nothing_moves(app):
    _prepared(app)
    cid = _cohort(app)
    code = _invite(app, cid, handle="dana")
    assert _inv(code).account_prepared is True
    assert _claim(app, "dana", code).status_code == 200
    assert _user("dana").plan == "alpha"


def test_the_alpha_month_command_leaves_prepared_accounts_out(app):
    from backend.utils.subscriptions import alpha_free_month_candidates
    dana = _prepared(app)
    chidi = _user("chidi")
    chidi.plan = "alpha"
    chidi.last_seen_at = datetime.utcnow()
    _db.session.commit()
    names = {u.username for u in alpha_free_month_candidates()}
    assert "chidi" in names
    assert dana.username not in names


# One rule for prepared accounts on "alpha" (A.180, second round): with
# payments on, an approved account prepared ahead of its owner that nobody
# has signed in to, on "alpha" without an alpha month and not an admin,
# moves to "free": when the founder adds an invitation for it, in the
# alpha-month command, when it is let in later (convert_if_alpha), and at
# the first sign-in to it. An account someone used is never moved.

def _x_sign_in_end(app, name):
    """The end of an X sign-in to *name*'s account (routes/auth)."""
    from backend.routes.auth import _finish_x_sign_in
    with app.test_request_context("/auth/x/callback"):
        _finish_x_sign_in(_user(name), False, None, name)


def test_an_invited_prepared_account_never_keeps_alpha(app):
    """Invited with payments on, signed in, never accepting: the account
    is not let in on "alpha" (it has the subscribe page)."""
    _prepared(app)
    app.config["PAYMENTS_ENABLED"] = True
    cid = _cohort(app)
    code = _invite(app, cid, handle="dana")
    assert _inv(code).account_prepared is True
    assert _user("dana").plan == "free"
    r = _client(app, "dana").post("/api/nodes/", json={
        "content": "x", "privacy_level": "private", "ai_usage": "chat"})
    assert r.status_code == 402
    assert r.get_json()["error"] == "no_subscription"


def test_the_first_sign_in_to_a_prepared_account_leaves_alpha(app):
    _prepared(app)
    app.config["PAYMENTS_ENABLED"] = True
    _x_sign_in_end(app, "dana")
    dana = _user("dana")
    assert dana.plan == "free" and dana.alpha_free_granted_at is None
    # Its owner signed in: not again, and nothing else moves.
    dana.plan = "alpha"
    _db.session.commit()
    _x_sign_in_end(app, "dana")
    assert _user("dana").plan == "alpha"


def test_an_account_someone_used_is_never_moved(app):
    chidi = _user("chidi")
    chidi.plan = "alpha"
    chidi.last_seen_at = datetime.utcnow()
    _db.session.commit()
    app.config["PAYMENTS_ENABLED"] = True
    _x_sign_in_end(app, "chidi")
    assert _user("chidi").plan == "alpha"
    cid = _cohort(app)
    code = _invite(app, cid, handle="chidi")
    assert _inv(code).account_prepared is False
    assert _user("chidi").plan == "alpha"
    from backend.utils.prepared_accounts import leave_alpha
    assert not leave_alpha(_user("chidi"))


def test_with_payments_off_the_sign_in_moves_nothing(app):
    _prepared(app)
    _x_sign_in_end(app, "dana")
    assert _user("dana").plan == "alpha"


def test_the_alpha_month_command_moves_prepared_accounts_to_free(app):
    from backend.billing_cli import alpha_free_month_command
    app.config["PAYMENTS_ENABLED"] = True
    _prepared(app)
    chidi = _user("chidi")
    chidi.plan = "alpha"
    chidi.last_seen_at = datetime.utcnow()
    # ben has signed in before too (the fixture's accounts never did).
    _user("ben").last_seen_at = datetime.utcnow()
    _db.session.commit()
    result = app.test_cli_runner().invoke(
        alpha_free_month_command, ["--start", "2026-12-20", "--apply"])
    assert result.exit_code == 0, result.output
    assert ("1 prepared account(s) nobody has signed in to move to the "
            "free plan without the month:\n  dana\n") in result.output
    dana, chidi = _user("dana"), _user("chidi")
    assert dana.plan == "free" and dana.alpha_free_granted_at is None
    assert chidi.plan == "free" and chidi.alpha_free_granted_at is not None


def test_let_in_later_a_prepared_account_gets_no_alpha_month(app):
    from backend.utils.subscriptions import convert_if_alpha
    app.config["PAYMENTS_ENABLED"] = True
    _alpha_month_running()
    dana = _prepared(app)
    assert convert_if_alpha(dana) is False
    assert dana.plan == "free" and dana.alpha_free_granted_at is None


def test_an_invitation_from_before_is_covered_by_the_first_sign_in(app):
    """account_prepared NULL (an invitation from before A.180): the claim
    cannot tell, so it moves nothing; the first sign-in with payments on
    did it already."""
    _prepared(app)
    cid = _cohort(app)
    code = _invite(app, cid, handle="dana")   # payments off: stays alpha
    inv = _inv(code)
    inv.account_prepared = None
    _db.session.commit()
    assert _user("dana").plan == "alpha"
    app.config["PAYMENTS_ENABLED"] = True
    app.config.setdefault("SUBSCRIPTION_PRICE_CENTS_STANDARD", 3000)
    _x_sign_in_end(app, "dana")
    assert _user("dana").plan == "free"
    assert _claim(app, "dana", code).status_code == 200
    fp = _client(app, "dana").get("/api/dashboard/").get_json()[
        "user"]["free_period"]
    assert fp["state"] == "not_started"


# Every sign-in finisher asks the rule (A.180, third round): the email
# link (web and iPhone; the invite question's email branch finishes the
# same way) and a restore, as the X sign-in; and an account not approved
# yet moves at its owner's first sign-in, so a later approval finds
# "free".

def _email_sign_in_end(app, name, email):
    """The end of an email-link sign-in to *name*'s account."""
    from backend.routes.auth import _finish_email_sign_in
    with app.test_request_context("/auth/magic-link/verify"):
        _finish_email_sign_in(_user(name), email, None, None)


def test_an_email_sign_in_to_a_prepared_account_leaves_alpha(app):
    dana = _prepared(app)
    dana.email = "dana@example.com"
    _db.session.commit()
    app.config["PAYMENTS_ENABLED"] = True
    _email_sign_in_end(app, "dana", "dana@example.com")
    dana = _user("dana")
    assert dana.plan == "free" and dana.alpha_free_granted_at is None
    # The sign-in was recorded after the move: not prepared any more.
    from backend.utils.prepared_accounts import is_prepared
    assert not is_prepared(dana)


def test_an_email_sign_in_with_payments_off_moves_nothing(app):
    dana = _prepared(app)
    dana.email = "dana@example.com"
    _db.session.commit()
    _email_sign_in_end(app, "dana", "dana@example.com")
    assert _user("dana").plan == "alpha"


def test_a_restore_sign_in_to_a_prepared_account_leaves_alpha(
        app, monkeypatch):
    import time
    from flask import session
    from backend.routes import account_deletion as acc
    dana = _prepared(app)
    dana.deleted_at = datetime.utcnow()
    _db.session.commit()
    app.config["PAYMENTS_ENABLED"] = True

    def restore_account(user):
        user.deleted_at = None
        _db.session.commit()
        return True
    monkeypatch.setattr(acc, "restore_account", restore_account)
    with app.test_request_context("/api/account/restore", method="POST"):
        session[acc.RESTORE_SESSION_KEY] = {"user_id": dana.id,
                                            "at": time.time()}
        response = acc.restore()
        assert response[1] == 200
    assert _user("dana").plan == "free"


def test_a_prepared_account_approved_after_its_first_sign_in_is_free(app):
    """Not approved yet when its owner first signs in: it moves then, and
    the admin's approval later finds "free" (no alpha month)."""
    from backend.utils.subscriptions import convert_if_alpha
    app.config["PAYMENTS_ENABLED"] = True
    _alpha_month_running()
    _prepared(app, approved=False)
    _x_sign_in_end(app, "dana")
    dana = _user("dana")
    assert dana.plan == "free"
    dana.approved = True
    convert_if_alpha(dana)
    _db.session.commit()
    dana = _user("dana")
    assert dana.plan == "free" and dana.alpha_free_granted_at is None
