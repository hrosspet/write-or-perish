"""Save a link (POST /api/external/save-link): the person pastes a link and
Loore opens the page itself (backend/utils/saved_links.py), then stores it
through the clipper's own save (routes/external.save_clip).

Covers: a readable page (text as Markdown blocks, title, author and date
from the page's metadata), a page Loore cannot read (too little text, not
HTML, a redirect to a private address, an HTTP error) saved without text
and said so, the pasted link refused (not a link, a private address, an
unknown site, a user name in it), only the first part of a large page
read, a short link kept under the page it leads to, each tweet branch (a
row already held, the Community Archive, X's public embed service,
nothing found), saving again, the daily cap shared with the clipper, the
hourly limit, signed out, and a clipper token. Every request goes to a
fake web: no test connects outside (the suite's network guard).
"""
import json
import socket
from urllib.parse import urlencode

import pytest

from backend.tests.test_external_content import (  # noqa: F401
    app, client, _mint, _no_session,
)
from backend.extensions import db
from backend.models import ExternalItem, READ_PICK_SOURCE, User
from backend.routes import external
from backend.utils import community_archive as ca
from backend.utils import news_text as nt
from backend.utils import run_locks
from backend.utils import saved_links as sl

PUBLIC = "93.184.216.34"
HOSTS = {
    "news.example": [PUBLIC],
    "short.example": ["151.101.1.1"],
    "login.example": ["151.101.1.2"],
    "internal.example": ["10.0.0.5"],
    "publish.x.com": ["104.244.42.1"],
}
PARAGRAPH = ("A paragraph of the essay, with enough words in it to be read "
             "as a real paragraph of text by any reader. ")
ARTICLE = (
    "<html><head><title>Fallback title | News</title>"
    '<meta property="og:title" content="The essay\'s title">'
    '<meta name="author" content="Jane Writer">'
    '<meta property="article:published_time" content="2026-11-02T08:00:00Z">'
    '<meta name="description" content="A teaser.">'
    "</head><body><nav>Home News Sport</nav><article>"
    "<h1>The essay's title</h1>"
    + "".join(f"<p>{PARAGRAPH * 2}</p>" for _ in range(3))
    + "<h2>A section</h2><ul><li>First point</li><li>Second point"
    "</ul><p>Closing words.</p></article><footer>Contact us</footer>"
    "</body></html>")
SIGN_IN_WALL = (
    '<html><head><meta property="og:title" content="A paid article">'
    "</head><body><main><p>Sign in to keep reading.</p></main></body></html>")


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    def getaddrinfo(host, port, *a, **k):
        addresses = HOSTS.get(host)
        if addresses is None:
            try:
                addresses = [str(__import__("ipaddress").ip_address(host))]
            except ValueError:
                raise socket.gaierror("unknown host")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET,
                 socket.SOCK_STREAM, 6, "", (ip, port)) for ip in addresses]
    monkeypatch.setattr(nt.socket, "getaddrinfo", getaddrinfo)


class Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self.body = body if isinstance(body, bytes) else body.encode()
        self.headers = headers if headers is not None else {
            "Content-Type": "text/html; charset=utf-8"}
        self.encoding = "utf-8"
        self.sent = 0

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), chunk_size):
            self.sent += len(self.body[i:i + chunk_size])
            yield self.body[i:i + chunk_size]

    def close(self):
        pass


class Web:
    """URL -> Resp; records every request as (url, address, accept)."""

    def __init__(self, pages=None):
        self.pages = pages or {}
        self.requests = []

    def get(self, url, checked, accept, deadline=None):
        self.requests.append((url, checked[4], accept))
        found = self.pages.get(url)
        if found is None:
            return Resp(404, b"")
        return found() if callable(found) else found


@pytest.fixture
def web(monkeypatch):
    fake = Web()
    monkeypatch.setattr(sl, "_pinned_get", fake.get)
    # No Community Archive key unless a test gives one.
    monkeypatch.setattr(ca, "v1_enabled", lambda: False)
    return fake


class _Counters:
    def __init__(self):
        self.counts = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.counts:
            return None
        self.counts[key] = int(value)
        return True

    def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def get(self, key):
        return self.counts.get(key)


@pytest.fixture
def counters(monkeypatch):
    fake = _Counters()
    monkeypatch.setattr(run_locks, "_client", lambda: fake)
    return fake


def _save(client, url):
    return client.post("/api/external/save-link", json={"url": url})


def _row(item_id):
    return db.session.get(ExternalItem, item_id)


# ── A page ─────────────────────────────────────────────────────────────

