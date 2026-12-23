"""A person's own Home page (OWN_HOME_V1, A.234; docs/OWN-HOME.md).

What is held here: the request that writes a page holds the wish and
nothing else of the person's, a page reads only what it names and what was
agreed to, a question must stand in the code, the page stays out of every
prompt and list, and nothing exists while the setting is off. No model is
called.
"""
import json
import os
import re
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("TWITTER_API_KEY", "fake")
os.environ.setdefault("TWITTER_API_SECRET", "fake")
for _name in ("celery", "celery.utils", "celery.utils.log", "celery.result"):
    sys.modules.setdefault(_name, MagicMock())

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["flask_login", "backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    APICostLog, Node, OwnHome, OwnHomeProposal, User, UserArtifact, UserTodo,
)
from backend.utils import own_home  # noqa: E402

MODEL = "claude-test"
SCRIPT = """
const ask = 'What did you hear today?';
async function start() {
  loore.show('<h1>' + ask + '</h1><button data-do="rec">Record</button>');
  const all = await loore.intentions();
  loore.show('<p>' + loore.esc(all[0].title) + '</p>');
}
loore.on('rec', () => loore.record({ question: ask }));
start();
"""


def page(reads="intentions", js=SCRIPT, css="h1 { font-weight: 300 }"):
    return (f'<meta name="reads" content="{reads}">\n<style>\n{css}\n'
            f"</style>\n<script>{js}</script>\n")


def answer(code, says="The question stands at the top."):
    return f"<say>\n{says}\n</say>\n<page>\n{code}</page>"


@pytest.fixture
def app():
    import backend.celery_app  # noqa: F401
    from flask_login import LoginManager
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", SECRET_KEY="test",
        TESTING=True, OWN_HOME_V1=True, DEFAULT_LLM_MODEL=MODEL,
        SUPPORTED_MODELS={MODEL: {
            "provider": "anthropic", "api_model": MODEL,
            "display_name": "Claude Test"}})
    _db.init_app(app)
    login = LoginManager(app)

    @login.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    from backend.routes.artifacts import artifacts_bp
    from backend.routes.log import log_bp
    from backend.routes.own_home import own_home_bp
    app.register_blueprint(own_home_bp, url_prefix="/api/own-home")
    app.register_blueprint(artifacts_bp, url_prefix="/api/artifacts")
    app.register_blueprint(log_bp, url_prefix="/api")
    with app.app_context():
        _db.create_all()
        for name in ("ines", "other"):
            _db.session.add(User(username=name, plan="alpha", approved=True,
                                 default_ai_usage="chat"))
        _db.session.commit()
        yield app
        _db.session.rollback()
        _db.drop_all()


@pytest.fixture
def model(app, monkeypatch):
    """The job with a stand-in for the model: ``model.answers`` are given
    in order, ``model.requests`` are what it was sent."""
    import backend.tasks.own_home as job

    class Model:
        answers, requests = [], []

    m = Model()
    m.answers, m.requests, m.keys, m.job = [], [], [], job
    m.meanwhile = lambda: None

    def complete(model_id, messages, keys, **kwargs):
        m.requests.append(messages)
        m.keys.append(keys)
        m.meanwhile()
        _db.session.commit()
        said = m.answers.pop(0)
        return {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15,
                **(said if isinstance(said, dict) else {"content": said})}
    provider = MagicMock()
    provider.get_completion = complete
    monkeypatch.setattr(job, "LLMProvider", provider)
    monkeypatch.setattr(job, "is_refused", lambda r: bool(r.get("refused")))
    monkeypatch.setattr(job, "get_api_keys_for_usage",
                        lambda config, kind: kind)
    monkeypatch.setattr(job, "llm_cost_log_fields", lambda *a, **k: {
        "input_tokens": 10, "output_tokens": 5, "cost_microdollars": 0})
    monkeypatch.setattr(job, "flask_app", app)
    # The press only queues it; a test runs it where the worker would.
    monkeypatch.setattr(job, "write_own_home", MagicMock())
    return m


def user(name="ines"):
    return User.query.filter_by(username=name).first()


