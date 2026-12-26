"""Which lines of an older round of profile edits a rebuild still merges
(#421, option (c); Peter, voice review 2026-11-10: "let's go with c)").

A rebuild merges every round of the user's own edits, oldest first, each
at its date (tasks/exports.next_user_merge). The newest round is
merged whole. An older round contributes only what no newer round changed:
its version without every line a newer round of the user's changed or
deleted (or inserted lines inside), and no merge at all when none of its
own changes is left. So a sentence the user added in one edit and deleted
in a later one is not brought back, while an older correction on lines the
user did not touch again still reaches the rebuilt profile.

Pure text work: no database, no model call. Lines are compared with their
whitespace collapsed, so a change of whitespace alone (spaces, blank lines)
is no change.

The rule, line by line:

- A round's changes are the lines it removed from the version it edited
  and the lines it wrote there (difflib's line diff). A line of a block
  the round replaced belongs to the whole block: the lines it removed touch
  the lines it wrote in their place, and the other way round.
- A newer round "touches" a line of the older round's version when the
  line maps onto a line the newer round removed or replaced, or onto lines
  with the place where it inserted lines strictly inside them; a line
  that a model step between them removed maps to a place, touched by a
  change at that same place. A line next to a changed line is not touched.
- The mapping: a line diff of the older version against the version the
  newer round edited, over their non-blank lines only (blank lines would
  pair paragraphs by position: review of #569). A line in an unchanged
  stretch maps onto its copy. A stretch a model step rewrote is paired line
  by line when it has as many lines on both sides; otherwise every line of
  it maps onto the whole rewritten stretch.
- Moved lines: a line is also touched when it is a line the newer round
  removed or wrote, or as similar to one as difflib's Differ counts two
  lines as versions of one: SIMILAR_LINE_RATIO over the characters of the
  whitespace-collapsed lines.
- What the merge reads: the older version without its touched lines. An
  own change whose lines are touched is dropped; none left means no merge.

This holds for a newer round written on a text that has the older one: what
is left of the older one's words is in it. Two edits that never saw each
other (#619: one was made on a rebuild's unfinished step, or in a form open
since before the other) are compared by sentences instead (below): a line of
a profile is often a whole paragraph, and what each of the two changed in it
stands in one of them only.
"""
import difflib
import re
import unicodedata
from dataclasses import dataclass, replace

# difflib.Differ's cutoff for two lines being versions of one line, applied
# as Differ applies it, to characters (of the whitespace-collapsed lines).
# Used only to find a line a newer round moved or reworded (heuristic, #421).
SIMILAR_LINE_RATIO = 0.75

_WORD = re.compile(r"\w")

# What a line of a profile begins with that is no word of it: a list's sign,
# or an item's number (``_sentences`` tells it from a date's).
_BULLET = re.compile(r"\s*(?:[-*+]\s+)?")
_ITEM = re.compile(r"(\d+)([.)])\s+(?=\S)")
# A heading is one sentence, its signs included ("#1 is my family" is none).
_HEADING = re.compile(r"\s*#{1,6}\s+\S")
# Not the profile's text: the dates above a generated one
# (utils/tokens.format_date_metadata).
_DATES = re.compile(r"\s*\[Covers (?:data through )?\d{4}-\d\d-\d\d"
                    r"(?: to \d{4}-\d\d-\d\d)?(?: \([^()]* tokens\))?"
                    r"\.?\]\s*$")

# Where a sentence may end: a full stop, a question or an exclamation mark
# (also the Arabic, Urdu and Hindi ones), with what closes after it.
_STOP = re.compile(
    r"[.!?\u2026\u061f\u06d4\u0964]+[\"'\u201d\u2019)\]*_]*(?=\s)"
    r"|[\u3002\uff01\uff1f]+[\u201d\u300d\uff09]*")
_LAST_WORD = re.compile(r"[^\s([\"'\u201c\u201e\u2018\u201a/\u2013-]*$")
_LETTERS = re.compile(r"(?:[^\W\d_]\.)*[^\W\d_]")   # J. / e.g. / s.r.o.
_MONTH = re.compile(
    r"(?:Jan(?:uary?|uar)?|Feb(?:ruary?|ruar)?|Mar(?:ch)?|M\u00e4rz"
    r"|Apr(?:il)?|Ma[yi]|Jun[ei]?|Jul[yi]?|Aug(?:ust)?|Sept?(?:ember)?"
    r"|O[ck]t(?:ober)?|Nov(?:ember)?|De[cz](?:ember)?)\b")
