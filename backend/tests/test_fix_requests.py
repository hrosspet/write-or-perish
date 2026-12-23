"""What the person asked for (FIX_REQUESTS_V1, docs/FIX-COPIES.md, "What
people see"): an issue filed from Loore is noted as theirs, a version is
offered only when a copy of it can be made and only to who asked, they are
told once, say whether it works, and hear when it is live.

sqlite in memory, the real routes and commands; the service of the copies
is a small fake behind utils/fix_copies._call, and GitHub is a fake too.
"""
import json
import os
import re
from datetime import datetime, timedelta

import pytest
from flask import Flask, g
from flask_login import LoginManager

os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENCRYPTION_DISABLED", "true")

from backend.extensions import db as _db  # noqa: E402
from backend.models import (  # noqa: E402
    Draft, FixAnswer, FixCopy, FixRequest, FixVersion, Node, User,
    UserNotification)
from backend.routes.terms import CURRENT_TERMS_VERSION  # noqa: E402
from backend.utils import fix_copies, fix_requests  # noqa: E402

COMMIT, COMMIT2 = "a" * 40, "b" * 40
WEB = {"User-Agent": "Mozilla/5.0"}
IPHONE = {"User-Agent": "Loore/1 CFNetwork/1 Darwin/1"}
PROPOSAL = """Here is what I would file.

### Issue Title
"Revert to this version" acts at once, without asking

### Description
It replaces the list without a question.

### Category
enhancement
"""


class Service:
    """The service of the copies, as deploy/copies answers."""

    def __init__(self):
        self.versions, self.copies, self.calls = {}, {}, []
        self.full = self.away = self.breaks = self.unwatched = False

    def __call__(self, method, path, body=None, timeout=None):
        self.calls.append((method, path, body))
        if self.away:
            raise fix_copies.CopiesError("unreachable")
        if path.startswith("/versions/"):
            commit = path.rsplit("/", 1)[1]
            if method == "PUT":
                assert body["reviewed_commit"] == commit
                self.versions[commit] = "failed" if self.breaks else "ready"
                return {"commit": commit, "state": "building"}
            return {"commit": commit, "state": self.versions[commit],
                    "reason": "npm said no" if self.breaks else None}
        if path == "/copies" and method == "GET":
            return {"room": 0 if self.full or self.unwatched else 2,
                    "copies": [], "watch": {"ok": not self.unwatched}}
        if path == "/copies":
            if self.full:
                raise fix_copies.CopiesError("full")
            assert re.fullmatch(r"[a-z0-9]{1,20}", body["id"])
            assert body["id"] not in self.copies
            self.copies[body["id"]] = {
                **body, "state": "making", "step": "starting",
                "until": "2027-01-05T10:00:00Z", "ai": "open",
                "own": "waiting" if body["seed"] == "own" else None}
            return self.copies[body["id"]]
        copy_id = path.split("/")[2]
        copy = self.copies.get(copy_id)
        if copy is None:
            raise fix_copies.CopiesError("unknown")
        if path.endswith("/ticket"):
            if copy["state"] != "ready":
                raise fix_copies.CopiesError(
                    "gone" if copy["state"] == "gone" else "not_ready")
            return {"url": f"http://copy-{copy_id}.test/__door/{body['for']}"
                           f"?p={body.get('path')}"}
        if method == "DELETE":
            copy.update(state="gone", reason="erased")
        elif copy["state"] == "making":
            copy.update(state="ready", step=None)
        return copy


@pytest.fixture
def service(monkeypatch):
    fake = Service()
    monkeypatch.setattr(fix_copies, "_call", fake)
    monkeypatch.setattr("backend.fix_requests_cli.time.sleep",
                        lambda s: None)
    return fake


@pytest.fixture
def github(monkeypatch):
    """What reached GitHub: issues and comments."""
    import backend.utils.github as gh
    out = {"issues": [], "comments": []}

    def create(**kw):
        out["issues"].append(kw)
        n = 900 + len(out["issues"])
        return {"url": f"https://github.com/o/r/issues/{n}", "number": n}

    monkeypatch.setattr(gh, "create_github_issue", create)
    monkeypatch.setattr(
        gh, "comment", lambda n, text: out["comments"].append((n, text)))
    return out


@pytest.fixture
def queued(monkeypatch):
    """The sentence's task, run at once."""
    import sys
    import types
    module = types.ModuleType("backend.tasks.fix_requests")
    ids = []

    class Task:
        @staticmethod
        def delay(answer_id):
            ids.append(answer_id)
            fix_requests.post_sentence(answer_id)
    module.post_public_sentence = Task
    module.erase_copy = types.SimpleNamespace(delay=lambda copy_id: None)
    monkeypatch.setitem(sys.modules, "backend.tasks.fix_requests", module)
    return ids


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI="sqlite:///:memory:", TESTING=True,
        SECRET_KEY="test-secret", FIX_REQUESTS_V1=True,
        FIX_COPIES_FRAME_SRC="http://*.test", FIX_COPIES_OWN_ENTRIES=True,
        GITHUB_WEBHOOK_SECRET="hook",
        DEFAULT_LLM_MODEL="claude-opus-5.5",
        SUPPORTED_MODELS={
            "claude-opus-5.5": {"provider": "anthropic"},
            "gpt-6.2-astra": {"provider": "openai"}})
    _db.init_app(app)
    login = LoginManager(app)

    @login.user_loader
    def load(user_id):
        return _db.session.get(User, int(user_id))

    from backend.fix_requests_cli import fix_requests_command
    from backend.routes.dashboard import dashboard_bp
    from backend.routes.fix_requests import fix_requests_bp
    from backend.routes.github_issues import github_bp
    from backend.routes.updates import updates_bp
    from backend.routes.webhooks import webhooks_bp
    app.register_blueprint(fix_requests_bp, url_prefix="/api/fix-requests")
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    app.register_blueprint(github_bp, url_prefix="/api/github")
    app.register_blueprint(updates_bp, url_prefix="/api/updates")
    app.register_blueprint(webhooks_bp, url_prefix="/api/webhooks")
    app.cli.add_command(fix_requests_command)
    fix_requests._looked.clear()
    with app.app_context():
        _db.create_all()
        for name in ("ines", "other", "llm-model"):
            _db.session.add(User(
                username=name, approved=True,
                accepted_terms_at=datetime.utcnow(),
                accepted_terms_version=CURRENT_TERMS_VERSION,
                created_at=datetime(2027, 1, 1)))
        _db.session.commit()
        yield app
        _db.session.rollback()
        _db.drop_all()


def user(name="ines"):
    return User.query.filter_by(username=name).one()


def client(app, name="ines"):
    # The open app context keeps Flask-Login's user between requests.
    g.pop("_login_user", None)
    c = app.test_client()
    with c.session_transaction() as s:
        s["_user_id"] = str(user(name).id)
        s["_fresh"] = True
    return c


