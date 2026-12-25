"""What the person wrote into their profile is never lost by a rebuild, an
import or an update (#619). In a small world (profile_world): the stories
that once lost something, random ones, and the rules by themselves
(utils/profile_edits). After every step of a story the world checks that
each version the person saved is contained in the profile or waits to be
merged, and that their words are in the text of the one or the other.
"""
import os
import sys
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")
sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402

from backend.tests import profile_world as pw  # noqa: E402

WAYS = list(pw.WAYS)


@pytest.fixture
def world(monkeypatch, tmp_path):
    with pw.open_world(monkeypatch, tmp_path / "world.db") as made:
        yield made


# ── the stories that lost something, and their neighbours ────────────────

REST = ("rest", {})
# A finished profile over two years of writing.
FINISHED = [("import_writing", {"months_ago": 26, "months": 24,
                                "units": 200_000}), REST]


def edit(subject="river", change="add", of=0):
    return "edit", {"change": change, "subject": subject, "of": of}


def writing_from(months_ago):
    return "import_writing", {"months_ago": months_ago, "units": 20_000,
                              "months": 1}


# The import of older writing makes the page show the chain's version from
# before it, without the first edit; the person edits what they see.
BOTH = [edit("river"), writing_from(14), edit("clinic"), REST]
# The oldest version the page ever showed.
FIRST_FORM = 99

