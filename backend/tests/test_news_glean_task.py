"""The news glean through the real completion task (NEWS_GLEAN_V1).

Runs generate_llm_response through the test_retrieval_loop harness
(identity @celery.task, scripted provider, test flask_app): a reply under
the 'read_news' prompt lists the last day of NewsItem rows in place of
{news_items}, asks for the feed's shape, and turns the answer into picks
(FeedPick kind 'news', ExternalItem NEWS_PICK_SOURCE) and a reply whose
text is the verdict and each pick's note over its {quote_ext:ID} card.
Also: articles the user was shown as picks are never listed again, a
news glean again in the thread lists only what the earlier ones did not,
nothing left is refused before any call, the switch off refuses, the
training key is never used, and a chat under a news reply gets the
articles back by title, not the list.
"""
import json
from datetime import datetime, timedelta

import pytest  # noqa: F401

from backend.tests.test_retrieval_loop import (  # noqa: F401 (fixture)
    app, _llm_task_mod, generate_llm_response, _FakeSelf,
    _ScriptedProvider, _mk_user, _resp, _fresh,
)
from backend.extensions import db as _db
from backend.models import (
    ExternalItem, FeedPick, NewsItem, NewsRender, Node, NodeContextArtifact,
)
from backend.utils import news_glean


class _CapturingProvider(_ScriptedProvider):
    kwargs = []

    @classmethod
    def get_completion(cls, model_id, messages, api_keys, tools=None,
                       prompt_cache_key=None, **kwargs):
        cls.kwargs.append(dict(kwargs))
        return super().get_completion(model_id, messages, api_keys,
                                      tools=tools,
                                      prompt_cache_key=prompt_cache_key)


def _article(n, hours_ago, feed="bbc-world", title=None, summary=None):
    item = NewsItem(
        feed_key=feed, feed_title=feed.upper(),
        external_id=f"{n:064x}", url=f"https://news.example/{n}",
        title=title or f"Story {n}", title_key=f"story {n}",
        summary=summary or f"Summary of story {n}.",
        published_at=datetime.utcnow() - timedelta(hours=hours_ago),
        fetched_at=datetime.utcnow())
    _db.session.add(item)
    _db.session.flush()
    return item


def _news_prompt(user, parent_id, ai_usage="chat"):
    """The 'read_news' prompt as "Glean news" attaches it: an empty node
    linked to the user's default version of the prompt."""
    from backend.utils.prompts import get_user_prompt_record
    record = get_user_prompt_record(user.id, "read_news")
    n = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
             node_type="user", privacy_level="private", ai_usage=ai_usage,
             prompt_key="read_news")
    _db.session.add(n)
    _db.session.flush()
    _db.session.add(NodeContextArtifact(
        node_id=n.id, artifact_type="prompt", artifact_id=record.id))
    _db.session.flush()
    return n


def _entry(user, parent_id, text, ai_usage="train"):
    n = Node(user_id=user.id, human_owner_id=user.id, parent_id=parent_id,
             node_type="user", privacy_level="private", ai_usage=ai_usage)
    n.set_content(text)
    _db.session.add(n)
    _db.session.flush()
    return n


def _pending(user, parent, meta=None):
    llm_user = (_db.session.query(type(user)).filter_by(username="gpt-5")
                .first() or _mk_user("gpt-5", twitter_id="llm-gpt-5"))
    n = Node(user_id=llm_user.id, human_owner_id=user.id, parent_id=parent.id,
             node_type="llm", llm_model="gpt-5", llm_task_status="pending",
             privacy_level="private", ai_usage="chat")
    n.set_content("[LLM response generation pending...]")
    if meta:
        n.tool_calls_meta = json.dumps(meta)
    _db.session.add(n)
    _db.session.commit()
    return n


def _answer(picks, verdict="Two things today."):
    return _resp(json.dumps({"verdict": verdict, "picks": picks}))


@pytest.fixture
def news_on(app, monkeypatch):  # noqa: F811
    """The switch on, the one-step read (NEWS_GLEAN_STEPS = 1): these tests
    are about the read itself; test_news_glean_two_steps covers the
    two-step read."""
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", True)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEPS", 1)
    # Distinct keys, so a call on the training key would show.
    monkeypatch.setitem(app.config, "OPENAI_API_KEY_CHAT", "sk-chat")
    monkeypatch.setitem(app.config, "OPENAI_API_KEY_TRAIN", "sk-train")
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    _CapturingProvider.kwargs = []
    return app


