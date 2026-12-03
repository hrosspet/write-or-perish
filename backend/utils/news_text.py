"""Article text for the news glean's second step (NEWS_GLEAN_V1,
NEWS_GLEAN_STEPS = 2; experimental).

The first step shortlists the day's articles from their titles and the
feeds' descriptions; for the shortlist, this module reads each article's
own page once and keeps its text on the shared NewsItem row (a cache: a
second user's glean reads it from there). The text is only ever model
input for that second step. It is never copied into a user's row and
never shown as a copy of the article: a pick's card keeps the title, the
outlet, the feed's description and the link, and a later turn gets the
pick back by the same (news_glean.render_news_reply_for_model).

How a page is read, all of it required:

- Loore says who it is (USER_AGENT, no browser disguise), sends no
  cookies, and reads no mirror and no paywall workaround: only the URL
  the feed gave, and the redirects that URL answers with.
- robots.txt is obeyed, per host, cached for the run (RobotsCache): a
  disallowed path, a robots.txt that answers 401/403, or one that cannot
  be read (5xx, timeout, connection refused) means the page is not
  fetched; a robots.txt that does not exist (404 and other 4xx) allows.
- Only http and https, only ports 80 and 443, no user names in URLs. The
  host is resolved first and every address it resolves to must be a
  public one: private, loopback, link-local, multicast, reserved and
  unspecified addresses are refused, IPv4 and IPv6 (an IPv4-mapped IPv6
  address is judged as its IPv4 address). The request is then sent to
  the address that was checked (PinnedAdapter: TLS still checks the
  certificate against the host name), so a second DNS answer cannot send
  it elsewhere. Redirects are followed by hand, at most
  NEWS_TEXT_MAX_REDIRECTS, and each hop is checked again the same way,
  robots.txt included.
- NEWS_TEXT_TIMEOUT_SECONDS per request, the body streamed and refused
  past NEWS_TEXT_MAX_BYTES, and only a text/html answer is read.
- At most NEWS_TEXT_PER_HOST requests to one host at a time, one pool of
  NEWS_TEXT_POOL workers per process shared by every glean, and one
  deadline per glean, NEWS_TEXT_DEADLINE_SECONDS from its start, which
  every fetch of it keeps: robots.txt, each redirect hop and each read
  wait at most the time left (and at most NEWS_TEXT_TIMEOUT_SECONDS), and
  a watchdog shuts the fetch's connections down when the deadline passes,
  so a server that sends a byte now and then cannot hold a worker. An
  article not read by then goes into the second step with its
  description only.
- One attempt per article per day (NewsItem.text_fetched_at).

Extraction reads the page in one pass as the standard library's
html.parser parses it, building no tree (bounded in size, tags, tag
length, depth, nodes and time, the parse included): the <article> with
the most paragraph text,
else <main>, else the parent holding the most <p> text; script, style,
nav, aside, footer and forms left out; whitespace collapsed. Under
NEWS_TEXT_MIN_CHARS is a failure ('too_short'), and the description
stays. When the page states a published date (its metadata, else a
<time> inside the chosen article) at least a day older than the feed's,
the page's date is kept; more than NEWS_PAGE_DATE_MAX_SHIFT older, the
article is old news republished: it keeps its feed date and is marked
old_news, which leaves it out of every list.
"""
import ipaddress
import logging
import re
import socket
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Optional
from urllib import robotparser
from urllib.parse import urljoin, urlsplit, urlunsplit

log = logging.getLogger(__name__)

# ── Heuristics and limits (each named in the PR) ───────────────────────
USER_AGENT = "LooreNewsReader/0.1 (+https://loore.org)"
# The token robots.txt rules are matched against.
ROBOTS_AGENT = "LooreNewsReader"
NEWS_TEXT_TIMEOUT_SECONDS = 10
NEWS_TEXT_MAX_BYTES = 2 * 1024 * 1024
NEWS_ROBOTS_MAX_BYTES = 512 * 1024
NEWS_TEXT_MAX_REDIRECTS = 3
# Less extracted text than this is a menu or a teaser, not the article.
NEWS_TEXT_MIN_CHARS = 400
# The most of an article's text kept and shown to the model.
NEWS_TEXT_CHARS = 6000
NEWS_TEXT_POOL = 8
NEWS_TEXT_PER_HOST = 2
# The whole fetch for one glean waits at most this long (the user waits
# for the glean): about a minute and a quarter.
NEWS_TEXT_DEADLINE_SECONDS = 75
# A failed page is tried again after this long, not sooner.
NEWS_TEXT_RETRY_AFTER = timedelta(days=1)
# A page date this much older than the feed's replaces it.
NEWS_PAGE_DATE_OLDER_BY = timedelta(days=1)
# The most a page date may move an article back. Older than that, it is
# old news: kept at its feed date and marked, never listed (NewsItem.old_news).
NEWS_PAGE_DATE_MAX_SHIFT = timedelta(days=7)

