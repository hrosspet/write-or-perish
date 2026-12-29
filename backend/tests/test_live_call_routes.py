"""The routes of a live call (docs/LIVE-CALL.md, routes/call.py): who may
call, what a call may touch, and that nothing said is lost.

Routes run in the test_no_replies_for_none harness (in-memory sqlite, the
reply task stubbed); OpenAI's secret endpoint is a stand-in."""
import io
import json
import types
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from backend.tests import live_call_redis
from backend.tests.test_no_replies_for_none import (  # noqa: F401 (fixtures)
    app, task_mod, _client, _node, _prompt_root, _reply, _user,
)
from backend.extensions import db as _db
from backend.models import APICostLog, Node, NodeVersion, TTSChunk, User
from backend.utils import live_call

SECRET = "ek_only-for-the-person"


@pytest.fixture
def call_app(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.config import Config
    app.config.update(
        LIVE_CALL_V1=True, LIVE_CALL_FOR_ALL=False, LIVE_CALL_USER_IDS={1, 2},
        LIVE_CALL_EFFORT="low",
        LIVE_CALL_TRANSCRIBE_MODEL="gpt-live-transcribe",
        AUDIO_PRICING=Config.AUDIO_PRICING, OPENAI_API_KEY_CHAT="sk-server")
    from backend.routes.call import call_bp
    app.register_blueprint(call_bp, url_prefix="/api/call")
    import backend.routes.nodes as nodes_mod
    monkeypatch.setattr(nodes_mod, "AUDIO_STORAGE_ROOT", tmp_path)
    app.sent = []

    def post(url, **kwargs):
        app.sent.append((url, kwargs))
        return types.SimpleNamespace(
            status_code=200, json=lambda: {"value": SECRET, "expires_at": 99})
    monkeypatch.setattr(live_call.httpx, "post", post)
    app.redis = live_call_redis.install(monkeypatch)
    return app


@pytest.fixture
def alice(call_app):
    user = _user()
    _db.session.commit()
    return user


def _start(app, user, node=None):  # noqa: F811
    response = _client(app, user).post(
        "/api/call/start", json={"node_id": node.id} if node else {})
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _turn(app, user, call, text, **more):  # noqa: F811
    return _client(app, user).post("/api/call/turn", json={
        "call_id": call["call_id"], "text": text, "seconds": 2,
        "parent_id": call["parent_id"], **more})


def _said(app, user, call, text, **more):  # noqa: F811
    response = _turn(app, user, call, text, **more)
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    return (_db.session.get(Node, body["entry_id"]),
            _db.session.get(Node, body["reply_id"]))


def _written(reply, text, speech=None):
    """The reply as the task leaves it after writing *text*."""
    reply.set_content(text)
    reply.llm_task_status = "completed"
    reply.tts_task_status = speech
    _db.session.commit()


def _mine(user):
    return Node.query.filter_by(user_id=user.id, prompt_key=None).order_by(
        Node.id).all()


# ── Who has it ───────────────────────────────────────────────────────────

class TestGate:
    ROUTES = (("post", "/api/call/start"), ("post", "/api/call/secret"),
              ("post", "/api/call/turn"), ("post", "/api/call/stop"),
              ("post", "/api/call/end"), ("get", "/api/call/reply/1"),
              ("post", "/api/call/recording"),
              ("get", "/api/call/timing"),
              ("post", "/api/call/entry/1/audio"))

    @pytest.mark.parametrize("method, path", ROUTES)
    def test_off_is_not_found(self, call_app, alice, method, path):
        call_app.config["LIVE_CALL_V1"] = False
        call_app.config["LIVE_CALL_FOR_ALL"] = True
        client = _client(call_app, alice)
        assert getattr(client, method)(path, json={}).status_code == 404
        assert not call_app.sent

    def test_the_groups(self, call_app):
        admin = User(username="ada", twitter_id="ada", is_admin=True)
        named = User(username="nia", twitter_id="nia")
        other = User(username="ota", twitter_id="ota")
        for user in (admin, named, other):
            _db.session.add(user)
        _db.session.commit()
        call_app.config["LIVE_CALL_USER_IDS"] = {named.id}
        allowed = live_call.live_call_allowed
        assert [allowed(u) for u in (admin, named, other)] == [
            True, True, False]
        assert allowed(None) is False
        call_app.config["LIVE_CALL_FOR_ALL"] = True
        assert allowed(other)
        call_app.config["LIVE_CALL_V1"] = False
        assert not allowed(admin)

    @pytest.mark.parametrize("method, path", ROUTES)
    def test_signed_out(self, call_app, alice, method, path):
        response = getattr(call_app.test_client(), method)(path)
        assert response.status_code == 401


# ── The start ────────────────────────────────────────────────────────────

class TestStart:
    def test_makes_no_node_and_warms_the_prompt(
            self, call_app, alice, task_mod):  # noqa: F811
        body = _start(call_app, alice)
        assert body["parent_id"] is None
        assert body["transcription"] == {
            "value": SECRET, "expires_at": 99, "model": "gpt-live-transcribe",
            "url": "wss://api.openai.com/v1/realtime?intent=transcription"}
        assert Node.query.count() == 0
        # Half a minute of transcription is charged with the secret.
        assert [r.audio_duration_seconds for r in APICostLog.query] == [30]
        warm = task_mod.prewarm_live_call.delay.call_args.args
        assert warm[0] == alice.id and warm[2] is None

    def test_the_secret_is_asked_for_a_transcription_only(
            self, call_app, alice):
        _start(call_app, alice)
        url, sent = call_app.sent[0]
        assert url == live_call.SECRETS_URL
        assert sent["json"]["session"]["type"] == "transcription"
        assert sent["json"]["session"]["audio"]["input"][
            "turn_detection"] is None
        # Which person, as a keyed hash; never the account's name or id.
        assert sent["headers"]["OpenAI-Safety-Identifier"].startswith("loore")
        assert "alice" not in json.dumps(sent["json"])

    def test_the_browsers_languages_are_a_hint(self, call_app, alice):
        def asked(header):
            response = _client(call_app, alice).post(
                "/api/call/start", json={},
                headers={"Accept-Language": header} if header else {})
            assert response.status_code == 200
            return call_app.sent[-1][1]["json"]["session"]["audio"][
                "input"]["transcription"].get("languages")
        assert asked("cs-CZ,cs;q=0.9,en;q=0.8") == ["cs", "en"]
        # Norwegian has another name there; Latin would be refused.
        assert asked("la,nb-NO;q=0.9,*;q=0.1") == ["no"]
        assert asked("de,fr;q=0.9,es;q=0.8,it;q=0.7,pt;q=0.6") == [
            "de", "fr", "es", "it"]
        assert asked(None) is None

    def test_a_refused_hint_is_left_out(self, call_app, alice, monkeypatch):
        def post(url, **kwargs):
            call_app.sent.append((url, kwargs))
            hint = "languages" in kwargs["json"]["session"]["audio"][
                "input"]["transcription"]
            return types.SimpleNamespace(
                status_code=400 if hint else 200,
                json=lambda: {"value": SECRET, "expires_at": 99})
        monkeypatch.setattr(live_call.httpx, "post", post)
        response = _client(call_app, alice).post(
            "/api/call/start", json={}, headers={"Accept-Language": "cs"})
        assert response.get_json()["transcription"]["value"] == SECRET
        assert len(call_app.sent) == 2
        # Charged once.
        assert APICostLog.query.count() == 1

    def test_under_an_own_node(self, call_app, alice):
        root = _prompt_root(alice)
        entry = _node(alice, root)
        reply = _reply(entry, alice)
        _db.session.commit()
        assert _start(call_app, alice, reply)["parent_id"] == reply.id

    def test_another_accounts_node(self, call_app, alice):
        bob = _user("bob")
        theirs = _node(bob, privacy_level="public")
        answer = _reply(theirs, bob)
        _db.session.commit()
        for node in (theirs, answer):
            response = _client(call_app, alice).post(
                "/api/call/start", json={"node_id": node.id})
            assert response.status_code == 404
        assert not call_app.sent

    @pytest.mark.parametrize("node_id", [True, "1", -1, 1.5, [1]])
    def test_what_is_no_id(self, call_app, alice, node_id):
        assert _client(call_app, alice).post(
            "/api/call/start", json={"node_id": node_id}).status_code == 404

    def test_ai_usage_none(self, call_app):
        user = _user("nono", default_ai_usage="none")
        _db.session.commit()
        response = _client(call_app, user).post("/api/call/start", json={})
        assert response.status_code == 403
        assert response.get_json()["code"] == "ai_usage_none"
        assert not call_app.sent

    def test_a_capped_account(self, call_app, alice, monkeypatch):
        import backend.utils.spend as spend
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        response = _client(call_app, alice).post("/api/call/start", json={})
        assert response.status_code == 402
        assert not call_app.sent

    def test_a_waiting_change(self, call_app, alice, monkeypatch):
        import backend.utils.tool_approvals as approvals
        monkeypatch.setattr(approvals, "waiting_in_thread",
                            lambda *a, **k: 2)
        root = _prompt_root(alice)
        _db.session.commit()
        response = _client(call_app, alice).post(
            "/api/call/start", json={"node_id": root.id})
        assert response.status_code == 409
        assert response.get_json()["code"] == "approval_pending"

    def test_none_after_ai_was_turned_off(self, call_app, alice):
        call = _start(call_app, alice)
        alice.default_ai_usage = "none"
        _db.session.commit()
        given = len(call_app.sent)
        response = _client(call_app, alice).post(
            "/api/call/secret", json={"call_id": call["call_id"]})
        assert response.status_code == 403
        assert len(call_app.sent) == given

    def _more(self, app, user, call):  # noqa: F811
        return _client(app, user).post(
            "/api/call/secret", json={"call_id": call["call_id"]})

    def test_forty_secrets_in_an_hour(self, call_app, alice, monkeypatch):
        clock = [1_800_000_000.0]
        monkeypatch.setattr(live_call.time, "time", lambda: clock[0])
        call = _start(call_app, alice)
        for n in range(live_call.MAX_SECRETS - 1):
            # The page tells of its use, so none is unreported.
            _client(call_app, alice).post("/api/call/end", json={
                "call_id": call["call_id"], "seconds": 1})
            assert self._more(call_app, alice, call).status_code == 200, n
        _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "seconds": 1})
        refused = self._more(call_app, alice, call)
        assert refused.status_code == 429
        assert refused.get_json()["code"] == "too_many_secrets"
        assert _client(call_app, alice).post(
            "/api/call/start", json={}).status_code == 429
        assert len(call_app.sent) == live_call.MAX_SECRETS == 40
        clock[0] += 3601
        assert self._more(call_app, alice, call).status_code == 200

    def test_twelve_secrets_nothing_was_reported_on(
            self, call_app, alice, monkeypatch):
        clock = [1_800_000_000.0]
        monkeypatch.setattr(live_call.time, "time", lambda: clock[0])
        for _ in range(12):
            call = _start(call_app, alice)
            # An end with nothing in it is no report.
            assert _client(call_app, alice).post("/api/call/end", json={
                "call_id": call["call_id"], "seconds": 0}).status_code == 200
            clock[0] += 60
        start = _client(call_app, alice).post
        refused = start("/api/call/start", json={})
        assert refused.status_code == 429
        assert "You can call again in 48 minutes." in (
            refused.get_json()["error"])
        assert refused.get_json()["retry_after"] == 3600 - 720
        clock[0] += 3600 - 720 + 1
        assert start("/api/call/start", json={}).status_code == 200

    def test_a_turn_reports_on_its_calls_secrets(self, call_app, alice):
        calls = [_start(call_app, alice) for _ in range(12)]
        _said(call_app, alice, calls[1], "Hello.")
        assert self._more(call_app, alice, calls[1]).status_code == 200
        assert self._more(call_app, alice, calls[1]).status_code == 429

    def test_no_count_no_secret(self, call_app, alice, monkeypatch):
        from backend.utils import run_locks

        def gone():
            raise ConnectionError()
        monkeypatch.setattr(run_locks, "_client", gone)
        assert _client(call_app, alice).post(
            "/api/call/start", json={}).status_code == 503
        assert not call_app.sent

    def test_no_secret_from_openai(self, call_app, alice, monkeypatch,
                                   caplog):
        monkeypatch.setattr(live_call.httpx, "post", lambda *a, **k:
                            types.SimpleNamespace(status_code=401,
                                                  text="sk-server is bad"))
        response = _client(call_app, alice).post("/api/call/start", json={})
        assert response.status_code == 503
        assert "sk-server" not in caplog.text + response.get_data(as_text=True)


