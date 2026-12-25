"""Send pressed again while the first request still runs, on PostgreSQL
(see test_send_once.py for the rule).

Runs only against a throwaway Postgres database named by
LOORE_TEST_POSTGRES_URL (it creates and drops every table in it); skipped
otherwise, like test_payments_postgres.py. The first request is stopped at
a named step; the second one arrives meanwhile.
"""
import os
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENCRYPTION_DISABLED", "true")
os.environ.setdefault("AUDIO_STORAGE_PATH",
                      tempfile.mkdtemp(prefix="wop-send-once-pg-"))
sys.modules.setdefault("ffmpeg", MagicMock())

from flask import Flask  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Draft, Node, NodeReader, NodeTranscriptChunk, NodeVersion, User,
    UserNotification,
)
from backend.tests.module_stubs import stub_module  # noqa: E402

KEY = "4f1c2a90-press-one"
TEXT = "The train stood in the snow for an hour."
PRESSES = 6


@pytest.fixture
def app(monkeypatch, tmp_path):
    from flask_login import LoginManager
    llm, transcription = MagicMock(), MagicMock()
    llm.generate_llm_response.delay.return_value = MagicMock(id="llm-task")
    transcription.transcribe_audio.delay.return_value = MagicMock(id="tr")
    stub_module(monkeypatch, "backend.tasks.llm_completion", llm)
    stub_module(monkeypatch, "backend.tasks.transcription", transcription)

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=PG_URL, SECRET_KEY="test-secret",
        SQLALCHEMY_ENGINE_OPTIONS={"pool_size": PRESSES + 4},
        TESTING=True, DEFAULT_LLM_MODEL="gpt-5", SUPPORTED_MODELS={
            "gpt-5": {"provider": "openai", "api_model": "gpt-5"}})
    _db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return _db.session.get(User, int(user_id))

    import backend.routes.drafts as drafts
    import backend.routes.nodes as nodes
    from backend.routes.textmode import textmode_bp
    app.register_blueprint(nodes.nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(drafts.drafts_bp, url_prefix="/api/drafts")
    app.register_blueprint(textmode_bp, url_prefix="/api/textmode")
    monkeypatch.setattr(nodes, "get_openai_chat_key", lambda cfg: "key")
    monkeypatch.setattr(nodes, "AUDIO_STORAGE_ROOT", tmp_path)
    monkeypatch.setattr(drafts, "AUDIO_STORAGE_ROOT", tmp_path)
    app.nodes, app.drafts = nodes, drafts
    app.replies = llm.generate_llm_response.delay
    app.transcriptions = transcription.transcribe_audio.delay
    with app.app_context():
        _db.drop_all()
        _db.create_all()
        user = User(username="ines", approved=True, plan="alpha")
        # Its row is made with the first reply otherwise, and two at once
        # would be about that and not about the key.
        _db.session.add_all([user, User(twitter_id="llm-gpt-5",
                                        username="gpt-5")])
        _db.session.commit()
        app.user_id = user.id
    yield app
    with app.app_context():
        _db.session.remove()
        _db.drop_all()
        _db.engine.dispose()


def _request(app, url, **kwargs):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(app.user_id)
        sess["_fresh"] = True
    return client.post(url, **kwargs)


def _body(**extra):
    return {"json": {"content": TEXT, "privacy_level": "private",
                     "ai_usage": "chat", "send_key": KEY, **extra}}


def _typed(app):
    return "/api/nodes/", lambda: _body()


def _start(app):
    return "/api/textmode/start", lambda: _body()


def _parent(app):
    with app.app_context():
        node = Node(user_id=app.user_id, human_owner_id=app.user_id,
                    node_type="user", ai_usage="chat")
        node.set_content("above")
        _db.session.add(node)
        _db.session.commit()
        return node.id


def _reply(app):
    parent = _parent(app)
    return "/api/nodes/", lambda: _body(parent_id=parent)


def _from_node(app):
    return f"/api/textmode/from-node/{_parent(app)}", lambda: _body()


def _recording(app):
    session = str(uuid.uuid4())
    with app.app_context():
        draft = Draft(user_id=app.user_id, session_id=session,
                      streaming_status="completed", privacy_level="private",
                      ai_usage="chat")
        draft.set_content(TEXT)
        _db.session.add_all([draft, NodeTranscriptChunk(
            session_id=session, chunk_index=0, status="completed")])
        _db.session.commit()
    return (f"/api/drafts/streaming/{session}/save-as-node",
            lambda: _body(agentic=True, auto_generate=True))


def _file(app):
    return "/api/nodes/", lambda: {
        "data": {"audio_file": (BytesIO(b"a voice"), "walk.m4a"),
                 "ai_usage": "chat", "privacy_level": "private",
                 "send_key": KEY},
        "content_type": "multipart/form-data"}


# route: entries of one press, replies queued, transcriptions queued
ROUTES = {_typed: (1, 0, 0), _reply: (2, 0, 0), _start: (3, 1, 0),
          _from_node: (4, 1, 0), _recording: (3, 1, 0), _file: (1, 0, 1)}


class _Stop:
    """Holds the first call of a function until told to go on."""

    def __init__(self, monkeypatch, owner, name):
        self.reached, self.go = threading.Event(), threading.Event()
        real = getattr(owner, name)
        first = []

        def held(*args, **kwargs):
            if not first:
                first.append(1)
                self.reached.set()
                assert self.go.wait(20)
            return real(*args, **kwargs)
        monkeypatch.setattr(owner, name, held)


def _in_thread(app, url, kwargs, answers):
    def run():
        started = time.monotonic()
        answer = _request(app, url, **kwargs)
        answers.append((answer.status_code, answer.get_json(),
                        time.monotonic() - started))
    thread = threading.Thread(target=run)
    thread.start()
    return thread


def _request_in_thread(app, url, kwargs):
    """The answer of a request made and finished meanwhile."""
    answers = []
    _in_thread(app, url, kwargs, answers).join()
    assert answers[0][0] == 201
    return answers[0][1]


def _waiting_in_the_database(app):
    with app.app_context():
        return _db.session.execute(text(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = "
            "current_database() AND wait_event_type = 'Lock'")).scalar()


def _same(one, two):
    # A reply is saved before its job is queued, so a press in between gets
    # the reply without the job's id (docs/SEND-ONCE.md).
    shared = set(one) & set(two) - {"task_id"}
    assert {k: one[k] for k in shared} == {k: two[k] for k in shared}


@pytest.mark.parametrize("how", ROUTES, ids=lambda f: f.__name__[1:])
def test_presses_at_the_same_moment_make_one_entry(app, how):
    entries, replies, transcriptions = ROUTES[how]
    url, body = how(app)
    answers = []
    threads = [_in_thread(app, url, body(), answers) for _ in range(PRESSES)]
    for thread in threads:
        thread.join()
    assert {code for code, _, _ in answers} <= {201, 202}, answers
    for _, answer, _ in answers:
        _same(answer, answers[0][1])
    with app.app_context():
        assert Node.query.count() == entries
    assert app.replies.call_count == replies
    assert app.transcriptions.call_count == transcriptions


@pytest.mark.parametrize("how", ROUTES, ids=lambda f: f.__name__[1:])
def test_the_second_waits_for_a_first_that_is_saving(app, monkeypatch, how):
    """Stopped before anything is committed."""
    url, body = how(app)
    stop = _Stop(monkeypatch, Node, "set_content")
    answers = []
    first = _in_thread(app, url, body(), answers)
    assert stop.reached.wait(10)
    second = _in_thread(app, url, body(), answers)
    time.sleep(0.5)
    assert answers == []
    assert _waiting_in_the_database(app) == 0
    stop.go.set()
    first.join()
    second.join()
    _same(answers[0][1], answers[1][1])
    with app.app_context():
        assert Node.query.count() == ROUTES[how][0]


@pytest.mark.parametrize("how", ROUTES, ids=lambda f: f.__name__[1:])
def test_a_first_that_takes_long_is_not_waited_for(app, monkeypatch, how):
    from backend.utils import send_once
    url, body = how(app)
    stop = _Stop(monkeypatch, Node, "set_content")
    answers = []
    first = _in_thread(app, url, body(), answers)
    assert stop.reached.wait(10)

    started = time.monotonic()
    second = _request(app, url, **body())
    took = time.monotonic() - started

    assert second.status_code == 503
    assert second.get_json()["code"] == "still_saving"
    assert send_once.WAIT_SECONDS <= took < send_once.WAIT_SECONDS + 1.5
    stop.go.set()
    first.join()
    third = _request(app, url, **body())
    _same(third.get_json(), answers[0][1])
    with app.app_context():
        assert Node.query.count() == ROUTES[how][0]


@pytest.mark.parametrize("step", ["sound", "reply"])
def test_a_recording_between_its_steps(app, monkeypatch, step):
    """The entry is committed, its sound or its reply is being done."""
    import backend.utils.llm_nodes as llm_nodes
    url, body = _recording(app)
    stop = (_Stop(monkeypatch, app.drafts, "move_session_audio_to_node")
            if step == "sound"
            else _Stop(monkeypatch, llm_nodes, "create_llm_placeholder"))
    answers = []
    first = _in_thread(app, url, body(), answers)
    assert stop.reached.wait(10)
    second = _in_thread(app, url, body(), answers)
    time.sleep(0.4)
    assert answers == []
    stop.go.set()
    first.join()
    second.join()
    assert [code for code, _, _ in answers] == [201, 201]
    _same(answers[0][1], answers[1][1])
    assert answers[0][1]["llm_node_id"]
    assert app.replies.call_count == 1
    with app.app_context():
        assert Node.query.count() == 3 and Draft.query.count() == 0


def test_a_file_that_is_being_stored(app, monkeypatch):
    url, body = _file(app)
    stop = _Stop(monkeypatch, app.nodes, "_save_audio_file")
    answers = []
    first = _in_thread(app, url, body(), answers)
    assert stop.reached.wait(10)
    second = _in_thread(app, url, body(), answers)
    time.sleep(0.4)
    assert answers == []
    stop.go.set()
    first.join()
    second.join()
    _same(answers[0][1], answers[1][1])
    assert app.transcriptions.call_count == 1


def _again(app, case):
    """A first entry, and the press that makes another one with its key:
    (the first entry's id, url, body)."""
    url, body = (_typed if case == "deleted" else _recording)(app)
    old = _request(app, url, **body()).get_json()["id"]
    if case == "recorded again":
        return (old, *_recording(app))
    with app.app_context():
        _db.session.get(Node, old).deleted_at = datetime.utcnow()
        _db.session.commit()
    return old, url, body


@pytest.mark.parametrize("case", ["deleted", "recorded again"])
def test_the_key_moves_in_a_step_of_its_own(app, monkeypatch, case):
    """Another request can change the first entry while the new text is
    prepared."""
    old, url, body = _again(app, case)
    stop = _Stop(monkeypatch, Node, "set_content")
    answers = []
    press = _in_thread(app, url, body(), answers)
    assert stop.reached.wait(10)
    try:
        with app.app_context():
            _db.session.execute(text("SET LOCAL statement_timeout = '2s'"))
            row = _db.session.execute(text(
                "UPDATE node SET updated_at = updated_at WHERE id = :id "
                "RETURNING send_key"), {"id": old}).one()
            assert row.send_key is None
            _db.session.commit()
    finally:
        stop.go.set()
        press.join()
    assert answers[0][0] == 201
    assert answers[0][1]["id"] != old


def _saved(app):
    """What is stored: entries with their keys, recordings still open."""
    with app.app_context():
        return (_db.session.query(Node.id, Node.send_key, Node.parent_id)
                .order_by(Node.id).all(), Draft.query.count())


@pytest.mark.parametrize("case", ["deleted", "recorded again"])
def test_an_answer_at_once_while_the_first_entry_is_being_changed(app, case):
    """Nothing is saved then, and the next press saves."""
    old, url, body = _again(app, case)
    before = _saved(app)
    answers = []
    with app.app_context():
        other = _db.engine.connect()
    try:
        other.execute(text("UPDATE node SET updated_at = updated_at "
                           "WHERE id = :id"), {"id": old})
        press = _in_thread(app, url, body(), answers)
        press.join(5)
        in_time = list(answers)
        kept = other.execute(text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND "
            "database = (SELECT oid FROM pg_database "
            "WHERE datname = current_database())")).scalar()
    finally:
        other.rollback()
        other.close()
        press.join()
    assert in_time, "no answer yet"
    status, answer, seconds = in_time[0]
    assert (status, answer["code"]) == (503, "still_saving")
    assert seconds < 1
    assert kept == 0
    assert _saved(app) == before

    again = _request(app, url, **body())
    assert again.status_code == 201
    assert again.get_json()["id"] != old
    with app.app_context():
        assert _db.session.get(Node, old).send_key is None
    assert _request(app, url, **body()).get_json()["id"] \
        == again.get_json()["id"]


