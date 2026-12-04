"""The news collector (NEWS_GLEAN_V1, experimental; utils/news_feeds.py).

Covers parsing RSS 2.0, RSS 1.0 (RDF) and Atom; refusing a document with
a DOCTYPE or an entity declaration (also in UTF-16) and one over the
size cap; stripping HTML and cutting summaries; canonical URLs; storing
articles once, leaving out a story another feed already stored under the
same title, and deleting old ones; one broken feed not stopping the
run; the conditional GET; the beat job doing nothing while the switch is
off; and the feed list's shape.
"""
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock

os.environ["ENCRYPTION_DISABLED"] = "true"
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.setdefault("SECRET_KEY", "test-secret")

import pytest  # noqa: E402
from flask import Flask  # noqa: E402

for _mod in ["backend.models", "backend.extensions"]:
    if _mod in sys.modules and isinstance(sys.modules[_mod], MagicMock):
        del sys.modules[_mod]

from backend.extensions import db as _db  # noqa: E402
from backend.models import NewsFeedState, NewsItem  # noqa: E402
from backend.utils import news_feeds as nf  # noqa: E402

NOW = datetime(2026, 12, 2, 12, 0)

RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">
<channel><title>Example</title>
<item>
  <title>Rivers &amp; lakes are warming</title>
  <link>https://example.org/a?utm_source=rss&amp;id=1</link>
  <description>&lt;p&gt;A &lt;b&gt;new&lt;/b&gt; study of 300 lakes finds them warming fast.&lt;/p&gt;</description>
  <dc:creator>Jane Doe</dc:creator>
  <pubDate>Wed, 02 Dec 2026 10:30:00 +0100</pubDate>
</item>
<item>
  <title>Second story</title>
  <guid isPermaLink="true">https://example.org/b</guid>
  <description>Comments</description>
  <pubDate>not a date</pubDate>
</item>
<item>
  <title></title>
  <link>https://example.org/no-title</link>
</item>
<item>
  <title>Not a web link</title>
  <link>mailto:someone@example.org</link>
</item>
</channel></rss>"""

ATOM = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Blog</title>
  <entry>
    <title type="html">An &lt;em&gt;Atom&lt;/em&gt; entry</title>
    <link rel="self" href="https://blog.example/self"/>
    <link rel="alternate" href="https://blog.example/post/1/"/>
    <summary>Short summary of the post, in plain words.</summary>
    <author><name>Sam</name></author>
    <updated>2026-12-02T08:00:00Z</updated>
  </entry>
  <entry>
    <title>Content only</title>
    <link href="https://blog.example/post/2"/>
    <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><p>Body <b>bold</b> text here.</p></div></content>
    <published>2026-12-02T09:00:00+02:00</published>
  </entry>
</feed>"""

RDF = b"""<?xml version="1.0" encoding="UTF-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://purl.org/rss/1.0/"
         xmlns:dc="http://purl.org/dc/elements/1.1/">
  <channel><title>RDF</title></channel>
  <item>
    <title>RDF item</title>
    <link>https://rdf.example/1</link>
    <description>A description in an RSS 1.0 feed.</description>
    <dc:date>2026-12-02T07:00:00Z</dc:date>
  </item>
</rdf:RDF>"""

BOMB = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;">]>
<rss version="2.0"><channel><item><title>&lol2;</title>
<link>https://x.example/1</link></item></channel></rss>"""

FEED = {"key": "example", "title": "Example News",
        "url": "https://example.org/feed"}
OTHER = {"key": "other", "title": "Other News",
         "url": "https://other.example/feed"}


# ── Parsing ────────────────────────────────────────────────────────────

def test_rss_items_are_parsed_and_cleaned():
    raws = nf.parse_feed(RSS)
    assert len(raws) == 4
    arts = [nf.clean_article(r, FEED, NOW) for r in raws]
    first, second, no_title, not_web = arts
    assert first["title"] == "Rivers & lakes are warming"
    # Tracking parameters go; the rest of the query stays.
    assert first["url"] == "https://example.org/a?id=1"
    assert first["summary"] == (
        "A new study of 300 lakes finds them warming fast.")
    assert first["author"] == "Jane Doe"
    assert first["published_at"] == datetime(2026, 12, 2, 9, 30)
    assert len(first["external_id"]) == 64
    # The permalink guid is the link; no date means the fetch time; a
    # one-word description is a link label, not a summary.
    assert second["url"] == "https://example.org/b"
    assert second["published_at"] == NOW
    assert second["summary"] is None
    assert no_title is None and not_web is None


