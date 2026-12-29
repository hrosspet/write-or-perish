"""The text about somebody's year (YEAR_V1, A.232; docs/YOUR-YEAR.md): how
the writer's answer is read, what code can prove of it, what the second
reader changes, and how the person's corrections go on into a new version.
The requests are utils/year_making, what the page shows utils/year_page.

The writer (prompts/year_write.txt) answers with a text: paragraphs, "## "
before a heading, the question on the last line. Two marks stand in it:

- ``[[12|the words]]``: the person's own words, from entry 12.
- ``{12, 40}`` after a sentence, or after two or three that can only be
  understood together: the entries it was written from.

What ends at such a mark is a *piece*. It is the least that can be missing:
when one of its entries is deleted, closed to AI or changed, the whole
piece goes, never a quote out of its sentence. So the text has no half
sentences, and nothing an entry told stays when the entry is gone. That the
rest can be read without it is the writer's task (it lets sentences that
need each other share a mark), and the second reader joins those it
overlooked.

A section, stored: {"id", "kind": "opening" | "topic" | "closing",
"heading", "paragraphs": [[piece, ...], ...], "own", "out"}; a piece:
{"text": ["...", {"node", "words"}, ...], "rests_on": {node id: ...}}, or
None where one is gone for good. *rests_on* holds the fingerprint of an
entry that is not quoted (any change of it counts), and "" for one that is:
there the words have to stand.
"""
import re

from backend.utils import year_entries as ye

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# How long the text is stands in the prompt only. These keep out what is no
# text of this kind: more sections, longer pieces, longer headings.
MAX_SECTIONS, MAX_PIECE_CHARS, MAX_HEADING_CHARS = 14, 1_500, 90
# An answer counts as the text when this share of its pieces names entries.
MIN_MARKED = 0.5
# The second reading counts as read when it answers for this share of the
# pieces; what it leaves out goes.
MIN_ANSWERED = 0.9
# How much longer than before a piece may come back from the second reader:
# it is told to repair, not to write.
CORRECTION_MARGIN, CORRECTION_ROOM = 1.5, 80
# Two sections of two versions are about the same thing when they have this
# share of the entries of the smaller one in common, and two at least.
SAME_SHARE = 0.5


# ── A model's numbers and quotes ────────────────────────────────────────

def as_list(value):
    return value if isinstance(value, list) else []


def known_numbers(value, by_number):
    """The entry numbers of a model's list that exist."""
    out = []
    for n in as_list(value):
        try:
            if int(n) in by_number:
                out.append(int(n))
        except (TypeError, ValueError):
            pass
    return out


def quote_of(raw, by_number):
    """A model's {"entry", "words"} as {"node", "words", "number"} with the
    entry's own characters, or None: no such entry, or not word for
    word."""
    if not isinstance(raw, dict):
        return None
    try:
        entry = by_number.get(int(raw.get("entry")))
    except (TypeError, ValueError):
        return None
    words = entry.quote(raw["words"]) if entry is not None \
        and isinstance(raw.get("words"), str) else None
    if words is None:
        return None
    return {"node": entry.node_id, "words": words, "number": entry.number}


def tidy(text):
    """*text* on one line, a long dash as a comma."""
    return re.sub(r"\s*\u2014\s*|\s+\u2013\s+", ", ",
                  re.sub(r"\s+", " ", text))


# ── The question ────────────────────────────────────────────────────────

# The question opens a session and stays in its thread, also when an entry it
# rests on is deleted (year_page.make_session). So it may tell nothing that
# one entry alone could have told: it rests on two at least, and it holds no
# number but the next year's (no day, no amount), no quotation marks and no
# more than four words in a row from an entry. The second reader answers for
# what code can't see: names, events, a diagnosis.
_MARKED = re.compile(r"[\"“”„‟«»‹›]|(?<!\w)['‘‚][^'’‘]+['’‘](?!\w)")
WORDS_IN_A_ROW = 5
MAX_QUESTION_CHARS = 600


def _question(text, numbers, by_number):
    """A question with the entries it rests on, each as it was read (it has
    no quotes to look for, so an edit of any of them is enough for it to
    go), or None: it names no entry, or one that is not there."""
    known = known_numbers(numbers, by_number)
    text = tidy(text).strip() if isinstance(text, str) else ""
    if not text or len(text) > MAX_QUESTION_CHARS or not known \
            or len(known) != len(numbers):
        return None
    entries = [by_number[n] for n in sorted(set(known))]
    return {"text": text, "rests_on": sorted(e.node_id for e in entries),
            "read": {str(e.node_id): e.whole for e in entries}}


