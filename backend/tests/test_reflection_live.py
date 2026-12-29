"""Live conversation in the first reflection, before the free period starts
(utils/reflection_live): the gate opens the call's requests for that thread
only, what is said from Record to Stop is one turn, and live time has a
limit of its own, counted by the server."""
import json
import types
from datetime import datetime, timedelta

import pytest

from backend.tests import live_call_redis
from backend.tests.test_free_period_gate import (  # noqa: F401 (fixture)
    _client, _gate, _held, real_app,
)
from backend.extensions import db as _db
from backend.models import APICostLog, Node, User
from backend.utils import free_period, live_call, reflection_live


@pytest.fixture
def live(real_app, monkeypatch):  # noqa: F811
    monkeypatch.setattr(live_call.httpx, "post", lambda url, **k:
                        types.SimpleNamespace(status_code=200, json=lambda: {
                            "value": "ek", "expires_at": 99}))
    real_app.redis = live_call_redis.install(monkeypatch)
    real_app.config.update(LIVE_CALL_V1=True, LIVE_CALL_FOR_ALL=True,
                           OPENAI_API_KEY_CHAT="sk-server",
                           FIRST_REFLECTION_LIVE_MINUTES=20)
    return real_app


def _call(user, root, minutes_ago=0):
    """A call bound to the thread, that began *minutes_ago*: (Call, token),
    with the row its start writes."""
    now = datetime.utcnow() - timedelta(minutes=minutes_ago)
    call, token = live_call.new_call(
        user.id, now=int((now - datetime(1970, 1, 1)).total_seconds()),
        root=root.id)
    _row(user, call, now)
    return call, token


def _row(user, call, at):
    _db.session.add(APICostLog(
        user_id=user.id, model_id="gpt-live-transcribe",
        request_type="transcription", request_ref=live_call.cost_ref(call),
        audio_duration_seconds=1, cost_microdollars=1, created_at=at))
    _db.session.commit()


def _said(user, parent, call=None, text="words"):
    """An entry of the person's, said in *call*, and Loore's answer."""
    entry = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                 parent_id=parent.id, privacy_level="private",
                 ai_usage="chat",
                 started_from=live_call.call_mark(call) if call else None)
    entry.set_content(text)
    _db.session.add(entry)
    _db.session.flush()
    reply = Node(user_id=user.id, human_owner_id=user.id, node_type="llm",
                 parent_id=entry.id, privacy_level="private",
                 ai_usage="chat", llm_model="gpt-5",
                 llm_task_status="completed",
                 tool_calls_meta=json.dumps(
                     [{"name": live_call.CALL_MARKER, "call": call.id}])
                 if call else None)
    reply.set_content("An answer.")
    _db.session.add(reply)
    _db.session.commit()
    return entry, reply


def _conversation(user, root, parent, entries=4):
    call, token = _call(user, root)
    for _ in range(entries):
        entry, parent = _said(user, parent, call)
    return call, token, entry, parent


def _closed(body):
    return body is not None and body["error"] == "free_period_not_started"


