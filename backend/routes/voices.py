"""Loore's voice, for the page where a person chooses it (A.259).

GET /api/voices            the voices, the default and the person's choice
GET /api/voices/<id>.mp3   a voice's sample, a file made beforehand

Saving the choice is PUT /api/dashboard/user {"speech_voice": id or null}.

Both answer 404 while there is nothing to choose: the server speaks with
another engine, or the samples aren't made yet (`flask voice-samples`). The
clients then show neither the page nor the row that leads to it.
"""
from flask import Blueprint, jsonify, request, send_file
from flask_login import current_user, login_required

from backend.utils import speech_voices, voice_samples

voices_bp = Blueprint("voices_bp", __name__)

SAMPLE_KEPT_SECS = 30 * 24 * 3600


@voices_bp.route("", methods=["GET"])
@login_required
def get_voices():
    """{"current": id or null, "default": id, "text": what the samples say,
    "voices": [{"id", "name", "sex", "home", "kind", "sample", "volume",
    "seconds"}]}.

    ``current`` is null for a person who never chose. An id that isn't
    among the voices was taken off the list: the default reads. ``sex`` is
    null where Microsoft doesn't say. Offered are the voices with a sample;
    the default and the person's own are named in any case, with ``sample``
    null while there is none."""
    default = (speech_voices.default_voice()
               if speech_voices.choice_is_on() else None)
    samples = voice_samples.index() if default else {}
    if not samples:
        return jsonify({"error": "There is no choice of voices."}), 404
    current = current_user.speech_voice
    voices = []
    for voice in speech_voices.listed():
        sample = samples.get(voice.id)
        if sample is None and voice.id not in (default.id, current):
            continue
        sample = sample or {}
        voices.append({
            "id": voice.id, "name": voice.name, "sex": voice.sex,
            "home": voice.home, "kind": voice.kind,
            "sample": (voice_samples.url_of(voice, sample)
                       if sample else None),
            "volume": sample.get("volume", 1),
            "seconds": sample.get("seconds")})
    return jsonify({"current": current, "default": default.id,
                    "text": voice_samples.SAMPLE_TEXT, "voices": voices}), 200


@voices_bp.route("/<voice_id>.mp3", methods=["GET"])
@login_required
def get_sample(voice_id):
    voice = (speech_voices.by_id(voice_id)
             if speech_voices.choice_is_on() else None)
    path = voice_samples.path_of(voice) if voice else None
    if path is None or not path.is_file():
        return jsonify({"error": "Not found"}), 404
    kept = voice_samples.index().get(voice.id, {}).get("v")
    return send_file(
        str(path), mimetype="audio/mpeg",
        max_age=(SAMPLE_KEPT_SECS
                 if kept and request.args.get("v") == kept else 0))
