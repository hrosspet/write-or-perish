"""Making somebody's year (YEAR_V1, A.232; docs/YOUR-YEAR.md): the requests
and what code keeps of their answers.

One making, started by the person only:

1. ``collect`` their own entries of the year (utils/year_entries).
2. Up to DIRECT_TOKENS of them go to their chat model whole. More: the
   small model of the same provider (the profile's version model,
   PROFILE_VERSION_MODEL_<PROVIDER>) reads all of them in windows, twice:
   for what the person wished for, then, with that list, for the entries
   that bear on it. The chat model reads the chosen entries.
3. The chat model writes the year (prompts/year_write.txt).
4. ``draft_from`` keeps what code can prove: every quote stands word for
   word in the entry it names, and a day comes after its wish. A passage
   whose quote is not there goes, with what was said about it.
5. The chat model reads that draft again as a second reader
   (prompts/year_check.txt): each "unnoticed" day is kept only when the
   person has not said it themselves and it matters; every sentence loses
   what its quotes don't carry.
6. ``assemble`` puts the person's corrections of the year before into the
   new one: their version of a passage stays, what they took out stays
   out.

The person's model and provider are never switched: no key for it, or no
chat model of its provider, ends the run with a sentence. The two requests
of 3 and 5 begin with the same bytes, so the second reads the entries from
the prompt cache.
"""
import json
import logging
import os
import re
from datetime import datetime

from backend.utils import year_entries as ye

logger = logging.getLogger(__name__)

REQUEST_TYPE = "year_review"

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# Tokens of entries (Loore's estimate) the chat model reads itself. At
# Opus 5.5 prices the two requests then cost about 0.45 USD at most.
DIRECT_TOKENS = 40_000
# One window of the small model: below Haiku 5.5's 100,000-token price
# tier also where a text counts nearly twice the estimate.
WINDOW_TOKENS = 50_000
# All that one making reads. Above it the longest imported texts are left
# out, and the page says so.
MAX_TOKENS = 1_500_000
# One entry's share of a request; the rest of it is not read.
MAX_ENTRY_TOKENS = 20_000
# Requests to the small model at the same time.
SMALL_AT_ONCE = 3
MAX_WISHES_PER_WINDOW = 12
MAX_WISHES = 40
MAX_DAYS_PER_WINDOW = 40
MAX_WANTED, MAX_UNNOTICED = 7, 3

BECAME = ("happened", "changed", "let_go", "open")
CUT = "\n[the rest of this entry is not shown]"


