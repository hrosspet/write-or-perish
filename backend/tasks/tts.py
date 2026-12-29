"""
Celery task for asynchronous TTS generation.

Supports streaming playback - each chunk's audio URL is stored in TTSChunk
and can be played as soon as it's ready, without waiting for all chunks.
"""
import hashlib
import hmac
import io
import json
import re
import time
import httpx
import openai
import sentry_sdk
from celery import Task
from celery.utils.log import get_task_logger
from flask import current_app
from openai import OpenAI
from pathlib import Path
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError
import os
from datetime import datetime

from backend.celery_app import celery, flask_app
from backend.models import Node, UserProfile, ExternalItem, TTSChunk, APICostLog
from backend.extensions import db
from backend.utils import language_marks
from backend.utils.audio_processing import section_aware_chunk_text
from backend.utils.api_keys import get_speech_key
from backend.utils.encryption import decrypt_file, encrypt_file
from backend.utils.cost import calculate_audio_cost_microdollars
from backend.utils.spoken_links import speak_links

logger = get_task_logger(__name__)


def _strip_quote_markers(text):
    """Remove {quote:ID} / {quote_ext:ID} markers from TTS input — they
    render as quote cards visually; spoken aloud they'd be read as literal
    brace-noise. The surrounding prose already introduces the quote."""
    text = re.sub(r'[ \t]*\{quote(?:_ext)?:\d+\}[ \t]*', ' ', text)
    # Collapse the whitespace the removal leaves behind.
    text = re.sub(r' {2,}', ' ', text)
    return re.sub(r'[ \t]+\n', '\n', text).strip()


_SHARE_BLOCK_RE = re.compile(
    r'^:::share(?:[ \t]+\w+)?[ \t]*\r?\n.*?(?:^:::[ \t]*$\n?|\Z)',
    flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)


def _strip_share_blocks(text):
    """Drop fenced :::share blocks: the shareable piece is shown as a card,
    never spoken; the surrounding prose already introduces it. Applies to
    every reply, not only ones with a todo/issue/feedback proposal (#367:
    a reply whose only proposal was a share used to be read out fence and
    all)."""
    return _SHARE_BLOCK_RE.sub('', text).strip()


def _strip_heading_sections(text):
    """Extract spoken parts from a structured Voice response.

    Voice tool-use responses follow a fixed structure: an intro
    sentence, then proposal sections (### Completed / ### New Tasks /
    ### Priority Order / ### Note for todo, ### Issue Title / ### Description /
    ### Category for issues, ### Feedback / ### Feedback category for feedback,
    fenced :::share blocks for shares — legacy ### Share / ### Share type
    headings still occur in old nodes).
    TTS reads the prose — the intro (before the first ### heading), the ### Note
    body, and any trailing commentary the model appends below the structured
    block (after a single-line Category / Feedback category value). The
    structured lists/values are shown visually but not spoken.
    """
    # Drop fenced :::share blocks first — the shareable piece is shown
    # visually, not spoken; the surrounding prose already introduces it.
    text = _strip_share_blocks(text)

    # Extract intro text before the first ### heading
    first_heading = re.search(r'^###\s+', text, flags=re.MULTILINE)
    intro = text[:first_heading.start()].strip() if first_heading else ""

    # Extract the ### Note section body
    note_match = re.search(
        r'^###\s+Note\s*\n(.*)',
        text, flags=re.MULTILINE | re.DOTALL
    )
    note = note_match.group(1).strip() if note_match else ""

    # Extract trailing commentary the model appends after the structured block,
    # below a single-line (Feedback) Category value, up to the next ### or EOF.
    trailing_match = re.search(
        r'^###\s+(?:(?:feedback\s+)?category|share\s+type)\s*\n[^\n]*(.*?)(?=^###\s|\Z)',
        text, flags=re.MULTILINE | re.DOTALL | re.IGNORECASE
    )
    trailing = trailing_match.group(1).strip() if trailing_match else ""

    parts = [p for p in [intro, note, trailing] if p]
    if parts:
        return "\n\n".join(parts)
    # Fallback: return full text if no structure detected
    return text.strip()


_PROPOSAL_TOOLS = {'propose_todo', 'propose_github_issue', 'propose_feedback'}


def _node_spoken_text(content, tool_calls_meta=None):
    """The text TTS speaks for a node: quote markers and share blocks
    removed; for a Voice tool-use reply with a proposal card, only its
    prose (``_strip_heading_sections``: otherwise the heading words get
    read aloud); then links spoken as their text and addresses short
    (#461), and each fenced code block as one short phrase (#646). The
    stored text is unchanged. A streamed reply's TTS does the same in
    tts_stream_text.SpokenTextProjector."""
    text = _strip_share_blocks(_strip_quote_markers(content or ""))
    if text and tool_calls_meta:
        try:
            tool_names = {m.get('name') for m in json.loads(tool_calls_meta)}
        except (json.JSONDecodeError, TypeError):
            tool_names = set()
        offer = ""
        if "propose_errand" in tool_names:
            # The offer is spoken without its heading, after the rest.
            text, offer = _cut_errand_offer(text)
        if tool_names & _PROPOSAL_TOOLS:
            text = _strip_heading_sections(text)
        text = f"{text.rstrip()}\n\n{offer}" if offer else text
        if "_errand" in tool_names:
            # Written by code, with every special character escaped.
            return re.sub(r"\\([\\`*_\[\]<>|&~#])", r"\1",
                          speak_links(text)).strip()
    return speak_links(text).strip()


def _cut_errand_offer(text):
    """(*text* without its "### Errand" section, that section's words)."""
    match = re.search(r"^###[ \t]+Errand[ \t]*\n(.*?)(?=^###\s|\Z)", text,
                      flags=re.MULTILINE | re.DOTALL | re.IGNORECASE)
    if match is None:
        return text, ""
    return text[:match.start()] + text[match.end():], match.group(1).strip()


# Silence appended to a chapter's final audio chunk (#145 v3): the
# audible breath between a chapter's last sentence and the next spoken
# title. Belongs to the ENDING chapter so chapter start_times (computed
# from per-chunk durations) stay exact.
CHAPTER_END_SILENCE_MS = 900

# The Speech API engine's model and voice (TTS_ENGINE "speech", the
# default until production is switched; #848). The other engines' are
# settings: TTS_REALTIME_MODEL and _VOICE, TTS_ELEVENLABS_MODEL and _VOICE,
# TTS_AZURE_VOICE and _VOICES.
TTS_MODEL = "gpt-4o-mini-tts"
TTS_VOICE = "alloy"

# OpenAI's TTS MP3 is 128 kbps CBR: bytes received = seconds of audio
# received (measured on prod and local chunk files). The realtime
# engine's PCM is encoded at the same rate, and so are a part re-encoded
# with a chapter's closing silence and the joined file of a reply (every
# pydub export names TTS_MP3_BITRATE: without it the encoder falls to
# 32 kbps for 24 kHz mono), so every MP3 Loore stores keeps 16,000 bytes
# a second.
TTS_MP3_BYTES_PER_SEC = 16000
TTS_MP3_BITRATE = "128k"

# The realtime engine's WebSocket must open within this (the Speech API
# call's connect timeout is 5 s; a WebSocket adds its handshake, measured
# 0.5-2.0 s on 2026-12-09).
TTS_REALTIME_CONNECT_SECS = 10.0
# The edge check's transcription of one clip of a few seconds.
TTS_CHECK_TRANSCRIBE_SECS = 15.0

# A call still streaming at this point has hit OpenAI's cutoff: since
# 2026-09-27 slow calls end at 300 s with HTTP 200 and the audio cut
# mid-word. Such audio is never stored as if complete.
TTS_CUTOFF_SECS = 290

# Temporary, #382: while OpenAI is slow, a call that is still running
# after TTS_SLOW_CHECK_SECS and has delivered less audio than time
# elapsed (normal calls deliver 3-7x realtime, slow ones 0.08-0.33x), or
# that sends nothing for TTS_SLOW_CHECK_SECS, is cancelled and the same
# text sent again, up to TTS_SLOW_RETRIES more times.
TTS_SLOW_CHECK_SECS = 30
TTS_SLOW_MIN_REALTIME = 1.0
TTS_SLOW_RETRIES = 2

