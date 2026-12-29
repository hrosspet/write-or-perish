"""
Server-Sent Events (SSE) endpoints for real-time streaming updates.

These endpoints provide one-way server-to-client communication for:
1. Streaming transcription updates (as chunks are transcribed)
2. Streaming TTS playback (as audio chunks are generated)
"""

from flask import Blueprint, Response, request, jsonify, current_app
from flask_login import login_required, current_user
from backend.models import Node, UserProfile, NodeTranscriptChunk, TTSChunk, Draft
from backend.extensions import db
from backend.utils import open_streams
from backend.utils.streaming_session import (
    draft_user_node_id, stamp_session_alive,
)
import json
import time

sse_bp = Blueprint("sse_bp", __name__)

# TTS statuses a tts-stream is served for. A completed entity's stream
# replays its chunks from last_chunk on, then all_complete: a client that
# reconnects after the TTS finished (its stream was cut, or it closed it
# as stalled a moment before the last chunk arrived) gets the rest of the
# audio and the end of the stream, which a JSON answer can't give an
# EventSource.
STREAMABLE_TTS_STATUSES = ('pending', 'processing', 'completed')


def _not_found(what):
    """The answer for an object the current user may not open, the same
    as for one that does not exist. Admins get no exception: they open
    only what any other user could."""
    return jsonify({"error": f"{what} not found"}), 404


def _still_open(node, viewer_id):
    """Whether an open stream of *node* may go on sending its text or
    audio to *viewer_id*. A stream checks again before each such event:
    removing a reader from a shared entry's audience, taking the entry
    back or hiding its author closes the node at once, an open stream
    included. Its owner (for an AI reply, the person who asked for it)
    needs no lookup, except for an AI reply asked for in someone else's
    shared thread, which is open to its owner while the thread is.
    *viewer_id* None: a stream that is its owner's alone (a profile, a
    saved reference), checked when it opened."""
    if viewer_id is None:
        return True
    from backend.utils.privacy import (
        can_user_access_node, is_node_owner, is_others_thread_answer,
    )
    if is_node_owner(node, viewer_id) and not is_others_thread_answer(node):
        return True
    return can_user_access_node(node, viewer_id)


def format_sse_message(data, event=None):
    """Format data as an SSE message."""
    msg = ""
    if event:
        msg += f"event: {event}\n"
    msg += f"data: {json.dumps(data)}\n\n"
    return msg


@sse_bp.route("/nodes/<int:node_id>/transcription-stream")
@login_required
def transcription_stream(node_id):
    """
    SSE endpoint for real-time transcription updates.

    Sends events as transcript chunks complete:
    - event: chunk_complete - A chunk has been transcribed
    - event: all_complete - All chunks have been transcribed
    - event: error - An error occurred
    - event: heartbeat - Keep-alive ping

    Query params:
    - last_chunk: Index of the last chunk the client has received
    """
    node = db.session.get(Node, node_id)
    if node is None or node.user_id != current_user.id:
        return _not_found("Node")

    # Check if streaming transcription is enabled for this node
    if not node.streaming_transcription:
        return jsonify({"error": "Streaming transcription not enabled for this node"}), 400

    # Get the last chunk index the client has seen
    last_chunk = request.args.get('last_chunk', -1, type=int)

    # Capture app reference for use in generator (needed for app context)
    app = current_app._get_current_object()

    def generate():
        last_sent_chunk = last_chunk
        heartbeat_interval = 15  # seconds
        last_heartbeat = time.time()
        max_idle_time = 600  # 10 minutes max connection time
        start_time = time.time()

        while True:
            # Check for timeout
            if time.time() - start_time > max_idle_time:
                yield format_sse_message({"message": "Connection timeout"}, event="close")
                break

            # Use app context for database operations (generator runs outside request context)
            with app.app_context():
                # Re-fetch node to get fresh data
                current_node = Node.query.get(node_id)
                if not current_node:
                    yield format_sse_message({"error": "Node not found"}, event="error")
                    break

                # Get any new completed chunks
                new_chunks = NodeTranscriptChunk.query.filter(
                    NodeTranscriptChunk.node_id == node_id,
                    NodeTranscriptChunk.chunk_index > last_sent_chunk,
                    NodeTranscriptChunk.status.in_(['completed', 'failed'])
                ).order_by(NodeTranscriptChunk.chunk_index).all()

                for chunk in new_chunks:
                    if chunk.status == 'completed':
                        yield format_sse_message({
                            "chunk_index": chunk.chunk_index,
                            "text": chunk.get_text(),
                            "status": "completed"
                        }, event="chunk_complete")
                    else:
                        yield format_sse_message({
                            "chunk_index": chunk.chunk_index,
                            "error": chunk.error,
                            "status": "failed"
                        }, event="chunk_error")

                    last_sent_chunk = chunk.chunk_index

                # Check if transcription is complete (status is 'completed')
                if current_node.transcription_status == 'completed':
                    yield format_sse_message({
                        "message": "Transcription complete",
                        "content": current_node.get_content()
                    }, event="all_complete")
                    break

                # Check if transcription failed
                if current_node.transcription_status == 'failed':
                    yield format_sse_message({
                        "message": "Transcription failed",
                        "error": current_node.transcription_error
                    }, event="error")
                    break

                # Send heartbeat to keep connection alive
                if time.time() - last_heartbeat > heartbeat_interval:
                    yield format_sse_message({
                        "timestamp": time.time(),
                        "completed_chunks": current_node.streaming_completed_chunks or 0,
                        "total_chunks": current_node.streaming_total_chunks
                    }, event="heartbeat")
                    last_heartbeat = time.time()

            # Sleep briefly before checking again (outside app context)
            time.sleep(1)

    slot = open_streams.admit(current_user.id)
    if slot is None:
        return open_streams.too_many_response()
    return Response(
        open_streams.CountedStream(generate(), slot),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'  # Disable nginx buffering
        }
    )


