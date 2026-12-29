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
    ("Two saw it. {1 and 2}", [(["Two saw it."], [1, 2])]),
    ("Your parents' [[2|The hall was cold]] stays. {2}",
     [(["Your parents' ", (2, "The hall was cold"), " stays."], [2])]),
    # Other marks of quotation, and words between two titles.
    ("You wrote ‘it wasn’t me at all’ later. {2}",
     [(["You wrote ", (None, "it wasn’t me at all"), " later."], [2])]),
    ("You wrote ”it was very cold” later. {2}",
     [(["You wrote ", (None, "it was very cold"), " later."], [2])]),
    ("You read »Faust« and after it »Hamlet«. {2}",
     [(["You read »Faust« and after it »Hamlet«."],
       [2])]),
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


def test_marks_in_a_heading_and_a_code_fence_are_not_shown():
    read = yt.read_text("```markdown\n## [[2|The hall]] {2, 3}, [[cold\n\n"
                        "It was. {2}\n\nQuestion: none\n```")
    [section] = read["sections"]
    assert section["heading"] == "The hall , cold"
    assert read["question"]["text"] is None


@pytest.mark.parametrize("paragraph", [
    "It was cold {2-3}. Nobody came. {3}", "It was cold. {2, x} {2}",
    "You wrote [[2: The hall was cold]]. {2}", "You wrote [[2|The hall {2}",
    "You wrote [[?|The hall was cold]]. {2}", "The hall was cold]]. {2}"])
def test_a_mark_that_cannot_be_read_is_a_fault(paragraph):
    """It would stand on the page, and a sentence would rest on fewer
    entries than it was written from."""
    draft = yt.draft_from(yt.read_text(f"## A\n\n{paragraph}"), ENTRIES)
    first = draft["sections"][0]["paragraphs"][0][0]
    assert any("can't be read" in f for f in first["faults"])
    # Left as it is by the second reader: it goes.
    after = yt.after_second_reader(
        draft, {"pieces": {"1": "ok", "2": "ok"}}, ENTRIES, 2026)
    assert not any(c in str(yt.to_store(after["sections"], ENTRIES))
                   for c in ("[[2", "[[?", "2-3", "x}", "]]."))


def test_a_quote_without_an_entry_is_sent_as_the_writer_wrote_it():
    draft = yt.draft_from(yt.read_text(
        '## A\n\nYou wrote "the hall was warm". {2}'), ENTRIES)
    assert '(1) You wrote "the hall was warm". {2}' in yt.draft_for_reader(
        draft, ENTRIES)


@pytest.mark.parametrize("said, stays", [
    ("ok", True), ("Ok.", True), ("ok {2}", True), ("OK: right", True),
    ("out", False), ("Out.", False), ("out: entry 2 does not say so", False),
    ("out because nobody says so", False), ("(1) out", False),
    ("(1) It was cold there. {2}", "It was cold there."),
    ("Out of the cold you came. {2}", "Out of the cold you came.")])
def test_what_the_second_reader_says_of_a_piece(said, stays):
    draft = yt.draft_from(yt.read_text("## A\n\nIt was cold. {2}"), ENTRIES)
    after = yt.after_second_reader(draft, {"pieces": {"1": said}}, ENTRIES,
                                   2026)
    parts = [p["parts"] for s in after["sections"]
             for g in s["paragraphs"] for p in g]
    assert parts == ([[stays if isinstance(stays, str) else "It was cold."]]
                     if stays else [])


def test_joined_pieces_go_together():
    """Also across two paragraphs, and across a piece that had gone
    before the second reader got the text."""
    def after(join, gone=()):
        draft = yt.draft_from(yt.read_text(
            "## A\n\nOne. {1} Two. {2}\n\nThree. {3} Four. {4}"), ENTRIES)
        now = {n: e for n, e in ENTRIES.items() if n not in gone}
        draft = yt.only_from(draft, now)
        out = yt.after_second_reader(draft, {
            "pieces": {str(n): "ok" for n in now}, "join": join}, now, 2026)
        return [[("".join(p["parts"]), p["numbers"]) for p in g]
                for s in out["sections"] for g in s["paragraphs"]]
    assert after([]) == [[("One.", [1]), ("Two.", [2])],
                         [("Three.", [3]), ("Four.", [4])]]
    assert after([[2, 3]]) == [[("One.", [1]), ("Two. Three.", [2, 3]),
                                ("Four.", [4])]]
    assert after([[1, 3]], gone=[2]) == [[("One. Three.", [1, 3]),
                                          ("Four.", [4])]]


@pytest.mark.parametrize("marks", ["{2, 99}", "{2, 3, 99}"])
def test_a_deleted_entry_beside_a_number_that_never_was(marks):
    draft = yt.draft_from(yt.read_text(
        f"## A\n\nOne. {{1}} It was very cold. {marks}"), ENTRIES)
    now = {n: e for n, e in ENTRIES.items() if n != 2}
    assert "very cold" not in yt.draft_for_reader(
        yt.only_from(draft, now), now)
    # A quote that never stood there does not hold on to its entry either.
    draft = yt.draft_from(yt.read_text(
        f"## A\n\nOne. {{1}} [[2|It was warm there]]. {marks}"), ENTRIES)
    assert "warm" not in yt.draft_for_reader(yt.only_from(draft, now), now)


def entry(number, text):
    return ye.Entry(number=number, node_id=number * 10, text=text,
                    whole=ye.fingerprint(text), when=datetime(2026, number, 2))


