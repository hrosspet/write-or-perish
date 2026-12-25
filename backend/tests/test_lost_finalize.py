"""A Stop is always followed by its entry, also when the task that makes it
is lost (A.249): its message goes with a restart of the workers, its process
is killed, or it raises. Another run follows, and there is one entry and one
reply, whatever the first one had done. When no run gets through, the person
has the recording back among the interrupted ones.
"""
import shutil
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from backend.extensions import db
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.tests.fake_redis import install
from backend.tests.recording_world import (
    Device, Form, WorkerKilled, World,
)
from backend.tests.test_no_replies_for_none import (  # noqa: F401
    _user, _voice_draft, st,
)
from backend.utils import (
    recording_finish, recording_limits, recording_pieces, run_locks,
)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


@pytest.fixture
def redis(monkeypatch):
    return install(monkeypatch)


@pytest.fixture
def stopped(world, redis):
    """A dictation of three pieces, after its Stop."""
    device = Device(world, "phone")
    device.start()
    device.say("one", "two", "three")
    session = device.rec.session
    assert device.stop().status_code == 202
    return session


def _look(world):
    """The look that is taken every minute."""
    world.tasks.finish_lost_recordings()


def _minutes(world, redis, minutes):
    """Time goes by, with a look each minute."""
    for _ in range(minutes):
        world.pass_time(minutes=1)
        redis.advance(60)
        _look(world)


def _names(world):
    return [task.name for task, _kwargs, _id in world.queue]


def _kill(world, monkeypatch, where, module=None):
    """The next task's process is killed when it comes to *where* (of
    streaming_transcription, or *module*): nothing after it happens, and its
    key stays until it runs out."""
    def killed(*_args, **_kwargs):
        raise WorkerKilled()
    with monkeypatch.context() as m:
        m.setattr(module or world.tasks, where, killed)
        m.setattr(run_locks.RunLock, "release", lambda self: None)
        with pytest.raises(WorkerKilled):
            world.work()


def _finished(world, session, text="one two three"):
    world.work_off()
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert draft.text.endswith(text)


def test_a_message_lost_with_the_workers_restart(world, redis, stopped):
    world.lose_task()
    _minutes(world, redis, 1)
    assert world.queue == []
    _minutes(world, redis, 2)
    assert _names(world) == ["finalize_draft_streaming"]
    _finished(world, stopped)
    assert world.heard == ["one", "two", "three"]


def test_the_queue_does_not_take_the_stop(world, redis, monkeypatch):
    device = Device(world, "phone")
    device.start()
    device.say("one", "two", "three")
    session = device.rec.session
    device.send()

    def down(**_kwargs):
        raise ConnectionRefusedError("no broker")
    with monkeypatch.context() as m:
        m.setattr(world.tasks.finalize_draft_streaming, "delay", down)
        assert device.stop().status_code == 202
    _minutes(world, redis, 3)
    _finished(world, session)


@pytest.mark.parametrize("where, module", [
    ("_transcribe_stored", None),       # at its first look
    ("_close_recording", None),         # everything is transcribed
    ("text_of", recording_pieces),      # closed, and not an entry yet
])
def test_a_process_that_is_killed(world, redis, stopped, monkeypatch, where,
                                  module):
    if where != "_transcribe_stored":
        world.work_off(most=2)      # the first look, and the transcription
        assert _names(world) == ["finalize_draft_streaming"]
    _kill(world, monkeypatch, where, module)
    _minutes(world, redis, 3)
    _finished(world, stopped)
    assert world.heard == ["one", "two", "three"]


