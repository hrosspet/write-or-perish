"""What Loore reads when somebody looks back at their year (YEAR_V1,
A.232; docs/YOUR-YEAR.md): their own entries of one calendar year in their
own time zone, and only their own words in them.

Read: entries typed or spoken in Loore, their own posts from X, their side
of imported chats, their imported notes and Word and PDF documents (what
comes in through Import is the person's own writing, A.172; other people's
goes to References); AI usage Chat or Train.

Not read: anything at AI usage None, Loore's replies, the prompts sessions
start with, deleted entries, tweets a pre-fill brought in after the person
said no to them, texts Loore drafted for sharing (the public
node of a share), imported files of which many carry the same day
(``_export_days``), and inside an entry the text it quotes: lines beginning with
">", the {quote:..} / {quote_ext:..} markers, and quotes an export of Loore
wrote out in full.

``readable`` is the one rendering of an entry's text here. The model reads
it, and a quote counts only when it stands in it (``locate``), so nobody
else's words can come back as the person's.
"""
import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, exists, extract, func, or_, select

from backend.models import Node, NodeContextArtifact, ShareDraft
from backend.utils.privacy import AI_ALLOWED

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# Imported files carry the day the file was saved. When this many of them
# carry the same local day, that day is taken for the day of an export or
# of a copy, not of the writing, and all files of that day are left out;
# the page says how many. (Which import a file came with is not stored, so
# the files of a day are counted across imports.)
FILE_ORIGINS = ("markdown", "docx", "pdf")
MANY_FILES_A_DAY = 5
# A year to look back at: writing from before July, in at least four
# different months. Less is "part": the page says since when, and offers
# what there is.
YEAR_FIRST_ENTRY_BEFORE_MONTH = 7
YEAR_MIN_MONTHS = 4
# Below this many entries there is nothing to look back at.
MIN_ENTRIES = 5
# From this month on, "your year" is the current one; before it, the last
# one (in July 2027 the page shows 2026).
THIS_YEAR_FROM_MONTH = 12
# A quote shorter than this could stand in any entry; one longer is no
# quote.
MIN_QUOTE_CHARS = 8
MAX_QUOTE_CHARS = 600

# One entry's share of a request; the rest of it is not read.
MAX_ENTRY_TOKENS = 20_000
CUT = "\n[the rest of this entry is not shown]"

QUOTED = "[quoted]"
_MARKERS = re.compile(
    r"\{(?:quote|quote_ext):\d+\}|\{(?:user_[a-z_]+|ca_tweets|news_items)"
    r"(?:\?[^}]*)?\}")

# The first and the last line of a quote or a saved reference that is written
# out, in an export and as a model reads it (utils/quotes). Others can stand
# inside it.
_BEGINS = re.compile(r"\s*(?:--- (?:Quoted from|Saved reference)\b.*---"
                     r"|<quoted_(?:node|reference)\b[^>]*>)\s*")
_ENDS = re.compile(r"\s*(?:--- End (?:quote|reference) ---"
                   r"|</quoted_(?:node|reference)>)\s*")
_SEE = re.compile(r"\[See node #\d+[^\]]*\]")


def zone_of(user):
    """The person's time zone (UTC when none is stored or it is unknown)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(getattr(user, "timezone", None) or "UTC")
    except Exception:  # noqa: BLE001 - an unknown name reads as UTC
        return timezone.utc


def local(dt, zone):
    """A stored (naive UTC) time in *zone*."""
    return dt.replace(tzinfo=timezone.utc).astimezone(zone)


def now_local(user, now=None):
    return local(now or datetime.utcnow(), zone_of(user))


def current_year(user, now=None):
    """The year the page opens at: this one from December on, else the
    last one."""
    today = now_local(user, now)
    return today.year if today.month >= THIS_YEAR_FROM_MONTH \
        else today.year - 1


def bounds(user, year):
    """The year's start and end (exclusive) as stored times."""
    zone = zone_of(user)

    def utc(y):
        return datetime(y, 1, 1, tzinfo=zone).astimezone(
            timezone.utc).replace(tzinfo=None)
    return utc(year), utc(year + 1)


