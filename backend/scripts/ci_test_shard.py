"""Print the backend test files one CI shard runs.

    python backend/scripts/ci_test_shard.py N TOTAL

lists, one path per line in path order, the test files
(backend/tests/**/test_*.py and *_test.py, as pytest collects them) of
shard N of TOTAL (N from 1). The CI job runs
`pytest $(python backend/scripts/ci_test_shard.py N TOTAL)`.

Files are shared out so the shards take about the same time, not the same
number of files: each file has a weight, and files, heaviest first, each go
to the shard with the least weight so far (ties: the lowest shard number).
The result depends only on the files' names and contents, so every CI job
computes the same split, and a new test file falls into exactly one shard
without anyone editing a list.

HEURISTIC: the weight of a file is the number of `def test_` lines in it
(a parametrized test counts once), as a stand-in for the time it takes.
Standard library only: it runs before anything is installed that it needs.
"""
import re
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent.parent / "tests"
REPO_ROOT = TESTS_DIR.parent.parent
_TEST_DEF = re.compile(r"^\s*(?:async\s+)?def\s+test_", re.MULTILINE)


# pytest's default python_files (no pytest.ini or setup.cfg overrides it).
PATTERNS = ("test_*.py", "*_test.py")


def test_files(tests_dir=TESTS_DIR):
    found = {f for pattern in PATTERNS for f in tests_dir.rglob(pattern)}
    return sorted(found)


def weight(path):
    # At least 1, so a file with no `def test_` line still counts.
    text = path.read_text(encoding="utf-8", errors="replace")
    return max(1, len(_TEST_DEF.findall(text)))


def split(files, total, weight_of=weight):
    """Return `total` lists of files, balanced by weight."""
    if total < 1:
        raise ValueError("total must be at least 1")
    ordered = sorted(files, key=lambda f: (-weight_of(f), str(f)))
    shards = [[] for _ in range(total)]
    loads = [0] * total
    for f in ordered:
        i = loads.index(min(loads))
        shards[i].append(f)
        loads[i] += weight_of(f)
    return [sorted(s) for s in shards]


def main(argv):
    if len(argv) != 3:
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 2
    n, total = int(argv[1]), int(argv[2])
    if not 1 <= n <= total:
        print("N must be from 1 to TOTAL", file=sys.stderr)
        return 2
    for f in split(test_files(), total)[n - 1]:
        print(f.relative_to(REPO_ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
