"""A look back that is there before anybody asks (utils/year_ahead, A.232;
docs/YOUR-YEAR.md, "Ready in advance"): for whom Loore makes one by itself
and when, that it makes one only, who carries the cost, and what the person
sees when it fails. The model is a script; the clock is played."""
import types
from datetime import datetime, timedelta

import pytest

from backend.llm_providers import ProviderAccountError
from backend.models import APICostLog, YearReview
from backend.routes.terms import CURRENT_TERMS_VERSION
from backend.tasks import year as task
from backend.tests.test_sign_in_links import real_app, _db, User  # noqa: F401
from backend.tests.test_your_year import (  # noqa: F401
    ENTRIES, Script, app, client, draft, entry, hold, ines, nothing_waits,
    queue, redis, run_of, verdict, whats_new)
from backend.utils import year_ahead as ya
from backend.utils import year_entries as ye
from backend.utils import year_making as ym
from backend.utils import year_page as yp
from backend.utils.system_accounts import get_years_system_user


@pytest.fixture
def clock(monkeypatch):
    """2 January 2027, noon in UTC, until a test sets ``now``."""
    clock = types.SimpleNamespace(now=datetime(2027, 1, 2, 12))
    monkeypatch.setattr(ye, "now_local", lambda user, now=None: ye.local(
        now or clock.now, ye.zone_of(user)))
    monkeypatch.setattr(ya, "datetime", types.SimpleNamespace(
        utcnow=lambda: clock.now))
    return clock


@pytest.fixture
def sent(monkeypatch):
    """What goes to the background queue: (task, its arguments)."""
    sent = []
    for name in ("make_ahead", "make_years"):
        monkeypatch.setattr(task, name, types.SimpleNamespace(
            delay=lambda *args, _name=name: sent.append((_name, *args))))
    return sent


@pytest.fixture
def ready(app, ines, redis, clock, sent):  # noqa: F811
    """Everything a making of Loore's own needs; returns the account."""
    ines.accepted_terms_version = CURRENT_TERMS_VERSION
    _db.session.commit()
    return ines


def person(name, entries=ENTRIES, **columns):
    user = User(username=name, twitter_id=f"t-{name}", **{
        **dict(approved=True, plan="alpha", timezone="Europe/Berlin",
               default_ai_usage="train", preferred_model="claude-opus-5.5",
               accepted_terms_at=datetime.utcnow(),
               accepted_terms_version=CURRENT_TERMS_VERSION), **columns})
    _db.session.add(user)
    _db.session.commit()
    for at, text in entries:
        entry(user, at, text)
    return user


def rows(user, year=2026):
    return [(r.state, r.by_itself) for r in YearReview.query.filter_by(
        user_id=user.id, year=year).order_by(YearReview.id)]


def run_command(sent, year=2026):  # noqa: F811
    """The command's work, message after message; whose turn it was."""
    ya.start_command(year)
    turns = []
    while sent:
        name, *args = sent.pop(0)
        assert name == "make_years"
        turns.append((args[2] if len(args) > 2 else 0,
                      task.next_of_all(*args)))
    return turns


# ── For whom, and when ──────────────────────────────────────────────────

def test_somebody_with_a_whole_year_gets_one(app, ready):  # noqa: F811
    assert ya.why_not(ready, 2026) is None


def _without_ai(app, user, monkeypatch):  # noqa: F811
    user.default_ai_usage = "none"


def _off_the_plan(app, user, monkeypatch):  # noqa: F811
    user.plan = "free"


def _not_approved(app, user, monkeypatch):  # noqa: F811
    user.approved = False


def _held(app, user, monkeypatch):  # noqa: F811
    from backend.utils import hidden_rows
    monkeypatch.setattr(hidden_rows, "account_on_hold",
                        lambda user_id: user_id == user.id)


def _replies_paused(app, user, monkeypatch):  # noqa: F811
    from backend.utils import subscriptions
    monkeypatch.setattr(subscriptions, "ai_replies_allowed",
                        lambda user: False)


def _importing(app, user, monkeypatch):  # noqa: F811
    from backend.utils import conversation_stash
    monkeypatch.setattr(conversation_stash, "running_job",
                        lambda user_id: "job")


def _over_the_limit(app, user, monkeypatch):  # noqa: F811
    from backend.utils import spend
    monkeypatch.setattr(spend, "user_is_capped", lambda user, now=None: True)


def _no_key(app, user, monkeypatch):  # noqa: F811
    for name in ("ANTHROPIC_API_KEY_CHAT", "ANTHROPIC_API_KEY"):
        monkeypatch.setitem(app.config, name, "")


def _part_of_a_year(app, user, monkeypatch):  # noqa: F811
    from backend.models import Node
    Node.query.filter(Node.created_at < datetime(2026, 6, 30)).delete()


