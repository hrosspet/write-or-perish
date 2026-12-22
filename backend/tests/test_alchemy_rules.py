"""Alchemical Mode (A.230): the rules no model decides. Who is let in, the
walk, the locks, steps, the map, and what the account's deletion and
download take with them (utils/alchemy)."""
import json
import os
import sys
import time
from datetime import datetime, timedelta
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    AlchemyPassage, AlchemyPath, AlchemySource, AlchemyStep, User,
    UserArtifact,
)
from backend.tests.alchemy_garden import add_garden, met  # noqa: E402
from backend.utils import alchemy as al  # noqa: E402
from backend.utils import alchemy_guide as guide  # noqa: E402
from backend.utils import alchemy_instructions as mine  # noqa: E402


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(SQLALCHEMY_DATABASE_URI="sqlite:///:memory:",
                      SECRET_KEY="x", TESTING=True, ALCHEMY_V1=True,
                      ALCHEMY_FOR_ALL=False, ALCHEMY_USER_IDS=set())
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        _db.session.add_all([
            User(username="ada", is_admin=True), User(username="ben"),
            User(username="cleo")])
        _db.session.commit()
        yield app
        _db.session.rollback()
        _db.drop_all()


def _user(name):
    return User.query.filter_by(username=name).first()


def _path(name="ben", source=None, about_me=""):
    path = al.start_path(_user(name), source or add_garden(), about_me)
    _db.session.commit()
    return path


# ── Who is let in ───────────────────────────────────────────────────────

def test_the_mode_is_for_admins_listed_accounts_or_everyone(app):
    ada, ben = _user("ada"), _user("ben")
    on = {"ALCHEMY_V1": True}
    assert not al.alchemy_allowed(ada, {"ALCHEMY_V1": False,
                                        "ALCHEMY_FOR_ALL": True})
    assert al.alchemy_allowed(ada, on)
    assert not al.alchemy_allowed(ben, on)
    assert al.alchemy_allowed(ben, {**on, "ALCHEMY_USER_IDS": {ben.id}})
    assert al.alchemy_allowed(ben, {**on, "ALCHEMY_FOR_ALL": True})
    assert not al.alchemy_allowed(None, on)
    # The user payload names it only to those let in.
    assert al.user_payload_fields(ada) == {"alchemy_available": True}
    assert al.user_payload_fields(ben) == {}


def test_a_trial_book_is_offered_to_admins_only(app):
    app.config["ALCHEMY_FOR_ALL"] = True
    trial = add_garden(slug="trial", licence_state="private_trial")
    agreed = add_garden(slug="agreed")
    add_garden(slug="half", status="failed")
    hers = add_garden(owner_id=_user("cleo").id, status="uploaded")
    assert [s.id for s in al.sources_for(_user("ada"))] == [
        trial.id, agreed.id]
    assert [s.id for s in al.sources_for(_user("ben"))] == [agreed.id]
    assert [s.id for s in al.sources_for(_user("cleo"))] == [
        agreed.id, hers.id]
    # Nobody else's material, an admin's eyes included.
    assert not al.source_offered(hers, _user("ada"))


def test_the_flags_reach_the_app_and_the_workers_off_by_default():
    from backend.tests.test_celery_queue_split import _service
    for service in ("backend", "celery"):
        block = _service("docker-compose.yml", service)
        for line in ("ALCHEMY_V1=${ALCHEMY_V1:-false}",
                     "ALCHEMY_FOR_ALL=${ALCHEMY_FOR_ALL:-false}",
                     "ALCHEMY_USER_IDS=${ALCHEMY_USER_IDS:-}"):
            assert line in block, (service, line)


# ── The walk ────────────────────────────────────────────────────────────

