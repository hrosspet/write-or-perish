"""The two-step news glean through the real completion task
(NEWS_GLEAN_V1, NEWS_GLEAN_STEPS = 2).

Step 1 sends the day's list (titles and descriptions) under the
shortlist instructions and asks for numbers only; the shortlisted
articles' pages are read (utils/news_text, stubbed here); step 2 sends
the read_news prompt over the shortlist, each article with its text or
its description, marked, and the picks are saved as in the one-step
read. Also: a first step that keeps nothing ends with the verdict and no
second call; both calls are cost rows; a picked article's row holds what
step 2 read of it (its text, or its description and why), which its card
and later turns use (owner, 2026-12-03), while an article that was not
picked reaches no user's row; with the switch off no page is ever
fetched.
"""
import json

import pytest  # noqa: F401

from backend.tests.test_news_glean_task import (  # noqa: F401 (fixtures)
    app, _llm_task_mod, generate_llm_response, _FakeSelf, _CapturingProvider,
    _mk_user, _resp, _fresh, _article, _news_prompt, _entry, _pending,
    _answer, _db,
)
from backend.models import APICostLog, ExternalItem, FeedPick, NewsItem, NewsRender
from backend.utils import news_glean, news_text

FULL_TEXT = ("The full article says the new cells hold twice the charge "
             "and are made without lithium. ") * 30


@pytest.fixture
def two_steps(app, monkeypatch):  # noqa: F811
    """Two steps with the shortlist first step (NEWS_GLEAN_STEP1 =
    "shortlist"); test_news_glean_scoring covers the scoring one."""
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", True)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEPS", 2)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEP1", "shortlist")
    monkeypatch.setitem(app.config, "OPENAI_API_KEY_CHAT", "sk-chat")
    monkeypatch.setitem(app.config, "OPENAI_API_KEY_TRAIN", "sk-train")
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    _CapturingProvider.kwargs = []
    fetched = []

    def fetch(url, robots, slots, get, deadline=None):
        fetched.append(url)
        if url.endswith("/1"):
            return news_text.PageResult("ok", FULL_TEXT[:news_text.NEWS_TEXT_CHARS])
        return news_text.PageResult("robots")

    monkeypatch.setattr(news_text, "fetch_article", fetch)
    app.fetched = fetched
    return app


def _boss():
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    return boss


def _glean(boss, responses):
    entry = _entry(boss, None, "News glean.", ai_usage="chat")
    prompt = _news_prompt(boss, entry.id)
    reply = _pending(boss, prompt)
    _CapturingProvider.reset(responses)
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          boss.id, source_mode=None)
    return prompt, reply


def _texts(call):
    return [m["text"] for m in call["messages"]]


