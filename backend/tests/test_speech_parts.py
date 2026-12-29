"""What Loore does itself around a voice that only reads
(utils/speech_parts.py, A.238): the text without the marks of its
formatting, the sound's loudness and the quiet at its ends, the MP3 written.

``sound``, ``Clock``, ``_set`` and ``_hostile_lines`` are used by
test_azure_speech.py too.
"""
import shutil
import time
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from pydub import AudioSegment

from backend.tests.test_speech_engine_switch import _db
from backend.utils import speech_parts as sp

RATE = sp.SAMPLE_RATE
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                  reason="encoding needs ffmpeg")


def sound(seconds, db=-24.0, before=0.05, after=0.2):
    """A tone that comes and goes like syllables, at *db*, with quiet at
    both ends; 16-bit PCM."""
    t = np.arange(int(seconds * RATE)) / RATE
    wave = np.sin(2 * np.pi * 180 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    wave *= 10 ** (db / 20) / np.sqrt((wave ** 2).mean())
    quiet = [np.zeros(int(s * RATE)) for s in (before, after)]
    out = np.concatenate([quiet[0], wave, quiet[1]])
    return (np.clip(out, -1, 1) * 32767).astype("<i2").tobytes()


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def _set(row_class, row_id, **values):
    """Changed as another process changes it: the job's session still
    holds the old values."""
    table = row_class.__table__
    _db.session.execute(
        table.update().where(table.c.id == row_id).values(**values))


# ── The text as it is sent ──────────────────────────────────────────────

@pytest.mark.parametrize("written, said", [
    ("The café (the one by the river) opens.",
     "The café, the one by the river, opens."),
    ("He left. (He came back.) Then it rained.",
     "He left. He came back. Then it rained."),
    ("It ends (at last).", "It ends, at last."),
    ("Two entry(s) here.", "Two entry(s) here."),
    ("[sighs] I know.", "sighs, I know."),
    ("**Bold**, *it*, _low_, snake_case, 2*3 and 5 * 4.",
     "Bold, it, low, snake_case, 2*3 and 5 * 4."),
    ("# Next steps\n\n- [ ] Call Marit\n* Sign\n2. Rest",
     "Next steps.\n\nCall Marit.\nSign.\n2. Rest."),
    ("| Day | Level |\n|---|---|\n| Monday | 212 cm |",
     "Day, Level.\nMonday, 212 cm."),
    ("> quoted\n\n---\n\nmore", "quoted\n\nmore"),
    ("Fine 🙂.", "Fine."),
    ("Ale (jak říkáš) ano.", "Ale, jak říkáš, ano."),
    ("-5 °C → 3 °C, 12 € and 50 %", "-5 °C → 3 °C, 12 € and 50 %"),
    ("a <name> here<br>next", "a name here\nnext"),
    ("🙂🙂", ""), ("---", ""), ("", ""),
])
def test_the_text_without_the_marks_of_its_formatting(written, said):
    assert sp.plain_text(written) == said


def test_no_word_of_an_ordinary_text_is_lost():
    text = (Path(__file__).resolve().parents[2] / "docs/LOORE-ESSENCE.md"
            ).read_text(encoding="utf-8")
    from backend.utils.realtime_speech import words
    from backend.utils.spoken_links import speak_links
    spoken = speak_links(text)
    assert words(sp.plain_text(spoken)) == words(spoken)


def _hostile_lines(n):
    return {
        "a table's rule that is none": "|" + "-" * n + "x",
        "dashes": "-" * n + "x",
        "dashes and spaces": "- " * (n // 2) + "x",
        "many cells": "|-" * (n // 2) + "x",
        "cells with colons": "|:--:" * (n // 5) + "x",
        "spaces": "a" + " " * n + "b",
        "spaces of another kind": "a" + "\u00a0" * n + "b",
        "brackets": "a " + "() " * (n // 3) + "b",
        "opening brackets": "[ " * (n // 2) + "b",
        "stars": "*" * n + "x", "low lines": "_" * n + "x",
        "tags": "<a " * (n // 3), "breaks": "<br" + " " * n,
        "a heading": "# a" + " " * n + "b", "empty lines": "a" + "\n" * n,
        "one word": "a" * n, "full stops": ". " * (n // 2),
        "escapes": "\\" * n + "x"}


@pytest.mark.parametrize("what", sorted(_hostile_lines(0)))
def test_the_time_grows_with_the_text(what):
    """One line of a reply can't hold a worker: 5,000 characters of the
    worst kind each pattern knows take a few hundredths of a second (with
    a nested repeat, 34 dashes took 1.7 s and every further one twice as
    long)."""
    line = _hostile_lines(5000)[what]
    started = time.perf_counter()
    sp.plain_text(line)
    # Far above what it takes, far below what a square would.
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("line, rule", [
    ("|---|:--:|--:|", True), ("---|---", True), ("|-|-|", True),
    ("| --- | --- |", True), ("|" + "-" * 5000 + "|", True),
    ("* * *", True), ("___", True), ("--", False), ("- x", False),
    ("| - x | - |", False), ("||", False), ("|" + "-" * 5000 + "x", False),
    ("---|x", False), ("", False)])
def test_a_line_of_a_table_or_a_rule_is_told_from_words(line, rule):
    assert sp._is_rule(line) is rule


# ── The sound ───────────────────────────────────────────────────────────

def _levels(pcm):
    x = np.frombuffer(pcm, "<i2") / 32768
    step = RATE // 100
    levels = np.abs(x[:len(x) // step * step]).reshape(-1, step).max(axis=1)
    on = np.nonzero(levels > 0.01)[0]
    return x, on[0] / 100, (len(levels) - 1 - on[-1]) / 100


@pytest.mark.parametrize("db, before, after", [
    (-24.0, 0.05, 0.2), (-17.0, 0.6, 1.4), (-22.0, 0.0, 0.0)])
def test_every_part_gets_the_same_loudness_and_the_same_quiet(
        db, before, after):
    pcm = sp.finish(sound(4.0, db, before, after))
    x, start, end = _levels(pcm)
    assert start == pytest.approx(0.1, abs=0.021)
    assert end == pytest.approx(0.4, abs=0.021)
    assert sp._voiced_db(x) == pytest.approx(sp.LOUDNESS_DB, abs=0.3)
    assert np.abs(x).max() <= sp.CEILING + 1e-3


def test_a_loud_place_is_turned_down_not_cut_off():
    """A part that is quiet but for one peak: the gain would push the peak
    over the top."""
    x = np.frombuffer(sound(3.0, -26.0), "<i2").astype(float) / 32768
    peak = np.sin(2 * np.pi * 300 * np.arange(RATE // 20) / RATE) * 0.9
    x[RATE:RATE + len(peak)] += peak
    y = np.frombuffer(sp.finish((x * 32767).astype("<i2").tobytes()),
                      "<i2") / 32768
    assert np.abs(y).max() <= sp.CEILING + 1e-3
    # Not flat at the top: fewer samples at the ceiling than a cut leaves.
    assert (np.abs(y) > sp.CEILING * 0.999).sum() < 40


def test_a_long_part_is_finished_in_little_memory():
    """The longest parts are above four minutes; several may be finished at
    the same time. As a whole this one took 300 MB."""
    quiet, loud = sound(100.0, -26.0), sound(2.0, -6.0)
    pcm = quiet + loud + quiet + loud
    tracemalloc.start()
    try:
        made = sp.finish(pcm)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 60e6
    x = np.frombuffer(made, "<i2") / 32768
    assert abs(len(made) - len(pcm)) < RATE
    assert np.abs(x).max() <= sp.CEILING + 1e-3


def test_where_two_pieces_meet_nothing_is_heard(monkeypatch):
    """The same sound whatever the pieces' length."""
    x = np.frombuffer(sound(7.3, -26.0), "<i2").astype(float) / 32768
    peak = np.sin(2 * np.pi * 300 * np.arange(RATE // 5) / RATE) * 0.9
    x[2 * RATE - 1000:2 * RATE - 1000 + len(peak)] += peak
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
    monkeypatch.setattr(sp, "PIECE_SECS", 100)
    whole = sp.finish(pcm)
    for seconds in (1, 2, 5):
        monkeypatch.setattr(sp, "PIECE_SECS", seconds)
        assert sp.finish(pcm) == whole


def test_near_silence_is_not_blown_up():
    x = np.frombuffer(sp.finish(sound(2.0, -60.0)), "<i2") / 32768
    assert 20 * np.log10(np.abs(x).max()) < -60 + sp.MAX_GAIN_DB + 12
    silence = b"\0" * RATE
    assert sp.finish(silence) == silence


@needs_ffmpeg
def test_the_file_is_the_mp3_the_speech_api_sends(tmp_path):
    path = tmp_path / "part.mp3"
    sp.Mp3Writer(path).write(sound(4.0))
    data = path.read_bytes()
    # Whole frames of 384 bytes (24 ms) and nothing else.
    assert len(data) % 384 == 0
    assert all(data[i:i + 2] in (b"\xff\xf3", b"\xff\xf2")
               for i in range(0, len(data), 384))
    assert len(data) / 16000 == pytest.approx(4.25, abs=0.1)
    decoded = AudioSegment.from_file(str(path), format="mp3")
    assert (decoded.frame_rate, decoded.channels) == (RATE, 1)


@needs_ffmpeg
def test_a_part_that_is_given_up_leaves_no_file(tmp_path):
    path = tmp_path / "part.mp3"
    writer = sp.Mp3Writer(path)
    writer.abort()
    assert not path.exists() and writer._process.poll() is not None