def proposal(name="ines", words="I pressed it to look. My list was gone."):
    """The person's entry, Loore's reply that proposes the issue, and the
    pending draft."""
    me, model = user(name), user("llm-model")
    said = Node(user_id=me.id, human_owner_id=me.id, node_type="user",
                privacy_level="private", ai_usage="chat")
    said.set_content(words)
    _db.session.add(said)
    _db.session.flush()
    reply = Node(user_id=model.id, human_owner_id=me.id, node_type="llm",
                 parent_id=said.id, privacy_level="private",
                 ai_usage="chat")
    reply.set_content(PROPOSAL)
    reply.tool_calls_meta = json.dumps([{"name": "propose_github_issue"}])
    _db.session.add(reply)
    _db.session.flush()
    draft = Draft(user_id=me.id, parent_id=reply.id,
                  label="github_issue_pending")
    draft.set_content("")
    _db.session.add(draft)
    _db.session.commit()
    return reply


def file_it(app, name="ines", headers=WEB):
    reply = proposal(name)
    res = client(app, name).post("/api/github/create-issue",
                                 json={"llm_node_id": reply.id},
                                 headers=headers)
    assert res.status_code == 200
    return FixRequest.query.filter_by(
        filed_issue_number=res.get_json()["issue_number"]).one()


def run(app, *args, ok=True):
    res = app.test_cli_runner().invoke(args=["fix-requests", *args])
    if ok:
        assert res.exit_code == 0, res.output
    else:
        assert res.exit_code != 0, res.output
    _db.session.expire_all()
    return res.output


def offer(app, issue, commit=COMMIT, *more):
    return run(app, "offer", "--issue", str(issue), "--commit", commit,
               "--reviewed", commit, "--changed", "It asks first.",
               "--look-at", "Open Version History.", "--pull", "950",
               "--path", "/todo", *more)


def close(app, number, reason="completed", action="closed", labels=()):
    import hashlib
    import hmac
    body = json.dumps({"action": action, "issue": {
        "number": number, "title": "t", "html_url": "https://x/1",
        "state_reason": reason,
        "labels": [{"name": n} for n in labels]}}).encode()
    sig = hmac.new(b"hook", body, hashlib.sha256).hexdigest()
    res = app.test_client().post(
        "/api/webhooks/github", data=body,
        headers={"Content-Type": "application/json",
                 "X-GitHub-Event": "issues",
                 "X-Hub-Signature-256": f"sha256={sig}"})
    _db.session.expire_all()
    return res.get_json()


def go_in(app, row, name="ines", seed="sample"):
    """The person makes a copy of the version offered now and opens it."""
    c, path = client(app, name), f"/api/fix-requests/{row.id}/copy"
    version = fix_requests.current_version(row)
    assert c.post(path, json={"version_id": version.id,
                              "seed": seed}).status_code == 202
    assert c.get(path).get_json()["copy"]["state"] == "ready"
    assert c.post(path + "/ticket", json={"for": "enter"}).status_code == 200
    return version


def say(app, row, verdict, text="words", name="ines"):
    res = client(app, name).post(f"/api/fix-requests/{row.id}/answer", json={
        "version_id": fix_requests.current_version(row).id,
        "answer": verdict, "text": text})
    assert res.status_code == 200, res.get_json()
    return res.get_json()["request"]


def deployed(monkeypatch, minutes=1):
    """This process is younger than what was closed before."""
    monkeypatch.setattr(fix_requests, "STARTED_AT",
                        datetime.utcnow() + timedelta(minutes=minutes))


def state_of(row):
    return _db.session.get(FixRequest, row.id).state


def lines(app, name="ines", headers=WEB):
    return client(app, name).get(
        "/api/updates", headers=headers).get_json()["notifications"]


# ── Off ─────────────────────────────────────────────────────────────────

def test_off_nothing_about_filing_changes(app, github, service):
    app.config["FIX_REQUESTS_V1"] = False
    reply = proposal()
    c = client(app)
    assert c.post("/api/github/create-issue",
                  json={"llm_node_id": reply.id}).status_code == 200
    assert github["issues"][0]["username"] == "ines"
    assert FixRequest.query.count() == 0
    for method, path in (("get", ""), ("get", "/1"), ("get", "/1/copy"),
                         ("post", "/1/copy"), ("post", "/1/answer"),
                         ("post", "/1/copy/ticket"), ("delete", "/1/copy")):
        assert getattr(c, method)(
            "/api/fix-requests" + path).status_code == 404
    assert fix_requests.user_fields(user()) == {}
    assert "off" in run(app, "list", ok=False)
    assert service.calls == []


# ── Asking ──────────────────────────────────────────────────────────────

def test_filing_notes_the_request_and_names_nobody(app, github):
    row = file_it(app)
    assert github["issues"][0]["username"] is None
    assert (row.user_id, row.state, row.platform) == (
        user().id, "heard", "web")
    assert row.title.startswith('"Revert to this version"')
    c = client(app)
    listed = c.get("/api/fix-requests").get_json()["requests"]
    assert [r["id"] for r in listed] == [row.id]
    one = c.get(f"/api/fix-requests/{row.id}").get_json()["request"]
    assert one["words"]["text"] == "I pressed it to look. My list was gone."
    assert one["versions"] == []
    # The owner finds out who asked, and reads nothing they wrote.
    out = run(app, "list")
    assert "ines" in out and "I pressed it" not in out


def test_the_label_is_left_out_only_without_a_name(app, monkeypatch):
    import backend.utils.github as gh
    sent = []

    class Answer:
        status_code = 201

        def json(self):
            return {"html_url": "u", "number": 1}
    monkeypatch.setattr(gh.requests, "post", lambda url, **kw: (
        sent.append(kw["json"]), Answer())[1])
    app.config.update(GITHUB_TOKEN="t", GITHUB_REPO="o/r")
    gh.create_github_issue("T", "D", "bug", "ines", "web")
    gh.create_github_issue("T", "D", "bug", None, "web")
    assert sent[0]["labels"] == ["loore", "bug", "loore:ines", "web"]
    assert sent[1]["labels"] == ["loore", "bug", "web"]


def test_deleted_words_are_not_shown(app, github):
    row = file_it(app)
    said = _db.session.get(Node, row.node_id).parent
    said.deleted_at = datetime.utcnow()
    _db.session.commit()
    one = client(app).get(f"/api/fix-requests/{row.id}").get_json()
    assert one["request"]["words"] is None


def test_nobody_else_finds_it(app, github, service):
    row = file_it(app)
    offer(app, row.issue_number)
    other = user("other")
    other.is_admin = True
    _db.session.commit()
    c = client(app, "other")
    assert c.get("/api/fix-requests").get_json()["requests"] == []
    version = FixVersion.query.one()
    for method, path, body in (
            ("get", "", None), ("get", "/copy", None),
            ("post", "/copy", {"version_id": version.id, "seed": "empty"}),
            ("post", "/copy/ticket", {"for": "enter"}),
            ("post", "/answer", {"version_id": version.id,
                                 "answer": "works"}),
            ("delete", "/copy", None)):
        res = getattr(c, method)(f"/api/fix-requests/{row.id}{path}",
                                 json=body)
        assert res.status_code == 404
    assert lines(app, "other") == []


def test_the_notice_says_what_is_true(app):
    from backend.utils.prompts import load_default_prompt
    on = load_default_prompt("voice")
    app.config["FIX_REQUESTS_V1"] = False
    off = load_default_prompt("voice")
    assert "will show your Loore username" in off
    assert "username" not in on.split("## Proposing GitHub issues")[1][:900]
    assert "This issue will be public on GitHub, without your name." in on
    assert "public on GitHub, without their name; if you" in on


# ── Offering ────────────────────────────────────────────────────────────