def test_a_reply_being_written_under_the_first_entry_changes_nothing(app):
    old, url, body = _again(app, "recorded again")
    with app.app_context():
        reply = Node(user_id=app.user_id, human_owner_id=app.user_id,
                     node_type="user", parent_id=old)
        reply.set_content("below")
        _db.session.add(reply)
        _db.session.flush()
        answers = []
        _in_thread(app, url, body(), answers).join()
        _db.session.commit()
    assert answers[0][0] == 201
    assert answers[0][1]["id"] != old


@pytest.mark.parametrize("case", ["deleted", "recorded again"])
def test_the_press_was_saved_while_the_key_moved(app, monkeypatch, case):
    """Between the two steps another request of the same press comes first:
    its entry is the answer."""
    from backend.utils import send_once
    old, url, body = _again(app, case)
    real, between = send_once._take_key_away, []

    def take(digest):
        had = real(digest)
        if had and not between:
            between.append(1)
            between.append(_request_in_thread(app, url, body()))
        return had
    monkeypatch.setattr(send_once, "_take_key_away", take)
    answer = _request(app, url, **body())
    assert answer.status_code == 201
    assert answer.get_json()["id"] == between[1]["id"] != old


def test_the_key_was_used_again_while_it_moved(app, monkeypatch):
    """A third recording of the same words takes the key between the two
    steps: every recording has its own entry."""
    from backend.utils import send_once
    old, url, body = _again(app, "recorded again")
    third_url, third_body = _recording(app)
    real, between = send_once._take_key_away, []

    def take(digest):
        had = real(digest)
        if had and not between:
            between.append(1)
            between.append(_request_in_thread(app, third_url, third_body()))
        return had
    monkeypatch.setattr(send_once, "_take_key_away", take)
    answer = _request(app, url, **body())
    assert answer.status_code == 201
    assert len({old, between[1]["id"], answer.get_json()["id"]}) == 3


