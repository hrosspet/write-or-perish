"""What a person asked for, and what became of it (FIX_REQUESTS_V1;
docs/FIX-COPIES.md, "What people see").

A person files an issue from Loore; ``record`` notes it as theirs. The one
who builds offers a version (backend/fix_requests_cli.py); the person is
told once, tries it in a private copy, and says whether it works. What
they write goes to the people who build Loore. GitHub gets one of
PUBLIC_SENTENCES and nothing else.
"""
import logging
import secrets
import time
from datetime import datetime, timedelta

from flask import current_app

from backend.extensions import db
from backend.models import (
    FixAnswer, FixCopy, FixRequest, FixVersion, Node, User, UserNotification)
from backend.utils import fix_copies
from backend.utils.fix_copies import CopiesError
from backend.utils.privacy import account_allows_ai

logger = logging.getLogger(__name__)

# When this process loaded its code. A deploy starts new ones, so what was
# merged before this moment is what this process runs (settle_live).
STARTED_AT = datetime.utcnow()

SEEDS = ("empty", "sample", "own")
WORKS, NOT_YET = "works", "not_yet"

# All that is ever written on GitHub about a trial.
PUBLIC_SENTENCES = {
    WORKS: "The person who asked tried this version and says it works.",
    NOT_YET: "The person who asked tried this version and says it is not "
             "right yet.",
}

# Heuristics, chosen here.
MAX_ANSWER_CHARS = 20_000
MAX_WORDS_CHARS = 1_200        # how much of the entry the page quotes
COPIES_A_DAY = 10              # per person
OLD_COPY_WAIT_SECONDS = 20     # for the erased copy to make room
# An older issue is looked for in the person's replies from this long
# before it was filed.
OLD_PROPOSAL_DAYS = 7

# Notification types; the web shows each of them once.
READY, LIVE, DECLINED = "fix_ready_to_try", "fix_live", "fix_declined"

OPEN_STATES = ("heard", "building", "ready", "accepted")
# "building" too: after "not yet" a person can add to it, or see that it
# works after all, until the next version is there.
ANSWERABLE = ("building", "ready", "accepted")


class Refused(Exception):
    """A request the person's page gets as an error: a sentence for them,
    the HTTP status and a code for the page."""

    def __init__(self, message, status=409, code="refused", **extra):
        super().__init__(message)
        self.status, self.code, self.extra = status, code, extra


def enabled(config=None):
    config = current_app.config if config is None else config
    return bool(config.get("FIX_REQUESTS_V1"))


def _now():
    return datetime.utcnow()


def set_state(row, state, reason=None):
    row.state, row.state_at, row.reason = state, _now(), reason


# ── Asking ──────────────────────────────────────────────────────────────

def record(origin_node, title, number, platform):
    """Note the issue *number*, just filed from *origin_node*'s proposal,
    as a request of the reply's owner. Adds; the caller commits it with
    its own record of the issue."""
    if not enabled():
        return
    user_id = origin_node.human_owner_id or origin_node.user_id
    db.session.add(FixRequest(
        user_id=user_id, issue_number=number, filed_issue_number=number,
        title=title, node_id=origin_node.id, platform=platform))


def _filed_numbers(node):
    from backend.utils.tool_meta import get_tool_meta_entry
    entry = get_tool_meta_entry(node, "propose_github_issue") or {}
    filed = [f.get("issue_number") for f in entry.get("filed") or []
             if isinstance(f, dict)]
    return {n for n in filed + [entry.get("issue_number")] if n}


# (user id, newest untied row) already looked for by this process.
_looked = set()


