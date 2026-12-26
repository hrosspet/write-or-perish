"""#421, option (c) (Peter, voice review 2026-11-10): what a rebuild
merges for an older round of the user's profile edits
(utils/profile_edit_diff.older_edit). Pure text; every profile text here
is invented."""
import random

import pytest

from backend.utils.profile_edit_diff import (
    REMOVED_BY_USER, changed_sentences, headings_in_place, older_edit,
    only_changes, without_sentences)

BASE = ("### SURFACE MAP\n"
        "Likes long walks.\n"
        "WRONG GUESS\n"
        "\n"
        "### SHADOW MAP\n"
        "Avoids crowds.")
CELLO = "Plays the cello on weekends."


def _lines(*lines):
    return "\n".join(lines)


# The first round corrects WRONG GUESS and adds a sentence; the update
# after it rewords the first line and the correction and keeps the rest.
FIRST = _lines("### SURFACE MAP", "Likes long walks.", "RIGHT GUESS", "",
               "### SHADOW MAP", "Avoids crowds.", CELLO)
UPDATE = _lines("### SURFACE MAP", "Likes long walks in the hills.",
                "Right guess, in the update's words.", "",
                "### SHADOW MAP", "Avoids crowds.", CELLO)


def test_a_sentence_added_then_deleted_stays_deleted():
    """The second round deletes the sentence the first added: the first
    round is merged without it, and its correction is kept."""
    second = UPDATE.replace(f"\n{CELLO}", "")
    result = older_edit(BASE, FIRST, [(UPDATE, second)])
    assert result.text == _lines("### SURFACE MAP", "Likes long walks.",
                                 "RIGHT GUESS", "", "### SHADOW MAP",
                                 "Avoids crowds.")
    assert CELLO not in result.text


def test_a_round_whose_only_change_was_deleted_again_is_not_merged():
    first = f"{BASE}\n{CELLO}"
    update = first
    second = BASE
    assert older_edit(BASE, first, [(update, second)]).text is None


def test_an_older_correction_on_untouched_lines_survives():
    """#421's case: the update softened the first correction and the
    second round changed another line. The first round is merged with its
    correction; the line the second round changed is left out."""
    second = UPDATE.replace("Avoids crowds.", "Avoids crowds, but not concerts.")
    result = older_edit(BASE, FIRST, [(UPDATE, second)])
    assert "RIGHT GUESS" in result.text and CELLO in result.text
    assert "Avoids crowds." not in result.text
    assert result.kept == result.changes


def test_a_line_next_to_a_newer_change_is_kept():
    """A newer round that adds a line right after the correction does not
    touch it."""
    second = UPDATE.replace("Right guess, in the update's words.",
                            "Right guess, in the update's words.\nA NEW LINE")
    result = older_edit(BASE, FIRST, [(UPDATE, second)])
    assert result.text == FIRST


def test_three_rounds():
    """Round 1 corrects a line and adds a sentence, round 2 deletes the
    sentence, round 3 rewrites a third line. Round 1 is merged with its
    correction only, round 2 (a deletion alone) without the line round 3
    rewrote."""
    second = UPDATE.replace(f"\n{CELLO}", "")
    update2 = second.replace("in the hills", "in the hills at dawn")
    third = update2.replace("Avoids crowds.", "Seeks out small gatherings.")
    first_merged = older_edit(BASE, FIRST, [(UPDATE, second),
                                            (update2, third)])
    assert first_merged.text == _lines("### SURFACE MAP", "Likes long walks.",
                                       "RIGHT GUESS", "", "### SHADOW MAP")
    second_merged = older_edit(UPDATE, second, [(update2, third)])
    assert second_merged.text is not None
    assert CELLO not in second_merged.text
    assert "Avoids crowds." not in second_merged.text
    assert "Right guess, in the update's words." in second_merged.text


def test_a_round_that_only_deletes_is_merged_while_its_deletion_holds():
    first = BASE.replace("\nWRONG GUESS", "")
    update = first.replace("Likes long walks.", "Likes long walks a lot.")
    second = update.replace("Avoids crowds.", "Avoids large crowds.")
    result = older_edit(BASE, first, [(update, second)])
    assert result.text is not None and "WRONG GUESS" not in result.text
    assert "Avoids crowds." not in result.text


def test_a_deletion_the_user_undid_later_is_not_merged():
    first = BASE.replace("\nWRONG GUESS", "")
    second = first.replace("Likes long walks.",
                           "Likes long walks.\nWRONG GUESS")
    assert older_edit(BASE, first, [(first, second)]).text is None