def test_shortlist_then_strict_read_over_the_texts(two_steps):
    boss = _boss()
    _article(1, 1, title="Battery chemistry", summary="Cells without lithium.")
    _article(2, 2, title="Unrelated match report", summary="A football result.")
    _article(3, 3, title="Lab result replicated", summary="A replication.")
    _, reply = _glean(boss, [
        _resp(json.dumps({"keep": [3, 1, 99, 1]})),
        _answer([{"n": 1, "qt": "The text says the cells hold twice the "
                                "charge.", "relevance": 70, "recommend": True}]),
    ])
    one, two = _CapturingProvider.calls
    first = "\n".join(_texts(one))
    # Step 1: the whole day, the shortlist instructions, numbers only.
    assert "This is the first of two steps" in first
    assert "Answer with a verdict and a list of picks" not in first
    assert all(t in first for t in ("Battery chemistry",
                                    "Unrelated match report",
                                    "Lab result replicated"))
    assert news_glean.NEWS_SHORTLIST_NOTE in _texts(one)[-1]
    assert _CapturingProvider.kwargs[0]["output_schema"] == (
        news_glean.NEWS_SHORTLIST_SCHEMA)
    # Only the shortlist's pages were read.
    assert sorted(two_steps.fetched) == ["https://news.example/1",
                                         "https://news.example/3"]
    # Step 2: the read_news prompt over the shortlist, renumbered, each
    # article with its text or marked as description only.
    second = "\n".join(_texts(two))
    assert "Answer with a verdict and a list of picks" in second
    assert "Unrelated match report" not in second
    assert ("[#1] BBC-WORLD · " in second and "— Battery chemistry\n"
            "Article text:\nThe full article says" in second)
    assert ("— Lab result replicated\n"
            + news_glean.DESCRIPTION_ONLY_LABEL + "\nA replication.") in second
    assert "shortlisted from 3" in second
    assert news_glean.NEWS_STEP_TWO_NOTE in _texts(two)[-1]
    assert _CapturingProvider.kwargs[1]["output_schema"] == (
        news_glean.NEWS_FEED_SCHEMA)
    # Both on the reply's model and the chat key; two cost rows.
    assert {c["model_id"] for c in (one, two)} == {"gpt-5"}
    assert {c["api_keys"]["openai"] for c in (one, two)} == {"sk-chat"}
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 2

    node = _fresh(reply.id)
    assert node.llm_task_status == "completed"
    item = ExternalItem.query.filter_by(user_id=boss.id).one()
    assert item.title == "Battery chemistry"
    render = NewsRender.query.filter_by(node_id=node.id).one()
    assert (render.steps, render.list_count, render.shortlist_count,
            render.item_count, render.text_count,
            render.text_missing_count) == (2, 3, 2, 2, 1, 1)
    # Recorded as shown: what step 2 sent, and what step 1 did not keep.
    assert render.external_ids.split(",") == [f"{1:064x}", f"{3:064x}"]
    assert render.listed_external_ids == f"{2:064x}"
    assert render.step1 == "shortlist"
    # The text is the shared row's (a cache), used as model input only.
    assert NewsItem.query.filter_by(url="https://news.example/1").one(
    ).text.startswith("The full article says")
    assert NewsItem.query.filter_by(url="https://news.example/3").one(
    ).text_status == "robots"


def test_a_picked_article_keeps_what_loore_read_of_it(two_steps):
    """The text step 2 sent is the pick's content: the card and the
    reference page say "What Loore read" with its length, and a later
    turn reads it as it reads a clipped page."""
    from backend.utils.quotes import get_ext_quote_data
    boss = _boss()
    _article(1, 1, title="Battery chemistry", summary="Cells without lithium.")
    _article(3, 3, title="Lab result replicated", summary="A replication.")
    _, reply = _glean(boss, [
        _resp(json.dumps({"keep": [1, 2]})),
        _answer([{"n": 1, "qt": "For your plans.", "relevance": 60,
                  "recommend": True},
                 {"n": 2, "qt": "Also this.", "relevance": 40,
                  "recommend": False}]),
    ])
    sent = FULL_TEXT[:news_text.NEWS_TEXT_CHARS]
    read = ExternalItem.query.filter_by(user_id=boss.id,
                                        title="Battery chemistry").one()
    assert read.get_content() == sent
    assert json.loads(read.pick_meta) == {"read": "text", "chars": len(sent)}
    card = get_ext_quote_data([read.id], boss.id)[read.id]
    assert card["loore_read"] == {
        "mode": "text", "chars": len(sent), "reason": None, "via": None,
        "discussion_url": None, "site": None}
    # Robots kept Loore to the outlet's description: stored, and why.
    described = ExternalItem.query.filter_by(
        user_id=boss.id, title="Lab result replicated").one()
    assert described.get_content() == "A replication."
    data = get_ext_quote_data([described.id], boss.id)[described.id]
    assert data["loore_read"]["mode"] == "description"
    assert data["loore_read"]["reason"] == (
        "this site does not allow programs to read its pages")
    # A chat under the reply: the pick comes back with what Loore read.
    question = _entry(boss, reply.id, "why that one?", ai_usage="chat")
    chat = _pending(boss, question)
    _CapturingProvider.reset([_resp("Because.")])
    generate_llm_response(_FakeSelf(), question.id, chat.id, "gpt-5",
                          boss.id, source_mode=None)
    later = "\n".join(_texts(_CapturingProvider.calls[0]))
    assert "The full article says" in later
    assert "A replication." in later