def fit_to_stay(question, year, entries):
    """What code can check of the rule above."""
    text = question["text"]
    if len(question["rests_on"]) < 2 or _MARKED.search(text) or any(
            n != str(year + 1) for n in re.findall(r"\d+", text)):
        return False

    def words(t):
        return re.findall(r"\w+", t.casefold())
    own = words(text)
    runs = {" " + " ".join(own[i:i + WORDS_IN_A_ROW]) + " "
            for i in range(len(own) - WORDS_IN_A_ROW + 1)}
    return not any(run in f" {' '.join(words(e.text))} "
                   for e in entries for run in runs)


def question_holds(question, now):
    """Whether *question* rests on entries we can name and all of them
    still say what it was written from (*now*: {node id: the fingerprint
    of its whole text now})."""
    rests_on = (question or {}).get("rests_on")
    read = (question or {}).get("read") or {}
    return bool(rests_on) and all(
        n in now and read.get(str(n)) == now[n] for n in rests_on)


# ── Reading a text with marks ───────────────────────────────────────────

_TOKEN = re.compile(
    r"\[\[\s*(?P<entry>\d+)\s*\|(?P<words>.+?)\]\]"
    r"|\{\s*(?P<mark>\d+(?:\s*[,;]\s*\d+)*)\s*\}", re.S)
_END_OF_SENTENCE = re.compile(r"[.,;:!?…]*")
# Words in quotation marks without their entry's number.
_UNNUMBERED = re.compile(r"[“„«\"]([^“”„«»\"]+)[”“»\"]")
_OPENS, _CLOSES = re.compile(r"[\"“„«‚‘']\s*$"), re.compile(
    r"^(\s*[.,;:!?…]?)[\"”“»‘’']")
_QUESTION = re.compile(r"^\W*question\W*:[\s*_]*(?P<text>.*)$", re.I)


def _numbers(mark):
    return [int(n) for n in re.findall(r"\d+", mark)]


def pieces_in(paragraph):
    """The pieces of a paragraph: [{"parts": ["...", {"entry", "words"},
    ...], "numbers": [...]}]. The end without a mark is one without
    numbers."""
    out, parts, at = [], [], 0

    def close(numbers):
        nonlocal parts
        parts, whole = [], _tidied(parts)
        if whole:
            out.append({"parts": whole, "numbers": numbers})
        elif out:           # a second mark after the same sentence
            out[-1]["numbers"] += numbers
    for m in _TOKEN.finditer(paragraph):
        parts.append(paragraph[at:m.start()])
        at = m.end()
        if m["mark"] is None:
            parts.append({"entry": int(m["entry"]),
                          "words": " ".join(m["words"].split())})
            continue
        # "... on the door {106}."
        end = _END_OF_SENTENCE.match(paragraph, at)
        parts[-1] = parts[-1].rstrip() + end.group()
        at = end.end()
        close(_numbers(m["mark"]))
    parts.append(paragraph[at:])
    close([])
    return out


def _tidied(parts):
    """*parts* without empty ones and without the writer's own quotation
    marks around a quote (the page sets them); [] when no word is left."""
    out = []
    for i, part in enumerate(parts):
        if isinstance(part, dict):
            out.append(part)
            continue
        text = tidy(part)
        after = i and isinstance(parts[i - 1], dict)
        if after and out[-1].pop("marked", False):
            text = _CLOSES.sub(r"\1", text, count=1)
        if i + 1 < len(parts) and isinstance(parts[i + 1], dict) \
                and _OPENS.search(text):
            text = _OPENS.sub("", text)
            parts[i + 1]["marked"] = True
        at = 0
        for m in _UNNUMBERED.finditer(text):
            if len(m[1].strip()) >= ye.MIN_QUOTE_CHARS:
                out += [text[at:m.start()],
                        {"entry": None, "words": m[1].strip()}]
                at = m.end()
        out.append(text[at:])
    for part in out:
        if isinstance(part, dict):
            part.pop("marked", None)
    if out and isinstance(out[0], str):
        out[0] = out[0].lstrip()
    if out and isinstance(out[-1], str):
        out[-1] = out[-1].rstrip()
    return [p for p in out if p] if any(
        re.search(r"\w", _words(p)) for p in out) else []


def _words(part):
    return part if isinstance(part, str) else part["words"]


