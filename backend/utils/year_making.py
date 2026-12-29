"""Making somebody's year (YEAR_V1, A.232; docs/YOUR-YEAR.md): the requests
and what code keeps of their answers.

One making, started by the person or by Loore (utils/year_ahead):

1. ``collect`` their own entries of the year (utils/year_entries).
2. Up to DIRECT_TOKENS of them go to their chat model whole. More: the
   small model of the same provider (the profile's version model,
   PROFILE_VERSION_MODEL_<PROVIDER>) reads all of them in windows, twice:
   for what the person wished for, then, with that list, for the entries
   that bear on it. The chat model reads the chosen entries.
3. The chat model writes the year (prompts/year_write.txt).
4. ``draft_from`` keeps what code can prove: every quote stands word for
   word in the entry it names, a day comes after its wish, an outcome has
   an entry that shows it (without one a wish is "open"), and a date in
   what is said is the date of one of its quotes. A passage whose quote is
   not there goes, with what was said about it.
5. The chat model reads that draft again as a second reader
   (prompts/year_check.txt): each "unnoticed" day is kept only when the
   person has not said it themselves and it matters; every sentence loses
   what its quotes don't carry.
6. ``assemble`` puts the person's corrections of the year before into the
   new one: their version of a passage stays, what they took out stays
   out, also in the other parts.

A second reading that does not answer for the draft is asked for again
once; then the run ends with a sentence and nothing is saved, and so it
does when nothing is left of the draft. The version before stays.

The person's model and provider are never switched: no key for it, or no
chat model of its provider, ends the run with a sentence. The two requests
of 3 and 5 begin with the same bytes, so the second reads the entries from
the prompt cache.

What a request carries is put together right before that request, from the
entries as they are at that moment (``Making.now``): one deleted, set to
None or withheld a second ago is in no later request, and neither is a
wish, a passage or a correction that quotes it. Every request goes out on
the chat key, never on the training key, whatever the entries are set to.
"""
import json
import logging
import os
import re
from itertools import zip_longest
from datetime import datetime

from backend.utils import year_entries as ye

logger = logging.getLogger(__name__)

REQUEST_TYPE = "year_review"

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# Tokens of entries the chat model reads itself, as that model counts
# them (Making.size: Loore's estimate by the ratio of its tokenizer). It
# bounds what one making costs (a test in test_your_year.py does the sum).
DIRECT_TOKENS = 120_000
# One window of the small model (this and MAX_TOKENS in Loore's estimate).
# Smaller than it could be: in a long one it passes over sentences that
# stand in the middle of an entry.
WINDOW_TOKENS = 25_000
# All that one making reads. Above it the longest imported texts are left
# out, and the page says so.
MAX_TOKENS = 1_500_000
# Requests to the small model at the same time.
SMALL_AT_ONCE = 3
MAX_WISHES_PER_WINDOW = 12
# Sentences with a wish that go into the second reading; of more, the first
# quarter of these and a choice spread over the rest of the year.
MAX_WISHES = 40
# An entry up to this length is given whole to the second reading.
WISH_ENTRY_CHARS = 600
MAX_DAYS_PER_WINDOW = 40
# The words by which code finds the entries that touch a wish: at most
# this many of one entry's, each at least three characters long.
MAX_ABOUT = 16
MAX_WANTED, MAX_UNNOTICED = 7, 3
# The second reading counts as read when it answers for this share of what
# was said in the draft; what it leaves out goes.
MIN_ANSWERED = 0.5
# "What kept coming back" needs this many entries of different months.
MIN_RETURNS = 3

# For the estimate of a making's cost (estimated_microdollars): what the
# prompts add to the entries, what the two answers together hold (the one
# real run wrote 8,447 tokens), and what the small model writes about one
# window (a guess).
PROMPT_TOKENS, ANSWER_TOKENS, WINDOW_ANSWER_TOKENS = 3_000, 8_500, 1_500

BECAME = ("happened", "changed", "let_go", "open")


class YearFailed(Exception):
    """The run stops; *code* is one of year_page.FAILURES. *account*: the
    provider refuses every request of Loore's account (no credit, a wrong
    key), so the next person's making would fail too."""

    def __init__(self, code, account=False):
        super().__init__(code)
        self.code = code
        self.account = account


# ── Models and requests ─────────────────────────────────────────────────

