"""The {ca_tweets} batch poll (2026-09-18), after a prod Read failed on
2026-09-17 when a deploy restarted the worker while a poll was inside the
prompt render.

While the reply's batch is submitted, a poll is one provider call made
before any context is built, and only the provider's verdict on the item
or the poll cap fails the node: any other error (the restart, KMS, the
network, the DB) re-queues the poll with the entry still submitted, so a
batch is never paid for twice. Runs the real task body through the
test_retrieval_loop harness with the provider's batch calls scripted.
"""
import json
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest  # noqa: F401

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _mk_user, real_providers,
)
from backend.tests.test_read_context import (
    _prompt_node, _stub_archive, _feed_json, CORPUS, REFS,
)
from backend.extensions import db as _db
from backend.models import Node, ExternalItem, FeedPick, APICostLog
from backend.utils import llm_batch
from backend.utils.llm_batch import BatchItemFailed, BatchItemCancelled
from backend.utils.cost import llm_cost_log_fields as _real_cost_fields
from backend.utils.error_privacy import REPLY_FAILED_TEXT

POLL = _llm_task_mod.CA_BATCH_POLL_SECONDS
MAX_POLLS = _llm_task_mod.CA_BATCH_MAX_POLLS


class _Task:
    """The bound Celery task: retry() records its arguments and raises
    what celery raises (Retry, or the cap when told to)."""
    def __init__(self, cap=False, retries=3):
        self.retries = []
        self.cap = cap
        self.request = SimpleNamespace(id=None, retries=retries)

    def update_state(self, *args, **kwargs):
        pass

    def retry(self, **kwargs):
        self.retries.append(kwargs)
        if self.cap:
            raise _llm_task_mod.MaxRetriesExceededError("Can't retry")
        raise _llm_task_mod.Retry("re-queued")


def _reload(node_id):
    _db.session.expire_all()
    return Node.query.get(node_id)


def _entry(node):
    return next(m for m in json.loads(node.tool_calls_meta)
                if m.get("name") == "_batch")


def _batch_resp():
    """What openai_batch_collect_one returns once the batch completed."""
    return {
        "content": _feed_json([
            {"n": 2, "qt": "Meets your question about pacing.",
             "relevance": 40, "recommend": True},
        ]),
        "total_tokens": 150, "input_tokens": 100, "output_tokens": 50,
        "cached_tokens": 0, "cache_write_subset_tokens": 0,
        "tool_calls": [], "truncated": False,
        "batch": True, "batch_id": "batch_1",
    }


def _read_thread(*, submitted=True, key_type="chat", entry_status="submitted"):
    """read prompt -> reply placeholder of the admin's batch experiment
    (/read/start marks it READ_BATCH_MARKER: only such a read goes through
    the Batch API, #435), with a live batch entry (submitted, or
    cancelling: a withdrawal whose outcome is pending) unless
    *submitted* is False (the first run, which submits)."""
    alice = _mk_user("alice", approved=True, plan="alpha", is_admin=True)
    llm_user = _mk_user("gpt-5", twitter_id="llm-gpt-5")
    read = _prompt_node(alice, "read")
    llm_node = Node(user_id=llm_user.id, human_owner_id=alice.id,
                    parent_id=read.id, node_type="llm", llm_model="gpt-5",
                    llm_task_status="processing" if submitted else "pending",
                    privacy_level="private", ai_usage="chat")
    llm_node.set_content("[LLM response generation pending...]")
    _db.session.add(llm_node)
    _db.session.flush()
    llm_node.tool_calls_meta = json.dumps([{"name": "_read_batch"}])
    if submitted:
        entry = {
            "name": "_batch", "batch_id": "batch_1",
            "custom_id": f"node-{llm_node.id}", "model": "gpt-5",
            "provider": "openai", "submitted_at": "2026-09-17T09:07:00",
            "status": entry_status,
        }
        if key_type:
            entry["key_type"] = key_type
        if entry_status == "cancelling":
            entry["cancel_requested_at"] = "2026-09-17T10:00:00"
            entry["cancel_reason"] = "spend_cap"
        llm_node.tool_calls_meta = json.dumps([{"name": "_read_batch"}, entry])
    _db.session.commit()
    return alice, read, llm_node


def _script(monkeypatch, tmp_path, collect, render=None, cancel=None):
    """Script the provider's batch calls and count the context builders.
    *collect* is called per poll and returns (status, resp) or raises;
    *render* replaces the archive render when given; *cancel* replaces
    the provider's cancel (recorded either way)."""
    _stub_archive(monkeypatch, tmp_path)
    # The harness stubs llm_providers, which makes this constant a mock.
    monkeypatch.setattr(_llm_task_mod, "DEFAULT_MAX_OUTPUT_TOKENS", 10000)
    calls = {"collect": [], "submit": [], "cancel": [], "chain": 0,
             "render": 0, "submit_user_ids": [], "delete_files": []}

    # The batch's files at OpenAI, deleted once its outcome is saved
    # (#667): recorded, never sent.
    def _delete_files(key, batch_id):
        calls["delete_files"].append(batch_id)
        return 0
    monkeypatch.setattr(llm_batch, "delete_openai_batch_files_by_id",
                        _delete_files)

    def _cancel(key, batch_id):
        calls["cancel"].append((key, batch_id))
        if cancel is not None:
            return cancel(key, batch_id)
        return "cancelling"
    monkeypatch.setattr(llm_batch, "openai_batch_cancel_one", _cancel)

    def _collect(key, batch_id, custom_id):
        calls["collect"].append((key, batch_id, custom_id))
        return collect()
    monkeypatch.setattr(llm_batch, "openai_batch_collect_one", _collect)

    def _submit(key, custom_id, api_model, messages, max_tokens,
                output_schema=None, user_id=None):
        calls["submit"].append(custom_id)
        calls["submit_user_ids"].append(user_id)
        return "batch_9"
    monkeypatch.setattr(llm_batch, "openai_batch_submit_one", _submit)

    real_chain = _llm_task_mod._load_node_chain

    def _chain(parent, *args, **kwargs):
        calls["chain"] += 1
        return real_chain(parent, *args, **kwargs)
    monkeypatch.setattr(_llm_task_mod, "_load_node_chain", _chain)

    from backend.utils import community_archive as ca

    def _render(*args, **kwargs):
        calls["render"] += 1
        if render is not None:
            return render()
        return CORPUS, {"tweets": 2}, dict(REFS)
    monkeypatch.setattr(ca, "render_recent_tweets", _render)
    return calls


def _run(task, alice, read, llm_node):
    return generate_llm_response(task, read.id, llm_node.id, "gpt-5",
                                 alice.id)


# ── polling ──────────────────────────────────────────────────────────────

def test_pending_poll_builds_no_context(app, monkeypatch, tmp_path):  # noqa: F811
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert calls["chain"] == 0
    assert calls["render"] == 0
    # The stored key type picks the key; the batch key override applies.
    assert calls["collect"] == [("sk-test", "batch_1", f"node-{llm_node.id}")]
    assert calls["submit"] == []
    assert calls["cancel"] == []
    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert node.llm_task_error is None
    entry = _entry(node)
    assert entry["status"] == "submitted"
    assert entry["last_polled_at"]
    assert "ended_at" not in entry


def test_entry_without_key_type_loads_the_chain_for_the_key(app, monkeypatch, tmp_path):  # noqa: F811
    """A batch submitted before the key type was stored: the chain is
    loaded to pick the key, the archive is still not rendered."""
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    alice, read, llm_node = _read_thread(key_type=None)

    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)

    assert calls["chain"] == 1
    assert calls["render"] == 0
    assert calls["collect"][0][0] == "sk-test"
    # Resolved once: the poll writes it back with the heartbeat.
    assert _entry(_reload(llm_node.id))["key_type"] == "chat"


