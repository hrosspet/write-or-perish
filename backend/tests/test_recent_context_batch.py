"""#380: recent-context summaries go through the provider Batch API.

Nobody waits on a recent context, so the 10-minute check submits one batch
request per due user instead of calling the model, and a beat collector
saves the results at batch price. Until a batch is collected the prompts
keep reading the previous summary; an empty result is never saved; a
failed item stays stale and counts in the #368 backoff (one more try after
an hour, then stopped), so it is not resubmitted every 10 minutes. Two
billed failures stop the user until a new version; a stop with fewer
billed failures (an outage) lifts after 24 h. The check and the
collector's claim-to-save step share one Redis lock (faked here), so no
user is submitted twice.

Same harness as test_empty_truncated_bg_output: in-memory SQLite,
ENCRYPTION_DISABLED, celery mocked so the modules import. The provider is
never called: batch_submit / batch_check_and_collect / count_tokens /
get_completion and the export builder are faked.
"""
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

# ── Environment ──────────────────────────────────────────────────────────
os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")

sys.modules.setdefault("celery", MagicMock())
sys.modules.setdefault("celery.utils", MagicMock())
sys.modules.setdefault("celery.utils.log", MagicMock())
sys.modules.setdefault("celery.result", MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db          # noqa: E402
from backend.models import (                      # noqa: E402
    APICostLog, Node, RecentContextBatchJob, User, UserProfile,
    UserRecentContext)


ANTHROPIC_MODEL = "claude-opus-5"
OPENAI_MODEL = "gpt-6-astra"
OLD_CUTOFF = datetime(2025, 1, 1)
NEW_CUTOFF = datetime(2025, 6, 1)


@pytest.fixture
def app():
    # Warm celery_app first so it resolves the exports <-> profile_batch
    # import cycle in the safe order (see test_profile_regen_resume).
    import backend.celery_app  # noqa: F401
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["ANTHROPIC_API_KEY"] = "fake-key"
    app.config["OPENAI_API_KEY"] = "fake-key"
    app.config["DEFAULT_LLM_MODEL"] = ANTHROPIC_MODEL
    app.config["SUPPORTED_MODELS"] = {
        ANTHROPIC_MODEL: {
            "provider": "anthropic",
            "api_model": "claude-opus-5-20260101",
            "input_price_per_mtok": 5.0,
            "output_price_per_mtok": 25.0,
            "context_window": 200_000,
        },
        OPENAI_MODEL: {
            "provider": "openai",
            "api_model": "gpt-6-astra",
            "input_price_per_mtok": 10.0,
            "output_price_per_mtok": 50.0,
            "context_window": 1_050_000,
        },
    }
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def rc():
    import backend.tasks.recent_context as rc
    return rc


class _FakeLock:
    """redis-py Lock semantics the batch lock relies on: a non-blocking
    acquire, and a release that only removes the holder's own lock."""

    def __init__(self, held, name):
        self.held, self.name, self.token = held, name, object()

    def acquire(self, blocking=True):
        if self.name in self.held:
            return False
        self.held[self.name] = self.token
        return True

    def release(self):
        if self.held.get(self.name) is not self.token:
            raise RuntimeError("lock not owned")
        del self.held[self.name]


class _FakeLockRedis:
    def __init__(self):
        self.held = {}

    def lock(self, name, timeout=None):
        return _FakeLock(self.held, name)


@pytest.fixture(autouse=True)
def lock_redis(rc, monkeypatch):
    """Every test gets an in-memory lock store: no test touches a real
    Redis, and the check and collector run under the lock as in
    production."""
    fake = _FakeLockRedis()
    monkeypatch.setattr(rc, "_lock_redis", lambda: fake)
    return fake


def _user(name, **kw):
    user = User(username=name, plan="alpha", twitter_id=None, approved=True,
                default_ai_usage="chat", **kw)
    _db.session.add(user)
    _db.session.commit()
    return user


def _previous_summary(user, text="PREVIOUS CONTEXT"):
    row = UserRecentContext(user_id=user.id, generated_by=ANTHROPIC_MODEL,
                            tokens_used=0, ai_usage="chat",
                            source_data_cutoff=OLD_CUTOFF,
                            created_at=datetime(2025, 1, 2))
    row.set_content(text)
    _db.session.add(row)
    _db.session.commit()
    return row


@pytest.fixture
def world(app, rc, monkeypatch):
    """Fakes everything below the scheduler: the token counts that gate a
    user (per user id; default: due), the export, the prompt file, the
    API keys, the token counter, and the provider. Any synchronous model
    call fails the test. The provider class is patched where the module
    under test holds it (rc.LLMProvider): in a full run a sibling test may
    have re-imported backend.llm_providers, and the module's direct path
    reads the real app's keys — local dev has a real, billing key."""
    import backend.routes.export_data as ed

    state = {"new_tokens": {}, "exports": [], "submitted": [],
             "count": lambda msgs: 5_000, "batch_n": 0}
    monkeypatch.setattr(rc, "get_api_keys_for_usage",
                        lambda config, kind: {"anthropic": "fake-key",
                                              "openai": "fake-key"})

    def tokens(uid, since=None):
        return state["new_tokens"].get(uid, 20_000)
    monkeypatch.setattr(rc, "_count_total_eligible_tokens", tokens)
    monkeypatch.setattr(rc, "_count_new_tokens", tokens)

    def export(user, **kw):
        state["exports"].append(kw)
        budget = kw.get("max_tokens")
        return {"content": "recent writing" if budget is None
                else f"recent writing within {budget}",
                "token_count": 12_000 if budget is None else budget,
                "latest_node_created_at": NEW_CUTOFF}
    monkeypatch.setattr(ed, "build_user_export_content", export)
    monkeypatch.setattr(rc, "_load_prompt",
                        lambda name, user_id=None:
                        "PROFILE:{user_profile} DATA:{recent_data}")
    monkeypatch.setattr(rc.LLMProvider, "count_tokens", staticmethod(
        lambda model_id, msgs, keys: state["count"](msgs)))

    def no_sync_call(*a, **k):
        raise AssertionError("the scheduled path must not call the model")
    monkeypatch.setattr(rc.LLMProvider, "get_completion",
                        staticmethod(no_sync_call))

    def fake_submit(requests_by_provider, api_keys, phase=None):
        state["submitted"].append(requests_by_provider)
        state["batch_n"] += 1
        ids = {}
        for provider, reqs in requests_by_provider.items():
            if provider == "anthropic":
                ids["anthropic"] = f"batch{state['batch_n']}-anthropic"
            else:
                for req in reqs:
                    ids[f"openai:{req['api_model']}"] = (
                        f"batch{state['batch_n']}-{req['api_model']}")
        return ids
    monkeypatch.setattr(rc, "batch_submit", fake_submit)
    return state


def _collect_with(rc, monkeypatch, results=None, pending=False, exc=None):
    def fake_collect(batch_ids, api_keys):
        if exc is not None:
            raise exc
        if pending:
            return {}, dict(batch_ids), {}
        return dict(results or {}), {}, {}
    monkeypatch.setattr(rc, "batch_check_and_collect", fake_collect)
    return rc._collect_recent_context_batches()


def _summary(user, text="NEW SUMMARY", **kw):
    return {f"recent_context_{user.id}": {
        "content": text, "input_tokens": 1000, "output_tokens": 100,
        "batch": True, **kw}}


def _check(rc):
    return rc._check_pending_recent_context_updates()


def _job_for(user):
    return [j for j in RecentContextBatchJob.query.all()
            if any(i["user_id"] == user.id for i in j.items)]


def _age_jobs(delta):
    for job in RecentContextBatchJob.query.all():
        if job.collected_at is not None:
            job.collected_at = job.collected_at - delta
    _db.session.commit()


def _age_failures(delta):
    """Move every failure back in time: the batch jobs' collection times
    and the cost rows (where a refusal is recorded)."""
    _age_jobs(delta)
    for log in APICostLog.query.all():
        log.created_at = log.created_at - delta
    _db.session.commit()


def _shown_summary(user):
    """The summary a voice / chat session starting now would embed: the
    version context_artifacts pins for {user_recent} (the same lookup as
    llm_completion.get_user_recent_content without a pinned node)."""
    from backend.utils.context_artifacts import _resolve_latest_artifact
    row_id = _resolve_latest_artifact("recent_context", user.id)
    return (_db.session.get(UserRecentContext, row_id).get_content()
            if row_id is not None else None)


# ── submit ───────────────────────────────────────────────────────────────

def test_check_submits_one_batch_request_per_due_user_on_their_model(
        app, rc, world):
    """The 10-minute check puts each due user in a batch on the model the
    direct call would use, grouped by provider; it calls no model, bills
    nothing, and never submits a user twice while a batch is pending."""
    from backend.utils.llm_nodes import default_model_for

    claude_user = _user("claude-user")
    openai_user = _user("openai-user", preferred_model=OPENAI_MODEL)
    quiet_user = _user("quiet")
    world["new_tokens"][quiet_user.id] = 500       # under the threshold
    in_flight = _user("in-flight")
    _db.session.add(RecentContextBatchJob(
        provider_key="anthropic", batch_id="older", items=[{
            "custom_id": f"recent_context_{in_flight.id}",
            "user_id": in_flight.id, "model_id": ANTHROPIC_MODEL}]))
    # The model's placeholder account authors llm nodes: never a target,
    # so no cost is ever attributed to it.
    placeholder = _user(f"llm-{ANTHROPIC_MODEL}")
    node = Node(user_id=placeholder.id, node_type="llm", ai_usage="chat",
                created_at=datetime.utcnow() - timedelta(hours=1))
    node.set_content("a reply")
    _db.session.add(node)
    _db.session.commit()

    assert _check(rc) == {"status": "ok", "submitted": 2}

    assert len(world["submitted"]) == 1
    by_provider = world["submitted"][0]
    [claude_req] = by_provider["anthropic"]
    [openai_req] = by_provider["openai"]
    assert claude_req["custom_id"] == f"recent_context_{claude_user.id}"
    assert claude_req["model_id"] == default_model_for(claude_user) \
        == ANTHROPIC_MODEL
    assert claude_req["api_model"] == "claude-opus-5-20260101"
    assert openai_req["model_id"] == default_model_for(openai_user) \
        == OPENAI_MODEL
    assert openai_req["api_model"] == "gpt-6-astra"
    # The output cap the direct call gets by default.
    assert claude_req["max_tokens"] == 32_000
    prompt = claude_req["messages"][0]["content"][0]["text"]
    assert prompt == "PROFILE: DATA:recent writing"

    jobs = {j.provider_key: j for j in RecentContextBatchJob.query.filter(
        RecentContextBatchJob.batch_id != "older").all()}
    assert set(jobs) == {"anthropic", "openai:gpt-6-astra"}
    [meta] = jobs["anthropic"].items
    assert meta["user_id"] == claude_user.id
    assert meta["source_data_cutoff"] == NEW_CUTOFF.isoformat()
    assert meta["source_tokens"] == 12_000
    assert jobs["openai:gpt-6-astra"].items[0]["user_id"] == openai_user.id
    assert all(j.status == "pending" for j in jobs.values())

    # Nothing billed at submit time; nothing saved yet.
    assert APICostLog.query.count() == 0
    assert UserRecentContext.query.count() == 0

    # The next check submits nothing: everyone due is in a pending batch.
    assert _check(rc) == {"status": "ok", "submitted": 0}
    assert len(world["submitted"]) == 1


def test_paused_updates_submit_nothing(app, rc, world):
    _user("due")
    app.config["PROFILE_UPDATES_PAUSED"] = True
    assert _check(rc)["submitted"] == 0
    assert world["submitted"] == []


def test_an_oversize_prompt_is_shrunk_before_it_is_submitted(
        app, rc, world):
    """A batch request gets no prompt-too-long retry, so the window is
    counted and shrunk before submitting (the direct path shrinks it
    after a rejection)."""
    user = _user("long-writer")
    counts = iter([250_000, 100_000])
    world["count"] = lambda msgs: next(counts)

    assert _check(rc)["submitted"] == 1
    budget = world["exports"][-1]["max_tokens"]
    assert budget is not None and budget < 12_000
    [req] = world["submitted"][0]["anthropic"]
    assert req["messages"][0]["content"][0]["text"].endswith(
        f"within {budget}")
    assert _job_for(user)[0].items[0]["source_tokens"] == budget


# ── collect ──────────────────────────────────────────────────────────────

def test_previous_summary_stays_in_use_until_the_batch_is_collected(
        app, rc, world, monkeypatch):
    user = _user("voice-user")
    _previous_summary(user)
    assert _check(rc)["submitted"] == 1

    # Submitted, not ended: the prompts still read the previous summary.
    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    assert _collect_with(rc, monkeypatch, pending=True) == {
        "collected": 0, "abandoned": 0}
    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    assert _job_for(user)[0].status == "pending"

    # Collected: the new summary replaces it.
    assert _collect_with(rc, monkeypatch, _summary(user)) == {
        "collected": 1, "abandoned": 0}
    shown = _shown_summary(user)
    assert shown.endswith("NEW SUMMARY")
    assert shown != "PREVIOUS CONTEXT"


def test_collector_saves_at_batch_price_on_the_human_owner(
        app, rc, world, monkeypatch):
    user = _user("owner")
    profile = UserProfile(user_id=user.id, generated_by=ANTHROPIC_MODEL,
                          tokens_used=0, ai_usage="chat",
                          generation_type="initial",
                          source_data_cutoff=OLD_CUTOFF,
                          created_at=datetime(2025, 1, 1))
    profile.set_content("THE PROFILE")
    _db.session.add(profile)
    _db.session.commit()
    assert _check(rc)["submitted"] == 1
    prompt = world["submitted"][0]["anthropic"][0][
        "messages"][0]["content"][0]["text"]
    assert prompt == "PROFILE:THE PROFILE DATA:recent writing"

    _collect_with(rc, monkeypatch, _summary(user, "BATCHED SUMMARY"))

    log = APICostLog.query.one()
    assert log.user_id == user.id                 # the human, not llm-*
    assert log.request_type == "recent_context"
    assert log.model_id == ANTHROPIC_MODEL
    # 1000 in x $5 + 100 out x $25 = 7500 microdollars, halved for batch.
    assert log.cost_microdollars == 3750
    assert log.request_ref is None

    row = UserRecentContext.query.one()
    assert row.generated_by == ANTHROPIC_MODEL
    assert row.profile_id == profile.id
    assert row.source_data_cutoff == NEW_CUTOFF
    assert row.source_tokens_covered == 12_000
    assert row.tokens_used == 1100
    assert row.ai_usage == "chat"
    assert row.get_content().endswith("BATCHED SUMMARY")

    [job] = _job_for(user)
    assert job.status == "collected"
    assert job.items[0]["outcome"] == "saved"


def test_a_failed_item_stays_stale_and_is_retried_once_then_stops(
        app, rc, world, monkeypatch):
    """No result for the item (errored / expired at the provider): nothing
    saved, nothing billed, the previous summary stays. The user is
    retried by one later check (after the hour's wait), not every 10
    minutes; a second failure in a row stops the job and reports it (for
    24 h, as neither failure was billed: see the outage test below)."""
    from backend.utils import refusal_backoff
    stops = []
    monkeypatch.setattr(refusal_backoff, "report_stop",
                        lambda *a, **k: stops.append((a, k)))
    user = _user("unlucky")
    _previous_summary(user)

    assert _check(rc)["submitted"] == 1
    assert _collect_with(rc, monkeypatch, results={}) == {
        "collected": 1, "abandoned": 0}
    [job] = _job_for(user)
    assert job.status == "collected"
    assert job.items[0]["outcome"] == "failed"
    assert job.items[0]["billed"] is False
    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    assert APICostLog.query.count() == 0
    assert stops == []

    # The next checks inside the hour leave it alone...
    assert _check(rc)["submitted"] == 0
    assert _check(rc)["submitted"] == 0
    # ...the first one after it retries, once.
    _age_jobs(timedelta(hours=1, minutes=1))
    assert _check(rc)["submitted"] == 1
    assert _check(rc)["submitted"] == 0           # pending: not again
    assert len(world["submitted"]) == 2

    # A second failure in a row stops the job for this user.
    _collect_with(rc, monkeypatch, results={})
    assert len(stops) == 1
    assert stops[0][0][0] == user.id
    assert stops[0][1]["until"] is not None       # lifts after 24 h
    _age_jobs(timedelta(hours=3))
    assert _check(rc)["submitted"] == 0
    assert _shown_summary(user) == "PREVIOUS CONTEXT"

    # A new profile version restarts it (as after a refused output).
    profile = UserProfile(user_id=user.id, generated_by=ANTHROPIC_MODEL,
                          tokens_used=0, ai_usage="chat",
                          generation_type="update",
                          source_data_cutoff=OLD_CUTOFF)
    profile.set_content("NEWER PROFILE")
    _db.session.add(profile)
    _db.session.commit()
    assert _check(rc)["submitted"] == 1


def test_an_expired_openai_batch_saves_and_bills_what_finished(
        app, rc, world, monkeypatch):
    """#419, through the real collect helper with the OpenAI SDK faked:
    the batch expired with one request finished. OpenAI bills it and
    returns it, so it is saved with a cost row on its owner; the request
    that never ran fails unbilled, at once, like any failed item."""
    import json
    import types
    from types import SimpleNamespace
    from backend.utils import llm_batch
    done = _user("done", preferred_model=OPENAI_MODEL)
    late = _user("late", preferred_model=OPENAI_MODEL)
    assert _check(rc)["submitted"] == 2
    [job] = RecentContextBatchJob.query.all()
    assert job.provider_key == "openai:gpt-6-astra"

    client = MagicMock()
    client.batches.retrieve.return_value = SimpleNamespace(
        status="expired", created_at=1000, expired_at=1000 + 86400,
        output_file_id="file-out", error_file_id="file-err",
        request_counts=SimpleNamespace(total=2, completed=1, failed=1))
    files = {
        "file-out": [{"custom_id": f"recent_context_{done.id}", "response": {
            "status_code": 200, "body": {
                "choices": [{"message": {"content": "FINISHED SUMMARY"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1000,
                          "completion_tokens": 100}}}}],
        "file-err": [{"custom_id": f"recent_context_{late.id}",
                      "response": None, "error": {
                          "code": "batch_expired", "message": "not run"}}],
    }
    client.files.content.side_effect = lambda fid: SimpleNamespace(
        content="".join(json.dumps(e) + "\n" for e in files[fid]).encode())
    fake = types.ModuleType("openai")
    fake.OpenAI = MagicMock(return_value=client)
    monkeypatch.setitem(sys.modules, "openai", fake)
    monkeypatch.setattr(rc, "batch_check_and_collect",
                        llm_batch.batch_check_and_collect)

    assert rc._collect_recent_context_batches() == {
        "collected": 1, "abandoned": 0}

    log = APICostLog.query.one()
    assert (log.user_id, log.model_id) == (done.id, OPENAI_MODEL)
    # 1000 in x $10 + 100 out x $50 = 15000 microdollars, halved for batch.
    assert log.cost_microdollars == 7500
    assert _shown_summary(done).endswith("FINISHED SUMMARY")
    assert _shown_summary(late) is None
    _db.session.expire_all()
    outcomes = {i["user_id"]: (i["outcome"], i["billed"])
                for i in RecentContextBatchJob.query.one().items}
    assert outcomes == {done.id: ("saved", True), late.id: ("failed", False)}


def test_an_empty_cut_off_result_is_billed_refused_and_backs_off(
        app, rc, world, monkeypatch):
    from backend.utils.refusal_backoff import REFUSED_REF
    user = _user("thinker")
    _previous_summary(user)
    assert _check(rc)["submitted"] == 1

    _collect_with(rc, monkeypatch, _summary(
        user, "", truncated=True, output_tokens=32_000))

    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    assert UserRecentContext.query.count() == 1
    log = APICostLog.query.one()
    assert log.request_ref == REFUSED_REF
    assert log.user_id == user.id
    # Billed at batch price: (1000 x $5 + 32000 x $25) / 2.
    assert log.cost_microdollars == 402_500
    assert _job_for(user)[0].items[0]["outcome"] == "refused"
    # One strike (the cost row; the item is not counted a second time).
    assert _check(rc)["submitted"] == 0
    APICostLog.query.update({"created_at": datetime.utcnow()
                             - timedelta(hours=1, minutes=1)})
    _db.session.commit()
    assert _check(rc)["submitted"] == 1


@pytest.mark.parametrize("text", ["", "I am not able to summarise"])
def test_a_refused_result_is_billed_refused_and_keeps_the_old_summary(
        app, rc, world, monkeypatch, text):
    """#470: a model refusal (no text, or partial text) saves nothing, is
    one strike for the backoff, and the previous summary stays."""
    from backend.utils.refusal_backoff import REFUSED_REF
    user = _user("refusedctx")
    _previous_summary(user)
    assert _check(rc)["submitted"] == 1

    _collect_with(rc, monkeypatch, _summary(
        user, text, refused=True, truncated=False, output_tokens=20))

    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    assert UserRecentContext.query.count() == 1
    assert APICostLog.query.one().request_ref == REFUSED_REF
    assert _job_for(user)[0].items[0]["outcome"] == "refused"
    assert _check(rc)["submitted"] == 0           # backoff, as for #368


def test_a_normal_result_still_saves(app, rc, world, monkeypatch):
    user = _user("normalctx")
    _previous_summary(user)
    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, _summary(user, "NEW SUMMARY",
                                            refused=False))
    assert _shown_summary(user).endswith("NEW SUMMARY")


def test_an_empty_result_that_was_not_cut_off_is_billed_and_not_saved(
        app, rc, world, monkeypatch):
    user = _user("silent")
    _previous_summary(user)
    _check(rc)
    _collect_with(rc, monkeypatch, _summary(user, "  \n"))

    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    log = APICostLog.query.one()
    assert log.request_ref is None
    assert log.cost_microdollars == 3750
    assert _job_for(user)[0].items[0]["outcome"] == "failed"
    assert _job_for(user)[0].items[0]["billed"] is True
    assert _check(rc)["submitted"] == 0           # waits like a failure


def _raise_not_found():
    return RuntimeError("404: no such batch")


@pytest.mark.parametrize("mode", ["pending", "unreadable"])
def test_a_batch_it_cannot_close_is_abandoned_after_the_window(
        app, rc, world, monkeypatch, mode):
    """Abandoned after the providers' 24h window plus slack — the 25h the
    digest collector uses, the same constant."""
    from backend.utils import llm_batch
    from backend.tasks import external_digest
    assert rc.BATCH_JOB_MAX_AGE == timedelta(hours=25)
    assert rc.BATCH_JOB_MAX_AGE is llm_batch.BATCH_JOB_MAX_AGE \
        is external_digest.BATCH_JOB_MAX_AGE

    user = _user("lost-batch")
    _previous_summary(user)
    _check(rc)
    kwargs = ({"pending": True} if mode == "pending"
              else {"exc": _raise_not_found()})

    # A young batch stays pending, readable or not.
    assert _collect_with(rc, monkeypatch, **kwargs) == {
        "collected": 0, "abandoned": 0}
    assert _job_for(user)[0].status == "pending"

    [job] = _job_for(user)
    job.submitted_at = datetime.utcnow() - timedelta(hours=25, minutes=1)
    _db.session.commit()
    assert _collect_with(rc, monkeypatch, **kwargs) == {
        "collected": 0, "abandoned": 1}
    [job] = _job_for(user)
    assert job.status == "abandoned"
    assert job.items[0]["outcome"] == "failed"
    assert user.id not in rc._users_in_pending_batches()
    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    # Counted as a failure: retried after the wait, not at once.
    assert _check(rc)["submitted"] == 0
    _age_jobs(timedelta(hours=1, minutes=1))
    assert _check(rc)["submitted"] == 1


@pytest.mark.parametrize("provider_key", ["openai:gpt-x", "anthropic"])
def test_an_abandoned_openai_batch_is_dropped_with_its_files(
        app, rc, world, monkeypatch, provider_key):
    """#667: nothing reads an abandoned batch again, so an OpenAI one is
    cancelled if it still runs and its files are deleted."""
    user = _user("dropped-batch")
    _previous_summary(user)
    _check(rc)
    [job] = _job_for(user)
    job.provider_key = provider_key
    job.submitted_at = datetime.utcnow() - timedelta(hours=25, minutes=1)
    _db.session.commit()
    dropped = []
    monkeypatch.setattr(rc, "drop_openai_batch",
                        lambda key, batch_id: dropped.append(batch_id))

    assert _collect_with(rc, monkeypatch, pending=True) == {
        "collected": 0, "abandoned": 1}
    assert dropped == ([job.batch_id] if provider_key != "anthropic" else [])


def test_an_overlapping_collector_run_does_not_save_twice(
        app, rc, world, monkeypatch):
    user = _user("raced")
    _check(rc)
    [job] = _job_for(user)

    def other_run_claims_first(batch_ids, api_keys):
        RecentContextBatchJob.query.filter_by(id=job.id).update(
            {"status": "collected", "collected_at": datetime.utcnow()})
        _db.session.commit()
        return _summary(user), {}, {}
    monkeypatch.setattr(rc, "batch_check_and_collect",
                        other_run_claims_first)

    assert rc._collect_recent_context_batches() == {
        "collected": 0, "abandoned": 0}
    assert UserRecentContext.query.count() == 0
    assert APICostLog.query.count() == 0


@pytest.mark.parametrize("delete_fails", [False, True])
def test_the_anthropic_batch_is_registered_and_deleted_once_saved(
        app, rc, world, monkeypatch, delete_fails):
    """#693: the batch is recorded with its job, and deleted at Anthropic
    after the summary and the job are saved, never before; a failed
    delete leaves the job collected and is counted for the sweep."""
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    user = _user("deleted-batch")
    _check(rc)
    [job] = _job_for(user)
    row = AnthropicBatchDeletion.query.one()
    assert (row.batch_id, row.source) == (job.batch_id,
                                          "recent_context_batch_job")
    batches = fake.install(monkeypatch)
    batches.add(job.batch_id, results=[fake.succeeded(
        f"recent_context_{user.id}", "BATCHED SUMMARY", 1000, 100)])
    seen = []

    def on_delete(batch_id):
        _db.session.expire_all()
        seen.append((RecentContextBatchJob.query.get(job.id).status,
                     UserRecentContext.query.count()))
    batches.on_delete = on_delete
    if delete_fails:
        batches.delete_error = RuntimeError("503")

    assert rc._collect_recent_context_batches() == {
        "collected": 1, "abandoned": 0}
    assert seen == [("collected", 1)]
    _db.session.expire_all()
    row = AnthropicBatchDeletion.query.one()
    assert (row.deleted_at is None, row.attempts) == (
        (True, 1) if delete_fails else (False, 0))


def test_a_run_that_lost_the_claim_deletes_no_anthropic_batch(
        app, rc, world, monkeypatch):
    """#693: the run that won the claim saves and deletes; the other one
    leaves the batch alone. A control: passes on main too."""
    from backend.tests import anthropic_batch_fake as fake
    from backend.utils.llm_batch import CollectedResults
    user = _user("raced-delete")
    _check(rc)
    [job] = _job_for(user)
    batches = fake.install(monkeypatch)
    batches.add(job.batch_id)

    def other_run_claims_first(batch_ids, api_keys):
        RecentContextBatchJob.query.filter_by(id=job.id).update(
            {"status": "collected", "collected_at": datetime.utcnow()})
        _db.session.commit()
        results = CollectedResults(_summary(user))
        results.anthropic_batches.append(job.batch_id)
        return results, {}, {}
    monkeypatch.setattr(rc, "batch_check_and_collect",
                        other_run_claims_first)

    rc._collect_recent_context_batches()
    assert batches.calls_of("delete") == []


def test_a_result_for_an_account_opted_out_meanwhile_is_billed_not_saved(
        app, rc, world, monkeypatch):
    user = _user("opted-out-later")
    _check(rc)
    user.default_ai_usage = "none"
    _db.session.commit()

    _collect_with(rc, monkeypatch, _summary(user))
    assert UserRecentContext.query.count() == 0
    assert APICostLog.query.one().cost_microdollars == 3750
    assert _job_for(user)[0].items[0]["outcome"] == "skipped"


def _hold_writing(user, account=False):
    """A waiting "Delete all my content" of *user* (#590), or with
    *account* an account deletion (#269)."""
    from datetime import datetime, timedelta
    from backend.models import UserDataPurge
    now = datetime.utcnow()
    job = UserDataPurge(user_id=user.id, source="self",
                        scope="all" if account else "hidden",
                        delete_account=account, status="scheduled",
                        requested_at=now, first_requested_at=now,
                        scheduled_for=now + timedelta(days=30))
    _db.session.add(job)
    _db.session.commit()
    return job


def test_a_summary_read_before_a_content_deletion_is_not_saved(
        app, rc, world, monkeypatch):
    """#590: "Delete all my content" came after the batch request read the
    writing: the result is billed and not saved. The account is not on
    hold: the next check sends a request again (it reads only what is
    not hidden, the writing since), and the direct path runs and saves."""
    user = _user("hidden-meanwhile")
    _check(rc)
    hold = _hold_writing(user)

    _collect_with(rc, monkeypatch, _summary(user))
    assert UserRecentContext.query.count() == 0
    assert APICostLog.query.count() == 1
    assert _job_for(user)[0].items[0]["outcome"] == "skipped"

    world["submitted"].clear()
    _check(rc)
    assert world["submitted"] != []
    calls = []

    def completion(*a, **k):
        calls.append(a)
        return {"content": "A FRESH SUMMARY", "input_tokens": 10,
                "output_tokens": 5, "total_tokens": 15}
    monkeypatch.setattr(rc.LLMProvider, "get_completion",
                        staticmethod(completion))
    rc._generate_recent_context_impl(user.id)
    assert len(calls) == 1
    assert _shown_summary(user).endswith("A FRESH SUMMARY")
    assert hold.status == "scheduled"


def test_a_summary_read_during_a_restored_deletion_is_not_saved(
        app, rc, world, monkeypatch):
    """Review of #630, finding 1: the summary was read during a deletion
    (the new writing only) and collected after the restore. The restored
    content is back, so it is not saved; its cost row is written."""
    from datetime import datetime, timedelta
    user = _user("restored-meanwhile")
    _check(rc)
    hold = _hold_writing(user)
    hold.first_requested_at = hold.requested_at = (
        datetime.utcnow() - timedelta(minutes=5))
    hold.status = "cancelled"
    hold.cancelled_at = datetime.utcnow() + timedelta(seconds=1)
    _db.session.commit()

    _collect_with(rc, monkeypatch, _summary(user))
    assert UserRecentContext.query.count() == 0
    assert APICostLog.query.count() == 1
    assert _job_for(user)[0].items[0]["outcome"] == "skipped"


def test_no_summary_while_the_account_is_deleted(app, rc, world, monkeypatch):
    """An account deletion (#269) still holds everything: no new request
    goes out, and the direct path builds nothing."""
    user = _user("account-deleted")
    _hold_writing(user, account=True)
    world["submitted"].clear()
    _check(rc)
    assert world["submitted"] == []
    calls = []
    monkeypatch.setattr(rc.LLMProvider, "get_completion",
                        staticmethod(lambda *a, **k: calls.append(a)))
    rc._generate_recent_context_impl(user.id)
    assert calls == []


def test_a_result_older_than_the_saved_summary_is_not_saved(
        app, rc, world, monkeypatch):
    """The direct path's 'nothing new' guard, re-checked at save time: if
    a summary covering this window was saved while the batch ran, the
    batch result does not replace it."""
    user = _user("covered")
    _check(rc)
    newer = UserRecentContext(user_id=user.id, generated_by=ANTHROPIC_MODEL,
                              tokens_used=0, ai_usage="chat",
                              source_data_cutoff=NEW_CUTOFF)
    newer.set_content("SAVED MEANWHILE")
    _db.session.add(newer)
    _db.session.commit()

    _collect_with(rc, monkeypatch, _summary(user))
    assert _shown_summary(user) == "SAVED MEANWHILE"
    assert APICostLog.query.count() == 1
    assert _job_for(user)[0].items[0]["outcome"] == "skipped"


# ── billed and unbilled failures (#380 review) ───────────────────────────

def _record_stops(monkeypatch):
    from backend.utils import refusal_backoff
    stops = []
    monkeypatch.setattr(refusal_backoff, "report_stop",
                        lambda *a, **k: stops.append(k))
    return stops


def _new_profile(user):
    profile = UserProfile(user_id=user.id, generated_by=ANTHROPIC_MODEL,
                          tokens_used=0, ai_usage="chat",
                          generation_type="update",
                          source_data_cutoff=OLD_CUTOFF)
    profile.set_content("NEWER PROFILE")
    _db.session.add(profile)
    _db.session.commit()


def test_an_outage_stops_a_user_for_24_hours_then_retries_once_a_day(
        app, rc, world, monkeypatch):
    """Failures nobody was billed for (an item that errored at the
    provider, a batch unreadable until it is abandoned) say nothing about
    the user's input. Two in a row stop the user for 24 h, not until
    their next profile version: the first check after that retries once,
    and another such failure stops it for another 24 h. The stop is still
    reported."""
    from backend.utils import refusal_backoff
    stops = _record_stops(monkeypatch)
    user = _user("outage")
    _previous_summary(user)

    # 1st failure: the item errored at the provider.
    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, results={})
    _age_jobs(timedelta(hours=1, minutes=1))
    # 2nd failure: the retry's batch stays unreadable and is abandoned.
    assert _check(rc)["submitted"] == 1
    [job] = RecentContextBatchJob.query.filter_by(status="pending").all()
    job.submitted_at = datetime.utcnow() - timedelta(hours=25, minutes=1)
    _db.session.commit()
    assert _collect_with(rc, monkeypatch, exc=_raise_not_found()) == {
        "collected": 0, "abandoned": 1}
    assert job.items[0]["billed"] is False
    assert len(stops) == 1
    assert stops[0]["until"] is not None

    # Stopped for 24 h after the newer failure...
    _age_jobs(timedelta(hours=23, minutes=58))
    assert _check(rc)["submitted"] == 0
    # ...then retried once.
    _age_jobs(timedelta(minutes=3))
    assert _check(rc)["submitted"] == 1
    assert _check(rc)["submitted"] == 0           # in flight

    # The outage goes on: stopped for another 24 h, reported again.
    _collect_with(rc, monkeypatch, results={})
    assert len(stops) == 2
    _age_jobs(timedelta(hours=23))
    assert _check(rc)["submitted"] == 0
    _age_jobs(timedelta(hours=1, minutes=1))
    assert _check(rc)["submitted"] == 1

    # The provider is back: the summary is saved and the streak ends.
    assert _collect_with(rc, monkeypatch, _summary(user))["collected"] == 1
    assert _shown_summary(user).endswith("NEW SUMMARY")
    assert refusal_backoff.recent_context_backoff_state(user.id) == (
        0, None, False)


@pytest.mark.parametrize("second", ["refused", "empty"])
def test_two_billed_failures_stop_until_a_new_version(
        app, rc, world, monkeypatch, second):
    """Peter's #368 rule stays for failures we are billed for: two in a
    row (a refused cut-off output, then a refused or an empty one) stop
    the user until a new recent context or profile version, however long
    it waits."""
    stops = _record_stops(monkeypatch)
    user = _user("refuser")
    _previous_summary(user)

    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, _summary(
        user, "", truncated=True, output_tokens=32_000))
    _age_failures(timedelta(hours=1, minutes=1))
    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, _summary(
        user, "", truncated=(second == "refused"), output_tokens=500))

    assert APICostLog.query.count() == 2          # both billed
    assert len(stops) == 1
    assert stops[0]["until"] is None              # until a new version
    _age_failures(timedelta(days=30))
    assert _check(rc)["submitted"] == 0
    assert _shown_summary(user) == "PREVIOUS CONTEXT"

    _new_profile(user)
    assert _check(rc)["submitted"] == 1


