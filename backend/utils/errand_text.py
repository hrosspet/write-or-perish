"""An errand's texts (A.240; docs/ERRANDS.md): its prompts, the note as one
text, the model's answer as data, and the result as the entry the person
reads. Only words: nothing here asks a model or the database."""
import json
import os
import re
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit

from backend.utils.errand_quotes import NOT_THERE, THERE, UNREAD

# What the models may return, cut to what is shown. The prompts ask for
# less; these only keep a runaway answer small.
MAX_FINDINGS = 8
MAX_LEFT_OUT = 6
MAX_QUESTIONS = 2
MAX_SENTENCE_CHARS = 600
MAX_DRAFT_CHARS = 8000
MAX_TEXT_CHARS = 2000


def prompt(name, **values):
    """backend/prompts/errand_<name>.txt with its {places} filled in one
    pass: a filled-in text is never searched for another place. The line of
    a place whose value is None is left out."""
    path = os.path.join(os.path.dirname(__file__), "..", "prompts",
                        f"errand_{name}.txt")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    for place in [k for k, v in values.items() if v is None]:
        text = "".join(line for line in text.splitlines(keepends=True)
                       if "{" + place + "}" not in line)
        del values[place]
    if values:
        text = re.sub(r"\{(" + "|".join(map(re.escape, values)) + r")\}",
                      lambda m: str(values[m.group(1)]), text)
    return text.strip()


def clock(user):
    """The time zone the person's browser reported, when it names a place
    ("Europe/Berlin"), else None: UTC is also what stands there when none
    was reported. Only for the note's request, which knows the person."""
    zone = (user.timezone or "").strip()
    return zone if "/" in zone and not zone.startswith("Etc/") else None


def today(user=None):
    """"Monday 4 January 2027", in the person's time zone; without a
    person in UTC (the one who goes isn't told where they are)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    try:
        zone = ZoneInfo(getattr(user, "timezone", None) or "UTC")
    except Exception:  # noqa: BLE001 - an unknown name in an old account
        zone = ZoneInfo("UTC")
    now = datetime.now(zone)
    return f"{now:%A} {now.day} {now:%B %Y}"


def json_in(text):
    """The JSON object in a model's answer, or None."""
    text = text or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _text(value, most=MAX_TEXT_CHARS):
    return value.strip()[:most] if isinstance(value, str) else ""


def _texts(value, most):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [t for t in (_text(v) for v in value) if t][:most]


# ── The note ────────────────────────────────────────────────────────────

def read_note(answer, known_intentions=""):
    """What the private half answered: {"questions": [...]} or the note as
    the page needs it, else None. The intention's name counts only when it
    stands in the person's list."""
    data = json_in(answer)
    if data is None:
        return None
    questions = _texts(data.get("questions"), MAX_QUESTIONS)
    if questions:
        return {"questions": questions}
    note = data.get("note")
    if not isinstance(note, dict):
        return None
    text = note_text(note)
    if not text:
        return None
    name = _text(data.get("intention"), 300)
    if name.casefold() not in (known_intentions or "").casefold():
        name = ""
    return {"text": text, "hers": _text(note.get("hers")),
            "left_out": _texts(data.get("left_out"), MAX_LEFT_OUT),
            "intention": name}


def note_text(note):
    """The parts of the note as one text the person can edit: what is to
    be found out, what to bring back, what has to be known for it."""
    know = _texts(note.get("know"), 20)
    bring = _text(note.get("bring"))
    if re.match(r"1[.)]\s", bring):     # "1. ... 2. ..." in one line
        bring = re.sub(r"\s+(?=[2-9][.)]\s)", "\n", bring)
    parts = [_text(note.get("want")), bring,
             "\n".join(f"- {line}" for line in know)]
    return "\n\n".join(p for p in parts if p)


def with_missing(text, missing):
    """The note once more, with what the person says was missing."""
    return "\n\n".join(p for p in (text.strip(), missing.strip()) if p)


