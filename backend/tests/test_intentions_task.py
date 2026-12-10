"""Admin "Infer intentions" (batch-first): count-based sizing/submit,
collect, saving, and the opt-out guards. The user's model and provider:
test_intentions_user_model.py."""


import pytest

from backend.tests.test_twitter_import import app, _make_user, _db  # noqa: F401
from backend.config import Config
from backend.models import UserArtifact, APICostLog, ProfileBatchJob

# Imported lazily in the `wired` fixture: an eager import at collection time
# trips over cross-file celery-mock ordering in the full suite (same pattern
# as test_profile_batch).
it = None


# DEFAULT_LLM_MODEL (LLM_NAME) is claude-opus-5.5 here, as on prod.
# claude-opus-4.8 is what every run was pinned to; items submitted then
# carry no model_id.
MODELS = {
    "claude-opus-5.5": {"provider": "anthropic", "api_model": "claude-opus-5-5",
                        "context_window": 1000000,
                        "input_price_per_mtok": 4.0, "output_price_per_mtok": 20.0},
    "claude-opus-4.8": {"provider": "anthropic", "api_model": "claude-opus-4-8",
                        "context_window": 1000000, "deprecated": True,
                        "input_price_per_mtok": 5.0, "output_price_per_mtok": 25.0},
    # The real entries: their window, input ceiling and long-context
    # pricing are what the OpenAI sizing and cost tests check. GPT-6 Astra
    # is retired (2026-11-24) and names GPT-6.2 Astra as its replacement;
    # its entry still prices the items that ran on it.
    "gpt-6.2-astra": Config.SUPPORTED_MODELS["gpt-6.2-astra"],
    "gpt-6-astra": Config.SUPPORTED_MODELS["gpt-6-astra"],
    "gpt-5.5": {"provider": "openai", "api_model": "gpt-5.5",
                "context_window": 1050000, "max_input_tokens": 922000,
                "deprecated": True,
                "input_price_per_mtok": 5.0, "output_price_per_mtok": 30.0},
}


@pytest.fixture
def wired(app, monkeypatch, tmp_path):  # noqa: F811
    global it
    import backend.tasks.intentions as _it
    it = _it
    app.config["SUPPORTED_MODELS"] = MODELS
    app.config["DEFAULT_LLM_MODEL"] = "claude-opus-5.5"
    import backend.routes.export_data as ed
    import backend.utils.llm_batch as lb
    import backend.tasks.recent_context as rc

    def export(user, **kw):
        text = f"EXPORT[{kw.get('max_tokens')}]"
        return ({"content": text, "node_ids": set()}
                if kw.get("return_metadata") else text)
    monkeypatch.setattr(ed, "build_user_export_content", export)
    submitted = []
    # Keyed as llm_batch.batch_submit keys its batches: "anthropic", or
    # "openai:<api_model>".
    monkeypatch.setattr(lb, "batch_submit", lambda by_provider, keys, kind: (
        submitted.append(by_provider) or {
            (p if p == "anthropic" else f"openai:{reqs[0]['api_model']}"):
            f"b-{len(submitted)}" for p, reqs in by_provider.items()}))
    monkeypatch.setattr(lb, "apply_batch_key_override", lambda keys, cfg: keys)
    # The poller's listing shows nothing: each job is polled on its own.
    import backend.tasks.profile_batch as _pb
    monkeypatch.setattr(_pb, "list_batches", lambda *a, **k: {})
    monkeypatch.setattr(rc, "_count_total_eligible_tokens", lambda uid: 1000)
    # Default: the counted prompt fits the context comfortably.
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, keys: 500_000))
    # The sizing loop must never fall back to a billed completion.
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("sync completion must not be called"))))
    return submitted


def test_small_corpus_submits_batch_directly_and_persists_job(app, wired, monkeypatch):  # noqa: F811
    u = _make_user("alice")
    _db.session.commit()
    kind, ref = it.start_infer_intentions_impl(u.id)
    assert kind == "batch" and ref["batch_id"] == "b-1"
    req = wired[0]["anthropic"][0]
    assert req["model_id"] == "claude-opus-5.5" and req["api_model"] == "claude-opus-5-5"
    assert "EXPORT[" in req["messages"][0]["content"][0]["text"]
    # The flight is persisted — a worker restart loses nothing.
    job = ProfileBatchJob.query.filter_by(batch_id="b-1", status="pending").one()
    # When the export was read, taken before the read (#590).
    from datetime import datetime
    read_at = datetime.fromisoformat(job.items[0].pop("read_at"))
    assert read_at <= job.submitted_at
    assert job.items == [{"custom_id": f"int-u{u.id}", "user_id": u.id,
                          "kind": "intentions", "model_id": "claude-opus-5.5",
                          "budget": 1000000, "resubmitted": False}]


def test_the_anthropic_batch_is_registered_and_goes_once_cancelled(
        app, wired, monkeypatch):  # noqa: F811
    """#693: the batch is recorded with its job; after the admin's cancel
    nothing needs it, and the hourly sweep deletes it once it has ended
    (still running: cancel first, never a delete)."""
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    from backend.utils import anthropic_batch_deletion as abd
    u = _make_user("ines")
    _db.session.commit()
    it.start_infer_intentions_impl(u.id)
    row = AnthropicBatchDeletion.query.one()
    assert (row.batch_id, row.source) == ("b-1", "profile_batch_job")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "k")
    batches = fake.install(monkeypatch)
    batches.add("b-1", status="in_progress")
    assert abd.sweep() == {"needed": 1}     # pending: Loore still reads it

    it.cancel_pending_intentions(u.id)      # cancels at the provider
    assert batches.batches["b-1"] == "canceling"
    assert abd.sweep() == {"running": 1}
    batches.batches["b-1"] = "ended"
    assert abd.sweep() == {"deleted": 1}
    assert batches.calls_of("delete") == ["b-1"]


