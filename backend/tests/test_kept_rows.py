"""Deleting an account, or all of its content, reaches what people have in
tables and columns the models don't know (backend/utils/kept_rows.py): a
deploy never deletes those, so they stay when a change is taken back.

The fixture world of test_user_purge.py (alice, and bob as the control),
sqlite with foreign keys ON, and in the database a later version's tables
and columns, with rows of both.
"""
from datetime import timedelta

import pytest
import sqlalchemy as sa

from backend.tests.test_user_purge import (  # noqa: F401 - fixtures
    T0, _db, app, stubs, world,
)
from backend.models import (
    Node, User, UserDataPurge, UserDataPurgeHidden, UserNotification,
)
from backend.utils import account_deletion as acc
from backend.utils import user_purge as up
from backend.utils.kept_rows import KeptRows

LATER = T0 + timedelta(days=36500)   # after the request below
TABLES = """
CREATE TABLE ask (id INTEGER PRIMARY KEY, words TEXT, created_at DATETIME,
    user_id INTEGER NOT NULL REFERENCES user (id));
CREATE TABLE answer (id INTEGER PRIMARY KEY, words TEXT,
    ask_id INTEGER NOT NULL REFERENCES ask (id),
    user_id INTEGER NOT NULL REFERENCES user (id));
CREATE TABLE meeting (id INTEGER PRIMARY KEY, words TEXT,
    host_id INTEGER NOT NULL REFERENCES user (id),
    guest_id INTEGER REFERENCES user (id) ON DELETE SET NULL);
CREATE TABLE mark (id INTEGER PRIMARY KEY, words TEXT,
    node_id INTEGER NOT NULL REFERENCES node (id));
CREATE TABLE look (id INTEGER PRIMARY KEY, words TEXT,
    node_id INTEGER REFERENCES node (id));
CREATE TABLE version (id INTEGER PRIMARY KEY, words TEXT);
ALTER TABLE node ADD COLUMN written_with TEXT;
ALTER TABLE node ADD COLUMN send_key VARCHAR(64);
ALTER TABLE user ADD COLUMN motto TEXT NOT NULL DEFAULT '';
ALTER TABLE user ADD COLUMN tempo VARCHAR(16);
ALTER TABLE user_notification ADD COLUMN actor_id INTEGER REFERENCES user (id)
"""


def _sql(text, **values):
    return _db.session.execute(sa.text(text), values)


def _words(table, column="words"):
    return sorted(w for (w,) in _sql(f'SELECT {column} FROM "{table}"') if w)


@pytest.fixture
def later(world):  # noqa: F811
    """Rows of both people in what a later version had added."""
    _db.session.commit()
    for statement in TABLES.split(";"):
        _sql(statement)
    a, b = world.alice.id, world.bob.id
    hers = Node.query.filter_by(user_id=a, deleted_at=None).first().id
    # An entry of hers that stays as a placeholder, under a reply of Bob's.
    kept = min(up.plan_nodes(a).keep)
    his = Node.query.filter(Node.user_id == b, Node.id.notin_(
        up.plan_nodes(a).parents)).first().id
    _sql(f"""INSERT INTO ask VALUES (1, 'hers', '{T0}', {a}),
             (2, 'his', '{T0}', {b}), (3, 'hers, new', '{LATER}', {a})""")
    _sql(f"INSERT INTO answer VALUES (1, 'hers', 1, {a}), (2, 'his', 2, {b})")
    _sql(f"""INSERT INTO meeting VALUES (1, 'hers', {a}, NULL),
             (2, 'his with her', {b}, {a}), (3, 'his', {b}, NULL)""")
    _sql(f"""INSERT INTO mark VALUES (1, 'on hers', {hers}),
             (2, 'on her placeholder', {kept}), (3, 'on his', {his})""")
    _sql(f"INSERT INTO look VALUES (1, 'from hers', {hers}), (2, 'his', {his})")
    _sql("INSERT INTO version VALUES (1, 'nobody''s')")
    _sql(f"""UPDATE node SET written_with = 'text ' || id, send_key = 'k' || id
             WHERE id IN ({hers}, {kept}, {his})""")
    _sql(f"""UPDATE user SET motto = 'words ' || id, tempo = 'slow'
             WHERE id IN ({a}, {b})""")
    note = UserNotification.query.filter_by(user_id=b).first()
    if note is None:
        note = UserNotification(user_id=b, kind="announcement")
        _db.session.add(note)
        _db.session.flush()
    _sql(f"UPDATE user_notification SET actor_id = {a} WHERE id = {note.id}")
    _db.session.commit()
    world.kept, world.his, world.note = kept, his, note.id
    return world


