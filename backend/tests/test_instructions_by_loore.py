"""Whose instructions a session begins with (A.242): the thread's page calls
them Loore's only when Loore wrote them. A version the person saved on the
Prompts page is linked to the thread as the default is, so the link says
nothing; the server says it from where the text comes from."""
import pytest
from flask import Flask, g

from backend.extensions import db as _db
from backend.models import Node, User, UserPrompt
from backend.utils.prompts import load_default_prompt

KEY = "textmode"
MINE = "Answer me in one line, always."


@pytest.fixture
def app():
    from flask_login import LoginManager
    from backend.routes.nodes import nodes_bp
    from backend.routes.prompts import prompts_bp
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="test",
        TESTING=True, DEFAULT_LLM_MODEL="gpt-5",
        SUPPORTED_MODELS={"gpt-5": {"provider": "openai",
                                    "api_model": "gpt-5"}})
    _db.init_app(app)
    LoginManager(app).user_loader(lambda i: _db.session.get(User, int(i)))
    app.register_blueprint(nodes_bp, url_prefix="/api/nodes")
    app.register_blueprint(prompts_bp, url_prefix="/api/prompts")
    with app.app_context():
        _db.create_all()
        _db.session.add_all([User(username=n, default_ai_usage="chat",
                                  approved=True) for n in ("ines", "bo")])
        _db.session.commit()
        yield app
        _db.session.remove()
        _db.drop_all()


def _user(name):
    return User.query.filter_by(username=name).one()


def _client(app, name="ines"):
    g.pop("_login_user", None)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"], sess["_fresh"] = str(_user(name).id), True
    return client


def _post(app, path, **body):
    res = _client(app).post(f"/api/prompts/{KEY}{path}", json=body)
    assert res.status_code == 200, res.get_json()
    return res.get_json()["prompt"]["id"]


def _save(app, content):
    res = _client(app).put(f"/api/prompts/{KEY}", json={"content": content})
    assert res.status_code == 200, res.get_json()
    return res.get_json()["prompt"]["id"]


def _session(level="private"):
    """A new Text session, as the app makes it: its instructions and the
    first entry under them."""
    from backend.utils.session_helpers import create_agentic_root
    ines = _user("ines")
    root = create_agentic_root(ines.id, KEY, level, "chat")
    root.privacy_level = level
    entry = Node(user_id=ines.id, human_owner_id=ines.id, node_type="user",
                 parent_id=root.id, privacy_level=level, ai_usage="chat")
    entry.set_content("Nets again tomorrow.")
    _db.session.add(entry)
    _db.session.commit()
    return root.id, entry.id


def _by_loore(app, root_id, entry_id, name="ines"):
    """What the thread's page and the entry's own page are told."""
    client = _client(app, name)
    [above] = client.get(f"/api/nodes/{entry_id}").get_json()["ancestors"]
    own = client.get(f"/api/nodes/{root_id}").get_json()
    assert above["id"] == own["id"] == root_id
    assert above["instructions_by_loore"] == own["instructions_by_loore"]
    return own["instructions_by_loore"]


def test_the_default_is_loores(app):
    assert _by_loore(app, *_session()) is True


def test_a_version_the_person_saved_is_theirs(app):
    _save(app, MINE)
    root, entry = _session()
    # Linked, as the default is.
    assert _client(app).get(f"/api/nodes/{root}").get_json()["user_prompt_id"]
    assert _by_loore(app, root, entry) is False


def test_a_restored_version_is_judged_by_its_text(app, monkeypatch):
    first, entry = _session()
    default_id = _client(app).get(
        f"/api/nodes/{first}").get_json()["user_prompt_id"]
    mine_id = _save(app, MINE)
    _post(app, f"/revert/{default_id}")
    assert _by_loore(app, *_session()) is True
    _post(app, f"/revert/{mine_id}")
    assert _by_loore(app, *_session()) is False
    _post(app, "/revert-to-default")
    assert _by_loore(app, *_session()) is True

    # An earlier default, restored after Loore's text has moved on.
    _post(app, f"/revert/{default_id}")
    old = _session()
    monkeypatch.setattr("backend.utils.prompts.load_default_prompt",
                        lambda key: "A new default.")
    assert _by_loore(app, *old) is True
    assert _by_loore(app, first, entry) is True


def test_the_default_saved_unchanged_is_loores(app):
    _save(app, load_default_prompt(KEY) + "\n")
    assert UserPrompt.query.order_by(
        UserPrompt.id.desc()).first().generated_by == "user"
    assert _by_loore(app, *_session()) is True


def test_a_text_changed_for_one_thread_is_the_persons(app):
    root, entry = _session()
    res = _client(app).put(f"/api/nodes/{root}", json={
        "content": MINE, "detach_prompt": True})
    assert res.status_code == 200, res.get_json()
    page = _client(app).get(f"/api/nodes/{root}").get_json()
    assert page["is_system_prompt"] and page["user_prompt_id"] is None
    assert _by_loore(app, root, entry) is False


def test_others_are_told_of_a_public_one_and_never_see_a_private_one(app):
    _save(app, MINE)
    assert _by_loore(app, *_session("public"), name="bo") is False
    root, entry = _session("public")
    node = _db.session.get(Node, root)
    node.set_privacy_level("private")
    _db.session.commit()
    client = _client(app, "bo")
    assert client.get(f"/api/nodes/{root}").status_code in (403, 404)
    above = client.get(f"/api/nodes/{entry}").get_json()["ancestors"]
    assert not any("instructions_by_loore" in a or a.get("content")
                   for a in above)


def test_an_ordinary_entry_says_nothing(app):
    _root, entry = _session()
    page = _client(app).get(f"/api/nodes/{entry}").get_json()
    assert "instructions_by_loore" not in page
