"""The article-text fetcher of the two-step news glean (NEWS_GLEAN_V1,
NEWS_GLEAN_STEPS = 2; utils/news_text.py).

Covers where a request may go (http/https, ports 80/443, no user names,
public addresses only, IPv4 and IPv6, a host with any non-public
address), a redirect to a private address refused and never requested,
the redirect cap, robots.txt (disallowed, the agent's own group, a
missing file allows, a forbidden or failing one refuses), text/html only,
the body cap, extraction (<article>, <main>, the densest paragraphs,
dropped navigation, too short), an older page date kept, the request
going to the checked address with the honest User-Agent and no cookies
or proxy, one attempt per article per day, and the time limit.
"""
import socket
import time
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.utils import news_text as nt

PUBLIC = "93.184.216.34"
HOSTS = {
    "news.example": [PUBLIC],
    "other.example": ["151.101.1.1"],
    "internal.example": ["10.0.0.5"],
    "mixed.example": [PUBLIC, "192.168.1.9"],
    "meta.example": ["169.254.169.254"],
    "v6.example": ["2606:4700::1111"],
    "v6local.example": ["fd00::1"],
    "mapped.example": ["::ffff:10.0.0.1"],
}
ARTICLE = ("<html><body><nav>Home News Sport</nav><article><h1>T</h1>"
           + "".join(f"<p>Paragraph {i} of the article, with enough words "
                     f"to be read as a real paragraph of text.</p>"
                     for i in range(12))
           + "</article><footer>Contact us</footer></body></html>")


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
        self.closed = False

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), chunk_size):
            yield self.body[i:i + chunk_size]

    def close(self):
        self.closed = True


class Web:
    """A fake web: URL -> Resp; robots.txt 404 unless given. Records every
    request as (url, the address it went to)."""

    def __init__(self, pages):
        self.pages = pages
        self.requests = []

    def get(self, url, checked, accept, deadline=None):
        self.requests.append((url, checked[4]))
        if url in self.pages:
            found = self.pages[url]
            return found() if callable(found) else found
        if url.endswith("/robots.txt"):
            return Resp(404, b"")
        return Resp(404, b"")


def _fetch(web, url):
    return nt.fetch_article(url, nt.RobotsCache(get=web.get), nt.HostSlots(),
                            get=web.get)


# ── Where a request may go ─────────────────────────────────────────────

@pytest.mark.parametrize("url,label", [
    ("http://internal.example/a", "address"),
    ("http://127.0.0.1/a", "address"),
    ("http://meta.example/latest", "address"),
    ("http://[::1]/a", "address"),
    ("http://v6local.example/a", "address"),
    ("http://mapped.example/a", "address"),
    ("http://224.0.0.1/a", "address"),
    ("http://0.0.0.0/a", "address"),
    ("http://mixed.example/a", "address"),
    ("https://news.example:8443/a", "port"),
    ("http://news.example:22/a", "port"),
    ("ftp://news.example/a", "scheme"),
    ("file:///etc/passwd", "scheme"),
    ("http://user:pw@news.example/a", "credentials"),
    ("https://news.example:99999/a", "url"),
    ("http://nowhere.example/a", "unresolved"),
])
def test_only_public_http_addresses_on_80_and_443(url, label):
    with pytest.raises(nt.Blocked, match=label):
        nt.check_url(url)


def test_public_addresses_and_default_ports_pass():
    assert nt.check_url("https://news.example/a")[1:5] == (
        "news.example", 443, "news.example", PUBLIC)
    assert nt.check_url("http://news.example:80/a")[2] == 80
    assert nt.check_url("https://v6.example/a")[4] == "2606:4700::1111"


def test_a_redirect_to_a_private_address_is_refused_and_never_requested():
    web = Web({"https://news.example/a": Resp(
        302, b"", {"Location": "http://internal.example/admin"})})
    result = _fetch(web, "https://news.example/a")
    assert result.status == "blocked_address"
    assert not any("internal.example" in url for url, _ in web.requests)


def test_a_relative_redirect_is_followed_and_checked():
    web = Web({"https://news.example/a": Resp(301, b"", {"Location": "/b"}),
               "https://news.example/b": Resp(200, ARTICLE)})
    result = _fetch(web, "https://news.example/a")
    assert result.status == "ok"
    assert ("https://news.example/b", PUBLIC) in web.requests