def tie_old(user):
    """Tie requests that name no account yet (``import-old``) to *user*
    where one of their own replies filed that issue. Runs in the person's
    own session and reads only their own replies' records. Commits."""
    waiting = FixRequest.query.filter(FixRequest.user_id.is_(None)).all()
    if not waiting:
        return 0
    key = (user.id, max(r.id for r in waiting))
    if key in _looked:
        return 0
    first = min(r.asked_at for r in waiting)
    last = max(r.asked_at for r in waiting)
    nodes = Node.query.filter(
        Node.human_owner_id == user.id, Node.node_type == "llm",
        Node.deleted_at.is_(None),
        Node.created_at >= first - timedelta(days=OLD_PROPOSAL_DAYS),
        Node.created_at <= last + timedelta(minutes=5),
        Node.tool_calls_meta_stored.like('%"propose_github_issue"%'),
    ).order_by(Node.id).all()
    by_number = {r.filed_issue_number: r for r in waiting}
    tied = 0
    for node in nodes:
        for number in _filed_numbers(node):
            row = by_number.get(number)
            if row is not None and row.user_id is None:
                row.user_id, row.node_id = user.id, node.id
                tied += 1
                if row.state == "released":
                    # Told already, when the issue was closed.
                    row.state = "live"
    db.session.commit()
    _looked.add(key)
    if tied:
        for row in waiting:
            if row.user_id == user.id and row.state == "ready":
                tell_ready(row)
    return tied


def has_requests(user):
    return db.session.query(FixRequest.id).filter(
        FixRequest.user_id == user.id).first() is not None


def user_fields(user):
    """The signed-in user's payload; no key while the setting is off."""
    if not enabled():
        return {}
    return {"fix_requests_enabled": True,
            "has_fix_requests": has_requests(user)}


# ── Telling ─────────────────────────────────────────────────────────────

def link_of(row):
    return f"/requests/{row.id}"


def unsay(row):
    """Take back an unread line about *row*: it is no longer true. The
    caller commits."""
    UserNotification.query.filter_by(
        user_id=row.user_id, link=link_of(row), status="unread").update(
        {"status": "read", "read_at": _now()}, synchronize_session=False)


def _tell(row, type, title, body=None):
    """One line in "While you were away", in place of an unread earlier
    one about the same request. Commits."""
    if row.user_id is None:
        return
    link = link_of(row)
    unsay(row)
    db.session.add(UserNotification(
        user_id=row.user_id, type=type, link=link, body=body,
        title=title if len(title) <= 200 else title[:199] + "…"))
    db.session.commit()


def tell_ready(row):
    version = current_version(row)
    _tell(row, READY, row.title, version.changed if version else None)


def tell_declined(row):
    _tell(row, DECLINED, row.title, row.reason)


def settle_live(user):
    """Requests whose issue was closed as done become "live" once this
    process is younger than that: a merge deploys, and until the new
    processes run the person would find nothing changed."""
    rows = FixRequest.query.filter(
        FixRequest.user_id == user.id, FixRequest.state == "released",
        FixRequest.state_at < STARTED_AT).all()
    for row in rows:
        set_state(row, "live")
        _tell(row, LIVE, row.title, IOS_LIVE if row.platform == "ios"
              else None)


IOS_LIVE = "The next version of the iPhone app has it."


def visit(user):
    """What a visit of the person brings up to date. Never fails the
    request it runs in."""
    if not enabled():
        return
    try:
        tie_old(user)
        settle_live(user)
    except Exception:  # noqa: BLE001 - the page or the list goes on
        db.session.rollback()
        logger.exception("Requests of user %s not brought up to date",
                         user.id)


def for_client(notification, client):
    """*notification*'s (body, link) for the app that asks. The page and
    the copies are the web's: an app without them gets no link and a
    sentence that says where."""
    if notification.type != READY or client == "web":
        return notification.body, notification.link
    return ("You can try it in a browser: open Loore there, then the menu, "
            "then What you asked for."), None


# ── What happens on GitHub ──────────────────────────────────────────────

def issue_closed(number, state_reason, labels):
    """The webhook's news that issue *number* was closed. True when it is
    a person's request and they are told here."""
    if not enabled():
        return False
    rows = FixRequest.query.filter(
        FixRequest.issue_number == number,
        FixRequest.state.notin_(("live", "declined"))).all()
    for row in rows:
        if state_reason == "completed":
            if "ios" in labels and "web" not in labels:
                row.platform = "ios"
            set_state(row, "released")
        elif state_reason == "duplicate":
            continue    # `same-as` moves it to the issue it repeats
        else:
            set_state(row, "declined", row.reason)
    db.session.commit()
    if state_reason not in ("completed", "duplicate"):
        for row in rows:
            tell_declined(row)
    # Known before: told already, or about to be.
    return any(row.user_id for row in FixRequest.query.filter_by(
        issue_number=number))


