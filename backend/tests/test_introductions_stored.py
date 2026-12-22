"""Where a user's introductions are stored (INTRODUCTIONS_V1): encrypted,
in their data download, hidden at once and purged by "Delete all my
content", and gone with the account. The people are made up.
"""
from datetime import datetime

import pytest

import backend.tests.test_user_purge as _base
from backend.models import (
    Introduction, IntroductionLines, IntroductionSearch, PublicPerson,
)
from backend.tests.test_stored_text_states import (  # noqa: F401 - fixture
    kms,
)
from backend.tests.test_user_purge import _db, up
from backend.utils import introduction_jobs as jobs
from backend.utils import introductions as pipeline
from backend.utils.hidden_rows import including_hidden_rows

# The app with foreign keys on, the stubs, alice's and bob's world.
app = _base.app
stubs = _base.stubs
world = _base.world

MARK = "WRITING-SENTINEL"
TABLES = (Introduction, IntroductionSearch, IntroductionLines)


def _stored(user, n=1):
    """One of everything of *user*'s, every text holding MARK."""
    person = PublicPerson.query.filter_by(account_id=str(n)).first()
    if person is None:
        person = PublicPerson(
            source="community_archive", account_id=str(n), handle="maker",
            facts=[{"kind": "making", "text": "f", "tweet_id": "1",
                    "date": "2026-05-01", "quote": "their post"}] * 4)
        _db.session.add(person)
    lines = IntroductionLines(user_id=user.id, state="ready")
    lines.set_lines([
        {"side": "after", "text": f"{MARK} line", "from": "", "on": True},
        {"side": "has", "text": f"{MARK} other", "from": "", "on": False}])
    search = IntroductionSearch(user_id=user.id, state="reading")
    search.set_lines([{"side": "after", "text": f"{MARK} line", "from": "",
                       "on": True}])
    _db.session.add_all([lines, search])
    _db.session.flush()
    row = Introduction(
        user_id=user.id, search_id=search.id, public_person_id=person.id,
        position=1, state="set_aside", reason="know_them", answer="yes",
        answered_at=datetime.utcnow(), page_token=f"token-{user.id}",
        page_made_at=datetime.utcnow(), message_state="ready")
    row.person = person
    row.set_json("content", {
        **{k: f"{MARK} {k}" for k in pipeline.TEXT_FIELDS},
        "line": {"text": f"{MARK} line", "from": ""},
        "posts": [{"tweet_id": "1", "text": "their post",
                   "date": "2026-05-01"}]})
    row.set_text("note", f"{MARK} note")
    row.set_text("answer_note", f"{MARK} answer")
    row.set_json("message", {"message": f"{MARK} message",
                             "for_them": f"{MARK} for them"})
    row.set_json("page", {"sender": {"name": "alice", "handle": ""},
                          "title": MARK, "message": MARK, "for_them": MARK,
                          "posts": []})
    _db.session.add(row)
    _db.session.commit()
    return lines, search, row


def _raw(model):
    rows = _db.session.execute(_db.select(model.__table__)).mappings()
    return " | ".join(str(dict(r)) for r in rows)


def _count(user):
    with including_hidden_rows():
        return [m.query.filter_by(user_id=user.id).count() for m in TABLES]


def test_everything_of_the_user_is_encrypted(app, world, kms):  # noqa: F811
    lines, search, row = _stored(world.alice)
    for model in TABLES:
        assert MARK not in _raw(model), model.__tablename__
        assert "encrypted" in _raw(model).lower() or "ENC" in _raw(model)
    # One data key for all of an introduction: one call to the key service
    # opens it.
    assert kms.wraps == 3
    _db.session.expire_all()
    assert row.get_text("note") == f"{MARK} note"
    assert row.get_json("message")["message"] == f"{MARK} message"
    assert lines.get_lines()[1]["on"] is False
    row.set_text("note", f"{MARK} again")
    _db.session.commit()
    assert kms.wraps == 3 and MARK not in _raw(Introduction)


def test_no_text_is_left_in_an_ended_search(app, world):
    _, search, _ = _stored(world.alice)
    jobs.fail_search(search.id)
    assert search.state == "failed" and search.lines is None


