"""The second reading of a result (A.240, tasks/errands._read_again): the
model reads its answer again with the pages in front of it and says what has
to change. Whatever happens there, the first result isn't lost."""
import json
from datetime import datetime, timedelta

import pytest

from backend.models import APICostLog, Node
from backend.tests.errand_world import (  # noqa: F401
    ENOUGH, LAW, MEANING, RESULT, ROUND, RULE, _db, app, entry, ines, offer,
    pages, play, real_app, row, says, stop_during, text_of, workers)
from backend.tests.test_errand_run import away
from backend.utils import errand_quotes, errand_reread, errands
from backend.utils import errand_text as et
from backend.utils import web_requests as wr

FINE = {"objections": [], "change": {}, "drop_findings": [],
        "add_findings": []}
TOWN = "https://town.example/hall"
CLAUSE = "Whoever signs pays for all damage to the hall."
CHANGES = {
    "objections": ["Would sign, although the hall's rules go further."],
    "change": {"answer": "The town's rules make you pay for the hall."},
    "drop_findings": [1],
    "add_findings": [{"claim": "The hall's rules go further than the law.",
                      "url": TOWN, "title": "Hall rules",
                      "sentence": CLAUSE}]}


@pytest.fixture(autouse=True)
def read_again(app, monkeypatch):  # noqa: F811
    monkeypatch.setitem(app.config, "ERRAND_READ_AGAIN", True)


def result_node(errand):
    return _db.session.get(Node, row(errand).result_node_id).get_content()


# ── What it does ────────────────────────────────────────────────────────

