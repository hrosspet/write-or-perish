"""What people have in tables and columns the models don't know.

A deploy never deletes a table or a column (migrations_keep_data.py), so
after a change was taken back, what people made with it is still in the
database, and the code that runs has no model for it. Deleting an account,
all of somebody's content, or an entry reaches it through this module
(utils/user_purge.py, utils/account_deletion.py, tasks/node_cleanup.py).
Never reads content.

In a kept table the column ``user_id`` says whose row it is, whatever the
database's rule for it, and also without a foreign key: the row goes with
the account when the table can hold words. For every other column the
rules of the database's foreign keys decide:

* ON DELETE CASCADE: the row goes with the account, or with the entry.
* SET NULL, or no rule and it may be empty: only that column is emptied,
  and only when the account or the entry itself goes.
* No rule and it must have a value: the row cannot stay, so it goes. If it
  names another account too, nobody has said whose it is: the deletion
  ends with an error that names the table, before anything is deleted.

"Delete all my content" leaves the account, so of the rows that would go
with it only its own words go: rows of a table that can hold words, with
the account in ``user_id``, or with no other account in them.

Not reached: a table that points at no account and no entry (the deploy
says so when it keeps one), and a kept column of a row that outlives the
account, such as an invite or a cost row.
"""
from collections import Counter
from typing import NamedTuple

import sqlalchemy as sa

from backend.extensions import db

# Every column can hold somebody's words but numbers, dates, yes/no, and
# texts so short that they are settings, states and keys.
_NO_WORDS = (sa.Integer, sa.Numeric, sa.Boolean, sa.DateTime, sa.Date,
             sa.Time)
_SHORT = 64


def _known(table, column=None):
    table = db.metadata.tables.get(table)
    return table is not None and (column is None or column in table.columns)


def _holds_words(column):
    length = getattr(column.type, "length", None)
    return not isinstance(column.type, _NO_WORDS) and (
        length is None or length > _SHORT)


def _says_whose(column):
    """``user_id`` in a table the models don't know."""
    return (column.name == "user_id" and not _known(column.table.name)
            and isinstance(column.type, sa.Integer))


def _points_at(column, target):
    return (target == "user" and _says_whose(column)) or any(
        key.column.table.name == target for key in column.foreign_keys)


def _names_another(table, user_id):
    return sa.or_(sa.false(), *(
        sa.and_(c.is_not(None), c != user_id)
        for c in table.columns if _points_at(c, "user")))


class _Part(NamedTuple):
    """Rows of a table that point at an account or an entry through one
    kept column."""
    table: sa.Table
    column: sa.Column
    which: sa.ColumnElement

    @property
    def name(self):
        return f"{self.table.name}.{self.column.name}"

    @property
    def cascades(self):
        return any(key.ondelete == "CASCADE"
                   for key in self.column.foreign_keys)

    @property
    def goes(self):
        """The rows go; otherwise only the column is emptied."""
        own_words = _says_whose(self.column) and any(
            map(_holds_words, self.table.columns))
        return self.cascades or own_words or not self.column.nullable

    def count(self, *also):
        return db.session.scalar(sa.select(sa.func.count()).select_from(
            self.table).where(self.which, *also))

    def carry_out(self):
        change = (self.table.delete() if self.goes
                  else self.table.update().values({self.column: None}))
        return db.session.execute(change.where(self.which)).rowcount


def _stop_at_shared(parts, user_id):
    from backend.utils.user_purge import PurgeIncomplete
    shared = {part.name: part.count(_names_another(part.table, user_id))
              for part in parts if part.goes and not part.cascades
              and not _says_whose(part.column)}
    if any(shared.values()):
        raise PurgeIncomplete(
            "no ON DELETE rule says whether these rows go, and they name "
            "another account too: " + ", ".join(
                f"{name}={n}" for name, n in sorted(shared.items()) if n))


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

    def _pointing_at(self, target, which):
        return [_Part(table, column, which(column))
                for table in self.tables for column in table.columns
                if not _known(table.name, column.name)
                and _points_at(column, target)]

    def _of_account(self, user_id, before):
        """What a deletion of the account reaches; with *before*, the
        request of a content deletion, what that reaches."""
        parts = self._pointing_at("user", lambda column: column == user_id)
        if before is None:
            return parts
        own = []
        for part in parts:
            table, column, which = part
            if (_known(table.name) or not part.goes
                    or not any(map(_holds_words, table.columns))):
                continue
            if not _says_whose(column):
                which = sa.and_(which, ~_names_another(table, user_id))
            # What was made since the request stays (Scope).
            made = table.columns.get("created_at")
            if made is not None:
                which = sa.and_(which, sa.or_(made.is_(None),
                                              made <= before))
            own.append(_Part(table, column, which))
        return own

    def _on_entries(self, node_ids, stay=False):
        """What hangs on entries, whoever's it is; with *stay* they are
        kept as placeholders, and what only points at them stays too."""
        return [part for part in self._pointing_at(
                    "node", lambda column: column.in_(node_ids))
                if part.goes or not stay]

    def count(self, user_id, before=None, node_ids=()):
        """{"table.column": rows} of what a deletion would reach."""
        counts = {part.name: part.count()
                  for part in [*self._of_account(user_id, before),
                               *self._on_entries(node_ids, stay=True)]}
        return {name: n for name, n in counts.items() if n}

    def stop_at_shared_rows(self, user_id, before, node_ids):
        """Raise when a row would have to go that is another person's as
        well, and the database has no rule for it."""
        _stop_at_shared([*self._of_account(user_id, before),
                         *self._on_entries(node_ids)], user_id)

    def delete_of_account(self, user_id, before=None):
        return Counter({part.name: part.carry_out()
                        for part in self._of_account(user_id, before)})

    def delete_on_entries(self, node_ids, stay=False):
        return Counter({part.name: part.carry_out()
                        for part in self._on_entries(node_ids, stay)})

    def delete_of_entry(self, node, stays):
        """The nightly clean-up of one deleted entry; with *stays* its row
        is kept as a placeholder."""
        parts = self._on_entries([node.id], stays)
        _stop_at_shared(parts, node.human_owner_id or node.user_id)
        for part in parts:
            part.carry_out()
        if stays:
            self.empty_words("node", [node.id])

    def empty_words(self, name, ids):
        """On the rows *ids* of a table the models know, which stay."""
        for table in self.tables:
            words = {c: None if c.nullable else "" for c in table.columns
                     if not _known(name, c.name) and _holds_words(c)}
            if table.name == name and words:
                db.session.execute(table.update().values(words).where(
                    table.columns.id.in_(ids)))

    def of_people(self):
        """The kept tables whose rows are one account's each."""
        return [t for t in self.tables
                if "id" in t.columns and any(map(_says_whose, t.columns))]
