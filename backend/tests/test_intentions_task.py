"""The intentions batches of the earlier one-call path, submitted before
A.161: the poller still collects and saves them, gives up a failed one
(no resubmit), and the admin's cancel cancels them. Every new list is a
run read in windows: test_letter_drafts_intentions_runs.py. The user's
model and provider: test_intentions_user_model.py."""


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
    """#368: output cut off before any text saves no artifact version (the
    previous one stays current), raises, and keeps the cost row."""
    from backend.llm_providers import EmptyTruncatedOutputError
    u = _make_user("ivan")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    with pytest.raises(EmptyTruncatedOutputError):
        it.apply_intentions_item(u, item, {
            "content": "", "truncated": True,
            "input_tokens": 100_000, "output_tokens": 32_000})
    assert UserArtifact.query.filter_by(user_id=u.id, kind="intentions").count() == 0
    # The row is marked refused: the admin column reads it as "failed",
    # not as the older version "complete".
    from backend.utils.refusal_backoff import REFUSED_REF
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="intentions_infer",
        request_ref=REFUSED_REF).count() == 1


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


def test_a_failed_item_gives_up_and_nothing_is_sent_again(app, wired):  # noqa: F811
    """A batch of the earlier path that ended without a result is given
    up (the admin column shows "failed"); the one-call path is gone, so
    nothing is resubmitted (A.161)."""
    u = _make_user("erin")
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = _job_for(item)
    it.handle_failed_intentions_item(u, item, job, {})
    assert wired == [] and ProfileBatchJob.query.count() == 1
    assert ProfileBatchJob.query.get(job.id).items[0]["gave_up"] is True


def test_intentions_read_before_a_content_deletion_are_not_saved(
        app, wired):  # noqa: F811
    """Review of #630, finding 2: a batch of the earlier path that read the
    writing before "Delete all my content" is dropped when it is collected
    (its cost row written) instead of becoming her intentions."""
    from datetime import datetime, timedelta
    from backend.models import UserDataPurge
    u = _make_user("racer")
    _db.session.commit()
    read_at = datetime.utcnow() - timedelta(minutes=5)
    now = datetime.utcnow()
    _db.session.add(UserDataPurge(
        user_id=u.id, source="self", scope="hidden", status="scheduled",
        requested_at=now, first_requested_at=now,
        scheduled_for=now + timedelta(days=30)))
    _db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "model_id": "claude-opus-5.5", "read_at": read_at.isoformat()}
    saved = it.apply_intentions_item(u, item, {
        "content": "# Endorsed\n- from deleted writing",
        "input_tokens": 100, "output_tokens": 50}, read_at=read_at)
    assert saved["version"] is None and saved["on_hold"] is True
    assert UserArtifact.query.filter_by(user_id=u.id,
                                        kind="intentions").count() == 0
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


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


