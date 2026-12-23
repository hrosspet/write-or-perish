"""Circles: "Loore reads only this thread", the sentence that says what an
AI reply was written with, and the last look before a request goes out.
The real generate_llm_response with a scripted provider: no model is
called."""
from datetime import datetime

import pytest

from backend.tests.test_circles_task import (  # noqa: F401 (fixtures)
    _agentic_world, _node, _placeholder, _run, _sent, _share_with, _world,
    app, circles,
)
from backend.tests.test_retrieval_loop import (
    _FakeSelf, _fresh, _llm_task_mod, _resp, _ScriptedProvider,
    generate_llm_response,
)
from backend.extensions import db as _db
from backend.models import Node, NodeReader
from backend.utils import circles as cz
from backend.utils.llm_nodes import (
    AIUsageRefused, create_llm_placeholder, reply_refusal)

pytestmark = pytest.mark.usefixtures("app", "circles")


def _only_thread(entry):
    entry.circle_loore_reads = cz.LOORE_READS_THREAD
    _db.session.commit()


def _ask(who, parent, model="gpt-5", run=True, **kwargs):
    llm_node, _ = create_llm_placeholder(
        parent.id, model, who.id, ai_usage="chat", enqueue=False, **kwargs)
    _ScriptedProvider.reset([_resp("ok")])
    if run:
        generate_llm_response(_FakeSelf(), parent.id, llm_node.id, model,
                              who.id)
    return _fresh(llm_node.id)


# ── The setting ─────────────────────────────────────────────────────────

def test_the_author_asks_and_nothing_above_the_entry_is_read():
    w = _world()
    before = _ask(w["anna"], w["entry"])
    assert "ANNA PRIVATE ROOT" in _sent()       # as decided in November
    assert not (cz.written_with(before) or {})["thread_only"]
    _only_thread(w["entry"])
    _ask(w["anna"], w["entry"])
    sent = _sent()
    assert "ANNA SHARED ENTRY" in sent and "ANNA PRIVATE" not in sent
    assert _llm_task_mod.ONLY_THIS_THREAD_NOTE in sent


@pytest.mark.parametrize("who", ["anna", "ben"])
def test_no_prompt_of_the_thread_fills_or_turns_on_anything(who):
    w = _agentic_world(share_path=True)
    asked = _run(w, w[who])
    assert "-PROFILE" in asked and _ScriptedProvider.calls[0]["tools"]
    _only_thread(w["entry"])
    sent = _run(w, w[who])
    assert "ANNA SHARED TURN" in sent
    for held in ("THE-PROMPT", "PROFILE", "MEMORY", "profile="):
        assert held not in sent
    assert not _ScriptedProvider.calls[0]["tools"]
    # There is nothing to agree to first.
    assert cz.ai_reply_reads_info(w["entry"], w[who].id) == {
        "ai_reads": [], "ai_reads_key": "", "ai_reads_older_default": False}


def test_a_prompt_a_reader_writes_into_the_thread_fills_nothing():
    """Whatever prompt somebody puts under the entry: a session prompt
    with its key, one without a key, placeholders typed in a reply."""
    from backend.models import UserProfile
    w = _agentic_world(share_path=False)
    _only_thread(w["entry"])
    ben = w["ben"]
    prompt = _node(ben, w["entry"], "MY-PROMPT {user_profile} {user_memory}")
    prompt.prompt_key = "textmode"
    typed = _node(ben, prompt, "TYPED [{user_profile}] [{user_recent}] "
                               "[{user_todo}] "
                               "[{user_export?max_export_tokens=1000}]")
    _db.session.commit()
    assert UserProfile.query.filter_by(user_id=ben.id).count() == 1
    node = _ask(ben, typed, source_mode="textmode")
    sent = _sent()
    assert "TYPED [] [] [] []" in sent
    assert "MY-PROMPT" not in sent and "BENS-PROFILE" not in sent
    assert not _ScriptedProvider.calls[0]["tools"]
    # What he typed under his own prompt is his alone until he shares it.
    assert cz.written_with_line(node) == (
        "Loore wrote this with one of your private entries in view.")