@pytest.fixture
def client(app):
    return client_of(app, "ines")


def client_of(app, name):
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["_user_id"] = str(user(name).id)
        sess["_fresh"] = True
    return client


def entry(text, ai_usage="chat", when=None, name="ines"):
    u = user(name)
    node = Node(user_id=u.id, human_owner_id=u.id, node_type="user",
                ai_usage=ai_usage, privacy_level="private",
                created_at=when or datetime.utcnow())
    node.set_content(text)
    _db.session.add(node)
    _db.session.commit()
    return node


def intentions(text, name="ines"):
    row = UserArtifact(user_id=user(name).id, kind="intentions",
                       title="Intentions", generated_by="user",
                       ai_usage="chat")
    row.set_content(text)
    _db.session.add(row)
    _db.session.commit()
    return row


def wish(client, model, text="Ask me what I heard today.", start="nothing",
         **more):
    res = client.post("/api/own-home/proposals",
                      json={"wish": text, "from": start, **more})
    assert res.status_code == 202, res.get_json()
    pid = res.get_json()["proposal"]["id"]
    model.job.run(pid)
    return client.get(f"/api/own-home/proposals/{pid}").get_json()["proposal"]


def keep(client, model, code=None, reads=("intentions",), text="A wish"):
    model.answers.append(answer(code or page()))
    made = wish(client, model, text)
    assert made["status"] == "ready", made
    client.post("/api/own-home/agree", json={"reads": list(reads)})
    res = client.post(f"/api/own-home/proposals/{made['id']}/keep", json={})
    assert res.status_code == 200, res.get_json()
    return res.get_json()


# ── The setting ─────────────────────────────────────────────────────────

def test_nothing_while_off(app, client):
    app.config["OWN_HOME_V1"] = False
    for method, path in (("get", "/"), ("post", "/proposals"),
                         ("get", "/proposals/1"), ("post", "/agree"),
                         ("delete", "/proposals"),
                         ("post", "/show"), ("put", "/memory"),
                         ("get", "/versions"), ("post", "/question")):
        res = getattr(client, method)(f"/api/own-home{path}")
        assert res.status_code == 404, path
    assert own_home.user_fields(user(), app.config) == {}


def test_a_review_account_is_not_offered_a_page(app, client, model):
    """The accounts of the app stores' reviewers never use a model: no
    line on Home that could only end in a refusal."""
    ines = user()
    assert "own_home" in own_home.user_fields(ines, app.config)
    ines.plan = "test"
    _db.session.commit()
    assert own_home.user_fields(ines, app.config) == {}
    # In the whole app utils/review_account.REFUSED answers before this.
    res = client.post("/api/own-home/proposals", json={"wish": "A button"})
    assert res.status_code == 403
    assert res.get_json()["code"] == "ai_off"
    assert OwnHomeProposal.query.count() == 0


def test_the_users_data_says_whose_home(app, client, model):
    assert own_home.user_fields(user(), app.config) == {
        "own_home": {"active": False}}
    keep(client, model)
    assert own_home.user_fields(user(), app.config) == {
        "own_home": {"active": True}}


# ── What the model gets ─────────────────────────────────────────────────

def test_the_request_holds_the_wish_and_nothing_of_the_person(
        app, client, model):
    """Every text the person has in Loore carries a mark; none of them,
    nor their name, is in any request: not for a first page, a change, a
    second try or a repair."""
    entry("MARKENTRY the Kiesbank moved")
    entry("MARKNONE a lump", ai_usage="none")
    intentions("## MARKINTENTION in February")
    todo = UserTodo(user_id=user().id, generated_by="user")
    todo.set_content("- [ ] MARKTODO")
    _db.session.add(todo)
    _db.session.commit()
    keep(client, model)
    client.put("/api/own-home/memory", json={"memory": {"a": "MARKMEMORY"}})
    model.answers += [
        "no form at all",
        "<say>Larger now.</say><edit><old>\nfont-weight: 300\n</old><new>\n"
        "font-weight: 400\n</new></edit>",
        answer(page(css="h1 { color: red }")),
    ]
    changed = wish(client, model, "Larger, please.", start="page")
    assert changed["status"] == "ready"
    assert "font-weight: 400" in changed["code"]
    wish(client, model, "", start="page", repair="error:7")
    assert len(model.requests) == 4
    sent = json.dumps(model.requests)
    assert not re.search(r"MARK|Kiesbank|\bines\b", sent)
    # Never the training key, whatever the person's settings say.
    assert model.keys == ["chat"] * 4
    assert "Larger, please." in sent and "line 7 of the script" in sent


