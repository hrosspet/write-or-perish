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
# What a later version had added. meeting: two people in one row, and the
# rules say what each of them takes along.
TABLES = """
CREATE TABLE ask (id INTEGER PRIMARY KEY, words TEXT, created_at DATETIME,
    user_id INTEGER NOT NULL,
    FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE CASCADE);
CREATE TABLE answer (id INTEGER PRIMARY KEY, words TEXT,
    ask_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
    FOREIGN KEY(ask_id) REFERENCES ask (id),
    FOREIGN KEY(user_id) REFERENCES user (id));
CREATE TABLE meeting (id INTEGER PRIMARY KEY, words TEXT,
    user_id INTEGER NOT NULL, guest_id INTEGER, host_id INTEGER,
    FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE CASCADE,
    FOREIGN KEY(guest_id) REFERENCES user (id) ON DELETE SET NULL,
    FOREIGN KEY(host_id) REFERENCES user (id));
CREATE TABLE pair (id INTEGER PRIMARY KEY, words TEXT,
    first_id INTEGER NOT NULL, second_id INTEGER,
    FOREIGN KEY(first_id) REFERENCES user (id) ON DELETE CASCADE,
    FOREIGN KEY(second_id) REFERENCES user (id) ON DELETE CASCADE);
CREATE TABLE seat (id INTEGER PRIMARY KEY, state VARCHAR(16),
    user_id INTEGER NOT NULL,
    FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE CASCADE);
CREATE TABLE sign_in (id INTEGER PRIMARY KEY, device VARCHAR(16),
    user_id INTEGER,
    FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE SET NULL);
CREATE TABLE wish (id INTEGER PRIMARY KEY, words TEXT, user_id INTEGER,
    guest_id INTEGER,
    FOREIGN KEY(user_id) REFERENCES user (id) ON DELETE SET NULL,
    FOREIGN KEY(guest_id) REFERENCES user (id));
CREATE TABLE letter (id INTEGER PRIMARY KEY, words TEXT, user_id INTEGER);
CREATE TABLE mark (id INTEGER PRIMARY KEY, words TEXT,
    node_id INTEGER NOT NULL,
    FOREIGN KEY(node_id) REFERENCES node (id) ON DELETE CASCADE);
CREATE TABLE look (id INTEGER PRIMARY KEY, words TEXT, node_id INTEGER,
    FOREIGN KEY(node_id) REFERENCES node (id));
CREATE TABLE version (id INTEGER PRIMARY KEY, words TEXT);
ALTER TABLE node ADD COLUMN written_with TEXT;
ALTER TABLE node ADD COLUMN send_key VARCHAR(64);
ALTER TABLE user ADD COLUMN motto TEXT NOT NULL DEFAULT '';
ALTER TABLE user ADD COLUMN tempo VARCHAR(16);
ALTER TABLE user_notification ADD COLUMN actor_id INTEGER REFERENCES user (id)
"""


def _sql(text, **values):
    return _db.session.execute(sa.text(text), values)


def _rows(table, *columns):
    return [tuple(row) for row in _sql(
        f'SELECT {", ".join(columns)} FROM "{table}" ORDER BY id')]


def _words(table):
    return [words for (words,) in _rows(table, "words")]


