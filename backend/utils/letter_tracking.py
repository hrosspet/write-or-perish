"""First letters' reading record (experiment, dark behind COHORT_V1;
docs/experiments/FIRST-LETTERS.md, "The reading record").

Peter, 2026-12-07: "a detailed tracking of the initial user experience,
where did the user go, ideally at what timestamp": the letter opened,
the cards and links, the testimonials, the sign-in and as whom, the
choice at the end, and the private reflection's turns. Plus how far and
how long the letter was read, each visit, phone or computer, the site
the reader came from (host only), and on how many of the fourteen days
after the first reflection the person used Loore.

What is stored is a LetterEvent per thing that happened: a time, a kind,
who the reader was ("signed_out", "invited", "other"; the founder's own
openings are not recorded) and a small detail of allow-listed fields.
Three sources:

* the server, in the routes that already know (record): the letter
  fetched, Sign in with X started from it, the return from X and as
  whom, accepted, declined, the reflection started;
* the letter page, through one public endpoint for the invitation's code
  (accept_browser_events): allow-listed kinds, each detail checked (a
  link must be in the parts of this letter the reader may read, as for
  its cards; numbers are small), a cap on the batch, the body and the
  events per invitation;
* the Voice and Text pages of the reflection thread, signed in as the
  invited account (accept_reflection_signal): "Loore's reply heard to its
  end", "recording started", "a text draft started".

Never stored: anything anyone wrote or said (no text, no transcript, no
word count, no draft), an IP address, a user agent, a user id, a node id.
The reflection's turns and the days of use after it are counted when the
founder opens the timeline, from rows and times only, with the Activity
tab's own definitions (utils/activity: writes, asks, voice, an active
day).

Nothing here raises into a route: a failure is logged and the letter
goes on.
"""
import json
import logging
import re
from datetime import datetime, time, timedelta

from sqlalchemy import func, or_

from backend.extensions import db
from backend.models import CohortInvitation, LetterEvent, Node, User
from backend.utils import cohort as ch
from backend.utils.timefmt import iso_utc

logger = logging.getLogger(__name__)

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# Events kept per invitation, so that nobody holding a link can fill the
# table. A careful reader leaves a few dozen per visit.
MAX_EVENTS_PER_INVITATION = 2000
# Events in one request from the letter page, and the request's size.
MAX_BATCH_EVENTS = 25
MAX_BODY_BYTES = 8192
# How long before its request an event may have happened (the page sends
# its events in batches; a later "ago" is taken as the request's time).
MAX_AGO_MS = 3_600_000
# The most visible time one report may carry.
MAX_VISIBLE_SECONDS = 3600
# A link's key, a site's host, a note's name: their longest.
MAX_KEY_CHARS = 200
MAX_HOST_CHARS = 100
MAX_NOTE_CHARS = 64
# The most testimonial cards a letter is counted with.
MAX_QUOTES = 50
# The note on the letter page's own line before the part written for the
# person (A.218; the web app's PREPARED_NOTE and LETTER_LEAD_IN in
# components/cohort/letterLinks.js): it is never in the letter's text, so
# a letter with that part names it too.
PREPARED_NOTE = "prepared"
# The days after the first reflection whose use is counted.
DAYS_AFTER_REFLECTION = 14
# The reflection's turns listed one by one in the timeline (all are
# counted).
MAX_TURNS_LISTED = 200

READERS = ("signed_out", "invited", "other")

# Recorded by the server, never accepted from a browser.
SERVER_KINDS = ("opened", "sign_in_started", "signed_in", "accepted",
                "declined", "reflection_start", "reopened")
# The founder's own act on an invitation, recorded with the reader
# "founder" (his openings never are): the timeline says when he undid a
# Not for me.
FOUNDER_KINDS = ("reopened",)
# The letter page's own (POST /api/invitation/<code>/events).
BROWSER_KINDS = ("visit", "preview_shown", "note_opened", "link_clicked",
                 "quotes_seen", "quotes_more", "read_to", "visible",
                 "choice")