def test_an_offer_needs_the_review_of_this_commit(app, github, service):
    row = file_it(app)
    out = run(app, "offer", "--issue", str(row.issue_number), "--commit",
              COMMIT, "--reviewed", COMMIT2, "--changed", "x", "--look-at",
              "y", ok=False)
    assert "another commit" in out
    assert service.calls == [] and lines(app) == []


def test_ready_is_said_only_when_a_copy_can_be_made(app, github, service):
    row = file_it(app)
    for trouble in ("away", "breaks"):
        setattr(service, trouble, True)
        with pytest.raises(AssertionError):
            offer(app, row.issue_number)
        setattr(service, trouble, False)
        assert _db.session.get(FixRequest, row.id).state == "heard"
        assert lines(app) == []
        assert client(app).get(f"/api/fix-requests/{row.id}").get_json()[
            "request"]["versions"] == []
    offer(app, row.issue_number)
    # The failed tries left no number behind.
    assert FixVersion.query.one().number == 1
    [line] = lines(app)
    assert line["type"] == fix_requests.READY
    assert line["link"] == f"/requests/{row.id}"
    assert line["body"] == "It asks first."


def test_an_app_without_the_page_reads_what_happened(
        app, github, service, monkeypatch):
    """A phone shows the title and the body of a line it doesn't know, and
    has no page to open: no link, and the body says it."""
    app.config["FRONTEND_URL"] = "https://loore.example"
    a, b, c = file_it(app), file_it(app), file_it(app)
    offer(app, a.issue_number)
    run(app, "close", "--issue", str(b.issue_number), "--reason",
        "The menu would get longer.")
    close(app, c.issue_number)
    deployed(monkeypatch)
    for headers in (IPHONE, {"User-Agent": "okhttp/4"}):
        said = {x["type"]: x for x in lines(app, headers=headers)}
        assert [x["link"] for x in said.values()] == [None] * 3
        assert said[fix_requests.READY]["body"] == (
            "What you asked for is ready to try. You can try it in a "
            "browser on loore.example: open the menu there, then What you "
            "asked for.")
        assert said[fix_requests.LIVE]["body"] == (
            "What you asked for is live in Loore now.")
        assert said[fix_requests.DECLINED]["body"] == (
            "What you asked for is not being built. The menu would get "
            "longer.")
    # The web has the page, and a heading that says it.
    web = {x["type"]: x for x in lines(app)}
    assert web[fix_requests.LIVE]["link"] == f"/requests/{c.id}"
    assert web[fix_requests.LIVE]["body"] is None
    assert web[fix_requests.DECLINED]["body"] == "The menu would get longer."


@pytest.mark.parametrize("offered, labels, where", [
    (True, ("loore", "ios"), "web"),            # tried in a copy: the web's
    (False, ("loore", "ios", "web"), "web"),
    (False, ("loore",), "web"),
    (False, ("loore", "ios"), "ios")])
def test_a_fix_is_promised_for_the_app_it_arrives_in(
        app, github, service, monkeypatch, offered, labels, where):
    row = file_it(app, headers=IPHONE)
    assert row.platform == "ios"
    if offered:
        offer(app, row.issue_number)
    close(app, row.issue_number, labels=labels)
    deployed(monkeypatch)
    [line] = lines(app)
    assert _db.session.get(FixRequest, row.id).platform == where
    assert (line["type"], line["body"]) == (
        (fix_requests.LIVE, None) if where == "web" else
        (fix_requests.IN_APP, "The next version of the iPhone app has it."))
    [line] = lines(app, headers=IPHONE)
    assert ("iPhone app" in line["body"]) is (where == "ios")


# ── The whole way ───────────────────────────────────────────────────────

def test_two_rounds(app, github, service, queued, monkeypatch):
    row = file_it(app)
    base = f"/api/fix-requests/{row.id}"
    c = client(app)
    run(app, "building", "--issue", str(row.issue_number))
    offer(app, row.issue_number, COMMIT, "--seed", "sample", "--why",
          "Her list has earlier versions.")
    first = FixVersion.query.one()

    # The copy.
    state = c.get(base + "/copy").get_json()
    assert state == {"copy": None, "other": None, "erased_because": None,
                     "possible": True, "room": 2,
                     "frame_src": "http://*.test", "provider": "anthropic",
                     "own_entries": True}
    made = c.post(base + "/copy", json={"version_id": first.id,
                                        "seed": "sample"})
    assert made.status_code == 202
    assert made.get_json()["copy"]["state"] == "making"
    sent = [b for m, p, b in service.calls if (m, p) == ("POST", "/copies")]
    assert sent[0]["provider"] == "anthropic"
    assert sent[0]["speech"] is False
    assert "ines" not in json.dumps(sent)
    assert c.get(base + "/copy").get_json()["copy"]["state"] == "ready"
    url = c.post(base + "/copy/ticket", json={"for": "enter"}).get_json()
    assert url["url"].endswith("enter?p=/todo")
    assert c.post(base + "/copy/ticket",
                  json={"for": "bring"}).status_code == 409

    # Not yet needs words, and they reach only the builder.
    said = {"version_id": first.id, "answer": "not_yet"}
    assert c.post(base + "/answer", json=said).status_code == 400
    words = "It asks, but it doesn't say which version."
    one = c.post(base + "/answer", json={**said, "text": words}).get_json()
    assert one["request"]["state"] == "building"
    assert one["request"]["tried_before"] is True
    assert github["comments"] == [
        (950, fix_requests.PUBLIC_SENTENCES["not_yet"])]
    out = run(app, "answers")
    assert words in out and "NOT YET" in out and "posted" in out
    assert run(app, "accepted").strip() == "Nothing waits for you."
    # More to say about the same version: heard, and not on GitHub again.
    assert c.post(base + "/answer", json={
        **said, "text": "And the button is small."}).status_code == 200
    assert len(github["comments"]) == 1
    assert "the button is small" in run(app, "answers")
    # Another word, and back: the last one on GitHub is the last one said.
    for word in ("works", "not_yet"):
        say(app, row, word)
        assert github["comments"][-1] == (
            950, fix_requests.PUBLIC_SENTENCES[word])

    # The second version: told once more, in place of nothing else.
    offer(app, row.issue_number, COMMIT2)
    assert "No answers waiting" in run(app, "answers")
    second = FixVersion.query.filter_by(number=2).one()
    assert len(lines(app)) == 1
    stale = c.post(base + "/answer", json={
        "version_id": first.id, "answer": "works"})
    assert stale.get_json()["code"] == "newer"
    c.post(base + "/copy", json={"version_id": second.id, "seed": "empty"})
    # One copy a person: the first is erased before the second is made.
    states = [s["state"] for s in service.copies.values()]
    assert states == ["gone", "making"]
    # Nobody has been in it yet: there is nothing to say about it.
    early = c.post(base + "/answer", json={
        "version_id": second.id, "answer": "works"})
    assert (early.status_code, early.get_json()["code"]) == (
        409, "not_tried")
    c.get(base + "/copy")
    c.post(base + "/copy/ticket", json={"for": "enter"})
    one = c.post(base + "/answer", json={
        "version_id": second.id, "answer": "works"}).get_json()["request"]
    assert one["state"] == "accepted"
    assert [[a["answer"] for a in v["answers"]] for v in one["versions"]] \
        == [["not_yet", "not_yet", "works", "not_yet"], ["works"]]
    assert len(github["comments"]) == 4
    assert github["comments"][3] == (
        950, "The person who asked tried this version and says it works.")
    monkeypatch.setattr("backend.fix_requests_cli._head_of",
                        lambda pull: COMMIT2)
    out = run(app, "accepted")
    assert "1 of 1 who asked say it works" in out
    assert "ends at the commit that was tried" in out
    monkeypatch.setattr("backend.fix_requests_cli._head_of",
                        lambda pull: COMMIT)
    assert "HAS CHANGED SINCE" in run(app, "accepted")

    # Nothing anybody could follow to the person went to GitHub.
    assert "ines" not in json.dumps(github)

    # Merged: live only once this process runs the merged code.
    assert close(app, row.issue_number)["status"] == "noted"
    monkeypatch.setattr(fix_requests, "STARTED_AT",
                        datetime.utcnow() - timedelta(minutes=1))
    # "Ready to try" is no longer true, "live" isn't yet.
    assert lines(app) == []
    assert _db.session.get(FixRequest, row.id).state == "released"
    monkeypatch.setattr(fix_requests, "STARTED_AT",
                        datetime.utcnow() + timedelta(minutes=1))
    [live] = lines(app)
    assert live["type"] == fix_requests.LIVE
    assert _db.session.get(FixRequest, row.id).state == "live"
    assert len(lines(app)) == 1


