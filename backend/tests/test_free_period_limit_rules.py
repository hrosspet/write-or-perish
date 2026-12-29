"""The free period that starts per person (#849): what holds the first
reflection to its limit before the start, through the real app's gate.

- The limit is counted per account, over every first-reflection thread
  it has (deleted ones included), so a thread made again starts where the
  last one ended.
- Before the start, the reflection's entries cannot be edited, deleted or
  published; withdrawing one from the AI stays possible. The text of its
  prompt can be edited in the thread, as any thread's prompt (Peter,
  2026-12-18).
- A recording's calls name the thread they were started in; a Voice turn
  names the reflection; a draft's every id is in it.
- Speech is made once a node before the start; a run that failed is
  asked for again once.
- A new entry that is not private is refused with a sentence of its own.
- A long entry in parts gets its reply under its last part only.
- The Voice turn that takes recorded time past its allowance gets the
  reply that closes the reflection.
- The first message is compared with the question once.
- Recorded time is measured from the recording sessions; one recording at
  a time; a recording's audio is taken while the recorded time lasts.
- Interrupted recordings offered before the start are the reflection's.
"""
from datetime import datetime, timedelta

from backend.tests.test_free_period_gate import (  # noqa: F401 (fixture)
    _client, _gate, _held, real_app,
)
from backend.extensions import db as _db
from backend.models import (
    APICostLog, CohortInvitation, Draft, Node, NodeTranscriptChunk, User,
)


def _write(user, parent_id, text="a turn"):
    w = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
             node_type="user", privacy_level="private", ai_usage="chat")
    w.set_content(text)
    _db.session.add(w)
    _db.session.commit()
    return w


def _refused(body, reason=None):
    assert body is not None
    assert body["error"] == "free_period_not_started", body
    assert body.get("reason") == reason
    return True


def test_the_limit_is_counted_per_account_not_per_thread(real_app):
    from backend.utils import free_period
    from backend.utils.cohort import forget_cohort_cache
    mara, root, opening = _held()
    inv = CohortInvitation.query.first()
    inv.set_first_message("Welcome. Are you ready for the question?")
    _db.session.commit()
    real_app.config["FIRST_REFLECTION_TURNS"] = 1
    # Two turns, a second apart: a write made exactly PART_STEP after the one
    # it follows would count as the next part of a long entry.
    parent = opening
    for _ in range(2):
        parent = _at(_write(mara, parent.id),
                     parent.created_at + timedelta(seconds=1))
    assert free_period.reflection_usage(mara).reached
    # Its thread cannot be deleted before the start.
    r = _client(real_app, mara).delete(f"/api/nodes/{root.id}")
    assert r.status_code == 402
    assert _db.session.get(Node, root.id).deleted_at is None
    # Were it gone all the same, a thread made again starts where the old
    # one ended.
    _db.session.get(Node, root.id).deleted_at = datetime.utcnow()
    _db.session.commit()
    r = _client(real_app, mara).post("/api/cohort/reflection/start",
                                     json={"mode": "text"})
    assert r.status_code in (200, 202), r.get_json()
    forget_cohort_cache()
    _db.session.expire_all()
    mara = _db.session.get(User, mara.id)
    inv = CohortInvitation.query.first()
    assert inv.reflection_node_id != root.id
    assert free_period.reflection_usage(mara).reached
    assert _refused(_gate(real_app, mara, "POST", "/api/nodes/",
                          json={"parent_id": inv.reflection_reply_node_id,
                                "content": "x"}), "first_reflection_limit")
    w = _write(mara, inv.reflection_reply_node_id)
    assert not free_period.reply_allowed(mara, w.id)


