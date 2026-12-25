"""The settings chosen for a draft come back with it (A.245).

POST /drafts/ stores the privacy level and the AI usage a person chose by
hand in the writing form, GET /drafts/ answers what the form takes over when
it is opened again: the choice, or null where nothing was chosen and the
form's own start stands. Where the entry, the thread or the account changed
since, and where the form shows no pickers, it answers the stricter of the
choice and that start; for a recording's draft only what is stricter than
the start (utils/draft_settings).
"""
import os
import sys
from datetime import datetime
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
from flask import Flask, g  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

import flask_login as _real_flask_login  # noqa: E402
from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Draft, Node, NodeTranscriptChunk, User,
)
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

    @app.before_request
    def forget_the_last_requests_user():
        # The fixture's app context outlives a request, and g with it.
        g.pop("_login_user", None)

    from backend.routes.nodes import nodes_bp
    from backend.routes.drafts import drafts_bp
    app.register_blueprint(nodes_bp, url_prefix="/nodes")
    app.register_blueprint(drafts_bp, url_prefix="/drafts")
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


def _user(name, **fields):
    user = User(username=name, twitter_id=f"{name}-twitter-id",
                **{"craft_mode": True, "default_privacy_level": "public",
                   "default_ai_usage": "chat", **fields})
    _db.session.add(user)
    _db.session.commit()
    return user


@pytest.fixture
def ines(app):
    return _user("ines")


def _client(app, user):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(user.id)
        session["_fresh"] = True
    return client


@pytest.fixture
def client(app, ines):
    return _client(app, ines)


def _entry(user, privacy="private", ai_usage="chat", **fields):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level=privacy, ai_usage=ai_usage, token_count=1,
                **fields)
    node.set_content("An entry.")
    _db.session.add(node)
    _db.session.commit()
    return node


def _save(client, content="A first line.", **fields):
    response = client.post("/drafts/", json={"content": content, **fields})
    assert response.status_code == 200, response.get_json()
    return Draft.query.get(response.get_json()["id"])


def _settings(body):
    return body["privacy_level"], body["ai_usage"]


def _opened(client, **place):
    """What the form gets when it is opened: (privacy level, AI usage)."""
    response = client.get("/drafts/", query_string=place)
    assert response.status_code == 200, response.get_json()
    return _settings(response.get_json())


def _change(client, entry, **fields):
    response = client.put(f"/nodes/{entry.id}",
                          json={"content": entry.get_content(), **fields})
    assert response.status_code == 200, response.get_json()


# --- Kept with the draft ---------------------------------------------------

def test_what_was_chosen_comes_back_and_the_rest_is_null(client):
    draft = _save(client)
    assert _opened(client) == (None, None)

    assert _save(client, privacy_level="private").id == draft.id
    assert _opened(client) == ("private", None)
    _save(client, ai_usage="none")
    assert _opened(client) == ("private", "none")


def test_a_choice_more_open_than_the_defaults_comes_back(app):
    user = _user("ana", default_privacy_level="private")
    client = _client(app, user)
    _save(client, privacy_level="public", ai_usage="train")
    assert _opened(client) == ("public", "train")


def test_a_save_without_the_fields_leaves_them_as_they_are(client):
    _save(client, privacy_level="private", ai_usage="none")
    _save(client, "A second line.")
    got = client.get("/drafts/").get_json()
    assert got["content"] == "A second line."
    assert _settings(got) == ("private", "none")


@pytest.mark.parametrize("place", ["new", "parent_id", "node_id"])
def test_another_text_does_not_take_over_a_more_open_choice(app, place):
    # Saved by a form that shows Private and Chat and never read that draft.
    user = _user("ana", default_privacy_level="private")
    client = _client(app, user)
    at = {} if place == "new" else {place: _entry(user).id}
    first = _save(client, "One text.", privacy_level="public",
                  ai_usage="train", **at)
    assert _save(client, "Another text.", **at).id == first.id
    assert _opened(client, **at) == (None, None)


def test_another_text_keeps_a_stricter_choice(client):
    _save(client, "One text.", privacy_level="private", ai_usage="train")
    _save(client, "Another text.")
    assert _opened(client) == ("private", None)


def test_null_clears_one_choice(client):
    _save(client, privacy_level="private", ai_usage="none")
    _save(client, privacy_level=None)
    assert _opened(client) == (None, "none")


