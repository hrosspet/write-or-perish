"""A first reflection's first message is Loore's (the Beta walk of
2026-12-12: it was labelled with a model's name though no model wrote
it). The node JSON marks it ``by_loore`` wherever a thread or the Log
shows it, and the clients label it "Loore". Its stored model is
unchanged: the thread's next reply is still chosen from it
(utils/llm_nodes.resolve_chat_model reads the nearest earlier AI reply),
so the person's model is never switched.
"""
from backend.tests.test_free_period_gate import (  # noqa: F401 (fixture)
    _client, _held, real_app,
)
from backend.extensions import db as _db
from backend.models import Node


def _chat_model(app, other_than):
    from backend.utils.llm_nodes import is_chat_model
    for model_id in app.config.get("SUPPORTED_MODELS", {}):
        if model_id != other_than and is_chat_model(model_id):
            return model_id
    raise AssertionError("no chat model in the config")


def test_the_prepared_message_is_marked_and_the_threads_model_is_kept(real_app):
    from backend.utils.llm_nodes import effective_preferred_model
    mara, root, opening = _held()
    model_id = _chat_model(real_app, effective_preferred_model(mara))
    opening.llm_model = model_id
    _db.session.commit()
    answer = Node(user_id=mara.id, human_owner_id=mara.id,
                  parent_id=opening.id, node_type="user",
                  privacy_level="private", ai_usage="chat")
    answer.set_content("Yes, I am ready.")
    _db.session.add(answer)
    _db.session.commit()
    reply = Node(user_id=opening.user_id, human_owner_id=mara.id,
                 parent_id=answer.id, node_type="llm", llm_model=model_id,
                 llm_task_status="completed", privacy_level="private",
                 ai_usage="chat")
    reply.set_content("The question, word for word.")
    _db.session.add(reply)
    _db.session.commit()
    c = _client(real_app, mara)

    # The message itself, as the thread page has it.
    body = c.get(f"/api/nodes/{opening.id}").get_json()
    assert body["by_loore"] is True
    assert body["llm_model"] == model_id
    assert body["children"][0]["id"] == answer.id
    assert "by_loore" not in body["children"][0]
    # As a child (from the root) and as an ancestor (from the answer).
    body = c.get(f"/api/nodes/{root.id}").get_json()
    assert "by_loore" not in body
    assert body["children"][0]["by_loore"] is True
    assert body["children"][0]["llm_model"] == model_id
    body = c.get(f"/api/nodes/{answer.id}").get_json()
    by_id = {a["id"]: a for a in body["ancestors"]}
    assert by_id[opening.id]["by_loore"] is True
    assert "by_loore" not in by_id[root.id]
    # A reply a model wrote keeps its model's label.
    assert "by_loore" not in body["children"][0]
    assert body["children"][0]["llm_model"] == model_id

    # The model a new reply defaults to is still the thread's, from the
    # stored message (the reply under the answer, then the message itself).
    r = c.get(f"/api/nodes/{answer.id}/suggested-model")
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"suggested_model": model_id,
                            "source": "predecessor"}
    _db.session.delete(reply)
    _db.session.commit()
    r = c.get(f"/api/nodes/{answer.id}/suggested-model")
    assert r.get_json() == {"suggested_model": model_id,
                            "source": "predecessor"}
    # Stored as it was.
    assert _db.session.get(Node, opening.id).llm_model == model_id
