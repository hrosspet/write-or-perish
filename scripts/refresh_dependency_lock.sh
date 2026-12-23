#!/bin/bash
# Writes the Python dependency locks from the ranges people edit:
#
#   backend/requirements.txt      -> backend/requirements.lock.txt      (the server)
#   backend/requirements-dev.txt  -> backend/requirements-dev.lock.txt  (+ test tools)
#
# A lock holds an exact version and the SHA-256 of every file of each package,
# so `pip install --require-hashes -r <lock>` installs the same packages
# everywhere and refuses a file that differs. The dev lock has every server
# package at the version of the server lock.
#
# Usage (from anywhere in the repo):
#
#   scripts/refresh_dependency_lock.sh
#       After editing a requirements file. Every package keeps its locked
#       version where the ranges still allow it; new or changed ones get the
#       newest release that is at least COOLDOWN_DAYS old.
#
#   scripts/refresh_dependency_lock.sh --upgrade
#       The monthly refresh (.github/workflows/dependency-lock-refresh.yml):
#       every package moves to its newest release that is at least
#       COOLDOWN_DAYS old.
#
#   scripts/refresh_dependency_lock.sh --now NAME
#       A security fix: NAME moves to its newest release, however new, and
#       every other package keeps its version. Use it for a package the
#       vulnerability check names. If the fix is outside NAME's range in a
#       requirements file, raise the range there first. NAME is recorded in
#       backend/requirements.cooldown-exceptions.txt, so later refreshes keep
#       allowing that release; the line is dropped once the release is older
#       than COOLDOWN_DAYS.
#
# The wait is enforced by the resolver: uv's --exclude-newer compares the
# cutoff with the upload time of each file on PyPI.
#
# Needs python3 and network access. uv (the resolver) is installed into a
# temporary environment from its hash-pinned entry in
# backend/requirements-dev.lock.txt and removed afterwards; set UV=/path/to/uv
# to use another one. Nothing is installed anywhere else: the server and the
# images install the locks with plain pip.

set -euo pipefail

# Releases younger than this many days are not taken (except with --now): a
# compromised release is usually found and removed within days.
COOLDOWN_DAYS=7
# The Python the locks are made for: the server's and the Docker images'.
PYTHON_VERSION="3.12"

RUNTIME_IN="backend/requirements.txt"
RUNTIME_LOCK="backend/requirements.lock.txt"
DEV_IN="backend/requirements-dev.txt"
DEV_LOCK="backend/requirements-dev.lock.txt"
EXCEPTIONS="backend/requirements.cooldown-exceptions.txt"

usage() {
    sed -n '2,40p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
}

MODE="keep"
NOW_PACKAGE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --upgrade) MODE="upgrade"; shift ;;
        --now)
            [ $# -ge 2 ] || usage
            MODE="now"; NOW_PACKAGE="$2"; shift 2 ;;
        -h|--help) usage ;;
        *) echo "Unknown argument: $1" >&2; usage ;;
    esac
done
if [ "$MODE" = "now" ] && ! [[ "$NOW_PACKAGE" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    echo "Not a package name: $NOW_PACKAGE" >&2
    exit 2
fi

cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

# Times in UTC, RFC 3339, so that comparing them as strings compares them as
# times. The cutoff is the start of the day COOLDOWN_DAYS ago: two runs on the
# same day give the same result.
CUTOFF=$(python3 -c "import datetime as d, sys; print((d.datetime.now(d.timezone.utc).date() - d.timedelta(days=int(sys.argv[1]))).strftime('%Y-%m-%dT00:00:00Z'))" "$COOLDOWN_DAYS")
NOW=$(python3 -c "import datetime as d; print(d.datetime.now(d.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))")

# Packages taken without the wait: NAME=TIME lines, each allowing NAME's
# releases uploaded before TIME. Lines older than the cutoff no longer matter
# and are dropped; --now adds or moves its package's line.
EXCEPTION_LINES=()
if [ -f "$EXCEPTIONS" ]; then
    while IFS= read -r line; do
        line="${line%%#*}"
        line="${line//[[:space:]]/}"
        [ -n "$line" ] || continue
        name="${line%%=*}"
        when="${line#*=}"
        if [ "$MODE" = "now" ] && [ "$(echo "$name" | tr 'A-Z_.' 'a-z--')" = "$(echo "$NOW_PACKAGE" | tr 'A-Z_.' 'a-z--')" ]; then
            continue
        fi
        if [[ "$when" > "$CUTOFF" ]]; then
            EXCEPTION_LINES+=("$name=$when")
        fi
    done < "$EXCEPTIONS"
fi
if [ "$MODE" = "now" ]; then
    EXCEPTION_LINES+=("$NOW_PACKAGE=$NOW")
fi

UV_ARGS=(--universal --python-version "$PYTHON_VERSION" --generate-hashes --exclude-newer "$CUTOFF")
for line in ${EXCEPTION_LINES[@]+"${EXCEPTION_LINES[@]}"}; do
    UV_ARGS+=(--exclude-newer-package "$line")
done
case "$MODE" in
    upgrade) UV_ARGS+=(--upgrade) ;;
    now) UV_ARGS+=(--upgrade-package "$NOW_PACKAGE") ;;