@pytest.mark.parametrize("field", ["privacy_level", "ai_usage"])
@pytest.mark.parametrize("value", ["friends", "", 1, True, ["none"], {}])
def test_an_invalid_value_is_refused_and_nothing_is_saved(
        client, field, value):
    _save(client, privacy_level="private", ai_usage="none")
    refused = client.post("/drafts/", json={"content": "Changed.",
                                            field: value})
    assert refused.status_code == 400
    assert refused.get_json()["error"].startswith(f"Invalid {field}")
    got = client.get("/drafts/").get_json()
    assert got["content"] == "A first line."
    assert _settings(got) == ("private", "none")


def test_each_person_has_their_own(app, ines, client):
    # Two people write under the same public entry.
    entry = _entry(ines, privacy="public")
    ben = _client(app, _user("ben"))
    _save(client, parent_id=entry.id, privacy_level="private",
          ai_usage="none")
    assert ben.get(f"/drafts/?parent_id={entry.id}").status_code == 404

    _save(ben, "Ben's words.", parent_id=entry.id, ai_usage="train")
    assert _opened(ben, parent_id=entry.id) == (None, "train")
    assert _opened(client, parent_id=entry.id) == ("private", "none")


def test_discarded_or_sent_the_choice_goes_with_the_draft(client):
    _save(client, privacy_level="private", ai_usage="none")
    assert client.delete("/drafts/").status_code == 200
    _save(client, "A new text.")
    assert _opened(client) == (None, None)


# --- A recording's draft ---------------------------------------------------

def _recording(user, privacy, ai_usage, status="completed", parent=None):
    draft = Draft(user_id=user.id, session_id=f"rec-{privacy}-{ai_usage}",
                  streaming_status=status, privacy_level=privacy,
                  ai_usage=ai_usage, parent_id=parent and parent.id)
    draft.set_content("Said aloud.")
    _db.session.add(draft)
    _db.session.commit()
    return draft


@pytest.mark.parametrize("started_with, answered", [
    (("public", "chat"), (None, None)),      # as the form starts now
    (("private", "chat"), ("private", None)),
    (("public", "train"), (None, None)),     # more open than it starts now
])
def test_a_recording_answers_only_what_is_stricter(
        client, ines, started_with, answered):
    # Its row holds what it was started with, chosen by hand or not.
    _recording(ines, *started_with)
    assert _opened(client) == answered


@pytest.mark.parametrize("on, begun_at, changed_to, answered", [
    (True, "circles", None, "circles"),
    (True, "private", "circles", "circles"),   # chosen while it ran
    (True, "private", None, None),
    (True, "public", None, None),
    (False, "circles", None, None),            # Circles is off
])
def test_a_recording_for_circles_says_so(
        app, client, ines, dictate, on, begun_at, changed_to, answered):
    # The device keeps the people for the place, and they may be those of
    # another draft: it can't tell by them.
    app.config["CIRCLES_V1"] = on
    ines.default_privacy_level = "private"
    entry = _entry(ines)
    for place in ({}, {"parent_id": entry.id}):
        session = dictate(privacy_level=begun_at, **place)
        if changed_to:
            client.post(f"{session}/settings",
                        json={"privacy_level": changed_to})
        _text_is_in()
        assert _opened(client, **place) == (answered, None)
        _db.session.delete(Draft.query.one())
        _db.session.commit()


def test_a_recording_for_circles_follows_what_became_stricter(
        app, client, ines, dictate):
    app.config["CIRCLES_V1"] = True
    ines.default_privacy_level = "private"
    entry = _entry(ines)
    dictate(privacy_level="circles", parent_id=entry.id)
    _text_is_in()
    _change(client, entry, ai_usage="none")
    assert _opened(client, parent_id=entry.id)[0] is None
    # And a form that shows no pickers starts as always.
    _db.session.delete(Draft.query.one())
    dictate(privacy_level="circles")
    _text_is_in()
    ines.craft_mode = False
    _db.session.commit()
    assert _opened(client) == (None, None)


@pytest.mark.parametrize("what", [
    None, "the entry changed", "the entry is gone", "craft mode is off",
    "circles are off", "a shared thread", "public by default"])