def read_text(answer):
    """The writer's *answer* as {"sections": [{"kind", "heading",
    "paragraphs"}], "question": {"text", "numbers"} | None}, or None when it
    is no such text. A question whose text is None: the person asked for
    none, in the entries "numbers" or in their AI preferences."""
    sections, question = [_section(None)], None
    lines = (answer or "").strip().splitlines()
    while lines and not lines[-1].strip(" `*_"):
        lines.pop()
    last = _QUESTION.match(lines[-1].strip()) if lines else None
    if last:
        lines.pop()
        asked = pieces_in(last["text"])
        text = " ".join("".join(map(_words, p["parts"])) for p in asked)
        if text:
            none = re.sub(r"\W", "", text).casefold() == "none"
            question = {"text": None if none else text,
                        "numbers": [n for p in asked for n in p["numbers"]]}
    for block in re.split(r"\n\s*\n|\n(?=#)", "\n".join(lines)):
        block = block.strip()
        head = re.match(r"(#+)\s*(.*)", block)
        if head:
            if len(head[1]) > 1:
                sections.append(_section(
                    tidy(head[2]).strip(" *_#")[:MAX_HEADING_CHARS]))
            block = block[head.end():].strip()   # "# Your 2026" is left out
        pieces = pieces_in(block) if block else []
        if pieces:
            sections[-1]["paragraphs"].append(pieces)
    sections = [s for s in sections if s["paragraphs"]][:MAX_SECTIONS]
    pieces = [p for s in sections for p in _pieces(s)]
    marked = [p for p in pieces if p["numbers"] or any(
        isinstance(part, dict) for part in p["parts"])]
    if not any(s["heading"] for s in sections) \
            or len(marked) < MIN_MARKED * len(pieces):
        return None
    topics = [s for s in sections if s["heading"]]
    if len(topics) > 1:
        topics[-1]["kind"] = "closing"
    return {"sections": sections, "question": question}


def _section(heading):
    return {"kind": "topic" if heading else "opening", "heading": heading,
            "paragraphs": []}


def _pieces(section):
    return [p for paragraph in section["paragraphs"] for p in paragraph
            if p is not None]


# ── What code can prove ─────────────────────────────────────────────────

def _entry_with(part, piece, by_number):
    """The entry in which the words of a quote stand: the one it names,
    another one of its piece, or the only one of all. A wrong number beside
    the right words is put right."""
    near = [part["entry"], *piece["numbers"]]
    for n in near:
        if n in by_number and by_number[n].quote(part["words"]):
            return by_number[n]
    found = [e for e in by_number.values() if e.quote(part["words"])]
    return found[0] if len(found) == 1 else None


def looked_up(piece, by_number):
    """*piece* with every quote and every number of it looked up in the
    entries: the quotes in the entry's own characters, and ``faults``, what
    is wrong, as sentences. With one of them the piece cannot stay."""
    faults, parts, numbers = [], [], set(piece["numbers"])
    for part in piece["parts"]:
        if isinstance(part, dict):
            entry = _entry_with(part, piece, by_number)
            numbers.add(entry.number if entry else part["entry"])
            if entry is not None:
                part = {"entry": entry.number,
                        "words": entry.quote(part["words"])}
            elif any(ye.locate(part["words"], by_number[n].text)
                     for n in numbers if n in by_number):
                faults.append(f"the words \"{part['words']}\" stand in an "
                              "entry that holds other people's words too: "
                              "tell it without a quote")
            else:
                faults.append(f"the words \"{part['words']}\" do not stand "
                              "like this in the entry")
        parts.append(part)
    numbers.discard(None)
    gone = sorted(n for n in numbers if n not in by_number)
    if gone:
        faults.append("there is no entry "
                      + ", ".join(map(str, gone)) + " among those you see")
    if not numbers:
        faults.append("it names no entry")
    if len("".join(map(_words, parts))) > MAX_PIECE_CHARS:
        faults.append("it is too long for one piece")
    return {**piece, "parts": parts, "numbers": sorted(numbers),
            "faults": faults}


_MONTHS = ("January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December")
_MONTH = "|".join(_MONTHS)
_DAY = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? ({_MONTH})\b"
    rf"|\b({_MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?\b(?! ?%)")
# "May" and "March" are words too: a month alone counts after one of these.
_IN_MONTH = re.compile(
    rf"\b(?i:in|since|until|till|by|from|of|after|before|between|and|"
    rf"through|early|late|mid|this|last|to|during)[ -]({_MONTH})\b")


