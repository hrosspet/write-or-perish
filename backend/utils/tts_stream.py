"""Speak a voice turn's replies while they are written (#367 part 4).

VoiceTTSStream is one turn's TTS worker: a thread inside the LLM task
(it sees the text as it arrives and knows when it is free, and uses no
second Celery slot). Each LLM node of the turn — the interim step of a
tool round, then its continuation — gets a NodeSpeech in playback order.
The LLM thread feeds it text; the worker takes the next chunk whenever it
is free (sized by SpeechSchedule: the time left before the browser's
queue runs out), synthesizes it and stores a completed TTSChunk row, which
the existing /tts-stream SSE delivers. When a node's text is complete and
the node is committed, its chunks are joined into tts.mp3 exactly as the
batch task does.

Nothing about a node's TTS is written by the LLM thread after it opens
the node ('processing'); from then on the worker owns the tts fields.

A live call's turn (*call*, utils/live_call_reply.CallReply) can be
stopped at any moment: the worker then ends without marking anything (its
part's file goes with it), and the task cleans up (CallReply.clean_up).
"""
import functools
import logging
import os
import pathlib
import threading
import time
from collections import deque
from datetime import datetime

from backend.extensions import db
from backend.models import Node, TTSChunk
from backend.utils.encryption import encrypt_file, encrypt_with_dek
from backend.utils import language_marks, voice_timing
from backend.utils.node_deletion import lock_node
from backend.utils.tts_stream_text import (
    MIN_FIRST_CHUNK_CHARS, ChunkPlanner, SpeechSchedule, SpokenTextProjector)

logger = logging.getLogger(__name__)

# Upper bound on waiting for the worker at the end of a turn: the tail of
# a long reply is minutes of TTS, never this.
FINISH_TIMEOUT_SECS = 30 * 60
# How often the end of a live call's turn looks for a stop, and how long it
# then waits for the worker, which may still be waiting for an answer of
# the speech engine; it ends by itself when that comes.
CALL_FINISH_LOOK_SECS = 0.1
CALL_STOP_JOIN_SECS = 0.3


class NodeDeleted(Exception):
    """The node was deleted while its reply was spoken: its TTS stops.
    Expected (the user deleted it), so it is logged as a warning."""


class SpeechNoLongerAllowed(Exception):
    """AI usage was set to None while the reply was spoken: no further
    part is sent."""


class OpenAITTSAudio:
    """The real audio side: the speech engine TTS_ENGINE names
    (tasks/tts.open_speech_engine, #848) to MP3, pydub for durations and
    the joined file. ``synthesize`` also records what the part cost, as
    it is made (#526): the engine does, for every reading it paid for.
    Swapped for a fake in tests.

    ``before_request`` is for an engine that looks again right before every
    request, also one that is sent once more (tasks/tts, the engines of
    ElevenLabs and Azure). ``about_reply(reply_text, read_node)`` is for one
    that has to know the language (tasks/tts.AzureSpeechEngine): two
    functions, called only when that engine asks. For the others nothing is
    read."""

    before_request = None

    def __init__(self, api_key, user_id=None):
        from backend.tasks.tts import open_speech_engine
        self._engine = open_speech_engine(api_key, user_id)

    @property
    def chosen_voice(self):
        """The voice the person chose, as it was when the turn began: the
        whole turn is read in it (A.259). "" for the server's."""
        return getattr(self._engine, "chosen_voice", "")

    def about_reply(self, reply_text, read_node):
        if hasattr(self._engine, "about_reply"):
            self._engine.about_reply(reply_text, read_node)

    def synthesize(self, text, path, section_end, mark=None):
        if hasattr(self._engine, "before_request"):
            self._engine.before_request = self.before_request
        return self._engine.synthesize(text, path, section_end=section_end,
                                       mark=mark)

    def stop_when(self, stopped):
        """A live call: a part is given up as soon as *stopped*() (raises
        tasks/tts.SpeechStopped; what was received is paid)."""
        self._engine.stop = stopped

    def open(self):
        """A live call: connect before the first part is there to read."""
        self._engine.open()

    def close(self):
        """The turn is over: the engine's connection goes."""
        self._engine.close()

    @staticmethod
    def duration(segment):
        return len(segment) / 1000.0

    @staticmethod
    def join(segments, path):
        # At the rate every stored MP3 keeps (tasks/tts.TTS_MP3_BITRATE):
        # without it the encoder falls to its default for 24 kHz mono,
        # 32 kbps, and a replay of the joined file sounds worse than the
        # parts the first play streamed.
        from backend.tasks.tts import TTS_MP3_BITRATE
        # A call's parts are kept as they came (tts.SpeechAsReceived).
        segments = [s.decoded() if hasattr(s, "decoded") else s
                    for s in segments]
        combined = segments[0]
        for segment in segments[1:]:
            combined += segment
        combined.export(str(path), format="mp3", bitrate=TTS_MP3_BITRATE)


