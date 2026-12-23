"""The turns of a session started from somebody's year (YEAR_V1) and the
training key: the note quotes entries, so the key is chosen after the
licence has heard of them. Assertions are on the key the provider was
actually handed (as in test_training_key_own_rows.py)."""
import pytest

from backend.extensions import db as _db
from backend.models import Node, YearReview
from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, generate_llm_response, _FakeSelf, _resp, _ScriptedProvider,
)
from backend.tests.test_training_key_payload import (  # noqa: F401
    keys, _keys_used, _payload, _train_chain,
)
from backend.utils import year_page as yp
from backend.utils.year_entries import fingerprint

WORDS = "The café gets a second key."


@pytest.fixture
def turn(app, keys, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "YEAR_V1", True)
    alice, system, user_node, llm_node = _train_chain("textmode")
    system.started_from = "year"
    entry = Node(user_id=alice.id, human_owner_id=alice.id,
                 node_type="user", privacy_level="private",
                 ai_usage="train")
    entry.set_content(WORDS)
    _db.session.add(entry)
    _db.session.flush()
    row = YearReview(user_id=alice.id, year=2026, state="done",
                     session_node_id=system.id)
    yp._store(row, {"passages": [{
        "id": "w1", "part": "wanted", "said": "SAID", "became": "open",
        "lead": {"node": entry.id, "words": WORDS}, "shown": []}],
        "question": {"text": "ASKED", "rests_on": [entry.id],
                     "read": {str(entry.id): fingerprint(WORDS)}}})
    _db.session.add(row)
    _db.session.commit()

    def run():
        _ScriptedProvider.reset([_resp("Hello.")])
        generate_llm_response(_FakeSelf(), user_node.id, llm_node.id,
                              "gpt-5", alice.id, source_mode="textmode")
        return _payload(0), _keys_used()
    return run, entry, row


def test_a_turn_with_a_chat_entry_goes_out_on_the_chat_key(turn):
    run, entry, row = turn
    entry.ai_usage = "chat"
    _db.session.commit()
    payload, used = run()
    assert WORDS in payload
    assert used == ["sk-chat"]


def test_the_entries_alone_are_enough_for_the_chat_key(turn):
    """The two reports are separate: with a row (wrongly) at train, the
    quoted entry still decides."""
    run, entry, row = turn
    entry.ai_usage, row.ai_usage = "chat", "train"
    _db.session.commit()
    assert run()[1] == ["sk-chat"]


def test_the_year_itself_keeps_the_turn_off_the_training_key(turn):
    """Every entry at train: the corrections, Loore's sentences and the
    question are the year's, and a year is never at train."""
    run, entry, row = turn
    payload, used = run()
    assert "SAID" in payload and used == ["sk-chat"]


def test_an_entry_set_to_none_is_not_in_the_next_turn(turn):
    run, entry, row = turn
    entry.ai_usage = "none"
    _db.session.commit()
    payload, used = run()
    assert WORDS not in payload and "SAID" not in payload
    assert used == ["sk-chat"]


@pytest.mark.parametrize("closed", [False, True])
def test_the_first_message_is_looked_at_before_a_turn(turn, closed):
    run, entry, row = turn
    root = _db.session.get(Node, row.session_node_id)
    message = Node.query.filter_by(parent_id=root.id).one()
    first = Node(user_id=message.user_id, human_owner_id=row.user_id,
                 parent_id=root.id, node_type="llm", llm_model="gpt-5",
                 privacy_level="private", ai_usage="chat")
    first.set_content("ASKED")
    _db.session.add(first)
    _db.session.flush()
    message.parent_id, row.opening_node_id = first.id, first.id
    entry.ai_usage = "none" if closed else "train"
    _db.session.commit()
    payload, _used = run()
    assert ("ASKED" in payload) is not closed
    assert ("What do you want in 2027?" in payload) is closed


def test_without_a_year_the_thread_is_as_before(turn, app, monkeypatch):  # noqa: F811
    run, entry, row = turn
    monkeypatch.setitem(app.config, "YEAR_V1", False)
    payload, used = run()
    assert WORDS not in payload and used == ["sk-train"]