def _tts_stream_generator(app, entity_cls, entity_id, chunk_fk_attr,
                          entity_label, last_chunk, viewer_id=None):
    """
    Shared SSE generator for TTS chunk streaming.

    Polls the database for new TTSChunk records and yields SSE events.
    Works for both nodes and profiles since they share the same
    tts_task_status / audio_tts_url / tts_task_progress interface.

    Args:
        app: Flask application object (for app context in generator)
        entity_cls: SQLAlchemy model class (Node or UserProfile)
        entity_id: Primary key of the entity
        chunk_fk_attr: TTSChunk foreign key column name ('node_id' or 'profile_id')
        entity_label: Human-readable label for error messages
        last_chunk: Last chunk index the client has already received
        viewer_id: for a node, the user the stream is for: checked again
            before each event that carries audio or text (_still_open).
            None for the owner-only entities.
    """
    last_sent_chunk = last_chunk
    heartbeat_interval = 15  # seconds
    last_heartbeat = time.time()
    # A voice reply spoken while it is written (#367) opens this stream
    # before the model has finished thinking, so allow for that.
    max_idle_time = 1800
    start_time = time.time()
    chunk_filter = {chunk_fk_attr: entity_id}

    while True:
        if time.time() - start_time > max_idle_time:
            yield format_sse_message({"message": "Connection timeout"}, event="close")
            break

        with app.app_context():
            entity = entity_cls.query.get(entity_id)
            if not entity:
                yield format_sse_message(
                    {"error": f"{entity_label} not found"}, event="error"
                )
                break

            # Get any new completed TTS chunks
            new_chunks = TTSChunk.query.filter(
                getattr(TTSChunk, chunk_fk_attr) == entity_id,
                TTSChunk.chunk_index > last_sent_chunk,
                TTSChunk.status == 'completed'
            ).order_by(TTSChunk.chunk_index).all()

            if ((new_chunks or entity.tts_task_status == 'completed')
                    and not _still_open(entity, viewer_id)):
                yield format_sse_message(
                    {"error": f"{entity_label} not found"}, event="error"
                )
                break

            for chunk in new_chunks:
                chunk_data = {
                    "chunk_index": chunk.chunk_index,
                    "audio_url": chunk.audio_url,
                    "status": "ready"
                }
                if chunk.duration is not None:
                    chunk_data["duration"] = chunk.duration
                # Chapter metadata (#145)
                if chunk.section_index is not None:
                    chunk_data["section_index"] = chunk.section_index
                    chunk_data["section_title"] = chunk.section_title
                yield format_sse_message(chunk_data, event="chunk_ready")
                last_sent_chunk = chunk.chunk_index

            if entity.tts_task_status == 'completed':
                done = {
                    "message": "TTS generation complete",
                    "tts_url": entity.audio_tts_url
                }
                if isinstance(entity, Node):
                    # A voice turn's next node (#158 chain): the browser
                    # moves on without waiting for the llm-status poll;
                    # the text's start labels the node's chapter, which
                    # a reply spoken while written (#367) couldn't have
                    # when its first chunk played.
                    done["continuation_node_id"] = \
                        entity.continuation_node_id
                    done["preview"] = (entity.get_content() or "")[:200]
                yield format_sse_message(done, event="all_complete")
                break

            if entity.tts_task_status == 'failed':
                yield format_sse_message({
                    "message": "TTS generation failed"
                }, event="error")
                break

            if time.time() - last_heartbeat > heartbeat_interval:
                total_chunks = TTSChunk.query.filter_by(**chunk_filter).count()
                completed_chunks = TTSChunk.query.filter_by(
                    status='completed', **chunk_filter
                ).count()

                yield format_sse_message({
                    "timestamp": time.time(),
                    "completed_chunks": completed_chunks,
                    "total_chunks": total_chunks,
                    "progress": entity.tts_task_progress
                }, event="heartbeat")
                last_heartbeat = time.time()

        time.sleep(1)


