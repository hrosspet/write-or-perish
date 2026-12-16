"""The web app's locked packages (frontend/package-lock.json), split into
the packages that ship to browsers and the build tooling, for the daily
dependency check (backend/utils/dependency_check.py).

- Ships to browsers: every package reachable from the app's own
  dependencies (``dependencies`` and ``optionalDependencies`` of
  frontend/package.json) through the lock's dependency graph, except the
  build tool (BUILD_TOOL_ROOTS), the test libraries (TEST_TOOL_ROOTS) and
  what is reachable only through them. A
  dependency is resolved the way Node resolves it: from the folder of the
  package that needs it, through each enclosing ``node_modules`` folder up
  to the top one. A package reachable both from an app dependency and from
  the build tool or a test library ships. So does every installed copy of
  a package the
  build tool writes into every bundle (ALWAYS_SHIPPED), wherever it is.
- Build tooling: every other package of the lock (the build tool's tree,
  the test libraries' trees, devDependencies, entries marked ``dev``).
- Left out: entries that are not registry packages: the root (the app
  itself), links (a folder of this repository), entries without a version
  (bundled inside another package) and entries resolved from git or a
  local file.

Only the lockfile formats with a ``packages`` map are read
(lockfileVersion 2 and 3, npm 7 and later).
"""
import json
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
WEB_PACKAGE = REPO_DIR / "frontend" / "package.json"
WEB_LOCK = REPO_DIR / "frontend" / "package-lock.json"

# HEURISTIC: the build tool is recognised by its name. Create React App's
# react-scripts brings in the compiler, bundler, test runner and dev
# server; none of its own code ships to browsers. A package it shares
# with an app dependency still counts as shipping.
BUILD_TOOL_ROOTS = ("react-scripts",)
# HEURISTIC: the test libraries, by name. Create React App lists them in
# ``dependencies``, but only the tests import them; none of their code
# ships to browsers (the first-visit stories, 2026-12-14). Counted as the
# build tool is, without editing frontend/package.json. A package one of
# them shares with an app dependency still counts as shipping.
TEST_TOOL_ROOTS = ("@testing-library/dom", "@testing-library/jest-dom",
                   "@testing-library/react", "@testing-library/user-event")
# What never starts what ships, and is never entered on the way.
NOT_SHIPPED_ROOTS = BUILD_TOOL_ROOTS + TEST_TOOL_ROOTS
# HEURISTIC: packages always counted as shipping, by name, although only
# the build tool brings them in: it writes their code into every bundle
# (the bundler's module loader and runtime, the compiler's helpers and
# the generator runtime). Only these packages ship, not their own
# dependencies. The cost: an advisory that matters only while building
# one of them emails too.
ALWAYS_SHIPPED = ("webpack", "@babel/runtime", "regenerator-runtime")
# The app's own dependencies, the starting points of what ships.
APP_DEPENDENCY_FIELDS = ("dependencies", "optionalDependencies")
# The edges followed from a package. Peer dependencies are installed by
# npm 7 and later and used by the package that names them; an optional
# peer that is not installed resolves to nothing and is left out.
FOLLOWED_FIELDS = ("dependencies", "optionalDependencies",
                   "peerDependencies")

_PREFIX = "node_modules/"
_NESTED = "/node_modules/"


class UnreadableLock(ValueError):
    """The lock is not one this module reads. The message holds no
    package name."""


@dataclass
class WebLock:
    # [(name, version), ...], sorted; a version installed in several
    # folders counts once.
    shipped: list = field(default_factory=list)
    build: list = field(default_factory=list)
    # The names of the app's own dependencies (frontend/package.json).
    direct: frozenset = frozenset()
    # {(name, version): the app dependency it ships with}
    via: dict = field(default_factory=dict)


def _segments(path):
    """The package folders of a lock path, outermost first:
    "node_modules/a/node_modules/@s/b" -> ["a", "@s/b"]; [] for the root;
    None for a folder outside node_modules (a workspace)."""
    if path == "":
        return []
    if not path.startswith(_PREFIX):
        return None
    return path[len(_PREFIX):].split(_NESTED)