class NodeSpeech:
    """One node's reply as it is written: fed by the LLM thread, drained
    by the turn's worker. All state is guarded by the turn's lock."""

    def __init__(self, turn, node):
        self._turn = turn
        self.node_id = node.id
        self.dir_rel = pathlib.Path(f"user/{node.user_id}/node/{node.id}")
        self.projector = SpokenTextProjector(proposals=True)
        self.planner = turn.new_planner()
        self.text = ""          # everything the planner was given
        self.released = False   # the node is committed (links included)
        self.dropped = False    # stop: failed, deleted or abandoned
        self.forgotten = False  # a live call: the node has nothing to say
        self.next_index = 0
        self.first_text_seen = False
        # #371: how the text reached the worker before the first cut.
        self.fed_chars = 0
        self.feeds = 0
        self.first_cut_stats = None
        self.cache_bust = None
        self.segments = []
        self.clause_end = False  # the last chunk ended inside a sentence

    def written(self):
        """What there is of the reply, as it is spoken."""
        with self._turn.cv:
            return self.text

    def written(self):
        """What there is of the reply, as it is spoken."""
        with self._turn.cv:
            return self.text

    # ── called by the LLM thread ────────────────────────────────────────
    def _add(self, events):
        self.text += "".join(
            value if kind == "text" else value + "\n"
            for kind, value in events)
        self.planner.add(events)

    def _mark_first_text(self):
        if not self.first_text_seen:
            self.first_text_seen = True
            voice_timing.mark(self.node_id, "first_text")

    def feed(self, text):
        self._mark_first_text()
        with self._turn.cv:
            before = self.fed_chars
            self.fed_chars += len(text)
            self.feeds += 1
            if not self.planner.closed:
                self._add(self.projector.feed(text))
                self._turn.cv.notify_all()
        if before < MIN_FIRST_CHUNK_CHARS <= before + len(text):
            voice_timing.mark(self.node_id, "text_min_chunk")

    def close(self, extra_text=None):
        """The node's text is complete (*extra_text*: text the reply's
        own stream didn't carry, e.g. a tool round's fallback line)."""
        if extra_text:
            self._mark_first_text()
        with self._turn.cv:
            if self.planner.closed:
                return
            if extra_text:
                self._add(self.projector.feed(extra_text))
            self._add(self.projector.close())
            self.planner.close()
            self._turn.cv.notify_all()

    def release(self):
        """The node is committed: once its chunks are done, its TTS can
        be completed (the SSE's all_complete then carries the node's
        continuation link)."""
        with self._turn.cv:
            self.close()
            self.released = True
            self._turn.cv.notify_all()

    def restart(self):
        """The model call is starting over. Refused once a chunk has been
        cut: that text may already be playing."""
        with self._turn.cv:
            if self.planner.cut or self.planner.closed:
                return False
            self.projector = SpokenTextProjector(proposals=True)
            self.planner = self._turn.new_planner()
            self.text = ""
            return True


