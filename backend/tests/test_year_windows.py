"""A long year (YEAR_V1, A.232; utils/year_windows): read whole in windows,
as provider batches when Loore makes it in advance and with ordinary
requests on the button; what happens to an entry between the sending of a
batch and its answer; refusals, a full queue, a lost worker, a second try.

The model is played by ``Reader``: it answers from what stands in its
request and nothing else. The provider's batches are played by
``Provider``. No request leaves the tests."""
import json
import re
from collections import Counter
from datetime import datetime, timedelta

import pytest

from backend.models import (
    AnthropicBatchDeletion, APICostLog, Node, YearBatchJob, YearReview)
from backend.tasks import year as task
from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db)
from backend.tests.test_year_ahead import (  # noqa: F401
    clock, paid, ready, sent)
from backend.tests.test_your_year import (  # noqa: F401
    app, client, ines, node_with, q, queue, redis)
from backend.utils import spend
from backend.utils import year_ahead as ya
from backend.utils import year_making as ym
from backend.utils import year_page as yp
from backend.utils import year_windows as yw
from backend.utils.llm_batch import (
    CollectedResults, SubmittedBatches, _convert_messages_for_anthropic)

WISH = "This year the greenhouse gets a second door."
DOOR = "The greenhouse has its second door since this morning."
ASIDE = "Marit came in through the greenhouse, from the garden side."
FILLER = ("Rain in the morning, the tram was late again and the soup was too "
          "salty. ") * 20


