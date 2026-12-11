"""The first reflection of a person who signs up uninvited (Peter,
2026-12-11), the second source of the free period (utils/free_period,
SOURCE_SIGNUP).

"The same rule for everyone. An uninvited person gets the prepared first
question, then the same dialog, then 14 days with no card. The
protections against abuse that exist stay: the 30-dollar ceiling per
person, an email to you above 10 new uninvited accounts a day, and the
waiting list from 20."

Dark behind UNINVITED_FREE_PERIOD, on top of COHORT_V1 and
PAYMENTS_ENABLED. With it off nothing here runs.

* The offer (free_period.offer_to_uninvited): an account let in (the
  request gate's waiting list from OUTSIDE_TRIALS_HOLD_PER_DAY applies
  first), with no access of its own, no free run used, and no invitation
  of the first letters bound to it, is offered a period of
  SUBSCRIPTION_TRIAL_DAYS at its first request: the same dialog, the same
  gate and the same limit as an invited person's.
* The thread (open_reflection): made at the person's first press on the
  first reflection's page, with no model call and no speech: a prompt
  node of the person's own under the first reflection's key
  (cohort.REFLECTION_KEY, so the limit counts it with any other first
  reflection of the account, and it has no tools) holding this file's
  prompt (backend/prompts/signup_first_reflection.txt), and under it
  Loore's first message, which is QUESTION itself. The person's turns
  count from their first write.
* The question's audio: one file, made once and played to everyone
  (question_audio_path; never made here, see the PR's "Needs Peter"). The
  web's first-reflection page plays it, and the question node's own
  speech is that file (routes/nodes), never a speech request. Without
  the file the question is text only.

The record (models.SignupReflection) keeps ids and times only, as the
invitation keeps them for an invited person.
"""
import hashlib
import logging
import os
import pathlib
from datetime import datetime

from backend.extensions import db
from backend.models import Node, SignupReflection

logger = logging.getLogger(__name__)

# The question every uninvited person's first reflection opens with
# (Peter, 2026-12-11). One place: the web and the iPhone read it from the
# who-am-I (free_period.payload), the prompt fills it in, and the audio
# file's name is keyed on it (a new wording plays no old audio).
QUESTION = (
    "What brought you here, at this point in your life? Take a moment to "
    "look back at the choices you made, and at the lucky and unlucky "
    "events without which you would not be here now.")

# The web's first-reflection page (frontend/src/pages/FirstReflectionPage).
START_PATH = "/first-reflection"
# Where the question's audio is served (routes/free_period).
AUDIO_ROUTE = "/api/free-period/question.mp3"
PROMPT_FILE = "signup_first_reflection.txt"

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


def audio_dir():
    """Under the folder every stored audio file of the server is in
    (utils/audio_storage.AUDIO_STORAGE_ROOT: AUDIO_STORAGE_PATH made
    absolute once, when the app starts), so a command run with the app's
    environment and working directory looks where the server looks."""
    from backend.utils import audio_storage
    return pathlib.Path(audio_storage.AUDIO_STORAGE_ROOT) / "shared" / \
        "first-reflection"


def question_audio_path():
    """``<AUDIO_STORAGE_ROOT>/shared/first-reflection/question-<key>.mp3``,
    an absolute path: where the file is looked for (it is placed there by
    hand, see the PR)."""
    return audio_dir() / f"question-{audio_key()}.mp3"


def question_audio_url():
    """Where the clients fetch the question's audio, or None when the file
    is not there (text only)."""
    try:
        if question_audio_path().is_file():
            return f"{AUDIO_ROUTE}?v={audio_key()}"
    except OSError:
        logger.warning("Question audio: the folder could not be read")
    return None


def question_json(user=None):
    """The question, its audio (None without the file), and, once the
    person's thread exists, the node that holds it (Voice opened under it
    shows it in place of its everyday question)."""
    out = {"text": QUESTION, "audio": question_audio_url(), "node_id": None}
    if user is not None:
        record = record_of(getattr(user, "id", None))
        node = question_node(record)
        if node is not None and root_of(record, user.id) is not None:
            out["node_id"] = node.id
    return out


# ── The record and the thread ───────────────────────────────────────────

def record_of(user_id):
    if user_id is None:
        return None
    return SignupReflection.query.filter_by(user_id=user_id).first()


def root_of(record, user_id):
    """The thread's prompt node, when it is the person's own, alive,
    first-reflection prompt node; else None."""
    from backend.utils.cohort import REFLECTION_KEY, own_node
    if record is None or not record.reflection_node_id:
        return None
    root = db.session.get(Node, record.reflection_node_id)
    if not own_node(root, user_id) or root.get_prompt_key() != REFLECTION_KEY:
        return None
    return root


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
    """*node* is the question an uninvited person's first reflection
    opened with: its speech is the one file (question_audio_url), never a
    speech request. One indexed lookup, for a completed reply of Loore's
    only."""
    if (node is None or node.node_type != "llm"
            or node.llm_task_status != "completed" or node.parent_id is None):
        return False
    return db.session.query(SignupReflection.id).filter(
        SignupReflection.reflection_question_node_id == node.id,
        SignupReflection.reflection_node_id == node.parent_id,
    ).first() is not None