def test_atom_entries_are_parsed():
    raws = nf.parse_feed(ATOM)
    one, two = [nf.clean_article(r, FEED, NOW) for r in raws]
    assert one["title"] == "An Atom entry"
    assert one["url"] == "https://blog.example/post/1"
    assert one["summary"] == "Short summary of the post, in plain words."
    assert one["author"] == "Sam"
    assert one["published_at"] == datetime(2026, 12, 2, 8, 0)
    assert two["url"] == "https://blog.example/post/2"
    assert two["summary"] == "Body bold text here."
    assert two["published_at"] == datetime(2026, 12, 2, 7, 0)


def test_rss_1_rdf_items_are_parsed():
    (art,) = [nf.clean_article(r, FEED, NOW) for r in nf.parse_feed(RDF)]
    assert art["title"] == "RDF item"
    assert art["published_at"] == datetime(2026, 12, 2, 7, 0)


def test_a_doctype_or_entity_declaration_is_refused_before_parsing():
    with pytest.raises(nf.FeedRefused, match="DOCTYPE"):
        nf.parse_feed(BOMB)
    with pytest.raises(nf.FeedRefused, match="DOCTYPE"):
        nf.parse_feed(b'<?xml version="1.0"?><!ENTITY x "y"><rss/>')


def test_a_declaration_in_utf16_is_refused_too():
    """The byte check cannot read UTF-16; the expat pass can."""
    body = BOMB.decode().replace('<?xml version="1.0"?>',
                                 '<?xml version="1.0" encoding="UTF-16"?>')
    with pytest.raises(nf.FeedRefused, match="DOCTYPE"):
        nf.parse_feed(body.encode("utf-16"))


def test_not_xml_or_not_a_feed_is_refused():
    with pytest.raises(nf.FeedRefused, match="not XML"):
        nf.parse_feed(b"<html><body>oops")
    with pytest.raises(nf.FeedRefused, match="not a feed"):
        nf.parse_feed(b"<html><body>oops</body></html>")


def test_a_document_over_the_cap_is_refused(monkeypatch):
    monkeypatch.setattr(nf, "NEWS_MAX_BYTES", 100)
    with pytest.raises(nf.FeedRefused, match="too large"):
        nf.parse_feed(RSS)


def test_a_long_summary_is_cut_at_a_word():
    raw = {"title": "T", "link": "https://e.example/x",
           "summary": "word " * 400}
    art = nf.clean_article(raw, FEED, NOW)
    assert len(art["summary"]) <= nf.NEWS_SUMMARY_CHARS
    assert art["summary"].endswith("…")


def test_a_date_in_the_future_becomes_the_fetch_time():
    raw = {"title": "T", "link": "https://e.example/x",
           "date": "2027-01-01T00:00:00Z"}
    assert nf.clean_article(raw, FEED, NOW)["published_at"] == NOW


def test_a_feed_without_time_zones_reads_its_offset():
    feed = dict(FEED, utc_offset_hours=8)
    raw = {"title": "T", "link": "https://e.example/x",
           "date": "2026-12-02 18:00:00"}
    assert nf.clean_article(raw, feed, NOW)["published_at"] == datetime(
        2026, 12, 2, 10, 0)


def test_the_feed_list_is_well_formed():
    from backend.news_feeds import NEWS_FEEDS
    keys = [f["key"] for f in NEWS_FEEDS]
    assert len(keys) == len(set(keys))
    assert 30 <= len(NEWS_FEEDS) <= 45
    for f in NEWS_FEEDS:
        assert f["url"].startswith("https://")
        assert f["source"] in ("sentinel", "loore")
        assert f["title"] and len(f["key"]) <= 64
    # No Google Alerts feed and no state-run outlet from Sentinel's list.
    assert not any("google.com/alerts" in f["url"] for f in NEWS_FEEDS)
    assert not {"rt", "rt-russia", "ecns"} & set(keys)
    from backend.utils.news_feeds import SOURCE_READERS
    for f in NEWS_FEEDS:
        assert f.get("kind", "feed") in ("feed", *SOURCE_READERS)


