"""Send pressed again after a lost answer saves an entry once (#1008).

Each route that a writing form sends to (POST /nodes/ with a text or a
file, /textmode/start, /textmode/from-node, save-as-node, PUT /nodes/<id>)
gets the same request twice: the second answer is the first one, and
nothing is made, generated or counted twice. Also after a first request
that ended half way, while it still runs (the lock itself is in
test_send_once_postgres.py), and with an entry, a text or a setting that
changed in between. Requests without a key go on as before.
"""
import os
import pathlib
import sys
import tempfile
import uuid
from datetime import datetime
from io import BytesIO
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")
os.environ["AUDIO_STORAGE_PATH"] = tempfile.mkdtemp(prefix="wop-send-once-")
sys.modules.setdefault("ffmpeg", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Draft, Node, NodeTranscriptChunk, NodeVersion, User,
)
import backend.models as _real_backend_models  # noqa: E402
from backend.tests.module_stubs import stub_module  # noqa: E402

KEY = "4f1c2a90-press-one"
TEXT = "The train stood in the snow for an hour."


@pytest.fixture
def tasks(monkeypatch):
    """Stand-ins for the task modules the routes queue jobs in."""
    llm = MagicMock()
    llm.generate_llm_response.delay.return_value = MagicMock(id="llm-task")
    transcription = MagicMock()
    transcription.transcribe_audio.delay.return_value = MagicMock(
        id="tr-task")
    stub_module(monkeypatch, "backend.tasks.llm_completion", llm)
    stub_module(monkeypatch, "backend.tasks.transcription", transcription)
    llm.replies = llm.generate_llm_response.delay
    llm.transcriptions = transcription.transcribe_audio.delay
    return llm


@pytest.fixture
def app(tasks, monkeypatch, tmp_path):
    def affected(k):
        return (k in ("flask_login", "backend.models")
                or k.startswith("backend.routes"))
    saved = {k: sys.modules[k] for k in list(sys.modules) if affected(k)}
    sys.modules["flask_login"] = _real_flask_login
    sys.modules["backend.models"] = _real_backend_models
    for k in [k for k in list(sys.modules) if k.startswith("backend.routes")]:
        del sys.modules[k]

    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
        SECRET_KEY="test-secret", TESTING=True, DEFAULT_LLM_MODEL="gpt-5",
        SUPPORTED_MODELS={
            "gpt-5": {"provider": "openai", "api_model": "gpt-5"}},
    )
    # A crash inside a route is an answer the person never gets.
    app.config["PROPAGATE_EXCEPTIONS"] = False
    _db.init_app(app)
    login_manager = _real_flask_login.LoginManager(app)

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
    import backend.utils.privacy as privacy
    monkeypatch.setattr(privacy, "current_user",
                        _real_flask_login.current_user)
    app.audio_root = pathlib.Path(tmp_path)
    app.nodes, app.drafts = nodes, drafts
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()
    for k in [k for k in list(sys.modules) if affected(k)]:
        if k not in saved:
            del sys.modules[k]
    sys.modules.update(saved)


def _user(name):
    user = User(username=name, approved=True, plan="alpha")
    _db.session.add(user)
    _db.session.commit()
    return user


@pytest.fixture
def ines(app):
    return _user("ines")


def _client(app, user):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user.id)
        sess["_fresh"] = True

    # flask-login keeps the user on `g`, which the test's own app context
    # shares between the clients.
    def post(url, method="post", **kwargs):
        from flask import g
        g.pop("_login_user", None)
        return getattr(client, method)(url, **kwargs)
    return post


@pytest.fixture
def post(app, ines):
    return _client(app, ines)


def _entry(user, content="hello", parent_id=None, **kwargs):
    node = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
                node_type="user", privacy_level="private", ai_usage="chat",
                **kwargs)
    node.set_content(content)
    _db.session.add(node)
    _db.session.commit()
    return node