def test_one_billed_and_one_unbilled_failure_stop_for_24_hours(
        app, rc, world, monkeypatch):
    """Only billed failures count toward the stop that lasts until a new
    version. A refused output followed by an outage failure stops the
    user for 24 h; a second billed failure after that stops it until a
    new version."""
    stops = _record_stops(monkeypatch)
    user = _user("mixed")
    _previous_summary(user)

    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, _summary(
        user, "", truncated=True, output_tokens=32_000))
    _age_failures(timedelta(hours=1, minutes=1))
    assert _check(rc)["submitted"] == 1
    _collect_with(rc, monkeypatch, results={})    # outage, not billed
    assert stops[-1]["until"] is not None
    _age_failures(timedelta(hours=24, minutes=1))
    assert _check(rc)["submitted"] == 1

    _collect_with(rc, monkeypatch, _summary(
        user, "", truncated=True, output_tokens=32_000))
    assert stops[-1]["until"] is None
    _age_failures(timedelta(days=30))
    assert _check(rc)["submitted"] == 0


# ── one lock for the check and the collector (#380 review) ───────────────

def test_the_check_and_the_collector_skip_while_the_lock_is_held(
        app, rc, world, monkeypatch, lock_redis):
    user = _user("locked-out")
    with rc.recent_context_batch_lock() as acquired:
        assert acquired is True
        assert _check(rc) == {"status": "locked", "submitted": 0}
    assert world["submitted"] == []
    assert _check(rc) == {"status": "ok", "submitted": 1}

    # An ended batch is not claimed while a check holds the lock: nothing
    # billed or saved, the user stays in flight, the next run collects.
    with rc.recent_context_batch_lock():
        assert _collect_with(rc, monkeypatch, _summary(user)) == {
            "collected": 0, "abandoned": 0}
    assert _job_for(user)[0].status == "pending"
    assert APICostLog.query.count() == 0
    assert user.id in rc._users_in_pending_batches()
    assert _collect_with(rc, monkeypatch, _summary(user)) == {
        "collected": 1, "abandoned": 0}
    assert lock_redis.held == {}                  # released


