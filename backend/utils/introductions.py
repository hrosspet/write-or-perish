"""Introductions (INTRODUCTIONS_V1): the intention market's requests.

Two people are introduced when the intention of each moves the other's
forward (docs/INTRODUCTIONS.md, "What a match is"). What is compared is
what people published: the intentions of the person who searches (the
seeker), and of the others the intentions they published in Loore. The
Community Archive adds people who are not in Loore; for them the model
infers what they are trying to do from facts about their public posts
(utils/public_people.py), and Loore calls that a guess. No journal, profile
or unpublished intention is in any request here.

1. ``sweep``: first the seeker's own model describes, for each of their
   intentions, wishes from other fields that would fit it
   (``counterparts``). Then the small model of the same provider reads
   EVERY person with these examples in hand and names one point of contact
   for each. Nothing is filtered by similarity: that would remove the
   pairs worth finding. Without the counterparts the small model chose
   people who work on the same subject as the seeker (2026-12-22).
2. ``write``: the seeker's model takes the best and digs: what the two
   could do this month and what each would have from it. It sees the posts
   under the facts and first lists those too private to be used. It
   leaves out whoever it finds no match with.
3. ``choose``: one request sees all of them and gives each four numbers,
   the four points of the measure. At most three pass, and only with
   MIN_SCORE in all four. None is a valid answer.
4. ``their_side``: the same introduction written for the other person.
   Only for somebody with an account, who reads it if the seeker asks to
   be introduced.

The measure is three invented pairs (prompts/introductions_measure.txt),
in the requests of 2 and 3.

Why both the reading and the digging (blind test, 2026-12-22, three
judges, 57 introductions for one person): written for a random person they
were as surprising as for a picked one (2.3 against 2.4 of 4) and far
fewer were wanted (31 against 43 of 100).

What another person wrote goes into a request as a JSON string on one
line, and every request says that it is not an instruction. A model that
follows one all the same can give nothing away: it was sent nothing that
is not public. Its text is dropped when it holds an address, a link or a
handle.

*complete* is always ``complete(messages, schema, name, max_tokens,
small)`` returning the model's text, so the pipeline runs the same in the
task, the tests and a comparison script.

The people are dicts: {"intentions": [text, ...]} for somebody with an
account, {"facts": [...]} for somebody of the archive.
"""
import concurrent.futures
import json
import logging
import random
import re

from backend.utils.public_people import prompt_text

log = logging.getLogger(__name__)

# INTRODUCED NUMBERS (heuristics, 2026-12-22).
MAX_PICKS = 3
# What each of the four numbers has to be for an introduction to be shown.
MIN_SCORE = 3
# People in one sweep request: small enough that the last is read as well
# as the first, and that a request stays under the small Anthropic
# model's 100,000-token price step. Published intentions can be longer
# than facts, so the characters count as well.
SWEEP_GROUP = 25
SWEEP_GROUP_CHARS = 150_000
SWEEP_POOL = 6
# People the seeker's model writes for, and how many per request. Up to
# half of the places go to people with an account first: they published
# what they want, and can answer in Loore. Four are drawn at random from
# the rest, so that the quick reading's taste does not decide everything.
WRITE_PEOPLE = 24
WRITE_MEMBERS = 12
WRITE_RANDOM = 4
WRITE_GROUP = 6
# From how much pull somebody with an account gets such a place.
MEMBER_PULL = 3
# How many of them may rest on the same intention of the seeker's, at
# least: with few intentions they share the places evenly.
WRITE_PER_OWN = 4
# Published intentions of one person a request reads, the newest, and how
# much of each.
MAX_INTENTIONS = 12
MAX_INTENTION_CHARS = 2000
COUNTERPART_TOKENS = 8000
MAX_COUNTERPARTS = 90
# 25 people, and the small Anthropic model thinks on the same budget:
# 6,000 cut its answer off (2026-12-22).
SWEEP_TOKENS = 14000
# The model's thinking counts too: 10,000 cut an answer off (2026-12-22).
WRITE_TOKENS = 20000
CHOOSE_TOKENS = 6000
THEIR_SIDE_TOKENS = 3000
MESSAGE_TOKENS = 3000

# What a person reads of an introduction, in the order they read it.
TEXT_FIELDS = ("title", "why", "together", "you_get", "they_get", "weak")
JUDGED = ("yours", "theirs", "start", "unsought")
# Where the other person's name goes in a text (``named``).
NAME = "{name}"


def _object(**props):
    return {"type": "object", "additionalProperties": False,
            "required": list(props), "properties": props}


def _array(items):
    return {"type": "array", "items": items}


_INT, _STR = {"type": "integer"}, {"type": "string"}

