#!/usr/bin/env python3
"""
Diagnostic script: how fast the configured speech engine (TTS_ENGINE,
#848) makes one part, through the engine's own code path
(tasks/tts.open_speech_engine): time to the first audio, the whole
part, the audio's length, characters made per second, and for the
realtime engine the readings made (a reading that failed a check is made
again) and their cost from the tokens reported. The figures feed
utils/audio_processing.SPEECH_RATES.

Every run is a paid call. Run by hand only; no cost row is written (the
cost is printed). Run where the app's environment is (the backend
container, or the server).

Usage:
    python backend/scripts/benchmark_tts_first_chunk.py
        [--engine speech|realtime|elevenlabs|azure] [--runs N]
        [--first-chunk]

    --engine       measure this engine instead of the configured one
    --runs N       runs per text (default 2)
    --first-chunk  a first-chunk-sized text (3 s of generation) instead of
                   a full 4,096-character part
"""

import argparse
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

from backend.app import create_app  # noqa: E402
from backend.utils.api_keys import get_speech_key  # noqa: E402


# Sample text ~4000 chars (representative of a real chunk)
SAMPLE_TEXT = """
The history of artificial intelligence began in antiquity, with myths, stories
and rumors of artificial beings endowed with intelligence or consciousness by
master craftsmen. The seeds of modern AI were planted by philosophers who
attempted to describe the process of human thinking as the mechanical
manipulation of symbols. This work culminated in the invention of the
programmable digital computer in the 1940s, a machine based on the abstract
essence of mathematical reasoning. This device and the ideas behind it inspired
a handful of scientists to begin seriously discussing the possibility of
building an electronic brain.

The field of AI research was founded at a workshop held on the campus of
Dartmouth College, USA during the summer of 1956. Those who attended would
become the leaders of AI research for decades. Many of them predicted that a
machine as intelligent as a human being would exist in no more than a
generation, and they were given millions of dollars to make this vision come
true. Eventually, it became obvious that commercial developers and researchers
had grossly underestimated the difficulty of the project.

In 1973, in response to the criticism from James Lighthill and ongoing pressure
from congress, the U.S. and British Governments stopped funding undirected
research into artificial intelligence, and the difficult years that followed
became known as an AI winter. Seven years later, a visionary initiative by the
Japanese Government inspired governments and industry to provide AI with
billions of dollars, but by the late 1980s the investors became disillusioned
and withdrew funding again.

Investment and interest in AI boomed in the first decades of the 21st century
when machine learning was successfully applied to many problems in academia and
industry due to new methods, the application of powerful computer hardware, and
the collection of immense data sets. The field of deep learning emerged as a
dominant force around 2012, particularly with breakthroughs in image recognition
and natural language processing. Convolutional neural networks revolutionized
computer vision tasks, while recurrent neural networks and later transformer
architectures transformed how machines process sequential data.

By 2020, large language models like GPT-3 demonstrated remarkable capabilities
in generating human-like text, answering questions, and performing various
language tasks. These models, trained on vast corpora of text data, showed
emergent abilities that surprised even their creators. The release of ChatGPT
in late 2022 brought AI capabilities to the mainstream public, sparking
widespread discussion about the implications of artificial intelligence for
society, employment, education, and creative endeavors.

The rapid advancement of AI technology has raised important questions about
safety, alignment, and governance. Researchers and policymakers around the
world are grappling with how to ensure that increasingly powerful AI systems
remain beneficial and aligned with human values. The development of
constitutional AI, reinforcement learning from human feedback, and other
alignment techniques represents ongoing efforts to address these challenges.

Meanwhile, the application of AI has expanded into virtually every domain of
human activity. In healthcare, AI systems assist with diagnosis, drug discovery,
and personalized treatment plans. In science, AI accelerates research by
analyzing complex datasets and generating hypotheses. In the arts, AI tools
enable new forms of creative expression while also raising questions about
authorship and originality. The economic impact of AI continues to grow, with
both opportunities and challenges for workers and businesses worldwide.

As we look toward the future, the trajectory of AI development remains
uncertain but promising. Some researchers predict that artificial general
intelligence, capable of matching or exceeding human cognitive abilities across
all domains, may be achieved within the coming decades. Others caution that
significant technical and theoretical hurdles remain. What is clear is that
artificial intelligence will continue to shape our world in profound ways,
requiring thoughtful engagement from technologists, policymakers, and citizens
alike to ensure its benefits are widely shared.
""".strip()


