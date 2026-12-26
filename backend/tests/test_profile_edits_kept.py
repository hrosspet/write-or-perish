"""What the person wrote into their profile is never lost by a rebuild, an
import or an update (#619). In a small world (profile_world): the stories
that once lost something, random ones, and the rules by themselves
(utils/profile_edits). After every step of a story the world checks that
each version the person saved is contained in the profile or waits to be
merged, that their words are in the text of the one or the other, and that
none they removed came back.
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


def edit(subject="river", change="add", of=0, also=None):
    return "edit", {"change": change, "subject": subject, "of": of,
                    "also": also}


def writing_from(months_ago):
    return "import_writing", {"months_ago": months_ago, "units": 20_000,
                              "months": 1}


def new_writing_and_meanwhile(step):
    """New writing is read, in several requests; ``step`` comes when the
    first results are saved (a task's third request, or the next request
    after a batch)."""
    return [("write", {"units": 260_000}), ("hour", {}),
            ("run", {"during": (3, *step)}),
            ("collect", {"during": (1, *step)})]


# The import of older writing makes the page show the chain's version from
# before it, without the first edit; the person edits what they see.
BOTH = [edit("river"), writing_from(14), edit("clinic"), REST]
# The oldest version the page ever showed.
FIRST_FORM = 99
REWORDED_AND_DELETED = [("own_words", {}), edit("river"), ("rebuild", {}),
                        REST, edit(change="drop")]

# An edit, and an update after it: what they change next is not one round of
# edits with it.
CORRECTED_BEFORE = [edit("river", "rewrite"), ("write", {"units": 90_000}),
                    REST]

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
    # The same, and the old form still has a line the person corrected in
    # the last edit: their text of today holds it, unchanged.
    "an old form with a line that was corrected since":
        [edit("clinic", "rewrite"), edit("clinic", "rewrite"),
         edit("garden", of=1), REST],
    # Three edits, each of a text that lacks the ones before.
    "three edits that never saw each other":
        [edit("river"), edit("clinic", of=1), edit("garden", of=2), REST,
         ("write", {"units": 90_000}), REST],
    # One version edited on in two forms, beside an edit that neither has
    # seen: what the two have in common is in both texts and in no other.
    "one version edited in two forms":
        [edit("river", "rewrite"), edit("sister", of=1), edit("clinic"),
         edit("cello", of=1), REST],
    # Two sentences of one paragraph, each corrected in a form without the
    # other: to a comparison by lines they are one line, changed twice.
    "two sentences of one paragraph":
        [edit("river", "rewrite"), edit("cello", "rewrite", of=1), REST,
         writing_from(60), REST],
    # They write something into a heading's line and take it out again; the
    # profile an import goes back to has it still.
    "words in a heading, taken out again":
        [edit("novel", "heading"), ("write", {"units": 90_000}), REST,
         edit("novel", "heading"), edit("river"), writing_from(14), REST,
         writing_from(60), REST],
    "words in a heading, and an edit of a form without them":
        [edit("novel", "heading"), edit("river", of=1),
         edit("cello", "heading", of=1), writing_from(60), REST],
    # Two sentences of one paragraph, the second corrected in a text with
    # the first. The merge of the first leaves the paragraph to the second,
    # and while that one waits they edit the rebuild's unfinished step.
    "the second of two edits of one paragraph waits still":
        [edit("novel", "rewrite"), ("rebuild", {}), REST,
         edit("garden", "rewrite"), ("rebuild", {}),
         ("run", {"during": (7, *edit("sister", "rewrite"))}), ("hour", {}),
         ("collect", {}), ("collect", {}), edit("sister", "rewrite"), REST,
         writing_from(60), REST],
    # The second edit corrects the line of the first without having seen it;
    # the third, in the form with the first, is about another line.
    "a form with a line that was corrected in another form":
        [edit("clinic", "rewrite"), edit("clinic", "rewrite", of=1),
         edit("garden", "trim", of=1), REST],
    # The second edit was made on the first; the third, in the form with the
    # first alone, corrects that one's sentence again.
    "the first edit corrected in a form without the second":
        [edit("cello", "rewrite"), edit("river", "rewrite"),
         edit("cello", "rewrite", of=1), REST, writing_from(60), REST],
    # A chain's older versions still have the deleted sentence when the
    # chain is integrated at the end of a rebuild.
    "a sentence deleted before a rebuild":
        [edit("cello", "trim"), writing_from(14), REST],
    # A sentence they had replaced, written again word for word, in a form
    # that has not seen the one in its place.
    "a replaced sentence written again in another form":
        [edit("cello", "rewrite"), edit("river", "rewrite"),
         edit("river", "rewrite"), edit("clinic", "rewrite", of=2),
         edit("garden", "rewrite"), edit("river", "again"), REST,
         writing_from(60), REST],
    # They delete a sentence of theirs, and write it again word for word in
    # an old form. The rebuild merges the old form's edit before the other.
    "a deleted sentence written again in an old form":
        [edit("river"), edit(change="drop"), edit("river", "again", of=2),
         edit("clinic", of=1), writing_from(60), REST],
    # A merge put their sentence in other words, and they deleted it. Then
    # they edit an older text, and the first edit is merged again, in the
    # words it had: that merge has to say what was deleted since.
    "a reworded sentence deleted, then an edit of an unfinished step":
        [*REWORDED_AND_DELETED, writing_from(14), edit("clinic"), REST,
         writing_from(60), REST],
    "a reworded sentence deleted, then an edit of an old form":
        [*REWORDED_AND_DELETED, edit("clinic", of=FIRST_FORM), REST,
         writing_from(60), REST],
    # The line is deleted while new writing is read: the build began with
    # the text that still has it.
    "a line deleted while an update runs":
        [edit("river"), *new_writing_and_meanwhile(edit(change="drop")),
         REST, writing_from(60), REST],
    # The same with an edit the person goes back past.
    "back past an edit while an update runs":
        [edit("river"), *new_writing_and_meanwhile(("go_back", {"to": 1})),
         REST, writing_from(60), REST],
    # The same, back to their own earlier words: the build began with the
    # text in which they had replaced them.
    "back to an earlier edit while an update runs":
        [edit("river", "rewrite"), edit("river", "rewrite"),
         *new_writing_and_meanwhile(("go_back", {"to": 1})), REST,
         writing_from(60), REST],
    # And then an edit in a form that was open since before both.
    "back to an earlier edit, then an edit of an old form":
        [edit("river", "rewrite"), edit("river", "rewrite"),
         *new_writing_and_meanwhile(("go_back", {"to": 1})),
         edit("cello", "rewrite", of=FIRST_FORM), REST, writing_from(60),
         REST],
    # Back past a deletion, then an edit in the form without the sentence:
    # it is deleted again.
    "back past a deletion, then an edit of the form without the sentence":
        [edit("river", "rewrite"), edit(change="drop"),
         ("go_back", {"to": 1}), edit("cello", "rewrite", of=1), REST,
         writing_from(60), REST],
    # They delete their sentence, and a rebuild leaves it out while the
    # deletion waits still. They go back past the deletion, then save a page
    # that is open since that step of the rebuild.
    "back past a deletion, then an edit of a rebuild's step without the line":
        [*CORRECTED_BEFORE, edit("river", "trim"), ("rebuild", {}), REST,
         ("go_back", {"to": 3}), edit("cello", "rewrite", of=3), REST],
    # The same, and the merge left the sentence out of its base: four edits
    # in forms open since the first.
    "back past a deletion that a merge took out of its base":
        [edit("river", "rewrite"), edit("clinic", "rewrite"),
         edit("river", "trim", of=1), edit("sister", "rewrite", of=2), REST,
         ("go_back", {"to": 4}), edit("cello", "rewrite", of=2), REST],
    # They replaced a sentence of the model's, and deleted theirs later. An
    # import goes back to a text that has the model's still.
    "a replaced sentence, its replacement deleted, then an import":
        [*CORRECTED_BEFORE, edit("river", "trim"), writing_from(14), REST],
    # The second edit was made on the merge of the first; the third, in an
    # old form, changes the second's line again: nothing is left of the
    # second, whose text was the only one that held the first.
    "the edit between the first and the last is replaced":
        [edit("river"), ("rebuild", {}), REST, edit("cello", "rewrite"),
         edit("cello", "rewrite", of=FIRST_FORM), REST],
    # The same with two edits in between, the second made on a merge of the
    # first of them. The save in the old form changes both of their lines.
    "two edits between the first and the last are replaced":
        [edit("river"), ("rebuild", {}), REST, edit("cello", "rewrite"),
         ("rebuild", {}), REST, edit("clinic", "rewrite"),
         edit("cello", "rewrite", of=FIRST_FORM, also="clinic"), REST],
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
    # Back to a version without a list, saved while the first edit waited;
    # the second was made in the form with the first.
    "back to a version from before the repair":
        [edit("river"), writing_from(14), edit("clinic", of=1),
         ("repair", {}), ("go_back", {"to": 1}), REST],
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("name", list(STORIES))
def test_a_story_keeps_every_edit(world, name, way):
    pw.tell(world, 1, way, FINISHED + STORIES[name])


# Where the final merge is what the person sees and edits next.
@pytest.mark.parametrize("way", ["windows", "windows, task", "both"])
def test_a_merged_line_the_person_deleted_does_not_come_back(world, way):
    """The merge put their edit in words of its own, and they deleted that
    line. Then an old form is saved. The first edit is read as the second
    left it: merged by itself, nobody could tell that its line is the
    deleted one."""
    pw.tell(world, 1, way, FINISHED + REWORDED_AND_DELETED + [
        edit("clinic", of=FIRST_FORM)])
    assert world.said.gone == {"{u1}"}
    waiting = _in_use(world)[2]
    assert len(waiting) == 1
    world.do(*REST)                          # fails if {u1} came back
    assert _in_use(world)[2] == []


# Where a rebuild merges the edits one after the other, each on a page.
@pytest.mark.parametrize("way", ["chain", "chain, batch"])
def test_back_past_two_edits_the_one_before_them_waits_again(world, way):
    """They go back past two edits, the second a deletion, and save a page
    of the rebuild that was made while the deletion waited. The sentence is
    from the first edit of all, so that one must wait again. The edit in
    between has its words too, but it was gone back past itself: it isn't
    enough that the newest edit before the deletion waits again."""
    from backend.utils.profile_versions import visible_profiles_query
    pw.tell(world, 1, way, FINISHED + CORRECTED_BEFORE)
    before = _in_use(world)[0]
    for step in [edit("clinic"), *CORRECTED_BEFORE[1:],
                 edit("river", "trim")]:
        world.do(*step)
    deletion = _in_use(world)[0]
    for step in [("rebuild", {}), REST]:
        world.do(*step)
    with world.process():
        versions = [v.id for v in visible_profiles_query(world.user_id)]
        page = next(i for i, v in enumerate(world.shown(), start=1)
                    if v.merged_profile_ids
                    and deletion in v.waiting_profile_ids)
    world.do("go_back", {"to": versions.index(before)})
    world.do(*edit("cello", "rewrite", of=page))
    world.do(*REST)
    assert "{u1}" in world.text()


def test_the_world_notices_a_sentence_that_returns_at_an_old_version(
        world, monkeypatch):
    """The person deleted a sentence and went back past it, all before the
    lists; then they go back once more. Nobody can tell what waited there,
    but a sentence from before that is not among it. The world says so of
    code that brings the oldest edit back then."""
    from backend.utils import profile_edits
    went_back = profile_edits.note_went_back

    def brings_the_first_again(user, version, old, also=()):
        went_back(user, version, old, also)
        if old.waiting_profile_ids is None:
            profile_edits._write(user, version, [first])
    story = FINISHED + [
        edit("clinic"), edit(change="drop"), ("go_back", {"to": 2}),
        ("write", {"units": 90_000}), REST, edit("river"), ("repair", {}),
        ("go_back", {"to": 1}), writing_from(60), REST]
    pw.tell(world, 7, "chain", story)
    first = next(int(step.split("-> ")[1].split()[0])
                 for step in world.trace if "{u1}" in step)
    monkeypatch.setattr(profile_edits, "note_went_back",
                        brings_the_first_again)
    with pytest.raises(pw.Failure, match="came back"):
        pw.tell(world, 7, "chain", story)


def writing(months_ago, units, months):
    return "import_writing", {"months_ago": months_ago, "units": units,
                              "months": months}


# What the steered stories found, each by its seed, without the steps it
# does not need.
FOUND = {
    # They go back past three edits of one sentence and save the page of a
    # rebuild on which the second had taken the first one's place.
    1505: [
        writing(26, 6_000, 24), REST, ("write", {"units": 30_000}),
        edit("clinic", "rewrite"), REST, ("go_back", {"to": 1}),
        edit("cello", "reword"), edit("cello", "rewrite", 7, "cello"),
        edit("clinic", "trim", 8, "cello"), ("write", {"units": 90_000}),
        ("rebuild", {}), ("write", {"units": 90_000}), ("run", {}),
        ("go_back", {"to": 5}), edit("river", "rewrite", 4),
        edit("clinic", "trim", 8), REST],
    # A model puts a few words before a sentence with "Mjr. Oyster" inside,
    # and they replace it. Its second half was back for good.
    1638: FINISHED[:1] + [
        ("run", {}), ("rebuild", {}), edit("clinic"),
        edit("river", "rewrite"), writing(6, 260_000, 2),
        edit("river", "rewrite", 2), ("hour", {}),
        edit("river", "rewrite", also="river"), REST,
        edit("cello", "reword"), ("write", {"units": 90_000}), ("hour", {}),
        ("run", {}), edit("cello", "trim"), edit("clinic", "trim", 1),
        writing(1, 3_000, 6), edit("clinic", "rewrite", 7),
        ("go_back", {"to": 2}), ("rebuild", {}),
        edit("river", "rewrite", also="cello"), REST],
    # They delete a sentence with "Mjr. Parrot" inside, then change its end
    # in a form from before that. Its first half was missing.
    1650: FINISHED + [
        edit("clinic", "rewrite"), edit("river", "trim", 8, "river"),
        edit("river", "rewrite", 7), ("rebuild", {}),
        edit("river", "rewrite", 2), edit("cello", "rewrite", 7), REST,
        ("rebuild", {}), ("run", {"during": (2, *edit("river"))}),
        edit("river", "trim", 3), ("rebuild", {}),
        ("run", {"during": (2, *edit("river", "reword", 2))}), REST],
    # They give a sentence with "Mjr. Hunter" inside a new end. For two steps
    # of the next rebuild the old end was there again.
    1367: FINISHED + [
        edit("clinic", "rewrite", 6, "clinic"), ("go_back", {"to": 7}),
        edit("clinic", "reword"), edit("river", also="river"),
        ("rebuild", {}), ("run", {}), ("go_back", {"to": 1}),
        edit("cello", "reword", 7), writing(14, 20_000, 1), REST,
        edit("cello", "trim", 4), edit("cello", "trim", 1),
        edit("river", "reword", also="clinic"), writing(6, 20_000, 2), REST],
    # They write a sentence in three wordings in three forms and go back past
    # two of them. Between two merges the second is there for one step.
    2459: [
        writing(26, 100_000, 24), REST, edit("river", "rewrite"),
        ("go_back", {"to": 3}), edit("river", "rewrite"),
        edit("river", "rewrite"), writing(18, 60_000, 1),
        edit("river", "rewrite", 8), REST, ("go_back", {"to": 5}),
        edit("clinic", "again", 6), edit("clinic", "rewrite", 3, "cello"),
        ("hour", {}), ("collect", {}), REST],
}

# What stays, until a merge records which sentence gave way to which: these
# come back for good. The world knows the two cases (``_known_limit``).
COMES_BACK = {
    # They change a sentence in two forms, a merge chooses the later wording,
    # and they delete that one. One more edit from an old form waits.
    "the wording not chosen": FINISHED + [
        edit("river", "rewrite"), edit("river", "reword", 1),
        writing(14, 60_000, 2), REST, edit("cello", "rewrite", 9),
        edit("river", "drop", 1), ("rebuild", {}), REST],
    # They go back past an edit and save the page of a rebuild that had
    # merged it without the sentence.
    "one left out on the page they saved": FINISHED + [
        edit("clinic", "rewrite"), ("go_back", {"to": 1}),
        ("go_back", {"to": 1}), edit("cello"), edit("cello", "rewrite"),
        writing(6, 3_000, 2), ("go_back", {"to": 7}), ("go_back", {"to": 6}),
        edit("river", "rewrite"), edit("river", "reword", 3), REST,
        edit("river", "reword"), writing(40, 120_000, 2), REST,
        ("go_back", {"to": 8}), edit("river", "trim"),
        edit("clinic", "rewrite", 4), REST],
}


@pytest.mark.parametrize("seed", FOUND)
def test_what_the_steered_stories_found(world, seed):
    pw.tell(world, seed, "chain, batch" if seed == 2459 else "chain",
            FOUND[seed])
    assert not world.known


@pytest.mark.parametrize("name", COMES_BACK)
def test_the_known_limits(world, name):
    pw.tell(world, 1994, "chain", COMES_BACK[name])
    assert world.known, "It holds now: take it out of _known_limit."


@pytest.mark.parametrize("mark", ["{u1}", "{u2}"])
def test_a_wording_they_deleted_themselves_is_no_known_limit(world, mark):
    """They change a sentence in two forms and delete it in both."""
    pw.tell(world, 1, "chain", FINISHED + [
        edit("river", "rewrite"), edit("river", "rewrite", 1),
        edit("river", "trim", 1), REST, edit("river", "trim"), REST,
        ("rebuild", {}), REST])
    with world.process():
        from backend.extensions import db
        profile = world.profile()
        profile.set_content("\n".join(
            [profile.get_content(), world.said.wrote[mark][-1]]))
        db.session.commit()
    with pytest.raises(pw.Failure, match="came back"):
        world.check(at_rest=True)


def test_an_edit_that_gave_way_is_there_only_between_two_merges(
        world, monkeypatch):
    """The first story above. The rebuild merges the edits one after the
    other, so the first one's sentence is there until the next merge, and
    the page says that an edit waits. The world says so when the run ends
    without that merge."""
    from backend.tasks import exports
    texts, check = [], world.check

    def noted(*args, **kwargs):
        with world.process():
            texts.append((world.profile().get_content(), len(
                exports.waiting_user_versions(world.user()))))
        check(*args, **kwargs)
    pw.tell(world, 1505, "chain", FOUND[1505][:-1])
    with monkeypatch.context() as patched:
        patched.setattr(world, "check", noted)
        world.do(*REST)
    there = ["{u2}" in text for text, _waiting in texts]
    assert any(there) and not there[-1]
    assert all(waiting for (_text, waiting), is_there in zip(texts, there)
               if is_there)

    due = exports.next_user_merge

    def never_the_last(user, base, more_to_read):
        version = due(user, base, more_to_read)
        return version if version is None or (
            "{u2}" not in base.get_content()) else None
    pw.tell(world, 1505, "chain", FOUND[1505][:-1])
    monkeypatch.setattr(exports, "next_user_merge", never_the_last)
    with pytest.raises(pw.Failure, match="came back"):
        world.do(*REST)


# How many random stories each way of building gets here; many more run
# with PROFILE_STORIES=<n> (and PROFILE_STORIES_FROM=<seed>).
# PROFILE_STEERED=<n>: stories of 30 steps that are steered to where edits
# meet. They find far more, story by story.
RANDOM = int(os.environ.get("PROFILE_STORIES") or 6)
STEERED = int(os.environ.get("PROFILE_STEERED") or 2)
FIRST = int(os.environ.get("PROFILE_STORIES_FROM") or 1)


@pytest.mark.parametrize("many, how", [
    (RANDOM, {"length": 14}),
    (STEERED, {"length": 30, "choose": pw.steered_step})],
    ids=["any", "steered"])
@pytest.mark.parametrize("way", WAYS)
def test_random_stories_lose_nothing(world, way, many, how):
    for seed in range(FIRST, FIRST + many):
        try:
            pw.a_story(world, seed, way, **how)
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


def test_a_window_sets_final_names_every_edit_it_stands_for(world):
    pw.tell(world, 1, "windows", FINISHED)
    first = _saved_id(world.do(*edit("river")))
    second = _saved_id(world.do(*edit("clinic", of=1)))
    assert _in_use(world) == (second, None, [first])
    world.do("rebuild")
    world.do(*REST)
    assert _in_use(world)[1:] == ([first, second], [])
    # The next build begins with a third edit, made on that final: the text
    # of the third holds the two. Its final reads no edit again and names it.
    third = _saved_id(world.do(*edit("garden")))
    world.do("write", {"units": 260_000})
    world.do(*REST)
    assert _in_use(world)[1:] == ([third], [])
    with world.process():
        assert world.profile().generation_type == "integration"
        assert world.profile().merged_profile_id is None


@pytest.mark.parametrize("edits", [2, 6])
@pytest.mark.parametrize("repaired", [False, True])
def test_the_edits_that_count_are_looked_up_once(
        world, monkeypatch, repaired, edits):
    """Not once more for every edit: with many the merge took minutes."""
    from backend.utils import profile_edits
    pw.tell(world, 1, "chain", FINISHED + [edit("river")] * edits)
    if repaired:
        assert world.do("repair") is None    # the rows are without lists now
    lookups, contained = [], profile_edits.Versions.contained

    def counted(self, *version_ids, **more):
        lookups.append(version_ids)
        return contained(self, *version_ids, **more)
    monkeypatch.setattr(profile_edits.Versions, "contained", counted)
    with world.process():
        in_use = world.profile().id
        saves = [save for _before, save in profile_edits.saves_that_count(
            world.user(), range(1, in_use + 1))]
    assert saves == list(range(in_use - edits + 1, in_use + 1))
    assert len(lookups) <= 4


def test_an_edit_is_not_merged_into_a_window(world):
    """A set stopped after its first window, and small builds are made one
    after the other now. Merged into the window, the edit was missing in the
    next update, which began with the window again, and so on every hour."""
    world.reset(1, "windows")
    for step in [
            ("import_writing", {
                "months_ago": 26, "months": 24, "units": 100_000}),
            ("run", {}), ("run", {}), ("collect", {"kill": 4}),
            ("import_writing", {
                "months_ago": 60, "months": 1, "units": 3_000}),
            ("switch", {"way": "both"}), edit("cello"), ("hour", {}),
            ("import_writing", {
                "months_ago": 6, "months": 1, "units": 120_000}), REST]:
        world.do(*step)


# The seed decides which words they write.
@pytest.mark.parametrize("way", ["chain", "windows"])
@pytest.mark.parametrize("seed, inside", [
    (9, "Dr. Pirate"), (21, "Mjr. Fossil"), (5, "4 hod. copper"),
    (34, "e.g. granite"), (1, "15. March pepper"),
    (8, "15. b\u0159ezna tailor")])
def test_a_sentence_with_a_point_inside_is_never_cut(
        world, way, seed, inside):
    """Their sentence has a point inside, and they change its end in a form
    that has not seen their last edit; so the next merge reads it by what
    changed there. Read as two sentences, only its second half would reach
    the merge. The random stories rarely get here."""
    pw.tell(world, seed, way, FINISHED + [
        edit("river", "rewrite"), writing_from(14), REST, edit("clinic"),
        edit("river", "reword", of=1), writing_from(60), REST])
    sentence, = world.said.wrote["{u3}"]
    assert inside in sentence
    assert sentence in world.text()


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("before, after", [
    # A line that begins with "#" and is no heading, and a heading's line.
    ("", "#1 thing to know: I am in recovery since May.\n"),
    ("### LIGHT MAP\n", "### LIGHT MAP (I am a father of two, not three)\n"),
    # A point inside a sentence.
    ("Sees Dr. Brown every week.\n", "Sees Dr. Black every week.\n"),
    ("Born on 15. March 1980 in Brno.\n", "Born on 16. March 1980 in Brno.\n"),
    ("Vst\u00e1v\u00e1 ve 4 hod. r\u00e1no.\n",
     "Vst\u00e1v\u00e1 v 5 hod. r\u00e1no.\n"),
])
def test_a_line_they_wrote_reaches_the_merge_as_they_wrote_it(
        world, way, before, after):
    """Two edits of one text in two forms, the second is on the page, then
    a rebuild: one of them is read by what changed there."""
    pw.tell(world, 1, way, FINISHED)
    with world.process():
        shown, text = world.profile().id, world.profile().get_content()

    def saved(content):
        world.later(1)
        return world._request("PUT", f"/profile/{shown}",
                              {"content": content})
    if before not in text:
        text = text.replace("### SHADOW MAP\n", "### SHADOW MAP\n" + before)
        shown = saved(text)
    saved(text.replace("### SURFACE MAP\n",
                       "### SURFACE MAP\nBakes for the whole street.\n"))
    saved(text.replace(before, after) if before else text.replace(
        "### SHADOW MAP\n", "### SHADOW MAP\n" + after))
    asked, answer = [], world.model.answer

    def recorded(messages):
        asked.extend(m["content"][0]["text"] for m in messages[:-1])
        return answer(messages)
    world.model.answer = recorded
    world.do(*writing_from(60))
    world.do(*REST)
    assert any(after.strip() in text for text in asked)
    changes = [text for text in asked if pw.ONLY_CHANGES in text]
    assert changes and all("Bakes" in text or after.strip() in text
                           for text in changes)


# Two forms show ``line``. In the first they leave ``first`` of it, in the
# second, which has not seen that, ``second``. ``there`` must be the end.
@pytest.mark.parametrize("way", ["chain", "windows"])
@pytest.mark.parametrize("line, first, second, there", [
    # Nobody can tell from the text whether this point ends a sentence. They
    # delete it, and change its end in the other form.
    ("Talks to Mjr. Novak on Mondays.", "", "Talks to Mjr. Novak on Fridays.",
     "Talks to Mjr. Novak on Fridays."),
    # The other way round. The sentence they wrote is not the one they
    # deleted, so it stays, as one without such a point does.
    ("Talks to Mjr. Novak on Mondays.", "Talks to Mjr. Novak on Fridays.", "",
     "Talks to Mjr. Novak on Fridays."),
    ("Talks to Jana Nova on Mondays.", "Talks to Jana Nova on Fridays.", "",
     "Talks to Jana Nova on Fridays."),
    # Here they are two. One deleted alone stays deleted.
    ("Sleeps about 5 hrs. Works at night too.", "Works at night too.",
     "Sleeps about 5 hrs. Works at dawn too.", "Works at dawn too."),
    ("Sleeps about 5 hrs. Works at night too.",
     "Sleeps about 5 hrs. Works at dawn too.", "Works at night too.",
     "Works at dawn too."),
    ("Sleeps about 5 hrs. Works at night too.", "Sleeps about 5 hrs.",
     "Sleeps about 6 hrs. Works at night too.", "Sleeps about 6 hrs."),
    # Here too, and the word before the point is no shortened one: the
    # sentence they deleted with its neighbour stays deleted.
    ("Is getting over Jana. Works at night too.",
     "Is getting over Jana. Works at dawn too.", "", "Works at dawn too."),
    ("Is getting over Jana. Works at night too.", "",
     "Is getting over Jana. Works at dawn too.", "Works at dawn too."),
    ("Watches too much TV. Works at night too.",
     "Watches too much TV. Works at dawn too.", "", "Works at dawn too."),
    ("Runs over 10 km. Works at night too.",
     "Runs over 10 km. Works at dawn too.", "", "Works at dawn too."),
    ("Lost the job at age 42. Works at night too.",
     "Lost the job at age 42. Works at dawn too.", "", "Works at dawn too."),
    ("i like green tea. i sing in a choir. i work at night too.",
     "i like green tea. i sing in a choir. i work at dawn too.", "",
     "i work at dawn too."),
])
def test_a_sentence_deleted_in_one_form_and_changed_in_the_other(
        world, way, line, first, second, there):
    pw.tell(world, 1, way, FINISHED)
    with world.process():
        shown, text = world.profile().id, world.profile().get_content()

    def saved(left):
        world.later(1)
        return world._request("PUT", f"/profile/{shown}", {
            "content": text.replace("### SHADOW MAP\n",
                                    f"### SHADOW MAP\n{left}\n")})
    shown = saved(line)
    saved(first)
    saved(second)
    world.do("rebuild")
    world.do(*REST)
    assert there in world.text()
    left = world.text().replace(there, "")
    assert not [word for word in (
        "Talks", "Nova", "Mondays", "Fridays", "hrs.", "Works", "too.",
        "Jana", "TV", "km", "Lost", "green", "choir") if word in left]


def test_what_the_person_changed_stands_after_all_older_writing(world):
    """Two edits of a form from before the newest writing. The one read
    whole stands where the writing it covers ends. The other is read by
    what they changed there, and that is from the day they saved it."""
    pw.tell(world, 1, "windows", FINISHED + [
        ("write", {"units": 260_000}), REST,
        edit("river", of=FIRST_FORM), edit("clinic", of=FIRST_FORM)])
    asked, answer = [], world.model.answer

    def recorded(messages):
        asked.append([m["content"][0]["text"] for m in messages])
        return answer(messages)
    world.model.answer = recorded
    world.do("rebuild")
    world.do(*REST)
    final, = [texts[:-1] for texts in asked
              if any(pw.ONLY_CHANGES in text for text in texts)]
    whole, = [i for i, text in enumerate(final) if pw.WRITTEN.search(text)]
    changes, = [i for i, text in enumerate(final) if pw.ONLY_CHANGES in text]
    assert 0 < whole < changes - 1 and changes == len(final) - 1


def test_an_edit_of_which_nothing_is_left_is_settled_without_a_request(
        world):
    """The person deletes the sentence of their first edit. A rebuild later
    merges the second edit alone and stands for both."""
    pw.tell(world, 1, "chain",
            FINISHED + [edit("river"), ("rebuild", {}), REST])
    second = _saved_id(world.do(*edit(change="drop")))
    calls = len(world.model.calls)
    world.do(*writing_from(60))
    assert _in_use(world) == (second, None, [])
    world.do(*REST)                          # fails if one is not recorded
    assert _in_use(world)[2] == []
    assert not any("{u1}" in marks for _kind, marks in world.model.calls[calls:])
