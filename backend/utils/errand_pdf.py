"""``read_pdf``: the one tool of an errand that Loore runs itself (A.240;
docs/ERRANDS.md, "PDFs").

Anthropic's own opener sends every page of a PDF as text and as a picture,
whatever limit it is given: two PDFs were half of what an errand cost. This
one opens the PDF as Loore opens a quoted page (utils/errand_quotes: public
hosts only, limits of size and time) and gives the model its text, as much
of it at once as of any other page.

Only addresses that stand in the approved note, in this errand's search
results or on a page it has opened are read: the model follows the web, it
makes no address up."""
from urllib.parse import urlsplit

from backend.utils import errand_quotes

TOOL = {
    "name": "read_pdf",
    "description": (
        "Opens a PDF and gives you its text, without the pictures. A long "
        "one comes in parts: ask for the next part only if you need it, it "
        "counts as another page. The address has to come from the note, from "
        "your search results or from a page you have opened."),
    "input_schema": {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "The PDF's address."},
            "part": {"type": "integer", "minimum": 1,
                     "description": "Which part, 1 unless given."}},
        "required": ["url"]},
}
CHARS_PER_TOKEN = 3
# What Anthropic's opener makes of a long scanned PDF, in tokens.
SCANNED_TOKENS = 100_000

# The text of a long PDF is kept with the errand's conversation until the
# next part is asked for, up to this many characters.
KEEP_CHARS = 1_000_000

_NOT_KNOWN = ("This address stands neither in the note nor in your search "
              "results nor on a page you have opened, so it isn't opened.")
_NO_PDF = "This is no PDF. Open it with web_fetch."
_UNREAD = "This PDF couldn't be opened or read."
_SCANNED = "This PDF is scanned: it consists of pictures and has no text."
_SCANNED_OPEN = (" If nothing else settles the question, open it with "
                 "web_fetch, which shows you the pictures.")
_SCANNED_LEAVE = (" It can't be read within the limits of this errand: look "
                  "for the same thing elsewhere.")


def answer(call, work, page_tokens, may_open_scanned):
    """What the model gets for its *call* ({"id", "url", "part"}), as text;
    *work* is the errand's conversation so far."""
    url, kept = call["url"], work.setdefault("pdfs", {})
    if not known(url, work["sources"], work["turns"]):
        return _NOT_KNOWN
    text, why = (kept[url], "") if url in kept else (
        errand_quotes.pdf_text(url))
    if text is None:
        return {"no_pdf": _NO_PDF, "unread": _UNREAD, "scanned": _SCANNED + (
            _SCANNED_OPEN if may_open_scanned else _SCANNED_LEAVE)}[why]
    work["sources"].setdefault(url, "")
    parts = _parts(text, page_tokens * CHARS_PER_TOKEN)
    if call["part"] > len(parts):
        return f"This PDF has only {len(parts)} parts."
    if len(parts) == 1:
        return parts[0]
    if len(text) <= KEEP_CHARS:
        work["pdfs"] = {url: text}
    here = f"Part {call['part']} of {len(parts)}"
    return f"[{here}]\n\n{parts[call['part'] - 1]}\n\n[{here} ends here.]"


def known(url, sources, turns):
    """Whether *url* stands in the note, in *sources* (the search results)
    or on a page that was opened in the conversation *turns*."""
    if not url:
        return False
    return url in sources or url in turns[0]["text"] or any(
        url in text or _path(url, page) in text
        for page, text in opened(turns))


def _path(url, page):
    """How a page may name an address on its own host."""
    try:
        there, here = urlsplit(url), urlsplit(page)
    except ValueError:
        return url
    path = url[url.find(there.netloc) + len(there.netloc):]
    return path if there.netloc == here.netloc and len(path) > 4 else url


def opened(turns):
    """(address, text) of every page the conversation holds."""
    asked = {}
    for turn in turns:
        for block in turn.get("blocks") or ():
            if block.get("type") == "tool_use":
                asked[block["id"]] = (block.get("input") or {}).get("url")
            page = block.get("content")
            if (block.get("type") != "web_fetch_tool_result"
                    or not isinstance(page, dict)):
                continue
            source = (page.get("content") or {}).get("source") or {}
            if source.get("type") == "text" and page.get("url"):
                yield page["url"], source.get("data") or ""
        for result in turn.get("results") or ():
            if asked.get(result["id"]):
                yield asked[result["id"]], result["text"]


def _parts(text, most):
    """*text* in pieces of at most *most* characters, cut between two
    paragraphs or lines where there is one in the second half."""
    parts = []
    while len(text) > most:
        cut = next((at for at in (text.rfind(mark, most // 2, most)
                                  for mark in ("\n\n", "\n", " "))
                    if at != -1), most)
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return [*parts, text]
