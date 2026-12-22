"""CLI for the books of Alchemical Mode (A.230,
backend/utils/alchemy_import.py).

    flask alchemy-import-source <folder>
        reads a book's folder (source.json, locks.json, notes.md,
        warnings.md, passages.jsonl; docs/ALCHEMICAL-MODE.md), checks it
        and says what an import would do; changes nothing.
    flask alchemy-import-source <folder> --apply
        imports it, or replaces the book of the same slug, in one
        transaction.

It prints counts, sizes, line numbers and keys, never the book's text.
"""
import click
from flask.cli import with_appcontext

from backend.utils import alchemy_import


@click.command("alchemy-import-source")
@click.argument("folder", type=click.Path(exists=True, file_okay=False))
@click.option("--apply", "apply_", is_flag=True,
              help="Import it; without it, only say what would change.")
@with_appcontext
def alchemy_import_source_command(folder, apply_):
    """Import a book for Alchemical Mode from FOLDER, or replace the one of
    the same slug. Shows what it would do unless --apply is given."""
    from backend.extensions import db
    try:
        source, passages = alchemy_import.read_folder(folder)
        report = alchemy_import.store(source, passages)
        lines = list(alchemy_import.report_lines(report, passages, apply_))
        if apply_:
            db.session.commit()
        else:
            db.session.rollback()
    except alchemy_import.ImportRefused as e:
        db.session.rollback()
        shown = e.problems[:alchemy_import.PROBLEMS_SHOWN]
        if len(e.problems) > len(shown):
            shown.append(f"and {len(e.problems) - len(shown)} more")
        raise click.ClickException(
            "Not imported.\n  " + "\n  ".join(shown))
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        # A database error's own text shows the statement's values.
        raise click.ClickException(
            f"Stopped by {type(e).__name__}. Nothing changed.")
    for line in lines:
        click.echo(line)