def models_for(user):
    """(chat model, small model of the same provider)."""
    from flask import current_app
    from backend.tasks.intentions import model_for_user
    from backend.utils.api_keys import get_api_keys_for_usage
    cfg = current_app.config
    supported = cfg["SUPPORTED_MODELS"]
    try:
        chat = model_for_user(user)
    except RuntimeError:
        raise YearFailed("no_model")
    provider = (supported.get(chat) or {}).get("provider")
    if not get_api_keys_for_usage(cfg, "chat").get(provider):
        raise YearFailed("no_model")
    small = cfg.get(f"PROFILE_VERSION_MODEL_{(provider or '').upper()}")
    if (supported.get(small) or {}).get("provider") != provider:
        small = chat
    return chat, small


def provider_of(model_id):
    from flask import current_app
    return (current_app.config["SUPPORTED_MODELS"].get(model_id)
            or {}).get("provider")


def _in_model_tokens(units, origin, model_id):
    """Loore's estimate *units* of a text in tokens as *model_id* counts
    them. The ratios are the upper ends of what was measured
    (utils/tokens)."""
    from backend.utils.tokens import TOKENS_PER_UNIT_PRIOR, tokenizer_family
    kind = "tweets" if origin == "twitter" else "threads"
    return int(units * TOKENS_PER_UNIT_PRIOR[kind][
        tokenizer_family(model_id)])


