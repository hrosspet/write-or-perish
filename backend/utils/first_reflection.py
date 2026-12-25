"""First letters' first reflection (experiment, COHORT_V1; Peter,
2026-12-07; docs/experiments/FIRST-LETTERS.md, "The first reflection").

The private reflection an invited person starts from their letter is a
thread of their own under a prompt of its own (backend/prompts/
cohort_first_reflection.txt, utils/cohort.reflection_prompt_text). It has
no tools on any turn (session_helpers.TOOLLESS_PROMPT_KEYS): nothing in it
is written to memory, the to-do list or anywhere else. Its first message
is made ahead, so that nothing waits at the press:

* Drafted for the founder ("Draft it" on the letter screen, and where an
  invitation is added or edited by hand): ONE request on the invited
  person's own model (the model a reply of theirs would run on; never
  another provider's), at their account's cost, with the thread's prompt
  as the system prompt (their profile and intentions filled in) and the
  drafting instruction, which is not part of the stored prompt
  (drafting_instruction). It runs in the background (FirstMessageDraft,
  tasks/first_reflection.py) and only for an account nobody uses
  (letter_drafts.source_refusal): it reads the account's profile and
  intentions, and the founder reads what it wrote.
* Kept on the invitation (CohortInvitation.first_message), encrypted like
  the letter, the founder's to read and edit until the invitation is
  accepted.
* Made into the thread in the person's account when the invitation is
  submitted, or, without an account then, when it is accepted
  (build_thread): the prompt node (private, the person's own, key
  cohort_first_reflection, the prompt filled in) and under it an AI reply
  holding the first message, its speech requested at once.
* Made again when the founder changes the letter or the first message
  before acceptance, and removed for good by Not for me, by the founder's
  Close before acceptance, or with a deleted invitation, while the thread
  holds nothing the person wrote or said (remove_thread). Reopen makes it
  again.

The press ("Reflect by voice" / "Reflect in text", routes/cohort.
start_reflection) opens the thread made ahead: no model request and no
speech request then. Without a first message stored, the person's own
model writes it at the press (run_opening): the wait the thread made
ahead avoids.

Nothing here returns what the person wrote. The founder's routes get the
first message he can edit (until acceptance) and whether its speech is
ready (audio_state), nothing from the thread once the invitation is
accepted.
"""
import logging
import os
import pathlib
from datetime import datetime, timedelta

from backend.extensions import db
from backend.models import (
    APICostLog, Cohort, CohortInvitation, Draft, FirstMessageDraft,
    LetterDraft, Node, NodeContextArtifact, NodeVersion, TTSChunk, User,
    UserPrompt,
)
from backend.utils import cohort as ch

logger = logging.getLogger(__name__)

# ── Heuristics (named in docs/experiments/FIRST-LETTERS.md) ─────────────
# The longest first message the founder may store (the one Peter asked
# for is a few sentences and a question of up to 2,000 characters).
MAX_FIRST_MESSAGE_CHARS = 4_000
# A drafting request that has not ended this long after it was asked for
# is failed (a lost message, a killed worker), so "Draft it" works again.
JOB_TIMEOUT = timedelta(minutes=30)
# The speech of the first message (a few sentences, made in seconds) that
# is still pending or being made this long after its last change is taken
# as lost (its task died without saying so): the founder may make it
# again, acceptance asks for it again, and the press does not wait for it.
AUDIO_STALE_AFTER = timedelta(minutes=15)

# The cost rows on the invited person's account: the drafting request,
# and the speech of the first message made ahead (tasks/tts.log_tts_cost;
# not "tts", which counts as something the person did,
# activity.USER_REQUEST_TYPES).
REQUEST_TYPE = "cohort_first_message"
TTS_COST_TYPE = "cohort_tts"

# The drafting instruction (Peter, 2026-12-07; ask first, 2026-12-08),
# added only for the one drafting request, never stored in the thread's
# prompt. The first message does not hold the question: it asks whether
# the person is ready for it, and the thread's prompt has the model say
# the question, alone, once they are. Without a stored question the
# sentence about tweets is left out (the default question is not from
# them).
DRAFTING_WITH_QUESTION = (
    "Write the first message of this conversation. A short welcome in one "
    "or two sentences that fits this person and this moment, then that "
    "this conversation is private (no other user can read it, and "
    "{founder_name} doesn't read it), then that a question was prepared "
    "for them from their public tweets (the word is \"tweets\"), one they "
    "might benefit from asking themselves. End by asking whether they are "
    "ready for the question now. Do not ask the question itself, and do "
    "not hint at what it is about. Nothing after that. It will be spoken "
    "aloud: plain sentences, no headings, no lists.")
DRAFTING_DEFAULT = (
    "Write the first message of this conversation. A short welcome in one "
    "or two sentences that fits this person and this moment, then that "
    "this conversation is private (no other user can read it, and "
    "{founder_name} doesn't read it), then that a question was prepared "
    "for them. End by asking whether they are ready for the question now. "
    "Do not ask the question itself, and do not hint at what it is about. "
    "Nothing after that. It will be spoken aloud: plain sentences, no "
    "headings, no lists.")

