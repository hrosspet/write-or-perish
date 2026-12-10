"""The news collector (NEWS_GLEAN_V1, experimental).

Every NEWS_FETCH_INTERVAL the beat job (tasks/news.fetch_news_feeds), or
`flask news-fetch` by hand, reads each feed in backend/news_feeds.py and
stores its new articles as NewsItem rows, shared by every user: the
title, the link and the feed's own short description. Article pages are
never downloaded. A news glean then lists the last day of them in its
prompt (utils/news_glean.py).

Feeds are other people's XML, read without trusting them:

- one GET per feed, with a timeout, a generic User-Agent, and a
  conditional request (ETag / Last-Modified kept in NewsFeedState);
- the body is read up to NEWS_MAX_BYTES and refused past it;
- a document holding a DOCTYPE or an ENTITY declaration is refused before
  it is parsed (no entity expansion, no external entities); the rest is
  parsed by the standard library's ElementTree: RSS 2.0, RSS 1.0 (RDF)
  and Atom;
- titles and descriptions are text: their HTML is stripped and the
  description cut to NEWS_SUMMARY_CHARS;
- every feed runs in its own try: one broken feed is recorded on its
  state row and the run goes on.

An article is stored once, by the sha256 of its canonical URL (the web
clip's key, utils/web_clip), and not at all when another feed stored an
article with the same normalised title in the last
NEWS_DUPLICATE_WINDOW (the same wire story under two outlets). Articles
older than NEWS_RETENTION are deleted in the same run.
"""
import email.utils
import hashlib
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

# ── Heuristics (each named in the PR) ──────────────────────────────────
# How often the beat job runs (celery_app's beat entry says the same).
NEWS_FETCH_INTERVAL = timedelta(minutes=30)
# One feed's request: connect and read timeout, seconds.
NEWS_FETCH_TIMEOUT_SECONDS = 15
# The largest feed document read; a bigger one is refused. Ordinary
# feeds are 20-500 KB.
NEWS_MAX_BYTES = 2 * 1024 * 1024
# A feed may set its own "max_bytes" in backend/news_feeds.py (LessWrong:
# 8 MB, whole forum posts); every other feed keeps this limit.
# The feed's description is cut here (a word boundary, then "…").
NEWS_SUMMARY_CHARS = 600
# A description longer than this (characters of raw markup) is cut here
# before its markup is stripped. Stripping builds a tree of the whole
# markup, about 60 times its size in memory, and only NEWS_TEXT_CHARS
# (6000) characters of text are kept afterwards; 200,000 characters of
# markup hold several times that much text even when it is dense in tags.
NEWS_RAW_SUMMARY_CHARS = 200_000
# A title is cut here (the column holds 512).
NEWS_TITLE_CHARS = 300
# A description of fewer words is a link label ("Comments", "Read more"),
# not a summary, and is dropped.
NEWS_MIN_SUMMARY_WORDS = 3
# At most this many articles are taken from one feed per run, newest
# first: a feed that lists its whole archive does not flood the table.
NEWS_MAX_ITEMS_PER_FEED = 100
# Two articles from different feeds with the same normalised title within
# this window are one story: the second is not stored.
NEWS_DUPLICATE_WINDOW = timedelta(hours=48)
# Articles are kept this long after they were published.
NEWS_RETENTION = timedelta(days=14)
# A date further ahead than this is a feed's mistake: the fetch time is
# used instead.
NEWS_FUTURE_SKEW = timedelta(hours=1)

# The collector's run lock: one run at a time (beat and `flask
# news-fetch`). Heuristic TTL: a run takes about a minute (40 GETs, most
# answered 304); 15 minutes is far above that, and a run that dies frees
# the lock before the next beat run, 30 minutes on.
NEWS_COLLECT_LOCK_KEY = "loore:news_feeds:collect"
NEWS_COLLECT_LOCK_TTL = 15 * 60

USER_AGENT = "Loore news reader"
ACCEPT = ("application/rss+xml, application/atom+xml, application/xml;q=0.9, "
          "text/xml;q=0.8, */*;q=0.1")

ATOM = "{http://www.w3.org/2005/Atom}"
RSS1 = "{http://purl.org/rss/1.0/}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
DC = "{http://purl.org/dc/elements/1.1/}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"

