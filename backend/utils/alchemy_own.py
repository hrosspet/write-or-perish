"""A person's own material for Alchemical Mode (A.230,
docs/ALCHEMICAL-MODE.md, "Sources"): a file they upload, cut into passages
(utils/alchemy_split), and the cards a model of their own provider writes
for them, once they press "Prepare it".

The file itself is not kept: its text is stored as passages, encrypted
under the source's own key, and nobody but the person gets it. No log line,
error or cost row says what it is called or what stands in it.

The preparation is a chain of short jobs (tasks/alchemy.py), each of which
asks for the cards of a few passages and saves them. So it goes on where it
stopped, after a deploy, after an error, and after the person presses
"Prepare it again". ``touched_at`` is the chain's mark: a job runs only
while the source still has the mark it was sent with, so there is one chain
at a time, and the beat sends a new one for a chain that went silent.
"""
import json
import logging
import math
import os
import re
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import AlchemyPassage, AlchemySource, APICostLog, User
from backend.utils import alchemy, alchemy_guide, alchemy_split, pdf_import
from backend.utils.alchemy import AlchemyRefused
from backend.utils.alchemy_instructions import one_line
from backend.utils.error_privacy import describe_exception
from backend.utils.timefmt import iso_utc

logger = logging.getLogger(__name__)

# ── Heuristics (docs/ALCHEMICAL-MODE.md, "Heuristics introduced") ───────
MOST_CHARS = 2_000_000
NAME_CHARS = 200
# One request: at most this many passages, and this many words of them.
GROUP_PASSAGES = 8
GROUP_WORDS = 4000
# For the estimate: seconds a request takes, tokens the model writes for one
# card with its thinking at the lowest effort, characters of a word.
REQUEST_SECONDS = 45
CARD_TOKENS = 460
WORD_CHARS = 6
# A request's limits: the output with its thinking, and its time.
OUTPUT_TOKENS = 16_000
REQUEST_TIMEOUT = 300
# A provider that does not answer is asked again after these seconds; then
# the preparation stops and keeps what it has.
RETRY_AFTER = (60, 120, 240, 480)
# A chain that gave no sign for this long is sent again by the beat: longer
# than a request and the longest wait together.
SILENT_AFTER = timedelta(minutes=20)
# What a card's texts are cut to, and a line to show.
CARD_CHARS = 400
SHOW_CHARS = 600

REQUEST_TYPE = "alchemy_cards"

NOT_TEXT = "Choose a PDF, a Markdown file or a text file."
NOT_UTF8 = ("This file is not plain text Loore can read. Save it as UTF-8 and "
            "upload it again.")
NO_TEXT = "This file has no text."
TOO_LONG = (f"This file has more than {MOST_CHARS:,} characters. Split it and "
            "upload the part you want to walk through.")
AI_OFF = ("AI is turned off for your account, so Loore cannot prepare this. "
          "You can change Default AI usage in your account settings.")
NO_MODEL = ("No model of your provider is available for this now, and Loore "
            "never switches your provider. Choose a model in your account "
            "settings.")
OVER_ALLOWANCE = ("Preparing this takes more than what is left of your monthly "
                  "allowance. Try again when your next month begins.")
STOPPED_ALLOWANCE = ("Your monthly allowance ran out. What is prepared is "
                     "kept, and Loore goes on from there when you prepare it "
                     "again.")
NO_ANSWER = ("The model's provider did not answer. What is prepared is kept, "
             "and Loore goes on from there when you prepare it again.")
NOT_NOW = ("Loore cannot use AI for your account at the moment. What is "
           "prepared is kept.")


# ── The upload ──────────────────────────────────────────────────────────

