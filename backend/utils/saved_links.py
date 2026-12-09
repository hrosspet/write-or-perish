"""Save a link (POST /api/external/save-link): the person pastes a link,
Loore opens the page itself and keeps it as a reference, the same kind the
Chrome clipper saves (routes/external.save_clip stores both).

How a page is read (the news glean's careful reader, utils/news_text, for
every request):

- Only http and https, ports 80 and 443, no user name in the link, and a
  host whose every address is public; the request goes to the address
  that was checked. A link that fails these checks on its first address
  is refused (LinkRefused), except for the port: a link on another port
  is kept without its text. A redirect is followed by hand, at most
  LINK_MAX_REDIRECTS times, each hop checked again; a hop that fails the
  checks ends the read, and the link is kept without its text.
- No cookies, no credentials, no proxy from the environment; the
  User-Agent names Loore's link reader (LINK_USER_AGENT), with no
  browser disguise and no person's contact details.
- robots.txt is not read: this is one page a person asked for, as their
  browser or the clipper would open it, not a crawl.
- The whole read, every hop, ends within LINK_FETCH_SECONDS (a watchdog
  shuts the connections when it passes); at most LINK_MAX_BYTES of the
  page are read, and only a text/html or application/xhtml+xml answer.
- The text is extracted as the news glean extracts it, with headings,
  list items and quotes kept as Markdown blocks, cut at the clip cap;
  less than LINK_MIN_CHARS of it is a sign-in wall, a paywall's teaser or
  an app's empty shell, and the link is kept without text.

A tweet link is not opened (X serves no tweet to a server without its
paid interface, which this never calls). Its text comes from a row the
person already holds, else the Community Archive's API (one lookup by id),
else X's public embed service (OEMBED_URL, a fixed host, read with the
same careful reader); else the link is kept without its text.

Nothing here calls a model.
"""
import html as html_lib
import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urlencode, urljoin, urlsplit

from backend.utils import news_text as nt
from backend.utils.web_clip import tweet_id_from_url

log = logging.getLogger(__name__)

# ── Heuristics and limits (each named in the PR) ───────────────────────
LINK_USER_AGENT = "LooreLinkSaver/0.1 (+https://loore.org)"
# The whole read of one link, every redirect included. The person waits
# with "Saving…" on the button.
LINK_FETCH_SECONDS = 15
# Short links often pass through two or three redirects (a shortener, a
# tracker, http to https) before the page.
LINK_MAX_REDIRECTS = 5
# The part of a page that is read: the part the extractor parses
# (news_text.NEWS_EXTRACT_MAX_BYTES, 1 MB); the rest is never downloaded.
LINK_MAX_BYTES = nt.NEWS_EXTRACT_MAX_BYTES
# Less readable text than this is not the page's text: a sign-in wall, a
# paywall's teaser, a cookie notice or an app's empty shell.
LINK_MIN_CHARS = 200
# The extraction's time limit (the news glean's is 1 s; a saved page may
# be long, and it is one page the person waits for).
LINK_EXTRACT_SECONDS = 2.0
# The elements whose text is kept, as Markdown blocks.
LINK_BLOCKS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote",
               "pre")
# A link longer than this is not saved (a page address is far shorter; the
# reference's stored address holds 512 characters).
LINK_MAX_CHARS = 2048
URL_COLUMN_CHARS = 512

# X's public embed service: no key, no API credits (the nightly
# publicness check asks it too, utils/external_content).
OEMBED_URL = "https://publish.x.com/oembed"
OEMBED_MAX_BYTES = 64 * 1024
OEMBED_SECONDS = 8
# The Community Archive lookup of one tweet, waits included.
ARCHIVE_LOOKUP_SECONDS = 8
# A tweet id is at most 19 digits today.
TWEET_ID_MAX_DIGITS = 25

ACCEPT_HTML = "text/html, application/xhtml+xml;q=0.9"
HTML_TYPES = ("text/html", "application/xhtml+xml")