def test_submit_records_the_key_type(app, monkeypatch, tmp_path):  # noqa: F811
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    alice, read, llm_node = _read_thread(submitted=False)
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert calls["submit"] == [f"node-{llm_node.id}"]
    # The request names the user it is for (OpenAI safety identifier).
    assert calls["submit_user_ids"] == [alice.id]
    assert calls["collect"] == []
    assert calls["render"] == 1
    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    entry = _entry(node)
    assert entry["status"] == "submitted"
    assert entry["batch_id"] == "batch_9"
    assert entry["provider"] == "openai"
    assert entry["key_type"] == "chat"
    assert entry["submitted_at"]

    # The first poll then needs neither the chain nor the archive.
    calls["chain"] = calls["render"] = 0
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    assert calls["collect"] == [("sk-test", "batch_9", f"node-{llm_node.id}")]
    assert calls["chain"] == 0
    assert calls["render"] == 0


# ── what fails the node, what does not ───────────────────────────────────

def test_poll_error_keeps_the_node_processing_and_polls_again(app, monkeypatch, tmp_path):  # noqa: F811
    def unreachable():
        raise ConnectionError("provider unreachable")
    calls = _script(monkeypatch, tmp_path, collect=unreachable)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert node.llm_task_error is None
    assert _entry(node)["status"] == "submitted"
    # Polled again: its files stay (#667).
    assert calls["delete_files"] == []


def test_provider_verdict_fails_the_node(app, monkeypatch, tmp_path):  # noqa: F811
    def expired():
        raise BatchItemFailed("OpenAI batch batch_1 expired")
    calls = _script(monkeypatch, tmp_path, collect=expired)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(BatchItemFailed):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == REPLY_FAILED_TEXT
    # The verdict is saved: the batch's files go (#667).
    assert calls["delete_files"] == ["batch_1"]


def test_policy_block_fails_the_node_is_reported_and_not_resubmitted(
        app, monkeypatch, tmp_path):  # noqa: F811
    """2026-11-04: the provider's content-policy filter blocked the item.
    The node fails like any verdict, nothing submits the turn again, and
    the block is reported with tags only."""
    from backend.utils import refusal_backoff
    from backend.utils.llm_batch import BatchItemPolicyBlocked
    reports = []
    monkeypatch.setattr(refusal_backoff, "report_policy_block",
                        lambda *a: reports.append(a))

    def blocked():
        raise BatchItemPolicyBlocked(
            "The provider's content-policy filter blocked batch item "
            "node-1 (bio_policy)", code="bio_policy")
    calls = _script(monkeypatch, tmp_path, collect=blocked)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(BatchItemPolicyBlocked):
        _run(task, alice, read, llm_node)

    assert task.retries == [] and calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    # The owner reads the plain failure text, never the exception's (#582);
    # the block's code goes to the report.
    assert node.llm_task_error == REPLY_FAILED_TEXT
    assert [(r[0], r[1]) for r in reports] == [(alice.id, "bio_policy")]


def test_poll_cap_fails_the_node(app, monkeypatch, tmp_path):  # noqa: F811
    """The batch still running when retry() reports the cap."""
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    alice, read, llm_node = _read_thread()

    with pytest.raises(_llm_task_mod.MaxRetriesExceededError):
        _run(_Task(cap=True), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == _llm_task_mod.CA_BATCH_GAVE_UP_TEXT
    # The batch may still be running: its files stay (#667).
    assert calls["delete_files"] == []


def test_poll_error_at_the_cap_fails_the_node_with_the_last_error(app, monkeypatch, tmp_path):  # noqa: F811
    def unreachable():
        raise ConnectionError("provider unreachable")
    _script(monkeypatch, tmp_path, collect=unreachable)
    alice, read, llm_node = _read_thread()

    with pytest.raises(_llm_task_mod.MaxRetriesExceededError):
        _run(_Task(cap=True), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert "provider unreachable" not in node.llm_task_error
    assert node.llm_task_error == _llm_task_mod.CA_BATCH_GAVE_UP_TEXT


def _openai_status_error(status, code):
    import httpx
    import openai
    body = {"error": {"message": "refused", "type": "invalid_request_error",
                      "param": None, "code": code}}
    return openai.OpenAI(api_key="k")._make_status_error(
        f"Error code: {status} - {body}", body=body,
        response=httpx.Response(status, request=httpx.Request(
            "POST", "https://api.openai.com/v1/batches")))


@pytest.fixture
def reported(monkeypatch, real_providers):  # noqa: F811
    """Account failures reported to the admin (#369), recorded instead of
    emailed."""
    import backend.utils.provider_alerts as alerts
    seen = []
    monkeypatch.setattr(alerts, "report_account_failure",
                        lambda err, exc: seen.append((err, exc)))
    return seen


def test_submit_refused_for_an_account_reason_fails_the_node(
        app, monkeypatch, tmp_path, real_providers, reported):  # noqa: F811
    """A spend limit (or the key, billing) refuses the batch submit like a
    live call: the node fails with the user's message, nothing polls, and
    the admin is alerted (#369)."""
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    raw = _openai_status_error(429, "project_spend_limit_exceeded")

    def refused(*args, **kwargs):
        raise raw
    monkeypatch.setattr(llm_batch, "openai_batch_submit_one", refused)
    alice, read, llm_node = _read_thread(submitted=False)
    task = _Task()

    with pytest.raises(real_providers.ProviderAccountError):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["collect"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == \
        real_providers.ProviderAccountError.USER_MESSAGE
    (err, exc), = reported
    assert (err.provider, err.kind, exc) == ("OpenAI", "spend_limit", raw)


def test_poll_refused_for_an_account_reason_polls_again(
        app, monkeypatch, tmp_path, real_providers, reported):  # noqa: F811
    """A poll refused for an account reason (a revoked key) is reported,
    and the batch — already submitted and billed — is polled again: the
    next poll after the fix collects it. At the cap the node fails with
    the user's message, not the raw error."""
    def revoked():
        raise _openai_status_error(401, "invalid_api_key")
    _script(monkeypatch, tmp_path, collect=revoked)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert [(e.provider, e.kind) for e, _ in reported] == [("OpenAI", "auth")]

    with pytest.raises(_llm_task_mod.MaxRetriesExceededError) as capped:
        _run(_Task(cap=True), alice, read, llm_node)
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == \
        real_providers.ProviderAccountError.USER_MESSAGE
    # The task's failure is raised from the account failure (its
    # __cause__, not only __context__), so Sentry groups it with that
    # cause (#406 review, minor 1).
    assert isinstance(capped.value.__cause__,
                      real_providers.ProviderAccountError)
    assert capped.value.__cause__.kind == "auth"


def test_error_without_a_batch_still_fails_the_node(app, monkeypatch, tmp_path):  # noqa: F811
    """No batch submitted yet: an error is a failure, as before."""
    def gone():
        raise RuntimeError("snapshot directory missing")
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None), render=gone)
    alice, read, llm_node = _read_thread(submitted=False)
    task = _Task()

    with pytest.raises(RuntimeError):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == REPLY_FAILED_TEXT


def test_truncated_reply_fails_at_the_first_collect(app, monkeypatch, tmp_path):  # noqa: F811
    """A reply cut off at max_tokens is a verdict on the stored result:
    no re-collect can change it, so the node fails at once instead of
    re-rendering the archive every poll until the cap."""
    from backend.utils.ca_feed import FeedReplyError
    cut = _batch_resp()
    cut["content"] = cut["content"][:20]
    cut["truncated"] = True
    calls = _script(monkeypatch, tmp_path, collect=lambda: ("completed", cut))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(FeedReplyError):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["render"] == 1
    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == REPLY_FAILED_TEXT


def test_unparseable_reply_fails_at_the_first_collect(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.utils.ca_feed import FeedReplyError
    bad = _batch_resp()
    bad["content"] = "not the promised object"
    calls = _script(monkeypatch, tmp_path, collect=lambda: ("completed", bad))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(FeedReplyError):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["render"] == 1
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == REPLY_FAILED_TEXT


def test_refused_reply_fails_at_the_first_collect_naming_the_model(app, monkeypatch, tmp_path):  # noqa: F811
    """#454: a refusal is not JSON, but the admin should read that the
    model refused, not "not JSON". Terminal like a parse failure: the
    stored result cannot change and no other provider is tried."""
    from backend.utils.ca_feed import FeedReplyError
    refused = _batch_resp()
    refused["content"] = "I can't help with that."
    refused["refused"] = True
    calls = _script(monkeypatch, tmp_path, collect=lambda: ("completed", refused))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(FeedReplyError):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert "gpt-5" in node.llm_task_error
    assert "Choose another model" in node.llm_task_error
    assert "try again" not in node.llm_task_error


# ── the collecting run ───────────────────────────────────────────────────

def test_interrupted_collect_polls_again_and_never_resubmits(app, monkeypatch, tmp_path):  # noqa: F811
    """The 2026-09-17 failure: the provider reports the batch ended, the
    render dies (the deploy's SIGTERM surfaced as a DuckDB exception).
    The entry stays submitted, the next poll fetches the same result
    and finishes the reply; no second batch is ever submitted."""
    renders = iter([RuntimeError("Query interrupted"), None])

    def render():
        exc = next(renders)
        if exc is not None:
            raise exc
        return CORPUS, {"tweets": 2}, dict(REFS)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()),
                    render=render)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    assert calls["render"] == 1
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert node.llm_task_error is None
    entry = _entry(node)
    assert entry["status"] == "submitted"
    assert entry["ended_at"]
    assert calls["submit"] == []

    result = _run(_Task(), alice, read, llm_node)

    assert result["status"] == "completed"
    assert calls["submit"] == []
    assert len(calls["collect"]) == 2
    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    entry = _entry(node)
    assert entry["status"] == "ended"
    assert entry["collected_at"]
    item = ExternalItem.query.filter_by(
        user_id=alice.id, source="read_pick", external_id="222").one()
    assert node.get_content() == (
        "One thing today.\n\n"
        "Meets your question about pacing.\n\n"
        f"{{quote_ext:{item.id}}}")
    assert FeedPick.query.filter_by(node_id=node.id).count() == 1
    assert item.surfaced_count == 1