def _body(**changes):
    return {"content": TEXT, "privacy_level": "private", "ai_usage": "chat",
            "send_key": KEY, **changes}


# ── The routes: how a form sends, and what one press makes ───────────────

def _nodes(app, ines):
    return lambda post, **c: post("/api/nodes/", json=_body(**c))


def _nodes_reply(app, ines):
    parent = _entry(ines)
    return lambda post, **c: post(
        "/api/nodes/", json=_body(**{"parent_id": parent.id, **c}))


def _start(app, ines):
    return lambda post, **c: post("/api/textmode/start", json=_body(**c))


def _from_node(app, ines):
    parent = _entry(ines)
    url = f"/api/textmode/from-node/{parent.id}"
    return lambda post, **c: post(url, json=_body(**c))


def _recording(user, parent_id=None):
    """A finished recording with one stored piece of sound."""
    session = str(uuid.uuid4())
    draft = Draft(user_id=user.id, parent_id=parent_id, session_id=session,
                  streaming_status="completed", streaming_total_chunks=1,
                  streaming_completed_chunks=1, privacy_level="private",
                  ai_usage="chat")
    draft.set_content("as it was heard")
    _db.session.add(draft)
    _db.session.add(NodeTranscriptChunk(
        session_id=session, chunk_index=0, text="as it was heard",
        status="completed"))
    _db.session.commit()
    return session


def _sound(app, user, session):
    folder = app.audio_root / f"drafts/{user.id}/{session}"
    folder.mkdir(parents=True)
    (folder / "chunk_0000.webm").write_bytes(b"sound")


def _save_recording(app, ines, **settings):
    session = _recording(ines)
    _sound(app, ines, session)
    url = f"/api/drafts/streaming/{session}/save-as-node"
    send = lambda post, **c: post(url, json=_body(**{  # noqa: E731
        "agentic": True, "auto_generate": True, **settings, **c}))
    send.session = session
    return send


def _upload(app, ines):
    def send(post, **changes):
        fields = {k: v for k, v in _body(
            agentic="true", auto_generate="true", **changes).items()
            if k != "content" and v is not None}
        return post("/api/nodes/", data={
            "audio_file": (BytesIO(b"a voice"), "walk.m4a"), **fields},
            content_type="multipart/form-data")
    return send


ROUTES = {
    # route: (how, entries one press leaves, replies queued, transcriptions)
    "a text": (_nodes, 1, 0, 0),
    "a reply": (_nodes_reply, 2, 0, 0),
    "text mode": (_start, 3, 1, 0),
    "text mode under an entry": (_from_node, 4, 1, 0),
    "a recording": (_save_recording, 3, 1, 0),
    "a file": (_upload, 2, 0, 1),
}


@pytest.fixture(params=ROUTES, ids=lambda name: name.replace(" ", "-"))
def route(request, app, ines):
    how, entries, replies, transcriptions = ROUTES[request.param]
    send = how(app, ines)
    return request.param, send, entries, replies, transcriptions


def test_the_same_request_twice_is_one_entry_and_one_answer(
        route, post, tasks):
    _, send, entries, replies, transcriptions = route

    first = send(post)
    again = send(post)

    assert first.status_code in (201, 202), first.get_data(as_text=True)
    assert again.status_code == first.status_code
    # /from-node answers the tip as well the second time.
    assert {k: v for k, v in again.get_json().items()
            if k in first.get_json()} == first.get_json()
    assert Node.query.count() == entries
    assert tasks.replies.call_count == replies
    assert tasks.transcriptions.call_count == transcriptions


def test_a_later_press_gets_the_same_answer_too(route, post):
    _, send, entries, _, _ = route
    answers = [send(post).get_json() for _ in range(4)]
    assert answers[1] == answers[2] == answers[3]
    assert Node.query.count() == entries


