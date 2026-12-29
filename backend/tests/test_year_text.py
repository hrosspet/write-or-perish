"""The text about a year (YEAR_V1, A.232; utils/year_text): how an answer
with marks is read, and how sections of two versions meet. What becomes of
it in a making and on the page: test_your_year.py."""
from datetime import datetime

import pytest

from backend.utils import year_entries as ye
from backend.utils import year_text as yt

SAID = {1: "I call my sister on Sundays.", 2: "The hall was cold again.",
        3: "Nobody came to the hall.", 4: "She asked me what was wrong."}
ENTRIES = {n: ye.Entry(number=n, node_id=n * 10, text=text, whole=f"f{n}",
                       when=datetime(2026, n, 2))
           for n, text in SAID.items()}


def pieces(paragraph):
    return [(["".join([p]) if isinstance(p, str) else (p["entry"], p["words"])
              for p in piece["parts"]], piece["numbers"])
            for piece in yt.pieces_in(paragraph)]


@pytest.mark.parametrize("paragraph, read", [
    ("One. {1} Two and more. Three. {2, 3}",
     [(["One."], [1]), (["Two and more. Three."], [2, 3])]),
    ("It is cold {2}. Nobody came {3}, she said {4}.",
     [(["It is cold."], [2]), (["Nobody came,"], [3]),
      (["she said."], [4])]),
    ("You wrote: [[2|The hall was cold]], and left. {2}",
     [(["You wrote: ", (2, "The hall was cold"), ", and left."], [2])]),
    # The page sets the quotation marks.
    ('You wrote: "[[2|The hall was cold]]", and left. {2}',
     [(["You wrote: ", (2, "The hall was cold"), ", and left."], [2])]),
    ('You wrote: “[[2|The hall was cold]].” {2}',
     [(["You wrote: ", (2, "The hall was cold"), "."], [2])]),
    # A quote without its number is a quote.
    ('You wrote: "The hall was cold", and left. {2}',
     [(["You wrote: ", (None, "The hall was cold"), ", and left."], [2])]),
    ('She said "no". {4}', [(['She said "no".'], [4])]),
    ("One. {1} {2} Two.", [(["One."], [1, 2]), (["Two."], [])]),
    ("It ran \u2014 alone. {1}", [(["It ran, alone."], [1])]),
    ("{1}", [])])
def test_a_paragraph_is_read_in_pieces(paragraph, read):
    assert pieces(paragraph) == read


def test_a_text_is_read_in_sections():
    read = yt.read_text("""# Your 2026

The year began. {1}
It went on. {2}

## The hall
It was cold. {2}

Nobody came. {3}

**## not a heading** {3}

### Your sister

You rang. {1}

## The end

It ends. {4}

**Question:** What shall it be? {1, 2}
""")
    assert [(s["kind"], s["heading"], len(s["paragraphs"]))
            for s in read["sections"]] == [
        ("opening", None, 1), ("topic", "The hall", 3),
        ("topic", "Your sister", 1), ("closing", "The end", 1)]
    assert [p["parts"] for p in read["sections"][0]["paragraphs"][0]] == [
        ["The year began."], ["It went on."]]
    assert read["question"] == {"text": "What shall it be?",
                                "numbers": [1, 2]}


@pytest.mark.parametrize("line, question", [
    ("Question: none", {"text": None, "numbers": []}),
    ("Question: **None.**", {"text": None, "numbers": []}),
    ("Question: none {12, 3}", {"text": None, "numbers": [12, 3]}),
    ("question: What now? {1}", {"text": "What now?", "numbers": [1]}),
    ("Question: One. {1} Two? {2}", {"text": "One. Two?",
                                     "numbers": [1, 2]}),
    ("What now? {1}", None)])
def test_the_last_line_is_the_question(line, question):
    assert yt.read_text(f"## A\n\nOne. {{1}}\n\n{line}")["question"] \
        == question


