"""The mark of what an errand brought back from the web (WEB_INPUT, A.240):
such an entry is Chat at most and no request that holds it goes out on the
training key; what the person has written into memory from it doesn't carry
the mark on, as after a glean."""
import pytest

from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db, User)
from backend.models import Node, UserTodo
from backend.utils import privacy as p
from backend.utils.api_keys import (
    PayloadLicence, chain_inputs, determine_api_key_type)


@pytest.fixture
def ines(real_app):  # noqa: F811
    with real_app.app_context():
        user = User(username="ines", email="ines@example.org", approved=True,
                    default_ai_usage="train")
        model = User(username="m", twitter_id="llm-m")
        _db.session.add_all([user, model])
        _db.session.commit()
        user.model = model
        yield user


def entry(ines, parent=None, by=None, **kw):
    node = Node(user_id=(by or ines).id, human_owner_id=ines.id,
                parent_id=parent and parent.id, content="words",
                node_type="llm" if by else "user",
                **{"ai_usage": "train", **kw})
    _db.session.add(node)
    _db.session.commit()
    return node


def test_a_thread_with_a_result_in_it_goes_out_on_the_chat_key(ines):
    mine = entry(ines)
    assert determine_api_key_type([mine]) == "train"
    result = entry(ines, mine, ines.model, unlicensed_input="web")
    assert chain_inputs([mine, result]) == {"web"}
    assert determine_api_key_type([mine, result]) == "chat"
    assert p.effective_ai_usage(result) == "chat"
    assert p.never_train(result) and not p.train_refused(result)
    assert p.train_refused_message(result) == p.WEB_TRAIN_REFUSED_MESSAGE


def test_a_quoted_result_marks_the_payload(ines):
    result = entry(ines, by=ines.model, unlicensed_input="web")
    licence = PayloadLicence("train")
    licence.note_nodes([result.id])
    assert licence.key_type == "chat"
    assert licence.unlicensed_input == "web"


def test_one_mark_a_row_the_stricter_first():
    assert p.strongest_input({"web", "x_api"}) == "x_api"
    assert p.strongest_input({"web"}) == "web"
    assert p.strongest_input([None]) is None


def test_the_editor_refuses_train_with_the_right_words(real_app, ines):  # noqa: F811
    result = entry(ines, entry(ines), ines.model, unlicensed_input="web",
                   ai_usage="chat")
    client = real_app.test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = str(ines.id), True
    r = client.put(f"/api/nodes/{result.id}", json={
        "content": "words", "ai_usage": "train"})
    assert r.status_code == 400
    assert r.get_json() == {"error": p.WEB_TRAIN_REFUSED_MESSAGE,
                            "code": p.WEB_TRAIN_REFUSED_CODE}


def test_the_change_of_a_whole_thread_leaves_it_at_chat(real_app, ines):  # noqa: F811
    root = entry(ines, ai_usage="chat")
    result = entry(ines, root, ines.model, unlicensed_input="web",
                   ai_usage="chat")
    client = real_app.test_client()
    with client.session_transaction() as s:
        s["_user_id"], s["_fresh"] = str(ines.id), True
    body = client.put(f"/api/nodes/{root.id}", json={
        "content": "words", "ai_usage": "train",
        "apply_to_descendants": True}).get_json()
    _db.session.expire_all()
    assert _db.session.get(Node, root.id).ai_usage == "train"
    assert _db.session.get(Node, result.id).ai_usage == "chat"
    assert body["kept_from_train"] == 1
    assert body["kept_from_train_message"] == p.WEB_TRAIN_REFUSED_MESSAGE


def test_what_is_written_under_it_takes_the_threads_setting(ines):
    from backend.utils.llm_nodes import reply_ai_usage
    root = entry(ines)
    result = entry(ines, root, ines.model, unlicensed_input="web",
                   ai_usage="chat")
    assert reply_ai_usage(result, ines) == "train"


def test_memory_written_from_it_is_not_marked(ines):
    """Exactly as after a glean; X API input still is."""
    from backend.tasks.llm_completion import _written_from
    from backend.tasks.voice_todo_merge import _merge_input_mark
    mine = entry(ines)
    result = entry(ines, mine, ines.model, unlicensed_input="web")
    todo = UserTodo(user_id=ines.id, content="x", generated_by="m")
    assert _written_from(None, result, [mine, result]) is None
    assert _merge_input_mark(result, todo) is None
    fetched = entry(ines, by=ines.model, unlicensed_input="x_api")
    assert _written_from(None, result, [fetched, result]) == "x_api"


def test_a_dump_keeps_the_mark():
    from backend.utils import dump_rows
    assert dump_rows.mark({"unlicensed_input": "web"}) == "web"
    assert dump_rows.mark({"unlicensed_input": "other"}) is None
    assert not dump_rows.holds_x_api_input({"unlicensed_input": "web"})
