"""A deploy's automatic migration never deletes.

deploy.sh lets ``flask db migrate`` write a migration from the difference
between backend/models.py and the database, and applies it in the same
run; nobody reads it in between. After a change is taken back, that
difference is the tables and columns the change had added, and the
migration would delete them with everything people wrote in them since.

So what the database has and the models don't know stays as it is: a
table, a column, and the indexes and constraints on such a column. An
older version of the code runs on it: a column that a release adds to a
table with rows in it can be empty or has a default. Deleting an account
or its content reaches what was kept (utils/kept_rows.py). A column the
models want shorter keeps its length. Everything else is compared as
before.

Three things end ``flask db migrate``, and with it the deploy, before
anything is stopped or changed:

* A removed column that must have a value and has no default in the
  database: kept, it would let nothing be saved in its table any more.
* A column whose type becomes another one (a fraction a whole number, a
  time a date), which may lose a part of every value.
* A table that is to be deleted (below) while anything points at it, also
  something that is to be deleted with it: alembic writes the tables first,
  in any order, the database refuses that, and by then the services are
  stopped.

Deleting on purpose, for one deploy, on the server, with the names the
deploy printed:

    MAY_DELETE="user.description old_table" bash deploy.sh

(docs/RUNBOOKS.md, "Deleting a column or a table".)

``create_app`` hands ``options`` to Migrate, and migrations/env.py passes
them on to alembic. That file is not in git: whether it did, deploy.sh sees
in the migration that was written (``deletes_unasked``).
"""
import os
import re

from sqlalchemy import (
    BigInteger, Integer, SmallInteger, String, UniqueConstraint, inspect)

from backend.extensions import db

# deploy.sh reads the lines that begin with these.
KEPT = "Kept in the database: "
REFUSED = "Refused: "


def _word_given(name):
    return name in os.environ.get("MAY_DELETE", "").split()


def _keep(name):
    print(f"{KEPT}{name}", flush=True)
    return False


def _characters(text_type):
    return text_type.length or float("inf")


def _bytes(number_type):
    if isinstance(number_type, SmallInteger):
        return 2
    return 8 if isinstance(number_type, BigInteger) else 4


def _type_kept(context, in_database, in_models, old, new):
    """Alembic's compare_type: False leaves the column's type as it is,
    None compares it as before."""
    name = f"{in_database.table.name}.{in_database.name}"
    if _word_given(name) or not context.impl.compare_type(
            in_database, in_models):
        return None
    for family, size in ((String, _characters), (Integer, _bytes)):
        if isinstance(old, family) and isinstance(new, family):
            return None if size(new) >= size(old) else _keep(name)
    raise RuntimeError(
        f"{REFUSED}{name} would change from {old!r} to {new!r}, and its "
        f"values with it.")


def _refuse_while_pointed_at(table, models):
    """Raise when anything points at *table*: a column of a table that the
    models know, or a whole table that they don't."""
    points = sorted({
        f"{other}.{column}" if other in models else other
        for (_, other), keys in inspect(
            db.session.connection()).get_multi_foreign_keys().items()
        for key in keys if key["referred_table"] == table != other
        for column in key["constrained_columns"]})
    if points:
        raise RuntimeError(
            f"{REFUSED}{table} can't be deleted while {', '.join(points)} "
            f"points at it: delete that first, in a deploy of its own.")


def _uses_kept(item, models):
    """Whether an index or a constraint uses a column that is kept, by
    itself or in its condition, and so stays as well. One that allows a
    value only once stays only when a kept column in it is empty in every
    row the older code saves: empty values are never the same. Another one
    could refuse its second row."""
    if models is None:
        return False    # It goes with its table.
    kept = [c for c in item.table.columns if c.name not in models.columns
            and not _word_given(f"{item.table.name}.{c.name}")]
    if getattr(item, "unique", False) or isinstance(item, UniqueConstraint):
        return any(c.nullable and c.server_default is None
                   and c.name in item.columns for c in kept)
    used = re.findall(r"\w+", " ".join(map(str, (
        *item.columns, *getattr(item, "expressions", ()),
        item.dialect_options["postgresql"].get("where")))))
    return any(c.name in used for c in kept)


def options(metadata):
    """Alembic's answers for ``Migrate``: what is compared, and which
    types may change."""

    def compared(item, name, kind, in_database, counterpart):
        """Alembic's include_object: False leaves *item* as it is."""
        if not in_database or counterpart is not None:
            return True
        if kind == "table":
            if _word_given(name):
                _refuse_while_pointed_at(name, metadata.tables)
                return True
            if "user_id" in item.columns or {"user", "node"} & {
                    key.target_fullname.split(".")[0]
                    for key in item.foreign_keys}:
                return _keep(name)
            return _keep(f"{name} (names no account and no entry: "
                         f"no deletion reaches it)")
        table = item.table.name
        if kind == "column":
            column = f"{table}.{name}"
            if _word_given(column):
                return True
            if not item.nullable and item.server_default is None:
                raise RuntimeError(
                    f"{REFUSED}{column} is no longer in the models, but "
                    f"every row must have a value in it: kept, it would "
                    f"let nothing be saved in {table}.")
            return _keep(column)
        return not _uses_kept(item, metadata.tables.get(table))

    return {"include_object": compared, "compare_type": _type_kept}
