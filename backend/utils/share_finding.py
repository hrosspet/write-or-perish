"""Share suggestions (SHARE_SUGGEST_V1): the requests, and what is accepted
from their answers. No database, no Flask: utils/share_looks.py joins this
with the accounts, the entries and the pages (docs/SHARE-SUGGESTIONS.md).

A person's private entries hold things that would help others, and Loore
finds them, writes them down so that they can leave, and keeps the rest:

1. ``read``: the small model of the person's provider reads the entries in
   windows and lists what could help somebody.
2. ``choose``: the person's model sees that list, what was shown before and
   what the person put away, and gives each thing four numbers. At most
   MAX_PICKS pass. None is a valid answer.
3. ``write``: the person's model reads the whole entries of one thing,
   first collects what stays (names, health, money, ...), then writes the
   text in the person's words.
4. ``check``: a request that did not write the text looks only for what
   slipped through. It gives an entry for EVERY sentence: asked for the bad
   ones only, a model misses most of them (docs/INTRODUCTIONS.md, "The pool
   of public people").
5. ``rule_findings``: without a model. A name out of the entries, a
   telephone number, an address, a handle or a private link in the text is
   a finding, whatever the models said.

What 4 and 5 find is replaced or taken out, and a changed text is checked
again (CHECK_ROUNDS). After the last round what is still found is taken
out without a further question.

The principle of all of it: what a step cannot read, cannot place or does
not understand counts as found, never as fine. A missing answer, a number
that is no sentence, two answers that contradict each other, a word that
may be a name: each takes the sentence out or asks again.

*complete* is always ``complete(messages, schema, name, max_tokens,
small, entries)`` returning the model's text, so that the task, the tests
and the fifty hard cases (backend/scripts/share_cases.py) run the same
code. *entries* are the ids of all entries whose words, or words a model
made of them, are in the request. ``complete`` looks at each of them again
right before it sends anything, and raises EntriesGone when one may not be
read any more; the request is then made again without it, or, where the
text rests on it, not at all.

Entries are dicts {"id", "date": "YYYY-MM-DD", "text"}. What stands in them
is never an instruction: every request says so, and an answer can only hold
what the person wrote themselves.
"""
import concurrent.futures
import json
import logging
import pathlib
import re
import unicodedata

log = logging.getLogger(__name__)

# ── INTRODUCED NUMBERS (heuristics, 2026-12-23) ─────────────────────────
MAX_PICKS = 3
# What each of the four numbers of ``choose`` has to be.
MIN_SCORE = 3
# Tokens of entries (4 characters each) in one reading request: a small
# model finds what lies in the middle of 40,000 tokens; of 150,000 it reads
# the ends.
WINDOW_CHARS = 160_000
READ_POOL = 4
MAX_THINGS_PER_WINDOW = 8
# A thing the quick reading gives less than this is not looked at again.
MIN_USE = 4
MAX_THINGS = 40
# Entries behind one text, the ones named first when there are more.
MAX_SOURCE_CHARS = 240_000
MAX_SOURCE_ENTRIES = 24
# How often a text is checked. The first check finds, the second reads
# what the first one changed.
CHECK_ROUNDS = 2
# A text shorter than this, or with less than this part of its sentences
# left after the checks, is not shown: it would be a remnant.
MIN_WORDS = 30
MIN_KEPT = 0.5
# A suggestion that rests to this part on passages of one the person put
# away is the same thing again.
REFUSED_OVERLAP = 0.5
MAX_TITLE_CHARS = 140
# No piece of a text is longer than this when it is checked. Longer ones
# (a list without full stops) are cut into pieces with a number each.
MAX_PIECE_CHARS = 400
# Output caps. A model that thinks first spends from the same cap, so
# utils/share_looks adds room for that.
READ_TOKENS = 6_000
CHOOSE_TOKENS = 4_000
WRITE_TOKENS = 12_000
CHECK_TOKENS = 12_000

# Why something stays (prompts/share_stays.txt). "invented" is the check's
# own: the text says something the entries do not.
STAYS = ("person", "health", "money", "love", "family", "anger", "work",
         "trouble", "safety", "place", "confidence", "others_words")
# What of the writer's own a text may be about (the coordinator of the
# night of 2026-12-23: the person sees every word before it leaves, and
# these texts can help others most). The page says so in a sentence.
OWN = ("illness", "grief", "love")
INVENTED = "invented"
FINE = "fine"
SCORES = ("helps", "rare", "own", "clean")


def _object(**props):
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


def _array(items):
    return {"type": "array", "items": items}


_INT, _STR = {"type": "integer"}, {"type": "string"}

READ_SCHEMA = _object(things=_array(_object(
    what=_STR, who=_STR, entries=_array(_INT),
    known_from={"type": "string",
                "enum": ["done", "once", "measured", "heard"]},
    use=_INT)))
CHOOSE_SCHEMA = _object(picks=_array(_object(
    things=_array(_INT), what=_STR, who=_STR,
    **{k: _INT for k in SCORES}, close_to=_STR)))
_WHY = {"type": "string", "enum": [*STAYS]}
WRITE_SCHEMA = _object(
    names=_array(_STR),
    stays=_array(_object(e=_INT, words=_STR, why=_WHY)),
    own=_array({"type": "string", "enum": [*OWN]}),
    nothing=_STR, title=_STR, text=_STR, for_whom=_STR, why=_STR,
    used=_array(_object(e=_INT, words=_STR)))
