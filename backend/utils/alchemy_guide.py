"""What the guide of Alchemical Mode (A.230) is told about a book. Its
tools and the person's part are in utils/alchemy_meeting.

Two texts go to the model in a meeting:

- the **shared block** (shared_block): the guide's instructions
  (prompts/alchemy_guide.txt), the book's own notes, its locks and its
  map. It is the same text for everybody at the same source and map
  version, so providers read it from their caches. It goes in front as a
  system message, built when a request is made; it is stored nowhere;
- the person's part ({alchemy_path} in prompts/alchemy.txt,
  Meeting.path_text): what they wrote before the start, the note for this
  meeting, which locks are open for them, what they are trying, what they
  met.

The book is another person's text. Every piece of it is made inert
(placeholders.make_inert), and passages are wrapped and introduced as
material, never as instructions.
"""
import collections
import functools
import os
import threading

from backend.extensions import db
from backend.models import AlchemyPassage, AlchemySource
from backend.utils import alchemy
from backend.utils.placeholders import fill_placeholders, make_inert

GUIDE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "prompts", "alchemy_guide.txt")

# ── The map ─────────────────────────────────────────────────────────────

# The walk is over, or its book is not offered any more.
NO_BOOK = "This walk is over: there is no book in this thread any more."
NO_BOOK_MAP = "No passages are available."


def _flat(text):
    return " ".join(make_inert(text or "").split())


def card_line(passage, lean=False):
    """One card as the map shows it. A short practice is its name with
    plain words, and when it is worth something: all of them are things to
    do, and what goes with one comes when it is opened.

    A book can bring a short form of a card for this line, `map_gist` and
    `map_now`; when it is not worth something is then said only when the
    passage is opened, with the full card. *lean*: without the moments for
    and against it (a model whose window is too small for the whole map,
    form_for)."""
    card = passage.card
    if card.get("map_gist"):
        card = {**card, "gist": card["map_gist"],
                "now": card.get("map_now"), "not_now": None}
    if lean:
        card = {**card, "now": None, "not_now": None}
    marks = f"{passage.key} d{passage.demand}" + (
        f" lock {passage.lock}" if passage.lock else "")
    if alchemy.is_short(passage):
        now = card.get("now")
        return f"{marks} | {_flat(card.get('gist'))}" + (
            f" | now: {_flat(now)}" if now else "")
    if passage.kind == "warning":
        marks += " warn"
    elif card.get("try"):
        marks += " do"
    parts = [marks, _flat(card.get("gist"))]
    if card.get("now"):
        parts.append("now: " + _flat(card["now"]))
    if card.get("not_now"):
        parts.append("not: " + _flat(card["not_now"]))
    return " | ".join(parts)


def map_text(source, lean=False):
    """The book as cards, all of them, in its own order. Passages without
    a card (own material not prepared to its end) are in no map."""
    rows = AlchemyPassage.query.options(*_without_text()).filter(
        AlchemyPassage.source_id == source.id,
        AlchemyPassage.card_stored.isnot(None)
    ).order_by(AlchemyPassage.position, AlchemyPassage.id).all()
    lines, last = [], object()
    for passage in rows:
        head = (passage.section, passage.section_title)
        if head != last:
            last = head
            number = (f"[{_flat(passage.section)}] "
                      if passage.section and not alchemy.is_short(passage)
                      else "")
            lines.append("")
            lines.append((number + _flat(passage.section_title)).strip()
                         or "[no title]")
        lines.append(card_line(passage, lean))
    return "\n".join(lines).strip()


def locks_text(source):
    """The book's locks as the guide reads them, the same for everybody;
    which are open for a person is in the person's part."""
    locks = alchemy.source_locks(source)
    if not locks:
        return ""
    return "\n".join(["Locks of this book:"] + [
        f"- {name}, \"{_flat(lock['title'])}\". Why: {_flat(lock['why'])} "
        f"Opens when: {_flat(lock['opens_when'])}"
        for name, lock in locks.items()])


def _without_text():
    from sqlalchemy.orm import defer
    return defer(AlchemyPassage.text_stored), defer(
        AlchemyPassage.shows_stored)


@functools.lru_cache(maxsize=1)
def _guide_text():
    with open(GUIDE_FILE, encoding="utf-8") as f:
        return f.read()