_DECLARATION_RE = re.compile(rb"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


class FeedRefused(Exception):
    """A feed document Loore does not read: too large, a DOCTYPE or ENTITY
    declaration, not XML, or not a feed. The message is a short label,
    never the document."""


# ── Text ───────────────────────────────────────────────────────────────

def strip_html(text):
    """*text* (a feed's title or description: HTML, escaped or not) as
    plain text on one line."""
    if not text:
        return ""
    if "<" in text or "&" in text:
        from bs4 import BeautifulSoup
        import warnings
        with warnings.catch_warnings():
            # A title that merely looks like a file name or a URL makes
            # BeautifulSoup warn; it is still text.
            warnings.simplefilter("ignore")
            text = BeautifulSoup(text, "html.parser").get_text(" ")
    return _SPACE_RE.sub(" ", text).strip()


def cut(text, limit):
    """*text* cut to at most *limit* characters at a word boundary, with
    "…" when anything was cut."""
    if len(text) <= limit:
        return text
    head = text[:limit - 1]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:.-") + "…"


def title_key(title):
    """The normalised title the duplicate check compares: its words,
    lowercased, single-spaced."""
    return " ".join(w.lower() for w in _WORD_RE.findall(title or ""))[:512]


def canonical_article_url(link):
    """(canonical URL, external id) for an article link, or None for a
    link that is not http(s), cannot be read (a port out of range, which
    the canonicaliser raises on) or is longer than the column holds: that
    article is skipped, the rest of its feed is stored."""
    from backend.utils.web_clip import canonical_url
    link = (link or "").strip()
    if not link:
        return None
    try:
        parts = urlsplit(link)
        if (parts.scheme.lower() not in ("http", "https")
                or not parts.hostname):
            return None
        canon = canonical_url(link)
    except ValueError:
        return None
    if len(canon) > 512:
        return None
    return canon, hashlib.sha256(canon.encode("utf-8")).hexdigest()


# ── Dates ──────────────────────────────────────────────────────────────

def _to_utc(dt, utc_offset_hours=0):
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=utc_offset_hours)))
    return dt.astimezone(timezone.utc).replace(tzinfo=None)