def stored(kind, heading, *numbers, words=None, **changes):
    text = [f"About {heading}."] + ([{"node": numbers[0] * 10,
                                      "words": words}] if words else [])
    return {"id": "s1", "kind": kind, "heading": heading, "own": None,
            "out": None, "paragraphs": [[
                {"text": text, "rests_on": {str(n * 10): "" for n in some}}
                for some in [numbers]]], **changes}


OPENING = stored("opening", None, 1, 2, 3)
END = stored("closing", "The end", 4)
OWN = {"text": "Mine."}


def order(sections):
    return [(s["id"], s["heading"], bool(s["own"] or s["out"]))
            for s in sections]


def test_a_corrected_section_stands_in_the_place_of_its_like():
    earlier = [OPENING, stored("topic", "The hall", 2, 3, own=OWN), END]
    new = [OPENING, stored("topic", "Your sister", 1, 4),
           stored("topic", "Saturdays", 1, 2, 3), END]
    assert order(yt.assemble(new, earlier)) == [
        ("s1", None, False), ("s2", "Your sister", False),
        ("s3", "The hall", True), ("s4", "The end", False)]
    # One entry in common, or none, is another subject.
    new[2] = stored("topic", "Saturdays", 1, 3, 4)
    assert [h for _i, h, _c in order(yt.assemble(new, earlier))] == [
        None, "The hall", "Your sister", "Saturdays", "The end"]
    # Between the opening and the end also when there is nothing else.
    assert [h for _i, h, _c in order(yt.assemble([OPENING, END], [
        OPENING, OPENING, OPENING, earlier[1]]))] == [
            None, "The hall", "The end"]


def test_the_opening_and_the_end_are_always_alike():
    mine = {**END, "heading": "December", "own": OWN}
    new = [OPENING, stored("topic", "The hall", 2, 3), END]
    assert order(yt.assemble(new, [{**OPENING, "out": "now"}, mine])) == [
        ("s1", None, True), ("s2", "The hall", False),
        ("s3", "December", True)]


def test_what_was_taken_out_takes_its_quotes_along():
    out = stored("topic", "The hall", 2, words="The hall was cold", out="x")
    new = [stored("topic", "Winter", 2, 4, words="hall was cold"),
           stored("topic", "Your sister", 1, 4)]
    assert [h for _i, h, _c in order(yt.assemble(new, [out]))] == [
        "The hall", "Your sister"]


def test_a_correction_carried_over_leaves_the_other_ids():
    newest = [{**OPENING, "id": "s1"},
              stored("topic", "Your sister", 1, 4, id="s2"), END | {
                  "id": "s3"}]
    s = stored("topic", "The hall", 2, 3, own=OWN, id="s2")
    assert order(yt.carried_over(newest, s)) == [
        ("s1", None, False), ("s4", "The hall", True),
        ("s2", "Your sister", False), ("s3", "The end", False)]
    # Taken back: nothing of its like is there.
    assert yt.carried_over(newest, {**s, "own": None}) == newest


def test_a_changed_piece_can_become_two():
    draft = yt.draft_from(yt.read_text(
        "## The hall\n\nIt was cold and nobody came. {2, 3}"), ENTRIES)
    after = yt.after_second_reader(draft, {"pieces": {
        "1": "It was cold. {2} Nobody came. {3}"}}, ENTRIES, 2026)
    [section] = yt.to_store(after["sections"], ENTRIES)
    assert section["paragraphs"] == [[
        {"text": ["It was cold."], "rests_on": {"20": "f2"}},
        {"text": ["Nobody came."], "rests_on": {"30": "f3"}}]]


def test_a_changed_piece_without_numbers_keeps_its_own():
    draft = yt.draft_from(yt.read_text(
        "## The hall\n\nIt was very cold. {2}"), ENTRIES)
    after = yt.after_second_reader(draft, {"pieces": {
        "1": "You wrote: [[2|The hall was cold again.]]"}}, ENTRIES, 2026)
    [section] = yt.to_store(after["sections"], ENTRIES)
    # Quoted: the words have to stand, not the whole entry.
    assert section["paragraphs"][0][0]["rests_on"] == {"20": ""}
