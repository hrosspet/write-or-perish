"""An introduction between two Loore accounts (INTRODUCTIONS_V1; docs/
INTRODUCTIONS.md, "Two accounts").

The person who searched (the asker) reads it first. The other person hears
of it only after the asker presses "Introduce us" (``ask``): one notice for
them (UserNotification, "While you were away"), and the same introduction
written from their side. They say yes or no (``answer``), or nothing.

What each of the two learns:

* The other person, before the asker asks: nothing. That somebody read
  about them and was not interested is told to nobody.
* The asker, after a "no", after ASK_DAYS without an answer, and when the
  other person switched matching off or deleted their account meanwhile:
  the same one thing, that it did not come about, and always at the end of
  the same ASK_DAYS (``outcome``). An earlier word would tell a "no" from
  silence.
* Both, after a yes: where they meet. When both have Circles, Loore opens a
  thread that only the two can read (utils/thread_of_two), which starts
  with both texts of the introduction, each under the name of the person
  it was written for. Else the contact the other one gave for this
  (``meet_in_thread``).

What they read of each other is what the other one made for others: the
published intention, and the name and the sentence of their card
(IntroductionCard). It is read from the account each time. A request is
open only while every published intention it was written from says what it
said (matching.Now.stands): one of them changed or taken back closes it,
and its text is shown to neither. After a yes it stays: both have read it.

A person gets one request at a time (``_hand_over``): the next one waits
until they have answered, or until the time for it is over, and its own
time begins on the day it reaches them. An answer hands over the next one
at once; what ends without one is found by a job (``move_on``). A page that
is opened only reads. Whoever asks reads this rule before
and after; that theirs waits at this moment is not said, because it would
tell that somebody else has written to that person. It holds while the
person takes no part for a while, too (``_with_them``). When one of the two
hid the other, the request is not shown to anybody, and the asker reads
what they would read after silence.

A pair has one such time, from the day the request reached the other person.
Taken back and asked again, it is the same request with the days that are
left, and no second notice. After it ended without an answer Loore asks
neither of the two for the other again.

Each of the two may have found the other in a search of their own, so
there can be two rows of one pair (``_other_way``). "Not for me" on one's
own row is an answer to the other one's request, now or later, and "No" to
a request sets one's own row aside: one answer, wherever it is given
(``mark``, ``answer``).
"""
import logging
import re
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import (
    Introduction, IntroductionCard, User, UserNotification,
)
from backend.utils import intention_matching as matching
from backend.utils import introductions as pipeline
from backend.utils.row_locks import lock_accounts, locked
from backend.utils.timefmt import iso_utc

log = logging.getLogger(__name__)

# The other person's time to answer (the design, 2026-12-22).
ASK_DAYS = 14
# INTRODUCED NUMBERS (heuristics, 2026-12-22): a sentence or two about
# oneself; an address, a handle or a phone number; the first words of an
# intention in a notice.
MAX_ABOUT_CHARS = 200
MAX_CONTACT_CHARS = 200
NOTICE_CHARS = 120

REQUEST, MADE = "introduction_request", "introduction_made"
NOTICES = (REQUEST, MADE)
ANSWERS = ("yes", "no")
PATH = "/introductions/"

NOT_IN_LOORE = ("This person is not on Loore, so Loore can't ask them. You "
                "can write to them yourself.")
CONTACT_MISSING = ("Say first how they can reach you. They see it only if "
                   "both of you say yes.")
ASKED_YOU = ("This person has asked to be introduced to you. You can answer "
             "on the Introductions page.")
# The same whether or not that person asked.
SET_ASIDE = ("You said “Not for me” to this introduction. Undo that first if "
             "you want to be introduced.")
TIME_OVER = ("The two weeks for this request are over, so Loore can't ask "
             "them again.")
NOT_ASKED = "This can't be taken back any more."
TAKE_BACK_FIRST = "You asked to be introduced to this person."
ANSWERED = "You said yes already."
# A thread that can't be opened: Circles was switched off since the asker
# asked, or one of the two hid what the other shares.
NO_THREAD = ("Loore can't open a thread for the two of you right now, so "
             "your answer isn't saved. Please try again later.")


def _now():
    return datetime.utcnow()


# ── The card ────────────────────────────────────────────────────────────

def card_of(user_id):
    row = IntroductionCard.query.filter_by(user_id=user_id).first()
    card = row.get_card() if row is not None else {}
    return {k: card.get(k) or "" for k in ("name", "about", "contact")}


def meet_in_thread(one, other):
    """Whether the two would meet in a thread of their own: both have
    Circles. Else each gives a contact, as before Circles."""
    from backend.utils.circles import circles_enabled
    return circles_enabled(one) and circles_enabled(other)


def name_of(user):
    return card_of(user.id)["name"] or user.username