def test_another_key_and_no_key_wait_for_nothing(app, monkeypatch):
    url, body = _typed(app)
    stop = _Stop(monkeypatch, Node, "set_content")
    first = _in_thread(app, url, body(), [])
    assert stop.reached.wait(10)
    for key in ("another", None):
        started = time.monotonic()
        answer = _request(app, url, **_body(send_key=key))
        assert answer.status_code == 201
        assert time.monotonic() - started < 1
    stop.go.set()
    first.join()


def test_the_database_keeps_one_entry_per_key_and_person(app):
    with app.app_context():
        for owner, key in ((app.user_id, "a" * 64), (app.user_id, None),
                           (app.user_id, None), (app.user_id + 1, "a" * 64)):
            _db.session.add(Node(user_id=owner, human_owner_id=owner,
                                 node_type="user", send_key=key))
            _db.session.commit()
        _db.session.add(Node(user_id=app.user_id, human_owner_id=app.user_id,
                             node_type="user", send_key="a" * 64))
        with pytest.raises(IntegrityError):
            _db.session.commit()
        _db.session.rollback()


# ── Save on the edit form ────────────────────────────────────────────────

def _put(app, node_id, answers=None, **body):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(app.user_id)
        sess["_fresh"] = True
    answer = client.put(f"/api/nodes/{node_id}", json={
        "privacy_level": "circles", "ai_usage": "chat",
        "circle_ids": [], "circle_usernames": ["matis"], **body})
    if answers is not None:
        answers.append(answer)
    return answer