def issue_reopened(number):
    if not enabled():
        return
    for row in FixRequest.query.filter_by(issue_number=number).filter(
            FixRequest.state.in_(("released", "live", "declined"))):
        set_state(row, "building")
    db.session.commit()


# ── Versions ────────────────────────────────────────────────────────────

def current_version(row):
    """The version offered now, or None."""
    version = FixVersion.query.filter(
        FixVersion.issue_number == row.issue_number,
        FixVersion.state == "offered",
    ).order_by(FixVersion.number.desc()).first()
    return version


def alarms_of(version):
    """What the doors of *version*'s copies refused it, by kind, over all
    copies: {} is what a good version has."""
    total = {}
    for (alarms,) in db.session.query(FixCopy.alarms).filter(
            FixCopy.version_id == version.id, FixCopy.alarms.isnot(None)):
        for kind, n in (alarms or {}).items():
            total[kind] = total.get(kind, 0) + n
    return total


def next_number(issue_number):
    last = db.session.query(db.func.max(FixVersion.number)).filter(
        FixVersion.issue_number == issue_number).scalar()
    return (last or 0) + 1


def announce(version):
    """The copy of *version* can be made: everybody who asked hears of it.
    Returns how many people were told."""
    FixVersion.query.filter(
        FixVersion.issue_number == version.issue_number,
        FixVersion.state == "offered", FixVersion.id != version.id).update(
        {"state": "withdrawn"}, synchronize_session=False)
    version.state, version.offered_at = "offered", _now()
    rows = FixRequest.query.filter(
        FixRequest.issue_number == version.issue_number,
        FixRequest.state.in_(OPEN_STATES)).all()
    for row in rows:
        set_state(row, "ready")
    db.session.commit()
    for row in rows:
        tell_ready(row)
    return sum(1 for row in rows if row.user_id)


# ── Answering ───────────────────────────────────────────────────────────

def answer(row, version_id, verdict, text):
    """The person's word on a version. Commits, and queues the fixed
    sentence for GitHub."""
    version = current_version(row)
    if row.state not in ANSWERABLE or version is None:
        raise Refused("This version is no longer being tried.",
                      code="not_ready")
    if version.id != version_id:
        raise Refused("There is a newer version than the one you tried. "
                      "Open it from What you asked for.", code="newer")
    if verdict not in (WORKS, NOT_YET):
        raise Refused("Say whether it works.", 400, "answer")
    text = (text or "").strip()
    if verdict == NOT_YET and not text:
        raise Refused("Say in a few words what is wrong.", 400, "empty")
    if len(text) > MAX_ANSWER_CHARS:
        raise Refused(f"This is longer than {MAX_ANSWER_CHARS:,} "
                      "characters. Shorten it, please.", 400, "too_long")
    # The same word about the same version, said again with more to it, is
    # not written on GitHub again.
    again = any(a.version_id == version.id and a.answer == verdict
                for a in row.answers)
    said = FixAnswer(user_id=row.user_id, request_id=row.id,
                     version_id=version.id, answer=verdict,
                     public_state="none" if row.shows_name or again
                     else "pending")
    said.set_content(text)
    db.session.add(said)
    set_state(row, "accepted" if verdict == WORKS else "building")
    db.session.commit()
    if said.public_state == "pending":
        try:
            from backend.tasks.fix_requests import post_public_sentence
            post_public_sentence.delay(said.id)
        except Exception:  # noqa: BLE001 - `answers` shows it is missing
            logger.exception("The sentence for GitHub was not queued")
    return said