def card_json(user):
    """The card for its owner. ``saved``: they have seen and saved it
    once. ``contact_used``: an introduction can still need the contact
    (without Circles). ``suggested_contact``: their X account when Loore
    knows it, to accept or to replace; it is not given to anybody until
    they save it."""
    from backend.utils.circles import circles_enabled
    from backend.utils.own_tweets import verified_x_account
    account = verified_x_account(user)
    saved = IntroductionCard.query.filter_by(user_id=user.id).count() > 0
    return {**card_of(user.id), "username": user.username, "saved": saved,
            "contact_used": not circles_enabled(user),
            "suggested_contact": (f"@{account['handle']} on X"
                                  if account else "")}


def save_card(user, card):
    """The three texts, as the person wrote them. A new contact also goes
    with what they asked for and nobody answered yes to so far; an emptied
    one takes that back, because a yes would hand over a contact the
    person has removed. What was asked for without a contact, to meet in a
    thread, is left alone. Commits."""
    locked(lambda: _save_card(user, card), new_texts=1)


def _save_card(user, card):
    from backend.utils.hidden_rows import drop_hidden_introduction_card
    lock_accounts([user.id])
    row = IntroductionCard.query.filter_by(user_id=user.id).first()
    if row is None:
        drop_hidden_introduction_card(user.id)
        row = IntroductionCard(user_id=user.id)
        db.session.add(row)
    row.set_card({k: card[k] for k in ("name", "about", "contact")})
    row.updated_at = _now()
    for asked in Introduction.query.filter_by(
            user_id=user.id, state="asked").order_by(
            Introduction.id).with_for_update(of=Introduction):
        if (asked.answer == "yes" or asked.content is None
                or asked.contact is None):
            continue
        asked.set_text("contact", card["contact"])
        if not card["contact"] and outcome(asked) == "asked":
            _take_back(asked)


# ── Where an introduction stands ────────────────────────────────────────

def until(row):
    """The end of the other person's time. For one taken back before it
    reached them: how long it may be asked again."""
    return (row.reached_at or row.asked_at) + timedelta(days=ASK_DAYS)


def _waits(row):
    """Asked for, and not with the other person yet: they have another
    request to answer first."""
    return row.state == "asked" and row.reached_at is None


def outcome(row):
    """The state the asker reads: "new", "set_aside", "asked", "met" or
    "over". A "no" is in none of them: it reads "asked" until the time is
    over, as silence does. A request that was taken back is "new" until
    the same day."""
    if row.state == "asked" and row.answer == "yes":
        return "met"
    if (row.state in ("new", "asked") and row.asked_at is not None
            and not _waits(row) and _now() >= until(row)):
        return "over"
    return row.state


def _open(row, now):
    """Whether the other person may read and answer it: the time is not
    over, both take part, neither hid the other, and all it was written
    from is still public, word for word."""
    return bool(
        outcome(row) == "asked" and row.content is not None
        and matching.shown_to_others(now.account(row.user_id))
        and not now.hidden(row) and now.stands(row))


def _paused(user):
    """Whether *user* reads no request at all at the moment: they, or
    Introductions as a whole, take no part."""
    from backend.utils.introduction_jobs import introductions_on
    from backend.utils.intention_publishing import switched_on
    return bool(not (introductions_on() and switched_on())
                or user.deleted_at is not None
                or not user.public_sharing_enabled
                or not matching.shown_to_others(user))


def _with_them(row, now):
    """Whether a request that has had its turn still keeps the next one
    waiting: the other person can read it, or would if they were not
    ``_paused``. Else a pause would use up the whole line, and they would
    find all of it at once afterwards."""
    if outcome(row) != "asked" or row.content is None or now.hidden(row):
        return False
    return _paused(now.account(row.other_user_id)) or _open(row, now)


def _unsaid_no(row):
    """The other person's "Not for me" on their own introduction, which
    counts as a no here. They are not told that they were asked."""
    return row.answer == "no" and row.answered_at is None


# ── What each of them reads ─────────────────────────────────────────────

def piece_json(piece):
    from backend.utils.slugs import permalink_for
    return {"id": piece.share.id, "text": piece.text,
            "url": permalink_for(piece.node)}


def intention_json(now, user_id, share_id):
    """A published intention, or None while nobody can read it."""
    piece = now.readable(user_id, share_id)
    return piece_json(piece) if piece is not None else None


def person_json(account):
    card = card_of(account.id)
    return {"kind": "loore", "name": card["name"] or account.username,
            "username": account.username, "about": card["about"],
            "url": f"/@{account.username}"}


def _thread_json(row, user_id):
    """Where the two met, for one of them: {"id": the thread's entry, or
    None when it isn't open to this person now: they left it, or Circles
    is off}. None when they never had a thread."""
    from backend.models import Node
    from backend.utils.privacy import (
        can_user_access_node, circles_enabled_for)
    if row.thread_node_id is None:
        return None
    node = db.session.get(Node, row.thread_node_id)
    there = (node is not None and circles_enabled_for(user_id)
             and can_user_access_node(node, user_id))
    return {"id": node.id if there else None}


