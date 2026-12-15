"""Glean's sources (NEWS_GLEAN_V1; utils/glean_sources.py).

With the experiment off, or for anyone but an admin, nothing changes:
the one source is People, and the user payload carries none of the new
fields. Inside it: the Account page's tick boxes (defaults: People by
Glean's own rule, News and World risks on), World risks offered only
with a stored Sentinel sign-in, the chosen source remembered on the
server (PUT /api/dashboard/user), the menu's rows (GET
/api/read/sources) with what is waiting, and a glean reply's payload
naming its source ("Glean again" repeats it).
"""
from datetime import datetime, timedelta

import pytest

from backend.tests.test_read_routes import (  # noqa: F401 (fixture)
    app, _login, _make_node, _make_user, _db, Node,
)
from backend.models import NewsItem, NewsRender, SentinelItem, SentinelLogin
from backend.utils import glean_sources as gs


@pytest.fixture
def dash(app, monkeypatch):  # noqa: F811
    from backend.routes.dashboard import dashboard_bp
    app.register_blueprint(dashboard_bp, url_prefix="/api/dashboard")
    monkeypatch.setitem(app.config, "SENTINEL_SITE", "https://monitor.example")
    return app


def _on(app, monkeypatch, value=True):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", value)


def _sign_in(expired=False):
    row = SentinelLogin(site="https://monitor.example",
                        expired_at=datetime.utcnow() if expired else None)
    row.set_token("tok")
    _db.session.add(row)
    _db.session.commit()


def _client(app, user):  # noqa: F811
    from flask import g
    g.pop("_login_user", None)
    client = app.test_client()
    _login(client, user.id)
    return client


def test_with_the_experiment_off_nothing_changes(dash, monkeypatch):
    _on(dash, monkeypatch, False)
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    assert gs.user_fields(boss) == {}
    assert gs.enabled(boss) == ["people"]
    user = _client(dash, boss).get("/api/dashboard/").get_json()["user"]
    assert not {"glean_sources", "glean_source",
                "glean_source_choices"} & set(user)
    rows = _client(dash, boss).get("/api/read/sources").get_json()
    assert rows == {"sources": [{"key": "people", "name": "People",
                                 "waiting": "tweets, last day"}],
                    "selected": "people"}


def test_a_non_admin_has_no_choice_inside_the_experiment(dash, monkeypatch):
    _on(dash, monkeypatch)
    monkeypatch.setitem(dash.config, "GLEAN_FOR_ALL", True)
    ana = _make_user("ana")
    _db.session.commit()
    assert gs.user_fields(ana) == {}
    assert gs.enabled(ana) == ["people"]


def test_glean_off_means_no_source(dash, monkeypatch):
    _on(dash, monkeypatch)
    boss = _make_user("boss", is_admin=True, glean_enabled=False)
    _db.session.commit()
    assert gs.enabled(boss) == []
    assert gs.user_fields(boss)["glean_sources"] == []
    assert gs.selected(boss) is None


def test_the_defaults_and_the_tick_boxes(dash, monkeypatch):
    _on(dash, monkeypatch)
    # No X or Community Archive data: People unticked by Glean's own rule.
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    fields = gs.user_fields(boss)
    assert [s["key"] for s in fields["glean_sources"]] == ["news"]
    assert fields["glean_source"] == "news"
    choices = {c["key"]: c for c in fields["glean_source_choices"]}
    assert choices["people"] == {"key": "people", "name": "People",
                                 "available": True, "ticked": False,
                                 "note": None}
    assert choices["world_risks"]["available"] is False
    assert "Sentinel sign-in" in choices["world_risks"]["note"]
    # With X data People is ticked; with a sign-in World risks is offered.
    boss.twitter_id = "x-1"
    _sign_in()
    assert gs.enabled(boss) == ["people", "news", "world_risks"]