def test_redirects_are_capped():
    pages = {f"https://news.example/{i}": Resp(
        302, b"", {"Location": f"/{i + 1}"}) for i in range(10)}
    assert _fetch(Web(pages), "https://news.example/0").status == (
        "too_many_redirects")


def test_every_request_goes_to_the_checked_address():
    web = Web({"https://news.example/a": Resp(200, ARTICLE)})
    _fetch(web, "https://news.example/a")
    assert {address for _url, address in web.requests} == {PUBLIC}


def test_the_request_is_pinned_honest_and_cookieless(monkeypatch):
    import requests
    seen = {}

    def fake_get(self, url, headers=None, **kw):
        seen.update(url=url, headers=headers, kw=kw, trust_env=self.trust_env,
                    cookies=len(self.cookies),
                    adapter=type(self.get_adapter("https://x")).__name__)
        return Resp(200, ARTICLE)

    monkeypatch.setattr(requests.Session, "get", fake_get)
    checked = nt.check_url("https://news.example/path?q=1")
    resp = nt.pinned_get("https://news.example/path?q=1", checked, "text/html")
    nt.close_response(resp)
    assert seen["url"] == f"https://{PUBLIC}/path?q=1"
    assert seen["headers"]["Host"] == "news.example"
    assert seen["headers"]["User-Agent"] == (
        "LooreNewsReader/0.1 (+https://loore.org)")
    assert "Cookie" not in seen["headers"] and seen["cookies"] == 0
    assert seen["trust_env"] is False
    assert seen["kw"]["allow_redirects"] is False
    assert seen["kw"]["timeout"] == nt.NEWS_TEXT_TIMEOUT_SECONDS
    assert seen["adapter"] == "PinnedAdapter"


def test_the_pinned_adapter_names_the_host_for_tls():
    from requests import Request
    adapter = nt._pinned_adapter("news.example")
    prepared = Request("GET", f"https://{PUBLIC}/a").prepare()
    _params, pool_kwargs = adapter.build_connection_pool_key_attributes(
        prepared, True)
    assert pool_kwargs["server_hostname"] == "news.example"
    assert pool_kwargs["assert_hostname"] == "news.example"


# ── robots.txt ─────────────────────────────────────────────────────────

def test_a_disallowed_path_is_not_fetched():
    web = Web({
        "https://news.example/robots.txt": Resp(
            200, b"User-agent: *\nDisallow: /private/\n",
            {"Content-Type": "text/plain"}),
        "https://news.example/private/a": Resp(200, ARTICLE),
        "https://news.example/public/a": Resp(200, ARTICLE),
    })
    robots = nt.RobotsCache(get=web.get)
    slots = nt.HostSlots()
    assert nt.fetch_article("https://news.example/private/a", robots, slots,
                            get=web.get).status == "robots"
    assert nt.fetch_article("https://news.example/public/a", robots, slots,
                            get=web.get).status == "ok"
    urls = [url for url, _ in web.requests]
    assert "https://news.example/private/a" not in urls
    # robots.txt read once for the host.
    assert urls.count("https://news.example/robots.txt") == 1


def test_a_rule_for_lorees_own_agent_applies():
    web = Web({"https://news.example/robots.txt": Resp(
        200, b"User-agent: LooreNewsReader\nDisallow: /\n\n"
             b"User-agent: *\nAllow: /\n", {"Content-Type": "text/plain"}),
        "https://news.example/a": Resp(200, ARTICLE)})
    assert _fetch(web, "https://news.example/a").status == "robots"


@pytest.mark.parametrize("status,expected", [
    (404, "ok"), (410, "ok"), (401, "robots"), (403, "robots"),
    (500, "robots"), (503, "robots")])
def test_robots_answers(status, expected):
    web = Web({"https://news.example/robots.txt": Resp(status, b""),
               "https://news.example/a": Resp(200, ARTICLE)})
    assert _fetch(web, "https://news.example/a").status == expected