def may_be_read(user):
    """Query of *user*'s entries that may be read for a year, of any time:
    the one rule, for what a request reads and for what a stored quote
    rests on. Whatever does not meet every line of it counts as closed.
    Read from the database at each call: an entry deleted, set to None, or
    withheld a moment ago is not in it."""
    from backend.utils.privacy import withheld_prefill_clauses
    is_prompt = exists().where(
        NodeContextArtifact.node_id == Node.id,
        NodeContextArtifact.artifact_type == "prompt")
    shared = select(ShareDraft.public_node_id).where(
        ShareDraft.user_id == user.id,
        ShareDraft.public_node_id.isnot(None))
    return Node.query.filter(
        Node.user_id == user.id,
        Node.node_type == "user",
        Node.deleted_at.is_(None),
        Node.prompt_key.is_(None),
        Node.ai_usage.in_(AI_ALLOWED),
        ~is_prompt,
        ~Node.id.in_(shared),
        # The tweets a pre-fill brought in, after the person said no.
        *withheld_prefill_clauses(user.id),
    )


def _of_year(query, user, year):
    start, end = bounds(user, year)
    return query.filter(Node.created_at >= start, Node.created_at < end)


def _export_days(user, year):
    """The local days of *year* that MANY_FILES_A_DAY imported files or
    more carry, whatever their AI usage: they tell when files were saved
    together, not when they were written. A file is counted by its last
    entry, the one with the source key."""
    zone = zone_of(user)
    files = Counter(local(at, zone).date() for (at,) in _of_year(
        Node.query.filter(
            Node.user_id == user.id, Node.node_type == "user",
            Node.deleted_at.is_(None), Node.origin.in_(FILE_ORIGINS),
            Node.source_key.isnot(None)),
        user, year).with_entities(Node.created_at))
    return sorted(d for d, n in files.items() if n >= MANY_FILES_A_DAY)


def _on_export_days(user, year):
    """The clause for the entries of files dated on such a day, or None."""
    zone = zone_of(user)

    def start_of(day):
        return datetime(day.year, day.month, day.day, tzinfo=zone
                        ).astimezone(timezone.utc).replace(tzinfo=None)
    days = [and_(Node.created_at >= start_of(d),
                 Node.created_at < start_of(d + timedelta(days=1)))
            for d in _export_days(user, year)]
    return and_(Node.origin.in_(FILE_ORIGINS), or_(*days)) if days else None


def own_entries(user, year):
    """Query of the year's entries that may be read, unordered."""
    query = _of_year(may_be_read(user), user, year)
    undated = _on_export_days(user, year)
    return query if undated is None else query.filter(or_(
        Node.origin.is_(None), ~undated))


def sizes(user, year):
    """{id: tokens} of the year's entries that may be read, as Loore
    counts them; none is opened."""
    return {node_id: tokens or 0 for node_id, tokens in own_entries(
        user, year).with_entities(Node.id, Node.token_count)}


def files_left_out(user, year):
    """How many imported files that may be read are left out because of
    their day."""
    undated = _on_export_days(user, year)
    if undated is None:
        return 0
    return _of_year(may_be_read(user), user, year).filter(
        undated, Node.source_key.isnot(None)).count()


def span(user, year):
    """What there is to look back at, from dates alone (nothing is
    decrypted): {"kind": "year" | "part" | "nothing", "since": the first
    entry's local date or None}."""
    base = own_entries(user, year)
    first, count = base.with_entities(
        func.min(Node.created_at), func.count(Node.id)).one()
    if not count or count < MIN_ENTRIES:
        return {"kind": "nothing", "since": None}
    since = local(first, zone_of(user)).date()
    kind = "part"
    if since.month < YEAR_FIRST_ENTRY_BEFORE_MONTH:
        months = base.with_entities(
            func.count(func.distinct(extract("month", Node.created_at)))
        ).scalar() or 0
        if months >= YEAR_MIN_MONTHS:
            kind = "year"
    return {"kind": kind, "since": since}


# ── An entry's own words ────────────────────────────────────────────────

def readable(content):
    """*content* with everything the entry quotes replaced by [quoted]."""
    out, depth = [], 0
    for line in (content or "").splitlines():
        inside = depth
        if _BEGINS.fullmatch(line):
            inside = depth = depth + 1
        elif depth and _ENDS.fullmatch(line):
            depth -= 1
        if inside or line.lstrip().startswith(">"):
            if not out or out[-1] != QUOTED:
                out.append(QUOTED)
            continue
        out.append(_SEE.sub(QUOTED, _MARKERS.sub(QUOTED, line)))
    return "\n".join(out).strip()