def test_a_run_that_lives_is_the_only_one(world, redis, stopped, monkeypatch):
    # The first one takes ten minutes, and says each time that it lives.
    seen = {}

    def slow(*_args):
        for _ in range(10):
            world.pass_time(minutes=1)
            redis.advance(60)
            for lock in locks:
                lock.beat()
            _look(world)
        # A message of the same recording that comes meanwhile.
        seen["second"] = world.tasks.finalize_draft_streaming(
            MagicMock(), stopped, 3)
    locks = []
    acquire = run_locks.RunLock.acquire

    def acquired(self):
        taken = acquire(self)
        if taken:
            locks.append(self)
        return taken
    monkeypatch.setattr(run_locks.RunLock, "acquire", acquired)
    with monkeypatch.context() as m:
        m.setattr(world.tasks, "_transcribe_stored", slow)
        world.work()
    assert seen["second"]["status"] == "another_run"
    assert _names(world) == ["finalize_draft_streaming"]   # its own next run


def test_two_messages_of_one_recording_become_one(world, redis, stopped):
    task, kwargs, task_id = world.queue[0]
    world.queue += [(task, dict(kwargs), task_id)] * 3
    _finished(world, stopped)
    assert world.heard == ["one", "two", "three"]
    assert world.queue == []


# ── While it waits ────────────────────────────────────────────────────────

@pytest.fixture
def waiting(world, redis, stopped):
    """The same dictation, its audio at the transcription service: the task
    that has it is taken out of the queue."""
    assert world.work()["status"] == "waiting"
    assert _names(world) == ["transcribe_chunk_batch",
                             "finalize_draft_streaming"]
    world.batch = world.queue.pop(0)
    with world.app.app_context():
        NodeTranscriptChunk.query.update({
            NodeTranscriptChunk.status: "processing"})
        db.session.commit()
    return stopped


def test_a_run_that_waits_ends_after_one_look(world, waiting):
    assert world.clock <= 5         # what the first run waited in place
    for _ in range(20):
        before = world.clock
        _task, _kwargs, task_id = world.queue[0]
        assert 1 <= world.pauses[task_id] <= 5
        assert world.work()["status"] == "waiting"
        assert world.clock == before
        assert _names(world) == ["finalize_draft_streaming"]
    world.queue.append(world.batch)
    _finished(world, waiting)
    assert world.heard == ["one", "two", "three"]


def test_the_looks_become_fewer(world, waiting):
    after = recording_finish.next_look_in
    assert [after(s) for s in (0, 20, 60, 100, 3600)] == [1, 1, 3, 5, 5]
    _task, _kwargs, task_id = world.queue[0]
    assert world.pauses[task_id] == 1
    world.pass_time(minutes=10)
    kwargs = world.queue[0][1]
    kwargs["carried"]["wait"]["since"] -= 600
    world.work()
    _task, _kwargs, task_id = world.queue[0]
    assert world.pauses[task_id] == 5


def test_nobody_sends_a_second_run_while_the_recording_waits(
        world, redis, waiting):
    for _ in range(10):
        _minutes(world, redis, 1)
        assert _names(world) == ["finalize_draft_streaming"]
        world.work()
    assert world.sent_tasks.count("finalize_draft_streaming") == 12
    world.queue.append(world.batch)
    _finished(world, waiting)


def test_a_long_queue_leaves_one_run(world, redis, waiting):
    # The message stands in the queue for ten minutes, and the look sends
    # others behind it. The first to come goes on, the others end.
    _minutes(world, redis, 10)
    waited = len(world.queue)
    assert waited > 2
    states = [world.work()["status"] for _ in range(waited)]
    assert states == ["waiting"] + ["another_run"] * (waited - 1)
    assert _names(world) == ["finalize_draft_streaming"]
    world.queue.append(world.batch)
    _finished(world, waiting)
    assert world.heard == ["one", "two", "three"]