def test_oversized_count_shrinks_budget_then_submits(app, wired, monkeypatch):  # noqa: F811
    """Sizing via the free count endpoint: an over-limit count shrinks the
    export budget by the real ratio (against min(budget, corpus)) and the
    rebuilt prompt is submitted — no billed probe, no batch round-trip."""
    import backend.tasks.recent_context as rc
    import backend.llm_providers as lp
    monkeypatch.setattr(rc, "_count_total_eligible_tokens", lambda uid: 900_000)
    counts = iter([1_400_000, 800_000])
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, keys: next(counts)))
    u = _make_user("bob")
    _db.session.commit()
    kind, ref = it.start_infer_intentions_impl(u.id)
    assert kind == "batch"
    budget = ref["item"]["budget"]
    # min(1M, 900k corpus) * (1M - 32k output)/1.4M * 0.99 ≈ 616k
    assert budget is not None and 600_000 < budget < 700_000
    assert APICostLog.query.count() == 0  # counting is free — nothing billed


def test_count_unavailable_falls_back_to_full_cap_batch(app, wired, monkeypatch):  # noqa: F811
    """A None count (endpoint down, tiktoken missing) submits at the full
    cap — the poller's overflow-resubmit backstop handles any overflow."""
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, keys: None))
    u = _make_user("carol")
    _db.session.commit()
    kind, ref = it.start_infer_intentions_impl(u.id)
    assert kind == "batch" and ref["item"]["budget"] == 1_000_000


def test_sizing_that_never_converges_raises(app, wired, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, keys: 2_000_000))
    u = _make_user("noel")
    _db.session.commit()
    with pytest.raises(lp.PromptTooLongError):
        it.start_infer_intentions_impl(u.id)
    assert wired == []  # nothing submitted


def test_fit_by_count_shrinks_and_reuses_first_built(app, monkeypatch):  # noqa: F811
    """The shared sizing helper: reuses first_built (no duplicate build),
    shrinks against min(budget, corpus), returns the rebuilt result."""
    import backend.llm_providers as lp
    counts = iter([400_000, 100_000])
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda m, msgs, k: next(counts)))
    builds = []

    def build(budget):
        builds.append(budget)
        return ([{"role": "user", "content": [
            {"type": "text", "text": f"P[{budget}]"}]}], budget)

    built, budget, real = lp.fit_by_count(
        "claude-opus-4.8", {}, 192_000, 90_000, build,
        first_built=([{"role": "user", "content": [
            {"type": "text", "text": "P[first]"}]}], "first"),
        max_rounds=3, min_budget=5000)
    # first_built counted (over) -> one rebuild at the shrunk budget
    assert builds == [pytest.approx(90_000 * 192_000 / 400_000 * 0.99, abs=2)]
    assert built[1] == builds[0] and budget == builds[0]
    assert real == 100_000


def test_fit_by_count_none_count_returns_first(app, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda m, msgs, k: None))
    built, budget, real = lp.fit_by_count(
        "claude-opus-4.8", {}, 192_000, 90_000,
        lambda b: ([{"role": "user", "content": [
            {"type": "text", "text": "P"}]}], b))
    assert built is not None and budget == 90_000 and real is None


def test_apply_intentions_item_saves_at_batch_price(app, wired):  # noqa: F811
    u = _make_user("dave")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    saved = it.apply_intentions_item(u, item, {"content": "# Endorsed\nX",
                                               "input_tokens": 100_000, "output_tokens": 1_000})
    assert saved["batch"] is True and saved["version"] == 1
    log = APICostLog.query.filter_by(user_id=u.id, request_type="intentions_infer").one()
    # An item without a model_id ran on the pinned Opus 4.8: priced so.
    assert log.cost_microdollars == int((100_000 * 5.0 + 1_000 * 25.0) * 0.5)  # batch = 50%
    assert log.model_id == "claude-opus-4.8"
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 1


def test_empty_truncated_output_saves_no_version(app, wired, monkeypatch):  # noqa: F811
    """#368: output cut off before any text — batch or sync — saves no
    artifact version (the previous one stays current), raises, and keeps
    the cost row."""
    from backend.llm_providers import EmptyTruncatedOutputError
    import backend.llm_providers as lp
    u = _make_user("ivan")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    with pytest.raises(EmptyTruncatedOutputError):
        it.apply_intentions_item(u, item, {
            "content": "", "truncated": True,
            "input_tokens": 100_000, "output_tokens": 32_000})
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda model_id, messages, keys, **kw: {
            "content": " ", "truncated": True, "total_tokens": 132_000,
            "input_tokens": 100_000, "output_tokens": 32_000}))
    with pytest.raises(EmptyTruncatedOutputError):
        it.run_infer_intentions_sync_impl(u.id)
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 0
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="intentions_infer").count() == 2
    # Both rows are marked refused: the admin column reads them as "failed"
    # (batch and sync alike), not as the older version "complete".
    from backend.utils.refusal_backoff import REFUSED_REF
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="intentions_infer",
        request_ref=REFUSED_REF).count() == 2


