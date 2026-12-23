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
from backend.utils.errand_text import host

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
_TOO_MANY = ("The limit of pages for this errand is reached, so this PDF isn't "
             "opened. Work with what you have.")
_NO_PDF = "This is no PDF. Open it with web_fetch."
_UNREAD = "This PDF couldn't be opened or read."
_SCANNED = "This PDF is scanned: it consists of pictures and has no text."
_SCANNED_OPEN = (" If nothing else settles the question, open it with "
                 "web_fetch, which shows you the pictures.")
_SCANNED_LEAVE = (" It can't be read within the limits of this errand: look "
                  "for the same thing elsewhere.")
# For the second reading, below what it has to do.
_IN_PART = ("You have read only a part of these PDFs: {names}. If the answer "
            "rests on one of them and its rest could change what the person "
            "does, open that part now. If you leave it unread, \"sure\" says "
            "that the document was read only in part.")


def asked(block):
    """A call of the tool as {"id", "url", "part"}. The address is cleaned
    here and nowhere else."""
    given = block.get("input")
    given = given if isinstance(given, dict) else {}
    part = given.get("part")
    return {"id": block["id"], "url": str(given.get("url") or "").strip(),
            "part": part if isinstance(part, int) and part > 0 else 1}


def answer(call, work, page_tokens, may_open_scanned, opens):
    """What the model gets for its *call* (from ``asked``), as text; *work*
    is the errand's conversation so far. *opens* is called right before the
    address is opened: it counts the page and returns its step in the
    trail, or None when that would be one too many. The step gets the
    number of the part."""
    url, kept = call["url"], work.setdefault("pdfs", {})
    if not known(url, work["sources"], work["turns"]):
        return _NOT_KNOWN
    step = opens()
    if step is None:
        return _TOO_MANY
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
    step.update(part=call["part"], parts=len(parts))
    here = f"Part {call['part']} of {len(parts)}"
    rest = unread(work["trail"]).get(step["url"])
    rest = f"; {rest}" if rest else ""
    return (f"[{here}{rest}.]\n\n{parts[call['part'] - 1]}\n\n"
            f"[{here} ends here{rest}.]")


def unread(trail):
    """{address: "parts 2 and 3 haven't been read"} of the PDFs that the
    steps of *trail* read only in part."""
    read, of = {}, {}
    for step in trail:
        if step.get("parts"):
            read.setdefault(step["url"], set()).add(step["part"])
            of[step["url"]] = step["parts"]
    words = {}
    for url, parts in of.items():
        *most, last = [str(n) for n in range(1, parts + 1)
                       if n not in read[url]] or [""]
        if last:
            words[url] = (f"parts {', '.join(most)} and {last} haven't been "
                          "read" if most else f"part {last} hasn't been read")
    return words


def in_part(trail):
    """What the second reading has to know about them, or "". Named by
    their hosts: what to do holds no text of the web's."""
    names = "; ".join(f"{host(url)} ({words})"
                      for url, words in unread(trail).items())
    return _IN_PART.format(names=names) if names else ""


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
    calls = {}
    for turn in turns:
        for block in turn.get("blocks") or ():
            if block.get("type") == "tool_use":
                calls[block["id"]] = asked(block)["url"]
            page = block.get("content")
            if (block.get("type") != "web_fetch_tool_result"
                    or not isinstance(page, dict)):
                continue
            source = (page.get("content") or {}).get("source") or {}
            if source.get("type") == "text" and page.get("url"):
                yield page["url"], source.get("data") or ""
        for result in turn.get("results") or ():
            if calls.get(result["id"]):
                yield calls[result["id"]], result["text"]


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