def test_overlapping_checks_submit_a_user_once(app, rc, world, monkeypatch):
    """Two check runs can overlap (beat messages queued up behind busy
    workers). Both used to read the users in flight before either
    committed its job, and both submitted the same user. A run that starts
    inside another run's user loop now finds the lock held and skips."""
    user = _user("overlap")
    inner = []
    real = rc._should_generate_recent_context

    def overtaken_by_a_second_run(u):
        if not inner:
            inner.append(_check(rc))
        return real(u)
    monkeypatch.setattr(rc, "_should_generate_recent_context",
                        overtaken_by_a_second_run)

    assert _check(rc) == {"status": "ok", "submitted": 1}
    assert inner == [{"status": "locked", "submitted": 0}]
    assert len(world["submitted"]) == 1
    assert len(_job_for(user)) == 1


def test_a_check_between_claim_and_save_does_not_resubmit_the_user(
        app, rc, world, monkeypatch):
    """The collector's claim takes the user out of flight before their
    summary is saved. A check in that window found them due and submitted
    them again (billed twice, the second result discarded). The collector
    now holds the lock from the claim until the outcomes are saved."""
    user = _user("claimed")
    assert _check(rc)["submitted"] == 1
    inner = []
    real_apply = rc._apply_item

    def a_check_runs_meanwhile(item, result, batch_id, **kw):
        assert user.id not in rc._users_in_pending_batches()
        inner.append(_check(rc))
        return real_apply(item, result, batch_id, **kw)
    monkeypatch.setattr(rc, "_apply_item", a_check_runs_meanwhile)

    assert _collect_with(rc, monkeypatch, _summary(user))["collected"] == 1
    assert inner == [{"status": "locked", "submitted": 0}]
    assert len(world["submitted"]) == 1
    assert _shown_summary(user).endswith("NEW SUMMARY")


