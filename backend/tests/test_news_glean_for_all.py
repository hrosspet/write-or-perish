"""News and World risks for everyone (NEWS_GLEAN_FOR_ALL,
WORLD_RISKS_FOR_ALL; Peter, 2026-12-16: "open to everyone when Beta
releases").

Both switches off: a plain account is exactly as before (no source
fields, People only, the news routes refuse it, Glean's default from X
data). NEWS_GLEAN_FOR_ALL on: every account inside Glean's rollout gate
gets News, and every source is ticked by default, People too, also
without X data (Peter, 2026-12-22), through the same checks as any glean:
AI usage None, the spend ceiling, the Glean switch and the source ticks. World risks stays an admin's until its own
switch is on. The task side (a glean run with the model mocked) is in
test_news_glean_for_all_task.py.
"""
from datetime import datetime

import pytest

from backend.tests.test_read_routes import (  # noqa: F401 (fixture)
    app, _login, _make_node, _make_user, _db, Node,
)
from backend.models import SentinelLogin
from backend.utils import glean_sources as gs
from backend.utils.glean import glean_enabled
from backend.utils.news_glean import NEWS_DENIED_MESSAGE, news_glean_available


@pytest.fixture
def dash(app, monkeypatch):  # noqa: F811
    from backend.routes.dashboard import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    monkeypatch.setitem(app.config, "SENTINEL_SITE", "https://monitor.example")
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", True)
    # Glean's rollout gate open, as on a server where everyone gleans.
    monkeypatch.setitem(app.config, "GLEAN_FOR_ALL", True)
    monkeypatch.setitem(app.config, "NEWS_GLEAN_FOR_ALL", False)
    monkeypatch.setitem(app.config, "WORLD_RISKS_FOR_ALL", False)
    # The test app's one read model as the Glean model, so the model these
    # tests name is among a person's choices (glean.glean_choices; Peter,
    # 2026-12-21: anyone but an admin picks the Glean models alone).
    monkeypatch.setitem(app.config, "GLEAN_MODEL_OPENAI", "gpt-5")
    return app


def _set(app, monkeypatch, **switches):  # noqa: F811
    for key, value in switches.items():
        monkeypatch.setitem(app.config, key, value)


def _plain(name="ana", **kw):
    """An ordinary account with no Glean choice of its own and no X or
    Community Archive data (the fixture's default turns Glean on)."""
    kw.setdefault("glean_enabled", None)
    return _make_user(name, **kw)


def _sign_in():
    row = SentinelLogin(site="https://monitor.example")
    row.set_token("tok")
    _db.session.add(row)
    _db.session.commit()


def _client(app, user):  # noqa: F811
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    _login(client, user.id)
    return client


def _post(client, path, node_id):
    return client.post(f"/api/read/{path}/from-node/{node_id}",
                       json={"model": "gpt-5"})


def _me(app, user):  # noqa: F811
    return _client(app, user).get("/api/dashboard/").get_json()["user"]


# ── Both switches off: as before ───────────────────────────────────────

def test_with_both_switches_off_a_plain_account_is_as_before(dash):
    _sign_in()
    ana = _plain()
    xan = _plain("xan", twitter_id="x-1")
    entry = _make_node(ana)
    x_entry = _make_node(xan)
    _db.session.commit()
    # Glean's default from X data, no source fields, People only.
    assert glean_enabled(ana) is False and glean_enabled(xan) is True
    assert gs.user_fields(ana) == gs.user_fields(xan) == {}
    assert gs.enabled(ana) == [] and gs.enabled(xan) == ["people"]
    assert news_glean_available(xan) is False
    me = _me(dash, xan)
    assert me["news_glean_available"] is False
    assert not {"glean_sources", "glean_source",
                "glean_source_choices"} & set(me)
    # The news routes refuse; the People route is as before.
    for user, node in ((ana, entry), (xan, x_entry)):
        r = _post(_client(dash, user), "news", node.id)
        assert r.status_code == 403
        assert r.get_json()["error"] == NEWS_DENIED_MESSAGE
        r = _post(_client(dash, user), "world-risks", node.id)
        assert r.status_code == 403
    assert _client(dash, xan).post(
        f"/api/read/from-node/{x_entry.id}",
        json={"model": "gpt-5"}).status_code == 202
    assert _client(dash, ana).post(
        f"/api/read/from-node/{entry.id}",
        json={"model": "gpt-5"}).status_code == 403   # Glean is off
    rows = _client(dash, xan).get("/api/read/sources").get_json()
    assert [r["key"] for r in rows["sources"]] == ["people"]


def test_with_both_switches_off_an_admin_is_as_before(dash):
    """The experiment's admin view: all three sources listed, World risks
    greyed with the sign-in command, People by X data."""
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    fields = gs.user_fields(boss)
    assert [s["key"] for s in fields["glean_sources"]] == ["people", "news"]
    choices = {c["key"]: c for c in fields["glean_source_choices"]}
    assert list(choices) == ["people", "news", "world_risks"]
    assert choices["people"]["ticked"] is True
    assert "Sentinel sign-in" in choices["world_risks"]["note"]


