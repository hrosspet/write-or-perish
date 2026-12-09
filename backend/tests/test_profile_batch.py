"""State-machine tests for the profile-batch pipeline (issue #173, Part A).

The network boundary (batch_submit / batch_check_and_collect) and the export
builder are mocked; _save_profile and the DB run for real so we assert the
chain actually advances. The @celery.task wrappers aren't called directly
(they're mocks under the celery stub) — we exercise the _impl functions.
"""
import os
import re
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

# Anthropic requires batch custom_id to match this; OpenAI is no stricter.
CUSTOM_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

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
from backend.models import (  # noqa: E402
    User, UserProfile, ProfileBatchJob, APICostLog, Node)
from backend.utils.chunk_plan import FINAL_CHUNK_OVERASK_UNITS  # noqa: E402

# backend.tasks.profile_batch is imported lazily in the `app` fixture: an
# eager import at collection time trips over cross-file celery-mock ordering
# in the full suite. Matches how the other task-module tests import.
pb = None

MODELS = {"test-model": {
    "provider": "anthropic", "api_model": "claude-x",
    "input_price_per_mtok": 5.0, "output_price_per_mtok": 30.0}}


@pytest.fixture
def app(monkeypatch):
    global pb
    import backend.tasks.profile_batch as _pb
    pb = _pb
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["SECRET_KEY"] = "test-secret"
    app.config["TESTING"] = True
    app.config["DEFAULT_LLM_MODEL"] = "test-model"
    app.config["SUPPORTED_MODELS"] = MODELS
    app.config["PROFILE_USE_BATCH"] = False
    app.config["PROFILE_BATCH_USER_IDS"] = set()
    app.config["OPENAI_API_KEY_BATCH"] = None
    db.init_app(app)
    # No real keys in the test app — the network boundary is mocked anyway.
    monkeypatch.setattr(pb, "get_api_keys_for_usage",
                        lambda *a, **k: {"anthropic": "k", "openai": "k"})
    # The poller's listing shows nothing: every job is polled on its own,
    # through the batch_check_and_collect stand-ins the tests set.
    monkeypatch.setattr(pb, "list_batches", lambda *a, **k: {})
    # Pre-submit sizing count: default to "unavailable" so existing tests
    # exercise the fall-through (submit at the calibrated budget as before).
    import backend.llm_providers as lp
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda model_id, messages, keys: None))
    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()


_N = [0]


def _user(**kw):
    _N[0] += 1
    u = User(username=f"u{_N[0]}", plan="alpha", twitter_id=None,
             approved=True, preferred_model="test-model", **kw)
    db.session.add(u)
    db.session.flush()
    return u


def _prev_profile(user, cutoff, source_tokens=1000, gen_type="update",
                  rendered_at=None):
    p = UserProfile(
        user_id=user.id, generated_by="test-model", tokens_used=0,
        generation_type=gen_type, source_tokens_used=source_tokens,
        source_data_cutoff=cutoff, source_rendered_at=rendered_at)
    p.set_content("PREVIOUS PROFILE")
    db.session.add(p)
    db.session.flush()
    return p


def _chunk(content="NEW DATA", units=90000, latest=datetime(2026, 6, 1), **extra):
    """An export-builder result the planner can consume: `unit_count` is
    the window's stored units, `token_count` the rendered chars/4."""
    return {"content": content, "token_count": units, "unit_count": units,
            "latest_node_created_at": latest, **extra}


def _remaining(monkeypatch, units):
    """Pin the planner's remainder (the sum over the window's scope)."""
    monkeypatch.setattr(pb._exports, "count_remaining_units",
                        lambda uid, cutoff=None: units)


def _wide_window(app):
    """A model config whose real-token cap never binds the plan."""
    app.config["SUPPORTED_MODELS"] = {
        "test-model": {**MODELS["test-model"], "context_window": 1_000_000}}


# ── gate ────────────────────────────────────────────────────────────────

def test_use_batch_for_user_gate(app):
    u = _user()
    db.session.commit()
    assert not pb.use_batch_for_user(
        u, {"PROFILE_USE_BATCH": False, "PROFILE_BATCH_USER_IDS": set()})
    assert pb.use_batch_for_user(
        u, {"PROFILE_USE_BATCH": True, "PROFILE_BATCH_USER_IDS": set()})
    assert pb.use_batch_for_user(
        u, {"PROFILE_USE_BATCH": False, "PROFILE_BATCH_USER_IDS": {u.id}})


# ── request builder ───────────────────────────────────────────────────────

def test_build_next_request_chunk(app, monkeypatch):
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk()))
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}"
        "|{source_tokens_new}|{ratio_percent}"))

    req = pb._build_next_profile_request(u)

    assert req["provider"] == "anthropic"
    assert req["meta"]["kind"] == "chunk"
    assert req["meta"]["generation_type"] == "update"
    assert req["meta"]["prev_profile_id"] == prev.id
    assert req["meta"]["prev_cumulative"] == 1000
    assert req["meta"]["chunk_units"] == 90000
    assert req["meta"]["source_data_cutoff"] == "2026-06-01T00:00:00"
    text = req["request"]["messages"][0]["content"][0]["text"]
    assert "NEW DATA" in text and "PREVIOUS PROFILE" in text
    # Proportionality in units on both sides: 1,000 covered, 90,000 new.
    assert text.endswith("|1000|90000|98.9")
    # Regression: Anthropic rejects custom_id with colons (must match pattern)
    assert CUSTOM_ID_RE.match(req["request"]["custom_id"])


def test_build_next_request_shrinks_oversized_chunk_before_submit(app, monkeypatch):
    """Pre-submit sizing: an over-limit token count shrinks the window
    and rebuilds BEFORE submitting, instead of burning a batch attempt
    on the provider's overflow rejection."""
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 90000)
    budgets = []

    def export(user, max_tokens=None, **kw):
        budgets.append(max_tokens)
        return _chunk(f"DATA[{max_tokens}]")

    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}"
        "|{source_tokens_new}|{ratio_percent}"))
    import backend.llm_providers as lp
    counts = iter([400_000, 100_000])  # over the 200k window, then fits
    monkeypatch.setattr(lp.LLMProvider, "count_tokens",
                        staticmethod(lambda m, msgs, k: next(counts)))

    req = pb._build_next_profile_request(u)

    assert len(budgets) == 2 and budgets[1] < budgets[0]
    text = req["request"]["messages"][0]["content"][0]["text"]
    assert f"DATA[{budgets[1]}]" in text  # the SHRUNK chunk is submitted


def test_build_next_request_uses_engaged_scope(app, monkeypatch):
    """Profile chunks read the anchor scope (own + addressed nodes, #110),
    not the legacy authored_threads scope that missed the user's replies
    in other users' threads and silently returned None whenever no
    thread root fit the budget window."""
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 90000)
    export = MagicMock(return_value=_chunk("DATA"))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}"
        "|{source_tokens_new}|{ratio_percent}"))

    pb._build_next_profile_request(u)

    assert export.call_args.kwargs["include_strategy"] == "engaged_threads"


def test_build_next_request_small_remainder_is_chunked_not_deferred(
        app, monkeypatch):
    """No minimum chunk any more: whatever remains after the cutoff is
    planned and processed. The old deferral of a sub-minimum tail to "the
    next update cycle" is what left pre-filled profiles ending months
    before their newest tweets (design note 2026-09-03)."""
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 5000)
    export = MagicMock(return_value=_chunk("TINY TAIL", units=5000))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}"
        "|{source_tokens_new}|{ratio_percent}"))

    req = pb._build_next_profile_request(u)

    assert req is not None and req["meta"]["kind"] == "chunk"
    # One planned chunk over-asks so the window takes everything.
    assert export.call_args.kwargs["max_tokens"] == 5000 + FINAL_CHUNK_OVERASK_UNITS


def test_build_next_request_plans_equal_windows_over_the_remainder(
        app, monkeypatch):
    """350k units after the cutoff plan into 4 chunks of 87.5k (the COUNT
    is rounded, not the size), so the window is asked at 87,500 units."""
    _wide_window(app)
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 350_000)
    export = MagicMock(return_value=_chunk(units=87_500))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T {new_data}")

    req = pb._build_next_profile_request(u)

    assert export.call_args.kwargs["max_tokens"] == 87_500
    assert req["meta"]["chunk_units"] == 87_500


def test_build_next_request_none_when_no_data(app, monkeypatch):
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))   # single version → no integration
    db.session.commit()
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    assert pb._build_next_profile_request(u) is None


# ── seed gate: null-cutoff (user-written) profiles ────────────────────────

def _age(obj, days):
    """Backdate a row so the inactivity/interval gates pass, isolating the
    token-threshold decision."""
    obj.created_at = datetime.utcnow() - timedelta(days=days)


def _seed_node(user, tokens):
    n = Node(user_id=user.id, node_type="user", ai_usage="chat",
             token_count=tokens)
    n.set_content("writing")
    db.session.add(n)
    db.session.flush()
    _age(n, 25)
    return n


def test_should_seed_null_cutoff_low_data_false(app):
    """A null-cutoff (user-written) profile with <80k tokens must NOT seed —
    the sentinel that used to force-seed it is gone."""
    u = _user()
    _age(_prev_profile(u, None, gen_type="initial"), 30)
    _seed_node(u, 2884)
    db.session.commit()
    assert pb._should_seed(u) is False


def test_should_seed_null_cutoff_high_data_true(app):
    """A null-cutoff profile WITH >=80k tokens still seeds, so the base gets
    folded into a data-grounded profile."""
    u = _user()
    _age(_prev_profile(u, None, gen_type="initial"), 30)
    _seed_node(u, 90000)
    db.session.commit()
    assert pb._should_seed(u) is True


# ── full-regen flag (profile_needs_full_regen) ────────────────────────────
# The batch pipeline used to be blind to the flag: the seeder's gates
# measure "new tokens since cutoff" (a cutoff the flag often exists to
# disavow) and the builder always resumed from the latest profile, so a
# requested full rebuild was silently downgraded to an incremental
# update and the flag swallowed.

def test_should_seed_full_regen_flag_overrides_gates(app):
    """Flag set → seed, even when interval/token gates would refuse."""
    u = _user()
    _prev_profile(u, datetime.utcnow())   # fresh profile → MIN_INTERVAL fails
    u.profile_needs_full_regen = True
    db.session.commit()
    assert pb._should_seed(u) is True


def test_build_next_request_full_regen_starts_from_scratch(app, monkeypatch):
    """Flag set → builder ignores the existing chain: from-scratch chunk 1
    (initial-generation prompt, no parent, cumulative from zero)."""
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    u.profile_needs_full_regen = True
    db.session.commit()
    _remaining(monkeypatch, 300_000)   # plans into several chunks
    export = MagicMock(return_value=_chunk("ALL DATA"))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "GEN {user_export}")

    req = pb._build_next_profile_request(u)

    # Export builds from the beginning of time, not from prev's cutoff.
    assert export.call_args.kwargs["created_after"] is None
    assert req["meta"]["prev_profile_id"] is None
    assert req["meta"]["generation_type"] == "iterative"
    assert req["meta"]["prev_cumulative"] == 0
    text = req["request"]["messages"][0]["content"][0]["text"]
    assert "ALL DATA" in text and "PREVIOUS PROFILE" not in text


def test_build_next_request_records_chunk_ordinal_and_planned_total(app, monkeypatch):
    """The item meta carries "chunk n of ~N" for the progress endpoint
    (#258): n is the caller's ordinal (1 from the seeder), N = n - 1 plus
    the plan for the remainder — computed once, at submit time."""
    _wide_window(app)
    u = _user()
    db.session.commit()
    _remaining(monkeypatch, 300_000)   # plans into 3 chunks
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("ALL DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "GEN {user_export}")

    req = pb._build_next_profile_request(u)
    assert (req["meta"]["chunk_num"], req["meta"]["chunk_total"]) == (1, 3)

    # Mid-run: the poller passes the applied chunk's number + 1; the
    # remainder now plans into 2, so the total stays at 3.
    _remaining(monkeypatch, 180_000)
    req = pb._build_next_profile_request(u, chunk_num=2)
    assert (req["meta"]["chunk_num"], req["meta"]["chunk_total"]) == (2, 3)


def test_build_next_request_single_chunk_from_scratch_is_initial(app, monkeypatch):
    """A from-scratch corpus that plans into ONE chunk is saved as
    "initial" — the whole corpus in one call — not as an iterative root."""
    _wide_window(app)
    u = _user()
    db.session.commit()
    _remaining(monkeypatch, 60_000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("ALL", units=60_000)))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "GEN {user_export}")

    req = pb._build_next_profile_request(u)

    assert req["meta"]["generation_type"] == "initial"
    assert req["meta"]["prev_profile_id"] is None


def test_poll_clears_flag_only_for_from_scratch_chunk(app, monkeypatch):
    """A flag set while an incremental chunk is in flight survives that
    chunk (so the next build honors it); a from-scratch chunk commits the
    rebuild and clears it."""
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    # 1. incremental chunk (prev_profile_id set): flag survives
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    u.profile_needs_full_regen = True
    db.session.commit()
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "P", "input_tokens": 100,
                             "output_tokens": 50}}, {}, {}))
    pb._poll_profile_batches()
    assert User.query.get(u.id).profile_needs_full_regen is True

    # 2. from-scratch chunk (prev_profile_id None): flag cleared
    u2 = _user()
    u2.profile_needs_full_regen = True
    item2 = {
        "custom_id": f"profile_{u2.id}_0_chunk", "user_id": u2.id,
        "kind": "chunk", "prev_profile_id": None,
        "generation_type": "iterative", "prev_cumulative": 0,
        "source_data_cutoff": "2026-06-01T00:00:00",
        "model_id": "test-model",
    }
    db.session.add(ProfileBatchJob(
        provider_key="anthropic", batch_id="b9", status="pending",
        items=[item2], submitted_at=datetime.utcnow()))
    u2.profile_batch_pending = True
    db.session.commit()
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item2["custom_id"]: {"content": "P2", "input_tokens": 100,
                              "output_tokens": 50}}, {}, {}))
    pb._poll_profile_batches()
    u2_fresh = User.query.get(u2.id)
    assert u2_fresh.profile_needs_full_regen is False
    saved = UserProfile.query.filter_by(
        user_id=u2.id, generation_type="iterative").first()
    assert saved is not None and saved.parent_profile_id is None


def test_poll_saves_from_scratch_chunk_despite_historic_twin(app, monkeypatch):
    """A repeated from-scratch rebuild reproduces its predecessor's exact
    idempotency key (parent=None, same deterministic chunk-1 cutoff). The
    duplicate check must be scoped to this job's submission time, or the
    result is discarded, the flag survives, and the builder re-submits
    chunk 1 forever (observed in prod, user 27)."""
    u = _user()
    u.profile_needs_full_regen = True
    # Historic truncated regen: chunk-1 row with the SAME key tuple.
    old = UserProfile(
        user_id=u.id, generated_by="test-model", tokens_used=0,
        generation_type="iterative", source_tokens_used=100,
        source_data_cutoff=datetime(2024, 12, 13, 10, 52, 57),
        parent_profile_id=None)
    old.set_content("OLD TRUNCATED CHUNK 1")
    old.created_at = datetime.utcnow() - timedelta(days=30)
    db.session.add(old)
    item = {
        "custom_id": f"profile_{u.id}_0_chunk", "user_id": u.id,
        "kind": "chunk", "prev_profile_id": None,
        "generation_type": "iterative", "prev_cumulative": 0,
        "source_data_cutoff": "2024-12-13T10:52:57",
        "model_id": "test-model",
    }
    db.session.add(ProfileBatchJob(
        provider_key="anthropic", batch_id="b7", status="pending",
        items=[item], submitted_at=datetime.utcnow()))
    u.profile_batch_pending = True
    db.session.commit()

    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "REBUILT CHUNK 1",
                             "input_tokens": 100, "output_tokens": 50}},
        {}, {}))
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    twins = UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=None,
        generation_type="iterative").order_by(UserProfile.id).all()
    assert len(twins) == 2                      # old row + the new save
    assert twins[1].get_content().endswith("REBUILT CHUNK 1")
    assert User.query.get(u.id).profile_needs_full_regen is False
    submit.assert_not_called()                  # no re-submit loop


# ── poll cycle ────────────────────────────────────────────────────────────

def _chunk_job(user, prev):
    item = {
        "custom_id": f"profile:{user.id}:{prev.id}:chunk",
        "user_id": user.id, "kind": "chunk", "prev_profile_id": prev.id,
        "generation_type": "update", "prev_cumulative": 1000,
        "source_data_cutoff": "2026-06-01T00:00:00", "model_id": "test-model",
    }
    job = ProfileBatchJob(
        provider_key="anthropic", batch_id="b1", status="pending",
        items=[item], submitted_at=datetime.utcnow())
    db.session.add(job)
    user.profile_batch_pending = True
    db.session.commit()
    return job, item


def test_poll_saves_chunk_then_enqueues_integration(app, monkeypatch):
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)

    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "NEW PROFILE",
                             "input_tokens": 2000, "output_tokens": 500}},
        {}, {}))
    # After the chunk, no more raw data → the chain (prev + new) integrates.
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages", lambda uid, pid: (
        [{"role": "user", "content": [{"type": "text", "text": "INTEG"}]}],
        [prev]))
    monkeypatch.setattr(pb, "batch_submit",
                        MagicMock(return_value={"anthropic": "b2"}))

    pb._poll_profile_batches()

    # chunk profile saved, cutoff advanced, batch-cost tagged
    newp = UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id,
        generation_type="update").first()
    assert newp is not None
    assert newp.source_data_cutoff == datetime(2026, 6, 1)
    assert newp.source_tokens_used == 1000 + 2000   # prev_cumulative + input
    log = (APICostLog.query.filter_by(user_id=u.id)
           .order_by(APICostLog.id.desc()).first())
    assert log.request_type == "profile_batch"

    # first job collected; an integration batch was submitted; user still busy
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    integ = ProfileBatchJob.query.filter_by(batch_id="b2").first()
    assert integ is not None and integ.items[0]["kind"] == "integration"
    assert CUSTOM_ID_RE.match(integ.items[0]["custom_id"])   # no colons
    assert User.query.get(u.id).profile_batch_pending is True


def _integration_job(user, tip):
    item = {
        "custom_id": f"profile_{user.id}_{tip.id}_integration",
        "user_id": user.id, "kind": "integration", "prev_profile_id": tip.id,
        "prev_source_tokens": 5000, "source_data_cutoff": "2026-06-01T00:00:00",
        "model_id": "test-model",
    }
    job = ProfileBatchJob(
        provider_key="anthropic", batch_id="b9", status="pending",
        items=[item], submitted_at=datetime.utcnow())
    db.session.add(job)
    user.profile_batch_pending = True
    db.session.commit()
    return job, item


def _poll_integration(monkeypatch, item):
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "INTEGRATED", "input_tokens": 100, "output_tokens": 50}},
        {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))
    import backend.utils.notifications as notif
    monkeypatch.setattr(notif, "notify_profile_ready", lambda uid: None)
    pb._poll_profile_batches()


