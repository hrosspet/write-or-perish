"""The pool of public people (INTRODUCTIONS_V1; utils/public_people.py):
what is read of a person and accepted as a fact, the import with the
people who are left out, posts that are no longer public, and the CLI.
The people and their posts are made up.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

from backend.models import Introduction, IntroductionSearch, PublicPerson
from backend.tests.test_introductions import (  # noqa: F401 - fixtures
    _fact, _pool, _row, app, export,
)
from backend.tests.test_payments_gate import (  # noqa: F401 - fixture
    _db, _user, real_app,
)
from backend.utils import public_people as pool


def _posts(n, start=0):
    return [(str(100 + i), f"2026-05-{i % 28 + 1:02d}",
             f"In the workshop today, number {i}: another long bench") for i
            in range(start, start + n)]


# ── Reading one person ──────────────────────────────────────────────────

def test_posts_are_cleaned():
    assert pool.clean_post("@a_b @c Come and see  https://t.co/x1 now"
                           ) == "Come and see now"


def test_picking_keeps_the_posts_about_a_known_topic():
    room = pool.MAX_POST_CHARS
    busy = [(str(1000 + i), "2026-06-01", f"lunch {i} " + "x" * 900)
            for i in range(2 * room // 900)]
    old = ("7", "2021-01-01", "The harmonium has a cracked reed board again")
    without = pool.pick_posts(busy + [old])
    assert "7" not in {p[0] for p in without}
    picked = pool.pick_posts(busy + [old],
                             ["Repairs a harmonium with a cracked reed"])
    assert "7" in {p[0] for p in picked}
    assert picked[0][0] == "7"  # oldest first
    assert sum(len(p[2]) for p in picked) <= room


def _answers(*answers):
    """A stand-in for the build's model; records what it was asked."""
    asked = []

    def complete(messages, schema, max_tokens):
        asked.append(messages)
        answer = answers[len(asked) - 1]
        return answer if isinstance(answer, str) else json.dumps(answer)
    complete.asked = asked
    return complete


def _said(*posts, skip="", **kw):
    return {"skip": skip or None, "facts": [
        {"kind": "making", "text": f"Builds bench {n}", "n": n, **kw}
        for n in posts]}


def test_a_fact_rests_on_a_post_that_was_read():
    posts = pool.pick_posts(_posts(20))
    skip, facts = pool.parse_facts(json.dumps(_said(1, 2, 2, 99, 0)), posts)
    assert skip is None and len(facts) == 2
    # The post the archive holds is quoted, not what the model wrote.
    by_id = {p[0]: p for p in posts}
    for f in facts:
        assert f["quote"] == by_id[f["tweet_id"]][2]
        assert f["date"] == by_id[f["tweet_id"]][1]


def test_private_facts_are_dropped_by_a_second_request():
    said = {n: "fine" for n in range(1, 8)} | {2: "health", 5: "child"}
    complete = _answers(_said(*range(1, 8)), {"checked": [
        {"n": n, "words": "bench", "why": why} for n, why in said.items()]})
    person = pool.read_person(_posts(20), complete)
    assert len(complete.asked) == 2
    assert len(person["facts"]) == 5
    listing = complete.asked[1][-1]["content"]
    # The second request sees the posts, not only the facts.
    assert person["facts"][0]["quote"] in listing


def test_a_fact_without_a_verdict_of_its_own_is_dropped():
    facts = [{"text": f"Builds bench {n}", "quote": "bench"}
             for n in range(1, 5)]
    # 3 is missing from the answer, 4 has two verdicts.
    kept = pool.drop_private(facts, _answers({"checked": [
        {"n": n, "words": "bench", "why": why} for n, why in
        ((1, "fine"), (2, "trouble"), (4, "fine"), (4, "name"))]}))
    assert kept == facts[:1]
    assert pool.drop_private([], _answers()) == []


def test_a_person_the_model_skips_has_no_facts():
    complete = _answers(_said(skip="under_18"))
    assert pool.read_person(_posts(20), complete) == {"skip": "under_18"}
    assert pool.read_person(_posts(5), _answers()) == {
        "skip": "too_few_posts"}


# ── The import ──────────────────────────────────────────────────────────

def _person(account_id):
    return PublicPerson.query.filter_by(account_id=str(account_id)).first()


def _counts(**kw):
    return {"new": 0, "updated": 0, "cleared": 0, "skipped": 0,
            "left_out": 0, "excluded": 0, **kw}