def test_entries_cannot_be_edited_deleted_or_published(real_app):
    mara, root, opening = _held()
    w = _write(mara, opening.id, "my words")
    for body in ({"content": "my words", "privacy_level": "public"},
                 {"content": "my words", "privacy_level": "circles"},
                 {"content": "other words"},
                 {"content": "my words", "ai_usage": "train"},
                 {"content": "my words", "regenerate_tts": True}):
        assert _refused(_gate(real_app, mara, "PUT", f"/api/nodes/{w.id}",
                              json=body)), body
    # An entry's text stays as it is, also when the request says to detach
    # a prompt (only the thread's own prompt node may change its text).
    assert _refused(_gate(real_app, mara, "PUT", f"/api/nodes/{w.id}",
                          json={"content": "other words",
                                "detach_prompt": True}))
    # The prompt node's privacy, Train and speech keep the rule.
    for body in ({"content": "a new prompt", "privacy_level": "public"},
                 {"content": "a new prompt", "ai_usage": "train"},
                 {"content": "a new prompt", "regenerate_tts": True}):
        assert _refused(_gate(real_app, mara, "PUT", f"/api/nodes/{root.id}",
                              json={**body, "detach_prompt": True})), body
    assert _refused(_gate(real_app, mara, "DELETE", f"/api/nodes/{w.id}"))
    assert _refused(_gate(real_app, mara, "GET",
                          f"/api/nodes/{w.id}/delete-impact"))
    # Through the real app: nothing changed.
    r = _client(real_app, mara).put(f"/api/nodes/{w.id}", json={
        "content": "my words", "privacy_level": "public"})
    assert r.status_code == 402
    _db.session.expire_all()
    assert _db.session.get(Node, w.id).privacy_level == "private"
    # Withdrawing an entry from the AI stays possible.
    assert _gate(real_app, mara, "PUT", f"/api/nodes/{w.id}",
                 json={"content": "my words", "ai_usage": "none"}) is None


def test_her_prompt_is_edited_in_the_thread_before_the_start(real_app):
    """Peter, 2026-12-18: the first reflection's prompt is edited in its
    thread like any thread's prompt, for that thread only; before the
    start too, with its privacy and AI usage under the gate's rule. The
    thread stays her first reflection: its limit and its calls go on."""
    from backend.utils import free_period
    from backend.utils.cohort import forget_cohort_cache
    mara, root, opening = _held()
    body = {"content": "My own prompt. Ask me about boats.",
            "privacy_level": "private", "ai_usage": "chat",
            "detach_prompt": True}
    assert _gate(real_app, mara, "PUT", f"/api/nodes/{root.id}",
                 json=body) is None
    r = _client(real_app, mara).put(f"/api/nodes/{root.id}", json=body)
    assert r.status_code == 200, r.get_json()
    forget_cohort_cache()
    _db.session.expire_all()
    edited = _db.session.get(Node, root.id)
    assert edited.get_content() == "My own prompt. Ask me about boats."
    assert edited.get_prompt_key() == "cohort_first_reflection"
    mara = _db.session.get(User, mara.id)
    refl = free_period.first_reflection(mara)
    assert refl is not None and refl.root_id == root.id
    # Edited again (no prompt version is linked any more): the same rule.
    again = {"content": "Shorter.", "privacy_level": "private",
             "ai_usage": "chat"}
    r = _client(real_app, mara).put(f"/api/nodes/{root.id}", json=again)
    assert r.status_code == 200, r.get_json()
    # Her turns there are counted as before: the prompt is not one.
    usage = free_period.reflection_usage(mara)
    assert usage.turns == 0 and usage.writes == 0
    # The reply under the opening is still asked for in her thread.
    assert _gate(real_app, mara, "POST", "/api/nodes/",
                 json={"parent_id": opening.id, "content": "Yes.",
                       "privacy_level": "private"}) is None


