"""A live voice call with Loore (docs/LIVE-CALL.md, #153): who has it, the
call's token, what Redis knows of a call, stopping and removing a reply,
and the short-lived transcription secret.

A call has no table. Its entries and replies are ordinary Voice entries
and replies in an ordinary thread; the reply is written and spoken by the
task that writes every reply (tasks/llm_completion, with a call's
settings: utils/live_call_reply). What the call itself has to remember is
in Redis, ids and marks only, never a word that was said:

- ``loore:call:<call>``: the newest entry and its reply (what ``replaces``
  may touch), the answers already given, by request key, whether they asked
  Loore only to listen, and whether Stop has brought the closing turn;
- ``loore:call:words:<entry>``: which text the call wrote last, as a keyed
  digest that says nothing without the server's secret (``words_now``);
- ``loore:call:stop:<reply>``: this reply is to stop;
- ``loore:call:outcome:<reply>``: whose reply it was and why it is gone
  (listening, until_stop, removed);
- ``loore:call:place:<reply>``: a closing turn that had nothing to say is
  gone, and what is said next goes there (``place_of_gone``);
- ``loore:call:promised:<reply>``: this reply told the person that Loore
  prepares a change when they press Stop;
- ``loore:call:recording:<session>``: the entry a recording that runs along
  belongs to (``link_recording``);
- ``loore:call:lock:<user>``: one request of an account changes its call
  at a time;
- ``loore:call:secrets:<user>`` and ``loore:call:unreported:<user>``: the
  secrets of the last hour, all and those not reported on yet;
- the channel ``loore:call:wake:<reply>``: "look at the database again".
"""
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections import OrderedDict, namedtuple
from contextlib import contextmanager
from datetime import datetime, timezone

import httpx
from flask import current_app, g, has_request_context
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import update

from backend.extensions import db
from backend.models import APICostLog, Node, NodeVersion, TTSChunk
from backend.utils import run_locks
from backend.utils.interrupted import mark_stopped
from backend.utils.language_marks import carried
from backend.utils.live_call_text import heard_value

logger = logging.getLogger(__name__)

# ── Heuristics (named here, listed in the report) ─────────────────────────
# How long a call's token is good for. A person may talk for hours (the
# page takes a new transcription secret every hour); half a day is past
# any call and ends a token left in an old tab.
CALL_MAX_SECONDS = 12 * 3600
# How long Redis keeps what a reply's end and stop need: longer than the
# reply task can run (celery_app.TASK_TIME_LIMIT, one hour).
REPLY_KEYS_SECONDS = 2 * 3600
# One account's requests that change its call (turn, stop, end) run one
# after the other. The lock lapses by itself after LOCK_SECONDS, and a
# request waits LOCK_WAIT_SECONDS at most for the one before it.
LOCK_SECONDS = 30
LOCK_WAIT_SECONDS = 10
# Transcription secrets. One opens a session of up to 60 minutes, and only
# the page reports what it used, so (security review, 2026-12-22):
# - at most MAX_SECRETS in SECRETS_WINDOW_SECONDS for one account;
# - after MAX_UNREPORTED_SECRETS in that time whose call never reported any
#   use (seconds of sound, words, or a recording), no further one until the
#   oldest has passed out of it;
# - each is charged SECRET_LEAST_SECONDS when it is given, and the seconds
#   reported later count towards that (charge_transcription).
# INTRODUCED HEURISTICS (2026-12-29; they were 8 and 4): every press on
# Record starts one now. The page uses a secret again while it is good
# (``have_secret`` at the start), so these are 40 starts more than five
# minutes apart, or 12 presses in which nothing was said. Past them Record
# records as without live calls; nothing is refused.
MAX_SECRETS = 40
MAX_UNREPORTED_SECRETS = 12
SECRETS_WINDOW_SECONDS = 60 * 60
SECRET_LEAST_SECONDS = 30
# How long one may be used to open a connection: long enough for the
# browser's question about the microphone.
SECRET_LIFETIME_SECONDS = 300
# The fewest seconds of sound that can hold a text: 25 characters a second
# is faster than anybody speaks (about four words). A page that reports
# less than that is charged for this.
MAX_SPOKEN_CHARS_PER_SECOND = 25
# The most seconds one request can report: a transcription session's
# length (OpenAI: 60 minutes).
MAX_REPORTED_SECONDS = 3600

TRANSCRIPTION_URL = "wss://api.openai.com/v1/realtime?intent=transcription"
SECRETS_URL = "https://api.openai.com/v1/realtime/client_secrets"
# The languages the transcription takes as a hint (OpenAI's list of 23
# December 2026; one that is not on it makes OpenAI refuse the session).
HINT_LANGUAGES = frozenset((
    "af ar az be bg bs ca cs cy da de el en es et fa fi fr gl he hi hr hu hy "
    "id is it ja kk kn ko lt lv mi mk mr ms ne nl no pl pt ro ru sk sl sr sv "
    "sw ta th tl tr uk ur vi zh").split())
MAX_HINT_LANGUAGES = 4

_TOKEN_SALT = "loore-live-call-1"
RUNNING = ("pending", "processing")


# ── Who has it ───────────────────────────────────────────────────────────

def live_call_allowed(user, config=None):
    """Whether *user* may call: LIVE_CALL_V1 on, and an admin, one of
    LIVE_CALL_USER_IDS, or anybody while LIVE_CALL_FOR_ALL is on."""
    cfg = config if config is not None else current_app.config
    if user is None or not cfg.get("LIVE_CALL_V1"):
        return False
    return bool(cfg.get("LIVE_CALL_FOR_ALL")
                or getattr(user, "is_admin", False)
                or getattr(user, "id", None) in (
                    cfg.get("LIVE_CALL_USER_IDS") or ()))


