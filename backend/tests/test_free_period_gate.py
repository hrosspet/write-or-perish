"""The free period that starts per person (#849, D2): until the person
starts it, only their letter and their first reflection are open, plus
what an account without a subscription can always do. Every /api and
/media route of the real app answers such an account 402
{"error": "free_period_not_started"} except the short list below, and
the routes about a node, a draft or a recording answer it only for the
first reflection's thread.

The gate is a before_request hook of create_app() (utils/subscriptions.
refuse_not_let_in → utils/free_period.refuse_before_start), so this test
builds the real app (sqlite in memory, the celery glue stubbed, as
test_payments_gate.py does) and walks its URL map. A refused request never
reaches its view, so walking every route changes nothing.
"""
import os
import sys
from datetime import datetime, timedelta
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

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Cohort, CohortInvitation, Draft, Node, NodeTranscriptChunk, User,
)
import backend.models as _real_backend_models  # noqa: E402
from backend.tests.test_payments_gate import (  # noqa: E402
    EXPECTED_OPEN as NO_SUBSCRIPTION_OPEN, OPEN_PREFIXES,
    _routes, _stubbed_backend_modules,
)

# Open to an account held before its start, whatever it names: the
# subscription gate's own list (above), the letter's and the invited
# person's routes, and these.
EXPECTED_OPEN = NO_SUBSCRIPTION_OPEN | {
    ("GET", "/api/free-period"),
    ("POST", "/api/free-period/start"),
    ("GET", "/api/drafts/interrupted"),
    ("GET", "/api/voice/timing/clock"),
    ("POST", "/api/voice/timing"),
    ("GET", "/api/nodes/models"),
    ("GET", "/api/nodes/default-model"),
    ("GET", "/api/export/profile-progress"),
    ("GET", "/api/read/sources"),
    ("GET", "/api/voice/refusal/<code>.mp3"),
    ("GET", "/api/voices"),
    ("GET", "/api/voices/<voice_id>.mp3"),
}
EXPECTED_OPEN_PREFIXES = OPEN_PREFIXES + (
    "/api/cohort/", "/api/invitation/",
    # Public, whoever reads it: the page of a person somebody wrote to.
    "/api/introductions/page/")


def _affected(k):
    return (k == "flask_login" or k.startswith("backend.routes")
            or k == "backend.models")