def _delete_the_account(world):  # noqa: F811
    job = acc.schedule_account_deletion(
        world.alice, requested_by_id=world.alice.id, source="self")
    tokens = []
    up.dispatch_due_jobs(lambda j, t: tokens.append(t),
                         now=job.scheduled_for + timedelta(hours=1))
    return job.id, up.run_purge_job(job.id, tokens[-1])


def test_deleting_the_account_reaches_the_kept_rows(app, later, stubs):  # noqa: F811
    a = later.alice.id
    assert up.purge_user_content(a, dry_run=True)["ask"] == 2
    job_id, status = _delete_the_account(later)

    assert status == "done", _db.session.get(UserDataPurge, job_id).error
    assert _db.session.get(User, a) is None
    assert _words("ask") == _words("answer") == ["his"]
    # A row that names her goes, whoever wrote it.
    assert _words("meeting") == ["his"]
    assert _words("mark") == ["on his"]
    # What only pointed at her entry, or names her on a row of a table
    # this version knows, stays without it.
    assert _sql("SELECT words, node_id FROM look").all() == [
        ("from hers", None), ("his", later.his)]
    assert _sql("SELECT id, actor_id FROM user_notification WHERE id = :n",
                n=later.note).all() == [(later.note, None)]
    assert _words("node", "written_with") == [f"text {later.his}"]
    assert _words("version") == ["nobody's"]
    assert _db.session.get(UserDataPurge, job_id).counts["ask"] == 2


def test_deleting_all_content_reaches_what_was_there_at_the_request(
        app, later, stubs):  # noqa: F811
    a, b = later.alice.id, later.bob.id
    job, _ = up.schedule_purge(later.alice, requested_by_id=a, source="self")
    # Recorded, for the version that knows the table again.
    assert {r.row_id for r in UserDataPurgeHidden.query.filter_by(
        job_id=job.id, kind="ask")} == {1, 3}
    tokens = []
    up.dispatch_due_jobs(lambda j, t: tokens.append(t),
                         now=job.scheduled_for + timedelta(hours=1))
    assert up.run_purge_job(job.id, tokens[-1]) == "done"

    assert _words("ask") == ["hers, new", "his"]
    assert _words("answer") == ["his"]
    assert _words("meeting") == ["his"]
    assert _words("mark") == ["on his"]
    assert _words("node", "written_with") == [f"text {later.his}"]
    # The account stays, without its words; its settings and what names it
    # stay too.
    assert dict(_sql("SELECT id, motto FROM user WHERE tempo = 'slow'").all()
                ) == {a: "", b: f"words {b}"}
    assert _sql("SELECT actor_id FROM user_notification WHERE id = :n",
                n=later.note).scalar() == a


def test_what_cannot_go_ends_the_deletion_and_is_named(
        app, later, stubs):  # noqa: F811
    """Bob's answer to her question holds the question back."""
    _sql("INSERT INTO answer VALUES (3, 'his', 1, :b)", b=later.bob.id)
    _db.session.commit()
    a = later.alice.id
    job_id, status = _delete_the_account(later)

    assert status == "error"
    job = _db.session.get(UserDataPurge, job_id)
    assert job.status == "running" and "FOREIGN KEY" in job.error
    assert _db.session.get(User, a) is not None
    assert _words("ask") == ["hers", "hers, new", "his"]


def test_a_reference_that_appears_late_is_seen_before_the_account_goes(
        app, later, stubs):  # noqa: F811
    assert acc.references_to_user(later.alice.id)["meeting"] == 2


def test_with_nothing_unknown_there_is_nothing_to_do(app, world):  # noqa: F811
    kept = KeptRows()
    assert kept.tables == [] and kept.count(world.alice.id, None, [1]) == {}