def test_after_it_works_something_can_still_be_wrong(app, github, service,
                                                     queued):
    row = file_it(app)
    offer(app, row.issue_number)
    go_in(app, row)
    assert len(lines(app)) == 1
    for verdict, text, state in (("works", "", "accepted"),
                                 ("not_yet", "The button is grey.",
                                  "building")):
        assert say(app, row, verdict, text)["state"] == state
        # They know of it: "ready to try" isn't said to them any more.
        assert lines(app) == []


def test_a_sentence_is_written_once(app, github, service, queued,
                                    monkeypatch):
    """The worker takes the job while --retry is writing it."""
    import backend.utils.github as gh
    row = file_it(app)
    offer(app, row.issue_number)
    go_in(app, row)
    monkeypatch.setattr(fix_requests, "post_sentence", lambda i: None)
    say(app, row, "works")          # queued; the worker is slow
    monkeypatch.undo()
    monkeypatch.setattr(fix_copies, "_call", service)
    run(app, "answers", "--retry")
    assert github["comments"] == []     # the job may still come
    said = FixAnswer.query.one()
    said.created_at = datetime.utcnow() - timedelta(hours=1)
    _db.session.commit()
    written = []

    def slow(number, text):
        written.append(text)
        if len(written) == 1:
            fix_requests.post_sentence(said.id)
    monkeypatch.setattr(gh, "comment", slow)
    run(app, "answers", "--retry")
    run(app, "answers", "--retry")
    assert len(written) == 1
    assert "GitHub: posted" in run(app, "answers")


@pytest.mark.parametrize("trouble, state, tries", [
    ("timeout", "unclear", 1), ("fault", "unclear", 1),
    ("cut", "unclear", 1),
    ("refused", "failed", 2), ("no way", "failed", 2)])
def test_a_sentence_that_may_be_there_is_not_written_again(
        app, github, service, queued, monkeypatch, trouble, state, tries):
    import requests
    from urllib3.exceptions import ProtocolError
    import backend.utils.github as gh
    written = []

    def fails(number, text):
        written.append(text)
        raise {"timeout": requests.ReadTimeout(),
               "fault": gh.GitHubAPIError("x", 502),
               "cut": requests.ConnectionError(ProtocolError("aborted")),
               "refused": gh.GitHubAPIError("x", 401),
               "no way": requests.ConnectionError("no route")}[trouble]
    monkeypatch.setattr(gh, "comment", fails)
    row = file_it(app)
    offer(app, row.issue_number)
    go_in(app, row)
    say(app, row, "works")
    assert f"GitHub: {state}" in run(app, "answers")
    run(app, "answers", "--retry")
    assert len(written) == tries


def test_a_late_sentence_is_not_the_last_word(app, github, service, queued,
                                              monkeypatch):
    """GitHub refused "not right yet", took "works", and is asked again."""
    import backend.utils.github as gh
    take = gh.comment

    def refuse(number, text):
        raise gh.GitHubAPIError("x", 401)
    row = file_it(app)
    offer(app, row.issue_number)
    go_in(app, row)
    monkeypatch.setattr(gh, "comment", refuse)
    say(app, row, "not_yet")
    monkeypatch.setattr(gh, "comment", take)
    say(app, row, "works")
    run(app, "answers", "--retry")
    assert github["comments"] == [
        (950, fix_requests.PUBLIC_SENTENCES["works"])]


def test_answers_stay_while_another_version_is_built(app, github, service,
                                                     queued):
    """A version nobody was told of, being built or failed, hides none."""
    row = file_it(app)
    offer(app, row.issue_number)
    go_in(app, row)
    say(app, row, "not_yet", "It asks the wrong thing.")
    service.breaks = True
    run(app, "offer", "--issue", str(row.issue_number), "--commit", COMMIT2,
        "--reviewed", COMMIT2, "--changed", "x", "--look-at", "y", ok=False)
    assert "It asks the wrong thing." in run(app, "answers")
    run(app, "withdraw", "--issue", str(row.issue_number))
    assert "It asks the wrong thing." in run(app, "answers")


# ── Copies ──────────────────────────────────────────────────────────────

@pytest.fixture
def ready(app, github, service, monkeypatch):
    monkeypatch.setattr("backend.utils.fix_requests.time.sleep",
                        lambda s: None)
    row = file_it(app)
    offer(app, row.issue_number)
    return row, FixVersion.query.one()


def test_no_room_and_no_answer_are_said_plainly(app, ready, service):
    row, version = ready
    c = client(app)
    path = f"/api/fix-requests/{row.id}/copy"
    body = {"version_id": version.id, "seed": "empty"}
    service.full = True
    res = c.post(path, json=body)
    assert (res.status_code, res.get_json()["code"]) == (503, "full")
    assert "places" in res.get_json()["error"]
    service.full, service.away = False, True
    assert c.get(path).get_json()["possible"] is False
    res = c.post(path, json=body)
    assert res.get_json()["code"] == "unreachable"
    # They were told that there is none, and read of none. Whether it was
    # made is looked up when the service is back: it wasn't.
    assert c.get(path).get_json()["copy"] is None
    service.away = False
    assert c.get(path).get_json()["copy"] is None
    assert all(x.ended_at for x in FixCopy.query)


def test_a_copy_that_cannot_be_reached_is_not_gone(app, ready, service,
                                                   erasing):
    """Somebody was in it, then the service of the copies is silent."""
    row, version = ready
    go_in(app, row)
    c, path = client(app), f"/api/fix-requests/{row.id}/copy"
    service.away = True
    data = c.get(path).get_json()
    assert data["possible"] is False
    assert (data["copy"]["state"], data["copy"]["reached"]) == (
        "ready", False)
    assert data["copy"]["until"].startswith("2027-01-05T10:00")
    # Erase it now: taken, and carried out when the service answers.
    assert c.delete(path).get_json() == {"erased": False, "reached": False}
    assert erasing == [FixCopy.query.one().id]
    data = c.get(path).get_json()
    assert (data["copy"]["state"], data["erased_because"]) == (
        "erasing", None)
    for _ in range(3):
        c.get(path)                     # looking queues nothing more
    assert len(erasing) == 1
    assert c.post(path + "/ticket", json={
        "for": "enter"}).get_json()["code"] == "erasing"
    assert [x["state"] for x in service.copies.values()] == ["ready"]
    service.away = False
    assert fix_requests.erased_by_now(erasing[0]) is True
    assert [x["state"] for x in service.copies.values()] == ["gone"]
    assert c.get(path).get_json()["copy"] is None


