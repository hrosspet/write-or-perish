"""The two-step news glean with the scoring first step (NEWS_GLEAN_V1,
NEWS_GLEAN_STEPS = 2, NEWS_GLEAN_STEP1 = "score", the default).

Every article of the day is scored 1-10 in batches of NEWS_SCORE_BATCH:
each call is the same prefix (byte for byte) with its batch last; the
best with at least NEWS_SCORE_MIN go to step 2. Covers the calls' shape,
the scores on the render record, a number the model leaves out (0), a
failed batch (tried once more, then 0, and its articles stay listable),
batches of one, the spend limit checked first, every call a cost row,
step 2 fitted by cutting texts evenly before leaving articles out (the
lowest-scored first), what is recorded as shown, and old news.
"""
import json
import re
import threading
from datetime import datetime, timedelta

import pytest  # noqa: F401

from backend.tests.test_news_glean_task import (  # noqa: F401 (fixtures)
    app, _llm_task_mod, generate_llm_response, _FakeSelf, _mk_user, _resp,
    _fresh, _article, _news_prompt, _entry, _pending, _db,
)
from backend.models import APICostLog, NewsItem, NewsRender
from backend.utils import news_glean, news_text

LONG = "The article's own text, read from its page. " * 150

# A title -> its score; anything else scores 2.
SCORES = {"Battery": 9, "Lab": 6, "Reactor": 5}


class _ScoringProvider:
    """Answers each call by its schema: a scoring call from the titles in
    its batch (thread-safe, any order), step 2 with the canned answer."""
    lock = threading.Lock()
    calls = []
    fail_titles = ()
    leave_out = ()
    slow_titles = ()
    answer = None

    @classmethod
    def reset(cls, answer, fail_titles=(), leave_out=(), slow_titles=()):
        cls.calls, cls.answer = [], answer
        cls.fail_titles, cls.leave_out = tuple(fail_titles), tuple(leave_out)
        cls.slow_titles = tuple(slow_titles)

    @classmethod
    def get_completion(cls, model_id, messages, api_keys, tools=None,
                       prompt_cache_key=None, output_schema=None, **kwargs):
        texts = ["".join(b.get("text", "") for b in m["content"])
                 for m in messages]
        with cls.lock:
            cls.calls.append({"schema": output_schema, "texts": texts,
                              "messages": json.loads(json.dumps(messages)),
                              "model_id": model_id,
                              "timeout": kwargs.get("request_timeout"),
                              "max_tokens": kwargs.get("max_tokens"),
                              "explicit_cache": kwargs.get("explicit_cache")})
        if output_schema == news_glean.NEWS_SCORE_SCHEMA:
            batch = texts[-1]
            if any(t in batch for t in cls.fail_titles):
                raise RuntimeError("provider failed")
            if any(t in batch for t in cls.slow_titles):
                import time
                time.sleep(1.2)  # answers after the glean's deadline
            scores = []
            for n, title in re.findall(r"\[#(\d+)\] [^\n]* — ([^\n]+)", batch):
                if any(t in title for t in cls.leave_out):
                    continue
                score = next((v for k, v in SCORES.items() if k in title), 2)
                scores.append({"n": int(n),
                               "reason": f"bears on {title.split()[0]}",
                               "score": score})
            return _resp(json.dumps({"scores": scores}), inp=1000, out=40)
        return _resp(json.dumps(cls.answer), inp=2000, out=100)


@pytest.fixture
def scoring(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", True)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEPS", 2)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_STEP1", "score")
    monkeypatch.setitem(app.config, "NEWS_SCORE_BATCH", 2)
    monkeypatch.setattr(_llm_task_mod, "LLMProvider", _ScoringProvider)

    def fetch(url, robots, slots, get, deadline=None):
        return news_text.PageResult("ok", LONG[:news_text.NEWS_TEXT_CHARS])

    monkeypatch.setattr(news_text, "fetch_article", fetch)
    return app


def _day():
    _article(1, 1, title="Battery chemistry")
    _article(2, 2, title="Unrelated match report")
    _article(3, 3, title="Lab result replicated")


def _run(boss, answer=None, **kw):
    _ScoringProvider.reset(answer or {"verdict": "One today.", "picks": [
        {"n": 1, "qt": "For your plans.", "relevance": 70,
         "recommend": True}]}, **kw)
    entry = _entry(boss, None, "News glean.", ai_usage="chat")
    prompt = _news_prompt(boss, entry.id)
    reply = _pending(boss, prompt)
    generate_llm_response(_FakeSelf(), prompt.id, reply.id, "gpt-5",
                          boss.id, source_mode=None)
    return reply


def _boss():
    boss = _mk_user("boss", approved=True, plan="alpha", is_admin=True)
    _db.session.flush()
    return boss


