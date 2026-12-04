"""How long a process keeps an unwrapped data key (backend.utils.encryption).

What these pin: a key is served from the cache, without a key-service
call, until 60 minutes after its last use, and every use starts that
time again; it is also forgotten 24 hours after it was fetched, however
often it is used; a key past either limit is never returned; entries
nobody looks up again are removed by the sweep (from the cache's own
calls and from the process's sweeping thread); the size cap holds, the
least recently used entry making room; prefetch_deks follows the same
rules; unwraps of the same key at the same time leave one consistent
entry. A fake clock, never a sleep."""
import base64
import os
import random
import threading
import types

import pytest

from backend import config
from backend.utils import encryption

MINUTE = 60.0
HOUR = 60 * MINUTE
DAY = 24 * HOUR


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class _KeyService:
    """Stands in for the key service one level below the cache, so the
    cache works as in production and calls are counted."""

    def __init__(self):
        self.unwraps = 0
        self.lock = threading.Lock()

    def encrypt(self, request):
        return types.SimpleNamespace(ciphertext=b"w:" + request["plaintext"])

    def decrypt(self, request):
        with self.lock:
            self.unwraps += 1
        return types.SimpleNamespace(plaintext=request["ciphertext"][2:])


@pytest.fixture
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(encryption, "_clock", c)
    # The process's sweeping thread may run in the test process (started
    # by an earlier test); its sweeps are kept out of these tests.
    monkeypatch.setattr(encryption, "_DEK_SWEEPER_ON", False)
    monkeypatch.setattr(encryption, "_DEK_IDLE_SECONDS", HOUR)
    monkeypatch.setattr(encryption, "_DEK_MAX_AGE_SECONDS", DAY)
    encryption._clear_dek_cache()
    yield c
    encryption._clear_dek_cache()


@pytest.fixture
def keys(monkeypatch, clock):
    monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
    monkeypatch.setenv("GCP_KMS_KEY_NAME",
                       "projects/t/locations/l/keyRings/r/cryptoKeys/k")
    service = _KeyService()
    monkeypatch.setattr(encryption, "_kms_encrypt", service.encrypt)
    monkeypatch.setattr(encryption, "_kms_decrypt", service.decrypt)
    return service


def _stored(text):
    """A value stored by another process: its key is not cached here."""
    value = encryption.encrypt_content(text)
    encryption._clear_dek_cache()
    return value


def _key(value):
    return base64.b64encode(encryption.wrapped_dek_of(value)).decode("ascii")


def _cached_keys():
    return set(encryption._dek_cache)


def _assert_consistent():
    """Both orders hold the same entries, each sorted by the time its
    limit counts from."""
    by_use = list(encryption._dek_cache.items())
    by_age = list(encryption._dek_cache_by_age.items())
    assert {k for k, _ in by_use} == {k for k, _ in by_age}
    assert all(encryption._dek_cache_by_age[k] is e for k, e in by_use)
    used = [e.used_at for _, e in by_use]
    fetched = [e.fetched_at for _, e in by_age]
    assert used == sorted(used)
    assert fetched == sorted(fetched)


# ── the idle limit ───────────────────────────────────────────────────────

def test_a_key_is_served_from_the_cache_within_the_idle_limit(keys, clock):
    value = _stored("some text")
    assert encryption.decrypt_content(value) == "some text"
    assert keys.unwraps == 1
    clock.advance(59 * MINUTE)
    assert encryption.decrypt_content(value) == "some text"
    assert keys.unwraps == 1


def test_an_unused_key_is_gone_at_the_idle_limit(keys, clock):
    value = _stored("some text")
    encryption.decrypt_content(value)
    clock.advance(HOUR)
    assert encryption._cache_get(_key(value)) is None
    assert _key(value) not in encryption._dek_cache_by_age
    assert encryption.decrypt_content(value) == "some text"
    assert keys.unwraps == 2


@pytest.mark.parametrize("use_every, limit", [(None, HOUR), (HOUR / 2, DAY)])
def test_a_lookup_at_exactly_a_limit_finds_nothing(
        keys, clock, use_every, limit):
    """At the limit itself, with no sweep due to remove the entry first:
    the lookup's own check refuses it."""
    value = _stored("some text")
    encryption.decrypt_content(value)              # fetched at 0
    while use_every and clock.now - 1000.0 + use_every < limit:
        clock.advance(use_every)
        encryption.decrypt_content(value)
    clock.advance(limit - (clock.now - 1000.0) - 30)
    encryption._cache_get("another key")           # a sweep; next one in 60 s
    clock.advance(30)                              # exactly the limit
    assert _key(value) in encryption._dek_cache
    assert encryption._cache_get(_key(value)) is None
    assert keys.unwraps == 1


