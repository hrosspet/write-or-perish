"""Which draft a writing form's request means (#1014, #1024, A.246).

A form names itself (``form_key``), counts its changes (``revision``) and
says which stored text it shows (``continues`` with a save, ``shown`` with a
deletion). So the answer to an earlier Send never deletes a text that was
changed since, and a save never overwrites a text its form has not shown
(utils/draft_forms, docs/DRAFTS.md). A request without the fields goes on as
before.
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


from backend.tests.test_draft_settings import dictate  # noqa: E402,F401
from backend.tests.test_spend_cap_recording import (  # noqa: E402,F401
    _recording as _stored_recording, st,
)
from backend.utils import draft_forms  # noqa: E402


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


def _entry(user, text="An entry.", **fields):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat", token_count=1,
                **fields)
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


class Form:
    """A writing form as the clients keep it."""

    def __init__(self, client, key, **place):
        self.client, self.key, self.place = client, key, place
        self.revision, self.version = 0, None

    def open(self):
        """What the form gets when it is opened, or None. It shows the draft
        and goes on with it."""
        got = self.client.get("/drafts/", query_string={
            **self.place, "form_key": self.key})
        if got.status_code == 404:
            return None
        assert got.status_code == 200, got.get_json()
        self.version = got.get_json()["version"]
        return got.get_json()

    def save(self, text, answered=True, **more):
        """An autosave of a new text; the draft's id."""
        self.revision += 1
        got = self.client.post("/drafts/", json={
            "content": text, **self.place, "form_key": self.key,
            "revision": self.revision, "continues": self.version, **more})
        assert got.status_code == 200, got.get_json()
        if answered:
            self.version = got.get_json()["version"]
        return got.get_json()["id"]

    def press(self):
        """What the form knows when Send, or "Discard draft", is pressed."""
        return {"revision": self.revision,
                "shown": [self.version] if self.version else []}

    def delete(self, pressed=None, **more):
        """The deletion that follows; whether there was a draft."""
        got = self.client.delete("/drafts/", query_string={
            **self.place, "form_key": self.key,
            **(pressed or self.press()), **more})
        assert got.status_code in (200, 404), got.get_json()
        return got.status_code == 200


@pytest.fixture(params=["new", "reply", "edit"])
def form(request, client, ines):
    """Makes the forms of one place."""
    place = {} if request.param == "new" else {
        "parent_id" if request.param == "reply" else "node_id":
        _entry(ines).id}
    if request.param == "edit":
        place["base_content"] = "An entry."

    def make(key):
        made = Form(client, key, **place)
        made.kind = request.param
        return made
    return make


def _texts():
    _db.session.expire_all()
    return sorted(draft.get_content() for draft in Draft.query)


# ── A deletion that belongs to an older text (#1014) ─────────────────────

def test_what_was_changed_in_a_form_opened_again_stays(form):
    first, again = form("first"), form("again")
    first.save("Sent.")
    assert again.open()["content"] == "Sent."
    again.save("Sent. And more.")
    first.delete()                              # Send's answer arrives
    assert _texts() == ["Sent. And more."]
    assert form("later").open()["content"] == "Sent. And more."


def test_what_was_typed_in_the_same_form_after_send_stays(form):
    it = form("first")
    it.save("Sent.")
    pressed = it.press()
    it.save("Sent. And more.")
    assert not it.delete(pressed)
    # Nor when the press didn't know the last save yet, or named it.
    assert not it.delete({**pressed, "shown": it.press()["shown"]})
    assert _texts() == ["Sent. And more."]
    assert it.delete()
    assert _texts() == []


def test_the_last_letters_were_not_saved_when_send_was_pressed(form):
    it = form("first")
    it.save("Sen")
    it.save("Sent.", answered=False)            # its answer is still out
    assert it.delete()
    assert _texts() == []


def test_a_form_opened_again_and_not_changed_leaves_no_draft(form):
    first, again = form("first"), form("again")
    first.save("Sent.")
    again.open()
    assert first.delete()
    assert again.open() is None


def test_a_change_that_was_undone_is_no_change(form):
    first, again = form("first"), form("again")
    first.save("Sent.")
    again.open()
    again.save("Sent. And")
    again.save("Sent.")
    assert first.delete()
    assert again.open() is None


def test_a_setting_chosen_in_the_form_opened_again_stays(form):
    first, again = form("first"), form("again")
    first.save("Sent.")
    again.open()
    again.save("Sent.", ai_usage="none")
    assert not first.delete()
    got = form("later").open()
    assert (got["content"], got["ai_usage"]) == ("Sent.", "none")


def test_a_draft_sent_as_it_was_opened_is_deleted(form):
    form("yesterday").save("Yesterday's.")
    today = form("today")
    today.open()
    assert today.delete()
    assert _texts() == []


def test_a_draft_that_was_written_on_meanwhile_stays(form):
    other, it = form("other"), form("it")
    other.save("Seen.")
    it.open()
    other.save("Seen, and written on.")
    assert not it.delete()
    assert _texts() == ["Seen, and written on."]


def test_a_draft_that_lay_under_the_one_shown_stays(form):
    form("a").save("Under it.")
    form("b").save("On top.")
    it = form("it")
    assert it.open()["content"] == "On top."
    assert it.delete()                          # Send, or "Discard draft"
    assert form("later").open()["content"] == "Under it."


def test_only_the_older_draft_is_discarded(form):
    form("a").save("Under it.")
    form("b").save("On top.")
    it = form("it")
    older = it.open()["older_draft"]
    it.save("On top. Longer.")
    assert it.delete({"shown": older["version"]})
    assert _texts() == ["On top. Longer."]


@pytest.fixture
def lake(client):
    """A form that goes on with another one's draft, and a last save of that
    one which it didn't see."""
    first, again = Form(client, "first"), Form(client, "again")
    first.save("The lake")
    again.open()
    first.save("The lake was")
    again.save("The lake was frozen.")
    assert "older_draft" not in Form(client, "later").open()
    return again


def test_the_beginning_of_what_was_sent_goes_with_it(client, ines, lake):
    entry = _entry(ines, "The lake was frozen.")
    assert lake.delete(entry_id=entry.id)
    assert _texts() == []


@pytest.mark.parametrize("entry", [
    "none", "another text", "shorter", "somebody else's", "deleted", "gone"])
def test_a_text_that_is_in_no_entry_stays(client, ines, lake, entry):
    text = {"another text": "The sea.", "shorter": "The lake"}.get(
        entry, "The lake was frozen.")
    owner = _user("petra") if entry == "somebody else's" else ines
    node = _entry(owner, text)
    if entry == "deleted":
        node.deleted_at = datetime.utcnow()
        _db.session.commit()
    assert lake.delete(**{} if entry == "none" else {
        "entry_id": 999 if entry == "gone" else node.id})
    assert _texts() == ["The lake was"]