class TestToken:
    def test_is_the_persons_own(self, call_app, alice):
        bob = _user("bob")
        _db.session.commit()
        call = _start(call_app, alice)
        for body in ({"call_id": call["call_id"], "text": "hello"},
                     {"call_id": "nonsense", "text": "hello"},
                     {"text": "hello"}):
            response = _client(call_app, bob).post("/api/call/turn",
                                                   json=body)
            assert response.status_code == 404
            assert response.get_json()["code"] == "call_over"
        assert Node.query.count() == 0

    def test_ends(self, call_app, alice):
        call, token = live_call.new_call(alice.id, now=1_000_000)
        read = live_call.read_call
        assert read(token, alice.id, now=1_000_000 + 3600) == call
        assert read(token, alice.id,
                    now=1_000_001 + live_call.CALL_MAX_SECONDS) is None
        assert read(token, alice.id + 1, now=1_000_000) is None
        assert read(token[:-2] + "xx", alice.id, now=1_000_000) is None


# ── A turn ───────────────────────────────────────────────────────────────

class TestTurn:
    def test_the_first_turn_is_a_voice_thread(
            self, call_app, alice, task_mod):  # noqa: F811
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "I slept badly.")
        root = _db.session.get(Node, entry.parent_id)
        assert root.get_prompt_key() == "voice" and root.parent_id is None
        assert entry.get_content() == "I slept badly."
        assert (entry.privacy_level, entry.ai_usage) == ("private", "chat")
        assert reply.parent_id == entry.id
        assert reply.human_owner_id == alice.id
        assert live_call.call_of_reply(reply)
        queued = task_mod.generate_llm_response.apply_async.call_args.kwargs
        assert queued["args"] == (entry.id, reply.id, "gpt-5", alice.id)
        assert queued["kwargs"]["source_mode"] == "voice"
        assert queued["kwargs"]["call"]["silent"] is False
        # The root carries the call's start: the warmed prompt begins
        # with it.
        assert root.created_at.isoformat() == queued["kwargs"]["call"][
            "started"]
        assert root.updated_at == root.created_at

    def test_goes_on_under_the_reply(self, call_app, alice):
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "One.")
        _written(reply, "An answer.")
        entry, _ = _said(call_app, alice, call, "Two.", parent_id=reply.id)
        assert entry.parent_id == reply.id
        assert Node.query.filter_by(prompt_key="voice").count() == 1

    def test_goes_under_the_replys_last_step(self, call_app, alice):
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "One.")
        _written(reply, "Let me look.")
        step = _reply(reply, alice, content="Here it is.")
        reply.continuation_node_id = step.id
        _db.session.commit()
        entry, _ = _said(call_app, alice, call, "Two.", parent_id=reply.id)
        assert entry.parent_id == step.id

    def test_in_a_thread_without_a_voice_prompt(self, call_app, alice):
        note = _node(alice, content="a note", ai_usage="train")
        _db.session.commit()
        call = _start(call_app, alice, note)
        entry, _ = _said(call_app, alice, call, "About this note.")
        prompt = _db.session.get(Node, entry.parent_id)
        assert prompt.get_prompt_key() == "voice"
        assert prompt.parent_id == note.id
        assert entry.ai_usage == "train"

    def test_on_the_threads_model(self, call_app, alice, task_mod):  # noqa: F811,E501
        call_app.config["SUPPORTED_MODELS"]["claude-x"] = {
            "provider": "anthropic", "api_model": "claude-x"}
        alice.preferred_model = "claude-x"
        root = _prompt_root(alice)
        reply = _reply(_node(alice, root), alice)
        reply.llm_task_status = "completed"
        _db.session.commit()
        call = _start(call_app, alice, reply)
        _said(call_app, alice, call, "Go on.")
        args = task_mod.generate_llm_response.apply_async.call_args.kwargs[
            "args"]
        assert args[2] == "gpt-5"

    def test_another_accounts_parent(self, call_app, alice):
        bob = _user("bob")
        theirs = _node(bob)
        _db.session.commit()
        call = _start(call_app, alice)
        response = _turn(call_app, alice, call, "hello", parent_id=theirs.id)
        assert response.status_code == 404
        assert not _mine(alice)

    def test_a_parent_that_was_deleted(self, call_app, alice):
        root = _prompt_root(alice)
        entry = _node(alice, root)
        reply = _reply(entry, alice)
        _db.session.commit()
        call = _start(call_app, alice, reply)
        reply.deleted_at = datetime.utcnow()
        _db.session.commit()
        mine, _ = _said(call_app, alice, call, "And then?")
        assert mine.parent_id == entry.id

    def test_a_repeated_request_is_answered_as_the_first(
            self, call_app, alice, task_mod):  # noqa: F811
        call = _start(call_app, alice)
        first = _turn(call_app, alice, call, "Once.", key="a1")
        again = _turn(call_app, alice, call, "Once.", key="a1")
        assert first.get_json() == again.get_json()
        assert len(_mine(alice)) == 1
        assert task_mod.generate_llm_response.apply_async.call_count == 1

    def test_the_same_request_after_a_failure_uses_the_entry(
            self, call_app, alice, monkeypatch):
        import backend.routes.call as routes
        call = _start(call_app, alice)
        monkeypatch.setattr(routes, "start_reply",
                            MagicMock(side_effect=RuntimeError("no")))
        call_app.config["PROPAGATE_EXCEPTIONS"] = False
        assert _turn(call_app, alice, call, "Once.",
                     key="a1").status_code == 500
        assert [n.get_content() for n in _mine(alice)] == ["Once."]
        monkeypatch.undo()
        live = live_call_redis.install(monkeypatch)
        live.hashes = call_app.redis.hashes
        assert _turn(call_app, alice, call, "Once.",
                     key="a1").status_code == 200
        assert [n.get_content() for n in _mine(alice)] == ["Once."]

    def test_the_reply_was_started_and_not_noted(
            self, call_app, alice, task_mod, monkeypatch):  # noqa: F811
        """The web process died between the two: no second, paid reply."""
        call = _start(call_app, alice)
        real = live_call.CallState.put

        def put(state, **fields):
            if fields.get("reply"):
                raise SystemExit("killed")
            return real(state, **fields)
        with monkeypatch.context() as killed:
            killed.setattr(live_call.CallState, "put", put)
            with pytest.raises(SystemExit):
                _turn(call_app, alice, call, "Hello.", key="k1")
        reply, = Node.query.filter_by(node_type="llm")
        queued = task_mod.generate_llm_response.apply_async.call_count
        entry, again = _said(call_app, alice, call, "Hello.", key="k1")
        assert again.id == reply.id and reply.parent_id == entry.id
        assert Node.query.filter_by(node_type="llm").count() == 1
        assert (task_mod.generate_llm_response.apply_async.call_count
                == queued)

    def test_no_words(self, call_app, alice):
        call = _start(call_app, alice)
        assert _turn(call_app, alice, call, "  ").status_code == 400
        assert not _mine(alice)

    def test_a_refusal_keeps_what_was_said(self, call_app, alice):
        call = _start(call_app, alice)
        alice.default_ai_usage = "none"
        _db.session.commit()
        response = _turn(call_app, alice, call, "Keep this.")
        assert response.status_code == 403
        body = response.get_json()
        assert body["code"] == "ai_usage_none" and body["reply_id"] is None
        kept = _db.session.get(Node, body["entry_id"])
        assert kept.get_content() == "Keep this."
        assert Node.query.filter_by(node_type="llm").count() == 0

    def test_a_capped_account_keeps_what_was_said(
            self, call_app, alice, monkeypatch):
        import backend.utils.spend as spend
        call = _start(call_app, alice)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        response = _turn(call_app, alice, call, "Keep this.")
        assert response.status_code == 402
        assert [n.get_content() for n in _mine(alice)] == ["Keep this."]

    def test_a_waiting_change_keeps_what_was_said(
            self, call_app, alice, monkeypatch):
        import backend.utils.tool_approvals as approvals
        call = _start(call_app, alice)
        monkeypatch.setattr(approvals, "waiting_in_thread",
                            lambda *a, **k: 1)
        response = _turn(call_app, alice, call, "Keep this.")
        assert response.status_code == 409
        assert response.get_json()["code"] == "approval_pending"
        assert [n.get_content() for n in _mine(alice)] == ["Keep this."]

    def test_no_words_in_redis_or_the_log(self, call_app, alice, caplog):
        caplog.set_level("DEBUG")
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Xylophone secrets.",
                             key="k1")
        _written(reply, "Zeppelin answer.")
        _client(call_app, alice).post("/api/call/stop", json={
            "reply_id": reply.id, "heard": 3})
        _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "Xylophone again."})
        seen = " ".join(map(str, call_app.redis.every)) + caplog.text
        for word in ("Xylophone", "Zeppelin", SECRET, "sk-server"):
            assert word not in seen