def estimated_microdollars(user, year):
    """About what one making of *year* costs, from the token counts stored
    with the entries: none is opened."""
    from sqlalchemy import func
    from backend.models import Node
    from backend.utils.cost import calculate_llm_cost_microdollars as cost
    chat, small = models_for(user)
    sums = ye.own_entries(user, year).with_entities(
        Node.origin, func.sum(Node.token_count)).group_by(Node.origin).all()
    whole = sum(_in_model_tokens(units or 0, origin, chat)
                for origin, units in sums)
    read = min(whole, DIRECT_TOKENS)
    if provider_of(chat) == "anthropic":
        first, second = {"cache_write_tokens": read}, {
            "cache_read_tokens": read}
        prompt = PROMPT_TOKENS
    else:
        first, second = {}, {"cached_input_tokens": read}
        prompt = PROMPT_TOKENS + read
    total = (cost(chat, prompt, ANSWER_TOKENS, **first)
             + cost(chat, prompt, 0, **second))
    if whole > DIRECT_TOKENS:
        units = min(sum(n or 0 for _origin, n in sums), MAX_TOKENS)
        parts = units // WINDOW_TOKENS + 1
        total += 2 * parts * cost(
            small, whole // parts + PROMPT_TOKENS, WINDOW_ANSWER_TOKENS)
    return total


def prompt_text(name, **values):
    """backend/prompts/<name>.txt with its {places} filled in one pass (a
    filled-in text is never searched for another place)."""
    path = os.path.join(os.path.dirname(__file__), "..", "prompts",
                        f"{name}.txt")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return re.sub(r"\{(" + "|".join(map(re.escape, values)) + r")\}",
                  lambda m: str(values[m.group(1)]), text) if values else text


def messages_for(entries, period, task, provider):
    """The reader's prompt, the entries, then the task. Everything before
    the task is the same for two requests about the same entries."""
    block = {"type": "text", "text": (
        "<entries>\n" + ye.render_entries(entries) + "\n</entries>")}
    if provider == "anthropic":
        block["cache_control"] = {"type": "ephemeral"}
    return [
        {"role": "system", "content": [{"type": "text", "text": prompt_text(
            "year_reader", period=period).strip()}]},
        {"role": "user", "content": [
            block, {"type": "text", "text": task.strip()}]},
    ]


def _call_model(model_id, messages, api_keys, user_id):
    """The one request (stubbed in tests)."""
    from backend.llm_providers import LLMProvider
    return LLMProvider.get_completion(
        model_id, messages, api_keys, user_id=user_id)


def json_in(text):
    """The JSON object in a reply, or None."""
    text = text or ""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


class Making:
    """One run: its models, its requests and their cost rows."""

    def __init__(self, user, year, on_step=None, may_go_on=None,
                 cost_ref=None):
        """*cost_ref*: what its cost rows name (spend.ahead_ref for a
        making in advance)."""
        from flask import current_app
        self.app = current_app._get_current_object()
        self.user_id = user.id
        self.cost_ref = cost_ref or f"year:{year}"
        self.year = year
        self.chat, self.small = models_for(user)
        self.provider = provider_of(self.chat)
        self.on_step = on_step or (lambda step: None)
        self.may_go_on = may_go_on or (lambda: None)

    def user(self):
        """The account, in the session of the thread that asks."""
        from backend.extensions import db
        from backend.models import User
        user = db.session.get(User, self.user_id)
        if user is None:
            raise YearFailed("stopped")
        return user

    def now(self, entries):
        """*entries* as they are at this moment
        (year_entries.as_they_are_now)."""
        return ye.as_they_are_now(self.user(), entries)

    def size(self, entry):
        """*entry* in tokens as the chat model counts them."""
        return _in_model_tokens(entry.tokens, entry.origin, self.chat)

    def period(self):
        return ye.period_text(self.user(), self.year)

    def ask(self, model_id, build, answers=None):
        """The JSON object *model_id* answers to the messages *build*
        gives, asked a second time when the first answer is none, or none
        to this question (*answers*: a test of the object). *build* is
        called right before each request and reads the entries as they are
        then; None from it: nothing is left to ask about."""
        from backend.llm_providers import is_refused
        for _attempt in range(2):
            self.may_go_on()
            messages = build()
            if messages is None:
                return None
            resp = self._request(model_id, messages)
            if is_refused(resp):
                raise YearFailed("declined")
            found = json_in(resp.get("content"))
            if found is not None and (answers is None or answers(found)):
                return found
        raise YearFailed("no_answer")

    def _request(self, model_id, messages):
        from backend.llm_providers import note_account_failure
        from backend.utils import soft_limit
        from backend.utils.api_keys import get_api_keys_for_usage
        from backend.utils.error_privacy import describe_exception
        # Always the chat key: the training key is for text licensed for
        # training, and this carries a whole year.
        keys = get_api_keys_for_usage(self.app.config, "chat")
        try:
            resp = _call_model(model_id, messages, keys, self.user_id)
        except Exception as e:  # noqa: BLE001 - the page says it stopped
            soft_limit.reraise(e)
            account = note_account_failure(e, self.provider, model=model_id)
            logger.warning("Year of user %s: a request to %s failed: %s",
                           self.user_id, model_id, describe_exception(e))
            raise YearFailed("model", account=account is not None)
        self._log_cost(model_id, resp)
        return resp

    def _log_cost(self, model_id, resp):
        from backend.extensions import db
        from backend.models import APICostLog
        from backend.utils.cost import llm_cost_log_fields
        db.session.add(APICostLog(
            user_id=self.user_id, model_id=model_id,
            request_type=REQUEST_TYPE, request_ref=self.cost_ref,
            **llm_cost_log_fields(model_id, resp)))
        db.session.commit()

    def ask_small(self, builds):
        """The small model's answers to what *builds* give (``ask``), a
        few at a time, in order; {} where nothing was left to ask."""
        from concurrent.futures import ThreadPoolExecutor
        from backend.extensions import db

        def one(build):
            with self.app.app_context():
                try:
                    return self.ask(self.small, build) or {}
                finally:
                    db.session.remove()
        with ThreadPoolExecutor(SMALL_AT_ONCE,
                                thread_name_prefix="year") as pool:
            return list(pool.map(one, builds))


# ── What is read ────────────────────────────────────────────────────────

def within_limits(entries):
    """(entries, whether something was left out): no single text over
    MAX_ENTRY_TOKENS (cut by ``collect``), and all of them within
    MAX_TOKENS, the longest imported ones given up first."""
    cut = any(e.text.endswith(ye.CUT) for e in entries)
    over = sum(e.tokens for e in entries) - MAX_TOKENS
    if over <= 0:
        return entries, cut
    gone = set()
    for e in sorted(entries, key=lambda e: (e.origin is None, -e.tokens)):
        if over <= 0:
            break
        gone.add(e.number)
        over -= e.tokens
    return [e for e in entries if e.number not in gone], True


def windows(entries):
    """*entries* in runs of at most WINDOW_TOKENS."""
    out, size = [[]], 0
    for e in entries:
        if out[-1] and size + e.tokens > WINDOW_TOKENS:
            out.append([])
            size = 0
        out[-1].append(e)
        size += e.tokens
    return out


def quote_of(raw, by_number, after=None):
    """A model's {"entry", "words"} as {"node", "words"} with the entry's
    own characters, or None: no such entry, not word for word, or not
    later than the entry *after*."""
    if not isinstance(raw, dict):
        return None
    try:
        entry = by_number.get(int(raw.get("entry")))
    except (TypeError, ValueError):
        return None
    if entry is None or (after is not None and entry.number <= after):
        return None
    words = ye.locate(raw.get("words") if isinstance(raw.get("words"), str)
                      else "", entry.text)
    if words is None:
        return None
    return {"node": entry.node_id, "words": words, "number": entry.number}


def _list(value):
    return value if isinstance(value, list) else []


def _known(value, by_number):
    """The entry numbers of a model's list that exist: a choice of what to
    read next."""
    out = []
    for n in _list(value):
        try:
            if int(n) in by_number:
                out.append(int(n))
        except (TypeError, ValueError):
            pass
    return out


def _rests_on(value, by_number):
    """The node ids of the entries a text says it rests on, or None when
    it names none, or one that is not there: then nobody can say what it
    rests on, and it is not kept."""
    numbers = _list(value)
    known = _known(numbers, by_number)
    if not numbers or len(known) != len(numbers):
        return None
    return sorted({by_number[n].node_id for n in known})


def _question(text, node_ids, entries):
    """A question with the entries it rests on, each as it was read: a
    question has no quotes to look for, so an edit of any of them is
    enough for it to go."""
    return {"text": text, "rests_on": sorted(set(node_ids)), "read": {
        str(e.node_id): e.whole for e in entries
        if e.node_id in node_ids}}


# The question opens a session and stays in its thread, also when an entry it
# rests on is deleted (year_page.make_session). So it may tell nothing that
# one entry alone could have told: it rests on two at least, and it holds no
# number but the next year's (no day, no amount), no quotation marks and no
# more than four words in a row from an entry. The second reader answers for
# what code can't see: names, events, a diagnosis.
_MARKED = re.compile(r"[\"“”„‟«»‹›]|(?<!\w)['‘‚][^'’‘]+['’‘](?!\w)")
WORDS_IN_A_ROW = 5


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


def _still_quoted(q, by_node):
    entry = by_node.get(q["node"])
    return entry is not None and ye.locate(
        q["words"], entry.text) is not None


def _about(value):
    return [w.strip() for w in _list(value)
            if isinstance(w, str) and 3 <= len(w.strip()) <= 40][:MAX_ABOUT]


def touching(entries, about):
    """The entries after the first wish in which a word of any wish stands
    (*about*: {number of a wish's entry: its words}), each cut to the
    sentences around it, in the order in which to take them: by turns, one
    for each word, the rare words first, so that a name on every page does
    not take the room of a place mentioned ten times. A word given for a
    wish of December also finds what touches one of January. The end of a
    word is left open, for its other forms."""
    words = sorted({w.casefold() for ws in about.values() for w in ws})
    stems = {w: re.escape(w[:-1] if len(w) > 5 else w) for w in words}
    if not stems:
        return []
    anyone = re.compile(
        r"(?<!\w)(?:" + "|".join(stems.values()) + ")", re.I)
    later = [e for e in entries
             if e.number > min(about) and anyone.search(e.text)]
    found = []
    for stem in stems.values():
        one = re.compile(r"(?<!\w)" + stem, re.I)
        found.append(evenly([e for e in later if one.search(e.text)]))
    found.sort(key=len)
    order = {e.number: e for turn in zip_longest(*found)
             for e in turn if e is not None}
    return [ye.cut_around(e, anyone) for e in order.values()]


def evenly(entries):
    """*entries* in an order of which every beginning is spread over the
    whole: the middle one, then the middles of the halves, and so on."""
    out, parts = [], [entries]
    while parts:
        half = []
        for part in parts:
            if part:
                m = len(part) // 2
                out.append(part[m])
                half += [part[:m], part[m + 1:]]
        parts = half
    return out


def _wish_text(entry, words):
    """What the second reading is told of an entry with a wish in it: the
    whole entry when it is short, because the small model tends to copy
    one line of a list and leave the others; else the lines it copied."""
    text = " ".join(entry.text.split())
    return text if len(text) <= WISH_ENTRY_CHARS else " ".join(words)


def choose(making, entries):
    """The entries the chat model reads out of a year over DIRECT_TOKENS:
    chosen by the small model in two readings (year_find_wishes, then
    year_find_days with the wishes of the whole year)."""
    by_number = {e.number: e for e in entries}
    parts = windows(entries)

    def build(name, i, **values):
        """What reads window *i*, put together when it is asked for."""
        def messages():
            part = making.now(parts[i])
            filled = {k: v() if callable(v) else v
                      for k, v in values.items()}
            if not part or None in filled.values():
                return None
            return messages_for(part, making.period(), prompt_text(
                name, part=i + 1, parts=len(parts), **filled),
                making.provider)
        return messages
    wishes, returning, about = [], [], {}
    for answer in making.ask_small([
            build("year_find_wishes", i, max_wishes=MAX_WISHES_PER_WINDOW)
            for i in range(len(parts))]):
        for raw in _list(answer.get("wishes")):
            if not isinstance(raw, dict):
                continue
            found = [q for words in _list(raw.get("sentences"))
                     if (q := quote_of({**raw, "words": words}, by_number))]
            wishes += found
            if found:
                about[found[0]["number"]] = _about(raw.get("about"))
        for raw in _list(answer.get("returning")):
            if isinstance(raw, dict):
                returning.append(_known(raw.get("entries"), by_number))
    wishes.sort(key=lambda q: q["number"])
    if len(wishes) > MAX_WISHES:
        # A quarter from the start, where the resolutions stand.
        first = MAX_WISHES // 4
        wishes = wishes[:first] + sorted(
            evenly(wishes[first:])[:MAX_WISHES - first],
            key=lambda q: q["number"])

    def listed():
        """The wishes whose entries still say them, or None."""
        by_node = {e.node_id: e for e in making.now(
            [by_number[n] for n in sorted({w["number"] for w in wishes})])}
        said = {}
        for w in wishes:
            if _still_quoted(w, by_node):
                said.setdefault(w["node"], []).append(w["words"])
        return "\n".join(
            f"{i + 1}. \"{_wish_text(by_node[node], words)}\" "
            f"({by_node[node].when:%B %Y})"
            for i, (node, words) in enumerate(said.items())) or None
    days = []
    if wishes:
        for answer in making.ask_small([
                build("year_find_days", i, wishes=listed,
                      max_days=MAX_DAYS_PER_WINDOW)
                for i in range(len(parts))]):
            days.append([n for raw in _list(answer.get("days"))
                         if isinstance(raw, dict)
                         for n in _known([raw.get("entry")], by_number)])
    # The wishes first; then, up to a quarter of the room, what the small
    # model picked, by turns, so that every part of the year is there; then
    # what returns; most of the room goes to the sentences in which code
    # finds the words of a wish. The small model overlooks a sentence in
    # the middle of an entry about something else; a search does not.
    chosen, room = {}, DIRECT_TOKENS

    def take(some, limit):
        nonlocal room
        for e in some:
            size = making.size(e)
            if e.number not in chosen and size <= min(room, limit):
                chosen[e.number] = e
                room -= size
                limit -= size
    take([by_number[w["number"]] for w in wishes], room)
    take([by_number[d[i]] for i in range(max(map(len, days), default=0))
          for d in days if i < len(d)], room // 4)
    take([by_number[n] for numbers in returning
          for n in numbers[:2] + numbers[-2:]], room // 8)
    take(touching(entries, about), room)
    return [chosen[e.number] for e in entries if e.number in chosen]


# ── The writer's answer, as far as code can prove it ────────────────────

def _said(value):
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return re.sub(r"\s*\u2014\s*|\s+\u2013\s+", ", ", text[:600]) or None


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


def _dates_fit(said, quotes, by_number):
    """Whether every date *said* names is the date of one of *quotes*, or
    stands in one: a day by its day, a month alone by its month. English
    only; in another language the second reader is the one who checks."""
    words = " ".join(q["words"] for q in quotes).casefold()
    days = {(by_number[q["number"]].when.day,
             _MONTHS[by_number[q["number"]].when.month - 1])
            for q in quotes}
    for m in _DAY.finditer(said or ""):
        day = (int(m[1] or m[4]), m[2] or m[3])
        if day not in days and m[0].casefold() not in words:
            return False
    return all(m[1] in {month for _d, month in days}
               or m[1].casefold() in words
               for m in _IN_MONTH.finditer(_DAY.sub("", said or "")))


def _settle_wish(p, by_number):
    """A wish keeps what was said about it only with what shows it: an
    outcome other than "open" needs a quote, and a date is one of the
    quotes' dates. Otherwise the person's sentence stands alone."""
    if not p["said"] or (p["became"] != "open" and not p["shown"]) \
            or not _dates_fit(p["said"], _quotes(p), by_number):
        p["said"], p["became"], p["shown"] = None, None, []
    return p


def _name(value, times):
    """What the person calls the thing that came back: words that stand in
    one of the quotes *times* (a leading article aside), else None."""
    name = _said(value)
    bare = re.sub(r"^(the|a|an|my)\s+", "", name or "", flags=re.I)
    if not bare or len(bare) > 80 or not any(re.search(
            rf"(?<!\w){re.escape(bare)}(?!\w)", q["words"], re.I)
            for q in times if q):
        return None
    return name


def draft_from(answer, entries):
    """The passages and the question of a writer's *answer* whose quotes
    all stand in *entries*. A wish keeps its place without what was said
    about it when one of the quotes that showed it is not there."""
    by_number = {e.number: e for e in entries}
    passages = []
    for raw in _list(answer.get("wanted"))[:MAX_WANTED]:
        wish = quote_of(raw.get("wish"), by_number) \
            if isinstance(raw, dict) else None
        if wish is None or any(
                p["lead"]["words"] == wish["words"] for p in passages):
            continue
        asked = _list(raw.get("shown_by"))[:3]
        shown = [quote_of(q, by_number, after=wish["number"] - 1)
                 for q in asked]
        proven = all(q is not None for q in shown)
        became = raw.get("became")
        passages.append(_settle_wish({
            "id": f"w{len(passages) + 1}", "part": "wanted", "lead": wish,
            "shown": shown if proven else [],
            "said": _said(raw.get("said")) if proven else None,
            "became": (became if isinstance(became, str)
                       and became in BECAME else None),
        }, by_number))
    days = []
    for raw in _list(answer.get("unnoticed")):
        if not isinstance(raw, dict) or len(days) == MAX_UNNOTICED:
            continue
        wish = quote_of(raw.get("wish"), by_number)
        day = quote_of(raw.get("day"), by_number,
                       after=wish["number"]) if wish else None
        said = _said(raw.get("said"))
        if day and said and _dates_fit(said, [wish, day], by_number):
            days.append({"id": f"n{len(days) + 1}", "part": "unnoticed",
                         "lead": wish, "shown": [day], "said": said})
    passages += days
    raw = answer.get("returning")
    if isinstance(raw, dict):
        times = [quote_of(q, by_number) for q in _list(raw.get("times"))[:4]]
        name = _name(raw.get("name"), times)
        months = {by_number[q["number"]].when.month for q in times if q}
        if name and all(times) and len(months) >= MIN_RETURNS \
                and _dates_fit(_said(raw.get("said")), times, by_number):
            passages.append({
                "id": "r1", "part": "returning", "name": name,
                "lead": None, "said": _said(raw.get("said")),
                "shown": sorted(times, key=lambda q: q["number"])})
    question, raw = None, answer.get("question")
    if isinstance(raw, dict) and _said(raw.get("text")):
        rests_on = _rests_on(raw.get("rests_on"), by_number)
        if rests_on:
            question = _question(_said(raw["text"]), rests_on, entries)
    return {"passages": passages, "question": question}


def only_from(draft, entries):
    """*draft* without the passages of which a quote no longer stands in
    *entries*, and without a question that rests on another entry, or on
    none."""
    by_node = {e.node_id: e for e in entries}
    question = draft["question"]
    if not question_holds(question, {
            n: e.whole for n, e in by_node.items()}):
        question = None
    return {"passages": [
        p for p in draft["passages"]
        if all(_still_quoted(q, by_node) for q in _quotes(p))],
        "question": question}


def draft_for_reader(draft, entries):
    """The draft as the second reader gets it."""
    when = {e.number: f"{e.when.day} {e.when:%B}" for e in entries}

    def quote(q):
        return {"entry": q["number"], "date": when[q["number"]],
                "words": q["words"]}
    out = {"wanted": [], "unnoticed": [], "returning": None,
           "question": None}
    for p in draft["passages"]:
        if p["part"] == "wanted":
            if p["said"]:
                out["wanted"].append({
                    "id": p["id"], "wish": quote(p["lead"]),
                    "became": p["became"], "said": p["said"],
                    "shown_by": [quote(q) for q in p["shown"]]})
        elif p["part"] == "unnoticed":
            out["unnoticed"].append({
                "id": p["id"], "wish": quote(p["lead"]),
                "day": quote(p["shown"][0]), "said": p["said"]})
        else:
            out["returning"] = {
                "id": p["id"], "name": p["name"],
                "times": [quote(q) for q in p["shown"]], "said": p["said"]}
    if draft["question"]:
        out["question"] = {"id": "q1", "said": draft["question"]["text"]}
    return json.dumps(out, ensure_ascii=False, indent=1)


def reads_the_writer(answer):
    """Whether an answer has any of the parts the writer was asked for."""
    return any(part in answer for part in PARTS)


def answers_for(draft):
    """The test of a second reading of *draft*: ``texts`` is a list, and it
    names at least MIN_ANSWERED of the passages of which something is
    said."""
    asked = {p["id"] for p in draft["passages"] if p["said"]}

    def test(verdict):
        named = {v["id"] for v in _list(verdict.get("texts"))
                 if isinstance(v, dict) and isinstance(v.get("id"), str)}
        return len(asked & named) >= MIN_ANSWERED * len(asked)
    return test


def after_second_reader(draft, verdict, entries, year):
    """The *draft* of *year* with what the second reader took out taken
    out. It is the one who checks that a passage says only what stands in
    its own quotes, so what it does not answer for does not stay: a day it says nothing
    about, or does not clearly keep, goes; a wish it says nothing about
    keeps the person's sentence alone; "what kept coming back" goes. A
    sentence it changed can only get shorter (it is told to cut, not to
    write); of a longer one the first form would hold what it objected to,
    so none stays."""
    judged, texts = ({
        v["id"]: v for v in _list(verdict.get(part))
        if isinstance(v, dict) and isinstance(v.get("id"), str)}
        for part in ("unnoticed", "texts"))
    by_number = {e.number: e for e in entries}
    kept = []
    for p in draft["passages"]:
        if p["part"] == "unnoticed":
            v = judged.get(p["id"]) or {}
            if not (v.get("keep") is True and v.get("already_said") is None
                    and v.get("true") is not False
                    and v.get("matters") is not False):
                continue
        new = texts.get(p["id"]) or {}
        p["said"] = _shorter(p["said"], new.get("said"))
        if p["part"] == "wanted":
            if isinstance(new.get("became"), str) \
                    and new["became"] in BECAME:
                p["became"] = new["became"]
            _settle_wish(p, by_number)
        elif not p["said"] or not _dates_fit(
                p["said"], _quotes(p), by_number):
            continue
        kept.append(p)
    question, new = draft["question"], texts.get("q1") or {}
    if question:
        # The second reader says once more which entries it speaks of, and
        # that it holds no quote, no name and nothing told by one entry
        # alone; a question of which it does not say all of this goes.
        text = _shorter(question["text"], new.get("said")) if all(
            new.get(k) is False for k in ("quotes", "names", "tells")
        ) else None
        rests_on = _rests_on(new.get("rests_on"),
                             by_number)
        question = _question(text, {*question["rests_on"], *rests_on},
                             entries) if text and rests_on else None
        if question and not fit_to_stay(question, year, entries):
            question = None
    return {"passages": kept, "question": question}


# How much longer a corrected sentence may be than the first one.
CORRECTION_MARGIN = 1.25


def _shorter(before, after):
    after = _said(after)
    if after is None or before is None:
        return None
    return after if len(after) <= len(before) * CORRECTION_MARGIN else None


# ── The person's corrections go on ──────────────────────────────────────

def _quotes(p):
    return ([p["lead"]] if p.get("lead") else []) + p["shown"]


def _nodes(p):
    return {q["node"] for q in _quotes(p)}


def same_passage(a, b):
    """Whether two passages say something about the same thing: the same
    part, and the same wish (one sentence within the other), the same day,
    or two shared entries of what returns."""
    if a["part"] != b["part"]:
        return False
    if a.get("forgotten") or b.get("forgotten"):
        # Of a passage whose entry is gone for good only the wish can be
        # told apart, if that is left.
        if a["part"] != "wanted" or not (a["lead"] and b["lead"]):
            return False
    if a["part"] == "wanted":
        x, y = a["lead"], b["lead"]
        return x["node"] == y["node"] and (
            x["words"] in y["words"] or y["words"] in x["words"])
    if a["part"] == "unnoticed":
        return a["shown"][0]["node"] == b["shown"][0]["node"]
    return (a["name"].casefold() == b["name"].casefold()
            or len(_nodes(a) & _nodes(b)) >= 2)


def corrected(passages):
    """The passages of an earlier year the person changed or took out."""
    return [p for p in passages if p.get("own") or p.get("out")]


def corrections_note(kept, is_alive):
    """What the writer is told about them, so it does not write about the
    same things again. A passage whose entries may no longer be read
    (*is_alive*) is not named."""
    lines = []
    for p in kept:
        if not is_alive(p):
            continue
        quotes = " / ".join(f"\"{q['words']}\"" for q in (
            [p["lead"]] if p["lead"] else []) + p["shown"])
        if p.get("out"):
            lines.append(f"- {quotes}: they took out what was said about "
                         "this. Write nothing about it.")
        else:
            lines.append(f"- {quotes}: they wrote how it was: "
                         f"\"{p['own']['text']}\" This stays as it is; do "
                         "not write a passage about it again, and "
                         "contradict it nowhere.")
    if not lines:
        return ""
    return ("The person corrected an earlier look at this year. They are "
            "right:\n" + "\n".join(lines) + "\n\n")


PARTS = ("wanted", "unnoticed", "returning")


def _in_order(passages):
    return sorted(passages, key=lambda p: (PARTS.index(p["part"]), next(
        (q.get("number") or 0 for q in _quotes(p)), 0)))


def _same_quote(a, b):
    return a["node"] == b["node"] and (
        a["words"] in b["words"] or b["words"] in a["words"])


def without_taken_out(new, kept):
    """*new* without what the person took out of an earlier version, in
    whichever part it stands now: a sentence that showed something there
    shows nothing here, and what was said with it goes. The wish stays."""
    gone = [q for k in kept if k.get("out") for q in k["shown"]]
    out = []
    for p in new:
        if any(_same_quote(q, g) for q in p["shown"] for g in gone):
            if p["part"] != "wanted":
                continue
            p = {**p, "said": None, "became": None, "shown": []}
        out.append(p)
    return out


def assemble(new, kept):
    """The passages of the new year with the person's own in their place:
    of two about the same thing the person's stays. Ids are new, in
    order."""
    passages = [p for p in without_taken_out(new, kept)
                if not any(same_passage(p, k) for k in kept)]
    passages = _in_order(passages + [dict(k) for k in kept])
    letter, count = {"wanted": "w", "unnoticed": "n", "returning": "r"}, {}
    for p in passages:
        k = letter[p["part"]]
        count[k] = count.get(k, 0) + 1
        p["id"] = f"{k}{count[k]}"
    return passages


def carried_over(passages, p):
    """*passages* of the newest version with *p*, a passage the person
    just corrected in an earlier one, in the place of what is said there
    about the same thing. The other passages keep their ids: somebody may
    be writing about one of them."""
    same = [x for x in passages if same_passage(x, p)]
    if not corrected([p]):     # taken back: Loore's words, or put back
        return [{**x, "own": None, "out": None} if x in same else x
                for x in passages]
    rest = [x for x in passages if x not in same]
    letter = p["id"][0]
    number = 1 + max([int(x["id"][1:]) for x in rest
                      if x["id"][0] == letter], default=0)
    return _in_order(without_taken_out(rest, [p]) + [
        {**p, "id": same[0]["id"] if same else f"{letter}{number}"}])


# ── The whole making ────────────────────────────────────────────────────

SELECTION_NOTE = (
    "You see a choice of the entries, not all of them: the numbers have "
    "gaps. Never write that something was not mentioned again or never "
    "happened; write what the last entry you see says. \"[...]\" stands "
    "where a part of an entry was left out; it is never part of a quote."
    "\n\n")


def write_year(making, entries, earlier=(), whole_now=None):
    """The year of *entries* as {"passages", "question", "left_out"}, with
    the corrections of *earlier* (the passages of the version before).
    *whole_now* gives, for stored passages, the test whether all their
    quotes may be read at the moment it is called (year_page.whole_now)."""
    entries, left_out = within_limits(entries)
    making.on_step("reading")
    chosen, note = entries, ""
    if sum(map(making.size, entries)) > DIRECT_TOKENS:
        chosen, note = choose(making, entries), SELECTION_NOTE
    kept = corrected(earlier)
    sent = []

    def ask(task, answers):
        """The chat model's answer about the chosen entries as they are
        now; ``sent`` holds what the request carried."""
        def build():
            sent[:] = making.now(chosen)
            text = task() if len(sent) > 1 else None
            return None if text is None else messages_for(
                sent, making.period(), text, making.provider)
        return making.ask(making.chat, build, answers)
    making.on_step("writing")
    answer = ask(lambda: prompt_text(
        "year_write", next_year=making.year + 1, selection_note=note,
        corrections=corrections_note(kept, whole_now(kept)) if kept else ""),
        reads_the_writer)
    if answer is None:
        raise YearFailed("nothing_found")
    draft = draft_from(answer, sent)
    stays = any(not p.get("out") for p in kept)
    if not draft["passages"] and not stays:
        raise YearFailed("nothing_found")
    if draft["passages"]:
        making.on_step("checking")

        def check():
            draft.update(only_from(draft, sent))
            return prompt_text("year_check", draft=draft_for_reader(
                draft, sent)) if draft["passages"] else None
        verdict = ask(check, lambda v: answers_for(draft)(v))
        draft = after_second_reader(draft, verdict or {}, sent,
                                    making.year)
        draft = only_from(draft, making.now(chosen))
        if not draft["passages"] and not stays:
            raise YearFailed("nothing_found")
    return {"v": 1, "passages": assemble(draft["passages"], kept),
            "question": draft["question"], "left_out": left_out,
            "in_part": bool(note),
            "made_at": datetime.utcnow().isoformat()}