def test_an_item_taken_out_after_the_collector_loaded_the_job_is_not_saved(
        app, rc, world, monkeypatch):
    """A user data purge (#268) takes its user's item out of a pending
    job under the collector's lock. A collector run that loaded the job
    before that must save from the items as they are at its claim, or it
    saves a summary of the purged writing after the purge."""
    from sqlalchemy import update
    kept, purged = _user("kept"), _user("purged")
    assert _check(rc)["submitted"] == 2
    [job] = _job_for(purged)
    assert {i["user_id"] for i in job.items} == {kept.id, purged.id}

    def purge_strips_meanwhile(batch_ids, api_keys):
        # Another process: the session's loaded job is not updated.
        _db.session.execute(
            update(RecentContextBatchJob)
            .where(RecentContextBatchJob.id == job.id)
            .values(items=[i for i in job.items
                           if i["user_id"] != purged.id])
            .execution_options(synchronize_session=False))
        return {**_summary(kept), **_summary(purged)}, {}, {}
    monkeypatch.setattr(rc, "batch_check_and_collect", purge_strips_meanwhile)

    assert rc._collect_recent_context_batches()["collected"] == 1
    assert _shown_summary(kept).endswith("NEW SUMMARY")
    assert UserRecentContext.query.filter_by(user_id=purged.id).count() == 0
    assert APICostLog.query.filter_by(user_id=purged.id).count() == 0