def test_what_a_recording_for_circles_has_is_what_its_form_may_have(
        app, client, ines, dictate, what):
    # A form takes Circles from `recorded` with the people kept on the device.
    app.config["CIRCLES_V1"] = True
    ines.default_privacy_level = "private"
    entry = _entry(ines, privacy="circles" if what == "a shared thread"
                   else "private")
    place = {} if what in ("craft mode is off", "public by default") else {
        "parent_id": entry.id}
    session = dictate(privacy_level="circles", **place)
    _text_is_in()

    def named():
        got = client.get("/drafts/", query_string=place).get_json()
        return (got["privacy_level"], got["recorded"]["privacy_level"],
                client.get(f"{session}/status").get_json()[
                    "recorded"]["privacy_level"])

    if what != "a shared thread":
        assert named() == ("circles", "circles", "circles")
    # Something is different by the time the text is in.
    if what == "the entry changed":
        _change(client, entry, ai_usage="none")
    elif what == "the entry is gone":
        entry.deleted_at = datetime.utcnow()
    elif what == "craft mode is off":
        ines.craft_mode = False
    elif what == "circles are off":
        app.config["CIRCLES_V1"] = False
    elif what == "public by default":
        ines.default_privacy_level = "public"
    _db.session.commit()
    assert named() == {
        None: ("circles", "circles", "circles"),
        "a shared thread": (None, "circles", "circles"),
        "public by default": ("circles", "circles", "circles"),
    }.get(what, (None, "private", "private"))


def test_a_recording_left_behind_answers_the_same(client, ines):
    draft = _recording(ines, "private", "chat", status="recording")
    _db.session.add(NodeTranscriptChunk(
        session_id=draft.session_id, chunk_index=0, status="stored"))
    _db.session.commit()
    got = client.get("/drafts/").get_json()
    assert got["has_stored_chunks"] is True
    assert _settings(got) == ("private", None)


def test_a_choice_after_a_dictation_is_kept_with_its_text(client, ines):
    draft = _recording(ines, "public", "chat")
    assert _save(client, "Said aloud. And typed.", ai_usage="none").id == draft.id
    assert _opened(client) == (None, "none")


def test_null_clears_none_of_a_recordings_settings(client, ines):
    # The form's start can become more open than what the words were spoken
    # under.
    draft = _recording(ines, "private", "none")
    assert _save(client, "Said aloud. And typed.", privacy_level=None,
                 ai_usage=None).id == draft.id
    assert _opened(client) == ("private", "none")


def test_a_recording_in_progress_keeps_its_own_settings(client, ines):
    draft = _recording(ines, "public", "chat", status="recording")
    draft.streaming_heartbeat_at = datetime.utcnow()
    _db.session.commit()
    typed = _save(client, "Typed beside it.", privacy_level="private",
                  ai_usage="none")
    assert typed.id != draft.id
    _db.session.refresh(draft)
    assert (draft.privacy_level, draft.ai_usage) == ("public", "chat")


def test_a_recordings_row_keeps_what_an_older_app_leaves_out(app):
    # Such an app saves the recording as an entry with the row's settings.
    user = _user("ana", default_privacy_level="private")
    draft = _recording(user, "public", "train")
    _save(_client(app, user), "Said aloud. And typed.")
    _db.session.refresh(draft)
    assert (draft.privacy_level, draft.ai_usage) == ("public", "train")


# --- A choice made before a dictation's text is in ---------------------------

@pytest.fixture
def dictate(client, tmp_path, monkeypatch):
    """Starts a dictation as the form does and gives its session's address."""
    import backend.routes.drafts as drafts
    monkeypatch.setattr(drafts, "AUDIO_STORAGE_ROOT", tmp_path)

    def start(**body):
        got = client.post("/drafts/streaming/init", json={
            "privacy_level": "public", "ai_usage": "chat", **body})
        assert got.status_code == 201, got.get_json()
        return f"/drafts/streaming/{got.get_json()['session_id']}"
    return start


def _text_is_in(status="completed"):
    draft = Draft.query.filter(Draft.session_id.isnot(None)).one()
    draft.set_content("Said aloud.")
    draft.streaming_status = status
    draft.streaming_heartbeat_at = None
    _db.session.commit()
    return draft


