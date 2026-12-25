"""Two forms at one draft at the same moment, on PostgreSQL (see
test_draft_forms.py for the rule).

Runs only against a throwaway Postgres database named by
LOORE_TEST_POSTGRES_URL (it creates and drops every table in it); skipped
otherwise, like test_send_once_postgres.py. SQLite has one writer at a time,
so only here two requests look at a draft before either one writes.
"""
import os
import threading

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENCRYPTION_DISABLED", "true")

from flask import Flask  # noqa: E402

from backend.extensions import db as _db  # noqa: E402
from backend.models import Draft, User  # noqa: E402
from backend.utils import draft_forms  # noqa: E402

SAVES = 15


@pytest.fixture
def app():
    from flask_login import LoginManager
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI=PG_URL, TESTING=True,
                      SECRET_KEY="test-secret")
    _db.init_app(app)
    login_manager = LoginManager(app)

    @login_manager.user_loader
    def load_user(user_id):
        return _db.session.get(User, int(user_id))

    from backend.routes.drafts import drafts_bp
    app.register_blueprint(drafts_bp, url_prefix="/drafts")
    with app.app_context():
        _db.drop_all()
        _db.create_all()
        user = User(username="ines", approved=True, plan="alpha")
        _db.session.add(user)
        _db.session.commit()
        app.user_id = user.id
    yield app
    with app.app_context():
        _db.session.remove()
        _db.drop_all()
        _db.engine.dispose()


class Form:
    """A writing form with a connection of its own."""

    def __init__(self, app, key):
        self.client, self.key = app.test_client(), key
        with self.client.session_transaction() as session:
            session["_user_id"], session["_fresh"] = str(app.user_id), True
        self.revision, self.version = 0, None

    def open(self):
        got = self.client.get("/drafts/", query_string={"form_key": self.key})
        self.version = got.get_json()["version"]

    def save(self, text):
        self.revision += 1
        got = self.client.post("/drafts/", json={
            "content": text, "form_key": self.key, "revision": self.revision,
            "continues": self.version})
        assert got.status_code == 200, got.get_json()
        self.version = got.get_json()["version"]

    def delete(self):
        self.client.delete("/drafts/", query_string={
            "form_key": self.key, "revision": self.revision,
            "shown": self.version or []})


class OldForm(Form):
    """The form of an installed app, which doesn't name it."""

    def open(self):
        self.client.get("/drafts/")

    def save(self, text):
        got = self.client.post("/drafts/", json={"content": text})
        assert got.status_code == 200, got.get_json()


@pytest.fixture
def forms(app):
    """The draft "Sent." of a form whose answer is still out, and two forms
    that show it."""
    first, here, there = (Form(app, key) for key in ("first", "a", "b"))
    first.save("Sent.")
    here.open(), there.open()
    return first, here, there


def _texts(app):
    with app.app_context():
        return sorted(draft.get_content() for draft in Draft.query)


def _both(*acts):
    """Runs each act in a thread of its own."""
    failed = []

    def run(act):
        try:
            act()
        except Exception as error:  # noqa: BLE001 - raised below
            failed.append(error)
    threads = [threading.Thread(target=run, args=(act,)) for act in acts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
        assert not thread.is_alive()
    if failed:
        raise failed[0]


def _look_together(monkeypatch, *names):
    """The first call of each of two requests waits until both are there:
    both have looked at the draft, and neither has written."""
    together = threading.Barrier(2, timeout=20)
    met = threading.local()

    def waiting(real):
        def held(*args, **kwargs):
            if not getattr(met, "once", False):
                met.once = True
                together.wait()
            return real(*args, **kwargs)
        return held
    for name in names:
        monkeypatch.setattr(draft_forms, name,
                            waiting(getattr(draft_forms, name)))


def test_two_saves_on_one_draft(app, forms, monkeypatch):
    _, here, there = forms
    _look_together(monkeypatch, "write")
    _both(lambda: here.save("Sent. Here."), lambda: there.save("Sent. There."))
    assert _texts(app) == ["Sent. Here.", "Sent. There."]


def test_a_save_and_the_deletion_after_send(app, forms, monkeypatch):
    first, here, _ = forms
    _look_together(monkeypatch, "write", "remove")
    _both(first.delete, lambda: here.save("Sent. And more."))
    assert _texts(app) == ["Sent. And more."]


def test_two_first_saves_of_one_form(app, forms, monkeypatch):
    # One is on its way when the page is left, the last letters go out beside it.
    earlier, later = Form(app, "it"), Form(app, "it")
    later.revision = 1
    _look_together(monkeypatch, "_row_for")
    _both(lambda: earlier.save("Today"), lambda: later.save("Today. More."))
    assert _texts(app) == ["Sent.", "Today. More."]


def test_two_deletions(app, forms, monkeypatch):
    first, here, _ = forms
    _look_together(monkeypatch, "remove")
    _both(first.delete, here.delete)
    assert _texts(app) == []


def test_a_form_and_an_installed_app_save_at_once(app, forms, monkeypatch):
    _, here, _ = forms
    phone = OldForm(app, None)
    phone.open()
    _look_together(monkeypatch, "write")
    _both(lambda: here.save("Sent. Here."), lambda: phone.save("The phone."))
    assert _texts(app) == ["Sent. Here.", "The phone."]


def test_two_installed_apps_save_at_once(app, forms, monkeypatch):
    # They share one draft, as before.
    phone, tablet = OldForm(app, None), OldForm(app, None)
    phone.open()
    _look_together(monkeypatch, "write")
    _both(lambda: phone.save("The phone."), lambda: tablet.save("The tablet."))
    assert _texts(app) in (["The phone."], ["The tablet."])


def test_many_saves_and_deletions_at_once(app, forms):
    first, here, there = forms

    def writes(form, name):
        for n in range(SAVES):
            form.save(f"Sent. {name} {n}.")

    def deletes():
        for _ in range(SAVES):
            first.delete()
    _both(lambda: writes(here, "Here"), lambda: writes(there, "There"),
          deletes)
    last = SAVES - 1
    assert _texts(app) == [f"Sent. Here {last}.", f"Sent. There {last}."]