def test_an_account_without_ai_gets_no_page_written(app, client, model):
    user().default_ai_usage = "none"
    _db.session.commit()
    res = client.post("/api/own-home/proposals",
                      json={"wish": "Anything", "from": "nothing"})
    assert res.status_code == 403 and res.get_json()["code"] == "ai_off"
    assert client.get("/api/own-home/").get_json()["writer"]["ai_off"]


def test_ai_switched_off_after_the_press(app, client, model):
    res = client.post("/api/own-home/proposals",
                      json={"wish": "Anything", "from": "nothing"})
    user().default_ai_usage = "none"
    _db.session.commit()
    model.job.run(res.get_json()["proposal"]["id"])
    assert model.requests == []
    made = client.get("/api/own-home/").get_json()["proposal"]
    assert (made["status"], made["failure"]) == ("failed", "usage")


def test_the_page_is_in_no_prompt_and_no_list(app, client, model):
    from backend.utils.context_artifacts import sync_context_artifacts
    from backend.models import NodeContextArtifact
    keep(client, model)
    intentions("## One")
    assert set(UserArtifact.latest_per_kind(user().id)) == {"intentions"}
    root = entry("root")
    sync_context_artifacts(root.id, user().id, "{user_artifacts_index}")
    _db.session.flush()
    pinned = [UserArtifact.query.get(r.artifact_id).kind
              for r in NodeContextArtifact.query.filter_by(node_id=root.id)]
    assert pinned == ["intentions"]
    listed = client.get("/api/artifacts/").get_json()["artifacts"]
    assert "own_home" not in {a["kind"] for a in listed}
    for method in ("put", "patch"):
        res = getattr(client, method)("/api/artifacts/own_home",
                                      json={"content": "x"})
        assert res.status_code == 400
    assert client.delete("/api/artifacts/own_home").status_code == 403


# ── The page's form ─────────────────────────────────────────────────────

@pytest.mark.parametrize("code", [
    "<p>Hello</p>",
    page() + "<img src=x>",
    '<link rel="stylesheet" href="https://example.org/a.css">' + page(),
    page(reads="profile"),
    page(js="loore.show('</scr' + 'ipt>'); // </script><script>1"),
    page(css="</style><script>1</script><style>"),
    page(js=" "),
    page(js="loore.show('') ; import /* x */ ('https://a.example/x')"),
    page().replace("start();", "//# sourceMappingURL=https://a.example/x"),
    page(css="p {} /*# sourceMappingURL=https://a.example/x */"),
    page(js="const a = 1;"),
    page(reads="intentions", js="loore.show(''); loore.todo()"),
    page(reads="entries", js="loore.show(''); loore . entry (3)"),
])
def test_a_page_of_another_form_is_refused(code):
    with pytest.raises(own_home.PageRefused):
        own_home.check_page(code)


def test_the_parts_of_a_page():
    parts = own_home.check_page(page(reads="todo intentions"))
    assert parts["reads"] == ["intentions", "todo"]
    assert parts["css"].strip().startswith("h1")
    assert "loore.show" in parts["js"]


def test_a_page_that_is_too_long():
    with pytest.raises(own_home.PageRefused) as e:
        own_home.check_page(page(js="loore.show('')//" + "x" * 70_000))
    assert e.value.code == "too_long"


def test_two_unusable_answers_are_a_failure(client, model):
    model.answers += ["nothing", "<say>Here.</say><page>half"]
    made = wish(client, model)
    assert (made["status"], made["failure"]) == ("failed", "not_written")
    assert "code" not in made
    # Both requests are paid for, so both are in the costs.
    assert APICostLog.query.filter_by(request_type="own_home").count() == 2


