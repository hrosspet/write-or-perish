"""CLI for the pool of public people that introductions are looked for in
(INTRODUCTIONS_V1; utils/public_people.py). Works whatever the switch
says. Import and status print counts only: never a name, a handle or a
fact.

    flask introductions-pool import FILE
        puts the rows of a build (backend/scripts/public_people.py build,
        run on another machine) into the pool, one JSON object per line.
        A person who asked to be left out stays out. Then drops the facts
        whose post the server's copy of the Community Archive export no
        longer holds; without a copy it says that nothing was looked up.
    flask introductions-pool status
        how many people and facts there are, how many were left out, and
        how old the build is.
    flask introductions-pool left-out
        who is left out, one per line: the day, the public X handle, why,
        and the introduction whose page asked for it. "asked_on_page" is
        whoever held that page's link.
    flask introductions-pool include HANDLE
        lifts one wrong exclusion. The person's facts come back with the
        next import; what was deleted for a user does not.
"""
import json

import click
from flask.cli import with_appcontext


@click.group("introductions-pool")
def introductions_pool_group():
    """The pool of public people for introductions."""


@introductions_pool_group.command("import")
@click.argument("file", type=click.File("r", encoding="utf-8"))
@with_appcontext
def import_command(file):
    """Import a build's JSONL FILE into the pool."""
    from backend.utils import public_people as pool
    rows = []
    for number, line in enumerate(file, 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            raise click.ClickException(
                f"line {number} is not JSON; nothing was imported")
    counts = pool.import_rows(rows)
    click.echo(f"New: {counts['new']}. Updated: {counts['updated']}. "
               f"Emptied by this build: {counts['cleared']}. "
               f"Left out for good by this build: {counts['left_out']}. "
               f"Already left out: {counts['excluded']}. "
               f"Skipped: {counts['skipped']}.")
    gone = pool.refresh_pool()
    if gone is None:
        click.echo("No copy of the archive's export here: the posts were "
                   "not looked up.")
    else:
        click.echo(f"Facts dropped because their post is gone: {gone}.")


@introductions_pool_group.command("status")
@with_appcontext
def status_command():
    """Print the pool's counts."""
    from backend.models import PublicPerson
    from backend.utils import public_people as pool
    people = pool.pool_query().all()
    out = PublicPerson.query.filter(PublicPerson.excluded_at.isnot(None))
    asked = out.filter(PublicPerson.excluded_why == "asked_on_page").count()
    built = [p.built_at for p in people if p.built_at]
    click.echo(f"People a search can read: {len(people)}")
    click.echo(f"Facts: {sum(len(p.facts) for p in people)}")
    click.echo(f"Without enough facts: "
               f"{PublicPerson.query.count() - len(people) - out.count()}")
    click.echo(f"Left out: {out.count()} (asked on a page: {asked})")
    if built:
        click.echo(f"Imported: {min(built):%Y-%m-%d} to "
                   f"{max(built):%Y-%m-%d}")


@introductions_pool_group.command("left-out")
@with_appcontext
def left_out_command():
    """List the people who are left out, newest first."""
    from backend.models import PublicPerson
    for person in (PublicPerson.query
                   .filter(PublicPerson.excluded_at.isnot(None))
                   .order_by(PublicPerson.excluded_at.desc())):
        page = (f"  introduction {person.excluded_introduction_id}"
                if person.excluded_introduction_id else "")
        click.echo(f"{person.excluded_at:%Y-%m-%d}  @{person.handle}  "
                   f"{person.excluded_why or ''}{page}")


@introductions_pool_group.command("include")
@click.argument("handle")
@with_appcontext
def include_command(handle):
    """Lift the exclusion of HANDLE (their public X handle)."""
    from backend.extensions import db
    from backend.models import PublicPerson
    from backend.utils import public_people as pool
    handle = handle.strip().lstrip("@")
    people = PublicPerson.query.filter(
        db.func.lower(PublicPerson.handle) == handle.lower(),
        PublicPerson.excluded_at.isnot(None)).all()
    if len(people) != 1:
        raise click.ClickException(
            f"{len(people)} people with this handle are left out; nothing "
            "was changed")
    pool.include(people[0])
    db.session.commit()
    click.echo("Included again. Their facts come back with the next import.")
