"""The server's locked Python packages and the web app's locked packages,
looked up in the OSV advisory database once a day; the admin gets an
email when the findings change.

The check reports privately (Peter, 2026-12-02): a failing check in the
public repository would tell anyone which package has a published problem
until the fix is deployed. So it runs on the server, and its results go
only to SPEND_ALERT_EMAIL (the ops recipient of the spend, disk and
provider alerts) and to the terminal of whoever runs
``flask dependency-check``. The web app's packages are watched the same
way since 2026-12-10 (Peter: "give the web packages the same advisory
watch the Python packages have, reporting by the same private email").

- What is checked, in two parts:
  - Python: every ``name==version`` entry of backend/requirements.lock.txt
    in the deployed checkout, except entries whose marker excludes Linux
    (a Windows-only package). Hashes, comments and the lines under an
    entry are ignored.
  - Web: every registry package of frontend/package-lock.json in the
    deployed checkout (backend/utils/npm_lock.py), in two groups: the
    packages that ship to browsers (reachable from the app's own
    dependencies, the build tool's and the test libraries' trees left
    out) and the build tooling (the rest). Findings for packages that
    ship are reported like the Python ones. Advisories for the build
    tooling send no email by themselves: an email that goes out for
    another reason, and the terminal, give one line with their count.
    The exception is a report of a malicious package (OSV's MAL- ids):
    the build runs that code and its output ships, so it has an email of
    its own, naming the package, when a new one appears and once a week
    while any remain (the first-visit stories, 2026-12-14).
- How: OSV's querybatch endpoint, up to OSV_BATCH_SIZE packages per
  request, one part after the other (about 100 Python packages: one
  request; about 1,400 web package versions: two). An advisory's details
  (fixed releases, summary) are read only for a finding that goes into an
  email or the terminal, never for the build tooling. Only public package
  names and versions leave the server; no user's content is involved.
- When: the daily beat task (backend/tasks/dependency_check.py). It sends
  an email when the set of findings differs from the last one emailed (a
  new finding, or one gone), and a reminder once a week while findings
  remain. The last emailed sets and the time of the last email are kept
  in Redis (``loore:dependency-check:state``); without Redis (tests, a
  local run) in this process only.
- Where: only where the alert address is set and the deployment is
  production (FRONTEND_URL, read as the provider alerts name the
  deployment: provider_alerts.environment_label). Local development, the
  tests and staging make no outside request. DEPENDENCY_CHECK_ENABLED=false
  turns it off on production too.
- A failed part (its lookup failed: network, timeout, an error answer; or
  its lock could not be read) is logged as a warning, which Sentry keeps
  as a breadcrumb, not an event, and the next daily run tries again. The
  other part is reported as usual; the failed part keeps the findings of
  the last email (none of them counts as gone) and the email says that
  its lookup failed. Each part has its own last successful lookup: when
  it is more than STALE_AFTER_SECONDS old (counted from the part's first
  run while none has succeeded), the admin gets an email saying since
  when that part has not run and why, once a week while it stays so.
- A failed email is logged by the mail helper at ERROR with its traceback
  (a Sentry event, with no package name); the state records an email only
  after it was sent, so the next daily run sends it again.
"""
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from backend.utils import npm_lock
from backend.utils.provider_alerts import environment_label

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BACKEND_DIR.parent
SERVER_LOCK = BACKEND_DIR / "requirements.lock.txt"
SERVER_REQUIREMENTS = BACKEND_DIR / "requirements.txt"

OSV_QUERYBATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns/"
OSV_PAGE_URL = "https://osv.dev/vulnerability/"
ECOSYSTEM = "PyPI"
NPM_ECOSYSTEM = "npm"
# OSV's limit on the queries in one querybatch request.
OSV_BATCH_SIZE = 1000
# A package version with more advisories than one answer holds comes with
# a page token; at most this many further pages are read for it.
MAX_EXTRA_PAGES = 10
# HEURISTIC: seconds to connect and to wait for each read of an answer.
# One querybatch request for about a hundred packages answers in well
# under a second, one for a thousand in a few seconds.
TIMEOUT = (10, 30)

# HEURISTIC: while findings remain unchanged, a reminder once a week; the
# same while the check cannot run.
REMINDER_SECONDS = 7 * 24 * 3600
# HEURISTIC: when the last successful lookup is more than this old, the
# admin is told that the check is not running (a day or two of a network
# problem passes by itself; a week without a check is too long not to
# know).
STALE_AFTER_SECONDS = 3 * 24 * 3600

STATE_KEY = "loore:dependency-check:state"
REFRESH_COMMAND = "scripts/refresh_dependency_lock.sh --now {name}"
WEB_DIRECT_COMMAND = ("cd frontend && npm install --legacy-peer-deps "
                      "{name}@{version}")
WEB_NESTED_COMMAND = "cd frontend && npm update --legacy-peer-deps {name}"
RUNBOOK = ('docs/RUNBOOKS.md, "A dependency advisory email arrived: what '
           'to do"')

# The two parts of the check.
PYTHON = "python"
WEB = "web"
PARTS = (PYTHON, WEB)
PART_TITLES = {
    PYTHON: "Python packages (backend/requirements.lock.txt)",
    WEB: "Web app packages that ship to browsers "
         "(frontend/package-lock.json)",
}
PART_DESCRIPTIONS = {
    PYTHON: "the server's locked Python packages",
    WEB: "the web app's locked packages (frontend/package-lock.json)",
}

# The marker variables of the server's operating system; the others (the
# Python version, the machine) are the running interpreter's.
LINUX_MARKER_ENVIRONMENT = {"sys_platform": "linux",
                            "platform_system": "Linux",
                            "os_name": "posix"}