@pytest.mark.parametrize("kept", ["nothing", "no count"])
def test_a_message_from_before_the_runs_were_counted(world, waiting, kept):
    # It stood in the queue when this version started.
    _task, kwargs, _id = world.queue[0]
    if kept == "nothing":
        del kwargs["carried"]
    else:
        del kwargs["carried"]["run"]
    with world.app.app_context():
        draft = Draft.query.filter_by(session_id=waiting).one()
        finish = dict(draft.streaming_finish)
        del finish["runs"]
        draft.streaming_finish = None if kept == "nothing" else finish
        db.session.commit()
    assert world.work()["status"] == "waiting"
    assert _names(world) == ["finalize_draft_streaming"]
    world.queue.append(world.batch)
    _finished(world, waiting)
    assert world.heard == ["one", "two", "three"]


def test_a_message_that_comes_after_the_text_was_sent(world, redis, stopped):
    # The first message stood in the queue so long that another one was sent.
    task, kwargs, task_id = world.queue[0]
    _finished(world, stopped)
    form = Form(world)
    form.open()
    assert form.send().status_code == 201
    assert stopped not in world.drafts()
    world.queue.append((task, dict(kwargs), task_id))
    assert world.work()["status"] == "draft_deleted"
    assert world.queue == [] and world.failed_tasks == []


def test_no_run_gets_through_and_the_person_has_it_back(
        world, redis, stopped, monkeypatch):
    for _ in range(3):
        _kill(world, monkeypatch, "_transcribe_stored")
        _minutes(world, redis, 3)
    assert world.queue == []
    assert [d["session_id"] for d in world.interrupted()] == [stopped]

    # On another device, and with a server that works again.
    laptop = Device(world, "laptop")
    assert laptop.claim(stopped).status_code == 200
    laptop.say("four")
    assert laptop.stop().status_code == 202
    world.work_off()
    assert world.draft(stopped).text.endswith("one two three\n\nfour")
    assert world.heard == ["one", "two", "three", "four"]


def test_a_run_that_raises_is_followed_soon(world, redis, stopped, monkeypatch):
    def refuses(*_args):
        raise ConnectionError("the database restarts")
    with monkeypatch.context() as m:
        m.setattr(world.tasks, "_transcribe_stored", refuses)
        world.work()
        assert _names(world) == ["finalize_draft_streaming"]
        world.work()
    _finished(world, stopped)


def test_three_that_raise_and_the_person_has_it_back_at_once(
        world, redis, stopped, monkeypatch):
    def refuses(*_args):
        raise RuntimeError("always")
    monkeypatch.setattr(world.tasks, "_transcribe_stored", refuses)
    world.work_off()
    assert len(world.failed_tasks) == 3
    assert [d["session_id"] for d in world.interrupted()] == [stopped]


def test_a_missing_piece_is_waited_for_from_the_stop_on(world, redis):
    # An installed app that gave up sending its last piece.
    phone = Device(world, "phone", knows=False)
    phone.start()
    phone.say("one", "two", "three")
    session = phone.rec.session
    phone.send_one(), phone.send_one()
    assert phone.finalize().status_code == 202
    world.lose_task()
    _minutes(world, redis, 9)
    world.work_off()
    assert world.draft(session).streaming_status == "finalizing"
    _minutes(world, redis, 1)
    world.work_off()
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert draft.text.endswith(f"one two\n\n{recording_limits.NOTE_MISSING}")


def test_the_others_of_a_stretch_wait_for_its_first_piece(world, redis):
    # It has the header without which they can't be read. A page that was
    # opened before A.247 sends its pieces side by side.
    phone = Device(world, "phone", knows=False)
    phone.start()
    phone.say("one")
    session = phone.rec.session
    phone.send()
    phone.release(session)
    page = Device(world, "page", knows=False)
    assert page.claim(session).status_code == 200
    page.say("two", "three", "four")
    first, *others = page.queue
    for piece in others:
        assert page.post(piece).status_code == 202
    assert page.finalize().status_code == 202
    world.work_off()
    assert world.heard == ["one"]
    assert page.post(first).status_code == 202
    _finished(world, session, "one\n\ntwo three four")
    assert world.heard == ["one", "two", "three", "four"]


