"""deploy.sh's schema step keeps the output of `flask db migrate` and
`flask db upgrade` on the VM (deployment.log, readable by its owner
only) and prints only what happened: what the script prints is the
Actions log of the repo.

A `flask db migrate` that fails ends the deploy with a fixed line before
anything is stopped, unless an earlier migration is still to be applied
(then the upgrade applies it and the deploy goes on).

Runs deploy.sh's own block in bash, with `flask` and the service stop
replaced by shell functions that print a database error naming a row's
value.
"""
import os
import re
import stat
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy.sh"
VALUE = "row.value@example.org"


def _deploy_block():
    """The log helpers, the log file's setup and the migrations block."""
    text = DEPLOY.read_text()
    parts = ["set -e"]
    for line in (r'^LOG_FILE=.*$', r'^touch "\$LOG_FILE".*$'):
        m = re.search(line, text, re.M)
        if m:
            parts.append(m.group(0))
    for fn in ("log", "error", "warn", "upgrade_schema",
               "waited_for_a_lock"):
        m = re.search(rf"^{fn}\(\) \{{\n.*?^\}}$", text, re.M | re.S)
        assert m, fn
        parts.append(m.group(0))
    m = re.search(r'^log "Running database migrations\.\.\."$.*?'
                  r'^    warn "No migrations directory found, skipping '
                  r'migrations"\nfi$', text, re.M | re.S)
    assert m, "migrations block"
    parts.append(m.group(0))
    return "\n".join(parts)


_FAKES = """
git() { :; }
stop_services_for_upgrade() { echo "services stopped"; }
end_open_transactions() {
    echo "open transactions ended"; touch "$PROJECT_DIR/shell_ended"
}
flask() {
    case "$2" in
        migrate)
            echo "INFO  [alembic.runtime.migration] Context impl PostgresqlImpl."
            echo "DETAIL:  Key (email)=($VALUE) is duplicated." >&2
            if [ -n "$MIGRATE_SAYS" ]; then echo "$MIGRATE_SAYS"; fi
            return "$MIGRATE_EXIT" ;;
        heads) echo "bbbb2222 (head)" ;;
        current)
            if [ "$NO_DATABASE" = 1 ]; then
                echo "could not connect to server" >&2; return 1; fi
            if [ -f "$PROJECT_DIR/upgraded" ] || [ "$AT_HEAD" = 1 ]; then
                echo "bbbb2222 (head)";
            else echo "aaaa1111"; fi ;;
        upgrade)
            echo "INFO  [alembic.runtime.migration] Running upgrade aaaa1111 -> bbbb2222"
            if [ "$LEFT_OPEN" = 1 ] && [ ! -f "$PROJECT_DIR/shell_ended" ]
            then
                echo "canceling statement due to lock timeout" >&2; return 1
            fi
            if [ "$UPGRADE_EXIT" -ne 0 ]; then
                echo "sqlalchemy.exc.IntegrityError: could not create unique index" >&2
                echo "DETAIL:  Key (email)=($VALUE) is duplicated." >&2
                return "$UPGRADE_EXIT"
            fi
            touch "$PROJECT_DIR/upgraded" ;;
    esac
}
"""


def _run(tmp_path, migrate_exit=0, upgrade_exit=0, at_head=False,
         no_database=False, migrate_says="", left_open=False):
    (tmp_path / "migrations").mkdir()
    script = _FAKES + _deploy_block() + '\necho "the deploy went on"'
    result = subprocess.run(
        ["bash", "-c", script], cwd=tmp_path, capture_output=True,
        text=True, timeout=60,
        env={"PATH": os.environ.get("PATH", ""), "VALUE": VALUE,
             "PROJECT_DIR": str(tmp_path), "BACKEND_DIR": str(tmp_path),
             "MIGRATE_EXIT": str(migrate_exit),
             "MIGRATE_SAYS": migrate_says,
             "AT_HEAD": "1" if at_head else "0",
             "NO_DATABASE": "1" if no_database else "0",
             "LEFT_OPEN": "1" if left_open else "0",
             "UPGRADE_EXIT": str(upgrade_exit)})
    log_file = tmp_path / "deployment.log"
    return result, log_file


def test_a_failed_upgrade_prints_no_database_text(tmp_path):
    result, log_file = _run(tmp_path, migrate_exit=1, upgrade_exit=1)

    printed = result.stdout + result.stderr
    assert result.returncode == 1
    assert VALUE not in printed
    assert "Database migration failed" in printed
    assert "deployment.log on the VM" in printed
    assert "flask db migrate exited with status 1 while an earlier " \
        "migration is not applied yet" in printed
    assert "the deploy went on" not in printed
    # The full text stays on the VM, for the owner only.
    kept = log_file.read_text()
    assert kept.count(VALUE) == 2    # the migrate's and the upgrade's
    assert "Running upgrade aaaa1111 -> bbbb2222" in kept
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600