def test_an_unreachable_robots_txt_means_no_fetch():
    import requests

    def boom():
        raise requests.ConnectionError("refused")

    web = Web({"https://news.example/robots.txt": boom,
               "https://news.example/a": Resp(200, ARTICLE)})
    assert _fetch(web, "https://news.example/a").status == "robots"


# ── The answer ─────────────────────────────────────────────────────────

def test_only_html_is_read():
    web = Web({"https://news.example/a.pdf": Resp(
        200, b"%PDF", {"Content-Type": "application/pdf"})})
    assert _fetch(web, "https://news.example/a.pdf").status == "not_html"


def test_a_body_over_the_cap_is_refused(monkeypatch):
    monkeypatch.setattr(nt, "NEWS_TEXT_MAX_BYTES", 1000)
    web = Web({"https://news.example/a": Resp(200, ARTICLE)})
    assert _fetch(web, "https://news.example/a").status == "too_large"


def test_an_http_error_is_its_status():
    web = Web({"https://news.example/a": Resp(451, b"")})
    assert _fetch(web, "https://news.example/a").status == "http_451"


# ── Extraction ─────────────────────────────────────────────────────────

def test_the_article_is_preferred_and_navigation_dropped():
    text, _ = nt.extract(ARTICLE.encode())
    assert text.startswith("Paragraph 0 of the article")
    assert "Home News Sport" not in text and "Contact us" not in text
    assert text.count("\n\n") == 11


def test_main_then_the_densest_paragraphs():
    main = ("<html><body><div><p>Short teaser.</p></div><main>"
            + "<p>Main text paragraph with plenty of words in it.</p>" * 12
            + "</main></body></html>")
    assert nt.extract(main.encode())[0].startswith("Main text paragraph")
    dense = ("<html><body><div class='side'><p>Sidebar line.</p></div>"
             "<div class='body'>"
             + "<p>Body paragraph with plenty of words in it here.</p>" * 12
             + "</div><script>var x = 'Body paragraph';</script></body></html>")
    text, _ = nt.extract(dense.encode())
    assert "Sidebar" not in text and text.startswith("Body paragraph")
    assert "var x" not in text


def test_a_page_under_the_minimum_is_too_short():
    web = Web({"https://news.example/a": Resp(
        200, "<html><body><article><p>Only a teaser.</p></article></body></html>")})
    assert _fetch(web, "https://news.example/a").status == "too_short"


def test_the_text_is_cut_and_the_page_date_read():
    page = ('<html><head><meta property="article:published_time" '
            'content="2026-11-20T08:00:00Z"></head><body><article>'
            + "<p>" + "word " * 3000 + "</p></article></body></html>")
    web = Web({"https://news.example/a": Resp(200, page)})
    result = _fetch(web, "https://news.example/a")
    assert result.status == "ok" and len(result.text) == nt.NEWS_TEXT_CHARS
    assert result.page_date == datetime(2026, 11, 20, 8, 0)


BODY = "<p>" + "The article's paragraph, with words. " * 20 + "</p>"


def test_the_page_date_never_comes_from_navigation():
    page = ("<html><body><nav><ul><li>Most read "
            "<time datetime='2026-11-02T08:00:00Z'>Nov 2</time></li></ul></nav>"
            "<article><time datetime='2026-12-02T09:00:00Z'>Dec 2</time>"
            + BODY + "</article></body></html>")
    assert nt.extract(page.encode())[1] == datetime(2026, 12, 2, 9, 0)
    # A <time> outside the chosen article is no date at all.
    outside = ("<html><body><div><time datetime='2026-11-02T08:00:00Z'>x"
               "</time></div><article>" + BODY + "</article></body></html>")
    assert nt.extract(outside.encode())[1] is None


def test_the_page_date_from_open_graph_and_json_ld():
    og = ("<html><head><meta property='og:published_time' "
          "content='2026-11-30T10:00:00Z'></head><body><article>" + BODY
          + "</article></body></html>")
    assert nt.extract(og.encode())[1] == datetime(2026, 11, 30, 10, 0)
    ld = ('<html><head><script type="application/ld+json">'
          '{"@graph": [{"@type": "NewsArticle", '
          '"datePublished": "2026-11-29T07:30:00Z"}]}</script></head><body>'
          "<nav><time datetime='2020-01-01'>x</time></nav><article>" + BODY
          + "</article></body></html>")
    assert nt.extract(ld.encode())[1] == datetime(2026, 11, 29, 7, 30)