COUNTERPARTS_SCHEMA = _object(counterparts=_array(_object(
    own=_INT, wish=_STR, then=_STR)))
SWEEP_SCHEMA = _object(people=_array(_object(
    p=_INT, own=_INT, item=_INT, counterpart=_INT, idea=_STR, pull=_INT)))
WRITE_SCHEMA = _object(
    private=_array(_object(p=_INT, fact=_INT)),
    introductions=_array(_object(
        p=_INT, own=_INT, items=_array(_INT), guess=_STR,
        **{k: _STR for k in TEXT_FIELDS})))
CHOOSE_SCHEMA = _object(
    scores=_array(_object(i=_INT, **{k: _INT for k in JUDGED})),
    picks=_array(_INT))
THEIR_SIDE_SCHEMA = _object(**{k: _STR for k in TEXT_FIELDS})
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
    prompt = prompt_text(system)
    if "{{measure}}" in prompt:
        prompt = prompt.replace(
            "{{measure}}", prompt_text("introductions_measure").strip())
    return [{"role": "system", "content": prompt.rstrip()},
            {"role": "user", "content": user.rstrip()}]


# ── The texts ───────────────────────────────────────────────────────────

# The end of a paragraph without a mark of its own: a published intention
# starts with its name on a line, "Lose the six kilos".
_OPEN_END = re.compile(r"(?<=[^\s.,:;!?…])\s*\n\s*\n\s*")


def quoted(text, most=MAX_INTENTION_CHARS):
    """What somebody wrote, as one JSON string on one line: nothing in it
    can end the quotation or look like a part of the request. A paragraph
    that ends without a mark gets a full stop, or its last sentence would
    run into the next one."""
    whole = _OPEN_END.sub(". ", str(text or "").strip())
    return json.dumps(" ".join(whole.split())[:most], ensure_ascii=False)


# An address, a link or a handle. A model has none to give: one that is in
# its text was put there by somebody's intention or post.
_ADDRESS = re.compile(
    r"[@{}<>]|://|\bwww\.|\b[\w-]+\.(?:com|org|net|io|me|app|xyz|co|info|"
    r"link|gg|ly|dev|ai|eu|de|at|cz|uk|ru|cn)\b|(?:\d[ ()/-]*){9}", re.I)


def _texts(entry, fields):
    """*fields* of a model's *entry*, each on one line, or None when one
    is missing or holds an address. The other person's name is only where
    ``named`` finds it."""
    out = {k: " ".join(str(entry.get(k) or "").split()) for k in fields}
    if (not all(out.values()) or NAME in out.get("title", "")
            or any(_ADDRESS.search(v.replace(NAME, ""))
                   for v in out.values())):
        return None
    return out


def named(texts, name):
    """*texts* with *name* where the model left the place for it."""
    return {k: v.replace(NAME, name) if isinstance(v, str) else v
            for k, v in texts.items()}


def own_block(own):
    return "# What the seeker published\n\n" + "\n".join(
        f"S{n}: {quoted(text)}" for n, text in enumerate(own, 1))


def items_of(person):
    return person.get("intentions") or person.get("facts") or []


def person_block(number, person, posts=False):
    """No name and no handle: the model judges what somebody wants, not
    who it may know them to be. *posts*: with the post under each fact."""
    if person.get("intentions"):
        return f"Person {number}, who published:\n" + "\n".join(
            f"  {i}. {quoted(text)}"
            for i, text in enumerate(person["intentions"], 1))
    return f"Person {number}, known from public posts:\n" + "\n".join(
        f"  {i}. ({f['kind'].replace('_', ' ')}, {f['date']}) "
        f"{quoted(f['text'])}"
        + (f"\n     Post: {quoted(f['quote'])}" if posts else "")
        for i, f in enumerate(person["facts"], 1))


# ── 1. Everyone, quickly ────────────────────────────────────────────────

def counterparts(own, complete):
    """Wishes that would fit the seeker's, from fields they would not
    think of: [{"own", "wish", "then"}]. The search goes on without them
    when the answer cannot be read."""
    for attempt in (1, 2):
        try:
            data = _load(complete(
                _message("introductions_counterparts", own_block(own)),
                COUNTERPARTS_SCHEMA, "introduction_counterparts",
                COUNTERPART_TOKENS, False))
        except AnswerUnreadable:
            log.warning("Introductions: the counterparts were unreadable "
                        "(try %d)", attempt)
            continue
        out = [{"own": c["own"], "wish": " ".join(str(c["wish"]).split()),
                "then": " ".join(str(c.get("then") or "").split())}
               for c in data.get("counterparts") or []
               if 1 <= (c.get("own") or 0) <= len(own) and c.get("wish")]
        if out:
            return out[:MAX_COUNTERPARTS]
    return []