# ── Going on with an entry ───────────────────────────────────────────────

class TestReplaces:
    def test_one_entry_with_all_of_it(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "I slept")
        old = reply.id
        again, new = _said(call_app, alice, call, "I slept badly.",
                           replaces=entry.id)
        assert again.id == entry.id
        assert again.get_content() == "I slept badly."
        assert len(_mine(alice)) == 1
        gone = _db.session.get(Node, old)
        # Its task has not run yet: marked, asked to stop, removed by it.
        assert gone.deleted_at and gone.llm_task_status == "cancelled"
        assert live_call.stop_requested(old)
        assert new.id != old and not live_call.stop_requested(new.id)
        assert NodeVersion.query.count() == 0

    def test_a_finished_reply_goes_at_once(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "I slept")
        _written(reply, "Badly?", speech="completed")
        _db.session.add(TTSChunk(node_id=reply.id, chunk_index=0,
                                 status="completed", audio_url="/media/x"))
        _db.session.commit()
        _said(call_app, alice, call, "I slept badly.", replaces=entry.id)
        assert [n.llm_task_status for n in Node.query.filter_by(
            node_type="llm")] == ["pending"]
        assert TTSChunk.query.count() == 0

    def test_a_reply_still_spoken_is_left_to_its_task(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "I slept")
        _written(reply, "Badly?", speech="processing")
        _said(call_app, alice, call, "I slept badly.", replaces=entry.id)
        assert _db.session.get(Node, reply.id).deleted_at is not None

    def test_words_that_are_not_in_the_new_text_stay_as_a_version(
            self, call_app, alice):
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I sleep in")
        _said(call_app, alice, call, "I slipped in the rain.",
              replaces=entry.id)
        assert [v.get_content() for v in NodeVersion.query] == ["I sleep in"]

    def test_an_entry_with_something_under_it_stays(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "One.")
        _written(reply, "An answer.")
        _node(alice, reply, content="written in another window")
        _db.session.commit()
        new, _ = _said(call_app, alice, call, "One. Two.", replaces=entry.id)
        assert new.id != entry.id and new.parent_id == entry.parent_id
        assert _db.session.get(Node, entry.id).get_content() == "One."
        assert _db.session.get(Node, reply.id).deleted_at is None

    def test_a_reply_asked_for_elsewhere_stays(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "One.")
        other = _reply(entry, alice, content="asked for by hand")
        _db.session.commit()
        new, _ = _said(call_app, alice, call, "One. Two.", replaces=entry.id)
        assert new.id != entry.id
        for node in (reply, other):
            assert _db.session.get(Node, node.id).deleted_at is None

    def test_only_what_was_said_in_this_call(self, call_app, alice):
        bob = _user("bob")
        root = _prompt_root(alice)
        earlier = _node(alice, root, content="last week")
        earlier.created_at = datetime.utcnow() - timedelta(days=7)
        theirs = _node(bob, _prompt_root(bob), content="theirs")
        _db.session.commit()
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Hello.")
        ids = (earlier.id, theirs.id, root.id, reply.id, 9999, "1", True)
        for node_id in ids:
            response = _turn(call_app, alice, call, "changed",
                             replaces=node_id)
            assert response.status_code == 404, node_id
        assert _db.session.get(Node, earlier.id).get_content() == "last week"
        assert _db.session.get(Node, theirs.id).get_content() == "theirs"

    def test_an_entry_deleted_in_another_window(self, call_app, alice):
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "One.")
        entry.deleted_at = datetime.utcnow()
        _db.session.commit()
        new, _ = _said(call_app, alice, call, "One. Two.", replaces=entry.id)
        assert new.id != entry.id and new.get_content() == "One. Two."