def live_call_user_fields(user):
    """The current-user payload's flag; no key while LIVE_CALL_V1 is off
    (the clients read a missing one as off)."""
    if not current_app.config.get("LIVE_CALL_V1"):
        return {}
    return {"live_call": live_call_allowed(user)}


# ── The call's token ─────────────────────────────────────────────────────

# *root*: the only thread the call may write in (its first node's id), for
# a call before the start of a free period (utils/reflection_live); None:
# any thread of the person's.
Call = namedtuple("Call", "id user_id started root", defaults=(None,))


def _serializer():
    return URLSafeSerializer(current_app.config["SECRET_KEY"],
                             salt=_TOKEN_SALT)


def new_call(user_id, now=None, root=None):
    """(Call, its token) for a call of *user_id* that starts now. *root*:
    the thread it is bound to, if any."""
    now = time.time() if now is None else now
    call_id = uuid.uuid4().hex
    token = _serializer().dumps(
        [call_id, int(user_id), int(now)] + ([int(root)] if root else []))
    return read_call(token, user_id, now), token


def read_call(token, user_id, now=None):
    """The Call of *token*, or None: not a token of this server, another
    account's, or older than CALL_MAX_SECONDS."""
    if not isinstance(token, str) or len(token) > 512:
        return None
    try:
        call_id, owner, started, *root = _serializer().loads(token)
    except (BadSignature, ValueError, TypeError):
        return None
    now = time.time() if now is None else now
    if owner != user_id or now - started > CALL_MAX_SECONDS:
        return None
    return Call(call_id, owner,
                datetime.fromtimestamp(started, timezone.utc)
                .replace(tzinfo=None), root[0] if root else None)


def call_mark(call):
    """What the entries of *call* hold in Node.started_from (16 characters):
    which entries were said in one call is known without Redis, and also
    when their replies are gone."""
    return f"{ENTRY_MARK}{call.id[:16 - len(ENTRY_MARK)]}"


ENTRY_MARK = "call:"


# ── Redis: ids and marks only ────────────────────────────────────────────

def _redis():
    """The broker's Redis, or None where there is none (a test app), or
    where this request found it out of reach: each further try could take
    seconds, and what was said is to be saved."""
    if has_request_context() and g.get("live_call_no_redis"):
        return None
    try:
        return run_locks._client()
    except Exception:  # noqa: BLE001 - callers go on without it
        return None


def _redis_failed(what, error):
    from redis.exceptions import ConnectionError, TimeoutError
    logger.warning("Live call: %s failed (%s)", what, type(error).__name__)
    if has_request_context() and isinstance(
            error, (ConnectionError, TimeoutError, OSError)):
        g.live_call_no_redis = True


def _quietly(what, fn, default=None):
    client = _redis()
    if client is None:
        return default
    try:
        return fn(client)
    except Exception as e:  # noqa: BLE001 - Redis is never worth a turn
        _redis_failed(what, e)
        return default


def _s(value):
    return value.decode("utf-8") if isinstance(value, bytes) else value


class CallState:
    """What Redis knows of one call: its newest entry, that entry's reply,
    and the answers given by request key."""

    def __init__(self, call):
        self._key = f"loore:call:{call.id}"

    @classmethod
    def of(cls, call_id):
        """The state of the call with this id."""
        state = cls.__new__(cls)
        state._key = f"loore:call:{call_id}"
        return state

    def get(self, field):
        return _quietly("reading a call",
                        lambda r: _s(r.hget(self._key, field)))

    def put(self, **fields):
        def write(r):
            r.hset(self._key, mapping={
                k: "" if v is None else str(v) for k, v in fields.items()})
            r.expire(self._key, CALL_MAX_SECONDS)
        _quietly("writing a call", write)

    def newest(self):
        """(entry id, reply id or None) of the newest turn, or
        (None, None) when it is not known."""
        entry, reply = self.get("entry"), self.get("reply")
        return (int(entry) if entry else None, int(reply) if reply else None)

    def answer(self, key):
        """The (body, status) the request *key* was answered with."""
        raw = self.get(f"a:{key}") if key else None
        return tuple(json.loads(raw)) if raw else None

    def remember_answer(self, key, body, status):
        if key:
            self.put(**{f"a:{key}": json.dumps([body, status])})

    def seconds(self):
        """The seconds of transcription charged with the call's secrets
        and not used yet."""
        try:
            return max(0.0, float(self.get("paid") or 0))
        except ValueError:
            return 0.0

    def add_seconds(self, seconds):
        self.put(paid=round(self.seconds() + seconds, 3))


class CallBusy(Exception):
    """Another request of the account has held its call too long."""


@contextmanager
def one_at_a_time(user_id, wait=LOCK_WAIT_SECONDS):
    """One request at a time changes an account's call. Without Redis
    nothing is held, and the words are saved all the same; the row locks
    below still are. *wait*: how many seconds for the one before."""
    client = _redis()
    if client is None:
        yield
        return
    key, token = f"loore:call:lock:{int(user_id)}", uuid.uuid4().hex
    deadline = time.monotonic() + wait
    try:
        while not client.set(key, token, nx=True, ex=LOCK_SECONDS):
            if time.monotonic() >= deadline:
                raise CallBusy()
            time.sleep(0.02)
    except CallBusy:
        raise
    except Exception as e:  # noqa: BLE001 - see the docstring
        _redis_failed("taking the call's lock", e)
    try:
        yield
    finally:
        _quietly("releasing the call's lock", lambda r: r.eval(
            run_locks.RELEASE_SCRIPT, 1, key, token))