def test_an_article_that_was_not_picked_reaches_no_users_row(two_steps):
    boss = _boss()
    _article(1, 1, title="Battery chemistry", summary="Cells without lithium.")
    _article(2, 2, title="Unrelated match report", summary="A result.")
    _glean(boss, [
        _resp(json.dumps({"keep": [1, 2]})),
        _answer([{"n": 2, "qt": "This one.", "relevance": 40,
                  "recommend": False}]),
    ])
    rows = ExternalItem.query.filter_by(user_id=boss.id).all()
    assert [r.title for r in rows] == ["Unrelated match report"]
    assert all("full article says" not in r.get_content() for r in rows)


def test_a_shortened_text_is_stored_as_step_2_sent_it():
    """What the pick holds is the text after step 2's even cut."""
    ref = {"text_mode": "text", "text": "Short cut text…",
           "summary": "Desc."}
    content, meta = news_glean.pick_read(ref)
    assert content == "Short cut text…"
    assert meta == {"read": "text", "chars": len("Short cut text…")}
    content, meta = news_glean.pick_read({"summary": "Desc."})
    assert (content, meta["read"], meta["reason"]) == (
        "Desc.", "description", "one_step")


def test_a_shortlist_of_nothing_ends_with_the_verdict_alone(two_steps):
    boss = _boss()
    _article(1, 1)
    _article(2, 2)
    _, reply = _glean(boss, [_resp(json.dumps({"keep": []}))])
    assert len(_CapturingProvider.calls) == 1
    assert two_steps.fetched == []
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == news_glean.NOTHING_TODAY
    assert FeedPick.query.count() == 0
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 1
    render = NewsRender.query.filter_by(node_id=node.id).one()
    assert (render.steps, render.shortlist_count) == (2, 0)


def test_a_broken_shortlist_fails_the_reply_and_logs_its_cost(two_steps):
    boss = _boss()
    _article(1, 1)
    with pytest.raises(Exception):
        _glean(boss, [_resp("not json")])
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 1
    assert two_steps.fetched == []


def test_picks_that_cannot_be_saved_still_log_both_costs(two_steps, monkeypatch):
    """Saving the picks fails for a reason of the database's (a World risks
    glean, 2026-12-03): both billed calls keep their cost rows."""
    def cannot_save(*a, **k):
        raise RuntimeError("the database refused the row")
    monkeypatch.setattr(news_glean, "save_news_picks", cannot_save)
    boss = _boss()
    _article(1, 1, title="Battery chemistry", summary="Cells without lithium.")
    with pytest.raises(Exception):
        _glean(boss, [
            _resp(json.dumps({"keep": [1]})),
            _answer([{"n": 1, "qt": "The text says the cells hold twice the "
                                    "charge.", "relevance": 70, "recommend": True}]),
        ])
    _db.session.rollback()
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 2
    assert FeedPick.query.count() == 0


def test_one_step_is_still_selectable(two_steps, monkeypatch):
    monkeypatch.setitem(two_steps.config, "NEWS_GLEAN_STEPS", 1)
    boss = _boss()
    _article(1, 1)
    _glean(boss, [_answer([])])
    assert len(_CapturingProvider.calls) == 1
    assert two_steps.fetched == []
    assert NewsRender.query.one().steps == 1


def test_with_the_switch_off_no_page_is_fetched(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", False)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEPS", 2)
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)

    def no_fetch(*a, **k):
        raise AssertionError("fetched with the switch off")

    monkeypatch.setattr(news_text, "fetch_article", no_fetch)
    ana = _mk_user("ana", approved=True, plan="alpha")
    _db.session.flush()
    _article(1, 1)
    entry = _entry(ana, None, "What is {news_items}?", ai_usage="chat")
    reply = _pending(ana, entry)
    _CapturingProvider.reset([_resp("A placeholder.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          ana.id, source_mode=None)
    assert len(_CapturingProvider.calls) == 1
    assert _fresh(reply.id).get_content() == "A placeholder."