def test_a_declined_answer_is_not_asked_a_second_time(client, model):
    model.answers += [{"content": "I can't.", "refused": True},
                      answer(page())]
    made = wish(client, model)
    assert (made["status"], made["failure"]) == ("failed", "declined")
    assert len(model.requests) == 1


def test_an_answer_that_was_cut_off_is_none(client, model):
    """The provider's sign, and an <edit> that is not complete beside one
    that is: nothing of it is applied."""
    before = keep(client, model)["page"]["code"]
    first = ("<edit>\n<old>\nfont-weight: 300\n</old>\n<new>\n"
             "font-weight: 400\n</new>\n</edit>\n")
    with pytest.raises(own_home.PageRefused) as refused:
        own_home.read_answer(
            first + "<edit>\n<old>\nstart();\n</old>\n<new>\nstart", before)
    assert "not complete" in refused.value.hint
    model.requests.clear()
    model.answers += [{"content": first, "truncated": True}, answer(page())]
    made = wish(client, model, "Larger and red", start="page")
    assert (made["status"], made["failure"]) == ("failed", "too_long")
    assert len(model.requests) == 1


def test_a_page_with_everything_on_it_comes_without_a_note(client, model):
    model.answers += [f"<page>\n{page()}</page>", "Here it is."]
    made = wish(client, model)
    assert made["status"] == "ready" and made["says"] == ""
    assert "loore.show" in made["code"]
    with pytest.raises(own_home.PageRefused):
        own_home.read_answer("Here it is.", None)


def test_a_wish_nothing_can_be_done_about(client, model):
    model.answers.append("<say>The river's level is outside Loore.</say>")
    made = wish(client, model, "Show me the river's level.")
    assert made["status"] == "ready" and made["code"] is None
    assert made["says"].startswith("The river's level")
    assert client.post(f"/api/own-home/proposals/{made['id']}/keep",
                       json={}).status_code == 409


def test_a_failed_request_says_so_and_keeps_the_page(client, model):
    before = keep(client, model)["page"]["id"]
    made = wish(client, model, "Another")  # no answer left: it raises
    assert (made["status"], made["failure"]) == ("failed", "provider")
    now = client.get("/api/own-home/").get_json()
    assert now["page"]["id"] == before and now["active"]


def test_a_sentence_of_the_wish_may_stand_on_the_page(client, model):
    """They wrote it for their page. No entry is read to find out where it
    comes from."""
    sentence = "I find out what the river is for, or I stop."
    entry("The list. " + sentence, ai_usage="none")
    reads = MagicMock(side_effect=AssertionError)
    model.answers.append(answer(page(js=f"loore.show('{sentence}')")))
    real, Node.get_content = Node.get_content, reads
    try:
        made = wish(client, model, f"Put this at the top: {sentence}")
    finally:
        Node.get_content = real
    assert made["status"] == "ready" and sentence in made["code"]


# ── Keeping, going back ─────────────────────────────────────────────────

def test_keeping_needs_the_agreement(client, model):
    model.answers.append(answer(page(reads="intentions todo")))
    made = wish(client, model)
    path = f"/api/own-home/proposals/{made['id']}/keep"
    client.post("/api/own-home/agree", json={"reads": ["intentions"]})
    assert client.post(path, json={}).get_json()["code"] == "not_agreed"
    client.post("/api/own-home/agree", json={"reads": ["todo"]})
    res = client.post(path, json={"memory": {"next": "2027-01-10"}})
    kept = res.get_json()
    assert kept["active"] and kept["memory"] == {"next": "2027-01-10"}
    assert kept["proposal"] is None and OwnHomeProposal.query.count() == 0
    assert kept["page"]["reads"] == ["intentions", "todo"]


def test_leave_it_as_it_was(client, model):
    before = keep(client, model)
    model.answers.append(answer(page(css="p {}")))
    made = wish(client, model, "Another")
    assert made["status"] == "ready"
    assert client.delete("/api/own-home/proposals").status_code == 204
    assert client.get("/api/own-home/").get_json() == before


