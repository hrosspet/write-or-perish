"""The free period of a person who signs up uninvited (Peter,
2026-12-11), the second source of the free period (utils/free_period,
SOURCE_SIGNUP), and the question their first reflection opens with.

"The same rule for everyone." Then, the same day: "uninvited users should
get the decision to start free period right after they sign up. The cost
of the first reflection is not that high in expectation, but it should
count towards their free limit".

Since 2026-12-14 ("we decided against card before the free period") it
runs with COHORT_V1 on and the Beta's rules applying (FREE_PERIODS_ENABLED
or PAYMENTS_ENABLED), for every approved account
without a letter; UNINVITED_FREE_PERIOD decides only whether such a
person is let in at sign-up (on) or waits for the admin first (off;
utils/free_period D8).

* The offer (free_period.offer_to_uninvited): an account let in or
  approved by the admin (the request gate's waiting list applies first),
  with no letter, no access of its own and no free run used, a prepared
  one too, is offered a period of SUBSCRIPTION_TRIAL_DAYS at its first
  request once it has accepted the terms. Before the start nothing of
  Loore is open for it
  (no first reflection either): the clients show the dialog that starts
  the period, and Account.
* The question (pending): once the period runs, the person lands on the
  usual Home page, whose heading is the question's first sentence
  (QUESTION_LEAD) while they have written nothing (Peter, 2026-12-22:
  "Normal Loore home page should be displayed, with this text inside the
  reflection. Possibly the first part of it also displayed directly as
  text on the homepage?"). Choosing Voice or Text there (open_reflection)
  makes an ordinary thread, as Text mode or Voice makes one
  (session_helpers.create_agentic_root under the person's own prompt for
  the mode), with Loore's first message being the question: no model
  call, no speech request. From there it is like any of their threads,
  inside the period, its cost counted toward the period's ceiling. An
  account set to No AI is not asked it.
* The question's audio: one file in the repository, made once with the
  replies' voice and played to everyone (question_audio_path; a new
  wording needs a new file, tests/test_signup_free_period says so). It is
  the question node's own speech (routes/nodes), never a speech request:
  Voice opens on it and says it as Loore's first message (Peter,
  2026-12-22: "It should be read out loud as Loore's first message").

The record (models.SignupReflection) keeps ids and times only.
"""
import hashlib
import logging
import pathlib
from datetime import datetime

from backend.extensions import db
from backend.models import Node, SignupReflection

logger = logging.getLogger(__name__)

# The question every uninvited person is asked first (Peter, 2026-12-11).
# One place: the web and the iPhone read it from the who-am-I
# (free_period.payload), and the audio file's name is keyed on it (a new
# wording plays no old audio).
# Its first sentence is what Home shows.
QUESTION_LEAD = "What brought you here, at this point in your life?"
QUESTION = QUESTION_LEAD + (
    " Take a moment to look back at the choices you made, and at the lucky "
    "and unlucky events without which you would not be here now.")

# The web's page before Home (frontend/src/pages/FirstReflectionPage).
QUESTION_PATH = "/first-reflection"
# Where the question's audio is served (routes/free_period).
AUDIO_ROUTE = "/api/free-period/question.mp3"
# The prompt an answer's thread is made under, per mode: Text mode's and
# Voice's own (routes/textmode.PROMPT_KEY, routes/voice.PROMPT_KEY).
PROMPT_KEYS = {"text": "textmode", "voice": "voice"}

AUDIO_DIR = pathlib.Path(__file__).resolve().parents[1] / "assets" / \
    "first-reflection"

AI_OFF = ("Your account is set to No AI, so Loore can't hold this "
          "conversation.")


def question():
    return QUESTION


# ── The question's audio (one file, made once) ──────────────────────────

def audio_key(text=None):
    """The file's key: the question's words, so a changed wording never
    plays the old recording."""
    raw = (text if text is not None else QUESTION).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def question_audio_path():
    """The file, in the repository beside the server's code
    (``backend/assets/first-reflection/question-<key>.mp3``)."""
    return AUDIO_DIR / f"question-{audio_key()}.mp3"


def question_audio_url():
    """Where the clients fetch the question's audio, or None when the file
    is not there (text only)."""
    try:
        if question_audio_path().is_file():
            return f"{AUDIO_ROUTE}?v={audio_key()}"
    except OSError:
        logger.warning("Question audio: the folder could not be read")
    return None


# ── The record and the thread ───────────────────────────────────────────

def record_of(user_id):
    if user_id is None:
        return None
    return SignupReflection.query.filter_by(user_id=user_id).first()


def root_of(record, user_id):
    """The thread's prompt node, when it is the person's own and alive;
    else None."""
    from backend.utils.cohort import own_node
    if record is None or not record.reflection_node_id:
        return None
    root = db.session.get(Node, record.reflection_node_id)
    return root if own_node(root, user_id) else None


def question_node(record):
    """Loore's first message (the question), alive under the root."""
    if record is None or not record.reflection_question_node_id:
        return None
    node = db.session.get(Node, record.reflection_question_node_id)
    if (node is None or node.deleted_at is not None
            or node.parent_id != record.reflection_node_id):
        return None
    return node


def is_question_node(node):
    """*node* is the question an uninvited person's thread opened with:
    its speech is the one file (question_audio_url), never a speech
    request. One indexed lookup, for a completed reply of Loore's only."""
    if (node is None or node.node_type != "llm"
            or node.llm_task_status != "completed" or node.parent_id is None):
        return False
    return db.session.query(SignupReflection.id).filter(
        SignupReflection.reflection_question_node_id == node.id,
        SignupReflection.reflection_node_id == node.parent_id,
    ).first() is not None


