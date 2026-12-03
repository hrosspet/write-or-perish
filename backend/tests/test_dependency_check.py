"""The daily check of the locked Python packages against published
advisories (backend/utils/dependency_check.py): it reports by email and
in the terminal, never on GitHub.

OSV is a stand-in (FakeOSV): no test connects outside this machine
(network_guard). The packages and advisory ids are made up. Time is
passed in; the state of the last email is kept in this process (the
config has TESTING) or in a FakeRedis.
"""
import ast
import os
import pathlib
import subprocess
import sys
import textwrap
from unittest.mock import MagicMock

import click
import pytest
from flask import Flask

from backend.tests.fake_redis import FakeRedis
from backend.utils import dependency_check as dc

ROOT = pathlib.Path(__file__).resolve().parents[1]
DAY = 24 * 3600

LOCK = """\
# GENERATED FILE, do not edit: edit backend/requirements.txt, then run
# scripts/refresh_dependency_lock.sh (docs/LOCAL-DEV.md).
#
alpha-pkg==1.0.0 \\
    --hash=sha256:aaaa \\
    --hash=sha256:bbbb
    # via -r backend/requirements.txt
Beta_Pkg==2.1 \\
    --hash=sha256:cccc
    # via
    #   alpha-pkg
    #   gamma
winonly==0.4.6 ; sys_platform == 'win32' \\
    --hash=sha256:dddd
    # via click
cpy-only==3.0 ; platform_python_implementation == 'CPython' \\
    --hash=sha256:eeee
nopypy==1.1 ; implementation_name != 'PyPy' and platform_python_implementation != 'PyPy' \\
    --hash=sha256:ffff
extras-pkg[flask]==2.0.0 \\
    --hash=sha256:9999
alpha-pkg==1.0.0 \\
    --hash=sha256:aaaa
"""

REQUIREMENTS = """\
# ranges
alpha-pkg>=1.0,<1.1
beta-pkg
"""


def cfg(**kw):
    c = {"TESTING": True, "DEPENDENCY_CHECK_ENABLED": True,
         "SPEND_ALERT_EMAIL": "ops@example.com",
         "FRONTEND_URL": "https://loore.org"}
    c.update(kw)
    return c


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class FakeOSV:
    """OSV's querybatch and vulns endpoints. *vulns*: {(name, version):
    [id, ...]}; *records*: {id: record} (a default record otherwise);
    *fail*: an exception every request raises."""

    def __init__(self, vulns=None, records=None, fail=None, status=200,
                 detail_fail=None):
        self.vulns = dict(vulns or {})
        self.records = dict(records or {})
        self.fail = fail
        self.status = status
        self.detail_fail = detail_fail
        self.posts = []
        self.gets = []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        assert timeout, "every request has a timeout"
        if self.fail:
            raise self.fail
        if self.status != 200:
            return FakeResponse(self.status, {})
        results = []
        for q in json["queries"]:
            assert q["package"]["ecosystem"] == "PyPI"
            ids = self.vulns.get((q["package"]["name"], q["version"]), [])
            results.append({"vulns": [{"id": i, "modified": "2026-11-01"}
                                      for i in ids]} if ids else {})
        return FakeResponse(200, {"results": results})

    def get(self, url, timeout=None):
        self.gets.append((url, timeout))
        assert timeout, "every request has a timeout"
        if self.fail or self.detail_fail:
            raise self.fail or self.detail_fail
        advisory_id = url.rsplit("/", 1)[1]
        return FakeResponse(200, self.records.get(advisory_id, {
            "id": advisory_id, "summary": f"Problem {advisory_id}",
            "affected": [{"package": {"ecosystem": "PyPI",
                                      "name": "Alpha_Pkg"},
                          "ranges": [{"type": "ECOSYSTEM", "events": [
                              {"introduced": "0"}, {"fixed": "1.0.5"}]}]}],
        }))


@pytest.fixture(autouse=True)
def clean_state():
    dc._local_state.clear()
    yield
    dc._local_state.clear()


@pytest.fixture
def lock(tmp_path):
    path = tmp_path / "requirements.lock.txt"
    path.write_text(LOCK)
    req = tmp_path / "requirements.txt"
    req.write_text(REQUIREMENTS)
    return {"lock_path": path, "requirements_path": req}


def run(lock, osv, send, now, config=None):
    return dc.check_and_report(config or cfg(), now=now, http=osv,
                               send_email=send, **lock)