def test_collect_that_dies_inside_the_finalize_counts_once(app, monkeypatch, tmp_path):  # noqa: F811
    """A finalize that fails past its first commit (here the cost log)
    is run again by the next poll: one cost row, one surfacing bump,
    one set of picks."""
    calls_to_cost = []

    def cost_once(*args, **kwargs):
        calls_to_cost.append(args)
        if len(calls_to_cost) == 1:
            raise RuntimeError("KMS unavailable")
        return _real_cost_fields(*args, **kwargs)
    monkeypatch.setattr(_llm_task_mod, "llm_cost_log_fields", cost_once)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()))
    alice, read, llm_node = _read_thread()

    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert _entry(node)["status"] == "submitted"
    assert APICostLog.query.count() == 0
    item = ExternalItem.query.filter_by(
        user_id=alice.id, source="read_pick", external_id="222").one()
    assert item.surfaced_count == 0

    _run(_Task(), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    assert _entry(node)["status"] == "ended"
    assert calls["submit"] == []
    assert APICostLog.query.count() == 1
    assert FeedPick.query.filter_by(node_id=node.id).count() == 1
    item = ExternalItem.query.filter_by(
        user_id=alice.id, source="read_pick", external_id="222").one()
    assert item.surfaced_count == 1


def test_soft_limit_while_deleting_the_files_leaves_the_reply_saved(app, monkeypatch, tmp_path):  # noqa: F811
    """#667 review: the delete lets the task's soft time limit through,
    and it runs after the error handler, so the saved reply stays
    completed."""
    from backend.utils.soft_limit import SoftTimeLimitExceeded
    _script(monkeypatch, tmp_path, collect=lambda: ("completed", _batch_resp()))

    def _soft_limit(key, batch_id):
        raise SoftTimeLimitExceeded()
    monkeypatch.setattr(llm_batch, "delete_openai_batch_files_by_id",
                        _soft_limit)
    alice, read, llm_node = _read_thread()

    with pytest.raises(SoftTimeLimitExceeded):
        _run(_Task(), alice, read, llm_node)

    assert _reload(llm_node.id).llm_task_status == "completed"


def test_capped_user_still_collects_an_ended_batch(app, monkeypatch, tmp_path):  # noqa: F811
    """The batch ended before a poll saw the cap: the provider processed
    and billed it, so the reply is collected and its cost row written.
    A new read for the capped user is refused."""
    monkeypatch.setattr("backend.utils.spend.user_is_capped",
                        lambda user_id: True)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()))
    alice, read, llm_node = _read_thread()

    _run(_Task(), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    assert APICostLog.query.count() == 1
    # The reply is saved: the batch's files go (#667).
    assert calls["delete_files"] == ["batch_1"]

    # A first run for the capped user does not submit.
    llm_user = Node.query.get(llm_node.id).user_id
    new = Node(user_id=llm_user, human_owner_id=alice.id, parent_id=read.id,
               node_type="llm", llm_model="gpt-5", llm_task_status="pending",
               privacy_level="private", ai_usage="chat")
    new.set_content("[LLM response generation pending...]")
    _db.session.add(new)
    _db.session.commit()
    _run(_Task(), alice, read, new)
    assert _reload(new.id).llm_task_status == "failed"
    assert calls["submit"] == []


def test_read_under_its_own_agentic_prompt_keeps_the_batch_record(app, monkeypatch, tmp_path):  # noqa: F811
    """{ca_tweets} inside a Text-mode prompt: the reply carries tool meta
    (_mode), and the batch entry must survive that write and close."""
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()))
    alice = _mk_user("alice", approved=True, plan="alpha", is_admin=True)
    llm_user = _mk_user("gpt-5", twitter_id="llm-gpt-5")
    prompt = _prompt_node(alice, "textmode",
                          body="You are the text-mode persona.\n\n"
                               "{ca_tweets?days=1}")
    llm_node = Node(user_id=llm_user.id, human_owner_id=alice.id,
                    parent_id=prompt.id, node_type="llm", llm_model="gpt-5",
                    llm_task_status="processing", privacy_level="private",
                    ai_usage="chat")
    llm_node.set_content("[LLM response generation pending...]")
    _db.session.add(llm_node)
    _db.session.flush()
    llm_node.tool_calls_meta = json.dumps([{
        "name": "_batch", "batch_id": "batch_1",
        "custom_id": f"node-{llm_node.id}", "model": "gpt-5",
        "provider": "openai", "key_type": "chat",
        "submitted_at": "2026-09-17T09:07:00", "status": "submitted"}])
    _db.session.commit()

    generate_llm_response(_Task(), prompt.id, llm_node.id, "gpt-5",
                          alice.id, source_mode="textmode")

    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    names = [m["name"] for m in json.loads(node.tool_calls_meta)]
    assert "_mode" in names
    assert names.count("_batch") == 1
    entry = _entry(node)
    assert entry["status"] == "ended"
    assert entry["collected_at"]


# ── the backstop's lookup ────────────────────────────────────────────────

def test_find_stuck_feed_batches_wants_a_stale_submitted_entry(app):  # noqa: F811
    alice = _mk_user("alice", approved=True, plan="alpha", is_admin=True)
    now = datetime(2026, 9, 18, 12, 0, 0)
    stale = (now - timedelta(seconds=_llm_task_mod.CA_BATCH_STALE_SECONDS + 5)
             ).isoformat(timespec="seconds")
    fresh = (now - timedelta(seconds=30)).isoformat(timespec="seconds")

    def node(status, entries):
        n = Node(user_id=alice.id, human_owner_id=alice.id, node_type="llm",
                 llm_model="gpt-5", llm_task_status=status,
                 privacy_level="private", ai_usage="chat",
                 tool_calls_meta=json.dumps(entries))
        n.set_content("x")
        _db.session.add(n)
        _db.session.flush()
        return n

    def batch(status, polled):
        return {"name": "_batch", "batch_id": f"b-{status}-{polled}",
                "status": status, "submitted_at": stale,
                "last_polled_at": polled}
    orphan = node("processing", [batch("submitted", stale)])
    withdrawing = node("processing", [batch("cancelling", stale)])
    node("processing", [batch("submitted", fresh)])
    node("completed", [batch("ended", stale)])
    node("failed", [batch("submitted", stale)])
    node("processing", [batch("cancelled", stale)])
    resumed = node("processing", [batch("cancelled", stale),
                                  batch("submitted", stale)])
    _db.session.commit()

    found = _llm_task_mod.find_stuck_feed_batches(now=now)

    assert sorted(n.id for n, _ in found) == sorted(
        [orphan.id, withdrawing.id, resumed.id])
    assert {e["status"] for _, e in found} == {"submitted", "cancelling"}


