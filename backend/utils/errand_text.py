"""An errand's texts (A.240; docs/ERRANDS.md): its prompts, the note as one
text, the model's answer as data, and the result as the entry the person
reads. Only words: nothing here asks a model or the database."""
import json
import os
import re
import secrets
import unicodedata
from urllib.parse import quote, urlsplit, urlunsplit

from backend.utils.errand_quotes import (
    CUT, GIVEN, NOT_THERE, THERE, UNREAD)

# What the models may return, cut to what is shown. The prompts ask for
# less; these only keep a runaway answer small.
MAX_FINDINGS = 8
MAX_LEFT_OUT = 6
MAX_QUESTIONS = 2
MAX_SENTENCE_CHARS = 800        # a quote of two sentences has about 550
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


def mark():
    """A word made for one request, for the lines between which a text of
    other people stands: nothing in that text can know it, so nothing in it
    can end it."""
    return secrets.token_hex(4)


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
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


# How much longer than its limit a text may be before what can't be seen is
# taken out of it. What is over that is never looked at.
RAW_TIMES = 4


def _text(value, most=MAX_TEXT_CHARS):
    if not isinstance(value, str):
        return ""
    return seen_text(value[:RAW_TIMES * most])[:most].strip()


# ── What one can see ────────────────────────────────────────────────────

# Characters that show nothing and can carry a text all the same. First the
# standard's own list (the property Default_Ignorable_Code_Point of Unicode
# 17: soft hyphen, zero-width and direction marks, fillers, variation
# selectors, the tag characters from U+E0000), which Python doesn't have.
# The general categories do the rest in ``_shows``.
_IGNORABLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff"
    "\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")
_BLANK = "\u2800"        # a Braille sign without a dot
_NON_JOINER, _JOINER = "\u200c", "\u200d"
_AS_PICTURE, _KEYCAP = "\ufe0f", "\u20e3"


def seen_text(text):
    """*text* as somebody reads it, with nothing in it that can't be seen:
    a note goes out word for word, so it may hold no more than the page
    shows. Left out are the characters above, every control and format
    character (categories Cc and Cf) and what is no character at all (Cs,
    Cn); every kind of space becomes a plain one, every kind of line end a
    line break, and spaces at the end of a line go. The two zero-width
    joiners stay where the standard says a script needs them (RFC 5892,
    A.1 and A.2: after a virama, between joining letters), the second also
    between two pictures (one family of an emoji), and one variation
    selector after a sign or before a keycap."""
    kept = []
    text = re.sub("\r\n?|[\x0b\x0c\x85\u2028\u2029]", "\n", text)
    for at, char in enumerate(text):
        if char == "\n" or char == "\t" or _shows(text, at, kept):
            kept.append(char)
        elif char == _BLANK or unicodedata.category(char) == "Zs":
            kept.append(" ")
    return "\n".join(line.rstrip(" \t")
                     for line in "".join(kept).split("\n")).strip()


def _shows(text, at, kept):
    char = text[at]
    if char.isascii():
        return " " <= char <= "~"
    following = text[at + 1:at + 2]
    if char in (_NON_JOINER, _JOINER):
        return _joins(text, at) or (
            char == _JOINER and _picture(following)
            and any(_picture(c) for c in kept[-2:]))
    if char == _AS_PICTURE:
        return _picture("".join(kept[-1:])) or following == _KEYCAP
    return (not _IGNORABLE.match(char) and char != _BLANK
            and unicodedata.category(char) not in
            ("Cc", "Cf", "Cs", "Cn", "Zs"))


def _joins(text, at):
    import idna
    first = max(0, at - 8)      # the marks between two letters are few
    try:
        return idna.core.valid_contextj(text[first:at + 9], at - first)
    except (ValueError, idna.IDNAError):    # beside no known character
        return False