def test_import_and_import_again(app):  # noqa: F811
    assert pool.import_rows([_row(1), _row(2)]) == _counts(new=2)
    assert pool.import_rows([_row(1, facts=6, handle="renamed")]) == _counts(
        updated=1)
    one = _person(1)
    assert one.handle == "renamed" and len(one.facts) == 6
    assert one.built_by == "m" and one.built_at
    # What X writes as an entity is shown as the character.
    pool.import_rows([_row(4, display_name="A &amp; B") | {
        "facts": [_fact(4, n, quote="tea &amp; bread &lt;3")
                  for n in range(1, 5)]}])
    assert _person(4).display_name == "A & B"
    assert _person(4).facts[0]["quote"] == "tea & bread <3"
    many = [_fact(3, n, date="2026-05-01") for n in range(1, 30)]
    pool.import_rows([_row(3) | {"facts": many}])
    assert len(_person(3).facts) == pool.MAX_FACTS


@pytest.mark.parametrize("bad", [
    {}, "text", {"account_id": "x9"}, {"account_id": "5"},
    _row(5, facts=3), _row(5) | {"handle": ""},
    _row(5) | {"facts": [{"kind": "making"}] * 5},
    _row(5) | {"skip": "too_few_posts"},
    {"account_id": "5", "handle": "h", "skip": "not_a_person"}])
def test_rows_that_bring_nobody_in(app, bad):  # noqa: F811
    assert pool.import_rows([bad]) == _counts(skipped=1)
    assert PublicPerson.query.count() == 0


@pytest.mark.parametrize("why", ["under_18", "asks_to_be_left_alone"])
def test_a_newer_build_that_leaves_a_person_out(app, why):  # noqa: F811
    """Also somebody the pool has never held, and also their
    introductions."""
    pool.import_rows([_row(1), _row(2)])
    ann = _user("ann", plan="alpha")
    search = IntroductionSearch(user_id=ann.id, state="done")
    _db.session.add(search)
    _db.session.flush()
    shown = Introduction(user_id=ann.id, search_id=search.id,
                         public_person_id=_person(1).id, position=1,
                         own_share_id=0, state="new")
    shown.set_json("content", {"title": "t", "posts": []})
    _db.session.add(shown)
    _db.session.commit()
    rows = [{"account_id": n, "handle": f"h{n}", "skip": why}
            for n in ("1", "8")]
    assert pool.import_rows(rows) == _counts(left_out=2)
    for n in (1, 8):
        assert _person(n).excluded_at and _person(n).facts is None
        assert _person(n).excluded_why == why
    assert Introduction.query.count() == 0
    # No later file brings them back.
    assert pool.import_rows([_row(1), _row(8), _row(2)]) == _counts(
        excluded=2, updated=1)
    assert _person(1).facts is None and _person(8).facts is None
    assert [p.account_id for p in pool.pool_query()] == ["2"]


@pytest.mark.parametrize("row", [
    {"account_id": "1", "handle": "h", "skip": "not_a_person"},
    {"account_id": "1", "handle": "h", "skip": "too_few_posts"},
    _row(1, facts=3)])
def test_a_newer_build_without_enough_facts(app, row):  # noqa: F811
    pool.import_rows([_row(1), _row(2)])
    assert pool.import_rows([row]) == _counts(cleared=1)
    assert _person(1).facts is None and _person(1).excluded_at is None
    assert [p.account_id for p in pool.pool_query()] == ["2"]
    assert pool.import_rows([row]) == _counts(skipped=1)
    # A later row with enough brings them back.
    assert pool.import_rows([_row(1)]) == _counts(updated=1)
    assert pool.pool_query().count() == 2


# ── Posts that are gone ─────────────────────────────────────────────────

def test_facts_whose_post_is_gone_leave_the_pool(app, export):  # noqa: F811
    pool.import_rows([_row(1, facts=5), _row(2), _row(3)])
    export.gone = {"1002", "2001"}
    assert pool.refresh_pool() == 2
    assert [f["tweet_id"] for f in _person(1).facts] == [
        "1001", "1003", "1004", "1005"]
    # Three facts are too few to meet anybody.
    assert _person(2).facts is None and len(_person(3).facts) == 4
    assert [p.account_id for p in pool.pool_query()] == ["1", "3"]


def test_without_an_export_nothing_is_looked_up(app):  # noqa: F811
    _pool(2)
    assert pool.refresh_pool() is None
    assert pool.pool_query().count() == 2
    assert pool.current_export_id() is None


def test_the_posts_are_looked_up_without_the_tasks(tmp_path):
    """In a process that has loaded no task (a web request, the CLI): the
    first task module it loaded could not be tasks/imports, which imports
    itself in a circle then. A process of its own, because here the tasks
    are loaded and Celery is a stand-in."""
    code = (
        "import sys\n"
        "from flask import Flask\n"
        "from backend.utils import public_people as pool\n"
        "app = Flask('x')\n"
        "app.config['COMMUNITY_ARCHIVE_SNAPSHOT_DIR'] = sys.argv[1]\n"
        "with app.app_context():\n"
        "    print(pool.current_export_id(), pool.posts_held(['1']))\n"
        "print([m for m in sys.modules if m.startswith('backend.tasks')])\n")
    done = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        cwd=pathlib.Path(__file__).parents[2], capture_output=True,
        text=True, timeout=120, env={
            **os.environ, "ENCRYPTION_DISABLED": "true",
            "DATABASE_URL": "sqlite:///:memory:", "SECRET_KEY": "test"})
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.splitlines()[-2:] == ["None (None, None)", "[]"]


