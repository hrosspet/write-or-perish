"""
GCP Cloud KMS envelope encryption utilities for content encryption at rest.

Uses envelope encryption to avoid the 64KB KMS plaintext limit:
- A random AES-256 data encryption key (DEK) is generated per encrypt call
- The DEK encrypts the content locally (AES-GCM)
- KMS encrypts only the DEK (small, well under 64KB limit)
- Both the wrapped DEK and ciphertext are stored together

Format: ENC:v2:<base64-wrapped-dek>:<base64(nonce + ciphertext + tag)>

Legacy format (v1) is still supported for decryption only.
"""
import base64
import binascii
import contextvars
import logging
import os
import re
import threading
import time
from collections import OrderedDict

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.config import Config

logger = logging.getLogger(__name__)

# Encryption marker prefixes
ENCRYPTED_PREFIX_V1 = "ENC:v1:"
ENCRYPTED_PREFIX_V2 = "ENC:v2:"

# AES-256 key size in bytes
DEK_SIZE = 32
# AES-GCM nonce size in bytes
NONCE_SIZE = 12

# In-memory cache of unwrapped DEKs, one per process (never shared between
# processes): wrapped_dek_b64 -> _CachedDek. Avoids repeated KMS calls for
# the same wrapped DEK.
#
# How long a key is kept (backend/config.py):
# - DEK_CACHE_IDLE_SECONDS (60 minutes, Peter 2026-12-04) after its last
#   use. A use is the fetch that put it here or a lookup that finds it
#   (_cache_get: decrypting, prefetch_deks, dek_cached); each use starts
#   the time again.
# - DEK_CACHE_MAX_AGE_SECONDS (24 hours) after it entered the cache
#   (unwrapped by KMS, or made here and wrapped), however often it was
#   used in between.
# A lookup never returns a key past either limit: it removes the entry
# and reports a miss, and the caller unwraps the key again.
#
# Entries that are not looked up again are removed by a sweep
# (_dek_sweep). Both orders below are sorted by the time their limit
# counts from, so a sweep looks only at their fronts, and one call removes
# at most _DEK_SWEEP_BATCH entries. The sweep runs
# - from a thread of the process (_dek_sweeper_loop), every
#   _DEK_SWEEP_SECONDS, batch after batch until nothing past a limit is
#   left. Like the unwrap pool below, it is started lazily, with the
#   process's first entry, so it runs in the process that uses the cache
#   (after gunicorn or Celery forked it): a greenlet under gunicorn's
#   gevent worker, a thread in a Celery pool process. So an entry nobody
#   looks up leaves about _DEK_SWEEP_SECONDS after its limit at the
#   latest, also in a process that makes no further cache call.
# - from the cache's own calls, at most once per _DEK_SWEEP_SECONDS, one
#   batch each (the next call goes on when a batch was full), so a busy
#   process does not wait for the thread.
# INTRODUCED CONSTANTS: 60 s, 1024 entries (about 3 ms of work).
#
# Size: at most _DEK_CACHE_MAX entries; when it is full, the least
# recently used entry makes room. Sized so a whole budgeted export /
# profile chunk (5–7k nodes of short imported posts at 100k tokens)
# stays cached between the export's quote pre-pass and its render; at
# 4096 those chunks were unwrapped twice. About 500 bytes per entry, the
# wrapped key's text and both orders included (measured on Python 3.12)
# → ~32 MB when full; the limits above empty it again.
#
# Every read and change of the two orders happens under _dek_cache_lock
# with the time read inside it, so the orders stay sorted and the same
# entries are in both. The KMS call itself is made outside the lock.
_DEK_CACHE_MAX = 65536
_DEK_IDLE_SECONDS = Config.DEK_CACHE_IDLE_SECONDS
_DEK_MAX_AGE_SECONDS = Config.DEK_CACHE_MAX_AGE_SECONDS
_DEK_SWEEP_SECONDS = 60.0
_DEK_SWEEP_BATCH = 1024
# Least recently used first.
_dek_cache = OrderedDict()
# The same entries, earliest to enter the cache first.
_dek_cache_by_age = OrderedDict()
_dek_cache_lock = threading.Lock()
_dek_next_sweep = float("-inf")
# The clock both limits count on: monotonic, so a change of the system's
# wall clock moves no limit. Tests replace it.
_clock = time.monotonic
# The sweeping thread: the process it was started in, and a switch tests
# use to keep its sweeps out of theirs.
_DEK_SWEEPER_ON = True
_dek_sweeper_pid = None
_dek_sweeper_lock = threading.Lock()


class _CachedDek:
    """An unwrapped DEK and the two times its limits count from."""

    __slots__ = ("dek", "fetched_at", "used_at")

    def __init__(self, dek, now):
        self.dek = dek
        self.fetched_at = now
        self.used_at = now


# KMS client singleton with reconnection support
_kms_client = None
_kms_client_lock = threading.Lock()


_TRUE_VALUES = ("true", "1", "yes")


class EncryptionNotConfigured(RuntimeError):
    """Encryption is not turned off here and there is no key name to
    encrypt with."""