def request_stop(reply_id):
    """Tell the task that writes *reply_id* (and speaks it) to stop, also
    one that has not started yet; and wake the page's stream."""
    _quietly("asking a reply to stop", lambda r: r.set(
        f"loore:call:stop:{reply_id}", "1", ex=REPLY_KEYS_SECONDS))
    wake(reply_id)


def stop_requested(reply_id):
    return bool(_quietly("asking for a stop", lambda r: r.get(
        f"loore:call:stop:{reply_id}")))


def set_outcome(reply_id, user_id, outcome):
    """Why *user_id*'s *reply_id* is about to be gone: "listening",
    "until_stop" (they asked Loore to only listen) or "removed"."""
    _quietly("writing an outcome", lambda r: r.set(
        f"loore:call:outcome:{reply_id}", f"{int(user_id)}:{outcome}",
        ex=REPLY_KEYS_SECONDS))


def outcome_of(reply_id, user_id):
    """The outcome of a reply of *user_id*'s that is gone; None for one
    that is not, or that was another account's."""
    owner, _, outcome = (_quietly("reading an outcome", lambda r: _s(r.get(
        f"loore:call:outcome:{reply_id}"))) or "").partition(":")
    return outcome if owner == str(int(user_id)) and outcome else None


def remember_place(reply_id, user_id, place_id):
    """The closing turn *reply_id* of *user_id* is about to be gone: a page
    that was told of it goes on under *place_id*."""
    _quietly("remembering a place", lambda r: r.set(
        f"loore:call:place:{reply_id}", f"{int(user_id)}:{int(place_id)}",
        ex=LINK_SECONDS))


def place_of_gone(reply_id, user_id):
    """The place remember_place kept for *user_id*, or None."""
    owner, _, place = (_quietly("asking for a place", lambda r: _s(r.get(
        f"loore:call:place:{reply_id}"))) or "").partition(":")
    return int(place) if owner == str(int(user_id)) and place else None


def promise_change(reply_id):
    """The reply *reply_id* says that Loore prepares a change of the
    person's lists when they press Stop: Stop then asks for that reply
    also when nothing new was said."""
    _quietly("noting a promise", lambda r: r.set(
        f"loore:call:promised:{reply_id}", "1", ex=CALL_MAX_SECONDS))


def is_promised(reply_id):
    return bool(_quietly("asking for a promise", lambda r: r.get(
        f"loore:call:promised:{reply_id}")))


# ── The recording that runs along ────────────────────────────────────────
# While a call goes on, the page's usual recorder saves the sound every 15
# seconds, as in any recording (routes/drafts, ``store_only``). Which entry
# the sound belongs to is kept here, so that the recording, when it is what
# is left (the page closed, live stopped working, Loore was asked to only
# listen), goes on with that entry instead of making a second one. Longer
# than a call: an interrupted recording can be continued days later. When
# it is not known any more, the recording becomes an entry of its own, as
# every recording does.
LINK_SECONDS = 14 * 24 * 3600


# INTRODUCED HEURISTIC: a recording and the call it runs along with begin in
# one press; the two requests are never further apart than this.
SAME_PRESS_SECONDS = 60


def _may_link(session_id, call):
    """A recording belongs to one call and a call has one recording, from
    their common start: nothing recorded later is said to be part of an
    earlier conversation."""
    from backend.models import Draft
    linked = linked_entry(session_id, call.user_id)
    state = CallState(call)
    known = state.get("session")
    if linked is not None or known:
        return (known in (None, "", session_id)
                and (linked is None or linked[0].id == call.id)
                and (linked is not None or known == session_id))
    began = db.session.query(Draft.created_at).filter_by(
        session_id=session_id, user_id=call.user_id,
        streaming_status="recording").scalar()
    if began is None or abs(
            (began - call.started).total_seconds()) > SAME_PRESS_SECONDS:
        return False
    state.put(session=session_id)
    return True


def claim_recording(session_id, call):
    """A turn is about to write an entry: the recording *session_id* that
    began with *call* is known to be the call's from now on, so that its
    own Stop, should the page send that too, goes on with this entry
    instead of making a second one (take_rest). False when that Stop was
    first, and nothing of the call is known to the recording: it has all
    the words."""
    if linked_entry(session_id, call.user_id) is not None:
        return True
    link_recording(session_id, call, None)
    if linked_entry(session_id, call.user_id) is not None:
        return True
    from backend.models import Draft, NodeTranscriptChunk
    status = db.session.query(Draft.streaming_status).filter_by(
        session_id=session_id, user_id=call.user_id).scalar()
    if status is not None:
        return status == "recording"
    # Its row goes when the page was told of the entry it became.
    return NodeTranscriptChunk.query.join(
        Node, Node.id == NodeTranscriptChunk.node_id).filter(
        NodeTranscriptChunk.session_id == session_id,
        Node.user_id == call.user_id).first() is None


def link_recording(session_id, call, entry_id):
    """The sound of recording *session_id* (what of it is not let go of)
    was said in *entry_id*; None: in no entry yet. Only for the recording
    that began with *call*."""
    if not _may_link(session_id, call):
        return
    key = f"loore:call:recording:{session_id}"
    started = int(call.started.replace(tzinfo=timezone.utc).timestamp())
    _quietly("linking a recording", lambda r: r.set(
        key, json.dumps([call.id, call.user_id, started, call.root,
                         entry_id]), ex=LINK_SECONDS))