def parse_date(text, utc_offset_hours=0):
    """A feed date as naive UTC, or None. RFC 822 (RSS's pubDate) and ISO
    8601 (Atom, dc:date); a date with no zone is read at the feed's
    *utc_offset_hours* (0 unless the feed list says otherwise)."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt is not None:
            return _to_utc(dt, utc_offset_hours)
    except (TypeError, ValueError, IndexError):
        pass
    iso = text.replace("Z", "+00:00").replace("z", "+00:00")
    if " " in iso and "T" not in iso:
        iso = iso.replace(" ", "T", 1)
    try:
        return _to_utc(datetime.fromisoformat(iso), utc_offset_hours)
    except ValueError:
        return None


# ── Parsing ────────────────────────────────────────────────────────────

def _text(el):
    """An element's whole text (an Atom xhtml body's children included)."""
    if el is None:
        return ""
    return "".join(el.itertext())


def _first(parent, *tags):
    for tag in tags:
        el = parent.find(tag)
        if el is not None and _text(el).strip():
            return el
    return None


def _rss_item(item, ns=""):
    link = _text(item.find(f"{ns}link")).strip()
    if not link:
        guid = item.find("guid")
        if guid is not None and (guid.get("isPermaLink") or "true") != "false":
            link = _text(guid).strip()
    description = _first(item, f"{ns}description", f"{CONTENT}encoded")
    author = _first(item, "author", f"{DC}creator")
    date = _first(item, "pubDate", f"{DC}date")
    return {
        "title": _text(item.find(f"{ns}title")),
        "link": link,
        "summary": _text(description),
        "author": _text(author),
        "date": _text(date),
    }


def _atom_link(entry):
    fallback = None
    for link in entry.findall(f"{ATOM}link"):
        href = (link.get("href") or "").strip()
        if not href:
            continue
        rel = link.get("rel") or "alternate"
        if rel == "alternate":
            return href
        if fallback is None and rel not in ("self", "edit", "replies",
                                            "enclosure"):
            fallback = href
    return fallback or ""


def _atom_entry(entry):
    author = entry.find(f"{ATOM}author")
    date = _first(entry, f"{ATOM}published", f"{ATOM}updated")
    return {
        "title": _text(entry.find(f"{ATOM}title")),
        "link": _atom_link(entry),
        "summary": _text(_first(entry, f"{ATOM}summary", f"{ATOM}content")),
        "author": _text(author.find(f"{ATOM}name")) if author is not None
        else "",
        "date": _text(date),
    }


def _refuse_declarations(body):
    """Raise FeedRefused when *body* declares a DOCTYPE or an entity, in
    whatever encoding it is written: a pass of the expat parser that only
    watches for those declarations, before ElementTree builds anything.
    The byte check in parse_feed catches the usual spelling first; this
    one also sees a UTF-16 document, whose bytes the check cannot match.
    (The project adds no XML package for this, so the stdlib parser is
    used with every DTD refused, which is what defusedxml's forbid_dtd
    does.)"""
    import xml.parsers.expat

    def refuse(*_args):
        raise FeedRefused("DOCTYPE or ENTITY declaration")

    parser = xml.parsers.expat.ParserCreate()
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    try:
        parser.Parse(body, True)
    except xml.parsers.expat.ExpatError as e:
        raise FeedRefused("not XML") from e


def parse_feed(body, max_bytes=None):
    """The articles of a feed document (bytes), in the feed's order, as
    dicts of raw text: title, link, summary, author, date. Raises
    FeedRefused for a document Loore does not read (see the module
    docstring)."""
    if len(body) > (max_bytes or NEWS_MAX_BYTES):
        raise FeedRefused("too large")
    if _DECLARATION_RE.search(body):
        raise FeedRefused("DOCTYPE or ENTITY declaration")
    _refuse_declarations(body)
    try:
        root = ET.fromstring(body)
    except ET.ParseError as e:
        raise FeedRefused("not XML") from e
    tag = root.tag
    if tag == "rss" or tag.endswith("}rss"):
        channel = root.find("channel")
        items = channel.findall("item") if channel is not None else []
        return [_rss_item(i) for i in items]
    if tag == f"{ATOM}feed":
        return [_atom_entry(e) for e in root.findall(f"{ATOM}entry")]
    if tag == f"{RDF}RDF":
        return [_rss_item(i, RSS1) for i in root.findall(f"{RSS1}item")]
    raise FeedRefused("not a feed")


def clean_article(raw, feed, now):
    """A parsed article as the NewsItem it becomes (a dict), or None when
    it has no usable title or link. Text stripped and cut; the date as
    naive UTC, the fetch time when the feed gave none or one too far
    ahead."""
    title = cut(strip_html(raw.get("title")), NEWS_TITLE_CHARS)
    url = canonical_article_url(raw.get("link"))
    if not title or url is None:
        return None
    published = parse_date(raw.get("date"), feed.get("utc_offset_hours", 0))
    if published is None or published > now + NEWS_FUTURE_SKEW:
        published = now
    full = strip_html((raw.get("summary") or "")[:NEWS_RAW_SUMMARY_CHARS])
    summary = cut(full, NEWS_SUMMARY_CHARS)
    if summary and (title_key(summary) == title_key(title)
                    or len(summary.split()) < NEWS_MIN_SUMMARY_WORDS):
        # A description that only repeats the title, or a link label
        # (Hacker News's "Comments"): no summary.
        summary = ""
    article = {
        "title": title,
        "title_key": title_key(title),
        "url": url[0],
        "external_id": url[1],
        "summary": summary or None,
        "author": cut(strip_html(raw.get("author")), 256) or None,
        "published_at": published,
        "lang": feed.get("lang", "en"),
    }
    if feed.get("text_from_feed"):
        # A source whose feed carries the text itself (an abstract, a
        # forum post): that is the article's text for the news glean's
        # second step, and its page is never fetched (news_text).
        from backend.utils.news_text import NEWS_TEXT_CHARS
        article["text"] = full[:NEWS_TEXT_CHARS] or None
        article["text_status"] = "feed"
    return article


# ── Fetching ───────────────────────────────────────────────────────────

def fetch_feed(url, etag=None, last_modified=None, get=None,
               max_bytes=None):
    """GET one feed. Returns (status, body, etag, last_modified): status
    "not_modified" (304, body None) or "ok". Raises for an HTTP error, a
    timeout, or a body over max_bytes (NEWS_MAX_BYTES unless the feed
    sets its own; FeedRefused)."""
    import requests
    get = get or requests.get
    max_bytes = max_bytes or NEWS_MAX_BYTES
    headers = {"User-Agent": USER_AGENT, "Accept": ACCEPT}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    resp = get(url, headers=headers, timeout=NEWS_FETCH_TIMEOUT_SECONDS,
               stream=True, allow_redirects=True)
    try:
        if resp.status_code == 304:
            return "not_modified", None, etag, last_modified
        resp.raise_for_status()
        declared = resp.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > max_bytes:
            raise FeedRefused("too large")
        chunks, size = [], 0
        for chunk in resp.iter_content(chunk_size=65536):
            size += len(chunk)
            if size > max_bytes:
                raise FeedRefused("too large")
            chunks.append(chunk)
        return ("ok", b"".join(chunks), resp.headers.get("ETag"),
                resp.headers.get("Last-Modified"))
    finally:
        close = getattr(resp, "close", None)
        if close:
            close()


def describe_failure(e):
    """A failed feed's label: the exception's type and HTTP status, never
    its text (it can quote the response)."""
    status = getattr(getattr(e, "response", None), "status_code", None)
    if isinstance(e, FeedRefused):
        return f"refused: {e}"[:128]
    return (f"{type(e).__name__} {status}" if status
            else type(e).__name__)[:128]


# ── Storing ────────────────────────────────────────────────────────────

def store_articles(feed, raws, now):
    """Store the new articles of one feed's document. Returns how many
    were stored. The session's caller commits."""
    from backend.extensions import db
    from backend.models import NewsItem
    articles = []
    for raw in raws:
        article = clean_article(raw, feed, now)
        if article is not None and now - article["published_at"] <= NEWS_RETENTION:
            articles.append(article)
    articles.sort(key=lambda a: a["published_at"], reverse=True)
    articles = articles[:feed.get("max_items", NEWS_MAX_ITEMS_PER_FEED)]
    if not articles:
        return 0
    ids = {a["external_id"] for a in articles}
    known = {r[0] for r in db.session.query(NewsItem.external_id)
             .filter(NewsItem.external_id.in_(ids)).all()}
    keys = {a["title_key"] for a in articles}
    since = now - NEWS_DUPLICATE_WINDOW
    elsewhere = {r[0] for r in db.session.query(NewsItem.title_key)
                 .filter(NewsItem.title_key.in_(keys),
                         NewsItem.feed_key != feed["key"],
                         NewsItem.published_at >= since).all()}
    stored = 0
    for a in articles:
        if a["external_id"] in known or a["title_key"] in elsewhere:
            continue
        known.add(a["external_id"])
        db.session.add(NewsItem(
            feed_key=feed["key"], feed_title=feed["title"], fetched_at=now,
            **a))
        stored += 1
    return stored