@pytest.mark.parametrize("before", ["recording", "finalizing", "completed"])
def test_a_choice_made_before_the_text_is_in_is_kept(
        client, dictate, before):
    session = dictate()
    draft = Draft.query.one()
    draft.streaming_status = before
    _db.session.commit()
    got = client.post(f"{session}/settings",
                      json={"privacy_level": "private"})
    assert (got.status_code, got.get_json()) == (
        200, {"privacy_level": "private", "ai_usage": "chat"})
    # Each choice at once, the ones before it with it or not.
    client.post(f"{session}/settings", json={"ai_usage": "none"})
    assert Draft.query.one().streaming_status == before

    _text_is_in()
    assert _opened(client) == ("private", "none")


def test_such_a_choice_answers_only_what_is_stricter(client, ines, dictate):
    ines.default_privacy_level = "private"
    session = dictate(privacy_level="private")
    client.post(f"{session}/settings",
                json={"privacy_level": "public", "ai_usage": "train"})
    draft = _text_is_in()
    assert (draft.privacy_level, draft.ai_usage) == ("public", "train")
    assert _opened(client) == (None, None)


def test_the_ai_usage_a_recording_was_started_with_stays_known(
        client, dictate):
    # Its audio goes by it (utils/recording_ai_usage), however often another
    # one is chosen for the text.
    session = dictate(ai_usage="chat")
    assert Draft.query.one().started_ai_usage is None
    for chosen in ("chat", "train", "none"):
        client.post(f"{session}/settings", json={"ai_usage": chosen})
        draft = Draft.query.one()
        assert (draft.ai_usage, draft.started_ai_usage) == (chosen, "chat")


def test_null_leaves_a_recordings_setting_as_it_is(client, dictate):
    session = dictate()
    got = client.post(f"{session}/settings",
                      json={"privacy_level": None, "ai_usage": None})
    assert got.get_json() == {"privacy_level": "public", "ai_usage": "chat"}


@pytest.mark.parametrize("body", [
    {"privacy_level": "friends"}, {"ai_usage": ["none"]}, ["none"], "none",
])
def test_an_invalid_choice_for_a_recording_is_refused(client, dictate, body):
    session = dictate()
    assert client.post(f"{session}/settings", json=body).status_code == 400
    draft = Draft.query.one()
    assert (draft.privacy_level, draft.ai_usage) == ("public", "chat")


def test_a_recording_that_is_not_there_or_not_theirs(app, client, dictate):
    session = dictate()
    ben = _client(app, _user("ben"))
    body = {"ai_usage": "none"}
    assert ben.post(f"{session}/settings", json=body).status_code == 404
    assert Draft.query.one().ai_usage == "chat"
    _db.session.delete(Draft.query.one())
    _db.session.commit()
    assert client.post(f"{session}/settings", json=body).status_code == 404


# --- An edit ----------------------------------------------------------------

def test_an_edits_choice_comes_back_while_the_entry_is_unchanged(client, ines):
    entry = _entry(ines)
    _save(client, node_id=entry.id, privacy_level="public", ai_usage="train")
    assert _opened(client, node_id=entry.id) == ("public", "train")


def test_an_entry_made_stricter_elsewhere_stands(client, ines):
    entry = _entry(ines, privacy="public")
    _save(client, node_id=entry.id, base_content="An entry.",
          privacy_level="public", ai_usage="train")
    _change(client, entry, privacy_level="private", ai_usage="none")
    assert _opened(client, node_id=entry.id) == ("private", "none")

    # Also when the form that is still open elsewhere saves again after it.
    _save(client, "Typed on.", node_id=entry.id, base_content="An entry.",
          privacy_level="public", ai_usage="train")
    got = client.get(f"/drafts/?node_id={entry.id}").get_json()
    assert got["content"] == "Typed on."
    assert _settings(got) == ("private", "none")


def test_a_stricter_choice_outlives_a_change_of_the_entry(client, ines):
    entry = _entry(ines, privacy="public", ai_usage="train")
    _save(client, node_id=entry.id, base_content="An entry.",
          privacy_level="private", ai_usage="chat")
    _change(client, entry, ai_usage="chat")
    assert _opened(client, node_id=entry.id) == ("private", "chat")


