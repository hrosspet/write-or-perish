"""An errand from "Write the note" to the two entries it leaves in the
session (A.240, docs/ERRANDS.md), against a server that plays the providers:
what each of the two halves is told, and what becomes of an errand when
anything breaks, stops, runs out or is deleted on the way."""
import json
import re
from datetime import datetime, timedelta

import pytest

from backend.models import (
    APICostLog, Errand, Node, UserNotification)
from backend.tests.errand_world import (  # noqa: F401
    DIARY, ENOUGH, LAW, MEANING, NOTE, OFFER, QUESTIONS, RESULT, ROUND, RULE,
    SENT, _db, alone, app, entry, ines, offer, pages, play, real_app, row,
    says, text_of, workers)
from backend.utils import errand_text as et
from backend.utils import errands


def sent(ines, offer, workers, text=SENT):  # noqa: F811
    errand = errands.write(ines, offer)
    workers.run()
    errands.send(ines, row(errand), text)
    return row(errand)


def away(ines, offer, workers, text=SENT):  # noqa: F811
    """An errand on its way whose note was not asked of a model."""
    errand = Errand(user_id=ines.id, node_id=offer.id, state="note",
                    offer_node_id=offer.id, model_id="claude-opus-5.6")
    errand.note = Errand.seal({
        "text": text, "hers": "Whether you sign.",
        "left_out": ["the town"], "intention": ""})
    _db.session.add(errand)
    _db.session.commit()
    errands.send(ines, errand, text)
    return row(errand)


def children(node):
    return Node.query.filter_by(parent_id=node.id).all()


# ── From the offer to the entries ───────────────────────────────────────

@pytest.mark.parametrize("model", ["claude-opus-5.6", "gpt-6.3-astra"])
def test_the_whole_way(ines, offer, workers, pages, play, model):  # noqa: F811
    offer.llm_model = ines.preferred_model = model
    _db.session.commit()
    openai = model.startswith("gpt")
    fake = play(*[says(NOTE), *([ROUND + says(RESULT)] if openai
                                else [ENOUGH, says(RESULT)]), says(MEANING)])
    errand = errands.write(ines, offer)
    assert errand.state == "writing"
    # A second press opens the same errand.
    assert errands.write(ines, offer).id == errand.id
    workers.run()
    errand = row(errand)
    assert errand.state == "note" and not workers.queue
    view = errands.view(errand)
    assert view["text"] == SENT and view["hers"] == "Whether you sign."
    assert view["left_out"] == NOTE["left_out"]
    assert view["intention"] == NOTE["intention"]
    # The private half read the session, and has no tools.
    asked = fake.requests[0]
    assert DIARY in text_of(asked) and OFFER in text_of(asked)
    assert not asked["body"].get("tools")

    errands.send(ines, errand, SENT + "\n- One evening a month")
    view = errands.view(row(errand))
    assert view["state"] == "away" and view["waiting"]
    workers.run()
    errand = row(errand)
    assert errand.state == "back" and errand.error is None
    assert errand.requests == (1 if openai else 2)
    assert (errand.searches, errand.pages) == (1, 1)
    # The conversation with the provider is gone, what it looked at stays.
    assert errand.work is None
    assert [s["line"] for s in errand.read("trail")][0] == (
        "The rule on people who work without pay")

    # The one who went knew the note as sent and nothing else.
    for request in fake.requests[1:-1]:
        said = text_of(request)
        assert "One evening a month" in said
        for secret in ("MARLENE", "ines", "the name of your town", OFFER,
                       "second key", "Whether you sign", "Berlin"):
            assert not re.search(rf"\b{re.escape(secret)}\b", said, re.I), (
                secret)

    result = _db.session.get(Node, errand.result_node_id)
    meaning = _db.session.get(Node, errand.meaning_node_id)
    assert result.parent_id == offer.id and meaning.parent_id == result.id
    for node in (result, meaning):
        assert node.node_type == "llm" and node.human_owner_id == ines.id
        assert node.privacy_level == "private" and node.ai_usage == "chat"
        assert node.unlicensed_input == "web"
        assert node.llm_task_status == "completed"
    assert f"[Section 31a]({LAW})" in result.get_content()
    assert "the sentence stands there" in result.get_content()
    assert meaning.get_content() == MEANING
    # Loore's own words come from a request that knows both and can do
    # nothing.
    last = fake.requests[-1]
    assert DIARY in text_of(last) and RULE in text_of(last)
    assert not last["body"].get("tools")
    # Never the training key; every request's cost is counted.
    for request in fake.requests:
        assert "k-train" not in json.dumps(request["headers"])
    costs = [(c.request_type, c.request_ref) for c in APICostLog.query.all()]
    assert costs == [
        (kind, f"errand:{errand.id}") for kind in
        ["errand_note", *["errand"] * errand.requests, "errand_meaning"]]
    told = UserNotification.query.filter_by(user_id=ines.id).one()
    assert (told.title, told.body) == ("Your errand is back", None)
    assert told.link == f"/node/{result.id}"