def test_prefill_complete_emails_admin_once_for_initial_chain(app, monkeypatch):
    """Pre-filled account: chunk (root) → integration lands → one admin
    email with the whole chain's numbers. A later run on the same account
    (older versions exist below the new chain's root) stays silent, as
    does an organic account."""
    import backend.utils.email as em
    sent = []
    monkeypatch.setattr(em, "send_admin_prefill_complete_notification",
                        lambda *a: sent.append(a))
    u = _user(profile_force_batch=True, prefilled_handle="alice_x")
    u.approved = False
    root = _prev_profile(u, datetime(2026, 5, 1), source_tokens=70000, gen_type="iterative")
    job, item = _integration_job(u, root)
    _poll_integration(monkeypatch, item)
    assert len(sent) == 1
    username, handle, versions, source_tokens, approved = sent[0]
    assert (username, handle, versions, approved) == (u.username, "alice_x", 2, False)
    assert User.query.get(u.id).profile_batch_pending is False
    # Second build later: new root chunk above the old chain → not the first → silent.
    root2 = _prev_profile(u, datetime(2026, 7, 1), source_tokens=90000, gen_type="iterative")
    job2, item2 = _integration_job(u, root2)
    job2.batch_id = "b10"
    db.session.commit()
    _poll_integration(monkeypatch, item2)
    assert len(sent) == 1
    # Organic account (no prefilled_handle): never.
    o = _user(profile_force_batch=True)
    oroot = _prev_profile(o, datetime(2026, 5, 1), source_tokens=70000, gen_type="iterative")
    ojob, oitem = _integration_job(o, oroot)
    ojob.batch_id = "b11"
    db.session.commit()
    _poll_integration(monkeypatch, oitem)
    assert len(sent) == 1


def test_prefill_complete_email_failure_does_not_break_poll(app, monkeypatch):
    import backend.utils.email as em
    monkeypatch.setattr(em, "send_admin_prefill_complete_notification",
                        MagicMock(side_effect=RuntimeError("smtp down")))
    u = _user(profile_force_batch=True, prefilled_handle="bob_x")
    root = _prev_profile(u, datetime(2026, 5, 1), source_tokens=70000, gen_type="iterative")
    job, item = _integration_job(u, root)
    _poll_integration(monkeypatch, item)
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert User.query.get(u.id).profile_batch_pending is False


def test_poll_routes_intentions_items_without_touching_profile_flags(app, monkeypatch):
    """A kind="intentions" job rides the same poller but must not touch
    profile_batch_pending / attempts, and its result goes to the
    intentions apply fn."""
    import backend.tasks.intentions as intentions_mod
    u = _user()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False}
    job = ProfileBatchJob(provider_key="anthropic", batch_id="bi-1",
                          status="pending", items=[item],
                          submitted_at=datetime.utcnow())
    db.session.add(job)
    db.session.commit()
    applied = []
    monkeypatch.setattr(intentions_mod, "apply_intentions_item",
                        lambda user, itm, res, **k: applied.append(
                            (user.id, res["content"])))
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "# Endorsed", "input_tokens": 1, "output_tokens": 1}},
        {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))
    pb._poll_profile_batches()
    assert applied == [(u.id, "# Endorsed")]
    fresh = User.query.get(u.id)
    assert fresh.profile_batch_pending is False and (fresh.profile_batch_attempts or 0) == 0
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    # Failed intentions item routes to the failure handler, not attempts.
    job2 = ProfileBatchJob(provider_key="anthropic", batch_id="bi-2",
                           status="pending", items=[dict(item)],
                           submitted_at=datetime.utcnow())
    db.session.add(job2)
    db.session.commit()
    failed = []
    monkeypatch.setattr(intentions_mod, "handle_failed_intentions_item",
                        lambda user, itm, job, keys: failed.append(user.id))
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: ({}, {}, {}))
    pb._poll_profile_batches()
    assert failed == [u.id]
    assert (User.query.get(u.id).profile_batch_attempts or 0) == 0


def test_poll_failed_item_bumps_attempts_and_clears_pending(app, monkeypatch):
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)

    # batch ended but this item is absent from results (failed/errored)
    monkeypatch.setattr(pb, "batch_check_and_collect",
                        lambda bids, keys: ({}, {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    u2 = User.query.get(u.id)
    assert u2.profile_batch_attempts == 1
    assert u2.profile_batch_pending is False
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    # nothing saved
    assert UserProfile.query.filter_by(
        parent_profile_id=prev.id).first() is None


def _content_deletion(user, at=None, account=False):
    """A waiting "Delete all my content" of *user* (#590), requested at
    *at*; with *account*, an account deletion (#269) instead."""
    from backend.models import UserDataPurge
    at = at or datetime.utcnow()
    db.session.add(UserDataPurge(
        user_id=user.id, source="self", scope="all" if account else "hidden",
        delete_account=account, status="scheduled", requested_at=at,
        first_requested_at=at, scheduled_for=at + timedelta(days=30)))
    db.session.commit()


def _collect_one(monkeypatch, item, inp=2000, out=500):
    monkeypatch.setattr(pb, "batch_check_and_collect",
                        lambda bids, keys: ({item["custom_id"]: {
                            "content": "a profile", "input_tokens": inp,
                            "output_tokens": out}}, {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))
    pb._poll_profile_batches()


def test_a_result_read_before_a_content_deletion_is_dropped_and_costed(
        app, monkeypatch):
    """#590: "Delete all my content" came after the request went out (a
    cancel landed too late, or the batch was shared): nothing is saved,
    no failed attempt is counted, and the billed call gets its cost row
    (Peter, 2026-10-22)."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    _content_deletion(u)

    _collect_one(monkeypatch, item)

    u2 = User.query.get(u.id)
    assert u2.profile_batch_pending is False
    assert (u2.profile_batch_attempts or 0) == 0
    assert UserProfile.query.filter_by(
        parent_profile_id=prev.id).first() is None
    rows = APICostLog.query.filter_by(user_id=u.id).all()
    assert [(r.request_type, r.input_tokens, r.output_tokens)
            for r in rows] == [("profile_batch", 2000, 500)]
    assert rows[0].cost_microdollars > 0
    assert ProfileBatchJob.query.get(job.id).status == "collected"


def test_a_result_read_after_a_content_deletion_is_saved(app, monkeypatch):
    """#590: the account is not on hold. A step rendered after the request
    read only what the user wrote since, and is saved as usual."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    _content_deletion(u, at=datetime.utcnow() - timedelta(minutes=5))
    job, item = _chunk_job(u, prev)
    job.items = [dict(item, rendered_at=datetime.utcnow().isoformat())]
    db.session.commit()
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, []))

    _collect_one(monkeypatch, item)

    assert UserProfile.query.filter_by(
        parent_profile_id=prev.id).first() is not None


def test_an_integration_built_before_the_request_is_dropped(app, monkeypatch):
    """An integration reads profile versions, not writing: its read time
    is when its request was built (``read_at``)."""
    u = _user()
    tip = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _integration_job(u, tip)
    built = datetime.utcnow() - timedelta(minutes=10)
    job.items = [dict(item, read_at=built.isoformat())]
    db.session.commit()
    _content_deletion(u, at=built + timedelta(minutes=1))

    _poll_integration(monkeypatch, item)

    assert UserProfile.query.filter_by(
        user_id=u.id, generation_type="integration").count() == 0
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


def _hidden_by_a_content_deletion(user, at):
    """A waiting "Delete all my content" requested at *at* that hid every
    profile version of *user* (as hide_writing records them)."""
    from backend.models import UserDataPurge, UserDataPurgeHidden
    job = UserDataPurge(user_id=user.id, source="self", scope="hidden",
                        status="scheduled", requested_at=at,
                        first_requested_at=at,
                        scheduled_for=at + timedelta(days=30))
    db.session.add(job)
    db.session.flush()
    for p in UserProfile.query.filter_by(user_id=user.id):
        db.session.add(UserDataPurgeHidden(job_id=job.id, kind="user_profile",
                                           row_id=p.id))
    db.session.commit()
    return job


def test_a_fresh_start_chunk_collected_after_a_restore_is_dropped(
        app, monkeypatch):
    """Review of #630, finding 1: the fresh start's from-scratch chunk
    (read after the request, from the new writing only) is still in the
    batch when she restores. Saved, it would replace the restored profile
    as the one in use, and the restored writing would never reach the
    profile again. It is dropped with its cost row, and the next pass
    updates the restored profile with the new writing."""
    from backend.utils import user_purge as up
    from backend.utils.profile_versions import current_profile_query
    monkeypatch.setattr(up, "_drop_public_pages", lambda user: None)
    u = _user()
    old = _prev_profile(u, datetime(2026, 5, 1), source_tokens=500_000)
    asked = datetime.utcnow() - timedelta(hours=2)
    old.created_at = asked - timedelta(days=1)
    _hidden_by_a_content_deletion(u, asked)
    assert current_profile_query(u.id).first() is None
    rendered = asked + timedelta(hours=1)
    item = {"custom_id": f"profile_{u.id}_0_chunk", "user_id": u.id,
            "kind": "chunk", "prev_profile_id": None,
            "generation_type": "initial", "prev_cumulative": 0,
            "source_data_cutoff": rendered.isoformat(),
            "rendered_at": rendered.isoformat(), "chunk_units": 90_000,
            "model_id": "test-model"}
    db.session.add(ProfileBatchJob(provider_key="anthropic",
                                   batch_id="b-fresh", status="pending",
                                   items=[item], submitted_at=rendered))
    u.profile_batch_pending = True
    db.session.commit()

    assert up.cancel_purge(u.id, u.id) is True
    db.session.expire_all()
    assert current_profile_query(u.id).first().id == old.id

    _collect_one(monkeypatch, item)

    db.session.expire_all()
    assert current_profile_query(u.id).first().id == old.id
    assert pb._exports.profile_update_base(u.id).id == old.id
    assert UserProfile.query.filter_by(user_id=u.id).count() == 1
    rows = APICostLog.query.filter_by(user_id=u.id).all()
    assert [(r.request_type, r.input_tokens) for r in rows] == [
        ("profile_batch", 2000)]
    u2 = User.query.get(u.id)
    assert u2.profile_batch_pending is False
    assert (u2.profile_batch_attempts or 0) == 0


def test_a_synchronous_run_during_a_restored_deletion_saves_nothing(
        app, monkeypatch):
    """The synchronous path of finding 1: a run that started reading during
    the deletion and saves after the restore saves nothing (cost row
    written); a run that starts after the restore saves as usual."""
    from backend.utils import user_purge as up
    from backend.utils.hidden_rows import ReadBeforeDeletion
    monkeypatch.setattr(up, "_drop_public_pages", lambda user: None)
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1)).created_at = (
        datetime.utcnow() - timedelta(days=1))
    _hidden_by_a_content_deletion(u, datetime.utcnow() - timedelta(hours=1))
    response = {"content": "FROM THE NEW WRITING ONLY", "input_tokens": 10,
                "output_tokens": 5, "total_tokens": 15}

    def save():
        return pb._exports._save_profile(
            u, "test-model", response["content"], response,
            source_tokens_used=90_000, source_data_cutoff=datetime.utcnow(),
            generation_type="initial")

    with pb._exports.profile_read_started():
        assert up.cancel_purge(u.id, u.id) is True
        with pytest.raises(ReadBeforeDeletion):
            save()
    assert UserProfile.query.filter_by(user_id=u.id).count() == 1
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1
    with pb._exports.profile_read_started():
        assert save() is not None
    assert UserProfile.query.filter_by(user_id=u.id).count() == 2


def test_an_old_stop_does_not_hold_the_fresh_start(app):
    """Review of #630, finding 3: a content-policy block and a refusal
    streak recorded on the hidden content do not stop the profile of what
    the account writes after the request; a restore brings them back."""
    from backend.utils import refusal_backoff as rb
    from backend.utils import user_purge as up
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1)).created_at = (
        datetime.utcnow() - timedelta(days=4))
    old = datetime.utcnow() - timedelta(days=3)
    db.session.add(APICostLog(user_id=u.id, model_id="test-model",
                              request_type="profile_batch", input_tokens=0,
                              output_tokens=0, cost_microdollars=0,
                              request_ref=rb.policy_block_ref("blocked"),
                              created_at=old))
    db.session.commit()
    assert rb.policy_block_for(u.id, rb.PROFILE_REQUEST_TYPES) == "blocked"
    _hidden_by_a_content_deletion(u, datetime.utcnow() - timedelta(hours=1))
    assert rb.policy_block_for(u.id, rb.PROFILE_REQUEST_TYPES) is None
    up.cancel_purge(u.id, u.id)
    assert rb.policy_block_for(u.id, rb.PROFILE_REQUEST_TYPES) == "blocked"


def test_an_old_refusal_streak_does_not_hold_the_fresh_start(app):
    from backend.utils import refusal_backoff as rb
    u = _user()
    old = datetime.utcnow() - timedelta(days=3)
    _prev_profile(u, datetime(2026, 5, 1)).created_at = old + timedelta(
        hours=1)
    for i in range(rb.STOP_AFTER):
        db.session.add(APICostLog(user_id=u.id, model_id="test-model",
                                  request_type="profile_batch",
                                  input_tokens=10, output_tokens=10,
                                  cost_microdollars=5,
                                  request_ref=rb.REFUSED_REF,
                                  created_at=old + timedelta(minutes=i)))
    db.session.commit()
    assert rb.profile_in_backoff(u.id) is False
    _hidden_by_a_content_deletion(u, datetime.utcnow() - timedelta(hours=1))
    assert rb.profile_in_backoff(u.id) is False


def test_the_seeder_builds_for_a_content_deletion_not_an_account_deletion(
        app, monkeypatch):
    """#590: the immediate seed skips an account being deleted (#269),
    not one whose content was deleted: that account's next build reads
    only what it writes from now on."""
    built = []
    monkeypatch.setattr(pb, "use_batch_for_user", lambda u, c: True)
    monkeypatch.setattr(pb, "_should_seed", lambda u, **k: True)
    from backend.tasks import profile_windows
    monkeypatch.setattr(profile_windows, "wants_window_build", lambda u: False)
    # A request read now, as a built step carries its read time (the
    # slice reads the account again before it goes out).
    monkeypatch.setattr(pb, "_build_next_profile_request",
                        lambda user, **k: built.append(user.id) or {
                            "provider": "anthropic",
                            "request": {"custom_id": f"c{user.id}"},
                            "meta": {"user_id": user.id, "rendered_at":
                                     datetime.utcnow().isoformat()}})
    monkeypatch.setattr(pb, "_submit_requests",
                        lambda reqs, keys: len(reqs))
    fresh, gone = _user(), _user()
    _content_deletion(fresh, at=datetime.utcnow() - timedelta(seconds=1))
    _content_deletion(gone, account=True)

    assert pb._seed_profile_batches(users=[fresh, gone]) == 1
    assert built == [fresh.id]
    assert {u.id for u in User.profile_eligible_query()} >= {fresh.id}
    assert gone.id not in {u.id for u in User.profile_eligible_query()}


