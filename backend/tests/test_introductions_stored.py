"""Where a user's introductions and the inferred intentions they deleted
are stored (INTRODUCTIONS_V1): encrypted, in their data download, hidden at
once and purged by "Delete all my content", and gone with the account. The
people are made up.
"""
from datetime import datetime

import pytest

import backend.tests.test_user_purge as _base
from backend.models import (
    DeletedIntention, Introduction, IntroductionCard, IntroductionSearch,
    PublicPerson, ShareDraft,
)
from backend.tests.test_stored_text_states import (  # noqa: F401 - fixture
    kms,
)
from backend.tests.test_user_purge import _db, up
from backend.utils import deleted_intentions, intention_entries
from backend.utils import introduction_jobs as jobs
from backend.utils import introduction_requests as requests
from backend.utils import introductions as pipeline
from backend.utils.hidden_rows import including_hidden_rows

# The app with foreign keys on, the stubs, alice's and bob's world.
app = _base.app
stubs = _base.stubs
world = _base.world

MARK = "WRITING-SENTINEL"
TABLES = (Introduction, IntroductionSearch, IntroductionCard,
          DeletedIntention)


def _stored(user, n=1):
    """One of everything of *user*'s, every text holding MARK."""
    person = PublicPerson.query.filter_by(account_id=str(n)).first()
    if person is None:
        person = PublicPerson(
            source="community_archive", account_id=str(n), handle="maker",
            facts=[{"kind": "making", "text": "f", "tweet_id": "1",
                    "date": "2026-05-01", "quote": "their post"}] * 4)
        _db.session.add(person)
    card = IntroductionCard(user_id=user.id)
    card.set_card({"name": f"{MARK} name", "about": f"{MARK} about",
                   "contact": f"{MARK} contact"})
    search = IntroductionSearch(user_id=user.id, state="reading")
    _db.session.add_all([card, search])
    _db.session.flush()
    row = Introduction(
        user_id=user.id, search_id=search.id, public_person_id=person.id,
        own_share_id=0,
        position=1, state="set_aside", reason="know_them", answer="yes",
        answered_at=datetime.utcnow(), page_token=f"token-{user.id}",
        page_made_at=datetime.utcnow(), message_state="ready")
    row.person = person
    row.set_json("content", {
        **{k: f"{MARK} {k}" for k in pipeline.TEXT_FIELDS},
        "guess": f"{MARK} guess",
        "posts": [{"tweet_id": "1", "text": "their post",
                   "date": "2026-05-01"}]})
    row.set_text("note", f"{MARK} note")
    row.set_text("answer_note", f"{MARK} answer")
    row.set_json("message", {"message": f"{MARK} message",
                             "for_them": f"{MARK} for them"})
    row.set_json("page", {"sender": {"name": MARK, "handle": ""},
                          "title": MARK, "message": MARK, "for_them": MARK,
                          "posts": []})
    _db.session.add(row)
    _, entry = intention_entries.delete(LIST, intention_entries.parse(
        LIST)[0].key)
    deleted = DeletedIntention(user_id=user.id)
    deleted.set_entry(entry)
    _db.session.add(deleted)
    _db.session.commit()
    return card, search, row


LIST = (f"# Inferred\n## {MARK} name\n*inferred*\n{MARK} sentence.\n"
        f"- noticed from {MARK} note\n")


def _raw(model):
    rows = _db.session.execute(_db.select(model.__table__)).mappings()
    return " | ".join(str(dict(r)) for r in rows)


def _count(user):
    with including_hidden_rows():
        return [m.query.filter_by(user_id=user.id).count() for m in TABLES]


def test_everything_of_the_user_is_encrypted(app, world, kms):  # noqa: F811
    card, _, row = _stored(world.alice)
    for model in TABLES:
        assert MARK not in _raw(model), model.__tablename__
        if model is IntroductionSearch:   # counts and times only
            continue
        assert "encrypted" in _raw(model).lower() or "ENC" in _raw(model)
    # One data key for all of an introduction: one call to the key service
    # opens it. The deleted intention has its own.
    assert kms.wraps == 3
    _db.session.expire_all()
    assert row.get_text("note") == f"{MARK} note"
    assert row.get_json("message")["message"] == f"{MARK} message"
    assert card.get_card()["contact"] == f"{MARK} contact"
    row.set_text("note", f"{MARK} again")
    _db.session.commit()
    assert kms.wraps == 3 and MARK not in _raw(Introduction)


