"""A deploy's automatic migration never deletes a table or a column
(backend/utils/migrations_keep_data.py), the way it would after a change
was taken back. Alembic compares a real database here, with the settings
create_app gives it.
"""
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from alembic.autogenerate import produce_migrations, render_python_code
from alembic.migration import MigrationContext

from backend.tests.test_sign_in_links import real_app  # noqa: F401
from backend.utils import migrations_keep_data
from backend.utils.migrations_keep_data import options


def _account(metadata, *columns):
    return sa.Table(
        "user", metadata, sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(64)), *columns)


def _migration(before, after, monkeypatch=None):
    """The code of the migration that brings a database made from the
    models *before* to the models *after*."""
    with sa.create_engine("sqlite://").connect() as conn:
        if monkeypatch:
            monkeypatch.setattr(migrations_keep_data, "db", SimpleNamespace(
                session=SimpleNamespace(connection=lambda: conn)))
        before.create_all(conn)
        context = MigrationContext.configure(
            conn, opts={"render_as_batch": True, **options(after)})
        return render_python_code(
            produce_migrations(context, after).upgrade_ops,
            render_as_batch=True)


def _newer(points_at_letter=True):
    """A release's additions: a table with people's entries, a column
    that points at it, one with a default, an index on a new column."""
    models = sa.MetaData()
    sa.Table("letter", models, sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("account_id", sa.ForeignKey("user.id"),
                       nullable=False),
             sa.Column("content", sa.Text, nullable=False),
             sa.Index("ix_letter_account_id", "account_id"))
    _account(models, *[sa.Column("letter_id", sa.ForeignKey(
                 "letter.id", name="fk_account_letter", use_alter=True))
                       ][:points_at_letter],
             sa.Column("hidden", sa.Boolean, nullable=False,
                       server_default=sa.text("false")),
             sa.Column("send_key", sa.String(64)),
             sa.Index("uq_account_name_send_key", "name", "send_key",
                      unique=True))
    return models


def _older():
    models = sa.MetaData()
    _account(models)
    return models


def test_what_a_release_added_stays_after_it_is_taken_back(
        monkeypatch, capsys):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    assert "drop_" not in _migration(_newer(), _older())
    # deploy.sh prints these names.
    assert sorted(capsys.readouterr().out.splitlines()) == [
        f"Kept in the database: {name}" for name in (
            "letter", "user.hidden", "user.letter_id", "user.send_key")]


def test_a_kept_table_no_deletion_reaches_is_named_as_that(
        monkeypatch, capsys):
    """utils/kept_rows.py finds a person's rows by what they point at."""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = sa.MetaData()
    for name, *columns in (
            ("user",), ("node",),
            ("errand", sa.Column("who", sa.ForeignKey("user.id"))),
            ("letter", sa.Column("user_id", sa.Integer)),
            ("mark", sa.Column("node_id", sa.ForeignKey("node.id"))),
            ("version", sa.Column("number", sa.Integer))):
        sa.Table(name, before,
                 sa.Column("id", sa.Integer, primary_key=True), *columns)
    after = sa.MetaData()
    for name in ("user", "node"):
        sa.Table(name, after, sa.Column("id", sa.Integer, primary_key=True))
    assert "drop_" not in _migration(before, after)
    assert sorted(capsys.readouterr().out.splitlines()) == [
        "Kept in the database: errand", "Kept in the database: letter",
        "Kept in the database: mark",
        "Kept in the database: version (names no account and no entry: "
        "no deletion reaches it)"]


def test_when_the_change_comes_back_there_is_nothing_to_do(monkeypatch):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    assert "op." not in _migration(_newer(), _newer())


def test_what_the_models_add_is_added_as_before(monkeypatch, capsys):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    models = _older()
    models.tables["user"].append_column(sa.Column("motto", sa.Text))
    text = _migration(_newer(), models)
    assert "add_column(sa.Column('motto'" in text
    assert "drop_" not in text
    assert "user.hidden" in capsys.readouterr().out


def test_an_index_on_a_known_column_goes_as_before(monkeypatch, capsys):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = _older()
    sa.Index("ix_account_name", before.tables["user"].c.name)
    text = _migration(before, _older())
    assert "drop_index" in text and "ix_account_name" in text
    assert "drop_column" not in text
    assert capsys.readouterr().out == ""


def test_an_index_with_a_kept_column_in_its_condition_stays(monkeypatch):
    """Taking it away would stop the services for nothing. (Only on
    Postgres does alembic read the condition.)"""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    compared = options(_older())["include_object"]
    table = _newer().tables["user"]
    for column, stays in (("send_key", True), ("name", False)):
        index = sa.Index("ix", table.c.name,
                         postgresql_where=sa.text(f"{column} IS NOT NULL"))
        assert compared(index, "ix", "index", True, None) is not stays