@pytest.mark.parametrize("copied", ["One. Two.", "One.", "One. Two. Three."])
def test_what_was_copied_from_the_older_draft(form, copied):
    # Both are there until each is discarded, whichever goes first.
    for first in ["the older one", "the copy"]:
        form("a " + first).save("One. Two.")
        form("b " + first).save("On top.")
        it = form("it " + first)
        older = {"shown": it.open()["older_draft"]["version"]}
        it.save(copied)
        assert _texts() == sorted(["One. Two.", copied])
        assert it.delete(older if first == "the older one" else None)
        assert _texts() == [
            copied if first == "the older one" else "One. Two."]
        assert it.delete(None if first == "the older one" else older)
        assert _texts() == []


def test_in_an_edit_a_shorter_text_is_another_edit(client, ines):
    place = {"node_id": _entry(ines, "One. Two.").id,
             "base_content": "One. Two."}
    shorter, it = Form(client, "a", **place), Form(client, "b", **place)
    shorter.save("One.")
    it.save("One. Two. Three.")
    later = Form(client, "later", **place).open()
    assert later["older_draft"]["content"] == "One."
    assert it.delete(entry_id=place["node_id"])
    assert _texts() == ["One."]


# ── A save that has not seen what is there ───────────────────────────────

def test_a_form_that_could_not_load_the_draft_overwrites_nothing(form):
    form("yesterday").save("Yesterday's long text.")
    today = form("today")                       # its GET failed
    today.save("Something else.")
    today.save("Something else, longer.")
    assert _texts() == ["Something else, longer.", "Yesterday's long text."]
    # Asked again, it gets the older draft, not its own.
    assert today.open()["content"] == "Yesterday's long text."
    # Opened later, the newest is loaded and the other one offered.
    later = form("later").open()
    assert later["content"] == "Something else, longer."
    assert later["older_draft"]["content"] == "Yesterday's long text."


def test_two_forms_on_one_draft_keep_a_draft_each(form):
    form("yesterday").save("Begun.")
    here, there = form("here"), form("there")
    here.open(), there.open()
    for n in range(3):
        here.save(f"Begun. Here {n}.")
        there.save(f"Begun. There {n}.")
    assert _texts() == ["Begun. Here 2.", "Begun. There 2."]


def test_a_form_goes_on_in_the_draft_it_shows(form):
    before = form("yesterday").save("Begun.")
    it = form("it")
    it.open()
    assert it.save("Begun. Longer.", answered=False) == before
    assert it.save("Begun. Longer still.") == before
    assert _texts() == ["Begun. Longer still."]


def test_a_draft_deleted_meanwhile_comes_back_with_the_new_text(form):
    other, it = form("other"), form("it")
    other.save("Seen.")
    it.open()
    other.delete()
    it.save("Seen. And changed.")
    assert _texts() == ["Seen. And changed."]


def test_an_earlier_state_that_arrives_late_overwrites_nothing(form):
    it = form("it")
    it.save("Later state.", revision=5)
    it.save("Earlier state.", revision=4)
    assert _texts() == ["Later state."]
    it.save("The same count again.", revision=5)
    assert _texts() == ["The same count again."]


def test_somebody_elses_draft_is_out_of_reach(app, client):
    theirs = Form(_client(app, _user("mara")), "same key")
    theirs.save("Mara's.")
    mine = Form(client, "same key")
    mine.version = theirs.version
    mine.save("Mine.")
    mine.version = theirs.version
    assert mine.delete()
    assert _texts() == ["Mara's."]


def test_a_text_kept_for_one_account_is_not_saved_in_another(client, ines):
    # Without a connection when it was written; by now somebody else is
    # signed in in that browser.
    it = Form(client, "it")
    got = client.post("/drafts/", json={
        "content": "Mine.", "form_key": "it", "revision": 1,
        "user_id": ines.id + 1})
    assert got.status_code == 403
    assert _texts() == []
    it.save("Mine.", user_id=ines.id)
    assert _texts() == ["Mine."]


def test_a_draft_of_another_place_is_out_of_reach(client, ines):
    there = Form(client, "k", parent_id=_entry(ines).id)
    there.save("A reply.")
    here = Form(client, "k")
    here.version = there.version
    here.save("A new entry.")
    here.version = there.version
    assert here.delete()
    assert _texts() == ["A reply."]


def test_two_at_once_lose_nothing(form, monkeypatch):
    # Between the look at the draft and its writing another form takes it.
    form("yesterday").save("Begun.")
    slow, quick = form("slow"), form("quick")
    slow.open(), quick.open()
    write = draft_forms.write

    def overtaken(*args, **kwargs):
        monkeypatch.setattr(draft_forms, "write", write)
        quick.save("Begun. Quick.")
        return write(*args, **kwargs)
    monkeypatch.setattr(draft_forms, "write", overtaken)
    slow.save("Begun. Slow.")
    assert _texts() == ["Begun. Quick.", "Begun. Slow."]


@pytest.mark.parametrize("first_in", ["the earlier", "the later"])
def test_two_first_saves_of_one_form_at_once_make_one_draft(
        form, monkeypatch, first_in):
    # The page is left while the form's first save is on its way: the last
    # letters go out beside it, and neither request sees the other's draft.
    form("yesterday").save("Another text.")
    earlier, later = form("it"), form("it")
    earlier.revision, later.revision = 0, 1
    slow, quick = (later, earlier) if first_in == "the earlier" else (
        earlier, later)
    texts = {earlier: "Today", later: "Today. More."}
    find = draft_forms._row_for

    def overtaken(rows, asking):
        monkeypatch.setattr(draft_forms, "_row_for", find)
        quick.save(texts[quick])
        return None
    monkeypatch.setattr(draft_forms, "_row_for", overtaken)
    slow.save(texts[slow])
    assert _texts() == ["Another text.", "Today. More."]


def test_a_deletion_overtaken_by_a_save_deletes_nothing(form, monkeypatch):
    first, again = form("first"), form("again")
    first.save("Sent.")
    again.open()
    remove = draft_forms.remove

    def overtaken(*args, **kwargs):
        again.save("Sent. And more.")
        return remove(*args, **kwargs)
    monkeypatch.setattr(draft_forms, "remove", overtaken)
    assert not first.delete()
    assert _texts() == ["Sent. And more."]


# ── What GET answers ─────────────────────────────────────────────────────

def test_the_older_draft_comes_with_its_settings_and_version(client):
    Form(client, "a").save("Older.", privacy_level="private", ai_usage="none")
    Form(client, "b").save("Newer.")
    got = Form(client, "c").open()
    assert (got["content"], got["privacy_level"], got["ai_usage"]) == (
        "Newer.", None, None)
    older = got["older_draft"]
    assert (older["content"], older["privacy_level"], older["ai_usage"]) == (
        "Older.", "private", "none")
    assert older["updated_at"].endswith("Z")
    assert older["version"] != got["version"]