def test_her_prompt_edit_before_the_start_brings_in_nothing_beyond_loores(
        real_app):
    """Before the start, an edit of the prompt in the thread may hold the
    tokens Loore's filled prompt holds ({user_profile} and
    {user_intentions}, once each) and no other: nothing it would expand
    into other text (a quote, an export, the archive's tweets, the to-do
    list), in any form, nor Loore's own tokens more often."""
    from collections import Counter
    from backend.utils.cohort import reflection_prompt_tokens
    assert reflection_prompt_tokens() == Counter(
        {"{user_profile}": 1, "{user_intentions}": 1})
    mara, root, _opening = _held()

    def edit(text):
        return _gate(real_app, mara, "PUT", f"/api/nodes/{root.id}",
                     json={"content": text, "privacy_level": "private",
                           "ai_usage": "chat", "detach_prompt": True})
    for token in ("{quote:1}", "{quote_ext:1}", "{user_export}",
                  "{user_export?max_export_tokens=100}", "{ca_tweets}",
                  "{ca_tweets?days=3}", "{user_todo}", "{user_recent}",
                  "{ user_profile }", "{User_Profile}",
                  "{user_profile} and again {user_profile}",
                  "{user_intentions}{user_intentions}", "{share_guidance}",
                  "{quote:{user_profile}}"):
        body = edit(f"My prompt. {token}")
        assert body is not None, token
        assert body["code"] == "first_reflection_prompt_placeholders", token
        assert "{user_profile}" in body["error"]
    assert edit("Mine. {user_profile}\n{user_intentions}") is None
    assert edit("Mine, without them.") is None
    # Through the real app: nothing changed.
    r = _client(real_app, mara).put(f"/api/nodes/{root.id}", json={
        "content": "Mine. {user_export}", "privacy_level": "private",
        "ai_usage": "chat", "detach_prompt": True})
    assert r.status_code == 400
    _db.session.expire_all()
    assert _db.session.get(Node, root.id).get_content() == (
        "the reflection's prompt")


def test_language_marks_bring_nothing_past_the_limits_before_the_start(
        real_app):
    """The checks look at the text an edit would store and at the one
    people would see of it (utils/language_marks), whatever text the form
    says it was opened on."""
    from backend.utils.node_split import MARKED_CHAR_CAP
    mara, root, opening = _held()

    def edit(node, text, **body):
        return _gate(real_app, mara, "PUT", f"/api/nodes/{node.id}", json={
            "content": text, "privacy_level": "private", "ai_usage": "chat",
            **body})
    # A placeholder in or around marks.
    for text in ("{user_<lang cs></lang>export}", "{<lang cs>user</lang>_todo}",
                 "<lang cs>{user_export}</lang>",
                 "{user_profile} {user<lang cs></lang>_profile}"):
        for base in ({}, {"base_content": "the reflection's prompt"}):
            assert edit(root, text, **base)["code"] == (
                "first_reflection_prompt_placeholders"), text
    assert edit(root, "Mine. <lang cs>{user_profile}</lang>") is None
    # Marks count as what the model reads, and are not read without end.
    # (Loore's prompt has a mark now, so an edit could keep some.)
    raw = "the <lang cs>řeka</lang> prompt"
    root.set_content(raw)
    _db.session.commit()
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = 3000
    many = "<lang cs>a</lang> b " * 1000
    assert edit(root, many)["code"] == "first_reflection_prompt_too_long"
    assert edit(root, "a" * MARKED_CHAR_CAP + "a")["code"] == (
        "first_reflection_prompt_too_long")
    # The shown text over a form with marks takes them out: a change, so it
    # is checked like one. Without that form they stay: none.
    root.set_content(many)
    _db.session.commit()
    shown = root.get_content()
    assert edit(root, shown) is None
    assert edit(root, shown, base_content="something else") is None
    root.set_content("<lang cs>a</lang>{user_todo}")
    _db.session.commit()
    assert edit(root, "a{user_todo}") is None
    assert edit(root, "a{user_todo}",
                base_content="<lang cs>a</lang>{user_todo}")["code"] == (
        "first_reflection_prompt_placeholders")

    # Her own entry: only what changes nothing at all.
    mine = _write(mara, opening.id, raw)
    for text, base in ((raw, raw), (raw, None), (mine.get_content(), None),
                       (mine.get_content(), "something else")):
        assert edit(mine, text, base_content=base) is None
        assert edit(mine, text, base_content=base, ai_usage="none") is None
    for text, base in ((mine.get_content(), raw), (raw + "x", raw),
                       (raw.replace("cs", "de"), raw),
                       (raw.replace("cs", "de"), None)):
        assert _refused(edit(mine, text, base_content=base))