def test_erasing_goes_on_when_the_service_falls_silent(
        app, ready, service, erasing, monkeypatch):
    """It takes the request, then doesn't answer whether it is done."""
    go_in(app, ready[0])
    c, path = client(app), f"/api/fix-requests/{ready[0].id}/copy"

    def call(method, p, body=None, timeout=None):
        if method == "DELETE":
            return {"state": "erasing"}
        raise fix_copies.CopiesError("unreachable")
    monkeypatch.setattr(fix_copies, "_call", call)
    res = c.delete(path)
    assert (res.status_code, res.get_json()) == (
        200, {"erased": False, "reached": False})
    assert len(erasing) == 1


def test_two_tabs_make_one_copy(app, ready, service, erasing, monkeypatch):
    """The second press comes while the service is asked for the first."""
    row, version = ready
    real, second = fix_copies.make, []

    def meanwhile(*args, **kw):
        monkeypatch.setattr(fix_copies, "make", real)
        with pytest.raises(fix_requests.Refused) as e:
            fix_requests.make_copy(user(), row, version.id, "sample")
        second.append(e.value.code)
        return real(*args, **kw)
    monkeypatch.setattr(fix_copies, "make", meanwhile)
    fix_requests.make_copy(user(), row, version.id, "sample")
    assert second == ["making"]
    assert [x["state"] for x in service.copies.values()] == ["making"]
    # Both had looked before either row was there: the database refuses.
    looked = fix_requests.copy_of
    monkeypatch.setattr(fix_requests, "copy_of", lambda *a, **kw: None)
    with pytest.raises(fix_requests.Refused) as e:
        fix_requests.make_copy(user(), row, version.id, "sample")
    assert e.value.code == "making"
    monkeypatch.setattr(fix_requests, "copy_of", looked)
    assert FixCopy.query.count() == 1


def test_erased_in_another_tab_while_it_is_being_made(
        app, ready, service, erasing, monkeypatch):
    row, version = ready
    real, path = fix_copies.make, f"/api/fix-requests/{row.id}/copy"

    def meanwhile(*args, **kw):
        assert client(app).delete(path).get_json()["erased"] is False
        return real(*args, **kw)
    monkeypatch.setattr(fix_copies, "make", meanwhile)
    monkeypatch.setattr(fix_requests, "wait_until_gone",
                        lambda copy, seconds: copy.ended_at is not None)
    with pytest.raises(fix_requests.Refused) as e:
        fix_requests.make_copy(user(), row, version.id, "sample")
    assert "erased while it was being made" in str(e.value)
    assert [x["state"] for x in service.copies.values()] == ["gone"]
    assert FixCopy.query.one().ended_at is not None


def test_a_copy_the_service_lost_is_gone(app, ready, service):
    row, version = ready
    c = client(app)
    path = f"/api/fix-requests/{row.id}/copy"
    c.post(path, json={"version_id": version.id, "seed": "own"})
    assert c.get(path).get_json()["copy"]["own"] == "waiting"
    service.copies.clear()
    gone = c.get(path).get_json()["copy"]
    assert (gone["state"], gone["ended"]) == ("gone", "lost")
    assert c.get(path).get_json()["copy"] is None
    assert c.post(path + "/ticket",
                  json={"for": "enter"}).status_code == 410


def sent(service):
    return [b for m, p, b in service.calls if (m, p) == ("POST", "/copies")]


@pytest.fixture
def erasing(monkeypatch):
    """The background job that goes on erasing: the ids it was given."""
    import sys
    import types
    module = types.ModuleType("backend.tasks.fix_requests")
    ids = []
    module.erase_copy = types.SimpleNamespace(delay=ids.append)
    monkeypatch.setitem(sys.modules, "backend.tasks.fix_requests", module)
    return ids


def make(app, ready, seed="own"):
    row, version = ready
    path = f"/api/fix-requests/{row.id}/copy"
    c = client(app)
    assert c.post(path, json={"version_id": version.id,
                              "seed": seed}).status_code == 202
    return c, path


def elsewhere(app, **values):
    """A setting changed by another request, behind this session's back."""
    _db.session.execute(_db.update(User).where(
        User.username == "ines").values(**values)
        .execution_options(synchronize_session=False))


def test_a_copy_of_an_account_without_ai_is_made_without_ai(app, ready,
                                                            service):
    c, path = make(app, ready, "sample")
    elsewhere(app, default_ai_usage="none")
    make(app, ready, "sample")
    assert [b["ai"] for b in sent(service)] == [True, False]
    assert all("limit_usd" not in b for b in sent(service))
    # It reaches no model, so nothing ends it: not another company's model
    # either, nor AI turned on again.
    elsewhere(app, preferred_model="gpt-6.2-astra")
    assert c.get(path).get_json()["copy"]["uses_ai"] is False
    elsewhere(app, default_ai_usage="chat")
    assert c.get(path).get_json()["copy"]["uses_ai"] is False
    assert c.post(path + "/ticket",
                  json={"for": "enter"}).status_code == 200


@pytest.mark.parametrize("purpose", ["enter", "bring"])
@pytest.mark.parametrize("change, why", [
    ({"default_ai_usage": "none"}, "ai_off"),
    ({"plan": "test"}, "ai_off"),
    ({"preferred_model": "gpt-6.2-astra"}, "provider")])
def test_no_way_into_a_copy_the_account_no_longer_allows(
        app, ready, service, erasing, change, why, purpose):
    c, path = make(app, ready)
    c.get(path)
    assert c.post(path + "/ticket", json={"for": purpose}).status_code == 200
    user()                                  # read by this session before
    elsewhere(app, **change)
    res = c.post(path + "/ticket", json={"for": purpose})
    assert res.status_code == 410 and "url" not in res.get_json()
    assert res.get_json()["erased_because"] == why
    assert [s["state"] for s in service.copies.values()] == ["gone"]
    # The page says it until there is another copy.
    data = c.get(path).get_json()
    assert (data["copy"], data["erased_because"]) == (None, why)
    make(app, ready)
    assert sent(service)[1]["ai"] is (why == "provider")
    assert sent(service)[1]["provider"] == (
        "openai" if why == "provider" else "anthropic")
    data = c.get(path).get_json()
    assert data["copy"] and data["erased_because"] is None


@pytest.mark.parametrize("saved, why", [
    ({"default_ai_usage": "none"}, "ai_off"),
    ({"preferred_model": "gpt-6.2-astra"}, "provider"),
    ({"default_ai_usage": "train"}, None)])