def _doubtful_dates(piece, by_number):
    """The dates a piece names that are the date of none of its entries
    and stand in none of them. A fair text has some ("until August"), so
    the second reader is told of them and decides. English names of months
    only."""
    entries = [by_number[n] for n in piece["numbers"] if n in by_number]
    said = "".join(p for p in piece["parts"] if isinstance(p, str))
    words = " ".join(e.text for e in entries).casefold()
    days = {(e.when.day, _MONTHS[e.when.month - 1]) for e in entries}
    out = []
    for m in _DAY.finditer(said):
        if (int(m[1] or m[4]), m[2] or m[3]) not in days \
                and m[0].casefold() not in words:
            out.append(m[0])
    return out + [
        m[1] for m in _IN_MONTH.finditer(_DAY.sub("", said))
        if m[1] not in {month for _d, month in days}
        and m[1].casefold() not in words]


# ── The second reading ──────────────────────────────────────────────────

def draft_from(read, by_number):
    """What ``read_text`` gave, looked up in the entries it was written
    from, its pieces numbered through."""
    n = 0
    for section in read["sections"]:
        for i, paragraph in enumerate(section["paragraphs"]):
            section["paragraphs"][i] = [
                {**looked_up(p, by_number), "n": (n := n + 1)}
                for p in paragraph]
    question = read["question"] or {"text": "", "numbers": []}
    return {"sections": read["sections"],
            "question": _question(question["text"], question["numbers"],
                                  by_number),
            # The entries in which the person asked for none; [] when the
            # writer names none of them, None when there may be one.
            "no_question": known_numbers(question["numbers"], by_number)
            if question["text"] is None else None}


def _kept(sections, keep):
    """*sections* with ``keep(piece)`` (a piece, or None: it goes) for each
    of their pieces, without the places of pieces gone before and without
    what is empty then."""
    out = []
    for s in sections:
        paragraphs = [kept for paragraph in s["paragraphs"] if (kept := [
            k for p in paragraph
            if p is not None and (k := keep(p)) is not None])]
        if paragraphs:
            out.append({**s, "paragraphs": paragraphs})
    return out


def only_from(draft, by_number):
    """*draft* without the pieces that were written from an entry that is
    no longer there, or quote words that no longer stand in it: they are
    in no later request. What never stood there keeps its fault, for the
    second reader."""
    def still(piece):
        now = looked_up(piece, by_number)
        return now if len(now["faults"]) <= len(piece["faults"]) else None
    question = draft["question"]
    if not question_holds(question, {
            e.node_id: e.whole for e in by_number.values()}):
        question = None
    return {**draft, "sections": _kept(draft["sections"], still),
            "question": question}


def _with_marks(piece):
    return "".join(p if isinstance(p, str) else
                   f"[[{p['entry'] or '?'}|{p['words']}]]"
                   for p in piece["parts"]) + (
        " {" + ", ".join(map(str, piece["numbers"])) + "}")


def draft_for_reader(draft, by_number):
    """The draft as the second reader gets it: each piece with its number
    and its marks, and below it what code found."""
    out = []
    for s in draft["sections"]:
        if s["heading"]:
            out.append("## " + s["heading"])
        for paragraph in s["paragraphs"]:
            lines = []
            for p in paragraph:
                lines.append(f"({p['n']}) {_with_marks(p)}")
                lines += [f"    Wrong in ({p['n']}): {fault}."
                          for fault in p["faults"]]
                lines += [f"    Look at the date in ({p['n']}): {date} is "
                          "the date of none of its entries."
                          for date in _doubtful_dates(p, by_number)]
            out.append("\n".join(lines))
    if draft["question"]:
        out.append("Question: " + draft["question"]["text"])
    return "\n\n".join(out)


def _said_of(verdict):
    """{number of a piece: what the second reader says of it}."""
    pieces = verdict.get("pieces")
    return {int(k): v.strip() for k, v in pieces.items()
            if str(k).isdecimal() and isinstance(v, str)
            } if isinstance(pieces, dict) else {}


def answers_for(draft, verdict):
    """Whether a second reading answers for the draft: for MIN_ANSWERED of
    its pieces at least."""
    asked = {p["n"] for s in draft["sections"] for p in _pieces(s)}
    return len(asked & set(_said_of(verdict))) >= MIN_ANSWERED * len(asked)