# Temporary, #382: the SDK's own retries are off for the TTS call, so
# each attempt is one request timed from its start; the loop in
# synthesize_to_file resends what the SDK would have retried.
_TTS_RETRIED_SDK_ERRORS = (openai.APIConnectionError,  # incl. timeouts
                           openai.InternalServerError,
                           openai.RateLimitError)

_now = time.monotonic


class TTSCutOff(Exception):
    """The call ran to OpenAI's cutoff, so its audio is incomplete."""


class TTSSlowCall(Exception):
    """Temporary, #382: the call was cancelled for being too slow."""


class TTSCallFailed(Exception):
    """Temporary, #382: every attempt at a TTS call failed."""


class TTSBadAudio(Exception):
    """The call answered, but not with playable audio: an empty body, or
    one that does not decode as MP3 (e.g. an error message sent with
    HTTP 200). Resent like a slow call; unlike the slow-call handling it
    is not temporary, so it stays when #382's workaround goes."""


class SpeechStopped(Exception):
    """A live call: the person began to speak, so the part is given up.
    ``seconds``: the audio received until then, which is paid."""

    def __init__(self, seconds=0.0):
        super().__init__(f"stopped after {seconds:.1f} s of audio")
        self.seconds = seconds


# The name as speech should say it. "Loore" is read with a long "oo" by
# the speech model; "Lore" sounds right (Peter, 2026-12-08). Only the text
# of the request changes: what is stored and shown keeps "Loore", and a
# chunk's digest is made from the stored text, so audio made before this
# is kept.
_SPOKEN_NAME = re.compile(r"\bloore", re.IGNORECASE)


def _spoken_name(match):
    word = match.group(0)
    return word[:2] + word[3:]      # one "o" less, the letters' case kept


def spoken_text(text):
    """*text* as it is sent to speech: every "Loore" (any case, also in
    "Loore's" and "loore.org") as "Lore"."""
    return _SPOKEN_NAME.sub(_spoken_name, text or "")


# A part that ends inside a sentence, and the one that goes on with it (a
# live call): the speech model leaves 0.05 to 0.6 s of silence before a
# part and 0.1 to 0.9 s after it. INTRODUCED CONSTANTS: what stays of it,
# together about the pause at a comma in one reading (0.2 to 0.6 s,
# measured on five sentences); how much of an end is looked at.
PAUSE_KEPT_BEFORE_MS = 100
PAUSE_KEPT_AFTER_MS = 200
EDGE_MS = 1500
# One frame of the Speech API's MP3 (24 kHz, 128 kbit/s, constant).
MP3_FRAME_MS = 24
MP3_FRAME_BYTES = 384


class SpeechAsReceived:
    """A part's MP3 as it came, for a live call: how long it is follows
    from its size (the rate is constant), so the part is on its way to
    the person before the decoder has started (0.15 to 0.5 s). Decoded for
    the joined file, after the last part."""

    def __init__(self, data):
        self.data = data

    def __len__(self):
        return int(len(self.data) * 1000 / TTS_MP3_BYTES_PER_SEC)

    def decoded(self):
        return AudioSegment.from_file(io.BytesIO(self.data), format="mp3")

    def without_silence(self, start=False, end=False):
        """The same with only a short pause at its *start* or *end*. Whole
        frames are left out, nothing is encoded again; a file that is not
        made of frames of the usual size stays as it is."""
        data = self.data
        if (len(data) % MP3_FRAME_BYTES or not all(
                _is_mp3(data[i:i + 2])
                for i in range(0, len(data), MP3_FRAME_BYTES))):
            return self
        frames = EDGE_MS // MP3_FRAME_MS * MP3_FRAME_BYTES
        if end:
            quiet = _quiet_ms(data[-frames:], at_end=True)
            cut = max(0, quiet - PAUSE_KEPT_AFTER_MS) // MP3_FRAME_MS
            data = data[:len(data) - cut * MP3_FRAME_BYTES]
        if start:
            quiet = _quiet_ms(data[:frames], at_end=False)
            cut = max(0, quiet - PAUSE_KEPT_BEFORE_MS) // MP3_FRAME_MS
            data = data[cut * MP3_FRAME_BYTES:]
        return SpeechAsReceived(data)


