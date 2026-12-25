"""No spoken word is lost when a recording is touched from two places, or
when the server has already closed it (A.247; #769, #752, #987).

Each test is one case of the contract, played with the real routes and tasks
by devices from recording_world.py. What the cases have in common is checked
at random in test_recordings_kept_random.py; the seeds it found something
with are at the end there.
"""
import hashlib
import io
import os
import re
import shutil
import time
import uuid

import pytest

from backend.tests.recording_world import (
    Device, Form, Piece, World, db, head, piece_bytes,
)
from backend.models import (
    Draft, Node, NodeTranscriptChunk, StreamingPiece, StreamingRecording, User,
)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


@pytest.fixture
def phone(world):
    return Device(world, "phone-key-0001")


@pytest.fixture
def laptop(world):
    return Device(world, "laptop-key-0002")


@pytest.fixture
def old_phone(world):
    """An app installed before A.247."""
    return Device(world, "old-phone-key-0003", knows=False)


def _finished(world, session):
    """The recording's text once the worker has done its work."""
    world.work_off()
    draft = world.draft(session)
    assert draft.streaming_status == "completed", draft
    return draft.text


def _words(text):
    return [w for w in text.split() if w.startswith("w")]


# ── #769: two devices record into one recording ─────────────────────────

class TestTwoDevices:
    def test_the_late_piece_is_in_its_own_place(self, world, phone, laptop):
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        phone.say("w3")             # not sent: the phone lost its connection
        world.pass_time(minutes=1)
        session = phone.rec.session

        assert laptop.claim(session).status_code == 200
        laptop.say("w4", "w5")
        laptop.send()
        answer = phone.send()[0]    # hours later

        assert answer.status_code == 202
        assert answer.get_json()["recording"] == "continued_elsewhere"
        assert answer.get_json()["session_id"] == session
        assert phone.told == [
            "This recording was continued in another tab or on another "
            "device, so recording stopped here. What you said here is part "
            "of it."]
        assert laptop.stop().status_code == 202
        assert _words(_finished(world, session)) == [
            "w1", "w2", "w3", "w4", "w5"]
        assert world.folder(session) == ["w1", "w2", "w3", "w4", "w5"]

    def test_a_piece_that_comes_after_its_neighbours_became_text(
            self, world, phone, laptop):
        # 25 pieces of the laptop's are text already when the phone's comes.
        phone.start()
        phone.say("wa", "wb")
        phone.send_one()
        world.pass_time(minutes=1)
        session = phone.rec.session
        laptop.claim(session)
        laptop.say(*[f"w{n}" for n in range(25)])
        laptop.send()
        world.work_off()
        phone.send()
        laptop.stop()
        assert _words(_finished(world, session)) == [
            "wa", "wb"] + [f"w{n}" for n in range(25)]

    @pytest.mark.parametrize("batches", [1, 2])
    def test_a_piece_left_behind_inside_a_batch_that_is_text(
            self, world, phone, batches):
        # One upload hangs while its neighbours arrive and become text.
        words = [f"w{n}" for n in range(21 * batches)]
        phone.start()
        phone.say(*words)
        late = phone.queue.pop(4)
        phone.send()
        world.work_off()
        session = phone.rec.session
        assert _words(world.draft(session).text) == [
            w for w in words[:20 * batches + 1] if w != "w4"]
        phone.queue.append(late)
        phone.stop()
        assert _words(_finished(world, session)) == words
        assert world.folder(session) == words
        assert sorted(world.heard) == sorted(words)

    def test_an_installed_app_loses_nothing_either(self, world, old_phone,
                                                   laptop):
        old_phone.start()
        old_phone.say("w1", "w2")
        old_phone.send_one()
        world.pass_time(minutes=1)
        session = old_phone.rec.session
        laptop.claim(session)
        laptop.say("w3")
        laptop.send()
        old_phone.send()
        assert old_phone.lost == []
        # It is told at its Stop, and nothing of the recording changes.
        assert old_phone.stop().get_json()["code"] == "session_taken_over"
        laptop.stop()
        assert _words(_finished(world, session)) == ["w1", "w2", "w3"]

    def test_three_stretches_in_the_order_they_were_begun(
            self, world, phone, laptop):
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        world.pass_time(minutes=1)
        laptop.claim(session)
        laptop.say("w2", "w3")
        laptop.send_one()
        world.pass_time(minutes=1)
        phone.claim(session)        # back at the phone
        phone.say("w4")
        phone.send()
        laptop.send()               # w3
        phone.stop()
        assert _words(_finished(world, session)) == ["w1", "w2", "w3", "w4"]


# ── The same audio, and other audio under the same number ───────────────

class TestTheSameAudio:
    def test_a_lost_answer_stores_it_once(self, world, phone):
        phone.start()
        phone.say("w1")
        first = phone.send_one(lost_answer=True)
        again = phone.send_one()
        assert (first.status_code, again.status_code) == (202, 200)
        assert again.get_json()["sha256"] == first.get_json()["sha256"]
        assert phone.queue == []
        assert world.folder(phone.rec.session) == ["w1"]

    def test_other_audio_under_a_number_gets_its_own_recording(
            self, world, phone, laptop):
        # Two devices with the same numbers: how recordings were numbered
        # before (#769's report).
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        session = phone.rec.session
        other = piece_bytes(9, 1, "other")
        answer = laptop.http.post(
            f"/api/drafts/streaming/{session}/audio-chunk", data={
                "chunk": (io.BytesIO(other), "c.webm"), "chunk_index": "1",
                "mime_type": "audio/webm", "device_key": laptop.key},
            content_type="multipart/form-data")
        assert answer.status_code == 202
        own = answer.get_json()["session_id"]
        assert own != session
        assert world.folder(session) == ["w1", "w2"]
        assert world.folder(own) == ["other"]

    def test_a_piece_stored_before_digests_were_kept(self, world, phone):
        # A recording that was running when this version was deployed: its
        # pieces have no digest, their files are there to compare with.
        phone.start()
        phone.say("w1", "w2")
        first, second = phone.queue
        phone.send()
        session = phone.rec.session
        with world.app.app_context():
            StreamingPiece.query.delete()
            StreamingRecording.query.delete()
            db.session.commit()
        same = phone.post(first)
        assert same.status_code == 200
        assert same.get_json()["sha256"] == hashlib.sha256(
            first.data).hexdigest()
        second.data = piece_bytes(1, 1, "other")
        other = phone.post(second)
        assert other.status_code == 202
        assert other.get_json()["session_id"] != session
        assert world.folder(session) == ["w1", "w2"]

    def test_damaged_on_the_way(self, world, phone):
        phone.start()
        phone.say("w1")
        answer = phone.post(phone.queue[0], sha256="0" * 64)
        assert answer.status_code == 400
        assert answer.get_json()["code"] == "digest_mismatch"
        assert world.rows(phone.rec.session) == {}

    def test_two_copies_at_the_same_moment(self, world, phone):
        # #88, #371: a hidden page sends a piece twice at once.
        phone.start()
        phone.say("w1")
        piece = phone.queue[0]
        inner = []

        def second_copy():
            world.between = None
            inner.append(phone.post(piece))
        world.between = second_copy
        outer = phone.post(piece)
        assert inner[0].status_code == 202
        assert outer.status_code == 200
        assert world.rows(phone.rec.session) == {0: "stored"}
        assert world.folder(phone.rec.session) == ["w1"]

    def test_its_copy_went_beside_the_recording_meanwhile(
            self, world, phone, monkeypatch):
        # One copy waits at the last step; then the recording ends, and the
        # other copy gets a recording of its own. That one stays.
        phone.start()
        phone.say("w1", "w2")
        phone.send_one()
        session = phone.rec.session
        piece, inner = phone.queue[0], []
        real = world.routes._staged_size_error

        def last_step(*args):
            if not inner:
                inner.append(None)
                assert Device(world, "other").discard(
                    session).status_code == 409     # somebody speaks
                with world.app.app_context():
                    world.tasks.Draft.query.filter_by(
                        session_id=session).update(
                        {"streaming_status": "completed"})
                    db.session.commit()
                inner[0] = phone.post(piece)
            return real(*args)
        monkeypatch.setattr(world.routes, "_staged_size_error", last_step)
        outer = phone.post(piece)
        assert inner[0].status_code == 202
        assert outer.status_code == 200
        own = inner[0].get_json()["session_id"]
        assert outer.get_json()["session_id"] == own != session
        assert world.folder(session) == ["w1"] and world.folder(own) == ["w2"]

    def test_a_piece_whose_text_failed_is_taken_once_more(
            self, world, phone, monkeypatch):
        phone.start()
        phone.say("w1")
        phone.send_one(lost_answer=True)
        session = phone.rec.session
        with world.app.app_context():
            world.tasks.NodeTranscriptChunk.query.update(
                {"status": "failed", "error": "x"})
            db.session.commit()
        again = phone.send_one()
        assert again.status_code == 202
        assert world.rows(session) == {0: "stored"}
        assert world.folder(session) == ["w1"]
        # Other audio under its number still gets a place of its own.
        with world.app.app_context():
            world.tasks.NodeTranscriptChunk.query.update(
                {"status": "failed", "error": "x"})
            db.session.commit()
        phone.say("w2")
        other = phone.queue[0]
        other.number = 0
        other.data = piece_bytes(8, 0, "other")
        assert phone.post(other).get_json()["session_id"] != session
        assert world.folder(session) == ["w1"]


# ── #752: a paused recording ────────────────────────────────────────────

