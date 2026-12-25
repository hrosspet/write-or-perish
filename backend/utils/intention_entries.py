"""The entries of an intentions document, and the edits the Intentions
page makes to one of them.

The document is free Markdown that a person, a conversation and an
inference run all write (``# Endorsed`` / ``# Inferred``, ``## name``
entries, an italic status line, one to three sentences, notes as
bullets). Its entries have no ids. This module reads it line by line, as
the page does (frontend/src/utils/intentions.js), and names an entry by
what it says: ``Entry.key`` is a digest of its exact text, its group, and
which of how many equal ones it is. An entry that reads differently by one
character has another key, so a button pressed on an older copy of the
page never lands on an entry that merely looks alike
(utils/intention_page refuses it).

Text in, text out: no database, no model.
"""
import hashlib
import re
from dataclasses import dataclass

ENDORSED, INFERRED = "endorsed", "inferred"
_TITLES = {ENDORSED: "# Endorsed", INFERRED: "# Inferred"}

# INTRODUCED NUMBER (heuristic, 2026-12-22): how much of an entry's first
# sentence is kept to say what was deleted. The sentences Loore writes are
# shorter.
FIRST_SENTENCE_CHARS = 300

# The page's own patterns.
_H2 = re.compile(r"^##\s+(.+)")
_H1 = re.compile(r"^#\s+(.+)")
_ITALIC = re.compile(r"^(?:\*(.+)\*|_(.+)_)$")
_NOTE = re.compile(r"^\s*[-*]\s+(.+)")

# What is no plain sentence of an entry. Notes, with whatever follows them
# without a blank line: bullets (the quotes, "noticed from" and the dated
# notes), numbered lists, quoted lines, and the same notes written without
# their bullet.
_NOTE_LINE = re.compile(
    r"^\s*(?:[-*+•]\s|\d{1,3}[.)]\s|>"
    r"|[*_]{0,2}(?:in (?:their|his|her|my|your)(?: own)? words\b"
    r"|noticed\b|evidenced\b|held since\b|\d{4}-\d{2}(?:-\d{2})?\b"
    r"|\d{1,2}[./] ?\d{1,2}[./] ?\d{2,4}\b))", re.IGNORECASE)
# And single lines: deeper headings, fences, tables, comments, rules, the
# second paragraph of a note (indented).
_OTHER_LINE = re.compile(
    r"^(?:\s*(?:#|```|~~~|\||<!--|(?:[-*_] ?){3,}$)|\t| {2})")
_SENTENCE_END = re.compile(r"[.!?…][\"”’')\]]*\s")

_UNCONFIRMED = re.compile(
    r"\b(?:inferred|unconfirmed)\b"
    r"(?:[\s,;/—–-]*(?:(?:and|but)\s+)?\b(?:inferred|unconfirmed)\b)*",
    re.IGNORECASE)