# ── Sources that are not RSS / Atom feeds ──────────────────────────────

def read_hn_algolia(feed, now, get=None):
    """Hacker News stories of the last day with at least
    feed["min_points"] points, from the public Algolia search API (one
    request; stories only, no comments). An article's link is the story's
    URL, or its Hacker News page for an Ask / Show HN without one; its
    description names the points and comments, and the post's own text
    for a text post."""
    import json
    since = int((now - timedelta(days=1)).replace(
        tzinfo=timezone.utc).timestamp())
    url = (f"{feed['url']}?tags=story&hitsPerPage=1000&numericFilters="
           f"points%3E%3D{int(feed.get('min_points', 10))},"
           f"created_at_i%3E{since}")
    status, body, _etag, _modified = fetch_feed(url, get=get)
    raws = []
    for hit in (json.loads(body).get("hits") or []):
        if not isinstance(hit, dict) or not hit.get("title"):
            continue
        item_page = f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
        about = (f"{int(hit.get('points') or 0)} points and "
                 f"{int(hit.get('num_comments') or 0)} comments on Hacker News.")
        story_text = hit.get("story_text") or ""
        raws.append({
            "title": hit["title"], "link": hit.get("url") or item_page,
            "summary": f"{about} {story_text}".strip(),
            "author": hit.get("author") or "",
            "date": hit.get("created_at") or "",
        })
    return status, raws


def _current_events_page(day):
    return f"Portal:Current_events/{day.year}_{day:%B}_{day.day}"


def _is_category_heading(tag):
    """A category heading of a Current events day ("Armed conflicts and
    attacks"): a heading div, or a paragraph holding only bold text."""
    if "current-events-content-heading" in (tag.get("class") or []):
        return True
    if tag.name != "p":
        return False
    bold = tag.find("b")
    return bold is not None and bold.get_text(strip=True) == tag.get_text(
        strip=True)