def _sample(first_chunk, rates):
    """A full part (at most 4,096 characters, cut at a sentence end) or a
    first part's size (3 s of generation at the engine's rate)."""
    from backend.utils.audio_processing import TTS_MAX_CHARS, _split_at_sentence
    limit = (min(int(3.0 * rates.gen_chars_per_sec), TTS_MAX_CHARS)
             if first_chunk else TTS_MAX_CHARS)
    if len(SAMPLE_TEXT) <= limit:
        return SAMPLE_TEXT
    return SAMPLE_TEXT[:_split_at_sentence(SAMPLE_TEXT, limit)].strip()


def benchmark(engine_name=None, runs=2, first_chunk=False):
    app = create_app()
    if engine_name:
        app.config["TTS_ENGINE"] = engine_name

    with app.app_context():
        api_key = get_speech_key(app.config)
        if not api_key:
            print("ERROR: No API key configured for this engine")
            sys.exit(1)

        from backend.tasks.tts import open_speech_engine
        from backend.utils.audio_processing import speech_rates

        rates = speech_rates()
        text = _sample(first_chunk, rates)
        engine = open_speech_engine(api_key, cost_user_id=None)
        print(f"Engine: {engine.name}")
        print(f"Model: {engine.model}")
        print(f"Voice: {engine.voice}")
        print(f"Text length: {len(text)} chars")
        print(f"Timing model now: {rates.gen_chars_per_sec} chars/s, "
              f"{rates.overhead_secs} s per part")
        print()

        results = []
        try:
            for run in range(1, runs + 1):
                with tempfile.NamedTemporaryFile(suffix=".mp3",
                                                 delete=False) as f:
                    path = f.name
                marks = {}
                t_start = time.monotonic()

                def mark(stage, _marks=marks, _t=t_start):
                    _marks.setdefault(stage, time.monotonic() - _t)

                costs_before = len(getattr(engine, "costs", []))
                segment = engine.synthesize(text, path, mark=mark)
                total = time.monotonic() - t_start
                audio = len(segment) / 1000.0
                size = os.path.getsize(path)
                os.unlink(path)
                costs = getattr(engine, "costs", [])[costs_before:]
                readings = sum(1 for c in costs if c[0] == "reading")
                usd = sum(c[1] for c in costs) / 1_000_000
                first = marks.get("tts_first_byte")
                results.append((first, total, audio))
                first_text = (f"first audio {first:.2f}s, "
                              if first is not None else "")
                print(f"Run {run}: {first_text}"
                      f"whole part {total:.2f}s, {audio:.1f}s of audio, "
                      f"{len(text) / total:.0f} chars/s, "
                      f"{size / 1024:.1f} KB"
                      + (f", {readings} reading(s), ${usd:.4f}"
                         if costs else ""))
        finally:
            engine.close()

        print()
        print("Summary:")
        for run, (first, total, audio) in enumerate(results, 1):
            first_text = f"{first:.2f}s" if first is not None else "n/a"
            print(f"  Run {run}: {first_text} to first audio, "
                  f"{total:.2f}s total, {audio:.1f}s of audio")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--engine",
                        choices=("speech", "realtime", "elevenlabs",
                                 "azure"))
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--first-chunk", action="store_true")
    args = parser.parse_args()
    benchmark(args.engine, args.runs, args.first_chunk)
