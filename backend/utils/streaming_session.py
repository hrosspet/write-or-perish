"""Liveness of a streaming recording session (#320).

A Draft with ``streaming_status == 'recording'`` is either being recorded
right now by some tab, or was left behind (page reload, crash, SPA
navigation) and is waiting to be recovered. Only the second kind may be
handed to another view: a second tab that recovers a live session
auto-completes it, the recording tab's SSE then reports ``all_complete``
and the half-spoken turn is sent to the LLM while the recorder keeps
uploading into a dead session.

The recording tab proves it is still there in three ways. The first two
stamp ``Draft.streaming_heartbeat_at``:

- every accepted audio chunk (every 15 s while recording),
- the transcription SSE stream: on connect, and on each heartbeat (every
  ~15 s while the stream is open). The stream stays open while the
  recording is paused, and
- a word from its app, POST /streaming/<id>/alive (#752): the recording is
  only paused, or its audio is still on its way. It holds for ALIVE_FOR
  (``Draft.streaming_alive_until``), so the app asks once a minute and may
  miss two; a phone about to suspend the app says so once.

The last two need no audio, so they hold a recording only for
ALIVE_WITHOUT_AUDIO after its last audio (``Draft.streaming_audio_at``):
a recording that is paused stays its device's, and one that is forgotten
is offered again. And they don't decide for the person: once the audio is
older than LIVE_SESSION_WINDOW_SEC, the lists of another device name the
recording as open elsewhere, and "Continue here" takes it over
(quiet_clause, recording_device.claim_session).

The tab clears the stamps when it abandons the session (pagehide beacon,
unmount or cancel mid-recording), which makes a reload offer recovery at
once instead of after the window below.

A client that vanishes without closing its socket (laptop lid closed,
network dropped) is different: the server's heartbeat writes keep
succeeding into the socket buffer until TCP gives up on the connection,
roughly 15 minutes with Linux defaults, and the session stays live until
then. Nothing is lost; the session is recoverable after that. A tab
crash or a killed app closes the socket and falls back to the window.
"""
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import Draft

# A 'recording' session stamped within this many seconds is live.
# Three times the 15 s chunk / SSE heartbeat interval, the same margin
# the client uses before it calls its own SSE stream stale. A heuristic:
# it trades how long a crashed tab's session stays hidden from recovery
# against how many missed stamps a live tab survives.
LIVE_SESSION_WINDOW_SEC = 45

# INTRODUCED HEURISTICS (#752). An app that holds a paused recording says so
# every ALIVE_AGAIN_IN_SEC (a minute is what a page in the background can
# keep to, and it is one small request), and each word holds for ALIVE_FOR,
# so two may get lost. A phone that suspends the app says it once
# (keep_alive, asleep).
ALIVE_FOR = timedelta(minutes=3)
ALIVE_AGAIN_IN_SEC = 60
# How long signs of life without audio hold a recording: longer than a
# pause anybody means to end, short enough that a recording forgotten in
# the background is offered again the same day.
ALIVE_WITHOUT_AUDIO = timedelta(hours=3)


def _cutoff(now=None):
    return (now or datetime.utcnow()) - timedelta(
        seconds=LIVE_SESSION_WINDOW_SEC)


def session_is_live(draft, now=None):
    """True while a tab is recording this session, or holds it paused."""
    now = now or datetime.utcnow()
    if (draft.streaming_status != "recording"
            or draft.streaming_heartbeat_at is None
            or _silent_too_long(draft, now)):
        return False
    return (draft.streaming_heartbeat_at >= _cutoff(now)
            or (draft.streaming_alive_until is not None
                and draft.streaming_alive_until >= now))


def _silent_too_long(draft, now):
    return (draft.streaming_audio_at is not None
            and draft.streaming_audio_at < now - ALIVE_WITHOUT_AUDIO)


def not_live_clause(now=None):
    """SQL filter keeping every Draft except live recording sessions
    (session_is_live). Never NULL, so its negation finds the live ones."""
    now = now or datetime.utcnow()
    return db.or_(
        Draft.session_id.is_(None),
        Draft.streaming_status.is_(None),
        Draft.streaming_status != "recording",
        Draft.streaming_heartbeat_at.is_(None),
        db.and_(Draft.streaming_audio_at.isnot(None),
                Draft.streaming_audio_at < now - ALIVE_WITHOUT_AUDIO),
        db.and_(Draft.streaming_heartbeat_at < _cutoff(now),
                db.or_(Draft.streaming_alive_until.is_(None),
                       Draft.streaming_alive_until < now)),
    )