def test_late_pieces_are_transcribed_together(world, redis):
    # What is here gives its words at once; what comes late, piece by piece,
    # becomes one text and not a line for each quarter of a minute.
    page = Device(world, "page", knows=False)
    page.start()
    page.say(*(f"w{n}" for n in range(8)))
    session = page.rec.session
    page.send_one(), page.send_one()
    late = list(page.queue)
    assert page.finalize().status_code == 202
    world.work_off()
    assert world.draft(session).text == "w0 w1"
    for piece in late:
        page.post(piece)
        world.work_off()
    _finished(world, session, "w0 w1\n\nw2 w3 w4 w5 w6 w7")


def test_a_piece_from_the_middle_comes_late(world, redis):
    # Its words stand where they were said.
    page = Device(world, "page", knows=False)
    page.start()
    page.say(*(f"w{n}" for n in range(5)))
    session = page.rec.session
    late = page.queue.pop(2)
    page.send()
    assert page.finalize().status_code == 202
    world.work_off()
    assert world.draft(session).text == "w0 w1\n\nw3 w4"
    assert page.post(late).status_code == 202
    _finished(world, session, "w0 w1\n\nw2\n\nw3 w4")
    assert sorted(world.heard) == [f"w{n}" for n in range(5)]


def test_a_first_piece_that_never_comes(world, redis):
    page = Device(world, "page", knows=False)
    page.start()
    page.say("one", "two")
    assert page.post(page.queue[1]).status_code == 202
    session = page.rec.session
    assert page.finalize().status_code == 202
    world.work_off()
    assert world.rows(session) == {1: "stored"}
    world.pass_time(minutes=10)
    world.work_off()
    draft = world.draft(session)
    assert draft.streaming_status == "completed"
    assert recording_limits.NOTE_UNREADABLE in draft.text
    assert recording_limits.NOTE_MISSING in draft.text
    assert world.folder(session) == ["two"]


def test_a_run_is_no_edit_of_the_draft(world, redis, stopped):
    world.lose_task()
    before = world.draft(stopped).updated_at
    _minutes(world, redis, 3)
    world.pass_time(minutes=-3)
    assert world.draft(stopped).updated_at == before


def test_a_recording_stopped_before_this_was_kept_stays(world, redis, stopped):
    world.lose_task()
    with world.app.app_context():
        Draft.query.update({Draft.streaming_finish_at: None})
        db.session.commit()
    _minutes(world, redis, 10)
    assert world.queue == []


# ── A Voice turn: one thread, one entry, one reply ───────────────────────

WORDS = " ".join(["spoken words"] * 60)  # enough to warm the cache for


def _voice_turn(st, tmp_path):      # noqa: F811
    user = _user()
    draft = _voice_draft(user, "sess-lost", "chat", text=WORDS)
    draft.set_content(WORDS)
    draft.streaming_total_chunks = 1
    recording_finish.asked(draft, label="Voice", parent_id=None,
                           model="claude-test", client="ios", entry=None)
    db.session.commit()
    folder = tmp_path / "drafts" / str(user.id) / "sess-lost"
    folder.mkdir(parents=True)
    (folder / "chunk_0000.webm").write_bytes(b"audio")
    return user, draft.id


def _run(st, user, **more):     # noqa: F811
    kwargs = {"session_id": "sess-lost", "total_chunks": 1, "label": "Voice",
              "user_id": user.id, "model": "claude-test", "client": "ios"}
    return st.finalize_draft_streaming(MagicMock(), **{**kwargs, **more})


def _long_ago(draft_id):
    draft = Draft.query.get(draft_id)
    for name in ("streaming_finish_at", "streaming_closed_at"):
        at = getattr(draft, name)
        if at is not None:
            setattr(draft, name, at - timedelta(minutes=3))
    db.session.commit()


