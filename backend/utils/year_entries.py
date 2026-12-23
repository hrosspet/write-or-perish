"""What Loore reads when somebody looks back at their year (YEAR_V1,
A.232; docs/YOUR-YEAR.md): their own entries of one calendar year in their
own time zone, and only their own words in them.

Read: entries typed or spoken in Loore, their own posts from X, their side
of imported chats, their imported notes; AI usage Chat or Train.

Not read: anything at AI usage None, Loore's replies, the prompts sessions
start with, deleted entries, texts Loore drafted for sharing (the public
node of a share), uploaded Word and PDF documents (often somebody else's,
and dated by the file), and inside an entry the text it quotes: lines
beginning with ">" and the {quote:..} / {quote_ext:..} markers.

``readable`` is the one rendering of an entry's text here. The model reads
it, and a quote counts only when it stands in it (``locate``), so nobody
else's words can come back as the person's.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import exists, extract, func, or_, select

from backend.models import Node, NodeContextArtifact, ShareDraft
from backend.utils.privacy import AI_ALLOWED

# ── Heuristics (named here, flagged in docs/YOUR-YEAR.md) ───────────────
# Imports whose text is often not the person's own, and whose date is the
# file's or the upload's.
NOT_READ_ORIGINS = ("pdf", "docx")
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

QUOTED = "[quoted]"
_MARKERS = re.compile(
    r"\{(?:quote|quote_ext):\d+\}|\{(?:user_[a-z_]+|ca_tweets|news_items)"
    r"(?:\?[^}]*)?\}")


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


def own_entries(user, year):
    """Query of the entries that may be read, unordered."""
    start, end = bounds(user, year)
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
        Node.created_at >= start, Node.created_at < end,
        or_(Node.origin.is_(None), Node.origin.notin_(NOT_READ_ORIGINS)),
        ~is_prompt,
        ~Node.id.in_(shared),
    )


def may_read(node, user):
    """Whether *node*, looked at again later, is still one of *user*'s
    entries that may be read: what a stored quote rests on."""
    return (node is not None
            and node.user_id == user.id
            and node.node_type == "user"
            and node.deleted_at is None
            and node.ai_usage in AI_ALLOWED)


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
    out = []
    for line in (content or "").splitlines():
        if line.lstrip().startswith(">"):
            if not out or out[-1] != QUOTED:
                out.append(QUOTED)
            continue
        out.append(_MARKERS.sub(QUOTED, line))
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

    def render(self):
        w = self.when
        return (f"[{self.number}] {w:%A} {w.day} {w:%B %Y, %H:%M}\n"
                f"{self.text}")


# Decryption keys fetched at once (as the export does).
_KEYS_AT_ONCE = 200


def collect(user, year):
    """The entries, oldest first, numbered from 1. Decrypts them."""
    from backend.utils.encryption import decrypt_content, prefetch_deks
    from backend.utils.tokens import approximate_token_count
    zone = zone_of(user)
    out = []
    ids = [row.id for row in own_entries(user, year).with_entities(
        Node.id).order_by(Node.created_at, Node.id)]
    for i in range(0, len(ids), _KEYS_AT_ONCE):
        # Columns, not rows: a year of entries does not stay in the
        # session. The filter again: one closed to AI or deleted since the
        # ids were listed is not read.
        rows = {r.id: r for r in own_entries(user, year).filter(
            Node.id.in_(ids[i:i + _KEYS_AT_ONCE])).with_entities(
                Node.id, Node.content, Node.created_at, Node.origin,
                Node.provenance)}
        prefetch_deks([r.content for r in rows.values()])
        for node_id in ids[i:i + _KEYS_AT_ONCE]:
            row = rows.get(node_id)
            text = readable(decrypt_content(row.content)) \
                if row is not None and row.content else ""
            if not text.replace(QUOTED, "").strip():
                continue
            out.append(Entry(
                number=len(out) + 1, node_id=row.id,
                when=local(row.created_at, zone), text=text,
                origin=row.origin, provenance=row.provenance,
                tokens=approximate_token_count(text) + 15))
    return out


def render_entries(entries):
    return "\n\n".join(e.render() for e in entries)


def period_text(entries, year):
    """"the year 2026", or the dates the entries run from and to."""
    first, last = entries[0].when, entries[-1].when
    if first.month < YEAR_FIRST_ENTRY_BEFORE_MONTH:
        return f"the year {year}"
    return (f"{first.day} {first:%B} to {last.day} {last:%B %Y}")


def line_window(user, now=None):
    """The year Home's line is about today, or None outside 26 December to
    15 January (local dates)."""
    today = now_local(user, now).date()
    if today.month == 12 and today.day >= 26:
        return today.year
    if today.month == 1 and today.day <= 15:
        return today.year - 1
    return None


__all__ = [
    "Entry", "bounds", "collect", "current_year", "line_window", "local",
    "locate", "may_read", "own_entries", "period_text", "readable",
    "render_entries", "span", "zone_of",
]