def _tts_stream_response(app, entity_cls, entity_id, chunk_fk_attr,
                          entity_label, last_chunk, viewer_id=None):
    """Wrap the TTS stream generator in an SSE Response (429 when the
    account holds the most open streams, utils/open_streams)."""
    slot = open_streams.admit(current_user.id)
    if slot is None:
        return open_streams.too_many_response()
    return Response(
        open_streams.CountedStream(_tts_stream_generator(
            app, entity_cls, entity_id, chunk_fk_attr,
            entity_label, last_chunk, viewer_id=viewer_id
        ), slot),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        }
    )


@sse_bp.route("/nodes/<int:node_id>/tts-stream")
@login_required
def tts_stream(node_id):
    """
    SSE endpoint for real-time TTS audio chunk updates.

    Sends events as TTS audio chunks are generated:
    - event: chunk_ready - An audio chunk is ready to play
    - event: all_complete - All chunks have been generated
    - event: error - An error occurred
    - event: heartbeat - Keep-alive ping

    Query params:
    - last_chunk: Index of the last chunk the client has received
    """
    node = db.session.get(Node, node_id)
    from backend.utils.privacy import can_user_access_node
    if node is None or (node.user_id != current_user.id
                        and not can_user_access_node(node, current_user.id)):
        return _not_found("Node")

    if node.tts_task_status not in STREAMABLE_TTS_STATUSES:
        if node.audio_tts_url:
            return jsonify({
                "status": "completed",
                "tts_url": node.audio_tts_url
            }), 200
        return jsonify({"error": "TTS not in progress for this node"}), 400

    last_chunk = request.args.get('last_chunk', -1, type=int)
    app = current_app._get_current_object()
    return _tts_stream_response(app, Node, node_id, 'node_id', 'Node',
                                last_chunk, viewer_id=current_user.id)


def text_stream_events(sent, text):
    """The llm-stream events that bring a client holding *sent* (None
    before the first event) up to *text*, and what it then holds: a delta
    when *text* extends it, else a snapshot (the call restarted and the
    text was rewritten)."""
    if sent is None or not text.startswith(sent):
        return ([("snapshot", {"text": text})] if (text or sent) else []), \
            text
    if len(text) > len(sent):
        return [("delta", {"text": text[len(sent):]})], text
    return [], sent


