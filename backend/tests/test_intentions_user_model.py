"""Intentions are written on the user's own model, never another
provider's.

They were pinned to Opus 4.8 for every user, so OpenAI users' intentions
ran on Anthropic. Now every way in (a run's merge, A.161; the poller's
collect of a batch of the earlier path; the backfill script) uses the
model the user's other background work runs on (default_model_for,
through tasks/intentions.model_for_user), priced at its provider's
rates. "A user's model is theirs" (Peter, 2026-10-02): no provider
switch, not even as a fallback. The windows' model of a run:
test_letter_drafts_intentions_runs.py. No real LLM is called."""
import importlib
import sys
from unittest.mock import MagicMock

import pytest

from backend.tests.test_twitter_import import app, _make_user, _db  # noqa: F401
from backend.tests.test_intentions_task import wired  # noqa: F401
from backend.models import UserArtifact, APICostLog


@pytest.fixture
def it():
    import backend.tasks.intentions as module
    return module


def _openai_user(name, model="gpt-6.2-astra"):
    u = _make_user(name)
    u.preferred_model = model
    _db.session.commit()
    return u


def _item(u, **extra):
    return {"custom_id": f"int-u{u.id}", "user_id": u.id, "kind": "intentions",
            "budget": 1_000_000, "resubmitted": False, **extra}


# ── Which model ────────────────────────────────────────────────────────────

def test_an_openai_user_is_written_on_their_openai_model(app, wired, it):  # noqa: F811
    u = _openai_user("oa_batch")
    assert it.model_for_user(u) == "gpt-6.2-astra"


def test_no_saved_model_runs_on_llm_name(app, wired, it):  # noqa: F811
    u = _make_user("no_pref")
    _db.session.commit()
    assert it.model_for_user(u) == "claude-opus-5.5"


def test_a_retired_anthropic_model_runs_on_llm_name(app, wired, it):  # noqa: F811
    """Opus 4.8 (the old pin) saved as the preference, now deprecated: the
    same provider's LLM_NAME, as for the user's other background work."""
    u = _openai_user("old_claude", model="claude-opus-4.8")
    assert it.model_for_user(u) == "claude-opus-5.5"


# Provider of each test model (test_intentions_task.MODELS).
MODEL_PROVIDER = {"claude-opus-5.5": "anthropic", "claude-opus-4.8": "anthropic",
                  "gpt-6.2-astra": "openai", "gpt-6-astra": "openai",
                  "gpt-5.5": "openai"}


def test_a_retired_openai_model_never_moves_the_run_to_anthropic(app, wired, it):  # noqa: F811
    """GPT-5.5 saved, now deprecated, while LLM_NAME is Anthropic's. Where
    default_model_for falls back to LLM_NAME, the model is refused (the
    run then refuses before anything is read or sent); where it gives the
    provider's own replacement (#555), that one. Never Anthropic's."""
    u = _openai_user("old_gpt", model="gpt-5.5")
    try:
        model_id = it.model_for_user(u)
    except RuntimeError as e:
        assert "another provider's model" in str(e)
    else:
        assert MODEL_PROVIDER[model_id] == "openai"


# ── Collected batches are saved and priced as what ran ────────────────────

def test_collected_batch_is_priced_as_the_model_it_ran_on(app, wired, it):  # noqa: F811
    """The item's model, not the user's model at collect time: the user
    moved to Opus 5.5 while the GPT-6 Astra batch was out."""
    u = _openai_user("oa_collect")
    u.preferred_model = "claude-opus-5.5"
    _db.session.commit()
    saved = it.apply_intentions_item(u, _item(u, model_id="gpt-6-astra"), {
        "content": "# Endorsed\n- Z", "input_tokens": 500_000,
        "output_tokens": 2_000})
    assert saved["model_id"] == "gpt-6-astra"
    log = APICostLog.query.filter_by(user_id=u.id).one()
    assert log.model_id == "gpt-6-astra"
    assert log.cost_microdollars == int((500_000 * 20.0 + 2_000 * 75.0) * 0.5)
    assert UserArtifact.query.filter_by(
        user_id=u.id, kind="intentions").one().generated_by == "gpt-6-astra"


def test_a_refused_openai_result_logs_the_openai_model(app, wired, it):  # noqa: F811
    from backend.llm_providers import EmptyTruncatedOutputError
    u = _openai_user("oa_refused")
    with pytest.raises(EmptyTruncatedOutputError) as ei:
        it.apply_intentions_item(u, _item(u, model_id="gpt-6-astra"), {
            "content": "", "truncated": True,
            "input_tokens": 100_000, "output_tokens": 32_000})
    assert "model=gpt-6-astra" in str(ei.value)
    assert APICostLog.query.filter_by(user_id=u.id).one().model_id == "gpt-6-astra"


# ── Limits ──────────────────────────────────────────────────────────────────

