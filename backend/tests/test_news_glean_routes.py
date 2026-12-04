"""POST /api/read/news/from-node/<id> and the news picks around it
(NEWS_GLEAN_V1, experimental).

Covers: the route answers 404 while the switch is off and 403 for a
non-admin; an admin's first press attaches the 'read_news' prompt by
reference with a live placeholder under it, on the read model, 'chat';
a press inside the thread gleans again (NEWS_FURTHER_MARKER, no second
prompt); a model typed into a chat under the news reply is not the read
model (the provider of the conversation is kept); the dashboard flag;
and a news pick's verdicts and its place outside the saved references
(test_news_pick_clip covers clipping the article).
"""
from backend.tests.test_read_routes import (  # noqa: F401 (fixture)
    app, _login, _make_node, _make_user, _db, Node, NodeContextArtifact,
    UserPrompt,
)
from backend.models import ExternalItem, FeedPick, NewsRender


def _on(app, monkeypatch, value=True):  # noqa: F811
    monkeypatch.setitem(app.config, "NEWS_GLEAN_V1", value)


def _post(client, node_id, **body):
    return client.post(f"/api/read/news/from-node/{node_id}",
                       json={"model": "gpt-5", **body})


def test_the_route_is_not_found_while_the_switch_is_off(app, monkeypatch):  # noqa: F811
    _on(app, monkeypatch, False)
    client = app.test_client()
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    _db.session.commit()
    _login(client, boss.id)
    assert _post(client, entry.id).status_code == 404
    assert Node.query.count() == 1


def test_a_non_admin_is_refused(app, monkeypatch):  # noqa: F811
    _on(app, monkeypatch)
    client = app.test_client()
    ana = _make_user("ana")
    entry = _make_node(ana)
    _db.session.commit()
    _login(client, ana.id)
    resp = _post(client, entry.id)
    assert resp.status_code == 403
    assert resp.get_json()["error"] == "Glean news is not available on your account."
    assert Node.query.count() == 1


def test_an_admin_gets_the_news_prompt_and_a_live_reply(app, monkeypatch):  # noqa: F811
    _on(app, monkeypatch)
    client = app.test_client()
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss, content="thinking about batteries",
                       ai_usage="train")
    _db.session.commit()
    _login(client, boss.id)

    resp = _post(client, entry.id)
    assert resp.status_code == 202, resp.get_json()
    data = resp.get_json()
    prompt = Node.query.get(data["prompt_node_id"])
    reply = Node.query.get(data["llm_node_id"])
    assert prompt.parent_id == entry.id
    assert prompt.content is None          # by reference, not a copy
    assert prompt.prompt_key == "read_news"
    assert prompt.privacy_level == "private" and prompt.ai_usage == "chat"
    link = NodeContextArtifact.query.filter_by(
        node_id=prompt.id, artifact_type="prompt").one()
    assert UserPrompt.query.get(link.artifact_id).prompt_key == "read_news"
    assert "{news_items?days=1}" in prompt.get_content()
    assert reply.parent_id == prompt.id
    assert (reply.llm_model, reply.ai_usage) == ("gpt-5", "chat")
    assert '"_live"' in reply.tool_calls_meta


def test_inside_a_news_thread_it_gleans_again(app, monkeypatch):  # noqa: F811
    _on(app, monkeypatch)
    client = app.test_client()
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    _db.session.commit()
    _login(client, boss.id)
    first = _post(client, entry.id).get_json()
    reply = Node.query.get(first["llm_node_id"])
    reply.llm_task_status = "completed"
    _db.session.add(NewsRender(node_id=reply.id, item_ids="1",
                               external_ids="a" * 64, item_count=1))
    _db.session.commit()

    again = _post(client, reply.id)
    assert again.status_code == 202, again.get_json()
    data = again.get_json()
    assert "prompt_node_id" not in data
    node = Node.query.get(data["llm_node_id"])
    assert node.parent_id == reply.id
    assert '"_news_read"' in node.tool_calls_meta
    assert '"_live"' in node.tool_calls_meta
    assert Node.query.filter_by(prompt_key="read_news").count() == 1


def test_a_tweet_glean_prompt_above_does_not_make_it_a_tweet_read(app, monkeypatch):  # noqa: F811
    """A news glean under a thread that gleaned tweets attaches its own
    prompt; nothing of the tweets' turn changes."""
    from backend.utils.llm_nodes import reply_news_turn, reply_read_turn
    _on(app, monkeypatch)
    client = app.test_client()
    boss = _make_user("boss", is_admin=True)
    entry = _make_node(boss)
    _db.session.commit()
    _login(client, boss.id)
    data = _post(client, entry.id).get_json()
    prompt = Node.query.get(data["prompt_node_id"])
    assert reply_read_turn(prompt) is None
    assert reply_news_turn(prompt) == "read"


ABOUT_THE_PLACEHOLDER = "How would a {news_items} slot work?"


