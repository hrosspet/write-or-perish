"""The monthly lock refresh (.github/workflows/dependency-lock-refresh.yml)
applies its patch only after scripts/check_dependency_lock_patch.py has
found that it changes nothing but LOCK_FILES.

- A patch made the way the workflow makes it (`git diff --cached
  --binary` after scripts/refresh_dependency_lock.sh) passes: changed
  locks, the exceptions file created or deleted, lock lines that start
  with "-- " or "++ ".
- Any other path, a rename or copy, a mode change, a symlink, a path
  with `..`, a file read under another name (in `diff --git` or after
  `---`), a lock deleted, a section without a `diff --git` header, or an
  empty patch fails.
- Every job of the workflow runs the check before `git apply`, and the
  push job's inline Python runs with -I.

Each case runs the script in a throwaway git repository with git's own
`git apply`; nothing here touches the network.
"""
import os
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_dependency_lock_patch.py"
WORKFLOW = REPO / ".github" / "workflows" / "dependency-lock-refresh.yml"

RUNTIME_LOCK = "backend/requirements.lock.txt"
DEV_LOCK = "backend/requirements-dev.lock.txt"
EXCEPTIONS = "backend/requirements.cooldown-exceptions.txt"


def _lock_files():
    """LOCK_FILES as the workflow states it."""
    m = re.search(r"^  LOCK_FILES: >-\n((?:    \S+\n)+)", WORKFLOW.read_text(), re.M)
    assert m, "LOCK_FILES not found in the workflow"
    return m.group(1).split()


LOCK_FILES = _lock_files()