class TestPaused:
    def test_a_pause_of_twenty_minutes_stays_the_phones(
            self, world, phone, laptop):
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        phone.pause()
        for _ in range(20):
            world.pass_time(minutes=1)
            body = phone.alive().get_json()
            assert body == {"recording": "open", "valid_for": 180,
                            "again_in": 60}
        form = Form(world)
        body = form.open()
        assert "session_id" not in body
        # The person decides, not the clock: it is named, and may be taken
        # over by hand.
        assert body["live_elsewhere"]["session_id"] == session
        assert world.interrupted() == []    # an installed app's list
        listed = world.interrupted(laptop.key)
        assert [r["live_elsewhere"] for r in listed] == [True]
        assert "live_elsewhere" not in world.interrupted(phone.key)[0]

        phone.resume()
        phone.say("w2")
        phone.send()
        assert phone.stop().status_code == 202
        assert _words(_finished(world, session)) == ["w1", "w2"]

    def test_a_phone_in_the_pocket(self, world, phone, laptop):
        # The app is suspended as soon as the screen is off: it says so
        # once, and asks nothing more.
        phone.start()
        phone.say("w1")
        phone.send()
        phone.pause()
        body = phone.alive(asleep=True).get_json()
        assert body["recording"] == "open"
        assert 3 * 3600 - 5 <= body["valid_for"] <= 3 * 3600
        world.pass_time(hours=2)
        form = Form(world)
        assert "session_id" not in form.open()
        assert form.elsewhere["session_id"] == phone.rec.session
        # Awake again, it asks as before.
        assert phone.resume().get_json()["valid_for"] == 180
        phone.say("w2")
        phone.send()
        # Never for longer than three hours after the last audio.
        phone.alive(asleep=True)
        world.pass_time(hours=3, minutes=1)
        assert Form(world).open()["session_id"] == phone.rec.session

    def test_two_missed_words_are_not_the_end(self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        phone.pause()
        world.pass_time(seconds=170)
        assert Form(world).open().get("session_id") is None
        world.pass_time(seconds=20)
        assert Form(world).open()["session_id"] == phone.rec.session

    def test_taken_over_by_hand(self, world, phone, laptop):
        phone.start()
        phone.say("w1")
        phone.send()
        phone.pause()
        session = phone.rec.session
        # Recording a moment ago: only a word that means it takes it over.
        refused = laptop.claim(session)
        assert refused.status_code == 409
        assert refused.get_json()["code"] == "session_live"
        assert laptop.claim(session, take_over=True).status_code == 200
        body = phone.resume().get_json()
        assert body["recording"] == "continued_elsewhere"
        assert body["again_in"] is None
        assert "continued in another tab" in body["message"]
        # What the phone said into the wind is part of it.
        phone.say("w2")
        phone.send()
        laptop.say("w3")
        laptop.stop()
        assert _words(_finished(world, session)) == ["w1", "w2", "w3"]

    def test_paused_a_minute_ago_gives_way_to_continue(
            self, world, phone, laptop):
        # As before there was a word of life: pause on the phone, go on at
        # the laptop.
        phone.start()
        phone.say("w1")
        phone.send()
        phone.pause()
        world.pass_time(minutes=1)
        phone.alive()
        assert laptop.claim(phone.rec.session).status_code == 200

    def test_a_forgotten_one_is_offered_the_same_day(self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        phone.pause()
        for _ in range(181):
            world.pass_time(minutes=1)
            last = phone.alive().get_json()
        assert last["again_in"] is None and last["valid_for"] == 0
        world.pass_time(minutes=4)
        assert [r["session_id"] for r in world.interrupted()] == [
            phone.rec.session]
        # Resume makes it the phone's again.
        assert phone.resume().get_json()["valid_for"] == 180
        assert world.interrupted() == []

    def test_a_form_took_it_then_resume(self, world, old_phone):
        # The issue: an installed phone, paused for longer than 45 seconds.
        old_phone.start()
        old_phone.say("w1")
        old_phone.send()
        session = old_phone.rec.session
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        world.work_off()
        assert form.poll()["content"] == "w1"

        old_phone.say("w2", "w3")
        old_phone.send()
        answer = old_phone.stop()

        assert old_phone.lost == []
        assert answer.get_json()["code"] == "session_ended"
        # Nothing was added to the text the form shows ...
        assert world.draft(session).text == "w1"
        # ... and what was said after the pause waits to be taken up.
        world.pass_time(minutes=1)
        listed = world.interrupted()
        assert [(r["recovered"], r["chunk_count"]) for r in listed] == [
            (True, 2)]
        assert listed[0]["note"] == (
            "This part of a recording reached Loore after it had ended.")

    def test_a_laptop_that_was_closed_for_a_minute(self, world, laptop):
        # All its pieces are text; the page asks first of all, before it is
        # heard of again.
        laptop.start()
        laptop.say(*[f"w{n}" for n in range(20)])
        laptop.send()
        world.work_off()
        world.pass_time(minutes=1)
        session = laptop.rec.session
        url = f"/api/drafts/streaming/{session}/status"
        body = world.client.get(
            f"{url}?recording=1&device_key={laptop.key}").get_json()
        assert body["streaming_status"] == "recording"
        # A form that takes what was left behind ends it, as before.
        assert world.client.get(url).get_json()[
            "streaming_status"] == "completed"

    def test_a_piece_that_comes_while_a_form_makes_the_text(
            self, world, phone):
        # The form has asked for the text of what was there; it waits for
        # one text, not for five minutes.
        phone.start()
        phone.say("w1", "w2")
        phone.send_one()
        session = phone.rec.session
        phone.release(session)
        form = Form(world)
        form.open()
        phone.send()
        world.work_off()
        assert form.poll()["streaming_status"] == "completed"
        assert _words(form.text) == ["w1", "w2"]

    def test_what_was_on_its_way_comes_into_the_form(self, world, phone):
        # A phone without a connection; a form elsewhere takes what is
        # there. While its text is made the phone sends the rest, which is
        # no reason to let go of it.
        phone.start()
        phone.say("w1", "w2", "w3")
        phone.send_one()
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        for text in (["w1", "w2"], ["w1", "w2", "w3"]):
            phone.send_one()
            world.work_off()
            body = form.poll()
            assert (body["live"], body["streaming_status"]) == (
                False, "recording")
            assert body["content"].split() == text
        world.pass_time(minutes=1)
        assert form.poll()["streaming_status"] == "completed"
        assert form.text.split() == ["w1", "w2", "w3"]
        assert world.drafts() == [form.session]

    @pytest.mark.parametrize("how", ["resume", "claim"])
    def test_somebody_records_again_while_a_form_waits(
            self, world, phone, laptop, how):
        phone.start()
        phone.say(*[f"w{n}" for n in range(1, 4)])
        phone.send()
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        if how == "resume":
            assert phone.alive(resumed=True).status_code == 200
        else:
            assert laptop.claim(form.session).status_code == 200
        assert form.poll()["live"] is True

    def test_an_installed_app_records_again_while_a_form_waits(
            self, world, old_phone):
        # It tells nobody; its pieces come as fast as somebody speaks.
        old_phone.start()
        old_phone.say("w1")
        old_phone.send()
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        live = []
        for word in ("w2", "w3"):
            world.pass_time(seconds=15)
            old_phone.say(word)
            old_phone.send()
            live.append(form.poll()["live"])
        # One piece alone may have been on its way.
        assert live == [False, True]
        assert old_phone.stop().status_code == 202
        assert _words(_finished(world, form.session)) == ["w1", "w2", "w3"]

    def test_pieces_that_come_after_the_form_was_left(self, world, phone):
        # Nobody waits any more: they are kept until they are asked for.
        phone.start()
        phone.say("w1", "w2")
        phone.send_one()
        phone.release(phone.rec.session)
        Form(world).open()
        world.pass_time(minutes=20)
        phone.send()
        assert world.sent_tasks == ["transcribe_chunk_batch"]
        # Nor while somebody goes on recording.
        assert Form(world).open()["has_stored_chunks"]
        phone.claim(phone.rec.session)
        phone.say("w3")
        phone.send()
        assert world.sent_tasks == ["transcribe_chunk_batch"] * 2

    def test_a_form_that_was_left_too_early(self, world, laptop):
        # Recover was pressed, the page left, and opened again before the
        # text was there: it is asked for once more. What is there already
        # (a batch) doesn't come into the form as if it were all.
        words = [f"w{n}" for n in range(22)]
        laptop.start()
        laptop.say(*words)
        laptop.send()
        laptop.release(laptop.rec.session)
        Form(world).open()
        world.work()                    # the first batch, not the rest
        again = Form(world)
        body = again.open()
        assert (body["has_stored_chunks"], body["content"] != "") == (
            True, True)
        world.work_off()
        assert again.poll()["streaming_status"] == "completed"
        assert _words(again.text) == words
        assert sorted(world.heard) == sorted(words)

    def test_all_of_it_was_text_when_it_was_left(self, world, laptop):
        # Nobody ended it: the form that takes its text ends it, the entry
        # has the audio, and it is not offered again.
        words = [f"w{n}" for n in range(20)]
        laptop.start()
        laptop.say(*words)
        laptop.send()
        world.work_off()
        laptop.release(laptop.rec.session)
        form = Form(world)
        assert form.open()["has_stored_chunks"]
        assert form.poll()["streaming_status"] == "completed"
        entry = form.send().get_json()["id"]
        assert _words(world.entries()[entry]) == words
        assert world.folders() == {
            f"nodes/{world.user_id}/{entry}": words}
        assert world.client.get("/api/drafts/").status_code == 404

    def test_the_forms_text_says_which_audio_has_none(self, world, phone):
        phone.start()
        phone.say("w1", "w2", "w3")
        phone.queue.pop(1)              # never came
        phone.send()
        phone.release(phone.rec.session)
        form = Form(world)
        form.open()
        world.work_off()
        form.poll()
        assert _words(form.text) == ["w1", "w3"]
        assert form.text.endswith(
            "*Note: Part of this recording did not reach Loore, so its text "
            "is missing here.*")

    def test_one_whose_last_job_failed_is_sent_with_its_audio(
            self, world, phone):
        phone.start()
        phone.say("w1", "w2")
        phone.stop()
        phone.send()
        world.work_off()
        with world.app.app_context():
            Draft.query.update({"streaming_status": "failed"})
            db.session.commit()
        form = Form(world)
        form.open()
        assert _words(form.text) == ["w1", "w2"]
        entry = form.send().get_json()["id"]
        assert world.folders() == {
            f"nodes/{world.user_id}/{entry}": ["w1", "w2"]}

    def test_a_form_with_ai_usage_none_gets_the_audio(self, world, phone):
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        phone.release(phone.rec.session)
        with world.app.app_context():
            db.session.get(User, world.user_id).default_ai_usage = "none"
            db.session.commit()
        form = Form(world)
        form.open()
        world.work_off()
        assert form.poll()["streaming_status"] == "completed"
        assert form.text == (
            "*Note: This recording was not turned into text, because AI "
            "usage is set to None. Its audio is saved.*")
        entry = form.send().get_json()["id"]
        assert world.folders() == {
            f"nodes/{world.user_id}/{entry}": ["w1", "w2"]}
        assert world.heard == []

    def test_alive_does_not_bring_back_a_released_recording(
            self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        phone.release(phone.rec.session)
        assert phone.alive().get_json()["valid_for"] == 0
        assert len(world.interrupted()) == 1

    def test_alive_of_a_recording_nobody_knows(self, world, phone):
        answer = phone.alive(session=str(uuid.uuid4()))
        assert answer.status_code == 404
        assert answer.get_json()["code"] == "session_unknown"


# ── #987: the recording is gone when a piece comes ──────────────────────

def _left_with_one_unsent(world, device, label=None, **start):
    """Two pieces, one of them not sent; the device is offline for a
    minute. The recording."""
    device.start(label=label, **start)
    device.say("w1", "w2")
    device.send_one()
    world.pass_time(minutes=1)
    return device.rec.session


def _saved_by_a_form(world):
    form = Form(world)
    form.open()
    world.work_off()
    form.poll()
    return form.send().get_json()["id"]


def _in_use(world, session):
    """Whether the clean-up of files (utils/audio_sweep) leaves the
    recording's, however old they are."""
    from backend.utils.audio_sweep import _sessions_in_use
    with world.app.app_context():
        return _sessions_in_use({session}, None) == {session}


class TestGone:
    def test_sent_elsewhere(self, world, phone):
        session = _left_with_one_unsent(world, phone)
        entry = _saved_by_a_form(world)
        before = world.entries()

        answer = phone.send_one()

        assert answer.status_code == 202
        body = answer.get_json()
        assert body["session_id"] != session
        assert body["recording"] == "ended"
        assert phone.told == [
            "Part of this recording reached Loore after it had ended, so it "
            "is kept as a draft of its own: open Voice to continue or "
            "discard it."]
        # The entry that was sent stays as it was sent.
        assert world.entries() == before
        assert world.folders()[f"nodes/{world.user_id}/{entry}"] == ["w1"]
        assert world.folder(body["session_id"]) == ["w2"]
        # The phone sends no more of it, so the draft is offered at once.
        phone.release(body["session_id"])
        listed = world.interrupted()
        assert listed[0]["session_id"] == body["session_id"]
        assert listed[0]["recovered"] is True

    def test_an_installed_app_sends_beside_the_late_part(self, world, phone):
        # The late part became text for a form that was closed then. What an
        # app sends that was open beside it, and deletes then, is not that
        # text.
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        own = phone.send_one().get_json()["session_id"]
        phone.release(own)
        form = Form(world, key="form-closed")
        assert form.open()["session_id"] == own
        world.work_off()
        assert form.poll()["streaming_status"] == "completed"
        assert Form(world).discard_text().status_code == 404
        assert _words(world.draft(own).text) == ["w2"]

    def test_the_part_that_came_late_becomes_text(self, world, phone,
                                                  laptop):
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        phone.say("w3")
        phone.send()
        world.pass_time(minutes=1)
        own = world.interrupted()[0]
        assert own["chunk_count"] == 2
        laptop.claim(own["session_id"])
        laptop.say("w4")
        laptop.stop()
        # Pieces cut from the first recording's stream, without its header
        # among them, can be read all the same.
        assert _words(_finished(world, own["session_id"])) == [
            "w2", "w3", "w4"]
        assert world.failed_tasks == []

    def test_discarded_elsewhere(self, world, phone, laptop):
        phone.start()
        phone.say(*[f"w{n}" for n in range(24)])
        held = phone.queue[0]
        phone.send_one()
        world.pass_time(minutes=1)
        session = phone.rec.session
        assert laptop.discard(session).status_code == 200
        assert world.folders() == {}

        # A piece it had already: nothing new.
        assert phone.post(held).status_code == 200
        assert world.drafts() == []

        phone.send()
        own, = world.drafts()
        assert phone.told == [
            "You discarded this recording elsewhere. This part hadn't "
            "reached Loore then, so it is kept as a draft: open Voice to "
            "continue or discard it."]
        # It goes to nobody before the person takes it up: no transcription,
        # though there are more than 20 pieces, and no form shows it.
        world.pass_time(minutes=1)
        assert Form(world).open() == {"error": "No draft found"}
        refused = world.client.post(
            f"/api/drafts/streaming/{own}/transcribe-remaining")
        assert refused.status_code == 409
        assert refused.get_json()["code"] == "recording_held"
        assert world.queue == [] and world.heard == []
        listed = world.interrupted()
        assert listed[0]["note"] == (
            "You discarded this recording elsewhere. This part hadn't "
            "reached Loore then.")

        # Taken up, it is a recording like any other ...
        assert laptop.claim(own).status_code == 200
        laptop.stop()
        assert _words(_finished(world, own)) == [
            f"w{n}" for n in range(1, 24)]
        # ... and one press discards it.
        assert laptop.discard(own).status_code == 200
        assert world.drafts() == [] and world.folders() == {}

    @pytest.mark.parametrize("what,how,word,held", [
        ("sent", "saved", "Part of this recording reached", False),
        ("changed since it was sent", "saved",
         "Part of this recording reached", False),
        ("the text discarded", "deleted",
         "Part of this recording reached", True),
        ("changed, discarded elsewhere", "discarded",
         "You discarded this recording elsewhere", True)])
    def test_ended_by_a_form_that_names_itself(
            self, world, phone, laptop, what, how, word, held):
        """Its end is written down also when the recording's draft doesn't
        go through the session (utils/draft_forms), or stays as a typed
        one."""
        session = _left_with_one_unsent(world, phone, label="Voice",
                                        ai_usage="train")
        form = Form(world, key="form-1")
        form.open()
        world.work_off()
        form.poll()
        assert form.write("w1 and typed").status_code == 200
        if what == "sent":
            assert form.send().status_code == 201
        elif what == "changed since it was sent":
            pressed = form.revision
            form.write("w1 and typed. And more.")
            assert form.send("w1 and typed",
                             revision=pressed).status_code == 201
        elif what == "the text discarded":
            assert form.discard_text().status_code == 200
        else:
            assert laptop.discard(session).status_code == 200
        assert world.drafts() == []
        with world.app.app_context():
            assert [d.get_content() for d in Draft.query] == {
                "changed since it was sent": ["w1 and typed. And more."],
                "changed, discarded elsewhere": ["w1 and typed"],
            }.get(what, [])

        memory = world.memory(session)
        assert (memory.ended_how, memory.label, memory.ai_usage) == (
            how, "Voice", "train")
        assert memory.ended_at is not None
        assert (memory.node_id is not None) == (how == "saved")
        answer = phone.send_one()
        assert answer.status_code == 202
        assert phone.told[0].startswith(word)
        own = answer.get_json()["session_id"]
        assert own != session and world.allowed(own).held == held

    def test_discarded_on_the_device_itself(self, world, phone):
        session = _left_with_one_unsent(world, phone)
        assert phone.discard(session).status_code == 200
        answer = phone.send_one()
        assert answer.status_code == 404
        assert answer.get_json()["code"] == "session_discarded"
        assert phone.queue == [] and world.drafts() == []

    def test_a_discarded_text_leaves_its_files_to_nobody(self, world, phone):
        """No draft and no entry has them, and what Loore remembers of the
        recording is enough for what still comes of it."""
        session = _left_with_one_unsent(world, phone)
        held = Piece(session, 0, "w1", piece_bytes(1, 0, "w1"))
        form = Form(world)
        form.open()
        world.work_off()
        assert form.poll()["content"] == "w1"
        assert _in_use(world, session)
        assert form.discard_text().status_code == 200
        assert world.folder(session) == ["w1"]
        assert not _in_use(world, session)
        # A month later a clean-up has taken them.
        world.pass_time(days=31)
        world.clean_up()
        shutil.rmtree(world.root / "drafts" / str(world.user_id) / session)
        with world.app.app_context():
            NodeTranscriptChunk.query.filter_by(session_id=session).delete()
            db.session.commit()

        # A piece it had: nothing new. One it didn't have goes to nobody
        # before the person takes it up, and can be read then.
        assert phone.post(held).status_code == 200
        assert world.drafts() == []
        assert phone.send_one().status_code == 202
        own, = world.drafts()
        assert world.allowed(own).held
        assert phone.claim(own).status_code == 200
        phone.stop()
        assert _words(_finished(world, own)) == ["w2"]

    def test_one_that_never_ended_keeps_its_files(self, world, phone):
        # Its draft went in a bulk deletion: the daily clean-up ends it.
        session = _left_with_one_unsent(world, phone)
        with world.app.app_context():
            Draft.query.delete()
            db.session.commit()
        assert _in_use(world, session)
        world.clean_up()
        assert not _in_use(world, session)

    @pytest.mark.parametrize("step", ["_stored_chunk_size_error",
                                      "stage_encrypted_file"])
    def test_discarded_while_a_piece_is_being_stored(
            self, world, phone, laptop, monkeypatch, step):
        # Its folder goes from under the piece, which then gets a place of
        # its own, as if it had come a moment later.
        phone.start()
        phone.say("w1", "w2")
        phone.send_one()
        session = phone.rec.session
        world.pass_time(minutes=4)

        real, discarded = getattr(world.routes, step), []

        def meanwhile(*args):
            if not discarded:
                discarded.append(laptop.discard(session).status_code)
            return real(*args)
        monkeypatch.setattr(world.routes, step, meanwhile)
        answer = phone.send_one()
        assert discarded == [200] and answer.status_code == 202
        own = answer.get_json()["session_id"]
        assert own != session and world.drafts() == [own]
        assert world.folders() == {
            f"drafts/{world.user_id}/{own}": ["w2"]}

    @pytest.mark.parametrize("step", ["_stored_chunk_size_error",
                                      "stage_encrypted_file"])
    def test_sent_while_a_piece_is_being_stored(
            self, world, phone, monkeypatch, step):
        # The entry gets all the audio that was there, not the piece's
        # half-finished file; the piece gets a place of its own.
        phone.start()
        phone.say("w1", "w2", "w3")
        phone.send_one()
        phone.send_one()
        session = phone.rec.session
        world.pass_time(minutes=4)

        real, sent = getattr(world.routes, step), []

        def meanwhile(*args):
            if not sent:
                sent.append(None)
                sent[0] = _saved_by_a_form(world)
            return real(*args)
        monkeypatch.setattr(world.routes, step, meanwhile)
        answer = phone.send_one()
        own = answer.get_json()["session_id"]
        assert answer.status_code == 202 and own != session
        assert world.folders() == {
            f"nodes/{world.user_id}/{sent[0]}": ["w1", "w2"],
            f"drafts/{world.user_id}/{own}": ["w3"]}
        assert not [f.name for f in world.root.rglob("upload-*")]
        assert not (world.root / "drafts" / str(world.user_id)
                    / session).exists()

    @pytest.mark.parametrize("joined", [False, True])
    def test_files_that_go_while_the_others_move_to_the_entry(
            self, tmp_path, monkeypatch, joined):
        # An upload's file ends, or a worker joins two pieces: everything
        # else is moved all the same, and the joined file too.
        import logging
        from backend.utils import audio_storage
        before, entry = tmp_path / "recording", tmp_path / "entry"
        before.mkdir()
        for n in range(6):
            (before / f"chunk_{n:04d}.webm").write_bytes(b"w%d " % n)
        real, gone = shutil.move, []

        def move(source, target):
            real(source, target)
            if not gone:
                gone.extend(sorted(before.iterdir())[1:3])
                words = b"".join(f.read_bytes() for f in gone)
                for f in gone:
                    f.unlink()
                if joined:
                    (before / "batch_0001-0002.webm").write_bytes(words)
        monkeypatch.setattr(audio_storage.shutil, "move", move)
        audio_storage.move_draft_audio_to_node_dir(
            before, entry, logging.getLogger(__name__))
        lost = b"" if joined else b"".join(
            b"w%d " % int(f.stem.split("_")[1]) for f in gone)
        words = b"".join(sorted(f.read_bytes() for f in entry.iterdir()))
        assert sorted((words + lost).split()) == [
            b"w%d" % n for n in range(6)]
        assert len(gone) == 2 and not before.exists()

    def test_half_finished_uploads_go_after_a_day(self, world, phone):
        # The server was stopped while it took in a piece. Its file goes; a
        # stored piece stays however old it is, and so does an upload that
        # may still be running.
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        folder = (world.root / "drafts" / str(world.user_id)
                  / phone.rec.session)
        for name in ("upload-1.webm", "upload-2.webm.enc", "upload-3.webm"):
            (folder / name).write_bytes(b"half")
        stored = {f.name for f in folder.iterdir()} - {
            "upload-1.webm", "upload-2.webm.enc", "upload-3.webm"}
        for hours, name in [(25, "upload-1.webm"), (25, "upload-2.webm.enc"),
                            (23, "upload-3.webm"),
                            *((24 * 40, name) for name in stored)]:
            then = time.time() - hours * 3600
            os.utime(folder / name, (then, then))
        world.clean_up()
        assert {f.name for f in folder.iterdir()} == {
            *stored, "upload-3.webm"}
        assert {"chunk_0000.webm", "chunk_0001.webm"} <= stored

    def test_a_file_put_into_the_folder_while_it_is_deleted(
            self, world, phone, monkeypatch):
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        folder = world.root / "drafts" / str(world.user_id) / session
        real, put = os.rmdir, []

        def rmdir(*args, **kwargs):
            if not put:
                put.append(folder / "upload-1.webm")
                put[0].write_bytes(b"w2")
            return real(*args, **kwargs)
        monkeypatch.setattr(os, "rmdir", rmdir)
        assert phone.discard(session).status_code == 200
        assert put and not folder.exists() and world.drafts() == []

    def test_no_discard_while_somebody_speaks(self, world, phone, laptop):
        phone.start()
        assert laptop.discard(phone.rec.session).status_code == 200
        phone.start()
        phone.say("w1")
        phone.send()
        answer = laptop.discard(phone.rec.session)
        assert answer.status_code == 409
        assert answer.get_json()["code"] == "session_live"
        assert phone.discard(phone.rec.session).status_code == 200

    def test_removed_as_empty_before_the_first_piece_came(
            self, world, phone, old_phone):
        for device in (phone, old_phone):
            device.start()
            device.say("w1")
        world.pass_time(days=8)
        world.clean_up()
        assert world.drafts() == []
        for device in (phone, old_phone):
            assert device.send_one().status_code == 202
            assert device.queue == []
        assert phone.told == [
            "Part of an earlier recording has now reached Loore. It is kept "
            "as a draft of its own: open Voice to continue or discard it."]
        assert list(world.folders().values()) == [["w1"], ["w1"]]

    def test_forgotten_after_a_month_and_a_half(self, world, phone,
                                                old_phone):
        for device in (phone, old_phone):
            _left_with_one_unsent(world, device)
            _saved_by_a_form(world)
        world.pass_time(days=44)
        world.clean_up()
        with world.app.app_context():
            assert StreamingRecording.query.count() == 2
        world.pass_time(days=2)
        world.clean_up()
        with world.app.app_context():
            assert StreamingRecording.query.count() == 0
        # An app that says who recorded it has a place for it.
        assert phone.send_one().status_code == 202
        own, = world.drafts()
        assert world.draft(own).privacy_level == "private"
        assert world.draft(own).ai_usage == "chat"  # the account's own
        assert world.allowed(own).held
        # An installed one keeps the audio for the app after it.
        answer = old_phone.send_one()
        assert answer.status_code == 404
        assert answer.get_json()["code"] == "session_unknown"
        assert [p.word for p in old_phone.queue] == ["w2"]
        assert old_phone.lost == []

    def test_remembered_as_long_as_its_pieces_still_come(self, world, phone):
        # One comes a day before that, and its answer is lost. Forgotten in
        # between, the recording would get it twice, in two places.
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        phone.say("w3")
        world.pass_time(days=44)
        own = phone.send_one(lost_answer=True).get_json()["session_id"]
        world.pass_time(days=2)
        world.clean_up()
        assert {a.get_json()["session_id"] for a in phone.send()} == {own}
        assert world.drafts() == [own]
        assert world.folder(own) == ["w2", "w3"]
        world.pass_time(days=46)
        world.clean_up()
        with world.app.app_context():
            assert StreamingRecording.query.filter_by(
                recovered_from=None).count() == 0

    def test_what_comes_after_that_can_still_be_read(self, world, phone):
        # Its stream's header came with the first piece, which the entry
        # has. Only the headers are kept, for more than a year.
        session = _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        world.pass_time(days=46)
        world.clean_up()
        assert world.memory(session) is None
        with world.app.app_context():
            piece, = StreamingPiece.query.all()
            assert (piece.session_id, piece.header) == (session, head(1))
        own = phone.send_one().get_json()["session_id"]
        phone.claim(own)
        phone.stop()
        assert _words(_finished(world, own)) == ["w2"]
        world.pass_time(days=360)
        world.clean_up()
        with world.app.app_context():
            assert StreamingPiece.query.filter_by(
                session_id=session).count() == 0

    def test_a_piece_after_its_own_stop(self, world, old_phone):
        # An installed app that stops although a piece did not get through.
        old_phone.start()
        old_phone.say("w1", "w2")
        old_phone.send()
        session = old_phone.rec.session
        old_phone.finalize(total=2)
        old_phone.say("w3")
        assert _words(_finished(world, session)) == ["w1", "w2"]
        assert old_phone.send_one().status_code == 202
        assert old_phone.lost == []
        world.pass_time(minutes=1)
        assert [r["chunk_count"] for r in world.interrupted()] == [1]


# ── Refused for now, or for good ────────────────────────────────────────

class TestLimits:
    def test_a_usage_limit_of_ten_days(self, world, phone):
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        world.set_capped(True)
        for _ in range(10):
            answer = phone.send_one()
            assert answer.status_code == 402
            assert [p.word for p in phone.queue] == ["w2"]
            world.pass_time(days=1)
        assert world.drafts() == []
        world.set_capped(False)
        assert phone.send_one().status_code == 202

    def test_a_running_recording_is_never_stopped_by_it(self, world, phone):
        phone.start()
        phone.say("w1", "w2")
        phone.send_one()
        world.set_capped(True)
        assert phone.send_one().status_code == 202

    def test_past_the_longest_recording(self, world, phone, old_phone,
                                        monkeypatch):
        from backend.utils import recording_limits
        monkeypatch.setattr(recording_limits, "MAX_RECORDED_SECONDS", 45)
        monkeypatch.setattr(recording_limits, "CHUNKS_AFTER_FULL", 1)
        phone.start()
        world.pass_time(minutes=5)
        phone.say("w1", "w2", "w3", "w4", "w5")
        session = phone.rec.session
        states = [a.get_json()["recording"] for a in phone.send()]
        # Told with the piece that fills it; the last words still go in.
        assert states == ["open", "open", "full", "full", "full"]
        assert phone.told == [
            recording_limits.LONGEST_RECORDING_TEXT,
            "This recording has reached the longest Loore takes. What came "
            "after that is kept as a draft of its own: open Voice to "
            "continue or discard it."]
        assert phone.stop().status_code == 202
        assert _words(_finished(world, session)) == ["w1", "w2", "w3", "w4"]
        assert [["w5"]] == [world.folder(s) for s in world.drafts()[1:]]
        # An installed app is told as before, and stops.
        old_phone.start()
        world.pass_time(minutes=1)
        old_phone.say("w1", "w2", "w3", "w4")
        last = old_phone.send()[-1]
        assert last.status_code == 400
        assert last.get_json()["code"] == "chunk_index_out_of_range"

    def test_a_large_number_is_no_reason_to_refuse(self, world, laptop,
                                                   phone):
        # The bound counts pieces; a stretch begins at ten thousand.
        session = _left_with_one_unsent(world, phone)
        laptop.claim(session)
        laptop.say("w3")
        assert laptop.send_one().status_code == 202


# ── Stop ────────────────────────────────────────────────────────────────

class TestStop:
    def test_pressed_twice(self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        rec = phone.rec
        assert phone.finalize().status_code == 202
        assert phone.finalize().status_code == 200
        assert world.sent_tasks == ["finalize_draft_streaming"]
        _finished(world, rec.session)
        assert phone.finalize().status_code == 200

    def test_it_ended_elsewhere(self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        world.pass_time(minutes=1)
        entry = _saved_by_a_form(world)
        answer = phone.finalize()
        assert answer.status_code == 409
        assert answer.get_json()["code"] == "session_ended"
        assert answer.get_json()["node_id"] == entry

    def test_a_total_no_recording_can_have(self, world, phone):
        phone.start()
        for total in (-1, 9999, 10_001, 20_000, True, "3", 2 ** 40):
            assert phone.finalize(total=total).status_code == 400, total
        assert world.draft(phone.rec.session).streaming_status == "recording"

    def test_a_piece_on_its_way_is_waited_for(self, world, old_phone):
        # An installed app stops before its last piece is there.
        old_phone.start()
        old_phone.say("w1", "w2")
        old_phone.send_one()
        session = old_phone.rec.session
        old_phone.finalize(total=2)
        world.work_off()
        assert world.draft(session).streaming_status == "finalizing"
        old_phone.send()
        assert _words(_finished(world, session)) == ["w1", "w2"]

    def test_a_piece_that_never_comes_is_named(self, world, old_phone):
        old_phone.start()
        old_phone.say("w1", "w2", "w3")
        w2 = old_phone.queue.pop(1)
        old_phone.send()
        session = old_phone.rec.session
        old_phone.finalize(total=3)
        world.work_off()
        world.pass_time(minutes=11)
        text = _finished(world, session)
        assert _words(text) == ["w1", "w3"]
        assert "Part of this recording did not reach Loore" in text
        # And when it comes after all, it is kept.
        old_phone.queue.append(w2)
        assert old_phone.send_one().status_code == 202
        assert world.folder(world.drafts()[-1]) == ["w2"]

    def test_which_announced_pieces_are_missing(self, world, phone,
                                                old_phone):
        # The phone left one piece out; the app that went on announces the
        # end of its own part, which is no count of pieces.
        phone.start()
        phone.say("w1", "w2", "w3")
        phone.queue.pop(1)
        phone.send()
        session = phone.rec.session
        world.pass_time(minutes=1)
        old_phone.claim(session)
        old_phone.say("w4", "w5", "w6", "w7")
        w5 = old_phone.queue.pop(1)
        w7 = old_phone.queue.pop(2)
        old_phone.send()
        old_phone.finalize()
        assert world.missing(session) == [10_001, 10_003]
        old_phone.queue.append(w7)
        old_phone.send()
        assert world.missing(session) == [10_001]
        # In another format it is kept beside the recording, not in it.
        answer = old_phone.post(w5, mime_type="audio/mp4")
        assert answer.get_json()["session_id"] != session
        assert world.missing(session) == []

    def test_a_gap_in_what_another_device_left(self, world, phone, laptop):
        phone.start()
        phone.say("w1", "w2", "w3")
        w2 = phone.queue.pop(1)
        phone.send()
        session = phone.rec.session
        world.pass_time(minutes=1)
        laptop.claim(session)
        laptop.say("w4")
        laptop.stop()
        # Not waited for: the phone may be off for days.
        text = _finished(world, session)
        assert _words(text) == ["w1", "w3", "w4"]
        assert "did not reach Loore" in text
        phone.queue.append(w2)
        assert phone.send_one().status_code == 202

    def test_a_save_that_failed_does_not_stop_the_finalize(
            self, world, phone, monkeypatch):
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        phone.stop()
        from backend.utils import node_split

        def broken(_node):
            raise RuntimeError("no more disk")
        with monkeypatch.context() as patch:
            patch.setattr(node_split, "split_node_into_chain", broken)
            with pytest.raises(RuntimeError):
                world.client.post(
                    f"/api/drafts/streaming/{session}/save-as-node", json={})
        assert world.entries() == {}
        world.work_off()    # a save takes seconds: left alone meanwhile
        assert world.draft(session).streaming_status == "finalizing"
        world.pass_time(minutes=3)
        assert _words(_finished(world, session)) == ["w1"]

    def test_a_piece_kept_elsewhere_is_not_waited_for(self, world,
                                                      old_phone):
        # One of the pieces the Stop counts lies in a recording of its own:
        # its number held other audio.
        old_phone.start()
        old_phone.say("w1", "w2")
        old_phone.send()
        session = old_phone.rec.session
        old_phone.rec.own = 1
        old_phone.rec.stream = 77
        old_phone.say("other", "w3")
        old_phone.send()
        assert old_phone.lost == []
        old_phone.finalize(total=3)
        text = _finished(world, session)
        assert "did not reach" not in text


# ── The worker ──────────────────────────────────────────────────────────

class TestTheWorker:
    def _waiting(self, world):
        return [t.name for t, _kwargs, _id in world.queue]

    def test_a_batch_lost_with_its_worker_is_done_again(self, world, phone):
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        session = phone.rec.session
        phone.stop()
        world.work()                        # the finalize queues the batch
        world.lose_task(self._waiting(world).index("transcribe_chunk_batch"))
        world.work_off()
        assert world.draft(session).streaming_status == "finalizing"
        world.pass_time(minutes=16)
        assert _words(_finished(world, session)) == ["w1", "w2"]

    def test_after_two_more_tries_the_text_says_so(self, world, phone):
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        phone.stop()
        lost = 0
        for _ in range(8):
            while "transcribe_chunk_batch" in self._waiting(world):
                world.lose_task(
                    self._waiting(world).index("transcribe_chunk_batch"))
                lost += 1
            if not world.queue:
                break
            world.work()
            world.pass_time(minutes=16)
        assert lost == 3
        text = _finished(world, session)
        assert "could not be turned into text. Its audio is saved" in text
        assert world.folder(session) == ["w1"]

    @pytest.mark.parametrize("closed", [False, True])
    def test_queued_twice_and_the_first_run_fails(
            self, world, phone, monkeypatch, closed):
        # The queue stood still for so long that the finalize queued the
        # batch once more, and the provider answers only the second one. Its
        # words are in the text, or, where that was put together in between,
        # its audio counts as not turned into text, as the text says.
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        session = phone.rec.session
        phone.stop()
        world.work()                        # queues the batch
        world.pass_time(minutes=16)
        world.work(self._waiting(world).index("finalize_draft_streaming"))
        assert self._waiting(world).count("transcribe_chunk_batch") == 2
        with monkeypatch.context() as patch:
            patch.setattr(world.tasks, "OpenAI", lambda **kwargs: None)
            world.work(self._waiting(world).index("transcribe_chunk_batch"))
        if closed:
            world.work(self._waiting(world).index("finalize_draft_streaming"))
        text = _finished(world, session)
        assert _words(text) == ([] if closed else ["w1", "w2"])
        assert ("could not be turned into text" in text) == closed
        assert set(world.rows(session).values()) == {
            "failed" if closed else "completed"}
        assert world.folder(session) == ["w1", "w2"]

    def test_killed_between_its_files_and_its_text(self, world, phone,
                                                   monkeypatch):
        # The pieces are joined and their own files gone, and the worker
        # stops before the text is written down.
        from backend.tests.recording_world import WorkerKilled
        phone.start()
        phone.say("w1", "w2")
        phone.send()
        session = phone.rec.session
        phone.stop()
        world.work()

        def killed(*args, **kwargs):
            raise WorkerKilled()
        with monkeypatch.context() as patch:
            patch.setattr(world.tasks, "encrypt_content", killed)
            with pytest.raises(WorkerKilled):
                world.work(self._waiting(world).index(
                    "transcribe_chunk_batch"))
        with world.app.app_context():
            db.session.remove()
        world.pass_time(minutes=16)
        assert _words(_finished(world, session)) == ["w1", "w2"]
        assert world.folder(session) == ["w1", "w2"]

    # The first piece of a stream carries what its others need to be read. A
    # phone that sends again what it couldn't may send it last.
    def _the_first_one_missing(self, world, phone):
        phone.start(label="Voice")
        phone.say("w1", "w2", "w3")
        first = phone.queue.pop(0)
        phone.send()
        session = phone.rec.session
        phone.release(session)
        assert world.client.post(phone._url(
            session, "transcribe-remaining")).status_code == 202
        return session, first

    def test_pieces_that_came_before_the_first_one(self, world, phone):
        session, first = self._the_first_one_missing(world, phone)
        world.work_off()
        assert world.rows(session) == {1: "failed", 2: "failed"}
        assert world.failed_tasks == []
        assert phone.post(first).status_code == 202
        assert set(world.rows(session).values()) == {"processing"}
        assert phone.finalize(total=3).status_code == 202
        assert _finished(world, session) == "w1 w2 w3"
        assert world.entries()

    def test_the_first_one_comes_while_the_others_are_tried(
            self, world, phone, monkeypatch):
        session, first = self._the_first_one_missing(world, phone)
        real, came = world.tasks.concat_fragmented_media, []

        def join(*args, **kwargs):
            if not came:
                came.append(phone.post(first).status_code)
            return real(*args, **kwargs)
        monkeypatch.setattr(world.tasks, "concat_fragmented_media", join)
        world.work_off()
        assert came == [202]
        assert world.rows(session) == dict.fromkeys(range(3), "completed")

    def test_the_other_parts_of_the_batch_get_their_text(
            self, world, phone, laptop):
        session, _first = self._the_first_one_missing(world, phone)
        world.queue.clear()
        assert laptop.claim(session, take_over=True).status_code == 200
        laptop.say("w4")
        laptop.send()
        with world.app.app_context():
            NodeTranscriptChunk.query.update({"status": "stored"})
            db.session.commit()
        assert laptop.finalize().status_code == 202
        text = _finished(world, session)
        assert "w4" in _words(text) and "could not be read" in text
        assert world.rows(session)[10000] == "completed"

    def test_a_long_wait_does_not_hold_the_worker(self, world, old_phone):
        old_phone.start()
        old_phone.say("w1", "w2")
        old_phone.send_one()
        old_phone.finalize(total=2)
        world.clock = 0.0
        assert world.work()["status"] == "waiting"
        assert world.clock < 1
        # Its next look comes after what the queue holds by then.
        assert self._waiting(world) == [
            "transcribe_chunk_batch", "finalize_draft_streaming"]


# ── Privacy and the AI setting ──────────────────────────────────────────

class TestSettings:
    def _change(self, world, entry, **values):
        with world.app.app_context():
            Node.query.filter_by(id=entry).update(values)
            db.session.commit()

    def _changed_entry(self, world, **values):
        entry = _saved_by_a_form(world)
        self._change(world, entry, **values)
        return entry

    def test_place_and_settings_are_kept(self, world, phone):
        with world.app.app_context():
            parent = Node(user_id=world.user_id,
                          human_owner_id=world.user_id, node_type="user",
                          ai_usage="chat", privacy_level="private")
            parent.set_content("above")
            db.session.add(parent)
            db.session.commit()
            parent_id = parent.id
        phone.start(ai_usage="train", parent_id=parent_id)
        phone.say("w1", "w2")
        phone.send_one()
        world.pass_time(minutes=1)
        form = Form(world, parent_id)
        form.open()
        world.work_off()
        form.poll()
        form.send()
        own = world.draft(phone.send_one().get_json()["session_id"])
        assert (own.parent_id, own.ai_usage, own.privacy_level) == (
            parent_id, "train", "private")

    def test_the_stricter_setting_of_the_entry(self, world, phone):
        _left_with_one_unsent(world, phone)
        self._changed_entry(world, ai_usage="none")
        phone.say(*[f"w{n}" for n in range(3, 25)])
        heard = list(world.heard)
        phone.send()
        own = world.drafts()[-1]
        assert world.draft(own).ai_usage == "none"
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        world.work_off()
        assert world.heard == heard

    def test_each_answer_names_what_the_recording_has(
            self, world, phone, laptop):
        # The account was at Public when a page was opened, and is at Private
        # by now. The null means the account's present default, so the page is
        # told besides what the recording has.
        def account(level):
            with world.app.app_context():
                db.session.get(User, world.user_id).default_privacy_level = \
                    level
                db.session.commit()

        account("public")
        phone.start(ai_usage="chat")
        phone.say("w1", "w2")
        phone.send()
        session = phone.rec.session
        with world.app.app_context():
            assert Draft.query.one().privacy_level == "private"
        has = {"privacy_level": "private", "ai_usage": "chat"}
        phone.alive()
        world.pass_time(minutes=1)
        held = Form(world, key="form-1").open()["live_elsewhere"]
        assert (held["privacy_level"], held["recorded"]) == ("private", has)
        account("private")
        held = Form(world, key="form-2").open()["live_elsewhere"]
        assert (held["privacy_level"], held["recorded"]) == (None, has)
        phone.release(session)
        form = Form(world, key="form-3")
        body = form.open()
        assert (body["privacy_level"], body["recorded"]) == (None, has)
        # Chosen for it on another device, after it was offered here.
        assert laptop.http.post(
            f"/api/drafts/streaming/{session}/settings",
            json={"ai_usage": "none"}).status_code == 200
        has["ai_usage"] = "none"
        world.work_off()
        assert form.poll()["recorded"] == has
        body = Form(world, key="form-4").open()
        assert (_words(body["content"]), body["recorded"]) == (
            ["w1", "w2"], has)
        # Beside a typed text, and never with that.
        typed = Form(world, key="form-5")
        typed.session = None
        typed.write("Typed.")
        body = Form(world, key="form-6").open()
        assert "recorded" not in body
        assert body["older_draft"]["recorded"] == has

    def test_a_forms_own_settings_never_open_a_recording(
            self, world, phone, laptop):
        # "Recover" adds what the form has to the recording, where that is
        # stricter than what the form knows of it. None was chosen for it on
        # another device since.
        def choose(http, **body):
            got = http.post(
                f"/api/drafts/streaming/{session}/settings", json=body)
            assert got.status_code == 200
            return got.get_json()

        phone.start(ai_usage="train")
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        phone.release(session)
        choose(laptop.http, privacy_level="public", ai_usage="none")
        both = ["privacy_level", "ai_usage"]
        has = {"privacy_level": "private", "ai_usage": "none"}
        assert choose(phone.http, privacy_level="private", ai_usage="chat",
                      only_stricter=both) == has
        # The same once more changes nothing, and neither does a wrong list.
        assert choose(phone.http, privacy_level="public", ai_usage="train",
                      only_stricter=both) == has
        assert choose(phone.http, only_stricter=["else", 7]) == has
        # What is chosen for the recording itself counts, whatever it is.
        assert choose(phone.http, privacy_level="public", ai_usage="chat",
                      only_stricter=["privacy_level"]) == {
                          "privacy_level": "private", "ai_usage": "chat"}

    def test_none_chosen_for_the_text_while_it_was_dictated(
            self, world, phone, laptop):
        """It is for the text, not for what the person pressed Record for
        (A.245): what comes late becomes text like the rest, and that text
        is None as well."""
        first = _left_with_one_unsent(world, phone)
        form = Form(world, key="form-1")
        form.open()
        assert form.choose(ai_usage="none").status_code == 200
        world.work_off()
        assert form.poll()["content"] == "w1"
        own = phone.send_one().get_json()["session_id"]
        assert own != first
        assert world.allowed(own) == (True, False, "none")

        # Also when the text is discarded, and the late part taken up.
        assert form.write("w1", ai_usage="none").status_code == 200
        assert form.discard_text().status_code == 200
        assert world.allowed(own) == (False, True, "none")
        assert laptop.claim(own, take_over=True).status_code == 200
        laptop.stop()
        assert _words(_finished(world, own)) == ["w2"]
        shown = Form(world, key="form-2").open()
        assert (shown["session_id"], shown["ai_usage"]) == (own, "none")

        # An entry set to None is another thing: its sound is kept from AI.
        saved = Form(world, key="form-3")
        saved.open()
        entry = saved.send().get_json()
        assert entry["ai_usage"] == "none"
        laptop.queue = [Piece(own, 50_000, "w3", piece_bytes(9, 0, "w3"))]
        last = laptop.send_one().get_json()["session_id"]
        assert world.allowed(last) == (False, False, "none")

    def test_its_own_setting_counts_beside_the_threads(
            self, world, phone, laptop):
        """A Voice turn under a thread set to Train became an entry, which
        the person set to Chat. Its late part, continued in Voice under that
        thread, is not used more openly than the entry
        (draft_settings.voice_turn_ai_usage)."""
        from backend.utils.draft_settings import voice_turn_ai_usage
        own, entry = self._with_a_late_part(world, phone)
        assert laptop.claim(own, take_over=True).status_code == 200
        with world.app.app_context():
            draft = Draft.query.filter_by(session_id=own).one()
            draft.label = "Voice"
            assert voice_turn_ai_usage(draft, "train") == "chat"

    def test_an_entry_that_was_deleted(self, world, phone):
        from datetime import datetime
        _left_with_one_unsent(world, phone)
        self._changed_entry(world, deleted_at=datetime.utcnow())
        phone.send_one()
        assert world.allowed(world.drafts()[-1]).held

    def _with_a_late_part(self, world, phone, more=1):
        """The recording became an entry, its second piece came late, and
        *more* pieces are still on the phone. (the recording of its own, the
        entry)"""
        _left_with_one_unsent(world, phone)
        entry = _saved_by_a_form(world)
        phone.say(*[f"w{n}" for n in range(3, 3 + more)])
        own = phone.send_one().get_json()["session_id"]
        assert not world.allowed(own).held
        assert world.draft(own).ai_usage == "chat"
        return own, entry

    def _waits(self, world, own):
        """Nothing of *own* goes to a model before the person takes it up:
        not when a form is opened, nor when one asks for its text."""
        world.pass_time(minutes=1)
        heard = list(world.heard)
        assert Form(world).open().get("session_id") != own
        refused = world.client.post(
            f"/api/drafts/streaming/{own}/transcribe-remaining")
        assert refused.get_json()["code"] == "recording_held"
        world.work_off()
        return world.heard == heard

    def test_the_entry_set_to_none_between_two_late_pieces(
            self, world, phone):
        own, entry = self._with_a_late_part(world, phone)
        self._change(world, entry, ai_usage="none", privacy_level="private")
        assert phone.send_one().get_json()["session_id"] == own
        assert world.folder(own) == ["w2", "w3"]
        assert world.allowed(own) == (False, False, "none")
        world.pass_time(minutes=1)
        heard = list(world.heard)
        shown = Form(world).open()
        # The form that takes its text shows the None too.
        assert (shown["session_id"], shown["ai_usage"]) == (own, "none")
        world.work_off()
        assert world.heard == heard

    def test_the_entry_set_to_none_before_the_part_became_text(
            self, world, phone):
        # No other piece comes: asked right before the audio goes out.
        own, entry = self._with_a_late_part(world, phone)
        world.pass_time(minutes=1)
        self._change(world, entry, ai_usage="none")
        heard = list(world.heard)
        assert Form(world).open()["session_id"] == own
        world.work_off()
        assert world.heard == heard

    def test_the_entry_deleted_between_two_late_pieces(self, world, phone):
        from datetime import datetime
        own, entry = self._with_a_late_part(world, phone)
        self._change(world, entry, deleted_at=datetime.utcnow())
        assert phone.send_one().get_json()["session_id"] == own
        assert self._waits(world, own)

    def test_discarded_between_two_late_pieces(self, world, phone, laptop):
        # A dictation that a form finished; its text is still there.
        _left_with_one_unsent(world, phone)
        form = Form(world)
        form.open()
        world.work_off()
        form.poll()
        phone.say(*[f"w{n}" for n in range(3, 24)])
        for _ in range(20):
            own = phone.send_one().get_json()["session_id"]
        assert len(world.queue) == 1    # a batch of twenty waits its turn
        assert world.client.delete("/api/drafts/").status_code == 200

        # One more comes: what is in the queue waits with it.
        assert phone.send_one().get_json()["session_id"] == own
        assert self._waits(world, own)

        assert laptop.claim(own).status_code == 200
        # Taken up: what comes now is part of it.
        assert phone.send_one().get_json()["session_id"] == own
        assert not world.allowed(own).held
        laptop.stop()
        assert _words(_finished(world, own)) == [
            f"w{n}" for n in range(2, 24)]

    def test_the_entry_deleted_while_its_draft_is_still_there(
            self, world, phone):
        # A Voice turn's draft stays a while beside its entry.
        from datetime import datetime
        phone.start()
        phone.say("w1")
        phone.send()
        session = phone.rec.session
        phone.stop()
        _finished(world, session)
        with world.app.app_context():
            entry = Node(user_id=world.user_id, human_owner_id=world.user_id,
                         node_type="user", ai_usage="chat",
                         privacy_level="private",
                         deleted_at=datetime.utcnow())
            entry.set_content("w1")
            db.session.add(entry)
            db.session.flush()
            StreamingRecording.query.filter_by(session_id=session).update(
                {"node_id": entry.id})
            db.session.commit()
        phone.queue = [Piece(session, 1, "w2", piece_bytes(1, 1, "w2"))]
        own = phone.send_one().get_json()["session_id"]
        assert world.draft(session) is not None and own != session
        assert self._waits(world, own)

    def test_taken_up_it_is_the_persons_own(self, world, phone, laptop):
        # They go on with the late part; then the entry is set to None. What
        # still comes of the first recording is None, not what they say now.
        own, entry = self._with_a_late_part(world, phone, more=2)
        assert laptop.claim(own, take_over=True).status_code == 200
        laptop.say("w9")
        laptop.send()
        self._change(world, entry, ai_usage="none")
        other = phone.send_one().get_json()["session_id"]
        assert other not in (own, None)
        assert phone.send_one().get_json()["session_id"] == other
        assert world.draft(other).ai_usage == "none"
        assert world.draft(own).ai_usage == "chat"
        laptop.stop()
        assert _words(_finished(world, own)) == ["w2", "w9"]

    def _late_batch(self, world, phone, sent=True):
        """A form took the recording's first piece (and *sent* it), then
        21 more came: twenty wait in the queue to become text, one for more.
        (the first recording, its entry, the recording of its own)"""
        first = _left_with_one_unsent(world, phone)
        form = Form(world)
        form.open()
        world.work_off()
        form.poll()
        entry = form.send().get_json()["id"] if sent else None
        phone.say(*[f"w{n}" for n in range(3, 23)])
        own = phone.send()[-1].get_json()["session_id"]
        assert own != first and len(world.queue) == 1
        assert world.allowed(own) == (True, False, "chat")
        return first, entry, own

    @pytest.mark.parametrize("what", [
        "entry deleted", "entry deleted for good", "discarded",
        "text deleted", "forgotten"])
    def test_it_waits_from_that_moment_on(self, world, phone, laptop, what):
        """What the person does after the last late piece came counts as
        well: whether a recording may become text is asked each time."""
        from datetime import datetime
        from backend.utils.recording_pieces import forget_entry
        first, entry, own = self._late_batch(
            world, phone, sent=what not in ("discarded", "text deleted"))
        if what.startswith("entry deleted"):
            self._change(world, entry, deleted_at=datetime.utcnow())
        if what == "entry deleted for good":
            with world.app.app_context():
                forget_entry(entry)
                db.session.commit()
        elif what == "discarded":
            assert laptop.discard(first).status_code == 200
        elif what == "text deleted":
            assert world.client.delete("/api/drafts/").status_code == 200
        elif what == "forgotten":
            world.pass_time(days=46)
            world.clean_up()
            assert world.memory(first) is None
        assert world.allowed(own).held

        # What was queued before is not heard; it waits with the rest.
        heard = list(world.heard)
        assert self._waits(world, own)
        world.pass_time(minutes=1)
        listed, = [r for r in world.interrupted()
                   if r["session_id"] == own]
        assert listed["has_stored_chunks"] and world.heard == heard

        # Taken up, it becomes text.
        assert laptop.claim(own).status_code == 200
        laptop.stop()
        assert _words(_finished(world, own)) == [
            f"w{n}" for n in range(2, 23)]

    @pytest.mark.parametrize("what", ["entry", "account", "both forgotten"])
    def test_set_to_none_after_the_last_late_piece(
            self, world, phone, laptop, what):
        first, entry, own = self._late_batch(world, phone)
        heard = list(world.heard)
        if what == "account":
            with world.app.app_context():
                db.session.get(User, world.user_id).default_ai_usage = "none"
                db.session.commit()
        else:
            self._change(world, entry, ai_usage="none")
        if what == "both forgotten":
            # The entry's None is written down before nobody knows of it.
            world.pass_time(days=46)
            world.clean_up()
            assert world.memory(first) is None
            assert world.draft(own).ai_usage == "none"
        assert not world.allowed(own).text
        world.work_off()
        world.pass_time(minutes=1)
        world.client.post(
            f"/api/drafts/streaming/{own}/transcribe-remaining")
        world.work_off()
        # Nor once somebody goes on with it.
        assert laptop.claim(own).status_code == 200
        if what != "account":
            assert (world.draft(own).ai_usage, world.draft(own).label) == (
                "none", None)
        laptop.say("w99")
        laptop.send()
        laptop.stop()
        world.work_off()
        assert world.heard == heard

    def test_a_forms_send_takes_what_holds_then(self, world, phone):
        # An installed app's form names no settings when it saves the text.
        first, entry, own = self._late_batch(world, phone)
        world.pass_time(minutes=1)
        form = Form(world)
        assert form.open()["session_id"] == own
        world.work_off()
        assert len(form.poll()["content"].split()) == 21
        self._change(world, entry, ai_usage="none")
        saved = form.send().get_json()
        assert (saved["ai_usage"], saved["privacy_level"]) == (
            "none", "private")

    def test_text_that_was_made_is_not_hidden(self, world, phone):
        # The entry is deleted when the late part's text is there already:
        # it stays where the person can find it.
        from datetime import datetime
        first, entry, own = self._late_batch(world, phone)
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        world.work_off()
        form.poll()
        self._change(world, entry, deleted_at=datetime.utcnow())
        shown = Form(world).open()
        assert (shown["session_id"], len(shown["content"].split())) == (
            own, 21)

    @pytest.mark.parametrize("days", [0, 46])
    def test_an_entry_deleted_for_good_leaves_nothing(self, world, phone,
                                                      days):
        """Also when the recording was forgotten before."""
        session = _left_with_one_unsent(world, phone)
        entry = _saved_by_a_form(world)
        assert world.memory(session).node_id == entry
        world.pass_time(days=days)
        world.clean_up()
        assert (world.memory(session) is None) == (days > 0)
        from backend.utils.recording_pieces import forget_entry
        with world.app.app_context():
            assert StreamingPiece.query.count() == 1
            forget_entry(entry)
            db.session.commit()
            assert StreamingPiece.query.count() == 0
        assert world.memory(session) is None

    def test_no_sound_and_no_words_are_remembered(self, world, phone):
        session = _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        with world.app.app_context():
            piece, = StreamingPiece.query.all()
            assert piece.header == head(1)
            recording = StreamingRecording.query.filter_by(
                session_id=session).one()
            values = [getattr(recording, c.name)
                      for c in StreamingRecording.__table__.columns]
        assert not [v for v in values if isinstance(v, str) and "w1" in v]

    def test_another_accounts_recording(self, world, phone):
        session = _left_with_one_unsent(world, phone)
        with world.app.app_context():
            other = User(username="bob", approved=True, plan="alpha")
            db.session.add(other)
            db.session.commit()
            other_id = other.id
        theirs = Device(world, "bobs-key-0005")
        theirs.http = world.login(other_id)
        piece = phone.queue[0]
        # The phone's audio, sent while somebody else is signed in there.
        answer = theirs.post(piece)
        assert answer.status_code == 404
        assert answer.get_json()["code"] == "session_unknown"
        assert world.rows(session) == {0: "stored"}
        assert len(world.drafts()) == 1


# ── The lists ───────────────────────────────────────────────────────────

class TestLists:
    def test_a_late_part_never_hides_a_draft_that_is_there(
            self, world, phone):
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        world.client.post("/api/drafts/", json={"content": "typed words"})
        world.pass_time(minutes=1)
        phone.send_one()
        world.pass_time(minutes=1)
        assert Form(world).open()["content"] == "typed words"
        world.client.delete("/api/drafts/")
        body = Form(world).open()
        assert body["recovered"] is True
        assert body["note"].startswith("This part of a recording reached")

    def test_nothing_that_holds_audio_is_ever_cleaned_up(self, world, phone):
        _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        phone.send_one()
        for _ in range(12):
            world.pass_time(days=30)
            world.clean_up()
        listed = world.interrupted()
        assert [(r["recovered"], r["chunk_count"]) for r in listed] == [
            (True, 1)]

    def test_the_text_of_two_batches_that_end_together(self, world, phone,
                                                       monkeypatch):
        # The first one's text is written after the second one's was made:
        # neither leaves the other out, and the form gets both.
        phone.start()
        phone.say(*[f"w{n}" for n in range(30)])
        phone.send()
        world.pass_time(minutes=1)
        form = Form(world)
        form.open()
        assert len(world.queue) == 2
        real = world.tasks.encrypt_content
        inner = []

        def slow(text):
            if not inner:
                inner.append(True)
                world.work()
            return real(text)
        monkeypatch.setattr(world.tasks, "encrypt_content", slow)
        world.work()
        words = [f"w{n}" for n in range(30)]
        assert world.draft(form.session).text.split() == words
        assert form.poll()["content"].split() == words


class TestATextBesideIt:
    """A place can have a typed text and a recording that nobody ended: the
    page or the app closed before Stop (#1027). A form gets both, whichever
    is newer (docs/DRAFTS.md)."""

    def _dictated(self, world, device, *words, **start):
        """A recording left behind. Its session."""
        device.start(**start)
        device.say(*words)
        device.send()
        session, device.rec = device.rec.session, None
        device.release(session)
        return session

    def _typed(self, world, text="Typed.", key="form-typed", **settings):
        form = Form(world, key=key)
        assert form.write(text, **settings).status_code == 200
        return form

    def _texts(self, world):
        with world.app.app_context():
            return [(d.get_content(), d.session_id is not None)
                    for d in Draft.query.order_by(Draft.id)]

    def test_typed_then_dictated(self, world, laptop):
        typed = self._typed(world, ai_usage="none")
        session = self._dictated(world, laptop, "w1", "w2")

        form = Form(world, key="form-again")
        body = form.open()
        assert (body["session_id"], body["has_stored_chunks"]) == (
            session, True)
        assert "interrupted" not in body
        older = body["older_draft"]
        assert (older["content"], older["version"], older["ai_usage"]) == (
            "Typed.", typed.version, "none")

        # Recover: the text is the form's, and the words come after it.
        form.version = older["version"]
        world.work_off()
        assert form.poll()["streaming_status"] == "completed"
        both = f"Typed.\n\n{form.text}"
        assert form.write(both, ai_usage="none").status_code == 200
        entry = form.send()
        assert entry.status_code == 201
        assert world.entries()[entry.get_json()["id"]] == "Typed.\n\nw1 w2"
        form.discard_text()     # what the answer to Send deletes
        assert self._texts(world) == []

    def test_the_recording_is_discarded(self, world, laptop):
        typed = self._typed(world)
        session = self._dictated(world, laptop, "w1")
        form = Form(world, key="form-again")
        form.open()
        assert laptop.discard(session).status_code == 200
        body = form.open()
        assert (body["content"], body["version"]) == (
            "Typed.", typed.version)
        assert "older_draft" not in body and "interrupted" not in body

    def test_dictated_then_typed(self, world, laptop):
        session = self._dictated(world, laptop, "w1", "w2", ai_usage="train")
        with world.app.app_context():
            Draft.query.update({"privacy_level": "private"})
            db.session.commit()
        self._typed(world)
        body = Form(world, key="form-again").open()
        assert (body["content"], body.get("session_id")) == ("Typed.", None)
        assert "older_draft" not in body
        beside = body["interrupted"]
        assert (beside["session_id"], beside["chunk_count"],
                beside["streaming_mime_type"]) == (session, 2, "audio/webm")
        # As the draft would have them: null where the form's own start is
        # at least as strict.
        assert (beside["privacy_level"], beside["ai_usage"]) == (None, None)
        assert "note" not in beside
        # Its text and the typed one stay apart until a form joins them.
        assert laptop.discard(session).status_code == 200
        body = Form(world, key="form-more").open()
        assert body["content"] == "Typed." and "interrupted" not in body

    def test_its_settings_come_with_it(self, world, phone, laptop):
        session = self._dictated(world, laptop, "w1")
        with world.app.app_context():
            Draft.query.update({"ai_usage": "none"})
            db.session.commit()
        self._typed(world)
        beside = Form(world, key="form-again").open()["interrupted"]
        assert (beside["session_id"], beside["ai_usage"]) == (session, "none")
        # Of one that is held on another device too.
        phone.start()
        phone.say("w9")
        phone.send()
        phone.pause()
        with world.app.app_context():
            Draft.query.filter_by(session_id=phone.rec.session).update(
                {"ai_usage": "none"})
            db.session.commit()
        world.pass_time(minutes=1)
        phone.alive()
        held = Form(world, key="form-last").open()["live_elsewhere"]
        assert (held["session_id"], held["ai_usage"]) == (
            phone.rec.session, "none")

    def test_the_text_is_there_also_when_the_recording_begins_with_it(
            self, world, laptop):
        # Nobody has seen the recording's text in the form.
        self._typed(world, "w1")
        session = self._dictated(world, laptop, *[
            f"w{n}" for n in range(1, 22)])
        world.work_off()
        body = Form(world, key="form-again").open()
        assert body["session_id"] == session
        assert body["content"].startswith("w1")
        assert body["older_draft"]["content"] == "w1"

    def test_a_part_that_came_late_is_offered_beside_a_text(
            self, world, phone, laptop):
        first = _left_with_one_unsent(world, phone)
        _saved_by_a_form(world)
        own = phone.send_one().get_json()["session_id"]
        self._typed(world)
        world.pass_time(minutes=1)
        beside = Form(world, key="form-again").open()["interrupted"]
        assert (beside["session_id"], beside["recovered"],
                beside["note"]) == (
            own, True,
            "This part of a recording reached Loore after it had ended.")
        # Not one that waits for the person: that is in Voice's list.
        with world.app.app_context():
            from datetime import datetime
            Node.query.update({"deleted_at": datetime.utcnow()})
            db.session.commit()
        assert world.allowed(own).held and first != own
        assert "interrupted" not in Form(world, key="form-last").open()

    def test_a_finished_dictation_that_was_not_sent(self, world, laptop):
        # The text is the form's, as the text of its recording: Send makes
        # the entry of it, with its audio, and the other one is offered then.
        laptop.start()
        laptop.say("w1")
        laptop.send()
        done = laptop.rec.session
        assert laptop.stop().status_code == 202
        world.work_off()
        left = self._dictated(world, laptop, "w2")
        form = Form(world, key="form-again")
        body = form.open()
        assert body["session_id"] == left
        older = body["older_draft"]
        assert (older["session_id"], "w1" in older["content"]) == (done, True)

        form.session, form.text, form.version = (
            done, older["content"], older["version"])
        assert form.send().status_code == 201
        assert [d for d in world.drafts()] == [left]
        body = Form(world, key="form-more").open()
        assert body["session_id"] == left and "older_draft" not in body

    def _stopped(self, world, device, *words, label=None):
        """Stop was pressed, and the worker hasn't done anything yet. The
        recording."""
        device.start(label=label)
        device.say(*words)
        device.send()
        session = device.rec.session
        assert device.stop().status_code == 202
        return session

    def test_a_form_opened_while_it_is_being_finished(
            self, world, laptop, monkeypatch):
        """Half of the text is no text for the form: what is saved of it
        would go over the rest."""
        from backend.utils import recording_limits
        monkeypatch.setattr(recording_limits, "BATCH_CHUNKS", 2)
        self._typed(world)
        session = self._stopped(world, laptop, "w1", "w2", "w3", "w4")
        while "w1" not in (world.draft(session).text or ""):
            world.work()
        assert "w4" not in world.draft(session).text
        form = Form(world, key="form-again")
        body = form.open()
        assert (body["session_id"], body["has_stored_chunks"]) == (
            session, True)
        assert body["older_draft"]["content"] == "Typed."
        world.work_off()
        assert form.poll()["streaming_status"] == "completed"
        assert re.findall(r"w\d", form.text) == ["w1", "w2", "w3", "w4"]

    def test_a_piece_that_its_stop_announced_is_waited_for(
            self, world, laptop):
        session = self._stopped(world, laptop, "w1", "w2")
        with world.app.app_context():
            Draft.query.filter_by(session_id=session).update(
                {"streaming_end_index": 3})
            db.session.commit()
        world.work_off()
        assert world.draft(session).streaming_status == "finalizing"
        assert Form(world, key="form-again").open()["has_stored_chunks"]

    def test_all_of_it_is_text_and_only_the_end_is_missing(
            self, world, laptop):
        """What the form saves of it stays, also when the end of the Stop
        comes after that."""
        session = self._stopped(world, laptop, "w1", "w2")
        with world.app.app_context():
            from backend.utils.encryption import encrypt_content
            NodeTranscriptChunk.query.update({"status": "completed"})
            for chunk in NodeTranscriptChunk.query:
                chunk.text = encrypt_content(f"w{chunk.chunk_index + 1}")
            db.session.commit()
        assert not world.draft(session).text
        form = Form(world, key="form-again")
        body = form.open()
        assert (body["has_stored_chunks"], body["content"]) == (
            False, "w1\n\nw2")
        assert form.write("w1\n\nw2, typed").status_code == 200
        world.work_off()
        assert world.draft(session).streaming_status == "completed"
        assert form.write("w1\n\nw2, typed on").status_code == 200
        assert self._texts(world) == [("w1\n\nw2, typed on", True)]
        entry = form.send().get_json()["id"]
        assert world.entries()[entry] == "w1\n\nw2, typed on"
        assert world.folder(session) == [] and self._texts(world) == []

    def test_a_voice_turn_being_finished_is_no_draft_to_wait_for(
            self, world, laptop):
        # It becomes an entry by itself.
        self._stopped(world, laptop, "w1", label="Voice")
        world.queue[:] = [one for one in world.queue
                          if one[0].name == "finalize_draft_streaming"]
        with world.app.app_context():
            NodeTranscriptChunk.query.update({"status": "processing"})
            db.session.commit()
        assert not Form(world, key="form-again").open().get(
            "has_stored_chunks")

    def test_one_recording_at_a_time(self, world, phone, laptop):
        one = self._dictated(world, phone, "w1")
        two = self._dictated(world, laptop, "w2")
        form = Form(world, key="form-again")
        assert form.open()["session_id"] == two
        assert laptop.discard(two).status_code == 200
        assert form.open()["session_id"] == one

    def test_an_installed_app_gets_the_newer_one_as_before(
            self, world, laptop):
        self._typed(world)
        session = self._dictated(world, laptop, "w1")
        body = Form(world).open()
        assert body["session_id"] == session
        assert "older_draft" not in body