class TestTheGate:
    def test_a_call_inside_the_thread(self, live):
        mara, root, opening = _held()
        call, token = _call(mara, root)
        entry, reply = _said(mara, opening, call)
        inside = {"call_id": token, "parent_id": reply.id, "text": "Yes."}
        assert _gate(live, mara, "POST", "/api/call/start",
                     json={"node_id": opening.id}) is None
        for path, body in (
                ("turn", inside), ("end", inside),
                ("turn", {**inside, "replaces": entry.id}),
                ("secret", {"call_id": token}),
                ("recording", {**inside, "entry_id": entry.id}),
                ("stop", {"reply_id": reply.id})):
            assert _gate(live, mara, "POST", f"/api/call/{path}",
                         json=body) is None, path
        assert _gate(live, mara, "GET", f"/api/call/reply/{reply.id}") is None
        assert _gate(live, mara, "POST", f"/api/call/entry/{entry.id}/audio",
                     data={"call_id": token},
                     content_type="multipart/form-data") is None

    def test_everything_else_stays_closed(self, live):
        mara, root, opening = _held()
        call, token = _call(mara, root)
        entry, reply = _said(mara, opening, call)
        elsewhere = {"call_id": token, "parent_id": 1, "text": "Yes."}
        assert _closed(_gate(live, mara, "POST", "/api/call/start", json={}))
        assert _closed(_gate(live, mara, "POST", "/api/call/start",
                             json={"node_id": 1}))
        for path, body in (
                ("turn", elsewhere), ("end", elsewhere),
                ("recording", elsewhere),
                ("turn", {**elsewhere, "parent_id": reply.id,
                          "replaces": 1}),
                # Naming no place at all: it would start a thread.
                ("turn", {"call_id": token, "text": "Yes."}),
                ("end", {"call_id": token, "text": "Yes."}),
                ("stop", {"reply_id": 1}), ("stop", {})):
            assert _closed(_gate(live, mara, "POST", f"/api/call/{path}",
                                 json=body)), (path, body)
        assert _closed(_gate(live, mara, "GET", "/api/call/reply/1"))
        assert _closed(_gate(live, mara, "GET", "/api/call/timing"))
        assert _closed(_gate(live, mara, "POST", "/api/call/entry/1/audio",
                             data={"call_id": token},
                             content_type="multipart/form-data"))

    def test_a_call_that_was_not_signed_for_the_thread(self, live):
        mara, root, opening = _held()
        for token in (live_call.new_call(mara.id)[1],
                      live_call.new_call(mara.id, root=1)[1],
                      live_call.new_call(1, root=root.id)[1], "x", None):
            assert _closed(_gate(live, mara, "POST", "/api/call/turn", json={
                "call_id": token, "parent_id": opening.id, "text": "Yes."}))

    def test_the_start_signs_it_for_the_thread_only(self, live):
        mara, root, opening = _held()
        started = _client(live, mara).post(
            "/api/call/start", json={"node_id": opening.id})
        assert started.status_code == 200, started.get_json()
        token = started.get_json()["call_id"]
        call = live_call.read_call(token, mara.id)
        assert call.root == root.id
        # Also when the gate is not in the way any more: another thread is
        # not written in.
        mine = Node(user_id=mara.id, human_owner_id=mara.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat")
        mine.set_content("another thread")
        _db.session.add(mine)
        mara.free_period_started_at = datetime.utcnow()
        mara.free_period_ends_at = datetime.utcnow() + timedelta(days=14)
        _db.session.commit()
        for place in ({"parent_id": mine.id}, {}):
            answer = _client(live, mara).post("/api/call/turn", json={
                "call_id": token, "text": "Yes.", **place})
            assert answer.status_code in (402, 404), answer.get_json()
        assert not Node.query.filter_by(parent_id=mine.id).count()


class TestOneTurn:
    def test_from_record_to_stop(self, live):
        mara, root, opening = _held()
        _, _, _, last = _conversation(mara, root, opening)   # "I'm ready"
        assert free_period.reflection_usage(mara).turns == 1
        _, _, _, last = _conversation(mara, root, last, entries=6)
        assert free_period.reflection_usage(mara).turns == 2
        _, last = _said(mara, last)   # typed
        assert free_period.reflection_usage(mara).turns == 3
        _conversation(mara, root, last)
        assert free_period.reflection_usage(mara).turns == 4

    def test_the_last_one_may_go_on_and_no_other_begins(self, live):
        mara, root, opening = _held()
        last = opening
        for _ in range(5):   # the answer to "are you ready?", and four
            _, last = _said(mara, last)
        call, token, entry, last = _conversation(mara, root, last)
        assert free_period.reflection_usage(mara).reached
        body = {"call_id": token, "parent_id": last.id, "text": "And"}
        assert _gate(live, mara, "POST", "/api/call/turn", json=body) is None
        # Every answer in it is allowed, and the one to Stop.
        more = Node(user_id=mara.id, human_owner_id=mara.id,
                    node_type="user", parent_id=last.id, ai_usage="chat",
                    privacy_level="private", started_from=entry.started_from)
        more.set_content("And")
        _db.session.add(more)
        _db.session.commit()
        assert free_period.reply_allowed(mara, more.id)
        # Not a second window, nor pressing Record again.
        _, second = _call(mara, root)
        for path, asked in (("start", {"node_id": last.id}),
                            ("turn", {**body, "call_id": second})):
            refused = _gate(live, mara, "POST", f"/api/call/{path}",
                            json=asked)
            assert _closed(refused) and refused["reason"] == (
                free_period.LIMIT_REASON)

    def _taken_back(self, user, how_many, start=100_000):
        """Replies the person went on over: their rows are purged, their
        model calls were paid."""
        for n in range(how_many):
            _db.session.add(APICostLog(
                user_id=user.id, model_id="gpt-5", cost_microdollars=5,
                request_type="conversation", request_ref=f"node:{start + n}"))
        _db.session.commit()

    def test_answers_taken_back_have_a_bound(self, live, monkeypatch):
        monkeypatch.setattr(reflection_live, "MAX_ANSWERS", 30)
        mara, root, opening = _held()
        call, _, entry, last = _conversation(mara, root, opening, entries=2)
        refl = free_period.first_reflection(mara)
        rows = free_period._rows_of(mara, refl)
        assert reflection_live.answers(mara, refl, rows) == 2
        self._taken_back(mara, 11)
        assert reflection_live.answers(mara, refl, rows) == 13
        fresh = Node(user_id=mara.id, human_owner_id=mara.id,
                     node_type="user", parent_id=last.id, ai_usage="chat",
                     privacy_level="private",
                     started_from=entry.started_from)
        fresh.set_content("And")
        _db.session.add(fresh)
        _db.session.commit()
        # Shortly before, the conversation goes on as a recording.
        assert reflection_live.after_this_answer(mara, call, fresh) is None
        self._taken_back(mara, 2, start=200_000)
        assert reflection_live.after_this_answer(
            mara, call, fresh) == "record"
        assert free_period.reply_allowed(mara, fresh.id)
        self._taken_back(mara, 15, start=300_000)
        assert not free_period.reply_allowed(mara, fresh.id)
        # A recording of their own still gets its reply.
        recorded, _ = _said(mara, last)
        Node.query.filter_by(parent_id=recorded.id).delete()
        _db.session.commit()
        assert free_period.reply_allowed(mara, recorded.id)

    def test_the_reply_to_stop_closes_the_conversation(self, live):
        """However it is asked for (a second final turn, an old recording,
        the thread page), what was said in it gets no other one."""
        mara, root, opening = _held()
        call, _, entry, last = _conversation(mara, root, opening, entries=2)
        more = Node(user_id=mara.id, human_owner_id=mara.id,
                    node_type="user", parent_id=last.id, ai_usage="chat",
                    privacy_level="private", started_from=entry.started_from)
        more.set_content("And")
        _db.session.add(more)
        _db.session.commit()
        assert free_period.reply_allowed(mara, more.id)
        final = Node(user_id=mara.id, human_owner_id=mara.id,
                     node_type="llm", parent_id=entry.id, llm_model="gpt-5",
                     llm_task_status="completed", privacy_level="private",
                     ai_usage="chat")
        _db.session.add(final)
        _db.session.commit()
        assert not free_period.reply_allowed(mara, more.id)

    def test_an_answer_taken_back_is_no_failure(self, live):
        mara, root, opening = _held()
        call, _, entry, _ = _conversation(mara, root, opening, entries=1)
        for _ in range(free_period.MAX_FAILED_REPLIES + 1):
            gone = Node(user_id=mara.id, human_owner_id=mara.id,
                        node_type="llm", parent_id=entry.id,
                        llm_model="gpt-5", llm_task_status="cancelled",
                        privacy_level="private", ai_usage="chat",
                        deleted_at=datetime.utcnow())
            _db.session.add(gone)
            _db.session.flush()
            _db.session.add(APICostLog(
                user_id=mara.id, model_id="gpt-5", cost_microdollars=5,
                request_type="conversation", request_ref=f"node:{gone.id}"))
        _db.session.commit()
        rows = free_period._rows_of(mara, free_period.first_reflection(mara))
        assert free_period.failed_replies(rows, mara) == 0


class TestLiveTime:
    @staticmethod
    def _held():
        """_held(), the invitation accepted some hours ago."""
        from backend.models import CohortInvitation
        held = _held()
        CohortInvitation.query.one().claimed_at = (
            datetime.utcnow() - timedelta(hours=3))
        _db.session.commit()
        return held

    def test_is_the_servers_count(self, live):
        mara, root, opening = self._held()
        refl = free_period.first_reflection(mara)
        # Closed without Stop: until its last request.
        old, _ = _call(mara, root, minutes_ago=60)
        _row(mara, old, datetime.utcnow() - timedelta(minutes=52))
        assert reflection_live.used_seconds(mara, refl) == pytest.approx(
            8 * 60, abs=2)
        # The one going on, until now, whatever its page has sent.
        now, token = _call(mara, root, minutes_ago=11)
        assert reflection_live.used_seconds(mara, refl, now) == (
            pytest.approx(19 * 60, abs=2))
        assert reflection_live.time_left(mara, refl, now)
        assert _gate(live, mara, "POST", "/api/call/secret",
                     json={"call_id": token}) is None

    def test_a_second_window_counts_too(self, live):
        mara, root, opening = self._held()
        for _ in range(2):
            call, _ = _call(mara, root, minutes_ago=11)
            _row(mara, call, datetime.utcnow())
        refused = _gate(live, mara, "POST", "/api/call/start",
                        json={"node_id": opening.id})
        assert refused["code"] == "live_time_used"
        # Recording as today is open: a turn is left.
        assert _gate(live, mara, "POST", "/api/drafts/streaming/init", json={
            "parent_id": opening.id, "privacy_level": "private"}) is None

    def _last(self, live, user, call, turns):
        """What follows the answer to the entry just written."""
        root = _db.session.get(Node, call.root)
        parent = Node.query.filter_by(parent_id=root.id).one()
        for _ in range(turns):
            _, parent = _said(user, parent)
        entry, _ = _said(user, parent, call)
        return entry, reflection_live.after_this_answer(user, call, entry)

    @pytest.mark.parametrize("minutes, turns, then", [
        (5, 2, None), (21, 2, "record"), (21, 5, "close"), (5, 5, None)])
    def test_what_follows(self, live, minutes, turns, then):
        mara, root, opening = _held()
        call, _ = _call(mara, root, minutes_ago=minutes)
        assert self._last(live, mara, call, turns)[1] == then

    def test_a_call_that_goes_on_after_it(self, live, monkeypatch):
        """The bounds are the server's: a client that never stops asking."""
        from backend.routes import call as routes
        mara, root, opening = self._held()
        call, _ = _call(mara, root, minutes_ago=21)
        entry, _ = _said(mara, opening, call)
        state = live_call.CallState(call)
        state.put(then=entry.id)
        # The last entry may be gone on with, a few times; nothing else.
        assert not routes._goes_on(call, state, mara, None)
        for _ in range(reflection_live.AGAIN_AFTER - 1):
            assert routes._goes_on(call, state, mara, entry.id)
        assert not routes._goes_on(call, state, mara, entry.id)
        # And without what Redis knew: the time is over.
        late, _ = _call(mara, root, minutes_ago=24)
        fresh = live_call.CallState(late)
        assert not routes._goes_on(late, fresh, mara, None)
        assert not routes._goes_on(late, fresh, mara, entry.id)

    def test_the_recorded_time_ends_it_too(self, live):
        mara, root, opening = _held()
        call, _ = _call(mara, root)
        _db.session.add(APICostLog(
            user_id=mara.id, model_id="gpt-4o-transcribe",
            request_type="transcription", cost_microdollars=1,
            audio_duration_seconds=2 * 3600))
        _db.session.commit()
        assert self._last(live, mara, call, 1)[1] == "close"

    def test_nothing_of_it_after_the_start(self, live):
        mara, root, opening = _held()
        call, _ = _call(mara, root, minutes_ago=30)
        entry, _ = _said(mara, opening, call)
        mara.free_period_started_at = datetime.utcnow()
        _db.session.commit()
        assert reflection_live.after_this_answer(mara, call, entry) is None
        assert reflection_live.bound_to(mara) is None

    def test_the_last_answer_is_told(self):
        assert reflection_live.note_for(None) is None
        assert reflection_live.note_for("close") == (
            free_period.LIMIT_NOTE_LAST)
        assert "press Stop" in reflection_live.note_for("record")


def test_no_change_is_prepared_there(live):
    """It has no tools (Peter, 2026-12-29): Stop with nothing new said
    starts no reply, whatever the page sends, and the call goes on."""
    mara, root, opening = _held()
    call, token = _call(mara, root)
    entry, reply = _said(mara, opening, call)
    response = _client(live, mara).post("/api/call/turn", json={
        "call_id": token, "final": True, "promised": True, "text": "",
        "parent_id": reply.id, "key": "k1"})
    assert response.status_code == 400, response.get_json()
    assert response.get_json()["code"] == "empty"
    assert Node.query.filter_by(parent_id=reply.id).count() == 0
    assert not live_call.CallState(call).get("final")


def test_a_conversation_through_the_app(live, monkeypatch):
    """Start, two turns, the time runs out, nothing is cut."""
    from backend.utils import live_call_turns
    asked = []
    monkeypatch.setattr(
        live_call_turns, "start_reply",
        lambda call, user, entry, *a, **k: (asked.append(a), (900, None))[1])
    import sys
    monkeypatch.setattr(sys.modules["backend.routes.call"], "start_reply",
                        live_call_turns.start_reply)
    mara, root, opening = _held()
    client = _client(live, mara)
    started = client.post("/api/call/start",
                          json={"node_id": opening.id}).get_json()
    turn = {"call_id": started["call_id"], "seconds": 2}
    first = client.post("/api/call/turn", json={
        **turn, "text": "I'm ready.", "parent_id": opening.id})
    assert first.status_code == 200, first.get_json()
    assert "then" not in first.get_json()
    _db.session.rollback()
    entry = _db.session.get(Node, first.get_json()["entry_id"])
    assert entry.started_from.startswith("call:")
    # Twenty minutes later (its start, as the server has it).
    call = live_call.read_call(started["call_id"], mara.id)
    monkeypatch.setattr(reflection_live, "used_seconds",
                        lambda *a, **k: 20 * 60 + 1)
    more = client.post("/api/call/turn", json={
        **turn, "text": "One more.", "parent_id": entry.id})
    assert more.get_json()["then"] == "record", more.get_json()
    assert asked[-1][-1] == "record"
    # Going on with that turn is allowed, another turn is not.
    again = client.post("/api/call/turn", json={
        **turn, "text": "One more thing.", "parent_id": entry.id,
        "replaces": more.get_json()["entry_id"]})
    assert again.status_code == 200, again.get_json()
    late = client.post("/api/call/turn", json={
        **turn, "text": "And", "parent_id": more.get_json()["entry_id"]})
    assert late.get_json()["code"] == "live_over"
    assert call.root == root.id
    assert _db.session.get(User, mara.id).free_period_started_at is None