@pytest.mark.parametrize("older", ["", "  ", "Newer.", "Newer"])
def test_nothing_is_offered_that_is_in_the_text_already(client, older):
    Form(client, "a").save(older)
    Form(client, "b").save("Newer.")
    assert "older_draft" not in Form(client, "c").open()


@pytest.mark.parametrize("older", ["  ", "Newer.", "An entry."])
def test_nor_in_an_edit_what_it_or_the_entry_says_too(client, ines, older):
    place = {"node_id": _entry(ines).id, "base_content": "An entry."}
    Form(client, "a", **place).save(older)
    Form(client, "b", **place).save("Newer.")
    assert "older_draft" not in Form(client, "c", **place).open()


def test_a_draft_without_text_hides_nothing(client, ines):
    Form(client, "a").save("Typed.")
    # Record and Stop without a word.
    _recording(ines, text="")
    got = Form(client, "c").open()
    assert got["content"] == "Typed."
    assert "older_draft" not in got


def _dictated(user, status="completed", heard="", **fields):
    """A dictation with its sound: one piece, and what was heard in it."""
    draft = _recording(user, status=status, **{"text": "", **fields})
    piece = NodeTranscriptChunk(
        session_id="s1", chunk_index=0, status="completed")
    piece.set_text(heard)
    _db.session.add(piece)
    _db.session.commit()
    return draft


@pytest.mark.parametrize("status", ["completed", "failed"])
@pytest.mark.parametrize("heard", ["", "Said aloud."])  # and taken out by hand
def test_a_dictation_that_ended_without_a_text_is_offered(
        client, ines, status, heard):
    _dictated(ines, status, heard)
    got = Form(client, "it").open()
    assert (got["session_id"], got["content"], got["has_stored_chunks"]) == (
        "s1", "", True)
    # As for one that was left behind: asked for its text, it gives its own.
    asked = client.post("/drafts/streaming/s1/transcribe-remaining")
    assert (asked.status_code, asked.get_json()["chunk_count"]) == (200, 0)
    said = client.get("/drafts/streaming/s1/status").get_json()
    assert (said["streaming_status"], said["content"]) == (status, heard)
    # An app that names no form gets what it got before.
    assert client.get("/drafts/").get_json()["has_stored_chunks"] is False


def test_beside_a_typed_text_it_is_offered_too(client, ines):
    Form(client, "a").save("Typed before.")
    _dictated(ines)
    got = Form(client, "b").open()
    assert (got["session_id"], got["older_draft"]["content"]) == (
        "s1", "Typed before.")
    assert "interrupted" not in got
    Form(client, "c").save("Typed after.")
    got = Form(client, "d").open()
    assert (got["content"], got["interrupted"]["session_id"]) == (
        "Typed after.", "s1")
    # Discarded there, it is gone, and the text stays.
    assert client.delete("/drafts/streaming/s1/discard").status_code == 200
    assert "interrupted" not in Form(client, "e").open()


def test_a_form_that_has_taken_it_can_discard_it(client, ines):
    _dictated(ines)
    it = Form(client, "it")
    it.open()
    it.version = None  # an offer is not shown
    assert it.delete(session_id="s1")
    assert Form(client, "later").open() is None


def test_a_voice_turn_without_a_text_is_not_a_forms(client, ines):
    _dictated(ines, label="Voice")
    assert Form(client, "it").open() is None


def test_a_recording_left_behind_comes_with_what_was_typed_before(
        client, ines):
    Form(client, "a").save("Typed before.")
    _recording(ines, text="", status="recording")
    _db.session.add(NodeTranscriptChunk(
        session_id="s1", chunk_index=0, status="stored"))
    _db.session.commit()
    got = Form(client, "c").open()
    assert (got["session_id"], got["has_stored_chunks"]) == ("s1", True)
    assert got["older_draft"]["content"] == "Typed before."


def test_without_the_fields_the_answer_is_as_before(client):
    Form(client, "a").save("Older.")
    Form(client, "b").save("Newer.")
    got = client.get("/drafts/").get_json()
    assert got["content"] == "Newer."
    assert not {"version", "older_draft"} & set(got)


def test_an_edit_on_the_entrys_present_text_is_offered_too(client, ines):
    entry = _entry(ines)
    place = {"node_id": entry.id, "base_content": "An entry."}
    Form(client, "a", **place).save("An entry, on the phone.")
    Form(client, "b", **place).save("An entry, on the web.")
    older = Form(client, "c", **place).open()["older_draft"]
    assert (older["content"], older["older_than_entry"]) == (
        "An entry, on the phone.", False)
    # And one from before the entry was changed, as such.
    entry.set_content("An entry, changed.")
    _db.session.commit()
    place["base_content"] = "An entry, changed."
    Form(client, "d", **place).save("An entry, changed again.")
    got = Form(client, "e", **place).open()
    assert got["content"] == "An entry, changed again."
    assert (got["older_draft"]["content"],
            got["older_draft"]["older_than_entry"]) == (
        "An entry, on the web.", True)


def test_an_edit_that_says_what_the_entry_says_hides_no_other(client, ines):
    # The answer to its Save was lost, or the change was taken back.
    entry = _entry(ines)
    place = {"node_id": entry.id, "base_content": "An entry."}
    older = Form(client, "older", **place)
    older.save("An entry, on the phone.")
    saved = Form(client, "saved", **place)
    saved.save("An entry.")
    assert Form(client, "it", **place).open()["content"] \
        == "An entry, on the phone."
    # Another setting is something to go on with.
    for name, chosen, own in [("privacy_level", "public", entry.privacy_level),
                              ("ai_usage", "none", entry.ai_usage)]:
        assert chosen != own
        saved.save("An entry.", **{name: chosen})
        got = Form(client, "it", **place).open()
        assert (got["content"], got[name]) == ("An entry.", chosen)
        saved.save("An entry.", **{name: own})
        assert Form(client, "it", **place).open()["content"] \
            == "An entry, on the phone."
    # Also one from before the entry was changed is offered.
    saved.save("An entry, changed.", ai_usage=None,
               base_content="An entry, changed.")
    entry.set_content("An entry, changed.")
    _db.session.commit()
    got = Form(client, "it", **place).open()
    assert (got["content"], got["older_than_entry"]) == (
        "An entry, on the phone.", True)
    assert older.delete()
    assert Form(client, "it", **place).open() is None