def post_sentence(answer_id):
    """Write the fixed sentence of one answer on GitHub, once."""
    from backend.utils.github import comment
    said = db.session.get(FixAnswer, answer_id)
    if said is None or said.public_state not in ("pending", "failed"):
        return None
    number = said.version.pull_number or said.request.issue_number
    try:
        comment(number, PUBLIC_SENTENCES[said.answer])
    except Exception as e:  # noqa: BLE001 - shown by `answers`
        said.public_state = "failed"
        db.session.commit()
        logger.warning("The sentence of answer %s is not on GitHub: %s",
                       answer_id, type(e).__name__)
        return False
    said.public_state = "posted"
    db.session.commit()
    return True


# ── Copies ──────────────────────────────────────────────────────────────

LIVE_COPY = ("making", "ready", "erasing")


def copy_of(user_id, request_id=None):
    q = FixCopy.query.filter(FixCopy.user_id == user_id,
                             FixCopy.ended_at.is_(None))
    if request_id is not None:
        q = q.filter(FixCopy.request_id == request_id)
    return q.order_by(FixCopy.id.desc()).first()


def _parse(stamp):
    try:
        return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None


def _take(copy, said):
    """Keep what the service said about *copy*. Commits."""
    copy.state = said.get("state") or copy.state
    copy.until = _parse(said.get("until")) or copy.until
    if said.get("alarms"):
        copy.alarms = {str(k): int(v) for k, v in said["alarms"].items()}
    if copy.state in ("failed", "gone") and copy.ended_at is None:
        copy.ended_at = _now()
    db.session.commit()
    return said


def look(copy):
    """The service's word on *copy*, kept in its row. A copy it does not
    know is gone. Raises CopiesError when it does not answer."""
    try:
        return _take(copy, fix_copies.status(copy.service_id))
    except CopiesError as e:
        if e.code in ("unknown", "gone"):
            return _take(copy, {"state": "gone", "reason": "lost"})
        raise


def _account_now(user):
    """*user* as the database has it at this moment, not as this session
    read it before."""
    return User.query.filter_by(id=user.id).populate_existing().one()


def _not_allowed_now(copy, user):
    """Why *copy* may not go on under *user*'s settings of this moment, or
    None. A copy without a model reaches nobody and may stay."""
    if not copy.ai:
        return None
    if not account_allows_ai(user):
        return "ai_off"
    if provider_of(user) != copy.provider:
        return "provider"
    return None


def settle_copy(user):
    """Erase *user*'s copy when it was made for something their account no
    longer allows: a model at all, or that company's. Asked when either
    setting is saved, and again before every use of a copy, each time from
    the database. Returns why, or None when the copy may be used."""
    copy = copy_of(user.id)
    if copy is None:
        return None
    db.session.refresh(copy)
    why = copy.erased_because or _not_allowed_now(copy, _account_now(user))
    if why is None:
        return None
    if copy.erased_because is None:
        # Kept before the service is asked: no way in from here on, whether
        # it answers or not.
        copy.erased_because = why
        db.session.commit()
        logger.info("Copy %s erased: %s", copy.id, why)
    erase_surely(copy)
    return why


def settings_changed(user):
    """The Account page saved AI usage or the model. Never fails the save."""
    try:
        settle_copy(user)
    except Exception:  # noqa: BLE001 - checked again before every use
        db.session.rollback()
        logger.exception("Copy of user %s not settled", user.id)


def erase_surely(copy):
    """Erase *copy* now, and go on in the background until the service says
    that nothing is left."""
    erase(copy)
    if copy.ended_at is not None:
        return
    try:
        from backend.tasks.fix_requests import erase_copy
        erase_copy.delay(copy.id)
    except Exception:  # noqa: BLE001 - it ends by itself at its time
        logger.exception("Erasing copy %s was not queued", copy.id)


def erased_by_now(copy_id):
    """One step of the background job: ask for it once more. True when
    there is nothing left to do."""
    copy = db.session.get(FixCopy, copy_id)
    if copy is None or copy.ended_at is not None:
        return True
    erase(copy)
    if copy.ended_at is not None:
        return True
    # A copy ends by itself at its time; an hour past it the service has had
    # its chance.
    last = copy.until or copy.created_at + timedelta(days=2)
    if _now() > last + timedelta(hours=1):
        logger.error("Copy %s: the service never said that it is gone",
                     copy.id)
        return True
    return False


