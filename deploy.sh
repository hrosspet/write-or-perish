#!/bin/bash

# Write or Perish Deployment Script
# This script handles the deployment of backend updates

set -e  # Exit on any error

PROJECT_DIR="/home/hrosspet/write-or-perish"
CONDA_ENV="write-or-perish"
# The Python of the conda environment. A deploy creates the environment with
# it only when the environment does not exist; an existing one keeps its
# Python (the deploy warns when the two differ). Keep it equal to
# PYTHON_VERSION in .github/workflows/deploy.yml and to the Python the lock
# is made for (PYTHON_VERSION in scripts/refresh_dependency_lock.sh).
PYTHON_VERSION="3.12"
BACKEND_DIR="$PROJECT_DIR/backend"
LOG_FILE="$PROJECT_DIR/deployment.log"
# The full output of the schema commands goes only here, on the VM: what
# this script prints is the Actions log of a public repo, and a database
# error's text can quote a row's values. Readable by its owner only.
touch "$LOG_FILE" && chmod 600 "$LOG_FILE" || true

# Color output
GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

log() {
    echo -e "${GREEN}[$(date +'%Y-%m-%d %H:%M:%S')]${NC} $1" | tee -a "$LOG_FILE"
}

error() {
    echo -e "${RED}[$(date +'%Y-%m-%d %H:%M:%S')] ERROR:${NC} $1" | tee -a "$LOG_FILE"
    exit 1
}

warn() {
    echo -e "${YELLOW}[$(date +'%Y-%m-%d %H:%M:%S')] WARNING:${NC} $1" | tee -a "$LOG_FILE"
}

# Celery workers. One worker, write-or-perish-celery, reads the default
# queue, unless the queue split (#379) is set up: then two workers,
# write-or-perish-celery-interactive and -background (deploy/systemd/).
# Deploys switch to the two as soon as either is enabled, and never enable
# one themselves: switching on and off is an ordered, manual procedure
# (docs/RUNBOOKS.md → "Celery queue split"). Until then nothing below
# changes.
SPLIT_WORKER_UNITS="write-or-perish-celery-interactive write-or-perish-celery-background"
# A .env.production line that turns the routing on: 1, true or yes in any
# case, as backend/celery_queues.py reads it (for grep -E).
CELERY_SPLIT_ON_RE='^[[:space:]]*CELERY_SPLIT_QUEUES=[[:space:]]*["'"'"']?(1|[Tt][Rr][Uu][Ee]|[Yy][Ee][Ss])["'"'"']?[[:space:]]*$'

celery_split_installed() {
    local unit
    for unit in $SPLIT_WORKER_UNITS; do
        sudo systemctl is-enabled --quiet "$unit" 2>/dev/null && return 0
    done
    return 1
}

# The worker units a deploy stops and restarts.
celery_worker_units() {
    if celery_split_installed; then
        local units="$SPLIT_WORKER_UNITS"
        # While switching over, the single worker still runs beside them.
        if sudo systemctl is-active --quiet write-or-perish-celery 2>/dev/null; then
            units="$units write-or-perish-celery"
        fi
        echo "$units"
    else
        echo "write-or-perish-celery"
    fi
}

# A deploy that ends before its version runs leaves the server as it found it.
# The code of the version before is put back, because a web worker that is
# replaced, a crash or a reboot starts what lies on the disk. Services that
# were stopped run again with it: a schema upgrade that failed changed
# nothing, and what one added the older code does without. Only the pages stay
# the new ones. The next deploy pulls the new code again.
# refs/deploy/running, written below, is the commit of the version that runs;
# --keep never overwrites a file that somebody changed on the server.
NEW_VERSION_RUNS=0  # 1: its web process runs; 2: its workers and its beat too
leave_as_found() {
    set +e
    [ "$NEW_VERSION_RUNS" -lt 2 ] && cd "$PROJECT_DIR" || return
    if [ "$NEW_VERSION_RUNS" -eq 1 ]; then
        # Ended between the two, as when the connection to GitHub is lost.
        sudo systemctl stop write-or-perish-celery-beat
        rm -f celerybeat-schedule celerybeat-schedule.* celery-beat.pid
        sudo systemctl restart $CELERY_WORKER_UNITS write-or-perish-celery-beat
        return
    fi
    git rev-parse -q --verify refs/deploy/running >/dev/null || return
    if ! git reset -q --keep refs/deploy/running >> "$LOG_FILE" 2>&1; then
        warn "The code of the version before could not be put back; the reason is in deployment.log on the VM"
        [ "${SERVICES_STOPPED:-0}" -eq 0 ] || warn "The site is stopped"
        return
    fi
    if [ "${SERVICES_STOPPED:-0}" -eq 1 ]; then
        # The web process too: it may run the new code already.
        sudo systemctl stop write-or-perish-celery-beat write-or-perish
        rm -f celerybeat-schedule celerybeat-schedule.* celery-beat.pid
        sudo systemctl start write-or-perish $CELERY_WORKER_UNITS write-or-perish-celery-beat
        sleep 3
        if ! sudo systemctl is-active --quiet write-or-perish; then
            warn "The version before could not be started either: the site is stopped. See logs/gunicorn-error.log on the VM"
            return
        fi
    fi
    warn "The version before runs, and its code is on the server again. When the cause is gone: \"Re-run failed jobs\" on this deploy's page on GitHub"
}
trap leave_as_found EXIT

