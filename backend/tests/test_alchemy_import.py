"""`flask alchemy-import-source` (A.230): a book's folder is checked whole,
imported in one transaction, and replaced without losing what people made
of it. On an invented book (tests/alchemy_garden)."""
import copy
import json

import pytest

import backend.tests.test_alchemy_rules as _base
from backend.alchemy_cli import alchemy_import_source_command as command
from backend.extensions import db as _db
from backend.models import AlchemyPassage, AlchemySource, AlchemyStep, User
from backend.tests.alchemy_garden import PASSAGES, SOURCE, write_package
from backend.utils import alchemy as al

app = _base.app


@pytest.fixture
def folder(tmp_path):
    return write_package(tmp_path / "garden")


def _run(app, folder, *args):
    out = app.test_cli_runner().invoke(command, [str(folder), *args])
    _db.session.expire_all()
    return out


def test_a_dry_run_changes_nothing(app, folder):
    out = _run(app, folder)
    assert out.exit_code == 0, out.output
    assert "Would add garden: 8 passages" in out.output
    assert "By demand: 1: 5, 2: 1, 3: 1, 4: 1." in out.output
    assert "Locked: storm: 1, ladder: 0." in out.output
    assert "Nothing was changed" in out.output
    assert AlchemySource.query.count() == AlchemyPassage.query.count() == 0
    # Keys and counts only, never the text; one line to show is not in its
    # passage.
    assert "Water" not in out.output and "s002.1" in out.output


def test_apply_imports_the_book(app, folder):
    assert _run(app, folder, "--apply").exit_code == 0
    source = AlchemySource.query.one()
    assert (source.slug, source.status, source.kind, source.owner_id) == (
        "garden", "ready", "book", None)
    assert source.licence_state == "agreed" and source.map_version == 1
    assert "nobody digs" in source.notes and "bad back" in source.warnings
    assert list(source.locks) == ["storm", "ladder"]
    assert source.locks["storm"]["title"] == "Staying out in bad weather"
    assert {p.key: p.lock for p in AlchemyPassage.query
            if p.lock} == {"s005.1": "storm"}
    first = AlchemyPassage.query.order_by(AlchemyPassage.position).first()
    assert first.key == "s001.1" and first.section == "1"
    assert first.card["minutes"] == [2, 5] and first.card["try"]
    assert [(s["speaker"], s["aloud"]) for s in first.shows] == [
        ("the keeper", True), ("a reader", False)]


@pytest.mark.parametrize("source, change, says", [
    ({}, {"demand": 5}, "line 1: demand"),
    ({}, {"lock": "gate"}, "line 1: lock is not in locks.json"),
    ({}, {"key": "s002.1"}, "s002.1 is there twice"),
    ({}, {"text": " "}, "line 1: text is missing"),
    ({}, {"mood": "calm"}, "line 1: unknown field mood"),
    ({}, {"map_gist": "x" * 301}, "line 1: map_gist is longer than 300"),
    ({}, {"map_now": "x" * 151}, "line 1: map_now is longer than 150"),
    ({}, {"map_now": 3}, "line 1: map_now must be text or null"),
    ({}, {"minutes": [5, 2]}, "line 1: minutes"),
    ({}, {"shows": [{"speaker": "x"}]}, "line 1: shows"),
    ({}, {"shows": [{"words": "x", "aloud": "yes"}]}, "line 1: shows"),
    ({"slug": "own-3"}, {}, "slug"),
    ({"licence_state": "yes"}, {}, "licence_state"),
    ({"url": "javascript:alert(1)"}, {}, "url must be a web address"),
])
def test_a_folder_with_a_problem_is_refused_whole(app, tmp_path, source,
                                                  change, says):
    passages = copy.deepcopy(PASSAGES)
    passages[0].update(change)
    folder = write_package(tmp_path / "bad", source, passages)
    out = _run(app, folder, "--apply")
    assert out.exit_code == 1 and says in out.output
    assert "Water" not in out.output
    assert AlchemySource.query.count() == 0