def test_her_edited_prompt_counts_in_the_conversation_before_the_start(
        real_app):
    """Loore's prompt is left out of the conversation's cap; once its text
    is hers (an edit in the thread) it counts as her writing does, and an
    edit that would take the conversation at the thread's newest node to
    the cap is refused with a sentence."""
    from backend.utils import free_period
    mara, root, opening = _held()
    before = free_period.conversation_tokens(opening)
    assert not free_period.prompt_is_theirs(root.id)
    text = "Ask me about boats. " * 20          # 400 characters
    r = _client(real_app, mara).put(f"/api/nodes/{root.id}", json={
        "content": text, "privacy_level": "private", "ai_usage": "chat",
        "detach_prompt": True})
    assert r.status_code == 200, r.get_json()
    _db.session.expire_all()
    assert free_period.prompt_is_theirs(root.id)
    after = free_period.conversation_tokens(_db.session.get(Node, opening.id))
    assert after >= before + 100
    # Her next write is measured with it.
    real_app.config["FIRST_REFLECTION_CONVERSATION_TOKENS"] = after + 20
    mara = _db.session.get(User, mara.id)
    assert _refused(_gate(real_app, mara, "POST", "/api/nodes/", json={
        "parent_id": opening.id, "content": "x" * 200,
        "privacy_level": "private"}), "first_reflection_limit")
    assert _gate(real_app, mara, "POST", "/api/nodes/", json={
        "parent_id": opening.id, "content": "Yes.",
        "privacy_level": "private"}) is None
    # A longer prompt that would take it to the cap is refused; a shorter
    # one passes.
    body = _gate(real_app, mara, "PUT", f"/api/nodes/{root.id}", json={
        "content": text + "And more. " * 20, "privacy_level": "private",
        "ai_usage": "chat"})
    assert body["code"] == "first_reflection_prompt_too_long"
    assert "Shorten it" in body["error"]
    assert _gate(real_app, mara, "PUT", f"/api/nodes/{root.id}", json={
        "content": "Ask me about boats.", "privacy_level": "private",
        "ai_usage": "chat"}) is None


def _session(user, parent_id, sid, status="recording", chunks=0,
             seconds=15.0, chunk_status="completed", heartbeat=False):
    """A recording session; its chunks *chunk_status* ("completed", as
    transcribed; "stored", waiting for their transcript)."""
    draft = Draft(user_id=user.id, session_id=sid, parent_id=parent_id,
                  label="Voice", streaming_status=status, ai_usage="chat",
                  streaming_mime_type="audio/webm",
                  streaming_heartbeat_at=datetime.utcnow() if heartbeat
                  else None)
    draft.set_content("")
    _db.session.add(draft)
    for i in range(chunks):
        chunk = NodeTranscriptChunk(
            session_id=sid, chunk_index=i, status=chunk_status,
            audio_seconds=seconds if chunk_status == "completed" else None,
            completed_at=datetime.utcnow())
        chunk.set_text("words")
        _db.session.add(chunk)
    _db.session.commit()
    return draft


def _transcribed(user, seconds):
    """A transcription's cost row, as the transcription task writes it."""
    _db.session.add(APICostLog(
        user_id=user.id, model_id="gpt-4o-transcribe",
        request_type="transcription", audio_duration_seconds=seconds,
        cost_microdollars=1))
    _db.session.commit()


def test_a_recordings_calls_name_the_thread_it_was_started_in(real_app):
    mara, root, opening = _held()
    sid = "s" * 16
    _session(mara, opening.id, sid)
    path = f"/api/drafts/streaming/{sid}/finalize"
    assert _refused(_gate(real_app, mara, "POST", path,
                          json={"total_chunks": 1, "label": "Voice",
                                "parent_id": 1}))
    # A Voice turn names its thread: one naming none would be saved as a
    # new Voice thread.
    assert _refused(_gate(real_app, mara, "POST", path,
                          json={"total_chunks": 1, "label": "Voice"}))
    assert _gate(real_app, mara, "POST", path,
                 json={"total_chunks": 1, "label": "Voice",
                       "parent_id": opening.id}) is None
    # A dictation names none (its entry is saved under the session's
    # parent).
    assert _gate(real_app, mara, "POST", path,
                 json={"total_chunks": 1}) is None
    # A Voice turn names the reflection: a recording of it, sent without
    # a thread, would make a new one.
    assert _refused(_gate(real_app, mara, "POST", "/api/voice/",
                          json={"content": "x", "session_id": sid}))
    assert _gate(real_app, mara, "POST", "/api/voice/",
                 json={"content": "x", "session_id": sid,
                       "parent_id": opening.id}) is None
    # A draft's every id is in the thread.
    assert _refused(_gate(real_app, mara, "POST", "/api/drafts/",
                          json={"parent_id": opening.id, "node_id": 1,
                                "content": "x"}))
    assert _refused(_gate(real_app, mara, "GET",
                          f"/api/drafts/?parent_id={opening.id}&node_id=1"))
    assert _gate(real_app, mara, "POST", "/api/drafts/",
                 json={"parent_id": opening.id, "content": "x"}) is None


