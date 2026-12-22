"""Introductions (INTRODUCTIONS_V1): the intention market's first side.

Matching intentions needs many people on the other side, and Loore has
few. The Community Archive holds what thousands of people said in public
about what they make, look for, are stuck on and have (the pool,
utils/public_people.py). So one Loore user with their own intentions is
enough for a search:

1. ``draft_lines``: the user's own model reads their profile and
   intentions and writes a short list of lines: what they are after, with
   what is in the way, and what they have without offering it. The person
   edits the list. Only the lines go further; the journal, the profile and
   the intentions do not.
2. ``sweep``: first the user's model describes, for every line, lives in
   other fields that would complete it (``counterparts``). Then the small
   model of the same provider reads EVERY person of the pool with these
   examples in hand and names one point of contact for each. Nothing is
   filtered by similarity: that would remove the pairs worth finding.
   Without the counterparts the small model chose people who work on the
   same subject as the seeker (2026-12-22).
3. ``write``: the user's model takes the best and digs: what would happen
   between these two, what exists afterwards, what each gets. It sees the
   posts under the facts and first lists those too private to be used.
4. ``choose``: one request sees all of them, throws out ideas that would
   fit several people, and picks at most three. None is a valid answer.

Why both 2 and 3 (blind test, 2026-12-22, three judges, 57 introductions
for one person): written for a random person they were as surprising as
for a picked one (2.3 against 2.4 of 4) and far fewer were wanted (31
against 43 of 100). The surprise comes from digging, the wish from
picking. The September prompt that did neither reached 1.6 for surprise.

The other person is told nothing by Loore. The user writes to them, or
does not. This module holds the requests and what is accepted from their
answers; *complete* is always ``complete(messages, schema, name,
max_tokens, small)`` returning the model's text, so the pipeline runs the
same in the task, the tests and a comparison script.
"""
import concurrent.futures
import json
import logging
import random

from backend.utils.public_people import prompt_text

log = logging.getLogger(__name__)

# INTRODUCED NUMBERS (heuristics, 2026-12-22).
MAX_PICKS = 3
# People in one sweep request: small enough that the last is read as well
# as the first, and that a request stays under the small Anthropic
# model's 100,000-token price step.
SWEEP_GROUP = 25
SWEEP_POOL = 6
# People the user's model writes for, and how many per request. Four of
# them are drawn at random from the rest, so that the quick reading's
# taste does not decide everything.
WRITE_PEOPLE = 24
WRITE_RANDOM = 4
# How many of them may rest on the same line.
WRITE_PER_LINE = 4
WRITE_GROUP = 6
MAX_LINES = 16
MAX_LINE_CHARS = 400
LINES_TOKENS = 6000
COUNTERPART_TOKENS = 8000
MAX_COUNTERPARTS = 90
# 25 people, and the small Anthropic model thinks on the same budget:
# 6,000 cut its answer off (2026-12-22).
SWEEP_TOKENS = 14000
# The model's thinking counts too: 10,000 cut an answer off (2026-12-22).
WRITE_TOKENS = 20000
CHOOSE_TOKENS = 6000
MESSAGE_TOKENS = 3000

SIDES = ("after", "has")
TEXT_FIELDS = ("title", "yours", "theirs", "event", "first", "gives_you",
               "gives_them", "weak")
JUDGED = ("wanted", "specific", "surprising", "real", "both")


def _object(**props):
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


def _array(items):
    return {"type": "array", "items": items}


_INT, _STR = {"type": "integer"}, {"type": "string"}

LINES_SCHEMA = _object(lines=_array(_object(
    side={"type": "string", "enum": list(SIDES)}, text=_STR,
    **{"from": _STR})))
COUNTERPARTS_SCHEMA = _object(counterparts=_array(_object(
    line=_INT, life=_STR, then=_STR)))
SWEEP_SCHEMA = _object(people=_array(_object(
    p=_INT, line=_INT, fact=_INT, counterpart=_INT, idea=_STR, pull=_INT)))
WRITE_SCHEMA = _object(
    private=_array(_object(p=_INT, fact=_INT)),
    introductions=_array(_object(
        p=_INT, title=_STR, line=_INT, facts=_array(_INT), yours=_STR,
        theirs=_STR, event=_STR, first=_STR, gives_you=_STR,
        gives_them=_STR, weak=_STR)))
CHOOSE_SCHEMA = _object(
    scores=_array(_object(i=_INT, **{k: _INT for k in JUDGED})),
    picks=_array(_INT))
MESSAGE_SCHEMA = _object(message=_STR, for_them=_STR)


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


def _message(system, user):
    return [{"role": "system", "content": prompt_text(system).rstrip()},
            {"role": "user", "content": user.rstrip()}]


# ── 1. The person's lines ───────────────────────────────────────────────

def clean_lines(lines):
    """Lines as they are stored and used, from the model or the person:
    known side, some text, within the lengths. *on* False is a line the
    person took out of the search and may take in again."""
    out = []
    for line in lines or []:
        if not isinstance(line, dict) or line.get("side") not in SIDES:
            continue
        text = " ".join(str(line.get("text") or "").split())
        if not text:
            continue
        out.append({"side": line["side"], "text": text[:MAX_LINE_CHARS],
                    "from": str(line.get("from") or "").strip()[:120],
                    "on": line.get("on") is not False})
    return out[:MAX_LINES]