esac

# uv, from the dev lock (hash-checked), unless UV names one.
TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT
if [ -z "${UV:-}" ]; then
    awk '/^uv==/ {p=1; print; next} p && /^[[:space:]]+--hash=/ {print; next} p {exit}' "$DEV_LOCK" > "$TMP_DIR/uv-requirement.txt"
    if [ ! -s "$TMP_DIR/uv-requirement.txt" ]; then
        echo "No uv entry in $DEV_LOCK; set UV=/path/to/uv" >&2
        exit 1
    fi
    echo "Installing $(head -1 "$TMP_DIR/uv-requirement.txt" | cut -d' ' -f1) into a temporary environment..."
    python3 -m venv "$TMP_DIR/venv"
    "$TMP_DIR/venv/bin/python" -m pip install -q --disable-pip-version-check \
        --require-hashes --no-deps -r "$TMP_DIR/uv-requirement.txt"
    UV="$TMP_DIR/venv/bin/uv"
fi
# uv's cache stays in the temporary directory too.
export UV_CACHE_DIR="${UV_CACHE_DIR:-$TMP_DIR/uv-cache}"

# compile INPUT LOCK DESCRIPTION [extra uv args...]
compile() {
    local input="$1" lock="$2" what="$3"
    shift 3
    "$UV" pip compile "$input" "$@" "${UV_ARGS[@]}" -o "$lock" --quiet
    {
        echo "# GENERATED FILE, do not edit: edit $input, then run"
        echo "# scripts/refresh_dependency_lock.sh (docs/LOCAL-DEV.md)."
        echo "# $what"
        echo "# Exact versions with the SHA-256 of every file of each, for Python"
        echo "# $PYTHON_VERSION on Linux x86_64 and arm64; one universal resolution, so an"
        echo "# entry with a marker (after ';') is installed only where it holds."
        echo "# Releases uploaded before $CUTOFF (the ${COOLDOWN_DAYS}-day wait)."
        if [ ${#EXCEPTION_LINES[@]} -gt 0 ]; then
            echo "# Taken without the wait: each --exclude-newer-package in the command below."
        fi
        echo "# Install: pip install --require-hashes -r $lock"
        echo "#"
        cat "$lock"
    } > "$TMP_DIR/lock.txt"
    mv "$TMP_DIR/lock.txt" "$lock"
}

echo "Resolving with releases uploaded before $CUTOFF${EXCEPTION_LINES[0]+ (exceptions: ${EXCEPTION_LINES[*]})}..."
compile "$RUNTIME_IN" "$RUNTIME_LOCK" "What the server runs."
compile "$DEV_IN" "$DEV_LOCK" "The server's packages (as in $RUNTIME_LOCK) and the test tools." -c "$RUNTIME_LOCK"

if [ ${#EXCEPTION_LINES[@]} -gt 0 ]; then
    {
        echo "# Packages taken without the ${COOLDOWN_DAYS}-day wait, written by"
        echo "# scripts/refresh_dependency_lock.sh --now NAME. Each NAME=TIME line (UTC)"
        echo "# lets a refresh take NAME's releases uploaded before TIME; the script"
        echo "# drops a line once TIME is more than ${COOLDOWN_DAYS} days ago."
        printf '%s\n' "${EXCEPTION_LINES[@]}"
    } > "$EXCEPTIONS"
elif [ -f "$EXCEPTIONS" ]; then
    rm "$EXCEPTIONS"
fi

git --no-pager diff --stat -- "$RUNTIME_LOCK" "$DEV_LOCK" "$EXCEPTIONS" || true
