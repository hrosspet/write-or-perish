"""The bookmark on a glean's pick card: POST/DELETE
/api/external/items/<id>/save (owner only; with NEWS_GLEAN_V1 off too,
for tweet picks).

Saving turns the pick's row into a saved reference in place, so its read
mark, verdicts and FeedPick stay: a tweet as "twitter_bookmark" (what the
clipper saves a tweet as), an article of a news or World risks glean as a
web clip holding what the pick held. Saving again is a no-op; un-saving
(here, or deleting it on the references page) takes it back to the pick
row; a reference that never was a pick is refused; another user gets a
404. Also: what Loore read of an article stays shown on the saved one,
and is dropped once the user's own text replaces it (an edit, a clip).
"""
import json

from backend.tests.test_reference_log import (  # noqa: F401 (fixtures)
    app, client, _db, _node, _user, T0,
)
from backend.models import (
    ExternalItem, FeedPick, NEWS_PICK_SOURCE, READ_PICK_SOURCE,
    WORLD_RISK_PICK_SOURCE,
)
from backend.utils.web_clip import web_clip_external_id

URL = "https://news.example/2026/12/battery"


def _pick(source, kind, ext_id, text="What Loore read.", meta=None,
          **kw):
    alice = _user("alice")
    item = ExternalItem(user_id=alice.id, source=source, external_id=ext_id,
                        title="A pick", url=kw.pop("url", URL),
                        read_at=kw.pop("read_at", None),
                        feedback=kw.pop("feedback", None), **kw)
    item.set_content(text)
    item.pick_meta = json.dumps(meta) if meta else None
    _db.session.add(item)
    _db.session.flush()
    reply = _node(parent=_node(), llm=True)
    _db.session.add(FeedPick(user_id=alice.id, node_id=reply.id,
                             external_item_id=item.id, kind=kind, rank=1))
    _db.session.commit()
    return item


def _tweet_pick(**kw):
    return _pick(READ_PICK_SOURCE, "read", "1234567890", text="A tweet.",
                 url="https://x.com/carol/status/1234567890", **kw)


def _news_pick(**kw):
    return _pick(NEWS_PICK_SOURCE, "news", web_clip_external_id(URL),
                 meta={"read": "text", "chars": 16}, **kw)


def _world_pick(**kw):
    return _pick(WORLD_RISK_PICK_SOURCE, "world_risk",
                 web_clip_external_id(URL), text="Sentinel's summary.",
                 meta={"read": "summary", "via": "sentinel", "chars": 19},
                 **kw)


def test_saving_a_tweet_pick_makes_it_a_bookmark_in_place(app, client):  # noqa: F811
    pick = _tweet_pick(read_at=T0, feedback="good")
    assert client.get("/api/external/items").get_json()["total"] == 0
    r = client.post(f"/api/external/items/{pick.id}/save")
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {"saved": True, "id": pick.id,
                            "source": "twitter_bookmark"}
    row = ExternalItem.query.get(pick.id)
    assert row.source == "twitter_bookmark"
    assert (row.read_at, row.feedback) == (T0, "good")
    assert row.saved_at is not None and row.fetched_at > T0
    assert FeedPick.query.filter_by(external_item_id=pick.id).count() == 1
    listed = client.get("/api/external/items").get_json()
    assert [i["id"] for i in listed["items"]] == [pick.id]
    # Again: nothing changes.
    again = client.post(f"/api/external/items/{pick.id}/save")
    assert again.get_json()["saved"] is True
    assert ExternalItem.query.count() == 1


def test_saving_an_article_pick_makes_it_a_web_clip(app, client):  # noqa: F811
    for make in (_news_pick, _world_pick):
        pick = make()
        r = client.post(f"/api/external/items/{pick.id}/save")
        assert r.get_json()["source"] == "web_clip", make
        row = ExternalItem.query.get(pick.id)
        assert row.is_saved
        # It holds what the pick held, and still says what Loore read.
        assert row.get_content() in ("What Loore read.",
                                     "Sentinel's summary.")
        got = client.get(f"/api/external/items/{pick.id}").get_json()
        assert got["loore_read"]["mode"] in ("text", "summary")
        client.delete(f"/api/external/items/{pick.id}/save")
        _db.session.delete(ExternalItem.query.get(pick.id))
        _db.session.commit()


