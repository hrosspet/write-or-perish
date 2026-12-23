"""The daily check of the locked Python packages and the web app's locked
packages against published advisories (backend/utils/dependency_check.py,
backend/utils/npm_lock.py): it reports by email and in the terminal,
never on GitHub.

OSV is a stand-in (FakeOSV): no test connects outside this machine
(network_guard). The packages and advisory ids are made up. Time is
passed in; the state of the last email is kept in this process (the
config has TESTING) or in a FakeRedis.
"""
import ast
import json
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
from backend.utils import npm_lock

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

# The web app: its own dependencies, the build tool, and a dev tool.
PACKAGE_JSON = {
    "name": "frontend", "version": "0.1.0", "private": True,
    "dependencies": {"app-lib": "^1.0.0", "react-scripts": "5.0.1",
                     "shared-dep": "^2.0.0"},
    "devDependencies": {"dev-tool": "^1.0.0"},
}


def _pkg(version, **kw):
    entry = {"version": version,
             "resolved": f"https://registry.npmjs.org/x/-/x-{version}.tgz"}
    entry.update(kw)
    return entry


WEB_LOCK = {
    "name": "frontend", "version": "0.1.0", "lockfileVersion": 3,
    "requires": True,
    "packages": {
        "": {"name": "frontend", "version": "0.1.0",
             "dependencies": PACKAGE_JSON["dependencies"],
             "devDependencies": PACKAGE_JSON["devDependencies"]},
        # An app dependency; it needs util-x 1.x (its own nested copy), a
        # scoped package, an alias, and names the build tool as a peer.
        "node_modules/app-lib": _pkg("1.0.0", dependencies={
            "util-x": "^1.0.0", "string-width-cjs": "npm:string-width@^4",
            "not-installed": "^1.0.0"},
            peerDependencies={"react-scripts": "*"}),
        "node_modules/app-lib/node_modules/util-x": _pkg(
            "1.5.0", dependencies={"@scope/helper": "^3.0.0"}),
        # Found from the nested util-x by walking up to the top folder.
        "node_modules/@scope/helper": _pkg("3.1.0"),
        "node_modules/string-width-cjs": _pkg("4.2.3", name="string-width"),
        # The build tool and what only it brings in.
        "node_modules/react-scripts": _pkg("5.0.1", dependencies={
            "util-x": "^0.9.0", "shared-dep": "^2.0.0",
            "build-only": "^1.0.0"},
            optionalDependencies={"fsevents": "^2.3.2"}),
        "node_modules/util-x": _pkg("0.9.0"),
        "node_modules/build-only": _pkg("1.0.0", dependencies={
            "deep-build": "^1.0.0"}),
        "node_modules/build-only/node_modules/deep-build": _pkg("1.0.0"),
        "node_modules/fsevents": _pkg("2.3.3", optional=True,
                                      os=["darwin"]),
        # Both the app and the build tool use it: it ships.
        "node_modules/shared-dep": _pkg("2.0.0"),
        "node_modules/dev-tool": _pkg("1.0.0", dev=True),
        # Not registry packages: left out.
        "node_modules/linked": {"resolved": "../somewhere", "link": True},
        "node_modules/from-git": {
            "version": "1.0.0",
            "resolved": "git+ssh://git@example.com/x/from-git.git#abc"},
        "node_modules/build-only/node_modules/bundled": {"inBundle": True},
    },
}

SHIPPED = [("@scope/helper", "3.1.0"), ("app-lib", "1.0.0"),
           ("shared-dep", "2.0.0"), ("string-width", "4.2.3"),
           ("util-x", "1.5.0")]