def _picture(char):
    """An emoji or another sign, or the skin colour behind one."""
    return bool(char) and unicodedata.category(char) in ("So", "Sm", "Sk")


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
    text = seen_text(note_text(note))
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
        # Every run of spaces is tried from its beginning only.
        bring = re.sub(r"(?<!\s)\s+(?=[2-9][.)]\s)", "\n", bring)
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


def _quote(value):
    """A quoted sentence, or two. A longer one ends behind a word and says
    so: what is left of it is looked up on the page like any other. Never
    behind a hyphen, with which a PDF may only divide a word. Where no
    space comes for long (a language without them), behind a mark; one
    long word is no quote."""
    text = _text(value, 2 * MAX_SENTENCE_CHARS)
    if len(text) <= MAX_SENTENCE_CHARS:
        return text
    most = MAX_SENTENCE_CHARS - len(CUT)
    ends = range(most, most // 2, -1)
    end = next((at for at in ends if text[at].isspace()
                and not _dash(text[at - 1]) and not _dash(text[at + 1])),
               None) or next((at for at in ends if not (
                   text[at - 1].isalnum() or _dash(text[at - 1]))), 0)
    return text[:end].rstrip() + CUT if end else ""


def _dash(char):
    return unicodedata.category(char) == "Pd" or char == "\u2212"


def read_result(answer):
    """The result as data, or None when *answer* holds none. It is paid
    for: a field that has another form than it should is left out, and the
    rest is read (``_text``, ``_texts`` and ``address`` take anything)."""
    data = json_in(answer)
    if data is None or not _text(data.get("answer")):
        return None
    findings, given = [], data.get("findings")
    for item in given if isinstance(given, list) else [given]:
        if not isinstance(item, dict) or not _text(item.get("claim")):
            continue
        findings.append({
            "claim": _text(item.get("claim")), "url": address(item.get("url")),
            "title": _text(item.get("title"), 300),
            "sentence": _quote(item.get("sentence"))})
    return {"answer": _text(data["answer"]), "sure": _text(data.get("sure")),
            "findings": findings[:MAX_FINDINGS],
            "details": _text(data.get("details"), MAX_DRAFT_CHARS),
            "not_found": _texts(data.get("not_found"), MAX_FINDINGS),
            "draft": _text(data.get("draft"), MAX_DRAFT_CHARS),
            "next": _text(data.get("next"))}


# ── The second reading ──────────────────────────────────────────────────

CHANGEABLE = ("answer", "sure", "details", "not_found", "draft", "next")
MAX_OBJECTIONS = 4


def read_changes(answer):
    """What the second reading of a result wants changed, or None when
    *answer* doesn't say it."""
    data = json_in(answer)
    if data is None or not {"objections", "change", "drop_findings",
                            "add_findings"} & set(data):
        return None

    def of(kind, name):
        value = data.get(name)
        return value if isinstance(value, kind) else kind()
    change = {k: v for k, v in of(dict, "change").items() if k in CHANGEABLE}
    if not _text(change.get("answer")):
        change.pop("answer", None)      # an empty answer is no answer
    # Read as a result is read, so that the same limits hold.
    whole = read_result(json.dumps(
        {"answer": "-", **change, "findings": of(list, "add_findings")}))
    return {
        "objections": _texts(data.get("objections"), MAX_OBJECTIONS),
        # "" or [] empties a field; what can't be read changes nothing.
        "change": {k: whole[k] for k, v in change.items()
                   if whole[k] or v in ("", [])},
        "drop": sorted({n for n in of(list, "drop_findings")
                        if type(n) is int and n > 0}),
        "add": whole["findings"]}


def merged(result, changes):
    """*result* with *changes* in it, and under ``reread`` what the second
    reading found and what stood there before."""
    old, drop = result["findings"], changes["drop"]
    return {
        **result, **changes["change"],
        "findings": ([f for n, f in enumerate(old, 1) if n not in drop]
                     + changes["add"])[:MAX_FINDINGS],
        "reread": {
            "objections": changes["objections"],
            "before": {k: result[k] for k, v in changes["change"].items()
                       if result[k] != v},
            "dropped": [f for n, f in enumerate(old, 1) if n in drop]}}


# Why there was no second reading.
ONCE = {
    "money": "Loore read this answer only once: a second look at its pages "
             "would have cost more than one errand may.",
    "capped": "Loore read this answer only once: this month's AI usage is "
              "used up.",
    "ai_off": "Loore read this answer only once, because AI was switched off "
              "for this session meanwhile.",
    "broken": "Loore read this answer only once: the second look at its "
              "pages broke off.",
    "unreadable": "Loore read this answer only once: the second look at its "
                  "pages gave nothing it could use.",
    "stopped": "You stopped before Loore had read this a second time.",
}


# What the page and the entry say about a quoted sentence.
# In the place of Loore's own words, when they can't come.
ALONE = "Loore hasn't compared this with your entries."
FOUND_WORDS = {
    THERE: "Loore opened the page: the sentence stands there.",
    UNREAD: "Loore couldn't open the page to check the sentence.",
    GIVEN: "Loore couldn't open the page. The sentence stands in the text "
           "that the model's provider read there.",
    NOT_THERE: "Loore opened the page and did not find this sentence there.",
    "": "From the model's own knowledge, without a page.",
}


def _one_line(text):
    return re.sub(r"\s+", " ", text).strip()


def _plain(text):
    """Text of a model or a page as one line of Markdown that is only
    words: every character that could begin a link, a picture, a heading,
    code or an entity is escaped, {quote:12} and the like, Loore's own
    markers, lose their braces, and a line of colons, which would open a
    card for sharing (``:::share``), stays a line of colons."""
    text = _one_line(text).replace("{", "(").replace("}", ")")
    text = re.sub(r"([\\`*_\[\]<>|&~#])", r"\\\1", text)
    return re.sub(r"^:::", r"\\:::", text)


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


def step_host(step):
    """How the page of a step in the trail is named."""
    return host(step["url"]) + part_of(step) if step.get("url") else ""


def part_of(step):
    """Which part of a long PDF a step in the trail read."""
    return (f", part {step['part']} of {step['parts']}"
            if step.get("parts") else "")


def remarks(result):
    """What has to be said beside the answer, as plain sentences: they stand
    directly under it in the session and on the errand's page, before
    anything that a page folds away."""
    said = []
    if result.get("why"):
        said.append(f"{_one_line(result['why'])} Loore stopped searching "
                    "there; this is what it had by then.")
    if result.get("once"):
        said.append(ONCE[result["once"]])
    missing = sum(f.get("found") == NOT_THERE
                  for f in result.get("findings") or ())
    if missing:
        said.append(
            f"Loore did not find {missing} of the quoted sentences on "
            f"{'its page' if missing == 1 else 'their pages'}.")
    return said


def result_entry(result):
    """The first entry in the thread: the result as Markdown that reads
    well aloud and in every app. What comes before the first heading in bold
    is the answer; on the web Loore's own words stand under it, then the
    rest, its long parts folded (frontend/src/utils/errands.js)."""
    parts = ["### What came back", _plain(result["answer"]),
             *map(_plain, remarks(result))]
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
    shown = {k: v for k, v in result.items() if v and k != "reread"}
    if result.get("once"):
        shown["once"] = ONCE[result["once"]]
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
            or _has_scheme(word))


def _has_scheme(word):
    """Whether *word* has a letter, then letters, figures and "+.-", then a
    colon that something follows. Every character is looked at once; a
    pattern would begin anew at every letter."""
    allowed, start = "abcdefghijklmnopqrstuvwxyz0123456789+.-", 0
    while (at := word.find(":", start)) not in (-1, len(word) - 1):
        run = word[start:at]
        run = run[len(run.rstrip(allowed)):]
        if not word[at + 1].isspace() and any("a" <= c <= "z" for c in run):
            return True
        start = at + 1
    return False
