#!/usr/bin/env python3
"""Folders for call_server.js and -LooreDebugCallSound: an invented person, with a voice that macOS `say` makes into
files (nothing is heard). python3 ios/scripts/call_folder.py <folder> makes <folder>/whole, a conversation with every
state once, and <folder>/short, its first two sentences.

A word's time is its share of the file's loud part, which is near enough for the stand-in transcription."""
import array
import json
import os
import subprocess
import sys
import wave

RATE = 24000
FRAME = 480
# File name: what the person says. "4-over-23": 2.3 s after Loore began to speak.
WHOLE = {
    "1": "Hi. I planted the tomatoes too early again, and last night they froze. I keep doing that every year.",
    "2": "I think I wanted the winter to be over. My neighbour waits until May, and he laughs at me.",
    "3": "Oh. I would have to sit with a bare garden. I never leave it alone.",
    "4-over-23": "No, wait, it was the other way round. The house got quiet first.",
    "5": "Yes. So who tells me when it is time? There is nobody.",
    "6-over-30": "Mm-hm.",
    "7": "All right. Then I will ask him, just about the spring.",
}
REPLIES = [
    ["every year", "So the frost isn't the surprise any more. What were you hoping for on the day you put them out?"],
    ["laughs", "He may be right about May, and still not know why you couldn't wait. What would it have been like to "
               "leave the beds as they were for four more weeks?"],
    ["leave it alone", "That's a hard thing to see about yourself, and it may be the reason the tomatoes keep going out "
                       "too soon. Bare soil isn't a failure, it's what the next months are made from."],
    ["quiet first", "Then the tomatoes were company, and it makes sense that you couldn't wait for them. The house will "
                    "be quiet again next winter, so it's worth finding something for it that no frost can take."],
    ["nobody", "The soil tells you, and so does the neighbour who laughs, if you let him. He has waited until May for "
               "years, so he knows what the waiting is like."],
    ["about the spring", "That sounds like a good first question for him."],
]
LOG = [{"at": "2026-12-27T19:12:00Z", "you": "Two hours in the garden. The compost is warm in the middle.",
        "loore": "What did you do with your hands in it?"}]
CLOSING = "Then ask him on Sunday, and leave the seeds in their box until he has answered. I'm noting how it began."


def speak(text, path):
    subprocess.run(["say", "-v", "Samantha", "-o", path, "--data-format=LEI16@24000", text], check=True)
    with wave.open(path) as sound:
        return array.array("h", sound.readframes(sound.getnframes()))


def words(text, samples):
    loud = [i for i in range(0, len(samples) - FRAME, FRAME) if sum(map(abs, samples[i:i + FRAME:8])) / 60 > 250]
    begin, end = loud[0] / RATE, loud[-1] / RATE
    said = text.split()
    total = sum(len(word) + 1 for word in said)
    at, placed = 0, []
    for word in said:
        at += len(word) + 1
        placed.append([round(begin + (end - begin) * (at - (len(word) + 1) / 2) / total, 2), word])
    return placed


def make(folder, clips):
    os.makedirs(folder, exist_ok=True)
    made = [{"file": f"{name}.wav", "words": words(text, speak(text, f"{folder}/{name}.wav"))}
            for name, text in clips.items()]
    with open(f"{folder}/conversation.json", "w") as file:
        json.dump({"clips": made, "replies": REPLIES, "closing": CLOSING, "log": LOG}, file, indent=1)


if __name__ == "__main__":
    make(f"{sys.argv[1]}/whole", WHOLE)
    make(f"{sys.argv[1]}/short", {"1": WHOLE["1"], "2-over-60": WHOLE["2"]})