def test_the_added_sources_and_their_switches():
    from backend.news_feeds import (
        NEWS_FEEDS, TEXT_FROM_FEED_KEYS, enabled_feeds)
    by_key = {f["key"]: f for f in NEWS_FEEDS}
    # Hacker News: stories with at least 10 points, through Algolia; the
    # front page feed it replaced is gone.
    assert by_key["hacker-news"]["kind"] == "hn_algolia"
    assert by_key["hacker-news"]["min_points"] == 10
    assert not any("news.ycombinator.com/rss" in f["url"] for f in NEWS_FEEDS)
    assert by_key["wikipedia-current-events"]["kind"] == (
        "wikipedia_current_events")
    # Forum posts and arXiv: their feed is their text; arXiv is off.
    assert {"lesswrong", "ea-forum", "arxiv-ai"} <= TEXT_FROM_FEED_KEYS
    assert by_key["arxiv-ai"]["enabled"] is False
    on = {f["key"] for f in enabled_feeds()}
    assert "arxiv-ai" not in on and {"lesswrong", "ea-forum",
                                     "wikipedia-current-events",
                                     "hacker-news"} <= on


# ── Fetching ───────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status=200, body=b"", headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.closed = False

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            err = requests.HTTPError(f"{self.status_code}")
            err.response = self
            raise err

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self._body), chunk_size):
            yield self._body[i:i + chunk_size]

    def close(self):
        self.closed = True


def test_the_request_is_conditional_and_generic():
    seen = {}

    def get(url, headers=None, **kw):
        seen.update(headers=headers, kw=kw)
        return _Resp(304)

    status, body, etag, modified = nf.fetch_feed(
        "https://e.example/feed", etag='"v1"',
        last_modified="Wed, 02 Dec 2026 10:00:00 GMT", get=get)
    assert status == "not_modified" and body is None and etag == '"v1"'
    assert seen["headers"]["User-Agent"] == "Loore news reader"
    assert seen["headers"]["If-None-Match"] == '"v1"'
    assert seen["headers"]["If-Modified-Since"].startswith("Wed")
    assert seen["kw"]["timeout"] == nf.NEWS_FETCH_TIMEOUT_SECONDS


def test_a_body_over_the_cap_is_not_read_past_it(monkeypatch):
    monkeypatch.setattr(nf, "NEWS_MAX_BYTES", 10)
    resp = _Resp(200, b"x" * 1000)
    with pytest.raises(nf.FeedRefused, match="too large"):
        nf.fetch_feed("https://e.example/feed", get=lambda *a, **k: resp)
    assert resp.closed


# ── Storing ────────────────────────────────────────────────────────────

@pytest.fixture
def app():
    app = Flask(__name__)
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///:memory:"
    app.config["TESTING"] = True
    _db.init_app(app)
    with app.app_context():
        _db.create_all()
        yield app
        _db.session.remove()
        _db.drop_all()


def _getter(bodies):
    """A stand-in for requests.get: *bodies* maps a URL to a body, an
    exception to raise, or a _Resp."""
    def get(url, headers=None, **kw):
        found = bodies[url]
        if isinstance(found, Exception):
            raise found
        if isinstance(found, _Resp):
            return found
        return _Resp(200, found, {"ETag": '"e1"'})
    return get


def test_articles_are_stored_once_with_their_feed(app):
    get = _getter({FEED["url"]: RSS})
    result = nf.collect([FEED], now=NOW, get=get)
    assert result["feeds"][0]["new"] == 2
    rows = NewsItem.query.order_by(NewsItem.published_at.desc()).all()
    assert [r.title for r in rows] == ["Second story",
                                       "Rivers & lakes are warming"]
    assert {r.feed_key for r in rows} == {"example"}
    assert {r.feed_title for r in rows} == {"Example News"}
    state = _db.session.get(NewsFeedState, "example")
    assert (state.last_status, state.etag, state.last_new_items) == (
        "ok", '"e1"', 2)
    # Again: nothing new.
    assert nf.collect([FEED], now=NOW, get=get)["feeds"][0]["new"] == 0
    assert NewsItem.query.count() == 2


