"""What an errand costs, and what is locked while it is worked on (A.240):
no request that may be paid is ever without a cost row, nothing is paid
twice without the person, and no row is locked while the key service is
asked."""
import traceback
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import event

from backend.models import APICostLog, Errand, Node
from backend.tests.errand_world import (  # noqa: F401
    ENOUGH, LAW, MEANING, NOTE, QUESTIONS, RESULT, ROUND, RULE, SENT, _db,
    app, ines, offer, pages, play, real_app, row, says, stop_during, workers)
from backend.tests.test_errand_run import away
from backend.utils import errands

CLAUDE, GPT = "claude-opus-5.6", "gpt-6.3-astra"


def on(model, ines, offer):  # noqa: F811
    offer.llm_model = ines.preferred_model = model
    _db.session.commit()


def logs():
    return APICostLog.query.order_by(APICostLog.id).all()


# ── The cost row ────────────────────────────────────────────────────────

@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_the_cost_row_is_there_before_the_request(
        app, ines, offer, workers, pages, play, model):  # noqa: F811
    on(model, ines, offer)
    seen = []

    def then(steps):
        def answer(request):
            with app.app_context():
                seen.append([
                    (c.request_type, c.cost_microdollars > 0,
                     (c.running_microdollars or 0) > 0) for c in logs()])
                _db.session.rollback()
            return steps
        return answer
    play(then(says(NOTE)), *map(then, (
        [ROUND + says(RESULT)] if model == GPT else [ENOUGH, says(RESULT)])),
        then(says(MEANING)))
    errand = errands.write(ines, offer)
    workers.run()
    errands.send(ines, row(errand), SENT)
    workers.run()
    kinds = ["errand_note", *["errand"] * (1 if model == GPT else 2),
             "errand_meaning"]
    # Of the one that runs an estimate, beside the cost.
    assert seen == [[(kind, True, False) for kind in kinds[:n]]
                    + [(kinds[n], False, True)] for n in range(len(kinds))]
    # At the end the provider's numbers stand in every one of them.
    errand = row(errand)
    assert errand.requests == len(kinds) - 2
    price = app.config["SUPPORTED_MODELS"][model]
    for log in logs():
        assert log.cost_microdollars < 100_000
        assert log.input_tokens in (1000, 5000), log.input_tokens
    went = [c.cost_microdollars for c in logs()
            if c.request_type == "errand"]
    assert errand.cost_microdollars == sum(went)
    assert went[0] >= 5000 * price["input_price_per_mtok"]


def cut_off(monkeypatch, how):
    """What ends an OpenAI request after ten searches and ten pages."""
    if how == "break":
        return [("break",)]
    if how == "error":
        return [("fail", "tool_error")]
    stop_during(monkeypatch, 20)
    return [("say", "more"), ("wait", 0.2)] * 5


@pytest.mark.parametrize("how, state, error", [
    ("break", "failed", "broken"), ("error", "failed", "error"),
    ("stop", "stopped", None)])
def test_a_request_without_numbers_keeps_a_careful_estimate(
        app, ines, offer, workers, pages, play, monkeypatch,  # noqa: F811
        how, state, error):
    on(GPT, ines, offer)
    errand = away(ines, offer, workers)
    steps = ROUND * 10 + cut_off(monkeypatch, how)
    fake = play(steps, steps)
    workers.run()
    # Nobody begins it again: that would be paid a second time.
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()
    errand = row(errand)
    assert (errand.state, errand.error) == (state, error)
    assert len(fake.requests) == 1
    log, = logs()
    assert errand.cost_microdollars == log.cost_microdollars
    # What every step brings, its fee and a result.
    steps = errand.searches + errand.pages
    assert steps == 20 or how == "stop"
    assert log.input_tokens > steps * 5_600
    assert 80_000 * steps < log.cost_microdollars < 3_000_000


def test_what_was_never_answered_costs_nothing(
        ines, offer, workers, play, monkeypatch):  # noqa: F811
    monkeypatch.setattr("time.sleep", lambda s: None)
    on(GPT, ines, offer)
    fake = play(lambda request: 500)
    errand = away(ines, offer, workers)
    workers.run()
    # For the same reason it was tried once more, each time by the SDK too.
    assert (row(errand).state, row(errand).error) == ("failed", "provider")
    assert len(fake.requests) == 6
    assert not logs() and row(errand).cost_microdollars == 0


def test_the_note_that_no_provider_wrote_costs_nothing(
        ines, offer, workers, play, monkeypatch):  # noqa: F811
    monkeypatch.setattr("time.sleep", lambda s: None)
    play(lambda request: 400)
    errand = errands.write(ines, offer)
    workers.run()
    assert row(errand).state == "failed" and not logs()


# ── A killed worker ─────────────────────────────────────────────────────

def kill_at(workers, monkeypatch, step):  # noqa: F811
    """The worker dies when it writes down its *step*th step."""
    kept, seen = Errand.seal, []

    def seal(value):
        if isinstance(value, list) and value and "kind" in value[0]:
            seen.append(value)
            if len(seen) == step:
                raise KeyboardInterrupt()
        return kept(value)
    with monkeypatch.context() as m:
        m.setattr(Errand, "seal", staticmethod(seal))
        with pytest.raises(KeyboardInterrupt):
            workers.run()
    _db.session.rollback()


def picked_up(workers):  # noqa: F811
    workers.tasks.pick_up(datetime.utcnow() + timedelta(minutes=3))
    workers.run()


