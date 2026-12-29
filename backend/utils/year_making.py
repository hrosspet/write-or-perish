"""Making somebody's year (YEAR_V1, A.232; docs/YOUR-YEAR.md): the requests.
What code keeps of their answers is utils/year_text.

One making, started by the person or by Loore (utils/year_ahead):

1. ``collect`` their own entries of the year (utils/year_entries).
2. Up to DIRECT_TOKENS of them go to their chat model whole. A longer year
   the same model reads in windows, and then the entries that were found in
   them (utils/year_windows).
3. The chat model writes the text (prompts/year_write.txt; its length and
   everything about how it is written stand there and nowhere else).
4. Code looks every quote up in its entry, and every entry a sentence says
   it was written from.
5. The chat model reads the text again as a second reader
   (prompts/year_check.txt), with what code found: is each piece carried by
   its entries, and can the rest be read without it? It repairs a piece or
   takes it out. Code looks everything up again; what is still wrong goes.
6. ``year_text.assemble`` puts the person's corrections of the version
   before into the new one: their own words about a section stay, what they
   took out stays out, also of the other sections.

A second reading that does not answer for the text is asked for again
once; then the run ends with a sentence and nothing is saved, and so it
does when nothing is left of the text. The version before stays.

The person's model and provider are never switched: no key for it, or no
chat model of its provider, ends the run with a sentence. The two requests
of 3 and 5 begin with the same bytes, so the second reads the entries from
the prompt cache.

What a request carries is put together right before that request, from the
entries as they are at that moment (``Making.now``): one deleted, set to
None or withheld a second ago is in no later request, and neither is a
sentence written from it, or a correction of one. Every request goes out on
the chat key, never on the training key, whatever the entries are set to.
"""
import json
import logging
import os
import re
from datetime import datetime
from itertools import zip_longest

from backend.utils import year_entries as ye
from backend.utils import year_text as yt

logger = logging.getLogger(__name__)

REQUEST_TYPE = "year_review"

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# Tokens of entries the chat model reads itself, as that model counts
# them (Making.size: Loore's estimate by the ratio of its tokenizer). It
# bounds what one making costs (a test in test_your_year.py does the sum).
DIRECT_TOKENS = 120_000
# All that one making reads, counted the same way: about three million
# tokens and what the estimate may be too high. Above it the longest
# imported texts are left out, and the page says so.
MAX_TOKENS = 3_500_000
# The words by which code finds the entries that touch a wish: at most
# this many of one topic's, each at least three characters long.
MAX_ABOUT = 16

# For the estimate of a making's cost (estimate): what the prompts add to
# the entries in each of the two requests (measured, with the text the
# second reader gets), what the writer and the second reader write together
# (the one real run, of an earlier form of the text: 8,447 tokens), what the
# notes add to each of the two in a long year (240 of them), what one
# window's notes hold and what the joining request reads of them (guesses).
PROMPT_TOKENS, ANSWER_TOKENS, NOTES_TOKENS = 6_000, 8_500, 15_000
WINDOW_ANSWER_TOKENS, JOIN_READS = 5_000, 0.6


class YearFailed(Exception):
    """The run stops; *code* is one of year_page.FAILURES. *account*: the
    provider refuses every request of Loore's account (no credit, a wrong
    key), so the next person's making would fail too."""

    def __init__(self, code, account=False):
        super().__init__(code)
        self.code = code
        self.account = account


# ── Models and requests ─────────────────────────────────────────────────

def model_for(user):
    """The person's chat model, with a key for it."""
    from flask import current_app
    from backend.tasks.intentions import model_for_user
    from backend.utils.api_keys import get_api_keys_for_usage
    try:
        chat = model_for_user(user)
    except RuntimeError:
        raise YearFailed("no_model")
    if not get_api_keys_for_usage(current_app.config, "chat").get(
            provider_of(chat)):
        raise YearFailed("no_model")
    return chat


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


def tokens_of(user, year, model_id):
    """About how many tokens *model_id* counts in *year*, from the counts
    stored with the entries: none is opened."""
    from sqlalchemy import func
    from backend.models import Node
    return sum(_in_model_tokens(units or 0, origin, model_id)
               for origin, units in ye.own_entries(user, year).with_entities(
                   Node.origin, func.sum(Node.token_count)).group_by(
                       Node.origin))


def is_long(user, year, model_id):
    """Whether *year* will be read in windows, as far as one can tell
    before it is opened."""
    return tokens_of(user, year, model_id) > DIRECT_TOKENS