def test_unsaving_takes_it_back_to_the_pick(app, client):  # noqa: F811
    pick = _world_pick()
    client.post(f"/api/external/items/{pick.id}/save")
    r = client.delete(f"/api/external/items/{pick.id}/save")
    assert r.get_json() == {"saved": False, "id": pick.id,
                            "source": WORLD_RISK_PICK_SOURCE}
    assert client.get("/api/external/items").get_json()["total"] == 0
    # Un-saving an unsaved pick: nothing changes.
    again = client.delete(f"/api/external/items/{pick.id}/save")
    assert again.get_json()["saved"] is False


def test_removing_it_on_the_references_page_keeps_the_pick(app, client):  # noqa: F811
    for make, back in ((_tweet_pick, READ_PICK_SOURCE),
                       (_world_pick, WORLD_RISK_PICK_SOURCE)):
        pick = make()
        client.post(f"/api/external/items/{pick.id}/save")
        r = client.delete(f"/api/external/items/{pick.id}")
        assert r.get_json()["kept_as_pick"] is True
        assert ExternalItem.query.get(pick.id).source == back
        assert FeedPick.query.filter_by(external_item_id=pick.id).count() == 1


def test_a_reference_that_was_never_a_pick_is_not_unsaved_here(app, client):  # noqa: F811
    alice = _user("alice")
    clip = ExternalItem(user_id=alice.id, source="web_clip",
                        external_id="c" * 64, url=URL)
    clip.set_content("A clip.")
    _db.session.add(clip)
    _db.session.commit()
    r = client.delete(f"/api/external/items/{clip.id}/save")
    assert r.status_code == 400
    assert ExternalItem.query.get(clip.id).source == "web_clip"


def test_only_the_owner_saves(app, client):  # noqa: F811
    pick = _tweet_pick()
    from flask import g
    g.pop("_login_user", None)
    with client.session_transaction() as sess:
        sess["_user_id"] = str(_user("bob").id)
    assert client.post(f"/api/external/items/{pick.id}/save").status_code == 404
    assert client.delete(
        f"/api/external/items/{pick.id}/save").status_code == 404
    assert ExternalItem.query.get(pick.id).source == READ_PICK_SOURCE


def test_a_row_saved_already_under_that_key_is_not_doubled(app, client):  # noqa: F811
    pick = _news_pick()
    alice = _user("alice")
    clip = ExternalItem(user_id=alice.id, source="web_clip",
                        external_id=pick.external_id, url=URL)
    clip.set_content("The user's own clip.")
    _db.session.add(clip)
    _db.session.commit()
    r = client.post(f"/api/external/items/{pick.id}/save")
    assert r.status_code == 409
    assert r.get_json()["id"] == clip.id
    assert ExternalItem.query.get(pick.id).source == NEWS_PICK_SOURCE


def test_the_card_data_says_whether_it_is_saved(app, client):  # noqa: F811
    from backend.utils.quotes import get_ext_quote_data
    pick = _news_pick()
    alice = _user("alice")
    assert get_ext_quote_data([pick.id], alice.id)[pick.id]["saved"] is False
    client.post(f"/api/external/items/{pick.id}/save")
    assert get_ext_quote_data([pick.id], alice.id)[pick.id]["saved"] is True


# ── What Loore read, once the user's own text replaces it ──────────────

def test_an_edit_drops_what_loore_read(app, client):  # noqa: F811
    pick = _news_pick()
    client.post(f"/api/external/items/{pick.id}/save")
    r = client.put(f"/api/external/items/{pick.id}",
                   json={"content": "My own notes on it."})
    assert r.status_code == 200
    assert r.get_json()["loore_read"] is None
    assert ExternalItem.query.get(pick.id).pick_meta is None


def test_a_longer_clip_drops_what_loore_read(app, client):  # noqa: F811
    pick = _news_pick()
    client.post("/api/external/clip", json={
        "url": URL, "content": "The whole page as the tab showed it, "
                               "longer than what Loore read."})
    row = ExternalItem.query.get(pick.id)
    assert row.source == "web_clip" and row.pick_meta is None


def test_the_read_text_goes_where_a_clips_text_goes(app, client):  # noqa: F811
    """A reply that quotes the pick resolves to what Loore read, in the
    model's context and in an export, as a clip's text does."""
    from backend.utils.quotes import resolve_ext_quotes
    pick = _news_pick()
    alice = _user("alice")
    text, ids = resolve_ext_quotes(f"Look: {{quote_ext:{pick.id}}}",
                                   alice.id)
    assert "What Loore read." in text and ids == [pick.id]