def read_upload(upload):
    """(text, the title in the file or None, its author or None) of an
    uploaded PDF, Markdown or text file. An AlchemyRefused when it cannot
    be read."""
    ending = os.path.splitext(upload.filename or "")[1].lower()
    if ending == ".pdf":
        try:
            pdf = pdf_import.extract_pdf(upload.stream)
        except pdf_import.PdfImportError as e:
            raise AlchemyRefused(str(e))
        except Exception as e:  # noqa: BLE001 - said, without its text
            logger.error("Own material: a PDF could not be read: %s",
                         describe_exception(e))
            raise AlchemyRefused(pdf_import.PDF_UNEXPECTED_ERROR, 500)
        text = pdf["markdown"]
        names = pdf_import.reference_title(pdf["title"], None), pdf["author"]
    elif ending in (".md", ".markdown", ".txt"):
        # Four bytes are the most a character takes.
        raw = upload.stream.read(MOST_CHARS * 4 + 1)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise AlchemyRefused(TOO_LONG if len(raw) > MOST_CHARS * 4
                                 else NOT_UTF8)
        names = None, None
    else:
        raise AlchemyRefused(NOT_TEXT)
    if len(text) > MOST_CHARS:
        raise AlchemyRefused(TOO_LONG)
    return text, *names


def add_source(user, text, title, author=None):
    """The material as rows, not prepared: nothing goes to a model. The
    caller commits."""
    passages = alchemy_split.split(text)
    if not passages:
        raise AlchemyRefused(NO_TEXT)
    now = datetime.utcnow()
    source = AlchemySource(owner_id=user.id, kind="own", status="uploaded",
                           map_version=1, created_at=now)
    source.set_names(title[:NAME_CHARS], (author or "")[:NAME_CHARS] or None)
    source.word_count = sum(
        alchemy_split.words_of(p[-1]) for p in passages)
    db.session.add(source)
    db.session.flush()
    source.slug = f"own-{source.id}"
    key = source.data_key()
    for position, (section, part, heading, words) in enumerate(passages, 1):
        row = AlchemyPassage(source_id=source.id, key=f"s{section:03}.{part}",
                             position=position, section=f"s{section}")
        row.fill(key, section_title=heading, text=words)
        db.session.add(row)
    return source


def own_source(user, source_id, lock=False):
    """The person's own material that is not deleted, or an AlchemyRefused
    (404)."""
    query = AlchemySource.live().filter_by(id=source_id, owner_id=user.id,
                                           kind="own")
    source = (query.with_for_update().populate_existing() if lock
              else query).first()
    if source is None:
        raise AlchemyRefused("Not found", 404)
    return source


def delete_source(source):
    """Gone from every page and meeting now, and from the database after
    the days every deletion has (alchemy.purge_deleted_sources)."""
    source.deleted_at = datetime.utcnow()


# ── What it takes ───────────────────────────────────────────────────────

def model_for(user):
    """The model that writes the cards: the one the person talks to. Never
    another provider's; an AlchemyRefused when their provider has none."""
    from backend.utils.first_reflection import (
        FirstMessageError, drafting_model)
    try:
        return drafting_model(user)
    except FirstMessageError:
        raise AlchemyRefused(NO_MODEL, 409)


def _counts(source):
    """(passages without a card, all passages)."""
    query = db.session.query(db.func.count(AlchemyPassage.id)).filter(
        AlchemyPassage.source_id == source.id)
    return (query.filter(AlchemyPassage.card_stored.is_(None)).scalar(),
            query.scalar())


def _cost(model_id, words, passages):
    """Microdollars the cards of *passages* with *words* cost, roughly, and
    the requests they take."""
    from backend.utils.cost import calculate_llm_cost_microdollars
    requests = max(1, math.ceil(max(words / GROUP_WORDS,
                                    passages / GROUP_PASSAGES)))
    chars = words * WORD_CHARS + requests * len(_instructions())
    return calculate_llm_cost_microdollars(
        model_id, alchemy_guide.tokens_of(chars, model_id),
        passages * CARD_TOKENS), requests


def _left(source):
    """(words, passages) still to prepare."""
    open_, total = _counts(source)
    return round((source.word_count or 0) * open_ / max(1, total)), open_