# The reflection's Voice and Text pages (POST /api/cohort/reflection/
# signals), the invited account only.
REFLECTION_KINDS = ("reply_heard", "recording_started", "draft_started")
# Each is one act of a signed-in person (and most happen once): never
# held back by the cap, so a full table still shows how it ended.
UNCAPPED_KINDS = ("signed_in", "accepted", "declined", "reflection_start",
                  "reopened")

# The parts of the letter page, top to bottom (the page names them).
PARTS = ("opening", "quotes", "opening_after", "personal", "cover",
         "private", "choices")

# Folded into their visit's line rather than listed one by one.
_VISIT_FIELDS = ("visit", "visible", "read_to", "quotes_seen")

# A user of record(): the signed-in user of the request.
CURRENT = object()


# ── Who is reading ──────────────────────────────────────────────────────

def _current_user():
    try:
        from flask_login import current_user
        if current_user and current_user.is_authenticated:
            return current_user._get_current_object()
    except Exception:  # noqa: BLE001 - no request: nobody signed in
        pass
    return None


def reader_of(inv, user):
    """"signed_out", "invited" (the account the invitation is for, or
    bound to), "other", or None for the founder (his own openings are not
    recorded)."""
    if user is None or not getattr(user, "id", None):
        return "signed_out"
    if ch.is_founder_of(inv, user):
        return None
    return "invited" if ch.invitation_is_for(inv, user) else "other"


def _room(inv_id):
    n = db.session.query(func.count(LetterEvent.id)).filter(
        LetterEvent.invitation_id == inv_id).scalar() or 0
    return max(0, MAX_EVENTS_PER_INVITATION - n)


def recording(inv):
    """Whether *inv* still gets a reading record: not once it is closed
    (the founder's Close, or the account that accepted it deleted)."""
    return inv is not None and inv.closed_at is None and ch.cohort_enabled()


def record(inv, kind, detail=None, *, user=CURRENT, reader=None,
           timeless=False):
    """Record *kind* on *inv* (a server event, or a reflection signal
    already checked). The reader is *reader*, else worked out from
    *user* (by default the request's); "founder" for his own Reopen.
    *timeless*: stored without a time (the reflection's signals). Nothing
    for the founder's reading, while COHORT_V1 is off, once the
    invitation is closed, or past the cap. Commits only its own row:
    call it after the route's own commit. Never raises; True when
    recorded."""
    if not recording(inv):
        return False
    try:
        if kind in FOUNDER_KINDS:
            reader = "founder"
        elif reader is None:
            reader = reader_of(inv, _current_user() if user is CURRENT
                               else user)
        if reader not in READERS and kind not in FOUNDER_KINDS:
            return False
        if kind not in UNCAPPED_KINDS and _room(inv.id) <= 0:
            return False
        db.session.add(LetterEvent(
            invitation_id=inv.id, at=None if timeless else datetime.utcnow(),
            kind=kind, reader=reader, detail=detail or None))
        db.session.commit()
        return True
    except Exception:  # noqa: BLE001 - the letter goes on without it
        logger.exception("Letter event %s not recorded for invitation %s",
                         kind, getattr(inv, "id", None))
        db.session.rollback()
        return False


def record_by_code(code, kind, detail=None, *, user=CURRENT):
    """record() for the invitation with *code*; nothing for a code that
    leads nowhere."""
    if not ch.cohort_enabled():
        return False
    try:
        inv = ch.invitation_by_code(code)
    except Exception:  # noqa: BLE001
        logger.exception("Letter event %s: invitation not looked up", kind)
        return False
    return record(inv, kind, detail, user=user)


# ── The letter's own links ──────────────────────────────────────────────

