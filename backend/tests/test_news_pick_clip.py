"""A news glean's pick and the user's own copy of the article
(NEWS_GLEAN_V1, experimental): clipping the article turns the pick's row
into the saved clip in place (the same key, the canonical URL's hash), so
its read mark and verdicts stay with it; deleting that clip makes it the
pick again; the references list never shows an unsaved pick.
"""
from backend.tests.test_reference_log import (  # noqa: F401 (fixtures)
    app, client, _db, _node, _user, T0,
)
from backend.models import ExternalItem, FeedPick, NEWS_PICK_SOURCE
from backend.utils.web_clip import web_clip_external_id

URL = "https://news.example/2026/12/battery?utm_source=rss"


def _news_pick(read_at=None, feedback=None):
    alice = _user("alice")
    item = ExternalItem(user_id=alice.id, source=NEWS_PICK_SOURCE,
                        external_id=web_clip_external_id(URL),
                        title="Battery chemistry", author_name="Nature",
                        url="https://news.example/2026/12/battery",
                        read_at=read_at, feedback=feedback,
                        public_source=True)
    item.set_content("The feed's summary.")
    _db.session.add(item)
    _db.session.flush()
    reply = _node(parent=_node(), llm=True)
    _db.session.add(FeedPick(user_id=alice.id, node_id=reply.id,
                             external_item_id=item.id, kind="news", rank=1))
    _db.session.commit()
    return item


def test_clipping_a_picked_article_saves_its_row_in_place(app, client):  # noqa: F811
    pick = _news_pick(read_at=T0, feedback="good")
    assert client.get("/api/external/items").get_json()["counts"] == {}
    r = client.post("/api/external/clip", json={
        "url": URL, "title": "Battery chemistry",
        "content": "The whole article as the tab showed it, much longer."})
    assert r.status_code == 201, r.get_json()
    assert r.get_json()["id"] == pick.id
    row = ExternalItem.query.get(pick.id)
    assert row.source == "web_clip"
    assert (row.read_at, row.feedback) == (T0, "good")
    assert row.get_content().startswith("The whole article")
    # A clip is what the tab showed: assessed, not vouched public.
    assert row.public_source is False
    assert ExternalItem.query.count() == 1
    assert client.get("/api/external/items").get_json()["counts"] == {
        "web_clip": 1}


def test_deleting_the_clip_keeps_the_news_pick(app, client):  # noqa: F811
    pick = _news_pick()
    client.post("/api/external/clip", json={
        "url": URL, "content": "The whole article, longer than the summary."})
    r = client.delete(f"/api/external/items/{pick.id}")
    assert r.get_json()["kept_as_pick"] is True
    assert ExternalItem.query.get(pick.id).source == NEWS_PICK_SOURCE
    assert FeedPick.query.count() == 1