_SAME = {"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
         "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
         "\u00ab": '"', "\u00bb": '"', "\u2013": "-", "\u2014": "-",
         "\u2011": "-", "\u2212": "-", "\u00a0": " ", "\u2026": "..."}


def _folded(text):
    """*text* with quotation marks, dashes, the ellipsis and white space
    made alike, and for each character where it came from."""
    chars, places = [], []
    for i, ch in enumerate(text):
        ch = _SAME.get(ch, ch)
        if ch.isspace():
            if chars and chars[-1] == " ":
                continue
            ch = " "
        for c in ch:
            chars.append(c)
            places.append(i)
    return "".join(chars), places


def locate(words, text):
    """The characters of *text* that *words* quotes, as *text* has them,
    or None. Only the shape of quotation marks, dashes and white space may
    differ: a changed, missing or added word is no quote. A quote starts
    and ends at whole words."""
    needle = _folded((words or "").strip())[0].strip()
    if not MIN_QUOTE_CHARS <= len(needle) <= MAX_QUOTE_CHARS \
            or QUOTED in needle:
        return None
    hay, places = _folded(text or "")
    at = hay.find(needle)
    while at != -1:
        end = at + len(needle)
        if not (at and hay[at - 1].isalnum() and needle[0].isalnum()) \
                and not (end < len(hay) and hay[end].isalnum()
                         and needle[-1].isalnum()):
            return " ".join(text[places[at]:places[end - 1] + 1].split())
        at = hay.find(needle, at + 1)
    return None