def test_a_whitespace_only_round_is_not_merged():
    first = BASE.replace("Likes long walks.", "Likes  long walks.  ") + "\n\n"
    second = BASE.replace("Avoids crowds.", "Avoids large crowds.")
    result = older_edit(BASE, first, [(BASE, second)])
    assert result.text is None and result.changes == 0


def test_a_whitespace_only_newer_round_takes_nothing_away():
    second = UPDATE.replace("Avoids crowds.", "Avoids   crowds. ") + "\n\n\n"
    result = older_edit(BASE, FIRST, [(UPDATE, second)])
    assert result.text == FIRST and result.removed == 0


def test_a_sentence_the_update_moved_and_reworded_is_found():
    """The update moved the added sentence to another section and changed
    a word; the second round deleted it there. Its words are close enough
    (SIMILAR_LINE_RATIO) to count as the same line."""
    first = f"{BASE}\n{CELLO}"
    update = _lines("### SURFACE MAP", "Likes long walks.",
                    "Plays the cello at weekends.", "WRONG GUESS", "",
                    "### SHADOW MAP", "Avoids crowds.")
    second = update.replace("Plays the cello at weekends.\n", "")
    assert older_edit(BASE, first, [(update, second)]).text is None


def test_a_newer_rewrite_of_everything_leaves_nothing():
    second = "### SURFACE MAP\nA profile written again from scratch."
    assert older_edit(BASE, FIRST, [(UPDATE, second)]).text is None


def test_a_hand_written_profile_is_all_change():
    """A profile written by hand has no version it edited: every line is
    its own change, kept where no newer round touched it."""
    second = UPDATE.replace(f"\n{CELLO}", "")
    result = older_edit("", FIRST, [(UPDATE, second)])
    assert result.text is not None and CELLO not in result.text
    assert "RIGHT GUESS" in result.text


def test_a_model_line_a_newer_round_deleted_is_left_out():
    """The first round left a line of the model's as it was, and the
    second deleted it: the first round's merge does not bring it back."""
    second = UPDATE.replace("Avoids crowds.\n", "")
    result = older_edit(BASE, FIRST, [(UPDATE, second)])
    assert "Avoids crowds." not in result.text
    assert "RIGHT GUESS" in result.text


# Review of #569, finding 1: paragraphs separated by blank lines. The update
# rewords every paragraph of a section and adds (or drops) one; aligned
# with the blank lines, the paragraphs paired by position, one off, and the
# sentence the user deleted reached round 1's merge.
PARAGRAPHS = ("### SURFACE MAP\nLikes long walks along the river.\n\n"
              "Works as a nurse in Leeds.\n\n"
              "### SHADOW MAP\nAvoids crowds at parties.")
CELLO_REWORDED = "Music matters to them: most weekends go to cello practice."


def _paragraph_history(update_adds):
    """Round 1 adds the cello paragraph between the two and corrects the
    other section; the update rewords the three paragraphs and adds one
    before the cello paragraph (or drops the first); round 2 deletes the
    cello paragraph. Returns (round 1, update, round 2)."""
    first = PARAGRAPHS.replace(
        "\n\nWorks", f"\n\n{CELLO}\n\nWorks").replace(
        "Avoids crowds at parties.", "Avoids crowds, but loves concerts.")
    walks = ("Walks by the river whenever they can.\n\n"
             if update_adds else "")
    running = ("Recently started running in the mornings.\n\n"
               if update_adds else "")
    update = ("### SURFACE MAP\n" + walks + running + CELLO_REWORDED
              + "\n\nNursing in Leeds is their work.\n\n"
              "### SHADOW MAP\nAvoids crowds, but loves concerts.")
    second = update.replace(f"{CELLO_REWORDED}\n\n", "")
    return first, update, second


@pytest.mark.parametrize("update_adds", [True, False])
def test_a_reworded_paragraph_the_user_deleted_does_not_come_back(
        update_adds):
    first, update, second = _paragraph_history(update_adds)
    result = older_edit(PARAGRAPHS, first, [(update, second)])
    assert result.text is not None
    assert CELLO not in result.text
    # The correction in the other section, which round 2 did not touch.
    assert "Avoids crowds, but loves concerts." in result.text


def test_the_reviewers_history_alone_has_nothing_left():
    """Round 1 only adds the cello paragraph: nothing is left of it."""
    first = PARAGRAPHS.replace("\n\nWorks", f"\n\n{CELLO}\n\nWorks")
    update = ("### SURFACE MAP\nWalks by the river whenever they can.\n\n"
              "Recently started running in the mornings.\n\n"
              f"{CELLO_REWORDED}\n\nNursing in Leeds is their work.\n\n"
              "### SHADOW MAP\nAvoids crowds at parties.")
    second = update.replace(f"{CELLO_REWORDED}\n\n", "")
    assert older_edit(PARAGRAPHS, first, [(update, second)]).text is None


