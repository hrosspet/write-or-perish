"""A poll draft runs on the person's own provider, or is not made (Peter,
2026-12-10: "a draft is made only with the person's own provider, or not
at all").

A draft reads the person's own material (profile, recent summary and
intentions, or their recent writing). It goes only to the provider of the
person's chat model (llm_nodes.poll_draft_model):

- the poll's model when it is of the person's provider (the case before:
  unchanged), else the person's own model; never the poll's model of
  another provider, never another provider's model in its place;
- no model of the person's provider, no Batch API path or no key: no
  request, no job, and the answer ends as 'draft_failed' (the Updates
  modal offers writing it);
- the account is read again before the request goes out and when its
  result is collected: a changed provider, AI usage None or a deleted
  account drops the result (its billed cost is still logged);
- what the person is shown before opting in names the model that would
  draft for them.

The real routes and task bodies (_submit_poll_draft,
_collect_poll_draft_batches); only the provider calls are replaced.
"""
from datetime import datetime

import pytest

from backend.tests.test_updates import (  # noqa: F401
    app, client, changelog_file, pipeline, _write_entry, _db, User, Poll,
    PollResponse, PollDraftBatchJob, APICostLog, UserProfile, UserArtifact)

ANTHROPIC = "claude-a"
ANTHROPIC_OTHER = "claude-b"
OPENAI = "gpt-a"
MODELS = {
    ANTHROPIC: {"provider": "anthropic", "api_model": "claude-a-api",
                "display_name": "Claude A", "context_window": 200000},
    ANTHROPIC_OTHER: {"provider": "anthropic", "api_model": "claude-b-api",
                      "display_name": "Claude B", "context_window": 200000},
    OPENAI: {"provider": "openai", "api_model": "gpt-a-api",
             "display_name": "GPT A", "context_window": 400000},
    # An OpenAI model no longer offered, with no replacement, and one for
    # reads only: neither may draft.
    "gpt-old": {"provider": "openai", "api_model": "gpt-old-api",
                "display_name": "GPT Old", "deprecated": True},
    "gpt-read": {"provider": "openai", "api_model": "gpt-read-api",
                 "display_name": "GPT Read", "read": True, "chat": False},
}


@pytest.fixture
def world(app, pipeline, monkeypatch):  # noqa: F811
    """Two providers' models in both configs the code reads (the request
    and current_app), a user with an entry, a profile and intentions, and
    fakes for the provider calls."""
    for cfg in (app.config, pipeline.flask_app.config):
        cfg["SUPPORTED_MODELS"] = MODELS
        cfg["DEFAULT_LLM_MODEL"] = ANTHROPIC
    monkeypatch.setitem(app.config, "CHAT_MODEL_ANTHROPIC", ANTHROPIC)
    monkeypatch.setitem(app.config, "CHAT_MODEL_OPENAI", OPENAI)

    user = User.query.filter_by(username="tester").first()
    _write_entry(user)
    profile = UserProfile(user_id=user.id, generated_by="user",
                          tokens_used=0)
    profile.set_content("PROFILE: daily journaler.")
    _db.session.add(profile)
    _db.session.commit()

    submitted = []

    def fake_submit(requests_by_provider, keys, phase=None):
        submitted.append(requests_by_provider)
        out = {}
        for provider, reqs in requests_by_provider.items():
            key = (provider if provider == "anthropic"
                   else f"openai:{reqs[0]['api_model']}")
            out[key] = f"batch-{len(submitted)}"
        return out
    monkeypatch.setattr(pipeline, "batch_submit", fake_submit)
    monkeypatch.setattr(
        pipeline.anthropic_batch_deletion, "delete_collected_batches",
        lambda *a, **k: None)
    monkeypatch.setattr(
        pipeline, "llm_cost_log_fields",
        lambda model_id, response, batch=None: {
            "input_tokens": 1000, "output_tokens": 50,
            "cache_read_tokens": 0, "cache_write_tokens": 0,
            "cost_microdollars": 7})
    results = {}
    monkeypatch.setattr(
        pipeline, "batch_check_and_collect",
        lambda batch_ids, keys, **kw: (dict(results), {}, None))

    class _Task:
        @staticmethod
        def delay(response_id):
            pipeline._submit_poll_draft(response_id, task_id="t")
    monkeypatch.setattr(pipeline, "submit_poll_draft", _Task)

    class W:
        pass
    w = W()
    w.user, w.submitted, w.results, w.pipeline = (
        user, submitted, results, pipeline)
    return w