STORIES = {
    # The issue: the second edit ended the wait of the first.
    "an edit of a rebuild's unfinished step": BOTH,
    # The first repair (taken out again): the merge named the first edit
    # only, so the next rebuild left out the second, the newest.
    "a second rebuild after both were merged":
        BOTH + [writing_from(60), REST],
    # The neighbour: new writing after the two merges, no rebuild.
    "an update after both were merged":
        BOTH + [("write", {"units": 90_000}), REST],
    # A form that was open since before the last edit. The first repair
    # did not help here, nor in the next three.
    "an edit of a version from before the last edit":
        [edit("river"), edit("clinic", of=1), REST, writing_from(60), REST],
    # Three edits, each of a text that lacks the ones before.
    "three edits that never saw each other":
        [edit("river"), edit("clinic", of=1), edit("garden", of=2), REST,
         ("write", {"units": 90_000}), REST],
    # The second edit was made on the merge of the first; the third, in an
    # old form, changes the second's line again: nothing is left of the
    # second, whose text was the only one that held the first.
    "the edit between the first and the last is replaced":
        [edit("river"), ("rebuild", {}), REST, edit("cello", "rewrite"),
         edit("cello", "rewrite", of=FIRST_FORM), REST],
    # The same with two edits in between, each on a merge of the last one.
    "both edits between the first and the last are replaced":
        [edit("river"), ("rebuild", {}), REST, edit("cello", "rewrite"),
         ("rebuild", {}), REST, edit("cello", "rewrite"),
         edit("cello", "rewrite", of=FIRST_FORM), REST],
    # Nothing was lost here before: the edit lands while the rebuild's
    # first request is out.
    "an edit while the rebuild's first step runs":
        [edit("river"), ("rebuild", {}), edit("clinic"), REST],
    # Back to a version from before the second edit: the first is kept.
    "back to the version the second edit was made on":
        [edit("river"), writing_from(14), edit("clinic"),
         ("go_back", {"to": 1}), REST],
    # The person corrects the same line twice: the later one stands.
    "the same line in both edits":
        [edit("river", "rewrite"), writing_from(14),
         edit("river", "rewrite"), REST, writing_from(60), REST],
    # The rows and the queue as the code before the repair left them.
    "the repair arrives between the two edits":
        [edit("river"), writing_from(14), ("repair", {}), edit("clinic"),
         REST, writing_from(60), REST],
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("name", list(STORIES))
def test_a_story_keeps_every_edit(world, name, way):
    pw.tell(world, 1, way, FINISHED + STORIES[name])


# How many random stories each way of building gets here; many more run
# with PROFILE_STORIES=<n> (and PROFILE_STORIES_FROM=<seed>).
RANDOM = int(os.environ.get("PROFILE_STORIES") or 6)
FIRST = int(os.environ.get("PROFILE_STORIES_FROM") or 1)


@pytest.mark.parametrize("way", WAYS)
def test_random_stories_lose_nothing(world, way):
    for seed in range(FIRST, FIRST + RANDOM):
        try:
            pw.a_story(world, seed, way, length=14)
        except pw.Failure as failure:
            short = pw.shorten(world, seed, way, failure.story)
            pytest.fail(f"{failure}\n\nshortest: {short}")


# ── what it costs ────────────────────────────────────────────────────────

# Two edits, each made while nothing ran, and what makes the profile be
# written again: new writing, then an import of older writing.
ORDINARY = FINISHED + [
    edit("river"), ("write", {"units": 90_000}), REST,
    edit("clinic"), writing_from(14), REST]


@pytest.mark.parametrize("way, calls", [
    ("chain", 13), ("chain, batch", 10), ("windows", 20),
    ("windows, task", 20), ("both", 20)])
def test_an_ordinary_sequence_asks_the_model_as_often_as_before(
        world, way, calls):
    """``calls``: how many requests the code before #619 made for the same
    steps."""
    pw.tell(world, 1, way, ORDINARY)
    assert len(world.model.calls) == calls


@pytest.mark.parametrize("way", WAYS)
def test_what_was_merged_before_the_repair_is_not_merged_again(world, way):
    """Versions saved before the two lists existed have none: a merge among
    them stands for the version it names and the edits before that one."""
    pw.tell(world, 1, way, ORDINARY)
    calls = len(world.model.calls)
    assert world.do("repair") is None        # the rows are without lists now
    world.do(*REST)
    assert len(world.model.calls) == calls


# ── the rules, one at a time ─────────────────────────────────────────────

def _saved_id(note):
    """The version an edit made, from its note ("5 -> 6 {u1}")."""
    return int(note.split(" -> ")[1].split()[0])


def _in_use(world):
    """The profile in use: (its id, what it merged, what waits there)."""
    with world.process():
        profile = world.profile()
        return (profile.id, profile.merged_profile_ids,
                profile.waiting_profile_ids)


def test_a_chain_notes_what_waits_and_what_it_merged(world):
    from backend.models import UserProfile
    pw.tell(world, 1, "chain", FINISHED)
    first = _saved_id(world.do(*edit("river")))
    assert _in_use(world) == (first, None, [])
    world.do(*writing_from(14))              # the page shows an older text
    assert _in_use(world)[2] == [first]
    second = _saved_id(world.do(*edit("clinic")))
    assert _in_use(world) == (second, None, [first])
    world.do(*REST)
    assert _in_use(world)[2] == []
    with world.process():
        merge = UserProfile.query.filter(
            UserProfile.merged_profile_id.isnot(None)).one()
        assert merge.merged_profile_id == first
        assert merge.merged_profile_ids == [first]
        assert merge.waiting_profile_ids == []


def test_a_window_sets_final_names_every_edit_it_read(world):
    pw.tell(world, 1, "windows", FINISHED)
    first = _saved_id(world.do(*edit("river")))
    second = _saved_id(world.do(*edit("clinic", of=1)))
    assert _in_use(world) == (second, None, [first])
    world.do("rebuild")
    world.do(*REST)
    assert _in_use(world)[1:] == ([first, second], [])


def test_a_line_changed_in_two_forms_is_the_later_one_without_a_request(
        world):
    """The second form was open since before the first was saved, and both
    change the same line only: nothing of the first is left to merge."""
    pw.tell(world, 1, "chain", FINISHED)
    first = _saved_id(world.do(*edit("river", "rewrite")))
    second = _saved_id(world.do(*edit("river", "rewrite", of=1)))
    assert _in_use(world) == (second, None, [first])
    calls = len(world.model.calls)
    world.do(*REST)
    assert len(world.model.calls) == calls
    assert _in_use(world) == (second, [first], [])