def _sides(row):
    """The texts for the asker, and for the other person."""
    content = row.get_json("content")
    return ({k: content[k] for k in pipeline.TEXT_FIELDS},
            content["their_side"])


def own_side(row, now):
    """The introduction for the asker, without what introduction_json
    adds. Nothing in it says that the other person answered no, stopped
    taking part or left."""
    state = outcome(row)
    asked = state in ("asked", "met", "over")
    out = {"state": state, "title": None, "person": None, "intention": None,
           "own": intention_json(now, row.user_id, row.own_share_id),
           # Without the day their time ends: it would tell whether the
           # request had to wait.
           "asked": ({"at": iso_utc(row.asked_at),
                      "contact": row.get_text("contact"),
                      "ended_by_you": False} if asked else None),
           "taken_back": row.asked_at is not None and not asked,
           "contact": None, "thread": None, "in_thread": False,
           "their_side": None}
    other = now.account(row.other_user_id)
    if (state == "over" or row.content is None or other is None
            or other.deleted_at is not None):
        return out
    met = state == "met"
    own_said, other_said = matching.rests_on(row)
    if not met and not now.public(row.other_user_id, other_said):
        # Gone from here with the words themselves, which everybody can
        # see are no longer public. That something else ended it on the
        # other person's side is not said.
        return out
    asker = now.account(row.user_id)
    if state == "asked" and not (matching.shown_to_others(asker)
                                 and now.comparable(asker.id, own_said)):
        out["asked"]["ended_by_you"] = True
    if not met and not now.public(asker.id, own_said):
        return out
    ours, theirs = _sides(row)
    person = person_json(other)
    return {**out, **pipeline.named(ours, person["name"]),
            "person": person,
            "intention": intention_json(now, row.other_user_id,
                                        row.other_share_id),
            "contact": row.get_text("other_contact") if met else None,
            "thread": _thread_json(row, row.user_id) if met else None,
            "in_thread": meet_in_thread(asker, other),
            # Word for word what the other person reads if asked, with
            # "{name}" where the asker's name goes: they may be typing it.
            "their_side": (None if out["asked"] and out["asked"][
                "ended_by_you"] else theirs)}


def other_side(row, now):
    """The same introduction for the other person, or None when it is not
    theirs to read (any more)."""
    met = outcome(row) == "met" and row.content is not None
    if not met and (_unsaid_no(row) or _waits(row) or not _open(row, now)):
        return None
    asker, reader = now.account(row.user_id), now.account(row.other_user_id)
    if asker is None or asker.deleted_at is not None:
        return None
    person = person_json(asker)
    ours, theirs = _sides(row)
    in_thread = meet_in_thread(asker, reader)
    return {"id": row.id,
            "state": "met" if met else "no" if row.answer == "no" else "open",
            **pipeline.named(theirs, person["name"]),
            "person": person,
            "intention": intention_json(now, row.user_id, row.own_share_id),
            "own": intention_json(now, row.other_user_id,
                                  row.other_share_id),
            "asked": {"at": iso_utc(row.asked_at),
                      "until": iso_utc(until(row)),
                      "contact": row.get_text("other_contact")},
            "contact": (row.get_text("contact")
                        if met and row.thread_node_id is None else None),
            "thread": _thread_json(row, row.other_user_id) if met else None,
            "in_thread": in_thread,
            # What the asker read: it stands in the thread, too.
            "their_side": ours if in_thread and not met else None}


def _asked_of(user):
    return Introduction.query.filter(
        Introduction.other_user_id == user.id,
        Introduction.state == "asked")


def for_user(user):
    """What others asked *user*, the newest first: what waits for their
    answer, and whom they said yes to. What they said no to is gone from
    here; its own address shows it until the time is over, so that they
    can change their mind."""
    rows = _asked_of(user).order_by(Introduction.asked_at.desc()).all()
    now = matching.Now(rows)
    return [side for side in (other_side(r, now) for r in rows)
            if side is not None and side["state"] != "no"]


def line_on_home(user):
    """What Home says while somebody waits for *user*'s answer, or None:
    {"people": 1, "id", "name", "until"}, or with more than one only
    {"people"}. The name is null while the notice is unread: like the
    notice, and like the page itself, the line then begins with what they
    are asked, not with who asks. Nothing for the phone apps, which have no
    page it could lead to. Only reads."""
    from backend.utils.client_platform import from_phone_app
    if from_phone_app():
        return None
    rows = _unanswered(user.id).filter(
        Introduction.reached_at > _now() - timedelta(days=ASK_DAYS)).all()
    now = matching.Now(rows)
    waiting = [side for side in (other_side(r, now) for r in rows)
               if side is not None and side["state"] == "open"]
    if len(waiting) != 1:
        return {"people": len(waiting)} if waiting else None
    side, = waiting
    unread = UserNotification.query.filter_by(
        user_id=user.id, type=REQUEST, link=f"{PATH}{side['id']}",
        status="unread").count()
    return {"people": 1, "id": side["id"],
            "name": None if unread else side["person"]["name"],
            "until": side["asked"]["until"]}