def test_a_quote_resolves_only_when_everybody_can_read_it():
    w = _world()
    _only_thread(w["entry"])
    ben = w["ben"]
    secret = _node(ben, None, "BENS PRIVATE NOTE")
    note = _node(ben, w["b"], "see {quote:%d} and {quote:%d}"
                 % (secret.id, w["b"].id))
    _db.session.commit()
    _ask(ben, note)
    sent = _sent()
    assert "BENS PRIVATE NOTE" not in sent
    assert "{quote:%d}" % secret.id in sent
    assert sent.count("BEN ASKS") == 2


def test_an_only_me_note_below_the_entry_is_in_the_thread_for_its_writer():
    """Also the author's own: a reply asked for there could be shared
    after the note is."""
    w = _world()
    note = _node(w["anna"], w["entry"], "ANNAS ONLY ME NOTE")
    _db.session.commit()
    assert _ask(w["anna"], note, run=False).audience_root_id is None
    _only_thread(w["entry"])
    node = _ask(w["anna"], note)
    assert node.audience_root_id == w["entry"].id
    sent = _sent()
    assert "ANNAS ONLY ME NOTE" in sent and "ANNA PRIVATE" not in sent


def test_a_change_after_the_request_only_narrows():
    w = _world()
    _only_thread(w["entry"])
    asked = _ask(w["anna"], w["entry"], run=False)
    w["entry"].circle_loore_reads = None
    _db.session.commit()
    generate_llm_response(_FakeSelf(), w["entry"].id, asked.id, "gpt-5",
                          w["anna"].id)
    assert "ANNA PRIVATE" not in _sent()
    asked = _ask(w["anna"], w["entry"], run=False)
    _only_thread(w["entry"])
    generate_llm_response(_FakeSelf(), w["entry"].id, asked.id, "gpt-5",
                          w["anna"].id)
    assert "ANNA PRIVATE" not in _sent()


def test_an_entry_above_that_keeps_ai_out_does_not_refuse():
    w = _world()
    w["root"].ai_usage = "none"
    _db.session.commit()
    assert reply_refusal(w["entry"], w["anna"].id, "chat") is not None
    _only_thread(w["entry"])
    assert reply_refusal(w["entry"], w["anna"].id, "chat") is None
    w["entry"].ai_usage = "none"
    _db.session.commit()
    assert reply_refusal(w["entry"], w["anna"].id, "chat") is not None


def test_a_reply_set_to_none_is_not_sent():
    w = _world()
    _only_thread(w["entry"])
    _ask(w["ben"], w["b"])
    assert "CHIDI SAYS CHAT" in _sent() and "CHIDI SAYS NONE" not in _sent()


def test_glean_has_no_place_there(monkeypatch):
    import backend.utils.llm_nodes as ln
    w = _world()
    _only_thread(w["entry"])
    monkeypatch.setattr(ln, "reply_read_turn", lambda *a, **k: "read")
    count = Node.query.count()
    with pytest.raises(AIUsageRefused) as refused:
        create_llm_placeholder(w["b"].id, "gpt-5", w["ben"].id,
                               enqueue=False)
    assert refused.value.message == cz.GLEAN_IN_THREAD_MESSAGE
    assert Node.query.count() == count


def test_the_training_key_is_never_used_in_a_shared_thread():
    """Everybody and every entry at Train: still the chat key."""
    w = _world()
    w["c_none"].ai_usage = "train"
    for setting in (None, cz.LOORE_READS_THREAD):
        w["entry"].circle_loore_reads = setting
        _db.session.commit()
        for who, parent in (("anna", "entry"), ("ben", "b")):
            _ask(w[who], w[parent])
            keys = _ScriptedProvider.calls[0]["api_keys"].values()
            assert "sk-chat" in keys
            assert not {"sk-train", "ant-train"} & set(keys)