def test_the_same_story_from_another_feed_is_left_out(app):
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: RSS}))
    other = RSS.replace(b"https://example.org/a", b"https://other.example/z")
    result = nf.collect([OTHER], now=NOW, get=_getter({OTHER["url"]: other}))
    # "Rivers & lakes are warming" is a duplicate by title; "Second
    # story" by URL.
    assert result["feeds"][0]["new"] == 0
    assert NewsItem.query.filter_by(feed_key="other").count() == 0


def test_a_title_repeated_after_the_window_is_stored(app):
    nf.collect([FEED], now=NOW - timedelta(days=3),
               get=_getter({FEED["url"]: RSS.replace(
                   b"Wed, 02 Dec 2026 10:30:00 +0100",
                   b"Sun, 29 Nov 2026 10:30:00 +0000")}))
    other = RSS.replace(b"https://example.org/a", b"https://other.example/z")
    result = nf.collect([OTHER], now=NOW, get=_getter({OTHER["url"]: other}))
    titles = [r.title for r in NewsItem.query.filter_by(feed_key="other")]
    assert titles == ["Rivers & lakes are warming"]
    assert result["feeds"][0]["new"] == 1


def test_one_broken_feed_does_not_stop_the_run(app):
    import requests
    get = _getter({FEED["url"]: requests.ConnectionError("down"),
                   OTHER["url"]: ATOM})
    result = nf.collect([FEED, OTHER], now=NOW, get=get)
    by_key = {r["key"]: r for r in result["feeds"]}
    assert by_key["example"]["status"] == "error"
    assert by_key["example"]["error"] == "ConnectionError"
    assert by_key["other"]["new"] == 2
    assert _db.session.get(NewsFeedState, "example").last_status == "error"


def test_a_refused_or_failing_feed_is_recorded_by_label_only(app):
    get = _getter({FEED["url"]: BOMB, OTHER["url"]: _Resp(503, b"secret")})
    reports = nf.collect([FEED, OTHER], now=NOW, get=get)["feeds"]
    assert reports[0]["error"] == "refused: DOCTYPE or ENTITY declaration"
    assert reports[1]["error"] == "HTTPError 503"
    assert NewsItem.query.count() == 0


def test_old_articles_are_deleted(app):
    _db.session.add(NewsItem(
        feed_key="x", feed_title="X", external_id="a" * 64,
        url="https://x.example/old", title="Old", title_key="old",
        published_at=NOW - timedelta(days=15), fetched_at=NOW))
    _db.session.add(NewsItem(
        feed_key="x", feed_title="X", external_id="b" * 64,
        url="https://x.example/new", title="New", title_key="new",
        published_at=NOW - timedelta(days=13), fetched_at=NOW))
    _db.session.commit()
    assert nf.collect([], now=NOW)["pruned"] == 1
    assert [r.title for r in NewsItem.query.all()] == ["New"]


def test_an_article_older_than_the_retention_is_not_stored(app):
    old = RSS.replace(b"Wed, 02 Dec 2026 10:30:00 +0100",
                      b"Mon, 02 Nov 2026 10:30:00 +0000")
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: old}))
    assert [r.title for r in NewsItem.query.all()] == ["Second story"]


def _prefix_getter(bodies):
    """requests.get stand-in matching a URL by its start (the API URLs
    carry a time)."""
    seen = []

    def get(url, headers=None, **kw):
        seen.append(url)
        for prefix, body in bodies.items():
            if url.startswith(prefix):
                return _Resp(200, body)
        return _Resp(404, b"")
    get.seen = seen
    return get