@pytest.mark.parametrize("text", ["", "# Endorsed\n- I can't"])
def test_refused_output_saves_no_version(app, wired, monkeypatch, text):  # noqa: F811
    """#470: a model refusal, empty or partial, saves no version, raises
    and marks the cost row refused. A normal result still saves."""
    from backend.llm_providers import EmptyTruncatedOutputError
    from backend.utils.refusal_backoff import REFUSED_REF
    u = _make_user("refused_int")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    with pytest.raises(EmptyTruncatedOutputError) as ei:
        it.apply_intentions_item(u, item, {
            "content": text, "refused": True, "truncated": False,
            "input_tokens": 100_000, "output_tokens": 20})
    assert ei.value.refused is True
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 0
    assert APICostLog.query.filter_by(
        user_id=u.id).one().request_ref == REFUSED_REF
    saved = it.apply_intentions_item(u, item, {
        "content": "# Endorsed\n- fine", "refused": False,
        "input_tokens": 100_000, "output_tokens": 20})
    assert saved["version"] == 1


def test_partial_cut_off_output_still_saves(app, wired):  # noqa: F811
    """A cut-off run that has some text counts as success (#368)."""
    u = _make_user("partial_int")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    saved = it.apply_intentions_item(u, item, {
        "content": "# Endorsed\n- half", "truncated": True,
        "input_tokens": 100_000, "output_tokens": 32_000})
    assert saved["version"] == 1
    assert APICostLog.query.filter_by(user_id=u.id).one().request_ref is None


def test_poller_marks_a_refused_item_gave_up(app, wired, monkeypatch):  # noqa: F811
    """Review finding 4: a batch result refused as empty-and-cut-off marks
    the item gave_up (admin column "failed"), like a twice-failed item."""
    import backend.tasks.profile_batch as pb
    u = _make_user("refused_item")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda ids, keys: (
        {item["custom_id"]: {"content": "", "truncated": True,
                             "input_tokens": 100_000, "output_tokens": 32_000}},
        {}, {}))
    monkeypatch.setattr(pb, "get_api_keys_for_usage", lambda cfg, usage: {})
    monkeypatch.setattr(pb, "apply_batch_key_override", lambda keys, cfg: keys)
    pb._poll_profile_batches()
    _db.session.expire_all()
    row = ProfileBatchJob.query.get(job.id)
    assert row.status == "collected"
    assert row.items[0]["gave_up"] is True
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 0


@pytest.mark.parametrize("save_raises", [True, False])
def test_poller_keeps_the_batch_of_a_result_it_could_not_save(
        app, wired, monkeypatch, save_raises):  # noqa: F811
    """#693 review: a result that came back but whose save raised is
    shown as failed, and its batch stays at Anthropic while Anthropic keeps
    results, for `backfill_intentions.py --collect`; the sweep deletes it
    after that. The saved case is the control: deleted at once."""
    from datetime import datetime, timedelta
    from unittest.mock import MagicMock
    import backend.tasks.profile_batch as pb
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    from backend.utils import anthropic_batch_deletion as abd
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(pb, "get_api_keys_for_usage",
                        lambda cfg, usage: {"anthropic": "k"})
    monkeypatch.setattr(pb, "apply_batch_key_override", lambda keys, cfg: keys)
    u = _make_user("unsaved_item")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "model_id": "claude-opus-5.5", "budget": 1_000_000,
            "resubmitted": False}
    job = _job_for(item)
    abd.register("anthropic", "b-old", "profile_batch_job")
    _db.session.commit()
    batches = fake.install(monkeypatch)
    batches.add("b-old", results=[fake.succeeded(
        item["custom_id"], "# Intentions\nA")])
    if save_raises:
        monkeypatch.setattr(it, "apply_intentions_item", MagicMock(
            side_effect=RuntimeError("db down")))

    pb._poll_profile_batches()

    _db.session.expire_all()
    row = ProfileBatchJob.query.get(job.id)
    assert row.status == "collected"
    if not save_raises:
        assert batches.calls_of("delete") == ["b-old"]
        return
    assert row.items[0]["gave_up"] is True
    assert row.items[0][abd.UNSAVED_RESULT] is True
    assert batches.calls_of("delete") == []
    assert abd.sweep() == {"needed": 1}
    assert abd.sweep(now=datetime.utcnow() + abd.RESULTS_AVAILABLE
                     + timedelta(hours=1)) == {"deleted": 1}
    assert AnthropicBatchDeletion.query.one().deleted_at is not None


def _job_for(item):
    from datetime import datetime
    j = ProfileBatchJob(provider_key="anthropic", batch_id="b-old",
                        status="pending", items=[item], submitted_at=datetime.utcnow())
    _db.session.add(j)
    _db.session.commit()
    return j


def test_failed_item_resubmits_calibrated_from_corpus_not_budget(app, wired, monkeypatch):  # noqa: F811
    """User-110 regression: the corpus (560k DB units) was smaller than the
    1M budget, so scaling the budget re-rendered the identical export. The
    calibration must scale min(budget, corpus) by the real ratio."""
    import backend.tasks.recent_context as rc
    monkeypatch.setattr(rc, "_count_total_eligible_tokens", lambda uid: 560_000)
    u = _make_user("erin")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    monkeypatch.setattr(it, "_failed_item_tokens", lambda pk, bid, cid, keys: (1_496_460, 1_000_000))
    it.handle_failed_intentions_item(u, item, job, {})
    new = ProfileBatchJob.query.filter(ProfileBatchJob.batch_id != "b-old").one()
    assert new.items[0]["resubmitted"] is True
    # min(1M, 560k) * (1M / 1.49646M) * 0.99 ≈ 370k — STRICTLY below the corpus,
    # so the export actually shrinks this time.
    assert 350_000 < new.items[0]["budget"] < 560_000
    # A failure of the resubmitted item gives up (no third job) and the
    # give-up is persisted on the item for the admin column.
    it.handle_failed_intentions_item(u, new.items[0], new, {})
    assert ProfileBatchJob.query.count() == 2
    assert ProfileBatchJob.query.get(new.id).items[0]["gave_up"] is True