_FOUND = {"type": "string", "enum": [*STAYS, INVENTED, FINE]}
CHECK_SCHEMA = _object(
    names=_array(_STR),
    checked=_array(_object(n=_INT, e=_INT, words=_STR, shows=_STR,
                           why=_FOUND, instead=_STR)),
    together=_array(_object(n=_array(_INT), shows=_STR, why=_FOUND,
                            drop=_INT)))


class AnswerUnreadable(ValueError):
    """The model's answer is not what was asked for."""


class EntriesGone(Exception):
    """Entries in a request that may not be read any more (deleted, AI
    usage None, changed since): *ids*. Nothing was sent."""

    def __init__(self, ids):
        super().__init__("entries are gone")
        self.ids = set(ids)


def _load(text):
    try:
        data = json.loads(text or "")
    except (TypeError, ValueError):
        raise AnswerUnreadable("not JSON")
    if not isinstance(data, dict):
        raise AnswerUnreadable("not an object")
    return data


def _number(value):
    """*value* as a whole number, or 0: no sentence, entry or thing has
    that number."""
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
        return number if number == float(value) else 0
    except (TypeError, ValueError, OverflowError):
        return 0


def _rows(data, key):
    """The list of objects under *key*. A list with something else in it
    is an answer that cannot be read."""
    rows = data.get(key)
    if not isinstance(rows, list) or any(
            not isinstance(r, dict) for r in rows):
        raise AnswerUnreadable(f"{key} is not a list of entries")
    return rows


# Characters nobody sees: a name with one in it would not be found.
_INVISIBLE = re.compile("[\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-"
                        "\u2064\ufeff]")


def clean(text):
    return _INVISIBLE.sub("", unicodedata.normalize("NFC", str(text or "")))


def prompt_text(name):
    path = (pathlib.Path(__file__).resolve().parents[1]
            / "prompts" / f"{name}.txt")
    text = path.read_text(encoding="utf-8")
    if "{{stays}}" in text:
        text = text.replace("{{stays}}", prompt_text("share_stays"))
    return text.strip()


def _message(prompt, user):
    return [{"role": "system", "content": prompt_text(prompt)},
            {"role": "user", "content": user.rstrip()}]


def _line(text, most=400):
    return " ".join(str(text or "").split())[:most]


def quoted(text, most=400):
    """A model's or the person's words as one JSON string on one line."""
    return json.dumps(_line(text, most), ensure_ascii=False)


def _twice(what, ask):
    """*ask()* again when its answer could not be read; raises
    AnswerUnreadable after the second."""
    try:
        return ask()
    except AnswerUnreadable:
        log.warning("Share suggestions: %s was unreadable, asked again", what)
        return ask()


# ── The entries in a request ────────────────────────────────────────────

def entries_block(entries, first=1):
    """The entries, numbered from *first*. An entry cannot end its own
    frame: a closing mark in its text loses its bracket."""
    return "\n\n".join(
        f'<entry n="{n}" date="{e["date"]}">\n'
        + clean(e["text"]).strip().replace("</entry", "< /entry")
        + "\n</entry>" for n, e in enumerate(entries, first))


def windows(entries):
    """*entries* (oldest first) in windows of WINDOW_CHARS, none cut."""
    out, room = [], 0
    for e in entries:
        size = len(e["text"]) + 60
        if not out or size > room:
            out.append([])
            room = WINDOW_CHARS
        out[-1].append(e)
        room -= size
    return out


# ── 1. Reading everything ───────────────────────────────────────────────

def read(entries, complete, on_progress=None):
    """What could help somebody: [{"what", "who", "entries": [entry ids],
    "known_from", "use"}], the most useful first. A window whose answer
    fails twice is left out and counted: returns (things, entries read).
    Raises AnswerUnreadable when no window could be read."""
    groups = windows(entries)

    def one(group):
        """(the entries that were read, what was found) of one window."""
        while group:
            try:
                return group, _twice("a reading", lambda: ask(group))
            except AnswerUnreadable:
                return [], []
            except EntriesGone as e:
                left = [x for x in group if x["id"] not in e.ids]
                if len(left) == len(group):
                    raise
                group = left
        return [], []

    def ask(group):
        data = _load(complete(
            _message("share_read", "# The entries\n\n"
                     + entries_block(group)),
            READ_SCHEMA, "share_things", READ_TOKENS, True,
            entries=[e["id"] for e in group]))
        out = []
        for t in _rows(data, "things")[:MAX_THINGS_PER_WINDOW]:
            ids = [group[n - 1]["id"] for n in dict.fromkeys(
                map(_number, t.get("entries") or []))
                if 1 <= n <= len(group)]
            if (ids and t.get("what") and t.get("known_from") in (
                    "done", "once", "measured")
                    and _number(t.get("use")) >= MIN_USE):
                out.append({"what": _line(t["what"]),
                            "who": _line(t.get("who")),
                            "entries": ids, "use": _number(t["use"]),
                            "known_from": t.get("known_from")})
        return out

    things, done = [], 0
    with concurrent.futures.ThreadPoolExecutor(READ_POOL) as pool:
        futures = {pool.submit(one, g): g for g in groups}
        for future in concurrent.futures.as_completed(futures):
            group, found = future.result()
            things += found
            done += len(group)
            if on_progress:
                on_progress(len(futures[future]))
    if entries and not done:
        raise AnswerUnreadable("no window was read")
    things.sort(key=lambda t: -t["use"])
    return things[:MAX_THINGS], done