# Abbreviations after which the sentence goes on, whatever comes; and those
# that also end one, before a capital letter. In English, Czech and German;
# what is in neither list is no loss (``_goes_on``: None).
_BEFORE_MORE = frozenset(
    "dr mr mrs ms prof st ing mgr judr mudr mvdr phdr rndr bc doc "
    "vs cf viz approx ca cca nap\u0159 tj tzn tzv resp pop\u0159 "
    "p\u0159\u00edp bzw evtl ggf inkl sog".split())
_SHORTENED = frozenset(
    "etc no nr vol pp ed al est dept ave rd jr sr inc ltd co corp "
    "hod min sec tel atd apod aj \u010d \u010dl str odst sv max mil "
    "usw std jh jhd geb".split())
# A piece shorter than this many words stays with the one next to it when
# the point between them may stand inside a sentence (heuristic, #619).
SHORT_PIECE_WORDS = 3

# Above the sentences the user removed, in ``only_changes``.
REMOVED_BY_USER = "Removed by the user:"


def line_key(line):
    """A line compared without its whitespace: runs collapsed, ends
    stripped. A blank line's key is ""."""
    return " ".join(line.split())


def _keys(text):
    return [line_key(line) for line in (text or "").splitlines()]


def _opcodes(a, b):
    return difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


@dataclass(frozen=True)
class LineChange:
    """One line an edit removed or wrote. ``before``: the lines of the
    edited version it stands for, ``after``: those of the new version
    (half-open ranges; an empty range is a place between lines)."""
    before: tuple
    after: tuple
    key: str
    added: bool


def line_changes(before_keys, after_keys):
    """The changed lines from ``before_keys`` to ``after_keys`` (line
    keys), blank lines left out. A replaced block's removed lines stand
    for the lines written in their place, and each written line for the
    lines removed."""
    out = []
    for tag, i1, i2, j1, j2 in _opcodes(before_keys, after_keys):
        if tag == "equal":
            continue
        for i in range(i1, i2):
            if before_keys[i]:
                out.append(LineChange((i, i + 1), (j1, j2), before_keys[i],
                                      False))
        for j in range(j1, j2):
            if after_keys[j]:
                out.append(LineChange((i1, i2), (j, j + 1), after_keys[j],
                                      True))
    return out


def _place_pieces(at, ops):
    """A place between lines of a, in b: a place in an unchanged block, or
    the changed block it is in or at the edge of."""
    for tag, i1, i2, j1, j2 in ops:
        if i1 <= at <= i2:
            yield ((j1 + at - i1,) * 2 if tag == "equal" else (j1, j2))


def _range_pieces(lo, hi, ops):
    """Lines [lo, hi) of a, in b: each line of an unchanged block onto its
    copy, a line of a changed block onto the whole block, and lines b has
    inside the range."""
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            s, e = max(lo, i1), min(hi, i2)
            if s < e:
                yield (j1 + s - i1, j1 + e - i1)
        elif (i1 < hi and lo < i2) if i1 < i2 else lo < i1 < hi:
            yield (j1, j2)


def _map(region, ops):
    """``region`` (lines of a) as lines of b, through ``ops`` (a -> b)."""
    lo, hi = region
    pieces = list(_place_pieces(lo, ops) if lo == hi
                  else _range_pieces(lo, hi, ops))
    if not pieces:
        return (0, 0)
    return (min(p[0] for p in pieces), max(p[1] for p in pieces))


def _overlaps(r, q):
    """Whether two ranges of the same lines touch: they share a line; or
    one is a place strictly inside the other; or both are the same place."""
    (a, b), (c, d) = r, q
    if a < b and c < d:
        return a < d and c < b
    if a < b:
        return a < c < b
    if c < d:
        return c < a < d
    return a == c


def _similar(a, b):
    """Whether two line keys are the same line, moved or reworded: equal,
    or as similar as SIMILAR_LINE_RATIO over their characters (the ratio
    difflib's Differ uses to pair two lines)."""
    if a == b:
        return True
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return (sm.real_quick_ratio() >= SIMILAR_LINE_RATIO
            and sm.quick_ratio() >= SIMILAR_LINE_RATIO
            and sm.ratio() >= SIMILAR_LINE_RATIO)


def _nonblank_before(keys):
    """For each place 0..len(keys) between lines: how many non-blank lines
    come before it. Turns a range of lines into a range of non-blank ones."""
    out = [0]
    for key in keys:
        out.append(out[-1] + (1 if key else 0))
    return out