def test_a_correction_in_a_section_the_update_reworded_survives():
    """The update rewords the whole section and keeps its number of
    paragraphs, so they pair line by line: round 2's edit of another
    paragraph there does not touch round 1's correction (the #421 case)."""
    base = ("### SURFACE MAP\nGrew up with two brothers.\n\n"
            "Works as a nurse in Leeds.\n\nLikes long walks along the river.")
    first = base.replace("a nurse in Leeds", "a midwife in York")
    update = ("### SURFACE MAP\nHas two older brothers.\n\n"
              "Works as a midwife in York, on night shifts.\n\n"
              "Walks along the river most evenings.")
    second = update.replace("two older brothers.",
                            "two older brothers and a sister.")
    result = older_edit(base, first, [(update, second)])
    assert "Works as a midwife in York." in result.text
    assert "Grew up with two brothers." not in result.text


def test_a_moved_sentence_with_a_small_rewording_is_found():
    """Review of #569, finding 2: "Plays cello most weekends." is 0.67
    similar on words and 0.85 on characters. The ratio is on characters,
    as difflib's Differ applies it."""
    first = f"{BASE}\n{CELLO}"
    update = _lines("### SURFACE MAP", "Likes long walks.",
                    "Plays cello most weekends.", "WRONG GUESS", "",
                    "### SHADOW MAP", "Avoids crowds.")
    second = update.replace("Plays cello most weekends.\n", "")
    assert older_edit(BASE, first, [(update, second)]).text is None


# ── by sentences: two edits that never saw each other (#619) ─────────────
# A line of a profile is a paragraph. The user corrects its first sentence;
# in a form that was open since before that, they correct its second.
PARAGRAPH = _lines(
    "### SURFACE MAP",
    "Works as a night nurse. Walks by the river every day. Has a cat.",
    "- Plays the cello.", "", "### SHADOW MAP", "An old quarrel.")
STOPPED = PARAGRAPH.replace("Works as a night nurse.", "I stopped nursing.")
SWIMS = PARAGRAPH.replace("Walks by the river every day.",
                          "I swim in the river.").replace(
                              "An old quarrel.", "")


def test_what_an_edit_changed_is_its_sentences_not_its_paragraphs():
    assert changed_sentences(PARAGRAPH, STOPPED) == (
        ["I stopped nursing."], ["Works as a night nurse."])
    assert only_changes(PARAGRAPH, SWIMS, {"I swim in the river."}) == _lines(
        "### SURFACE MAP", "I swim in the river.", "", REMOVED_BY_USER,
        "Walks by the river every day.", "An old quarrel.")


def test_one_edit_is_read_whole_without_what_the_other_removed():
    """The sentence they removed in the form is gone from the first edit's
    text, and the correction in the same paragraph stays."""
    _written, removed = changed_sentences(PARAGRAPH, SWIMS)
    assert without_sentences(STOPPED, removed) == _lines(
        "### SURFACE MAP", "I stopped nursing. Has a cat.",
        "- Plays the cello.", "", "### SHADOW MAP")
    # And the other way round: the old sentence in the form is not theirs.
    _written, removed = changed_sentences(PARAGRAPH, STOPPED)
    assert "nurse" not in without_sentences(SWIMS, removed)
    assert "I swim in the river." in without_sentences(SWIMS, removed)


def test_a_sentence_nearly_like_a_removed_one_stays():
    """Only the very words the user removed are left out: "twelve" may be
    their correction of "eleven"."""
    text = "Has been a nurse for twelve years. Has a cat."
    assert without_sentences(text, ["Has been a nurse for eleven years."]) \
        is text


def test_spacing_and_the_dates_above_a_profile_are_no_changes():
    for same in (PARAGRAPH.replace("- Plays the", "*  Plays  the") + "\n\n",
                 "[Covers data through 2026-03-01 (9K tokens)]\n" + PARAGRAPH,
                 "[Covers 2026-01-01 to 2026-03-01]\n" + PARAGRAPH):
        assert changed_sentences(PARAGRAPH, same) == ([], [])
        assert only_changes(PARAGRAPH, same, set()) is None


def _alone(before, after):
    """The list of one edit: all it wrote stands, all it removed is gone."""
    written, removed = changed_sentences(before, after)
    return only_changes(before, after, set(written), set(removed))