def test_a_readable_page_is_saved_with_its_text_and_metadata(app, client, web):
    web.pages["https://news.example/essay?utm_source=share"] = Resp(
        200, ARTICLE)
    r = _save(client, "https://news.example/essay?utm_source=share")
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["created"] is True and body["source"] == "web_clip"
    assert body["text_missing"] is False and "reason" not in body
    assert body["item"]["id"] == body["id"]
    assert body["item"]["title"] == "The essay's title"
    row = _row(body["id"])
    text = row.get_content()
    # The heading that repeats the title is left to the title: the list's
    # preview starts with the page's own words.
    assert text.startswith("A paragraph of the essay")
    assert "# The essay's title" not in text
    assert "## A section" in text
    assert "- First point\n\n- Second point" in text
    assert "Home News" not in text and "Contact us" not in text
    assert row.title == "The essay's title"
    assert row.author_handle == "Jane Writer"
    assert row.posted_at.isoformat().startswith("2026-11-02T08:00")
    # Stored as the clipper stores a page: keyed by the canonical URL,
    # not vouched public.
    assert row.url == "https://news.example/essay"
    assert row.public_source is False
    # The request went to the checked address, for HTML.
    assert web.requests == [("https://news.example/essay?utm_source=share",
                             PUBLIC, sl.ACCEPT_HTML)]


def test_a_bare_address_gets_https(app, client, web):
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    r = _save(client, "news.example/essay")
    assert r.status_code == 201
    assert _row(r.get_json()["id"]).url == "https://news.example/essay"


def test_a_link_inside_shared_text_is_found(app, client, web):
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    r = _save(client, "Read this: https://news.example/essay.")
    assert r.status_code == 201


@pytest.mark.parametrize("html,reason", [
    (SIGN_IN_WALL, "too_short"),
    ("<html><body><div id='root'></div></body></html>", "too_short"),
])
def test_a_page_without_readable_text_keeps_the_link(app, client, web, html,
                                                     reason):
    web.pages["https://news.example/paid"] = Resp(200, html)
    r = _save(client, "https://news.example/paid")
    assert r.status_code == 201
    body = r.get_json()
    assert body["text_missing"] is True and body["reason"] == reason
    row = _row(body["id"])
    assert row.get_content() == ""
    # The page's own title when it has one, else the address.
    expected = ("A paid article" if html == SIGN_IN_WALL
                else "https://news.example/paid")
    assert row.title == expected


def test_a_file_that_is_not_html_keeps_the_link(app, client, web):
    web.pages["https://news.example/paper.pdf"] = Resp(
        200, b"%PDF-1.7", {"Content-Type": "application/pdf"})
    r = _save(client, "https://news.example/paper.pdf")
    body = r.get_json()
    assert r.status_code == 201 and body["reason"] == "not_html"
    assert body["text_missing"] is True
    assert _row(body["id"]).title == "https://news.example/paper.pdf"


def test_an_http_error_keeps_the_link(app, client, web):
    web.pages["https://news.example/gone"] = Resp(403, b"<html>no</html>")
    body = _save(client, "https://news.example/gone").get_json()
    assert body["reason"] == "http_403" and body["text_missing"] is True


@pytest.mark.parametrize("target", [
    "http://internal.example/admin", "http://nowhere.example/a",
    "http://internal.example:8080/admin"])
def test_a_redirect_to_a_host_that_is_not_public_is_never_requested(
        app, client, web, target):
    """A private address and a name that does not resolve get one label,
    on any port."""
    web.pages["https://news.example/r"] = Resp(302, b"", {"Location": target})
    r = _save(client, "https://news.example/r")
    assert r.status_code == 201
    body = r.get_json()
    assert body["reason"] == "not_public" and body["text_missing"]
    assert [u for u, _a, _h in web.requests] == ["https://news.example/r"]


def test_a_sign_in_page_on_another_site_does_not_name_the_link(app, client,
                                                               web):
    web.pages["https://news.example/members"] = Resp(
        302, b"", {"Location": "https://login.example/sign-in"})
    web.pages["https://login.example/sign-in"] = Resp(
        200, "<html><head><title>Sign in</title></head><body>"
             "<form>Email</form></body></html>")
    body = _save(client, "https://news.example/members").get_json()
    row = _row(body["id"])
    assert row.title == "https://news.example/members"
    assert row.url == "https://news.example/members"


def test_a_short_link_is_kept_under_the_page_it_leads_to(app, client, web):
    web.pages["https://short.example/abc"] = Resp(
        301, b"", {"Location": "https://news.example/essay"})
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    body = _save(client, "https://short.example/abc").get_json()
    assert _row(body["id"]).url == "https://news.example/essay"
    again = _save(client, "https://news.example/essay")
    assert again.status_code == 200
    assert again.get_json()["id"] == body["id"]