def _poll(model_id, data_source="derived"):
    poll = Poll(question="What's missing?", model_id=model_id,
                data_source=data_source)
    _db.session.add(poll)
    _db.session.commit()
    return poll


def _set_model(user, model_id):
    user.preferred_model = model_id
    _db.session.commit()


def _drafting(user, poll):
    resp = PollResponse(poll_id=poll.id, user_id=user.id, status="drafting",
                        draft_requested_at=datetime.utcnow())
    _db.session.add(resp)
    _db.session.commit()
    return resp


def _sent(w):
    """Every request that went out: (provider, model_id, api_model)."""
    return [(provider, r["model_id"], r["api_model"])
            for batch in w.submitted for provider, reqs in batch.items()
            for r in reqs]


def _collect(w, resp, content="A draft."):
    w.results.clear()
    w.results[f"poll-draft-{resp.id}"] = {
        "content": content, "input_tokens": 1000, "output_tokens": 50}
    w.pipeline._collect_poll_draft_batches()
    _db.session.expire_all()
    return PollResponse.query.get(resp.id)


# ── which model ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("own, poll_model, expected", [
    # The person's provider is not the poll model's: their own model.
    (OPENAI, ANTHROPIC, ("openai", OPENAI, "gpt-a-api")),
    # No saved model: the default model's provider is theirs.
    (None, OPENAI, ("anthropic", ANTHROPIC, "claude-a-api")),
    # The same provider: the poll's model, as before.
    (ANTHROPIC_OTHER, ANTHROPIC, ("anthropic", ANTHROPIC, "claude-a-api")),
    (None, ANTHROPIC_OTHER, ("anthropic", ANTHROPIC_OTHER, "claude-b-api")),
])
def test_the_draft_goes_to_the_persons_provider(world, own, poll_model,
                                                expected):
    _set_model(world.user, own)
    poll = _poll(poll_model)
    resp = _drafting(world.user, poll)

    world.pipeline._submit_poll_draft(resp.id)

    assert _sent(world) == [expected]
    [job] = PollDraftBatchJob.query.all()
    assert job.provider_key.partition(":")[0] == expected[0]
    assert [(i["model_id"], i["provider"]) for i in job.items] == [
        (expected[1], expected[0])]
    resp = _collect(world, resp)
    assert (resp.status, resp.generated_by) == ("draft", expected[1])
    assert resp.get_content() == "A draft."
    [cost] = APICostLog.query.filter_by(request_type="poll_draft").all()
    assert cost.model_id == expected[1]


def test_a_person_on_openai_never_reaches_the_anthropic_poll_model(
        world, client):  # noqa: F811
    """The whole route path: the terms name the person's model, the
    request carries their material to OpenAI only."""
    _set_model(world.user, OPENAI)
    poll = _poll(ANTHROPIC)

    polls = client.get("/api/updates").get_json()["polls"]
    assert polls[0]["draft_terms"] == {"model": "GPT A",
                                       "data_source": "derived"}
    assert client.get(f"/api/updates/polls/{poll.id}").get_json()[
        "draft_terms"]["model"] == "GPT A"
    assert client.post(
        f"/api/updates/polls/{poll.id}/draft").status_code == 202

    [batch] = world.submitted
    assert list(batch) == ["openai"]
    [request] = batch["openai"]
    assert request["model_id"] == OPENAI
    assert "PROFILE: daily journaler." in request["messages"][1]["content"]
    assert request["user_id"] == world.user.id


