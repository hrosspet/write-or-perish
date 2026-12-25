"""A deploy's automatic migration never deletes a table or a column
(backend/utils/migrations_keep_data.py), the way it would after a change
was taken back. Alembic compares a real database here, with the settings
create_app gives it.
"""
import pytest
import sqlalchemy as sa
from alembic.autogenerate import produce_migrations, render_python_code
from alembic.migration import MigrationContext

from backend.tests.test_sign_in_links import real_app  # noqa: F401
from backend.utils.migrations_keep_data import options


def _account(metadata, *columns):
    return sa.Table(
        "account", metadata, sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", sa.String(64)), *columns)


def _migration(before, after):
    """The code of the migration that brings a database made from the
    models *before* to the models *after*."""
    with sa.create_engine("sqlite://").connect() as conn:
        before.create_all(conn)
        context = MigrationContext.configure(
            conn, opts={"render_as_batch": True, **options(after)})
        return render_python_code(
            produce_migrations(context, after).upgrade_ops,
            render_as_batch=True)


def _newer():
    """A release's additions: a table with people's entries, a column
    that points at it, one with a default, an index on a new column."""
    models = sa.MetaData()
    sa.Table("letter", models, sa.Column("id", sa.Integer, primary_key=True),
             sa.Column("account_id", sa.ForeignKey("account.id"),
                       nullable=False),
             sa.Column("content", sa.Text, nullable=False),
             sa.Index("ix_letter_account_id", "account_id"))
    _account(models, sa.Column("letter_id", sa.ForeignKey(
                 "letter.id", name="fk_account_letter", use_alter=True)),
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
            "account.hidden", "account.letter_id", "account.send_key",
            "letter")]


def test_when_the_change_comes_back_there_is_nothing_to_do(monkeypatch):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    assert "op." not in _migration(_newer(), _newer())


def test_what_the_models_add_is_added_as_before(monkeypatch, capsys):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    models = _older()
    models.tables["account"].append_column(sa.Column("motto", sa.Text))
    text = _migration(_newer(), models)
    assert "add_column(sa.Column('motto'" in text
    assert "drop_" not in text
    assert "account.hidden" in capsys.readouterr().out


def test_an_index_on_a_known_column_goes_as_before(monkeypatch, capsys):
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = _older()
    sa.Index("ix_account_name", before.tables["account"].c.name)
    text = _migration(before, _older())
    assert "drop_index" in text and "ix_account_name" in text
    assert "drop_column" not in text
    assert capsys.readouterr().out == ""


def test_the_word_deletes_what_it_names_and_nothing_else(
        monkeypatch, capsys):
    monkeypatch.setenv("MAY_DELETE", "account.send_key account.other")
    text = _migration(_newer(), _older())
    assert "drop_column('send_key')" in text
    assert "uq_account_name_send_key" in text
    assert "drop_table" not in text
    assert "hidden" not in text and "letter_id" not in text
    assert "account.send_key" not in capsys.readouterr().out


def test_the_word_deletes_a_table(monkeypatch):
    monkeypatch.setenv("MAY_DELETE", "letter account.letter_id")
    text = _migration(_newer(), _older())
    assert "drop_table('letter')" in text
    assert "drop_column('letter_id')" in text
    assert "hidden" not in text


def test_a_column_that_would_block_every_new_row_ends_the_migration(
        monkeypatch):
    """Without a default, the older code could save nothing in the table
    any more: neither kept nor deleted without the word."""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = sa.MetaData()
    _account(before, sa.Column("kind", sa.String(8), nullable=False))
    with pytest.raises(RuntimeError, match=r"^Refused: account\.kind "):
        _migration(before, _older())
    monkeypatch.setenv("MAY_DELETE", "account.kind")
    assert "drop_column('kind')" in _migration(before, _older())


def test_a_unique_pair_that_would_refuse_the_second_row_goes(monkeypatch):
    """The kept column always has its default, so the pair is the same in
    every row the older code saves for one name."""
    monkeypatch.delenv("MAY_DELETE", raising=False)
    before = sa.MetaData()
    _account(before, sa.Column("kind", sa.String(8), nullable=False,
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
        with pytest.raises(RuntimeError, match=r"^Refused: account\.held "):
            _migration(before, after)
    else:
        assert ("alter_column" in _migration(before, after)) == (
            change == "made")
    assert ("account.held" in capsys.readouterr().out) == (change == "kept")
    # The word lets every one of them through.
    monkeypatch.setenv("MAY_DELETE", "account.held")
    assert "alter_column('held'" in _migration(before, after)


def test_the_app_gives_flask_migrate_these_answers(real_app):  # noqa: F811
    given = real_app.extensions["migrate"].configure_args
    assert given["include_object"].__module__ == options.__module__
    assert given["compare_type"].__module__ == options.__module__