def test_a_new_edition_keeps_what_people_made_of_it(app, folder, tmp_path):
    _run(app, folder, "--apply")
    source = AlchemySource.query.one()
    ben = User.query.filter_by(username="ben").one()
    path = al.start_path(ben, source)
    rows = {p.key: p for p in AlchemyPassage.query}
    stays = al.record_try(path, rows["s001.1"], None, 1, "Water.", None, None)
    goes = al.record_opened(path, rows["s001.2"], None, 1)
    words = al.record_opened(path, rows["s002.1"], None, 1)
    words.set_my_words("Leave it.", path.data_key())
    words.state = "mine"
    _db.session.commit()
    ids = (stays.id, goes.id, words.id, rows["s001.1"].id)

    passages = [copy.deepcopy(PASSAGES[0]), copy.deepcopy(PASSAGES[3])]
    passages[0]["gist"] = "Water in the evening."
    second = write_package(tmp_path / "second", None, passages)
    dry = _run(app, second)
    assert "Would replace garden" in dry.output
    assert "changed 1, gone 6" in dry.output
    assert AlchemyPassage.query.count() == 8

    assert _run(app, second, "--apply").exit_code == 0
    assert {p.key: p.id for p in AlchemyPassage.query}["s001.1"] == ids[3]
    assert _db.session.get(AlchemyStep, ids[0]).state == "trying"
    assert _db.session.get(AlchemyStep, ids[1]) is None
    kept = _db.session.get(AlchemyStep, ids[2])
    assert kept.passage_id is None and kept.my_words == "Leave it."
    # Its place in the pairs stays, without the book's words.
    pair = al.pairs_payload(al.path_of(ben.id, path.id))
    assert {p["my_words"]: p["section_title"] for p in pair} == {
        "": "On water", "Leave it.": None}
    # The version goes up though the folder names the old one, and stays
    # when nothing changed.
    assert AlchemySource.query.one().map_version == 2
    _run(app, second, "--apply")
    assert AlchemySource.query.one().map_version == 2


def test_a_short_form_for_the_map(app, folder, tmp_path):
    """It belongs to the card, and one that is new, changed or gone is a
    new map. Empty or missing, nothing is stored of it."""
    def version(name, **fields):
        passages = [{**PASSAGES[0], **fields}, *PASSAGES[1:]]
        again = write_package(tmp_path / name, passages=passages)
        assert _run(app, again, "--apply").exit_code == 0
        return AlchemySource.query.one().map_version

    def card():
        return AlchemyPassage.query.filter_by(key="s001.1").one().card
    _run(app, folder, "--apply")
    assert version("empty", map_gist="", map_now=None) == 1
    assert "map_gist" not in card() and "map_now" not in card()
    most = {"map_gist": "x" * 300, "map_now": "y" * 150}
    assert version("short", **most) == 2
    assert {k: card()[k] for k in most} == most
    assert card()["gist"] == PASSAGES[0]["gist"]
    assert version("short", **most) == 2
    assert version("now", **{**most, "map_now": "a dry bed"}) == 3
    assert version("none") == 4


def test_files_that_are_missing_or_broken_are_named(app, tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    assert "source.json: not there" in _run(app, folder).output
    (folder / "source.json").write_text(json.dumps(SOURCE))
    assert "passages.jsonl: not there" in _run(app, folder).output
    (folder / "passages.jsonl").write_text("{broken\n")
    assert "line 1: not JSON" in _run(app, folder).output


_LOCK = {"title": "A", "why": "B", "opens_when": "C"}


@pytest.mark.parametrize("locks, says", [
    ({f"lock-{i}": _LOCK for i in range(7)}, "6 locks at most"),
    ({"Storm": _LOCK}, "a name must be lowercase"),
    ({"storm": {**_LOCK, "why": " "}}, "locks.json, storm: needs title"),
    ({"storm": {**_LOCK, "after_days": "30"}}, "and nothing else"),
    (["storm"], "not a JSON object"),
])
def test_locks_with_a_problem_refuse_the_folder(app, tmp_path, locks, says):
    folder = write_package(tmp_path / "bad", locks=locks)
    out = _run(app, folder, "--apply")
    assert out.exit_code == 1 and says in out.output
    assert AlchemySource.query.count() == 0


def test_a_changed_lock_is_a_new_map_version(app, folder, tmp_path):
    _run(app, folder, "--apply")
    assert AlchemySource.query.one().map_version == 1
    from backend.tests.alchemy_garden import LOCKS
    again = write_package(tmp_path / "again", locks={
        **LOCKS, "ladder": {**LOCKS["ladder"], "why": "People do fall."}})
    _run(app, again, "--apply")
    assert AlchemySource.query.one().map_version == 2
    # Taken off a passage: open to everybody, and a new version.
    passages = [{**p, "lock": None} for p in PASSAGES]
    none = write_package(tmp_path / "none", passages=passages, locks=None)
    _run(app, none, "--apply")
    assert AlchemySource.query.one().map_version == 3
    assert not AlchemySource.query.one().locks