@sse_bp.route("/nodes/<int:node_id>/llm-stream")
@login_required
def llm_stream(node_id):
    """
    SSE stream of an LLM reply's text while it is generated (#367).

    Events:
    - snapshot: {"text"} — the whole text so far (on connect, and whenever
      it isn't an extension of what was sent: the model call restarted)
    - delta: {"text"} — text appended since the last event
    - done: {"status", "continuation_node_id", "error"} — the node is no
      longer being generated; the final content comes from the node.
      "error" is null for anyone but the reply's owner
    - heartbeat: keep-alive

    Polls the node's streaming_content (written by the task about twice a
    second); the text is decrypted here, one DEK per generation.
    """
    node = db.session.get(Node, node_id)
    from backend.utils.privacy import can_user_access_node, is_node_owner
    if node is None or not can_user_access_node(node, current_user.id):
        return _not_found("Node")

    app = current_app._get_current_object()
    # The done event's error text goes to the reply's owner only, as on
    # llm-status; anyone else gets the status without it.
    viewer_id = current_user.id

    def generate():
        sent = None
        heartbeat_interval = 15
        last_heartbeat = time.time()
        start_time = time.time()
        while True:
            if time.time() - start_time > 1800:
                yield format_sse_message(
                    {"message": "Connection timeout"}, event="close")
                break
            with app.app_context():
                current = db.session.get(Node, node_id)
                if current is None or current.deleted_at is not None:
                    yield format_sse_message(
                        {"error": "Node not found"}, event="error")
                    break
                finished = current.llm_task_status not in (
                    'pending', 'processing')
                events, now_sent = ((), sent) if finished else \
                    text_stream_events(sent, current.get_streaming_content())
                if ((finished or events)
                        and not _still_open(current, viewer_id)):
                    yield format_sse_message(
                        {"error": "Node not found"}, event="error")
                    break
                if finished:
                    yield format_sse_message({
                        "status": current.llm_task_status,
                        "continuation_node_id": current.continuation_node_id,
                        "error": (current.llm_task_error
                                  if is_node_owner(current, viewer_id)
                                  else None),
                    }, event="done")
                    break
                sent = now_sent
                for event, data in events:
                    yield format_sse_message(data, event=event)
                if time.time() - last_heartbeat > heartbeat_interval:
                    yield format_sse_message(
                        {"timestamp": time.time()}, event="heartbeat")
                    last_heartbeat = time.time()
            time.sleep(0.5)

    slot = open_streams.admit(current_user.id)
    if slot is None:
        return open_streams.too_many_response()
    return Response(
        open_streams.CountedStream(generate(), slot),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'
        }
    )


@sse_bp.route("/profiles/<int:profile_id>/tts-stream")
@login_required
def profile_tts_stream(profile_id):
    """
    SSE endpoint for real-time TTS audio chunk updates for profiles.

    Sends events as TTS audio chunks are generated:
    - event: chunk_ready - An audio chunk is ready to play
    - event: all_complete - All chunks have been generated
    - event: error - An error occurred
    - event: heartbeat - Keep-alive ping

    Query params:
    - last_chunk: Index of the last chunk the client has received
    """
    profile = db.session.get(UserProfile, profile_id)
    if profile is None or profile.user_id != current_user.id:
        return _not_found("Profile")

    if profile.tts_task_status not in STREAMABLE_TTS_STATUSES:
        if profile.audio_tts_url:
            return jsonify({
                "status": "completed",
                "tts_url": profile.audio_tts_url
            }), 200
        return jsonify({"error": "TTS not in progress for this profile"}), 400

    last_chunk = request.args.get('last_chunk', -1, type=int)
    app = current_app._get_current_object()
    return _tts_stream_response(
        app, UserProfile, profile_id, 'profile_id', 'Profile', last_chunk
    )


# INTRODUCED HEURISTIC (A.247): how long the stream of a device stays open
# whose recording another one continued, when its app can't be told so there
# (keeps_audio in draft_transcription_stream). It only keeps the app quiet
# and asks nothing of the database; an app that still records opens the next
# one, and that one looks again.
TAKEN_OVER_STREAM_SECONDS = 15 * 60


def _heartbeats_only(interval):
    """A stream that says nothing but that it is there, for
    TAKEN_OVER_STREAM_SECONDS."""
    ends = time.time() + TAKEN_OVER_STREAM_SECONDS
    while time.time() < ends:
        yield format_sse_message({"timestamp": time.time()},
                                 event="heartbeat")
        time.sleep(interval)
    yield format_sse_message({"message": "Connection timeout"}, event="close")