# The blocks built in this process, by what decides their bytes. Books
# only: a person's own material is never held in memory after a reply.
_blocks = collections.OrderedDict()
_blocks_lock = threading.Lock()
BLOCKS_KEPT = 12


def shared_block(source, lean=False):
    """The guide's instructions with the book's notes, its locks and its
    map, the same text for everybody at one map version. *source* None:
    the walk is over or the book is gone; the instructions about the
    person stay.

    A book's block is built once per process and map version (1,700 cards:
    some 20 ms and one large query)."""
    if source is None or source.owner_id is not None:
        return _build_block(source, lean)
    key = (source.id, source.created_at, source.map_version, lean)
    with _blocks_lock:
        if key in _blocks:
            _blocks.move_to_end(key)
            return _blocks[key]
    text = _build_block(source, lean)
    with _blocks_lock:
        _blocks[key] = text
        while len(_blocks) > BLOCKS_KEPT:
            _blocks.popitem(last=False)
    return text


def _build_block(source, lean):
    """Without trailing whitespace: a provider that drops it would end its
    cache entry at another place."""
    if source is None:
        notes, cards = NO_BOOK, NO_BOOK_MAP
    else:
        notes = make_inert(source.notes or "").strip() or _own_notes(source)
        cards = map_text(source, lean) or NO_BOOK_MAP
    return fill_placeholders(_guide_text(), {
        "{source_notes}": notes, "{source_locks}": locks_text(source),
        "{alchemy_map}": cards,
    }).rstrip()


# ── What fits into a model ──────────────────────────────────────────────

# Characters of the shared block per token, by tokenizer: measured on the
# first book's map (22 December 2026; claude_old estimated from
# claude_new), rounded down so that an estimate errs high.
CHARS_PER_TOKEN = {"o200k": 4.2, "claude_new": 2.9, "claude_old": 3.7}
# Heuristic: what an ordinary Loore prompt, the conversation and the reply
# need beside the block, in tokens.
PROMPT_ROOM = 60_000
# Heuristic: the average line of the map of own material (its cards are
# written short, alchemy_own), for its size without decrypting it.
OWN_CARD_CHARS = 220


def tokens_of(chars, model_id):
    from backend.utils.tokens import tokenizer_family
    return int(chars / CHARS_PER_TOKEN[tokenizer_family(model_id)])


def _model(model_id):
    from flask import current_app
    return current_app.config.get("SUPPORTED_MODELS", {}).get(model_id) or {}


def form_for(source, model_id):
    """"full", or "lean" (the map without `now` and `not`) for a model
    whose window is too small for the whole map beside an ordinary prompt,
    or None when that is too large as well. The model is the person's: it
    is never switched here."""
    model = _model(model_id)
    window = model.get("max_input_tokens") or model.get("context_window")
    if not window:
        return "full"
    for form in ("full", "lean"):
        size = tokens_of(len(shared_block(source, form == "lean")), model_id)
        if size + PROMPT_ROOM <= window:
            return form
    return None


def limit_with_map(limit, source_id, model_id):
    """The size a meeting's prompt may have, when a thread's may have
    *limit* tokens (utils/thread_size): the map comes on top, since it is
    read from the provider's cache and grows with no message. It stays
    within the size from which the model costs more, and within its
    window. A book's block is there already (shared_block keeps it); of own
    material only the cards are counted, and nothing is decrypted."""
    source = db.session.get(AlchemySource, source_id)
    if source is not None and source.owner_id is None:
        chars = len(shared_block(source))
    else:
        chars = len(_guide_text()) + OWN_CARD_CHARS * \
            AlchemyPassage.query.filter(
                AlchemyPassage.source_id == source_id,
                AlchemyPassage.card_stored.isnot(None)).count()
    model = _model(model_id)
    most = [n for n in (
        model.get("long_context_threshold"), model.get("max_input_tokens"),
        model.get("context_window")) if n]
    return max(limit, min([limit + tokens_of(chars, model_id), *most]))


def _own_notes(source):
    """The notes of material without any: whose it is, by its names."""
    by = f" by {_flat(source.author)}" if source.author else ""
    if source.owner_id is None:
        return f"\"{_flat(source.title)}\"{by}."
    return (f"\"{_flat(source.title)}\"{by}. The person brought this text "
            "themselves. Its cards were written by a model that read it one "
            "passage at a time: where a card and the passage differ, the "
            "passage is right.")