def test_an_edit_that_was_taken_back_is_not_offered_after_another_one(
        client, ines):
    entry = _entry(ines)
    place = {"node_id": entry.id, "base_content": "An entry."}
    back, it = Form(client, "back", **place), Form(client, "it", **place)
    back.save("An entry. Longer.")
    back.save("An entry.")
    it.save("An entry, changed.")
    entry.set_content("An entry, changed.")
    _db.session.commit()
    assert it.delete()
    assert Form(client, "later", node_id=entry.id).open() is None
    # Nor under another one.
    it = Form(client, "again", node_id=entry.id,
              base_content="An entry, changed.")
    it.save("An entry, changed again.")
    assert "older_draft" not in Form(client, "later", node_id=entry.id).open()
    # A setting chosen there is something to go on with.
    back.save("An entry.", ai_usage="none")
    it.delete()
    got = Form(client, "later", node_id=entry.id).open()
    assert (got["content"], got["ai_usage"]) == ("An entry.", "none")


def test_an_edit_that_goes_on_after_the_entry_was_changed_elsewhere(
        client, ines):
    # It is still written on the text before, however new its last save is.
    entry = _entry(ines)
    it = Form(client, "it", node_id=entry.id, base_content="An entry.")
    it.save("An entry. Longer.")
    entry.set_content("An entry, changed.")
    _db.session.commit()
    it.save("An entry. Longer still.")
    got = Form(client, "later", node_id=entry.id).open()
    assert (got["content"], got["older_than_entry"]) == (
        "An entry. Longer still.", True)


def test_an_edit_form_that_goes_on_after_its_first_text_was_saved(
        client, ines):
    # Save on a slow line, more typed meanwhile: what was sent is the
    # entry's text now, and the draft is written on that.
    entry = _entry(ines)
    it = Form(client, "it", node_id=entry.id)
    it.save("An entry. Longer.", base_content="An entry.")
    pressed = it.press()
    it.save("An entry. Longer. And more.", base_content="An entry.")
    entry.set_content("An entry. Longer.")
    _db.session.commit()
    it.delete(pressed)
    it.save("An entry. Longer. And more.", base_content="An entry. Longer.")
    got = Form(client, "later", node_id=entry.id).open()
    assert got["content"] == "An entry. Longer. And more."
    assert "older_than_entry" not in got


# ── The version ──────────────────────────────────────────────────────────

def test_the_version_is_the_text_and_what_was_chosen_for_it(client):
    it = Form(client, "it")

    def version(text, **settings):
        it.save(text, **settings)
        assert Form(client, "look").open()["version"] == it.version
        return it.version
    one = version("One.")
    assert version("One.") == one               # saved again, still that text
    two = version("Two.")
    assert two != one
    assert version("Two.", ai_usage="none") != two
    assert version("One.", ai_usage=None) == one
    assert "One" not in one and len(one) < 64


# ── A dictation ──────────────────────────────────────────────────────────

def _recording(user, text="Said aloud.", status="completed", **fields):
    draft = Draft(**{"user_id": user.id, "session_id": "s1",
                     "streaming_status": status, "privacy_level": "public",
                     "ai_usage": "chat", **fields})
    draft.set_content(text)
    _db.session.add(draft)
    _db.session.commit()
    return draft


@pytest.mark.parametrize("answered", [True, False])  # the save before it
def test_a_dictated_text_goes_into_its_recordings_draft(
        client, ines, answered):
    it = Form(client, "it")
    typed = it.save("Typed before.", answered)
    recording = _recording(ines)
    assert it.save("Typed before.\n\nSaid aloud.", session_id="s1") \
        == recording.id != typed
    # The typed one was an earlier state of this text.
    assert _texts() == ["Typed before.\n\nSaid aloud."]
    assert it.save("Typed before.\n\nSaid aloud. More.") == recording.id


def test_an_older_draft_goes_with_its_text_into_a_recordings_draft(
        form, ines):
    # Typed yesterday, taken up today, and dictated on.
    form("yesterday").save("Typed before.")
    it = form("it")
    it.open()
    place = {key: it.place.get(key) for key in ("node_id", "parent_id")}
    recording = _recording(ines, **place)
    assert it.save("Typed before.\n\nSaid aloud.", session_id="s1") \
        == recording.id
    assert _texts() == ["Typed before.\n\nSaid aloud."]


def test_unless_it_was_changed_meanwhile_or_is_a_recording_too(client, ines):
    yesterday = Form(client, "yesterday")
    yesterday.save("Typed before.")
    it = Form(client, "it")
    it.open()
    yesterday.save("Typed before. Changed.")
    _recording(ines)
    it.save("Typed before. Said aloud.", session_id="s1")
    assert _texts() == ["Typed before. Changed.", "Typed before. Said aloud."]
    # A recording's text, dictated on: its sound is only with its own draft.
    again = Form(client, "again")
    again.open()
    _recording(ines, "Said later.", session_id="s2")
    again.save("Typed before. Said aloud. Said later.", session_id="s2")
    assert _texts() == ["Typed before. Changed.", "Typed before. Said aloud.",
                        "Typed before. Said aloud. Said later."]


def test_a_late_save_with_a_recording_leaves_what_was_written_after_it(
        client, ines):
    _recording(ines)
    it = Form(client, "it")
    it.revision = 1
    it.save("Something else.")
    it.revision, it.version = 0, None
    it.save("Said aloud. And typed.", session_id="s1")
    assert _texts() == ["Said aloud. And typed.", "Something else."]


def test_a_text_typed_beside_a_recording_stays_apart(client, ines):
    recording = _recording(ines, status="recording")
    it = Form(client, "it")
    it.save("Typed meanwhile.", session_id="s1")
    assert _texts() == ["Said aloud.", "Typed meanwhile."]
    it.delete()
    assert _texts() == ["Said aloud."]
    # Its text came in after the page was left, and no form has shown it.
    recording.streaming_status = "completed"
    _db.session.commit()
    Form(client, "other").save("Something else.")
    assert _texts() == ["Said aloud.", "Something else."]


@pytest.mark.parametrize("text,status", [
    ("", "failed"),             # its sound has no text yet
    ("Said aloud.", "completed")])
def test_a_recording_never_goes_with_another_text(client, ines, text, status):
    _recording(ines, text, status)
    it = Form(client, "it")
    it.save("Said aloud. And typed on.")
    assert it.delete()
    assert _texts() == [text]


def test_a_dictated_text_discarded_before_its_first_save(client, ines):
    it = Form(client, "it")
    it.save("Typed before.")
    _recording(ines)
    it.revision += 1
    assert it.delete(session_id="s1")
    assert _texts() == []


@pytest.mark.parametrize("status,kept", [
    ("completed", "Said aloud. Changed."),      # by another form
    ("recording", "Said aloud.")])              # still to be turned into text
def test_a_discarded_text_leaves_a_recording_it_is_not_the_text_of(
        client, ines, status, kept):
    recording = _recording(ines, status=status)
    if status == "completed":
        Form(client, "other").save(kept, session_id="s1")
    it = Form(client, "it")
    it.save("Typed.")
    assert it.delete(session_id="s1")
    assert _texts() == [kept]
    assert recording.session_id == "s1"