# ── Extraction stays one pass ──────────────────────────────────────────

def _bounded_run(html, limit_seconds=1.0, limit_mb=40):
    """Timed on its own (under *limit_seconds*), then once more with
    memory tracing on (peak under *limit_mb*). What is timed is the
    reading of the page and nothing around it: the processor time of this
    thread, as a busy machine makes it wait, with the app's own limit out
    of the way; and without the objects of the tests before it in this
    process, which Python's garbage collector may walk through at any
    moment (gc.freeze keeps it from them)."""
    import gc
    import tracemalloc
    page = html.encode()
    gc.freeze()
    try:
        started = time.thread_time()
        text, _ = nt.extract(page, seconds=60)
        took = time.thread_time() - started
    finally:
        gc.unfreeze()
    assert took < limit_seconds, took
    tracemalloc.start()
    try:
        nt.extract(page, seconds=60)
        peak = tracemalloc.get_traced_memory()[1] / 1e6
    finally:
        tracemalloc.stop()
    assert peak < limit_mb, peak
    return text


@pytest.mark.parametrize("html", [
    "<html><body>" + "<p>x" * 8_000,
    "<html><body>" + "<p>x" * 250_000,
    "<article><p>x</p>" * 4_000,
    "<article><p>x</p>" * 60_000,
    "<div>" * 100_000 + "<p>" + "word " * 200,
    "<b>x</b>" * 200_000,
    "<div>" * 7_500 + "x</q>" * 7_498,
    "<div>" * 7_500 + "x<!--c-->" * 7_498,
    "<div>" * 7_500 + "x<br>" * 7_498,
    "<p " + " ".join(f"a{i}=1" for i in range(120_000)) + ">hi</p>",
    "<p " + " ".join(f'a{i}="x>y"' for i in range(60_000)) + ">hi</p>",
    "".join(f'<span a{i}="{"v" * 40}">' for i in range(14_999)),
    "<p>" + "&#65;" * 200_000,
    "<!--" * 14_000 + "x" * 900_000,
], ids=["p-8k", "p-250k", "article-4k", "article-60k", "div-100k",
        "flat-200k", "deep-text-nodes", "deep-comments", "deep-void",
        "attrs-120k", "attrs-quoted", "long-attrs-15k", "charrefs-1mb",
        "comment-openers"])
def test_deeply_nested_or_huge_pages_stay_fast_and_small(html):
    """Nested paragraphs and articles (an unclosed <p> nests the next one)
    and pages of many tags: one pass, well under a second, bounded
    memory, at most NEWS_TEXT_CHARS of text."""
    text = _bounded_run(html)
    assert len(text) <= nt.NEWS_TEXT_CHARS


def test_a_long_tag_keeps_its_name_and_the_page_its_text():
    page = ("<html><body><article><p " + "data-x='1' " * 2_000 + ">"
            + "The article's paragraph, with words. " * 20
            + "</p></article></body></html>")
    text, _ = nt.extract(page.encode())
    assert text.startswith("The article's paragraph")


def test_a_script_or_comment_holding_angle_brackets_is_passed_over():
    script = "<script>if (a<b) {" + "x = 1; " * 1_000 + "}</script>"
    page = ("<html><body>" + script + "<!-- a<b " + "y " * 3_000 + "-->"
            "<article>" + BODY + "</article></body></html>")
    text, _ = nt.extract(page.encode())
    assert text.startswith("The article's paragraph")
    assert "x = 1" not in text and "y y" not in text


def test_a_json_ld_block_that_cannot_be_read_is_skipped():
    page = ('<html><head><script type="application/ld+json">'
            + "[" * 100_000 + '</script><script type="application/ld+json">'
            '{"datePublished": "2026-11-29T07:30:00Z"}</script></head>'
            "<body><article>" + BODY + "</article></body></html>")
    text, date = nt.extract(page.encode())
    assert text.startswith("The article's paragraph")
    assert date == datetime(2026, 11, 29, 7, 30)


