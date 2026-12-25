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
from urllib.parse import urlsplit

import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError
from urllib3.exceptions import ProtocolError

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
COPY_DAYS = 2                  # how long the service keeps one
# How long the service of the copies may take to answer that it makes one.
# Until then a copy it doesn't know is not a copy that is gone.
ASKING_SECONDS = 60
OLD_COPY_WAIT_SECONDS = 20     # for the erased copy to make room
PENDING_MINUTES = 10           # after that a sentence's job is lost
# An older issue is looked for in the person's replies from this long
# before it was filed.
OLD_PROPOSAL_DAYS = 7

# Notification types; the web shows each of them once. IN_APP: done, and
# in the next version of the iPhone app.
READY, LIVE, IN_APP, DECLINED = (
    "fix_ready_to_try", "fix_live", "fix_in_next_app", "fix_declined")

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
    row.on_github = None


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
    tied = []
    for node in nodes:
        for number in _filed_numbers(node):
            row = by_number.get(number)
            # Conditional: another request of the same visit may do it too.
            if row is None or not FixRequest.query.filter_by(
                    id=row.id, user_id=None).update(
                    {"user_id": user.id, "node_id": node.id},
                    synchronize_session=False):
                continue
            tied.append(row)
            if row.state == "released":
                # Told already, when the issue was closed.
                row.state = "live"
    db.session.commit()
    _looked.add(key)
    for row in tied:
        if row.state == "ready":
            tell_ready(row)
    return len(tied)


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


def tell_live(row):
    if row.platform == "ios":
        _tell(row, IN_APP, row.title, IOS_HAS_IT)
    else:
        _tell(row, LIVE, row.title)


def settle_live(user):
    """Requests whose issue was closed as done become "live" once this
    process is younger than that: a merge deploys, and until the new
    processes run the person would find nothing changed."""
    rows = FixRequest.query.filter(
        FixRequest.user_id == user.id, FixRequest.state == "released",
        FixRequest.state_at < STARTED_AT).all()
    for row in rows:
        # Two requests of one page load both come here: one of them changes
        # the row, and that one tells.
        if FixRequest.query.filter_by(id=row.id, state="released").update(
                {"state": "live", "state_at": _now()},
                synchronize_session=False):
            tell_live(row)
        else:
            db.session.commit()


IOS_HAS_IT = "The next version of the iPhone app has it."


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
    the copies are the web's: any other app shows the title and the body
    only, so the body says what happened, and there is no link."""
    if client == "web" or notification.type not in (
            READY, LIVE, IN_APP, DECLINED):
        return notification.body, notification.link
    site = urlsplit(current_app.config.get("FRONTEND_URL") or "").netloc
    return {
        READY: "What you asked for is ready to try. You can try it in a "
               f"browser on {site or 'loore.org'}: open the menu there, "
               "then What you asked for.",
        LIVE: "What you asked for is live in Loore now.",
        IN_APP: f"What you asked for is done. {IOS_HAS_IT}",
        DECLINED: "What you asked for is not being built. "
                  + (notification.body or ""),
    }[notification.type].strip(), None


# ── What happens on GitHub ──────────────────────────────────────────────

def issue_closed(number, state_reason, labels):
    """The webhook's news that issue *number* was closed. True when it is
    a person's request and they are told here."""
    if not enabled():
        return False
    rows = FixRequest.query.filter(
        FixRequest.issue_number == number,
        FixRequest.state.notin_(("live", "declined"))).all()
    if state_reason in ("completed", "duplicate"):
        # GitHub can say it a second time.
        rows = [r for r in rows if r.state != "released"]
    # A copy is the web app: what could be tried in one arrives there.
    in_app = ("ios" in labels and "web" not in labels
              and newest_offered(number) is None)
    for row in rows:
        if state_reason == "completed":
            row.platform = "ios" if in_app else "web"
            set_state(row, "released")
            unsay(row)
        elif state_reason == "duplicate":
            # `list` shows it; `same-as` moves it to the issue it repeats.
            row.on_github = "duplicate"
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
    for row in FixRequest.query.filter_by(issue_number=number).all():
        row.on_github = None
        if row.state in ("released", "live", "declined"):
            set_state(row, "building")
            unsay(row)
    db.session.commit()


def issue_left(number, how):
    """Issue *number* is no longer in the repository: 'deleted' or
    'moved'. What becomes of the request is the builder's to say."""
    if not enabled():
        return
    for row in FixRequest.query.filter(
            FixRequest.issue_number == number,
            FixRequest.state.notin_(("live", "declined"))):
        row.on_github = how
    db.session.commit()


# ── Versions ────────────────────────────────────────────────────────────

def current_version(row):
    """The version offered now, or None."""
    version = FixVersion.query.filter(
        FixVersion.issue_number == row.issue_number,
        FixVersion.state == "offered",
    ).order_by(FixVersion.number.desc()).first()
    return version


def newest_offered(issue_number):
    """The version people were last told of, withdrawn since or not."""
    return FixVersion.query.filter(
        FixVersion.issue_number == issue_number,
        FixVersion.offered_at.isnot(None),
    ).order_by(FixVersion.number.desc()).first()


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