# ── NEWS_GLEAN_FOR_ALL ─────────────────────────────────────────────────

def test_news_for_all_gives_a_plain_account_people_and_news(dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain()
    entry = _make_node(ana, content="thinking about batteries")
    _db.session.commit()
    # Glean is on by default without X data, with both sources; its button
    # gleans the tweets until the person picks News.
    assert glean_enabled(ana) is True
    me = _me(dash, ana)
    assert me["glean_enabled"] is True
    assert me["news_glean_available"] is True
    assert me["glean_sources"] == [{"key": "people", "name": "People"},
                                   {"key": "news", "name": "News"}]
    assert me["glean_source"] == "people"
    # Account lists the sources offered to the account, World risks not.
    assert me["glean_source_choices"] == [
        {"key": "people", "name": "People", "available": True,
         "ticked": True, "note": None},
        {"key": "news", "name": "News", "available": True,
         "ticked": True, "note": None},
    ]
    rows = _client(dash, ana).get("/api/read/sources").get_json()
    assert [r["key"] for r in rows["sources"]] == ["people", "news"]
    assert rows["selected"] == "people"
    # The route attaches the news prompt, a live read on the read model.
    r = _post(_client(dash, ana), "news", entry.id)
    assert r.status_code == 202, r.get_json()
    data = r.get_json()
    prompt = Node.query.get(data["prompt_node_id"])
    reply = Node.query.get(data["llm_node_id"])
    assert prompt.prompt_key == "read_news"
    assert prompt.privacy_level == "private" and prompt.ai_usage == "chat"
    assert (reply.llm_model, reply.ai_usage) == ("gpt-5", "chat")
    assert '"_live"' in reply.tool_calls_meta
    # Pressed again in the thread it gleans again.
    reply.llm_task_status = "completed"
    _db.session.commit()
    again = _post(_client(dash, ana), "news", reply.id).get_json()
    assert '"_news_read"' in Node.query.get(
        again["llm_node_id"]).tool_calls_meta


def test_people_unticked_refuses_the_people_route(dash, monkeypatch):
    """An app that predates the sources gleans with the People route: for
    an account whose People is unticked it is refused, not run."""
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(glean_sources="news")
    entry = _make_node(ana)
    _db.session.commit()
    r = _client(dash, ana).post(f"/api/read/from-node/{entry.id}",
                                json={"model": "gpt-5"})
    assert r.status_code == 403
    assert "People is not among your Glean sources" in r.get_json()["error"]
    assert Node.query.count() == 1
    # Ticked on the Account page, People gleans.
    client = _client(dash, ana)
    r = client.put("/api/dashboard/user",
                   json={"glean_sources": ["people", "news"]})
    assert r.status_code == 200, r.get_json()
    assert client.post(f"/api/read/from-node/{entry.id}",
                       json={"model": "gpt-5"}).status_code == 202


def test_an_account_with_x_data_keeps_people_and_gets_news(
        dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    xan = _plain("xan", twitter_id="x-1")
    _db.session.commit()
    assert gs.enabled(xan) == ["people", "news"]
    assert gs.selected(xan) == "people"


def test_an_account_that_turned_glean_on_keeps_its_tweets(dash, monkeypatch):
    """Before News was open to it, turning Glean on chose the tweets."""
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(glean_enabled=True)
    _db.session.commit()
    assert gs.enabled(ana) == ["people", "news"]
    assert gs.selected(ana) == "people"


def test_an_explicit_glean_off_stays_off(dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(glean_enabled=False)
    entry = _make_node(ana)
    _db.session.commit()
    assert gs.enabled(ana) == []
    r = _post(_client(dash, ana), "news", entry.id)
    assert r.status_code == 403
    assert r.get_json()["error"].startswith("Glean is off")
    assert Node.query.count() == 1


def test_news_unticked_refuses_the_news_route(dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(glean_sources="people")
    entry = _make_node(ana)
    _db.session.commit()
    r = _post(_client(dash, ana), "news", entry.id)
    assert r.status_code == 403
    assert "News is not among your Glean sources" in r.get_json()["error"]
    assert Node.query.count() == 1


def test_news_for_all_stays_inside_the_rollout_gate(dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True, GLEAN_FOR_ALL=False,
         GLEAN_USER_IDS=set())
    ana = _plain()
    entry = _make_node(ana)
    _db.session.commit()
    assert news_glean_available(ana) is False
    assert gs.user_fields(ana) == {}
    me = _me(dash, ana)
    assert me["glean_available"] is False and me["glean_enabled"] is False
    assert _post(_client(dash, ana), "news", entry.id).status_code == 403
    # A listed account is inside the gate.
    monkeypatch.setitem(dash.config, "GLEAN_USER_IDS", {ana.id})
    assert news_glean_available(ana) is True
    assert _post(_client(dash, ana), "news", entry.id).status_code == 202


def test_ai_usage_none_still_blocks(dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(default_ai_usage="none")
    entry = _make_node(ana)
    bea = _plain("bea")
    private = _make_node(bea, ai_usage="none")
    _db.session.commit()
    r = _post(_client(dash, ana), "news", entry.id)
    assert r.status_code == 403
    assert r.get_json()["scope"] == "account"
    r = _post(_client(dash, bea), "news", private.id)
    assert r.status_code == 403
    assert r.get_json()["code"] is not None
    assert Node.query.count() == 2


def test_an_account_over_its_ceiling_is_refused(dash, monkeypatch):
    from backend.utils.spend import SpendCapExceeded, current_month
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain(spend_blocked_month=current_month(datetime.utcnow()))
    entry = _make_node(ana)
    _db.session.commit()
    with pytest.raises(SpendCapExceeded):
        _post(_client(dash, ana), "news", entry.id)
    _db.session.rollback()
    assert Node.query.count() == 1


def test_a_typed_placeholder_stays_an_admins(dash, monkeypatch):
    """Only the news prompt "Glean news" attaches reads the news for an
    account other than an admin's: {news_items} typed into an entry is
    refused before any node is written."""
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    ana = _plain()
    entry = _make_node(ana, content="Read me {news_items?days=3} please")
    _db.session.commit()
    r = _client(dash, ana).post(f"/api/nodes/{entry.id}/llm",
                                json={"model": "gpt-5"})
    assert r.status_code == 400
    assert r.get_json()["error"] == NEWS_DENIED_MESSAGE
    assert Node.query.count() == 1


# ── World risks ────────────────────────────────────────────────────────

def test_world_risks_stays_an_admins_without_its_own_switch(
        dash, monkeypatch):
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    _sign_in()
    ana = _plain()
    entry = _make_node(ana)
    _db.session.commit()
    assert gs.enabled(ana) == ["people", "news"]
    keys = [c["key"] for c in gs.user_fields(ana)["glean_source_choices"]]
    assert keys == ["people", "news"]
    r = _post(_client(dash, ana), "world-risks", entry.id)
    assert r.status_code == 403
    assert r.get_json()["error"] == "World risks is not available on your account."
    # Its own switch on: offered, ticked by default, and it gleans.
    monkeypatch.setitem(dash.config, "WORLD_RISKS_FOR_ALL", True)
    assert gs.enabled(ana) == ["people", "news", "world_risks"]
    choices = gs.user_fields(ana)["glean_source_choices"]
    assert [c["key"] for c in choices] == ["people", "news", "world_risks"]
    assert all(c["note"] is None for c in choices)
    r = _post(_client(dash, ana), "world-risks", entry.id)
    assert r.status_code == 202, r.get_json()


def test_world_risks_alone_for_all(dash, monkeypatch):
    """WORLD_RISKS_FOR_ALL without NEWS_GLEAN_FOR_ALL: World risks beside
    People, and only while a sign-in is stored."""
    _set(dash, monkeypatch, WORLD_RISKS_FOR_ALL=True)
    ana = _plain()
    entry = _make_node(ana)
    _db.session.commit()
    # No sign-in: nothing changes for the account.
    assert glean_enabled(ana) is False and gs.user_fields(ana) == {}
    _sign_in()
    assert glean_enabled(ana) is True
    assert gs.enabled(ana) == ["people", "world_risks"]
    assert _post(_client(dash, ana), "news", entry.id).status_code == 403
    assert _post(_client(dash, ana), "world-risks",
                 entry.id).status_code == 202


def test_an_expired_sign_in_is_an_admins_matter(dash, monkeypatch):
    """The menu tells an admin to sign in again; anyone else sees what is
    waiting."""
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True, WORLD_RISKS_FOR_ALL=True)
    row = SentinelLogin(site="https://monitor.example",
                        expired_at=datetime.utcnow())
    row.set_token("tok")
    _db.session.add(row)
    boss = _make_user("boss", is_admin=True)
    ana = _plain()
    _db.session.commit()
    assert gs.waiting("world_risks", user=boss) == "Sign in to Sentinel again"
    assert gs.waiting("world_risks", user=ana) == "0 items from Sentinel"
    assert gs.note("world_risks", ana) is None
    assert gs.note("world_risks", boss).startswith("Sign in to Sentinel again")


def test_ticks_saved_keep_the_sources_not_listed_yet(dash, monkeypatch):
    """A plain account's Account page lists only the sources offered to
    it; one that opens later starts ticked, as its default."""
    _set(dash, monkeypatch, NEWS_GLEAN_FOR_ALL=True)
    _sign_in()
    xan = _plain("xan", twitter_id="x-1")
    _db.session.commit()
    client = _client(dash, xan)
    r = client.put("/api/dashboard/user", json={"glean_sources": ["news"]})
    assert r.status_code == 200, r.get_json()
    assert [s["key"] for s in r.get_json()["user"]["glean_sources"]] == [
        "news"]
    monkeypatch.setitem(dash.config, "WORLD_RISKS_FOR_ALL", True)
    _db.session.expire_all()
    assert gs.enabled(_db.session.get(type(xan), xan.id)) == [
        "news", "world_risks"]
    # Nothing ticked that the account is offered: refused, as before.
    r = client.put("/api/dashboard/user", json={"glean_sources": []})
    assert r.status_code == 400
