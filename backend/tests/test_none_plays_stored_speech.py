"""AI usage None: nothing new is asked of a provider, and everything
already stored stays playable.

Peter, 2026-12-14: "account ai usage None means no AI requests go out.
Already created AI content should be able to be viewed / heard".

- New speech (privacy.speech_allowed) needs the row's own AI usage, its
  owner's account and the asking account to allow AI. Refused requests
  queue nothing; the jobs ask again when they run.
- Speech and recordings already stored are served to an entry or an
  account set to None: serving a stored file sends nothing to a provider.
- A Voice turn's reply is spoken, so an account set to None starts no
  Voice turn, also in a thread whose entries are Chat.
- The hard line: with AI usage None no request goes to a provider for
  speech, a reply or a transcription. Every provider client the routes
  could reach is replaced by one that fails the test when it is made.

Uses the app and fixtures of test_storage_ids_and_route_scope.py: the real
routes on in-memory sqlite, the Celery task modules faked.
"""
from unittest.mock import MagicMock

import pytest

from backend.tests.test_storage_ids_and_route_scope import (  # noqa: F401
    app, data, fake_tasks, _call, _load_tts_tasks, _node, _write,
)
from backend.extensions import db as _db
from backend.models import ExternalItem, UserProfile

ACCOUNT_SENTENCE = (
    "Your Default AI usage is set to None, so no speech can be generated. "
    "You can change it in Account settings.")
ROW_SENTENCE = "AI usage is set to none here, so no speech can be generated."


def _set_account(user, value):
    user.default_ai_usage = value
    _db.session.commit()


@pytest.fixture
def no_provider(monkeypatch):
    """Making a provider client fails the test: the OpenAI and Anthropic
    client classes (looked up on their modules) and the spoken clips'
    speech call. The Celery tasks are faked (fake_tasks), so a route that
    queued a job is caught by the task mocks instead."""
    def refuse(*args, **kwargs):
        raise AssertionError("a request to a provider was prepared")
    import openai
    monkeypatch.setattr(openai, "OpenAI", refuse)
    try:
        import anthropic
        monkeypatch.setattr(anthropic, "Anthropic", refuse)
    except ImportError:  # pragma: no cover - the backend requires it
        pass
    from backend.utils import announcement_audio
    monkeypatch.setattr(announcement_audio, "_synthesize", refuse)
    return refuse


# ── The rule ─────────────────────────────────────────────────────────────

class TestSpeechRule:

    @pytest.mark.parametrize("row,owner,asker,allowed,sentence", [
        ("chat", "chat", None, True, None),
        ("train", "chat", "chat", True, None),
        ("none", "chat", None, False, ROW_SENTENCE),
        ("none", "none", "none", False, ROW_SENTENCE),
        ("chat", "none", None, False, ACCOUNT_SENTENCE),
        ("chat", "none", "owner", False, ACCOUNT_SENTENCE),
        ("chat", "chat", "none", False, ACCOUNT_SENTENCE),
        # Another person's account refused it: the answer for an entry
        # marked None, so their account is not told.
        ("chat", "none", "chat", False, ROW_SENTENCE),
    ])
    def test_row_owner_and_asker(self, app, data, row, owner, asker,
                                 allowed, sentence):
        from backend.utils.privacy import (
            speech_allowed, speech_refused_message)
        _set_account(data.alice, owner)
        entry = _node(data.alice, "ALICE ENTRY", ai_usage=row)
        if asker == "owner":
            requester = data.alice
        elif asker is None:
            requester = None
        else:
            _set_account(data.bob, asker)
            requester = data.bob
        assert speech_allowed(entry, requester) is allowed
        if sentence:
            assert speech_refused_message(entry, requester) == sentence

    def test_a_reply_follows_the_person_it_was_written_for(self, app, data):
        """A model's reply belongs to the model's account; the person it
        was written for decides."""
        from backend.utils.privacy import speech_allowed
        entry = _node(data.alice, "ALICE ENTRY")
        reply = _node(data.llm, "MODEL REPLY", parent=entry, node_type="llm",
                      human_owner=data.alice, llm_model="gpt-5")
        assert speech_allowed(reply)
        _set_account(data.alice, "none")
        assert not speech_allowed(reply)

    def test_a_reference_and_a_profile_follow_the_account(self, app, data):
        from backend.utils.privacy import speech_allowed
        item = ExternalItem(user_id=data.alice.id, source="web_clip",
                            external_id="x" * 64, title="A page",
                            url="https://example.org/page")
        item.set_content("A PAGE")
        profile = UserProfile(user_id=data.alice.id, generated_by="user",
                              tokens_used=0, ai_usage="chat")
        profile.set_content("ALICE PROFILE")
        _db.session.add_all([item, profile])
        _db.session.commit()
        assert speech_allowed(item) and speech_allowed(profile)
        _set_account(data.alice, "none")
        assert not speech_allowed(item)
        assert not speech_allowed(profile)


