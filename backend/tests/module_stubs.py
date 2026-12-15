"""A module in sys.modules for one test only: a stand-in, or a copy
imported afresh. When the test ends, both places an import is read from
are as they were before: the sys.modules entry and the package's
attribute of that name (``backend.tasks.x`` on ``backend.tasks``).

``import backend.tasks.x as x`` and ``from backend.tasks import x`` read
the package's attribute, ``from backend.tasks.x import y`` reads
sys.modules: a test that puts back only one of the two leaves later
tests a copy made for it. conftest's guard (_module_guard) fails a test
file that leaves either behind."""
import importlib
import sys


def _restore_package_attribute(monkeypatch, name):
    package_name, _, child = name.rpartition(".")
    if not package_name:
        return
    # The package is loaded first, so its attribute is recorded now; an
    # attribute that was not there is deleted again (raising=False).
    package = importlib.import_module(package_name)
    monkeypatch.setattr(package, child, getattr(package, child, None),
                        raising=False)


def stub_module(monkeypatch, name, stand_in):
    """Put *stand_in* in sys.modules as *name* until the test ends."""
    _restore_package_attribute(monkeypatch, name)
    monkeypatch.setitem(sys.modules, name, stand_in)
    return stand_in


def forget_module(monkeypatch, name):
    """Take *name* out of sys.modules until the test ends, so the next
    import loads it afresh (against whatever the test put in sys.modules);
    when the test ends, that copy leaves sys.modules and the package
    attribute and what was there comes back."""
    _restore_package_attribute(monkeypatch, name)
    # Recorded, then removed: an entry that was not there is removed again.
    monkeypatch.setitem(sys.modules, name, sys.modules.get(name))
    del sys.modules[name]


def import_fresh(monkeypatch, name):
    """forget_module, then import *name*: the fresh copy, for this test."""
    forget_module(monkeypatch, name)
    return importlib.import_module(name)
