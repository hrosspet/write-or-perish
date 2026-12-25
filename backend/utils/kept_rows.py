"""What people have in tables and columns the models don't know.

A deploy never deletes a table or a column (migrations_keep_data.py), so
after a change was taken back, what people made with it is still in the
database, and the code that runs has no model for it. Deleting an account,
or all of somebody's content, reaches it through this module: the foreign
keys say which rows name the account or hang on one of its entries
(utils/user_purge.py, utils/account_deletion.py). Never reads content.

Not reached: a table that points at neither (the deploy says so when it
keeps one), and a kept column of a row that outlives the account, such as
an invite or a cost row.
"""
from collections import Counter

import sqlalchemy as sa

from backend.extensions import db

# On a row that stays (the account of a content deletion, an entry kept as
# a placeholder) every kept column that can hold somebody's words is
# emptied: all but numbers, dates, yes/no, and texts so short that they
# are settings, states and keys.
_NO_WORDS = (sa.Integer, sa.Numeric, sa.Boolean, sa.DateTime, sa.Date,
             sa.Time)
_SHORT = 64


def _known(table, column=None):
    table = db.metadata.tables.get(table)
    return table is not None and (column is None or column in table.columns)


def _holds_words(kind):
    length = getattr(kind, "length", None)
    return not isinstance(kind, _NO_WORDS) and (
        length is None or length > _SHORT)


class KeptRows:
    """The database as it is now, as far as the models don't know it."""

    def __init__(self):
        connection = db.session.connection()
        there = sa.inspect(connection).get_multi_columns()
        names = [name for (_, name), columns in there.items()
                 if name != "alembic_version" and any(
                     not _known(name, c["name"]) for c in columns)]
        found = sa.MetaData()
        if names:
            found.reflect(connection, only=names)
        # A row that points at another one goes before it.
        self.tables = [t for t in reversed(found.sorted_tables)
                       if t.name in names]

    def _pointing_at(self, target):
        """(table, column, its rules ON DELETE) of the kept columns that
        point at *target*."""
        for table in self.tables:
            for column in table.columns:
                rules = [key.ondelete for key in column.foreign_keys
                         if key.column.table.name == target]
                if not _known(table.name, column.name) and (
                        rules or (target, column.name) == ("user", "user_id")):
                    yield table, column, rules

    # Below, a part is (name, table, which rows, the column to empty). With
    # None for the column the rows go.

    def _of_account(self, user_id, before):
        """The rows that name the account. A kept table's go, whichever
        column names it; with *before* (a content deletion's request) not
        those made since. A kept column of another table only names the
        account, so it matters when the account goes."""
        whole = {}
        for table, column, rules in self._pointing_at("user"):
            if not _known(table.name):
                whole.setdefault(table, []).append(column == user_id)
            elif before is None:
                yield _part(table, column, rules, column == user_id)
        for table, names_it in whole.items():
            which = sa.or_(*names_it)
            made = table.columns.get("created_at")
            if before is not None and made is not None:
                which = sa.and_(which, sa.or_(made.is_(None), made <= before))
            yield table.name, table, which, None

    def _on_entries(self, node_ids):
        """The rows that hang on the entries *node_ids*, whoever's they
        are: what would go with the entry goes, also when the entry stays
        as a placeholder."""
        for table, column, rules in self._pointing_at("node"):
            yield _part(table, column, rules, column.in_(node_ids))

    def count(self, user_id, before=None, node_ids=()):
        """{name: rows} of what the methods below would delete or empty."""
        parts = [*self._of_account(user_id, before),
                 *self._on_entries(node_ids)]
        counts = {name: db.session.scalar(
            sa.select(sa.func.count()).select_from(table).where(which))
            for name, table, which, _ in parts}
        return {name: n for name, n in counts.items() if n}

    def delete_of_account(self, user_id, before=None):
        return _carry_out(self._of_account(user_id, before))

    def delete_on_entries(self, node_ids):
        return _carry_out(self._on_entries(node_ids))

    def empty_words(self, name, ids):
        """On the rows *ids* of a table the models know, which stay."""
        for table in self.tables:
            words = {c: None if c.nullable else "" for c in table.columns
                     if not _known(name, c.name) and _holds_words(c.type)}
            if table.name == name and words:
                db.session.execute(table.update().values(words).where(
                    table.columns.id.in_(ids)))

    def of_people(self):
        """The kept tables whose rows are one account's each."""
        return [t for t in self.tables if not _known(t.name)
                and {"id", "user_id"} <= set(t.columns.keys())]


def _part(table, column, rules, which):
    goes = "CASCADE" in rules or not column.nullable
    return (f"{table.name}.{column.name}", table, which,
            None if goes else column)


def _carry_out(parts):
    counts = Counter()
    for name, table, which, column in parts:
        change = (table.delete() if column is None
                  else table.update().values({column: None}))
        counts[name] += db.session.execute(change.where(which)).rowcount
    return counts