# ── New speech is refused ────────────────────────────────────────────────

class TestNoNewSpeech:

    def test_a_chat_entry_of_an_account_set_to_none(self, app, data,
                                                    fake_tasks):
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE CHAT ENTRY", ai_usage="chat")
        resp = _call(app, data.alice, "POST", f"/api/nodes/{entry.id}/tts")
        assert resp.status_code == 403
        assert resp.get_json() == {"error": ACCOUNT_SENTENCE}
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()
        _db.session.refresh(entry)
        assert entry.tts_task_status is None

    def test_an_asker_set_to_none_on_another_persons_public_entry(
            self, app, data, fake_tasks):
        _set_account(data.bob, "none")
        entry = _node(data.alice, "ALICE PUBLIC ENTRY",
                      privacy_level="public")
        resp = _call(app, data.bob, "POST", f"/api/nodes/{entry.id}/tts")
        assert resp.status_code == 403
        assert resp.get_json() == {"error": ACCOUNT_SENTENCE}
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()

    def test_the_owner_set_to_none_is_not_named_to_another_person(
            self, app, data, fake_tasks):
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE PUBLIC ENTRY",
                      privacy_level="public")
        resp = _call(app, data.bob, "POST", f"/api/nodes/{entry.id}/tts")
        assert resp.status_code == 403
        assert resp.get_json() == {"error": ROW_SENTENCE}
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()

    def test_a_profile_of_an_account_set_to_none(self, app, data,
                                                 fake_tasks):
        _set_account(data.alice, "none")
        profile = UserProfile(user_id=data.alice.id, generated_by="user",
                              tokens_used=0, ai_usage="chat")
        profile.set_content("ALICE PROFILE")
        _db.session.add(profile)
        _db.session.commit()
        resp = _call(app, data.alice, "POST",
                     f"/api/profile/{profile.id}/tts")
        assert resp.status_code == 403
        assert resp.get_json() == {"error": ACCOUNT_SENTENCE}
        task = fake_tasks.tts.generate_tts_audio_for_profile
        task.delay.assert_not_called()

    def test_the_job_asks_again_when_it_runs(self, app, data):
        """Queued while the account allowed AI, switched to None before
        the job ran (or asked for by someone set to None): no speech."""
        tts = _load_tts_tasks(app)
        speak = MagicMock(return_value="/media/new.mp3")
        tts._generate_tts_chunks = speak

        entry = _node(data.alice, "ALICE CHAT ENTRY", ai_usage="chat")
        _set_account(data.alice, "none")
        result = tts.generate_tts_audio(None, entry.id, str(app.audio_root),
                                        requesting_user_id=data.alice.id)
        assert result["status"] == "refused"
        speak.assert_not_called()
        _db.session.refresh(entry)
        assert entry.tts_task_status == "failed"

        _set_account(data.alice, "chat")
        _set_account(data.bob, "none")
        public = _node(data.alice, "ALICE PUBLIC", privacy_level="public")
        result = tts.generate_tts_audio(None, public.id, str(app.audio_root),
                                        requesting_user_id=data.bob.id)
        assert result["status"] == "refused"
        speak.assert_not_called()

        profile = UserProfile(user_id=data.alice.id, generated_by="user",
                              tokens_used=0, ai_usage="chat")
        profile.set_content("ALICE PROFILE")
        _db.session.add(profile)
        _db.session.commit()
        _set_account(data.alice, "none")
        result = tts.generate_tts_audio_for_profile(
            None, profile.id, str(app.audio_root),
            requesting_user_id=data.alice.id)
        assert result["status"] == "refused"
        speak.assert_not_called()

        # The account allows AI again: the entry is spoken.
        _set_account(data.alice, "chat")
        result = tts.generate_tts_audio(None, entry.id, str(app.audio_root),
                                        requesting_user_id=data.alice.id)
        assert result["status"] == "completed"
        speak.assert_called_once()