def test_saving_the_setting_erases_the_copy_at_once(
        app, ready, service, erasing, monkeypatch, saved, why):
    from backend.routes import dashboard
    monkeypatch.setattr(dashboard, "is_chat_model", lambda m: True)
    monkeypatch.setattr(dashboard, "_serialize_current_user", lambda: {})
    c, path = make(app, ready)
    c.get(path)
    assert c.put("/api/dashboard/user", json=saved).status_code == 200
    # Without any page of the copy being open.
    assert [s["state"] for s in service.copies.values()] == [
        "gone" if why else "ready"]
    assert FixCopy.query.one().erased_because == why


def test_another_model_of_the_same_company_changes_nothing(app, ready,
                                                           service):
    app.config["SUPPORTED_MODELS"]["claude-sonnet-5.6"] = {
        "provider": "anthropic"}
    c, path = make(app, ready)
    elsewhere(app, preferred_model="claude-sonnet-5.6",
              default_ai_usage="train")
    assert c.get(path).get_json()["copy"]["state"] == "ready"


def test_a_setting_changed_back_says_nothing_untrue(app, ready, service,
                                                    erasing):
    c, path = make(app, ready)
    elsewhere(app, default_ai_usage="none")
    assert c.get(path).get_json()["erased_because"] == "ai_off"
    elsewhere(app, default_ai_usage="chat")
    assert c.get(path).get_json()["erased_because"] is None


def test_a_service_that_is_away_ends_nothing_but_the_way_in(
        app, ready, service, erasing):
    c, path = make(app, ready)
    c.get(path)
    service.away = True
    elsewhere(app, default_ai_usage="none")
    fix_requests.settings_changed(user())
    copy = FixCopy.query.one()
    assert (copy.erased_because, copy.ended_at) == ("ai_off", None)
    assert erasing == [copy.id]             # goes on until it is gone
    assert fix_requests.erased_by_now(copy.id) is False
    # Back again, and AI turned on again: this copy stays closed.
    service.away = False
    elsewhere(app, default_ai_usage="chat")
    assert c.post(path + "/ticket",
                  json={"for": "enter"}).status_code == 410
    assert [s["state"] for s in service.copies.values()] == ["gone"]


def test_the_background_job_ends(app, ready, service, erasing):
    c, path = make(app, ready)
    copy = FixCopy.query.one()
    service.away = True
    copy.until = datetime.utcnow() - timedelta(hours=2)
    _db.session.commit()
    assert fix_requests.erased_by_now(copy.id) is True
    service.away = False
    assert fix_requests.erased_by_now(copy.id) is True
    assert copy.ended_at is not None
    assert fix_requests.erased_by_now(12345) is True


def test_ai_turned_off_while_the_copy_is_being_made(app, ready, service,
                                                    erasing, monkeypatch):
    row, version = ready
    real = fix_copies.make

    def slow(*args, **kw):
        elsewhere(app, default_ai_usage="none")
        fix_requests.settings_changed(user())   # finds no copy there yet
        return real(*args, **kw)
    monkeypatch.setattr(fix_copies, "make", slow)
    res = client(app).post(f"/api/fix-requests/{row.id}/copy", json={
        "version_id": version.id, "seed": "own"})
    assert res.get_json()["code"] == "settings"
    assert [s["state"] for s in service.copies.values()] == ["gone"]


def test_a_copy_made_after_the_answer_was_lost_is_erased_too(
        app, ready, service, erasing, monkeypatch):
    row, version = ready
    real = fix_copies.make

    def lost(*args, **kw):
        real(*args, **kw)
        raise fix_copies.CopiesError("unreachable")
    monkeypatch.setattr(fix_copies, "make", lost)
    res = client(app).post(f"/api/fix-requests/{row.id}/copy", json={
        "version_id": version.id, "seed": "empty"})
    assert res.get_json()["code"] == "unreachable"
    assert [s["state"] for s in service.copies.values()] == ["gone"]


def test_the_builder_and_the_owner_see_what_a_copy_refused(
        app, ready, service, queued):
    row, version = ready
    go_in(app, row, seed="own")
    c, path = client(app), f"/api/fix-requests/{row.id}/copy"
    assert "REFUSED" not in run(app, "list")
    next(iter(service.copies.values()))["alarms"] = {"none": 2}
    c.get(path)
    c.post(f"/api/fix-requests/{row.id}/answer", json={
        "version_id": version.id, "answer": "works"})
    for command in ("list", "answers", "accepted"):
        assert ("REFUSED IN ITS COPIES: 2 tries to send words of an entry "
                "marked AI usage None") in run(app, command)
    # A door counts to ten and no further.
    FixCopy.query.one().alarms = {"none": 10}
    _db.session.commit()
    assert "10 or more tries to send words" in run(app, "list")
    # The person isn't told: it is about the version, not about them.
    assert "alarms" not in json.dumps(c.get(path).get_json())


def test_own_entries_need_their_own_setting(app, ready, service):
    """Off until the walls were tested by somebody else: the server refuses
    them, whatever the page asks for; the other starts work."""
    from backend.config import Config
    assert Config.FIX_COPIES_OWN_ENTRIES is False
    row, version = ready
    c = client(app)
    path = f"/api/fix-requests/{row.id}/copy"
    assert c.get(path).get_json()["own_entries"] is True
    c.post(path, json={"version_id": version.id, "seed": "own"})
    app.config["FIX_COPIES_OWN_ENTRIES"] = False
    # Switched off while a copy waits for the entries.
    res = c.post(path + "/ticket", json={"for": "bring"})
    assert res.status_code == 409 and res.get_json()["code"] == "own_off"
    c.delete(path)
    assert c.get(path).get_json()["own_entries"] is False
    made = len(service.copies)
    res = c.post(path, json={"version_id": version.id, "seed": "own"})
    assert res.status_code == 409 and res.get_json()["code"] == "own_off"
    assert len(service.copies) == made
    res = c.post(path, json={"version_id": version.id, "seed": "sample"})
    assert res.status_code == 202


def test_ten_copies_a_day(app, ready, service):
    row, version = ready
    c = client(app)
    path = f"/api/fix-requests/{row.id}/copy"
    body = {"version_id": version.id, "seed": "empty"}
    for _ in range(fix_requests.COPIES_A_DAY):
        assert c.post(path, json=body).status_code == 202
    assert c.post(path, json=body).status_code == 429


def test_deleting_everything_erases_the_copy_and_the_requests(
        app, ready, service, tmp_path):
    row, version = ready
    me = user()
    client(app).post(f"/api/fix-requests/{row.id}/copy",
                     json={"version_id": version.id, "seed": "own"})
    said = FixAnswer(user_id=me.id, request_id=row.id,
                     version_id=version.id, answer="works")
    said.set_content("fine")
    _db.session.add(said)
    _db.session.commit()
    fix_requests.erase_all(me.id)
    assert [s["state"] for s in service.copies.values()] == ["gone"]
    from backend.utils import user_purge
    counts = user_purge.count_user_data(me.id)
    assert (counts["fix_copy"], counts["fix_answer"],
            counts["fix_request"]) == (1, 1, 1)
    # In the purge's order: a copy and an answer point at their request.
    keys = [key for _, key in user_purge._USER_TABLES]
    assert keys.index("fix_copy") < keys.index("fix_request")
    assert keys.index("fix_answer") < keys.index("fix_request")
    # What the builder wrote for everybody who asked stays.
    assert FixVersion.query.count() == 1 and FixCopy.query.count() == 1