@pytest.fixture
def real_app(monkeypatch):
    stubs = _stubbed_backend_modules()
    for k in stubs:
        del sys.modules[k]
    saved = {k: sys.modules[k] for k in list(sys.modules) if _affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for _k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[_k]
    import backend.config as _config
    monkeypatch.setattr(_config.Config, "SQLALCHEMY_DATABASE_URI",
                        "sqlite:///:memory:")
    from backend import create_app
    app = create_app()
    app.config["TESTING"] = True
    app.config["PAYMENTS_ENABLED"] = True
    app.config["COHORT_V1"] = True
    app.config["DEPLOY_ENV"] = "testing"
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
    sys.modules.update(stubs)


def _held():
    """mara accepted her invitation; her first reflection (made ahead:
    the prompt node and Loore's first message) is in her account; her
    free period has not started. Node 1 is someone else's, so the URL
    walk's ids (1, "x") are outside her thread."""
    other = User(username="other", approved=True, accepted_terms_version="x")
    founder = User(username="founder", approved=True, is_admin=True,
                   accepted_terms_version="x")
    _db.session.add_all([other, founder])
    _db.session.flush()
    elsewhere = Node(user_id=other.id, human_owner_id=other.id,
                     node_type="user", privacy_level="private")
    elsewhere.set_content("not hers")
    _db.session.add(elsewhere)
    mara = User(username="mara", approved=True, accepted_terms_version="x",
                plan="free", free_period_source="cohort", free_period_days=14)
    _db.session.add(mara)
    _db.session.flush()
    root = Node(user_id=mara.id, human_owner_id=mara.id, node_type="user",
                privacy_level="private", ai_usage="chat",
                prompt_key="cohort_first_reflection")
    root.set_content("the reflection's prompt")
    _db.session.add(root)
    _db.session.flush()
    opening = Node(user_id=other.id, human_owner_id=mara.id,
                   parent_id=root.id, node_type="llm", llm_model="gpt-5",
                   llm_task_status="completed", privacy_level="private",
                   ai_usage="chat")
    opening.set_content("Welcome. Are you ready for the question?")
    _db.session.add(opening)
    cohort = Cohort(name="December", owner_user_id=founder.id, free_days=14)
    _db.session.add(cohort)
    _db.session.flush()
    _db.session.add(CohortInvitation(
        cohort_id=cohort.id, code="c" * 32, x_handle="mara",
        user_id=mara.id, claimed_at=datetime.utcnow(),
        reflection_node_id=root.id, reflection_reply_node_id=opening.id,
        reflection_started_at=datetime.utcnow()))
    _db.session.commit()
    assert elsewhere.id == 1
    return mara, root, opening


def _client(app, user):
    from flask import g
    g.pop("_login_user", None)
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["_user_id"] = str(user.get_id())
        sess["_fresh"] = True
    return c


def _is_open(method, rule):
    path = rule.rstrip("/")
    return ((method, rule) in EXPECTED_OPEN
            or any(path == p.rstrip("/") or path.startswith(p.rstrip("/") + "/")
                   for p in EXPECTED_OPEN_PREFIXES))


def test_every_other_route_answers_the_dialogs_code(real_app):
    from backend.utils import free_period
    mara, _root, _opening = _held()
    assert free_period.before_start(mara)
    routes = _routes(real_app)
    assert len(routes) > 150
    refused = 0
    for method, rule, url in routes:
        if _is_open(method, rule):
            continue
        r = _client(real_app, mara).open(url, method=method, json={})
        assert r.status_code == 402, (method, rule, r.status_code)
        assert r.get_json()["error"] == "free_period_not_started", (
            method, rule)
        refused += 1
    assert refused > 150


def test_the_open_routes_are_exactly_these(real_app):
    rules = {(m, r) for m, r, _u in _routes(real_app)}
    for pair in EXPECTED_OPEN:
        assert pair in rules, pair


def _gate(app, user, method, path, **kw):
    """utils/free_period.refuse_before_start for one request, without its
    view: None (open) or the 402's body."""
    from backend.utils import free_period
    with app.test_request_context(path, method=method, **kw):
        refused = free_period.refuse_before_start(user, __import__(
            "flask").request)
        return None if refused is None else refused[0].get_json()


def test_the_first_reflections_own_calls_are_open(real_app):
    mara, root, opening = _held()
    draft = Draft(user_id=mara.id, session_id="s" * 16, parent_id=opening.id,
                  content="", streaming_status="recording")
    _db.session.add(draft)
    _db.session.commit()
    uid = mara.id
    open_calls = [
        ("GET", f"/api/nodes/{root.id}"), ("GET", f"/api/nodes/{opening.id}"),
        ("GET", f"/api/nodes/{opening.id}/llm-status"),
        ("GET", f"/api/nodes/{opening.id}/tts-chapters"),
        ("GET", f"/api/nodes/{opening.id}/audio"),
        ("GET", f"/api/nodes/{opening.id}/resolve-quotes"),
        ("POST", f"/api/nodes/{opening.id}/tts"),
        ("POST", f"/api/nodes/{opening.id}/llm"),
        ("GET", f"/api/sse/nodes/{opening.id}/tts-stream"),
        ("GET", f"/api/sse/nodes/{opening.id}/llm-stream"),
        ("POST", f"/api/voice/from-node/{opening.id}"),
        ("GET", f"/api/voice/availability?parent={opening.id}"),
        ("GET", f"/api/voice/approval-announcement?node={opening.id}"),
        ("GET", f"/api/tool-approvals?node={opening.id}"),
        ("GET", f"/api/drafts/?parent_id={opening.id}"),
        ("DELETE", f"/api/drafts/?parent_id={opening.id}"),
        ("POST", f"/api/drafts/streaming/{draft.session_id}/audio-chunk"),
        ("POST", f"/api/drafts/streaming/{draft.session_id}/finalize"),
        ("POST", f"/api/drafts/streaming/{draft.session_id}/settings"),
        ("GET", f"/api/drafts/streaming/{draft.session_id}/status"),
        ("GET", f"/api/sse/drafts/{draft.session_id}/transcription-stream"),
        ("GET", f"/media/user/{uid}/node/{opening.id}/tts.mp3"),
        ("GET", f"/media/nodes/{uid}/{opening.id}/chunk_0001.webm"),
    ]
    for method, path in open_calls:
        assert _gate(real_app, mara, method, path) is None, (method, path)
    # An edit only withdraws an entry from the AI (the rest:
    # test_free_period_limit_rules.py).
    assert _gate(real_app, mara, "PUT", f"/api/nodes/{opening.id}",
                 json={"content": opening.get_content(),
                       "ai_usage": "none"}) is None
    writes = [
        ("POST", "/api/nodes/", {"parent_id": opening.id, "content": "x"}),
        ("POST", "/api/drafts/", {"parent_id": opening.id, "content": "x"}),
        ("POST", "/api/drafts/streaming/init", {"parent_id": opening.id}),
        ("POST", "/api/voice/", {"parent_id": opening.id, "content": "x"}),
    ]
    for method, path, body in writes:
        assert _gate(real_app, mara, method, path, json=body) is None, path
    # The same calls about anything else are closed.
    for method, path in [("GET", "/api/nodes/1"), ("POST", "/api/nodes/1/llm"),
                         ("GET", "/api/voice/availability?parent=1"),
                         ("GET", "/api/drafts/?parent_id=1"),
                         ("GET", f"/media/user/{uid}/node/1/tts.mp3"),
                         ("GET", f"/media/drafts/{uid}/s/chunk.webm")]:
        assert _gate(real_app, mara, method, path)["error"] == \
            "free_period_not_started", path
    for body in ({"parent_id": 1, "content": "x"}, {"content": "a new thread"}):
        assert _gate(real_app, mara, "POST", "/api/nodes/", json=body)[
            "error"] == "free_period_not_started"
    # A dictation's text stays private there, as an entry (A.245).
    assert _gate(real_app, mara, "POST",
                 f"/api/drafts/streaming/{draft.session_id}/settings",
                 json={"privacy_level": "public"})["code"] == \
        "first_reflection_private"
    # An audio file is craft mode's, also in the thread.
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 data={"parent_id": str(opening.id)}) is not None
    # A new recording without a thread starts a new one: outside.
    assert _gate(real_app, mara, "POST", "/api/drafts/streaming/init",
                 json={"label": "Voice"}) is not None


