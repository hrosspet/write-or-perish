"""Alchemical Mode (A.230, ALCHEMY_V1; docs/ALCHEMICAL-MODE.md): Loore walks
one person through one book over months, one passage at a time.

This module holds the rules that no model decides: who is let in, what a
walk, a step and a lock are. The guide's instructions are in
utils/alchemy_guide, its tools in utils/alchemy_meeting, the person's own
instructions in utils/alchemy_instructions, a person's own material in
utils/alchemy_own.

What a person writes before the start, the guide's note and why a lock is
open can tell about their health: they are stored encrypted, shown to the
person, given to the guide, and named nowhere else (no log, error, email or
admin page). Every error raised here carries a sentence for the page and
nothing about the person.
"""
import re
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import (
    AlchemyPassage, AlchemyPath, AlchemySource, AlchemyStep, Node,
    NodeContextArtifact, User, UserArtifact,
)

# ── Heuristics (docs/ALCHEMICAL-MODE.md, "Heuristics introduced") ───────
# A person's message counts as talking about the open try when it comes in
# another meeting, or this long after the try was given in the same one.
TALKED_AFTER = timedelta(hours=4)
# Pairs and meetings the page gets, newest first.
PAIRS_SHOWN = 200
MEETINGS_SHOWN = 30
# The short practices of a book, and how long the name in front of their
# card may be.
SHORT_SECTION = "1000"
SHORT_NAME_CHARS = 80
# The person's own words, as one instruction.
MY_WORDS_MAX = 1000
# What they write before the start, and the guide's note for next time.
ABOUT_ME_MAX = 5000
NOTE_MAX = 600
# The person changes that note as they read it, with names in the place of
# keys: up to this long, whatever is stored.
NOTE_SHOWN_MAX = 5000
# Why a lock was opened or closed, one sentence.
BECAUSE_MAX = 300

PROMPT_KEY = "alchemy"
# The pin (NodeContextArtifact) that says which path a meeting belongs to.
PIN_TYPE = "alchemy_path"
INSTRUCTIONS_KIND = "my-instructions"