def _private_refusal(body):
    """The refusal of an entry that is not private: a sentence that says
    why, not the dialog's code."""
    assert body is not None
    assert body["code"] == "first_reflection_private", body
    assert body["error"] == ("Before your free period starts, entries in "
                             "your first reflection are private.")
    return True


def test_new_entries_stay_private_before_the_start(real_app):
    mara, root, opening = _held()
    sid = "p" * 16
    _session(mara, opening.id, sid, status="completed")
    for level in ("public", "circles"):
        assert _private_refusal(_gate(real_app, mara, "POST", "/api/nodes/",
                                      json={"parent_id": opening.id,
                                            "content": "x",
                                            "privacy_level": level}))
        assert _private_refusal(_gate(
            real_app, mara, "POST",
            f"/api/drafts/streaming/{sid}/save-as-node",
            json={"content": "x", "privacy_level": level}))
        assert _private_refusal(_gate(real_app, mara, "POST",
                                      "/api/drafts/streaming/init",
                                      json={"parent_id": opening.id,
                                            "privacy_level": level}))
    # Through the app: 400, and nothing written.
    before = Node.query.count()
    r = _client(real_app, mara).post("/api/nodes/", json={
        "parent_id": opening.id, "content": "x", "privacy_level": "public"})
    assert r.status_code == 400, r.get_json()
    assert r.get_json()["code"] == "first_reflection_private"
    assert Node.query.count() == before
    # Outside the thread it stays the dialog's refusal.
    assert _refused(_gate(real_app, mara, "POST", "/api/nodes/", json={
        "parent_id": 1, "content": "x", "privacy_level": "public"}))
    assert _gate(real_app, mara, "POST", "/api/nodes/", json={
        "parent_id": opening.id, "content": "x",
        "privacy_level": "private"}) is None
    assert _gate(real_app, mara, "POST",
                 f"/api/drafts/streaming/{sid}/save-as-node",
                 json={"content": "x", "privacy_level": "private"}) is None


def test_speech_is_made_once_a_node_before_the_start(real_app):
    mara, root, opening = _held()
    path = f"/api/nodes/{opening.id}/tts"
    assert _gate(real_app, mara, "POST", path) is None
    opening = _db.session.get(Node, opening.id)
    opening.tts_task_status = "processing"
    _db.session.commit()
    assert _gate(real_app, mara, "POST", path) is None
    # A run that failed may be asked for again once (a run makes only the
    # parts not made yet); failed again, it is refused with a sentence,
    # not the dialog.
    opening.tts_task_status = "failed"
    _db.session.commit()
    assert _gate(real_app, mara, "POST", path) is None
    inv = CohortInvitation.query.first()
    assert inv.reflection_speech_retried == [opening.id]
    body = _gate(real_app, mara, "POST", path)
    assert body["code"] == "speech_failed"
    assert body["error"] == ("This entry's speech could not be made. Before "
                             "your free period starts, it is tried again "
                             "once.")
    r = _client(real_app, mara).post(path)
    assert r.status_code == 409, r.get_json()
    # Another node's failed run still gets its one retry.
    w = _write(mara, opening.id)
    w.tts_task_status = "failed"
    _db.session.commit()
    assert _gate(real_app, mara, "POST", f"/api/nodes/{w.id}/tts") is None
    opening = _db.session.get(Node, opening.id)
    opening.audio_tts_url = "/media/user/1/node/1/tts.mp3"
    opening.tts_task_status = "completed"
    _db.session.commit()
    assert _gate(real_app, mara, "POST", path) is None
    # A finished run is never made again, and its refusal is not the
    # dialog's.
    opening.audio_tts_url = None
    _db.session.commit()
    body = _gate(real_app, mara, "POST", path)
    assert body["code"] == "speech_made"
    assert body.get("error") != "free_period_not_started"