def estimate(user, year):
    """About what one making of *year* costs: {"tokens" of the year as the
    chat model counts them, "ahead" and "button": microdollars, made in
    advance and made on the button}."""
    from backend.utils.cost import calculate_llm_cost_microdollars as cost
    from backend.utils.year_windows import WINDOW_TOKENS
    chat = model_for(user)
    whole = min(tokens_of(user, year, chat), MAX_TOKENS)
    read = min(whole, DIRECT_TOKENS)
    prompt = PROMPT_TOKENS + (NOTES_TOKENS if whole > DIRECT_TOKENS else 0)
    if provider_of(chat) == "anthropic":
        first, second = {"cache_write_tokens": read}, {
            "cache_read_tokens": read}
    else:
        first, second = {}, {"cached_input_tokens": read}
        prompt += read
    ahead = button = (cost(chat, prompt, ANSWER_TOKENS, **first)
                      + cost(chat, prompt, 0, **second))
    if whole > DIRECT_TOKENS:
        parts = -(-whole // WINDOW_TOKENS)
        join = cost(chat, int(
            parts * WINDOW_ANSWER_TOKENS * JOIN_READS) + PROMPT_TOKENS,
            WINDOW_ANSWER_TOKENS)
        ahead, button = (total + join + parts * cost(
            chat, whole // parts + PROMPT_TOKENS, WINDOW_ANSWER_TOKENS,
            batch=batch) for total, batch in ((ahead, True),
                                              (button, False)))
    return {"tokens": whole, "ahead": ahead, "button": button}


def prompt_text(name, **values):
    """backend/prompts/<name>.txt with its {places} filled in one pass (a
    filled-in text is never searched for another place)."""
    path = os.path.join(os.path.dirname(__file__), "..", "prompts",
                        f"{name}.txt")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return re.sub(r"\{(" + "|".join(map(re.escape, values)) + r")\}",
                  lambda m: str(values[m.group(1)]), text) if values else text


def messages_for(entries, reader, task, provider):
    """The *reader*'s prompt, the entries, then the task. Everything before
    the task is the same for two requests about the same entries."""
    block = {"type": "text", "text": (
        "<entries>\n" + ye.render_entries(entries) + "\n</entries>")}
    if provider == "anthropic":
        block["cache_control"] = {"type": "ephemeral"}
    return [
        {"role": "system", "content": [{"type": "text", "text": reader}]},
        {"role": "user", "content": [
            block, {"type": "text", "text": task.strip()}]},
    ]


def _call_model(model_id, messages, api_keys, user_id, **options):
    """The one request (stubbed in tests)."""
    from backend.llm_providers import LLMProvider
    return LLMProvider.get_completion(
        model_id, messages, api_keys, user_id=user_id, **options)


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
    """One run: its model, its requests and their cost rows."""

    def __init__(self, user, year, on_step=None, may_go_on=None,
                 cost_ref=None):
        """*cost_ref*: what its cost rows name (spend.ahead_ref for a
        making in advance)."""
        from flask import current_app
        self.app = current_app._get_current_object()
        self.user_id = user.id
        self.cost_ref = cost_ref or f"year:{year}"
        self.year = year
        self.chat = model_for(user)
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

    def last_month(self):
        """"October": the month of the last entry that may be read."""
        ends = ye.reach(self.user(), self.year)
        return f"{ends[1]:%B}" if ends else "December"

    def reader(self):
        """The prompt every request about the year begins with."""
        return prompt_text("year_reader", period=self.period(),
                           clock=ye.clock_text(self.user())).strip()

    def ask(self, build, read, once=False):
        """What *read* makes of the chat model's answer to the messages
        *build* gives, asked a second time when that is None: no answer to
        this question. *build* is called right before each request and
        reads the entries as they are then; None from it: nothing is left
        to ask about. *once*: no later request begins with the same
        text."""
        from backend.llm_providers import is_refused
        for _attempt in range(2):
            self.may_go_on()
            messages = build()
            if messages is None:
                return None
            resp = self._request(messages, once)
            if is_refused(resp):
                raise YearFailed("declined")
            found = read(resp.get("content"))
            if found is not None:
                return found
        raise YearFailed("no_answer")

    def _request(self, messages, once):
        from backend.llm_providers import note_account_failure
        from backend.utils import soft_limit
        from backend.utils.api_keys import get_api_keys_for_usage
        from backend.utils.error_privacy import describe_exception
        # Always the chat key: the training key is for text licensed for
        # training, and this carries a whole year.
        keys = get_api_keys_for_usage(self.app.config, "chat")
        try:
            resp = _call_model(self.chat, messages, keys, self.user_id,
                               **({"one_shot": True} if once else {}))
        except Exception as e:  # noqa: BLE001 - the page says it stopped
            soft_limit.reraise(e)
            account = note_account_failure(e, self.provider,
                                           model=self.chat)
            logger.warning("Year of user %s: a request to %s failed: %s",
                           self.user_id, self.chat, describe_exception(e))
            raise YearFailed("model", account=account is not None)
        self._log_cost(resp)
        return resp

    def _log_cost(self, resp):
        from backend.extensions import db
        from backend.models import APICostLog
        from backend.utils.cost import llm_cost_log_fields
        db.session.add(APICostLog(
            user_id=self.user_id, model_id=self.chat,
            request_type=REQUEST_TYPE, request_ref=self.cost_ref,
            **llm_cost_log_fields(self.chat, resp)))
        db.session.commit()


# ── What is read ────────────────────────────────────────────────────────

def within_limits(making, entries):
    """(entries, whether something was left out): no single text over
    MAX_ENTRY_TOKENS (cut by ``collect``), and all of them within
    MAX_TOKENS, the longest imported ones given up first."""
    cut = any(e.text.endswith(ye.CUT) for e in entries)
    over = sum(map(making.size, entries)) - MAX_TOKENS
    if over <= 0:
        return entries, cut
    gone = set()
    for e in sorted(entries, key=lambda e: (e.origin is None, -e.tokens)):
        if over <= 0:
            break
        gone.add(e.number)
        over -= making.size(e)
    return [e for e in entries if e.number not in gone], True


def about_words(value):
    """The words of a model's "about" that a search can use."""
    return [w.strip() for w in yt.as_list(value)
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


# ── The whole making ────────────────────────────────────────────────────

def preferences_of(user_id):
    """What the person asked of Loore about how it speaks to them (their
    AI preferences, while AI may read them); "" when nothing."""
    from backend.models import UserArtifact
    from backend.utils.privacy import AI_ALLOWED
    row = UserArtifact.latest_for(user_id, "ai_preferences")
    return (row.get_content() or "").strip() \
        if row is not None and row.ai_usage in AI_ALLOWED else ""


def write_year(making, entries, left_out=False, earlier=(), whole_now=None,
               choose=None):
    """The year of *entries* as {"sections", "question", "no_question",
    "left_out", "in_part"}, with the corrections of *earlier* (the sections
    of the version before). *whole_now* gives, for stored sections, the
    test whether everything they were written from may be read at the
    moment it is called (year_page.whole_now). *choose*: of a long year,
    what gives the entries to write from and the notes about the others
    (year_windows.LongYear.choose)."""
    making.on_step("reading")
    chosen, notes = choose() if choose else (entries, None)
    kept = yt.corrected(earlier)
    known = {}

    def look():
        """The chosen entries as they are now, and what a request says
        beside them. ``known`` holds all entries the text may name: of a
        long year also those it reads the notes of."""
        sent = making.now(chosen)
        told, noted = notes(sent) if notes else ("", {})
        known.clear()
        known.update(noted)
        known.update((e.number, e) for e in sent)
        return sent, told + (yt.corrections_note(
            kept, whole_now(kept)) if kept else "")

    def ask(task, read):
        def build():
            sent, beside = look()
            text = task(beside) if len(sent) > 1 else None
            return None if text is None else messages_for(
                sent, making.reader(), text, making.provider)
        return making.ask(build, read)
    making.on_step("writing")
    asked_for = preferences_of(making.user_id)
    written = ask(lambda beside: prompt_text(
        "year_write", year=making.year, next_year=making.year + 1,
        period=making.period(), last_month=making.last_month(),
        beside=beside, preferences=asked_for or "(Nothing.)"), yt.read_text)
    if written is None:
        raise YearFailed("nothing_found")
    draft = yt.draft_from(written, known)
    making.on_step("checking")

    def check(beside):
        draft.update(yt.only_from(draft, known))
        return prompt_text("year_check", beside=beside,
                           draft=yt.draft_for_reader(draft, known)) \
            if draft["sections"] else None

    def answered(content):
        verdict = json_in(content)
        return verdict if verdict and yt.answers_for(draft, verdict) \
            else None
    verdict = ask(check, answered)
    draft = yt.after_second_reader(draft, verdict or {}, known, making.year)
    look()
    draft = yt.only_from(draft, known)
    if not any(s["kind"] == "topic" for s in draft["sections"]) \
            and not any(s.get("own") for s in kept):
        raise YearFailed("nothing_found")
    return {"v": 1, "question": draft["question"],
            "sections": yt.assemble(
                yt.to_store(draft["sections"], known), earlier),
            # They asked Loore not to end with a question: in an entry the
            # writer names, or in their AI preferences.
            "no_question": draft["no_question"] is not None
            and bool(asked_for or draft["no_question"]),
            "left_out": left_out, "in_part": bool(notes),
            "made_at": datetime.utcnow().isoformat()}
