"""Errands (A.240) and Circles together, in the completion task itself: the
real generate_llm_response with a scripted provider, no model is called."""
from backend.models import Draft, Node
from backend.tests.errand_world import OFFER
from backend.tests.test_circles_task import (  # noqa: F401 (fixtures)
    _agentic_world, _db, _node, _resp, _ScriptedProvider, _sent, app,
    circles, _FakeSelf, generate_llm_response)
from backend.utils import errands


def _reply_to(entry, who):
    from backend.utils.llm_nodes import create_llm_placeholder
    llm_node, _ = create_llm_placeholder(
        entry.id, "gpt-5", who.id, ai_usage="chat", enqueue=False)
    _ScriptedProvider.reset([_resp(f"Yes.\n\n### Errand\n\n{OFFER}")])
    generate_llm_response(_FakeSelf(), entry.id, llm_node.id, "gpt-5", who.id)
    _db.session.expire_all()
    node = _db.session.get(Node, llm_node.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    return _sent(), Draft.query.filter_by(
        parent_id=node.id, label=errands.OFFER_LABEL).count()


def test_ones_own_branch_below_a_readers_reply(
        app, circles, monkeypatch):  # noqa: F811
    for name, value in (("ERRANDS_V1", True), ("ERRANDS_FOR_ALL", True)):
        monkeypatch.setitem(app.config, name, value)
    w = _agentic_world(share_path=False)
    anna, ben = w["anna"], w["ben"]
    his = _node(ben, w["entry"], "BENS ADVICE", privacy="circles")
    below = _node(anna, his, "ANNA ALONE BELOW IT")
    beside = _node(anna, w["p"], "ANNA IN HER SESSION")
    _db.session.commit()
    assert below.audience_root_id is None

    sent, offers = _reply_to(below, anna)
    assert "BENS ADVICE" in sent
    assert errands.NOT_AMONG_OTHERS in sent and offers == 0

    sent, offers = _reply_to(beside, anna)
    assert "BENS ADVICE" not in sent
    assert errands.NOT_AMONG_OTHERS not in sent and offers == 1


def test_a_session_of_ones_own_that_quotes_it(
        app, circles, monkeypatch):  # noqa: F811
    for name, value in (("ERRANDS_V1", True), ("ERRANDS_FOR_ALL", True)):
        monkeypatch.setitem(app.config, name, value)
    w = _agentic_world(share_path=False)
    anna, ben = w["anna"], w["ben"]
    his = _node(ben, w["entry"], "BENS ADVICE", privacy="circles")
    public = _node(ben, None, "BEN TO EVERYBODY", privacy="public")
    for quoted, words, may in ((his, "BENS ADVICE", False),
                               (public, "BEN TO EVERYBODY", True)):
        said = _node(anna, w["p"], f"He says {{quote:{quoted.id}}}")
        _db.session.commit()
        sent, offers = _reply_to(said, anna)
        assert words in sent
        assert (errands.NOT_AMONG_OTHERS in sent) is (not may)
        assert offers == int(may)
