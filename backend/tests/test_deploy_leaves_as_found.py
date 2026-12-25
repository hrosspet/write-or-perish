"""A deploy that ends before its version runs leaves the server as it found
it: the version before runs, its code lies on the disk, and GitHub has no
migration that was not applied.

Runs deploy.sh's own functions and its schema step in bash, in a repository
where the version before runs and the new one has been pulled; `flask`,
`sudo` and `systemctl` are shell functions.
"""
import os
import re
import logging
import subprocess
import sys
from pathlib import Path

import flask_migrate
import pytest
import sqlalchemy as sa
from flask import Flask
from flask_sqlalchemy import SQLAlchemy

from backend.utils.migrations_keep_data import options

DEPLOY = Path(__file__).resolve().parents[2] / "deploy.sh"

_FAKES = """
sleep() { :; }
timeout() { shift; "$@"; }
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
python() {
    if [ $# -eq 1 ]; then echo "ended: []"; else "$PYTHON" "$@"; fi
}
flask() {
    case "$2" in
        migrate)
            if [ -n "$WRITES" ]; then
                cp "$WRITES" migrations/versions/ && echo "Generating"
            fi
            return "$MIGRATE_EXIT" ;;
        heads) echo "bbbb2222 (head)" ;;
        current) echo "$AT" ;;
        upgrade) echo "$UPGRADE_SAYS"; return "$UPGRADE_EXIT" ;;
    esac
}
CELERY_WORKER_UNITS="interactive background"
"""


def _script(end=None):
    """The schema step, or *end* in its place, and what comes once the
    new version runs."""
    text = DEPLOY.read_text()
    parts = ["set -e", re.search(r"^LOG_FILE=.*$", text, re.M).group(0)]
    for fn in ("log", "error", "warn", "leave_as_found",
               "stop_services_for_upgrade", "upgrade_schema",
               "waited_for_a_lock", "end_open_transactions",
               "deletes_unasked"):
        parts.append(re.search(rf"^{fn}\(\) \{{\n.*?^\}}$", text,
                               re.M | re.S).group(0))
    parts += [_FAKES, "NEW_VERSION_RUNS=0", "SERVICES_STOPPED=0",
              re.search(r"^trap leave_as_found EXIT$", text, re.M).group(0),
              end or _schema_step(text),
              "git update-ref refs/deploy/running HEAD",
              re.search(r"^NEW_VERSION_RUNS=2\n.*?^fi$", text,
                        re.M | re.S).group(0),
              'echo "the deploy went on"']
    return "\n".join(parts)


def _schema_step(text):
    return re.search(r'^log "Running database migrations\.\.\."$.*?'
                     r'skipping migrations"\nfi$', text,
                     re.M | re.S).group(0)


def _git(server, *args):
    return subprocess.run(
        ["git", "-c", "user.name=x", "-c", "user.email=x@example.org",
         *args], cwd=server, check=True, capture_output=True,
        text=True).stdout.strip()


@pytest.fixture
def server(tmp_path):
    """The version before runs; the new one has been pulled."""
    server = tmp_path / "server"
    (server / "migrations" / "versions").mkdir(parents=True)
    _git(server, "init", "-q", "-b", "main")
    (server / "migrations" / "versions" / "first.py").write_text("1")
    (server / "code.py").write_text("before")
    (server / "other.py").write_text("the same")
    _git(server, "add", ".")
    _git(server, "commit", "-qm", "before")
    _git(server, "update-ref", "refs/deploy/running", "HEAD")
    (server / "code.py").write_text("new")
    _git(server, "commit", "-qam", "new")
    _git(tmp_path, "clone", "-q", "--bare", "server", "github")
    _git(server, "remote", "add", "origin", "../github")
    (server / "active").touch()
    return server


def _migration(folder, name="column", does="op.add_column('user', 'x')"):
    path = folder / f"{name}.py"
    path.write_text(f"def upgrade():\n    {does}\n\n\n"
                    f"def downgrade():\n    op.drop_column('user', 'x')\n")
    return path


def _on_github(server):
    return _git(server.parent / "github", "ls-tree", "--name-only", "main",
                "migrations/versions/").split()