def reflection_of(user):
    """*user*'s first reflection with its limit's record
    (free_period.FirstReflection), once its thread exists; else None."""
    from backend.utils.free_period import FirstReflection
    record = record_of(getattr(user, "id", None))
    root = root_of(record, user.id) if record is not None else None
    if root is None:
        return None
    return FirstReflection(root.id, QUESTION, record)


def prompt_text(days):
    """The thread's prompt: this file's, with the question and the line on
    what the free period costs filled in (cohort.reflection_prompt_text
    for an invited person). {user_profile} and {user_intentions} stay for
    the prompt layer, which fills them from the versions pinned on the
    thread's prompt node."""
    from backend.utils.cohort import _fill
    from backend.utils.free_period import cost_line
    from backend.utils.prompts import PROMPTS_DIR
    with open(os.path.join(PROMPTS_DIR, PROMPT_FILE), encoding="utf-8") as f:
        section = f.read()
    return _fill(section, {
        "{first_question}": QUESTION,
        "{free_period_cost}": cost_line(days),
    })


def _make_thread(record, user):
    """The prompt node (private, the person's own, the first reflection's
    key, its prompt a version of the person's) and under it Loore's first
    message holding the question, on the model the thread's next reply
    runs on (first_reflection.reply_model: the account's own, never
    another provider's), written. No model call, no speech. Flushes."""
    from backend.utils.cohort import reflection_prompt_version
    from backend.utils.context_artifacts import attach_context_artifacts
    from backend.utils.first_reflection import _model_account, reply_model
    from backend.utils.tokens import approximate_token_count
    version = reflection_prompt_version(
        user.id, prompt_text(user.free_period_days or 14))
    root = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                node_type="user", privacy_level="private",
                ai_usage=user.default_ai_usage)
    db.session.add(root)
    db.session.flush()
    attach_context_artifacts(root.id, user.id, prompt_record=version)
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
    # The first message is the question: the person's turns count from
    # their first write (free_period._opening_said_question).
    record.reflection_opening_checked_id = node.id
    return root, node


def open_reflection(user):
    """The person's press on the first reflection's page: their thread,
    made now when there is none (or the one there was is gone). Returns
    (root, created). Commits."""
    from sqlalchemy.exc import IntegrityError
    record = record_of(user.id)
    if record is None:
        record = SignupReflection(user_id=user.id, created_at=datetime.utcnow())
        db.session.add(record)
        try:
            db.session.flush()
        except IntegrityError:
            # Another press a moment ago made it.
            db.session.rollback()
            record = record_of(user.id)
    root = root_of(record, user.id)
    if root is not None and question_node(record) is not None:
        return root, False
    root, _node = _make_thread(record, user)
    db.session.commit()
    return root, True


def tip_of(root, user_id):
    from backend.utils.cohort import thread_path
    tip_id, _ = thread_path(root.id, user_id)
    return db.session.get(Node, tip_id) if tip_id else None


def open_paths(record, root, tip):
    """Where the web opens the thread: at its tip, as an invited person's
    (routes/cohort._open_paths), except at the question itself, where
    Voice opens at the record button (the question's audio is the page's,
    never a speech request)."""
    if tip is None:
        return None
    if record is not None and tip.id == record.reflection_question_node_id:
        return {"text": f"/node/{tip.id}", "voice": f"/voice?parent={tip.id}"}
    from backend.routes.cohort import _open_paths
    return _open_paths(tip, root)


def no_reflection(user):
    """An account set to No AI whose first reflection was never made: no
    model may hold it, so there is none to open; the clients show the
    dialog directly, with a sentence saying why (``ai_off``)."""
    from backend.utils.privacy import account_allows_ai
    if account_allows_ai(user):
        return False
    return root_of(record_of(user.id), user.id) is None


def paths(user):
    """Where the web takes a person whose free period has not started:
    the first reflection's page, and the thread at its tip once it was
    made; no page for an account set to No AI without a thread
    (no_reflection). Ids only."""
    record = record_of(user.id)
    out = {"letter": None, "start": START_PATH, "reflection": None}
    root = root_of(record, user.id)
    if root is not None:
        tip = tip_of(root, user.id)
        out["reflection"] = f"/node/{(tip.id if tip else root.id)}"
    elif no_reflection(user):
        out["start"] = None
    return out


def reflection_json(user):
    """GET /api/free-period's ``reflection`` for an uninvited person."""
    record = record_of(user.id)
    root = root_of(record, user.id)
    out = {"letter_path": None, "start_path": START_PATH, "open": None,
           "started": root is not None, "usage": None,
           "question": question_json(user)}
    if root is not None:
        out["open"] = open_paths(record, root, tip_of(root, user.id))
        out["root_id"] = root.id
    return out


def forget_for_purge(user_id):
    """The account's content is deleted: its record goes (ids and times).
    Returns how many rows went. The caller commits."""
    return SignupReflection.query.filter(
        SignupReflection.user_id == user_id).delete(synchronize_session=False)