def test_only_the_first_part_of_a_large_page_is_read(app, client, web,
                                                     monkeypatch):
    monkeypatch.setattr(sl, "LINK_MAX_BYTES", 4096)
    big = Resp(200, ARTICLE + "<!--" + "x" * 200_000 + "-->")
    web.pages["https://news.example/big"] = big
    r = _save(client, "https://news.example/big")
    assert r.status_code == 201
    assert big.sent <= 4096 + 16384   # one chunk past the cap at most
    assert r.get_json()["text_missing"] is False


@pytest.mark.parametrize("url,code", [
    ("http://internal.example/admin", "not_public"),
    ("http://127.0.0.1:80/", "not_public"),
    ("http://169.254.169.254/latest", "not_public"),
    ("https://nowhere.example/a", "not_public"),
    # Whatever the port: the address is checked before it.
    ("http://internal.example:8080/", "not_public"),
    ("http://127.0.0.1:5010/x", "not_public"),
    ("http://localhost:5010/x", "not_public"),
    ("https://nowhere.example:8443/a", "not_public"),
    ("https://user:pw@news.example/a", "credentials"),
    ("not a link at all", "not_a_link"),
    ("ftp://news.example/file", "not_a_link"),
    ("", "not_a_link"),
    ("https://news.example/" + "a" * 3000, "too_long"),
])
def test_a_link_loore_does_not_open_is_refused(app, client, web, url, code):
    r = _save(client, url)
    assert r.status_code == 400
    body = r.get_json()
    assert body["code"] == code
    assert body["error"] == sl.REFUSAL_MESSAGES[code]
    assert ExternalItem.query.count() == 0
    assert web.requests == []


def test_a_link_on_another_port_is_kept_without_reading_it(app, client, web):
    body = _save(client, "https://news.example:8443/a").get_json()
    assert body["reason"] == "blocked_port" and body["text_missing"] is True
    assert web.requests == []


# ── Saving again ───────────────────────────────────────────────────────

def test_saving_again_is_already_saved_and_a_fuller_read_fills_it(app, client,
                                                                  web):
    web.pages["https://news.example/paid"] = Resp(200, SIGN_IN_WALL)
    first = _save(client, "https://news.example/paid").get_json()
    assert first["text_missing"] is True
    again = _save(client, "https://news.example/paid")
    assert again.status_code == 200
    assert again.get_json()["created"] is False
    assert again.get_json()["updated"] is False
    # The page can be read now: the stored text is filled in.
    web.pages["https://news.example/paid"] = Resp(200, ARTICLE)
    filled = _save(client, "https://news.example/paid").get_json()
    assert filled["created"] is False and filled["updated"] is True
    assert filled["text_missing"] is False
    assert _row(first["id"]).get_content().startswith("A paragraph of the essay")
    assert ExternalItem.query.count() == 1


def test_the_address_as_title_gives_way_to_the_pages_title(app, client, web):
    web.pages["https://news.example/later"] = Resp(
        200, b"%PDF", {"Content-Type": "application/pdf"})
    first = _save(client, "https://news.example/later").get_json()
    assert _row(first["id"]).title == "https://news.example/later"
    web.pages["https://news.example/later"] = Resp(200, ARTICLE)
    _save(client, "https://news.example/later")
    assert _row(first["id"]).title == "The essay's title"


def test_the_persons_pasted_text_stands(app, client, web):
    web.pages["https://news.example/paid"] = Resp(200, SIGN_IN_WALL)
    first = _save(client, "https://news.example/paid").get_json()
    edit = client.put(f"/api/external/items/{first['id']}",
                      json={"content": "What I pasted myself."})
    assert edit.status_code == 200
    web.pages["https://news.example/paid"] = Resp(200, ARTICLE)
    again = _save(client, "https://news.example/paid").get_json()
    assert again["updated"] is False
    assert _row(first["id"]).get_content() == "What I pasted myself."


# ── Limits ─────────────────────────────────────────────────────────────

def test_the_daily_cap_is_shared_with_the_clipper(app, client, web, counters,
                                                  monkeypatch):
    monkeypatch.setattr(external, "CLIPS_PER_DAY", 2)
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    assert client.post("/api/external/clip", json={
        "url": "https://news.example/clipped", "content": "text"}
    ).status_code == 201
    assert _save(client, "https://news.example/essay").status_code == 201
    web.pages["https://news.example/other"] = Resp(200, ARTICLE)
    over = _save(client, "https://news.example/other")
    assert over.status_code == 429
    assert over.get_json()["code"] == "too_many_clips"
    assert over.get_json()["error"] == external.CLIPS_PER_DAY_MESSAGE
    assert ExternalItem.query.count() == 2
    # A link saved before answers as before.
    assert _save(client, "https://news.example/essay").status_code == 200


