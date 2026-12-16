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


# ── Every ceiling before step 1 ────────────────────────────────────────
#
# The whole glean's estimate is checked against each ceiling that applies
# to the account (spend.ceiling_reached): a free period's and a trial's
# over their whole stretch, and the account's limit over the month or the
# paid period. Before, only the latter: a free period's or a trial's
# ceiling was met only through the stored block, set from recorded spend.

TRIAL_USD = 30.0


@pytest.fixture
def ceilings(for_all, monkeypatch):  # noqa: F811
    """Per-user ceilings on (the global default, so the Beta's access
    rules stay off here), the trial's ceiling, a priced model so a glean's
    estimate is above zero; the deferred check and the admin mail kept
    out (test_reply_task_spend_check's pattern)."""
    import sys
    import types
    import backend.utils.email as email_mod
    cfg = for_all.config
    monkeypatch.setitem(cfg, "PER_USER_MONTHLY_LIMIT_USD", 1000.0)
    monkeypatch.setitem(cfg, "SUBSCRIPTION_TRIAL_SPEND_LIMIT_USD", TRIAL_USD)
    monkeypatch.setitem(cfg, "SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD", 50.0)
    models = dict(cfg["SUPPORTED_MODELS"])
    models["gpt-5"] = dict(models["gpt-5"], input_price_per_mtok=1.0,
                           output_price_per_mtok=4.0)
    monkeypatch.setitem(cfg, "SUPPORTED_MODELS", models)
    monkeypatch.setitem(
        sys.modules, "backend.tasks.spend_monitor",
        types.SimpleNamespace(enforce_user_cap=types.SimpleNamespace(
            apply_async=lambda **k: None)))
    monkeypatch.setattr(email_mod, "send_user_spend_block_email",
                        lambda **k: None)
    return for_all


def _spent(user_id, usd):
    from backend.models import APICostLog
    _db.session.add(APICostLog(
        user_id=user_id, model_id="gpt-5", request_type="conversation",
        input_tokens=1, output_tokens=1,
        cost_microdollars=int(round(usd * 1_000_000))))
    _db.session.commit()


def _free_period(monkeypatch, user):
    """*user* in a first-letters free period since yesterday (whether one
    runs is utils/cohort's question, answered here; the ceiling and the
    counting are spend's own)."""
    from datetime import timedelta
    from backend.utils import spend
    started = datetime.utcnow() - timedelta(days=1)
    real = spend.cohort_free_since
    monkeypatch.setattr(
        spend, "cohort_free_since",
        lambda u: started if getattr(u, "id", None) == user.id else real(u))


def _trialing(**kw):
    from datetime import timedelta
    return _mk_user("tia", approved=True, plan="free",
                    subscription_level="standard",
                    subscription_status="trialing",
                    subscription_trial_start=datetime.utcnow()
                    - timedelta(days=1), **kw)


# Just under a ceiling: less room than one glean's estimate, but not
# reached, so the stored block lets the run start.
ALMOST = 0.0001


def test_a_free_period_without_room_for_the_glean_is_refused(
        ceilings, monkeypatch):
    from backend.utils import spend
    fay = _mk_user("fay", approved=True, plan="free")
    _db.session.flush()
    _free_period(monkeypatch, fay)
    assert spend.trial_limit_usd(fay, ceilings.config) == TRIAL_USD
    _spent(fay.id, TRIAL_USD - ALMOST)
    _day()
    with pytest.raises(Exception, match="would go over your AI spend limit"):
        _run(fay)
    assert _ScoringProvider.calls == []


def test_a_trial_without_room_for_the_glean_is_refused(ceilings):
    """Its level's ceiling (50) has room; the trial's (30) does not."""
    tia = _trialing()
    _db.session.flush()
    _spent(tia.id, TRIAL_USD - ALMOST)
    _day()
    with pytest.raises(Exception, match="would go over your AI spend limit"):
        _run(tia)
    assert _ScoringProvider.calls == []


def test_a_free_period_with_room_gleans(ceilings, monkeypatch):
    fay = _mk_user("fay", approved=True, plan="free")
    _db.session.flush()
    _free_period(monkeypatch, fay)
    _spent(fay.id, 1.0)
    _day()
    reply = _run(fay)
    assert _scoring_calls()
    assert _fresh(reply.id).llm_task_status == "completed"


@pytest.mark.parametrize("own_limit, spent, refused", [
    (None, 5.0, False),          # the global default, plenty of room
    (2.0, 2.0 - ALMOST, True),   # its own limit, no room: as before
    (0.0, 500.0, False),         # its own limit 0: no ceiling, as before
])
def test_a_hand_set_account_is_checked_as_before(ceilings, own_limit, spent,
                                                 refused):
    ana = _ana(monthly_spend_limit_usd=own_limit)
    _spent(ana.id, spent)
    _day()
    if refused:
        with pytest.raises(Exception, match="spend limit"):
            _run(ana)
        assert _ScoringProvider.calls == []
    else:
        reply = _run(ana)
        assert _fresh(reply.id).llm_task_status == "completed"


def test_the_estimate_meets_each_ceiling_by_the_blocks_rule(ceilings):
    """spend.ceiling_reached: the trial's ceiling, then the level's; what
    is not spent yet counts as spent."""
    from backend.utils import spend
    tia = _trialing()
    _db.session.flush()
    _spent(tia.id, 10.0)
    cfg = ceilings.config
    assert not spend.ceiling_reached(tia, cfg)
    assert spend.ceiling_reached(tia, cfg, extra_microdollars=20_000_000)
    assert not spend.ceiling_reached(tia, cfg, extra_microdollars=19_000_000)
    # Paid: the trial's ceiling no longer applies, the level's does.
    tia.subscription_status, tia.subscription_ever_paid = "active", True
    assert not spend.ceiling_reached(tia, cfg, extra_microdollars=20_000_000)
    assert spend.ceiling_reached(tia, cfg, extra_microdollars=40_000_000)