def _repaired(piece, said):
    """What the second reader's *said* makes of *piece*: a list of
    pieces, [] when it goes."""
    if said is None or said.casefold().strip(" .") == "out":
        return []
    if said.casefold().strip(" .") == "ok":
        return [piece]
    new = pieces_in(said)
    before = len("".join(map(_words, piece["parts"])))
    if sum(len(_words(p)) for n in new for p in n["parts"]) \
            > before * CORRECTION_MARGIN + CORRECTION_ROOM:
        return []
    return [{**n, "n": piece["n"],
             "numbers": n["numbers"] or piece["numbers"]} for n in new]


def _joined(paragraph, pairs):
    """The pieces of a paragraph in groups: neighbours the second reader
    joined (*pairs* of their numbers) are in one."""
    groups = []
    for p in paragraph:
        if groups and (groups[-1][-1]["n"], p["n"]) in pairs:
            groups[-1].append(p)
        else:
            groups.append([p])
    return groups


def _as_one(pieces):
    """Joined pieces as one: they stay together or go together."""
    if len(pieces) == 1:
        return pieces[0]
    parts = []
    for p in pieces:
        parts += ([" "] if parts else []) + p["parts"]
    return {**pieces[0], "parts": parts,
            "numbers": sorted({n for p in pieces for n in p["numbers"]})}


def after_second_reader(draft, verdict, by_number, year):
    """The *draft* of *year* as the second reader leaves it. A piece it
    says nothing about goes, and so does one that still has a fault: it was
    told of it. Of pieces it joined, none stays without the others."""
    said = _said_of(verdict)
    known = {p["n"] for s in draft["sections"] for p in _pieces(s)}
    joins = [known_numbers(some, known) for some in as_list(
        verdict.get("join"))]
    pairs = {(n, n + 1) for some in joins if some
             for n in range(min(some), max(some))}
    sections = []
    for s in draft["sections"]:
        paragraphs = []
        for paragraph in s["paragraphs"]:
            kept = []
            for group in _joined(paragraph, pairs):
                new = [_repaired(p, said.get(p["n"])) for p in group]
                whole = [looked_up(p, by_number) for some in new
                         for p in some]
                if not all(new) or any(p["faults"] for p in whole):
                    if len(group) > 1:
                        continue
                    whole = [p for p in whole if not p["faults"]]
                kept += [_as_one(whole)] if len(group) > 1 else whole
            if kept:
                paragraphs.append(kept)
        if paragraphs:
            sections.append({**s, "paragraphs": paragraphs})
    return {**draft, "sections": sections, "question": _judged(
        draft["question"], verdict.get("question"), by_number, year)}


def _judged(question, new, by_number, year):
    """The question after the second reading, which says once more which
    entries it speaks of, and that it holds no quote, no name and nothing
    told by one entry alone. One of which it does not say all of this
    goes."""
    if not question or not isinstance(new, dict) or not all(
            new.get(k) is False for k in ("quotes", "names", "tells")):
        return None
    numbers = {e.node_id: n for n, e in by_number.items()}
    before = [numbers.get(node) for node in question["rests_on"]]
    text = new.get("text") or question["text"]
    if not isinstance(text, str) or len(text) > \
            len(question["text"]) * CORRECTION_MARGIN + CORRECTION_ROOM \
            or not as_list(new.get("rests_on")):
        return None
    question = _question(text, before + new["rests_on"], by_number)
    return question if question and fit_to_stay(
        question, year, by_number.values()) else None


def to_store(sections, by_number):
    """The sections of a finished draft as they are stored."""
    def stored(piece):
        quoted = {p["entry"] for p in piece["parts"] if isinstance(p, dict)}
        return {
            "text": [p if isinstance(p, str) else {
                "node": by_number[p["entry"]].node_id, "words": p["words"]}
                for p in piece["parts"]],
            "rests_on": {str(by_number[n].node_id): "" if n in quoted
                         else by_number[n].whole for n in piece["numbers"]}}
    return [{**s, "own": None, "out": None} for s in _kept(sections, stored)]


# ── The person's corrections go on ──────────────────────────────────────

def nodes_of(section):
    """The ids of the entries a stored section was written from."""
    return {int(n) for p in _pieces(section) for n in p["rests_on"]}


def quotes_of(section):
    return [q for p in _pieces(section) for q in p["text"]
            if isinstance(q, dict)]


def is_corrected(section):
    """Whether the person changed it or took it out."""
    return bool(section.get("own") or section.get("out"))