# --- reading the lock --------------------------------------------------------

def test_parses_entries_and_ignores_hashes_comments_and_markers():
    entries, skipped = dc.parse_lock(LOCK)
    assert entries == [("alpha-pkg", "1.0.0"), ("beta-pkg", "2.1"),
                       ("cpy-only", "3.0"), ("nopypy", "1.1"),
                       ("extras-pkg", "2.0.0")]
    assert skipped == ["winonly"]


def test_skips_entries_whose_marker_excludes_linux_only():
    entries, skipped = dc.parse_lock(
        "a==1 ; sys_platform == 'darwin'\n"
        "b==1 ; platform_system == 'Windows'\n"
        "c==1 ; sys_platform == 'linux'\n"
        "d==1 ; os_name == 'nt'\n"
        "e==1 ; this is not a marker\n")
    assert skipped == ["a", "b", "d"]
    # An unreadable marker is checked anyway.
    assert entries == [("c", "1"), ("e", "1")]


def test_the_real_server_lock_is_read():
    text = (ROOT / "requirements.lock.txt").read_text()
    entries, skipped = dc.read_lock()
    top_level = [line for line in text.splitlines()
                 if line[:1].isalnum() and "==" in line]
    assert len(entries) + len(skipped) == len(top_level)
    assert len(entries) > 50
    windows_only = {dc.normalize(line.split("==")[0]) for line in top_level
                    if "sys_platform == 'win32'" in line}
    assert windows_only and windows_only == set(skipped)
    assert all("==" not in name and version for name, version in entries)


# --- when it runs ------------------------------------------------------------

@pytest.mark.parametrize("config,status", [
    (cfg(DEPENDENCY_CHECK_ENABLED=False), "off"),
    (cfg(SPEND_ALERT_EMAIL=""), "not_configured"),
    (cfg(SPEND_ALERT_EMAIL=None), "not_configured"),
    (cfg(FRONTEND_URL="http://localhost:3001"), "not_configured"),
    (cfg(FRONTEND_URL="https://staging.loore.org"), "not_configured"),
    (cfg(FRONTEND_URL=None), "not_configured"),
])
def test_no_request_and_no_email_unless_on_production_with_an_address(
        lock, config, status):
    osv, send = FakeOSV(), MagicMock()
    assert run(lock, osv, send, 0, config) == {"status": status}
    assert not osv.posts and not osv.gets
    send.assert_not_called()


def test_the_switch_defaults_to_on():
    """Read in a child process: reloading backend.config here would give
    the other test modules a second Config class."""
    code = textwrap.dedent("""
        import importlib, os
        import backend.config as config_module
        out = []
        for value in (None, "", "true", "TRUE", "false", "0", "no"):
            if value is None:
                os.environ.pop("DEPENDENCY_CHECK_ENABLED", None)
            else:
                os.environ["DEPENDENCY_CHECK_ENABLED"] = value
            out.append(importlib.reload(config_module)
                       .Config.DEPENDENCY_CHECK_ENABLED)
        print(out)
    """)
    env = dict(os.environ)
    env.pop("DEPENDENCY_CHECK_ENABLED", None)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, cwd=ROOT.parent, env=env)
    assert done.stdout.strip() == str(
        [True, True, True, True, False, False, False]), done.stderr


# --- emails ------------------------------------------------------------------

def test_nothing_found_sends_nothing(lock):
    osv, send = FakeOSV(), MagicMock()
    result = run(lock, osv, send, 0)
    assert result == {"status": "ok", "checked": 5, "skipped": 1,
                      "findings": 0, "emailed": None}
    assert len(osv.posts) == 1 and not osv.gets
    send.assert_not_called()


def test_a_new_finding_is_emailed_with_what_to_do(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] == "findings" and result["findings"] == 1
    send.assert_called_once()
    kw = send.call_args.kwargs
    assert kw["to_email"] == "ops@example.com"
    assert kw["environment"] == "prod"
    assert kw["subject"] == ("1 of the server's Python packages has "
                             "published advisories")
    body = "\n\n".join(kw["paragraphs"])
    assert "alpha-pkg 1.0.0 (new since the last email)" in body
    assert "GHSA-test-0001: Problem GHSA-test-0001. Fixed in 1.0.5." in body
    assert "https://osv.dev/vulnerability/GHSA-test-0001" in body
    assert "scripts/refresh_dependency_lock.sh --now alpha-pkg" in body
    assert "A dependency advisory email arrived: what to do" in body
    # The range alpha-pkg>=1.0,<1.1 allows the fix: no note.
    assert "change that range" not in body
    # The summary holds counts only, no package names.
    assert "alpha" not in repr(result)


