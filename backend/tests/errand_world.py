"""What the errand tests share (A.240): Ines and the session in which Loore
offered an errand, both providers played by fake_web_provider, and the
workers run by hand, one task after the other."""
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from backend.tests import fake_redis
from backend.tests.fake_web_provider import FakeProvider
from backend.tests.test_sign_in_links import (  # noqa: F401
    real_app, _db, User)
from backend.models import Draft, Errand, Node, UserArtifact
from backend.utils import errand_text as et

LAW = "https://law.example/31a"
RULE = "Who works without pay is liable only for intent and gross negligence."
OFFER = "I could find out what you would be liable for, before you sign."
REPLY = ("The form has been lying there since the second.\n\n### Errand\n\n"
         + OFFER)
DIARY = "Moved the town's form to the left side of the table. MARLENE rang."
NOTE = {
    "intention": "The café gets a second key",
    "questions": [],
    "note": {"want": "What is one person liable for who signs a town's form "
                     "for a repair evening?",
             "bring": "The answer first, with its sources.",
             "know": ["Germany", "Nobody is paid"],
             "hers": "Whether you sign."},
    "left_out": ["the name of your town", "that you have put it back twice"]}
QUESTIONS = {"intention": "", "questions": ["Is there a club behind it?"],
             "note": None, "left_out": []}
SENT = ("What is one person liable for who signs a town's form for a repair "
        "evening?\n\nThe answer first, with its sources.\n\n"
        "- Germany\n- Nobody is paid")
RESULT = {
    "answer": "Only for intent and gross negligence.",
    "sure": "Quite sure: it is the text of the law.",
    "findings": [{"claim": "Unpaid helpers are liable for little.",
                  "url": LAW, "title": "Section 31a", "sentence": RULE}],
    "not_found": ["The town's own rule."],
    "draft": "Dear Ms [name],\nI can sign the form if [...].",
    "next": "Whether you sign."}
MEANING = "On 2 December you wrote that nobody is paid. That is this case."

ROUND = [("say", "The rule on people who work without pay"),
         ("search", "liability volunteers", [(LAW, "31a")]),
         ("say", "The text of the rule itself"),
         ("page", LAW, "Section 31a", RULE)]
ENOUGH = ROUND + [("say", "I have what I need.")]


def says(value):
    return [("say", value if isinstance(value, str)
             else json.dumps(value, ensure_ascii=False))]


@pytest.fixture
def app(real_app, monkeypatch):  # noqa: F811
    from backend.tasks import errands as tasks, llm_completion
    for name, value in {
            "ERRANDS_V1": True, "ERRANDS_FOR_ALL": True,
            # One request more in every play: test_errand_reread has it on.
            "ERRAND_READ_AGAIN": False,
            "ANTHROPIC_API_KEY_CHAT": "k-chat",
            "ANTHROPIC_API_KEY_TRAIN": "k-train",
            "OPENAI_API_KEY_CHAT": "k-chat",
            "OPENAI_API_KEY_TRAIN": "k-train"}.items():
        monkeypatch.setitem(real_app.config, name, value)
    monkeypatch.setattr(tasks, "flask_app", real_app)
    monkeypatch.setattr(llm_completion, "flask_app", real_app)
    with real_app.app_context():
        yield real_app


@pytest.fixture
def ines(app):
    user = User(username="ines", twitter_id="t-ines", approved=True,
                plan="alpha", timezone="Europe/Berlin",
                default_ai_usage="chat", preferred_model="claude-opus-5.6",
                accepted_terms_at=datetime.utcnow())
    _db.session.add_all([user, User(username="model",
                                    twitter_id="llm-model")])
    _db.session.flush()
    wishes = UserArtifact(
        user_id=user.id, kind="intentions", title="Intentions",
        generated_by="claude-opus-5.6")
    wishes.set_content("1. The café gets a second key")
    _db.session.add(wishes)
    _db.session.commit()
    return user