def test_a_new_request_after_everything_was_deleted(app, ready, service,
                                                    erasing):
    """The copy for a request that is hidden now isn't confirmed as gone."""
    from backend.models import UserDataPurge, UserDataPurgeHidden
    row, _ = ready
    go_in(app, row)
    job = UserDataPurge(
        user_id=user().id, status="scheduled", source="user",
        requested_by_id=user().id,
        scheduled_for=datetime.utcnow() + timedelta(days=30))
    _db.session.add(job)
    _db.session.flush()
    _db.session.add(UserDataPurgeHidden(
        job_id=job.id, kind="fix_request", row_id=row.id))
    _db.session.commit()
    _db.session.expunge_all()
    service.away = True
    new = file_it(app)
    path = f"/api/fix-requests/{new.id}/copy"
    assert client(app).get(path).get_json()["other"] is None
    fix_requests.erase_all(user().id)
    assert client(app).get(path).get_json()["other"] is None
    assert len(erasing) == 1


# ── Others who asked, old ones, not being built ─────────────────────────

def test_two_people_who_asked_for_the_same(app, github, service, queued):
    a, b = file_it(app), file_it(app, "other")
    run(app, "same-as", "--issue", str(b.issue_number), "--as",
        str(a.issue_number))
    assert "2 people told" in offer(app, a.issue_number)
    go_in(app, a)
    go_in(app, b, "other")
    say(app, a, "works")
    say(app, b, "not_yet", "Too small.", "other")
    out = run(app, "accepted")
    assert "1 of 2 who asked say it works" in out and "Too small." in out
    # Neither reads what the other said.
    mine = client(app).get(f"/api/fix-requests/{a.id}").get_json()
    assert "Too small." not in json.dumps(mine)


def test_nothing_is_written_under_an_issue_with_a_name(app, github, service,
                                                       queued):
    """An old issue shows who filed it; the sentence about somebody else's
    trial would be read as theirs."""
    old = FixRequest(issue_number=700, filed_issue_number=700, title="Old",
                     user_id=user().id, shows_name=True)
    _db.session.add(old)
    _db.session.commit()
    row = file_it(app, "other")
    run(app, "same-as", "--issue", str(row.issue_number), "--as", "700")
    offer(app, 700)
    go_in(app, row, "other")
    one = client(app, "other").get(
        f"/api/fix-requests/{row.id}").get_json()["request"]
    assert one["public_sentences"] is None
    # Also after the named account is gone: the label is not.
    _db.session.delete(_db.session.get(FixRequest, old.id))
    _db.session.commit()
    say(app, row, "works", name="other")
    assert github["comments"] == []


@pytest.mark.parametrize("waiting", ["failed", "pending"])
@pytest.mark.parametrize("how", ["same-as", "named later",
                                 "named, then same-as"])
def test_a_sentence_from_before_is_not_written_under_a_name(
        app, github, service, queued, monkeypatch, waiting, how):
    """The answer was given while the issue showed nobody's name; since
    then the request follows one that does."""
    row = file_it(app, "other")
    offer(app, row.issue_number)
    version = go_in(app, row, "other")
    version.pull_number = None
    monkeypatch.setattr(fix_requests, "post_sentence", lambda i: None)
    say(app, row, "works", name="other")
    monkeypatch.undo()
    said = FixAnswer.query.one()
    said.public_state = waiting
    said.created_at = datetime.utcnow() - timedelta(hours=1)
    old = FixRequest(
        issue_number=700, filed_issue_number=700, title="Old",
        user_id=user().id, shows_name=True)
    _db.session.add(old)
    _db.session.commit()
    if how == "same-as":
        run(app, "same-as", "--issue", str(row.issue_number), "--as", "700")
    else:
        old.issue_number = row.issue_number
        _db.session.commit()
    if how == "named, then same-as":
        _db.session.add(FixRequest(
            issue_number=701, filed_issue_number=701, title="Another",
            user_id=user().id))
        _db.session.commit()
        run(app, "same-as", "--issue", str(row.issue_number), "--as", "701")
        # It takes the name along, which is one door; the other:
        FixRequest.query.filter_by(issue_number=701).update(
            {"shows_name": False})
        _db.session.commit()
        old.issue_number = said.version.issue_number
        old.shows_name = True
        _db.session.commit()
    comments = []
    monkeypatch.setattr("backend.utils.github.comment",
                        lambda n, text: comments.append(n))
    run(app, "answers", "--retry")
    fix_requests.post_sentence(said.id)     # the job, late
    assert comments == []
    assert _db.session.get(FixAnswer, said.id).public_state == "none"
    one = client(app, "other").get(
        f"/api/fix-requests/{row.id}").get_json()["request"]
    # The next answer is about the issue followed now.
    named_now = how != "named, then same-as"
    assert (one["public_sentences"] is None) == named_now


def test_a_late_sentence_stands_where_that_version_was_made(
        app, github, service, queued, monkeypatch):
    row = file_it(app, "other")
    number = row.issue_number
    offer(app, number)
    go_in(app, row, "other").pull_number = None
    monkeypatch.setattr(fix_requests, "post_sentence", lambda i: None)
    say(app, row, "works", name="other")
    monkeypatch.undo()
    _db.session.add(FixRequest(
        issue_number=701, filed_issue_number=701, title="Another",
        user_id=user().id))
    _db.session.commit()
    run(app, "same-as", "--issue", str(number), "--as", "701")
    comments = []
    monkeypatch.setattr("backend.utils.github.comment",
                        lambda n, text: comments.append(n))
    fix_requests.post_sentence(FixAnswer.query.one().id)
    assert comments == [number]


@pytest.mark.parametrize("state, type", [
    ("live", fix_requests.LIVE), ("declined", fix_requests.DECLINED)])
def test_who_asks_for_something_decided_already_hears_it(
        app, github, service, monkeypatch, state, type):
    a, b = file_it(app), file_it(app, "other", IPHONE)
    if state == "live":
        close(app, a.issue_number)
        deployed(monkeypatch)
        lines(app)
    else:
        run(app, "close", "--issue", str(a.issue_number), "--reason", "R")
    since = _db.session.get(FixRequest, a.id).state_at
    run(app, "same-as", "--issue", str(b.issue_number), "--as",
        str(a.issue_number))
    [line] = lines(app, "other")
    assert line["type"] == type
    assert line["body"] == ("R" if state == "declined" else None)
    assert _db.session.get(FixRequest, b.id).state_at == since


def github_says(monkeypatch, **issue):
    class Answer:
        ok, status_code = True, 200

        def json(self):
            return {"title": "T", "state": "open", "labels": [], **issue}
    monkeypatch.setattr("backend.fix_requests_cli.requests.get",
                        lambda *a, **kw: Answer())


