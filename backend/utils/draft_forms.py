"""Which draft a request of a writing form means (#1014, #1024, A.246).

One place (a new entry, a reply, an edit) can have several forms: the one
whose Send still waits for its answer and the one opened after it, two tabs,
two devices. So a form names itself and says what it knows, and the row its
request means is decided here. docs/DRAFTS.md has the contract with the
clients.

- ``form_key``: a random key the form makes when it is opened. A draft
  belongs to the form that wrote it last (``Draft.form_key``).
- ``revision``: a number the form raises with each change of its text or of
  a chosen setting. A draft keeps the one it was written with
  (``Draft.form_revision``; null: no form has written there).
- ``version``: what GET and a save answer for a draft; it stands for the row
  and for the text and the chosen settings it holds then. The form sends it
  back as ``continues`` (a save: the draft it goes on with) and as ``shown``
  (a deletion: what the person has seen).

From these follow:

- **A save** goes into the form's own draft, or into the one it continues
  while that is unchanged, else into a new one. It never overwrites a text
  that its form hasn't shown.
- **A deletion** takes the form's own draft up to the revision that was sent
  or discarded, and the drafts it has shown while they are unchanged. The
  answer to a Send never takes a text that was changed since. It also takes
  what is the beginning of the entry (``entry_id``): an earlier state of it.
- **Two requests at once**: each one writes or deletes a row only as it was
  when it was looked at (``Seen``), and otherwise looks again. What the new
  text needs from elsewhere (its encryption) is done before that.
- **A recording** that ends as an entry, or is discarded, leaves a text that
  a form has changed since (end_recording), and what is transcribed of it
  never goes over a form's text (put_transcript).

A request without ``form_key`` is from a client that doesn't know this. The
drafts without a key are its own; the one it is given loses its key, and what
it had before is APART then (hand_over). A recording's draft is APART until it
is given to such a client, or until one saves a text that goes on with the
recording's (unnamed_row).
"""
import hashlib
import hmac
import json
from collections import namedtuple
from datetime import timedelta
from os.path import commonprefix
from types import SimpleNamespace

from flask import abort, current_app, jsonify, make_response

from backend.extensions import db
from backend.models import Draft, Node, NodeTranscriptChunk
from backend.utils import recording_pieces
from backend.utils.draft_settings import settings_as_typed, store_settings
from backend.utils.encryption import encrypt_content

MAX_KEY_LENGTH = 64
_MAX_INTEGER = 2 ** 31 - 1
# INTRODUCED HEURISTIC (named in the PR): how often a request looks again for
# its row when another one changed it in between. After that a save takes a
# row of its own, which loses nothing.
_TRIES = 3

_VERSION_CONTEXT = b"loore-draft-version:"

Form = namedtuple("Form", "key revision versions session_id")
# Who ends a recording without being a writing form: the Voice screen.
NO_FORM = Form("", 0, [], None)
# The ``form_key`` of a draft that no form has written, and that no client
# without a key has open either: a recording's that nobody was given yet, or
# one of such a client from before it was given another.
APART = "-"
Seen = namedtuple("Seen", "id updated_at")


# ── What a request says ──────────────────────────────────────────────────

def of_body(data):
    """The form that a JSON body names (a save, save-as-node), or None. A
    field that is not what it should be: 400."""
    key = _key(data.get("form_key"))
    if key is None:
        return None
    revision = data.get("revision")
    if type(revision) is not int or not 0 <= revision <= _MAX_INTEGER:
        _refuse("revision")
    for field in ("continues", "session_id"):
        if not isinstance(data.get(field), (str, type(None))):
            _refuse(field)
    return Form(key, revision, [data.get("continues")],
                data.get("session_id"))


def of_query(args):
    """The same for a query (GET, DELETE). Without ``revision`` a deletion
    takes only the drafts named by ``shown``."""
    key = _key(args.get("form_key"))
    if key is None:
        return None
    revision = args.get("revision")
    if revision is not None:
        revision = _integer(revision)
        if revision is None:
            _refuse("revision")
    return Form(key, revision, args.getlist("shown"), args.get("session_id"))


def sent_text(args, user_id):
    """The text of the entry a deletion follows (``entry_id``, after a Send),
    or None."""
    if "entry_id" not in args:
        return None
    number = _integer(args["entry_id"])
    if number is None:
        _refuse("entry_id")
    entry = Node.query.filter_by(
        id=number, user_id=user_id, deleted_at=None).first()
    return entry and entry.get_content()