def erased_because(row, user):
    """Why the last copy for *row* was erased without the person asking,
    until they make another; else None. The page adds what a new copy would
    be, so a setting changed back since says nothing any more."""
    last = FixCopy.query.filter_by(request_id=row.id).order_by(
        FixCopy.id.desc()).first()
    if last is None or last.erased_because is None:
        return None
    off = last.erased_because == "ai_off"
    return last.erased_because if off != account_allows_ai(
        _account_now(user)) else None


def erase(copy):
    """Have *copy* erased. True when the service took it. A service that
    does not answer leaves the row as it is, and the copy ends by itself
    at its ``until``."""
    try:
        _take(copy, fix_copies.erase(copy.service_id))
        return True
    except CopiesError as e:
        if e.code in ("unknown", "gone"):
            _take(copy, {"state": "gone"})
            return True
        logger.warning("Copy %s not erased: %s", copy.id, e.code)
        return False


def erase_all(user_id):
    """Every copy of the person, when they delete their content or their
    account: it may hold their entries."""
    for copy in FixCopy.query.filter(FixCopy.user_id == user_id,
                                     FixCopy.ended_at.is_(None)).all():
        erase_surely(copy)


def provider_of(user):
    from backend.utils.llm_nodes import default_model_for
    supported = current_app.config.get("SUPPORTED_MODELS") or {}
    return (supported.get(default_model_for(user)) or {}).get("provider")


def wait_until_gone(copy, seconds=OLD_COPY_WAIT_SECONDS):
    end = time.monotonic() + seconds
    while copy.ended_at is None and time.monotonic() < end:
        time.sleep(0.5)
        look(copy)
    return copy.ended_at is not None


UNREACHABLE = ("Copies can't be made at the moment. Your request stays where "
               "it is. Try again later.")
FULL = "All places for copies are taken at the moment. Try again later."


def refusal_of(e):
    if e.code == "full":
        return Refused(FULL, 503, "full", free_at=e.free_at)
    return Refused(UNREACHABLE, 503, "unreachable")


def copy_elsewhere(user_id, request_id):
    """The person's living copy for another of their requests, or None."""
    copy = copy_of(user_id)
    if (copy is None or copy.request_id == request_id or copy.erased_because
            or (copy.until is not None and copy.until < _now())):
        return None
    return {"request_id": copy.request_id, "title": copy.request.title}


def own_entries_on():
    """Whether anybody's own entries may go into a copy at all."""
    return bool(current_app.config.get("FIX_COPIES_OWN_ENTRIES"))


def refuse_own_entries():
    if not own_entries_on():
        raise Refused("Your own entries can't go into a copy yet. Try it "
                      "with the sample person.", 409, "own_off")