def test_choices_are_stored_and_the_chosen_one_is_remembered(dash,
                                                             monkeypatch):
    _on(dash, monkeypatch)
    _sign_in()
    boss = _make_user("boss", is_admin=True, twitter_id="x-1")
    _db.session.commit()
    client = _client(dash, boss)
    r = client.put("/api/dashboard/user",
                   json={"glean_sources": ["world_risks", "people"]})
    assert r.status_code == 200, r.get_json()
    user = r.get_json()["user"]
    assert [s["key"] for s in user["glean_sources"]] == [
        "people", "world_risks"]
    r = client.put("/api/dashboard/user", json={"glean_source": "world_risks"})
    assert r.get_json()["user"]["glean_source"] == "world_risks"
    assert _db.session.get(type(boss), boss.id).glean_source == "world_risks"
    # Unticked, the chosen one falls back to the first enabled.
    client.put("/api/dashboard/user", json={"glean_sources": ["people"]})
    user = client.get("/api/dashboard/").get_json()["user"]
    assert user["glean_source"] == "people"


@pytest.mark.parametrize("body", [
    {"glean_source": "tweets"},
    {"glean_sources": ["news", "weather"]},
    {"glean_sources": "news"},
])
def test_unknown_sources_are_refused(dash, monkeypatch, body):
    _on(dash, monkeypatch)
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    r = _client(dash, boss).put("/api/dashboard/user", json=body)
    assert r.status_code == 400


def test_the_menu_rows_say_what_is_waiting(dash, monkeypatch):
    _on(dash, monkeypatch)
    _sign_in()
    boss = _make_user("boss", is_admin=True, twitter_id="x-1")
    now = datetime.utcnow()
    for n in range(3):
        _db.session.add(NewsItem(
            feed_key="bbc", feed_title="BBC", external_id=f"{n:064x}",
            url=f"https://news.example/{n}", title=f"Story {n}",
            title_key=f"story {n}", summary="s",
            published_at=now - timedelta(hours=n + 1), fetched_at=now))
    _db.session.add(NewsItem(
        feed_key="bbc", feed_title="BBC", external_id="f" * 64,
        url="https://news.example/old", title="Old", title_key="old",
        summary="s", published_at=now - timedelta(days=2), fetched_at=now))
    for n in range(2):
        _db.session.add(SentinelItem(
            sentinel_id=str(n), external_id=f"{n:064x}", title=f"Item {n}",
            url=f"https://w.example/{n}", summary="s", importance=7,
            digest_date="2026-12-02", in_report=True))
    _db.session.commit()
    rows = _client(dash, boss).get("/api/read/sources").get_json()["sources"]
    assert rows == [
        {"key": "people", "name": "People", "waiting": "tweets, last day"},
        {"key": "news", "name": "News", "waiting": "3 articles, last day"},
        {"key": "world_risks", "name": "World risks",
         "waiting": "2 items from Sentinel"},
    ]


def test_an_expired_sign_in_says_to_sign_in_again(dash, monkeypatch):
    _on(dash, monkeypatch)
    _sign_in(expired=True)
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    assert "world_risks" in gs.enabled(boss)
    assert gs.waiting("world_risks") == "Sign in to Sentinel again"
    choices = {c["key"]: c for c in gs.user_fields(boss)["glean_source_choices"]}
    assert choices["world_risks"]["note"].startswith("Sign in to Sentinel again")


def test_a_glean_reply_names_its_source(dash, monkeypatch):
    _on(dash, monkeypatch)
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    reply = _make_node(boss, parent_id=entry.id, node_type="llm",
                       llm_model="gpt-5")
    reply.llm_task_status = "completed"
    _db.session.add(NewsRender(node_id=reply.id, item_ids="", external_ids="",
                               item_count=0, source="world_risks",
                               list_count=12, shortlist_count=3, steps=2))
    _db.session.commit()
    data = _client(dash, boss).get(f"/api/nodes/{reply.id}").get_json()
    assert data["glean_source"] == "world_risks"
    assert data["world_risks_window"]["via"] == "Sentinel"
    assert data["world_risks_window"]["site"] == "https://monitor.example"
    assert "news_window" not in data


# ── The World risks route ──────────────────────────────────────────────

def _post_wr(client, node_id):
    return client.post(f"/api/read/world-risks/from-node/{node_id}",
                       json={"model": "gpt-5"})