def test_hacker_news_stories_with_points_from_the_api(app):
    import json
    feed = {"key": "hacker-news", "title": "Hacker News",
            "url": "https://hn.algolia.com/api/v1/search_by_date",
            "kind": "hn_algolia", "min_points": 10}
    body = json.dumps({"hits": [
        {"objectID": "1", "title": "A new compiler", "points": 120,
         "num_comments": 40, "url": "https://blog.example/compiler",
         "created_at": "2026-12-02T10:00:00Z", "author": "pg"},
        {"objectID": "2", "title": "Ask HN: How do you plan?", "points": 33,
         "num_comments": 12, "url": None, "story_text": "<p>I keep lists.</p>",
         "created_at": "2026-12-02T09:00:00Z"},
        {"objectID": "3", "title": "", "points": 50},
    ]}).encode()
    get = _prefix_getter({feed["url"]: body})
    report = nf.collect([feed], now=NOW, get=get)["feeds"][0]
    assert (report["status"], report["new"]) == ("ok", 2)
    assert "points%3E%3D10" in get.seen[0] and "tags=story" in get.seen[0]
    rows = {r.title: r for r in NewsItem.query.all()}
    assert rows["A new compiler"].url == "https://blog.example/compiler"
    assert rows["A new compiler"].summary == (
        "120 points and 40 comments on Hacker News.")
    ask = rows["Ask HN: How do you plan?"]
    assert ask.url == "https://news.ycombinator.com/item?id=2"
    assert ask.summary == "33 points and 12 comments on Hacker News. I keep lists."


WIKI_DAY = """
<div class="current-events-content description">
<p><b>Armed conflicts and attacks</b></p>
<ul><li><a href="/wiki/Some_war">Some war</a>
  <ul><li>Forces cross the river near the city. Officials confirm it.
    <a rel="nofollow" class="external text"
       href="https://news.example/river">(Example News)</a></li></ul></li></ul>
<p><b>Science and technology</b></p>
<ul><li>A probe lands on a comet.
  <a class="external text" href="https://space.example/probe">(Space)</a>
  <a class="external text" href="https://other.example/probe">(Other)</a></li>
  <li>An event with no source cited.</li></ul>
</div>"""


def test_wikipedia_current_events_one_article_per_cited_event(app):
    import json
    feed = {"key": "wikipedia-current-events",
            "title": "Wikipedia Current events",
            "url": "https://en.wikipedia.org/w/api.php",
            "kind": "wikipedia_current_events"}
    get = _prefix_getter({feed["url"]: json.dumps(
        {"parse": {"text": WIKI_DAY}}).encode()})
    report = nf.collect([feed], now=NOW, get=get)["feeds"][0]
    assert report["status"] == "ok"
    assert any("Portal:Current_events/2026_December_2" in u for u in get.seen)
    assert any("Portal:Current_events/2026_December_1" in u for u in get.seen)
    rows = {r.url: r for r in NewsItem.query.all()}
    assert set(rows) == {"https://news.example/river",
                         "https://space.example/probe"}
    river = rows["https://news.example/river"]
    assert river.title == "Some war: Forces cross the river near the city."
    assert river.summary == ("Armed conflicts and attacks — Some war — Forces "
                             "cross the river near the city. Officials "
                             "confirm it.")
    assert rows["https://space.example/probe"].title == (
        "A probe lands on a comet.")


def test_a_forum_feed_carries_its_text(app):
    long_post = "<p>" + "A long forum post about planning. " * 400 + "</p>"
    rss = ("<?xml version='1.0'?><rss version='2.0'><channel><item>"
           "<title>On planning</title><link>https://forum.example/p/1</link>"
           f"<description><![CDATA[{long_post}]]></description>"
           "<pubDate>Wed, 02 Dec 2026 10:30:00 +0000</pubDate>"
           "</item></channel></rss>").encode()
    feed = {"key": "lesswrong", "title": "LessWrong",
            "url": "https://forum.example/feed.xml", "text_from_feed": True}
    nf.collect([feed], now=NOW, get=_getter({feed["url"]: rss}))
    row = NewsItem.query.one()
    assert row.text_status == "feed"
    assert len(row.text) == 6000 and row.text.startswith("A long forum post")
    assert len(row.summary) <= nf.NEWS_SUMMARY_CHARS


def _big_feed(item_bytes):
    return ("<?xml version='1.0'?><rss version='2.0'><channel><item>"
            "<title>A very long post</title>"
            "<link>https://forum.example/p/long</link>"
            f"<description>{'word ' * (item_bytes // 5)}</description>"
            "<pubDate>Wed, 02 Dec 2026 10:30:00 +0000</pubDate>"
            "</item></channel></rss>").encode()