def test_poll_apply_exception_bumps_attempts_and_clears_pending(app, monkeypatch):
    """A result that raises while being applied counts as a failed attempt,
    so retries stay bounded and the progress endpoint's batch_step_failed
    reports the chain as failed rather than finished."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)

    monkeypatch.setattr(pb, "batch_check_and_collect",
                        lambda bids, keys: ({item["custom_id"]: "text"}, {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    def boom(*a, **k):
        raise RuntimeError("apply blew up")
    monkeypatch.setattr(pb, "_apply_result", boom)

    pb._poll_profile_batches()

    u2 = User.query.get(u.id)
    assert u2.profile_batch_attempts == 1
    assert u2.profile_batch_pending is False
    assert ProfileBatchJob.query.get(job.id).status == "collected"


def test_poll_leaves_pending_job_untouched(app, monkeypatch):
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)

    # batch still processing
    monkeypatch.setattr(pb, "batch_check_and_collect",
                        lambda bids, keys: ({}, {"anthropic": "b1"}, {}))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    assert ProfileBatchJob.query.get(job.id).status == "pending"
    assert User.query.get(u.id).profile_batch_pending is True
    submit.assert_not_called()


def test_seed_paused_is_noop(app, monkeypatch):
    app.config["PROFILE_UPDATES_PAUSED"] = True
    submit = MagicMock()
    monkeypatch.setattr(pb, "batch_submit", submit)
    pb._seed_profile_batches()
    submit.assert_not_called()
    assert ProfileBatchJob.query.count() == 0


def test_poll_is_not_paused(app, monkeypatch):
    # The pause kill-switch must NOT stop the poller — an in-flight batch
    # still gets collected so it can finish on its own.
    app.config["PROFILE_UPDATES_PAUSED"] = True
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "P", "input_tokens": 100,
                             "output_tokens": 50}}, {}, {}))
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).first() is not None


def _raise_unreadable(bids, keys):
    raise RuntimeError("404: no such batch")


@pytest.mark.parametrize("check", [
    lambda bids, keys: ({}, dict(bids), {}),   # the provider says pending
    _raise_unreadable,                         # we can't read it at all
])
def test_poll_fails_stale_job(app, monkeypatch, check):
    """A job past the age backstop (BATCH_STALE_AFTER, 25 h: after the
    providers' 24 h window, #419) is failed, whether its batch still
    reports pending or can't be read."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.submitted_at = datetime.utcnow() - timedelta(hours=30)  # past SLA
    db.session.commit()
    monkeypatch.setattr(pb, "batch_check_and_collect", check)
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    assert ProfileBatchJob.query.get(job.id).status == "failed"
    u2 = User.query.get(u.id)
    assert u2.profile_batch_pending is False
    assert u2.profile_batch_attempts == 1


@pytest.mark.parametrize("provider_key", ["openai:gpt-x", "anthropic"])
def test_a_stale_openai_batch_is_dropped_with_its_files(
        app, monkeypatch, provider_key):
    """#667: nothing reads a stale job's batch again, so an OpenAI one is
    cancelled if it still runs and its files are deleted. An Anthropic
    batch has no files."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = provider_key
    job.submitted_at = datetime.utcnow() - timedelta(hours=30)
    db.session.commit()
    dropped = []
    monkeypatch.setattr(pb, "drop_openai_batch",
                        lambda key, batch_id: dropped.append(batch_id))
    monkeypatch.setattr(pb, "batch_check_and_collect", _raise_unreadable)
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    assert ProfileBatchJob.query.get(job.id).status == "failed"
    assert dropped == ([job.batch_id] if provider_key != "anthropic" else [])


def test_submit_registers_the_anthropic_batch(app, monkeypatch):
    """#693: an Anthropic batch is recorded in its job's commit, so it is
    deleted at Anthropic once the job is no longer pending; an OpenAI
    batch is not (its files are #667's)."""
    from backend.models import AnthropicBatchDeletion
    a = _user(profile_force_batch=True)
    b = _user(profile_force_batch=True)
    db.session.commit()
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: {
        "anthropic": "b-ant", "openai:gpt-x": "b-oai"})

    def req(user, provider, model, cid):
        return {"provider": provider,
                "request": {"custom_id": cid, "model_id": "test-model",
                            "api_model": model, "messages": [],
                            "max_tokens": 10},
                "meta": {"custom_id": cid, "user_id": user.id,
                         "kind": "chunk", "prev_profile_id": None,
                         "model_id": "test-model"}}
    pb._submit_requests([req(a, "anthropic", "claude-x", "c_a"),
                         req(b, "openai", "gpt-x", "c_b")],
                        {"anthropic": "k", "openai": "k"})

    row = AnthropicBatchDeletion.query.one()
    assert (row.batch_id, row.source) == ("b-ant", "profile_batch_job")


@pytest.mark.parametrize("delete_fails", [False, True])
def test_poll_deletes_the_anthropic_batch_once_saved(
        app, monkeypatch, delete_fails):
    """#693: the ended batch is deleted at Anthropic after the profile and
    the job are saved, never before; a failed delete leaves the job
    collected and is counted for the hourly sweep."""
    from backend.models import AnthropicBatchDeletion
    from backend.tests import anthropic_batch_fake as fake
    from backend.utils import llm_batch
    monkeypatch.setitem(app.config, "ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))
    monkeypatch.setattr(pb, "batch_check_and_collect",
                        llm_batch.batch_check_and_collect)
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    batches = fake.install(monkeypatch)
    batches.add("b1", results=[fake.succeeded(
        item["custom_id"], "NEW PROFILE", 2000, 500)])
    seen = []

    def on_delete(batch_id):
        db.session.expire_all()
        seen.append((ProfileBatchJob.query.get(job.id).status,
                     UserProfile.query.filter_by(
                         user_id=u.id, parent_profile_id=prev.id).count()))
    batches.on_delete = on_delete
    if delete_fails:
        batches.delete_error = RuntimeError("503")

    pb._poll_profile_batches()

    assert seen == [("collected", 1)]
    db.session.expire_all()
    row = AnthropicBatchDeletion.query.filter_by(batch_id="b1").one()
    assert (row.deleted_at is None, row.attempts) == (
        (True, 1) if delete_fails else (False, 0))
    assert ProfileBatchJob.query.get(job.id).status == "collected"


# ── tokenizer-aware budgets (Community Archive pre-fill cost fixes) ───────

def test_use_batch_for_user_force_flag(app):
    u = _user(profile_force_batch=True)
    db.session.commit()
    assert pb.use_batch_for_user(
        u, {"PROFILE_USE_BATCH": False, "PROFILE_BATCH_USER_IDS": set()})


def test_tokens_per_unit_prior_by_family_then_measured(app):
    ex = pb._exports
    u = _user()
    app.config["SUPPORTED_MODELS"] = {
        **MODELS,
        "old-model": {**MODELS["test-model"], "tokenizer_family": "claude_old"},
        "gpt-model": {"provider": "openai", "api_model": "gpt-x"}}
    db.session.commit()
    # No config family: Anthropic defaults to the (denser) new family,
    # OpenAI to o200k. No writing yet → the "threads" prior row.
    assert ex.tokenizer_family("test-model") == "claude_new"
    assert ex.tokenizer_family("gpt-model") == "o200k"
    prior = ex.TOKENS_PER_UNIT_PRIOR["threads"]
    assert ex.tokens_per_unit(u, "test-model") == prior["claude_new"]
    assert ex.tokens_per_unit(u, "old-model") == prior["claude_old"]
    # A measured chunk: 16,000 billed tokens over 10,000 units → 1.6 per
    # unit, tagged with the family it was measured on.
    assert ex.record_token_ratio(u, "test-model", 10_000, 16_000) == 1.6
    assert u.profile_token_ratio_family == "claude_new"
    assert ex.tokens_per_unit(u, "test-model") == 1.6
    # Other families do not inherit the measurement.
    assert ex.tokens_per_unit(u, "old-model") == prior["claude_old"]
    assert ex.tokens_per_unit(u, "gpt-model") == prior["o200k"]
    # Sanity bounds and no-signal cases.
    assert ex.record_token_ratio(u, "test-model", 10_000, 10_000_000) == ex.TOKENS_PER_UNIT_MAX
    assert ex.record_token_ratio(u, "test-model", 10_000, 1) == ex.TOKENS_PER_UNIT_MIN
    assert ex.record_token_ratio(u, "test-model", 0, 5) is None
    assert ex.record_token_ratio(u, "test-model", 10_000, None) is None


def test_content_class_picks_the_tweet_prior_for_imported_corpora(app):
    ex = pb._exports
    u = _user()
    for origin, tokens in (("twitter", 700), (None, 300)):
        n = Node(user_id=u.id, human_owner_id=u.id, node_type="user",
                 ai_usage="chat", token_count=tokens, origin=origin)
        n.set_content("x")
        db.session.add(n)
    db.session.commit()
    assert ex.content_class(u) == "tweets"
    assert ex.tokens_per_unit(u, "test-model") == ex.TOKENS_PER_UNIT_PRIOR["tweets"]["claude_new"]


def test_build_next_request_cap_only_raises_the_chunk_count(app, monkeypatch):
    """A measured 4 tokens per unit on a 200k window (168k input after the
    32k output reserve) caps a window near 40k units: 350k units plan into
    9 equal chunks of 38,888 instead of 4 of 87,500 — the cap splits the
    whole remainder evenly (#259)."""
    u = _user()
    u.profile_token_ratio, u.profile_token_ratio_family = 4.0, "claude_new"
    db.session.commit()
    _remaining(monkeypatch, 350_000)
    export = MagicMock(return_value=_chunk(units=38_888))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "GEN {user_export}")

    req = pb._build_next_profile_request(u)

    assert export.call_args.kwargs["max_tokens"] == 38_888
    assert req["meta"]["chunk_units"] == 38_888


def test_apply_result_records_units_and_calibrates(app, monkeypatch):
    u = _user()
    db.session.commit()
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    item = {"custom_id": "x", "user_id": u.id, "kind": "chunk",
            "prev_profile_id": None, "generation_type": "iterative",
            "prev_cumulative": 500, "origin_stats": None,
            "source_data_cutoff": "2026-06-01T00:00:00",
            "model_id": "test-model", "chunk_units": 1000}
    result = {"content": "PROFILE", "input_tokens": 3200,
              "output_tokens": 10, "total_tokens": 3210}
    pb._apply_result(u, item, result, datetime.utcnow() - timedelta(minutes=1))
    assert (u.profile_token_ratio, u.profile_token_ratio_family) == (3.2, "claude_new")
    saved = UserProfile.query.filter_by(user_id=u.id).one()
    assert saved.source_tokens_used == 500 + 1000   # units covered, not billed tokens


def test_apply_result_legacy_item_without_units(app, monkeypatch):
    """An item submitted before the planner carries no chunk_units: it
    accumulates the billed tokens it was built with (the legacy figure)
    and leaves the calibration alone."""
    u = _user()
    db.session.commit()
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    item = {"custom_id": "x", "user_id": u.id, "kind": "chunk",
            "prev_profile_id": None, "generation_type": "iterative",
            "prev_cumulative": 500, "origin_stats": None,
            "source_data_cutoff": "2026-06-01T00:00:00",
            "model_id": "test-model", "prompt_tokens_est": 1000}
    result = {"content": "PROFILE", "input_tokens": 3200,
              "output_tokens": 10, "total_tokens": 3210}
    pb._apply_result(u, item, result, datetime.utcnow() - timedelta(minutes=1))
    assert u.profile_token_ratio is None
    assert UserProfile.query.filter_by(user_id=u.id).one().source_tokens_used == 500 + 3200


def test_seed_single_user_submits_immediately(app, monkeypatch):
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    other = _user(profile_force_batch=True, profile_needs_full_regen=True)
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt", lambda *a, **k: "G {user_export}")
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))

    assert pb._seed_profile_batches(users=[u]) == 1
    assert len(submitted) == 1
    ids = [r["custom_id"] for r in list(submitted[0].values())[0]]
    assert ids == [f"profile_{u.id}_0_chunk"]  # only the targeted user
    assert User.query.get(u.id).profile_batch_pending is True
    assert User.query.get(other.id).profile_batch_pending is False


def test_seed_reports_submitted_not_built(app, monkeypatch):
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt", lambda *a, **k: "G {user_export}")
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: {})  # provider rejected
    assert pb._seed_profile_batches(users=[u]) == 0
    assert User.query.get(u.id).profile_batch_pending is False
    assert User.query.get(u.id).profile_batch_attempts == 1


def test_profile_failure_log_line_is_grouped_with_an_account_failure(app, monkeypatch):
    """ProfileGenerationTask.on_failure logs without exc_info. For an
    account failure the line carries the cause's fingerprint (log_extra),
    which the Sentry hook applies; any other failure's line doesn't."""
    import logging
    import backend.llm_providers as lp
    from backend.utils import provider_alerts
    records = []

    class _Keep(logging.Handler):
        def emit(self, record):
            records.append(record)
    log = logging.getLogger("test.profile_failure")
    log.addHandler(_Keep())
    monkeypatch.setattr(pb._exports, "logger", log)

    err = lp.ProviderAccountError("Anthropic", "spend_limit", "claude-x", "chat")
    pb._exports._log_profile_failure(7, err)
    pb._exports._log_profile_failure(8, ValueError("bad export"))

    tagged, plain = records
    assert "user 7" in tagged.getMessage()
    assert provider_alerts.apply_fingerprint({}, None, tagged)["fingerprint"] == [
        "provider-account-failure", "anthropic", "spend_limit", "chat"]
    assert "fingerprint" not in provider_alerts.apply_fingerprint({}, None, plain)


def test_submit_refused_for_an_account_reason_is_not_a_batch_attempt(app, monkeypatch):
    """A spend limit or a revoked key refuses the submit (#369), whatever
    the requests. Counting it would move an unpinned batch user to the
    full-price synchronous path after three hourly seeds of an outage, and
    keep them there after the account is fixed (#406 review, minor 2).
    So it is not counted: the user is re-seeded each cycle and stays on
    the Batch path."""
    from backend.utils.llm_batch import SubmittedBatches
    u = _user(profile_needs_full_regen=True,
              profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS - 1)
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt", lambda *a, **k: "G {user_export}")
    submits = []

    def refused(reqs, keys, kind):
        submits.append(reqs)
        out = SubmittedBatches()
        out.account_refused.update(reqs)  # "anthropic"
        return out
    monkeypatch.setattr(pb, "batch_submit", refused)

    for _ in range(pb.MAX_BATCH_ATTEMPTS + 1):
        assert pb._seed_profile_batches(users=[u]) == 0
    assert len(submits) == pb.MAX_BATCH_ATTEMPTS + 1  # re-seeded every time
    user = User.query.get(u.id)
    assert user.profile_batch_pending is False
    assert user.profile_batch_attempts == pb.MAX_BATCH_ATTEMPTS - 1
    # Still below the cap: exports' sync last resort leaves this user to
    # the batch pipeline.
    assert pb.use_batch_for_user(user, app.config)
    assert user.profile_batch_attempts < pb.MAX_BATCH_ATTEMPTS

    # Once the account is fixed the next seed goes through.
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        {k: f"b-{k}" for k in reqs}))
    assert pb._seed_profile_batches(users=[u]) == 1
    assert User.query.get(u.id).profile_batch_pending is True


# ── a full provider queue and polling by listing (Peter, 2026-11-03) ──────
# "I want to have as many accounts in the queue as the provider allows. I
# just don't want to spam them with querying for results thousands of
# times per minute."

def _other_pending(provider_key, batch_id="other"):
    """Another account's batch of ours, pending in the same queue."""
    other = _user()
    job = ProfileBatchJob(
        provider_key=provider_key, batch_id=batch_id, status="pending",
        items=[{"custom_id": f"profile_{other.id}_x", "user_id": other.id,
                "kind": "chunk", "prev_profile_id": None,
                "model_id": "test-model"}],
        submitted_at=datetime.utcnow())
    db.session.add(job)
    db.session.commit()
    return job


def _seed_refused_on_a_full_queue(app, monkeypatch):
    from backend.utils.llm_batch import SubmittedBatches
    u = _user(profile_needs_full_regen=True,
              profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS - 1)
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")

    def full(reqs, keys, kind):
        out = SubmittedBatches()
        out.queue_full.update(reqs)  # "anthropic"
        return out
    monkeypatch.setattr(pb, "batch_submit", full)
    return u


def _prefill_not_activated(**kw):
    """A pre-filled account its owner has not activated yet: outside the
    hourly seeder's eligible cohort."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True,
              prefilled_handle="someone", **kw)
    u.approved = False
    db.session.commit()
    return u


def test_an_unactivated_prefill_sent_back_by_a_full_queue_is_resent_hourly(
        app, monkeypatch):
    """Peter, 2026-11-03 ("yes, implement it pls"): work a full queue sent
    back is remembered (profile_work_held), and the hourly seeder sends it
    again also for a pre-fill not yet activated, which its cohort leaves
    out. A successful submit clears the mark."""
    from backend.utils.llm_batch import SubmittedBatches
    app.config["PROFILE_USE_BATCH"] = True
    u = _prefill_not_activated()
    _other_pending("anthropic")
    assert u.id not in {x.id for x in User.profile_eligible_query().all()}
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")

    def full(reqs, keys, kind):
        out = SubmittedBatches()
        out.queue_full.update(reqs)
        return out
    monkeypatch.setattr(pb, "batch_submit", full)
    assert pb._seed_profile_batches(users=[u]) == 0      # the immediate seed
    user = User.query.get(u.id)
    assert user.profile_work_held is True
    assert (user.profile_batch_attempts or 0) == 0
    sent = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        sent.append(reqs) or {k: f"b-{k}" for k in reqs}))
    assert pb._seed_profile_batches() == 1               # the hourly seed
    assert [r["custom_id"] for r in sent[0]["anthropic"]][0].startswith(
        f"profile_{u.id}_")
    user = User.query.get(u.id)
    assert user.profile_work_held is False and user.profile_batch_pending


def test_a_deactivated_account_held_for_the_queue_stays_paused(
        app, monkeypatch):
    """Deactivation is the admin's pause switch: a deactivated account
    whose work a full queue sent back is not sent again."""
    app.config["PROFILE_USE_BATCH"] = True
    u = _prefill_not_activated(profile_work_held=True)
    u.deactivated_at = datetime.utcnow()
    db.session.commit()
    sent = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        sent.append(reqs) or {k: f"b-{k}" for k in reqs}))
    pb._seed_profile_batches()
    assert sent == []
    assert User.query.get(u.id).profile_work_held is True


def test_a_queue_hold_with_nothing_left_to_do_is_released(app, monkeypatch):
    app.config["PROFILE_USE_BATCH"] = True
    u = _prefill_not_activated(profile_work_held=True)
    u.profile_needs_full_regen = False
    db.session.commit()
    monkeypatch.setattr(pb, "_should_seed", lambda user, **k: False)
    pb._seed_profile_batches()
    assert User.query.get(u.id).profile_work_held is False


def test_a_submit_refused_on_a_full_queue_alone_is_a_failed_attempt(
        app, monkeypatch):
    """Review of #596: with no other batch of ours in that queue, the
    limit refuses the submission by itself, and waiting would never end:
    it counts as a failed attempt, as before the queue rule."""
    u = _seed_refused_on_a_full_queue(app, monkeypatch)
    pb._seed_profile_batches(users=[u])
    assert User.query.get(u.id).profile_batch_attempts == (
        pb.MAX_BATCH_ATTEMPTS)


def test_a_full_provider_queue_at_submit_is_not_a_batch_attempt(
        app, monkeypatch):
    """The provider refuses the create because its batch queue is full
    (other batches of ours wait in it): the items wait for the next seed
    pass, never counted towards the full-price fallback."""
    from backend.utils.llm_batch import SubmittedBatches
    u = _user(profile_needs_full_regen=True,
              profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS - 1)
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    _other_pending("anthropic")
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")
    submits = []

    def full(reqs, keys, kind):
        submits.append(reqs)
        out = SubmittedBatches()
        out.queue_full.update(reqs)  # "anthropic"
        return out
    monkeypatch.setattr(pb, "batch_submit", full)
    for _ in range(pb.MAX_BATCH_ATTEMPTS + 1):
        assert pb._seed_profile_batches(users=[u]) == 0
    assert len(submits) == pb.MAX_BATCH_ATTEMPTS + 1
    user = User.query.get(u.id)
    assert user.profile_batch_pending is False
    assert user.profile_batch_attempts == pb.MAX_BATCH_ATTEMPTS - 1
    from backend.utils import refusal_backoff
    assert not refusal_backoff.profile_in_backoff(user.id)


def test_a_batch_failed_on_a_full_queue_is_not_a_batch_attempt(
        app, monkeypatch):
    """OpenAI creates the batch and fails it on its enqueued-token limit:
    the poller counts no attempt, the job is closed as failed, and the
    next seed pass builds the step again."""
    from backend.utils.llm_batch import CollectedResults
    u = _user(profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS - 1)
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    # Another account's batch for the same model, on another endpoint.
    _other_pending("openai:gpt-x:responses")
    monkeypatch.setattr(pb, "batch_check_and_collect", _queue_full_except(
        "other"))
    pb._poll_profile_batches()
    user = User.query.get(u.id)
    assert user.profile_batch_attempts == pb.MAX_BATCH_ATTEMPTS - 1
    assert user.profile_batch_pending is False
    assert user.profile_work_held is True      # sent again by the seeder
    assert ProfileBatchJob.query.get(job.id).status == "failed"
    assert UserProfile.query.filter_by(user_id=u.id).count() == 1


def test_a_refused_chained_step_is_held_for_the_seeder(app, monkeypatch):
    """Peter, 2026-11-03 ("yes pls"): a refused step waits out the refusal
    backoff and is re-seeded after it, by the hourly seeder, also for an
    account not yet activated: the account is held. The backoff and the
    attempt count are unchanged."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "", "input_tokens": 100,
                             "output_tokens": 32000, "truncated": True}},
        {}, {}))
    pb._poll_profile_batches()
    user = User.query.get(u.id)
    assert user.profile_batch_attempts == 1
    assert user.profile_work_held is True
    from backend.utils import refusal_backoff
    assert refusal_backoff.profile_in_backoff(u.id)


def test_the_seeder_releases_a_hold_when_the_builder_has_nothing(
        app, monkeypatch):
    app.config["PROFILE_USE_BATCH"] = True
    u = _prefill_not_activated(profile_work_held=True)
    monkeypatch.setattr(pb, "_should_seed", lambda user, **k: True)
    monkeypatch.setattr(pb, "_build_next_profile_request",
                        lambda user, **k: None)
    pb._seed_profile_batches()
    assert User.query.get(u.id).profile_work_held is False


def _queue_full_except(pending_batch_id):
    """A collect stand-in: every batch failed on a full queue, except
    ``pending_batch_id``, which is still in progress."""
    from backend.utils.llm_batch import CollectedResults

    def collect(bids, keys, known=None):
        out = CollectedResults()
        if pending_batch_id in bids.values():
            return out, dict(bids), {}
        out.queue_full.update(bids)
        return out, {}, {}
    return collect


def test_a_batch_over_the_limit_by_itself_is_a_failed_attempt(
        app, monkeypatch):
    """Review of #596: an OpenAI batch failed on the enqueued-token limit
    with no other batch of ours queued for that model is larger than the
    limit by itself. It would fail on every pass, so it counts as a failed
    attempt and logs an error (a Sentry event), as before the queue rule.
    Another model's pending batch does not count."""
    u = _user(profile_batch_attempts=0)
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, _item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    _other_pending("openai:gpt-y")
    monkeypatch.setattr(pb, "batch_check_and_collect", _queue_full_except(
        "other"))
    log = MagicMock()
    monkeypatch.setattr(pb, "logger", log)
    pb._poll_profile_batches()
    user = User.query.get(u.id)
    assert user.profile_batch_attempts == 1
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert any("larger than the limit" in str(c.args[0])
               for c in log.error.call_args_list)


def test_the_poller_reads_statuses_from_the_listing(app, monkeypatch):
    """One listing for all pending jobs: a job still in progress costs no
    call of its own, an ended one is collected from the listed object,
    and a job the listing does not show is polled on its own."""
    from types import SimpleNamespace
    users = [_user() for _ in range(3)]
    jobs = []
    for i, u in enumerate(users):
        prev = _prev_profile(u, datetime(2026, 5, 1))
        job, _item = _chunk_job(u, prev)
        job.batch_id = f"b{i}"
        jobs.append(job)
    db.session.commit()
    seen = []
    monkeypatch.setattr(pb, "list_batches", lambda wanted, keys, oldest=None: (
        seen.append((sorted(wanted), oldest)) or {
            "b0": SimpleNamespace(id="b0", processing_status="in_progress"),
            "b1": SimpleNamespace(id="b1", processing_status="ended")}))
    calls = []

    def collect(bids, keys, known=None):
        calls.append((dict(bids), sorted(known or {})))
        return {}, {}, {}
    monkeypatch.setattr(pb, "batch_check_and_collect", collect)
    pb._poll_profile_batches()
    assert seen == [([("anthropic", "b0"), ("anthropic", "b1"),
                      ("anthropic", "b2")],
                     min(j.submitted_at for j in jobs))]
    assert calls == [({"anthropic": "b1"}, ["b1"]),
                     ({"anthropic": "b2"}, [])]
    assert ProfileBatchJob.query.filter_by(batch_id="b0").one().status == (
        "pending")