def year_of(user, tokens):
    """Give *user* a year of about *tokens* of the model's tokens: a wish in
    January, what came of it in November, a sentence in passing in May."""
    Node.query.filter_by(user_id=user.id).delete()
    from backend.utils.tokens import approximate_token_count
    one = ym._in_model_tokens(approximate_token_count(
        f"Entry 1000. {FILLER}") + 15, None, "claude-opus-5.5")
    count = tokens // one
    said = {1: WISH, count // 3: ASIDE, count - count // 8: DOOR}
    for i in range(count):
        at = datetime(2026, 1, 1, 8) + timedelta(
            minutes=i * 364 * 1440 // count)
        text = f"Entry {i}. {FILLER}{said.get(i, '')}"
        node = Node(user_id=user.id, human_owner_id=user.id,
                    node_type="user", privacy_level="private",
                    ai_usage="chat", created_at=at, updated_at=at,
                    token_count=approximate_token_count(text))
        node.set_content(text)
        _db.session.add(node)
    _db.session.commit()
    return count


ENTRY = re.compile(r"^\[(\d+)\] \w+ \d+ \w+ \d{4}, \d\d:\d\d(?: \(.+\))?\n",
                   re.M)


def entries_in(text):
    """{number: text} of the entries a request carries."""
    if "<entries>" not in text:
        return {}
    body = text.split("<entries>\n")[1].split("\n</entries>")[0]
    marks = list(ENTRY.finditer(body))
    return {int(m[1]): body[m.end():(marks[i + 1].start() if i + 1 < len(
        marks) else len(body))].strip() for i, m in enumerate(marks)}


def note(kind, number, words, **more):
    return {"kind": kind, "entries": [number], "note": f"Note on {number}.",
            "quotes": [q(number, words)] if words else [], **more}


class Reader:
    """Plays the person's model."""

    def __init__(self, monkeypatch, fails=()):
        self.windows, self.told, self.joins = [], [], []
        self.writers, self.texts, self.options = [], [], []
        self.checked = []
        # {number of the window: what it does instead of answering}
        self.fails = dict(fails)
        self.live = []
        monkeypatch.setattr(ym, "_call_model", self)

    def __call__(self, model_id, messages, api_keys, user_id, **options):
        assert api_keys["anthropic"] == "k-chat"
        assert model_id == "claude-opus-5.5"
        text = "\n".join(b["text"] for m in messages for b in m["content"])
        self.live.append(text)
        self.options.append(options)
        answer = self.answer(text)
        if isinstance(answer, Exception):
            raise answer
        return result(answer)

    def answer(self, text):
        self.texts.append(text)
        part = re.search(r"This is part (\d+) of (\d+) of the entries", text)
        if part:
            return self.window(int(part[1]) - 1, text)
        if "This time you do not see the entries" in text:
            return self.join(text)
        if 'Then write "Your 2026"' in text:
            return self.write(text)
        self.checked.append(text)
        return {"pieces": dict.fromkeys(
            re.findall(r"^\((\d+)\) ", text, re.M), "ok"), "join": []}

    def window(self, i, text):
        fail = self.fails.pop(i, None)
        if fail is not None:
            return fail
        there = entries_in(text)
        self.windows.append((i, sorted(there)))
        told = re.search(r"\[(\d+)\] \w+: \"" + re.escape(WISH), text)
        self.told.append((i, bool(told)))
        notes, wish = [], int(told[1]) if told else None
        for n, said in there.items():
            if WISH in said:
                notes.append(note("wish", n, WISH))
                wish = n
            if DOOR in said:
                notes.append(note("came_of", n, DOOR, of=wish))
            if ASIDE in said:
                notes.append(note("aside", n, ASIDE))
        notes.append(note("happened", min(there), None))
        return {"topics": [{"topic": "the greenhouse", "notes": notes,
                            "about": ["greenhouse", "Marit"]}]}

    def join(self, text):
        self.joins.append(text)
        lines = re.findall(r"^\[(\d+)\] \d+ \w+ \(([^)]*)\)", text, re.M)
        wishes = [int(n) for n, kind in lines if kind == "a wish"]
        rest = [int(n) for n, kind in lines if "wish [" in kind
                or kind == "said in passing"]
        return {"topics": [{"name": "the greenhouse",
                            "entries": sorted(wishes + rest)}],
                "wishes": [{"wish": n, "with": rest} for n in wishes],
                "together": []}

    def write(self, text):
        self.writers.append(text)
        there = entries_in(text)

        def where(words):
            return next((n for n, t in there.items() if words in t), None)
        wish, door = where(WISH), where(DOOR)
        said = [f"{before}: [[{n}|{words}]] {{{n}}}" for before, n, words in (
            ("You wanted a door", wish, WISH), ("Later", door, DOOR)) if n]
        return "## The greenhouse\n\n" + (
            " ".join(said) or f"It rained. {{{min(there)}}}"
        ) + "\n\nQuestion: none"


def result(answer, **more):
    return {"content": answer if isinstance(answer, str)
            else json.dumps(answer), "input_tokens": 100_000,
            "output_tokens": 4_000, **more}


class Provider:
    """Plays the batches of the provider."""

    def __init__(self, monkeypatch, reader):
        self.reader, self.batches, self.cancelled = reader, {}, []
        self.ends, self.refuses = True, None
        # Applied to the results of the next batch that ends.
        self.change = lambda results: results
        from backend.utils import anthropic_batch_deletion, user_purge
        monkeypatch.setattr(yw, "batch_submit", self.submit)
        monkeypatch.setattr(yw, "batch_check_and_collect", self.collect)
        monkeypatch.setattr(
            user_purge, "_cancel_provider_batch",
            lambda key, batch_id, **_: self.cancelled.append(batch_id))
        monkeypatch.setattr(
            anthropic_batch_deletion, "delete_collected_batches",
            lambda *_: None)

    def submit(self, requests, keys, phase=None):
        out = SubmittedBatches()
        if self.refuses:
            getattr(out, self.refuses).add("anthropic")
            return out
        [(provider, some)] = requests.items()
        assert provider == "anthropic" and keys["anthropic"] == "k-chat"
        out[provider] = f"b{len(self.batches) + 1}"
        # As the real one sends them: of a list of blocks only the first.
        self.batches[out[provider]] = {}
        for r in some:
            system, [message] = _convert_messages_for_anthropic(
                r["messages"])
            assert r["model_id"] == "claude-opus-5.5" and r["one_shot"]
            self.batches[out[provider]][r["custom_id"]] = (
                system[0]["text"] + "\n" + message["content"])
        return out

    def collect(self, ids, keys, cancelled=()):
        [(key, batch_id)] = ids.items()
        if not self.ends:
            return {}, dict(ids), {}
        results = CollectedResults()
        if batch_id not in cancelled:
            for cid, text in self.batches[batch_id].items():
                answer = self.reader.answer(text)
                if isinstance(answer, dict) and "content" in answer:
                    results[cid] = answer
                elif not isinstance(answer, Exception):
                    results[cid] = result(answer)
        return self.change(results), {}, {}


@pytest.fixture
def year(app, ready, queue, monkeypatch):  # noqa: F811
    """(reader, provider) for the person of ``ready``."""
    monkeypatch.setitem(app.config, "SUBSCRIPTION_SPEND_LIMIT_USD_STANDARD",
                        10)
    # The tests' SQLite has one connection for all threads.
    monkeypatch.setattr(yw, "AT_ONCE", 1)
    reader = Reader(monkeypatch)
    return reader, Provider(monkeypatch, reader)


def row_of(user):
    return YearReview.query.filter_by(user_id=user.id).order_by(
        YearReview.id.desc()).populate_existing().first()


def minute(queue):  # noqa: F811
    """What a minute of the beat does, and the worker after it."""
    before = len(queue)
    yw.collect()
    _db.session.expire_all()
    return [task.make(row_id) for row_id in queue[before:]]


def on_the_button(user):
    row = YearReview(user_id=user.id, year=2026, state="waiting")
    _db.session.add(row)
    _db.session.commit()
    return task.make(row.id)


def is_whole(user):
    [section] = yp.shown(user, row_of(user))["sections"]
    return yp.plain_text(section).startswith(
        f"You wanted a door: \u201c{WISH}\u201d Later: \u201c{DOOR}\u201d")


# ── Sizes ───────────────────────────────────────────────────────────────

SIZES = [(150_000, 2), (500_000, 5), (1_600_000, 16)]


def check_windows(reader, count, parts):
    """Every entry was read, once, and the later windows knew the wish."""
    numbers = Counter(n for _i, some in reader.windows for n in some)
    assert numbers == Counter(range(1, count + 1))
    assert len(reader.windows) in (parts, parts + 1)
    first = max(1, len(reader.windows) // yw.SHARES)
    assert dict(reader.told) == {
        i: i >= first for i in range(len(reader.windows))}
    assert len(reader.joins) == len(reader.writers) == 1
    assert all(f"Part {i + 1}: the greenhouse" in reader.joins[0]
               for i in range(len(reader.windows)))
    # The writer has the notes, the wish and what came of it, ten months
    # later, and the sentence in passing; and it is one request's size.
    [writer] = reader.writers
    assert all(s in writer for s in (WISH, DOOR, ASIDE, "Note on"))
    # The second reader has the notes too.
    assert "Note on" in reader.checked[0]
    assert len(entries_in(writer)) < count


@pytest.mark.parametrize("tokens,parts", SIZES)
def test_on_the_button_every_entry_is_read(
        app, ready, year, tokens, parts):  # noqa: F811
    reader, provider = year
    count = year_of(ready, tokens)
    assert on_the_button(ready) == "done"
    check_windows(reader, count, parts)
    row = row_of(ready)
    assert is_whole(ready) and row.work is None
    page = yp.shown(ready, row)
    assert page["in_part"] and not page["left_out"] and not page["unread"]
    assert provider.batches == {} and len(
        json.loads(row.read_nodes)) == count
    assert {c.request_ref for c in APICostLog.query.all()} == {"year:2026"}
    # The windows and the joining request ask for no prompt cache.
    assert reader.options.count({"one_shot": True}) == len(
        reader.windows) + 1


@pytest.mark.parametrize("tokens,parts", SIZES)
def test_in_advance_the_windows_are_two_batches(
        app, ready, year, queue, tokens, parts):  # noqa: F811
    reader, provider = year
    count = year_of(ready, tokens)
    assert task.ahead(ready.id, 2026) == "batched"
    assert row_of(ready).state == "batched" and reader.live == []
    assert minute(queue) == ["batched"]
    assert minute(queue) == ["done"]
    assert minute(queue) == []
    check_windows(reader, count, parts)
    assert is_whole(ready)
    # Only the joining request, the writer and the second reader are
    # ordinary requests.
    assert len(provider.batches) == 2 and len(reader.live) == 3
    jobs = YearBatchJob.query.all()
    assert {j.status for j in jobs} == {"collected"}
    assert {i["outcome"] for j in jobs for i in j.items} == {"read"}
    assert {r.batch_id for r in AnthropicBatchDeletion.query.all()} == {
        "b1", "b2"}
    ref = spend.ahead_ref(2026, row_of(ready).id)
    costs = APICostLog.query.all()
    assert {(c.user_id, c.request_ref) for c in costs} == {(ready.id, ref)}
    assert len(costs) == len(reader.windows) + 3
    prices = sorted({c.cost_microdollars for c in costs})
    assert prices[0] * 2 == prices[1]       # a window at half the price
    # It counts, and the limit is raised by it.
    total = sum(c.cost_microdollars for c in costs)
    assert total > 1_000_000
    assert spend.limit_raised_now(ready, app.config) == total


def test_the_windows_are_whole_entries_of_about_one_size(
        app, ready):  # noqa: F811
    year_of(ready, 450_000)
    making = ym.Making(ready, 2026)
    from backend.utils import year_entries as ye
    entries = ye.collect(ready, 2026)
    work = yw._planned(making, entries, False)
    row = YearReview(user_id=ready.id, year=2026)
    long = yw.LongYear(making, row, entries, work)
    sizes = [sum(map(making.size, long._window(i)))
             for i in range(long.parts)]
    assert len(sizes) == 5
    assert max(sizes) - min(sizes) < 3 * making.size(entries[0])
    assert max(sizes) < yw.WINDOW_TOKENS


def test_above_what_one_making_reads_the_longest_imports_go(
        app, ready, year, monkeypatch):  # noqa: F811
    year_of(ready, 150_000)
    big = Node.query.order_by(Node.id.desc()).first()
    big.origin = "markdown"
    big.set_content("Imported. " + FILLER * 8)
    _db.session.commit()
    monkeypatch.setattr(ym, "MAX_TOKENS", 151_000)
    assert on_the_button(ready) == "done"
    assert yp.shown(ready, row_of(ready))["left_out"] is True
    assert not any("Imported." in t for t in year[0].texts)


# ── Between sending and answer ──────────────────────────────────────────

def _delete(node):
    node.deleted_at = datetime.utcnow()


def _close(node):
    node.ai_usage = "none"


def _edit(node):
    node.set_content(node.get_content().replace("Entry", "Diary entry"))


@pytest.mark.parametrize("change", [_delete, _close, _edit])
def test_a_note_goes_when_its_entry_changed_since_it_was_read(
        app, ready, year, queue, change):  # noqa: F811
    """The wish was read in the first batch and changes before the answer
    is there: no later window hears of it, and neither does the writer."""
    reader, _provider = year
    year_of(ready, 250_000)
    assert task.ahead(ready.id, 2026) == "batched"
    change(node_with(WISH))
    _db.session.commit()
    assert minute(queue) == ["batched"]
    assert not any(told for _i, told in reader.told)
    # The door is read in the second one, and closed before its answer.
    change(node_with(DOOR))
    _db.session.commit()
    minute(queue)
    [join] = reader.joins
    assert WISH not in join and "(a wish)" not in join
    assert "what came of a wish" not in join and "in passing" in join
    # An edited entry may be read by the writer, as it is now; a closed or
    # deleted one is in no request.
    for text in (join, *reader.live):
        for words in (WISH, DOOR):
            assert words not in text or change is _edit


def test_an_entry_closed_after_the_joining_request_is_in_no_later_one(
        app, ready, year, monkeypatch):  # noqa: F811
    reader, _provider = year
    year_of(ready, 150_000)
    real = reader.join

    def join(text):
        answer = real(text)
        _close(node_with(DOOR))
        _db.session.commit()
        return answer
    monkeypatch.setattr(reader, "join", join)
    assert on_the_button(ready) == "done"
    [writer] = reader.writers
    assert DOOR not in writer and WISH in writer
    assert "what came of a wish" not in writer


def test_a_year_deleted_while_a_batch_runs_is_cancelled_and_booked(
        app, ready, year, queue):  # noqa: F811
    _reader, provider = year
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    yp.delete(ready.id, 2026)
    provider.ends = False
    assert minute(queue) == [] and minute(queue) == []
    assert provider.cancelled == ["b1"]         # asked once
    assert YearBatchJob.query.one().status == "pending"
    # What ran before the cancel landed is paid for.
    provider.ends = True
    provider.change = lambda _r: CollectedResults(
        {f"year-{YearBatchJob.query.one().review_id}-0": result("{}")})
    assert minute(queue) == []
    assert APICostLog.query.one().user_id == ready.id
    assert YearBatchJob.query.one().status == "collected"
    assert [r.state for r in YearReview.query.all()] == ["deleted"]


def _ai_off(user, _app):
    user.default_ai_usage = "none"


def _another_provider(user, app):  # noqa: F811
    app.config["OPENAI_API_KEY_CHAT"] = "k-openai"
    user.preferred_model = "gpt-6.2-astra"


@pytest.mark.parametrize("change", [_ai_off, _another_provider])
def test_a_batch_nobody_may_send_any_more_is_cancelled(
        app, ready, year, queue, monkeypatch, change):  # noqa: F811
    _reader, provider = year
    monkeypatch.setitem(app.config, "OPENAI_API_KEY_CHAT", None)
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    change(ready, app)
    _db.session.commit()
    assert minute(queue) in (["ai_off"], ["stopped"])
    assert provider.cancelled == ["b1"] and len(provider.batches) == 1
    assert row_of(ready).state == "failed"


# ── Refusals, limits, restarts ──────────────────────────────────────────

def test_a_window_the_model_declines_is_left_out_and_told(
        app, ready, year, queue):  # noqa: F811
    reader, _provider = year
    reader.fails = {2: result("", refused=True)}
    year_of(ready, 500_000)
    task.ahead(ready.id, 2026)
    assert minute(queue) + minute(queue) == ["batched", "done"]
    assert sorted(i for i, _n in reader.windows) == [0, 1, 3, 4]
    assert is_whole(ready) and yp.shown(ready, row_of(ready))["unread"]


@pytest.mark.parametrize("by_itself", [True, False])
def test_when_too_much_is_declined_it_stops(
        app, ready, year, queue, by_itself):  # noqa: F811
    reader, _provider = year
    reader.fails = {1: result("", refused=True), 2: result(
        "", refused=True)}
    if not by_itself:
        # An ordinary request says so the same way.
        reader.fails = {i: RuntimeError("no") for i in (1, 2)}
    year_of(ready, 500_000)
    if by_itself:
        task.ahead(ready.id, 2026)
        assert minute(queue) + minute(queue) == ["batched", "declined"]
    else:
        assert on_the_button(ready) == "model"


def test_one_request_that_failed_is_asked_again_ordinarily(
        app, ready, year, queue):  # noqa: F811
    reader, provider = year
    reader.fails = {3: "This is no JSON."}
    year_of(ready, 500_000)
    task.ahead(ready.id, 2026)
    assert minute(queue) + minute(queue) == ["batched", "done"]
    assert len(provider.batches) == 2 and len(reader.live) == 4
    assert "This is part 4 of" in reader.live[0] and is_whole(ready)


def test_what_is_read_stays_for_the_second_try(
        app, ready, year, queue, clock):  # noqa: F811
    """Most of the second batch fails: the run stops, silently. The next
    try reads only what is missing."""
    reader, provider = year
    count = year_of(ready, 500_000)
    task.ahead(ready.id, 2026)
    assert minute(queue) == ["batched"]
    provider.change = lambda r: CollectedResults(
        {k: v for k, v in r.items() if k.endswith("-4")})
    assert minute(queue) == ["model"]
    provider.change = lambda r: r
    row = row_of(ready)
    assert (row.state, row.error) == ("failed", "model") and row.work
    row.created_at = clock.now
    _db.session.commit()
    assert ya.why_not(ready, 2026) == "later"
    row.created_at -= ya.AGAIN_AFTER
    _db.session.commit()
    done = [i for i, _n in reader.windows]
    assert sorted(done) == [0, 1, 2, 3, 4]
    reader.windows.clear()
    reader.told.clear()
    assert task.ahead(ready.id, 2026) == "batched"
    assert minute(queue) == ["done"]
    assert sorted(i for i, _n in reader.windows) == [1, 2, 3]
    assert is_whole(ready)
    # The work went over to the second one.
    assert [bool(r.work) for r in YearReview.query.order_by(
        YearReview.id).all()] == [False, False]
    assert len(json.loads(row_of(ready).read_nodes)) == count


@pytest.mark.parametrize("why", ["account_refused", "queue_full"])
def test_a_provider_that_takes_no_batch_costs_nobody_a_try(
        app, ready, year, queue, why):  # noqa: F811
    _reader, provider = year
    year_of(ready, 150_000)
    provider.refuses = why
    for _time in range(ya.TRIES + 1):
        assert task.ahead(ready.id, 2026) == "account"
    provider.refuses = None
    assert task.ahead(ready.id, 2026) == "batched"


@pytest.mark.parametrize("how", ["queue_full", "transient_failures"])
def test_a_batch_in_which_nothing_ran_costs_nobody_a_try(
        app, ready, year, queue, how):  # noqa: F811
    _reader, provider = year
    year_of(ready, 150_000)

    def nothing_ran(results):
        out = CollectedResults()
        getattr(out, how).update(
            results if how == "transient_failures" else {"anthropic"})
        return out
    task.ahead(ready.id, 2026)
    provider.change = nothing_ran
    assert minute(queue) == []
    row = row_of(ready)
    assert (row.state, row.error) == ("failed", yp.ACCOUNT)
    provider.change = lambda r: r
    assert task.ahead(ready.id, 2026) == "batched"


def test_a_batch_that_never_ends_is_given_up(
        app, ready, year, queue):  # noqa: F811
    _reader, provider = year
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    provider.ends = False
    job = YearBatchJob.query.one()
    job.submitted_at -= timedelta(hours=26)
    _db.session.commit()
    # One window: asked for with an ordinary request, then the next batch.
    assert minute(queue) == ["batched"]
    assert YearBatchJob.query.order_by(
        YearBatchJob.id).first().status == "abandoned"


def test_an_answer_is_taken_once_and_whole(
        app, ready, year, queue, monkeypatch):  # noqa: F811
    """Two collectors at a time, and one whose worker dies half way."""
    _reader, provider = year
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    job = YearBatchJob.query.one()
    results, _pending, _ = provider.collect({"anthropic": "b1"}, {})
    add_all = _db.session.add_all
    monkeypatch.setattr(_db.session, "add_all", lambda _rows: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        yw._take(job, results, "collected")
    monkeypatch.setattr(_db.session, "add_all", add_all)
    _db.session.rollback()
    assert YearBatchJob.query.one().status == "pending"
    assert row_of(ready).state == "batched"
    assert APICostLog.query.count() == 0
    assert yw._take(YearBatchJob.query.one(), results, "collected")
    assert not yw._take(YearBatchJob.query.one(), results, "collected")
    assert APICostLog.query.count() == 1 and len(queue) == 1


def test_a_run_whose_message_or_worker_was_lost_is_settled(
        app, ready, year, queue, redis):  # noqa: F811
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    yw.collect()
    [row_id] = queue
    row = row_of(ready)
    # Asked for a day ago; its batch ended a moment ago.
    row.created_at -= timedelta(days=1)
    _db.session.commit()
    assert yp.settle(row).state == "waiting"
    row.started_at -= yp.SENT_AGAIN_AFTER + timedelta(seconds=1)
    _db.session.commit()
    yw.collect()
    assert queue == [row_id, row_id]
    assert task.make(row_id) == "batched"
    # A batched row without a batch: nothing would ever send it on.
    YearBatchJob.query.filter_by(status="pending").delete()
    _db.session.commit()
    yw.collect()
    assert (row_of(ready).state, row_of(ready).error) == (
        "failed", "stopped")


def test_the_pause_switch_stops_the_next_batch(
        app, ready, year, queue, monkeypatch):  # noqa: F811
    _reader, provider = year
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    monkeypatch.setitem(app.config, "PROFILE_UPDATES_PAUSED", True)
    assert minute(queue) == ["account"] and len(provider.batches) == 1
    monkeypatch.setitem(app.config, "PROFILE_UPDATES_PAUSED", False)
    assert task.ahead(ready.id, 2026) == "batched"
    assert minute(queue) == ["done"]


def test_somebody_who_reaches_their_limit_meanwhile_still_gets_it(
        app, ready, year, queue):  # noqa: F811
    ready.monthly_spend_limit_usd = 10
    year_of(ready, 150_000)
    task.ahead(ready.id, 2026)
    paid(ready, 12)
    spend.enforce_user_spend_cap(ready.id, app.config,
                                 send_email=lambda **_: None)
    assert spend.user_is_capped(ready)
    assert minute(queue) + minute(queue) == ["batched", "done"]


def test_a_making_on_the_button_that_read_nothing_keeps_nothing(
        app, ready, year, client):  # noqa: F811
    reader, _provider = year
    year_of(ready, 150_000)
    reader.fails = {0: RuntimeError("the model is away")}
    assert on_the_button(ready) == "model" and row_of(ready).work is None
    assert "Nothing was saved" in client.get(
        "/api/year/2026").get_json()["run"]["message"]


def test_what_was_declined_is_asked_once_more(
        app, ready, year, queue, clock):  # noqa: F811
    reader, _provider = year
    year_of(ready, 500_000)
    reader.fails = {i: result("", refused=True) for i in (1, 2)}
    task.ahead(ready.id, 2026)
    assert minute(queue) + minute(queue) == ["batched", "declined"]
    row_of(ready).created_at = clock.now - ya.AGAIN_AFTER
    _db.session.commit()
    assert task.ahead(ready.id, 2026) == "batched"
    assert minute(queue) == ["done"] and is_whole(ready)
    assert not yp.shown(ready, row_of(ready))["unread"]


def test_a_making_on_the_button_goes_on_where_it_stopped(
        app, ready, year, client):  # noqa: F811
    reader, _provider = year
    year_of(ready, 500_000)
    reader.fails = {4: RuntimeError("the model is away")}
    assert on_the_button(ready) == "model"
    # Those that were out with it are kept.
    before = [i for i, _n in reader.windows]
    assert 0 in before and 4 not in before
    # The page says so, also after the person closed the message.
    run = client.get("/api/year/2026").get_json()["run"]
    assert "is kept for a few days" in run["message"]
    assert "Nothing was saved" not in run["message"]
    assert client.delete("/api/year/2026/failed").get_json()["run"] is None
    assert row_of(ready).work
    assert on_the_button(ready) == "done"
    after = [i for i, _n in reader.windows]
    assert sorted(after) == [0, 1, 2, 3, 4] and is_whole(ready)


def test_what_a_failed_run_read_goes_after_some_days(
        app, ready, year):  # noqa: F811
    reader, _provider = year
    year_of(ready, 150_000)
    reader.fails = {1: RuntimeError("the model is away")}
    on_the_button(ready)
    assert yw.drop_old_work() == 0 and row_of(ready).work
    row = row_of(ready)
    row.started_at -= yw.KEEP_WORK
    _db.session.commit()
    assert yw._left_by_a_failed_run(row, "anthropic") is None
    assert yw.drop_old_work() == 1 and row_of(ready).work is None


# ── The page, the command, what is said ─────────────────────────────────

def test_the_page_says_that_a_long_year_takes_longer(
        app, ready, year, client, queue):  # noqa: F811
    assert client.get("/api/year/2026").get_json()["long"] is False
    year_of(ready, 150_000)
    assert client.get("/api/year/2026").get_json()["long"] is True
    task.ahead(ready.id, 2026)
    run = client.get("/api/year/2026").get_json()["run"]
    assert (run["state"], run["in_advance"], run["long"]) == (
        "batched", True, True)
    # The button answers with the one under way; another year is free.
    page = client.post("/api/year/2026/start").get_json()
    assert page["run"]["state"] == "batched" and queue == []
    node = Node.query.first()
    for month in range(1, 7):
        _db.session.add(Node(
            user_id=ready.id, human_owner_id=ready.id, node_type="user",
            privacy_level="private", ai_usage="chat", content=node.content,
            created_at=datetime(2025, month, 1), token_count=100))
    _db.session.commit()
    assert client.post("/api/year/2025/start").status_code == 202


def test_the_command_tells_sizes_and_both_costs(
        app, ready, year):  # noqa: F811
    from backend.year_cli import make_years_command
    year_of(ready, 1_600_000)
    one = ym.estimate(ready, 2026)
    assert 1_500_000 < one["tokens"] < 1_610_000
    # By hand: 16 windows and 16 answers, the joining request, the writer
    # and the second reader.
    assert one["button"] / 1e6 == pytest.approx(9.4, abs=0.1)
    assert one["ahead"] / 1e6 == pytest.approx(5.3, abs=0.1)
    Node.query.update({"created_at": Node.created_at})
    lately = Node.query.order_by(Node.id.desc()).first()
    lately.created_at = datetime.utcnow()
    _db.session.commit()
    out = app.test_cli_runner().invoke(
        make_years_command, ["2026", "--look"], obj=None).output
    assert re.search(r"1,\d{3},\d{3} tokens: \$\d\.\d\d in advance, "
                     r"\$\d+\.\d\d on the button", out), out
    assert ready.username not in out


def test_a_note_holds_only_with_entries_and_words_that_are_there(app):
    from backend.tests.test_your_year import _entry
    now = {3: _entry(3, "The shed gets a door."), 9: _entry(9, "Rain.")}
    one = {"kind": "wish", "entries": [3], "note": " A  door. ",
           "quotes": [q(3, "The shed gets a door."), q(3, "Never said.")]}
    got = yw._note(one, now)
    assert got["text"] == "A door." and len(got["quotes"]) == 1
    # A wish has its sentence, or it is told as what it is: a note.
    assert yw._note({**one, "quotes": []}, now)["kind"] == "happened"
    assert yw._note({**one, "kind": "came_of", "of": 9}, now)["of"] == 9
    for bad in ({"entries": []}, {"entries": [3, 4]}, {"entries": "3"},
                {"note": ""}, {"note": None}):
        assert yw._note({**one, **bad}, now) is None
    assert yw._named([{"topics": [{"notes": [{"entries": ["12", 7, None],
                                              "of": 3}]}]}]) == {3, 7, 12}


def test_the_writer_may_write_from_a_note():
    """Also about an entry that is not in its request; and it is told who
    people are."""
    from backend.tests.test_your_year import _entry
    from backend.utils import year_text as yt
    entries = {n: _entry(n, f"Entry {n}. The hall is cold.")
               for n in range(1, 6)}

    def noted(kind, number, *more):
        return {"kind": kind, "numbers": [number, *more], "of": None,
                "text": f"Note on {number}.", "when": entries[number].when,
                "quotes": [{"number": number, "words": "The hall is cold."}]}
    found = {"entries": entries, "topics": [{"notes": [
        noted("happened", 1, 2), noted("happened", 3)]}, {"notes": [
            noted("who", 4), noted("who", 1)]}]}
    text, known = yw._for_the_writer(found, [("the hall", [1])], [[1, 5]],
                                     {1})
    assert sorted(known) == [1, 2, 4]
    hall, who = text.split("Who else and what else is in the entries:")
    assert "[1, 2] 1 January (happened): Note on 1." in hall
    assert "Note on 4." in who and "Note on 1." not in who
    # A sentence of theirs only from an entry the request carries.
    assert hall.count('"The hall is cold."') == 2 and "cold" not in who
    piece = yt.looked_up({"parts": ["Two saw it."], "numbers": [2]}, known)
    assert piece["faults"] == []
    assert yt.looked_up({**piece, "numbers": [3]}, known)["faults"]


@pytest.mark.parametrize("shape", [
    lambda n: [str(n), 99999], lambda n: n, lambda n: f"{n} (a letter)",
    lambda n: [f"{n} (pasted)"], lambda n: [{"entry": n}],
    lambda n: {str(n): "a letter"}])
def test_words_that_are_not_the_persons_are_told_and_never_quoted(
        app, ready, year, monkeypatch, shape):  # noqa: F811
    """A window names the entries that hold somebody else's words: the
    writer is told of them, and code refuses every quote from one."""
    reader, _provider = year
    year_of(ready, 150_000)
    seen = []
    window = reader.window

    def with_foreign(i, text):
        answer = window(i, text)
        seen.extend(n for n, t in entries_in(text).items() if DOOR in t)
        return {**answer, "not_own": shape(seen[0]) if seen else None}
    monkeypatch.setattr(reader, "window", with_foreign)
    assert on_the_button(ready) == "done"
    [door] = seen
    [writer] = reader.writers
    # Told as a fact, without the sentence, in the notes.
    assert f"Note on {door}." in writer
    assert f"Note on {door}. \"" not in writer
    assert re.search(rf"^\[{door}\] .* \(holds words that are not the "
                     r"person's: quote nothing from it\)$", writer, re.M)
    # The played writer quoted it all the same.
    [checked] = reader.checked
    assert "stand in an entry that holds other people's words too" in checked
    [section] = yp.shown(ready, row_of(ready))["sections"]
    text = yp.plain_text(section)
    assert WISH in text and DOOR not in text


def test_the_parts_know_each_others_names(
        app, ready, year, monkeypatch):  # noqa: F811
    """The later windows hear who was named before them, and the writer who
    has more than one name, as long as the notes behind it hold."""
    reader, _provider = year
    year_of(ready, 150_000)
    window, join, windows, first = reader.window, reader.join, [], []

    def with_who(i, text):
        answer = window(i, text)
        windows.append(text)
        number = min(entries_in(text))
        first.append(number)
        answer["topics"][0]["notes"].append(
            {**note("who", number, None), "note": f"Marit {i} is a friend."})
        return answer

    def with_people(text):
        return {**join(text), "people": [
            {"name": "Marit", "also": ["Maret", "Merit"], "who": "a friend",
             "entries": first[:2]},
            {"name": "Tom", "also": ["Thom"], "entries": [first[0], 99999]},
            {"name": "Eva", "also": ["Ewa"], "entries": []},
            {"name": "Quentin", "entries": first[:1]}, "x", None]}
    monkeypatch.setattr(reader, "window", with_who)
    monkeypatch.setattr(reader, "join", with_people)
    assert on_the_button(ready) == "done"
    assert "Marit 0 is a friend." not in windows[0]
    assert "- Marit 0 is a friend." in windows[1]
    [writer] = reader.writers
    assert ("The names in the notes:\n- Marit (also Maret, Merit): a friend"
            "\n\n") in writer
    assert not re.search("Thom|Ewa|Quentin", writer)
    # One of its entries is gone: so is the name.
    found = {"entries": {}, "topics": []}
    told, _known = yw._for_the_writer(found, [], [], set(), [
        {"numbers": {1}, "text": "Marit"}])
    assert "Marit" not in told


@pytest.mark.parametrize("change", [_delete, _close, _edit])
def test_the_name_of_a_topic_goes_with_its_entries(
        app, ready, year, monkeypatch, change):  # noqa: F811
    """A name the model gave can say what the entry said that is gone: no
    later request has it."""
    reader, _provider = year
    year_of(ready, 150_000)
    join = reader.join

    def then_change(text):
        answer = join(text)
        change(next(n for n in Node.query.all()
                    if DOOR in n.get_content()))
        _db.session.commit()
        return answer
    monkeypatch.setattr(reader, "join", then_change)
    assert on_the_button(ready) == "done"
    assert "Part 2: the greenhouse" in reader.joins[0]
    [writer] = reader.writers
    assert "A topic\n[" in writer and "\nthe greenhouse\n" not in writer
    found = {"topics": [{"part": 1, "name": "", "about": ["door"],
                         "notes": []}], "wishes": {}}
    assert "door" not in yw._told(found)
    assert yw._noted(found["topics"]) == "Part 1: A topic"