ALLOWED_PORTS = (80, 443)
REDIRECT_CODES = (301, 302, 303, 307, 308)
# Statuses that need no fetch: text already read, or text from the feed.
HAVE_TEXT = ("ok", "feed")

_SPACE_RE = re.compile(r"\s+")


class Blocked(Exception):
    """A URL Loore does not request (scheme, port, credentials, or an
    address that is not public). Its text is a short label."""


class TooLarge(Exception):
    pass


class DeadlineExceeded(Exception):
    """The glean's deadline for reading pages has passed."""


def _time_left(deadline):
    """Seconds until *deadline* (a time.monotonic() value), or None
    without one. Raises DeadlineExceeded when it has passed."""
    if deadline is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        raise DeadlineExceeded()
    return left


def _request_timeout(deadline):
    """A request's connect and read timeout: NEWS_TEXT_TIMEOUT_SECONDS, or
    the time left before *deadline* when that is shorter."""
    left = _time_left(deadline)
    if left is None:
        return NEWS_TEXT_TIMEOUT_SECONDS
    return min(NEWS_TEXT_TIMEOUT_SECONDS, left)


# The connections the current thread's fetch opened (a duplicate of each
# socket, which can shut the connection down from the watchdog's thread:
# shutdown acts on the connection, whichever descriptor names it).
_watched = threading.local()


def _register_connection(sock):
    holder = getattr(_watched, "sockets", None)
    if holder is None:
        return
    try:
        holder.append(sock.dup())
    except OSError:
        pass


class _Watchdog:
    """For one fetch: the connections it opens are recorded, and when
    *deadline* passes they are shut down, which ends any read blocked on
    them at once (a slow-drip server included). Closes its duplicates on
    exit."""

    def __init__(self, deadline):
        self.deadline = deadline
        self.sockets = []
        self.timer = None
        self.fired = False

    def __enter__(self):
        _watched.sockets = self.sockets
        if self.deadline is not None:
            left = max(0.0, self.deadline - time.monotonic())
            self.timer = threading.Timer(left, self._fire)
            self.timer.daemon = True
            self.timer.start()
        return self

    def _fire(self):
        self.fired = True
        for sock in list(self.sockets):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def __exit__(self, *exc):
        if self.timer is not None:
            self.timer.cancel()
        _watched.sockets = None
        for sock in self.sockets:
            try:
                sock.close()
            except OSError:
                pass
        return False


@dataclass
class PageResult:
    status: str
    text: Optional[str] = None
    page_date: Optional[datetime] = None


# ── Where a request may go ─────────────────────────────────────────────

def _address_is_public(address):
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_multicast or ip.is_reserved or ip.is_unspecified
                or not ip.is_global)


def resolve_public(host, port):
    """The addresses *host* resolves to, when every one of them is public;
    raises Blocked otherwise (or when it does not resolve)."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise Blocked("unresolved") from e
    addresses = sorted({info[4][0] for info in infos})
    if not addresses:
        raise Blocked("unresolved")
    for address in addresses:
        try:
            public = _address_is_public(address)
        except ValueError as e:
            raise Blocked("address") from e
        if not public:
            raise Blocked("address")
    return addresses


def check_url(url):
    """(scheme, host, port, netloc, address) for a URL Loore may request:
    http or https, port 80 or 443, no user name, a host whose every
    address is public. Raises Blocked."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as e:
        raise Blocked("url") from e
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise Blocked("scheme")
    if parts.username or parts.password:
        raise Blocked("credentials")
    host = parts.hostname
    if not host:
        raise Blocked("url")
    port = port or (443 if scheme == "https" else 80)
    if port not in ALLOWED_PORTS:
        raise Blocked("port")
    addresses = resolve_public(host, port)
    netloc = host if (parts.port is None) else f"{host}:{port}"
    if ":" in host:
        netloc = f"[{host}]" if parts.port is None else f"[{host}]:{port}"
    return scheme, host, port, netloc, addresses[0]


# ── One request, to the checked address ───────────────────────────────