_ENTRY_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*"
    r"(?P<version>[^\s;\\]+)\s*(?:;(?P<marker>[^\\]*))?\\?\s*$")
_SEMVER_RE = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$")

_local_state = {}
_local_lock = threading.Lock()


class LookupFailed(Exception):
    """OSV could not be asked or gave no usable answer. The message holds
    no package name."""


def normalize(name):
    """A package name as PEP 503 compares it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _on_linux(marker):
    """Whether an entry with *marker* is installed on the server. An
    unreadable marker counts as installed: checking one entry too many is
    better than missing one."""
    if not marker:
        return True
    try:
        from packaging.markers import Marker
        return bool(Marker(marker).evaluate(LINUX_MARKER_ENVIRONMENT))
    except Exception:
        return True


def parse_lock(text):
    """The entries of a lock: ([(name, version), ...], [skipped name, ...]).
    Names are normalized; an entry listed twice counts once. *skipped*
    names the entries whose marker excludes Linux."""
    entries, skipped, seen = [], [], set()
    for line in text.splitlines():
        match = _ENTRY_RE.match(line)
        if not match:
            continue
        name = normalize(match.group("name"))
        version = match.group("version")
        if not _on_linux((match.group("marker") or "").strip()):
            if name not in skipped:
                skipped.append(name)
            continue
        if (name, version) not in seen:
            seen.add((name, version))
            entries.append((name, version))
    return entries, skipped


def read_lock(path=None):
    """parse_lock of the file at *path* (default: the server's lock).
    Raises OSError when it cannot be read."""
    return parse_lock(Path(path or SERVER_LOCK).read_text())


def _http_client(http):
    if http is not None:
        return http
    import requests
    return requests


def _answer(response):
    status = getattr(response, "status_code", None)
    if status != 200:
        raise LookupFailed(f"HTTP {status}")
    try:
        return response.json()
    except ValueError:
        raise LookupFailed("an answer that is not JSON")


def _post(http, url, payload):
    try:
        response = http.post(url, json=payload, timeout=TIMEOUT)
    except Exception as exc:
        raise LookupFailed(type(exc).__name__)
    return _answer(response)


def _get(http, url):
    try:
        response = http.get(url, timeout=TIMEOUT)
    except Exception as exc:
        raise LookupFailed(type(exc).__name__)
    return _answer(response)


def _ids(result):
    return [v["id"] for v in (result.get("vulns") or [])
            if isinstance(v, dict) and v.get("id")]


def query_osv(entries, http=None, ecosystem=ECOSYSTEM):
    """{(name, version): [advisory id, ...]} for the entries OSV has
    advisories for, OSV_BATCH_SIZE entries per request. Raises
    LookupFailed (also when a later request fails: no partial answer)."""
    http = _http_client(http)
    hits = {}
    for start in range(0, len(entries), OSV_BATCH_SIZE):
        chunk = entries[start:start + OSV_BATCH_SIZE]
        queries = [{"package": {"name": name, "ecosystem": ecosystem},
                    "version": version} for name, version in chunk]
        answer = _post(http, OSV_QUERYBATCH_URL, {"queries": queries})
        results = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(results, list) or len(results) != len(queries):
            raise LookupFailed("an answer of an unexpected shape")
        for entry, query, result in zip(chunk, queries, results):
            result = result if isinstance(result, dict) else {}
            ids = _ids(result)
            token, pages = result.get("next_page_token"), 0
            while token and pages < MAX_EXTRA_PAGES:
                more = _post(http, OSV_QUERYBATCH_URL,
                             {"queries": [dict(query, page_token=token)]})
                more = ((more.get("results") or [{}])[0]
                        if isinstance(more, dict) else {})
                more = more if isinstance(more, dict) else {}
                ids += _ids(more)
                token, pages = more.get("next_page_token"), pages + 1
            if ids:
                hits[entry] = sorted(set(ids))
    return hits


@dataclass
class Advisory:
    """One advisory of a finding, as OSV's record of it says (read only
    when an email or the terminal shows it)."""
    id: str
    read: bool = False
    summary: str = ""
    # The first release after the installed one that fixes it, if any.
    fixed: str = ""
    aliases: tuple = ()
    withdrawn: bool = False


@dataclass
class Finding:
    name: str
    version: str
    ids: list
    advisories: list = field(default_factory=list)
    pinned_note: str = ""
    ecosystem: str = ECOSYSTEM
    # Web: the app dependency it ships with (its own name for one of the
    # app's own dependencies).
    via: str = ""

    def keys(self):
        return {finding_key(self.name, self.version, i, self.ecosystem)
                for i in self.ids}

    @property
    def details_read(self):
        return bool(self.advisories) and all(a.read for a in self.advisories)

    @property
    def fixed_by(self):
        """The first release that fixes every advisory read, or ""."""
        versions = [a.fixed for a in self.advisories if a.fixed]
        return _newest(versions, self.ecosystem) if versions else ""

    @property
    def direct(self):
        """Web: whether this is the installed copy of one of the app's own
        dependencies."""
        return self.ecosystem == NPM_ECOSYSTEM and self.via == self.name


def finding_key(name, version, advisory_id, ecosystem=ECOSYSTEM):
    if ecosystem == NPM_ECOSYSTEM:
        return f"{name}@{version} {advisory_id}"
    return f"{name}=={version} {advisory_id}"


def finding_keys(hits, ecosystem=ECOSYSTEM):
    return {finding_key(name, version, i, ecosystem)
            for (name, version), ids in hits.items() for i in ids}


def _semver_key(value):
    """A sort key for an npm release (semantic versioning: a pre-release
    comes before its release), or None."""
    match = _SEMVER_RE.match(str(value).strip())
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    if pre is None:
        pre_key = (1,)
    else:
        pre_key = (0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p)
                            for p in pre.split(".")))
    return (int(major), int(minor), int(patch), pre_key)


def _version_key(value, ecosystem):
    """A sort key for a release of *ecosystem*, or None (one that cannot
    be compared)."""
    if ecosystem == NPM_ECOSYSTEM:
        return _semver_key(value)
    from packaging.version import InvalidVersion, Version
    try:
        return Version(str(value))
    except InvalidVersion:
        return None


def _newest(values, ecosystem=ECOSYSTEM):
    keyed = [(_version_key(v, ecosystem), v) for v in values]
    if all(key is not None for key, _ in keyed):
        return max(keyed)[1]
    return sorted(values)[-1]


def _same_name(a, b, ecosystem):
    if ecosystem == NPM_ECOSYSTEM:
        return a.lower() == b.lower()
    return normalize(a) == normalize(b)


def _fixed_values(record, name, ecosystem=ECOSYSTEM):
    """Every release OSV's *record* names as fixed for *name* in
    *ecosystem*. GIT ranges are left out: they name commits, not
    releases."""
    fixed = set()
    for affected in record.get("affected") or []:
        if not isinstance(affected, dict):
            continue
        package = affected.get("package") or {}
        if package.get("ecosystem") != ecosystem or not _same_name(
                package.get("name") or "", name, ecosystem):
            continue
        for rng in affected.get("ranges") or []:
            if not isinstance(rng, dict) or rng.get("type") == "GIT":
                continue
            for event in rng.get("events") or []:
                value = event.get("fixed") if isinstance(event, dict) else None
                if value:
                    fixed.add(str(value))
    return fixed


def _first_fix(record, name, version, ecosystem=ECOSYSTEM):
    """The first release after the installed *version* that OSV's
    *record* says fixes it for *name*, or "" (none listed, or releases
    that cannot be compared)."""
    installed = _version_key(version, ecosystem)
    if installed is None:
        return ""
    later = []
    for value in _fixed_values(record, name, ecosystem):
        release = _version_key(value, ecosystem)
        if release is not None and release > installed:
            later.append((release, value))
    return min(later)[1] if later else ""


def _requirement_ranges(path=None):
    """{normalized name: specifier} of backend/requirements.txt."""
    ranges = {}
    try:
        from packaging.requirements import Requirement
        lines = Path(path or SERVER_REQUIREMENTS).read_text().splitlines()
    except Exception:
        return ranges
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        try:
            requirement = Requirement(line)
        except Exception:
            continue
        if str(requirement.specifier):
            ranges[normalize(requirement.name)] = requirement.specifier
    return ranges


def _pinned_note(finding, ranges):
    """A line for a fix the range in backend/requirements.txt does not
    allow: --now does not reach it until the range is changed."""
    specifier = ranges.get(finding.name)
    if specifier is None or not finding.fixed_by:
        return ""
    try:
        if specifier.contains(finding.fixed_by, prereleases=True):
            return ""
    except Exception:
        return ""
    return (f"backend/requirements.txt allows {finding.name}{specifier} "
            f"only: change that range there to allow {finding.fixed_by} "
            f"first, then run the command.")


def build_findings(hits, http=None, details=True, requirements_path=None,
                   ecosystem=ECOSYSTEM, web_lock=None):
    """Findings, sorted by name, from query_osv's *hits*; with *details*
    each advisory's record is read for its summary and fixed release. A
    record that cannot be read leaves its advisory without them, and the
    rest are not read (they would most likely fail too). *web_lock* (an
    npm_lock.WebLock) says which app dependency a web finding ships
    with."""
    via = web_lock.via if web_lock is not None else {}
    findings = [Finding(name, version, list(ids),
                        [Advisory(i) for i in ids], ecosystem=ecosystem,
                        via=via.get((name, version), ""))
                for (name, version), ids in sorted(hits.items())]
    if not details or not findings:
        return findings
    http = _http_client(http)
    ranges = _requirement_ranges(requirements_path) \
        if ecosystem == ECOSYSTEM else {}
    failed = False
    for finding in findings:
        for advisory in finding.advisories:
            if failed:
                break
            try:
                record = _get(http, OSV_VULN_URL + quote(advisory.id, safe=""))
            except LookupFailed as exc:
                logger.warning("Dependency check: an advisory's details "
                               "could not be read (%s); it is listed "
                               "without them", exc)
                failed = True
                break
            if not isinstance(record, dict):
                continue
            advisory.read = True
            advisory.summary = " ".join(
                str(record.get("summary") or "").split())[:200]
            advisory.fixed = _first_fix(record, finding.name,
                                        finding.version, ecosystem)
            aliases = record.get("aliases")
            advisory.aliases = tuple(
                a for a in aliases if isinstance(a, str)
            ) if isinstance(aliases, list) else ()
            advisory.withdrawn = bool(record.get("withdrawn"))
        if ecosystem == ECOSYSTEM:
            finding.pinned_note = _pinned_note(finding, ranges)
    return findings


def _same_problem(a, b):
    return b.id in a.aliases or a.id in b.aliases


def _alias_groups(advisories):
    """*advisories* grouped so that records of one problem (OSV often has
    a GHSA and a PYSEC record of it, each naming the other an alias) share
    a group."""
    groups = []
    for advisory in advisories:
        for group in groups:
            if any(_same_problem(advisory, other) for other in group):
                group.append(advisory)
                break
        else:
            groups.append([advisory])
    return groups


def _advisory_line(group, version, ecosystem=ECOSYSTEM):
    text = " / ".join(a.id for a in group)
    summary = next((a.summary for a in group if a.summary), "")
    if summary:
        text += f": {summary}"
    if any(a.withdrawn for a in group):
        text += " (withdrawn by its publisher)"
    fixed = [a.fixed for a in group if a.fixed]
    if fixed:
        text += f". Fixed in {_newest(fixed, ecosystem)}."
    elif all(a.read for a in group):
        text += f". OSV lists no release after {version} that fixes it."
    else:
        text += ". (Its details could not be read: see the link.)"
    return f"- {text} {OSV_PAGE_URL}{group[0].id}"


def _new_major(finding):
    """Whether the fix of a web finding is in a later major release than
    the installed one (npm's ranges like ^6.2.0 stop before it)."""
    fixed = _semver_key(finding.fixed_by)
    installed = _semver_key(finding.version)
    return bool(fixed and installed and fixed[0] > installed[0])


def _web_update_lines(finding):
    fixed = finding.fixed_by
    if finding.direct:
        lines = ["It is one of the app's own dependencies "
                 "(frontend/package.json).",
                 "Update it at once: " + WEB_DIRECT_COMMAND.format(
                     name=finding.name, version=fixed or "latest")]
        if _new_major(finding):
            lines.append(f"{fixed} is a new major release: read its upgrade "
                         f"notes and try the app with it before merging.")
        return lines
    lines = []
    if finding.via:
        lines.append(f"It ships with the app's dependency {finding.via}.")
    elif finding.name in npm_lock.ALWAYS_SHIPPED:
        lines.append("The build tool writes its code into every bundle.")
    if _new_major(finding):
        lines.append(f"The fix ({fixed}) is a new major release, which npm "
                     f"update does not reach: update "
                     f"{finding.via or 'the package that uses it'} to a "
                     f"release that uses it (see the runbook).")
        return lines
    lines.append("Update it at once: "
                 + WEB_NESTED_COMMAND.format(name=finding.name)
                 + f" (if frontend/package-lock.json still has "
                   f"{finding.version} afterwards, add an override: see "
                   f"the runbook)")
    return lines


def describe_finding(finding, new=False):
    """The lines about one finding, for the email and the terminal: one
    line per problem, then the command that updates the package."""
    lines = [f"{finding.name} {finding.version}"
             + (" (new since the last email)" if new else "")]
    groups = _alias_groups(finding.advisories)
    lines += [_advisory_line(group, finding.version, finding.ecosystem)
              for group in groups]
    if len(groups) > 1 and all(a.fixed for a in finding.advisories):
        lines.append(f"The first release that fixes all of them: "
                     f"{finding.fixed_by}")
    if finding.ecosystem == NPM_ECOSYSTEM:
        return lines + _web_update_lines(finding)
    lines.append("Update it at once: "
                 + REFRESH_COMMAND.format(name=finding.name))
    if finding.pinned_note:
        lines.append(finding.pinned_note)
    return lines


def _key_lines(keys):
    """A line per finding key, with the advisory's link."""
    return [f"- {key} {OSV_PAGE_URL}{key.rsplit(' ', 1)[1]}"
            for key in sorted(keys)]


def _gone_lines(gone_keys):
    return [f"- {key}" for key in sorted(gone_keys)]


def _package_count(keys):
    """How many installed packages the finding *keys* name."""
    return len({key.rsplit(" ", 1)[0] for key in keys})


def _plural(count, one, many):
    return f"{count} {one if count == 1 else many}"


def _day(timestamp):
    return time.strftime("%Y-%m-%d", time.gmtime(timestamp))


# --- the build tooling ---------------------------------------------------------

def build_tooling_counts(build_hits):
    """(advisories, packages, malicious): how many distinct advisories the
    build tooling has, for how many installed packages, and how many of
    the advisories are reports of a malicious package (OSV's MAL- ids).
    From the batch answer only: it carries no severity, and reading every
    record for one would take a request per advisory."""
    ids = {i for ids in build_hits.values() for i in ids}
    return (len(ids), len(build_hits),
            len({i for i in ids if i.startswith("MAL-")}))


BUILD_TOOLING_WHAT = ("react-scripts, the test libraries and the packages "
                      "only they bring in")


def build_tooling_line(build_checked, build_hits):
    """The one line about the web app's build tooling, for the email and
    the terminal. No package is named."""
    head = (f"Build tooling of the web app ({BUILD_TOOLING_WHAT}; "
            f"{build_checked} checked): ")
    advisories, packages, malicious = build_tooling_counts(build_hits)
    if not advisories:
        return head + "no published advisories."
    text = head + (f"{_plural(advisories, 'advisory', 'advisories')} for "
                   f"{_plural(packages, 'package', 'packages')}")
    if malicious:
        return text + (f", {malicious} of them "
                       f"{'a report' if malicious == 1 else 'reports'} of "
                       f"a malicious package, which has an email of its "
                       f"own (see the runbook). The others matter only "
                       f"while the web app is built, and send no email by "
                       f"themselves.")
    return text + (". They matter only while the web app is built, and "
                   "send no email by themselves.")


# --- a malicious package in the build tooling ----------------------------------
# The one kind of build tooling advisory that emails by itself (the
# first-visit stories, 2026-12-14): OSV's reports of a malicious package
# (MAL- ids). The build runs the package's code and what it builds
# ships, so it cannot wait for a routine update. The same recipient and
# the same production-only rule as the other emails (runs_here); state
# fields of its own, so the findings email and its reminders are as
# before.

MALICIOUS_PREFIX = "MAL-"


def malicious_build_keys(build_hits):
    """The finding keys ("name@version MAL-...") of the build tooling's
    reports of a malicious package."""
    return {finding_key(name, version, i, NPM_ECOSYSTEM)
            for (name, version), ids in build_hits.items() for i in ids
            if i.startswith(MALICIOUS_PREFIX)}


def malicious_email_due(current, state, now):
    """"new" when *current* (the build tooling's malicious keys) holds one
    the last such email did not name, "reminder" when it is unchanged and
    not empty REMINDER_SECONDS after that email, else None (also when some
    are gone: that sends nothing)."""
    stored = set((state or {}).get("build_malicious") or [])
    if current - stored:
        return "new"
    sent = (state or {}).get("build_malicious_emailed_at") or 0
    if current and now - sent >= REMINDER_SECONDS:
        return "reminder"
    return None


def compose_malicious_email(keys, build_checked, reminder=False,
                            last_email_at=None):
    """(subject, heading, paragraphs) of the email about the build
    tooling's reports of a malicious package (*keys*), each named with its
    version and the report's link."""
    count = _package_count(keys)
    if count == 1:
        subject = "A package in the web app's build tooling is reported " \
                  "as malicious"
        heading = "A malicious package in the build tooling"
    else:
        subject = (f"{count} packages in the web app's build tooling are "
                   f"reported as malicious")
        heading = "Malicious packages in the build tooling"
    if reminder:
        subject = "Reminder: " + subject
    reports = "a report" if len(keys) == 1 else "reports"
    intro = (f"The daily check of the web app's locked packages "
             f"(frontend/package-lock.json) against the OSV advisory "
             f"database found {reports} of a malicious package in the "
             f"build tooling ({BUILD_TOOLING_WHAT}; {build_checked} "
             f"checked):\n" + "\n".join(_key_lines(keys)))
    if reminder and last_email_at:
        intro += (f"\nThis is the weekly reminder: nothing has changed "
                  f"since the email of {_day(last_email_at)}.")
    return subject, heading, [
        intro,
        f"What to do ({RUNBOOK}): do not wait for a routine update. The "
        "build runs this code, and what it builds ships. Remove or replace "
        "the package as for a web app finding; `flask dependency-check "
        "--build-tooling` on the server lists the build tooling's "
        "advisories. Nothing has been changed on the server.",
        "This email is sent when a new report of a malicious package "
        "appears in the build tooling, and once a week while any remain. "
        "The results are not published anywhere else.",
    ]


# --- one part of a run -----------------------------------------------------------

@dataclass
class Part:
    """One part of a run: the server's Python packages or the web app's."""
    name: str
    # "ok", "lookup_failed" or "lock_unreadable".
    status: str = "ok"
    # Why the lookup did not complete; no package name.
    what: str = ""
    checked: int = 0
    skipped: list = field(default_factory=list)
    # The findings that are reported: (name, version) -> [advisory id].
    hits: dict = field(default_factory=dict)
    # Web only: the build tooling's count and findings.
    build_checked: int = 0
    build_hits: dict = field(default_factory=dict)
    web_lock: object = None

    @property
    def ok(self):
        return self.status == "ok"

    @property
    def ecosystem(self):
        return NPM_ECOSYSTEM if self.name == WEB else ECOSYSTEM

    def keys(self):
        return finding_keys(self.hits, self.ecosystem)

    def summary(self):
        """Counts only, no package names: it goes to the worker's log."""
        if self.status == "lock_unreadable":
            return {"status": self.status}
        out = {"status": self.status, "checked": self.checked}
        if self.name == PYTHON:
            out["skipped"] = len(self.skipped)
        else:
            out["build_checked"] = self.build_checked
        if self.ok:
            out["findings"] = len(self.hits)
            if self.name == WEB:
                advisories, packages, _ = build_tooling_counts(
                    self.build_hits)
                out.update(build_advisories=advisories,
                           build_packages=packages)
        return out


def split_web_hits(web_lock, hits):
    """(the hits of packages that ship, the hits of the build tooling)."""
    shipped = set(web_lock.shipped)
    return ({k: v for k, v in hits.items() if k in shipped},
            {k: v for k, v in hits.items() if k not in shipped})


def _look_up_python(lock_path, http):
    part = Part(PYTHON)
    try:
        entries, part.skipped = read_lock(lock_path)
    except OSError as exc:
        part.status = "lock_unreadable"
        part.what = f"the lock file could not be read ({type(exc).__name__})"
        logger.warning("Dependency check: %s", part.what)
        return part
    part.checked = len(entries)
    try:
        part.hits = query_osv(entries, http)
    except LookupFailed as exc:
        part.status = "lookup_failed"
        part.what = f"the OSV lookup failed ({exc})"
        logger.warning("Dependency check: %s; the next daily run tries "
                       "again", part.what)
    return part


def _look_up_web(package_path, lock_path, http):
    part = Part(WEB)
    try:
        web_lock = npm_lock.read(package_path, lock_path)
    except ValueError as exc:
        part.status = "lock_unreadable"
        part.what = str(exc) if isinstance(exc, npm_lock.UnreadableLock) \
            else f"the web app's lock could not be read ({type(exc).__name__})"
        logger.warning("Dependency check (web app): %s", part.what)
        return part
    part.web_lock = web_lock
    part.checked, part.build_checked = (len(web_lock.shipped),
                                        len(web_lock.build))
    try:
        hits = query_osv(web_lock.shipped + web_lock.build, http,
                         NPM_ECOSYSTEM)
    except LookupFailed as exc:
        part.status = "lookup_failed"
        part.what = f"the OSV lookup failed ({exc})"
        logger.warning("Dependency check (web app): %s; the next daily run "
                       "tries again", part.what)
        return part
    part.hits, part.build_hits = split_web_hits(web_lock, hits)
    return part


# --- the email about findings ----------------------------------------------------

def _subject_and_heading(counts, reminder):
    pieces = []
    if counts[PYTHON]:
        pieces.append(f"{counts[PYTHON]} of the server's Python packages")
    if counts[WEB]:
        pieces.append(f"{counts[WEB]} of the web app's packages")
    if not pieces:
        return ("The server's Python packages and the web app's packages "
                "have no published advisories now",
                "No published advisories now")
    single = len(pieces) == 1 and (counts[PYTHON] or counts[WEB]) == 1
    subject = (f"{'Reminder: ' if reminder else ''}{' and '.join(pieces)} "
               f"{'has' if single else 'have'} published advisories")
    if not counts[WEB]:
        heading = "Python packages with published advisories"
    elif not counts[PYTHON]:
        heading = "Web app packages with published advisories"
    else:
        heading = "Packages with published advisories"
    return subject, heading


def _section(part, findings, current, previous, reminder,
             last_success_at):
    """The paragraphs of one part: its findings, the ones gone, or why
    today's lookup failed and what the last email listed."""
    title = PART_TITLES[part.name]
    if not part.ok:
        if last_success_at:
            since = (f"its last successful lookup was on "
                     f"{_day(last_success_at)}")
        else:
            since = "it has not completed a lookup yet"
        text = f"{title}: today's lookup failed ({part.what}); {since}."
        if current:
            return [text + " The findings of the last email stand until "
                    "it runs again:\n" + "\n".join(_key_lines(current))]
        return [text + " The last email listed no finding for them."]
    checked = f"{part.checked} checked"
    if findings:
        paragraphs = [f"{title}, {checked}: published advisories for "
                      f"{_plural(len(findings), 'package', 'packages')}."]
        for finding in findings:
            new = not reminder and bool(finding.keys() - previous)
            paragraphs.append("\n".join(describe_finding(finding, new)))
    else:
        paragraphs = [f"{title}, {checked}: no published advisories."]
    gone = previous - current
    # Still found, but its package now counts as build tooling.
    moved = gone & finding_keys(part.build_hits, part.ecosystem)
    if gone - moved:
        paragraphs.append("No longer found since the last email:\n"
                          + "\n".join(_gone_lines(gone - moved)))
    if moved:
        paragraphs.append("Still found, but now counted as build tooling, "
                          "which sends no email:\n"
                          + "\n".join(_gone_lines(moved)))
    return paragraphs


def _what_to_do(counts):
    """The steps for the parts whose findings this email lists with their
    commands (*counts*: how many per part)."""
    steps = []
    if counts[PYTHON]:
        steps.append("for the Python packages, in a checkout of main, run "
                     "the command above for each package, commit the "
                     "changed lock files on a new branch, open a pull "
                     "request, merge it, and the deploy installs the new "
                     "release")
    if counts[WEB]:
        steps.append("for the web app's packages, in a checkout of main on "
                     "a new branch, run the command above for each package, "
                     "check that `npm ci --ignore-scripts "
                     "--legacy-peer-deps` and `npm run build` pass in "
                     "frontend/, commit frontend/package.json and "
                     "frontend/package-lock.json, open a pull request, "
                     "merge it, and the deploy builds the web app from the "
                     "new lock")
    return (f"What to do ({RUNBOOK}): " + "; ".join(steps)
            + ". Nothing has been changed on the server.")


def compose_email(parts, findings, current, previous, reminder=False,
                  last_email_at=None, last_success=None):
    """(subject, heading, paragraphs) of the email; each paragraph is
    plain text whose lines are separated by newlines. *parts*,
    *findings* (None for a failed part), *current* and *previous* (sets
    of finding keys) and *last_success* (times) are keyed by part."""
    last_success = last_success or {}
    counts = {name: _package_count(current[name]) for name in PARTS}
    subject, heading = _subject_and_heading(counts, reminder)
    if counts[PYTHON] or counts[WEB]:
        found = []
        if counts[PYTHON]:
            found.append(_plural(counts[PYTHON], "Python package",
                                 "Python packages"))
        if counts[WEB]:
            found.append(_plural(counts[WEB], "web app package",
                                 "web app packages") + " that ship to "
                         "browsers")
        intro = (f"The daily check of the server's locked packages against "
                 f"the OSV advisory database found published advisories "
                 f"for {' and '.join(found)}.")
        if reminder and last_email_at:
            intro += (f" This is the weekly reminder: nothing has changed "
                      f"since the email of {_day(last_email_at)}.")
    else:
        intro = ("The daily check of the server's locked packages against "
                 "the OSV advisory database no longer finds the published "
                 "advisories of the last email.")
    paragraphs = [intro]
    for name in PARTS:
        paragraphs += _section(parts[name], findings[name], current[name],
                               previous[name], reminder,
                               last_success.get(name))
    web = parts[WEB]
    if web.ok:
        paragraphs.append(build_tooling_line(web.build_checked,
                                             web.build_hits))
    # A failed part's findings were in the last email with their commands.
    listed = {name: len(findings[name] or []) for name in PARTS}
    if listed[PYTHON] or listed[WEB]:
        paragraphs.append(_what_to_do(listed))
    paragraphs.append(
        "This email is sent when the findings change, and once a week "
        "while any remain; advisories for the web app's build tooling "
        "alone send none, except a report of a malicious package, which "
        "has an email of its own. The results are not published anywhere "
        "else.")
    return subject, heading, paragraphs


# --- the state ----------------------------------------------------------------
# One JSON value: the findings of the last email and its time; for each
# part, the time of its first run, of its last successful lookup, and of
# the last email saying it cannot run. The Python part keeps the names of
# the state from before the web part was added ("findings",
# "first_run_at", ...), so a state stored then reads as the Python part's,
# and the web part's fields start empty.

STATE_FIELDS = ("emailed_at", "first_run_at", "last_success_at",
                "failure_emailed_at", "web_first_run_at",
                "web_last_success_at", "web_failure_emailed_at",
                "build_malicious_emailed_at")
# build_malicious: the build tooling's reports of a malicious package that
# the last email about them named (a state stored before has none).
LIST_FIELDS = ("findings", "web_findings", "build_malicious")


def state_field(part, name):
    """The state's field *name* of *part* ("findings", "first_run_at",
    "last_success_at", "failure_emailed_at")."""
    return name if part == PYTHON else f"web_{name}"


def _redis(config):
    from backend.utils.provider_alerts import _redis as redis_client
    return redis_client(config)


def _read_state(config):
    try:
        client = _redis(config)
        if client is not None:
            return client.get(STATE_KEY)
    except Exception:
        logger.warning("Dependency check: Redis unavailable; using this "
                       "process's memory", exc_info=True)
    with _local_lock:
        return _local_state.get(STATE_KEY)


def new_state(first_run_at):
    state = {name: 0 for name in STATE_FIELDS}
    state.update({name: [] for name in LIST_FIELDS})
    for part in PARTS:
        state[state_field(part, "first_run_at")] = first_run_at
    return state


def load_state(config):
    """The stored state, every field present (a missing time is 0, a
    missing list empty), or None when nothing was stored."""
    raw = _read_state(config)
    if raw is None:
        return None
    try:
        if isinstance(raw, bytes):
            raw = raw.decode()
        stored = json.loads(raw)
        state = {name: list(stored.get(name) or []) for name in LIST_FIELDS}
        for name in STATE_FIELDS:
            state[name] = float(stored.get(name) or 0)
        return state
    except (ValueError, TypeError, AttributeError):
        return None


def save_state(config, state):
    raw = json.dumps({**{name: sorted(state.get(name) or [])
                         for name in LIST_FIELDS},
                      **{name: int(state.get(name) or 0)
                         for name in STATE_FIELDS}})
    try:
        client = _redis(config)
        if client is not None:
            client.set(STATE_KEY, raw)
            return
    except Exception:
        logger.warning("Dependency check: Redis unavailable; remembering "
                       "in this process only", exc_info=True)
    with _local_lock:
        _local_state[STATE_KEY] = raw


def stored_keys(state, part):
    """The finding keys of *part* in the last email."""
    return set(state[state_field(part, "findings")]) if state else set()


# --- the daily run -----------------------------------------------------------

def enabled(config):
    return bool(config.get("DEPENDENCY_CHECK_ENABLED", True))


def runs_here(config):
    """Whether the daily check works here: the alert address is set and
    this is the production deployment."""
    return bool((config.get("SPEND_ALERT_EMAIL") or "").strip()) \
        and environment_label(config) == "prod"


def email_due(current, state, now):
    """Which email the findings *current* ({part: set of keys}) call for,
    given the *state* of the last one: "findings" (new or changed),
    "cleared" (all gone), "reminder" (unchanged for REMINDER_SECONDS) or
    None."""
    changed = any(current[part] != stored_keys(state, part)
                  for part in PARTS)
    anything = any(current[part] for part in PARTS)
    if changed:
        return "findings" if anything else "cleared"
    if anything and now - state["emailed_at"] >= REMINDER_SECONDS:
        return "reminder"
    return None


def working_since(state, part=PYTHON):
    """The time *part* of the check last worked: its last successful
    lookup, else its first run (the clock starts there), else 0."""
    return (state[state_field(part, "last_success_at")]
            or state[state_field(part, "first_run_at")])


def not_running_email_due(state, now, part=PYTHON):
    """Whether *part* has not worked for more than STALE_AFTER_SECONDS
    and no email has said so in the last REMINDER_SECONDS."""
    since = working_since(state, part)
    if not since or now - since <= STALE_AFTER_SECONDS:
        return False
    sent = state[state_field(part, "failure_emailed_at")]
    return not sent or now - sent >= REMINDER_SECONDS


def check_and_report(config, now=None, http=None, send_email=None,
                     lock_path=None, requirements_path=None,
                     web_package_path=None, web_lock_path=None):
    """The daily run: look both parts' locked packages up and email the
    admin when the findings changed or a reminder is due, when the build
    tooling has a new report of a malicious package (or its weekly
    reminder is due), or when a part has not been able to run for more
    than STALE_AFTER_SECONDS. Returns a
    summary with counts only (no package names: it goes to the worker's
    log): "status" is "ok", "lookup_failed" (a part did not complete; its
    own status says why) or "email_failed". *http* (an object with
    requests' post and get) and *send_email* are injectable for tests."""
    if not enabled(config):
        return {"status": "off"}
    if not runs_here(config):
        return {"status": "not_configured"}
    now = time.time() if now is None else now
    state = load_state(config)
    parts = {PYTHON: _look_up_python(lock_path, http),
             WEB: _look_up_web(web_package_path, web_lock_path, http)}
    updated = _times_updated(state, parts, now)
    summary = {"status": "ok" if all(p.ok for p in parts.values())
               else "lookup_failed", "emailed": None,
               PYTHON: parts[PYTHON].summary(), WEB: parts[WEB].summary()}
    emailed, failed = [], False

    if any(p.ok for p in parts.values()):
        # A failed part keeps the findings of the last email.
        current = {name: part.keys() if part.ok else stored_keys(state, name)
                   for name, part in parts.items()}
        kind = email_due(current, state, now)
        if kind is not None:
            if _send_report(config, kind, parts, current, state, http,
                            send_email, requirements_path):
                updated.update(findings=sorted(current[PYTHON]),
                               web_findings=sorted(current[WEB]),
                               emailed_at=now)
                emailed.append(kind)
            else:
                failed = True

    # A malicious package in the build tooling: an email of its own.
    # While the web part's lookup fails, what the last such email named
    # stands, as the findings do.
    if parts[WEB].ok:
        malicious = malicious_build_keys(parts[WEB].build_hits)
        due = malicious_email_due(malicious, updated, now)
        if due is not None:
            subject, heading, paragraphs = compose_malicious_email(
                malicious, parts[WEB].build_checked,
                reminder=due == "reminder",
                last_email_at=updated.get("build_malicious_emailed_at"))
            if _send(config, subject, heading, paragraphs, send_email):
                updated.update(build_malicious=sorted(malicious),
                               build_malicious_emailed_at=now)
                emailed.append("malicious")
            else:
                failed = True
        elif malicious != set(updated.get("build_malicious") or []):
            # Gone (all or some): nothing is sent; one that comes back
            # is new again.
            updated["build_malicious"] = sorted(malicious)

    stale = [part for name, part in parts.items()
             if not part.ok and not_running_email_due(updated, now, name)]
    if stale:
        subject, heading, paragraphs = compose_not_running_email(
            updated, stale, now)
        if _send(config, subject, heading, paragraphs, send_email):
            for part in stale:
                updated[state_field(part.name, "failure_emailed_at")] = now
            emailed.append("not_running")
        else:
            failed = True

    if failed:
        summary["status"] = "email_failed"
    summary["emailed"] = "+".join(emailed) or None
    save_state(config, updated)
    return summary


def _times_updated(state, parts, now):
    """The state with each part's times after this run: a successful
    lookup now, or for a failed part whose clock has not started (its
    first run, or a state stored before its times were kept), the clock
    started now."""
    updated = dict(state) if state else new_state(now)
    for name, part in parts.items():
        if part.ok:
            updated[state_field(name, "last_success_at")] = now
            updated[state_field(name, "failure_emailed_at")] = 0
        elif not working_since(updated, name):
            updated[state_field(name, "first_run_at")] = now
    return updated


def compose_not_running_email(state, parts, now):
    """(subject, heading, paragraphs) of the email saying that the failed
    *parts* have not been able to run. No package is named."""
    paragraphs, since_days = [], []
    for part in parts:
        since = working_since(state, part.name)
        day = _day(since)
        since_days.append((since, day))
        days = int((now - since) // (24 * 3600))
        if state[state_field(part.name, "last_success_at")]:
            when = f"since {day} ({days} days)"
        else:
            when = f"since it first ran, on {day} ({days} days)"
        paragraphs.append(
            f"The daily check of {PART_DESCRIPTIONS[part.name]} against "
            f"the OSV advisory database has not completed a lookup {when}. "
            f"The last attempt failed: {part.what}.")
    day = min(since_days)[1]
    if len(parts) == len(PARTS):
        subject = f"The dependency check has not been able to run since {day}"
    else:
        which = ("the web app's packages" if parts[0].name == WEB
                 else "the Python packages")
        subject = (f"The dependency check of {which} has not been able to "
                   f"run since {day}")
    paragraphs += [
        "Until it runs again, a newly published advisory for one of these "
        "packages is not reported. `flask dependency-check` on the server "
        "runs the same lookup at once and prints the error. A network "
        "failure usually passes by itself; a lock file that cannot be "
        "read points at the deploy.",
        "This email is sent once a week while the check cannot run."]
    return subject, "The dependency check is not running", paragraphs


def _send(config, subject, heading, paragraphs, send_email):
    """Send one email to the alert address. False when it failed: the
    mail helper has then logged the error at ERROR with its traceback (a
    Sentry event, with no package name), and the caller leaves the state
    as it was, so the next daily run sends it again."""
    if send_email is None:
        from backend.utils.email import send_dependency_advisory_email
        send_email = send_dependency_advisory_email
    try:
        send_email(to_email=config.get("SPEND_ALERT_EMAIL"),
                   subject=subject, heading=heading, paragraphs=paragraphs,
                   environment=environment_label(config))
    except Exception as exc:
        logger.warning("Dependency check: the email could not be sent "
                       "(%s); the next daily run sends it again",
                       type(exc).__name__)
        return False
    return True


def _send_report(config, kind, parts, current, state, http, send_email,
                 requirements_path):
    """Read the details of the reported findings (never the build
    tooling's), write the email about them and send it. False when it
    could not be sent."""
    findings = {
        PYTHON: build_findings(parts[PYTHON].hits, http,
                               requirements_path=requirements_path)
        if parts[PYTHON].ok else None,
        WEB: build_findings(parts[WEB].hits, http, ecosystem=NPM_ECOSYSTEM,
                            web_lock=parts[WEB].web_lock)
        if parts[WEB].ok else None,
    }
    previous = {name: stored_keys(state, name) for name in PARTS}
    last_success = {name: state[state_field(name, "last_success_at")]
                    for name in PARTS} if state else {}
    subject, heading, paragraphs = compose_email(
        parts, findings, current, previous, reminder=kind == "reminder",
        last_email_at=state["emailed_at"] if state else None,
        last_success=last_success)
    return _send(config, subject, heading, paragraphs, send_email)


def lookup_now(lock_path=None, http=None, requirements_path=None):
    """For ``flask dependency-check``: the lookup of the Python packages
    with details, sending nothing and changing no state. Returns
    (entries, skipped, findings); raises OSError or LookupFailed."""
    entries, skipped = read_lock(lock_path)
    hits = query_osv(entries, http)
    return entries, skipped, build_findings(
        hits, http, requirements_path=requirements_path)


def lookup_web_now(package_path=None, lock_path=None, http=None):
    """For ``flask dependency-check``: the lookup of the web app's
    packages, with details for the packages that ship only, sending
    nothing and changing no state. Returns (web_lock, findings,
    build_hits); raises npm_lock.UnreadableLock or LookupFailed."""
    web_lock = npm_lock.read(package_path, lock_path)
    hits = query_osv(web_lock.shipped + web_lock.build, http, NPM_ECOSYSTEM)
    shipped, build = split_web_hits(web_lock, hits)
    return web_lock, build_findings(shipped, http, ecosystem=NPM_ECOSYSTEM,
                                    web_lock=web_lock), build