def test_one_walk_per_book_ended_and_taken_up_again(app):
    path = _path()
    with pytest.raises(al.AlchemyRefused) as e:
        al.start_path(_user("ben"), path.source)
    assert e.value.status == 409 and " " in e.value.message
    al.set_state(path, "ended")
    second = al.start_path(_user("ben"), path.source)
    with pytest.raises(al.AlchemyRefused):
        al.set_state(path, "active")   # one at a time for one book
    al.set_state(second, "ended")
    al.set_state(path, "active")
    assert path.state == "active"
    with pytest.raises(al.AlchemyRefused):
        al.set_state(path, "resting")
    # Another book beside it is another walk.
    other = al.start_path(_user("ben"), add_garden(slug="other"))
    assert other.state == path.state == "active"


def test_what_loore_keeps_in_mind(app):
    path = _path()
    al.leave_note(path, 7, "They water at dusk.")
    assert (path.note, path.note_meeting_id) == ("They water at dusk.", 7)
    al.leave_note(path, 8, "Ask about the hedge.")
    assert path.note == "Ask about the hedge."
    # The person's change of it is no meeting's note any more.
    al.set_texts(path, note="Ask about the bench.")
    assert (path.note, path.note_meeting_id) == ("Ask about the bench.", None)
    al.set_texts(path, about_me="A bad back.")
    _db.session.commit()
    _db.session.expire_all()
    assert (path.about_me, path.note) == ("A bad back.",
                                          "Ask about the bench.")
    al.set_texts(path, about_me="", note="")
    assert path.about_me_stored is None and path.note_stored is None


# ── Locks ───────────────────────────────────────────────────────────────

def test_a_lock_opens_and_closes_for_one_person(app):
    path = _path()
    storm = _passage(path, "s005.1")
    assert al.is_locked(storm, path)
    assert not al.is_locked(_passage(path, "s004.1"), path)
    page = al.locks_payload(path)
    assert page[0] == {
        "name": "storm", "title": "Staying out in bad weather",
        "why": "It asks for a night without sleep.",
        "opens_when": "You are well, and somebody knows where you are.",
        "open": False, "since": None, "because": None}
    assert [x["name"] for x in page] == ["storm", "ladder"]
    assert al.set_lock(path, "storm", True, "They told their sister.", 7)
    assert not al.is_locked(storm, path)
    first = al.locks_payload(path)[0]
    assert first["open"] and first["since"].endswith("Z")
    assert first["because"] == "They told their sister."
    # Opened already: the day and the reason stay.
    assert not al.set_lock(path, "storm", True, "Again.", 8)
    assert al.locks_payload(path)[0] == first
    assert al.set_lock(path, "storm", False, "They are ill.", 8)
    assert al.is_locked(storm, path)
    assert al.locks_payload(path)[0]["because"] == "They are ill."
    # Nobody else's, and no other lock.
    assert al.path_payload(_path("cleo", path.source))["locks"][0][
        "since"] is None
    assert not al.locks_payload(path)[1]["open"]


def test_own_material_has_no_locks(app):
    path = _path(source=add_garden(owner_id=_user("ben").id))
    assert al.path_payload(path)["locks"] == []


def test_the_page_keeps_the_words_of_a_locked_passage_back(app):
    path = _path()
    al.set_lock(path, "storm", True, "They are well.", 1)
    met(path, _passage(path, "s005.1"))
    pair = al.pairs_payload(path)[0]
    assert pair["book_words"] and pair["locked"] is False
    al.set_lock(path, "storm", False, "They are ill.", 2)
    pair = al.pairs_payload(path)[0]
    assert pair["book_words"] == "" and pair["link"]
    # The page can say why the words are gone.
    assert pair["locked"] is True


# ── Steps ───────────────────────────────────────────────────────────────

def _passage(path, key):
    return AlchemyPassage.query.filter_by(
        source_id=path.source_id, key=key).one()


