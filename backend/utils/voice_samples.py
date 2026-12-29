"""The samples of the voices people choose from (A.259).

Every voice reads the same few sentences once, with the speech engine that
reads everything else, so all are equally loud and sound as they will. The
files stay on the server; listening to them asks nobody for speech.

``<AUDIO_STORAGE_PATH>/shared/voice-samples/<id>.mp3`` and, beside them,
``samples.json``: {id: {"seconds", "volume", "v"}}. *v* changes with the
file, for the browser's cache. ``flask voice-samples`` makes them
(backend/voices_cli.py).
"""
import hashlib
import json
import os
import pathlib
import uuid

# The sentences of the listening test of 2026-12-29.
SAMPLE_TEXT = (
    "That walk by the river after the rain sounds like it gave you room to "
    "breathe. It makes sense that the decision felt clearer out there, away "
    "from your desk. What made you sure it was time to go?")


class SampleFailed(Exception):
    """No sample was made. Its text says why, without the service's own
    words."""


def folder():
    root = pathlib.Path(
        os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve()
    return root / "shared" / "voice-samples"


def index():
    """{id: {"seconds", "volume", "v"}} of the samples there are."""
    try:
        found = json.loads((folder() / "samples.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def path_of(voice):
    return folder() / f"{voice.id}.mp3"


def url_of(voice, sample):
    return f"/api/voices/{voice.id}.mp3?v={sample.get('v', '')}"


def missing(voices):
    have = index()
    return [v for v in voices if v.id not in have or not path_of(v).exists()]


def price_usd(voices):
    """What making the samples of *voices* costs."""
    from backend.utils.azure_speech import model_of
    from backend.utils.cost import calculate_azure_speech_cost_microdollars
    return sum(calculate_azure_speech_cost_microdollars(
        model_of(v.voice), len(SAMPLE_TEXT)) for v in voices) / 1e6


def _put_in_index(voice_id, entry):
    path = folder() / "samples.json"
    now = {**index(), voice_id: entry}
    aside = path.with_name(f".{path.name}-{uuid.uuid4().hex}")
    aside.write_text(json.dumps(now, indent=1, sort_keys=True), "utf-8")
    os.replace(aside, path)


def make(voice):
    """One voice's sample, made and kept: one paid request. Returns its
    seconds; raises SampleFailed."""
    from backend.tasks.tts import TTSCallFailed, open_speech_engine
    folder().mkdir(parents=True, exist_ok=True)
    aside = folder() / f".{voice.id}-{uuid.uuid4().hex}.mp3"
    engine = open_speech_engine(None, voice=voice.voice)
    try:
        seconds = len(engine.synthesize(SAMPLE_TEXT, aside)) / 1000.0
        if engine.voice_refused:
            # The default read it: a sample of another voice.
            raise SampleFailed("Microsoft doesn't have this voice")
        v = hashlib.sha256(aside.read_bytes()).hexdigest()[:12]
        os.replace(aside, path_of(voice))
    except TTSCallFailed as e:
        raise SampleFailed(str(e)) from e
    finally:
        engine.close()
        aside.unlink(missing_ok=True)
    # Equally loud already: the engine's finish sees to it.
    _put_in_index(voice.id, {"seconds": round(seconds, 1), "volume": 1, "v": v})
    return seconds