def test_force_batch_user_never_exhausts_to_sync(app, monkeypatch):
    """Pinned accounts keep being seeded past MAX_BATCH_ATTEMPTS; the
    sync last-resort in exports skips them too."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True,
              profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS + 2)
    plain = _user(profile_needs_full_regen=True,
                  profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS + 2)
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt", lambda *a, **k: "G {user_export}")
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))
    assert pb._seed_profile_batches(users=[u, plain]) == 1  # only the pinned one
    ids = [r["custom_id"] for r in list(submitted[0].values())[0]]
    assert ids == [f"profile_{u.id}_0_chunk"]


def test_a_soft_limit_in_the_submit_records_what_went_out_and_stops(
        app, monkeypatch):
    """The task's soft time limit during a submission (2026-11-07): the
    batch created before it is recorded (its requests are at the
    provider), the requests that did not go out count as nothing (no
    attempt, no failed job) but their work is held for a later pass, and
    the soft limit stops the task. The held user here is outside the
    hourly cohort (a pre-fill waiting for its owner): the hold is how the
    hourly seeder reaches it again (review of #611)."""
    from billiard.exceptions import SoftTimeLimitExceeded
    from backend.utils.llm_batch import SubmittedBatches
    a = _user(profile_force_batch=True)
    b = _user(profile_force_batch=True, profile_batch_pending=True)
    b.approved = False
    db.session.commit()

    def submit(reqs, keys, kind):
        e = SoftTimeLimitExceeded()
        e.submitted = SubmittedBatches({"anthropic": "b-ant"})
        raise e
    monkeypatch.setattr(pb, "batch_submit", submit)

    def req(user, provider, model, cid):
        return {"provider": provider,
                "request": {"custom_id": cid, "model_id": "test-model",
                            "api_model": model, "messages": [],
                            "max_tokens": 10},
                "meta": {"custom_id": cid, "user_id": user.id,
                         "kind": "chunk", "prev_profile_id": None,
                         "model_id": "test-model"}}
    with pytest.raises(SoftTimeLimitExceeded):
        pb._submit_requests([req(a, "anthropic", "claude-x", "c_a"),
                             req(b, "openai", "gpt-x", "c_b")],
                            {"anthropic": "k", "openai": "k"})
    jobs = ProfileBatchJob.query.all()
    assert [(j.batch_id, j.status) for j in jobs] == [("b-ant", "pending")]
    assert [i["user_id"] for i in jobs[0].items] == [a.id]
    assert User.query.get(a.id).profile_batch_pending is True
    assert not User.query.get(a.id).profile_work_held
    other = User.query.get(b.id)
    assert not other.profile_batch_attempts
    assert other.profile_batch_pending is False   # nothing in flight
    assert other.profile_work_held is True
    assert b.id not in {u.id for u in User.profile_eligible_query()}
    assert b.id in {u.id for u in pb._work_held_users(set())}


def test_submit_drops_duplicate_users_and_custom_ids(app, monkeypatch):
    u = _user(profile_force_batch=True)
    db.session.commit()
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))
    def req(cid):
        return {"provider": "anthropic",
                "request": {"custom_id": cid, "model_id": "test-model",
                            "api_model": "claude-x", "messages": [], "max_tokens": 10},
                "meta": {"custom_id": cid, "user_id": u.id, "kind": "chunk",
                         "prev_profile_id": None, "model_id": "test-model"}}
    n = pb._submit_requests([req("profile_1_290_chunk"), req("profile_1_290_chunk"),
                             req("profile_1_293_chunk")], {"anthropic": "k"})
    assert n == 1
    items = list(submitted[0].values())[0]
    assert [r["custom_id"] for r in items] == ["profile_1_290_chunk"]


def test_apply_duplicate_item_does_not_advance_chain(app, monkeypatch):
    """The 2026-08-27 cascade: a doubled cohort item, once its twin has
    been saved, must NOT return the next step again."""
    u = _user()
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "should_continue_chain", lambda user, p: True)
    monkeypatch.setattr(pb._exports, "build_user_export_content", MagicMock(
        return_value=_chunk("MORE", latest=datetime(2026, 7, 1))))
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}|{source_tokens_new}|{ratio_percent}"))
    item = {"custom_id": "x", "user_id": u.id, "kind": "chunk",
            "prev_profile_id": None, "generation_type": "iterative",
            "prev_cumulative": 0, "origin_stats": None,
            "source_data_cutoff": "2026-06-01T00:00:00", "model_id": "test-model",
            "chunk_units": 100}
    result = {"content": "P1", "input_tokens": 100, "output_tokens": 5, "total_tokens": 105}
    submitted_at = datetime.utcnow() - timedelta(minutes=1)
    first = pb._apply_result(u, item, result, submitted_at)
    assert first is not None and first["meta"]["kind"] == "chunk"
    assert UserProfile.query.filter_by(user_id=u.id).count() == 1
    twin = pb._apply_result(u, item, result, submitted_at)
    assert twin is None
    assert UserProfile.query.filter_by(user_id=u.id).count() == 1


def test_apply_result_chunks_again_only_over_data_that_existed_at_the_render(
        app, monkeypatch):
    """After a saved chunk the poller goes on to another chunk only if
    unread data existed when that chunk's window was rendered; a node
    written during the batch turnaround is organic growth, so the chain
    integrates (or ends) and the node waits for the seeding gates."""
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    rendered = datetime.utcnow() - timedelta(hours=2)
    result = {"content": "P", "input_tokens": 100, "output_tokens": 5, "total_tokens": 105}

    def run(user, node_at):
        node = _seed_node(user, 500)
        node.created_at = node_at
        db.session.commit()
        item = {"custom_id": "x", "user_id": user.id, "kind": "chunk",
                "prev_profile_id": None, "generation_type": "iterative",
                "prev_cumulative": 0, "origin_stats": None,
                "source_data_cutoff": (rendered - timedelta(days=1)).isoformat(),
                "rendered_at": rendered.isoformat(),
                "model_id": "test-model", "chunk_units": 1000,
                "chunk_num": 2, "chunk_total": 3}
        monkeypatch.setattr(pb._exports, "build_user_export_content",
                            MagicMock(return_value=_chunk("MORE", units=500)))
        nxt = pb._apply_result(user, item, result, rendered)
        saved = UserProfile.query.filter_by(user_id=user.id).one()
        assert saved.source_rendered_at == rendered
        return nxt

    # Written during the turnaround (after the render): no next chunk;
    # a one-version chain has nothing to integrate either.
    assert run(_user(), rendered + timedelta(minutes=10)) is None
    # Existed before the render: the chain goes on.
    nxt = run(_user(), rendered - timedelta(minutes=10))
    assert nxt is not None and nxt["meta"]["kind"] == "chunk"
    assert nxt["meta"]["rendered_at"] is not None
    # The next step carries the applied chunk's ordinal + 1 (#258 label).
    assert nxt["meta"]["chunk_num"] == 3


def test_build_next_request_without_chunks_goes_to_integration(app, monkeypatch):
    u = _user()
    root = _prev_profile(u, datetime(2026, 4, 1), gen_type="iterative")
    tip = _prev_profile(u, datetime(2026, 5, 1))
    tip.parent_profile_id = root.id
    db.session.commit()
    _remaining(monkeypatch, 90000)          # data remains...
    monkeypatch.setattr(pb._exports, "build_integration_messages", lambda uid, pid: (
        [{"role": "user", "content": [{"type": "text", "text": "INTEG"}]}], [root, tip]))
    req = pb._build_next_profile_request(u, allow_chunk=False)   # ...but is growth
    assert req["meta"]["kind"] == "integration"


def test_batch_lock_skips_when_held(app, monkeypatch):
    class FakeRedis:
        held = {}
        @classmethod
        def from_url(cls, *a, **k): return cls()
        def set(self, key, val, nx=False, ex=None):
            if nx and key in self.held: return False
            self.held[key] = val; return True
        def delete(self, key): self.held.pop(key, None)
    import types, sys
    monkeypatch.setitem(sys.modules, "redis", types.SimpleNamespace(Redis=FakeRedis))
    with pb.batch_pipeline_lock() as a:
        assert a is True
        with pb.batch_pipeline_lock() as b:
            assert b is False
    with pb.batch_pipeline_lock() as c:
        assert c is True


def test_immediate_seed_defers_when_lock_held(app, monkeypatch):
    """A pre-fill's immediate seed must not give up on lock contention:
    the hourly seeder skips unapproved accounts, so a dropped immediate
    seed left Inactive pre-filled users without any profile (2026-08-28).
    The impl returns None while the lock is held (the task retries) and
    seeds with the user passed explicitly — bypassing the approved-only
    cohort query — once it is free."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    u.approved = False
    db.session.commit()

    class Held:
        def __enter__(self): return False

        def __exit__(self, *a): return False

    class Free(Held):
        def __enter__(self): return True

    monkeypatch.setattr(pb, "batch_pipeline_lock", lambda: Held())
    seeded = []
    monkeypatch.setattr(
        pb, "_seed_profile_batches",
        lambda users=None, ignore_backoff=False, after_import=False: (
            seeded.append([x.id for x in users]) or 1))
    assert pb._seed_profile_batch_for_user_impl(u.id) is None
    assert seeded == []
    monkeypatch.setattr(pb, "batch_pipeline_lock", lambda: Free())
    assert pb._seed_profile_batch_for_user_impl(u.id) == 1
    assert seeded == [[u.id]]
    assert pb._seed_profile_batch_for_user_impl(10 ** 9) == 0  # unknown user: no retry loop


def test_unfinished_chain_seeds_regardless_of_interval_and_volume(app):
    """The continue rule: data beyond the cutoff that is OLDER than the
    latest version (a pre-fill or import being folded in, a chunk lost to
    a worker restart) seeds the next chunk even inside MIN_INTERVAL and
    far below the 80k gate — for pinned and organic accounts alike. Data
    NEWER than the version is organic growth and waits for the gates."""
    now = datetime.utcnow()
    for pinned in (True, False):
        u = _user(profile_force_batch=pinned)
        prev = _prev_profile(u, datetime(2026, 5, 1), gen_type="iterative",
                             rendered_at=now - timedelta(minutes=45))
        prev.created_at = now - timedelta(minutes=40)   # inside MIN_INTERVAL
        db.session.commit()
        assert pb._should_seed(u) is False               # nothing beyond the cutoff
        node = _seed_node(u, 3000)
        node.created_at = now - timedelta(minutes=50)    # after the cutoff, before the version
        db.session.commit()
        assert pb._should_seed(u) is True                # 3k units, 40 min old: continues anyway
        node.created_at = now - timedelta(minutes=35)    # after the version: organic growth
        db.session.commit()
        assert pb._should_seed(u) is False               # inside MIN_INTERVAL, below 80k


def test_small_tail_is_chunked_for_pinned_accounts(app, monkeypatch):
    """The unread tail behind "reads as 2025": a pinned account's 6k-unit
    remainder gets its own chunk instead of waiting for data that never
    comes."""
    u = _user(profile_force_batch=True)
    _prev_profile(u, datetime(2026, 5, 1), source_tokens=70000, gen_type="iterative")
    db.session.commit()
    _remaining(monkeypatch, 6000)
    monkeypatch.setattr(pb._exports, "build_user_export_content", MagicMock(
        return_value=_chunk("TAIL", units=6000)))
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T {new_data}")
    req = pb._build_next_profile_request(u)
    assert req is not None and req["meta"]["kind"] == "chunk"
    assert req["meta"]["chunk_units"] == 6000


def test_should_continue_chain_uses_created_at_not_updated_at(app):
    """Imported tweets have updated_at = import time but created_at = tweet
    date; the continue rule keys on created_at on both sides — against
    the cutoff and against the version."""
    u = _user()
    db.session.flush()
    for day, tokens in ((1, 100), (10, 200), (20, 400)):
        n = Node(user_id=u.id, human_owner_id=u.id, privacy_level="private",
                 ai_usage="chat", token_count=tokens,
                 created_at=datetime(2026, 1, day), updated_at=datetime(2026, 3, 1))
        n.set_content("x")
        db.session.add(n)
    db.session.commit()

    def version(cutoff, created):
        p = _prev_profile(u, cutoff, rendered_at=created)
        p.created_at = created
        db.session.flush()
        return p

    rule = pb._exports.should_continue_chain
    assert rule(u, version(datetime(2026, 1, 5), datetime(2026, 1, 25))) is True
    assert rule(u, version(datetime(2026, 1, 25), datetime(2026, 1, 26))) is False  # nothing beyond the cutoff
    assert rule(u, version(datetime(2026, 1, 15), datetime(2026, 1, 18))) is False  # Jan 20 is newer than the version
    assert rule(u, version(None, datetime(2026, 1, 25))) is False               # no cutoff: nothing to continue


def test_legacy_versions_continue_only_on_pinned_accounts(app):
    """A version saved before render times existed: an organic account's
    leftover waits for its next gate-triggered update (no catch-up burst
    on deploy); a pinned account continues from the save time, as the old
    special case did."""
    now = datetime.utcnow()
    for pinned, expected in ((False, False), (True, True)):
        u = _user(profile_force_batch=pinned)
        prev = _prev_profile(u, datetime(2026, 5, 1), gen_type="iterative")   # no render time
        prev.created_at = now - timedelta(hours=2)
        node = _seed_node(u, 3000)
        node.created_at = now - timedelta(hours=3)                            # beyond the cutoff, before the save
        db.session.commit()
        assert pb._exports.should_continue_chain(u, prev) is expected


def test_apply_result_legacy_item_takes_its_submission_time_as_render_time(app, monkeypatch):
    """A chunk in flight across the deploy carries no rendered_at; it was
    rendered right before submission, so the saved version gets the
    job's submitted_at and a pre-fill chain in progress keeps going."""
    u = _user(profile_force_batch=True)
    db.session.commit()
    submitted = datetime.utcnow() - timedelta(hours=1)
    monkeypatch.setattr(pb._exports, "build_user_export_content", MagicMock(return_value=None))
    item = {"custom_id": "x", "user_id": u.id, "kind": "chunk",
            "prev_profile_id": None, "generation_type": "iterative",
            "prev_cumulative": 0, "origin_stats": None,
            "source_data_cutoff": "2026-06-01T00:00:00", "model_id": "test-model",
            "prompt_tokens_est": 1000}
    result = {"content": "P", "input_tokens": 100, "output_tokens": 5, "total_tokens": 105}
    pb._apply_result(u, item, result, submitted)
    assert UserProfile.query.filter_by(user_id=u.id).one().source_rendered_at == submitted



def test_provisional_first_build_is_rebuilt_from_scratch_at_the_organic_gate(app):
    """A generated profile covering under a full chunk of data (an early
    signup's first build) is provisional: when the organic gate trips, the
    seeder requests a from-scratch build instead of an update. Not on the
    continue rule (a chain in progress), not for a profile that already
    covers a full chunk. A version the user wrote follows the same rule
    (voice review, 2026-10-20, #183): a first profile written by hand
    covers no data and takes the ladder; an edit of a full-chunk version
    carries its coverage and is updated."""
    ex = pb._exports
    now = datetime.utcnow()

    def account(source_tokens, generated_by="test-model", pinned=False):
        u = _user(profile_force_batch=pinned)
        tip = _prev_profile(u, datetime(2026, 5, 1), source_tokens=source_tokens,
                            gen_type="iterative", rendered_at=now - timedelta(days=2))
        tip.generated_by = generated_by
        tip.created_at = now - timedelta(days=2)
        db.session.commit()
        return u, tip

    def organic(user, units):
        """Written after the tip's render: growth, not an unfinished chain."""
        n = _seed_node(user, units)
        n.created_at = now - timedelta(days=1)
        db.session.commit()

    # 10k-unit profile + 85k organic units → seed AND flag a rebuild.
    u, tip = account(10_000)
    organic(u, 85_000)
    assert ex.profile_is_provisional(tip) is True
    assert pb._should_seed(u) is True
    assert User.query.get(u.id).profile_needs_full_regen is True

    # A full-chunk profile is a base worth updating.
    v, tipv = account(90_000)
    organic(v, 85_000)
    assert ex.profile_is_provisional(tipv) is False
    assert pb._should_seed(v) is True
    assert User.query.get(v.id).profile_needs_full_regen is False

    # A first profile written by hand covers no data: the ladder decides,
    # as for a generated provisional profile (#183, S1).
    w, tipw = account(0, generated_by="user")
    organic(w, 85_000)
    assert ex.profile_is_provisional(tipw) is True
    assert pb._should_seed(w) is True
    assert User.query.get(w.id).profile_needs_full_regen is True

    # The user's edit of a full-chunk version carries its coverage.
    e, tipe = account(90_000, generated_by="user")
    organic(e, 85_000)
    assert ex.profile_is_provisional(tipe) is False
    assert pb._should_seed(e) is True
    assert User.query.get(e.id).profile_needs_full_regen is False

    # A chain in progress (data older than the render) continues; the
    # provisional tip is not a reason to start over.
    x, tipx = account(10_000, pinned=True)
    older = _seed_node(x, 3_000)
    older.created_at = now - timedelta(days=3)
    db.session.commit()
    assert pb._should_seed(x) is True
    assert User.query.get(x.id).profile_needs_full_regen is False


def test_provisional_ladder_drives_first_builds_and_rebuilds(app):
    """No profile, or a provisional one: the seeder fires a from-scratch
    build each time the account's total units cross the next ladder step
    (5k, 10k, 15k, 25k, 50k, then T); between steps nothing happens."""
    ex = pb._exports
    now = datetime.utcnow()

    def write(user, units):
        n = _seed_node(user, units)
        n.created_at = now - timedelta(days=1)
        db.session.commit()

    # A new signup: nothing at 4k, the first build at 5k.
    u = _user()
    db.session.commit()
    write(u, 4_000)
    assert pb._should_seed(u) is False
    write(u, 1_000)
    assert pb._should_seed(u) is True
    assert User.query.get(u.id).profile_needs_full_regen is True
    assert ex.provisional_build_due(u, None) == (True, 5_000, 5_000)

    # A provisional profile covering 7k: the next step is 10k.
    v = _user()
    tip = _prev_profile(v, datetime(2026, 5, 1), source_tokens=7_000,
                        gen_type="initial", rendered_at=now - timedelta(days=2))
    tip.created_at = now - timedelta(days=2)
    write(v, 9_000)
    assert pb._should_seed(v) is False
    assert ex.provisional_build_due(v, tip) == (False, 9_000, 10_000)
    write(v, 1_000)
    assert pb._should_seed(v) is True
    assert User.query.get(v.id).profile_needs_full_regen is True   # from scratch, unchained

    # Covering 60k: the next build is the first full one at T.
    w = _user()
    tipw = _prev_profile(w, datetime(2026, 5, 1), source_tokens=60_000,
                         gen_type="initial", rendered_at=now - timedelta(days=2))
    tipw.created_at = now - timedelta(days=2)
    write(w, 89_000)
    assert pb._should_seed(w) is False
    write(w, 1_000)
    assert pb._should_seed(w) is True