# ── withdrawal: the spend cap reached while the batch is queued ──────────
# A batch request is billed when the provider processes it, not when it
# is submitted. A user who hits the cap while theirs is queued gets it
# withdrawn, and the provider's answer decides: ran anyway (billed, so
# collected and logged) or never ran (not billed, node cancelled).

def _capped(monkeypatch, value=True):
    monkeypatch.setattr("backend.utils.spend.user_is_capped",
                        lambda user_id: value)


def test_capped_user_pending_batch_is_withdrawn_at_the_provider(app, monkeypatch, tmp_path):  # noqa: F811
    _capped(monkeypatch)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("in_progress", None))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert calls["cancel"] == [("sk-test", "batch_1")]
    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    entry = _entry(node)
    assert entry["status"] == "cancelling"
    assert entry["cancel_requested_at"]
    assert entry["cancel_reason"] == "spend_cap"
    assert "cancel_error" not in entry

    # Asked once: while the provider is still cancelling, later polls
    # wait for the outcome and build nothing.
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    assert len(calls["cancel"]) == 1
    assert calls["chain"] == 0
    assert calls["render"] == 0
    assert _entry(_reload(llm_node.id))["status"] == "cancelling"


def test_withdrawn_batch_that_never_ran_is_cancelled_unbilled(app, monkeypatch, tmp_path):  # noqa: F811
    _capped(monkeypatch)

    def never_ran():
        raise BatchItemCancelled(
            "OpenAI batch batch_1 cancelled before item node-1 ran")
    calls = _script(monkeypatch, tmp_path, collect=never_ran)
    alice, read, llm_node = _read_thread(entry_status="cancelling")
    task = _Task()

    result = _run(task, alice, read, llm_node)

    assert result["status"] == "cancelled"
    assert result["reason"] == "spend_cap"
    assert task.retries == []
    assert calls["submit"] == []
    assert calls["chain"] == 0
    assert calls["render"] == 0
    node = _reload(llm_node.id)
    assert node.llm_task_status == "cancelled"
    assert node.llm_task_progress == 100
    # The text says only that the read was cancelled, for anyone who can
    # see it; why (the owner's spend cap) is the error, the owner's alone.
    assert node.get_content() == "This read was cancelled."
    assert "spend cap" in node.llm_task_error
    assert "nothing was billed" in node.llm_task_error
    entry = _entry(node)
    assert entry["status"] == "cancelled"
    assert entry["cancel_outcome"] == "not_processed"
    assert entry["cancelled_at"]
    assert APICostLog.query.count() == 0
    assert FeedPick.query.count() == 0
    assert ExternalItem.query.count() == 0
    # The withdrawal is saved: the batch's files go (#667).
    assert calls["delete_files"] == ["batch_1"]