def _resolve(packages, segments, name):
    """The lock path Node loads *name* from when the package in
    *segments* requires it, or None (not installed)."""
    for depth in range(len(segments), -1, -1):
        candidate = _PREFIX + _NESTED.join(segments[:depth] + [name])
        if candidate in packages:
            return candidate
    return None


def _registry_name(path, entry):
    """The name the registry knows the package by: the lock's "name" for
    an alias (``"x-cjs": "npm:x@^4"``), else its folder."""
    name = entry.get("name")
    if isinstance(name, str) and name:
        return name
    return _segments(path)[-1]


def _checked(path, entry):
    """Whether the entry at *path* is a registry package with a version."""
    if not isinstance(entry, dict) or not path or entry.get("link"):
        return False
    if _segments(path) is None:
        return False
    version = entry.get("version")
    if not isinstance(version, str) or not version:
        return False
    resolved = entry.get("resolved")
    return not (isinstance(resolved, str) and resolved
                and not resolved.startswith(("https://", "http://")))


def _dependency_names(entry, fields):
    names = []
    for key in fields:
        value = entry.get(key) if isinstance(entry, dict) else None
        if isinstance(value, dict):
            names += [n for n in value if isinstance(n, str)]
    return names


def _shipped_paths(packages, app):
    """{lock path: the app dependency it is reached from} of every
    package reachable from the app dependencies *app*, breadth first, the
    build tool and the test libraries never entered."""
    shipped = {}
    queue = deque((_resolve(packages, [], name), name) for name in app)
    while queue:
        path, via = queue.popleft()
        if path is None or path in shipped:
            continue
        entry = packages[path]
        if not isinstance(entry, dict) or entry.get("link") \
                or _registry_name(path, entry) in NOT_SHIPPED_ROOTS:
            continue
        shipped[path] = via
        segments = _segments(path)
        for name in _dependency_names(entry, FOLLOWED_FIELDS):
            queue.append((_resolve(packages, segments, name), via))
    return shipped


def parse(package, lock):
    """WebLock of a parsed frontend/package.json (*package*) and
    frontend/package-lock.json (*lock*). Raises UnreadableLock."""
    if not isinstance(package, dict):
        raise UnreadableLock("frontend/package.json is not a JSON object")
    packages = lock.get("packages") if isinstance(lock, dict) else None
    if not isinstance(packages, dict):
        raise UnreadableLock("frontend/package-lock.json has no packages "
                             "map (lockfileVersion 2 or 3 is needed)")
    app = [n for n in _dependency_names(package, APP_DEPENDENCY_FIELDS)
           if n not in NOT_SHIPPED_ROOTS]
    shipped_paths = _shipped_paths(packages, app)

    shipped, everything, via = set(), set(), {}
    for path in sorted(packages):
        entry = packages[path]
        if not _checked(path, entry):
            continue
        pair = (_registry_name(path, entry), entry["version"])
        everything.add(pair)
        if path in shipped_paths:
            shipped.add(pair)
            via.setdefault(pair, shipped_paths[path])
        elif pair[0] in ALWAYS_SHIPPED:
            shipped.add(pair)
    return WebLock(shipped=sorted(shipped),
                   build=sorted(everything - shipped),
                   direct=frozenset(app), via=via)


def _load(path, label):
    try:
        text = Path(path).read_text()
    except OSError as exc:
        raise UnreadableLock(
            f"{label} could not be read ({type(exc).__name__})")
    try:
        return json.loads(text)
    except ValueError:
        raise UnreadableLock(f"{label} is not valid JSON")


def read(package_path=None, lock_path=None):
    """parse() of the files at *package_path* and *lock_path* (default:
    the deployed checkout's). Raises UnreadableLock when a file is
    missing, cannot be read or is not what it should be."""
    package = _load(package_path or WEB_PACKAGE, "frontend/package.json")
    lock = _load(lock_path or WEB_LOCK, "frontend/package-lock.json")
    return parse(package, lock)
