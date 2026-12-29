"""A model's edit of an artifact in which a person has put language marks
(A.260, utils/language_marks.py): it matches the text people see, a mark
inside the change goes with it, and all others stay as they are."""
import json
import random

import pytest

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    UserArtifact, _build_chain, _db, _mk_artifact, _run_update, app)
from backend.utils import language_marks as lm
from backend.utils.text_edits import apply_text_edits

NOTES = ("# Intentions\n- <lang CS>řeka a most</lang>, on Sundays\n"
         "- call Jana\n- „<lang de>der Fluss</lang>“ <lang de>im Tal</lang>\n"
         "- call Jana's brother\n")


def _edited(old, new, text=NOTES):
    out, error = apply_text_edits(
        text, [{"old_text": old, "new_text": new}], marked=True)
    assert error is None, error
    assert lm.visible(out) == lm.visible(text).replace(old, new)
    return out


@pytest.mark.parametrize("old, new, stored", [
    # Outside every mark: they stay as they are written.
    ("# Intentions", "# What I want",
     NOTES.replace("# Intentions", "# What I want")),
    # With a mark in what the edit only repeats.
    ("- řeka a most, on Sundays", "- řeka a most, on Mondays",
     NOTES.replace("Sundays", "Mondays")),
    ("- řeka a most, on Sundays\n", "- řeka a most, on Sundays\n- rest\n",
     NOTES.replace("Sundays\n", "Sundays\n- rest\n")),
    # The whole passage, with and without what is around it.
    ("řeka a most", "the river",
     NOTES.replace("<lang CS>řeka a most</lang>", "the river")),
    ("- řeka a most, on Sundays\n", "",
     NOTES.replace("- <lang CS>řeka a most</lang>, on Sundays\n", "")),
    # Inside it: at its beginning, in the middle, at its end.
    ("řeka", "voda", NOTES.replace("řeka", "voda")),
    ("ka a mo", "ky a mo", NOTES.replace("řeka", "řeky")),
    ("a most", "a mosty", NOTES.replace("most", "mosty")),
    ("řeka a", "řeka, voda a", NOTES.replace("řeka", "řeka, voda")),
    # It begins inside the passage and ends after it.
    ("most, on Sundays", "a walk",
     NOTES.replace("most</lang>, on Sundays", "</lang>a walk")),
    # It begins before the passage and ends inside it.
    ("Intentions\n- řeka", "Plans\n- the river",
     NOTES.replace("Intentions\n- <lang CS>řeka",
                   "Plans\n- the river<lang CS>")),
    # From inside one passage into another; only the quotation marks and no
    # word is left of the first in the next.
    ("most, on Sundays\n- call Jana\n- „der Fluss“ im", "walks at",
     NOTES.replace("most</lang>, on Sundays\n- call Jana\n- „<lang de>der "
                   "Fluss</lang>“ <lang de>im", "</lang>walks at<lang de>")),
    # Something new directly before and after a passage is not in it.
    ("\n- řeka", "\n- my řeka", NOTES.replace("<lang CS>", "my <lang CS>")),
    ("a most", "a most here", NOTES.replace("most</lang>", "most</lang> here")),
])
def test_an_edit_changes_the_text_and_no_other_mark(old, new, stored):
    assert _edited(old, new) == stored


def test_a_passage_without_a_word_left_loses_its_marks():
    text = "It is <lang cs>„řeka“</lang>, <lang cs>...</lang> and so on"
    assert _edited("řeka", "a river", text) == (
        "It is „a river“, <lang cs>...</lang> and so on")


def test_passages_in_each_other():
    text = "a <lang cs>řeka <lang de>Fluss Tal</lang> most</lang> b"
    assert _edited("Tal", "Wald", text) == text.replace("Tal", "Wald")
    assert _edited("Tal most", "vlak", text) == (
        "a <lang cs>řeka <lang de>Fluss </lang>vlak</lang> b")
    assert _edited("řeka Fluss", "vlak", text) == (
        "a <lang cs>vlak<lang de> Tal</lang> most</lang> b")
    assert _edited("Fluss Tal", "údolí", text) == (
        "a <lang cs>řeka údolí most</lang> b")


def test_an_edit_that_makes_code_of_a_passage_shows_no_mark():
    text = "`a <lang cs>řeka</lang> b"
    assert _edited(" b", "` b", text) == "`a řeka` b"


def test_the_places_are_counted_in_the_text_people_see():
    text = "<lang cs>řeka</lang> and řeka"
    _, error = apply_text_edits(
        text, [{"old_text": "řeka", "new_text": "x"}], marked=True)
    assert "matches 2 places" in error
    out, error = apply_text_edits(text, [
        {"old_text": "řeka and", "new_text": "the bridge and"},
        {"old_text": "řeka", "new_text": "the river"}], marked=True)
    assert (out, error) == ("the bridge and the river", None)
    # The to-do merge's model gives marks back as it read them.
    assert apply_text_edits(text, [{
        "old_text": "<lang cs>řeka</lang>", "new_text": "x"}])[0] == (
            "x and řeka")