@pytest.mark.parametrize("shared", [True, False])
def test_an_abandon_keeps_what_a_purge_did_after_the_job_was_loaded(
        app, rc, world, monkeypatch, shared):
    """The abandon of a job that never ended reads the job as it is under
    the lock, not as the collector loaded it before the provider call. A
    purge (#268) that took its user's item out of a shared job, or
    cancelled a job that held only theirs, during that call stays done."""
    from sqlalchemy import update
    purged = _user("purged")
    kept = _user("kept") if shared else None
    assert _check(rc)["submitted"] == (2 if shared else 1)
    [job] = _job_for(purged)
    job.submitted_at = datetime.utcnow() - timedelta(hours=25, minutes=1)
    _db.session.commit()
    job_id = job.id
    left = [i for i in job.items if i["user_id"] != purged.id]

    def purge_meanwhile(batch_ids, api_keys):
        # Another process: the session's loaded job is not updated.
        values = ({"items": left} if shared
                  else {"items": [], "status": "cancelled"})
        _db.session.execute(
            update(RecentContextBatchJob)
            .where(RecentContextBatchJob.id == job_id)
            .values(**values)
            .execution_options(synchronize_session=False))
        return {}, dict(batch_ids), {}
    monkeypatch.setattr(rc, "batch_check_and_collect", purge_meanwhile)

    result = rc._collect_recent_context_batches()
    job = _db.session.get(RecentContextBatchJob, job_id)
    assert all(i["user_id"] != purged.id for i in job.items)
    if shared:
        assert result == {"collected": 0, "abandoned": 1}
        assert job.status == "abandoned"
        assert [(i["user_id"], i["outcome"]) for i in job.items] == [
            (kept.id, "failed")]
    else:
        assert result == {"collected": 0, "abandoned": 0}
        assert job.status == "cancelled"
        assert job.items == []