def test_seed_build_failure_is_recorded_on_the_user_and_cleared_on_success(app, monkeypatch):
    """A request-build failure never reaches the provider, so nothing
    counted it: the admin panel showed the account as waiting on
    activation while prod's LLM_NAME was a typo for five days
    (2026-09-15). The seeder now records the exception on the row (and
    logs at ERROR for Sentry), and clears it once a request builds."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    u.approved = False
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt", lambda *a, **k: "G {user_export}")
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: {k: f"b-{k}" for k in reqs})
    # The incident's shape: LLM_NAME set to the API id, not a config key.
    # (An unknown preferred_model no longer fails: it is ignored in favour
    # of LLM_NAME, llm_nodes.default_model_for.)
    u.preferred_model = None
    db.session.commit()
    monkeypatch.setitem(app.config, "DEFAULT_LLM_MODEL", "claude-opus-4-6")

    assert pb._seed_profile_batches(users=[u]) == 0
    fresh = User.query.get(u.id)
    assert fresh.profile_seed_error == "ValueError: Unsupported model: claude-opus-4-6"
    assert fresh.profile_batch_pending is False
    assert fresh.profile_batch_attempts == 0  # not a provider failure
    assert fresh.profile_needs_full_regen is True  # the request stands

    monkeypatch.setitem(app.config, "DEFAULT_LLM_MODEL", "test-model")
    assert pb._seed_profile_batches(users=[fresh]) == 1
    fresh = User.query.get(u.id)
    assert fresh.profile_seed_error is None
    assert fresh.profile_batch_pending is True


# ── #346: account setting and per-row ai_usage ─────────────────────────────

def test_seed_skips_account_opted_out_of_ai(app, monkeypatch):
    """The immediate seed (admin Build profile, pre-fill, import hand-off)
    passes users in directly, bypassing profile_eligible_query."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True,
              default_ai_usage="none")
    db.session.commit()
    _remaining(monkeypatch, 90000)
    export = MagicMock(return_value=_chunk("DATA"))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    assert pb._seed_profile_batches(users=[u]) == 0
    export.assert_not_called()
    submit.assert_not_called()


def test_next_step_not_built_after_account_opts_out(app, monkeypatch):
    """The poller advances a chain through the same builder: a chain
    started while AI was allowed stops once the account is set to none."""
    u = _user(default_ai_usage="none")
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 90000)
    export = MagicMock(return_value=_chunk())
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)

    assert pb._build_next_profile_request(u) is None
    export.assert_not_called()


def test_only_version_none_means_build_from_writing(app, monkeypatch):
    """A profile written by hand while the account was 'none' stays
    'none' after the account switches back. With no AI-readable version
    to fall back to, the next build starts from the writing."""
    u = _user()
    hand = _prev_profile(u, None, source_tokens=0, gen_type="initial")
    hand.ai_usage = "none"
    hand.generated_by = "user"
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk()))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")

    req = pb._build_next_profile_request(u)

    assert req["meta"]["prev_profile_id"] is None
    assert req["meta"]["generation_type"] in ("initial", "iterative")
    text = req["request"]["messages"][0]["content"][0]["text"]
    assert "PREVIOUS PROFILE" not in text and "NEW DATA" in text
    assert pb._exports.profile_update_base(u.id) is None


def test_sync_trigger_skips_account_opted_out_of_ai(app, monkeypatch):
    u = _user(default_ai_usage="none")
    db.session.commit()
    dispatch = MagicMock()
    monkeypatch.setattr(pb._exports, "update_user_profile", dispatch)

    assert pb._exports.maybe_trigger_profile_update(u.id) is None
    assert pb._exports.maybe_trigger_incremental_profile_update(u) is None
    dispatch.delay.assert_not_called()


def test_none_tip_falls_back_to_newest_readable_version(app, monkeypatch):
    """A 'none' tip (hand-written under 'none', or a batch step collected
    after the switch) is skipped: the chain continues from the version
    before it instead of rebuilding the whole account."""
    u = _user()
    ok = _prev_profile(u, datetime(2026, 5, 1))
    tip = _prev_profile(u, datetime(2026, 5, 2))
    tip.ai_usage = "none"
    tip.set_content("SECRET TIP")
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk()))
    monkeypatch.setattr(pb._exports, "build_update_template", lambda uid: (
        "T {existing_profile}|{new_data}|{source_tokens_past}"
        "|{source_tokens_new}|{ratio_percent}"))

    assert pb._exports.profile_update_base(u.id).id == ok.id
    req = pb._build_next_profile_request(u)

    assert req["meta"]["generation_type"] == "update"
    assert req["meta"]["prev_profile_id"] == ok.id
    text = req["request"]["messages"][0]["content"][0]["text"]
    assert "PREVIOUS PROFILE" in text and "SECRET TIP" not in text


def test_sync_task_rechecks_base_when_it_runs(app):
    u = _user()
    ok = _prev_profile(u, datetime(2026, 5, 1))
    blocked = _prev_profile(u, datetime(2026, 5, 2))
    blocked.ai_usage = "none"
    db.session.commit()

    assert pb._exports.ai_readable_base_id(u.id, ok.id) == ok.id
    # Marked 'none' after dispatch: the newest readable version instead.
    assert pb._exports.ai_readable_base_id(u.id, blocked.id) == ok.id
    assert pb._exports.ai_readable_base_id(u.id, None) is None
    ok.ai_usage = "none"
    db.session.commit()
    assert pb._exports.ai_readable_base_id(u.id, blocked.id) is None


def test_integration_leaves_out_none_versions(app, monkeypatch):
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "INTEGRATE {N_MONTHS}")
    u = _user()
    root = _prev_profile(u, datetime(2026, 3, 1), gen_type="iterative")
    mid = _prev_profile(u, datetime(2026, 4, 1))
    mid.parent_profile_id = root.id
    mid.ai_usage = "none"
    mid.set_content("SECRET MIDDLE VERSION")
    tip = _prev_profile(u, datetime(2026, 5, 1))
    tip.parent_profile_id = mid.id
    db.session.commit()

    messages, chain = pb._exports.build_integration_messages(u.id, tip.id)
    assert [p.id for p in chain] == [root.id, tip.id]
    assert all("SECRET MIDDLE VERSION" not in m["content"][0]["text"]
               for m in messages)

    # Fewer than two AI-readable versions: nothing to integrate.
    tip.ai_usage = "none"
    db.session.commit()
    assert pb._exports.build_integration_messages(u.id, tip.id) == (None, None)


# ── #368: an empty result cut off at the output limit ────────────────────

def test_poll_empty_truncated_chunk_saves_nothing_and_counts_attempt(
        app, monkeypatch):
    """A chunk cut off before any text must not become the chain tip (the
    base the next chunk builds on). Nothing is saved, no next step is
    submitted, the attempt counts as failed, the cost row is kept."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "", "truncated": True,
                             "input_tokens": 2000, "output_tokens": 32000}},
        {}, {}))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(user_id=u.id).all() == [prev]
    assert pb._exports.profile_update_base(u.id).id == prev.id
    u2 = User.query.get(u.id)
    assert u2.profile_batch_attempts == 1
    assert u2.profile_batch_pending is False
    submit.assert_not_called()
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    log = APICostLog.query.filter_by(user_id=u.id).one()
    assert log.request_type == "profile_batch"
    assert log.output_tokens == 32000


def test_poll_empty_truncated_integration_saves_nothing(app, monkeypatch):
    u = _user()
    tip = _prev_profile(u, datetime(2026, 6, 1))
    job, item = _integration_job(u, tip)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "  \n", "truncated": True,
                             "input_tokens": 100, "output_tokens": 32000}},
        {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))
    import backend.utils.notifications as notif
    notify = MagicMock()
    monkeypatch.setattr(notif, "notify_profile_ready", notify)

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(
        user_id=u.id, generation_type="integration").count() == 0
    assert User.query.get(u.id).profile_batch_attempts == 1
    notify.assert_not_called()
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


def test_apply_result_refuses_partial_truncated_chunk(app, monkeypatch):
    """A cut-off chunk WITH text is refused too: a profile stopped at the
    output limit is incomplete, and it would become the next base."""
    from backend.llm_providers import EmptyTruncatedOutputError
    from backend.utils.refusal_backoff import REFUSED_REF
    u = _user()
    db.session.commit()
    item = {"custom_id": "x", "user_id": u.id, "kind": "chunk",
            "prev_profile_id": None, "generation_type": "iterative",
            "prev_cumulative": 0, "origin_stats": None,
            "source_data_cutoff": "2026-06-01T00:00:00",
            "model_id": "test-model", "chunk_units": 1000}
    result = {"content": "PARTIAL PROFILE", "truncated": True,
              "input_tokens": 3000, "output_tokens": 32000}
    with pytest.raises(EmptyTruncatedOutputError):
        pb._apply_result(u, item, result,
                         datetime.utcnow() - timedelta(minutes=1))
    db.session.rollback()   # only what was committed counts
    assert UserProfile.query.filter_by(user_id=u.id).count() == 0
    log = APICostLog.query.filter_by(user_id=u.id).one()
    assert log.request_ref == REFUSED_REF


@pytest.mark.parametrize("text", ["", "I can't help with"])
def test_poll_refused_chunk_saves_nothing_and_counts_attempt(
        app, monkeypatch, text):
    """#470: a model refusal (no text, or partial text) is not a profile.
    Nothing is saved, the old tip stays, the attempt counts as failed and
    the cost row is marked refused for the backoff."""
    from backend.utils.refusal_backoff import REFUSED_REF
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": text, "refused": True,
                             "truncated": False,
                             "input_tokens": 2000, "output_tokens": 20}},
        {}, {}))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(user_id=u.id).all() == [prev]
    assert pb._exports.profile_update_base(u.id).id == prev.id
    u2 = User.query.get(u.id)
    assert u2.profile_batch_attempts == 1
    assert u2.profile_batch_pending is False
    submit.assert_not_called()
    assert APICostLog.query.filter_by(
        user_id=u.id).one().request_ref == REFUSED_REF


def test_poll_refused_integration_saves_nothing(app, monkeypatch):
    u = _user()
    tip = _prev_profile(u, datetime(2026, 6, 1))
    job, item = _integration_job(u, tip)
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "Sorry, no.", "refused": True,
                             "input_tokens": 100, "output_tokens": 5}},
        {}, {}))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(
        user_id=u.id, generation_type="integration").count() == 0
    assert User.query.get(u.id).profile_batch_attempts == 1


def _refusal(user, ago, request_type="profile_batch"):
    from backend.utils.refusal_backoff import REFUSED_REF
    db.session.add(APICostLog(
        user_id=user.id, model_id="test-model", request_type=request_type,
        request_ref=REFUSED_REF, input_tokens=1, output_tokens=1,
        cost_microdollars=0, created_at=datetime.utcnow() - ago))
    db.session.commit()


def test_should_seed_backs_off_after_a_refusal_even_with_regen_flag(app):
    """#368: a refused chunk leaves every gate open (here the regen flag
    of a from-scratch build). The backoff holds the seeder for 1 h after
    the first refusal, then lets it through."""
    u = _user(profile_needs_full_regen=True)
    db.session.commit()
    assert pb._should_seed(u) is True
    _refusal(u, timedelta(minutes=30))
    assert pb._should_seed(u) is False
    # The same refusal, older than the 1 h wait: seeding resumes.
    APICostLog.query.filter_by(user_id=u.id).update(
        {"created_at": datetime.utcnow() - timedelta(hours=1, minutes=1)})
    db.session.commit()
    assert pb._should_seed(u) is True


def test_pinned_account_stops_after_two_refusals(app, monkeypatch):
    """A force-batch account is never stopped by MAX_BATCH_ATTEMPTS; the
    refusal backoff stops it: after the second refusal in a row the
    seeder never seeds it again, however long ago that was. An import's
    seed (ignore_backoff) still runs it."""
    u = _user(profile_force_batch=True, profile_needs_full_regen=True,
              profile_batch_attempts=pb.MAX_BATCH_ATTEMPTS + 5)
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))
    for days in (30, 29):
        _refusal(u, timedelta(days=days))
    assert pb._seed_profile_batches(users=[u]) == 0
    assert submitted == []
    # The import hand-off skips the stop.
    assert pb._seed_profile_batches(users=[u], ignore_backoff=True) == 1


def test_saved_version_ends_the_refusal_streak(app):
    """Only refusals newer than the newest saved version count."""
    u = _user(profile_needs_full_regen=True)
    db.session.commit()
    for minutes in (50, 40, 30):
        _refusal(u, timedelta(minutes=minutes))
    assert pb._should_seed(u) is False
    _prev_profile(u, datetime(2026, 6, 1))   # created now, after them
    db.session.commit()
    assert pb._should_seed(u) is True


def test_should_seed_ignore_backoff_only_skips_the_backoff(app):
    """ignore_backoff (import hand-off, admin force) skips the wait and the
    stop, not the other gates: an account with nothing to build stays
    unseeded."""
    u = _user()
    db.session.commit()
    _refusal(u, timedelta(minutes=30))
    _refusal(u, timedelta(minutes=20))
    assert pb._should_seed(u) is False
    assert pb._should_seed(u, ignore_backoff=True) is False   # no data
    u.profile_needs_full_regen = True
    db.session.commit()
    assert pb._should_seed(u) is False
    assert pb._should_seed(u, ignore_backoff=True) is True


def test_seeder_builds_the_integration_alone_after_a_refused_one(
        app, monkeypatch):
    """#368: the run's integration was refused, so the chain tip is a chunk
    with no integration on top. After the 1 h wait the seeder submits the
    integration alone — not a chunk over the organic growth since the
    render — and after a second refusal it stops."""
    u = _user()
    app.config["PROFILE_USE_BATCH"] = True
    db.session.commit()
    root = UserProfile(user_id=u.id, generated_by="test-model", tokens_used=0,
                       generation_type="iterative", source_tokens_used=200000,
                       source_data_cutoff=datetime(2026, 1, 1),
                       created_at=datetime.utcnow() - timedelta(days=1))
    root.set_content("ROOT")
    db.session.add(root)
    db.session.commit()
    tip = UserProfile(user_id=u.id, generated_by="test-model", tokens_used=0,
                      generation_type="iterative", source_tokens_used=400000,
                      source_data_cutoff=datetime(2026, 6, 1),
                      parent_profile_id=root.id,
                      created_at=datetime.utcnow() - timedelta(hours=3))
    tip.set_content("TIP")
    db.session.add(tip)
    db.session.commit()
    # Organic growth after the tip's cutoff exists; it must not be chunked.
    _remaining(monkeypatch, 5000)
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))

    _refusal(u, timedelta(minutes=30))
    assert pb._seed_profile_batches(users=[u]) == 0

    APICostLog.query.filter_by(user_id=u.id).update(
        {"created_at": datetime.utcnow() - timedelta(hours=2)})
    db.session.commit()
    assert pb._seed_profile_batches(users=[u]) == 1
    (reqs,) = submitted
    (req,) = next(iter(reqs.values()))
    assert req["custom_id"] == f"profile_{u.id}_{tip.id}_integration"

    u.profile_batch_pending = False
    _refusal(u, timedelta(minutes=1))
    assert pb._should_seed(u) is False


# ── #183: an edit leaves the seed gates as they were ──────────────────

def test_183_edit_of_an_integration_leaves_the_seed_gates_as_they_were(app):
    """A pre-filled (pinned) account edits its newest version, an
    integration. The user's version carries the integration's coverage,
    including the render time of the chain tip the integration merged, so
    the seeder decides as it did before the edit: writing newer than that
    render waits for the gates, and an unfinished chain still continues.
    With the integration's own empty render time, the continue rule
    measured from the time of the edit and seeded an extra update after
    every edit. A tip saved before render times existed falls back to its
    save time on a pinned account, and the edit carries that too."""
    from backend.utils.profile_versions import coverage_of
    now = datetime.utcnow()

    def account(unread_written_at, rendered=True):
        u = _user(profile_force_batch=True)
        tip = _prev_profile(
            u, datetime(2026, 5, 1), source_tokens=100_000,
            gen_type="iterative",
            rendered_at=(now - timedelta(days=2, minutes=5)
                         if rendered else None))
        tip.created_at = now - timedelta(days=2)
        integration = _prev_profile(u, datetime(2026, 5, 1),
                                    source_tokens=100_000,
                                    gen_type="integration")
        integration.parent_profile_id = tip.id
        integration.created_at = now - timedelta(days=2) + timedelta(minutes=1)
        node = _seed_node(u, 3000)
        node.created_at = unread_written_at
        db.session.commit()
        return u, tip, integration

    def edit(u, integration):
        e = UserProfile(user_id=u.id, generated_by="user", tokens_used=0,
                        ai_usage="chat", parent_profile_id=integration.id,
                        **coverage_of(u, integration))
        e.set_content("edited")
        db.session.add(e)
        db.session.commit()
        return e

    # Writing after the tip's render: growth, which waits for the 80k gate.
    u, tip, integration = account(now - timedelta(days=1))
    assert pb._should_seed(u) is False
    e = edit(u, integration)
    assert e.source_rendered_at == tip.source_rendered_at
    assert pb._exports.profile_update_base(u.id).id == e.id
    assert pb._should_seed(u) is False

    # Writing older than the tip's render: an unfinished chain continues.
    u, tip, integration = account(now - timedelta(days=3))
    assert pb._should_seed(u) is True
    edit(u, integration)
    assert pb._should_seed(u) is True

    # A tip from before render times: its save time is the boundary.
    u, tip, integration = account(now - timedelta(days=1), rendered=False)
    assert pb._should_seed(u) is False
    e = edit(u, integration)
    assert e.source_rendered_at == tip.created_at
    assert pb._should_seed(u) is False


def _user_edit(user, version, content="MY CORRECTION"):
    """The row PUT /profile/<id> saves: a user version on top of the one
    it changed, with that version's coverage (routes/profile.py)."""
    from backend.utils.profile_versions import coverage_of
    e = UserProfile(user_id=user.id, generated_by="user", tokens_used=0,
                    ai_usage="chat", parent_profile_id=version.id,
                    **coverage_of(user, version))
    e.set_content(content)
    db.session.add(e)
    db.session.commit()
    return e


def test_183_batch_update_builds_on_the_users_version(app, monkeypatch):
    """The batch step after an edit builds on it: the edit is the step's
    previous profile, and the model is told it is the user's with the
    note the sync loop uses (main sent it bare on the batch path)."""
    u = _user()
    tip = _prev_profile(u, datetime(2026, 5, 1), gen_type="iterative")
    tip.created_at = datetime.utcnow() - timedelta(days=2)
    integration = _prev_profile(u, datetime(2026, 5, 1),
                                gen_type="integration")
    integration.parent_profile_id = tip.id
    integration.created_at = datetime.utcnow() - timedelta(days=1)
    db.session.commit()
    edit = _user_edit(u, integration)
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk()))
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T <<{existing_profile}>> {new_data}")

    req = pb._build_next_profile_request(u)

    assert req["meta"]["prev_profile_id"] == edit.id
    assert req["meta"]["generation_type"] == "update"
    text = req["request"]["messages"][0]["content"][0]["text"]
    note = pb._exports.USER_WRITTEN_PROFILE_NOTE
    assert text.startswith(f"T <<{note}\n\nMY CORRECTION>> ")
    # The same {existing_profile} as the sync loop's.
    assert pb._exports.update_base_content(edit) == f"{note}\n\nMY CORRECTION"


def test_183_batch_update_from_a_generated_base_has_no_note(app, monkeypatch):
    u = _user()
    _prev_profile(u, datetime(2026, 5, 1))
    db.session.commit()
    _remaining(monkeypatch, 90000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk()))
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T <<{existing_profile}>> {new_data}")

    req = pb._build_next_profile_request(u)

    text = req["request"]["messages"][0]["content"][0]["text"]
    assert text.startswith("T <<PREVIOUS PROFILE>> ")