class VoiceTTSStream:
    """One voice turn's TTS worker (see module docstring).

    ``threaded=False`` runs the worker in the caller's thread at finish()
    — used by tests, whose in-memory database a second thread can't see.

    *call*: a live call's reply (see module docstring). Its first chunk may
    be shorter, each chunk's text is kept beside its audio, everything is
    encrypted under the call's data key, and the page's stream is told of
    every chunk."""

    def __init__(self, app, user_id, audio_root, audio=None,
                 threaded=True, clock=time.monotonic, call=None):
        self._app = app
        self._user_id = user_id
        self._audio_root = pathlib.Path(audio_root)
        self._audio = audio
        self._clock = clock
        self._call = call
        self.min_first = (MIN_FIRST_CHUNK_CHARS if call is None
                          else call.first_part_chars)
        if call is not None and hasattr(audio, "stop_when"):
            audio.stop_when(call.is_stopped)
        self.cv = threading.Condition()
        self._nodes = deque()
        self._by_id = {}
        self._turn_closed = False
        self._thread = None
        # The size rule follows the engine's timing (#848).
        from backend.utils.audio_processing import speech_rates
        self._schedule = SpeechSchedule(
            speech_rates(app.config.get("TTS_ENGINE")), self.min_first)
        if threaded:
            self._thread = threading.Thread(
                target=self._run_in_app, daemon=True,
                name=f"voice-tts-{user_id}")
            self._thread.start()

    def new_planner(self):
        return ChunkPlanner(self.min_first, getattr(
            self._call, "first_clause_after", None))

    # ── called by the LLM thread ────────────────────────────────────────
    def open_node(self, node):
        """Start speaking *node*; its tts_task_status must already be
        committed as 'processing' (the SSE refuses otherwise)."""
        speech = NodeSpeech(self, node)
        with self.cv:
            self._nodes.append(speech)
            self._by_id[node.id] = speech
            self.cv.notify_all()
        return speech

    def node(self, node_id):
        return self._by_id.get(node_id)

    def forget(self, node_id):
        """A live call: nothing is said for *node_id* after all, and its
        row is about to go."""
        with self.cv:
            speech = self._by_id.get(node_id)
            if speech is not None:
                speech.forgotten = True
            self.cv.notify_all()

    def _stopped(self):
        return self._call is not None and self._call.is_stopped()

    def abort(self):
        """The turn failed: stop after the current chunk. Nodes whose TTS
        isn't complete are marked failed."""
        with self.cv:
            for speech in self._nodes:
                speech.dropped = True
            self._turn_closed = True
            self.cv.notify_all()

    def finish(self):
        """The turn is over: wait for the remaining audio. A node never
        released (the turn ended early, e.g. a deleted node) is dropped."""
        with self.cv:
            for speech in self._nodes:
                if not speech.released:
                    speech.dropped = True
            self._turn_closed = True
            self.cv.notify_all()
        if self._thread is None:
            try:
                self._run()
            finally:
                self._close_audio()
            return
        if self._call is not None:
            self._finish_call()
            return
        self._thread.join(FINISH_TIMEOUT_SECS)
        if self._thread.is_alive():
            logger.error("Voice TTS worker still running after %ss",
                         FINISH_TIMEOUT_SECS)

    def _finish_call(self):
        """finish() of a live call: until the audio is done or the person
        stops it."""
        until = time.monotonic() + FINISH_TIMEOUT_SECS
        while self._thread.is_alive() and time.monotonic() < until:
            self._thread.join(CALL_FINISH_LOOK_SECS)
            if self._stopped():
                with self.cv:
                    self.cv.notify_all()
                self._thread.join(CALL_STOP_JOIN_SECS)
                return

    # ── the worker ──────────────────────────────────────────────────────
    def _open_audio(self):
        """A live call: the speech engine's connection is opened while the
        model still thinks. The first part opens it itself when this did
        not work."""
        if self._call is None or not hasattr(self._audio, "open"):
            return
        try:
            self._audio.open()
        except Exception as e:  # noqa: BLE001 - see above
            logger.warning("Voice TTS: connecting ahead failed (%s)",
                           type(e).__name__)

    def _run_in_app(self):
        with self._app.app_context():
            try:
                self._open_audio()
                self._run()
            except Exception:
                logger.exception("Voice TTS worker crashed")
                self._fail_open_nodes()
            finally:
                self._close_audio()
                db.session.remove()

    def _close_audio(self):
        """The audio side's connection, if it keeps one, goes with the
        turn (fakes in tests have no close)."""
        close = getattr(self._audio, "close", None)
        if close is not None:
            try:
                close()
            except Exception:  # noqa: BLE001 - the turn is over anyway
                logger.warning("Voice TTS: closing the speech engine failed",
                               exc_info=True)

    def _next_job(self):
        """Under the lock: the next thing to do, waiting until there is
        one. ('chunk', speech, index, chunk) | ('finish', speech) |
        ('drop', speech) | None when the turn is done."""
        while True:
            if self._stopped():
                self._nodes.clear()
                return None
            speech = self._nodes[0] if self._nodes else None
            if speech is not None and speech.forgotten:
                self._nodes.popleft()
                continue
            if speech is None:
                if self._turn_closed:
                    return None
                self.cv.wait()
                continue
            if speech.dropped:
                self._nodes.popleft()
                return ("drop", speech)
            now = self._clock()
            limit, jit, min_chars, wake_at = self._schedule.next_cut(
                now, speech.planner.pending_chars)
            chunk = speech.planner.take(limit, jit, min_chars)
            if chunk is not None:
                index = speech.next_index
                speech.next_index += 1
                if index == 0:
                    speech.first_cut_stats = {
                        "chars_fed_at_cut": speech.fed_chars,
                        "feeds_at_cut": speech.feeds}
                return ("chunk", speech, index, chunk)
            if speech.planner.done and speech.released:
                self._nodes.popleft()
                return ("finish", speech)
            if self._thread is None:
                # Inline (tests): everything was fed before finish().
                speech.close()
                speech.released = True
                continue
            self.cv.wait(None if wake_at is None
                         else max(0.05, wake_at - now))

    def _run(self):
        while True:
            with self.cv:
                job = self._next_job()
            if job is None:
                return
            kind, speech = job[0], job[1]
            try:
                if kind == "chunk":
                    self._speak(speech, job[2], job[3])
                elif kind == "finish":
                    self._finish_node(speech)
                else:
                    self._mark_failed(speech.node_id)
            except Exception as e:
                if self._stopped():
                    # The person stopped it: the task cleans up.
                    db.session.rollback()
                    continue
                if isinstance(e, NodeDeleted):
                    logger.warning("Voice TTS stopped for node %s: deleted "
                                   "mid-generation", speech.node_id)
                elif isinstance(e, SpeechNoLongerAllowed):
                    logger.info("Voice TTS stopped for node %s: AI usage "
                                "set to none", speech.node_id)
                else:
                    logger.exception("Voice TTS failed for node %s",
                                     speech.node_id)
                db.session.rollback()
                with self.cv:
                    speech.dropped = True
                    if speech in self._nodes:
                        self._nodes.remove(speech)
                self._mark_failed(speech.node_id)

    def _check_may_speak(self, node_id):
        """Before every part: what is decided while the reply is being
        spoken (the node deleted, AI usage set to None) counts from the
        next part on."""
        from backend.models import User
        from backend.utils.privacy import speech_allowed
        node = db.session.get(Node, node_id)
        if node is None or node.deleted_at is not None:
            raise NodeDeleted()
        if not speech_allowed(node, db.session.get(User, self._user_id)):
            raise SpeechNoLongerAllowed()

    def _look_again(self, node_id):
        """The same right before a request of an engine that asks."""
        db.session.commit()     # the rows are read again
        self._check_may_speak(node_id)

    def _speak(self, speech, index, chunk):
        path = (self._audio_root / speech.dir_rel
                / f"tts_chunk_{index}.mp3")
        try:
            self._speak_to(path, speech, index, chunk)
        except Exception:
            if self._call is not None:
                # The row may be gone already (stopped, removed): nothing
                # else would find the file.
                for left in (path, path.with_name(path.name + ".enc")):
                    left.unlink(missing_ok=True)
            raise

    def _speak_to(self, path, speech, index, chunk):
        from backend.tasks.tts import tts_chunk_digest
        # #371: the first chunk of each node is timed (the first node's is
        # the turn's first audio).
        mark = None
        if index == 0:
            voice_timing.mark(speech.node_id, "chunk_cut",
                              **(speech.first_cut_stats or {}))
            mark = functools.partial(voice_timing.mark, speech.node_id)
        self._check_may_speak(speech.node_id)
        row = TTSChunk(node_id=speech.node_id, chunk_index=index,
                       section_index=chunk.section_index,
                       section_title=(chunk.section_title or None)
                       and chunk.section_title[:256],
                       text_digest=tts_chunk_digest(
                           chunk.text, chunk.section_end,
                           getattr(self._audio, "chosen_voice", "")),
                       status="processing")
        db.session.add(row)
        db.session.commit()
        if speech.cache_bust is None:
            # The media path is fixed per node; a per-run token keeps the
            # browser from replaying a cached older file (#66).
            speech.cache_bust = row.id
        path.parent.mkdir(parents=True, exist_ok=True)
        self._audio.before_request = functools.partial(
            self._look_again, speech.node_id)
        if hasattr(self._audio, "about_reply"):
            self._audio.about_reply(
                speech.written,
                functools.partial(db.session.get, Node, speech.node_id))
        # The chunk is billed as it is made, whatever then happens to the
        # node or the turn (deleted, failed, a crashed worker): the
        # engine commits each cost row before it returns, so nothing
        # after this can roll it back (#526, #848).
        segment = self._audio.synthesize(chunk.text, path, chunk.section_end,
                                         mark=mark)
        after_clause, speech.clause_end = speech.clause_end, chunk.clause_end
        if (after_clause or chunk.clause_end) and hasattr(
                segment, "without_silence"):
            # A sentence in two parts: the pause between them is a comma's.
            segment = segment.without_silence(start=after_clause,
                                              end=chunk.clause_end)
            path.write_bytes(segment.data)
        duration = self._audio.duration(segment)
        if self._call is None:
            encrypt_file(str(path))
        else:
            if self._stopped():
                raise NodeDeleted()
            encrypt_file(str(path), dek=self._call.dek)
            # What the page shows: without the tags that tell the voice the
            # language of a passage.
            row.spoken_text = encrypt_with_dek(
                language_marks.untagged(chunk.text), self._call.dek)
        row.audio_url = self._media_url(speech, path.name)
        row.duration = duration
        row.status = "completed"
        row.completed_at = datetime.utcnow()
        db.session.commit()
        if self._call is not None:
            self._call.wake()
        if index == 0:
            voice_timing.mark(speech.node_id, "chunk_published",
                              first_chunk_chars=len(chunk.text),
                              first_chunk_secs=round(duration, 2))
        speech.segments.append(segment)
        with self.cv:
            self._schedule.played(duration, self._clock())
        logger.info("Voice TTS node %s chunk %s: %s chars, %.1fs",
                    speech.node_id, index, len(chunk.text), duration)

    def _finish_node(self, speech):
        node = db.session.get(Node, speech.node_id)
        if node is None:
            return
        if self._call is not None:
            self._finish_call_node(speech)
            return
        if speech.segments:
            path = self._audio_root / speech.dir_rel / "tts.mp3"
            self._audio.join(speech.segments, path)
            encrypt_file(str(path))
            node.audio_tts_url = self._media_url(speech, path.name)
            node.audio_mime_type = "audio/mpeg"
        node.tts_task_status = "completed"
        node.tts_task_progress = 100
        db.session.commit()
        speech.segments = []

    def _finish_call_node(self, speech):
        """The same for a live call's node: under the call's data key, and
        without moving the time the model reads as the reply's."""
        from backend.utils.live_call import quiet_update
        values = {"tts_task_status": "completed", "tts_task_progress": 100}
        path = None
        if speech.segments:
            path = self._audio_root / speech.dir_rel / "tts.mp3"
            self._audio.join(speech.segments, path)
            encrypt_file(str(path), dek=self._call.dek)
            values.update(audio_tts_url=self._media_url(speech, path.name),
                          audio_mime_type="audio/mpeg")
        # Not into a row that was removed meanwhile (its files are gone, or
        # go now with this one).
        node = lock_node(speech.node_id)
        if node is None or node.deleted_at is not None:
            db.session.rollback()
            if path is not None:
                for left in (path, path.with_name(path.name + ".enc")):
                    left.unlink(missing_ok=True)
            return
        quiet_update(speech.node_id, **values)
        db.session.commit()
        self._call.wake()
        speech.segments = []

    def _mark_failed(self, node_id):
        node = db.session.get(Node, node_id)
        if node is not None and node.tts_task_status != "completed":
            node.tts_task_status = "failed"
            db.session.commit()
        if self._call is not None:
            self._call.wake()

    def _fail_open_nodes(self):
        with self.cv:
            open_ids = [s.node_id for s in self._nodes]
            self._nodes.clear()
        for node_id in open_ids:
            try:
                self._mark_failed(node_id)
            except Exception:
                db.session.rollback()

    def _media_url(self, speech, filename):
        return f"/media/{(speech.dir_rel / filename).as_posix()}" \
               f"?v={speech.cache_bust}"


def audio_root_path():
    """Where node audio lives (same setting as the batch TTS task)."""
    return pathlib.Path(
        os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()