def test_several_things_to_try(app):
    path = _path()
    water, corner = _passage(path, "s001.1"), _passage(path, "s002.1")
    first = al.record_try(path, water, None, 10, "Water one bed.", [2, 5],
                          "your back hurts")
    assert al.trying_payload(al.open_tries(path)[0]) == {
        "step_id": first.id, "text": "Water one bed.", "minutes": [2, 5],
        "stop_when": "your back hurts", "since": al.trying_payload(
            first)["since"], "section_title": "On water",
        "link": "https://example.org/garden#s1"}
    # A second one stays beside it, the newest first.
    second = al.record_try(path, corner, None, 10, "Leave a corner.", None,
                           None)
    assert [s.id for s in al.open_tries(path)] == [second.id, first.id]
    # A later one from the same passage takes the earlier one's place,
    # which stays on record.
    third = al.record_try(path, water, None, 11, "Water again.", None, None)
    assert [s.id for s in al.open_tries(path)] == [third.id, second.id]
    assert first.state == "met"
    assert first.attempt["text"] == "Water one bed."
    # Opening a passage twice in a meeting is one step.
    assert al.record_opened(path, water, None, 11).id == third.id


def test_when_a_try_counts_as_talked_about(app):
    path = _path()
    step = al.record_try(path, _passage(path, "s001.1"), None, 10, "Water.",
                         None, None)
    start = step.try_from
    assert not al.note_message(path, 10, start + timedelta(minutes=2))
    assert not al.note_message(path, 11, start - timedelta(minutes=2))
    assert al.note_message(path, 10, start + timedelta(hours=5))
    step.talked_at = None
    assert al.note_message(path, 11, start + timedelta(minutes=2))
    assert step.talked_at == start + timedelta(minutes=2)
    assert not al.note_message(path, 12, start + timedelta(days=2))


def test_the_pairs_are_one_per_passage_newest_first(app):
    path = _path()
    water, corner = _passage(path, "s001.1"), _passage(path, "s002.1")
    old = al.record_opened(path, water, None, 1)
    old.shown_at = datetime.utcnow() - timedelta(days=9)
    old.set_my_words("Slow is enough.", path.data_key())
    old.state = "mine"
    met(path, corner, 2)
    met(path, water, 3)
    _db.session.flush()
    pairs = al.pairs_payload(path)
    assert [(p["book_words"][:5], p["my_words"], p["state"])
            for p in pairs] == [("Water", "Slow is enough.", "mine"),
                                ("Leave", "", "met")]
    assert set(pairs[0]) == {
        "step_id", "book_words", "section_title", "link", "my_words", "at",
        "state", "found_before", "locked"}


def test_a_title_is_no_quote_of_itself(app):
    path = _path()
    hedge, key = _passage(path, "x002"), path.source.data_key()

    def pair(*lines):
        hedge.fill(key, shows=[{"words": w, "speaker": "the keeper"}
                               for w in lines])
        _db.session.flush()
        return al.pairs_payload(path)[0]
    met(path, hedge)
    for only in ((), ("Greet the hedge",), ("“greet the hedge.”",)):
        one = pair(*only)
        assert (one["book_words"], one["section_title"]) == (
            "", "greet the hedge")
    # A real line beside the title is the one to show.
    assert pair("Greet the hedge", "Say good morning.")[
        "book_words"] == "Say good morning."
    assert pair("Greet the hedge every day.")[
        "book_words"] == "Greet the hedge every day."


@pytest.mark.parametrize("key, text, speaks", [
    ("s001.1", "See [here](https://example.org/garden#s1).", True),
    ("s001.1", "See https://example.org/garden#s1.", True),
    ("s001.1", "See [here](https://example.org/garden#s10).", False),
    ("s001.1", "See [the book](https://example.org/garden).", False),
    ("s001.1", "In ON\nWATER, the keeper is short.", True),
    ("s001.1", "Come on, water them.", True),   # the price of plain words
    ("s001.1", "Go on watering.", False),
    ("s001.1", "> Water slowly, and only\n> where *something* grows.", True),
    ("s001.1", "Water slowly, he says.", False),
    ("x001", "It is called “Sit on the bench”.", True),
    ("x001", "There is a small thing you could try.", False),
    ("s003.1", "See [this](https://example.org/x#on-pruning).", False),
])
def test_when_a_reply_speaks_of_a_passage(app, key, text, speaks):
    assert al.speaks_of(text, _passage(_path(), key)) is speaks