BUILD = [("build-only", "1.0.0"), ("deep-build", "1.0.0"),
         ("dev-tool", "1.0.0"), ("fsevents", "2.3.3"),
         ("react-scripts", "5.0.1"), ("util-x", "0.9.0")]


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
    [id, ...]} of PyPI, *npm* the same of npm; *records*: {id: record} (a
    default record otherwise); *fail*: an exception every request raises;
    *fail_ecosystem*: the ecosystem whose querybatch requests fail."""

    def __init__(self, vulns=None, records=None, fail=None, status=200,
                 detail_fail=None, npm=None, fail_ecosystem=None):
        self.vulns = dict(vulns or {})
        self.npm = dict(npm or {})
        self.records = dict(records or {})
        self.fail = fail
        self.status = status
        self.detail_fail = detail_fail
        self.fail_ecosystem = fail_ecosystem
        self.posts = []
        self.gets = []

    def posts_for(self, ecosystem):
        return [p for p in self.posts
                if p[1]["queries"][0]["package"]["ecosystem"] == ecosystem]

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        assert timeout, "every request has a timeout"
        ecosystems = {q["package"]["ecosystem"] for q in json["queries"]}
        assert ecosystems in ({"PyPI"}, {"npm"}), ecosystems
        if self.fail:
            raise self.fail
        if self.fail_ecosystem in ecosystems:
            import requests
            raise requests.ConnectionError("no route")
        if self.status != 200:
            return FakeResponse(self.status, {})
        results = []
        for q in json["queries"]:
            # Nothing but a public name and version is sent.
            assert set(q) <= {"package", "version", "page_token"}
            assert set(q["package"]) == {"name", "ecosystem"}
            table = self.vulns if q["package"]["ecosystem"] == "PyPI" \
                else self.npm
            ids = table.get((q["package"]["name"], q["version"]), [])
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
def lock(tmp_path, monkeypatch):
    path = tmp_path / "requirements.lock.txt"
    path.write_text(LOCK)
    req = tmp_path / "requirements.txt"
    req.write_text(REQUIREMENTS)
    package = tmp_path / "package.json"
    package.write_text(json.dumps(PACKAGE_JSON))
    web_lock = tmp_path / "package-lock.json"
    web_lock.write_text(json.dumps(WEB_LOCK))
    # The CLI reads the web app's files from their default places.
    monkeypatch.setattr(npm_lock, "WEB_PACKAGE", package)
    monkeypatch.setattr(npm_lock, "WEB_LOCK", web_lock)
    return {"lock_path": path, "requirements_path": req,
            "web_package_path": package, "web_lock_path": web_lock}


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
    assert result == {
        "status": "ok", "emailed": None,
        "python": {"status": "ok", "checked": 5, "skipped": 1,
                   "findings": 0},
        "web": {"status": "ok", "checked": 5, "build_checked": 6,
                "findings": 0, "build_advisories": 0, "build_packages": 0}}
    # One request per part, no details.
    assert len(osv.posts_for("PyPI")) == 1
    assert len(osv.posts_for("npm")) == 1
    assert not osv.gets
    send.assert_not_called()


def test_a_new_finding_is_emailed_with_what_to_do(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] == "findings"
    assert result["python"]["findings"] == 1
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
        assert result["status"] == "lookup_failed"
        assert result["python"] == {"status": "lock_unreadable"}
        assert result["web"]["status"] == "ok"
        assert result["emailed"] is None
    result = run(lock, osv, send, 1000 + 4 * DAY)
    assert result["python"] == {"status": "lock_unreadable"}
    assert result["emailed"] == "not_running"
    kw = send.call_args.kwargs
    assert kw["subject"] == ("The dependency check of the Python packages "
                             "has not been able to run since 1970-01-01")
    body = "\n\n".join(kw["paragraphs"])
    assert "The last attempt failed: the lock file could not be read " \
           "(FileNotFoundError)." in body
    assert "web app" not in body
    assert len(osv.posts_for("PyPI")) == 1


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
        "failure_emailed_at": 0, "web_findings": [],
        "web_first_run_at": 1000, "web_last_success_at": 1000 + DAY,
        "web_failure_emailed_at": 0, "build_malicious": [],
        "build_malicious_emailed_at": 0}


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


# --- the web app's lock: what ships and what builds ----------------------------

def test_web_lock_groups_through_the_lock_graph():
    web = npm_lock.parse(PACKAGE_JSON, WEB_LOCK)
    assert web.shipped == SHIPPED
    assert web.build == BUILD
    # The app's own dependencies; the build tool is not one of them.
    assert web.direct == {"app-lib", "shared-dep"}
    assert web.via[("app-lib", "1.0.0")] == "app-lib"
    assert web.via[("util-x", "1.5.0")] == "app-lib"
    # Reached from the nested util-x by walking up to the top folder.
    assert web.via[("@scope/helper", "3.1.0")] == "app-lib"
    # An alias is looked up by the name the registry knows.
    assert web.via[("string-width", "4.2.3")] == "app-lib"


def test_a_package_the_app_and_the_build_tool_share_ships():
    web = npm_lock.parse(PACKAGE_JSON, WEB_LOCK)
    assert ("shared-dep", "2.0.0") in web.shipped
    assert ("shared-dep", "2.0.0") not in web.build
    # One name, two installed versions: the app's copy ships, the build
    # tool's copy does not.
    assert ("util-x", "1.5.0") in web.shipped
    assert ("util-x", "0.9.0") in web.build


def test_nested_copies_resolve_from_the_innermost_folder():
    lock = {"lockfileVersion": 3, "packages": {
        "": {"name": "frontend"},
        "node_modules/a": _pkg("1.0.0", dependencies={"b": "^2"}),
        "node_modules/a/node_modules/b": _pkg("2.0.0",
                                              dependencies={"c": "^1.1"}),
        "node_modules/a/node_modules/b/node_modules/c": _pkg("1.1.0"),
        "node_modules/b": _pkg("1.0.0"),
        "node_modules/c": _pkg("1.0.0"),
        "node_modules/react-scripts": _pkg("5.0.1", dependencies={
            "b": "^1", "c": "^1"}),
    }}
    web = npm_lock.parse({"dependencies": {"a": "^1",
                                           "react-scripts": "5.0.1"}}, lock)
    assert web.shipped == [("a", "1.0.0"), ("b", "2.0.0"), ("c", "1.1.0")]
    assert web.build == [("b", "1.0.0"), ("c", "1.0.0"),
                         ("react-scripts", "5.0.1")]


def test_the_build_tool_is_not_followed_even_from_an_app_dependency():
    # app-lib names react-scripts as a peer: neither it nor what only it
    # brings in ships.
    web = npm_lock.parse(PACKAGE_JSON, WEB_LOCK)
    assert ("react-scripts", "5.0.1") in web.build
    assert ("build-only", "1.0.0") in web.build
    assert ("deep-build", "1.0.0") in web.build


def test_entries_that_are_not_registry_packages_are_left_out():
    web = npm_lock.parse(PACKAGE_JSON, WEB_LOCK)
    names = {name for name, _ in web.shipped + web.build}
    assert not names & {"linked", "from-git", "bundled", "frontend",
                        "not-installed"}
    # An optional platform package is still checked (build tooling here).
    assert ("fsevents", "2.3.3") in web.build


def test_optional_app_dependencies_ship():
    lock = {"lockfileVersion": 2, "packages": {
        "": {}, "node_modules/opt": _pkg("1.0.0", optional=True)}}
    web = npm_lock.parse({"optionalDependencies": {"opt": "^1"}}, lock)
    assert web.shipped == [("opt", "1.0.0")] and web.build == []


def test_the_real_web_lock_is_read():
    data = json.loads((ROOT.parent / "frontend" / "package-lock.json")
                      .read_text())
    web = npm_lock.read()
    registry = {(entry.get("name") or path.rsplit("node_modules/", 1)[1],
                 entry["version"])
                for path, entry in data["packages"].items()
                if path and not entry.get("link") and entry.get("version")}
    assert set(web.shipped) | set(web.build) == registry
    assert not set(web.shipped) & set(web.build)
    shipped = {name for name, _ in web.shipped}
    build = {name for name, _ in web.build}
    assert {"react", "react-dom"} <= shipped
    # The build tool is recognised by its name (BUILD_TOOL_ROOTS): if the
    # app moves to another build tool, this fails and the name must be
    # revisited.
    assert "react-scripts" in build and "react-scripts" not in shipped
    assert len(build) > len(shipped) > 20
    # What the build tool writes into every bundle counts as shipping, in
    # every installed copy.
    present = [name for name in npm_lock.ALWAYS_SHIPPED
               if name in shipped | build]
    assert present
    for name in present:
        assert name in shipped and name not in build, name


def test_what_the_build_tool_writes_into_every_bundle_ships():
    lock = {"lockfileVersion": 3, "packages": {
        "": {},
        "node_modules/react-scripts": _pkg("5.0.1", dependencies={
            "webpack": "^5", "@babel/core": "^7"}),
        "node_modules/webpack": _pkg("5.90.0", dependencies={
            "terser": "^5"}),
        "node_modules/terser": _pkg("5.30.0"),
        "node_modules/@babel/core": _pkg("7.24.0", dependencies={
            "@babel/runtime": "^7"}),
        "node_modules/@babel/core/node_modules/@babel/runtime": _pkg(
            "7.20.0"),
        "node_modules/regenerator-runtime": _pkg("0.14.1", dev=True),
    }}
    web = npm_lock.parse({"dependencies": {"react-scripts": "5.0.1"}}, lock)
    assert web.shipped == [("@babel/runtime", "7.20.0"),
                           ("regenerator-runtime", "0.14.1"),
                           ("webpack", "5.90.0")]
    # Only those packages, not what they bring in.
    assert web.build == [("@babel/core", "7.24.0"),
                         ("react-scripts", "5.0.1"), ("terser", "5.30.0")]
    assert ("webpack", "5.90.0") not in web.via


@pytest.mark.parametrize("change,message", [
    ("no_lock", "frontend/package-lock.json could not be read "
                "(FileNotFoundError)"),
    ("no_package", "frontend/package.json could not be read "
                   "(FileNotFoundError)"),
    ("not_json", "frontend/package-lock.json is not valid JSON"),
    ("version_1", "frontend/package-lock.json has no packages map"),
])
def test_an_unreadable_web_lock(lock, change, message):
    if change == "no_lock":
        lock["web_lock_path"].unlink()
    elif change == "no_package":
        lock["web_package_path"].unlink()
    elif change == "not_json":
        lock["web_lock_path"].write_text("{")
    else:
        lock["web_lock_path"].write_text(json.dumps(
            {"lockfileVersion": 1, "dependencies": {}}))
    with pytest.raises(npm_lock.UnreadableLock) as exc:
        npm_lock.read(lock["web_package_path"], lock["web_lock_path"])
    assert message in str(exc.value)


# --- more than one request ---------------------------------------------------

def test_more_than_a_thousand_packages_take_more_than_one_request():
    import requests
    entries = [(f"pkg-{i:04d}", "1.0.0") for i in range(1372)]
    osv = FakeOSV(npm={("pkg-0003", "1.0.0"): ["GHSA-test-0101"],
                       ("pkg-1300", "1.0.0"): ["GHSA-test-0102"]})
    hits = dc.query_osv(entries, osv, dc.NPM_ECOSYSTEM)
    assert [len(p[1]["queries"]) for p in osv.posts] == [1000, 372]
    assert hits == {("pkg-0003", "1.0.0"): ["GHSA-test-0101"],
                    ("pkg-1300", "1.0.0"): ["GHSA-test-0102"]}

    # A later request that fails fails the lookup: no partial answer.
    class SecondFails(FakeOSV):
        def post(self, url, json=None, timeout=None):
            if self.posts:
                raise requests.Timeout("slow")
            return super().post(url, json=json, timeout=timeout)

    with pytest.raises(dc.LookupFailed):
        dc.query_osv(entries, SecondFails(), dc.NPM_ECOSYSTEM)


def test_the_daily_run_sends_a_large_web_lock_in_batches(lock):
    names = [f"lib-{i:04d}" for i in range(1100)]
    lock["web_package_path"].write_text(json.dumps(
        {"dependencies": {n: "^1" for n in names}}))
    packages = {f"node_modules/{n}": _pkg("1.0.0") for n in names}
    packages[""] = {}
    lock["web_lock_path"].write_text(json.dumps(
        {"lockfileVersion": 3, "packages": packages}))
    osv, send = FakeOSV(), MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["web"]["checked"] == 1100
    assert [len(p[1]["queries"]) for p in osv.posts_for("npm")] == [1000, 100]
    assert len(osv.posts_for("PyPI")) == 1


# --- web findings in the email ------------------------------------------------

def _npm_record(advisory_id, name, *fixed, summary="A web problem"):
    events = [{"introduced": "0"}] + [{"fixed": f} for f in fixed]
    return {"id": advisory_id, "summary": summary,
            "affected": [{"package": {"ecosystem": "npm", "name": name},
                          "ranges": [{"type": "SEMVER", "events": events}]}]}


WEB_RECORDS = {
    "GHSA-test-0201": _npm_record("GHSA-test-0201", "app-lib", "1.0.10"),
    "GHSA-test-0202": _npm_record("GHSA-test-0202", "util-x", "1.5.2",
                                  summary="A nested problem"),
}


def _paragraph(body, start):
    return next(p for p in body.split("\n\n") if p.startswith(start))


def test_a_web_finding_is_emailed_with_how_to_update_it(lock):
    osv = FakeOSV(npm={("app-lib", "1.0.0"): ["GHSA-test-0201"],
                       ("util-x", "1.5.0"): ["GHSA-test-0202"]},
                  records=WEB_RECORDS)
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] == "findings"
    assert result["web"]["findings"] == 2
    assert "app-lib" not in repr(result) and "util-x" not in repr(result)
    kw = send.call_args.kwargs
    assert kw["subject"] == ("2 of the web app's packages have published "
                             "advisories")
    assert kw["heading"] == "Web app packages with published advisories"
    body = "\n\n".join(kw["paragraphs"])
    assert "Python packages (backend/requirements.lock.txt), 5 checked: no " \
           "published advisories." in body
    assert "Web app packages that ship to browsers " \
           "(frontend/package-lock.json), 5 checked: published advisories " \
           "for 2 packages." in body
    assert ("app-lib 1.0.0 (new since the last email)\n"
            "- GHSA-test-0201: A web problem. Fixed in 1.0.10. "
            "https://osv.dev/vulnerability/GHSA-test-0201\n"
            "It is one of the app's own dependencies (frontend/package.json)."
            "\nUpdate it at once: cd frontend && npm install "
            "--legacy-peer-deps app-lib@1.0.10") in body
    assert ("util-x 1.5.0 (new since the last email)\n"
            "- GHSA-test-0202: A nested problem. Fixed in 1.5.2. "
            "https://osv.dev/vulnerability/GHSA-test-0202\n"
            "It ships with the app's dependency app-lib.\n"
            "Update it at once: cd frontend && npm update --legacy-peer-deps "
            "util-x (if frontend/package-lock.json still has 1.5.0 "
            "afterwards, add an override: see the runbook)") in body
    what = _paragraph(body, "What to do")
    assert "npm ci --ignore-scripts --legacy-peer-deps" in what
    assert "for the Python packages" not in what
    assert "refresh_dependency_lock.sh" not in body
    assert dc.load_state(cfg())["web_findings"] == [
        "app-lib@1.0.0 GHSA-test-0201", "util-x@1.5.0 GHSA-test-0202"]
    # Like the Python findings: not again the next day, a reminder after
    # a week, an email when they are gone.
    assert run(lock, osv, send, 1000 + DAY)["emailed"] is None
    assert run(lock, osv, send, 1000 + 7 * DAY)["emailed"] == "reminder"
    osv.npm = {}
    assert run(lock, osv, send, 1000 + 8 * DAY)["emailed"] == "cleared"
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "No longer found since the last email:\n" \
           "- app-lib@1.0.0 GHSA-test-0201\n" \
           "- util-x@1.5.0 GHSA-test-0202" in body


def test_python_and_web_findings_share_one_email_in_two_sections(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  npm={("app-lib", "1.0.0"): ["GHSA-test-0201"]},
                  records=WEB_RECORDS)
    send = MagicMock()
    run(lock, osv, send, 1000)
    send.assert_called_once()
    kw = send.call_args.kwargs
    assert kw["subject"] == ("1 of the server's Python packages and 1 of the "
                             "web app's packages have published advisories")
    assert kw["heading"] == "Packages with published advisories"
    paragraphs = kw["paragraphs"]
    python = next(i for i, p in enumerate(paragraphs)
                  if p.startswith("Python packages"))
    web = next(i for i, p in enumerate(paragraphs)
               if p.startswith("Web app packages"))
    assert python < web
    assert paragraphs[python + 1].startswith("alpha-pkg 1.0.0")
    assert paragraphs[web + 1].startswith("app-lib 1.0.0")
    what = _paragraph("\n\n".join(paragraphs), "What to do")
    assert "for the Python packages" in what and "for the web app's" in what


def test_a_fix_in_a_new_major_release_says_so(lock):
    osv = FakeOSV(npm={("app-lib", "1.0.0"): ["GHSA-test-0203"],
                       ("@scope/helper", "3.1.0"): ["GHSA-test-0204"]},
                  records={
        "GHSA-test-0203": _npm_record("GHSA-test-0203", "app-lib", "2.0.1"),
        "GHSA-test-0204": _npm_record("GHSA-test-0204", "@scope/helper",
                                      "4.0.0"),
    })
    send = MagicMock()
    run(lock, osv, send, 1000)
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert ("Update it at once: cd frontend && npm install "
            "--legacy-peer-deps app-lib@2.0.1\n2.0.1 is a new major release: "
            "read its upgrade notes and try the app with it before "
            "merging.") in body
    helper = _paragraph(body, "@scope/helper 3.1.0")
    assert ("It ships with the app's dependency app-lib.\nThe fix (4.0.0) is "
            "a new major release, which npm update does not reach: update "
            "app-lib to a release that uses it (see the runbook).") in helper
    assert "npm update --legacy-peer-deps" not in helper
    # The advisory id is quoted in its link.
    assert "https://osv.dev/vulnerability/GHSA-test-0204" in helper
    assert any("/vulns/GHSA-test-0204" in url for url, _ in osv.gets)


def test_the_first_npm_fix_compares_releases_by_semantic_versioning():
    record = {"affected": [
        {"package": {"ecosystem": "npm", "name": "app-lib"},
         "ranges": [{"type": "SEMVER", "events": [
             {"introduced": "0"}, {"fixed": "1.10.0"}, {"fixed": "1.9.0"},
             {"fixed": "2.0.0-beta.2"}, {"fixed": "2.0.0"},
             {"fixed": "not a version"}]}]},
        {"package": {"ecosystem": "PyPI", "name": "app-lib"},
         "ranges": [{"type": "ECOSYSTEM", "events": [{"fixed": "1.0.1"}]}]},
    ]}
    assert dc._first_fix(record, "app-lib", "1.0.0", "npm") == "1.9.0"
    assert dc._first_fix(record, "app-lib", "1.9.5", "npm") == "1.10.0"
    assert dc._first_fix(record, "app-lib", "2.0.0-alpha.1", "npm") == \
        "2.0.0-beta.2"
    assert dc._first_fix(record, "app-lib", "2.0.0-beta.10", "npm") == "2.0.0"
    assert dc._first_fix(record, "app-lib", "2.0.0", "npm") == ""
    assert dc._first_fix(record, "app-lib", "0.9.0", "PyPI") == "1.0.1"


# --- the build tooling --------------------------------------------------------

def test_build_tooling_advisories_alone_send_no_email(lock):
    osv = FakeOSV(npm={("build-only", "1.0.0"): ["GHSA-test-0301"],
                       ("util-x", "0.9.0"): ["GHSA-test-0302",
                                             "GHSA-test-0303"]})
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] is None
    assert result["web"] == {"status": "ok", "checked": 5,
                             "build_checked": 6, "findings": 0,
                             "build_advisories": 3, "build_packages": 2}
    # They change, and a week passes: still nothing.
    osv.npm[("deep-build", "1.0.0")] = ["GHSA-test-0304"]
    assert run(lock, osv, send, 1000 + DAY)["emailed"] is None
    del osv.npm[("build-only", "1.0.0")]
    assert run(lock, osv, send, 1000 + 8 * DAY)["emailed"] is None
    send.assert_not_called()
    # No advisory's details are read for them.
    assert not osv.gets
    assert dc.load_state(cfg())["web_findings"] == []


# A malicious package in the build tooling (the first-visit stories,
# 2026-12-14): an email of its own, naming it.

def test_a_malicious_package_in_the_build_tooling_has_an_email_of_its_own(
        lock):
    osv = FakeOSV(npm={("build-only", "1.0.0"): ["GHSA-test-0301"],
                       ("deep-build", "1.0.0"): ["MAL-test-0304"]})
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] == "malicious"
    send.assert_called_once()
    kw = send.call_args.kwargs
    assert kw["to_email"] == "ops@example.com"
    assert kw["subject"] == ("A package in the web app's build tooling is "
                             "reported as malicious")
    assert kw["heading"] == "A malicious package in the build tooling"
    body = "\n\n".join(kw["paragraphs"])
    assert ("found a report of a malicious package in the build tooling "
            "(react-scripts, the test libraries and the packages only they "
            "bring in; 6 checked):\n- deep-build@1.0.0 MAL-test-0304 "
            "https://osv.dev/vulnerability/MAL-test-0304") in body
    assert "do not wait for a routine update" in body
    assert "flask dependency-check --build-tooling" in body
    # The other build tooling advisory stays out of it, and no details are
    # read.
    assert "build-only" not in body and "GHSA-test-0301" not in body
    assert not osv.gets
    # The findings email's state is untouched.
    state = dc.load_state(cfg())
    assert state["web_findings"] == []
    assert state["build_malicious"] == ["deep-build@1.0.0 MAL-test-0304"]
    # Not again the next day; a reminder after a week.
    assert run(lock, osv, send, 1000 + DAY)["emailed"] is None
    assert run(lock, osv, send, 1000 + 7 * DAY)["emailed"] == "malicious"
    assert send.call_args.kwargs["subject"].startswith("Reminder: ")
    assert ("This is the weekly reminder: nothing has changed since the "
            "email of 1970-01-01.") in send.call_args.kwargs["paragraphs"][0]
    # Gone: nothing is sent. Back: new again.
    send.reset_mock()
    del osv.npm[("deep-build", "1.0.0")]
    assert run(lock, osv, send, 1000 + 8 * DAY)["emailed"] is None
    assert dc.load_state(cfg())["build_malicious"] == []
    osv.npm[("deep-build", "1.0.0")] = ["MAL-test-0304"]
    assert run(lock, osv, send, 1000 + 9 * DAY)["emailed"] == "malicious"
    assert not send.call_args.kwargs["subject"].startswith("Reminder")


def test_a_malicious_report_beside_a_finding_sends_both_emails(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  npm={("util-x", "0.9.0"): ["MAL-test-0305"],
                       ("build-only", "1.0.0"): ["MAL-test-0306"]})
    send = MagicMock()
    assert run(lock, osv, send, 1000)["emailed"] == "findings+malicious"
    subjects = [c.kwargs["subject"] for c in send.call_args_list]
    assert subjects[1] == ("2 packages in the web app's build tooling are "
                           "reported as malicious")
    findings = "\n\n".join(send.call_args_list[0].kwargs["paragraphs"])
    assert "2 of them reports of a malicious package, which has an email " \
           "of its own" in findings
    assert "MAL-test-0305" not in findings


def test_no_malicious_email_off_production(lock):
    osv = FakeOSV(npm={("deep-build", "1.0.0"): ["MAL-test-0304"]})
    send = MagicMock()
    assert run(lock, osv, send, 1000, config=cfg(
        FRONTEND_URL="https://staging.loore.org"))["status"] == \
        "not_configured"
    assert run(lock, osv, send, 1000, config=cfg(
        SPEND_ALERT_EMAIL=""))["status"] == "not_configured"
    send.assert_not_called()


def test_a_failed_malicious_email_is_sent_again_the_next_day(lock):
    osv = FakeOSV(npm={("deep-build", "1.0.0"): ["MAL-test-0304"]})
    send = MagicMock(side_effect=RuntimeError("relay down"))
    assert run(lock, osv, send, 1000)["status"] == "email_failed"
    assert dc.load_state(cfg())["build_malicious"] == []
    send = MagicMock()
    assert run(lock, osv, send, 1000 + DAY)["emailed"] == "malicious"


def test_the_test_libraries_count_as_build_tooling():
    package = {"dependencies": {
        "app-lib": "^1.0.0", "react-scripts": "5.0.1",
        "@testing-library/dom": "^10.4.0",
        "@testing-library/jest-dom": "^6.6.3",
        "@testing-library/react": "^16.2.0",
        "@testing-library/user-event": "^13.5.0"}}
    lock = {"packages": {
        "": {"name": "frontend", "dependencies": package["dependencies"]},
        "node_modules/app-lib": _pkg("1.0.0", dependencies={
            "shared-dep": "^2.0.0"}),
        "node_modules/react-scripts": _pkg("5.0.1"),
        "node_modules/@testing-library/dom": _pkg("10.4.0", dependencies={
            "aria-query": "^5.0.0"}),
        "node_modules/@testing-library/jest-dom": _pkg("6.6.3"),
        "node_modules/@testing-library/react": _pkg("16.2.0", dependencies={
            "shared-dep": "^2.0.0"},
            peerDependencies={"@testing-library/dom": "^10.0.0"}),
        "node_modules/@testing-library/user-event": _pkg("13.5.0"),
        "node_modules/aria-query": _pkg("5.3.0"),
        "node_modules/shared-dep": _pkg("2.0.0"),
    }}
    web = npm_lock.parse(package, lock)
    assert web.shipped == [("app-lib", "1.0.0"), ("shared-dep", "2.0.0")]
    assert web.build == [
        ("@testing-library/dom", "10.4.0"),
        ("@testing-library/jest-dom", "6.6.3"),
        ("@testing-library/react", "16.2.0"),
        ("@testing-library/user-event", "13.5.0"),
        ("aria-query", "5.3.0"), ("react-scripts", "5.0.1")]
    assert web.direct == frozenset({"app-lib"})


def test_the_build_tooling_line_goes_with_an_email_sent_for_another_reason(
        lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  npm={("build-only", "1.0.0"): ["GHSA-test-0301"],
                       ("util-x", "0.9.0"): ["GHSA-test-0301",
                                             "MAL-test-0304"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    # The findings email, then the malicious package's own.
    assert send.call_count == 2
    body = "\n\n".join(send.call_args_list[0].kwargs["paragraphs"])
    assert ("Build tooling of the web app (react-scripts, the test "
            "libraries and the packages only they bring in; 6 checked): 2 "
            "advisories for 2 packages, 1 of them a report of a malicious "
            "package, which has an email of its own (see the runbook). The "
            "others matter only while the web app is built, and send no "
            "email by themselves.") in body
    # One line: no build tooling package or advisory is named.
    for name in ("build-only", "util-x", "GHSA-test-0301", "MAL-test-0304"):
        assert name not in body
    # Details are read for the Python finding only.
    assert len(osv.gets) == 1


def test_a_finding_in_what_the_build_tool_writes_into_bundles_is_emailed(
        lock):
    web_lock = json.loads(lock["web_lock_path"].read_text())
    web_lock["packages"]["node_modules/react-scripts"]["dependencies"][
        "webpack"] = "^5.0.0"
    web_lock["packages"]["node_modules/webpack"] = _pkg("5.90.0")
    lock["web_lock_path"].write_text(json.dumps(web_lock))
    osv = FakeOSV(npm={("webpack", "5.90.0"): ["GHSA-test-0205"]},
                  records={"GHSA-test-0205": _npm_record(
                      "GHSA-test-0205", "webpack", "5.94.0")})
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["emailed"] == "findings"
    assert result["web"]["findings"] == 1
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert ("webpack 5.90.0 (new since the last email)\n"
            "- GHSA-test-0205: A web problem. Fixed in 5.94.0. "
            "https://osv.dev/vulnerability/GHSA-test-0205\n"
            "The build tool writes its code into every bundle.\n"
            "Update it at once: cd frontend && npm update --legacy-peer-deps "
            "webpack") in body


def test_a_finding_whose_package_moves_to_the_build_tooling_is_not_gone(
        lock):
    osv = FakeOSV(npm={("util-x", "1.5.0"): ["GHSA-test-0202"]},
                  records=WEB_RECORDS)
    send = MagicMock()
    run(lock, osv, send, 1000)
    # The app no longer depends on app-lib: its tree is build tooling now,
    # and the same advisory is still found there.
    package = dict(PACKAGE_JSON, dependencies={"react-scripts": "5.0.1",
                                               "shared-dep": "^2.0.0"},
                   devDependencies={"app-lib": "^1.0.0"})
    lock["web_package_path"].write_text(json.dumps(package))
    assert run(lock, osv, send, 1000 + DAY)["emailed"] == "cleared"
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "No longer found" not in body
    assert ("Still found, but now counted as build tooling, which sends no "
            "email:\n- util-x@1.5.0 GHSA-test-0202") in body


# --- a stored state from before the web part ----------------------------------

OLD_STATE = {"findings": ["alpha-pkg==1.0.0 GHSA-test-0001"],
             "emailed_at": 1000, "first_run_at": 900,
             "last_success_at": 1000, "failure_emailed_at": 0}


def test_a_state_from_before_the_web_part_sends_no_email_by_itself(lock):
    dc._local_state[dc.STATE_KEY] = json.dumps(OLD_STATE)
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    result = run(lock, osv, send, 1000 + DAY)
    assert result["status"] == "ok" and result["emailed"] is None
    send.assert_not_called()
    state = dc.load_state(cfg())
    assert state["findings"] == OLD_STATE["findings"]
    assert (state["emailed_at"], state["first_run_at"]) == (1000, 900)
    assert state["web_findings"] == []
    assert state["web_last_success_at"] == 1000 + DAY
    # The weekly reminder still counts from the old email.
    assert run(lock, osv, send, 1000 + 7 * DAY)["emailed"] == "reminder"


def test_after_the_upgrade_only_the_web_findings_are_new(lock):
    dc._local_state[dc.STATE_KEY] = json.dumps(OLD_STATE)
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  npm={("app-lib", "1.0.0"): ["GHSA-test-0201"]},
                  records=WEB_RECORDS)
    send = MagicMock()
    assert run(lock, osv, send, 1000 + DAY)["emailed"] == "findings"
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "alpha-pkg 1.0.0\n" in body
    assert "alpha-pkg 1.0.0 (new since the last email)" not in body
    assert "app-lib 1.0.0 (new since the last email)" in body
    assert "No longer found" not in body
    state = dc.load_state(cfg())
    assert state["findings"] == ["alpha-pkg==1.0.0 GHSA-test-0001"]
    assert state["web_findings"] == ["app-lib@1.0.0 GHSA-test-0201"]


@pytest.mark.parametrize("raw", ["not json", json.dumps({"findings": 5}),
                                 json.dumps({"web_findings": 5}),
                                 json.dumps(["a list"])])
def test_a_stored_state_that_cannot_be_read_counts_as_none(lock, raw):
    dc._local_state[dc.STATE_KEY] = raw
    osv, send = FakeOSV(), MagicMock()
    assert run(lock, osv, send, 1000)["status"] == "ok"
    assert dc.load_state(cfg())["last_success_at"] == 1000


# --- one part fails, the other is reported -----------------------------------

def test_a_failed_web_lookup_does_not_hide_python_findings(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  fail_ecosystem="npm")
    send = MagicMock()
    result = run(lock, osv, send, 1000)
    assert result["status"] == "lookup_failed"
    assert result["emailed"] == "findings"
    assert result["python"]["findings"] == 1
    assert result["web"] == {"status": "lookup_failed", "checked": 5,
                             "build_checked": 6}
    kw = send.call_args.kwargs
    assert kw["subject"] == ("1 of the server's Python packages has "
                             "published advisories")
    body = "\n\n".join(kw["paragraphs"])
    assert "alpha-pkg 1.0.0 (new since the last email)" in body
    assert ("Web app packages that ship to browsers "
            "(frontend/package-lock.json): today's lookup failed (the OSV "
            "lookup failed (ConnectionError)); it has not completed a lookup "
            "yet. The last email listed no finding for them.") in body
    assert "Build tooling" not in body
    state = dc.load_state(cfg())
    assert (state["last_success_at"], state["web_last_success_at"],
            state["web_first_run_at"]) == (1000, 0, 1000)


def test_a_failed_python_lookup_keeps_its_findings(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  npm={("app-lib", "1.0.0"): ["GHSA-test-0201"]},
                  records=WEB_RECORDS)
    send = MagicMock()
    run(lock, osv, send, 1000)
    osv.fail_ecosystem, osv.npm = "PyPI", {}
    result = run(lock, osv, send, 1000 + DAY)
    # The web finding is gone: an email, in which the Python finding of
    # the last email stands.
    assert result["emailed"] == "findings" and send.call_count == 2
    kw = send.call_args.kwargs
    assert kw["subject"] == ("1 of the server's Python packages has "
                             "published advisories")
    body = "\n\n".join(kw["paragraphs"])
    assert ("Python packages (backend/requirements.lock.txt): today's lookup "
            "failed (the OSV lookup failed (ConnectionError)); its last "
            "successful lookup was on 1970-01-01. The findings of the last "
            "email stand until it runs again:\n"
            "- alpha-pkg==1.0.0 GHSA-test-0001 "
            "https://osv.dev/vulnerability/GHSA-test-0001") in body
    assert _paragraph(body, "No longer found") == (
        "No longer found since the last email:\n"
        "- app-lib@1.0.0 GHSA-test-0201")
    # Its commands were in the last email; this one lists no steps.
    assert "What to do" not in body
    state = dc.load_state(cfg())
    assert state["findings"] == ["alpha-pkg==1.0.0 GHSA-test-0001"]
    assert state["web_findings"] == []
    assert state["last_success_at"] == 1000
    # The Python lookup works again and finds the same: nothing to send.
    osv.fail_ecosystem = None
    assert run(lock, osv, send, 1000 + 2 * DAY)["emailed"] is None


def test_a_web_part_that_keeps_failing_is_reported_alone(lock):
    osv, send = FakeOSV(), MagicMock()
    run(lock, osv, send, 1000)
    osv.fail_ecosystem = "npm"
    for day in (1, 2, 3):
        assert run(lock, osv, send, 1000 + day * DAY)["emailed"] is None
    result = run(lock, osv, send, 1000 + 4 * DAY)
    assert result["emailed"] == "not_running"
    assert result["python"]["status"] == "ok"
    kw = send.call_args.kwargs
    assert kw["subject"] == ("The dependency check of the web app's packages "
                             "has not been able to run since 1970-01-01")
    body = "\n\n".join(kw["paragraphs"])
    assert ("The daily check of the web app's locked packages "
            "(frontend/package-lock.json) against the OSV advisory database "
            "has not completed a lookup since 1970-01-01 (4 days). The last "
            "attempt failed: the OSV lookup failed (ConnectionError).") in body
    assert "Python" not in body
    for day in range(5, 11):
        run(lock, osv, send, 1000 + day * DAY)
    assert send.call_count == 1
    assert run(lock, osv, send, 1000 + 11 * DAY)["emailed"] == "not_running"


def test_a_missing_web_lock_is_a_failed_web_part(lock):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]})
    send = MagicMock()
    run(lock, osv, send, 1000)
    assert send.call_count == 1
    lock["web_lock_path"].unlink()
    for day in (1, 2, 3):
        result = run(lock, osv, send, 1000 + day * DAY)
        assert result["web"] == {"status": "lock_unreadable"}
        assert result["python"]["status"] == "ok"
        assert result["emailed"] is None
    result = run(lock, osv, send, 1000 + 4 * DAY)
    assert result["emailed"] == "not_running"
    body = "\n\n".join(send.call_args.kwargs["paragraphs"])
    assert "The last attempt failed: frontend/package-lock.json could not " \
           "be read (FileNotFoundError)." in body
    assert len(osv.posts_for("npm")) == 1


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
    assert "Python packages: no published advisories in the OSV database." \
        in result.output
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


def test_cli_prints_both_parts(lock, monkeypatch):
    osv = FakeOSV(npm={("util-x", "1.5.0"): ["GHSA-test-0202"],
                       ("build-only", "1.0.0"): ["GHSA-test-0301"]},
                  records=WEB_RECORDS)
    monkeypatch.setattr(dc, "_http_client", lambda http: osv)
    result = _cli_app(cfg(FRONTEND_URL="http://localhost:3001")) \
        .test_cli_runner().invoke(
            args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code == 0, result.output
    out = result.output
    assert "Python packages\nChecked 5 packages of" in out
    assert "Python packages: no published advisories in the OSV database." \
        in out
    assert ("Web app packages\nChecked 5 packages that ship to browsers and "
            "6 of the build tooling, of frontend/package-lock.json.") in out
    assert "Packages that ship to browsers: published advisories for 1 " \
           "package(s):" in out
    assert "- util-x 1.5.0" in out
    assert "  It ships with the app's dependency app-lib." in out
    assert ("Build tooling of the web app (react-scripts, the test "
            "libraries and the packages only they bring in; 6 checked): 1 "
            "advisory for 1 package.") in out
    assert "build-only" not in out and "GHSA-test-0301" not in out
    assert "What to do: docs/RUNBOOKS.md" in out
    assert len(osv.gets) == 1
    # On request, the build tooling's findings too, without details.
    result = _cli_app(cfg()).test_cli_runner().invoke(
        args=["dependency-check", "--build-tooling"])
    assert result.exit_code == 0, result.output
    assert "by themselves.\n  build-only 1.0.0: GHSA-test-0301\n" \
        in result.output
    assert len(osv.gets) == 2


def test_cli_a_failed_web_part_still_prints_the_python_part(
        lock, monkeypatch):
    osv = FakeOSV({("alpha-pkg", "1.0.0"): ["GHSA-test-0001"]},
                  fail_ecosystem="npm")
    monkeypatch.setattr(dc, "_http_client", lambda http: osv)
    result = _cli_app(cfg(FRONTEND_URL="http://localhost:3001")) \
        .test_cli_runner().invoke(
            args=["dependency-check", "--lock", str(lock["lock_path"])])
    assert result.exit_code != 0
    out = result.output
    assert "- alpha-pkg 1.0.0" in out
    assert "Web app packages\nThe OSV lookup failed (ConnectionError)." in out
    assert "Daily check: does not run here" in out
    assert "Error: Web app packages: The OSV lookup failed " \
           "(ConnectionError)." in out


def test_cli_daily_check_line_when_the_parts_differ(lock):
    from backend.dependency_check_cli import daily_check_line
    osv, send = FakeOSV(), MagicMock()
    run(lock, osv, send, 1000)
    osv.fail_ecosystem = "npm"
    run(lock, osv, send, 1000 + 4 * DAY)
    assert daily_check_line(cfg(), now=1000 + 4 * DAY) == (
        "Daily check: on; Python packages: last successful lookup "
        "1970-01-05 00:16 UTC; web app packages: last successful lookup "
        "1970-01-01 00:16 UTC, more than 3 days ago: the admin gets an "
        "email once a week until it runs again; it has found nothing so "
        "far.")


def test_cli_daily_check_line_with_a_state_from_before_the_web_part():
    from backend.dependency_check_cli import daily_check_line
    dc._local_state[dc.STATE_KEY] = json.dumps(OLD_STATE)
    assert daily_check_line(cfg(), now=1000 + DAY) == (
        "Daily check: on; Python packages: last successful lookup "
        "1970-01-01 00:16 UTC; web app packages: no successful lookup "
        "recorded; its last email (1970-01-01 00:16 UTC) listed 1 advisory "
        "finding(s).")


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
