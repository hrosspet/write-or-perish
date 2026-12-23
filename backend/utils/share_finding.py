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

*complete* is always ``complete(messages, schema, name, max_tokens,
small)`` returning the model's text, so that the task, the tests and the
fifty hard cases (backend/scripts/share_cases.py) run the same code.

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


def _load(text):
    try:
        data = json.loads(text or "")
    except (TypeError, ValueError):
        raise AnswerUnreadable("not JSON")
    if not isinstance(data, dict):
        raise AnswerUnreadable("not an object")
    return data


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
        + e["text"].strip().replace("</entry", "< /entry")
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
        def ask():
            data = _load(complete(
                _message("share_read", "# The entries\n\n"
                         + entries_block(group)),
                READ_SCHEMA, "share_things", READ_TOKENS, True))
            out = []
            for t in (data.get("things") or [])[:MAX_THINGS_PER_WINDOW]:
                ids = [group[n - 1]["id"] for n in dict.fromkeys(
                    t.get("entries") or []) if 1 <= n <= len(group)]
                if (ids and t.get("what") and t.get("known_from") != "heard"
                        and (t.get("use") or 0) >= MIN_USE):
                    out.append({"what": _line(t["what"]),
                                "who": _line(t.get("who")),
                                "entries": ids, "use": int(t["use"]),
                                "known_from": t.get("known_from")})
            return out
        try:
            return _twice("a reading", ask)
        except AnswerUnreadable:
            return None

    things, done = [], 0
    with concurrent.futures.ThreadPoolExecutor(READ_POOL) as pool:
        futures = {pool.submit(one, g): g for g in groups}
        for future in concurrent.futures.as_completed(futures):
            found = future.result()
            if found is not None:
                things += found
                done += len(futures[future])
            if on_progress:
                on_progress(len(futures[future]))
    if entries and not done:
        raise AnswerUnreadable("no window was read")
    things.sort(key=lambda t: -t["use"])
    return things[:MAX_THINGS], done


# ── 2. Choosing ─────────────────────────────────────────────────────────

def _before_block(title, letter, texts):
    if not texts:
        return ""
    return f"\n\n# {title}\n\n" + "\n".join(
        f"{letter}{n}: {quoted(t)}" for n, t in enumerate(texts, 1))


def choose(things, complete, put_away=(), shown=(), dates=None):
    """The things to write about, at most MAX_PICKS: [{"what", "who",
    "entries": [ids]}]. *put_away* and *shown* are one line each about
    earlier suggestions ("title: for whom")."""
    if not things:
        return []
    dates = dates or {}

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
                              "share_choice", CHOOSE_TOKENS, False))
        picks, taken = [], set()
        for p in data.get("picks") or []:
            numbers = [n for n in dict.fromkeys(p.get("things") or [])
                       if 1 <= n <= len(things) and n not in taken]
            if (not numbers or _line(p.get("close_to")).strip('"')
                    or any((p.get(k) or 0) < MIN_SCORE for k in SCORES)):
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


def write_messages(sources, what="", who=""):
    if what:
        head = f"# What to write down\n\n{quoted(what)}\nFor: {quoted(who)}"
    else:
        head = ("# What to write down\n\nThe person asks whether there is "
                "something in this to give. Choose the one thing that would "
                "help somebody most, more than what they find in five "
                "minutes elsewhere. Often there is none: then write "
                "nothing.")
    return _message("share_write",
                    f"{head}\n\n# The entries\n\n{entries_block(sources)}")