def tried(row, version):
    """Whether the person was in a copy of *version*."""
    return db.session.query(FixCopy.id).filter(
        FixCopy.request_id == row.id, FixCopy.version_id == version.id,
        FixCopy.entered_at.isnot(None)).first() is not None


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
    if not tried(row, version):
        raise Refused("Open your copy first, then say whether it works.",
                      code="not_tried")
    if verdict not in (WORKS, NOT_YET):
        raise Refused("Say whether it works.", 400, "answer")
    text = (text or "").strip()
    if verdict == NOT_YET and not text:
        raise Refused("Say in a few words what is wrong.", 400, "empty")
    if len(text) > MAX_ANSWER_CHARS:
        raise Refused(f"This is longer than {MAX_ANSWER_CHARS:,} "
                      "characters. Shorten it, please.", 400, "too_long")
    # The same word as just before, with more to it, is not written on
    # GitHub again. Another word is: the last one there is their last.
    before = max((a for a in row.answers if a.version_id == version.id),
                 key=lambda a: a.id, default=None)
    again = before is not None and before.answer == verdict
    said = FixAnswer(user_id=row.user_id, request_id=row.id,
                     version_id=version.id, answer=verdict,
                     public_state="none" if again or names_somebody(row)
                     else "pending")
    said.set_content(text)
    db.session.add(said)
    set_state(row, "accepted" if verdict == WORKS else "building")
    unsay(row)
    db.session.commit()
    if said.public_state == "pending":
        try:
            from backend.tasks.fix_requests import post_public_sentence
            post_public_sentence.delay(said.id)
        except Exception:  # noqa: BLE001 - `answers` shows it is missing
            logger.exception("The sentence for GitHub was not queued")
    return said


def names_somebody(row, version=None):
    """Whether the issue *row* follows now, or the one *version* was made
    for, shows an account's name. Nobody's answer is written there: it would
    be read as that person's. A named request its person has deleted
    (hidden) counts, the label is still there; ``same-as`` keeps it with
    every follower for afterwards."""
    from backend.utils.hidden_rows import including_hidden_rows
    if row.shows_name:
        return True
    with including_hidden_rows():
        return db.session.query(FixRequest.id).filter(
            FixRequest.issue_number.in_(
                {row.issue_number, (version or row).issue_number}),
            FixRequest.shows_name.is_(True)).first() is not None


def _overtaken(said):
    """The person has said something else since: written now, this sentence
    would stand there as their last word."""
    return any(a.id > said.id and (a.answer != said.answer
                                   or a.version_id != said.version_id)
               for a in said.request.answers)


def _not_written(e):
    """Whether GitHub certainly doesn't have the comment after *e*. After a
    timeout or a fault of its own it may."""
    from backend.utils.github import GitHubAPIError
    if isinstance(e, requests.ConnectTimeout):
        return True
    if isinstance(e, requests.ConnectionError):
        return not isinstance(e.args[0] if e.args else None, ProtocolError)
    if isinstance(e, GitHubAPIError):
        return e.status_code < 500
    return not isinstance(e, requests.RequestException)


def post_sentence(answer_id):
    """Write the fixed sentence of one answer on GitHub, once: the process
    that turns the row to "posting" writes it, no other. This is the only
    place that writes one, so whether it may still be written is asked
    here, however old the answer is: the request can follow another issue
    since, and the person can have said something else."""
    from backend.utils.github import comment
    said = db.session.get(FixAnswer, answer_id)
    if said is None:
        return None
    mine = FixAnswer.query.filter(
        FixAnswer.id == answer_id,
        FixAnswer.public_state.in_(("pending", "failed"))).update(
        {"public_state": "none" if names_somebody(said.request, said.version)
         or _overtaken(said) else "posting"}, synchronize_session=False)
    db.session.commit()
    if not mine or said.public_state == "none":
        return None
    # Where that version was made, also when the request has moved since.
    number = said.version.pull_number or said.version.issue_number
    try:
        comment(number, PUBLIC_SENTENCES[said.answer])
    except Exception as e:  # noqa: BLE001 - shown by `answers`
        said.public_state = "failed" if _not_written(e) else "unclear"
        db.session.commit()
        logger.warning("The sentence of answer %s is not on GitHub: %s",
                       answer_id, type(e).__name__)
        return False
    said.public_state = "posted"
    db.session.commit()
    return True


def post_missing():
    """Try the sentences again that GitHub refused, and those whose job
    never ran. One whose fate is unclear is left: it may be there."""
    long_ago = _now() - timedelta(minutes=PENDING_MINUTES)
    for (answer_id,) in db.session.query(FixAnswer.id).filter(db.or_(
            FixAnswer.public_state == "failed",
            db.and_(FixAnswer.public_state == "pending",
                    FixAnswer.created_at < long_ago))).all():
        post_sentence(answer_id)


# ── Copies ──────────────────────────────────────────────────────────────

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


def ends_at(copy):
    """When *copy* ends by itself, at the latest."""
    return copy.until or copy.created_at + timedelta(days=COPY_DAYS)