def test_failed_item_falls_back_to_70pct_of_corpus_without_counts(app, wired, monkeypatch):  # noqa: F811
    import backend.tasks.recent_context as rc
    monkeypatch.setattr(rc, "_count_total_eligible_tokens", lambda uid: 560_000)
    u = _make_user("gita")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    monkeypatch.setattr(it, "_failed_item_tokens", lambda pk, bid, cid, keys: (None, None))
    it.handle_failed_intentions_item(u, item, job, {})
    new = ProfileBatchJob.query.filter(ProfileBatchJob.batch_id != "b-old").one()
    assert new.items[0]["budget"] == int(560_000 * 0.7)


def test_opted_out_user_refused(app, wired):  # noqa: F811
    u = _make_user("frank")
    u.default_ai_usage = "none"
    _db.session.commit()
    with pytest.raises(RuntimeError, match="opted out"):
        it.start_infer_intentions_impl(u.id)


def test_declined_prefill_consent_refused_when_task_runs(app, wired):  # noqa: F811
    """#346: the admin route refuses too; the task re-checks because the
    answer can change while the run is queued."""
    u = _make_user("gina")
    u.prefill_consent = "no"
    _db.session.commit()
    with pytest.raises(RuntimeError, match="declined"):
        it.start_infer_intentions_impl(u.id)


# ── Sync mode ("run now") + cancel ──────────────────────────────────────────

def test_sync_mode_calls_model_once_and_saves_at_full_price(app, wired, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    calls = []
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda model_id, messages, keys, **kw: (calls.append((model_id, kw)) or {
            "content": "# Endorsed\nY", "total_tokens": 101_000,
            "input_tokens": 100_000, "output_tokens": 1_000})))
    u = _make_user("hana")
    _db.session.commit()
    stages = []
    saved = it.run_infer_intentions_sync_impl(u.id, progress=stages.append)
    assert saved["batch"] is False and saved["version"] == 1
    # One-shot (#803): the provider code sends no cache field to Anthropic.
    assert calls == [("claude-opus-5.5", {"max_tokens": 32000,
                                          "user_id": u.id, "one_shot": True})]
    assert stages and "synchronously" in stages[0]
    log = APICostLog.query.filter_by(user_id=u.id, request_type="intentions_infer").one()
    assert log.cost_microdollars == int(100_000 * 4.0 + 1_000 * 20.0)  # full price
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 1
    assert wired == []                                # nothing submitted
    assert ProfileBatchJob.query.count() == 0         # nothing persisted


def test_sync_mode_retries_smaller_on_prompt_too_long(app, wired, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    budgets = []

    def completion(model_id, messages, keys, **kw):
        text = messages[0]["content"][0]["text"]
        budgets.append(text)
        if len(budgets) == 1:
            raise lp.PromptTooLongError(1_200_000, 1_000_000)
        return {"content": "ok", "total_tokens": 10, "input_tokens": 9, "output_tokens": 1}
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(completion))
    u = _make_user("ivan")
    _db.session.commit()
    saved = it.run_infer_intentions_sync_impl(u.id)
    assert saved["version"] == 1 and len(budgets) == 2
    # The retry rebuilt the export at a smaller budget than the first call.
    first = int(budgets[0].split("EXPORT[")[1].split("]")[0])
    second = int(budgets[1].split("EXPORT[")[1].split("]")[0])
    assert second < first


def test_sync_mode_refuses_opted_out_user(app, wired):  # noqa: F811
    u = _make_user("jo")
    u.default_ai_usage = "none"
    _db.session.commit()
    with pytest.raises(RuntimeError, match="opted out"):
        it.run_infer_intentions_sync_impl(u.id)


def test_cancel_marks_job_and_calls_provider(app, wired, monkeypatch):  # noqa: F811
    u = _make_user("kim")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    cancelled = []
    monkeypatch.setattr(it, "_provider_cancel",
                        lambda pk, bid, keys: cancelled.append((pk, bid)) or None)
    out = it.cancel_pending_intentions(u.id)
    assert out == {"cancelled": 1, "errors": []}
    assert cancelled == [("anthropic", "b-old")]
    job = ProfileBatchJob.query.get(job.id)
    assert job.status == "cancelled" and job.collected_at is not None
    assert job.items[0]["cancelled"] is True
    # Idempotent: nothing left to cancel.
    assert it.cancel_pending_intentions(u.id) == {"cancelled": 0, "errors": []}
    assert it.pending_intentions_jobs(u.id) == []


def test_an_openai_cancel_deletes_the_batch_files(app, wired, monkeypatch):  # noqa: F811
    """#667: nothing reads a cancelled intentions batch again, so its
    files at OpenAI go with the cancel."""
    import backend.utils.llm_batch as lb
    calls = []
    monkeypatch.setattr(
        lb, "openai_batch_cancel_one",
        lambda key, batch_id, delete_files=False: calls.append(
            (key, batch_id, delete_files)))
    keys = {"openai": "k-oai", "anthropic": "k-ant"}
    assert it._provider_cancel("openai:gpt-x", "b-1", keys) is None
    assert calls == [("k-oai", "b-1", True)]


