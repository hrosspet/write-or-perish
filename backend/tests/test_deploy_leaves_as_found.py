"""A deploy that ends before its version runs leaves the server as it found
it: the version before runs, and its code lies on the disk.

Runs deploy.sh's own functions and its schema step in bash, in a repository
where the version before runs and the new one has been pulled; `flask`,
`sudo` and `systemctl` are shell functions.
"""
import os
import re
import subprocess
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy.sh"

_FAKES = """
sleep() { :; }
sudo() { "$@"; }
systemctl() {
    echo "$*" >> calls
    case "$1" in
        start) [ "$NO_START" = 1 ] || touch active ;;
        stop) rm -f active ;;
        is-active) [ -f active ] ;;
        *) return 1 ;;
    esac
}
python() { echo "ended: []"; }
flask() {
    case "$2" in
        migrate) return "$MIGRATE_EXIT" ;;
        heads) echo "bbbb2222 (head)" ;;
        current) echo "$AT" ;;
        upgrade) echo "$UPGRADE_SAYS"; return "$UPGRADE_EXIT" ;;
    esac
}
CELERY_WORKER_UNITS="interactive background"
"""


def _script():
    text = DEPLOY.read_text()
    parts = ["set -e", re.search(r"^LOG_FILE=.*$", text, re.M).group(0)]
    for fn in ("log", "error", "warn", "leave_as_found",
               "stop_services_for_upgrade", "upgrade_schema",
               "end_open_transactions"):
        parts.append(re.search(rf"^{fn}\(\) \{{\n.*?^\}}$", text,
                               re.M | re.S).group(0))
    parts += [_FAKES, "NEW_VERSION_RUNS=0", "SERVICES_STOPPED=0",
              re.search(r"^trap leave_as_found EXIT$", text, re.M).group(0),
              re.search(r'^log "Running database migrations\.\.\."$.*?'
                        r'skipping migrations"\nfi$', text,
                        re.M | re.S).group(0),
              "NEW_VERSION_RUNS=1", 'echo "the deploy went on"']
    return "\n".join(parts)


def _git(server, *args):
    return subprocess.run(
        ["git", "-c", "user.name=x", "-c", "user.email=x@example.org",
         *args], cwd=server, check=True, capture_output=True,
        text=True).stdout.strip()


@pytest.fixture
def server(tmp_path):
    """The version before runs; the new one has been pulled."""
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "first.py").write_text("1")
    (tmp_path / "code.py").write_text("before")
    (tmp_path / "other.py").write_text("the same")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "before")
    _git(tmp_path, "update-ref", "refs/deploy/running", "HEAD")
    (tmp_path / "code.py").write_text("new")
    _git(tmp_path, "commit", "-qam", "new")
    (tmp_path / "active").touch()
    return tmp_path


def _deploy(server, migrate_exit=0, at="aaaa1111", upgrade_exit=0,
            upgrade_says="", no_start=False):
    result = subprocess.run(
        ["bash", "-c", _script()], cwd=server, capture_output=True,
        text=True, timeout=60, env={
            "PATH": os.environ.get("PATH", ""), "PROJECT_DIR": str(server),
            "BACKEND_DIR": str(server), "MIGRATE_EXIT": str(migrate_exit),
            "AT": at, "UPGRADE_EXIT": str(upgrade_exit),
            "UPGRADE_SAYS": upgrade_says, "NO_START": str(int(no_start))})
    calls = server / "calls"
    return (result.returncode, result.stdout + result.stderr,
            calls.read_text().splitlines() if calls.exists() else [])


def test_a_backup_that_runs_is_not_ended_and_the_version_before_runs_on(
        server):
    """A backup, a query or a script holds a table: both tries give up."""
    before = _git(server, "rev-parse", "refs/deploy/running")
    status, printed, calls = _deploy(
        server, upgrade_exit=1,
        upgrade_says="canceling statement due to lock timeout")

    assert status == 1
    assert "ERROR: The schema was not changed, because something is " \
        "working in the database: a backup," in printed
    assert "the deploy went on" not in printed
    assert calls[-3:] == [
        "stop write-or-perish-celery-beat",
        "start write-or-perish interactive background "
        "write-or-perish-celery-beat",
        "is-active --quiet write-or-perish"]
    assert (server / "active").exists()
    assert (server / "code.py").read_text() == "before"
    assert _git(server, "rev-parse", "HEAD") == before
    assert _git(server, "status", "--porcelain", "-uno") == ""
    assert "The version before runs, and its code is on the server again" \
        in printed.splitlines()[-1]


def test_a_deploy_that_ends_before_the_stop_puts_the_code_back(server):
    """A web worker that is replaced starts what lies on the disk."""
    status, printed, calls = _deploy(server, migrate_exit=1, at="bbbb2222")

    assert status == 1
    assert "so no migration was generated for this code" in printed
    assert calls == []
    assert (server / "code.py").read_text() == "before"
    assert "The version before runs" in printed.splitlines()[-1]


def test_a_deploy_that_goes_on_keeps_the_new_code(server):
    status, printed, _ = _deploy(server)

    assert status == 0, printed
    assert "the deploy went on" in printed
    assert (server / "code.py").read_text() == "new"
    assert "version before" not in printed


def test_a_site_that_does_not_come_back_is_said(server):
    status, printed, _ = _deploy(server, upgrade_exit=1, no_start=True)

    assert status == 1
    assert "Database migration failed" in printed
    assert "the site is stopped" in printed.splitlines()[-1]
    assert "The version before runs" not in printed


def test_a_file_changed_on_the_server_is_not_overwritten(server):
    (server / "code.py").write_text("changed by hand")
    (server / "other.py").write_text("changed by hand")
    status, printed, _ = _deploy(server, migrate_exit=1, at="bbbb2222")

    assert status == 1
    assert (server / "code.py").read_text() == "changed by hand"
    assert (server / "other.py").read_text() == "changed by hand"
    assert "could not be put back" in printed.splitlines()[-1]


def test_the_first_deploy_with_this_script_knows_no_version_before(server):
    _git(server, "update-ref", "-d", "refs/deploy/running")
    status, printed, calls = _deploy(server, upgrade_exit=1)

    assert status == 1
    assert (server / "code.py").read_text() == "new"
    assert "The version before" not in printed
    assert not [c for c in calls if c.startswith("start")]


def test_the_version_that_runs_is_written_down_once_the_site_is_up():
    text = DEPLOY.read_text()
    up = text.index('log "Gunicorn service restarted successfully"')
    noted = text.index("git update-ref refs/deploy/running HEAD")
    assert up < text.index("NEW_VERSION_RUNS=1") < noted
    assert noted < text.index('error "Gunicorn service failed to start"')
    assert text.index("trap leave_as_found EXIT") < text.index(
        "pip install -q --require-hashes")