def _watched_pools():
    """urllib3 connection pools whose connections record their socket for
    the current fetch's watchdog as soon as it is opened (before the TLS
    handshake)."""
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    class WatchedHTTPConnection(HTTPConnection):
        def _new_conn(self):
            sock = super()._new_conn()
            _register_connection(sock)
            return sock

    class WatchedHTTPSConnection(HTTPSConnection):
        def _new_conn(self):
            sock = super()._new_conn()
            _register_connection(sock)
            return sock

    class WatchedHTTPPool(HTTPConnectionPool):
        ConnectionCls = WatchedHTTPConnection

    class WatchedHTTPSPool(HTTPSConnectionPool):
        ConnectionCls = WatchedHTTPSConnection

    return WatchedHTTPPool, WatchedHTTPSPool


def _pinned_adapter(host):
    """A requests adapter whose TLS handshake names *host* (SNI) and checks
    the certificate against it while the connection goes to the URL's
    address: the request is sent to the address that was checked."""
    from requests.adapters import HTTPAdapter
    http_pool, https_pool = _watched_pools()

    class PinnedAdapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            # Every connection is recorded for the fetch's watchdog.
            self.poolmanager.pool_classes_by_scheme = {
                "http": http_pool, "https": https_pool}

        def build_connection_pool_key_attributes(self, request, verify,
                                                 cert=None):
            host_params, pool_kwargs = (
                super().build_connection_pool_key_attributes(
                    request, verify, cert))
            if host_params.get("scheme") == "https":
                pool_kwargs["server_hostname"] = host
                pool_kwargs["assert_hostname"] = host
            return host_params, pool_kwargs

    return PinnedAdapter(max_retries=0)


def pinned_get(url, checked, accept, deadline=None):
    """GET *url* at the address *checked* (check_url's answer): no
    redirects followed, no cookies, no proxy from the environment, the
    honest User-Agent, connect and read timeouts of at most the time left
    before *deadline*. Returns the streamed response."""
    import requests
    scheme, host, port, netloc, address = checked
    parts = urlsplit(url)
    target_host = f"[{address}]" if ":" in address else address
    if parts.port is not None:
        target_host = f"{target_host}:{port}"
    target = urlunsplit((scheme, target_host, parts.path or "/",
                         parts.query, ""))
    timeout = _request_timeout(deadline)
    session = requests.Session()
    session.trust_env = False
    adapter = _pinned_adapter(host)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    try:
        resp = session.get(
            target, headers={"User-Agent": USER_AGENT, "Host": netloc,
                             "Accept": accept,
                             "Accept-Language": "en;q=1, *;q=0.5"},
            timeout=timeout, stream=True, allow_redirects=False)
    except Exception:
        session.close()
        raise
    # Closed with the response (close_response): the body is streamed.
    resp.loore_session = session
    return resp


def close_response(resp):
    resp.close()
    session = getattr(resp, "loore_session", None)
    if session is not None:
        session.close()