def preview_key(href):
    """A link's key as the letter page makes it (letterLinks.previewKey;
    utils/letter_assets.preview_key, the cards' own): the host without
    www./mobile., twitter.com as x.com, the path without a trailing
    slash, no query or fragment, X paths in lower case. None for anything
    but an http(s) URL."""
    from backend.utils.letter_assets import preview_key as card_key
    if not isinstance(href, str):
        return None
    return card_key(href.strip())


def letter_links(inv, user):
    """(link keys, note names) that *user* (None: signed out) may have
    met on *inv*'s letter: the links in the parts of it the caller may
    read (utils/cohort.letter_texts_for, the same parts the caller gets
    cards for, so the covered part's links are never among them for
    anyone else), the notes those parts name, and the links in the cards
    of those notes, and the note on the page's own line when the letter
    has a part for the person (PREPARED_NOTE). The founder's own letter
    is read, only to compare keys with it; nothing of it is stored."""
    from flask import current_app
    from backend.utils import letter_assets as la
    texts = ch.letter_texts_for(inv, user)
    # The cards' own reading of a letter's links and notes.
    keys, notes = la._keys_and_notes(texts)
    # The opening, then the part for the person (letter_texts_for): the
    # page's line, and its note, stand before that part when it has text.
    if len(texts) > 1 and (texts[1] or "").strip():
        notes.add(PREPARED_NOTE)
    cards = la.cards_for(la.preview_table(current_app.config), texts)
    for entry in cards["notes"].values():
        for item in entry.get("items") or []:
            key = preview_key(item.get("href"))
            if key:
                keys.add(key)
    return keys, notes


# ── The letter page's events ────────────────────────────────────────────

_HOST = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")


def _int(value, low, high):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if low <= value <= high else None


def _word(value, allowed):
    return value if isinstance(value, str) and value in allowed else None


def clean_host(value):
    """A site's host as the page sends it (lower case, no port), or None."""
    if not isinstance(value, str) or len(value) > MAX_HOST_CHARS:
        return None
    value = value.lower()
    return value if _HOST.match(value) else None


class _Letter:
    """The letter's links, read once per request and only when an event
    names one."""

    def __init__(self, inv, user):
        self.inv = inv
        self.user = user
        self._links = None

    def links(self):
        if self._links is None:
            try:
                self._links = letter_links(self.inv, self.user)
            except Exception:  # noqa: BLE001 - no links: nothing matches
                logger.exception("Letter links not read for invitation %s",
                                 self.inv.id)
                self._links = (set(), set())
        return self._links


def _visit(raw, letter, reader):
    device = _word(raw.get("device"), ("phone", "computer"))
    if device is None:
        return None
    return {"device": device, "from": clean_host(raw.get("from"))}


def _link(raw, letter):
    link = raw.get("link")
    if (not isinstance(link, str) or len(link) > MAX_KEY_CHARS
            or link not in letter.links()[0]):
        return None
    return link


def _preview_shown(raw, letter, reader):
    link = _link(raw, letter)
    return {"link": link} if link else None


def _link_clicked(raw, letter, reader):
    link = _link(raw, letter)
    if not link:
        return None
    where = _word(raw.get("where"), ("letter", "quote", "card"))
    return {"link": link, "where": where or "letter"}


def _note_opened(raw, letter, reader):
    note = raw.get("note")
    if (not isinstance(note, str) or len(note) > MAX_NOTE_CHARS
            or note not in letter.links()[1]):
        return None
    return {"note": note}


def _quotes_seen(raw, letter, reader):
    seen = _int(raw.get("seen"), 0, MAX_QUOTES)
    of = _int(raw.get("of"), 1, MAX_QUOTES)
    if seen is None or of is None or seen > of:
        return None
    return {"seen": seen, "of": of}


def _quotes_more(raw, letter, reader):
    via = _word(raw.get("via"), ("arrow", "scroll"))
    return {"via": via} if via else None


def _read_to(raw, letter, reader):
    part = _word(raw.get("part"), PARTS)
    pct = _int(raw.get("pct"), 0, 100)
    if part is None or pct is None:
        return None
    return {"part": part, "pct": pct}