# git with no user or system configuration, so a developer's settings
# (diff prefixes, hooks, signing) change nothing.
GIT_ENV = {
    "PATH": os.environ.get("PATH", ""),
    "HOME": "/nonexistent",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.org",
}


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, env=GIT_ENV, check=True,
                          capture_output=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A checkout with both locks and some other tracked files."""
    root = tmp_path / "repo"
    (root / "backend").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / RUNTIME_LOCK).write_text("# lock\nalpha==1.0 \\\n    --hash=sha256:aa\n")
    (root / DEV_LOCK).write_text("# dev lock\nalpha==1.0 \\\n    --hash=sha256:aa\n")
    (root / "backend" / "app.py").write_text("print('app')\n")
    (root / ".github" / "workflows" / "deploy.yml").write_text("name: Deploy\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


def _patch_from(repo, tmp_path, *extra_diff_args):
    """The staged change as the workflow collects it, then a clean tree."""
    patch = tmp_path / "dependency-lock.patch"
    patch.write_bytes(_git(repo, "diff", "--cached", "--binary", *extra_diff_args))
    _git(repo, "reset", "-q", "--hard")
    _git(repo, "clean", "-qfd")
    return patch


def _check(repo, patch):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(patch), *LOCK_FILES],
        cwd=repo, env=GIT_ENV, capture_output=True, text=True, timeout=60)


def _written(tmp_path, text):
    patch = tmp_path / "hand.patch"
    patch.write_text(text)
    return patch


# --- what the refresh produces passes ----------------------------------------

def test_workflow_lists_the_three_lock_files():
    assert LOCK_FILES == [RUNTIME_LOCK, DEV_LOCK, EXCEPTIONS]


def test_changed_locks_pass_and_apply(repo, tmp_path):
    (repo / RUNTIME_LOCK).write_text("# lock\nalpha==2.0 \\\n    --hash=sha256:bb\n")
    (repo / DEV_LOCK).write_text("# dev lock\nalpha==2.0 \\\n    --hash=sha256:bb\n")
    _git(repo, "add", "-A", "--", RUNTIME_LOCK, DEV_LOCK)
    patch = _patch_from(repo, tmp_path)

    result = _check(repo, patch)

    assert result.returncode == 0, result.stderr
    _git(repo, "apply", str(patch))
    assert "alpha==2.0" in (repo / RUNTIME_LOCK).read_text()


def test_exceptions_file_created_passes(repo, tmp_path):
    (repo / RUNTIME_LOCK).write_text("# lock\nalpha==2.0 \\\n    --hash=sha256:bb\n")
    (repo / EXCEPTIONS).write_text("alpha=2026-12-01T00:00:00Z\n")
    _git(repo, "add", "-A", "--", RUNTIME_LOCK, EXCEPTIONS)
    patch = _patch_from(repo, tmp_path)

    result = _check(repo, patch)

    assert result.returncode == 0, result.stderr


def test_exceptions_file_deleted_passes(repo, tmp_path):
    (repo / EXCEPTIONS).write_text("alpha=2026-12-01T00:00:00Z\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "exception")
    (repo / EXCEPTIONS).unlink()
    _git(repo, "add", "-A", "--", EXCEPTIONS)
    patch = _patch_from(repo, tmp_path)

    result = _check(repo, patch)

    assert result.returncode == 0, result.stderr


def test_lock_lines_that_look_like_headers_pass(repo, tmp_path):
    # In the patch, the removed line reads "--- a/backend/app.py" and the
    # added one "+++ b/backend/app.py": hunk lines, not header lines.
    (repo / RUNTIME_LOCK).write_text("# lock\n-- a/backend/app.py\nalpha==1.0\n")
    _git(repo, "commit", "-qam", "odd lines")
    (repo / RUNTIME_LOCK).write_text("# lock\n++ b/backend/app.py\nalpha==2.0\n")
    _git(repo, "add", "-A", "--", RUNTIME_LOCK)
    patch = _patch_from(repo, tmp_path)
    assert b"\n--- a/backend/app.py\n" in patch.read_bytes()
    assert b"\n+++ b/backend/app.py\n" in patch.read_bytes()

    result = _check(repo, patch)

    assert result.returncode == 0, result.stderr
    _git(repo, "apply", str(patch))
    assert (repo / RUNTIME_LOCK).read_text() == "# lock\n++ b/backend/app.py\nalpha==2.0\n"
    assert (repo / "backend" / "app.py").read_text() == "print('app')\n"


def test_exceptions_constant_is_the_refresh_scripts_file():
    script = SCRIPT.read_text()
    refresh = (REPO / "scripts" / "refresh_dependency_lock.sh").read_text()
    assert f'EXCEPTIONS = b"{EXCEPTIONS}"' in script
    assert f'EXCEPTIONS="{EXCEPTIONS}"' in refresh
    assert EXCEPTIONS in LOCK_FILES


# --- anything else fails -------------------------------------------------------

def _assert_refused(result, *words):
    assert result.returncode == 1, result.stdout + result.stderr
    assert "The lock patch was not applied" in result.stderr
    for word in words:
        assert word in result.stderr


# A git that refuses to read the patch at all refuses it too.
GIT_REFUSED = "git apply --numstat failed"


@pytest.mark.parametrize("path", [
    "re.py",
    "backend/app.py",
    ".github/workflows/deploy.yml",
    "backend/requirements.txt",
])
def test_other_path_next_to_a_lock_fails(repo, tmp_path, path):
    (repo / RUNTIME_LOCK).write_text("# lock\nalpha==2.0 \\\n    --hash=sha256:bb\n")
    (repo / path).write_text("changed\n")
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path)

    _assert_refused(_check(repo, patch), f"not a lock file: {path}")


def test_lock_turned_into_symlink_fails(repo, tmp_path):
    (repo / DEV_LOCK).unlink()
    os.symlink("app.py", repo / DEV_LOCK)
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path)

    _assert_refused(_check(repo, patch), "create mode 120000")


def test_exceptions_file_as_symlink_fails(repo, tmp_path):
    os.symlink("app.py", repo / EXCEPTIONS)
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path)

    _assert_refused(_check(repo, patch), "create mode 120000")


def test_mode_change_fails(repo, tmp_path):
    (repo / RUNTIME_LOCK).chmod(0o755)
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path)

    _assert_refused(_check(repo, patch), "mode change")


def test_rename_onto_a_lock_file_fails(repo, tmp_path):
    (repo / "backend" / "app.py").rename(repo / EXCEPTIONS)
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path, "-M")

    _assert_refused(_check(repo, patch), "rename")


def test_copy_onto_a_lock_file_fails(repo, tmp_path):
    (repo / EXCEPTIONS).write_text((repo / "backend" / "app.py").read_text())
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path, "-C", "--find-copies-harder")

    _assert_refused(_check(repo, patch), "copy")


def test_other_file_read_into_a_lock_fails(repo, tmp_path):
    # `git apply` accepts this: it reads backend/app.py and writes the
    # lock. --numstat names only the lock.
    patch = _written(tmp_path, (
        f"diff --git a/backend/app.py b/{RUNTIME_LOCK}\n"
        "index 1111111..2222222 100644\n"
        "--- a/backend/app.py\n"
        f"+++ b/{RUNTIME_LOCK}\n"
        "@@ -1 +1 @@\n"
        "-print('app')\n"
        "+alpha==2.0\n"))

    result = _check(repo, patch)

    _assert_refused(result)
    assert ("not a lock file: diff --git a/backend/app.py" in result.stderr
            or GIT_REFUSED in result.stderr)


def test_lock_header_with_another_file_after_dashes_fails(repo, tmp_path):
    # `git apply` reads the file named after `---`; --numstat and
    # --summary show only the lock.
    patch = _written(tmp_path, (
        f"diff --git a/{RUNTIME_LOCK} b/{RUNTIME_LOCK}\n"
        "index d3468bb..1111111 100644\n"
        "--- a/backend/app.py\n"
        f"+++ b/{RUNTIME_LOCK}\n"
        "@@ -1 +1 @@\n"
        "-print('app')\n"
        "+alpha==2.0\n"))

    _assert_refused(_check(repo, patch),
                    "not the file of its diff --git line: --- a/backend/app.py")


def test_exceptions_file_from_another_file_then_deleted_fails(repo, tmp_path):
    patch = _written(tmp_path, (
        f"diff --git a/{EXCEPTIONS} b/{EXCEPTIONS}\n"
        "index d3468bb..1111111 100644\n"
        "--- a/backend/app.py\n"
        f"+++ b/{EXCEPTIONS}\n"
        "@@ -1 +1 @@\n"
        "-print('app')\n"
        "+x\n"
        f"diff --git a/{EXCEPTIONS} b/{EXCEPTIONS}\n"
        "deleted file mode 100644\n"
        "index 1111111..0000000\n"
        f"--- a/{EXCEPTIONS}\n"
        "+++ /dev/null\n"
        "@@ -1 +0,0 @@\n"
        "-x\n"))

    _assert_refused(_check(repo, patch),
                    "not the file of its diff --git line: --- a/backend/app.py")


def test_one_lock_written_from_the_other_fails(repo, tmp_path):
    patch = _written(tmp_path, (
        f"diff --git a/{RUNTIME_LOCK} b/{RUNTIME_LOCK}\n"
        "index 1111111..2222222 100644\n"
        f"--- a/{DEV_LOCK}\n"
        f"+++ b/{RUNTIME_LOCK}\n"
        "@@ -1 +1 @@\n"
        "-# dev lock\n"
        "+# lock\n"))

    _assert_refused(_check(repo, patch),
                    f"not the file of its diff --git line: --- a/{DEV_LOCK}")


@pytest.mark.parametrize("lock", [RUNTIME_LOCK, DEV_LOCK])
def test_lock_deleted_fails(repo, tmp_path, lock):
    (repo / lock).unlink()
    _git(repo, "add", "-A")
    patch = _patch_from(repo, tmp_path)

    _assert_refused(_check(repo, patch),
                    f"not a plain change of a lock file: delete mode 100644 {lock}")


def test_section_without_diff_git_header_fails(repo, tmp_path):
    (repo / RUNTIME_LOCK).write_text("# lock\nalpha==2.0 \\\n    --hash=sha256:bb\n")
    _git(repo, "add", "-A", "--", RUNTIME_LOCK)
    patch = _patch_from(repo, tmp_path)
    with open(patch, "a") as f:
        f.write(f"--- a/{DEV_LOCK}\n"
                f"+++ b/{DEV_LOCK}\n"
                "@@ -1 +1 @@\n"
                "-# dev lock\n"
                "+# changed\n")

    _assert_refused(_check(repo, patch), "2 files changed, 1 `diff --git` headers")


def test_symlink_mode_in_index_line_fails(repo, tmp_path):
    patch = _written(tmp_path, (
        f"diff --git a/{RUNTIME_LOCK} b/{RUNTIME_LOCK}\n"
        "index 1111111..2222222 120000\n"
        f"--- a/{RUNTIME_LOCK}\n"
        f"+++ b/{RUNTIME_LOCK}\n"
        "@@ -1 +1 @@\n"
        "-# lock\n"
        "+backend/app.py\n"))

    _assert_refused(_check(repo, patch), "not a regular file: index 1111111..2222222 120000")


def test_parent_directory_path_fails(repo, tmp_path):
    patch = _written(tmp_path, (
        "diff --git a/../outside.txt b/../outside.txt\n"
        "new file mode 100644\n"
        "index 0000000..1111111\n"
        "--- /dev/null\n"
        "+++ b/../outside.txt\n"
        "@@ -0,0 +1 @@\n"
        "+x\n"))

    result = _check(repo, patch)

    _assert_refused(result)
    assert ("path outside the checkout: ../outside.txt" in result.stderr
            or GIT_REFUSED in result.stderr)


def test_traditional_diff_of_another_file_fails(repo, tmp_path):
    patch = _written(tmp_path, (
        "--- a/backend/app.py\n"
        "+++ b/backend/app.py\n"
        "@@ -1 +1 @@\n"
        "-print('app')\n"
        "+print('changed')\n"))

    _assert_refused(_check(repo, patch), "not a lock file: backend/app.py")


def test_empty_patch_fails(repo, tmp_path):
    _assert_refused(_check(repo, _written(tmp_path, "")), GIT_REFUSED)


def test_no_lock_files_given_is_a_usage_error(repo, tmp_path):
    result = subprocess.run([sys.executable, "-I", str(SCRIPT), "x.patch"],
                            cwd=repo, env=GIT_ENV, capture_output=True, text=True)
    assert result.returncode == 2


# --- the workflow runs the check ------------------------------------------------

def _job(name):
    text = WORKFLOW.read_text()
    m = re.search(rf"^  {name}:\n(.*?)(?=^  \S|\Z)", text, re.M | re.S)
    assert m, name
    return m.group(1)


@pytest.mark.parametrize("job, patch", [
    ("check", "dependency-lock.patch"),
    ("push-branch", '"$PATCH"'),
])
def test_every_apply_comes_after_the_check(job, patch):
    body = _job(job)
    check = f"python3 -I scripts/check_dependency_lock_patch.py {patch} $LOCK_FILES"
    apply = f"git apply {patch}"
    assert body.count("git apply") == 1
    assert check in body
    assert body.index(check) < body.index(apply)


def test_inline_python_is_isolated():
    text = WORKFLOW.read_text()
    assert "python3 -I - <<'PY'" in text
    assert not re.search(r"python3? - ", text)


@pytest.mark.parametrize("job", ["refresh", "check", "push-branch"])
def test_checkouts_keep_no_token(job):
    body = _job(job)
    assert "persist-credentials: false" in body