def test_a_recordings_draft_another_form_goes_on_in(client, ines):
    _recording(ines)
    again = Form(client, "again")
    again.open()
    again.save("Said aloud. Changed.")
    Form(client, "first").save("Said aloud. And typed.", session_id="s1")
    assert _texts() == ["Said aloud. And typed.", "Said aloud. Changed."]


def _save_as_entry(client, form=None, text="Said aloud.", session="s1",
                   **more):
    if form is not None:
        more = {"form_key": form.key, **form.press(), **more}
        more.pop("shown")
    got = client.post(f"/drafts/streaming/{session}/save-as-node", json={
        "content": text, "privacy_level": "private", "ai_usage": "chat",
        **more})
    assert got.status_code == 201, got.get_json()
    return Node.query.get(got.get_json()["id"])


def test_a_recording_saved_as_an_entry_leaves_no_draft(client, ines):
    _recording(ines)
    it = Form(client, "it")
    it.save("Said aloud. And typed.", session_id="s1")
    entry = _save_as_entry(client, it, "Said aloud. And typed.")
    assert entry.get_content() == "Said aloud. And typed."
    assert _texts() == []


def test_a_recordings_text_rewritten_right_before_send_leaves_no_draft(
        client, ines):
    _recording(ines)
    it = Form(client, "it")
    it.save("Said aloud. And typed.", session_id="s1")
    it.revision += 1                            # not saved any more
    _save_as_entry(client, it, "Said it aloud.")
    assert _texts() == []


def test_a_recordings_text_that_was_not_saved_before_send_leaves_no_draft(
        client, ines):
    _recording(ines)
    it = Form(client, "it")
    it.revision += 1
    _save_as_entry(client, it, "Typed before.\n\nSaid aloud.")
    assert _texts() == []


def test_a_recording_sent_as_another_form_left_its_text_leaves_no_draft(
        client, ines):
    _recording(ines)
    Form(client, "first").save("Said aloud. Changed.", session_id="s1")
    again = Form(client, "again")
    again.open()
    _save_as_entry(client, again, "Said aloud. Changed.")
    assert _texts() == []


def test_what_was_typed_while_the_recording_was_saved_stays(client, ines):
    _recording(ines, ai_usage="none", started_ai_usage="chat", label="Voice")
    it = Form(client, "it")
    it.save("Said aloud.", session_id="s1")
    pressed = it.press()
    it.save("Said aloud. And more.", session_id="s1")
    before = Draft.query.one().updated_at
    state = draft_forms.seen(Draft.query.one())
    entry = _save_as_entry(client, it, "Said aloud.",
                           revision=pressed["revision"])
    kept = Draft.query.one()
    assert kept.get_content() == "Said aloud. And more."
    # As old as it was, so it doesn't lie over what was written since. But
    # another request that looked before looks again.
    assert kept.updated_at - before < timedelta(milliseconds=1)
    assert not draft_forms.remove(state)
    # A typed draft from now on: the sound belongs to the entry.
    assert (kept.session_id, kept.streaming_status, kept.label,
            kept.started_ai_usage) == (None, None, None, None)
    # Both of its settings, as its form has them: null would follow the start
    # of a new entry, which can become more open than that.
    assert (kept.privacy_level, kept.ai_usage) == ("public", "none")
    # Its form goes on in it, and sends it as an entry of its own.
    assert it.save("Said aloud. And more still.") == kept.id
    assert it.delete()
    assert _texts() == []
    assert entry.get_content() == "Said aloud."


@pytest.mark.parametrize("above, spoken, kept", [
    # What the entry above has now, what the recording began with.
    (("public", "chat"), ("private", "none"), ("private", "none")),
    (("private", "none"), ("public", "chat"), ("private", "none")),
])
def test_a_text_made_of_a_recording_keeps_its_settings_as_a_typed_draft(
        client, ines, above, spoken, kept):
    entry = _entry(ines)
    entry.privacy_level, entry.ai_usage = above
    recording = _recording(ines, privacy_level=spoken[0], ai_usage=spoken[1])
    recording.parent_id = entry.id
    _db.session.commit()
    form = Form(client, "form", parent_id=entry.id)
    form.save("Said aloud. Changed.", session_id="s1")
    assert client.delete("/drafts/streaming/s1/discard").status_code == 200
    draft = Draft.query.one()
    assert (draft.session_id, draft.get_content()) == (
        None, "Said aloud. Changed.")
    assert (draft.privacy_level, draft.ai_usage) == kept
    # Public and Chat from now on: what was said stays as it was spoken.
    entry.privacy_level, entry.ai_usage = "public", "chat"
    _db.session.commit()
    got = Form(client, "again", parent_id=entry.id).open()
    assert (got["privacy_level"], got["ai_usage"]) == kept


def test_a_recording_changed_in_a_form_opened_again_stays(client, ines):
    _recording(ines)
    first, again = Form(client, "first"), Form(client, "again")
    first.save("Said aloud.", session_id="s1")
    again.open()
    again.save("Said aloud. Changed.")
    _save_as_entry(client, first)
    first.delete()
    assert _texts() == ["Said aloud. Changed."]


def test_a_change_beside_the_ending_of_a_recording_stays(
        client, ines, monkeypatch):
    _recording(ines)
    first, again = Form(client, "first"), Form(client, "again")
    first.save("Said aloud.", session_id="s1")
    again.open()
    remove = draft_forms.remove

    def overtaken(*args):
        monkeypatch.setattr(draft_forms, "remove", remove)
        again.save("Said aloud. Changed.")
        return remove(*args)
    monkeypatch.setattr(draft_forms, "remove", overtaken)
    _save_as_entry(client, first)
    assert _texts() == ["Said aloud. Changed."]


@pytest.mark.parametrize("text,left", [
    ("Said aloud.", []), ("Said aloud. Changed.", ["Said aloud. Changed."])])
def test_the_voice_screen_leaves_a_text_a_form_has_changed(
        client, ines, text, left):
    from backend.utils.audio_storage import attach_streaming_audio_to_node
    _recording(ines, label="Voice")
    entry = _entry(ines, "Said aloud. And more on the Voice screen.")
    form = Form(client, "form")
    form.open()
    form.save(text)
    attach_streaming_audio_to_node("s1", entry, ines.id)
    assert _texts() == left
    assert not Draft.query.filter(Draft.session_id.isnot(None)).count()


@pytest.mark.parametrize("written", [
    None, ("a form", 1), (None, 1), (None, 0)])