def _asking(copy):
    """The service is being asked to make *copy* at this moment, by another
    request: that it doesn't know the copy says nothing yet."""
    return (copy.state == "asking" and copy.created_at
            > _now() - timedelta(seconds=ASKING_SECONDS))


def look(copy):
    """The service's word on *copy*, kept in its row. A copy it does not
    know is gone. Raises CopiesError when it does not answer."""
    try:
        return _take(copy, fix_copies.status(copy.service_id))
    except CopiesError as e:
        if e.code not in ("unknown", "gone"):
            raise
        if _asking(copy):
            return {}
        return _take(copy, {"state": "gone", "reason": "lost"})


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
        end_copy(copy, why)
    else:
        erase(copy)     # the background job asks too
    return why


def end_copy(copy, why):
    """Erase *copy*, for good, because of *why*. Kept before the service is
    asked: no way in from here on, whether it answers or not. True when it
    answered."""
    copy.erased_because = copy.erased_because or why
    db.session.commit()
    logger.info("Copy %s erased: %s", copy.id, why)
    return erase_surely(copy)


def erase_now(copy):
    """The person erases their copy: (nothing is left, the service
    answered). Without an answer it goes on in the background."""
    if not end_copy(copy, "person"):
        return False, False
    try:
        return wait_until_gone(copy, seconds=8), True
    except CopiesError:
        return False, False


def settings_changed(user):
    """The Account page saved AI usage or the model. Never fails the save."""
    try:
        settle_copy(user)
    except Exception:  # noqa: BLE001 - checked again before every use
        db.session.rollback()
        logger.exception("Copy of user %s not settled", user.id)


def erase_surely(copy):
    """Erase *copy* now, and go on in the background until the service says
    that nothing is left. True when it answered."""
    answered = erase(copy)
    if copy.ended_at is None:
        try:
            from backend.tasks.fix_requests import erase_copy
            erase_copy.delay(copy.id)
        except Exception:  # noqa: BLE001 - it ends by itself at its time
            logger.exception("Erasing copy %s was not queued", copy.id)
    return answered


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
    if _now() > ends_at(copy) + timedelta(hours=1):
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
    if last is None or last.erased_because not in ("ai_off", "provider"):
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
            if not _asking(copy):
                _take(copy, {"state": "gone"})
            return True
        logger.warning("Copy %s not erased: %s", copy.id, e.code)
        return False


def erase_all(user_id):
    """Every copy of the person, when they delete their content or their
    account: it may hold their entries."""
    for copy in FixCopy.query.filter(FixCopy.user_id == user_id,
                                     FixCopy.ended_at.is_(None)).all():
        end_copy(copy, "person")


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
BEING_MADE = ("Your copy is being made already, in another window. Load this "
              "page again.")


def refusal_of(e):
    if e.code == "full":
        return Refused(FULL, 503, "full", free_at=e.free_at)
    return Refused(UNREACHABLE, 503, "unreachable")


def copy_elsewhere(user_id, request_id):
    """The person's living copy for another of their requests, or None."""
    copy = copy_of(user_id)
    if (copy is None or copy.request_id == request_id or copy.erased_because
            or ends_at(copy) < _now()
            # Hidden: the person has deleted what they asked for.
            or copy.request is None):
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
            if _asking(old):
                raise Refused(BEING_MADE, code="making")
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
                       ai=account_allows_ai(now), provider=provider_of(now),
                       state="asking")
        db.session.add(copy)
        try:
            db.session.flush()
        except IntegrityError:
            # The other tab was faster (uq_fix_copy_open).
            db.session.rollback()
            raise Refused(BEING_MADE, code="making") from None
        copy.service_id = f"{copy.id}{secrets.token_hex(2)}"
        db.session.commit()
        try:
            said = fix_copies.make(copy.service_id, version, copy.provider,
                                   seed, ai=copy.ai)
        except CopiesError as e:
            if e.code == "unreachable":
                # It can have been made all the same: looked for until the
                # service says that there is none.
                copy.state = "making"
                end_copy(copy, "unmade")
            else:
                copy.state, copy.ended_at = "failed", _now()
                db.session.commit()
            raise
        # While the service was asked, a setting can have changed or the
        # person can have erased it: nobody found a copy to erase yet.
        db.session.refresh(copy)
        _take(copy, said)
        why = settle_copy(user)
        if why:
            raise Refused(
                "This copy was erased while it was being made."
                if why == "person" else
                "Your account's settings changed while the copy was made, "
                "so it was erased. Make a new one.", code="settings")
        return copy, said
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
            "on_github": row.on_github,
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
    been_in = {i for (i,) in db.session.query(FixCopy.version_id).filter(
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
            "tried": v.id in been_in,
            "answers": said.get(v.id, []),
        } for v in versions],
        # What appears on GitHub after an answer, word for word; null:
        # nothing does.
        "public_sentences": None if names_somebody(row)
        else PUBLIC_SENTENCES,
    }


def own_request(user, request_id):
    return FixRequest.query.filter_by(id=request_id,
                                      user_id=user.id).first()


def username_of(row):
    user = db.session.get(User, row.user_id) if row.user_id else None
    return user.username if user else None