def without_answered(user, rows):
    """*rows* of *user*'s without the new ones with somebody who has asked
    them: that person's request is on the page instead. One they said "Not
    for me" to stays as it is, and one whose request they refused comes
    back when they undo that after its time. A request nobody reads,
    because one of the two hid the other, takes nothing off the page."""
    hid = matching.hid(user.id)
    asked_by = {r.user_id for r in _asked_of(user) if not _waits(r)
                and not (outcome(r) == "over" and r.answer == "no")
                and not (outcome(r) == "asked" and r.user_id in hid)}
    return [r for r in rows if r.other_user_id not in asked_by
            or r.state == "set_aside" or not matching.untouched(r)]


def one(user, introduction_id):
    """GET /api/introductions/<id>: {"yours": …} for whoever searched,
    {"theirs": …} for the other person. Somebody who has not been told of
    a request (``_unsaid_no``) gets the answer to a number nobody has."""
    from backend.utils import introduction_jobs as jobs
    row = _asked_of(user).filter(Introduction.id == introduction_id).first()
    if row is None or _unsaid_no(row) or _waits(row):
        return {"yours": jobs.introduction_json(
            jobs.own_introduction(user, introduction_id))}
    side = other_side(row, matching.Now([row]))
    if side is None:
        raise jobs.IntroductionError(jobs.GONE, 404, "gone")
    return {"theirs": side}


# ── One request at a time ───────────────────────────────────────────────

def _unanswered(user_id):
    """The requests to this person without an answer, the first asked
    first."""
    return Introduction.query.filter(
        Introduction.other_user_id == user_id,
        Introduction.state == "asked", Introduction.answer.is_(None)
        ).order_by(Introduction.asked_at, Introduction.id)


def _free_since(user_id):
    """The day the last request to this person ended, when nobody looked:
    its time was over, or it was answered or taken back. None when that
    isn't known: it can't be read any more and its time still runs."""
    ended = []
    for row in Introduction.query.filter(
            Introduction.other_user_id == user_id,
            Introduction.reached_at.isnot(None)):
        if row.state == "asked" and row.answer is None:
            if _now() < until(row):
                return None
            ended.append(until(row))
        elif row.answered_at is not None or row.state != "asked":
            ended.append(row.answered_at or row.state_at or until(row))
    return max(ended, default=None)


def _hand_over(user_id, look_back=False):
    """Give this person the next request when they have none to answer.
    The caller has locked their account, and commits.

    The two weeks of the next one begin now: something ended the one
    before at this moment. *look_back*: nothing did, the job looks. Then
    they began on the day the one before ended (``_free_since``), however
    long the job didn't run."""
    # Locked by id, as everywhere, and then taken in the order they asked.
    rows = sorted(
        _unanswered(user_id).order_by(None).order_by(Introduction.id)
        .populate_existing().with_for_update(of=Introduction),
        key=lambda r: (r.asked_at, r.id))
    now = matching.Now(rows)
    if any(not _waits(r) and _with_them(r, now) for r in rows):
        return
    free = _free_since(user_id) if look_back else None
    for row in rows:
        if not _waits(row):
            continue
        # An end from before it was asked for is not what it waited for:
        # that one is gone, with the day it went.
        asked = row.state_at or row.asked_at
        row.reached_at = free if free and free > asked else _now()
        if outcome(row) == "over":
            free = until(row)
            continue
        # The notice is there from now on, and shown while they can read
        # the request (``notices``).
        _tell(row)
        if _with_them(row, now):
            return
        # Else it can't be read (an intention changed, the asker takes no
        # part): its time runs, and it doesn't keep the next one waiting.


def give_next(user_id):
    """The same without an answer: the one before ran out, or can't be
    read any more. The account is locked only when there is something to
    hand over. Commits then."""
    rows = _unanswered(user_id).all()
    now = matching.Now(rows)
    if not any(_waits(r) for r in rows) or any(
            not _waits(r) and _with_them(r, now) for r in rows):
        return

    def work():
        lock_accounts([user_id])
        _hand_over(user_id, look_back=True)
    locked(work)