class TestTheirEdit:
    """The entry was edited in another window while the call goes on."""
    EDITED = "I slept badly, again.\n\n- the moon"

    def _edit(self, entry, text):
        """As the edit form saves it (routes/nodes.update_node)."""
        version = NodeVersion(node_id=entry.id)
        version.set_content(entry.get_content())
        _db.session.add(version)
        entry.set_content(text)
        _db.session.commit()

    def test_stays_and_the_new_words_follow(self, call_app, alice):
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I slept badly.")
        self._edit(entry, self.EDITED)
        again, reply = _said(
            call_app, alice, call, "I slept badly. The moon was up.",
            replaces=entry.id)
        assert again.id == entry.id and reply.parent_id == entry.id
        assert again.get_content() == f"{self.EDITED}\n\nThe moon was up."
        # They go on: the page still sends all that was said.
        said = "I slept badly. The moon was up. So I read."
        _said(call_app, alice, call, said, replaces=entry.id)
        whole = f"{self.EDITED}\n\nThe moon was up.\n\nSo I read."
        assert _db.session.get(Node, entry.id).get_content() == whole
        # What was said is kept beside it, and nothing is there twice.
        assert said in [v.get_content() for v in NodeVersion.query]
        _said(call_app, alice, call, said, replaces=entry.id, silent=True)
        assert _db.session.get(Node, entry.id).get_content() == whole
        # And edited once more.
        self._edit(_db.session.get(Node, entry.id), "Moon.")
        _said(call_app, alice, call, said + " Then I slept.",
              replaces=entry.id)
        assert _db.session.get(Node, entry.id).get_content() == (
            "Moon. Then I slept.")

    def test_the_end_of_the_call_saves_nothing_twice(self, call_app, alice):
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I slept badly.")
        self._edit(entry, self.EDITED)
        body = _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "I slept badly.",
            "parent_id": call["parent_id"]}).get_json()
        assert body == {"entry_id": entry.id}
        assert len(_mine(alice)) == 1

    @pytest.mark.parametrize("words", ["", "I slept badly."])
    def test_a_transcript_comes_after_it(self, call_app, alice, words):
        """The words come from the recording, and the edit came first."""
        call = _start(call_app, alice)
        entry_id = _turn(call_app, alice, call, words,
                         recording=True).get_json()["entry_id"]
        entry = _db.session.get(Node, entry_id)
        self._edit(entry, "A bad night.")
        text = live_call.heard_words(entry, "I slept badly. So I read.")
        assert text == "A bad night. " + (
            "So I read." if words else "I slept badly. So I read.")
        # Nothing understood: the edit alone.
        assert live_call.heard_words(entry, "") == "A bad night."

    def test_no_edit(self, call_app, alice):
        """Heard differently is no edit: the page's words replace it."""
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I slipped badly.")
        _said(call_app, alice, call, "I slept badly. So I read.",
              replaces=entry.id)
        assert _db.session.get(Node, entry.id).get_content() == (
            "I slept badly. So I read.")
        assert not any("slept" in value for value in call_app.redis.every)