def test_a_feed_over_the_default_limit_is_refused_unless_it_sets_its_own(app):
    big = _big_feed(3 * 1024 * 1024)
    feed = {"key": "long", "title": "Long", "url": "https://forum.example/f"}
    report = nf.collect([feed], now=NOW,
                        get=_getter({feed["url"]: big}))["feeds"]
    assert report[0]["error"] and "too large" in report[0]["error"]
    own = dict(feed, max_bytes=8 * 1024 * 1024)
    report = nf.collect([own], now=NOW,
                        get=_getter({feed["url"]: big}))["feeds"]
    assert report[0]["new"] == 1
    # also when only the declared length is over the default
    resp = _Resp(200, big, {"Content-Length": str(len(big))})
    assert nf.fetch_feed(feed["url"], get=lambda *a, **k: resp,
                         max_bytes=8 * 1024 * 1024)[0] == "ok"


def test_the_lesswrong_feed_has_a_larger_limit_and_no_other_does():
    from backend.news_feeds import NEWS_FEEDS
    own = {f["key"]: f["max_bytes"] for f in NEWS_FEEDS if "max_bytes" in f}
    assert own == {"lesswrong": 8 * 1024 * 1024}


def test_a_source_that_is_off_is_not_read(app, monkeypatch):
    from backend import news_feeds as listed
    seen = []
    monkeypatch.setattr(listed, "NEWS_FEEDS", [
        dict(FEED, enabled=False), OTHER])
    nf.collect(now=NOW, get=lambda url, **k: seen.append(url) or _Resp(
        200, ATOM))
    assert seen == [OTHER["url"]]


def test_a_link_with_a_bad_port_skips_that_article_only(app):
    """The canonicaliser raises on a port out of range: that one article
    is skipped, the rest of its feed is stored, every run."""
    assert nf.canonical_article_url("https://example.org:99999/x") is None
    bad = RSS.replace(b"https://example.org/b",
                      b"https://example.org:99999/b")
    report = nf.collect([FEED], now=NOW,
                        get=_getter({FEED["url"]: bad}))["feeds"][0]
    assert (report["status"], report["new"]) == ("ok", 1)
    assert [r.title for r in NewsItem.query.all()] == [
        "Rivers & lakes are warming"]


def test_a_failed_commit_is_rolled_back_and_the_run_goes_on(app, monkeypatch):
    """Another process stored the same article between this run's lookup
    and its commit: the commit's IntegrityError is that feed's failure,
    recorded on its state row, and the next feed is still read."""
    from sqlalchemy.exc import IntegrityError
    real_commit = _db.session.commit
    calls = []

    def commit():
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("INSERT INTO news_item", {}, Exception("dup"))
        return real_commit()

    monkeypatch.setattr(_db.session, "commit", commit)
    get = _getter({FEED["url"]: RSS, OTHER["url"]: ATOM})
    reports = nf.collect([FEED, OTHER], now=NOW, get=get)["feeds"]
    assert reports[0]["status"] == "error"
    assert reports[0]["error"] == "IntegrityError"
    assert reports[0]["new"] == 0
    assert (reports[1]["status"], reports[1]["new"]) == ("ok", 2)
    assert NewsItem.query.filter_by(feed_key="example").count() == 0
    assert NewsItem.query.filter_by(feed_key="other").count() == 2
    state = _db.session.get(NewsFeedState, "example")
    assert (state.last_status, state.last_error) == ("error", "IntegrityError")


def test_a_run_is_skipped_while_another_holds_the_lock(app, monkeypatch):
    from contextlib import contextmanager
    from backend.utils import run_locks
    taken = []

    @contextmanager
    def held(key, ttl):
        taken.append((key, ttl))
        yield False

    monkeypatch.setattr(run_locks, "single_run", held)
    fetched = []
    result = nf.collect([FEED], now=NOW,
                        get=lambda *a, **k: fetched.append(1))
    assert result == {"feeds": [], "pruned": 0, "skipped": "running"}
    assert fetched == []
    assert taken == [(nf.NEWS_COLLECT_LOCK_KEY, nf.NEWS_COLLECT_LOCK_TTL)]
    assert NewsFeedState.query.count() == 0


# ── The beat job ───────────────────────────────────────────────────────