@sse_bp.route("/drafts/<session_id>/transcription-stream")
@login_required
def draft_transcription_stream(session_id):
    """
    SSE endpoint for real-time transcription updates on drafts.

    This is the draft-based version of the transcription stream. It uses
    session_id instead of node_id and works with Draft instead of Node.

    Sends events as transcript chunks complete:
    - event: chunk_complete - A chunk has been transcribed
    - event: all_complete - All chunks have been transcribed
    - event: content_update - Draft content has been updated
    - event: error - An error occurred
    - event: heartbeat - Keep-alive ping
    - event: session_taken_over - Another device continued the recording
      (#388); the stream ends. Only with keeps_audio=1 (below)

    Query params:
    - last_chunk: Index of the last chunk the client has received
    - device_key: the recording device's key (#388), optional
    - keeps_audio: "1" from an app that keeps the audio it has not sent yet
      when the recording went on elsewhere (A.247). An older one deletes it
      on session_taken_over; it is not told here but at its Stop, where it
      deletes nothing, and what it records until then is kept.
    """
    from backend.utils.recording_device import (
        TAKEN_OVER, TAKEN_OVER_ERROR, is_taken_over,
    )

    draft = Draft.query.filter_by(session_id=session_id).first()
    if draft is None or draft.user_id != current_user.id:
        return _not_found("Streaming session")

    # Get the last chunk index the client has seen
    last_chunk = request.args.get('last_chunk', -1, type=int)
    device_key = request.args.get('device_key') or None
    keeps_audio = request.args.get('keeps_audio') == '1'

    slot = open_streams.admit(current_user.id)
    if slot is None:
        return open_streams.too_many_response()

    # Only the tab recording the session opens this stream, so a
    # (re)connect is a sign of life — also for a resumed session whose
    # previous tab released it (#320). Not from a device whose recording
    # another device continued (#388).
    if (draft.streaming_status == 'recording'
            and not is_taken_over(draft, device_key)):
        stamp_session_alive(session_id)
        db.session.commit()

    # Capture app reference for use in generator (needed for app context)
    app = current_app._get_current_object()

    def generate():
        last_sent_chunk = last_chunk
        last_content_version = ""
        heartbeat_interval = 15  # seconds
        last_heartbeat = time.time()
        # Safety net timeout - connection normally closes when streaming_status becomes
        # 'completed' or 'failed'. This just prevents orphaned connections.
        max_connection_time = 7200  # 2 hours
        start_time = time.time()
        quiet = False   # taken over, and its app can't be told here

        while True:
            # Check for max connection time (safety net)
            if time.time() - start_time > max_connection_time:
                yield format_sse_message({"message": "Connection timeout"}, event="close")
                break

            # Use app context for database operations (generator runs outside request context)
            with app.app_context():
                # Re-fetch draft to get fresh data
                current_draft = Draft.query.filter_by(session_id=session_id).first()
                if not current_draft:
                    yield format_sse_message({"error": "Draft not found"}, event="error")
                    break

                # Another device continued this recording (#388): this
                # device stops. Checked first, so its stream neither stamps
                # the session nor takes that device's all_complete (whose
                # handling deletes the draft).
                if is_taken_over(current_draft, device_key):
                    if keeps_audio:
                        yield format_sse_message({
                            "error": TAKEN_OVER_ERROR,
                            "code": TAKEN_OVER,
                        }, event=TAKEN_OVER)
                    quiet = not keeps_audio
                    break

                # Get any new completed chunks
                new_chunks = NodeTranscriptChunk.query.filter(
                    NodeTranscriptChunk.session_id == session_id,
                    NodeTranscriptChunk.chunk_index > last_sent_chunk,
                    NodeTranscriptChunk.status.in_(['completed', 'failed'])
                ).order_by(NodeTranscriptChunk.chunk_index).all()

                for chunk in new_chunks:
                    if chunk.status == 'completed':
                        yield format_sse_message({
                            "chunk_index": chunk.chunk_index,
                            "text": chunk.get_text(),
                            "status": "completed"
                        }, event="chunk_complete")
                    else:
                        failed = {
                            "chunk_index": chunk.chunk_index,
                            "error": chunk.error,
                            "status": "failed"
                        }
                        # Kept as audio without its text (past the length
                        # one recording may have transcribed): the code,
                        # so the apps say why instead of sounding an error
                        # (utils/recording_limits).
                        from backend.utils.recording_limits import (
                            untranscribed_code,
                        )
                        code = untranscribed_code(chunk.error)
                        if code:
                            failed["code"] = code
                        yield format_sse_message(failed, event="chunk_error")

                    last_sent_chunk = chunk.chunk_index

                # Check if content has been updated
                current_content = current_draft.get_content()
                if current_content != last_content_version:
                    yield format_sse_message({
                        "content": current_content,
                        "completed_chunks": current_draft.streaming_completed_chunks or 0
                    }, event="content_update")
                    last_content_version = current_content

                # Check if streaming is complete
                if current_draft.streaming_status == 'completed':
                    complete_data = {
                        "message": "Transcription complete",
                        "content": current_draft.get_content(),
                        "draft_id": current_draft.id,
                    }
                    if current_draft.streaming_warning:
                        # Carry user-facing warning to the frontend so it
                        # can render a toast even when no LLM follow-up
                        # was dispatched (e.g. misconfigured placeholder,
                        # spend cap). The transcript was saved as a node.
                        complete_data["warning"] = current_draft.streaming_warning
                        # A reply skipped for a refusal (the thread's
                        # length, #648; the usage limit, AI usage, a
                        # waiting change, #651): the Voice screens say
                        # it aloud.
                        from backend.utils.voice_refusals import (
                            skipped_reply_code,
                        )
                        warning_code = skipped_reply_code(
                            current_draft.streaming_warning)
                        if warning_code:
                            complete_data["warning_code"] = warning_code
                    if current_draft.llm_node_id:
                        complete_data["llm_node_id"] = current_draft.llm_node_id
                        user_node_id = draft_user_node_id(current_draft)
                        if user_node_id:
                            complete_data["user_node_id"] = user_node_id
                    from backend.utils.call_recording import (
                        refused_entry, waits_for_sound)
                    entry_id = refused_entry(current_draft)
                    if entry_id:
                        complete_data["user_node_id"] = entry_id
                    if ((current_draft.llm_node_id
                            or current_draft.streaming_warning)
                            and not waits_for_sound(current_draft)):
                        # Node already exists — draft only lingered for this
                        # event. Left behind, a warning draft would come
                        # back as a restorable draft and save twice (#341).
                        db.session.delete(current_draft)
                        db.session.commit()
                    yield format_sse_message(complete_data, event="all_complete")
                    break

                # Check if streaming failed
                if current_draft.streaming_status == 'failed':
                    yield format_sse_message({
                        "message": "Transcription failed"
                    }, event="error")
                    break

                # Send heartbeat to keep connection alive
                if time.time() - last_heartbeat > heartbeat_interval:
                    yield format_sse_message({
                        "timestamp": time.time(),
                        "completed_chunks": current_draft.streaming_completed_chunks or 0,
                        "total_chunks": current_draft.streaming_total_chunks,
                        "status": current_draft.streaming_status
                    }, event="heartbeat")
                    last_heartbeat = time.time()
                    # The open stream is the recording tab's sign of
                    # life, paused recordings included (#320). Stamped
                    # after the yield, so a failed write ends the stream
                    # before it stamps; and only while the stamp is set,
                    # so a stream that has not yet noticed its tab left
                    # cannot revive a session the tab released.
                    if current_draft.streaming_status == 'recording':
                        stamp_session_alive(session_id, only_if_unreleased=True)
                        db.session.commit()

            # Sleep briefly before checking again (outside app context)
            time.sleep(1)

        if quiet:
            # Outside the app context: it holds no database connection.
            yield from _heartbeats_only(heartbeat_interval)

    return Response(
        open_streams.CountedStream(generate(), slot),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'  # Disable nginx buffering
        }
    )


@sse_bp.route("/items/<int:item_id>/tts-stream")
@login_required
def item_tts_stream(item_id):
    """SSE TTS chunk stream for a saved reference (same events as nodes)."""
    from backend.models import ExternalItem
    item = ExternalItem.query.filter_by(
        id=item_id, user_id=current_user.id).first()
    if item is None:
        return jsonify({"error": "not found"}), 404

    if item.tts_task_status not in STREAMABLE_TTS_STATUSES:
        if item.audio_tts_url:
            return jsonify({"status": "completed",
                            "tts_url": item.audio_tts_url}), 200
        return jsonify({"error": "TTS not in progress for this reference"}), 400

    last_chunk = request.args.get('last_chunk', -1, type=int)
    app = current_app._get_current_object()
    return _tts_stream_response(app, ExternalItem, item_id, 'item_id',
                                'Reference', last_chunk)
