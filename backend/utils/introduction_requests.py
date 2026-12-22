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
* Both, after a yes: the contact the other one gave for this.

What they read of each other is what the other one made for others: the
published intention, and the name and the sentence of their card
(IntroductionCard). It is read from the account each time, so what is
changed or taken back there is changed or gone here.
"""
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import Introduction, IntroductionCard, UserNotification
from backend.utils import intention_matching as matching
from backend.utils import introductions as pipeline
from backend.utils.timefmt import iso_utc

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
NOT_ASKED = "This can't be taken back any more."
TAKE_BACK_FIRST = "You asked to be introduced to this person."
ANSWERED = "You said yes already, and both of you have the other's contact."


def _now():
    return datetime.utcnow()


# ── The card ────────────────────────────────────────────────────────────

def card_of(user_id):
    row = IntroductionCard.query.filter_by(user_id=user_id).first()
    card = row.get_card() if row is not None else {}
    return {k: card.get(k) or "" for k in ("name", "about", "contact")}


def name_of(user):
    return card_of(user.id)["name"] or user.username


def card_json(user):
    """The card for its owner. ``suggested_contact``: their X account when
    Loore knows it, to accept or to replace; it is not given to anybody
    until they save it."""
    from backend.utils.own_tweets import verified_x_account
    account = verified_x_account(user)
    return {**card_of(user.id), "username": user.username,
            "suggested_contact": (f"@{account['handle']} on X"
                                  if account else "")}


def save_card(user, card):
    """The three texts, as the person wrote them. A new contact also goes
    with what they asked for and nobody answered yes to so far. Commits."""
    from backend.utils.hidden_rows import drop_hidden_introduction_card
    from backend.utils.introduction_jobs import lock_accounts
    db.session.commit()
    lock_accounts([user.id])
    row = IntroductionCard.query.filter_by(user_id=user.id).first()
    if row is None:
        drop_hidden_introduction_card(user.id)
        row = IntroductionCard(user_id=user.id)
        db.session.add(row)
    row.set_card({k: card[k] for k in ("name", "about", "contact")})
    row.updated_at = _now()
    if card["contact"]:
        for asked in Introduction.query.filter_by(
                user_id=user.id, state="asked").order_by(
                Introduction.id).with_for_update(of=Introduction):
            if asked.answer != "yes" and asked.content is not None:
                asked.set_text("contact", card["contact"])
    db.session.commit()


# ── Where an introduction stands ────────────────────────────────────────

def until(row):
    return row.asked_at + timedelta(days=ASK_DAYS)


def outcome(row):
    """The state the asker reads: "new", "set_aside", "asked", "met" or
    "over". A "no" is in none of them: it reads "asked" until the time is
    over, as silence does."""
    if row.state != "asked":
        return row.state
    if row.answer == "yes":
        return "met"
    return "asked" if _now() < until(row) else "over"


def _open(row, now):
    """Whether the other person may read and answer it: the time is not
    over, both take part, and both intentions are still public."""
    return bool(
        outcome(row) == "asked" and row.content is not None
        and all(matching.shown_to_others(now.account(i))
                for i in (row.user_id, row.other_user_id))
        and now.readable(row.user_id, row.own_share_id)
        and now.readable(row.other_user_id, row.other_share_id))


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
    out = {"state": state, "title": None, "person": None, "intention": None,
           "own": intention_json(now, row.user_id, row.own_share_id),
           "asked": ({"at": iso_utc(row.asked_at),
                      "until": iso_utc(until(row)),
                      "contact": row.get_text("contact")}
                     if row.state == "asked" else None),
           "contact": None, "their_side": None}
    other = now.account(row.other_user_id)
    if (state == "over" or row.content is None or other is None
            or other.deleted_at is not None):
        return out
    intention = intention_json(now, row.other_user_id, row.other_share_id)
    if state != "met" and intention is None:
        # Gone from here with the intention itself, which everybody can
        # see is no longer published.
        return out
    ours, theirs = _sides(row)
    person = person_json(other)
    return {**out, **pipeline.named(ours, person["name"]),
            "person": person, "intention": intention,
            "contact": (row.get_text("other_contact")
                        if state == "met" else None),
            # Word for word what the other person reads if asked.
            "their_side": pipeline.named(theirs, name_of(
                now.account(row.user_id)))}


def other_side(row, now):
    """The same introduction for the other person, or None when it is not
    theirs to read (any more)."""
    met = outcome(row) == "met" and row.content is not None
    if not met and not _open(row, now):
        return None
    asker = now.account(row.user_id)
    if asker is None or asker.deleted_at is not None:
        return None
    person = person_json(asker)
    return {"id": row.id,
            "state": "met" if met else "no" if row.answer == "no" else "open",
            **pipeline.named(_sides(row)[1], person["name"]),
            "person": person,
            "intention": intention_json(now, row.user_id, row.own_share_id),
            "own": intention_json(now, row.other_user_id,
                                  row.other_share_id),
            "asked": {"at": iso_utc(row.asked_at),
                      "until": iso_utc(until(row)),
                      "contact": row.get_text("other_contact")},
            "contact": row.get_text("contact") if met else None}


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


def without_answered(user, rows):
    """*rows* of *user*'s without the untouched ones with somebody who has
    asked them: that person's request is on the page instead."""
    asked_by = {i for (i,) in _asked_of(user).with_entities(
        Introduction.user_id)}
    return [r for r in rows if r.other_user_id not in asked_by
            or not matching.untouched(r)]