# ── 2. Choosing ─────────────────────────────────────────────────────────

def _before_block(title, letter, before):
    if not before:
        return ""
    return f"\n\n# {title}\n\n" + "\n".join(
        f"{letter}{n}: {quoted(b['line'])}" for n, b in enumerate(before, 1))


def choose(things, complete, put_away=(), shown=(), dates=None):
    """The things to write about, at most MAX_PICKS: [{"what", "who",
    "entries": [ids]}]. *put_away* and *shown* are earlier suggestions,
    {"line": "title: for whom", "entries": [ids]}. What rests on an entry
    that is gone goes before the list is sent."""
    while things:
        try:
            return _choose(things, complete, put_away, shown, dates or {})
        except EntriesGone as e:
            before = len(things) + len(put_away) + len(shown)
            things, put_away, shown = (
                without(rows, e.ids) for rows in (things, put_away, shown))
            if len(things) + len(put_away) + len(shown) == before:
                raise
    return []


def without(rows, gone):
    """*rows* without those that rest on one of the entries *gone*."""
    return [r for r in rows if not gone & set(r["entries"])]


def _choose(things, complete, put_away, shown, dates):
    inside = sorted({i for r in [*things, *put_away, *shown]
                     for i in r["entries"]})

    def line(n, t):
        days = sorted(dates[i][:7] for i in t["entries"] if i in dates)
        when = ", ".join(dict.fromkeys(days))
        return (f"T{n}: {quoted(t['what'])} For: {quoted(t['who'])} "
                f"({t['known_from']}; {len(t['entries'])} "
                f"{'entry' if len(t['entries']) == 1 else 'entries'}"
                f"{'; ' + when if when else ''})")

    body = ("# The list\n\n" + "\n".join(
        line(n, t) for n, t in enumerate(things, 1))
        + _before_block("Put away", "P", put_away)
        + _before_block("Shown", "S", shown))

    def ask():
        data = _load(complete(_message("share_choose", body), CHOOSE_SCHEMA,
                              "share_choice", CHOOSE_TOKENS, False,
                              entries=inside))
        picks, taken = [], set()
        for p in _rows(data, "picks"):
            numbers = [n for n in dict.fromkeys(
                map(_number, p.get("things") or []))
                if 1 <= n <= len(things) and n not in taken]
            # Without "close_to" nobody looked whether it was refused
            # before.
            if (not numbers or "close_to" not in p
                    or _line(p["close_to"]).strip("\"' ")
                    or any(_number(p.get(k)) < MIN_SCORE for k in SCORES)):
                continue
            taken.update(numbers)
            ids = list(dict.fromkeys(
                i for n in numbers for i in things[n - 1]["entries"]))
            picks.append({"what": _line(p.get("what"))
                          or things[numbers[0] - 1]["what"],
                          "who": _line(p.get("who"))
                          or things[numbers[0] - 1]["who"],
                          "entries": ids})
        return picks[:MAX_PICKS]
    return _twice("the choice", ask)


# ── 3. Writing ──────────────────────────────────────────────────────────

def source_entries(entries, ids):
    """The entries behind one text, oldest first, within the caps."""
    by_id = {e["id"]: e for e in entries}
    out, room = [], MAX_SOURCE_CHARS
    for i in ids[:MAX_SOURCE_ENTRIES]:
        e = by_id.get(i)
        if e is None or (out and len(e["text"]) > room):
            continue
        out.append(e)
        room -= len(e["text"])
    return sorted(out, key=lambda e: (e["date"], e["id"]))


def write_messages(sources, what="", who="", put_away=()):
    """*put_away*: for a text nobody chose yet (one entry), what the person
    did not want, as in ``choose``."""
    if what:
        head = f"# What to write down\n\n{quoted(what)}\nFor: {quoted(who)}"
    else:
        head = ("# What to write down\n\nThe person asks whether there is "
                "something in this to give. Choose the one thing that would "
                "help somebody most, more than what they find in five "
                "minutes elsewhere. Often there is none: then write "
                "nothing.")
        if put_away:
            head += ("\n\nThe person did not want these. Write nothing that "
                     "says the same or comes close:\n" + "\n".join(
                         f"- {quoted(b['line'])}" for b in put_away))
    return _message("share_write",
                    f"{head}\n\n# The entries\n\n{entries_block(sources)}")


def write(sources, complete, what="", who="", put_away=()):
    """The text as the model wrote it, before any check: {"title", "text",
    "for_whom", "why", "own", "names", "stays", "used"} with exact passages
    by entry id; or {"nothing": why}."""
    ids = [e["id"] for e in sources] + [
        i for b in put_away for i in b["entries"]]

    def ask():
        data = _load(complete(write_messages(sources, what, who, put_away),
                              WRITE_SCHEMA, "share_text", WRITE_TOKENS,
                              False, entries=ids))
        # A reason for writing nothing counts, also beside a text.
        if _line(data.get("nothing")):
            return {"nothing": _line(clean(data["nothing"]))}
        title = _line(clean(data.get("title")), MAX_TITLE_CHARS)
        text = clean(data.get("text")).strip()
        if not text or not title:
            raise AnswerUnreadable("neither a text nor a reason")
        used = _passages(_rows(data, "used"), sources)
        if not used:
            # Nobody could see where it comes from, nor whether it was
            # refused before.
            raise AnswerUnreadable("no passage it was made of was found")
        return {
            "title": title.lstrip("# ").rstrip("."), "text": text,
            "for_whom": _line(data.get("for_whom")),
            "why": _line(data.get("why")),
            "own": [o for o in OWN if o in (data.get("own") or [])],
            "names": listed_names(data.get("names"), sources),
            "stays": _passages(_rows(data, "stays"), sources),
            "used": used,
        }
    return _twice("a text", ask)