class TestWithoutRedis:
    """Redis can't be reached: no reply then, but nothing said is lost."""

    @pytest.fixture
    def tries(self, call_app, monkeypatch, task_mod):  # noqa: F811
        from redis.exceptions import ConnectionError
        tries = []

        def refuse(name):
            def command(*args, **kwargs):
                tries.append(name)
                raise ConnectionError("no route")
            return command
        fake = types.SimpleNamespace(**{name: refuse(name) for name in (
            "get", "set", "hget", "hset", "expire", "eval", "publish",
            "zrange", "zrem", "pipeline", "pubsub")})
        from backend.utils import run_locks

        def away():
            monkeypatch.setattr(run_locks, "_client", lambda: fake)
            monkeypatch.setattr(
                task_mod.generate_llm_response.apply_async, "side_effect",
                ConnectionError("no broker"))
            return tries
        return away

    def test_a_turn_and_an_end_are_saved(self, call_app, alice, tries):
        call = _start(call_app, alice)
        first, _ = _said(call_app, alice, call, "I slept badly.")
        tried = tries()
        entry, reply = _said(call_app, alice, call,
                             "I slept badly. So I read.", replaces=first.id)
        assert entry.id == first.id
        assert entry.get_content() == "I slept badly. So I read."
        assert reply.llm_task_status == "failed"
        body = _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "text": "One more thing.",
            "parent_id": entry.id}).get_json()
        last = _db.session.get(Node, body["entry_id"])
        assert last.get_content() == "One more thing."
        # A Redis out of reach is asked once, not at every step.
        assert len(tried) <= 2

    def test_an_edit_is_not_lost_either(self, call_app, alice, tries):
        """Nobody knows what the call wrote last: both stay."""
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "I slept badly.")
        entry.set_content("A bad night.")
        _db.session.commit()
        tries()
        _said(call_app, alice, call, "I slept badly. So I read.",
              replaces=entry.id)
        assert _db.session.get(Node, entry.id).get_content() == (
            "A bad night. I slept badly. So I read.")


# ── Speaking over a reply ────────────────────────────────────────────────

class TestStop:
    def _stop(self, app, user, reply_id, heard=0, **more):  # noqa: F811
        return _client(app, user).post("/api/call/stop", json={
            "reply_id": reply_id, "heard": heard, **more})

    def test_people_read_what_stopped_it(self, call_app, alice):
        """Their voice, or (``ended``) Stop, the page left, live over."""
        from backend.utils.interrupted import interrupted_of
        call = _start(call_app, alice)
        lines = []
        for heard, more in ((8, {}), (8, {"ended": True}), (0, {}),
                            (0, {"ended": True})):
            _, reply = _said(call_app, alice, call, "Tell me.")
            _written(reply, "It is so. You went home.")
            self._stop(call_app, alice, reply.id, heard, **more)
            lines.append(interrupted_of(
                _db.session.get(Node, reply.id), alice.id)["line"])
        assert lines == [
            "You spoke here. Loore didn't say the rest:",
            "Loore was stopped here. It didn't say the rest:",
            "You spoke before Loore did. It would have said:",
            "Loore was stopped before it spoke. It would have said:"]

    def test_a_reply_being_written_ends_where_it_is(self, call_app, alice):
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Tell me.")
        reply.llm_task_status = "processing"
        reply.streaming_content = "First. Second one. Thi"
        reply.tts_task_status = "processing"
        _db.session.commit()
        response = self._stop(call_app, alice, reply.id, 7)
        assert response.get_json() == {"parent_id": reply.id}
        node = _db.session.get(Node, reply.id)
        assert node.get_content() == "First. Second one. Thi"
        assert node.llm_task_status == "completed"
        assert node.streaming_content is None
        assert node.heard_chars == 7
        assert live_call.stop_requested(reply.id)

    def test_a_finished_reply_heard_to_its_end(self, call_app, alice):
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Tell me.")
        _written(reply, "All of this was heard.", speech="completed")
        self._stop(call_app, alice, reply.id, 21)
        assert _db.session.get(Node, reply.id).heard_chars is None

    def test_a_reply_with_no_word_yet_goes(self, call_app, alice):
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Tell me.")
        response = self._stop(call_app, alice, reply.id)
        assert response.get_json() == {"parent_id": entry.id}
        assert _db.session.get(Node, reply.id).deleted_at is not None
        # Once more, after it is gone.
        assert self._stop(call_app, alice, reply.id).status_code == 200

    def test_the_place_is_counted_over_all_steps(self, call_app, alice):
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Look it up.")
        _written(reply, "Let me look.")
        step = _reply(reply, alice, content="Here it is. And more.")
        step.llm_task_status = "completed"
        reply.continuation_node_id = step.id
        _db.session.commit()
        heard = len("Let me look.") + 2 + len("Here it is.")
        response = self._stop(call_app, alice, reply.id, heard)
        assert response.get_json() == {"parent_id": step.id}
        assert _db.session.get(Node, reply.id).heard_chars is None
        assert _db.session.get(Node, step.id).heard_chars == 11

    def test_only_an_own_reply_of_a_call(self, call_app, alice):
        bob = _user("bob")
        _db.session.commit()
        call = _start(call_app, alice)
        entry, reply = _said(call_app, alice, call, "Tell me.")
        plain = _reply(entry, alice)
        _db.session.commit()
        assert self._stop(call_app, bob, reply.id).status_code == 404
        for node_id in (plain.id, entry.id, 9999, None, "x"):
            assert self._stop(call_app, alice, node_id).status_code == 404
        assert not live_call.stop_requested(reply.id)