def test_cancel_marks_job_even_when_provider_cancel_fails(app, wired, monkeypatch):  # noqa: F811
    u = _make_user("lea")
    _db.session.commit()
    job = _job_for({"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
                    "budget": 1_000_000, "resubmitted": False})
    monkeypatch.setattr(it, "_provider_cancel", lambda pk, bid, keys: "boom")
    out = it.cancel_pending_intentions(u.id)
    assert out["cancelled"] == 1 and out["errors"] == ["b-old: boom"]
    assert ProfileBatchJob.query.get(job.id).status == "cancelled"


def test_cancel_never_touches_profile_jobs_or_other_users(app, wired, monkeypatch):  # noqa: F811
    u = _make_user("mia")
    other = _make_user("noa")
    _db.session.commit()
    from datetime import datetime
    _db.session.add(ProfileBatchJob(
        provider_key="anthropic", batch_id="b-profile", status="pending",
        items=[{"custom_id": f"u{u.id}-c1", "user_id": u.id, "kind": "chunk"}],
        submitted_at=datetime.utcnow()))
    _db.session.add(ProfileBatchJob(
        provider_key="anthropic", batch_id="b-other", status="pending",
        items=[{"custom_id": f"int-u{other.id}", "user_id": other.id, "kind": "intentions"}],
        submitted_at=datetime.utcnow()))
    _db.session.commit()
    monkeypatch.setattr(it, "_provider_cancel", lambda pk, bid, keys: None)
    assert it.cancel_pending_intentions(u.id) == {"cancelled": 0, "errors": []}
    assert ProfileBatchJob.query.filter_by(status="pending").count() == 2


def test_poller_skips_job_cancelled_mid_poll(app, wired, monkeypatch):  # noqa: F811
    """The provider round-trip in the poller can overlap an admin cancel:
    the refreshed row must be skipped — no collect, no overflow-resubmit."""
    import backend.tasks.profile_batch as pb
    u = _make_user("oli")
    _db.session.commit()
    job = _job_for({"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
                    "budget": 1_000_000, "resubmitted": False})

    def check_and_cancel_meanwhile(batch_ids, keys):
        # Simulate the admin clicking Cancel while the provider call runs.
        from backend.extensions import db
        row = ProfileBatchJob.query.get(job.id)
        row.status = "cancelled"
        db.session.commit()
        return {}, {}, {}  # ended, item failed → would otherwise resubmit
    monkeypatch.setattr(pb, "batch_check_and_collect", check_and_cancel_meanwhile)
    monkeypatch.setattr(pb, "get_api_keys_for_usage", lambda cfg, usage: {})
    monkeypatch.setattr(pb, "apply_batch_key_override", lambda keys, cfg: keys)
    resubmits = []
    monkeypatch.setattr(it, "handle_failed_intentions_item",
                        lambda *a, **k: resubmits.append(a))
    pb._poll_profile_batches()
    assert resubmits == []
    assert ProfileBatchJob.query.get(job.id).status == "cancelled"
    assert wired == []


# ── The user's edit wins (#412) ─────────────────────────────────────────────

def _version(user, generated_by, tokens_used=0, text="mine"):
    a = UserArtifact(user_id=user.id, kind="intentions", title="Intentions",
                     generated_by=generated_by, tokens_used=tokens_used)
    a.set_content(text)
    _db.session.add(a)
    _db.session.commit()
    return a


def _current(user):
    return UserArtifact.latest_for(user.id, "intentions")


def test_who_wrote_a_version_reads_tokens_and_author(app):  # noqa: F811
    """An inference run is the only writer that records tokens; a user's
    save, a revert and a conversation's update (whatever its model) do
    not, so all three are protected."""
    from backend.utils.intentions_versions import (
        changed_by, is_inferred, protected_version)
    u = _make_user("who")
    _db.session.commit()
    assert protected_version(u.id) is None                  # nothing yet
    inferred = _version(u, "claude-opus-4.8", tokens_used=120_000)
    assert is_inferred(inferred) and protected_version(u.id) is None
    for author, by in (("user", "user"), ("manual", "user"),
                       ("revert", "revert"),
                       ("claude-opus-4.8", "conversation"),
                       ("agentic_session", "conversation")):
        v = _version(u, author)
        assert protected_version(u.id).id == v.id, author
        assert changed_by(v) == by
    _version(u, "claude-opus-4.8", tokens_used=90_000)       # a confirmed run
    assert protected_version(u.id) is None


def test_start_refuses_an_unconfirmed_user_version(app, wired):  # noqa: F811
    """The route asks first; the task checks again before anything is
    billed: the confirmed version, in the state it was confirmed in. A
    confirmed run carries the confirmation on its batch item."""
    from backend.utils.intentions_versions import confirmation
    u = _make_user("starter")
    _db.session.commit()
    mine = _version(u, "user")
    confirmed = confirmation(mine)
    with pytest.raises(RuntimeError, match="Their version is kept"):
        it.start_infer_intentions_impl(u.id)
    with pytest.raises(RuntimeError, match="Their version is kept"):
        it.start_infer_intentions_impl(
            u.id, confirmed={**confirmed, "version_id": mine.id + 99})
    with pytest.raises(RuntimeError, match="Their version is kept"):
        it.start_infer_intentions_impl(u.id, confirmed=mine.id)  # an id alone
    assert wired == [] and ProfileBatchJob.query.count() == 0
    _kind, ref = it.start_infer_intentions_impl(u.id, confirmed=confirmed)
    assert ref["item"]["confirmed"] == confirmed
    # Edited in place after the click (same id, new text): refused again.
    mine.set_content("mine, one box ticked")
    _db.session.commit()
    with pytest.raises(RuntimeError, match="Their version is kept"):
        it.start_infer_intentions_impl(u.id, confirmed=confirmed)