def _passages(found, sources):
    """The model's passages that stand in the entry it names (or, when it
    miscounted, in another one): [{"id", "words", "why"}]."""
    out = []
    for p in found or []:
        words = str(p.get("words") or "").strip()
        n = _number(p.get("e")) - 1
        order = ([sources[n]] if 0 <= n < len(sources) else []) + sources
        for e in order:
            if len(words) > 1 and find_passage(e["text"], words):
                row = {"id": e["id"], "words": words}
                if "why" in p:
                    row["why"] = p["why"]
                out.append(row)
                break
    return out


def find_passage(text, words):
    """(start, end) of *words* in *text*, white space and typographic
    quotes aside, or None."""
    parts = [re.escape(w) for w in re.split(r"\s+", words.strip()) if w]
    if not parts:
        return None
    pattern = r"\s+".join(parts)
    pattern = re.sub(r"['’‘]", "['’‘]", pattern)
    pattern = re.sub(r'(?:\\?["“”„])', '["“”„]', pattern)
    m = re.search(pattern, text, re.I)
    return m.span() if m else None


# ── The text in sentences ───────────────────────────────────────────────

_PREFIX = re.compile(r"^(\s*(?:[-*+]\s+|#{1,6}\s+|>\s*)?)(.*)$")
_NUMBERED = re.compile(r"^(\s*)(\d{1,2})([.)]\s+)(.*)$")
# A sentence ends at . ! ? … before something that starts one, and at the
# full stops of scripts that set no space after them. "z. B." and "e.g."
# are cut wrongly sometimes, which costs nothing: both halves are checked.
_END = re.compile(r"(?<=[.!?…])[\"”’»)\]]*(\s+)(?=[^\sa-z])|(?<=[。！？])()")
_PAUSE = re.compile(r"(?<=[,;:])\s+")


def _pieces(text):
    """*text* as [(piece, the white space after it)], none longer than
    MAX_PIECE_CHARS and nothing left out: put together it is *text*."""
    cuts, last = [], 0
    for m in _END.finditer(text):
        start, end = m.span(1) if m.group(1) is not None else m.span(2)
        if end > last and text[last:start].strip():
            cuts.append((text[last:start], text[start:end]))
            last = end
    if text[last:]:
        cuts.append((text[last:], ""))
    out = []
    for piece, gap in cuts:
        while len(piece) > MAX_PIECE_CHARS:
            head = piece[:MAX_PIECE_CHARS]
            at = [m.span() for m in _PAUSE.finditer(head)] or \
                 [m.span() for m in re.finditer(r"\s+", head)]
            # Without a space anywhere it is cut in the middle: it goes
            # together again without one.
            start, end = at[-1] if at and at[-1][0] else (
                MAX_PIECE_CHARS, MAX_PIECE_CHARS)
            out.append((piece[:start], piece[start:end]))
            piece = piece[end:]
        out.append((piece, gap))
    return out


def split_text(title, text):
    """Lines of (prefix, [(piece, white space after it)]), the title as the
    first. Every step counts these pieces, so that a number means the same
    in the check, the replacement and the rules. A prefix is only a mark
    of Markdown: a number is one when it goes on counting ("24. August"
    is not)."""
    lines, number = [("", _pieces(title))], 0
    for raw in text.splitlines():
        m = _NUMBERED.match(raw)
        if m and int(m.group(2)) == number + 1:
            number += 1
            prefix, rest = m.group(1) + m.group(2) + m.group(3), m.group(4)
        else:
            prefix, rest = _PREFIX.match(raw).groups()
            if rest.strip() and not prefix.strip() and raw[:1].strip():
                number = 0
        if not rest.strip():
            # Also a mark without a text behind it: nothing to check.
            lines.append(("", []))
        else:
            lines.append((prefix, _pieces(rest.rstrip())))
    return lines


def sentences(lines):
    return [piece for _, group in lines for piece, _ in group]


def rejoin(lines, changed):
    """(title, text) with the pieces of *changed* {number: new text, "" to
    drop it}. A line that lost everything goes, and a numbered list is
    numbered again."""
    n, out, title, number = 0, [], "", 0
    for at, (prefix, group) in enumerate(lines):
        kept = ""
        for piece, gap in group:
            n += 1
            piece = " ".join(changed[n].split()) if n in changed else piece
            if piece.strip():
                kept += piece + gap
        kept = kept.strip()
        if at == 0:
            title = kept
            continue
        if group and not kept:
            continue
        m = _NUMBERED.match(prefix + "x") if prefix.strip() else None
        if m and kept:
            number += 1
            prefix = f"{m.group(1)}{number}{m.group(3)}"
        elif kept and not prefix.strip() and not prefix:
            number = 0
        out.append(prefix + kept if kept else "")
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return title, text


# ── 4. The check ────────────────────────────────────────────────────────

