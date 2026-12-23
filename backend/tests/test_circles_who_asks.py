"""Circles: a request made in a shared thread says who asked, who reads the
answer and whom it is written to. The real generate_llm_response with a
scripted provider: no model is called."""
import pytest

from backend.tests.test_circles_only_thread import _ask, _only_thread, _two
from backend.tests.test_circles_task import (  # noqa: F401 (fixtures)
    _agentic_world, _node, _placeholder, _world, app, circles,
)
from backend.tests.test_retrieval_loop import (
    _FakeSelf, _mk_user, _resp, _ScriptedProvider, generate_llm_response,
)
from backend.extensions import db as _db
from backend.models import User
from backend.utils import circles as cz

pytestmark = pytest.mark.usefixtures("app", "circles")


def _reads(name):
    return (f"No user but @{name} reads it until they share it with the others. "
            f"Write it to @{name}: ")


NOT_TO_OTHERS = "you can write about the others, but do not address them."


def _messages():
    return _ScriptedProvider.calls[0]["messages"]


def _closing():
    """The request's last message, which no person wrote; what it says is
    said nowhere else."""
    messages = _messages()
    assert messages[-1]["role"] == "user"
    assert "author " not in messages[-1]["text"].split("[", 2)[1]
    assert not any("Write it to @" in m["text"] for m in messages[:-1])
    return messages[-1]["text"]


@pytest.mark.parametrize("only_thread", [False, True])
@pytest.mark.parametrize("who, under", [
    ("ben", "b"),            # a reader, under their own reply
    ("anna", "his"),         # the author, under a reader's reply
    ("anna", "entry"),       # the author, under the entry: nobody else wrote
])
def test_an_ordinary_shared_entry(who, under, only_thread):
    w = _world()
    w["his"] = _node(w["chidi"], w["entry"], "CHIDI ANSWERS", "circles")
    _db.session.commit()
    if only_thread:
        _only_thread(w["entry"])
    _ask(w[who], w[under])
    closing = _closing()
    assert _reads(who) in closing and NOT_TO_OTHERS in closing
    assert f'"GPT Five via @{who}"' in closing
    others = {"anna", "ben", "chidi"} - {who}
    assert not any(f"@{name}" in closing for name in others)


@pytest.mark.parametrize("who", ["anna", "ben"])
def test_a_thread_of_two(who):
    w = _two()
    _ask(w[who], w["his"])
    closing = _closing()
    assert _reads(who) in closing and NOT_TO_OTHERS in closing


@pytest.mark.parametrize("who", ["anna", "ben"])
def test_below_an_answer_that_was_shared(who):
    """Everybody reads the answer above; the new one is again only for the
    person who asks, whoever asked for the one above."""
    w = _two()
    gpt = User.query.filter_by(username="gpt-5").one()
    answer = _node(gpt, w["his"], "LOORE FOR ANNA", privacy="circles",
                   human_owner=w["anna"], node_type="llm", llm_model="gpt-5")
    _db.session.commit()
    _ask(w[who], answer)
    assert _messages()[-2]["role"] == (
        "assistant" if who == "anna" else "user")
    assert _reads(who) in _closing()


def test_a_reply_the_others_read_already_is_not_said_to_be_private():
    """One generated while it is shared (a reply from before every new one
    was Only me): still written to the person who asked."""
    w = _world()
    llm_node = _placeholder(w["b"], w["ben"], "gpt-5", "circles", "chat")
    llm_node.audience_root_id = w["entry"].id
    _db.session.commit()
    _ScriptedProvider.reset([_resp("ok")])
    generate_llm_response(_FakeSelf(), w["b"].id, llm_node.id, "gpt-5",
                          w["ben"].id)
    closing = _closing()
    assert "Write it to @ben: " in closing
    assert "No user but @ben" not in closing
    assert NOT_TO_OTHERS in closing


def test_in_a_session_it_comes_after_what_is_cached():
    w = _agentic_world(True)
    _mk_user("claude-x", twitter_id="llm-claude-x")
    _db.session.commit()
    key = cz.ai_reply_reads(w["entry"], w["ben"].id)[1]
    _ask(w["ben"], w["entry"], model="claude-x",
         meta=[{"name": cz.AI_READS_MARKER, "key": key}])
    assert _reads("ben") in _closing()
    raw = _ScriptedProvider.calls[0]["raw"]
    marked = [i for i, m in enumerate(raw)
              if any("cache_control" in b for b in m["content"])]
    assert marked and max(marked) < len(raw) - 1


def test_the_authors_private_question_below_a_readers_reply():
    """Her answer there is no reply of the thread and gets no name in it,
    but the reader's text is in the request."""
    w = _world()
    his = _node(w["chidi"], w["entry"], "CHIDI ANSWERS", "circles")
    note = _node(w["anna"], his, "ANNAS PRIVATE NOTE")
    _db.session.commit()
    assert _ask(w["anna"], note).audience_root_id is None
    assert "author chidi: CHIDI ANSWERS" in _messages()[-3]["text"]
    closing = _closing()
    assert "This reply is asked for by @anna. No user but @anna" in closing
    assert _reads("anna") in closing and NOT_TO_OTHERS in closing


@pytest.mark.parametrize("under, ends", [
    ("root", "author anna: ANNA PRIVATE ROOT"),
    ("her_ai", "[continue]"),
    ("private_note", "author anna: ANNAS PRIVATE NOTE"),
])
def test_in_ones_own_thread_nothing_is_added(under, ends):
    """Also in the author's private branch directly below their shared
    entry, where nobody else has written."""
    w = _world()
    w["private_note"] = _node(w["anna"], w["entry"], "ANNAS PRIVATE NOTE")
    _db.session.commit()
    _ask(w["anna"], w[under])
    sent = "\n".join(m["text"] for m in _messages())
    assert "Write it to" not in sent and "[This" not in sent
    assert _messages()[-1]["text"].endswith(ends)