def test_183_batch_chunk_saved_after_an_edit_saves_nothing(app):
    """The user edits while a chunk is in the batch. The collected result
    saves nothing (its cost is logged) and the chain does not advance: the
    edit stays the newest version, and the seeder's gates start the next
    run from it."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    prev.created_at = datetime.utcnow() - timedelta(days=1)
    db.session.commit()
    job, item = _chunk_job(u, prev)
    edit = _user_edit(u, prev)

    nxt = pb._apply_result(u, item, {"content": "NEVER SAW THE EDIT",
                                     "input_tokens": 2000,
                                     "output_tokens": 500},
                           job.submitted_at)

    assert nxt is None
    assert UserProfile.query.filter_by(
        user_id=u.id, generation_type="update",
        parent_profile_id=prev.id).count() == 0
    assert pb._exports.profile_update_base(u.id).id == edit.id
    log = APICostLog.query.filter_by(user_id=u.id).one()
    assert log.request_type == "profile_batch"


def test_183_batch_integration_after_an_edit_saves_nothing(app):
    u = _user()
    tip = _prev_profile(u, datetime(2026, 6, 1), gen_type="iterative")
    tip.created_at = datetime.utcnow() - timedelta(days=1)
    db.session.commit()
    job, item = _integration_job(u, tip)
    edit = _user_edit(u, tip)

    nxt = pb._apply_result(u, item, {"content": "NEVER SAW THE EDIT",
                                     "input_tokens": 2000,
                                     "output_tokens": 500},
                           job.submitted_at)

    assert nxt is None
    assert UserProfile.query.filter_by(
        user_id=u.id, generation_type="integration").count() == 0
    newest = (UserProfile.query.filter_by(user_id=u.id)
              .order_by(UserProfile.created_at.desc()).first())
    assert newest.id == edit.id
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


# ── #183: a rebuild merges the user's version (option 2, batch path) ────

MAY183, JUN183 = datetime(2026, 5, 1), datetime(2026, 6, 1)


def _windows183(monkeypatch, remaining, windows):
    """Pin the remainder and the window per cutoff, and short templates."""
    monkeypatch.setattr(pb._exports, "count_remaining_units",
                        lambda uid, cutoff=None: remaining.get(cutoff, 0))
    monkeypatch.setattr(
        pb._exports, "build_user_export_content",
        lambda user, max_tokens=None, **kw: windows.get(kw.get("created_after")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda name, user_id=None: f"<{name}> {{user_export}}")
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "UPDATE <<{existing_profile}>> {new_data}")


def _texts183(req):
    return [m["content"][0]["text"] for m in req["request"]["messages"]]


def _run_steps(u, monkeypatch, first, outputs):
    """Apply each request with a stand-in result until the run ends.
    Returns the requests in order."""
    import backend.utils.notifications as notif
    monkeypatch.setattr(notif, "notify_profile_ready", lambda uid: None)
    steps, req = [], first
    while req is not None:
        steps.append(req)
        result = {"content": outputs[req["meta"]["kind"]],
                  "input_tokens": 10, "output_tokens": 5}
        req = pb._apply_result(u, req["meta"], result,
                               datetime.utcnow() - timedelta(seconds=1))
        db.session.commit()
    return steps


def test_183_batch_full_rebuild_merges_the_users_version(app, monkeypatch):
    """The batch path makes the sync loop's choices: the 2019 window is read
    without the edit; after the window that reaches May, a merge request
    carries the rebuilt version and the user's version with main's note;
    the integration merges the chain with the merge in it."""
    _wide_window(app)
    u = _user()
    tip = _prev_profile(u, MAY183, source_tokens=100_000, gen_type="iterative")
    tip.created_at = datetime.utcnow() - timedelta(days=3)
    integration = _prev_profile(u, MAY183, source_tokens=100_000,
                                gen_type="integration")
    integration.parent_profile_id = tip.id
    integration.created_at = datetime.utcnow() - timedelta(days=2)
    db.session.commit()
    edit = _user_edit(u, integration, "MY CORRECTION")
    u.profile_needs_full_regen = True
    db.session.commit()
    y2019, spring = datetime(2019, 12, 1), datetime(2026, 5, 15)
    _windows183(monkeypatch, {None: 180_000, y2019: 90_000, spring: 0}, {
        None: _chunk("2019 ARCHIVE", latest=y2019),
        y2019: _chunk("SPRING WRITING", latest=spring)})
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda user, profile: True)

    steps = _run_steps(u, monkeypatch, pb._build_next_profile_request(u), {
        "chunk": "REBUILT", "merge": "MERGED", "integration": "FINAL"})

    assert [s["meta"]["kind"] for s in steps] == [
        "chunk", "chunk", "merge", "integration"]
    assert "MY CORRECTION" not in "".join(_texts183(steps[0]))
    merge_req = steps[2]
    assert merge_req["meta"]["merged_profile_id"] == edit.id
    assert CUSTOM_ID_RE.match(merge_req["request"]["custom_id"])
    texts = _texts183(merge_req)
    written = edit.created_at.strftime("%Y-%m-%d")
    assert texts[1] == ("Profile No. 2\n- Covers all the writing from the "
                        "start to 2026-05-01\n"
                        f"- Written by the user on {written}\n\n"
                        f"{pb._exports.USER_WRITTEN_PROFILE_NOTE}\n\n"
                        "MY CORRECTION")
    merge = UserProfile.query.filter_by(merged_profile_id=edit.id).one()
    assert merge.parent_profile_id == merge_req["meta"]["prev_profile_id"]
    assert len(_texts183(steps[3])) == 4           # 2 chunks, the merge, prompt
    assert User.query.get(u.id).profile_pending_merge_id is None
    final = UserProfile.query.filter_by(user_id=u.id).order_by(
        UserProfile.created_at.desc()).first()
    assert final.generation_type == "integration"
    assert final.parent_profile_id == merge.id


def test_183_batch_main_era_hand_written_profile_is_merged(app, monkeypatch):
    """Review finding 2 on the batch path: a profile written with POST on
    main (no parent, no cutoff, 0 units) on a 6k-unit account. After
    deploy the seeder starts the ladder's from-scratch build (S1); the
    build ends with a merge of the user's profile, which is the account's
    newest version. A single chunk merged with it needs no integration."""
    _wide_window(app)
    u = _user()
    own = UserProfile(user_id=u.id, generated_by="user", tokens_used=0,
                      generation_type="initial", source_tokens_used=0,
                      source_data_cutoff=None,
                      created_at=datetime.utcnow() - timedelta(days=30))
    own.set_content("ABOUT ME, IN MY WORDS")
    db.session.add(own)
    node = _seed_node(u, 6_000)
    node.created_at = datetime.utcnow() - timedelta(days=40)
    db.session.commit()

    assert pb._should_seed(u) is True
    assert User.query.get(u.id).profile_needs_full_regen is True
    latest = node.created_at
    _windows183(monkeypatch, {None: 6_000, latest: 0},
                {None: _chunk("EARLY WRITING", units=6_000, latest=latest)})

    steps = _run_steps(u, monkeypatch, pb._build_next_profile_request(u), {
        "chunk": "BUILT", "merge": "BUILT, WITH MY WORDS",
        "integration": "UNUSED"})

    assert [s["meta"]["kind"] for s in steps] == ["chunk", "merge"]
    assert "ABOUT ME" not in "".join(_texts183(steps[0]))
    assert _texts183(steps[1])[1].endswith("ABOUT ME, IN MY WORDS")
    newest = UserProfile.query.filter_by(user_id=u.id).order_by(
        UserProfile.created_at.desc()).first()
    assert newest.merged_profile_id == own.id
    assert newest.generation_type == "initial"
    assert "BUILT, WITH MY WORDS" in newest.get_content()


def test_183_batch_edit_while_the_first_chunk_is_in_the_batch_is_merged(
        app, monkeypatch):
    """Review finding 1, batch path: the user saves a newer edit while a
    from-scratch chunk 1 is in the batch; the route drops the pending merge
    of the older edit. Collecting chunk 1 plans the merge again, so the
    newer edit is merged at its date."""
    _wide_window(app)
    u = _user()
    tip = _prev_profile(u, MAY183, source_tokens=100_000, gen_type="iterative")
    tip.created_at = datetime.utcnow() - timedelta(days=3)
    integration = _prev_profile(u, MAY183, source_tokens=100_000,
                                gen_type="integration")
    integration.parent_profile_id = tip.id
    integration.created_at = datetime.utcnow() - timedelta(days=2)
    db.session.commit()
    first = _user_edit(u, integration, "FIRST EDIT")
    first.created_at = datetime.utcnow() - timedelta(days=1)
    u.profile_needs_full_regen = True
    db.session.commit()
    y2019, spring = datetime(2019, 12, 1), datetime(2026, 5, 15)
    _windows183(monkeypatch, {None: 180_000, y2019: 90_000, spring: 0}, {
        None: _chunk("2019 ARCHIVE", latest=y2019),
        y2019: _chunk("SPRING WRITING", latest=spring)})
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda user, profile: True)
    req = pb._build_next_profile_request(u)
    db.session.commit()
    assert User.query.get(u.id).profile_pending_merge_id == first.id

    second = _user_edit(u, first, "SECOND EDIT")
    u.profile_pending_merge_id = None             # what the route does
    db.session.commit()
    steps = _run_steps(u, monkeypatch, req, {
        "chunk": "REBUILT", "merge": "MERGED", "integration": "FINAL"})

    assert [s["meta"]["kind"] for s in steps] == [
        "chunk", "chunk", "merge", "integration"]
    assert steps[2]["meta"]["merged_profile_id"] == second.id
    assert _texts183(steps[2])[1].endswith("SECOND EDIT")


def test_183_batch_merge_collected_after_none_keeps_the_pending_merge(
        app, monkeypatch):
    """Review finding 4, batch path: the merge result is collected after
    the account was set to 'none'. Nothing of it is saved (its cost is
    recorded), as the synchronous run and the window build's collector
    drop such a result, and the pending merge is kept, so the merge runs
    once the account allows AI again."""
    u = _user()
    base = _prev_profile(u, JUN183, gen_type="iterative")
    base.created_at = datetime.utcnow() - timedelta(hours=1)
    own = UserProfile(user_id=u.id, generated_by="user", tokens_used=0,
                      ai_usage="chat",
                      created_at=datetime.utcnow() - timedelta(days=2))
    own.set_content("MY EDIT")
    db.session.add(own)
    db.session.flush()
    u.profile_pending_merge_id = own.id
    u.default_ai_usage = "none"
    db.session.commit()
    item = {"custom_id": f"profile_{u.id}_{base.id}_merge", "user_id": u.id,
            "kind": "merge", "prev_profile_id": base.id,
            "merged_profile_id": own.id, "model_id": "test-model",
            "chunk_num": 2}

    nxt = pb._apply_result(u, item, {"content": "MERGED", "input_tokens": 10,
                                     "output_tokens": 5},
                           datetime.utcnow() - timedelta(seconds=5))

    assert nxt is None
    assert UserProfile.query.filter_by(merged_profile_id=own.id).count() == 0
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1
    assert User.query.get(u.id).profile_pending_merge_id == own.id
    u.default_ai_usage = "chat"
    db.session.commit()
    assert pb._exports.pending_merge_version(u).id == own.id


def test_183_batch_merge_after_an_edit_saves_nothing(app, monkeypatch):
    u = _user()
    base = _prev_profile(u, JUN183, gen_type="iterative")
    base.created_at = datetime.utcnow() - timedelta(days=1)
    own = UserProfile(user_id=u.id, generated_by="user", tokens_used=0,
                      created_at=datetime.utcnow() - timedelta(days=2))
    own.set_content("MY OLDER EDIT")
    db.session.add(own)
    db.session.commit()
    item = {"custom_id": f"profile_{u.id}_{base.id}_merge", "user_id": u.id,
            "kind": "merge", "prev_profile_id": base.id,
            "merged_profile_id": own.id, "model_id": "test-model"}
    submitted = datetime.utcnow()
    edit = _user_edit(u, base, "A NEWER EDIT")

    nxt = pb._apply_result(u, item, {"content": "MERGED",
                                     "input_tokens": 10, "output_tokens": 5},
                           submitted)

    assert nxt is None
    assert UserProfile.query.filter(
        UserProfile.merged_profile_id.isnot(None)).count() == 0
    assert pb._exports.profile_update_base(u.id).id == edit.id
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1


def test_421_batch_full_rebuild_merges_every_edit_at_its_date(
        app, monkeypatch):
    """#421 on the batch path: two edit rounds with an update between them.
    The rebuild merges the first edit after the window that reaches
    February and the second after the window that reaches May, one merge
    request each, oldest first, and integrates the chain with both."""
    _wide_window(app)
    u = _user()
    now = datetime.utcnow()
    feb = datetime(2026, 2, 1)

    def version(gen_type, cutoff, parent, age):
        p = _prev_profile(u, cutoff, source_tokens=100_000, gen_type=gen_type)
        p.parent_profile_id = parent.id if parent else None
        p.created_at = now - age
        db.session.commit()
        return p
    chunk = version("iterative", feb, None, timedelta(days=12))
    integration = version("integration", feb, chunk, timedelta(days=11))
    first = _user_edit(u, integration, "FIRST CORRECTION")
    first.created_at = now - timedelta(days=10)
    # The second edit starts from the integration's text: the first
    # correction in the update's wording.
    wording = "FIRST CORRECTION, AS THE UPDATE LEFT IT"
    update = version("update", MAY183, first, timedelta(days=5))
    integration2 = version("integration", MAY183, update, timedelta(days=4))
    for p in (update, integration2):
        p.set_content(wording)
    second = _user_edit(u, integration2, f"{wording}\nSECOND CORRECTION")
    second.created_at = now - timedelta(days=1)
    u.profile_needs_full_regen = True
    db.session.commit()
    y2019, march, spring = (datetime(2019, 12, 1), datetime(2026, 3, 1),
                            datetime(2026, 5, 15))
    _windows183(monkeypatch,
                {None: 270_000, y2019: 180_000, march: 90_000, spring: 0}, {
                    None: _chunk("2019 ARCHIVE", latest=y2019),
                    y2019: _chunk("WINTER WRITING", latest=march),
                    march: _chunk("SPRING WRITING", latest=spring)})
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda user, profile: True)

    steps = _run_steps(u, monkeypatch, pb._build_next_profile_request(u), {
        "chunk": "REBUILT", "merge": "MERGED", "integration": "FINAL"})

    assert [s["meta"]["kind"] for s in steps] == [
        "chunk", "chunk", "merge", "chunk", "merge", "integration"]
    assert [steps[2]["meta"]["merged_profile_id"],
            steps[4]["meta"]["merged_profile_id"]] == [first.id, second.id]
    note = pb._exports.USER_WRITTEN_PROFILE_NOTE
    written = first.created_at.strftime("%Y-%m-%d")
    assert _texts183(steps[2])[1] == (
        "Profile No. 2\n- Covers all the writing from the start to "
        f"2026-02-01\n- Written by the user on {written}\n\n"
        f"{note}\n\nFIRST CORRECTION")
    assert _texts183(steps[4])[1].endswith(
        f"{note}\n\n{wording}\nSECOND CORRECTION")
    assert len({s["request"]["custom_id"] for s in steps}) == len(steps)
    # 3 chunks, the 2 merges, the prompt.
    assert len(_texts183(steps[5])) == 6
    assert User.query.get(u.id).profile_pending_merge_id is None


# #421, option (c) (Peter, voice review 2026-11-10): an older round is
# merged only for the lines no newer round changed. Invented texts.
BASE421 = ("### SURFACE MAP\nLikes long walks.\nWRONG GUESS\n\n"
           "### SHADOW MAP\nAvoids crowds.")
CELLO421 = "Plays the cello on weekends."


def _two_rounds_421(u, first_text, update_text, second_text):
    """An old chain (a February chunk and its integration, BASE421), the
    first round, an update and its integration (``update_text``, May),
    and the second round, an edit of that integration. Marks a full
    rebuild. Returns (first, second)."""
    now = datetime.utcnow()

    def version(gen_type, cutoff, parent, age, text):
        p = _prev_profile(u, cutoff, source_tokens=100_000, gen_type=gen_type)
        p.parent_profile_id = parent.id if parent else None
        p.created_at = now - age
        p.set_content(text)
        db.session.commit()
        return p
    feb = datetime(2026, 2, 1)
    chunk = version("iterative", feb, None, timedelta(days=12), "FEBRUARY")
    integration = version("integration", feb, chunk, timedelta(days=11),
                          BASE421)
    first = _user_edit(u, integration, first_text)
    first.created_at = now - timedelta(days=10)
    update = version("update", MAY183, first, timedelta(days=5), update_text)
    integration2 = version("integration", MAY183, update, timedelta(days=4),
                           update_text)
    second = _user_edit(u, integration2, second_text)
    second.created_at = now - timedelta(days=1)
    u.profile_needs_full_regen = True
    db.session.commit()
    return first, second


def _rebuild_421(u, monkeypatch):
    y2019, march, spring = (datetime(2019, 12, 1), datetime(2026, 3, 1),
                            datetime(2026, 5, 15))
    _windows183(monkeypatch,
                {None: 270_000, y2019: 180_000, march: 90_000, spring: 0}, {
                    None: _chunk("2019 ARCHIVE", latest=y2019),
                    y2019: _chunk("WINTER WRITING", latest=march),
                    march: _chunk("SPRING WRITING", latest=spring)})
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda user, profile: True)
    return _run_steps(u, monkeypatch, pb._build_next_profile_request(u), {
        "chunk": "REBUILT", "merge": "MERGED", "integration": "FINAL"})


def test_421c_batch_merges_an_older_round_without_what_a_newer_deleted(
        app, monkeypatch):
    """Round 1 corrects WRONG GUESS and adds a sentence, the update keeps
    both, round 2 deletes the sentence: round 1's merge request carries
    the correction and not the sentence; round 2's carries round 2 whole."""
    _wide_window(app)
    u = _user()
    first_text = BASE421.replace("WRONG GUESS", "RIGHT GUESS") \
        + f"\n{CELLO421}"
    update_text = first_text.replace("RIGHT GUESS", "Right guess, reworded.")
    first, second = _two_rounds_421(u, first_text, update_text,
                                    update_text.replace(f"\n{CELLO421}", ""))

    steps = _rebuild_421(u, monkeypatch)

    assert [s["meta"]["kind"] for s in steps] == [
        "chunk", "chunk", "merge", "chunk", "merge", "integration"]
    assert [steps[2]["meta"]["merged_profile_id"],
            steps[4]["meta"]["merged_profile_id"]] == [first.id, second.id]
    note = pb._exports.USER_WRITTEN_PROFILE_NOTE
    assert _texts183(steps[2])[1].endswith(
        f"{note}\n\n### SURFACE MAP\nLikes long walks.\nRIGHT GUESS\n\n"
        "### SHADOW MAP\nAvoids crowds.")
    assert _texts183(steps[4])[1].endswith(
        f"{note}\n\n{second.get_content()}")
    assert all(CELLO421 not in "".join(_texts183(s)) for s in steps)
    assert User.query.get(u.id).profile_pending_merge_id is None


def test_421c_batch_an_older_round_with_nothing_left_sends_no_request(
        app, monkeypatch):
    _wide_window(app)
    u = _user()
    with_cello = f"{BASE421}\n{CELLO421}"
    first, second = _two_rounds_421(u, with_cello, with_cello, BASE421)

    steps = _rebuild_421(u, monkeypatch)

    assert [s["meta"]["kind"] for s in steps] == [
        "chunk", "chunk", "chunk", "merge", "integration"]
    assert steps[3]["meta"]["merged_profile_id"] == second.id
    assert UserProfile.query.filter_by(merged_profile_id=first.id).count() == 0
    assert User.query.get(u.id).profile_pending_merge_id is None