def _visible(raw, letter, reader):
    seconds = _int(raw.get("seconds"), 1, MAX_VISIBLE_SECONDS)
    return {"seconds": seconds} if seconds else None


def _choice(raw, letter, reader):
    # The cards at the end are the invited account's.
    if reader != "invited":
        return None
    button = _word(raw.get("button"), ("voice", "text", "decline"))
    verb = _word(raw.get("verb"), ("reflect", "continue", "try_again"))
    if button is None:
        return None
    return {"button": button, "verb": verb or "reflect"}


_DETAIL_CHECKS = {
    "visit": _visit, "preview_shown": _preview_shown,
    "link_clicked": _link_clicked, "note_opened": _note_opened,
    "quotes_seen": _quotes_seen, "quotes_more": _quotes_more,
    "read_to": _read_to, "visible": _visible, "choice": _choice,
}
assert set(_DETAIL_CHECKS) == set(BROWSER_KINDS)


def clean_detail(kind, raw, letter, reader):
    """The detail kept for a browser event of *kind*: only the fields it
    allows, each checked; None refuses the event."""
    check = _DETAIL_CHECKS.get(kind)
    if check is None:
        return None
    return check(raw if isinstance(raw, dict) else {}, letter, reader)


def accept_browser_events(code, raw, user):
    """The letter page's batch for the invitation with *code*: {"events":
    [{"kind", "detail", "ago"}]} (``ago``: milliseconds before the
    request). Kinds outside BROWSER_KINDS, details that fail their check
    and a batch or body over the caps are dropped without a word; so is
    everything for a code that leads nowhere and for the founder. Returns
    how many were recorded. Never raises."""
    try:
        return _accept_browser_events(code, raw, user)
    except Exception:  # noqa: BLE001 - the letter goes on without it
        logger.exception("Letter events not recorded")
        db.session.rollback()
        return 0


def _accept_browser_events(code, raw, user):
    if not raw or len(raw) > MAX_BODY_BYTES:
        return 0
    inv = ch.invitation_by_code(code)
    if not recording(inv):
        return 0
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return 0
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list) or not events \
            or len(events) > MAX_BATCH_EVENTS:
        return 0
    reader = reader_of(inv, user)
    if reader is None:
        return 0
    room = _room(inv.id)
    letter = _Letter(inv, user)
    now = datetime.utcnow()
    rows = []
    for event in events:
        if len(rows) >= room:
            break
        if not isinstance(event, dict):
            continue
        kind = _word(event.get("kind"), BROWSER_KINDS)
        if kind is None:
            continue
        detail = clean_detail(kind, event.get("detail"), letter, reader)
        if detail is None:
            continue
        ago = _int(event.get("ago"), 0, MAX_AGO_MS) or 0
        rows.append(LetterEvent(invitation_id=inv.id, kind=kind,
                                reader=reader, detail=detail,
                                at=now - timedelta(milliseconds=ago)))
    # A batch kept and a batch refused take the same steps to here, and
    # both end with a commit. (What a reader can get kept is only ever
    # what that reader can read: clean_detail.)
    db.session.add_all(rows)
    db.session.commit()
    return len(rows)


# ── The reflection's Voice and Text pages ───────────────────────────────

def _reflection_of(user):
    """The live invitation *user* accepted, with its reflection begun,
    or None."""
    if user is None:
        return None
    inv = ch.invitation_for_user(user.id)
    if (not ch.is_live(inv) or inv.user_id != user.id
            or not inv.reflection_node_id):
        return None
    return inv


def in_reflection(user, node_id):
    """The invitation whose private reflection thread holds *node_id*,
    when it is *user*'s own (the account that accepted it); else None.
    Ids only."""
    if not isinstance(node_id, int) or isinstance(node_id, bool) \
            or node_id <= 0:
        return None
    inv = _reflection_of(user)
    if inv is None:
        return None
    from backend.utils.thread_tree import thread_root_of
    if thread_root_of([node_id]).get(node_id) != inv.reflection_node_id:
        return None
    root = db.session.query(Node.human_owner_id, Node.user_id,
                            Node.deleted_at).filter(
        Node.id == inv.reflection_node_id).first()
    if root is None or root.deleted_at is not None \
            or (root.human_owner_id or root.user_id) != user.id:
        return None
    return inv