def test_the_changes_are_in_what_comes_back(
        ines, offer, workers, pages, play):  # noqa: F811
    pages[TOWN] = CLAUSE
    fake = play(ENOUGH, says(RESULT), says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errand.state == "back" and errand.work is None
    go, write, again, meaning = (r["body"] for r in fake.requests)
    # The same conversation goes on, with the same beginning and tools.
    assert again["system"] == write["system"]
    assert again["tools"] == write["tools"] == go["tools"]
    assert "tool_choice" not in again
    before = json.loads(json.dumps(write["messages"]))
    for message in before:
        for block in message["content"]:
            block.pop("cache_control", None)
    after = json.loads(json.dumps(again["messages"]))
    for message in after:
        for block in message["content"]:
            block.pop("cache_control", None)
    assert after[:len(before)] == before
    assert json.loads(after[-2]["content"][0]["text"]) == RESULT
    assert after[-1]["content"][0]["text"] == et.prompt("reread")
    # What comes back is the merged result, its sentences looked up.
    said = result_node(errand)
    assert "pay for the hall" in said and "gross negligence" not in said
    assert f"“{CLAUSE}”" in said and "stands there" in said
    assert "only once" not in said
    # Loore's own words are about this one, not about the first.
    asked = json.dumps(meaning, ensure_ascii=False)
    assert "pay for the hall" in asked and CLAUSE in asked
    assert "Only for intent" not in asked and "objections" not in asked
    # A step of its own; the page is told nothing of what it changed.
    view = errands.view(errand)
    assert [s["line"] for s in view["trail"]][-1] == (
        "Read its answer again against the pages")
    assert "reread" not in view["result"]
    kept = errand.read("result")["reread"]
    assert kept["objections"] == CHANGES["objections"]
    assert kept["before"] == {"answer": RESULT["answer"]}
    assert [f["claim"] for f in kept["dropped"]] == [
        RESULT["findings"][0]["claim"]]


def test_the_download_has_what_it_changed(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    text = "".join(errands.iter_export_part(ines))
    assert "**When it read its answer again**" in text
    assert "- " + CHANGES["objections"][0] in text
    assert "The answer, before: " + RESULT["answer"] in text
    assert "Taken out: Unpaid helpers are liable for little." in text
    # Not once the person has deleted what came back.
    _db.session.get(Node, row(errand).result_node_id).deleted_at = (
        datetime.utcnow())
    _db.session.commit()
    text = "".join(errands.iter_export_part(ines))
    assert "## Errand 1" in text and "read its answer again**" not in text


def test_nothing_to_change(ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), says(FINE), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert "Only for intent and gross negligence." in result_node(errand)
    assert "Nothing had to change." in "".join(
        errands.iter_export_part(ines))


def test_it_may_look_twice_more_and_open_two_pages(
        ines, offer, workers, pages, play):  # noqa: F811
    more = [("search", "hall rules", [(TOWN, "Hall")]),
            ("page", TOWN, "Hall", CLAUSE)] * 2
    pages[TOWN] = CLAUSE
    fake = play(ENOUGH, says(RESULT), more + says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert len(fake.requests) == 4
    assert (errand.searches, errand.pages) == (3, 3)
    assert "pay for the hall" in result_node(errand)
    assert [s["kind"] for s in errand.read("trail")][2:] == [
        "reread", "search", "page", "search", "page"]


def test_a_third_search_is_too_many(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT),
                [("search", f"hall {n}", [(TOWN, "Hall")])
                 for n in range(5)] + says(FINE),
                says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    told = fake.requests[3]["body"]
    assert told["messages"][-1]["content"][0]["text"].startswith(
        "Stop searching. Answer now")
    assert told["tools"] == fake.requests[0]["body"]["tools"]
    # Two were done, the third not any more.
    calls = [b for m in told["messages"] for b in m["content"]
             if b["type"] == "server_tool_use" and "hall" in
             b["input"].get("query", "")]
    assert len(calls) == 2
    assert "pay for the hall" in result_node(errand)


def test_it_reads_a_pdf_and_goes_on(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.utils.errand_quotes.pdf_text",
                        lambda url: (CLAUSE, ""))
    pdf = TOWN + ".pdf"
    fake = play(ENOUGH, says(RESULT),
                [("search", "hall rules", [(pdf, "Rules")]), ("pdf", pdf)],
                says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    last = fake.requests[3]["body"]["messages"][-1]["content"]
    assert [b["type"] for b in last] == ["tool_result"]
    assert "pay for the hall" in result_node(errand)


# ── When it fails ───────────────────────────────────────────────────────

def stands(errand, why):
    """The first result came back, with the word that it was read once."""
    said, words = result_node(errand), et.ONCE[why]
    assert row(errand).state == "back" and row(errand).work is None
    assert RESULT["answer"] in said and words in said
    assert "reread" not in row(errand).read("result")
    return True


def test_an_answer_that_cannot_be_read(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT), says("Looks good to me."),
                says("As I said."), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert len(fake.requests) == 5 and stands(errand, "unreadable")
    # Loore's words are told that too.
    assert "only once" in text_of(fake.requests[4])


def test_it_breaks_off(ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT), [("say", '{"obj'), ("break",)],
                [("break",)], says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert len(fake.requests) == 5 and stands(errand, "broken")
    assert row(errand).meaning_node_id


def test_the_provider_declines_it(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), [("refuse",)], says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert stands(errand, "broken")


def test_no_money_is_left_for_it(
        app, ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    fake = play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()
    monkeypatch.setitem(app.config, "ERRAND_MAX_USD", 0.3)
    workers.run()
    assert len(fake.requests) == 3 and stands(errand, "money")
    # Nothing was read again, so no line says so.
    assert "reread" not in [s["kind"] for s in row(errand).read("trail")]


def test_the_search_ends_earlier_to_leave_room_for_it(
        app, ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    """There is money for ten more steps or for the second reading, not
    for both."""
    for again, why in ((True, True), (False, False)):
        monkeypatch.setitem(app.config, "ERRAND_READ_AGAIN", again)
        monkeypatch.setitem(app.config, "ERRAND_MAX_USD", 0.6)
        fake = play(ROUND + [("pause",)], *(
            [says(RESULT), says(FINE)] if again
            else [ENOUGH, says(RESULT)]), says(MEANING))
        errand = away(ines, offer, workers)
        workers.run()
        assert ("Searching on could have cost more than one errand may."
                in result_node(errand)) is why
        fake.stop()


def test_the_account_reaches_its_ceiling_before_it(
        app, ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    fake = play(ENOUGH, says(RESULT))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()
    monkeypatch.setattr("backend.utils.spend.user_is_capped", lambda i: True)
    workers.run()
    assert len(fake.requests) == 2 and stands(errand, "capped")
    assert row(errand).meaning_node_id is None


# ── Stopped, closed, a worker that dies ─────────────────────────────────

@pytest.mark.parametrize("during", [False, True])
def test_stopped_while_it_reads_again(
        app, ines, offer, workers, pages, play, monkeypatch,  # noqa: F811
        during):
    fake = play(ENOUGH, says(RESULT), [
        ("say", '{"objections"'), ("wait", 0.2), ("say", ": ["),
        ("wait", 0.2), ("say", "]}")], says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()
    if during:
        stop_during(monkeypatch, 1, result=None)
    else:
        errands.stop(row(errand))
    workers.run()
    errand = row(errand)
    # "Stop" is stop: nothing comes back, and nothing of it is kept.
    assert errand.state == "stopped"
    assert len(fake.requests) == (3 if during else 2)
    assert not errand.result_node_id and not errand.read("result")
    assert len(errand.read("trail")) == (3 if during else 2)


def test_closed_to_ai_before_it(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()
    ines.default_ai_usage = "none"
    _db.session.commit()
    workers.run()
    errand = row(errand)
    assert (errand.state, errand.error) == ("failed", "ai_off")
    assert len(fake.requests) == 2 and not errand.read("result")


def test_a_restart_goes_on_with_this_step(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    fake = play(ENOUGH, says(RESULT), says(CHANGES), says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()

    def dead(*a, **k):
        raise KeyboardInterrupt()
    with monkeypatch.context() as m:
        m.setattr(wr, "ask", dead)
        with pytest.raises(KeyboardInterrupt):
            workers.run()
    _db.session.rollback()
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()
    assert len(fake.requests) == 4
    assert "pay for the hall" in result_node(errand)
    # The question stands in the conversation once, and so does the step.
    asked = text_of(fake.requests[2])
    assert asked.count("Before this goes out, read it") == 1
    assert [s["kind"] for s in row(errand).read("trail")].count(
        "reread") == 1
    # The lost one has its row too, by its estimate.
    assert APICostLog.query.filter_by(request_type="errand").count() == 4


def test_after_a_long_break_the_first_result_still_comes(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != "rereading":
        workers.step()
    workers.queue.clear()
    # No model is asked again after so long.
    workers.tasks.pick_up(datetime.utcnow() + timedelta(hours=13))
    assert row(errand).step == "checking"
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()
    assert stands(errand, "broken")


# ── OpenAI: a request that brings the pages along ───────────────────────

@pytest.fixture
def astra(ines, offer, monkeypatch):  # noqa: F811
    offer.llm_model = ines.preferred_model = "gpt-6.3-astra"
    _db.session.commit()
    shown = {LAW: "The law on helpers.\n" + RULE}
    monkeypatch.setattr("backend.utils.errand_quotes.shown_text", shown.get)
    return shown


def test_openai_gets_the_pages_with_it(
        ines, offer, workers, pages, play, astra):  # noqa: F811
    pages[TOWN] = CLAUSE
    fake = play(ROUND + says(RESULT),
                [("search", "hall rules", [(TOWN, "Hall")]),
                 ("page", TOWN, "Hall", CLAUSE)] + says(CHANGES),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    first, again, meaning = (r["body"] for r in fake.requests)
    assert "pay for the hall" in result_node(errand)
    assert "only once" not in result_node(errand)
    # The note, its own result, the pages with what to do. Nothing else,
    # and nothing is stored there.
    note, result, asked = again["input"]
    assert note == first["input"][0] and result["role"] == "assistant"
    assert json.loads(result["content"])["answer"] == RESULT["answer"]
    assert asked["content"].endswith(et.prompt("reread"))
    assert f"<page>\n{LAW}\n\nThe law on helpers.\n{RULE}\n</page>" in (
        asked["content"])
    assert again["store"] is False and again["max_tool_calls"] == 4
    assert row(errand).searches == 2 and row(errand).pages == 2


@pytest.mark.parametrize("steps, why", [
    ([("say", "{"), ("break",)], "broken"),
    ([("fail", "tool_error")], "broken"),
    (says("Looks good."), "unreadable")])
def test_openai_is_asked_only_once(
        ines, offer, workers, pages, play, astra, steps, why):  # noqa: F811
    fake = play(ROUND + says(RESULT), steps, says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert len(fake.requests) == 3 and stands(errand, why)


def test_openai_after_a_killed_worker(
        ines, offer, workers, pages, play, astra, monkeypatch):  # noqa: F811
    fake = play(ROUND + says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.step()

    def dead(*a, **k):
        raise KeyboardInterrupt()
    with monkeypatch.context() as m:
        m.setattr(wr, "ask", dead)
        with pytest.raises(KeyboardInterrupt):
            workers.run()
    _db.session.rollback()
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()
    # Everything would be paid a second time.
    assert len(fake.requests) == 2 and stands(errand, "broken")


def test_openai_without_the_money_for_it(
        app, ines, offer, workers, pages, play, astra,  # noqa: F811
        monkeypatch):
    fake = play(ROUND + says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.step()
    monkeypatch.setitem(app.config, "ERRAND_MAX_USD", 0.4)
    workers.run()
    assert len(fake.requests) == 2 and stands(errand, "money")


# ── The pages it brings along ───────────────────────────────────────────

def found_on(*urls, sentence=RULE):
    return [{"claim": "C", "url": u, "sentence": sentence} for u in urls]


def test_the_pages_short_ones_whole():
    texts = {"https://a.example": "Short. " + RULE,
             "https://b.example": None,
             "https://c.example": "filler words " * 20_000 + RULE
             + " And after it." + " more words" * 20_000}
    told = errand_reread.pages(
        found_on(*texts, "https://a.example") + [{"claim": "Known"}],
        read=texts.get)
    assert told.startswith(errand_reread.INTRO)
    assert told.count("<page>") == told.count("</page>") == 3
    assert "Short. " + RULE in told
    assert "https://b.example\n\n" + errand_reread.UNREAD in told
    # Of the long one what stands around the sentence, up to the limit.
    assert RULE + " And after it." in told
    assert (0.95 * errand_reread.MAX_CHARS < len(told)
            < 1.02 * errand_reread.MAX_CHARS)
    assert not errand_reread.pages([{"claim": "Known", "url": ""}])


def test_around_several_sentences_of_a_long_page():
    first, last = "The first rule holds.", "The last rule holds too."
    text = ("x " * 30_000 + first + " y" * 30_000 + last + " z" * 30_000)
    cut = errand_reread.around(text, [last, first, "Not there", None], 8000)
    assert first in cut and last in cut and len(cut) < 8100
    assert cut.count(errand_reread.CUT) == 3
    # Two that stand together come once.
    cut = errand_reread.around("a " * 9000 + first + last + " b" * 9000,
                               [first, last], 6000)
    assert cut.count(first) == cut.count(last) == 1
    # One that isn't there: the page's beginning.
    assert errand_reread.around("Begin. " + text, ["No"], 5000).startswith(
        "Begin. x")


def test_a_page_as_it_is_read():
    class Response:
        status_code, encoding = 200, None
        headers = {"Content-Type": "text/html"}

        def iter_content(self, chunk_size):
            yield ("<h1>Rules</h1>\n\n<p>One  <b>two</b></p>"
                   + "<p>three</p>" * 60).encode()

        def close(self):
            pass
    text = errand_quotes.shown_text(
        TOWN, get=lambda *a: Response(), check=lambda url: url)
    assert text.startswith("Rules\nOne two three three")


# ── The changes as data ─────────────────────────────────────────────────

def first(findings=2):
    return et.read_result(json.dumps({**RESULT, "findings": [
        {"claim": f"Claim {n}"} for n in range(1, findings + 1)]}))


@pytest.mark.parametrize("answer", [
    "", "No JSON.", "{}", json.dumps(RESULT), "[1, 2]", '{"change": '])
def test_what_says_no_changes_is_none(answer):
    assert et.read_changes(answer) is None


def test_the_merge_keeps_the_order_and_eight_findings():
    changes = et.read_changes(json.dumps({
        "drop_findings": [2, 2, 99, "1", True, -1],
        "add_findings": [{"claim": f"New {n}"} for n in range(4)]}))
    assert changes["drop"] == [2, 99]
    whole = et.merged(first(7), changes)
    assert [f["claim"] for f in whole["findings"]] == [
        "Claim 1", "Claim 3", "Claim 4", "Claim 5", "Claim 6", "Claim 7",
        "New 0", "New 1"]
    assert [f["claim"] for f in whole["reread"]["dropped"]] == ["Claim 2"]


def test_what_changes_is_read_like_a_result():
    changes = et.read_changes(json.dumps({
        "change": {"answer": " ", "sure": "a\u200bb", "draft": "",
                   "not_found": "One thing.", "why": "x", "found": "there",
                   "findings": [{"claim": "Slipped in"}]},
        "add_findings": [{"claim": "C", "url": "javascript:alert(1)",
                          "sentence": "S", "found": "there"}, "text"]}))
    # An empty answer is no answer; nothing but its six fields counts.
    assert changes["change"] == {"sure": "ab", "draft": "",
                                 "not_found": ["One thing."]}
    assert changes["add"] == [
        {"claim": "C", "url": "", "title": "", "sentence": "S"}]
    whole = et.merged(first(), changes)
    assert whole["draft"] == "" and whole["answer"] == RESULT["answer"]
    assert whole["reread"]["before"]["draft"] == RESULT["draft"]