@pytest.mark.parametrize("change,why", [
    (_without_ai, "no_access"), (_off_the_plan, "no_access"),
    (_not_approved, "no_access"), (_held, "no_access"),
    (_replies_paused, "no_access"), (_importing, "importing"),
    (_over_the_limit, "capped"), (_no_key, "no_model"),
    (_part_of_a_year, "no_year")])
def test_the_gates_of_background_work_hold(
        app, ready, monkeypatch, change, why):  # noqa: F811
    model = Script(monkeypatch)
    change(app, ready, monkeypatch)
    _db.session.commit()
    assert ya.why_not(ready, 2026) == why
    assert ya.why_not(ready, 2026, look=True) == why
    task.ahead(ready.id, 2026)
    assert rows(ready) == [] and model.requests == []


@pytest.mark.parametrize("key,value", [
    ("YEAR_V1", False), ("PROFILE_UPDATES_PAUSED", True)])
def test_switched_off_or_paused_nothing_begins(
        app, ready, client, sent, monkeypatch, key, value):  # noqa: F811
    monkeypatch.setitem(app.config, key, value)
    whats_new(client)
    assert sent == []
    assert task.ahead(ready.id, 2026) == "nothing to do"
    assert task.next_of_all(2026, "t") == "switched off"
    result = app.test_cli_runner().invoke(args=["make-years", "2026"])
    assert result.exit_code != 0 and "Nothing starts" in result.output
    assert sent == [] and rows(ready) == []


def test_not_before_the_year_is_over_where_the_person_is(
        app, ready, client, clock, sent):  # noqa: F811
    west = person("west", timezone="America/Los_Angeles")
    clock.now = datetime(2026, 12, 31, 22, 59)      # 23:59 in Berlin
    whats_new(client)
    assert sent == [] and ya.next_one(2026) is None
    clock.now = datetime(2027, 1, 1, 3)
    assert ya.is_over(ready, 2026) and not ya.is_over(west, 2026)
    whats_new(client)
    assert sent == [("make_ahead", ready.id, 2026)]
    assert ya.next_one(2026)[0] == ready.id
    assert ya.next_one(2026, ready.id) is None
    assert task.ahead(west.id, 2026) == "nothing to do"


def test_an_older_year_is_made_at_the_button_only(
        app, ready, client, clock, sent):  # noqa: F811
    for month in range(1, 9):
        entry(ready, f"2025-0{month}-03T20:00", "A day of that year.")
    clock.now = datetime(2026, 12, 29, 12)
    assert ye.span(ready, 2025)["kind"] == "year"
    whats_new(client)
    assert sent == []


# ── At an opening ───────────────────────────────────────────────────────

def test_an_opening_begins_it_once_and_whats_new_shows_it(
        app, ready, client, sent, redis, clock, monkeypatch):  # noqa: F811
    assert "year-2026" not in whats_new(client)
    assert sent == [("make_ahead", ready.id, 2026)]
    whats_new(client)
    assert len(sent) == 1       # the second opening asks nothing
    Script(monkeypatch, draft(), verdict())
    assert task.ahead(*sent.pop()[1:]) == "done"
    assert rows(ready) == [("done", True)]
    assert "year-2026" in whats_new(client)
    redis.advance(ya.AGAIN_AFTER.total_seconds() + 1)
    whats_new(client)
    assert sent == []
    # The message delivered a second time.
    assert task.ahead(ready.id, 2026) == "made"


def test_without_redis_an_opening_begins_nothing(
        app, ready, client, sent, monkeypatch):  # noqa: F811
    from backend.utils import run_locks

    def away():
        raise ConnectionError("Redis")
    monkeypatch.setattr(run_locks, "_client", away)
    assert client.get("/api/updates").status_code == 200
    assert sent == []


@pytest.mark.parametrize("accepted", ["an older one", None])
def test_nothing_begins_before_the_current_terms_are_accepted(
        app, ready, client, sent, monkeypatch, accepted):  # noqa: F811
    """Not by the command, not at an opening, not by a message that lay
    in the queue. Once they have accepted, an opening begins it."""
    late = person("late")
    ready.accepted_terms_version = accepted
    _db.session.commit()
    assert ya.why_not(ready, 2026) == "terms"
    assert ya.next_one(2026)[0] == late.id
    assert rows(ready) == []
    whats_new(client)
    assert sent == [] and task.ahead(ready.id, 2026) == "terms"
    out = app.test_cli_runner().invoke(args=["make-years", "2026", "--look"])
    assert "Left out: 1 (have not accepted the current terms" in out.output
    ready.accepted_terms_version = CURRENT_TERMS_VERSION
    _db.session.commit()
    whats_new(client)
    Script(monkeypatch, draft(), verdict())
    assert task.ahead(*sent.pop()[1:]) == "done"