@pytest.fixture
def later(world):  # noqa: F811
    """Rows of both people in what a later version had added."""
    _db.session.commit()
    for statement in TABLES.split(";"):
        _sql(statement)
    a, b = world.alice.id, world.bob.id
    plan = up.plan_nodes(a)
    # Two entries of hers: one goes, one stays as a placeholder under a
    # reply of Bob's.
    hers, kept = plan.deleted[0], min(plan.keep)
    his = Node.query.filter(
        Node.user_id == b, Node.id.notin_(plan.parents)).first().id
    note = UserNotification.query.filter_by(user_id=b).first()
    if note is None:
        note = UserNotification(user_id=b, kind="announcement")
        _db.session.add(note)
        _db.session.flush()
    for statement in (
            f"""INSERT INTO ask VALUES (1, 'hers', '{T0}', {a}),
                (2, 'his', '{T0}', {b}), (3, 'hers, new', '{LATER}', {a})""",
            f"INSERT INTO answer VALUES (1, 'hers', 1, {a}), (2, 'his', 2, {b})",
            f"""INSERT INTO meeting VALUES (1, 'hers with him', {a}, {b}, {b}),
                (2, 'his with her', {b}, {a}, {a})""",
            f"""INSERT INTO pair VALUES (1, 'both', {a}, {b}),
                (2, 'hers', {a}, NULL), (3, 'his', {b}, NULL)""",
            f"INSERT INTO seat VALUES (1, 'taken', {a}), (2, 'taken', {b})",
            f"INSERT INTO sign_in VALUES (1, 'web', {a}), (2, 'web', {b})",
            f"""INSERT INTO wish VALUES (1, 'hers with him', {a}, {b}),
                (2, 'his with her', {b}, {a})""",
            f"INSERT INTO letter VALUES (1, 'hers', {a}), (2, 'his', {b})",
            f"""INSERT INTO mark VALUES (1, 'on hers', {hers}),
                (2, 'on her placeholder', {kept}), (3, 'on his', {his})""",
            f"""INSERT INTO look VALUES (1, 'from hers', {hers}),
                (2, 'from her placeholder', {kept}), (3, 'from his', {his})""",
            "INSERT INTO version VALUES (1, 'nobody''s')",
            f"""UPDATE node SET written_with = 'text', send_key = 'k'
                WHERE id IN ({hers}, {kept}, {his})""",
            f"""UPDATE user SET motto = 'words', tempo = 'slow'
                WHERE id IN ({a}, {b})""",
            f"""UPDATE user_notification SET actor_id = {a}
                WHERE id = {note.id}"""):
        _sql(statement)
    _db.session.commit()
    world.hers, world.kept, world.his, world.note = hers, kept, his, note.id
    return world


def _run(job):
    tokens = []
    up.dispatch_due_jobs(lambda j, t: tokens.append(t),
                         now=job.scheduled_for + timedelta(hours=1))
    return up.run_purge_job(job.id, tokens[-1])


def _account_deletion(world):  # noqa: F811
    return acc.schedule_account_deletion(
        world.alice, requested_by_id=world.alice.id, source="self")


def test_deleting_the_account_follows_the_rules_of_the_database(
        app, later, stubs):  # noqa: F811
    a, b = later.alice.id, later.bob.id
    dry = up.purge_user_content(a, dry_run=True)
    assert (dry["ask.user_id"], dry["meeting.guest_id"],
            dry["letter.user_id"]) == (2, 1, 1)
    job = _account_deletion(later)
    job_id = job.id

    assert _run(job) == "done", job.error
    assert _db.session.get(User, a) is None
    assert _words("ask") == _words("answer") == ["his"]
    # Two people in one row: his stays, without her in it; hers goes.
    assert _rows("meeting", "words", "user_id", "guest_id", "host_id") == [
        ("his with her", b, None, None)]
    # The rule says it goes with either of the two.
    assert _words("pair") == ["his"]
    assert _rows("seat", "user_id") == [(b,)]
    # Her own words go, though the rule would only take her name off them,
    # or there is none. A row without words stays without her name.
    assert _rows("wish", "words", "user_id", "guest_id") == [
        ("his with her", b, None)]
    assert _words("letter") == ["his"]
    assert _rows("sign_in", "user_id") == [(None,), (b,)]
    assert _words("mark") == ["on his"]
    # What only points at an entry stays without it; a placeholder is
    # still there to point at.
    assert _rows("look", "words", "node_id") == [
        ("from hers", None), ("from her placeholder", later.kept),
        ("from his", later.his)]
    assert (later.note, None) in _rows("user_notification", "id", "actor_id")
    assert [n for n, text in _rows("node", "id", "written_with") if text] == [
        later.his]
    assert _words("version") == ["nobody's"]
    assert _db.session.get(UserDataPurge, job_id).counts["ask.user_id"] == 2


