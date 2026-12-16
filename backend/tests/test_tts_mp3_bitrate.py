"""Every MP3 Loore writes from a reply's speech keeps 128 kbps (the
first-visit stories, 2026-12-14).

OpenAI's parts arrive at 128 kbps. pydub's export without a bitrate
leaves the rate to the encoder, whose default for 24 kHz mono is
32 kbps: the joined file of a reply (what a replay plays) and a part
re-encoded with a chapter's closing silence sounded worse than the first
play. Every export names TTS_MP3_BITRATE now.

The source check reads the two modules' syntax (no import of the Celery
task module). The encoding check joins two short real segments through
the voice turn's join and reads the file's rate with ffprobe; it is
skipped where ffmpeg is not installed.
"""
import ast
import json
import pathlib
import shutil
import subprocess
import sys
import types

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
SOURCES = [BACKEND / "tasks" / "tts.py", BACKEND / "utils" / "tts_stream.py"]


def _bitrate_constant():
    tree = ast.parse((BACKEND / "tasks" / "tts.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "TTS_MP3_BITRATE"
                for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("TTS_MP3_BITRATE is not defined in tasks/tts.py")


def _mp3_exports(path):
    """The `.export(..., format="mp3", ...)` calls of the module at *path*:
    (line, {keyword: value node})."""
    calls = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "export"):
            continue
        kw = {k.arg: k.value for k in node.keywords}
        fmt = kw.get("format")
        if isinstance(fmt, ast.Constant) and fmt.value == "mp3":
            calls.append((node.lineno, kw))
    return calls


def test_the_rate_is_128_kbps_as_the_parts_arrive():
    assert _bitrate_constant() == "128k"


@pytest.mark.parametrize("path", SOURCES, ids=lambda p: p.name)
def test_every_mp3_export_names_the_rate(path):
    calls = _mp3_exports(path)
    assert calls, f"no MP3 export found in {path.name}"
    for line, kw in calls:
        rate = kw.get("bitrate")
        assert isinstance(rate, ast.Name) and rate.id == "TTS_MP3_BITRATE", (
            f"{path.name}:{line} exports an MP3 without "
            f"bitrate=TTS_MP3_BITRATE")


def test_the_three_exports_that_had_no_rate_are_covered():
    """The joined file of a reply (the batch task's and a voice turn's)
    and a part with a chapter's closing silence."""
    assert len(_mp3_exports(SOURCES[0])) >= 3
    assert len(_mp3_exports(SOURCES[1])) >= 1


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
                    reason="ffmpeg is not installed here")
def test_a_voice_turns_joined_file_plays_at_128_kbps(tmp_path, monkeypatch):
    from pydub import AudioSegment
    from pydub.generators import Sine
    from backend.utils.tts_stream import OpenAITTSAudio

    # join() reads the rate from the task module; its value, without
    # loading the Celery task module here.
    monkeypatch.setitem(sys.modules, "backend.tasks.tts", types.SimpleNamespace(
        TTS_MP3_BITRATE=_bitrate_constant()))
    part = (Sine(220).to_audio_segment(duration=1500)
            .set_frame_rate(24000).set_channels(1))
    path = tmp_path / "tts.mp3"
    OpenAITTSAudio.join([part, part + AudioSegment.silent(
        duration=300, frame_rate=24000)], path)

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=bit_rate,sample_rate,channels",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=True)
    stream = json.loads(out.stdout)["streams"][0]
    assert int(stream["sample_rate"]) == 24000
    assert int(stream["channels"]) == 1
    # Not the encoder's 32 kbps default for 24 kHz mono.
    assert int(stream["bit_rate"]) == 128000