def _key(value):
    if value in (None, ""):
        return None
    if not isinstance(value, str) or len(value) > MAX_KEY_LENGTH \
            or value == APART:
        _refuse("form_key")
    return value


def _integer(text):
    """The number *text* is, or None; at most what a column takes."""
    if not text.isdecimal() or len(text) > 10 or int(text) > _MAX_INTEGER:
        return None
    return int(text)


def _refuse(field):
    abort(make_response(jsonify({"error": f"Invalid {field}"}), 400))


# ── A draft as somebody has seen it ──────────────────────────────────────

def version(draft):
    """The row, and a digest of the text and the chosen settings it holds.
    Made with the server's key: versions stand in addresses."""
    held = json.dumps([draft.id, draft.get_content(), draft.privacy_level,
                       draft.ai_usage])
    digest = hmac.new(current_app.config["SECRET_KEY"].encode(),
                      _VERSION_CONTEXT + held.encode(), hashlib.sha256)
    return f"{draft.id}-{digest.hexdigest()[:16]}"


def _of_version(rows, named):
    """The draft among *rows* that still is as *named* says, or None."""
    number = _integer((named or "").partition("-")[0])
    if number is None:
        return None
    draft = rows.filter(Draft.id == number).first()
    if draft is None or not hmac.compare_digest(
            version(draft).encode(), named.encode()):
        return None
    return draft


def seen(draft):
    """The row's state now, for write() and remove(). Whatever changes a
    draft's text or settings changes its time."""
    return Seen(draft.id, draft.updated_at)


def write(state, values):
    """Set *values* on the row if it still is in *state*; whether it was."""
    return bool(_unchanged(state).update(values, synchronize_session=False))


def remove(state):
    """Delete the row if it still is in *state*; whether it was. A
    recording's end is written down with it (recording_pieces.ending)."""
    return recording_pieces.ending(state.id, lambda: bool(
        _unchanged(state).delete(synchronize_session="fetch")))


def _unchanged(state):
    return Draft.query.filter(
        Draft.id == state.id, Draft.updated_at == state.updated_at)


def _holds(text, other):
    """Whether *other* is an earlier state of *text*: its beginning."""
    return text.strip().startswith(other.strip())


def _change(stored, text):
    """What makes *text* of *stored*, as a change at one place: how many
    characters are taken out, and how many are put in."""
    stored, text = stored.strip(), text.strip()
    if stored in text:
        return 0, len(text) - len(stored)
    start = len(commonprefix([stored, text]))
    end = len(commonprefix([stored[start:][::-1], text[start:][::-1]]))
    return len(stored) - start - end, len(text) - start - end


# ── Opening a form ───────────────────────────────────────────────────────

def for_opening(rows, form):
    """*rows* without the ones *form* wrote itself: a form that asks once
    more, because its first question got no answer, is told about the draft
    that was there before it. And without those that hold nothing, except a
    recording still to be turned into text, or one of which only the sound
    is there."""
    return rows.filter(
        Draft.form_key.is_distinct_from(form.key),
        db.or_(Draft.content != "", sound_alone_clause(), db.and_(
            Draft.session_id.isnot(None),
            Draft.streaming_status != "completed")))


def sound_alone_clause():
    """A dictation that ended and has no text: no word was heard in it, or
    the person took them all out and closed the form. Its sound is still
    there, so a form offers it like one whose text is to come, and the person
    decides about it."""
    return db.and_(
        Draft.session_id.isnot(None), Draft.label.is_(None),
        Draft.streaming_status.in_(("completed", "failed")),
        Draft.content == "",
        db.exists().where(NodeTranscriptChunk.session_id == Draft.session_id))


def is_sound_alone(draft):
    return not draft.content and db.session.query(Draft.id).filter(
        Draft.id == draft.id, sound_alone_clause()).first() is not None


def older_draft(rows, draft, entry_text=None, offered=False):
    """The newest of *rows* to offer beside *draft*, or None: one whose text
    isn't in the form already. *entry_text*: the entry's text, for an edit.
    There a text that is the beginning of another one is an edit of its own
    (the rest was taken out). *offered*: *draft* is a recording that the form
    only offers, so its text isn't in the form, and the newest text beside it
    is the form's own (#1027)."""
    shown = "" if offered else draft.get_content()
    for row in rows.filter(Draft.id != draft.id):
        text = row.get_content()
        if entry_text is None and _holds(shown, text):
            continue
        if not text.strip() or text in (shown, entry_text):
            continue
        if entry_text is not None and text == row.get_base_content():
            continue  # a change that was taken back
        return row
    return None