def pending(user):
    """The person is still to be shown the question: offered the
    uninvited sign-up's period and running it, AI allowed on the account,
    never answered (no thread made from it, even one deleted since) and
    not skipped."""
    from backend.utils import free_period as fp
    from backend.utils.privacy import account_allows_ai
    if getattr(user, "free_period_source", None) != fp.SOURCE_SIGNUP:
        return False
    if fp.state(user) != "running" or not account_allows_ai(user):
        return False
    record = record_of(user.id)
    return record is None or (record.dismissed_at is None
                              and not record.reflection_node_id)


def question_json(user=None):
    """The question, its first sentence (``lead``, Home's heading), its
    audio (None without the file), whether it is
    still to be shown (pending), and, once the person's thread exists, the
    node that holds it (Voice opened under it shows it in place of its
    everyday question)."""
    out = {"text": QUESTION, "lead": QUESTION_LEAD,
           "audio": question_audio_url(), "node_id": None, "pending": False}
    if user is not None:
        record = record_of(getattr(user, "id", None))
        node = question_node(record)
        if node is not None and root_of(record, user.id) is not None:
            out["node_id"] = node.id
        out["pending"] = pending(user)
    return out


def _record_for(user):
    from sqlalchemy.exc import IntegrityError
    record = record_of(user.id)
    if record is None:
        record = SignupReflection(user_id=user.id,
                                  created_at=datetime.utcnow())
        db.session.add(record)
        try:
            db.session.flush()
        except IntegrityError:
            # Another press a moment ago made it.
            db.session.rollback()
            record = record_of(user.id)
    return record


def _make_thread(record, user, mode):
    """An ordinary thread of the mode's (Text mode's or Voice's own prompt
    of the person's, session_helpers.create_agentic_root, as those modes
    make theirs) and under it Loore's first message holding the question,
    on the model the thread's next reply runs on (first_reflection.
    reply_model: the account's own, never another provider's), written.
    No model call, no speech. Flushes."""
    from backend.utils.first_reflection import _model_account, reply_model
    from backend.utils.session_helpers import create_agentic_root
    from backend.utils.tokens import approximate_token_count
    root = create_agentic_root(user.id, PROMPT_KEYS[mode], "private",
                               user.default_ai_usage)
    model_id = reply_model(user)
    node = Node(user_id=_model_account(model_id).id, parent_id=root.id,
                human_owner_id=user.id, node_type="llm", llm_model=model_id,
                llm_task_status="completed", llm_task_progress=100,
                privacy_level="private", ai_usage=root.ai_usage,
                token_count=approximate_token_count(QUESTION))
    node.set_content(QUESTION)
    db.session.add(node)
    db.session.flush()
    record.reflection_node_id = root.id
    record.reflection_question_node_id = node.id
    return root, node


def open_reflection(user, mode="text"):
    """The person answers the question: their thread, made now when there
    is none (or the one there was is gone). Returns (root, created).
    Commits."""
    record = _record_for(user)
    root = root_of(record, user.id)
    if root is not None and question_node(record) is not None:
        return root, False
    root, _node = _make_thread(record, user, mode)
    db.session.commit()
    return root, True


def dismiss(user):
    """The person skips the question: it is not shown again. Commits."""
    record = _record_for(user)
    if record.dismissed_at is None:
        record.dismissed_at = datetime.utcnow()
    db.session.commit()


def thread_node_ids(user_id):
    """The ids of the first question's thread in *user_id*'s account: its
    prompt node, Loore's question and everything under them (the person's
    answers and the replies), deleted ones included. Loore made the thread
    and asked the question, so the bundle load's own-writing rule
    (prefill_bundle_load.own_writing_reason) does not count it as writing
    the person brought to the account (A.202): a Yes to filling the
    account after the person answered is not refused because of it. One
    recursive query; ids only, nothing is read."""
    from backend.utils.thread_tree import subtree_walk
    record = record_of(user_id)
    if record is None or not record.reflection_node_id:
        return set()
    walk = subtree_walk([record.reflection_node_id])
    return {i for (i,) in db.session.query(walk.c.id)}


def tip_of(root, user_id):
    from backend.utils.cohort import thread_path
    tip_id, _ = thread_path(root.id, user_id)
    return db.session.get(Node, tip_id) if tip_id else None


def open_paths(record, root, tip):
    """Where the web opens the thread: at its tip, as any thread
    (routes/cohort._open_paths). At the question itself Voice says it as
    Loore's first message (``resume``), then waits at the record button;
    without the audio file it opens at the record button."""
    if tip is None:
        return None
    if record is not None and tip.id == record.reflection_question_node_id:
        voice = f"/voice?resume={tip.id}&parent={tip.id}" \
            if question_audio_url() else f"/voice?parent={tip.id}"
        return {"text": f"/node/{tip.id}", "voice": voice}
    from backend.routes.cohort import _open_paths
    return _open_paths(tip, root)


def reflection_json(user):
    """GET /api/free-period's ``reflection`` for an uninvited person: no
    letter, no first reflection before the start; the question and, once
    answered, where its thread opens."""
    record = record_of(user.id)
    root = root_of(record, user.id)
    out = {"letter_path": None, "open": None, "started": root is not None,
           "usage": None, "question": question_json(user)}
    if root is not None:
        out["open"] = open_paths(record, root, tip_of(root, user.id))
        out["root_id"] = root.id
    return out


def forget_for_purge(user_id):
    """The account's content is deleted: its record goes (ids and times).
    Returns how many rows went. The caller commits."""
    return SignupReflection.query.filter(
        SignupReflection.user_id == user_id).delete(synchronize_session=False)