def test_profile_refusal_stop_is_reported_as_refused(app, monkeypatch):
    """#470: the second refusal stops the job and the report says
    "refused by the model", not "output cut off"."""
    from backend.llm_providers import EmptyTruncatedOutputError
    from backend.utils import refusal_backoff
    stops = []
    monkeypatch.setattr(refusal_backoff, "report_stop",
                        lambda *a, **k: stops.append(k))
    u = _user()
    db.session.commit()
    resp = {"content": "", "refused": True, "input_tokens": 1,
            "output_tokens": 1, "total_tokens": 2}
    for _ in range(2):
        with pytest.raises(EmptyTruncatedOutputError):
            pb._exports.refuse_truncated_profile(
                u, "test-model", resp, "chunk", batch=True)
    assert stops[-1]["cause"] == "refused by the model"


# ── per-user spend cap (Peter, 2026-10-20: the cap applies to batch jobs) ─

def _cap_harness(app, monkeypatch, limit):
    """Turn the per-user cap on at ``limit`` USD and stub its two side
    channels: the deferred check each cost row dispatches (a broker call)
    and the admin's block email (returned, to count the sends)."""
    import backend.utils.email as em
    app.config["PER_USER_MONTHLY_LIMIT_USD"] = limit
    monkeypatch.setattr("backend.tasks.spend_monitor.enforce_user_cap",
                        MagicMock())
    block_email = MagicMock()
    monkeypatch.setattr(em, "send_user_spend_block_email", block_email)
    return block_email


def _spent(user, usd, created_at=None):
    row = APICostLog(user_id=user.id, model_id="test-model",
                     request_type="llm",
                     cost_microdollars=int(round(usd * 1_000_000)))
    if created_at is not None:
        row.created_at = created_at
    db.session.add(row)
    db.session.commit()


def _last_month():
    from backend.utils.spend import month_start
    return month_start() - timedelta(days=1)


def _mid_rebuild(monkeypatch, user):
    """A user part-way through a multi-chunk rebuild: a chunk is in
    flight and, once it lands, more unread data remains, so without the
    cap the poller submits the next chunk."""
    prev = _prev_profile(user, datetime(2026, 5, 1), gen_type="iterative")
    item = {
        "custom_id": f"profile_{user.id}_{prev.id}_chunk",
        "user_id": user.id, "kind": "chunk", "prev_profile_id": prev.id,
        "generation_type": "iterative", "prev_cumulative": 1000,
        "source_data_cutoff": "2026-06-01T00:00:00",
        "rendered_at": datetime.utcnow().isoformat(),
        "model_id": "test-model", "chunk_units": 90000,
        "chunk_num": 2, "chunk_total": 5,
    }
    job = ProfileBatchJob(provider_key="anthropic", batch_id="b-cap",
                          status="pending", items=[item],
                          submitted_at=datetime.utcnow())
    db.session.add(job)
    user.profile_batch_pending = True
    db.session.commit()
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "CHUNK 2", "input_tokens": 100_000,
                             "output_tokens": 10_000}}, {}, {}))
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda u, p: True)
    _remaining(monkeypatch, 270_000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("CHUNK 3 DATA")))
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T {new_data}")
    submit = MagicMock(return_value={"anthropic": "b-next"})
    monkeypatch.setattr(pb, "batch_submit", submit)
    return prev, job, submit


def test_seed_skips_a_capped_users_rebuild_until_the_cap_resets(
        app, monkeypatch):
    """The import hand-off flags a from-scratch rebuild and seeds at once:
    a capped user gets no chunk, and the flag waits. Once the month rolls
    over (the block names last month, the spend is last month's), the
    same seed submits chunk 1."""
    block_email = _cap_harness(app, monkeypatch, limit=1.0)
    from backend.utils.spend import current_month
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    db.session.commit()
    _spent(u, 5.0)
    u.spend_blocked_month = current_month()
    db.session.commit()
    _remaining(monkeypatch, 14_000_000)
    export = MagicMock(return_value=_chunk("DATA"))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))

    assert pb._seed_profile_batches(users=[u]) == 0
    export.assert_not_called()
    assert submitted == []
    u = User.query.get(u.id)
    assert u.profile_needs_full_regen is True     # the rebuild still waits
    assert u.profile_batch_pending is False
    assert (u.profile_batch_attempts or 0) == 0   # not a failed attempt
    assert u.profile_cap_held is True

    # Next month: the stored block is stale and this month's spend is 0.
    APICostLog.query.filter_by(user_id=u.id).update(
        {"created_at": _last_month()})
    u.spend_blocked_month = current_month(_last_month())
    db.session.commit()
    assert pb._seed_profile_batches(users=[u]) == 1
    (reqs,) = submitted
    (req,) = next(iter(reqs.values()))
    assert req["custom_id"] == f"profile_{u.id}_0_chunk"
    assert User.query.get(u.id).profile_cap_held is False
    block_email.assert_not_called()


def test_capped_flag_alone_holds_the_seed_when_the_global_cap_is_off(
        app, monkeypatch):
    """A block the admin set through a per-user limit holds the batch
    seed even with PER_USER_MONTHLY_LIMIT_USD = 0, as it holds every
    other path that reads the flag."""
    from backend.utils.spend import current_month
    u = _user(profile_force_batch=True, profile_needs_full_regen=True,
              spend_blocked_month=current_month())
    db.session.commit()
    _remaining(monkeypatch, 90000)
    export = MagicMock(return_value=_chunk("DATA"))
    monkeypatch.setattr(pb._exports, "build_user_export_content", export)
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    assert pb._seed_profile_batches(users=[u]) == 0
    export.assert_not_called()
    submit.assert_not_called()


def test_rebuild_stops_after_the_step_that_crosses_the_cap(app, monkeypatch):
    """The step in flight is collected, saved and its cost logged; that
    cost takes the user over the cap, so they are blocked (admin emailed
    once) and the next chunk is not submitted. The chain is not counted
    as failed, and a pre-filled account gets no "complete" email. The
    hourly seeder then leaves the user alone."""
    import backend.utils.email as em
    from backend.utils.spend import current_month
    block_email = _cap_harness(app, monkeypatch, limit=1.0)
    prefill_sent = []
    monkeypatch.setattr(em, "send_admin_prefill_complete_notification",
                        lambda *a: prefill_sent.append(a))
    u = _user(profile_force_batch=True, prefilled_handle="alice_x")
    db.session.commit()
    _spent(u, 0.999999)                       # one microdollar of headroom
    prev, job, submit = _mid_rebuild(monkeypatch, u)

    pb._poll_profile_batches()

    saved = UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).one()
    assert saved.get_content().endswith("CHUNK 2")
    step_cost = APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").one()
    assert step_cost.cost_microdollars > 0
    u = User.query.get(u.id)
    assert u.spend_blocked_month == current_month()
    block_email.assert_called_once()
    submit.assert_not_called()
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert ProfileBatchJob.query.filter_by(status="pending").count() == 0
    assert u.profile_batch_pending is False
    assert u.profile_batch_attempts == 0
    assert u.profile_cap_held is True
    assert prefill_sent == []

    assert pb._seed_profile_batches(users=[u]) == 0
    submit.assert_not_called()
    block_email.assert_called_once()          # not re-sent


def test_own_limit_stops_the_rebuild_while_the_global_cap_is_off(
        app, monkeypatch):
    """Global limit 0 (the default). The admin sets one user's limit to
    $50 while they have spent $10, so they are not blocked. When a later
    chunk takes them over $50, the step is saved and its cost logged, the
    user is blocked and no next chunk is submitted, although no cost row
    schedules a check while the global limit is 0."""
    from backend.utils.spend import current_month, reconcile_user_spend_block
    block_email = _cap_harness(app, monkeypatch, limit=0)
    u = _user(profile_force_batch=True)
    db.session.commit()
    _spent(u, 10.0)
    u.monthly_spend_limit_usd = 50.0
    assert reconcile_user_spend_block(u, app.config)["blocked"] is False
    db.session.commit()
    _spent(u, 39.999999)                      # the rebuild's earlier chunks
    prev, job, submit = _mid_rebuild(monkeypatch, u)

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).count() == 1
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").count() == 1
    u = User.query.get(u.id)
    assert u.spend_blocked_month == current_month()
    block_email.assert_called_once()
    submit.assert_not_called()
    assert u.profile_batch_pending is False


def test_cap_check_costs_no_query_for_an_uncapped_user(app, monkeypatch):
    """The builder runs the check before every step. For a user with no
    limit (global 0, no own limit) it must not query: the user is already
    loaded. With an own limit it sums the month's spend."""
    from sqlalchemy import event
    _cap_harness(app, monkeypatch, limit=0)
    u = _user(profile_force_batch=True)
    db.session.commit()
    u.default_ai_usage   # loaded, as account_allows_ai leaves it in the builder
    statements = []

    def count(conn, cursor, statement, *a):
        statements.append(statement)

    event.listen(db.engine, "before_cursor_execute", count)
    try:
        assert pb._spend_capped(u) is False
        assert statements == []
        u.monthly_spend_limit_usd = 50.0
        assert pb._spend_capped(u) is False
        assert any("sum" in s.lower() for s in statements)
    finally:
        event.remove(db.engine, "before_cursor_execute", count)


@pytest.mark.parametrize("lift", ["next_month", "admin_raises_limit"])
def test_inactive_prefill_stopped_at_the_cap_resumes_from_its_tip(
        app, monkeypatch, lift):
    """A pre-filled account not yet activated is outside the hourly
    cohort (profile_eligible_query needs approved): its build started
    from an immediate seed. Stopped at the cap, it is resumed by the
    hourly seeder once the cap lifts, from the saved version, not from
    scratch. A deactivated account in the same state stays paused."""
    from backend.utils.spend import current_month, reconcile_user_spend_block
    _cap_harness(app, monkeypatch, limit=1.0)
    u = _user(profile_force_batch=True, prefilled_handle="alice_x")
    u.approved = False
    paused = _user(profile_force_batch=True, profile_cap_held=True,
                   deactivated_at=datetime.utcnow())
    paused.approved = False
    _prev_profile(paused, datetime(2026, 5, 1), gen_type="iterative")
    db.session.commit()
    _spent(u, 0.999999)
    prev, job, submit = _mid_rebuild(monkeypatch, u)

    pb._poll_profile_batches()
    tip = UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).one()
    assert User.query.get(u.id).profile_cap_held is True
    submit.assert_not_called()

    assert pb._seed_profile_batches() == 0     # hourly pass, still capped
    submit.assert_not_called()

    u = User.query.get(u.id)
    if lift == "next_month":
        APICostLog.query.filter_by(user_id=u.id).update(
            {"created_at": _last_month()})
        u.spend_blocked_month = current_month(_last_month())
    else:
        u.monthly_spend_limit_usd = 100.0
        assert reconcile_user_spend_block(u, app.config)["blocked"] is False
    db.session.commit()

    assert pb._seed_profile_batches() == 1     # hourly pass
    (req,) = submit.call_args.args[0]["anthropic"]
    assert req["custom_id"] == f"profile_{u.id}_{tip.id}_chunk"
    resumed = ProfileBatchJob.query.filter_by(batch_id="b-next").one()
    assert resumed.items[0]["prev_profile_id"] == tip.id
    u = User.query.get(u.id)
    assert u.profile_batch_pending is True
    assert u.profile_cap_held is False
    assert User.query.get(paused.id).profile_batch_pending is False


def test_step_in_flight_for_an_already_capped_user_is_collected(
        app, monkeypatch):
    """Blocked while a step was queued (by a reply, say): the provider
    bills the step anyway, so it is saved and its cost logged; nothing
    follows it."""
    from backend.utils.spend import current_month
    block_email = _cap_harness(app, monkeypatch, limit=1.0)
    u = _user(profile_force_batch=True)
    db.session.commit()
    _spent(u, 5.0)
    u.spend_blocked_month = current_month()
    db.session.commit()
    prev, job, submit = _mid_rebuild(monkeypatch, u)

    pb._poll_profile_batches()

    assert UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).count() == 1
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").count() == 1
    submit.assert_not_called()
    assert User.query.get(u.id).profile_batch_pending is False
    block_email.assert_not_called()           # blocked before; no new email


@pytest.mark.parametrize("global_limit, override", [
    (0, None),    # the cap is off (the default)
    (1.0, 0),     # on, but this user's limit is 0 = uncapped
])
def test_uncapped_user_rebuild_is_unaffected_by_spend(
        app, monkeypatch, global_limit, override):
    block_email = _cap_harness(app, monkeypatch, limit=global_limit)
    u = _user(profile_force_batch=True, monthly_spend_limit_usd=override)
    db.session.commit()
    _spent(u, 999.0)
    prev, job, submit = _mid_rebuild(monkeypatch, u)

    pb._poll_profile_batches()

    submit.assert_called_once()
    nxt = ProfileBatchJob.query.filter_by(batch_id="b-next").one()
    assert nxt.items[0]["kind"] == "chunk"
    assert nxt.items[0]["chunk_num"] == 3
    u = User.query.get(u.id)
    assert u.spend_blocked_month is None
    assert u.profile_batch_pending is True
    block_email.assert_not_called()


def test_sync_path_is_unchanged_by_the_batch_cap_check(app, monkeypatch):
    """The synchronous path keeps its own check (update_user_profile reads
    the flag on entry). The batch check neither hands a cap-stopped batch
    user to the full-price sync last resort (their attempts stay 0) nor
    adds a check to the sync dispatch."""
    from backend.utils.spend import current_month
    _cap_harness(app, monkeypatch, limit=1.0)
    dispatch = MagicMock()
    dispatch.delay.return_value.id = "task-1"
    monkeypatch.setattr(pb._exports, "update_user_profile", dispatch)

    batch_user = _user(profile_needs_full_regen=True)
    db.session.flush()
    app.config["PROFILE_BATCH_USER_IDS"] = {batch_user.id}
    batch_user.spend_blocked_month = current_month()
    db.session.commit()
    assert pb._seed_profile_batches(users=[batch_user]) == 0
    assert (User.query.get(batch_user.id).profile_batch_attempts or 0) == 0
    assert pb._exports.maybe_trigger_incremental_profile_update(
        batch_user) is None
    dispatch.delay.assert_not_called()

    sync_user = _user(spend_blocked_month=current_month())
    db.session.commit()
    assert pb._exports.maybe_trigger_profile_update(
        sync_user.id, force_full_regen=True) == "task-1"
    dispatch.delay.assert_called_once_with(sync_user.id, "test-model", None)


def test_rebuild_stops_after_a_merge_step_that_crosses_the_cap(
        app, monkeypatch):
    """#183's merge step (#414) in a capped rebuild, as for a chunk: the
    merge in flight is collected, saved and its cost logged; that cost
    takes the user over the cap, so the next chunk is not submitted, the
    hold marks the chain for the hourly seeder, and a pre-filled account
    gets no "complete" email."""
    import backend.utils.email as em
    from backend.utils.spend import current_month
    block_email = _cap_harness(app, monkeypatch, limit=1.0)
    prefill_sent = []
    monkeypatch.setattr(em, "send_admin_prefill_complete_notification",
                        lambda *a: prefill_sent.append(a))
    u = _user(profile_force_batch=True, prefilled_handle="alice_x")
    db.session.commit()
    _spent(u, 0.999999)                       # one microdollar of headroom
    old = _prev_profile(u, datetime(2026, 4, 1), gen_type="iterative")
    old.created_at = datetime.utcnow() - timedelta(days=3)
    db.session.commit()
    edit = _user_edit(u, old, "MY CORRECTION")
    edit.created_at = datetime.utcnow() - timedelta(days=2)
    # The rebuilt chain has read up to the edit's date: the merge is out.
    prev = _prev_profile(u, datetime(2026, 5, 1), gen_type="iterative")
    u.profile_pending_merge_id = edit.id
    item = {
        "custom_id": f"profile_{u.id}_{prev.id}_merge",
        "user_id": u.id, "kind": "merge", "prev_profile_id": prev.id,
        "merged_profile_id": edit.id, "model_id": "test-model",
        "chunk_num": 3,
    }
    job = ProfileBatchJob(provider_key="anthropic", batch_id="b-cap-merge",
                          status="pending", items=[item],
                          submitted_at=datetime.utcnow())
    db.session.add(job)
    u.profile_batch_pending = True
    db.session.commit()
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        {item["custom_id"]: {"content": "MERGED", "input_tokens": 100_000,
                             "output_tokens": 10_000}}, {}, {}))
    # More unread writing after the merge: uncapped, the next chunk goes.
    monkeypatch.setattr(pb._exports, "should_continue_chain",
                        lambda user, p: True)
    _remaining(monkeypatch, 270_000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("CHUNK 3 DATA")))
    monkeypatch.setattr(pb._exports, "build_update_template",
                        lambda uid: "T {new_data}")
    submit = MagicMock(return_value={"anthropic": "b-next"})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    merge = UserProfile.query.filter_by(
        user_id=u.id, merged_profile_id=edit.id).one()
    assert merge.parent_profile_id == prev.id
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").count() == 1
    u = User.query.get(u.id)
    assert u.profile_pending_merge_id is None
    assert u.spend_blocked_month == current_month()
    block_email.assert_called_once()
    submit.assert_not_called()
    assert u.profile_batch_pending is False
    assert u.profile_batch_attempts == 0
    assert u.profile_cap_held is True
    assert prefill_sent == []


# ── OpenAI batches through the real collect helper (#419) ───────────────

def _fake_openai_batch(monkeypatch, files, **batch):
    """The real batch_check_and_collect against the OpenAI SDK faked at
    its import: the batch ends as ``batch`` says, with the given files
    (file id -> JSONL entries)."""
    import json
    import types
    from types import SimpleNamespace
    from backend.utils import llm_batch
    client = MagicMock()
    batch.setdefault("created_at", 1000)
    batch.setdefault("output_file_id", None)
    batch.setdefault("error_file_id", None)
    client.batches.retrieve.return_value = SimpleNamespace(**batch)
    client.files.content.side_effect = lambda fid: SimpleNamespace(
        content="".join(json.dumps(e) + "\n" for e in files[fid]).encode())
    fake = types.ModuleType("openai")
    fake.OpenAI = MagicMock(return_value=client)
    monkeypatch.setitem(sys.modules, "openai", fake)
    monkeypatch.setattr(pb, "batch_check_and_collect",
                        llm_batch.batch_check_and_collect)
    return client


def _counts(completed, failed):
    from types import SimpleNamespace
    return SimpleNamespace(total=completed + failed, completed=completed,
                           failed=failed)