def test_the_world_risks_route_needs_the_switch_and_a_sign_in(dash,
                                                             monkeypatch):
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    _db.session.commit()
    _on(dash, monkeypatch, False)
    assert _post_wr(_client(dash, boss), entry.id).status_code == 404
    _on(dash, monkeypatch)
    r = _post_wr(_client(dash, boss), entry.id)
    assert r.status_code == 403
    assert r.get_json()["error"] == (
        "World risks is not available on your account.")
    assert Node.query.count() == 1


def test_the_world_risks_route_attaches_its_prompt_then_gleans_again(
        dash, monkeypatch):
    _on(dash, monkeypatch)
    _sign_in()
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    _db.session.commit()
    client = _client(dash, boss)
    r = _post_wr(client, entry.id)
    assert r.status_code == 202, r.get_json()
    data = r.get_json()
    prompt = Node.query.get(data["prompt_node_id"])
    assert prompt.prompt_key == "read_world_risks"
    assert "{world_risks}" in prompt.get_content()
    reply = Node.query.get(data["llm_node_id"])
    reply.llm_task_status = "completed"
    _db.session.add(NewsRender(node_id=reply.id, item_ids="1",
                               external_ids="a" * 64, item_count=1,
                               source="world_risks"))
    _db.session.commit()
    again = _post_wr(_client(dash, boss), reply.id).get_json()
    node = Node.query.get(again["llm_node_id"])
    assert '"_world_risks_read"' in node.tool_calls_meta
    assert Node.query.filter_by(prompt_key="read_world_risks").count() == 1
    # A news glean in the same thread attaches its own prompt.
    news = _client(dash, boss).post(f"/api/read/news/from-node/{reply.id}",
                                    json={"model": "gpt-5"}).get_json()
    assert Node.query.get(news["prompt_node_id"]).prompt_key == "read_news"


def test_the_sign_in_command_prints_the_page_never_the_token(dash,
                                                            monkeypatch):
    from backend.news_cli import news_sentinel_login_command
    from backend.utils import sentinel

    def fake_sign_in(say, **_kw):
        say("  https://monitor.example/device?user_code=ABCD1234")
        return "reader"

    monkeypatch.setattr(sentinel, "sign_in", fake_sign_in)
    result = dash.test_cli_runner().invoke(news_sentinel_login_command)
    assert result.exit_code == 0, result.output
    assert "device?user_code=ABCD1234" in result.output
    assert "Signed in (role: reader)" in result.output


@pytest.mark.parametrize("path", ["news", "world-risks"])
def test_the_news_routes_follow_the_glean_switch_and_the_ticks(
        dash, monkeypatch, path):
    """As the People route: Glean off refuses; a source unticked on the
    Account page refuses too, before anything is attached."""
    _on(dash, monkeypatch)
    _sign_in()
    boss = _make_user("boss", is_admin=True, glean_enabled=False)
    entry = _make_node(boss)
    _db.session.commit()
    url = f"/api/read/{path}/from-node/{entry.id}"
    r = _client(dash, boss).post(url, json={"model": "gpt-5"})
    assert r.status_code == 403
    assert r.get_json()["error"].startswith("Glean is off")
    boss.glean_enabled = True
    boss.glean_sources = "people"
    _db.session.commit()
    r = _client(dash, boss).post(url, json={"model": "gpt-5"})
    assert r.status_code == 403
    assert "is not among your Glean sources" in r.get_json()["error"]
    assert Node.query.count() == 1
    boss.glean_sources = "news,world_risks"
    _db.session.commit()
    r = _client(dash, boss).post(url, json={"model": "gpt-5"})
    assert r.status_code == 202, r.get_json()


def test_glean_on_with_nothing_ticked_is_refused(dash, monkeypatch):
    """Glean with nothing to glean is Glean off: a list that leaves no
    source Loore can offer ticked is refused; the switch turns it off."""
    _on(dash, monkeypatch)
    boss = _make_user("boss", is_admin=True)
    _db.session.commit()
    client = _client(dash, boss)
    for ticked in ([], ["world_risks"]):   # World risks: no sign-in here
        r = client.put("/api/dashboard/user", json={"glean_sources": ticked})
        assert r.status_code == 400, ticked
        assert r.get_json()["error"] == (
            "Tick at least one source, or turn Glean off.")
    r = client.put("/api/dashboard/user", json={"glean_sources": ["news"]})
    assert r.status_code == 200
