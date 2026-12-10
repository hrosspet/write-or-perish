"""The CI split of the backend tests (backend/scripts/ci_test_shard.py)."""
from backend.scripts import ci_test_shard

TOTAL = 5


def test_every_test_file_is_in_exactly_one_shard():
    files = ci_test_shard.test_files()
    assert files
    shards = ci_test_shard.split(files, TOTAL)
    placed = [f for shard in shards for f in shard]
    assert sorted(placed) == sorted(files)
    assert len(placed) == len(set(placed))


def test_the_split_is_deterministic():
    files = ci_test_shard.test_files()
    assert ci_test_shard.split(files, TOTAL) == ci_test_shard.split(
        list(reversed(files)), TOTAL)


def test_no_shard_is_empty():
    shards = ci_test_shard.split(ci_test_shard.test_files(), TOTAL)
    assert all(shards)


def test_shards_are_balanced_by_weight_not_count():
    files = ci_test_shard.test_files()
    loads = [sum(ci_test_shard.weight(f) for f in s)
             for s in ci_test_shard.split(files, TOTAL)]
    assert max(loads) - min(loads) <= max(
        ci_test_shard.weight(f) for f in files)


def test_a_new_file_lands_in_one_shard(tmp_path):
    for i in range(7):
        (tmp_path / f"test_f{i}.py").write_text("def test_a():\n    pass\n" * (i + 1))
    files = ci_test_shard.test_files(tmp_path)
    shards = ci_test_shard.split(files, 3)
    assert sorted(f for s in shards for f in s) == files


def test_a_shard_lists_its_files_in_path_order(capsys):
    for n in range(1, TOTAL + 1):
        assert ci_test_shard.main(["x", str(n), str(TOTAL)]) == 0
        lines = capsys.readouterr().out.split()
        assert lines and lines == sorted(lines)


def test_both_pytest_file_patterns_are_found(tmp_path):
    (tmp_path / "test_a.py").write_text("")
    (tmp_path / "b_test.py").write_text("")
    (tmp_path / "helper.py").write_text("")
    names = [f.name for f in ci_test_shard.test_files(tmp_path)]
    assert names == ["b_test.py", "test_a.py"]


def test_the_script_finds_every_file_pytest_collects():
    import subprocess
    import sys
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "backend/tests", "--collect-only",
         "-q", "-p", "no:cacheprovider", "--ignore",
         "backend/tests/test_ci_test_shard.py"],
        cwd=ci_test_shard.REPO_ROOT, capture_output=True, text=True,
        check=True).stdout
    collected = {line.split("::")[0] for line in out.splitlines()
                 if "::" in line}
    ours = {f.relative_to(ci_test_shard.REPO_ROOT).as_posix()
            for f in ci_test_shard.test_files()}
    assert collected
    assert collected <= ours
