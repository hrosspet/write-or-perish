"""The World risks glean through the real completion task (NEWS_GLEAN_V1;
utils/world_risks.py), with a stubbed provider.

The 'read_world_risks' prompt lists the newest Sentinel digest's items in
place of {world_risks}; step 1 scores them in batches under the World
risks scoring instructions; step 2 reads the best with Sentinel's
summaries (no page is fetched); the picks are FeedPick kind 'world_risk'
on WORLD_RISK_PICK_SOURCE rows holding Sentinel's summary. Also: the
user's earlier picks are left out, an empty digest is refused before any
call, the route needs a stored sign-in, the reply's window line says
"via Sentinel", and the turn's prompt treats the items as data.
"""
import json
from datetime import datetime, timedelta

import pytest  # noqa: F401

from backend.tests.test_news_glean_task import (  # noqa: F401 (fixtures)
    app, _llm_task_mod, generate_llm_response, _FakeSelf, _mk_user, _resp,
    _fresh, _entry, _pending, _db,
)
from backend.tests.test_news_glean_scoring import _ScoringProvider
from backend.models import (
    ExternalItem, FeedPick, Node, NodeContextArtifact, NewsRender,
    SentinelItem, SentinelLogin, WORLD_RISK_PICK_SOURCE,
)
from backend.utils import news_glean, news_text, world_risks

DATE = "2026-12-02"


@pytest.fixture
def wr(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", True)
    monkeypatch.setitem(app.config, "NEWS_SCORE_BATCH", 2)
    monkeypatch.setitem(app.config, "SENTINEL_SITE",
                        "https://monitor.example")
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _ScoringProvider)
    fetched = []
    monkeypatch.setattr(news_text, "fetch_article",
                        lambda *a, **k: fetched.append(a) or None)
    app.fetched = fetched
    login = SentinelLogin(site="https://monitor.example")
    login.set_token("tok")
    _db.session.add(login)
    _db.session.flush()
    return app


def _item(n, title, hours_ago=2, date=DATE, **extra):
    row = SentinelItem(
        sentinel_id=str(n), external_id=f"{n:064x}", kind="news_article",
        source_name="reuters.com", title=title,
        url=f"https://news.example/{n}",
        published_at=datetime.utcnow() - timedelta(hours=hours_ago),
        summary=f"Sentinel's summary of {title}.", importance=8,
        digest_date=date, in_report=True, **extra)
    _db.session.add(row)
    _db.session.flush()
    return row


def _prompt(user, parent_id):
    from backend.utils.prompts import get_user_prompt_record
    record = get_user_prompt_record(user.id, world_risks.PROMPT_KEY)
    n = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
             node_type="user", privacy_level="private", ai_usage="chat",
             prompt_key=world_risks.PROMPT_KEY)
    _db.session.add(n)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(
        node_id=n.id, artifact_type="prompt", artifact_id=record.id))
    _db.session.flush()
    return n


def _boss():
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    return boss


def _run(boss, answer):
    _ScoringProvider.reset(answer)
    entry = _entry(boss, None, "World risks glean.", ai_usage="chat")
    prompt = _prompt(boss, entry.id)
    reply = _pending(boss, prompt)
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          boss.id, source_mode=None)
    return reply


def _calls(schema=None):
    return [c for c in _ScoringProvider.calls
            if schema is None or c["schema"] == schema]