# ── The result ──────────────────────────────────────────────────────────

# A host by name, from the first to the last character: letters, figures,
# hyphens and points, a letter after the last point (no bare number), a port.
_HOST = re.compile(r"([^\W_](?:[\w-]|\.(?=\w))*\.[\w-]*[^\W\d_][\w-]*)"
                   r"(:\d{1,5})?")


def address(value):
    """*value* as the address of a page, in the characters an address may
    have (everything else encoded, so it can end no link and begin no
    line), or "" when the whole of it isn't one. The finding stays then,
    and its sentence counts as one that couldn't be checked."""
    if not isinstance(value, str) or len(value) > MAX_TEXT_CHARS:
        return ""
    value = value.strip(" ")
    if any(c.isspace() or c == "\\" or unicodedata.category(c) in
           ("Cc", "Cf", "Cs", "Zl", "Zp") for c in value):
        return ""
    try:
        parts = urlsplit(value)
        host_port = _HOST.fullmatch(parts.netloc)
        if parts.scheme.lower() not in ("http", "https") or not host_port:
            return ""
        netloc = (host_port.group(1).encode("idna").decode("ascii")
                  + (host_port.group(2) or ""))
    except (ValueError, UnicodeError):
        return ""
    # Brackets, quotation marks, braces, semicolons (they end an entity in
    # Markdown) and letters outside ASCII are encoded; what is encoded
    # already stays.
    rest = [quote(part, safe="%/:?@!$&'*+,=~-._") for part in parts[2:]]
    return urlunsplit((parts.scheme.lower(), netloc, *rest))


def read_result(answer):
    """The result as data, or None when *answer* holds none."""
    data = json_in(answer)
    if data is None or not _text(data.get("answer")):
        return None
    findings = []
    for item in data.get("findings") or []:
        if not isinstance(item, dict) or not _text(item.get("claim")):
            continue
        findings.append({
            "claim": _text(item.get("claim")), "url": address(item.get("url")),
            "title": _text(item.get("title"), 300),
            "sentence": _text(item.get("sentence"), MAX_SENTENCE_CHARS)})
    return {"answer": _text(data["answer"]), "sure": _text(data.get("sure")),
            "findings": findings[:MAX_FINDINGS],
            "details": _text(data.get("details"), MAX_DRAFT_CHARS),
            "not_found": _texts(data.get("not_found"), MAX_FINDINGS),
            "draft": _text(data.get("draft"), MAX_DRAFT_CHARS),
            "next": _text(data.get("next"))}


# What the page and the entry say about a quoted sentence.
FOUND_WORDS = {
    THERE: "Loore opened the page: the sentence stands there.",
    UNREAD: "Loore couldn't open the page to check the sentence.",
    NOT_THERE: "Loore opened the page and did not find this sentence there.",
    "": "From the model's own knowledge, without a page.",
}


def _one_line(text):
    return re.sub(r"\s+", " ", text).strip()


def _plain(text):
    """Text of a model or a page as one line of Markdown that is only
    words: every character that could begin a link, a picture, a heading,
    code or an entity is escaped, and {quote:12} and the like, Loore's own
    markers, lose their braces."""
    text = _one_line(text).replace("{", "(").replace("}", ")")
    return re.sub(r"([\\`*_\[\]<>|&~#])", r"\\\1", text)


def _link(finding):
    """A link the code builds: to an ``address``, with escaped words."""
    title = _plain(finding["title"]) or _plain(host(finding["url"]))
    return f"[{title}]({finding['url']})"


def host(url):
    try:
        name = urlsplit(url).hostname or url
    except ValueError:
        return url
    return name[4:] if name.startswith("www.") else name