@pytest.mark.parametrize("before, after, alone", [
    # What begins with "#" and is no heading, and words in a heading.
    ("Tea.", "Tea.\n#1 thing: I am sober since May.",
     "#1 thing: I am sober since May."),
    ("#1 is work.", "#1 is my family.",
     f"#1 is my family.\n\n{REMOVED_BY_USER}\n#1 is work."),
    ("### LIGHT MAP\nTea.", "### LIGHT MAP (a father of two)\nTea.",
     "### LIGHT MAP (a father of two)"),
    ("### LIGHT MAP (a father of two)\nTea.", "### LIGHT MAP\nTea.",
     f"### LIGHT MAP\n\n{REMOVED_BY_USER}\n### LIGHT MAP (a father of two)"),
    # Beside the dates above a profile.
    ("[Covers data through 2026-03-01]\nTea.",
     "[Covers data through 2026-03-01] Not my divorce.\nTea.",
     "[Covers data through 2026-03-01] Not my divorce."),
    # An item's number, or a day's: the words after it are the same.
    ("15. Brno was good. Tea.", "16. Brno was good. Tea.",
     "16. Brno was good. Tea."),
    ("1. Tea.\n2. Milk.", "1. Milk.\n2. Tea.", "1. Milk.\n2. Tea."),
    # Moved to another place, and one of two equal ones taken out.
    ("Tea is good. Milk is bad.", "Milk is bad. Tea is good.",
     "Milk is bad. Tea is good."),
    ("### A\nTea is good. Milk.\n### B\nTea is good. Beer.",
     "### A\nTea is good. Milk.\n### B\nBeer.", "### B\nBeer."),
    ("Tea is good.", "Tea is good. \U0001f642",
     f"Tea is good. \U0001f642\n\n{REMOVED_BY_USER}\nTea is good."),
    # They only added words, and turned it round.
    ("Drinks coffee", "Never Drinks coffee",
     f"Never Drinks coffee\n\n{REMOVED_BY_USER}\nDrinks coffee"),
    # An abbreviation nobody listed: both halves are there.
    ("Works for old Mjr. Brown on the weekends.",
     "Works for old Mjr. Black on the weekends.",
     "Works for old Mjr. Black on the weekends.\n\n"
     f"{REMOVED_BY_USER}\nBrown on the weekends."),
])
def test_no_change_of_theirs_goes_unseen(before, after, alone):
    assert _alone(before, after) == alone


def test_no_word_they_write_is_missing():
    """Whatever the lines look like: each word that is new is on the list,
    and an edit has a list when a line of it says something else."""
    pieces = ("tea Milk my Dr. Mjr. St. 15. 3. 1980 March b\u0159ezna hod. "
              "e.g. # ### #1 - * 1. 2) [Covers (6K tokens)] end. End? so! "
              "... \u2026 "
              "\U0001f642 \u0434\u043e\u043c. \u0414\u043e\u043c "
              "\u4ed6\u4f4f\u3002\u4f1a I. a. \"yes.\" (no.) **b.**").split()
    rng = random.Random(619)
    for _ in range(4000):
        lines = [[rng.choice(pieces) for _ in range(rng.randint(1, 9))]
                 for _ in range(rng.randint(1, 4))]
        before = "\n".join(" ".join(words) for words in lines)
        for k in range(rng.randint(1, 3)):
            words = rng.choice(lines)
            words[rng.randrange(len(words)):][:rng.randint(0, 1)] = []
            words.insert(rng.randint(0, len(words)),
                         f"new{k}" + rng.choice(["", ".", "?"]))
        after = "\n".join(" ".join(words) for words in lines)
        listed = _alone(before, after) or ""
        told = listed.split(REMOVED_BY_USER)[0].split()
        for word in after.split():
            assert not word.startswith("new") or word in told, (
                before, after, listed)


def test_what_may_be_the_other_half_is_not_a_removed_sentence():
    """Two edits of one text. They end the first sentence with a short name:
    the point after it may stand inside a sentence. The first one's
    correction is not undone by the list of the second."""
    text = "On Sundays always meets Ann. Works all week as a nurse."
    first = text.replace("On Sundays", "On Mondays")
    second = text.replace("as a nurse", "as a cook")
    assert _alone(text, second).startswith(second)
    (new, new2), (old, old2) = (
        [a + b for a, b in zip(changed_sentences(text, first),
                               changed_sentences(text, second))])
    assert only_changes(text, second, {new, new2}, {old, old2}) == _lines(
        "Works all week as a cook.", "", REMOVED_BY_USER,
        "Works all week as a nurse.")