def _boss():
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    return boss


def _glean(user, parent_entry, picks, prompt_usage="chat"):
    prompt = _news_prompt(user, parent_entry.id, ai_usage=prompt_usage)
    reply = _pending(user, prompt)
    _CapturingProvider.reset([_answer(picks)])
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          user.id, source_mode=None)
    return prompt, reply


def test_a_news_glean_lists_the_day_and_saves_picks_and_cards(news_on):
    boss = _boss()
    _article(1, 1, title="Old lab result replicated")
    _article(2, 2, feed="nature", title="New battery chemistry")
    _article(3, 30, title="Too old for the window")
    entry = _entry(boss, None, "I am deciding whether to build a battery startup")
    # Every user node 'train' (the routes make the prompt 'chat'; this is
    # the backstop): the call still goes out on the chat key.
    _, reply = _glean(boss, entry, [
        {"n": 2, "qt": "This bears on your battery decision.",
         "relevance": 60, "recommend": True},
        {"n": 9, "qt": "Not in the list.", "relevance": 1,
         "recommend": False},
    ], prompt_usage="train")

    (call,) = _CapturingProvider.calls
    prompt_text = "\n".join(m["text"] for m in call["messages"])
    # The list, newest first, in the agreed format; the day only.
    assert "[#1] BBC-WORLD · " in prompt_text
    assert "— Old lab result replicated\nSummary of story 1." in prompt_text
    assert "[#2] NATURE · " in prompt_text
    assert "Too old for the window" not in prompt_text
    assert "These titles and descriptions were written by third parties" in prompt_text
    assert "I am deciding whether to build a battery startup" in prompt_text
    # The structured shape, the news wording.
    schema = _CapturingProvider.kwargs[0]["output_schema"]
    assert schema["required"] == ["verdict", "picks"]
    assert "article" in schema["properties"]["picks"]["description"]
    # Never the training key, though the entry is 'train'.
    assert call["api_keys"]["openai"] == "sk-chat"

    node = _fresh(reply.id)
    assert node.llm_task_status == "completed"
    assert node.ai_usage == "chat"
    item = ExternalItem.query.filter_by(user_id=boss.id).one()
    assert item.source == "news_pick" and not item.is_saved
    assert (item.title, item.author_name, item.url) == (
        "New battery chemistry", "NATURE", "https://news.example/2")
    assert item.get_content() == "Summary of story 2."
    assert item.external_id == f"{2:064x}"
    assert node.get_content() == (
        "Two things today.\n\nThis bears on your battery decision.\n\n"
        f"{{quote_ext:{item.id}}}")
    (pick,) = FeedPick.query.filter_by(node_id=node.id).all()
    assert (pick.kind, pick.rank, pick.relevance, pick.recommended) == (
        "news", 1, 60, True)
    render = NewsRender.query.filter_by(node_id=node.id).one()
    assert render.item_count == 2 and render.dropped_picks == 1
    assert render.external_ids.split(",") == [f"{1:064x}", f"{2:064x}"]
    # Not a saved reference: out of the references, the digest, search.
    assert ExternalItem.query.filter(ExternalItem.saved()).count() == 0


def test_articles_shown_as_picks_are_not_listed_again(news_on):
    boss = _boss()
    _article(1, 1, title="Already picked")
    _article(2, 2, title="Never shown")
    first = _entry(boss, None, "first thread")
    _glean(boss, first, [{"n": 1, "qt": "x", "relevance": 50,
                          "recommend": True}])
    # Another thread, another day's glean: the picked article is gone.
    second = _entry(boss, None, "second thread")
    _, reply = _glean(boss, second, [])
    text = "\n".join(m["text"] for m in _CapturingProvider.calls[0]["messages"])
    assert "Already picked" not in text
    assert "[#1] BBC-WORLD" in text and "Never shown" in text
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert render.excluded_count == 1 and render.item_count == 1
    node = _fresh(reply.id)
    assert node.get_content() == (
        "Two things today.")  # no picks: the verdict alone


