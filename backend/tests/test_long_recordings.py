"""Hours of speech in one recording (A.249; #127, #243, #274): what is
turned into text, what is kept, and when it ends. The world of
recording_world: the real routes and tasks; a piece lasts as long as
world.piece_seconds says once the transcription has measured it.

- The four hours are hours: short pieces (a page sent to the background, a
  pause, a resume cut them) do not end a recording early.
- Two hours of text are two hours, not five minutes less.
- The list of unfinished recordings says how long each is.
"""
import pytest

from backend.tests.recording_world import Device, World
from backend.utils import recording_limits as limits

# What the iPhone app writes per piece: whole AAC frames of 1024 samples.
IPHONE_PIECE_SECONDS = 704 * 1024 / 48000


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


@pytest.fixture
def phone(world):
    """A device that began to record hours ago, so that time is no reason
    to take what it says."""
    device = Device(world, "phone")
    device.start()
    world.pass_time(hours=12)
    return device


def _speak(world, device, pieces, first=0):
    """*pieces* more pieces, transcribed as they come. Returns how many the
    device said until the recording was full (all: None)."""
    for n in range(first, first + pieces):
        device.say(f"w{n}")
        assert device.send_one().status_code == 202
        if device.rec.state != "open":
            return n + 1
        if world.queue:
            world.work_off()
    return None


def _text(world, device):
    """What the recording became after Stop, without its title."""
    session = device.rec.session
    assert device.stop().status_code == 202
    world.work_off()
    title, _, text = world.draft(session).text.partition("\n\n")
    assert title.startswith("# ")
    return text


def test_two_hours_are_turned_into_text_and_the_rest_is_kept(world, phone):
    world.piece_seconds = IPHONE_PIECE_SECONDS
    session = phone.rec.session
    assert _speak(world, phone, 520) is None

    words, _, note = _text(world, phone).rpartition("\n\n")

    # Two hours are 480 pieces. (A batch that had to fit in ended it at 460.)
    assert words.split() == [f"w{n}" for n in range(480)]
    assert note == limits.NOTE_PART
    assert world.folder(session) == [f"w{n}" for n in range(520)]


def test_short_pieces_do_not_end_a_recording_early(world, phone):
    # A page that goes to the background every six seconds: 960 pieces are
    # an hour and a half.
    world.piece_seconds = 6.0
    assert _speak(world, phone, 1000) is None
    assert phone.told == []


def test_it_ends_after_four_hours_of_audio(world, phone):
    world.piece_seconds = 60.0
    full = _speak(world, phone, 300)

    # Twenty pieces a batch; one that is not measured counts as 15 s.
    assert 240 <= full <= 260
    assert phone.rec.state == "full"
    assert phone.told == [limits.LONGEST_RECORDING_TEXT]

    # The app stops and sends what it has: the recording's own last words,
    # not a second recording of some seconds.
    phone.say("last")
    assert phone.send_one().get_json()["session_id"] == phone.rec.session
    session = phone.rec.session
    assert phone.stop().status_code == 202
    world.work_off()
    assert world.folder(session) == [f"w{n}" for n in range(full)] + ["last"]


def test_what_was_spoken_for_long_after_the_end_is_a_recording_of_its_own(
        world, phone):
    # Four hours were reached without a connection: nobody could say so.
    world.piece_seconds = 60.0
    full = _speak(world, phone, 300)
    phone.say(*[f"after{n}" for n in range(30)])

    answers = [a.get_json() for a in phone.send()]

    own = {a["session_id"] for a in answers} - {phone.rec.session}
    assert len(own) == 1
    assert (world.folder(phone.rec.session) + world.folder(own.pop())
            == [f"w{n}" for n in range(full)] + [f"after{n}" for n in range(30)])


def test_pieces_nobody_has_measured_yet_count_no_longer_than_the_time_that_passed(
        world, monkeypatch):
    # The transcription is behind, and pieces are short: after a minute no
    # recording is longer than a minute.
    monkeypatch.setattr(limits, "MAX_RECORDED_SECONDS", 120)
    device = Device(world, "laptop")
    device.start()
    world.pass_time(minutes=1)
    device.say(*[f"w{n}" for n in range(12)])
    assert {a.get_json()["recording"] for a in device.send()} == {"open"}

    world.pass_time(minutes=2)
    device.say("w12")
    assert device.send_one().get_json()["recording"] == "full"


def test_the_list_says_how_long_a_recording_is(world, phone):
    world.piece_seconds = 6.0
    _speak(world, phone, 20)        # measured: two minutes
    phone.say("w20", "w21")
    phone.send()                    # not yet: 15 s each
    world.pass_time(minutes=5)

    (listed,) = world.client.get("/api/drafts/interrupted").get_json()

    assert listed["chunk_count"] == 22
    assert listed["recorded_seconds"] == 150


@pytest.mark.parametrize("pause", [
    {"minutes": 10}, {"minutes": 70}, {"hours": 26}, {"days": 40}])
def test_a_recording_goes_on_after_any_pause(world, phone, pause):
    phone.say("w0", "w1")
    phone.send()
    phone.pause()
    world.pass_time(**pause)
    world.clean_up()
    phone.resume()
    phone.say("w2", "w3")
    assert [a.status_code for a in phone.send()] == [202, 202]
    assert _text(world, phone).split() == ["w0", "w1", "w2", "w3"]