def test_an_abandon_waits_while_the_lock_is_held(app, rc, world, monkeypatch):
    user = _user("abandon-locked")
    _check(rc)
    [job] = _job_for(user)
    job.submitted_at = datetime.utcnow() - timedelta(hours=25, minutes=1)
    _db.session.commit()
    with rc.recent_context_batch_lock():
        assert _collect_with(rc, monkeypatch, pending=True) == {
            "collected": 0, "abandoned": 0}
    assert _job_for(user)[0].status == "pending"
    assert _collect_with(rc, monkeypatch, pending=True) == {
        "collected": 0, "abandoned": 1}


def test_without_redis_the_check_and_collector_run_unlocked(
        app, rc, world, monkeypatch):
    class RedisDown:
        def lock(self, name, timeout=None):
            lock = MagicMock()
            lock.acquire.side_effect = ConnectionError(
                "Error 61 connecting to localhost:6379")
            return lock
    monkeypatch.setattr(rc, "_lock_redis", lambda: RedisDown())
    user = _user("no-redis")
    assert _check(rc) == {"status": "ok", "submitted": 1}
    assert _collect_with(rc, monkeypatch, _summary(user)) == {
        "collected": 1, "abandoned": 0}


# ── the direct path ──────────────────────────────────────────────────────

def test_the_direct_path_still_calls_the_model_at_full_price(
        app, rc, world, monkeypatch):
    """Nothing in the app waits on a recent context, so no caller uses the
    direct path; it stays a working synchronous call (one model call,
    full price) for a manual run."""
    calls = []

    def completion(model_id, messages, api_keys, **kw):
        calls.append((model_id, api_keys["anthropic"]))
        return {"content": "DIRECT SUMMARY", "input_tokens": 1000,
                "output_tokens": 100, "total_tokens": 1100}
    monkeypatch.setattr(rc.LLMProvider, "get_completion",
                        staticmethod(completion))
    user = _user("direct")

    rc._generate_recent_context_impl(user.id)

    assert calls == [(ANTHROPIC_MODEL, "fake-key")]
    assert world["submitted"] == []
    assert APICostLog.query.one().cost_microdollars == 7500
    assert UserRecentContext.query.one().get_content().endswith(
        "DIRECT SUMMARY")