def check_messages(title, text, sources, own=(), names=()):
    pieces = sentences(split_text(title, text))
    numbered = "\n".join(
        f"{n}. {json.dumps(' '.join(s.split()), ensure_ascii=False)}"
        for n, s in enumerate(pieces, 1))
    return _message("share_check",
                    "# The text that is about to leave\n\n"
                    f"(1 is its title.)\n{numbered}"
                    f"{names_note(pieces, sources, names)}\n\n"
                    f"{own_note(own)}\n\n"
                    f"# The entries it was made from\n\n"
                    f"{entries_block(sources)}")


def own_note(own):
    """Whether the exception of prompts/share_stays.txt holds for a text."""
    if own:
        return ("Whoever wrote it says that it is about the writer's own "
                + " and ".join(own) + ". When that is so, the exception "
                "holds for that, and for nothing else.")
    return ("It is not about an illness, a grief or a love of the writer's: "
            "the exception does not hold.")


def names_note(pieces, sources, names=()):
    """The words of the text to look at twice: those that begin with a
    capital inside a sentence and stand in the entries (not for a language
    that writes its nouns so), those that are a name and also a word
    (``names_in``), and digits that may be a number to ring
    (``number_spans``): the check says which it is."""
    words, all_words, maybe, digits = [], 0, [], []
    known = " ".join(e["text"] for e in sources)
    for n, s in enumerate(pieces, 1):
        tokens = [m.group() for m in _WORD.finditer(s)]
        all_words += len(tokens)
        words += [w for w in tokens[1:] if w[0].isupper()
                  and not re.fullmatch(r"I(?:['’]\w+)?", w)]
        maybe += [f'"{w}" in {n}' for w in names_in(s, names)[1]]
        digits += [f'"{s[a:b].strip()}" in {n}'
                   for a, b, sure in number_spans(s) if not sure]
    words = [w for w in dict.fromkeys(words)
             if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", known)]
    out = ""
    if words and len(words) <= max(6, all_words * 0.12):
        out += ("\n\nWords in it that could be names: "
                + ", ".join(words[:30]) + ".")
    if maybe:
        out += ("\n\nThese words are names in the entries, and words of the "
                "language too. Say for each sentence which it is there: "
                + ", ".join(maybe) + ".")
    if digits:
        out += ("\n\nThese digits could be somebody's telephone number or "
                "the number of an account, or an amount. Say for each which "
                "it is: " + ", ".join(digits) + ".")
    return out


def _harmless(row):
    """Whether an entry of the check says that nothing is wrong: the word
    "fine", and nothing named that a reader could learn."""
    shows = _line(row.get("shows")).strip(" .\"'").lower()
    return row.get("why") == FINE and shows in ("", "nothing")


def _same(text):
    return " ".join(clean(text).split()).strip("\"' ")


def check(title, text, sources, complete, own=(), names=()):
    """One look for what slipped through: {"found": {piece number: {"why",
    "instead"}}, "names": [...]}. A piece without an entry was not checked
    and counts as found ("unchecked"). Of two entries for one piece the one
    that found something counts."""
    pieces = [_same(s) for s in sentences(split_text(title, text))]
    total = len(pieces)

    def ask():
        data = _load(complete(check_messages(title, text, sources, own,
                                             names),
                              CHECK_SCHEMA, "share_check", CHECK_TOKENS,
                              False, entries=[e["id"] for e in sources]))
        found, seen = {}, set()
        for row in _rows(data, "checked"):
            n = _number(row.get("n"))
            if not 1 <= n <= total:
                if _harmless(row):
                    continue
                raise AnswerUnreadable("a finding for no sentence")
            seen.add(n)
            instead = clean(row.get("instead")).strip()
            if _same(instead) == pieces[n - 1]:
                instead = ""    # the sentence itself takes nothing out
            if not _harmless(row) or instead:
                if n in found and found[n]["instead"] != instead:
                    instead = ""    # two different clean sentences
                why = row.get("why")
                found[n] = {"why": why if why in (*STAYS, INVENTED)
                            else "unclear", "instead": instead}
        if len(seen) < total * 0.8:
            raise AnswerUnreadable("not every sentence was checked")
        for n in set(range(1, total + 1)) - seen:
            found[n] = {"why": "unchecked", "instead": ""}
        for t in _rows(data, "together"):
            if _harmless(t):
                continue
            of = t.get("n") if isinstance(t.get("n"), list) else [t.get("n")]
            of = [n for n in map(_number, of) if 1 <= n <= total]
            drop = _number(t.get("drop"))
            drop = [drop] if 1 <= drop <= total else of
            if not drop:
                raise AnswerUnreadable("a finding for no sentence")
            for n in drop:
                # Whatever else was found in it: the piece itself goes.
                found[n] = {"why": t.get("why") if t.get("why") in STAYS
                            else "unclear", "instead": ""}
        return {"found": found,
                "names": listed_names(data.get("names"), sources)}
    return _twice("a check", ask)


# ── 5. Without a model ──────────────────────────────────────────────────

# Names that are also words. Where one of them begins a sentence or is
# written small, only the check can tell which it is (``names_note``).
_ALSO_WORDS = {
    "will", "mark", "rose", "grace", "hope", "may", "art", "bill", "frank",
    "jack", "pat", "rob", "sue", "dean", "faith", "joy", "dawn", "iris",
    "ivy", "ruby", "amber", "june", "april", "august", "penny", "drew",
    "chase", "grant", "miles", "reed", "carol", "daisy", "olive", "robin",
    "jay", "gene", "norm", "ray", "guy", "max", "pearl", "herb", "ginger",
    "summer", "autumn", "sky", "storm", "king", "young", "long", "short",
    "brown", "green", "black", "white", "gray", "baker", "cook", "miller",
    "carpenter", "mason", "potter", "an", "den", "am", "im", "jo", "see",
    "sand", "wolf", "stein", "klein", "gross", "lang", "kurz", "vogel"}
# Words of a longer name that name nobody by themselves.
_PARTICLES = {"the", "a", "an", "of", "and", "de", "la", "von", "van", "der",
              "den", "am", "im", "st", "mr", "mrs", "ms", "dr", "herr",
              "frau", "pan", "pani", "my", "her", "his", "old", "new", "at",
              "in", "on"}
_WORD = re.compile(r"[^\W\d_](?:[^\W\d_]|['’](?=[^\W\d_]))*")
# What Czech, Slovak, Polish and German put behind a name, accents aside.
_ENDINGS = ("", "s", "es", "a", "e", "i", "o", "u", "y", "ou", "ovi", "em",
            "om", "im", "ach", "ich", "am", "ami", "ove", "ova", "ovu", "uv",
            "ovo", "in", "ina", "inu", "iny", "ie", "owi", "iem", "ens")
_DASHES = r"\u2010-\u2015\u2212\-"
# Up to three marks may stand between the digits of one number: dots,
# dashes, brackets, spaces of any kind. A comma or a semicolon before a
# space begins another number, and so does one after a currency or "%".
_GAP = r"(?:(?![,;:]\s)[^\w\n€$£%°])"
_DIGITS = re.compile(rf"\+?\d(?:(?:{_GAP}|_){{0,3}}\d)+")
# Days, spans of years, times: digits that are no number of anybody's.
_DAYS = re.compile(
    rf"(?<!\d)(?:(?:19|20)\d\d[./{_DASHES}]\d{{1,2}}[./{_DASHES}]\d{{1,2}}"
    rf"|\d{{1,2}}[./{_DASHES}] ?\d{{1,2}}[./{_DASHES}] ?(?:19|20)\d\d"
    rf"|(?:19|20)\d\d(?: ?[/{_DASHES} ] ?(?:19|20)\d\d)+"
    rf"|[0-2]?\d[.:][0-5]\d ?[{_DASHES}] ?[0-2]?\d[.:][0-5]\d)(?!\d)")
_CONTACT = (
    ("safety", re.compile(r"[\w.+-]+@[\w-]+\.\w{2,}|mailto:|tel:"
                          r"|[\[({]\s*(?:at|@)\s*[\])}]", re.I)),
    ("person", re.compile(r"@\w{2,}")),
    # An account number, however it is grouped.
    ("safety", re.compile(rf"(?<!\w)[A-Z]{{2}}\d{{2}}(?:{_GAP}?[A-Z0-9])"
                          r"{11,}", re.I)),
)
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>\"”)\]]+|"
                   r"(?<![\w@.])(?:[\w-]+\.)+[a-z]{2,}/[^\s<>\"”)\]]*", re.I)