def accept_reflection_signal(user, node_id, kind):
    """A signal from the reflection's Voice or Text page: recorded when
    *kind* is allow-listed and *node_id* is in *user*'s own reflection
    thread. Kept without a time and without the node id: only the turn
    of the person's it came before (their writes in the thread so far,
    plus one), so that nothing tells how long a turn took to say or type.
    Never raises."""
    if kind not in REFLECTION_KINDS:
        return False
    try:
        inv = in_reflection(user, node_id)
        rows = _reflection_rows(inv) if inv is not None else None
    except Exception:  # noqa: BLE001
        logger.exception("Reflection signal %s not checked", kind)
        db.session.rollback()
        return False
    if inv is None or rows is None:
        return False
    return record(inv, kind, {"turn": len(rows["writes"]) + 1},
                  reader="invited", timeless=True)


# ── Deletion ────────────────────────────────────────────────────────────

def delete_for_account(user_id, x_id=None):
    """The account an invitation is bound to, or was made for (its X
    id), is being deleted (account_deletion.delete_identity): every
    event of those invitations goes. Returns how many. The caller
    commits."""
    conds = [CohortInvitation.user_id == user_id]
    if x_id:
        conds.append(CohortInvitation.x_id == str(x_id))
    ids = [i for (i,) in db.session.query(CohortInvitation.id).filter(
        or_(*conds))]
    if not ids:
        return 0
    return LetterEvent.query.filter(
        LetterEvent.invitation_id.in_(ids)).delete(synchronize_session=False)


# ── The founder's timeline ──────────────────────────────────────────────

def _part_rank(read_to):
    if not read_to:
        return (-1, -1)
    part = read_to.get("part")
    return (PARTS.index(part) if part in PARTS else -1,
            read_to.get("pct") or 0)


def _further(a, b):
    """The further of two {part, pct}: the later part, and the larger
    share of the page read."""
    if not a:
        return dict(b) if b else None
    if not b:
        return a
    part = a["part"] if _part_rank(a)[0] >= _part_rank(b)[0] else b["part"]
    return {"part": part, "pct": max(a.get("pct") or 0, b.get("pct") or 0)}


def group_visits(events):
    """(visits, listed): each opening of the letter page (an "opened"
    event) starts a visit of its reader; the page's events of the same
    reader after it, until that reader's next opening, are its own. A
    visit carries the device and site of its "visit" event, its visible
    seconds, how far it was read and the testimonial cards seen. The
    listed events are the rest, each with its visit's number (or None),
    in time order."""
    visits, current, listed = [], {}, []
    for e in events:
        detail = e.detail or {}
        if e.kind in REFLECTION_KINDS:
            continue
        if e.kind == "opened":
            visit = {"n": len(visits) + 1, "at": iso_utc(e.at),
                     "reader": e.reader, "state": detail.get("state"),
                     "device": None, "from": None, "seconds": 0,
                     "read_to": None, "quotes": None}
            visits.append(visit)
            current[e.reader] = visit
            continue
        visit = (None if e.kind in ("signed_in",) + FOUNDER_KINDS
                 else current.get(e.reader))
        if e.kind in _VISIT_FIELDS:
            if visit is None:
                continue
            if e.kind == "visit" and visit["device"] is None:
                visit["device"] = detail.get("device")
                visit["from"] = detail.get("from")
            elif e.kind == "visible":
                visit["seconds"] += int(detail.get("seconds") or 0)
            elif e.kind == "read_to":
                visit["read_to"] = _further(visit["read_to"], detail)
            elif e.kind == "quotes_seen":
                seen = visit["quotes"]
                if seen is None or detail.get("seen", 0) > seen["seen"]:
                    visit["quotes"] = {"seen": detail.get("seen", 0),
                                       "of": detail.get("of", 0)}
            continue
        listed.append({"at": iso_utc(e.at), "kind": e.kind,
                       "reader": e.reader, "detail": detail,
                       "visit": visit["n"] if visit else None})
    return visits, listed