def _deploy(server, migrate_exit=0, at="aaaa1111", upgrade_exit=0,
            upgrade_says="", no_start=False, writes="", may_delete="",
            end=None):
    result = subprocess.run(
        ["bash", "-c", _script(end)], cwd=server, capture_output=True,
        text=True, timeout=60, env={
            "PATH": os.environ.get("PATH", ""), "PROJECT_DIR": str(server),
            "BACKEND_DIR": str(server), "MIGRATE_EXIT": str(migrate_exit),
            "AT": at, "UPGRADE_EXIT": str(upgrade_exit),
            "UPGRADE_SAYS": upgrade_says, "NO_START": str(int(no_start)),
            "WRITES": str(writes), "MAY_DELETE": may_delete,
            "PYTHON": sys.executable, "GIT_AUTHOR_NAME": "x",
            "GIT_AUTHOR_EMAIL": "x@example.org", "GIT_COMMITTER_NAME": "x",
            "GIT_COMMITTER_EMAIL": "x@example.org"})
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
        "stop write-or-perish-celery-beat write-or-perish",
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


@pytest.mark.parametrize("stopped", [False, True])
def test_a_file_changed_on_the_server_is_not_overwritten(server, stopped):
    (server / "code.py").write_text("changed by hand")
    (server / "other.py").write_text("changed by hand")
    failure = {"upgrade_exit": 1} if stopped else {
        "migrate_exit": 1, "at": "bbbb2222"}
    status, printed, _ = _deploy(server, **failure)

    assert status == 1
    assert (server / "code.py").read_text() == "changed by hand"
    assert (server / "other.py").read_text() == "changed by hand"
    assert "could not be put back" in printed
    assert ("The site is stopped" in printed.splitlines()[-1]) == stopped


def test_a_connection_lost_at_the_restart_brings_the_version_before_back(
        server):
    """The web process may run the new code by then: `start` alone would
    leave it as it is."""
    _, printed, calls = _deploy(server, end="SERVICES_STOPPED=1; exit 141")

    assert calls[:2] == [
        "stop write-or-perish-celery-beat write-or-perish",
        "start write-or-perish interactive background "
        "write-or-perish-celery-beat"]
    assert (server / "code.py").read_text() == "before"
    assert "The version before runs" in printed


def test_a_connection_lost_once_the_new_version_runs_brings_its_workers(
        server):
    _, printed, calls = _deploy(
        server, end="SERVICES_STOPPED=1; NEW_VERSION_RUNS=1; exit 141")

    assert calls == [
        "stop write-or-perish-celery-beat",
        "restart interactive background write-or-perish-celery-beat"]
    assert (server / "code.py").read_text() == "new"
    assert "version before" not in printed


def test_a_migration_goes_to_github_once_its_version_runs(server, tmp_path):
    file = _migration(tmp_path)
    status, printed, _ = _deploy(server, writes=file)

    assert status == 0, printed
    assert _on_github(server) == ["migrations/versions/column.py",
                                  "migrations/versions/first.py"]
    assert _git(server, "status", "-sb", "-uno") == "## main"
    # What a later deploy that fails goes back to has the file, too.
    assert _git(server, "rev-parse", "refs/deploy/running") == _git(
        server, "rev-parse", "HEAD")


def test_one_that_can_not_be_applied_leaves_nothing_behind(
        server, tmp_path):
    """On GitHub it would wait for every later deploy, a Revert's too."""
    status, printed, calls = _deploy(
        server, writes=_migration(tmp_path), upgrade_exit=1,
        upgrade_says="column contains null values")

    assert status == 1
    assert "Database migration failed" in printed
    assert "tried once more" not in printed   # it waited for nobody
    assert _on_github(server) == ["migrations/versions/first.py"]
    assert not (server / "migrations" / "versions" / "column.py").exists()
    assert (server / "active").exists()
    assert "The version before runs" in printed.splitlines()[-1]


@pytest.fixture
def waits(server, tmp_path):
    """A merge that deploys nothing came in during a deploy, so its
    migration (one that deletes something on purpose) is not on GitHub.
    The database has it, and what it needs next is its file. Then the next
    version is pulled."""
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", "github", "other")
    (other / "code.py").write_text("newer")
    _git(other, "commit", "-qam", "newer")
    _git(other, "push", "-q", "origin", "main")
    status, printed, _ = _deploy(
        server, writes=_migration(tmp_path, does="op.drop_table('old')"),
        may_delete="old")
    assert status == 0, printed
    assert "could not be pushed" in printed
    assert _on_github(server) == ["migrations/versions/first.py"]
    _git(server, "pull", "-q", "--ff-only", "origin", "main")
    return server / "migrations" / "versions" / "column.py"