def test_the_terms_of_a_person_on_the_polls_provider_are_unchanged(
        world, client):  # noqa: F811
    poll = _poll(ANTHROPIC_OTHER)
    assert client.get(f"/api/updates/polls/{poll.id}").get_json()[
        "draft_terms"] == {"model": "Claude B", "data_source": "derived"}


def test_recent_writing_is_sized_for_the_persons_model(world, monkeypatch):
    """The window of recent writing fits the model that reads it: the
    person's (400k here), not the poll's (200k)."""
    import sys
    from unittest.mock import MagicMock
    exports_stub = MagicMock()
    exports_stub.build_user_export_content.return_value = "RECENT WRITING"
    monkeypatch.setitem(sys.modules, "backend.tasks.exports", exports_stub)
    _set_model(world.user, OPENAI)
    resp = _drafting(world.user, _poll(ANTHROPIC, "recent_window"))

    world.pipeline._submit_poll_draft(resp.id)

    kwargs = exports_stub.build_user_export_content.call_args.kwargs
    assert kwargs["max_tokens"] == (400000 - world.pipeline.MAX_DRAFT_TOKENS
                                    - world.pipeline.WINDOW_OVERHEAD_TOKENS)
    assert kwargs["filter_ai_usage"] is True
    assert _sent(world) == [("openai", OPENAI, "gpt-a-api")]


# ── no model of the person's provider: no draft ──────────────────────────

def _no_draft_made(world, resp):
    _db.session.expire_all()
    resp = PollResponse.query.get(resp.id)
    assert world.submitted == []
    assert PollDraftBatchJob.query.count() == 0
    assert (resp.status, resp.content, resp.generated_by) == (
        "draft_failed", None, None)
    assert APICostLog.query.count() == 0


@pytest.mark.parametrize("own", ["gpt-old", "gpt-removed"])
def test_no_model_of_the_persons_provider_makes_no_draft(
        world, client, app, monkeypatch, own):  # noqa: F811
    """The person's saved model is OpenAI's and no longer offered, and
    OpenAI has no chat model left to stand in: default_model_for would
    fall back to the (Anthropic) default. No draft, neither on the poll's
    Anthropic model nor on that default."""
    monkeypatch.setitem(app.config, "CHAT_MODEL_OPENAI", "gpt-read")
    _set_model(world.user, own)
    poll = _poll(ANTHROPIC)

    assert client.get(f"/api/updates/polls/{poll.id}").get_json()[
        "draft_terms"] == {"model": None, "data_source": "derived"}
    assert client.post(
        f"/api/updates/polls/{poll.id}/draft").status_code == 202

    _no_draft_made(world, PollResponse.query.filter_by(poll_id=poll.id).one())
    # The answer can still be written and sent.
    assert client.put(f"/api/updates/polls/{poll.id}/response",
                      json={"content": "By hand."}).status_code == 200


def test_no_key_for_the_persons_provider_makes_no_draft(world, monkeypatch):
    monkeypatch.setattr(world.pipeline, "get_api_keys_for_usage",
                        lambda *a, **k: {"anthropic": "k", "openai": None})
    _set_model(world.user, OPENAI)
    resp = _drafting(world.user, _poll(ANTHROPIC))

    world.pipeline._submit_poll_draft(resp.id)

    _no_draft_made(world, resp)


def test_a_provider_without_a_batch_path_makes_no_draft(world, app):  # noqa: F811
    models = dict(MODELS, **{"other-x": {
        "provider": "other", "api_model": "x", "display_name": "X"}})
    for cfg in (app.config, world.pipeline.flask_app.config):
        cfg["SUPPORTED_MODELS"] = models
    _set_model(world.user, "other-x")
    resp = _drafting(world.user, _poll("other-x"))

    world.pipeline._submit_poll_draft(resp.id)

    _no_draft_made(world, resp)


# ── the account read again before the send ───────────────────────────────

def _while_material_is_read(world, monkeypatch, change):
    """``change`` runs right after the person's material was read, as a
    request from elsewhere would land meanwhile."""
    real = world.pipeline._derived_context

    def reading(user):
        out = real(user)
        change(user.id)
        return out
    monkeypatch.setattr(world.pipeline, "_derived_context", reading)