# ── The stream ───────────────────────────────────────────────────────────

def _events(response):
    """[(name, data)] of a server-sent stream."""
    out = []
    for block in response.get_data(as_text=True).strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.split("\n")
                      if not line.startswith(":"))
        if fields:
            out.append((fields["event"], json.loads(fields["data"])))
    return out


class TestReplyStream:
    def _reply(self, app, user):  # noqa: F811
        call = _start(app, user)
        return _said(app, user, call, "Tell me.")[1]

    def test_text_parts_and_the_end(self, call_app, alice):
        reply = self._reply(call_app, alice)
        _written(reply, "First. Second.", speech="completed")
        for index, text in enumerate(("First.", "Second.")):
            _db.session.add(TTSChunk(
                node_id=reply.id, chunk_index=index, status="completed",
                audio_url=f"/media/{index}.mp3", duration=1.5,
                spoken_text=text))
        _db.session.commit()
        client = _client(call_app, alice)
        events = _events(client.get(f"/api/call/reply/{reply.id}"))
        assert [name for name, _ in events] == ["text", "part", "part",
                                                "done"]
        assert events[0][1] == {"text": "First. Second."}
        assert events[1][1] == {"index": 0, "url": "/media/0.mp3",
                                "node_id": reply.id,
                                "seconds": 1.5, "text": "First."}
        assert events[3][1] == {"text": "First. Second.",
                                "parent_id": reply.id, "speech": True}
        # Connected again: only what it does not have.
        for query, headers in (("?after=0", {}), ("", {"Last-Event-ID": "0"})):
            again = _events(client.get(
                f"/api/call/reply/{reply.id}{query}", headers=headers))
            assert [d["index"] for n, d in again if n == "part"] == [1]

    def test_a_reply_that_failed(self, call_app, alice):
        reply = self._reply(call_app, alice)
        reply.set_content(live_call.PENDING_REPLY)
        reply.llm_task_status = "failed"
        reply.llm_task_error = "Not today."
        _db.session.commit()
        # It never had a word: the next ones go under what it was to answer.
        entry_id = reply.parent_id
        assert _events(_client(call_app, alice).get(
            f"/api/call/reply/{reply.id}")) == [
                ("failed", {"error": "Not today.", "parent_id": entry_id})]
        call = {**_start(call_app, alice), "parent_id": reply.id}
        entry, _ = _said(call_app, alice, call, "Then something else.")
        assert entry.parent_id == entry_id

    def test_listening(self, call_app, alice):
        reply = self._reply(call_app, alice)
        live_call.set_outcome(reply.id, alice.id, "listening")
        _db.session.delete(reply)
        _db.session.commit()
        assert _events(_client(call_app, alice).get(
            f"/api/call/reply/{reply.id}")) == [("listening", {})]

    def test_only_the_persons_own(self, call_app, alice):
        bob = _user("bob")
        reply = self._reply(call_app, alice)
        live_call.set_outcome(reply.id + 50, alice.id, "listening")
        _db.session.commit()
        for node_id in (reply.id, reply.id + 50, 9999):
            assert _client(call_app, bob).get(
                f"/api/call/reply/{node_id}").status_code == 404


# ── The recording ────────────────────────────────────────────────────────

