"""Whether a quoted sentence stands on the page it is quoted from (errands,
A.240; docs/ERRANDS.md, "Every quoted sentence is looked up").

The model that went out says where it read something. Loore opens that page
itself and looks. Three answers, all shown to the person: it stands there;
the page couldn't be read; it wasn't found there. A sentence that wasn't
found is never dropped.

The page is requested as a saved link is (utils/saved_links): only public
hosts on ports 80 and 443, every redirect checked again, no cookies, one
deadline, an honest name. robots.txt is not read: these are the few pages of
one errand somebody sent, not a crawl. Unlike there, the whole text of the
page counts, menus and footnotes included, and a PDF is read too: what
matters is only whether the sentence is there. A page that was cut never
leads to "not found"."""
import io
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin

from backend.utils import news_text as nt

logger = logging.getLogger(__name__)

THERE, UNREAD, NOT_THERE = "there", "unread", "not_there"

USER_AGENT = "LooreErrand/0.1 (+https://loore.org)"
ACCEPT = "text/html, application/xhtml+xml, application/pdf, text/plain;q=0.8"
HTML = ("text/html", "application/xhtml+xml")
PDF = ("application/pdf", "application/x-pdf")
# One page: its lookups, redirects and download. An office's server is slow.
PAGE_SECONDS = 20
MAX_REDIRECTS = 5
# A country's whole civil code on one page has about 3 MB; a law gazette's
# PDF seldom more than ten.
MAX_BYTES = 12 * 1024 * 1024
PARSE_SECONDS = 5
# Less text than this is a sign-in wall or a page that a browser fills in.
MIN_CHARS = 200
PAGES_AT_ONCE = 4

_DROPPED = {"script", "style", "noscript", "template"}


class _AllText(HTMLParser):
    """Every text of a page except its scripts and styles."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.inside = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in _DROPPED:
            self.inside += 1

    def handle_endtag(self, tag):
        if tag in _DROPPED and self.inside:
            self.inside -= 1

    def handle_data(self, data):
        if not self.inside:
            self.parts.append(data)


def html_text(body, encoding=None):
    parser, until = _AllText(), time.monotonic() + PARSE_SECONDS
    text = nt._decode(body, encoding)
    for start in range(0, len(text), 65536):
        if time.monotonic() > until:
            raise TimeoutError()
        parser.feed(text[start:start + 65536])
    parser.close()
    return "".join(parser.parts)


def _body_text(body, content_type, encoding):
    if content_type in PDF or body[:5] == b"%PDF-":
        from backend.utils.pdf_import import extract_pdf
        return extract_pdf(io.BytesIO(body))["markdown"]
    if content_type in HTML:
        return html_text(body, encoding)
    if content_type == "text/plain":
        return nt._decode(body, encoding)
    raise ValueError("not a page")


def _get(url, checked, deadline):
    return nt.pinned_get(url, checked, ACCEPT, deadline=deadline,
                         user_agent=USER_AGENT)


def page_text(url, get=None, check=None):
    """The whole text of the page at *url*, or None when it couldn't be
    read whole. *get* and *check*: the tests' own."""
    deadline = time.monotonic() + PAGE_SECONDS
    get = get or _get
    check = check or (lambda u: nt.check_url(u, deadline=deadline))
    try:
        with nt._Watchdog(deadline):
            for _hop in range(MAX_REDIRECTS + 1):
                resp = get(url, check(url), deadline)
                try:
                    if resp.status_code in nt.REDIRECT_CODES:
                        url = urljoin(url, resp.headers.get("Location") or "")
                        continue
                    if resp.status_code != 200:
                        return None
                    kind = resp.headers.get("Content-Type") or ""
                    chunks, size = [], 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        nt._time_left(deadline)
                        chunks.append(chunk)
                        size += len(chunk)
                        if size > MAX_BYTES:
                            return None     # cut: nothing may be said
                    encoding = (getattr(resp, "encoding", None)
                                if "charset" in kind.lower() else None)
                finally:
                    nt.close_response(resp)
                text = _body_text(b"".join(chunks),
                                  kind.split(";")[0].strip().lower(),
                                  encoding)
                return text if len(text.strip()) >= MIN_CHARS else None
    except Exception as e:  # noqa: BLE001 - a page that can't be read
        logger.info("errand: a quoted page couldn't be read (%s)",
                    type(e).__name__)
    return None


_SAME = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "´": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‟": '"',
    **dict.fromkeys("‐‑‒–—―−", "-"),
    # Characters nobody sees.
    **dict.fromkeys("\u00ad\u200b\u200c\u200d\u2060\ufeff"),
    # Marks of the Markdown a PDF is read as.
    **dict.fromkeys("\\*_#"),
})


def bare(text):
    """*text* as it is compared: without spaces, line breaks, invisible
    characters and the hyphens inside words (a PDF splits words with them),
    one kind of quotation mark and dash, small letters. Words, figures and
    punctuation stay."""
    text = unicodedata.normalize("NFKC", text or "").translate(_SAME)
    text = re.sub(r"\s+", "", text)
    return re.sub(r"(?<=[^\W\d_])-(?=[^\W\d_])", "", text).casefold()


def look_up(findings, read=page_text):
    """Each finding with ``found``: "there", "unread", "not_there", or ""
    for one the model knew without a page. Every page is opened once."""
    urls = {f["url"] for f in findings if f.get("sentence") and f.get("url")}
    if urls:
        with ThreadPoolExecutor(PAGES_AT_ONCE,
                                thread_name_prefix="errand") as pool:
            pages = {url: text if text is None else bare(text)
                     for url, text in zip(urls, pool.map(read, urls))}
    return [{**f, "found": _found(f, pages) if f.get("url") else ""}
            for f in findings]


def _found(finding, pages):
    sentence = bare(finding.get("sentence"))
    if not sentence:
        return ""
    page = pages[finding["url"]]
    if page is None:
        return UNREAD
    return THERE if sentence in page else NOT_THERE