def result_entry(result):
    """The first entry in the thread: the result as Markdown that reads
    well aloud and in every app."""
    parts = ["### What came back", _plain(result["answer"])]
    if result.get("why"):
        parts.append(f"{_plain(result['why'])} Loore stopped searching "
                     "there; this is what it had by then.")
    if result.get("sure"):
        parts.append("**How sure this is.** " + _plain(result["sure"]))
    if result.get("details"):
        parts.append("**In more detail**\n\n" + "\n".join(
            _escaped_lines(result["details"])))
    if result.get("findings"):
        parts.append("**What it rests on**")
        # Said once for all of them; a sentence that isn't there, or that
        # couldn't be checked, always has its own line.
        there = sum(f.get("found") == THERE for f in result["findings"])
        if there > 1:
            parts.append("Loore opened these pages: " + (
                "every quoted sentence stands there."
                if there == len(result["findings"]) else
                "the quoted sentences stand there, except where it says "
                "otherwise."))
        for number, f in enumerate(result["findings"], 1):
            lines = [f"{number}. {_plain(f['claim'])}"]
            if f.get("sentence"):
                lines.append(f"“{_plain(f['sentence'])}”")
            if f.get("url"):
                lines.append(_link(f))
            if there > 1 and f.get("found") == THERE:
                pass
            elif f.get("sentence") or not f.get("url"):
                lines.append(f"*{FOUND_WORDS[f.get('found', '')]}*")
            parts.append("\n\n   ".join(lines))
    if result.get("not_found"):
        parts.append("**What wasn't found**\n\n" + "\n".join(
            f"- {_plain(t)}" for t in result["not_found"]))
    if result.get("draft"):
        parts.append("**A draft**\n\n" + "\n".join(
            "> " + line if line else ">"
            for line in _escaped_lines(result["draft"])))
    if result.get("next"):
        parts.append("**Now yours.** " + _plain(result["next"]))
    return "\n\n".join(parts)


_LIST_ITEM = re.compile(r"(-|\d+[.)])\s")


def _escaped_lines(text):
    """A text that has lines, line by line: a list stays one and ends
    where it ends (the next line would run on in its last item), a line of
    dashes doesn't turn the line above it into a heading. All three apps
    show a single line break as one."""
    lines, in_list = [], False
    for raw in text.splitlines():
        line = _plain(raw)
        if re.fullmatch(r"[-=\s]+", line):
            line = "\\" + line
        item = _LIST_ITEM.match(line) is not None
        if in_list and line and not item and not raw[0].isspace():
            lines.append("")
        in_list = item or (in_list and bool(line) and raw[0].isspace())
        lines.append(line)
    return lines


def result_for_model(result):
    """The result for the request that knows the person: as data, with
    what the code found about each sentence."""
    shown = {k: v for k, v in result.items() if v}
    shown["findings"] = [
        {**{k: v for k, v in f.items() if v and k != "found"},
         "checked": FOUND_WORDS[f.get("found", "")]}
        for f in result.get("findings") or []]
    return json.dumps(shown, ensure_ascii=False, indent=1)


def loores_words(answer):
    """The second entry from the answer of the request that knows the
    person: words only. It is the one text in which the diary and pages of
    the web come together, so nothing in it may lead anywhere. No link,
    picture or address of the model survives, known or not: every word that
    could be one is left out, and all Markdown is escaped. The result with
    its links stands right above it."""
    paragraphs = []
    for paragraph in re.split(r"\n\s*\n", (answer or "")[:MAX_DRAFT_CHARS]):
        words = [w for w in _one_line(paragraph).split(" ")
                 if not _may_be_address(w)]
        if words:
            paragraphs.append(_plain(" ".join(words)))
    return "\n\n".join(p for p in paragraphs if p)


def _may_be_address(word):
    """Whether an app could make a link of *word*: "https://...",
    "//...", "www...", "mailto:...", a mail address."""
    word = unicodedata.normalize("NFKC", word).casefold()
    return ("//" in word or "www." in word or "@" in word
            or re.search(r"[a-z][a-z0-9+.-]*:[^\s]", word) is not None)