def test_deleting_all_content_reaches_the_words_of_the_account(
        app, later, stubs):  # noqa: F811
    a, b = later.alice.id, later.bob.id
    job, _ = up.schedule_purge(later.alice, requested_by_id=a, source="self")
    # Recorded, for the version that knows the table again.
    assert {r.row_id for r in UserDataPurgeHidden.query.filter_by(
        job_id=job.id, kind="ask")} == {1, 3}

    assert _run(job) == "done", job.error
    # What was made since the request stays.
    assert _words("ask") == ["his", "hers, new"]
    assert _words("answer") == ["his"]
    # The account stays, so his row still names her, and what the two have
    # together stays; so does her seat, which holds no words.
    assert _rows("meeting", "words", "guest_id", "host_id") == [
        ("his with her", a, a)]
    assert _words("pair") == ["both", "his"]
    assert _rows("seat", "user_id") == [(a,), (b,)]
    assert _rows("wish", "words", "guest_id") == [("his with her", a)]
    assert _words("letter") == ["his"]
    assert _rows("sign_in", "user_id") == [(a,), (b,)]
    assert _words("mark") == ["on his"]
    assert (later.note, a) in _rows("user_notification", "id", "actor_id")
    # Her row stays without its words; the short ones are settings.
    assert {(a, "", "slow"), (b, "words", "slow")} <= set(
        _rows("user", "id", "motto", "tempo"))


def test_the_nightly_cleanup_of_deleted_entries_reaches_what_hangs_on_them(
        app, later, stubs):  # noqa: F811
    from backend.tasks.node_cleanup import finalize_deleted_nodes
    Node.query.filter(Node.id.in_([later.hers, later.kept])).update(
        {"deleted_at": T0 - timedelta(days=300)})
    _db.session.commit()

    result = finalize_deleted_nodes()

    assert (result["purged"], result["wiped"], result["errors"]) == (1, 1, 0)
    assert _words("mark") == ["on his"]
    assert _rows("look", "words", "node_id") == [
        ("from hers", None), ("from her placeholder", later.kept),
        ("from his", later.his)]
    assert [n for n, text in _rows("node", "id", "written_with") if text] == [
        later.his]
    assert _words("ask") == ["hers", "his", "hers, new"]


@pytest.mark.parametrize("target", ["user", "node"])
def test_a_row_of_two_people_without_a_rule_ends_the_deletion(
        app, later, stubs, target):  # noqa: F811
    a, b = later.alice.id, later.bob.id
    _sql(f"""CREATE TABLE odd (id INTEGER PRIMARY KEY, words TEXT,
             hers INTEGER NOT NULL REFERENCES "{target}" (id),
             who INTEGER REFERENCES user (id))""")
    _sql(f"""INSERT INTO odd VALUES (1, 'whose?',
             {a if target == 'user' else later.kept}, {b})""")
    _db.session.commit()
    job = _account_deletion(later)

    assert _run(job) == "error"
    assert job.status == "running" and "odd.hers=1" in job.error
    assert "PurgeIncomplete" in job.error
    # Nothing was deleted before.
    assert _db.session.get(User, a) is not None
    assert _words("odd") == ["whose?"]
    assert _words("ask") == ["hers", "his", "hers, new"]


def test_a_reference_the_models_dont_know_is_seen_before_the_account_goes(
        app, later, stubs):  # noqa: F811
    left = acc.references_to_user(later.alice.id)
    assert (left["pair.first_id"], left["ask.user_id"],
            left["letter.user_id"]) == (2, 2, 1)


def test_with_nothing_unknown_there_is_nothing_to_do(app, world):  # noqa: F811
    kept = KeptRows()
    assert kept.tables == [] and kept.count(world.alice.id, None, [1]) == {}