def _reflection_rows(inv):
    """The reflection thread's nodes below its root, as metadata rows
    (id, node_type, created_at, voice, failed, mine), alive ones only;
    None when there is no reflection of the account that accepted the
    invitation. No content column is read."""
    uid = inv.user_id
    if not uid or not inv.reflection_node_id:
        return None
    root = db.session.query(Node.human_owner_id, Node.user_id,
                            Node.deleted_at).filter(
        Node.id == inv.reflection_node_id).first()
    if root is None or root.deleted_at is not None \
            or (root.human_owner_id or root.user_id) != uid:
        return None
    from backend.utils.activity import voice_filters, write_filters
    from backend.utils.thread_tree import subtree_walk
    walk = subtree_walk([inv.reflection_node_id],
                        name="letter_reflection_walk")
    ids = [i for (i,) in db.session.query(walk.c.id).filter(
        walk.c.depth > 0).limit(ch.MAX_THREAD_NODES)]
    if not ids:
        return {"writes": [], "voice": set(), "replies": []}
    # The person's writes, by the Activity tab's definition.
    writes = db.session.query(Node.id, Node.created_at).filter(
        Node.id.in_(ids), *write_filters(uid)).all()
    voice = {i for (i,) in db.session.query(Node.id).filter(
        Node.id.in_(ids), *voice_filters(uid))}
    # Loore's replies the person asked for.
    replies = db.session.query(
        Node.id, Node.created_at, Node.llm_task_status).filter(
        Node.id.in_(ids), Node.node_type == "llm",
        Node.human_owner_id == uid, Node.deleted_at.is_(None)).all()
    return {"writes": writes, "voice": voice, "replies": replies}


def _to_minute(at):
    """A turn's time as the founder sees it: to the minute. To the
    second, beside the signals, it would tell how long a turn took to say
    or type."""
    return at.replace(second=0, microsecond=0) if at else None


def _signals_by_turn(signals):
    """{turn number: [kinds]} of the reflection's signals, in the order
    they came."""
    by_turn = {}
    for e in sorted(signals, key=lambda e: e.id or 0):
        turn = (e.detail or {}).get("turn")
        if isinstance(turn, int) and not isinstance(turn, bool) and turn > 0:
            by_turn.setdefault(turn, []).append(e.kind)
    return by_turn


