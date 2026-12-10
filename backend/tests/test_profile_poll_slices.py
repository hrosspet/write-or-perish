"""The profile batch poller holds one slice of next steps, not the pass.

``_poll_profile_batches`` used to keep the next step of every item it
collected in one pass (each holds the user's rendered window or chain of
profile versions) until the end of the pass and submit them together, so
one pass held all of those prompts at once, and the submission copied
them again. It now sends them in slices of PROFILE_BATCH_MAX_BYTES, as
the hourly seeder does (_RequestSlices): a job's next steps join the
slices once the job is handled, and a slice goes out when the next step
would take it past the slice size.

The collection and the saving of results are stand-ins that return
made-up text; the poller, _submit_requests and the database run for
real, and the network boundary (batch_submit) records what each
submission carries.
"""
import json
import os
import sys
import tracemalloc
from datetime import datetime
from unittest.mock import MagicMock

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

for _mod in ["backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db  # noqa: E402
from backend.models import User, ProfileBatchJob  # noqa: E402

pb = None

MODELS = {"test-model": {
    "provider": "anthropic", "api_model": "claude-x",
    "input_price_per_mtok": 5.0, "output_price_per_mtok": 30.0}}

MB = 1_000_000
# One next step's prompt by default: made-up ASCII text, so a character
# is a byte.
PROMPT_CHARS = MB
# Prompt sizes for particular users (user id → characters).
SIZES = {}


@pytest.fixture
def app(monkeypatch):
    global pb
    import backend.tasks.profile_batch as _pb
    pb = _pb
    SIZES.clear()
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="t",
        TESTING=True, DEFAULT_LLM_MODEL="test-model",
        SUPPORTED_MODELS=MODELS, PROFILE_USE_BATCH=True,
        PROFILE_BATCH_USER_IDS=set(), OPENAI_API_KEY_BATCH=None)
    db.init_app(app)
    monkeypatch.setattr(pb, "get_api_keys_for_usage",
                        lambda *a, **k: {"anthropic": "k", "openai": "k"})
    # The listing shows nothing: every job is polled on its own.
    monkeypatch.setattr(pb, "list_batches", lambda *a, **k: {})
    monkeypatch.setattr(pb, "batch_check_and_collect", _collect)
    # Saving a result returns the user's next step: a request shaped as
    # _build_next_profile_request's, with fresh made-up text per user (as
    # a rendered chain of versions is).
    monkeypatch.setattr(pb, "_apply_result", _next_step)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _collect(bids, keys, known=None):
    """A job this test set up ("old_…") has ended with a result for each
    of its items; a batch the poller submitted is still running."""
    (provider_key, batch_id), = bids.items()
    if not batch_id.startswith("old_"):
        return {}, {provider_key: batch_id}, {}
    job = ProfileBatchJob.query.filter_by(batch_id=batch_id).one()
    return ({i["custom_id"]: {"content": "made-up profile",
                              "input_tokens": 10, "output_tokens": 10}
             for i in job.items}, {}, {})