def test_the_glean_menu_is_open_and_a_glean_is_not(real_app, monkeypatch):
    """Glean's three sources on for everyone, as from the launch: the
    thread's page and Voice ask by themselves what is waiting in each
    (GleanSourceGroup.js), so that request is answered; a press on Glean
    starts one of the routes below, and there the dialog comes."""
    from backend.models import SentinelLogin
    for switch in ("GLEAN_FOR_ALL", "NEWS_GLEAN_V1", "NEWS_GLEAN_FOR_ALL",
                   "WORLD_RISKS_FOR_ALL"):
        monkeypatch.setitem(real_app.config, switch, True)
    monkeypatch.setitem(real_app.config, "SENTINEL_SITE",
                        "https://monitor.example")
    mara, _root, opening = _held()
    sign_in = SentinelLogin(site="https://monitor.example")
    sign_in.set_token("tok")
    _db.session.add(sign_in)
    _db.session.commit()
    c = _client(real_app, mara)
    me = c.get("/api/dashboard/").get_json()["user"]
    assert me["free_period"]["state"] == "not_started"
    assert [s["key"] for s in me["glean_sources"]] == [
        "people", "news", "world_risks"]
    r = c.get("/api/read/sources")
    assert r.status_code == 200, r.get_json()
    assert [s["key"] for s in r.get_json()["sources"]] == [
        "people", "news", "world_risks"]
    before = Node.query.count()
    for path in ("/api/read/start",
                 f"/api/read/from-node/{opening.id}",
                 f"/api/read/news/from-node/{opening.id}",
                 f"/api/read/world-risks/from-node/{opening.id}",
                 f"/api/read/{opening.id}/rerun"):
        r = c.post(path, json={})
        assert r.status_code == 402, (path, r.status_code)
        assert r.get_json()["error"] == "free_period_not_started", path
    assert Node.query.count() == before


def test_a_write_after_the_limit_answers_with_its_reason(real_app):
    from backend.utils import free_period
    mara, root, opening = _held()
    real_app.config["FIRST_REFLECTION_TURNS"] = 1
    # Without a reply that said the question, her first write answers
    # "are you ready?" and the second counts.
    # A second apart: one made exactly PART_STEP after the other would count
    # as the next part of a long entry.
    parent = opening.id
    for n in range(1, 3):
        write = Node(user_id=mara.id, human_owner_id=mara.id,
                     parent_id=parent, node_type="user",
                     privacy_level="private", ai_usage="chat",
                     created_at=opening.created_at + timedelta(seconds=n))
        write.set_content("a turn")
        _db.session.add(write)
        _db.session.commit()
        parent = write.id
    assert free_period.reflection_usage(mara).reached
    body = _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": parent, "content": "x"})
    assert body == {"error": "free_period_not_started",
                    "reason": "first_reflection_limit",
                    "message": free_period.LIMIT_MESSAGE}
    assert _gate(real_app, mara, "POST", "/api/drafts/streaming/init",
                 json={"parent_id": parent})["reason"] == \
        "first_reflection_limit"
    # Reading stays open.
    assert _gate(real_app, mara, "GET", f"/api/nodes/{parent}") is None
    assert CohortInvitation.query.first().reflection_limit_at is not None