@pytest.mark.parametrize("change", [
    {"privacy_level": "public"}, {"ai_usage": "train"},
    {"send_key": "4f1c2a90-press-two"},
])
def test_a_changed_setting_or_a_new_key_is_an_entry_of_its_own(
        route, post, change):
    name, send, entries, _, _ = route
    first = send(post)
    again = send(post, **change)
    if name == "a recording":
        # Its recording is part of the first entry: said, not hidden
        # (test_a_changed_text_of_a_saved_recording).
        assert again.status_code == 409
        return
    assert again.status_code == first.status_code, again.get_data(True)
    key = "id" if "id" in first.get_json() else "user_node_id"
    assert again.get_json()[key] != first.get_json()[key]
    assert Node.query.count() > entries


def test_a_changed_text_is_an_entry_of_its_own(route, post):
    name, send, _, _, _ = route
    if name in ("a file", "a recording"):
        pytest.skip("see the tests of these two below")
    send(post)
    send(post, content=TEXT + " Then it went on.")
    texts = [n.get_content() for n in Node.query.filter(
        Node.send_key.isnot(None)).order_by(Node.id)]
    assert texts == [TEXT, TEXT + " Then it went on."]


def test_without_a_key_everything_is_as_before(route, post):
    name, send, entries, _, _ = route
    first = send(post, send_key=None)
    again = send(post, send_key=None)
    assert first.status_code in (201, 202)
    assert Node.query.filter(Node.send_key.isnot(None)).count() == 0
    if name == "a recording":
        assert again.status_code == 404
        assert again.get_json() == {"error": "Streaming session not found"}
    else:
        assert again.status_code == first.status_code
        assert Node.query.count() > entries


# ── What the key can't do ────────────────────────────────────────────────

def test_a_key_shows_nothing_of_another_account(app, route, post, tasks):
    """Another account with the same key, text and settings gets an entry
    of its own (or, for a recording and an entry that aren't theirs, the
    refusal it gets today)."""
    name, send, _, _, _ = route
    first = send(post).get_json()
    before = Node.query.count()
    other = _user("matis")

    answer = send(_client(app, other))

    if name in ("a text", "text mode", "a file"):
        assert answer.status_code in (201, 202)
        ids = {v for k, v in answer.get_json().items() if k.endswith("id")
               and isinstance(v, int)}
        assert {Node.query.get(i).human_owner_id for i in ids} == {other.id}
    else:
        assert answer.status_code in (403, 404, 409)
        assert Node.query.count() == before
    assert not {first.get("id"), first.get("user_node_id")} & {
        n.id for n in Node.query.filter_by(human_owner_id=other.id)}


def test_a_key_alone_finds_nothing(app, post):
    """The key with another text: the first entry's text isn't in the
    answer."""
    _nodes(app, None)(post, content="what nobody should read")
    answer = _nodes(app, None)(post, content="a guess")
    assert "what nobody should read" not in answer.get_data(as_text=True)


def test_the_key_and_the_text_are_not_stored_readable(app, post):
    _nodes(app, None)(post)
    stored = Node.query.one().send_key
    assert len(stored) == 64
    assert KEY not in stored


@pytest.mark.parametrize("key", [7, ["a"], "x" * 65])
def test_a_malformed_key_is_refused(post, key):
    answer = post("/api/nodes/", json=_body(send_key=key))
    assert answer.status_code == 400
    assert answer.get_json() == {"error": "Invalid send_key"}
    assert Node.query.count() == 0


@pytest.mark.parametrize("files", [
    {}, {"audio_file": (BytesIO(b""), "")}])
def test_an_upload_without_a_file_is_refused_as_before(post, files):
    answers = [post("/api/nodes/", content_type="multipart/form-data",
                    data={"ai_usage": "chat", **key, **{
                        k: (BytesIO(b""), n) for k, (_, n) in files.items()}})
               for key in ({}, {"send_key": KEY})]
    assert answers[0].status_code == answers[1].status_code == 400
    assert answers[0].get_json() == answers[1].get_json()