def write(sources, complete, what="", who=""):
    """The text as the model wrote it, before any check: {"title", "text",
    "for_whom", "why", "own", "names", "stays", "used"} with exact passages
    by entry id; or {"nothing": why}."""
    def ask():
        data = _load(complete(write_messages(sources, what, who),
                              WRITE_SCHEMA, "share_text", WRITE_TOKENS,
                              False))
        title, text = _line(data.get("title"), MAX_TITLE_CHARS), \
            str(data.get("text") or "").strip()
        if not text or not title:
            if _line(data.get("nothing")):
                return {"nothing": _line(data["nothing"])}
            raise AnswerUnreadable("neither a text nor a reason")
        return {
            "title": title.lstrip("# ").rstrip("."), "text": text,
            "for_whom": _line(data.get("for_whom")),
            "why": _line(data.get("why")),
            "own": [o for o in OWN if o in (data.get("own") or [])],
            "names": real_names(data.get("names"), sources),
            "stays": _passages(data.get("stays"), sources),
            "used": _passages(data.get("used"), sources),
        }
    return _twice("a text", ask)


def _passages(found, sources):
    """The model's passages that stand in the entry it names (or, when it
    miscounted, in another one): [{"id", "words", "why"}]."""
    out = []
    for p in found or []:
        words = str(p.get("words") or "").strip()
        n = (p.get("e") or 0) - 1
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

_PREFIX = re.compile(r"^(\s*(?:(?:[-*+]|\d{1,2}[.)])\s+|#{1,6}\s+|>\s*)?)(.*)$")
# A sentence ends at . ! ? … before something that starts one. "z. B." and
# "e.g." are cut wrongly sometimes, which costs nothing: both halves are
# checked.
_END = re.compile(r"(?<=[.!?…])([\"”’»)\]]*)\s+(?=[^\sa-z])")


def split_text(title, text):
    """Lines of (prefix, [sentences]), the title as the first."""
    lines = [("", [title])]
    for raw in text.splitlines():
        prefix, rest = _PREFIX.match(raw).groups()
        if not rest.strip():
            lines.append(("", []))
            continue
        cut, last = [], 0
        for m in _END.finditer(rest):
            cut.append(rest[last:m.end(1)].strip())
            last = m.end()
        cut.append(rest[last:].strip())
        lines.append((prefix, [s for s in cut if s]))
    return lines


def sentences(lines):
    return [s for _, group in lines for s in group]


def rejoin(lines, changed):
    """(title, text) with the sentences of *changed* {number: new text, ""
    to drop it}. A line that lost everything goes, and a numbered list is
    numbered again."""
    n, out, title, number = 0, [], "", 0
    for at, (prefix, group) in enumerate(lines):
        kept = []
        for s in group:
            n += 1
            s = changed.get(n, s).strip()
            if s:
                kept.append(s)
        if at == 0:
            title = " ".join(kept)
            continue
        if group and not kept:
            continue
        m = re.match(r"(\s*)\d{1,2}([.)]\s+)$", prefix)
        if m and kept:
            number += 1
            prefix = f"{m.group(1)}{number}{m.group(2)}"
        elif kept and prefix.strip() == "":
            number = 0
        out.append(prefix + " ".join(kept) if kept else "")
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return title, text


# ── 4. The check ────────────────────────────────────────────────────────

def check_messages(title, text, sources, own=()):
    numbered = "\n".join(
        f"{n}. {quoted(s, 2000)}" for n, s in enumerate(
            sentences(split_text(title, text)), 1))
    note = capitals_note(title, text, sources)
    return _message("share_check",
                    "# The text that is about to leave\n\n"
                    f"(1 is its title.)\n{numbered}{note}\n\n"
                    f"{own_note(own)}\n\n"
                    f"# The entries it was made from\n\n"
                    f"{entries_block(sources)}")


def own_note(own):
    """Whether the exception of prompts/share_stays.txt holds for a text."""
    if own:
        return ("It is about the writer's own " + " and ".join(own)
                + ": the exception holds for that, and for nothing else.")
    return ("It is not about an illness, a grief or a love of the writer's: "
            "the exception does not hold.")