def one(user, introduction_id):
    """GET /api/introductions/<id>: {"yours": …} for whoever searched,
    {"theirs": …} for the other person."""
    from backend.utils import introduction_jobs as jobs
    row = _asked_of(user).filter(Introduction.id == introduction_id).first()
    if row is None:
        return {"yours": jobs.introduction_json(
            jobs.own_introduction(user, introduction_id))}
    side = other_side(row, matching.Now([row]))
    if side is None:
        raise jobs.IntroductionError(jobs.GONE, 404, "gone")
    return {"theirs": side}


# ── Asking ──────────────────────────────────────────────────────────────

def _of_two(user, introduction_id):
    """The asker's introduction with an account, locked with both
    accounts: the switches and the cards stay as they are read here."""
    from backend.utils import introduction_jobs as jobs
    row = jobs.own_introduction(user, introduction_id)
    if row.public_person_id is not None:
        raise jobs.IntroductionError(NOT_IN_LOORE, 409, "not_in_loore")
    # The commit makes what is read after the lock fresh.
    db.session.commit()
    jobs.lock_accounts([user.id] + (
        [row.other_user_id] if row.other_user_id else []))
    return jobs.own_introduction(user, introduction_id, lock=True)


def ask(user, introduction_id):
    """"Introduce us". A second press is the same request. Commits."""
    from backend.utils import introduction_jobs as jobs
    row = _of_two(user, introduction_id)
    if row.state == "asked":
        return row
    if row.state != "new" or not matching.takes_part(user):
        raise jobs.IntroductionError(jobs.GONE, 409, "gone")
    contact = card_of(user.id)["contact"]
    if not contact:
        raise jobs.IntroductionError(CONTACT_MISSING, 409, "contact_missing")
    # The other person may have been shown this one, too.
    back = Introduction.query.filter_by(
        user_id=row.other_user_id, other_user_id=user.id).with_for_update(
        of=Introduction).first()
    if back is not None and back.state == "asked":
        if outcome(back) == "over":
            raise jobs.IntroductionError(jobs.GONE, 409, "gone")
        raise jobs.IntroductionError(ASKED_YOU, 409, "asked_you")
    row.state, row.state_at, row.asked_at = "asked", _now(), _now()
    row.set_text("contact", contact)
    if back is not None and back.state == "set_aside":
        # They have said "Not for me" of the asker: that is their answer.
        row.answer = "no"
    if row.answer is None:
        _notify(row.other_user_id, REQUEST, row)
    db.session.commit()
    return row


def withdraw(user, introduction_id):
    """The asker takes it back while there is no yes: the other person's
    page and notice are gone. A "no" given meanwhile stays, unsaid: asked
    again, the person is not. Commits."""
    from backend.utils import introduction_jobs as jobs
    row = _of_two(user, introduction_id)
    if outcome(row) != "asked":
        raise jobs.IntroductionError(NOT_ASKED, 409, "not_asked")
    if row.content is None:
        # Nothing is left of it that could be asked again.
        db.session.delete(row)
        db.session.commit()
        return None
    _notices_of(row.other_user_id, REQUEST, row).delete(
        synchronize_session=False)
    row.state, row.state_at = "new", _now()
    row.asked_at = row.contact = None
    db.session.commit()
    return row