@pytest.mark.parametrize("change", ["edited", "gone"])
@pytest.mark.parametrize("marks", ["{2}", "{2, 3}"])
def test_the_same_words_in_another_entry_do_not_hold_a_piece(marks, change):
    """The quoted words were taken out of the entry they were quoted from,
    or it is gone, and they stand in another one too. The rest of the
    sentence was told from the first."""
    cold = "The hall was cold again."
    then = {1: entry(1, SAID[1]), 2: entry(2, f"{cold} We gave the flat up."),
            3: entry(3, f"I read it once more. {cold}")}
    draft = yt.draft_from(yt.read_text(
        "## A\n\nYou call your sister. {1} When the flat was given up you "
        f"wrote [[2|The hall was cold again]]. {marks}"), then)
    assert "flat" in yt.draft_for_reader(yt.only_from(draft, then), then)
    now = {n: e for n, e in then.items() if n != 2}
    if change == "edited":
        now[2] = entry(2, "Nothing much today.")
    left = yt.only_from(draft, now)
    assert "flat" not in yt.draft_for_reader(left, now)
    assert "flat" not in str(yt.to_store(left["sections"], now))
    # Edited around the quoted words: they stand, and so does the piece.
    now[2] = entry(2, f"Late today. {cold} We gave the flat up.")
    left = yt.only_from(draft, now)
    assert "[[2|The hall was cold again]]" in yt.draft_for_reader(left, now)


def test_two_quotes_that_changed_places_do_not_hold_a_piece():
    a, b = "The hall was cold again.", "Nobody came to the hall."
    draft = yt.draft_from(yt.read_text(
        f"## A\n\nFirst [[2|{a}]] and then [[3|{b}]] {{2, 3}}"),
        {2: entry(2, a), 3: entry(3, b)})
    assert not draft["sections"][0]["paragraphs"][0][0]["faults"]
    assert not yt.only_from(
        draft, {2: entry(2, b), 3: entry(3, a)})["sections"]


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


KEYS = []


def stored(kind, heading, *numbers, words=None, **changes):
    KEYS.append(f"k{len(KEYS)}")
    text = [f"About {heading}."] + ([{"node": numbers[0] * 10,
                                      "words": words}] if words else [])
    return {"id": "s1", "key": KEYS[-1], "kind": kind, "heading": heading,
            "own": None, "out": None, "paragraphs": [[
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
    assert [h for _i, h, _c in order(yt.assemble(
        [stored("opening", None, 1), stored("closing", "The end", 4)],
        [OPENING, OPENING, OPENING, earlier[1]]))] == [
            None, "The hall", "The end"]


def long(name, *numbers, **changes):
    return stored("topic", name, *numbers, **changes)


def owned(sections):
    return [(s["heading"], (s["own"] or {}).get("text"), bool(s["out"]))
            for s in sections]


def test_no_correction_takes_the_place_of_another():
    """Two sections with entries in common: only one is corrected, or both
    are, and the year is made again."""
    work, ola = range(1, 11), (3, 5, 20, 21)
    for one, two in (({"own": OWN}, {}), ({"out": "x"}, {}),
                     ({"own": OWN}, {"own": {"text": "Hers."}}),
                     ({}, {"own": OWN}), ({"own": OWN}, {"out": "x"})):
        earlier = [long("Work", *work, **one), long("Ola", *ola, **two)]
        for names in (("Work", "Ola"), ("The office", "My friend")):
            for turn in (1, -1):
                new = [long(names[0], *work), long(names[1], *ola)][::turn]
                got = owned(yt.assemble(new, earlier))
                want = [("Work" if one else names[0],
                         (one.get("own") or {}).get("text"), "out" in one),
                        ("Ola" if two else names[1],
                         (two.get("own") or {}).get("text"), "out" in two)]
                assert got == want[::turn], (one, two, names, turn)
    # Two corrections and one new section about both: both stay.
    both = [long("Work", *work, own=OWN), long("Job", *work, out="x")]
    assert sorted(owned(yt.assemble([long("Office", *work)], both))) == [
        ("Job", None, True), ("Work", "Mine.", False)]


def test_a_section_the_writer_left_alone_stands_as_it_is_now():
    """The person changed it, or took the change back, while the year was
    being made (year_page.finish)."""
    work, ola = long("Work", *range(1, 11), own=OWN), long("Ola", 3, 5, 20)
    made = yt.assemble([long("Ola", 3, 5, 20)], [work, ola])
    assert owned(made) == [("Work", "Mine.", False), ("Ola", None, False)]
    for now in ({"own": None}, {"own": {"text": "More."}}, {"out": "x"}):
        got = yt.assemble(made, [{**work, **now}, ola])
        assert owned(got) == owned([{**work, **now}, ola])


def test_a_correction_on_an_older_version_leaves_the_others():
    work, ola = long("Work", *range(1, 11)), long("Ola", 3, 5, 20, 21)
    newest = [long("Work", *range(1, 11), id="s1"),
              long("Ola", 3, 5, 20, 21, id="s2")]
    now = yt.carried_over(newest, {**ola, "own": {"text": "Hers."}})
    assert owned(now) == [("Work", None, False), ("Ola", "Hers.", False)]
    now = yt.carried_over(now, {**work, "own": OWN})
    assert owned(now) == [("Work", "Mine.", False), ("Ola", "Hers.", False)]
    # Taken back there: only its own.
    now = yt.carried_over(now, work)
    assert owned(now) == [("Work", None, False), ("Ola", "Hers.", False)]
    # One that never got there changes nothing.
    assert yt.carried_over(now, long("Ola", 3, 5, 20, 21)) == now
    # Its place holds another correction: it stands beside it.
    now = yt.carried_over(now, {**ola, "key": "other", "id": "s2",
                                "own": OWN})
    assert owned(now)[1:] == [("Ola", "Mine.", False),
                              ("Ola", "Hers.", False)]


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
