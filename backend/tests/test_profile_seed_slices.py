"""The hourly profile seeder holds one slice of requests, not the pass.

``_seed_profile_batches`` used to keep every due user's request (each
holds the user's rendered window or chain of profile versions) until the
end of the pass and submit them together, so one pass held all of those
prompts at once, and the submission copied them again. It now sends them
in slices of PROFILE_BATCH_MAX_BYTES, as a window build sends its windows
(profile_windows._Submission): the memory of a pass does not grow with
the number of users it builds for.

The gates and the request builder are stand-ins that return made-up text;
_submit_requests and the database run for real, and the network boundary
(batch_submit) records what each submission carries.
"""
import json
import os
import sys
import tracemalloc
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

# One request's prompt: made-up ASCII text, so a character is a byte.
PROMPT_CHARS = 1_000_000


@pytest.fixture
def app(monkeypatch):
    global pb
    import backend.tasks.profile_batch as _pb
    pb = _pb
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="t",
        TESTING=True, DEFAULT_LLM_MODEL="test-model",
        SUPPORTED_MODELS=MODELS, PROFILE_USE_BATCH=True,
        PROFILE_BATCH_USER_IDS=set(), OPENAI_API_KEY_BATCH=None)
    db.init_app(app)
    monkeypatch.setattr(pb, "get_api_keys_for_usage",
                        lambda *a, **k: {"anthropic": "k", "openai": "k"})
    # Every user is due and takes the chained path; the builder returns a
    # request shaped as _build_next_profile_request's, with fresh made-up
    # text per user (as a rendered window is).
    monkeypatch.setattr(pb, "_should_seed", lambda user, **k: True)
    from backend.tasks import profile_windows
    monkeypatch.setattr(profile_windows, "wants_window_build",
                        lambda user: False)
    monkeypatch.setattr(pb, "_build_next_profile_request", _request_for)
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


