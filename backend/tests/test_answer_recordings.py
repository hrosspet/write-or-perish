"""The recording an answer is dictated with (utils/answer_recordings): left
without being sent, it comes back on the page of what the person asked for,
and never as the draft of an entry or in Voice."""
import uuid

import pytest

from backend.models import FixRequest, User
from backend.tests.recording_world import Device, World, db


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    from backend.routes.fix_requests import fix_requests_bp
    world.app.register_blueprint(fix_requests_bp,
                                 url_prefix="/api/fix-requests")
    world.app.config["FIX_REQUESTS_V1"] = True
    with world.app.app_context():
        other = User(username="ben", approved=True, plan="alpha")
        db.session.add(other)
        db.session.flush()
        rows = [FixRequest(user_id=user, issue_number=n, filed_issue_number=n,
                           title="Something")
                for n, user in ((901, world.user_id), (902, other.id))]
        db.session.add_all(rows)
        db.session.commit()
        world.asked, world.other_asked = [row.id for row in rows]
    return world


def _begin(world, label):
    return world.client.post("/api/drafts/streaming/init", json={
        "label": label, "ai_usage": "chat", "privacy_level": "private"})


def _said(world, label, *words):
    """A device that records with *label* and has sent *words*."""
    device = Device(world, "laptop-key-0002")
    assert device.start(label=label).status_code == 201
    device.say(*words)
    device.send()
    return device, device.rec.session


def _dictate(world, label, stop=True):
    """A dictation of two words with *label*; its session."""
    device, session = _said(world, label, "w1", "w2")
    if stop:
        assert device.stop().status_code < 300
        world.work_off()
    else:
        world.pass_time(hours=1)
    return session


def _left(world):
    res = world.client.get(f"/api/fix-requests/{world.asked}/recordings")
    assert res.status_code == 200
    return [one["session_id"] for one in res.get_json()["recordings"]]


def _new_entry(world):
    """What the form of a new entry gets, and how."""
    named = f"/api/drafts/?form_key={uuid.uuid4()}"
    return [world.client.get(url) for url in ("/api/drafts/", named)]


def test_one_that_was_written_down_and_never_sent(world):
    session = _dictate(world, f"Answer {world.asked}")
    # Its words alone, without the heading of a voice note.
    assert world.draft(session).text == "w1 w2"
    assert _left(world) == [session]
    for res in _new_entry(world):
        assert res.status_code == 404
        assert not res.get_json().get("interrupted")
    # What is typed in that form and sent takes nothing of it along.
    assert world.client.post("/api/drafts/", json={
        "content": "Another text"}).status_code in (200, 201)
    world.client.delete("/api/drafts/")
    assert world.draft(session).text == "w1 w2"


def test_one_that_was_left_while_it_ran(world):
    session = _dictate(world, f"Answer {world.asked}", stop=False)
    assert _left(world) == [session]
    assert world.interrupted("laptop-key-0002") == []
    assert all(res.status_code == 404 for res in _new_entry(world))


def test_one_that_runs_is_not_offered(world):
    _said(world, f"Answer {world.asked}", "w1")
    assert _left(world) == []


def test_only_for_what_the_person_asked_for_themselves(world):
    assert _begin(world, f"Answer {world.asked}").status_code in (200, 201)
    for label in (f"Answer {world.other_asked}", "Answer 999", "Answer",
                  "Answer x", f"Answer {10 ** 30}", 7):
        assert _begin(world, label).status_code == 400, label
    world.app.config["FIX_REQUESTS_V1"] = False
    assert _begin(world, f"Answer {world.asked}").status_code == 400


def test_stop_works_when_requests_are_switched_off_meanwhile(world):
    device, session = _said(world, f"Answer {world.asked}", "w1", "w2")
    world.app.config["FIX_REQUESTS_V1"] = False
    assert device.stop().status_code < 300
    world.work_off()
    assert world.draft(session).text == "w1 w2"


def test_the_download_has_it_with_its_place(world):
    _dictate(world, f"Answer {world.asked}")
    from backend.routes.export_data import iter_drafts_part
    with world.app.app_context():
        text = "".join(iter_drafts_part(db.session.get(User, world.user_id)))
    assert "for an answer on the page of something you asked for" in text
    assert "w1 w2" in text