def test_the_same_findings_are_not_emailed_again(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    result = run(lock, osv, send, 1000 + DAY)
    assert result["emailed"] is None
    assert send.call_count == 1
    # The details are read only for an email.
    assert len(osv.gets) == 1


def test_a_reminder_after_a_week_while_findings_remain(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    run(lock, osv, send, 1000 + 6 * DAY)
    assert send.call_count == 1
    result = run(lock, osv, send, 1000 + 7 * DAY)
    assert result["emailed"] == "reminder" and send.call_count == 2
    kw = send.call_args.kwargs
    assert kw["subject"].startswith("Reminder: ")
    body = "\n\n".join(kw["paragraphs"])
    assert "weekly reminder" in body and "1970-01-01" in body
    assert "(new since the last email)" not in body
    # The next reminder a week after this one.
    run(lock, osv, send, 1000 + 13 * DAY)
    assert send.call_count == 2
    run(lock, osv, send, 1000 + 14 * DAY)
    assert send.call_count == 3


def test_an_email_when_every_finding_is_gone(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    osv.vulns = {}
    result = run(lock, osv, send, 1000 + DAY)
    assert result["emailed"] == "cleared" and send.call_count == 2
    kw = send.call_args.kwargs
    assert "no published advisories" in kw["subject"]
    body = "\n\n".join(kw["paragraphs"])
    assert "alpha-pkg==1.0.0 GHSA-test-0001" in body
    # And then nothing more, also after a week.
    run(lock, osv, send, 1000 + 9 * DAY)
    assert send.call_count == 2


def test_an_email_when_one_of_two_findings_is_gone_or_one_is_added(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"],
                   ("beta-pkg", "2.1"): ["PYSEC-test-0002"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    assert "2 of the server's Python packages have" in \
        send.call_args.kwargs["subject"]
    del osv.vulns[("beta-pkg", "2.1")]
    run(lock, osv, send, 1000 + DAY)
    assert send.call_count == 2
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "No longer found since the last email:\n- beta-pkg==2.1 " \
           "PYSEC-test-0002" in body
    assert "(new since the last email)" not in body
    osv.vulns[("alpha-pkg", "1.0.0")].append("GHSA-test-0003")
    run(lock, osv, send, 1000 + 2 * DAY)
    assert send.call_count == 3
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "alpha-pkg 1.0.0 (new since the last email)" in body


def test_a_network_failure_is_quiet_and_tried_again_next_run(lock, caplog):
    import requests
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  fail=requests.ConnectionError("no route"))
    send = MagicMock()
    with caplog.at_level("WARNING"):
        result = run(lock, osv, send, 1000)
    assert result["status"] == "lookup_failed"
    send.assert_not_called()
    # The first run ever starts the clock; nothing else is recorded.
    state = dc.load_state(cfg())
    assert (state["first_run_at"], state["last_success_at"],
            state["findings"], state["emailed_at"]) == (1000, 0, [], 0)
    records = [r for r in caplog.records if r.name == dc.logger.name]
    assert records and all(r.levelname == "WARNING" for r in records)
    assert all(r.exc_info is None for r in records)
    assert "ConnectionError" in records[0].getMessage()
    osv.fail = None
    assert run(lock, osv, send, 1000 + DAY)["emailed"] == "findings"
    send.assert_called_once()


@pytest.mark.parametrize("osv", [
    FakeOSV(status=503),
    FakeOSV(fail=TimeoutError("slow")),
])
def test_an_error_answer_or_a_timeout_is_a_failed_lookup(lock, osv):
    send = MagicMock()
    assert run(lock, osv, send, 0)["status"] == "lookup_failed"
    send.assert_not_called()


def test_an_answer_of_the_wrong_shape_is_a_failed_lookup(lock):
    osv = FakeOSV()
    osv.post = lambda url, json=None, timeout=None: FakeResponse(
        200, {"results": []})
    assert run(lock, osv, MagicMock(), 0)["status"] == "lookup_failed"
    osv.post = lambda url, json=None, timeout=None: FakeResponse(
        200, ValueError("not json"))
    assert run(lock, osv, MagicMock(), 0)["status"] == "lookup_failed"


def test_a_failed_email_is_sent_again_next_run(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock(side_effect=[RuntimeError("smtp"), None])
    assert run(lock, osv, send, 1000)["status"] == "email_failed"
    # The lookup worked; the email is not recorded as sent.
    state = dc.load_state(cfg())
    assert (state["last_success_at"], state["findings"],
            state["emailed_at"]) == (1000, [], 0)
    assert run(lock, osv, send, 1000 + DAY)["emailed"] == "findings"
    assert send.call_count == 2


# --- a check that cannot run -------------------------------------------------

def _failing(osv=None):
    import requests
    osv = osv or FakeOSV()
    osv.fail = requests.ConnectionError("no route")
    return osv


def test_a_check_that_keeps_failing_is_reported_once_a_week(lock):
    osv, send = FakeOSV(), MagicMock()
    assert run(lock, osv, send, 1000)["status"] == "ok"
    _failing(osv)
    for day in (1, 2, 3):
        assert run(lock, osv, send, 1000 + day * DAY)["emailed"] is None
    send.assert_not_called()
    result = run(lock, osv, send, 1000 + 4 * DAY)
    assert result["status"] == "lookup_failed"
    assert result["emailed"] == "not_running"
    send.assert_called_once()
    kw = send.call_args.kwargs
    assert kw["to_email"] == "ops@example.com"
    assert kw["subject"] == ("The dependency check has not been able to "
                             "run since 1970-01-01")
    body = "\n\n".join(kw["paragraphs"])
    assert "has not completed a lookup since 1970-01-01 (4 days)" in body
    assert "The last attempt failed: the OSV lookup failed " \
           "(ConnectionError)." in body
    assert "once a week" in body
    # No package name in it.
    assert "pkg" not in kw["subject"] + body
    # Not again the next day, nor before a week has passed.
    for day in range(5, 11):
        run(lock, osv, send, 1000 + day * DAY)
    assert send.call_count == 1
    assert run(lock, osv, send, 1000 + 11 * DAY)["emailed"] == "not_running"
    assert send.call_count == 2


def test_a_successful_lookup_starts_the_count_again(lock):
    osv, send = FakeOSV(), MagicMock()
    run(lock, osv, send, 1000)
    _failing(osv)
    run(lock, osv, send, 1000 + 4 * DAY)
    assert send.call_count == 1
    osv.fail = None
    assert run(lock, osv, send, 1000 + 5 * DAY)["emailed"] is None
    _failing(osv)
    for day in (6, 7, 8):
        run(lock, osv, send, 1000 + day * DAY)
    assert send.call_count == 1
    # More than 3 days after the success: a new email, not a week later.
    assert run(lock, osv, send, 1000 + 9 * DAY)["emailed"] == "not_running"
    assert send.call_count == 2


def test_an_unreadable_lock_counts_as_a_failed_run(lock):
    osv, send = FakeOSV(), MagicMock()
    run(lock, osv, send, 1000)
    lock["lock_path"].unlink()
    for day in (1, 2, 3):
        result = run(lock, osv, send, 1000 + day * DAY)
        assert result == {"status": "lock_unreadable", "emailed": None}
    result = run(lock, osv, send, 1000 + 4 * DAY)
    assert result == {"status": "lock_unreadable", "emailed": "not_running"}
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "The last attempt failed: the lock file could not be read " \
           "(FileNotFoundError)." in body
    assert len(osv.posts) == 1


def test_a_check_that_never_worked_counts_from_its_first_run(lock):
    osv, send = _failing(), MagicMock()
    run(lock, osv, send, 1000)
    run(lock, osv, send, 1000 + 3 * DAY)
    send.assert_not_called()
    run(lock, osv, send, 1000 + 4 * DAY)
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "since it first ran, on 1970-01-01 (4 days)" in body


def test_a_state_from_before_the_times_were_kept_starts_the_clock(lock):
    import json
    dc._local_state[dc.STATE_KEY] = json.dumps(
        {"findings": ["alpha-pkg==1.0.0 GHSA-test-0001"], "emailed_at": 500})
    osv, send = _failing(), MagicMock()
    run(lock, osv, send, 1000)
    state = dc.load_state(cfg())
    assert state["first_run_at"] == 1000
    assert state["findings"] == ["alpha-pkg==1.0.0 GHSA-test-0001"]
    run(lock, osv, send, 1000 + 4 * DAY)
    send.assert_called_once()


def test_a_failed_not_running_email_is_sent_again_next_run(lock):
    osv = FakeOSV()
    send = MagicMock(side_effect=[RuntimeError("smtp"), None])
    run(lock, osv, send, 1000)
    _failing(osv)
    assert run(lock, osv, send, 1000 + 4 * DAY)["emailed"] is None
    assert dc.load_state(cfg())["failure_emailed_at"] == 0
    assert run(lock, osv, send, 1000 + 5 * DAY)["emailed"] == "not_running"
    assert send.call_count == 2


def test_unreadable_details_still_send_the_email(lock):
    import requests
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001",
                                            "GHSA-test-0004"]},
                  detail_fail=requests.Timeout("slow"))
    send = MagicMock()
    assert run(lock, osv, send, 1000)["emailed"] == "findings"
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "GHSA-test-0001. (Its details could not be read: see the link.)" \
        in body
    assert "scripts/refresh_dependency_lock.sh --now alpha-pkg" in body
    # After the first failure the other records are not asked for.
    assert len(osv.gets) == 1


def test_a_fix_outside_the_requirements_range_says_so(lock):
    osv = FakeOSV(
        {("alpha-pkg", "1.0.0"): ["GHSA-test-0001", "PYSEC-test-0005"]},
        records={
            "GHSA-test-0001": {
                "id": "GHSA-test-0001", "summary": "One problem",
                "aliases": ["CVE-0000-0001"],
                "affected": [{"package": {"ecosystem": "PyPI",
                                          "name": "alpha-pkg"},
                              "ranges": [{"type": "ECOSYSTEM", "events": [
                                  {"introduced": "0"}, {"fixed": "0.9"},
                                  {"introduced": "1.0.0"},
                                  {"fixed": "1.2.0"}]}]}]},
            "PYSEC-test-0005": {
                "id": "PYSEC-test-0005", "aliases": ["GHSA-test-0001"],
                "affected": [{"package": {"ecosystem": "PyPI",
                                          "name": "alpha-pkg"},
                              "ranges": [{"type": "ECOSYSTEM", "events": [
                                  {"introduced": "0"},
                                  {"fixed": "1.2.0"}]}]}]},
        })
    send = MagicMock()
    run(lock, osv, send, 1000)
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    # Two records of one problem share a line; the fix after 1.0.0 only.
    assert "- GHSA-test-0001 / PYSEC-test-0005: One problem. Fixed in " \
           "1.2.0. https://osv.dev/vulnerability/GHSA-test-0001" in body
    assert "backend/requirements.txt allows alpha-pkg<1.1,>=1.0 only: " \
           "change that range there to allow 1.2.0 first" in body


def test_a_fix_osv_does_not_list(lock):
    osv = FakeOSV({("beta-pkg", "2.1"): ["GHSA-test-0006"]}, records={
        "GHSA-test-0006": {"id": "GHSA-test-0006", "summary": "No fix yet",
                           "affected": [{"package": {"ecosystem": "PyPI",
                                                     "name": "beta-pkg"},
                                         "ranges": [{"type": "ECOSYSTEM",
                                                     "events": [{"introduced": "0"}]}]}]}})
    send = MagicMock()
    run(lock, osv, send, 1000)
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "No fix yet. OSV lists no release after 2.1 that fixes it." in body


def test_the_first_fix_after_the_installed_release():
    record = {"affected": [
        {"package": {"ecosystem": "PyPI", "name": "Alpha.Pkg"},
         "ranges": [
             # Commits, not releases.
             {"type": "GIT", "events": [{"introduced": "0"},
                                        {"fixed": "0123abcd"}]},
             {"type": "ECOSYSTEM", "events": [
                 {"introduced": "0"}, {"fixed": "0.9"},
                 {"introduced": "1.0"}, {"fixed": "1.10.1"},
                 {"fixed": "1.2.0"}, {"fixed": "not a version"}]}]},
        {"package": {"ecosystem": "npm", "name": "alpha-pkg"},
         "ranges": [{"type": "SEMVER", "events": [{"fixed": "1.0.1"}]}]},
    ]}
    # Compared as releases, not as text: 1.2.0 comes before 1.10.1.
    assert dc._first_fix(record, "alpha-pkg", "1.0.0") == "1.2.0"
    assert dc._first_fix(record, "alpha-pkg", "1.5") == "1.10.1"
    assert dc._first_fix(record, "alpha-pkg", "2.0") == ""
    assert dc._first_fix(record, "beta-pkg", "1.0.0") == ""


def test_the_state_is_kept_in_redis_when_it_answers(lock, monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(dc, "_redis", lambda config: redis)
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    assert redis.get(dc.STATE_KEY) is not None
    assert not dc._local_state
    # Another process (a new worker child) reads the same state.
    dc._local_state.clear()
    run(lock, osv, send, 1000 + DAY)
    assert send.call_count == 1
    assert dc.load_state(cfg()) == {
        "findings": ["alpha-pkg==1.0.0 GHSA-test-0001"], "emailed_at": 1000,
        "first_run_at": 1000, "last_success_at": 1000 + DAY,
        "failure_emailed_at": 0}


def test_more_pages_of_advisories_are_read():
    calls = []

    class Paged(FakeOSV):
        def post(self, url, json=None, timeout=None):
            calls.append(json)
            query = json["queries"][0]
            if "page_token" in query:
                return FakeResponse(200, {"results": [
                    {"vulns": [{"id": "GHSA-test-0008"}]}]})
            return FakeResponse(200, {"results": [
                {"vulns": [{"id": "GHSA-test-0007"}],
                 "next_page_token": "t1"}]})

    hits = dc.query_osv([("alpha-pkg", "1.0.0")], Paged())
    assert hits == {
        ("alpha-pkg", "1.0.0"): ["GHSA-test-0007", "GHSA-test-0008"]}
    assert calls[1]["queries"][0]["page_token"] == "t1"


def test_the_email_text_names_packages_not_users(lock, monkeypatch):
    """The sender wraps the text in the mail card; no user data."""
    from backend.utils import email as email_module
    sent = {}
    monkeypatch.setattr(email_module, "_deliver",
                        lambda to, subject, text, html: sent.update(
                            to=to, subject=subject, text=text, html=html))
    app = Flask(__name__)
    app.config.update(SECRET_KEY="test")
    with app.app_context():
        email_module.send_dependency_advisory_email(
            "ops@example.com", "1 of the server's Python packages has "
            "published advisories", "Heading",
            ["Line one\nLine <two>", "Para"], environment="prod")
    assert sent["subject"] == ("[prod] Loore: 1 of the server's Python "
                               "packages has published advisories")
    assert "Line one\nLine <two>" in sent["text"]
    assert "Line one<br>Line &lt;two&gt;" in sent["html"]


# --- the CLI -----------------------------------------------------------------

def _cli_app(config):
    from backend.dependency_check_cli import dependency_check_command
    app = Flask(__name__)
    app.config.update(config)
    app.cli.add_command(dependency_check_command)
    return app


def test_cli_prints_findings_and_sends_nothing(lock, monkeypatch):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    monkeypatch.setattr(dc, "_http_client", lambda http: osv)
    send = MagicMock()
    monkeypatch.setattr("backend.utils.email.send_dependency_advisory_email",
                        send)
    # Off and not production: a person asked, so it looks anyway.
    app = _cli_app(cfg(DEPENDENCY_CHECK_ENABLED=False))
    result = app.test_cli_runner().invoke(
        args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code == 0, result.output
    assert "Checked 5 packages" in result.output
    assert "left out, not installed on Linux: winonly" in result.output
    assert "- alpha-pkg 1.0.0" in result.output
    assert "scripts/refresh_dependency_lock.sh --now alpha-pkg" in \
        result.output
    assert "Daily check: off (DEPENDENCY_CHECK_ENABLED=false)." in \
        result.output
    send.assert_not_called()
    assert dc.load_state(cfg()) is None


def test_cli_without_findings_and_on_a_failed_lookup(lock, monkeypatch):
    import requests
    osv = FakeOSV()
    monkeypatch.setattr(dc, "_http_client", lambda http: osv)
    app = _cli_app(cfg(FRONTEND_URL="http://localhost:3001"))
    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code == 0, result.output
    assert "No published advisories in the OSV database." in result.output
    assert "Daily check: does not run here" in result.output
    osv.fail = requests.ConnectionError("down")
    result = runner.invoke(
        args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code != 0
    assert "The OSV lookup failed (ConnectionError)" in result.output


def test_cli_daily_check_line_reads_the_state(lock):
    from backend.dependency_check_cli import daily_check_line
    config = cfg()
    assert "has not run" in daily_check_line(config)
    run(lock, FakeOSV(), MagicMock(), 1000)
    assert daily_check_line(config, now=1000 + DAY) == (
        "Daily check: on; last successful lookup 1970-01-01 00:16 UTC; it "
        "has found nothing so far.")
    run(lock, FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]}),
        MagicMock(), 2000)
    assert "listed 1 advisory finding(s)" in daily_check_line(
        config, now=2000)
    # Failed runs since: the time of the last success, and when it is
    # more than 3 days old, that the admin is told.
    run(lock, _failing(), MagicMock(), 2000 + DAY)
    line = daily_check_line(config, now=2000 + DAY)
    assert "last successful lookup 1970-01-01 00:33 UTC" in line
    assert "more than 3 days ago" not in line
    line = daily_check_line(config, now=2000 + 4 * DAY)
    assert ("last successful lookup 1970-01-01 00:33 UTC, more than 3 days "
            "ago: the admin gets an email once a week until it runs again; "
            "its last email") in line


def test_cli_daily_check_line_before_any_successful_lookup(lock):
    from backend.dependency_check_cli import daily_check_line
    run(lock, _failing(), MagicMock(), 1000)
    assert daily_check_line(cfg(), now=1000 + DAY) == (
        "Daily check: on; no successful lookup since its first run "
        "(1970-01-01 00:16 UTC).")


def test_cli_prints_the_daily_check_line_when_the_lookup_fails(
        lock, monkeypatch):
    osv = FakeOSV()
    monkeypatch.setattr(dc, "_http_client", lambda http: osv)
    run(lock, osv, MagicMock(), 1000)
    _failing(osv)
    result = _cli_app(cfg()).test_cli_runner().invoke(
        args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code != 0
    assert "Daily check: on; last successful lookup 1970-01-01 00:16 UTC" \
        in result.output
    assert "The OSV lookup failed (ConnectionError)" in result.output


def test_cli_registered_on_the_app():
    from backend.dependency_check_cli import dependency_check_command
    text = (ROOT / "__init__.py").read_text()
    assert "app.cli.add_command(dependency_check_command)" in text
    assert isinstance(dependency_check_command, click.Command)
    assert dependency_check_command.name == "dependency-check"


# --- the task and its schedule -----------------------------------------------

def _beat_entry(name):
    tree = ast.parse((ROOT / "celery_app.py").read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "beat_schedule":
            for k, v in zip(node.value.keys, node.value.values):
                if k.value == name:
                    return {kk.value: vv for kk, vv in zip(v.keys, v.values)}
    raise AssertionError(f"{name} not in beat_schedule")


def test_task_registered_scheduled_daily_and_on_the_background_queue():
    from backend import celery_queues as cq
    text = (ROOT / "celery_app.py").read_text()
    assert "from backend.tasks import dependency_check  # noqa: F401" in text
    entry = _beat_entry("check-dependency-advisories")
    assert ast.literal_eval(entry["task"]) == \
        "backend.tasks.dependency_check.check_dependencies"
    schedule = entry["schedule"]
    assert isinstance(schedule, ast.Call) and schedule.func.attr == "crontab"
    kwargs = {k.arg: ast.literal_eval(k.value) for k in schedule.keywords}
    assert kwargs == {"hour": 4, "minute": 13}
    assert cq.TASK_QUEUES["backend.tasks.dependency_check.check_dependencies"] \
        == cq.BACKGROUND_QUEUE
    assert "backend.tasks.dependency_check.check_dependencies" in (
        ROOT / "tasks" / "dependency_check.py").read_text()


def test_no_other_fixed_time_job_shares_its_minute():
    tree = ast.parse((ROOT / "celery_app.py").read_text())
    minutes = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "beat_schedule":
            for k, v in zip(node.value.keys, node.value.values):
                for kk, vv in zip(v.keys, v.values):
                    if kk.value == "schedule" and isinstance(vv, ast.Call):
                        kw = {x.arg: ast.literal_eval(x.value)
                              for x in vv.keywords}
                        minutes[k.value] = kw.get("minute")
    ours = minutes.pop("check-dependency-advisories")
    assert ours not in minutes.values()