def test_a_heading_they_removed_goes_with_what_stood_under_it():
    text = "### A\nTea is good.\n\n### B\nMilk is bad."
    _written, gone = changed_sentences(text, "### A\nTea is good.")
    assert gone == ["### B", "Milk is bad."]
    assert without_sentences(text, gone) == "### A\nTea is good."
    other = text + "\nBeer is worse."
    assert without_sentences(other, gone) == \
        "### A\nTea is good.\n\n### B\nBeer is worse."


def test_a_heading_to_which_they_added_words_is_not_removed():
    """A rebuilt profile keeps its own heading: their words reach it with
    the edit, and the request is the one it was."""
    text = "### A\nTea is good."
    after = text.replace("### A", "### A (not mine)")
    assert changed_sentences(text, after) == (["### A (not mine)"], [])
    assert without_sentences(text, changed_sentences(text, after)[1],
                             headings_in_place(text, after)) is text


def test_words_they_took_out_of_a_heading_are_out():
    text = "### A (not mine)\nTea is good.\n\n### B\nMilk is bad."
    after = text.replace(" (not mine)", "")
    _written, gone = changed_sentences(text, after)
    instead = headings_in_place(text, after)
    assert (gone, instead) == (["### A (not mine)"],
                               {"### A (not mine)": "### A"})
    assert without_sentences(text + "\nMore.", gone, instead) == \
        after + "\nMore."


def test_what_a_later_edit_took_back_is_no_change_any_more():
    """They removed the second sentence again later, and wrote one they had
    removed here again."""
    twice = STOPPED.replace("Has a cat.", "Has two cats.")
    stands = {"I stopped nursing.", "Has a cat."}
    assert only_changes(PARAGRAPH, twice, stands) == _lines(
        "### SURFACE MAP", "I stopped nursing.", "", REMOVED_BY_USER,
        "Works as a night nurse.")
    assert only_changes(PARAGRAPH, twice, stands, only_removed=True) == \
        _lines(REMOVED_BY_USER, "Works as a night nurse.")


@pytest.mark.parametrize("line, sentences", [
    ('**Work.** A "good" one (they say.) For 3.5 years! Why? Yes',
     ["**Work.**", 'A "good" one (they say.)', "For 3.5 years!", "Why?",
      "Yes"]),
    ("1. First. Second", ["First.", "Second"]),
    ("* no full stop at the end", ["no full stop at the end"]),
    ("\u4ed6\u4f4f\u5728\u8fd9\u91cc\u3002\u4ed6\u4f1a\u6e38\u6cf3\u3002",
     ["\u4ed6\u4f4f\u5728\u8fd9\u91cc\u3002",
      "\u4ed6\u4f1a\u6e38\u6cf3\u3002"]),
    ("---", []),
    ("Sees Dr. Brown every week. Has a cat.",
     ["Sees Dr. Brown every week.", "Has a cat."]),
    ("Born on 15. March 1980 in Brno. Has a cat.",
     ["Born on 15. March 1980 in Brno.", "Has a cat."]),
    ("15. b\u0159ezna 1980 doma.", ["15. b\u0159ezna 1980 doma."]),
    ("Narozen 15. 3. 1980 v Brn\u011b. M\u00e1 malou ko\u010dku.",
     ["Narozen 15. 3. 1980 v Brn\u011b.", "M\u00e1 malou ko\u010dku."]),
    ("Vst\u00e1v\u00e1 ve 4 hod. r\u00e1no, tj. brzy, s J. Nov\u00e1kem.",
     ["Vst\u00e1v\u00e1 ve 4 hod. r\u00e1no, tj. brzy, s J. Nov\u00e1kem."]),
    ("Likes e.g. St. Ives, tea etc. Has a cat.",
     ["Likes e.g. St. Ives, tea etc.", "Has a cat."]),
    ("Has lived there since 1980. My sister left.",
     ["Has lived there since 1980.", "My sister left."]),
    ("i like the tea here. my sister likes milk.",
     ["i like the tea here.", "my sister likes milk."]),
    ("\u091a\u093e\u092f \u0905\u091a\u094d\u091b\u0940 \u0939\u0948"
     "\u0964 \u0926\u0942\u0927 \u092c\u0941\u0930\u093e \u0939\u0948"
     "\u0964",
     ["\u091a\u093e\u092f \u0905\u091a\u094d\u091b\u0940 \u0939\u0948"
      "\u0964",
      "\u0926\u0942\u0927 \u092c\u0941\u0930\u093e \u0939\u0948\u0964"]),
    ("#1 is my family. Has a cat.", ["#1 is my family.", "Has a cat."]),
    ("### LIGHT MAP. Of me", ["### LIGHT MAP. Of me"]),
])
def test_where_a_sentence_ends(line, sentences):
    assert changed_sentences("", line) == (sentences, [])