def test_batch_result_keeps_a_version_the_user_saved_while_out(app, wired):  # noqa: F811
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    u = _make_user("racer")
    _db.session.commit()
    _version(u, "claude-opus-4.8", tokens_used=100_000, text="inferred")
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    mine = _version(u, "user")                 # saved while the batch was out
    saved = it.apply_intentions_item(u, item, {
        "content": "# Endorsed\nnew", "input_tokens": 100_000, "output_tokens": 1_000})
    assert saved["version"] is None and saved["kept_user_edit"] is True
    assert _current(u).id == mine.id
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 2
    log = APICostLog.query.filter_by(user_id=u.id).one()     # billed, so logged
    assert log.request_ref == KEPT_USER_EDIT_REF and log.cost_microdollars > 0


def test_a_confirmed_run_replaces_only_the_version_it_named(app, wired):  # noqa: F811
    from backend.utils.intentions_versions import confirmation
    u = _make_user("confirmer")
    _db.session.commit()
    mine = _version(u, "user")
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False,
            "confirmed": confirmation(mine)}
    result = {"content": "# Endorsed\nX", "input_tokens": 10, "output_tokens": 1}
    assert it.apply_intentions_item(u, item, result)["version"] == 2
    assert _current(u).tokens_used == 11
    # A version the user saves after the confirmation is protected again.
    again = _version(u, "user", text="mine again")
    assert it.apply_intentions_item(u, item, result)["kept_user_edit"] is True
    assert _current(u).id == again.id


def test_sync_run_keeps_a_version_the_user_saved_meanwhile(app, wired, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    u = _make_user("syncer")
    _db.session.commit()
    _version(u, "claude-opus-4.8", tokens_used=100_000, text="inferred")
    holder = {}

    def completion(model_id, messages, keys, **kw):
        holder["mine"] = _version(u, "claude-opus-5.5")   # a conversation update
        return {"content": "# Endorsed\nY", "total_tokens": 11,
                "input_tokens": 10, "output_tokens": 1}
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(completion))
    saved = it.run_infer_intentions_sync_impl(u.id)
    assert saved["version"] is None and saved["kept_user_edit"] is True
    assert _current(u).id == holder["mine"].id


def test_failed_item_is_not_resubmitted_over_a_user_version(app, wired, monkeypatch):  # noqa: F811
    u = _make_user("failer")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    _version(u, "revert")
    monkeypatch.setattr(it, "_failed_item_tokens", lambda pk, bid, cid, keys: (None, None))
    it.handle_failed_intentions_item(u, item, job, {})
    assert wired == [] and ProfileBatchJob.query.count() == 1
    assert ProfileBatchJob.query.get(job.id).items[0]["kept_user_edit"] is True


def test_backfill_script_skips_and_keeps_a_user_version(app, wired, monkeypatch, capsys):  # noqa: F811
    """backfill_intentions.py has no dialog: a user whose current version
    is their own is skipped before anything is sent, and a result that
    arrives after the user saved one is not saved (cost logged)."""
    import importlib
    import sys
    from unittest.mock import MagicMock
    from backend.utils.intentions_versions import KEPT_USER_EDIT_REF
    # backend.app builds the whole app at import; these checks need none of it.
    monkeypatch.setitem(sys.modules, "backend.app", MagicMock())
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions",
                        raising=False)
    script = importlib.import_module("backend.scripts.backfill_intentions")
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions")

    u = _make_user("backfilled")
    _db.session.commit()
    assert script._eligible(app, u, "claude-opus-4.8") is True
    _version(u, "claude-opus-4.8", tokens_used=100_000, text="inferred")
    assert script._eligible(app, u, "claude-opus-4.8") is True
    mine = _version(u, "user")
    assert script._eligible(app, u, "claude-opus-4.8") is False
    assert "the user's edit wins" in capsys.readouterr().out

    version, cost, _total = script._save_intentions(
        u, "claude-opus-4.8", "# Endorsed\nZ", 10, 1, 11, batch=True)
    assert version is None and cost > 0
    assert _current(u).id == mine.id
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="intentions_backfill").one().request_ref == KEPT_USER_EDIT_REF


@pytest.mark.parametrize("model_known", [False, True])
def test_backfill_script_collect_keeps_a_batch_it_could_not_save(
        app, wired, monkeypatch, capsys, model_known):  # noqa: F811
    """#693 review: `--collect` for a user whose model cannot be resolved
    (the saved model is no longer offered) saves nothing and keeps the
    batch, so the re-run with --model that it asks for saves the result.
    The control: with --model from the start, it is saved and deleted."""
    import importlib
    import sys
    from unittest.mock import MagicMock
    from backend.tests import anthropic_batch_fake as fake
    monkeypatch.setitem(sys.modules, "backend.app", MagicMock())
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions",
                        raising=False)
    script = importlib.import_module("backend.scripts.backfill_intentions")
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(script, "model_for_user", MagicMock(
        side_effect=RuntimeError("Model no longer offered.")))
    u = _make_user("retired_model")
    _db.session.commit()
    batches = fake.install(monkeypatch)
    batches.add("msgbatch_r", results=[fake.succeeded(
        f"int-u{u.id}", "# Intentions\nA")])
    versions = lambda: UserArtifact.query.filter_by(  # noqa: E731
        user_id=u.id, kind="intentions").count()

    if not model_known:
        script.collect_batches(app, ["msgbatch_r"], None)
        assert "Pass --model" in capsys.readouterr().out
        assert versions() == 0
        assert batches.calls_of("delete") == []
        assert "msgbatch_r" in batches.batches

    script.collect_batches(app, ["msgbatch_r"], "claude-opus-5.5")
    assert versions() == 1
    assert batches.calls_of("delete") == ["msgbatch_r"]