class TestRecording:
    @pytest.fixture(autouse=True)
    def length(self, monkeypatch):
        import backend.utils.recording_limits as limits
        monkeypatch.setattr(limits, "finalized_upload_seconds", lambda p: 4.0)

    def _post(self, app, user, entry_id, call, query="", **form):  # noqa: F811
        return _client(app, user).post(
            f"/api/call/entry/{entry_id}/audio{query}", data={
                "call_id": call["call_id"],
                "audio_file": (io.BytesIO(b"sound"), "entry.wav"), **form},
            content_type="multipart/form-data")

    def test_is_attached_and_moves_no_date(self, call_app, alice, tmp_path):
        call = _start(call_app, alice)
        entry, _ = _said(call_app, alice, call, "Hello.")
        before = entry.updated_at
        response = self._post(call_app, alice, entry.id, call)
        assert response.status_code == 200, response.get_json()
        node = _db.session.get(Node, entry.id)
        assert node.audio_original_url.endswith(f"/node/{entry.id}/original.wav")
        assert node.updated_at == before
        assert (tmp_path / node.audio_original_url[len("/media/"):]
                ).read_bytes() == b"sound"

    def test_only_to_an_own_entry_of_the_call(self, call_app, alice):
        bob = _user("bob")
        root = _prompt_root(alice)
        earlier = _node(alice, root)
        earlier.created_at = datetime.utcnow() - timedelta(days=1)
        theirs = _node(bob)
        _db.session.commit()
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Hello.")
        for node in (earlier, theirs, reply, root):
            assert self._post(call_app, alice, node.id,
                              call).status_code == 404

    @pytest.fixture
    def transcription(self, monkeypatch):
        """The usual transcription task, done at once. ``said``: the
        transcripts to come; None: the task has not ended yet."""
        import backend.tasks as tasks
        fake = MagicMock()
        said = fake.transcribe_audio.delay.said = []

        def transcribe(node_id, path, name, keep_words=False):
            assert keep_words, "what the entry says would be overwritten"
            text = said.pop(0) if said else "What I really said."
            if text is not None:
                self._transcribed(node_id, text)
            return types.SimpleNamespace(id="t-1")
        fake.transcribe_audio.delay.side_effect = transcribe
        monkeypatch.setitem(__import__("sys").modules,
                            "backend.tasks.transcription", fake)
        monkeypatch.setattr(tasks, "transcription", fake, raising=False)
        return fake.transcribe_audio.delay

    @staticmethod
    def _transcribed(node_id, text):
        """The end of the task (tasks/transcription, ``keep_words``)."""
        node = _db.session.get(Node, node_id)
        node.set_content(live_call.heard_words(node, text))
        node.transcription_status = "completed"
        _db.session.commit()

    @pytest.fixture
    def older_call(self, call_app, alice, monkeypatch):
        """A call that began a minute ago."""
        import time
        real = time.time
        monkeypatch.setattr(live_call.time, "time", lambda: real() - 60)
        call = _start(call_app, alice)
        monkeypatch.setattr(live_call.time, "time", real)
        return call

    def test_its_words_are_the_entrys(
            self, call_app, alice, transcription, older_call):
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        assert made["reply_id"] is None
        response = self._post(call_app, alice, made["entry_id"], older_call,
                              "?transcribe=1")
        body = response.get_json()
        assert response.status_code == 200, body
        assert body["text"] == "What I really said."
        reply = _db.session.get(Node, body["reply_id"])
        assert reply.parent_id == made["entry_id"]
        # Sent again: the same reply, and no second transcription.
        again = self._post(call_app, alice, made["entry_id"], older_call,
                           "?transcribe=1").get_json()
        assert again["reply_id"] == body["reply_id"]
        assert transcription.call_count == 1

    @pytest.mark.parametrize("second", [
        # The page's: the entry's whole recording. One that leaves out
        # what was said before. Only what is new.
        "I was at the river this morning. The water was so low.",
        "The water was so low."])
    @pytest.mark.parametrize("sent", [
        "", "I was at the river this morning."])
    def test_they_went_on_while_the_live_words_were_still_missing(
            self, call_app, alice, transcription, older_call, sent, second,
            monkeypatch, tmp_path):
        import backend.utils.recording_limits as limits
        # 25 s, then the whole 45 s: within the minute the call has lasted.
        lengths = [25.0, 45.0]
        monkeypatch.setattr(limits, "finalized_upload_seconds",
                            lambda p: lengths.pop(0))
        transcription.said[:] = ["I was at the river this morning.", second]
        first = _turn(call_app, alice, older_call, "",
                      recording=True).get_json()
        entry_id = first["entry_id"]
        answered = self._post(call_app, alice, entry_id, older_call,
                              "?transcribe=1").get_json()
        # They go on before the voice, still without a connection.
        gone_on = _turn(call_app, alice, older_call, sent, recording=True,
                        replaces=entry_id).get_json()
        assert gone_on == {"entry_id": entry_id, "reply_id": None}
        response = _client(call_app, alice).post(
            f"/api/call/entry/{entry_id}/audio?transcribe=1", data={
                "call_id": older_call["call_id"],
                "audio_file": (io.BytesIO(b"both"), "entry.wav")},
            content_type="multipart/form-data")
        body = response.get_json()
        assert response.status_code == 200, body
        assert transcription.call_count == 2
        whole = "I was at the river this morning. The water was so low."
        assert body["text"] == whole
        entry = _db.session.get(Node, entry_id)
        assert entry.get_content() == whole
        assert (tmp_path / entry.audio_original_url[len("/media/"):]
                ).read_bytes() == b"both"
        # A new reply, to all of it.
        assert body["reply_id"] and body["reply_id"] != answered["reply_id"]
        assert [n.id for n in Node.query.filter_by(parent_id=entry_id,
                                                   deleted_at=None)
                ] == [body["reply_id"]]

    def test_the_words_come_live_again(
            self, call_app, alice, transcription, older_call):
        """The page never got the recording's words (its request broke
        off); the next turn is an ordinary one."""
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        transcription.said[:] = [None]
        import backend.routes.call as call_routes
        waits = call_routes.TRANSCRIPT_WAIT_SECONDS
        call_routes.TRANSCRIPT_WAIT_SECONDS = 0
        try:
            waiting = self._post(call_app, alice, made["entry_id"],
                                 older_call, "?transcribe=1")
        finally:
            call_routes.TRANSCRIPT_WAIT_SECONDS = waits
        assert waiting.status_code == 202
        entry, reply = _said(call_app, alice, older_call,
                             "And then I went home.",
                             replaces=made["entry_id"])
        assert entry.id == made["entry_id"] and reply is not None
        # The transcript arrives late: nothing sent since is lost.
        self._transcribed(entry.id, "I was at the river.")
        text = _db.session.get(Node, entry.id).get_content()
        assert "And then I went home." in text
        assert "I was at the river." in text

    def test_one_transcript_after_the_other(
            self, call_app, alice, transcription, older_call, monkeypatch):
        """The first recording is still being transcribed when the longer
        one comes: it is stored, and transcribed when that has ended."""
        import backend.routes.call as call_routes
        monkeypatch.setattr(call_routes, "TRANSCRIPT_WAIT_SECONDS", 0)
        transcription.said[:] = [None, "One two three. Four five six."]
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        entry_id = made["entry_id"]
        assert self._post(call_app, alice, entry_id, older_call,
                          "?transcribe=1").status_code == 202
        _turn(call_app, alice, older_call, "", recording=True,
              replaces=entry_id)
        again = self._post(call_app, alice, entry_id, older_call,
                           "?transcribe=1")
        assert again.status_code == 202
        assert again.get_json()["code"] == "still_transcribing"
        assert transcription.call_count == 1
        self._transcribed(entry_id, "One two three.")
        body = self._post(call_app, alice, entry_id, older_call,
                          "?transcribe=1").get_json()
        assert body["text"] == "One two three. Four five six."
        assert body["reply_id"] and transcription.call_count == 2

    def test_the_longer_recording_was_not_understood(
            self, call_app, alice, transcription, older_call):
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        entry_id = made["entry_id"]
        self._post(call_app, alice, entry_id, older_call, "?transcribe=1")
        _turn(call_app, alice, older_call, "", recording=True,
              replaces=entry_id)

        def fails(node_id, path, name, keep_words=False):
            node = _db.session.get(Node, node_id)
            node.transcription_status = "failed"
            node.transcription_error = "It didn't work."
            _db.session.commit()
            return types.SimpleNamespace(id="t-2")
        transcription.side_effect = fails
        response = self._post(call_app, alice, entry_id, older_call,
                              "?transcribe=1")
        # Said so, instead of an answer to the first half.
        assert response.status_code == 422
        assert response.get_json()["error"] == "It didn't work."
        assert _db.session.get(Node, entry_id).get_content() == (
            "What I really said.")

    def test_a_longer_one_is_not_heard_at_the_limit(
            self, call_app, alice, transcription, older_call, monkeypatch):
        """What was transcribed once is paid again when it comes again:
        only while the account may still spend."""
        import backend.utils.spend as spend
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        entry_id = made["entry_id"]
        self._post(call_app, alice, entry_id, older_call, "?transcribe=1")
        _turn(call_app, alice, older_call, "", recording=True,
              replaces=entry_id)
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        response = self._post(call_app, alice, entry_id, older_call,
                              "?transcribe=1")
        assert response.status_code == 402
        assert response.get_json()["entry_id"] == entry_id
        assert transcription.call_count == 1
        assert _db.session.get(Node, entry_id).get_content() == (
            "What I really said.")

    def test_only_where_the_turn_said_so(
            self, call_app, alice, transcription, older_call):
        entry, _ = _said(call_app, alice, older_call, "Clear words.")
        response = self._post(call_app, alice, entry.id, older_call,
                              "?transcribe=1")
        assert response.status_code == 409
        assert response.get_json()["code"] == "recording_not_expected"
        assert not transcription.called
        assert _db.session.get(Node, entry.id).audio_original_url

    def test_never_longer_than_the_call(
            self, call_app, alice, transcription, older_call, monkeypatch):
        import backend.utils.recording_limits as limits
        # Together: 40 s of the minute, then 40 more.
        monkeypatch.setattr(limits, "finalized_upload_seconds",
                            lambda p: 40.0)
        codes = []
        for _ in range(2):
            made = _turn(call_app, alice, older_call, "",
                         recording=True).get_json()
            codes.append(self._post(
                call_app, alice, made["entry_id"], older_call,
                "?transcribe=1").status_code)
        assert codes == [200, 409]
        assert transcription.call_count == 1

    def test_also_at_the_limit_but_no_reply(
            self, call_app, alice, transcription, older_call, monkeypatch):
        import backend.utils.spend as spend
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: True)
        response = self._post(call_app, alice, made["entry_id"], older_call,
                              "?transcribe=1")
        assert response.status_code == 402
        body = response.get_json()
        assert body["error"] == "monthly_spend_limit_reached"
        assert (body["text"], body["reply_id"]) == (
            "What I really said.", None)

    def test_not_where_ai_may_not_read(
            self, call_app, alice, transcription, older_call):
        made = _turn(call_app, alice, older_call, "",
                     recording=True).get_json()
        alice.default_ai_usage = "none"
        _db.session.commit()
        response = self._post(call_app, alice, made["entry_id"], older_call,
                              "?transcribe=1")
        assert response.status_code == 403
        assert not transcription.called

    def test_after_the_end(
            self, call_app, alice, transcription, older_call):
        made = _client(call_app, alice).post("/api/call/end", json={
            "call_id": older_call["call_id"], "recording": True}).get_json()
        body = self._post(call_app, alice, made["entry_id"], older_call,
                          "?transcribe=1", reply="0").get_json()
        assert body == {"entry_id": made["entry_id"], "reply_id": None,
                        "text": "What I really said."}


