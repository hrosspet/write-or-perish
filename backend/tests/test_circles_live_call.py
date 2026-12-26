"""A live call in a thread shared with people (Circles). Where "Loore reads
only this thread", neither the call's warm-up nor its replies send the
person's profile and memory to the model."""
from datetime import datetime

import pytest

from backend.extensions import db as _db
from backend.models import Node, User
from backend.tests.test_circles_task import (  # noqa: F401 (fixtures)
    _agentic_world, _sent, app, circles)
from backend.tests.test_retrieval_loop import (
    _FakeSelf, _llm_task_mod, _mk_user, _resp, _ScriptedProvider)
from backend.utils import circles as cz, live_call_reply, live_call_turns
from backend.utils.live_call import CALL_MARKER, Call

pytestmark = pytest.mark.usefixtures("app", "circles")


@pytest.fixture
def warmed(monkeypatch):
    """The texts that a warm-up sends to the model."""
    sent = []

    def _call_anthropic(api_model, messages, api_key, **kw):
        sent.append("\n".join(
            b["text"] for m in messages for b in m["content"]))
        return _resp("x")
    monkeypatch.setattr(_ScriptedProvider, "_call_anthropic",
                        staticmethod(_call_anthropic), raising=False)
    from backend.utils import llm_nodes
    monkeypatch.setattr(llm_nodes, "voice_turn_model",
                        lambda parent, user, sent=None: "claude-x")
    return sent


def _world(only_thread):
    w = _agentic_world(share_path=False)
    _mk_user("claude-x", twitter_id="llm-claude-x")
    if only_thread:
        w["entry"].circle_loore_reads = cz.LOORE_READS_THREAD
    _db.session.commit()
    return w


@pytest.mark.parametrize("only_thread", [False, True])
def test_the_warm_up_of_a_call_there(warmed, only_thread):
    w = _world(only_thread)
    got = _llm_task_mod.prewarm_live_call(
        w["anna"].id, datetime.utcnow().isoformat(), w["entry"].id)
    if only_thread:
        assert (got["status"], warmed) == ("skipped", [])
    else:
        assert "ANNAS-PROFILE" in warmed[0] and "ANNAS-MEMORY" in warmed[0]


@pytest.mark.parametrize("only_thread", [False, True])
def test_the_reply_of_a_call_there(monkeypatch, only_thread):
    from backend.utils.llm_nodes import create_llm_placeholder
    monkeypatch.setattr(live_call_reply, "MODEL_CALL_THREADED", False)
    for name in ("_start_voice_tts_stream", "_dispatch_voice_tts"):
        monkeypatch.setattr(_llm_task_mod, name, lambda *a, **k: None)
    w = _world(only_thread)
    anna = _db.session.get(User, w["anna"].id)
    call = Call("c", anna.id, datetime.utcnow().replace(microsecond=0))
    entry = live_call_turns.new_entry(call, anna, "SAID IN THE CALL", w["entry"])
    _db.session.commit()
    assert entry.privacy_level == "private"
    reply, _ = create_llm_placeholder(
        entry.id, "gpt-5", anna.id, ai_usage="chat", enqueue=False,
        source_mode="voice", meta=[{"name": CALL_MARKER, "call": call.id}])
    _ScriptedProvider.reset([_resp("ok")])
    _llm_task_mod.generate_llm_response(
        _FakeSelf(), entry.id, reply.id, "gpt-5", anna.id, source_mode="voice",
        call={"started": call.started.isoformat(), "silent": False})
    sent = _sent()
    assert "SAID IN THE CALL" in sent and "ANNA SHARED TURN" in sent
    assert ("ANNAS-PROFILE" in sent) is not only_thread
    assert _db.session.get(Node, reply.id).privacy_level == "private"