def _paired(ops):
    """``ops`` with every rewritten stretch that has as many lines on both
    sides split into one-line pairs. Other rewritten stretches stay whole,
    so each of their lines maps onto the whole stretch."""
    out = []
    for tag, i1, i2, j1, j2 in ops:
        if tag == "replace" and i2 - i1 == j2 - j1:
            out += [("replace", i1 + k, i1 + k + 1, j1 + k, j1 + k + 1)
                    for k in range(i2 - i1)]
        else:
            out.append((tag, i1, i2, j1, j2))
    return out


def _distinctive(key):
    """Whether a line can be told apart by its words (a line of markup
    alone, as "---", cannot)."""
    return bool(_WORD.search(key))


@dataclass
class OlderEdit:
    """``text``: what the merge reads (None: no merge); ``changes`` and
    ``kept``: the round's own changed lines, and those left; ``removed``:
    the lines of its version left out."""
    text: object
    changes: int
    kept: int
    removed: int


class _Newer:
    """A newer round's changes, and the mapping from the older version's
    lines onto the version the newer round edited. The mapping works on
    non-blank lines only: with blank lines in it, the blank lines between
    rewritten paragraphs are the only equal lines, and paragraphs pair by
    position, one off when the rewrite added or dropped a paragraph."""

    def __init__(self, older_keys, base_text, text):
        base_keys = _keys(base_text)
        self.changes = line_changes(base_keys, _keys(text))
        self.keys = [c.key for c in self.changes if _distinctive(c.key)]
        self._older = _nonblank_before(older_keys)
        base = _nonblank_before(base_keys)
        self._before = [(base[c.before[0]], base[c.before[1]])
                        for c in self.changes]
        self.ops = _paired(_opcodes([k for k in older_keys if k],
                                    [k for k in base_keys if k]))

    def touches_place(self, region):
        """Whether ``region`` (lines of the older version) maps onto lines
        this round changed."""
        lo, hi = region
        mapped = _map((self._older[lo], self._older[hi]), self.ops)
        return any(_overlaps(mapped, q) for q in self._before)


def older_edit(base_text, text, newer):
    """What a rebuild merges for an older round of the user's edits.

    ``text``: the round's version; ``base_text``: the version the round
    edited ("" when there is none, as for a profile written by hand);
    ``newer``: (base text, text) of each newer save of the user's. Returns
    an OlderEdit whose ``text`` is ``text`` itself when no line is touched,
    ``text`` without its touched lines (blank runs closed up) when some
    own change is left, and None when none is."""
    lines = (text or "").splitlines()
    keys = [line_key(line) for line in lines]
    own = line_changes(_keys(base_text), keys)
    rounds = [r for r in (_Newer(keys, b, t) for b, t in newer) if r.changes]
    newer_keys = [k for r in rounds for k in r.keys]
    similar = {}

    def same_line(key):
        if key not in similar:
            similar[key] = any(_similar(key, n) for n in newer_keys)
        return similar[key]

    def touched(region, ks):
        return (any(r.touches_place(region) for r in rounds)
                or any(same_line(k) for k in ks))

    hit = [bool(k) and touched((t, t + 1), [k] if _distinctive(k) else [])
           for t, k in enumerate(keys)]
    kept = 0
    for change in own:
        lo, hi = change.after
        if change.added:
            dropped = hit[lo]
        else:
            dropped = touched(change.after, [change.key] if _distinctive(
                change.key) else []) or any(hit[t] for t in range(lo, hi))
        kept += not dropped
    removed = sum(hit)
    if not kept:
        return OlderEdit(None, len(own), 0, removed)
    if not removed:
        return OlderEdit(text, len(own), kept, 0)
    return OlderEdit(_without(lines, hit), len(own), kept, removed)


def _without(lines, gone):
    """``lines`` without those marked ``gone``, runs of blank lines closed
    up and none at either end."""
    out = []
    for line, drop in zip(lines, gone):
        if drop or (not line.strip() and (not out or not out[-1].strip())):
            continue
        out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out)


# ── by sentences: edits that never saw each other (#619) ─────────────────

def _says_something(text):
    """Whether there is more than markup: a letter, a number, an emoji."""
    return any(c.isalnum() or unicodedata.category(c) == "So" for c in text)