def test_poll_counts_an_all_failed_openai_batch_as_a_failed_attempt_at_once(
        app, monkeypatch):
    """Every request failed (no output file): the first poll after the
    batch completed counts the failed attempt and frees the user for the
    seeder, as for any failed item. Before #419 the poll could not read
    the batch and kept trying until the 24 h stale cutoff."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    _fake_openai_batch(
        monkeypatch, {"file-err": [{
            "custom_id": item["custom_id"], "response": {
                "status_code": 400, "body": {"error": {
                    "code": "context_length_exceeded",
                    "message": "too long"}}}, "error": None}]},
        status="completed", completed_at=1060, error_file_id="file-err",
        request_counts=_counts(0, 1))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)

    pb._poll_profile_batches()

    u = User.query.get(u.id)
    assert u.profile_batch_attempts == 1
    assert u.profile_batch_pending is False
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert UserProfile.query.filter_by(parent_profile_id=prev.id).count() == 0
    assert APICostLog.query.filter_by(user_id=u.id).count() == 0
    submit.assert_not_called()


def test_expired_openai_batch_step_is_saved_costed_and_counts_to_the_cap(
        app, monkeypatch):
    """The step finished before its batch expired: OpenAI bills it and
    returns it, so it is saved and its cost logged on the user like any
    collected step. That cost is what the per-user cap (#543) reads, and
    here it crosses the cap, so the chain holds."""
    from backend.utils.spend import current_month
    block_email = _cap_harness(app, monkeypatch, limit=1.0)
    u = _user(profile_force_batch=True)
    db.session.commit()
    _spent(u, 0.999999)
    prev, job, submit = _mid_rebuild(monkeypatch, u)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    _fake_openai_batch(
        monkeypatch, {"file-out": [{
            "custom_id": job.items[0]["custom_id"], "response": {
                "status_code": 200, "body": {
                    "choices": [{"message": {"content": "CHUNK 2"},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 100_000,
                              "completion_tokens": 10_000}}}}]},
        status="expired", expired_at=1000 + 86400, output_file_id="file-out",
        request_counts=_counts(1, 0))

    pb._poll_profile_batches()

    saved = UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).one()
    assert saved.get_content().endswith("CHUNK 2")
    step_cost = APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").one()
    assert step_cost.cost_microdollars > 0
    u = User.query.get(u.id)
    assert u.spend_blocked_month == current_month()
    block_email.assert_called_once()
    submit.assert_not_called()
    assert u.profile_batch_attempts == 0
    assert u.profile_cap_held is True
    assert ProfileBatchJob.query.get(job.id).status == "collected"


def test_an_expired_batch_past_the_stale_age_is_collected_not_failed(
        app, monkeypatch):
    """OpenAI reports "expired" only after 24 h, so the job is older than
    that when the poll sees it. The age backstop is 25 h, so the poll
    still reads it: the finished step is saved and costed, and no attempt
    is counted (the #566 review's case)."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    job.submitted_at = datetime.utcnow() - timedelta(hours=24, minutes=2)
    db.session.commit()
    client = _fake_openai_batch(
        monkeypatch, {"file-out": [{
            "custom_id": item["custom_id"], "response": {
                "status_code": 200, "body": {
                    "choices": [{"message": {"content": "NEW PROFILE"},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 2000,
                              "completion_tokens": 500}}}}]},
        status="expired", expired_at=1000 + 86400, output_file_id="file-out",
        request_counts=_counts(1, 0))
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=None))
    monkeypatch.setattr(pb._exports, "build_integration_messages",
                        lambda uid, pid: (None, None))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    client.batches.retrieve.assert_called_once()
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert UserProfile.query.filter_by(
        user_id=u.id, parent_profile_id=prev.id).one().get_content() \
        .endswith("NEW PROFILE")
    assert APICostLog.query.filter_by(
        user_id=u.id, request_type="profile_batch").count() == 1
    assert (User.query.get(u.id).profile_batch_attempts or 0) == 0


def test_a_young_unreadable_job_stays_pending(app, monkeypatch):
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    monkeypatch.setattr(pb, "batch_check_and_collect", _raise_unreadable)

    pb._poll_profile_batches()

    assert ProfileBatchJob.query.get(job.id).status == "pending"
    assert (User.query.get(u.id).profile_batch_attempts or 0) == 0


@pytest.mark.parametrize("status, error", [
    (500, {"code": None, "type": "server_error", "message": "oops"}),
    (429, {"code": "rate_limit_exceeded", "message": "slow down"}),
    (429, {"code": "insufficient_quota", "type": "insufficient_quota"}),
])
def test_a_provider_or_account_failure_is_not_a_failed_attempt(
        app, monkeypatch, status, error):
    """Every request failed for a reason outside the request (a 5xx, a
    429, the account's quota): not billed, and not counted as an attempt,
    as an account-refused submit is not (#406). The user is free for
    the seeder to resend it, and three such outages in a row do not move
    them to the full-price path."""
    u = _user()
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    _fake_openai_batch(
        monkeypatch, {"file-err": [{
            "custom_id": item["custom_id"], "response": {
                "status_code": status, "body": {"error": error}},
            "error": None}]},
        status="completed", completed_at=1060, error_file_id="file-err",
        request_counts=_counts(0, 1))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    u = User.query.get(u.id)
    assert (u.profile_batch_attempts or 0) == 0
    assert u.profile_batch_pending is False
    assert u.profile_work_held is True
    assert ProfileBatchJob.query.get(job.id).status == "collected"
    assert APICostLog.query.filter_by(user_id=u.id).count() == 0


def test_a_provider_failure_keeps_a_prefilled_account_in_the_seeder(
        app, monkeypatch):
    """A pre-filled account its owner hasn't activated yet (approved
    False) is outside the hourly cohort; only the work hold brings it
    back. A 5xx on its step must set the hold, as every other failed or
    refused step does, or its profile build stops until activation."""
    u = _user()
    u.approved = False
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)
    job.provider_key = "openai:gpt-x"
    db.session.commit()
    _fake_openai_batch(
        monkeypatch, {"file-err": [{
            "custom_id": item["custom_id"], "response": {
                "status_code": 500, "body": {"error": {
                    "code": None, "type": "server_error",
                    "message": "oops"}}},
            "error": None}]},
        status="completed", completed_at=1060, error_file_id="file-err",
        request_counts=_counts(0, 1))
    monkeypatch.setattr(pb, "batch_submit", MagicMock(return_value={}))

    pb._poll_profile_batches()

    assert (User.query.get(u.id).profile_batch_attempts or 0) == 0
    assert u.id in {x.id for x in pb._work_held_users(set())}


# ── content-policy blocks (2026-11-04) ──────────────────────────────────
# A step the provider's content-policy filter blocked is final: it is not
# a batch attempt (attempts lead to the synchronous path, which would send
# it again), and the job stays stopped through the hourly seeder, imports
# and saved versions until the admin's confirmed Build profile.

class _Collected(dict):
    """A collect result with blocked items, as llm_batch returns it."""

    def __init__(self, results=(), blocked=None):
        super().__init__(results)
        self.blocked = blocked or {}


def _blocked_poll(monkeypatch, item, code="bio_policy"):
    reports = []
    from backend.utils import refusal_backoff
    monkeypatch.setattr(refusal_backoff, "report_policy_block",
                        lambda *a: reports.append(a))
    monkeypatch.setattr(pb, "batch_check_and_collect", lambda bids, keys: (
        _Collected(blocked={item["custom_id"]: code}), {}, {}))
    submit = MagicMock(return_value={})
    monkeypatch.setattr(pb, "batch_submit", submit)
    pb._poll_profile_batches()
    return reports, submit


def test_poll_policy_blocked_step_stops_the_profile_job(app, monkeypatch):
    u = _user(profile_force_batch=True)
    prev = _prev_profile(u, datetime(2026, 5, 1))
    job, item = _chunk_job(u, prev)

    reports, submit = _blocked_poll(monkeypatch, item)

    u = User.query.get(u.id)
    assert u.profile_batch_pending is False
    assert (u.profile_batch_attempts or 0) == 0   # never the sync path
    assert "content-policy" in u.profile_seed_error
    assert "bio_policy" in u.profile_seed_error
    row = APICostLog.query.filter_by(user_id=u.id).one()
    assert row.request_ref == "policy_block:bio_policy"
    assert row.cost_microdollars == 0 and row.request_type == "profile_batch"
    assert reports == [(u.id, "bio_policy", "test-model",
                        "profile batch chunk")]
    submit.assert_not_called()
    assert ProfileBatchJob.query.get(job.id).status == "collected"


def test_policy_block_holds_the_seeder_until_the_confirmed_override(app):
    from backend.utils import refusal_backoff
    u = _user(profile_needs_full_regen=True)
    db.session.commit()
    refusal_backoff.record_policy_block(
        u.id, "profile_batch", "test-model", "bio_policy", "test",
        report=False)
    assert pb._should_seed(u) is False
    # An import's seed skips the refusal backoff, not the block.
    assert pb._should_seed(u, ignore_backoff=True) is False
    # A saved version (a user's edit, a revert) does not lift it either.
    _prev_profile(u, datetime(2026, 6, 1))
    db.session.commit()
    assert pb._should_seed(u, ignore_backoff=True) is False
    # Only the admin's confirmed Build profile lifts it.
    assert refusal_backoff.lift_policy_block(
        u.id, "profile_batch",
        refusal_backoff.PROFILE_REQUEST_TYPES) == "bio_policy"
    assert pb._should_seed(u, ignore_backoff=True) is True
    assert refusal_backoff.lift_policy_block(
        u.id, "profile_batch", refusal_backoff.PROFILE_REQUEST_TYPES) is None


def test_only_the_lift_ends_a_policy_block(app):
    """A billed call of the job saved after the block (another window of
    the same build, say) does not lift it; the lift does, and a block
    after the lift stops the job again."""
    from backend.utils import refusal_backoff as rb
    u = _user(profile_needs_full_regen=True)
    db.session.commit()
    rb.record_policy_block(u.id, "profile_batch", "test-model",
                           "invalid_prompt", "test", report=False)
    assert rb.policy_block_for(
        u.id, rb.PROFILE_REQUEST_TYPES) == "invalid_prompt"
    assert rb.profile_in_backoff(u.id) is True
    db.session.add(APICostLog(
        user_id=u.id, model_id="test-model", request_type="profile_batch",
        input_tokens=1, output_tokens=1, cost_microdollars=1,
        created_at=datetime.utcnow() + timedelta(seconds=1)))
    db.session.commit()
    assert rb.policy_block_for(
        u.id, rb.PROFILE_REQUEST_TYPES) == "invalid_prompt"
    APICostLog.query.update({"created_at": datetime.utcnow()
                             - timedelta(minutes=5)})
    db.session.commit()
    rb.lift_policy_block(u.id, "profile_batch", rb.PROFILE_REQUEST_TYPES)
    assert rb.policy_block_for(u.id, rb.PROFILE_REQUEST_TYPES) is None
    assert pb._should_seed(u) is True
    rb.record_policy_block(u.id, "profile_batch", "test-model",
                           "bio_policy", "test", report=False)
    assert rb.policy_block_for(u.id, rb.PROFILE_REQUEST_TYPES) == \
        "bio_policy"


def test_sync_profile_trigger_holds_a_policy_block_import_included(
        app, monkeypatch):
    """Off the batch path, an import hands off to
    maybe_trigger_profile_update directly (routes/import_data): a block
    of the synchronous profile job stops that dispatch too."""
    from backend.utils import refusal_backoff
    u = _user()
    db.session.commit()
    refusal_backoff.record_policy_block(
        u.id, "profile", "test-model", "bio_policy", "profile update",
        report=False)
    dispatch = MagicMock()
    monkeypatch.setattr(pb._exports, "update_user_profile", dispatch)

    assert pb._exports.maybe_trigger_profile_update(u.id) is None
    assert pb._exports.maybe_trigger_profile_update(
        u.id, force_full_regen=True) is None
    assert pb._exports.maybe_trigger_incremental_profile_update(
        u, ignore_backoff=True) is None
    dispatch.delay.assert_not_called()

    refusal_backoff.lift_policy_block(
        u.id, "profile", refusal_backoff.PROFILE_REQUEST_TYPES)
    dispatch.delay.return_value = MagicMock(id="task-1")
    assert pb._exports.maybe_trigger_profile_update(
        u.id, force_full_regen=True) == "task-1"


def test_poll_policy_blocked_intentions_item_is_not_resubmitted(
        app, monkeypatch):
    from backend.tasks import intentions as intentions_mod
    u = _user()
    db.session.commit()
    item = {"custom_id": f"int-u{u.id}", "user_id": u.id,
            "kind": "intentions", "budget": 1000, "resubmitted": False}
    job = ProfileBatchJob(provider_key="openai:gpt-x", batch_id="bi-1",
                          status="pending", items=[dict(item)],
                          submitted_at=datetime.utcnow())
    db.session.add(job)
    db.session.commit()
    resubmitted = []
    monkeypatch.setattr(intentions_mod, "handle_failed_intentions_item",
                        lambda *a: resubmitted.append(a))

    reports, _ = _blocked_poll(monkeypatch, item)

    assert resubmitted == []
    assert ProfileBatchJob.query.get(job.id).items[0]["gave_up"] is True
    assert [r[1] for r in reports] == ["bio_policy"]


def test_submit_names_the_user_of_each_request(app, monkeypatch):
    u = _user()
    db.session.commit()
    sent = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        sent.append(reqs) or {}))
    pb._submit_requests([{
        "provider": "openai",
        "request": {"custom_id": "c1", "model_id": "m", "api_model": "gpt-x",
                    "messages": [], "max_tokens": 10},
        "meta": {"custom_id": "c1", "user_id": u.id, "kind": "chunk"},
    }], {})
    assert sent[0]["openai"][0]["user_id"] == u.id


# ── an import's build waits for the imports to stop (#598) ──────────────
# Peter, 2026-11-05: an import only marks the account; the build starts
# after the existing 30-minute inactivity window (MIN_INACTIVITY), so an
# import that follows within it is read by the same build.

class _Clock(datetime):
    at = datetime(2026, 11, 5, 12, 0)

    @classmethod
    def utcnow(cls):
        return cls.at


def _later(minutes):
    _Clock.at += timedelta(minutes=minutes)


def _import_harness(monkeypatch):
    """A batch account whose import asked for a rebuild, on a clock the
    test moves: the scheduled seeds are recorded, the submissions too."""
    monkeypatch.setattr(pb, "datetime", _Clock)
    _Clock.at = datetime(2026, 11, 5, 12, 0)
    scheduled = MagicMock()
    monkeypatch.setattr(pb.seed_profile_batch_for_user, "apply_async",
                        scheduled)
    _remaining(monkeypatch, 14_000_000)
    monkeypatch.setattr(pb._exports, "build_user_export_content",
                        MagicMock(return_value=_chunk("DATA")))
    monkeypatch.setattr(pb._exports, "_load_prompt",
                        lambda *a, **k: "G {user_export}")
    submitted = []
    monkeypatch.setattr(pb, "batch_submit", lambda reqs, keys, kind: (
        submitted.append(reqs) or {k: f"b-{k}" for k in reqs}))
    u = _user(profile_force_batch=True, profile_needs_full_regen=True)
    db.session.commit()
    return u, scheduled, submitted


def _deferred_seed(user):
    """The seed an import scheduled, once its countdown has run."""
    return pb._seed_profile_batches(users=[User.query.get(user.id)],
                                    ignore_backoff=True, after_import=True)


def test_a_second_import_within_30_minutes_gets_one_build_after_it(
        app, monkeypatch):
    u, scheduled, submitted = _import_harness(monkeypatch)
    pb.seed_after_import(u)                   # the first import finishes
    _later(20)
    pb.seed_after_import(u)                   # a second one, 20 min later
    assert [c.args for c in scheduled.call_args_list] == [
        ((u.id,), {"ignore_backoff": True, "after_import": True})] * 2
    assert [c.kwargs for c in scheduled.call_args_list] == [
        {"countdown": 30 * 60}] * 2

    _later(10)                                # the first seed comes due
    assert _deferred_seed(u) == 0
    assert pb._seed_profile_batches() == 0    # an hourly pass meanwhile
    assert submitted == []
    assert User.query.get(u.id).profile_import_quiet_from is not None

    _later(20)                                # the second seed comes due
    assert _deferred_seed(u) == 1
    assert len(submitted) == 1
    u = User.query.get(u.id)
    assert u.profile_batch_pending is True
    assert u.profile_import_quiet_from is None


def test_an_import_with_nothing_after_it_is_built_after_30_minutes(
        app, monkeypatch):
    u, scheduled, submitted = _import_harness(monkeypatch)
    pb.seed_after_import(u)
    _later(29)
    assert pb._seed_profile_batches() == 0    # inside the quiet period
    assert submitted == []
    _later(1)
    assert pb._seed_profile_batches() == 1    # the hourly pass, or the seed
    assert len(submitted) == 1


def test_a_running_import_holds_the_build(app, monkeypatch, tmp_path):
    from backend.utils import conversation_stash as cs
    from backend.utils import twitter_archive
    monkeypatch.setattr(twitter_archive, "STASH_ROOT", tmp_path / "imports")
    u, scheduled, submitted = _import_harness(monkeypatch)
    token = "a" * 20
    assert cs.acquire_lock(u.id, "task-1", token, "chatgpt")[0] is True
    _later(120)                     # the import runs for hours
    assert pb._seed_profile_batches() == 0
    assert _deferred_seed(u) == 0
    assert submitted == []

    cs.release_lock(u.id, "task-1")
    pb.seed_after_import(u)         # it finishes: its hand-off marks it
    _later(15)
    assert pb._seed_profile_batches() == 0
    _later(15)
    assert pb._seed_profile_batches() == 1
    assert len(submitted) == 1


def test_an_entry_written_after_the_import_extends_the_quiet_period(
        app, monkeypatch):
    u, scheduled, submitted = _import_harness(monkeypatch)
    pb.seed_after_import(u)
    _later(20)
    n = Node(user_id=u.id, node_type="user", ai_usage="chat",
             token_count=10, created_at=_Clock.at)
    n.set_content("written in Loore")
    db.session.add(n)
    db.session.commit()
    _later(15)                      # 35 min after the import, 15 after it
    assert _deferred_seed(u) == 0
    _later(15)
    assert pb._seed_profile_batches() == 1


def test_the_admins_build_does_not_wait_for_the_imports(app, monkeypatch):
    u, scheduled, submitted = _import_harness(monkeypatch)
    pb.seed_after_import(u)
    _later(5)
    assert pb._seed_profile_batches(users=[u], ignore_backoff=True) == 1
    assert len(submitted) == 1


def test_an_import_after_the_refusal_stop_still_builds_when_an_entry_followed(
        app, monkeypatch):
    """The profile job is in the refusal stop (two refusals in a row), which
    an import's build skips (voice review, 2026-10-01). An entry written
    10 minutes after the import makes the import's own seed find the
    imports settling; the first hourly pass after the quiet period builds
    with the import's override, not the stop."""
    u, scheduled, submitted = _import_harness(monkeypatch)
    for days in (30, 29):
        _refusal(u, timedelta(days=days))
    assert pb._should_seed(u) is False                # the stop holds
    pb.seed_after_import(u)
    _later(10)
    n = Node(user_id=u.id, node_type="user", ai_usage="chat",
             token_count=10, created_at=_Clock.at)
    n.set_content("written in Loore")
    db.session.add(n)
    db.session.commit()
    _later(20)                                        # the import's seed
    assert _deferred_seed(u) == 0
    _later(25)                                        # 35 min after the entry
    assert pb._seed_profile_batches() == 1            # the hourly pass
    assert len(submitted) == 1
    assert User.query.get(u.id).profile_import_quiet_from is None



@pytest.mark.parametrize("kind", ["chunk", "integration"])
def test_a_step_collected_after_none_is_not_saved(app, monkeypatch, kind):
    """A chunk or an integration collected after the account was set to
    'none': nothing of it is saved (no 'none' version), its cost is
    recorded, and nothing more is built."""
    u = _user()
    base = _prev_profile(u, datetime(2026, 5, 1), gen_type="iterative")
    u.default_ai_usage = "none"
    db.session.commit()
    before = UserProfile.query.filter_by(user_id=u.id).count()
    item = {"custom_id": f"profile_{u.id}_{base.id}_{kind}", "user_id": u.id,
            "kind": kind, "prev_profile_id": base.id,
            "model_id": "test-model", "generation_type": "update",
            "source_data_cutoff": "2026-06-01T00:00:00",
            "prev_cumulative": 1000, "chunk_units": 90000, "chunk_num": 2}

    nxt = pb._apply_result(u, item, {"content": "STEP", "input_tokens": 10,
                                     "output_tokens": 5},
                           datetime.utcnow() - timedelta(seconds=5))

    assert nxt is None
    assert UserProfile.query.filter_by(user_id=u.id).count() == before
    assert APICostLog.query.filter_by(user_id=u.id).count() == 1
