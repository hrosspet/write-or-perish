"""The Beta's launch day is one day everywhere it is written
(backend/scripts/set_launch_date.py, which changes all of the places)."""
import shutil
from datetime import date

import pytest

from backend.scripts import set_launch_date as launch

FILES = ([p[0] for p in launch.PLACES]
         + [g[0] for g in launch.GENERATED]
         + [g[1] for g in launch.GENERATED])


@pytest.fixture
def tree(tmp_path):
    """A copy of the files the script reads and writes."""
    for path in FILES:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(launch.ROOT / path, tmp_path / path)
    return tmp_path


def _text(root, path):
    return (root / path).read_text(encoding="utf-8")


def _days(root):
    return {day for _path, _what, day in launch.read_dates(root)}


def test_every_place_says_the_same_day():
    dates = launch.read_dates()
    assert len({day for _p, _w, day in dates}) == 1, (
        "The launch day differs between places. Set it everywhere with "
        "`python3 backend/scripts/set_launch_date.py YYYY-MM-DD`:\n"
        + "\n".join(f"  {day}  {path}: {what}" for path, what, day in dates))


def test_the_script_changes_every_place(tree, capsys):
    assert launch.main(["2027-01-02"], tree) == 0
    said = capsys.readouterr().out
    assert "The launch day is now 2 January 2027." in said
    for path in [p[0] for p in launch.PLACES] + [g[1] for g in launch.GENERATED]:
        assert path in said
    assert _days(tree) == {date(2027, 1, 2)}
    assert "## 2027-01-02 — Loore enters its Beta" in _text(
        tree, "backend/user_changelog.md")
    assert "Last updated: 2 January 2027." in _text(
        tree, "frontend/src/legal/privacy.json")
    # The apps' copies are what their own scripts generate (CI compares).
    for script, path, _what in launch.GENERATED:
        generate = launch._generator(tree, script)
        doc = launch.json.loads(_text(tree, "frontend/src/legal/terms.json"))
        assert _text(tree, path) == generate(doc)
    assert launch.main(["2027-01-02"], tree) == 0
    assert "already says" in capsys.readouterr().out


def test_only_the_date_changes(tree):
    before = {path: _text(tree, path) for path in FILES}
    day = next(iter(_days(tree)))
    launch.set_date(date(2027, 1, 2), tree)
    launch.set_date(day, tree)
    assert {path: _text(tree, path) for path in FILES} == before


def test_a_place_left_behind_is_reported(tree, capsys):
    path = tree / "docs/RUNBOOKS.md"
    path.write_text(
        _text(tree, "docs/RUNBOOKS.md")
        + "\nflask alpha-free-month --start 2030-01-01\n", encoding="utf-8")
    assert launch.main([], tree) == 1
    assert "These places disagree." in capsys.readouterr().out


def test_a_place_that_is_gone_stops_before_anything_is_written(tree, capsys):
    (tree / "frontend/src/legal/privacy.json").write_text("{}", "utf-8")
    before = _text(tree, "backend/user_changelog.md")
    assert launch.main(["2027-01-02"], tree) == 1
    assert "was not found" in capsys.readouterr().out
    assert _text(tree, "backend/user_changelog.md") == before


def test_a_later_version_of_the_terms_keeps_its_own_date(tree):
    path = tree / "frontend/src/legal/terms.json"
    path.write_text(_text(tree, "frontend/src/legal/terms.json").replace(
        "Terms version 3.0.", "Terms version 3.1."), encoding="utf-8")
    before = _text(tree, "frontend/src/legal/terms.json")
    launch.set_date(date(2027, 1, 2), tree)
    assert _text(tree, "frontend/src/legal/terms.json") == before
    assert _days(tree) == {date(2027, 1, 2)}


def test_a_day_that_does_not_exist_changes_nothing(tree):
    assert launch.main(["2026-12-32"], tree) == 1
    assert launch.main(["28 December"], tree) == 2