def parse_current_events(html, day):
    """The events of one Wikipedia "Current events" day page: one article
    per bullet that cites a news source. Its link is the first source
    cited (the bullet's own page does not exist), its title the bullet's
    first sentence with its topic, its description the category, topic
    and bullet."""
    import warnings
    from bs4 import BeautifulSoup
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        soup = BeautifulSoup(html or "", "html.parser")
    raws = []
    for li in soup.find_all("li"):
        if li.find("ul") is not None:
            continue
        links = li.find_all("a", class_="external")
        if not links:
            continue
        href = links[0].get("href") or ""
        for a in links:
            a.extract()
        bullet = _SPACE_RE.sub(" ", li.get_text(" ")).strip(" ()")
        if not bullet:
            continue
        topics = []
        for parent in li.find_parents("li"):
            first = parent.find("a")
            if first is not None and first.get_text(strip=True):
                topics.insert(0, first.get_text(" ", strip=True))
        heading = li.find_previous(_is_category_heading)
        category = (cut(heading.get_text(" ", strip=True), 80)
                    if heading is not None else "")
        sentence = re.split(r"(?<=[.!?])\s", bullet, maxsplit=1)[0]
        topic = topics[-1] if topics else ""
        raws.append({
            "title": f"{topic}: {sentence}" if topic else sentence,
            "link": href,
            "summary": " — ".join(x for x in (
                category, " › ".join(topics), bullet) if x),
            "author": "",
            "date": f"{day:%Y-%m-%d}T23:59:00Z",
        })
    return raws


def read_wikipedia_current_events(feed, now, get=None):
    """Wikipedia's "Current events" portal, today's and yesterday's day
    pages, through the public MediaWiki API (two requests)."""
    import json
    raws = []
    for day in (now, now - timedelta(days=1)):
        url = (f"{feed['url']}?action=parse&format=json&formatversion=2&"
               f"prop=text&page={_current_events_page(day)}")
        status, body, _etag, _modified = fetch_feed(url, get=get)
        data = json.loads(body)
        if "parse" not in data:
            continue  # the day's page does not exist yet
        raws.extend(parse_current_events(data["parse"].get("text"), day))
    return "ok", raws


SOURCE_READERS = {
    "hn_algolia": read_hn_algolia,
    "wikipedia_current_events": read_wikipedia_current_events,
}


def prune(now):
    """Delete the articles published more than NEWS_RETENTION ago.
    Returns how many. The caller commits."""
    from backend.models import NewsItem
    return (NewsItem.query
            .filter(NewsItem.published_at < now - NEWS_RETENTION)
            .delete(synchronize_session=False))


def collect_feed(feed, now, get=None):
    """Fetch, parse and store one feed, updating its NewsFeedState. Never
    raises: a failure anywhere, the commit included (an IntegrityError
    when another process stored the same article first), is rolled back
    and recorded on the state row, and the run goes on with the next
    feed. Returns the feed's report: {key, title, status, new, listed,
    error}."""
    from backend.extensions import db
    from backend.models import NewsFeedState
    report = {"key": feed["key"], "title": feed["title"], "status": "error",
              "new": 0, "listed": 0, "error": None, "failing_since": None}
    try:
        state = db.session.get(NewsFeedState, feed["key"])
        if state is None:
            state = NewsFeedState(feed_key=feed["key"])
            db.session.add(state)
        kind = feed.get("kind", "feed")
        if kind == "feed":
            status, body, etag, modified = fetch_feed(
                feed["url"], etag=state.etag,
                last_modified=state.last_modified, get=get,
                max_bytes=feed.get("max_bytes"))
            raws = (parse_feed(body, feed.get("max_bytes"))
                    if status == "ok" else [])
        else:
            status, raws = SOURCE_READERS[kind](feed, now, get)
            etag = modified = None
        if status == "ok":
            report["listed"] = len(raws)
            report["new"] = store_articles(feed, raws, now)
        state.last_fetched_at = now
        state.last_status = status
        state.last_error = None
        state.etag = (etag or "")[:256] or None
        state.last_modified = (modified or "")[:64] or None
        state.last_ok_at = now
        state.first_failed_at = None
        state.last_new_items = report["new"]
        db.session.commit()
        report["status"] = status
        return report
    except Exception as e:  # noqa: BLE001 - one feed never stops the run
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        db.session.rollback()
        report.update(status="error", new=0, error=describe_failure(e))
        log.warning("News feed %s failed: %s", feed["key"], report["error"])
    try:
        state = db.session.get(NewsFeedState, feed["key"])
        if state is None:
            state = NewsFeedState(feed_key=feed["key"])
            db.session.add(state)
        state.last_fetched_at = now
        state.last_status = "error"
        state.last_error = report["error"]
        if state.first_failed_at is None:
            state.first_failed_at = now
        since = state.last_ok_at or state.first_failed_at
        db.session.commit()
        report["failing_since"] = since
    except Exception as e:  # noqa: BLE001 - the report still says it
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        db.session.rollback()
        log.warning("News feed %s: its failure was not recorded (%s)",
                    feed["key"], type(e).__name__)
    return report