def move_on():
    """The job (tasks/introductions): ``give_next`` for everybody somebody
    waits for. What goes wrong with one of them stops nobody else. Nothing
    while the feature is off: the line counts back when it is on again."""
    from backend.utils.introduction_jobs import introductions_on
    if not introductions_on():
        return 0
    waited_for = sorted(i for (i,) in db.session.query(
        Introduction.other_user_id).filter(
        Introduction.state == "asked", Introduction.answer.is_(None),
        Introduction.reached_at.is_(None),
        Introduction.other_user_id.isnot(None)).distinct())
    for user_id in waited_for:
        try:
            give_next(user_id)
        except Exception:  # noqa: BLE001 - the others go on
            db.session.rollback()
            log.exception("Introductions: the next request for user %s",
                          user_id)
    return len(waited_for)


# ── Asking ──────────────────────────────────────────────────────────────

def _of_two(user, introduction_id):
    """The asker's introduction with an account, locked with both
    accounts: the switches and the cards stay as they are read here. For
    the work of ``locked``."""
    from backend.utils import introduction_jobs as jobs
    other = db.session.query(Introduction.other_user_id).filter_by(
        id=introduction_id, user_id=user.id).scalar()
    lock_accounts([user.id] + ([other] if other else []))
    row = jobs.own_introduction(user, introduction_id, lock=True)
    if row.public_person_id is not None:
        raise jobs.IntroductionError(NOT_IN_LOORE, 409, "not_in_loore")
    return row


def _other_way(row):
    """The other person's own introduction to this one's user, when their
    search found that user too. The accounts are locked already."""
    return Introduction.query.filter_by(
        user_id=row.other_user_id, other_user_id=row.user_id
        ).populate_existing().with_for_update(of=Introduction).first()


def _refuse_asked(theirs):
    """*theirs*: a request of the other person's to the one who wants to
    ask now. They can ask only after they said no to it and its time is
    over: they have not been the one who asked yet."""
    from backend.utils import introduction_jobs as jobs
    stands = outcome(theirs)
    if stands == "met":
        raise jobs.IntroductionError(ANSWERED, 409, "answered")
    if (stands == "asked"
            and theirs.user_id in matching.hid(theirs.other_user_id)):
        # Nobody reads that request. They ask like anybody else, and a
        # refusal would tell them why.
        return
    if stands == "asked" and theirs.answer is None and _open(
            theirs, matching.Now([theirs])):
        if _waits(theirs):
            # They want to meet that very person: it needs no turn.
            theirs.reached_at = _now()
            _tell(theirs)
            # Kept, although their own press is refused.
            db.session.commit()
        raise jobs.IntroductionError(ASKED_YOU, 409, "asked_you")
    if stands == "asked" or theirs.answer is None:
        raise jobs.IntroductionError(jobs.GONE, 409, "gone")


def ask(user, introduction_id):
    """"Introduce us". A second press is the same request, and so is one
    after it was taken back. Commits."""
    return locked(lambda: _ask(user, introduction_id))


def _ask(user, introduction_id):
    from backend.utils import introduction_jobs as jobs
    row = _of_two(user, introduction_id)
    if row.state == "asked":
        return row
    if row.state == "set_aside":
        raise jobs.IntroductionError(SET_ASIDE, 409, "set_aside")
    if outcome(row) == "over":
        raise jobs.IntroductionError(TIME_OVER, 409, "over")
    theirs = _other_way(row)
    if theirs is not None and theirs.state == "asked":
        _refuse_asked(theirs)
    contact = None
    if not meet_in_thread(user, db.session.get(User, row.other_user_id)):
        contact = card_of(user.id)["contact"]
        if not contact:
            raise jobs.IntroductionError(
                CONTACT_MISSING, 409, "contact_missing")
    row.state, row.state_at = "asked", _now()
    row.asked_at = row.asked_at or _now()
    row.set_text("contact", contact)
    if (theirs is not None and theirs.state == "set_aside"
            and row.answer is None):
        row.answer = "no"   # _unsaid_no
    if row.answer is None:
        _queue(row)
    else:
        row.reached_at = row.reached_at or _now()
    return row


def _queue(row):
    """*row* goes to the other person, or waits for its turn. One that
    comes back (taken back, or their "Not for me" undone) waits, too, when
    another one is with them by now."""
    others = _unanswered(row.other_user_id).filter(
        Introduction.id != row.id).all()
    now = matching.Now(others)
    if any(not _waits(r) and _with_them(r, now) for r in others):
        row.reached_at = None
    elif row.reached_at is None:
        _hand_over(row.other_user_id)
    else:
        _tell(row)


def _take_back(row):
    """Nobody but the asker sees it now. ``asked_at`` stays, because the
    time of this pair runs on, and so does the other person's notice, which
    is not shown meanwhile (``notices``)."""
    row.state, row.state_at, row.contact = "new", _now(), None


def withdraw(user, introduction_id):
    """The asker takes it back while there is no yes. A "no" given
    meanwhile stays, unsaid: asked again, the person is not. Commits."""
    return locked(lambda: _withdraw(user, introduction_id))