def test_token_limits(app, it):  # noqa: F811
    from backend.tests.test_intentions_task import MODELS
    app.config["SUPPORTED_MODELS"] = {
        **MODELS,
        "claude-opus-3": {"provider": "anthropic", "api_model": "claude-3-opus",
                          "context_window": 200000, "max_output_tokens": 4096}}
    assert it.token_limits("claude-opus-5.5") == (968_000, 32_000)
    # The provider's input ceiling, not the 272k price tier.
    assert it.token_limits("gpt-6-astra") == (922_000, 32_000)
    # A model with a smaller output cap keeps it.
    assert it.token_limits("claude-opus-3") == (195_904, 4096)


def test_every_large_openai_model_has_its_input_ceiling():
    """OpenAI keeps 128k of a 1.05M window for output whatever is asked,
    so a model without max_input_tokens would be sized to 1,018,000 input
    tokens and rejected over 922k (GPT-6 Astra had none)."""
    from backend.config import Config
    missing = [key for key, cfg in Config.SUPPORTED_MODELS.items()
               if cfg["provider"] == "openai"
               and cfg.get("context_window", 0) > 922_000
               and not cfg.get("max_input_tokens")]
    assert missing == []


def test_model_input_cap_keeps_the_price_tier_by_default(app):  # noqa: F811
    from backend.llm_providers import model_input_cap
    cfg = {"context_window": 1050000, "max_input_tokens": 922000,
           "long_context_threshold": 272000}
    assert model_input_cap(cfg, 32000) == 272000
    assert model_input_cap(cfg, 32000, price_tier=False) == 922000


# ── backfill_intentions.py ──────────────────────────────────────────────────

@pytest.fixture
def script(monkeypatch):
    # backend.app builds the whole app at import; these checks need none of it.
    monkeypatch.setitem(sys.modules, "backend.app", MagicMock())
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions",
                        raising=False)
    module = importlib.import_module("backend.scripts.backfill_intentions")
    monkeypatch.delitem(sys.modules, "backend.scripts.backfill_intentions")
    return module


def test_backfill_resolves_the_users_model(app, wired, script, capsys):  # noqa: F811
    oa = _openai_user("bf_openai")
    plain = _make_user("bf_plain")
    old_gpt = _openai_user("bf_old_gpt", model="gpt-5.5")
    assert script._resolve_model(app, oa, None) == "gpt-6.2-astra"
    assert script._resolve_model(app, plain, None) == "claude-opus-5.5"
    # --model of the same provider replaces it; another provider's skips.
    assert script._resolve_model(app, plain, "claude-opus-4.8") == "claude-opus-4.8"
    assert script._resolve_model(app, oa, "claude-opus-5.5") is None
    assert "another provider's" in capsys.readouterr().out
    # A retired OpenAI model: its own provider's replacement, or skipped.
    resolved = script._resolve_model(app, old_gpt, None)
    assert resolved is None or MODEL_PROVIDER[resolved] == "openai"


def test_backfill_sync_runs_and_prices_the_users_model(app, wired, script, monkeypatch):  # noqa: F811
    import backend.llm_providers as lp
    monkeypatch.setattr(script, "build_user_export_content",
                        lambda user, **kw: f"EXPORT[{kw.get('max_tokens')}]")
    monkeypatch.setattr(script, "_count_total_eligible_tokens", lambda uid: 1000)
    calls = []
    monkeypatch.setattr(lp.LLMProvider, "get_completion", staticmethod(
        lambda model_id, messages, keys, **kw: calls.append((model_id, kw)) or {
            "content": "# Endorsed\n- B", "total_tokens": 101_000,
            "input_tokens": 100_000, "output_tokens": 1_000}))
    u = _openai_user("bf_sync")
    template = "Read this.\n{user_export?keep=newest&max_export_tokens=1000000}"
    script.backfill_user(app, u, template, script._resolve_model(app, u, None))
    assert calls == [("gpt-6.2-astra", {"max_tokens": 32000, "user_id": u.id,
                                        "one_shot": True})]
    log = APICostLog.query.filter_by(user_id=u.id).one()
    assert log.model_id == "gpt-6.2-astra" and log.request_type == "intentions_backfill"
    assert log.cost_microdollars == int(100_000 * 8.0 + 1_000 * 40.0)


def test_backfill_batch_request_carries_the_output_cap(app, wired, script, monkeypatch):  # noqa: F811
    sent = []
    monkeypatch.setattr(script, "batch_submit", lambda by_provider, keys, kind: (
        sent.append(by_provider) or {"openai:gpt-6.2-astra": "b-1"}))
    monkeypatch.setattr(script, "build_user_export_content",
                        lambda user, **kw: "EXPORT")
    u = _openai_user("bf_batch")
    template = "Read this.\n{user_export?keep=newest&max_export_tokens=1000000}"
    pending = {}
    script._submit_batch_for(app, u, template, "gpt-6.2-astra", 1000, False,
                             {}, 1000, pending, "full-cap")
    req = sent[0]["openai"][0]
    assert req["model_id"] == "gpt-6.2-astra" and req["max_tokens"] == 32000
    assert pending[u.id]["model_id"] == "gpt-6.2-astra"
