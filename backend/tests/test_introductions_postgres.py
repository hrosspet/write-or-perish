"""Introductions (INTRODUCTIONS_V1) on Postgres: somebody asks to be left
out while something about them is being written.

Two requests really run at once, in two threads, each pausing where the
other could get in between. sqlite runs one at a time and ignores SELECT
... FOR UPDATE, so this runs only against a throwaway Postgres database
named by LOORE_TEST_POSTGRES_URL (it creates and drops every table in
it); skipped otherwise, as test_invites_postgres.py. The people and their
posts are made up.
"""
import os
import threading
import time

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENCRYPTION_DISABLED", "true")

from flask_login import AnonymousUserMixin  # noqa: E402

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Introduction, IntroductionSearch, PublicPerson, User,
)
from backend.tests import test_payments as tp  # noqa: E402
from backend.utils import introduction_jobs as jobs  # noqa: E402
from backend.utils import introductions as pipeline  # noqa: E402
from backend.utils import public_people as pool  # noqa: E402

PAUSE = 0.8
TEXTS = [getattr(Introduction, name) for name in (
    "content", "message", "message_state", "page", "page_token",
    "page_made_at", "note", "answer_note")]


@pytest.fixture
def pg_app():
    app = tp._make_app(db_uri=PG_URL)
    with app.app_context():
        _db.drop_all()
        _db.create_all()
    yield app
    with app.app_context():
        _db.session.remove()
        _db.drop_all()


def _import(facts=4):
    return pool.import_rows([{
        "account_id": "1001", "handle": "someone1001",
        "display_name": "Someone", "facts": [
            {"kind": "making", "text": f"fact {n}", "tweet_id": f"1001{n}",
             "date": f"2026-05-0{n}", "quote": f"post {n}"}
            for n in range(1, facts + 1)]}])


def _shown_to(*users):
    """One person, shown to each of *users*, who wrote to them."""
    _import()
    person = PublicPerson.query.one()
    ids = []
    for user in users:
        _db.session.add(user)
        _db.session.flush()
        search = IntroductionSearch(user_id=user.id, state="done")
        _db.session.add(search)
        _db.session.flush()
        row = Introduction(user_id=user.id, search_id=search.id,
                           public_person_id=person.id, state="written")
        row.set_json("content", {
            **{k: k for k in pipeline.TEXT_FIELDS},
            "line": {"text": "a line", "from": ""},
            "posts": [{"tweet_id": "10011", "text": "post 1",
                       "date": "2026-05-01"}]})
        _db.session.add(row)
        _db.session.flush()
        ids.append((user.id, row.id))
    _db.session.commit()
    return ids


def _make_page(user_id, introduction_id):
    return jobs.make_page(_db.session.get(User, user_id), introduction_id,
                          "Dear you", "Your hall").page_token


def _leave(token):
    return jobs.answer_page(token, "leave_out", None,
                            AnonymousUserMixin()).state


