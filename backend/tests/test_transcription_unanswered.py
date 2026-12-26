"""The provider does not answer a transcription request (A.249): the request
ends when it has taken four times what its audio needs, the parts without an
answer are sent again later, and no worker process waits meanwhile."""
import pytest

from backend.models import APICostLog
from backend.tests.recording_world import Device, World
from backend.utils import recording_limits


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    world.minute, world.due = 0, {}
    return world


def _speak(world, count):
    """A device with a recording of *count* pieces, sent."""
    device = Device(world, "phone")
    device.start()
    device.say(*(f"w{n}" for n in range(count)))
    device.send()
    return device, device.rec.session


def _words(count):
    return " ".join(f"w{n}" for n in range(count))


def _counted(world):
    with world.app.app_context():
        return sum(row.audio_duration_seconds for row in APICostLog.query)


def _minutes(world, minutes):
    """Time goes by: each task runs in the minute it is due (a stopped
    recording is looked at once a minute)."""
    for _ in range(minutes):
        for task in list(world.queue):
            if world.due.get(task[2], 0) > world.minute:
                continue
            world.work(world.queue.index(task))
            for _task, _kwargs, new in world.queue:
                world.due.setdefault(
                    new, world.minute + max(1, world.pauses[new] // 60))
        world.minute += 1
        world.pass_time(minutes=1)


def test_a_request_has_four_times_as_long_as_its_audio_needs(world):
    _speak(world, 20)
    world.work()
    assert world.timeouts == [105]
    assert recording_limits.request_timeout(300).connect == 5


def test_words_of_a_running_recording_are_asked_for_again(world):
    _device, session = _speak(world, 20)
    world.silent = 1
    _minutes(world, 1)
    assert set(world.rows(session).values()) == {"processing"}
    assert _counted(world) == 0
    _minutes(world, 2)
    assert world.draft(session).text == _words(20)
    assert _counted(world) == 300


def test_a_stop_waits_as_long_as_the_provider_is_asked(world):
    # No answer for a quarter of an hour from the Stop on: longer than the
    # wait for a batch whose worker is gone.
    device, session = _speak(world, 3)
    world.silent = 4
    assert device.stop().status_code == 202
    _minutes(world, 14)
    assert world.draft(session).streaming_status == "finalizing"
    _minutes(world, 6)
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert draft.text.endswith(_words(3))
    assert "*Note" not in draft.text
    assert len(world.timeouts) == 5     # nobody else asked meanwhile
    assert _counted(world) == 45


def test_no_answer_at_all_ends_with_a_word_about_it(world):
    device, session = _speak(world, 3)
    world.silent = 100
    device.stop()
    _minutes(world, 25)
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert recording_limits.NOTE_FAILED in draft.text
    assert len(world.timeouts) == 5
    assert world.folder(session) == ["w0", "w1", "w2"]
    assert _counted(world) == 0


def _answer_only(world, monkeypatch, numbers):
    """The provider answers the requests with these numbers, no others."""
    real, asked = world._transcribe, []

    def create(**kwargs):
        asked.append(1)
        world.silent = 0 if len(asked) in numbers else 1
        return real(**kwargs)
    monkeypatch.setattr(
        world.tasks.OpenAI.return_value.audio.transcriptions, "create", create)


@pytest.fixture
def two_parts(world, monkeypatch):
    """A stopped recording that was continued elsewhere: it has two streams,
    so its batch has two parts. Called with the numbers of the requests that
    are answered."""
    device, session = _speak(world, 2)
    device.release(session)
    other = Device(world, "tablet")
    assert other.claim(session).status_code == 200
    other.say("x0", "x1")
    other.stop()

    def answered(numbers):
        _answer_only(world, monkeypatch, numbers)
        return session
    return answered


def test_the_last_try_keeps_the_part_that_was_answered(world, two_parts):
    session = two_parts({5})
    _minutes(world, 30)
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert "w0 w1" in draft.text
    assert recording_limits.NOTE_FAILED in draft.text
    assert world.heard == ["w0", "w1"]
    assert _counted(world) == 30


def test_the_parts_answered_before_keep_their_text(world, two_parts):
    session = two_parts({1, 3, 4, 5})
    while not world.draft(session).text:
        assert world.minute < 5
        _minutes(world, 1)
    assert world.draft(session).text == "w0 w1"
    _minutes(world, 4)
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert draft.text.endswith("w0 w1\n\nx0 x1")
    assert world.heard == ["w0", "w1", "x0", "x1"]
    assert _counted(world) == 60


def test_a_part_that_can_be_read_after_the_last_try_is_read(
        world, monkeypatch):
    # Three streams. The first piece of the second one, with what its others
    # need to be read, comes only while the last try is at work.
    phone, session = _speak(world, 2)
    phone.release(session)
    tablet = Device(world, "tablet")
    assert tablet.claim(session).status_code == 200
    tablet.say("x0", "x1", "x2")
    first = tablet.queue.pop(0)
    tablet.send()
    tablet.release(session)
    laptop = Device(world, "laptop")
    assert laptop.claim(session, take_over=True).status_code == 200
    laptop.say("y0")
    laptop.stop()
    _answer_only(world, monkeypatch, {5, 7, 8, 9})
    join, came = world.tasks.concat_fragmented_media, []

    def join_and_send(*args, **kwargs):
        if world.heard and not came:
            came.append(tablet.post(first).status_code)
        return join(*args, **kwargs)
    monkeypatch.setattr(world.tasks, "concat_fragmented_media", join_and_send)
    _minutes(world, 30)
    assert came == [202]
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert sorted(world.heard) == ["w0", "w1", "x0", "x1", "x2"]
    said = draft.text
    assert said.index("w0") < said.index("x0") < said.index("x2")
    assert recording_limits.NOTE_FAILED in said