def test_what_the_guide_only_opened_is_on_no_list_of_theirs(app):
    ben, path = _user("ben"), _path()
    bench, water = _passage(path, "x001"), _passage(path, "s001.1")
    step = al.record_opened(path, bench, 7, 1)
    al.record_told(path, 8, 1, "There is a small thing you could try.")
    assert step.state == "opened" and al.pairs_payload(path) == []
    assert "bench" not in "".join(al.iter_export(ben))
    # A later reply names it: it comes to the front from then on.
    met(path, water)
    step.shown_at = datetime.utcnow() - timedelta(days=1)
    al.record_told(path, 9, 1, "Sit on the bench, he says.")
    assert [p["section_title"] for p in al.pairs_payload(path)] == [
        "sit on the bench", "On water"]
    assert "sit on the bench (met)" in "".join(al.iter_export(ben))


def test_a_passage_opened_in_an_earlier_session_and_named_now(app):
    path = _path()
    bench = _passage(path, "x001")
    al.record_opened(path, bench, 7, 1)
    al.record_told(path, 9, 2, "Sit on the bench.")
    # The step of the session that named it; the earlier one is as it was.
    assert [(s.meeting_id, s.node_id, s.state) for s in
            AlchemyStep.query.order_by(AlchemyStep.id)] == [
        (1, 7, "opened"), (2, 9, "met")]
    # Set aside, it does not come back because a reply mentions it.
    row, left = al.set_aside(path, bench)
    assert left and row.meeting_id == 2
    al.record_told(path, 10, 3, "The bench, then: not sit on the bench.")
    assert AlchemyStep.query.count() == 2
    assert [p["state"] for p in al.pairs_payload(path)] == ["set_aside"]


def test_a_tool_gives_a_passage_its_place(app):
    path = _path()
    for key, use in {
            "s001.1": lambda p: al.record_try(path, p, None, 1, "Water.",
                                              None, None),
            "x001": lambda p: al.record_found(path, p, None, 1, "I sit."),
            "s002.1": lambda p: al.record_words(path, p, None, 1,
                                                "I leave it.", None),
            "x002": lambda p: al.set_aside(path, p)}.items():
        al.record_opened(path, _passage(path, key), None, 1)
        use(_passage(path, key))
    al.record_opened(path, _passage(path, "s003.1"), None, 1)
    assert {p["section_title"]: p["state"]
            for p in al.pairs_payload(path)} == {
        "On water": "trying", "sit on the bench": "mine",
        "The corner you leave alone": "mine", "greet the hedge": "set_aside"}


def test_what_the_person_had_found_before(app):
    path = _path()
    bench, water = _passage(path, "x001"), _passage(path, "s001.1")
    step, written = al.record_found(path, bench, None, 1, "I just sit.")
    assert written and (step.state, step.found_before, step.my_words) == (
        "mine", True, "I just sit.")
    # Their own words for a passage are never replaced by it.
    earlier = al.record_opened(path, water, None, 1)
    earlier.set_my_words("Slow is enough.", path.data_key())
    step, written = al.record_found(path, water, None, 9, "Something else.")
    assert not written and step.id == earlier.id
    assert (step.my_words, step.found_before) == ("Slow is enough.", True)
    _db.session.flush()
    # A short practice goes by its own name, not by their common section.
    pair = next(p for p in al.pairs_payload(path)
                if p["my_words"] == "I just sit.")
    assert pair["section_title"] == "sit on the bench"
    assert pair["found_before"] is True