# ── Stored speech and recordings stay playable ───────────────────────────

class TestStoredAudioPlays:

    @pytest.mark.parametrize("entry_usage,account", [
        ("none", "chat"), ("none", "none"), ("chat", "none")])
    def test_stored_speech_is_served(self, app, data, fake_tasks,
                                     no_provider, entry_usage, account):
        _set_account(data.alice, account)
        entry = _node(data.alice, "ALICE ENTRY", ai_usage=entry_usage)
        rel = f"user/{data.alice.id}/node/{entry.id}/tts.mp3"
        _write(app, rel)
        entry.audio_tts_url = f"/media/{rel}"
        _db.session.commit()

        audio = _call(app, data.alice, "GET", f"/api/nodes/{entry.id}/audio")
        assert audio.status_code == 200
        assert audio.get_json()["tts_url"] == f"/media/{rel}"
        post = _call(app, data.alice, "POST", f"/api/nodes/{entry.id}/tts")
        assert post.status_code == 200
        assert post.get_json()["tts_url"] == f"/media/{rel}"
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()

    def test_a_recording_of_an_entry_set_to_none_is_served(
            self, app, data, fake_tasks, no_provider):
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE VOICE NOTE", ai_usage="none")
        rel = f"user/{data.alice.id}/node/{entry.id}/original.mp4"
        _write(app, rel)
        entry.audio_original_url = f"/media/{rel}"
        _db.session.commit()
        audio = _call(app, data.alice, "GET", f"/api/nodes/{entry.id}/audio")
        assert audio.status_code == 200
        assert audio.get_json()["original_url"] == f"/media/{rel}"
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()

    def test_a_reply_with_stored_speech_in_an_account_set_to_none(
            self, app, data, fake_tasks, no_provider):
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE ENTRY", ai_usage="none")
        reply = _node(data.llm, "MODEL REPLY", parent=entry, node_type="llm",
                      human_owner=data.alice, llm_model="gpt-5",
                      ai_usage="chat")
        rel = f"user/{data.alice.id}/node/{reply.id}/tts.mp3"
        _write(app, rel)
        reply.audio_tts_url = f"/media/{rel}"
        _db.session.commit()
        audio = _call(app, data.alice, "GET", f"/api/nodes/{reply.id}/audio")
        assert audio.status_code == 200
        assert audio.get_json()["tts_url"] == f"/media/{rel}"

    def test_a_profile_with_stored_speech(self, app, data, fake_tasks,
                                          no_provider):
        _set_account(data.alice, "none")
        profile = UserProfile(user_id=data.alice.id, generated_by="user",
                              tokens_used=0, ai_usage="none",
                              audio_tts_url="/media/p.mp3",
                              tts_task_status="completed")
        profile.set_content("ALICE PROFILE")
        _db.session.add(profile)
        _db.session.commit()
        resp = _call(app, data.alice, "POST",
                     f"/api/profile/{profile.id}/tts")
        assert resp.status_code == 200
        assert resp.get_json()["tts_url"] == "/media/p.mp3"
        task = fake_tasks.tts.generate_tts_audio_for_profile
        task.delay.assert_not_called()

    def test_a_job_with_speech_already_made_makes_none(self, app, data):
        tts = _load_tts_tasks(app)
        speak = MagicMock(return_value="/media/new.mp3")
        tts._generate_tts_chunks = speak
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE ENTRY", ai_usage="none")
        entry.audio_tts_url = "/media/kept.mp3"
        _db.session.commit()
        result = tts.generate_tts_audio(None, entry.id, str(app.audio_root),
                                        requesting_user_id=data.alice.id)
        assert result["tts_url"] == "/media/kept.mp3"
        speak.assert_not_called()


# ── Voice ────────────────────────────────────────────────────────────────