def test_the_time_limit_covers_the_parse(monkeypatch):
    """With no time at all the reading ends at the page's beginning, not
    after its 5,000 paragraphs."""
    page = ("<article>" + "<p>word</p>" * 5_000 + "</article>").encode()
    begun = []
    begin = nt._Reader.handle_starttag

    def counted(self, tag, attrs):
        begun.append(tag)
        begin(self, tag, attrs)
    monkeypatch.setattr(nt._Reader, "handle_starttag", counted)
    with pytest.raises(nt.ExtractionTooSlow):
        nt.extract(page, seconds=0)
    assert len(begun) < 2_500


def test_unclosed_paragraphs_are_paragraphs_each():
    page = ("<html><body><article>"
            + "<p>A paragraph with enough words in it to count. " * 400
            + "</article></body></html>")
    text, _ = nt.extract(page.encode())
    assert text.startswith("A paragraph") and "\n\n" in text


def test_a_nested_paragraph_counts_once():
    text, _ = nt.extract(("<html><body>" + "<p>word " * 50).encode())
    assert text.count("word") == 50


def test_the_walk_stops_at_its_time_limit():
    page = ("<article>" + "<p>word</p>" * 5_000 + "</article>").encode()
    with pytest.raises(nt.ExtractionTooSlow):
        nt.extract(page, seconds=0)


def test_a_page_too_slow_to_read_is_a_failure():
    web = Web({"https://news.example/a": Resp(200, ARTICLE)})

    def slow(*a, **k):
        raise nt.ExtractionTooSlow()

    original = nt.extract
    nt.extract = slow
    try:
        assert _fetch(web, "https://news.example/a").status == "extract_slow"
    finally:
        nt.extract = original


# ── The shortlist's fetch ──────────────────────────────────────────────

NOW = datetime(2026, 12, 3, 12, 0)


def _item(url, published=NOW, status=None, fetched=None, text=None):
    return SimpleNamespace(url=url, published_at=published, text=text,
                           text_status=status, text_fetched_at=fetched)


def test_results_are_written_to_the_rows_and_an_older_page_date_kept():
    old = _item("https://news.example/old")
    recent = _item("https://news.example/recent")
    dates = {"https://news.example/old": NOW - timedelta(days=3),
             "https://news.example/recent": NOW - timedelta(hours=6)}

    def fetch(url, robots, slots, get, deadline=None):
        return nt.PageResult("ok", "x" * 500, dates[url])

    outcome = nt.ensure_texts([old, recent], now=NOW, fetch=fetch)
    assert outcome["ok"] == 2
    assert old.published_at == NOW - timedelta(days=3)
    assert recent.published_at == NOW
    assert (old.text_status, old.text_fetched_at) == ("ok", NOW)
    assert old.text == "x" * 500


def test_a_page_dated_long_before_its_feed_is_old_news():
    """More than NEWS_PAGE_DATE_MAX_SHIFT older: the row keeps its feed
    date (so the prune does not delete it while the feed still lists it,
    and it is not stored again as new) and is marked old news, which the
    lists leave out."""
    week_old = _item("https://news.example/week")
    ancient = _item("https://news.example/ancient")
    dates = {"https://news.example/week": NOW - timedelta(days=6),
             "https://news.example/ancient": datetime(2019, 5, 1)}

    def fetch(url, robots, slots, get, deadline=None):
        return nt.PageResult("ok", "x" * 500, dates[url])

    outcome = nt.ensure_texts([week_old, ancient], now=NOW, fetch=fetch)
    assert week_old.published_at == NOW - timedelta(days=6)
    assert getattr(week_old, "old_news", None) is None
    assert ancient.published_at == NOW and ancient.old_news is True
    assert outcome["old_news"] == 1


def test_one_attempt_per_article_per_day():
    tried = []

    def fetch(url, robots, slots, get, deadline=None):
        tried.append(url)
        return nt.PageResult("http_404")

    items = [
        _item("https://news.example/recent-fail", status="http_404",
              fetched=NOW - timedelta(hours=2)),
        _item("https://news.example/old-fail", status="http_404",
              fetched=NOW - timedelta(hours=25)),
        _item("https://news.example/feed", status="feed", text="abstract"),
        _item("https://news.example/have", status="ok", text="text"),
        _item("https://news.example/new"),
    ]
    outcome = nt.ensure_texts(items, now=NOW, fetch=fetch)
    assert sorted(tried) == ["https://news.example/new",
                             "https://news.example/old-fail"]
    assert outcome["cached"] == 2 and outcome["skipped"] == 1