def _scoring_calls():
    return [c for c in _ScoringProvider.calls
            if c["schema"] == news_glean.NEWS_SCORE_SCHEMA]


def test_scores_in_batches_with_one_prefix_then_reads_the_best(scoring):
    boss = _boss()
    _day()
    reply = _run(boss)
    calls = _scoring_calls()
    assert len(calls) == 2  # 3 articles, batches of 2
    # The same prefix, byte for byte; the batch last.
    assert calls[0]["messages"][:-1] == calls[1]["messages"][:-1]
    prefix = "\n".join(calls[0]["texts"][:-1])
    assert ("give every article of the batch a short reason and then a "
            "score from 1 to 10") in prefix
    # Reason before score, in the schema the provider gets and in the
    # batch's own words.
    item = calls[0]["schema"]["properties"]["scores"]["items"]
    assert list(item["properties"]) == ["n", "reason", "score"]
    assert item["required"] == ["n", "reason", "score"]
    assert "then your reason in at most 12 words" in calls[0]["texts"][-1]
    # Each scoring request ends within the time the step has left.
    assert all(0 < c["timeout"] <= news_glean.NEWS_SCORE_DEADLINE_SECONDS
               for c in calls)
    # And its output within the batch's cap (80 an article and a margin).
    assert sorted(c["max_tokens"] for c in calls) == [
        1 * 80 + news_glean.NEWS_SCORE_TOKENS_MARGIN,
        2 * 80 + news_glean.NEWS_SCORE_TOKENS_MARGIN]
    assert news_glean.NEWS_SCORE_LIST_STUB in prefix
    assert "Battery chemistry" not in prefix
    batches = sorted(c["texts"][-1] for c in calls)
    assert any("[#1]" in b and "[#2]" in b for b in batches)
    assert any("[#1]" in b and "[#2]" not in b for b in batches)
    # Step 2 reads the articles scored at least 5, with their text.
    (two,) = [c for c in _ScoringProvider.calls
              if c["schema"] == news_glean.NEWS_FEED_SCHEMA]
    second = "\n".join(two["texts"])
    assert "Battery chemistry" in second and "Lab result replicated" in second
    assert "Unrelated match report" not in second
    assert news_glean.TEXT_LABEL in second
    # Every call a cost row; the scores and what was shown recorded.
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 3
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert (render.step1, render.steps, render.list_count,
            render.shortlist_count, render.failed_batches) == (
        "score", 2, 3, 2, 0)
    ids = {r.title: str(r.id) for r in NewsItem.query.all()}
    assert render.get_scores() == {
        ids["Battery chemistry"]: {"score": 9, "reason": "bears on Battery"},
        ids["Unrelated match report"]: {"score": 2,
                                        "reason": "bears on Unrelated"},
        ids["Lab result replicated"]: {"score": 6, "reason": "bears on Lab"}}
    assert render.listed_external_ids == f"{2:064x}"
    assert _fresh(reply.id).llm_task_status == "completed"


def test_a_number_left_out_scores_zero(scoring):
    boss = _boss()
    _day()
    reply = _run(boss, leave_out=("Lab",))
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    scores = render.get_scores()
    lab = str(NewsItem.query.filter_by(title="Lab result replicated").one().id)
    assert scores[lab] == {"score": 0, "reason": None}
    assert render.shortlist_count == 1


def test_a_failed_batch_is_tried_again_then_scores_zero(scoring):
    boss = _boss()
    _day()
    reply = _run(boss, fail_titles=("Lab",))
    calls = _scoring_calls()
    # Batch 1 (articles 1, 2) once; batch 2 (article 3) twice, both failed.
    assert len(calls) == 3
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert render.failed_batches == 1
    # The failed batch's article was not judged: it stays listable.
    assert f"{3:064x}" not in (render.listed_external_ids or "")
    assert f"{3:064x}" not in render.external_ids
    assert render.listed_external_ids == f"{2:064x}"


def test_a_batch_answering_after_the_deadline_still_logs_its_cost(
        scoring, monkeypatch):
    """The glean moves on at its deadline; the late answer still writes
    its own cost row when it arrives, and the batch is not tried again."""
    import time
    monkeypatch.setattr(news_glean, "NEWS_SCORE_DEADLINE_SECONDS", 0.5)
    boss = _boss()
    _day()
    reply = _run(boss, slow_titles=("Lab",))
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert render.failed_batches == 1
    assert _fresh(reply.id).llm_task_status == "completed"
    for _ in range(40):  # the late call finishes in the background
        _db.session.expire_all()
        if APICostLog.query.filter_by(user_id=boss.id).count() >= 3:
            break
        time.sleep(0.1)
    # Batch 1, the late batch 2 and step 2: one row each.
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 3
    lab_calls = [c for c in _scoring_calls() if "Lab result" in c["texts"][-1]]
    assert len(lab_calls) == 1