def test_recorded_time_from_records_the_person_cannot_remove(real_app):
    from backend.utils import free_period
    mara, root, opening = _held()
    real_app.config["FIRST_REFLECTION_AUDIO_MINUTES"] = 1
    # A recording under way: its chunks waiting for their transcript count
    # 15 s each, as the recording limits count them.
    _session(mara, opening.id, "a" * 16, chunks=2, chunk_status="stored")
    assert free_period.reflection_usage(mara).audio_seconds == 30.0
    # A batch as the transcription leaves it: its measured length on its
    # first chunk, none on the rest, and one cost row of that length.
    _session(mara, opening.id, "b" * 16, status="completed", chunks=20,
             seconds=None)
    first = NodeTranscriptChunk.query.filter_by(
        session_id="b" * 16, chunk_index=0).one()
    first.audio_seconds = 20.0
    _db.session.commit()
    _transcribed(mara, 20.0)
    assert free_period.reflection_usage(mara).audio_seconds == 50.0
    # One recording at a time.
    r = _client(real_app, mara).post("/api/drafts/streaming/init", json={
        "parent_id": opening.id, "label": "Voice"})
    assert r.status_code == 429, r.get_json()
    assert r.get_json()["code"] == "too_many_recordings"
    # Its audio is taken while the recorded time lasts, then refused as a
    # recording past its bound is: the apps stop it and keep what came.
    chunk = f"/api/drafts/streaming/{'a' * 16}/audio-chunk"
    assert _gate(real_app, mara, "POST", chunk) is None
    _transcribed(mara, 15.0)
    assert free_period.reflection_usage(mara).reached
    body = _gate(real_app, mara, "POST", chunk)
    assert body["code"] == "recording_too_large"
    assert body["reason"] == "first_reflection_limit"
    # What the person may remove changes nothing: the transcribed time
    # stays counted (its cost rows).
    for sid in ("a" * 16, "b" * 16):
        r = _client(real_app, mara).delete(
            f"/api/drafts/streaming/{sid}/discard")
        assert r.status_code in (200, 404), r.get_json()
    _client(real_app, mara).delete(f"/api/drafts/?parent_id={opening.id}")
    _db.session.expire_all()
    mara = _db.session.get(User, mara.id)
    assert free_period.reflection_usage(mara).audio_seconds >= 35.0
    _transcribed(mara, 30.0)
    assert free_period.reflection_usage(mara).reached
    # And no new recording or write starts.
    assert _refused(_gate(real_app, mara, "POST", "/api/drafts/streaming/init",
                          json={"parent_id": opening.id}),
                    "first_reflection_limit")


def test_a_recording_just_started_counts_as_open(real_app):
    mara, root, opening = _held()
    # Started a moment ago, no audio yet, its tab still recording.
    _session(mara, opening.id, "e" * 16, heartbeat=True)
    r = _client(real_app, mara).post("/api/drafts/streaming/init", json={
        "parent_id": opening.id, "label": "Voice"})
    assert r.status_code == 429, r.get_json()
    assert r.get_json()["code"] == "too_many_recordings"


def test_interrupted_recordings_offered_are_the_reflections(real_app):
    mara, root, opening = _held()
    elsewhere = Node(user_id=mara.id, human_owner_id=mara.id,
                     node_type="user", privacy_level="private")
    elsewhere.set_content("not the reflection")
    _db.session.add(elsewhere)
    _db.session.commit()
    _session(mara, elsewhere.id, "e" * 16, chunks=1)
    _session(mara, opening.id, "r" * 16, chunks=1)
    r = _client(real_app, mara).get("/api/drafts/interrupted")
    assert r.status_code == 200, r.get_json()
    data = r.get_json()
    found = [d.get("session_id") for d in (
        data if isinstance(data, list) else data.get("drafts", [data]))
        if isinstance(d, dict)]
    assert "e" * 16 not in found