def test_a_dropped_proposal_is_not_written_back(client, model):
    res = client.post("/api/own-home/proposals",
                      json={"wish": "Anything", "from": "nothing"})
    pid = res.get_json()["proposal"]["id"]
    model.answers.append(answer(page()))
    model.meanwhile = lambda: OwnHomeProposal.query.delete()
    model.job.run(pid)
    assert OwnHomeProposal.query.count() == 0


def test_each_request_asks_again_whether_it_may_go_out(client, model):
    """AI usage set to None, or the proposal dropped, while the first
    answer was on its way: there is no second request."""
    def none():
        user().default_ai_usage = "none"
    for change in (none, lambda: OwnHomeProposal.query.delete()):
        user().default_ai_usage = "chat"
        _db.session.commit()
        res = client.post("/api/own-home/proposals",
                          json={"wish": "Anything", "from": "nothing"})
        model.requests.clear()
        model.answers[:] = ["no form", answer(page())]
        model.meanwhile = change
        model.job.run(res.get_json()["proposal"]["id"])
        assert len(model.requests) == 1


def test_earlier_pages_and_loores_own(client, model):
    first = keep(client, model, page(css="p { color: blue }"),
                 text="Blue")["page"]
    keep(client, model, page(css="p { color: red }"), text="Red")
    versions = client.get("/api/own-home/versions").get_json()["versions"]
    assert [(v["number"], v["wish"]) for v in versions] == [
        (2, "Red"), (1, "Blue")]
    assert "code" not in versions[0]
    seen = client.get(f"/api/own-home/versions/{first['id']}").get_json()
    assert "blue" in seen["version"]["code"]
    # Looking changed nothing; using it does, and the red one stays.
    assert "red" in client.get("/api/own-home/").get_json()["page"]["code"]
    now = client.post(
        f"/api/own-home/versions/{first['id']}/use").get_json()
    assert "blue" in now["page"]["code"] and now["page"]["number"] == 3
    assert now["page"]["wish"] == "Blue" and now["page"]["reverted"]
    assert client.post("/api/own-home/show",
                       json={"own": False}).get_json() == {"active": False}
    away = client.get("/api/own-home/").get_json()
    assert not away["active"] and away["page"]["number"] == 3
    # The page it already is becomes no new version.
    client.post(f"/api/own-home/versions/{away['page']['id']}/use")
    back = client.get("/api/own-home/").get_json()
    assert back["active"] and back["page"]["number"] == 3


def test_somebody_elses_page_is_not_found(app, client, model):
    mine = keep(client, model)["page"]["id"]
    model.answers.append(answer(page()))
    made = wish(client, model, "Another")
    other = client_of(app, "other")
    assert other.delete("/api/own-home/proposals").status_code == 204
    assert OwnHomeProposal.query.count() == 1
    assert other.get(f"/api/own-home/versions/{mine}").status_code == 404
    assert other.post(
        f"/api/own-home/versions/{mine}/use").status_code == 404
    for method, path in (("get", ""), ("delete", ""), ("post", "/keep")):
        res = getattr(other, method)(
            f"/api/own-home/proposals/{made['id']}{path}")
        assert res.status_code == 404
    assert other.get("/api/own-home/").get_json()["page"] is None


def test_the_memory(client):
    assert client.put("/api/own-home/memory",
                      json={"memory": {"a": 1}}).status_code == 204
    assert client.get("/api/own-home/").get_json()["memory"] == {"a": 1}
    assert client.put("/api/own-home/memory",
                      json={"memory": [1]}).status_code == 400
    assert client.put("/api/own-home/memory", json={
        "memory": {"a": "x" * 9_000}}).status_code == 413


# ── A page they liked and have not kept ─────────────────────────────────

SENTENCE = "<say>A page can't reach a website.</say>"


