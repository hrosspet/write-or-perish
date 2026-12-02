"""The server's locked Python packages, looked up in the OSV advisory
database once a day; the admin gets an email when the findings change.

The check reports privately (Peter, 2026-12-02): a failing check in the
public repository would tell anyone which package has a published problem
until the fix is deployed. So it runs on the server, and its results go
only to SPEND_ALERT_EMAIL (the ops recipient of the spend, disk and
provider alerts) and to the terminal of whoever runs
``flask dependency-check``.

- What is checked: every ``name==version`` entry of
  backend/requirements.lock.txt in the deployed checkout, except entries
  whose marker excludes Linux (a Windows-only package). Hashes, comments
  and the lines under an entry are ignored.
- How: one POST to OSV's querybatch endpoint (ecosystem PyPI) with every
  name and version; the details of an advisory (fixed releases, summary)
  are read only when an email is about to go out. Only public package
  names and versions leave the server; no user's content is involved.
- When: the daily beat task (backend/tasks/dependency_check.py). It sends
  an email when the set of findings differs from the last one emailed (a
  new finding, or one gone), and a reminder once a week while findings
  remain. The last emailed set and the time of the last email are kept in
  Redis (``loore:dependency-check:state``); without Redis (tests, a local
  run) in this process only.
- Where: only where the alert address is set and the deployment is
  production (FRONTEND_URL, read as the provider alerts name the
  deployment: provider_alerts.environment_label). Local development, the
  tests and staging make no outside request. DEPENDENCY_CHECK_ENABLED=false
  turns it off on production too.
- A failed run (the lookup failed: network, timeout, an error answer;
  or the lock could not be read) is logged as a warning, which Sentry
  keeps as a breadcrumb, not an event, and the next daily run tries
  again. When the last successful lookup is more than STALE_AFTER_SECONDS
  old (counted from the first run while none has succeeded), the admin
  gets an email saying since when the check has not run and why, once a
  week while it stays so.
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
# OSV's limit on the queries in one querybatch request.
OSV_BATCH_SIZE = 1000
# A package version with more advisories than one answer holds comes with
# a page token; at most this many further pages are read for it.
MAX_EXTRA_PAGES = 10
# HEURISTIC: seconds to connect and to wait for each read of an answer.
# One querybatch request for about a hundred packages answers in well
# under a second.
TIMEOUT = (10, 30)

# HEURISTIC: while findings remain unchanged, a reminder once a week; the
# same while the check cannot run.
REMINDER_SECONDS = 7 * 24 * 3600
# HEURISTIC: when the last successful lookup is older than this, the admin
# is told that the check is not running (a day or two of a network problem
# passes by itself; a week without a check is too long not to know).
STALE_AFTER_SECONDS = 3 * 24 * 3600

STATE_KEY = "loore:dependency-check:state"
REFRESH_COMMAND = "scripts/refresh_dependency_lock.sh --now {name}"
RUNBOOK = ('docs/RUNBOOKS.md, "A dependency advisory email arrived: what '
           'to do"')

# The marker variables of the server's operating system; the others (the
# Python version, the machine) are the running interpreter's.
LINUX_MARKER_ENVIRONMENT = {"sys_platform": "linux",
                            "platform_system": "Linux",
                            "os_name": "posix"}

_ENTRY_RE = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*"
    r"(?P<version>[^\s;\\]+)\s*(?:;(?P<marker>[^\\]*))?\\?\s*$")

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


def query_osv(entries, http=None):
    """{(name, version): [advisory id, ...]} for the entries OSV has
    advisories for. Raises LookupFailed."""
    http = _http_client(http)
    hits = {}
    for start in range(0, len(entries), OSV_BATCH_SIZE):
        chunk = entries[start:start + OSV_BATCH_SIZE]
        queries = [{"package": {"name": name, "ecosystem": ECOSYSTEM},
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

    def keys(self):
        return {finding_key(self.name, self.version, i) for i in self.ids}

    @property
    def details_read(self):
        return bool(self.advisories) and all(a.read for a in self.advisories)

    @property
    def fixed_by(self):
        """The first release that fixes every advisory read, or ""."""
        versions = [a.fixed for a in self.advisories if a.fixed]
        return _newest(versions) if versions else ""


def finding_key(name, version, advisory_id):
    return f"{name}=={version} {advisory_id}"


def finding_keys(hits):
    return {finding_key(name, version, i)
            for (name, version), ids in hits.items() for i in ids}


def _sorted_versions(values):
    try:
        from packaging.version import Version
        return sorted(values, key=Version)
    except Exception:
        return sorted(values)


def _newest(values):
    return _sorted_versions(values)[-1]


def _fixed_values(record, name):
    """Every release OSV's *record* names as fixed for *name* on PyPI.
    GIT ranges are left out: they name commits, not releases."""
    fixed = set()
    for affected in record.get("affected") or []:
        if not isinstance(affected, dict):
            continue
        package = affected.get("package") or {}
        if package.get("ecosystem") != ECOSYSTEM or normalize(
                package.get("name") or "") != name:
            continue
        for rng in affected.get("ranges") or []:
            if not isinstance(rng, dict) or rng.get("type") == "GIT":
                continue
            for event in rng.get("events") or []:
                value = event.get("fixed") if isinstance(event, dict) else None
                if value:
                    fixed.add(str(value))
    return fixed


def _first_fix(record, name, version):
    """The first release after the installed *version* that OSV's
    *record* says fixes it for *name*, or "" (none listed, or releases
    that cannot be compared)."""
    from packaging.version import InvalidVersion, Version
    try:
        installed = Version(version)
    except InvalidVersion:
        return ""
    later = []
    for value in _fixed_values(record, name):
        try:
            release = Version(value)
        except InvalidVersion:
            continue
        if release > installed:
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


def build_findings(hits, http=None, details=True, requirements_path=None):
    """Findings, sorted by name, from query_osv's *hits*; with *details*
    each advisory's record is read for its summary and fixed release. A
    record that cannot be read leaves its advisory without them, and the
    rest are not read (they would most likely fail too)."""
    findings = [Finding(name, version, list(ids),
                        [Advisory(i) for i in ids])
                for (name, version), ids in sorted(hits.items())]
    if not details or not findings:
        return findings
    http = _http_client(http)
    ranges = _requirement_ranges(requirements_path)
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
            advisory.fixed = _first_fix(record, finding.name, finding.version)
            aliases = record.get("aliases")
            advisory.aliases = tuple(
                a for a in aliases if isinstance(a, str)
            ) if isinstance(aliases, list) else ()
            advisory.withdrawn = bool(record.get("withdrawn"))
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


def _advisory_line(group, version):
    text = " / ".join(a.id for a in group)
    summary = next((a.summary for a in group if a.summary), "")
    if summary:
        text += f": {summary}"
    if any(a.withdrawn for a in group):
        text += " (withdrawn by its publisher)"
    fixed = [a.fixed for a in group if a.fixed]
    if fixed:
        text += f". Fixed in {_newest(fixed)}."
    elif all(a.read for a in group):
        text += f". OSV lists no release after {version} that fixes it."
    else:
        text += ". (Its details could not be read: see the link.)"
    return f"- {text} {OSV_PAGE_URL}{group[0].id}"


def describe_finding(finding, new=False):
    """The lines about one finding, for the email and the terminal: one
    line per problem, then the command that updates the package."""
    lines = [f"{finding.name} {finding.version}"
             + (" (new since the last email)" if new else "")]
    groups = _alias_groups(finding.advisories)
    lines += [_advisory_line(group, finding.version) for group in groups]
    if len(groups) > 1 and all(a.fixed for a in finding.advisories):
        lines.append(f"The first release that fixes all of them: "
                     f"{finding.fixed_by}")
    lines.append("Update it at once: "
                 + REFRESH_COMMAND.format(name=finding.name))
    if finding.pinned_note:
        lines.append(finding.pinned_note)
    return lines


def _gone_lines(gone_keys):
    return [f"- {key}" for key in sorted(gone_keys)]


def compose_email(findings, checked, previous_keys, reminder=False,
                  last_email_at=None):
    """(subject, heading, paragraphs) of the email; each paragraph is
    plain text whose lines are separated by newlines."""
    current = set().union(*(f.keys() for f in findings)) if findings \
        else set()
    gone = set(previous_keys or ()) - current
    paragraphs = []
    if findings:
        count = len(findings)
        subject = (f"{'Reminder: ' if reminder else ''}{count} of the "
                   f"server's Python packages "
                   f"{'has' if count == 1 else 'have'} published advisories")
        heading = "Python packages with published advisories"
        intro = (f"The daily check of the server's locked Python packages "
                 f"(backend/requirements.lock.txt, {checked} checked) "
                 f"against the OSV advisory database found published "
                 f"advisories for {count} of them.")
        if reminder and last_email_at:
            when = time.strftime("%Y-%m-%d", time.gmtime(last_email_at))
            intro += (f" This is the weekly reminder: nothing has changed "
                      f"since the email of {when}.")
        paragraphs.append(intro)
        for finding in findings:
            new = not reminder and bool(finding.keys() - set(
                previous_keys or ()))
            paragraphs.append("\n".join(describe_finding(finding, new)))
        if gone:
            paragraphs.append("No longer found since the last email:\n"
                              + "\n".join(_gone_lines(gone)))
        paragraphs.append(
            f"What to do ({RUNBOOK}): in a checkout of main, run the "
            f"command above for each package, commit the changed lock "
            f"files on a new branch, open a pull request, merge it, and "
            f"the deploy installs the new release. Nothing has been "
            f"changed on the server.")
    else:
        subject = "The server's Python packages have no published advisories now"
        heading = "No published advisories now"
        paragraphs.append(
            f"The daily check of the server's locked Python packages "
            f"(backend/requirements.lock.txt, {checked} checked) found no "
            f"published advisories in the OSV database. The findings of "
            f"the last email are gone:\n" + "\n".join(_gone_lines(gone)))
    paragraphs.append(
        "This email is sent when the findings change, and once a week "
        "while any remain. The results are not published anywhere else.")
    return subject, heading, paragraphs


# --- the state ----------------------------------------------------------------
# One JSON value: the findings of the last email and its time, the time of
# the first run, of the last successful lookup, and of the last email saying
# the check cannot run.

STATE_FIELDS = ("emailed_at", "first_run_at", "last_success_at",
                "failure_emailed_at")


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
    state = {field: 0 for field in STATE_FIELDS}
    state.update(findings=[], first_run_at=first_run_at)
    return state


def load_state(config):
    """The stored state, every field present (a missing time is 0), or
    None when nothing was stored."""
    raw = _read_state(config)
    if raw is None:
        return None
    try:
        if isinstance(raw, bytes):
            raw = raw.decode()
        stored = json.loads(raw)
        state = {"findings": list(stored.get("findings") or [])}
        for name in STATE_FIELDS:
            state[name] = float(stored.get(name) or 0)
        return state
    except (ValueError, TypeError, AttributeError):
        return None


def save_state(config, state):
    raw = json.dumps({"findings": sorted(state.get("findings") or []),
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


# --- the daily run -----------------------------------------------------------

def enabled(config):
    return bool(config.get("DEPENDENCY_CHECK_ENABLED", True))


def runs_here(config):
    """Whether the daily check works here: the alert address is set and
    this is the production deployment."""
    return bool((config.get("SPEND_ALERT_EMAIL") or "").strip()) \
        and environment_label(config) == "prod"


def email_due(keys, state, now):
    """Which email the findings *keys* call for, given the *state* of the
    last one: "findings" (new or changed), "cleared" (all gone),
    "reminder" (unchanged for REMINDER_SECONDS) or None."""
    previous = set(state["findings"]) if state else set()
    if keys != previous:
        return "findings" if keys else "cleared"
    if keys and now - state["emailed_at"] >= REMINDER_SECONDS:
        return "reminder"
    return None


def working_since(state):
    """The time the check last worked: its last successful lookup, else
    its first run (the clock starts there), else 0."""
    return state["last_success_at"] or state["first_run_at"]


def not_running_email_due(state, now):
    """Whether the check has not worked for more than STALE_AFTER_SECONDS
    and no email has said so in the last REMINDER_SECONDS."""
    since = working_since(state)
    if not since or now - since <= STALE_AFTER_SECONDS:
        return False
    sent = state["failure_emailed_at"]
    return not sent or now - sent >= REMINDER_SECONDS


def check_and_report(config, now=None, http=None, send_email=None,
                     lock_path=None, requirements_path=None):
    """The daily run: look the locked packages up and email the admin when
    the findings changed or a reminder is due, or when the check has not
    been able to run for more than STALE_AFTER_SECONDS. Returns a summary
    with counts only (no package names: it goes to the worker's log).
    *http* (an object with requests' post and get) and *send_email* are
    injectable for tests."""
    if not enabled(config):
        return {"status": "off"}
    if not runs_here(config):
        return {"status": "not_configured"}
    now = time.time() if now is None else now
    state = load_state(config)
    try:
        entries, skipped = read_lock(lock_path)
    except OSError as exc:
        what = f"the lock file could not be read ({type(exc).__name__})"
        logger.warning("Dependency check: %s", what)
        return _failed_run(config, state, now, what, send_email,
                           {"status": "lock_unreadable", "emailed": None})
    summary = {"status": "ok", "checked": len(entries),
               "skipped": len(skipped), "findings": 0, "emailed": None}
    try:
        hits = query_osv(entries, http)
    except LookupFailed as exc:
        what = f"the OSV lookup failed ({exc})"
        logger.warning("Dependency check: %s; the next daily run tries "
                       "again", what)
        summary["status"] = "lookup_failed"
        return _failed_run(config, state, now, what, send_email, summary)
    keys = finding_keys(hits)
    summary["findings"] = len(hits)

    updated = dict(state) if state else new_state(now)
    updated.update(last_success_at=now, failure_emailed_at=0)
    kind = email_due(keys, state, now)
    if kind is not None:
        if _send_report(config, kind, hits, state, len(entries), http,
                        send_email, requirements_path):
            updated.update(findings=sorted(keys), emailed_at=now)
            summary["emailed"] = kind
        else:
            summary["status"] = "email_failed"
    save_state(config, updated)
    return summary


def _failed_run(config, state, now, what, send_email, summary):
    """A run whose lookup did not complete (*what* says why, without a
    package name). The first run ever starts the clock; once the check has
    not worked for more than STALE_AFTER_SECONDS, the admin gets an email,
    once a week while it stays so. The state records that email only after
    it was sent."""
    if state is None or not working_since(state):
        # The first run (or a state stored before these times were kept):
        # the clock starts now.
        state = dict(state) if state else new_state(now)
        state["first_run_at"] = now
        save_state(config, state)
        return summary
    if not not_running_email_due(state, now):
        return summary
    subject, heading, paragraphs = compose_not_running_email(state, what, now)
    if _send(config, subject, heading, paragraphs, send_email):
        save_state(config, dict(state, failure_emailed_at=now))
        summary["emailed"] = "not_running"
    return summary


def compose_not_running_email(state, what, now):
    """(subject, heading, paragraphs) of the email saying the check has
    not been able to run. No package is named."""
    since = working_since(state)
    day = time.strftime("%Y-%m-%d", time.gmtime(since))
    days = int((now - since) // (24 * 3600))
    if state["last_success_at"]:
        when = f"since {day} ({days} days)"
    else:
        when = f"since it first ran, on {day} ({days} days)"
    return (
        f"The dependency check has not been able to run since {day}",
        "The dependency check is not running",
        [f"The daily check of the server's locked Python packages against "
         f"the OSV advisory database has not completed a lookup {when}. "
         f"The last attempt failed: {what}.",
         "Until it runs again, a newly published advisory for one of these "
         "packages is not reported. `flask dependency-check` on the server "
         "runs the same lookup at once and prints the error. A network "
         "failure usually passes by itself; a lock file that cannot be "
         "read points at the deploy.",
         "This email is sent once a week while the check cannot run."])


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


def _send_report(config, kind, hits, state, checked, http, send_email,
                 requirements_path):
    """Read the advisories' details, write the email about the findings
    and send it. False when it could not be sent."""
    previous = set(state["findings"]) if state else set()
    findings = build_findings(hits, http,
                              requirements_path=requirements_path)
    subject, heading, paragraphs = compose_email(
        findings, checked, previous, reminder=kind == "reminder",
        last_email_at=state["emailed_at"] if state else None)
    return _send(config, subject, heading, paragraphs, send_email)


def lookup_now(lock_path=None, http=None, requirements_path=None):
    """For ``flask dependency-check``: the lookup with details, sending
    nothing and changing no state. Returns (entries, skipped, findings);
    raises OSError or LookupFailed."""
    entries, skipped = read_lock(lock_path)
    hits = query_osv(entries, http)
    return entries, skipped, build_findings(
        hits, http, requirements_path=requirements_path)