def test_any_edit_leaves_the_language_of_the_rest():
    """Whatever is changed: people see exactly that change, and each word
    outside it has its language, unless its whole passage went."""
    dice = random.Random(5)
    words = ["řeka", "most", "a", "der", "Fluss", ",", "-"]
    for _ in range(3000):
        raw = " ".join(
            dice.choice(["{}", "{}", "<lang cs>{}</lang>",
                         "<lang de>{} <lang fr>{}</lang> {}</lang>"]).replace(
                "{}", " ".join(dice.choices(words, k=dice.randint(1, 3))))
            for _ in range(dice.randint(1, 5)))
        shown = lm.visible(raw)
        start = dice.randint(0, len(shown))
        end = dice.randint(start, len(shown))
        new = " ".join(dice.choices(words, k=dice.randint(0, 3)))
        out = lm.replaced(raw, start, end, new)
        after = shown[:start] + new + shown[end:]
        assert lm.visible(out) == after
        # Closed marks only: nothing of a mark is left when they are taken.
        assert "lang" not in after

        def languages(text):
            return [code for piece, code in lm._pieces(text)
                    for _sign in piece]
        had, has = languages(raw), languages(out)
        # As far as a changed word reaches.
        while start and shown[start - 1].isalnum():
            start -= 1
        rest = len(shown) - end
        while rest and shown[len(shown) - rest].isalnum():
            rest -= 1
        for before, now, sign in zip(
                had[:start] + had[len(had) - rest:],
                has[:start] + has[len(has) - rest:],
                shown[:start] + shown[len(shown) - rest:]):
            assert before == now or not sign.isalnum()


# ── A whole turn ────────────────────────────────────────────────────────

INTENTIONS = ("## Now\n- finish the <lang cs>řeka</lang> story\n"
              "- lives in Prague")


@pytest.mark.parametrize("old, new, stored", [
    # As people see it, as the model has read it, and with half a pair.
    ("- lives in Prague", "- lives in Brno",
     INTENTIONS.replace("Prague", "Brno")),
    ("- finish the řeka story", "- finish the řeka story in May",
     INTENTIONS.replace("story", "story in May")),
    ("- finish the <lang cs>řeka</lang> story",
     "- finish the <lang cs>řeka</lang> story in May",
     INTENTIONS.replace("story", "story in May")),
    ("the <lang cs>řeka", "the <lang cs>voda",
     INTENTIONS.replace("<lang cs>řeka</lang>", "voda")),
])
@pytest.mark.parametrize("told", [True, False])
def test_a_model_updates_an_artifact_with_marks(
        app, monkeypatch, told, old, new, stored):  # noqa: F811
    from backend.tests.test_retrieval_loop import _llm_task_mod
    monkeypatch.setattr(
        _llm_task_mod.language_marks, "are_on", lambda _config: told)
    alice, _system, user_node, llm_node = _build_chain("textmode")
    _mk_artifact(alice.id, "intentions", INTENTIONS, title="Intentions")
    _db.session.commit()
    second, entry = _run_update(alice, user_node, llm_node, {
        "kind": "intentions", "base_version": 1,
        "edits": [{"old_text": old, "new_text": new}]})
    assert entry["status"] == "success", entry
    assert "'intentions' updated to v2" in second
    latest = UserArtifact.latest_for(alice.id, "intentions")
    assert latest.get_content() == stored


def test_a_mark_a_person_never_closed_stops_no_edit(app):  # noqa: F811
    text = "- finish the <lang cs>řeka story\n- lives in Prague"
    alice, _system, user_node, llm_node = _build_chain("textmode")
    _mk_artifact(alice.id, "memory", text, title="Memory")
    _db.session.commit()
    _, entry = _run_update(alice, user_node, llm_node, {
        "kind": "memory", "base_version": 1, "edits": [
            {"old_text": "- finish the <lang cs>řeka story",
             "new_text": "- finish the story"},
            {"old_text": "Prague", "new_text": "Brno"}]})
    assert entry["status"] == "success", entry
    assert UserArtifact.latest_for(alice.id, "memory").get_content() == (
        "- finish the story\n- lives in Brno")


def test_the_approval_shows_the_same_edit(app):  # noqa: F811
    from backend.utils.tool_approvals import _artifact_preview
    alice, _system, _user_node, _llm_node = _build_chain("textmode")
    kept = _mk_artifact(alice.id, "memory", INTENTIONS, title="Memory")
    _db.session.commit()
    preview = _artifact_preview({
        "tool": "update_artifact", "kind": "memory",
        "previous_artifact_id": kept.id, "input": {
            "kind": "memory", "base_version": 1, "edits": [
                {"old_text": "the řeka story", "new_text": "the řeka tale"},
            ]}}, alice.id)
    assert "error" not in preview, json.dumps(preview)
    assert {"type": "add", "text": "- finish the <lang cs>řeka</lang> tale"} \
        in preview["lines"]
