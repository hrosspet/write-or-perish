"""The entries of an intentions document and the edits the Intentions page
makes to one of them (utils/intention_entries.py): text in, text out. The
document is made up."""
import pytest

from backend.utils import intention_entries as ie

DOC = """# Endorsed
## Make the repair café run without me
*held since 2025-01-02 — active*
It should open on a Saturday when I am away.
Two people know where the keys are.
- in their words: "I want it to live without me"
- 2026-03-01: said it again

# Inferred
## Be a beginner in front of people
*noticed 2026-02-01 — inferred, unconfirmed*
They keep starting what they can't do yet. Mostly alone.
- noticed from the pottery course

## Keep one evening for nobody
*inferred, unconfirmed*
An evening without a plan.
"""


def _entry(text, name):
    return next(e for e in ie.parse(text) if e.name == name)


def _endorse(text, name):
    return ie.endorse(text, _entry(text, name).key)


def _delete(text, name):
    return ie.delete(text, _entry(text, name).key)


def test_the_entries_and_their_groups():
    found = ie.parse(DOC)
    assert [(e.name, e.kind) for e in found] == [
        ("Make the repair café run without me", "endorsed"),
        ("Be a beginner in front of people", "inferred"),
        ("Keep one evening for nobody", "inferred")]
    assert found[1].status == "noticed 2026-02-01 — inferred, unconfirmed"
    assert ie.parse("") == ie.parse(None) == ie.parse("just a note") == []


@pytest.mark.parametrize("text,kind", [
    ("## A\nb", None),                             # no group
    ("# Fulfilled\n## A\n*fulfilled*\nb", None),   # a group of their own
    ("## A\n*inferred, unconfirmed*\nb", "inferred"),
    ("# Endorsed\n## A\n*unconfirmed*\nb", "inferred"),
    ("# ENDORSED (mine)\n## A\nb", "endorsed"),
    ("# Inferred\n## A\n*active*\nb", "inferred"),
])
def test_which_group_an_entry_is_of(text, kind):
    assert [e.kind for e in ie.parse(text)] == [kind]


def test_a_key_stands_for_the_exact_text():
    before = {e.name: e.key for e in ie.parse(DOC)}
    for edit in (("alone", "alone "), ("They keep", "they keep"),
                 ("pottery", "Pottery"), ("*noticed", "_noticed")):
        changed = {e.name: e.key for e in ie.parse(DOC.replace(*edit, 1))}
        name = "Be a beginner in front of people"
        assert changed.pop(name) != before[name], edit
        # The others are what they were.
        assert changed.items() <= before.items()
    # Blank lines after an entry, and where it stands, are not its text.
    moved = "Some words.\n\n" + DOC.replace(
        "# Inferred\n", "\n\n# Inferred\n\n\n")
    assert {e.name: e.key for e in ie.parse(moved)} == before


def test_equal_entries_have_their_own_keys():
    twice = "# Inferred\n## A\n*inferred*\nb\n\n## A\n*inferred*\nb\n"
    first, second = ie.parse(twice)
    assert first.key != second.key
    # With one of them gone, neither key is known: it cannot be told which
    # one the page meant.
    left, _ = ie.delete(twice, second.key)
    assert left == "# Inferred\n## A\n*inferred*\nb\n"
    assert ie.find(left, first.key) is ie.find(left, second.key) is None


# ── What others would read ──────────────────────────────────────────────

def test_the_text_to_publish_is_the_name_and_the_plain_sentences():
    assert ie.parse(DOC)[0].text == (
        "Make the repair café run without me\n\n"
        "It should open on a Saturday when I am away.\n"
        "Two people know where the keys are.")


@pytest.mark.parametrize("line", [
    "- in their words: \"SECRET\"", "* in their words: SECRET",
    "+ SECRET", "• SECRET", "1. SECRET", "> SECRET",
    "in their words: \"SECRET\"", "In my own words: SECRET",
    "**in their words:** SECRET", "*in their words: SECRET*",
    "noticed from SECRET", "Noticed 2026-01-01 from SECRET",
    "evidenced 2020-01-01 to 2021-01-01 SECRET",
    "2026-03-01: SECRET", "- 2026-03-01: SECRET", "1. 3. 2026: SECRET",
    "- a note\n  SECRET goes on", "- a note\nSECRET goes on",
    "- a note\n\n  SECRET second paragraph", "> a\nSECRET",
    "### SECRET", "<!-- SECRET -->", "| SECRET |", "_SECRET_",
])
def test_quotes_and_notes_are_never_in_it(line):
    text = (f"# Endorsed\n## Name\n*held since 2025 — active*\nOne.\n{line}\n"
            "\nTwo.\n")
    entry, = ie.parse(text)
    assert entry.text == "Name\n\nOne.\n\nTwo."


def test_an_entry_with_nothing_but_its_name():
    entry, = ie.parse("# Endorsed\n## Name\n*active*\n- a note")
    assert entry.text == "Name" and entry.first_sentence == ""