_SETTLED = re.compile(r"\b(?:active|fulfilled|released)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Entry:
    """One ``## `` entry. ``start`` and ``end``: its lines in the document
    (``end`` is the line after it; the blank lines under it are its)."""
    name: str
    status: str
    section: str
    kind: str       # ENDORSED, INFERRED, or None: a group of their own
    block: str      # its exact lines, without the blank ones under it
    start: int
    end: int
    key: str

    @property
    def sentences(self):
        """Its plain sentences, in paragraphs."""
        return _sentences(self.block)

    @property
    def text(self):
        """What publishing it starts from: the name, then its plain
        sentences. Never its status line, its quotes, its notes."""
        return "\n\n".join(x for x in (self.name, self.sentences) if x)

    @property
    def has_notes(self):
        """Whether the page shows more of it than ``text`` and its status:
        quotes, dated notes, a list."""
        lines = self.block.split("\n")
        status = _status_line(lines)
        own = [line for i, line in enumerate(lines[1:], 1)
               if i != status and re.search(r"\w", line)]
        return len(own) > sum(1 for line in self.sentences.split("\n")
                              if re.search(r"\w", line))

    @property
    def first_sentence(self):
        text = " ".join(self.sentences.split())
        end = _SENTENCE_END.search(text)
        text = text[:end.end()].rstrip() if end else text
        if len(text) > FIRST_SENTENCE_CHARS:
            text = text[:FIRST_SENTENCE_CHARS].rsplit(" ", 1)[0] + "…"
        return text


def _kind(section, status):
    status = status.casefold()
    if (section.casefold().startswith(INFERRED) or "inferred" in status
            or "unconfirmed" in status):
        return INFERRED
    return ENDORSED if section.casefold().startswith(ENDORSED) else None


def _status_line(lines):
    """The index of an entry's status line among its *lines*, or None: the
    first line under the name that is neither blank nor a note, when all
    of it is in italics."""
    for i, line in enumerate(lines[1:], 1):
        if line.strip() and not _NOTE.match(line):
            return i if _ITALIC.match(line.strip()) else None
    return None


def _status(lines):
    at = _status_line(lines)
    return lines[at].strip()[1:-1].strip() if at is not None else ""


def _sentences(block):
    paragraphs, current, note = [], [], False
    for line in block.split("\n")[1:]:
        if not line.strip():
            paragraphs.append(current)
            current, note = [], False
        elif _ITALIC.match(line.strip()) or _OTHER_LINE.match(line):
            continue
        elif _NOTE_LINE.match(line):
            note = True
        elif not note:
            current.append(line.strip())
    paragraphs.append(current)
    return "\n\n".join("\n".join(p) for p in paragraphs if p)


def parse(text):
    """The document's entries, in order."""
    lines = (text or "").split("\n")
    found, section, start, name = [], "", None, ""

    def close(end):
        if start is None:
            return
        last = end
        while not lines[last - 1].strip():
            last -= 1
        own = lines[start:last]
        status = _status(own)
        found.append(dict(
            name=name, status=status, section=section,
            kind=_kind(section, status), block="\n".join(own),
            start=start, end=end))

    for i, line in enumerate(lines):
        h2, h1 = _H2.match(line), _H1.match(line)
        if h2:
            close(i)
            start, name = i, h2.group(1).strip()
        elif h1:
            close(i)
            start, section = None, h1.group(1).strip()
    close(len(lines))

    totals, seen, entries = {}, {}, []
    for e in found:
        same = e["kind"], e["block"]
        totals[same] = totals.get(same, 0) + 1
    for e in found:
        same = e["kind"], e["block"]
        seen[same] = seen.get(same, 0) + 1
        key = hashlib.sha256("\0".join(
            (str(e["kind"]), str(seen[same]), str(totals[same]), e["block"])
        ).encode("utf-8")).hexdigest()[:32]
        entries.append(Entry(**e, key=key))
    return entries


def find(text, key):
    """The entry of *text* with *key*, or None: it is not there, or not as
    it was."""
    return next((e for e in parse(text) if e.key == key), None)


def normal_name(name):
    """A name for comparing: case, spacing and emphasis do not count."""
    return " ".join(re.sub(r"[*_`]", "", name or "").split()).casefold()


def names(text):
    """The names on the list, for comparing."""
    return {normal_name(e.name) for e in parse(text)}


# ── The edits ───────────────────────────────────────────────────────────

def _active_status(status):
    """*status* saying that the intention is active: "noticed 2026-03-01 —
    inferred, unconfirmed" becomes "noticed 2026-03-01 — active"."""
    first = _UNCONFIRMED.search(status)
    if first is None:
        return status if _SETTLED.search(status) else f"{status} — active"
    rest = re.sub(r"\s*\(\s*\)", "",
                  _UNCONFIRMED.sub("", status[first.end():]))
    if _SETTLED.search(status[:first.start()] + rest):
        return (status[:first.start()] + rest).strip(" ,;/—–-")
    return status[:first.start()] + "active" + rest


def _active(block):
    """*block* with an active status; nothing but the status line changes.
    An entry without one gets one."""
    lines = block.split("\n")
    at = _status_line(lines)
    if at is None:
        return "\n".join(lines[:1] + ["*active*"] + lines[1:])
    bare = lines[at].strip()
    lines[at] = lines[at].replace(
        bare, bare[0] + _active_status(bare[1:-1]) + bare[-1], 1)
    return "\n".join(lines)


def _section(lines, kind):
    """(first line, line after the last) of the first section of *kind*,
    or None."""
    start = None
    for i, line in enumerate(lines):
        h1 = _H1.match(line) if not _H2.match(line) else None
        if h1 is None:
            continue
        if start is not None:
            return start, i
        if h1.group(1).strip().casefold().startswith(kind):
            start = i
    return (start, len(lines)) if start is not None else None


def _gap(lines):
    """The blank line between two entries, where this document has them."""
    heads = [i for i, line in enumerate(lines) if i and _H2.match(line)
             and not _H1.match(lines[i - 1])]
    return [] if heads and all(lines[i - 1].strip() for i in heads) else [""]


def _add(lines, kind, block):
    """*lines* with *block* as the last entry of the section of *kind*,
    which is made when there is none: "Endorsed" before the first section,
    "Inferred" after the last."""
    gap, own = _gap(lines), block.split("\n")
    where = _section(lines, kind)
    if where is None:
        heads = [i for i, line in enumerate(lines)
                 if _H1.match(line) and not _H2.match(line)]
        if kind == ENDORSED and heads:
            return (lines[:heads[0]] + [_TITLES[kind]] + own + [""]
                    + lines[heads[0]:])
        end = len(lines)
        own = [_TITLES[kind]] + own
        gap = [""]
    else:
        end = where[1]
    last = end
    while last and not lines[last - 1].strip():
        last -= 1
    rest = lines[last:]
    if not last:
        gap = []
    if rest and rest[0].strip():
        own = own + gap
    return lines[:last] + gap + own + rest


def endorse(text, key):
    """*text* with the inferred entry *key* moved to the end of Endorsed,
    its status active and the rest of it as it was; or None when it is
    not there."""
    entry = find(text, key)
    if entry is None or entry.kind != INFERRED:
        return None
    lines = text.split("\n")
    block = _active(entry.block)
    if entry.section.casefold().startswith(ENDORSED):
        own = lines[entry.start:entry.end]
        blank = own[len(entry.block.split("\n")):]
        return "\n".join(lines[:entry.start] + block.split("\n") + blank
                         + lines[entry.end:])
    moved = "\n".join(_add(lines[:entry.start] + lines[entry.end:],
                           ENDORSED, block))
    return moved + ("\n" if text.endswith("\n")
                    and not moved.endswith("\n") else "")


def digest(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def delete(text, key):
    """(*text* without the inferred entry *key*, what ``restore`` needs to
    put it back), or None when it is not there."""
    entry = find(text, key)
    if entry is None or entry.kind != INFERRED:
        return None
    lines = text.split("\n")
    after = "\n".join(lines[:entry.start] + lines[entry.end:])
    return after, {
        "name": entry.name, "first": entry.first_sentence,
        "block": "\n".join(lines[entry.start:entry.end]),
        "line": entry.start, "after": digest(after)}


def restore(text, deleted):
    """*text* with a deleted entry back: where it stood, when the document
    is as the delete left it; else as the last one of Inferred. The text
    itself when the very same entry is on the list again."""
    text = text or ""
    block = deleted["block"]
    if digest(text) == deleted["after"]:
        if not text:
            return block
        lines = text.split("\n")
        at = deleted["line"]
        return "\n".join(lines[:at] + block.split("\n") + lines[at:])
    block = block.rstrip()
    if any(e.block == block for e in parse(text)):
        return text
    return "\n".join(_add(text.split("\n") if text else [], INFERRED, block))


def without_names(text, gone):
    """*text* without the entries whose names are in *gone*
    (``normal_name``)."""
    lines = (text or "").split("\n")
    for e in reversed(parse(text)):
        if normal_name(e.name) in gone:
            del lines[e.start:e.end]
    return "\n".join(lines)