# ── The map ─────────────────────────────────────────────────────────────

def test_the_map_holds_every_card(app):
    source = add_garden()
    text = guide.map_text(source)
    lines = text.split("\n")
    assert lines[:3] == [
        "[1] On water",
        "s001.1 d1 do | Water slowly, and only where something grows. | "
        "now: asks about on water | not: it rains",
        "s001.2 d1 warn | A back that hurts while you carry water wants you "
        "to stop. | now: asks about on water"]
    # A locked card is there, with the name of its lock.
    assert ("s005.1 d4 lock storm do | Stay up with the garden through a "
            "whole storm. | now: asks about the storm watch | not: you are "
            "ill") in lines
    # The short practices: one line each, the name, plain words, when.
    assert lines[-3:] == [
        "short practices",
        "x001 d1 | sit on the bench: Sit where you see all beds, and leave "
        "them as they are. | now: there is always one more bed to do",
        "x002 d1 | greet the hedge: Say good morning to what grows at the "
        "edge. | now: the first minute outside"]
    # The lean form leaves out when a card is worth something and when not.
    lean = guide.map_text(source, lean=True)
    assert "s001.1 d1 do | Water slowly" in lean and "| now:" not in lean
    assert "| not:" not in lean and len(lean) < len(text)


def test_the_map_takes_the_short_form_of_a_card(app):
    source = add_garden()
    full = guide.map_text(source).split("\n")

    def short(key, **fields):
        row = AlchemyPassage.query.filter_by(key=key).one()
        row.fill(None, card={**row.card, **fields})
    short("s001.1", map_gist="Water slowly.", map_now="a dry bed")
    short("s005.1", map_gist="One night in a storm.")
    short("x001", map_gist="sit on the bench: Look.", map_now="too busy")
    short("s003.1", map_now="this alone changes nothing")
    _db.session.flush()
    lines = guide.map_text(source).split("\n")
    assert [line for line in lines if line not in full] == [
        "s001.1 d1 do | Water slowly. | now: a dry bed",
        "s005.1 d4 lock storm do | One night in a storm.",
        "x001 d1 | sit on the bench: Look. | now: too busy"]
    lean = guide.map_text(source, lean=True)
    assert "s001.1 d1 do | Water slowly.\n" in lean and "| now:" not in lean
    # Nothing else shows it: the opened passage has the full card.
    first = AlchemyPassage.query.filter_by(key="s001.1").one()
    from backend.utils.alchemy_meeting import passage_text
    told = passage_text(first)
    assert "asks about on water" in told and "Not for: it rains" in told
    assert "a dry bed" not in told


def test_the_shared_block_is_the_same_bytes_and_holds_no_token(app):
    source = add_garden()
    block = guide.shared_block(source)
    # A person's walk and its open locks change nothing in it.
    al.set_lock(_path(source=source), "storm", True, "They are well.", 1)
    _db.session.commit()
    guide._blocks.clear()
    assert block == guide.shared_block(_db.session.merge(source))
    assert block == block.rstrip()
    for token in ("{alchemy_map}", "{source_notes}", "{source_locks}"):
        assert token not in block
    assert ("Locks of this book:\n- storm, \"Staying out in bad weather\". "
            "Why: It asks for a night without sleep. Opens when: You are "
            "well, and somebody knows where you are.\n- ladder, ") in block
    own = guide.shared_block(add_garden(owner_id=_user("ben").id))
    assert "Locks of this book" not in own and "source_locks" not in own
    # A token inside the book's own notes stays text.
    assert "{user_profile}" not in block and "user_profile}" in block
    # What a card says of the original stays out of the map.
    assert "at length" not in block


