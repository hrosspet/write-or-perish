"""A test file leaves sys.modules and the backend modules as it found
them; conftest fails the file that does not, after the teardown of its
last test, and the test module whose import does not.

Test files put stand-ins in sys.modules and import modules afresh. One
that leaves a stand-in behind changes what every later file in the same
process imports, and which files come later depends on how the CI shards
group the files (backend/scripts/ci_test_shard.py): a new test file
could make an unrelated one fail. Refused here:

- a loaded module in sys.modules removed, or replaced by a stand-in
  (``flask_login`` replaced by a MagicMock at import made every route
  module imported after it bind a mock ``login_required``), or, under
  ``backend.``, by another copy;
- a ``backend.*`` entry added that is not an imported module (a Mock,
  or a module object made by hand);
- a backend package's attribute set to a Mock (conftest's
  align_package_attributes, which runs before this check, puts a
  package attribute that names another copy of a module back to the
  module in sys.modules, so that is allowed);
- a production module (``backend.*`` outside the tests) holding a
  function or class defined in a test file: a module imported for the
  first time while a test had patched what it imports keeps the patch
  (test_letter_drafts' batch stubs in backend.tasks.profile_batch).

The way to leave nothing: ``monkeypatch.setitem(sys.modules, ...)`` in a
fixture, or backend/tests/module_stubs.py, which restores the package
attribute too. A third-party module that is not loaded yet may still get
a stand-in (``sys.modules.setdefault("celery", ...)``): only a module
that was loaded is protected.
"""
import sys
import types
from unittest.mock import NonCallableMock

_MISSING = object()
_SHOWN = 12


def _backend(name):
    return name == "backend" or name.startswith("backend.")


def _own_dict(module):
    # object.__getattribute__: a lazily loaded module is not loaded here.
    try:
        return object.__getattribute__(module, "__dict__")
    except AttributeError:  # a module type without one (cffi's Lib)
        return None


def loaded_module(value):
    """A module the import system loaded (a module made by hand has no
    spec)."""
    if not isinstance(value, types.ModuleType):
        return False
    own = _own_dict(value)
    return own is None or own.get("__spec__") is not None


def _describe(value):
    if isinstance(value, types.ModuleType):
        return "module object %r" % ((_own_dict(value) or {}).get("__name__"),)
    return type(value).__name__


class Snapshot:
    """sys.modules, and the Mocks every backend package holds."""

    def __init__(self):
        self.modules = dict(sys.modules)
        self.package_mocks = {}
        for name, module in self.modules.items():
            if _backend(name) and loaded_module(module) and \
                    "__path__" in (_own_dict(module) or {}):
                self.package_mocks[name] = {
                    k: v for k, v in _own_dict(module).items()
                    if isinstance(v, NonCallableMock)}


def problems_since(before):
    """What changed since *before* that a test file must not leave.
    Call after align_package_attributes."""
    out = []
    now = sys.modules
    for name, old in before.modules.items():
        new = now.get(name, _MISSING)
        if new is old or not loaded_module(old):
            continue
        if new is _MISSING:
            out.append("sys.modules[%r] removed" % name)
        elif _backend(name) or not loaded_module(new):
            # Outside backend, a module loaded afresh under a name of the
            # tests' own (a script run from its file) may replace another.
            out.append("sys.modules[%r] replaced by a %s"
                       % (name, _describe(new)))
    added = [name for name in list(now) if name not in before.modules]
    for name in added:
        new = now.get(name)
        if _backend(name) and new is not None and not loaded_module(new):
            out.append("sys.modules[%r] is a %s" % (name, _describe(new)))
    # The packages: those there before, and any a test loaded since.
    for name in list(before.package_mocks) + [n for n in added
                                              if _backend(n)]:
        module = now.get(name)
        own = _own_dict(module) if loaded_module(module) else None
        if not own or "__path__" not in own:
            continue
        held = before.package_mocks.get(name, {})
        for attr, value in list(own.items()):
            if isinstance(value, NonCallableMock) and \
                    held.get(attr) is not value:
                out.append("%s.%s set to a %s"
                           % (name, attr, type(value).__name__))
    return out


def leaked_test_objects():
    """{(module, attribute): defined in} for every function or class a
    test file defined that a production module holds."""
    found = {}
    for name, module in list(sys.modules.items()):
        if not _backend(name) or name.startswith("backend.tests") or \
                not loaded_module(module):
            continue
        for attr, value in list((_own_dict(module) or {}).items()):
            if isinstance(value, (types.FunctionType, type)):
                defined_in = getattr(value, "__module__", None) or ""
                if defined_in.startswith("backend.tests"):
                    found[(name, attr)] = "%s.%s" % (
                        defined_in, getattr(value, "__qualname__", "?"))
    return found


def leak_lines(leaked):
    return ["%s.%s holds %s (set without monkeypatch, or bound by a module "
            "first imported while a test had patched what it imports: "
            "import that module before patching)" % (module, attr, defined_in)
            for (module, attr), defined_in in sorted(leaked.items())]


def report(what, problems):
    shown = problems[:_SHOWN]
    more = len(problems) - len(shown)
    return ("%s left sys.modules or a backend module changed "
            "(backend/tests/module_guard.py):\n  %s%s\n"
            "Restore what the file replaced: monkeypatch.setitem(sys.modules,"
            " ...) in a fixture, or backend/tests/module_stubs.py, which also "
            "restores the package attribute." % (
                what, "\n  ".join(shown),
                "\n  ... and %d more" % more if more > 0 else ""))