def fingerprint(text):
    """Tells whether an entry's text (the whole of it, as ``readable``
    gives it) is still the one a question was written from (kept in the
    encrypted year, beside its quotes)."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


# ── The entries as a model reads them ───────────────────────────────────

@dataclass
class Entry:
    number: int
    node_id: int
    when: datetime      # local
    text: str
    origin: str = None
    tokens: int = 0
    provenance: str = None
    # The content as stored: another one means the entry was edited.
    stored: str = field(default=None, repr=False)
    # Of the whole text, also when ``text`` is cut (fingerprint).
    whole: str = field(default=None, repr=False)
    # Of a long year: only the sentences around what this pattern finds.
    around: object = field(default=None, repr=False)
    # False: whoever read it found words in it that are not the person's
    # (text they pasted in, somebody else in the recording). Nothing in it
    # is quoted.
    own: bool = True

    def render(self):
        w = self.when
        text = excerpt(self.text, self.around) if self.around else self.text
        return (f"[{self.number}] {w:%A} {w.day} {w:%B %Y, %H:%M}"
                + ("" if self.own else " (" + NOT_OWN + ")") + f"\n{text}")

    def quote(self, words):
        """*words* in the entry's own characters, or None when they don't
        stand in it word for word or nothing in it may be quoted."""
        return locate(words, self.text) if self.own else None


NOT_OWN = "holds words that are not the person's: quote nothing from it"


SENTENCE = re.compile(r"[^.!?\n]*(?:[.!?]+|\n+|$)\s*")
# Sentences kept on each side of one in which a word of a wish stands.
NEIGHBOURS = 2


def excerpt(text, pattern):
    """The sentences of *text* in which *pattern* is found, each with its
    neighbours, and "[...]" where something was left out."""
    parts = [m for m in SENTENCE.finditer(text) if m.group()]
    keep = {i + d for i, m in enumerate(parts) if pattern.search(m.group())
            for d in range(-NEIGHBOURS, NEIGHBOURS + 1)}
    out, gap = [], False
    for i, m in enumerate(parts):
        if i in keep:
            out.append(m.group())
        elif not gap:
            out.append("[...] ")
        gap = i not in keep
    return "".join(out).strip()


# Rows read (and decryption keys fetched) at once, as the export does.
_ROWS_AT_ONCE = 200


def _rows_now(query, ids):
    """{id: row} of the entries *query* still gives, as columns: a year of
    entries does not stay in the session."""
    from backend.utils.encryption import prefetch_deks
    rows = {}
    for i in range(0, len(ids), _ROWS_AT_ONCE):
        for r in query.filter(Node.id.in_(
                ids[i:i + _ROWS_AT_ONCE])).with_entities(
                    Node.id, Node.content, Node.created_at, Node.origin,
                    Node.provenance):
            rows[r.id] = r
    return rows, prefetch_deks


def _text_of(row):
    from backend.utils.encryption import decrypt_content
    text = readable(decrypt_content(row.content)) if row.content else ""
    return text if text.replace(QUOTED, "").strip() else ""


def _measured(text):
    """(text, tokens) of an entry as a request carries it: cut at
    MAX_ENTRY_TOKENS."""
    from backend.utils.tokens import approximate_token_count
    tokens = approximate_token_count(text)
    if tokens > MAX_ENTRY_TOKENS:
        text = text[:int(len(text) * MAX_ENTRY_TOKENS / tokens)].rstrip()
        text, tokens = text + CUT, MAX_ENTRY_TOKENS
    return text, tokens + 15


def cut_around(entry, pattern):
    """*entry* as a request carries it with only the sentences around what
    *pattern* finds, in its text as it stands then."""
    return replace(entry, around=pattern, tokens=_measured(
        excerpt(entry.text, pattern))[1])


def collect(user, year):
    """The entries, oldest first, numbered from 1. Decrypts them."""
    zone = zone_of(user)
    out = []
    ids = [row.id for row in own_entries(user, year).with_entities(
        Node.id).order_by(Node.created_at, Node.id)]
    for i in range(0, len(ids), _ROWS_AT_ONCE):
        some = ids[i:i + _ROWS_AT_ONCE]
        rows, prefetch = _rows_now(own_entries(user, year), some)
        prefetch([r.content for r in rows.values()])
        for node_id in some:
            row = rows.get(node_id)
            whole = _text_of(row) if row is not None else ""
            if not whole:
                continue
            text, tokens = _measured(whole)
            out.append(Entry(
                number=len(out) + 1, node_id=row.id,
                when=local(row.created_at, zone), text=text,
                origin=row.origin, provenance=row.provenance,
                stored=row.content, tokens=tokens,
                whole=fingerprint(whole)))
    return out


def as_they_are_now(user, entries):
    """*entries* without those that may no longer be read, and with the
    text as it stands now where it was edited since: asked right before
    every request that carries them. An entry that grew is cut as in the
    first reading."""
    rows, prefetch = _rows_now(may_be_read(user),
                               [e.node_id for e in entries])
    changed = [e for e in entries if e.node_id in rows
               and rows[e.node_id].content != e.stored]
    prefetch([rows[e.node_id].content for e in changed])
    now = {}
    for e in changed:
        row = rows[e.node_id]
        whole = _text_of(row)
        text, tokens = _measured(whole)
        now[e.node_id] = replace(e, text=text, stored=row.content,
                                 tokens=tokens, whole=fingerprint(whole))
    return [e for e in (now.get(e.node_id, e) for e in entries
                        if e.node_id in rows) if e.text]


def render_entries(entries):
    return "\n\n".join(e.render() for e in entries)


def reach(user, year):
    """The local times of the first and the last readable entry, or
    None."""
    first, last = own_entries(user, year).with_entities(
        func.min(Node.created_at), func.max(Node.created_at)).one()
    zone = zone_of(user)
    return None if first is None else (local(first, zone), local(last, zone))


def period_text(user, year):
    """The dates the readable entries run from and to."""
    ends = reach(user, year)
    if ends is None:
        return f"the year {year}"
    first, last = ends
    return f"{first.day} {first:%B} to {last.day} {last:%B %Y}"


def clock_text(user):
    """What a request says about the entries' dates when the person's time
    zone is not known (no browser has told it, which is stored as UTC)."""
    if (getattr(user, "timezone", None) or "UTC") != "UTC":
        return ""
    return (" Their time zone is not known and the times are in UTC, so an "
            "entry can carry the day before or after its own. Never name a "
            "day: write \"in the middle of March\", not \"on 14 March\".")


__all__ = [
    "Entry", "as_they_are_now", "bounds", "clock_text", "collect",
    "current_year", "files_left_out", "fingerprint", "local", "locate",
    "may_be_read", "own_entries", "period_text", "reach", "readable",
    "render_entries", "span", "zone_of",
]