def test_an_older_edit_brings_its_own_settings(client, ines):
    entry = _entry(ines)
    _save(client, "My older edit.", node_id=entry.id,
          base_content="An entry.", privacy_level="public", ai_usage="none")
    _change(client, entry, content="An entry, changed.")

    # Offered, not loaded: the settings belong to the offered text.
    got = client.get(f"/drafts/?node_id={entry.id}").get_json()
    assert got["older_than_entry"] is True
    assert _settings(got) == ("private", "none")

    # Typed on the newer text meanwhile: each edit has its own.
    _save(client, "Typed since.", node_id=entry.id,
          base_content="An entry, changed.", ai_usage="train")
    got = client.get(f"/drafts/?node_id={entry.id}").get_json()
    assert (got["content"], *_settings(got)) == ("Typed since.", None, "train")
    older = got["older_draft"]
    assert (older["content"], *_settings(older)) == (
        "My older edit.", "private", "none")


def test_an_entry_that_may_not_be_trained_on_stays_at_chat(client, ines):
    entry = _entry(ines, ai_usage="none", provenance="prefill_x")
    _save(client, node_id=entry.id, ai_usage="train")
    assert _opened(client, node_id=entry.id) == (None, "chat")


# --- A reply ----------------------------------------------------------------

def test_a_replys_choice_comes_back_while_the_thread_is_unchanged(
        client, ines):
    parent = _entry(ines)
    _save(client, parent_id=parent.id, privacy_level="public",
          ai_usage="train")
    assert _opened(client, parent_id=parent.id) == ("public", "train")


def test_a_thread_made_stricter_since_stands(client, ines):
    parent = _entry(ines, privacy="public")
    _save(client, parent_id=parent.id, privacy_level="public",
          ai_usage="train")
    _change(client, parent, privacy_level="private", ai_usage="none")
    assert _opened(client, parent_id=parent.id) == ("private", "none")


def test_a_stricter_reply_stays_stricter_whatever_the_thread_does(
        client, ines):
    parent = _entry(ines)
    _save(client, parent_id=parent.id, privacy_level="private",
          ai_usage="none")
    _change(client, parent, privacy_level="public", ai_usage="train")
    assert _opened(client, parent_id=parent.id) == ("private", "none")


@pytest.mark.parametrize("gone", ["deleted", "no longer shared"])
def test_without_the_entry_replied_to_the_accounts_defaults_stand(
        app, ines, gone):
    author = _user("otto")
    parent = _entry(author, privacy="public")
    user = _user("ana", default_privacy_level="private")
    client = _client(app, user)
    _save(client, parent_id=parent.id, privacy_level="public",
          ai_usage="train")
    assert _opened(client, parent_id=parent.id) == ("public", "train")
    # Without an ORM change of updated_at: the entry being gone is enough.
    values = ({"deleted_at": datetime.utcnow()} if gone == "deleted"
              else {"privacy_level": "private"})
    _db.session.execute(
        Node.__table__.update().where(Node.__table__.c.id == parent.id)
        .values(updated_at=parent.updated_at, **values))
    _db.session.commit()
    assert _opened(client, parent_id=parent.id) == ("private", "chat")


def test_a_recorded_reply_in_a_glean_thread_follows_the_thread(client, ines):
    # A read is Chat because it quotes other people; the reply form under
    # it starts with the setting of the thread above.
    from backend.utils.ca_feed import READ_PROMPT_KEYS
    root = _entry(ines, ai_usage="train")
    prompt = _entry(ines, ai_usage="chat", parent_id=root.id,
                    prompt_key=sorted(READ_PROMPT_KEYS)[0])
    _recording(ines, "private", "train", parent=prompt)
    form = client.get(f"/nodes/{prompt.id}").get_json()
    assert form["reply_ai_usage"] == "train"
    assert _opened(client, parent_id=prompt.id) == (None, None)

    _recording(ines, "private", "chat", parent=prompt)
    assert _opened(client, parent_id=prompt.id) == (None, "chat")


# --- A draft that outlives its place ----------------------------------------

@pytest.mark.parametrize("place", ["node_id", "parent_id"])
@pytest.mark.parametrize("chosen, kept", [
    (("public", "train"), (None, None)),
    (("private", "chat"), ("private", "chat")),
    ((None, "none"), ("private", "none")),      # the entry is Private
])
def test_what_was_chosen_for_a_place_that_is_gone(
        client, ines, place, chosen, kept):
    # The entry is deleted for good: its draft goes on as a new entry's.
    from backend.tasks.node_cleanup import _full_purge
    entry = _entry(ines)
    _save(client, privacy_level=chosen[0], ai_usage=chosen[1],
          **{place: entry.id})
    _full_purge(entry)
    _db.session.commit()
    _db.session.expire_all()
    got = client.get("/drafts/").get_json()
    assert got["content"] == "A first line."
    assert _settings(got) == kept


