"""CLI: External references on for the accounts that exist, once
(backend/utils/external_references_on.py).

    flask external-references-on
        how many accounts would get External references on, by group (AI
        usage None, kept to one provider, nobody has used it, others),
        how many are left off because their person turned the switch off,
        and what the search sweep and the nightly digest would then read
        (counts only). Changes nothing.
    flask external-references-on --apply
        switches them on, committing in batches. Safe to stop and to run
        again; a run after it switches on nothing more.

No model or embedding call is made by the command.
"""
import click
from flask.cli import with_appcontext

from backend.utils import external_references_on as refs_on


@click.command("external-references-on")
@click.option("--apply", "apply_", is_flag=True,
              help="Switch the accounts on; without it, only count.")
@click.option("--batch-size", type=click.IntRange(min=1),
              default=refs_on.BATCH_SIZE, show_default=True,
              help="Accounts read, and switched on, per commit.")
@with_appcontext
def external_references_on_command(apply_, batch_size):
    """Turn External references on for the accounts that exist (Peter,
    2026-12-11), except AI and system accounts and accounts whose person
    turned the switch off. Prints counts only. Shows what it would do
    unless --apply is given."""
    from backend.extensions import db
    try:
        report = refs_on.run(apply=apply_, batch_size=batch_size)
    except Exception as e:  # noqa: BLE001
        db.session.rollback()
        # A database error's text can quote the values of its statement,
        # so only the type is shown.
        done = ("Batches committed before it stay; run the command again "
                "to finish." if apply_ else "Nothing changed.")
        raise click.ClickException(f"Stopped by {type(e).__name__}. {done}")
    for line in refs_on.report_lines(report):
        click.echo(line)