def test_withdrawn_batch_that_ran_anyway_is_collected_and_billed(app, monkeypatch, tmp_path):  # noqa: F811
    _capped(monkeypatch)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("cancelled", _batch_resp()))
    alice, read, llm_node = _read_thread(entry_status="cancelling")

    result = _run(_Task(), alice, read, llm_node)

    assert result["status"] == "completed"
    assert calls["submit"] == []
    assert calls["cancel"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    assert APICostLog.query.count() == 1
    item = ExternalItem.query.filter_by(
        user_id=alice.id, source="read_pick", external_id="222").one()
    assert node.get_content().endswith(f"{{quote_ext:{item.id}}}")
    entry = _entry(node)
    assert entry["status"] == "ended"
    assert entry["cancel_outcome"] == "processed"
    assert entry["cancel_requested_at"]
    assert entry["collected_at"]


def test_cancel_refusal_is_recorded_and_the_outcome_still_read(app, monkeypatch, tmp_path):  # noqa: F811
    """The provider refuses the cancel (say the batch had just ended):
    recorded on the entry, and the next poll collects and bills as
    usual."""
    _capped(monkeypatch)
    polls = iter([("in_progress", None), ("completed", _batch_resp())])

    def refuse(key, batch_id):
        raise RuntimeError("batch already ended")
    calls = _script(monkeypatch, tmp_path, collect=lambda: next(polls),
                    cancel=refuse)
    alice, read, llm_node = _read_thread()

    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)

    entry = _entry(_reload(llm_node.id))
    assert entry["status"] == "cancelling"
    # The type is recorded, not the provider's text (2026-10-20)
    assert entry["cancel_error"] == "RuntimeError"
    assert calls["cancel"] == [("sk-test", "batch_1")]

    _run(_Task(), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    assert APICostLog.query.count() == 1
    assert _entry(node)["status"] == "ended"


def test_cancel_nobody_asked_for_fails_the_node(app, monkeypatch, tmp_path):  # noqa: F811
    """A batch cancelled from outside (the provider console) while the
    entry is still submitted: the provider's verdict, the node fails."""
    def gone():
        raise BatchItemCancelled(
            "OpenAI batch batch_1 cancelled before item node-1 ran")
    calls = _script(monkeypatch, tmp_path, collect=gone)
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(BatchItemCancelled):
        _run(task, alice, read, llm_node)

    assert task.retries == []
    assert calls["cancel"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == REPLY_FAILED_TEXT
    assert _entry(node)["status"] == "submitted"


# ── the pinned render (2026-09-19) ───────────────────────────────────────

def _fetch_by_id(monkeypatch):
    """fetch_tweets_by_id stub: the two-tweet corpus, by id; records calls."""
    from backend.utils import community_archive as ca
    fetched = []

    def _fetch(snapshot_dir, ids):
        ids = sorted(set(str(i) for i in ids))
        fetched.append(ids)
        return {r["tweet_id"]: dict(r) for r in REFS.values()
                if r["tweet_id"] in ids}
    monkeypatch.setattr(ca, "fetch_tweets_by_id", _fetch)
    return fetched


def test_submit_pins_the_render_and_collect_resolves_against_it(app, monkeypatch, tmp_path):  # noqa: F811
    """The collect of a pinned batch renders nothing: the cited numbers
    map to the tweet ids the model saw, and only those are fetched."""
    from backend.models import FeedRender
    state = {"resp": None}
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: (("completed", state["resp"]) if state["resp"]
                                     else ("in_progress", None)))
    fetched = _fetch_by_id(monkeypatch)
    alice, read, llm_node = _read_thread(submitted=False)

    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    assert calls["render"] == 1
    row = FeedRender.query.filter_by(node_id=llm_node.id).one()
    assert row.tweet_ids == "111,222"
    assert fetched == []

    calls["render"] = 0
    state["resp"] = dict(_batch_resp(), batch_id="batch_9")
    result = _run(_Task(), alice, read, llm_node)
    assert result["status"] == "completed"
    assert calls["render"] == 0
    assert fetched == [["222"]]
    node = _reload(llm_node.id)
    picks = FeedPick.query.filter_by(node_id=node.id).all()
    assert [(p.rank, p.item.external_id, p.get_why()) for p in picks] == [
        (1, "222", "Meets your question about pacing.")]
    assert "{quote_ext:%d}" % picks[0].external_item_id in node.get_content()
    assert _entry(node)["status"] == "ended"


def test_pinned_pick_whose_tweet_left_the_snapshot_is_dropped(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.utils import community_archive as ca
    state = {"resp": None}
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: (("completed", state["resp"]) if state["resp"]
                                     else ("in_progress", None)))
    monkeypatch.setattr(ca, "fetch_tweets_by_id", lambda d, ids: {})
    alice, read, llm_node = _read_thread(submitted=False)
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    state["resp"] = dict(_batch_resp(), batch_id="batch_9")
    result = _run(_Task(), alice, read, llm_node)
    assert result["status"] == "completed"
    assert calls["render"] == 1
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 0
    assert _entry(_reload(llm_node.id))["status"] == "ended"
    assert _reload(llm_node.id).get_content() == "One thing today."


def test_batch_from_before_pinning_re_renders_on_collect(app, monkeypatch, tmp_path):  # noqa: F811
    """No FeedRender row (submitted by the code before 2026-09-19): the
    day is rendered again as it was then, with no seen filter, so the
    numbers still match."""
    from backend.models import FeedRender
    from backend.utils import community_archive as ca
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()))
    monkeypatch.setattr(ca, "fetch_tweets_by_id",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no fetch")))
    real_render = ca.render_recent_tweets
    seen_kwargs = []

    def _render(*a, **k):
        seen_kwargs.append(k)
        return real_render(*a, **k)
    monkeypatch.setattr(ca, "render_recent_tweets", _render)
    alice, read, llm_node = _read_thread(submitted=True)
    # The reader has since marked a tweet read: it must not shift the
    # numbering of a render that was already sent.
    item = ExternalItem(user_id=alice.id, source="community_archive",
                        external_id="111", read_at=datetime(2026, 9, 19, 8, 0))
    item.set_content("first tweet")
    _db.session.add(item)
    _db.session.commit()

    result = _run(_Task(), alice, read, llm_node)
    assert result["status"] == "completed"
    assert calls["render"] == 1
    assert list(seen_kwargs[0].get("exclude_tweet_ids") or ()) == []
    assert FeedRender.query.filter_by(node_id=llm_node.id).first() is None
    assert [p.item.external_id
            for p in FeedPick.query.filter_by(node_id=llm_node.id)] == ["222"]


def test_empty_render_still_asks_for_the_feed_shape(app, monkeypatch, tmp_path):  # noqa: F811
    """Every tweet of the day already seen: the batch still carries the
    schema and the collect still parses it (a verdict, no picks) instead
    of storing an unstructured reply."""
    from backend.models import FeedRender
    from backend.utils import community_archive as ca
    state = {"resp": None}
    _script(monkeypatch, tmp_path,
            collect=lambda: (("completed", state["resp"]) if state["resp"]
                             else ("in_progress", None)),
            render=lambda: ("# Community Archive: 0 tweets\n",
                            {"tweets": 0, "excluded": 2}, {}))
    schemas = []

    def _submit(key, custom_id, api_model, messages, max_tokens,
                output_schema=None, user_id=None):
        schemas.append(output_schema)
        return "batch_9"
    monkeypatch.setattr(llm_batch, "openai_batch_submit_one", _submit)
    monkeypatch.setattr(ca, "fetch_tweets_by_id",
                        lambda *a: (_ for _ in ()).throw(AssertionError("no fetch")))
    alice, read, llm_node = _read_thread(submitted=False)
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    assert schemas[0]["required"] == ["verdict", "picks"]
    row = FeedRender.query.filter_by(node_id=llm_node.id).one()
    assert (row.tweet_ids, row.tweet_count, row.excluded_count) == ("", 0, 2)

    state["resp"] = dict(_batch_resp(), batch_id="batch_9", content=json.dumps(
        {"verdict": "Nothing new today.", "picks": []}))
    result = _run(_Task(), alice, read, llm_node)
    assert result["status"] == "completed"
    node = _reload(llm_node.id)
    assert node.get_content() == "Nothing new today."
    assert FeedPick.query.filter_by(node_id=node.id).count() == 0


def test_pinned_collect_links_no_number_in_the_verdict(app, monkeypatch, tmp_path):  # noqa: F811
    """A "#N" in the verdict is the model's own words, stored as written:
    the number belongs to this read's list, and a link made from it once
    showed the user an unrelated tweet (2026-10-13). Only the picks are
    fetched; they are the tweets the reply shows."""
    state = {"resp": None}
    _script(monkeypatch, tmp_path,
            collect=lambda: (("completed", state["resp"]) if state["resp"]
                             else ("in_progress", None)))
    fetched = _fetch_by_id(monkeypatch)
    alice, read, llm_node = _read_thread(submitted=False)
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    state["resp"] = dict(_batch_resp(), batch_id="batch_9", content=json.dumps({
        "verdict": "Only #1 is worth a look; #2 is the pick.",
        "picks": [{"n": 2, "qt": "Q", "relevance": 40, "recommend": True}]}))
    result = _run(_Task(), alice, read, llm_node)
    assert result["status"] == "completed"
    assert fetched == [["222"]]
    content = _reload(llm_node.id).get_content()
    assert content.startswith("Only #1 is worth a look; #2 is the pick.")
    assert "x.com" not in content
    assert len(re.findall(r"\{quote_ext:\d+\}", content)) == 1


# ── what the Read records for the reports (2026-10-02) ───────────────────
# FeedRender.dropped_picks tells "every pick was dropped" from "the model
# picked nothing"; a reply the collect cannot use still has its cost row.

def _pinned_collect(monkeypatch, tmp_path, content, fetch=None):
    """Submit a pinned read (render 111, 222) and script the collect of a
    batch result carrying *content*; *fetch* replaces
    fetch_tweets_by_id. The next _run collects."""
    from backend.utils import community_archive as ca
    state = {"resp": None}
    _script(monkeypatch, tmp_path,
            collect=lambda: (("completed", state["resp"]) if state["resp"]
                             else ("in_progress", None)))
    if fetch is not None:
        monkeypatch.setattr(ca, "fetch_tweets_by_id", fetch)
    alice, read, llm_node = _read_thread(submitted=False)
    with pytest.raises(_llm_task_mod.Retry):
        _run(_Task(), alice, read, llm_node)
    state["resp"] = dict(_batch_resp(), batch_id="batch_9", content=content)
    return alice, read, llm_node


def test_pick_dropped_from_the_snapshot_is_counted_on_the_render(app, monkeypatch, tmp_path):  # noqa: F811
    """Every pick dropped: no FeedPick row, but the render says the
    model did pick (dropped_picks), which "picked nothing" would not."""
    from backend.models import FeedRender
    alice, read, llm_node = _pinned_collect(
        monkeypatch, tmp_path, _batch_resp()["content"],
        fetch=lambda d, ids: {})
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 0
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 1


def test_dropped_picks_counts_each_pick_loore_could_not_show_once(app, monkeypatch, tmp_path):  # noqa: F811
    """A pick whose tweet the snapshot lost (#2, repeated: once) and a
    pick citing a number outside the render (#9) both count; the shown
    pick (#1) does not."""
    from backend.models import FeedRender

    def only_111(snapshot_dir, ids):
        return {r["tweet_id"]: dict(r) for r in REFS.values()
                if r["tweet_id"] == "111" and r["tweet_id"] in set(ids)}
    content = json.dumps({
        "verdict": "#1 is the one; #2 was close.",
        "picks": [
            {"n": 2, "qt": "A", "relevance": 30, "recommend": False},
            {"n": 2, "qt": "A again", "relevance": 30, "recommend": False},
            {"n": 1, "qt": "B", "relevance": 60, "recommend": True},
            {"n": 9, "qt": "C", "relevance": 10, "recommend": False},
        ]})
    alice, read, llm_node = _pinned_collect(
        monkeypatch, tmp_path, content, fetch=only_111)
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert [p.item.external_id for p in
            FeedPick.query.filter_by(node_id=llm_node.id)] == ["111"]
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 2


def _report_script():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "scripts", "recommendation_report.py")
    spec = importlib.util.spec_from_file_location("_rec_report_poll", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


def test_empty_read_of_out_of_render_picks_reports_as_dropped(app, monkeypatch, tmp_path):  # noqa: F811
    """The model picked, but only numbers no tweet was behind (#7, #9;
    #1 is cited in the verdict only): no pick is shown, and the report
    counts the Read as "dropped", not as "the model picked nothing"."""
    from backend.models import FeedRender
    _fetch_by_id(monkeypatch)
    alice, read, llm_node = _pinned_collect(
        monkeypatch, tmp_path, json.dumps({
            "verdict": "Only #1 came close.",
            "picks": [
                {"n": 7, "qt": "A", "relevance": 30, "recommend": True},
                {"n": 9, "qt": "B", "relevance": 20, "recommend": False},
            ]}))
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 0
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 2

    row = _report_script().read_report()[("gpt-5", "uncond", "first")]
    assert (row["reads"], row["empty"], row["dropped"], row["nothing"]) == (
        1, 1, 1, 0)


def test_verdict_citation_missing_from_the_snapshot_is_no_dropped_pick(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.models import FeedRender

    def only_222(snapshot_dir, ids):
        return {r["tweet_id"]: dict(r) for r in REFS.values()
                if r["tweet_id"] == "222" and r["tweet_id"] in set(ids)}
    alice, read, llm_node = _pinned_collect(
        monkeypatch, tmp_path, json.dumps({
            "verdict": "#1 is noise; #2 is the pick.",
            "picks": [{"n": 2, "qt": "Q", "relevance": 40,
                       "recommend": True}]}),
        fetch=only_222)
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 1
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 0


def test_model_that_picked_nothing_drops_nothing(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.models import FeedRender
    alice, read, llm_node = _pinned_collect(
        monkeypatch, tmp_path,
        json.dumps({"verdict": "Nothing today.", "picks": []}))
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 0
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 0


def test_rerun_render_resets_the_dropped_count(app, monkeypatch, tmp_path):  # noqa: F811
    from backend.models import FeedRender
    from backend.utils.ca_feed import record_feed_render
    _, _, llm_node = _read_thread(submitted=False)
    _db.session.add(FeedRender(node_id=llm_node.id, dropped_picks=3))
    _db.session.commit()
    record_feed_render(llm_node, {"tweets": 2}, dict(REFS))
    _db.session.commit()
    assert FeedRender.query.filter_by(
        node_id=llm_node.id).one().dropped_picks == 0


def _live_read(monkeypatch, tmp_path, content):
    """The admin's live rerun (ca_live): one provider call answering
    *content* against the stubbed two-tweet render (#1, #2). Returns the
    task result and the reply node."""
    from backend.tests.test_read_context import _CapturingProvider
    from backend.tests.test_retrieval_loop import _FakeSelf, _resp
    _stub_archive(monkeypatch, tmp_path)
    _CapturingProvider.kwargs = []
    _CapturingProvider.reset([_resp(content)])
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    alice, read, llm_node = _read_thread(submitted=False)
    result = generate_llm_response(
        _FakeSelf(), read.id, llm_node.id, "gpt-5", alice.id,
        source_mode=None, ca_live=True)
    return result, llm_node


def _dropped(llm_node):
    from backend.models import FeedRender
    _db.session.expire_all()
    return FeedRender.query.filter_by(node_id=llm_node.id).one().dropped_picks


def test_live_rerun_counts_picks_outside_the_render(app, monkeypatch, tmp_path):  # noqa: F811
    """The live path drops a pick whose number is outside the render
    (parse_feed_reply) and counts it like the batch collect does, so the
    report does not file a Read of only such picks under "the model
    picked nothing"."""
    result, llm_node = _live_read(monkeypatch, tmp_path, json.dumps({
        "verdict": "Only #1 came close.",
        "picks": [{"n": 9, "qt": "A", "relevance": 30, "recommend": True}]}))
    assert result["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == 0
    assert _dropped(llm_node) == 1

    row = _report_script().read_report()[("gpt-5", "uncond", "first")]
    assert (row["reads"], row["empty"], row["dropped"], row["nothing"]) == (
        1, 1, 1, 0)


def test_live_rerun_counts_each_dropped_number_once(app, monkeypatch, tmp_path):  # noqa: F811
    """#9 twice and #7 are dropped (2); #2 is shown; a number cited only
    in the verdict (#5) is no pick."""
    result, llm_node = _live_read(monkeypatch, tmp_path, json.dumps({
        "verdict": "#2 is the one; #5 was noise.",
        "picks": [
            {"n": 2, "qt": "A", "relevance": 40, "recommend": True},
            {"n": 9, "qt": "B", "relevance": 30, "recommend": False},
            {"n": 9, "qt": "B again", "relevance": 30, "recommend": False},
            {"n": 7, "qt": "C", "relevance": 10, "recommend": False},
        ]}))
    assert result["status"] == "completed"
    assert [p.item.external_id for p in
            FeedPick.query.filter_by(node_id=llm_node.id)] == ["222"]
    assert _dropped(llm_node) == 2


@pytest.mark.parametrize("picks", [
    [],
    [{"n": 2, "qt": "A", "relevance": 40, "recommend": True}],
])
def test_live_rerun_with_nothing_dropped_counts_zero(app, monkeypatch, tmp_path, picks):  # noqa: F811
    """No picks, or every pick shown: nothing was dropped."""
    result, llm_node = _live_read(monkeypatch, tmp_path, json.dumps({
        "verdict": "Nothing today." if not picks else "One.",
        "picks": picks}))
    assert result["status"] == "completed"
    assert FeedPick.query.filter_by(node_id=llm_node.id).count() == len(picks)
    assert _dropped(llm_node) == 0


def test_live_rerun_resets_the_count_of_the_run_it_replaces(app, monkeypatch, tmp_path):  # noqa: F811
    """A rerun re-pins the render (count 0) and counts its own reply."""
    from backend.models import FeedRender
    from backend.tests.test_read_context import _CapturingProvider
    from backend.tests.test_retrieval_loop import _FakeSelf, _resp
    _stub_archive(monkeypatch, tmp_path)
    _CapturingProvider.kwargs = []
    _CapturingProvider.reset([_resp(json.dumps({
        "verdict": "Nothing.", "picks": []}))])
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    alice, read, llm_node = _read_thread(submitted=False)
    _db.session.add(FeedRender(node_id=llm_node.id, dropped_picks=3))
    _db.session.commit()
    generate_llm_response(_FakeSelf(), read.id, llm_node.id, "gpt-5",
                          alice.id, source_mode=None, ca_live=True)
    assert _dropped(llm_node) == 0


def _cost_rows(node_id):
    return APICostLog.query.filter_by(request_ref=f"node:{node_id}").all()


@pytest.mark.parametrize("bad", ["unparseable", "truncated"])
def test_billed_reply_the_collect_cannot_use_still_logs_its_cost(app, monkeypatch, tmp_path, bad):  # noqa: F811
    """The provider billed the batch; the reply is not the promised
    object (or was cut off). The node fails as before, and the cost row
    a collected reply gets is written with the failure."""
    from backend.utils.ca_feed import FeedReplyError
    resp = _batch_resp()
    if bad == "truncated":
        resp["content"] = resp["content"][:20]
        resp["truncated"] = True
    else:
        resp["content"] = "not the promised object"
    _script(monkeypatch, tmp_path, collect=lambda: ("completed", resp))
    alice, read, llm_node = _read_thread()

    with pytest.raises(FeedReplyError):
        _run(_Task(), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert APICostLog.query.count() == 1
    row = _cost_rows(llm_node.id)[0]
    assert (row.request_type, row.user_id, row.model_id) == (
        "conversation", alice.id, "gpt-5")
    assert (row.input_tokens, row.output_tokens) == (100, 50)
    assert _entry(node)["failed_cost_logged_at"]


def test_failed_collect_of_the_same_batch_logs_its_cost_once(app, monkeypatch, tmp_path):  # noqa: F811
    """The entry stays submitted on the failed node, so a duplicate poll
    or a re-dispatched run collects the same billed result again: it
    fails the same way and writes no second cost row."""
    from backend.utils.ca_feed import FeedReplyError
    bad = dict(_batch_resp(), content="not the promised object")
    calls = _script(monkeypatch, tmp_path, collect=lambda: ("completed", bad))
    alice, read, llm_node = _read_thread()

    with pytest.raises(FeedReplyError):
        _run(_Task(), alice, read, llm_node)
    assert _entry(_reload(llm_node.id))["status"] == "submitted"
    with pytest.raises(FeedReplyError):
        _run(_Task(), alice, read, llm_node)

    assert len(calls["collect"]) == 2
    assert len(_cost_rows(llm_node.id)) == 1
    assert _reload(llm_node.id).llm_task_status == "failed"


def test_rerun_batch_that_fails_again_logs_its_own_cost(app, monkeypatch, tmp_path):  # noqa: F811
    """A rerun submits a new batch, billed again: its failed collect
    logs a second row; the stamp on the first batch does not stop it."""
    from backend.utils.ca_feed import FeedReplyError
    bad = dict(_batch_resp(), content="not the promised object")
    _script(monkeypatch, tmp_path, collect=lambda: ("completed", bad))
    alice, read, llm_node = _read_thread()
    with pytest.raises(FeedReplyError):
        _run(_Task(), alice, read, llm_node)

    # What routes/read.py rerun_read leaves on the node, plus the entry
    # of the batch its run submits.
    node = _reload(llm_node.id)
    meta = json.loads(node.tool_calls_meta)
    next(m for m in meta if m["name"] == "_batch")["status"] = "cancelled"
    meta.append({"name": "_batch", "batch_id": "batch_2",
                 "custom_id": f"node-{node.id}", "model": "gpt-5",
                 "provider": "openai", "key_type": "chat",
                 "submitted_at": "2026-09-18T09:00:00", "status": "submitted"})
    node.tool_calls_meta = json.dumps(meta)
    node.llm_task_status = "processing"
    _db.session.commit()
    with pytest.raises(FeedReplyError):
        _run(_Task(), alice, read, llm_node)

    assert len(_cost_rows(llm_node.id)) == 2


def test_collected_reply_still_logs_one_row(app, monkeypatch, tmp_path):  # noqa: F811
    """A usable reply's path is unchanged: one row, written by the
    finalize, no failure stamp on the entry."""
    _script(monkeypatch, tmp_path,
            collect=lambda: ("completed", _batch_resp()))
    alice, read, llm_node = _read_thread()
    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"
    assert len(_cost_rows(llm_node.id)) == 1
    assert "failed_cost_logged_at" not in _entry(_reload(llm_node.id))


def test_live_read_the_collect_cannot_use_logs_its_cost(app, monkeypatch, tmp_path):  # noqa: F811
    """The admin's live rerun: one billed call, one cost row, though the
    reply is unusable and the node fails."""
    from backend.tests.test_read_context import _CapturingProvider
    from backend.tests.test_retrieval_loop import _FakeSelf, _resp
    from backend.utils.ca_feed import FeedReplyError
    _stub_archive(monkeypatch, tmp_path)
    _CapturingProvider.kwargs = []
    _CapturingProvider.reset([_resp("not the promised object",
                                    inp=70, out=30)])
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    alice, read, llm_node = _read_thread(submitted=False)

    with pytest.raises(FeedReplyError):
        generate_llm_response(_FakeSelf(), read.id, llm_node.id, "gpt-5",
                              alice.id, source_mode=None, ca_live=True)

    assert _reload(llm_node.id).llm_task_status == "failed"
    assert [(r.request_type, r.input_tokens, r.output_tokens)
            for r in _cost_rows(llm_node.id)] == [("conversation", 70, 30)]


# ── picks the database refuses to save (2026-12-04) ──────────────────────
# Any other error than FeedReplyError in the collect: the call was billed
# all the same, so its cost row is written once, however often the same
# batch result is collected.

def _picks_the_database_refuses(monkeypatch, times=1):
    """save_feed_picks fails in the database for its first *times* calls:
    the picks are added, then a row the database refuses (rank is NOT
    NULL), and the flush fails, which leaves the session unusable until
    it is rolled back. Later calls save as usual. Returns the calls."""
    from backend.utils import ca_feed
    real = ca_feed.save_feed_picks
    calls = []

    def save(user_id, node, picks, picked_by=None):
        calls.append(node.id)
        rows = real(user_id, node, picks, picked_by=picked_by)
        if len(calls) <= times:
            _db.session.add(FeedPick(
                user_id=user_id, node_id=node.id,
                external_item_id=rows[0].external_item_id, rank=None))
            _db.session.flush()
        return rows
    monkeypatch.setattr(ca_feed, "save_feed_picks", save)
    return calls


def test_batch_picks_the_database_refuses_log_the_cost_once(app, monkeypatch, tmp_path):  # noqa: F811
    """The save fails: the poll is asked again as for any other error
    with the batch submitted (the node stays processing), and the cost
    row is written now, with the stamp on the entry. The next poll
    collects the same result and finishes the reply: no second row."""
    saves = _picks_the_database_refuses(monkeypatch)
    calls = _script(monkeypatch, tmp_path,
                    collect=lambda: ("completed", _batch_resp()))
    alice, read, llm_node = _read_thread()
    task = _Task()

    with pytest.raises(_llm_task_mod.Retry):
        _run(task, alice, read, llm_node)

    assert task.retries == [{"countdown": POLL, "max_retries": MAX_POLLS}]
    node = _reload(llm_node.id)
    assert node.llm_task_status == "processing"
    assert node.llm_task_error is None
    entry = _entry(node)
    assert entry["status"] == "submitted"
    assert entry["failed_cost_logged_at"]
    assert FeedPick.query.filter_by(node_id=node.id).count() == 0
    rows = _cost_rows(node.id)
    assert [(r.request_type, r.user_id, r.model_id, r.input_tokens,
             r.output_tokens) for r in rows] == [
        ("conversation", alice.id, "gpt-5", 100, 50)]

    assert _run(_Task(), alice, read, llm_node)["status"] == "completed"

    assert len(saves) == 2
    assert len(calls["collect"]) == 2
    assert calls["submit"] == []
    node = _reload(llm_node.id)
    assert node.llm_task_status == "completed"
    assert _entry(node)["status"] == "ended"
    assert FeedPick.query.filter_by(node_id=node.id).count() == 1
    assert len(_cost_rows(node.id)) == 1
    assert APICostLog.query.count() == 1


def test_batch_picks_the_database_keeps_refusing_log_the_cost_once(app, monkeypatch, tmp_path):  # noqa: F811
    """Every poll collects the same result and fails to save it, up to
    the poll cap: one billed result, one cost row."""
    _picks_the_database_refuses(monkeypatch, times=3)
    _script(monkeypatch, tmp_path,
            collect=lambda: ("completed", _batch_resp()))
    alice, read, llm_node = _read_thread()

    for _ in range(2):
        with pytest.raises(_llm_task_mod.Retry):
            _run(_Task(), alice, read, llm_node)
    with pytest.raises(_llm_task_mod.MaxRetriesExceededError):
        _run(_Task(cap=True), alice, read, llm_node)

    node = _reload(llm_node.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == _llm_task_mod.CA_BATCH_GAVE_UP_TEXT
    assert FeedPick.query.filter_by(node_id=node.id).count() == 0
    assert len(_cost_rows(node.id)) == 1


def _live_glean(monkeypatch, tmp_path, content):
    """A Glean as every user runs it: one live call (no batch marker, no
    admin rerun) answering *content* against the stubbed two-tweet
    render. Returns the thread."""
    from backend.tests.test_read_context import _CapturingProvider
    from backend.tests.test_retrieval_loop import _resp
    _stub_archive(monkeypatch, tmp_path)
    _CapturingProvider.kwargs = []
    _CapturingProvider.reset([_resp(content, inp=70, out=30)])
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    alice, read, llm_node = _read_thread(submitted=False)
    llm_node.tool_calls_meta = None
    _db.session.commit()
    return alice, read, llm_node


@pytest.mark.parametrize("saved", [True, False])
def test_live_glean_logs_one_cost_row_whether_or_not_its_picks_save(app, monkeypatch, tmp_path, saved):  # noqa: F811
    """Saved: the finalize writes the row, as before. Refused by the
    database: the node fails with the error as before, and the billed
    call keeps its one row."""
    from sqlalchemy.exc import IntegrityError
    from backend.tests.test_retrieval_loop import _FakeSelf
    if not saved:
        _picks_the_database_refuses(monkeypatch)
    alice, read, llm_node = _live_glean(
        monkeypatch, tmp_path, _batch_resp()["content"])

    def glean():
        return generate_llm_response(
            _FakeSelf(), read.id, llm_node.id, "gpt-5", alice.id,
            source_mode=None)
    if saved:
        assert glean()["status"] == "completed"
    else:
        with pytest.raises(IntegrityError):
            glean()

    node = _reload(llm_node.id)
    assert node.llm_task_status == ("completed" if saved else "failed")
    assert FeedPick.query.filter_by(node_id=node.id).count() == (
        1 if saved else 0)
    assert [(r.request_type, r.input_tokens, r.output_tokens)
            for r in _cost_rows(node.id)] == [("conversation", 70, 30)]
    assert APICostLog.query.count() == 1


# ── Anthropic: the batch itself is deleted once the outcome is saved (#693)

def _anthropic_read(monkeypatch, tmp_path, collect):
    """A Read on an Anthropic one-item batch: the entry names Anthropic,
    the collect is scripted, and the deletion is recorded with the
    reply's state when it is asked for (never sent)."""
    from backend.utils import anthropic_batch_deletion as abd
    calls = _script(monkeypatch, tmp_path, collect=lambda: None)
    alice, read, llm_node = _read_thread()
    meta = json.loads(llm_node.tool_calls_meta)
    for m in meta:
        if m.get("name") == "_batch":
            m.update(provider="anthropic", batch_id="msgbatch_1")
    llm_node.tool_calls_meta = json.dumps(meta)
    _db.session.commit()

    def _collect(key, batch_id, custom_id):
        calls["collect"].append((key, batch_id, custom_id))
        return collect(llm_node)
    monkeypatch.setattr(llm_batch, "anthropic_batch_collect_one", _collect)
    deleted = []

    def _delete_now(batch_ids, source, key_type="chat", node_id=None):
        node = _reload(llm_node.id)
        deleted.append((list(batch_ids), source, key_type,
                        node.llm_task_status, _entry(node)["status"]))
        return {}
    monkeypatch.setattr(abd, "delete_now", _delete_now)
    return calls, deleted, (alice, read, llm_node)


def _anthropic_resp():
    return dict(_batch_resp(), batch_id="msgbatch_1")


def test_an_anthropic_read_batch_is_deleted_once_the_reply_is_saved(app, monkeypatch, tmp_path):  # noqa: F811
    calls, deleted, thread = _anthropic_read(
        monkeypatch, tmp_path, lambda node: ("ended", _anthropic_resp()))

    _run(_Task(), *thread)

    assert deleted == [(["msgbatch_1"], "read", "chat", "completed",
                        "ended")]
    assert calls["delete_files"] == []   # no OpenAI files


def test_an_anthropic_read_verdict_deletes_the_batch_after_the_save(app, monkeypatch, tmp_path):  # noqa: F811
    def expired(node):
        raise BatchItemFailed("Batch item node-1 expired")
    _calls, deleted, thread = _anthropic_read(monkeypatch, tmp_path, expired)

    with pytest.raises(BatchItemFailed):
        _run(_Task(), *thread)

    assert deleted == [(["msgbatch_1"], "read", "chat", "failed",
                        "submitted")]


def test_an_anthropic_read_at_the_poll_cap_is_left_to_the_sweep(app, monkeypatch, tmp_path):  # noqa: F811
    """The batch may still be running: no delete now; the hourly sweep
    cancels it if it runs and deletes it once it has ended. A control:
    passes on main too."""
    _calls, deleted, thread = _anthropic_read(
        monkeypatch, tmp_path, lambda node: ("in_progress", None))

    with pytest.raises(_llm_task_mod.MaxRetriesExceededError):
        _run(_Task(cap=True), *thread)

    assert deleted == []
    assert _reload(thread[2].id).llm_task_status == "failed"


def test_a_batch_gone_after_another_run_saved_the_reply_changes_nothing(app, monkeypatch, tmp_path):  # noqa: F811
    """Two runs polled the same batch: the one that saved the reply
    deleted the batch, and the other finds it gone. The reply stays as
    saved, not failed."""
    from backend.utils.llm_batch import BatchItemGone

    def gone_after_the_other_run_saved(llm_node):
        other = _db.session.get(Node, llm_node.id)
        _db.session.query(Node).filter(Node.id == other.id).update(
            {"llm_task_status": "completed"})
        _db.session.commit()
        raise BatchItemGone("Anthropic batch msgbatch_1 is no longer "
                            "available")
    _calls, deleted, thread = _anthropic_read(
        monkeypatch, tmp_path, gone_after_the_other_run_saved)
    task = _Task()

    result = _run(task, *thread)

    assert result["status"] == "settled"
    assert task.retries == []
    node = _reload(thread[2].id)
    assert node.llm_task_status == "completed"
    assert node.llm_task_error is None
    assert deleted == []


def test_a_batch_gone_while_the_reply_waits_is_a_verdict(app, monkeypatch, tmp_path):  # noqa: F811
    """Deleted from outside Loore: the node fails, as for any verdict. A
    control of that behaviour (main has no BatchItemGone, and its
    BatchItemFailed fails the node the same way)."""
    from backend.utils.llm_batch import BatchItemGone

    def gone(node):
        raise BatchItemGone("Anthropic batch msgbatch_1 is no longer "
                            "available")
    _calls, _deleted, thread = _anthropic_read(monkeypatch, tmp_path, gone)

    with pytest.raises(BatchItemGone):
        _run(_Task(), *thread)

    assert _reload(thread[2].id).llm_task_status == "failed"


def test_an_anthropic_read_submit_registers_its_batch(app, monkeypatch, tmp_path):  # noqa: F811
    """#693: recorded in the commit that records the entry, with the
    reply node and the key type, for the sweep."""
    from backend.models import AnthropicBatchDeletion
    _script(monkeypatch, tmp_path, collect=lambda: None)
    monkeypatch.setattr(llm_batch, "anthropic_batch_submit_one",
                        lambda *a, **k: "msgbatch_9")
    alice, read, llm_node = _read_thread(submitted=False)

    with pytest.raises(_llm_task_mod.Retry):
        _llm_task_mod._ca_batch_submit(
            _Task(), llm_node, "gpt-5", "claude-x",
            [{"role": "user", "content": "hi"}], "k", "train", {},
            provider="anthropic")

    row = AnthropicBatchDeletion.query.one()
    assert (row.batch_id, row.source, row.node_id, row.key_type) == (
        "msgbatch_9", "read", llm_node.id, "train")
    assert _entry(_reload(llm_node.id))["batch_id"] == "msgbatch_9"


def test_the_cost_stamp_belongs_to_the_batch_the_result_came_from():
    """A node rerun while an earlier batch's result is being collected:
    the live entry is the newer batch's. The earlier result's cost is
    logged without stamping the newer entry, and a stamp on an entry is
    never read as covering another batch's result."""
    import json as _json
    from types import SimpleNamespace
    from backend.tasks import llm_completion as lc

    def node(stamped):
        entry = {"name": "_batch", "batch_id": "batch_2",
                 "status": "submitted"}
        if stamped:
            entry["failed_cost_logged_at"] = "2026-12-04T00:00:00"
        return SimpleNamespace(id=1, tool_calls_meta=_json.dumps([entry]))

    older = {"batch": True, "batch_id": "batch_1"}
    own = {"batch": True, "batch_id": "batch_2"}

    n = node(stamped=False)
    assert lc._claim_failed_feed_cost(n, older) is True
    assert "failed_cost_logged_at" not in _json.loads(n.tool_calls_meta)[0]
    assert lc._claim_failed_feed_cost(n, own) is True
    assert "failed_cost_logged_at" in _json.loads(n.tool_calls_meta)[0]
    assert lc._claim_failed_feed_cost(n, own) is False

    n = node(stamped=True)
    assert lc._feed_cost_already_logged(n, older) is False
    assert lc._feed_cost_already_logged(n, own) is True