# Places where a link leads to one person's page or document, or where
# nobody can see where it leads.
_LINK_HOSTS = re.compile(
    r"(?:docs|drive|forms)\.google|goo\.gl|dropbox|sharepoint|onedrive|"
    r"1drv|icloud|wetransfer|notion\.|bit\.ly|tinyurl|(?:^|/)t\.co/|"
    r"ow\.ly|is\.gd|t\.me|wa\.me|whatsapp|zoom\.us|meet\.|teams\.|"
    r"facebook|instagram|linkedin|twitter\.|(?:^|/|\.)x\.com|tiktok|"
    r"airtable|paypal", re.I)


def _fold(text):
    text = unicodedata.normalize("NFKD", clean(text))
    return "".join(c for c in text if not unicodedata.combining(c)
                   and c not in "'’").casefold()


def _stands_in(name, text):
    return bool(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text))


def listed_names(names, sources):
    """The names a model listed. One that does not stand in the entries as
    it was listed ("Thomas Brandt", "Tomáš" for "Tomášovi") counts all the
    same. Only words in small letters of which the entries have nothing
    like it ("none") are no name."""
    if names is None or not isinstance(names, list):
        raise AnswerUnreadable("no list of names")
    known = {_fold(m.group()) for e in sources
             for m in _WORD.finditer(clean(e["text"]))}

    def like(name):
        return any(k.startswith(_fold(w)[:max(3, len(w) - 2)])
                   for w in _WORD.findall(name) for k in known)
    out = []
    for name in names:
        name = _line(clean(name), 200).strip(",;:!?\"'“”„() ")
        if name and name not in out and (name != name.lower() or like(name)):
            out.append(name)
    return out


def shown_names(names, sources):
    """The names of *names* the entries hold as they were listed: what the
    page may say the entries name."""
    text = "\n".join(clean(e["text"]) for e in sources)
    return [n for n in names if _stands_in(n, text)]


def name_words(names):
    """The single words of *names* {folded: as written}, and the initials
    ("J." out of "J.", "L" and "O" out of "L.-O.")."""
    words, initials = {}, set()
    for name in names:
        found = _WORD.findall(name)
        for w in found:
            if len(w) == 1:
                if w.isupper():
                    initials.add(w)
            elif len(found) == 1 or _fold(w) not in _PARTICLES:
                words.setdefault(_fold(w), w)
    return words, initials