def counterparts_block(found):
    if not found:
        return ""
    return "# Counterparts\n\n" + "\n".join(
        f"C{n} (for S{c['own']}): {c['wish']} Then: {c['then']}"
        for n, c in enumerate(found, 1)) + "\n\n"


def _groups(people):
    """The indexes of *people*, in order, in groups one request reads."""
    groups, room = [], 0
    for i, person in enumerate(people):
        size = len(person_block(i + 1, person))
        if not groups or len(groups[-1]) >= SWEEP_GROUP or size > room:
            groups.append([])
            room = SWEEP_GROUP_CHARS
        groups[-1].append(i)
        room -= size
    return groups


def sweep(own, people, complete, on_progress=None):
    """{index in *people*: {"own", "item", "idea", "pull"}}. A group whose
    request fails twice is left out and logged: the others still count.
    Raises AnswerUnreadable when no group could be read."""
    groups = _groups(people)
    examples = counterparts_block(counterparts(own, complete))
    found = {}

    def read(group):
        body = "\n\n".join(person_block(i + 1, people[i]) for i in group)
        messages = _message("introductions_sweep",
                            f"{own_block(own)}\n\n{examples}"
                            f"# The people\n\n{body}")
        for attempt in (1, 2):
            try:
                data = _load(complete(messages, SWEEP_SCHEMA,
                                      "introduction_sweep", SWEEP_TOKENS,
                                      True))
                return _sweep_entries(data, group, own, people)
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


def _sweep_entries(data, group, own, people):
    out = {}
    for e in data.get("people") or []:
        i = (e.get("p") or 0) - 1
        if (i not in group or i in out
                or not 1 <= (e.get("own") or 0) <= len(own)
                or not 1 <= (e.get("item") or 0) <= len(
                    items_of(people[i]))):
            continue
        out[i] = {"own": e["own"], "item": e["item"],
                  "idea": str(e.get("idea") or "")[:300],
                  "pull": max(0, min(10, int(e.get("pull") or 0)))}
    if not out:
        raise AnswerUnreadable("nobody of the group")
    return out