def read_capped(resp, limit, deadline=None):
    """The body, refused past *limit* bytes or once *deadline* has passed
    (checked between chunks; the fetch's watchdog ends a read blocked
    inside one)."""
    declared = resp.headers.get("Content-Length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise TooLarge()
    chunks, size = [], 0
    for chunk in resp.iter_content(chunk_size=16384):
        _time_left(deadline)
        size += len(chunk)
        if size > limit:
            raise TooLarge()
        chunks.append(chunk)
    _time_left(deadline)
    return b"".join(chunks)


# ── robots.txt ─────────────────────────────────────────────────────────

class RobotsCache:
    """robots.txt per scheme and host, for one run. *get* is the request
    function (pinned_get; tests pass their own)."""

    def __init__(self, get=None):
        self._get = get or pinned_get
        self._lock = threading.Lock()
        self._host_locks = {}
        self._rules = {}

    def allows(self, url, checked, deadline=None):
        scheme, host, port, netloc, _address = checked
        key = f"{scheme}://{netloc}"
        with self._lock:
            host_lock = self._host_locks.setdefault(key, threading.Lock())
        with host_lock:
            if key not in self._rules:
                self._rules[key] = self._load(key, checked, deadline)
        rules = self._rules[key]
        if rules is None:  # unreadable or forbidden: no fetch
            return False
        return rules.can_fetch(ROBOTS_AGENT, url)

    def _load(self, base, checked, deadline=None):
        """A RobotFileParser for *base*, or None when the page may not be
        fetched (robots.txt answered 401/403, 5xx, or could not be read).
        Follows its redirects as a page's are followed, each hop checked."""
        url = base + "/robots.txt"
        try:
            for _hop in range(NEWS_TEXT_MAX_REDIRECTS + 1):
                resp = self._get(url, checked, "text/plain, */*;q=0.1",
                                 deadline=deadline)
                try:
                    if resp.status_code in REDIRECT_CODES:
                        location = resp.headers.get("Location")
                        if not location:
                            return None
                        url = urljoin(url, location)
                        checked = check_url(url)
                        continue
                    status = resp.status_code
                    if status in (401, 403) or status >= 500:
                        return None
                    rules = robotparser.RobotFileParser()
                    if status >= 400:
                        rules.parse([])  # no robots.txt: everything allowed
                        return rules
                    body = read_capped(resp, NEWS_ROBOTS_MAX_BYTES,
                                       deadline)
                    rules.parse(body.decode("utf-8", "replace").splitlines())
                    return rules
                finally:
                    close_response(resp)
            return None
        except Exception as e:  # noqa: BLE001 - unreadable: no fetch
            log.info("robots.txt of %s unreadable (%s)", base,
                     type(e).__name__)
            return None


# ── Extraction ─────────────────────────────────────────────────────────

_DROP = frozenset(("script", "style", "nav", "aside", "footer", "form",
                   "noscript", "template", "svg", "iframe"))
# Extraction reads at most the first NEWS_EXTRACT_MAX_BYTES of a page and
# at most NEWS_EXTRACT_MAX_NODES tags and text nodes, once each, as the
# page is parsed (no tree is built), and stops after NEWS_EXTRACT_SECONDS,
# the parse included: an article's text is near its start.
NEWS_EXTRACT_MAX_BYTES = 1024 * 1024
# Before the parse the page is cut before its NEWS_EXTRACT_MAX_TAGS-th
# tag, and a start tag longer than NEWS_EXTRACT_MAX_TAG_BYTES keeps its
# name only. A news article's page has a few thousand tags, each well
# under a kilobyte.
NEWS_EXTRACT_MAX_TAGS = 15_000
NEWS_EXTRACT_MAX_TAG_BYTES = 4096
NEWS_EXTRACT_MAX_NODES = 50_000
# The page is read no deeper than this many open elements; a news page
# nests a few dozen.
NEWS_EXTRACT_MAX_DEPTH = 400
NEWS_EXTRACT_SECONDS = 1.0
# How often (in nodes) the reader looks at the clock, and how much text
# the parser is fed at a time.
_CLOCK_EVERY = 256
_FEED_CHARS = 32_768
# The most JSON-LD blocks read for a published date, and their size.
_LD_BLOCKS = 5
_LD_MAX_CHARS = 200_000
_DATE_META = ("article:published_time", "og:article:published_time",
              "og:published_time", "datePublished")


class ExtractionTooSlow(Exception):
    """Reading a page ran past NEWS_EXTRACT_SECONDS."""


def _clean(text):
    return _SPACE_RE.sub(" ", text or "").strip()


class _Block:
    """The text of one paragraph, or of a container's text outside
    paragraphs: its pieces kept up to NEWS_TEXT_CHARS, and its full
    length."""
    __slots__ = ("pieces", "kept", "length")

    def __init__(self):
        self.pieces, self.kept, self.length = [], 0, 0

    def add(self, text):
        self.length += len(text)
        if self.kept < NEWS_TEXT_CHARS:
            self.pieces.append(text)
            self.kept += len(text)

    def text(self):
        return _clean(" ".join(self.pieces))


def _ld_date(raw):
    """The first datePublished of one JSON-LD block, or None. A block that
    does not parse (or nests too deep to parse) is skipped."""
    import json as _json
    from backend.utils.news_feeds import parse_date
    if not raw or len(raw) > _LD_MAX_CHARS:
        return None
    try:
        data = _json.loads(raw)
    except (ValueError, RecursionError):
        return None
    todo, looked = [data], 0
    while todo and looked < 500:
        looked += 1
        node = todo.pop()
        if isinstance(node, dict):
            value = node.get("datePublished")
            if isinstance(value, str):
                found = parse_date(value)
                if found:
                    return found
            todo.extend(v for v in node.values()
                        if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            todo.extend(node[:100])
    return None


class _Stop(Exception):
    """The page is read no further (its node or depth limit)."""


class _El:
    """An open element: its name only."""
    __slots__ = ("name",)

    def __init__(self, name):
        self.name = name


# Elements that never hold anything (html.parser reports them as start
# tags; they are never open).
_VOID = frozenset((
    "area", "base", "br", "col", "embed", "hr", "img", "input", "keygen",
    "link", "menuitem", "meta", "param", "source", "track", "wbr",
    "basefont", "bgsound", "command", "frame", "image", "isindex", "nextid",
    "spacer"))


class _Reader(HTMLParser):
    """One pass over a page as it is parsed: no tree is built. It keeps the
    open elements (at most NEWS_EXTRACT_MAX_DEPTH), the outer <p>
    paragraphs with their article, main and parent element, each outer
    article's and main's text outside paragraphs, the outer articles and
    mains in page order, the first <time datetime> inside each, the date
    meta tags and up to _LD_BLOCKS JSON-LD blocks. Text inside dropped
    elements (_DROP) is skipped. An end tag closes the nearest open element
    of its name and those inside it, and is ignored when none is open; a
    <p> closes an open <p>, as a browser does. It counts every event and
    looks at the clock every _CLOCK_EVERY of them."""

    def __init__(self, started, seconds):
        super().__init__(convert_charrefs=True)
        self.started, self.seconds = started, seconds
        self.root = _El("[document]")
        self.stack = []          # (element, para, article, main, dropped)
        self.open = {}           # name -> how many are open
        self.paragraphs, self.loose, self.times = [], {}, {}
        self.articles, self.mains = [], []
        self.meta_dates, self.metas_seen = [], 0
        self.ld_blocks, self.ld_buffer, self.ld_size = [], None, 0
        self.pending = []        # the text node being read
        self.events = 0

    # The clock and the limits.
    def _tick(self):
        self.events += 1
        if self.events > NEWS_EXTRACT_MAX_NODES:
            raise _Stop()
        if (self.events % _CLOCK_EVERY == 0
                and time.monotonic() - self.started > self.seconds):
            raise ExtractionTooSlow()

    def _top(self):
        if self.stack:
            return self.stack[-1]
        return (self.root, None, None, None, False)

    # Text: one text node is everything between two tags.
    def handle_data(self, data):
        if self.ld_buffer is not None:
            if self.ld_size <= _LD_MAX_CHARS:
                self.ld_buffer.append(data)
                self.ld_size += len(data)
            return
        self.pending.append(data)

    def _flush(self):
        if not self.pending:
            return
        text = "".join(self.pending)
        self.pending = []
        self._tick()
        _el, para, article, main, dropped = self._top()
        if dropped or not text.strip():
            return
        if para is not None:
            para.add(text)
        elif article is not None or main is not None:
            container = article if article is not None else main
            self.loose.setdefault(id(container), _Block()).add(text)

    def handle_comment(self, data):
        self._flush()

    def handle_decl(self, decl):
        self._flush()

    def unknown_decl(self, data):
        self._flush()

    def handle_pi(self, data):
        self._flush()

    # Tags.
    def handle_starttag(self, tag, attrs):
        self._flush()
        self._tick()
        if tag == "meta":
            self._meta(attrs)
            return
        if tag in _VOID:
            return
        if tag == "p" and self.open.get("p"):
            self._close("p")
        parent, para, article, main, dropped = self._top()
        el = _El(tag)
        if tag == "script" and len(self.ld_blocks) < _LD_BLOCKS and any(
                k == "type" and (v or "").strip().lower()
                == "application/ld+json" for k, v in attrs):
            self.ld_buffer, self.ld_size = [], 0
        if not dropped:
            if tag in _DROP:
                dropped = True
            else:
                if tag == "time":
                    when = next((v for k, v in attrs if k == "datetime"),
                                None)
                    if when:
                        for container in (article, main):
                            if container is not None:
                                self.times.setdefault(id(container), when)
                if tag == "article" and article is None:
                    article = el
                    self.articles.append(el)
                elif tag == "main" and main is None:
                    main = el
                    self.mains.append(el)
                elif tag == "p" and para is None:
                    para = _Block()
                    self.paragraphs.append((para, article, main, parent))
        self.stack.append((el, para, article, main, dropped))
        self.open[tag] = self.open.get(tag, 0) + 1
        if len(self.stack) > NEWS_EXTRACT_MAX_DEPTH:
            raise _Stop()

    def handle_endtag(self, tag):
        self._flush()
        self._tick()
        if self.open.get(tag):
            self._close(tag)

    def _close(self, tag):
        while self.stack:
            el = self.stack.pop()[0]
            self.open[el.name] -= 1
            if el.name == "script" and self.ld_buffer is not None:
                self.ld_blocks.append("".join(self.ld_buffer))
                self.ld_buffer = None
            if el.name == tag:
                return

    def _meta(self, attrs):
        self.metas_seen += 1
        if self.metas_seen > 400:
            return
        values = dict(attrs)
        key = (values.get("property") or values.get("name")
               or values.get("itemprop"))
        if key in _DATE_META and values.get("content"):
            self.meta_dates.append(values["content"])

    def page_date(self):
        """The page's published date from its metadata: the article and
        Open Graph meta tags, itemprop datePublished, or JSON-LD
        datePublished."""
        from backend.utils.news_feeds import parse_date
        for value in self.meta_dates:
            found = parse_date(value)
            if found:
                return found
        for raw in self.ld_blocks:
            found = _ld_date(raw)
            if found:
                return found
        return None


_CHARSET_RE = re.compile(rb"""<meta[^>]{0,200}?charset\s*=\s*["']?([A-Za-z0-9._:-]{1,40})""",
                         re.IGNORECASE)


def _decode(html, encoding=None):
    """The page as text: by *encoding* (the response's charset), else a
    byte-order mark, else the charset its first 4 KB declare, else UTF-8;
    what does not decode is replaced."""
    import codecs
    for bom, name in ((codecs.BOM_UTF8, "utf-8-sig"),
                      (codecs.BOM_UTF16_LE, "utf-16"),
                      (codecs.BOM_UTF16_BE, "utf-16")):
        if html.startswith(bom):
            encoding = name
            break
    if not encoding:
        found = _CHARSET_RE.search(html[:4096])
        encoding = found.group(1).decode("ascii") if found else "utf-8"
    try:
        return html.decode(encoding, "replace")
    except LookupError:
        return html.decode("utf-8", "replace")


_NAME_RE = re.compile(rb"[A-Za-z][A-Za-z0-9:_-]*")
# The rest of a start tag after its name, to its closing ">": a ">" inside
# a quoted value does not end it (as the parser reads it). Possessive, so
# the match never backtracks.
_TAG_REST_RE = re.compile(
    rb"""[^>"']*+(?:(?:"[^"]*+"|'[^']*+')[^>"']*+)*+>""")


def _bounded(html):
    """At most NEWS_EXTRACT_MAX_BYTES of the page, cut before its
    NEWS_EXTRACT_MAX_TAGS-th tag, and a start tag longer than
    NEWS_EXTRACT_MAX_TAG_BYTES kept without its attributes. Comments and
    the insides of script and style are passed over whole, as the parser
    reads them. One pass, before the parse."""
    if isinstance(html, str):
        html = html.encode("utf-8", "replace")
    html = html[:NEWS_EXTRACT_MAX_BYTES]
    lower = html.lower()
    out, pos, tags, size = [], 0, 0, len(html)
    while pos < size:
        lt = html.find(b"<", pos)
        if lt < 0:
            break
        tags += 1
        if tags >= NEWS_EXTRACT_MAX_TAGS:
            out.append(html[pos:lt])
            return b"".join(out)
        if html.startswith(b"<!--", lt):
            end = html.find(b"-->", lt + 4)
            end = size if end < 0 else end + 3
            out.append(html[pos:end])
            pos = end
            continue
        name = _NAME_RE.match(html, lt + 1)
        if name is None:
            out.append(html[pos:lt + 1])
            pos = lt + 1
            continue
        rest = _TAG_REST_RE.match(html, name.end())
        if rest is None:
            # The page (as cut) ends inside this tag: nothing after it.
            out.append(html[pos:lt])
            return b"".join(out)
        gt = rest.end() - 1
        if gt - lt > NEWS_EXTRACT_MAX_TAG_BYTES:
            out.append(html[pos:lt])
            out.append(b"<" + name.group(0) + b">")
        else:
            out.append(html[pos:gt + 1])
        pos = gt + 1
        tag = lower[name.start():name.end()]
        if tag in (b"script", b"style"):
            close = lower.find(b"</" + tag, pos)
            end = size if close < 0 else close
            out.append(html[pos:end])
            pos = end
    out.append(html[pos:])
    return b"".join(out)


def _joined(blocks):
    out, size = [], 0
    for block in blocks:
        text = block.text()
        if text:
            out.append(text)
            size += len(text) + 2
            if size >= NEWS_TEXT_CHARS:
                break
    return "\n\n".join(out)


def _read(html, encoding, started, seconds):
    """The page read by _Reader, fed a piece at a time so the clock is
    looked at during the parse too. Raises ExtractionTooSlow."""
    reader = _Reader(started, seconds)
    text = _decode(_bounded(html), encoding)
    try:
        for at in range(0, len(text), _FEED_CHARS):
            if time.monotonic() - started > seconds:
                raise ExtractionTooSlow()
            reader.feed(text[at:at + _FEED_CHARS])
        reader.close()
        reader._flush()
    except _Stop:
        pass
    if time.monotonic() - started > seconds:
        raise ExtractionTooSlow()
    return reader


def extract(html, encoding=None, seconds=NEWS_EXTRACT_SECONDS):
    """(text, page_date) of an article page, read in one pass as it is
    parsed: the <article> with the most paragraph text, else the <main>,
    else the parent element holding the most <p> text; navigation,
    scripts, forms and the like left out, whitespace collapsed, paragraphs
    kept apart, at most NEWS_TEXT_CHARS. A paragraph or article inside
    another counts as part of the outer one. The page date comes from the
    page's metadata, else from the first <time datetime> inside the chosen
    article or main (never from navigation). Raises ExtractionTooSlow past
    *seconds*, the parse included."""
    from backend.utils.news_feeds import parse_date
    started = time.monotonic()
    reader = _read(html, encoding, started, seconds)
    page_date = reader.page_date()
    paragraphs, loose, times = reader.paragraphs, reader.loose, reader.times
    articles, mains = reader.articles, reader.mains

    def members(index, container):
        return [e[0] for e in paragraphs if e[index] is container]

    text, chosen = "", None
    for index, containers in ((1, articles), (2, mains)):
        if not containers:
            continue
        totals = {id(c): 0 for c in containers}
        for entry in paragraphs:
            if entry[index] is not None:
                totals[id(entry[index])] += entry[0].length
        chosen = max(containers, key=lambda c: totals[id(c)])
        text = _joined(members(index, chosen))
        if not text and id(chosen) in loose:
            text = loose[id(chosen)].text()
        if text:
            break
    if not text:
        chosen = None
        totals, parents = {}, {}
        for block, _a, _m, parent in paragraphs:
            if parent is None:
                continue
            totals[id(parent)] = totals.get(id(parent), 0) + block.length
            parents.setdefault(id(parent), []).append(block)
        if totals:
            text = _joined(parents[max(totals, key=totals.get)])
    if page_date is None and chosen is not None:
        page_date = parse_date(times.get(id(chosen)) or "")
    return text[:NEWS_TEXT_CHARS], page_date


# ── One article ────────────────────────────────────────────────────────

class HostSlots:
    """At most NEWS_TEXT_PER_HOST requests to one host at a time."""

    def __init__(self, per_host=NEWS_TEXT_PER_HOST):
        self._per_host = per_host
        self._lock = threading.Lock()
        self._slots = {}

    def slot(self, host):
        with self._lock:
            return self._slots.setdefault(
                host, threading.BoundedSemaphore(self._per_host))


def _failure_label(e):
    import requests
    if isinstance(e, Blocked):
        return f"blocked_{e}"[:32]
    if isinstance(e, TooLarge):
        return "too_large"
    if isinstance(e, ExtractionTooSlow):
        return "extract_slow"
    if isinstance(e, (requests.Timeout, DeadlineExceeded)):
        return "timeout"
    if isinstance(e, requests.exceptions.SSLError):
        return "tls"
    if isinstance(e, requests.ConnectionError):
        return "connect"
    return f"error_{type(e).__name__}"[:32]


def _answer(resp, current, deadline=None):
    """What one response says: ("redirect", next URL), ("fail", status),
    or ("page", (body, encoding)) for a 200 text/html body within the cap."""
    if resp.status_code in REDIRECT_CODES:
        location = resp.headers.get("Location")
        if not location:
            return "fail", "http_redirect"
        return "redirect", urljoin(current, location)
    if resp.status_code != 200:
        return "fail", f"http_{resp.status_code}"
    content_type = resp.headers.get("Content-Type") or ""
    if content_type.split(";")[0].strip().lower() != "text/html":
        return "fail", "not_html"
    body = read_capped(resp, NEWS_TEXT_MAX_BYTES, deadline)
    encoding = (getattr(resp, "encoding", None)
                if "charset" in content_type.lower() else None)
    return "page", (body, encoding)


def fetch_article(url, robots, slots, get=None, deadline=None, check=None):
    """Read one article's page by the rules in the module docstring, all
    of it (robots.txt, every hop, every read) by *deadline* (a
    time.monotonic() value): a watchdog shuts its connections down when it
    passes. *check* is check_url (tests pass their own). Returns a
    PageResult; never raises (a failure is its status)."""
    with _Watchdog(deadline) as watchdog:
        result = _fetch_article(url, robots, slots, get or pinned_get,
                                deadline, check or check_url)
    if watchdog.fired and result.status != "ok":
        return PageResult("timeout")
    return result


def _fetch_article(url, robots, slots, get, deadline, check):
    current = url
    try:
        for _hop in range(NEWS_TEXT_MAX_REDIRECTS + 1):
            _time_left(deadline)
            checked = check(current)
            if not robots.allows(current, checked, deadline):
                return PageResult("robots")
            with slots.slot(checked[1]):
                resp = get(current, checked,
                           "text/html, application/xhtml+xml;q=0.9",
                           deadline=deadline)
                try:
                    kind, value = _answer(resp, current, deadline)
                finally:
                    close_response(resp)
            if kind == "redirect":
                current = value
                continue
            if kind == "fail":
                return PageResult(value)
            text, page_date = extract(*value)
            if len(text) < NEWS_TEXT_MIN_CHARS:
                return PageResult("too_short", page_date=page_date)
            return PageResult("ok", text[:NEWS_TEXT_CHARS], page_date)
        return PageResult("too_many_redirects")
    except Exception as e:  # noqa: BLE001 - a failure is the result
        return PageResult(_failure_label(e))


# ── The shortlist ──────────────────────────────────────────────────────

def needs_fetch(item, now):
    """Whether *item*'s page is to be read now: no text yet, not a source
    whose text comes from its feed, and not tried in the last day."""
    if item.text_status in HAVE_TEXT:
        return False
    if item.text_fetched_at is not None and (
            now - item.text_fetched_at < NEWS_TEXT_RETRY_AFTER):
        return False
    return True


_executors = {}
_executors_lock = threading.Lock()


def _executor(size):
    """The process's pool of *size* fetch workers, shared by every glean:
    leftover work never grows past it (each fetch also ends by its own
    deadline). One per size: NEWS_TEXT_POOL outside the tests."""
    with _executors_lock:
        found = _executors.get(size)
        if found is None:
            found = _executors[size] = ThreadPoolExecutor(
                max_workers=max(1, size), thread_name_prefix="news-text")
        return found


def ensure_texts(items, now=None, deadline=NEWS_TEXT_DEADLINE_SECONDS,
                 fetch=None, get=None, pool=NEWS_TEXT_POOL,
                 per_host=NEWS_TEXT_PER_HOST):
    """Read the pages of *items* (NewsItem rows) that need it, in parallel,
    and write what was read to the rows (text, text_status,
    text_fetched_at, and an older page date): the caller commits. Waits
    at most *deadline* seconds; an article still being read then is
    marked 'timeout' and goes on with its description, one not started is
    left for the next glean. Only this thread touches the database: the
    workers read pages and return results. Returns a Counter of the
    outcome per article ('cached' for one that had its text already)."""
    now = now or datetime.utcnow()
    fetch = fetch or fetch_article
    outcome = Counter()
    todo = []
    for item in items:
        if item.text_status in HAVE_TEXT and item.text:
            outcome["cached"] += 1
        elif needs_fetch(item, now):
            todo.append(item)
        else:
            outcome["skipped"] += 1
    if not todo:
        return outcome
    robots = RobotsCache(get=get)
    slots = HostSlots(per_host)
    ends_at = time.monotonic() + deadline
    executor = _executor(pool)
    futures = {executor.submit(fetch, item.url, robots, slots, get, ends_at):
               item for item in todo}
    done, pending = wait(futures, timeout=deadline)
    for future in done:
        _apply(futures[future], future.result(), now, outcome)
    for future in pending:
        item = futures[future]
        if future.cancel():
            outcome["not_started"] += 1
            continue
        # Still running: its watchdog ends it in a moment.
        item.text_status = "timeout"
        item.text_fetched_at = now
        outcome["timeout"] += 1
    log.info("News texts: %s", dict(outcome))
    return outcome


def _apply(item, result, now, outcome):
    item.text_fetched_at = now
    item.text_status = result.status[:32]
    if result.status == "ok":
        item.text = result.text
    older_by = (item.published_at - result.page_date
                if result.page_date is not None
                and item.published_at is not None else None)
    if older_by is not None and older_by >= NEWS_PAGE_DATE_OLDER_BY:
        if older_by <= NEWS_PAGE_DATE_MAX_SHIFT:
            item.published_at = result.page_date
        else:
            # Old news republished: the row keeps its feed date (so it is
            # neither deleted early nor stored again as new) and is left
            # out of every list.
            item.old_news = True
            outcome["old_news"] += 1
    outcome[result.status] += 1
