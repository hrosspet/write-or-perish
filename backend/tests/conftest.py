"""Pytest configuration for backend tests.

These are isolated unit tests that don't require a full Flask app or database.
They test the privacy utility functions in isolation.
"""
import gc
import os
import sys
import types
from unittest.mock import MagicMock

import pytest

# The stand-in for celery that most test files put in sys.modules when
# imported (``sys.modules.setdefault("celery", MagicMock())``), put in
# place before any of them. Whether celery was the stand-in or the real
# package used to depend on which file was collected first: in an order
# that started with a file importing the real one, every task's .delay()
# went to a Redis that is not there and waited about 19 s for it. A test
# that needs the real package swaps it in itself (test_heavy_slot,
# test_chat_imports_task).
for _name in ("celery", "celery.utils", "celery.utils.log", "celery.result"):
    sys.modules.setdefault(_name, MagicMock())

from backend.config import Config  # noqa: E402
from backend.tests import module_guard, network_guard  # noqa: E402

# Each test file handles its own mocking and imports
# to avoid triggering the full backend initialization

# No test connects outside this machine (#633, #656): installed before any
# test module is imported, so it covers collection too.
network_guard.install()

# The data-key cache's sweeping thread never runs in the test process: a
# real thread waking while a test holds a replaced clock would sweep with
# that clock. The tests of the thread itself switch it on with their own
# stand-ins for the thread and its waits.
from backend.utils import encryption as _encryption  # noqa: E402
_encryption._DEK_SWEEPER_ON = False

# The Community Archive's API key (#688) is one too: with a key from a
# developer's .env, the archive code takes the API v1 path in tests that
# expect the keyless one. So is the pre-fill bundle bucket's key: no test
# reads the bucket with a developer's key.
_PROVIDER_KEY_PREFIXES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
                          "OPENAI_API_KEY", "COMMUNITY_ARCHIVE_API_KEY",
                          "PREFILL_BUNDLE_KEY_B64")
# Variables that send a request somewhere else than the host it names:
# the SDKs' base URLs and the proxies the HTTP clients read.
_REROUTING_VARIABLES = ("ANTHROPIC_BASE_URL", "OPENAI_BASE_URL") + tuple(
    name for proxy in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")
    for name in (proxy, proxy.lower()))


def neutralize_provider_environment():
    """No test holds a real provider key or reaches a host by a detour
    (#633).

    By the time this file runs, importing backend has loaded the
    developer's .env into the environment and into Config. A key that is
    set becomes empty, not unset, so that a later load_dotenv (a
    subprocess a test starts imports backend again) cannot fill it back
    in from .env; Config gets None, as in CI, where no key is set.

    The base URLs and proxies go, and NO_PROXY=* turns off a proxy the
    operating system's settings name: a request then goes to the host it
    names, which the guard sees and refuses, where a proxy on this
    machine would have carried it out unseen."""
    for name in list(os.environ):
        if name.startswith(_PROVIDER_KEY_PREFIXES):
            os.environ[name] = ""
    for name in list(vars(Config)):
        if name.startswith(_PROVIDER_KEY_PREFIXES):
            setattr(Config, name, None)
    for name in _REROUTING_VARIABLES:
        os.environ.pop(name, None)
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "*"


neutralize_provider_environment()


def keys_for_the_app_to_start():
    """create_app() starts only with a SECRET_KEY and, unless encryption
    is turned off, a key name (validate_keys), and the tests run with FLASK_ENV
    unset, which counts as production. A checkout without a .env (CI)
    gets a key for the tests.

    The tests run without encryption whatever the shell or a .env says:
    ENCRYPTION_DISABLED=true, and the key name empty (not unset, so a
    subprocess's load_dotenv cannot fill it back in), so no test reaches
    the key service by accident. A test of the encrypted paths sets both
    lines itself with monkeypatch."""
    from backend.config import PLACEHOLDER_SECRET_KEY
    if not os.environ.get("SECRET_KEY"):
        os.environ["SECRET_KEY"] = "test-secret"
    if Config.SECRET_KEY in (None, "", PLACEHOLDER_SECRET_KEY):
        Config.SECRET_KEY = os.environ["SECRET_KEY"]
    os.environ["ENCRYPTION_DISABLED"] = "true"
    os.environ["GCP_KMS_KEY_NAME"] = ""


keys_for_the_app_to_start()


