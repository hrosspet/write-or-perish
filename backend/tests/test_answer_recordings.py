"""The recording an answer is dictated with (utils/answer_recordings): left
without being sent, it comes back on the page of what the person asked for,
and never as the draft of an entry or in Voice."""
import uuid

import pytest

from backend.models import Draft, FixRequest, User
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
                           title="Something", state="ready")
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


def _in_voice(world):
    return [one["session_id"] for one in world.interrupted("laptop-key-0002")]


@pytest.mark.parametrize("over", ["live", "declined", "switched off"])
def test_when_no_answer_can_be_sent_any_more_it_is_a_recording_like_others(
        world, over):
    label = f"Answer {world.asked}"
    said, left = _dictate(world, label), _dictate(world, label, stop=False)
    assert sorted(_left(world)) == sorted([said, left])
    assert _in_voice(world) == []
    with world.app.app_context():
        if over == "switched off":
            world.app.config["FIX_REQUESTS_V1"] = False
        else:
            db.session.get(FixRequest, world.asked).state = over
            db.session.commit()
    assert _in_voice(world) == [left]
    found = [one.get_json() for one in _new_entry(world)]
    assert said in str(found) and left in str(found)


def test_one_without_a_word_can_be_discarded(world):
    session = _dictate(world, f"Answer {world.asked}")
    with world.app.app_context():
        row = Draft.query.filter_by(session_id=session).one()
        row.set_content("")
        db.session.commit()
    assert _left(world) == [session]
    assert world.client.delete(
        f"/api/drafts/streaming/{session}/discard").status_code == 200
    assert _left(world) == []


@pytest.mark.parametrize("sent", [False, True])
def test_a_part_that_comes_too_late_waits_in_voice(world, sent):
    # The device that recorded it had no connection; on another one the
    # answer was taken up meanwhile, or sent.
    phone = Device(world, "phone-key-0001")
    laptop = Device(world, "laptop-key-0002")
    assert phone.start(label=f"Answer {world.asked}").status_code == 201
    session = phone.rec.session
    phone.say("w1", "w2")
    phone.send_one()
    world.pass_time(hours=1)
    assert _left(world) == [session]
    assert world.client.post(f"/api/drafts/streaming/{session}"
                             "/transcribe-remaining").status_code < 300
    world.work_off()
    # The laptop has its words now.
    assert world.client.get(f"/api/drafts/streaming/{session}/status"
                            ).get_json()["content"] == "w1"
    if sent:
        assert laptop.discard(session).status_code == 200
    phone.send()
    late, = [one for one in world.drafts() if one != session]
    world.pass_time(hours=1)
    assert _left(world) == ([] if sent else [session])
    assert _in_voice(world) == [late]
    assert any("open Voice" in text for text in phone.told)


def test_the_download_has_it_with_its_place(world):
    _dictate(world, f"Answer {world.asked}")
    from backend.routes.export_data import iter_drafts_part
    with world.app.app_context():
        text = "".join(iter_drafts_part(db.session.get(User, world.user_id)))
    assert "for an answer on the page of something you asked for" in text
    assert "w1 w2" in text
