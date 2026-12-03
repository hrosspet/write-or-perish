"""CLI for the check of the locked Python packages against published
advisories (backend/utils/dependency_check.py).

    flask dependency-check
        looks the server's lock (backend/requirements.lock.txt) up in the
        OSV advisory database now and prints what it finds, with the
        command that updates each package; sends no email and changes
        nothing. Right after a deploy, it shows what the daily check
        will report.
    flask dependency-check --lock backend/requirements-dev.lock.txt
        the same for another lock file (the dev lock: the test tools)
"""
import time
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext

from backend.utils import dependency_check as dc


def _lock_path(value):
    """*value* as given, or relative to the repository's root."""
    if value is None:
        return dc.SERVER_LOCK
    path = Path(value)
    if path.exists() or path.is_absolute():
        return path
    return dc.REPO_DIR / path


def _relative(path):
    try:
        return str(Path(path).resolve().relative_to(dc.REPO_DIR))
    except ValueError:
        return str(path)


def _when(timestamp):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(timestamp))


def _findings_text(state):
    if not state["emailed_at"]:
        return "it has found nothing so far"
    when = _when(state["emailed_at"])
    count = len(state["findings"])
    if not count:
        return f"its last email ({when}) said the earlier findings were gone"
    return f"its last email ({when}) listed {count} advisory finding(s)"


def daily_check_line(config, now=None):
    """One line on the daily check here: off, not run, or on with the
    time of its last successful lookup and the state of its last
    email."""
    if not dc.enabled(config):
        return "Daily check: off (DEPENDENCY_CHECK_ENABLED=false)."
    if not dc.runs_here(config):
        return ("Daily check: does not run here (it runs on the production "
                "deployment, with SPEND_ALERT_EMAIL set).")
    state = dc.load_state(config)
    if state is None:
        return ("Daily check: on; it has not run since Redis was last "
                "emptied, or not yet.")
    now = time.time() if now is None else now
    if state["last_success_at"]:
        line = (f"Daily check: on; last successful lookup "
                f"{_when(state['last_success_at'])}")
    elif state["first_run_at"]:
        line = (f"Daily check: on; no successful lookup since its first run "
                f"({_when(state['first_run_at'])})")
    else:
        line = "Daily check: on; no successful lookup recorded"
    since = dc.working_since(state)
    if since and now - since > dc.STALE_AFTER_SECONDS:
        days = int(dc.STALE_AFTER_SECONDS // (24 * 3600))
        line += (f", more than {days} days ago: the admin gets an email "
                 f"once a week until it runs again")
    if state["last_success_at"]:
        line += f"; {_findings_text(state)}"
    return line + "."


def print_report(lock_path=None, http=None, echo=click.echo):
    path = _lock_path(lock_path)
    try:
        entries, skipped, findings = dc.lookup_now(path, http)
    except OSError as exc:
        echo(daily_check_line(current_app.config))
        raise click.ClickException(
            f"{_relative(path)} could not be read ({type(exc).__name__}).")
    except dc.LookupFailed as exc:
        echo(daily_check_line(current_app.config))
        raise click.ClickException(f"The OSV lookup failed ({exc}).")
    line = f"Checked {len(entries)} packages of {_relative(path)}"
    if skipped:
        line += (f" ({len(skipped)} left out, not installed on Linux: "
                 f"{', '.join(skipped)})")
    echo(line + ".")
    if not findings:
        echo("No published advisories in the OSV database.")
    else:
        echo(f"Published advisories for {len(findings)} package(s):")
        for finding in findings:
            echo("")
            for i, text in enumerate(dc.describe_finding(finding)):
                echo(("  " if i else "- ") + text)
        echo("")
        echo(f"What to do: {dc.RUNBOOK}.")
    echo("")
    echo(daily_check_line(current_app.config))
    return findings


@click.command("dependency-check")
@click.option("--lock", "lock_path", default=None,
              help="The lock file to check (default: "
                   "backend/requirements.lock.txt, the server's).")
@with_appcontext
def dependency_check_command(lock_path):
    """Look the locked Python packages up in the OSV advisory database
    now and print what it finds. Sends no email and changes nothing."""
    print_report(lock_path)
