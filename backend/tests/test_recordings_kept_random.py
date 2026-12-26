"""Whatever the order of events, nothing that was said is lost (A.247).

Two apps that follow the contract, an installed one that doesn't, forms, a
worker that is restarted and a daily clean-up act on one account's recordings
in random order (recording_world.py plays them with the real routes and
tasks). At the end every device is online, a form asks for the text of every
recording, every recording is taken up and finished, and then:

1. every piece the server said yes to is in one recording, once, at its
   place, unless the person discarded that recording;
2. no device deleted audio the server did not confirm;
3. what had no place any more is a recording the person was told of, and no
   entry that was sent has changed;
4. nothing went to the provider that the person kept from it: their
   settings as they were at that moment, also those of the entry that the
   piece's recording had become; and nothing of a part that came late, once
   they had discarded its recording or deleted its entry, before they took
   it up. What they did not keep from it is not held back either. A None
   chosen for a text while its sound was still to be turned into text holds
   for the text, and for the text of what comes late.

A seed that fails is put into FOUND, with what it found. More seeds than the
usual few: LOORE_RECORDING_SEEDS=1000:3000 pytest <this file>.
"""
import os
import random
import re

import pytest

from backend.tests.recording_world import (
    Device, Form, WorkerKilled, World, db,
)
from backend.models import (
    Draft, Node, NodeTranscriptChunk, StreamingPiece,
)

STEPS = 60
SEEDS = range(12)
FOUND = [1016, 1045, 1160, 1411, 1480, 2027, 2191, 2606, 2763, 3788]

_WORD = re.compile(r"\bw\d+\b")


def _seeds():
    asked = os.environ.get("LOORE_RECORDING_SEEDS")
    if asked:
        first, last = asked.split(":")
        return range(int(first), int(last))
    return list(SEEDS) + [seed for seed in FOUND if seed not in SEEDS]


class ProviderDown(Exception):
    pass


class Person(Device):
    """A device that writes down what was said into it and what became of
    each word."""

    def __init__(self, run, key, knows):
        super().__init__(run.world, key, knows)
        self.run = run
        self.online = True

    def claim(self, session, take_over=False, label=None):
        settings = self.run.settings_of(session)
        answer = super().claim(session, take_over=take_over, label=label)
        if answer.status_code == 200:
            self.run.fixed.setdefault(session, settings)
        return answer

    def _record(self, session, first, label=None):
        super()._record(session, first, label)
        self.run.begun += 1
        self.rec.begun = self.run.begun

    def say(self, *words):
        super().say(*words)
        for piece in self.queue[-len(words):]:
            self.run.said[piece.word] = (self.rec.begun, piece.number)

    def _handle(self, piece, answer):
        body = answer.get_json()
        assert answer.status_code < 500, body
        if answer.status_code in (200, 202) and self.knows:
            if body["session_id"] != piece.session:
                assert body.get("message"), body
        before = {p.word for p in self.queue}
        super()._handle(piece, answer)
        if answer.status_code in (200, 202):
            self.run.taken.add(piece.word)
            before.discard(piece.word)
        gone = before - {p.word for p in self.queue}
        if gone and (answer.get_json() or {}).get("code") in (
                "session_discarded", "chunk_index_out_of_range"):
            # Discarded by the person on this very device; or an installed
            # app at the longest recording, which says so, as it always did.
            self.run.thrown_away |= gone
            self.lost = [w for w in self.lost if w not in gone]