def _news_task_module(flask_app):
    """backend.tasks.news imported against an identity celery and the test
    app (as test_retrieval_loop does), sys.modules restored after."""
    import importlib
    stub = MagicMock()
    stub.celery.task = lambda *a, **k: (lambda fn: fn)
    stub.flask_app = flask_app
    saved = {k: sys.modules.get(k)
             for k in ("backend.celery_app", "backend.tasks.news")}
    sys.modules["backend.celery_app"] = stub
    sys.modules.pop("backend.tasks.news", None)
    try:
        return importlib.import_module("backend.tasks.news")
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def test_the_beat_job_fetches_nothing_while_the_switch_is_off(app, monkeypatch):
    mod = _news_task_module(app)
    called = []
    monkeypatch.setattr(nf, "collect", lambda *a, **k: called.append(1))
    app.config["NEWS_GLEAN_V1"] = False
    assert mod.fetch_news_feeds() == {"status": "off"}
    assert called == []


def test_the_beat_job_collects_while_the_switch_is_on(app, monkeypatch):
    mod = _news_task_module(app)
    monkeypatch.setattr(nf, "collect", lambda *a, **k: {
        "feeds": [{"key": "a", "status": "ok", "new": 3},
                  {"key": "b", "status": "error", "new": 0}],
        "pruned": 1})
    app.config["NEWS_GLEAN_V1"] = True
    assert mod.fetch_news_feeds() == {
        "status": "ok", "feeds": 2, "failed": ["b"], "new": 3, "pruned": 1,
        "alerted": []}


def test_the_beat_job_says_when_another_run_holds_the_lock(app, monkeypatch):
    mod = _news_task_module(app)
    monkeypatch.setattr(nf, "collect", lambda *a, **k: {
        "feeds": [], "pruned": 0, "skipped": "running"})
    app.config["NEWS_GLEAN_V1"] = True
    assert mod.fetch_news_feeds() == {"status": "skipped",
                                      "reason": "running"}


def test_the_beat_entry_runs_every_30_minutes():
    import ast
    import pathlib
    source = (pathlib.Path(__file__).resolve().parents[1]
              / "celery_app.py").read_text()
    assert "'backend.tasks.news.fetch_news_feeds'" in source
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = [getattr(k, "value", None) for k in node.keys]
            if "fetch-news-feeds" in keys:
                entry = node.values[keys.index("fetch-news-feeds")]
                values = {k.value: v for k, v in zip(entry.keys, entry.values)}
                assert values["schedule"].value == 1800.0
                return
    raise AssertionError("no fetch-news-feeds beat entry")


def test_a_huge_description_is_cut_before_its_markup_is_stripped(monkeypatch):
    """A forum post of several MB: only the first NEWS_RAW_SUMMARY_CHARS
    of its markup reach strip_html, and the stored text is as before."""
    seen = []
    real = nf.strip_html

    def spy(text):
        seen.append(len(text or ""))
        return real(text)

    monkeypatch.setattr(nf, "strip_html", spy)
    body = "<p>" + ("word " * 20) + "</p>"
    raw = {"title": "A long post", "link": "https://example.org/p/1",
           "summary": body * 30000, "date": None}
    article = nf.clean_article(
        raw, {"key": "forum", "text_from_feed": True}, datetime(2026, 12, 4))
    assert max(seen) <= nf.NEWS_RAW_SUMMARY_CHARS
    assert len(article["text"]) == 6000
    assert article["text"].startswith("word word")


def test_a_body_over_a_feeds_own_limit_is_refused():
    """A feed with its own max_bytes is still refused above it."""
    with pytest.raises(nf.FeedRefused):
        nf.parse_feed(b"<rss>" + b" " * 2048 + b"</rss>", max_bytes=1024)


# --- a source that keeps failing is reported to Sentry, once a day ---------

class _FakeSentry:
    """Stands in for sentry_sdk: records the messages and fingerprints."""
    def __init__(self):
        self.messages = []
        self.fingerprints = []

    def new_scope(self):
        fake = self

        class Scope:
            fingerprint = None

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def set_tag(self, *a):
                pass
        scope = Scope()
        fake._scope = scope
        return scope

    def capture_message(self, message, level=None):
        self.messages.append(message)
        self.fingerprints.append(self._scope.fingerprint)