def _next_step(user, item, result, submitted_at):
    cid = f"{item['custom_id']}_next"
    chars = SIZES.get(user.id, PROMPT_CHARS)
    line = f"synthetic profile version of user {user.id}. "
    text = (line * (chars // len(line) + 1))[:chars]
    return {
        "provider": "anthropic",
        "request": {"custom_id": cid, "model_id": "test-model",
                    "api_model": "claude-x",
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": text}]}],
                    "max_tokens": 1000, "one_shot": True},
        "meta": {"custom_id": cid, "user_id": user.id, "kind": "integration",
                 "prev_profile_id": None, "prev_source_tokens": 0,
                 "model_id": "test-model"},
    }


def _users(n):
    out = []
    for i in range(n):
        u = User(username=f"p{i}", plan="alpha", twitter_id=None,
                 approved=True, preferred_model="test-model")
        db.session.add(u)
        out.append(u)
    db.session.commit()
    return out


def _jobs(groups):
    """One pending job per group of users, each user's chunk in it."""
    jobs = []
    for n, group in enumerate(groups):
        items = [{"custom_id": f"profile_{u.id}_{n}_chunk", "user_id": u.id,
                  "kind": "chunk", "prev_profile_id": None,
                  "generation_type": "initial", "prev_cumulative": 0,
                  "model_id": "test-model"} for u in group]
        job = ProfileBatchJob(provider_key="anthropic", batch_id=f"old_{n}",
                              status="pending", items=items,
                              submitted_at=datetime.utcnow())
        db.session.add(job)
        for u in group:
            u.profile_batch_pending = True
        jobs.append(job)
    db.session.commit()
    return jobs


class Provider:
    """batch_submit stand-in: one batch id per call; it serializes the
    requests as the provider's client does (one body for the batch). It
    also records, at each call, the users whose collected job is still
    pending (their step was sent while their job was being handled)."""

    def __init__(self, fail=(), raise_on=()):
        self.calls = []
        self.fail = set(fail)          # calls the provider refuses (1-based)
        self.raise_on = set(raise_on)  # calls stopped by the soft limit

    def __call__(self, requests_by_provider, keys, phase=None, tag=None):
        from backend.utils.llm_batch import SubmittedBatches
        reqs = requests_by_provider.get("anthropic", [])
        body = json.dumps({"requests": reqs}).encode("utf-8")
        handling = {i["user_id"] for j in ProfileBatchJob.query.filter(
            ProfileBatchJob.status == "pending",
            ProfileBatchJob.batch_id.like("old_%")) for i in j.items}
        self.calls.append({
            "custom_ids": [r["custom_id"] for r in reqs],
            "user_ids": [r["user_id"] for r in reqs], "bytes": len(body),
            "sent_while_handled": handling & {r["user_id"] for r in reqs}})
        n = len(self.calls)
        if n in self.raise_on:
            from backend.utils.soft_limit import SoftTimeLimitExceeded
            e = SoftTimeLimitExceeded()
            e.submitted = SubmittedBatches()
            raise e
        out = SubmittedBatches()
        if n not in self.fail:
            out["anthropic"] = f"batch_{n}"
        return out


def _new_jobs():
    return (ProfileBatchJob.query.filter(~ProfileBatchJob.batch_id.like("old_%"))
            .order_by(ProfileBatchJob.id).all())


def _job_users(job):
    return [i["user_id"] for i in job.items]


def test_the_poller_sends_next_steps_in_slices(app, monkeypatch):
    """Seven users' steps collected from jobs of 3, 1 and 3 users, at
    about 1 MB of next step each, and a 2.5 MB slice: the next steps go
    out in slices of two across the jobs, each submission within the
    slice size, every user's step once, each slice its own job with its
    users in flight, and no step sent while its job was being handled."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(7)
    _jobs([users[:3], users[3:4], users[4:]])

    pb._poll_profile_batches()

    ids = [u.id for u in users]
    assert [c["user_ids"] for c in provider.calls] == [
        ids[0:2], ids[2:4], ids[4:6], ids[6:7]]
    assert all(c["bytes"] < 2_500_000 for c in provider.calls)
    assert not any(c["sent_while_handled"] for c in provider.calls)
    assert {j.status for j in ProfileBatchJob.query.filter(
        ProfileBatchJob.batch_id.like("old_%"))} == {"collected"}
    assert [_job_users(j) for j in _new_jobs()] == [
        ids[0:2], ids[2:4], ids[4:6], ids[6:7]]
    assert all(j.status == "pending" for j in _new_jobs())
    assert all(User.query.get(i).profile_batch_pending for i in ids)


def test_a_pass_below_the_slice_size_submits_once(app, monkeypatch):
    """The default slice (15 MB) holds a usual pass: one submission at
    the end, as before."""
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(4)
    _jobs([users[:2], users[2:]])

    pb._poll_profile_batches()

    assert [c["user_ids"] for c in provider.calls] == [[u.id for u in users]]


def test_a_next_step_larger_than_a_slice_goes_out_alone(app, monkeypatch):
    """A 4 MB next step with a 2.5 MB slice: the slice before it goes
    out without it, and it goes out by itself."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(4)
    SIZES[users[2].id] = 4 * MB
    _jobs([[u] for u in users])

    pb._poll_profile_batches()

    ids = [u.id for u in users]
    assert [c["user_ids"] for c in provider.calls] == [
        ids[0:2], ids[2:3], ids[3:4]]
    assert provider.calls[1]["bytes"] > 4 * MB
    assert all(c["bytes"] < 2_500_000 for c in provider.calls[::2])
    assert all(User.query.get(i).profile_batch_pending for i in ids)


def test_one_step_per_user_holds_across_the_slices(app, monkeypatch):
    """A user whose steps come back from two jobs in one pass gets the
    first next step only, also when the second would fall into a later
    slice (one submission dropped it before, as it does now)."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(3)
    _jobs([[users[0]], [users[1]], [users[2]], [users[0]]])

    pb._poll_profile_batches()

    ids = [u.id for u in users]
    assert [c["user_ids"] for c in provider.calls] == [ids[0:2], ids[2:3]]
    sent = [cid for c in provider.calls for cid in c["custom_ids"]]
    assert sent.count(f"profile_{ids[0]}_0_chunk_next") == 1
    assert f"profile_{ids[0]}_3_chunk_next" not in sent


def test_a_slice_the_provider_refuses_leaves_the_other_slices(
        app, monkeypatch):
    """The provider refuses the second of four slices: its users are not
    in flight, count a failed attempt and wait for the hourly seeder, as
    a refused submission's users always did; the slices before and after
    it are in flight, and no step is sent twice."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider(fail={2})
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(7)
    _jobs([[u] for u in users])

    pb._poll_profile_batches()

    ids = [u.id for u in users]
    assert [c["user_ids"] for c in provider.calls] == [
        ids[0:2], ids[2:4], ids[4:6], ids[6:7]]
    sent = [cid for c in provider.calls for cid in c["custom_ids"]]
    assert len(sent) == len(set(sent)) == 7
    assert [_job_users(j) for j in _new_jobs()] == [
        ids[0:2], ids[4:6], ids[6:7]]
    for i in ids[0:2] + ids[4:]:
        u = User.query.get(i)
        assert u.profile_batch_pending and not u.profile_batch_attempts
    for i in ids[2:4]:
        u = User.query.get(i)
        assert not u.profile_batch_pending
        assert u.profile_batch_attempts == 1
        assert u.profile_work_held
    assert {j.status for j in ProfileBatchJob.query.filter(
        ProfileBatchJob.batch_id.like("old_%"))} == {"collected"}


def test_a_soft_time_limit_in_a_slice_holds_the_rest(app, monkeypatch):
    """The task's soft time limit stops the second slice's submission:
    the first slice stays in flight; the second slice and the step built
    after it are held for the hourly seeder with no attempt counted; the
    jobs the pass did not reach stay pending, and the next poll collects
    them and sends their steps, with no step sent twice."""
    from backend.utils.soft_limit import SoftTimeLimitExceeded
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider(raise_on={2})
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(7)
    _jobs([[u] for u in users])
    ids = [u.id for u in users]

    with pytest.raises(SoftTimeLimitExceeded):
        pb._poll_profile_batches()

    assert [c["user_ids"] for c in provider.calls] == [ids[0:2], ids[2:4]]
    assert [_job_users(j) for j in _new_jobs()] == [ids[0:2]]
    for i in ids[0:2]:
        assert User.query.get(i).profile_batch_pending
    for i in ids[2:5]:   # the refused slice and the step built after it
        u = User.query.get(i)
        assert not u.profile_batch_pending
        assert u.profile_work_held
        assert not u.profile_batch_attempts
    old = ProfileBatchJob.query.filter(
        ProfileBatchJob.batch_id.like("old_%")).order_by(ProfileBatchJob.id)
    assert [j.status for j in old] == ["collected"] * 5 + ["pending"] * 2
    for i in ids[5:]:
        u = User.query.get(i)
        assert u.profile_batch_pending and not u.profile_work_held

    provider.raise_on.clear()
    pb._poll_profile_batches()

    assert [c["user_ids"] for c in provider.calls][2:] == [ids[5:7]]
    sent = [c["custom_ids"] for c in provider.calls]
    flat = [cid for i, c in enumerate(sent) if i != 1 for cid in c]
    assert len(flat) == len(set(flat)) == 4
    assert {j.status for j in old} == {"collected"}


def _peak_mb(n_users):
    _jobs([[u] for u in _users(n_users)])
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        pb._poll_profile_batches()
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return (peak - base) / 1e6


def test_the_passs_memory_does_not_grow_with_the_number_of_jobs(
        app, monkeypatch):
    """24 collected jobs whose next steps are about 1 MB each: the pass
    holds one 3 MB slice of next steps and its serialized copy, not 24 MB
    of steps and a 24 MB body (held until the end of the pass before)."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 3_000_000
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)

    peak = _peak_mb(24)

    assert sum(len(c["user_ids"]) for c in provider.calls) == 24
    assert peak < 20, f"the pass peaked at {peak:.1f} MB"


# ── each next step is read again before its slice goes out ───────────────

def _content_deletion(user_id):
    from datetime import timedelta
    from backend.models import UserDataPurge
    now = datetime.utcnow()
    db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user_id, source="self", scope="hidden", status="scheduled",
        requested_at=now, first_requested_at=now,
        scheduled_for=now + timedelta(days=30), delete_account=False))


def _openai_model(user_id):
    db.session.execute(User.__table__.update()
                       .where(User.__table__.c.id == user_id)
                       .values(preferred_model="test-openai"))


@pytest.mark.parametrize("change", [_content_deletion, _openai_model])
def test_a_next_step_whose_account_changed_does_not_go_out(
        app, monkeypatch, change):
    """The first user's next step is built from their collected job; while
    the second user's job is handled, the first user deletes their
    content or picks another provider's model (written as another request
    would). The first user's step, built before, is not sent; the
    second user's is. The first user is not left in flight, and their
    work is held for a later pass."""
    app.config["SUPPORTED_MODELS"] = dict(MODELS, **{"test-openai": {
        "provider": "openai", "api_model": "gpt-x",
        "input_price_per_mtok": 5.0, "output_price_per_mtok": 30.0}})
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    first, second = _users(2)
    _jobs([[first], [second]])

    def next_step(user, item, result, submitted_at):
        if user.id == second.id:
            change(first.id)
        step = _next_step(user, item, result, submitted_at)
        step["meta"]["read_at"] = datetime.utcnow().isoformat()
        return step
    monkeypatch.setattr(pb, "_apply_result", next_step)

    pb._poll_profile_batches()

    assert [c["user_ids"] for c in provider.calls] == [[second.id]]
    db.session.expire_all()
    a = User.query.get(first.id)
    assert a.profile_batch_pending is False
    assert a.profile_work_held is True