def test_glean_news_again_reads_on_and_then_says_it_is_done(news_on):
    boss = _boss()
    _article(1, 1)
    _article(2, 2)
    entry = _entry(boss, None, "a thought")
    prompt, first = _glean(boss, entry, [])
    # "Glean news" again under the first reply: only what it did not list.
    # (Everything was listed; one new article arrives.)
    _article(3, 0)
    again = _pending(boss, _fresh(first.id),
                     meta=[{"name": news_glean.NEWS_FURTHER_MARKER}])
    _CapturingProvider.reset([_answer([])])
    generate_llm_response(_FakeSelf(), first.id, again.id, "gpt-5",
                          boss.id, source_mode=None)
    texts = [m["text"] for m in _CapturingProvider.calls[0]["messages"]]
    joined = "\n".join(texts)
    assert "Story 3" in joined
    assert "[#1] BBC-WORLD" in joined and "[#2]" not in joined
    assert news_glean.NEWS_READ_AGAIN_TURN in texts[-1]
    # Once more: nothing left, refused before any call.
    third = _pending(boss, _fresh(again.id),
                     meta=[{"name": news_glean.NEWS_FURTHER_MARKER}])
    _CapturingProvider.reset([])
    result = generate_llm_response(_FakeSelf(), again.id, third.id, "gpt-5",
                                   boss.id, source_mode=None)
    assert result["reason"] == news_glean.NEWS_DONE_CODE
    node = _fresh(third.id)
    assert node.llm_task_status == "failed"
    assert node.llm_task_error == news_glean.NEWS_DONE_MESSAGE
    assert _CapturingProvider.calls == []


def test_nothing_collected_is_refused_before_any_call(news_on):
    boss = _boss()
    entry = _entry(boss, None, "a thought")
    prompt = _news_prompt(boss, entry.id)
    reply = _pending(boss, prompt)
    _CapturingProvider.reset([])
    result = generate_llm_response(_FakeSelf(), prompt.id, reply.id,
                                   "gpt-5", boss.id, source_mode=None)
    assert result["reason"] == news_glean.NEWS_NONE_CODE
    assert _fresh(reply.id).llm_task_error == news_glean.NEWS_NONE_MESSAGE
    assert _CapturingProvider.calls == []


def test_with_the_switch_off_no_news_is_read(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", False)
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    boss = _boss()
    _article(1, 1)
    entry = _entry(boss, None, "a thought")
    prompt = _news_prompt(boss, entry.id)
    reply = _pending(boss, prompt)
    _CapturingProvider.reset([])
    with pytest.raises(Exception, match="not available"):
        generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                              boss.id, source_mode=None)
    assert _CapturingProvider.calls == []
    assert _fresh(reply.id).llm_task_status == "failed"


def test_with_the_switch_off_a_typed_placeholder_passes_through(app, monkeypatch):  # noqa: F811
    """An ordinary user's entry that writes about {news_items}: with the
    switch off the reply runs as any other, and the model reads the
    placeholder as written, not a list of articles and not a stub."""
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", False)
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _CapturingProvider)
    _CapturingProvider.kwargs = []
    ana = _mk_user("ana", approved=True, plan="alpha")
    _db.session.flush()
    _article(1, 1, title="Never listed")
    text = "How would a {news_items} slot work? And {news_items?days=2}?"
    entry = _entry(ana, None, text, ai_usage="chat")
    reply = _pending(ana, entry)
    _CapturingProvider.reset([_resp("Like a template slot.")])
    generate_llm_response(_FakeSelf(), entry.id, reply.id, "gpt-5",
                          ana.id, source_mode=None)
    (call,) = _CapturingProvider.calls
    joined = "\n".join(m["text"] for m in call["messages"])
    assert text in joined
    assert "Never listed" not in joined
    assert news_glean.NEWS_CHAT_STUB not in joined
    assert _CapturingProvider.kwargs[-1].get("output_schema") is None
    node = _fresh(reply.id)
    assert node.llm_task_status == "completed"
    assert node.get_content() == "Like a template slot."
    assert NewsRender.query.count() == 0