def align_package_attributes():
    """Point every backend package's attribute for a submodule at the
    module in sys.modules.

    Many test files import a module afresh (delete it from sys.modules,
    import it again) and restore sys.modules afterwards. The import also
    set the package's attribute to the fresh copy, which nothing restored.
    ``import backend.x as x`` and ``patch("backend.x.name")`` resolve
    through that attribute, so a later test patched the stale copy while
    the code under test, which imported from sys.modules, kept the real
    function: test_window_scope's token-count stub missed and the real
    count went to the provider (#633), and test_privacy_utils failed
    after such a file. Only a module is replaced by a module: an attribute
    or a sys.modules entry that a test set to a stand-in is left alone.

    The same holds for the two other ways the two places part: an
    attribute that is missing while sys.modules has the module is set,
    and one that names a copy of a module that is not in sys.modules (a
    file imported it afresh and removed it again) is removed, so the next
    import loads the module as a new process would."""
    modules = sys.modules
    packages = []
    for name, module in list(modules.items()):
        if not name.startswith("backend") or not isinstance(
                module, types.ModuleType):
            continue
        own = module.__dict__
        if "__path__" in own and (name == "backend"
                                  or name.startswith("backend.")):
            packages.append((name, module, own))
        # Only a module the import system loaded (a module object made
        # by hand as a stand-in has no spec).
        if not name.startswith("backend.") or own.get("__spec__") is None:
            continue
        parent_name, _, child = name.rpartition(".")
        parent = modules.get(parent_name)
        if not isinstance(parent, types.ModuleType):
            continue
        current = parent.__dict__.get(child)
        if current is not module and (
                current is None or isinstance(current, types.ModuleType)):
            setattr(parent, child, module)
    for package_name, package, own in packages:
        for child, current in list(own.items()):
            if not isinstance(current, types.ModuleType):
                continue
            full = package_name + "." + child
            if full not in modules and current.__dict__.get(
                    "__name__") == full:
                delattr(package, child)


