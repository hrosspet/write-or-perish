"""The approval announcement as its own audio clip (Peter, 2026-11-12):

"the announcement should be TTSed as a separate chunk and appended to the
queue. So that when it's not pending, it's not voiced out anymore"

A Voice reply whose write calls wait for the user's approval is followed by
one fixed sentence. It is not part of the reply's audio: the players append
this clip after the reply's last chunk while the reply's calls wait
(GET /api/voice/approval-announcement), and drop it once they are decided.

The sentence is fixed, so there are two clips (one change / several),
made once with the reply's TTS model and voice (the one the person chose,
A.259, so a set of clips for each voice somebody uses) and kept on disk:
``<AUDIO_STORAGE_PATH>/shared/announcements/<variant>-<key>.mp3`` with a
``.json`` holding its duration. *key* hashes the TTS model, the voice and
the text, so a change of any of them makes a new clip on the next request
(the old file stays, unused): switching TTS_ENGINE to another engine
makes each clip once more (#848). The text is no one's content, so the
file is not encrypted. Making a clip is billed to the user whose request
made it.

When a clip can't be made (no TTS key, a provider error) the answer has no
clip: the reply plays alone, and the dialog and the record block work as
before.

The refusals of a Voice turn are said the same way (#651): one fixed
sentence per refusal (utils/voice_refusals), its own cached clip per
voice (``refusal-<code>-<key>.mp3`` beside the announcements), served by
GET /api/voice/refusal/<code>.mp3 and played by the clients when a turn
is refused, never as part of a reply's audio.
"""
import functools
import hashlib
import json
import logging
import os
import pathlib
import uuid

from flask import current_app

logger = logging.getLogger(__name__)

ANNOUNCEMENT_TEXTS = {
    "one": ("A change to your data is waiting. Approve or reject it on the "
            "screen to continue."),
    "several": ("Changes to your data are waiting. Approve or reject them "
                "on the screen to continue."),
}


# What a clip says: the approval announcement, or a refused Voice turn.
ANNOUNCEMENT = "approval-announcement"
REFUSAL = "voice-refusal"


def _texts(kind):
    if kind == REFUSAL:
        from backend.utils.voice_refusals import SPOKEN_REFUSALS
        return SPOKEN_REFUSALS
    return ANNOUNCEMENT_TEXTS


def variant_for(count):
    """The clip for *count* waiting calls."""
    return "one" if count == 1 else "several"


class Clip:
    def __init__(self, variant, key, path, duration, kind=ANNOUNCEMENT):
        self.variant = variant
        self.key = key
        self.path = path
        self.duration = duration
        self.kind = kind

    @property
    def url(self):
        """Where the players fetch it (routes/voice.py). *v* changes with
        the clip, so a browser never plays a cached older one."""
        if self.kind == REFUSAL:
            return f"/api/voice/refusal/{self.variant}.mp3?v={self.key}"
        return (f"/api/voice/approval-announcement/{self.variant}.mp3"
                f"?v={self.key}")


def _tts_settings(voice=""):
    """The reply's TTS model and voice: the configured engine's
    (tasks/tts.speech_settings, #848), or the *voice* the person chose.
    With the Speech API engine these are what they always were, so its
    clips keep their keys; another engine's model and voice make new keys,
    so each clip is made once more with the new voice."""
    from backend.tasks.tts import speech_settings
    _engine, model, voice = speech_settings(voice=voice)
    return model, voice


def _synthesize(text, path, user_id, voice=""):
    """The clip made into *path* by the configured speech engine, as the
    reply's chunks are made; returns the audio's seconds. The engine
    records the cost, billed to *user_id*. Raises when there is no TTS
    key or the speech fails."""
    from backend.tasks.tts import open_speech_engine
    from backend.utils.api_keys import get_speech_key
    api_key = get_speech_key(current_app.config)
    if not api_key:
        raise RuntimeError("no TTS key")
    engine = open_speech_engine(api_key, user_id, voice=voice)
    try:
        segment = engine.synthesize(text, path)
    finally:
        engine.close()
    return len(segment) / 1000.0


def _clip_dir():
    root = pathlib.Path(
        os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()
    return root / "shared" / "announcements"


def clip_key(variant, kind=ANNOUNCEMENT, voice=""):
    model, voice = _tts_settings(voice)
    raw = "\x00".join([kind, model, voice, _texts(kind)[variant]])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _file_name(variant, kind, key):
    # The announcements keep the file names they had before the refusals.
    return (f"{variant}-{key}" if kind == ANNOUNCEMENT
            else f"refusal-{variant}-{key}")


def _stored_clip(variant, kind, voice):
    """The clip on disk in this voice, or None."""
    key = clip_key(variant, kind, voice)
    name = _file_name(variant, kind, key)
    path = _clip_dir() / f"{name}.mp3"
    meta = _clip_dir() / f"{name}.json"
    if path.exists() and meta.exists():
        try:
            duration = float(json.loads(meta.read_text())["duration"])
            return Clip(variant, key, path, duration, kind)
        except (ValueError, KeyError, TypeError, OSError):
            logger.warning("Spoken clip %s: unreadable duration; making it "
                           "again", path.name)
    return None


def ensure_clip(variant, user_id, kind=ANNOUNCEMENT, make=True):
    """The cached clip of *variant* in the voice *user_id* hears, made now
    if there is none yet; None when it can't be made (logged). *make*
    False: only a clip already on disk, never a speech request (an account
    whose Default AI usage is None sends nothing to a provider; serving a
    stored file is not a request).

    Where a chosen voice (A.259) has no clip and none can be made, the one
    in the server's voice is given, if it is there."""
    from backend.utils.speech_voices import reading_voice
    texts = _texts(kind)
    if variant not in texts:
        return None
    voice = reading_voice(user_id)
    clip = _stored_clip(variant, kind, voice)
    if clip is not None:
        return clip
    in_default = functools.partial(
        _stored_clip, variant, kind, "") if voice else lambda: None
    if not make:
        return in_default()
    key = clip_key(variant, kind, voice)
    name = _file_name(variant, kind, key)
    folder = _clip_dir()
    path = folder / f"{name}.mp3"
    meta = folder / f"{name}.json"
    folder.mkdir(parents=True, exist_ok=True)
    # Written aside and moved in place: two first requests at once each
    # make a whole file, and a reader never sees half of one.
    tmp = folder / f".{name}-{uuid.uuid4().hex}.mp3"
    try:
        duration = _synthesize(texts[variant], tmp, user_id, voice)
    except Exception as e:  # noqa: BLE001 - the reply plays alone
        tmp.unlink(missing_ok=True)
        logger.warning("Spoken clip %s (%s) could not be made: %s",
                       variant, kind, type(e).__name__)
        return in_default()
    meta.write_text(json.dumps({"duration": duration}))
    os.replace(tmp, path)
    return Clip(variant, key, path, duration, kind)


def ensure_refusal_clip(code, user_id, make=True):
    """The cached clip of the refusal *code* (utils/voice_refusals), made
    now if there is none yet (unless *make* is False); None for an unknown
    code or when it can't be had (the clients then say the sentence with
    the device's speech)."""
    return ensure_clip(code, user_id, kind=REFUSAL, make=make)