def test_each_use_starts_the_idle_time_again(keys, clock):
    value = _stored("some text")
    encryption.decrypt_content(value)              # fetched at 0
    clock.advance(50 * MINUTE)
    encryption.decrypt_content(value)              # used at 50 min
    clock.advance(50 * MINUTE)
    assert encryption.dek_cached(value)            # still there at 100 min
    assert keys.unwraps == 1
    clock.advance(61 * MINUTE)                     # 161 min, no use since 100
    assert not encryption.dek_cached(value)
    encryption.decrypt_content(value)
    assert keys.unwraps == 2


# ── the absolute limit ───────────────────────────────────────────────────

def test_the_absolute_limit_ends_a_key_used_every_few_minutes(keys, clock):
    value = _stored("some text")
    encryption.decrypt_content(value)
    for _ in range(int(DAY // (5 * MINUTE)) - 1):  # up to 23 h 55 min
        clock.advance(5 * MINUTE)
        assert encryption.decrypt_content(value) == "some text"
    assert keys.unwraps == 1
    clock.advance(5 * MINUTE)                      # 24 h after the fetch
    assert encryption.decrypt_content(value) == "some text"
    assert keys.unwraps == 2
    # The new fetch starts both limits again.
    clock.advance(5 * MINUTE)
    encryption.decrypt_content(value)
    assert keys.unwraps == 2


def test_a_key_made_here_counts_from_when_it_was_made(keys, clock):
    value = encryption.encrypt_content("written here")
    clock.advance(59 * MINUTE)
    assert encryption.decrypt_content(value) == "written here"
    assert keys.unwraps == 0
    clock.advance(HOUR)
    assert encryption.decrypt_content(value) == "written here"
    assert keys.unwraps == 1


# ── the sweep ────────────────────────────────────────────────────────────

def test_the_sweep_removes_entries_nobody_looks_up(keys, clock):
    a, b = _stored("a"), _stored("b")
    encryption.decrypt_content(a)
    encryption.decrypt_content(b)
    clock.advance(HOUR + MINUTE)
    encryption._cache_get("another key")           # any cache call
    assert _cached_keys() == set()
    assert len(encryption._dek_cache_by_age) == 0


def test_the_sweep_removes_a_key_past_the_absolute_limit_while_still_in_use(
        keys, clock):
    """A key used every 30 minutes until 23 h 30 min is never idle for an
    hour; the second order removes it at 24 h without a lookup."""
    old, other = _stored("old"), _stored("other")
    encryption.decrypt_content(old)
    for _ in range(47):
        clock.advance(30 * MINUTE)
        encryption.decrypt_content(old)
    clock.advance(30 * MINUTE - 1)
    encryption.decrypt_content(other)              # fetched at 24 h - 1 s
    clock.advance(MINUTE + 1)
    encryption._cache_get("another key")           # 24 h + 1 min
    assert _key(old) not in encryption._dek_cache
    assert _key(other) in encryption._dek_cache
    _assert_consistent()


def test_the_sweep_of_the_cache_calls_waits_a_minute(keys, clock):
    a = _stored("a")
    encryption.decrypt_content(a)                  # used at 0
    clock.advance(HOUR - 1)
    encryption._cache_get("another key")           # sweeps; next one at +60 s
    clock.advance(30)                              # a is past its limit
    encryption._cache_get("another key")
    assert _key(a) in encryption._dek_cache        # not swept yet...
    assert encryption._cache_get(_key(a)) is None  # ...and never returned
    assert _key(a) not in encryption._dek_cache


def test_a_cache_call_removes_one_batch_and_the_next_call_goes_on(
        monkeypatch, clock):
    monkeypatch.setattr(encryption, "_DEK_SWEEP_BATCH", 100)
    for i in range(250):
        encryption._cache_put(f"k{i}", b"d")
    clock.advance(HOUR)
    encryption._cache_get("another key")
    assert len(encryption._dek_cache) == 150
    encryption._cache_get("another key")           # due at once
    assert len(encryption._dek_cache) == 50
    encryption._cache_get("another key")
    assert len(encryption._dek_cache) == 0
    _assert_consistent()


def test_the_sweeping_thread_empties_the_cache_without_any_cache_call(
        monkeypatch, clock):
    """One round of the thread: it waits, then sweeps batch after batch
    (pausing between them) until nothing past a limit is left."""
    monkeypatch.setattr(encryption, "_DEK_SWEEP_BATCH", 100)
    for i in range(250):
        encryption._cache_put(f"k{i}", b"d")
    encryption._cache_put("fresh", b"d")
    clock.advance(HOUR - 1)
    encryption._cache_get("fresh")                 # used: stays

    class _Stop(Exception):
        pass

    class _Wake:
        def __init__(self):
            self.waits = []

        def wait(self, seconds):
            self.waits.append(seconds)
            if seconds == encryption._DEK_SWEEP_SECONDS:
                if self.waits.count(seconds) > 1:
                    raise _Stop                    # the second round
                clock.advance(seconds)

    monkeypatch.setattr(encryption, "_DEK_SWEEPER_ON", True)
    wake = _Wake()
    with pytest.raises(_Stop):
        encryption._dek_sweeper_loop(wake)
    assert _cached_keys() == {"fresh"}
    _assert_consistent()
    # Two pauses between the three batches.
    assert wake.waits == [60.0, 0.01, 0.01, 60.0]


def test_the_sweeping_thread_starts_once_per_process(monkeypatch, clock):
    made = []

    class _Thread:
        def __init__(self, target, args, name, daemon):
            made.append((target, name, daemon))

        def start(self):
            pass

    # Only this module's name for threading: other threads are untouched.
    monkeypatch.setattr(encryption, "threading", types.SimpleNamespace(
        Thread=_Thread, Event=threading.Event, Lock=threading.Lock))
    monkeypatch.setattr(encryption, "_DEK_SWEEPER_ON", True)
    monkeypatch.setattr(encryption, "_dek_sweeper_pid", None)
    encryption._cache_put("a", b"d")
    encryption._cache_put("b", b"d")
    assert made == [(encryption._dek_sweeper_loop, "dek-cache-sweep", True)]
    assert encryption._dek_sweeper_pid == os.getpid()
    # A forked child has another pid: it starts its own.
    monkeypatch.setattr(encryption, "_dek_sweeper_pid", -1)
    encryption._cache_put("c", b"d")
    assert len(made) == 2


def test_a_thread_that_cannot_start_does_not_fail_the_put(
        monkeypatch, clock, caplog):
    class _Thread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    monkeypatch.setattr(encryption, "threading", types.SimpleNamespace(
        Thread=_Thread, Event=threading.Event, Lock=threading.Lock))
    monkeypatch.setattr(encryption, "_DEK_SWEEPER_ON", True)
    monkeypatch.setattr(encryption, "_dek_sweeper_pid", None)
    encryption._cache_put("a", b"d")
    encryption._cache_put("b", b"d")               # not tried again
    assert encryption._cache_get("a") == b"d"
    errors = [r for r in caplog.records
              if "sweeping thread did not start" in r.getMessage()]
    assert len(errors) == 1 and errors[0].levelname == "ERROR"


def test_a_forked_child_starts_with_an_empty_cache_and_new_locks(
        monkeypatch, clock):
    for name in ("_dek_cache", "_dek_cache_by_age", "_dek_cache_lock",
                 "_dek_sweeper_lock", "_dek_next_sweep"):
        monkeypatch.setattr(encryption, name, getattr(encryption, name))
    parents = encryption._dek_cache, encryption._dek_cache_by_age
    encryption._cache_put("a", b"d")
    lock = encryption._dek_cache_lock
    lock.acquire()                                 # held by a thread at the fork
    try:
        encryption._dek_cache_after_fork()
        assert encryption._dek_cache_lock is not lock
        assert _cached_keys() == set()
        encryption._cache_put("b", b"d")           # does not wait for the old lock
        assert _cached_keys() == {"b"}
    finally:
        lock.release()
        for order in parents:
            order.clear()


# ── the size cap ─────────────────────────────────────────────────────────

def test_the_size_cap_holds_and_the_least_recently_used_entry_makes_room(
        monkeypatch, clock):
    monkeypatch.setattr(encryption, "_DEK_CACHE_MAX", 3)
    for k in ("a", "b", "c"):
        encryption._cache_put(k, k.encode())
        clock.advance(1)
    assert encryption._cache_get("a") == b"a"      # a is now the newest use
    encryption._cache_put("d", b"d")
    assert _cached_keys() == {"a", "c", "d"}
    encryption._cache_put("e", b"e")
    assert _cached_keys() == {"a", "d", "e"}
    assert len(encryption._dek_cache_by_age) == 3
    _assert_consistent()


def test_the_cap_is_the_documented_size():
    assert encryption._DEK_CACHE_MAX == 65536


# ── prefetch_deks ────────────────────────────────────────────────────────

def test_prefetch_follows_the_idle_limit(keys, clock):
    values = [_stored("one"), _stored("two")]
    assert encryption.prefetch_deks(values) == 2
    clock.advance(30 * MINUTE)
    assert encryption.prefetch_deks(values) == 0   # found: a use
    clock.advance(59 * MINUTE)                     # 59 min after that use
    assert encryption.prefetch_deks(values) == 0
    clock.advance(HOUR)                            # an hour without a use
    assert encryption.prefetch_deks(values) == 2
    assert [encryption.decrypt_content(v) for v in values] == ["one", "two"]
    assert keys.unwraps == 4


def test_prefetch_follows_the_absolute_limit(keys, clock):
    values = [_stored("one"), _stored("two")]
    assert encryption.prefetch_deks(values) == 2
    for _ in range(47):
        clock.advance(30 * MINUTE)
        assert encryption.prefetch_deks(values) == 0
    clock.advance(30 * MINUTE)                     # 24 h after the fetch
    assert encryption.prefetch_deks(values) == 2
    assert keys.unwraps == 4


# ── concurrency ──────────────────────────────────────────────────────────

def test_unwraps_of_the_same_key_at_the_same_time_leave_one_entry(
        monkeypatch, keys, clock):
    """Eight readers miss the cache together and all call the key
    service, as before; the cache ends with one entry, in both orders."""
    value = _stored("shared")
    readers = 8
    together = threading.Barrier(readers)
    plain = keys.decrypt

    def decrypt(request):
        together.wait(5)                           # every reader has missed
        return plain(request)
    monkeypatch.setattr(encryption, "_kms_decrypt", decrypt)

    results, errors = [], []

    def read():
        try:
            results.append(encryption.decrypt_content(value))
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)
    threads = [threading.Thread(target=read) for _ in range(readers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors
    assert results == ["shared"] * readers
    assert keys.unwraps == readers
    assert _cached_keys() == {_key(value)}
    _assert_consistent()
    keys.unwraps = 0
    assert encryption.decrypt_content(value) == "shared"
    assert keys.unwraps == 0


def test_lookups_puts_and_sweeps_from_many_threads_keep_the_cache_consistent(
        monkeypatch, clock):
    """Threads look up, put and sweep overlapping keys while the clock
    moves (idle limit 20 ticks, absolute limit 50): every lookup returns
    the key's own DEK or nothing, the cap holds, and the two orders stay
    in step and sorted."""
    monkeypatch.setattr(encryption, "_DEK_IDLE_SECONDS", 20.0)
    monkeypatch.setattr(encryption, "_DEK_MAX_AGE_SECONDS", 50.0)
    monkeypatch.setattr(encryption, "_DEK_SWEEP_SECONDS", 3.0)
    monkeypatch.setattr(encryption, "_DEK_SWEEP_BATCH", 7)
    monkeypatch.setattr(encryption, "_DEK_CACHE_MAX", 40)
    names = [f"k{i}" for i in range(60)]
    wrong, errors = [], []

    def work(seed):
        rnd = random.Random(seed)
        try:
            for _ in range(2000):
                k = rnd.choice(names)
                op = rnd.random()
                if op < 0.45:
                    got = encryption._cache_get(k)
                    if got is not None and got != k.encode():
                        wrong.append((k, got))
                elif op < 0.9:
                    encryption._cache_put(k, k.encode())
                elif op < 0.95:
                    encryption._dek_sweep_all(lambda: None)
                else:
                    with encryption._dek_cache_lock:   # time moves between calls
                        clock.advance(1)
        except Exception as e:  # noqa: BLE001 - reported below
            errors.append(e)
    threads = [threading.Thread(target=work, args=(s,)) for s in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert not errors and not wrong
    assert clock.now > 1000.0 + 50                # both limits were crossed
    assert len(encryption._dek_cache) <= 40
    _assert_consistent()
    now = clock.now
    for k, entry in list(encryption._dek_cache.items()):
        if encryption._dek_expired(entry, now):
            assert encryption._cache_get(k) is None


# ── the settings ─────────────────────────────────────────────────────────

def test_the_limits_come_from_the_settings():
    assert encryption._DEK_IDLE_SECONDS == config.Config.DEK_CACHE_IDLE_SECONDS
    assert encryption._DEK_MAX_AGE_SECONDS == \
        config.Config.DEK_CACHE_MAX_AGE_SECONDS


@pytest.mark.parametrize("raw, expected", [
    (None, 3600.0), ("", 3600.0), ("120", 120.0), ("0.5", 0.5),
    ("0", 3600.0), ("-5", 3600.0), ("an hour", 3600.0), ("nan", 3600.0),
])
def test_a_limit_that_is_not_above_zero_is_the_default(
        monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("DEK_CACHE_TEST_SECONDS", raising=False)
    else:
        monkeypatch.setenv("DEK_CACHE_TEST_SECONDS", raw)
    assert config.positive_float_from_env(
        "DEK_CACHE_TEST_SECONDS", 3600.0) == expected