class TestSendPressedAgain:
    """#1008, through the gate and the route together: the person's last
    turn was saved and its answer got lost. The second press gets that
    entry; whatever would save another one meets the limit."""

    BODY = {"content": "a turn", "send_key": "k", "privacy_level": "private",
            "ai_usage": "chat"}

    @pytest.fixture
    def turn(self, real_app):
        """send(...): a request about the last turn, through the app."""
        mara, root, opening = _held()
        real_app.config["FIRST_REFLECTION_TURNS"] = 1
        uid = mara.id
        first = Node(user_id=uid, human_owner_id=uid, parent_id=opening.id,
                     node_type="user", privacy_level="private",
                     ai_usage="chat")
        first.set_content("I am ready.")
        _db.session.add(first)
        _db.session.commit()
        place = first.id

        def send(session=None, without=(), **changes):
            body = {**self.BODY, "parent_id": place, **changes}
            for key in without:
                del body[key]
            path = (f"/api/drafts/streaming/{session}/save-as-node"
                    if session else "/api/nodes/")
            return _client(real_app, _db.session.get(User, uid)).post(
                path, json=body)

        def record(session, text="a turn"):
            draft = Draft(user_id=uid, session_id=session, parent_id=place,
                          streaming_status="completed",
                          privacy_level="private", ai_usage="chat")
            draft.set_content(text)
            _db.session.add_all([draft, NodeTranscriptChunk(
                session_id=session, chunk_index=0, status="completed")])
            _db.session.commit()
            return session
        def full():
            """The conversation is at its length cap: the limit a save of
            an open recording meets (a start meets the turns')."""
            from backend.utils import free_period
            real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = \
                free_period.conversation_tokens(_db.session.get(Node, place))
        send.record, send.place, send.full = record, place, full
        return send

    @staticmethod
    def _refused(answer, count):
        assert answer.status_code == 402, answer.get_json()
        assert answer.get_json()["error"] == "free_period_not_started"
        assert Node.query.count() == count

    @pytest.mark.parametrize("without", [(), ("content",)])
    def test_a_recording(self, turn, without):
        session = turn.record("s" * 16)
        first = turn(session, without)
        assert first.status_code == 201, first.get_json()
        count = Node.query.count()
        turn.full()

        again = turn(session, without)
        assert again.status_code == 201
        assert again.get_json() == first.get_json()
        assert Node.query.count() == count

        # The same key with a second recording, open and with the same
        # words, said in the request or only on its row.
        turn.record("t" * 16)
        for left_out in ((), ("content",), ("send_key",)):
            self._refused(turn("t" * 16, left_out), count)
        # The honest press still gets its answer after that.
        assert turn(session, without).get_json() == first.get_json()

    def test_a_typed_turn(self, turn):
        first = turn()
        assert first.status_code == 201, first.get_json()
        count = Node.query.count()
        assert turn().get_json() == first.get_json()
        for change in ({"content": "another"}, {"send_key": "l"},
                       {"send_key": None}, {"ai_usage": "train"},
                       {"parent_id": first.get_json()["id"]}):
            self._refused(turn(**change), count)
        # Its key with a recording of the same words.
        turn.full()
        self._refused(turn(turn.record("t" * 16)), count)
        assert Node.query.count() == count

    def test_an_entry_deleted_since_is_not_an_answer(self, turn):
        first = turn().get_json()
        count = Node.query.count()
        _db.session.get(Node, first["id"]).deleted_at = datetime.utcnow()
        _db.session.commit()
        # Deleting gives no turn back.
        self._refused(turn(), count)

    def test_deleted_between_the_check_and_the_route(self, turn, monkeypatch):
        """Let through for its answer only: nothing is saved then."""
        from backend.utils import send_once
        first = turn().get_json()
        count = Node.query.count()

        def deleted_now(digest):
            _db.session.get(Node, first["id"]).deleted_at = datetime.utcnow()
            _db.session.commit()
        monkeypatch.setattr(send_once, "hold", deleted_now)
        answer = turn()
        assert answer.status_code == 503
        assert answer.get_json()["code"] == "still_saving"
        assert Node.query.count() == count

    def test_a_key_opens_no_other_route_and_no_other_thread(
            self, real_app, turn):
        from backend.utils.send_once import _digest
        mara = User.query.filter_by(username="mara").one()
        body = {**self.BODY, "parent_id": turn.place}
        assert turn().status_code == 201
        assert _gate(real_app, mara, "POST", "/api/textmode/start",
                     json=body) is not None
        body["send_key"] = "m"
        outside = Node(user_id=mara.id, human_owner_id=mara.id,
                       node_type="user", privacy_level="private",
                       send_key=_digest(mara.id, body, place=turn.place))
        _db.session.add(outside)
        _db.session.commit()
        self._refused(turn(send_key="m"), Node.query.count())