@pytest.mark.parametrize("save_fails", [False, True])
def test_backfill_script_collect_deletes_a_saved_anthropic_batch(
        app, wired, monkeypatch, save_fails):  # noqa: F811
    """#693: `--collect` deletes the batch at Anthropic once its result is
    saved; a failed save keeps it for another --collect (that case is a
    control: it passes on main too)."""
    import importlib
    import sys
    from unittest.mock import MagicMock
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    monkeypatch.setitem(sys.modules, "backend.app", MagicMock())
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions",
                        raising=False)
    script = importlib.import_module("backend.scripts.backfill_intentions")
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions")
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "k")
    u = _make_user("collected")
    _db.session.commit()
    batches = fake.install(monkeypatch)
    batches.add("msgbatch_x", results=[fake.succeeded(
        f"int-u{u.id}", "# Intentions\nA")])
    if save_fails:
        monkeypatch.setattr(script, "_save_intentions", MagicMock(
            side_effect=RuntimeError("db down")))

    script.collect_batches(app, ["msgbatch_x"], "claude-opus-5.5")

    if save_fails:
        assert batches.calls_of("delete") == []
        assert AnthropicBatchDeletion.query.count() == 0
    else:
        assert batches.calls_of("delete") == ["msgbatch_x"]
        row = AnthropicBatchDeletion.query.one()
        assert (row.source, row.deleted_at is not None) == (
            "backfill_intentions", True)


def test_intentions_read_before_a_content_deletion_are_not_saved(
        app, wired, monkeypatch):  # noqa: F811
    """Review of #630, finding 2: "Delete all my content" commits while the
    batch uploads, after _prepare read the export. The item's read time is
    taken before that read, so the result is dropped (its cost row
    written) instead of becoming her intentions and outliving the purge."""
    from datetime import datetime, timedelta
    import backend.tasks.intentions as it
    import backend.tasks.profile_batch as pb
    import backend.utils.llm_batch as lb
    from backend.models import UserDataPurge

    u = _make_user("racer")
    _db.session.commit()
    uid = u.id
    marks = {}
    real_submit = lb.batch_submit

    def submit_then_request(by_provider, keys, kind):
        now = datetime.utcnow()
        marks["requested_at"] = now
        _db.session.add(UserDataPurge(
            user_id=uid, source="self", scope="hidden", status="scheduled",
            requested_at=now, first_requested_at=now,
            scheduled_for=now + timedelta(days=30)))
        _db.session.commit()
        return real_submit(by_provider, keys, kind)

    monkeypatch.setattr(lb, "batch_submit", submit_then_request)
    _kind, ref = it.start_infer_intentions_impl(uid)
    job = ProfileBatchJob.query.filter_by(batch_id=ref["batch_id"]).one()
    item = job.items[0]
    assert job.submitted_at > marks["requested_at"]
    assert datetime.fromisoformat(item["read_at"]) < marks["requested_at"]

    monkeypatch.setattr(pb, "batch_check_and_collect", lambda ids, keys: (
        {item["custom_id"]: {"content": "# Endorsed\n- from deleted writing",
                             "input_tokens": 100, "output_tokens": 50}},
        {}, {}))
    monkeypatch.setattr(pb, "get_api_keys_for_usage", lambda cfg, usage: {})
    monkeypatch.setattr(pb, "apply_batch_key_override",
                        lambda keys, cfg: keys)
    pb._poll_profile_batches()
    _db.session.expire_all()
    assert UserArtifact.query.filter_by(user_id=uid,
                                        kind="intentions").count() == 0
    assert APICostLog.query.filter_by(user_id=uid).count() == 1


# ── The account read again before the archive goes out ──────────────────
# A sizing renders the whole archive and counts it at the provider, up to
# MAX_SIZING_ROUNDS times, and a resubmit comes when the first batch ended:
# the account is read again before each count, each submit and each sync
# call. Each change is written as another request would write it (a Core
# statement, so the run's loaded User object keeps the value it began
# with).

def _set_ai_none(user):
    from backend.models import User
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(default_ai_usage="none"))


def _switch_to_openai(user):
    from backend.models import User
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(preferred_model="gpt-6.2-astra"))


def _after_first_export(monkeypatch, action):
    import backend.routes.export_data as ed
    real = ed.build_user_export_content
    done = []

    def export(user, **kw):
        out = real(user, **kw)
        if not done:
            done.append(1)
            action()
        return out
    monkeypatch.setattr(ed, "build_user_export_content", export)


@pytest.mark.parametrize("change", ["AI usage None", "provider"])
@pytest.mark.parametrize("mode", ["batch", "sync"])
def test_a_change_while_the_archive_is_read_sends_nothing(
        app, wired, monkeypatch, change, mode):  # noqa: F811
    """The change lands while the archive is read for the first count:
    no count, no batch, no call."""
    import backend.llm_providers as lp
    u = _make_user(f"changing-{mode}")
    _db.session.commit()
    counted = []
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, messages, keys: counted.append(model_id) or 500_000))
    _after_first_export(monkeypatch, lambda: (
        _set_ai_none if change == "AI usage None" else _switch_to_openai)(u))

    with pytest.raises(RuntimeError):
        if mode == "batch":
            it.start_infer_intentions_impl(u.id)
        else:
            it.run_infer_intentions_sync_impl(u.id)
    assert counted == [] and wired == []