def test_the_data_download(app, world):
    assert list(jobs.iter_export_part(world.alice)) == []
    _stored(world.bob)
    assert list(jobs.iter_export_part(world.alice)) == []
    _stored(world.alice)
    text = "".join(jobs.iter_export_part(world.alice))
    assert text.startswith("# Introductions\n\n## What others read of you"
                           f"\n\n**Name:** {MARK} name\n**About you:** "
                           f"{MARK} about\n**Contact, once both said yes:** "
                           f"{MARK} contact\n")
    assert "With: @maker (@maker on X, not on Loore)" in text
    assert "**State:** Not for you" in text
    for part in (f"{MARK} why", f"What you would have: {MARK} you_get",
                 f"What @maker would have: {MARK} they_get",
                 f"a guess from public posts: {MARK} guess",
                 "Their post of 2026-05-01: their post", f"Your note: {MARK} note",
                 f"Your message:\n\n{MARK} message",
                 f"Your part for them:\n\n{MARK} for them",
                 f"Their answer: Yes\n\n{MARK} answer"):
        assert part in text, part


def test_the_deleted_intentions_in_the_data_download(app, world):
    assert list(deleted_intentions.iter_export_part(world.alice)) == []
    _stored(world.alice)
    text = "".join(deleted_intentions.iter_export_part(world.alice))
    assert text.startswith("# Intentions you deleted\n\n")
    assert f"## {MARK} name\n\n**Deleted:** 20" in text
    assert text.endswith(f"*inferred*\n{MARK} sentence.\n- noticed from "
                         f"{MARK} note\n\n---\n\n")


def test_what_a_published_piece_keeps_of_the_entry_is_encrypted(
        app, world, kms):  # noqa: F811
    share = ShareDraft(user_id=world.alice.id, share_type="intention")
    share.set_content("What others read")
    share.set_intention_entry({"name": MARK, "text": f"{MARK} text"})
    _db.session.add(share)
    _db.session.commit()
    assert MARK not in _raw(ShareDraft)
    assert share.get_intention_entry()["name"] == MARK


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
    assert _count(world.alice) == [0, 0, 0, 0]


def test_the_download_ends_with_them(app, world):
    from backend.routes.export_data import iter_user_export
    _stored(world.alice)
    text = "".join(iter_user_export(world.alice))
    assert (text.index("# Introductions")
            < text.index("# Intentions you deleted")
            < text.index("*End of Export*"))


def test_the_download_of_an_account_without_entries(app, world):
    """Nothing written in Loore yet, but a card, introductions and a
    deleted intention."""
    from backend.models import User
    from backend.routes.export_data import NO_THREADS_TEXT, iter_user_export
    nora = User(username="nora", approved=True, plan="alpha")
    _db.session.add(nora)
    _db.session.commit()
    assert "".join(iter_user_export(nora)) == NO_THREADS_TEXT
    _stored(nora)
    text = "".join(iter_user_export(nora))
    assert text.startswith(NO_THREADS_TEXT)
    assert f"**Name:** {MARK} name" in text
    assert (text.index("# Introductions")
            < text.index("# Intentions you deleted"))


def test_delete_all_my_content_and_restore(app, world, stubs):
    _, _, row = _stored(world.alice)
    _stored(world.bob)
    a = world.alice.id
    client = _base._client(app, world.alice)
    assert client.delete("/api/account/data", json={
        "confirm": "alice"}).status_code == 202
    # Gone for everybody at once, the page included; bob's stays.
    assert [m.query.filter_by(user_id=a).count() for m in TABLES] == [0] * 4
    assert jobs.page_by_token(f"token-{a}") is None
    assert jobs.page_by_token(f"token-{world.bob.id}") is not None
    assert not any(requests.card_of(a).values())
    assert _count(world.alice) == [1, 1, 1, 1]
    assert client.post("/api/account/data/restore").status_code == 200
    assert jobs.page_by_token(f"token-{a}").id == row.id
    assert requests.card_of(a)["name"] == f"{MARK} name"


def test_a_card_written_while_the_old_one_waits_for_deletion(app, world,
                                                             stubs):
    _stored(world.alice)
    client = _base._client(app, world.alice)
    client.delete("/api/account/data", json={"confirm": "alice"})
    new = {"name": "New", "about": "", "contact": ""}
    requests.save_card(world.alice, new)
    assert requests.card_of(world.alice.id) == new
    with including_hidden_rows():
        assert IntroductionCard.query.count() == 1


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
    assert _count(world.alice) == [0, 0, 0, 0]
    assert _count(world.bob) == [1, 1, 1, 1]
    # The pool is nobody's account.
    assert PublicPerson.query.count() == 1