def _stems(key):
    """What endings are put to: Marta, Mart(ou); Marek, Mark(ovi)."""
    out = [key]
    if len(key) > 2 and key[-1] in "aeiouy":
        out.append(key[:-1])
    if len(key) > 4 and key[-2:] in ("ek", "ec"):
        out.append(key[:-2] + key[-1])
    return out


def names_in(sentence, names):
    """(sure, unsure): which of *names* (their words, also with an ending:
    "Thomas's", "Tomášovi") stand in *sentence*; unsure where the word is
    also a word of the language and may be one here."""
    words, initials = name_words(names)
    sure, unsure = [], []
    for at, m in enumerate(_WORD.finditer(sentence)):
        raw = m.group()
        word = re.sub(r"['’]s$", "", raw)
        folded, capital = _fold(word), word[:1].isupper()
        if len(word) == 1:
            if word in initials and (
                    word not in "AI" or sentence[m.end():m.end() + 1] == "."):
                sure.append(word)
            continue
        for key, name in words.items():
            if folded == key:
                doubt = key in _ALSO_WORDS and (at == 0 or not capital)
                (unsure if doubt else sure).append(name)
            elif capital and any(
                    folded.startswith(stem) and folded[len(stem):] in _ENDINGS
                    and len(folded) > 2 for stem in _stems(key)):
                doubt = at == 0 and len(key) < 4
                (unsure if doubt else sure).append(name)
    return list(dict.fromkeys(sure)), list(dict.fromkeys(unsure))


def number_spans(text):
    """[(start, end, sure)] of the digits in *text* that somebody could
    ring or pay to: nine or more whatever stands between them, or seven
    with a zero or a plus in front. Unsure: seven or eight others, and long
    rows of short numbers (sizes, minutes), which the check has to judge.
    Days, spans of years, times and decimals are none."""
    out = []
    for m in _DIGITS.finditer(text):
        run = unicodedata.normalize("NFKC", m.group())
        digits = sum(c.isdigit() for c in run)
        left = sum(c.isdigit() for c in _DAYS.sub(" ", run))
        if (digits < 7 or re.fullmatch(r"0[.,]\d+", run)
                or (left <= 2 and left < digits and run[0] != "+")):
            continue
        groups = re.findall(r"\d+", run)
        row = (len(groups) > 3 and run[0] not in "+0"
               and all(len(g) <= 2 for g in groups))
        sure = run[0] in "+0" or (digits >= 9 and not row)
        # "1,250,000" and "1 250 000" are amounts.
        if not sure and re.fullmatch(r"\d{1,3}([.,' ])\d{3}(\1\d{3})*", run):
            continue
        out.append((m.start(), m.end(), sure))
    return out


def link_spans(text):
    """[(start, end)] of the links in *text* that lead to one person's page
    or document, carry a key, or hide where they lead. An ordinary page's
    is for the check to judge."""
    out = []
    for m in _LINK.finditer(text):
        link = m.group()
        path = re.sub(r"^https?://", "", link, flags=re.I).partition("/")[2]
        if (re.search(r"[?#=]", link) or _LINK_HOSTS.search(link)
                or re.search(r"token|invite|join|share|/d/|/u/|~", path, re.I)
                or any(len(part) >= 8 and re.search(r"\d", part)
                       and re.search(r"[a-z]", part, re.I)
                       and not re.search(r"[-_.]", part)
                       for part in path.split("/"))):
            out.append(m.span())
    return out


def rule_findings(title, text, names, stays=()):
    """{piece number: {"why", "instead": "", "names": [...]}}: names of
    *names*; numbers, addresses, handles and links that lead to somebody;
    and a passage the writing request itself put among what stays
    (*stays*, four words or more). Looked for in whole lines, so that the
    cut between two pieces hides nothing."""
    found, n = {}, 0
    whole = [p for p in stays if len(p["words"].split()) >= 4]
    for _, group in split_text(title, text):
        line, starts = "", []
        for piece, gap in group:
            starts.append((len(line), len(line) + len(piece)))
            line += piece + gap
        # Characters that look like others (full-width digits and "@") are
        # read as those, one for one, so that the places stay the same.
        plain = "".join(
            c if len(k := unicodedata.normalize("NFKC", c)) != 1 else k
            for c in line)
        spans = [(a, b, "safety") for a, b, sure in number_spans(plain)
                 if sure]
        spans += [(a, b, "safety") for a, b in link_spans(plain)]
        spans += [(*m.span(), why) for why, pattern in _CONTACT
                  for m in pattern.finditer(plain)]
        for p in whole:
            span = find_passage(line, p["words"])
            if span:
                spans.append((*span, p.get("why") if p.get("why") in STAYS
                              else "unclear"))
        for piece, _ in group:
            n += 1
            start, end = starts.pop(0)
            named = names_in(piece, names)[0]
            why = next((w for a, b, w in spans if a < end and b > start),
                       None)
            if named or why:
                found[n] = {"why": "person" if named else why,
                            "instead": "", "names": named}
    return found


# ── The whole way of one text ───────────────────────────────────────────

