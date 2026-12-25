"""Recordings touched from several places in the same moment (A.247), on
PostgreSQL, whose row lock decides who comes first
(utils/recording_pieces.locked_draft).

sqlite takes no lock, so this runs only against a throwaway Postgres
database named by LOORE_TEST_POSTGRES_URL (it creates and drops every table
in it); skipped otherwise. The devices, the forms and the worker are those
of recording_world.py, each in a thread of its own; what must hold is what
test_recordings_kept_random.py checks.
"""
import os
import random
import threading
import time
import traceback

import pytest

PG_URL = os.environ.get("LOORE_TEST_POSTGRES_URL")
pytestmark = pytest.mark.skipif(
    not PG_URL, reason="needs LOORE_TEST_POSTGRES_URL (a throwaway database)")

from backend.models import (  # noqa: E402
    NodeTranscriptChunk, StreamingPiece,
)
from backend.tests.recording_world import (  # noqa: E402
    Device, Form, World, db,
)
from backend.tests.test_recordings_kept_random import Person, Run  # noqa: E402


@pytest.fixture
def world(tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch, database=PG_URL)
    yield world
    with world.app.app_context():
        db.session.remove()
        db.drop_all()
        db.engine.dispose()


def _together(*calls):
    """Run *calls* in the same moment; their results in order."""
    barrier = threading.Barrier(len(calls), timeout=30)
    results = [None] * len(calls)

    def run(n, call):
        barrier.wait()
        try:
            results[n] = call()
        except BaseException as e:      # noqa: B036 (raised below)
            results[n] = e
    threads = [threading.Thread(target=run, args=(n, call))
               for n, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    for result in results:
        if isinstance(result, BaseException):
            raise result
    return results


def _phone(world, *words, key="phone"):
    device = Device(world, key)
    device.start()
    device.say(*words)
    return device


TIMES = range(8)


@pytest.mark.parametrize("_time", TIMES)
def test_two_claims_never_get_the_same_numbers(world, _time):
    phone = _phone(world, "w1")
    phone.send()
    world.pass_time(minutes=1)
    session = phone.rec.session
    others = [Device(world, f"other-{n}") for n in range(4)]
    answers = _together(*[
        lambda d=d: d.claim(session, take_over=True) for d in others])
    assert sorted(a.get_json()["next_chunk_index"] for a in answers) == [
        10_000, 20_000, 30_000, 40_000]


@pytest.mark.parametrize("_time", TIMES)
def test_copies_of_a_piece_are_stored_once(world, _time):
    phone = _phone(world, "w1")
    piece = phone.queue[0]
    answers = _together(*[lambda: phone.post(piece)] * 4)
    assert sorted(a.status_code for a in answers) == [200, 200, 200, 202]
    assert world.folder(phone.rec.session) == ["w1"]
    with world.app.app_context():
        assert StreamingPiece.query.count() == 1


@pytest.mark.parametrize("_time", TIMES)
def test_late_pieces_at_once_get_one_recording(world, _time):
    phone = _phone(world, "w1", "w2", "w3", "w4", "w5")
    phone.send_one()
    world.pass_time(minutes=1)
    assert Device(world, "other").discard(
        phone.rec.session).status_code == 200
    answers = _together(*[
        lambda p=p: phone.post(p) for p in phone.queue])
    assert [a.status_code for a in answers] == [202] * 4
    assert len({a.get_json()["session_id"] for a in answers}) == 1
    assert list(world.folders().values()) == [["w2", "w3", "w4", "w5"]]


@pytest.mark.parametrize("_time", TIMES)
def test_a_piece_and_the_form_that_ends_the_recording(world, _time):
    # Either the piece is in the recording and in its text, or it is kept
    # beside it.
    phone = _phone(world, "w1", "w2")
    phone.send_one()
    world.pass_time(minutes=1)
    form = Form(world)
    form.open()
    world.work_off()
    piece = phone.queue[0]
    _polled, answer = _together(form.poll, lambda: phone.post(piece))
    assert answer.status_code == 202
    session = phone.rec.session
    draft = world.draft(session)
    if answer.get_json()["session_id"] == session:
        assert draft.streaming_status == "recording"
        assert world.folder(session) == ["w1", "w2"]
    else:
        assert draft.streaming_status == "completed"
        assert draft.text == "w1"
        assert world.folder(session) == ["w1"]


@pytest.mark.parametrize("_time", TIMES)
def test_a_piece_and_a_discard(world, _time):
    phone = _phone(world, "w1", "w2")
    phone.send_one()
    world.pass_time(minutes=1)
    session = phone.rec.session
    piece = phone.queue[0]
    discarded, answer = _together(
        lambda: Device(world, "other").discard(session),
        lambda: phone.post(piece))
    assert answer.status_code == 202
    if discarded.status_code == 200:
        # Taken before the discard, or kept beside it: never half of it.
        assert world.draft(session) is None and world.folder(session) == []
        own = answer.get_json()["session_id"]
        assert world.folder(own) == ([] if own == session else ["w2"])
    else:
        # The piece came first: somebody is speaking.
        assert discarded.get_json()["code"] == "session_live"
        assert world.folder(session) == ["w1", "w2"]


@pytest.mark.parametrize("_time", TIMES)
def test_stop_twice_at_once_finalizes_once(world, _time):
    phone = _phone(world, "w1")
    phone.send()
    answers = _together(phone.finalize, phone.finalize, phone.finalize)
    assert sorted(a.status_code for a in answers) == [200, 200, 202]
    assert world.sent_tasks == ["finalize_draft_streaming"]


@pytest.mark.parametrize("_time", TIMES)
def test_the_first_piece_and_the_clean_up_of_empty_recordings(world, _time):
    phone = _phone(world, "w1")
    session = phone.rec.session
    world.pass_time(days=8)
    piece = phone.queue[0]
    _cleaned, answer = _together(world.clean_up, lambda: phone.post(piece))
    assert answer.status_code == 202
    kept = answer.get_json()["session_id"]
    assert world.folder(kept) == ["w1"]
    assert (world.draft(session) is None) == (kept != session)


class _Crowd(Run):
    """Everybody at once. Nobody is taken to be recording for longer than a
    moment, so the forms and the other devices take whatever there is."""

    def __init__(self, world, seed):
        super().__init__(world, seed)
        self.seed = seed
        self.trouble = False
        self.discarded = set()
        self.sending = set()    # one Send for a recording (not the matter
        #                         here: two at once make two entries)
        self.over = threading.Event()
        self.errors = []

    def thread(self, name, steps, count):
        rng = random.Random(f"{self.seed} {name}")

        def run():
            try:
                for _ in range(count):
                    rng.choice(steps)(rng)
                    time.sleep(rng.random() / 200)
            except BaseException:       # noqa: B036 (said at the end)
                self.errors.append((name, traceback.format_exc()))
        return threading.Thread(target=run, name=name)

    def device_steps(self, device):
        def start(rng):
            if device.rec is None:
                device.start(label=rng.choice([None, "Voice"]))

        def speak(rng):
            if device.rec is not None and device.rec.state == "open":
                for _ in range(rng.choice([1, 2, 3])):
                    with self.lock:
                        word = f"w{len(self.said)}"
                        self.said[word] = None
                    device.say(word)

        def send(rng):
            if device.queue:
                device.send_one(lost_answer=rng.random() < 0.2)

        def stop(rng):
            if device.rec is not None and rng.random() < 0.5:
                device.stop()

        def leave(rng):
            if device.rec is not None and rng.random() < 0.3:
                device.rec = None

        def take(rng):
            listed = self.world.interrupted(device.key)
            if device.rec is None and listed:
                device.claim(rng.choice(listed)["session_id"],
                             take_over=True)

        def discard(rng):
            listed = self.world.interrupted(device.key)
            if listed and rng.random() < 0.15:
                session = rng.choice(listed)["session_id"]
                if device.discard(session).status_code == 200:
                    self.discarded.add((session, device.key))
                    self.thrown_away |= set(device._drop_session(session))
        return [start, speak, speak, speak, send, send, send, send, stop,
                leave, take, discard]

    def form_steps(self, form):
        def open_(rng):
            form.open()

        def poll(rng):
            if form.session is not None:
                form.poll()

        def send(rng):
            session = form.session
            draft = self.world.draft(session) if session else None
            if draft is not None and form.text is not None \
                    and draft.streaming_status == "completed":
                with self.lock:
                    if session in self.sending:
                        return
                    self.sending.add(session)
                text = form.text
                answer = form.send()
                if answer.status_code == 201:
                    node = answer.get_json()["id"]
                    self.sent[node] = (text, self.world.folders().get(
                        f"nodes/{self.world.user_id}/{node}", []))
        return [open_, poll, poll, send]

    def worker(self):
        while not self.over.is_set():
            try:
                self.world.work()
            except IndexError:
                time.sleep(0.002)
            except BaseException:       # noqa: B036
                self.errors.append(("worker", traceback.format_exc()))

    def go(self, steps):
        self.lock = threading.Lock()
        forms = [Form(self.world), Form(self.world)]
        threads = [self.thread(d.key, self.device_steps(d), steps)
                   for d in self.devices]
        threads += [self.thread(f"form {n}", self.form_steps(form), steps)
                    for n, form in enumerate(forms)]
        workers = [threading.Thread(target=self.worker) for _ in range(2)]
        for thread in threads + workers:
            thread.start()
        for thread in threads:
            thread.join()
        self.over.set()
        for thread in workers:
            thread.join()
        for name, trace in self.errors:
            print(name, trace)
        assert not self.errors

    def thrown_away_with_their_recording(self):
        """What lay in a recording at the moment the person discarded it."""
        sessions = {session for session, _key in self.discarded}
        with self.world.app.app_context():
            places = {(p.session_id, p.chunk_index, p.sha256): p.stored_in
                      for p in StreamingPiece.query}
        gone = {place[:2] for place, stored_in in places.items()
                if stored_in in sessions}
        return {word for word, (session, number) in self.where_said.items()
                if (session, number) in gone}


class _Witness(Person):
    """Person, whose words are written down with the recording they were
    said for."""

    def say(self, *words):
        super().say(*words)
        for piece in self.queue[-len(words):]:
            self.run.where_said[piece.word] = (piece.session, piece.number)


@pytest.mark.parametrize("seed", range(6))
def test_everybody_at_once(world, seed, monkeypatch):
    from backend.utils import recording_limits, streaming_session
    monkeypatch.setattr(streaming_session, "LIVE_SESSION_WINDOW_SEC", 0)
    monkeypatch.setattr(recording_limits, "BATCH_CHUNKS", 3)
    monkeypatch.setattr(recording_limits, "MAX_OPEN_RECORDINGS", 1000)
    monkeypatch.setattr(recording_limits, "MAX_EMPTY_STARTS", 1000)
    crowd = _Crowd(world, seed)
    crowd.where_said = {}
    crowd.devices = [_Witness(crowd, "phone-key", True),
                     _Witness(crowd, "page-key", True),
                     _Witness(crowd, "installed-key", False)]
    for device in crowd.devices:
        device.http = world.login(world.user_id)
    crowd.go(60)
    crowd.everything_arrives()
    crowd.everything_is_taken_up()
    crowd.thrown_away |= crowd.thrown_away_with_their_recording()
    crowd.check()
    with world.app.app_context():
        # Something did happen.
        assert NodeTranscriptChunk.query.count() > 5