def session_is_quiet(draft, now=None):
    """Whether the writer's last audio is older than the liveness window: the
    recording is paused, or its audio does not get through. A person may
    then go on with it on another device, whatever its first device says.
    Not known (a recording started before this was kept): False."""
    return (draft.streaming_audio_at is not None
            and draft.streaming_audio_at < _cutoff(now))


def quiet_clause(now=None):
    """SQL: a live recording that is quiet (session_is_quiet), so the lists
    of another device may name it as open elsewhere."""
    now = now or datetime.utcnow()
    return db.and_(
        Draft.session_id.isnot(None),
        Draft.streaming_status == "recording",
        Draft.streaming_heartbeat_at.isnot(None),
        Draft.streaming_audio_at >= now - ALIVE_WITHOUT_AUDIO,
        Draft.streaming_audio_at < _cutoff(now),
        db.or_(Draft.streaming_heartbeat_at >= _cutoff(now),
               Draft.streaming_alive_until >= now),
    )


def keep_alive(draft, resumed=False, asleep=False, now=None):
    """The writer's app says it still holds the recording (paused, or its
    audio on its way). For how many seconds that counts, at most until
    ALIVE_WITHOUT_AUDIO after the last audio; 0 when it doesn't.

    *resumed*: the person pressed Resume, so audio is on its way, and the
    recording is live again also when it was released. Without it a released
    recording stays released, as in stamp_session_alive. *asleep*: the phone
    is about to suspend the app, which can't ask again before it is opened;
    the word then counts for as long as one may. The caller commits;
    ``updated_at`` stays."""
    now = now or datetime.utcnow()
    values = {Draft.updated_at: Draft.updated_at}
    query = Draft.query.filter(Draft.id == draft.id,
                               Draft.streaming_status == "recording")
    until = now + ALIVE_FOR
    if resumed:
        values[Draft.streaming_heartbeat_at] = now
        values[Draft.streaming_audio_at] = now
    elif _silent_too_long(draft, now):
        return 0
    else:
        query = query.filter(Draft.streaming_heartbeat_at.isnot(None))
    if asleep:
        said = now if resumed else draft.streaming_audio_at or now
        until = said + ALIVE_WITHOUT_AUDIO
    values[Draft.streaming_alive_until] = until
    held = query.update(values, synchronize_session=False)
    return int((until - now).total_seconds()) if held else 0


def stamp_session_alive(session_id, only_if_unreleased=False, now=None,
                        audio=False):
    """Record a sign of life from the recording tab; with *audio*, that its
    audio came.

    A Core UPDATE that also sets ``updated_at`` to itself, so the
    column's onupdate does not fire: several routes pick "the most
    recent draft" by ``updated_at``, and a heartbeat is not an edit.

    ``only_if_unreleased`` is for the SSE heartbeat and chunk uploads:
    after the tab released the session (stamp cleared), a stream that has
    not noticed its client left, or an upload still in flight, must not
    make the session live again. Only init and a new SSE connection (the
    tab that resumes the session) stamp unconditionally; so does a claim
    (utils/recording_device, #388), with its own update.
    """
    now = now or datetime.utcnow()
    query = Draft.query.filter(
        Draft.session_id == session_id,
        Draft.streaming_status == "recording",
    )
    if only_if_unreleased:
        query = query.filter(Draft.streaming_heartbeat_at.isnot(None))
    values = {
        Draft.streaming_heartbeat_at: now,
        Draft.updated_at: Draft.updated_at,
    }
    if audio:
        values[Draft.streaming_audio_at] = now
    query.update(values, synchronize_session=False)


def release_session(session_id, user_id):
    """The recording tab left: clear the stamps so the session is
    recoverable now rather than after LIVE_SESSION_WINDOW_SEC."""
    return Draft.query.filter(
        Draft.session_id == session_id,
        Draft.user_id == user_id,
        Draft.streaming_status == "recording",
    ).update(
        {
            Draft.streaming_heartbeat_at: None,
            Draft.streaming_alive_until: None,
            Draft.updated_at: Draft.updated_at,
        },
        synchronize_session=False,
    )


def draft_user_node_id(draft):
    """The user's message node of a finished server-side voice turn (#514).

    The turn's reply hangs under the last node of the user's message, so
    the client can anchor on the message (Glean after a cancel, the next
    recording) without waiting for the reply. None when the draft has no
    reply node.
    """
    if not draft.llm_node_id:
        return None
    from backend.models import Node
    llm_node = db.session.get(Node, draft.llm_node_id)
    return llm_node.parent_id if llm_node else None