def _who_reads(app):
    with app.app_context():
        found = ([(n.id, n.privacy_level, n.audience_root_id,
                   n.circle_loore_reads, n.get_content())
                  for n in Node.query.order_by(Node.id)],
                 sorted((r.node_id, r.user_id) for r in NodeReader.query),
                 NodeVersion.query.count(), UserNotification.query.count())
        _db.session.rollback()
        return found


@pytest.mark.parametrize("taking_back", ["done", "running"])
def test_a_second_save_is_taken_back_as_a_whole(app, monkeypatch, taking_back):
    """The first Save shared the entry and the discussion above it, and its
    answer was lost. The author takes the discussion back in another tab;
    the second press then writes nothing (test_send_once_shared), also when
    it arrives while the other tab's request still runs, and it holds no
    row afterwards."""
    from backend.utils import circles
    app.config["CIRCLES_V1"] = True
    above = _parent(app)
    with app.app_context():
        entry = Node(user_id=app.user_id, human_owner_id=app.user_id,
                     node_type="user", ai_usage="chat", parent_id=above)
        entry.set_content("Old.")
        _db.session.add_all([entry, User(username="matis", approved=True,
                                         plan="alpha")])
        _db.session.commit()
        entry_id = entry.id
    press = dict(content="New.", base_content="Old.", share_path=True)
    assert _put(app, entry_id, **press).status_code == 200
    shared = _who_reads(app)
    assert shared[0][0][:3] == (above, "circles", entry_id)
    assert _put(app, entry_id, **press).status_code == 200
    assert _who_reads(app) == shared

    back = dict(content="New.", base_content="New.", share_path=False)
    answers = []
    if taking_back == "done":
        assert _put(app, entry_id, **back).status_code == 200
        again = _put(app, entry_id, **press)
    else:
        stop = _Stop(monkeypatch, circles, "release_thread_path")
        other = threading.Thread(target=_put, args=(app, entry_id),
                                 kwargs=dict(back, answers=[]))
        other.start()
        assert stop.reached.wait(20)
        second = threading.Thread(target=_put, args=(app, entry_id, answers),
                                  kwargs=press)
        second.start()
        for _ in range(100):
            if _waiting_in_the_database(app):
                break
            time.sleep(0.1)
        assert _waiting_in_the_database(app)
        stop.go.set()
        other.join()
        second.join()
        again = answers[0]
    assert again.status_code == 409, again.get_json()
    assert again.get_json()["code"] == "content_changed"
    taken_back = _who_reads(app)
    assert taken_back[0][0][:3] == (above, "private", None)
    assert taken_back[1:] == shared[1:] and taken_back[0][1] == shared[0][1]
    with app.app_context():
        _db.session.execute(text("SELECT id FROM node FOR UPDATE NOWAIT"))
        _db.session.rollback()