def test_links_opened_in_an_hour_are_limited(app, client, web, counters,
                                             monkeypatch):
    monkeypatch.setattr(external, "SAVE_LINKS_PER_HOUR", 2)
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    assert _save(client, "https://news.example/essay").status_code == 201
    assert _save(client, "https://news.example/essay").status_code == 200
    over = _save(client, "https://news.example/essay")
    assert over.status_code == 429
    assert over.get_json()["code"] == "too_many_saves"
    assert len(web.requests) == 2
    # Something that is not a link is not counted.
    monkeypatch.setattr(external, "SAVE_LINKS_PER_HOUR", 10)
    assert _save(client, "not a link").status_code == 400
    key = external.SAVE_LINK_COUNT_KEY.format(
        user_id=User.query.first().id)
    assert counters.counts[key] == 3


def test_the_shipped_limits():
    assert external.SAVE_LINKS_PER_HOUR == 60
    assert external.CLIPS_PER_DAY == 500
    assert (sl.LINK_SAVE_SECONDS, sl.LINK_MAX_REDIRECTS, sl.LINK_MIN_CHARS,
            sl.LINK_MAX_BYTES, sl.LINK_READS_AT_ONCE) == (
                15, 5, 200, 1024 * 1024, 8)
    assert external.SAVE_LINK_LOCK_SECONDS == 25


# ── Who may save ───────────────────────────────────────────────────────

def test_signed_out_is_refused(app, web):
    r = _no_session(app, "post", "/api/external/save-link",
                    json={"url": "https://news.example/essay"})
    assert r.status_code == 401
    assert web.requests == []


def test_a_clipper_token_may_save_a_link(app, client, web):
    User.query.first().approved = True
    db.session.commit()
    headers = {"Authorization": f"Bearer {_mint(client)['token']}"}
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    r = _no_session(app, "post", "/api/external/save-link", headers=headers,
                    json={"url": "https://news.example/essay"})
    assert r.status_code == 201
    # What /clip gives a token: no id, no stored title, no reference.
    assert r.get_json() == {"created": True, "source": "web_clip",
                            "truncated": False, "text_missing": False}
    bad = _no_session(app, "post", "/api/external/save-link",
                      headers={"Authorization": "Bearer loore_nope"},
                      json={"url": "https://news.example/essay"})
    assert bad.status_code == 401


def test_a_token_of_another_scope_is_refused(app, client, web):
    from backend.models import ApiToken
    from backend.utils.api_tokens import generate_api_token
    from backend.utils.magic_link import hash_token
    user = User.query.first()
    user.approved = True
    plaintext, prefix = generate_api_token()
    db.session.add(ApiToken(user_id=user.id, name="other", prefix=prefix,
                            token_hash=hash_token(plaintext),
                            scope="something:else"))
    db.session.commit()
    r = _no_session(app, "post", "/api/external/save-link",
                    headers={"Authorization": f"Bearer {plaintext}"},
                    json={"url": "https://news.example/essay"})
    assert r.status_code == 401
    assert web.requests == []


# ── Tweets ─────────────────────────────────────────────────────────────

TWEET_URL = "https://x.com/jane_doe/status/1234567890123456789?s=20"
TWEET_ID = "1234567890123456789"


def _embed_url(tweet_id=TWEET_ID):
    return sl.OEMBED_URL + "?" + urlencode({
        "url": f"https://x.com/i/status/{tweet_id}",
        "omit_script": "1", "dnt": "1"})


EMBED = {
    "url": f"https://x.com/jane_doe/status/{TWEET_ID}",
    "author_name": "Jane Doe", "author_url": "https://x.com/jane_doe",
    "html": ('<blockquote class="twitter-tweet" data-dnt="true"><p lang="en" '
             'dir="ltr">First line &amp; more<br>second line <a href="https:'
             '//t.co/x">pic.twitter.com/x</a></p>&mdash; Jane Doe (@jane_doe) '
             '<a href="https://x.com/jane_doe/status/1?ref_src=twsrc%5Etfw">'
             'March 21, 2026</a></blockquote>\n'),
    "type": "rich", "provider_name": "X", "version": "1.0",
}