def make_copy(user, row, version_id, seed):
    """Make *user*'s copy of the offered version. One copy a person: an
    earlier one is erased first."""
    version = current_version(row)
    if row.state not in ("ready", "accepted") or version is None:
        raise Refused("There is nothing to try here at the moment.",
                      code="not_ready")
    if version.id != version_id:
        raise Refused("There is a newer version. Load this page again.",
                      code="newer")
    if seed not in SEEDS:
        raise Refused("Choose what the copy starts with.", 400, "seed")
    if seed == "own":
        refuse_own_entries()
    today = FixCopy.query.filter(
        FixCopy.user_id == user.id, FixCopy.state != "failed",
        FixCopy.created_at > _now() - timedelta(days=1)).count()
    if today >= COPIES_A_DAY:
        raise Refused(f"You have made {COPIES_A_DAY} copies in the last 24 "
                      "hours, which is as many as Loore makes for one "
                      "person. Tomorrow you can make more.", 429, "many")
    try:
        old = copy_of(user.id)
        if old is not None:
            # Not erased for a new one that can't be made.
            fix_copies.room()
        while old is not None:
            if not erase(old):
                raise CopiesError("unreachable")
            if not wait_until_gone(old):
                raise Refused("Your earlier copy is still being erased. Try "
                              "again in a minute.", 503, "erasing")
            old = copy_of(user.id)
        now = _account_now(user)
        copy = FixCopy(user_id=user.id, request_id=row.id,
                       version_id=version.id, seed=seed,
                       # An account that doesn't allow AI reaches no model
                       # from its copy either, whoever's entries are in it.
                       ai=account_allows_ai(now), provider=provider_of(now))
        db.session.add(copy)
        db.session.flush()
        copy.service_id = f"{copy.id}{secrets.token_hex(2)}"
        db.session.commit()
        try:
            said = fix_copies.make(copy.service_id, version, copy.provider,
                                   seed, ai=copy.ai)
        except CopiesError as e:
            if e.code == "unreachable":
                # It can have been made all the same: looked for until the
                # service says that there is none.
                erase_surely(copy)
            else:
                copy.state, copy.ended_at = "failed", _now()
                db.session.commit()
            raise
        # The setting can have changed while the service was asked: the
        # check then found a copy that wasn't there yet.
        db.session.refresh(copy)
        if copy.ended_at is not None:
            copy.ended_at = None
            db.session.commit()
        why = settle_copy(user)
        if why:
            raise Refused("Your account's settings changed while the copy "
                          "was made, so it was erased. Make a new one.",
                          code="settings")
        return copy, _take(copy, said)
    except CopiesError as e:
        logger.warning("No copy for request %s: %s", row.id, e.code)
        raise refusal_of(e) from None


# ── What the page shows ─────────────────────────────────────────────────

def _words(row):
    """The person's own words: their entry above the reply that proposed
    the issue, read now. None when it is gone or was never known."""
    node = db.session.get(Node, row.node_id) if row.node_id else None
    seen = 0
    while node is not None and node.node_type == "llm" and seen < 20:
        node, seen = node.parent, seen + 1
    if (node is None or node.deleted_at is not None
            or node.user_id != row.user_id):
        return None
    text = (node.get_content() or "").strip()
    if not text:
        return None
    cut = len(text) > MAX_WORDS_CHARS
    return {"text": text[:MAX_WORDS_CHARS].rstrip() + ("…" if cut else ""),
            "node_id": node.id}


def summary(row):
    from backend.utils.timefmt import iso_utc
    return {"id": row.id, "title": row.title, "state": row.state,
            "state_at": iso_utc(row.state_at),
            "asked_at": iso_utc(row.asked_at), "reason": row.reason,
            "platform": row.platform,
            "tried_before": any(a.answer == NOT_YET for a in row.answers)}


def detail(row):
    from backend.utils.timefmt import iso_utc
    current = current_version(row)
    said = {}
    for a in sorted(row.answers, key=lambda a: a.id):
        said.setdefault(a.version_id, []).append({
            "answer": a.answer, "text": a.get_content(),
            "created_at": iso_utc(a.created_at)})
    versions = FixVersion.query.filter(
        FixVersion.issue_number == row.issue_number,
        FixVersion.offered_at.isnot(None)).order_by(FixVersion.number).all()
    tried = {i for (i,) in db.session.query(FixCopy.version_id).filter(
        FixCopy.request_id == row.id, FixCopy.entered_at.isnot(None))}
    return {
        **summary(row),
        "words": _words(row),
        "versions": [{
            "id": v.id, "changed": v.changed, "look_at": v.look_at,
            "offered_at": iso_utc(v.offered_at),
            "suggested_seed": v.suggested_seed,
            "suggested_why": v.suggested_why,
            "needs_microphone": v.needs_microphone,
            "current": current is not None and v.id == current.id,
            "tried": v.id in tried,
            "answers": said.get(v.id, []),
        } for v in versions],
        # What appears on GitHub after an answer, word for word; null:
        # nothing does.
        "public_sentences": None if row.shows_name else PUBLIC_SENTENCES,
    }


def own_request(user, request_id):
    return FixRequest.query.filter_by(id=request_id,
                                      user_id=user.id).first()


def username_of(row):
    user = db.session.get(User, row.user_id) if row.user_id else None
    return user.username if user else None