@pytest.mark.parametrize("batch", [False, True])
def test_what_is_transcribed_late_never_goes_over_a_forms_text(
        st, batch, written):  # noqa: F811
    # By a form; the same, given to an installed app since; by that app.
    draft = _stored_recording(st._test_user, "s1", [0], st._test_root)
    if written:
        draft.form_key, draft.form_revision = written
        draft.set_content("Said aloud. Changed.")
        _db.session.commit()
    if batch:
        st.transcribe_chunk_batch(MagicMock(), "s1", [0])
    else:
        st.transcribe_draft_chunk(MagicMock(), "s1", 0, str(
            st._test_root / f"drafts/{st._test_user.id}/s1/chunk_0000.webm"))
    assert _texts() == ["Said aloud. Changed." if written else "spoken words"]
    assert Draft.query.one().streaming_completed_chunks == 1


def test_discarding_a_recording_leaves_a_text_a_form_has_made_of_it(
        client, ines):
    _recording(ines)
    form = Form(client, "form")
    form.save("Said aloud. Changed.", session_id="s1")
    other = client.delete("/drafts/streaming/s1/discard")
    assert other.status_code == 200
    assert _texts() == ["Said aloud. Changed."]
    # The form itself discards its text with its recording.
    draft = Draft.query.one()
    draft.session_id = "s1"
    _db.session.commit()
    pressed = form.press()
    client.delete("/drafts/streaming/s1/discard", query_string={
        "form_key": form.key, "revision": pressed["revision"]})
    assert _texts() == []


def test_discarding_a_recording_leaves_no_empty_draft(client, ines):
    # The form's words were taken out, and its last save came after the
    # recording was offered to another form, which discards it.
    _recording(ines)
    Form(client, "form").save("", session_id="s1")
    client.delete("/drafts/streaming/s1/discard", query_string={
        "form_key": "another", "revision": 0})
    assert Draft.query.count() == 0


# ── Installed apps, which send none of it ────────────────────────────────

class OldForm:
    """The form of an app that doesn't name it."""

    def __init__(self, client, **place):
        self.client, self.place = client, place

    def open(self):
        got = self.client.get("/drafts/", query_string=self.place)
        assert "version" not in got.get_json()
        return got.get_json()

    def save(self, text):
        got = self.client.post("/drafts/", json={"content": text, **self.place})
        assert got.status_code == 200 and "version" not in got.get_json()
        return got.get_json()["id"]

    def delete(self, *ids):
        return self.client.delete("/drafts/", query_string={
            **self.place, "draft_id": list(ids)}).status_code == 200


@pytest.fixture
def phone(client, form):
    """An installed app's form at the place of `form`."""
    return OldForm(client, **form("place").place)


def test_an_installed_app_goes_on_in_the_draft_it_is_given(form, phone):
    first = form("web").save("Typed on the web.")
    assert phone.open()["content"] == "Typed on the web."
    assert phone.save("Typed on the web. Longer.") == first
    assert phone.save("Longer, on the phone.") == first
    assert phone.delete()
    assert _texts() == []


def test_an_installed_app_sends_the_draft_it_is_given_as_it_is(form, phone):
    form("web").save("Typed on the web.")
    phone.open()
    assert phone.delete()
    assert _texts() == []


def test_an_installed_app_never_writes_over_a_draft_it_was_not_given(
        form, phone):
    # Its form was open before the other one wrote.
    web = form("web")
    web.save("Typed on the web.")
    phone.save("Typed on the phone.")
    phone.save("Typed on the phone. Longer.")
    assert _texts() == ["Typed on the phone. Longer.", "Typed on the web."]
    web.save("Typed on the web. Longer.")
    assert phone.delete()
    assert _texts() == ["Typed on the web. Longer."]
    assert not phone.delete()


def test_an_installed_app_goes_on_in_its_own_under_a_newer_one(form, phone):
    first = phone.save("Typed on the phone.")
    form("web").save("Typed on the web.")
    assert phone.save("Typed on the phone. Longer.") == first
    assert _texts() == ["Typed on the phone. Longer.", "Typed on the web."]


def test_an_installed_app_leaves_the_draft_under_the_one_it_is_given(
        form, phone):
    form("web").save("Under it.")
    form("web 2").save("On top.")
    assert phone.open()["content"] == "On top."
    assert phone.delete()
    assert _texts() == ["Under it."]


def test_a_form_goes_on_in_the_draft_an_installed_app_was_given(form, phone):
    web = form("web")
    first = web.save("Typed on the web.")
    phone.open()
    assert web.save("Typed on the web. Longer.") == first
    # The app has the text before that, so its own goes beside it.
    assert phone.save("Typed on the web. And on the phone.") != first
    assert phone.delete()
    assert _texts() == ["Typed on the web. Longer."]
    assert web.delete()
    assert _texts() == []


def test_a_form_never_writes_over_what_an_installed_app_made_of_it(
        form, phone):
    web = form("web")
    web.save("Typed on the web.")
    phone.open()
    phone.save("Typed on the phone.")
    web.save("Typed on the web. Longer.")
    assert _texts() == ["Typed on the phone.", "Typed on the web. Longer."]


@pytest.fixture
def twice(form, phone):
    """An installed app went on with a form's draft, was closed, and is given
    what the form has written since."""
    web = form("web")
    web.save("One.")
    phone.open()
    phone.save("One. On the phone.")
    web.save("One. On the web.")
    assert phone.open()["content"] == "One. On the web."
    return web


def test_an_installed_app_deletes_what_it_was_given_last(twice, phone):
    assert phone.delete()
    assert _texts() == ["One. On the phone."]
    assert phone.open()["content"] == "One. On the phone."
    assert phone.delete()
    assert _texts() == []


def test_an_installed_app_writes_over_what_it_was_given_last(twice, phone):
    phone.save("One. On the web, and the phone.")
    assert _texts() == ["One. On the phone.", "One. On the web, and the phone."]


def test_an_installed_app_leaves_what_it_was_given_before(twice, phone):
    twice.save("One. On the web. Longer.")
    phone.save("One. On the web, and the phone.")
    texts = ["One. On the phone.", "One. On the web, and the phone.",
             "One. On the web. Longer."]
    assert _texts() == texts
    assert phone.delete()
    assert _texts() == [texts[0], texts[2]]


def test_what_a_form_writes_while_an_installed_app_is_given_its_draft(
        form, phone, monkeypatch):
    web = form("web")
    web.save("Typed on the web.")
    hand_over = draft_forms.hand_over

    def overtaken(rows, *drafts):
        states = [draft and draft_forms.seen(draft) for draft in drafts]
        web.save("Typed on the web. Longer.")
        monkeypatch.setattr(draft_forms, "seen", lambda draft: states[0])
        hand_over(rows, *drafts)
        monkeypatch.undo()
    monkeypatch.setattr(draft_forms, "hand_over", overtaken)
    assert phone.open()["content"] == "Typed on the web."
    phone.save("Typed on the phone.")
    assert _texts() == ["Typed on the phone.", "Typed on the web. Longer."]


@pytest.mark.parametrize("step,act", [
    ("write", lambda phone: phone.save("Typed on the phone.")),
    ("remove", lambda phone: phone.delete())])