def _goes_on(before, stop, after):
    """Whether the sentence goes on after ``stop``, between the texts
    ``before`` and ``after`` of one line: True, False, or None when a
    reader could not tell without knowing the words ("Mjr. Novak",
    "about 5 hrs. a day")."""
    if stop[0] in "\u3002\uff01\uff1f":
        return False
    first = next((c for c in after if c.isalnum()), "")
    if not first:       # a sign or an emoji after the last sentence
        return True
    small = first.islower() or first.isdigit()
    word = _LAST_WORD.search(before).group() if stop == "." else ""
    low = word.lower()
    if low in _BEFORE_MORE or (small and low in _SHORTENED):
        return True
    if word.isdecimal() and len(word) <= 2:     # a date, "the 2. floor"
        return True if small or _MONTH.match(after) else None
    if _LETTERS.fullmatch(word) and word != "I":    # J. / e.g. / s.r.o.
        return True if small or len(word) == 1 else None
    if small:
        return None
    if word.isalpha() and len(word) <= 4:       # Mjr. / Capt. / kpt.
        plain = unicodedata.normalize("NFD", low)
        if word[0].isupper() or not set(plain) & set("aeiouy"):
            return None
    # A script without capital letters does not show where one begins.
    return None if first.isalpha() and not first.isupper() else False


@dataclass(frozen=True)
class _Sentence:
    """Of a line: ``key`` (its words), ``start``, ``end``, and ``joined``:
    whether it may be the second half of the one before it."""
    key: str
    start: int
    end: int
    joined: bool = False


def _sentences(line):
    """The sentences of a line of a profile."""
    if _DATES.match(line):
        return []
    if _HEADING.match(line):
        return [_Sentence(line_key(line), 0, len(line))]
    start = _BULLET.match(line).end()
    item = _ITEM.match(line, start)
    if item and (item[2] == ")" or not _goes_on(
            item[1], ".", line[item.end():])):
        start = item.end()
    found, joined = [], False       # [start, end, joined]
    for stop in _STOP.finditer(line, start):
        after = line[stop.end():].lstrip()
        goes_on = _goes_on(line[start:stop.start()], stop.group(), after)
        if after and not goes_on:
            found.append([start, stop.end(), joined])
            start, joined = len(line) - len(after), goes_on is None
    found.append([start, len(line.rstrip()), joined])
    whole = found[:1]
    for piece in found[1:]:
        if piece[2] and min(len(line[i:j].split()) for i, j, _joined in (
                whole[-1], piece)) < SHORT_PIECE_WORDS:
            whole[-1][1] = piece[1]
        else:
            whole.append(piece)
    return [_Sentence(line_key(line[i:j]), i, j, joined)
            for i, j, joined in whole if _says_something(line[i:j])]


def _sentence_keys(text):
    return [s.key for line in (text or "").splitlines()
            for s in _sentences(line)]


def changed_sentences(before, after):
    """What an edit changed, from the text ``before`` to ``after``: (the
    sentences the user wrote, those they removed). One they moved is
    neither. A heading to which they only added words is not removed: its
    section is there."""
    was, now = _sentence_keys(before), _sentence_keys(after)
    written = [key for key in now if key not in was]
    longer = [key for key in written if _HEADING.match(key)]
    return written, [key for key in was if key not in now and not (
        _HEADING.match(key)
        and any(key.lstrip("# ") in heading for heading in longer))]


_UNITS = {"km", "kg", "cm", "mm"}   # written without a point


def _after_a_short_form(line, sentence):
    """Whether ``sentence`` comes after a word of ``line`` that looks
    shortened: small Latin letters after the first, and no vowel ("Mjr.",
    "hrs."). Not a name, a number, "TV", "km" or a whole word."""
    before = line[:sentence.start].rstrip()
    word = _LAST_WORD.search(before[:-1]).group()
    plain = unicodedata.normalize("NFD", word.lower())
    return (before.endswith(".") and plain[:1].isascii()
            and plain not in _UNITS
            and word[1:].islower() and not set(plain) & set("aeiouy"))


def other_halves(text, own, alone=()):
    """What is probably the other half of a sentence of ``own`` in
    ``text``, since the point between them comes after a word that looks
    shortened. Not one of ``alone``. A sentence the user deleted comes
    back by this, so it asks for more than ``joined`` does."""
    return {s.key for line in (text or "").splitlines()
            for s in _with_other_half(
                [replace(s, joined=s.joined and _after_a_short_form(line, s))
                 for s in _sentences(line)], own, alone)} - own


def removed_alone(before, after, written, removed):
    """Of the sentences ``removed`` those whose other half the user left as
    it was, so they are sentences of their own. ``written``, ``removed``:
    ``changed_sentences`` of the two texts."""
    if not removed:
        return set()
    left = set(_sentence_keys(before)).difference(
        removed, other_halves(after, set(written)))
    return other_halves(before, left).intersection(removed)