def test_started_or_with_payments_off_nothing_is_held(real_app):
    from backend.utils import free_period
    mara, _root, _opening = _held()
    c = _client(real_app, mara)
    assert c.get("/api/updates").get_json()["error"] == \
        "free_period_not_started"
    real_app.config["PAYMENTS_ENABLED"] = False
    assert not free_period.before_start(mara)
    assert c.get("/api/updates").status_code == 200
    real_app.config["PAYMENTS_ENABLED"] = True
    r = c.post("/api/free-period/start", json={})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["free_period"]["state"] == "running"
    assert _client(real_app, mara).get("/api/updates").status_code == 200


def test_the_new_routes_of_merge_train_2(real_app):
    """The routes that came with the gate in one train (#868, #873, #874,
    #877): the clipper's Connect and its exchange, the iPhone share
    sheet's token routes and both save routes are closed before the
    start, with the session and with either kind of token (External
    references on, so the answer is the gate's and not the switch's); the
    terms API stays open (the public /terms and /privacy pages are the web
    app's, outside /api)."""
    from backend.models import ApiToken
    from backend.utils import api_tokens
    from backend.utils import clipper_connect as connect
    from backend.utils.magic_link import hash_token
    mara, _root, _opening = _held()
    mara.external_content_enabled = True
    _db.session.commit()
    c = _client(real_app, mara)
    for method, path, body in [
        ("POST", "/api/external/clipper/connect",
         {"challenge": "a" * 43, "turn_on_external_references": True}),
        ("POST", "/api/external/share-token", {}),
        ("DELETE", "/api/external/share-token", {"token": "loore_x"}),
        ("GET", "/api/external/tokens", None),
        ("POST", "/api/external/clip",
         {"url": "https://example.com/a", "content": "text"}),
        ("POST", "/api/external/save-link", {"url": "https://example.com/a"}),
    ]:
        r = c.open(path, method=method, json=body)
        assert r.status_code == 402, (method, path, r.status_code)
        assert r.get_json()["error"] == "free_period_not_started", path
    # Tokens: the clipper's and the share sheet's, refused by the gate.
    clipper, prefix = api_tokens.generate_api_token()
    _db.session.add(ApiToken(user_id=mara.id, name="clipper", prefix=prefix,
                             token_hash=hash_token(clipper),
                             scope=api_tokens.SCOPE_EXTERNAL_WRITE))
    _db.session.commit()
    share, _row = api_tokens.issue_share_token(mara)
    bare = real_app.test_client()
    for token, path in [(clipper, "/api/external/clip"),
                        (clipper, "/api/external/save-link"),
                        (share, "/api/external/clip"),
                        (share, "/api/external/save-link")]:
        r = bare.post(path, headers={"Authorization": f"Bearer {token}"},
                      json={"url": "https://example.com/a",
                            "content": "text"})
        assert r.status_code == 402, (path, r.status_code)
        assert r.get_json()["error"] == "free_period_not_started", path
    r = bare.get("/api/external/clip/status",
                 headers={"Authorization": f"Bearer {clipper}"})
    assert r.status_code == 402
    # The exchange (no session, no token: the code is the proof) refuses
    # the account the code names.
    verifier = "v" * 43
    code = connect.issue_code(mara, connect.challenge_of(verifier))
    _db.session.commit()
    r = bare.post("/api/external/clipper/exchange",
                  json={"code": code, "verifier": verifier})
    assert r.status_code == 402
    assert r.get_json()["error"] == "free_period_not_started"
    assert ApiToken.query.filter_by(
        user_id=mara.id, made_by_connect=True).count() == 0
    # The terms API stays open: accepting the terms (the only terms route).
    from backend.routes.terms import CURRENT_TERMS_VERSION
    r = c.post("/api/terms/accept", json={"version": CURRENT_TERMS_VERSION})
    assert r.status_code == 200, r.get_json()