def answer(user, introduction_id, kind):
    """The other person's yes or no. A no may still become a yes while the
    asker has not been told that it is over; a yes stays. Commits."""
    from backend.utils import introduction_jobs as jobs
    asker = _asked_of(user).filter(
        Introduction.id == introduction_id).with_entities(
        Introduction.user_id).scalar()
    db.session.commit()
    jobs.lock_accounts([i for i in (user.id, asker) if i is not None])
    row = _asked_of(user).filter(
        Introduction.id == introduction_id).populate_existing(
        ).with_for_update(of=Introduction).first()
    side = other_side(row, matching.Now([row])) if row is not None else None
    if side is None:
        raise jobs.IntroductionError(jobs.GONE, 404, "gone")
    if side["state"] == "met":
        if kind == "yes":
            return side
        raise jobs.IntroductionError(ANSWERED, 409, "answered")
    if kind == "yes":
        contact = card_of(user.id)["contact"]
        if not contact:
            raise jobs.IntroductionError(
                CONTACT_MISSING, 409, "contact_missing")
        row.set_text("other_contact", contact)
        _notify(row.user_id, MADE, row)
    row.answer, row.answered_at = kind, _now()
    _notices_of(user.id, REQUEST, row).filter_by(status="unread").update(
        {"status": "read", "read_at": _now()}, synchronize_session=False)
    db.session.commit()
    return other_side(row, matching.Now([row]))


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
    return f"{moment.day} {moment:%B}"


def notices(user, unread):
    """What *user*'s unread notices of introductions say now: {notice id:
    {"title", "body"} or None, when it is no longer theirs to read: taken
    back, over, or one of the two stopped taking part}."""
    from backend.utils.introduction_jobs import introductions_available
    mine = [n for n in unread if n.type in NOTICES]
    if not mine:
        return {}
    ids = {n.id: int(n.link[len(PATH):]) for n in mine}
    rows = {r.id: r for r in Introduction.query.filter(
        Introduction.id.in_(set(ids.values())))} if (
            introductions_available(user)) else {}
    now = matching.Now(rows.values())
    return {n.id: _notice(user, n.type, rows.get(ids[n.id]), now)
            for n in mine}


def _notice(user, kind, row, now):
    if row is None:
        return None
    if kind == MADE:
        if row.user_id != user.id or outcome(row) != "met":
            return None
        person = own_side(row, now)["person"]
        if person is None:
            return None
        return {"title": f"{person['name']} said yes",
                "body": "You can now read how to reach them, and they can "
                        "read how to reach you."}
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


def forget_account(user_id, before=None):
    """The person's content, or their account, is being deleted
    (utils/user_purge): what others have about them goes. One that waits
    for their answer is emptied and stays, so that the asker reads at the
    end of the time that it did not come about. Returns how many. The
    caller commits, and reads the hidden rows too."""
    from backend.utils import introduction_notes
    own = db.session.query(Introduction.id).filter(
        Introduction.user_id == user_id)
    if before is not None:
        own = own.filter(Introduction.created_at <= before)
    rows = Introduction.query.filter(of_account(user_id, before)).all()
    ids = [i for (i,) in own] + [r.id for r in rows]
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
    db.session.flush()
    return len(rows)


def iter_export_part(user):
    """What others asked the user, for the data download: what they can
    read of it now, and the contact they gave."""
    from backend.utils.introduction_jobs import text_parts
    for number, side in enumerate(for_user(user), 1):
        person = side["person"]
        parts = [f"## Somebody asked to be introduced to you {number}: "
                 f"{side['title']}",
                 "**State:** " + ("You said yes" if side["state"] == "met"
                                  else "Waits for your answer")]
        parts += text_parts({k: side[k] for k in pipeline.TEXT_FIELDS},
                            person["name"])
        parts.append(f"From: {person['name']} (@{person['username']} on "
                     "Loore)" + (f". {person['about']}"
                                 if person["about"] else ""))
        if side["intention"]:
            parts.append("Their published intention: "
                         f"{side['intention']['text']}")
        if side["state"] == "met":
            parts += [f"Their contact: {side['contact']}",
                      f"The contact you gave: {side['asked']['contact']}"]
        yield "\n\n".join(parts) + "\n\n---\n\n"
