"""The local parallel test runner (backend/scripts/run_tests_parallel.py):
how it reads a shard's pytest output and decides the exit code. No real
pytest run happens here."""
from pathlib import Path

from backend.scripts import ci_test_shard, run_tests_parallel as rtp

PASSING = """\
..........                                                       [100%]
=============== 10 passed, 2 skipped, 1 warning in 12.34s ===============
"""
PASSING_QUIET = "10 passed, 2 skipped in 12.34s (0:00:12)\n"
FAILING = """\
=========================== short test summary info ============================
FAILED backend/tests/test_a.py::test_one - assert 1 == 2
ERROR backend/tests/test_b.py::test_two - RuntimeError: boom
======= 1 failed, 8 passed, 1 error in 3.00s =======
"""


def test_a_passing_log_is_read():
    result = rtp.parse_log(PASSING)
    assert (result["passed"], result["failed"], result["skipped"],
            result["errors"]) == (10, 0, 2, 0)
    assert result["seconds"] == 12.34
    assert result["failing"] == []


def test_the_quiet_form_of_the_last_line_is_read():
    result = rtp.parse_log(PASSING_QUIET)
    assert (result["passed"], result["skipped"]) == (10, 2)


def test_a_failing_log_names_the_failing_tests():
    result = rtp.parse_log(FAILING)
    assert (result["passed"], result["failed"], result["errors"]) == (8, 1, 1)
    assert result["failing"] == ["backend/tests/test_a.py::test_one",
                                 "backend/tests/test_b.py::test_two"]


def test_a_log_without_a_result_line_is_no_result():
    assert rtp.parse_log("collecting ...\nKilled\n") is None
    assert rtp.parse_log("") is None


def test_a_shard_is_ok_only_with_exit_zero_and_a_clean_result():
    clean = rtp.parse_log(PASSING)
    assert rtp.shard_ok(0, clean)
    assert not rtp.shard_ok(1, clean)
    assert not rtp.shard_ok(0, None)
    assert not rtp.shard_ok(0, rtp.parse_log(FAILING))
    assert not rtp.shard_ok(1, rtp.parse_log(FAILING))


def _shard(n, returncode, text, tmp_path):
    log = tmp_path / ("shard-%d.log" % n)
    log.write_text(text)
    return {"n": n, "returncode": returncode, "result": rtp.parse_log(text),
            "log": log, "seconds": 5.0}


def test_the_report_of_green_shards_totals_them_and_says_ok(tmp_path):
    shards = [_shard(1, 0, PASSING, tmp_path), _shard(2, 0, PASSING, tmp_path)]
    report, ok = rtp.format_report(shards, 20.0)
    assert ok
    last = report.splitlines()[-1]
    assert last.startswith("total: ok")
    assert "20 passed" in last and "4 skipped" in last
    assert "wall time 20s" in last


def test_the_report_of_a_failed_shard_has_ids_log_path_and_tail(tmp_path):
    shards = [_shard(1, 0, PASSING, tmp_path),
              _shard(2, 1, FAILING, tmp_path)]
    report, ok = rtp.format_report(shards, 9.0)
    assert not ok
    assert "backend/tests/test_a.py::test_one" in report
    assert "log: %s" % (tmp_path / "shard-2.log") in report
    assert "tail of the log" in report
    assert "1 failed, 8 passed" not in report.splitlines()[0]  # shard 1 ok
    assert report.splitlines()[-1].startswith("total: FAILED")


def test_a_shard_that_printed_no_result_fails_the_run(tmp_path):
    shards = [_shard(1, 0, PASSING, tmp_path),
              _shard(2, -9, "Killed\n", tmp_path)]
    report, ok = rtp.format_report(shards, 9.0)
    assert not ok
    assert "NO RESULT" in report


def test_a_shard_that_exits_nonzero_with_a_clean_log_fails_the_run(tmp_path):
    # e.g. the network guard sets the exit status at session end
    report, ok = rtp.format_report([_shard(1, 1, PASSING, tmp_path)], 1.0)
    assert not ok


def test_the_runner_uses_the_ci_split():
    files = ci_test_shard.split(ci_test_shard.test_files(), 5)
    for n in range(1, 6):
        expected = [f.relative_to(ci_test_shard.REPO_ROOT).as_posix()
                    for f in files[n - 1]]
        assert rtp.shard_files(n, 5) == expected


def test_the_runner_writes_nothing_into_the_repository():
    source = Path(rtp.__file__).read_text()
    assert '"no:cacheprovider"' in source


def test_the_shards_do_not_share_a_postgres_database():
    env = {"PATH": "/bin", "LOORE_TEST_POSTGRES_URL": "postgresql://x/y"}
    assert rtp.shard_environment(env) == {"PATH": "/bin"}
    assert "LOORE_TEST_POSTGRES_URL" in env  # the caller's is untouched


def test_a_shard_with_no_selected_test_is_not_a_failure():
    # `-- -k name` leaves the shards without the test deselected: exit 5
    nothing = rtp.parse_log("===== 4487 deselected, 3 warnings in 8.87s =====")
    assert rtp.shard_ok(5, nothing)
    assert not rtp.shard_ok(5, None)