@pytest.mark.parametrize("change", [
    {"preferred_model": ANTHROPIC},
    {"default_ai_usage": "none"},
    {"deleted_at": datetime(2026, 12, 10)},
])
def test_a_change_while_the_material_is_read_sends_nothing(
        world, monkeypatch, change):
    _set_model(world.user, OPENAI)
    resp = _drafting(world.user, _poll(ANTHROPIC))
    _while_material_is_read(world, monkeypatch, lambda uid: (
        User.query.filter_by(id=uid).update(change,
                                            synchronize_session=False)))

    world.pipeline._submit_poll_draft(resp.id)

    _no_draft_made(world, resp)


def test_material_marked_none_never_reaches_the_persons_model(world):
    """Rows marked AI usage None stay out of the request, on the person's
    provider as on any other."""
    _set_model(world.user, OPENAI)
    uid = world.user.id
    hidden = UserProfile(user_id=uid, generated_by="user", tokens_used=0,
                         ai_usage="none")
    hidden.set_content("SECRET PROFILE")
    intentions = UserArtifact(user_id=uid, kind="intentions",
                              title="Intentions", generated_by="m",
                              tokens_used=0, ai_usage="none")
    intentions.set_content("SECRET INTENTIONS")
    _db.session.add_all([hidden, intentions])
    _db.session.commit()
    resp = _drafting(world.user, _poll(ANTHROPIC))

    world.pipeline._submit_poll_draft(resp.id)

    [batch] = world.submitted
    body = batch["openai"][0]["messages"][1]["content"]
    assert "PROFILE: daily journaler." in body
    assert "SECRET" not in body


# ── the account read again when the result is collected ──────────────────

@pytest.mark.parametrize("change", [
    {"preferred_model": ANTHROPIC},
    {"preferred_model": None},          # the default: Anthropic's
    {"default_ai_usage": "none"},
    {"deleted_at": datetime(2026, 12, 10)},
])
def test_a_result_after_a_change_is_dropped(world, change):
    _set_model(world.user, OPENAI)
    resp = _drafting(world.user, _poll(ANTHROPIC))
    world.pipeline._submit_poll_draft(resp.id)
    assert _sent(world) == [("openai", OPENAI, "gpt-a-api")]

    User.query.filter_by(id=world.user.id).update(
        change, synchronize_session=False)
    _db.session.commit()
    resp = _collect(world, resp)

    assert (resp.status, resp.content, resp.generated_by) == (
        "draft_failed", None, None)
    assert PollDraftBatchJob.query.one().status == "collected"
    # Billed: its cost row stays, on the polls system account.
    [cost] = APICostLog.query.filter_by(request_type="poll_draft").all()
    assert (cost.model_id, cost.user_id != world.user.id) == (OPENAI, True)


def test_a_result_sent_before_this_change_is_checked_against_its_job(world):
    """A job submitted before the items carried their provider (the poll's
    Anthropic model, for a person on OpenAI): the job's provider decides,
    and the result is not saved."""
    _set_model(world.user, OPENAI)
    poll = _poll(ANTHROPIC)
    resp = _drafting(world.user, poll)
    _db.session.add(PollDraftBatchJob(
        provider_key="anthropic", batch_id="batch-old",
        items=[{"custom_id": f"poll-draft-{resp.id}",
                "response_id": resp.id, "poll_id": poll.id,
                "model_id": ANTHROPIC}]))
    _db.session.commit()

    resp = _collect(world, resp)

    assert (resp.status, resp.content) == ("draft_failed", None)
    assert APICostLog.query.filter_by(request_type="poll_draft").count() == 1


def test_an_unchanged_account_gets_its_draft(world):
    _set_model(world.user, OPENAI)
    resp = _drafting(world.user, _poll(ANTHROPIC))
    world.pipeline._submit_poll_draft(resp.id)

    resp = _collect(world, resp)

    assert (resp.status, resp.get_content(), resp.generated_by) == (
        "draft", "A draft.", OPENAI)