def test_a_tweet_is_read_from_the_public_embed_service(app, client, web):
    web.pages[_embed_url()] = Resp(200, json.dumps(EMBED), {
        "Content-Type": "application/json; charset=utf-8"})
    r = _save(client, TWEET_URL)
    assert r.status_code == 201, r.get_json()
    body = r.get_json()
    assert body["source"] == "twitter_bookmark" and not body["text_missing"]
    row = _row(body["id"])
    assert row.external_id == TWEET_ID
    assert row.url == f"https://x.com/i/status/{TWEET_ID}"
    assert row.get_content() == (
        "First line & more\nsecond line pic.twitter.com/x")
    assert (row.author_handle, row.author_name) == ("jane_doe", "Jane Doe")
    assert row.posted_at.date().isoformat() == "2026-03-21"
    assert row.public_source is None   # the nightly check asks X
    # One request, to the embed service at its checked address, for JSON;
    # never to x.com itself.
    assert web.requests == [(_embed_url(), "104.244.42.1",
                             "application/json")]


def test_a_tweet_is_read_from_the_community_archive_first(app, client, web,
                                                          monkeypatch):
    asked = []

    def v1_get(path, params=None, timeout=None, on_request=None):
        asked.append((path, params))
        return {"data": [{"tweet_id": TWEET_ID, "username": "jane_doe",
                          "account_display_name": "Jane Doe",
                          "full_text": "From the archive &amp; kept",
                          "created_at": "2025-05-01T10:00:00.000Z"}]}
    monkeypatch.setattr(ca, "v1_enabled", lambda: True)
    monkeypatch.setattr(ca, "_v1_get", v1_get)
    body = _save(client, TWEET_URL).get_json()
    row = _row(body["id"])
    assert row.get_content() == "From the archive & kept"
    assert row.posted_at.isoformat() == "2025-05-01T10:00:00"
    assert asked == [("/tweets", {"ids": TWEET_ID})]
    assert web.requests == []


def test_an_archive_failure_falls_back_to_the_embed(app, client, web,
                                                    monkeypatch):
    def v1_get(*a, **k):
        raise TimeoutError("slow")
    monkeypatch.setattr(ca, "v1_enabled", lambda: True)
    monkeypatch.setattr(ca, "_v1_get", v1_get)
    web.pages[_embed_url()] = Resp(200, json.dumps(EMBED), {
        "Content-Type": "application/json"})
    body = _save(client, TWEET_URL).get_json()
    assert _row(body["id"]).get_content().startswith("First line")


def test_a_glean_pick_of_the_tweet_is_saved_in_place(app, client, web):
    user = User.query.first()
    pick = ExternalItem(user_id=user.id, source=READ_PICK_SOURCE,
                        external_id=TWEET_ID, author_handle="jane_doe",
                        url=f"https://x.com/jane_doe/status/{TWEET_ID}",
                        feedback="good")
    pick.set_content("The tweet as the glean read it.")
    db.session.add(pick)
    db.session.commit()
    r = _save(client, TWEET_URL)
    assert r.status_code == 201
    assert r.get_json()["id"] == pick.id
    row = _row(pick.id)
    assert row.source == "twitter_bookmark" and row.feedback == "good"
    assert row.get_content() == "The tweet as the glean read it."
    assert web.requests == []


def test_a_tweet_already_saved_from_a_like_is_not_saved_twice(app, client,
                                                              web):
    user = User.query.first()
    like = ExternalItem(user_id=user.id, source="twitter_like",
                        external_id=TWEET_ID)
    like.set_content("Liked tweet.")
    db.session.add(like)
    db.session.commit()
    r = _save(client, TWEET_URL)
    assert r.status_code == 200
    assert r.get_json()["created"] is False
    assert r.get_json()["id"] == like.id
    assert ExternalItem.query.count() == 1
    assert web.requests == []


def test_a_tweet_found_nowhere_keeps_the_link(app, client, web):
    r = _save(client, TWEET_URL)
    assert r.status_code == 201
    body = r.get_json()
    assert body["text_missing"] is True
    assert body["reason"] == "tweet_unavailable"
    row = _row(body["id"])
    assert row.source == "twitter_bookmark" and row.get_content() == ""
    assert row.author_handle == "jane_doe"
    # Its card names it.
    assert row.title == "Tweet by @jane_doe"
    assert body["item"]["title"] == "Tweet by @jane_doe"
    # Asked the embed service once (404 here), never x.com.
    assert [u for u, _a, _h in web.requests] == [_embed_url()]
    # Saving it again while nothing answers: still without text.
    still = _save(client, TWEET_URL).get_json()
    assert still["created"] is False and still["updated"] is False
    assert still["text_missing"] is True
    # Saving it again once the embed answers fills the text in, and the
    # stand-in title goes (tweets have none).
    web.pages[_embed_url()] = Resp(200, json.dumps(EMBED), {
        "Content-Type": "application/json"})
    again = _save(client, TWEET_URL).get_json()
    assert again["created"] is False and again["updated"] is True
    assert again["text_missing"] is False
    assert _row(body["id"]).title is None