def test_two_forms_share_one_entry_at_the_same_time(app, monkeypatch):
    """Both forms got the entry before it was shared. The second request
    waits for the first one, and then changes nothing."""
    from backend.utils import circles
    app.config["CIRCLES_V1"] = True
    with app.app_context():
        entry = Node(user_id=app.user_id, human_owner_id=app.user_id,
                     node_type="user", ai_usage="chat",
                     privacy_level="circles")
        entry.set_content(TEXT)
        _db.session.add_all([entry] + [
            User(username=name, approved=True, plan="alpha")
            for name in ("matis", "nora")])
        _db.session.commit()
        entry_id = entry.id

    def share(name, answers):
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["_user_id"] = str(app.user_id)
            sess["_fresh"] = True
        answer = client.put(f"/api/nodes/{entry_id}/audience", json={
            "circle_ids": [], "circle_usernames": [name], "if_unset": True})
        answers.append((answer.status_code, answer.get_json()))

    first, second = [], []
    stop = _Stop(monkeypatch, circles, "apply_requested_sharing")
    threads = [threading.Thread(target=share, args=("matis", first)),
               threading.Thread(target=share, args=("nora", second))]
    threads[0].start()
    assert stop.reached.wait(20)
    threads[1].start()
    for _ in range(100):
        if _waiting_in_the_database(app):
            break
        time.sleep(0.1)
    assert _waiting_in_the_database(app)
    stop.go.set()
    for thread in threads:
        thread.join()
    assert first[0][0] == 200 and "already_set" not in first[0][1]
    assert second == [(200, {"id": entry_id, "already_set": True})]
    with app.app_context():
        assert [User.query.get(r.user_id).username
                for r in NodeReader.query] == ["matis"]
        assert UserNotification.query.count() == 1