def entry(user, text, parent=None, model=None, **columns):
    by = User.query.filter_by(username="model").one() if model else user
    node = Node(user_id=by.id, human_owner_id=user.id, llm_model=model,
                node_type="llm" if model else "user",
                parent_id=parent.id if parent else None,
                **{"privacy_level": "private", "ai_usage": "chat",
                   **columns})
    if model:
        node.llm_task_status = "completed"
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


@pytest.fixture
def offer(ines):
    """The reply that ends with an offer, under Ines' entry."""
    said = entry(ines, DIARY)
    node = entry(ines, REPLY, said, "claude-opus-5.6", tool_calls_meta=(
        json.dumps([{"name": "propose_errand", "status": "success",
                     "apply_status": "pending_approval"}])))
    draft = Draft(user_id=ines.id, parent_id=node.id, label="errand_pending")
    draft.set_content("")
    _db.session.add(draft)
    _db.session.commit()
    return node


class Workers:
    """The queue: what was handed to a worker, run one by one."""

    def __init__(self, app, monkeypatch):
        from backend.tasks import errands as tasks
        self.app, self.tasks, self.queue = app, tasks, []
        self.redis = fake_redis.install(monkeypatch)
        # The tasks themselves: other test files replace Celery by a mock.
        for name, run in (("write_note", tasks.run_note),
                          ("go", tasks.run_step)):
            monkeypatch.setattr(tasks, name, SimpleNamespace(
                delay=lambda errand_id, run=run: self.queue.append(
                    (run, errand_id))))

    def step(self):
        run, errand_id = self.queue.pop(0)
        run(errand_id)
        _db.session.expire_all()

    def run(self, most=20):
        while self.queue:
            assert most, "it goes round in circles"
            most -= 1
            self.step()


@pytest.fixture
def workers(app, monkeypatch):
    return Workers(app, monkeypatch)


@pytest.fixture
def pages(monkeypatch):
    """The pages of the web as the code that looks sentences up finds
    them: {address: text or None}."""
    from backend.tasks import errands as tasks
    from backend.utils import errand_quotes as eq
    known = {LAW: RULE}
    look_up = eq.look_up

    def read(url):
        text = known.get(url)
        return None if text is None else eq.bare(text)
    monkeypatch.setattr(tasks.errand_quotes, "look_up",
                        lambda findings: look_up(findings, read=read))
    return known


@pytest.fixture
def play(monkeypatch):
    fakes = []

    def start(*plays):
        fake = FakeProvider(plays[0] if len(plays) == 1 and callable(plays[0])
                            else plays).start()
        for name, value in fake.environment.items():
            monkeypatch.setenv(name, value)
        fakes.append(fake)
        return fake
    yield start
    for fake in fakes:
        fake.stop()


def stop_during(monkeypatch, look):
    """The person presses "Stop" while a request runs: at the worker's
    *look*-th look, in its own thread (both share one connection here)."""
    from backend.utils import errands, web_requests
    monkeypatch.setattr(web_requests, "STOP_CHECK_SECONDS", 0.0)
    looks, refusal = [], errands.refusal

    def looked(errand, user, cap=True):
        if not cap:
            looks.append(1)
            if len(looks) == look:
                errands.stop(Errand.query.one())
        return refusal(errand, user, cap)
    monkeypatch.setattr(errands, "refusal", looked)


def row(errand):
    return _db.session.get(Errand, getattr(errand, "id", errand),
                           populate_existing=True)


def alone(errand):
    """It is back, and in the place of Loore's words stands one sentence."""
    errand = row(errand)
    said = _db.session.get(Node, errand.meaning_node_id or 0)
    return errand.state == "back" and said is not None and (
        said.parent_id == errand.result_node_id
        and said.get_content() == et.ALONE)


def text_of(request):
    """Every word of a request that a model reads."""
    return json.dumps(request["body"], ensure_ascii=False)