def test_a_books_block_is_built_once_per_map_version(app, monkeypatch):
    source, built = add_garden(), []
    real = guide.map_text
    monkeypatch.setattr(guide, "map_text",
                        lambda *a: built.append(a) or real(*a))
    first = guide.shared_block(source)
    assert guide.shared_block(source) == first and len(built) == 1
    passage = AlchemyPassage.query.filter_by(key="s001.1").one()
    passage.fill(None, card={**passage.card, "gist": "Water at dusk."})
    source.map_version = 2   # as every import that changed something
    assert "Water at dusk." in guide.shared_block(source)
    # A person's own material is built for the reply and not kept.
    own = add_garden(owner_id=_user("ben").id)
    guide.shared_block(own)
    guide.shared_block(own)
    assert len(built) == 4


# ── My instructions ─────────────────────────────────────────────────────

def test_my_instructions_one_line_per_instruction(app):
    ben, path = _user("ben"), _path()
    at = datetime(2026, 12, 22, 9)
    doc, _ = mine.change(ben, path, words="Slow is\n enough.",
                         section_title="On [water]",
                         link="https://example.org/a(b)", at=at)
    assert doc.kind == "my-instructions" and doc.title == "My instructions"
    assert (doc.privacy_level, doc.ai_usage) == ("private", "chat")
    assert doc.get_content() == (
        "- Slow is enough. ([On \\[water\\]](https://example.org/a%28b%29), "
        "22 December 2026)")
    line, = mine.lines_of(doc.get_content())
    assert line.words == "Slow is enough."
    # The person writes in it freely.
    mine.save(ben, doc.kind, doc.title,
              "# Mine\n\n" + doc.get_content() + "\nStay with the corner.\n",
              writer="user")
    lines = mine.lines_of(mine.latest_locked(ben.id, doc.kind).get_content())
    assert [x.words for x in lines] == ["Slow is enough.",
                                        "Stay with the corner."]
    # Replaced in its place; the rest is untouched.
    doc, old = mine.change(ben, path, words="Slower.", at=at,
                           instead_of=lines[0].key)
    assert old.words == "Slow is enough."
    assert doc.get_content() == ("# Mine\n\n- Slower. (22 December 2026)\n"
                                 "Stay with the corner.")
    # A line the person changed meanwhile: nothing is written.
    assert mine.change(ben, path, words="x", instead_of=lines[0].key) == (
        None, None)
    doc, _ = mine.change(ben, path, instead_of=lines[1].key)
    assert "corner" not in doc.get_content()
    assert UserArtifact.version_count(ben.id, "my-instructions") == 4


def test_a_second_book_has_its_own_document(app):
    first = _path()
    second = _path(source=add_garden(slug="second", title="Second"))
    assert first.instructions_kind == "my-instructions"
    assert second.instructions_kind == "my-instructions-second"
    assert mine.title_for(second) == "My instructions: Second"
    al.set_state(first, "ended")
    _db.session.flush()
    again = al.start_path(_user("ben"), first.source)
    assert again.instructions_kind == "my-instructions"


# ── Leaving ─────────────────────────────────────────────────────────────

def test_the_download_holds_the_walk(app):
    ben, path = _user("ben"), _path(about_me="My back hurts.")
    al.leave_note(path, 1, "Ask about the bench.")
    al.set_lock(path, "storm", True, "They are well.", 1)
    step = al.record_try(path, _passage(path, "s001.1"), None, 1,
                         "Water one bed.", None, None)
    step.set_my_words("Slow is enough.", path.data_key())
    text = "".join(al.iter_export(ben))
    for part in ("# Alchemical Mode", "Keeping a Small Garden",
                 "My back hurts.", "Water one bed.", "Slow is enough.",
                 "On water", "Ask about the bench.", "They are well."):
        assert part in text, part
    assert "".join(al.iter_export(_user("cleo"))) == ""


def test_the_download_leaves_deleted_material_out(app):
    ben = _user("ben")
    source = add_garden(owner_id=ben.id, title="On compost")
    path = _path(source=source, about_me="My back hurts.")
    assert "On compost" in "".join(al.iter_export(ben))
    source.deleted_at = datetime.utcnow()
    _db.session.commit()
    assert "".join(al.iter_export(ben)) == ""
    assert _db.session.get(AlchemyPath, path.id) is not None


