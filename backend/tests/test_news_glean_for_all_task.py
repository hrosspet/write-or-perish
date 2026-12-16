"""A plain account's News and World risks gleans through the real
completion task (NEWS_GLEAN_FOR_ALL, WORLD_RISKS_FOR_ALL), with every
model call answered by a stub (no paid request).

With NEWS_GLEAN_FOR_ALL on, an account other than an admin's, without X
data and without a Glean choice of its own, gleans News in two steps
(scoring, then the reading) and gets its picks. The task checks again
what the routes check: the switch, the account's Glean switch and News
tick, AI usage None and the spend ceiling, each before any model call.
World risks stays an admin's until WORLD_RISKS_FOR_ALL is on.
"""
from datetime import datetime

import pytest

from backend.tests.test_news_glean_scoring import (  # noqa: F401 (fixtures)
    app, scoring, _ScoringProvider, _day, _run, _scoring_calls,
)
from backend.tests.test_news_glean_task import (  # noqa: F401
    _db, _entry, _fresh, _mk_user, _pending, generate_llm_response,
    _FakeSelf,
)
from backend.models import ExternalItem, FeedPick, SentinelLogin
from backend.utils import news_glean, news_text, world_risks


@pytest.fixture
def for_all(scoring, monkeypatch):  # noqa: F811
    monkeypatch.setitem(scoring.config, "GLEAN_FOR_ALL", True)
    monkeypatch.setitem(scoring.config, "NEWS_GLEAN_FOR_ALL", True)
    monkeypatch.setitem(scoring.config, "WORLD_RISKS_FOR_ALL", False)
    monkeypatch.setitem(scoring.config, "SENTINEL_SITE",
                        "https://monitor.example")
    return scoring


def _ana(**kw):
    """An ordinary account: no admin, no X data, no Glean choice."""
    ana = _mk_user("ana", approved=True, plan="alpha", **kw)
    _db.session.flush()
    return ana


def test_a_plain_account_gleans_news(for_all):
    ana = _ana()
    _day()
    reply = _run(ana)
    # Step 1 scored the day in batches, step 2 read the best.
    assert len(_scoring_calls()) == 2
    steps = [c["schema"] for c in _ScoringProvider.calls]
    assert steps[-1] == news_glean.NEWS_FEED_SCHEMA
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    (pick,) = FeedPick.query.filter_by(node_id=node.id).all()
    assert (pick.user_id, pick.kind) == (ana.id, "news")
    item = ExternalItem.query.get(pick.external_item_id)
    assert item.user_id == ana.id and item.source == "news_pick"


def test_with_the_switch_off_the_task_refuses_a_plain_account(
        for_all, monkeypatch):
    monkeypatch.setitem(for_all.config, "NEWS_GLEAN_FOR_ALL", False)
    ana = _ana(glean_enabled=True)
    _day()
    with pytest.raises(Exception, match="Glean news is not available"):
        _run(ana)
    assert _ScoringProvider.calls == []


@pytest.mark.parametrize("change", [
    {"glean_enabled": False},       # Glean turned off after the press
    {"glean_sources": "people"},    # News unticked
])
def test_the_accounts_own_switches_hold_in_the_task(for_all, change):
    ana = _ana(**change)
    _day()
    with pytest.raises(Exception, match="Glean news is not available"):
        _run(ana)
    assert _ScoringProvider.calls == []


def test_ai_usage_none_reaches_no_model(for_all):
    ana = _ana(default_ai_usage="none")
    _day()
    reply = _run(ana)
    assert _ScoringProvider.calls == []
    assert _fresh(reply.id).llm_task_status == "failed"


def test_an_account_over_its_ceiling_reaches_no_model(for_all):
    """Blocked when the run starts (the reply fails before any call);
    one still under it is checked again against the whole glean's
    estimate before step 1 (test_news_glean_scoring)."""
    from backend.utils.spend import current_month
    ana = _ana(spend_blocked_month=current_month(datetime.utcnow()))
    _day()
    reply = _run(ana)
    assert _ScoringProvider.calls == []
    assert _fresh(reply.id).llm_task_status == "failed"


def test_the_whole_glean_must_fit_under_the_ceiling(for_all, monkeypatch):
    monkeypatch.setattr(news_glean, "scoring_fits_spend_limit",
                        lambda user, config, estimate: False)
    ana = _ana()
    _day()
    with pytest.raises(Exception, match="spend limit"):
        _run(ana)
    assert _ScoringProvider.calls == []


# ── World risks ────────────────────────────────────────────────────────

def _world_risks_run(user):
    from backend.tests.test_world_risks_glean import _prompt
    _ScoringProvider.reset({"verdict": "One.", "picks": [
        {"n": 1, "qt": "It concerns you.", "relevance": 60,
         "recommend": True}]})
    entry = _entry(user, None, "World risks glean.", ai_usage="chat")
    prompt = _prompt(user, entry.id)
    reply = _pending(user, prompt)
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          user.id, source_mode=None)
    return reply


def test_world_risks_needs_its_own_switch(for_all, monkeypatch):
    monkeypatch.setattr(news_text, "fetch_article", lambda *a, **k: None)
    login = SentinelLogin(site="https://monitor.example")
    login.set_token("tok")
    _db.session.add(login)
    from backend.tests.test_world_risks_glean import _item
    _item(1, "Reactor incident")
    _item(2, "Something else")
    ana = _ana()
    _db.session.flush()
    with pytest.raises(Exception, match="World risks is not available"):
        _world_risks_run(ana)
    assert _ScoringProvider.calls == []
    monkeypatch.setitem(for_all.config, "WORLD_RISKS_FOR_ALL", True)
    reply = _world_risks_run(ana)
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    (pick,) = FeedPick.query.filter_by(node_id=node.id).all()
    assert (pick.user_id, pick.kind) == (ana.id, world_risks.PICK_KIND)