def test_when_every_batch_fails_the_glean_says_so(scoring):
    boss = _boss()
    _article(1, 1, title="Lab one")
    with pytest.raises(Exception, match="could not be scored"):
        _run(boss, fail_titles=("Lab",))
    assert _ScoringProvider.calls and all(
        c["schema"] == news_glean.NEWS_SCORE_SCHEMA
        for c in _ScoringProvider.calls)


def test_batches_of_one(scoring, monkeypatch):
    monkeypatch.setitem(scoring.config, "NEWS_SCORE_BATCH", 1)
    boss = _boss()
    _day()
    _run(boss)
    calls = _scoring_calls()
    assert len(calls) == 3
    assert len({json.dumps(c["messages"][:-1]) for c in calls}) == 1


def test_nothing_scored_high_enough_ends_with_the_verdict(scoring):
    boss = _boss()
    _article(1, 1, title="Unrelated one")
    _article(2, 2, title="Unrelated two")
    reply = _run(boss)
    assert all(c["schema"] == news_glean.NEWS_SCORE_SCHEMA
               for c in _ScoringProvider.calls)
    assert _fresh(reply.id).get_content() == news_glean.NOTHING_TODAY
    assert APICostLog.query.filter_by(user_id=boss.id).count() == 1


def test_the_spend_limit_is_checked_before_any_call(scoring, monkeypatch):
    monkeypatch.setattr(news_glean, "scoring_fits_spend_limit",
                        lambda user, config, estimate: False)
    boss = _boss()
    _day()
    with pytest.raises(Exception, match="spend limit"):
        _run(boss)
    assert _ScoringProvider.calls == []


def test_articles_cut_for_the_budget_stay_listable(scoring, monkeypatch):
    """Step 2's budget holds only the best-scored article: the other
    shortlisted one is cut, counted, and neither recorded as shown nor
    left out of the thread's next glean."""
    real_fit = news_glean.fit_step_two

    def tight(text, stats, refs, room, count):
        best = max(refs, key=lambda n: refs[n].get("score", 0))
        one = {1: dict(refs[best], text="w " * 800)}
        small = count(news_glean.format_list(one, stats)) + 60
        return real_fit(text, stats, refs, min(room or small, small), count)

    monkeypatch.setattr(news_glean, "fit_step_two", tight)
    boss = _boss()
    _day()
    reply = _run(boss)
    render = NewsRender.query.filter_by(node_id=reply.id).one()
    assert (render.shortlist_count, render.item_count, render.cut_count) == (
        2, 1, 1)
    assert render.external_ids == f"{1:064x}"          # Battery, sent
    assert render.listed_external_ids == f"{2:064x}"   # scored below 5
    # The Lab article was cut: the next glean in the thread may list it.
    gleaned = news_glean.gleaned_news_ids(
        [_fresh(reply.id)], {reply.id}, boss.id)
    assert f"{3:064x}" not in gleaned
    assert gleaned == {f"{1:064x}", f"{2:064x}"}


def test_old_news_is_never_listed(scoring):
    boss = _boss()
    _day()
    old = NewsItem.query.filter_by(title="Lab result replicated").one()
    old.old_news = True
    _db.session.commit()
    text, stats, refs = news_glean.render_recent_news()
    assert [r["title"] for r in refs.values()] == [
        "Battery chemistry", "Unrelated match report"]


# ── Step 2's budget ────────────────────────────────────────────────────