def keep_earlier_objects_from_the_collector():
    """Python's garbage collector walks through every object of the process
    whenever a full run is due, in the middle of whichever test is running.
    Late in a shard these are millions, most of them left by earlier test
    files, and on GitHub's machines one such walk took about a second: a
    page that reads in a fifth of a second went over its limit of one, and a
    public page of three lines was shown as plain text, its half second of
    processor time gone. What is there when a test file begins is therefore
    put aside (gc.freeze): the collector then walks through the objects of
    that file only. Collected first, so that garbage is not kept."""
    gc.collect()
    gc.freeze()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Before any fixture of the test is set up (module-scoped ones too)."""
    align_package_attributes()
    if _module_guard["file"] != item.path:
        keep_earlier_objects_from_the_collector()
        _module_guard["file"] = item.path
        _module_guard["before"] = module_guard.Snapshot()


# A test file leaves sys.modules and the backend modules as it found them
# (backend/tests/module_guard.py): checked after each test module's import
# and after the teardown of each file's last test.
_module_guard = {"file": None, "before": None, "leaked": {},
                 "collection_leaks": []}


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    if not isinstance(collector, pytest.Module):
        return (yield)
    before = module_guard.Snapshot()
    report = yield
    # The next test module imports what this one left, not a copy it made.
    align_package_attributes()
    problems = module_guard.problems_since(before)
    if problems and report.passed:
        report.outcome = "failed"
        report.longrepr = module_guard.report(
            "Importing %s (or a module it imports)" % collector.path.name,
            problems)
    return report


def import_the_task_modules():
    """backend.celery_app builds the app when it is first imported, and
    with it imports every task module and every route module. Imported
    inside a test, each of those binds what that test had patched (``from
    backend.utils.llm_batch import batch_submit`` took test_letter_drafts'
    stub into the batch poller) and keeps it for the rest of the process;
    which test that is depended on how the files are grouped. Imported
    once all test modules are, before the first test, it is the same in
    every grouping. Should the import fail, the first test that imports
    it reports why."""
    try:
        import backend.celery_app  # noqa: F401
    except Exception:  # noqa: BLE001
        pass


def pytest_collection_finish(session):
    if session.items and not session.config.option.collectonly:
        import_the_task_modules()
        align_package_attributes()
    # A production module holding a test file's function since an import.
    leaked = module_guard.leaked_test_objects()
    _module_guard["leaked"] = leaked
    _module_guard["collection_leaks"] = module_guard.leak_lines(leaked)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    result = yield
    if nextitem is not None and nextitem.path == item.path:
        return result
    before = _module_guard["before"]
    _module_guard["file"] = _module_guard["before"] = None
    if before is None:
        return result
    align_package_attributes()
    problems = module_guard.problems_since(before)
    leaked = module_guard.leaked_test_objects()
    new = {k: v for k, v in leaked.items()
           if _module_guard["leaked"].get(k) != v}
    _module_guard["leaked"] = leaked
    problems += module_guard.leak_lines(new)
    if problems:
        pytest.fail(module_guard.report(item.path.name, problems),
                    pytrace=False)
    return result


# Refusals made outside a test's call (a fixture, an import, a thread that
# outlived its test), reported when the session ends.
_refused_outside_tests = []


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item):
    """A test that tried to connect outside fails, also when the code under
    test caught the refusal (network_guard)."""
    _refused_outside_tests.extend(network_guard.take())
    try:
        result = yield
    finally:
        refused = network_guard.take()
    if refused:
        message = ("This test tried to connect outside this machine: "
                   + ", ".join(refused) + ". Stub the call "
                   "(backend/tests/network_guard.py).")
        if any(network_guard.FROM_THREAD in where for where in refused):
            message += (" A connection from another thread can come from a"
                        " thread an earlier test left running.")
        pytest.fail(message, pytrace=False)
    return result


def pytest_sessionfinish(session, exitstatus):
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    leaks = _module_guard["collection_leaks"]
    if leaks:
        if reporter is not None:
            reporter.write_line(module_guard.report(
                "Importing the test modules", leaks), red=True)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    refused = _refused_outside_tests + network_guard.take()
    if not refused:
        return
    if reporter is not None:
        reporter.write_line(
            "Outside connections refused outside a test's call (a fixture, "
            "an import or a leftover thread): " + ", ".join(refused),
            red=True)
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


# Every module-level copy of the audio storage root. The cleanup, the
# audio sweep and the reference delete route delete files under it, so no
# test may ever see a real one (a checkout's data/audio, or a developer's
# AUDIO_STORAGE_PATH pointing at the local stack's audio).
_AUDIO_ROOT_ATTRS = (
    ("backend.utils.audio_storage", "AUDIO_STORAGE_ROOT"),
    ("backend.tasks.tts", "AUDIO_STORAGE_ROOT"),
    ("backend.routes.media", "MEDIA_ROOT"),
    ("backend.routes.external", "AUDIO_STORAGE_ROOT"),
    ("backend.routes.drafts", "AUDIO_STORAGE_ROOT"),
    ("backend.routes.nodes", "AUDIO_STORAGE_ROOT"),
    ("backend.routes.profile", "AUDIO_STORAGE_ROOT"),
)


@pytest.fixture(autouse=True)
def _no_provider_cancel_from_a_content_deletion(monkeypatch):
    """"Delete all my content" sends a Celery task that asks the model
    providers to cancel the user's old batches (#590). No test may send it
    for real: a developer's shell can hold a real provider key. A test
    that wants the cancel (test_user_purge's ``stubs``) runs it inline
    against its own stub."""
    module = sys.modules.get("backend.utils.user_purge")
    if isinstance(module, types.ModuleType) and hasattr(
            module, "_dispatch_batch_cancel"):
        monkeypatch.setattr(module, "_dispatch_batch_cancel",
                            lambda *a, **k: None)


class _FourCharactersAToken:
    """Stand-in for tiktoken's o200k_base: a token per four characters."""

    def encode(self, text, disallowed_special=()):
        return [0] * (len(text or "") // 4)


@pytest.fixture(autouse=True)
def _no_tiktoken_download(monkeypatch):
    """tiktoken fetches an encoding over the network the first time a
    process uses it (CI has no cached copy), which the network guard
    refuses. A Glean's list is fitted with o200k counts made on the server
    (#717, tokens.local_token_counter); in tests they are a token per four
    characters. A test that wants other counts patches
    local_token_counter itself."""
    from backend.utils import tokens
    monkeypatch.setitem(tokens._O200K, "enc", _FourCharactersAToken())


@pytest.fixture(autouse=True)
def _no_real_stripe(monkeypatch):
    """No test reaches Stripe (#438): a developer's .env holds a sandbox
    key that load_dotenv puts into the config. Tests stub
    stripe_billing.get_gateway; anything that still builds a real client
    fails loudly here."""
    try:
        import stripe
    except ImportError:  # the package is not installed: nothing to guard
        return

    def _refuse(*_a, **_k):
        raise RuntimeError("A test tried to call Stripe; stub "
                           "backend.utils.stripe_billing.get_gateway.")
    monkeypatch.setattr(stripe, "StripeClient", _refuse)


@pytest.fixture(autouse=True)
def _scratch_audio_root(tmp_path_factory, monkeypatch):
    """Point the audio storage root at a new folder of the test's own
    (outside its tmp_path, which some tests list), for every test: the
    env var (read by modules imported later and by code that reads it per
    call) and the module-level copies already imported. A module a test
    replaced with a mock is left alone. A test that sets its own root
    afterwards (a fixture or monkeypatch of its own) wins."""
    root = tmp_path_factory.mktemp("scratch-audio").resolve()
    monkeypatch.setenv("AUDIO_STORAGE_PATH", str(root))
    for module_name, attr in _AUDIO_ROOT_ATTRS:
        module = sys.modules.get(module_name)
        if not isinstance(module, types.ModuleType):
            continue
        current = module.__dict__.get(attr)
        if current is None:
            continue
        monkeypatch.setattr(module, attr,
                            str(root) if isinstance(current, str) else root)
    return root