def test_a_successful_upgrade_prints_its_revisions(tmp_path):
    result, log_file = _run(tmp_path)

    printed = result.stdout + result.stderr
    assert result.returncode == 0, printed
    assert "Pending migration (aaaa1111 -> bbbb2222)" in printed
    assert "Database now at bbbb2222" in printed
    assert "No model changes detected" in printed
    assert "Running upgrade" not in printed
    assert VALUE not in printed
    assert "Running upgrade aaaa1111 -> bbbb2222" in log_file.read_text()


def test_a_shell_left_open_does_not_keep_the_site_stopped(tmp_path):
    """The first try gives up on the lock such a shell holds; then its
    transaction is ended, and the second try applies the migration.
    (What works is not ended: test_deploy_leaves_as_found.py.)"""
    result, log_file = _run(tmp_path, left_open=True)

    printed = result.stdout + result.stderr
    assert result.returncode == 0, printed
    assert printed.index("services stopped") < printed.index(
        "open transactions ended") < printed.index(
        "Database now at bbbb2222")
    assert "the deploy went on" in printed
    assert "lock timeout" in log_file.read_text()


def test_without_one_no_session_is_ended(tmp_path):
    result, _ = _run(tmp_path)
    assert result.returncode == 0
    assert "open transactions ended" not in result.stdout
    assert "tried once more" not in result.stdout


def test_a_failed_migrate_ends_the_deploy_before_anything_is_stopped(
        tmp_path):
    result, log_file = _run(tmp_path, migrate_exit=1, at_head=True)

    printed = result.stdout + result.stderr
    assert result.returncode == 1
    assert "flask db migrate exited with status 1, so no migration was " \
        "generated for this code" in printed
    assert "Nothing was stopped, restarted or reloaded by this deploy" \
        in printed
    assert "deployment.log on the VM" in printed
    assert "services stopped" not in printed
    assert "Database already at head" not in printed
    assert "the deploy went on" not in printed
    assert VALUE not in printed
    assert VALUE in log_file.read_text()


def test_a_database_that_cannot_be_reached_ends_the_deploy_too(tmp_path):
    """`flask db migrate` fails and `flask db current` prints no
    revision: not a migration still to apply."""
    result, _ = _run(tmp_path, migrate_exit=1, upgrade_exit=1,
                     no_database=True)

    printed = result.stdout + result.stderr
    assert result.returncode == 1
    assert "so no migration was generated for this code" in printed
    assert "Nothing was stopped, restarted or reloaded by this deploy" \
        in printed
    assert "an earlier migration is not applied yet" not in printed
    assert "services stopped" not in printed
    assert "the deploy went on" not in printed


def test_a_failed_migrate_with_a_migration_still_to_apply_goes_on(tmp_path):
    result, log_file = _run(tmp_path, migrate_exit=1)

    printed = result.stdout + result.stderr
    assert result.returncode == 0, printed
    assert "an earlier migration is not applied yet" in printed
    assert "deploy once more after this one" in printed
    assert "services stopped" in printed
    assert "Database now at bbbb2222" in printed
    assert "the deploy went on" in printed
    assert VALUE not in printed


def test_what_the_migration_kept_is_named_in_one_line_and_the_deploy_goes_on(
        tmp_path):
    """After a change was taken back: utils/migrations_keep_data.py says
    which tables and columns it left in the database."""
    result, _ = _run(tmp_path, at_head=True, migrate_says=(
        "Kept in the database: user.hidden\n"
        "Kept in the database: letter"))

    printed = result.stdout + result.stderr
    assert result.returncode == 0, printed
    lines = [ln for ln in printed.splitlines() if "Kept with" in ln]
    assert len(lines) == 1
    assert "this version does not use it: letter, user.hidden. " in lines[0]
    assert "docs/RUNBOOKS.md" in lines[0]
    assert "No model changes detected" in printed
    assert "services stopped" not in printed
    assert "the deploy went on" in printed


def test_a_change_the_migration_does_not_make_ends_the_deploy_with_its_reason(
        tmp_path):
    result, _ = _run(tmp_path, migrate_exit=1, at_head=True, migrate_says=(
        "ERROR [flask_migrate] Error: Refused: user.kind is no longer in "
        "the models, but every row must have a value in it."))

    printed = result.stdout + result.stderr
    assert result.returncode == 1
    assert "ERROR:" in printed
    assert "user.kind is no longer in the models, but every row must have " \
        "a value in it. Nothing was changed, stopped or restarted." in printed
    assert "exited with status" not in printed
    assert "services stopped" not in printed
    assert "the deploy went on" not in printed
    assert VALUE not in printed


def test_the_migrate_step_comes_before_anything_is_stopped():
    text = DEPLOY.read_text()
    failed = text.index("so no migration was generated for this code")
    assert failed < text.index("\n        stop_services_for_upgrade\n")
    # Outside the helper that the upgrade calls, no service is stopped,
    # restarted or reloaded before that line.
    for m in re.finditer(r"^(sudo )?systemctl (stop|restart|reload)",
                         text, re.M):
        assert m.start() > failed