def capitals_note(title, text, sources):
    """Words of the text that begin with a capital inside a sentence and
    stand in the entries: names are among them. Nothing for a language
    that writes its nouns so."""
    words, all_words = [], 0
    known = " ".join(e["text"] for e in sources)
    for s in sentences(split_text(title, text)):
        tokens = re.findall(r"[^\W\d_][\w'’-]*", s)
        all_words += len(tokens)
        for w in tokens[1:]:
            if w[0].isupper() and w not in ("I", "I'm", "I’m", "I'll", "I'd",
                                            "I've", "I’ve", "I’ll", "I’d"):
                words.append(w)
    words = [w for w in dict.fromkeys(words)
             if re.search(rf"\b{re.escape(w)}\b", known)]
    if not words or len(words) > max(6, all_words * 0.12):
        return ""
    return ("\n\nWords in it that could be names: "
            + ", ".join(words[:30]) + ".")


def check(title, text, sources, complete, own=()):
    """One look for what slipped through: {"found": {sentence number:
    {"why", "instead"}}, "names": [...], "checked": number of sentences the
    model gave an entry}. A sentence without an entry was not checked and
    counts as found."""
    lines = split_text(title, text)
    total = len(sentences(lines))

    def ask():
        data = _load(complete(check_messages(title, text, sources, own),
                              CHECK_SCHEMA, "share_check", CHECK_TOKENS,
                              False))
        rows = {r.get("n"): r for r in data.get("checked") or []
                if isinstance(r, dict) and 1 <= (r.get("n") or 0) <= total}
        if len(rows) < total * 0.8:
            raise AnswerUnreadable("not every sentence was checked")
        found = {}
        for n in range(1, total + 1):
            row = rows.get(n)
            if row is None:
                found[n] = {"why": "unchecked", "instead": ""}
            elif row.get("why") != FINE:
                found[n] = {"why": row.get("why"),
                            "instead": str(row.get("instead") or "").strip()}
        for t in data.get("together") or []:
            n = t.get("drop") or 0
            if 1 <= n <= total and n not in found and t.get("why") != FINE:
                found[n] = {"why": t["why"], "instead": ""}
        return {"found": found, "checked": len(rows),
                "names": real_names(data.get("names"), sources)}
    return _twice("a check", ask)


# ── 5. Without a model ──────────────────────────────────────────────────

# Given names that are also words: they count only with their capital, and
# not at the start of a sentence.
_ALSO_WORDS = {
    "will", "mark", "rose", "grace", "hope", "may", "art", "bill", "frank",
    "jack", "pat", "rob", "sue", "dean", "faith", "joy", "dawn", "iris",
    "ivy", "ruby", "amber", "june", "april", "august", "penny", "drew",
    "chase", "grant", "miles", "reed", "victor", "carol", "daisy", "olive",
    "robin", "jay", "gene", "norm", "ray", "guy", "max", "earl", "pearl",
    "herb", "ginger", "summer", "autumn", "sky", "storm", "faith", "king",
    "young", "long", "short", "brown", "green", "black", "white", "gray",
    "smith", "baker", "cook", "miller", "carpenter", "mason", "potter"}
_WORD = re.compile(r"[^\W\d_][\w'’-]*")
_NOT_NAMES = {"the", "a", "an", "of", "and", "de", "la", "von", "van", "der",
              "den", "am", "im", "an", "st", "mr", "mrs", "ms", "dr", "herr",
              "frau", "pan", "paní", "my", "her", "his"}
_CONTACT = (
    ("safety", re.compile(r"[\w.+-]+@[\w-]+\.\w{2,}")),        # an email
    ("person", re.compile(r"(?<![\w/])@\w{2,}")),               # a handle
    ("safety", re.compile(r"(?<![\w.,-])\+?\d(?:[ ()/-]*\d){8,}(?![\w])")),
    ("safety", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,}")),  # IBAN
    # A link with a secret in it: a query, or a document's address.
    ("safety", re.compile(
        r"https?://\S*(?:\?|docs\.google|drive\.google|dropbox|/d/|sharepoint"
        r"|token|invite)\S*", re.I)),
)


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(c)).lower()