def take_rest(session_id, user_id):
    """Stop of the recording *session_id*, which goes on after live was
    over: (Call, entry id or None) of the conversation it is the rest of,
    or None when it is a recording of its own. The call then takes no turn
    any more. None also when the page's own Stop has brought its answer
    into the thread (stop_answer): one of the two is carried out, whichever
    is first, and the other finds what it did."""
    linked = linked_entry(session_id, user_id)
    if linked is None:
        return None
    state, mine = CallState(linked[0]), f"rec:{session_id}"
    if state.get("final") == mine:
        return linked

    def take():
        if stop_answer(linked[0]) is not None:
            return None
        state.put(final=mine)
        # As it is now: a turn may have been written while this waited.
        return linked_entry(session_id, user_id)
    try:
        # A turn that is being written is waited for. The lock of a server
        # that was stopped in the middle ends by itself.
        with one_at_a_time(user_id, LOCK_SECONDS + LOCK_WAIT_SECONDS):
            return take()
    except CallBusy:
        return take()


def stop_answer(call):
    """What the final turn of *call* brought into the thread: its answer
    (``entry_id``, ``reply_id``, or the refusal's text), or None: there was
    none, or it was stopped before there was a reply."""
    state = CallState(call)
    key = state.get("final")
    if not key or key.startswith("rec:"):
        return None
    body, _ = state.answer(key) or ({}, None)
    if body.get("reply_id") or (body.get("entry_id") and (
            body.get("error") or body.get("closing"))):
        return body
    # The server was stopped before it noted its answer.
    from backend.utils.live_call_turns import call_entry, reply_under
    known = state.get(f"e:{key}")
    entry = call_entry(int(known), call) if known else None
    reply_id = reply_under(entry, call, final=True) if entry else None
    return ({"entry_id": entry.id, "reply_id": reply_id}
            if reply_id is not None else None)


def linked_entry(session_id, user_id):
    """(Call, entry id or None) of a recording of *user_id*'s that runs or
    ran along with a call, or None."""
    raw = _quietly("reading a recording's entry", lambda r: _s(r.get(
        f"loore:call:recording:{session_id}")))
    if not raw:
        return None
    call_id, owner, started, root, entry_id = json.loads(raw)
    if owner != user_id:
        return None
    return Call(call_id, owner, datetime.fromtimestamp(started, timezone.utc)
                .replace(tzinfo=None), root), entry_id


def wake(reply_id):
    """Something about *reply_id* is new in the database: its stream looks
    at once instead of at its next look. Says nothing about what."""
    _quietly("waking a stream", lambda r: r.publish(
        f"loore:call:wake:{reply_id}", "1"))


class WakeUps:
    """The wake-ups of one reply, for its stream. Opened before the first
    look at the database, so none is missed in between."""

    def __init__(self, reply_id):
        self._pubsub = None

        def subscribe(r):
            pubsub = r.pubsub(ignore_subscribe_messages=True)
            pubsub.subscribe(f"loore:call:wake:{reply_id}")
            return pubsub
        self._pubsub = _quietly("subscribing to a reply", subscribe)

    def wait(self, longest, without=0.15):
        """Return at the next wake-up, after *longest* seconds at most
        (*without* seconds where there is no Redis)."""
        if self._pubsub is None:
            time.sleep(min(longest, without))
            return
        try:
            deadline = time.monotonic() + longest
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    return
                if self._pubsub.get_message(timeout=left) is not None:
                    # Several at once are one look.
                    while self._pubsub.get_message(timeout=0) is not None:
                        pass
                    return
        except Exception as e:  # noqa: BLE001 - short looks instead
            logger.warning("Live call: wake-ups lost (%s)", type(e).__name__)
            self.close()

    def close(self):
        pubsub, self._pubsub = self._pubsub, None
        if pubsub is not None:
            try:
                pubsub.close()
            except Exception:  # noqa: BLE001 - it is over anyway
                pass


# ── The transcription secret and its cost ────────────────────────────────

class SecretRefused(Exception):
    """The account's secrets of this hour are used up (MAX_SECRETS, or
    MAX_UNREPORTED_SECRETS nothing was reported on). ``wait``: the seconds
    until there can be another."""

    def __init__(self, wait):
        super().__init__("too many transcription secrets")
        self.wait = max(1, int(wait))


class SecretUnavailable(Exception):
    """OpenAI gave none (or there is no key, or no count of them)."""


def _count_secret(call, now=None):
    """Count one more secret, for *call*. Raises SecretRefused past the
    limits: a refused one counts too, as nothing is given for it. Without
    Redis no secret is given: it could not be counted, and no reply could
    run either."""
    now = time.time() if now is None else now
    every = f"loore:call:secrets:{int(call.user_id)}"
    unreported = f"loore:call:unreported:{int(call.user_id)}"
    member = f"{call.id}:{uuid.uuid4().hex}"

    def count(r):
        pipe = r.pipeline()
        for key in (every, unreported):
            pipe.zremrangebyscore(key, "-inf", now - SECRETS_WINDOW_SECONDS)
            pipe.zrange(key, 0, -1, withscores=True)
        found = pipe.execute()
        return [score for _, score in found[1]], [
            score for _, score in found[3]]
    counted = _quietly("counting secrets", count)
    if counted is None:
        raise SecretUnavailable()
    # Room again when the oldest one too many has passed out of the hour.
    waits = [times[-most] + SECRETS_WINDOW_SECONDS - now
             for times, most in zip(counted, (MAX_SECRETS,
                                              MAX_UNREPORTED_SECRETS))
             if len(times) >= most]
    if waits:
        raise SecretRefused(max(waits))

    def add(r):
        pipe = r.pipeline()
        for key in (every, unreported):
            pipe.zadd(key, {member: now})
            pipe.expire(key, SECRETS_WINDOW_SECONDS)
        pipe.execute()
        return True
    if not _quietly("counting a secret", add):
        raise SecretUnavailable()