ENCRYPTION_OFF_NOTICE = (
    "Encryption is off on this instance (ENCRYPTION_DISABLED=true): new "
    "content is stored unencrypted. GCP_KMS_KEY_NAME is set: %s.")
ENCRYPTION_OFF_KEY_NAME_NOTICE = (
    " Content that was stored encrypted earlier is still read with that "
    "key; nothing new is encrypted with it, except text that itself "
    "begins with ENC:v1: or ENC:v2:.")


def encryption_choice(environ=None) -> bool:
    """Whether this instance encrypts: the one rule every caller follows,
    the start check (validate_keys in backend/__init__.py) included.

    ENCRYPTION_DISABLED=true (or 1, yes) is the only switch that turns
    encryption off, in every environment (Peter, 2026-11-23). So:

    - ENCRYPTION_DISABLED=true: off, whether or not GCP_KMS_KEY_NAME is
      set. A key name beside the switch serves reads of what was stored
      encrypted earlier (reads_decrypt); the one thing still encrypted
      with it is text that itself begins with ENC:v1:/ENC:v2:
      (encrypt_content), so that it reads back as written.
    - not turned off, GCP_KMS_KEY_NAME set: on.
    - not turned off, no GCP_KMS_KEY_NAME: EncryptionNotConfigured.
      Nothing is stored as plain text for want of a key name.

    The message names the settings, never a value."""
    environ = os.environ if environ is None else environ
    if (environ.get("ENCRYPTION_DISABLED") or "").lower() in _TRUE_VALUES:
        return False
    if not environ.get("GCP_KMS_KEY_NAME"):
        raise EncryptionNotConfigured(
            "GCP_KMS_KEY_NAME is not set, so new writing could not be "
            "encrypted. Set it in the env file this instance reads, or "
            "set ENCRYPTION_DISABLED=true on an instance that is meant to "
            "run without encryption (local development, staging, tests).")
    return True


def reads_decrypt(environ=None) -> bool:
    """Whether a value or file that is stored encrypted is decrypted
    when it is read: wherever a key name is set, with encryption on or
    off. An instance that holds encrypted content and is started with
    ENCRYPTION_DISABLED=true and its key name keeps reading that content
    as it was written, with the same key-service calls as before; only
    what it writes from then on is stored unencrypted. Without a key
    name (and encryption off) nothing can be decrypted, and a stored
    value comes back as it is. Raises as encryption_choice does."""
    environ = os.environ if environ is None else environ
    return encryption_choice(environ) or bool(environ.get("GCP_KMS_KEY_NAME"))


def encryption_off_notice(environ=None):
    """The one line an instance writes to its log when it starts with
    encryption off, or None when it encrypts. The line says yes or no
    about a key name set beside the switch, and what that key is then
    used for, so an instance that was meant to encrypt shows it in its
    log. No value is in the line."""
    environ = os.environ if environ is None else environ
    if encryption_choice(environ):
        return None
    if environ.get("GCP_KMS_KEY_NAME"):
        return ENCRYPTION_OFF_NOTICE % "yes" + ENCRYPTION_OFF_KEY_NAME_NOTICE
    return ENCRYPTION_OFF_NOTICE % "no"


def is_encryption_enabled() -> bool:
    """True when content is encrypted here, False only under
    ENCRYPTION_DISABLED=true; raises EncryptionNotConfigured when
    encryption is not turned off and no key name is set (see
    encryption_choice)."""
    return encryption_choice()


def get_kms_key_name() -> str:
    """
    Get the full KMS key resource name.

    Format: projects/{project}/locations/{location}/keyRings/{keyring}/cryptoKeys/{key}
    """
    return os.environ.get("GCP_KMS_KEY_NAME", "")


def _get_kms_client():
    """Get the KMS client, creating one if needed."""
    global _kms_client
    if _kms_client is None:
        with _kms_client_lock:
            if _kms_client is None:
                from google.cloud import kms
                _kms_client = kms.KeyManagementServiceClient(
                    transport="rest",
                )
    return _kms_client


def _reset_kms_client():
    """Force recreation of the KMS client (e.g. after a stale connection)."""
    global _kms_client
    with _kms_client_lock:
        _kms_client = None


# ---------------------------------------------------------------------------
# Work that has all its keys before it begins
#
# Some work (utils/row_locks.locked) must not ask KMS on the way. Inside
# ``with keys:`` (KeysAtHand) whatever needs a data key that is neither in
# *keys* nor in memory raises KeyNeeded instead of asking; the caller ends
# its transaction, calls keys.fetch(needed) and starts again.
# ---------------------------------------------------------------------------
_at_hand = contextvars.ContextVar("keys_at_hand", default=None)


class KeyNeeded(BaseException):
    """A data key is missing in the work of a KeysAtHand. No Exception:
    it is no failure, and nothing on the way may handle it as one."""

    def __init__(self, wrapped=(), direct=None, new=0):
        super().__init__("a data key is needed first")
        self.wrapped, self.direct, self.new = list(wrapped), direct, new