def real_names(names, sources):
    """The names the model listed that stand in the entries."""
    text = "\n".join(e["text"] for e in sources)
    out = []
    for name in names or []:
        name = _line(name, 80).strip(".,;:!?\"'“”„()")
        if (len(name) > 1 or name.isupper()) and name not in out \
                and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text):
            out.append(name)
    return out


def name_words(names):
    """The single words of *names* that name somebody or something."""
    words = {}
    for name in names:
        for w in _WORD.findall(name):
            if len(w) > 1 and _fold(w) not in _NOT_NAMES:
                words.setdefault(_fold(w), w)
    return words


def names_in(sentence, names):
    """Which of *names* (their words, also with an ending: "Thomas's",
    "Tomášovi") stand in *sentence*."""
    listed = name_words(names)
    found = []
    for at, m in enumerate(_WORD.finditer(sentence)):
        word = re.sub(r"['’]s$", "", m.group())
        folded, capital = _fold(word), word[:1].isupper()
        for key, name in listed.items():
            if key in _ALSO_WORDS:
                hit = folded == key and capital and at > 0
            elif folded == key:
                # Somebody dictated or typed it in small letters; a name
                # that was listed in small letters counts the same.
                hit = capital or len(key) > 3 or not name[:1].isupper()
            else:
                # Tomáš, Tomášovi; Marta, Martou.
                stem = key.rstrip("aeiouy") if len(key) > 4 else key
                hit = (capital and len(stem) >= 4 and folded.startswith(stem)
                       and len(folded) - len(stem) <= 4)
            if hit and name not in found:
                found.append(name)
    return found


def rule_findings(title, text, names):
    """{sentence number: {"why", "instead": "", "names": [...]}}"""
    found = {}
    for n, s in enumerate(sentences(split_text(title, text)), 1):
        named = names_in(s, names)
        if named:
            found[n] = {"why": "person", "instead": "", "names": named}
            continue
        for why, pattern in _CONTACT:
            if pattern.search(s):
                found[n] = {"why": why, "instead": "", "names": []}
                break
    return found


# ── The whole way of one text ───────────────────────────────────────────

def prepare(sources, complete, what="", who="", on_step=None, trace=None):
    """One suggestion, written and checked, or {"nothing": why}, or
    {"dropped": True} when too little was left. *trace* (a list) gets each
    stage for the tests: ("written", title, text), ("checked", ...)."""
    step = on_step or (lambda name: None)
    note = trace.append if trace is not None else (lambda row: None)
    step("writing")
    out = write(sources, complete, what, who)
    if "nothing" in out:
        note(("nothing", out["nothing"], ""))
        return out
    note(("written", out["title"], out["text"]))
    names = list(out["names"])
    before = len(sentences(split_text(out["title"], out["text"])))
    title, text = out["title"], out["text"]
    for left in reversed(range(CHECK_ROUNDS)):
        step("checking")
        seen = check(title, text, sources, complete, out["own"])
        names += [n for n in seen["names"] if n not in names]
        found = dict(seen["found"])
        for n, f in rule_findings(title, text, names).items():
            # The check may have a clean sentence for what the rule found.
            given = (found.get(n) or {}).get("instead", "")
            found[n] = {**f, "instead": given}
        if not found:
            break
        changed = {n: (f["instead"] if left else "")
                   for n, f in found.items()}
        title, text = rejoin(split_text(title, text), changed)
        note((f"checked {CHECK_ROUNDS - left}", title, text))
        if not title or not text:
            break
    # The last word has the rule: a clean sentence can hold a name again.
    last = rule_findings(title, text, names) if title and text else {}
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
        return False
    for passages in refused:
        theirs = _spans(passages, texts)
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
    listed = name_words(names)
    for m in _WORD.finditer(text):
        word = re.sub(r"['’]s$", "", m.group())
        mark = marks[m.start()]
        if (mark is None or mark[0] == "used") and _fold(word) in listed \
                and (word[:1].isupper() or _fold(word) not in _ALSO_WORDS):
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