# ── Right before the request ────────────────────────────────────────────

def _set(row, **values):
    """Written past the session's objects, as another request would."""
    type(row).query.filter_by(id=row.id).update(
        values, synchronize_session=False)


def _entry_taken_back(w):
    _set(w["entry"], privacy_level="private")
    NodeReader.query.filter_by(node_id=w["entry"].id).delete()


def _reader_removed(w):
    NodeReader.query.filter_by(
        node_id=w["entry"].id, user_id=w["ben"].id).delete()


def _reply_deleted(w):
    _set(w["c_chat"], deleted_at=datetime.utcnow())


def _reply_none(w):
    _set(w["c_chat"], ai_usage="none")


def _account_none(w):
    _set(w["chidi"], default_ai_usage="none")


def _account_leaving(w):
    _set(w["chidi"], deleted_at=datetime.utcnow())


def _reply_gone(w):
    from sqlalchemy import text
    _db.session.execute(text("UPDATE node SET parent_id=NULL WHERE id=:i"),
                        {"i": w["b"].id})
    _db.session.execute(text("DELETE FROM node WHERE id=:i"),
                        {"i": w["c_chat"].id})


@pytest.mark.parametrize("setting", [None, "thread"])
@pytest.mark.parametrize("change", [
    _entry_taken_back, _reader_removed, _reply_deleted, _reply_none,
    _account_none, _account_leaving, _reply_gone])