def test_the_word_deletes_what_it_names_and_nothing_else(
        monkeypatch, capsys):
    monkeypatch.setenv("MAY_DELETE", "user.send_key user.other")
    text = _migration(_newer(), _older())
    assert "drop_column('send_key')" in text
    assert "uq_account_name_send_key" in text
    assert "drop_table" not in text
    assert "hidden" not in text and "letter_id" not in text
    assert "user.send_key" not in capsys.readouterr().out


def test_a_table_is_deleted_after_what_points_at_it(monkeypatch):
    """Not with it: alembic would write the table first, and the database
    refuses that, after the services were stopped."""
    for word in ("letter", "letter user.letter_id"):
        monkeypatch.setenv("MAY_DELETE", word)
        with pytest.raises(RuntimeError, match=(
                r"^Refused: letter can't be deleted while user\.letter_id "
                r"points at it: delete that first, in a deploy of its own")):
            _migration(_newer(), _older(), monkeypatch)
    monkeypatch.setenv("MAY_DELETE", "user.letter_id")
    text = _migration(_newer(), _older(), monkeypatch)
    assert "drop_column('letter_id')" in text and "drop_table" not in text
    monkeypatch.setenv("MAY_DELETE", "letter")
    text = _migration(_newer(points_at_letter=False), _older(), monkeypatch)
    assert "drop_table('letter')" in text and "drop_column" not in text


def test_of_two_tables_the_one_that_points_at_the_other_goes_first(
        monkeypatch):
    """Named by itself: of a table the models don't know, no single column
    can be deleted."""
    before = _newer(points_at_letter=False)
    sa.Table("page", before, sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("letter_id", sa.ForeignKey("letter.id")))
    monkeypatch.setenv("MAY_DELETE", "letter page")
    with pytest.raises(RuntimeError, match=(
            r"^Refused: letter can't be deleted while page points at it")):
        _migration(before, _older(), monkeypatch)
    monkeypatch.setenv("MAY_DELETE", "page")
    text = _migration(before, _older(), monkeypatch)
    assert "drop_table('page')" in text and "'letter'" not in text


def test_a_column_that_would_block_every_new_row_ends_the_migration(
        monkeypatch):
    """Without a default, the older code could save nothing in the table
    any more: neither kept nor deleted without the word."""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = sa.MetaData()
    _account(before, sa.Column("kind", sa.String(8), nullable=False))
    with pytest.raises(RuntimeError, match=r"^Refused: user\.kind "):
        _migration(before, _older())
    monkeypatch.setenv("MAY_DELETE", "user.kind")
    assert "drop_column('kind')" in _migration(before, _older())


@pytest.mark.parametrize("nullable", [False, True])
def test_a_unique_pair_that_would_refuse_the_second_row_goes(
        monkeypatch, nullable):
    """The kept column always has its default, so the pair is the same in
    every row the older code saves for one name."""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = sa.MetaData()
    _account(before, sa.Column("kind", sa.String(8), nullable=nullable,
                               server_default="post"),
             sa.Index("uq_account_name_kind", "name", "kind", unique=True))
    text = _migration(before, _older())
    assert "drop_index" in text and "uq_account_name_kind" in text
    assert "drop_column" not in text


@pytest.mark.parametrize("old, new, change", [
    (sa.String(64), sa.String(32), "kept"),
    (sa.Text(), sa.String(64), "kept"),
    (sa.BigInteger(), sa.Integer(), "kept"),
    (sa.String(32), sa.String(64), "made"),
    (sa.String(64), sa.Text(), "made"),
    (sa.Integer(), sa.BigInteger(), "made"),
    (sa.Integer(), sa.SmallInteger(), "kept"),
    (sa.DateTime(), sa.Date(), "refused"),
    (sa.Float(), sa.Integer(), "refused"),
])
def test_a_column_is_never_made_narrower(monkeypatch, capsys, old, new,
                                         change):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before, after = sa.MetaData(), sa.MetaData()
    _account(before, sa.Column("held", old))
    _account(after, sa.Column("held", new))
    if change == "refused":
        with pytest.raises(RuntimeError, match=r"^Refused: user\.held "):
            _migration(before, after)
    else:
        assert ("alter_column" in _migration(before, after)) == (
            change == "made")
    assert ("user.held" in capsys.readouterr().out) == (change == "kept")
    # The word lets every one of them through.
    monkeypatch.setenv("MAY_DELETE", "user.held")
    assert "alter_column('held'" in _migration(before, after)


def test_the_app_gives_flask_migrate_these_answers(real_app):  # noqa: F811
    given = real_app.extensions["migrate"].configure_args
    assert given["include_object"].__module__ == options.__module__
    assert given["compare_type"].__module__ == options.__module__
