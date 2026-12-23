#!/usr/bin/env python3
"""Fails unless a patch changes only the named files.

Usage (from the top of the checkout the patch is for):

    python3 -I scripts/check_dependency_lock_patch.py PATCH FILE...

.github/workflows/dependency-lock-refresh.yml runs it before each
`git apply` of the lock patch, with FILE... = its LOCK_FILES. The patch
passes only when it is a git diff (`git diff --binary`, as the workflow
makes it) in which every file is one of FILE..., as a regular file
(mode 100644) that is changed in place: no other path, no rename or
copy, no mode change, no symlink or submodule, no `..`. Only the
exceptions file (EXCEPTIONS, which scripts/refresh_dependency_lock.sh
writes while an exception is active and removes after) may also be
created or deleted.

The paths are the ones `git apply` itself reports (--numstat and
--summary), plus the names in each file's header lines (`diff --git`,
`---`, `+++`): `git apply` reads the file named after `---` and writes
the one after `+++`, and --numstat shows only the second.
"""
import subprocess
import sys

REGULAR_FILE = b"100644"
EXCEPTIONS = b"backend/requirements.cooldown-exceptions.txt"

# The lines a file's header may have between `diff --git` and its first
# hunk, for a regular file changed, created or deleted.
HEADER_LINES = (b"index ", b"new file mode ", b"deleted file mode ", b"--- ", b"+++ ")


def git_apply(*args):
    result = subprocess.run(["git", "apply", *args], capture_output=True)
    if result.returncode != 0:
        err = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"git apply {args[0]} failed: {err}")
    return result.stdout


def shown(line):
    return line.decode("utf-8", "replace").strip()


def unsafe(path):
    parts = path.split(b"/")
    return path.startswith(b"/") or any(p in (b"", b".", b"..") for p in parts)


def numstat_paths(patch):
    """The path of each file the patch changes, as `git apply` reads it."""
    # One NUL-terminated "added<TAB>deleted<TAB>path" record per file. With
    # -z the path is not quoted.
    records = git_apply("--numstat", "-z", patch).split(b"\0")
    if records and records[-1] == b"":
        records.pop()
    paths = []
    for record in records:
        fields = record.split(b"\t", 2)
        # A record of another shape is kept whole, and is no allowed path.
        paths.append(fields[2] if len(fields) == 3 and fields[2] else record)
    return paths


def numstat_problems(paths, allowed):
    """Each file the patch writes or deletes must be one of `allowed`."""
    if not paths:
        return ["the patch changes no file"]
    found = []
    for path in paths:
        if unsafe(path):
            found.append(f"path outside the checkout: {shown(path)}")
        elif path not in allowed:
            found.append(f"not a lock file: {shown(path)}")
    return found


def summary_problems(patch, allowed):
    """Nothing renamed, copied, rewritten or with a changed mode, and only
    the exceptions file created or deleted (a regular file). A plain
    change prints nothing."""
    found = []
    for line in git_apply("--summary", patch).splitlines():
        line = line.strip()
        words = line.split(b" ", 3)
        if not line or (len(words) == 4 and words[0] in (b"create", b"delete")
                        and words[1] == b"mode" and words[2] == REGULAR_FILE
                        and words[3] == EXCEPTIONS and EXCEPTIONS in allowed):
            continue
        found.append(f"not a plain change of a lock file: {shown(line)}")
    return found


def header_problems(patch, allowed, files):
    """Each file's header names one allowed path: in `diff --git` (both
    sides) and after `---` and `+++` (or /dev/null). Each name loses its
    first component (a/, b/), as `git apply` -p1 does. The header ends at
    the first hunk (`@@`); hunk lines are not read, so a removed line
    that starts with "-- " is not taken for a header. There must be one
    `diff --git` header per file `git apply` reports: a section in
    another format (a plain `---`/`+++` diff) adds a file without one."""
    found = []
    headers = 0
    path = None          # the file of the header being read; None in a hunk
    with open(patch, "rb") as f:
        for line in f:
            line = line.rstrip(b"\n")
            if line.startswith(b"diff --git "):
                headers += 1
                names = line[len(b"diff --git "):].split(b" ")
                paths = {name.partition(b"/")[2] for name in names}
                path = paths.pop() if len(names) == 2 and len(paths) == 1 else b""
                if path not in allowed:
                    found.append(f"not a lock file: {shown(line)}")
            elif path is not None and line.startswith(b"@@"):
                path = None
            elif path is not None:
                problem = header_line_problem(line, path)
                if problem:
                    found.append(f"{problem}: {shown(line)}")
    if headers != files:
        found.append(f"{files} files changed, {headers} `diff --git` headers")
    return found


def header_line_problem(line, path):
    """What is wrong with a line of the header of `path`, or None."""
    if not line.startswith(HEADER_LINES):
        return "not a plain change of a lock file"
    # "index OLD..NEW MODE" for a change in place; no mode when the file
    # is created or deleted.
    if line.startswith(b"index ") and line.split(b" ")[2:] not in ([], [REGULAR_FILE]):
        return "not a regular file"
    if line.startswith((b"--- ", b"+++ ")):
        name = line[4:].split(b"\t", 1)[0]
        if name != b"/dev/null" and name.partition(b"/")[2] != path:
            return "not the file of its diff --git line"
    return None


def problems(patch, allowed):
    """What is wrong with the patch; an empty list when it may be applied."""
    allowed = {name.encode() for name in allowed}
    paths = numstat_paths(patch)
    return (numstat_problems(paths, allowed)
            + summary_problems(patch, allowed)
            + header_problems(patch, allowed, len(paths)))


def main(argv):
    if len(argv) < 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    patch, allowed = argv[1], argv[2:]
    try:
        found = problems(patch, allowed)
    except ValueError as e:
        found = [str(e)]
    if found:
        print("The lock patch was not applied:", file=sys.stderr)
        for problem in found:
            print(f"  {problem}", file=sys.stderr)
        print("It may change only: " + " ".join(allowed), file=sys.stderr)
        return 1
    print("The lock patch changes only the lock files.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