class KeysAtHand:
    """The data keys of one piece of work. *new*: how many texts it is
    expected to encrypt; it may be more."""

    def __init__(self, new=0):
        self._deks = {}      # wrapped DEK, base64 -> DEK
        self._direct = {}    # a v1 value -> its text
        self._new, self._used = [], 0
        self._expected = new
        self._token = None

    def __enter__(self):
        # What an attempt that was given up encrypted was never stored.
        self._used = 0
        self._token = _at_hand.set(self)
        return self

    def __exit__(self, *exc):
        _at_hand.reset(self._token)

    def fetch(self, needed=None):
        """Get what *needed* (a KeyNeeded) asks for; without it, the new
        keys that are expected. Not inside ``with``."""
        new = needed.new if needed is not None else self._expected
        if needed is not None:
            if len(needed.wrapped) > 1:
                list(_get_unwrap_pool().map(_unwrap_quietly, needed.wrapped))
            for wrapped in needed.wrapped:
                self._deks[base64.b64encode(wrapped).decode("ascii")] = (
                    _unwrap_dek(wrapped))
            if needed.direct is not None:
                self._direct[needed.direct] = _decrypt_v1(needed.direct)
        if new and is_encryption_enabled():
            for _ in range(new):
                dek, wrapped_b64 = new_dek()
                self._new.append((dek, base64.b64decode(wrapped_b64)))

    def dek(self, wrapped_dek):
        dek = self._deks.get(base64.b64encode(wrapped_dek).decode("ascii"))
        if dek is None:
            raise KeyNeeded([wrapped_dek])
        return dek

    def text(self, direct):
        if direct not in self._direct:
            raise KeyNeeded(direct=direct)
        return self._direct[direct]

    def has(self, wrapped_b64):
        return wrapped_b64 in self._deks

    def new(self):
        """(a new DEK, its wrapped form), used for one text."""
        if self._used == len(self._new):
            # Twice as many each time, so that many texts nobody counted
            # are a few beginnings and not one for each.
            raise KeyNeeded(new=max(1, self._used))
        self._used += 1
        return self._new[self._used - 1]


def _dek_expired(entry, now) -> bool:
    return (now - entry.used_at >= _DEK_IDLE_SECONDS
            or now - entry.fetched_at >= _DEK_MAX_AGE_SECONDS)


def _dek_drop(wrapped_dek_b64: str):
    """Remove an entry from both orders. Caller holds _dek_cache_lock."""
    _dek_cache.pop(wrapped_dek_b64, None)
    _dek_cache_by_age.pop(wrapped_dek_b64, None)


def _dek_sweep(now, force=False) -> bool:
    """Remove up to _DEK_SWEEP_BATCH entries past either limit, when a
    sweep is due (or *force*). Each order is sorted by the time its limit
    counts from, so the sweep stops at the first entry of each that is
    within its limit. Returns True when it removed a full batch: more
    entries past a limit may be left, and the next sweep is due at once.
    Caller holds _dek_cache_lock."""
    global _dek_next_sweep
    if not force and now < _dek_next_sweep:
        return False
    left = _DEK_SWEEP_BATCH
    while left and _dek_cache:
        key, entry = next(iter(_dek_cache.items()))
        if now - entry.used_at < _DEK_IDLE_SECONDS:
            break
        _dek_drop(key)
        left -= 1
    while left and _dek_cache_by_age:
        key, entry = next(iter(_dek_cache_by_age.items()))
        if now - entry.fetched_at < _DEK_MAX_AGE_SECONDS:
            break
        _dek_drop(key)
        left -= 1
    _dek_next_sweep = now + (_DEK_SWEEP_SECONDS if left else 0.0)
    return not left


def _dek_sweep_all(pause):
    """Sweep batch after batch until no entry past a limit is left,
    calling *pause* between batches so other requests and threads run.
    The sweeping thread's work each time it wakes."""
    while True:
        with _dek_cache_lock:
            more = _dek_sweep(_clock(), force=True)
        if not more:
            return
        pause()


def _dek_sweeper_loop(wake):
    """The sweeping thread. *wake* is an Event nobody sets: its wait is
    the pause, as in run_locks.heartbeat (time.sleep is the KMS backoff's,
    which tests replace)."""
    while True:
        wake.wait(_DEK_SWEEP_SECONDS)
        if not _DEK_SWEEPER_ON:
            continue
        try:
            _dek_sweep_all(lambda: wake.wait(0.01))
        except Exception as e:  # noqa: BLE001 — the next round tries again
            logger.warning("DEK cache sweep failed: %s", type(e).__name__)