@pytest.mark.parametrize("said, status, failure", [
    (SENTENCE, "ready", None),
    ({"content": "", "refused": True}, "failed", "declined"),
    (None, "failed", "provider"),
])
def test_the_page_they_looked_at_stays_until_there_is_another(
        client, model, said, status, failure):
    """They like a page they have not kept and ask for one more thing. An
    answer without a page changes nothing on it: it can be kept, and
    changed again."""
    model.answers.append(answer(page()))
    first = wish(client, model, "Ask me what I heard today.")
    model.answers += [said] if said is not None else []
    second = wish(client, model, "Add the river's level", start="proposal",
                  id=first["id"])
    assert (second["status"], second["failure"]) == (status, failure)
    assert second.get("code") is None
    there = client.get("/api/own-home/").get_json()["proposal"]
    assert there["id"] == second["id"]
    assert there["before"]["id"] == first["id"]
    assert there["before"]["code"] == first["code"]
    model.answers.append(answer(page(css="p {}")))
    third = wish(client, model, "Larger", start="proposal", id=first["id"])
    assert "p {}" in third["code"]
    assert client.post(f"/api/own-home/proposals/{first['id']}/keep",
                       json={}).get_json()["code"] == "not_agreed"
    client.post("/api/own-home/agree", json={"reads": ["intentions"]})
    kept = client.post(f"/api/own-home/proposals/{first['id']}/keep",
                       json={}).get_json()
    assert kept["page"]["code"] == first["code"]
    assert kept["proposal"] is None and OwnHomeProposal.query.count() == 0


def test_stop_while_it_is_written_leaves_the_page_they_looked_at(
        client, model):
    model.answers.append(answer(page()))
    first = wish(client, model, "Ask me what I heard today.")
    res = client.post("/api/own-home/proposals", json={
        "wish": "Larger", "from": "proposal", "id": first["id"]})
    row = res.get_json()["proposal"]
    assert row["before"]["id"] == first["id"]
    client.delete(f"/api/own-home/proposals/{row['id']}")
    there = client.get("/api/own-home/").get_json()["proposal"]
    assert there["id"] == first["id"] and there["before"] is None
    # "Leave it as it was" says no to all of them.
    model.answers.append(SENTENCE)
    second = wish(client, model, "The river", start="proposal",
                  id=first["id"])
    client.delete("/api/own-home/proposals")
    assert OwnHomeProposal.query.count() == 0


def test_a_change_that_does_not_run_leaves_the_page_before_it(
        client, model):
    """A repair starts from the page that did not run; what stays is the
    one before, unless the broken one had been on the screen for a while."""
    for stood, stays in ((False, 0), (True, 1)):
        model.answers += [answer(page()), answer(page(css="p {}"))]
        made = [wish(client, model, "Ask me what I heard today.")]
        made.append(wish(client, model, "Larger", start="proposal",
                         id=made[0]["id"]))
        model.answers.append("no form")
        res = wish(client, model, "", start="proposal", repair="error:3",
                   id=made[1]["id"], stood=stood)
        assert res["status"] == "failed"
        assert "p {}" in json.dumps(model.requests[-1])
        assert res["before"]["id"] == made[stays]["id"]
    # The first page of all, when it did not run: there is none before it.
    client.delete("/api/own-home/proposals")
    model.answers += [answer(page()), "no form", "no form"]
    only = wish(client, model, "Ask me what I heard today.")
    res = wish(client, model, "", start="proposal", repair="hang",
               id=only["id"])
    assert res["status"] == "failed" and res["before"] is None


def test_a_page_that_is_gone_is_not_changed(client, model):
    model.answers.append(answer(page()))
    first = wish(client, model, "Ask me what I heard today.")
    res = client.post("/api/own-home/proposals", json={
        "wish": "Larger", "from": "proposal", "id": first["id"] + 7})
    assert res.status_code == 404 and res.get_json()["code"] == "no_page"


def test_a_repair_keeps_what_loore_said(client, model):
    model.answers += [answer(page(), "It asks you what you heard."),
                      answer(page(css="p {}"), "It is repaired.")]
    wish(client, model, "Ask me what I heard.")
    made = wish(client, model, "", start="proposal", repair="error:3")
    assert made["says"] == "It asks you what you heard."
    assert made["wish"] == "Ask me what I heard." and made["repair"]
    assert "p {}" in made["code"]