# ── The end ──────────────────────────────────────────────────────────────

class TestEnd:
    def _end(self, app, user, call, **body):  # noqa: F811
        # As a beacon sends it.
        return _client(app, user).post(
            "/api/call/end", data=json.dumps(
                {"call_id": call["call_id"], **body}),
            content_type="text/plain;charset=UTF-8")

    def test_neither_a_turn_nor_an_end_without_measure(
            self, call_app, alice):
        call = _start(call_app, alice)
        long = "word " * 20_001
        assert _turn(call_app, alice, call, long).status_code == 413
        assert self._end(call_app, alice, call, text=long).status_code == 413
        assert not _mine(alice)

    def test_words_not_yet_sent_are_an_entry(
            self, call_app, alice, task_mod):  # noqa: F811
        call = _start(call_app, alice)
        _, reply = _said(call_app, alice, call, "Hello.")
        _written(reply, "Hello to you.")
        task_mod.generate_llm_response.apply_async.reset_mock()
        response = self._end(call_app, alice, call, text="One more thing",
                             parent_id=reply.id)
        entry = _db.session.get(Node, response.get_json()["entry_id"])
        assert entry.get_content() == "One more thing"
        assert entry.parent_id == reply.id
        assert not task_mod.generate_llm_response.apply_async.called
        again = self._end(call_app, alice, call, text="One more thing",
                          parent_id=reply.id)
        assert again.get_json() == {"entry_id": entry.id}

    def test_the_same_word_twice_is_two_entries(self, call_app, alice):
        call = _start(call_app, alice)
        first, reply = _said(call_app, alice, call, "Yes.")
        _written(reply, "Sure?")
        response = self._end(call_app, alice, call, text="Yes.",
                             parent_id=reply.id)
        assert response.get_json()["entry_id"] != first.id

    def test_nothing_left(self, call_app, alice):
        call = _start(call_app, alice)
        assert self._end(call_app, alice, call).get_json() == {
            "entry_id": None}
        assert Node.query.count() == 0


# ── What it costs ────────────────────────────────────────────────────────

class TestTranscriptionCost:
    def _seconds(self):
        return [row.audio_duration_seconds for row in
                APICostLog.query.filter_by(model_id="gpt-live-transcribe")]

    def test_the_seconds_the_page_reports(self, call_app, alice):
        call = _start(call_app, alice)
        _turn(call_app, alice, call, "Hello there.", seconds=60)
        # 30 with the secret, and the rest of the minute.
        assert self._seconds() == [30, 30]
        rows = APICostLog.query.all()
        assert {r.request_type for r in rows} == {"transcription"}
        assert sum(r.cost_microdollars for r in rows) == 17000   # $0.017

    def test_reported_seconds_use_up_the_first_half_minute(
            self, call_app, alice):
        call = _start(call_app, alice)
        _turn(call_app, alice, call, "One.", seconds=20)
        _turn(call_app, alice, call, "Two.", seconds=20)
        _client(call_app, alice).post("/api/call/end", json={
            "call_id": call["call_id"], "seconds": 5})
        assert self._seconds() == [30, 10, 5]

    def test_at_least_what_the_words_take(self, call_app, alice):
        call = _start(call_app, alice)
        _turn(call_app, alice, call, "Hello.", seconds=30)
        entry, _ = _said(call_app, alice, call, "x" * 100, seconds=0)
        _said(call_app, alice, call, "x" * 150, seconds="NaN",
              replaces=entry.id)
        assert self._seconds() == [30, 4.0, 2.0]

    def test_at_most_a_session(self, call_app, alice):
        call = _start(call_app, alice)
        _turn(call_app, alice, call, "Hello", seconds=1e9)
        assert sum(self._seconds()) == live_call.MAX_REPORTED_SECONDS


# ── Timing ───────────────────────────────────────────────────────────────

def test_the_stages_of_a_turn(call_app, alice, monkeypatch):
    from backend.tests.test_voice_timing import FakeRedis
    from backend.utils import voice_timing
    fake = FakeRedis()
    monkeypatch.setattr(voice_timing, "_redis", lambda: fake)
    call = _start(call_app, alice)
    _, reply = _said(call_app, alice, call, "Hello there.")
    marks = fake.hashes[f"voice_timing:{reply.id}"]
    begun = float(marks["t:turn_saved"])
    for n, stage in enumerate(("llm_task_start", "llm_request", "first_text",
                               "chunk_cut")):
        voice_timing.mark(reply.id, stage, t=begun + n + 1)
    body = _client(call_app, alice).get("/api/call/timing").get_json()
    turn, = body["turns"]
    assert turn["node_id"] == reply.id
    assert turn["stages"]["queue"] == body["medians"]["context"] == 1.0
    assert 0 <= turn["stages"]["save"] < 5
    # Another person sees their own only.
    bob = _user("bob")
    _db.session.commit()
    call_app.config["LIVE_CALL_USER_IDS"] = {bob.id}
    assert _client(call_app, bob).get("/api/call/timing").get_json() == {
        "turns": [], "medians": {}}