def test_what_a_form_writes_while_an_installed_app_saves_or_deletes(
        form, phone, monkeypatch, step, act):
    web = form("web")
    web.save("Typed on the web.")
    phone.open()
    real = getattr(draft_forms, step)

    def overtaken(*args):
        monkeypatch.setattr(draft_forms, step, real)
        web.save("Typed on the web. Longer.")
        return real(*args)
    monkeypatch.setattr(draft_forms, step, overtaken)
    act(phone)
    assert "Typed on the web. Longer." in _texts()


def test_two_installed_apps_have_one_draft_as_before(form, phone):
    other = OldForm(phone.client, **phone.place)
    first = phone.save("Typed on the phone.")
    assert other.save("Typed on the tablet.") == first
    assert phone.save("Typed on the phone. Longer.") == first
    assert other.delete()
    assert _texts() == []


def test_the_draft_an_installed_app_is_given_is_no_newer_for_it(
        form, phone):
    form("web").save("Typed on the web.")
    was = Draft.query.one().updated_at
    phone.open()
    _db.session.expire_all()
    assert Draft.query.one().updated_at == was


def test_an_installed_app_that_sends_no_base_leaves_a_forms_edit(
        client, ines):
    entry = _entry(ines)
    web = Form(client, "web", node_id=entry.id, base_content="An entry.")
    web.save("An entry, on the web.")
    OldForm(client, node_id=entry.id).save("An entry, on the phone.")
    assert _texts() == ["An entry, on the phone.", "An entry, on the web."]


def test_an_installed_app_leaves_a_forms_edit_that_names_no_base(
        client, ines):
    place = {"node_id": _entry(ines).id}
    OldForm(client, base_content="Before.", **place).save("Older.")
    Form(client, "other", **place).save("An entry, in the form.")
    OldForm(client, base_content="An entry.", **place).save(
        "An entry, on the phone.")
    assert _texts() == ["An entry, in the form.", "An entry, on the phone.",
                        "Older."]


def test_an_installed_app_can_use_and_discard_the_older_edit(client, ines):
    entry = _entry(ines, "An entry, changed.")
    place = {"node_id": entry.id}
    older = Form(client, "a", **place).save("Older.", base_content="An entry.")
    newer = Form(client, "b", **place).save(
        "Newer.", base_content="An entry, changed.")
    phone = OldForm(client, **place)
    got = phone.open()
    assert (got["id"], got["older_draft"]["id"]) == (newer, older)
    assert phone.delete(older)
    assert _texts() == ["Newer."]


def test_a_draft_from_before_goes_on_in_a_form(client):
    old = client.post("/drafts/", json={"content": "Typed on the phone."})
    it = Form(client, "it")
    it.open()
    assert it.save("Typed on the phone. Longer.") == old.get_json()["id"]
    assert it.delete()
    assert _texts() == []


def test_a_recording_an_installed_app_saves_leaves_no_draft(client, ines):
    # It takes up a dictation begun on the web and sends it.
    _recording(ines)
    Form(client, "web").save("Said aloud. Changed.", session_id="s1")
    phone = OldForm(client)
    assert phone.open()["session_id"] == "s1"
    _save_as_entry(client, text="Said aloud. Changed. On the phone.")
    assert _texts() == []


def test_a_recordings_text_an_installed_app_has_rewritten(client, ines):
    recording = _recording(ines)
    phone = OldForm(client)
    phone.open()
    assert phone.save("Said aloud. On the phone.") == recording.id
    # Its last letters were not saved when it was sent.
    _save_as_entry(client, text="Rewritten on the phone.")
    assert _texts() == []


def test_the_voice_screen_leaves_what_an_installed_app_has_rewritten(
        client, ines):
    from backend.utils.audio_storage import attach_streaming_audio_to_node
    _recording(ines, label="Voice")
    phone = OldForm(client)
    phone.open()
    phone.save("Rewritten on the phone.")
    attach_streaming_audio_to_node(
        "s1", _entry(ines, "Said aloud. And more."), ines.id)
    assert _texts() == ["Rewritten on the phone."]


@pytest.mark.parametrize("given", [True, False])
def test_an_installed_app_changes_the_text_of_a_recording(
        client, ines, given):
    _recording(ines)
    first, again = Form(client, "first"), Form(client, "again")
    first.save("Said aloud.", session_id="s1")
    phone = OldForm(client)
    if given:                   # what a third form has made of it
        again.open()
        again.save("Said aloud. Changed.")
        phone.open()
    else:
        phone.open()
        phone.save("Said aloud. Changed.")
    # The form that dictated it knows nothing of that.
    first.save("Said aloud. And typed.", session_id="s1")
    assert _texts() == ["Said aloud. And typed.", "Said aloud. Changed."]
    _save_as_entry(client, first, "Said aloud. And typed.")
    first.delete()
    assert _texts() == ["Said aloud. Changed."]
    assert phone.delete()
    assert _texts() == []


# ── A dictated text that waits unsent, and a form that was open before it ──

@pytest.fixture(params=["new", "reply"])
def place(request, ines):
    return {} if request.param == "new" else {"parent_id": _entry(ines).id}


@pytest.fixture
def dictated(client, place, dictate):  # noqa: F811
    """Somebody dictates at the place and leaves the text there; its draft."""
    def leave(text="Said aloud."):
        dictate(**place)
        draft = Draft.query.order_by(Draft.id.desc()).first()
        draft_forms.put_transcript(draft, text)
        draft.streaming_status = "completed"
        _db.session.commit()
        return draft
    return leave


def test_a_form_types_beside_a_dictated_text(client, place, dictated):
    it = Form(client, "it", **place)
    assert it.open() is None
    recording = dictated()
    first = it.save("Typed.")
    assert it.save("Typed. Longer.") == first != recording.id
    assert _texts() == ["Said aloud.", "Typed. Longer."]
    offered = Form(client, "other", **place).open()
    assert (offered["content"], offered["older_draft"]["content"]) == (
        "Typed. Longer.", "Said aloud.")
    assert it.delete()
    assert _texts() == ["Said aloud."]


@pytest.mark.parametrize("before", [
    "nobody was given it", "its app has saved it", "an app was given it",
    "a form has saved it", "it is from before the keys"])