def test_a_repair_of_the_kept_page_gets_the_whole_wish(
        client, model, monkeypatch):
    """The plain column a wish stands in while encryption is off holds 255
    characters; the encrypted one holds it whole."""
    import backend.models as models
    monkeypatch.setattr(models, "is_encryption_enabled", lambda: True)
    monkeypatch.setattr(UserArtifact, "_sealed", lambda self, value: value)
    long = "Ask me what I heard today. " * 40 + "And MARKEND."
    keep(client, model, text=long)
    model.answers.append(answer(page(css="p {}")))
    wish(client, model, "", start="page", repair="error:3")
    assert "MARKEND" in json.dumps(model.requests[-1])


def test_two_presses_at_the_same_moment(client, model, monkeypatch):
    """The second request waits for nothing and starts nothing."""
    body = {"wish": "Anything", "from": "nothing"}
    order = []
    real = own_home.take_turn
    monkeypatch.setattr(own_home, "take_turn",
                        lambda user_id: order.append(user_id) or False)
    res = client.post("/api/own-home/proposals", json=body)
    assert (res.status_code, res.get_json()["code"]) == (409, "writing")
    assert order == [user().id] and OwnHomeProposal.query.count() == 0
    monkeypatch.setattr(own_home, "take_turn", real)
    assert client.post("/api/own-home/proposals",
                       json=body).status_code == 202


def test_the_turn_is_a_lock_until_the_commit(app, monkeypatch):
    asked = []

    class Session:
        def get_bind(self):
            return MagicMock(**{"dialect.name": "postgresql"})

        def execute(self, statement, values):
            asked.append((str(statement), values))
            return MagicMock(**{"scalar.return_value": False})
    monkeypatch.setattr(own_home, "db", MagicMock(session=Session()))
    assert own_home.take_turn(7) is False
    assert "pg_try_advisory_xact_lock" in asked[0][0]
    assert asked[0][1]["user_id"] == 7


def test_at_the_spending_limit_the_answer_is_loores_usual_one(
        client, model, monkeypatch):
    from backend.utils import spend
    monkeypatch.setattr(spend, "user_is_capped", lambda u: True)
    res = client.post("/api/own-home/proposals",
                      json={"wish": "x", "from": "nothing"})
    usual, status = spend.spend_cap_response(user())
    assert (res.status_code, res.get_json()) == (status, usual.get_json())


def test_one_page_is_written_at_a_time(client, model):
    body = {"wish": "Anything", "from": "nothing"}
    assert client.post("/api/own-home/proposals",
                       json=body).status_code == 202
    assert client.post("/api/own-home/proposals",
                       json=body).status_code == 409
    # One that was lost with a restart is not in the way for ever.
    OwnHomeProposal.query.one().created_at = (
        datetime.utcnow() - timedelta(minutes=16))
    _db.session.commit()
    lost = client.get("/api/own-home/").get_json()["proposal"]
    assert (lost["status"], lost["failure"]) == ("failed", "interrupted")
    assert client.post("/api/own-home/proposals",
                       json=body).status_code == 202


@pytest.mark.parametrize("body", [
    {"wish": "x", "from": "elsewhere"}, {"from": "page", "repair": "boom"},
    {"from": "page", "repair": "error:1 and more"}, {"wish": "  "},
    {"wish": "x" * 7_000}])
def test_requests_that_are_none(client, body):
    assert client.post("/api/own-home/proposals",
                       json=body).status_code == 400


# ── A question of the page's ────────────────────────────────────────────

@pytest.fixture
def asks(app, client, model, monkeypatch):
    from backend.utils import first_reflection, session_helpers

    def root(user_id, prompt_key, privacy, ai_usage):
        node = Node(user_id=user_id, human_owner_id=user_id,
                    node_type="user", privacy_level=privacy,
                    ai_usage=ai_usage, prompt_key=prompt_key)
        node.set_content("")
        _db.session.add(node)
        _db.session.flush()
        return node
    monkeypatch.setattr(session_helpers, "create_agentic_root", root)
    monkeypatch.setattr(first_reflection, "reply_model", lambda u: MODEL)
    monkeypatch.setattr(first_reflection, "_model_account",
                        lambda m: user("other"))
    keep(client, model)
    return lambda question, mode="voice": client.post(
        "/api/own-home/question", json={"question": question, "mode": mode})