def test_loore_opens_when_the_queue_is_gone(
        app, ready, client, sent, monkeypatch):  # noqa: F811
    def gone(*_):
        raise ConnectionError("the queue")
    whole = task.make_ahead.delay
    monkeypatch.setattr(task.make_ahead, "delay", gone)
    assert client.get("/api/updates").status_code == 200
    monkeypatch.setattr(task.make_ahead, "delay", whole)
    whats_new(client)
    assert len(sent) == 1


# ── The command ─────────────────────────────────────────────────────────

def test_the_command_makes_them_one_after_the_other(
        app, ready, clock, sent, monkeypatch):  # noqa: F811
    quiet = person("quiet", ENTRIES[:-1])       # last wrote in October
    imported = person("imported", ENTRIES[:-1])
    entry(imported, "2026-12-20T10:00", "A post.", origin="twitter")
    late = person("late")
    out = app.test_cli_runner().invoke(args=["make-years", "2026", "--look"])
    assert out.exit_code == 0, out.output
    assert "Wrote in the last 30 days: 2 people, about $" in out.output
    assert "When they next open Loore: 2 people, about $" in out.output
    assert "nothing was started" in out.output
    assert "ines" not in out.output and "late" not in out.output
    assert sent == [] and YearReview.query.count() == 0
    Script(monkeypatch, draft(), verdict(), draft(), verdict())
    assert run_command(sent) == [
        (0, "done"), (ready.id, "done"), (late.id, "nobody is left")]
    assert rows(ready) == rows(late) == [("done", True)]
    assert rows(quiet) == rows(imported) == []
    out = app.test_cli_runner().invoke(args=["make-years", "2026"])
    assert "Left out: 2 (have one already)." in out.output
    assert "Nobody to make one for now." in out.output and sent == []


def test_the_command_can_be_given_again_while_it_goes_on(
        app, ready, sent, monkeypatch):  # noqa: F811
    late = person("late")
    result = app.test_cli_runner().invoke(args=["make-years", "2026"])
    assert "Started in the background queue" in result.output
    Script(monkeypatch, draft(), verdict(), draft(), verdict())
    assert task.next_of_all(*sent.pop()[1:]) == "done"
    old = sent.pop()
    ya.start_command(2026)
    new = sent.pop()
    assert task.next_of_all(*old[1:]) == "the command was given again"
    assert sent == []
    assert task.next_of_all(*new[1:]) == "done"
    assert rows(ready) == rows(late) == [("done", True)]


def test_one_that_breaks_does_not_stop_the_others(
        app, ready, sent, monkeypatch):  # noqa: F811
    late = person("late")

    def breaks(_text):
        raise MemoryError("not a refusal")
    monkeypatch.setattr(ym.Making, "_log_cost", breaks)
    Script(monkeypatch, draft())
    ya.start_command(2026)
    with pytest.raises(Exception):
        task.next_of_all(*sent.pop()[1:])
    assert rows(ready) == [("failed", True)]
    assert sent[0][1] == 2026 and sent[0][3] == ready.id
    # Somebody whose gates can't be read is passed over.
    whole = ya.why_not
    monkeypatch.setattr(ya, "why_not", lambda user, year: (
        1 / 0 if user.id == ready.id else whole(user, year)))
    assert ya.next_one(2026)[0] == late.id


def test_it_stops_when_the_provider_refuses_loores_account(
        app, ready, sent, monkeypatch):  # noqa: F811
    """Nobody loses a try by it."""
    person("late")
    from backend import llm_providers
    monkeypatch.setattr(
        llm_providers, "note_account_failure",
        lambda e, provider, model=None: ProviderAccountError(
            provider, "credit", model))

    def refused(_text):
        raise RuntimeError("no credit")
    Script(monkeypatch, refused)
    assert run_command(sent) == [(0, "account")]
    assert YearReview.query.count() == 0


# ── One only ────────────────────────────────────────────────────────────

def test_of_two_that_begin_at_one_moment_one_does(
        app, ready, client, queue):  # noqa: F811
    assert ya.begin(ready.id, 2026) is not None
    assert ya.begin(ready.id, 2026) is None
    # A press meanwhile finds the one that goes on.
    page = client.post("/api/year/2026/start").get_json()
    assert page["run"]["state"] == "waiting" and queue == []
    assert rows(ready) == [("waiting", True)]


def test_it_makes_room_for_the_person_s_own(
        app, ready, redis, monkeypatch):  # noqa: F811
    run_of(ready, year=2025, state="running", started_at=datetime.utcnow())
    assert ya.begin(ready.id, 2026) is None
    YearReview.query.delete()
    _db.session.commit()
    model = Script(monkeypatch)
    hold(redis, ready, "a press of a year deleted since")
    assert task.ahead(ready.id, 2026) == "running elsewhere"
    assert rows(ready) == [] and model.requests == []


