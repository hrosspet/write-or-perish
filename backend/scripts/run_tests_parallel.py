"""Run the backend tests as the CI shards, all at the same time.

    python backend/scripts/run_tests_parallel.py [--shards 5] [-- PYTEST ARGS]

Starts one pytest process per shard (the file lists are the ones
backend/scripts/ci_test_shard.py gives CI), from the repository root, with
this environment and this interpreter. Each process writes to its own log
file in a temporary folder outside the repository. When all have finished
it prints, per shard, the counts, the time and for a failed shard the
failing test ids, the tail of its log and the log's path; then one total
line. The exit code is 0 only if every shard ran and none failed.
Ctrl-C stops all the processes.

One variable is removed from the shards' environment: LOORE_TEST_POSTGRES_URL.
The Postgres tests that read it drop and create every table in that one
database, so five processes would wipe each other's tables. Without it
they skip, as in CI; run them with the single process.

Nothing is written into the repository: pytest's cache is off (five
processes would race on .pytest_cache). When a result looks odd, the
reference is the single process: `cd backend && python -m pytest`.

HEURISTIC: the default of 5 shards is the number CI uses, so a shard here
is the same set of files as a CI job; it is not tuned to this machine.
Standard library only.
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ci_test_shard  # noqa: E402

DEFAULT_SHARDS = 5
LOG_TAIL_LINES = 15
_COUNT_WORDS = {"passed": "passed", "failed": "failed", "skipped": "skipped",
                "error": "errors", "errors": "errors", "xfailed": "xfailed",
                "xpassed": "xpassed", "deselected": "deselected"}
_COUNT = re.compile(r"(\d+) (passed|failed|skipped|errors?|xfailed|xpassed"
                    r"|deselected|warnings?|rerun)\b")
# pytest's last line: "=== 3 failed, 10 passed in 1.23s (0:00:01) ===",
# or, with -q, the same without the equals signs.
_SUMMARY = re.compile(r"^=*\s*(?P<counts>(?:\d+ [a-z]+(?:, )?)+)"
                      r" in (?P<secs>[\d.]+)s\b.*$")
_FAILURE_LINE = re.compile(r"^(FAILED|ERROR) (\S+)")


def parse_log(text):
    """Return {'passed': n, 'failed': n, 'skipped': n, 'errors': n,
    'seconds': float, 'failing': [ids]}, or None when the log has no
    pytest result line (the process died or was killed)."""
    summary = None
    failing = []
    for line in text.splitlines():
        m = _SUMMARY.match(line.strip())
        if m:
            summary = m
        m = _FAILURE_LINE.match(line)
        if m:
            failing.append(m.group(2))
    if summary is None:
        return None
    result = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0,
              "seconds": float(summary.group("secs")), "failing": failing}
    for number, word in _COUNT.findall(summary.group("counts")):
        key = _COUNT_WORDS.get(word)
        if key in result:
            result[key] += int(number)
    return result


# pytest's exit code 5 is "no test was collected": a shard with none of the
# tests a `-k` or `-m` picks. It is not a failure when the log shows none.
OK_EXIT_CODES = (0, 5)


def shard_ok(returncode, result):
    return (returncode in OK_EXIT_CODES and result is not None
            and result["failed"] == 0 and result["errors"] == 0)


# Variables that name one resource the tests rebuild from scratch.
SHARED_RESOURCE_VARIABLES = ("LOORE_TEST_POSTGRES_URL",)


def shard_environment(environ):
    """The environment of a shard: the caller's, without the variables
    that name a database the tests drop and recreate."""
    return {k: v for k, v in environ.items()
            if k not in SHARED_RESOURCE_VARIABLES}


def shard_files(n, total):
    return [f.relative_to(ci_test_shard.REPO_ROOT).as_posix()
            for f in ci_test_shard.split(ci_test_shard.test_files(),
                                         total)[n - 1]]


def format_report(shards, wall_seconds):
    """shards: list of dicts with n, returncode, result, log (a Path) and
    seconds. Returns (report text, all_ok)."""
    lines = []
    totals = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    all_ok = True
    for s in shards:
        result = s["result"]
        ok = shard_ok(s["returncode"], result)
        all_ok = all_ok and ok
        if result is None:
            lines.append("shard %d: NO RESULT (exit %s) after %.0fs  log: %s"
                         % (s["n"], s["returncode"], s["seconds"], s["log"]))
        else:
            for k in totals:
                totals[k] += result[k]
            lines.append("shard %d: %s  %d passed, %d failed, %d errors, "
                         "%d skipped in %.0fs"
                         % (s["n"], "ok " if ok else "FAILED", result["passed"],
                            result["failed"], result["errors"],
                            result["skipped"], result["seconds"]))
            if not ok and s["returncode"] not in (0, 1):
                lines.append("  pytest exit code %s" % s["returncode"])
        if not ok:
            for test_id in (result or {}).get("failing", []):
                lines.append("  " + test_id)
            lines.append("  log: %s" % s["log"])
            lines.append("  --- tail of the log ---")
            try:
                tail = s["log"].read_text(errors="replace").splitlines()
            except OSError:
                tail = []
            lines.extend("  | " + t for t in tail[-LOG_TAIL_LINES:])
    lines.append("total: %s  %d passed, %d failed, %d errors, %d skipped; "
                 "wall time %.0fs"
                 % ("ok" if all_ok else "FAILED", totals["passed"],
                    totals["failed"], totals["errors"], totals["skipped"],
                    wall_seconds))
    return "\n".join(lines), all_ok


def _stop(procs):
    for p in procs:
        if p["proc"].poll() is None:
            try:
                os.killpg(p["proc"].pid, signal.SIGTERM)
            except OSError:
                pass
    for p in procs:
        try:
            p["proc"].wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p["proc"].pid, signal.SIGKILL)
            except OSError:
                pass


def run(total, extra_args, log_dir):
    """Start every shard, wait, return the shards' records."""
    repo = ci_test_shard.REPO_ROOT
    procs = []
    env = shard_environment(os.environ)
    started = time.monotonic()
    try:
        for n in range(1, total + 1):
            files = shard_files(n, total)
            log = Path(log_dir) / ("shard-%d.log" % n)
            cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider",
                   *extra_args, *files]
            handle = open(log, "w")
            # Own process group: Ctrl-C stops the children together with
            # the processes some tests start.
            proc = subprocess.Popen(cmd, cwd=repo, env=env, stdout=handle,
                                    stderr=subprocess.STDOUT,
                                    start_new_session=True)
            procs.append({"n": n, "proc": proc, "log": log, "handle": handle,
                          "ended": None})
        while any(p["ended"] is None for p in procs):
            for p in procs:
                if p["ended"] is None and p["proc"].poll() is not None:
                    p["ended"] = time.monotonic()
            time.sleep(0.5)
    except BaseException:
        _stop(procs)
        raise
    finally:
        for p in procs:
            p["handle"].close()
    shards = []
    for p in procs:
        text = p["log"].read_text(errors="replace")
        shards.append({"n": p["n"], "returncode": p["proc"].returncode,
                       "result": parse_log(text), "log": p["log"],
                       "seconds": p["ended"] - started})
    return shards


def main(argv):
    argv = list(argv)
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    parser = argparse.ArgumentParser(
        description="Run the backend test shards at the same time.",
        epilog="Extra pytest arguments go after --.")
    parser.add_argument("--shards", type=int, default=DEFAULT_SHARDS)
    args = parser.parse_args(argv)
    if args.shards < 1:
        parser.error("--shards must be at least 1")
    for name in SHARED_RESOURCE_VARIABLES:
        if name in os.environ:
            print("%s is set: not passed to the shards (their Postgres "
                  "tests skip); run those with the single process." % name)
    log_dir = tempfile.mkdtemp(prefix="wop-parallel-tests-")
    print("%d shards started; logs in %s" % (args.shards, log_dir),
          flush=True)
    started = time.monotonic()
    try:
        shards = run(args.shards, extra, log_dir)
    except KeyboardInterrupt:
        print("interrupted; all shards stopped (logs: %s)" % log_dir)
        return 130
    report, ok = format_report(shards, time.monotonic() - started)
    print(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