def reflection_record(inv, signals=()):
    """The private reflection as the founder sees it: when it began, how
    many writes the person made in it (and how many recorded), Loore's
    replies, each turn's time to the minute, and the signals of its Voice
    and Text pages with the turn they came before (they keep no time).
    Signals of a turn not sent (yet) are ``next_turn``. Counts and coarse
    times only. None before it began."""
    if not inv.reflection_started_at:
        return None
    rows = _reflection_rows(inv)
    by_turn = _signals_by_turn(signals)
    turns = []
    writes = voice = replies = failed = 0
    if rows is not None:
        ordered = sorted(rows["writes"],
                         key=lambda r: (r.created_at or datetime.min, r.id))
        for n, r in enumerate(ordered, start=1):
            turns.append({"at": r.created_at, "by": "person", "n": n,
                          "voice": r.id in rows["voice"],
                          "signals": by_turn.get(n, [])})
        for r in rows["replies"]:
            not_written = r.llm_task_status in ("failed", "cancelled")
            at = r.created_at
            if r.id == inv.reflection_reply_node_id and at \
                    and at < inv.reflection_started_at:
                # The first message was made ahead (utils/
                # first_reflection): it opened when the person pressed.
                at = inv.reflection_started_at
            turns.append({"at": at, "by": "loore",
                          "failed": not_written})
            failed += 1 if not_written else 0
        writes = len(rows["writes"])
        voice = len(rows["voice"])
        replies = len(rows["replies"]) - failed
    # The turns as the first reflection's limit counts them (the answer to
    # "are you ready?" is no turn), and the limit while it applies: the
    # person's free period has not started (the Beta walk of 2026-12-12:
    # the row said "6 turns", every write, beside a limit of 5).
    from backend.utils import free_period
    person = db.session.get(User, inv.user_id) if inv.user_id else None
    counted = (free_period.turns_on_record(person, inv.reflection_node_id, inv)
               if rows is not None else 0)
    limit = (free_period.turn_limit()
             if person is not None and person.free_period_source
             and person.free_period_started_at is None else None)
    # Ordered by the real times, shown to the minute.
    turns.sort(key=lambda t: (t["at"] or datetime.min, t["by"]))
    listed = [{**t, "at": iso_utc(_to_minute(t["at"]))}
              for t in turns[:MAX_TURNS_LISTED]]
    later = [k for turn, kinds in sorted(by_turn.items()) if turn > writes
             for k in kinds]
    return {
        "started_at": iso_utc(inv.reflection_started_at),
        # The thread is gone (the person deleted it, or their content).
        "thread_gone": rows is None,
        "writes": writes, "voice": voice, "replies": replies,
        "failed_replies": failed,
        "counted_turns": counted, "turn_limit": limit,
        "turns": listed, "turns_cut": len(turns) > len(listed),
        "next_turn": ({"n": writes + 1, "signals": later}
                      if later and rows is not None else None),
    }


def after_reflection(inv, now=None):
    """On how many of the DAYS_AFTER_REFLECTION days after the day of the
    first reflection the person used Loore, by the Activity tab's own
    measure (utils/activity: an active day has a write or an ask; UTC
    days), with its writes, asks and voice and a strip of those days.
    Counted now, never stored. None before the first reflection or
    without the account."""
    if not inv.reflection_started_at or not inv.user_id:
        return None
    user = db.session.get(User, inv.user_id)
    if user is None:
        return None
    from backend.utils.activity import active_days_of, user_day_counts
    first = inv.reflection_started_at.date() + timedelta(days=1)
    start = datetime.combine(first, time.min)
    until = start + timedelta(days=DAYS_AFTER_REFLECTION)
    writes, asks, voice = user_day_counts(user.id, start, until)
    today = (now or datetime.utcnow()).date()
    passed = max(0, min(DAYS_AFTER_REFLECTION,
                        (today - inv.reflection_started_at.date()).days))
    days = [(first + timedelta(days=i)).isoformat()
            for i in range(DAYS_AFTER_REFLECTION)]
    return {
        "from": first.isoformat(),
        "days": DAYS_AFTER_REFLECTION,
        "days_passed": passed,
        "active_days": len(active_days_of(writes, asks)),
        "writes": sum(writes.values()),
        "asks": sum(asks.values()),
        "voice": sum(voice.values()),
        "strip": [{"d": d, "w": writes.get(d, 0), "a": asks.get(d, 0),
                   "v": voice.get(d, 0), "later": i >= passed}
                  for i, d in enumerate(days)],
        # The account's line in the Activity tab.
        "username": user.username,
    }