def draft_lines(profile, intentions, complete):
    data = _load(complete(
        _message("introductions_lines",
                 f"# Profile\n\n{profile or '(none)'}\n\n"
                 f"# Intentions\n\n{intentions or '(none)'}"),
        LINES_SCHEMA, "introduction_lines", LINES_TOKENS, False))
    lines = clean_lines(data.get("lines"))
    if not lines:
        raise AnswerUnreadable("no lines")
    return lines


def lines_block(lines):
    names = {"after": "after", "has": "has"}
    return "# The seeker's lines\n\n" + "\n".join(
        f"L{n} ({names[x['side']]}): {x['text']}"
        for n, x in enumerate(lines, 1))


# ── 2. Everyone, quickly ────────────────────────────────────────────────

def person_block(number, person, posts=False):
    """*person*: {"facts": [...]}, with the post under each fact when
    *posts*. No name and no handle: the model judges the facts, not who it
    may know the person to be."""
    facts = "\n".join(
        f"  {i}. ({f['kind'].replace('_', ' ')}, {f['date']}) {f['text']}"
        + (f"\n     Post: {' '.join(f['quote'].split())}" if posts else "")
        for i, f in enumerate(person["facts"], 1))
    return f"Person {number}\n{facts}"


def counterparts(lines, complete):
    """Lives that would complete the lines, from fields the person would
    not think of: [{"line", "life", "then"}]. The search goes on without
    them when the answer cannot be read."""
    for attempt in (1, 2):
        try:
            data = _load(complete(
                _message("introductions_counterparts", lines_block(lines)),
                COUNTERPARTS_SCHEMA, "introduction_counterparts",
                COUNTERPART_TOKENS, False))
        except AnswerUnreadable:
            log.warning("Introductions: the counterparts were unreadable "
                        "(try %d)", attempt)
            continue
        out = [{"line": c["line"], "life": " ".join(str(c["life"]).split()),
                "then": " ".join(str(c.get("then") or "").split())}
               for c in data.get("counterparts") or []
               if 1 <= (c.get("line") or 0) <= len(lines) and c.get("life")]
        if out:
            return out[:MAX_COUNTERPARTS]
    return []


def counterparts_block(found):
    if not found:
        return ""
    return "# Counterparts\n\n" + "\n".join(
        f"C{n} (for L{c['line']}): {c['life']} Then: {c['then']}"
        for n, c in enumerate(found, 1)) + "\n\n"


def sweep(lines, people, complete, on_progress=None):
    """{index in *people*: {"line", "fact", "idea", "pull"}}. A group whose
    request fails twice is left out and logged: the others still count.
    Raises AnswerUnreadable when no group could be read."""
    groups = [list(range(i, min(i + SWEEP_GROUP, len(people))))
              for i in range(0, len(people), SWEEP_GROUP)]
    examples = counterparts_block(counterparts(lines, complete))
    found = {}

    def read(group):
        body = "\n\n".join(person_block(i + 1, people[i]) for i in group)
        messages = _message("introductions_sweep",
                            f"{lines_block(lines)}\n\n{examples}"
                            f"# The people\n\n{body}")
        for attempt in (1, 2):
            try:
                data = _load(complete(messages, SWEEP_SCHEMA,
                                      "introduction_sweep", SWEEP_TOKENS,
                                      True))
                return _sweep_entries(data, group, lines, people)
            except AnswerUnreadable:
                log.warning("Introductions: a sweep answer was unreadable "
                            "(try %d)", attempt)
        return {}

    with concurrent.futures.ThreadPoolExecutor(SWEEP_POOL) as pool:
        futures = {pool.submit(read, g): g for g in groups}
        for future in concurrent.futures.as_completed(futures):
            found.update(future.result())
            if on_progress:
                on_progress(len(futures[future]))
    if people and not found:
        raise AnswerUnreadable("no group was read")
    return found


def _sweep_entries(data, group, lines, people):
    out = {}
    for e in data.get("people") or []:
        i = (e.get("p") or 0) - 1
        if (i not in group or i in out
                or not 1 <= (e.get("line") or 0) <= len(lines)
                or not 1 <= (e.get("fact") or 0) <= len(people[i]["facts"])):
            continue
        out[i] = {"line": e["line"], "fact": e["fact"],
                  "idea": str(e.get("idea") or "")[:300],
                  "pull": max(0, min(10, int(e.get("pull") or 0)))}
    if not out:
        raise AnswerUnreadable("nobody of the group")
    return out