class TestVoiceInAnAccountSetToNone:

    def test_no_voice_turn_in_a_chat_thread(self, app, data, fake_tasks):
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE CHAT ENTRY", ai_usage="chat")
        resp = _call(app, data.alice, "POST",
                     f"/api/voice/from-node/{entry.id}", json={})
        assert resp.status_code == 403, resp.get_json()
        body = resp.get_json()
        assert body["code"] == "ai_usage_none"
        assert body["scope"] == "account"
        fake_tasks.llm_completion.generate_llm_response.delay \
            .assert_not_called()

        avail = _call(app, data.alice, "GET",
                      f"/api/voice/availability?parent={entry.id}")
        assert avail.get_json()["allowed"] is False
        assert avail.get_json()["scope"] == "account"

    def test_an_account_that_allows_ai_still_continues(self, app, data):
        entry = _node(data.alice, "ALICE CHAT ENTRY", ai_usage="chat")
        avail = _call(app, data.alice, "GET",
                      f"/api/voice/availability?parent={entry.id}")
        assert avail.get_json()["allowed"] is True


# ── The hard line ────────────────────────────────────────────────────────

class TestNothingLeavesForNone:
    """With AI usage None no request goes to a provider: no speech, no
    reply, no transcription is queued, and no provider client is made."""

    def test_an_entry_set_to_none(self, app, data, fake_tasks, no_provider):
        entry = _node(data.alice, "ALICE NO-AI ENTRY", ai_usage="none")
        tts = _call(app, data.alice, "POST", f"/api/nodes/{entry.id}/tts")
        assert tts.status_code == 403
        llm = _call(app, data.alice, "POST", f"/api/nodes/{entry.id}/llm",
                    json={"model": "gpt-5"})
        assert llm.status_code == 403
        rec = _call(app, data.alice, "POST", "/api/drafts/streaming/init",
                    json={"ai_usage": "none", "parent_id": entry.id})
        assert rec.status_code == 403
        voice = _call(app, data.alice, "POST",
                      f"/api/voice/from-node/{entry.id}", json={})
        assert voice.status_code == 403
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()
        fake_tasks.llm_completion.generate_llm_response.delay \
            .assert_not_called()

    def test_an_account_set_to_none(self, app, data, fake_tasks,
                                    no_provider):
        """Peter, 2026-12-14: "account ai usage None means no AI requests go
        out", whatever an entry is marked: speech, replies, Voice and
        recordings are refused for entries at None, Chat and Train."""
        _set_account(data.alice, "none")
        entry = _node(data.alice, "ALICE NO-AI ENTRY", ai_usage="none")
        chat = _node(data.alice, "ALICE OLDER CHAT ENTRY", ai_usage="chat")
        train = _node(data.alice, "ALICE OLDER TRAIN ENTRY",
                      ai_usage="train")
        for node in (entry, chat, train):
            resp = _call(app, data.alice, "POST",
                         f"/api/nodes/{node.id}/tts")
            assert resp.status_code == 403
            resp = _call(app, data.alice, "POST",
                         f"/api/nodes/{node.id}/llm", json={})
            assert resp.status_code == 403
            resp = _call(app, data.alice, "POST",
                         f"/api/voice/from-node/{node.id}", json={})
            assert resp.status_code == 403
        for usage in ("chat", "train"):
            for url in ("/api/drafts/streaming/init",
                        "/api/nodes/streaming/init"):
                resp = _call(app, data.alice, "POST", url,
                             json={"ai_usage": usage})
                assert resp.status_code == 403
                assert resp.get_json()["scope"] == "account"
        fresh = _call(app, data.alice, "POST", "/api/drafts/streaming/init",
                      json={"ai_usage": "none", "label": "Voice"})
        assert fresh.status_code == 403
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()
        fake_tasks.llm_completion.generate_llm_response.delay \
            .assert_not_called()

    def test_the_spoken_refusal_is_never_made_for_none(
            self, app, data, no_provider, tmp_path, monkeypatch):
        """The sentence a refused Voice turn says: an account set to None
        gets the clip already on disk, never a new one."""
        from backend.utils import announcement_audio
        monkeypatch.setenv("AUDIO_STORAGE_PATH", str(tmp_path))
        monkeypatch.setattr(announcement_audio, "_tts_settings",
                            lambda voice="": ("gpt-4o-mini-tts", "alloy"))
        _set_account(data.alice, "none")
        resp = _call(app, data.alice, "GET",
                     "/api/voice/refusal/ai_usage_none.mp3")
        assert resp.status_code == 503
        from backend.utils.announcement_audio import (
            REFUSAL, _clip_dir, clip_key)
        folder = _clip_dir()
        folder.mkdir(parents=True, exist_ok=True)
        name = f"refusal-ai_usage_none-{clip_key('ai_usage_none', REFUSAL)}"
        (folder / f"{name}.mp3").write_bytes(b"ID3 stored")
        (folder / f"{name}.json").write_text('{"duration": 2.0}')
        resp = _call(app, data.alice, "GET",
                     "/api/voice/refusal/ai_usage_none.mp3")
        assert resp.status_code == 200
        assert resp.data == b"ID3 stored"