@pytest.mark.parametrize("body,first", [
    ("They keep starting. Mostly alone.", "They keep starting."),
    ("No end here", "No end here"),
    ("“Is it?” they ask. Then more.", "“Is it?”"),
    ("word " * 200, ("word " * 60).strip() + "…"),
])
def test_the_first_sentence(body, first):
    assert ie.parse(f"# Inferred\n## A\n{body}")[0].first_sentence == first


# ── "This is mine" ──────────────────────────────────────────────────────

def test_endorsing_moves_the_entry_and_changes_only_its_status():
    assert _endorse(DOC, "Be a beginner in front of people") == """# Endorsed
## Make the repair café run without me
*held since 2025-01-02 — active*
It should open on a Saturday when I am away.
Two people know where the keys are.
- in their words: "I want it to live without me"
- 2026-03-01: said it again

## Be a beginner in front of people
*noticed 2026-02-01 — active*
They keep starting what they can't do yet. Mostly alone.
- noticed from the pottery course

# Inferred
## Keep one evening for nobody
*inferred, unconfirmed*
An evening without a plan.
"""


@pytest.mark.parametrize("before,after", [
    ("inferred, unconfirmed", "active"),
    ("inferred", "active"),
    ("unconfirmed (inferred)", "active"),
    ("evidenced 2020-01-01 to 2021-02-03 — inferred, unconfirmed",
     "evidenced 2020-01-01 to 2021-02-03 — active"),
    ("inferred and unconfirmed, since May", "active, since May"),
    ("noticed 2026-02-01", "noticed 2026-02-01 — active"),
    ("fulfilled, inferred", "fulfilled"),
    ("active", "active"),
])
def test_the_status(before, after):
    text = _endorse(f"# Inferred\n## A\n*{before}*\nb", "A")
    assert text.startswith(f"# Endorsed\n## A\n*{after}*\nb")


def test_an_entry_without_a_status_gets_one():
    assert _endorse("# Endorsed\n\n# Inferred\n## A\nb\n- c\n", "A") == (
        "# Endorsed\n\n## A\n*active*\nb\n- c\n\n# Inferred\n")


def test_without_an_endorsed_group_one_is_made():
    text = _endorse("# Inferred\n## A\n*inferred*\nb\n\n## B\n*inferred*\nc",
                    "A")
    assert text == ("# Endorsed\n## A\n*active*\nb\n\n"
                    "# Inferred\n## B\n*inferred*\nc")
    # Entries of no group stay of none.
    text = _endorse("## Mine\nx\n\n## A\n*inferred*\nb", "A")
    assert [(e.name, e.kind) for e in ie.parse(text)] == [
        ("Mine", None), ("A", "endorsed")]


def test_an_inferred_entry_among_the_endorsed_stays_where_it_is():
    text = "# Endorsed\n## A\n*inferred*\nb\n\n## B\n*active*\nc\n"
    assert _endorse(text, "A") == text.replace("*inferred*", "*active*")


def test_only_an_inferred_entry_can_be_endorsed_or_deleted():
    key = ie.parse(DOC)[0].key
    assert ie.endorse(DOC, key) is ie.delete(DOC, key) is None
    assert ie.endorse(DOC, "nothing") is ie.delete(DOC, "nothing") is None


# ── "Delete", and back ──────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["Be a beginner in front of people",
                                  "Keep one evening for nobody"])
@pytest.mark.parametrize("doc", [DOC, DOC.rstrip(), DOC + "\n\n",
                                 DOC.replace("\n", "\r\n")])
def test_an_undo_gives_back_the_very_same_text(doc, name):
    after, gone = _delete(doc, name)
    assert name not in after and gone["name"] == name
    assert ie.restore(after, gone) == doc


def test_an_undo_of_the_only_entry():
    after, gone = _delete("## A\n*inferred*\nb", "A")
    assert after == "" and ie.restore(after, gone) == "## A\n*inferred*\nb"


def test_an_undo_after_another_change_puts_it_last_among_the_inferred():
    name = "Be a beginner in front of people"
    after, gone = _delete(DOC, name)
    changed = after.replace("Two people know", "Three people know")
    back = ie.restore(changed, gone)
    assert [(e.name, e.kind) for e in ie.parse(back)] == [
        ("Make the repair café run without me", "endorsed"),
        ("Keep one evening for nobody", "inferred"), (name, "inferred")]
    assert _entry(back, name).block == _entry(DOC, name).block
    # Restoring what is on the list again changes nothing.
    assert ie.restore(back, gone) == back
    # And without an Inferred group one is made.
    back = ie.restore("# Endorsed\n## B\nc\n", gone)
    assert [(e.name, e.kind) for e in ie.parse(back)] == [
        ("B", "endorsed"), (name, "inferred")]


def test_a_run_s_list_without_the_deleted_names():
    gone = {ie.normal_name("  Be a  BEGINNER in front of *people*")}
    left = ie.without_names(DOC, gone)
    assert left == _delete(DOC, "Be a beginner in front of people")[0]
    assert ie.without_names(DOC, set()) == DOC