def call_reported(call):
    """The page of *call* told of some use of it (seconds of sound, words,
    or a recording that arrived): the secrets it was given count as
    reported on. An end with nothing in it does not."""
    key = f"loore:call:unreported:{int(call.user_id)}"

    def forget(r):
        mine = [m for m in map(_s, r.zrange(key, 0, -1))
                if m.startswith(f"{call.id}:")]
        if mine:
            r.zrem(key, *mine)
    _quietly("marking a call as reported", forget)


def hint_languages(accepted):
    """The languages of the person's browser (Accept-Language, best first)
    as the transcription takes them. Only a hint: speech in another
    language is written down all the same, but without one a short or cut
    word can come back in the wrong language or script."""
    found = []
    for tag in accepted:
        code = str(tag).split("-")[0].lower()
        code = {"nb": "no", "nn": "no", "iw": "he"}.get(code, code)
        if code in HINT_LANGUAGES and code not in found:
            found.append(code)
    return found[:MAX_HINT_LANGUAGES]


def transcription_session(model, languages=()):
    """The session a secret is made for: the page sends 24 kHz mono
    16-bit sound and says itself where an utterance ends."""
    transcription = {"model": model}
    if languages:
        transcription["languages"] = list(languages)
    return {"type": "transcription", "audio": {"input": {
        "format": {"type": "audio/pcm", "rate": 24000},
        "transcription": transcription,
        "turn_detection": None,
        "noise_reduction": {"type": "far_field"}}}}


def new_secret(call, languages=()):
    """{value, expires_at, url, model}: what the page of *call* needs to
    connect to the live transcription. *languages*: hint_languages. The secret is for the signed-in
    person only and is never logged or stored. SECRET_LEAST_SECONDS are
    charged for it at once. Asked for under the account's lock
    (one_at_a_time), so two at the same moment are counted one after the
    other. Commits."""
    from backend.utils.api_keys import get_openai_chat_key
    from backend.utils.safety_identifier import openai_safety_identifier
    api_key = get_openai_chat_key(current_app.config)
    if not api_key:
        raise SecretUnavailable()
    _count_secret(call)
    model = current_app.config["LIVE_CALL_TRANSCRIBE_MODEL"]

    def ask(hint):
        return httpx.post(
            SECRETS_URL, timeout=10.0,
            headers={"Authorization": f"Bearer {api_key}",
                     "OpenAI-Safety-Identifier":
                         openai_safety_identifier(call.user_id)},
            json={"expires_after": {"anchor": "created_at",
                                    "seconds": SECRET_LIFETIME_SECONDS},
                  "session": transcription_session(model, hint)})
    try:
        answer = ask(languages)
        if answer.status_code == 400 and languages:
            # A language that is not taken any more is no reason for no call.
            logger.warning("Live call: a secret without the language hint")
            answer = ask(())
        if answer.status_code != 200:
            # The status only: a body could name the key or the account.
            logger.error("Live call: no transcription secret (HTTP %s)",
                         answer.status_code)
            raise SecretUnavailable()
        body = answer.json()
        secret = {"value": body["value"], "expires_at": body["expires_at"],
                  "url": TRANSCRIPTION_URL, "model": model}
    except SecretUnavailable:
        raise
    except Exception as e:  # noqa: BLE001 - never the exception's text
        logger.error("Live call: no transcription secret (%s)",
                     type(e).__name__)
        raise SecretUnavailable() from None
    _transcription_row(call, SECRET_LEAST_SECONDS)
    db.session.commit()
    CallState(call).add_seconds(SECRET_LEAST_SECONDS)
    return secret


def cost_ref(call):
    """What the live transcription's cost rows of *call* name it by: with
    their times, how long it lasted (utils/reflection_live)."""
    return f"call:{call.id}"


def _transcription_row(call, seconds):
    from backend.utils.cost import calculate_audio_cost_microdollars
    model = current_app.config["LIVE_CALL_TRANSCRIBE_MODEL"]
    db.session.add(APICostLog(
        user_id=call.user_id, model_id=model, request_type="transcription",
        request_ref=cost_ref(call),
        audio_duration_seconds=seconds,
        cost_microdollars=calculate_audio_cost_microdollars(model, seconds)))