@pytest.mark.parametrize("also", ["", "next"])
def test_one_that_can_not_be_pushed_goes_with_the_next_deploy(
        server, tmp_path, waits, also):
    status, printed, _ = _deploy(
        server, writes=also and _migration(tmp_path, also),
        at="aaaa1111" if also else "bbbb2222")
    assert status == 0, printed
    assert waits.exists()
    names = ["column", "first"] + ([also] if also else [])
    assert _on_github(server) == [
        f"migrations/versions/{name}.py" for name in names]


@pytest.mark.parametrize("lost_at", [
    None, "        stop_services_for_upgrade\n"])
def test_one_that_waits_is_not_taken_away_when_the_next_deploy_fails(
        server, tmp_path, waits, lost_at):
    """Its upgrade fails, or the connection is lost before it."""
    step = _schema_step(DEPLOY.read_text())
    assert lost_at is None or step.count(lost_at) == 1
    status, printed, _ = _deploy(
        server, writes=_migration(tmp_path, "next"), upgrade_exit=1,
        end=lost_at and step.replace(lost_at, "exit 141\n"))
    assert status != 0
    assert (server / "code.py").read_text() == "new"
    assert waits.exists()
    assert not (waits.parent / "next.py").exists()


def test_one_that_is_applied_stays_when_its_deploy_fails_later(
        server, tmp_path):
    step = _schema_step(DEPLOY.read_text())
    status, printed, _ = _deploy(server, writes=_migration(tmp_path),
                                 end=step + "\nexit 141")
    assert status == 141
    assert (server / "code.py").read_text() == "before"
    assert (server / "migrations" / "versions" / "column.py").exists()
    assert _on_github(server) == ["migrations/versions/first.py"]


@pytest.fixture(params=["", "render_as_batch=True"])
def written_without_the_rule(tmp_path, request, monkeypatch):
    """What alembic writes after a release was taken back when
    migrations/env.py doesn't hand it the app's options."""
    # env.py calls it, and it switches off every logger there is already,
    # also for the tests after this one.
    monkeypatch.setattr("logging.config.fileConfig", lambda *args: None)
    logger = logging.getLogger("of another test")
    app = Flask("small")
    app.config["SQLALCHEMY_DATABASE_URI"] = f"sqlite:///{tmp_path}/site.db"
    db = SQLAlchemy(app, metadata=sa.MetaData())
    has = sa.MetaData()
    for metadata, more in ((db.metadata, ()),
                           (has, (sa.Column("hidden", sa.Boolean),))):
        sa.Table("user", metadata,
                 sa.Column("id", sa.Integer, primary_key=True), *more)
    sa.Table("letter", has, sa.Column("id", sa.Integer, primary_key=True))
    flask_migrate.Migrate(app, db, **options(db.metadata))
    folder = tmp_path / "migrations"
    with app.app_context():
        has.create_all(db.engine)
        flask_migrate.init(str(folder))
        env = folder / "env.py"
        assert env.read_text().count("**conf_args") == 1
        env.write_text(env.read_text().replace("**conf_args", request.param))
        flask_migrate.migrate(str(folder))
    assert not logger.disabled
    file, = (folder / "versions").glob("*.py")
    assert ("batch_op.drop_column" in file.read_text()) == bool(request.param)
    return file


def test_a_migration_that_deletes_though_nobody_asked_is_not_applied(
        server, written_without_the_rule):
    file = written_without_the_rule
    status, printed, calls = _deploy(server, writes=file,
                                     may_delete="letter")
    assert status == 1
    assert "would delete user.hidden, and nobody asked for that" in printed
    assert "migrations/env.py on the VM" in printed
    assert calls == []
    assert not (server / "migrations" / "versions" / file.name).exists()
    assert _on_github(server) == ["migrations/versions/first.py"]
    assert (server / "code.py").read_text() == "before"
    assert "The version before runs" in printed.splitlines()[-1]

    _git(server, "pull", "-q", "--ff-only", "origin", "main")
    status, printed, _ = _deploy(server, writes=file,
                                 may_delete="letter user.hidden")
    assert status == 0, printed
    assert f"migrations/versions/{file.name}" in _on_github(server)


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
    assert up < text.index("NEW_VERSION_RUNS=1\n") < noted
    assert noted < text.index('error "Gunicorn service failed to start"')
    assert text.index("\nsudo systemctl restart write-or-perish-celery-beat") \
        < text.index("\nNEW_VERSION_RUNS=2\n")
    assert text.index("trap leave_as_found EXIT") < text.index(
        "pip install -q --require-hashes")