def test_a_refusal_stop_is_reported_as_refused_not_cut_off(
        app, rc, world, monkeypatch):
    """#470: the stop report names the refusal as the cause."""
    from backend.utils import refusal_backoff
    stops = []
    monkeypatch.setattr(refusal_backoff, "report_stop",
                        lambda *a, **k: stops.append(k))
    user = _user("refusedtwice")
    _previous_summary(user)
    for _ in range(2):
        assert _check(rc)["submitted"] == 1
        _collect_with(rc, monkeypatch, _summary(
            user, "no", refused=True, output_tokens=5))
        APICostLog.query.update({"created_at": datetime.utcnow()
                                 - timedelta(hours=2)})
        _db.session.commit()
    assert stops and stops[-1]["cause"] == "refused by the model"


def test_a_policy_blocked_item_stops_the_user_for_good(
        app, rc, world, monkeypatch):
    """2026-11-04: an item the provider's content-policy filter blocked
    is final. Nothing saved or billed, the block is recorded and
    reported, and no later check sends it again: not after the 24 h an
    outage waits, not after a new profile version."""
    from backend.utils import refusal_backoff
    reports = []
    monkeypatch.setattr(refusal_backoff, "report_policy_block",
                        lambda *a: reports.append(a))
    user = _user("flagged")
    _previous_summary(user)
    assert _check(rc)["submitted"] == 1
    # The request names its user (the OpenAI safety identifier).
    [requests] = world["submitted"]
    assert [r["user_id"] for reqs in requests.values() for r in reqs] == [
        user.id]

    class Collected(dict):
        blocked = {f"recent_context_{user.id}": "bio_policy"}
    monkeypatch.setattr(rc, "batch_check_and_collect",
                        lambda batch_ids, api_keys: (Collected(), {}, {}))
    rc._collect_recent_context_batches()

    [job] = _job_for(user)
    assert job.items[0]["outcome"] == "blocked"
    assert job.items[0]["billed"] is False
    assert job.items[0]["policy_code"] == "bio_policy"
    assert _shown_summary(user) == "PREVIOUS CONTEXT"
    [row] = APICostLog.query.filter_by(user_id=user.id).all()
    assert row.request_ref == "policy_block:bio_policy"
    assert row.cost_microdollars == 0
    assert [r[:2] for r in reports] == [(user.id, "bio_policy")]

    _age_failures(timedelta(hours=25))
    assert _check(rc)["submitted"] == 0
    _new_profile(user)
    assert _check(rc)["submitted"] == 0
    assert len(world["submitted"]) == 1


# ── each account read again before its token count and its submission ──
# A pass builds every due account's request (its export, its token count)
# and submits them all at its end: minutes in a large pass. The account is
# read again before its token count, and every account again right before
# the submission: a request whose account's writing may no longer be read
# (a deletion requested since it read, the account deleted or on hold, AI
# usage None), whose account's model is now another provider's, or one of
# whose entries changed after it read them, is not submitted, and the
# account stays due for a later pass. Each change is written as another
# request would write it (Core statements, so the pass's loaded User
# objects still hold the values it began with).

def _content_deletion(user):
    now = datetime.utcnow()
    from backend.models import UserDataPurge
    _db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user.id, source="self", scope="hidden", status="scheduled",
        requested_at=now, first_requested_at=now,
        scheduled_for=now + timedelta(days=30), delete_account=False))


def _account_deletion(user):
    now = datetime.utcnow()
    from backend.models import UserDataPurge
    _db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user.id, source="self", scope="all", status="scheduled",
        requested_at=now, scheduled_for=now + timedelta(days=30),
        delete_account=True))
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(deleted_at=now))


def _ai_usage_none(user):
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(default_ai_usage="none"))


def _openai_model(user):
    _db.session.execute(User.__table__.update()
                        .where(User.__table__.c.id == user.id)
                        .values(preferred_model=OPENAI_MODEL))


_CHANGES = {"content deletion": _content_deletion,
            "account deletion": _account_deletion,
            "AI usage None": _ai_usage_none,
            "provider": _openai_model}