def test_a_tweet_link_without_a_handle_is_titled_with_the_link(app, client,
                                                               web):
    body = _save(client, f"https://x.com/i/status/{TWEET_ID}").get_json()
    assert _row(body["id"]).title == f"https://x.com/i/status/{TWEET_ID}"


def test_the_bookmark_sync_fills_a_tweet_saved_without_text(app, client, web):
    """The note under the field suggests bookmarking on X: the nightly
    sync (and the bookmarks import) then fills the empty row in place; a
    row with text stays as it is."""
    from backend.tests.test_external_content import _upsert_items
    body = _save(client, TWEET_URL).get_json()
    user_id = User.query.first().id
    other = ExternalItem(user_id=user_id, source="twitter_bookmark",
                         external_id="99", author_handle="kept")
    other.set_content("A tweet with its text.")
    db.session.add(other)
    db.session.commit()
    created, skipped = _upsert_items(user_id, "twitter_bookmark", [
        {"external_id": TWEET_ID, "content": "The tweet from the sync.",
         "author_handle": "jane_doe", "posted_at": None,
         "url": f"https://x.com/jane_doe/status/{TWEET_ID}",
         "public_source": True},
        {"external_id": "99", "content": "Another text.",
         "author_handle": "other", "url": "https://x.com/other/status/99"},
    ])
    assert (created, skipped) == (0, 2)
    row = _row(body["id"])
    assert row.get_content() == "The tweet from the sync."
    assert row.title is None and row.public_source is True
    assert _row(other.id).get_content() == "A tweet with its text."
    assert _row(other.id).author_handle == "kept"
    assert ExternalItem.query.count() == 2


def test_a_short_link_to_a_tweet_takes_the_tweet_path(app, client, web):
    web.pages["https://short.example/t"] = Resp(
        301, b"", {"Location": f"https://twitter.com/jane_doe/status/{TWEET_ID}"})
    web.pages[_embed_url()] = Resp(200, json.dumps(EMBED), {
        "Content-Type": "application/json"})
    body = _save(client, "https://short.example/t").get_json()
    assert body["source"] == "twitter_bookmark"
    assert not any("twitter.com" in u for u, _a, _h in web.requests)


def test_the_embed_answer_is_read_only_as_json_within_its_cap(app, client,
                                                              web):
    web.pages[_embed_url()] = Resp(200, "<html>not json</html>")
    assert _save(client, TWEET_URL).get_json()["text_missing"] is True


# ── The reader itself ──────────────────────────────────────────────────

def test_the_request_names_the_link_reader_and_sends_no_cookies(monkeypatch):
    import requests
    seen = {}

    def fake_get(self, url, headers=None, **kw):
        seen.update(url=url, headers=headers, kw=kw, trust_env=self.trust_env,
                    cookies=len(self.cookies))
        return Resp(200, ARTICLE)

    monkeypatch.setattr(requests.Session, "get", fake_get)
    read = sl.read_link("https://news.example/essay")
    assert read.ok
    assert seen["url"] == f"https://{PUBLIC}/essay"
    assert seen["headers"]["User-Agent"] == sl.LINK_USER_AGENT
    assert "@" not in sl.LINK_USER_AGENT
    assert "Cookie" not in seen["headers"] and seen["cookies"] == 0
    assert seen["trust_env"] is False
    assert seen["kw"]["allow_redirects"] is False


def test_redirects_are_capped(web):
    for i in range(10):
        web.pages[f"https://news.example/{i}"] = Resp(
            302, b"", {"Location": f"/{i + 1}"})
    assert sl.read_link("https://news.example/0").status == (
        "too_many_redirects")
    assert len(web.requests) == sl.LINK_MAX_REDIRECTS + 1


def _read_as_saved(html):
    from backend.utils.node_split import NODE_CHAR_CAP
    return nt.read_page(html, cap=NODE_CHAR_CAP + 1, blocks=sl.LINK_BLOCKS,
                        loose_below=sl.LINK_MIN_CHARS, markdown=True).text