class YearFailed(Exception):
    """The run stops; *code* is one of year_page.FAILURES."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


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

    def __init__(self, user, year, on_step=None, may_go_on=None):
        from flask import current_app
        self.app = current_app._get_current_object()
        self.user_id = user.id
        self.year = year
        self.chat, self.small = models_for(user)
        self.provider = provider_of(self.chat)
        self.on_step = on_step or (lambda step: None)
        self.may_go_on = may_go_on or (lambda: None)

    def still(self, entries):
        """*entries* without those deleted or closed to AI since they were
        collected: asked before every round of requests, so an entry set
        to None while the run goes on is in no later one."""
        from backend.models import Node, User
        from backend.extensions import db
        user = db.session.get(User, self.user_id)
        alive = {r.id for r in ye.own_entries(user, self.year)
                 .with_entities(Node.id)}
        return [e for e in entries if e.node_id in alive]

    def ask(self, model_id, messages):
        """The JSON object *model_id* answers, asked a second time when
        the first answer is none."""
        from backend.llm_providers import is_refused
        for _attempt in range(2):
            self.may_go_on()
            resp = self._request(model_id, messages)
            if is_refused(resp):
                raise YearFailed("declined")
            found = json_in(resp.get("content"))
            if found is not None:
                return found
        raise YearFailed("no_answer")

    def _request(self, model_id, messages):
        from backend.llm_providers import note_account_failure
        from backend.utils import soft_limit
        from backend.utils.api_keys import get_api_keys_for_usage
        from backend.utils.error_privacy import describe_exception
        keys = get_api_keys_for_usage(self.app.config, "chat")
        try:
            resp = _call_model(model_id, messages, keys, self.user_id)
        except Exception as e:  # noqa: BLE001 - the page says it stopped
            soft_limit.reraise(e)
            note_account_failure(e, self.provider, model=model_id)
            logger.warning("Year of user %s: a request to %s failed: %s",
                           self.user_id, model_id, describe_exception(e))
            raise YearFailed("model")
        self._log_cost(model_id, resp)
        return resp

    def _log_cost(self, model_id, resp):
        from backend.extensions import db
        from backend.models import APICostLog
        from backend.utils.cost import llm_cost_log_fields
        db.session.add(APICostLog(
            user_id=self.user_id, model_id=model_id,
            request_type=REQUEST_TYPE,
            **llm_cost_log_fields(model_id, resp)))
        db.session.commit()

    def ask_small(self, tasks):
        """The small model's answers to *tasks* (lists of messages), a few
        at a time, in order."""
        from concurrent.futures import ThreadPoolExecutor
        from backend.extensions import db

        def one(messages):
            with self.app.app_context():
                try:
                    return self.ask(self.small, messages)
                finally:
                    db.session.remove()
        if len(tasks) == 1:
            return [self.ask(self.small, tasks[0])]
        with ThreadPoolExecutor(SMALL_AT_ONCE,
                                thread_name_prefix="year") as pool:
            return list(pool.map(one, tasks))


# ── What is read ────────────────────────────────────────────────────────

def within_limits(entries):
    """(entries, whether something was left out): no single text over
    MAX_ENTRY_TOKENS, and all of them within MAX_TOKENS, the longest
    imported ones given up first."""
    cut = False
    for e in entries:
        if e.tokens > MAX_ENTRY_TOKENS:
            keep = int(len(e.text) * MAX_ENTRY_TOKENS / e.tokens)
            e.text, e.tokens, cut = (
                e.text[:keep].rstrip() + CUT, MAX_ENTRY_TOKENS, True)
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


def _numbers(value, by_number):
    out = []
    for n in _list(value):
        try:
            if int(n) in by_number:
                out.append(int(n))
        except (TypeError, ValueError):
            pass
    return out


def choose(making, entries, period):
    """The entries the chat model reads out of a year over DIRECT_TOKENS:
    chosen by the small model in two readings (year_find_wishes, then
    year_find_days with the wishes of the whole year)."""
    by_number = {e.number: e for e in entries}

    def tasks(name, **values):
        parts = [p for p in map(making.still, windows(entries)) if p]
        return [messages_for(part, period, prompt_text(
            name, part=i + 1, parts=len(parts), **values),
            making.provider) for i, part in enumerate(parts)]
    wishes, returning = [], []
    for answer in making.ask_small(tasks(
            "year_find_wishes", max_wishes=MAX_WISHES_PER_WINDOW)):
        for raw in _list(answer.get("wishes")):
            q = quote_of(raw, by_number)
            if q and all(q["words"] != w["words"] for w in wishes):
                wishes.append(q)
        for raw in _list(answer.get("returning")):
            if isinstance(raw, dict):
                returning.append(_numbers(raw.get("entries"), by_number))
    wishes = sorted(wishes, key=lambda q: q["number"])[:MAX_WISHES]
    days = []
    if wishes:
        listed = "\n".join(
            f"{i + 1}. \"{w['words']}\" "
            f"({by_number[w['number']].when:%B %Y})"
            for i, w in enumerate(wishes))
        for answer in making.ask_small(tasks(
                "year_find_days", wishes=listed,
                max_days=MAX_DAYS_PER_WINDOW)):
            days.append([n for raw in _list(answer.get("days"))
                         if isinstance(raw, dict)
                         for n in _numbers([raw.get("entry")], by_number)])
    # By turns, so that every part of the year is there when it gets
    # tight: the wishes, each window's most telling day, what returns.
    order = [w["number"] for w in wishes]
    for i in range(max(map(len, days), default=0)):
        order += [d[i] for d in days if i < len(d)]
    for numbers in returning:
        order += numbers[:2] + numbers[-2:]
    chosen, room = set(), DIRECT_TOKENS
    for n in order:
        if n not in chosen and by_number[n].tokens <= room:
            chosen.add(n)
            room -= by_number[n].tokens
    return making.still([e for e in entries if e.number in chosen])


# ── The writer's answer, as far as code can prove it ────────────────────

def _said(value):
    text = " ".join(value.split()) if isinstance(value, str) else ""
    return text[:600].replace("\u2014", ",") or None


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
        passages.append({
            "id": f"w{len(passages) + 1}", "part": "wanted", "lead": wish,
            "shown": shown if proven else [],
            "said": _said(raw.get("said")) if proven else None,
            "became": (became if proven and became in BECAME else None),
        })
    days = []
    for raw in _list(answer.get("unnoticed")):
        if not isinstance(raw, dict) or len(days) == MAX_UNNOTICED:
            continue
        wish = quote_of(raw.get("wish"), by_number)
        day = quote_of(raw.get("day"), by_number,
                       after=wish["number"]) if wish else None
        said = _said(raw.get("said"))
        if day and said:
            days.append({"id": f"n{len(days) + 1}", "part": "unnoticed",
                         "lead": wish, "shown": [day], "said": said})
    passages += days
    raw = answer.get("returning")
    if isinstance(raw, dict):
        times = [quote_of(q, by_number) for q in _list(raw.get("times"))[:4]]
        name = _said(raw.get("name"))
        if name and len(times) >= 2 and all(times) \
                and len({q["number"] for q in times}) == len(times):
            passages.append({
                "id": "r1", "part": "returning", "name": name[:80],
                "lead": None, "said": _said(raw.get("said")),
                "shown": sorted(times, key=lambda q: q["number"])})
    question, raw = None, answer.get("question")
    if isinstance(raw, dict) and _said(raw.get("text")):
        question = {"text": _said(raw.get("text")), "rests_on": [
            by_number[n].node_id
            for n in _numbers(raw.get("rests_on"), by_number)]}
    return {"passages": passages, "question": question}


def only_from(draft, entries):
    """*draft* without the passages that quote an entry not in
    *entries*."""
    ids = {e.node_id for e in entries}
    question = draft["question"]
    if question and not set(question["rests_on"]) <= ids:
        question = None
    return {"passages": [p for p in draft["passages"] if _nodes(p) <= ids],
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


def after_second_reader(draft, verdict):
    """*draft* with what the second reader took out taken out. A day it
    says nothing about, or does not clearly keep, goes. A sentence it
    changed can only get shorter or stay (it is told to cut, not to
    write): one longer than before keeps its first form out."""
    judged = {v.get("id"): v for v in _list(verdict.get("unnoticed"))
              if isinstance(v, dict)}
    texts = {v.get("id"): v for v in _list(verdict.get("texts"))
             if isinstance(v, dict)}
    kept = []
    for p in draft["passages"]:
        if p["part"] == "unnoticed":
            v = judged.get(p["id"]) or {}
            if not (v.get("keep") is True and v.get("already_said") is None
                    and v.get("true") is not False
                    and v.get("matters") is not False):
                continue
        new = texts.get(p["id"])
        if new is not None:
            p["said"] = _shorter(p["said"], new.get("said"))
            if p["part"] == "wanted" and new.get("became") in BECAME:
                p["became"] = new["became"]
        if p["part"] == "unnoticed" and not p["said"]:
            continue
        if p["part"] == "wanted" and not p["said"]:
            p["became"], p["shown"] = None, []
        kept.append(p)
    question = draft["question"]
    if question and "q1" in texts:
        text = _shorter(question["text"], texts["q1"].get("said"))
        question = {**question, "text": text} if text else None
    return {"passages": kept, "question": question}


# How much longer a corrected sentence may be than the first one.
CORRECTION_MARGIN = 1.25


def _shorter(before, after):
    after = _said(after)
    if after is None or before is None:
        return None
    return after if len(after) <= len(before) * CORRECTION_MARGIN else before


# ── The person's corrections go on ──────────────────────────────────────

def _nodes(p):
    return {q["node"] for q in ([p["lead"]] if p.get("lead") else [])
            + p["shown"]}


def same_passage(a, b):
    """Whether two passages say something about the same thing: the same
    part, and the same wish (one sentence within the other), the same day,
    or two shared entries of what returns."""
    if a["part"] != b["part"]:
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


def assemble(new, kept):
    """The passages of the new year with the person's own in their place:
    of two about the same thing the person's stays. Ids are new, in
    order."""
    passages = [p for p in new if not any(same_passage(p, k) for k in kept)]
    passages = passages + [dict(k) for k in kept]
    passages.sort(key=lambda p: (PARTS.index(p["part"]), (
        p["lead"] or p["shown"][0]).get("number") or 0))
    letter, count = {"wanted": "w", "unnoticed": "n", "returning": "r"}, {}
    for p in passages:
        k = letter[p["part"]]
        count[k] = count.get(k, 0) + 1
        p["id"] = f"{k}{count[k]}"
    return passages


# ── The whole making ────────────────────────────────────────────────────

SELECTION_NOTE = (
    "You see a choice of the entries, not all of them: the numbers have "
    "gaps. Never write that something was not mentioned again or never "
    "happened; write what the last entry you see says.\n\n")


def write_year(making, entries, earlier=(), is_alive=lambda p: True):
    """The year of *entries* as {"passages", "question", "left_out"}, with
    the corrections of *earlier* (the passages of the version before)."""
    entries, left_out = within_limits(entries)
    period = ye.period_text(entries, making.year)
    making.on_step("reading")
    chosen, note = making.still(entries), ""
    if sum(e.tokens for e in entries) > DIRECT_TOKENS:
        chosen, note = choose(making, entries, period), SELECTION_NOTE
        if len(chosen) < 2:
            raise YearFailed("nothing_found")
    kept = corrected(earlier)
    making.on_step("writing")
    answer = making.ask(making.chat, messages_for(
        chosen, period, prompt_text(
            "year_write", next_year=making.year + 1, selection_note=note,
            corrections=corrections_note(kept, is_alive)),
        making.provider))
    draft = draft_from(answer, chosen)
    if not draft["passages"] and not kept:
        raise YearFailed("nothing_found")
    if draft["passages"]:
        making.on_step("checking")
        chosen = making.still(chosen)
        draft = only_from(draft, chosen)
        draft = after_second_reader(draft, making.ask(
            making.chat, messages_for(chosen, period, prompt_text(
                "year_check", draft=draft_for_reader(draft, chosen)),
                making.provider)))
    return {"v": 1, "passages": assemble(draft["passages"], kept),
            "question": draft["question"], "left_out": left_out,
            "made_at": datetime.utcnow().isoformat()}