def test_loore_asks_once_and_then_writes(ines, offer, workers, play):  # noqa
    fake = play(says(QUESTIONS), says(QUESTIONS), says(NOTE))
    errand = errands.write(ines, offer)
    workers.run()
    assert row(errand).state == "questions"
    # Nothing is cut without a word.
    for answers, whose in ((["x" * 1001], "Your answer is"),
                           (["No", "x" * 1001], "One of your answers is")):
        with pytest.raises(errands.Refused) as refused:
            errands.answer(ines, row(errand), answers)
        assert refused.value.message == (
            whose + " too long: it can have 1,000 characters.")
    assert row(errand).state == "questions" and not workers.queue
    errands.answer(ines, row(errand), ["  " + "No, only us".ljust(1000, ".")])
    workers.run()
    errand = row(errand)
    # A second round of questions is not shown: it is asked for the note.
    assert errand.state == "note" and len(fake.requests) == 3
    assert "No, only us" in text_of(fake.requests[1])
    assert errands.view(errand)["questions"] == [
        {"q": "Is there a club behind it?",
         "a": "No, only us".ljust(1000, ".")}]


@pytest.mark.parametrize("plays, code", [
    ((says("no"), says("no")), "unreadable"),
    (([("refuse",)], [("refuse",)]), None),
])
def test_a_note_that_could_not_be_written(ines, offer, workers, play,  # noqa
                                          plays, code):
    play(*plays, says(NOTE))
    errand = errands.write(ines, offer)
    workers.run()
    errand = row(errand)
    assert errand.state == "failed"
    assert errand.error == code or code is None
    assert errands.view(errand)["message"] in errands.FAILURES.values()
    errands.write_again(ines, errand)
    if code:
        workers.run()
        assert row(errand).state == "note"


def test_a_note_dropped_while_it_is_written_leaves_nothing(
        app, ines, offer, workers, play):  # noqa: F811
    def drop(request):
        with app.app_context():
            errands.stop(Errand.query.one())
        return says(NOTE)
    play(drop)
    errands.write(ines, offer)
    workers.run()
    assert Errand.query.count() == 0
    meta = json.loads(_db.session.get(
        Node, offer.id, populate_existing=True).tool_calls_meta)[0]
    assert meta["apply_status"] == "dismissed"


# ── What may break on the way ───────────────────────────────────────────

