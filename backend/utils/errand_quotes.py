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
import html
import io
import logging
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin

from backend.utils import news_text as nt

logger = logging.getLogger(__name__)

THERE, UNREAD, NOT_THERE = "there", "unread", "not_there"
# Loore couldn't open the page, but the sentence stands in the text the model
# had been given of it.
GIVEN = "given"
# How a quote ends that was longer than what is kept (errand_text._quote).
CUT = " [...]"

USER_AGENT = "LooreErrand/0.1 (+https://loore.org)"
ACCEPT = "text/html, application/xhtml+xml, application/pdf, text/plain;q=0.8"
HTML = ("text/html", "application/xhtml+xml")
PDF = ("application/pdf", "application/x-pdf")
# One page: its lookups, redirects and download. An office's server is slow.
PAGE_SECONDS = 20
MAX_REDIRECTS = 5
# A country's whole civil code on one page has about 3 MB; a law gazette's
# PDF seldom more than ten. A longer page is one that couldn't be read.
MAX_BYTES = 5 * 1024 * 1024
MAX_PDF_BYTES = 12 * 1024 * 1024
# Taking a page apart. The work grows with the page's length only, whatever
# is in it (no regular expression and no parser goes back over what it has
# read), and the clock is asked between small pieces of it. A PDF is read
# by a process of its own with its own limits (utils/pdf_import).
PARSE_SECONDS = 5
PIECE_CHARS = 1000
# Less text than this is a sign-in wall or a page that a browser fills in.
MIN_CHARS = 200
# How often a sentence is looked for in a page that has it only inside
# other words.
MAX_PLACES = 50
# Each takes a few times its size in memory while it is compared.
PAGES_AT_ONCE = 2

# What stands inside these is no text of the page.
_DROPPED = {name: re.compile(f"</{name}", re.I)
            for name in ("script", "style", "noscript", "template")}


class _Clock:
    """Raises when a page has taken PARSE_SECONDS; asked at every piece."""

    def __init__(self):
        self.until, self.asked = time.monotonic() + PARSE_SECONDS, 0

    def look(self):
        self.asked += 1
        if self.asked % 256 == 0 and time.monotonic() > self.until:
            raise TimeoutError()


def html_text(body, encoding=None):
    """Every text of a page except its scripts and styles: whatever stands
    outside "<...>", read once from the front to the end."""
    text, parts, at, clock = nt._decode(body, encoding), [], 0, _Clock()
    while True:
        clock.look()
        tag = text.find("<", at)
        if tag == -1:
            parts.append(text[at:])
            break
        parts.append(text[at:tag])
        name = text[tag + 1:tag + 10]
        if name.startswith("!--"):
            end = text.find("-->", tag + 4)
            at = end + 3
        elif name[:1].isalpha() or name[:1] in ("/", "!", "?"):
            end = text.find(">", tag)
            at = end + 1
            name = re.match("[a-z]*", name.lower()).group()
            if end != -1 and name in _DROPPED:
                closing = _DROPPED[name].search(text, at)
                end = at = closing.start() if closing else -1
        else:
            parts.append("<")       # "a < b"
            end, at = tag, tag + 1
        if end == -1:
            break                   # never closed: nothing more is text
    # Where a tag stood a word can begin: "<h2>Rules</h2>Whoever signs".
    return html.unescape("\u200b".join(parts))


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


def _loaded(url, get, check, then):
    """*then* (body, content type, encoding) of the page at *url*, loaded
    whole; None when it wasn't. *get* and *check*: the tests' own."""
    deadline = time.monotonic() + PAGE_SECONDS
    get = get or _get
    check = check or (lambda u: nt.check_url(u, deadline=deadline))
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
                short = kind.split(";")[0].strip().lower()
                most = MAX_PDF_BYTES if short in PDF else MAX_BYTES
                chunks, size = [], 0
                for chunk in resp.iter_content(chunk_size=65536):
                    nt._time_left(deadline)
                    chunks.append(chunk)
                    size += len(chunk)
                    if size > most:
                        return None     # cut: nothing may be said
                encoding = (getattr(resp, "encoding", None)
                            if "charset" in kind.lower() else None)
            finally:
                nt.close_response(resp)
            return then(b"".join(chunks), short, encoding)
    return None


def page_text(url, get=None, check=None):
    """The whole text of the page at *url* as ``bare`` compares it, or None
    when it couldn't be read whole."""
    try:
        text = _loaded(url, get, check, lambda *page: bare(_body_text(*page)))
        return text if text and len(text) >= MIN_CHARS else None
    except Exception as e:  # noqa: BLE001 - a page that can't be read
        logger.info("errand: a quoted page couldn't be read (%s)",
                    type(e).__name__)
    return None


def shown_text(url, get=None, check=None):
    """The whole text of the page at *url* to be read, or None when it
    couldn't be read whole."""
    try:
        text = _loaded(url, get, check, _body_text) or ""
        lines = (" ".join(line.replace("\u200b", " ").split())
                 for line in text.splitlines())
        text = "\n".join(line for line in lines if line)
        return text if len(text) >= MIN_CHARS else None
    except Exception as e:  # noqa: BLE001 - a page that can't be read
        logger.info("errand: a quoted page couldn't be read (%s)",
                    type(e).__name__)
    return None