def _at(node, when):
    node.created_at = when
    _db.session.commit()
    return node


def _llm(user, parent_id, when):
    r = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
             node_type="llm", llm_task_status="completed", llm_model="gpt-5",
             privacy_level="private", ai_usage="chat", created_at=when)
    r.set_content("reply")
    _db.session.add(r)
    _db.session.commit()
    return r


def _cost_at(user, seconds, when):
    _db.session.add(APICostLog(
        user_id=user.id, model_id="gpt-4o-transcribe",
        request_type="transcription", audio_duration_seconds=seconds,
        cost_microdollars=1, created_at=when))
    _db.session.commit()


def test_the_voice_turn_that_crosses_the_recorded_time_gets_its_reply(
        real_app):
    from backend.utils import free_period
    mara, root, opening = _held()
    real_app.config["FIRST_REFLECTION_AUDIO_MINUTES"] = 1
    now = datetime.utcnow()
    # Turn 1: 40 s recorded (its batches logged before its entry exists),
    # its entry, Loore's reply.
    _cost_at(mara, 40.0, now + timedelta(seconds=1))
    w1 = _at(_write(mara, opening.id), now + timedelta(seconds=2))
    r1 = _llm(mara, w1.id, now + timedelta(seconds=3))
    # Turn 2: 30 s recorded, cut at the allowance; its entry.
    _cost_at(mara, 30.0, now + timedelta(seconds=4))
    w2 = _at(_write(mara, r1.id), now + timedelta(seconds=5))
    assert free_period.reflection_usage(mara).reached
    # The turn that crossed gets the reply that closes the reflection.
    assert free_period.reply_allowed(mara, w2.id)
    assert free_period.reflection_note(mara.id, w2.id) == \
        free_period.LIMIT_NOTE_LAST
    # And nothing after it.
    r2 = _llm(mara, w2.id, now + timedelta(seconds=6))
    assert _refused(_gate(real_app, mara, "POST", "/api/nodes/",
                          json={"parent_id": r2.id, "content": "x"}),
                    "first_reflection_limit")
    w3 = _at(_write(mara, r2.id), now + timedelta(seconds=7))
    assert not free_period.reply_allowed(mara, w3.id)


def test_a_long_entry_gets_its_reply_under_its_last_part_only(real_app):
    from backend.utils import free_period
    from backend.utils.node_split import PART_STEP
    mara, root, opening = _held()
    head = _write(mara, opening.id, "part one")
    part = _write(mara, head.id, "part two")
    part.created_at = head.created_at + PART_STEP
    _db.session.commit()
    assert not free_period.reply_allowed(mara, head.id)
    assert free_period.reply_allowed(mara, part.id)
    # Asked through Voice on the first part: no reply is made.
    before = Node.query.filter_by(node_type="llm").count()
    r = _client(real_app, mara).post(f"/api/voice/from-node/{head.id}",
                                     json={})
    assert r.status_code == 402, r.get_json()
    assert Node.query.filter_by(node_type="llm").count() == before


def test_the_first_message_is_compared_with_the_question_once(
        real_app, monkeypatch):
    from backend.utils import free_period
    mara, root, opening = _held()
    sid = "q" * 16
    _session(mara, opening.id, sid, chunks=1, chunk_status="stored")
    chunk = f"/api/drafts/streaming/{sid}/audio-chunk"
    assert _gate(real_app, mara, "POST", chunk) is None
    _db.session.expire_all()
    inv = CohortInvitation.query.first()
    assert inv.reflection_opening_checked_id == opening.id
    assert inv.reflection_question_node_id is None

    def read_again(*_a, **_k):
        raise AssertionError("the first message was read again")
    monkeypatch.setattr(free_period, "says_question", read_again)
    monkeypatch.setattr(Node, "get_content", read_again)
    mara = _db.session.get(User, mara.id)
    for _ in range(3):
        assert _gate(real_app, mara, "POST", chunk) is None
    assert _gate(real_app, mara, "POST", "/api/nodes/", json={
        "parent_id": opening.id, "content": "x"}) is None