def shortlist(own, people, found, rng=None):
    """The people to write for, the strongest pull first: people with an
    account (WRITE_MEMBERS), then anybody, not more than an even share on
    one intention of the seeker's (one loud one would otherwise take every
    place), and WRITE_RANDOM of the others."""
    rng = rng or random.Random()
    ranked = sorted(found, key=lambda i: (-found[i]["pull"], i))
    chosen = [i for i in ranked if people[i].get("intentions")
              and found[i]["pull"] >= MEMBER_PULL][:WRITE_MEMBERS]
    room = WRITE_PEOPLE - WRITE_RANDOM
    share = max(WRITE_PER_OWN, -(-room // max(1, len(own))))
    taken = {}
    for i in chosen:
        taken[found[i]["own"]] = taken.get(found[i]["own"], 0) + 1
    for i in ranked:
        n = found[i]["own"]
        if (len(chosen) < room and i not in chosen
                and taken.get(n, 0) < share):
            taken[n] = taken.get(n, 0) + 1
            chosen.append(i)
    rest = [i for i in ranked if i not in set(chosen)]
    return chosen + rng.sample(rest, min(WRITE_PEOPLE - len(chosen),
                                         len(rest)))


# ── 2. Digging ──────────────────────────────────────────────────────────

def write(own, people, found, chosen, complete, on_progress=None):
    """The introductions the model wrote for the people of *chosen*, none
    for whom it found no match: a list of {"person": index, "own",
    "items", "guess", + TEXT_FIELDS}. Raises AnswerUnreadable when no
    group's answer could be read."""
    groups = [chosen[i:i + WRITE_GROUP]
              for i in range(0, len(chosen), WRITE_GROUP)]
    written, read = [], 0

    def dig(group):
        body = "\n\n".join(
            f"{person_block(i + 1, people[i], posts=True)}\n  First idea: "
            f"{quoted(found[i]['idea'])}" for i in group)
        messages = _message("introductions_write",
                            f"{own_block(own)}\n\n# The people\n\n{body}")
        for attempt in (1, 2):
            try:
                data = _load(complete(messages, WRITE_SCHEMA,
                                      "introduction_texts", WRITE_TOKENS,
                                      False))
                return _written_entries(data, group, own, people)
            except AnswerUnreadable:
                log.warning("Introductions: a written answer was unreadable "
                            "(try %d)", attempt)
        return None

    with concurrent.futures.ThreadPoolExecutor(SWEEP_POOL) as pool:
        futures = {pool.submit(dig, g): g for g in groups}
        for future in concurrent.futures.as_completed(futures):
            entries = future.result()
            if entries is not None:
                read += 1
                written += entries
            if on_progress:
                on_progress(len(futures[future]))
    if groups and not read:
        raise AnswerUnreadable("nothing was written")
    return sorted(written, key=lambda w: chosen.index(w["person"]))


def _written_entries(data, group, own, people):
    out, seen = [], set()
    if not isinstance(data.get("introductions"), list):
        raise AnswerUnreadable("no list")
    private = {((e.get("p") or 0) - 1, e.get("fact"))
               for e in data.get("private") or []}
    for e in data["introductions"]:
        i = (e.get("p") or 0) - 1
        if i not in group or i in seen:
            continue
        member = bool(people[i].get("intentions"))
        items = [n for n in dict.fromkeys(e.get("items") or [])
                 if isinstance(n, int)
                 and 1 <= n <= len(items_of(people[i]))]
        texts = _texts(e, TEXT_FIELDS if member
                       else TEXT_FIELDS + ("guess",))
        if (not items or texts is None
                or not member and any((i, n) in private for n in items)
                or not 1 <= (e.get("own") or 0) <= len(own)):
            continue
        seen.add(i)
        out.append({"person": i, "own": e["own"],
                    "items": items[:1 if member else 3], **texts})
    return out


# ── 3. Choosing ─────────────────────────────────────────────────────────

def introduction_block(number, w):
    return (f"Introduction {number}: {w['title']}\n"
            f"  The two wishes: {w['why']}\n"
            f"  What they could do: {w['together']}\n"
            f"  The seeker would have: {w['you_get']}\n"
            f"  The other would have: {w['they_get']}\n"
            f"  What may not fit: {w['weak']}")


def choose(own, people, written, complete):
    """The chosen of *written*, best first, at most MAX_PICKS, one per
    person, each with its four numbers under "scores". Whatever the model
    picked, one below MIN_SCORE in any of them is not a match."""
    if not written:
        return []

    def block(n, w):
        person = people[w["person"]]
        said = (quoted(items_of(person)[w["items"][0] - 1])
                if person.get("intentions")
                else f"a guess from public posts: {quoted(w['guess'])}")
        return (f"{introduction_block(n, w)}\n  Rests on S{w['own']} and on "
                f"what the other person wants: {said}")

    body = "\n\n".join(block(n, w) for n, w in enumerate(written, 1))
    data = _load(complete(
        _message("introductions_choose",
                 f"{own_block(own)}\n\n# The introductions\n\n{body}"),
        CHOOSE_SCHEMA, "introduction_choice", CHOOSE_TOKENS, False))
    scores = {e.get("i"): {k: max(0, min(4, int(e.get(k) or 0)))
                           for k in JUDGED}
              for e in data.get("scores") or []}
    return [{**written[n - 1], "scores": scores[n]}
            for n in dict.fromkeys(data.get("picks") or [])
            if isinstance(n, int) and 1 <= n <= len(written)
            and min(scores.get(n, {"": 0}).values()) >= MIN_SCORE
            ][:MAX_PICKS]


# ── 4. The other person's side ──────────────────────────────────────────

def their_side(introduction, own_text, other_text, complete):
    """The TEXT_FIELDS of *introduction* as the other person reads them."""
    data = _load(complete(
        _message("introductions_their_side",
                 f"# What the first person published\n\n{quoted(own_text)}"
                 "\n\n# What the second person published\n\n"
                 f"{quoted(other_text)}\n\n# The introduction, as the first "
                 "person reads it\n\n" + introduction_block(1, introduction)),
        THEIR_SIDE_SCHEMA, "introduction_their_side", THEIR_SIDE_TOKENS,
        False))
    texts = _texts(data, TEXT_FIELDS)
    if texts is None:
        raise AnswerUnreadable("a text is missing or holds an address")
    return texts


# ── The first message, to somebody of the archive ───────────────────────

def draft_message(introduction, own_text, quotes, complete):
    """{"message", "for_them"}: *introduction* the TEXT_FIELDS, *quotes*
    the other person's own posts it rests on."""
    posts = "\n".join(f"- {quoted(q)}" for q in quotes)
    data = _load(complete(
        _message("introductions_message",
                 "# The introduction\n\n"
                 + introduction_block(1, introduction)
                 + f"\n\n# The other person's posts\n\n{posts}"
                 + f"\n\n# The sender's intention\n\n{quoted(own_text)}"),
        MESSAGE_SCHEMA, "introduction_message", MESSAGE_TOKENS, False))
    out = {k: str(data.get(k) or "").strip() for k in ("message", "for_them")}
    if not all(out.values()):
        raise AnswerUnreadable("an empty message")
    return out