def _start_dek_sweeper():
    """Start this process's sweeping thread, once per process: a child
    forked from a process that had one starts its own. Its Thread and
    Event are made here, at the first entry, so under gunicorn's gevent
    worker they are the patched, cooperative ones."""
    global _dek_sweeper_pid
    pid = os.getpid()
    if _dek_sweeper_pid == pid or not _DEK_SWEEPER_ON:
        return
    with _dek_sweeper_lock:
        if _dek_sweeper_pid == pid:
            return
        # Tried once per process: a thread that cannot start never fails
        # the decrypt that stored the entry; the cache's own calls sweep.
        _dek_sweeper_pid = pid
        try:
            threading.Thread(
                target=_dek_sweeper_loop, args=(threading.Event(),),
                name="dek-cache-sweep", daemon=True).start()
        except Exception as e:  # noqa: BLE001 — reported, not raised
            logger.error("DEK cache sweeping thread did not start: %s",
                         type(e).__name__)


def _dek_cache_after_fork():
    """In a forked child: new locks, in case another thread of the parent
    held one at the fork, and an empty cache."""
    global _dek_cache, _dek_cache_by_age, _dek_cache_lock
    global _dek_sweeper_lock, _dek_next_sweep
    _dek_cache = OrderedDict()
    _dek_cache_by_age = OrderedDict()
    _dek_cache_lock = threading.Lock()
    _dek_sweeper_lock = threading.Lock()
    _dek_next_sweep = float("-inf")


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_dek_cache_after_fork)


def _cache_get(wrapped_dek_b64: str):
    """The cached DEK for *wrapped_dek_b64*, or None. A DEK found within
    both limits counts as used: its idle time starts again and it becomes
    the most recently used entry. One past a limit is removed, and None
    is returned."""
    with _dek_cache_lock:
        now = _clock()
        _dek_sweep(now)
        entry = _dek_cache.get(wrapped_dek_b64)
        if entry is None:
            return None
        if _dek_expired(entry, now):
            _dek_drop(wrapped_dek_b64)
            return None
        entry.used_at = now
        _dek_cache.move_to_end(wrapped_dek_b64)
        return entry.dek


def _cache_put(wrapped_dek_b64: str, dek: bytes):
    """Keep *dek*, just unwrapped by KMS (or made here and wrapped). Both
    its limits count from now. An entry for the same wrapped DEK, put by
    an unwrap that ran at the same time, is replaced. When the cache is
    full, the least recently used entry makes room."""
    with _dek_cache_lock:
        now = _clock()
        _dek_sweep(now)
        _dek_drop(wrapped_dek_b64)
        while _dek_cache and len(_dek_cache) >= _DEK_CACHE_MAX:
            oldest, _ = _dek_cache.popitem(last=False)
            _dek_cache_by_age.pop(oldest, None)
        entry = _CachedDek(dek, now)
        _dek_cache[wrapped_dek_b64] = entry
        _dek_cache_by_age[wrapped_dek_b64] = entry
    _start_dek_sweeper()


def _clear_dek_cache():
    """Forget every cached DEK, as a process that has unwrapped nothing
    yet (tests)."""
    global _dek_next_sweep
    with _dek_cache_lock:
        _dek_cache.clear()
        _dek_cache_by_age.clear()
        _dek_next_sweep = float("-inf")


# Transient KMS failures — Google-side blips that the API itself says to
# retry ("try again in 30s"). The gRPC/REST client's default retry covers
# 503/DEADLINE_EXCEEDED but NOT 502 BadGateway / 500 Internal, so a single
# 502 crashed a 61k-node import mid-run (2026-08-27). We wrap every KMS
# call in a bounded exponential backoff over the full transient set. The
# stale-connection reconnect (DEADLINE_EXCEEDED, and a connection KMS
# closed: requests' ConnectionError, 2026-11-07) is folded in.
_KMS_MAX_RETRIES = 6
_KMS_BACKOFF_BASE = 0.5   # 0.5, 1, 2, 4, 8, 16s — ~30s total before giving up
_TRANSIENT_MARKERS = (
    "Deadline Exceeded", "DEADLINE_EXCEEDED", "ServiceUnavailable",
    "Service Unavailable", "Bad Gateway", "BadGateway", "Gateway Timeout",
    "GatewayTimeout", "Internal Server Error", "InternalServerError",
)
# google.api_core formats GoogleAPICallError as "<code> <message>", so a
# leading status code is a reliable signal. A bare "502"/"500" substring is
# NOT: resource names carry numeric project ids ("projects/123502/...") and
# would turn a hard PermissionDenied into a 30s retry loop.
_TRANSIENT_STATUS_RE = re.compile(r"^\s*50[0234]\b")


def _is_connection_error(e):
    """A dropped or refused connection under the REST transport: requests'
    ConnectionError (its ConnectTimeout and SSLError too), which wraps
    urllib3's ProtocolError around http.client.RemoteDisconnected when
    KMS closes a keep-alive connection the client still holds
    ("Connection aborted.", 2026-11-07), and the same errors raised bare.
    Never Google's answer to the request, so always worth another try on
    a fresh connection."""
    import http.client
    if isinstance(e, (ConnectionError, http.client.RemoteDisconnected)):
        return True   # ConnectionResetError, BrokenPipeError, ... included
    try:
        import requests
        if isinstance(e, requests.exceptions.ConnectionError):
            return True
    except ImportError:  # pragma: no cover — the REST transport needs it
        pass
    try:
        import urllib3
        if isinstance(e, urllib3.exceptions.ProtocolError):
            return True
    except ImportError:  # pragma: no cover
        pass
    return False


