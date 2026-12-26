"""An older version of Loore can still delete entries, share drafts and
accounts that have rows in the tables of a newer one.

When a release is taken back, its new tables stay in the database with what
people wrote in them, and the older code does not know them. Its DELETE then
works only when the database itself knows what becomes of their rows. So every
foreign key of these tables, and of a new column in an older table, says so
(ON DELETE). A new table belongs into NEW_TABLES until it has been in Loore
for some releases.
"""
import itertools
from datetime import date, datetime

import pytest
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.types import JSON, Boolean, Date, DateTime, Numeric

from backend.extensions import db
import backend.models  # noqa: F401 (fills db.metadata)

NEW_TABLES = (
    "circle", "circle_member", "circle_mute", "deleted_intention", "errand",
    "fix_answer", "fix_copy", "fix_request", "fix_version", "introduction",
    "introduction_card", "introduction_search", "node_circle", "node_reader",
    "own_home", "own_home_proposal", "public_person", "share_look",
    "share_suggestion", "thread_of_two", "year_review",
)
# Foreign keys added to a table that was there before.
NEW_COLUMNS = ("user_notification.node_id", "user_notification.actor_user_id")
# What older code deletes, in its order.
OLDER = ("node", "share_draft", "user_notification", "user")


def _new_keys():
    for table in db.metadata.sorted_tables:
        for column in table.columns:
            name = f"{table.name}.{column.name}"
            if table.name in NEW_TABLES or name in NEW_COLUMNS:
                yield from ((name, key) for key in column.foreign_keys)


def test_every_new_key_says_what_becomes_of_its_row():
    silent = [name for name, key in _new_keys() if key.ondelete is None]
    assert silent == []


@pytest.fixture
def filled():
    """One row in every new table and in the older ones they point at."""
    engine = create_engine("sqlite://")
    event.listen(engine, "connect",
                 lambda con, _: con.execute("PRAGMA foreign_keys=ON"))
    db.metadata.create_all(engine)
    number = itertools.count(1)

    def value(column):
        kind = column.type
        if isinstance(kind, Boolean):
            return False
        if isinstance(kind, DateTime):
            return datetime(2026, 12, 25)
        if isinstance(kind, Date):
            return date(2026, 12, 25)
        if isinstance(kind, JSON):
            return {}
        if kind.python_type is int or isinstance(kind, Numeric):
            return next(number)
        return f"x{next(number)}"

    with engine.begin() as con:
        ids = {}
        for table in db.metadata.sorted_tables:
            if table.name not in NEW_TABLES + OLDER:
                continue
            row = {}
            for column in table.columns:
                key = next(iter(column.foreign_keys), None)
                if key is not None:
                    # What the older keys do is the older code's matter: it
                    # clears them itself.
                    if (table.name in OLDER and column.nullable and
                            f"{table.name}.{column.name}" not in NEW_COLUMNS):
                        continue
                    row[column.name] = ids.get(key.column.table.name)
                elif (not column.nullable and not column.primary_key
                        and column.default is None
                        and column.server_default is None):
                    row[column.name] = value(column)
            ids[table.name] = con.execute(
                table.insert().values(**row)).inserted_primary_key[0]
        assert set(ids) == set(NEW_TABLES + OLDER)
        yield con


def test_the_older_code_deletes_what_the_new_tables_point_at(filled):
    def rows(name):
        return filled.execute(select(func.count()).select_from(
            db.metadata.tables[name])).scalar()

    filled.execute(text("DELETE FROM node"))
    assert rows("node_circle") == rows("node_reader") == rows("errand") == 0
    filled.execute(text("DELETE FROM share_draft"))
    assert rows("share_suggestion") == 1
    filled.execute(text('DELETE FROM "user"'))
    # Nobody's: a version of a fix, a person of the public archive.
    assert {name for name in NEW_TABLES if rows(name)} == {
        "fix_version", "public_person"}