# The first message a form starts with (Peter, 2026-12-08), [handle]
# replaced by the X handle as written, without the @ the letter has: this
# text is read aloud. The founder edits it or has one drafted. The same text is in the web app (cohort/firstMessage.js).
DEFAULT_FIRST_MESSAGE = (
    "Welcome to Loore, [handle]. Upon reading your public tweets I "
    "noticed a question you've been circling that I think you'd benefit "
    "from asking yourself. Are you ready for the question now?")


def default_first_message(handle):
    handle = ch.handle_as_written(handle)
    if not handle:
        return DEFAULT_FIRST_MESSAGE.replace(", [handle]", "")
    return DEFAULT_FIRST_MESSAGE.replace("[handle]", handle)


# ── Sentences ──────────────────────────────────────────────────────────
NO_ACCOUNT = ("There is no Loore account for this X handle yet, so no "
              "model can draft the first message. Add the invitation (it "
              "makes the account) and draft it in Edit letter, or write it "
              "here by hand.")
NO_AI = ("This account is set to No AI, so no model drafts its first "
         "message. Write it by hand.")
CAPPED = ("This account has reached its spending limit, so no model drafts "
          "its first message now. Write it by hand.")
NOT_DRAFTED = ("The model did not write the first message (it declined, or "
               "wrote nothing). Draft it again, or write it by hand.")
TIMED_OUT = "The request did not finish. Draft it again."
NOT_EDITABLE = "The first message can't be changed after the invitation was accepted."