def _withdraw(user, introduction_id):
    from backend.utils import introduction_jobs as jobs
    row = _of_two(user, introduction_id)
    if outcome(row) != "asked":
        raise jobs.IntroductionError(NOT_ASKED, 409, "not_asked")
    other, left = row.other_user_id, row.content is not None
    if left:
        _take_back(row)
    else:
        # Nothing is left of it that could be asked again.
        db.session.delete(row)
    if other is not None:
        _hand_over(other)
    return row if left else None


def mark(user, introduction_id, state, reason=None, note=None):
    """The user's "Not for me" on their own introduction, or its undo
    ("new"). It is also their answer when the other person has asked:
    after "Not for me" that request is not shown to them, after the undo
    it is, for the time that is left. Commits."""
    return locked(lambda: _mark(user, introduction_id, state, reason, note))


def _mark(user, introduction_id, state, reason, note):
    from backend.utils import introduction_jobs as jobs
    row = _of_two(user, introduction_id)
    if row.state == "asked" or outcome(row) == "over":
        raise jobs.IntroductionError(TAKE_BACK_FIRST, 409, "asked")
    theirs = _other_way(row)
    stands = outcome(theirs) if theirs is not None else None
    if stands == "met":
        raise jobs.IntroductionError(ANSWERED, 409, "answered")
    if stands is not None and stands != "over" and (
            theirs.asked_at is not None):
        if state == "new":
            theirs.answer = theirs.answered_at = None
            if theirs.state == "asked":
                _queue(theirs)
        elif theirs.answer is None and theirs.state == "asked":
            theirs.answer = "no"   # _unsaid_no
            theirs.reached_at = theirs.reached_at or _now()
            _hand_over(user.id)
    jobs.set_state(row, state, reason, note)
    return row


def answer(user, introduction_id, kind):
    """The other person's yes or no. A no may still become a yes while the
    asker has not been told that it is over; a yes stays. Commits."""
    from backend.utils.circles import circles_enabled
    # A yes can open a thread, whose entry has a key of its own.
    row = locked(lambda: _answer(user, introduction_id, kind),
                 new_texts=int(kind == "yes" and circles_enabled(user)))
    return other_side(row, matching.Now([row]))


def _answer(user, introduction_id, kind):
    from backend.utils import introduction_jobs as jobs
    asker = _asked_of(user).filter(
        Introduction.id == introduction_id).with_entities(
        Introduction.user_id).scalar()
    lock_accounts([i for i in (user.id, asker) if i is not None])
    row = _asked_of(user).filter(
        Introduction.id == introduction_id).populate_existing(
        ).with_for_update(of=Introduction).first()
    side = other_side(row, matching.Now([row])) if row is not None else None
    if side is None:
        raise jobs.IntroductionError(jobs.GONE, 404, "gone")
    if side["state"] == "met":
        if kind == "yes":
            return row
        raise jobs.IntroductionError(ANSWERED, 409, "answered")
    if kind == "yes":
        _meet(row, user)
        _notify(row.user_id, MADE, row)
    row.answer, row.answered_at = kind, _now()
    own = _other_way(row)
    aside = "set_aside" if kind == "no" else "new"
    if own is not None and own.state in ("new", "set_aside") and (
            own.state != aside):
        jobs.set_state(own, aside)
    _notices_of(user.id, REQUEST, row).filter_by(status="unread").update(
        {"status": "read", "read_at": _now()}, synchronize_session=False)
    _hand_over(user.id)
    return row


def _meet(row, user):
    """What a yes of *user* gives both: the thread, or the contacts. An
    introduction that was asked for without a contact can only end in a
    thread: when none can be opened, the yes is refused, and said to be."""
    from backend.utils import introduction_jobs as jobs
    from backend.utils.thread_of_two import CannotOpen, open_thread_of_two
    asker = db.session.get(User, row.user_id)
    if not meet_in_thread(asker, user):
        if row.contact is None:
            raise jobs.IntroductionError(NO_THREAD, 409, "no_thread")
        contact = card_of(user.id)["contact"]
        if not contact:
            raise jobs.IntroductionError(
                CONTACT_MISSING, 409, "contact_missing")
        row.set_text("other_contact", contact)
        return
    ours, theirs = _sides(row)
    try:
        entry = open_thread_of_two(
            asker, user, _thread_text(ours, name_of(user)),
            _thread_text(theirs, name_of(asker)))
    except CannotOpen as e:
        log.warning("Introduction %s: no thread (%s)", row.id, e)
        raise jobs.IntroductionError(NO_THREAD, 409, "no_thread")
    row.thread_node_id = entry.id


# What a name could do in a text that is shown as Markdown.
_MARKDOWN = re.compile(r"([\\`*_\[\]<>#~|])")