def _named_exports(world, monkeypatch, node_ids=None, after=None):
    """The export carries the account's name (and, from ``node_ids``, the
    rows it read); ``after``: {user id: action}, run once right after that
    account's export was read. Returns the token counts' texts."""
    import backend.routes.export_data as ed
    after = dict(after or {})

    def export(user, **kw):
        world["exports"].append(kw)
        budget = kw.get("max_tokens")
        out = {"content": f"writing of {user.username}"
               + ("" if budget is None else f" within {budget}"),
               "token_count": 12_000 if budget is None else budget,
               "latest_node_created_at": NEW_CUTOFF,
               "node_ids": set((node_ids or {}).get(user.id, ()))}
        action = after.pop(user.id, None)
        if action:
            action()
        return out
    monkeypatch.setattr(ed, "build_user_export_content", export)
    counted = []

    def count(msgs):
        counted.append(msgs[0]["content"][0]["text"])
        return 5_000
    world["count"] = count
    return counted


def _submitted_users(world):
    return [r["user_id"] for batch in world["submitted"]
            for reqs in batch.values() for r in reqs]


@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_a_change_after_an_account_was_built_drops_its_request(
        app, rc, world, monkeypatch, change):
    """The first account's request is built; its account changes while
    the second account's is built: the first is not submitted, the second
    is, and the first stays due (no job). After a change of provider the
    next check sends it on the provider the person chose."""
    first, second = _user("first"), _user("second")
    _named_exports(world, monkeypatch,
                   after={second.id: lambda: _CHANGES[change](first)})

    assert _check(rc)["submitted"] == 1
    assert _submitted_users(world) == [second.id]
    assert _job_for(first) == []

    if change == "provider":
        world["submitted"].clear()
        assert _check(rc)["submitted"] == 1
        [req] = world["submitted"][0]["openai"]
        assert (req["user_id"], req["model_id"]) == (first.id, OPENAI_MODEL)


@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_the_account_is_read_again_before_its_token_count(
        app, rc, world, monkeypatch, change):
    """The change lands while the account's own export is read: its
    writing is not counted at the provider and no request is built."""
    user = _user("changing")
    counted = _named_exports(world, monkeypatch,
                             after={user.id: lambda: _CHANGES[change](user)})

    assert _check(rc)["submitted"] == 0
    assert not any("writing of changing" in t for t in counted)
    assert world["submitted"] == [] or _submitted_users(world) == []


def _entry(user, text="an entry"):
    node = Node(user_id=user.id, human_owner_id=user.id, node_type="user",
                privacy_level="private", ai_usage="chat",
                created_at=datetime(2025, 5, 1), token_count=20_000)
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


@pytest.mark.parametrize("how", ["AI usage None", "deleted"])
def test_an_entry_changed_after_it_was_read_drops_the_request(
        app, rc, world, monkeypatch, how):
    """An entry the first account's request read is marked None (or
    deleted) while the second account's request is built: the first is
    not submitted."""
    first, second = _user("first"), _user("second")
    entry = _entry(first)

    def change():
        # The time is that of the change, however long the run takes to get
        # there.
        values = ({"ai_usage": "none"} if how == "AI usage None"
                  else {"deleted_at": datetime.utcnow() + timedelta(seconds=1)})
        _db.session.execute(Node.__table__.update()
                            .where(Node.__table__.c.id == entry.id)
                            .values(**values))
    _named_exports(world, monkeypatch, node_ids={first.id: [entry.id]},
                   after={second.id: change})

    assert _check(rc)["submitted"] == 1
    assert _submitted_users(world) == [second.id]


def test_an_ordinary_check_submits_the_same_requests_as_before(
        app, rc, world, monkeypatch):
    """No account changes: the same token counts and the same requests,
    in the same order, as with the accounts not read again (the check
    before). The same two accounts' writing in both runs."""
    import backend.tasks.profile_windows as pw

    def run(tag):
        a = _user(f"{tag}-a")
        b = _user(f"{tag}-b", preferred_model=OPENAI_MODEL)
        ids = {a.id: [_entry(a).id], b.id: [_entry(b).id]}
        world["submitted"].clear()
        counted = _named_exports(world, monkeypatch, node_ids=ids)
        assert _check(rc)["submitted"] == 2
        requests = [(p, dict(r, user_id=None,
                             custom_id=r["custom_id"].rsplit("_", 1)[0]))
                    for batch in world["submitted"]
                    for p, reqs in batch.items() for r in reqs]
        norm = (lambda s: s.replace(f"{tag}-", "X-"))
        return ([norm(t) for t in counted],
                [(p, norm(repr(sorted(r.items())))) for p, r in requests])

    now = run("now")
    for name in ("_account_refuses", "_still_sendable"):
        if hasattr(rc, name):
            monkeypatch.setattr(
                rc, name, (lambda *a, **k: None) if name == "_account_refuses"
                else (lambda built: built))
    monkeypatch.setattr(pw, "changed_windows",
                        lambda user_id, windows: [False] * len(windows))
    before = run("before")
    assert now[1] and now == before


# ── a batch Loore cancelled ──────────────────────────────────────────────

def test_an_item_of_a_batch_loore_cancelled_is_not_a_failure(
        app, rc, world, monkeypatch):
    """A batch Loore asked to cancel (its items carry the cancel mark,
    user_purge.cancel_job_once): an item that never ran is skipped, not
    failed, so it counts for no backoff, and the batch's end is not
    logged as an error."""
    from backend.utils import refusal_backoff
    from backend.utils.user_purge import CANCEL_MARK
    user = _user("cancelled")
    assert _check(rc)["submitted"] == 1
    [job] = _job_for(user)
    job.items = [dict(i, **{CANCEL_MARK: datetime.utcnow().isoformat()})
                 for i in job.items]
    _db.session.commit()
    asked = []

    def collect(batch_ids, api_keys, **kw):
        asked.append(kw)
        return {}, {}, {}
    monkeypatch.setattr(rc, "batch_check_and_collect", collect)
    rc._collect_recent_context_batches()

    [job] = _job_for(user)
    assert job.items[0]["outcome"] == "skipped"
    assert asked == [{"cancelled": {job.batch_id}}]
    assert refusal_backoff.recent_context_batch_failures_since(
        user.id, None) == ([], [])


@pytest.mark.parametrize("how", ["AI usage None", "deleted"])
def test_an_entry_changed_before_its_token_count_is_not_counted(
        app, rc, world, monkeypatch, how):
    """An entry the account's own export read is marked None (or deleted)
    right after that export was read: its writing is not counted at the
    provider (a count is a send) and no request is built; the account
    stays due."""
    user = _user("entrychange")
    entry = _entry(user, "SECRET ENTRY")

    def change():
        values = ({"ai_usage": "none"} if how == "AI usage None"
                  else {"deleted_at": datetime.utcnow()
                        + timedelta(seconds=1)})
        _db.session.execute(Node.__table__.update()
                            .where(Node.__table__.c.id == entry.id)
                            .values(**values))
    counted = _named_exports(world, monkeypatch,
                             node_ids={user.id: [entry.id]},
                             after={user.id: change})

    assert _check(rc)["submitted"] == 0
    assert not any("writing of entrychange" in t for t in counted)
    assert _job_for(user) == []
