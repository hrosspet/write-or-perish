"""The Intentions page's buttons (INTRODUCTIONS_V1) on Postgres: a button
is pressed while a run saves its list, or in another tab, at the same
moment.

Two sessions really run at once, in two threads, each pausing where the
other could get in between. sqlite runs one at a time and ignores SELECT
... FOR UPDATE, so this runs only against a throwaway Postgres database
named by LOORE_TEST_POSTGRES_URL (it creates and drops every table in it);
skipped otherwise. The person and their intentions are made up.
"""
import os
import time
from datetime import datetime

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    DeletedIntention, ShareDraft, User, UserArtifact,
)
from backend.tests.test_introductions_postgres import (  # noqa: E402, F401
    PAUSE, _run, pg_app,
)
from backend.utils import intention_entries as ie  # noqa: E402
from backend.utils import intention_page as page  # noqa: E402
from backend.utils import intentions_versions as versions  # noqa: E402

LIST = """# Endorsed
## Sail across
*active*
One long trip.

# Inferred
## Teach strangers
*inferred, unconfirmed*
Again and again.

## Build boats
*inferred, unconfirmed*
With their hands.
"""
SAIL, TEACH, BUILD = [e.key for e in ie.parse(LIST)]


@pytest.fixture
def ann(pg_app):  # noqa: F811
    # Loaded here: a run that is to be first would otherwise load it when its
    # clock has begun, and come second on a slow machine.
    from backend.tasks import intentions  # noqa: F401
    with pg_app.app_context():
        pg_app.config["SHARE_V1"] = True
        user = User(username="ann", approved=True, plan="alpha",
                    default_ai_usage="chat", public_sharing_enabled=True,
                    last_seen_at=datetime.utcnow())
        _db.session.add(user)
        _db.session.flush()
        _save(user.id, LIST, 900)
        _db.session.commit()
        return user.id


def _save(user_id, text, tokens=0):
    row = UserArtifact(user_id=user_id, kind="intentions", title="Intentions",
                       generated_by="user" if not tokens else "a-model",
                       tokens_used=tokens, ai_usage="chat",
                       created_at=datetime.utcnow())
    row.set_content(text)
    _db.session.add(row)


def _user(user_id):
    return _db.session.get(User, user_id)


@pytest.fixture
def slow_save(monkeypatch):
    """Every save by a button waits between its check and its commit."""
    real = page._save

    def save(*args):
        time.sleep(PAUSE)
        return real(*args)
    monkeypatch.setattr(page, "_save", save)


def _run_saves(user_id, text, base):
    from backend.tasks import intentions as task
    return task._save(_user(user_id), "claude-opus-5.5", text, 100, 10, 110,
                      True, own_base=base)


def _names(user_id):
    text = UserArtifact.latest_for(user_id, "intentions").get_content()
    return [(e.name, e.kind) for e in ie.parse(text)]


def test_a_run_ends_while_a_button_is_pressed(
        pg_app, ann, slow_save):  # noqa: F811
    """The press is first: the run waits for it, sees the person's version
    and does not save its own."""
    with pg_app.app_context():
        base = versions.own_base(_user(ann))
    pressed, saved = _run(
        pg_app, (0, lambda: page.endorse(_user(ann), TEACH)),
        (PAUSE / 2, lambda: _run_saves(ann, "# Endorsed\n## Other\nb",
                                       base)))
    assert pressed is None, repr(pressed)
    assert saved["kept_user_edit"] is True, repr(saved)
    with pg_app.app_context():
        assert _names(ann) == [("Sail across", "endorsed"),
                               ("Teach strangers", "endorsed"),
                               ("Build boats", "inferred")]


@pytest.mark.parametrize("same", [True, False])
def test_a_button_is_pressed_while_a_run_saves(
        pg_app, ann, monkeypatch, same):  # noqa: F811
    """The run is first: the press waits for it and is done on the run's
    list, or refused when the run wrote that entry anew."""
    from backend.utils import deleted_intentions
    real = deleted_intentions.dropped

    def slow(user, text):
        time.sleep(PAUSE)
        return real(user, text)
    monkeypatch.setattr(deleted_intentions, "dropped", slow)
    new = LIST.replace("One long trip.", "Two trips.")
    if not same:
        new = new.replace("Again and again.", "Rarely.")
    with pg_app.app_context():
        base = versions.own_base(_user(ann))
    saved, pressed = _run(
        pg_app, (0, lambda: _run_saves(ann, new, base)),
        (PAUSE / 2, lambda: page.endorse(_user(ann), TEACH)))
    assert saved["version"] == 2, repr(saved)
    with pg_app.app_context():
        text = UserArtifact.latest_for(ann, "intentions").get_content()
        assert "Two trips." in text
        if same:
            assert pressed is None, repr(pressed)
            assert _names(ann)[1] == ("Teach strangers", "endorsed")
        else:
            assert isinstance(pressed, page.Changed), repr(pressed)
            assert text == new


def test_two_tabs_press_on_two_entries(pg_app, ann, slow_save):  # noqa: F811
    """Both are done: neither version is written over the other."""
    one, two = _run(pg_app, (0, lambda: page.endorse(_user(ann), TEACH)),
                    (PAUSE / 2, lambda: page.delete(_user(ann), BUILD).id))
    assert one is None and isinstance(two, int), (repr(one), repr(two))
    with pg_app.app_context():
        assert _names(ann) == [("Sail across", "endorsed"),
                               ("Teach strangers", "endorsed")]


def test_two_tabs_delete_the_same_entry(pg_app, ann, slow_save):  # noqa: F811
    one, two = _run(pg_app, (0, lambda: page.delete(_user(ann), TEACH).id),
                    (PAUSE / 2, lambda: page.delete(_user(ann), TEACH).id))
    assert isinstance(one, int) and isinstance(two, page.Changed), (one, two)
    with pg_app.app_context():
        assert DeletedIntention.query.count() == 1


def test_two_tabs_publish_the_same_entry(
        pg_app, ann, monkeypatch):  # noqa: F811
    from backend.utils import share_publish
    real = share_publish.put_out

    def slow(share, user):
        time.sleep(PAUSE)
        return real(share, user)
    monkeypatch.setattr(share_publish, "put_out", slow)
    out = _run(pg_app,
               (0, lambda: page.publish(_user(ann), SAIL, "Words.")),
               (PAUSE / 2, lambda: page.publish(_user(ann), SAIL, "Words.")))
    assert out == [None, None]
    with pg_app.app_context():
        assert ShareDraft.query.filter_by(status="published").count() == 1
