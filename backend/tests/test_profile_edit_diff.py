"""#421, option (c) (Peter, voice review 2026-11-10): what a rebuild
merges for an older round of the user's profile edits
(utils/profile_edit_diff.older_edit). Pure text; every profile text here
is invented."""
import pytest

from backend.utils.profile_edit_diff import (
    REMOVED_BY_USER, changed_sentences, older_edit, only_changes,
    without_sentences)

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


def test_moving_and_spacing_are_no_changes():
    moved = PARAGRAPH.replace("Works as a night nurse. ", "").replace(
        "- Plays the cello.",
        "Plays  the cello.\n\nWorks as a night nurse.")
    assert changed_sentences(PARAGRAPH, moved) == ([], [])
    assert only_changes(PARAGRAPH, moved, set()) is None


def test_headings_and_the_dates_above_a_profile_are_no_sentences():
    dated = "[Covers data through 2026-03-01 (90K tokens)]\n" + PARAGRAPH
    assert changed_sentences(dated, PARAGRAPH) == ([], [])
    assert changed_sentences("### OLD\nTea.", "### NEW\nTea.") == ([], [])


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
])
def test_where_a_sentence_ends(line, sentences):
    assert changed_sentences("", line) == (sentences, [])