def _is_transient_kms_error(e):
    if _is_connection_error(e):
        return True
    try:
        from google.api_core import exceptions as gexc
        if isinstance(e, (gexc.ServiceUnavailable, gexc.BadGateway,
                          gexc.GatewayTimeout, gexc.InternalServerError,
                          gexc.DeadlineExceeded, gexc.RetryError)):
            return True
        if isinstance(e, gexc.GoogleAPICallError):
            return False  # a known, non-transient API error (403/404/400...)
    except ImportError:
        pass
    msg = str(e)
    return bool(_TRANSIENT_STATUS_RE.match(msg)) or any(m in msg for m in _TRANSIENT_MARKERS)


def key_service_unavailable(exc) -> bool:
    """Whether *exc* (or the exception it was raised from) is a key-service
    failure that _kms_call retries: the service was down, slow or out of
    reach, which says nothing about the stored value. A pass over many
    accounts' rows ends on such a failure, as it did before it learned to
    skip one unreadable row: otherwise every row of the pass would wait
    out the retries (about 30 s) on its own. Any other failure (a stored
    value that does not decrypt) skips only that row."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if _is_transient_kms_error(exc):
            return True
        seen.add(id(exc))
        exc = exc.__cause__
    return False


def _kms_call(op, request):
    """Run a KMS ``encrypt``/``decrypt`` with bounded retry on transient
    (Google-side) errors and a reconnect on deadline/stale-connection."""
    last = None
    for attempt in range(_KMS_MAX_RETRIES + 1):
        try:
            return getattr(_get_kms_client(), op)(request=request)
        except Exception as e:  # noqa: BLE001 — re-raised below if not transient
            last = e
            if not _is_transient_kms_error(e):
                raise
            if ("Deadline Exceeded" in str(e) or "DEADLINE_EXCEEDED" in str(e)
                    or _is_connection_error(e)):
                # A new client, so a new HTTP session and connection pool:
                # the stale connection is not tried again.
                _reset_kms_client()
            if attempt == _KMS_MAX_RETRIES:
                break
            sleep_s = _KMS_BACKOFF_BASE * (2 ** attempt)
            logger.warning(
                "Transient KMS error on %s (attempt %d/%d), retrying in %.1fs: %s",
                op, attempt + 1, _KMS_MAX_RETRIES, sleep_s, str(e)[:120])
            time.sleep(sleep_s)
    raise last


def _kms_encrypt(request):
    return _kms_call("encrypt", request)


def _kms_decrypt(request):
    return _kms_call("decrypt", request)


def _wrap_dek(dek: bytes) -> bytes:
    """Encrypt a DEK using KMS."""
    response = _kms_encrypt({"name": get_kms_key_name(), "plaintext": dek})
    return response.ciphertext


def _unwrap_dek(wrapped_dek: bytes) -> bytes:
    """Decrypt a DEK using KMS, with in-memory caching."""
    # Check cache first
    cache_key = base64.b64encode(wrapped_dek).decode("ascii")
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached
    keys = _at_hand.get()
    if keys is not None:
        return keys.dek(wrapped_dek)

    # Cache miss — call KMS
    response = _kms_decrypt({"name": get_kms_key_name(), "ciphertext": wrapped_dek})
    dek = response.plaintext
    _cache_put(cache_key, dek)
    return dek


# ---------------------------------------------------------------------------
# Batched DEK unwrapping
#
# One KMS decrypt is ~80 ms from the prod VM whatever the transport (measured
# 2026-09-02: REST and gRPC both 60–120 ms, while a raw HTTPS request to the
# same endpoint is 22 ms — the latency is inside KMS). A cold thread open
# paid that per node, in sequence. The calls are pure waiting, so N of them
# in flight cost about one: 8 unwraps went 672 ms → 115 ms on the 2-vCPU VM.
#
# The executor is created lazily, after gunicorn has forked. Under the gevent
# worker its "threads" are greenlets on the request loop (the REST client
# goes through `requests`, which gevent makes cooperative); in Celery they
# are real threads parked on sockets. Either way no CPU is involved.
#
# INTRODUCED CONSTANT: 8 in flight per process. Not tuned beyond the
# measurement above; KMS quota is 60k ops/min, so there is headroom to
# raise it if deep subtrees still feel slow.
# ---------------------------------------------------------------------------
DEK_PREFETCH_CONCURRENCY = 8
_unwrap_pool = None
_unwrap_pool_lock = threading.Lock()


def _get_unwrap_pool():
    global _unwrap_pool
    if _unwrap_pool is None:
        with _unwrap_pool_lock:
            if _unwrap_pool is None:
                from concurrent.futures import ThreadPoolExecutor
                _unwrap_pool = ThreadPoolExecutor(
                    max_workers=DEK_PREFETCH_CONCURRENCY,
                    thread_name_prefix="dek-unwrap",
                )
    return _unwrap_pool


def wrapped_dek_of(ciphertext):
    """The KMS-wrapped DEK inside a v2 envelope, or None for anything
    else (plaintext, v1 direct-KMS blobs, None, malformed)."""
    if not isinstance(ciphertext, str) or not ciphertext.startswith(ENCRYPTED_PREFIX_V2):
        return None
    wrapped_b64 = ciphertext[len(ENCRYPTED_PREFIX_V2):].split(":", 1)[0]
    try:
        return base64.b64decode(wrapped_b64, validate=True) or None
    except (ValueError, binascii.Error):
        return None


def _unwrap_quietly(wrapped_dek):
    """Best-effort unwrap for the prefetch pool: a failure here is
    swallowed so the serial decrypt that follows raises (and logs) the
    way it always has, instead of the prefetch changing error behaviour."""
    try:
        _unwrap_dek(wrapped_dek)
    except Exception as e:  # noqa: BLE001 — deliberately best-effort
        logger.debug("DEK prefetch failed (serial path will retry): %s", str(e)[:120])


def prefetch_deks(ciphertexts):
    """Unwrap, concurrently, every DEK among *ciphertexts* that is not in
    the cache (or is past a limit there: _cache_get), so the
    decrypt_content() calls that follow are cache hits. A DEK found in
    the cache counts as used, as in _cache_get. Duplicates collapse (many
    rows share a DEK only if they were encrypted together, but the check
    is free). Returns the number of KMS calls issued."""
    if not reads_decrypt():
        return 0
    missing = {}
    for ciphertext in ciphertexts:
        wrapped = wrapped_dek_of(ciphertext)
        if wrapped is None:
            continue
        key = base64.b64encode(wrapped).decode("ascii")
        if key not in missing and _cache_get(key) is None:
            missing[key] = wrapped
    keys = _at_hand.get()
    if keys is not None:
        missing = {k: w for k, w in missing.items() if not keys.has(k)}
        if missing:
            raise KeyNeeded(missing.values())
    if not missing:
        return 0
    # list() waits for every unwrap; failures were swallowed per item.
    list(_get_unwrap_pool().map(_unwrap_quietly, missing.values()))
    return len(missing)


def dek_cached(ciphertext) -> bool:
    """True when decrypting *ciphertext* makes no KMS call: nothing is
    decrypted here (reads_decrypt), it is no v2 envelope, or its DEK is
    in the cache within its limits (the lookup counts as a use, as in
    _cache_get). A v1 blob needs KMS on every decrypt, which no
    prefetch can save, so it counts as cached here too."""
    if not reads_decrypt():
        return True
    wrapped = wrapped_dek_of(ciphertext)
    if wrapped is None:
        return True
    return _cache_get(base64.b64encode(wrapped).decode("ascii")) is not None


def is_encrypted(value) -> bool:
    """True when *value* carries a v1/v2 encryption envelope."""
    return bool(value) and isinstance(value, str) and value.startswith(
        (ENCRYPTED_PREFIX_V1, ENCRYPTED_PREFIX_V2))


def _fresh_dek():
    """(a new data key, its form wrapped by KMS)."""
    keys = _at_hand.get()
    if keys is not None:
        return keys.new()
    dek = os.urandom(DEK_SIZE)
    return dek, _wrap_dek(dek)


def encrypt_content(plaintext: str) -> str:
    """
    Encrypt content using envelope encryption (AES-GCM + KMS-wrapped DEK).

    Every call encrypts, including text that already begins with
    ENC:v1:/ENC:v2:. Text is text: what a person or a model writes can
    look like a stored value, and it must read back as written. A stored
    value with the prefix is therefore always one this module wrote.
    Code that holds a value which may already be stored encrypted checks
    ``is_encrypted`` first (Node.set_privacy_level, the persist check).

    Args:
        plaintext: The content to encrypt

    With encryption off the text is returned as it is, with one
    exception: where a key name is set, stored values with the prefix
    are decrypted on read (reads_decrypt), so text that itself begins
    with the prefix is encrypted there too, with that key. It then reads
    back as written, with the switch and after it is removed. Without a
    key name nothing is decrypted, and such text is stored as it is.

    Returns:
        Encrypted content with v2 prefix, or original if encryption disabled
    """
    if not plaintext:
        return plaintext

    if not is_encryption_enabled() and not (
            is_encrypted(plaintext) and reads_decrypt()):
        return plaintext

    try:
        # A random DEK, wrapped with KMS
        dek, wrapped_dek = _fresh_dek()

        # Encrypt content locally with AES-GCM
        nonce = os.urandom(NONCE_SIZE)
        aesgcm = AESGCM(dek)
        ciphertext = aesgcm.encrypt(nonce, plaintext.encode("utf-8"), None)

        # Encode both parts as base64
        wrapped_dek_b64 = base64.b64encode(wrapped_dek).decode("ascii")
        payload_b64 = base64.b64encode(nonce + ciphertext).decode("ascii")
        # As new_dek() does: this process reads its own write, and stores
        # a second value of the same row under the same key
        # (utils/tool_record), without another KMS call.
        _cache_put(wrapped_dek_b64, dek)

        return f"{ENCRYPTED_PREFIX_V2}{wrapped_dek_b64}:{payload_b64}"

    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Encryption failed: {e}")
        raise


def new_dek():
    """A fresh DEK and its KMS-wrapped form, for a writer that encrypts
    many versions of one text (a reply's partial text while it streams,
    #367): one KMS wrap for the whole run instead of one per write.
    Returns None when encryption is disabled. The DEK is put in the
    unwrap cache, so this process decrypts its own writes without KMS."""
    if not is_encryption_enabled():
        return None
    dek, wrapped = _fresh_dek()
    wrapped_b64 = base64.b64encode(wrapped).decode("ascii")
    _cache_put(wrapped_b64, dek)
    return dek, wrapped_b64


def dek_of(ciphertext):
    """The data key of a v2 envelope this app stored, in the form
    encrypt_with_dek takes, or None when *ciphertext* is no such
    envelope or its key cannot be had. For a second value of the same
    row (an artifact's title beside its text, a reply's tool record
    beside its text): stored under the first value's key, the two are
    read with one KMS call. The key comes from the cache when this
    process wrote or read the first value, else from one KMS call."""
    wrapped = wrapped_dek_of(ciphertext)
    if wrapped is None or not is_encryption_enabled():
        return None
    try:
        return _unwrap_dek(wrapped), base64.b64encode(wrapped).decode("ascii")
    except Exception as e:  # noqa: BLE001 - the caller takes a new key
        logger.debug("Data key of a stored value not available: %s",
                     type(e).__name__)
        return None


def encrypt_with_dek(plaintext: str, dek_pair) -> str:
    """Encrypt *plaintext* with a DEK from new_dek(), in the same v2
    envelope decrypt_content() reads. A fresh nonce per call, so reusing
    the DEK across writes is safe. With no DEK (encryption disabled)
    returns the plaintext, except text that itself begins with
    ENC:v1:/ENC:v2:, which goes to encrypt_content (see there)."""
    if not plaintext:
        return plaintext
    if dek_pair is None:
        return (encrypt_content(plaintext) if is_encrypted(plaintext)
                else plaintext)
    dek, wrapped_b64 = dek_pair
    nonce = os.urandom(NONCE_SIZE)
    ciphertext = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), None)
    payload_b64 = base64.b64encode(nonce + ciphertext).decode("ascii")
    return f"{ENCRYPTED_PREFIX_V2}{wrapped_b64}:{payload_b64}"


def decrypt_content(ciphertext: str) -> str:
    """
    Decrypt content. Supports both v1 (direct KMS) and v2 (envelope) formats.

    Args:
        ciphertext: The encrypted content (with ENC:v1: or ENC:v2: prefix)

    Returns:
        Decrypted plaintext, or original if not encrypted
    """
    if not ciphertext:
        return ciphertext

    # Not encrypted
    if not ciphertext.startswith((ENCRYPTED_PREFIX_V1, ENCRYPTED_PREFIX_V2)):
        return ciphertext

    if not reads_decrypt():
        import logging
        logging.getLogger(__name__).warning(
            "Found encrypted content but encryption is disabled and no "
            "key name is set. Cannot decrypt - returning as-is."
        )
        return ciphertext

    try:
        if ciphertext.startswith(ENCRYPTED_PREFIX_V2):
            return _decrypt_v2(ciphertext)
        else:
            return _decrypt_v1(ciphertext)
    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"Decryption failed: {e}")
        raise


def _decrypt_v1(ciphertext: str) -> str:
    """Decrypt legacy v1 format (direct KMS encryption)."""
    keys = _at_hand.get()
    if keys is not None:
        return keys.text(ciphertext)
    ciphertext_b64 = ciphertext[len(ENCRYPTED_PREFIX_V1):]
    ciphertext_bytes = base64.b64decode(ciphertext_b64)
    response = _kms_decrypt({"name": get_kms_key_name(), "ciphertext": ciphertext_bytes})
    return response.plaintext.decode("utf-8")


def _decrypt_v2(ciphertext: str) -> str:
    """Decrypt v2 envelope encryption format."""
    # Parse: ENC:v2:<wrapped_dek_b64>:<payload_b64>
    remainder = ciphertext[len(ENCRYPTED_PREFIX_V2):]
    wrapped_dek_b64, payload_b64 = remainder.split(":", 1)

    # Unwrap DEK via KMS
    wrapped_dek = base64.b64decode(wrapped_dek_b64)
    dek = _unwrap_dek(wrapped_dek)

    # Decrypt content locally
    payload = base64.b64decode(payload_b64)
    nonce = payload[:NONCE_SIZE]
    ct = payload[NONCE_SIZE:]
    aesgcm = AESGCM(dek)
    plaintext_bytes = aesgcm.decrypt(nonce, ct, None)

    return plaintext_bytes.decode("utf-8")


def is_content_encrypted(content: str) -> bool:
    """Check if content is encrypted (has an encryption prefix)."""
    if not content:
        return False
    return content.startswith((ENCRYPTED_PREFIX_V1, ENCRYPTED_PREFIX_V2))


def encrypt_file(filepath: str, dek=None) -> str:
    """
    Encrypt a file in place using envelope encryption.

    The file is replaced with its encrypted version and given a .enc extension.
    File format: 4-byte wrapped DEK length + wrapped DEK + nonce + ciphertext

    Args:
        filepath: Path to the file to encrypt
        dek: a (key, wrapped key) pair from new_dek() or dek_of() to use
            instead of a new key, which costs a KMS call (the parts of a
            live call's speech); the file is read back like any other

    Returns:
        Path to the encrypted file (with .enc extension)
    """
    if not is_encryption_enabled():
        return filepath

    if filepath.endswith('.enc'):
        return filepath

    try:
        with open(filepath, 'rb') as f:
            plaintext = f.read()

        # Generate and wrap DEK
        if dek is not None:
            key, wrapped_dek = dek[0], base64.b64decode(dek[1])
        else:
            key = os.urandom(DEK_SIZE)
            wrapped_dek = _wrap_dek(key)

        # Encrypt content locally
        nonce = os.urandom(NONCE_SIZE)
        aesgcm = AESGCM(key)
        ciphertext = aesgcm.encrypt(nonce, plaintext, None)

        # Write: [4-byte wrapped DEK length][wrapped DEK][nonce][ciphertext]
        encrypted_filepath = filepath + '.enc'
        with open(encrypted_filepath, 'wb') as f:
            f.write(len(wrapped_dek).to_bytes(4, 'big'))
            f.write(wrapped_dek)
            f.write(nonce)
            f.write(ciphertext)

        os.remove(filepath)
        return encrypted_filepath

    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"File encryption failed: {e}")
        raise


def encrypt_file_atomically(src, dest) -> str:
    """Encrypt *src*, a file only this caller writes, and move the result
    onto *dest* (``dest + '.enc'`` when encryption is on). Two writers of
    the same *dest* (a chunk uploaded twice at once, #371) then never
    read, encrypt or delete each other's half-written file; the last move
    wins. *src* is gone afterwards either way. Returns the final path."""
    out, final = stage_encrypted_file(src, dest)
    try:
        os.replace(out, final)
    except Exception:
        _remove_quietly(out)
        raise
    return final


def stage_encrypted_file(src, dest):
    """encrypt_file_atomically without the move: encrypt *src* (a file only
    this caller writes) beside itself, and return ``(encrypted_path,
    final_path)``. The caller moves it into place with ``os.replace`` when
    it is ready, e.g. under a row lock that must not be held across the
    KMS call (#388). *src* is gone afterwards; on failure nothing is
    left."""
    src, dest = str(src), str(dest)
    try:
        out = encrypt_file(src)
    except Exception:
        for leftover in (src, src + '.enc'):
            _remove_quietly(leftover)
        raise
    return out, dest + ('.enc' if out.endswith('.enc') else '')


def _remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass


def decrypt_file(filepath: str) -> bytes:
    """
    Decrypt a file from disk using envelope encryption.

    Args:
        filepath: Path to the encrypted file (with .enc extension)

    Returns:
        Decrypted file contents as bytes
    """
    if not reads_decrypt():
        with open(filepath, 'rb') as f:
            return f.read()

    if not filepath.endswith('.enc'):
        with open(filepath, 'rb') as f:
            return f.read()

    try:
        with open(filepath, 'rb') as f:
            # Read wrapped DEK length and wrapped DEK
            dek_len = int.from_bytes(f.read(4), 'big')
            wrapped_dek = f.read(dek_len)
            # Read nonce and ciphertext
            nonce = f.read(NONCE_SIZE)
            ciphertext = f.read()

        # Unwrap DEK via KMS
        dek = _unwrap_dek(wrapped_dek)

        # Decrypt locally
        aesgcm = AESGCM(dek)
        return aesgcm.decrypt(nonce, ciphertext, None)

    except Exception as e:
        import logging
        logging.getLogger(__name__).error(f"File decryption failed: {e}")
        raise


def decrypt_file_to_temp(filepath: str) -> str:
    """
    Decrypt a .enc file to a temporary file and return the temp path.

    Useful for passing decrypted audio to external APIs (e.g. OpenAI)
    that need to read from a file path.

    Args:
        filepath: Path to the encrypted file (with .enc extension)

    Returns:
        Path to a temporary file containing the decrypted content.
        Caller is responsible for deleting the temp file.
    """
    import tempfile

    # Determine original extension (strip .enc)
    original_path = filepath
    if filepath.endswith('.enc'):
        original_path = filepath[:-4]

    ext = os.path.splitext(original_path)[1] or '.bin'

    decrypted_bytes = decrypt_file(filepath)
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    try:
        tmp.write(decrypted_bytes)
        tmp.close()
        return tmp.name
    except Exception:
        tmp.close()
        os.unlink(tmp.name)
        raise


def is_file_encrypted(filepath: str) -> bool:
    """Check if a file is encrypted (has .enc extension)."""
    return filepath.endswith('.enc')