def test_who_deleted_theirs_gets_no_other_by_itself(
        app, ready, client, redis, sent, monkeypatch):  # noqa: F811
    Script(monkeypatch, draft(), verdict())
    task.ahead(ready.id, 2026)
    page = client.delete("/api/year/2026").get_json()
    assert page["review"] is None and page["run"] is None
    redis.advance(ya.AGAIN_AFTER.total_seconds() + 1)
    whats_new(client)
    assert sent == [] and task.ahead(ready.id, 2026) == "deleted"
    assert run_command(sent) == [(0, "nobody is left")]
    # The button works, and what it makes can be deleted like any other.
    from backend.tests.test_your_year import made
    made(app, ready, monkeypatch)
    assert client.get("/api/year/2026").get_json()["review"]
    client.delete("/api/year/2026")
    assert rows(ready) == [("deleted", False)]
    assert YearReview.query.one().content is None


# ── Who carries the cost ────────────────────────────────────────────────

def test_its_cost_is_loore_s_and_the_button_s_is_the_person_s(
        app, ready, monkeypatch):  # noqa: F811
    Script(monkeypatch, draft(), verdict())
    assert task.ahead(ready.id, 2026) == "done"
    loore = get_years_system_user()
    costs = APICostLog.query.all()
    assert {(c.user_id, c.request_type, c.request_ref) for c in costs} == {
        (loore.id, "year_review", "year:2026")}
    assert len(costs) == 2 and all(c.cost_microdollars > 0 for c in costs)
    assert loore.approved is False and loore.monthly_spend_limit_usd == 0
    from backend.tests.test_your_year import made
    made(app, ready, monkeypatch)
    assert APICostLog.query.filter_by(user_id=ready.id).count() == 2


def test_the_estimate_is_near_what_the_rows_say(
        app, ready, monkeypatch):  # noqa: F811
    """A short year, and one longer than the chat model reads itself."""
    from backend.models import Node
    short = ym.estimated_microdollars(ready, 2026)
    assert 100_000 < short < 400_000
    for node in Node.query.all():
        node.token_count = 20_000
    _db.session.commit()
    long = ym.estimated_microdollars(ready, 2026)
    assert short < long < 2_000_000


# ── When it fails ───────────────────────────────────────────────────────

def no_answer(_text):
    raise RuntimeError("the model is away")


def test_a_failure_is_silent_and_tried_again_once(
        app, ready, client, clock, redis, sent, monkeypatch):  # noqa: F811
    def fails():
        whats_new(client)
        assert sent.pop() == ("make_ahead", ready.id, 2026)
        Script(monkeypatch, no_answer)
        assert task.ahead(ready.id, 2026) == "model"
        row = YearReview.query.order_by(YearReview.id.desc()).first()
        row.created_at = clock.now
        _db.session.commit()
        page = client.get("/api/year/2026").get_json()
        assert page["run"] is None and page["review"] is None
        assert "year-2026" not in whats_new(client)

    def later(**time):
        clock.now += timedelta(**time)
        redis.advance(timedelta(**time).total_seconds())
    fails()
    later(hours=11)
    assert task.ahead(ready.id, 2026) == "later"
    whats_new(client)
    assert sent == []
    later(hours=2)
    fails()
    later(days=3)
    whats_new(client)
    # Asked, and answered from the rows: no third one.
    assert task.ahead(ready.id, 2026) == "failed"
    assert rows(ready) == [("failed", True)] * 2
    # Closing the message of an own press leaves the count as it is.
    run_of(ready, state="failed", error="model")
    client.delete("/api/year/2026/failed")
    assert rows(ready) == [("failed", True)] * 2


def test_one_that_failed_and_was_tried_again_is_shown(
        app, ready, client, clock, monkeypatch):  # noqa: F811
    run_of(ready, state="failed", error="model", by_itself=True,
           created_at=clock.now - timedelta(hours=13))
    Script(monkeypatch, draft(), verdict())
    assert task.ahead(ready.id, 2026) == "done"
    assert client.get("/api/year/2026").get_json()["review"]


def test_nothing_else_is_waited_for_while_a_row_is_held(
        app, ready, client, sent, nothing_waits, monkeypatch):  # noqa: F811
    get_years_system_user()
    Script(monkeypatch, draft(), verdict())
    assert task.ahead(ready.id, 2026) == "done"
    client.delete("/api/year/2026")
    assert yp.newest(ready.id, 2026) is None
    assert run_command(sent) == [(0, "nobody is left")]
    assert "Redis" in nothing_waits