def _quiet_ms(data, at_end):
    """The silence at the start or the end of a short piece of MP3, in
    ms: below a twentieth of its loud places, or a floor. 0 when it can't
    be told."""
    import array
    import subprocess
    try:
        pcm = subprocess.run(
            ["ffmpeg", "-v", "quiet", "-f", "mp3", "-i", "pipe:0",
             "-f", "s16le", "-ac", "1", "-ar", "8000", "pipe:1"],
            input=data, capture_output=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    samples = array.array("h", pcm[:len(pcm) // 2 * 2])
    step = 80       # 10 ms
    levels = [max(map(abs, samples[i:i + step]))
              for i in range(0, len(samples) - step + 1, step)]
    if not levels:
        return 0
    loud = sorted(levels)[int(len(levels) * 0.95)]
    floor = max(loud * 0.05, 160)
    if loud <= floor:
        return 0
    for n, level in enumerate(reversed(levels) if at_end else levels):
        if level > floor:
            return n * 10
    return 0


def _is_mp3(data):
    """Whether *data* begins as an MP3 does: a tag, or a frame."""
    return data[:3] == b"ID3" or (
        len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)


def _stream_speech(client, text, path, mark=None, stop=None):
    """One TTS call streamed to *path*; returns its decoded audio. Raises
    TTSCutOff, TTSSlowCall or TTSBadAudio instead of leaving incomplete or
    unplayable audio as the result.

    With *stop* (a live call): SpeechStopped as soon as *stop*() says so,
    and the audio is returned as it came (SpeechAsReceived)."""
    started = _now()
    received = 0
    with client.with_options(max_retries=0).audio.speech \
            .with_streaming_response.create(
        model=TTS_MODEL, input=spoken_text(text), voice=TTS_VOICE,
        timeout=httpx.Timeout(TTS_SLOW_CHECK_SECS, connect=5.0),
    ) as resp:
        request_id = resp.headers.get("x-request-id")
        content_type = resp.headers.get("content-type")
        if stop is not None and stop():
            raise SpeechStopped()
        try:
            with open(path, "wb") as f:
                for data in resp.iter_bytes():
                    if stop is not None and stop():
                        raise SpeechStopped(
                            (received + len(data)) / TTS_MP3_BYTES_PER_SEC)
                    if mark is not None and received == 0:
                        mark("tts_first_byte")
                    f.write(data)
                    received += len(data)
                    elapsed = _now() - started
                    if (elapsed >= TTS_SLOW_CHECK_SECS
                            and received / TTS_MP3_BYTES_PER_SEC
                            < elapsed * TTS_SLOW_MIN_REALTIME):
                        raise TTSSlowCall(
                            f"request {request_id}: "
                            f"{received / TTS_MP3_BYTES_PER_SEC:.1f} s of "
                            f"audio in {elapsed:.0f} s")
        except httpx.TimeoutException:
            raise TTSSlowCall(
                f"request {request_id}: nothing received for "
                f"{TTS_SLOW_CHECK_SECS} s")
    elapsed = _now() - started
    logger.info("TTS call %s: %s chars, %.1f s of audio in %.1f s",
                request_id, len(text), received / TTS_MP3_BYTES_PER_SEC,
                elapsed)
    if elapsed >= TTS_CUTOFF_SECS:
        raise TTSCutOff(
            f"request {request_id} ran {elapsed:.0f} s; audio is cut")
    if received == 0:
        raise TTSBadAudio(
            f"request {request_id}: empty body ({content_type})")
    if mark is not None:
        mark("tts_last_byte")
    if stop is not None:
        data = Path(path).read_bytes()
        if _is_mp3(data):
            return SpeechAsReceived(data)
    return _decode_mp3(path, request_id, received, content_type)


def _decode_mp3(path, request_id, received, content_type):
    """The answer saved at *path* as audio; TTSBadAudio when it isn't MP3.
    Any other decoder failure (e.g. no ffmpeg) is raised as it is: a
    resend would fail the same way."""
    try:
        return AudioSegment.from_file(str(path), format="mp3")
    except CouldntDecodeError as e:
        raise TTSBadAudio(
            f"request {request_id}: {received} bytes ({content_type}) "
            f"that do not decode as MP3") from e


def synthesize_to_file(client, text, path, section_end=False, mark=None,
                       stop=None):
    """One TTS call written to *path* as MP3. Returns the AudioSegment; a
    chunk that closes a chapter gets the chapter-end silence, re-exported
    so chunked playback (which streams the file directly) has it too.
    *mark(stage)*, when given, is called at the first and the last byte
    of the audio (#371 timing).

    A call that is too slow, ran to OpenAI's cutoff, failed with an error
    the SDK would retry (#382), or answered without playable audio (an
    empty body, or one that doesn't decode as MP3) is sent again, to the
    same model; when every attempt fails, the file is removed and
    TTSCallFailed raised, so the chunk fails rather than playing cut or
    broken audio. Only slow calls are reported to Sentry: that count
    tells #382 when OpenAI is fast again. The warning for a failed
    attempt names the request id and the byte count, never the text."""
    attempts = TTS_SLOW_RETRIES + 1
    for attempt in range(1, attempts + 1):
        try:
            segment = (_stream_speech(client, text, path, mark=mark)
                       if stop is None else
                       _stream_speech(client, text, path, mark=mark,
                                      stop=stop))
            break
        except ((TTSSlowCall, TTSCutOff, TTSBadAudio)
                + _TTS_RETRIED_SDK_ERRORS) as e:
            if attempt == attempts:
                Path(path).unlink(missing_ok=True)
                raise TTSCallFailed(
                    f"TTS call failed after {attempts} attempts; "
                    f"last: {e!r}") from e
            slow = isinstance(
                e, (TTSSlowCall, TTSCutOff, openai.APITimeoutError))
            logger.warning("%s (attempt %s of %s, %s chars): %r",
                           "Slow TTS call cancelled" if slow
                           else "TTS call failed, resending",
                           attempt, attempts, len(text), e)
            if slow:
                sentry_sdk.capture_message("Slow TTS call cancelled",
                                           level="warning")
    if section_end:
        if isinstance(segment, SpeechAsReceived):
            segment = segment.decoded()
        segment = segment + AudioSegment.silent(
            duration=CHAPTER_END_SILENCE_MS)
        segment.export(str(path), format="mp3", bitrate=TTS_MP3_BITRATE)
    return segment


def log_tts_cost(user_id, seconds, request_type="tts"):
    """Record the cost of *seconds* of audio made by one TTS call, and
    commit it at once: the call is billed whether or not the rest of the
    job succeeds, and a row left pending would go with a later rollback
    (#526). One row per chunk; every reader sums cost_microdollars.
    *request_type* "tts" counts as something the person did
    (activity.USER_REQUEST_TYPES); speech Loore makes ahead of them (the
    first letters' first message, "cohort_tts") is logged under its own."""
    if seconds <= 0:
        return
    db.session.add(APICostLog(
        user_id=user_id,
        model_id=TTS_MODEL,
        request_type=request_type,
        audio_duration_seconds=seconds,
        cost_microdollars=calculate_audio_cost_microdollars(
            TTS_MODEL, seconds),
    ))
    db.session.commit()


def speech_settings(config=None, voice=""):
    """(engine, model, voice) of the speech made now (TTS_ENGINE, #848).
    *voice*: the one the person chose (speech_voices.reading_voice); only
    the Azure engine has a choice."""
    config = current_app.config if config is None else config
    engine = config.get("TTS_ENGINE") or "speech"
    if engine == "realtime":
        return ("realtime", config.get("TTS_REALTIME_MODEL"),
                config.get("TTS_REALTIME_VOICE"))
    if engine == "elevenlabs":
        return ("elevenlabs", config.get("TTS_ELEVENLABS_MODEL"),
                config.get("TTS_ELEVENLABS_VOICE"))
    if engine == "azure":
        from backend.utils.azure_speech import model_of
        if voice:
            return "azure", model_of(voice), voice
        voice = config.get("TTS_AZURE_VOICE")
        return ("azure", model_of(voice), ",".join(filter(None, (
            voice, config.get("TTS_AZURE_VOICES")))))
    return "speech", TTS_MODEL, TTS_VOICE


def tts_chunk_digest(text, section_end, voice=""):
    """What a chunk's audio is made from, as an HMAC-SHA256 keyed with the
    app's SECRET_KEY: the text, the engine, the model, the voice and
    whether the chapter-end pause is appended. An equal digest means the
    same request, so a retry may keep that chunk's audio (#526). Keyed, so
    the stored value does not stand for the text by itself (as the PDF
    import's duplicate key, #529). None when no secret is set: nothing is
    kept. *voice*: the one the person chose, as the engine reading for them
    was opened with.

    The Speech API engine's digest is the one made before there were two
    engines (no engine name in it), so the chunks of a run that stopped
    before #848 are still kept by its retry. A run retried after the
    engine changed makes all of its parts again with the new engine: one
    audio never mixes two voices (#848)."""
    secret = current_app.config.get("SECRET_KEY")
    if not secret:
        return None
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    engine, model, voice = speech_settings(voice=voice)
    fields = (["tts-chunk", model, voice] if engine == "speech"
              else ["tts-chunk", engine, model, voice])
    msg = "\x00".join(fields + ["chapter-end" if section_end else "", text])
    return hmac.new(secret, msg.encode("utf-8"), hashlib.sha256).hexdigest()


# ── The speech engines (#848, A.237, A.238) ────────────────────────────
# Each makes one part's MP3 at a time and records what it cost: the
# Speech API's by the minute of audio (log_tts_cost), the realtime
# engine's from the tokens each reading reported, ElevenLabs' and Azure's
# by the characters sent; every reading counted, also the ones made again after
# a check. Callers open one engine per
# job (open_speech_engine), call synthesize() for each part and close()
# at the end.

class SpeechAPIEngine:
    """Today's engine: /v1/audio/speech with TTS_MODEL and TTS_VOICE
    (synthesize_to_file), billed per minute. With no *cost_user_id* no
    cost row is written (the benchmark script)."""

    name = "speech"
    # A live call: asked while a part is received; True gives it up.
    stop = None

    def __init__(self, api_key, cost_user_id=None, request_type="tts"):
        self.model, self.voice = TTS_MODEL, TTS_VOICE
        self._client = OpenAI(api_key=api_key)
        self._user_id = cost_user_id
        self._request_type = request_type

    def synthesize(self, text, path, section_end=False, mark=None):
        try:
            segment = synthesize_to_file(
                self._client, text, path, section_end=section_end, mark=mark,
                **({"stop": self.stop} if self.stop is not None else {}))
        except SpeechStopped as e:
            Path(path).unlink(missing_ok=True)
            if self._user_id is not None:
                log_tts_cost(self._user_id, e.seconds, self._request_type)
            raise
        if self._user_id is not None:
            log_tts_cost(self._user_id, len(segment) / 1000.0,
                         self._request_type)
        return segment

    def open(self):
        """Connect ahead (a live call): a request that costs nothing opens
        the connection the first part then uses. A key that may only speak
        is refused, over a connection that is open."""
        try:
            self._client.with_options(max_retries=0, timeout=5.0).models \
                .retrieve(self.model)
        except openai.APIStatusError:
            pass

    def close(self):
        pass


def realtime_check_settings(config):
    """The realtime engine's check thresholds from the config
    (TTS_READ_CHECK_*, config.py)."""
    from backend.utils.realtime_speech import CheckSettings
    d = CheckSettings()

    def get(name, default):
        value = config.get(name)
        return default if value is None else value

    return CheckSettings(
        transcript_min_ratio=get("TTS_READ_CHECK_MIN_RATIO",
                                 d.transcript_min_ratio),
        transcript_max_run=get("TTS_READ_CHECK_MAX_RUN", d.transcript_max_run),
        secs_per_char=get("TTS_READ_CHECK_SECS_PER_CHAR", d.secs_per_char),
        min_fraction=get("TTS_READ_CHECK_MIN_FRACTION", d.min_fraction),
        max_multiple=get("TTS_READ_CHECK_MAX_MULTIPLE", d.max_multiple),
        floor_secs=get("TTS_READ_CHECK_FLOOR_SECS", d.floor_secs),
        max_quiet_secs=get("TTS_READ_CHECK_MAX_QUIET_SECS", d.max_quiet_secs),
        max_inner_quiet_secs=get("TTS_READ_CHECK_MAX_INNER_QUIET_SECS",
                                 d.max_inner_quiet_secs),
        edge_tail_quiet_secs=get("TTS_READ_CHECK_EDGE_TAIL_QUIET_SECS",
                                 d.edge_tail_quiet_secs),
        edge_tail_max_skipped=get("TTS_READ_CHECK_EDGE_TAIL_MAX_SKIPPED",
                                  d.edge_tail_max_skipped),
        edge=bool(get("TTS_READ_CHECK_EDGE", d.edge)),
        edge_secs=get("TTS_READ_CHECK_EDGE_SECS", d.edge_secs),
        edge_words=get("TTS_READ_CHECK_EDGE_WORDS", d.edge_words),
        edge_max_extra=get("TTS_READ_CHECK_EDGE_MAX_EXTRA", d.edge_max_extra),
        edge_min_match=get("TTS_READ_CHECK_EDGE_MIN_MATCH", d.edge_min_match),
        edge_min_words=get("TTS_READ_CHECK_EDGE_MIN_WORDS", d.edge_min_words),
    )


def _report_rejected_reading(message):
    """A rejected reading goes to Sentry as a count (no text): it tells
    how often the model leaves the text."""
    sentry_sdk.capture_message(message, level="warning")


class RealtimeSpeechEngine:
    """Speech by the Realtime API (TTS_REALTIME_MODEL, TTS_REALTIME_VOICE):
    one WebSocket per job, each part read and checked
    (utils/realtime_speech.RealtimeSpeaker), the PCM encoded to MP3 at
    128 kbps. A part that fails every attempt raises TTSCallFailed, as a
    failed Speech API call does, so the job fails the same way (#504's
    error sound, #519's message).

    Every reading is recorded as paid from the tokens it reported (or an
    estimate when it never finished), and each edge check's transcription
    by its seconds; rows of readings that were not kept carry request_ref
    "speech:rejected". With no *cost_user_id* the costs are only kept in
    ``costs`` (the benchmark script)."""

    name = "realtime"

    def __init__(self, api_key, cost_user_id=None, request_type="tts",
                 config=None, connect=None, clock=None):
        from backend.utils.realtime_speech import RealtimeSpeaker, Timeouts
        config = current_app.config if config is None else config
        self.model = config.get("TTS_REALTIME_MODEL")
        self.voice = config.get("TTS_REALTIME_VOICE")
        self._user_id = cost_user_id
        self._request_type = request_type
        self.costs = []
        settings = realtime_check_settings(config)
        self._client = (OpenAI(api_key=api_key, max_retries=0)
                        if settings.edge else None)
        retries = config.get("TTS_READ_CHECK_RETRIES")
        self.speaker = RealtimeSpeaker(
            api_key, self.model, self.voice, settings,
            timeouts=Timeouts(connect=TTS_REALTIME_CONNECT_SECS,
                              idle=TTS_SLOW_CHECK_SECS,
                              slow_check=TTS_SLOW_CHECK_SECS,
                              slow_min_realtime=TTS_SLOW_MIN_REALTIME,
                              cutoff=TTS_CUTOFF_SECS),
            attempts=1 + (2 if retries is None else int(retries)),
            transcribe=self._transcribe if settings.edge else None,
            on_attempt=self._record_reading, on_check=self._record_check,
            connect=connect, report=_report_rejected_reading,
            **({"clock": clock} if clock else {}))

    def synthesize(self, text, path, section_end=False, mark=None):
        from backend.utils.realtime_speech import (
            SAMPLE_RATE, RealtimeSpeechFailed, RealtimeStopped)
        try:
            reading = self.speaker.speak(spoken_text(text), mark=mark)
        except RealtimeStopped as e:
            # Its cost is recorded (_record_reading).
            raise SpeechStopped(e.reading.seconds if e.reading else 0.0
                                ) from None
        except RealtimeSpeechFailed as e:
            Path(path).unlink(missing_ok=True)
            raise TTSCallFailed(str(e)) from e
        pcm = bytes(reading.pcm)
        segment = AudioSegment(data=pcm[:len(pcm) // 2 * 2], sample_width=2,
                               frame_rate=SAMPLE_RATE, channels=1)
        if section_end:
            segment = segment + AudioSegment.silent(
                duration=CHAPTER_END_SILENCE_MS, frame_rate=SAMPLE_RATE)
        segment.export(str(path), format="mp3", bitrate=TTS_MP3_BITRATE)
        logger.info("Realtime speech: %s chars, %.1f s of audio, %s "
                    "reading(s), first audio %.2f s, whole %.2f s",
                    len(text), reading.seconds, len(self.speaker.readings),
                    reading.first_audio_s or 0.0, reading.total_s or 0.0)
        return segment

    def _transcribe(self, wav):
        """One edge-check clip through the transcription model the app
        uses (the same call as tasks/transcription.py). Runs in the
        check's threads: no database here; the cost is recorded by
        _record_check."""
        from backend.utils.recording_limits import TRANSCRIPTION_MODEL
        resp = self._client.audio.transcriptions.create(
            model=TRANSCRIPTION_MODEL, file=("speech-check.wav", wav),
            response_format="text", timeout=TTS_CHECK_TRANSCRIBE_SECS)
        if isinstance(resp, str):
            return resp
        if isinstance(resp, dict):
            return resp.get("text") or ""
        return getattr(resp, "text", None) or str(resp)

    def _record_reading(self, reading, accepted):
        from backend.utils.cost import (
            calculate_realtime_speech_cost_microdollars, realtime_usage_tokens)
        usage, estimated = reading.billed_usage()
        cost = calculate_realtime_speech_cost_microdollars(self.model, usage)
        tokens = realtime_usage_tokens(usage)
        ref = None if accepted else "speech:rejected"
        if estimated:
            ref = f"{ref or 'speech'}:estimated"
        self.costs.append(("reading", cost, accepted, estimated))
        if self._user_id is None:
            return
        db.session.add(APICostLog(
            user_id=self._user_id, model_id=self.model,
            request_type=self._request_type, request_ref=ref,
            input_tokens=tokens["text_in"] + tokens["audio_in"],
            output_tokens=tokens["text_out"] + tokens["audio_out"],
            cache_read_tokens=(tokens["cached_text_in"]
                               + tokens["cached_audio_in"]),
            audio_duration_seconds=reading.seconds,
            cost_microdollars=cost))
        db.session.commit()

    def _record_check(self, clip_seconds):
        from backend.utils.recording_limits import TRANSCRIPTION_MODEL
        seconds = sum(clip_seconds)
        cost = calculate_audio_cost_microdollars(TRANSCRIPTION_MODEL, seconds)
        self.costs.append(("check", cost, True, False))
        if self._user_id is None or seconds <= 0:
            return
        db.session.add(APICostLog(
            user_id=self._user_id, model_id=TRANSCRIPTION_MODEL,
            request_type=self._request_type, request_ref="speech:check",
            audio_duration_seconds=seconds, cost_microdollars=cost))
        db.session.commit()

    @property
    def stop(self):
        """A live call: asked while a part is read; True gives it up."""
        return self.speaker.stop

    @stop.setter
    def stop(self, stopped):
        self.speaker.stop = stopped

    def open(self):
        """Connect ahead (a live call)."""
        self.speaker.open()

    def close(self):
        self.speaker.close()


class _StreamedSpeechEngine:
    """What the engines of the companies that only make speech have in
    common: their ``speaker`` (utils/elevenlabs_speech.Speaker,
    utils/azure_speech.Speaker) returns a part as finished sound, which is
    written as the same MP3 the Speech API sends. A part that fails raises
    TTSCallFailed, as with the other engines.

    Every request the company charges for is recorded; one that was thrown
    away or given up carries request_ref "speech:rejected". With no
    *cost_user_id* the costs are only kept in ``costs`` (the benchmark
    script)."""

    name = label = None
    _failed = ()        # what the speaker raises when a part failed

    @staticmethod
    def _said(text):
        return spoken_text(text)

    def synthesize(self, text, path, section_end=False, mark=None):
        from backend.utils.speech_parts import SAMPLE_RATE, Mp3Writer
        writer = Mp3Writer(path)
        try:
            reading = self.speaker.speak(self._said(text), mark=mark)
        except self._failed as e:
            writer.abort()
            raise TTSCallFailed(str(e)) from e
        except BaseException:
            writer.abort()
            raise
        segment = AudioSegment(data=reading.pcm, sample_width=2,
                               frame_rate=SAMPLE_RATE, channels=1)
        if section_end:
            segment = segment + AudioSegment.silent(
                duration=CHAPTER_END_SILENCE_MS, frame_rate=SAMPLE_RATE)
        writer.write(segment.raw_data)
        logger.info("%s speech %s: %s chars, %.1f s of audio, first audio "
                    "%.2f s, whole %.2f s", self.label,
                    getattr(reading, "request_id", None) or "", len(text),
                    reading.seconds, reading.first_audio_s or 0.0,
                    reading.total_s or 0.0)
        return segment

    def _model_of(self, reading):
        """The name *reading* is priced and recorded under."""
        return self.model

    def _record(self, reading, accepted):
        cost = self._cost(reading)
        self.costs.append(("reading", cost, accepted, False))
        if self._user_id is None:
            return
        db.session.add(APICostLog(
            user_id=self._user_id, model_id=self._model_of(reading),
            request_type=self._request_type,
            request_ref=None if accepted else "speech:rejected",
            audio_duration_seconds=reading.seconds, cost_microdollars=cost))
        db.session.commit()

    @property
    def stop(self):
        """A live call: asked while a part is received; True gives it
        up."""
        return self.speaker.stop

    @stop.setter
    def stop(self, stopped):
        self.speaker.stop = stopped

    @property
    def before_request(self):
        """Called right before every request, also before one that is sent
        again after a wait or a broken answer; raises when the text may
        not be sent any more."""
        return self.speaker.before_request

    @before_request.setter
    def before_request(self, check):
        self.speaker.before_request = check

    def open(self):
        """Connect ahead (a live call)."""
        self.speaker.open()

    def close(self):
        self.speaker.close()


class ElevenLabsSpeechEngine(_StreamedSpeechEngine):
    """Speech by ElevenLabs (TTS_ELEVENLABS_MODEL, TTS_ELEVENLABS_VOICE,
    A.237): one HTTPS connection per job, each part received as raw sound,
    checked and finished (utils/elevenlabs_speech.Speaker). The key is the
    setting's own (ELEVENLABS_API_KEY); every request that was answered
    with sound is paid, by its characters."""

    name = "elevenlabs"
    label = "ElevenLabs"

    def __init__(self, cost_user_id=None, request_type="tts", config=None,
                 **speaker_options):
        from backend.utils.elevenlabs_speech import (
            ElevenLabsSpeechFailed, Speaker, Timeouts)
        config = current_app.config if config is None else config
        self.model = config.get("TTS_ELEVENLABS_MODEL")
        self.voice = config.get("TTS_ELEVENLABS_VOICE")
        self._user_id = cost_user_id
        self._request_type = request_type
        self._forget = bool(config.get("TTS_ELEVENLABS_DELETE_HISTORY", True))
        self.costs = []
        self._failed = ElevenLabsSpeechFailed
        self.speaker = Speaker(
            config.get("ELEVENLABS_API_KEY"), self.model, self.voice,
            keep_nothing=bool(config.get("TTS_ELEVENLABS_NO_LOGGING", True)),
            attempts=TTS_SLOW_RETRIES + 1,
            timeouts=Timeouts(idle=TTS_SLOW_CHECK_SECS,
                              slow_check=TTS_SLOW_CHECK_SECS,
                              slow_min_realtime=TTS_SLOW_MIN_REALTIME,
                              cutoff=TTS_CUTOFF_SECS),
            on_request=self._record,
            on_item=self._note_item if self._forget else None,
            **speaker_options)

    @staticmethod
    def _note_item(item):
        from backend.tasks.speech_history import note_item
        note_item(item)

    def _cost(self, reading):
        from backend.utils.cost import (
            calculate_elevenlabs_speech_cost_microdollars)
        return calculate_elevenlabs_speech_cost_microdollars(
            self.model, reading.chars, reading.credits)

    def close(self):
        from backend.tasks.speech_history import forget_now_or_later
        try:
            if self._forget:
                forget_now_or_later(self.speaker.forget)
        finally:
            self.speaker.close()


class AzureSpeechEngine(_StreamedSpeechEngine):
    """Speech by Microsoft's Azure Speech (TTS_AZURE_VOICE, TTS_AZURE_VOICES,
    A.238; utils/azure_speech.Speaker). The key belongs to one region
    (AZURE_SPEECH_KEY, AZURE_SPEECH_REGION); every request the service
    accepted is paid, by its characters and at the price of the voice that
    read it (HD voices cost more).

    The voice has to be told the language. ``about_reply`` gives the engine
    the text a part belongs to, for the parts that don't show theirs.

    *voice*: the one the person chose (A.259), for everything this engine
    reads; "" is the server's (TTS_AZURE_VOICE, and TTS_AZURE_VOICES for
    single languages). When Microsoft refuses a chosen voice, the server's
    reads the whole job (``voice_refused``)."""

    name = "azure"
    label = "Azure"

    def __init__(self, cost_user_id=None, request_type="tts", config=None,
                 voice="", **speaker_options):
        from backend.utils.azure_speech import (
            AzureSpeechFailed, Speaker, Timeouts, model_of, parse_voices)
        config = current_app.config if config is None else config
        default = (config.get("TTS_AZURE_VOICE"),
                   parse_voices(config.get("TTS_AZURE_VOICES")))
        self.chosen_voice = voice
        self.voice_refused = False
        self.voice = voice or default[0]
        self.model = model_of(self.voice)
        self._user_id = cost_user_id
        self._request_type = request_type
        self.costs = []
        self._failed = AzureSpeechFailed
        self.speaker = Speaker(
            config.get("AZURE_SPEECH_KEY"), config.get("AZURE_SPEECH_REGION"),
            self.voice, voices={} if voice else default[1],
            instead=default if voice and voice != default[0] else None,
            on_voice_refused=self._voice_is_gone,
            timeouts=Timeouts(idle=TTS_SLOW_CHECK_SECS,
                              slow_check=TTS_SLOW_CHECK_SECS,
                              slow_min_realtime=TTS_SLOW_MIN_REALTIME,
                              cutoff=TTS_CUTOFF_SECS),
            on_request=self._record, **speaker_options)

    @staticmethod
    def _said(text):
        # The name is written for the part's language, which the speaker
        # knows (azure_speech.say_name).
        return text

    def _voice_is_gone(self, voice):
        self.voice_refused = True
        logger.warning("Azure refused the chosen voice %s; the server's "
                       "default reads instead", voice)
        # Whoever keeps the list has to know (utils/speech_voices.json).
        sentry_sdk.capture_message(
            f"Azure refused the voice {voice}; the default reads instead",
            level="warning")

    def _model_of(self, reading):
        # Another voice than the engine's reads single languages with
        # TTS_AZURE_VOICES, and everything when the chosen one is refused.
        from backend.utils.azure_speech import model_of
        return model_of(reading.voice)

    def _cost(self, reading):
        from backend.utils.cost import calculate_azure_speech_cost_microdollars
        return calculate_azure_speech_cost_microdollars(
            self._model_of(reading), reading.chars)

    def about_reply(self, reply_text, read_entity):
        """*reply_text*(): the whole text the next parts belong to, or as
        much of it as is written. *read_entity*(): the row it is, for what
        stands before it in its thread. Both are called only when a part
        doesn't show its language, and read for their language only."""
        self.speaker.reply_text = reply_text
        self.speaker.earlier_texts = lambda: texts_before(read_entity())


def open_speech_engine(api_key, cost_user_id=None, request_type="tts",
                       config=None, voice=None):
    """The engine TTS_ENGINE names, for one job. Close it at the end.
    *api_key*: OpenAI's, for its two engines; those of ElevenLabs and Azure come from
    their own settings. *voice*: what speech_voices.reading_voice said for the person
    who has this read; None asks it now, for *cost_user_id*."""
    config = current_app.config if config is None else config
    engine = config.get("TTS_ENGINE") or "speech"
    if engine == "elevenlabs":
        return ElevenLabsSpeechEngine(cost_user_id, request_type,
                                      config=config)
    if engine == "azure":
        if voice is None:
            from backend.utils.speech_voices import reading_voice
            voice = reading_voice(cost_user_id, config)
        return AzureSpeechEngine(cost_user_id, request_type, config=config,
                                 voice=voice)
    if engine == "realtime":
        return RealtimeSpeechEngine(api_key, cost_user_id, request_type,
                                    config=config)
    return SpeechAPIEngine(api_key, cost_user_id, request_type)


def _stored_part(path):
    """The file holding a chunk's audio written to *path*: the plain file
    (left when its encryption failed; encrypted now, as a new part is) or
    its .enc sibling. None when neither exists."""
    if path.is_file():
        return Path(encrypt_file(str(path)))
    enc = path.with_name(path.name + ".enc")
    return enc if enc.is_file() else None


def _kept_parts(rows, digests, part_path, audio_root, entity_label):
    """The audio an earlier run already made for this text (#526), as the
    segments of chunks 0..k-1: the longest run from the first chunk whose
    rows are completed, were made from the same input (*digests*) and
    name the file this run would write. A run that stopped at a failed
    chunk resumes there, so no chunk is made, or paid for, twice. A part
    that can't be read back is made again, and so is everything after it.
    *rows* maps chunk index to the entity's TTSChunk row."""
    kept = []
    for i, digest in enumerate(digests):
        row = rows.get(i)
        path = part_path(i)
        url_path = f"/media/{path.relative_to(audio_root).as_posix()}"
        if (row is None or row.status != 'completed' or digest is None
                or row.text_digest != digest
                or (row.audio_url or "").split("?", 1)[0] != url_path):
            break
        stored = _stored_part(path)
        if stored is None:
            break
        try:
            kept.append(AudioSegment.from_file(
                io.BytesIO(decrypt_file(str(stored))), format="mp3"))
        except Exception as e:
            logger.warning("TTS for %s: chunk %s's audio could not be read "
                           "back, so it is made again (%s)",
                           entity_label, i, type(e).__name__)
            break
    return kept


def _prepare_chunk_rows(chunk_fk, chunk_specs, digests, part_path,
                        audio_root, entity_label):
    """The entity's TTSChunk records for streaming playback (with chapter
    metadata, #145): the chunks an earlier run of this text made are kept
    (#526), and a pending row is added for each other chunk. Every other
    row goes, since it would collide on the chunk index: rows of a run
    for other text, the rest of a run that failed, or a streamed voice
    reply's TTS (#367), whose chunks are cut differently.

    Returns the kept chunks' audio segments and the cache-busting token
    for this run's /media URLs."""
    rows = {r.chunk_index: r for r in TTSChunk.query.filter_by(**chunk_fk)}
    kept = _kept_parts(rows, digests, part_path, audio_root, entity_label)
    keep = len(kept)
    for i, row in rows.items():
        if i >= keep:
            db.session.expunge(row)
    TTSChunk.query.filter_by(**chunk_fk).filter(
        TTSChunk.chunk_index >= keep).delete(synchronize_session=False)
    for i in range(keep):
        rows[i].section_title = chunk_specs[i][1]
        rows[i].section_index = chunk_specs[i][2]
    created = []
    for i in range(keep, len(chunk_specs)):
        _chunk, section_title, section_index = chunk_specs[i]
        tts_chunk = TTSChunk(
            chunk_index=i, status='pending',
            section_index=section_index,
            section_title=section_title,
            text_digest=digests[i],
            **chunk_fk)
        db.session.add(tts_chunk)
        created.append(tts_chunk)
    db.session.commit()
    if keep:
        logger.info(f"Keeping {keep} of {len(chunk_specs)} TTS chunks an "
                    f"earlier run made for {entity_label}")

    # Cache-busting token for the emitted /media URLs. The media path is
    # fixed per entity (…/node/<id>/tts.mp3) and nginx serves /media with a
    # 24h Cache-Control, so after a regenerate the browser would replay the
    # OLD cached file at the identical URL — i.e. the pre-edit text (#66).
    # The first row this run inserts has an id unique to this run, so a
    # `?v=<id>` suffix makes every regeneration a distinct URL. Kept rows
    # keep their URLs: their files don't change. When every chunk is kept,
    # the newest kept row's id serves: the run that inserted it stopped
    # before tts.mp3 was made (a finished run's rows go only with its
    # audio, utils/audio_storage), so no tts.mp3 URL carried it, except a
    # single chunk's own URL, which names the same file.
    if created:
        return kept, created[0].id
    return kept, max((rows[i].id for i in range(keep)), default=None)


# Audio storage root path (matches the one in routes/nodes.py)
import pathlib
AUDIO_STORAGE_ROOT = pathlib.Path(os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()


class TTSTask(Task):
    """Custom task class with error handling for Nodes."""

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        """Called when task fails."""
        node_id = args[0] if args else None
        if node_id:
            with flask_app.app_context():
                node = Node.query.get(node_id)
                if node:
                    node.tts_task_status = 'failed'
                    db.session.commit()
                    logger.error(f"TTS generation failed for node {node_id}: {exc}")


class EntityTTSTask(Task):
    """Task base for entities other than nodes: marks the row failed when
    the task dies. Subclasses name the model."""
    entity_cls = None
    entity_label = "entity"

    def on_failure(self, exc, task_id, args, kwargs, einfo):
        entity_id = args[0] if args else None
        if entity_id:
            with flask_app.app_context():
                entity = self.entity_cls.query.get(entity_id)
                if entity:
                    entity.tts_task_status = 'failed'
                    db.session.commit()
                    logger.error(
                        f"TTS generation failed for {self.entity_label} "
                        f"{entity_id}: {exc}")


class ProfileTTSTask(EntityTTSTask):
    entity_cls = UserProfile
    entity_label = "profile"


class ItemTTSTask(EntityTTSTask):
    entity_cls = ExternalItem
    entity_label = "reference"


def _hidden_for_deletion(kind, row_id):
    """A waiting "Delete all my content" hid this row (#268)."""
    from backend.models import UserDataPurgeHidden
    return db.session.query(UserDataPurgeHidden.id).filter(
        UserDataPurgeHidden.kind == kind,
        UserDataPurgeHidden.row_id == row_id).first() is not None


def _speech_allowed_now(entity, requesting_user_id):
    """privacy.speech_allowed for a job: the row, its owner's account and
    the account that asked (when known), read now."""
    from backend.models import User
    from backend.utils.privacy import speech_allowed
    requester = (db.session.get(User, requesting_user_id)
                 if requesting_user_id else None)
    return speech_allowed(entity, requester)


class SpeechNoLongerAllowed(Exception):
    """While a text was being read aloud, its owner deleted it or set
    AI usage to None: no further part is sent."""


# How many entries before a reply are looked at for its language.
TEXTS_BEFORE = 3


def texts_before(entity):
    """The texts before a node in its thread, the nearest first, for the
    language of a reply that is too short to show its own ("Okay."). Read
    one at a time, only as far as needed. Not a session's instructions:
    their language is Loore's, not the person's. Not an entry whose AI
    usage is None: nothing about it is told to anybody. One that can't be
    decrypted says nothing: a hint must not end a reading."""
    node = entity if isinstance(entity, Node) else None
    for _ in range(TEXTS_BEFORE):
        node = node.parent if node is not None else None
        if node is None:
            return
        if (node.deleted_at is None and node.ai_usage != "none"
                and not node.is_system_prompt):
            try:
                text = node.get_content()
            except Exception as e:  # noqa: BLE001 - see above
                logger.warning("An earlier entry could not be read for its "
                               "language (%s)", type(e).__name__)
                continue
            yield text or ""


def _check_still_allowed(entity, requesting_user_id):
    """Before every request of a job: a long text takes minutes, and what
    its owner decided meanwhile counts from the next part on. Reads the
    rows again (the caller has just committed). Raises
    SpeechNoLongerAllowed; a row that is gone counts as not allowed."""
    from sqlalchemy.orm.exc import ObjectDeletedError
    try:
        allowed = (
            getattr(entity, "deleted_at", None) is None
            and not _hidden_for_deletion(entity.__tablename__, entity.id)
            and _speech_allowed_now(entity, requesting_user_id))
    except ObjectDeletedError:
        allowed = False
    if not allowed:
        raise SpeechNoLongerAllowed()


def _run_entity_tts(task, entity_cls, entity_id, text_of, subdir,
                    chunk_fk_attr, label, audio_storage_root,
                    requesting_user_id):
    """The whole TTS task for an entity that has no original recording
    (profiles, saved references): spend gate, status bookkeeping, the
    shared chunk generator, and failure marking. ``text_of(entity)``
    returns the text to speak; ``subdir(entity)`` the path under
    ``user/<uid>/``."""
    logger.info(f"Starting TTS generation task for {label} {entity_id}")
    with flask_app.app_context():
        entity = entity_cls.query.get(entity_id)
        if not entity and _hidden_for_deletion(entity_cls.__tablename__,
                                               entity_id):
            # "Delete all my content" hid it after the TTS was queued
            # (#268): nothing is spoken. After a restore it offers its
            # speaker again, as after any failed TTS.
            logger.info(f"{label} {entity_id} is hidden for deletion; no TTS")
            from backend.utils.hidden_rows import including_hidden_rows
            with including_hidden_rows():
                hidden = entity_cls.query.get(entity_id)
                if hidden is not None:
                    hidden.tts_task_status = 'failed'
                    db.session.commit()
            return None
        if not entity:
            raise ValueError(f"{entity_cls.__name__} {entity_id} not found")

        from backend.utils.spend import user_is_capped
        if user_is_capped(requesting_user_id or entity.user_id):
            logger.warning(
                "User %s is spend-capped; skipping %s TTS",
                requesting_user_id or entity.user_id, label)
            entity.tts_task_status = 'failed'
            db.session.commit()
            return

        # Checked when the job runs, as for nodes: the setting can change
        # after the job was queued. The row's own ai_usage (a saved
        # reference has none), its account's Default AI usage and the
        # asking account's decide (privacy.speech_allowed).
        if not entity.audio_tts_url and not _speech_allowed_now(
                entity, requesting_user_id):
            logger.info("%s %s: AI usage is none; no speech", label, entity_id)
            entity.tts_task_status = 'failed'
            db.session.commit()
            return {'status': 'refused'}

        entity.tts_task_status = 'processing'
        entity.tts_task_progress = 10
        db.session.commit()

        try:
            if entity.audio_tts_url:
                logger.info(f"TTS already available for {label} {entity_id}")
                entity.tts_task_status = 'completed'
                entity.tts_task_progress = 100
                db.session.commit()
                return {'status': 'completed', 'tts_url': entity.audio_tts_url}

            # Links spoken as their text, addresses short (#461), a code
            # block as one short phrase (#646): the same step as for
            # nodes. The stored text is unchanged.
            text = speak_links(text_of(entity) or "").strip()
            if not text:
                raise ValueError("No content to generate TTS for")

            target_dir = (Path(audio_storage_root)
                          / f"user/{entity.user_id}/{subdir(entity)}")
            url = _generate_tts_chunks(
                task, entity, text, target_dir, audio_storage_root,
                chunk_fk_attr, f"{label} {entity_id}",
                requesting_user_id=requesting_user_id)

            entity.audio_tts_url = url
            entity.tts_task_status = 'completed'
            entity.tts_task_progress = 100
            db.session.commit()
            logger.info(f"TTS generation successful for {label} {entity_id}")
            return {'status': 'completed', 'tts_url': url}

        except SpeechNoLongerAllowed:
            _end_refused(entity_cls, entity_id, f"{label} {entity_id}")
            return {'status': 'refused'}

        except Exception as e:
            logger.error(
                f"TTS generation error for {label} {entity_id}: {e}",
                exc_info=True)
            entity.tts_task_status = 'failed'
            db.session.commit()
            raise


def _end_refused(entity_cls, entity_id, entity_label):
    """A job stopped by _check_still_allowed ends as one refused at its
    start. The row may be gone."""
    logger.info("%s: deleted or AI usage set to none while it was read "
                "aloud; stopped", entity_label)
    db.session.rollback()
    entity = db.session.get(entity_cls, entity_id)
    if entity is not None:
        entity.tts_task_status = 'failed'
        db.session.commit()


def _generate_tts_chunks(task, entity, text, target_dir, audio_storage_root,
                         chunk_fk_attr, entity_label,
                         requesting_user_id=None, cost_type="tts"):
    """
    Shared TTS generation logic for both nodes and profiles.

    Handles text chunking, TTSChunk record creation, audio generation,
    encryption, concatenation, and cost logging (one row per chunk, as
    each is made). Chunks an earlier run of the same text already made
    are kept, not made again (#526).

    Both Node and UserProfile expose the same interface:
    tts_task_progress, audio_tts_url, user_id.

    Args:
        task: Celery task instance (for update_state)
        entity: Node or UserProfile model instance
        text: Text content to generate TTS for
        target_dir: Path to store audio files
        audio_storage_root: Root path for computing relative media URLs
        chunk_fk_attr: TTSChunk FK column name ('node_id' or 'profile_id')
        entity_label: Human-readable label for logging

    Returns:
        Final media URL string (e.g. '/media/user/1/node/2/tts.mp3')
    """
    AUDIO_ROOT = Path(audio_storage_root)

    # The key of the engine TTS_ENGINE names
    api_key = get_speech_key(flask_app.config)
    if not api_key:
        raise ValueError(
            "The speech engine's API key is not configured "
            "(OPENAI_API_KEY_CHAT or OPENAI_API_KEY; with "
            "TTS_ENGINE=elevenlabs, ELEVENLABS_API_KEY; with "
            "TTS_ENGINE=azure, AZURE_SPEECH_KEY)"
        )

    task.update_state(
        state='PROGRESS', meta={'progress': 20, 'status': 'Preparing'}
    )
    entity.tts_task_progress = 20
    db.session.commit()

    target_dir.mkdir(parents=True, exist_ok=True)
    final_path = target_dir / "tts.mp3"

    # Chunk text
    task.update_state(
        state='PROGRESS', meta={'progress': 30, 'status': 'Processing text'}
    )
    entity.tts_task_progress = 30
    db.session.commit()

    chunk_specs = section_aware_chunk_text(text)
    chunks = [c for c, _title, _idx in chunk_specs]
    logger.info(
        f"Text split into {len(chunks)} chunks for TTS "
        f"for {entity_label} (sizes: {[len(c) for c in chunks]}, "
        f"sections: {len({s for _, _, s in chunk_specs})})"
    )

    # Chunks that close a chapter (a different section follows) get
    # trailing silence appended (#145 v3).
    section_end_indices = {
        i for i in range(len(chunk_specs) - 1)
        if chunk_specs[i][2] != chunk_specs[i + 1][2]
    }
    single = len(chunks) == 1

    def part_path(i):
        # A single chunk is written straight to the final file.
        return final_path if single else target_dir / f"tts_chunk_{i}.mp3"

    # The voice of the person who has it read, asked once: a change of the
    # setting from here on counts for the next reading (A.259).
    from backend.utils.speech_voices import reading_voice
    cost_user_id = requesting_user_id or entity.user_id
    voice = reading_voice(cost_user_id, flask_app.config)
    digests = [tts_chunk_digest(chunk, i in section_end_indices, voice)
               for i, chunk in enumerate(chunks)]

    chunk_fk = {chunk_fk_attr: entity.id}
    # The speech this run replaces may still be playing. Mark its folders
    # changed, so the nightly sweep (utils/audio_sweep.py) waits a day
    # before it deletes the old files this run does not overwrite.
    from backend.utils.audio_storage import mark_speech_superseded
    old_urls = [entity.audio_tts_url] + [
        u for (u,) in db.session.query(TTSChunk.audio_url).filter_by(**chunk_fk)]
    mark_speech_superseded(entity, old_urls, root=AUDIO_ROOT)
    kept_segments, cache_bust = _prepare_chunk_rows(
        chunk_fk, chunk_specs, digests, part_path, AUDIO_ROOT, entity_label)
    keep = len(kept_segments)
    _bust = (lambda url: f"{url}?v={cache_bust}") if cache_bust else (lambda url: url)

    # The engine TTS_ENGINE names (#848): it makes each part and records
    # what each cost as it is made (#526).
    engine = (None if single and keep else
              open_speech_engine(api_key, cost_user_id, cost_type,
                                 voice=voice))

    def look_again():
        db.session.commit()     # the rows are read again
        _check_still_allowed(entity, requesting_user_id)
    if hasattr(engine, "before_request"):
        engine.before_request = look_again
    if hasattr(engine, "about_reply"):
        engine.about_reply(lambda: text, lambda: entity)
    try:
        if single and keep:
            logger.info(f"TTS audio for {entity_label} was already made")

        elif single:
            # Single chunk: direct streaming to MP3
            task.update_state(
                state='PROGRESS',
                meta={'progress': 40, 'status': 'Generating audio'}
            )
            entity.tts_task_progress = 40
            db.session.commit()

            _check_still_allowed(entity, requesting_user_id)
            segment = engine.synthesize(chunks[0], final_path)
            chunk_duration = len(segment) / 1000.0
            encrypt_file(str(final_path))

            tts_chunk = TTSChunk.query.filter_by(
                chunk_index=0, **chunk_fk
            ).first()
            if tts_chunk:
                rel_path = final_path.relative_to(AUDIO_ROOT)
                tts_chunk.audio_url = _bust(f"/media/{rel_path.as_posix()}")
                tts_chunk.duration = chunk_duration
                tts_chunk.status = 'completed'
                tts_chunk.completed_at = datetime.utcnow()
                db.session.commit()

        else:
            # Multiple chunks: generate parts for streaming playback, after
            # the kept ones
            segments = list(kept_segments)
            chunk_progress_step = 50 / len(chunks)

            for i, chunk in enumerate(chunks):
                if i < keep:
                    continue
                progress = 40 + int((i + 1) * chunk_progress_step)
                task.update_state(
                    state='PROGRESS',
                    meta={
                        'progress': progress,
                        'status': f'Generating audio chunk {i+1}/{len(chunks)}'
                    }
                )
                entity.tts_task_progress = progress

                tts_chunk = TTSChunk.query.filter_by(
                    chunk_index=i, **chunk_fk
                ).first()
                if tts_chunk:
                    tts_chunk.status = 'processing'
                db.session.commit()

                path = part_path(i)

                _check_still_allowed(entity, requesting_user_id)
                segment = engine.synthesize(
                    chunk, path, section_end=i in section_end_indices)
                chunk_duration = len(segment) / 1000.0
                segments.append(segment)

                if tts_chunk:
                    rel_path = path.relative_to(AUDIO_ROOT)
                    tts_chunk.audio_url = _bust(f"/media/{rel_path.as_posix()}")
                    tts_chunk.duration = chunk_duration
                    tts_chunk.status = 'completed'
                    tts_chunk.completed_at = datetime.utcnow()
                    db.session.commit()

                encrypt_file(str(path))

            # Concatenate all segments into final file
            task.update_state(
                state='PROGRESS',
                meta={'progress': 90, 'status': 'Combining audio'}
            )
            entity.tts_task_progress = 90
            db.session.commit()

            combined = sum(segments)
            # At the parts' rate: the encoder's default for 24 kHz mono
            # is 32 kbps, and a replay would sound worse than the parts.
            combined.export(final_path, format="mp3",
                            bitrate=TTS_MP3_BITRATE)
            encrypt_file(str(final_path))
    finally:
        if engine is not None:
            engine.close()

    # Finalize
    task.update_state(
        state='PROGRESS', meta={'progress': 95, 'status': 'Finalizing'}
    )
    entity.tts_task_progress = 95
    db.session.commit()

    rel_path = final_path.relative_to(AUDIO_ROOT)
    return _bust(f"/media/{rel_path.as_posix()}")


@celery.task(base=TTSTask, bind=True)
def generate_tts_audio(self, node_id: int, audio_storage_root: str,
                       requesting_user_id: int = None,
                       cost_type: str = "tts"):
    """
    Asynchronously generate TTS audio for a node.

    Args:
        node_id: Database ID of the node
        audio_storage_root: Root directory for audio storage
        requesting_user_id: ID of the user who requested TTS (for cost attribution)
        cost_type: the cost rows' request_type (log_tts_cost)
    """
    logger.info(f"Starting TTS generation task for node {node_id}")

    with flask_app.app_context():
        node = Node.query.get(node_id)
        if not node:
            raise ValueError(f"Node {node_id} not found")
        if _hidden_for_deletion("node", node_id):
            # "Delete all my content" hid it after the TTS was queued
            # (#268): nothing is spoken. After a restore the node offers
            # its speaker again, as after any failed TTS.
            logger.info("Node %s is hidden for deletion; no TTS", node_id)
            node.tts_task_status = 'failed'
            db.session.commit()
            return {'node_id': node_id, 'status': 'on_hold'}

        from backend.utils.spend import user_is_capped
        if user_is_capped(requesting_user_id or node.user_id):
            logger.warning(
                "User %s is spend-capped; skipping node TTS",
                requesting_user_id or node.user_id)
            node.tts_task_status = 'failed'
            db.session.commit()
            return

        # Checked when the job runs: the node's ai_usage or an account's
        # setting may have changed since it was queued, and not every
        # caller goes through the route.
        if not node.audio_tts_url and not _speech_allowed_now(
                node, requesting_user_id):
            logger.info("Node %s: ai_usage is none; no speech", node_id)
            node.tts_task_status = 'failed'
            db.session.commit()
            return {'node_id': node_id, 'status': 'refused'}

        node.tts_task_status = 'processing'
        node.tts_task_progress = 10
        db.session.commit()

        try:
            if node.audio_original_url:
                raise ValueError("Original audio exists – TTS not required")

            if node.audio_tts_url:
                logger.info(f"TTS already available for node {node_id}")
                node.tts_task_status = 'completed'
                node.tts_task_progress = 100
                db.session.commit()
                return {
                    'node_id': node_id,
                    'status': 'completed',
                    'tts_url': node.audio_tts_url
                }

            # Microsoft's voice is told which passages are marked as another
            # language; the others get the text without marks.
            text = _node_spoken_text(
                language_marks.tagged(node.get_raw_content())
                if language_marks.are_on(current_app.config)
                else node.get_content(), node.tool_calls_meta)
            if not text:
                logger.info(f"No text to speak for node {node_id}, skipping TTS")
                node.tts_task_status = 'completed'
                node.tts_task_progress = 100
                db.session.commit()
                return {
                    'node_id': node_id,
                    'status': 'completed',
                    'tts_url': None,
                    'skipped': True,
                }

            target_dir = (
                Path(audio_storage_root)
                / f"user/{node.user_id}/node/{node.id}"
            )

            url = _generate_tts_chunks(
                self, node, text, target_dir, audio_storage_root,
                'node_id', f"node {node_id}",
                requesting_user_id=requesting_user_id,
                cost_type=cost_type,
            )

            node.audio_tts_url = url
            node.audio_mime_type = "audio/mpeg"
            node.tts_task_status = 'completed'
            node.tts_task_progress = 100
            db.session.commit()

            logger.info(f"TTS generation successful for node {node_id}")
            return {
                'node_id': node_id,
                'status': 'completed',
                'tts_url': url
            }

        except SpeechNoLongerAllowed:
            _end_refused(Node, node_id, f"node {node_id}")
            return {'node_id': node_id, 'status': 'refused'}

        except Exception as e:
            logger.error(
                f"TTS generation error for node {node_id}: {e}",
                exc_info=True
            )
            node.tts_task_status = 'failed'
            db.session.commit()
            raise


@celery.task(base=ProfileTTSTask, bind=True)
def generate_tts_audio_for_profile(self, profile_id: int,
                                   audio_storage_root: str,
                                   requesting_user_id: int = None):
    """Asynchronously generate TTS audio for a user profile."""
    result = _run_entity_tts(
        self, UserProfile, profile_id,
        text_of=lambda p: p.get_content() or "",
        subdir=lambda p: f"profile/{p.id}",
        chunk_fk_attr='profile_id', label="profile",
        audio_storage_root=audio_storage_root,
        requesting_user_id=requesting_user_id)
    return {'profile_id': profile_id, **result} if result else None


@celery.task(base=ItemTTSTask, bind=True)
def generate_tts_audio_for_item(self, item_id: int, audio_storage_root: str,
                                requesting_user_id: int = None):
    """Generate TTS for a saved reference (#232), read as title then text."""
    def text_of(item):
        text = (item.get_content() or "").strip()
        title = (item.title or "").strip()
        if title and not text.lower().startswith(title.lower()):
            # Speak the title first unless the text already opens with it
            # (Readability keeps it as the first heading).
            text = f"# {title}\n\n{text}"
        return text

    result = _run_entity_tts(
        self, ExternalItem, item_id, text_of=text_of,
        subdir=lambda i: f"item/{i.id}",
        chunk_fk_attr='item_id', label="reference",
        audio_storage_root=audio_storage_root,
        requesting_user_id=requesting_user_id)
    return {'item_id': item_id, **result} if result else None