class AlchemyRefused(Exception):
    """A request the mode does not take: a sentence for the page and an
    HTTP status."""

    def __init__(self, message, status=400, code=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


# ── Who is let in ───────────────────────────────────────────────────────

def _config(config=None):
    if config is not None:
        return config
    from flask import current_app
    return current_app.config


def alchemy_allowed(user, config=None):
    """Whether *user* has the mode: ALCHEMY_V1 on, and an admin, one of
    ALCHEMY_USER_IDS, or anybody while ALCHEMY_FOR_ALL is on."""
    cfg = _config(config)
    if user is None or not cfg.get("ALCHEMY_V1"):
        return False
    return bool(cfg.get("ALCHEMY_FOR_ALL")
                or getattr(user, "is_admin", False)
                or getattr(user, "id", None) in (
                    cfg.get("ALCHEMY_USER_IDS") or ()))


def user_payload_fields(user):
    """What /api/dashboard/user says about the mode: nothing at all to a
    person who is not let in."""
    return {"alchemy_available": True} if alchemy_allowed(user) else {}


def source_offered(source, user):
    """Whether *user* may walk through *source*: their own material, or a
    ready book its author agreed to. A "private_trial" is for admins only,
    whatever the other flags say."""
    if source is None or source.deleted_at is not None:
        return False
    if source.owner_id is not None:
        return source.owner_id == user.id
    if source.status != "ready":
        return False
    if source.licence_state in ("agreed", "open"):
        return True
    return bool(getattr(user, "is_admin", False))


def sources_for(user):
    """The books *user* is offered, then their own material, oldest
    first."""
    rows = AlchemySource.live().filter(
        db.or_(AlchemySource.owner_id.is_(None),
               AlchemySource.owner_id == user.id)
    ).order_by(AlchemySource.id).all()
    rows = [s for s in rows if source_offered(s, user)]
    return sorted(rows, key=lambda s: s.owner_id is not None)


# ── Paths ───────────────────────────────────────────────────────────────

def _lock_account(user_id):
    """One start of an account at a time."""
    User.query.filter_by(id=user_id).with_for_update().populate_existing() \
        .one()


def path_of(user_id, path_id):
    """The person's own path, or None."""
    return AlchemyPath.query.filter_by(id=path_id, user_id=user_id).first()


def paths_of(user_id):
    """The person's paths, the one changed last first, ended ones after
    the others."""
    rows = AlchemyPath.query.filter_by(user_id=user_id).order_by(
        AlchemyPath.updated_at.desc(), AlchemyPath.id.desc()).all()
    return sorted(rows, key=lambda p: p.state == "ended")


def _instructions_kind(user_id, source):
    """The artifact a walk through *source* writes into: "my-instructions"
    for the first source, "my-instructions-<slug>" for another one."""
    taken = {p.source_id: p.instructions_kind for p in AlchemyPath.query.filter(
        AlchemyPath.user_id == user_id,
        AlchemyPath.instructions_kind.isnot(None))}
    if source.id in taken:
        return taken[source.id]
    if INSTRUCTIONS_KIND not in taken.values():
        return INSTRUCTIONS_KIND
    return f"{INSTRUCTIONS_KIND}-{source.slug}"[:48]


def _already_walking(user_id, source_id):
    return AlchemyPath.query.filter_by(
        user_id=user_id, source_id=source_id,
        state="active").first() is not None


def start_path(user, source, about_me=""):
    """Begin the walk of *user* through *source*, with what they wrote
    before the start. The caller commits."""
    _lock_account(user.id)
    if _already_walking(user.id, source.id):
        raise AlchemyRefused(
            "You are already walking through this one. Reload the page.",
            409)
    now = datetime.utcnow()
    path = AlchemyPath(
        user_id=user.id, source_id=source.id, state="active",
        instructions_kind=_instructions_kind(user.id, source),
        started_at=now, updated_at=now)
    path.locks = {}
    path.about_me = about_me
    db.session.add(path)
    db.session.flush()
    return path


def set_texts(path, about_me=None, note=None):
    """The person's change of what they wrote before the start, and of the
    guide's note for next time; None leaves one as it is, "" empties
    it."""
    if about_me is not None:
        path.about_me = about_me
    if note is not None:
        path.note, path.note_meeting_id = note, None
    path.updated_at = datetime.utcnow()


def leave_note(path, meeting_id, text):
    """The guide's note for the next meeting; it replaces the last one."""
    path.note, path.note_meeting_id = text, meeting_id


def note_for_person(path):
    """The note as the person reads it: a passage's key, which only the
    guide knows, reads as the passage's name. Only a word with a letter
    and a digit is looked up: another key could be an ordinary word."""
    note = path.note or ""
    words = {w.rstrip("._-") for w in re.findall(
        r"[A-Za-z0-9][A-Za-z0-9._-]*", note)}
    words = {w for w in words if re.search(r"\d", w)
             and re.search(r"[A-Za-z]", w)}
    names = {p.key: " ".join((passage_name(p) or "").split())
             for p in AlchemyPassage.query.filter(
                 AlchemyPassage.source_id == path.source_id,
                 AlchemyPassage.key.in_(words))} if words else {}
    names = {key: name for key, name in names.items() if name}
    if not names:
        return note
    keys = "|".join(re.escape(k) for k in sorted(names, key=len,
                                                 reverse=True))
    note = re.sub(
        rf"(?<![\w.-])(\[|`)?({keys})(?(1)[\]`])(?![\w-]|\.\w)",
        lambda m: names[m.group(2)], note)
    for name in set(names.values()):
        # "the bench (x001)" was the name with its key: once is enough.
        n = re.escape(name)
        note = re.sub(rf"{n}(?:\s*\([\"“]?{n}[\"”]?\)"
                      rf"|\s*[,:]?\s+[\"“]?{n}[\"”]?)",
                      lambda m, name=name: name, note, flags=re.IGNORECASE)
    return note


def set_state(path, state):
    """The person's own change on the page: "ended", or "active" again."""
    if state not in ("active", "ended"):
        raise AlchemyRefused("Unknown state.")
    if state == path.state:
        return
    if state == "active":
        _lock_account(path.user_id)
        if _already_walking(path.user_id, path.source_id):
            raise AlchemyRefused(
                "You are already walking through this one. Reload the "
                "page.", 409)
    path.state, path.updated_at = state, datetime.utcnow()


def delete_path(path):
    """The walk, its steps, its texts and its locks go at once; the threads
    and My instructions are the person's and stay."""
    AlchemyStep.query.filter_by(path_id=path.id).delete(
        synchronize_session=False)
    NodeContextArtifact.query.filter_by(
        artifact_type=PIN_TYPE, artifact_id=path.id).delete(
        synchronize_session=False)
    db.session.delete(path)


# ── Locks ───────────────────────────────────────────────────────────────

def source_locks(source):
    """The locks of a book, {name: {title, why, opens_when}}, in its own
    order. A person's own material has none."""
    return (source.locks or {}) if source is not None else {}


def is_locked(passage, path):
    """Whether *passage* has a lock that is closed for this person: every
    lock is, until set_lock opened it."""
    return bool(passage.lock) and not (
        path.locks.get(passage.lock) or {}).get("open")


def set_lock(path, name, open_, because, meeting_id):
    """Open or close one lock of the path's book for this person. Returns
    False when it already was as asked: then the day and the reason of the
    first time stay. The state from before the meeting that changed it is
    kept beside it, for the prompt of that meeting."""
    from backend.utils.timefmt import iso_utc
    locks = dict(path.locks)
    was = locks.get(name)
    if bool(was and was.get("open")) == open_:
        return False
    if was is not None and was.get("meeting") == meeting_id:
        before = was.get("before")
    else:
        before = {k: was.get(k) for k in ("open", "since", "because")} \
            if was is not None else None
    locks[name] = {"open": open_, "since": iso_utc(datetime.utcnow()),
                   "because": because, "meeting": meeting_id,
                   "before": before}
    path.locks = locks
    return True


def locks_payload(path):
    """The book's locks as they are for this person, for the page."""
    states = path.locks
    out = []
    for name, lock in source_locks(path.source).items():
        state = states.get(name) or {}
        out.append({"name": name, "title": lock["title"],
                    "why": lock["why"], "opens_when": lock["opens_when"],
                    "open": bool(state.get("open")),
                    "since": state.get("since"),
                    "because": state.get("because")})
    return out


# ── Passages ────────────────────────────────────────────────────────────

def letters(text):
    """*text* without case, punctuation and line breaks, to compare."""
    return re.sub(r"[\W_]+", " ", text or "").strip().lower()


def is_short(passage):
    """One of a book's short practices: section 1000 of its folder."""
    return passage.section == SHORT_SECTION


def passage_name(passage):
    """What a passage is called on the page and in the document: its
    section, and for a short practice, which all share one section, the
    name its card begins with ("name: what it is in plain words")."""
    if is_short(passage):
        name, colon, _ = ((passage.card or {}).get("gist") or "").partition(
            ": ")
        if colon and 0 < len(name) <= SHORT_NAME_CHARS:
            return name
    return passage.section_title


# ── Steps ───────────────────────────────────────────────────────────────

def open_tries(path):
    """The steps the person is trying something from, newest first."""
    return AlchemyStep.query.options(
        db.joinedload(AlchemyStep.passage)).filter_by(
        path_id=path.id, state="trying").order_by(
        AlchemyStep.try_from.desc(), AlchemyStep.id.desc()).all()


def record_opened(path, passage, node_id, meeting_id):
    """The step of a passage opened in a meeting: a second opening in the
    same meeting is the same step. The person meets the passage when a
    reply speaks of it (record_told) or a tool concerns it."""
    step = AlchemyStep.query.filter_by(
        path_id=path.id, passage_id=passage.id,
        meeting_id=meeting_id).first()
    if step is None:
        step = AlchemyStep(
            path_id=path.id, user_id=path.user_id, passage_id=passage.id,
            node_id=node_id, meeting_id=meeting_id,
            shown_at=datetime.utcnow(), state="opened")
        db.session.add(step)
        db.session.flush()
    return step


def speaks_of(text, passage):
    """Whether a reply's *text* links to *passage*, names it, or gives one
    of its lines to show."""
    link = passage.link
    if link and re.search(re.escape(link) + r"(?![\w%/#?&=~+-]|\.\w)", text):
        return True
    # Addresses hold words of other passages' names.
    said = f" {letters(re.sub(r'https?://[^\s)]+', ' ', text))} "
    return any(f" {part} " in said for part in (
        letters(passage_name(passage)),
        *(letters(show["words"]) for show in passage.shows or []))
        if part)


def record_told(path, node_id, meeting_id, text):
    """The reply *node_id* says *text* to the person: the passages it
    speaks of, of those the guide opened and had not told them about, are
    met now. One opened in an earlier meeting too, unless it has its place
    on their page already. One that is not for them stays set aside: only
    they bring it back (bring_back), or take something from it."""
    opened = AlchemyStep.query.options(
        db.joinedload(AlchemyStep.passage)).filter(
        AlchemyStep.path_id == path.id, AlchemyStep.state == "opened",
        AlchemyStep.passage_id.isnot(None)).order_by(AlchemyStep.id).all()
    if not opened:
        return
    states = {s.passage_id: s.state for s in _pair_steps(path)}
    for step in opened:
        here = step.meeting_id == meeting_id
        state = states.get(step.passage_id)
        if (state == "set_aside" or (state and not here)
                or not speaks_of(text, step.passage)):
            continue
        if not here:   # this meeting's own step, as when it is opened here
            step = record_opened(path, step.passage, node_id, meeting_id)
        if step.state == "opened":
            step.state, step.shown_at = "met", datetime.utcnow()


def record_found(path, passage, node_id, meeting_id, words):
    """The person had found this by themselves. Words they have for the
    passage already are theirs and stay. Returns (step, whether *words*
    were written)."""
    step = AlchemyStep.query.filter(
        AlchemyStep.path_id == path.id, AlchemyStep.passage_id == passage.id,
        AlchemyStep.my_words_stored.isnot(None)).order_by(
        AlchemyStep.id.desc()).first()
    kept = step is not None
    if step is None:
        step = record_opened(path, passage, node_id, meeting_id)
        step.set_my_words(words, path.data_key())
        step.my_words_at = datetime.utcnow()
    step.found_before = True
    if step.state != "trying":
        step.state = "mine"
    return step, not kept


def record_words(path, passage, node_id, meeting_id, words, old_words):
    """A line of My instructions was written in a meeting: the pair of
    *passage* (None: it came from none) holds the person's *words* too. A
    pair that held the line it replaced, *old_words*, gets the new words,
    or none when the line was crossed out or is about another passage
    now."""
    from backend.utils.alchemy_instructions import key_of
    now, key = datetime.utcnow(), path.data_key()

    def write(step, value):
        step.set_my_words(value, key)
        step.my_words_at = now if value else None
        if step.state != "trying":
            step.state = "mine" if value else "met"

    held = AlchemyStep.query.filter(
        AlchemyStep.path_id == path.id,
        AlchemyStep.my_words_stored.isnot(None)).order_by(
        AlchemyStep.id.desc()).all()
    if old_words:
        for step in held:
            if key_of(step.my_words) == key_of(old_words):
                write(step, words if words and passage is None else None)
    if passage is not None and words:
        step = next((s for s in held if s.passage_id == passage.id), None)
        write(step or record_opened(path, passage, node_id, meeting_id),
              words)


def record_try(path, passage, node_id, meeting_id, text, minutes,
               stop_when):
    """Something to try. Others stay open beside it; an earlier one from
    the same passage gives way to it."""
    now = datetime.utcnow()
    step = record_opened(path, passage, node_id, meeting_id)
    for other in open_tries(path):
        if other.passage_id == passage.id and other.id != step.id:
            other.state = "mine" if other.my_words_stored else "met"
    step.set_attempt({"text": text, "minutes": minutes,
                      "stop_when": stop_when}, path.data_key())
    step.try_from, step.talked_at = now, None
    step.state = "trying"
    return step


def set_aside(path, passage):
    """The page's "Not for me", said in a meeting: *passage* is set aside
    in every meeting it was opened in, where the page can bring it back,
    and nothing is being tried from it any more. A pair with words of their
    own stays, as on the page, which has no such button there. One the
    guide only opened goes straight among what is set aside. Returns (the
    pair's step, or None when there is none; whether it left the page)."""
    steps = AlchemyStep.query.filter_by(
        path_id=path.id, passage_id=passage.id).order_by(
        AlchemyStep.id.desc()).all()
    if not steps:
        return None, False
    pair = next((s for s in _pair_steps(path)
                 if s.passage_id == passage.id), steps[0])
    leaves = not pair.my_words_stored and pair.state != "set_aside"
    for step in steps:
        if not step.my_words_stored:
            step.state = "set_aside"
        elif step.state == "trying":
            step.state = "mine"
    return pair, leaves


def bring_back(step):
    """The person wants what was set aside back on their page."""
    for one in AlchemyStep.query.filter_by(
            path_id=step.path_id, passage_id=step.passage_id,
            state="set_aside") if step.passage_id else ():
        one.state = "mine" if one.my_words_stored else "met"
    step.state = "mine" if step.my_words_stored else "met"


def note_message(path, meeting_id, at):
    """A message of the person at *at* in the meeting *meeting_id*: what
    they are trying is talked about when the message comes in a later
    meeting, or long enough after it in the same one. Returns how many
    were marked now."""
    marked = 0
    for step in open_tries(path):
        if (step.talked_at is not None or step.try_from is None
                or at < step.try_from):
            continue
        if (step.meeting_id == meeting_id
                and at - step.try_from < TALKED_AFTER):
            continue
        step.talked_at = at
        marked += 1
    return marked


# ── Meetings ────────────────────────────────────────────────────────────

def meeting_path(node_chain, user_id):
    """(the meeting's first entry, its path) for a thread, or (None, None)
    when it is no meeting. The path is None when the walk was deleted or
    is not *user_id*'s. A chain holds one such entry at most: Loore adds
    the guide's prompt at the start of a thread only."""
    entry = next((n for n in node_chain
                  if hasattr(n, "get_prompt_key")
                  and n.get_prompt_key() == PROMPT_KEY), None)
    if entry is None:
        return None, None
    pin = NodeContextArtifact.query.filter_by(
        node_id=entry.id, artifact_type=PIN_TYPE).first()
    path = path_of(user_id, pin.artifact_id) if pin is not None else None
    return entry, path


def source_id_of_meeting(entry_id):
    """The id of the source a meeting is about, by its first entry, or
    None: metadata only."""
    row = (db.session.query(AlchemyPath.source_id)
           .join(NodeContextArtifact,
                 NodeContextArtifact.artifact_id == AlchemyPath.id)
           .filter(NodeContextArtifact.node_id == entry_id,
                   NodeContextArtifact.artifact_type == PIN_TYPE).first())
    return row[0] if row is not None else None


def meeting_ready(user, path):
    """Raises AlchemyRefused unless a new meeting may begin on *path*."""
    if path is None or not alchemy_allowed(user):
        raise AlchemyRefused("Not found", 404)
    if path.state == "ended":
        raise AlchemyRefused("This walk has ended. Begin again first.", 409)
    if (not source_offered(path.source, user)
            or path.source.status != "ready"):
        raise AlchemyRefused("This book is not here any more.", 409)


def pin_meeting(entry, path):
    """Say on a meeting's first entry which path it belongs to."""
    db.session.add(NodeContextArtifact(
        node_id=entry.id, artifact_type=PIN_TYPE, artifact_id=path.id))


def start_meeting(user_id, path, ai_usage):
    """The first entry of a meeting: empty, private, under the guide's
    prompt, pinned to *path*. The caller hangs the person's first message
    under it and commits."""
    from backend.utils.session_helpers import create_agentic_root
    entry = create_agentic_root(user_id, PROMPT_KEY, "private", ai_usage)
    pin_meeting(entry, path)
    path.updated_at = datetime.utcnow()   # the walk the page opens with
    return entry


def named_walk(user, value):
    """The id in a recording's request, when it names a walk of *user* who
    is let in; else None. Kept with the recording's draft."""
    if (not isinstance(value, int) or isinstance(value, bool)
            or not 0 < value < 2 ** 31 or not alchemy_allowed(user)):
        return None
    path = path_of(user.id, value)
    return path.id if path is not None else None


def start_voice_meeting(user_id, path_id, ai_usage):
    """The first entry of the new Voice thread a recording starts, as
    start_meeting, or None for an ordinary one: no walk was named, or none
    can meet now (ended, gone). The recording is never refused for
    it; the thread then gets the Voice prompt."""
    if path_id is None:
        return None
    path = path_of(user_id, path_id)
    try:
        meeting_ready(User.query.get(user_id), path)
    except AlchemyRefused:
        return None
    return start_meeting(user_id, path, ai_usage)


TITLE_CHARS = 60


def _first_words(text):
    text = " ".join((text or "").split())
    if len(text) <= TITLE_CHARS:
        return text
    return text[:TITLE_CHARS].rsplit(" ", 1)[0] + "…"


def meetings_payload(path):
    """The path's meetings, newest first: each is named by the person's
    first words in it."""
    from backend.utils.encryption import prefetch_deks
    from backend.utils.timefmt import iso_utc
    entries = (Node.query.join(NodeContextArtifact,
                               NodeContextArtifact.node_id == Node.id)
               .filter(NodeContextArtifact.artifact_type == PIN_TYPE,
                       NodeContextArtifact.artifact_id == path.id,
                       Node.user_id == path.user_id,
                       Node.deleted_at.is_(None))
               .order_by(Node.created_at.desc(), Node.id.desc())
               .limit(MEETINGS_SHOWN).all())
    first = {}
    for child in Node.query.filter(
            Node.parent_id.in_([e.id for e in entries]),
            Node.node_type == "user", Node.deleted_at.is_(None)
    ).order_by(Node.id.desc()) if entries else ():
        first[child.parent_id] = child
    prefetch_deks([n.content for n in first.values() if n.content])
    out = []
    for entry in entries:
        message = first.get(entry.id)
        if message is None:
            continue   # opened and nothing said
        out.append({"node_id": message.id, "at": iso_utc(entry.created_at),
                    "title": _first_words(message.get_content())})
    return out


# ── The page ────────────────────────────────────────────────────────────

def source_payload(source):
    return {"id": source.id, "title": source.title, "author": source.author,
            "url": source.url, "kind": source.kind, "status": source.status,
            "status_text": source.status_text,
            "warnings": source.warnings or "",
            "warnings_url": source.warnings_url}


def _place(step):
    from backend.utils.alchemy_instructions import place_of
    return place_of(step.passage)


def trying_payload(step):
    from backend.utils.timefmt import iso_utc
    attempt = step.attempt or {}
    return {"step_id": step.id, "text": attempt.get("text"),
            "minutes": attempt.get("minutes"),
            "stop_when": attempt.get("stop_when"),
            "since": iso_utc(step.try_from), **_place(step)}


def _pair_steps(path):
    """The passages the person met, newest first, one step per passage:
    the one that holds their words, else the latest."""
    steps = AlchemyStep.query.options(
        db.joinedload(AlchemyStep.passage)).filter(
        AlchemyStep.path_id == path.id,
        AlchemyStep.state != "opened").order_by(
        AlchemyStep.shown_at.desc(), AlchemyStep.id.desc()).all()
    chosen, order = {}, []
    for step in steps:
        key = step.passage_id or f"step {step.id}"
        if key not in chosen:
            chosen[key] = step
            order.append(key)
        elif step.my_words_stored and not chosen[key].my_words_stored:
            chosen[key] = step
    return [chosen[key] for key in order]


def pairs_payload(path):
    """The pairs of the page (_pair_steps). While a passage's lock is
    closed its words stay out, and its link is there; ``locked`` says that
    this is why (a passage can also have no line to show). A line that is
    only the passage's name is left out: the name is there as the link."""
    from backend.utils.timefmt import iso_utc
    out = []
    for step in _pair_steps(path)[:PAIRS_SHOWN]:
        locked = step.passage is not None and is_locked(step.passage, path)
        shows = (step.passage.shows or [] if step.passage is not None
                 and not locked else [])
        place = _place(step)
        out.append({
            "step_id": step.id,
            "book_words": next(
                (s["words"] for s in shows if letters(s["words"])
                 != letters(place["section_title"])), ""),
            **place,
            "my_words": step.my_words or "",
            "at": iso_utc(step.shown_at), "state": step.state,
            "found_before": step.found_before, "locked": locked})
    return out


def path_payload(path):
    from backend.utils.timefmt import iso_utc
    return {
        "id": path.id, "source_id": path.source_id, "state": path.state,
        "started_at": iso_utc(path.started_at),
        "about_me": path.about_me or "",
        "note": note_for_person(path),
        "locks": locks_payload(path),
        "trying": ([trying_payload(s) for s in open_tries(path)]
                   if path.state == "active" else []),
        "pairs": pairs_payload(path),
        "meetings": meetings_payload(path),
        "instructions_kind": path.instructions_kind,
    }


# ── Deleting a source ───────────────────────────────────────────────────

def delete_source_rows(source_ids):
    """Delete sources with everything that hangs off them: the steps and
    walks through them, their passages. Ids only; the caller commits."""
    source_ids = list(source_ids)
    if not source_ids:
        return 0
    path_ids = [i for (i,) in db.session.query(AlchemyPath.id).filter(
        AlchemyPath.source_id.in_(source_ids))]
    if path_ids:
        AlchemyStep.query.filter(AlchemyStep.path_id.in_(path_ids)).delete(
            synchronize_session=False)
        NodeContextArtifact.query.filter(
            NodeContextArtifact.artifact_type == PIN_TYPE,
            NodeContextArtifact.artifact_id.in_(path_ids)).delete(
            synchronize_session=False)
        AlchemyPath.query.filter(AlchemyPath.id.in_(path_ids)).delete(
            synchronize_session=False)
    AlchemyPassage.query.filter(
        AlchemyPassage.source_id.in_(source_ids)).delete(
        synchronize_session=False)
    return AlchemySource.query.filter(
        AlchemySource.id.in_(source_ids)).delete(synchronize_session=False)


def purge_deleted_sources(cutoff):
    """The daily cleanup: own material deleted before *cutoff*, with the
    walks through it. The caller commits."""
    gone = [i for (i,) in db.session.query(AlchemySource.id).filter(
        AlchemySource.deleted_at.isnot(None),
        AlchemySource.deleted_at <= cutoff)]
    return delete_source_rows(gone)


def instructions_artifact(path):
    """The latest version of the person's own instructions, or None."""
    return UserArtifact.latest_for(path.user_id, path.instructions_kind)


# ── The person's data download ──────────────────────────────────────────

EXPORT_HEADING = "# Alchemical Mode"


def _long_day(at):
    from backend.utils.alchemy_instructions import day
    return day(at) if at else "unknown"


def iter_export(user):
    """The download's part about Alchemical Mode: the person's walks with
    what they wrote, what they tried and their words, and the names of their
    own material. Nothing when there is none, and nothing of material they
    deleted. My instructions and the meetings are in the download as every
    artifact and thread. In the person's own download only, never in what
    goes to a model."""
    paths = sorted((p for p in paths_of(user.id)
                    if p.source is None or p.source.deleted_at is None),
                   key=lambda p: p.id)
    own = AlchemySource.live().filter_by(owner_id=user.id).order_by(
        AlchemySource.id).all()
    if not paths and not own:
        return
    yield EXPORT_HEADING + "\n\n"
    for path in paths:
        source = path.source
        name = source.title if source else "A book"
        if source and source.author:
            name += f", by {source.author}"
        lines = [f"## {name}", "",
                 f"**Began:** {_long_day(path.started_at)}",
                 f"**State:** {path.state}"]
        if path.about_me:
            lines.append("**What you wrote before the start:** "
                         + path.about_me)
        if path.note:
            lines.append("**What Loore wanted to remember for next time:** "
                         + note_for_person(path))
        for lock in locks_payload(path):
            if lock["open"]:
                lines.append(f"**Open for you:** {lock['title']} (since "
                             f"{lock['since'][:10]}: {lock['because']})")
        yield "\n".join(lines) + "\n\n"
        for step in AlchemyStep.query.options(
                db.joinedload(AlchemyStep.passage)).filter(
                AlchemyStep.path_id == path.id,
                AlchemyStep.state != "opened").order_by(
                AlchemyStep.shown_at, AlchemyStep.id):
            place = _place(step)["section_title"] or "A passage"
            row = [f"- {_long_day(step.shown_at)}: {place} ({step.state})"]
            attempt = step.attempt
            if attempt:
                row.append(f"  Tried: {attempt.get('text')}")
            if step.found_before:
                row.append("  You had found this yourself.")
            if step.my_words:
                row.append(f"  In your words: {step.my_words}")
            yield "\n".join(row) + "\n"
        yield "\n"
    if own:
        yield "## Your own material\n\n"
        for source in own:
            by = f", by {source.author}" if source.author else ""
            yield (f"- {source.title}{by} "
                   f"({source.word_count or 0} words, {source.status})\n")
        yield "\n"
    yield "---\n\n"


def daily_cleanup(cutoff):
    """What the daily cleanup deletes here: own material deleted before
    *cutoff*. Commits."""
    sources = purge_deleted_sources(cutoff)
    db.session.commit()
    return {"sources": sources}