def estimate(source, user):
    """{words, minutes, allowance_share} of what is still to do. The share
    is of the person's monthly allowance, null when they have none."""
    from flask import current_app
    from backend.utils.spend import get_user_spend_limit_usd
    out = {"words": source.word_count, "minutes": None,
           "allowance_share": None}
    try:
        model_id = model_for(user)
    except AlchemyRefused:
        return out
    cost, requests = _cost(model_id, *_left(source))
    out["minutes"] = math.ceil(requests * REQUEST_SECONDS / 60)
    limit = get_user_spend_limit_usd(user, current_app.config) or 0
    if limit > 0:
        out["allowance_share"] = round(cost / 1e6 / float(limit), 4)
    return out


def payload(source, user):
    """One source for the page, with its estimate while there is something
    to prepare."""
    out = alchemy.source_payload(source)
    if source.status in ("uploaded", "failed"):
        out["estimate"] = estimate(source, user)
    return out


# ── Preparing: the chain ────────────────────────────────────────────────

def _mark(source):
    """The chain's next mark; the one before it is void."""
    source.touched_at = max(datetime.utcnow(), (
        source.touched_at or datetime.min) + timedelta(microseconds=1))
    return iso_utc(source.touched_at)


def _progress(source):
    open_, total = _counts(source)
    source.status_text = (f"Loore has read {total - open_:,} of {total:,} "
                          "passages.")


def begin(user, source_id):
    """The person pressed "Prepare it": checks that it may start. Returns
    (the source, the mark of the job to send, or None when one runs
    already). The caller commits."""
    from flask import current_app
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import ceiling_reached
    source = own_source(user, source_id, lock=True)
    if source.status == "preparing":
        return source, None
    if source.status == "ready":
        raise AlchemyRefused("This one is prepared already.", 409)
    if not account_allows_ai(user):
        raise AlchemyRefused(AI_OFF, 409)
    source.model_id = model_for(user)
    cost, _ = _cost(source.model_id, *_left(source))
    if ceiling_reached(user, current_app.config, cost):
        raise AlchemyRefused(OVER_ALLOWANCE, 409)
    source.status = "preparing"
    _progress(source)
    return source, _mark(source)


def _held(source_id, mark):
    """The source, locked, while the chain with *mark* is the one that
    prepares it; else None: deleted, hidden, stopped, or another chain."""
    source = AlchemySource.live().filter_by(
        id=source_id, status="preparing").with_for_update() \
        .populate_existing().first()
    if source is None or iso_utc(source.touched_at) != mark:
        db.session.rollback()
        return None
    return source


def _stop_text(user, model_id, cost):
    """Why the next request may not be made, or None."""
    from flask import current_app
    from backend.utils.prefill_bundle_load import account_stop
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import ceiling_reached, user_is_capped
    from backend.utils.subscriptions import ai_replies_allowed
    if not alchemy.alchemy_allowed(user):
        return NOT_NOW
    if account_stop(user) is not None or not ai_replies_allowed(user):
        return NOT_NOW
    if not account_allows_ai(user):
        return AI_OFF
    if user_is_capped(user) or ceiling_reached(
            user, current_app.config, cost):
        return STOPPED_ALLOWANCE
    return None


def _next_group(source, missed):
    """The next passages to ask for: a few in a row, or one alone that an
    earlier request gave no card for."""
    rows = AlchemyPassage.query.filter(
        AlchemyPassage.source_id == source.id,
        AlchemyPassage.card_stored.is_(None)).order_by(
        AlchemyPassage.position, AlchemyPassage.id).limit(
        GROUP_PASSAGES).all()
    if rows and rows[0].id in missed:
        return rows[:1]
    group, words = [], 0
    for row in rows:
        words += alchemy_split.words_of(row.text)
        if row.id in missed or (group and words > GROUP_WORDS):
            break
        group.append(row)
    return group


def _fail(source, text):
    source.status, source.status_text = "failed", text
    db.session.commit()
    return "failed"