def corrected(sections):
    return [s for s in sections if is_corrected(s)]


def _likeness(a, b):
    """How much two sections of two versions are about the same thing, 0
    when they are not: the opening and the closing always, a topic with
    the same heading, or with enough of the same entries."""
    if a["kind"] != b["kind"]:
        return 0
    if a["kind"] != "topic" or (a["heading"] and a["heading"].casefold()
                                == (b["heading"] or "").casefold()):
        return 2
    x, y = nodes_of(a), nodes_of(b)
    share = len(x & y) / max(1, min(len(x), len(y)))
    return share if len(x & y) > 1 and share >= SAME_SHARE else 0


def is_same(a, b):
    return _likeness(a, b) > 0


def _same_place(section, sections):
    """The index of the one of *sections* most like *section*, or None."""
    best = max(range(len(sections)), default=None,
               key=lambda i: _likeness(section, sections[i]))
    return best if best is not None and _likeness(
        section, sections[best]) else None


def corrections_note(kept, is_whole):
    """What the writer and the second reader are told about them. A
    section written from an entry that may no longer be read (*is_whole*
    says so) is not named, nor what the person wrote about it."""
    lines = []
    for s in kept:
        if not is_whole(s):
            continue
        name = f"The section \"{s['heading']}\"" if s["heading"] \
            else "The opening"
        quotes = " / ".join(f"\"{q['words']}\"" for q in quotes_of(s)[:4])
        if quotes:
            name += f" (it quoted {quotes})"
        if s.get("out"):
            lines.append(f"- {name}: they took it out. What it was about is "
                         "told nowhere in the text.")
        else:
            lines.append(f"- {name}: they wrote how it was: "
                         f"\"{s['own']['text']}\" This stands in the text as "
                         "it is, in its place. There is no other section "
                         "about it, and nothing contradicts it.")
    if not lines:
        return ""
    return ("The person corrected an earlier text about this year. They are "
            "right:\n" + "\n".join(lines) + "\n\n")


def _without_taken_out(sections, kept):
    """*sections* without the pieces that quote what the person took out
    of an earlier version, in whichever section they stand now. The *kept*
    ones and those the person corrected stay as they are."""
    gone = [q for s in kept if s.get("out") for q in quotes_of(s)]

    def stays(piece):
        return None if any(
            q["node"] == g["node"] and (
                q["words"] in g["words"] or g["words"] in q["words"])
            for q in piece["text"] if isinstance(q, dict)
            for g in gone) else piece
    out = []
    for s in sections:
        out += [s] if not gone or is_corrected(s) or any(
            s is k for k in kept) else _kept([s], stays)
    return out


def _put(section, at, sections):
    """Put *section* into *sections* at *at*, the opening first and the
    closing last."""
    first = bool(sections) and sections[0]["kind"] == "opening"
    last = len(sections) - (bool(sections)
                            and sections[-1]["kind"] == "closing")
    at = {"opening": 0, "closing": len(sections)}.get(
        section["kind"], min(max(at, int(first)), max(last, int(first))))
    sections.insert(at, section)


def assemble(new, earlier, stays=is_corrected):
    """The *new* sections with those of the version before (*earlier*) that
    stay, the person's corrections, each in the place of the one about the
    same thing, or where it stood. Ids are new, in order."""
    kept, out = [s for s in earlier if stays(s)], list(new)
    for i, s in enumerate(earlier):
        if not any(s is k for k in kept):
            continue
        same = _same_place(s, out)
        if same is None:
            _put(s, i, out)
        else:
            out[same] = s
    return [{**s, "id": f"s{n}"} for n, s in enumerate(
        _without_taken_out(out, kept), 1)]


def carried_over(sections, s):
    """*sections* of the newest version with *s*, a section the person just
    corrected in an earlier one, in the place of the one about the same
    thing. The others keep their ids: somebody may be writing about one of
    them."""
    same = _same_place(s, sections)
    if not is_corrected(s):     # taken back: Loore's words, or put back
        return [{**x, "own": None, "out": None} if i == same else x
                for i, x in enumerate(sections)]
    number = 1 + max((int(x["id"][1:]) for x in sections), default=0)
    out = list(sections)
    if same is not None:
        s = {**s, "id": out.pop(same)["id"]}
    else:
        same, s = int(s["id"][1:]) - 1, {**s, "id": f"s{number}"}
    _put(s, same, out)
    return _without_taken_out(out, [s])