class FirstMessageError(Exception):
    """A refused request: a plain sentence, an HTTP status and a code."""

    def __init__(self, message, status=409, code="first_message_refused"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _now():
    return datetime.utcnow()


# ── What the first message is drafted from ─────────────────────────────

def letter_of(letter, letter_private):
    """The letter written for the person as the prompt holds it: the part
    for them, then the private part (ch.personal_letter's order)."""
    return "\n\n".join(p for p in ((letter or "").strip(),
                                   (letter_private or "").strip()) if p)


def material(cohort, letter, letter_private, question):
    """What one drafting request reads besides the account: the founder's
    name, the letter written for the person and the stored question."""
    return {"founder": ch.founder_name(cohort),
            "letter": letter_of(letter, letter_private),
            "question": (question or "").strip()}


def material_of(inv, cohort=None):
    cohort = cohort or db.session.get(Cohort, inv.cohort_id)
    return material(cohort, inv.get_letter(), inv.get_letter_private(),
                    inv.get_first_question())


def drafting_instruction(founder, question):
    """The instruction of the drafting request, with the founder's name.
    The question itself is in the thread's prompt, not here; *question*
    only decides whether the message says it came from their tweets."""
    text = (DRAFTING_WITH_QUESTION if (question or "").strip()
            else DRAFTING_DEFAULT)
    return ch._fill(text, {"{founder_name}": ch._plain(founder)})


def _profile_text(user_id):
    """The account's current profile as a reply reads it (AI-readable
    versions only), or ""."""
    from backend.models import UserProfile
    from backend.utils.privacy import AI_ALLOWED
    from backend.utils.profile_versions import current_profile_query
    row = current_profile_query(user_id).filter(
        UserProfile.ai_usage.in_(AI_ALLOWED)).first()
    return row.get_content() if row is not None else ""


def _intentions_text(user_id):
    """The account's newest intentions list when AI may read it, or ""."""
    from backend.models import UserArtifact
    from backend.utils.privacy import AI_ALLOWED
    row = UserArtifact.latest_for(user_id, "intentions")
    if row is None or row.ai_usage not in AI_ALLOWED:
        return ""
    return row.get_content() or ""


def founder_profile_text(user_id):
    """The profile as a request whose result the founder reads gets it:
    without its SHADOW MAP part, as the letter screen's draft gets it
    (letter_drafts.profile_without_shadow; Peter's rule for that draft).
    A profile whose parts can't be told apart (no SHADOW MAP heading) is
    refused rather than sent whole. "" without a profile."""
    from backend.utils import letter_drafts as ld
    text = _profile_text(user_id)
    if not text.strip():
        return ""
    try:
        return ld.profile_without_shadow(text)
    except ld.LetterInputError as e:
        raise FirstMessageError(str(e), 409, "first_message_profile")


def drafting_messages(user, mat, founder_reads=True, prompt=None):
    """The one drafting request: the thread's prompt, its profile and
    intentions filled in with the account's current ones, as the system
    prompt; the drafting instruction as the message. *founder_reads*:
    the founder reads what it writes ("Draft it"), so the profile goes
    without its shadow map; the thread's own prompt, and the first message
    written at the person's press (in their own thread, nobody else reads
    it), keep the whole profile. *prompt*: the thread's prompt as its
    prompt node holds it (the person's edit, when they made one: run_
    opening); without it, the prompt made from *mat*."""
    from backend.utils.placeholders import fill_placeholders
    if prompt is None:
        prompt = ch.reflection_prompt_text(mat["founder"], mat["letter"],
                                           mat["question"])
    profile = (founder_profile_text(user.id) if founder_reads
               else _profile_text(user.id))
    prompt = fill_placeholders(prompt, {
        "{user_profile}": profile,
        "{user_intentions}": _intentions_text(user.id),
    })
    return [{"role": "system", "content": prompt.rstrip()},
            {"role": "user",
             "content": drafting_instruction(mat["founder"], mat["question"])}]


# ── The person's model ─────────────────────────────────────────────────

def drafting_model(user):
    """The model a reply of *user*'s runs on with nothing else to go by
    (llm_nodes.resolve_chat_model): their saved model, else its provider's
    model once it is no longer offered, else the server's default when
    they saved none. Never another provider's (Peter's rule): when their
    provider has no model or no key here, FirstMessageError."""
    from flask import current_app
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.llm_nodes import (
        effective_preferred_model, is_chat_model, saved_model_provider)
    saved = getattr(user, "preferred_model", None)
    if saved:
        model_id = effective_preferred_model(user)
        if model_id is None or saved_model_provider(model_id) \
                != saved_model_provider(saved):
            raise FirstMessageError(
                "No model of this account's provider is available here, and "
                "its provider is never switched. Write the first message by "
                "hand.", 409, "first_message_no_model")
    else:
        model_id = current_app.config.get("DEFAULT_LLM_MODEL")
    cfg = (current_app.config.get("SUPPORTED_MODELS") or {}).get(model_id)
    if cfg is None or not is_chat_model(model_id):
        raise FirstMessageError(
            "This account's model is not available here. Write the first "
            "message by hand.", 409, "first_message_no_model")
    keys = get_api_keys_for_usage(current_app.config, "chat")
    if not keys.get(cfg["provider"]):
        raise FirstMessageError(
            "There is no key for this account's provider here. Write the "
            "first message by hand.", 409, "first_message_no_model")
    return model_id


def reply_model(user):
    """The model the reply holding the first message is labelled with: the
    model the thread's next reply runs on (its predecessor rule then
    keeps the thread on it)."""
    from backend.utils.llm_nodes import pick_model_for_generation
    try:
        return drafting_model(user)
    except FirstMessageError:
        return pick_model_for_generation(None, user)


# ── The privacy rule for drafting ──────────────────────────────────────

def drafting_refusal(user):
    """(code, sentence) when no model may draft the first message from
    *user*'s account, else None. Only an account nobody uses
    (letter_drafts.source_refusal: no sign of a person, nothing a person
    wrote; a thread made ahead for an invitation does not count), since
    the request reads its profile and intentions and the founder reads
    what it writes; an account that allows AI; one under its spending
    limit."""
    from backend.utils import letter_drafts as ld
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import user_is_capped
    if user is None:
        return "no_account", NO_ACCOUNT
    refusal = ld.source_refusal(user)
    if refusal is not None:
        code, sentence = refusal
        if code == "used":
            sentence = ("Someone uses this account (it was signed in to, or "
                        "holds writing of a person), so nothing here reads "
                        "it. Write the first message by hand.")
        return code, sentence
    if not account_allows_ai(user):
        return "ai_off", NO_AI
    if user_is_capped(user.id):
        return "capped", CAPPED
    return None


def account_for_handle(raw_handle):
    """The Loore account of an X handle (its X id from the Community
    Archive, free), or None. For "Add an invitation", before the
    invitation (and so maybe the account) exists."""
    handle = ch.handle_as_written(raw_handle)
    if not handle:
        return None
    from backend.utils.x_identity import XIdUnresolved, resolve_x_id
    try:
        resolved = resolve_x_id(handle, x_lookup=False)
    except XIdUnresolved:
        return None
    return User.query.filter_by(twitter_id=str(resolved.x_id)).first()


# ── Drafting ────────────────────────────────────────────────────────────

def _call_model(model_id, messages, api_keys, user_id):
    """The one request (stubbed in tests)."""
    from backend.llm_providers import LLMProvider
    return LLMProvider.get_completion(model_id, messages, api_keys,
                                      user_id=user_id, one_shot=True)


def draft_text(user, mat, request_ref, founder_reads=True, prompt=None):
    """ONE request for the first message on *user*'s model, its cost on
    their account (drafting_messages: *founder_reads*, *prompt*). Returns
    (text, model_id, cost in microdollars). Raises FirstMessageError with
    a sentence."""
    from flask import current_app
    from backend.llm_providers import is_empty_truncated
    from backend.utils.api_keys import get_api_keys_for_usage
    from backend.utils.cost import llm_cost_log_fields
    from backend.utils.timefmt import strip_edge_timestamps
    model_id = drafting_model(user)
    keys = get_api_keys_for_usage(current_app.config, "chat")
    messages = drafting_messages(user, mat, founder_reads=founder_reads,
                                 prompt=prompt)
    try:
        resp = _call_model(model_id, messages, keys, user.id)
    except Exception as e:  # noqa: BLE001 - a sentence for the founder
        from backend.utils import soft_limit
        soft_limit.reraise(e)
        logger.warning("First message for user %s: the request failed (%s)",
                       user.id, type(e).__name__)
        raise FirstMessageError(
            f"The request failed ({type(e).__name__}). Draft it again.",
            502, "first_message_failed")
    fields = llm_cost_log_fields(model_id, resp)
    db.session.add(APICostLog(
        user_id=user.id, model_id=model_id, request_type=REQUEST_TYPE,
        request_ref=request_ref, **fields))
    db.session.commit()
    text = strip_edge_timestamps(resp.get("content") or "").strip()
    if resp.get("refused") or is_empty_truncated(resp) or not text:
        raise FirstMessageError(NOT_DRAFTED, 502, "first_message_failed")
    return text, model_id, fields["cost_microdollars"]


def _dispatch_job(job_id):
    from backend.tasks.first_reflection import draft_first_message
    draft_first_message.delay(job_id)


def start_job(cohort, user, mat, invitation_id=None, letter_draft_id=None):
    """Ask for a first message for *user*'s invitation in *cohort*, in the
    background. A newer request replaces the account's earlier ones in
    the cohort. Raises FirstMessageError. Commits."""
    refusal = drafting_refusal(user)
    if refusal is not None:
        code, sentence = refusal
        raise FirstMessageError(sentence, 409, f"first_message_{code}")
    model_id = drafting_model(user)
    founder_profile_text(user.id)   # refused now, not in the background
    FirstMessageDraft.query.filter_by(cohort_id=cohort.id,
                                      user_id=user.id).delete()
    job = FirstMessageDraft(cohort_id=cohort.id, user_id=user.id,
                            invitation_id=invitation_id,
                            letter_draft_id=letter_draft_id,
                            state="drafting", model_id=model_id,
                            created_at=_now())
    job.set_material(mat)
    db.session.add(job)
    db.session.commit()
    try:
        _dispatch_job(job.id)
    except Exception:  # noqa: BLE001 - the founder is told
        logger.exception("First message request %s not queued", job.id)
        _fail(job, "The request could not be queued. Draft it again.")
    return job


def _fail(job, sentence):
    job.state = "failed"
    job.error = sentence[:500]
    job.finished_at = _now()
    db.session.commit()


def run_job(job_id):
    """The background task's work (tasks/first_reflection): the privacy
    rule again, right before anything is read; the request; the text on
    the request (and on the letter screen's draft it came from). Returns a
    short status."""
    job = db.session.get(FirstMessageDraft, job_id)
    if job is None or job.state != "drafting":
        return "stale"
    user = db.session.get(User, job.user_id)
    refusal = drafting_refusal(user)
    if refusal is not None:
        _fail(job, refusal[1])
        return "refused"
    try:
        text, model_id, cost = draft_text(
            user, job.get_material() or {}, f"cohort:{job.cohort_id}")
    except FirstMessageError as e:
        job = FirstMessageDraft.query.filter_by(id=job_id).first()
        if job is not None:
            _fail(job, e.message)
        return "failed"
    # A newer request may have replaced this one meanwhile: its cost is
    # logged, its text dropped.
    job = FirstMessageDraft.query.filter_by(id=job_id).first()
    if job is None or job.state != "drafting":
        return "replaced"
    if accepted_for(job.cohort_id, job.user_id):
        # Accepted meanwhile: the message is theirs now; nothing is kept.
        db.session.delete(job)
        db.session.commit()
        return "accepted"
    job.set_text(text)
    job.state = "done"
    job.model_id = model_id
    job.cost_microdollars = cost
    job.finished_at = _now()
    if job.letter_draft_id:
        draft = db.session.get(LetterDraft, job.letter_draft_id)
        if draft is not None and not draft.invitation_id:
            draft.set_first_message(text)
            draft.first_message_at = _now()
            draft.updated_at = _now()
    db.session.commit()
    return "done"


def accepted_for(cohort_id, user_id):
    """Whether *user_id*'s invitation in the cohort (bound to the account,
    or made for its X id) has been accepted: from then on the first
    message is theirs, and no founder route answers it."""
    from sqlalchemy import or_
    user = db.session.get(User, user_id)
    whose = [CohortInvitation.user_id == user_id]
    if user is not None and user.twitter_id:
        whose.append(CohortInvitation.x_id == str(user.twitter_id))
    return db.session.query(CohortInvitation.id).filter(
        CohortInvitation.cohort_id == cohort_id, or_(*whose),
        or_(CohortInvitation.user_id.isnot(None),
            CohortInvitation.claimed_at.isnot(None))).first() is not None


def forget_on_accept(inv):
    """The invitation was accepted: the founder's copies of the first
    message that nothing needs any more go (the "Draft it" requests of the
    account in the cohort, the letter screen's copy on its draft); the
    invitation's own copy stays, never answered to him again. Commits."""
    if inv.user_id is not None:
        FirstMessageDraft.query.filter_by(cohort_id=inv.cohort_id,
                                          user_id=inv.user_id).delete()
    for draft in LetterDraft.query.filter_by(invitation_id=inv.id):
        draft.set_first_message(None)
    db.session.commit()


def job_json(job):
    """A drafting request as the founder's page reads it, its text only
    until the invitation is accepted. A request that has run for too long
    is failed first."""
    if job is None:
        return None
    if job.state == "drafting" and job.created_at \
            and job.created_at < _now() - JOB_TIMEOUT:
        _fail(job, TIMED_OUT)
    from backend.utils.timefmt import iso_utc
    shown = job.state == "done" and not accepted_for(job.cohort_id,
                                                      job.user_id)
    return {
        "id": job.id,
        "state": job.state,
        "text": job.get_text() if shown else None,
        "error": job.error,
        "model": job.model_id,
        "cost_usd": (round(job.cost_microdollars / 1e6, 4)
                     if job.cost_microdollars is not None else None),
        "created_at": iso_utc(job.created_at),
        "finished_at": iso_utc(job.finished_at),
    }


def latest_job(cohort_id, letter_draft_id):
    """The newest drafting request asked from a letter screen's draft."""
    return (FirstMessageDraft.query.filter_by(
        cohort_id=cohort_id, letter_draft_id=letter_draft_id)
        .order_by(FirstMessageDraft.id.desc()).first())


# ── The thread made ahead ──────────────────────────────────────────────

def account_for(inv):
    """The account the invitation's thread is made in: the one that
    accepted it, else the account with the X id it was made for (the one
    its X sign-in will be). None without either, or while that account is
    being deleted."""
    user = None
    if inv.user_id is not None:
        user = db.session.get(User, inv.user_id)
    elif inv.x_id:
        user = User.query.filter_by(twitter_id=str(inv.x_id)).first()
    if user is None or user.deleted_at is not None:
        return None
    from backend.utils.hidden_rows import account_on_hold
    if account_on_hold(user.id):
        return None
    return user


def root_of(inv):
    """The thread's prompt node, alive or not, when the invitation names
    one that is still there."""
    if not inv.reflection_node_id:
        return None
    return db.session.get(Node, inv.reflection_node_id)


def reply_of(inv):
    """The AI reply that holds the first message, when it is still there
    and alive under the thread's prompt, itself alive."""
    if not inv.reflection_reply_node_id:
        return None
    reply = db.session.get(Node, inv.reflection_reply_node_id)
    if (reply is None or reply.deleted_at is not None
            or reply.parent_id != inv.reflection_node_id):
        return None
    root = root_of(inv)
    if root is None or root.deleted_at is not None:
        return None
    return reply


def thread_is_theirs(inv):
    """Whether the thread holds something of the person's: any other node
    under its prompt (a message, a recording, a reply they asked for, alive
    or deleted), an edit of the prompt or the first message (a version
    row), a name they gave the thread, or a draft they started on it. Ids
    only; nothing is read."""
    ids = {i for i in (inv.reflection_node_id, inv.reflection_reply_node_id)
           if i}
    if not ids:
        return False
    if inv.reflection_node_id:
        from backend.utils.thread_tree import subtree_walk
        walk = subtree_walk([inv.reflection_node_id],
                            name="first_reflection_walk")
        found = {r.id for r in db.session.query(walk.c.id).limit(
            ch.MAX_THREAD_NODES)}
        if found - ids:
            return True
    if db.session.query(NodeVersion.id).filter(
            NodeVersion.node_id.in_(ids)).first() is not None:
        return True
    from backend.models import Thread
    if db.session.query(Thread.root_node_id).filter(
            Thread.root_node_id.in_(ids)).first() is not None:
        return True   # a name they gave the thread
    return db.session.query(Draft.id).filter(
        (Draft.node_id.in_(ids)) | (Draft.parent_id.in_(ids))
        | (Draft.llm_node_id.in_(ids))).first() is not None


def _model_account(model_id):
    """The account an AI reply on *model_id* is stored under, as
    llm_nodes.create_llm_placeholder makes it."""
    llm_user = User.query.filter_by(username=model_id).first()
    if llm_user is None:
        llm_user = User(twitter_id=f"llm-{model_id}", username=model_id)
        db.session.add(llm_user)
        db.session.flush()
    return llm_user


def _audio_root():
    return str(pathlib.Path(
        os.environ.get("AUDIO_STORAGE_PATH", "data/audio")).resolve())


def _dispatch_tts(node_id, user_id):
    from backend.tasks.tts import generate_tts_audio
    return str(generate_tts_audio.delay(node_id, _audio_root(),
                                        requesting_user_id=user_id,
                                        cost_type=TTS_COST_TYPE).id)


def request_audio(reply, user_id, again=False):
    """Ask for the speech of the first message (the account's voice), at
    the person's account's cost. *again*: the founder's "Make the audio
    again", which also starts it when an earlier run seems stuck. Returns
    whether a run was queued. Commits."""
    from backend.utils.audio_storage import TTS_RUNNING, claim_tts_start
    from backend.utils.privacy import speech_allowed
    if (reply is None or reply.audio_tts_url
            or not speech_allowed(reply, db.session.get(User, user_id))):
        return False
    if again and reply.tts_task_status in TTS_RUNNING:
        reply.tts_task_status = "failed"
        db.session.commit()
    if not claim_tts_start(Node, reply.id):
        return False
    try:
        task_id = _dispatch_tts(reply.id, user_id)
    except Exception:  # noqa: BLE001 - the founder's line says it is missing
        logger.exception("Speech of the first message (node %s) not queued",
                         reply.id)
        Node.query.filter(Node.id == reply.id).update(
            {Node.tts_task_status: "failed"}, synchronize_session=False)
        db.session.commit()
        return False
    # Its time too: audio_stalled counts from the run's last change.
    Node.query.filter(Node.id == reply.id).update(
        {Node.tts_task_id: task_id, Node.updated_at: _now()},
        synchronize_session=False)
    db.session.commit()
    db.session.refresh(reply)
    return True


def make_root(inv, user):
    """The thread's prompt node in *user*'s account: private, theirs, the
    reflection's prompt filled in (a prompt version of theirs) and its
    profile and intentions pinned. The person's own version of the prompt
    when they saved one on the Prompts page since accepting *inv*
    (ch.own_reflection_prompt: their edit wins over Loore's text, Peter
    2026-12-18), else Loore's, made now from the founder's letter and
    question. Flushes."""
    from backend.utils.context_artifacts import attach_context_artifacts
    own = ch.own_reflection_prompt(user.id, inv)
    version = own
    if version is None:
        cohort = db.session.get(Cohort, inv.cohort_id)
        version = ch.reflection_prompt_version(
            user.id, ch.compose_reflection_prompt(cohort, inv))
    root = Node(user_id=user.id, human_owner_id=user.id, parent_id=None,
                node_type="user", privacy_level="private",
                ai_usage=user.default_ai_usage)
    if own is not None:
        # The person's own text: its size counts as their writing does
        # (free_period.conversation_tokens), as after an edit in the thread.
        from backend.utils.tokens import approximate_token_count
        root.token_count = approximate_token_count(own.get_content() or "")
    db.session.add(root)
    db.session.flush()
    attach_context_artifacts(root.id, user.id, prompt_record=version)
    inv.reflection_node_id = root.id
    return root


def make_reply(inv, root, user, text):
    """The AI reply under *root* holding the first message *text* (its
    tokens the prompt layer acts on made inert), on the model the
    thread's next reply runs on, written. Flushes."""
    from backend.utils.placeholders import make_inert
    from backend.utils.tokens import approximate_token_count
    model_id = reply_model(user)
    spoken = make_inert(text)
    reply = Node(user_id=_model_account(model_id).id, parent_id=root.id,
                 human_owner_id=user.id, node_type="llm", llm_model=model_id,
                 llm_task_status="completed", llm_task_progress=100,
                 privacy_level="private", ai_usage=root.ai_usage,
                 token_count=approximate_token_count(spoken))
    reply.set_content(spoken)
    db.session.add(reply)
    db.session.flush()
    inv.reflection_reply_node_id = reply.id
    return reply


def build_thread(inv, user=None, speak=True):
    """Make the invitation's thread in the person's account: the prompt
    node and under it the AI reply holding the stored first message
    (make_root, make_reply). *speak*: its speech is asked for at once.
    Nothing without a stored first message, an account, or AI allowed on
    it (No AI means no AI: the press then refuses), nor when the thread is
    there. Returns the reply or None. Commits."""
    from backend.utils.privacy import account_allows_ai
    text = inv.get_first_message().strip()
    user = user or account_for(inv)
    if not text or user is None or not account_allows_ai(user):
        return None
    existing = reply_of(inv)
    if existing is not None:
        return existing
    if (inv.reflection_node_id or inv.reflection_reply_node_id) \
            and not remove_thread(inv):
        # What is left of an earlier thread holds something of theirs.
        return None
    root = make_root(inv, user)
    reply = make_reply(inv, root, user, text)
    db.session.commit()
    if speak:
        request_audio(reply, user.id)
    return reply


def _purge_node(node):
    """Delete a node of the thread made ahead for good, its speech files
    first (as the daily cleanup's full purge does for a deleted node)."""
    from backend.utils.audio_storage import delete_node_audio
    result = delete_node_audio(node)
    if result.failed:
        logger.warning("First reflection node %s: %d audio file(s) not "
                       "deleted; the audio sweep retries them", node.id,
                       result.failed)
    TTSChunk.query.filter_by(node_id=node.id).delete()
    NodeVersion.query.filter_by(node_id=node.id).delete()
    db.session.delete(node)
    db.session.flush()


def remove_thread(inv):
    """Remove the invitation's thread for good (Peter, 2026-12-07): the AI
    reply, the prompt node, the prompt's version when it is Loore's (one
    the person saved on the Prompts page stays theirs) and the speech,
    when the thread holds nothing the person wrote or said
    (thread_is_theirs: then nothing is deleted). Returns whether it was
    removed. Commits."""
    if not (inv.reflection_node_id or inv.reflection_reply_node_id):
        return False
    if thread_is_theirs(inv):
        return False
    reply = (db.session.get(Node, inv.reflection_reply_node_id)
             if inv.reflection_reply_node_id else None)
    root = root_of(inv)
    prompt_ids = []
    if root is not None:
        prompt_ids = [a.artifact_id for a in NodeContextArtifact.query.filter_by(
            node_id=root.id, artifact_type="prompt")]
    for node in (reply, root):
        if node is not None:
            _purge_node(node)
    for pid in prompt_ids:
        if NodeContextArtifact.query.filter_by(
                artifact_type="prompt", artifact_id=pid).first() is None:
            UserPrompt.query.filter_by(
                id=pid, prompt_key=ch.REFLECTION_KEY,
                generated_by="cohort").delete()
    inv.reflection_node_id = None
    inv.reflection_reply_node_id = None
    db.session.commit()
    return True


def rebuild_thread(inv, speak=True):
    """The founder changed the letter or the first message before the
    invitation was accepted: the thread is made again from them (its text
    and its speech), unless it holds something of the person's. Returns
    the new reply or None. Commits."""
    if (inv.reflection_node_id or inv.reflection_reply_node_id) \
            and not remove_thread(inv):
        return None
    return build_thread(inv, speak=speak)


def audio_stalled(reply, now=None):
    """Whether the speech of *reply* is pending or being made but has not
    moved for AUDIO_STALE_AFTER (its last change, Node.updated_at, which
    the claim and every step of the speech task move): its task is
    taken as lost."""
    from backend.utils.audio_storage import TTS_RUNNING
    if reply is None or reply.audio_tts_url \
            or reply.tts_task_status not in TTS_RUNNING:
        return False
    moved = reply.updated_at or reply.created_at
    return moved is None or moved < (now or _now()) - AUDIO_STALE_AFTER


def audio_state(inv, now=None):
    """The speech of the first message made ahead: "ready", "making",
    "stalled" (pending or being made with no change for AUDIO_STALE_AFTER),
    "missing" (failed, or never asked for), or None without the thread.
    States only."""
    reply = reply_of(inv)
    if reply is None:
        return None
    if reply.audio_tts_url:
        return "ready"
    if audio_stalled(reply, now):
        return "stalled"
    from backend.utils.audio_storage import TTS_RUNNING
    if reply.tts_task_status in TTS_RUNNING:
        return "making"
    return "missing"


def prepare_on_accept(inv, user):
    """The invitation was accepted by *user*: the thread is made now when
    it was not made ahead (no account when it was submitted), its speech
    asked for at once, not at the press; speech that failed earlier is
    asked for again. Never raises: the acceptance stands."""
    try:
        reply = reply_of(inv)
        if reply is None and not ch.reflection_root(inv, user.id):
            build_thread(inv, user=user, speak=True)
        elif reply is not None and audio_state(inv) in ("missing",
                                                         "stalled"):
            request_audio(reply, user.id, again=True)
    except Exception:  # noqa: BLE001 - the press still works without it
        db.session.rollback()
        logger.exception("First reflection of invitation %s not made at "
                         "acceptance", inv.id)


def prepare_quietly(inv, action):
    """Run *action* (build, rebuild or remove) for *inv* after the founder's
    or the person's own change has been committed; a failure is logged and
    never undoes that change."""
    try:
        return action(inv)
    except Exception:  # noqa: BLE001 - logged; the change itself stands
        db.session.rollback()
        logger.exception("First reflection of invitation %s: %s failed",
                         inv.id, getattr(action, "__name__", "action"))
        return None


# ── The press without a first message made ahead ───────────────────────

def _dispatch_opening(invitation_id, node_id):
    from backend.tasks.first_reflection import draft_opening
    draft_opening.delay(invitation_id, node_id)


def dispatch_opening(inv, reply):
    """The person pressed with no first message made ahead: their own model
    writes it into *reply* (a placeholder under the prompt) in the
    background. A queue that can't be reached fails the reply, which the
    letter page offers to ask for again."""
    try:
        _dispatch_opening(inv.id, reply.id)
    except Exception:  # noqa: BLE001 - the page offers Try again
        logger.exception("First message of invitation %s not queued", inv.id)
        from backend.utils.error_privacy import REPLY_NOT_STARTED_TEXT
        reply.llm_task_status = "failed"
        reply.llm_task_error = REPLY_NOT_STARTED_TEXT
        db.session.commit()


def opening_root(inv, reply):
    """The prompt node of the thread *reply* opens, read from the database
    now: the invitation's reflection root, alive, the person's own, with
    *reply* directly under it; else None. Its text is the thread's prompt
    as the person last left it (a version Loore made, one they saved on
    the Prompts page, or their edit in the thread). Ids."""
    owner = reply.human_owner_id or reply.user_id
    root = ch.reflection_root(inv, owner)
    if root is None or reply.parent_id != root.id:
        return None
    db.session.refresh(root)
    return root


def run_opening(invitation_id, node_id):
    """The background task's work for dispatch_opening: the first message
    written by the person's own model into the reply placeholder, in their
    own thread (nobody else reads it). Returns a short status."""
    from backend.utils.placeholders import make_inert
    from backend.utils.privacy import account_allows_ai
    from backend.utils.spend import user_is_capped
    from backend.utils.tokens import approximate_token_count
    reply = db.session.get(Node, node_id)
    inv = db.session.get(CohortInvitation, invitation_id)
    if reply is None or inv is None or reply.llm_task_status not in (
            "pending", "processing"):
        return "stale"
    user = db.session.get(User, reply.human_owner_id)

    def fail(sentence):
        reply.llm_task_status = "failed"
        reply.llm_task_error = sentence
        db.session.commit()

    from backend.utils.error_privacy import REPLY_FAILED_TEXT
    if user is None or not account_allows_ai(user):
        fail(ch.AI_OFF_REFLECTION)
        return "refused"
    if user_is_capped(user.id):
        # create_llm_placeholder refused a capped account at the press;
        # the cap came since.
        fail(REPLY_FAILED_TEXT)
        return "refused"
    reply.llm_task_status = "processing"
    db.session.commit()
    # The system prompt is the thread's own, read right before the request
    # (the person may have edited it, or kept it or the reply away from AI,
    # since the press). Without that prompt, or with either marked None,
    # nothing is sent: no other text stands in for it.
    from backend.utils.llm_nodes import REPLY_REFUSED_MESSAGE
    from backend.utils.privacy import AI_ALLOWED
    reply = db.session.get(Node, node_id)
    root = opening_root(inv, reply) if reply is not None else None
    if root is None:
        if reply is not None:
            fail(REPLY_FAILED_TEXT)
        return "gone"
    if root.ai_usage not in AI_ALLOWED or reply.ai_usage not in AI_ALLOWED:
        fail(REPLY_REFUSED_MESSAGE)
        return "refused"
    prompt = root.get_content() or ""
    if not prompt.strip():
        fail(REPLY_FAILED_TEXT)
        return "gone"
    try:
        text, model_id, _cost = draft_text(user, material_of(inv),
                                           f"cohort_invitation:{inv.id}",
                                           founder_reads=False,
                                           prompt=prompt)
    except FirstMessageError:
        # The founder's sentences say what to do by hand: the person gets
        # the generic one, and the letter page offers Try again.
        reply = db.session.get(Node, node_id)
        if reply is not None:
            fail(REPLY_FAILED_TEXT)
        return "failed"
    reply = db.session.get(Node, node_id)
    if reply is None:
        return "gone"
    spoken = make_inert(text)
    reply.set_content(spoken)
    reply.token_count = approximate_token_count(spoken)
    reply.llm_model = model_id
    reply.llm_task_status = "completed"
    reply.llm_task_progress = 100
    reply.llm_task_error = None
    db.session.commit()
    return "done"


# ── A deleted invitation ───────────────────────────────────────────────

def remove_with_connection(connection, inv):
    """remove_thread for an invitation being deleted (no route deletes
    one; code that does takes the thread made ahead with it): inside the
    flush, so with the connection's own statements. Only before
    acceptance, and only while the thread holds nothing of the person's:
    nothing under the prompt but the first message, nothing under the
    first message, no edit, no name, no draft. Rows only: the speech
    files are left to the nightly audio sweep, which deletes the folders
    of nodes that are gone."""
    from sqlalchemy import and_, or_, select
    from backend.models import NodeEmbedding, Thread
    ids = [i for i in (inv.reflection_reply_node_id, inv.reflection_node_id)
           if i]
    if not ids or ch.is_claimed(inv):
        return
    node = Node.__table__
    if set(connection.execute(select(node.c.id).where(
            node.c.parent_id.in_(ids))).scalars()) - set(ids):
        return
    version = NodeVersion.__table__
    if connection.execute(select(version.c.id).where(
            version.c.node_id.in_(ids))).first() is not None:
        return
    draft = Draft.__table__
    if connection.execute(select(draft.c.id).where(or_(
            draft.c.node_id.in_(ids), draft.c.parent_id.in_(ids),
            draft.c.llm_node_id.in_(ids)))).first() is not None:
        return
    thread = Thread.__table__
    if connection.execute(select(thread.c.root_node_id).where(
            thread.c.root_node_id.in_(ids))).first() is not None:
        return   # a name they gave the thread
    pins = NodeContextArtifact.__table__
    prompt_ids = list(connection.execute(select(pins.c.artifact_id).where(
        pins.c.node_id.in_(ids), pins.c.artifact_type == "prompt")).scalars())
    for table, column in ((TTSChunk.__table__, "node_id"),
                          (pins, "node_id"),
                          (NodeEmbedding.__table__, "node_id")):
        connection.execute(table.delete().where(
            table.c[column].in_(ids)))
    for node_id in ids:   # the reply first, then the prompt node
        connection.execute(node.delete().where(node.c.id == node_id))
    if prompt_ids:
        prompts = UserPrompt.__table__
        still = select(pins.c.artifact_id).where(
            pins.c.artifact_type == "prompt")
        connection.execute(prompts.delete().where(and_(
            prompts.c.id.in_(prompt_ids),
            prompts.c.generated_by == "cohort",
            prompts.c.id.notin_(still))))


def _install_invitation_hook():
    from sqlalchemy import event

    @event.listens_for(CohortInvitation, "before_delete")
    def _remove_thread_made_ahead(mapper, connection, target):
        remove_with_connection(connection, target)


_install_invitation_hook()