def hand_over(rows, *drafts):
    """*drafts*, of *rows* (as for save), go to a client that doesn't name its
    form: its saves and its deletions (routes/drafts) mean the drafts without
    a key. The others that have none are APART from now on: it had them in a
    form before this one. The form that wrote one of *drafts* goes on in it by
    its version until the client has changed it. One that was changed since it
    was looked at stays as it is."""
    given = [draft for draft in drafts if draft is not None]
    before = rows.filter(Draft.form_key.is_(None),
                         Draft.id.notin_([draft.id for draft in given]))
    states = [(seen(draft), None) for draft in given
              if draft.form_key is not None]
    states += [(seen(draft), APART) for draft in before]
    for state, key in states:
        write(state, {"form_key": key, "updated_at": state.updated_at})
    db.session.commit()


def unnamed_row(rows, text, typed):
    """The draft into which a client that doesn't name its form saves
    *text*: *typed*, the typed one it writes in (None: a new one), or that of
    the recording whose text it goes on with. Such a client doesn't say
    whether its form holds the dictated text or was open beside it, so that is
    told from the texts: it is the one that differs least, a recording's
    before a typed one if all of its text is still there. The other recordings
    are set APART, until the client is given one of them: what it deletes
    later is this text, not theirs.

    INTRODUCED HEURISTIC (named in the PR): a text goes on with a recording's
    if at least half of that is still in it. Two texts written apart have next
    to nothing in common, and who changes a text seldom takes out more than
    half of it between two saves. If they do, both stay."""
    recordings = rows.populate_existing().filter(
        Draft.session_id.isnot(None),
        db.or_(Draft.form_key.is_(None), Draft.form_key == APART)).all()
    if not recordings:
        return typed
    others, near = [], []
    for draft in recordings:
        stored = draft.get_content().strip()
        out, put_in = _change(stored, text)
        if out and draft.form_key is None:
            others.append(draft)
        if stored and 2 * out <= len(stored):
            near.append((out and out + put_in, draft))
    if typed is not None:
        near.append((sum(_change(typed.get_content(), text)), typed))
    chosen = min(near, key=lambda one: one[0], default=(0, None))[1]
    apart = [seen(draft) for draft in others if draft is not chosen]
    for state in apart:
        write(state, {"form_key": APART, "updated_at": state.updated_at})
    if apart:
        db.session.commit()  # no lock on them while the text is written
    return chosen


# ── A save ───────────────────────────────────────────────────────────────

def save(rows, form, content, settings, base, user, node=None, parent=None,
         unnamed=None):
    """Keep *content* and *settings* (draft_settings.chosen_settings) of
    *form* and return its draft; the caller commits. *rows*: the drafts of
    the place that no recording is writing to. *base*: the entry's text an
    edit is written on, or None. *unnamed*: looks for the row when *form* is
    None, a client that doesn't name it."""
    encrypted = encrypt_content(content)
    rows = rows.populate_existing()

    def columns(draft):
        kept = SimpleNamespace(
            session_id=draft.session_id, privacy_level=draft.privacy_level,
            ai_usage=draft.ai_usage, started_ai_usage=draft.started_ai_usage)
        store_settings(kept, settings, user, node=node, parent=parent)
        values = {
            "privacy_level": kept.privacy_level, "ai_usage": kept.ai_usage,
            "started_ai_usage": kept.started_ai_usage, "content": encrypted,
            "form_key": form and form.key,
            "form_revision": form.revision if form else 0}
        if base is not None and draft.get_base_content() != base:
            values["base_content"] = encrypt_content(base)
        return values

    for _ in range(_TRIES):
        draft = _row_for(rows, form) if form else unnamed()
        if draft is None:
            break
        state = seen(draft)
        if form and _is_later(draft, form):
            return draft  # an earlier state of the text, arriving late
        if write(state, columns(draft)):
            # The form's text was in another row before: typed, or taken over
            # from an older typed draft, and then dictated.
            others = rows.filter(Draft.id != draft.id)
            taken = form and _of_version(
                others.filter(Draft.session_id.is_(None)), form.versions[0])
            for row in [*([taken] if taken else []), *_own(others, form)]:
                if not _is_later(row, form):
                    remove(seen(row))
            return draft
        db.session.expire(draft)
    draft = Draft(user_id=user.id, node_id=node.id if node else None,
                  parent_id=parent.id if parent else None)
    for column, value in columns(draft).items():
        setattr(draft, column, value)
    db.session.add(draft)
    return draft