def run(source_id, mark, attempt, missed, send):
    """One job of the chain: the cards of the next few passages. *attempt*
    counts requests in a row that got no answer, *missed* names the passages
    a request gave no card for. *send(mark, attempt, missed, seconds)*
    sends the next job. Returns what happened, for the log."""
    source = _held(source_id, mark)
    if source is None:
        return "not_this_one"
    user = db.session.get(User, source.owner_id)
    group = _next_group(source, set(missed))
    if not group:
        source.status, source.status_text = "ready", None
        db.session.commit()
        return "ready"
    try:
        model_id = model_for(user)
    except AlchemyRefused as e:
        return _fail(source, e.message)
    cost, _ = _cost(model_id, sum(alchemy_split.words_of(p.text)
                                  for p in group), len(group))
    stop = _stop_text(user, model_id, cost)
    if stop is not None:
        return _fail(source, stop)
    source.model_id = model_id
    mark = _mark(source)
    messages, ids = _messages(source, group), [p.id for p in group]
    db.session.commit()

    try:
        response = _ask(user, model_id, messages)
    except Exception as e:  # noqa: BLE001 - asked again, then said
        db.session.rollback()
        logger.warning("Own material %s: no answer from %s, attempt %d: %s",
                       source_id, model_id, attempt + 1,
                       describe_exception(e))
        source = _held(source_id, mark)
        if source is None:
            return "not_this_one"
        if attempt >= len(RETRY_AFTER):
            return _fail(source, NO_ANSWER)
        mark = _mark(source)
        db.session.commit()
        send(mark, attempt + 1, missed, RETRY_AFTER[attempt])
        return "no_answer"
    _log_cost(user.id, source_id, model_id, response)
    cards = read_cards(response)

    source = _held(source_id, mark)
    if source is None:
        return "not_this_one"
    rows = {p.id: p for p in AlchemyPassage.query.filter(
        AlchemyPassage.id.in_(ids))}
    key = source.data_key()
    without = [i for i in missed if i not in ids]
    for passage in (rows[i] for i in ids if i in rows):
        card = cards.get(passage.key)
        if card is None and passage.id not in missed:
            without.append(passage.id)
            continue
        _save_card(passage, card, key, source.author)
    db.session.flush()
    _progress(source)
    mark = _mark(source)
    db.session.commit()
    send(mark, 0, without, 0)
    return "saved"


def silent_chains():
    """[(source id, its new mark)] of the preparations that gave no sign
    for SILENT_AFTER: their job was lost. Commits."""
    out = []
    ids = [i for (i,) in db.session.query(AlchemySource.id).filter(
        AlchemySource.status == "preparing",
        AlchemySource.deleted_at.is_(None),
        AlchemySource.touched_at < datetime.utcnow() - SILENT_AFTER)]
    for source_id in ids:
        source = AlchemySource.live().filter_by(
            id=source_id, status="preparing").with_for_update() \
            .populate_existing().first()
        if source is not None and source.touched_at \
                < datetime.utcnow() - SILENT_AFTER:
            out.append((source.id, _mark(source)))
        db.session.commit()
    return out


# ── The request and its answer ──────────────────────────────────────────

_TEXT, _NUMBER = {"type": "string"}, {"type": "integer"}


def _object(**fields):
    return {"type": "object", "properties": fields,
            "required": list(fields), "additionalProperties": False}


SCHEMA = _object(cards={"type": "array", "items": _object(
    key=_TEXT, title=_TEXT, gist=_TEXT, now=_TEXT, not_now=_TEXT,
    **{"try": _TEXT}, minutes_from=_NUMBER, minutes_to=_NUMBER,
    demand=_NUMBER,
    shows={"type": "array", "items": _object(first=_TEXT, last=_TEXT)})})


def _instructions():
    """backend/prompts/alchemy_cards.txt."""
    from backend.utils.prompts import PROMPTS_DIR
    with open(os.path.join(PROMPTS_DIR, "alchemy_cards.txt"),
              encoding="utf-8") as f:
        return f.read().strip()


def _messages(source, group):
    """The request: the instructions, and the passages as material. A
    passage cannot end its own frame."""
    parts = []
    for p in group:
        heading = (f"heading: {one_line(p.section_title)}"
                   if p.section_title else "no heading")
        text = re.sub(r"<(/?)passage", "<\u2060\\1passage", p.text,
                      flags=re.IGNORECASE)
        parts.append(f"<passage key=\"{p.key}\">\n[{heading}]\n\n{text}\n"
                     "</passage>")
    return [{"role": "system", "content": _instructions()},
            {"role": "user", "content": "\n\n".join(parts)}]