def headings_in_place(before, after):
    """The headings an edit put in another's place: {the old one's key:
    the new one's line}."""
    was, now = (before or "").splitlines(), (after or "").splitlines()
    found = {}
    for _tag, i1, i2, j1, j2 in _opcodes(_keys(before), _keys(after)):
        old, new = ([line for line in lines if _HEADING.match(line)]
                    for lines in (was[i1:i2], now[j1:j2]))
        if len(old) == len(new):
            found.update((line_key(a), b) for a, b in zip(old, new)
                         if line_key(a) != line_key(b))
    return found


def without_sentences(text, gone, instead=None):
    """``text`` without the sentences ``gone``, and without the lines of
    which nothing is left. A heading under which something stands stays,
    as ``instead`` has it (``headings_in_place``). ``text`` itself when it
    has none of them."""
    lines, empty = (text or "").splitlines(), []
    changed = False
    for i, line in enumerate(lines):
        found = [] if _HEADING.match(line) else _sentences(line)
        left = [line[s.start:s.end] for s in found if s.key not in gone]
        empty.append(bool(found) and not left)
        if len(left) < len(found):
            changed = True
            lines[i] = line[:found[0].start] + " ".join(left)
    under = False       # whether something stands under the heading
    for i in reversed(range(len(lines))):
        if _HEADING.match(lines[i]):
            if line_key(lines[i]) in gone:
                changed = True
                empty[i] = not under
                lines[i] = (instead or {}).get(line_key(lines[i]), lines[i])
            under = False
        else:
            under = under or bool(lines[i].strip() and not empty[i])
    return _without(lines, empty) if changed else text


def _rest(line, changed):
    """The key of ``line`` without the sentences ``changed``, and without
    a list's sign. "" when that leaves no words."""
    found = _sentences(line)
    if not found:
        return ""
    left = [line[_BULLET.match(line).end():found[0].start]] + [
        s.key for s in found if s.key not in changed]
    return line_key(" ".join(left)) if _says_something(" ".join(left)) else ""


def _changed_otherwise(before, after, written, removed):
    """The numbers of the lines of ``after`` in which the user changed more
    than the sentences ``written`` and ``removed`` tell: the number in
    front, the order, one of two equal sentences, a line taken apart. So
    no change of theirs goes unseen."""
    was, now = before.splitlines(), after.splitlines()
    found = set()
    for change in line_changes(_keys(before), _keys(after)):
        if change.added:
            rest = _rest(now[change.after[0]], written)
            if rest and all(_rest(line, removed) != rest
                            for line in was[slice(*change.before)]):
                found.add(change.after[0])
    return found


def _with_other_half(found, own, gone):
    """Of the sentences ``found`` of a line those in ``own``, each with what
    may be its other half: a point between two may stand inside a
    sentence. Not one of ``gone``: that stands no more."""
    shown = {i for i, s in enumerate(found) if s.key in own}
    for i in sorted(shown):
        while found[i].joined and found[i - 1].key not in gone:
            i -= 1
            shown.add(i)
    for i in sorted(shown):
        while (i + 1 < len(found) and found[i + 1].joined
               and found[i + 1].key not in gone):
            i += 1
            shown.add(i)
    return [found[i] for i in sorted(shown)]


def only_changes(before, after, stands, gone=(), only_removed=False):
    """What the user changed from ``before`` to ``after`` and nothing else,
    as a text: the sentences they wrote, each under the heading it stands
    under, then the sentences they removed (``only_removed``: these alone).
    A line they changed in another way is there whole
    (``_changed_otherwise``). ``stands``: the sentences that are theirs
    now, ``gone``: those they removed; one they wrote here and removed
    later is left out, and one they removed here and wrote again later.
    None when nothing is left."""
    before, after = before or "", after or ""
    written, removed = changed_sentences(before, after)
    own, whole = set(), set()
    if not only_removed:
        own = stands.intersection(written)
        whole = _changed_otherwise(before, after, written, removed)
    out, heading = [], None
    for i, line in enumerate(after.splitlines()):
        found = _sentences(line)
        shown = ([s for s in found if s.key not in gone] if i in whole
                 else _with_other_half(found, own, gone))
        if _HEADING.match(line):
            heading = line
        if not shown:
            continue
        if heading is not None:
            out += ["", heading]
        if heading != line:
            out.append((line[:found[0].start].lstrip() if i in whole else "")
                       + " ".join(line[s.start:s.end] for s in shown))
        heading = None
    removed = [key for key in removed if key not in stands]
    if removed:
        out += ["", REMOVED_BY_USER, *removed]
    return "\n".join(out).strip("\n") or None