def charge_transcription(call, seconds, new_chars=0):
    """The cost row for *seconds* of sound sent to the live transcription,
    as the page reports them; at least what *new_chars* characters of
    speech take. What the call's secrets were charged for already is used
    up first. The caller commits, and holds the account's lock."""
    try:
        seconds = float(seconds or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    if not 0 <= seconds <= MAX_REPORTED_SECONDS:   # also NaN
        seconds = MAX_REPORTED_SECONDS if seconds > 0 else 0.0
    seconds = max(seconds, max(0, new_chars) / MAX_SPOKEN_CHARS_PER_SECOND)
    if seconds <= 0:
        if call.root is not None:
            # How long the call has lasted is counted from these rows.
            _transcription_row(call, 0)
        return
    call_reported(call)
    state = CallState(call)
    paid = min(state.seconds(), seconds)
    if paid:
        state.add_seconds(-paid)
    if seconds > paid or call.root is not None:
        _transcription_row(call, max(0.0, seconds - paid))


# ── The data key of a call ───────────────────────────────────────────────
# Everything one call writes is encrypted under one data key: the key
# service is asked once per call and process, not for each entry, reply and
# part of the speech (50 to 100 ms each time, on the way to the first
# sound). A fresh nonce per value, as for an import's entries.
_keys = OrderedDict()
MAX_KEYS = 200


def call_key(call):
    """The (key, wrapped key) pair of *call* in this process, or None with
    encryption off."""
    from backend.utils.encryption import new_dek
    if call.id in _keys:
        _keys.move_to_end(call.id)
        return _keys[call.id]
    pair = new_dek()
    if pair is not None:
        _keys[call.id] = pair
        while len(_keys) > MAX_KEYS:
            _keys.popitem(last=False)
    return pair


# ── A call's reply: finding, stopping, removing ──────────────────────────
# The mark on every reply a call started (a "_" entry of the reply's tool
# record, which no page shows): the call's id. Only such a reply can be
# stopped, followed or removed by a call's routes.
CALL_MARKER = "_call"


def call_of_reply(node):
    """The id of the call that started the AI reply *node*, or None."""
    from backend.utils.tool_meta import get_tool_meta_entry
    if node is None or node.node_type != "llm":
        return None
    return (get_tool_meta_entry(node, CALL_MARKER) or {}).get("call")


def is_call_reply(node, user_id):
    return (node is not None and node.human_owner_id == user_id
            and call_of_reply(node) is not None)


def lock_reply(reply_id, user_id):
    """The nodes of the reply that starts at *reply_id*, locked, from the
    first to the last (a step that looked something up is followed by the
    node that goes on from it): only AI replies that *user_id* asked for.
    [] when it is not one, or is deleted."""
    from backend.utils.node_deletion import lock_node
    nodes, seen = [], set()
    next_id = reply_id
    while next_id is not None and next_id not in seen:
        seen.add(next_id)
        node = lock_node(next_id)
        if (node is None or node.node_type != "llm"
                or node.human_owner_id != user_id
                or node.deleted_at is not None):
            break
        nodes.append(node)
        next_id = node.continuation_node_id
    return nodes


def reply_nodes(reply_id, user_id):
    """The same nodes without a lock, for reading."""
    nodes, seen = [], set()
    next_id = reply_id
    while next_id is not None and next_id not in seen:
        seen.add(next_id)
        node = db.session.get(Node, next_id)
        if (node is None or node.node_type != "llm"
                or node.human_owner_id != user_id
                or node.deleted_at is not None):
            break
        nodes.append(node)
        next_id = node.continuation_node_id
    return nodes


def _others_under(nodes):
    """Whether anything but the reply's own steps is under *nodes*."""
    ids = [n.id for n in nodes]
    return db.session.query(Node.id).filter(
        Node.parent_id.in_(ids), Node.id.notin_(ids)).first() is not None


def _still_worked_on(node):
    """Whether the reply task has not finished with *node* yet: it is
    being written, or being spoken."""
    return (node.llm_task_status in RUNNING or node.tts_task_status in RUNNING)


def _mark_removed(node, now):
    node.deleted_at = now
    node.pinned_at = None
    node.streaming_content = None
    if node.llm_task_status != "failed":
        # Also one that was finished: nobody heard it, and the entry may
        # have another (utils/free_period counts replies by this).
        node.llm_task_status = "cancelled"


def remove_reply(reply_id, user_id):
    """Stop and remove a reply the call has started and that has nothing
    under it. True when it is gone (or was already), False when it has to
    stay. The rows are marked deleted at once; what is left of them (rows,
    sound files) goes with the task that is still writing or speaking the
    reply, or here when there is none any more. A worker that dies in
    between leaves deleted rows, which the daily clean-up removes."""
    nodes = lock_reply(reply_id, user_id)
    if not nodes:
        db.session.rollback()
        node = db.session.get(Node, reply_id)
        return node is None or node.deleted_at is not None
    if _others_under(nodes):
        db.session.rollback()
        return False
    working = any(_still_worked_on(n) for n in nodes)
    ids = [n.id for n in nodes]
    now = datetime.utcnow()
    for node in nodes:
        _mark_removed(node, now)
    set_outcome(reply_id, user_id, "removed")
    db.session.commit()
    request_stop(reply_id)
    if not working:
        purge_removed(ids)
    return True


def purge_removed(node_ids):
    """Delete the rows and the sound files of removed replies of a call,
    the last step first. A node that is not marked deleted, or that has
    something under it, is left alone."""
    from backend.tasks.node_cleanup import _full_purge
    for node_id in reversed(list(node_ids)):
        try:
            node = db.session.get(Node, node_id, with_for_update=True,
                                  populate_existing=True)
            if (node is None or node.deleted_at is None
                    or node.node_type != "llm"
                    or db.session.query(Node.id).filter_by(
                        parent_id=node_id).first() is not None):
                db.session.rollback()
                continue
            _full_purge(node)
            db.session.commit()
        except Exception:  # noqa: BLE001 - the daily clean-up gets it
            db.session.rollback()
            logger.exception("Live call: removed reply %s not purged",
                             node_id)


# Between the texts of a reply's steps, in what the page is sent and in
# what it counts the characters heard of.
STEP_GAP = "\n\n"


def step_text(node):
    """What is written of *node* so far."""
    if node.llm_task_status in RUNNING:
        return (node.get_streaming_content() or "").strip()
    if node.llm_task_status != "completed":
        return ""
    return (node.get_content() or "").strip()


def reply_text(texts):
    """The text of a whole reply from its steps' texts: what the page is
    sent, and what the characters heard are counted in."""
    return STEP_GAP.join(t for t in texts if t)


# What a reply's node holds until it is written (llm_nodes
# .create_llm_placeholder, and the task's next step).
PENDING_REPLY = "[LLM response generation pending...]"


def _never_written(node):
    """Whether *node* failed, or was cancelled, before it had words of its
    own: it holds PENDING_REPLY, which the model would read as its own
    words on every later turn."""
    return (node.llm_task_status in ("failed", "cancelled")
            and (node.get_content() or "").strip() in ("", PENDING_REPLY))


def last_said(nodes):
    """The node of the reply *nodes* that the next words go under: its last
    step with words, or the one still being written. None when nothing of
    it was ever written."""
    return next((n for n in reversed(nodes) if not _never_written(n)), None)


def place_after(nodes):
    """The id of the place the conversation goes on from after the reply
    *nodes*: ``last_said``, else the entry it was to answer."""
    said = last_said(nodes)
    return said.id if said is not None else nodes[0].parent_id


def stop_reply(reply_id, user_id, heard, ended=False):
    """The person spoke over the reply: it ends where it is. What is
    written stays, with the place they began to speak at (*heard*:
    characters of the reply's text as the page was sent it); a step with
    nothing written goes. The model's stream and the speech stop within
    about 0.3 s (request_stop). *ended*: not their voice stopped it, which
    the line people read says (utils/interrupted).

    Returns the id of the node the conversation goes on from: the reply's
    last step with words, or the entry it answered when nothing of it is
    left. None when *reply_id* is no reply of this person."""
    nodes = lock_reply(reply_id, user_id)
    if not nodes:
        db.session.rollback()
        node = db.session.get(Node, reply_id)
        if (node is not None and node.node_type == "llm"
                and node.human_owner_id == user_id):
            # Removed already: the conversation goes on from its entry.
            return node.parent_id
        return None
    working = any(_still_worked_on(n) for n in nodes)
    texts = [step_text(n) for n in nodes]
    last = nodes[-1]
    cut = last.llm_task_status in RUNNING
    removed = []
    if cut and not texts[-1]:
        # The next words came before this stop (the page sends a stop that
        # failed once more) and stand under the step that has no words:
        # they go where the stop would have sent them.
        moved = db.session.query(Node.id).filter(
            Node.parent_id == last.id, Node.human_owner_id == user_id).all()
        for (child,) in moved:
            quiet_update(child, parent_id=(
                nodes[-2].id if len(nodes) > 1 else last.parent_id))
        if _others_under([last]):
            # It stays, without words (as in CallReply._nothing_said).
            cut = False
            last.streaming_content = None
            last.llm_task_status = "cancelled"
        else:
            _mark_removed(last, datetime.utcnow())
            if not moved:
                removed = [last.id]
                set_outcome(last.id, user_id, "removed")
            # Else the task that answers those words may have read this
            # row and would fail without it: the daily clean-up takes it.
            nodes, texts = nodes[:-1], texts[:-1]
            if nodes:
                nodes[-1].continuation_node_id = None
    elif cut:
        from backend.utils.tokens import approximate_token_count
        last.set_content(texts[-1])
        last.token_count = approximate_token_count(texts[-1])
        last.streaming_content = None
        last.llm_task_status = "completed"
        last.llm_task_progress = 100
    place = 0
    for node, text in zip(nodes, texts):
        if not text:
            continue
        value = heard_value(text, max(0, heard - place),
                            cut=cut and node is last)
        place += len(text) + len(STEP_GAP)
        if value is not None:
            node.heard_chars = value
            if ended:
                mark_stopped(node)
            if node is not nodes[-1]:
                # They never heard of the steps after it either.
                for later in nodes[nodes.index(node) + 1:]:
                    later.heard_chars = 0
            break
    tip = place_after(nodes) if nodes else last.parent_id
    db.session.commit()
    request_stop(reply_id)
    if not working:
        purge_removed(removed)
    return tip


def drop_speech(node_id):
    """An interrupted reply whose sound was never finished keeps none of
    it: its parts go, and the reply can be read aloud as any other later.
    Called by the speech thread once it has stopped. updated_at stays: the
    model reads it as the reply's time."""
    from backend.utils.audio_storage import (
        AUDIO_STORAGE_ROOT, delete_files, media_rel_path)
    urls = [u for (u,) in db.session.query(TTSChunk.audio_url).filter_by(
        node_id=node_id)]
    TTSChunk.query.filter_by(node_id=node_id).delete(
        synchronize_session=False)
    quiet_update(node_id, tts_task_status=None, tts_task_id=None,
                 tts_task_progress=0, audio_tts_url=None)
    db.session.commit()
    paths = []
    for url in urls:
        rel = media_rel_path(url)
        if rel:
            paths += [AUDIO_STORAGE_ROOT / rel,
                      AUDIO_STORAGE_ROOT / (rel + ".enc")]
    delete_files(paths)


def quiet_update(node_id, **values):
    """Set columns of a node without moving its updated_at, which the
    model reads as the message's time: a later turn must send the same
    bytes for it (prompt cache). The caller commits."""
    db.session.execute(
        update(Node).where(Node.id == node_id).values(
            updated_at=Node.updated_at, **values)
        .execution_options(synchronize_session=False))
    cached = db.session.identity_map.get(
        db.session.identity_key(Node, node_id))
    if cached is not None:
        db.session.expire(cached)


# ── Entries ──────────────────────────────────────────────────────────────

def _plain_words(text):
    return " ".join((text or "").split())


def _digest(entry_id, text):
    """A mark of *text* that says nothing about it to whoever reads Redis
    without the server's secret."""
    return hmac.new(
        str(current_app.config["SECRET_KEY"]).encode(),
        f"live-call-words:{entry_id}:{(text or '').strip()}".encode(),
        hashlib.sha256).hexdigest()


def remember_words(entry_id, text, said=None):
    """The call is about to write *text* into its entry. *said*: what the
    person said in it so far as the call knows it, where that is not
    *text* (they edited the entry)."""
    marks = ":".join((_digest(entry_id, text),
                      _digest(entry_id, text if said is None else said)))
    _quietly("marking an entry's words", lambda r: r.set(
        f"loore:call:words:{entry_id}", marks, ex=CALL_MAX_SECONDS))


def _remembered(entry_id):
    """(mark of the text the call wrote last, mark of what was said), or
    None when that is not known (Redis was out of reach)."""
    marks = _quietly("reading an entry's words", lambda r: _s(r.get(
        f"loore:call:words:{entry_id}")))
    return tuple(marks.split(":")) if marks else None


def was_said(entry, text):
    """Whether *text* is what the call last knew as said in *entry*."""
    marks = _remembered(entry.id)
    return marks is not None and marks[1] == _digest(entry.id, text)


def _spoken(text):
    """*text*, "" for what an entry holds until its recording has words."""
    from backend.utils.recording_ai_usage import PLACEHOLDER_CONTENTS
    text = (text or "").strip()
    return "" if text in PLACEHOLDER_CONTENTS else text


def _keep_version(entry, text):
    version = NodeVersion(node_id=entry.id)
    version.set_content(text)
    db.session.add(version)


def words_now(entry, heard, join=False):
    """The text of *entry* now that *heard* is what the person has said in
    it so far, by the page or a transcript. The caller holds the row and
    writes the text.

    - They edited the entry in another window: their text stays as it is,
      and only what was said since follows it. What was said is kept as an
      earlier version: the next time only what comes after it is new.
    - *join* (the words come from a recording, in part or whole), or when
      it is not known what the call wrote last: joined with what the entry
      says (live_call_text.joined_words).
    - Else *heard*.

    Words of the entry that are not in the new text are kept as an earlier
    version of it, as an edit keeps them."""
    from backend.utils.live_call_text import joined_words, new_words
    old, heard = entry.get_content() or "", (heard or "").strip()
    marks = _remembered(entry.id)
    if marks is not None and (marks[0] != marks[1]
                              or marks[0] != _digest(entry.id, old)):
        if not _spoken(heard):
            return old
        before = next(
            (text for text in (v.get_content() for v in NodeVersion.query
                               .filter_by(node_id=entry.id)
                               .order_by(NodeVersion.id.desc()))
             if _digest(entry.id, text) == marks[1]), old)
        new = new_words(_spoken(before), heard)
        text = _after(old, new) if new else old
        if marks[1] != _digest(entry.id, heard):
            _keep_version(entry, heard)
        remember_words(entry.id, text, said=heard)
        return text
    text = heard
    if join or marks is None:
        text = joined_words(_spoken(old), _spoken(heard)) or heard or old
    if _spoken(old) and _plain_words(old) not in _plain_words(text):
        _keep_version(entry, old)
    remember_words(entry.id, text)
    return text


def _after(text, more):
    """*more* after *text*, on a new line where *text* has lines."""
    text = text.rstrip()
    return f"{text}{chr(10) * 2 if chr(10) in text else ' '}{more}".strip()


def replace_text(entry, heard, dek=None, join=False):
    """The person went on speaking: *entry* holds what they have said
    (``words_now``). Returns its earlier text."""
    from backend.utils.tokens import approximate_token_count
    old = entry.get_content() or ""
    text = words_now(entry, heard, join)
    if text != old:
        entry.set_content(carried(entry.get_raw_content(), text), dek=dek)
        entry.token_count = approximate_token_count(text)
    return old


def heard_words(entry, transcript):
    """The text of a call's *entry* now that its recording was transcribed
    (tasks/transcription, ``keep_words``). The caller holds the row and
    writes the text."""
    return words_now(entry, transcript, join=True)


def alive_place(node_id, user_id):
    """The node the next words go under when the page names *node_id*:

    - that node, or for a reply its last step with words;
    - its nearest living ancestor when it is gone (a reply that was
      removed, an entry deleted in another window), or a reply that failed
      before it had a word;
    - what the closing turn of a conversation stood under, when that had
      nothing to say and is gone without a row.

    Only in the person's own thread. Returns (node or None, known):
    *known* False when there is no such node of theirs, None with True
    when nothing of the thread is left."""
    from backend.utils.node_split import split_chain_tip
    node = db.session.get(Node, node_id)
    if node is None:
        place = place_of_gone(node_id, user_id)
        node = db.session.get(Node, place) if place else None
    if node is None or node.human_owner_id != user_id:
        return None, False
    steps = 0
    while node is not None and node.deleted_at is not None:
        node = (db.session.get(Node, node.parent_id)
                if node.parent_id is not None else None)
        steps += 1
        if node is not None and node.human_owner_id != user_id:
            return None, True
        if steps > 10_000:
            return None, True
    if node is None:
        return None, True
    if node.node_type == "llm":
        nodes = reply_nodes(node.id, user_id) or [node]
        said = last_said(nodes)
        if said is None and node.parent_id is not None:
            said = alive_place(node.parent_id, user_id)[0]
        return said or nodes[-1], True
    return split_chain_tip(node) or node, True