def _request_for(user, **_kw):
    cid = f"profile_{user.id}_0_chunk"
    line = f"synthetic writing of user {user.id}. "
    text = (line * (PROMPT_CHARS // len(line) + 1))[:PROMPT_CHARS]
    return {
        "provider": "anthropic",
        "request": {"custom_id": cid, "model_id": "test-model",
                    "api_model": "claude-x",
                    "messages": [{"role": "user", "content": [
                        {"type": "text", "text": text}]}],
                    "max_tokens": 1000, "one_shot": True},
        "meta": {"custom_id": cid, "user_id": user.id, "kind": "chunk",
                 "prev_profile_id": None, "generation_type": "initial",
                 "prev_cumulative": 0, "model_id": "test-model"},
    }


def _users(n):
    out = []
    for i in range(n):
        u = User(username=f"s{i}", plan="alpha", twitter_id=None,
                 approved=True, preferred_model="test-model")
        db.session.add(u)
        out.append(u)
    db.session.commit()
    return out


class Provider:
    """batch_submit stand-in: one batch id per call; it serializes the
    requests as the provider's client does (one body for the batch)."""

    def __init__(self):
        self.calls = []

    def __call__(self, requests_by_provider, keys, phase=None, tag=None):
        from backend.utils.llm_batch import SubmittedBatches
        reqs = requests_by_provider.get("anthropic", [])
        body = json.dumps({"requests": reqs}).encode("utf-8")
        self.calls.append({"custom_ids": [r["custom_id"] for r in reqs],
                           "bytes": len(body)})
        out = SubmittedBatches()
        out["anthropic"] = f"batch_{len(self.calls)}"
        return out


def test_the_seeder_sends_its_requests_in_slices(app, monkeypatch):
    """Seven due users at about 1 MB of prompt each and a 2.5 MB slice:
    a slice goes out when the next request would take it past the slice
    size (the shared _RequestSlices, since the poller's slices), every
    user's request once, each submission within the slice size, and
    each slice is its own job with its users in flight."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 2_500_000
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    users = _users(7)

    assert pb._seed_profile_batches() == 7

    sent = [cid for call in provider.calls for cid in call["custom_ids"]]
    assert sorted(sent) == sorted(f"profile_{u.id}_0_chunk" for u in users)
    assert [len(c["custom_ids"]) for c in provider.calls] == [2, 2, 2, 1]
    assert all(c["bytes"] < 2_500_000 for c in provider.calls)
    jobs = ProfileBatchJob.query.order_by(ProfileBatchJob.id).all()
    assert [len(j.items) for j in jobs] == [2, 2, 2, 1]
    assert all(User.query.get(u.id).profile_batch_pending for u in users)


def test_a_pass_below_the_slice_size_submits_once(app, monkeypatch):
    """The default slice (15 MB) holds a usual pass: one submission at
    the end, as before."""
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    _users(4)

    assert pb._seed_profile_batches() == 4
    assert len(provider.calls) == 1
    assert len(provider.calls[0]["custom_ids"]) == 4


def _peak_mb(n_users):
    _users(n_users)
    tracemalloc.start()
    try:
        base = tracemalloc.get_traced_memory()[0]
        assert pb._seed_profile_batches() == n_users
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    return (peak - base) / 1e6


def test_the_passs_memory_does_not_grow_with_the_number_of_users(
        app, monkeypatch):
    """24 due users at about 1 MB of prompt each: the pass holds one
    3 MB slice of requests and its serialized copy (about 11 MB at its
    peak), not 24 MB of prompts and a 24 MB body (above 70 MB when every
    request is held until the end of the pass)."""
    app.config["PROFILE_BATCH_MAX_BYTES"] = 3_000_000
    monkeypatch.setattr(pb, "batch_submit", Provider())

    peak = _peak_mb(24)

    assert peak < 20, f"the pass peaked at {peak:.1f} MB"


# ── each request is read again before its slice goes out ─────────────────
# A request joins the slice when it is built and goes out when the slice
# is full or the pass ends, minutes later in a large pass. Just before its
# slice is sent, each request's account is read again: its writing may
# still be read (no deletion requested since the request read it, the
# account not deleted or on hold, AI usage not None), and its provider is
# still the one the request goes to. Each change is written as another
# request would write it (Core statements, not through the pass's
# objects).

def _change_after_the_first_request(monkeypatch, change):
    """The fixture's builder, with the time the request read the writing
    in its meta, and ``change`` run once when the second user's request is
    built: after the first user's request joined the slice, before the
    slice goes out."""
    from datetime import datetime
    built = []

    def build(user, **kw):
        if len(built) == 1:
            change(built[0])
        req = _request_for(user, **kw)
        req["meta"]["rendered_at"] = datetime.utcnow().isoformat()
        built.append(user.id)
        return req
    monkeypatch.setattr(pb, "_build_next_profile_request", build)


def _content_deletion(user_id):
    from datetime import datetime, timedelta
    from backend.models import UserDataPurge
    now = datetime.utcnow()
    db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user_id, source="self", scope="hidden", status="scheduled",
        requested_at=now, first_requested_at=now,
        scheduled_for=now + timedelta(days=30), delete_account=False))


def _account_deletion(user_id):
    from datetime import datetime, timedelta
    from backend.models import UserDataPurge
    now = datetime.utcnow()
    db.session.execute(UserDataPurge.__table__.insert().values(
        user_id=user_id, source="self", scope="all", status="scheduled",
        requested_at=now, scheduled_for=now + timedelta(days=30),
        delete_account=True))


def _ai_usage_none(user_id):
    db.session.execute(User.__table__.update()
                       .where(User.__table__.c.id == user_id)
                       .values(default_ai_usage="none"))


def _openai_model(user_id):
    db.session.execute(User.__table__.update()
                       .where(User.__table__.c.id == user_id)
                       .values(preferred_model="test-openai"))


@pytest.mark.parametrize("change", [
    _content_deletion, _account_deletion, _ai_usage_none, _openai_model])
def test_a_request_whose_account_changed_does_not_go_out(
        app, monkeypatch, change):
    """The first user's writing may no longer be read, or their model is
    now another provider's: their request built earlier in the pass is
    not sent; the second user's is. The first user is not left in flight,
    and their work is held for a later pass, which builds it again under
    the account's rules as they are then."""
    app.config["SUPPORTED_MODELS"] = dict(MODELS, **{"test-openai": {
        "provider": "openai", "api_model": "gpt-x",
        "input_price_per_mtok": 5.0, "output_price_per_mtok": 30.0}})
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    first, second = _users(2)
    _change_after_the_first_request(monkeypatch, change)

    assert pb._seed_profile_batches(users=[first, second]) == 1

    assert [c["custom_ids"] for c in provider.calls] == [
        [f"profile_{second.id}_0_chunk"]]
    db.session.expire_all()
    a = User.query.get(first.id)
    assert a.profile_batch_pending is False
    assert a.profile_work_held is True
    assert User.query.get(second.id).profile_batch_pending is True


@pytest.mark.parametrize("change", ["ai_none", "deleted"])
def test_a_request_whose_chunk_holds_a_row_changed_since_stays(
        app, monkeypatch, change):
    """The first user's chunk was rendered from an entry they then mark
    None, or delete, before the slice goes out: the request is not sent,
    and their work is held for a later pass, which renders the chunk
    again without it. The second user's goes out."""
    from datetime import datetime
    from backend.models import Node
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    first, second = _users(2)
    rows = {}
    for u in (first, second):
        n = Node(user_id=u.id, node_type="user", ai_usage="chat",
                 privacy_level="private", token_count=3)
        n.set_content("synthetic writing")
        db.session.add(n)
        db.session.flush()
        rows[u.id] = n.id
    db.session.commit()
    built = []

    def build(user, **kw):
        if len(built) == 1:
            node = db.session.get(Node, rows[built[0]])
            if change == "ai_none":
                node.ai_usage = "none"
            else:
                node.deleted_at = datetime.utcnow()
            db.session.commit()
        req = _request_for(user, **kw)
        req["meta"]["rendered_at"] = datetime.utcnow().isoformat()
        req["node_ids"] = {rows[user.id]}
        built.append(user.id)
        return req
    monkeypatch.setattr(pb, "_build_next_profile_request", build)

    assert pb._seed_profile_batches(users=[first, second]) == 1

    assert [c["custom_ids"] for c in provider.calls] == [
        [f"profile_{second.id}_0_chunk"]]
    db.session.expire_all()
    a = User.query.get(first.id)
    assert a.profile_batch_pending is False
    assert a.profile_work_held is True


def test_a_request_read_after_a_content_deletion_goes_out(app, monkeypatch):
    """#590: a request that read the writing after "Delete all my
    content" (the account's fresh start) goes out as usual."""
    provider = Provider()
    monkeypatch.setattr(pb, "batch_submit", provider)
    (user,) = _users(1)
    _content_deletion(user.id)
    db.session.commit()
    from datetime import datetime

    def build(u, **kw):
        req = _request_for(u, **kw)
        req["meta"]["rendered_at"] = datetime.utcnow().isoformat()
        return req
    monkeypatch.setattr(pb, "_build_next_profile_request", build)

    assert pb._seed_profile_batches(users=[user]) == 1
    assert [c["custom_ids"] for c in provider.calls] == [
        [f"profile_{user.id}_0_chunk"]]
