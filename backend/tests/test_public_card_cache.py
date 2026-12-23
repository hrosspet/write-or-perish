"""The social-card images (/@<user>/og.png, /@<user>/<slug>/og.png) are
served through the page cache: a repeat request does not draw the card
again, the PNG comes back byte for byte with its content type, and the
card's entry is dropped whenever its page's is (an edit, an unpublish,
sharing switched off, a rename, account deletion).

Runs the real public_cache code against an in-memory stand-in for Redis.
"""
from datetime import datetime
from io import BytesIO

import pytest

from backend.tests.test_public_pages import (  # noqa: F401 (fixtures)
    ARTICLE, _db, _publish, _user, app,
)


class FakeRedis:
    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, value):
        self.store[key] = value

    def delete(self, *keys):
        for key in keys:
            self.store.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch):
    from backend.utils import public_cache
    fake = FakeRedis()
    monkeypatch.setattr(public_cache, "_redis", lambda: fake)
    return fake


@pytest.fixture
def draws(monkeypatch):
    """How many cards were drawn, by kind."""
    from backend.utils import og_image
    counts = {"article": 0, "profile": 0}
    article, profile = og_image.render_article_card, og_image.render_profile_card

    def count_article(*a, **k):
        counts["article"] += 1
        return article(*a, **k)

    def count_profile(*a, **k):
        counts["profile"] += 1
        return profile(*a, **k)

    monkeypatch.setattr(og_image, "render_article_card", count_article)
    monkeypatch.setattr(og_image, "render_profile_card", count_profile)
    return counts


CARD = "/@author/on-lore/og.png"
PROFILE_CARD = "/@author/og.png"


def _assert_png(resp):
    from PIL import Image
    assert resp.status_code == 200
    assert resp.mimetype == "image/png"
    assert resp.headers["Cache-Control"] == "public, max-age=300"
    assert Image.open(BytesIO(resp.data)).size == (1200, 630)


def test_repeat_request_is_served_from_the_cache(app, fake_redis, draws):
    _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    first, again = c.get(CARD), c.get(CARD)
    _assert_png(first)
    _assert_png(again)
    assert again.data == first.data
    p_first, p_again = c.get(PROFILE_CARD), c.get(PROFILE_CARD)
    _assert_png(p_first)
    _assert_png(p_again)
    assert p_again.data == p_first.data
    assert draws == {"article": 1, "profile": 1}
    assert {"public_html:" + CARD,
            "public_html:" + PROFILE_CARD} <= set(fake_redis.store)


def test_cached_text_pages_keep_their_format(app, fake_redis):
    """Pages stored before images were cached are read as before."""
    _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    first = c.get("/@author/on-lore").get_data(as_text=True)
    assert '"encoding"' not in fake_redis.store["public_html:/@author/on-lore"]
    assert c.get("/@author/on-lore").get_data(as_text=True) == first


def test_bytes_survive_the_entry_round_trip(fake_redis):
    from backend.utils import public_cache
    body = bytes(range(256)) * 4
    public_cache.put("/x/og.png", 200, "image/png", body)
    assert public_cache.get("/x/og.png") == (200, "image/png", body)


def test_edit_draws_the_card_again(app, fake_redis, draws):
    from backend.utils import public_cache
    node = _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    before = c.get(CARD).data
    node.set_content("# A new title\n\nBody.")
    _db.session.commit()
    public_cache.invalidate_for_node(node)
    after = c.get(CARD)
    _assert_png(after)
    assert after.data != before
    assert draws["article"] == 2


def test_unpublish_drops_both_cards(app, fake_redis):
    from backend.utils import public_cache
    node = _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    _assert_png(c.get(CARD))
    _assert_png(c.get(PROFILE_CARD))
    node.privacy_level = "private"
    _db.session.commit()
    public_cache.invalidate_for_node(node)
    assert c.get(CARD).status_code == 404
    assert c.get(PROFILE_CARD).status_code == 404


def test_sharing_switched_off_drops_both_cards(app, fake_redis):
    from backend.utils import public_cache
    _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    _assert_png(c.get(CARD))
    _assert_png(c.get(PROFILE_CARD))
    author = _user("author")
    author.public_sharing_enabled = False
    _db.session.commit()
    public_cache.invalidate_for_user(author)
    assert c.get(CARD).status_code == 404
    assert c.get(PROFILE_CARD).status_code == 404


def test_deleted_piece_drops_its_card(app, fake_redis):
    from backend.utils import public_cache
    node = _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    _assert_png(c.get(CARD))
    node.deleted_at = datetime.utcnow()
    _db.session.commit()
    public_cache.invalidate_deleted(node.id, [node.id])
    # The page answers 410 (and caches it); the card draws nothing and
    # is not stored, so a restored piece never meets a stale answer.
    assert c.get("/@author/on-lore").status_code == 410
    assert c.get(CARD).status_code == 404
    assert "public_html:" + CARD not in fake_redis.store


def test_rename_drops_the_cards_under_the_old_handle(app, fake_redis):
    from backend.utils import public_cache
    _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    _assert_png(c.get(CARD))
    _assert_png(c.get(PROFILE_CARD))
    author = _user("author")
    author.username = "writer"
    _db.session.commit()
    public_cache.invalidate_for_user(author, former_handle="author")
    assert "public_html:" + CARD not in fake_redis.store
    assert "public_html:" + PROFILE_CARD not in fake_redis.store


def test_account_deletion_drops_the_profile_card(app, fake_redis):
    """The last step of an account deletion drops the handle's pages,
    its card among them (one could have been drawn during the purge)."""
    from backend.utils import public_cache
    from backend.utils.account_deletion import delete_identity
    for path in public_cache.handle_paths("visitor"):
        public_cache.put(path, 200, "image/png", b"\x89PNG-before")
    visitor = _user("visitor")
    visitor.deleted_at = datetime.utcnow()
    _db.session.commit()
    _counts, after_commit = delete_identity(visitor.id, notify=False)
    _db.session.commit()
    after_commit()
    assert "public_html:/@visitor/og.png" not in fake_redis.store
    assert not fake_redis.store


def test_not_found_and_redirects_are_not_stored(app, fake_redis, draws):
    _publish("author", ARTICLE, "on-lore")
    c = app.test_client()
    assert c.get("/@author/nope/og.png").status_code == 404
    assert c.get("/@nobody/og.png").status_code == 404
    r = c.get("/@AUTHOR/on-lore/og.png")
    assert r.status_code == 301
    assert r.headers["Cache-Control"] == "no-store"
    assert c.get("/@AUTHOR/og.png").status_code == 301
    assert not [k for k in fake_redis.store if k.endswith("og.png")]
    assert draws == {"article": 0, "profile": 0}