class Run:
    def __init__(self, world, seed):
        self.world, self.rng = world, random.Random(seed)
        self.said = {}              # word: (begin of its stretch, number)
        self.taken = set()
        self.thrown_away = set()    # by the person
        self.unwanted = set()       # recordings the person threw away
        self.entry_of = {}          # recording: the entry a form made of it
        self.sent = {}              # entry: (text, audio) as it was sent
        self.none_chosen = set()    # recordings for whose text None was chosen
        self.fixed = {}             # taken up: its settings (settings_of)
        self.begun = 0
        self.capped = False
        self.nested = False
        self.log = []
        self.devices = [Person(self, "phone-key", True),
                        Person(self, "page-key", True),
                        Person(self, "installed-key", False)]
        # Two writing forms of the same place, in half of the runs forms that
        # name themselves.
        self.named = self.rng.random() < 0.5
        self.forms = [Form(world), Form(world)]
        self.opened = 0
        self.trouble = self.rng.random() < 0.4
        self.weights = dict(self.WEIGHTS)
        if self.rng.random() < 0.4:
            for name in self.TAKEN_ELSEWHERE:
                self.weights[name] *= 3
        real = world._transcribe

        def transcribe(**kwargs):
            if self.trouble and self.rng.random() < 0.15:
                raise ProviderDown() if self.rng.random() < 0.6 \
                    else WorkerKilled()
            return real(**kwargs)
        world.tasks.OpenAI.return_value.audio.transcriptions.create = \
            transcribe

    # ── what may happen: each returns False when it can't, now ──

    def device(self, fits):
        """One of the devices for which *fits*, or None."""
        found = [device for device in self.devices if fits(device)]
        return self.rng.choice(found) if found else None

    def start(self):
        device = self.device(lambda d: d.online and d.rec is None)
        if device is None:
            return False
        device.start(label=self.rng.choice([None, "Voice"]),
                     ai_usage=self.rng.choice(["chat", "train"]))

    def speak(self):
        device = self.device(lambda d: d.rec is not None and not d.rec.paused
                             and d.rec.state == "open")
        if device is None:
            return False
        for _ in range(self.rng.choice([1, 1, 2, 3, 6])):
            device.say(f"w{len(self.said)}")

    def loses_connection(self):
        device = self.device(lambda d: d.online and d.rec is not None)
        if device is None:
            return False
        device.online = False

    def has_connection_again(self):
        device = self.device(lambda d: not d.online)
        if device is None:
            return False
        device.online = True

    def _sender(self):
        return self.device(lambda d: d.online and d.queue)

    def send(self):
        device = self._sender()
        if device is None:
            return False
        device.send_one()

    def send_all(self):
        device = self._sender()
        if device is None:
            return False
        device.send()

    def send_unheard(self):
        """The server gets a piece, and the device never knows."""
        device = self._sender()
        if device is None:
            return False
        device.send_one(lost_answer=True)

    def send_out_of_order(self):
        device = self.device(lambda d: d.online and len(d.queue) > 1)
        if device is None:
            return False
        self.rng.shuffle(device.queue)
        device.send_one()
        device.queue.sort(key=lambda p: self.said[p.word])

    def send_while_something_happens(self):
        device = self._sender()
        if device is None or self.nested:
            return False

        def meanwhile():
            self.world.between = None
            self.nested = True
            try:
                self.step()
            finally:
                self.nested = False
        self.world.between = meanwhile
        try:
            device.send_one()
        finally:
            self.world.between = None

    def pause(self):
        device = self.device(lambda d: d.online and d.rec is not None
                             and not d.rec.paused)
        if device is None:
            return False
        device.pause()

    def still_paused(self):
        """A minute of a pause: an app that knows /alive asks."""
        device = self.device(lambda d: d.online and d.knows
                             and d.rec is not None and d.rec.paused)
        if device is None:
            return False
        for _ in range(self.rng.choice([1, 3, 60, 200])):
            self.world.pass_time(minutes=1)
            if device.alive().get_json()["again_in"] is None:
                break

    def resume(self):
        device = self.device(lambda d: d.online and d.rec is not None
                             and d.rec.paused)
        if device is None:
            return False
        device.resume()

    def stop(self):
        device = self.device(lambda d: d.online and d.rec is not None)
        if device is None:
            return False
        device.stop()

    def closed_and_opened(self):
        """The app is killed; its unsent audio is on its disk."""
        device = self.device(lambda d: d.rec is not None)
        if device is None:
            return False
        session, device.rec = device.rec.session, None
        if device.online and self.rng.random() < 0.7:
            device.release(session)

    def _from_the_list(self, fits):
        device = self.device(fits)
        listed = device and self.world.interrupted(
            device.key if device.knows else None)
        return (device, self.rng.choice(listed)) if listed else (None, None)

    def continue_one(self):
        """From Voice's list, on a device that isn't recording."""
        device, entry = self._from_the_list(
            lambda d: d.online and d.rec is None)
        if device is None:
            return False
        device.claim(entry["session_id"],
                     take_over=bool(entry.get("live_elsewhere")),
                     label=entry["label"])

    def discard_one(self):
        device, entry = self._from_the_list(lambda d: d.online)
        if device is None:
            return False
        self.throw_away(device, entry["session_id"])

    def throw_away(self, device, session):
        there = set(self.world.folder(session))
        if device.discard(session).status_code != 200:
            return
        self.unwanted.add(session)
        self.thrown_away |= there
        if device.knows:
            self.thrown_away |= set(device._drop_session(session))
        if device.rec is not None and device.rec.session == session:
            device.rec = None

    def open_form(self):
        self.opened += 1
        form = Form(self.world, key=f"form-{self.opened}" if self.named
                    else None)
        self.forms[self.rng.randrange(2)] = form
        form.open()
        if form.elsewhere and self.devices[1].rec is None \
                and self.rng.random() < 0.5:
            form.continue_here(self.devices[1])
        return form.session is not None

    def _form(self, with_text=False):
        """One of the forms that hold a recording, or None."""
        found = []
        for form in self.forms:
            draft = self.world.draft(form.session) if form.session else None
            if form.session and (not with_text or (
                    draft is not None and form.text is not None
                    and draft.streaming_status == "completed")):
                found.append(form)
        return self.rng.choice(found) if found else None

    def look_into_form(self):
        form = self._form()
        if form is None:
            return False
        form.poll()

    def write_on(self):
        """The person writes on in the text of a finished recording."""
        form = self._form(with_text=True)
        if form is None:
            return False
        assert form.write(form.text + " and typed").status_code == 200

    def choose_none(self):
        """The person chooses None for the text of a recording that a form
        shows, or waits for."""
        form = self._form()
        if form is None:
            return False
        if form.choose(ai_usage="none").status_code == 200:
            self.none_chosen.add(form.session)

    def send_form(self):
        form = self._form(with_text=True)
        if form is None:
            return False
        session = form.session
        text, audio = form.text, self.world.folder(session)
        none = self.settings_of(session)[1]
        answer = form.send()
        assert answer.status_code == 201, answer.get_json()
        # The form named no settings.
        assert (answer.get_json()["ai_usage"] == "none") == none
        self.entry_of[session] = answer.get_json()["id"]
        self.sent[answer.get_json()["id"]] = (text, audio)

    def typed_instead(self):
        """The form's own Discard, or a send of the text as typed. A form
        that doesn't name itself takes all drafts of the place along,
        whatever recordings they were."""
        form = self._form(with_text=True)
        if form is None:
            return False
        there = {s: set(self.world.folder(s)) for s in self.world.drafts()}
        form.discard_text()
        form.session = form.text = None
        for session in set(there) - set(self.world.drafts()):
            self.unwanted.add(session)
            self.thrown_away |= there[session]

    def work(self):
        if not self.world.queue:
            return False
        for _ in range(self.rng.choice([1, 2, 5])):
            if self.world.queue:
                self.one_task(self.rng.randrange(len(self.world.queue)))

    def one_task(self, index=0):
        waiting = self.words_no_model_may_have()
        heard = len(self.world.heard)
        try:
            self.world.work(index)
        except WorkerKilled:
            pass
        assert not waiting & set(self.world.heard[heard:])

    def _entry(self, session):
        """The entry the recording became: a form's, or a Voice turn's."""
        memory = self.world.memory(session)
        return self.entry_of.get(session) or (memory and memory.node_id)

    def forgotten(self, session):
        """Whether Loore doesn't remember the recording any more. A piece
        that comes even later leaves a mark of that, for the ones after it."""
        memory = self.world.memory(session)
        return memory is None or memory.ended_how == "forgotten"

    def is_over(self, session):
        """Whether the person wants no more of the recording, or may not:
        they threw it away or deleted its entry, or nobody remembers it."""
        entry = self._entry(session)
        if session in self.unwanted or self.forgotten(session):
            return True
        entry = self.world.entry(entry) if entry else None
        return entry is not None and entry.deleted_at is not None

    def settings_of(self, session):
        """(whether its sound is None, whether its text is), by what the
        person did."""
        sound = text = False
        memory = self.world.memory(session)
        if session in self.fixed:
            sound, text = self.fixed[session]
        elif memory is not None and memory.recovered_from is not None \
                and not self.forgotten(memory.recovered_from):
            # Not taken up yet: what holds for the recording it came from
            # holds for it, as long as Loore remembers that one.
            first = memory.recovered_from
            sound, text = self.settings_of(first)
            entry = self.world.entry(self._entry(first))
            if entry is not None and entry.ai_usage == "none":
                sound = text = True
        return sound, text or session in self.none_chosen

    def waits(self, session):
        """Whether the recording waits for the person."""
        memory = self.world.memory(session)
        return (memory is not None and memory.recovered_from is not None
                and memory.stretches == memory.own_from
                and self.world.draft(session).streaming_status == "recording"
                and self.is_over(memory.recovered_from))

    def words_no_model_may_have(self):
        words = set()
        for session in self.world.drafts():
            waits, (sound, text) = self.waits(session), self.settings_of(
                session)
            allowed = self.world.allowed(session)
            assert (allowed.held, allowed.text, allowed.ai_usage == "none") \
                == (waits, not waits and not sound, text), session
            if waits or sound:
                words |= set(self.world.folder(session))
        return words

    def lose_task(self):
        """The worker goes away with a batch, or with what finishes a
        recording."""
        tasks = [i for i, (task, _k, _i) in enumerate(self.world.queue)
                 if task.name in ("transcribe_chunk_batch",
                                  "finalize_draft_streaming")]
        if not self.trouble or not tasks:
            return False
        self.world.lose_task(self.rng.choice(tasks))

    def time_goes_by(self):
        self._pass_time(**self.rng.choice([
            {"seconds": 20}, {"seconds": 50}, {"seconds": 50},
            {"minutes": 2}, {"minutes": 4}, {"minutes": 16}, {"hours": 4},
            {"days": 1}, {"days": 8}, {"days": 46}]))

    def _pass_time(self, **delta):
        """With the look for stopped recordings that nobody finishes,
        which is taken every minute (A.249)."""
        self.world.pass_time(**delta)
        self.world.tasks.finish_lost_recordings()

    def clean_up(self):
        settings = {s: self.settings_of(s) for s in self.world.drafts()}
        self.world.clean_up()
        for session in settings:
            memory = self.world.memory(session)
            if memory is not None and memory.recovered_from is not None \
                    and self.forgotten(memory.recovered_from):
                # What it followed is forgotten: from here on what held then.
                self.fixed.setdefault(session, settings[session])

    def month(self):
        self.capped = not self.capped
        self.world.set_capped(self.capped)

    def change_entry(self):
        """The person sets a sent entry to None, or deletes it."""
        from datetime import datetime
        if not self.sent:
            return False
        node = self.rng.choice(sorted(self.sent))
        values = self.rng.choice([{"ai_usage": "none"},
                                  {"deleted_at": datetime.utcnow()}])
        with self.world.app.app_context():
            Node.query.filter_by(id=node).update(values)
            db.session.commit()

    WEIGHTS = {
        "loses_connection": 5, "has_connection_again": 3,
        "start": 6, "speak": 16, "send": 14, "send_all": 6,
        "send_unheard": 4, "send_out_of_order": 3,
        "send_while_something_happens": 8, "pause": 3, "still_paused": 3,
        "resume": 3, "stop": 5, "closed_and_opened": 4, "continue_one": 6,
        "discard_one": 1, "open_form": 5, "look_into_form": 8,
        "send_form": 6, "typed_instead": 2, "work": 12, "lose_task": 2,
        "time_goes_by": 9, "clean_up": 2, "month": 1, "change_entry": 4,
        "write_on": 2, "choose_none": 1,
    }
    # In two runs of five: a phone without a connection, a form that takes
    # what it left behind, and a person who changes their mind about it.
    TAKEN_ELSEWHERE = (
        "loses_connection", "open_form", "look_into_form", "send_form",
        "typed_instead", "change_entry", "write_on", "choose_none", "work")

    def step(self):
        for _ in range(50):
            name, = self.rng.choices(list(self.weights),
                                     list(self.weights.values()))
            self.log.append(name)
            if getattr(self, name)() is not False:
                return
            self.log.pop()

    # ── the end ──

    def everything_arrives(self):
        self.trouble = False
        self.capped = False
        self.world.set_capped(False)
        for device in self.devices:
            device.online = True
            for _ in range(3):
                answers = device.send()
                if device.rec is not None and (
                        device.stop() is not None or device.rec.state
                        in ("continued_elsewhere", "ended")):
                    device.rec = None
            # With too many recordings open the rest waits on the device
            # until the person has taken one up (check() asks again).
            assert not device.knows or device.queue == [] \
                or answers[-1].get_json()["code"] == "too_many_recordings", (
                    device.key, device.queue)
        for _ in range(12):
            self.work_off()
            self._pass_time(minutes=16)
            if not self.world.queue:
                break
        assert self.world.queue == []

    def work_off(self):
        idle = 0
        while self.world.queue and idle < 2 * len(self.world.queue):
            waits = self.world.queue[0][0].name == "finalize_draft_streaming"
            before = len(self.world.queue)
            self.one_task()
            idle = idle + 1 if waits and len(self.world.queue) == before \
                else 0

    def every_text_is_asked_for(self):
        """A form asks for the text of whatever is open."""
        self.world.pass_time(minutes=4)
        for session in self.world.drafts():
            if self.world.draft(session).streaming_status != "recording" \
                    or not self.world.rows(session):
                continue
            waits, none = self.waits(session), self.settings_of(session)[0]
            queued = len(self.world.queue)
            answer = self.world.client.post(
                f"/api/drafts/streaming/{session}/transcribe-remaining")
            assert (answer.status_code == 409) == waits, answer.get_json()
            assert not (waits or none) or len(self.world.queue) == queued
        self.work_off()

    def everything_is_taken_up(self):
        """The person goes on with each recording in Voice's list."""
        page = self.devices[1]
        for _ in range(200):
            listed = self.world.interrupted(page.key)
            open_ = {s for s in self.world.drafts()
                     if self.world.draft(s).streaming_status == "recording"
                     and self.world.rows(s)}
            assert {e["session_id"] for e in listed} == open_
            for entry in listed:
                memory = self.world.memory(entry["session_id"])
                late = memory is not None and memory.recovered_from is not None
                assert entry.get("recovered", False) == late
                assert bool(entry.get("note")) == late
            if not listed:
                return
            entry = listed[0]
            assert page.claim(entry["session_id"], take_over=True,
                              label=entry["label"]).status_code == 200
            assert page.stop().status_code == 202
            self.everything_arrives()
        raise AssertionError("the list never got empty")

    # ── what must hold ──

    def check(self):
        folders = self.world.folders()
        where = {}
        for folder, words in folders.items():
            for word in words:
                assert word not in where, (word, where[word], folder)
                where[word] = folder
            assert words == sorted(words, key=lambda w: self.said[w]), folder
        for device in self.devices:
            assert device.lost == [], (device.key, device.lost)
            waiting = {p.word for p in device.queue}
            assert not device.knows or not waiting
        still_there = {p.word for d in self.devices for p in d.queue}
        missing = (set(self.said) - set(where) - self.thrown_away
                   - still_there)
        assert missing == set()
        # A yes is a yes.
        assert not (self.taken - set(where) - self.thrown_away)
        self.check_entries(folders)
        self.check_texts()
        self.check_unread()
        self.check_files()
        assert [f for f in self.world.failed_tasks
                if not isinstance(f[1], ProviderDown)] == []

    def check_entries(self, folders):
        entries = self.world.entries()
        for node, (text, audio) in self.sent.items():
            assert entries[node] == text
            assert folders.get(f"nodes/{self.world.user_id}/{node}",
                               []) == audio
            if audio:
                assert set(_WORD.findall(text)) <= set(audio)

    def check_texts(self):
        """The text of each finished recording has its words in the order of
        its audio; those missing are of pieces that failed."""
        folders, entries = self.world.folders(), self.world.entries()
        for session in self.world.drafts():
            draft = self.world.draft(session)
            assert draft.streaming_status == "completed" \
                or not self.world.rows(session), session
            if draft.streaming_status != "completed" \
                    or self.settings_of(session)[0]:
                continue
            rows = self.world.rows(session)
            memory = self.world.memory(session)
            if memory is not None and memory.node_id is not None:
                # A Voice turn: the server made it an entry.
                audio = folders.get(
                    f"nodes/{self.world.user_id}/{memory.node_id}", [])
                assert _WORD.findall(entries[memory.node_id]) == [
                    w for w in audio
                    if rows[self.said[w][1]] == "completed"], session
            else:
                audio = self.world.folder(session)
            expected = [w for w in audio
                        if rows[self.said[w][1]] == "completed"]
            assert _WORD.findall(draft.text or "") == expected, session
            assert set(rows.values()) <= {"completed", "failed"}, rows

    def check_unread(self):
        """What could not be read lacks the first piece of its stream."""
        from backend.utils.recording_limits import NOT_READ_TEXT
        from backend.utils.recording_pieces import stretch_of
        with self.world.app.app_context():
            opened = {(p.stored_in, p.chunk_index)
                      for p in StreamingPiece.query.filter(
                          StreamingPiece.header.isnot(None))}
            for row in NodeTranscriptChunk.query.filter_by(
                    error=NOT_READ_TEXT):
                assert not [n for session, n in opened
                            if session == row.session_id
                            and n <= row.chunk_index and stretch_of(n)
                            == stretch_of(row.chunk_index)], (
                    row.session_id, row.chunk_index)

    def check_files(self):
        left = [p.name for p in self.world.root.rglob("upload-*")]
        assert left == []
        with self.world.app.app_context():
            for piece in StreamingPiece.query.all():
                if Draft.query.filter_by(
                        session_id=piece.stored_in).count():
                    assert NodeTranscriptChunk.query.filter_by(
                        session_id=piece.stored_in,
                        chunk_index=piece.chunk_index).count() == 1


@pytest.mark.parametrize("seed", _seeds())
def test_nothing_said_is_lost(seed, tmp_path, monkeypatch):
    world = World(tmp_path, monkeypatch)
    run = Run(world, seed)
    if run.rng.random() < 0.3:
        from backend.utils import recording_limits
        monkeypatch.setattr(recording_limits, "MOST_STREAMING_CHUNKS", 7)
        monkeypatch.setattr(recording_limits, "CHUNKS_AFTER_FULL", 2)
        # What is so small soon is more recordings than may be open at once.
        monkeypatch.setattr(recording_limits, "MAX_OPEN_RECORDINGS", 1000)
    if run.rng.random() < 0.5:
        # Batches of three, so that text is made while recording.
        from backend.utils import recording_limits
        monkeypatch.setattr(recording_limits, "BATCH_CHUNKS", 3)
    try:
        for _ in range(STEPS):
            run.step()
        run.log.append("— the end —")
        run.everything_arrives()
        run.every_text_is_asked_for()
        run.everything_is_taken_up()
        run.check()
    except BaseException:
        print(f"seed {seed}: " + " ".join(run.log))
        raise