@pytest.fixture
def sentry(monkeypatch):
    from backend.utils import provider_alerts
    provider_alerts._local_claims.clear()
    fake = _FakeSentry()
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    yield fake
    provider_alerts._local_claims.clear()


def _fail_run(now, key_feed=FEED):
    get = _getter({key_feed["url"]: _Resp(403, b"secret body")})
    return nf.collect([key_feed], now=now, get=get)["feeds"]


def test_a_feed_failing_under_24_hours_is_not_reported(app, sentry):
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: RSS}))
    reports = _fail_run(NOW + timedelta(hours=23, minutes=30))
    assert nf.alert_failing_feeds(
        reports, NOW + timedelta(hours=23, minutes=30)) == []
    assert sentry.messages == []


def test_a_feed_failing_over_24_hours_is_reported_once_a_day(app, sentry):
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: RSS}))
    later = NOW + timedelta(hours=26)
    reports = _fail_run(later)
    assert nf.alert_failing_feeds(reports, later) == ["example"]
    assert sentry.messages == [
        "News feed example is failing: HTTPError 403, "
        "no success for 26 hours"]
    assert sentry.fingerprints == [["news-feed-failing", "example"]]
    assert "secret" not in sentry.messages[0]
    # The next run, 30 minutes later: the claim holds.
    again = later + timedelta(minutes=30)
    assert nf.alert_failing_feeds(_fail_run(again), again) == []
    assert len(sentry.messages) == 1


def test_a_feed_that_never_worked_counts_from_its_first_failure(app, sentry):
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: _Resp(403, b"")}))
    assert _db.session.get(NewsFeedState, "example").first_failed_at == NOW
    later = NOW + timedelta(days=2, hours=1)
    reports = _fail_run(later)
    # The streak began at the first failure, not at the latest one.
    assert _db.session.get(NewsFeedState, "example").first_failed_at == NOW
    assert nf.alert_failing_feeds(reports, later) == ["example"]
    assert sentry.messages[0].endswith("no success for 2 days")


def test_a_recovered_feed_is_not_reported_and_clears_its_streak(app, sentry):
    _fail_run(NOW)
    later = NOW + timedelta(days=2)
    reports = nf.collect([FEED], now=later,
                         get=_getter({FEED["url"]: RSS}))["feeds"]
    assert reports[0]["status"] == "ok"
    assert nf.alert_failing_feeds(reports, later) == []
    assert _db.session.get(NewsFeedState, "example").first_failed_at is None
    assert sentry.messages == []


def test_redis_down_does_not_fail_the_alert_or_the_fetch(app, sentry,
                                                         monkeypatch):
    from backend.utils import provider_alerts

    def down(config):
        raise ConnectionError("redis down")
    monkeypatch.setattr(provider_alerts, "_redis", down)
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: RSS}))
    later = NOW + timedelta(hours=30)
    reports = _fail_run(later)
    assert nf.alert_failing_feeds(reports, later) == ["example"]
    # Sentry itself failing is swallowed too.
    monkeypatch.setattr(provider_alerts, "claim", down)
    assert nf.alert_failing_feeds(reports, later) == []


def test_the_beat_job_reports_a_failing_feed_while_the_switch_is_on(
        app, sentry, monkeypatch):
    mod = _news_task_module(app)
    nf.collect([FEED], now=NOW, get=_getter({FEED["url"]: RSS}))
    stale = datetime.utcnow() - timedelta(days=3)
    state = _db.session.get(NewsFeedState, "example")
    state.last_ok_at = stale
    _db.session.commit()
    monkeypatch.setattr(
        "backend.news_feeds.enabled_feeds", lambda: [FEED])
    monkeypatch.setattr(nf, "fetch_feed", MagicMock(
        side_effect=ConnectionError("x")))
    app.config["NEWS_GLEAN_V1"] = True
    result = mod.fetch_news_feeds()
    assert result["alerted"] == ["example"]
    app.config["NEWS_GLEAN_V1"] = False
    assert mod.fetch_news_feeds() == {"status": "off"}


def test_describe_duration():
    assert nf.describe_duration(timedelta(hours=25)) == "25 hours"
    assert nf.describe_duration(timedelta(hours=24)) == "1 day"
    assert nf.describe_duration(timedelta(hours=50)) == "2 days"