log "====== Starting deployment ======"

# Navigate to project directory
cd "$PROJECT_DIR" || error "Failed to navigate to project directory"

# Initialize conda
log "Initializing conda..."
source ~/miniconda3/etc/profile.d/conda.sh || error "Failed to initialize conda"

# Check if conda environment exists
if ! conda env list | grep -q "^$CONDA_ENV "; then
    warn "Conda environment '$CONDA_ENV' not found, creating one..."
    conda create -n "$CONDA_ENV" python="$PYTHON_VERSION" -y || error "Failed to create conda environment"
fi

# Activate conda environment
log "Activating conda environment: $CONDA_ENV..."
conda activate "$CONDA_ENV" || error "Failed to activate conda environment"

ENV_PYTHON=$(python -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo unknown)
if [ "$ENV_PYTHON" != "$PYTHON_VERSION" ]; then
    warn "Conda environment '$CONDA_ENV' runs Python $ENV_PYTHON, but PYTHON_VERSION is $PYTHON_VERSION: the environment is not recreated by a deploy"
fi

# Install exactly the locked Python packages (backend/requirements.lock.txt,
# written by scripts/refresh_dependency_lock.sh): --require-hashes refuses a
# file whose hash is not in the lock, and a dependency the lock does not list.
log "Installing Python dependencies..."
# The Gunicorn master loads gevent, greenlet and gunicorn itself, and a
# reload (HUP) re-forks the workers from it, so they keep the versions it
# loaded. When the install changes one of the three, the restart step below
# restarts in full instead of reloading. A version that cannot be read counts
# as changed.
master_package_versions() {
    python - <<'PY' 2>/dev/null || true
from importlib import metadata
for name in ("gevent", "greenlet", "gunicorn"):
    try:
        print(f"{name}={metadata.version(name)}")
    except metadata.PackageNotFoundError:
        print(f"{name}=none")
PY
}
MASTER_PACKAGES_BEFORE=$(master_package_versions)
pip install -q --upgrade pip
pip install -q --require-hashes -r "$BACKEND_DIR/requirements.lock.txt" || error "Failed to install dependencies"
MASTER_PACKAGES_AFTER=$(master_package_versions)
MASTER_PACKAGES_CHANGED=""
for MASTER_PKG in gevent greenlet gunicorn; do
    PKG_BEFORE=$(echo "$MASTER_PACKAGES_BEFORE" | grep "^$MASTER_PKG=" || true)
    PKG_AFTER=$(echo "$MASTER_PACKAGES_AFTER" | grep "^$MASTER_PKG=" || true)
    if [ -z "$PKG_BEFORE" ] || [ -z "$PKG_AFTER" ] || [ "$PKG_BEFORE" != "$PKG_AFTER" ]; then
        MASTER_PACKAGES_CHANGED="${MASTER_PACKAGES_CHANGED:+$MASTER_PACKAGES_CHANGED, }$MASTER_PKG"
    fi
done

# pip never removes a package, so one that left the lock stays installed.
# Such packages are counted here (pip, setuptools and wheel come with the
# environment itself) and kept; their names go to deployment.log on the VM
# only, like every other detail of the environment.
if EXTRA_PACKAGES=$(python - "$BACKEND_DIR/requirements.lock.txt" <<'PY'
import re
import sys
from importlib import metadata


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


with open(sys.argv[1]) as lock:
    locked = {norm(m.group(1)) for m in re.finditer(
        r"^([A-Za-z0-9][A-Za-z0-9._-]*)==", lock.read(), re.M)}
installed = {norm(d.metadata["Name"]) for d in metadata.distributions()
             if d.metadata["Name"]}
print(" ".join(sorted(installed - locked - {"pip", "setuptools", "wheel"})))
PY
); then
    if [ -n "$EXTRA_PACKAGES" ]; then
        echo "Installed but not in backend/requirements.lock.txt (kept): $EXTRA_PACKAGES" >> "$LOG_FILE"
        warn "$(echo "$EXTRA_PACKAGES" | wc -w | tr -d ' ') installed package(s) are not in backend/requirements.lock.txt and stay installed; their names are in deployment.log on the VM"
    fi
else
    warn "Could not compare the installed packages with backend/requirements.lock.txt"
fi