def _own(rows, form):
    """The drafts *form* wrote last, the latest first."""
    return rows.filter(Draft.form_key == form.key).order_by(None).order_by(
        Draft.form_revision.desc(), Draft.id.desc()) if form else []


def keep_latest(rows, form):
    """After the commit of a new draft of *form*: two saves of one form that
    arrive at the same moment (one on its way when the page is left, and the
    last one, which goes out then) can each have made a draft. The one with
    the latest revision stays."""
    for row in list(_own(rows, form))[1:]:
        remove(seen(row))
    db.session.commit()


def _is_later(draft, form):
    """Whether *form* wrote this after the revision its request names."""
    return draft.form_key == form.key and form.revision is not None \
        and draft.form_revision > form.revision


def _row_for(rows, form):
    """The row a save of *form* goes into, None: a new one. The recording's
    whose text the form holds; else the form's own; else the one it
    continues, unless that was changed."""
    return _recorded(rows, form) or _own(rows, form).first() \
        or _of_version(rows, form.versions[0])


def _recorded(rows, form):
    """The draft of the recording whose text *form* holds, or None; also
    when another form has written there."""
    return rows.filter(
        Draft.session_id == form.session_id,
        db.or_(Draft.form_key == form.key, Draft.form_revision.is_(None))
    ).first() if form.session_id else None


# ── A deletion ───────────────────────────────────────────────────────────

def delete(rows, form, sent=None):
    """Delete what *form* sent or discarded, among *rows* (as for save), and
    commit. *sent*: the text of the entry it is now (sent_text), else None.
    Returns whether there was anything."""
    named = [_of_version(rows, one) for one in form.versions]
    if form.revision is not None:
        # A dictated text can be discarded before its first save.
        named += [*_own(rows, form), _recorded(rows, form)]
    named = {draft.id: draft for draft in named
             if draft is not None and not _is_later(draft, form)}
    gone = [draft for draft in named.values() if remove(seen(draft))]
    # An earlier state of what was sent (the last save of a form that was
    # closed) goes too: all of it is in the entry. No recording: its sound is
    # more than its text. After a discard its words are nowhere else.
    if gone and sent is not None:
        for row in rows.filter(Draft.id.notin_(list(named)),
                               Draft.session_id.is_(None)):
            if _holds(sent, row.get_content()):
                remove(seen(row))
    db.session.commit()
    return bool(gone)


# ── A recording ──────────────────────────────────────────────────────────

def put_transcript(draft, text=None, encrypted=None):
    """What is transcribed of a recording so far, into its draft, unless a
    form has written there: then the text is that form's. *encrypted*: the
    text, by a caller that has locked the row and encrypted it before. The
    caller commits."""
    if encrypted is None:
        encrypted = encrypt_content(text)
    Draft.query.filter(
        Draft.id == draft.id, Draft.form_revision.is_(None)).update(
        {"content": encrypted}, synchronize_session=False)


def end_recording(session_id, user_id, form, sent=None):
    """The draft of a recording whose sound belongs to an entry now, or is
    deleted. It goes too, unless it holds a text that another form has made
    of it, or this one since: that one stays, as a typed draft, unless it is
    empty. *form*: who saved or discarded the recording (None: a client that
    doesn't name it); *sent*: the text it was saved with. The caller
    commits."""
    row = Draft.query.populate_existing().filter_by(
        session_id=session_id, user_id=user_id)
    for _ in range(_TRIES):
        draft = row.first()
        if draft is None:
            return
        state = seen(draft)
        own = draft.form_key == form.key and draft.form_revision <= (
            form.revision or 0) if form else draft.form_key in (None, APART)
        text = draft.get_content().strip()
        over = own or draft.form_revision is None or not text or (
            sent is not None and _holds(sent, text))
        done = remove(state) if over else recording_pieces.ending(
            state.id, lambda: write(state, {
                "session_id": None, "streaming_status": None,
                "streaming_total_chunks": None, "label": None,
                "streaming_heartbeat_at": None, "streaming_device_key": None,
                "streaming_audio_at": None, "streaming_alive_until": None,
                "streaming_end_index": None, "streaming_closed_at": None,
                "started_ai_usage": None,
                # As old as it was; not the very same time, see seen().
                "updated_at": state.updated_at + timedelta(microseconds=1),
                **settings_as_typed(draft, draft.user, node=draft.node,
                                    parent=draft.parent)}))
        if done:
            return