def summary(inv, events, reflection=None):
    """The invitation's line in Admin -> Cohorts: how often the letter
    was opened (and by whom), how far it was read and for how long (by
    reader: before the sign-in is "signed_out", after it "invited"),
    the sign-in, the choice at the end, the links and cards, and the
    reflection's writes."""
    visits, listed = group_visits(events)
    opened_by = {r: 0 for r in READERS}
    seconds = {r: 0 for r in READERS}
    read_to = None
    quotes = None
    for v in visits:
        opened_by[v["reader"]] += 1
        seconds[v["reader"]] += v["seconds"]
        if v["reader"] != "other":
            read_to = _further(read_to, v["read_to"])
        if v["quotes"] and (quotes is None
                            or v["quotes"]["seen"] > quotes["seen"]):
            quotes = v["quotes"]
    kinds = [e["kind"] for e in listed]
    sign_in = {
        "started": kinds.count("sign_in_started"),
        "invited": any(e["reader"] == "invited" for e in listed)
        or opened_by["invited"] > 0 or bool(inv.claimed_at),
        "other": sum(1 for e in listed
                     if e["kind"] == "signed_in" and e["reader"] == "other"),
    }
    # The choice as it stands now: the founder's Reopen undoes a "Not for
    # me" (also one given after acceptance), so after it there is no
    # choice until a new one; the record keeps both.
    chose, reopened = None, False
    for e in listed:
        if e["kind"] == "reopened":
            if chose == "decline":
                chose, reopened = None, True
            continue
        if e["reader"] != "invited":
            continue
        if e["kind"] == "choice":
            chose, reopened = e["detail"].get("button"), False
        elif e["kind"] == "declined":
            chose, reopened = "decline", False
        elif e["kind"] == "reflection_start":
            chose, reopened = e["detail"].get("mode") or chose, False
    if inv.declined_at:
        chose, reopened = "decline", False
    elif chose == "decline" and inv.declined_at is None:
        # Reopened with no event of it (the record was full, say).
        chose, reopened = None, True
    previews = {e["detail"].get("link") for e in listed
                if e["kind"] == "preview_shown"}
    previews |= {"note:" + str(e["detail"].get("note")) for e in listed
                 if e["kind"] == "note_opened"}
    return {
        "opened": len(visits),
        "opened_by": opened_by,
        "last_opened_at": visits[-1]["at"] if visits else None,
        "read_to": read_to,
        "seconds": seconds,
        "sign_in": sign_in,
        "chose": chose,
        "reopened": reopened,
        "previews": len(previews),
        "clicks": kinds.count("link_clicked"),
        "quotes": quotes,
        "writes": reflection["writes"] if reflection else None,
        "voice": reflection["voice"] if reflection else None,
        # The turns as the limit counts them, and the limit (the setting,
        # FIRST_REFLECTION_TURNS) while it applies, else None.
        "turns": reflection["counted_turns"] if reflection else None,
        "turn_limit": reflection["turn_limit"] if reflection else None,
    }


def _events_of(inv_ids):
    by_inv = {i: [] for i in inv_ids}
    if not inv_ids:
        return by_inv
    for e in (LetterEvent.query.filter(
            LetterEvent.invitation_id.in_(list(inv_ids)))
            # The reflection's signals have no time; they are ordered by
            # their turn, apart (reflection_record).
            .order_by(LetterEvent.at.asc(), LetterEvent.id.asc())):
        by_inv[e.invitation_id].append(e)
    return by_inv


def cohort_summaries(cohort):
    """{invitation id: summary} for every invitation of *cohort*."""
    invs = CohortInvitation.query.filter_by(cohort_id=cohort.id).all()
    events = _events_of([i.id for i in invs])
    out = {}
    for inv in invs:
        reflection = reflection_record(inv)
        out[inv.id] = summary(inv, events[inv.id], reflection)
    return out


def timeline(inv, now=None):
    """Everything the founder sees of one invitation: its line, its
    visits, the events in time order, the reflection and the days after
    it."""
    events = _events_of([inv.id])[inv.id]
    signals = [e for e in events if e.kind in REFLECTION_KINDS]
    reflection = reflection_record(inv, signals)
    visits, listed = group_visits(events)
    return {
        "invitation_id": inv.id,
        "summary": summary(inv, events, reflection),
        "visits": visits,
        "events": listed,
        "reflection": reflection,
        "after_reflection": after_reflection(inv, now),
        "cap": MAX_EVENTS_PER_INVITATION,
        "full": len(events) >= MAX_EVENTS_PER_INVITATION,
    }