@pytest.mark.parametrize("place", ["node_id", "parent_id"])
@pytest.mark.parametrize("was, kept", [
    (("private", "none"), ("private", "none")),
    (("circles", "chat"), ("private", None)),   # no new entry is Circles
    (("public", "train"), (None, None)),
])
def test_a_place_that_is_gone_leaves_its_stricter_settings(
        client, ines, place, was, kept):
    # Nothing was chosen: the form had the entry's own, or the thread's.
    from backend.tasks.node_cleanup import _full_purge
    entry = _entry(ines, *was)
    _save(client, **{place: entry.id})
    _full_purge(entry)
    _db.session.commit()
    _db.session.expire_all()
    assert _opened(client) == kept


def test_a_recording_keeps_its_settings_when_its_thread_is_gone(client, ines):
    # Its audio may still be waiting to be transcribed, which an AI usage
    # that is not there would forbid. The form gets only what is stricter.
    from backend.tasks.node_cleanup import _full_purge
    parent = _entry(ines)
    draft_id = _recording(ines, "public", "train", parent=parent).id
    _full_purge(parent)
    _db.session.commit()
    _db.session.expire_all()
    draft = Draft.query.get(draft_id)
    assert (draft.parent_id, draft.privacy_level, draft.ai_usage) == (
        None, "public", "train")
    ines.default_privacy_level = "private"
    _db.session.commit()
    assert _opened(client) == (None, None)


# --- The account ------------------------------------------------------------

def test_an_account_without_ai_stands(client, ines):
    _save(client, privacy_level="private", ai_usage="train")
    ines.default_ai_usage = "none"
    _db.session.commit()
    assert _opened(client) == ("private", "none")
    # The account allows AI again: the choice is still there.
    ines.default_ai_usage = "chat"
    _db.session.commit()
    assert _opened(client) == ("private", "train")


def test_a_none_chosen_is_answered_also_at_an_account_without_ai(
        client, ines):
    # null would leave a form that stays open following the account: it
    # would move to Chat once the account allows AI again.
    _save(client, ai_usage="none")
    ines.default_ai_usage = "none"
    _db.session.commit()
    assert _opened(client) == (None, "none")
    ines.default_ai_usage = "chat"
    _db.session.commit()
    assert _opened(client) == (None, "none")


def test_a_chat_chosen_is_answered_also_when_it_is_the_default(client, ines):
    # As above, one step higher: null would let the form move to Train.
    _save(client, privacy_level="public", ai_usage="chat")
    ines.craft_mode = False
    _db.session.commit()
    assert _opened(client) == ("public", "chat")
    ines.default_ai_usage = "train"
    _db.session.commit()
    assert _opened(client) == ("public", "chat")


def test_without_ai_a_reply_starts_as_its_thread(client, ines):
    parent = _entry(ines, ai_usage="chat")
    _save(client, parent_id=parent.id, ai_usage="none")
    ines.default_ai_usage = "none"
    _db.session.commit()
    assert _opened(client, parent_id=parent.id) == (None, "none")
    _save(client, parent_id=parent.id, ai_usage="train")
    assert _opened(client, parent_id=parent.id) == (None, "chat")


def test_a_changed_default_moves_only_what_was_not_chosen(client, ines):
    _save(client, privacy_level="public")
    ines.default_privacy_level = "private"
    ines.default_ai_usage = "train"
    _db.session.commit()
    assert _opened(client) == ("public", None)


def test_a_form_without_pickers_takes_the_stricter_one(client, ines):
    entry = _entry(ines)
    _save(client, privacy_level="private", ai_usage="train")
    _save(client, parent_id=entry.id, privacy_level="public",
          ai_usage="none")
    _save(client, node_id=entry.id, privacy_level="public",
          ai_usage="train")
    ines.craft_mode = False
    _db.session.commit()
    assert _opened(client) == ("private", "chat")
    assert _opened(client, parent_id=entry.id) == ("private", "none")
    # An edit has its pickers in every mode.
    assert _opened(client, node_id=entry.id) == ("public", "train")