def pdf_text(url, get=None, check=None):
    """(the text of the PDF at *url*, ""), or (None, why not): "scanned"
    (pictures of pages), "no_pdf", or "unread"."""
    from backend.utils.pdf_import import MSG_SCANNED, PdfImportError

    def text(body, content_type, _encoding):
        if content_type not in PDF and body[:5] != b"%PDF-":
            return None, "no_pdf"
        return _body_text(body, PDF[0], None), ""
    try:
        return _loaded(url, get, check, text) or (None, "unread")
    except PdfImportError as e:
        return None, "scanned" if str(e) == MSG_SCANNED else "unread"
    except Exception as e:  # noqa: BLE001 - a page that can't be read
        logger.info("errand: a PDF couldn't be read (%s)", type(e).__name__)
    return None, "unread"


_SAME = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "´": "'", "`": "'",
    "“": '"', "”": '"', "„": '"', "«": '"', "»": '"', "‟": '"',
    **dict.fromkeys("‐‑‒–—―−", "-"),
    # Characters nobody sees.
    **dict.fromkeys("\u00ad\u200c\u200d\u2060\ufeff"),
    # Marks of the Markdown a PDF is read as.
    **dict.fromkeys("\\*_#"),
})


class Bare(str):
    """A text as ``bare`` makes it. ``begins``: 1 for each character with
    which a word began before the spaces were taken out."""
    begins = b""


def bare(text):
    """*text* as it is compared: without spaces, line breaks, invisible
    characters and the hyphens inside words (a PDF splits words with them),
    one kind of quotation mark and dash, small letters. Words, figures and
    punctuation stay. Raises TimeoutError when it takes PARSE_SECONDS: the
    normal form of a long run of accents alone could take for ever, so it is
    made for one piece at a time."""
    words, begins, clock, last = [], bytearray(), _Clock(), "  "
    for word in (text or "").replace("\u200b", " ").split():
        pieces = []
        for start in range(0, len(word), PIECE_CHARS):
            clock.look()
            pieces.append(unicodedata.normalize(
                "NFKC", word[start:start + PIECE_CHARS]))
        for piece in "".join(pieces).translate(_SAME).split():
            whole = last + _HYPHEN.sub("", piece).casefold()
            begin = 1
            if whole[1] == "-" and whole[0].isalpha() and whole[2].isalpha():
                # "Veranstal- tung": one word; "it - and": two.
                words[-1] = words[-1][:-1]
                begins.pop()
                begin = 0 if len(words[-1]) else 1
            elif (whole[2] == "-" and whole[1].isalpha()
                    and whole[3:4].isalpha()):
                whole = whole[:2] + whole[3:]
            words.append(whole[2:])
            begins += bytes((begin,)) + bytes(len(whole) - 3)
            last = whole[-2:]
    result = Bare("".join(words))
    result.begins = bytes(begins)
    return result


_HYPHEN = re.compile(r"(?<=[^\W\d_])-(?=[^\W\d_])")


def stands_in(sentence, page):
    """Whether *sentence* stands in *page* (both ``bare``) from the
    beginning of a word to the end of one: "able to pay" doesn't stand in
    "unable to pay", nor "5 days" in "15 days". Between a figure and a
    letter a word may end: a law's "2.5A decision is made ..."."""
    def edge(at):
        if at in (0, len(page)) or page.begins[at]:
            return True
        before, after = page[at - 1], page[at]
        return not (before.isalpha() and after.isalpha()
                    or before.isdigit() and after.isdigit())
    at = -1
    for _ in range(MAX_PLACES):
        at = page.find(sentence, at + 1)
        if at == -1:
            return False
        if edge(at) and edge(at + len(sentence)):
            return True
    return False


def _bare_quote(finding):
    """What of a finding's quote has to stand on its page."""
    return bare((finding.get("sentence") or "").removesuffix(CUT))


def mark_given(findings, opened):
    """Each finding with ``given``: its sentence stands in the text the
    model had of the page. *opened*: (address, text) of the pages."""
    def name(url):
        return url.split("#")[0].partition("://")[2].rstrip("/")
    texts = {}
    for url, text in opened:
        texts.setdefault(name(url), []).append(text)

    def given(f):
        if not (f.get("url") and f.get("sentence")):
            return False
        try:
            return any(stands_in(_bare_quote(f), bare(text))
                       for text in texts.get(name(f["url"]), ()))
        except TimeoutError:
            return False
    return [{**f, "given": given(f)} for f in findings]


def look_up(findings, read=page_text):
    """Each finding with ``found``: "there", "unread", "given", "not_there",
    or "" for one the model knew without a page. Every page is opened
    once."""
    urls = {f["url"] for f in findings if f.get("sentence") and f.get("url")}
    pages = {}
    if urls:
        with ThreadPoolExecutor(PAGES_AT_ONCE,
                                thread_name_prefix="errand") as pool:
            pages = dict(zip(urls, pool.map(read, urls)))
    return [{**{k: v for k, v in f.items() if k != "given"},
             "found": _found(f, pages)} for f in findings]


def unchecked(findings):
    """The same when nothing could be looked up."""
    return [{**{k: v for k, v in f.items() if k != "given"},
             "found": UNREAD if f.get("sentence") else ""} for f in findings]


def _found(finding, pages):
    sentence = _bare_quote(finding)
    if not sentence:
        return ""
    page = pages.get(finding.get("url"))
    if page is None:        # also an address that is none (errand_text)
        return GIVEN if finding.get("given") else UNREAD
    return THERE if stands_in(sentence, page) else NOT_THERE