def test_scores_the_digest_then_reads_the_summaries_and_saves_picks(wr):
    boss = _boss()
    _item(1, "Battery supply chain disrupted", hours_ago=1, discussion_url=(
        "https://forum.example/t/1"))
    _item(2, "Unrelated sports doping case")
    _item(3, "Lab biosafety incident reported", hours_ago=3)
    _item(4, "Older digest item", date="2026-12-01")
    reply = _run(boss, {"verdict": "One today.", "picks": [
        {"n": 1, "qt": "This bears on your battery plans.",
         "relevance": 70, "recommend": True}]})
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed", node.llm_task_error
    scoring = _calls(news_glean.NEWS_SCORE_SCHEMA)
    assert len(scoring) == 2          # 3 items of the newest digest, by 2
    prefix = "\n".join(scoring[0]["texts"][:-1])
    assert "Every item was already judged important for the world" in prefix
    batch = scoring[0]["texts"][-1]
    assert "# Items to score:" in batch
    assert "Summary by Sentinel: Sentinel's summary of" in batch
    assert "Older digest item" not in "\n".join(
        "\n".join(c["texts"]) for c in _ScoringProvider.calls)
    # Step 2: the World risks prompt over the best, with the summaries.
    two = _calls(world_risks.FEED_SCHEMA)
    assert len(two) == 1
    second = "\n".join(two[0]["texts"])
    assert "one pick per development" in second
    assert "This concerns everyone" in second
    assert "Summary by Sentinel: Sentinel's summary of Battery" in second
    assert world_risks.STEP_TWO_NOTE in two[0]["texts"][-1]
    assert "Unrelated sports doping case" not in second    # scored 2
    assert wr.fetched == []                               # no page read
    # The pick: Sentinel's summary on a world-risk pick row.
    pick = FeedPick.query.filter_by(node_id=reply.id).one()
    assert pick.kind == "risk"
    item = ExternalItem.query.get(pick.external_item_id)
    assert item.source == WORLD_RISK_PICK_SOURCE
    assert item.get_content() == "Sentinel's summary of Battery supply " \
                                 "chain disrupted."
    assert json.loads(item.pick_meta) == {
        "read": "summary", "via": "sentinel",
        "chars": len(item.get_content()),
        "discussion_url": "https://forum.example/t/1"}
    assert item.is_saved is False
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert render.source == "world_risks"
    fields = world_risks.world_risks_window_fields(render)
    assert (fields["via"], fields["site"], fields["digest_date"]) == (
        "Sentinel", "https://monitor.example", DATE)
    assert (fields["articles"], fields["shortlisted"]) == (3, 2)


def test_the_users_earlier_picks_are_left_out(wr):
    boss = _boss()
    _item(1, "Battery supply chain disrupted", hours_ago=1)
    _item(2, "Lab biosafety incident reported", hours_ago=3)
    _run(boss, {"verdict": "One.", "picks": [
        {"n": 1, "qt": "For you.", "relevance": 60, "recommend": True}]})
    listed, _stats, _refs = world_risks.render_recent_items(
        exclude_external_ids=news_glean.seen_news_ids(
            boss.id, kind=world_risks.PICK_KIND))
    assert "Battery supply chain" not in listed
    assert "Lab biosafety incident" in listed


def test_an_empty_digest_is_refused_before_any_call(wr):
    boss = _boss()
    reply = _run(boss, {"verdict": "", "picks": []})
    node = _fresh(reply.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == world_risks.NONE_MESSAGE
    assert _ScoringProvider.calls == []


def test_without_a_sign_in_the_glean_is_refused(wr):
    boss = _boss()
    _item(1, "Battery supply chain disrupted", hours_ago=1)
    SentinelLogin.query.delete()
    _db.session.flush()
    with pytest.raises(Exception, match="World risks is not available"):
        _run(boss, {"verdict": "", "picks": []})
    reply = Node.query.filter_by(node_type="llm").one()
    assert _fresh(reply.id).llm_task_status == "failed"
    assert _ScoringProvider.calls == []


def test_nothing_scored_high_enough_ends_with_the_digest_verdict(wr):
    boss = _boss()
    _item(1, "Unrelated sports doping case")
    reply = _run(boss, {"verdict": "", "picks": []})
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == world_risks.NOTHING_TODAY
    assert FeedPick.query.count() == 0


def test_every_pick_kind_fits_the_column():
    """Postgres refuses a FeedPick.kind longer than the column; sqlite does
    not, so the tests' database never notices (a World risks glean failed
    on saving its picks, 2026-12-03)."""
    from backend.models import FeedPick
    from backend.utils import reference_log
    width = FeedPick.__table__.c.kind.type.length
    kinds = [v for k, v in vars(reference_log).items() if k.startswith("KIND_") and isinstance(v, str)]
    assert kinds and all(len(k) <= width for k in kinds), kinds