def test_the_same_words_under_another_entry_are_another_entry(
        app, ines, post):
    one, two = _entry(ines), _entry(ines)
    a = post("/api/nodes/", json=_body(parent_id=one.id)).get_json()
    b = post("/api/nodes/", json=_body(parent_id=two.id)).get_json()
    assert (a["parent_id"], b["parent_id"]) == (one.id, two.id)


# ── The key of another route ─────────────────────────────────────────────

def test_a_recording_sent_again_as_text_after_a_reload(app, ines, post, tasks):
    """The page was loaded again: the text came back, the recording did
    not, so the form sends it to /textmode/start."""
    saved = _save_recording(app, ines)(post).get_json()
    again = post("/api/textmode/start",
                 json=_body(auto_generate=True)).get_json()
    assert (again["conversation_id"], again["user_node_id"],
            again["llm_node_id"]) == (
        saved["conversation_id"], saved["id"], saved["llm_node_id"])
    assert tasks.replies.call_count == 1


def test_a_plain_entry_is_not_the_answer_to_an_agentic_one(app, post):
    """Agentic Reply switched on after the first press: another entry, in
    a thread with the prompt."""
    plain = post("/api/nodes/", json=_body()).get_json()
    agentic = post("/api/textmode/start", json=_body()).get_json()
    assert agentic["user_node_id"] != plain["id"]
    assert Node.query.get(agentic["conversation_id"]).is_system_prompt


# ── The entry changed between the two presses ────────────────────────────

def _saved_id(answer):
    data = answer.get_json()
    return data.get("id") or data["user_node_id"]


def test_a_deleted_entry_is_saved_again(route, post):
    name, send, _, _, _ = route
    old = Node.query.get(_saved_id(send(post)))
    old.deleted_at = datetime.utcnow()
    _db.session.commit()

    again = send(post)

    if name == "a recording":
        # Its sound went with the entry: the text can be saved as typed.
        assert again.status_code == 409
        assert again.get_json()["code"] == "recording_closed"
        assert "no longer here" in again.get_json()["error"]
        return
    new = Node.query.get(_saved_id(again))
    assert new.id != old.id and new.deleted_at is None
    assert new.send_key is not None and Node.query.get(old.id).send_key is None
    # And from now on the new one is the answer.
    assert _saved_id(send(post)) == new.id


def test_changed_settings_stay_and_are_what_the_answer_says(app, ines, post):
    send = _nodes(app, ines)
    first = send(post).get_json()
    entry = Node.query.get(first["id"])
    entry.set_privacy_level("public")
    entry.ai_usage = "none"
    _db.session.commit()

    again = send(post).get_json()

    assert again["id"] == first["id"]
    assert (again["privacy_level"], again["ai_usage"]) == ("public", "none")
    assert Node.query.count() == 1


def test_an_entry_edited_meanwhile_keeps_the_edit(app, ines, post):
    send = _nodes(app, ines)
    entry = Node.query.get(send(post).get_json()["id"])
    entry.set_content("Written over since.")
    _db.session.commit()
    again = send(post).get_json()
    assert (again["id"], again["content"]) == (entry.id, "Written over since.")
    assert Node.query.count() == 1


@pytest.mark.parametrize("how", [_start, _from_node, _save_recording])
def test_a_deleted_reply_is_not_written_again(app, ines, post, tasks, how):
    send = how(app, ines)
    reply = Node.query.get(send(post).get_json()["llm_node_id"])
    reply.deleted_at = datetime.utcnow()
    _db.session.commit()
    again = send(post)
    assert "llm_node_id" not in again.get_json()
    assert tasks.replies.call_count == 1


def test_a_reply_whose_parent_was_deleted_is_still_the_answer(
        app, ines, post):
    parent = _entry(ines)
    first = post("/api/nodes/", json=_body(parent_id=parent.id))
    parent.deleted_at = datetime.utcnow()
    _db.session.commit()
    again = post("/api/nodes/", json=_body(parent_id=parent.id))
    assert again.status_code == 201
    assert again.get_json()["id"] == first.get_json()["id"]