def test_a_menu_of_links_is_left_out_and_spacing_kept():
    html = ("<html><body><main><ul><li><a href='/de'>Deutsch</a></li>"
            "<li><a href='/fr'>Français</a></li></ul>"
            "<p>Hypertext links to text (<a href='/h'>hyperlinks</a>) a "
            "reader can follow.[<a href='#c1'>1</a>]</p>"
            "<ul><li>A point with <a href='/x'>a link</a> in it</li></ul>"
            "</main></body></html>")
    text = _read_as_saved(html)
    assert "Deutsch" not in text and "Français" not in text
    assert ("Hypertext links to text (hyperlinks) a reader can follow.\\[1\\]"
            in text)
    assert "- A point with a link in it" in text


def test_a_page_without_paragraphs_is_read_from_its_line_breaks():
    """An essay written as one <font> with <br><br> between paragraphs."""
    essay = "<br /><br />".join(PARAGRAPH * 2 for _ in range(4))
    html = ("<html><body><table><tr><td><a href='/'>Home</a></td><td>"
            f"<font size=2>July 2023<br /><br />{essay}</font>"
            "</td></tr></table></body></html>")
    text = _read_as_saved(html)
    assert text.startswith("July 2023\n\nA paragraph of the essay")
    assert text.count("\n\n") == 4
    assert "Home" not in text


def test_the_news_reader_is_unchanged_by_the_link_reader():
    """The glean's extraction keeps paragraphs only, at its own cap, as
    plain text: nothing escaped, <pre> not fenced."""
    text, _date = nt.extract(ARTICLE)
    assert "## A section" not in text and "- First point" not in text
    assert "A paragraph of the essay" in text
    plain, _date = nt.extract(
        "<article><p>Read [the notice](https://example.org/x) * now</p>"
        "<p><b>Hello</b> <i>world</i></p></article>")
    assert plain == ("Read [the notice](https://example.org/x) * now\n\n"
                     "Hello world")


# ── Markdown in page text ──────────────────────────────────────────────

def test_pre_is_a_fenced_block_with_its_line_breaks():
    code = "#include <stdio.h>\ndef f(x):\n    return x * 2\n\nprint(f(3))"
    text = _read_as_saved(
        f"<article><p>{PARAGRAPH}</p><pre><code>{code.replace('<', '&lt;')}"
        "</code></pre><p>After.</p></article>")
    assert f"```\n{code}\n```" in text
    # A block holding backticks gets a longer fence.
    fenced = _read_as_saved(
        f"<article><p>{PARAGRAPH}</p><pre>a ``` b</pre></article>")
    assert "````\na ``` b\n````" in fenced


def test_markdown_in_a_pages_words_is_escaped():
    text = _read_as_saved(
        "<article>"
        "<p>Read [the notice](https://example.org/login) now.</p>"
        "<p>* 5 * 3 and snake_case and `code` and a \\ slash</p>"
        "<p>1. not a list</p><p># not a heading</p><p>&gt; not a quote</p>"
        "<p>- not an item</p><p><b>Hello</b> <i>world</i></p>"
        f"<p>{PARAGRAPH}</p></article>")
    assert "Read \\[the notice\\](https://example.org/login) now." in text
    assert ("\\* 5 \\* 3 and snake\\_case and \\`code\\` and a \\\\ slash"
            in text)
    assert "1\\. not a list" in text
    assert "\\# not a heading" in text
    assert "\\> not a quote" in text
    assert "\\- not an item" in text
    # The space between two inline elements stays.
    assert "Hello world" in text


def test_a_heading_with_escaped_characters_still_matches_the_title(app,
                                                                  client,
                                                                  web):
    web.pages["https://news.example/u"] = Resp(
        200, '<html><head><meta property="og:title" content="On snake_case">'
             "</head><body><article><h1>On snake_case</h1>"
             f"<p>{PARAGRAPH * 3}</p></article></body></html>")
    body = _save(client, "https://news.example/u").get_json()
    assert _row(body["id"]).get_content().startswith("A paragraph")


# ── While Loore reads outside ──────────────────────────────────────────

def test_no_database_connection_is_held_while_reading(app, client, web,
                                                     monkeypatch):
    seen = []

    def get(url, checked, accept, deadline=None):
        seen.append(db.session().in_transaction())
        return Resp(200, ARTICLE)
    monkeypatch.setattr(sl, "_pinned_get", get)
    r = _save(client, "https://news.example/essay")
    assert r.status_code == 201
    assert seen == [False]
    # The reference was saved after, for the signed-in account.
    assert _row(r.get_json()["id"]).user_id == User.query.first().id