def _thread_text(texts, name):
    """The introduction as one of the two read it, for the top of their
    thread. The name is the other person's own words: it stays a name."""
    from backend.utils.introduction_jobs import text_parts
    name = _MARKDOWN.sub(r"\\\1", name.translate({
        ord("{"): "(", ord("}"): ")"}))
    return "\n\n".join([f"**{texts['title']}**", *text_parts(texts, name)])


# ── The notices ─────────────────────────────────────────────────────────

_STORED = {REQUEST: "Somebody would like to meet you",
           MADE: "An introduction you asked for came about"}


def _notify(user_id, kind, row):
    """In the caller's transaction. A notice is stored in plain text, so
    it holds nothing of either person: ``notices`` puts in what they read,
    each time it is shown."""
    db.session.add(UserNotification(
        user_id=user_id, type=kind, title=_STORED[kind],
        link=f"{PATH}{row.id}"))


def _tell(row):
    """The notice of a request, once for each pair."""
    if not _notices_of(row.other_user_id, REQUEST, row).count():
        _notify(row.other_user_id, REQUEST, row)


def _notices_of(user_id, kind, row):
    return UserNotification.query.filter_by(
        user_id=user_id, type=kind, link=f"{PATH}{row.id}")


def _first_words(text):
    """The first sentence of a published intention, on one line."""
    line = " ".join((text or "").strip().split("\n")[0].split())
    for end in (". ", "! ", "? "):
        line = line.split(end)[0] if end in line else line
    line = line.rstrip(".")
    if len(line) > NOTICE_CHARS:
        line = line[:NOTICE_CHARS].rsplit(" ", 1)[0] + " …"
    return line


def _day(moment):
    return f"{moment:%B} {moment.day}"


def notices(user, unread):
    """What *user*'s unread notices of introductions say now: {notice id:
    {"title", "body", perhaps "link"} or None, when it is not theirs to
    read: taken back, over, or one of the two stopped taking part}. None
    too for the phone apps, which have no page the notice could lead to: it
    stays unread and waits for them on the web."""
    from backend.utils.client_platform import from_phone_app
    from backend.utils.introduction_jobs import introductions_available
    mine = [n for n in unread if n.type in NOTICES]
    if not mine:
        return {}
    if from_phone_app():
        return {n.id: None for n in mine}
    ids = {n.id: int(n.link[len(PATH):]) for n in mine}
    rows = {r.id: r for r in Introduction.query.filter(
        Introduction.id.in_(set(ids.values())))} if (
            introductions_available(user)) else {}
    now = matching.Now(rows.values())
    return {n.id: _notice(user, n.type, rows.get(ids[n.id]), now)
            for n in mine}


def _made_notice(row, name):
    """It leads to the thread, which starts with the introduction."""
    title = f"{name} said yes"
    thread = _thread_json(row, row.user_id)
    if thread is None:
        return {"title": title,
                "body": "You can now read how to reach them, and they can "
                        "read how to reach you."}
    if thread["id"] is None:
        return None
    return {"title": title,
            "body": "There is a thread now for the two of you. No other "
                    "user can read it.",
            "link": f"/node/{thread['id']}"}


def _notice(user, kind, row, now):
    if row is None:
        return None
    if kind == MADE:
        if row.user_id != user.id or outcome(row) != "met":
            return None
        person = own_side(row, now)["person"]
        if person is None:
            return None
        return _made_notice(row, person["name"])
    side = other_side(row, now) if row.other_user_id == user.id else None
    if side is None or side["state"] != "open":
        return None
    return {
        "title": "Somebody would like to meet you about your intention "
                 f"“{_first_words(side['own']['text'])}”",
        "body": "You can read what the two of you could do together, and "
                "who it is. If you say no, or don't answer by "
                f"{_day(until(row))}, they read only that it did not come "
                "about."}


# ── Deletion and the data download ──────────────────────────────────────

def of_account(user_id, before=None):
    """A filter: the introductions of others with this account in them."""
    cond = Introduction.other_user_id == user_id
    return cond if before is None else db.and_(
        cond, Introduction.created_at <= before)


def forget_account(user_id, before=None, own=None):
    """The person's content, or their account, is being deleted
    (utils/user_purge): their own introductions go (*own*, a filter; all
    of them without one), and what others have about them. One that waits
    for their answer is emptied and stays, so that the asker reads at the
    end of the time that it did not come about. Returns how many of each,
    by the purge's names for them. In a transaction of its own: it locks
    the accounts of others, and must not keep them for the rest of the
    purge. The caller reads the hidden rows too."""
    from backend.utils import introduction_notes
    if own is None:
        own = Introduction.user_id == user_id
        if before is not None:
            own = db.and_(own, Introduction.created_at <= before)
    both = db.or_(own, of_account(user_id, before))
    copies = introduction_notes.copies_of(
        [i for (i,) in db.session.query(Introduction.id).filter(both)])
    gone = None
    while gone is None:
        gone = locked(lambda: _forget_account(user_id, both),
                      new_texts=len(copies))
    return gone