def test_a_limit_the_first_press_filled_does_not_refuse_the_second(
        app, ines, post, monkeypatch):
    """A day's last public reply: the first press was the last one."""
    import backend.utils.public_reply_limits as limits
    from flask import jsonify
    parent = _entry(ines)
    first = post("/api/nodes/", json=_body(parent_id=parent.id))
    monkeypatch.setattr(
        limits, "public_reply_refusal",
        lambda *a: (jsonify({"error": "enough for today"}), 429))
    again = post("/api/nodes/", json=_body(parent_id=parent.id))
    assert again.get_json() == first.get_json()
    other = post("/api/nodes/", json=_body(
        parent_id=parent.id, send_key="another"))
    assert other.status_code == 429


# ── Long entries, and replies that are skipped ───────────────────────────

@pytest.mark.parametrize("how", [_nodes, _start, _save_recording])
def test_a_long_entry_has_the_same_parts(
        app, ines, post, tasks, how):
    long_text = "\n".join(["A paragraph of a very long walk. " * 1500] * 5)
    send = how(app, ines)
    first = send(post, content=long_text).get_json()
    count = Node.query.count()
    again = send(post, content=long_text).get_json()
    assert first["tip_id"] not in (first.get("id"), first.get("user_node_id"))
    assert again == first
    assert Node.query.count() == count


@pytest.mark.parametrize("how", [_start, _from_node, _save_recording])
def test_a_skipped_reply_says_why_again_and_comes_once_it_can(
        app, ines, post, tasks, monkeypatch, how):
    import backend.utils.spend as spend
    capped = [True]
    monkeypatch.setattr(spend, "user_is_capped", lambda *a, **k: capped[0])
    send = how(app, ines)
    first = send(post).get_json()
    again = send(post).get_json()
    assert first["spend_capped"] is again["spend_capped"] is True
    assert "llm_node_id" not in again
    assert tasks.replies.call_count == 0

    capped[0] = False
    later = send(post).get_json()
    assert Node.query.get(later["llm_node_id"]).parent_id == \
        first["user_node_id"]
    assert tasks.replies.call_count == 1


@pytest.mark.parametrize("how", [_start, _from_node, _save_recording])
def test_a_public_entry_says_again_that_it_gets_no_reply(
        app, ines, post, tasks, how):
    if how is _save_recording:
        send = _save_recording(app, ines, privacy_level="public")
    else:
        one = how(app, ines)
        send = lambda post: one(post, privacy_level="public")  # noqa: E731
    first = send(post).get_json()
    again = send(post).get_json()
    assert first["llm_error_code"] == again["llm_error_code"]
    assert first["llm_error"] == again["llm_error"]
    assert tasks.replies.call_count == 0


# ── The first request ended half way ─────────────────────────────────────