def test_an_openai_errand_whose_worker_died_is_not_begun_again(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    on(GPT, ines, offer)
    fake = play(ROUND * 9, ROUND + says(RESULT))
    errand = away(ines, offer, workers)
    kill_at(workers, monkeypatch, 12)
    # What it had cost until then stands there, by a careful estimate.
    log, = logs()
    assert (row(errand).cost_microdollars == log.running_microdollars
            > 800_000)
    picked_up(workers)
    assert (row(errand).cost_microdollars == logs()[0].cost_microdollars
            > 800_000)
    errand = row(errand)
    assert (errand.state, errand.error) == ("failed", "broken")
    assert errands.view(errand)["message"] == "The connection broke off."
    assert len(fake.requests) == 1 and len(logs()) == 1
    # The person may.
    assert errands.again(errand, "").state == "note"


def test_an_anthropic_errand_goes_on_with_the_right_steps(
        ines, offer, workers, pages, play, monkeypatch):  # noqa: F811
    fake = play(ROUND * 2 + [("pause",)], ROUND * 6, ENOUGH, says(RESULT),
                says(MEANING))
    errand = away(ines, offer, workers)
    workers.step()
    kill_at(workers, monkeypatch, 9)
    assert row(errand).searches + row(errand).pages == 4 + 8
    picked_up(workers)
    errand = row(errand)
    # Two rounds before the pause, one after it: what the killed request
    # had looked at isn't in the conversation and isn't shown.
    assert errand.state == "back"
    assert (errand.searches, errand.pages) == (3, 3)
    assert len(errand.read("trail")) == 6 and len(fake.requests) == 5
    said = _db.session.get(Node, errand.result_node_id).get_content()
    assert "Loore stopped searching" not in said
    # The killed one is paid and has its row.
    assert [c.request_type for c in logs()] == ["errand"] * 4 + [
        "errand_meaning"]


# ── Locks ───────────────────────────────────────────────────────────────

class KeyService:
    """Plays the key service and notes every call that is made while the
    session holds a locked or a changed row."""

    def __init__(self, monkeypatch):
        from backend.utils import encryption
        self.calls, self.locked, self.held = 0, [], []
        self._listeners = [
            ("do_orm_execute", self._read), ("after_flush", self._written),
            ("after_commit", self._free), ("after_rollback", self._free)]
        for name, listener in self._listeners:
            event.listen(_db.session, name, listener)
        monkeypatch.setenv("ENCRYPTION_DISABLED", "false")
        monkeypatch.setenv("GCP_KMS_KEY_NAME", "projects/x/k")
        monkeypatch.setattr(encryption, "_kms_call", self._call)
        encryption._clear_dek_cache()

    def _read(self, state):
        from backend.utils import encryption
        encryption._clear_dek_cache()       # every text is asked for anew
        if getattr(state.statement, "_for_update_arg", None) is not None:
            self.held.append("locked")

    def _written(self, session, context):
        self.held += [type(o).__name__ for o in session.dirty]

    def _free(self, session):
        self.held.clear()

    def _call(self, what, request):
        self.calls += 1
        if self.held:
            self.locked.append((what, self.held[0], [
                f"{f.name}:{f.lineno}" for f in traceback.extract_stack()
                if "errand" in f.filename][-4:]))
        if what == "encrypt":
            return SimpleNamespace(ciphertext=b"W" + request["plaintext"])
        return SimpleNamespace(plaintext=request["ciphertext"][1:])

    def end(self):
        for name, listener in self._listeners:
            event.remove(_db.session, name, listener)


@pytest.mark.parametrize("model", [CLAUDE, GPT])
def test_no_row_is_locked_while_the_key_service_is_asked(
        ines, offer, workers, pages, play, monkeypatch, model):  # noqa: F811
    on(model, ines, offer)
    went = ([ROUND + says(RESULT)] if model == GPT
            else [ROUND + [("pause",)], ENOUGH, says(RESULT)])
    play(says("no"), says("no"), says(QUESTIONS), says(NOTE), *went,
         says(MEANING))
    keys = KeyService(monkeypatch)
    try:
        errand = errands.write(ines, offer)
        workers.run()
        errands.write_again(ines, row(errand))
        workers.run()
        errands.answer(ines, row(errand), ["No"])
        workers.run()
        errands.edit(row(errand), "Another text", "Whether")
        errands.send(ines, row(errand), SENT)
        workers.run()
        assert row(errand).state == "back"
        new = errands.again(row(errand), "The town's own rule")
        errands.again(row(errand), "")
        errands.remove(row(new))
        errands.remove(row(errand))
    finally:
        keys.end()
    assert keys.locked == [] and keys.calls > 30


# ── The key service doesn't answer ──────────────────────────────────────

@pytest.mark.parametrize("model", ["claude-opus-5.6", GPT])
@pytest.mark.parametrize("fails", [1, 3])
def test_a_result_is_encrypted_once_more(
        ines, offer, workers, pages, play, monkeypatch, model,  # noqa: F811
        fails):
    """It is paid for, so it isn't lost and not asked for again."""
    on(model, ines, offer)
    monkeypatch.setattr(workers.tasks, "SEAL_WAITS", (0, 0, 0))
    fake = play(ROUND + says(RESULT), says(MEANING))
    errand, kept, failed = away(ines, offer, workers), Errand.seal, []

    def seal(value):
        if isinstance(value, dict) and "answer" in value and (
                len(failed) < fails):
            failed.append(1)
            raise ConnectionError("the key service")
        return kept(value)
    monkeypatch.setattr(Errand, "seal", staticmethod(seal))
    workers.run()
    assert row(errand).state == "back" and len(failed) == fails
    assert len(fake.requests) == 2