def shortlist(found, rng=None):
    """The people to write for: the strongest pull first, not more than
    WRITE_PER_LINE on one line (one loud line would otherwise take every
    place), and WRITE_RANDOM of the others."""
    rng = rng or random.Random()
    ranked = sorted(found, key=lambda i: (-found[i]["pull"], i))
    room, per_line = WRITE_PEOPLE - WRITE_RANDOM, {}
    chosen = []
    for i in ranked:
        line = found[i]["line"]
        if len(chosen) < room and per_line.get(line, 0) < WRITE_PER_LINE:
            per_line[line] = per_line.get(line, 0) + 1
            chosen.append(i)
    rest = [i for i in ranked if i not in set(chosen)]
    return chosen + rng.sample(rest, min(WRITE_PEOPLE - len(chosen),
                                         len(rest)))


# ── 3. Digging ──────────────────────────────────────────────────────────

def write(lines, people, found, chosen, complete, on_progress=None):
    """One introduction per person of *chosen* that the model wrote one
    for: a list of {"person": index, "line", "facts", + TEXT_FIELDS}."""
    groups = [chosen[i:i + WRITE_GROUP]
              for i in range(0, len(chosen), WRITE_GROUP)]
    written = []

    def dig(group):
        body = "\n\n".join(
            f"{person_block(i + 1, people[i], posts=True)}\n  First idea: "
            f"{found[i]['idea']}" for i in group)
        messages = _message("introductions_write",
                            f"{lines_block(lines)}\n\n# The people\n\n{body}")
        for attempt in (1, 2):
            try:
                data = _load(complete(messages, WRITE_SCHEMA,
                                      "introduction_texts", WRITE_TOKENS,
                                      False))
                return _written_entries(data, group, lines, people)
            except AnswerUnreadable:
                log.warning("Introductions: a written answer was unreadable "
                            "(try %d)", attempt)
        return []

    with concurrent.futures.ThreadPoolExecutor(SWEEP_POOL) as pool:
        futures = {pool.submit(dig, g): g for g in groups}
        for future in concurrent.futures.as_completed(futures):
            written += future.result()
            if on_progress:
                on_progress(len(futures[future]))
    if chosen and not written:
        raise AnswerUnreadable("nothing was written")
    return sorted(written, key=lambda w: chosen.index(w["person"]))


def _written_entries(data, group, lines, people):
    out, seen = [], set()
    private = {((e.get("p") or 0) - 1, e.get("fact"))
               for e in data.get("private") or []}
    for e in data.get("introductions") or []:
        i = (e.get("p") or 0) - 1
        if i not in group or i in seen:
            continue
        facts = [n for n in dict.fromkeys(e.get("facts") or [])
                 if isinstance(n, int) and 1 <= n <= len(people[i]["facts"])]
        texts = {k: " ".join(str(e.get(k) or "").split())
                 for k in TEXT_FIELDS}
        if (not facts or not all(texts.values())
                or any((i, n) in private for n in facts)
                or not 1 <= (e.get("line") or 0) <= len(lines)):
            continue
        seen.add(i)
        out.append({"person": i, "line": e["line"], "facts": facts[:3],
                    **texts})
    return out


# ── 4. Choosing ─────────────────────────────────────────────────────────

def introduction_block(number, w):
    return (f"Introduction {number}: {w['title']}\n"
            f"  Seeker (L{w['line']}): {w['yours']}\n"
            f"  Other: {w['theirs']}\n"
            f"  What would happen: {w['event']}\n"
            f"  First step: {w['first']}\n"
            f"  Gives the seeker: {w['gives_you']}\n"
            f"  Gives the other: {w['gives_them']}\n"
            f"  Weak point: {w['weak']}")


def choose(lines, written, complete):
    """The chosen of *written*, best first, at most MAX_PICKS, one per
    person; each with its five scores under "scores"."""
    if not written:
        return []
    body = "\n\n".join(introduction_block(n, w)
                       for n, w in enumerate(written, 1))
    data = _load(complete(
        _message("introductions_choose",
                 f"{lines_block(lines)}\n\n# The introductions\n\n{body}"),
        CHOOSE_SCHEMA, "introduction_choice", CHOOSE_TOKENS, False))
    scores = {e.get("i"): {k: max(0, min(4, int(e.get(k) or 0)))
                           for k in JUDGED}
              for e in data.get("scores") or []}
    picks = []
    for n in dict.fromkeys(data.get("picks") or []):
        if isinstance(n, int) and 1 <= n <= len(written):
            picks.append({**written[n - 1], "scores": scores.get(n)})
    return picks[:MAX_PICKS]


# ── The first message ───────────────────────────────────────────────────

def draft_message(introduction, line_text, quotes, complete):
    """{"message", "for_them"}: *introduction* the TEXT_FIELDS, *quotes*
    the other person's own posts it rests on."""
    posts = "\n".join(f"- {q}" for q in quotes)
    data = _load(complete(
        _message("introductions_message",
                 "# The introduction\n\n"
                 + introduction_block(1, {**introduction, "line": 1})
                 + f"\n\n# The other person's posts\n\n{posts}"
                 + f"\n\n# The sender's line\n\n{line_text}"),
        MESSAGE_SCHEMA, "introduction_message", MESSAGE_TOKENS, False))
    out = {k: str(data.get(k) or "").strip() for k in ("message", "for_them")}
    if not all(out.values()):
        raise AnswerUnreadable("an empty message")
    return out