def _ask(user, model_id, messages):
    from flask import current_app
    from backend.llm_providers import LLMProvider
    from backend.utils.api_keys import get_api_keys_for_usage
    config = current_app.config
    model = config["SUPPORTED_MODELS"][model_id]
    return LLMProvider.get_completion(
        model_id, messages, get_api_keys_for_usage(config, "chat"),
        max_tokens=min(OUTPUT_TOKENS,
                       model.get("max_output_tokens", OUTPUT_TOKENS)),
        output_schema=SCHEMA, output_schema_name="passage_cards",
        user_id=user.id, one_shot=True, request_timeout=REQUEST_TIMEOUT,
        effort=model.get("lowest_effort"))


def _log_cost(user_id, source_id, model_id, response):
    from backend.utils.cost import llm_cost_log_fields
    db.session.add(APICostLog(
        user_id=user_id, model_id=model_id, request_type=REQUEST_TYPE,
        request_ref=f"alchemy:{source_id}",
        **llm_cost_log_fields(model_id, response)))
    db.session.commit()


def read_cards(response):
    """{passage key: card as the model wrote it} of an answer; {} when it
    was refused, cut off, or is not what was asked for."""
    from backend.llm_providers import is_refused
    if is_refused(response):
        return {}
    try:
        cards = json.loads(response.get("content") or "")["cards"]
    except (ValueError, KeyError, TypeError):
        return {}
    return {c["key"]: c for c in cards if isinstance(c, dict)
            and isinstance(c.get("key"), str)
            and one_line(c.get("gist"))} if isinstance(cards, list) else {}


def _whole(value):
    return value if isinstance(value, int) and not isinstance(value, bool) \
        else 0


def _save_card(passage, card, key, author):
    """The model's card, checked, on its passage. Without one (it was asked
    twice): how the passage begins, so that it is in the map and can be
    opened."""
    text = passage.text
    if card is None:
        begins = " ".join(text.split()[:20])[:200]
        card = {"gist": f"No card. It begins: {begins}"}
    texts = {name: one_line(card.get(name))[:CARD_CHARS] or None
             for name in ("gist", "now", "not_now", "try")}
    low, high = _whole(card.get("minutes_from")), _whole(
        card.get("minutes_to"))
    minutes = sorted((low or high, high or low))
    if not texts["try"] or minutes[0] <= 0:
        minutes = None
    demand = card.get("demand")
    passage.demand = demand if demand in (1, 2, 3, 4) else 2
    passage.kind = None
    title = one_line(card.get("title"))[:NAME_CHARS]
    shows = []
    for line in (card.get("shows") or [])[:3]:
        words = find_line(text, line.get("first"), line.get("last")) \
            if isinstance(line, dict) else None
        if words and words not in [s["words"] for s in shows]:
            shows.append({"words": words, "speaker": author})
    passage.fill(key, shows=shows,
                 section_title=None if passage.section_title
                 else title or f"Passage {passage.position}",
                 card={**texts, "minutes": minutes, "before": []})


def _letters(word):
    return re.sub(r"[\W_]+", "", word).casefold()


def find_line(text, first, last):
    """The words of *text* from *first* to *last* as they stand there (line
    breaks as spaces), or None: only what is in the passage is ever shown
    as the author's. Capitals and punctuation may differ in what the model
    copied, letters may not."""
    if not isinstance(first, str) or not isinstance(last, str):
        return None
    words = [(w, m) for w, m in ((_letters(m.group()), m) for m in
                                 re.finditer(r"\S+", text)) if w]
    begin, end = ([w for w in map(_letters, part.split()) if w]
                  for part in (first, last))
    if not begin or not end:
        return None
    plain = [w for w, _ in words]
    for i in range(len(words) - len(begin) + 1):
        if plain[i:i + len(begin)] != begin:
            continue
        for j in range(max(i + len(begin), i + len(end)), len(words) + 1):
            line = text[words[i][1].start():words[j - 1][1].end()]
            if len(line) > SHOW_CHARS:
                break
            if plain[j - len(end):j] == end:
                return " ".join(line.split())
    return None
