"""CLI: the look back at a year, made before anybody asks for it
(YEAR_V1, A.232; backend/utils/year_ahead.py; docs/YOUR-YEAR.md).

    flask make-years 2026 --look
        how many people would get one now, how many when they next open
        Loore, who is left out and why (counts only). For each year its
        size as the person's model counts it, and about what it costs made
        in advance and made on the button. Changes nothing, opens no entry,
        asks no model.
    flask make-years 2026
        makes them in the background queue, one after the other, for the
        people who wrote something in the last 30 days. COSTS MONEY. Safe
        to give again at any time: nobody gets a second one, and a run
        that goes on ends after the person it is at.
"""
import click
from flask.cli import with_appcontext

from backend.utils import year_ahead


def _dollars(years):
    return f"about ${sum(y['ahead'] for y in years) / 1e6:.2f}"


def _people(n):
    return "1 person" if n == 1 else f"{n} people"


@click.command("make-years")
@click.argument("year", type=click.IntRange(2000, 2100))
@click.option("--look", is_flag=True,
              help="Only count the people and estimate the cost.")
@with_appcontext
def make_years_command(year, look):
    """Make the look back at YEAR for the people who wrote something in
    the last 30 days, have a whole year in Loore and no look back on it
    yet. Prints counts only."""
    if year_ahead.switched_off():
        raise click.ClickException(
            "YEAR_V1 is off, or PROFILE_UPDATES_PAUSED is on. Nothing "
            "starts.")
    report = year_ahead.look(year)
    now, later = report["command"], report["on_opening"]
    days = year_ahead.WROTE_WITHIN.days
    click.echo(f"Wrote in the last {days} days: {_people(len(now))}, "
               f"{_dollars(now)}.")
    click.echo(f"When they next open Loore: {_people(len(later))}, "
               f"{_dollars(later)}.")
    if look:
        for y in sorted(now + later, key=lambda y: -y["tokens"]):
            click.echo(f"  {y['tokens']:>9,} tokens: "
                       f"${y['ahead'] / 1e6:.2f} in advance, "
                       f"${y['button'] / 1e6:.2f} on the button")
    if report["not_over"]:
        click.echo(f"Of these, {year} is not over yet for "
                   f"{_people(report['not_over'])}: theirs is made when "
                   "they open Loore after it, or by this command then.")
    for why, count in sorted(report["left"].items()):
        click.echo(f"Left out: {count} ({year_ahead.WHY[why]}).")
    if look:
        click.echo("Only looked: nothing was started.")
        return
    if not now:
        click.echo("Nobody to make one for now.")
        return
    year_ahead.start_command(year)
    click.echo("Started in the background queue, one after the other.")