def _breaks_once(monkeypatch, module, name):
    real = getattr(module, name)
    calls = []

    def broken(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("the server was restarted here")
        return real(*args, **kwargs)
    monkeypatch.setattr(module, name, broken)


@pytest.mark.parametrize("step", ["sound", "reply"])
def test_a_recording_goes_on_where_the_first_press_ended(
        app, ines, post, tasks, monkeypatch, step):
    send = _save_recording(app, ines)
    if step == "sound":
        _breaks_once(monkeypatch, app.drafts, "move_session_audio_to_node")
    else:
        import backend.utils.llm_nodes as llm_nodes
        _breaks_once(monkeypatch, llm_nodes, "create_llm_placeholder")

    assert send(post).status_code == 500
    _db.session.rollback()
    entry = Node.query.filter(Node.send_key.isnot(None)).one()
    assert tasks.replies.call_count == 0

    again = send(post)

    assert again.status_code == 201
    data = again.get_json()
    assert data["id"] == entry.id
    assert data["llm_node_id"] and tasks.replies.call_count == 1
    assert Node.query.count() == 3
    assert Draft.query.count() == 0
    assert NodeTranscriptChunk.query.one().node_id == entry.id
    folder = app.audio_root / f"nodes/{ines.id}/{entry.id}"
    assert (folder / "chunk_0000.webm").read_bytes() == b"sound"


@pytest.mark.parametrize("step", ["file", "transcription"])
def test_a_file_goes_on_where_the_first_press_ended(
        app, ines, post, tasks, monkeypatch, step):
    send = _upload(app, ines)
    if step == "file":
        _breaks_once(monkeypatch, app.nodes, "_save_audio_file")
    else:
        real = tasks.transcriptions.return_value
        tasks.transcriptions.side_effect = [RuntimeError("no queue"), real]

    assert send(post).status_code == 500
    _db.session.rollback()
    again = send(post)

    assert again.status_code == 201
    data = again.get_json()
    entry = Node.query.filter(Node.send_key.isnot(None)).one()
    assert data["id"] == entry.id
    assert data["conversation_id"] == entry.parent_id
    assert data["transcription_task_id"] == "tr-task"
    args, kwargs = tasks.transcriptions.call_args
    assert pathlib.Path(args[1]).exists()
    assert kwargs == {"auto_reply_model": "gpt-5"}
    assert Node.query.count() == 2


@pytest.mark.parametrize("case", ["deleted", "recorded again"])
def test_ended_after_the_key_moved_and_before_the_new_entry(
        app, ines, post, monkeypatch, case):
    """The first entry has no key by then; the next press makes the entry
    the ended one would have made, and only that."""
    if case == "deleted":
        send = again = _nodes(app, ines)
    else:
        send, again = _save_recording(app, ines), _save_recording(app, ines)
    old = _saved_id(send(post))
    if case == "deleted":
        Node.query.get(old).deleted_at = datetime.utcnow()
        _db.session.commit()
    _breaks_once(monkeypatch, Node, "set_content")

    assert again(post).status_code == 500
    _db.session.rollback()
    assert Node.query.filter(Node.send_key.isnot(None)).count() == 0

    new = _saved_id(again(post))
    assert new != old
    assert _saved_id(again(post)) == new
    kept = Node.query.get(old)
    assert kept.get_content() == TEXT
    assert (kept.deleted_at is None) == (case == "recorded again")


def test_another_file_with_the_same_name_and_size(app, ines, post, tasks):
    def upload(sound, name="Recording.wav"):
        return post("/api/nodes/", content_type="multipart/form-data", data={
            "audio_file": (BytesIO(sound), name), "ai_usage": "chat",
            "privacy_level": "private", "send_key": KEY})
    one, other = b"a" * 1000, b"b" * 1000
    first, second = _saved_id(upload(one)), _saved_id(upload(other))
    assert first != second
    assert tasks.transcriptions.call_count == 2
    assert _saved_id(upload(one)) == first
    stored = [pathlib.Path(call.args[1]).read_bytes()
              for call in tasks.transcriptions.call_args_list]
    assert stored == [one, other]


@pytest.mark.parametrize("stored", [True, False])
def test_the_kind_of_file_is_checked_at_every_press(
        app, ines, post, tasks, monkeypatch, stored):
    """Also when the first press saved the entry and not yet the file."""
    def upload(name, key=KEY):
        return post("/api/nodes/", content_type="multipart/form-data", data={
            "audio_file": (BytesIO(b"a voice"), name), "ai_usage": "chat",
            "privacy_level": "private", "send_key": key})

    def files():
        return sorted(p for p in app.audio_root.rglob("*") if p.is_file())
    if not stored:
        _breaks_once(monkeypatch, app.nodes, "_save_audio_file")
    assert upload("walk.m4a").status_code == (201 if stored else 500)
    _db.session.rollback()
    entry, before = Node.query.one(), files()

    first = upload("walk.txt", key="another-press")
    second = upload("walk.txt")
    assert first.status_code == second.status_code == 415
    assert second.get_json() == first.get_json()
    assert Node.query.count() == 1
    assert files() == before
    assert (entry.audio_original_url is not None) == stored

    assert _saved_id(upload("renamed.m4a")) == entry.id
    assert entry.audio_original_url.endswith(".m4a")
    assert _saved_id(upload("walk.mp3")) != entry.id


def test_no_reply_is_made_up_for_an_entry_set_to_none_meanwhile(
        app, ines, post, tasks, monkeypatch):
    import backend.utils.llm_nodes as llm_nodes
    send = _save_recording(app, ines)
    _breaks_once(monkeypatch, llm_nodes, "create_llm_placeholder")
    send(post)
    _db.session.rollback()
    entry = Node.query.filter(Node.send_key.isnot(None)).one()
    entry.ai_usage = "none"
    _db.session.commit()

    again = send(post).get_json()

    assert again["id"] == entry.id
    assert again["llm_error_code"] == "ai_usage_none"
    assert tasks.replies.call_count == 0


# ── The first request still runs ─────────────────────────────────────────

def test_while_the_first_one_runs_the_second_says_so(
        route, post, tasks, monkeypatch):
    from backend.utils import send_once
    _, send, _, _, _ = route
    before = Node.query.count()
    monkeypatch.setattr(send_once, "WAIT_SECONDS", 0.15)
    monkeypatch.setattr(send_once, "_try_lock", lambda digest: False)
    answer = send(post)
    assert answer.status_code == 503
    assert answer.get_json() == {
        "code": "still_saving",
        "error": "This entry is still being saved. Press Send again in a "
                 "moment."}
    assert Node.query.count() == before
    assert not tasks.replies.called and not tasks.transcriptions.called


def test_the_second_waits_a_moment_for_the_first(app, ines, post,
                                                 monkeypatch):
    from backend.utils import send_once
    send = _nodes(app, ines)
    first = send(post).get_json()
    tries = iter([False, False, True])
    slept = []
    monkeypatch.setattr(send_once, "_try_lock", lambda digest: next(tries))
    monkeypatch.setattr(send_once.time, "sleep", slept.append)
    assert send(post).get_json() == first
    assert slept == [send_once.RETRY_SECONDS] * 2


# ── A recording whose session is over ────────────────────────────────────

def test_a_changed_text_of_a_saved_recording(app, ines, post):
    """The recording is part of the first entry. The answer says so, and
    the form's next Send, without the recording, saves the new text."""
    send = _save_recording(app, ines)
    first = send(post).get_json()
    changed = TEXT + " Then it went on."

    again = send(post, content=changed)

    assert again.status_code == 409
    assert again.get_json() == {
        "code": "recording_closed",
        "error": "This recording is already saved as an entry, as it was "
                 "when you first pressed Send. Press Send again to save "
                 "this version as a new entry."}
    typed = post("/api/textmode/start", json=_body(content=changed))
    assert typed.get_json()["user_node_id"] != first["id"]
    assert Node.query.get(first["id"]).get_content() == TEXT


def test_a_recording_saved_without_a_text_in_the_request(app, ines, post):
    """The text on its row counts: the same press gets its entry; changed
    after a first request that ended half way, it is an entry of its own."""
    send = _save_recording(app, ines)
    url = f"/api/drafts/streaming/{send.session}/save-as-node"
    body = {k: v for k, v in _body().items() if k != "content"}
    first = post(url, json=body)
    assert first.get_json()["content"] == "as it was heard"
    assert post(url, json=body).get_json() == first.get_json()

    other = _save_recording(app, ines)
    url = f"/api/drafts/streaming/{other.session}/save-as-node"
    from unittest.mock import patch
    with patch.object(app.drafts, "move_session_audio_to_node",
                      side_effect=RuntimeError("restarted here")):
        assert post(url, json={**body, "send_key": "two"}).status_code == 500
    _db.session.rollback()
    draft = Draft.query.filter_by(session_id=other.session).one()
    draft.set_content("as it was corrected")
    _db.session.commit()
    again = post(url, json={**body, "send_key": "two"})
    assert again.get_json()["content"] == "as it was corrected"
    assert Node.query.count() == 3


def test_a_recording_saved_by_another_request_while_this_one_closes_it(
        app, ines, post):
    """The recording is closed in a step of its own (A.247), and the key is
    free for that moment: another request of the same press can save the
    entry in it. Then that is this one's answer too."""
    from unittest.mock import patch
    send, close = _save_recording(app, ines), app.drafts._close_for_saving
    other, answers = _client(app, ines), []

    def closing(*args):
        closed = close(*args)
        if not answers:
            answers.append("on its way")
            answers.append(send(other))
        return closed

    with patch.object(app.drafts, "_close_for_saving", closing):
        answer = send(post)
    assert answer.status_code == answers[1].status_code == 201
    assert answer.get_json() == answers[1].get_json()
    assert Node.query.count() == 3


@pytest.mark.parametrize("first", [_save_recording, _start])
def test_the_same_words_said_again_are_an_entry_with_their_own_sound(
        app, ines, post, first):
    """The answer was lost, the page was loaded again and the person said
    it once more: another recording, never put over the first one."""
    one = _saved_id(first(app, ines)(post))
    again = _save_recording(app, ines)
    answer = again(post)
    assert answer.status_code == 201
    two = answer.get_json()["id"]
    assert two != one
    chunk = NodeTranscriptChunk.query.filter_by(session_id=again.session)
    assert chunk.one().node_id == two
    # The key is the second one's now.
    assert _saved_id(again(post)) == two
    assert Node.query.get(one).send_key is None


# ── Save on the edit form ────────────────────────────────────────────────

class TestSaveAnEditAgain:
    @pytest.fixture
    def edit(self, ines, post):
        entry = _entry(ines, "As it was.")

        def save(**changes):
            return post(f"/api/nodes/{entry.id}", method="put", json={
                "content": "As it is now.", "base_content": "As it was.",
                "privacy_level": "private", "ai_usage": "chat", **changes})
        save.entry = entry
        return save

    def test_the_second_save_goes_on(self, edit):
        assert edit().status_code == 200
        again = edit()
        assert again.status_code == 200
        assert again.get_json()["node"]["content"] == "As it is now."
        assert NodeVersion.query.count() == 1

    def test_with_settings_the_first_one_changed(self, edit):
        wider = {"privacy_level": "public", "ai_usage": "train"}
        assert edit(**wider).status_code == 200
        assert edit(**wider).status_code == 200
        assert edit.entry.privacy_level == "public"

    @pytest.mark.parametrize("wider", [
        {"privacy_level": "public"}, {"ai_usage": "train"}])
    def test_not_where_more_could_read_it(self, edit, wider):
        """Saved, then narrowed in another window: the second press would
        open it up again."""
        edit(**wider)
        edit.entry.set_privacy_level("private")
        edit.entry.ai_usage = "chat"
        _db.session.commit()
        again = edit(**wider)
        assert again.status_code == 409
        assert again.get_json()["code"] == "content_changed"
        assert (edit.entry.privacy_level, edit.entry.ai_usage) == (
            "private", "chat")

    def test_a_newer_text_still_stops_it(self, edit):
        edit()
        edit.entry.set_content("Newer, from the phone.")
        _db.session.commit()
        again = edit()
        assert again.status_code == 409
        assert edit.entry.get_content() == "Newer, from the phone."


def test_the_deletion_of_the_writing_takes_the_key_along(app, ines, post):
    from backend.utils.user_purge import _tombstone
    _nodes(app, ines)(post)
    entry = Node.query.one()
    _tombstone([entry.id], datetime.utcnow())
    _db.session.commit()
    _db.session.refresh(entry)
    assert entry.send_key is None