def test_the_folder_of_the_export_has_one_rule():
    from backend.tasks import imports
    from backend.utils import community_archive as ca
    assert imports.snapshot_dir_for is ca.snapshot_dir_for
    assert ca.snapshot_dir_for({"COMMUNITY_ARCHIVE_SNAPSHOT_DIR": "/a"}
                               ) == pathlib.Path("/a")
    assert ca.snapshot_dir_for({}).name == "community-archive"


def _refresh(monkeypatch, export, new_id):  # noqa: F811
    """The archive's refresh, bringing in the export *new_id*."""
    from backend.tasks.imports import refresh_community_archive_impl
    from backend.utils import ca_feed

    def fetched(directory, log=None):
        export.id = new_id
        return new_id
    monkeypatch.setattr(ca_feed, "refresh_snapshot_for_read", fetched)
    monkeypatch.setattr(ca_feed, "refresh_v1_day_for_read",
                        lambda directory, log=None: "day")
    return refresh_community_archive_impl("anywhere")


def test_a_new_export_cleans_the_pool(
        app, export, monkeypatch):  # noqa: F811
    pool.import_rows([_row(1, facts=5), _row(2)])
    export.gone = {"1002", "2001"}
    done = {"export_id": "export-2", "api_v1_day": "day"}
    app.config["INTRODUCTIONS_V1"] = False
    assert _refresh(monkeypatch, export, "export-2") == done
    assert export.lookups == 0
    # The same export again: nothing is looked up.
    app.config["INTRODUCTIONS_V1"] = True
    assert _refresh(monkeypatch, export, "export-2") == done
    assert export.lookups == 0
    _refresh(monkeypatch, export, "export-3")
    assert export.lookups == 1
    assert len(_person(1).facts) == 4 and _person(2).facts is None


def test_a_failed_check_does_not_break_the_refresh(
        app, export, monkeypatch):  # noqa: F811
    from backend.utils import community_archive as ca
    _pool(1)

    def broken(directory, ids):
        raise OSError("unreadable")
    monkeypatch.setattr(ca, "fetch_tweets_by_id", broken)
    assert _refresh(monkeypatch, export, "export-2")[
        "export_id"] == "export-2"
    assert pool.pool_query().count() == 1


def test_left_out_while_the_posts_are_looked_up(
        app, export, monkeypatch):  # noqa: F811
    """Their facts do not come back with the check."""
    from backend.utils import community_archive as ca
    pool.import_rows([_row(1, facts=6), _row(2, facts=6)])

    def slow(directory, ids):
        pool.exclude(_person(1), "asked_on_page", 1)
        _db.session.commit()
        return {i: {} for i in ids if i not in ("1002", "2002")}
    monkeypatch.setattr(ca, "fetch_tweets_by_id", slow)
    assert pool.refresh_pool() == 2
    _db.session.expire_all()
    assert _person(1).facts is None and _person(1).excluded_at
    assert len(_person(2).facts) == 5


# ── The CLI ─────────────────────────────────────────────────────────────

def test_the_cli_prints_counts_only(app, export, tmp_path):  # noqa: F811
    file = tmp_path / "pool.jsonl"
    file.write_text("\n".join(json.dumps(r) for r in (
        _row(1, facts=5), _row(2), {"account_id": "3", "handle": "h",
                                    "skip": "under_18"})) + "\n\n")
    export.gone = {"1002"}
    run = app.test_cli_runner().invoke
    out = run(args=["introductions-pool", "import", str(file)])
    assert out.exit_code == 0, out.output
    assert "New: 2." in out.output
    assert "Left out for good by this build: 1." in out.output
    assert "their post is gone: 1." in out.output
    pool.exclude(_person(2), "asked_on_page", 5)
    _db.session.commit()
    status = run(args=["introductions-pool", "status"])
    assert "People a search can read: 1\nFacts: 4\n" in status.output
    assert "Left out: 2 (asked on a page: 1)" in status.output
    assert "Without enough facts: 0" in status.output
    for text in (out.output, status.output):
        assert "someone" not in text.lower() and "fact 1" not in text


def test_the_cli_refuses_a_broken_file(app, tmp_path):  # noqa: F811
    file = tmp_path / "pool.jsonl"
    file.write_text(json.dumps(_row(1)) + "\n{\"account_id\": \n")
    out = app.test_cli_runner().invoke(
        args=["introductions-pool", "import", str(file)])
    assert out.exit_code != 0 and "line 2" in out.output
    assert PublicPerson.query.count() == 0