def _run(app, *work):
    """Start each of (delay, function) after its delay, at the same time."""
    out = {}

    def run(name, delay, fn):
        time.sleep(delay)
        with app.app_context():
            try:
                out[name] = fn()
            except Exception as e:  # noqa: BLE001 - what the test looks at
                out[name] = e
            finally:
                _db.session.remove()
    threads = [threading.Thread(target=run, args=(n, *w))
               for n, w in enumerate(work)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return [out.get(n) for n in range(len(work))]


@pytest.mark.parametrize("x_id", [None, "77"])
def test_leaving_while_another_user_saves_a_page(pg_app, monkeypatch, x_id):
    """Bea's request looks the posts up when the person answers on Ann's
    page. Nothing of Bea's may stay, her new link included, and neither
    request may end in a deadlock. (With an X account Bea's row is written
    once, without one twice, which also locks the person's row.)"""
    with pg_app.app_context():
        ann, bea = _shown_to(
            User(username="ann", approved=True),
            User(username="bea", approved=True, twitter_id=x_id,
                 twitter_handle="bea_x" if x_id else None))
        token = _make_page(*ann)
        _db.session.remove()

    def slow(tweet_ids):
        time.sleep(PAUSE)
        return set(tweet_ids), "export-2"
    monkeypatch.setattr(pool, "posts_held", slow)
    monkeypatch.setattr(pool, "current_export_id", lambda: "export-2")
    made, left = _run(pg_app, (0, lambda: _make_page(*bea)),
                      (PAUSE / 2, lambda: _leave(token)))
    assert left == "left_out", repr(left)
    assert isinstance(made, str), repr(made)
    with pg_app.app_context():
        assert _db.session.query(*TEXTS).filter(
            Introduction.id == bea[1]).one() == (None,) * len(TEXTS)
        assert jobs.page_by_token(made) is None
        assert jobs.answer_page(made, "yes", None,
                                AnonymousUserMixin()) is None
        assert [i["state"] for i in jobs.overview(
            _db.session.get(User, bea[0]))["introductions"]] == ["left_out"]


def test_leaving_while_a_new_build_is_imported(pg_app, monkeypatch):
    """The import has read the person's row and not yet written it."""
    with pg_app.app_context():
        ann, = _shown_to(User(username="ann", approved=True))
        token = _make_page(*ann)
        _db.session.remove()
    valid = pool._valid_fact

    def slow(fact):
        time.sleep(PAUSE / 5)   # for each of the five
        return valid(fact)
    monkeypatch.setattr(pool, "_valid_fact", slow)
    imported, left = _run(pg_app, (0, lambda: _import(facts=5)),
                          (PAUSE / 2, lambda: _leave(token)))
    assert left == "left_out", repr(left)
    assert imported["updated"] == 1
    with pg_app.app_context():
        person = PublicPerson.query.one()
        assert person.excluded_at and person.facts is None
        assert person.display_name is None


def test_ai_usage_set_to_none_while_a_result_is_stored(pg_app, monkeypatch):
    """The settings are looked at under a lock on the account: the change
    waits for the result, so nothing is stored after it. (One that is
    saved before the look: test_intention_matching.py.)"""
    pg_app.config.update(
        INTRODUCTIONS_V1=True, INTRODUCTIONS_FOR_ALL=True,
        ANTHROPIC_API_KEY="test-key", ANTHROPIC_API_KEY_CHAT=None)
    model = "claude-opus-5.5"
    with pg_app.app_context():
        _import()
        ann = User(username="ann", approved=True, plan="alpha",
                   default_ai_usage="chat", preferred_model=model,
                   intention_matching_enabled=True)
        _db.session.add(ann)
        _db.session.flush()
        search = IntroductionSearch(user_id=ann.id, state="choosing")
        _db.session.add(search)
        _db.session.commit()
        ann_id, search_id = ann.id, search.id
        person = PublicPerson.query.one()
        people = [{"id": person.id, "facts": person.facts}]
        _db.session.remove()
    monkeypatch.setattr(pool, "posts_held", lambda ids: (set(ids), "e"))
    away = jobs.matching.away

    def slow():
        time.sleep(PAUSE)
        return away()
    monkeypatch.setattr(jobs.matching, "away", slow)

    class Calls:
        @staticmethod
        def allowed_to_store():
            jobs._allowed_to_store(ann_id, True, model)

    def store():
        jobs._store(search_id, [{"text": "a line", "from": ""}], people, [
            {"person": 0, "line": 1, "facts": [1],
             **{k: k for k in pipeline.TEXT_FIELDS}}], Calls)

    def none():
        user = _db.session.get(User, ann_id)
        user.default_ai_usage = "none"
        _db.session.commit()
        state = _db.session.get(IntroductionSearch, search_id).state
        jobs.matching.after_save(user)
        return state
    stored, seen = _run(pg_app, (0, store), (PAUSE / 2, none))
    assert stored is None, repr(stored)
    assert seen == "done", repr(seen)
    with pg_app.app_context():
        assert Introduction.query.count() == 1