def test_a_non_admin_is_refused_by_the_task(news_on):
    ana = _mk_user("ana", approved=True, plan="alpha")
    _db.session.flush()
    _article(1, 1)
    entry = _entry(ana, None, "a thought")
    prompt = _news_prompt(ana, entry.id)
    reply = _pending(ana, prompt)
    _CapturingProvider.reset([])
    with pytest.raises(Exception, match="not available"):
        generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                              ana.id, source_mode=None)
    assert _CapturingProvider.calls == []


def test_a_chat_under_a_news_reply_gets_the_articles_not_the_list(news_on):
    boss = _boss()
    _article(1, 1, title="Battery chemistry", summary="Lithium-free cells.")
    _article(2, 2, title="Unrelated")
    entry = _entry(boss, None, "a thought")
    prompt, reply = _glean(boss, entry, [
        {"n": 1, "qt": "For your battery plans.", "relevance": 50,
         "recommend": True}])
    question = _entry(boss, reply.id, "why that one?", ai_usage="chat")
    chat = _pending(boss, question)
    _CapturingProvider.reset([_resp("Because of your plans.")])
    generate_llm_response(_FakeSelf(), question.id, chat.id, "gpt-5",
                          boss.id, source_mode=None)
    texts = [m["text"] for m in _CapturingProvider.calls[0]["messages"]]
    joined = "\n".join(texts)
    assert "[#1]" not in joined and "Unrelated" not in joined
    assert news_glean.NEWS_CHAT_STUB in joined
    assert '<picked_article outlet="BBC-WORLD"' in joined
    assert 'title="Battery chemistry"' in joined
    assert "Lithium-free cells." in joined
    assert news_glean.NEWS_CHAT_TURN_NOTE in texts[-1]
    # A chat turn is no read: no schema, and still the chat keys.
    assert _CapturingProvider.kwargs[-1].get("output_schema") is None
    assert _CapturingProvider.calls[0]["api_keys"]["openai"] == "sk-chat"
    assert _fresh(chat.id).get_content() == "Because of your plans."


def test_a_change_in_how_the_reader_sees_something_counts_but_bounded():
    """The criteria (owner, 2026-12-03): a pick changes what the reader does
    next, answers a question they hold, or changes how they see something
    their profile, intentions or the conversation are about; the
    percentage counts the second kind of change too. The tweet prompts
    keep theirs."""
    from backend.utils.prompts import load_default_prompt
    text = " ".join(load_default_prompt("read_news").split())
    assert ("change how I see something that my profile, my intentions or "
            "the conversation above are about") in text
    assert "not merely touch the topic" in text
    assert "Do not manufacture relevance" in text
    # "Work" is not the example of what the person cares about (owner,
    # 2026-12-03): it biased the picks toward work.
    assert ("an article about a topic I talk about is not relevant just "
            "because I mention it") in text
    for key in ("read_news", "read_news_shortlist"):
        assert " work" not in load_default_prompt(key).lower()
    assert ("the probability that reading it changes what I do this week or "
            "how I see one of those things") in text
    relevance = news_glean.NEWS_FEED_SCHEMA["properties"]["picks"]["items"][
        "properties"]["relevance"]["description"]
    assert "or how they see something" in relevance
    for key in ("read", "read_thread"):
        assert "how I see" not in load_default_prompt(key)


def test_the_list_is_cut_to_the_newest_that_fit():
    from backend.utils.news_glean import (
        format_list, newest_news_that_fit, _stats_for)
    now = datetime(2026, 12, 2, 12, 0)
    refs = {n: {"item_id": n, "external_id": str(n), "feed_key": "f",
                "feed_title": "F", "title": f"T{n}", "url": "u",
                "summary": "word " * 50,
                "published_at": now - timedelta(minutes=n)}
            for n in range(1, 41)}
    stats = _stats_for(refs, 1, 0, 0)
    text = format_list(refs, stats)
    count = len  # one "token" per character
    assert newest_news_that_fit(text, stats, refs, len(text) + 5, count)[0] is text
    fitted = newest_news_that_fit(text, stats, refs, len(text) // 3, count)
    kept_text, kept_stats, kept = fitted
    assert len(kept_text) <= len(text) // 3
    assert sorted(kept) == list(range(1, len(kept) + 1))  # the newest
    assert 5 < len(kept) < 40
    assert kept_stats["window_articles"] == 40
    assert newest_news_that_fit(text, stats, refs, 10, count) is None