def test_the_time_limit_leaves_the_rest_with_their_description():
    release = threading.Event()

    def fetch(url, robots, slots, get, deadline=None):
        if url.endswith("/slow"):
            release.wait(5)
            return nt.PageResult("ok", "late " * 200)
        return nt.PageResult("ok", "fast " * 200)

    slow = _item("https://news.example/slow")
    queued = _item("https://other.example/queued")
    fast = _item("https://news.example/fast")
    try:
        # One worker: the slow page holds it past the limit, the next one
        # never starts.
        outcome = nt.ensure_texts([fast, slow, queued], now=NOW, fetch=fetch,
                                  deadline=0.3, pool=1)
    finally:
        release.set()
    assert fast.text_status == "ok"
    assert (slow.text_status, slow.text) == ("timeout", None)
    assert (queued.text_status, queued.text_fetched_at) == (None, None)
    assert outcome["timeout"] == 1 and outcome["not_started"] == 1


# ── A server that drips: the fetch still ends by its deadline ──────────

class _DripServer:
    """A local HTTP server (127.0.0.1) that answers every request slowly:
    a byte every 0.1 s, forever, either in the body after prompt headers
    ("body") or in the headers themselves ("headers"). Each read gets data
    well within any read timeout, so only a total deadline ends it."""

    def __init__(self, mode):
        self.mode = mode
        self.sent = 0
        self.stop = threading.Event()
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.server.settimeout(0.2)
        self.port = self.server.getsockname()[1]
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while not self.stop.is_set():
            try:
                conn, _ = self.server.accept()
            except OSError:
                continue
            threading.Thread(target=self._drip, args=(conn,),
                             daemon=True).start()

    def _drip(self, conn):
        try:
            conn.recv(65536)
            if self.mode == "body":
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html"
                             b"\r\n\r\n<html><body><p>")
            else:
                conn.sendall(b"HTTP/1.1 200 OK\r\n")
            while not self.stop.is_set():
                conn.sendall(b"a" if self.mode == "body" else b"X-Drip: a\r\n")
                self.sent += 1
                time.sleep(0.1)
        except OSError:
            pass
        finally:
            conn.close()

    def close(self):
        self.stop.set()
        self.server.close()


class _AllowAll:
    def allows(self, url, checked, deadline=None):
        return True


@pytest.mark.parametrize("mode", ["body", "headers"])
def test_a_slow_drip_ends_at_the_deadline(mode):
    """The real request path against a server that never finishes: the
    read timeout never fires (a byte comes every 0.1 s), and the fetch
    still ends by its deadline, its connection shut down."""
    server = _DripServer(mode)
    port = server.port
    checked = ("http", "drip.test", port, f"drip.test:{port}", "127.0.0.1")
    try:
        started = time.monotonic()
        result = nt.fetch_article(
            f"http://drip.test:{port}/a", _AllowAll(), nt.HostSlots(),
            deadline=started + 1.0, check=lambda url: checked)
    finally:
        server.close()
    assert result.status == "timeout"
    # Ten bytes at most fit into the second, on a slow machine fewer; the
    # connection ends soon after it.
    assert server.sent <= 20


def test_a_fetch_past_its_deadline_does_not_start():
    web = Web({"https://news.example/a": Resp(200, ARTICLE)})
    result = nt.fetch_article("https://news.example/a",
                              nt.RobotsCache(get=web.get), nt.HostSlots(),
                              get=web.get, deadline=time.monotonic() - 1)
    assert result.status == "timeout" and web.requests == []


def test_every_glean_shares_one_bounded_pool():
    assert nt._executor(nt.NEWS_TEXT_POOL) is nt._executor(nt.NEWS_TEXT_POOL)
    assert nt._executor(nt.NEWS_TEXT_POOL)._max_workers == nt.NEWS_TEXT_POOL