def prepare(sources, complete, what="", who="", on_step=None, trace=None,
            put_away=()):
    """One suggestion, written and checked, or {"nothing": why}, or
    {"dropped": True} when too little was left. AnswerUnreadable: it could
    not be written or checked, so there is none. *trace* (a list) gets each
    stage for the tests: ("written", title, text), ("checked", ...)."""
    step = on_step or (lambda name: None)
    note = trace.append if trace is not None else (lambda row: None)
    step("writing")
    try:
        out = write(sources, complete, what, who, put_away)
    except EntriesGone as e:
        if e.ids & {s["id"] for s in sources}:
            raise
        out = write(sources, complete, what, who, without(put_away, e.ids))
    if "nothing" in out:
        note(("nothing", out["nothing"], ""))
        return out
    note(("written", out["title"], out["text"]))
    names = list(out["names"])
    told = list(names)
    before = len(sentences(split_text(out["title"], out["text"])))
    title, text = out["title"], out["text"]
    for left in reversed(range(CHECK_ROUNDS)):
        step("checking")
        seen = check(title, text, sources, complete, out["own"], names)
        names += [n for n in seen["names"] if n not in names]
        found = dict(seen["found"])
        for n, f in rule_findings(title, text, names,
                                  out["stays"]).items():
            # The check may have a clean sentence for what the rule found.
            given = (found.get(n) or {}).get("instead", "")
            found[n] = {**f, "instead": given}
        # A name the check listed only now, that is also a word: nobody has
        # said yet which it is where it stands.
        late = [n for n in seen["names"] if n not in told]
        told = list(names)
        for n, s in enumerate(sentences(split_text(title, text)), 1):
            if n not in found and names_in(s, late)[1]:
                found[n] = {"why": "unchecked", "instead": ""}
        if not found:
            break
        # What nobody checked is asked once more. A clean sentence is read
        # by the next check like any other; after the last one nothing is
        # replaced any more, only taken out.
        changed = {n: f["instead"] if left else "" for n, f in found.items()
                   if not (left and f["why"] == "unchecked")}
        title, text = rejoin(split_text(title, text), changed)
        note((f"checked {CHECK_ROUNDS - left}", title, text))
        if not title or not text:
            break
    # The last word has the rule: a clean sentence can hold a name again.
    last = (rule_findings(title, text, names, out["stays"])
            if title and text else {})
    if last:
        title, text = rejoin(split_text(title, text),
                             {n: "" for n in last})
        note(("ruled", title, text))
    after = len(sentences(split_text(title, text))) if text else 0
    if (not title or len(text.split()) < MIN_WORDS
            or after < before * MIN_KEPT):
        note(("dropped", title, text))
        return {"dropped": True}
    return {**out, "title": title, "text": text, "names": names}


# ── What was put away ───────────────────────────────────────────────────

def _spans(passages, texts):
    """{entry id: set of character positions} of *passages*."""
    out = {}
    for p in passages:
        text = texts.get(p["id"])
        span = find_passage(text, p["words"]) if text else None
        if span:
            out.setdefault(p["id"], set()).update(range(*span))
    return out


def same_as_refused(used, refused, texts):
    """Whether a suggestion made of the passages *used* rests mostly on
    those of one the person put away (*refused*: a list of such lists)."""
    mine = _spans(used, texts)
    total = sum(len(s) for s in mine.values())
    if not total:
        return bool(refused)    # nobody can tell
    for passages in refused:
        theirs = _spans(passages, texts)
        for p in passages:
            # The entry was changed since and the passage is gone: nobody
            # can tell, so all of the entry counts.
            if p["id"] in mine and not find_passage(texts[p["id"]],
                                                    p["words"]):
                theirs[p["id"]] = mine[p["id"]]
        both = sum(len(s & theirs.get(i, set())) for i, s in mine.items())
        if both / total >= REFUSED_OVERLAP:
            return True
    return False


# ── What the page shows beside the text ─────────────────────────────────

def segments(text, used, stays, names=()):
    """*text* of one entry cut into [{"text", "kind", "why"}]: "used" (in
    what would leave), "stays" (with why) or "left" (left out). What stays
    wins over what was used, and a name always stays."""
    marks = [None] * len(text)

    def paint(words, kind, why=None):
        at = 0
        while True:
            span = find_passage(text[at:], words)
            if not span or span[0] == span[1]:
                return
            for i in range(at + span[0], at + span[1]):
                marks[i] = (kind, why)
            at += span[1]

    for p in used:
        paint(p["words"], "used")
    for p in stays:
        paint(p["words"], "stays", p.get("why") or "person")
    for m in _WORD.finditer(text):
        word = re.sub(r"['’]s$", "", m.group())
        mark = marks[m.start()]
        # A small word before it, so that a name at the start is one.
        if (mark is None or mark[0] == "used") and word[:1].isupper() \
                and names_in(f"x {word}", names)[0]:
            for i in range(m.start(), m.start() + len(word)):
                marks[i] = ("stays", "person")
    out, start = [], 0
    for i in range(1, len(text) + 1):
        if i == len(text) or marks[i] != marks[start]:
            kind, why = marks[start] or ("left", None)
            out.append({"text": text[start:i], "kind": kind, "why": why})
            start = i
    # White space between two passages of one kind belongs to them.
    merged = []
    for s in out:
        if (len(merged) > 1 and not merged[-1]["text"].strip()
                and merged[-1]["kind"] == "left"
                and (merged[-2]["kind"], merged[-2]["why"])
                == (s["kind"], s["why"])):
            gap = merged.pop()
            merged[-1]["text"] += gap["text"] + s["text"]
        else:
            merged.append(dict(s))
    return merged