def test_a_pause_goes_on_and_a_break_keeps_what_was_found(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ROUND + [("pause",)], ROUND + [("break",)], ENOUGH,
                says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    third = fake.requests[2]["body"]["messages"]
    # The two earlier answers go along, the broken one with a word after it.
    assert [m["role"] for m in third] == [
        "user", "assistant", "assistant", "user"]
    assert third[-1]["content"][0]["text"] == "Go on from here."
    # The tools never change, so the provider's cache holds.
    assert len({json.dumps(r["body"].get("tools"), sort_keys=True)
                for r in fake.requests[:4]}) == 1


def test_a_killed_worker_costs_at_most_the_request_that_ran(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    plays = [ROUND + [("pause",)], ENOUGH, ENOUGH, says(RESULT),
             says(MEANING)]
    fake = play(*plays)
    errand = away(ines, offer, workers)
    workers.step()          # the first request is done and kept
    turns = row(errand).read("work")["turns"]
    # The second is paid and then the worker dies before it wrote anything.
    kept = workers.tasks._search
    monkeypatch.setattr(workers.tasks, "_search", _killed(workers, errand))
    with pytest.raises(KeyboardInterrupt):
        workers.step()
    monkeypatch.setattr(workers.tasks, "_search", kept)
    _db.session.rollback()
    assert row(errand).state == "away" and row(errand).tries == 1
    assert row(errand).read("work")["turns"] == turns
    assert not workers.queue
    later = datetime.utcnow() + timedelta(minutes=3)
    assert workers.tasks.pick_up(later) == 1
    workers.run()
    assert row(errand).state == "back" and len(fake.requests) == 5


def _killed(workers, errand):  # noqa: F811
    def search(errand_id):
        workers.tasks._one_more_try(errand_id, "away")
        raise KeyboardInterrupt()
    return search


def test_what_somebody_works_on_is_left_alone(ines, offer, workers):  # noqa
    errand = away(ines, offer, workers)
    later = datetime.utcnow() + timedelta(minutes=3)
    lock = workers.tasks.run_locks.RunLock(
        workers.tasks.RUN_KEY.format(id=errand.id), "somebody", 600)
    assert lock.acquire()
    assert workers.tasks.pick_up(later) == 0
    lock.release()
    # And after half a day it is over.
    assert workers.tasks.pick_up(later + timedelta(hours=13)) == 0
    assert (row(errand).state, row(errand).error) == ("failed", "interrupted")


def test_only_so_many_at_once(app, ines, offer, workers, play):  # noqa: F811
    fake = play()
    errand = away(ines, offer, workers)
    place = workers.tasks.run_locks.RunLock(
        workers.tasks.PLACE_KEY.format(n=0), "another errand", 600)
    assert place.acquire()
    workers.run()
    assert not fake.requests and row(errand).state == "away"
    assert errands.view(row(errand))["waiting"]
    # The other one has ended: this one goes at once, not at the next look
    # for errands nobody works on.
    place.release()
    workers.tasks.run_step(errand.id + 1000)
    assert [errand_id for _run, errand_id in workers.queue] == [errand.id]


@pytest.mark.parametrize("model", ["claude-opus-5.6", "gpt-6.3-astra"])
def test_a_provider_that_never_answers(ines, offer, workers, play,  # noqa
                                       model, monkeypatch):
    offer.llm_model = ines.preferred_model = model
    _db.session.commit()
    monkeypatch.setattr("time.sleep", lambda s: None)
    fake = play(lambda request: [("break",)])
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    # At OpenAI everything is one request: once begun, it isn't paid again.
    assert (errand.state, errand.error, len(fake.requests)) == (
        ("failed", "provider", 2) if model.startswith("claude")
        else ("failed", "broken", 1))
    told = UserNotification.query.filter_by(user_id=ines.id).one()
    assert told.title == "Your errand ended without a result"
    assert told.link == f"/errands/{errand.id}"


def test_what_was_found_is_written_up_when_the_provider_goes_away(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ROUND + [("pause",)], [("break",)], [("break",)], says(RESULT),
         says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errand.state == "back"
    assert "The connection broke off." in _db.session.get(
        Node, errand.result_node_id).get_content()


@pytest.mark.parametrize("name, value, why", [
    ("ERRAND_MAX_REQUESTS", 1, "number of steps"),
    ("ERRAND_MAX_USD", 0.0001, "What one errand may cost"),
    ("ERRAND_MAX_SEARCHES", 0, "searches and pages"),
    ("ERRAND_MAX_PAGES", 0, "searches and pages"),
    ("ERRAND_MAX_MINUTES", 0.00001, "The time"),
])
def test_every_limit_ends_the_search_and_says_so(
        app, ines, offer, workers, pages, play, monkeypatch,  # noqa: F811
        name, value, why):
    monkeypatch.setitem(app.config, name, value)
    late = name == "ERRAND_MAX_MINUTES"
    fake = play(*([] if late else [ROUND + [("pause",)]]),
                says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errand.state == "back"
    said = _db.session.get(Node, errand.result_node_id).get_content()
    assert why in said and "Loore stopped searching there" in said
    asked = fake.requests[0 if late else 1]["body"]["messages"][-1]
    assert why in json.dumps(asked)


def test_stopping_by_itself_at_the_limit_is_no_early_end(
        ines, offer, workers, pages, play):  # noqa: F811
    """One search too many was turned down, then it said that it has what
    it needs: the person isn't told of a limit."""
    play(ROUND + [("search", "more", "limit"),
                  ("say", "I have what I need.")],
         says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    said = _db.session.get(Node, row(errand).result_node_id).get_content()
    assert "Loore stopped searching" not in said


def test_what_it_cost_is_no_reason_when_it_stopped_by_itself(
        app, ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    """The ceiling is passed when it says that it has what it needs: money
    didn't end the search, so nothing says so."""
    monkeypatch.setitem(app.config, "ERRAND_MAX_USD", 0.0001)
    fake = play(ROUND + ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errand.cost_microdollars > 100
    said = _db.session.get(Node, errand.result_node_id).get_content()
    assert "Loore stopped searching" not in said
    assert errands.view(errand)["result"]["remarks"] == []
    assert "used up" not in json.dumps(
        fake.requests[1]["body"]["messages"][-1])


@pytest.mark.parametrize("usd, calls", [
    (0.0001, 1), (2, 10), (3, 25), (30, 27)])
def test_the_money_ceiling_as_a_number_of_calls(
        app, monkeypatch, usd, calls):  # noqa: F811
    """OpenAI does everything in one request, so the ceiling has to be in
    what the request may do."""
    from backend.tasks import errands as tasks
    monkeypatch.setitem(app.config, "ERRAND_MAX_USD", usd)
    searches, pages = tasks._allowed("gpt-6.3-astra")  # noqa: F811
    assert searches + pages == calls
    # Fewer calls are fewer of both, not only fewer pages.
    assert searches > pages >= (calls > 1) * 4
    assert tasks._allowed("claude-opus-5.6") == (15, 12)


def test_the_code_holds_the_number_of_pages_too(
        ines, offer, workers, pages, play):  # noqa: F811
    """A provider that goes on past its own limit: the thirteenth page is
    not waited for. Pages that didn't open count."""
    page = ("page", LAW, "Section 31a", RULE)
    fake = play([page] * 14 + [("pause",)], says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).pages == 13 and len(fake.requests) == 3
    said = _db.session.get(Node, row(errand).result_node_id).get_content()
    assert "searches and pages" in said


def test_the_clock_goes_only_to_the_half_that_knows_the_person(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(says(NOTE), ENOUGH, says(RESULT), says(MEANING))
    errand = errands.write(ines, offer)
    workers.run()
    errands.send(ines, row(errand), SENT)
    workers.run()
    assert row(errand).state == "back"
    assert "clock is set to Europe/Berlin: take the country" in text_of(
        fake.requests[0])
    for request in fake.requests[1:3]:
        assert "Europe" not in text_of(request)


@pytest.mark.parametrize("zone", ["UTC", "", None, "Etc/GMT+3"])
def test_no_clock_when_the_browser_reported_no_place(
        ines, offer, workers, play, zone):  # noqa: F811
    ines.timezone = zone
    _db.session.commit()
    fake = play(says({"note": {"want": "What does the signer pay for?"}}))
    errand = errands.write(ines, offer)
    workers.run()
    asked = text_of(fake.requests[0])
    assert "clock" not in asked and "Write the note for it" in asked
    # What the model left out of its answer counts as empty.
    view = errands.view(row(errand))
    assert view["state"] == "note" and view["text"].startswith("What does")
    assert (view["hers"], view["left_out"], view["intention"]) == ("", [], "")


def test_a_search_instead_of_the_result_is_cut_off(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, ROUND + says(RESULT), says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    assert fake.requests[2]["body"]["tool_choice"] == {"type": "none"}


def test_openai_that_says_something_else_is_asked_for_the_data(
        ines, offer, workers, pages, play):  # noqa: F811
    offer.llm_model = ines.preferred_model = "gpt-6.3-astra"
    _db.session.commit()
    fake = play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back"
    assert not fake.requests[1]["body"].get("tools")
    assert all(r["body"]["store"] is False for r in fake.requests)


# ── Stopped, deleted, closed to AI ──────────────────────────────────────

def test_stop_ends_the_running_request(ines, offer, workers, play,  # noqa
                                       monkeypatch):
    from backend.utils import web_requests as wr
    monkeypatch.setattr(wr, "STOP_CHECK_SECONDS", 0.0)
    fake = play(ROUND + [("wait", 0.3)] + ROUND * 50)
    errand = away(ines, offer, workers)
    kept = workers.tasks.errands._alive
    seen = []

    def alive(node_id):
        seen.append(node_id)
        if len(seen) == 12:
            Errand.query.filter_by(id=errand.id).update({"state": "stopped"})
            _db.session.commit()
        return kept(node_id)
    monkeypatch.setattr(workers.tasks.errands, "_alive", alive)
    workers.run()
    errand = row(errand)
    assert errand.state == "stopped" and len(fake.requests) == 1
    assert not UserNotification.query.count()
    # What had run is counted.
    assert APICostLog.query.one().request_ref == f"errand:{errand.id}"


def test_stop_by_the_person(ines, offer, workers, play):  # noqa: F811
    fake = play()
    errand = away(ines, offer, workers)
    errands.stop(errand)
    workers.run()
    view = errands.view(row(errand))
    assert view["state"] == "stopped" and not fake.requests
    with pytest.raises(errands.Refused):
        errands.stop(row(errand))


@pytest.mark.parametrize("how, state, error", [
    ("deleted", "stopped", "gone"), ("entry_none", "failed", "entry_off"),
    ("account_none", "failed", "ai_off"),
])
def test_nothing_more_is_sent_when_the_ground_changes(
        ines, offer, workers, play, how, state, error):  # noqa: F811
    fake = play(ROUND + [("pause",)])
    errand = away(ines, offer, workers)
    workers.step()
    if how == "deleted":
        offer.deleted_at = datetime.utcnow()
    elif how == "entry_none":
        offer.ai_usage = "none"
    else:
        ines.default_ai_usage = "none"
    _db.session.commit()
    workers.run()
    errand = row(errand)
    assert (errand.state, errand.error) == (state, error)
    assert len(fake.requests) == 1 and errand.work is None
    assert UserNotification.query.count() == (0 if how == "deleted" else 1)


def test_the_private_half_reads_the_session_as_it_is_now(
        ines, offer, workers, play):  # noqa: F811
    """An entry set to No AI a moment before is not in the request."""
    fake = play(says(NOTE))
    errands.write(ines, offer)
    said = _db.session.get(Node, offer.parent_id)
    said.ai_usage = "none"
    _db.session.commit()
    workers.run()
    assert all(DIARY not in text_of(r) for r in fake.requests)


def test_loores_words_may_fail_without_the_result(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), 500, 500, 500, 500, 500, 500)
    import time
    kept, time.sleep = time.sleep, lambda s: None
    try:
        errand = away(ines, offer, workers)
        workers.run()
    finally:
        time.sleep = kept
    errand = row(errand)
    assert alone(errand)
    shown = errands.view(errand)
    assert shown["result"]["answer"] == RESULT["answer"]
    assert shown["meaning"] == et.ALONE
    assert UserNotification.query.one().title == "Your errand is back"


def test_a_result_deleted_at_once_is_sent_nowhere(
        ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT))
    errand = away(ines, offer, workers)
    while row(errand).step != "meaning":
        workers.step()
    _db.session.get(Node, row(errand).result_node_id).deleted_at = (
        datetime.utcnow())
    _db.session.commit()
    workers.run()
    assert len(fake.requests) == 2 and not UserNotification.query.count()
    # The page then says that they deleted what came back.
    errand = row(errand)
    assert (errand.state, errand.error, errand.work) == ("back", None, None)
    assert errands.view(errand)["result"] is None


def test_a_reply_that_is_still_written_is_not_in_the_request(
        ines, offer, workers, play):  # noqa: F811
    fake = play(says(NOTE))
    yes = entry(ines, "Yes, for Bavaria.", offer)
    reply = entry(ines, "[LLM response generation pending...]", yes,
                  "claude-opus-5.6")
    reply.llm_task_status = "processing"
    _db.session.commit()
    errands.write(ines, offer, reply)
    workers.run()
    assert Errand.query.one().state == "note"
    asked = text_of(fake.requests[0])
    assert "for Bavaria" in asked and "pending..." not in asked


# ── Once more, and the end ──────────────────────────────────────────────

def test_send_it_again(ines, offer, workers, pages, play):  # noqa: F811
    fake = play(ENOUGH, says(RESULT), says(MEANING), ENOUGH, says(RESULT),
                says(MEANING))
    first = away(ines, offer, workers)
    workers.run()
    first = row(first)
    second = errands.again(first, "What about minors?")
    assert second.read("note")["text"] == SENT + "\n\nWhat about minors?"
    # Nothing goes before it was seen; a second press fills the same note.
    assert not workers.queue
    assert errands.again(row(first), "And who pays?").id == second.id
    second = row(second)
    assert second.read("note")["text"] == SENT + "\n\nAnd who pays?"
    errands.send(ines, second, second.read("note")["text"])
    workers.run()
    second = row(second)
    assert second.state == "back"
    # Under what the first one brought back.
    assert _db.session.get(Node, second.result_node_id).parent_id == (
        first.meaning_node_id)
    assert "And who pays?" in text_of(fake.requests[3])
    assert errands.view(row(first))["next_id"] == second.id


def test_the_page_forgets_a_deleted_result(ines, offer, workers, pages,  # noqa
                                           play):  # noqa: F811
    play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    errand = row(errand)
    assert errands.view(errand)["meaning"] == MEANING
    for node_id in (errand.result_node_id, errand.meaning_node_id):
        _db.session.get(Node, node_id).deleted_at = datetime.utcnow()
    _db.session.commit()
    shown = errands.view(row(errand))
    assert shown["result"] is None and shown["meaning"] == ""
    # And the errand itself goes with the entry where it was agreed.
    offer.deleted_at = datetime.utcnow()
    _db.session.commit()
    assert errands.own(ines, errand.id) is None


@pytest.mark.parametrize("change, code", [
    ({"plan": "free"}, "no_access"),
    ({"default_ai_usage": "none"}, "ai_off"),
])
def test_accounts_without_ai_are_told_so(app, ines, offer, workers, play,  # noqa
                                         monkeypatch, change, code):
    monkeypatch.setitem(app.config, "PAYMENTS_ENABLED", True)
    fake = play()
    for name, value in change.items():
        setattr(ines, name, value)
    _db.session.commit()
    with pytest.raises(errands.Refused) as e:
        errands.write(ines, offer)
    assert e.value.code == code and not fake.requests


def test_a_model_without_search(ines, offer, workers):  # noqa: F811
    offer.llm_model = ines.preferred_model = "claude-opus-3"
    _db.session.commit()
    with pytest.raises(errands.Refused) as e:
        errands.write(ines, offer)
    assert e.value.code == "no_search"


@pytest.mark.parametrize("copy, words", [
    (RULE, "The sentence stands in the text"),
    ("The page as the provider got it has another sentence.",
     "couldn't open the page to check")])
def test_a_page_that_turns_loore_away(
        ines, offer, workers, pages, play, copy, words):  # noqa: F811
    """The provider's opener read it: then its text is what the sentence is
    looked up in, and the page says so."""
    pages[LAW] = None
    play([ROUND[0], ROUND[1], ("page", LAW + "/#top", "Section 31a", copy),
          ENOUGH[-1]], says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    said = _db.session.get(Node, row(errand).result_node_id).get_content()
    assert words in said
    finding, = errands.view(row(errand))["result"]["findings"]
    assert finding["found"] == ("given" if copy == RULE else "unread")
    assert "given" not in finding


def test_the_download_leaves_out_what_was_deleted(
        ines, offer, workers, play):  # noqa: F811
    """The entry an errand was agreed under is deleted: neither the note nor
    what was left out of it stands in the download any more."""
    play(says(NOTE))
    errand = errands.write(ines, offer)
    workers.run()
    assert NOTE["note"]["want"] in "".join(errands.iter_export_part(ines))
    _db.session.get(Node, row(errand).node_id).deleted_at = (
        datetime.utcnow())
    _db.session.commit()
    assert "".join(errands.iter_export_part(ines)) == ""


def test_it_is_back_only_with_loores_words(
        ines, offer, workers, pages, play):  # noqa: F811
    """The answer alone misleads: until the words about it are there the
    errand is on its way and nothing calls the person."""
    play(ENOUGH, says(RESULT), says(
        "On 2 December you wrote that nobody is paid. Is it signed?"))
    errand = away(ines, offer, workers)
    while row(errand).step != "meaning":
        workers.step()
    assert row(errand).state == "away" and row(errand).result_node_id
    assert not UserNotification.query.count()
    workers.run()
    assert row(errand).state == "back"
    # One question is allowed in them.
    assert errands.view(row(errand))["meaning"].endswith("Is it signed?")
    assert UserNotification.query.one().title == "Your errand is back"


def test_words_that_never_come(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT))
    errand = away(ines, offer, workers)
    while row(errand).step != "meaning":
        workers.step()
    workers.queue.clear()
    workers.tasks.pick_up(datetime.utcnow() + timedelta(hours=13))
    assert alone(errand) and UserNotification.query.one()