@pytest.mark.parametrize("before", [True, False])
def test_killed_at_any_commit_there_is_one_thread_one_entry_one_reply(
        st, tmp_path, monkeypatch, before):     # noqa: F811
    commits = 1
    while True:
        db.drop_all()
        db.create_all()
        st._fake_llm.reset_mock()
        shutil.rmtree(tmp_path / "drafts", ignore_errors=True)
        shutil.rmtree(tmp_path / "nodes", ignore_errors=True)
        user, draft_id = _voice_turn(st, tmp_path)

        real, count = db.session.commit, [0]

        def commit():
            count[0] += 1
            if count[0] == commits and before:
                raise WorkerKilled()
            real()
            if count[0] == commits:
                raise WorkerKilled()
        with monkeypatch.context() as m:
            m.setattr(db.session, "commit", commit)
            try:
                _run(st, user)
                killed = False
            except WorkerKilled:
                killed = True
        db.session.rollback()
        db.session.expire_all()
        _long_ago(draft_id)
        lost = recording_finish.without_a_run()
        assert lost == [draft_id] or \
            Draft.query.get(draft_id).streaming_status == "completed"
        for lost_id in lost:
            _run(st, user, **recording_finish.next_run(lost_id))

        draft = Draft.query.get(draft_id)
        assert draft.streaming_status == "completed"
        root, entry, reply = Node.query.order_by(Node.id).all()
        assert [n.parent_id for n in (root, entry, reply)] == \
            [None, root.id, entry.id]
        assert entry.get_content() == WORDS
        assert draft.llm_node_id == reply.id and reply.node_type == "llm"
        assert reply.tts_task_status == "pending"
        assert NodeTranscriptChunk.query.one().node_id == entry.id
        # The audio lies with the entry; killed between the move and the
        # commit, it can't.
        folder = tmp_path / "nodes" / str(user.id) / str(entry.id)
        assert [p.name for p in folder.iterdir()] == ["chunk_0000.webm"]
        assert st._fake_llm.prewarm_anthropic_cache.delay.call_count <= 1
        assert st._fake_llm.generate_llm_response.si.call_count <= 1
        if not killed:
            break
        commits += 1
    # The run's own, the thread's root, the warm's, the closing, the entry's.
    assert commits >= 5


def test_a_reply_waits_for_the_warm_the_lost_run_sent(st, tmp_path):  # noqa: F811
    user, draft_id = _voice_turn(st, tmp_path)
    warm = st._fake_llm.prewarm_anthropic_cache.delay
    warm.side_effect = WorkerKilled()
    with pytest.raises(WorkerKilled):
        _run(st, user)
    db.session.rollback()
    _long_ago(draft_id)
    _run(st, user, **recording_finish.next_run(draft_id))
    sent = st._fake_llm.generate_llm_response.si.call_args.kwargs
    assert sent["prewarm_token"] == warm.call_args.kwargs["done_token"]
    assert sent["cache_split_offset"] == len(WORDS)
    warm.assert_called_once()


def test_the_entry_can_t_be_made_and_the_text_stays(st, tmp_path, monkeypatch):  # noqa: F811
    from backend.utils import llm_nodes
    user, draft_id = _voice_turn(st, tmp_path)
    draft = Draft.query.get(draft_id)
    draft.set_content("the first words")    # what was there while it was spoken
    db.session.commit()

    def boom(*_args, **_kwargs):
        raise RuntimeError("no")
    monkeypatch.setattr(llm_nodes, "create_llm_placeholder", boom)
    _run(st, user)
    draft = Draft.query.get(draft_id)
    assert draft.streaming_status == "completed" and draft.llm_node_id is None
    assert draft.get_content() == WORDS
    # The app makes the entry itself; its audio is still where it looks.
    folder = tmp_path / "drafts" / str(user.id) / "sess-lost"
    assert [p.name for p in folder.iterdir()] == ["chunk_0000.webm"]