def test_own_material_goes_after_the_grace_period(app):
    ben = _user("ben")
    source = add_garden(owner_id=ben.id)
    path = _path(source=source)
    al.record_opened(path, _passage(path, "s001.1"), None, 1)
    source.deleted_at = datetime.utcnow() - timedelta(days=31)
    _db.session.commit()
    kept = add_garden()
    out = al.daily_cleanup(datetime.utcnow() - timedelta(days=30))
    assert out["sources"] == 1
    assert AlchemySource.query.all() == [kept]
    assert AlchemyPath.query.count() == AlchemyStep.query.count() == 0
    assert {p.source_id for p in AlchemyPassage.query} == {kept.id}


def test_what_is_stored_of_a_person_is_encrypted(app, monkeypatch):
    """What the person wrote, the note, why a lock is open, a try, and
    everything of their own material: names, cards and text. One data key
    per walk and per source."""
    from backend.utils import encryption
    keys = []

    def wrap(dek):
        keys.append(dek)
        return b"wrapped-" + dek
    monkeypatch.setattr(encryption, "is_encryption_enabled", lambda: True)
    monkeypatch.setattr(encryption, "reads_decrypt", lambda: True)
    monkeypatch.setattr(encryption, "_wrap_dek", wrap)
    monkeypatch.setattr(encryption, "_unwrap_dek",
                        lambda wrapped: wrapped[len(b"wrapped-"):])
    source = add_garden(owner_id=_user("ben").id)
    assert len(keys) == 1
    path = _path(source=source)
    assert len(keys) == 2
    al.set_texts(path, "My knee is sore.", "Ask about the knee.")
    al.set_lock(path, "storm", True, "They sleep.", 1)
    step = al.record_try(path, _passage(path, "s001.1"), None, 1, "Water.",
                         [1, 2], "it hurts")
    step.set_my_words("Slow is enough.", path.data_key())
    _db.session.commit()
    assert len(keys) == 2
    stored = json.dumps([
        [str(v) for v in row] for table in (
            AlchemySource, AlchemyPassage, AlchemyPath, AlchemyStep)
        for row in _db.session.execute(table.__table__.select())])
    for word in ("Garden", "keeper", "example.org/garden\"", "water",
                 "Water", "hurts", "knee", "Slow", "storm", "sleep",
                 "corner"):
        assert word not in stored, word
    _db.session.expire_all()
    assert source.title == "Keeping a Small Garden"
    assert (path.about_me, path.note) == ("My knee is sore.",
                                          "Ask about the knee.")
    assert path.locks["storm"]["because"] == "They sleep."
    assert step.my_words == "Slow is enough."
    assert al.pairs_payload(path)[0]["section_title"] == "On water"


@pytest.mark.parametrize("line", [
    "x" + " " * 200_000 + "x", "([" * 100_000, "([](" * 50_000,
    "(" * 200_000, "(a, " * 50_000,
], ids=["spaces", "titles", "links", "brackets", "names"])
def test_no_line_of_the_document_holds_the_server_up(line):
    started = time.monotonic()
    (found,) = mine.lines_of(line)
    assert time.monotonic() - started < 5
    assert (found.words, found.place) == (line.strip(), "")


def test_a_place_is_read_as_it_was_written():
    at = datetime(2026, 12, 22)
    for title, link in (("On [the] water (2)", "https://x.example/a_(b) c"),
                        ("A \\ mark", "https://x.example/"),
                        ("Only (a) name", None), (None, None)):
        (line,) = mine.lines_of(mine.with_line("", "My words (mine).",
                                               title, link, at))
        assert line.words == "My words (mine)."
        assert line.place.endswith("22 December 2026)")
        assert bool(line.link) == bool(link)
