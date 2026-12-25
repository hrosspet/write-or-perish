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

Two changes end ``flask db migrate``, and with it the deploy, before
anything is stopped or changed:

* A removed column that must have a value and has no default in the
  database: kept, it would let nothing be saved in its table any more.
* A column whose type becomes another one (a fraction a whole number, a
  time a date), which may lose a part of every value.

Deleting on purpose, for one deploy, on the server, with the names the
deploy printed:

    MAY_DELETE="user.description old_table" bash deploy.sh

(docs/RUNBOOKS.md, "Deleting a column or a table".)

``create_app`` hands ``options`` to Migrate, and migrations/env.py passes
them on to alembic.
"""
import os

from sqlalchemy import (
    BigInteger, Integer, SmallInteger, String, UniqueConstraint)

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


def options(metadata):
    """Alembic's answers for ``Migrate``: what is compared, and which
    types may change."""

    def compared(item, name, kind, in_database, counterpart):
        """Alembic's include_object: False leaves *item* as it is."""
        if not in_database or counterpart is not None:
            return True
        if kind == "table":
            if _word_given(name):
                return True
            owners = {key.target_fullname.split(".")[0]
                      for key in item.foreign_keys}
            if owners & {"user", "node"} or "user_id" in item.columns:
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
        # An index or a constraint. It goes with a table that goes, and on
        # columns the models know it is compared as before. One on a kept
        # column stays with it, unless it allows a value only once and the
        # column always has one (its default): there the second new row
        # would be refused.
        if table not in metadata.tables:
            return True
        kept = [c for c in item.columns
                if c.name not in metadata.tables[table].columns
                and not _word_given(f"{table}.{c.name}")]
        once = getattr(item, "unique", False) or isinstance(
            item, UniqueConstraint)
        return not kept or (once and not any(c.nullable for c in kept))

    return {"include_object": compared, "compare_type": _type_kept}