def test_a_change_while_the_prompt_is_built_stops_the_request(
        change, setting, monkeypatch):
    """The thread changes after the prompt is assembled, a moment before
    it is sent: nothing goes out, and ben is told in one sentence."""
    w = _world()
    w["entry"].circle_loore_reads = setting
    _db.session.commit()
    real = _llm_task_mod.assembled_prompt_size

    def then_changed(*args, **kwargs):
        size = real(*args, **kwargs)
        change(w)
        _db.session.commit()
        return size
    monkeypatch.setattr(_llm_task_mod, "assembled_prompt_size", then_changed)
    asked = _ask(w["ben"], w["b"], run=False)
    try:
        generate_llm_response(_FakeSelf(), w["b"].id, asked.id, "gpt-5",
                              w["ben"].id)
    except Exception as e:  # noqa: BLE001 - the task re-raises
        assert str(e) == cz.THREAD_CHANGED
    assert _ScriptedProvider.calls == []
    node = _fresh(asked.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == cz.THREAD_CHANGED


def test_a_quoted_shared_entry_is_looked_at_again_too(monkeypatch):
    """anna quotes ben's reply in a private entry of her own; he takes the
    reply back while her request is being built."""
    w = _world()
    note = _node(w["anna"], None, "I think of {quote:%d}" % w["b"].id)
    _db.session.commit()
    _ask(w["anna"], note)
    assert "BEN ASKS" in _sent()
    real = _llm_task_mod.assembled_prompt_size

    def then_taken_back(*args, **kwargs):
        size = real(*args, **kwargs)
        _set(w["b"], privacy_level="private")
        _db.session.commit()
        return size
    monkeypatch.setattr(
        _llm_task_mod, "assembled_prompt_size", then_taken_back)
    asked = _ask(w["anna"], note, run=False)
    try:
        generate_llm_response(_FakeSelf(), note.id, asked.id, "gpt-5",
                              w["anna"].id)
    except Exception as e:  # noqa: BLE001
        assert str(e) == cz.THREAD_CHANGED
    assert _ScriptedProvider.calls == []


def test_what_cannot_be_placed_is_not_allowed():
    w = _world()
    ben, entry = w["ben"].id, w["entry"].id
    assert cz.request_still_allowed(entry, ben, {entry, w["b"].id})
    assert not cz.request_still_allowed(entry, ben, set())
    assert not cz.request_still_allowed(entry, ben, {entry, 999999})
    assert not cz.request_still_allowed(entry, ben, {w["root"].id})
    assert not cz.request_still_allowed(999999, ben, {entry})


# ── "Loore wrote this with ..." ─────────────────────────────────────────

def test_the_sentence_names_what_the_request_held():
    w = _world()
    # Her private entry and the private AI reply above the shared entry.
    line = cz.written_with_line(_ask(w["anna"], w["entry"]))
    assert line == "Loore wrote this with 2 of your private entries in view."
    # ben's holds the thread only, and the thread's people all read it.
    line = cz.written_with_line(_ask(w["ben"], w["b"]))
    assert line == cz.WRITTEN_WITH_NOTHING_PRIVATE
    _only_thread(w["entry"])
    line = cz.written_with_line(_ask(w["anna"], w["entry"]))
    assert line == cz.WRITTEN_WITH_THREAD


def test_the_sentence_names_the_askers_own_documents():
    w = _agentic_world(share_path=True)
    _run(w, w["ben"])
    # ben has a profile and no memory: only the profile was there.
    assert cz.written_with_line(_fresh(w["last"])) == (
        "Loore wrote this with your profile in view.")
    _run(w, w["anna"])
    assert cz.written_with_line(_fresh(w["last"])) == (
        "Loore wrote this with your profile and memory in view.")


def test_the_sentence_says_what_was_looked_up():
    w = _world()
    node = _ask(w["ben"], w["b"])
    cz.record_written_with(node, own=["profile"], nodes=[w["b"].id],
                           tools={"semantic_search", "read_artifact"})
    assert cz.written_with_line(node) == (
        "Loore wrote this with your profile in view. It also looked things "
        "up in your entries and documents.")
    cz.record_written_with(node, nodes=[w["b"].id], tools={"read_full"})
    assert cz.written_with_line(node) == (
        "Loore looked things up in your entries.")


def test_no_record_is_said_and_never_taken_for_nothing():
    w = _world()
    old = _node(w["gpt"], w["b"], "OLD REPLY", human_owner=w["ben"],
                node_type="llm", llm_model="gpt-5")
    _db.session.commit()
    assert cz.written_with_line(old) == cz.WRITTEN_WITH_UNKNOWN
    old.written_with = "not json"
    assert cz.written_with_line(old) == cz.WRITTEN_WITH_UNKNOWN
    # Asked for and not made yet.
    waiting = _ask(w["ben"], w["b"], run=False)
    assert cz.written_with_line(waiting) == cz.WRITTEN_WITH_UNKNOWN
    assert cz.written_with_line(w["b"]) is None


def test_the_sentence_follows_what_is_shared_now():
    w = _world()
    note = _node(w["ben"], w["b"], "BENS ONLY ME QUESTION")
    _db.session.commit()
    node = _ask(w["ben"], note)
    assert cz.written_with_line(node) == (
        "Loore wrote this with one of your private entries in view.")
    note.privacy_level = "circles"
    note.audience_root_id = w["entry"].id
    _db.session.commit()
    assert cz.written_with_line(node) == cz.WRITTEN_WITH_NOTHING_PRIVATE


def test_the_record_holds_no_text():
    w = _agentic_world(share_path=True)
    _run(w, w["ben"])
    stored = _fresh(w["last"]).written_with
    assert "ANNA" not in stored and "BENS" not in stored


# ── In a thread Loore opened for two ────────────────────────────────────

def _two():
    """anna and ben, who have never met, each with a profile, a memory and
    a private entry; the thread Loore opened for them; a reply of each."""
    from backend.models import UserProfile
    from backend.tests.test_retrieval_loop import _mk_artifact, _mk_user
    from backend.utils.thread_of_two import open_thread_of_two
    people = {}
    for name in ("anna", "ben"):
        u = people[name] = _mk_user(
            name, approved=True, plan="alpha", default_ai_usage="train",
            preferred_model="gpt-5")
        profile = UserProfile(user_id=u.id, generated_by="test",
                              ai_usage="chat")
        profile.set_content(f"SECRET-{name}-PROFILE")
        _db.session.add(profile)
        _mk_artifact(u.id, "memory", f"SECRET-{name}-MEMORY")
        people[f"{name}s_own"] = _node(
            u, None, f"SECRET-{name}-ENTRY", ai_usage="train")
    _mk_user("gpt-5", twitter_id="llm-gpt-5")
    entry = open_thread_of_two(people["anna"], people["ben"],
                               "FOR-ANNA", "FOR-BEN")
    hers = _node(people["anna"], entry, "ANNA-ANSWERS", privacy="circles",
                 ai_usage="train")
    his = _node(people["ben"], hers, "BEN-ANSWERS", privacy="circles",
                ai_usage="train")
    _db.session.commit()
    return dict(people, entry=entry, hers=hers, his=his)


@pytest.mark.parametrize("who,under", [("anna", "hers"), ("ben", "his")])
@pytest.mark.parametrize("key", [None, "textmode", "voice", "my_own"])
def test_two_strangers_and_whatever_prompt_somebody_puts_there(
        who, under, key):
    """A prompt node of any kind, everybody's or the asker's alone, that
    names every document there is: nothing is filled, no tool is offered,
    the training key is not used, and nothing private of either leaves."""
    from backend.models import NodeContextArtifact, UserPrompt
    w = _two()
    asker, parent = w[who], w[under]
    everything = " ".join("{%s}" % p for p in (
        "user_profile", "user_memory", "user_intentions", "user_todo",
        "user_scratchpad", "user_recent", "user_recent_raw",
        "user_ai_preferences", "user_artifacts_index"))
    if key is not None:
        for level in ("circles", "private"):
            prompt = UserPrompt(user_id=asker.id, prompt_key=key,
                                title="Mine", generated_by="user")
            prompt.set_content(f"PROMPT {everything}")
            _db.session.add(prompt)
            _db.session.flush()
            parent = _node(asker, parent, "x", privacy=level,
                           ai_usage="train")
            parent.prompt_key = key
            _db.session.add(NodeContextArtifact(
                node_id=parent.id, artifact_type="prompt",
                artifact_id=prompt.id))
    parent = _node(asker, parent, f"QUESTION {everything} {{quote:%d}}"
                   % w[f"{who}s_own"].id, ai_usage="train")
    _db.session.commit()
    for mode in (None, "textmode", "voice"):
        node = _ask(asker, parent, source_mode=mode)
        sent = _sent()
        assert "FOR-ANNA" in sent and "FOR-BEN" in sent
        assert "ANNA-ANSWERS" in sent and "QUESTION" in sent
        assert "author Loore: " in sent
        assert "SECRET" not in sent and "PROMPT" not in sent
        assert "loore-introductions" not in sent
        call = _ScriptedProvider.calls[0]
        assert not call["tools"]
        assert "sk-train" not in call["api_keys"].values()
        # The question is the asker's alone until they share it.
        assert cz.written_with_line(node) == (
            "Loore wrote this with one of your private entries in view.")
        assert node.privacy_level == "private"


def test_a_tool_the_model_calls_there_anyway_is_not_run():
    w = _two()
    llm_node, _ = create_llm_placeholder(
        w["his"].id, "gpt-5", w["ben"].id, ai_usage="chat", enqueue=False,
        source_mode="textmode")
    _ScriptedProvider.reset([
        _resp("ANSWER", tool_calls=[{
            "id": "1", "name": "semantic_search",
            "input": {"query": "SECRET"}}]), _resp("second")])
    generate_llm_response(_FakeSelf(), w["his"].id, llm_node.id, "gpt-5",
                          w["ben"].id, source_mode="textmode")
    assert len(_ScriptedProvider.calls) == 1
    assert _fresh(llm_node.id).get_content() == "ANSWER"


def test_the_account_of_either_keeps_ai_out(monkeypatch):
    from backend.utils.thread_of_two import ONE_KEEPS_AI_OUT
    w = _two()
    assert reply_refusal(w["his"], w["ben"].id, "chat") is None
    _set(w["anna"], default_ai_usage="none")
    _db.session.commit()
    _db.session.expire_all()
    refused = reply_refusal(w["his"], w["ben"].id, "chat")
    assert refused.message == ONE_KEEPS_AI_OUT
    assert not cz.request_still_allowed(
        w["entry"].id, w["ben"].id, {w["entry"].id, w["his"].id})


def test_a_reply_set_to_none_there_is_left_out():
    w = _two()
    w["hers"].ai_usage = "none"
    _db.session.commit()
    _ask(w["ben"], w["his"])
    assert "BEN-ANSWERS" in _sent() and "ANNA-ANSWERS" not in _sent()


def test_a_thread_closed_to_the_asker_says_so():
    from backend.models import NodeReader
    from backend.utils.llm_nodes import CIRCLE_CLOSED_MESSAGE
    w = _two()
    NodeReader.query.filter_by(
        node_id=w["entry"].id, user_id=w["ben"].id).delete()
    _db.session.commit()
    _db.session.expire_all()
    refused = reply_refusal(w["his"], w["ben"].id, "chat")
    assert refused.message == CIRCLE_CLOSED_MESSAGE


# ── A reply in between was taken back ───────────────────────────────────

def _taken_back(node):
    node.privacy_level = "private"
    _db.session.commit()
    _db.session.expire_all()


def test_below_a_reply_the_other_took_back_loore_answers_from_the_rest():
    """anna wrote under ben's reply, and he takes his back: asked under
    hers, Loore reads the opening, her replies and nothing of his, and is
    told that something was there. As often as she asks."""
    w = _two()
    mine = _node(w["anna"], w["his"], "ANNA-LATER", privacy="circles",
                 ai_usage="train")
    _taken_back(w["his"])
    for _ in range(2):
        node = _ask(w["anna"], mine)
        assert node.llm_task_status == "completed", node.llm_task_error
        sent = _sent()
        assert "BEN-ANSWERS" not in sent
        at = [sent.index(t) for t in (
            "FOR-ANNA", "ANNA-ANSWERS", _llm_task_mod.TAKEN_BACK_NOTICE,
            "ANNA-LATER")]
        assert at == sorted(at)
        assert sent.count(_llm_task_mod.TAKEN_BACK_NOTICE) == 1
        assert "SECRET" not in sent
        assert w["his"].id not in cz.written_with(node)["nodes"]
        assert cz.written_with_line(node) == cz.WRITTEN_WITH_THREAD
    # For him, who still reads what he took back, it is no gap.
    _ask(w["ben"], mine)
    assert "BEN-ANSWERS" in _sent()
    assert _llm_task_mod.TAKEN_BACK_NOTICE not in _sent()


def test_two_gaps_and_one_right_below_the_opening():
    w = _two()
    first = _node(w["ben"], w["entry"], "BEN-ONE", privacy="circles")
    second = _node(w["ben"], first, "BEN-TWO", privacy="circles")
    mine = _node(w["anna"], second, "ANNA-ONE", privacy="circles")
    third = _node(w["ben"], mine, "BEN-THREE", privacy="circles")
    last = _node(w["anna"], third, "ANNA-TWO", privacy="circles")
    for n in (first, second, third):
        _taken_back(n)
    assert _ask(w["anna"], last).llm_task_status == "completed"
    sent = _sent()
    assert "FOR-BEN" in sent and "ANNA-ONE" in sent and "ANNA-TWO" in sent
    assert "BEN-ONE" not in sent and "BEN-T" not in sent
    # Two in a row are one gap.
    assert sent.count(_llm_task_mod.TAKEN_BACK_NOTICE) == 2


def test_her_own_question_below_a_gap_is_still_asked_in_the_thread():
    """What she wrote for herself there has no pointer to the thread; the
    rules of the thread hold all the same: chat keys, None of either."""
    from backend.utils.llm_nodes import (
        in_others_shared_thread, reply_refusal)
    from backend.utils.thread_of_two import ONE_KEEPS_AI_OUT
    w = _two()
    mine = _node(w["anna"], w["his"], "ANNA-LATER", ai_usage="train")
    under = _node(w["anna"], mine, "ANNA-QUESTION", ai_usage="train")
    _taken_back(w["his"])
    assert in_others_shared_thread(under, w["anna"].id)
    node = _ask(w["anna"], under)
    assert node.llm_task_status == "completed", node.llm_task_error
    assert node.audience_root_id == w["entry"].id and node.ai_usage == "chat"
    assert "FOR-ANNA" in _sent() and "BEN-ANSWERS" not in _sent()
    w["ben"].default_ai_usage = "none"
    _db.session.commit()
    assert reply_refusal(
        under, w["anna"].id, "chat").message == ONE_KEEPS_AI_OUT


def test_a_reply_set_to_none_above_a_gap_is_left_out():
    w = _two()
    mine = _node(w["anna"], w["his"], "ANNA-LATER", privacy="circles")
    _set(w["hers"], ai_usage="none")
    _taken_back(w["his"])
    assert _ask(w["anna"], mine).llm_task_status == "completed"
    assert "ANNA-ANSWERS" not in _sent()
    assert "FOR-ANNA" in _sent()


def test_in_the_discussion_above_the_entry_too():
    """The author shared what led up to her entry: a question under that
    part, beside the entry, is answered from what was shared of it."""
    w = _world()
    for n in (w["root"], w["her_ai"]):
        n.privacy_level = "circles"
        n.audience_root_id = w["entry"].id
    beside = _node(w["ben"], w["her_ai"], "BEN BESIDE", privacy="circles")
    beside.audience_root_id = w["entry"].id
    _only_thread(w["entry"])
    node = _ask(w["ben"], beside)
    assert node.llm_task_status == "completed", node.llm_task_error
    sent = _sent()
    assert "ANNA PRIVATE ROOT" in sent and "BEN BESIDE" in sent
    assert "ANNA SHARED ENTRY" not in sent
    # What is not shared above it stays out, with everything above that.
    _taken_back(w["her_ai"])
    assert _ask(w["ben"], beside).llm_task_status == "completed"
    assert "ANNA PRIVATE" not in _sent() and "BEN BESIDE" in _sent()


# ── "from this thread only" is said only where it is so ─────────────────

def test_an_own_reply_taken_back_is_named_where_the_answer_is_shared():
    """ben takes his first reply back and asks under his second: Loore read
    the first too, which anna can't."""
    w = _two()
    second = _node(w["ben"], w["his"], "BEN SAYS THIS", privacy="circles")
    _taken_back(w["his"])
    node = _ask(w["ben"], second)
    assert "BEN-ANSWERS" in _sent()
    assert cz.written_with_line(node) == (
        "Loore wrote this with one of your private entries in view.")
    # Shared again, it is the thread's.
    w["his"].privacy_level = "circles"
    _db.session.commit()
    assert cz.written_with_line(node) == cz.WRITTEN_WITH_THREAD


def test_a_reply_taken_back_after_the_answer_is_named_too():
    w = _two()
    node = _ask(w["anna"], w["his"])
    assert cz.written_with_line(node) == cz.WRITTEN_WITH_THREAD
    _taken_back(w["his"])
    assert cz.written_with_line(node) == (
        "Loore wrote this with an entry in view that not everybody here "
        "can read.")


def test_a_public_entry_quoted_from_elsewhere_is_not_this_thread():
    w = _two()
    public = _node(w["ben"], None, "BEN IN PUBLIC", privacy="public")
    asks = _node(w["ben"], w["his"], "See {quote:%d}" % public.id,
                 privacy="circles")
    _db.session.commit()
    node = _ask(w["ben"], asks)
    assert "BEN IN PUBLIC" in _sent()
    assert cz.written_with_line(node) == cz.WRITTEN_WITH_NOTHING_PRIVATE