def test_the_data_download(app, world):
    assert list(jobs.iter_export_part(world.alice)) == []
    _stored(world.bob)
    assert list(jobs.iter_export_part(world.alice)) == []
    _stored(world.alice)
    text = "".join(jobs.iter_export_part(world.alice))
    assert text.startswith("# Introductions\n\n## Your lines\n\n"
                           f"- (after) {MARK} line\n"
                           f"- (has, left out) {MARK} other\n")
    assert "**With:** @maker\n**State:** Not this one" in text
    for part in (f"You: {MARK} yours", "Their post of 2026-05-01: their "
                 "post", f"Your note: {MARK} note",
                 f"Your message:\n\n{MARK} message",
                 f"Your part for them:\n\n{MARK} for them",
                 f"Their answer: Yes\n\n{MARK} answer"):
        assert part in text, part


def test_after_leave_me_out_nothing_of_the_person_is_stored(app, world):
    from backend.utils import public_people as pool
    _, _, row = _stored(world.alice)
    _, _, other = _stored(world.bob)
    row.state, row.message_state = "written", "drafting"
    row_id, other_id = row.id, other.id
    pool.exclude(row.person, "asked_on_page", 5)
    _db.session.commit()
    assert _db.session.get(Introduction, other_id) is None  # set aside
    row = _db.session.get(Introduction, row_id)
    assert row.state == "left_out" and row.answer is None
    raw = _raw(Introduction) + _raw(PublicPerson)
    assert MARK not in raw and "their post" not in raw
    assert jobs.introduction_json(row)["state"] == "left_out"
    text = "".join(jobs.iter_export_part(world.alice))
    assert "This person asked to be left out." in text
    assert "maker" not in text and "their post" not in text
    # It is purged with the rest.
    up.purge_user_content(world.alice.id)
    assert _count(world.alice) == [0, 0, 0]


def test_the_download_ends_with_them(app, world):
    from backend.routes.export_data import iter_user_export
    _stored(world.alice)
    text = "".join(iter_user_export(world.alice))
    assert text.index("# Introductions") < text.index("*End of Export*")


def test_delete_all_my_content_and_restore(app, world, stubs):
    _, _, row = _stored(world.alice)
    _stored(world.bob)
    a = world.alice.id
    client = _base._client(app, world.alice)
    assert client.delete("/api/account/data", json={
        "confirm": "alice"}).status_code == 202
    # Gone for everybody at once, the page included; bob's stays.
    assert [m.query.filter_by(user_id=a).count() for m in TABLES] == [0] * 3
    assert jobs.page_by_token(f"token-{a}") is None
    assert jobs.page_by_token(f"token-{world.bob.id}") is not None
    assert jobs.lines_of(a) is None and _count(world.alice) == [1, 1, 1]
    assert client.post("/api/account/data/restore").status_code == 200
    assert jobs.page_by_token(f"token-{a}").id == row.id
    assert len(jobs.lines_of(a).get_lines()) == 2


def test_lines_written_while_the_old_ones_wait_for_deletion(app, world,
                                                            stubs):
    _stored(world.alice)
    client = _base._client(app, world.alice)
    client.delete("/api/account/data", json={"confirm": "alice"})
    new = [{"side": "has", "text": "New", "from": "", "on": True}]
    assert jobs.save_lines(world.alice, new).get_lines() == new
    assert jobs.lines_of(world.alice.id).get_lines() == new
    with including_hidden_rows():
        assert IntroductionLines.query.count() == 1


def test_a_job_that_read_before_the_deletion_saves_nothing(app, world,
                                                           stubs):
    _, search, row = _stored(world.alice)
    row.message_state, row.message_started_at = "drafting", datetime.utcnow()
    _db.session.commit()
    run, row_id, search_id = (row.message_started_at.isoformat(), row.id,
                              search.id)
    _base._client(app, world.alice).delete("/api/account/data", json={
        "confirm": "alice"})
    with pytest.raises(jobs.Gone):
        jobs._search_run(search_id)
    with pytest.raises(jobs.Gone):
        jobs._message_run(row_id, run)
    jobs.fail_search(search_id), jobs.fail_message(row_id, run)
    with including_hidden_rows():
        assert _db.session.get(IntroductionSearch, search_id,
                               populate_existing=True).state == "reading"


def test_the_purge_deletes_the_rows(app, world, stubs):
    _stored(world.alice), _stored(world.bob)
    counts = up.count_user_data(world.alice.id)
    for model in TABLES:
        assert counts[model.__tablename__] == 1
    up.purge_user_content(world.alice.id)
    assert _count(world.alice) == [0, 0, 0]
    assert _count(world.bob) == [1, 1, 1]
    # The pool is nobody's account.
    assert PublicPerson.query.count() == 1