def _lock_people_of(user_id, which):
    """Lock *user_id*, and whoever the introductions *which* (a filter)
    name, in the order of utils/row_locks. Returns those introductions,
    locked after them; None when one more person is named there by now."""
    from backend.models import PublicPerson

    def people(rows):
        rows = list(rows)
        return ({r.public_person_id for r in rows} - {None},
                {i for r in rows for i in (r.user_id, r.other_user_id)}
                - {None})
    persons, accounts = people(db.session.query(
        Introduction.public_person_id, Introduction.user_id,
        Introduction.other_user_id).filter(which))
    if persons:
        db.session.query(PublicPerson.id).filter(
            PublicPerson.id.in_(persons)).order_by(
            PublicPerson.id).with_for_update(key_share=True).all()
    lock_accounts(accounts | {user_id})
    # From here on nobody saves an introduction with this account: that
    # locks it first.
    rows = Introduction.query.filter(which).order_by(
        Introduction.id).populate_existing().with_for_update(
        of=Introduction).all()
    now = people(rows)
    return rows if (now[0] <= persons
                    and now[1] <= accounts | {user_id}) else None


def _forget_account(user_id, which):
    from backend.utils import introduction_notes
    # Locked before the copies are looked for: one of them may be made at
    # this moment (introduction_notes.attach).
    both = _lock_people_of(user_id, which)
    if both is None:
        return None
    rows = [r for r in both if r.other_user_id == user_id]
    mine = [r for r in both if r.user_id == user_id]
    ids = [r.id for r in both]
    introduction_notes.forget(ids)
    UserNotification.query.filter(
        UserNotification.type.in_(NOTICES),
        UserNotification.link.in_([f"{PATH}{i}" for i in ids])).delete(
        synchronize_session=False)
    for row in rows:
        if row.state != "asked" or row.answer == "yes":
            db.session.delete(row)
            continue
        for field in ("content", "contact", "other_contact",
                      "other_user_id", "other_share_id", "answer",
                      "answered_at", "note", "reason"):
            setattr(row, field, None)
        # One that waited has nobody to reach: its time runs from now on.
        row.reached_at = row.reached_at or _now()
    for row in mine:
        db.session.delete(row)
    return {"introduction.other_user_id": len(rows),
            "introduction": len(mine)}


def thread_part(thread):
    """Where the two met, for the download: [one line], or [] without a
    thread that is open to the person."""
    from backend.utils.public_html import base_url
    if not thread or thread["id"] is None:
        return []
    return ["The thread of the two of you: "
            f"{base_url()}/node/{thread['id']}"]


def _to_download(user):
    """[(request, said no at)], the newest first: the request as the user
    reads it now, or None when it is no longer theirs to read. Their "no"
    is theirs, so it is listed then too, without a word on why the rest is
    gone. An ``_unsaid_no`` is not listed: that they were asked would be
    news to them."""
    rows = Introduction.query.filter(
        Introduction.other_user_id == user.id,
        Introduction.asked_at.isnot(None)).order_by(
        Introduction.asked_at.desc()).all()
    now = matching.Now(rows)
    out = []
    for row in rows:
        side = other_side(row, now)
        said_no = (row.answered_at if row.answer == "no" else None)
        if side is not None or said_no is not None:
            out.append((side, said_no))
    return out


def iter_export_part(user):
    """What others asked the user, for the data download: what they can
    read of it now, their answer, and the contact they gave."""
    from backend.utils.introduction_jobs import text_parts
    for number, (side, said_no) in enumerate(_to_download(user), 1):
        heading = f"## Somebody asked to be introduced to you {number}"
        answered = (f"You said no, {said_no:%Y-%m-%d %H:%M:%S UTC}"
                    if said_no is not None else "")
        if side is None:
            yield f"{heading}\n\n**State:** {answered}\n\n---\n\n"
            continue
        person = side["person"]
        parts = [f"{heading}: {side['title']}",
                 "**State:** " + (answered or (
                     "You said yes" if side["state"] == "met"
                     else "Waits for your answer"))]
        parts += text_parts({k: side[k] for k in pipeline.TEXT_FIELDS},
                            person["name"])
        parts.append(f"From: {person['name']} (@{person['username']} on "
                     "Loore)" + (f". {person['about']}"
                                 if person["about"] else ""))
        if side["intention"]:
            parts.append("Their published intention: "
                         f"{side['intention']['text']}")
        if side["contact"]:
            parts += [f"Their contact: {side['contact']}",
                      f"The contact you gave: {side['asked']['contact']}"]
        parts += thread_part(side["thread"])
        yield "\n\n".join(parts) + "\n\n---\n\n"