# What the person reads when a link is refused (nothing saved), by code.
REFUSAL_MESSAGES = {
    "not_a_link": "That is not a link. Paste an address that starts "
                  "with https://.",
    "too_long": "That link is too long to save.",
    "credentials": "Loore does not open links that carry a user name or "
                   "password.",
    "private_address": "That address is on a private network. Loore "
                       "opens public pages only.",
    "unresolved": "Loore could not find that site. Check the address.",
}
# news_text.Blocked labels of the pasted link's own address that refuse it.
_REFUSED_LABELS = {"url": "not_a_link", "scheme": "not_a_link",
                   "credentials": "credentials", "address": "private_address",
                   "unresolved": "unresolved"}

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_BARE_HOST_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?::\d+)?(?:[/?#]\S*)?$",
    re.IGNORECASE)
_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


class LinkRefused(Exception):
    """A link Loore does not save; ``code`` keys REFUSAL_MESSAGES."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code

    @property
    def message(self):
        return REFUSAL_MESSAGES[self.code]


def normalize_link(raw):
    """The link in what the person pasted: the text itself when it is a
    link, the first http(s) link inside it otherwise (a shared "Title
    https://…"), and https:// put before a bare address ("example.com/a").
    Raises LinkRefused('not_a_link' or 'too_long')."""
    text = (raw if isinstance(raw, str) else "").strip()
    if not text:
        raise LinkRefused("not_a_link")
    if not re.match(r"^https?://\S+$", text, re.IGNORECASE):
        found = _URL_IN_TEXT_RE.search(text)
        if found:
            text = found.group(0).rstrip(".,;:!?)]}'\"")
        elif _BARE_HOST_RE.match(text):
            text = "https://" + text
        else:
            raise LinkRefused("not_a_link")
    if len(text) > LINK_MAX_CHARS:
        raise LinkRefused("too_long")
    try:
        parts = urlsplit(text)
        parts.port  # noqa: B018 - raises on a port that is not a number
    except ValueError as e:
        raise LinkRefused("not_a_link") from e
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise LinkRefused("not_a_link")
    return text


def link_tweet_id(url):
    """The tweet id of an X/Twitter status link, else None. Raises
    LinkRefused('not_a_link') for an id no tweet has."""
    tweet_id = tweet_id_from_url(url)
    if tweet_id and len(tweet_id) > TWEET_ID_MAX_DIGITS:
        raise LinkRefused("not_a_link")
    return tweet_id


def handle_from_tweet_url(url):
    """The author's handle in a status link (x.com/<handle>/status/…), or
    None (an /i/status/ link names nobody)."""
    try:
        first = urlsplit(url).path.strip("/").split("/")[0]
    except ValueError:
        return None
    if first.lower() in ("i", "intent", "home") or not _HANDLE_RE.match(first):
        return None
    return first


def _site(url):
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# ── Reading a page ─────────────────────────────────────────────────────

@dataclass
class LinkRead:
    """What reading a link found. ``status`` is 'ok' when the page's text
    was read; 'tweet' when a redirect led to a tweet (``tweet_id``);
    otherwise why the text is missing ('not_html', 'too_short',
    'http_403', 'timeout', 'blocked_port', ...). ``final_url`` is the
    page that answered (after redirects)."""
    status: str
    text: str = ""
    title: Optional[str] = None
    author: Optional[str] = None
    page_date: Optional[datetime] = None
    final_url: Optional[str] = None
    tweet_id: Optional[str] = None

    @property
    def ok(self):
        return self.status == "ok"


def _pinned_get(url, checked, accept, deadline=None):
    return nt.pinned_get(url, checked, accept, deadline=deadline,
                         user_agent=LINK_USER_AGENT)


def _read_prefix(resp, limit, deadline):
    """At most *limit* bytes of the body; the rest is not downloaded (the
    response is closed by the caller). Checks the deadline between
    chunks; the watchdog ends a read blocked inside one."""
    chunks, size = [], 0
    for chunk in resp.iter_content(chunk_size=16384):
        nt._time_left(deadline)
        chunks.append(chunk)
        size += len(chunk)
        if size >= limit:
            break
    return b"".join(chunks)[:limit]


def _answer(resp, current, deadline):
    """("redirect", next URL), ("fail", status) or ("page", (body,
    encoding)) for a 200 HTML answer."""
    if resp.status_code in nt.REDIRECT_CODES:
        location = resp.headers.get("Location")
        if not location:
            return "fail", "http_redirect"
        return "redirect", urljoin(current, location)
    if resp.status_code != 200:
        return "fail", f"http_{resp.status_code}"
    content_type = resp.headers.get("Content-Type") or ""
    if content_type.split(";")[0].strip().lower() not in HTML_TYPES:
        return "fail", "not_html"
    body = _read_prefix(resp, LINK_MAX_BYTES, deadline)
    encoding = (getattr(resp, "encoding", None)
                if "charset" in content_type.lower() else None)
    return "page", (body, encoding)


def _without_title(text, title):
    """The text without a first heading that repeats the title (kept
    apart as the reference's title), so the list's preview starts with
    the page's own words."""
    if not title or not text.startswith("#"):
        return text
    first, _sep, rest = text.partition("\n\n")
    if re.sub(r"^#{1,6} ", "", first).strip().casefold() == (
            title.strip().casefold()):
        return rest.lstrip()
    return text


def _author(value):
    """An author meta value as a byline: not a profile address."""
    value = (value or "").strip()
    if not value or value.lower().startswith(("http://", "https://")):
        return None
    return value


def read_link(url, get=None, check=None, seconds=LINK_FETCH_SECONDS):
    """Read the page at *url* by the rules in the module docstring. Returns
    a LinkRead (a failure is its status); raises LinkRefused when the
    pasted link's own address may not be requested. *get* and *check* are
    news_text.pinned_get and check_url (tests pass their own)."""
    deadline = time.monotonic() + seconds
    with nt._Watchdog(deadline) as watchdog:
        result = _read_link(url, get or _pinned_get, check or nt.check_url,
                            deadline)
    if watchdog.fired and not result.ok:
        return LinkRead("timeout", final_url=result.final_url or url)
    return result


def _read_link(url, get, check, deadline):
    from backend.utils.node_split import NODE_CHAR_CAP
    current = url
    try:
        for hop in range(LINK_MAX_REDIRECTS + 1):
            nt._time_left(deadline)
            if hop:
                tweet_id = tweet_id_from_url(current)
                if tweet_id and len(tweet_id) <= TWEET_ID_MAX_DIGITS:
                    return LinkRead("tweet", final_url=current,
                                    tweet_id=tweet_id)
            try:
                checked = check(current)
            except nt.Blocked as e:
                label = str(e)
                if hop == 0 and label in _REFUSED_LABELS:
                    raise LinkRefused(_REFUSED_LABELS[label]) from e
                return LinkRead(f"blocked_{label}"[:32], final_url=current)
            resp = get(current, checked, ACCEPT_HTML, deadline=deadline)
            try:
                kind, value = _answer(resp, current, deadline)
            finally:
                nt.close_response(resp)
            if kind == "redirect":
                current = value
                continue
            if kind == "fail":
                return LinkRead(value, final_url=current)
            body, encoding = value
            # One more than the clip cap, so the save can say it cut.
            page = nt.read_page(body, encoding, seconds=LINK_EXTRACT_SECONDS,
                                cap=NODE_CHAR_CAP + 1, blocks=LINK_BLOCKS,
                                loose_below=LINK_MIN_CHARS)
            text = _without_title(page.text, page.title)
            readable = len(text) >= LINK_MIN_CHARS
            # A page that could not be read and is on another site than the
            # link (a sign-in page the link redirected to) names itself,
            # not what the person saved: its title is not taken.
            own = readable or _site(current) == _site(url)
            return LinkRead(
                "ok" if readable else "too_short",
                text=text if readable else "",
                title=page.title if own else None,
                author=_author(page.author) if own else None,
                page_date=page.page_date if own else None,
                final_url=current)
        return LinkRead("too_many_redirects", final_url=current)
    except LinkRefused:
        raise
    except Exception as e:  # noqa: BLE001 - a failure is the result
        return LinkRead(nt._failure_label(e), final_url=current)


# ── A tweet's text ─────────────────────────────────────────────────────

@dataclass
class TweetText:
    text: str
    author: Optional[str] = None
    author_name: Optional[str] = None
    posted_at: Optional[datetime] = None
    via: str = ""


def _parse_iso(value):
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is not None:
        when = when.astimezone(timezone.utc).replace(tzinfo=None)
    return when


def tweet_from_archive(tweet_id, seconds=ARCHIVE_LOOKUP_SECONDS):
    """The tweet from the Community Archive's API (one lookup by id, with
    Loore's key), or None: no key set, not in the archive, or no answer
    in time."""
    from backend.utils import community_archive as ca
    if not ca.v1_enabled():
        return None
    try:
        page = ca._v1_get("/tweets", {"ids": tweet_id}, timeout=seconds)
    except Exception as e:  # noqa: BLE001 - the next source is tried
        log.info("Save a link: archive lookup failed (%s)", type(e).__name__)
        return None
    for row in (page or {}).get("data") or []:
        if str(row.get("tweet_id")) != str(tweet_id):
            continue
        text = html_lib.unescape(row.get("full_text") or "").strip()
        if not text:
            return None
        return TweetText(
            text=text, author=row.get("username") or None,
            author_name=row.get("account_display_name") or None,
            posted_at=_parse_iso(row.get("created_at")), via="archive")
    return None


class _EmbedReader(HTMLParser):
    """The tweet in an embed's HTML: the text of the blockquote's first
    <p> (a <br> is a line break) and the date, the last link's text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_p = self.done = False
        self.parts, self.links, self.link = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == "p" and not self.done:
            self.in_p = True
        elif tag == "br" and self.in_p:
            self.parts.append("\n")
        elif tag == "a":
            self.link = []

    def handle_endtag(self, tag):
        if tag == "p" and self.in_p:
            self.in_p, self.done = False, True
        elif tag == "a" and self.link is not None:
            self.links.append("".join(self.link).strip())
            self.link = None

    def handle_data(self, data):
        if self.in_p:
            self.parts.append(data)
        if self.link is not None:
            self.link.append(data)


def parse_embed(data):
    """A TweetText from the embed service's JSON answer, or None."""
    if not isinstance(data, dict) or not isinstance(data.get("html"), str):
        return None
    reader = _EmbedReader()
    try:
        reader.feed(data["html"][:OEMBED_MAX_BYTES])
        reader.close()
    except Exception:  # noqa: BLE001 - an answer that does not parse
        return None
    lines = "".join(reader.parts).split("\n")
    text = "\n".join(re.sub(r"[ \t]+", " ", line).strip()
                     for line in lines).strip()
    if not text:
        return None
    posted_at = None
    if reader.links:
        try:
            posted_at = datetime.strptime(reader.links[-1], "%B %d, %Y")
        except ValueError:
            posted_at = None
    author = None
    author_url = data.get("author_url")
    if isinstance(author_url, str):
        author = handle_from_tweet_url(author_url.rstrip("/") + "/status/0")
    name = data.get("author_name")
    return TweetText(text=text, author=author,
                     author_name=name.strip()[:128] if isinstance(name, str)
                     and name.strip() else None,
                     posted_at=posted_at, via="embed")


def tweet_from_embed(tweet_id, get=None, check=None, seconds=OEMBED_SECONDS):
    """The tweet from X's public embed service, read with the careful
    reader at its fixed address (no redirect followed), or None."""
    url = OEMBED_URL + "?" + urlencode({
        "url": f"https://x.com/i/status/{tweet_id}",
        "omit_script": "1", "dnt": "1"})
    get, check = get or _pinned_get, check or nt.check_url
    deadline = time.monotonic() + seconds
    try:
        with nt._Watchdog(deadline):
            checked = check(url)
            resp = get(url, checked, "application/json", deadline=deadline)
            try:
                if resp.status_code != 200:
                    return None
                content_type = (resp.headers.get("Content-Type") or "")
                if content_type.split(";")[0].strip().lower() != (
                        "application/json"):
                    return None
                body = nt.read_capped(resp, OEMBED_MAX_BYTES, deadline)
            finally:
                nt.close_response(resp)
        return parse_embed(json.loads(body.decode("utf-8", "replace")))
    except Exception as e:  # noqa: BLE001 - no text from here
        log.info("Save a link: embed lookup failed (%s)", type(e).__name__)
        return None


def tweet_text(tweet_id, get=None, check=None):
    """A tweet's text from the Community Archive, else the embed service,
    else None. (A row the person holds is looked at first, by the route.)"""
    return (tweet_from_archive(tweet_id)
            or tweet_from_embed(tweet_id, get=get, check=check))