def test_with_the_switch_off_the_placeholder_is_ordinary_text(app, monkeypatch):  # noqa: F811
    """An entry that writes about {news_items} gets its reply like any
    other while the switch is off, for anyone, and keeps its text."""
    _on(app, monkeypatch, False)
    client = app.test_client()
    ana = _make_user("ana")
    entry = _make_node(ana, content=ABOUT_THE_PLACEHOLDER)
    _db.session.commit()
    _login(client, ana.id)
    resp = client.post(f"/api/nodes/{entry.id}/llm", json={"model": "gpt-5"})
    assert resp.status_code == 202, resp.get_json()
    reply = Node.query.get(resp.get_json()["node_id"])
    assert reply.parent_id == entry.id and reply.llm_model == "gpt-5"
    assert Node.query.get(entry.id).get_content() == ABOUT_THE_PLACEHOLDER


def test_with_the_switch_on_a_typed_placeholder_is_refused_for_a_non_admin(app, monkeypatch):  # noqa: F811
    _on(app, monkeypatch, True)
    client = app.test_client()
    ana = _make_user("ana")
    entry = _make_node(ana, content=ABOUT_THE_PLACEHOLDER)
    _db.session.commit()
    _login(client, ana.id)
    resp = client.post(f"/api/nodes/{entry.id}/llm", json={"model": "gpt-5"})
    assert resp.status_code == 400
    assert resp.get_json()["error"] == (
        "Glean news is not available on your account.")


def test_the_dashboard_flag(app, monkeypatch):  # noqa: F811
    from backend.utils.news_glean import news_glean_available
    boss = _make_user("boss", is_admin=True)
    ana = _make_user("ana")
    _on(app, monkeypatch, False)
    assert news_glean_available(boss) is False
    _on(app, monkeypatch, True)
    assert news_glean_available(boss) is True
    assert news_glean_available(ana) is False
    assert news_glean_available(None) is False


# ── A news pick ────────────────────────────────────────────────────────

def _news_pick(user, reply, ext_id="b" * 64, url="https://news.example/x"):
    item = ExternalItem(user_id=user.id, source="news_pick",
                        external_id=ext_id, title="A story",
                        author_name="BBC World", url=url,
                        public_source=True)
    item.set_content("The feed's summary.")
    _db.session.add(item)
    _db.session.flush()
    pick = FeedPick(user_id=user.id, node_id=reply.id,
                    external_item_id=item.id, kind="news", rank=1,
                    relevance=50, recommended=True)
    pick.set_why("Why it matters to you.")
    _db.session.add(pick)
    _db.session.commit()
    return item, pick


def _news_reply(user):
    gpt = _make_user("gpt-5", twitter_id="llm-gpt-5")
    entry = _make_node(user)
    reply = _make_node(gpt, parent_id=entry.id, node_type="llm",
                       llm_model="gpt-5", human_owner=user)
    _db.session.commit()
    return reply


def test_a_news_pick_takes_both_verdicts(app):  # noqa: F811
    client = app.test_client()
    boss = _make_user("boss", is_admin=True)
    reply = _news_reply(boss)
    item, pick = _news_pick(boss, reply)
    _login(client, boss.id)
    # The body's "tweet" key is the picked item's own verdict, as for a
    # tweet: the API the card already speaks.
    r = client.post(f"/api/nodes/{reply.id}/feed-picks/{item.id}/verdict",
                    json={"intro": "good", "tweet": "bad"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert (body["intro_verdict"], body["feedback"]) == ("good", "bad")
    assert body["recommendation_kind"] == "news"
    assert FeedPick.query.get(pick.id).intro_verdict == "good"
    assert ExternalItem.query.get(item.id).feedback == "bad"
    # The list route and "Mark all as read" see it.
    picks = client.get(f"/api/nodes/{reply.id}/feed-picks").get_json()["picks"]
    assert [p["item"]["title"] for p in picks] == ["A story"]
    marked = client.post(f"/api/nodes/{reply.id}/feed-picks/read").get_json()
    assert str(item.id) in {str(k) for k in marked["read_at"]}


def test_a_news_pick_is_not_a_saved_reference(app):  # noqa: F811
    boss = _make_user("boss", is_admin=True)
    reply = _news_reply(boss)
    item, _ = _news_pick(boss, reply)
    assert not item.is_saved
    assert ExternalItem.query.filter(ExternalItem.saved()).count() == 0
    # The Saved References Digest counts saved rows only.
    from backend.models import READ_PICK_SOURCE
    clip = ExternalItem(user_id=boss.id, source="web_clip",
                        external_id="c" * 64, url="https://e.example/c")
    clip.set_content("a clipped page")
    tweet = ExternalItem(user_id=boss.id, source=READ_PICK_SOURCE,
                         external_id="123")
    tweet.set_content("a tweet")
    _db.session.add_all([clip, tweet])
    _db.session.commit()
    assert [i.source for i in ExternalItem.query.filter(
        ExternalItem.saved()).all()] == ["web_clip"]


def test_a_news_thread_reads_as_glean_text_by_others(app):  # noqa: F811
    """A news pick in an entry of the user's own counts as text they did
    not write (utils/foreign_text), as a tweet pick does."""
    from backend.utils.foreign_text import GLEAN, _reference_kinds
    boss = _make_user("boss", is_admin=True)
    reply = _news_reply(boss)
    item, _ = _news_pick(boss, reply)
    assert _reference_kinds([item.id], boss.id) == {GLEAN}