def test_a_token_save_holds_no_connection_either(app, client, web,
                                                 monkeypatch):
    User.query.first().approved = True
    db.session.commit()
    headers = {"Authorization": f"Bearer {_mint(client)['token']}"}
    seen = []

    def get(url, checked, accept, deadline=None):
        seen.append(db.session().in_transaction())
        return Resp(200, ARTICLE)
    monkeypatch.setattr(sl, "_pinned_get", get)
    r = _no_session(app, "post", "/api/external/save-link", headers=headers,
                    json={"url": "https://news.example/essay"})
    assert r.status_code == 201 and seen == [False]


def test_one_save_at_a_time_per_account(app, client, web, monkeypatch):
    from backend.tests import fake_redis
    fake = fake_redis.install(monkeypatch)
    user_id = User.query.first().id
    fake.set(external.SAVE_LINK_LOCK_KEY.format(user_id=user_id), "other",
             nx=True, ex=external.SAVE_LINK_LOCK_SECONDS)
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    r = _save(client, "https://news.example/essay")
    assert r.status_code == 429
    assert r.get_json() == {"error": external.SAVE_LINK_RUNNING_MESSAGE,
                            "code": "save_in_progress"}
    assert web.requests == [] and ExternalItem.query.count() == 0
    # Once the other save ends (or its key runs out), the next one reads.
    fake.advance(external.SAVE_LINK_LOCK_SECONDS + 1)
    assert _save(client, "https://news.example/essay").status_code == 201
    # The key went with the save.
    assert fake.get(external.SAVE_LINK_LOCK_KEY.format(
        user_id=user_id)) is None


def test_a_busy_process_answers_at_once(app, client, web, monkeypatch):
    import threading
    slots = threading.BoundedSemaphore(1)
    slots.acquire()
    monkeypatch.setattr(sl, "_read_slots", slots)
    web.pages["https://news.example/essay"] = Resp(200, ARTICLE)
    r = _save(client, "https://news.example/essay")
    assert r.status_code == 503
    assert r.get_json() == {"error": sl.BUSY_MESSAGE, "code": "busy"}
    assert web.requests == []
    slots.release()
    assert _save(client, "https://news.example/essay").status_code == 201


def test_a_slow_name_lookup_ends_at_the_saves_deadline(app, client, web,
                                                        monkeypatch):
    import threading
    import time as _time
    real = nt.socket.getaddrinfo
    # The lookup takes 8 s, unless the test is over. Far from the limit
    # below, so that a slow machine isn't taken for a save that waited.
    over = threading.Event()

    def slow(host, port, *a, **k):
        if host == "slow.example":
            over.wait(8)
        return real(host, port, *a, **k)
    monkeypatch.setattr(nt.socket, "getaddrinfo", slow)
    monkeypatch.setattr(sl, "LINK_SAVE_SECONDS", 0.3)
    web.pages["https://news.example/r"] = Resp(
        302, b"", {"Location": "https://slow.example/a"})
    started = _time.monotonic()
    body = _save(client, "https://news.example/r").get_json()
    took = _time.monotonic() - started
    over.set()
    assert took < 5
    assert body["reason"] == "timeout" and body["text_missing"] is True


def test_a_tweets_lookups_share_the_saves_deadline(app, client, web,
                                                    monkeypatch):
    asked = []

    def v1_get(path, params=None, timeout=None, on_request=None):
        asked.append(timeout)
        raise TimeoutError("slow")
    monkeypatch.setattr(ca, "v1_enabled", lambda: True)
    monkeypatch.setattr(ca, "_v1_get", v1_get)
    monkeypatch.setattr(sl, "LINK_SAVE_SECONDS", 4)
    web.pages["https://short.example/t"] = Resp(
        301, b"", {"Location": TWEET_URL})
    body = _save(client, "https://short.example/t").get_json()
    assert body["reason"] == "tweet_unavailable"
    assert len(asked) == 1 and asked[0] <= 4


def test_an_ipv4_address_is_preferred(monkeypatch):
    def getaddrinfo(host, port, *a, **k):
        order = {"dual.example": ["2600:9000:2000::1", "52.84.12.7"],
                 "first.example": ["93.184.216.34", "151.101.1.1"],
                 "v6only.example": ["2606:4700::1111"]}[host]
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET,
                 socket.SOCK_STREAM, 6, "", (ip, port)) for ip in order]
    monkeypatch.setattr(nt.socket, "getaddrinfo", getaddrinfo)
    assert nt.check_url("https://dual.example/a")[4] == "52.84.12.7"
    # The resolver's order, not the text order.
    assert nt.check_url("https://first.example/a")[4] == "93.184.216.34"
    assert nt.check_url("https://v6only.example/a")[4] == "2606:4700::1111"
