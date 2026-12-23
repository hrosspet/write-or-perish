"""What the books say of an errand's requests (A.240): an estimate of one
that still runs blocks nobody, one that nobody answered leaves no row, and a
private request that broke off is looked at again before it goes again."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.models import (
    APICostLog, Errand, Node, UserNotification, UserPrompt)
from backend.tests.errand_world import (  # noqa: F401
    DIARY, ENOUGH, MEANING, NOTE, REPLY, RESULT, ROUND, User, _db, alone,
    app, entry, ines, offer, pages, play, real_app, row, says, stop_during,
    text_of, workers)
from backend.tests.test_errand_run import away
from backend.utils import errands, spend

CLAUDE, GPT = "claude-opus-5.6", "gpt-6.3-astra"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    from backend import llm_providers as lp
    monkeypatch.setattr(lp, "STREAM_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr("time.sleep", lambda s: None)


def on(model, ines, offer):  # noqa: F811
    offer.llm_model = ines.preferred_model = model
    _db.session.commit()


def logs():
    return APICostLog.query.order_by(APICostLog.id).all()


@pytest.fixture
def ceiling(app, monkeypatch):  # noqa: F811
    """A ceiling for each account; returns the letters to the admin."""
    letters = []
    monkeypatch.setattr("backend.utils.email.send_user_spend_block_email",
                        lambda **k: letters.append(k["spend_usd"]))
    from backend.tasks import spend_monitor
    monkeypatch.setattr(spend_monitor, "enforce_user_cap", SimpleNamespace(
        apply_async=lambda **k: None))

    def at(usd):
        monkeypatch.setitem(app.config, "PER_USER_MONTHLY_LIMIT_USD", usd)
        return letters
    return at


# ── The ceiling of an account ───────────────────────────────────────────

@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_an_estimate_blocks_nobody(
        app, ines, offer, workers, pages, play, ceiling,  # noqa: F811
        model):
    on(model, ines, offer)
    letters, user_id, during = ceiling(0.3), ines.id, []

    def then(steps):
        def answer(request):
            with app.app_context():
                # Far above the ceiling, and it isn't looked at.
                during.append((
                    sum(c.running_microdollars or 0 for c in logs()),
                    spend.enforce_user_spend_cap(
                        user_id, app.config)["status"]))
                _db.session.rollback()
            return steps
        return answer
    play(*map(then, [ROUND + says(RESULT)] if model == GPT
              else [ENOUGH, says(RESULT)]), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert during[0][0] > 300_000 or model == CLAUDE
    assert {status for _, status in during} == {"ok"}
    errand = row(errand)
    assert errand.state == "back" and errand.meaning_node_id
    assert not spend.user_is_capped(user_id) and not letters
    assert all(c.running_microdollars is None and c.cost_microdollars
               for c in logs())


def test_the_real_cost_blocks_when_it_is_known(
        app, ines, offer, workers, pages, play, ceiling):  # noqa: F811
    letters = ceiling(0.02)
    fake = play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.step()
    assert spend.user_is_capped(ines.id) and len(letters) == 1
    workers.run()
    # What has begun already doesn't go on either.
    assert (row(errand).state, row(errand).error) == ("failed", "capped")
    assert len(fake.requests) == 1


def test_a_request_without_numbers_counts_with_its_estimate(
        app, ines, offer, workers, pages, play, ceiling):  # noqa: F811
    letters = ceiling(0.3)
    on(GPT, ines, offer)
    play(ROUND * 5 + [("break",)])
    errand = away(ines, offer, workers)
    workers.run()
    log, = logs()
    assert log.running_microdollars is None
    assert row(errand).cost_microdollars == log.cost_microdollars > 300_000
    assert spend.user_is_capped(ines.id) and len(letters) == 1


@pytest.mark.parametrize("found_by", ["the next worker", "the sweep"])
def test_a_killed_workers_request_counts_when_it_is_found(
        app, ines, offer, workers, pages, play, ceiling,  # noqa: F811
        monkeypatch, found_by):
    ceiling(3)
    errand = away(ines, offer, workers)

    def dead(*a, **k):
        raise KeyboardInterrupt()
    with monkeypatch.context() as m:
        m.setattr("backend.utils.web_requests.ask", dead)
        with pytest.raises(KeyboardInterrupt):
            workers.run()
    _db.session.rollback()
    log, = logs()
    estimate = log.running_microdollars
    assert log.cost_microdollars == 0 < estimate
    if found_by == "the sweep":
        errands.stop(row(errand))
        errands.count_lost()        # it may still be running
        assert logs()[0].cost_microdollars == 0
        log.created_at = datetime.utcnow() - timedelta(minutes=71)
        _db.session.commit()
        errands.count_lost()
    else:
        play(ENOUGH, says(RESULT), says(MEANING))
        workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
        workers.run()
        assert row(errand).state == "back"
    first = logs()[0]
    assert (first.cost_microdollars, first.running_microdollars) == (
        estimate, None)
    assert row(errand).cost_microdollars == sum(
        c.cost_microdollars for c in logs() if c.request_type == "errand")


def test_a_lower_number_takes_the_block_back(
        app, ines, offer, ceiling):  # noqa: F811
    """A request held for lost whose worker answers after all."""
    ceiling(1)
    errand = Errand(user_id=ines.id, node_id=offer.id, state="writing",
                    offer_node_id=offer.id, model_id=CLAUDE)
    _db.session.add(errand)
    _db.session.flush()
    log = errands.cost_row(errand, "errand_note",
                           {"cost_microdollars": 2_000_000})
    _db.session.commit()
    errands.count_lost(errand.id)
    assert spend.user_is_capped(ines.id)
    errands.settle(None, log.id, {"cost_microdollars": 100_000})
    assert not spend.user_is_capped(ines.id)


# ── What nobody answered ────────────────────────────────────────────────

@pytest.mark.parametrize("model", [CLAUDE, GPT])
@pytest.mark.parametrize("status", [400, 401, 429, 529])
def test_a_refused_private_request_leaves_no_row(
        ines, offer, workers, play, status, model):  # noqa: F811
    on(model, ines, offer)
    play(lambda request: status)
    errand = errands.write(ines, offer)
    workers.run()
    assert row(errand).state == "failed" and not logs()


def test_a_prompt_that_is_too_long_leaves_no_row():
    from backend.llm_providers import (
        PromptTooLongError, ProviderUnavailableError)
    from backend.utils.web_requests import unpaid

    def behind(error, cause):
        error.__cause__ = cause
        return error
    turned_down = Exception("prompt is too long")
    turned_down.status_code = 400
    assert unpaid(behind(PromptTooLongError(2, 1), turned_down))
    assert unpaid(behind(ProviderUnavailableError("X"),
                         behind(Exception(), turned_down)))
    assert not unpaid(ProviderUnavailableError("X"))
    assert not unpaid(behind(ProviderUnavailableError("X"), Exception()))


# ── A private request that broke off ────────────────────────────────────

@pytest.mark.parametrize("model", [CLAUDE, GPT])
@pytest.mark.parametrize("closed", [False, True])
def test_a_broken_note_is_looked_at_before_it_goes_again(
        app, ines, offer, workers, play, model, closed):  # noqa: F811
    on(model, ines, offer)
    user_id = ines.id

    def first(request):
        if closed:
            with app.app_context():
                User.query.filter_by(id=user_id).update(
                    {"default_ai_usage": "none"})
                _db.session.commit()
        return [("say", '{"inten'), ("break",)]
    fake = play(first, says(NOTE))
    errand = errands.write(ines, offer)
    workers.run()
    errand = row(errand)
    assert (errand.state, errand.error) == (
        ("failed", "ai_off") if closed else ("note", None))
    # Each request has its own row, the broken one by its estimate.
    assert len(fake.requests) == len(logs()) == (1 if closed else 2)
    assert all(c.cost_microdollars for c in logs())


@pytest.mark.parametrize("change", [{"deleted_at": datetime(2026, 12, 23)},
                                    {"ai_usage": "none"}])
def test_broken_words_on_a_result_that_is_closed_meanwhile(
        app, ines, offer, workers, pages, play, change):  # noqa: F811
    def first(request):
        with app.app_context():
            Node.query.filter_by(id=Errand.query.one().result_node_id).update(
                change)
            _db.session.commit()
        return [("say", "On 2"), ("break",)]
    fake = play(ENOUGH, says(RESULT), first, says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert len(fake.requests) == 3 == len(logs())
    assert row(errand).state == "back" and (
        alone(errand) or not row(errand).meaning_node_id)


# ── A provider that takes no withdrawn tools ────────────────────────────

def session(ines):  # noqa: F811
    """A session whose replies have tools: (Ines' entry, the reply)."""
    from backend.utils.context_artifacts import attach_context_artifacts
    prompt = UserPrompt(user_id=ines.id, prompt_key="textmode", title="Text",
                        generated_by="default")
    prompt.set_content("You are Loore.")
    _db.session.add(prompt)
    _db.session.flush()
    top = entry(ines, "You are Loore.")
    attach_context_artifacts(top.id, ines.id, prompt_record=prompt)
    said = entry(ines, DIARY, top)
    return said, entry(ines, REPLY, said, CLAUDE)


@pytest.mark.parametrize("whose, change, error", [
    ("nobody", {}, None), ("entry", {"ai_usage": "none"}, "entry_off"),
    ("entry", {"deleted_at": datetime(2026, 12, 23)}, None),
    ("account", {"default_ai_usage": "none"}, "ai_off")])
def test_without_tools_everything_is_read_again(
        app, ines, workers, play, whose, change, error):  # noqa: F811
    said, reply = session(ines)
    said_id, user_id = said.id, ines.id

    def first(request):
        assert request["body"].get("tools")
        with app.app_context():
            if whose == "entry":
                Node.query.filter_by(id=said_id).update(change)
            elif whose == "account":
                User.query.filter_by(id=user_id).update(change)
            _db.session.commit()
        return 400
    fake = play(first, says(NOTE))
    errand = Errand(user_id=user_id, node_id=reply.id, state="writing",
                    offer_node_id=reply.id, model_id=CLAUDE)
    _db.session.add(errand)
    _db.session.commit()
    workers.tasks.run_note(errand.id)
    # The request that was turned down leaves no row.
    assert len(logs()) == len(fake.requests) - 1
    assert "MARLENE" in text_of(fake.requests[0])
    assert row(errand).error == error
    if error:
        assert len(fake.requests) == 1
        return
    assert row(errand).state == "note"
    assert not fake.requests[1]["body"].get("tools")
    # What was deleted in between isn't in the second one.
    assert ("MARLENE" in text_of(fake.requests[1])) is (whose == "nobody")


# ── A result that is paid for ───────────────────────────────────────────

NO_PAGE = {**RESULT, "findings": [{"claim": "Known without a page."}]}


@pytest.mark.parametrize("result", [NO_PAGE, {**RESULT, "findings": []}, {
    **RESULT, "findings": [{"claim": "C", "url": "https://a.example",
                            "sentence": ""}]}])
def test_findings_without_a_page_to_look_in(
        ines, offer, workers, pages, play, result):  # noqa: F811
    play(ENOUGH, says(result), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    assert row(errand).state == "back" and row(errand).meaning_node_id


def test_a_failing_look_up_brings_the_result_unchecked(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    def fails(findings):
        raise MemoryError()
    monkeypatch.setattr("backend.utils.errand_quotes.look_up", fails)
    play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    workers.run()
    said = _db.session.get(Node, row(errand).result_node_id).get_content()
    assert RESULT["answer"] in said
    assert "Loore couldn't open the page to check the sentence." in said


def test_a_result_is_not_given_up_after_a_long_break(
        ines, offer, workers, pages, play):  # noqa: F811
    play(ENOUGH, says(RESULT), says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != "checking":
        workers.step()
    workers.queue.clear()
    workers.tasks.pick_up(datetime.utcnow() + timedelta(hours=13))
    assert row(errand).result_node_id and row(errand).step == "meaning"
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()
    assert row(errand).state == "back"


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_stopped_at_the_very_first_event(
        app, ines, offer, workers, pages, play, monkeypatch,  # noqa: F811
        model):
    """The provider has begun to answer, so it is paid."""
    on(model, ines, offer)
    fake = play([("say", "Looking"), ("wait", 0.2), ("say", "on")])
    errand = away(ines, offer, workers)
    stop_during(monkeypatch, 1)
    workers.run()
    assert row(errand).state == "stopped" and len(fake.requests) == 1
    log, = logs()
    assert log.cost_microdollars > 0 and log.running_microdollars is None


def test_a_request_over_the_turn_of_the_month(
        app, ines, offer, ceiling):  # noqa: F811
    ceiling(1)
    errand = Errand(user_id=ines.id, node_id=offer.id, state="writing",
                    offer_node_id=offer.id, model_id=CLAUDE)
    _db.session.add(errand)
    _db.session.flush()
    log = errands.cost_row(errand, "errand_note",
                           {"cost_microdollars": 2_000_000})
    log.created_at = spend.month_start() - timedelta(minutes=5)
    _db.session.commit()
    errands.settle(None, log.id, {"cost_microdollars": 1_100_000})
    assert spend.get_user_month_spend_microdollars(ines.id) == 1_100_000
    assert spend.user_is_capped(ines.id)


@pytest.mark.parametrize("step", ["rereading", "checking", "meaning"])
def test_given_up_after_its_session_was_deleted(
        app, ines, offer, workers, pages, play, monkeypatch,  # noqa: F811
        step):
    monkeypatch.setitem(app.config, "ERRAND_READ_AGAIN", True)
    play(ENOUGH, says(RESULT), says({"objections": []}), says(MEANING))
    errand = away(ines, offer, workers)
    while row(errand).step != step:
        workers.step()
    workers.queue.clear()
    for node_id in (offer.id, row(errand).result_node_id):
        if node_id:
            _db.session.get(Node, node_id).deleted_at = datetime.utcnow()
    _db.session.commit()
    for hours in (13, 26):
        workers.tasks.pick_up(datetime.utcnow() + timedelta(hours=hours))
    assert row(errand).state in ("stopped", "back")
    assert not row(errand).step and not workers.queue
    assert not UserNotification.query.count()