def test_a_failed_item_is_not_resubmitted_once_the_account_is_off(
        app, wired, monkeypatch):  # noqa: F811
    """The first batch failed; the account was set to AI usage None while
    it was out: no resubmit, the item gives up."""
    u = _make_user("off-meanwhile")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    monkeypatch.setattr(it, "_failed_item_tokens",
                        lambda pk, bid, cid, keys: (None, None))
    _set_ai_none(u)

    it.handle_failed_intentions_item(u, item, job, {})

    assert wired == []
    assert ProfileBatchJob.query.count() == 1
    assert ProfileBatchJob.query.get(job.id).items[0]["gave_up"] is True


@pytest.mark.parametrize("mode", ["batch", "sync"])
def test_an_ordinary_run_makes_the_same_requests_as_before(
        app, wired, monkeypatch, mode):  # noqa: F811
    """No account change: the same token counts and the same request or
    call as with the account not read again (the run before)."""
    import backend.llm_providers as lp
    sent = []
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, messages, keys: sent.append(
            ("count", model_id, repr(messages))) or 500_000))
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda model_id, messages, keys, **kw: sent.append(
            ("call", model_id, repr(messages), repr(sorted(
                (k, v) for k, v in kw.items() if k != "user_id"))))
        or {"content": "INTENTIONS", "input_tokens": 10,
            "output_tokens": 5, "total_tokens": 15}))

    def run(name):
        u = _make_user(name)
        _db.session.commit()
        del sent[:], wired[:]
        if mode == "batch":
            it.start_infer_intentions_impl(u.id)
        else:
            it.run_infer_intentions_sync_impl(u.id)
        reqs = [dict(r, custom_id=None, user_id=None)
                for batch in wired for rs in batch.values() for r in rs]
        return list(sent), repr(reqs)

    now = run("ordinary-now")
    monkeypatch.setattr(it, "_stop_if_refused", lambda *a, **k: None)
    before = run("ordinary-before")
    assert now[0] and now == before


# ── An entry changed after the archive was rendered ─────────────────────

def _secret_entry(user):
    from backend.models import Node
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat", token_count=10)
    node.set_content("SECRET ENTRY")
    _db.session.add(node)
    _db.session.commit()
    return node


def _entry_export(monkeypatch, node, after_render):
    """The archive holds the entry while it may be read; ``after_render(n)``
    runs after the n-th render (from 1)."""
    import backend.routes.export_data as ed
    from backend.models import Node
    renders = []

    def export(user, **kw):
        readable = (_db.session.query(Node.ai_usage).filter(
            Node.id == node.id, Node.deleted_at.is_(None)).scalar()
            == "chat")
        renders.append(readable)
        text = "EXPORT" + (" SECRET ENTRY" if readable else "")
        after_render(len(renders))
        return {"content": text,
                "node_ids": {node.id} if readable else set()}
    monkeypatch.setattr(ed, "build_user_export_content", export)
    return renders


def _sends(monkeypatch, wired):
    import backend.llm_providers as lp
    sent = []
    monkeypatch.setattr(lp.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, messages, keys: sent.append(repr(messages))
        or 500_000))
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda model_id, messages, keys, **kw: sent.append(repr(messages))
        or {"content": "INTENTIONS", "input_tokens": 10,
            "output_tokens": 5, "total_tokens": 15}))
    return lambda: sent + [repr(r) for b in wired for rs in b.values()
                           for r in rs]


@pytest.mark.parametrize("how", ["AI usage None", "deleted"])
@pytest.mark.parametrize("mode", ["batch", "sync"])
def test_an_entry_changed_after_the_render_is_not_sent(
        app, wired, monkeypatch, mode, how):  # noqa: F811
    """An entry is marked None (or deleted) right after the archive was
    rendered: the archive is rendered again without it, and neither the
    count nor the batch request or the call carries its text."""
    from datetime import datetime
    from backend.models import Node
    u = _make_user(f"entry-{mode}-{how[:3]}")
    _db.session.commit()
    node = _secret_entry(u)

    def change(n):
        if n == 1:
            values = ({"ai_usage": "none"} if how == "AI usage None"
                      else {"deleted_at": datetime.utcnow()})
            _db.session.execute(Node.__table__.update()
                                .where(Node.__table__.c.id == node.id)
                                .values(**values))
    renders = _entry_export(monkeypatch, node, change)
    sent = _sends(monkeypatch, wired)

    if mode == "batch":
        it.start_infer_intentions_impl(u.id)
    else:
        it.run_infer_intentions_sync_impl(u.id)

    assert renders[:2] == [True, False]
    assert sent() and not any("SECRET" in s for s in sent())


def test_entries_that_keep_changing_stop_the_run_unsent(
        app, wired, monkeypatch):  # noqa: F811
    """After ENTRY_RERENDERS renders again the run stops: nothing sent."""
    from datetime import datetime, timedelta
    from backend.models import Node
    u = _make_user("entry-churn")
    _db.session.commit()
    node = _secret_entry(u)
    import backend.routes.export_data as ed

    def export(user, **kw):
        # Reported as read, then deleted "later" each time.
        _db.session.execute(Node.__table__.update()
                            .where(Node.__table__.c.id == node.id)
                            .values(deleted_at=datetime.utcnow()
                                    + timedelta(minutes=1)))
        return {"content": "EXPORT SECRET ENTRY", "node_ids": {node.id}}
    monkeypatch.setattr(ed, "build_user_export_content", export)
    sent = _sends(monkeypatch, wired)

    with pytest.raises(RuntimeError, match="kept changing"):
        it.start_infer_intentions_impl(u.id)
    assert sent() == []