def test_a_question_of_the_page_opens_a_thread(app, asks):
    from backend.utils.cohort import by_loore_fields
    res = asks("What did you hear  today?")
    node = Node.query.get(res.get_json()["node_id"])
    assert node.get_content() == "What did you hear today?"
    assert node.parent.started_from == "own_home"
    assert node.parent.prompt_key == "voice"
    assert by_loore_fields(node) == {"by_loore": True}
    # Not answered: the same thread again. Answered: a new one.
    assert asks("What did you hear today?").get_json()["node_id"] == node.id
    reply = entry("The gravel bank.")
    reply.parent_id = node.id
    _db.session.commit()
    assert by_loore_fields(reply) == {}
    assert asks("What did you hear today?").get_json()["node_id"] != node.id


def test_a_waiting_question_opens_again_only_as_it_is_asked_now(app, asks):
    """"Write", back, then "Record": the thread has Voice's prompt. And a
    thread from before a change of the account's AI usage is not taken up
    again."""
    ask = "What did you hear today?"
    ids = {}
    for mode, key in (("text", "textmode"), ("voice", "voice")):
        ids[mode] = asks(ask, mode).get_json()["node_id"]
        assert Node.query.get(ids[mode]).parent.prompt_key == key
    assert asks(ask, "text").get_json()["node_id"] == ids["text"]
    assert asks(ask, "voice").get_json()["node_id"] == ids["voice"]
    user().default_ai_usage = "train"
    _db.session.commit()
    now = Node.query.get(asks(ask, "voice").get_json()["node_id"])
    assert now.id != ids["voice"] and now.parent.ai_usage == "train"


def test_a_question_made_of_the_persons_writing_is_not_passed_on(asks):
    entry("A lump.", ai_usage="none")
    before = Node.query.count()
    res = asks("What about: A lump.")
    assert res.status_code == 409
    assert res.get_json()["code"] == "not_in_page"
    assert Node.query.count() == before


def test_the_log_shows_the_answer_not_the_question(client, asks):
    asked = Node.query.get(
        asks("What did you hear today?").get_json()["node_id"])
    cards = client.get("/api/log").get_json()["nodes"]
    assert [c["preview"] for c in cards] == ["What did you hear today?"]
    reply = entry("The gravel bank.")
    reply.parent_id = asked.id
    _db.session.commit()
    cards = client.get("/api/log").get_json()["nodes"]
    assert [c["preview"] for c in cards] == ["The gravel bank."]


# ── Deleting ────────────────────────────────────────────────────────────

def test_it_goes_with_the_persons_content(client, model):
    from backend.models import HIDDEN_ROW_TABLES
    from backend.utils.user_purge import purge_user_content
    keep(client, model)
    client.put("/api/own-home/memory", json={"memory": {"a": 1}})
    model.answers.append(answer(page()))
    wish(client, model, "Another")
    tables = (OwnHome, OwnHomeProposal, UserArtifact)
    for table in tables:
        _db.session.add(table(user_id=user("other").id, **{
            OwnHomeProposal: {"wish": "Theirs"},
            UserArtifact: {"kind": own_home.KIND, "title_plain": "Home",
                           "content": page(), "generated_by": "x"},
        }.get(table, {})))
    _db.session.commit()
    assert [t.query.filter_by(user_id=user().id).count()
            for t in tables] == [1, 1, 1]
    purge_user_content(user().id)
    assert [t.query.filter_by(user_id=user().id).count()
            for t in tables] == [0, 0, 0]
    assert [t.query.count() for t in tables] == [1, 1, 1]
    # While a deletion of everything waits, they are hidden as well.
    assert {OwnHome, OwnHomeProposal} <= set(HIDDEN_ROW_TABLES)