def test_an_issue_closed_as_a_duplicate_is_not_forgotten(
        app, github, service, monkeypatch):
    row = file_it(app)
    n = str(row.issue_number)
    assert close(app, row.issue_number, "duplicate")["status"] == "noted"
    assert (state_of(row), lines(app)) == ("heard", [])
    assert "CLOSED ON GITHUB AS A DUPLICATE" in run(app, "list")
    one = client(app).get("/api/fix-requests").get_json()["requests"][0]
    assert one["on_github"] == "duplicate"
    # It repeats one that nobody asked for from Loore.
    assert "same number" in run(app, "same-as", "--issue", n, "--as", n,
                                ok=False)
    github_says(monkeypatch, labels=[{"name": "loore:other"}])
    assert "import-old" in run(app, "same-as", "--issue", n, "--as", "12",
                               ok=False)
    github_says(monkeypatch, state="closed")
    assert "closed already" in run(app, "same-as", "--issue", n, "--as",
                                   "12", ok=False)
    github_says(monkeypatch)
    run(app, "same-as", "--issue", n, "--as", "12")
    out = run(app, "list")
    assert "#12" in out and "DUPLICATE" not in out
    close(app, 12)
    deployed(monkeypatch)
    assert [x["type"] for x in lines(app)] == [fix_requests.LIVE]


@pytest.mark.parametrize("action, how, says", [
    ("deleted", "deleted", "DELETED ON GITHUB"),
    ("transferred", "moved", "MOVED TO ANOTHER REPOSITORY")])
def test_an_issue_that_left_the_repository_is_seen(app, github, service,
                                                   action, how, says):
    row = file_it(app)
    close(app, row.issue_number, None, action=action)
    assert says in run(app, "list")
    path = f"/api/fix-requests/{row.id}"
    assert client(app).get(path).get_json()["request"]["on_github"] == how
    # Whatever the builder says next takes its place.
    run(app, "close", "--issue", str(row.issue_number), "--reason", "R")
    assert client(app).get(path).get_json()["request"]["on_github"] is None


def test_live_is_told_by_one_of_two_requests(tmp_path, monkeypatch):
    """Two requests of one page load: both have read "released" before
    either has said "live"."""
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=f"sqlite:///{tmp_path}/a.db", TESTING=True,
        FIX_REQUESTS_V1=True)
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        _db.session.add(User(username="ines", approved=True))
        _db.session.commit()
        _db.session.add(FixRequest(
            issue_number=1, filed_issue_number=1, title="T",
            user_id=user().id, state="released",
            state_at=datetime(2026, 1, 1)))
        _db.session.commit()
    now, inside = fix_requests._now, []

    def the_other_first():
        if not inside:
            inside.append(1)
            with app.app_context():
                fix_requests.settle_live(user())
        return now()
    monkeypatch.setattr(fix_requests, "_now", the_other_first)
    with app.app_context():
        fix_requests.settle_live(user())
        assert inside and UserNotification.query.count() == 1
        assert FixRequest.query.one().state == "live"
        _db.session.remove()
        _db.engine.dispose()


def test_a_second_delivery_of_closed_changes_nothing(app, github,
                                                     monkeypatch):
    row = file_it(app)
    close(app, row.issue_number)
    deployed(monkeypatch, 0)
    close(app, row.issue_number)        # GitHub says it once more
    assert [x["type"] for x in lines(app)] == [fix_requests.LIVE]
    assert state_of(row) == "live"


def test_not_being_built_says_why(app, github):
    row = file_it(app)
    run(app, "close", "--issue", str(row.issue_number), "--reason",
        "The menu would get longer for everybody.")
    [line] = lines(app)
    assert line["type"] == fix_requests.DECLINED
    assert line["body"] == "The menu would get longer for everybody."
    # Closing it on GitHub afterwards tells nothing twice.
    assert close(app, row.issue_number, "not_planned")["status"] == "noted"
    assert len(lines(app)) == 1
    assert _db.session.get(FixRequest, row.id).reason


def test_an_old_issue_is_tied_by_the_persons_own_reply(app, github, service,
                                                       queued, monkeypatch):
    app.config["FIX_REQUESTS_V1"] = False
    reply = proposal()
    client(app).post("/api/github/create-issue",
                     json={"llm_node_id": reply.id})
    app.config["FIX_REQUESTS_V1"] = True
    # The issue names "other", as after two people exchanged usernames.

    class Answer:
        ok = True

        def json(self):
            return {"title": "Old", "state": "open",
                    "created_at": datetime.utcnow().strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
                    "labels": [{"name": "loore"}, {"name": "loore:other"}]}
    monkeypatch.setattr("backend.fix_requests_cli.requests.get",
                        lambda *a, **kw: Answer())
    run(app, "import-old", "--issue", "901")
    assert "not tied yet" in run(app, "list")
    assert "0 people told" in offer(app, 901)
    assert lines(app, "other") == []
    [line] = lines(app)
    assert line["type"] == fix_requests.READY
    row = FixRequest.query.one()
    assert row.user_id == user().id
    # The issue shows a name: nothing about the trial is written there.
    c = client(app)
    one = c.get(f"/api/fix-requests/{row.id}").get_json()["request"]
    assert one["public_sentences"] is None
    go_in(app, row)
    say(app, row, "works")
    assert github["comments"] == [] and queued == []


def test_a_line_that_is_no_longer_true_is_taken_back(app, github, service):
    row = file_it(app)
    n = str(row.issue_number)
    close(app, row.issue_number, "not_planned")
    assert [x["type"] for x in lines(app)] == [fix_requests.DECLINED]
    close(app, row.issue_number, action="reopened")
    assert (state_of(row), lines(app)) == ("building", [])
    offer(app, row.issue_number)
    assert [x["type"] for x in lines(app)] == [fix_requests.READY]
    run(app, "building", "--issue", n)
    assert (state_of(row), lines(app)) == ("building", [])


def test_the_menu_shows_it_only_to_who_asked(app, github):
    file_it(app)
    assert fix_requests.user_fields(user())["has_fix_requests"] is True
    assert fix_requests.user_fields(user("other")) == {
        "fix_requests_enabled": True, "has_fix_requests": False}


def test_a_copy_is_not_given_up_for_one_that_cannot_be_made(app, ready,
                                                            service):
    c, path = make(app, ready, "sample")
    c.get(path)
    service.unwatched = True
    assert c.get(path).get_json()["possible"] is False
    res = c.post(path, json={"version_id": ready[1].id, "seed": "sample"})
    assert (res.status_code, res.get_json()["code"]) == (503, "unreachable")
    assert c.get(path).get_json()["copy"]["state"] == "ready"


def test_a_copy_made_for_another_request_is_named_first(app, ready, service):
    c, path = make(app, ready, "sample")
    row, version = ready
    other = file_it(app)
    offer(app, other.issue_number)
    there = f"/api/fix-requests/{other.id}/copy"
    assert c.get(path).get_json()["other"] is None
    assert c.get(there).get_json()["other"] == {
        "request_id": row.id, "title": row.title}
    _db.session.query(FixCopy).update({"until": datetime(2020, 1, 1)})
    _db.session.commit()
    assert c.get(there).get_json()["other"] is None


def test_who_was_in_a_copy_can_say_so_after_it_is_gone(app, ready, service):
    c, path = make(app, ready, "sample")
    row, version = ready
    one = f"/api/fix-requests/{row.id}"

    def tried():
        return c.get(one).get_json()["request"]["versions"][0]["tried"]
    assert tried() is False
    c.get(path)                      # ready by now
    assert c.post(path + "/ticket", json={"for": "enter"}).status_code == 200
    assert tried() is True
    assert c.delete(path).get_json() == {"erased": True, "reached": True}
    assert c.post(one + "/answer", json={
        "version_id": version.id, "answer": "works"}).status_code == 200
    assert c.get(one).get_json()["request"]["state"] == "accepted"