# A source with no successful fetch for this long is reported to Sentry
# (alert_failing_feeds), once per feed per FEED_ALERT_REPEAT_SECONDS.
# Heuristic: a feed that fails a few runs in a row is usually a passing
# outage; a day is long enough to skip those and short enough to notice
# a source that was removed, moved or grew past its size limit.
FEED_FAILING_AFTER = timedelta(hours=24)
FEED_ALERT_REPEAT_SECONDS = 24 * 3600
FEED_ALERT_PREFIX = "loore:news-feed-failing:"
FEED_ALERT_FINGERPRINT = "news-feed-failing"


def describe_duration(delta):
    """"3 hours", "1 day", "2 days": the whole units of a timedelta."""
    hours = int(delta.total_seconds() // 3600)
    if hours >= 48 or (hours >= 24 and hours % 24 == 0):
        n, unit = hours // 24, "day"
    else:
        n, unit = hours, "hour"
    return f"{n} {unit}{'' if n == 1 else 's'}"


def alert_failing_feeds(reports, now=None, config=None):
    """Send one Sentry message for each feed in *reports* (collect's) that
    has had no success for FEED_FAILING_AFTER, at most one per feed per
    FEED_ALERT_REPEAT_SECONDS (claimed in Redis through
    provider_alerts.claim, as the other alerts; without Redis, per
    process). The message holds only the feed's key, its short error
    label and the duration; the fingerprint makes one issue per feed.
    Never raises. Returns the keys reported."""
    now = now or datetime.utcnow()
    reported = []
    try:
        if config is None:
            from flask import current_app
            config = current_app.config
        from backend.utils.provider_alerts import claim
        import sentry_sdk
        for r in reports:
            since = r.get("failing_since")
            if r.get("status") != "error" or since is None:
                continue
            if now - since < FEED_FAILING_AFTER:
                continue
            if not claim((r["key"],), FEED_ALERT_REPEAT_SECONDS, config,
                         prefix=FEED_ALERT_PREFIX):
                continue
            with sentry_sdk.new_scope() as scope:
                scope.fingerprint = [FEED_ALERT_FINGERPRINT, r["key"]]
                scope.set_tag("news_feed", r["key"])
                sentry_sdk.capture_message(
                    f"News feed {r['key']} is failing: {r['error']}, "
                    f"no success for {describe_duration(now - since)}",
                    level="warning")
            reported.append(r["key"])
    except Exception as e:  # noqa: BLE001 - an alert never fails a fetch
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        log.warning("News feed alert failed: %s", type(e).__name__)
    return reported


def collect(feeds=None, now=None, get=None):
    """One run of the collector over *feeds* (default: every feed in
    backend/news_feeds.py), then the prune. Returns {"feeds": [report per
    feed], "pruned": n}, with "skipped": "running" (and no feed read) when
    another run holds the collector's run lock: the beat job and `flask
    news-fetch` never run at the same time, so two runs never insert the
    same article. Without Redis (tests, a script) the run goes ahead
    unlocked (utils/run_locks)."""
    from backend.utils import run_locks
    with run_locks.single_run(NEWS_COLLECT_LOCK_KEY,
                              NEWS_COLLECT_LOCK_TTL) as ok:
        if not ok:
            log.info("News feeds: skipped, another collector run holds "
                     "the lock")
            return {"feeds": [], "pruned": 0, "skipped": "running"}
        return _collect(feeds, now, get)


def _collect(feeds, now, get):
    from backend.extensions import db
    if feeds is None:
        from backend.news_feeds import enabled_feeds
        feeds = enabled_feeds()
    now = now or datetime.utcnow()
    reports = [collect_feed(feed, now, get=get) for feed in feeds]
    try:
        pruned = prune(now)
        db.session.commit()
    except Exception as e:  # noqa: BLE001 - the next run prunes
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        db.session.rollback()
        log.warning("News prune failed: %s", type(e).__name__)
        pruned = 0
    failed = [r["key"] for r in reports if r["status"] == "error"]
    log.info("News feeds: %d fetched, %d failed, %d new articles, %d pruned",
             len(reports) - len(failed), len(failed),
             sum(r["new"] for r in reports), pruned)
    return {"feeds": reports, "pruned": pruned}