# Ensure git remote uses SSH (not HTTPS) for authentication
log "Checking git remote configuration..."
CURRENT_REMOTE=$(git remote get-url origin)
if [[ "$CURRENT_REMOTE" == https://* ]]; then
    log "Converting git remote from HTTPS to SSH..."
    SSH_REMOTE=$(echo "$CURRENT_REMOTE" | sed -E 's|https://github.com/|git@github.com:|')
    git remote set-url origin "$SSH_REMOTE"
    log "Git remote updated to: $SSH_REMOTE"
fi

# Start check, before the schema step and before anything is stopped,
# restarted or reloaded: the app is imported once with the new code and the
# env file the services read (backend/__init__.py loads .env.production
# itself). An app that refuses to start (a setting missing from the env
# file, or one with a value the app does not take) then stops the deploy here,
# while the running processes keep serving; without this check the reload
# below would replace them with processes that cannot start. The reason
# stays in deployment.log on the VM; this script prints fixed lines only.
log "Checking that the app starts with this code and .env.production..."
START_STATUS=0
python -c "import backend.app" >> "$LOG_FILE" 2>&1 || START_STATUS=$?
if [ "$START_STATUS" -ne 0 ]; then
    error "The app does not start with this code and .env.production. Nothing was stopped, restarted or reloaded; the reason is in deployment.log on the VM"
fi
log "The app starts"

# Database migrations.
#
# Services are stopped ONLY when a migration is actually pending, and only
# around `flask db upgrade` (ALTER TABLE needs an ACCESS EXCLUSIVE lock that
# blocks on live connections). Generating the migration and committing it
# back only read the schema and must not cost downtime: before 2026-08-28
# every deploy stopped Gunicorn up front, so 13 of 14 no-op deploys served
# 502s for a minute each and the one real migration for ~4 minutes.
SERVICES_STOPPED=0
# Decided once, before anything is stopped (see celery_worker_units).
CELERY_WORKER_UNITS=$(celery_worker_units)
stop_services_for_upgrade() {
    log "Stopping application services for the schema upgrade..."
    SERVICES_STOPPED=1
    sudo systemctl stop write-or-perish-celery-beat 2>/dev/null || true
    # One call: with the split, both workers drain at the same time.
    sudo systemctl stop $CELERY_WORKER_UNITS 2>/dev/null || true
    sudo systemctl stop write-or-perish 2>/dev/null || true
    sleep 2
}

# One try. It gives up on a lock after ten seconds. Its output (and its error,
# if any) goes to LOG_FILE on the VM only.
upgrade_schema() {
    local status=0
    UPGRADE_OUTPUT=$(PGOPTIONS="-c lock_timeout=10s" flask db upgrade 2>&1) || status=$?
    echo "$UPGRADE_OUTPUT" >> "$LOG_FILE"
    return "$status"
}

waited_for_a_lock() {
    echo "$UPGRADE_OUTPUT" | grep -q "lock timeout"
}

# Somebody's shell (flask shell, psql) that has read a table and was left
# open holds a lock on it, and the upgrade would wait for that shell with the
# site stopped. Everything of the site is stopped by now, so a transaction in
# which nothing was asked for a minute is such a shell: its session is ended,
# and it connects again at its next command (what it had not committed is
# undone). What works is left alone: a backup, a query, a script.
end_open_transactions() {
    python - >> "$LOG_FILE" 2>&1 <<'PY' || true
from sqlalchemy import create_engine, text

from backend.config import Config

with create_engine(Config.SQLALCHEMY_DATABASE_URI).connect() as conn:
    ended = conn.execute(text("""
        SELECT pid, xact_start, pg_terminate_backend(pid)
        FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND usename = current_user AND application_name <> 'pg_dump'
          AND state LIKE 'idle in transaction%'
          AND state_change < now() - interval '1 minute'""")).all()
    print("Transactions left open and ended:", ended)
PY
}

# The tables ("letter") and columns ("user.hidden") that a migration's
# upgrade() deletes and MAY_DELETE does not name.
deletes_unasked() {
    python - "$1" <<'PY'
import ast
import os
import sys


def deleted(part, table=()):
    if isinstance(part, ast.With):  # with op.batch_alter_table("user")
        table = part.items[0].context_expr.args[:1]
    if isinstance(part, ast.Call) and getattr(part.func, "attr", "") in (
            "drop_table", "drop_column"):
        yield ".".join(name.value for name in (*table, *part.args))
    for inner in ast.iter_child_nodes(part):
        yield from deleted(inner, table)


with open(sys.argv[1]) as migration:
    parts = {getattr(p, "name", ""): p for p in ast.parse(migration.read()).body}
asked = os.environ.get("MAY_DELETE", "").split()
print(*(name for name in deleted(parts["upgrade"]) if name not in asked),
      sep=", ")
PY
}

log "Running database migrations..."
export FLASK_APP="$BACKEND_DIR/app.py"
if [ -d "migrations" ]; then
    # Auto-generate migrations if models changed (services stay up)
    log "Checking for model changes..."
    MIGRATE_STATUS=0
    MIGRATION_COMMITTED=0
    NOT_PUSHED=$(git ls-files --others --exclude-standard migrations/versions)
    MIGRATION_OUTPUT=$(flask db migrate -m "auto-generated migration from deployment" 2>&1) || MIGRATE_STATUS=$?
    # Kept on the VM only (see LOG_FILE); the lines below say what it did.
    echo "$MIGRATION_OUTPUT" >> "$LOG_FILE"
    if [ "$MIGRATE_STATUS" -ne 0 ]; then
        # Without the generated migration the services below would
        # restart on the new code against the old schema. One failure is
        # expected and goes on: a migration that is already in
        # migrations/versions and not applied yet (an earlier deploy
        # stopped at its upgrade) makes `flask db migrate` refuse, and
        # the upgrade below applies it. Any other failure ends the deploy
        # here, before anything is stopped.
        PENDING_CURRENT=$( (flask db current 2>/dev/null || true) | grep -oE '^[a-f0-9]+' | head -1 || true)
        PENDING_HEAD=$( (flask db heads 2>/dev/null || true) | grep -oE '^[a-f0-9]+' | head -1 || true)
        # (A database that cannot be reached gives no current revision:
        # that is not this case, and ends the deploy too.)
        if [ -n "$PENDING_CURRENT" ] && [ -n "$PENDING_HEAD" ] && [ "$PENDING_CURRENT" != "$PENDING_HEAD" ]; then
            warn "flask db migrate exited with status $MIGRATE_STATUS while an earlier migration is not applied yet; it is applied below. Model changes of this deploy were not checked: deploy once more after this one. Its output is in deployment.log on the VM"
        else
            # A change the migration does not make by itself, with the
            # reason (backend/utils/migrations_keep_data.py).
            REFUSED=$(echo "$MIGRATION_OUTPUT" | sed -n 's/^.*Refused: //p' | head -1)
            if [ -n "$REFUSED" ]; then
                error "$REFUSED Nothing was changed, stopped or restarted. What to do: docs/RUNBOOKS.md, \"Deleting a column or a table\""
            fi
            error "flask db migrate exited with status $MIGRATE_STATUS, so no migration was generated for this code. Nothing was stopped, restarted or reloaded by this deploy; its output is in deployment.log on the VM"
        fi
    fi

    # The automatic migration never deletes: what the database has and the
    # models of this version don't know stays, with everything in it. After
    # a change was taken back, that is what the change had added.
    KEPT=$(echo "$MIGRATION_OUTPUT" | sed -n 's/^Kept in the database: /, /p' | sort | tr -d '\n')
    if [ -n "$KEPT" ]; then
        warn "Kept with everything in it, though this version does not use it: ${KEPT#, }. After going back to an older version there is nothing to do in the database; deleting an account or its content still reaches it. To delete it for good: docs/RUNBOOKS.md, \"Deleting a column or a table\""
    fi

    if echo "$MIGRATION_OUTPUT" | grep -q "Generating"; then
        # A second look, at what was written: the rule above reaches alembic
        # through migrations/env.py, which is not in git, and the VM's copy
        # may not hand it on.
        MIGRATION_FILE=$(git ls-files --others --exclude-standard migrations/versions | grep -vxF "$NOT_PUSHED" || true)
        if ! DELETES=$(deletes_unasked "$MIGRATION_FILE" 2>> "$LOG_FILE") || [ -n "$DELETES" ]; then
            rm -f "$MIGRATION_FILE"
            error "The migration written for this deploy would delete ${DELETES:-something this script could not read}, and nobody asked for that. Its file is gone again; nothing was changed, stopped or restarted. The rule that a deploy never deletes did not reach alembic: look at migrations/env.py on the VM (docs/RUNBOOKS.md, \"Deleting a column or a table\")"
        fi
        log "New migration generated, committing to git..."
        git add migrations/versions/*.py
        if git commit -m "Auto-generated migration from deployment [skip ci]"; then
            log "Migration committed; it goes to GitHub once it is applied"
            MIGRATION_COMMITTED=1
        else
            log "No changes to commit"
        fi
    else
        log "No model changes detected"
    fi

    # Check for multiple migration heads
    log "Checking for migration conflicts..."
    HEADS_COUNT=$(flask db heads 2>/dev/null | grep -c "^[a-f0-9]" || echo "0")
    if [ "$HEADS_COUNT" -gt 1 ]; then
        error "Multiple migration heads detected! Please merge them manually before deploying."
    fi

    # Apply migrations — stop the services only if there is something to apply
    CURRENT_REV=$( (flask db current 2>/dev/null || true) | grep -oE '^[a-f0-9]+' | head -1 || true)
    HEAD_REV=$( (flask db heads 2>/dev/null || true) | grep -oE '^[a-f0-9]+' | head -1 || true)
    if [ -n "$HEAD_REV" ] && [ "$CURRENT_REV" != "$HEAD_REV" ]; then
        log "Pending migration (${CURRENT_REV:-none} -> $HEAD_REV)"
        stop_services_for_upgrade
        if ! upgrade_schema; then
            waited_for_a_lock || error "Database migration failed; the error is in deployment.log on the VM"
            warn "The schema upgrade is tried once more, after ending database sessions that were left open; the first try's error is in deployment.log on the VM"
            end_open_transactions
            if ! upgrade_schema; then
                waited_for_a_lock || error "Database migration failed; the error is in deployment.log on the VM"
                error "The schema was not changed, because something is working in the database: a backup, or a script or a shell on the server. Let it end, or close it"
            fi
        fi
        # Only now does its file go to GitHub: one that can't be applied would
        # wait there for every later deploy, a Revert's too. Nothing is
        # printed before this: that ends the script when the connection is
        # lost. One that is not pushed stays here as a new file beside main's
        # own, so the next pull goes well and the next migration takes it along.
        if [ "$MIGRATION_COMMITTED" -eq 1 ] && ! timeout 30 git push origin main >> "$LOG_FILE" 2>&1; then
            git reset -q HEAD~1
            warn "The migration could not be pushed to GitHub: its file stays on the VM and is pushed with the next one"
        fi
        NEW_REV=$( (flask db current 2>/dev/null || true) | grep -oE '^[a-f0-9]+' | head -1 || true)
        log "Database now at ${NEW_REV:-unknown}"
    else
        log "Database already at head (${HEAD_REV:-unknown}); no downtime needed"
    fi
else
    warn "No migrations directory found, skipping migrations"
fi

# Check and install Redis if needed
log "Checking Redis installation..."
if ! command -v redis-server &> /dev/null; then
    log "Redis not found, installing..."
    sudo apt-get update -qq
    sudo apt-get install -y redis-server || error "Failed to install Redis"

    # Enable and start Redis
    sudo systemctl enable redis-server
    sudo systemctl start redis-server
    log "Redis installed and started"
else
    log "Redis already installed"

    # Ensure Redis is running
    if ! sudo systemctl is-active --quiet redis-server; then
        log "Starting Redis service..."
        sudo systemctl start redis-server || warn "Failed to start Redis"
    fi
fi

# Verify Redis is working
if redis-cli ping &> /dev/null; then
    log "Redis is responding to ping"
else
    warn "Redis may not be working correctly"
fi

# Install/update Gunicorn service
log "Installing Gunicorn service..."
# A changed unit file means a changed command line, which a reload (HUP)
# does not pick up: the restart step below then restarts in full.
GUNICORN_UNIT_CHANGED=0
GUNICORN_SERVICE_SOURCE="$PROJECT_DIR/write-or-perish.service"
GUNICORN_SERVICE_TARGET="/etc/systemd/system/write-or-perish.service"

if [ -f "$GUNICORN_SERVICE_SOURCE" ]; then
    # Check if service file has changed
    if ! sudo diff -q "$GUNICORN_SERVICE_SOURCE" "$GUNICORN_SERVICE_TARGET" >/dev/null 2>&1; then
        log "Gunicorn service file has changed, updating..."

        # Copy new service file
        sudo cp "$GUNICORN_SERVICE_SOURCE" "$GUNICORN_SERVICE_TARGET" || error "Failed to copy Gunicorn service file"

        # Reload systemd daemon
        sudo systemctl daemon-reload || error "Failed to reload systemd daemon"

        log "Gunicorn service file updated"
        GUNICORN_UNIT_CHANGED=1
    else
        log "Gunicorn service file unchanged"
    fi

    # Enable Gunicorn service
    sudo systemctl enable write-or-perish || warn "Failed to enable Gunicorn service"
else
    error "Gunicorn service file not found at $GUNICORN_SERVICE_SOURCE"
fi

# Install/update Celery worker service
log "Installing Celery worker service..."
CELERY_SERVICE_SOURCE="$PROJECT_DIR/write-or-perish-celery.service"
CELERY_SERVICE_TARGET="/etc/systemd/system/write-or-perish-celery.service"

if [ -f "$CELERY_SERVICE_SOURCE" ]; then
    # Check if service file has changed
    if ! sudo diff -q "$CELERY_SERVICE_SOURCE" "$CELERY_SERVICE_TARGET" >/dev/null 2>&1; then
        log "Celery service file has changed, updating..."

        # Copy new service file
        sudo cp "$CELERY_SERVICE_SOURCE" "$CELERY_SERVICE_TARGET" || error "Failed to copy Celery service file"

        # Reload systemd daemon
        sudo systemctl daemon-reload || error "Failed to reload systemd daemon"

        log "Celery service file updated"
    else
        log "Celery service file unchanged"
    fi

    # Enable Celery service (not once the split workers replace it)
    if ! celery_split_installed; then
        sudo systemctl enable write-or-perish-celery || warn "Failed to enable Celery service"
    fi
else
    error "Celery service file not found at $CELERY_SERVICE_SOURCE"
fi

# Keep the queue-split worker units current, once they are enabled
if celery_split_installed; then
    SPLIT_UNITS_CHANGED=false
    for unit in $SPLIT_WORKER_UNITS; do
        src="$PROJECT_DIR/deploy/systemd/$unit.service"
        dst="/etc/systemd/system/$unit.service"
        [ -f "$src" ] || error "Celery worker unit file not found at $src"
        if ! sudo diff -q "$src" "$dst" >/dev/null 2>&1; then
            sudo cp "$src" "$dst" || error "Failed to copy $unit.service"
            SPLIT_UNITS_CHANGED=true
        fi
    done
    if [ "$SPLIT_UNITS_CHANGED" = true ]; then
        sudo systemctl daemon-reload || error "Failed to reload systemd daemon"
        log "Celery split worker unit files updated"
    else
        log "Celery split worker unit files unchanged"
    fi
fi

# Install/update Celery beat service
log "Installing Celery beat service..."
CELERY_BEAT_SERVICE_SOURCE="$PROJECT_DIR/write-or-perish-celery-beat.service"
CELERY_BEAT_SERVICE_TARGET="/etc/systemd/system/write-or-perish-celery-beat.service"

if [ -f "$CELERY_BEAT_SERVICE_SOURCE" ]; then
    # Check if service file has changed
    if ! sudo diff -q "$CELERY_BEAT_SERVICE_SOURCE" "$CELERY_BEAT_SERVICE_TARGET" >/dev/null 2>&1; then
        log "Celery beat service file has changed, updating..."

        # Copy new service file
        sudo cp "$CELERY_BEAT_SERVICE_SOURCE" "$CELERY_BEAT_SERVICE_TARGET" || error "Failed to copy Celery beat service file"

        # Reload systemd daemon
        sudo systemctl daemon-reload || error "Failed to reload systemd daemon"

        log "Celery beat service file updated"
    else
        log "Celery beat service file unchanged"
    fi

    # Enable Celery beat service
    sudo systemctl enable write-or-perish-celery-beat || warn "Failed to enable Celery beat service"
else
    warn "Celery beat service file not found at $CELERY_BEAT_SERVICE_SOURCE"
fi

# Install/update nightly backup service + timer (scripts/backup.sh)
log "Installing backup timer..."
BACKUP_SERVICE_SOURCE="$PROJECT_DIR/write-or-perish-backup.service"
BACKUP_SERVICE_TARGET="/etc/systemd/system/write-or-perish-backup.service"
BACKUP_TIMER_SOURCE="$PROJECT_DIR/write-or-perish-backup.timer"
BACKUP_TIMER_TARGET="/etc/systemd/system/write-or-perish-backup.timer"
# OnFailure= handler of the backup service (scripts/backup-alert.sh)
BACKUP_ALERT_SOURCE="$PROJECT_DIR/write-or-perish-backup-alert.service"
BACKUP_ALERT_TARGET="/etc/systemd/system/write-or-perish-backup-alert.service"

if [ -f "$BACKUP_SERVICE_SOURCE" ] && [ -f "$BACKUP_TIMER_SOURCE" ] && [ -f "$BACKUP_ALERT_SOURCE" ]; then
    BACKUP_UNITS_CHANGED=false
    for pair in "$BACKUP_SERVICE_SOURCE:$BACKUP_SERVICE_TARGET" "$BACKUP_TIMER_SOURCE:$BACKUP_TIMER_TARGET" \
                "$BACKUP_ALERT_SOURCE:$BACKUP_ALERT_TARGET"; do
        src="${pair%%:*}"
        dst="${pair##*:}"
        if ! sudo diff -q "$src" "$dst" >/dev/null 2>&1; then
            sudo cp "$src" "$dst" || error "Failed to copy $(basename "$src")"
            BACKUP_UNITS_CHANGED=true
        fi
    done
    if [ "$BACKUP_UNITS_CHANGED" = true ]; then
        sudo systemctl daemon-reload || error "Failed to reload systemd daemon"
        log "Backup unit files updated"
    else
        log "Backup unit files unchanged"
    fi

    # Arm the timer only when a destination is configured; otherwise every
    # night would just produce a failed unit.
    if grep -qE '^BACKUP_BUCKET=.+' "$PROJECT_DIR/.env.production" 2>/dev/null; then
        sudo systemctl enable --now write-or-perish-backup.timer || warn "Failed to enable backup timer"
        log "Backup timer enabled; next run: $(systemctl show write-or-perish-backup.timer -p NextElapseUSecRealtime --value 2>/dev/null || echo unknown)"
        grep -qE '^BACKUP_HEARTBEAT_URL=.+' "$PROJECT_DIR/.env.production" 2>/dev/null \
            || warn "BACKUP_HEARTBEAT_URL not set in .env.production — nothing will notice if backups stop (docs/RUNBOOKS.md → Backups and restore)"
    else
        warn "BACKUP_BUCKET not set in .env.production — nightly backups are NOT enabled (docs/RUNBOOKS.md → Backups and restore)"
    fi
else
    warn "Backup unit files not found, skipping backup timer"
fi

# A failed config test is recorded here and re-raised at the very end (like
# FAILED_SERVICES): exiting now would leave services stopped for a pending
# migration.
NGINX_TEST_FAILED=0

# Update Nginx configuration if changed
NGINX_CONFIG_SOURCE="$PROJECT_DIR/configs/nginx.txt"
NGINX_CONFIG_TARGET="/etc/nginx/sites-available/write-or-perish"

if [ -f "$NGINX_CONFIG_SOURCE" ]; then
    log "Checking if Nginx configuration needs updating..."

    # Check if config file has changed
    if ! sudo diff -q "$NGINX_CONFIG_SOURCE" "$NGINX_CONFIG_TARGET" >/dev/null 2>&1; then
        log "Nginx configuration has changed, updating..."

        # Backup current config
        sudo cp "$NGINX_CONFIG_TARGET" "$NGINX_CONFIG_TARGET.backup.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true

        # Copy new config
        sudo cp "$NGINX_CONFIG_SOURCE" "$NGINX_CONFIG_TARGET" || error "Failed to copy Nginx config"

        # Test configuration
        log "Testing Nginx configuration..."
        # Capture the test's own exit status (a pipe into tee would report
        # tee's), then log its output either way.
        if NGINX_TEST_OUTPUT=$(sudo nginx -t 2>&1); then
            echo "$NGINX_TEST_OUTPUT" | tee -a "$LOG_FILE"
            log "Nginx configuration test passed"
        else
            echo "$NGINX_TEST_OUTPUT" | tee -a "$LOG_FILE"
            NGINX_BACKUP=$(ls -t "$NGINX_CONFIG_TARGET".backup.* 2>/dev/null | head -1 || true)
            if [ -n "$NGINX_BACKUP" ] && sudo cp "$NGINX_BACKUP" "$NGINX_CONFIG_TARGET"; then
                warn "Nginx configuration test failed; previous config restored, the new one is NOT applied"
            else
                warn "Nginx configuration test failed and no backup was restored: the failing config is still on disk"
            fi
            NGINX_TEST_FAILED=1
        fi
    else
        log "Nginx configuration unchanged, skipping update"
    fi
else
    warn "Nginx config source not found at $NGINX_CONFIG_SOURCE"
fi

# Restart Gunicorn FIRST — it is the site. Everything above stopped the
# services for migrations, so until this runs nginx has nothing to proxy to
# and prod serves 502s. Any `error` below this point fails the deploy loudly
# (red CI) without also taking prod down; before 2026-07-24 a beat that
# wouldn't start left Gunicorn stopped and caused an outage.
# Zero-downtime path: when the services were never stopped, HUP the Gunicorn
# master (ExecReload) — it re-forks workers on the new code while the old
# ones drain, so nginx always has an upstream. A HUP does NOT re-read
# EnvironmentFile, so if .env.production changed since the master started,
# fall back to a full restart. Nor does it load packages the master has
# already loaded (MASTER_PACKAGES_CHANGED, at the install step).
GUNICORN_PID=$(cat "$PROJECT_DIR/gunicorn.pid" 2>/dev/null || true)
NEED_FULL_RESTART=1
if [ "$GUNICORN_UNIT_CHANGED" -eq 1 ]; then
    log "Gunicorn service file changed — full restart instead of reload"
elif [ -n "$MASTER_PACKAGES_CHANGED" ]; then
    log "This deploy's install changed $MASTER_PACKAGES_CHANGED (or could not read the version), which the Gunicorn master keeps over a reload — full restart instead of reload"
elif [ "$SERVICES_STOPPED" -eq 0 ] && [ -n "$GUNICORN_PID" ] && sudo systemctl is-active --quiet write-or-perish; then
    MASTER_START=$(date -d "$(ps -o lstart= -p "$GUNICORN_PID" 2>/dev/null)" +%s 2>/dev/null || echo 0)
    ENV_MTIME=$(stat -c %Y "$PROJECT_DIR/.env.production" 2>/dev/null || echo 0)
    if [ "$MASTER_START" -gt 0 ] && [ "$ENV_MTIME" -le "$MASTER_START" ]; then
        NEED_FULL_RESTART=0
    else
        log ".env.production changed since Gunicorn started — full restart instead of reload"
    fi
fi
SERVICES_STOPPED=1  # from here on the version before runs no more
if [ "$NEED_FULL_RESTART" -eq 0 ]; then
    log "Reloading Gunicorn workers (graceful, no downtime)..."
    sudo systemctl reload write-or-perish || {
        warn "Graceful reload failed; restarting Gunicorn"
        sudo systemctl restart write-or-perish || error "Failed to restart Gunicorn service"
    }
else
    log "Restarting Gunicorn service..."
    sudo systemctl restart write-or-perish || error "Failed to restart Gunicorn service"
fi

# Wait for service to start
sleep 3

# Check if service is running
if sudo systemctl is-active --quiet write-or-perish; then
    log "Gunicorn service restarted successfully"
    NEW_VERSION_RUNS=1
    git update-ref refs/deploy/running HEAD || true
else
    error "Gunicorn service failed to start"
fi

# Restart Celery worker service(s). One call: with the split, both workers
# drain at the same time, and each starts again after its own drain.
log "Restarting Celery worker service ($CELERY_WORKER_UNITS)..."
sudo systemctl restart $CELERY_WORKER_UNITS || error "Failed to restart Celery service"

# Restart Celery beat service.
# The celerybeat-schedule shelve file only caches "last run at" timestamps;
# a restart that lands mid-write leaves it truncated and beat dies on
# startup with EOFError/KeyError('entries') (2026-07-24, 2026-08-27). It has
# no state worth keeping across a deploy, so remove it every time — the
# schedule is regenerated from backend/celery_app.py on start.
log "Restarting Celery beat service..."
sudo systemctl stop write-or-perish-celery-beat 2>/dev/null || true
rm -f "$PROJECT_DIR"/celerybeat-schedule "$PROJECT_DIR"/celerybeat-schedule.* "$PROJECT_DIR"/celery-beat.pid
sudo systemctl restart write-or-perish-celery-beat || error "Failed to restart Celery beat service"
NEW_VERSION_RUNS=2

# Wait for Celery services to start
sleep 3

# Celery failures are recorded and re-raised at the very END of the script
# rather than exiting here: the deploy must still fail loudly (red CI), but
# a dead worker or beat should not skip the nginx reload below, which is what
# activates a changed nginx config.
FAILED_SERVICES=""

# Check if Celery worker service is running
for unit in $CELERY_WORKER_UNITS; do
    if sudo systemctl is-active --quiet "$unit"; then
        log "Celery worker service $unit restarted successfully"
    else
        warn "Celery worker service $unit failed to start"
        FAILED_SERVICES="$FAILED_SERVICES $unit"
    fi
done

# Queue split routing without the split workers would leave tasks in
# queues nobody reads (docs/RUNBOOKS.md → "Celery queue split").
if grep -qE "$CELERY_SPLIT_ON_RE" "$PROJECT_DIR/.env.production" 2>/dev/null; then
    if ! celery_split_installed; then
        warn "CELERY_SPLIT_QUEUES is on, but the split workers are not enabled: interactive and background tasks wait in queues no worker reads"
        FAILED_SERVICES="$FAILED_SERVICES $SPLIT_WORKER_UNITS"
    elif sudo systemctl is-active --quiet write-or-perish-celery; then
        warn "CELERY_SPLIT_QUEUES is on and the single worker still runs beside the split workers: sudo systemctl disable --now write-or-perish-celery"
    fi
fi

# Check if Celery beat service is running
if sudo systemctl is-active --quiet write-or-perish-celery-beat; then
    log "Celery beat service restarted successfully"
else
    # The schedule file was already removed above, so this is not the
    # corrupt-shelve case. Do NOT print the log here: this output lands in
    # a public repo's Actions log, and server logs can carry paths, task
    # args and broker details. Point at it instead.
    warn "Celery beat service failed to start — see logs/celery-beat.log on the VM"
    FAILED_SERVICES="$FAILED_SERVICES write-or-perish-celery-beat"
fi

# Reload Nginx
if [ "$NGINX_TEST_FAILED" -eq 1 ]; then
    warn "Skipping Nginx reload: the new configuration failed its test"
else
    log "Reloading Nginx..."
    sudo systemctl reload nginx || warn "Failed to reload Nginx (may need manual intervention)"
fi

if [ -n "$FAILED_SERVICES" ] || [ "$NGINX_TEST_FAILED" -eq 1 ]; then
    warn "====== Deployment completed WITH FAILURES ======"
else
    log "====== Deployment completed successfully ======"
fi
log "Frontend: /home/hrosspet/write-or-perish/frontend/build"
log "Backend: Gunicorn running on 127.0.0.1:8000"
log "Celery workers: $CELERY_WORKER_UNITS"
log "Redis: Running on 127.0.0.1:6379"
log ""
log "Service status:"
sudo systemctl is-active write-or-perish && log "  ✓ Gunicorn (write-or-perish)" || warn "  ✗ Gunicorn not running"
for unit in $CELERY_WORKER_UNITS; do
    sudo systemctl is-active "$unit" && log "  ✓ Celery ($unit)" || warn "  ✗ Celery ($unit) not running"
done
sudo systemctl is-active write-or-perish-celery-beat && log "  ✓ Celery Beat (write-or-perish-celery-beat)" || warn "  ✗ Celery Beat not running"
sudo systemctl is-active redis-server && log "  ✓ Redis (redis-server)" || warn "  ✗ Redis not running"
log ""

# Re-raise any Celery failure recorded earlier. The site is already back up
# and nginx has been reloaded, so this exits non-zero purely to turn the
# deploy run red — a failed worker or scheduler must never pass silently.
if [ -n "$FAILED_SERVICES" ]; then
    error "Deployment finished, but these services are NOT running:$FAILED_SERVICES"
fi

# Same for a failed Nginx config test: the services above are up, so this
# only turns the run red.
if [ "$NGINX_TEST_FAILED" -eq 1 ]; then
    error "Deployment finished, but the new Nginx configuration failed its test and was not applied"
fi