# ── Another person's account setting stays theirs ────────────────────────

class TestOwnersSettingStaysPrivate:

    def test_the_quote_route_says_nothing_of_the_owners_account(
            self, app, data):
        """What a reader gets for a quoted entry of someone else carries no
        account field: with that person's account at None the entry reads
        as one marked None (its mark is the only difference)."""
        import json
        theirs = _node(data.alice, "ALICE PUBLIC WORDS",
                       privacy_level="public")
        mine = _node(data.bob, f"Bob quotes {{quote:{theirs.id}}}")
        answers = []
        for account in ("chat", "none"):
            _set_account(data.alice, account)
            resp = _call(app, data.bob, "GET",
                         f"/api/nodes/{mine.id}/resolve-quotes")
            assert resp.status_code == 200, resp.get_json()
            body = resp.get_json()
            assert "owner_ai_off" not in json.dumps(body)
            answers.append(body)
        quote = {k: v for k, v in answers[1]["quotes"][str(theirs.id)].items()
                 if k != "ai_usage"}
        earlier = {k: v for k, v in answers[0]["quotes"][str(theirs.id)].items()
                   if k != "ai_usage"}
        assert quote == earlier
        assert answers[0]["quotes"][str(theirs.id)]["ai_usage"] == "chat"
        assert answers[1]["quotes"][str(theirs.id)]["ai_usage"] == "none"
        assert "ALICE PUBLIC WORDS" in json.dumps(answers[1])

    def _two_entries(self, data):
        """Alice's public entry marked None (her account allows AI), and
        her public entry marked Chat while her account is set to None."""
        marked = _node(data.alice, "ALICE MARKED NONE",
                       privacy_level="public", ai_usage="none")
        by_account = _node(data.alice, "ALICE CHAT, ACCOUNT NONE",
                           privacy_level="public", ai_usage="chat")
        return marked, by_account

    def _for_bob(self, app, data, method, url, account, **kwargs):
        _set_account(data.alice, account)
        resp = _call(app, data.bob, method, url, **kwargs)
        return resp.status_code, resp.get_json()

    @pytest.mark.parametrize("method,path,kwargs", [
        ("POST", "/api/nodes/{id}/tts", {}),
        ("POST", "/api/nodes/{id}/llm", {"json": {}}),
        ("GET", "/api/voice/availability?parent={id}", {}),
    ])
    def test_a_reader_cannot_tell_the_account_from_the_mark(
            self, app, data, fake_tasks, method, path, kwargs):
        """Speech, a reply (also a Glean from a thread, which asks
        reply_refusal) and Voice answer Bob the same for both entries."""
        marked, by_account = self._two_entries(data)
        a = self._for_bob(app, data, method, path.format(id=marked.id),
                          "chat", **kwargs)
        b = self._for_bob(app, data, method, path.format(id=by_account.id),
                          "none", **kwargs)
        assert a == b
        if path.endswith("/tts"):
            assert a == (403, {"error": ROW_SENTENCE})
        elif path.endswith("/llm"):
            # LLM Response is the owner's own: refused alike before AI
            # usage is asked.
            assert a[0] == 403
        else:
            assert a[1]["code"] == "ai_usage_none"
            assert a[1]["scope"] == "thread"
        fake_tasks.tts.generate_tts_audio.delay.assert_not_called()
        fake_tasks.llm_completion.generate_llm_response.delay \
            .assert_not_called()

    def test_the_reply_rule_answers_alike(self, app, data):
        """reply_refusal, which LLM Response, Text mode, Glean from a
        thread and Voice ask: the same refusal for both entries."""
        from backend.utils.llm_nodes import reply_refusal, voice_turn_refusal
        marked, by_account = self._two_entries(data)
        _set_account(data.alice, "chat")
        a = reply_refusal(marked, data.bob.id, "chat")
        va = voice_turn_refusal(data.bob, marked)
        _set_account(data.alice, "none")
        b = reply_refusal(by_account, data.bob.id, "chat")
        vb = voice_turn_refusal(data.bob, by_account)
        assert (a.code, a.scope, a.message) == (b.code, b.scope, b.message)
        assert (va.code, va.scope, va.message) == (vb.code, vb.scope, vb.message)

    def test_the_mark_a_reader_sees_is_the_same(self, app, data):
        """Every payload that carries an entry's AI usage shows a reader
        the same for an entry marked None and for one marked Chat whose
        owner's account is None: the focal node, its reply default, a
        child in a thread, an ancestor, a quote. The owner sees their own
        mark; nothing stored changes."""
        root = _node(data.bob, "BOB ROOT", privacy_level="public")
        marked = _node(data.alice, "ALICE MARKED NONE", parent=root,
                       privacy_level="public", ai_usage="none")
        by_account = _node(data.alice, "ALICE CHAT, ACCOUNT NONE",
                           parent=root, privacy_level="public",
                           ai_usage="chat")
        below = {n.id: _node(data.bob, "BOB BELOW", parent=n,
                             privacy_level="public")
                 for n in (marked, by_account)}
        quoting = {n.id: _node(data.bob, f"Bob quotes {{quote:{n.id}}}")
                   for n in (marked, by_account)}

        def seen(entry, account):
            _set_account(data.alice, account)
            focal = _call(app, data.bob, "GET",
                          f"/api/nodes/{entry.id}").get_json()
            thread = _call(app, data.bob, "GET",
                           f"/api/nodes/{root.id}").get_json()
            child = next(c for c in thread["children"] if c["id"] == entry.id)
            under = _call(app, data.bob, "GET",
                          f"/api/nodes/{below[entry.id]}").get_json()
            ancestor = next(a for a in under["ancestors"]
                            if a["id"] == entry.id)
            quotes = _call(app, data.bob, "GET",
                           f"/api/nodes/{quoting[entry.id]}/resolve-quotes"
                           ).get_json()["quotes"]
            quote = quotes.get(str(entry.id)) or quotes.get(entry.id)
            return (focal["ai_usage"], focal.get("reply_ai_usage"),
                    child["ai_usage"], ancestor["ai_usage"],
                    quote["ai_usage"])

        below = {k: v.id for k, v in below.items()}
        quoting = {k: v.id for k, v in quoting.items()}
        assert seen(marked, "chat") == seen(by_account, "none")
        assert seen(by_account, "none")[0] == "none"
        # The owner sees her own mark; the row is unchanged.
        _set_account(data.alice, "none")
        own = _call(app, data.alice, "GET",
                    f"/api/nodes/{by_account.id}").get_json()
        assert own["ai_usage"] == "chat"
        _db.session.refresh(by_account)
        assert by_account.ai_usage == "chat"
        # With her account at Chat a reader sees Chat, as before.
        assert seen(by_account, "chat")[0] == "chat"

    def test_a_quote_reads_the_same_to_a_model(self, app, data):
        from backend.utils.quotes import resolve_quotes
        marked, by_account = self._two_entries(data)
        _set_account(data.alice, "chat")
        text_a, _ = resolve_quotes(f"{{quote:{marked.id}}}", data.bob.id,
                                   for_llm=True)
        _set_account(data.alice, "none")
        text_b, _ = resolve_quotes(f"{{quote:{by_account.id}}}", data.bob.id,
                                   for_llm=True)
        assert (text_a.replace(str(marked.id), "N")
                == text_b.replace(str(by_account.id), "N"))
        assert "ALICE" not in text_a + text_b