def _refs(n, text_len=6000):
    now = datetime(2026, 12, 3, 12, 0)
    return {i: {"item_id": i, "external_id": f"{i:064x}", "feed_key": "f",
                "feed_title": "F", "title": f"T{i}", "url": "u",
                "summary": "s", "published_at": now - timedelta(minutes=i),
                "score": 10 - (i % 5), "text_mode": "text",
                "text": "w " * (text_len // 2)}
            for i in range(1, n + 1)}


def _list(refs):
    stats = news_glean._stats_for(refs, 1, 0, 0)
    return news_glean.format_list(refs, stats), stats


def test_step_two_cuts_texts_evenly_before_leaving_any_article_out():
    refs = _refs(10)
    text, stats = _list(refs)
    room = len(text) // 2  # one "token" per character
    out_text, out_stats, out_refs = news_glean.fit_step_two(
        text, stats, refs, room, len)
    assert len(out_refs) == 10 and out_stats["cut_count"] == 0
    assert len(out_text) <= room
    caps = {len(r["text"]) for r in out_refs.values()}
    assert len(caps) == 1  # the same length for every article
    assert news_glean.NEWS_TEXT_FLOOR_CHARS <= caps.pop() < 6000


def test_below_the_floor_the_lowest_scored_are_left_out():
    refs = _refs(10)
    text, stats = _list(refs)
    room = 10_000  # fewer than 10 texts at the floor
    out_text, out_stats, out_refs = news_glean.fit_step_two(
        text, stats, refs, room, len)
    assert len(out_text) <= room and out_stats["cut_count"] > 0
    kept_scores = sorted(r["score"] for r in out_refs.values())
    cut = [r for r in refs.values() if r["external_id"] in out_stats["cut_ids"]]
    assert max(r["score"] for r in cut) <= min(kept_scores)
    assert sorted(out_refs) == list(range(1, len(out_refs) + 1))


def test_what_counts_as_shown():
    refs = _refs(6)
    # Kept 1, 2, 3; batch with 6 failed: 4 and 5 were judged and dropped.
    shown = news_glean.shown_by_first_step(refs, [1, 2, 3], unscored=[6])
    assert shown == [f"{4:064x}", f"{5:064x}"]


def test_a_request_timeout_means_no_sdk_retries():
    import importlib
    providers = importlib.import_module("backend.llm_providers")
    assert providers._timeout_kwargs(None) == {}
    assert providers._timeout_kwargs(12.5) == {"timeout": 12.5,
                                               "max_retries": 0}


# ── An answer cut off at its output cap ────────────────────────────────

def test_complete_entries_before_a_cut_are_read():
    cut = ('{"scores": [{"n": 1, "reason": "your battery plans", "score": 8},'
           ' {"n": 2, "reason": "nothing", "score": 1},'
           ' {"n": 3, "reason": "the reason ran on and on and on')
    assert news_glean.salvage_scores(cut, 4) == {
        1: (8, "your battery plans"), 2: (1, "nothing")}
    assert news_glean.salvage_scores("", 4) == {}
    # An entry without its reason is not complete.
    assert news_glean.salvage_scores('{"scores": [{"n": 1, "score": 8}', 4) == {}


def test_a_cut_off_batch_keeps_its_complete_entries_and_marks_the_rest():
    """Both attempts end at the output cap: the better one's complete
    entries are kept, the rest of the batch is unscored (listable), the
    batch counts as failed, and every call asked for the batch's cap."""
    refs = _refs(4)
    caps = []
    answers = [
        '{"scores": [{"n": 1, "reason": "a", "score": 9}, '
        '{"n": 2, "reason": "b", "score": 6}, {"n": 3, "reason": "loop loop',
        '{"scores": [{"n": 1, "reason": "a", "score": 9}, {"n": 2, "rea',
    ]

    def call(msgs, seconds_left, max_tokens):
        caps.append(max_tokens)
        return {"content": answers[len(caps) - 1], "truncated": True,
                "input_tokens": 10, "output_tokens": max_tokens}

    scores, responses, failed, unscored, reasons = news_glean.score_articles(
        [], refs, call, batch_size=4, per_article=80)
    assert caps == [4 * 80 + news_glean.NEWS_SCORE_TOKENS_MARGIN] * 2
    assert len(responses) == 2 and failed == 1
    assert scores == {1: 9, 2: 6, 3: 0, 4: 0}
    assert reasons == {1: "a", 2: "b"}
    assert unscored == [3, 4]


def test_a_complete_answer_that_leaves_a_number_out_is_no_failure():
    refs = _refs(3)

    def call(msgs, seconds_left, max_tokens):
        return {"content": json.dumps({"scores": [
            {"n": 1, "reason": "a", "score": 7}]}), "truncated": False}

    scores, _, failed, unscored, _ = news_glean.score_articles(
        [], refs, call, batch_size=3)
    assert (failed, unscored) == (0, [])
    assert scores == {1: 7, 2: 0, 3: 0}


def test_each_scoring_call_marks_where_its_shared_prefix_ends(scoring):
    """OpenAI caches at a breakpoint: the prefix's last block carries an
    explicit one and the call asks for explicit mode, so the first batch
    (sent alone) writes the prefix and the rest read it."""
    boss = _boss()
    _day()
    _run(boss)
    calls = _scoring_calls()
    assert len(calls) == 2
    for call in calls:
        assert call["explicit_cache"] is True
        last_prefix_block = call["messages"][-2]["content"][-1]
        assert last_prefix_block["prompt_cache_breakpoint"] == {
            "mode": "explicit"}
        assert all("prompt_cache_breakpoint" not in b
                   for b in call["messages"][-1]["content"])
    # Step 2's call asks for nothing of the kind.
    others = [c for c in _ScoringProvider.calls
              if c["schema"] != news_glean.NEWS_SCORE_SCHEMA]
    assert others and all(not c["explicit_cache"] for c in others)
    assert all("prompt_cache_breakpoint" not in json.dumps(c["messages"])
               for c in others)
