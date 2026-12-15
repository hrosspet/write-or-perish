"""CLI for the check of the locked packages against published advisories
(backend/utils/dependency_check.py).

    flask dependency-check
        looks the server's Python lock (backend/requirements.lock.txt) and
        the web app's lock (frontend/package-lock.json) up in the OSV
        advisory database now and prints what it finds, with the command
        that updates each package; for the web app's build tooling, one
        line with the count of its advisories. Sends no email and changes
        nothing. Right after a deploy, it shows what the daily check will
        report.
    flask dependency-check --lock backend/requirements-dev.lock.txt
        the same with another Python lock file (the dev lock: the test
        tools)
    flask dependency-check --build-tooling
        also lists the web app's build tooling packages that have
        advisories, one line each with the advisory ids (no details are
        read for them)
"""
import time
from pathlib import Path

import click
from flask import current_app
from flask.cli import with_appcontext

from backend.utils import dependency_check as dc
from backend.utils import npm_lock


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
    count = len(state["findings"]) + len(state["web_findings"])
    if not count:
        return f"its last email ({when}) said the earlier findings were gone"
    return f"its last email ({when}) listed {count} advisory finding(s)"


def _part_text(state, part, now):
    """The last successful lookup of *part*, and whether the admin is
    being told that it does not run."""
    last = state[dc.state_field(part, "last_success_at")]
    first = state[dc.state_field(part, "first_run_at")]
    if last:
        text = f"last successful lookup {_when(last)}"
    elif first:
        text = f"no successful lookup since its first run ({_when(first)})"
    else:
        text = "no successful lookup recorded"
    since = dc.working_since(state, part)
    if since and now - since > dc.STALE_AFTER_SECONDS:
        days = int(dc.STALE_AFTER_SECONDS // (24 * 3600))
        text += (f", more than {days} days ago: the admin gets an email "
                 f"once a week until it runs again")
    return text


def daily_check_line(config, now=None):
    """One line on the daily check here: off, not run, or on with the
    time of each part's last successful lookup and the state of its last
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
    python = _part_text(state, dc.PYTHON, now)
    web = _part_text(state, dc.WEB, now)
    if python == web:
        line = f"Daily check: on; {python}"
    else:
        line = (f"Daily check: on; Python packages: {python}; web app "
                f"packages: {web}")
    if state["last_success_at"] or state["web_last_success_at"]:
        line += f"; {_findings_text(state)}"
    return line + "."


def _print_findings(findings, what, echo):
    if not findings:
        echo(f"{what}: no published advisories in the OSV database.")
        return
    echo(f"{what}: published advisories for {len(findings)} package(s):")
    for finding in findings:
        echo("")
        for i, text in enumerate(dc.describe_finding(finding)):
            echo(("  " if i else "- ") + text)


def _print_python(path, http, echo):
    """The Python part; returns (findings, the failure or "")."""
    echo("Python packages")
    try:
        entries, skipped, findings = dc.lookup_now(path, http)
    except OSError as exc:
        failure = (f"{_relative(path)} could not be read "
                   f"({type(exc).__name__}).")
        echo(failure)
        return [], failure
    except dc.LookupFailed as exc:
        failure = f"The OSV lookup failed ({exc})."
        echo(failure)
        return [], failure
    line = f"Checked {len(entries)} packages of {_relative(path)}"
    if skipped:
        line += (f" ({len(skipped)} left out, not installed on Linux: "
                 f"{', '.join(skipped)})")
    echo(line + ".")
    _print_findings(findings, "Python packages", echo)
    return findings, ""


def _print_build_tooling(build_hits, echo):
    """The build tooling's findings, one line each, without details."""
    for (name, version), ids in sorted(build_hits.items()):
        echo(f"  {name} {version}: {', '.join(ids)}")


def _print_web(http, echo, package_path=None, lock_path=None,
               build_tooling=False):
    """The web app's part; returns (findings, the failure or "")."""
    echo("Web app packages")
    try:
        web_lock, findings, build_hits = dc.lookup_web_now(
            package_path, lock_path, http)
    except npm_lock.UnreadableLock as exc:
        failure = f"{exc}."
        echo(failure)
        return [], failure
    except dc.LookupFailed as exc:
        failure = f"The OSV lookup failed ({exc})."
        echo(failure)
        return [], failure
    echo(f"Checked {len(web_lock.shipped)} packages that ship to browsers "
         f"and {len(web_lock.build)} of the build tooling, of "
         f"frontend/package-lock.json.")
    _print_findings(findings, "Packages that ship to browsers", echo)
    echo(dc.build_tooling_line(len(web_lock.build), build_hits))
    if build_tooling:
        _print_build_tooling(build_hits, echo)
    return findings, ""


def print_report(lock_path=None, http=None, echo=click.echo,
                 web_package_path=None, web_lock_path=None,
                 build_tooling=False):
    """Both parts, then the daily check's line; with *build_tooling* the
    build tooling's findings too, one line each. Raises ClickException
    (after printing the rest) when a part could not be looked up."""
    path = _lock_path(lock_path)
    python, python_failure = _print_python(path, http, echo)
    echo("")
    web, web_failure = _print_web(http, echo, web_package_path,
                                  web_lock_path, build_tooling)
    if python or web:
        echo("")
        echo(f"What to do: {dc.RUNBOOK}.")
    echo("")
    echo(daily_check_line(current_app.config))
    failures = [f"{label}: {text}" for label, text in (
        ("Python packages", python_failure),
        ("Web app packages", web_failure)) if text]
    if failures:
        raise click.ClickException(" ".join(failures))
    return python + web


@click.command("dependency-check")
@click.option("--lock", "lock_path", default=None,
              help="The Python lock file to check (default: "
                   "backend/requirements.lock.txt, the server's). The web "
                   "app's lock is always frontend/package-lock.json.")
@click.option("--build-tooling", is_flag=True, default=False,
              help="Also list the web app's build tooling packages that "
                   "have advisories, with the advisory ids (by default one "
                   "line with their count).")
@with_appcontext
def dependency_check_command(lock_path, build_tooling):
    """Look the locked Python packages and the web app's locked packages
    up in the OSV advisory database now and print what it finds. Sends no
    email and changes nothing."""
    print_report(lock_path, build_tooling=build_tooling)