def test_an_installed_app_types_beside_a_dictated_text(
        client, place, dictated, before):
    # Its form was open before: on another device, or in another tab.
    phone, other = OldForm(client, **place), OldForm(client, **place)
    recording = dictated()
    if before == "its app has saved it":
        assert other.save("Said aloud.") == recording.id
    elif before == "an app was given it":
        assert other.open()["id"] == recording.id
    elif before == "a form has saved it":
        Form(client, "web", **place).save(
            "Said aloud.", session_id=recording.session_id)
    elif before == "it is from before the keys":
        recording.form_key = None
        _db.session.commit()
    written = recording.updated_at

    first = phone.save("Typed on the phone.")
    assert phone.save("Typed on the phone. Longer.") == first != recording.id
    assert _texts() == ["Said aloud.", "Typed on the phone. Longer."]
    assert recording.updated_at == written
    assert phone.delete()
    assert _texts() == ["Said aloud."]

    # At the next opening it is there, is gone on with and goes with its text.
    got = phone.open()
    assert (got["content"], got["session_id"]) == (
        "Said aloud.", recording.session_id)
    assert phone.save("Said aloud. And typed.") == recording.id
    assert phone.delete()
    assert _texts() == []


def test_two_installed_apps_one_types_and_one_has_dictated(
        client, place, dictated):
    typing, dictating = OldForm(client, **place), OldForm(client, **place)
    typing.save("Typed.")
    recording = dictated()
    for more in ["", " More.", " More. And more."]:
        assert dictating.save("Said aloud." + more) == recording.id
        typing.save("Typed." + more)
    assert _texts() == ["Said aloud. More. And more.", "Typed. More. And more."]
    # Changed right before it is sent.
    _save_as_entry(client, text="Changed. More. And more.",
                   session=recording.session_id, **place)
    assert _texts() == ["Typed. More. And more."]


def test_a_form_goes_on_with_what_an_installed_app_has_dictated(
        client, place, dictated):
    # The app still has the text open, and doesn't know what was added.
    phone, web = OldForm(client, **place), Form(client, "web", **place)
    recording = dictated()
    assert phone.save("Said aloud.") == recording.id
    web.open()
    assert web.save("Said aloud. On the web.") == recording.id
    assert phone.save("Said aloud. In the app.") != recording.id
    assert _texts() == ["Said aloud. In the app.", "Said aloud. On the web."]
    assert phone.delete()
    assert _texts() == ["Said aloud. On the web."]


def test_an_installed_app_sends_at_once_beside_a_dictated_text(
        client, place, dictated):
    # A pasted text, sent before its first save.
    dictated()
    assert not OldForm(client, **place).delete()
    assert _texts() == ["Said aloud."]


def test_an_installed_app_types_beside_a_dictation_without_a_word(
        client, place, dictated):
    recording = dictated("")
    phone = OldForm(client, **place)
    assert phone.save("Typed.") != recording.id
    assert phone.delete()
    assert Draft.query.one().id == recording.id


def test_an_installed_app_dictates_after_what_it_has_typed(
        client, place, dictated):
    phone = OldForm(client, **place)
    phone.save("Typed before.")
    recording = dictated()
    for text in ["Typed before.\n\nSaid aloud.",
                 "Typed before.\n\nSaid loud.",
                 "Typed before.\n\nSaid loud. More.",
                 "Changed.\n\nSaid loud. More."]:
        assert phone.save(text) == recording.id
    assert phone.delete()
    assert _texts() == []


def test_an_installed_app_types_on_what_another_one_has_dictated_on(
        client, place, dictated):
    # Both were given the same typed draft.
    typed = Form(client, "web", **place).save("A long text, typed before.")
    typing, dictating = OldForm(client, **place), OldForm(client, **place)
    typing.open()
    dictating.open()
    recording = dictated("Said.")
    dictating.save("A long text, typed before.\n\nSaid.")
    assert typing.save("A long text, typed before. And after.") == typed
    assert _texts() == ["A long text, typed before.\n\nSaid.",
                        "A long text, typed before. And after."]
    assert typing.delete()
    assert _texts() == ["A long text, typed before.\n\nSaid."]
    assert Draft.query.one().id == recording.id


def test_an_installed_app_goes_on_with_the_one_of_two_dictated_texts(
        client, place, dictated):
    older, newer = dictated("The first one."), dictated("The second one.")
    phone = OldForm(client, **place)
    assert phone.open()["id"] == newer.id
    assert phone.save("The second one. More.") == newer.id
    assert phone.delete()
    assert phone.open()["id"] == older.id
    assert phone.save("The first one. More.") == older.id
    assert phone.delete()
    assert _texts() == []


def test_an_installed_app_dictates_twice_in_one_form(client, place, dictated):
    phone = OldForm(client, **place)
    first = dictated("The first one, which is long.")
    assert phone.save("The first one, which is long.") == first.id
    second = dictated("Short.")
    text = "The first one, which is long.\n\nShort."
    assert phone.save(text) == second.id
    assert phone.delete()
    assert _texts() == []


@pytest.mark.parametrize("text,goes_on", [
    ("Said aloud, and typed.", True),
    ("Typed before. Said aloud.", True),
    ("Said very aloud.", True),
    ("Said al", True),          # 7 of its 11 characters
    ("Said", False),
    ("Typed.", False),
    ("", False),
])
@pytest.mark.parametrize("given", [True, False])
def test_which_text_goes_on_with_a_dictated_one(
        client, place, dictated, given, text, goes_on):
    recording = dictated()
    phone = OldForm(client, **place)
    if given:
        phone.open()
    assert (phone.save(text) == recording.id) is goes_on
    # Else both are there, also after the text is sent.
    phone.delete()
    assert _texts() == ([] if goes_on else ["Said aloud."])


# ── What is not a form's ─────────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    {"form_key": 7}, {"form_key": "k" * 65}, {"form_key": ["k"]},
    {"form_key": draft_forms.APART}, {"revision": -1}, {"revision": "1"}, {"revision": True},
    {"revision": None}, {"revision": 2 ** 31}, {"continues": 5},
    {"session_id": 5},
])
def test_a_malformed_field_is_refused(client, ines, bad):
    _recording(ines)
    form = {"content": "x", "form_key": "k", "revision": 1, **bad}
    assert client.post("/drafts/", json=form).status_code == 400
    assert client.post("/drafts/streaming/s1/save-as-node",
                       json=form).status_code == 400
    assert _texts() == ["Said aloud."]
    assert Node.query.count() == 0


@pytest.mark.parametrize("bad", [
    {"form_key": "k" * 65}, {"form_key": "k", "revision": "x"},
    {"form_key": "k", "revision": "9" * 5000},
    {"form_key": "k", "revision": 1, "entry_id": "x"}])
def test_a_malformed_deletion_is_refused(client, bad):
    Form(client, "k").save("Kept.")
    assert client.delete("/drafts/", query_string=bad).status_code == 400
    assert _texts() == ["Kept."]


@pytest.mark.parametrize("named", ["", "x", "1", "1-", "-", "9" * 5000,
                                   "1-\u00e9", "2-0123456789abcdef"])
def test_a_version_that_names_nothing_reaches_nothing(client, named):
    Form(client, "k").save("Kept.")
    other = Form(client, "o")
    other.version = named
    assert not other.delete()
    other.save("Beside it.")
    assert _texts() == ["Beside it.", "Kept."]
